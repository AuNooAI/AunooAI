# Topics, Forecast Tracker and Topic Reports — implementation spec

_Written 2026-08-19 against `emergencyfix/embedding-health-latency-load`. Describes what is
built, not what was planned. Where something is designed but not implemented it says so._

This document covers three connected surfaces:

- **Topics** — how a subject becomes a formally tracked thing, including the label
  vocabulary (the "ontology") every article about it gets classified against.
- **Forecast Tracker** — how scenarios are generated, and how they are back-tested against
  news that arrived after the forecast was written.
- **Topic Reports** — how a forecast becomes a customer deliverable in five formats.

Companion pages that go deeper on one surface each: `docs/how_it_works_topics.md`,
`docs/how_it_works_forecast_tracker.md`, `docs/how_it_works_anticipate.md`.

---

## 1. The objects, in the order they are created

| Object | Where it lives | Created by |
| --- | --- | --- |
| Topic definition + label vocabulary | `app/config/config.json` → `topics[]` | Onboarding wizard, LLM-suggested then human-edited |
| Collection rules for a topic | `keyword_groups` + `keywords` tables | Gather UI, per topic |
| Articles tagged to a topic | `articles.topic` (text) | Collectors, at save time |
| Emerging theme (a proposal) | `emerging_topics` | Weekly detector job |
| Candidate (a judged proposal) | `topic_candidates` | LLM relevance judge |
| Tracked topic (lifecycle record) | `forecast_topic_metadata` | Add-Topic wizard, or candidate promotion |
| Forecast run (the scenarios) | `future_horizons_runs` | Three Horizons LLM call |
| Deck overlay (customer-facing grouping) | `data/wiley_horizons/*_deck_overlay.json` | `wiley_overlay_agent`, human-approved |
| Assessment (the back-test) | `forecast_assessments` + `forecast_scenario_verdicts` + `forecast_article_verdicts` | Forecast Tracker |
| Report (the deliverable) | render cache + `forecast_bundle_synthesis` + `forecast_bundle_review` | Topic Reports |

Two names for a topic exist on purpose and are the single most common source of bugs. The
**corpus name** is the string in `articles.topic`. The **deck name** is what the customer
sees. `forecast_topic_metadata.source_topics` (JSONB array, migration `fa_011`) maps one to
the other, so "Quantum Advantage" can be built from articles filed under "Quantum
Computing". Any query that filters articles by the deck name and does not go through
`source_topics` returns zero rows and fails silently.

---

## 2. Topic taxonomies and ontologies

### 2.1 What we mean by each word

**Taxonomy** here means the set of topics themselves — which subjects the platform tracks,
and which keywords and sources feed each one. It lives in two places that do different
jobs.

**Ontology** means the fixed list of labels every article about a topic gets classified
against. It is per topic, five axes, and it is the contract between collection and every
downstream analysis.

### 2.2 The five ontology axes

Each entry in `config.json` → `topics[]` carries:

```json
{
  "name": "U.S. Federal R&D Pullback",
  "description": "Tracking U.S. federal research and development funding changes...",
  "categories":     ["Policy Changes", "Budget Cuts", "Agency Restructuring", "Research Priorities", "Other"],
  "future_signals": ["Significant funding reduction", "Program cancellation", "Policy reversal", "Budget restoration"],
  "sentiment":      ["Positive", "Negative", "Neutral"],
  "time_to_impact": ["Immediate (0-6 months)", "Short-term (6-18 months)", "Mid-term (18-60 months)", "Long-term (60+ months)"],
  "driver_types":   ["Initiator", "Accelerator", "Catalyst", "Inhibitor", "Blocker"]
}
```

`categories` and `future_signals` are topic-specific. The other three are usually inherited
from a generic topic ("Trend Monitoring") when a new topic is saved, so they stay
comparable across topics.

There are 13 topics in this tenant's config. The file is live UI-edited state, so it must
never be restored with `git checkout`.

### 2.3 How an ontology is created

`POST /api/onboarding/suggest-topic-attributes` (`app/routes/onboarding_routes.py:~700-950`)
asks an LLM for `categories`, `future_signals` and a structured keyword set in one call.
Model is `ONBOARDING_SUGGEST_MODEL`, default `gpt-5.4-mini`, temperature 0.2, 1500 tokens.
Three post-processing passes run on the response before the analyst sees it:

1. Future signals containing hedge words ("advancement", "breakthrough", "progress in",
   "development of", "adoption of") are dropped, because they describe a direction rather
   than a distinguishable outcome. If fewer than three survive, generic alternatives are
   padded in and the list is capped at five.
2. Keywords are forced into the five-bucket structure (companies / technologies / general /
   people / exclusions) by `ensure_structured_keywords`, then normalised for news-API
   compatibility by `app/utils/keyword_normalizer.py`. The prompt bans Boolean operators,
   parentheses, quoted phrases and names over 30 characters, because the collectors flatten
   OR-groups and the providers reject the rest.
3. If the LLM returns no keywords at all, a placeholder set is substituted so the wizard
   still advances. The placeholders are obviously fake (`"{topic} Corp"`) so an analyst
   notices.

`POST /api/onboarding/save-topic` writes the result into `config.json` through a temp file
and rename, and warns with HTTP 409 if the topic already exists in either the config or the
database. Overwrite requires `confirmed: true` in the payload.

### 2.4 How the ontology is enforced

The ontology is not advisory. Three different classifiers are constrained by it:

**LLM analysis** (`app/analyzers/article_analyzer.py`). The five lists are passed into the
prompt, and `_validate_analysis_fields` rejects any returned value not in the list, falling
back to `"Other"` and logging the violation. The analysis cache key includes an MD5 of the
sorted category list, so changing a topic's categories invalidates its cached analyses
rather than serving labels from the old vocabulary.

**DeBERTa enrichment** (`app/services/enrichment_service.py`, model at
`models/enrichment_model/final/`). This is a fixed multi-task head. Its label counts must
match `model_config.json` exactly — sentiment 4, time_to_impact 6, driver_type 5,
future_signal 15. A topic whose ontology has a different cardinality cannot use the trained
head for that axis and falls through to the LLM path.

**Zero-shot fallback** (`app/services/ontology_aware_classifier.py`). A Qwen2.5-3B served
over vLLM (`VLLM_BASE_URL`, default `http://localhost:8765/v1`) classifies a single field
against an arbitrary value list, for topics where DeBERTa has no training data. It is a
singleton with a cached availability probe, and it degrades to unavailable rather than
erroring when vLLM is not running.

**Failure mode worth knowing.** A topic with an empty ontology collects articles forever
and enriches none of them, with no error anywhere. Observer queries require
`category IS NOT NULL AND sentiment IS NOT NULL`, so those articles become invisible rather
than visibly broken. Check the ontology before investigating relevance or collectors.

### 2.5 The collection taxonomy

`keyword_groups` (`app/database_models.py:449`) is the authoritative per-topic collection
config, and is keyed by `name` with a `topic` foreign string. Per-group columns override
global defaults when non-NULL:

| Column | Effect |
| --- | --- |
| `providers` | JSON array of collectors, e.g. `["thenewsapi", "arxiv"]` |
| `social_platforms` | JSON array of xpoz platforms; NULL falls back to the `XPOZ_PLATFORMS` env default |
| `check_interval` + `interval_unit` | Polling cadence (unit is seconds-per-unit: 60/3600/86400) |
| `search_date_range` | Look-back window per check |
| `min_relevance_threshold` | Collection-time gate |
| `auto_ingest_enabled`, `quality_control_enabled`, `auto_save_approved_only` | Processing switches |
| `default_llm_model`, `llm_temperature`, `llm_max_tokens` | Per-group AI settings |
| `last_checked_at`, `next_check_at`, `last_error` | Scheduler state, indexed by `(is_active, next_check_at)` |

