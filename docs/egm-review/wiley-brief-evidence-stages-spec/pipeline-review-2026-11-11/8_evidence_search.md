# Review 8: evidence search, evidence monitor, source capture, evidence run script

Tree: `/home/orochford/tenants/wileytest.aunoo.ai`. Read on 11 Nov 2026. Nothing was edited.

Short names used below:

- `wes` = `app/services/wiley_evidence_search.py` (4,285 lines, read in full)
- `mon` = `app/tasks/wiley_evidence_monitor.py` (1,078 lines, read in full)
- `wsc` = `app/services/wiley_source_capture.py` (1,141 lines, read in full)
- `run` = `scripts/wiley_evidence_run.py` (187 lines, read in full)
- `wac` = `app/services/wiley_assessment_controller.py` (read only lines 88-115, 222-275, 1188-1246, 1313-1320, 2015-2160, 2236-2295, 2519-2593, 2788-2806, 3115-3264)
- `gates` = `app/services/wiley_evidence_gates.py` (read only lines 560-735)
- `wrb` = `app/services/wiley_run_budget.py` (read in full)

What I did not read: `wiley_event_extraction.py` (only signatures and three constants), `wiley_condition_collection.py` (header and a grep), `brightdata_web.py` (a grep), `forecast_tracker_monitor.py`, `wiley_candidate_scheduler.py`, the bundle supervisor. Where a statement depends on one of those, it says so.

## What the stored Q4 data says (read before a database block)

I ran two read-only `SELECT` batches against the `wileytest` database to check the code reading against the stored rows. A third batch was blocked by the permission system, so two questions stay open (listed at the end of this section). No row was written.

- **Protocols.** All 29 scenarios are at version 2. Version 1 was written on 20 Oct (19:35 to 20:17 UTC) by the writer and checker. Version 2 was written on 9 Nov by `wiley_evidence_search:window_advance`, which copies the check result. **6 protocols have verdict `pass` and 23 have `revise`** (98 checker issues and 2 structural issues between them). So "all 29 are incomplete because the checker said revise" is not the whole cause.
- **The 6 that passed:** Attacks on Expertise & Peer Review / "Integrated Intelligence Networks Replace Traditional Peer Review"; Patent Cliffs / "Biosimilar Partnership Models" and "Ecosystem Business Models"; Scientific Publishing / "Hybrid Open Access Models Fragmenting Market" and "Peer Review Systems Reaching Limits"; U.S. Federal R&D Pullback / "Open-Source and Multi-Stakeholder Governance Emerges".
- **Stored coverage.** 29 of 29 are `incomplete`. The reasons, counted across scenarios: queries that ended `failed` or `rate_limited` (several hundred condition lines); "N live events of this topic have no current check against their source" on all 29; events held out by the source check or the passage check on most; "protocol checker verdict: revise" on 23.
- **The evidence job's ledger (run id 96354aee…).** 22,711 rows, dated 21 Oct to 10 Nov 05:04. The run id has been reused since 21 Oct. In those rows:
  - `thenewsapi`: 8,595 rows, every one `failed` with `AttributeError 'TheNewsAPICollector' object has no attribute 'collect'`.
  - `newsfirehose`: 1,569 `zero_results`, 0 `succeeded`, 2,042 `budget_exhausted`. NewsFirehose returned nothing for any query of the job.
  - `brightdata`: 55 `succeeded` (5 admissions), 16 `timeout`, 2 `failed`, 3,379 `budget_exhausted`.
  - `stored_ann` 3,611 `succeeded`; `stored_ilike` 2,064 `succeeded` and 1,374 `zero_results`.
  - So the job's evidence came from stored articles plus 55 Bright Data searches. The outside news providers contributed nothing to it.
- **Assessment-controller research runs, 10 Nov 08:31 to 21:32** (other run ids): `newsfirehose` 869 `succeeded` with 2,787 admissions counted on rows; `thenewsapi` 310 `succeeded` with 380; `brightdata` 30 `succeeded`, then **1,620 `rate_limited`** rows from 12:44 on.
- **Admissions for Q4: 3,926**, all `admitted_by = wiley_evidence_search`. By rule: `label`/supports 2,266; `label`/challenges 1,227; `challenge_floor` with top label `irrelevant` 348; `challenge_floor` with top label `neutral` 28; `discovery_on_subject` 57. Of the 3,493 `label` admissions, 175 had a top probability under 0.4 and 1,227 under 0.6.
- **Events.** 17,763 live events in the period. 346 of them cite an article whose admission was recorded as `challenge_floor`.
- **Payload.** `evidence_run.run_id` = 96354aee…, `as_of` = 2026-11-09, `topics` = null (all). `evidence_runs` (the run history) is empty.
- `wiley_condition_keywords` has no rows, so the condition-keyword sweep and sync have nothing to work on.
- `runs/USER_STOP_20261021` does not exist, so the user-stop switch is off.
- The two agent files were last changed on 20 Oct 19:27 UTC, before the first protocol was written, and all 29 protocols carry one prompt stamp. That points to "not stale", but I could not compute the current stamp without running the application.

Open, because the third query was blocked:

1. How the job's ledger rows split between protocol version 1 and version 2. Coverage counts only version 2 rows.
2. How many Q4 admissions have no "extracted" mark on any ledger row of their topic (the killed-run state in defect B7).

---

## A. Walkthrough

### A0. Entry point: `scripts/wiley_evidence_run.py`

- `main` (`run`:62). Installs the usage ledger, parses arguments, then:
  - `--status` prints payload `evidence_run` and exits. Reads only.
  - `--estimate` prints counts and a dollar figure and exits. Reads only.
  - Otherwise it needs a spend cap (`--confirm-budget` or `WILEY_RUN_BUDGET_USD`), else exit 2.
  - Takes the period lock: topic-scoped when exactly one `--topics` value is given, else period-wide (`run`:114-115). Exit 2 if held.
  - Starts `BudgetWatch` and calls `wes.run_evidence_job`. A `ValueError` prints and exits 2. Exit 1 if any stage is `failed`.
  - Writes: whatever the job writes. On cap, `_on_cap` (`run`:123) marks the running stage `failed` in the payload.
- `_status` (`run`:47): formats the stage list. Pure.
- `_estimate` (`run`:153): reads the bundle topics, latest protocols, window articles per topic and period events; returns `wrb.estimate_run`. It multiplies every period event by the judge rate, so for Q4 the judges line would be about 17,763 × $0.0083 = about $148 whether or not the judges re-judge everything (I did not read the judges).

