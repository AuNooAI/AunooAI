Market pipeline system review — 18 November 2026

**Data quality is not fixed.** A complete collection and processing run reached the public market page, but the pipeline still changes facts after review, compares measurements of different organisations, and reports incomplete collections as successful. The principal failure is that there is no single, versioned record of an approved fact that every downstream stage must preserve.

This review covers the actual server code, persisted inputs, collection receipts, review records, event records, measurement observations, page assembly, and public HTML. It is not based solely on the earlier root-cause document or on green run statuses. The review is complete; the architectural remediation described below is not implemented. The isolated content-rewrite prototype is not a validated solution.

The code reviewed is under `/home/orochford/tenants/bugfixing.aunoo.ai` on `5.9.100.178`, HEAD `abcc4b0445cba09e7590b9b933fc8dec19d95163` with substantial existing uncommitted changes. References below are repository-relative paths and line numbers in the audit snapshot. The source archive SHA-256 is `3c56421424583411318081b2416a86736cc199c4cfcbbd03e27e74980d464e6d`. This is a review of the monolith serving market 2 and aisocnews.com, including shared entity services and adjacent publication consumers; it is not an audit of unrelated products in the repository.

**What the live cycle actually established**

The authorised run began at **08:32:13 UTC** and finished at **09:01:35 UTC**. It covered all 125 collecting vendors, preserving the configured provider budget and locks. It used production helpers but forced their cadence and arranged the final review/extraction passes after collection. Consequently it demonstrates a manually coordinated cycle, not that the normal scheduler has the same completion guarantees.

| Stage | Observed result | Quality interpretation |
|---|---|---|
| LinkedIn posts, run 16289 | 579 records received; 28 new articles; 571 parsed/mapped records across 119 of 124 requested vendors | Three explicit `dead_page` errors. Five requested vendors had no mapped post; the other two absences do not by themselves prove an error or inactivity. |
| Company profiles, 16290 | 124 records and mapped vendors; 118 new snapshots | Six unchanged profiles were reused. This is not six lost vendors. Correct attribution still does not guarantee measurements are comparable with historical profiles. |
| Crunchbase, 16291 | 120 records; 96 valid mapped records; 94 new snapshots | **24 `dead_page` errors**. A successful run label concealed substantial missing coverage. |
| LinkedIn jobs, 16292 | 437 records; 405 mapped; 134 new snapshots | 32 unmatched records included different employers and parent-company results. Rejecting these is appropriate; forcing them onto the requested vendor would reduce quality. |
| Vendor source and ATS discovery | All 125 vendors attempted, in batches of 100 and 25 | Discovery completion is not proof that each discovered URL is a usable source. |
| Vendor pages | 519 page requests across the two batches; 164 changed snapshots | A changed page is an input for review, not automatically a new announcement. |
| RSS | 51 feeds attempted; 30 new articles | Feed state retained failures for SentinelOne (429), Artemis (parse error), and Dropzone (404). The audit runner's stage-level `finished` label did not express these. |
| ATS jobs, 16299 | 284 listings; two new; run marked succeeded | Four boards were unreadable. Covered boards may close successfully, but uncovered boards must retain failure state and must not support absence/closure claims. |
| Followed accounts, 16300 | 40 posts; two new | These have a separate admission and social-quality path. |
| Keyword collection | 140 keywords; 177 new article/post records reported | This is collection throughput; some results are legitimately irrelevant or discussion. |
| Corpus matching, 16302 | 6,389 scanned; 67 new links | Matching is an attribution/admission step, not an editorial approval. |
| Review | Early wave: 23 items, seven signals. Main run 16304: 183 items, 50 signals | These denominators differ from provider rows, matched articles, and developments. |
| Entity extraction, 16305 | 14,316 candidates; 39 new events | Extraction traverses shared entity data. These are not 39 new public developments for this market. |
| Social / wider / actor passes | 15 social checks, zero accepted; zero wider candidates; 12 actor checks, all confirmed | Completion does not validate the final merged claim or its date. |
| Development builder | 116 before; 121 after | Six added keys and one removed key. One customer story changed representation/key; these are not six distinct new stories. |
| Public page | All five developments with newly added input evidence were found on the public moves/launches section pages | This confirms transport to the public output, not correctness of the five assembled items. |

