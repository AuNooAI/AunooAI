# Review 1: build entry and first stages (read-only)

Tree: `/home/orochford/tenants/wileytest.aunoo.ai`. Short names used below:

- DS = `app/services/wiley_delivery_service.py`
- SUP = `app/services/wiley_bundle_supervisor.py`
- EXT = `app/services/wiley_event_extraction.py`
- GATES = `app/services/wiley_evidence_gates.py`
- CTL = `app/services/wiley_assessment_controller.py`
- FAC = `app/database_query_facade.py`
- BUD = `app/services/wiley_run_budget.py`
- CAP = `work/q4_brief/build_capped.py`

What I read in full: every function named in the scope, plus `_supervisor_payload`. What I read only far enough
to know the return, the writes and the cost: `decide_duplicates_for_bundle`, `judge_event_links_for_bundle`,
`judge_event_links_for_topic`, `_judge_links`, the head of `run_event_extraction`, `_sync_events_into_payload`,
`adopt_new_forecasts_for_build`, `adoption_plan`, `assess_scenario`, `pack_hash_now`, `select_events`,
`_load_inputs`, `_load_recount`, `run_input_gates`, `period_lock`, `spend_since`, the facade readers.
What I did not read: the inside of `Controller.run`, the gate bodies (`_extraction_gate`, `_recount_messages`,
`_undecided_link_gate`), `freeze_publication`, every pipeline stage after SUP:2950, `ExtremeOutlierService`
below its first 70 lines. I ran no code and no database query. Sizes are from the task brief and from
`work/q4_brief/e2e_dry.log` (snapshot 114.7 MB).

---

## A. Walkthrough, in execution order

### A1. `CAP` main, CAP:31-57
- Does: starts a `BudgetWatch` thread, then awaits `generate_bundle("quarterly", updates_only=True, when=2026-11-15)`.
  Prints the saved brief's state at the end.
- Reads: `.env`, `llm_usage_log` (through the watch), `forecast_bundle_synthesis`, `forecast_bundle_review`.
- Writes: nothing itself.
- Model: none itself.
- Stops: any exception from `generate_bundle` ends the script with a traceback, and the final "BRIEF STATE" print
  is skipped. The watch sends SIGTERM to the process when spend passes the cap.

### A2. `BudgetWatch`, BUD:82-128, and `spend_since`, `app/services/llm_usage_logger.py:325`
- Does: every 60 s sums `cost_usd` in `llm_usage_log` since the start time, leaving out models named like `%nova%`.
  Over the cap, it calls `on_cap` and sends SIGTERM to its own process.
- Reads: `llm_usage_log` over a new psycopg2 connection each time.
- Writes: `flush_now()` writes queued ledger rows first.
- Stops: SIGTERM. A failed ledger read is logged and treated as "under the cap" (BUD:98-102).

### A3. `generate_bundle`, DS:1107-1226
- Does: if a rendered deck is cached for the period, runs every gate and returns the cached deck when it is still
  valid (DS:1159-1203). Otherwise runs `_run_synthesis_pipeline`, re-reads the saved brief, checks it against
  the gated evidence, takes the publication snapshot from the saved row and renders the PPTX.
- Reads: render cache directory (`/tmp/wiley_bundle_render_cache_<DB_NAME>`), `forecast_bundle_synthesis`,
  `forecast_bundle_review`, `extracted_events`.
- Writes: one PPTX file in the cache directory (DS:1224). All other writes are in the functions it calls.
- Model: none itself.
- Stops: `BundleRequiresReviewError` from `_saved_render_inputs` when the evidence hash differs from the one the
  gates passed (DS:949), when the claim checks find a problem (DS:957), or when the brief changed during those
  checks (DS:968); from `_build_snapshot_or_raise` when the snapshot is missing or not current (DS:859); from
  `_render_download` on a render error. All of these come after every paid stage.

### A4. Render cache helpers, DS:454, 469, 493, 885, 897, 909
- `_render_cache_dir` makes the directory. `_render_cache_key` is pure. `_read_any_render_cache` and
  `_read_render_cache` read files. `_write_render_cache` writes one file and only logs a failure.
  `invalidate_render_cache` deletes the period's files and only logs a failure.