### A1. The job loop

- `run_evidence_job` (`wes`:4198). Runs the stages in `STAGES` order and records each in payload section `evidence_run` before and after.
  - Reads: payload `evidence_run`; stored protocols (through `_resume_window`).
  - Writes: payload `evidence_run` (whole section, each save).
  - A stage marked `done` is skipped unless `force`. Starting a stage sends every later stage that is not pending back to `pending` (`wes`:4256-4263).
  - `new_run` or no stored run id makes a fresh state with a new run id (`wes`:4220-4223). The old state is overwritten. Nothing here copies it to `evidence_runs`.
  - Raises `ValueError`: unknown stage (`wes`:4218); a `--topics` list that differs from the run's own (`wes`:4227, `topic_mismatch_problem` `wes`:4135); a later `as_of` when later stages are done (`_resume_window` `wes`:4188). A stage's own exception is caught and stored as `failed`; the loop stops.
  - No model call of its own. No spend cap of its own.
- `topic_mismatch_problem` (`wes`:4135), `earlier_stage_problem` (`wes`:4150): pure checks.
- `_resume_window` (`wes`:4160): if the protocols stage is done and a later `as_of` is asked for, calls `advance_window` for each protocol that ends earlier. Writes new protocol versions. No model call.

### A2. Stage 1: protocols

- `_stage_protocols` (`wes`:4019). Calls `build_protocols`. Raises `RuntimeError` only when a scenario's status is `failed` or `no_scenarios`. A protocol stored with verdict `revise` or `failed` does not fail the stage.
- `build_protocols` (`wes`:1472). For each topic and each deck scenario:
  - Reads: bundle topics; latest protocol per scenario; the topic's assessment and its forecast run (`forecast_inputs` `wes`:1262); topic definitions from config; the two agent prompts.
  - **Kept** when a protocol exists, `force` is false and its prompt stamp matches: no model call. With a later `as_of`, `advance_window` writes a new version.
  - **Rechecked** when the stored verdict is `failed` (the checker never answered): `recheck_protocol` (`wes`:1435), one checker call, new version with the same content.
  - **Rewritten** when there is no protocol, or `force`, or the prompt stamp differs.
  - Writes: one `wiley_evidence_protocols` row per rewritten, rechecked or advanced scenario (`insert_protocol` `wes`:932, version = max + 1).
  - Model calls per rewritten scenario: 2 to 4. Attempt 1 is one writer call (`wiley_evidence_protocol_agent`, `claude-sonnet-5-5`, 6,000 tokens out) and one checker call (`wiley_evidence_protocol_checker_agent`, `claude-opus-5`, 12,000 tokens out). Attempt 2 is a second writer call plus a second checker call when attempt 1 was `revise` or had structural issues, or one checker call alone when the checker failed. There is no attempt 3.
  - Also per attempt: one local embedding and one exact vector scan per condition (`measure_topic_overlap` `wes`:1294). Not paid.
  - Raises `RuntimeError` when a model alias is missing from `litellm_config.yaml` (`wes`:1556). `_call_agent` itself returns `{}` on any model or JSON error, so a writer failure becomes status `failed` and a checker failure becomes verdict `failed`.
- `normalise_protocol` (`wes`:448): pure. Gives components ids `c1…`, conditions ids `c1.s1` (support) and `c1.x1` (challenge), discovery ids `d1…`. Cuts queries to 5. A condition with no queries gets its own text as one query. Drops and reports a condition with no text, a bad intent or an unknown component.
- `protocol_problems` (`wes`:621): pure. Structural faults: no claim; no components; a component with no support or no challenge condition; a condition with fewer than 3 queries; a window that is missing or inverted.
- `faithfulness_problems` (`wes`:664): pure. Flags the word "overlay", and any digit string in the claim, a component claim or a condition text that the forecast text does not contain. "G7" needs a "7" somewhere in the forecast text.
- `_check_protocol` (`wes`:1394): one checker call. Any exception, non-object reply or verdict outside `pass`/`revise`/`fail` becomes verdict `failed`.
- `_apply_check` (`wes`:1415), `_proposed_for_check` (`wes`:1426), `_checker_view` (`wes`:1327), `included_source_topics` (`wes`:586), `upgrade_source_topics` (`wes`:595), `checker_issues` (`wes`:605): pure.
- `missing_agent_models` (`wes`:1333), `prompt_stamp` (`wes`:1351), `stamp_is_stale` (`wes`:1374), `stale_prompt_reason` (`wes`:1382): read the loaded agent prompts. The stamp is a hash of the prompt and model config as the running process loaded them.
- `advance_window` (`wes`:1625): writes a new protocol version whose only change is `window.as_of`. Copies the check result. No model call.
- `latest_protocols` (`wes`:1653): reads the newest version of each scenario and adds `version`, `protocol_id`, `stale_prompt`.
- `forecast_inputs` (`wes`:1262), `_deck_scenarios` (`wes`:1234), `_run_scenarios` (`wes`:1250): read the assessment and the forecast run.

**How a protocol is written and checked.** The writer gets the forecast text, the deck overlay, the forecast date and the other topics' definitions. Its JSON is normalised. Code then lists structural and faithfulness faults. The checker gets the forecast text, the overlay, the normalised protocol and the proposed sister topics, and returns `verdict`, `issues` and a decision per sister topic.

**What "revise" means.** The checker prompt says the verdict is `pass` when it found no issue and `revise` otherwise. It is told to report an issue in eight cases: the claim says more or less than the forecast; a condition rests on an overlay figure; a component lacks a support or challenge condition; a challenge condition only describes absence of support; a condition is not observable in news; queries would not find reports; a milestone is counted as the outcome; discovery or alternatives are missing or repeat the conditions. One issue of any kind gives `revise`.

**What makes a protocol pass.** The loop stops as passed only when the checker returns `pass` and the code-side list is empty (`wes`:1608). That must happen on attempt 1 or after the single rewrite. A protocol still at `revise` after attempt 2 is stored as it is. A later run keeps it: only `force`, a changed prompt stamp or a verdict of `failed` triggers new work (`wes`:1513-1539). `revise` never triggers a rewrite.

### A3. Stage 2: embed_rejects