The audit's expanding market/vendor/topic query encountered **374 additional records**. Of those, 302 have `first_seen_at` during the cycle, four predate it, and 68 have no first-seen timestamp. This is not a count of 374 newly published or approved market articles. There are 183 associated market-review rows; the rest of the audit pool includes records without such a row. The persisted ingest states are 278 `approved`, 40 `social_evaluated`, 28 unset, and 28 `filtered_relevance`. An ingest approval is not a content-quality certification: the generic async quality method currently returns `approved=True` without performing a quality check (`automated_ingest_service.py:1667`).

The first diagnostic snapshot failed while computing the delta because it expected `key` rather than the finished schema's `event_id`. The production processing stages had already completed and the before/after snapshots had been saved. Read-only follow-up diagnostics repaired verification without buying another collection or rerunning models. The historical runner status remains `completed_with_issues`; that diagnostic error should neither be called a production processing crash nor silently rewritten as a clean run.

Initial public requests also returned stale cached pages. Nginx uses a 90-second cache with background updating and stale serving; subsequent captures contained the new items. Verification therefore records actual source links, rendered wording, and cache responses, rather than assuming a new builder result is already the response a reader receives. The public domain's Nginx upstream was checked: it serves the bugfixing application on port 10004.

**The pipeline and its decision boundaries**

There are several ingestion lanes, followed by several publication lanes. They share tables but do not share one complete publication contract.

```mermaid
flowchart TD
  A[Vendor registry, identifiers, topic rules, source policies] --> B[Independent schedules and manual requests]
  B --> C[Paid datasets, keyword search, RSS, vendor pages, ATS, followed accounts]
  C --> D[Run receipts, snapshots, articles, raw source text]
  D --> E[Identity resolution, observations, article/vendor links]
  E --> F[Topic relevance and market admission]
  F --> G[Vendor review, press review, social review, wider review]
  G --> H[Mutable review JSON and checked writing]
  E --> I[Measured profile, funding and job events]
  H --> J[Entity events and market projections]
  I --> J
  J --> K[Stored-event page candidates]
  H --> L[Corpus page candidates]
  I --> M[Live hiring and headcount candidates]
  K --> N[Heuristic merge, actor checks, headline selection, date selection]
  L --> N
  M --> N
  N --> O[Page eligibility, ranking, section assembly, access rules]
  O --> P[Public HTML and cache]
  H --> Q[Briefings, findings, maps, analysis and feeds]
  J --> Q
  O --> Q
```

The human-sounding idea “this article was reviewed” hides several different decisions: who published it, which company acted, which market it belongs to, whether it reports a fact, which fact/type it reports, whether the fact is new, what date applies, whether the wording is supported, and whether two sources describe the same fact. Today these decisions can overwrite one another or be inferred again downstream.

| Boundary | Actual implementation reviewed | Assessment |
|---|---|---|
| Registry → provider request | `market_monitor.py`, `brightdata_linkedin.py`, `market_collect.py`, entity source policies | Canonical URL normalisation and guarded matching exist. Search-name discovery, guessed company slugs, parent pages, identifier changes, and missing per-vendor results remain distinct issues. |
| Provider response → durable input | Collection runs, `bw_vendor_snapshots`, `articles`, `raw_articles`; `entity_ingest.py` | Good durability and replay foundations. Run success and policy success are not equivalent to verified coverage. Raw article replacement and review invalidation are incomplete. |
| Input → entity and measurement | `entity_identity`, `entity_resolution`, `entity_observations`, `entity_projection` | A brand ID plus a broad source name is insufficient to establish comparable measurement identity. Estimate provenance is lost in normalisation. |
| Input → market | `market_admission`, `market_post_relevance`, `article_visibility`, `market_scope` | Several relevance mechanisms, inputs, thresholds, and persistence rules. Some readers still use separate predicates. |
| Vendor editorial decision | `market_post_review.py` draft → Jev → missed-item search → corrector → Jev → Opus → hold/store | Missing-check and retry mechanics improved by the first repair. Decision ownership, false-negative checking, input completeness, and lineage remain unresolved. |
| Press editorial decision | `review_earned` and nested `review_check.press` | Separate prompt/check/storage shape. The page's unreviewed press-seeding bypass was closed; source fallback and consumer consistency still require repair. |
| Other editorial lanes | `market_wider_review`, social and customer-fit checks, actor review | Different standards and retry behaviour. Wider review has no equivalent final Opus step and uses title/summary source text. |
| Review → events | `entity_event_extractors/*`, `entity_events.py` | Versioned extractors and evidence relations exist, but event identity is not a complete fact identity; projections can retain stale copy. |
| Events/corpus/metrics → development | `market_assessment.py` | This is a second editorial engine: classification, filtering, merging, attribution, copy selection, date selection, and provenance. It can invalidate correct upstream work. |
| Development → public page | `market_report_html.py`, report route, Cyberfuturists renderer, Nginx | Public output was inspected. Rendering consumes several separately refreshed inputs and can lag the builder through cache behaviour. |
| Development → other products | Briefing, findings, timeline, feed provision, analysis and maturity-map inputs | Some reuse the development builder, others read lower-level tables. A repair confined to one page path cannot establish consistent quality across these consumers. |
| Evaluation → “fixed” claim | Regression harness, weekly model sample, daily lint/drift report, focused unit suites | Useful checks exist, but no current check proves the full source-to-rendered-fact contract, including omissions and measured items. |