Deleting a topic (`DELETE /api/topic/{name}`) removes it from `config.json`, from the
database, and cascades into its keyword groups, keyword alerts and optionally its articles.
It also strips the topic from `news_monitoring.json` filters.

The collection-time relevance gate is a coarse pre-filter. The real filter downstream is
`articles.topic_alignment_score`, and every customer-facing selection must apply it.

### 2.6 The topic-map building blocks (designed, largely unused)

`app/schemas/topic_map.py` defines a node/edge graph for composing an ontology out of typed
blocks: `categorization`, `relationship`, `weighting`, `sentiment`, `classification`,
`summarization`. `Database.create_ontology_tables()` seeds ten default blocks (Categorize
Article, Topic Sentiment, Relationship to Topic, Objectivity Score, Sensitivity Level,
Journalist Summary, Time to Impact, Driver Type, Relevant Tags, …) from the first topic in
`config.json`. The function is marked `# TODO: Potentially not used` in the source. Treat
the five-axis config-driven ontology as the shipping design and this as an unfinished
generalisation of it.

---

## 3. Topic discovery and lifecycle

### 3.1 The pipeline

```
articles + embeddings
   └─► novelty scoring (per article, cached daily)
        └─► emerging-themes detector (weekly)     ── LLM theme proposal
             └─► HDBSCAN cluster pass             ── merged + deduped
                  └─► emerging_topics rows
                       └─► relevance judge (LLM, per cluster, per org profile)
                            ├─ in_scope ─┐
                            ├─ adjacent ─┤► topic_candidates inbox
                            └─ off_scope ─► auto-rejected, kept for audit
                                 └─► Promote / Snooze / Merge / Reject
                                      └─► forecast_topic_metadata (status='draft')
                                           └─► Three Horizons + paired assessment + overlay draft
                                                └─► analyst approves overlay → status='active'
```

### 3.2 Novelty scoring

`app/services/emerging_topics/novelty_scorer.py` writes `article_novelty_scores` once per
article per calculation date. `NoveltyConfig` holds the parameters:

| Component | Meaning | Weight |
| --- | --- | --- |
| `knn_distance_score` | Mean cosine distance to the `k_neighbors=10` nearest neighbours. Isolated articles score high. | 0.40 |
| `density_score` | Count of articles inside `density_radius=0.3` cosine distance, inverted and scaled 0–100. | 0.35 |
| `centroid_distance_score` | Distance to the **nearest cluster centroid**, not the global corpus centroid. Falls back to a most-similar-article approximation when no centroids are supplied. | 0.25 |

`composite_novelty_score` is the weighted sum. `outlier_threshold=75.0` is the score above
which an article is flagged an outlier.

### 3.3 Theme proposal and clustering

`theme_proposer._fetch_sample_articles` selects with
`DISTINCT ON (news_source, uri) ORDER BY news_source, uri, COALESCE(novelty_score, 50) DESC`,
so every source contributes its most novel article before any source contributes a second
one. The rows are then sorted by novelty in Python and truncated — the cap is not in the
SQL.

Two parameters that differ by caller. `EmergingTopicsConfig` defaults to `days_back=7` and
`max_sample_articles=250`; the candidate scanner overrides the window with
`WILEY_CANDIDATE_SCAN_DAYS_BACK`, default 14. The window cuts on `publication_date` here,
unlike the assessment window, which cuts on `submission_date`.

The join to `article_novelty_scores` is a LEFT JOIN with `COALESCE(…, 50)`, so an article
that has never been scored sits at the midpoint rather than being excluded. A corpus whose
novelty job has not run therefore samples as if every article were equally novel, which
degrades source diversity silently.

The sample goes to `ThemeProposer.default_model` (currently `gpt-5.4`) asking for 5–10
*specific* themes. The prompt explicitly rejects broad category names and requires concrete
framings. Each theme returns `theme_label`, `theme_description`, `search_query`,
`key_entities`, `why_emerging`. The `search_query` is then run against the embedding index
to widen the theme's article set beyond the original sample.

In parallel, `cluster_detector.py` runs HDBSCAN over recent embeddings with
`min_cluster_size=5`, `min_samples=3`, `cluster_selection_epsilon=0.0`, and a pre-computed
cosine distance matrix. HDBSCAN rather than k-means because the number of clusters comes
from the data, densities vary between subjects, low-density articles are marked noise
instead of being forced into a cluster, and the hierarchy supports splitting/merging
detection types. LLM themes and HDBSCAN clusters are merged and deduped.

A theme with 3 or more matching articles in the preceding 60 days is relabelled
`ongoing_topic` instead of `llm_proposed`, and the inbox filters those out by default.

### 3.4 The relevance judge

Unjudged `emerging_topics` rows are scored against an `organizational_profiles` row
(`WILEY_ORG_PROFILE_NAME`, default "Wiley Scientific Publisher") by
`data/auspex/agents/wiley_relevance_judge.md`. The judge sees the cluster (label,
description, key themes, keywords, up to 12 article titles, count, growth rate, velocity)
and the organisation (key concerns, strategic priorities, competitive landscape, regulatory
environment, stakeholder focus, monitored keywords).

It returns `verdict` (`in_scope` / `adjacent` / `off_scope`), `score`, a one-sentence
`rationale`, and proposed name, description and tags. The prompt instructs conservatism on
`in_scope`. On a live wileytest run, 28 clusters produced roughly 1 in-scope, 14 adjacent
and 13 off-scope.

Config: `gpt-4.1-mini`, temperature 0.2, 600-token cap, concurrency
`WILEY_CANDIDATE_JUDGE_CONCURRENCY` (default 4). Rows are unique on
`(emerging_topic_id, org_profile_id)`, so repeated scans upsert rather than duplicate.

### 3.5 Triage

**Promote** runs the full build pipeline as a background task: create the draft
`forecast_topic_metadata` row → Three Horizons (`gpt-5.4`) over the candidate's first 50
article URIs → paired live+placebo `assess_run` at `window_weeks=12`, `granularity="auto"`,
then `apply_baseline_correction` → overlay draft written as `.proposed` → candidate marked
`promoted`. The wizard opens at the overlay-review step when the job finishes. Observed
runtime is 8–12 minutes per promotion; that figure comes from operator experience recorded
in `how_it_works_topics.md`, not from an instrumented measurement.

**Snooze** sets `snooze_until = CURRENT_DATE + N`. A sweeper inside the scheduler loop runs
every 24 hours and flips expired rows back to `pending`.

**Merge** records the target topic but does not push the candidate's article URIs into it.
The target picks the articles up on its next assessment only if they already match its
topic tag.

**Reject** keeps the row forever with a free-text reason, as an evaluation corpus for
future judge-prompt changes.

### 3.6 Lifecycle state

`forecast_topic_metadata` (migration `fa_006`, extended by `fa_007`, `fa_010`, `fa_011`) is
keyed by `topic` (text primary key) and carries `display_name`, `description`, `owner`,
`status`, `tags`, `overlay_status`, `source_candidate_id`, `source_topics`, plus the
consensus-lifecycle columns `claim_statement`, `basis_consensus_pct`, `formalized_at`,
`last_evidence_cycle`, `dormant_since`.

`status` is `draft` → `active` → `archived`. `overlay_status` is `missing` →
`auto_generated` → `human_reviewed`.