- `_stage_embed_rejects` (`wes`:3851). Runs `scripts/wiley_embed_window_rejects.py --apply` as a subprocess, once per distinct protocol window, for every topic on the site that has articles in the window.
  - Reads: protocols; article counts per topic. Writes: article embeddings (through the script; I did not read the script).
  - No model API call. It uses the local encoder. Timeout 6 hours per window.
  - Raises `RuntimeError`: script missing; no protocol has a window; non-zero exit. `subprocess.TimeoutExpired` after 6 hours.
- `_protocol_windows` (`wes`:3836), `_site_db_name` (`wes`:3847): helpers.

### A4. Stage 3: extraction

- `_stage_extraction` (`wes`:3934). Calls `run_event_extraction(judges=False, run_id=…)` for the run's topics. Raises `RuntimeError("extraction incomplete: …")` when `extraction_failures` (`wes`:3896) finds a topic error, a failed batch, fewer articles read than approved plus admitted, or a failed sub-stage.
  - Paid: the reader model, per batch. The rate in `wrb`:31 is $77.29 for 58,463 articles. I did not read `run_event_extraction`.
  - Writes (per `wes`:2547-2558 and extraction lines 3498-3510): events, and payload `extraction_coverage[topic]` with `window`, `source_topics`, `protocol_versions`, `read_uri_digests`.
- `captures_on` (`wes`:2466): true when the `wiley_source_captures` table exists and `WILEY_SOURCE_CAPTURES` is not off.

### A5. Stage 4: retrieval

- `_stage_retrieval` (`wes`:4047). Calls `run_directed_retrieval`, then `source_check_period` for the run's topics. Raises `RuntimeError` when: there are no protocols; Jev was down during screening; any hit stayed unscreened; Jev was down during a source check; a source check failed on any event; a hand-off extraction batch failed.
- `run_directed_retrieval` (`wes`:3144). Builds the `RetrievalContext`, reads this run's earlier ledger rows, rebuilds the budget spent and the pending hand-off, then calls `retrieve_for_protocols`. Scope is topics, never one scenario. Opens a Bright Data run budget of 60 calls (`WILEY_EVIDENCE_BRIGHTDATA_CALLS`) for this call.
- `retrieve_for_protocols` (`wes`:2366). At most 2 rounds.
  - Round 1: for every scenario, every intent (support, challenge, discovery), every (condition, query) pair, every one of the 5 providers, one `_run_query`, unless this run already sent that exact key.
  - Round 2: one retry per row that ended `failed`, `timeout` or `rate_limited`; plus, for each condition that was searched and admitted nothing, one shortened query on `stored_ann` and `newsfirehose`.
  - If Jev counts as down, remaining queries are not sent.
  - Then `_hand_off`, `_mark_extracted`, `source_check_new_events`, `_attach_events_to_ledger`, in that order, once, at the end.
  - A scenario whose window is missing is skipped with a log line.
- `_run_query` (`wes`:2155). One provider call, screened and recorded.
  - Budget check first. A retry or a round-2 shortened query skips the check (`wes`:2169-2173).
  - Calls the provider. A provider exception becomes a `failed`, `timeout` or `rate_limited` row.
  - Rejects hits with no URL, no publication date, or a date outside the window. Screens every other hit with Jev (`_screen_all` `wes`:2146, 6 at a time).
  - For each screened hit, `admit_reason` decides. An admitted hit is written to `wiley_article_admissions` at once (`wes`:2291) and added to the in-memory hand-off list for its topic.
  - Writes the ledger row last (`wes`:2333).
  - Jev calls: one per in-window hit that is not cached. At most 12 for each stored search; every in-window hit for the outside ones (up to 20 NewsFirehose per window slice, 10 TheNewsAPI, 5 Bright Data).
  - Raises: database errors from `known_articles`, `article_text`, `admit` or `insert_ledger` are not caught here.
- `admit_reason` (`wes`:141). See "Admission rules" below.
- `screen_hit` (`wes`:807), `screen_questions` (`wes`:786), `valid_screen_answer` (`wes`:768): the Jev question. Jev sees the scenario's claim, the condition's text and observable, and the hit's title, 1,500 characters of summary and 2,500 of text. It does not see the topic. Labels: supports, challenges, neutral, irrelevant.
- `JevCache` (`wes`:708): caches answers in table `jev_cache` by a hash of use case, model, state and questions. Never raises.
- Providers:
  - `provider_stored_ann` (`wes`:1775): embeds the query (local), nearest 40 articles across all topics in the window plus a per-topic minimum, rejects included. Reranks, keeps the top 12. Free.
  - `provider_stored_ilike` (`wes`:1797): up to 3 distinctive words, `ILIKE` over title and summary in the window, up to 300 matches, reranks, keeps the top 12. Free. `not_run` when the query has no distinctive word.
  - `provider_newsfirehose` (`wes`:1852): one HTTP call per window slice of 87 days per chunk of 8 OR terms, 20 results each. Paid quota. `not_run` when no key.
  - `provider_thenewsapi` (`wes`:1904): one HTTP call, 10 results. This site's collector has no `collect`, so the `search_articles` branch runs (`wes`:1911-1926).
  - `provider_brightdata` (`wes`:1953): one web search (5 results), then up to 2 page fetches for dated, in-window results. Each is one call against the run budget of 60 and the host's shared daily budget (150 by default, per the grep of `brightdata_web.py`).
- Budget: `DEFAULT_BUDGET` (`wes`:85) is queries per scenario, per topic, per intent, per provider: stored searches unlimited, `newsfirehose` 8, `thenewsapi` 4, `brightdata` 1. For `newsfirehose` the cap is raised to the number of conditions of that intent (`budget_cap` `wes`:2113). A refused query is recorded as `budget_exhausted`.
- `_hand_off` (`wes`:2570). Per topic, sends the admitted hits to the extractor in batches of 18, unless the full extraction stage recorded the article as read. Paid: one extractor call per batch at least. Fetches page text within one capture budget (60 direct fetches in 10 minutes, `wiley_event_extraction.py`:2669). Exceptions per batch are caught and recorded as a failed batch.
- `_mark_extracted` (`wes`:2676): writes `details.extracted_uris` and `details.extraction_outcomes` on the ledger rows. Runs once, after the whole hand-off.
- `_rebuild_handoff` (`wes`:3214), `_rebuilt_hit` (`wes`:3189): on a resume under the same run id, hits admitted but not marked extracted go to the hand-off again.
- `attach_events` (`wes`:2707): writes `events_n` and `details.event_ids` on ledger rows by matching admitted URLs to event sources.
- Source check: `source_check_new_events` (`wes`:3121), `source_check_period` (`wes`:3131), `_source_check_events` (`wes`:2949), `check_event_source` (`wes`:2805), `_apply_source_check` (`wes`:3111).
  - Reads each event's source text: its capture, else the stored page, else the admission's snapshot. Never the summary.
  - Jev: up to 4 calls per event that needs a check (8 chunks of 2,500 characters each). An event whose claim, sources and passage answer are unchanged is skipped.
  - Writes `retrieval.source_check` and `requires_review` on `extracted_events` (`mark_event_source_check` `wes`:1216). `contradicts`, `says_nothing` or a failed check holds the event.
  - Stops and reports `jev_outage` after 20 failures in a row, or 20 failures that are at least half the calls.