- No model. None of them can stop the build.

### A5. `_run_synthesis_pipeline`, DS:284-392
- Does, in this order: stop-file check, `_adopt_new_forecasts`, `_resolve_items`, `_apply_overlay_display_names`
  (twice), `clear_release_approval`, `_ensure_eos_for_bundle`, then consumes `run_pipeline`.
- Stops: stop file present (DS:301, free); no topics for the cadence (DS:321, free); anything the callees raise.
  If `run_pipeline` ends without a `complete` update, `gated_hash` is None and A3 refuses to render.

### A6. `user_stop_active`, `app/services/wiley_processing_stop.py:5-11`
- Does: true when `runs/USER_STOP_20261021` exists under the current working directory, for quarterly / Q4 2026.
  The file is not there today (`runs/` listing).

### A7. `_adopt_new_forecasts`, DS:249-281, into `adopt_new_forecasts_for_build`, `app/tasks/forecast_tracker_monitor.py:747`
- Does: for each configured topic, looks for a horizons run newer than the forecast of record. If the period's
  protocols were built for the old forecast, it keeps the old one. Otherwise it adopts the new one by running
  a full-window live assessment (`fas.assess_run`, monitor:717).
- Reads: `forecast_topic_delivery`, `future_horizons_runs`, `forecast_assessments`, evidence protocols.
- Writes: a new `forecast_assessments` live row, with no carry-over of prose or locks, when it adopts.
- Model: only when it adopts (the assessment scorer; I did not read `assess_run`, so call count unknown).
- Stops: any topic whose adoption failed raises `BundleRequiresReviewError` (DS:275). Off with
  `WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0`.

### A8. `_resolve_items`, DS:54-113
- Does: for each topic with this cadence, loads the latest live assessment, its report history, its forecast run
  and the prior period's assessment.
- Reads: `forecast_topic_delivery`, `forecast_assessments`, `forecast_scenario_verdicts`, `future_horizons_runs`.
- Writes: nothing. Model: none.
- Stops: `RuntimeError` if the prior lookup repeats an empty snapshot (DS:108); `ValueError` from
  `_report_prior_cutoff` if `assessed_at` is missing or unparseable (DS:118). A topic whose assessment read
  returns nothing is skipped with an info log (DS:81-83).

### A9. `_apply_overlay_display_names`, DS:167-207, and `_with_overlay_basis`, DS:131-164
- Does: renames each topic to its overlay display name in memory and copies the overlay's baseline fields onto
  each scenario. Reads overlay JSON files. No write, no model.
- Stops: an `AttributeError` if a verdict's `top_articles` is a string (DS:151, see B9).

### A10. `clear_release_approval`, DS:1450-1470
- Does: sets `forecast_bundle_review.status = 'under_review'` and clears `approved_by` / `approved_at`.
- Writes: `forecast_bundle_review`. Raises when the write fails. It runs before any gate.

### A11. `_ensure_eos_for_bundle`, DS:1370-1442
- Does: per topic, reuses a saved Black Swan scan under 90 days old, else generates one and saves it.
- Reads: `saved_eos`. Writes: `saved_eos` (user `admin`).
- Model: only for a topic with no fresh scan. One `ExtremeOutlierService.run_generation` per such topic, which
  is a chain of four agents (`eos_weak_signals`, `eos_amplification`, `eos_scenario_building`, `eos_implications`
  under `data/auspex/agents/`). Calls per stage not read.
- Stops: never. A generation error gives that topic an empty list (DS:1439-1441). A failed save is a warning.

### A12. `run_pipeline` start, SUP:2745-2773
- Reads `forecast_bundle_synthesis` and `forecast_bundle_review` for the period. No write, no model.

### A13. Events stage, SUP:2784-2805
- Does: if the period has no `extracted_events` rows, runs `run_event_extraction` for every topic. Otherwise calls
  `_sync_events_into_payload` (EXT:3737), which rewrites `payload.whats_changed` key by key.