**1. P1 — Post-review merging corrupts event identity, date, and corroboration. Confirmed on the public page.**

DeepTempo provides a direct reproducible example. The source reviews are individually coherent:

| Input | Source publication date | Reviewed fact |
|---|---|---|
| `https://www.deeptempo.ai/blogs/vigil-1-0` | 28 October | Vigil SOC 1.0 release |
| `https://www.deeptempo.ai/blogs/vigil-1-1` | 11 November | Vigil 1.1 release with additional capabilities |

Before page deduplication, stored candidates `event:205016` and `event:205017` retain those separate titles and dates. With the current production functions, `same_development` returns **true**, and `_product_in_both_titles` returns **true**. After merging, the public page shows the **Vigil 1.1 headline dated 28 October**, with the 1.0 article listed as another source. The saved screenshot `market-page-vigil-audit.jpg` shows this exact result.

The failure is in `market_assessment.py:858` (`same_development`), `:1030` (shared-product matching), and `:1260` (`_merge_into`). Matching uses event family, vendor, time and overlapping product/subject names, without a sufficient release/version identity. Seed merging widens the matching word/name sets. `_merge_into` then selects the earliest seed date while permitting copy from a different seed. Correct individual reviews do not prevent this corruption.

A second public example is `event:161871`, headed **“CrowdStrike Falcon launches in Saudi Arabia with in-country data residency”**, dated 30 October and labelled **21 sources / Reported by multiple independent sources**. Its evidence includes separately reviewed announcements about third-party IOC management, Agent Graph, Falcon Guardian/Claude Cowork, managed detection, cloud security, AI Kill Switch, a mobile app, and enterprise-browser capabilities. Social records about other CrowdStrike announcements are attached too. These are distinct claims, not 21 sources confirming Saudi availability. The Saudi post itself is dated 5 November in the stored article. Merging has therefore affected both the date and what the corroboration label means.

Provenance is computed *after* matching from independent source keys (`provenance_of`, `market_assessment.py:1370` vicinity). Distinct publishers/accounts cannot establish corroboration of a particular claim when the cluster itself contains different claims. Actor checking only asks whether a company did a development and can retain a vendor when one checked source confirms it (`:1096`); it does not require every attached source to support the displayed claim.

Required repair: give each fact an explicit identity including actor, action, object, product/version, counterparty and event time where applicable. Treat article duplicates, syndicated reports, repeated promotion, later releases, and new facts as different relationships. Do not use similarity alone to union facts. After any merge, require claim-level evidence relationships; keep displayed date/copy/type tied to the same approved fact. Rebuild affected clusters and their derived counts/provenance from retained sources. Patching only the model prompt cannot repair this path.

**2. P1 — Measurement comparison ignores the identity of the thing measured. Confirmed in persisted observations and the development output.**

The cycle created `event:206541`: **“Google SecOps (Google): headcount shrank from 330392 to 825.”** Its attributes compare observations from 11 and 18 November. The retained snapshots establish that these are different organisations/pages:

| Snapshot | Count | LinkedIn company ID | Profile |
|---|---:|---|---|
| 73239 | 330,392 | 1441 | `company/google`, company name Google |
| 84148 | 825 | 18451491 | `company/googlecloudsecurity`, company name Google Cloud Security |