The Tracked view's health dot is computed client-side in priority order: red if archived,
never assessed, assessed more than 90 days ago, or overlay missing; amber if assessed
30–90 days ago, overlay auto-generated but unreviewed, or no delivery cadence set; green
otherwise.

### 3.7 The Add-Topic wizard

For analyst-driven additions with no candidate behind them
(`ui/src/components/AddTopicWizard.tsx`, 953 lines):

| Step | Backend | Effect |
| --- | --- | --- |
| 1. Framing | `POST /api/forecast/topics` | Creates the metadata row as `draft` |
| 2. Build | `POST /api/forecast/topics/{topic}/wizard/build` | Background task: Three Horizons + paired assessment + overlay draft; UI polls and auto-advances |
| 3. Overlay | `GET .../overlay/proposed`, `POST .../overlay/approve` | Structured editor with a card preview; approve writes the production file and sets `human_reviewed` |
| 4. Delivery | `PATCH /api/forecast/topics/{topic}/delivery` + metadata | Cadence and recipient; the final action sets `status='active'` |

Wizard state persists in `localStorage` keyed by topic name, so closing the modal mid-build
is safe and reopening re-attaches to the running task. Stepping back and editing name,
description, owner, tags or source topics now saves; before 2026-08-18 the wizard reported
success and discarded them.

The Build step requires articles already tagged with the topic name (or one of its
`source_topics`). It fails with a clear message rather than auto-tagging new articles,
because auto-tagging would silently widen the topic's corpus.

### 3.8 Scheduling

`app/tasks/wiley_candidate_scheduler.py` starts in the FastAPI lifespan with a 45-second
delay plus 60–1800 seconds of jitter, so multi-tenant restarts do not stampede. Each
24-hour tick runs the snooze sweeper unconditionally, then runs a full discovery + judging
pass if `WILEY_CANDIDATE_SCAN_INTERVAL_DAYS` (default 7) have elapsed. A failed scan leaves
`last_scan_at` alone so the next tick retries. `POST /api/forecast/candidates/scan` bypasses
the cron.

Env: `WILEY_CANDIDATE_SCAN_ENABLED`, `WILEY_CANDIDATE_SCAN_DAYS_BACK`,
`WILEY_CANDIDATE_SCAN_INTERVAL_DAYS`, `WILEY_CANDIDATE_JUDGE_CONCURRENCY`,
`WILEY_ORG_PROFILE_NAME`.

---

## 4. Scenario generation (Three Horizons)

### 4.1 The framework

H1 is the declining current paradigm, H2 the transition and experimentation, H3 the
emergent future state. A run asks for 12–14 scenarios: 4–5 H1, 4–5 H2, 3–4 H3.

### 4.2 Two prompts, two shapes

`data/prompts/future_horizons/current.json` (v5) is the Future Horizons tab's prompt. It
produces only `scenarios[]`, each with `type` (h1/h2/h3), `title` (≤12 words),
`description` with inline `[n]` citations, `timeframe`, `sentiment` from a fixed
11-value list. Metadata block: `gpt-4o`, temperature 0.7, 3500 tokens, JSON response format.

`_build_topic_report_prompt` in `app/services/topic_report_service.py:210` is the Topic
Reports prompt. It asks for the whole deck in one call because the slides need
`topic_briefing` (headline, lede, 3–4 named tensions, intelligence view), `scenarios`,
exactly 3 `strategic_recommendations` (one per 0-6 / 6-18 / 18+ month horizon), 4–5
`key_insights`, exactly 3 `next_steps`, and exactly 3
`executive_decision_framework.principles`. Everything comes from one forecast so the slides
cannot contradict each other.

Three constraints in that prompt exist because of specific customer-visible failures:

- **Horizon years are computed from today**, not hard-coded. A hard-coded "2025-2040"
  produced a Q3 2026 report whose H1 window had already started and whose chart labelled
  2025 as "Present".
- **Audience scoping.** Every recommendation must be an action the reader can take within
  their own remit. Recommendations aimed at governments, regulators or funders are banned.
- **Figure rules.** Only figures that appear in a cited article, in the source's own unit,
  with the citation in the same sentence. Lakh/crore conversions and count-to-rate
  restatements are called out by name, because both produced wrong numbers in shipped
  reports.

The prompt also carries the plain-language writing rules and `CLINICAL_STYLE` from
`app/services/report_style.py` — banned words, no opening adverbs, at most one "not X but
Y" per response, at most one em dash per paragraph, no closing restatement.

### 4.3 Corpus selection and hygiene

`_rerun_future_horizons_for_topic` seeds the prompt from:

```sql
SELECT uri, title, summary, publication_date, sentiment, category,
       future_signal, driver_type, time_to_impact, quality_score,
       news_source, topic_alignment_score, topic
FROM articles
WHERE topic = ANY(:topics)            -- source_topics, not the deck name
  AND analyzed = TRUE
  AND topic_alignment_score IS NOT NULL
  AND topic_alignment_score > 0.7
ORDER BY topic_alignment_score DESC, publication_date DESC, uri ASC
LIMIT :sample_size
```

Sample size comes from `calculate_optimal_sample_size(model, "auto")` — about 180 articles
for a 1M-context model, about 90 for smaller ones including `gpt-5.4` at 400k. The
three-part ORDER BY is deliberate: articles from different source topics interleave, and
without the `uri` tie-break the numbered citations could differ between two runs over
identical data. Duplicate URIs across source topics keep their first position.

Then `app/services/report_corpus.py` runs three passes **before numbering**, because the
numbered list the model sees is the list that gets persisted and cited:

1. Blocked publishers are dropped (misinformation sites are not evidence).
2. Near-duplicate headlines are dropped, so a syndicated story is not counted five times.
3. `screen_corpus_relevance` runs a cheap LLM yes/no screen. `topic_alignment_score`
   saturates — 43 articles sat at exactly 1.00 on one topic, including plain AI business
   news — so a threshold cannot do this job. The screen fails open: on any error the corpus
   passes unchanged.

### 4.4 The call and persistence

`gpt-5*` models get `reasoning_effort=minimal` and `max_completion_tokens=16000`; anything
else gets `max_tokens=8000` and `temperature=0.7`. Reasoning models otherwise burn the
whole output budget on internal reasoning and return zero characters. Response fences are
stripped and the outer braces extracted before `json.loads`.

The run is saved to `future_horizons_runs` (`id`, `user_id`, `topic`, `model_used`,
`raw_output` JSON, `total_articles_analyzed`, `created_at`, `analysis_duration_seconds`).
`raw_output.metadata` records provenance: `source_topics`, `evidence_alignment_min` (0.7),
`evidence_sample_size`, `model_used`, `articles_analyzed`, `generated_at`.

Before persistence, `_humanize_report_prose` rewrites the narrative fields through
`app/services/wiley_humanizer.py`, gated on `WILEY_HUMANIZE` (default on). It runs on the stored
`raw_output`, so every downstream format inherits the rewritten text rather than each
export humanising separately.

The ordered URI list is saved by `save_future_horizon_articles(run_id, ordered_uris, topic)`
so `[1]` / `[2]` markers in scenario text resolve to real source URLs. The order must match
the prompt builder's order exactly.

A second LLM round then generates the Future Horizons Executive Summary cards (consensus %,
primary signal, decision fork, action window) via `generate_executive_summary_for_run`,
using the same prompt and cache key the UI tab uses so the PPTX cards and the tab agree
byte for byte. Latency on `gpt-5.4` for this step varies from about 50 seconds to about 10
minutes, which is why the progress callback fires before the call rather than after.