- Model: only when extraction runs (reader model per article, then reconcile, duplicate decider, link judge and
  window judge, because `judges` defaults to True, EXT:3355).
- Stops: never. Every exception is logged as "non-fatal" (SUP:2804).

### A14. `_decide_open_pairs`, SUP:2719-2736, first call at SUP:2822-2830
- Does: `decide_duplicates_for_bundle` (EXT:1817) asks Jev once per open candidate pair (8 at a time, answers
  cached in `jev_cache`), records "distinct" decisions in `payload.duplicate_review`, and merges pairs Jev rates
  0.85 or higher with matching figure, state and date. After any merge it reads the whole period again and
  repeats. If anything merged, `judge_event_links_for_bundle(cadence, period_label)` runs with no topic and no
  row filter (SUP:2732).
- Reads: all `extracted_events` rows of the period and the whole synthesis payload, once per pass.
- Writes: `payload.duplicate_review`; on a merge, both event rows; the link judge rewrites `scenario_relevance`
  and `retrieval.link_screen` on every row whose links or screen changed.
- Model: Jev, one call per open pair not already cached. After a merge: Jev once per (row, scenario) pair for
  every row of every topic (cached), then `wiley_link_judge_agent` (`claude-opus-5`, `max_tokens` 8000), one call
  per 40 links to decide, a second call for any batch with missing verdicts, and a reversal round (EXT:4842,
  4855-4858, 4990).
- Stops: any exception from the decider (for example `JevUnavailable`) raises `BundleRequiresReviewError`
  (SUP:2826-2830). A link-judge failure for a topic is stored as `{"error": ...}` and does not stop (EXT:5764).

### A15. Lock gate, SUP:2838-2844, `period_lock` in `app/tasks/wiley_evidence_monitor.py:416`
- Does: takes a PostgreSQL session advisory lock for the period over a direct connection, and holds it only
  while `_prepare_assessments` runs.
- Stops: `BundleRequiresReviewError` when another runner holds it (SUP:2841). Raises if the database cannot be
  reached.

### A16. `_prepare_assessments`, SUP:842-948
- Does: reads the assessment context, lists every scenario that is missing, stale or blocked-but-retryable, runs
  the cheap pre-checks, then runs `assess_scenario` once per target, one after another. After each pass it calls
  `_refresh_after_controller`, re-reads the context, and re-runs whatever is stale in the topics it touched. At
  most 3 passes (`ASSESS_MAX_PASSES`, SUP:798).
- Model: `assess_scenario` per target per pass. Each run is bounded by CTL:96-113: 10 assessment-model calls,
  600,000 tokens, 40 side model calls, 30 fetches, 40 extracted articles, 3,600 s. The rate table puts one run at
  about $5 (BUD:34).
- Stops: never raises. An exception from any run ends the loop with `controller: "failed"` (SUP:942-946).

Helpers it calls:
- `_assessment_context`, SUP:770-787: `_load_assessments`, `_display_keyed`, `_stale_map`, then version stamps.
  Reads only.
- `_load_assessments`, SUP:621-632: reads `payload.scenario_assessments`. Raises `AssessmentsUnreadable` only if
  the facade call raises, which it does not (see B6).
- `_display_keyed`, SUP:745-767: pure re-keying by display name; newest `written_at` wins.
- `_stale_map`, SUP:689-742: for each scenario with a record, loads its run row (`SELECT *` from
  `wiley_assessment_runs`, CTL:3011) and the topic's events with their `retrieval` JSON (CTL:3179-3183), and
  recomputes the pack hash. A per-scenario exception sets `freshness_checked` False and moves on.
- `assess_in_build_enabled`, SUP:804: `WILEY_ASSESS_IN_BUILD != "0"`.
- `_transient_block`, SUP:819-839: pure.
- `_pre_controller_findings`, SUP:951-963: `link_audit_findings` plus "does every topic have an extraction record
  with no error".
- `_run_assessment_controller`: no function of this name exists in SUP. The controller is called through
  `_controller()` (SUP:635) and `single(...)` at SUP:913.