The drop follows an identifier correction from the parent page to the relevant security page. It is not evidence of layoffs or shrinkage. The shared entity profile extractor partitions history by `brand_id, field_key, source` (`entity_event_extractors/profile.py:83`), so both measurements are treated as one series because both use the source name `linkedin_company_profile`. This event also has no established occurrence date. Its finished output has empty article evidence and a vendor-source provenance label, showing that the measured path has a different provenance contract from the generated headcount path.

The anonymous public hiring HTML captured during this audit did **not** expose these two numbers. The defect is demonstrated in the shared development read model and persisted event, not claimed here as a visibly named anonymous-page card. Consumers of that read model can still inherit it.

There is another measurement-contract defect: `map_company_profile` creates a midpoint for small closed employee bands and flags it as `employee_count_from_band` (`brightdata_linkedin.py:656–714`). `_map_linkedin_profile` forwards the numeric employee count without that flag (`entity_observations.py:209`). Nine observations across three vendors originate from such estimated snapshots. This is not evidence of nine wrong public cards; it proves the estimate distinction is lost in the shared observation path.

Required repair: identify a measurement series by the stable provider entity ID, field definition, unit, organisational scope, method and estimate status, with validity dates for identifier changes. Start a new baseline when these change. Preserve the estimate flag through normalisation. Growth/hiring ratios, profile-change events, maps and time series must all use the same comparability rule. An extreme-change threshold alone would only hide symptoms and could also hide real changes.

**3. P1 — Classification, selection and writing have multiple owners, and rejected facts are not checked symmetrically. Confirmed in code.**

`market_post_review` asks the first model for verdict, type, customer and prose together (`_judge`, `:542`). Jev scores several of those decisions. A missed-development search revisits initial rejections. The corrector may then change verdict, type, customer and prose (`_apply_correction`, `:1197`). The Opus gate judges only current signals with checks (`judge_before_posting`, `:1312`). A correction that demotes a signal can therefore remove it from the final-judge population. Downstream page classification can filter or retype the result again.

The earlier root-cause document measured variation in repeated reads and described seven news gates and six type gates. Its historical numbers are not a newly measured error rate in this audit. The current code still contains the underlying ownership problem. The first mechanical repair correctly invalidates old checks when copy changes; it does not create a final decision for every demotion or separate fact classification from writing.

The page still applies independent rules for noise, recurring series, senior hires, milestone posts, funding/customer refinements and launch/expansion refinements, plus confidence and customer-fit thresholds. Some exclusions are sensible policy. The defect is that a reviewer approval is not the final publication decision, and the final reason is not persisted as one authoritative result.

Wider-market content is a separate example: title/body heuristics first choose an event type in `_wider_candidate` (`market_assessment.py:2677`), then a different draft/check/correct loop writes it (`market_wider_review.py:248`). It uses title/summary source material and does not take the same final-judge route. Stored failed wider readings are not returned as unchecked candidates, so a temporary unavailable check can become a lasting exclusion. The new retry handling in vendor/press review does not automatically fix that lane.

Required repair: explicitly separate market/actor admission, fact classification, wording, factual validation and publication policy. Designate one owner for each decision and make the others consume it. Writing may request a reclassification but must not silently perform one. Final outcomes must cover publish, legitimate exclusion, insufficient evidence and retryable failure, including demotions and negative decisions. Keep operator exclusions as explicit overrides. Use the same state/validation contract for vendor, press and wider lanes, while retaining source-specific collection adapters.

**4. P1 — Reviews are not bound to a complete, versioned source and policy. Confirmed in code; affected historical inputs measured.**

Source handling has improved, but the checks do not establish a universal full-source guarantee. `source_body` uses cleaned raw material where available and falls back to the stored summary; it limits the selected source to 6,000 characters, while checker inputs are capped at 6,600 (`market_post_review.py:91, :521, :668`). A short LinkedIn post can legitimately be complete in `articles.summary`; missing `raw_articles` alone does not prove truncation.

The useful measured exception is that 285 signal LinkedIn records in the 30-day query have no usable raw-source row and have a right judge. Of those, **37 summaries are exactly 1,000 characters**, consistent with the historical truncation boundary. Four other judged signal records also lack a usable raw-source row. These counts identify records needing source-completeness checks; they are not a claim that all 289 decisions are wrong.