### 4.5 Scenario identity

`app/services/scenario_identity.py` (migration `fa_012`) exists because `scenario_idx` is
only a position in the list `assess_run` builds — original scenarios followed by promoted
ones — so it shifts whenever a scenario is promoted or skipped.

- Promoted scenarios use their `forecast_user_scenarios` UUID.
- Original scenarios get a `scenario_key`. New runs are stamped with a plain UUID hex at
  persist time by `ensure_scenario_keys`. Runs stored before the migration have their key
  derived on every read from immutable content: `sha256(run_id | horizon |
  normalize_title(title) | index)[:32]`, prefixed `d1:`. Stamped and derived keys come from
  one function, so a run keeps one identity either way.
- `normalize_title` strips to letters and digits, casefolded, with separators removed
  rather than collapsed, so "1,000" and "1000" are the same scenario.
- The index is deliberately part of the derivation, because decks repeat a heading across
  horizons and two scenarios must not collapse onto one key.

`fa_012` also replaced a unique constraint on `forecast_scenario_status` that could never
fire — one of `(run_id, scenario_idx, user_scenario_id)` is always NULL and Postgres treats
NULLs as distinct — with a CHECK that a row names exactly one kind of scenario, plus three
partial unique indexes covering keyed originals, legacy index-only originals, and
addendums.

### 4.6 The deck overlay

An overlay collapses the 12–14 raw scenarios into the 4–5 named scenarios a customer sees.
Real shape:

```json
{
  "topic": "Scientific Publishers - General Monitoring",
  "display_name": "Scientific Publishing",
  "source_deck": "...", "source_run_id": "...", "description": "...",
  "deck_scenarios": {
    "diamond_oa_subscription_erosion": {
      "deck_scenario_name": "Diamond Open Access & Subscription Model Erosion",
      "horizon": "h1",
      "consensus_pct": 80,
      "primary_signal": "...",
      "minority_view": "...",
      "decision_fork": {"favorable": "...", "adverse": "..."},
      "action_windows": {"0_6_months": "...", "6_18_months": "...", "18_plus_months": "..."}
    }
  },
  "scenario_title_to_deck_key": {"<raw scenario title>": "<deck key>"}
}
```

Generated by `data/auspex/agents/wiley_overlay_agent.md` (`gpt-4.1`,
`reasoning_effort='high'`) from the run's raw scenarios plus the completed assessment.
Written as `.proposed`, reviewed in wizard step 3, promoted to the production filename on
approve.

Two things that trip people up. Overlays are matched to a topic by the `topic` field
*inside* the JSON, not by filename, so renaming a file changes nothing
(`_load_deck_overlay`). And three of five production overlays use spanning horizons
(`h1_h2`, `h2_h3`, `h1_h3`), which the deck builder treats as display-only — a validator
written against the single-horizon assumption rejects real files.