- `_refresh_after_controller`, SUP:966-1004: if a topic's extraction record no longer matches the latest
  protocols (window or protocol versions, GATES:664-688), runs `run_event_extraction` for that whole topic, then
  rewrites `payload.coverage`. Every failure becomes a note.

### A17. After the controller, SUP:2845-2871
- Stops: `read_error` in the context raises (SUP:2851-2857). No other controller outcome stops the build.
- If the controller ran, `_decide_open_pairs` runs a second time (same cost shape as A14) and, after a merge, the
  context is read again.

### A18. `link_audit_findings`, SUP:1724-1747, called at SUP:2880
- Does: three audits over the period's events: links lost in merges, candidate pairs with no decision, links to
  names that are not the topic's scenarios. Reads only, no model. Reports at most 40 offenders.
- Stops: any finding raises (SUP:2884). An exception inside is turned into a finding.

### A19. Input gates, SUP:2904-2923
- `wiley_input_gates_load` (SUP:1750) into `_load_inputs` (GATES:77): the synthesis row and all event rows,
  fail-closed for events. `writer_inputs` (SUP:1758): pure. `wiley_input_gate` (SUP:1763) into
  `run_input_gates` (GATES:908): protocols, recount of window articles, extraction, hand-off, coverage, protocol
  and ledger, undecided links; then the evidence fingerprint.
- Reads only. No model. Stops: any gate message raises (SUP:2922); a failed load raises (SUP:2915).
- `_events_by_topic` (SUP:1980) and `_coverage_payload` (SUP:599) are used only for non-Wiley cadences.

### A20. Planner, SUP:2938-2950, `_supervisor_payload` SUP:479-508, `_call_agent` SUP:243-325
- Does: one call to `wiley_supervisor_agent` (`bedrock-kimi-k2-5`, temperature 1.0, `max_tokens` 4000) unless every
  key is locked. The payload is one small record per topic plus the previous reviewer findings in full.
- `_call_agent`: sends the payload as one user message. Returns `{}` when the agent is missing, the call raises,
  or the reply is not JSON after one retry.
- Stops: nothing here stops the build on failure.

---

## B. Defects and risks, most severe first

**B1. One merged duplicate pair starts the link judge on every row of every topic. VERIFIED.**
SUP:2727-2732 calls `judge_event_links_for_bundle(cadence, period_label)` with no `topics` and no `row_ids`.
EXT:5758-5762 then runs `judge_event_links_for_topic` for each topic of the saved brief, and with `row_ids` empty
EXT:4894-4899 takes every live row of the topic. The comment at SUP:2728-2731 says the judge only needs to rule on
the candidates the merge carried onto the survivor.
Trigger: the decider merges at least one pair, at SUP:2824 or SUP:2862.
Result: Jev is asked for every (row, scenario) pair (about 29,000 rows times about 5 scenarios; cached answers are
free, new rows are not), and Opus rules on every undecided link in the period, 40 per call, with no cap on calls
(EXT:4842). The 9 Nov "Jev-only" pass (EXT:4875-4879) recorded candidates without judging them, so the backlog
this would pay for may be large; I did not count it (SUSPECT on the size). It can happen twice in one build. The
judge also rewrites rows, which can make assessments stale again (SUSPECT: I did not trace which row fields the
pack hash depends on).
Fix size: pass `row_ids` of the merge survivors.

**B2. The assessment loop has no cap on runs, time or money. VERIFIED.**
SUP:906-941. Pass 1 runs every missing, stale or retryable scenario. Passes 2 and 3 re-run every stale scenario in
any topic touched (SUP:937). Runs are sequential, each up to one hour.
Trigger: research in one scenario changes events its siblings rest on (the failure already seen).
Result: worst case 3 x 29 = 87 runs, about $435 at the rate table's $5 and up to 87 hours. After pass 3 the
leftovers are only listed in notes (SUP:938-940), the build goes on, ends blocked, and the next build starts the
same loop. `WILEY_ASSESS_SETTLE=1` (SUP:871-877) stops new research on re-runs, but it is opt-in and the command
line documented in CAP:10-11 does not set it.