`market_collect.land_article` uses `ON CONFLICT DO NOTHING` (`:248–276`). `keep_full_text` replaces retained raw text only when the new text is longer or an old scraper-error string is present (`:292–307`). That does not represent every genuine revision, including a shorter correction. Replacing source text does not automatically invalidate a previously stored review. Press fetching likewise falls back to a summary when full capture fails (`fetch_press_text`, `market_post_review.py:2129`).

Market admission/relevance also uses a different input: title and summary (`market_admission.py:170`, `market_post_relevance.py:203`), rather than necessarily the evidence used by the reviewer. The admission door caches previously held and refused URIs (`market_admission.py:269–276, :341–376`). A new source revision, changed identifier or corrected policy does not by itself re-open those answers.

Required repair: retain immutable source revisions with content hash, provider/source identity, capture time, publication date, extraction/completeness status and revision relationships. Record exactly which evidence spans and source revision each decision used, along with prompt/model/schema/policy versions. Distinguish unavailable text, a summary, a source excerpt and a complete source. Re-open downstream work when dependencies change; make permanent operator exclusions different from obsolete automated refusals. Rehydrate the identified historical truncation candidates before rejudging them.

**5. P1 — Collection success, per-vendor coverage, processing completion and publication completion are conflated. Confirmed by the live run.**

Runs 16289 and 16291 were labelled succeeded despite three post errors and 24 Crunchbase errors. The provider-error audit reused the already-paid snapshots. The source patch prepared later counts these errors and preserves the failed vendor IDs; the live cycle did not use that repaired accounting.

The old policy-advance hook can mark all requested vendors successful when a run closes, including vendors whose records were provider errors. The same general hook can erase ATS failed-board backoff after the ATS collector has correctly recorded uncovered boards. Source readers can then claim coverage which did not occur. Estimated billable counts and budget state also depend on accurate provider-error accounting; actual external invoices were not audited.

Conversely, no new row can be a perfectly successful unchanged reading. Profiles demonstrate this: 124 mapped readings with 118 new snapshots. Unmatched job records can also be a successful rejection of the wrong employer. A zero cannot mean all of “unchanged”, “no activity”, “not requested”, “wrong company”, “blocked”, “failed” and “not yet processed”.

Required repair: retain a per-request/per-entity source receipt with explicit outcomes, independent of batch status. A batch can finish with partial coverage. Advance success timestamps only for entities actually covered; preserve failed-board/provider backoff. Only a complete, comparable source observation may support an absence/closure claim. Track delivery, normalisation, admission, review, event publication and public availability as separate completion facts linked by a cycle ID.

The additional accounting patch in the source tree addresses part of this issue and has focused tests. It does not repair source identifiers, corrupted event clusters or content decisions. It must not be presented as the data-quality fix.

**6. P1/P2 — Normal scheduling does not enforce a source-to-publication dependency chain. Confirmed in code.**

`_poll_market` currently reconciles existing jobs, matches the corpus, reviews posts and extracts events **before** collecting followed posts, discovering/fetching vendor pages, and dispatching new paid datasets (`market_monitor.py:650–725`). Paid responses arrive asynchronously and are normalised later. That hook does not provide a durable continuation through every downstream review and publication stage.

Default cadence separates corpus matching (four hours), post review (daily), entity events (daily) and actor review (four hours), with market-specific overrides possible (`market_monitor.py:193–217`). Thus the next tick is not necessarily a retry of the newly landed input. A daily review can finish before that day's input arrives and legitimately defer it until the following day. Independent topic/map/analysis refreshes can describe different cutoffs.

The five-post-per-vendor collection cap is a deliberate spend control (`market_monitor.py:135` vicinity), but the code comments acknowledge that a missed post is not re-offered. A longer outage or higher posting volume needs an explicit catch-up policy. This audit did not measure a complete historical recall rate or buy an unlimited backfill.

Required repair: durable, idempotent work keyed by the source revision and market policy, advancing through the required dependencies. Schedules should discover overdue work and provide recovery, rather than imply downstream readiness. A collection cycle needs an expected-entity manifest, accepted cutoff/watermark, pending/retry outcomes and a publication receipt. Analysis/map refreshes should identify the data version they summarise. Keep provider budgets, locks, caps and deduplication safeguards while defining an explicit bounded catch-up strategy.