- Pure helpers used above: `outage_rule` (`wes`:126), `allocate_quota` (`wes`:255), `ilike_terms` (`wes`:284), `matches_terms` (`wes`:321), `broaden_query` (`wes`:327), `state_for_error` (`wes`:334), `state_for_collection_result` (`wes`:350), `state_for_brightdata_error` (`wes`:362), `guess_publication_date` (`wes`:392), `serp_date` (`wes`:416), `window_slices` (`wes`:1688), `protocol_conditions` (`wes`:2071), `_query_plan` (`wes`:2086), `_date_disposition` (`wes`:2134), `_done_keys` (`wes`:2342), `_heads` (`wes`:2360), `is_retrospective` (`wes`:2056), `article_retrieval` (`wes`:2508), `extraction_read_scope` (`wes`:2525), `passage_relation` (`wes`:2857), `passage_supported_uris` (`wes`:2887), `sources_hash` (`wes`:2765), `event_claim` (`wes`:2772).
- `DbStore` (`wes`:836): every SQL read and write of the module. `admit` (`wes`:1116) inserts one row per (cadence, period, topic, URI); on conflict it keeps the first admission's provenance and only swaps in a longer text snapshot.

**Admission rules (`admit_reason`, `wes`:141-157), in this order:**

| `admitted_on` | Rule | Threshold |
|---|---|---|
| `label` | Jev's top label is `supports` or `challenges` | None. The top label of four wins, whatever its probability. |
| `challenge_floor` | Jev's probability for `challenges` is at least `CHALLENGE_FLOOR` | 0.3 (`wes`:138). Applies whatever the top label is, `irrelevant` included, and whatever the query's intent. |
| `discovery_on_subject` | The query was a discovery query and the top label is `neutral` | None. |

A hit Jev could not answer for is never admitted; its row is marked `failed`. The stored reason string is `directed_search:<label>` plus `:<admitted_on>` when the rule is not `label` (`wes`:2293). The condition-keyword sweep imports the same function (`wiley_condition_collection.py`:1140).

### A6. Stage 5: judges

- `_stage_judges` (`wes`:3956). Calls, each in its own try: `reconcile_events_for_bundle`, `decide_duplicates_for_bundle` (no topics argument, so the whole period), `judge_event_links_for_bundle`, `judge_event_window_for_bundle`, and `judge_event_precedence_for_bundle` only when `WILEY_PRECEDENCE_APPLY=1`. Then syncs events into the payload.
  - Paid model calls inside each judge. I did not read them. Rate in `wrb`:33: about $25 per 3,000 events.
  - Raises `RuntimeError` when any judge is missing, raised, returned an error or skipped its work, or when the sync failed.

### A7. Stage 6: coverage

- `_stage_coverage` (`wes`:4094): `source_check_period` again, then `_coverage_after_check` (`wes`:4109), which writes coverage first and then raises `RuntimeError` on a Jev outage or on events held by a failed check.
- `coverage_by_scenario` (`wes`:3682). For each scenario: picks its ledger rows (`coverage_rows`), computes `scenario_coverage`, then adds period-wide findings. Writes payload `coverage` when `write` is true. It updates ledger rows (`events_n`, `event_ids`, `link_outcomes`) even when `write` is false (`wes`:3695-3699).
- `coverage_rows` (`wes`:3447). Base = the newest evidence-job run (run ids from payload `evidence_run` and `evidence_runs`) that searched the protocol's own conditions. Every later row from a run that is not a job run is added on top. With no job run among the rows, the base is the newest run that searched the protocol's conditions.
- `scenario_coverage` (`wes`:3263). Pure. Counts only rows of the protocol's current version.

**How coverage status is decided.** There is no status called `complete`. The three values are:

- `not_run`: no rows, or every row is `not_run` (`wes`:3338).
- `incomplete`: at least one reason. Reasons from `scenario_coverage`:
  1. a condition (discovery included) has no row in `succeeded` or `zero_results`;
  2. a condition's latest row for some query ended `failed`, `timeout` or `rate_limited`;
  3. hits were left unscreened;
  4. a component has no challenge condition;
  5. the protocol has no discovery searches and none was run;
  6. the checker verdict is anything but `pass` (`wes`:3313-3318), with each open issue listed;
  7. the protocol's prompt stamp is stale;
  8. the check result carries structural issues;
  9. no outside provider has one `succeeded` or `zero_results` row on any challenge condition (`wes`:3334-3337).
- `executed_with_limits`: no reason. This is the best status the code can give.

`coverage_by_scenario` then downgrades `executed_with_limits` to `incomplete` when:

- any live event of the topic has no current source check (`wes`:3769-3773). This is per topic: one unchecked event marks every scenario of the topic;
- an event with a link to the scenario that no judge rejected is held by a machine: the source check, the passage check or the extractor (`wes`:3643-3644);
- the held-event read or the embed result could not be read (`wes`:3781-3794).

### A8. Per-scenario research called by the assessment controller