**B3. A build that already knows it will end blocked still pays for the writers and the reviewer. VERIFIED in
scope; the "ends blocked" part is from the docstring at SUP:851-852 and from SUP:1395, not traced.**
SUP:2851 stops only on `read_error`. With `controller` equal to `failed`, `locked_out`, `off`, or with scenarios
"still stale after 3 passes", the pipeline goes on to the planner and every writer.
Trigger: any controller exception (SUP:942), a topic lock held elsewhere, `WILEY_ASSESS_IN_BUILD=0`, or B2.
Result: wasted spend on prose for a brief that cannot be released (the review stage alone was $20.81).

**B4. Free checks run after paid work. VERIFIED.**
The full input gates run at SUP:2917, after the decider (SUP:2824) and the controller (SUP:2844). The pre-check at
SUP:951-963 covers only the link audit and "an extraction record exists". The article recount, the hand-off
gate, the coverage-stage gate and the protocol/ledger gate (GATES:889-894) are not checked first.
Trigger: for example unread window articles.
Result: the build pays for up to 87 controller runs, then stops at `input_gates`. Some gate messages are ones the
controller is meant to fix (coverage "not_run", protocol scope), which is why the order exists; the others are
not.
Fix size: run `run_input_gates` once before the controller and stop on messages no controller run can clear.

**B5. A whole topic can be re-extracted, with all judges, inside the controller loop. VERIFIED code path; SUSPECT
on how often it fires.**
SUP:984-994 calls `run_event_extraction(topics=rerun)` whenever a topic's extraction record differs from the
latest protocols. `judges` defaults to True (EXT:3355), so reconcile, the duplicate decider, the link judge and
the window judge all run for that topic. The controller rebuilds a topic's protocols when one is missing, marked
`stale_prompt`, or failed its check (CTL:2026-2047), which changes protocol versions.
Trigger: a protocol prompt file changed since the protocols were written, or a missing protocol.
Result: an uncapped paid re-read of the topic per pass, new events, and siblings stale again. A failure is only a
note (SUP:995-998).

**B6. Database read errors are returned as "empty", and empty starts paid work. VERIFIED.**
The facade readers catch every exception and return `{}` or `[]` (FAC:9690-9720, 10267-10304, 8730-8791).
- SUP:2785-2794: `list_extracted_events` returns `[]` on a query error, so `not already` is true and extraction
  runs for all six topics.
- SUP:627: `get_forecast_bundle_synthesis` returns `{}` on an error, so `_load_assessments` never raises
  `AssessmentsUnreadable`. Every scenario then reads as missing and becomes a controller target. The comment at
  SUP:879-880 names this exact outcome as the one to avoid. The second read at SUP:959 would hold the controller
  only if the error is still there.
- DS:80-83: a topic whose assessment read fails is dropped from the build with an info log. Nothing compares the
  topics built against the topics configured.
- EXT:1463 and EXT:1961: two of the three link audits read events through the same fail-open reader, so a failed
  read is an audit of zero rows and a pass, although SUP:1726 says an audit that cannot run is a finding.
- SUP:2770: a failed read makes `prior_synth` `{}`, so the planner is told nothing is cached and no key is locked.
Trigger: one dropped connection or pgbouncer error at that moment (the site runs through pgbouncer, port 6432).

**B7. `_call_agent` hides failures and can pay twice. VERIFIED.**
SUP:243-325. There is no check of the payload size against the model's limit. A failed call returns `{}`
(SUP:280-282). A reply that is not JSON triggers one retry that resends the whole input (SUP:305-314); a reply cut
off at `max_tokens` fails the same way twice. `AIModelFactory.get_model` (SUP:273) is outside the `try`.
Consequences in this scope:
- Planner: `{}` gives an empty plan (SUP:2944-2950), so no writer is planned and the old prose goes on to review
  (SUSPECT for what later stages do with an empty plan). A JSON list reply crashes at `plan.get` (SUP:2950).