**7. P2 — Mutable review storage and stale projections make replay and cross-surface consistency unreliable. Confirmed in code and data.**

The review upsert overwrites `review_check`, preserving the `relevance` subkey only (`market_post_review.py:1577–1630`). Other separately computed decisions such as actor/customer-fit/happened metadata can disappear on a reread. There is no append-only journal showing the complete sequence of decisions on a particular source revision. Revalidation can therefore change publication readiness and lose context without a coherent version transition.

`entity_events.project_to_markets` updates corroboration, status, entity ID and update time on conflict, but does **not** refresh title, description or event date (`entity_events.py:428–439`). The audit found 157 different titles and one different date among 2,585 active market-2 projections joined to their entity events. This query covers active history, not only the last 30 days. A difference is not automatically a wrong public headline—the public page rereads some fields—but it proves consumers are not reading one identical representation.

The public development builder combines stored-event, corpus and live metric paths. A customer item changed key from stored event to corpus representation during the cycle while retaining the same story. Counting added IDs therefore overstates new stories. `finish` exposes the surviving candidate key (`market_assessment.py:2093`), rather than an invariant publication identity.

Required repair: keep immutable stage decisions and assemble a versioned published-fact record. Recompute projections from that record or update every derived field atomically, with explicit supersession/retraction. Preserve review sub-decisions only when their source and policy dependencies still match. Give a published fact a stable ID independent of which candidate path represented it or where it ranks.

**8. P2 — Market inclusion and output fields are not shared consistently by every consumer. Confirmed in code; some risks remain latent.**

`market_scope.shown_sql` combines exclusion, vendor relevance and generic article visibility (`market_scope.py:21`). The guard test itself lists readers not yet migrated: analysis, publish, weekly posts, lists, horizon, benchmark, findings, seeding store and routes (`tests/test_market_scope.py:22`). Those consumers require an explicit comparison, not an assumption that a page repair covers them. Some feed endpoints correctly reuse `material_developments`; that is useful but also propagates its measurement/merge defects.

There is a specific latent contract mismatch: review-created rows deliberately leave `ma.score` NULL (`market_post_review.py:1581`), whereas `market_corpus.articles` always requires `ma.score >= :ms` (`market_corpus.py:1590`). No currently eligible 30-day rows met this NULL-score condition in the live query, so this is a code defect/risk with **zero measured current affected rows**, not an explanation for today's missing articles. It must be covered before changing admission paths or backfilling reviewed-only rows.

`finish` exposes both a plain source-derived `summary` and a checked `dek` (`market_assessment.py:2093–2145`). Consumers choose among them. Headline alias/spelling transformations and post-merge headline replacement also occur after individual review. The exact assembled headline, date, type, vendor and summary bundle is not the object the upstream final judge approved.

Required repair: define one publication schema and explicit field provenance. Separate source quotations, publisher text and checked editorial writing. Every surface must either consume the same approved fact version or declare its different purpose/eligibility policy. Rendering may format fields but must not silently reclassify a fact or select incompatible copy/date fields. Validate the final assembled record and its rendered representation.

**9. P2 — Evaluation currently permits a “passed” result without testing the failures found here. Confirmed in the harness and quality scripts.**

The 38-case regression harness is valuable for previous reviewer mistakes, but `_shown` calls `classify_record`, `checked_writing` and two vendor guards. It does not run the actual stored-event path, market SQL, actor/customer checks, measured-event extraction, merge/deduplication, public route, access policy or final HTML. A perfect result on that harness cannot establish end-to-end quality.

The harness also skips missing source cases but prints `len(cases) - failed` as passed. With `--repeat`, cases fail only when they fail in a majority of runs; intermittent wrong outputs can therefore finish with a successful exit. See `eval/market_review_regression/run.py`, `_shown` and `main`. These are reporting weaknesses, not evidence that a particular previously reported run actually skipped a case.