- `wac.assess_scenario` (`wac`:2788). Takes the topic-scoped period lock, then runs the controller. Returns "not run" when the lock is held.
- `Controller._protocol` (`wac`:2026). If the scenario has no protocol, or its protocol is stale or has verdict `failed`, it calls `build_protocols(cadence, period, [topic])`, which works on every scenario of the topic. A `revise` protocol is used as it is, and each open issue becomes a note.
- `Controller._run` (`wac`:2519). Adds discovery conditions (`with_discovery` `wac`:245), runs the main research, builds the evidence pack, runs the assessment and its check, and may run supplemental research (challenge conditions from the verifier's queries).
- `Controller._research` (`wac`:2103). New run id for every research call. Bounded by the run's remaining time with `asyncio.wait_for` (`wac`:1313-1320). A timeout cancels the research coroutine.
- `default_deps.research` (`wac`:3131-3184). Builds a `RetrievalContext` with the lane budget and calls `wes.retrieve_for_protocols(ctx, {topic: {name: protocol}})` with no prior rows. So: both rounds, hand-off extraction, `_mark_extracted`, source check of the run's new events, then the link judge on the new events of the topic.
  - Default lane budget (`wac`:96-115): `newsfirehose` 8, `thenewsapi` 4, `brightdata` 1 per intent; supplemental 4 / 2 / 0; 30 page fetches; 3,600 seconds.
  - Outside calls for the main research: at most max(8, conditions) NewsFirehose queries per intent, 4 TheNewsAPI per intent, 1 Bright Data search plus 2 fetches per intent, plus round-2 retries and shortened queries.
  - Writes: ledger rows; admissions under the topic; events under the topic; source-check marks; link-judge results on the topic's events.
- Coverage in the pack (`wac`:2262-2271): `scenario_coverage` over the main research run's rows only. The job's rows are not read here.
- `decide_terminal` (`wac`:1188). `ready` only when there is no reason at all. Reasons that give `qualified` include: pack coverage is not `executed_with_limits` (`wac`:1230); the pack's limits hold any "protocol checker: " line (`wac`:1240-1243); an open finding; a stop; a failed step; an undecided link; a counter event that cannot be a premise; no passage-grounded evidence.

### A9. The period lock

- `PeriodLock` (`mon`:327). A Postgres session advisory lock keyed by `hashtext('wiley_evidence_run')` and `hashtext('<cadence>|<period>')`, held on its own direct connection (not through pgbouncer). Postgres frees it when the session ends.
- With a topic, it takes a shared lock on the period and an exclusive lock on `<cadence>|<period>|<topic>` (`mon`:355-364). Topic runners exclude each other per topic and share the period; a period-wide runner excludes all of them.
- `period_lock` (`mon`:416) is the re-entrant wrapper: a nested call inside a run that already holds the lock yields true without a second session.
- Who holds it:
  - `scripts/wiley_evidence_run.py` for the whole run: topic-scoped with exactly one `--topics`, else period-wide (`run`:114).
  - The monitor, period-wide, through `PeriodLock` directly (`mon`:792).
  - `assess_scenario`, topic-scoped (`wac`:2801).
  - The bundle supervisor, period-wide, at `wiley_bundle_supervisor.py`:2839 and :4297 (not read beyond the grep).
  - `scripts/wiley_recover_and_assess.py`:483 (not read).

### A10. When the monitor starts or resumes a job

- `run_wiley_evidence_monitor` (`mon`:1047). Started by `app_factory.py`:194, 300 seconds after startup. Exits at once when `is_enabled()` is false. `is_enabled` (`mon`:126) is true unless `WILEY_EVIDENCE_MONITOR_ENABLED` is `0`, `false`, `no` or `off`. An unset variable means on. Then one pass every 21,600 seconds.
- `run_once` (`mon`:966): scans for active periods and calls `run_period` for each.
- Active period (`_scan` `mon`:298, `active_periods` `mon`:204): the newest bundle with topics of each cadence in `WILEY_EVIDENCE_MONITOR_CADENCES` (default quarterly), minus archived topics, and only if the period already has a protocol row.
- `run_period` (`mon`:776) skips when: the user-stop file exists (`runs/USER_STOP_20261021`, hard-coded to quarterly Q4 2026); the period lock is held or cannot be checked; a task named `wiley_bundle:<cadence>` or `regen_brief_stage:<cadence>:<period>:…` is pending or running; the release is approved and not yet sent.
- `decide` (`mon`:476) then returns:
  - `new` when there is no run; or the last run finished and its `created_at` is at least 7 days old; or an unfinished run is at least 7 days old.
  - `skip` when the run finished less than 7 days ago; or the first unfinished stage failed 3 times.
  - `resume` otherwise, including a stage left `running`.
- On `new` (`mon`:866-871): saves the old run's summary to `evidence_runs`, then `advance_windows` writes a new version of every protocol with `as_of` = today. Then, when condition keywords are on, sweep and sync. Then `run_evidence_job(topics, as_of=today, new_run=True)`.
- On `resume`: keeps the run's own `as_of` (`resume_as_of` `mon`:527) and topics.
- The job is called with no spend cap and no `--budget` (`mon`:894-895, `_job_kwargs` `mon`:637).

### A11. Source capture (`wiley_source_capture.py`)

- `classify` (`wsc`:95): pure. Quality of one text: `missing`, `scrape_error`, `short`, `short_usable` (500 to 1,499 characters and title words match), `title_mismatch`, `possibly_truncated`, `usable`.
- `find_passage` (`wsc`:226), `_occurrences` (`wsc`:263), `markdown_view` (`wsc`:167), `is_title_passage` (`wsc`:308), `is_link_passage` (`wsc`:365), `passage_holds` (`wsc`:424): pure. A quote counts only when it is in the capture exactly, or differs only in whitespace or markdown marks. Quotes under 20 characters never match.
- `grounding_of` (`wsc`:394), `is_citable` (`wsc`:405), `passage_grounds` (`wsc`:390): pure. An event with no mark is `summary_only`.
- `capture_sections` (`wsc`:442), `capture_view_sections` (`wsc`:486): pure. What part of a long text the extractor is sent.
- `CaptureBudget` (`wsc`:509): fetch attempts allowed, routes, timeouts. Default routes are all three: `direct_fetch`, `firecrawl`, `brightdata_fetch` (`wsc`:524). `CaptureBudget.of` raises `TypeError` for a bool or an unknown type.
- `capture_for` (`wsc`:883). Per URI: stored page text; else an earlier full fetched capture; else provider text; else fetches in route order while the budget and deadline last.
  - Reads `articles`, `raw_articles`, `wiley_source_captures`. Writes one `wiley_source_captures` row per attempt, failed ones included (append-only).
  - Paid: Firecrawl and Bright Data page fetches when those routes are in the budget's `methods` and configured. The direct fetch is free.
  - A route that failed for a lasting reason in the last 7 days is not tried again. A timeout, 429 or 5xx is.
  - Raises: database errors from the first two reads. Fetch and store errors are recorded, not raised.
- `_fetch_routes` (`wsc`:1011), `_provider_text_capture` (`wsc`:975), `_stored_row` (`wsc`:790), `_failed_routes` (`wsc`:842), `is_retryable` (`wsc`:829): parts of `capture_for`.
- `_direct_fetch` (`wsc`:703), `_firecrawl_fetch` (`wsc`:730), `_brightdata_fetch` (`wsc`:759): the three routes. `_article_text` (`wsc`:677) raises `ExtractorMissing` when `trafilatura` is not installed; the routes turn that into a refunded skip.
- `DbCaptureStore` (`wsc`:612), `MemoryCaptureStore` (`wsc`:588): the stores.
- `capture_summary` (`wsc`:1080), `captures_disabled_by_env` (`wsc`:1116), `captures_table_exists` (`wsc`:1122): counts and switches.

---

## B. Defects and risks, most severe first

### B1. A failed outside search is recorded as "searched, found nothing". VERIFIED

- Where: `wes`:1877-1882 and :1900 (NewsFirehose), `wes`:1911-1926 (TheNewsAPI); `app/collectors/newsfirehose_collector.py`:264-279 and :369-374; `app/collectors/thenewsapi_collector.py`:83-85, :170, :188, :195-207.
- Defect: both collectors' `search_articles` catch every error and return an empty list, so the evidence search writes `zero_results`.
- Trigger: any HTTP status other than 200, a network error, a timeout inside the collector, a bad JSON body, or TheNewsAPI's own daily rate limit.
- What happens: `zero_results` is a final state and a "searched" state (`wes`:69, :73). The query is never retried. Coverage counts the condition as searched. The rule "no outside provider searched any challenge condition" (`wes`:3334-3337) is satisfied by a single such row for the whole scenario.
- The comment at `wes`:1861-1863 says a partial chunk failure is recorded as a failure. It cannot be: the collector never raises.
- Stored evidence: the Q4 job has 1,569 NewsFirehose rows, all `zero_results`, and not one hit.

### B2. The monitor, once on, re-versions all 29 protocols and runs a full job with no spend cap. VERIFIED (logic); it is off today

- Where: `mon`:126-130, :476-503, :866-871, :894-895; `app_factory.py`:194.
- Defect: the monitor is on unless the variable says off, and its job call has no dollar cap.
- Trigger: `WILEY_EVIDENCE_MONITOR_ENABLED=0` removed or changed in both the unit file and `.env`, then a restart. The Q4 run finished and its ledger rows start on 21 Oct, so `decide` would very likely return `new` on the first pass, 300 seconds after startup (I did not read `created_at` itself).
- What happens: every protocol gets version 3 with `as_of` = today; all six stages run. The window no longer matches the extraction record, so the extraction gate fails (`gates`:672-687). Every search is sent again because the ledger key includes the protocol version (`wes`:2346). `BudgetWatch` exists only in the two scripts.
- Guards that would hold it back: the period lock, a running task-manager build, an approved-unsent release, and the stop file (absent today).

### B3. Admission rules let off-subject articles in. VERIFIED

- Where: `wes`:138, :151-157.
- Defect 1, `challenge_floor`: a hit is admitted when Jev gives `challenges` 0.3 or more, even when Jev's own top label is `irrelevant`. With four labels, 0.3 is close to an even split (0.25). The rule applies to support and discovery queries too.
- Defect 2, `label`: a top label of `supports` or `challenges` admits with no minimum probability.
- Defect 3: Jev is asked about the scenario's claim, not about the topic (`wes`:810-815), and the admission is filed under the topic.
- Stored evidence: 376 of 3,926 Q4 admissions are `challenge_floor` (348 with top label `irrelevant`, 28 `neutral`). 346 live events cite one of those articles. 175 `label` admissions had a top probability under 0.4.
- Caution for any cleanup: `admit` keeps the first admission's provenance on conflict (`wes`:1118-1133). An article first admitted by `challenge_floor` and later by `label` still reads `challenge_floor`, and the reverse.

### B4. A `revise` protocol can never give `ready`, gets one repair attempt, and is never repaired later. VERIFIED

- Where: `wes`:1566-1609 (two attempts), :1513-1539 (kept on re-run), :4023 (stage passes), :3313-3318 (coverage reason); `wac`:1240-1243 and :1230.
- Defect: the job runs every paid stage on protocols whose result is already capped at `qualified`.
- Trigger: the checker reports one issue on attempt 2. For Q4 that is 23 of 29 scenarios.
- What happens: two independent rules block `ready`: pack coverage is `incomplete`, and the "protocol checker: " lines in the limits. No later run rewrites the protocol. `force` rewrites every scenario of the topics in the call, the 6 that passed included. There is no per-scenario rewrite or recheck.

### B5. Job-level coverage cannot realistically leave `incomplete`. VERIFIED

- Where: `wes`:3763-3773, :3643-3644.
- Defect: a normal outcome of a check counts as missing coverage.
- Trigger: one live event anywhere in the topic without a current source check marks every scenario of that topic. One machine-held event linked to the scenario marks that scenario.
- What happens: with 17,763 live events, all 29 stored coverages carry the "no current check" reason and most carry held events. This holds for the 6 scenarios whose protocol passed.
- Note: the controller's `ready` decision does not read this payload coverage. I did not check which coverage the build gates read.

### B6. A spent Bright Data daily budget turns every later scenario `incomplete`. VERIFIED

- Where: `wes`:373-374 (`rate_limited`), :71 (retryable, not final), :3290-3293 (open row is a reason).
- Trigger: the host's shared daily Bright Data budget runs out. One scenario's main research can use up to 9 Bright Data calls (3 searches, 2 fetches each); 29 scenarios need more than the default 150 a day.
- What happens: each Bright Data query is recorded `rate_limited`, retried once in round 2, and recorded `rate_limited` again. The pack coverage is `incomplete`, so the assessment is `qualified`, whatever the protocol says.
- Stored evidence: 1,620 `rate_limited` Bright Data rows in the controller runs of 10 Nov from 12:44 on.
- Way round with the code as it is: budget `brightdata: 0` gives `budget_exhausted`, which is final and only a limit line.

### B7. A research call that is cut off leaves admissions and events that later checks read as "never read". VERIFIED (code path)

- Where: `wes`:2291 (admission written per hit), :2333 (ledger row written at the end of the query), :2434-2435 (extracted marks written once, after the whole hand-off); `wac`:2104 (new run id each call), :2116-2122 (timeout cancels the call), :3170 (no prior rows passed); `wrb`:112-113 (SIGTERM at the cap).
- Trigger: the controller's research passes the run's time limit, or `BudgetWatch` kills the process, or the process is killed by hand, while a search or the hand-off is in progress.
- What happens: admissions written so far stay. If the cut comes during the hand-off, events from finished batches stay too, but no ledger row gets `extracted_uris`. The controller never resumes a research run, so nothing sends those hits again. `gates`:619-637 then reports them as admitted after extraction and never read.
- The evidence job repairs itself on a resume under the same run id (`_rebuild_handoff`). The controller does not.

### B8. `--new-run` from the script erases the Q4 run record. VERIFIED

- Where: `wes`:4219-4222 and :4237-4238; `run`:138. `record_run` is called only by the monitor (`mon`:868, :951).
- Trigger: `scripts/wiley_evidence_run.py --period "Q4 2026" --new-run …`, for any stage or topic.
- What happens: payload `evidence_run` is replaced by a new run with empty stages. `evidence_runs` is empty for Q4, so run 96354aee… is no longer a known job run. `coverage_rows` then takes the newest run that searched the protocol's conditions as its base (`wes`:3471-3472), which is a controller run. The gates that read `evidence_run.stages` (`gates`:570-602) see no finished retrieval or coverage stage.

### B9. A forced re-run of the retrieval stage re-sends every failed TheNewsAPI query, and `--budget` cannot stop it. VERIFIED (logic)

- Where: `wes`:2170 (a retry skips the budget check), :2403-2407 (round 2 retries every head row in a retryable state), :2417-2419.
- Trigger: `--stages retrieval --force` under run 96354aee…. Round-1 keys are already recorded, so round 1 sends nothing. Round 2 retries each current-version row still in `failed`, `timeout` or `rate_limited`.
- What happens: up to 8,595 TheNewsAPI calls (the count at version 2 is the open question above). When TheNewsAPI's daily limit is hit, the collector returns an empty list and the row becomes `zero_results` (B1). The same command also resets the judges and coverage stages to `pending` (`wes`:4256-4263).

### B10. Protocol versions change on re-run and invalidate what was done on the old version. VERIFIED (code); not triggered today as far as I can tell

- Where: `wes`:1625-1650 (`advance_window`), :1462 (recheck), :1513-1516 with `wac`:2037-2045 (stale-prompt rewrite of a whole topic), :2346 (`_done_keys`), :3275 (coverage reads the current version only), :3180 (spent budget ignores older versions); `gates`:679-687.
- Triggers:
  1. The monitor's weekly `new` run, or `--as-of` with a later date: new version for every protocol.
  2. A stored verdict of `failed`: the next `build_protocols` call writes a new version with the same content.
  3. An edit to either agent file, or to its model: every protocol of the topic reads as stale, and the next `assess_scenario` on any scenario of the topic rewrites all of them.
- What happens: all searches are sent again, the query budget starts from zero, coverage ignores the old rows, and the extraction record's `protocol_versions` no longer match, so the gate asks for extraction again.
- The stamp is computed from the prompt as the running process loaded it (`wes`:1356-1359). A script started after a file edit and a web process started before it disagree about staleness.

### B11. Research for one scenario writes to the whole topic, and re-pays extraction for the same articles. VERIFIED

- Where: `wes`:2291 and :2304 (admission and hand-off keyed by topic), :2603-2604 (a hit is held back only if the full extraction stage read it); `wac`:3170-3178 (link judge on the topic's new events).
- What happens: sibling scenarios' evidence packs change. Each controller research has a new run id and no memory of earlier runs' `extracted_uris`, so an article admitted for two scenarios of one topic is sent to the extractor twice.

### B12. Outside-provider calls have no dollar budget, and the query caps leak. VERIFIED

- Where: `wes`:85-88, :2113-2124 (NewsFirehose cap raised to the number of conditions), :2169-2173 (retries and shortened queries pass the cap), :3162 and `wac`:3135 (a fresh Bright Data budget of 60 per call, so each resume gets 60 more); `wsc`:524 with `wac`:2111 and :3147 (the controller's capture budget uses all three routes, Firecrawl and Bright Data included, up to 30 attempts per assessment, with no Bright Data run budget around it).
- What happens: NewsFirehose, TheNewsAPI, Firecrawl and Bright Data spend is not in `llm_usage_log`, so `BudgetWatch` cannot see it.

### B13. The spend cap has gaps. VERIFIED

- Where: `wrb`:98-102 (a failed ledger read returns "not over cap" with a warning), :117-120 (checked every 60 seconds; 30 in the assess script); `llm_usage_logger.py`:337 (sums the whole site's spend since the start, not the run's).
- What happens: a ledger read error disables the cap silently. Spend can pass the cap by up to one interval. Other jobs on the site count against the cap. The kill is a SIGTERM, which is the trigger for B7.

### B14. One payload record for a period, but a lock per topic. VERIFIED (logic)

- Where: `run`:114 (topic-scoped lock for one topic), `wes`:4219-4238 (the whole `evidence_run` section is read once and saved whole).
- Trigger: two one-topic script runs on different topics at the same time. Each needs `--new-run` because the topic lists differ.
- What happens: each overwrites the other's `evidence_run`. The last writer's state wins.

### B15. `coverage_by_scenario(write=False)` still writes. VERIFIED

- Where: `wes`:3695-3699 call `attach_events` (`wes`:2738) and `_refresh_link_outcomes` (`wes`:3503, :3513), which update ledger rows whatever `write` is.
- What happens: a "dry" coverage read changes `events_n`, `details.event_ids` and `link_outcomes`.

### B16. The period lock can be lost without anyone noticing. SUSPECT

- Where: `mon`:345-376.
- The lock lives on one idle connection for the whole run. If the server or the network closes it, the lock is gone and the run goes on. Nothing re-checks it. Whether it happens depends on server timeouts I did not read.
- Also (`mon`:446-469, stated in the module's own header): a bundle build started without a task-manager task is not seen by the monitor.
- Also (`mon`:792): the monitor takes `PeriodLock` directly, so a nested `period_lock` inside its job would refuse itself. I found no nested call on the job's path today.

### B17. The user-stop switch is hard-coded and only the monitor reads it. VERIFIED

- Where: `app/services/wiley_processing_stop.py`:5-11; `mon`:785.
- The switch is the file `runs/USER_STOP_20261021` relative to the working directory, for quarterly Q4 2026 only. `scripts/wiley_evidence_run.py` and the assessment controller do not check it. The file does not exist today.

### B18. Smaller items. VERIFIED

- `wes`:1991-1992: Bright Data page fetches are paid before the hit is screened.
- `wes`:2384-2388: a scenario with a missing window is skipped with a warning; coverage then reads `not_run`.
- `wes`:3866-3871: `embed_rejects` embeds rejects of every topic on the site, up to 6 hours per window. Free, but a heavy load on the shared encoder.

---

## C. Small-batch tests

### C1. Free, no model, no write

- `python scripts/wiley_evidence_run.py --period "Q4 2026" --status`
- `python scripts/wiley_evidence_run.py --period "Q4 2026" --estimate` (reads only; see the note on its judges figure in A0)
- `python scripts/wiley_assess_scenario.py --replay <RUN_ID>` (no network, no write, per `wac`:2813)
- Pure functions, safe to call on stored rows: `admit_reason`, `normalise_protocol`, `protocol_problems`, `faithfulness_problems`, `checker_issues`, `scenario_coverage`, `coverage_rows`, `_query_plan`, `budget_cap`, `broaden_query`, `ilike_terms` (`wes`); `decide`, `active_periods` (`mon`); `classify`, `find_passage`, `capture_sections` (`wsc`); `decide_terminal` (`wac`).
- `latest_protocols` reads only, and gives `stale_prompt` per scenario. Run it before any paid step: if it is true for a topic, the next assessment rewrites that topic's protocols (B10).
- Not free of writes: `coverage_by_scenario(write=False)` (B15).
- The 98 stored checker issues can be read from `wiley_evidence_protocols.check_result` at no cost.

### C2. One protocol check

There is no script or argument for one scenario. What exists:

- `--stages protocols --force` on the current run rewrites all 29: 58 to 116 model calls, new versions for all, and every later stage reset to `pending`. Not a small batch.
- `--new-run --topics "<topic>" --stages protocols --force` rewrites one topic but erases the Q4 run record (B8). Do not use it.
- A true one-scenario check, with existing functions and no write: in a short one-off script, take one scenario's `sc` from `forecast_inputs`, its stored protocol from `latest_protocols`, and call `_check_protocol(_default_call_agent, sc, protocol, proposed, structural, 1)`. That is one Opus call and nothing is stored. With the same inputs at temperature 0 it should repeat the stored verdict.
- To learn whether a rewrite can pass at all: same script, one writer call with `checker_issues` and `previous_protocol` in the payload (as `wes`:1568-1574 does), then `normalise_protocol`, `protocol_problems`, `faithfulness_problems`, and one checker call. Two model calls, no write. Do this on one `revise` scenario before deciding to rewrite 23.
- Cost: I found no measured per-call figure. The only rate in the code is about $1 per scenario for protocols and screening together (`wrb`:32).

### C3. Research for exactly one scenario

The only one-scenario path is the assessment controller. It runs the research and the assessment together:

```
cd /home/orochford/tenants/wileytest.aunoo.ai
python scripts/wiley_assess_scenario.py --cadence quarterly --period "Q4 2026" \
  --topic "<topic>" --scenario "<scenario name as the protocol stores it>" \
  --budget-file b.json --confirm-budget 8
```

Suggested `b.json` (I did not read `merge_budget`, so check that nested keys merge rather than replace):

```
{"queries_per_lane": {"stored_ann": null, "stored_ilike": null, "newsfirehose": 4, "thenewsapi": 2, "brightdata": 0},
 "supplemental_queries_per_lane": {"stored_ann": null, "stored_ilike": null, "newsfirehose": 2, "thenewsapi": 1, "brightdata": 0},
 "fetches": 10}
```

- Cost: the script states a measured $2.56 to $6.38 per scenario. Outside calls with this file: at most max(4, conditions) NewsFirehose and 2 TheNewsAPI queries per intent, plus round 2.
- Pick one of the 6 scenarios whose protocol passed. On a `revise` scenario the result can only be `qualified` (B4).
- Keep `brightdata` at 0 (B6).
- Side effects to accept before running: admissions and events are written for the whole topic and the link judge runs on the new events, so sibling scenarios' packs change (B11). A timeout or a cap kill leaves the B7 state.
- A cheaper variant with no search: budget key `"settle": true` (`wac`:2017-2023) reuses the research of the scenario's last assessed run and writes no event. It costs only the assessment and its check.

### C4. The other paid stages

- Extraction: the job has no "first N articles" switch (`wes`:3934-3946 passes topics only). I did not read the extractor, so I cannot name a small-batch call for it.
- Retrieval at job level: `run_directed_retrieval` takes topics, not scenarios. Do not use `--stages retrieval --force` on the Q4 run as a test (B9).
- Judges: `judge_event_links_for_topic(db, topic, cadence=…, period_label=…, row_ids=[…])` takes a list of event ids (`wac`:3176-3178). That is a small batch for the link judge. I did not read the other judges.
- Coverage: `source_check_period(cadence, period, [topic])` checks one topic; cached answers cost nothing.

### C5. What `complete` coverage and a `ready` assessment need

- No status is called `complete`. The best is `executed_with_limits`.
- For a `ready` assessment, the controller's own main research must give `executed_with_limits`: checker verdict `pass`; no stale stamp; no structural issue; every condition, discovery included, searched by at least one provider; no query whose latest row is `failed`, `timeout` or `rate_limited`; no unscreened hit; at least one outside provider with a `succeeded` or `zero_results` row on a challenge condition. On top of that: no open finding, no stop, no failed step, no undecided link, no weak counter event, at least one passage-grounded event, and no "protocol checker: " line.
- For the payload coverage written by the job, add: every live event of the topic has a current source check, and no machine-held event links to the scenario (B5).

**Is that reachable for the 29 Q4 scenarios without re-running the evidence job?**

- For the 23 `revise` scenarios: no. The verdict blocks `ready` by two rules, and only a rewrite changes the verdict. A rewrite writes a new protocol version, after which coverage ignores the old searches and the extraction record's versions no longer match. A rewrite through the code as it is covers whole topics.
- For the 6 `pass` scenarios: `ready` is possible in principle through the controller alone, if its own research has no failed or rate-limited query (Bright Data at 0, TheNewsAPI answering) and the assessment has no open finding. The job does not need to run again for that.
- The payload coverage stays `incomplete` for all 29 in either case, because of the per-topic unchecked-event rule, the held events, and the job's failed TheNewsAPI rows.