- Link judge: `{}` for one batch means 40 missing verdicts, one paid re-ask, then `StageIncomplete`
  (EXT:4855-4861). Verdicts are applied only after `_judge_links` returns, so every verdict already paid for in
  that topic is thrown away, and SUP:2733-2736 reports it as a field in the stage payload, not as a failure.

**B8. The spend cap has holes. VERIFIED.**
- A build started from the web page has no cap at all: `BudgetWatch` is used only by scripts
  (`app/routes/forecast_assessment_routes.py:1719` calls `generate_bundle` directly).
- The cap is per process and starts at zero on every run (CAP:37-38). Five failed runs at $200 are $1,000.
- A failed ledger read counts as "under the cap" (BUD:98-102). With the database unreachable there is no cap.
- `spend_since` sums the whole site's ledger, not this process's (logger:336); the docstring at CAP:6 says
  otherwise. The live site's own model calls count toward the cap, so the stop point is not repeatable.
- SIGTERM has no handler (BUD:113). The process dies at once: `finally` blocks and the `atexit` ledger flush do
  not run, the review row stays `under_review`, and nothing marks the running stage failed, although BUD:10-12
  says it does. `on_cap` in CAP:38 only prints.
- Checks are 60 s apart (BUD:88), so calls already in flight are paid on top of the cap.
- A cap of 0 switches the cap off (BUD:67).
- `estimate_run` and `confirmed_cap` are not used by CAP. The rate table has `build: 10.0` (BUD:35) against a
  measured $20.81 for one review stage, and no term for repeated controller passes.
- A model missing from the price table is logged at $0 (logger:231-235), so its spend is invisible to the cap.

**B9. JSON fields are read with `.get` without a type check. VERIFIED code; SUSPECT that such rows exist now.**
- SUP:489: `(v.get("synthesis") or {}).get("key_signals")`. The facade does not decode a verdict's `synthesis`
  at all (FAC:8641-8650), and `wiley_publication._synthesis` (line 599) exists because it can be a string. This
  line still crashes `_supervisor_payload` with `'str' object has no attribute 'get'`.
- DS:151 and `wiley_publication.py:565`: `top_articles` is decoded once (FAC:8644-8649); a double-encoded value
  stays a string and crashes `_with_overlay_basis` and `scenario_names`.
- SUP:2771-2772, SUP:1760, SUP:603, GATES:107: `payload` is decoded once (FAC:9706-9712); a double-encoded payload
  crashes these. `_load_assessments` (SUP:628) and SUP:959 use `_as_dict` and are safe.
- DS:86: `dict(decoded(summary, {}))` raises if the summary decodes to a list.
The DS:151 crash is free. The SUP:489 crash comes after the decider and the controller have been paid.

**B10. Writes happen before the checks that can still fail. VERIFIED.**
- DS:340: the release approval is voided and the status set to `under_review` before any gate, and stays that
  way when the build stops at the first gate.
- DS:312: a new forecast can be adopted (paid, new live row, no carry-over) before anything else is checked.
- SUP:2803: `whats_changed` is rewritten in the saved brief before the gates.
- SUP:2824: merges and "distinct" decisions are written before the lock is taken and before any gate.

**B11. The duplicate decider and the link judge run outside the period lock. VERIFIED.**
The lock is taken at SUP:2839 and released at SUP:2844. Both `_decide_open_pairs` calls (SUP:2824, SUP:2862) are
outside it.
Trigger: a hand-run evidence script (`scripts/wiley_evidence_run.py:115`) holds the lock while a build starts.
Result: the build merges rows under the other runner, pays Jev and possibly Opus, and only then stops with
"another runner holds the lock".

**B12. Nothing protects the evidence while the writers run. VERIFIED for the check; trigger depends on who else
writes.**
The lock covers only the assessments. DS:949 refuses to render when the evidence hash changed since the gates,
which is after every writer and the reviewer were paid. The weekly evidence job is off in `.env`
(`WILEY_EVIDENCE_MONITOR_ENABLED=0`), so today the triggers are an editor change to an event or a hand-run
script. If the job is switched on again it will not see a build started from the command line
(`wiley_evidence_monitor.py:60-61` says so).