`scripts/market_quality_sample.py` samples published items only, excludes hiring/headcount from its pool, uses `claude-opus-5` (also the final review judge), and sends type, company, headline, checked dek and selected sources. It does not explicitly grade the displayed date, every evidence-to-claim relationship, the measured path, or excluded items. This explains why correct-looking reviewer scores would not detect the new Google comparison and may miss cluster corruption. The daily quality report adds useful rendered lint/drift/digest checks, but those do not establish factual precision or recall.

Required repair: keep the existing regression cases, make skipped/unanswered/flaky outcomes explicit and non-certifying, and add integration fixtures from raw source through public HTML. Include the real event store and metric paths, not a simplified substitute. Maintain human-labelled samples of both published and excluded inputs, stratified across source lanes and failure conditions. Measure wrong inclusions, missed facts, wrong actors/types/dates/numbers, bad merges/splits, invalid comparisons, evidence completeness and time to publication separately. A model grader is a diagnostic; it is not an independent estimate of truth.

**What was excluded, and why that matters to the review**

The first trace labelled 16 reviewed signals “unexplained absence”. All 16 were subsequently checked against source publication dates and were older than the 30-day page window. Examples include older DeepTempo product/customer posts and Spectrum's April funding announcement. These are legitimate date-window exclusions, not 16 false negatives. The corrected CSV records `outside_date_window` for them.

The trace also identifies commentary/noise, research (not enabled as a development for this market), award/other vendor updates, market-scope rejections and a customer-fit rejection. Those categories explain routing, not the correctness of every decision. In particular, the historical root document's 93 eligible signals excluded downstream are not automatically 93 mistakes. There remains no independently labelled recall audit of all such exclusions.

Three associated market rows remained without a vendor/press review: two Anton Chuvakin social posts and an OpenPR market-research article. These must be interpreted by their social/press eligibility paths, rather than counted as three failed vendor reviews. No retryable vendor/press review flag remained among the audited added records at verification time. A wider-lane unavailable check still needs its own retry semantics, as described above.

The corrected evidence trace contains all 374 audit-pool records with dates, review states, event links, development links and recorded public-source locations. It permits follow-up without another provider collection. It does not label every article's factual correctness or turn absence from a page into proof of an error.

**Existing safeguards worth keeping**

The pipeline already has useful building blocks: durable snapshots; content deduplication; retained failed inputs; bounded provider spending; source policies and backoff; guarded employer matching; raw-text capture; generic relevance evidence; source ownership and wire classification; model checking; operator exclusions; source links; and a common development builder used by some downstream feeds. RSS has explicit partial-fetch/checkpoint handling and a pending insertion replay mechanism. ATS distinguishes covered and uncovered boards. The first repair corrected concrete missing-check/stale-check/retry failures.

The problem is that these safeguards enforce local conditions, while the final product relies on relationships between them. A correct employer match does not establish historical metric comparability. A checked headline does not validate a merged date. Distinct publishers do not corroborate the same claim unless the claim relationship was established. A completed run does not make every expected vendor covered.

**One coherent remediation sequence**

This should be delivered as an integrated change with a replay/migration and publication verification, not as another series of unrelated phrase exceptions.

| Order | Change and dependencies | Completion evidence |
|---|---|---|
| 1 | Establish source-revision, identity, measurement and fact-publication contracts. Capture the current affected records and baseline outputs. | Versioned schemas; explicit inputs/outcomes; stable IDs; source hashes; no source or metric scope guessed from a broad source name. |
| 2 | Repair source receipts, identifier validation and measurement comparability. Integrate the prepared accounting patch after reconciling it with current runtime/source state. | The 24 dead Crunchbase pages remain visible as failed coverage; unrelated job employers remain rejected; Google and Google Cloud Security are distinct measurement series; estimate flags survive normalisation. |
| 3 | Implement dependency-driven continuation and replay using retained inputs. | A late webhook or changed source revision automatically reaches review/event/actor/publication work, or a durable explicit pending/error state. Crash recovery does not require buying the source again. |
| 4 | Give admission, fact classification, writing and final publication policy explicit ownership. Apply the same outcome contract to vendor, press and wider lanes. | Demotions and negative decisions have final reasons; unavailable checks retry; writing cannot silently change classification; operator overrides persist intentionally. |
| 5 | Replace similarity-based fact union with evidence/fact relationships; reconcile stored events and projections. | Vigil 1.0 and 1.1 stay separate with their correct dates; the CrowdStrike cluster splits into distinct facts; source/provenance counts refer to the displayed claim; projections reflect the current fact version. |
| 6 | Migrate publication consumers to the versioned fact/measurement contract. | Public sections, vendor pages, feeds, findings, briefings and analytical inputs apply declared policies and preserve the approved fields. Ineligible or stale decisions do not silently re-enter through a fallback path. |
| 7 | Replay affected historical inputs within a bounded window, with before/after reviewable diffs. | Known truncation candidates rehydrated; obsolete decisions explicitly superseded; no mass reset of human exclusions; no deletion of source evidence. |
| 8 | Run one complete acceptance cycle including delayed/partial/unchanged sources and public cache behaviour. | Every expected entity/input accounted for as published, validly excluded, pending or failed; final public copy/date/type/source relationships verified; quality findings closed with evidence. |