`_build_deck_scenarios` groups the raw scenarios by deck key in overlay order, takes the
horizon from the first member (not the overlay's possibly-spanning value), takes the first
member's timeframe, and fuses `primary_signal` with every member description into one
4000-character description so the reranker has the full evidence. Provenance is preserved
as `_deck_key`, `_deck_meta`, `_db_scenario_titles`.

`source_topic_for_display_name()` is the reverse lookup, needed because sidecars and
synthesis rows written before 2026-08-03 stored display names that cannot be found in
`articles` or `future_horizons_runs`.

---

## 5. Forecast Tracker — scoring scenarios against later evidence

Given a stored forecast and a window of articles that arrived after it, the tracker answers
which scenarios are tracking, which are off, which are inconclusive, and what is happening
that the forecast did not anticipate.

**A note on stage letters.** The code labels six stages A–F in
`forecast_assessment_service.py`, and its tuning constants are named after them
(`STAGE_B_MIN_SCORE`, `STAGE_C_MARGIN`, `STAGE_D_CONCURRENCY`). The user-facing page
`docs/how_it_works_forecast_tracker.md` collapses them into five and re-letters, so its
"Stage B" is the code's B **and** C, and its "Stage C" is the code's D. This spec uses the
code's letters, because those are the names in the constants, the log lines and the
`config` blob persisted on every assessment row.

Entering the pipeline, three things are already resolved: the scenario list
(`build_original_scenarios`, deck or db level), any promoted addendum scenarios appended
after the originals, and the analyst-set status overlay.

### 5.1 Stage A — pool the window

Every article that entered the corpus between the forecast date and either today or
`forecast_date + window_weeks`. Cap `max_articles`, default 2000.

The window cuts on **`submission_date`** (when the article was collected), not
`publication_date`, so a backfill of older articles lands by collection date. Articles must
be tagged with the topic — via `source_topics` when the deck name is decoupled — and
`embedding IS NOT NULL` is a hard requirement. There is no corpus-wide fallback: a topic
whose articles were never embedded yields an empty pool rather than a widened one.

One bounded query does this, not per-scenario ANN recall. The comment on the call explains
why: when scenarios overlap heavily — thirteen peer-review scenarios describing one system
— per-scenario top-k dedupes to a tiny pool, and letting the reranker do exclusive
assignment over the full window gives strictly better recall.

**Stale constant, live artifact.** The module docstring still describes Stage A as
"pgvector recall per scenario probe (top ~150)", and `STAGE_A_TOP_K = 150` is still
defined. `_ann_search` is defined and never called; `STAGE_A_TOP_K` is referenced exactly
once, where it is written into `forecast_assessments.config`. Every assessment row
therefore carries a `stage_a_top_k` field describing a stage that does not run. Do not read
it as a tuning record.

`mode` has a third value beyond `live` and `placebo`: `shuffle` keeps the article window
live but swaps in scenario titles from another topic. The service only labels it; the
caller arranges the swap. It is a validation control, not a production path.

### 5.2 Stages B and C — score, then assign exclusively

`assign_exclusive` scores every article against every scenario with a cross-encoder
reranker. Stage B is the score gate: `STAGE_B_MIN_SCORE = 0.5` on the sigmoid'd score.
Stage C is the margin gate: an article whose top scenario beats the runner-up by less than
`STAGE_C_MARGIN` (0.04) goes to the ambiguous bucket instead of being assigned.

The margin was 0.10 and is now 0.04 because 0.10 sent 97% of articles to ambiguous even at
deck level — the reranker returns tightly bunched scores for in-topic articles, so the gate
has to tolerate honest overlap between neighbouring scenarios.

Granularity is a query parameter (`auto` | `deck` | `db`) and defaults to `auto`:

- **db** — the raw scenarios as generated, 10–14 per run.
- **deck** — the 4–5 overlay scenarios. `auto` picks this whenever the topic has an
  overlay, because margin gating works better on well-separated scenarios.

If the overlay's `scenario_title_to_deck_key` matches **none** of the run's titles — a
stale overlay written against a different run — the build falls back to db-level scenarios
and logs an error. Before that fallback existed, a stale overlay flowed straight through to
`assign_exclusive([])`, producing a "completed" assessment with zero verdicts in 0.2
seconds that the quarterly bundle then read as the topic's status.

Articles the reranker assigns to a scenario an analyst has marked **done** are routed to
the ambiguous bucket, so they still have a chance to surface as a surprise.

Reranking is behind `RERANK_ENABLED`, which defaults to `false`. Unset, every article falls
into the ambiguous bucket and every scenario returns Inconclusive. An entire assessment
coming back Inconclusive with a full surprises panel is this, not a data problem. The
service logs a warning when it runs with the reranker disabled rather than failing.

### 5.3 Stage D — classify direction

Surviving article–scenario pairs go to an LLM classifier, default `gpt-5.4-mini`. (The
prompt at `data/prompts/forecast_assessment/current.json` names `gpt-4.1-mini` in a
`model_recommendations` block; that field is advisory and does not set the runtime model.)

The system prompt states that generic topical overlap is not support, and that only
direction-matching dated evidence counts. Six verdicts:

| Verdict | Meaning |
| --- | --- |
| `supports_trajectory` | Dated evidence consistent with the predicted direction |
| `supports_state_contradicts_trajectory` | Confirms the subject, but the trajectory is stabilising or reversing |
| `contradicts` | Evidence against the predicted direction |
| `better_fits_other_scenario` | On topic, but a sibling scenario fits better |
| `neutral_context` | Background or commentary |
| `unrelated` | Off topic for this scenario |

Plus an evidence type (`milestone`, `leading_indicator`, `commentary`, `anecdote`) and a
confidence. Only confidence ≥ `MIN_CONF_FOR_VERDICT_PROMOTION` (0.5) counts. Aggregation
treats `supports_state_contradicts_trajectory` as a contradiction; the last three
categories pool into `neutral`. Classification runs at `STAGE_D_CONCURRENCY = 8` parallel
LLM calls.

Scenarios marked done are skipped here — that is where the classify spend is saved. They
are not removed from the scenario list, because `scenario_idx` is positional and dropping
one would shift every later scenario and break historical comparisons. Stage E emits a
placeholder verdict row at the same index instead.

### 5.4 Stage E — verdict per scenario

```
eff_contra        = contradicts + state_only
directional_rate  = (supports − eff_contra) / (supports + eff_contra)
velocity          = (supports − eff_contra) / months_elapsed
milestone_density = milestone-or-leading-indicator hits / confident verdicts
coverage          = supports / (3.0 × months_elapsed)
```

`coverage` anchors to an assumed baseline of about three supporting events per month. There
are no per-scenario priors.

The label is a decision tree evaluated in order:

- **Inconclusive** — fewer than 6 confident verdicts. This counts classified articles, not
  supporting ones, so six confident contradictions is not Inconclusive.
- **Off-track** — `directional_rate < −0.2`, or at least 3 state-only verdicts outnumbering
  supports.
- **Accelerating** — `velocity > 0` and `milestone_density > 0.15` and `coverage > 1.0`.
  The milestone requirement is what stops a scenario "accelerating" on op-eds.
- **On-track** — `directional_rate > 0.2` and `velocity >= 0`.
- **Stalled** — `|directional_rate| <= 0.1` and `|velocity| <= 1.0`.
- **Inconclusive** — everything else.

The thresholds live as named constants: `INCONCLUSIVE_MIN_ARTICLES=6` (was 15, too high for
three-month windows on small corpora), `DIRECTIONAL_RATE_ONTRACK=0.2`,
`DIRECTIONAL_RATE_OFFTRACK=-0.2`. The Accelerating gates (0.15 milestone density, 1.0
coverage) and the Stalled bounds (0.1, 1.0) are inline literals.

**Done** is a seventh state that never comes out of this tree. An analyst sets it, and it
suppresses Stage D classification for that scenario rather than removing it from the run.

### 5.5 The paired placebo, and the two label axes

A live-only run reports the raw support rate in the post-forecast window, which is inflated
by the base rate at which corpus articles drift toward any plausible trajectory. A paired
run also assesses the same forecast against the `window_weeks` **before** it was generated,
as a temporal control:

```
live_pool    = live.evidence_count        # assessment-level, not per scenario
placebo_pool = placebo.evidence_count

live_rate    = scenario.supports / live_pool
placebo_rate = scenario.supports / placebo_pool
net_rate     = live_rate − placebo_rate

net_rate >  0.005  → Above baseline  → "Strengthening"
net_rate < −0.005  → Below baseline  → "Cooling"
otherwise          → At baseline     → "Stable"
```

Both pools are the whole assessment's `evidence_count`, floored at 1, not a per-scenario
pool — so `live_rate` is this scenario's share of all evidence in the window, not its hit
rate within its own bucket.

Both windows are the same number of weeks, which is what makes the control fair — it
removes pool-size asymmetries from collection gaps and differing elapsed durations.

`apply_baseline_correction` pairs live and placebo verdicts by **`scenario_idx`**, not by
`scenario_key`. The two passes run back to back on one run inside a single job, so the
lists match in practice, but this is the one place in the tracker that fa_012's stable
identity was not carried through. The result is written into
`forecast_assessments.summary.baseline_correction` on the live row by a read-modify-write
of the JSONB.

`POST /api/forecast/{run_id}/assess-paired` defaults: `window_weeks=8` (1–52),
`max_articles=2000`, `classify_model=gpt-5.4-mini`, `margin=0.04`, `granularity=auto`.

Strengthening / Stable / Cooling are **not** verdict labels. They are a separate axis and
the two are reported side by side:

| Axis | Values | Question answered |
| --- | --- | --- |
| Per-scenario verdict | Accelerating · On-track · Stalled · Off-track · Inconclusive · Done | How is the evidence for this scenario behaving? |
| Baseline correction | Above / At / Below baseline | Is that stronger than before the forecast existed? |
| Customer rendering | Strengthening · Stable · Cooling | The same axis, in the deck's language |

The UI headline chip prefers the baseline label when a paired correction exists and falls
back to the verdict label otherwise. A scenario reading "Strengthening" in the header while
its card says "On-track" is correct, not a bug.

The deck always reports the baseline-corrected rate.

### 5.6 Stage F — surprises

The residual is the ambiguous bucket plus everything classified `unrelated`. Under 8
articles, the panel is skipped.

The residual is clustered on article embeddings with
`hdbscan.HDBSCAN(min_cluster_size=5, metric="euclidean")` — euclidean here, unlike the
discovery clusterer in §3.3, which uses a precomputed cosine matrix. On `ImportError` it
falls back to `sklearn DBSCAN(eps=0.35, min_samples=5, metric="cosine")`; on any other
failure, and when fewer than 8 embeddings come back, it falls back to a TF-IDF
top-terms keyword grouping. Noise points and clusters under 5 articles are dropped.

Clusters are ranked by `distinct_stories` before size, so one wire story republished by
thirteen local papers cannot outrank a theme with several independent ones. Sample articles
are deduped the same way. Each surviving cluster goes to
`data/auspex/agents/forecast_cluster_label_agent.md`, which names it and decides whether it
is genuinely on-topic. Off-topic clusters are dropped whole; off-topic articles inside
relevant clusters are pruned.

The panel is "Emerging themes". An analyst can promote any cluster to an addendum scenario,
which creates a `forecast_user_scenarios` row and re-scores. The UI follows that job to
completion and refreshes itself; before 2026-08-18 nothing watched it and the spinner never
resolved.

### 5.7 Data model

| Table | Migration | Contents |
| --- | --- | --- |
| `forecast_assessments` | `fa_001` | One row per assessment run: `run_id`, `topic`, `assessed_at`, `evidence_count`, `scenarios_count`, `ambiguous_count`, `unrelated_count`, `surprises` JSONB, `summary` JSONB, `status`, `mode` (live/placebo), `model_used`, `runtime_seconds`, `config` JSONB |
| `forecast_scenario_verdicts` | `fa_001`, `fa_012` | Per scenario: `scenario_idx`, `scenario_key`, `user_scenario_id`, `horizon_type`, `scenario_title`, `verdict_label`, the four metrics, `supports`/`contradicts`/`neutral`, `summary_md`, `top_articles`, `current_consensus_pct` (`fa_004`), `synthesis` (`fa_004`) |
| `forecast_article_verdicts` | `fa_001` | Per article–scenario pair: `verdict`, `evidence_type`, `confidence`, `rerank_score`, `margin`, `best_alt_scenario_idx`, `rationale`, `article_date` |
| `forecast_user_scenarios` | `fa_002` | Promoted addendum scenarios, with `source_assessment_id`, `source_surprise_label`, `source_article_uris` |
| `forecast_scenario_status` | `fa_003`, `fa_012` | Analyst-set status (`active` / `done`) keyed by `scenario_key` or `user_scenario_id` |
| `forecast_topic_delivery` | `fa_003` | `cadence`, `recipient_email`, `last_delivered_at` |
| `extracted_events` | `fa_008` | Actor / action / subject / magnitude events with `requires_review` and `include_in_deck` flags |
| — | `fa_009` | `locked_keys` + `edit_history` on `forecast_bundle_synthesis`, `summary_locked_keys` on `forecast_assessments` — the Quarterly Brief Editor's field locks |

Each re-run inserts a new `forecast_assessments` row rather than overwriting. The tracker
reads the most recent row per topic, and the history is what the trajectory heatmap and
`GET /api/forecast/snapshots/by-topic` are built from.

### 5.8 Run consistency

The tracker used to fall back to the most recent assessment *for the topic* when the
current run had none, and display it as though it belonged to the current run. Two
forecasts do not share scenarios or their order, so results appeared under the wrong
heading and "mark done" could hit a different scenario.

Now an unscored run says so. The older scoring is shown underneath, labelled with both
run identities, with every edit control disabled.

### 5.9 Scheduling

`app/tasks/forecast_tracker_monitor.py` runs every `FORECAST_TRACKER_CHECK_INTERVAL_SEC`
(default 21600 = 6h) and fires a paired run for any topic whose latest **completed** live
assessment for **that run** is older than `FORECAST_TRACKER_STALENESS_DAYS` (default 30),
at `FORECAST_TRACKER_WINDOW_WEEKS` (default 8) and `FORECAST_TRACKER_MAX_ARTICLES` (default
2000).

Scheduling tracks the run, not the topic. Per-topic scheduling meant a brand-new forecast
generated the morning after a scoring sat unscored for a month. Only completed scorings
count, so a failed run retries instead of holding the slot.

`_ACTIVE_RUN_JOBS` keeps one job per run at a time, cross-checked against the task manager
so a job that died without unwinding does not wedge a run out of scheduling permanently. A
task stuck in `pending` is checked against its asyncio handle rather than its persisted
status, because a task cancelled before its body ran stays pending forever.

The whole loop is gated on `FORECAST_TRACKER_AUTO_RUN` and exits immediately when unset,
which is the case on most tenants. In practice re-assessment is manual, so an amber health
dot on those tenants means nobody has pressed Reassess.

Each paired run costs roughly $3–8 and takes about 15 minutes, which is why it is off by
default.

The same loop also fires scheduled bundle deliveries. `_check_delivery_cadences` runs once
per iteration, returns immediately unless it is the 1st of the month, then fires `monthly`
and — in January, April, July, October — `quarterly` deliveries via
`wiley_delivery_service.deliver_bundle(updates_only=True)`. `forecast_topic_delivery.
last_delivered_at` guards against double-sends inside one period.
`FORECAST_DELIVERY_FORCE_DAY` and `FORECAST_DELIVERY_FORCE_QUARTER` override the calendar
checks for testing.

---

## 6. Topic Reports

### 6.1 What it is

An on-demand long-form deck for an arbitrary analyst-chosen topic set, modelled on the
135-slide "Wiley Horizons Final" deck. Sister service to `wiley_delivery_service`, which
ships the cadence-locked quarterly bundle. Differences: no cadence or delivery config, an
8-slide intro pack (team profiles, methodology, "What We Monitor"), and a content-derived
cache key.

The intro pack is built in code by `_add_branded_intro_pack` in
`topic_report_pptx.py` — navy ground, teal rules, white cards, Aunoo brandmark, one builder
function per slide. The service docstring still describes it as prepended from
`app/static_assets/topic_report_intro.pptx`, and `INTRO_TEMPLATE_PATH` is still defined in
both `topic_report_service.py` and `topic_report_pptx.py`. Neither module reads it. The
file is a 3.9 MB dead asset; editing it changes nothing in the output.

### 6.2 Report identity

```python
period_label = f"{period.replace(' ', '_')}__{sha1('|'.join(sorted(topics)))[:8]}"
```

The topic-set hash is folded into the label so two reports covering the same period with
different topics do not collide. This is a cache key, not a durable ID — see §8.

### 6.3 The build

`generate_topic_report(topics, period, rerun_forecast, force_model, progress_callback)`:

1. If `rerun_forecast`, drop the PPTX cache, then run `_rerun_future_horizons_for_topic`
   per topic (§4.3–4.4) with `force_model` or `gpt-5.4`. Progress is split across topics and
   halved within each topic, because the executive-summary round can rival the scenario
   round in latency.
2. Otherwise serve the cached PPTX immediately if present.
3. `resolve_items(topics)` loads each topic's forecast run plus the latest assessment
   summary, saved EOS (Black Swan) scenarios, consensus output, and top supporting articles.
4. `build_topic_report_pptx(items, period_label)` renders.
5. Write the render cache and the state sidecar.
6. Release lint, then reference check. Both are advisory and never block.

The render cache is per tenant: `$TMPDIR/topic_report_render_cache_{DB_NAME}`. It used to be
one shared directory keyed only by `period_label`, so two tenants generating the same topic
set for the same period served each other's decks.

### 6.4 Run pinning

The state sidecar `topic_report_{period_label}.state.json` holds `{topics, period,
run_ids}`, where `run_ids` maps **source** topic name → the `future_horizons_runs` id the
PPTX build actually used.

Every other export resolves through that mapping. Without it, each export resolved "latest
run per topic" at its own moment, so a re-run between two downloads produced a deck and an
HTML report with different scenarios under the same cover. A pin is authoritative: if a
pinned run no longer exists, `resolve_items` raises `MissingPinnedRun` and the download asks
for a regenerate rather than quietly substituting a different analysis.

The sidecar stores **source** topic names, not the post-overlay display names, because
`resolve_items` looks up by the real name. Storing display names silently dropped every
overlay topic from every export with only an info log.

### 6.5 The synthesis pipeline

The deck path reads `future_horizons_runs` directly and skips the multi-agent supervisor.
The executive summary does not exist in that output, so `ensure_bundle_synthesis` runs
`wiley_bundle_supervisor.run_pipeline` on first request for a period that has no synthesis
row, pinned to the same runs the deck used.

Stages, with their progress fractions:

| Stage | Agent | Progress |
| --- | --- | --- |
| supervisor (plans which stages run) | `wiley_supervisor_agent` | 0.05–0.10 |
| briefing (per topic, parallel) | `wiley_briefing_agent` | 0.20–0.35 |
| recommendations (per topic) | `wiley_recs_agent` | 0.40–0.55 |
| next steps (per topic) | `wiley_next_steps_agent` | 0.60–0.70 |
| event extraction | `wiley_event_extractor_agent` | 0.71–0.73 |
| cross-topic themes, with figure grounding | `wiley_cross_topic_agent` | 0.75–0.82 |
| executive summary letter | `wiley_exec_summary_agent` | 0.85–0.90 |
| expert commentary | `wiley_expert_commentary_agent` | 0.905–0.91 |
| humanize, with event / figure / entity grounding and the golden-gate check | humanize-mcp | 0.905–0.92 |
| reviewer | `wiley_reviewer_agent` | 0.92–0.97 |

The pipeline yields `{stage, status, progress, payload?}` and finishes with
`{stage: 'complete', status: 'approved' | 'revision_requested'}`. A `revision_requested`
verdict still leaves a usable payload; the exports surface the findings instead of refusing
to render.

Two details that were bugs. Locked fields survive a re-run through
`_apply_locks_after_call`, which restores locked paths after every agent call and treats an
empty agent response as "keep the prior value". And the EOS (Black Swan) scenarios passed to
the letter agent come from `_eos_scenarios` on the resolved items, the same source the deck
renders — reading the assessment summary instead (empty on this path) told the agent
`black_swan_count=0` and it wrote "no new tail-risk scenarios surfaced this quarter" under a
deck showing 24 cards.

**Where EOS comes from.** Extreme Outlier Scenarios are not produced by anything in this
document. `app/services/extreme_outlier_service.py` generates Black Swans, contrarian
analysis and wild-card futures from existing trend-convergence output on the Anticipate
surface, and an analyst saves them to the `saved_eos` table (unique on
`(topic, username, name)`) through `app/routes/eos_routes.py`. Reports read the latest saved
set per topic with `get_latest_saved_eos_for_topic(topic, max_age_days=180)`. A topic with
no saved EOS renders no Black Swan cards, which is correct rather than a failure. See
`docs/how_it_works_anticipate.md` for that pipeline.

The supervisor persists its payload itself, so a request that dies at the proxy still leaves
the row behind and the next call is instant.

### 6.6 The five formats

| Endpoint | Renderer |
| --- | --- |
| `GET /api/topic-reports/{label}/download.pptx` | `topic_report_pptx.build_topic_report_pptx` |
| `GET /api/topic-reports/{label}/download.html` | `topic_report_html` |
| `GET /api/topic-reports/{label}/download.md` | `forecast_bundle_markdown` |
| `GET /api/topic-reports/{label}/download.docx` | `forecast_bundle_docx.build_bundle_docx` — the executive summary letter |
| `GET /api/topic-reports/{label}/download-full.docx` | `topic_report_docx.build_topic_report_docx` — the full report |

The two DOCX routes are easy to mix up: the *executive* download is built by the
**bundle** module and the *full* download by the **topic report** module, which is the
reverse of what the endpoint names suggest.

All five resolve through the pinned `run_ids`. Markdown and the executive DOCX previously
called `get_latest_forecast_assessment_by_topic` instead, so the same report label could
describe different analysis depending on which button was pressed.

The MD / HTML / DOCX exports are views of the cached synthesis and never re-run the
pipeline. The PPTX path is the canonical generator.

`app/services/topic_report_pptx.py` imports `python-pptx`, which is not installed on every
tenant. Every import of it in routes and services is function-local for that reason. Shared
error types live in `app/services/topic_report_errors.py`, which has no dependencies.

### 6.7 Regenerate

`invalidate_report_state(period_label)` clears everything derived from a previous
generation, in a deliberate order:

1. Database rows first, and allowed to fail loudly:
   `delete_forecast_bundle_state("topic_report", period_label)` removes the synthesis and
   review rows. If they cannot be cleared, nothing else is touched — otherwise a period
   would end up with no deck and the old executive letter still being served.
2. The cached PPTX.
3. The **derived** parts of the sidecar. `topics` and `period` are kept, because
   `period_label` is a hash of the topic names and nothing server-side can reconstruct which
   topics a report covered. Deleting the sidecar outright made every export fail with "No
   state sidecar" until someone re-issued `/start` from memory. The stale `run_ids` are what
   has to go.

Regenerate used to drop only the cached PPTX. Because `ensure_bundle_synthesis` returns
early when a payload exists, the old executive letter was served against new slides
indefinitely.

### 6.8 Quality gates

**Release lint** (`app/services/report_lint.py`) is the machine version of the Q3 review:
`lint_run_content` over the raw output and corpus, `lint_topic_report` over the resolved
items plus the extracted deck text, `lint_outbound` over anything about to be sent. It
checks for past-dated deadlines among other things. Findings are logged and stored on the
sidecar; they never block a render.

**Reference check** (`app/services/reference_check.py`) probes every cited URL for dead
links, redirects and paywalls, at concurrency 12 with a 10-second timeout, and writes counts
plus the problem list to the sidecar. It takes about a minute for a full corpus and is
skippable with `REPORT_REFERENCE_CHECK=0`.

### 6.9 The Quarterly Brief Editor

Twelve of the 45 forecast endpoints are the editing surface for a generated bundle, under
`/api/forecast/brief/{cadence}/{period_label}`. This is where a human corrects agent output
before it ships, and it is the reason for the lock columns in `fa_009`.

| Endpoint | Purpose |
| --- | --- |
| `GET /` | Full editable state: synthesis payload, locks, edit history, review state, per-topic summaries |
| `PATCH /field`, `PATCH /topic-field` | Edit one value by JSON path, optionally locking it |
| `PATCH /lock` | Lock or unlock a path without changing its value |
| `POST /regenerate-stage` | Re-run one supervisor stage with locks respected |
| `GET /preview.pptx` | Render the current edited state |
| `POST /approve` | Mark the bundle approved |
| `GET/POST /events`, `PATCH/DELETE /events/{id}` | Curate the extracted-events list behind the deck |

`regenerate-stage` accepts `briefing`, `recommendations`, `next_steps`, `cross_topic`,
`exec_summary`, `expert_commentary`, `events` and rejects anything else with a 400 naming
the valid set. It returns a `task_id` polled through the shared job endpoint.

A locked path survives regeneration because `_apply_locks_after_call` restores it after
every agent call. That is also what makes an empty agent response safe: an empty result is
treated as "keep the prior value" rather than overwriting good text with nothing.

The whole surface is behind `WILEY_BRIEF_EDITOR`, which defaults to **on**. The intent
recorded in the code is the opposite — on for non-prod, explicit opt-in on wiley — so
disabling it on prod requires actually setting the variable. Every endpoint returns 403
when it is off.

---

## 7. Cross-cutting implementation notes

### 7.1 Authentication

There is **no global auth middleware**. `server_run.py` (gitignored) imports `app/main.py`,
which calls `create_app()`, whose only middleware is Starlette's `SessionMiddleware` —
cookie handling, not authentication. A route is protected only if it declares the
dependency.

All 60 `/api/forecast/*`, `/api/topic-reports/*` and candidate routes were reachable
anonymously over public HTTPS on every tenant until 2026-08-18. That is 45 in
`forecast_assessment_routes.py`, 8 in `topic_report_routes.py` and 7 in
`wiley_candidates_routes.py`. All three now declare it once at the router:

```python
router = APIRouter(dependencies=[Depends(verify_session_api)])
```

Four write actions additionally require `require_admin`: sending email, replacing a
production overlay file, changing delivery recipients, approving content for release.
`verify_session_api` returns 401; `verify_session` redirects with 307, which is wrong for an
API.

A report `period_label` is a cache key, not a credential — the download routes are private
for that reason.

### 7.2 Background jobs

`app/services/background_task_manager.py` runs at most `_max_concurrent_tasks` jobs (3) with
an `asyncio.Semaphore` bound to the running loop on first use. Work beyond that limit now
`await`s a slot. It previously logged "queuing task" and returned, leaving the row PENDING
with no worker — a fourth report generation or scoring run vanished without starting,
failing, or telling anyone.

`reconcile_interrupted_tasks()` runs once at startup and marks rows the previous process
left `running` as failed, skipping any task live in the current process. 65 stuck records
across three tenants were cleared on the first restart after this shipped.

Progress polling for both surfaces goes through
`GET /api/forecast/assessment/job/{task_id}`.

### 7.3 Models in use

| Step | Model | Notes |
| --- | --- | --- |
| Theme proposal | `gpt-5.4` | `ThemeProposer.default_model` |
| Relevance judge | `gpt-4.1-mini` | temp 0.2, 600 tokens, concurrency 4 |
| Three Horizons | `gpt-5.4` | `reasoning_effort=minimal`, `max_completion_tokens=16000` |
| Overlay agent | `gpt-4.1` | `reasoning_effort='high'` |
| Assessment classifier | `gpt-5.4-mini` | per article–scenario pair, the volume cost |
| Onboarding suggestions | `gpt-5.4-mini` | `ONBOARDING_SUGGEST_MODEL` |
| Cluster labelling | per agent config | `forecast_cluster_label_agent` |
| Supervisor agents | per agent `model_config` | loaded from each `.md` frontmatter |

Model IDs route through `resolve_litellm_call_params`, which maps a bare alias onto whatever
the tenant actually runs. Roughly 17 files call litellm directly and bypass the YAML
routing.

### 7.4 Multi-tenant deployment

Backend changes copy to bugfixing, wiley and wileytest. Frontend goes through
`./ui/deploy-react-ui.sh` then an rsync of `static/` and `templates/`, followed by
`sudo systemctl restart {tenant}.aunoo.ai.service`. Tenants diverge on alembic head, so
check each one's `down_revision` before copying a migration. wileytest's facade carries
local uncommitted lines, so it takes a `patch -p1` rather than a wholesale file copy.

### 7.5 Two facade traps

`DatabaseQueryFacade` has no `self.session`. `_execute_with_rollback` commits by itself, and
the `self.session.commit()` calls scattered through the facade are dead code that survive
only inside `except Exception: pass`. Copying that idiom into a method whose error handling
re-raises makes every call fail.

`get_topics_with_article_counts()` is keyed by the corpus topic name, so tracked-only topics
(`include_tracked=True` on `GET /api/topics`) sum the counts of their `source_topics`
instead.

---

## 8. What is not built

From the spec this implementation came from, roughly a third remains:

- **Durable report identity.** A report is identified by a generated label, not an ID.
  Regeneration replaces the current report rather than creating a version alongside it.
  Phase 6A (durable report manifest) and Phase 7 (immutable generations) are not built.
- **Report file durability.** Report artifacts live in a temp directory. If it is cleared,
  the HTML and full DOCX exports for existing reports stop working until a regenerate.
- **Idempotency.** Retrying a promotion after a network error can create two scenarios.
  There are no idempotency keys on task creation.
- **Task ownership.** Any signed-in user can read any background job's status by ID.
- **Phase 0 contracts / OpenAPI**, and **Phase 10 observability**, are not started.
- **Merge does not move articles.** A merged candidate's URIs are not pushed into the target
  topic; the target picks them up only if they already match its tag.
- **No per-scenario priors** for the `coverage` metric — it assumes three supporting events
  per month for every scenario.
- **The topic-map building-block framework** (`app/schemas/topic_map.py`,
  `create_ontology_tables`) is designed but not wired into the shipping ontology path.
- **Access-log review** for the anonymous-access exposure window has not been done.

### Dead and stale code found while writing this

None of these change behaviour today. They mislead anyone reading the code or the persisted
data, which is why they are recorded here rather than fixed silently.

- `app/static_assets/topic_report_intro.pptx` (3.9 MB) is never read. `INTRO_TEMPLATE_PATH`
  is defined in two modules and used by neither; `_add_branded_intro_pack` builds the intro
  slides in code. The `topic_report_service` docstring still describes the template.
- `_ann_search` in `forecast_assessment_service.py` is defined and never called.
  `STAGE_A_TOP_K = 150` is written into every assessment's `config` blob as
  `stage_a_top_k`, describing a per-scenario recall stage that does not run. The module
  docstring describes the same non-existent stage.
- `apply_baseline_correction` pairs live and placebo verdicts by `scenario_idx` rather than
  `scenario_key`, which is the one path fa_012 did not convert.
- `WILEY_BRIEF_EDITOR` defaults to on, while the comment beside it says the intent was
  opt-in on prod.
- The five-axis ontology and the `topic_map` block framework are two designs for the same
  job, with the second half-built.

---

## 9. File index

**Topics and taxonomy**
- `app/config/config.json` — topic definitions and ontologies (live UI-edited state)
- `app/routes/topic_routes.py` — unified topic listing, delete, per-topic config
- `app/routes/onboarding_routes.py` — LLM ontology suggestion and topic save
- `app/services/ontology_aware_classifier.py` — Qwen zero-shot fallback
- `app/analyzers/article_analyzer.py` — ontology enforcement and cache keying
- `app/schemas/topic_map.py` — building-block graph schema (unused)
- `app/database_models.py:449` — `keyword_groups`

**Discovery**
- `app/services/emerging_topics/{emerging_topics_service,cluster_detector,novelty_scorer,theme_proposer}.py`
- `app/services/wiley_candidate_pipeline.py` — judging, promotion, wizard build
- `app/tasks/wiley_candidate_scheduler.py` — cron loop and snooze sweeper
- `app/routes/wiley_candidates_routes.py`
- `data/auspex/agents/wiley_relevance_judge.md`

**Scenarios and tracker**
- `app/routes/trend_convergence_routes.py:2211` — `generate_future_horizons_prompt`
- `data/prompts/future_horizons/{current,emerging_topic_driver,executive_summary}.json`
- `app/services/forecast_assessment_service.py` — the five stages, deck collapse, baseline correction
- `app/services/scenario_identity.py` — stable scenario keys
- `app/routes/forecast_assessment_routes.py` — 45 endpoints
- `app/tasks/forecast_tracker_monitor.py` — per-run scheduling
- `data/wiley_horizons/*_deck_overlay.json`
- `data/auspex/agents/{wiley_overlay_agent,forecast_cluster_label_agent}.md`

**Reports**
- `app/services/extreme_outlier_service.py`, `app/routes/eos_routes.py` — Black Swan
  scenarios the reports consume from `saved_eos`
- `app/services/topic_report_service.py` — orchestration, pinning, invalidation
- `app/services/topic_report_{pptx,html,docx}.py`, `forecast_bundle_{markdown,html,docx,pptx}.py`
- `app/services/wiley_bundle_supervisor.py` — the multi-agent synthesis pipeline
- `app/services/{report_corpus,report_lint,report_style,reference_check}.py`
- `app/routes/topic_report_routes.py`
- `app/services/topic_report_errors.py` — dependency-free error types

**Migrations**
- `et_001`, `et_002` — emerging topics
- `fa_001` … `fa_012` — assessments, user scenarios, delivery, synthesis, review, topic
  metadata, candidates, events, brief overrides, consensus lifecycle, source topics,
  scenario identity

**Frontend**
- `ui/src/components/TopicsDashboard.tsx`, `CandidatesInbox.tsx`, `AddTopicWizard.tsx`
- `ui/src/components/ForecastAssessment.tsx`, `AllTopicsForecastView.tsx`, `FutureHorizons.tsx`
- `ui/src/components/TopicReportsPanel.tsx`