**B13. Heavy synchronous reads repeat many times, and block the web service. VERIFIED that they are synchronous
and repeated; SUSPECT on the size.**
`get_forecast_bundle_synthesis` returns the whole payload, including the duplicate-decision log (65 MB per the
brief) and any stored snapshot (114.7 MB in `e2e_dry.log`). In this scope it is called at least 9 times with no
controller run: SUP:2770, EXT:3741, EXT:1703 (once per decider pass), SUP:627, SUP:959, EXT:1703 again inside
each `link_audit_findings`, GATES:91, GATES:178; plus two per controller pass. `_stale_map` also loads every
event of every topic with its `retrieval` JSON and every run row with its evidence pack, on each context read.
`link_audit_findings`, `_stale_map`, `_resolve_items` and `_load_inputs` are plain synchronous calls inside
`async` code. From the command line this is only slow. Inside the web service it stops the event loop for as
long as each read takes.

**B14. The decider's cost grows with the number of open pairs, with no bound. VERIFIED code; SUSPECT on scale.**
EXT:1845-1865: one Jev call per open pair, and a full re-read of all rows plus the payload after every pass that
merged. The code comments record 55,300 to 91,267 pairs at 4,500 rows (EXT:1497-1499). The period now has about
29,000 rows. Cached answers are free; pairs made by new rows are not.

**B15. A freshness check that fails is treated as "fresh" for targeting. VERIFIED here; the later refusal is
from the docstring.**
SUP:726-729: an exception while hashing one scenario's evidence sets `freshness_checked` False and skips the
scenario, so it is not a controller target. SUP:694-696 says the publication freeze then refuses it. That
refusal comes after the writers are paid.

**B16. Black Swan scans: silent failure and repeat spend. VERIFIED.**
DS:1386: a scan older than 90 days is regenerated in the build for that topic. DS:1436-1441: a failed save and a
failed generation are both only warnings; the topic gets an empty list and the build goes on. A save that fails
every time (the `admin` foreign key, DS:1416-1421) means every build pays for the scan again.
`eos_scenario_building_agent.md:7` still names `claude-sonnet-4-5`.

**B17. Forecast adoption can fire in the middle of a period if the protocols cannot be read. SUSPECT.**
`forecast_assessment_service.py:4086-4090` returns None when `latest_protocols` raises. `adoption_plan`
(monitor:658-675) reads None as "no protocols yet" and adopts. It needs two things at once: a newer horizons run
for a topic (any user who regenerates Three Horizons creates one) and a failed protocol read.
Result: a paid full-window assessment, a new live row with new scenarios and no prose, and every scenario
assessment of that topic orphaned.

**B18. The stop file depends on the working directory. VERIFIED.**
`wiley_processing_stop.py:11` looks under `Path.cwd()`. CAP changes directory first (CAP:17), so it is correct
there. A script started from another directory does not see the file.

**B19. A cached deck makes the build script report success without building. VERIFIED, low.**
DS:1159-1203 returns the cached PPTX when the gates pass, and CAP:43 prints "BUILD DONE". The cache directory is
empty today.

---

## C. Small-batch tests

### Paid or slow stages