Acceptance fixtures must include the two release versions, the multi-announcement CrowdStrike cluster, the parent-to-product profile switch, a band estimate becoming an exact count, homonymous job employers, a provider partial batch, an unreadable ATS board, a failed wider checker, a corrected shorter source revision, a source arriving after the daily review, a transient failure after a correction, an operator exclusion, research disabled by market policy, and the legitimate old-news exclusions. These cases test different boundaries of the same contract.

The acceptance claim should identify code/config/policy/model versions, the source/cycle watermark, pending/error coverage, actual rendered URLs, and human-reviewed content results. Raw collection counts, a model's self-agreement, and a passing simplified review harness are insufficient evidence by themselves.

**Repair and activation status at this review**

| Work | Status | What its validation does and does not prove |
|---|---|---|
| Missing/incomplete checks; stale checks after corrections; transient vendor/press retry; review failure accounting; unreviewed press seed bypass; research validation | Installed and activated by service restart at 08:20:06 UTC, PID 3629425 at inspection | 31 focused reliability tests pass. Earlier combined verification: 314 passed, two pre-existing failures. These tests mock model/checker calls and prove mechanical cases, not content accuracy. |
| Provider-error coverage, per-vendor policy advancement, ATS failure-backoff preservation and partial-attempt cadence | Changes are in the source tree, with backups and tests; **no subsequent service restart or full activation verification** | Eleven focused coverage tests pass; entity ingest/scheduler suite 54 passes; combined reliability/collection checks 139 passes and one known baseline failure. A running Python process can retain older imported code, so source presence must not be equated with activation. |
| Proposed classification-before-writing rewrite | Isolated in temporary/scratch directories, not installed | Syntax checked only. It has not passed the real pipeline acceptance tests and does not address all findings in this review. |
| Event identity/merging, comparable metric series, source-revision decision lineage, dependency continuation, unified publication contract, comprehensive quality evaluation | **Not repaired** | These are the principal remaining data-quality repairs. |

The two baseline test failures are the public-route/session allowlist test in `tests/test_market_collection.py` and the market-reader guard in `tests/test_market_scope.py` (the existing `market_review.py` reader). They were reproduced before the first repair. They remain unresolved and should not be hidden by calling the overall suite green. Tests were not repeatedly broadened without a new implementation change.

No further application-code changes or restarts were made during the system review. The review used retained paid results and read-only diagnostics, plus public page inspection. It did not send reports/emails, delete evidence, clear review queues, reset exclusions, or activate the proposed rewrite.

**Evidence and remaining limits**

The accompanying `market-pipeline-system-evidence.json` contains the cycle state, provider audit, corrected public verification, event case studies, source/measurement details, projection counts and evaluation caveats. `market-pipeline-input-trace.csv` contains the corrected 374-record trace. `market-page-vigil-audit.jpg` captures the public release/date defect. Intermediate source and HTML captures remain in `/tmp/codex_market_full_cycle_20261118` on the server and in the local audit scratch area.

This review demonstrates specific defects and code-level causes. It does not establish the true market-wide error rate, grade every exclusion, verify every valid Crunchbase slug against the intended company, measure historical collection recall, audit external provider invoices, or certify every analytical model's derived ranking. Those limits are reasons to include the corresponding checks in acceptance, not reasons to call the pipeline fixed.

**The actionable conclusion is that the pipeline needs a shared evidence-to-publication contract, with comparable measurement identity and claim-level event merging. Collection is reaching the system and the public page; the system still changes what that evidence means before readers see it.**
