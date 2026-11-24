# AunooAI — AI Design Patterns

**Scope:** the monolith (`tenants/*.aunoo.ai`, FastAPI + PostgreSQL/pgvector) and the SaaS backend (`saas.aunoo.ai`).
**Purpose:** a reusable catalog of the AI/LLM design patterns we apply across the platform, written so each pattern can be (a) referenced from docs and (b) lifted into a feature spec as a named building block.

Each pattern states: the **problem** it solves, the **mechanism** (with diagram where it helps), **key parameters/thresholds**, **where it's implemented** (file:line, correct as of 2026-07-18), and **spec-reuse notes** (what to copy, what to avoid).

---

## Contents

- [Part 0 — System overview](#part-0--system-overview)
- [Part 1 — Collection & Ingest](#part-1--collection--ingest)
  - 1.1 Pluggable Collector (Strategy + Factory)
  - 1.2 Multi-Provider Fan-out with Priority Dedup
  - 1.3 Recall-First Query Widening ("precision comes from scoring, not the query")
  - 1.4 Cost-Ordered Ingest Pipeline (cheap gate first)
- [Part 2 — Tiered Relevance & Enrichment](#part-2--tiered-relevance--enrichment)
  - 2.1 Tiered Relevance Cascade with Confidence Gate
  - 2.2 Context-Aware LLM Judge Prompt (brand vs theme)
  - 2.3 Persisted Alignment Score as Universal Downstream Filter
  - 2.4 Sample-Count Bootstrap Routing (LLM teaches the local model)
  - 2.5 Confidence-Gated Field Merge (SLM + LLM hybrid enrichment)
  - 2.6 Retrain → Hot-Swap → Rollback Loop
  - 2.7 Ontology-Constrained Output Validation
  - 2.8 Labeled-Field Extraction (line format, not JSON)
  - 2.9 Confidence Telemetry & Cost-Savings Accounting
- [Part 3 — Semantic Retrieval](#part-3--semantic-retrieval)
  - 3.1 pgvector ANN Store with Metadata Pre-Filter
  - 3.2 Overfetch + Cross-Encoder Rerank
  - 3.3 Query Routing & LLM Query Expansion
  - 3.4 Cross-Topic Proportional Fan-out
  - 3.5 Distance-vs-Similarity Convention (standing gotcha)
- [Part 4 — Auspex & Deep Research Agents](#part-4--auspex--deep-research-agents)
  - 4.1 Single-Pass Tool-Augmented Chat
  - 4.2 Six-Phase Deep Research Pipeline
  - 4.3 Corpus Exploration Before Planning
  - 4.4 Context Budgeting: Cluster → Diversify → Compress → Fill
  - 4.5 Pluggable Sampling Framework
  - 4.6 LLM Relevance Gate (batch judge before synthesis)
  - 4.7 Batched Map-Reduce Synthesis with Index-Anchored Citations
  - 4.8 Layered Hallucination Defenses
  - 4.9 Coverage-Gap Refinement Loop
- [Part 5 — Observer Agents & Screening](#part-5--observer-agents--screening)
  - 5.1 Natural-Language Signals Evaluated by LLM over Batches
  - 5.2 Hallucinated-URI Defense (candidate-set gate)
  - 5.3 Alert Ledgers: Upsert Dedup + Content-Identity Keys
  - 5.4 Five-Signals Composite Screening (independently degradable)
  - 5.5 Staged Review Queue (agent proposes, analyst applies)
  - 5.6 Stance Supervisor (brand-as-actor vs brand-as-target)
  - 5.7 Damped Risk Scoring with Baseline Honesty
- [Part 6 — SaaS Generation Patterns](#part-6--saas-generation-patterns)
  - 6.1 Use-Case Model Routing with Quality Gates
  - 6.2 Output Contract (never cache invalid content as success)
  - 6.3 Stale-Fallback Cache + Global Pregeneration + Gap-Fill
  - 6.4 Timeline Mementos / Worldstate Grounding
  - 6.5 Editorial Pipeline (curator + fact preflight + editor review)
  - 6.6 Style Guard / AI-Tells Self-Policing
  - 6.7 Async Job Queue Wrapping Long LLM Work
  - 6.8 Deterministic Detection → LLM Review → Recommendation Queue
  - 6.9 Reviewer Gate + Bounded Repair Loop (desk briefing)
- [Part 7 — Cross-Cutting LLM Infrastructure](#part-7--cross-cutting-llm-infrastructure)
  - 7.1 Alias-Based Model Routing (litellm yaml)
  - 7.2 Severity-Classified Errors, Retry & Circuit Breaker
  - 7.3 Per-Call Usage Ledger via Callbacks
  - 7.4 Reasoning-Model Call Hygiene
  - 7.5 Global Concurrency Gate
  - 7.6 Robust JSON-from-LLM Extraction
  - 7.7 Flag and Escalate (cheap pass, a judge marks the broken parts, the expensive pass redoes only those)
- [Part 8 — Agent-built reports with code as the gate](#part-8--agent-built-reports-with-code-as-the-gate)
  - 8.1 Agents Draft, Code Checks, Blind Agents Review, Fix Until Clean
  - 8.2 Declared Fields Map to Dispositions (no model verdict decides)
  - 8.3 Review of Record Adapter (a reviewer's verdicts become approval rows; a person confirms)
  - 8.4 Reconciled Reader Budget (the limit follows what the reader will see)
  - 8.5 Semantic-Unit Export Pagination (never split a sentence; labels never leak)
- [Appendix A — Threshold & parameter reference](#appendix-a--threshold--parameter-reference)
- [Appendix B — Model inventory](#appendix-b--model-inventory)

---

# Part 0 — System overview

The platform is one long inference funnel: cheap, high-volume models act as filters at the wide end; expensive models only ever see what survived. Nearly every pattern in this catalog is a variation on that theme, plus defenses against the two chronic LLM failure modes (hallucinated references and malformed output).

```mermaid
flowchart LR
    subgraph Collect["Collection (recall-first)"]
        P[Providers: NewsAPI, ArXiv, Firehose, xpoz, ...] --> KM[Keyword monitor fan-out]
    end
    subgraph Score["Relevance (cheap-first cascade)"]
        KM --> PS[Batch pre-scrape of thin articles, Firecrawl]
        PS --> QG{Quick relevance gate}
        QG -- below threshold --> DROP[Persist as filtered, stop]
        QG -- pass --> ENR[LLM analysis with the configured model]
    end
    subgraph Store["Storage"]
        ENR --> DB[(articles + topic_alignment_score)]
        ENR --> VEC[(pgvector embeddings)]
    end
    subgraph Consume["Consumers (alignment-filtered)"]
        DB --> AUS[Auspex chat / deep research]
        DB --> OBS[Observer agents / signals]
        DB --> BW[Brand Watcher screening]
        DB --> RPT[Reports / briefings / newsletters]
        VEC --> AUS
        VEC --> OBS
        VEC --> BW
    end
```

Recurring platform-wide principles (each detailed in its pattern below):

1. **Cheapest model that resolves the case** — free local models first, LLM only for the residual uncertain band (2.1). Article labelling itself is one LLM call per approved article; the local labelling model of 2.4–2.5 is not on the live path; cheap models for filtering/planning, flagship only for synthesis (4.7, 6.1).
2. **Recall at collection, precision at scoring** — search queries are deliberately widened; the persisted `topic_alignment_score` is the universal downstream filter (1.3, 2.3).
3. **LLMs may only cite what they were given** — every reference is validated against the candidate set that was in the prompt (4.8, 5.2).
4. **Dedup is content identity, never time buckets** — ledgers keyed on URI sets / content hashes make alerts and recommendations idempotent (5.3, 6.8).
5. **Agents propose, humans apply** — machine output lands in staging tables; only human action writes to authoritative stores (5.5, 6.8).
6. **Never persist invalid generated output as success** — validate, retry once, then fail loudly and serve stale (6.2, 6.5).
7. **Ground generation in current worldstate** — token-budgeted timeline/memento context blocks injected into prompts to defeat stale training knowledge (6.4).

---

# Part 1 — Collection & Ingest

## 1.1 Pluggable Collector (Strategy + Factory)

**Problem.** Many heterogeneous article/social providers (news APIs, arXiv, RSS, social firehoses) must be swappable and searched uniformly, without the ingest pipeline knowing provider internals.

**Mechanism.** An abstract `ArticleCollector` defines `search_articles(query, topic, max_results, start_date, end_date)` and `fetch_article_content(url)`, and pins a standardized output dict (`title, summary, authors, published_date, url, source, topic, raw_data`). A `CollectorFactory` registry maps source name → class, and `get_available_sources()` gates each provider on the presence of its credentials so unconfigured providers never appear in the UI.

**Where.**
- ABC: `app/collectors/base_collector.py:5`
- Factory + registry: `app/collectors/collector_factory.py:18`, credential gating at `:62`
- Implementations: `arxiv`, `newsapi`, `thenewsapi`, `bluesky`, `newsdata`, `semantic_scholar`, `rss`, `newsfirehose`, `opoint`, `reddit`, `xpoz`

**Spec-reuse notes.**
- Adding a source = implement the ABC, register in the factory, add the credential check. See `reference_collector_wiring` for the full end-to-end touchpoints.
- **Gotcha:** two registries exist — the factory (collect page / on-demand) does *not* include `xpoz`; the keyword monitor's own `_create_collector()` (`app/tasks/keyword_monitor.py:140`) does. New sources must be added to both or they'll be reachable from only one path.

## 1.2 Multi-Provider Fan-out with Priority Dedup

**Problem.** One keyword should be searched across all active providers concurrently, with duplicate URLs collapsed to the richest copy, and one slow/broken provider must not stall the rest.

**Mechanism.**

```mermaid
flowchart TB
    KW[Keyword] --> S1[Search provider A] & S2[Search provider B] & S3[Search provider C]
    S1 & S2 & S3 --> G[asyncio.gather with per-provider timeout]
    G --> FLAT[Flatten + tag collector_source]
    FLAT --> DD{Same URL from two providers?}
    DD -- yes --> PRI[Keep higher provider_priority]
    DD -- no --> KEEP[Keep]
    PRI & KEEP --> OUT[Deduped article list]
```

- Per-keyword, one `_search_with_collector()` task per active collector, gathered with `return_exceptions=True` and per-call `asyncio.wait_for(SEARCH_TIMEOUT_SECONDS)`.
- Exact-URL dedup with a hard-coded priority map: `newsapi:5 > thenewsapi:4 > newsdata:3 > semantic_scholar/bluesky:2 > arxiv:1`; unlisted providers tie at 0.
- Per-group scheduling: a 60 s poller pulls due groups; each group merges its own settings (providers, cadence, window, relevance threshold, social platforms) over global defaults, and temporarily swaps the collector set for its run.
- Windowing is whole-window per run (`start = now − search_date_range days`, default 7), deliberately **not** incremental since `last_checked` — repeat suppression happens downstream, not at fetch.

**Where.** `app/tasks/keyword_monitor.py` — fan-out `:441-453`, timeout wrapper `:300`, dedup `:237`, priority map `:243`, scheduler loop `:1199`, per-group settings merge `:1015`, per-group collectors `:967`.

**Spec-reuse notes.**
- Social-only groups short-circuit into a cheap single-model eval path (`SocialEvalService`, see 5.6) instead of the full news pipeline (`keyword_monitor.py:1083`).
- **Gotcha:** `provider_priority` omits `newsfirehose`, `opoint`, `xpoz`, `reddit` — they lose every collision even when their copy is richer (firehose ships full content). Extend the map when adding providers.
- Dedup is exact-URL only; querystring variants survive. Story-level dedup is a separate pattern (5.3 story clustering).

## 1.3 Recall-First Query Widening

**Problem.** Provider search backends differ wildly in query syntax; strict boolean queries silently return nothing on weaker backends (e.g. Postgres `plainto_tsquery` on the firehose). Losing recall at collection is unrecoverable — losing precision is not, because scoring filters later.

**Mechanism.** The firehose collector's `_normalize_query()` deliberately downgrades precision to recall: strips quotes and parentheses, rewrites `AND`/`+`/`|` to `OR`, and drops `NOT` terms entirely. The design philosophy is stated in the code: *"Precision comes from the relevance scoring downstream, not the search query."* Date filtering is done client-side (30-day cutoff) because the provider's server-side filter is broken.

**Where.** `app/collectors/newsfirehose_collector.py:39` (`_normalize_query`), `:235` (client-side window).

**Spec-reuse notes.**
- This is a deliberate architectural bet, not sloppiness: it only works because every consumer filters on `topic_alignment_score` (2.3). A spec that adds a new consumer of raw collected articles **must** add an alignment filter, or firehose noise reaches users.
- **Gotcha:** `military AND coup NOT football` becomes `military OR coup`. Analysts writing keywords should be told AND/NOT semantics do not survive on firehose. (Related: `/check-now` ignores per-group providers — see memory `project_asml_topic_keyword_gotchas`.)

## 1.4 Ingest Pipeline Order (as built)

*Rewritten 7 October 2026 from the code at commit `83fecd57`; line numbers are from that commit. The full trace is `docs/pipelines/03_MONOLITH_ENRICHMENT.md`.*

**Problem.** Enrichment (scraping, LLM analysis, vector indexing) is expensive and most collected articles are noise (widened further by 1.3). The design goal is to run the cheapest rejection before each paid step. The current code meets that goal for the LLM analysis but not for scraping.

**Mechanism.** `AutomatedIngestService.process_articles_batch` (`app/services/automated_ingest_service.py:1684`) runs, per batch and then per article:

```mermaid
flowchart TB
    A[Collected batch] --> P["Batch pre-scrape (Firecrawl, hosted, paid) of every article<br/>whose collector content is 200 characters or less (:1770-1794)<br/>raw_articles cache read first"]
    P --> G["Guards: unknown topic, empty label lists,<br/>no text, rejected-candidate ledger"]
    G --> Q{"Quick relevance check (:1167)<br/>title + collector content, else summary"}
    Q -- "below threshold" --> F["Persist as filtered_relevance (kept, no further spend)"]
    Q -- "no engine answered" --> RF["relevance_check_failed"]
    Q -- pass --> B["MBFC lookup + scrape of anything the batch did not fetch"]
    B --> L["LLM analysis (:1535-1639), 60 s timeout<br/>reads summary, else content"]
    L --> R["Final relevance re-score (:1330)"]
    R --> T{"Threshold; quality step is a placeholder that always approves (:1657)"}
    T -- fail --> F2["Persist below threshold with scores"]
    T -- "analysed = false" --> EF["enrichment_failed / quarantined_config"]
    T -- pass --> U["One UPDATE to approved, then pgvector upsert (30 s timeout)"]
```

- Batch concurrency `MAX_CONCURRENT = 5`.
- The relevance threshold is the topic's keyword-group `min_relevance_threshold` if set, else `keyword_monitor_settings.min_relevance_threshold` (0.4 on bugfixing), else 0.0 only if that read fails (`get_relevance_threshold`, `:1996-2020`).
- `inference_mode` (`local` / `hybrid` / `external`) changes only the relevance check (`:573-582`); see 2.1. It does not change the analysis model.
- Below-threshold and failed articles are persisted with their scores and an `ingest_status`, not discarded.
- **Scraping happens before the relevance gate**, so rejected articles can still cost a Firecrawl call. Moving it after the gate is work package WP3a of `docs/pipelines/08_INGEST_FIX_SPEC.md`, not yet deployed.
- **Analysis reads the collector's text**, not the scraped page. The page is used for analysis only when the collector sent no summary or content (`:1098-1118`), and it is the main input to the embedding (3.1).

**Where.** `app/services/automated_ingest_service.py`: batch `:1684`, per-article path `_process_single_article_async`, quick check `:1167`, analysis `:1535`, final re-score `:1330`, approved save and vector upsert `:1440-1470`, threshold `:1996`. Entry from the keyword monitor through `process_articles_batch(..., route="keyword")` in `app/tasks/keyword_monitor.py`.

**Spec-reuse notes.**
- The ordering rule still stands as the target: **sort pipeline steps by cost, and re-check the cheapest rejection gate after each enrichment step.** The pre-gate scrape is the known exception.
- **Gotcha:** a second, older `app/services/auto_ingest_service.py` (different filename) coexists; the live one is `automated_ingest_service.py`. Don't extend the wrong file.

---

# Part 2 — Tiered Relevance & Enrichment

## 2.1 Tiered Relevance Cascade with Confidence Gate

*Rewritten 7 October 2026 from `app/services/hybrid_relevance_service.py` at commit `83fecd57`.*

**Problem.** LLM relevance judgments are accurate but cost money at high volume. Free local models should decide the confident cases; paid models should only see the uncertain band.

**Mechanism.** `HybridRelevanceService.score_relevance()` (`:727-962`) runs these tiers. The ingest wrapper (`automated_ingest_service.py:518-659`) first rejects retail deal listings with no model call, and passes the title plus the collector's content, else its summary.

```mermaid
flowchart TB
    A[Article + topic + keywords] --> E["Embedding similarity<br/>all-MiniLM-L6-v2, in-process"]
    A --> C["DeBERTa relevance classifier<br/>(models/relevance_classifier/final, in-process)"]
    E & C --> W["0.6 classifier + 0.4 embedding"]
    W --> G{"score < 0.20 or > 0.85,<br/>or classifier >= 0.90 on a theme topic?"}
    G -- yes --> DONE[Confident: no paid call]
    G -- no --> CE{"CE tier, theme topics only<br/>(RELEVANCE_USE_CE_TIER, off on bugfixing)"}
    CE -- "ce > CE_HIGH: accept" --> DONE
    CE -- otherwise --> J{"Jev accept tier<br/>(TYPESAFE_DECIDE_RELEVANCE_ACCEPT, on on bugfixing)"}
    J -- "on_topic >= 0.8: accept" --> DONE
    J -- otherwise --> LLM["LLM judge: HYBRID_RELEVANCE_LLM_MODEL, default nova-lite<br/>its score replaces the local one"]
    LLM --> DONE
    DONE --> BIN["relevant = score >= threshold"]
```

**Key parameters.**
| Parameter | Value | Where |
|---|---|---|
| Embedding model | `all-MiniLM-L6-v2` (384-d, CPU) | `:44` |
| Combine weights | 0.6 classifier / 0.4 embedding | `:45-46`, `:812-817` |
| Confident band | score < 0.20 or > 0.85 | `:837` |
| Classifier guard | classifier ≥ 0.90 counts as confident, theme topics only | `:850-854` |
| CE tier | accept-only, theme topics only, `CE_HIGH` default 0.05; off unless `RELEVANCE_USE_CE_TIER` is true (it is `false` in bugfixing's `.env`) | `:89-93`, `:882-904` |
| Jev accept tier | accept-only, `TYPESAFE_DECIDE_RELEVANCE_MIN` default 0.8; needs the LLM fallback to be allowed | `:108-109`, `:908-919` |
| LLM judge | `HYBRID_RELEVANCE_LLM_MODEL`, default `nova-lite` (unset on bugfixing) | `:605-606` |
| Jev shadow | `TYPESAFE_SHADOW_RELEVANCE`, records Jev's reading after the decision and changes nothing; runs in every inference mode | `:945-960` |

**Accept tiers do not use their own scale.** When the CE or Jev tier accepts, the stored score becomes `max(score, threshold)`: a local score below the threshold is raised to exactly the threshold, and the engine's own measurement is not stored as the score (`:896`, `:912`). Changing this is WP4 of `docs/pipelines/08_INGEST_FIX_SPEC.md`.

**Inference mode** (`automated_ingest_service.py:573-582`): `local` turns the paid tiers off, so unclear cases are decided on the local score (the Jev shadow still runs if enabled); `hybrid` allows them; `external` sends every article straight to the LLM judge.

**When nothing answers.** If no local engine scores and no fallback answers, the result is `status = "unavailable"`, not a reject (`:933-937`). The ingest wrapper then tries a full LLM relevance check with the analysis model (`_score_article_relevance_llm_only`, `automated_ingest_service.py:655-690`), whatever the inference mode; if that also fails the article is filed as `relevance_check_failed`.

**Brand and market topics differ.** Topics named "Brand Monitoring X", "X - Brand Watch" or "Market Monitoring X" (`:112-120`) skip the classifier guard and the CE tier, and the LLM judge gets a brand- or market-specific prompt (`:474-520`; see 2.2). On sites with `BRAND_RELATION_DECISIONS` set, brand topics take the separate brand decision path first (`docs/BRAND_RELEVANCE_SAAS_VS_MONOLITH.md`); bugfixing does not set it. The brand mention gate (`brand_mention_gate.apply`, `automated_ingest_service.py:640-649`) can change a brand topic's result when a site configures it.

**Spec-reuse notes.**
- **Calibrate the band against the real score distribution.** The DeBERTa classifier is bimodal (~0.04 / ~0.94), so combined scores landed at ~0.24/~0.82, always outside the old 0.35–0.65 band, which made the LLM fallback dead code until the band was widened (comment at `:832-836`).
- `LLM_FALLBACK_THRESHOLD = 0.3` (`:49`) is a dead legacy constant, and the docstring of `score_article_relevance` still says "0.3-0.7"; the confident band above is the real gate.

## 2.2 Context-Aware LLM Judge Prompt

**Problem.** A generic "is this article relevant to topic X?" prompt fails in two symmetric ways: internal monitor labels (`"Brand Monitoring Wiley"`) are not literal article subjects, so real brand coverage under-scores; and theme topics get flooded by locally-true-but-immaterial items.

**Mechanism.** The LLM judge prompt is *reshaped by topic type*:
- A regex on the topic name (`^Brand Monitoring\s+(.+)$`) extracts the watched entity and injects a **brand rule**: an article primarily about the company — or its products, named competitors, or sector — scores ≥ 0.7; coincidental name collisions score 0.0–0.2.
- Theme topics instead get a **materiality rule**: purely local / single-institution items are demoted to 0.1–0.3. Brand topics deliberately skip this (company-specific items *are* the signal).
- The topic's configured keywords are threaded into the prompt ("Key entities / search terms: …") so the judge sees what the analyst actually means by the topic — this fixed a bug where the LLM judged against the literal topic label only.
- Output contract is a single bare number 0.0–1.0, parsed with a lenient number regex because Bedrock models prefix prose.

**Where.** `app/services/hybrid_relevance_service.py:290-360` (`_compute_llm_score`); keyword threading from `app/services/automated_ingest_service.py:420`.

**Spec-reuse notes.** Whenever an LLM judges against an internal label, the spec must state what extra context (entity extraction, keyword list, materiality rules) is injected — a bare label is never enough. See memory `project_relevance_scorer_brand_bug` for the incident that produced this pattern.

## 2.3 Persisted Alignment Score as Universal Downstream Filter

**Problem.** With recall-first collection (1.3), stored articles include noise. Every customer-facing surface needs one consistent way to see only on-topic material.

**Mechanism.** Ingest persists the cascade score to `articles.topic_alignment_score` (plus `relevance_score`, `keyword_relevance_score`, per-model audit fields). The canonical read is `get_relevant_articles_for_topic()`: `topic = ? AND analyzed = TRUE AND topic_alignment_score > min_alignment`, ordered by alignment. Real on-topic articles score 0.9–1.0, feed noise scores ~0.0, so a modest floor separates cleanly.

**Where.** Score mapping `app/services/automated_ingest_service.py:465-508`; canonical filter `app/database_query_facade.py:1129` (default floor 0.3). Brand Watcher paths use 0.4, often `COALESCE(bac.relevance_score, a.topic_alignment_score) >= 0.4` (e.g. `brand_watcher_routes.py:2803`); topic reports use 0.7 for "strongly on-topic" (`topic_report_service.py:503`).

**Spec-reuse notes.**
- **Rule for specs:** any customer-facing article selection MUST filter on `topic_alignment_score` (prefer `get_relevant_articles_for_topic`). This is standing policy (memory `wiley_topic_collection_noise`).
- **Gotcha:** floors are inconsistent and hard-coded per consumer (0.3 / 0.4 / 0.7) with no central config. A spec touching several consumers should state which floor applies where.

**Update 2026-09-14.** The filter now lives in the data layer instead of in each consumer: `app/services/article_visibility.py` (`readable_clause` / `readable_sql` / `is_readable`, floor 0.4, unscored rows pass) is applied inside the facade readers (`get_recent_articles_by_topic`, `search_articles` with `readable_only=True`, `get_articles_by_topic`, bias and future-signal readers) and inside both pgvector searches. Readers that need the rejects (training, audit) opt out explicitly. Before this, Auspex chat, deep research, the Auspex tools and the MCP tools read the raw store while the views filtered, and an assistant reading a brand topic through MCP saw 389 rows the dashboard showed none of. The MCP dispatcher keeps a result-level gate as a backstop.

## 2.4 Sample-Count Bootstrap Routing

> **Not on the live ingest path (checked 7 October 2026).** Live ingest labels articles with one LLM call (`_analyze_article_content_async`, `automated_ingest_service.py:1535-1639`). This routing is reached only through the sync `analyze_article_content`, used by the `/test-process-article` debug route and two scripts, and through the training dashboard. On `test`, `enrichment_training_samples` last grew on 3 February 2026, and none of the 12,768 approved rows first seen in the 90 days to 7 October has `enrichment_sources` set. The bootstrap model default is `bedrock-kimi-k2-5` (`training_bootstrap_service.py:57`), not gpt-5.4-mini. The section is kept as a pattern description.

**Problem.** A freshly-added topic has no trained local-model coverage, but needs quality enrichment immediately — and needs to accumulate training data so the free local model can eventually take over.

**Mechanism.** Per topic × field, route by accumulated training-sample count:

```mermaid
flowchart TB
    A[Enrichment request for topic T, field F] --> Q{"training_sample_counts(T,F) >= 500 ?"}
    Q -- yes --> D["DeBERTa local model (free)"]
    Q -- no --> G["GPT bootstrap (gpt-5.4-mini)"]
    G --> S["Store response as training sample<br/>(enrichment_training_samples upsert)"]
    S --> CNT[Bump sample counts]
    CNT -.->|counts reach 500| Q
    D --> OUT[Field value + confidence]
    G --> OUT
```

- `DEBERTA_THRESHOLD = 500` samples per field; counts cached 60 s.
- Every GPT bootstrap call double-writes: the answer *and* a training sample (`ON CONFLICT (article_uri, field_name) DO UPDATE`). Bootstrapping 500 samples for a topic costs ~$0.75.
- A routing-status API exposes per-field `ready | bootstrapping` with progress %, powering the training dashboard.
- Readiness tiers for the retrain trigger: `min_per_class = 50`, `finetune_min = 500`.

**Where.** `app/services/hybrid_enrichment_service.py:54` (threshold), `:119-236` (routing); `app/services/training_bootstrap_service.py:109` (bootstrap + store), `:36-42` (thresholds).

**Spec-reuse notes.** This is the general "expensive teacher trains cheap student in production" pattern — the same shape used for the relevance classifier retrain (memory `project_relevance_retrain_ledger`). Specs introducing a new classification field should define: the label ontology, the bootstrap model, the sample threshold, and where the routing status is surfaced.

## 2.5 Confidence-Gated Field Merge

> **Not on the live ingest path (checked 7 October 2026).** Same status as 2.4: this merge runs only in the sync `analyze_article_content`. Every approved article's labels come from the LLM analysis call.

**Problem.** Even a trained local model has shaky individual predictions (the 15-way `future_signal` head sits at ~0.51 accuracy). Per-prediction, don't trust a weak softmax; per-article, the LLM has to run anyway for generative fields (summary, explanations).

**Mechanism.** One DeBERTa forward pass predicts all four classification fields (sentiment, time_to_impact, driver_type, future_signal) with softmax-max as confidence. Fields with confidence ≥ 0.6 are accepted from the SLM; the rest are left for the LLM analyzer (2.8) to fill alongside summary/explanations. A per-field `enrichment_sources` map records which model won (`deberta` / `gpt`), and `_enrichment_method` is stamped `hybrid_slm(fields...)` for audit.

**Where.** Gate: `app/services/automated_ingest_service.py:289-320` (threshold hard-coded at `:298`). Model: `app/services/enrichment_service.py` (singleton, lazy-load, HF-hub fallback); multi-task head defined in `scripts/train_enrichment_model.py:129-213`. Label counts must match `models/enrichment_model/final/model_config.json` — sentiment:4, time_to_impact:6, driver_type:5, future_signal:15.

**Spec-reuse notes.**
- Confidence is **raw softmax, uncalibrated** — the 0.6 cut is validated observationally via the confidence telemetry (2.9), not by calibration. A spec relying on this gate for a new field should require a 24 h telemetry review after launch.
- **Gotcha:** the 0.6 appears twice, independently — the live gate (`automated_ingest_service.py:298`) and the stats SQL (`training_routes.py:197`). Changing one does not change the other.

## 2.6 Retrain → Hot-Swap → Rollback Loop

> **Dormant for the enrichment classifier (checked 7 October 2026).** No new training samples since 3 February 2026 (see 2.4). The loop shape still applies to the relevance classifier, which is live.

**Problem.** Close the loop so the local model improves as GPT bootstraps new topics — with zero-downtime deployment and a safe rollback.

**Mechanism.**

```mermaid
flowchart LR
    C[Bootstrap samples accumulate] --> R{"Readiness:<br/>total >= 500 and topic ready"}
    R --> T["trigger_finetune → training_runs row"]
    T --> E["Export: pivot samples, drop incomplete,<br/>cap 3000/topic, drop rare labels,<br/>80/10/10 split"]
    E --> TR["Train multi-task DeBERTa<br/>(CPU, 3 epochs, 2h timeout)"]
    TR --> FIN["Finalize: metrics parsed, run completed"]
    FIN --> HS["Hot-swap: final → backup, new → final,<br/>load_models(force_reload) on live singleton"]
    HS -.-> RB["Rollback: backup → final, force reload"]
```

**Where.** `app/services/finetuning_service.py` — readiness `:82`, trigger `:123`, export subprocess `:258`, train subprocess `:283`, hot-swap `:509`, rollback `:574`. API: `app/routes/training_routes.py` (`/trigger-finetune`, `/runs/{id}/deploy`, `/rollback`).

**Spec-reuse notes.**
- Hot-swap works because model access goes through a singleton with `force_reload` — any new local model should follow the same loader shape.
- **Gotchas:** training runs in a bare daemon thread (a process restart orphans `status=running` with no recovery — a spec productionizing this needs a task queue). Label mappings are **data-driven at export time** (rare labels dropped, near-duplicate labels survive), which is why `future_signal` has messy labels; curate the ontology upstream, not in the exporter. The trainer's default output dir is the LIVE model dir (memory `project_relevance_retrain_ledger`).

## 2.7 Ontology-Constrained Output Validation

**Problem.** LLMs put out-of-vocabulary garbage in classification fields (a sentiment value in `future_signal`, invented categories, `"N/A"`), which poisons every downstream aggregation.

**Mechanism.** Immediately after parsing, every classification field is validated against the same option lists that were injected into the prompt. Out-of-vocabulary values are coerced: `future_signal`/`category` → `"Other"` (for `future_signal` the original value goes into the explanation only when the explanation is empty); `sentiment`/`time_to_impact`/`driver_type` → `""`. The analysis cache key includes a hash of the categories list (`{uri}_{model}_{categories_hash}`), so the same article analysed under a different category list does not reuse the cached answer.

**Where.** `app/analyzers/article_analyzer.py:481-535` (`_validate_analysis_fields`); cache key `:197`, `:308` (commit `83fecd57`).

**Gotcha (7 October 2026).** A blanked `sentiment` passes the parser's "required field" check, because validation runs after parsing, so a row can be stored with `sentiment = ''`.

**Spec-reuse notes.** The pair "inject the closed vocabulary into the prompt AND validate the answer against it" should appear in any spec with enum-typed LLM output. **Gotcha:** the fallback sentinel is inconsistent (`"Other"` vs `""`) — downstream must treat both as unclassified; a new field should pick one convention and say so.

## 2.8 Labeled-Field Extraction (line format, not JSON)

**Problem.** Smaller/older models are unreliable at emitting valid JSON for a 14-field schema; one bad character loses the whole result. A line-oriented `Key: value` format degrades gracefully — a malformed line is one missing field, not a total parse failure.

**Mechanism.** The content-analysis prompt ends with a rigid "Format your response as follows:" block listing every key. The parser splits on newlines, treats any line with a colon as a new key and following lines as continuation, tolerates markdown decoration and heading aliases, and normalizes labels to snake_case. Four fields are required (Title, Summary, Category, Sentiment, `CRITICAL_FIELDS`); a reply missing one is retried, up to three attempts in all. The other fields are filled with "" and a warning. Summary length is enforced afterwards (cut at 120% of the configured word count, 60 words for auto-ingest).

The live prompt (`data/prompts/content_analysis/current.json`, version 1.0.8 on bugfixing) asks for 16 lines, including Political Bias and Factuality. Ingest stores neither: the `bias` and `factual_reporting` columns come from the MBFC table.

**Where.** `app/analyzers/article_analyzer.py` (commit `83fecd57`) — retry loop `:230`, `CRITICAL_FIELDS` `:330`, summary trim `:262`, parser `parse_analysis`; prompt default `app/analyzers/prompt_templates.py`.

**Spec-reuse notes.**
- Choose per task: labeled-field for many-field extraction on cheap models; JSON with robust extraction (7.6) for nested structures on strong models.
- Prompts are runtime-editable through the versioned `PromptManager` (`app/analyzers/prompt_manager.py`), which splits each prompt at the literal marker `REQUIRED OUTPUT FORMAT:` (`:216-220`) and shows only the text above it as editable. **The live content-analysis prompt does not contain that marker** (it says "OUTPUT FORMAT"), so on bugfixing the output contract is not locked and a dashboard edit can break the parser. Server-side enforcement is WP6c of `docs/pipelines/08_INGEST_FIX_SPEC.md`, not yet built.
- **Gotcha:** a value line containing a colon mid-explanation is misparsed as a new key; keep explanations colon-free in prompt examples.

## 2.9 Confidence Telemetry & Cost-Savings Accounting

**Problem.** "The cheap model handles most of it" must be provable and monitorable per topic, or gates silently rot (see 2.1's dead-band incident).

**Mechanism.** Every scoring decision writes a row to a rolling 24 h readings table — `relevance_confidence_readings` (topic, score, per-model scores, method, ce_score) and `enrichment_confidence_readings` (topic, field, confidence). Pruning is **probabilistic**: ~1% of writes delete rows older than the window, avoiding a cron job. Stats endpoints aggregate per topic/field: averages, method breakdown, % above threshold. A `/cost-savings` endpoint derives local-vs-LLM split from the method names and estimates savings at a flat $0.001/article.

**Where.** `app/routes/training_routes.py` — trackers `:86-297` (enrichment), `:304-523` (relevance); cost-savings `:1912`. Relevance readings are recorded on the live path (`automated_ingest_service.py:620-637`). Enrichment readings are recorded only by the sync path of 2.4–2.5, so that table no longer fills from ingest.

**Spec-reuse notes.**
- The probabilistic-prune trick (write-triggered, ~1% chance) is the standard way we keep rolling windows without schedulers — reuse it.
- The cost-savings figure is directional, not billing truth — authoritative spend is the `llm_usage_log` ledger (7.3). Cost-savings = relevance methods; DeBERTa Confidence = enrichment; "0 LLM" on one does not mean no fallback on the other (standing confusion, see memory).

---
# Part 3 — Semantic Retrieval

## 3.1 pgvector ANN Store with Metadata Pre-Filter

**Problem.** Semantic recall over articles without a separate vector database — one source of truth, ACID, and native SQL metadata filtering in the same query.

**Mechanism.**
- Embeddings: `microsoft/deberta-base` served by the local `deberta-encoder.service` on `127.0.0.1:8001` (`DEBERTA_ENCODER_URL`), 768-d, stored in `articles.embedding vector(768)`. The client posts `{title, description, content}` to `/encode` and requires a 768-element list back. Input (`build_article_encoder_input`): the real title as its own field; content starts with `"Tags: …"`, then the article's `raw` text, else its summary, truncated to 8,000 tokens (counted locally with the tiktoken `text-embedding-3-small` tokenizer; nothing is sent to OpenAI). On live ingest `raw` is the collector's content when it is over 200 characters, otherwise the scraped page, and the tags are the analysis model's tags only: the collection-time matched keywords the code comments mention are dropped before analysis (see the gotcha below). Live ingest embeds only approved articles, as its last step.
- Search: `(embedding <=> CAST(:q AS vector)) AS score ... ORDER BY ... LIMIT :n` — cosine **distance** (see 3.5). Metadata filters (`topic`, `$and`, `$gte/$lte` on dates) compile to SQL predicates applied *before* ANN ordering.
- Index: HNSW `vector_cosine_ops` (`articles_embedding_hnsw_idx`, m 16, ef_construction 64). pgvector 0.6.0 starves filtered HNSW queries, so below `PGVECTOR_EXACT_SCAN_MAX` (40,000) matching rows the store runs an exact scan instead. Async variant uses an asyncpg pool with sync fallback.
- Wildcard query (`"*"`/`""`) skips embedding and returns filtered rows by recency — the same API serves both semantic and "just filter" calls.

**Where.** `app/vector_store_pgvector.py` — encoder client `_encode_fields` and `build_article_encoder_input` near the top, `upsert_article_async` for the ingest write, exact-scan switch in the search functions. The module docstring was corrected on 7 October 2026 to describe the 768-d encoder. `app/vector_store.py` is a compatibility shim (ChromaDB fully removed; `get_chroma_client()` raises `NotImplementedError`).

**Spec-reuse notes.**
- **No cloud fallback, by design.** There is no OpenAI path and no random-vector fallback; a 1536-d or random vector would corrupt every cosine search. Every monolith tenant with this file, wiley included, runs the local 768-d encoder. The OpenAI 1536-d path and its random-vector gotcha are gone.
- **Gotcha: every write path swallows encoder failures.** `upsert_article_async` (ingest) and the sync `upsert_article` (manual research) both catch their own exceptions and only log. The article stays approved with a NULL embedding, the batch counter `vector_indexed` still counts it, and nothing retries it. Only the encoder client `_encode_fields` raises. `app/tasks/embedding_backfill.py` re-embeds NULL rows but is scheduled nowhere; someone has to run it by hand, it has no status filter, so it also embeds rejected rows, and it embeds title plus summary only. Automatic retry is WP5b of `docs/pipelines/08_INGEST_FIX_SPEC.md`, not yet built.
- **Gotcha: matched keywords never reach the tags.** `keyword_monitor.py` stamps `_matched_keywords` on each collected article, and `_merge_matched_keyword_tags` (`automated_ingest_service.py:31-45`) would append them to the model's tags, but the keyword monitor builds a fresh dict for ingest without that key (`keyword_monitor.py:1373-1390` at commit `83fecd57`). So the merge has nothing to add, and neither the tags nor the embedding carry the search term. Passing them through is a WP7 item of the fix spec.
- Two embedding spaces coexist on the monolith: retrieval (DeBERTa 768-d, shared with the saas `article_embeddings` store) and ingest relevance (`all-MiniLM-L6-v2`, 384-d, used only for topic-vs-article similarity). saas adds a third, multilingual E5 at 1024-d. They are **not interchangeable**; a spec must name which space it uses.

## 3.2 Overfetch + Cross-Encoder Rerank

**Problem.** Bi-encoder cosine top-k loses precision on asymmetric queries ("which articles answer this question" ≠ "which articles look like this question"). A cross-encoder jointly scores (query, candidate) pairs to recover precision on a shortlist.

**Mechanism.**

```mermaid
sequenceDiagram
    participant C as Caller
    participant R as reranker.py
    participant V as pgvector
    participant CE as BGE-reranker-v2-m3
    C->>R: overfetch_limit(top_k=10)
    R-->>C: 50 (min(max(k*5, k), 200)) — or k if disabled
    C->>V: ANN search LIMIT 50 (+ metadata filter)
    V-->>C: 50 candidates (cosine order)
    C->>R: rerank(query, candidates, top_k=10)
    R->>CE: predict (query, "title. summary") pairs, batched, in thread
    CE-->>R: scores
    R-->>C: top 10 by rerank_score (higher = better)
    Note over R,C: any failure → return input slice unchanged (cosine order)
```

**Key parameters** (all env): `RERANK_ENABLED` (default **false**), `RERANK_MODEL` = `BAAI/bge-reranker-v2-m3`, `RERANK_OVERFETCH_FACTOR=5`, `RERANK_MAX_CANDIDATES=200`, batch 32, model `max_length=512`.

**Where.** `app/retrieval/reranker.py` — `overfetch_limit :69`, `rerank :142`, `score_pair :312` (single-pair sigmoid, shared with the relevance CE tier 2.1), `assign_exclusive :211` (margin-based exclusive article→scenario assignment, used by Forecast Assessment). Wired into every Auspex vector path (`auspex_tools.py:200`, `auspex_service.py:1163`, `:1276`) and Market Signals (`market_signals_routes.py:71` — reranks by a synthesized framing query so token-budget truncation keeps the signal-rich head).

**Spec-reuse notes.**
- The idiom for callers is always the same three lines: `fetch_k = overfetch_limit(limit)` → vector search with `fetch_k` → `rerank(..., top_k=limit)`. Copy it verbatim.
- Graceful degradation is a feature: rerank failure returns cosine order with no `rerank_score` key — callers must sort on `rerank_score` *with fallback*, minding 3.5.
- **Gotchas:** reranking is OFF by default, so cosine-order bugs are live in production; the CE truncates at 512 tokens despite a 4000-char text cap (long-body signal is lost); `rerank()` scores are raw logits (ordering only) while `score_pair()` is sigmoid [0,1] — never compare them.

## 3.3 Query Routing & LLM Query Expansion

**Problem.** Different query shapes (temporal trends, entity lookups, broad concepts, multi-facet questions) retrieve poorly through a single embedding.

**Mechanism.**

```mermaid
flowchart TB
    Q[User query] --> CLS["QueryRouter.classify_query<br/>(keyword tables + entity regex)"]
    CLS -- temporal --> T["SQL fetch, fetch_limit = min(limit*4, 2000),<br/>topic-balanced sample"]
    CLS -- cross-topic semantic --> X["Proportional fan-out (3.4)"]
    CLS -- single-topic --> S{"Simple? (<=5 words / short / no connectives)"}
    S -- yes --> D[Direct vector search + rerank]
    S -- no --> EXP["LLM expansion: gpt-5.4-mini emits 3-5 sub-queries (JSON array)"]
    EXP --> M["Search each sub-query, per_query = max(10, limit/n)"]
    M --> DD["Dedup by URI, sort by rerank_score (fallback similarity)"]
    T & X & D & DD --> OUT[Candidates]
```

Also upstream of routing: pasted-template detection — messages > 500 chars with ≥ 2 instruction markers get a cheap LLM pass to extract the real search intent before anything is embedded.

**Where.** `app/services/auspex_service.py` — router `:841-1365`, classification `:883`, smart search `:1215`, expansion `:1326`, intent extraction `:2598`. Expansion failure → `[original_query]`; per-topic search exceptions counted as zero, never fatal.

**Spec-reuse notes.** The gate "only pay for expansion when the query is complex" and the fallback ladder (expanded → direct → SQL keyword search) are the reusable parts. In the chat path, if vector retrieval yields < 10 articles the whole strategy falls through to an LLM-generated structured SQL search (`:3051`) — a spec adding retrieval should define its own equivalent floor.

## 3.4 Cross-Topic Proportional Fan-out

**Problem.** "All Topics" semantic search must not let one large topic drown the others, and per-topic searches should run concurrently.

**Mechanism.** `calculate_topic_allocations` gives every topic `MIN_PER_TOPIC=10` then splits the remaining budget proportionally to corpus size; per-topic searches (each with its own overfetch + rerank) run under `asyncio.gather(return_exceptions=True)`; results dedup by URI and merge.

**Where.** `app/services/auspex_service.py:943-978` (allocation), `:1090-1147` (fan-out + merge).

**Spec-reuse notes.** The min-quota + proportional-remainder allocation is the house pattern for any per-topic budget split (also used by the temporal path and sampling strategies). **Gotcha:** the merge sort at `:1142` orders by raw `similarity_score` descending — which is a *distance* (see 3.5) — so the non-reranked merge path is inverted. Fix or avoid copying that sort.

## 3.5 Distance-vs-Similarity Convention (standing gotcha)

**Problem.** `search_articles` returns cosine **distance** (0 = identical … 2 = opposite) in a field that callers store as `similarity_score`. The name lies, and callers have handled it inconsistently — this is the single most recurring correctness bug in retrieval code.

**Rules for all new code / specs:**
1. Convert at the boundary: `sim = 1.0 - float(score)` immediately after search, and name the variable for what it holds (pattern done right: `bw_incident_enrichment.py:54,289` with `VECTOR_MIN_SIMILARITY = 0.55`).
2. `rerank_score` is always higher-is-better; raw `score` from pgvector is always lower-is-better.
3. Thresholds must state their space: `theme_proposer.py` keeps `distance <= 0.85`; story clustering keeps `distance <= 0.008` (sim ≥ 0.992) — both are distance thresholds by design.
4. Sorting `similarity_score` descending without conversion is a bug (live instances: `auspex_service.py:655, 673, 731, 786, 1142, 1250` fallback path).

---

# Part 4 — Auspex & Deep Research Agents

Two agents share one retrieval/sampling substrate: **Auspex Chat** (single-shot, tool-augmented, streaming) and **Deep Research** (six-phase autonomous pipeline). The saas backend has a third relative — the bounded tool-loop assistant in `saas.aunoo.ai/app/auspex/` — which follows the same patterns.

## 4.1 Single-Pass Tool-Augmented Chat

**Problem.** Answer arbitrary news questions grounded in the private article DB, with citations, at chat latency — no multi-step agent loop.

**Mechanism.**

```mermaid
sequenceDiagram
    participant U as User
    participant A as AuspexService
    participant R as Retrieval (3.x)
    participant L as LLM
    U->>A: message
    A->>A: compact history if over budget (keep last 6 turns, summarize rest)
    A->>A: intent + depth classification → modular system prompt
    alt message contains URLs
        A->>A: look up URLs (DB → external → Firecrawl), inject as assistant block
    end
    alt plugin tool matches (fuzzy >= 0.5) and returns >200 chars
        A-->>U: plugin analysis is the final answer (LLM skipped)
    else
        A->>R: hybrid retrieval (route → vector → rerank → sample)
        R-->>A: articles (cached for chart reuse)
        A->>A: inject [TOOLS] context as assistant message
        A-->>U: stream ARTICLE_STATS marker, chart markers
        A->>L: single synthesis call (streaming)
        L-->>U: streamed answer with [title](url) citations
    end
```

Key details: tool/context results are injected as **assistant** messages, never system, so they can't override system instructions; everything except pure greetings triggers retrieval ("the database should always be searched"); retrieved articles are cached on the service (`_last_chat_articles`) so a follow-up chart request doesn't re-run the search; structured data rides the SSE text stream as HTML-comment markers (`<!-- ARTICLE_STATS:...:END_STATS -->`) that the frontend demultiplexes.

**Where.** `app/services/auspex_service.py:1739-2008` (`chat_with_tools`); prompt assembly `:100-476` + `:2010` (org profile, topic ontology, tools status, content-separation rule); retrieval cascade `:2718-3451`.

**Spec-reuse notes.** The intent/depth classifier → modular prompt assembly (quick/standard/deep format blocks) is the cheap alternative to an agent loop — reuse it before reaching for multi-step. SSE marker multiplexing is the house convention for mixing structured payloads into a token stream.

## 4.2 Six-Phase Deep Research Pipeline

**Problem.** Produce a comprehensive, multi-objective, cited report autonomously — with observable progress, per-stage timeouts, and graceful partial failure.

**Mechanism.**

```mermaid
flowchart TB
    Q[Research question] --> P0["0 Exploration (30s):<br/>sample 50 diverse articles, extract concrete themes"]
    P0 --> P1["1 Planning (30s):<br/>objectives + search queries grounded in themes"]
    P1 --> P2["2 Searching (180s):<br/>6 parallel strategies + planner queries"]
    P2 --> P25["2.5 Relevance gate (120s):<br/>cheap-LLM batch judge, filter < 0.6 (4.6)"]
    P25 --> P3["3 Synthesis (300s):<br/>batched map-reduce, index-anchored citations (4.7)"]
    P3 --> P4["4 Writing (120s):<br/>9-section report, pre-built citation list (4.8)"]
    P4 --> REF{"Coverage >= 0.7<br/>or 2 iterations?"}
    REF -- no --> P2
    REF -- yes --> OUT[Report + SSE done]
    P0 & P1 & P2 & P3 & P4 -. timeout/exception .-> PARTIAL["yield partial_results, stop gracefully"]
```

- Every stage is `asyncio.wait_for`-bounded and SSE-reports weighted progress (5/10/35/30/20%).
- The six parallel search strategies: semantic vector, **stratified temporal** (30% last-7d / 40% 8–30d / 30% 31–90d), category×bias, quality sources, future signals, cross-topic recent. Each article is tagged `_search_strategy` / `_objective_id` for later attribution.
- Config: `max_articles=500`, `articles_per_query=100`, `synthesis_batch_size=50`, `relevance_threshold=0.6`, `max_refinement_iterations=2`, `min_coverage_threshold=0.7` — overridable per request or via workflow YAML.

**Where.** `app/services/deep_research_service.py` — orchestrator `:275-481`, config `:134-238`, searching `:719-1047`, synthesis `:1289`, writing `:1746`.

**Spec-reuse notes.** The phase contract (bounded stage → SSE progress dict → partial-results on failure) is the template for any long-running generation feature. Note synthesis caps at 200 articles even when search collects 500 — the tail informs stats and sampling only; state such caps explicitly in specs (the "no silent caps" rule).

## 4.3 Corpus Exploration Before Planning

**Problem.** LLM planners generate abstract queries ("emerging trends in X") that embed poorly and return zero hits against a concrete news corpus.

**Mechanism.** Before planning, sample 50 diverse articles from the corpus, have a cheap model extract 5–10 **concrete themes** (specific entities, not abstractions), and inject sample titles + themes into the planner prompt with hard rules: queries MUST reuse words from actual titles; NO abstract concepts; NO year numbers. The planner is thereby grounded in what the corpus actually contains.

**Where.** `deep_research_service.py:483-540` (exploration), `:613-663` (theme extraction), `:2087-2157` (injection); reinforced by `data/auspex/agents/research_planner.md` with good/bad query examples.

**Spec-reuse notes.** Generalizes to any generate-then-retrieve flow: **show the generator a sample of the searchable space before letting it write queries.** Cheap (one mini-model call) and eliminates the most common deep-research failure (empty retrieval).

## 4.4 Context Budgeting: Cluster → Diversify → Compress → Fill

**Problem.** Fit the most useful articles into a model's context window — without near-duplicate redundancy, without monoculture (one category dominating), and without overflow.

**Mechanism.**

```mermaid
flowchart LR
    A[Candidate articles] --> C{"count > 2x budget?"}
    C -- yes --> CL["Cluster near-dupes (overlap 0.5, size <= 5),<br/>keep best representative"]
    C -- no --> DV
    CL --> DV["Diversify: 60% by category quota,<br/>25% by sentiment, rest by similarity"]
    DV --> CP["Compress each article:<br/>relevance-tiered title truncation,<br/>2 key sentences, trimmed metadata,<br/>URI/URL always preserved"]
    CP --> BF["Budget-fill: add until token estimate exceeds budget"]
    BF --> CTX[Context block]
```

- Budget allocation ratios depend on query type and window size: mega-context models (≥ 500k) give 82–87% of the window to articles; standard models 60–75%. The context manager is re-instantiated per request with the actual model's window.
- Token estimation: 4 chars/token, tightened to 3 on Bedrock-routed models.
- Citation limits clamp to [5, 300], default 25.

**Where.** `app/services/auspex_service.py` — `OptimizedContextManager :479-838`, selection pipeline `:740-798`, compression `:569-599`, model-window table `:4010-4044`.

**Spec-reuse notes.** The order matters and is the reusable insight: dedup before diversity (or clusters eat the quota), diversity before compression (or you compress articles you'll drop), compression before fill (or the estimate is wrong). Compression must never strip `uri`/`url` — they're needed for citation links.

## 4.5 Pluggable Sampling Framework

**Problem.** Chat, deep research, and newsletters all need "pick N articles from M" with different priorities — as named, swappable presets rather than bespoke loops.

**Mechanism.** `app/services/sampling/` defines composable **filters** (topic, date, bias deviation, factuality tier, quality gate, near-dup Jaccard), **scorers** (source quality tiers, recency exponential decay with 3-day half-life, content quality, inverse-frequency diversity, semantic similarity — all 0–100), **strategies** (recency, quality, diversity round-robin, topic-balanced, semantic, weighted composite; default `recency_diversity` = 70% recent + 30% diversity fill), and a **registry** of named presets (`all_topics_default`, `quality_first`, `newsletter`, …) loadable from YAML. A pipeline runs filters in sequence (short-circuit on empty) then the sampler.

**Where.** `app/services/sampling/{strategies,filters,scorers,registry,pipeline}.py`; preset selection `registry.py:284`; deep-research composite use `deep_research_service.py:1250-1287` (cross-topic: TopicBalanced 0.4 / Semantic 0.3 / Diversity 0.3; single-topic: Semantic 0.4 / Quality 0.35 / Diversity 0.25; exception → simple truncation).

**Spec-reuse notes.** New features should reference a preset by name (or define one) instead of inventing selection logic — this is the designed extension point. **Gotcha:** four overlapping diversity mechanisms exist (this framework plus two legacy `_select_diverse_articles` and `ensure_diversity`); new code should use the framework only.

## 4.6 LLM Relevance Gate (batch judge before synthesis)

**Problem.** Vector recall pulls tangential articles (wrong geography, wrong entity, wrong era); feeding them to flagship-model synthesis wastes the expensive tokens and dilutes the report.

**Mechanism.** A cheap model scores articles **in batches of 10** (3 concurrent batches, temp 0.1) against the research question, returning per-article `score + reasoning`; articles below 0.6 are dropped before synthesis. Failure-safe: on parse/timeout errors, articles get a neutral 0.5 and are **kept** (an unavailable judge must not empty the pipeline). Cross-provider model fallback is built in.

**Where.** `app/services/relevance_scorer.py` (batch `:50`, threshold applied at `deep_research_service.py:369-414`); model env `RELEVANCE_MODEL`, default `gpt-5.4-mini` → Bedrock Haiku on this tenant.

**Spec-reuse notes.** This is the runtime (per-question) sibling of the ingest-time cascade (2.1) — use it whenever candidates were retrieved for an *ad-hoc* question that stored alignment scores can't answer. Batch-of-10 with per-article numbered output is the cost sweet spot; fail-open (keep on error) is the correct default for a filter feeding a later human-reviewed stage.

## 4.7 Batched Map-Reduce Synthesis with Index-Anchored Citations

**Problem.** 200+ articles exceed one synthesis call, and findings must trace to real source articles — an LLM asked to quote URLs will mangle or invent them.

**Mechanism.**

```mermaid
flowchart TB
    ART["Prioritized articles (enriched first, cap 200)"] --> B1["Batch 1 (50) as indexed JSON"] & B2[Batch 2] & BN[Batch N]
    B1 & B2 & BN --> MAP["MAP: per-batch LLM (gpt-5.4, JSON mode, 60s)<br/>findings cite article_indices, never URLs"]
    MAP --> RED["REDUCE: resolve indices via article_refs map<br/>(+ title-substring fallback), group by objective,<br/>confidence roll-up, key_points_with_citations"]
    RED --> CRED["Credibility: unique cited count → high/medium,<br/>reliability = min(1, cited/50)"]
```

- The map prompt hands each batch as `{index, title, url, summary[:500]}` and demands findings referencing `article_indices` + `article_titles`. Fabricated indices simply fail to resolve in reduce — hallucination becomes a no-op instead of a bad link.
- Per-batch timeout/JSON errors skip that batch; the pipeline continues with what succeeded.
- Global metadata stats (sentiment/category/signal counts) are computed once in code over all articles — the LLM narrates, it never counts.

**Where.** `deep_research_service.py:1289-1568` (map), `:1570-1696` (reduce).

**Spec-reuse notes.** **Index-anchored citation is the house answer to citation hallucination** — give the model small integers, resolve them yourself. Combine with 4.8's writer-side defenses. "The LLM never does arithmetic/counting; code computes stats, the model narrates them" is a rule worth restating in any analytics-narration spec.

## 4.8 Layered Hallucination Defenses

**Problem.** LLMs fabricate URIs, invent sources, and over-claim when retrieval comes back thin. No single defense suffices.

**Mechanism — five layers, outermost first:**
1. **Prompt-level:** core prompt mandates "if no articles found, state this — never hallucinate"; entity questions are verified against both vector and SQL stores before answering, with an explicit "0 articles" response when truly absent.
2. **Input-level:** synthesis receives indexed article objects, and the writer receives a pre-built numbered citation list of real titles+URLs (assembled to 75, sliced to 50 in the prompt) — the model is never asked to remember a URL.
3. **Reference-level:** index-anchored citations (4.7) make fabricated references unresolvable.
4. **Output-level:** post-hoc source attribution regex-locates the References section and tags each line `*(internal)*`/`*(web)*` from a URL→source map, with domain-level fallback.
5. **Ledger-level (observer agents):** LLM-echoed URIs are normalized and validated against the exact candidate set that was in the prompt (5.2).

**Where.** `auspex_service.py:196-199, 419, 2903-2931, 3041-3045`; `deep_research_service.py:1995-2085`; writer contract `data/auspex/agents/report_writer.md`.

**Spec-reuse notes.** Specs for any citing feature should state which layers apply. Minimum bar for anything user-facing: layers 2 + 3 (never ask a model to reproduce a URL; always resolve references from your own map).

## 4.9 Coverage-Gap Refinement Loop

**Problem.** The first search pass may not cover all research objectives; blind iteration wastes money.

**Mechanism.** After synthesis inputs are gathered, a cheap model scores per-objective coverage 0–1 and lists gaps with suggested queries. If overall coverage < 0.7, the suggestions become new (internal-preferred) queries, results are appended and deduped, and the loop repeats — at most 2 iterations. Termination is therefore "measured coverage ≥ threshold OR iteration cap," never "the model feels done."

**Where.** `deep_research_service.py:976-1038` (loop), `:2198-2294` (assessment), `:2296-2335` (query generation).

**Spec-reuse notes.** The reusable contract for any agentic retry loop: an explicit, cheap, *measurable* stop condition plus a hard iteration cap. Also note the adaptive source preference in the searching stage: once the parallel pass yields ≥ 150 internal articles, the planner's queries prefer internal over web (`:837`); refinement queries always target the internal store.

---
# Part 5 — Observer Agents & Screening

## 5.1 Natural-Language Signals Evaluated by LLM over Batches

**Problem.** Analysts want monitoring intent in plain English ("flag anything suggesting a competitor is about to acquire a rival"), not boolean keyword rules — evaluated on a schedule over a rolling article window, without re-reporting the same article twice.

**Mechanism.**

```mermaid
flowchart TB
    SCHED["Scheduler (60s poll):<br/>signal_instructions past next_run_at"] --> WIN["Fetch window: publication_date in last days_back,<br/>tenant/topic-scoped, ceiling 20000"]
    WIN --> SUPP["Subtract previously-alerted URIs<br/>(signal_alerts ledger, in SQL)"]
    SUPP --> STRAT{search_strategy}
    STRAT -- semantic --> VEC["pgvector: 'name + instruction + entities',<br/>top_k <= 200, + entity ILIKE catch-up"]
    STRAT -- recent/chunked --> BATCH
    VEC --> BATCH["Batches of 50 → LLM matcher<br/>(threat-analyst persona, JSON array out)"]
    BATCH --> VAL["Validate each match URI against<br/>candidate set (5.2); drop fabrications"]
    VAL --> SAVE["signal_alerts upsert (5.3) + tag SIGNAL_name"]
    SAVE --> ACT{"alerts >= alert_threshold?"}
    ACT -- yes --> OUT["Report (with timeline context) / email<br/>(new articles only) / podcast / Bluesky"]
```

- The matcher returns per-article `{article_uri, signal_detected, confidence, summary, reasoning, threat_level, recommended_action}`; empty array when nothing matches. Batch-level JSON errors never abort the run.
- **Window over cap:** the scheduled path fetches the *whole window* minus already-alerted URIs (ceiling 20000), not `LIMIT max_articles` — a former 1000-row cap silently hid most of high-volume windows (comment at `vector_routes.py:3959`).
- Reports get a situational timeline block (timeline_rollup) so they distinguish new vs ongoing, and a persona prefix scoping recommendations to actions *the reader* can take (never "governments should…" — standing policy, memory `project_recommendation_audience_scoping`).
- Multi-agent runs send ONE combined email, not per-agent emails.

**Where.** `app/routes/vector_routes.py` — endpoint + inline path `:3997-4906`, scheduled internal path `:5046+`, request model `:3938`; scheduler `app/tasks/observer_agent_monitor.py` (due query `:89`, next-run calc `:32`, 60 s loop `:225`). SaaS equivalent: `saas.aunoo.ai/app/agents/executor.py` (adds keyword/entity pre-filters before the LLM, per-plan article caps, always files a structured `AgentBrief` — quiet briefs cost no LLM call — and fans out by plan feature).

**Spec-reuse notes.**
- The saas executor is the cleaner reference implementation for new work (pre-filters → LLM only on survivors → structured brief → gated fan-out).
- **Gotcha:** the monolith's inline endpoint path and scheduled internal path duplicate the prompt/parse logic — fixes must land in both. Run status lives in an in-process dict (lost on restart).
- The LLM wrapper never raises — failures return a `"⚠️ …"` sentinel string that every consumer must check.

## 5.2 Hallucinated-URI Defense (candidate-set gate)

**Problem.** Models mangle URIs while copying them into match JSON (~10% — dropped trailing slashes, added/removed `www.`) and sometimes fabricate URIs entirely. Saving alerts under nonexistent URIs breaks repeat suppression permanently.

**Mechanism.** Before the LLM call, build `norm_uri_lookup = {normalize(uri): original_uri}` over the exact candidate set in the prompt. `_normalize_uri` lowercases, strips whitespace, trailing `/`, `http(s)://`, and leading `www.`. Every URI the LLM returns is normalized and looked up; a miss means the match is logged and **discarded**. The model cannot introduce a URI that wasn't in its input.

**Where.** `app/routes/vector_routes.py:3966-3977` (`_normalize_uri`), gates at `:4296-4302` and `:5336-5342`.

**Spec-reuse notes.** Mandatory for any feature where an LLM selects items from a list by identifier. The general form: **echo-validate every identifier an LLM returns against the set you gave it, after normalization.** Prefer small integer indices (4.7) where possible; use normalize-and-lookup when the identifier must be the URI.

## 5.3 Alert Ledgers: Upsert Dedup + Content-Identity Keys

**Problem.** Scheduled evaluations re-run every cycle while their trigger conditions stay true. Time-bucketed dedup keys re-fire the same alert every bucket; naive inserts duplicate rows. Alerts must be keyed on *what fired them*, and only genuinely new content may re-fire.

**Mechanism — three cooperating ledgers:**

```mermaid
flowchart LR
    subgraph Signal["Signal alerts (per instruction)"]
        SA["signal_alerts:<br/>ON CONFLICT (article_uri, instruction_id)<br/>DO UPDATE — one row = reported once"]
    end
    subgraph Adverse["Adverse alerts (per rule x brand)"]
        DK["dedup_key = rule | brand | identity<br/>identity = sha1(sorted URIs) / category /<br/>author / story group / message signature"]
        LED["URI ledger: payload.alert_uris of prior<br/>events — counted once, never 'new' again"]
        CD["Rate floor: one alert per rule per<br/>cooldown_hours (default 24)"]
    end
    subgraph Digest["Digest (per period)"]
        PC["Atomic period claim: placeholder event,<br/>ON CONFLICT DO NOTHING"]
        SU["payload.sent_uris (14-day memory):<br/>ongoing stories collapse to<br/>'plus N already covered'"]
    end
```

- Adverse-media rules (10 of them) each subtract the URI ledger from their candidate set, require `>= min_new`, and key the event on content identity (`brand_watcher_monitor.py:442-542` — table of dedup_key formats per rule). State alerts (e.g. net-negative sentiment) fire on *entering* the state and re-fire only on worsening by a configured delta.
- `_dedup_exists` checks the key **before** composing the alert body, so a duplicate never costs an LLM call.
- Ledgers live inside event-row JSONB payloads, read back via `jsonb_array_elements_text` — no separate ledger tables.

**Where.** `database_query_facade.py:6519` (signal upsert); `brand_watcher_monitor.py:466-542` (adverse identity dedup); `bw_digest_service.py:108-434` (digest memory + period claim). Related: story clustering (`brand_watcher_stories.py:88` — greedy, oldest-first, canonical URI as group id, distance ≤ 0.008) collapses syndicated copies so identity keys operate on stories, not copies.

**Spec-reuse notes.** The design rule (from the incident that produced it): **dedup keys encode content identity, never time buckets** (memory `project_bw_alert_identity_dedup`). Any recurring evaluator spec must answer three questions: what is the identity of an event, where is the sent-ledger, and what is the rate floor.

## 5.4 Five-Signals Composite Screening

**Problem.** One adverse-media article must be assessed on several independent axes (is it credible? corroborated? spreading? organically?) where any single data source may be down — without failing the whole assessment.

**Mechanism.**

```mermaid
flowchart TB
    ART[Article + brand] --> V["veracity<br/>(claim validation job)"] & S["source_credibility<br/>(MBFC reputation)"] & C["corroboration<br/>(corpus + open web)"] & P["propagation<br/>(social reach job + xnet)"] & A["amplification_integrity<br/>(bot/coordination deductions)"]
    V & S & C & A --> COMP["Composite = mean of available scores"]
    P -- inverted 100-x --> COMP
    COMP --> BAND["Bands: >=65 good / >=40 warn / bad;<br/>None → nodata (never fake a score)"]
```

- Signals come from two remote MCP engines (saas validation + social reach) run as background jobs with a fast-poll ramp (3/5/8 s then advertised cadence; 600 s ceiling).
- Each signal degrades independently to `nodata`; the composite averages whatever is available. Propagation is a *magnitude* (log-scaled reach), entered inverted so the composite reads uniformly as "screen health."
- Partial-run merge: prior signal payloads are kept via `COALESCE(EXCLUDED.x, existing.x)` upserts, so running reach today and claims tomorrow recomposes over the union.
- Auto-screening of new high-severity findings is budget-capped (2/cycle, 10/day) to bound spend.
- Domain guard: cross-network pickup only counts posts that actually share the article (URL needle or ≥25-char headline quote) — keyword search otherwise inflates one real share into dozens of noise posts.

**Where.** `app/services/bw_signals_service.py` — orchestrator `:704`, signal composers `:416-622`, composite `:625`, merge upsert `:669`; auto-screen `brand_watcher_monitor.py:995`.

**Spec-reuse notes.** The template for any multi-source scoring feature: per-signal `score | None` with explicit `nodata` band; composite over available signals only; magnitude signals inverted into health space; COALESCE-merge for partial refreshes; never hold a DB connection across the minutes-long remote polling (fresh short-lived connections; pgbouncer reaps idle ones).

## 5.5 Staged Review Queue (agent proposes, analyst applies)

**Problem.** An enrichment agent should gather and rank candidate evidence, but the destination (a hash-chained evidence locker) is append-only and unpurgeable — agent output must never land there directly, and dismissed items must never be re-proposed.

**Mechanism.**

```mermaid
flowchart TB
    RUN[Enrichment run] --> GATHER["Gather candidates: story siblings,<br/>vector similar (sim >= 0.55), social in window,<br/>author profiles — per-type caps"]
    GATHER --> STAGE["Stage into candidates table<br/>ON CONFLICT DO NOTHING<br/>(the UNIQUE constraint IS the memory:<br/>dismissed items never re-proposed)"]
    STAGE --> TRIAGE["LLM triage 0-1 vs this incident:<br/>< 0.3 auto-dismiss (decided_by=agent) /<br/>>= 0.7 recommendation=attach /<br/>middle band left pending"]
    TRIAGE --> ROUTE["Case routing: item about another open case<br/>→ dismissed here, re-staged there"]
    ROUTE --> UI["Analyst UI: recommended first"]
    UI -- attach --> LOCK["_capture_evidence → locker<br/>(the ONLY write path, human-authorized)"]
    UI -- dismiss --> DIS[state=dismissed, permanent]
```

- The same run also writes an LLM brief (stored on the run row, attach only on request), deterministic merge/severity suggestions posted as timeline events (severity auto-adjust fires at most once, never after a human severity change), and kicks Five-Signals screening concurrently so remote jobs overlap the gather phase.
- The saas affiliation recommendations queue (6.8) is the same shape with a content-hash dedup key making apply/dismiss decisions permanent across nightly regenerations.

**Where.** `app/services/bw_incident_enrichment.py` — orchestrator `:887`, staging `:398`, triage `:513` (chunk 25, max 80/run); analyst decide route `brand_watcher_routes.py:5992`; auto-enrich scheduling (budget-capped 1/cycle, 8/day) `brand_watcher_monitor.py:1039`.

**Spec-reuse notes.** This is principle 5 in canonical form. A spec using it must define: the staging table + UNIQUE key (which doubles as re-proposal memory), the triage thresholds and who `decided_by` records, the single human-authorized write path, and budget caps for autonomous runs. Runs never raise (BackgroundTasks targets) — failure lands as status on the run row.

## 5.6 Stance Supervisor (brand-as-actor vs brand-as-target)

**Problem.** Social monitoring has two distinct failure modes: coincidental name matches / spam, and *false negativity* — a post that is negative in tone but where the brand is the one acting (suing someone, winning a dispute), so the negativity targets the other party.

**Mechanism.** Two-pass evaluation on a cheap model:
1. **First pass:** one call returns `{relevance 0-1, sentiment}` with prompt rules for spam/ads (score ≤ 0.1 even when they name brand products) and a no-mention cap: if the post never mentions the brand (name/variant/product/@handle/#hashtag/ticker), relevance ≤ 0.3 — *programmatically enforced* by deriving the distinctive brand token and word-start matching, not just prompted.
2. **Supervisor pass** (negative posts only): a stricter prompt answers two booleans — `negative_toward_brand` (key clause: *if the brand is the one acting, the negativity is directed at the other party — answer false*) and `spam_or_solicitation`. A false/spam verdict downgrades stored sentiment so adverse-alert rules (5.3) don't fire on brand-as-actor posts.

Robustness: 90 s hard call timeout (a wedged provider socket must not stall the batch), concurrency 6, tolerant JSON parsing with clamping; unreachable model → posts stay unscored and are retried by an hourly sweep.

**Where.** `app/services/social_eval_service.py` — first pass `:33`, mention cap `:85`, supervisor `:56`, tolerant JSON parsing `:102-138`, timeout constant `:27` (applied `:178`, `:222`). Deployed to all tenants (memory `project_social_eval_stance_fix` — this was a prompt fix, not a model upgrade).

**Spec-reuse notes.** Two generalizable moves: **enforce prompt rules in code where possible** (the mention cap), and **run a second, narrower judge only on the expensive-to-get-wrong subset** (negatives) instead of upgrading the model for all traffic.

## 5.7 Damped Risk Scoring with Baseline Honesty

**Problem.** Composite risk scores computed over thin windows inflate: an empty baseline period makes any activity read as an infinite spike (the 100/100 incident), and small samples manufacture trends.

**Mechanism.**
- `risk_score = min(100, recent_neg_pct × 1.5 × sample_damp + max(0, neg_trend) × 2 × trend_damp + alerts × 5 + high_alerts × 10)` — only a *worsening* trend adds risk.
- `sample_damp = min(1, recent_n/20)`; `trend_damp = sample_damp × min(1, baseline_n/20)` — the trend term is damped by **both** periods' sample sizes.
- **Empty-baseline fix:** if the in-window baseline is empty, query the 28 days *before* the window instead of treating baseline as 0%.
- **No-data honesty:** if there is still no baseline, the trend is zeroed and the narrative is explicitly instructed "do not claim an increase or decrease"; a LOW SAMPLE caveat is appended below 20 recent articles.

**Where.** `app/routes/brand_watcher_routes.py:3673-3739` (formula lives in 3 files across BW tenants — memory `project_bw_risk_score_fix`).

**Spec-reuse notes.** Any composite score spec should carry all three clauses: sample damping on every ratio term, a pre-window baseline fallback, and an explicit no-claim rule when the baseline is genuinely absent. LLM narrations of scores must receive those caveats in-prompt.

---
# Part 6 — SaaS Generation Patterns

The saas backend (`/home/orochford/tenants/saas.aunoo.ai`) evolved several patterns beyond the monolith; some (usage ledger, fallback design) have already been back-ported. These are the reference implementations for new work.

## 6.1 Use-Case Model Routing with Quality Gates

**Problem.** One wrapper must route every LLM call by *purpose* (not call site), survive provider throttling, upgrade models per tenant tier, and refuse to return garbage.

**Mechanism.** Every call goes through `get_completion(use_case=...)`:

```mermaid
flowchart TB
    CALL["get_completion(use_case)"] --> RES["Resolve model: ai_model_configs row for use_case<br/>(60s in-process cache) else DEFAULT_CHAT_MODEL"]
    RES --> UPG["Tenant upgrade: sonnet_model feature<br/>swaps haiku → configured sonnet"]
    UPG --> EXEC[LiteLLM call]
    EXEC -- "429" --> RL["Same-model retry: 5/15/30s<br/>(Bedrock buckets refill in seconds)"]
    RL -- still failing --> FB["Operator-configured fallback model<br/>(use_case='fallback' row — never hardcoded)"]
    EXEC & FB --> GATE{"Quality gates"}
    GATE -- refusal/content-filter prefix --> ERR[Raise ValueError]
    GATE -- degenerate n-gram loops --> RETRY["Retry once at temp +0.3;<br/>local model → cloud rescue"]
    GATE -- pass --> LOG["llm_usage_log: actually-used model,<br/>status incl. fallback_triggered / rejected_*"]
```

- Only `RateLimitError | AuthenticationError | APIConnectionError` trigger cross-model fallback; `BadRequest`/`ContextWindowExceeded` pass through (they'd fail identically elsewhere).
- Degenerate-output detection exempts structured-JSON use-cases whose legitimate schema repetition would false-positive; JSON-parseable output auto-skips the check.
- Embeddings are local DeBERTa 768-d with **no cloud fallback by design** — every pgvector column is `vector(768)`; a 1536-d fallback would silently corrupt writes. Fails loud. (**wiley** is the last 1536-d monolith tenant and still falls back to random vectors, 3.1. That fallback is logged, but it is returned and stored like a real vector, which is what makes it dangerous. **wileytest is the exception**: it runs the same local-DeBERTa 768-d design as saas and raises rather than fabricating a vector. Fail-loud is the correct behaviour, and it is not saas-only.)

**Where.** `saas.aunoo.ai/app/ai/llm.py` — resolution `:119`, tenant override `:217`, rate-limit retry `:262`, fallback `:307`, gates `:617+`, ledger `:443`, embeddings `:998`.

**Spec-reuse notes.** New saas features must name their `use_case` string — it drives model choice, fallback, cost attribution, and the degenerate-check exemption list. **Gotcha:** provider content can arrive as a list of parts; coerce before string checks (a list once silently bypassed the refusal filter).

## 6.2 Output Contract (never cache invalid content as success)

**Problem.** A parse failure that yields an empty-but-cacheable result is worse than an error: it shadows good stale data for the full TTL (the 0-theme newsfeed incident).

**Mechanism.** An `OutputContract` object collects violations for one generation stage (`require`, `require_nonempty_list`, `require_text(min_words=)`, `require_in`) and logs a single greppable `OUTPUT CONTRACT VIOLATION` line. On violation: **fail loudly, do not persist** — readers keep serving the previous (possibly stale) cache entry. A check belongs in the contract only when its failure means the content is *unusable*, not merely imperfect.

**Where.** `saas.aunoo.ai/app/ai/contracts.py:35`; used by consensus (`app/newsfeed/consensus_service.py:170`), horizons (`horizons_service.py:194`), incidents (`highlights_service.py:293`).

**Spec-reuse notes.** Every generation-into-cache spec should list its contract assertions explicitly (e.g. "≥1 category, each with ≥3 citations"). Pair with 6.3 so a failed generation degrades to stale rather than empty.

## 6.3 Stale-Fallback Cache + Global Pregeneration + Gap-Fill

**Problem.** Per-tenant × per-topic LLM generation is O(N×M) cost, and users must never see an empty "needs generation" state.

**Mechanism.**
- **Cache:** key `{kind}_v{n}_{topic_id}_{days}` in `analysis_cache`. Reads use `allow_stale=True` — expired rows are returned tagged `stale=True` ("yesterday's analysis beats an empty state"); generate paths use fresh-only so stale still regenerates. A **window-agnostic fallback** serves any cached window for the topic when the exact `(topic, days)` key misses, tagged `window_used`.
- **Global pregeneration:** centrally-curated analyses (consensus, horizons) generate ONE cache row per `(kind, topic, window)` for the whole platform — not per tenant. A 30-min poller generates once per cadence day; target set = union of skill-pack default topics AND subscribed topics (both halves needed — the mismatch was a real empty-cache bug).
- **Gap-fill self-healing:** each wakeup regenerates topics whose cache is missing/expired (cap 30/run, once per kind per hour) — missed runs, failures, and new packs heal within one wakeup instead of a day.
- **TTL discipline:** TTL = cadence + grace (daily=25 h, weekly=8 d, monthly=32 d) — cache must outlive the run gap or reads flip stale every cycle.
- **Run audit:** every run writes per-topic ok/failed/skipped outcomes; run status derived from counters.

**Where.** `saas.aunoo.ai/app/newsfeed/consensus_service.py:414` (window-agnostic), `app/tasks/foresight_task.py` (loop `:61`, per-cadence check `:81`, targets `:241`, gap-fill `:185`), `app/newsfeed/foresight_runs.py` (TTL `:32`).

**Spec-reuse notes.** The four-piece kit (stale-fallback read, fresh-only generate, gap-fill, TTL = cadence + grace) is the standard for any scheduled generation. Specs should state whether output is per-tenant or global-once — global-once is the default for identical-input analyses.

## 6.4 Timeline Mementos / Worldstate Grounding

**Problem.** LLMs hallucinate stale world knowledge (wrong heads of state, "former President X"). Every generation needs a compact, current, token-budgeted snapshot of "what's true now."

**Mechanism.** `build_timeline_context(topic_id, token_budget)` assembles, within budget: the topic's rolling state-doc summary + trend; short entity-wiki summaries for its key entities (so the model knows *current* actors); then events by granularity — analyst notes (permanent, never stale), latest monthly rollup, last 4 weekly, last 7 daily. Budget enforcement drops oldest daily first, then weekly, **never** analyst notes or monthly. A topic-agnostic `build_global_mementos_block` serves prompts not scoped to one topic. As-of timestamps are exposed so assistants can caveat freshness.

**Where.** `saas.aunoo.ai/app/timeline/context_builder.py` — `:24` (topic), `:240` (global), budget `:149`. Consumers: horizons (budget 500), agent evaluation (600), incidents (500), editorial worldstate (global 800 + per-topic 500). Monolith port exists for BW tenants (memory `project_timeline_mementos`) but is **not** yet wired into Auspex/reports there.

**Spec-reuse notes.** Inject this block into any prompt that reasons about the present. The budget hierarchy (curated > rolled-up > raw recent) is the reusable rule. **Gotcha:** read the topic name in a separate short-lived session — never hold a DB transaction across the downstream LLM call.

## 6.5 Editorial Pipeline (curator + fact preflight + editor review)

**Problem.** Turn many correspondent briefs into one coherent, continuity-aware front page — recomputed as briefs arrive, serialized across workers, and hallucination-gated before publication.

**Mechanism.**

```mermaid
flowchart TB
    HOOK["Post-brief hook / manual regenerate"] --> LOCK["Postgres advisory lock on (tenant, topic)<br/>— TOCTOU guard across workers; rollback before unlock"]
    LOCK --> PICK["Input pick: latest brief PER AGENT (DISTINCT ON),<br/>not a hard time window; drop no-signal briefs;<br/>noop if nothing newer than last edition"]
    PICK --> ASM["Assemble: worldstate block (6.4) + last 2 editions<br/>(day-N continuity) + briefs with 600-char article excerpts"]
    ASM --> ROSTER["ALLOWED SPECIFICS roster: deterministic<br/>extraction of citable names/numbers (limit 120)"]
    ROSTER --> GEN["Synthesis via style_guard_revise (6.6),<br/>temp 0.3"]
    GEN --> PRE{"Fact preflight: any ungrounded specifics?"}
    PRE -- yes --> RETRY["Retry ONCE with offending list<br/>pasted back as correction"]
    RETRY --> REV
    PRE -- no --> REV["Editor-review gate: second LLM editor agent<br/>approve / reject / rework"]
    REV -- approve --> PUB[Publish EditorialBriefing]
    REV -- reject --> PRIOR["UI serves prior edition<br/>(never a placeholder)"]
```

- Recency-vs-signal picking: latest-per-agent beats a strict `period_hours` window (agents file on their own cadence; a hard window starves the editor) — the "RECENCY beats alignment" lesson from memory `project_briefing_compose` generalized: pick inputs by *who has something new*, not by a single threshold.
- Article excerpts are load-bearing: title+URL alone produced ~75% fabrication-rejection at review.
- Every run writes an observability row with reason codes (`llm_returned_empty`, `editor_verdict:*`, `no_new_briefs_since_last_edition`).

**Where.** `saas.aunoo.ai/app/briefings/editor_service.py` — lock `:347`, pick `:175/:469/:500`, roster + preflight `:643/:719/:798`, review gate `:844`; shared draft-review agent `app/analyst/draft_review_service.py:335`; live feed + SSE room `app/today/service.py:158/:518`.

**Spec-reuse notes.** Four independently reusable pieces: the advisory-lock serialization idiom; deterministic-roster + preflight-retry (bound what the model may cite, verify, retry once with the diff); the generate→review→publish gate with prior-edition fallback; and reason-coded run rows for observability.

## 6.6 Style Guard / AI-Tells Self-Policing

**Problem.** The platform's own LLM output can read as AI slop; the same heuristics that scan third-party articles for AI-writing tells should police our generations (policy: memory `feedback_no_ai_slop`).

**Mechanism.** A pure-heuristic detector scores text against a DB-backed rules bundle (`tells_per_100w`, structural counts). Three integration points:
- `build_anti_patterns_block()` — an ~85-token prompt fragment (avoid "delve"/"tapestry", em-dash limits, name actors and numbers) prepended to synthesis prompts.
- `style_guard_revise(llm_fn, ...)` — scan-and-revise loop: if output trips the calibrated threshold (3.0 tells/100w AND 3 structural), re-prompt once with the named worst tells + suggestions; return whichever attempt scores lower. Max 2 calls.
- The article-scanner verdict ("ai / mixed / human") uses the same calibration, keeping product claims and self-policing consistent.
- Optional external pass: `humanize-mcp`'s `humanize_text(preset="news")` on final drafts, threshold-gated (WILEY_HUMANIZE), skipped when unavailable.

**Where.** `saas.aunoo.ai/app/services/ai_tells/{detector,verdict,style_guard,rules_cache}.py` — thresholds `style_guard.py:37`, revise loop `:159`.

**Spec-reuse notes.** Cheap (heuristic scan + at most one revision call) and composable — specs for any prose-generating feature should route the final call through `style_guard_revise` and prepend the anti-patterns block.

## 6.7 Async Job Queue Wrapping Long LLM Work

**Problem.** MCP tools (and web requests) have a ~25 s window; newsletter generation (~13 min), article validation (1–2 min), and deep social analysis overrun it — and on timeout never populate their cache, so retries fail identically.

**Mechanism.**

```mermaid
sequenceDiagram
    participant T as Tool call (MCP/UI)
    participant J as skills_jobs table
    participant W as Worker loop (5s poll)
    participant H as Handler
    T->>J: insert SkillsJob(pending) — inputs validated under caller RLS first
    T-->>T: return job_id + poll_with + poll_every_seconds
    W->>J: claim <= 3 oldest pending (BYPASSRLS scan)
    W->>H: run under tenant-scoped session (RLS applies), wait_for 20min
    H-->>J: succeeded(result) / failed(error)
    Note over W,J: reaper fails rows 'running' past timeout+5min<br/>(crash/cancel wedges); asyncio.shield on bookkeeping
    T->>J: poll tool → result only when succeeded
```

- Doomed requests (bad article id, cross-tenant) fail at **enqueue**, not after a poll round-trip.
- Handlers reuse the exact interactive engines (the newsletter handler drains the same staged async generator the UI streams; validation reuses the multi-agent validation supervisor) — one implementation, two transports.
- Stray non-shutdown `CancelledError` (buggy anyio teardown) is logged and survived, not treated as shutdown — this is the xpoz-429/anyio cancel-scope fix's home (memory: saasmvp still latent elsewhere).

**Where.** `saas.aunoo.ai/app/tasks/skills_jobs_loop.py` (worker `:105-303`), enqueue/poll tools `app/auspex/tools.py:879-1749`.

**Spec-reuse notes.** Use for anything over ~20 s behind a request boundary. A spec must define: job type + args schema, validation done at enqueue, the poll contract (`result` only on success), timeout + reaper window, and RLS posture (BYPASSRLS scan / tenant-scoped execution).

## 6.8 Deterministic Detection → LLM Review → Recommendation Queue

**Problem.** Coordination/affiliation detection must be *durable* (one-off co-publication is noise), explainable, and its findings must become applyable actions whose accept/dismiss decisions survive nightly regeneration.

**Mechanism — a three-layer funnel where the LLM only ever sees pre-computed facts:**
1. **Deterministic detection:** Stage-1 near-copy (pgvector cosine ≥ 0.92 **plus** a ≥2-shared-title-token sanity gate — embeddings alone false-positive on genre) and Stage-2 shared-citation (≥2 shared `(kind, value)` citation tuples in 24 h). Wire credits (`"(Reuters)"` datelines, "Reporting by …") are regex-extracted at ingest and **excluded** from coordination evidence — subscriber wire pickup is ordinary journalism, not affiliation. Non-discriminating domains (apnews, prnewswire, youtube…) are excluded from citation rankings, with Python and SQL filters kept in sync from one list.
2. **Consensus accumulation:** daily idempotent re-clustering of a fixed canonical window; per-pair `affiliation = together_runs / opportunity_runs` denoises; read-time Louvain (seeded, deterministic) over high-affiliation edges with tenure requirements (≥10 opportunity runs, ≥0.5 affiliation, ≥14-day span). Membership explained in precedence order (alias → agency → wire → … → `unexplained_copy`) so structural artifacts never read as findings; a group whose coordination events ≥50% carry the same wire_credit is retagged `wire`.
3. **LLM review + queue:** facts are assembled deterministically (the model never sees raw articles); one LLM call writes the sectioned review; a *second* extraction call turns the prose into structured recommendations staged `status='proposed'` with a **content-hash dedup key** (rec_type + domains + target) — apply/dismiss decisions are permanent across nightly regenerations. Analyst apply routes map onto existing write paths. Nightly auto-generation + opt-in alerts (new high-cohesion unexplained groups only, signature-deduped against all prior reports); alert failures are swallowed — alerting must never break report generation.

**Where.** `saas.aunoo.ai/app/tasks/propagation_detection_task.py` (:92, :256), `app/detection/citations.py` (:190, :282), `app/analyst/affiliation_tracking.py` (:145, :330), `app/analyst/propagation_routes.py` (:3283-3758). Full operational detail: memory `project_affiliation_recommendations`.

**Spec-reuse notes.** The layering is the point: deterministic evidence → durable statistics → LLM narration → staged recommendations. LLMs narrate and extract; they never detect, count, or apply. The two-call split (narrate, then extract structured recs from the narration) keeps each prompt simple and independently testable.

---

## 6.9 Reviewer Gate + Bounded Repair Loop (desk briefing)

**Problem.** The daily briefing had one writer call and a send button. A reader checked one day's Sunstar briefing and found a 2024 guideline "released September 10" and a May paper "published September 10": the writer stamps events with the article's collection date, and no stage read the output against its sources. A judge alone does not fix this: with kimi as judge, three of five remaining "errors" on a corrected draft were about sentences that were already right, and a briefing could stay held for ever.

**Mechanism** (`app/services/daily_report_service.py`, `data/auspex/agents/dr_reviewer_agent.md`, finalize route in `app/routes/daily_reports_routes.py`):

```mermaid
flowchart TB
    SYN["Synthesis (pinned briefing model)"] --> REV
    subgraph REV["Review = preflight + judge"]
        PRE["Deterministic preflight: every date, figure and monitored-brand name in the draft must appear in the source items; a date that is only a published date may not carry an event verb unless the sentence says 'reported'"]
        JUD["LLM judge (gpt-5.4 alias) returns findings that QUOTE the draft verbatim; a finding whose quote is not in the draft is discarded, one without a quote is demoted to warning"]
    end
    REV --> V{"errors?"}
    V -- "no" --> FIN["Finalize; review stored under metadata.review"]
    V -- "yes, rounds < 2" --> REP["Repair: writer gets the flagged sentences, the findings and the same sources; changes those sentences only"] --> REV
    V -- "yes, rounds = 2" --> HOLD["Held as draft: text + findings stored; desk shows Regenerate and a recorded 'Finalize anyway'"]
```

- The verdict is computed from severity counts in code, never taken from the judge.
- Preflight findings hold a briefing on their own, so a judge outage cannot approve a wrong date; a judge outage without preflight findings is recorded as `review_failed`, shown, and does not block.
- Repair is targeted: each finding carries `claim_text`, and the repair prompt may change those sentences and nothing else, keeping structure and field names.
- Stop condition is measurable (zero errors) with a hard cap (two repair rounds), the 4.9 contract.
- The override is the analyst's, recorded as `{by, at, note}`; a second override on a finalized row is refused.

**Where.** `_preflight_findings`, `_verify_claim_quotes`, `_merge_findings`, `_run_review`, `_repair_synthesis`, `generate_synthesis` stages `review` / `repair`; facade `save_desk_briefing_review_draft`; UI `BriefingDeskSection.tsx` (`ReviewBlockedPanel`, `ReviewNote`).

**Spec-reuse notes.** Three pieces transfer to any generate-then-ship feature: (1) a deterministic roster check for the claim types that matter most (dates, figures, names), which is cheap and never hallucinates; (2) the verbatim-quote gate on judge findings, the 5.2 candidate-set idea applied to critiques; (3) a bounded repair loop that edits only quoted sentences. The judge model should be a tier above the writer; a writer-tier judge produces confident findings about text that does not exist.

# Part 7 — Cross-Cutting LLM Infrastructure

## 7.1 Alias-Based Model Routing (litellm yaml)

**Problem.** ~18 call sites hardcode model names like `gpt-5.4-mini`. Repointing all traffic (e.g. to Bedrock) must not touch call sites, and the mapping must be editable without restart.

**Mechanism.**

```mermaid
flowchart LR
    CS["Call site: model='gpt-5.4-mini'"] --> RES["resolve_litellm_call_params()<br/>alias → concrete model + creds + params"]
    YAML["litellm_config.yaml model_list<br/>(re-read live from disk)"] --> RES
    RES --> P["litellm.acompletion(model='bedrock/us.anthropic...',<br/>aws_region, thinking: disabled,<br/>additional_drop_params)"]
    CS2["Router path (LiteLLMModel)"] --> RTR["litellm.Router: least-busy,<br/>fallback chains from yaml"]
    YAML --> RTR
```

- Aliases deliberately mirror upstream OpenAI names so legacy call sites resolve; tiers: flagship names → Sonnet, mini/nano names → Haiku, plus canonical `bedrock-claude-*` and `nova-lite`/`nova-pro` aliases.
- Every Bedrock-**Claude** entry (the gpt-*/claude-*/gemini-*/mixtral aliases) carries `thinking: {"type": "disabled"}` and `additional_drop_params: ["reasoning_effort", "response_format"]`; the `nova-lite`/`nova-pro` entries instead drop thinking entirely via `additional_drop_params: ["reasoning_effort", "response_format", "thinking"]` (no `thinking` key). Without one of these, the gpt-5.x code path's injected `reasoning_effort` becomes an Anthropic thinking budget Bedrock rejects, silently killing calls.
- Fallback chains in the yaml are re-read at failure time (live edits work); the Router's constructor-time copy is stale until instance rebuild.

**Where.** `app/config/litellm_config.yaml`; `app/ai_models.py` — resolver `:50`, config merge `:391`, router `:517`, app-level fallback traversal `:716`. Nova cost directive: yaml `:193-207`. Bedrock-only tenant recipe: memory `reference_bedrock_only_tenant`.

**Spec-reuse notes.** New code must either use `AIModelFactory`/`LiteLLMModel` or wrap direct calls in `resolve_litellm_call_params()` — a bare alias passed straight to litellm bypasses routing and lands on the name-inferred provider (residual bypasses exist, e.g. `summarization_service.py:188`; the usage ledger still catches them for cost, but not for routing). Nova aliases go **inside** `model_list` (memory `project_relevance_retrain_ledger`).

## 7.2 Severity-Classified Errors, Retry & Circuit Breaker

**Problem.** Different LLM failures demand different responses; retrying a dead provider hammers it and stalls pipelines.

**Mechanism.**

```mermaid
flowchart TB
    ERR[LLM exception] --> CLS{LLMErrorClassifier}
    CLS -- "Auth / Budget" --> FATAL["FATAL: raise PipelineError, stop"]
    CLS -- "RateLimit / Timeout / Connection" --> REC["RECOVERABLE: backoff retry<br/>(3x base 2s / 2x base 1s, jittered)<br/>then fallback model"]
    CLS -- "ContextWindow / BadRequest / SchemaValidation" --> SKIP["SKIPPABLE: skip item or straight to fallback"]
    CLS -- "ServiceUnavailable / APIError" --> DEG["DEGRADED: fallback model"]
    CLS -- unknown --> FATAL2["Unknown → FATAL (fail-safe)"]
```

```mermaid
stateDiagram-v2
    CLOSED --> OPEN: 5 consecutive failures
    OPEN --> HALF_OPEN: after 300s
    HALF_OPEN --> CLOSED: success
    HALF_OPEN --> OPEN: failure (max 3 test attempts)
    note right of OPEN: State persisted to DB (survives restarts). While open, calls go straight to fallback.
```

- Router-level retries are deliberately 0 — all retry lives in this app layer, so there's no double-retry.
- When no fallback remains, the wrapper returns a user-visible `"⚠️ …"` sentinel string rather than raising — every consumer checks for it (a house convention; specs must mention it).
- The saas wrapper (6.1) refines this: same-model retry first for Bedrock 429s (buckets refill in seconds), fallback only on the three transport errors, fallback target operator-configured.

**Where.** `app/exceptions.py:12-72` (taxonomy), `app/ai_models.py:772-1048` (handling), `app/utils/circuit_breaker.py` (`FAILURE_THRESHOLD=5`, `TIMEOUT=300s`, DB-persisted), `app/utils/retry.py` (jittered exponential backoff).

## 7.3 Per-Call Usage Ledger via Callbacks

**Problem.** No per-call cost tracking → the ~$8.6k July 2026 AWS bill surprise. One choke point must capture *every* call — router, direct, and alias-bypassing.

**Mechanism.** Global litellm success/failure callbacks normalize each call into a bounded in-memory queue (10k; overflow drops and counts — a DB hiccup never breaks an LLM call); a daemon flusher batch-inserts (≤500 rows / 5 s) into `llm_usage_log` (use_case, model, resolved model, provider, tokens, cost, latency, status). Cost resolution: litellm response_cost → `completion_cost()` → static price table. Caller attribution walks the stack for the first app-owned frame (`module:function`). Installed at app startup before any background task can call.

**Where.** `app/services/llm_usage_logger.py` (install `:206`, extract `:90`, price table `:47`); installed `app/core/app_factory.py:64`. Ported from the saas original (`app/ai/llm.py:_log_usage`). Query idiom: `SELECT use_case, model, count(*), sum(cost_usd) FROM llm_usage_log WHERE created_at > now() - interval '7 days' GROUP BY 1,2 ORDER BY 4 DESC;`

**Spec-reuse notes.** Any new LLM entry point is automatically covered *if* it goes through litellm. The ledger is the authoritative spend source; the training-dashboard cost-savings endpoint (2.9) is a heuristic.

## 7.4 Reasoning-Model Call Hygiene

**Problem.** GPT-5.x reasoning models silently default to `reasoning_effort='medium'`, billing hidden reasoning tokens on mechanical hot paths (the June 2026 OpenAI cost spike); naive `max_tokens` lets the output budget be consumed by internal reasoning, returning empty strings.

**Mechanism.**
- `minimal_reasoning_effort(model)` returns the lowest effort the model family accepts (`'minimal'` for 5.0/5.1, `'none'` for 5.4+ which 400s on minimal); `generate_response` defaults it for any gpt-5* call that didn't pass one explicitly. Synthesis/judge steps that *need* depth pass `reasoning_effort="high"` explicitly.
- Token kwargs: reasoning models get `max_completion_tokens` (not `max_tokens`) with ~4× headroom; Bedrock-routed aliases are clamped to real limits (200k window / 64k output) and chars-per-token tightened to 3.
- On Bedrock tenants `reasoning_effort` is stripped by `additional_drop_params` anyway — the code still computes it so the same code runs on OpenAI tenants.

**Where.** `app/ai_models.py:32-47`, `:829-833`; `daily_report_service.py:29-49` (`_llm_token_kwargs`); Auspex variant `auspex_service.py:57-98`.

**Spec-reuse notes.** Rule for specs: **per-article/hot paths always force minimal effort; only named synthesis/judge steps may request more.** State the token-kwargs handling whenever a reasoning model is in scope.

## 7.5 Global Concurrency Gate

**Problem.** Sync `litellm.completion` runs via `asyncio.to_thread`; unbounded background services collectively exhaust the 32-thread executor and starve HTTP handlers (502s). Per-service caps don't help — the pool is shared.

**Mechanism.** One process-wide `asyncio.Semaphore(LLM_MAX_CONCURRENCY)` (default 16, deliberately below executor size), lazily initialized so it binds to the running loop, acquired around every threaded LLM dispatch. Feature-level semaphores (relevance batches 3, social eval 6) nest inside it for per-feature fairness.

**Where.** `app/ai_models.py:112-135`.

**Spec-reuse notes.** New background LLM consumers get bounded automatically if they call through `ai_models`; direct-call code must not spawn unbounded `to_thread` LLM work. Pair with hard per-call timeouts (5.6's 90 s rule) — a semaphore plus a wedged socket equals a stalled system.

## 7.6 Robust JSON-from-LLM Extraction

**Problem.** Bedrock/Anthropic targets (where `response_format` is dropped) return prose-wrapped, fence-wrapped, control-character-laden, or double-encoded JSON. Strict `json.loads` fails at char 0 and silently trips fallback paths.

**Mechanism — the canonical helper and its sanctioned variants:**
- **Canonical:** `extract_json_response(text)` (`app/ai_models.py:83-109`): strip markdown fences → strict parse → walk every `{`/`[` with `JSONDecoder.raw_decode` (returns after the first complete object, tolerating trailing prose) → re-raise the original `JSONDecodeError` so existing except-blocks still work. Use this by default.
- Lenient variant returning `None` where absence is normal (`timeline_events.py:378`).
- `json.loads(s, strict=False)` where string values legitimately contain literal newlines (multi-paragraph narrative fields — `wiley_bundle_supervisor.py:220`).
- Brace-depth extraction + repair (trailing commas, unescaped newlines) for the worst emitters (`pam_agents/base_pillar_agent.py:349`).
- **Double-encoded JSONB coercion:** loop `json.loads` up to 3× until dict (`wiley_bundle_supervisor.py:51`) — the standing defense for JSONB columns written as `json.dumps` of already-stringified objects (memory `wiley_agent_json_pitfalls`). Defensive-read idiom everywhere: `x if isinstance(x, dict) else json.loads(x or "{}")`.
- SaaS adds string-aware brace-walking for chatty Sonnet profiles (`editor_service.py:34`).

**Spec-reuse notes.** Never write a new inline JSON-extraction regex — `enrichment_service.py:428` has a `re.search(r'\{[^}]+\}')` that breaks on nested objects (surviving only because its payload is flat), and `keyword_suggestion_service.py:303` has a greedy `re.search(r'\{[\s\S]*\}')` variant. Specs should say "parse via `extract_json_response`" and, when JSON mode matters, note it's only set on OpenAI-family targets.

## 7.7 Flag and Escalate

Added 20 November 2026. Not built here yet; the idea comes from a post by John Friedman (x.com/johngfriedman,
20 Nov 2026), who uses it for document parsing.

**Problem.** An expensive model run over a whole set of records costs the full price even when most of the records
were already fine. The Wiley Q4 build's link judge, for example, rewrote about 60 rows per topic in one pass.

**Mechanism.**
1. A cheap step processes everything (a cheap parser, a small model, or plain code).
2. A judge model (Jev or similar) reads the cheap output and returns which parts look wrong. It only picks parts;
   it does not write or approve anything.
3. Only the flagged parts go to the expensive step.
4. Each part is small, so the expensive model is asked to return the whole part corrected rather than a patch to a
   long document. That is easier for it to get right, and it cuts input tokens, because the source (a PDF page, an
   image) is cut down to the flagged part too.

**Spec-reuse notes.**
- The judge only routes work, which keeps the pattern within the Part 8 rule: models may find problems, code decides.
  Accepting the expensive step's output without a check would break that rule. Check each fix in code against the
  source: character or word counts, table cell counts, figures and names that must appear in the stored text.
- Parts the judge passes are never looked at again, so the result is only as good as the judge's misses. Measure them
  before relying on it: run the expensive step on a random sample of passed parts and count how many come back
  different. Record that miss rate next to the judge's threshold.
- Cut the input on boundaries the cheap step already knows (pages, sections, table blocks), so a flagged part can be
  swapped back in without re-joining text by hand.

---


---

# Part 8 — Agent-built reports with code as the gate

Added 30 October 2026 from the Open Science Q4 repair (wileytest; `docs/TOPIC_REPORT_AGENT_STAGES_SPEC.md`,
`docs/TOPIC_REPORT_FROZEN_BATCH_TEST_SPEC.md` section 11). The rule behind every pattern here: a model may find
problems and draft text; code decides whether a thing is acceptable; a person confirms. No model verdict approves
anything.

## 8.1 Agents Draft, Code Checks, Blind Agents Review, Fix Until Clean

**Problem.** A single large structured-output call writes a whole report; one over-long field or one unsupported
sentence fails the whole call, and the only remedy is another paid call (the native writer refused an agent plan on
29 Oct 2026 after one Opus call because six fields were over their word caps).

**Mechanism.** Headless agent jobs (`claude -p` on Bedrock) draft units from the full source text into files in a job
folder. Code checks every quote (exact substring of the stored source), every identity, every limit and every
citation datapoint, and the whole-document word count. Separate reviewer agents read the units blind, in a stripped
copy of the job folder with uniform anonymised unit ids, and return findings with exact quotes. Fix agents correct
the drafts. The loop runs until no finding survives, then code installs the result into the record. Cost per round is
cents, and a failure costs one small agent run, not the whole report.

**Key parameters.** Rounds max (plan 3, section 2, extendable under the same rule); per-agent cap in USD; review
batch size 15 units; writer model and reviewer model recorded per receipt.

**Where.** `app/services/topic_report_agent_stages.py` (`assemble_plan`, `check_section`, `export_units`,
`install_plan`, `install_section`); `scripts/topic_report_agent_job.py` (`plan_job`, `section_job`,
`blind_review_round`, `fix_round`); prompts in `app/services/topic_report_agent_prompts/`.

**Gotchas.** The page button that ran the old one-call writer stayed visible after the agent path shipped and burned
a paid call; disable or relabel replaced paths before handing a step to the owner. A record created from a root shell
is root-owned and the web service cannot lock it; give it to the service user after every command-line step.

## 8.2 Declared Fields Map to Dispositions

**Problem.** A drafting model writes "the scenario continues" while its own text says the sources do not test it.

**Mechanism.** Every unit declares a `proposition`, an `evidence_relation` (supports, challenges, mixed, context_only,
untested), its `unknowns`, and per quote a `bearing` and `event_date`. A fixed mapping turns the relation into the
allowed dispositions (untested and context_only give unresolved only; supports gives continues or strengthened;
challenges gives weakened or superseded; mixed needs at least one supporting and one challenging quote). Code refuses
any unit whose disposition does not follow from its declaration. Partial support must be stated in words.

**Where.** `topic_report_agent_stages.py` (`declared_fields`, `plan_rules`, `event_date_rule`, `TIMING_UNKNOWN`);
METHOD.md rules 15 to 18.

**Gotcha.** A date in a finding's text is often the reporting date; the rule never treats it as the event date.

## 8.3 Review of Record Adapter

**Problem.** The approval page wants one meaning decision per rendered unit (212 for a section), with a quoted
passage each. Filling that by hand is not a review, it is typing; a model filling it would be a model approving.

**Mechanism.** Code builds the rows from what the record already holds: fresh prose maps to the writing groups a
blind reviewer read with no finding kept, with an exact passage from the plan's evidence rows for every cited source;
current-quarter assessments map to the plan review of record, keeping supported / qualified / unresolved and the
declared unknowns; historical text maps to the pinned Q3 original; tracker facts to their pinned record fields;
proposed actions to the profile line or Q3 item the plan named. Any unit that cannot be mapped, any changed hash,
missing coverage or kept finding blocks the submission. The reviewer's kind (person or AI) is recorded in words and
never shown as a human signature; the owner's confirmation on the page or by named command is the human step.

**Where.** `approval_rows` / `review_rows` (plan) and `section_review_rows` (section) in
`topic_report_agent_stages.py`; runner stages `--close-with-review`, `approve`, `approve-section`.

## 8.4 Reconciled Reader Budget

**Problem.** The calibrated reader limit reserved a fixed number of words per Q3 item; reviewed assessments that are
longer than that ate the writer's allowance until nothing readable fit, and the install refused the plan.

**Mechanism.** The limit is rebuilt from what the reader will see: the retained composition as rendered plus the
narrative allowance, counted with the same renderer and method, references excluded. Per-field maxima become advisory
targets (a field over its cap is a note, not an error); the readability minimum per finding stays; the whole document
is counted against the reconciled limit by `candidate_checks`, the one word authority. Both the calibrated and the
reconciled figures are recorded. Open Science Q4: 8,281 + 3,413 = 11,694 words against a calibrated 10,513.

**Where.** `topic_report_engine.reader_budget` (`budget_reconciliation`), `topic_report_engine_plan.writer_limits`
(`per_field_limits_advisory`), `topic_report_agent_stages.check_section` (`advisory_word_notes`).

## 8.5 Semantic-Unit Export Pagination

**Problem.** The deck pager took the longest word span that fit a slide. It preserved every character and no
meaning: sentences cut mid-way, two-word continuation slides, headings describing the previous section, and stored
item fields printed as "type: h1 / body: …" (all 103 slides inspected by the owner's reader, 29 Oct 2026).

**Mechanism.** A paragraph is the unit. It moves whole to a fresh slide when it would not fit the rest of the current
one, carrying a heading left above it; it is split only when taller than a slide on its own, and then only at a
sentence end plus its following whitespace (still an existing boundary, so the lossless span checks hold); a split
never leaves fewer than two lines on the next slide; a single sentence taller than a slide falls back to word
boundaries. Stored items are printed as cards (title line, body, one labelled metadata line), never key by key.
Headings that name a comparison baseline take the date from the record ("since the forecast of 21 September 2026"),
not the period label. Word carries the same horizon views as the deck and the HTML, as tables built from the pinned
titles.

**Where.** `topic_report_pptx._reader_pptx_pages`, `topic_report_engine._content_text`, `_forecast_date_label`,
`topic_report_docx._reader_horizon_maps`, `_reader_card_runs`.

**Composed cards (30 Oct 2026).** Stored items with internal labels (the delivered executive cards: forecast, minority
view, primary signal, decision fork, action windows; wild cards: trajectory, mechanism, endpoint) are parsed into
labelled parts and composed on their own slides in reading order, each part one unsplit fragment with its label in
bold. Sentence boundaries alone cannot keep a label with its content, because the label is just another line.
`topic_report_pptx._reader_card_segments`, `_reader_card_pages`.

**Composed units (30 Oct 2026).** Beyond the cards, every unit of the report (a finding, a tracked scenario, a Q3
register entry) is composed on its own slides from rows of columns of parts: heading; analysis beside what changed
and limits; the action band. A part is never split; a row moves whole; a too-tall row is laid out column by column,
then part by part; a part taller than a slide returns the group to the ordinary pager. A slide never carries two
subjects, so the running header is always right. `topic_report_pptx._reader_group_rows`, `_compose_rows`.

**Renderer labels (30 Oct 2026).** A reader can see a paragraph's position but not its role: the monitoring trigger under
"Implication for Wiley" read as a second implication. When the document is frozen (publication.json pins the blocks), the
label cannot come from the engine without a new record, so the renderer adds a derived heading block before the paragraph
and marks it as its own (`renderer_label: true`, an id suffix of its own, no content hash). The paragraph is never rewritten,
and every check of the deck against the shared text can set the label aside by its marker. The rule: name a role the
layout leaves implicit, and keep anything the renderer adds distinguishable from what the author wrote.

**Proven and attested checks (30 Oct 2026).** A release checklist mixed two kinds of box: facts the app could prove
from its own files and receipts (the cached copy equals the rebuilt one, every block is on a slide, every link is in
every file) and judgments only a reader can make (nothing looks wrong, the three files say the same thing). Asking a
person to tick the first kind invites a tick without a look, and an AI operating the account ticked them for him. The
repair: code proves what it can and shows its evidence, the server recomputes those checks on submission and refuses
when one fails whatever the page sent, and the person is asked only the two questions code cannot answer. The rule:
never ask a human to attest a fact the system can check; never let code tick a box that needs a reader's eyes.

**Gotcha.** The record's document view is frozen in `publication.json` once the section review is submitted, so a
composition fix reaches an existing record only through a new continuation; layout fixes reach it on rebuild.

# Appendix A — Threshold & parameter reference

| Area | Parameter | Value | Where |
|---|---|---|---|
| Ingest | Global relevance threshold | `keyword_monitor_settings.min_relevance_threshold` (0.4 on bugfixing); 0.0 only if the read fails | `automated_ingest_service.py:1996-2020` |
| Ingest | Per-group threshold override | group `min_relevance_threshold` | `get_relevance_threshold`, same lines |
| Ingest | Batch concurrency | 5 | `automated_ingest_service.py` `MAX_CONCURRENT` |
| Relevance | Combine weights | 0.6 classifier / 0.4 embedding | `hybrid_relevance_service.py:45-46` |
| Relevance | Confidence band (skip paid tiers) | < 0.20 or > 0.85 | `hybrid_relevance_service.py:837` |
| Relevance | CE tier | accept-only above `CE_HIGH` 0.05, theme topics only, env-gated (off on bugfixing) | `hybrid_relevance_service.py:89-93` |
| Relevance | Jev accept tier | on_topic ≥ 0.8, accept-only (on on bugfixing) | `hybrid_relevance_service.py:108-109` |
| Relevance | LLM fallback model | `nova-lite` (env `HYBRID_RELEVANCE_LLM_MODEL`) | `hybrid_relevance_service.py:605-606` |
| Alignment | Downstream floors | 0.3 topic / 0.4 brand / 0.7 report | `database_query_facade.py:1131` et al. |
| Enrichment | SLM confidence gate (unused sync path) | 0.6 (hard-coded, twice) | sync `analyze_article_content` |
| Enrichment | Bootstrap → local threshold (unused sync path) | 500 samples/field | `hybrid_enrichment_service.py:54` |
| Enrichment | Label counts | sent 4 / tti 6 / driver 5 / signal 15 | `model_config.json` |
| Retrieval | Embedding model | `microsoft/deberta-base` 768-d via `deberta-encoder.service` :8001 | `vector_store_pgvector.py` (`DEBERTA_ENCODER_URL`, `EMBEDDING_DIM`) |
| Retrieval | Rerank | off by default; overfetch ×5, cap 200 | `reranker.py:42-66` |
| Retrieval | BW attach-search similarity | ≥ 0.55 (converted) | `bw_incident_enrichment.py:54` |
| Retrieval | Story-cluster distance | ≤ 0.008 (sim ≥ 0.992) | `brand_watcher_stories.py:35` |
| Deep research | Corpus / synthesis caps | 500 collected / 200 synthesized | `deep_research_service.py:134,1305` |
| Deep research | Relevance gate / coverage stop | 0.6 / 0.7, ≤2 iterations | `deep_research_service.py:134-238` |
| Signals | LLM batch size / candidate ceiling | 50 / 20000 | `vector_routes.py:4212,3963` |
| Signals | Scheduler polls | 60 s (both runners) | `observer_agent_monitor.py:236` |
| BW | Adverse cooldown / ledger lookback | 24 h / 30 d | `brand_watcher_monitor.py:442-528` |
| BW | Digest memory | 14 d, sent_uris cap 600 | `bw_digest_service.py:108` |
| BW | Triage bands | dismiss < 0.3, recommend ≥ 0.7 | `bw_incident_enrichment.py` |
| BW | Auto-run budgets | signals 2/cycle 10/day; enrich 1/cycle 8/day | `brand_watcher_monitor.py:995,1039` |
| BW | Risk damping | min(1, n/20) both periods | `brand_watcher_routes.py:3728` |
| Infra | Circuit breaker | 5 failures / 300 s / 3 half-open | `circuit_breaker.py:57` |
| Infra | LLM concurrency | 16 (env `LLM_MAX_CONCURRENCY`) | `ai_models.py:112` |
| Infra | Usage-log flush | queue 10k, batch 500, 5 s | `llm_usage_logger.py` |
| SaaS | Bedrock 429 retry ramp | 5/15/30 s same-model | `app/ai/llm.py:97` |
| SaaS | Style-guard threshold | 3.0 tells/100w AND 3 structural | `style_guard.py:37` |
| SaaS | Jobs loop | 5 s poll, 3/cycle, 20 min timeout | `skills_jobs_loop.py` |
| SaaS | Foresight TTLs | 25 h / 8 d / 32 d | `foresight_runs.py:32` |

# Appendix B — Model inventory

| Role | Model | Notes |
|---|---|---|
| Retrieval embeddings (monolith) | `microsoft/deberta-base` (768-d) via `deberta-encoder.service` :8001, on every monolith tenant that has this module, wiley included (checked 7 Oct 2026) | no cloud fallback; ingest logs and swallows encoder failures (see 3.1) |
| Retrieval embeddings (saas) | local DeBERTa (768-d), plus multilingual E5 (1024-d) | no cloud fallback by design |
| Ingest relevance embedding | `all-MiniLM-L6-v2` (384-d, CPU) | topic-vs-article similarity only |
| Relevance classifier | fine-tuned DeBERTa-base binary classifier (`models/relevance_classifier/final`, local, CPU) | live in the quick relevance gate, weighted 0.6 against the embedding |
| Enrichment classifier | fine-tuned DeBERTa-base, four heads 4/6/5/15 (`models/enrichment_model/final`) | **off the live ingest path**; reached only by `/test-process-article` and two scripts |
| **Article analysis (category, sentiment, labels, summary, tags)** | `bedrock-kimi-k2-5` → Kimi K2.5 on Bedrock | from `keyword_monitor_settings.default_llm_model`; fallbacks `bedrock-claude-haiku` then `nova-lite` (`litellm_config.yaml` `fallbacks:`), all configured with `aws_region_name: us-east-1`. Since commit `679ee413` (7 Oct 2026) auto-ingest no longer makes the second, publication-date call; the bugfixing process running on 7 Oct started before that change and still made it (2,462 `extract_publication_date_result` calls in the 7 days to 7 Oct, the latest at 10:46) |
| Model tiers (`app/model_tiers.py`) | fast = `bedrock-kimi-k2-5`; standard = premium = `claude-sonnet-4-5` | overridable with `MODEL_TIER_*`; not consulted by auto-ingest |
| Relevance LLM fallback / bulk scoring | `nova-lite` (`HYBRID_RELEVANCE_LLM_MODEL` default) / `nova-pro` | per-article default for scoring; nova-lite also translates non-English titles and summaries |
| Relevance accept tier and shadows | TypeSafe Jev (`TYPESAFE_MODEL`) | accepts clear on-topic borderline cases before the LLM where enabled; also runs shadow checks |
| Cross-encoder (rerank + CE tier) | `BAAI/bge-reranker-base` (CPU) | replaced `bge-reranker-v2-m3` on 23 Sep 2026; CE relevance tier is off |
| Legacy aliases | `gpt-5.4-mini` → Kimi K2.5 on Bedrock; `gpt-5.4` → Claude Sonnet 4.5 on Bedrock | `legacy_alias: true` in the yaml; not real OpenAI models |
| Social eval | env `SOCIAL_EVAL_MODEL` (per group `default_llm_model` first) | supervisor pass on negatives only; on bugfixing it is set to `claude-haiku-4-5`, against the cost rule below |
| Local models | Phi-3-mini via `vllm-phi3` (:8765, running, unused by monolith ingest); Qwen via `vllm-qwen` (unit dead) | in `local` inference mode the ingest relevance check turns the LLM fallback off (`use_llm_fallback` is true only for hybrid and external), so Qwen is not called on that path |

Cost policy (standing, memory `feedback_cost_conscious`): cheapest model that fits the task shape; avoid Haiku 4.5 where nova-lite/pro suffice; per-article paths never on flagship models.

---

*Sections 1.4, 2.1, 2.4–2.9 and 3.1 and the enrichment rows of the appendices were rechecked on 2026-10-07 against commit `83fecd57`.*

*Generated 2026-07-18 from the `bugfixing.aunoo.ai` monolith (branch `fix/collection-reliability`) and `saas.aunoo.ai`. Line numbers drift — treat them as anchors, not gospel.*