| Stage | One topic or one scenario with the code as it is? | If not, smallest change | Free check first |
|---|---|---|---|
| Forecast adoption (A7) | No. `generate_bundle` takes no topic. `adopt_new_forecast(topic, ...)` takes one topic but always pays. | Not needed: set `WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0` for Q4 builds. | `newer_forecast_run(db, topic)` and `adoption_plan(...)` for each topic. Both only read. |
| Black Swan scans (A11) | Yes: `_ensure_eos_for_bundle(items[:1])`. | none | `get_latest_saved_eos_for_topic(display_name, 90)` for the six topics, and print each scan's age so an expiry during the cycle is seen. |
| Extraction (A13) | Yes: `run_event_extraction(cadence=, period_label=, topics=[one], judges=False)`. | none | Count `extracted_events` rows for the period with a query that raises on error (`GATES._load_events`). Non-zero means the build will not extract. |
| Duplicate decider (A14) | No. `decide_duplicates_for_bundle` takes no topic and no limit. | Add `topics=` (filter `ctx.all_rows`) or `max_pairs=`. | `audit_duplicate_decisions(cadence, period_label)`: its length is the number of Jev calls before caching. |
| Link judge after a merge (A14) | The parameters exist (`judge_event_links_for_bundle(topics=[...], row_ids=[...])`) but `_decide_open_pairs` does not pass them. | Pass the survivors' ids at SUP:2732 (also fixes B1). | Count links to decide per topic with `links_to_decide` over the stored rows (pure). `jev_only=True` is not free: it calls Jev. |
| Assessment controller (A16) | One scenario: `assess_scenario(cadence, period_label, topic, scenario)`, or `scripts/wiley_assess_scenario.py` with `--confirm-budget`. One topic: `_prepare_assessments(db, c, p, [that topic's item])`. Re-assess without new research: `budget=dict(SETTLE_BUDGET)` (`work/q4_brief/settle_test.py`). | For a capped loop add a `max_runs` argument at SUP:906. | `_assessment_context(db, c, p, items)` and the target rule at SUP:885-890 give the exact list of pass-1 runs. Build `items` with `_resolve_items` + `_apply_overlay_display_names`, as the build does. |
| Re-extraction after the controller (A16) | Yes: `_refresh_after_controller(db, c, p, [topic])`. | none | `extraction_scope_problems(topic, payload["extraction_coverage"], latest_protocols(c, p))` per topic. Any message means the build will re-extract that topic. |
| Planner (A20) | One cheap call, not worth batching. | none | `_supervisor_payload(items, ...)` is pure; run it on the real items to catch B9 for free. |
| Whole build on one topic | No. `run_pipeline(items[:1], ...)` would save the brief with a one-topic list and overwrite the six-topic one, and the period label cannot be changed because events and protocols are keyed by it. | Either a topic filter that also skips the final save, or the write-refusing harness in `work/q4_brief/e2e_dry.py` extended to allow model calls for one topic while capturing writes in memory. | |

Two cautions about the existing dry-run scripts. `work/q4_brief/gates_now.py` calls `run_input_gates` with no
`items`, and `stale_now.py` takes its items from `_load_inputs`; both use the saved brief's topic list, while the
build passes the items from `_resolve_items`. To test the path the build runs, pass the build's items.

### Free to dry-run against live data

Pure (no database, no model, no write): `_period_label`, `_report_prior_cutoff`, `_with_overlay_basis`,
`_group_included_events`, `_render_cache_key`, `_display_keyed`, `_transient_block`, `_supervisor_payload`,
`_decider_failed`, `assess_in_build_enabled`, `writer_inputs`, `_is_locked`, `_bundle_fully_locked`,
`estimate_run`, `format_estimate`, `over_cap`, `confirmed_cap`.

Read-only (database or file reads, no model, no write): `_resolve_items`, `_apply_overlay_display_names`, both
`_events_by_topic`, `_coverage_payload`, `_load_assessments`, `_stale_map`, `_assessment_context`,
`link_audit_findings`, `_pre_controller_findings`, `wiley_input_gates_load`, `wiley_input_gate`,
`_read_any_render_cache`, `_read_render_cache`, `audit_duplicate_decisions`, `newer_forecast_run`,
`adoption_plan`, `user_stop_active`, and `BudgetWatch.check()` when built with `kill=False`.

Not free, despite how they read: `_sync_events_into_payload` (writes the brief), `clear_release_approval`
(writes the review row), `_decide_open_pairs` (a read only when no pair is open), `_ensure_eos_for_bundle` (pays
when a scan is missing), `_render_cache_dir` (creates a directory), `spend_since` (flushes queued ledger rows).

### Suggested order before the next paid build

1. Run the read-only set above on the build's own items. This catches B9 and shows the gate messages (B4).
2. Print three numbers: open duplicate pairs, links waiting for the judge per topic, controller targets. They
   size B1, B14 and B2 before any call is paid.
3. Run one scenario through `assess_scenario` under a small cap, then re-read the stale list. If siblings went
   stale, the full loop will repeat (B2); use the settle budget.
