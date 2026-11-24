# Wiley quarterly report cycle: specification for Q4 2026 and later quarters

- Status: reviewed (EGM stages 5–9, 9 Nov 2026); Step 0 done except the owner's items; Step 1 code written and tested on branch `q4-cycle` (commits 114cc4b1, d2c0c060, 81185806); not yet deployed
- Deviations found while building (9 Nov): see §12
- Date: 9 Nov 2026
- Owner: Oliver Rochford
- Author: Claude, the operator agent in the 8–9 Nov sessions
- Companion material: Appendix A (root cause analysis of the engine route), Appendix B (gotchas), Appendix C (files touched)

## 1. Context

Wiley receives a quarterly foresight report with six topic chapters: Attacks on Expertise & Peer Review, Open Science Transition Uncertainty, Patent Cliffs, Quantum Advantage, Scientific Publishing, U.S. Federal R&D Pullback.

The Q3 2026 report (delivered 3 Aug 2026, accepted by Wiley) came from the Aunoo app's quarterly cycle, documented in `docs/WILEY_QUARTERLY_RUNBOOK.md`:
- one Three Horizons chapter run per topic: the model reads the quarter's articles and writes the chapter's ten sections (listed in §3), saved as a `future_horizons_runs` row;
- the forecast of record: the six runs (one per topic) that the scenario tracker, the PPTX deck and the bundle all read from. Jev, TypeSafe's decision model, assesses each run twice over the quarter by scoring every scenario against the quarter's articles;
- a bundle: model-written front matter (executive summary, strategic overview, cross-topic themes, decision framework, letter, expert commentary) with its own review models ("judges");
- the Topic Reports renderer, which lays the chapters and front matter out as HTML, DOCX and PPTX and prints an Analysis Provenance table of the run ids it used.

The six Q3 chapters cost about $5 in model spend ($0.18 per chapter run plus the corpus screen and the summary cards) and 13 minutes.

For Q4 the owner commissioned a new "report monitoring engine", built by Codex (an AI coding agent) from about 10 Oct: 78 files, 32,164 lines, none committed to git. Over four weeks (10 Oct–8 Nov) it cost about $175 in model spend and produced two sections the owner accepted, each for one topic, and no combined report. Neither section finished inside the engine. The Open Science section was completed on 30 Oct by a separate agent script (`claude -p` in a loop, about $22; "the agent route" below). The Attacks on Expertise section was accepted on 8 Nov after the owner overrode the engine's AI reviews. The only Q4 document in the Q3 layout (an export dated 31 Oct) has five chapters from the 21 Sep forecast runs plus the engine's Open Science chapter, and carries the renderer's review banner (`REVIEW COPY — SOURCE CHECKS UNRESOLVED`). Appendix A says why.

Two site names are used below: **wileytest** is the Wiley production site (`/home/orochford/tenants/wileytest.aunoo.ai`); **the canonical tree** is the `bugfixing` checkout where committed code lives.

## 2. Problem statement

Owner's requirement (8 Nov): a Q4 report in the Q3 layout, produced by the Q3 cycle, with chapter evidence current to the report date (the day the cycle is run), and a documented, repeatable cycle so the next quarter does not need a rebuild.

No output covers evidence published after 17 Oct, and the engine work disabled the Q3 cycle's chapter generator on wileytest (Appendix A, RC10).

## 3. Goals and deliverable

G1. One Q4 2026 report in the Q3 layout, delivered as HTML, DOCX and PPTX:
- six topic chapters, one per topic in §1, each with the Q3 section set:
  1. Three Horizons Model (the framework introduction)
  2. Briefing Synthesis (Defining Tensions; The Aunoo Intelligence View)
  3. Executive Summary with titled findings
  4. Key Insights
  5. Strategic Recommendations
  6. Executive Decision Framework
  7. Next Steps
  8. Black Swans & Wildcards
  9. Three Horizons H1–H3 (the three horizon narratives)
  10. Article References
- bundle front matter (executive summary, strategic overview, cross-topic themes, decision framework, letter, expert commentary);
- an Analysis Provenance table naming the six chapter runs;
- chapter evidence current to the report date; no review banner; a source check signed off by the owner.

G2. A repeatable report half of the cycle: someone other than the author produces the Q1 2027 report from the runbook, using one script for the stages from chapters to sign-off. Forecast renewal, overlays and the evidence protocols stay runbook steps (§5.7).

## 4. Non-goals

- Fixing the engine's one-shot stages, grants, ledger or UI.
- Running any topic through the engine.
- Developing the agent route further; it stays archived in `work/q4_topics/` as a fallback.
- Rewriting the bundle's judges.
- Changing the Q3 prompt or layout.

## 5. Proposed cycle

The cycle has two tracks for Q4 only. In Q3 one run per topic was both the chapter and the forecast of record (forecasts 3 Aug, report 3 Aug, bundle 4 Aug). For Q4 the 21 Sep runs stay the forecast of record because the tracker, the deck and the bundle have been reading them all quarter, while the chapters are written now; so chapter runs and forecast-of-record runs are different rows this once. Two consequences follow. Chapter runs have no assessment, so the renderer fills Briefing, Strategic Recommendations and Next Steps from the chapter run's own fields (`topic_report_pptx.py:2468-2482`) with no scenario verdicts, and the front matter is written on the 21 Sep scenario titles while the chapters carry new ones. Runbook check 6.1 (topic-report pins equal the bundle's assessment runs) fails for Q4 on purpose; the Evidence coverage paragraph says so. From Q1 2027 the cycle returns to one run per topic: the chapter runs written at the quarter boundary become the next forecast of record through the existing `adopt_new_forecasts_for_build` (no Q1 protocols exist yet, so adoption proceeds), then runbook steps 2–3 (overlays, assessments) run on them, and check 6.1 holds again. Nothing in the code keys behaviour on the chapter marker, so that return needs no change.

### 5.1 Track A: chapters

Restore `_rerun_future_horizons_for_topic` from the canonical tree (`app/services/topic_report_service.py:640-891`; it parses with `_parse_horizons_reply` and `json_repair`, branches on `is_reasoning_model(model)` and caps plain models at 12,000 output tokens; wileytest's `.bak-minialias:576-841` is an older text with inline parsing and an 8,000 cap, and is not the source) into wileytest's `topic_report_service.py`, which already has `_parse_horizons_reply` at line 1326. New signature: `async def _rerun_future_horizons_for_topic(topic, model, *, window_start: date, window_end: date, progress_callback=None) -> str` (the run id). The `chapters` stage calls it directly; `generate_topic_report`'s `rerun_forecast=True` guard (lines 1456–1457) keeps raising. Changes:

1. The article query is the canonical query (lines 700–715) plus `AND {window_clause()}` (`wiley_evidence_window.py:40-43`; binds `:win_start` and `:win_end` as `date` objects from `parse_day`; the guarded cast handles the mixed `publication_date` shapes) and `AND uri IS NOT NULL` (`make_source_manifest` raises on an empty or duplicate URI), ordered `topic_alignment_score DESC NULLS LAST, publication_date DESC, uri ASC LIMIT :sample_size`. The window runs from an explicit `--start` (Q4 2026: 4 Aug 2026, the day after the Q3 delivery; the start cannot be derived from the label) to the report date. If the window holds fewer than 90 rows above the alignment threshold, the stage fails and prints the count; the owner lowers the threshold or accepts the count, and the choice is recorded in run metadata.
2. The saved run's `metadata.analysis_type` is `topic_report_chapter`. The Q3-era marker `topic_report_rerun` is not reused: `has_recorded_source_order` treats it as proof of recorded order, and chapter runs should rely on `citation_order_version = 1` plus the manifest instead.
3. One retry on a non-JSON or zero-scenario reply, then stop.
4. The run saves `metadata.source_manifest = make_source_manifest(article_rows)`, `metadata.citation_order_version = 1`, `articles_analyzed = len(manifest)` both at the top level of `raw_output` and in `metadata` (`recorded_source_manifest` reads the first, then the second, and raises when the count and the manifest disagree; the facade's `total_articles_analyzed` argument gets the same number), and `metadata.model_resolved = response.model` from the litellm response object. The canonical code writes none of these.
5. The plain-model branch's `max_tokens` goes from 12,000 to 16,000 (a six-section JSON with 13 scenarios truncates below that). `is_reasoning_model` already decides by the model behind the alias (`ai_models.py:121-126`), so no alias-name test is added. If `response.model` is not `bedrock/us.anthropic.claude-sonnet-4-5-20250929-v1:0` (a fallback answered), the attempt counts as the one retry and the stage fails after it.
6. `generate_executive_summary_for_run(run_id, topic, scenarios, model)` (lines 1121–1136) returns `None` on every failure path and never raises; the stage tests the return value, retries once, and fails on a second `None`.

Everything else as in Q3: `topic_alignment_score > 0.7`, sample size set by the model's context window (90–180 articles; Q3 used up to 90), `filter_report_corpus` then `screen_corpus_relevance` (Amazon Nova Lite), `_build_topic_report_prompt`, `_humanize_report_prose`. Model: the `gpt-5.4` alias, which `litellm_config.yaml:127-135` now routes to Bedrock Sonnet 4.5 (Q3 ran on OpenAI's gpt-5.4; the alias is the same, the model behind it is not).

### 5.2 Guard: chapter runs stay out of the forecast-of-record machinery

The canonical code already does this. The tracker tick picks the run of record and refuses a newer run on a bundle topic without starting a job (`forecast_tracker_monitor.py:355-359`, `_refuse_new_forecast_in_tick`); the bundle's `adoption_plan` never swaps a forecast once the period's protocols exist (lines 638–646) and files the refusal under `kept` (753–754), which `_adopt_new_forecasts` logs as `kept the forecast of record`; `WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0` switches adoption off outright if ever needed. The overlay generator, the `/latest-run` route and the unpinned `resolve_items` fallback are manual UI paths or already pinned and are not on the cycle's path. So: no new filter anywhere. The only additions are the `analysis_type` marker on chapter runs, for provenance (the 3 Aug and 21 Sep runs carry no `analysis_type` key at all, checked 9 Nov), and `FORECAST_TRACKER_AUTO_RUN` off for the cycle. Known cost: until Q1 adoption the tick logs one refusal at ERROR per topic every six hours; that is the tracker's documented contract and is left as is.

### 5.3 Track B: forecast of record, assessments and front matter

The 21 Sep runs stay the forecast of record. Their assessment window is bound to the period's evidence protocols: `assess_pair_for_wiley` (`forecast_assessment_service.py:4121`; its tracker callers are `_wiley_pair` and `run_scheduled_assessment`) refuses any other window and, given no run id, assesses the run of record (lines 4214–4215), and only the weekly evidence job (`wiley_evidence_monitor`) moves the protocol `as_of`. That job was stopped on 21 Oct at $18 with 2 of 6 stages done. Step 0 therefore reads `latest_protocols("quarterly", "Q4 2026")` per topic and the owner chooses one of:
- **B-i.** Run the evidence job to the report date first, then assess. Cost to be measured; the stopped run's $18 for 2 of 6 stages is the only figure. Tracked scenarios and front matter then carry evidence to the report date.
- **B-ii.** Keep the protocol window as it stands (about 17 Oct) for tracked scenarios and front matter, and say so in the report's Evidence coverage. Chapters still carry evidence to the report date.
The default proposal is B-ii for Q4 and B-i scheduled properly for Q1 2027, because the Q4 window for the tracked scenarios closed at the forecasts' own check date and the owner's requirement names the chapters.

The script's `assessments` and `bundle` stages decide per topic by `protocol_window_moved(record, bundle)` (`forecast_tracker_monitor.py:760`), with `record = db.facade.get_latest_forecast_assessment_by_topic(topic)` and `bundle = wiley_bundle_index(db).get(topic)` (both arrive with the tracker sync):
- **No window moved (the B-ii default):** `assessments` is skipped; `bundle` runs runbook 4a's "nothing changed" case (a locked re-export, about 95 s; log line "bundle fully locked: planner and writers skipped, re-export only") and the owner renews the approval stamp in the Quarterly Brief Editor (the stage pauses and prints that instruction). Nothing is rewritten and the sixteen reviewed rounds from 17 Oct stand.
- **A window moved (B-i, or a topic whose protocols advanced):** `assessments` runs `scripts/wiley_recover_and_assess.py assess --cadence quarterly --period "Q4 2026" --topics "<topic>" --apply` (it installs the cost ledger itself, lines 424–428, and takes the period lock, lines 483–488, so the cycle script must not hold that lock while it runs; Jev, about $0.12 per run); `bundle` runs 4a's "evidence record changed" case: unlock the eight lock keys (five bundle keys, three topic keys per topic), `wiley_narrative_review.review_and_repair("quarterly", "Q4 2026", max_rounds=2)` repairs only sentences a record contradicts, lock, locked re-export, diff the deck text against the last sent deck, renew approval.
- **Full rewrite** (unlock, `generate_bundle("quarterly", updates_only=True)` with writers, judges and the in-pipeline review) only when the owner chose B-i for all topics. The precedence judge then searches the web through Bright Data (a paid web-fetch service) unless `WILEY_SKIP_PRECEDENCE=1`; the owner chooses at Step 0 and the cost is measured.

### 5.4 Render

The script's `render` stage calls `topic_report_service.invalidate_render_cache(period_label)` (not the two-argument one in `wiley_delivery_service`), writes the six chapter run ids into the sidecar with `_write_state_sidecar` (or the ids given by `--pins topic=run_id,...`, used once for the Q3 baseline in Step 2) (`topic_report_<hashed label>.state.json`, keyed by `_topics_period_label`), then calls `generate_topic_report` unchanged: it already reads pins from `_read_state_sidecar(period_label)["run_ids"]` (`topic_report_service.py:1528-1529`). One path change: `_state_sidecar_path` (`topic_report_service.py:796-803`, the single function every reader and writer uses, lint and reference check included) points at `data/topic_reports/` under the tenant root (the service and the script both run from `/home/orochford/tenants/wileytest.aunoo.ai`, which is what `Path.cwd()` means to `wiley_processing_stop.py:11` and the tracker) and creates the directory with `os.makedirs(..., exist_ok=True)`; it does not exist today and `_write_state_sidecar` (817–829) swallows an open error as a warning. Pins and findings then survive a reboot; the PPTX cache stays in `/tmp`. Every render rewrites the sidecar (line 1559), so `check` always runs again after `render`. Decisions and the sign-off are not kept in the sidecar (§5.5, §5.6). The script passes the display period (`Q4 2026`) and derives the hashed label with `_topics_period_label(period, topics)` for the sidecar; the bundle stages use the bundle's own label.

### 5.5 Check

The `check` stage runs `report_lint` (advisory; its `unsourced_*` checks overlap the source check), `reference_check` (recorded in the sidecar), and the source-check gate. The gate runs per topic on every `[n]` citation in the chapter's rendered HTML; `[Q3:n]` prior-quarter citations are skipped. The adapter builds one `Document` per chapter: `Document(caller="wiley_quarterly_cycle", document_ref="<period>:<topic>:<run_id>", site=host.site, policy="customer_report_strict", budget=Budget(fetches=0, deadline_s=600), trigger_kind="cli", triggered_by=<owner>)` with one `Citation` per `[n]` resolved against the run's source manifest, and calls `app.sourcecheck.check_document(doc, host=MonolithHost())` (`app/sourcecheck_host.py:32-55`, the production host: it reads `raw_articles.raw_markdown` and falls back to `wiley_source_captures`). `fetches=0` means no live web fetches; the stored route is exempt from the fetch budget, liveness is `stored_only`, and the document verdict is `hold` whenever a stored body is missing. The default `deadline_s` of 120 s is too short for a 100-citation chapter, hence 600. `qualifier_conflicts(assertion, quote)` (18 lines, copied from `topic_report_plan_evidence.py:101-118`) runs with the stored passage the datapoint check matched as the quote; the `[n]` regex is written in the adapter. Undecided findings are written to the sidecar as `review_findings`, each as `{severity, detail, topic, run_id, n, check_id, claim_hash, verdict}` (today's entries carry only `severity` and `detail`; `source_order_findings` reads only those two, so the extra keys are harmless), and the sidecar also keeps `source_check_run_ids: {topic: run_id}` from each chapter's `DocumentResult.run_id`. `source_order_findings` (`topic_report_review.py:5-11`) already turns a non-empty list into the banner, so the banner logic is unchanged. The owner decides each finding with `scripts/wiley_quarterly_cycle.py "Q4 2026" decide --topic <topic> --ref <n> --action strike|accept|regenerate --reason "..."`: `strike` appends `{run_id, claim_hash}` to a `struck_sentences` list in the sidecar that the HTML, DOCX and PPTX renderers drop at render time (no stored forecast is edited); `accept` needs a reason and is refused on an `unsupported` datapoint; `regenerate` is allowed once per chapter, re-runs `chapters` for that topic, re-pins, and clears that topic's findings and struck sentences. Each decision is one `record_event(host, run_id=<that chapter's sourcecheck run>, kind=..., actor=<owner>, actor_kind="person", check_id=<finding's check_id>, note=<reason>)` row in the append-only `source_check_events` table (`runner.py:282-286`, `store.py:117-128`): `strike` → `stripped`, `accept` → `overridden`, `regenerate` → `superseded`. `check` then rewrites `review_findings` with only the still-undecided findings, so the banner clears when the list is empty. Dead links rest on `reference_check`, since at `fetches=0` liveness is `stored_only`.

### 5.6 Sign-off

The owner reads the HTML once and signs off; `scripts/wiley_quarterly_cycle.py "Q4 2026" signoff --owner <name>` records one `approved` row per chapter's sourcecheck run (`check_id=None`, `actor_kind="person"`, `payload={"content_hash": sha256(<chapter HTML>), "owner": <name>}`); `status` reports the six rows. The report is not released before the sign-off.

### 5.7 The cycle script

`scripts/wiley_quarterly_cycle.py "<period>" <stage>` runs the stages `chapters` (`--start`, `--topics`, `--ceiling-usd`), `assessments`, `bundle`, `render` (`--pins` optional), `check`, `decide`, `signoff`, `status`, executed from the wileytest tree with its `.venv` and `.env`. Each stage can be re-run without repeating finished work (`chapters` skips a topic whose newest `topic_report_chapter` run has the same `window_start` and a `generated_at` on the report date), prints what it did, and prints its measured model cost from `llm_usage_log`. `status` computes AC1–AC6 and AC9 from the database and the sidecar and prints attestation prompts for AC7 (approval stamp), AC8 (Bright Data dashboard) and AC10 (docs). The banner text is derived from the period label (today `append_review_notice` hard-codes "Q4 2026"; `user_stop_active` already returns `False` for any other label and is left alone); the window start is an explicit `--start` recorded in run metadata. The cost print copies the SQL of canonical `_llm_cost_since(started_at, ended_at)` (`forecast_tracker_monitor.py:1039-1061`: `SUM(cost_usd) FROM llm_usage_log WHERE created_at BETWEEN :a AND :b`, with its flush grace) without that function's `use_case` filter, bounded by the stage's own start and end timestamps; `scripts/wiley_recover_and_assess.py` installs the ledger for the assessments it runs. `--ceiling-usd` stops `chapters` when the running sum passes it. The script covers the report half of the cycle; new forecasts of record, overlays and evidence protocols remain runbook steps 1–3, which the runbook's steps 4–6 then hand to the script.

## 6. Alternatives considered

| Id | Route | Cost per topic | Time per topic | Q3 layout | Recurrence risk | Decision |
|---|---|---|---|---|---|---|
| ALT1 | Engine as built | $40–45 actual (its ledger books ~2.8×) | 3–4 h with 1–11 manual interventions | No | High: every stop needs a new record and an owner receipt | Rejected (Appendix A, RC1–RC6) |
| ALT2 | Engine with retries and relaxed validators | Unknown; the review cost stays | Hours of engine work first | No | Medium | Rejected: fixes the stops, leaves the layout and the cost |
| ALT3 | Agent route made repeatable | Low (not recorded) | About a day per topic including review rounds | No | Medium: open-ended agent review rounds, no human gate | Rejected for Q4; kept as fallback |
| ALT4 | Hybrid: engine's Open Science chapter plus five Q3-cycle chapters | As ALT5 | As ALT5 | Mixed: different section set and provenance for one chapter | Medium: keeps the mixed-report machinery live | Rejected; the engine chapter stays available as a separate document |
| ALT5 | Q3 cycle restored, with a source-check gate | ~$1 per chapter including cards; assessments ~$0.12 per run; bundle to be measured | ~15 min model time for six chapters plus the owner's read | Yes | Low once the cycle is a script | **Chosen** |

## 7. Dependencies

- Working tree: branch `q4-cycle` in the working copy `/home/orochford/tenants/wileytest.aunoo.ai.q4` (Step 0), applied to the production tree by `rsync` in Step 1.10. Half of the modules this spec touches exist only on wileytest (`forecast_source_manifest.py`, `topic_report_review.py`, `wiley_processing_stop.py`, `topic_report_monitoring_schedule.py`, `app/sourcecheck_host.py`, the extended sidecar keys, the extended `topic_report_html.py`); the canonical tree supplies the tracker sync and the generator text.
- `topic_report_service.py` (wileytest): the restored chapter generator with the six changes in §5.1; `generate_executive_summary_for_run`; `_humanize_report_prose`; `_state_sidecar_path` (§5.4); `generate_topic_report` unchanged (reads pins from the sidecar).
- `wiley_evidence_window.window_clause()` / `parse_day()` for the article window.
- `topic_report_review.py`: unchanged for Q4. `append_review_notice(blob, fmt, findings)` hard-codes "Q4 2026" only in its PPTX branch (line 24); the label parameter is deferred to the Q1 2027 cycle, since AC7 requires the banner to be absent for Q4 anyway.
- `app/tasks/forecast_tracker_monitor.py`: wileytest's copy lacks `BUNDLE_CADENCES` and `adopt_new_forecasts_for_build` (canonical lines 89 and 724), so a quarterly bundle build on wileytest fails at import today (RC11). Sync means copying the canonical file and re-inserting the wileytest-only code at three places: the `_managed_monitoring_topics` function (wileytest lines 60–66, after `_ACTIVE_TASK_HANDLES`), the `user_stop_active()` early-returns (146–148 and 231–233) and the `managed` subtraction (161–164 and 239), in both tick functions. Proof of the sync: `python -c "from app.tasks.forecast_tracker_monitor import BUNDLE_CADENCES, adopt_new_forecasts_for_build, _refuse_new_forecast_in_tick, protocol_window_moved, wiley_bundle_index"` from the wileytest tree. `_refuse_new_forecast_in_tick` and `adoption_plan` are the §5.2 guard; `protocol_window_moved` (line 760) drives §5.3.
- `wiley_delivery_service.generate_bundle`, the Quarterly Brief Editor lock toggles, `scripts/wiley_recover_and_assess.py`, `wiley_evidence_search.latest_protocols`.
- `app/sourcecheck` (incl. `runner.record_event` and the `source_check_events` table), `app/sourcecheck_host.py` (`MonolithHost`) and the `alembic/versions/srcchk_*` migrations: `git add` them and confirm the migrations are applied on the wileytest database; `qualifier_conflicts` (18 lines) is copied into the gate module and the `[n]` regex is written there, so the gate imports nothing from the engine.
- Models: `gpt-5.4` alias (Bedrock Sonnet 4.5; `litellm_config.yaml` lists `bedrock-claude-haiku` and `nova-pro` as its fallbacks, so `metadata.model_resolved` is recorded and checked); Amazon Nova Lite for the corpus screen (`REPORT_CORPUS_SCREEN_MODEL`, default `nova-lite`); Jev for assessments (no fallback).
- `WILEY_ADOPT_NEW_FORECAST_IN_BUILD` (existing switch; left on, since `adoption_plan` refuses mid-period swaps).
- systemd service unit environment (all read at start-up, so each change needs `systemctl daemon-reload` and a restart): `AWS_MAX_ATTEMPTS=1`, `FORECAST_TRACKER_AUTO_RUN=0` (the tracker treats only `1|true|yes` as on), `WILEY_EVIDENCE_MONITOR_ENABLED=0`, `TOPIC_REPORT_MONITORING_WORKER_ENABLED=0` (read as off for `0|false|off|no`, `topic_report_monitoring_monitor.py:80`; the freeze dependency and `managed_topic_names` reuse the same test through one helper), `WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0` only if a topic lacks Q4 protocols, `WILEY_SKIP_PRECEDENCE=1` per the Step 0 decision.
- The stop marker `runs/USER_STOP_20261021`, checked literally in `wiley_processing_stop.py:11`, `topic_report_monitoring.py:85`, `topic_report_update_service.py:163`, on every tick of the running service (so removing it takes effect at once, while the flags above take effect only at a restart).
- The freeze dependency: `app/services/topic_report_freeze.py: engine_frozen(request)` raises `HTTPException(403)` when `request.method != "GET"` and the worker flag reads as off; attached to `topic_report_engine_routes.router` (line 12, all `/api/topic-reports/engine/...`) and `topic_report_monitoring_routes.router` (line 21, prefix `/api/topic-reports/monitoring`, which includes the setup router at 488). Not attached to `topic_report_routes.router`, whose non-GET routes (`/start`, `/regenerate`, `/artifact-review`, `/release-decision`, `/updates/*`) belong to the Q3 cycle.

## 8. Risks and mitigations

| Id | Risk | Mitigation | Where |
|---|---|---|---|
| R1 | The tracker auto-run assesses a chapter run against an empty live window (the articles since the run's own date); it fires 30 s after any restart and every 6 h | Existing `_refuse_new_forecast_in_tick` after the tracker sync; `FORECAST_TRACKER_AUTO_RUN` off before the Step 1 restart and for the cycle | §5.2, Step 1 |
| R2 | The weekly evidence job (`wiley_evidence_monitor`, every 300 s, on by default) starts the stopped evidence run again | `WILEY_EVIDENCE_MONITOR_ENABLED=0` before the restart unless B-i is chosen | §5.3, Step 1 |
| R3 | The bundle adopts a chapter run as forecast of record | Existing `adoption_plan` refusal once Q4 protocols exist; Step 0 checks every topic has Q4 2026 protocols, else `WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0` for the Q4 build | §5.2, Step 0 |
| R4 | Any of the twelve 21 Oct forecast runs is picked as "newest" | Explicit pins; delete the twelve rows with the runbook's SQL after a table dump, with the owner's approval | Step 0 |
| R5 | The stop marker blocks the bundle and re-runs | Owner removes `runs/USER_STOP_20261021` | Step 0 |
| R6 | Locked bundle re-exports old text | Runbook 4a "section rewritten" case as in §5.3 | §5.3 |
| R7 | Tracked scenarios and front matter carry evidence only to the protocol `as_of`, and the chapters' Briefing / Recommendations / Next Steps render without scenario verdicts while the front matter uses the 21 Sep scenario titles | Owner's B-i/B-ii decision recorded in the runbook and stated in the report's Evidence coverage; runbook check 6.1 waived for Q4 and restored in Q1 2027 | §5, §5.3, Step 0 |
| R8 | Pins and findings lost with `/tmp` | Sidecar path under `data/topic_reports/` (created on first write); decisions and sign-off in the append-only `source_check_events` table | §5.4, §5.5 |
| R9 | The gate produces many `unchecked` rows (thin stored bodies, paywalls) | Baseline count taken on the two dry-run chapters (the Q3 runs have no source manifest, so the gate cannot run on them); `strike` for isolated findings (two or fewer per chapter), `regenerate` once at most | §5.5, Step 2 |
| R10 | The chapter call returns non-JSON or zero scenarios, or a fallback model answers | One retry; `model_resolved` recorded and checked (AC1) | §5.1 |
| R11 | Chapter sample clusters in August | Window-bounded query first; AC2 measures it on the dry run; stratify by month only if AC2 fails there | §5.1, Step 2 |
| R13 | Code changes to untracked files | `git add` the modules the cycle imports, then commit the copy as the first commit of the `q4-cycle` branch; all changes on that branch; the diff is applied to the production tree with `rsync` and checked with `git diff --stat` | Step 0, Step 1 |
| R16 | Removing the stop marker before the flags are live re-arms the old tracker and the evidence monitor | Flags set and service restarted first; marker removed after | Step 1 |
| R14 | Cost overrun | Dry run measured first; the wileytest run stops at any stage that exceeds twice its measured cost | Step 2, Step 3 |
| R15 | The owner is the single approver for the stop marker, deletions, B-i/B-ii and sign-off | The Step 0 list is one message; the cycle pauses at sign-off with no cost | Step 0, Step 3 |

## 9. Acceptance criteria

- AC1. Exactly six chapter runs pinned in the sidecar, each with `metadata.analysis_type = topic_report_chapter`, `citation_order_version = 1`, a source manifest whose length equals `articles_analyzed`, `model_resolved = bedrock/us.anthropic.claude-sonnet-4-5-20250929-v1:0`, an `analysis_versions_v2` row `horizons_exec_summary_<run_id>`, and at least 90 articles before the corpus screen unless the owner accepted a lower count in metadata (Q3 used up to 90). Closes R10.
- AC2. At least 30% of each chapter's manifest has `publication_date ≥ 18 Oct 2026`. Closes R11.
- AC3. Each chapter's rendered HTML has the ten §3 sections non-empty, 12–14 scenarios across H1–H3 (a count outside that range is a note for the owner, not a retry), and at least one `[n]` citation per narrative section; the `status` stage prints the inventory and a diff against the Q3 2026 label's inventory recorded in Step 2.
- AC4. No live assessment row exists for any chapter run, and for each topic the newest live assessment of the forecast-of-record run is the one the bundle used. Under B-ii that is the existing assessment (window `as_of` about 17 Oct); under B-i it is a new assessment whose `summary.window.as_of` is the report date. Closes R1, R3, R7.
- AC5. Every `[n]` in every chapter resolves to an article in that run's manifest; no source-check finding is undecided; no `accept` on an `unsupported` datapoint. Closes R9.
- AC6. The sidecar (pins, undecided findings, `reference_check`) is under `data/topic_reports/`; every decision and the sign-off exist as `source_check_events` rows; deleting the `/tmp` PPTX cache does not affect the HTML or DOCX exports. Closes R8.
- AC7. No review banner; the Analysis Provenance table lists the six chapter run ids; the bundle approval stamp was renewed after the last render.
- AC8. Model spend for the wileytest run is under the ceiling set from the dry run (target under $25 as measured by `llm_usage_log`); the source-check gate made no Bright Data or Firecrawl fetches; the bundle's precedence-judge searches, if enabled, are counted on the Bright Data dashboard. Closes R14.
- AC9. `report_lint` reports no findings; `reference_check` is recorded in the sidecar with dead links struck or decided.
- AC10. `docs/changes.md` entry and the runbook are updated on the day the cycle completes; `status` reports every stage done; the runbook names the script for steps 4–6 and keeps steps 1–3 (forecasts, overlays, protocols) as its own. Closes G2.

## 10. Cost and time

Costs are measured on the Step 2 dry run (two topics, on the `q4-cycle` branch against the wileytest database) before the full run; the figures below are the starting estimates.

| Stage | Starting estimate (source) | Measured by |
|---|---|---|
| Chapter run + corpus screen + humanizer + exec cards, per topic | $0.18 per chapter run (runbook, 15 Oct, via the now-retired path); screen, humanizer and cards unmeasured; runbook's $1.08 for seven chapters including cards | `llm_usage_log` by model and time window |
| Assessments | ~$0.12 per run, $0.75 for six (runbook step 3) | `llm_usage_log` |
| Evidence job (B-i only) | $18 for 2 of 6 stages on 21 Oct; no complete figure | `llm_usage_log` + Bright Data dashboard |
| Bundle, B-ii default (locked re-export) | about 95 s, reviewer and render only (runbook 4a, 17 Oct) | wall clock |
| Bundle, window moved (`review_and_repair`, max two rounds) or B-i full rewrite | $1.55 for one full attempt that failed at the letter (runbook); no successful post-17 Oct figure | `llm_usage_log` + Bright Data dashboard (precedence judge) |
| Render | seconds; `reference_check` about 1 minute; no model calls | wall clock |
| Source-check gate | no model calls, no fetches | `source_check_*` tables |
| Owner read and sign-off | about 1 hour | — |

## 11. Rollout, steps, verification and rollback

Actors: **the owner** (Oliver) approves and decides; **the operator** (the agent running the session) does everything else. Paths are repository-relative under `/home/orochford/tenants/wileytest.aunoo.ai` (the production tree) unless stated. The working copy is `/home/orochford/tenants/wileytest.aunoo.ai.q4` on branch `q4-cycle`.

**Step 0, preconditions.** The operator sends the owner one message listing every Step 0 action; none is taken before the owner approves.
1. The operator copies the production tree to the working copy (`rsync -a --exclude runs/ --exclude .venv/`), then in the copy runs `git add` on the untracked modules the cycle imports, listed from `git status --porcelain`: `app/services/forecast_source_manifest.py`, `app/services/topic_report_review.py`, `app/services/wiley_processing_stop.py`, `app/services/topic_report_monitoring_schedule.py`, `app/services/topic_report_html.py`, `app/sourcecheck/`, `app/sourcecheck_host.py`, `alembic/versions/srcchk_001_sourcecheck.py`, `alembic/versions/srcchk_002_strict_holds_dead_links.py`, plus any other untracked module those files import. Expected output: `git status` clean after the commit.
2. The operator commits the copy as the first commit of branch `q4-cycle`. That commit is the pre-change tree that Rollback reverts to.
3. The operator dumps the forecast tables: `pg_dump -h localhost -U $DB_USER -d $DB_NAME -Fc -t future_horizons_runs -t forecast_assessments -t forecast_article_verdicts -t forecast_scenario_verdicts -t analysis_run_articles -t extracted_events -t forecast_scenario_status -t forecast_user_scenarios -f data/backups/pre_q4_cycle_<date>.dump`. Expected output: the dump file exists and `pg_restore -l` lists eight tables.
4. The operator deletes the twelve 21 Oct forecast runs with the runbook's SQL (`docs/WILEY_QUARTERLY_RUNBOOK.md:324-331`), its first CTE replaced by `SELECT id FROM future_horizons_runs WHERE created_at::date = '2026-10-21' AND LEFT(id::text, 8) IN ('8c6c5d63','5faa8c09','d95af139','69710d39','6ce8a820','b77cecf9','a2d4a512','d0c626d3','bcf22b28','4e72604a','bf0dd66b','a427b140')`, preceded by a `SELECT count(*)` on the same predicate that must return 12. Expected output: the count is 12 before and 0 after.
5. The operator reads `latest_protocols("quarterly", "Q4 2026")` (one call; returns `{topic: {scenario: protocol}}`) and reports which of the six topics lack a `window.as_of`. If any does, `WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0` goes into the service unit in Step 1.
6. The owner chooses B-i or B-ii, and, only if B-i applies to all six topics, whether `WILEY_SKIP_PRECEDENCE=1`. The operator records both choices in the runbook.
7. The operator checks the source-check migrations: `SELECT to_regclass('source_check_runs'), to_regclass('source_checks'), to_regclass('source_check_events')` returns three names, and `alembic current` shows `srcchk_002`.
8. The operator records the six 3 Aug Q3 run ids from the delivered Q3 DOCX's Analysis Provenance table in `work/q4_cycle/q3_pins.json` (`{topic: run_id}`), for Step 2.

**Step 1, code** (all edits on `q4-cycle` in the working copy; the production tree is not edited directly).
1. The operator copies `_rerun_future_horizons_for_topic` from the canonical tree (`app/services/topic_report_service.py:640-891`) into wileytest's `app/services/topic_report_service.py` and applies the six §5.1 changes. Expected output: the function no longer raises; the §5.1 tests pass.
2. The operator replaces `app/tasks/forecast_tracker_monitor.py` with the canonical file and re-inserts the wileytest-only code at the three places in §7. No filter is added. Expected output: the §7 import check succeeds from the working copy.
3. The operator points `_state_sidecar_path` at `data/topic_reports/` with `os.makedirs(..., exist_ok=True)`. No sidecar is copied: the `/tmp` one is gone (RC8), and `render` writes a new one.
4. The operator writes `app/services/topic_report_freeze.py` and attaches `engine_frozen` to the two routers named in §7.
5. The operator changes `managed_topic_names` in `app/services/topic_report_monitoring_schedule.py` to return an empty set while the worker flag reads as off, through the same helper, so the tracker's `_managed_monitoring_topics` subtraction removes nothing and the six topics are scheduled again. The engine UI is not rebuilt; its pages show the 403 response.
6. The operator writes `scripts/wiley_quarterly_cycle.py` with the stages in §5.7, the gate adapter in §5.5 and the `decide`/`signoff` sub-commands.
7. The operator writes `tests/test_wiley_quarterly_cycle.py`. Cases, with the seam each uses: window query SQL text and bind parameters (`win_start`, `win_end`, `uri IS NOT NULL`, order); the marker and manifest fields on the saved row (facade monkeypatched); one retry then stop on a non-JSON or zero-scenario reply, and on a `response.model` mismatch (`litellm.completion` monkeypatched); a `None` from `generate_executive_summary_for_run` fails the stage after one retry; `max_tokens` 16,000 on the plain branch; `protocol_window_moved` routing of `assessments` and `bundle`; `_state_sidecar_path` under `data/topic_reports/` and the directory created; the gate adapter on a known-good and a known-bad sentence with `FakeHost` (`app/sourcecheck/host.py:44`); `decide strike` records `stripped` and removes the finding from `review_findings`; `decide accept` is refused on `unsupported`; `decide regenerate` is refused the second time; `[Q3:n]` is skipped; `chapters` skips a topic already done; the 403 dependency with FastAPI `TestClient` (POST 403, GET 200, flag on passes); `managed_topic_names` empty when frozen. The working copy has no `runs/` directory (excluded in Step 0.1), so the 28 monitoring tests that the stop marker fails are unaffected.
8. The operator runs `pytest tests/test_wiley_quarterly_cycle.py` in the working copy. Expected output: all pass.
9. The operator sets `TOPIC_REPORT_MONITORING_WORKER_ENABLED=0`, `FORECAST_TRACKER_AUTO_RUN=0`, `WILEY_EVIDENCE_MONITOR_ENABLED=0` (unless the owner chose B-i), and `WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0` if Step 0.5 required it, as `Environment=` lines in the wileytest service unit, then `systemctl daemon-reload`.
10. The operator applies the branch to the production tree: `rsync -a <working copy>/{app,scripts,tests,alembic} /home/orochford/tenants/wileytest.aunoo.ai/`, then checks `git -C /home/orochford/tenants/wileytest.aunoo.ai diff --stat` against the branch's diff. Nothing is committed in the production tree.
11. The operator runs `scripts/restart_when_quiet.sh --check wileytest`; when it reports no active jobs, runs it again without `--check`. Expected output: the service restarts and `journalctl -u wileytest.aunoo.ai.service` shows "Forecast tracker auto-run disabled".
12. The owner removes `runs/USER_STOP_20261021` from the production tree, now that the flags are live (R16).

**Step 2, dry run** (from the production tree directory, `.venv/bin/python`, against the wileytest database, flags as set in Step 1).
1. The operator runs `scripts/wiley_quarterly_cycle.py "Q4 2026" chapters --start 2026-08-04 --topics "Patent Cliffs,Quantum Advantage"` (the thinnest and a mid-sized topic). Expected output: two chapter run ids and their measured cost; these two runs are kept as the Q4 chapter runs for those topics.
2. The operator runs `check` on the two chapters and records the finding count as the R9 baseline.
3. The operator runs `render --pins @work/q4_cycle/q3_pins.json` for the label `Q3 2026`, then `status`, and records the ten-section inventory for AC3. Expected output: six chapters rendered from the 3 Aug runs, provenance table matching the delivered Q3 report.
4. The operator sets the Step 3 ceiling: `--ceiling-usd` for `chapters` at twice the per-topic cost from 2.1 times four; `assessments` and `bundle` at twice the §10 starting estimates. The operator writes the measured figures and the baseline count into §10 of this document.

**Step 3, the Q4 cycle.**
1. The owner approves the start in writing after seeing the Step 2 figures.
2. The operator runs `chapters --start 2026-08-04 --ceiling-usd <n>` for all six topics; the two Step 2 topics are skipped. Expected output: four new run ids, six pinned.
3. The operator runs `assessments`, then `bundle`, then `render`, then `check`, each printing its result as in §5.7. Under B-ii the bundle stage pauses for the owner to renew the approval stamp.
4. The owner decides every finding `check` prints with `decide`. If a chapter would need a second `regenerate`, the owner strikes the sentence instead.
5. The operator re-runs `check` until it prints zero undecided findings and the banner is gone, then `render` once more and `check` again (the render rewrites the sidecar).
6. The owner reads the HTML once; the operator runs `signoff --owner "Oliver Rochford"`, then `status`, which prints AC1–AC10.

**Step 4, record.**
1. The operator writes the `docs/changes.md` entry for the cycle.
2. The operator updates `docs/WILEY_QUARTERLY_RUNBOOK.md`: steps 1–3 (forecasts, overlays, protocols) stay as runbook steps; steps 4–6 point at `scripts/wiley_quarterly_cycle.py`; new sections cover the stop-marker trap, the Q4 exception to check 6.1, the engine freeze, the source-check gate and the B-i/B-ii decision.
3. The operator ports to the canonical tree and commits there: the generator changes, `_state_sidecar_path`, the freeze module and its attachment, the `managed_topic_names` change, the script and its tests, plus the wileytest-only modules they import (`forecast_source_manifest.py`, `topic_report_review.py`, `topic_report_html.py`, `wiley_processing_stop.py`, `topic_report_monitoring_schedule.py`, `app/sourcecheck/`, `app/sourcecheck_host.py`, the `srcchk_*` migrations), so the next clone has them.
4. The operator replaces the 8 Nov engine notes in memory (`project_wiley_report_monitoring_planner_too_big.md`) with a note pointing at this spec.

**Verification.**
- After Step 1: a `POST` to `/api/topic-reports/engine/<any id>/approve-section` returns 403; `GET /api/topic-reports/engine/ef556b0d-70f9-49c3-812a-3330d8c00acd/download.docx` with the operator's browser session cookie returns 200 and a DOCX body; `python -c "from app.services.topic_report_monitoring_schedule import managed_topic_names"` returns an empty set with the flag off; the journal shows "Forecast tracker auto-run disabled"; the §7 import check passes from the production tree; `pytest tests/test_wiley_quarterly_cycle.py` passes in the working copy.
- After Step 2: §10 holds the measured chapter cost, the R9 baseline count and the Q3 inventory.
- After Step 3: `status` prints AC1–AC6 and AC9 as pass with the evidence (run ids, assessment ids, sidecar path, event rows, spend) and the owner's attestation for AC7, AC8 and AC10.

**Rollback.**
- To unfreeze the engine, the operator sets `TOPIC_REPORT_MONITORING_WORKER_ENABLED=1`, reloads and restarts.
- To revert code, the operator checks out the first commit of `q4-cycle` in the working copy and `rsync`s the same four directories back to the production tree, keeping two things: the tracker sync (the old tracker would assess the chapter runs once `FORECAST_TRACKER_AUTO_RUN` is turned back on) and the sidecar path change (the `data/` sidecars would otherwise be invisible).
- To restore deleted runs: `pg_restore -h localhost -U $DB_USER -d $DB_NAME --data-only data/backups/pre_q4_cycle_<date>.dump`.
- To remove chapter runs instead, the operator uses the Step 0.4 SQL with the chapter run ids.
- If the cycle fails, the 31 Oct export (with banner) and the two accepted single-topic sections remain the deliverables.

---

## Appendix A. Root cause analysis: why the engine route failed

Entries with a path or a count are evidenced; the rest are the author's reading of the record and are marked (inferred).

- **RC1. The October goal changed from a report to an engine (inferred).** The owner and Codex set the goal as "an engine that cannot publish an unsupported sentence". Each control Codex added can stop a run: a request, once issued, cannot change ("frozen"); every spend needs an owner approval ("grant"); each stage makes one model call with no retry; every output unit gets an AI review; automatic repairs are capped at zero; a job is capped at one topic and at $75 or 3,000 requests. A stopped run satisfied every control, and no control or person tracked whether a report had been produced.
- **RC2. One call per stage, no retry, against probabilistic models.** On 8 Nov, 3 of about 45 model calls returned placeholder output (one unit of eight, or "x" values) and one dropped the leading zero from four passage ids. Every engine run since 31 Oct needed at least one manual intervention; the 8 Nov run for one topic needed eleven (filter refusal, two stub batches, a duplicate-dispatch guard, a lost worker lease, a sample cap, four validator rules absent from the prompt, a repair that failed its own checks).
- **RC3. Reviews re-read the whole evidence base.** Plan and section reviews send about 190k tokens of evidence per batch of eight units, 30–40 batches per topic: three quarters of the $40–45 actual spend per topic (the engine's ledger books about 2.8× that; Appendix B). The engine's prompt asked the review model to verify quotes for theme units that carry none by schema, and it rejected 35 of 47 plan units for "nothing to check".
- **RC4. Validators stricter than the prompts.** Rules enforced on the reply but absent from schema and prompt: at most two sources per outlook; a verbatim quote for every cited source in every review row; zero-padded passage ids; scenario updates may cite only sources assigned to that scenario; review assertions must be substrings of the unit text. Each cost a paid call to discover.
- **RC5. Model choice without a filter test.** Opus 5 on Bedrock returns `content_filtered` for every request that carries the engine's two system notes; the notes alone trigger it ("Say hello" plus the two notes is filtered). Codex first hit it on 3 Nov on a screening batch and moved that stage to Kimi (Moonshot's model). On 8 Nov the author set the planner stage to Opus; Opus returned `content_filtered` on the 745k-token planning call.
- **RC6. Frozen contracts no later decision can change.** Repair limits (0 plan repairs, 0 section repairs), the $75 / 3,000-request sample cap (`topic_report_sample_limits.py`), the evidence window and the one-topic boundary are frozen into the job and its grants; guards compare the live definition to the frozen copy. Raising any of them needed a code change plus an owner receipt (a signed approval record the engine requires before it will spend again).
- **RC7. The agent route was not made repeatable, and the 8 Nov run started without an inventory of existing outputs.** The 27–28 Oct agent route produced all six sections in two days as scripts around interactive agents reading hand-written `.md` files (`work/q4_topics/`), with the window hard-coded to 4 Aug–17 Oct 2026 and a layout that differs from Q3. The owner did not adopt the six as the Q4 report (inferred: the layout); he later accepted the Open Science section on its own after the 30 Oct re-run. On 8 Nov the author ran the engine for a day without first checking that those sections, the Q3 cycle and the 31 Oct export existed.
- **RC8. The quarterly cycle stalled in October and nothing restarted it.** The Q4 forecast of record is the 21 Sep runs; they saved scenarios only, not article order, so citations cannot be verified and the renderer adds the review banner. The owner stopped the weekly evidence job on 21 Oct at $18 with 2 of 6 stages done; the stop marker `runs/USER_STOP_20261021` still exists and blocks any Q4 bundle or re-run. Separately, twelve forecast runs made on 21 Oct during the recovery work (two per topic, never pinned) remain in the database and are what "newest run" selection would pick. The render cache in `/tmp`, which held the run pins (the sidecar file naming which run each chapter uses), is gone.
- **RC9. No record of the work.** `docs/changes.md` has no entry after 30 Oct; the engine phase (72 `work/` folders, 31 Oct–8 Nov) is undocumented; the engine is untracked in git with 34 `.bak-*` copies beside the live files.
- **RC10. The engine work retired the Q3 cycle's chapter generator.** `_rerun_future_horizons_for_topic`, which made the Q3 chapters (canonical `app/services/topic_report_service.py:640-891`), now raises unconditionally on wileytest (`topic_report_service.py:1363-1372`: "Fresh Topic Reports require a bounded, approved evidence packet"), and the Topic Reports "generate" button only re-renders stored runs (`"model_calls": 0`). The runbook's step 1 is therefore dead code. The engine was the only remaining path to new content (inferred).
- **RC11. wileytest's tracker module is behind the canonical tree.** `wiley_delivery_service._adopt_new_forecasts` imports `BUNDLE_CADENCES` and `adopt_new_forecasts_for_build` from `app/tasks/forecast_tracker_monitor.py`; both exist in the canonical tree (lines 89 and 724) but not in wileytest's live file. A quarterly bundle build on wileytest would fail at import today.

## Appendix B. Gotchas (found during the Q4 work)

Quarterly cycle
- "Topic Reports → generate" makes no model calls; it re-renders pinned or newest runs. The period label is a cache key and a cover title.
- Without the sidecar the renderer takes the newest run per topic, stray or not.
- Re-running forecasts mid-quarter replaces the forecast of record and desynchronises deck, bundle and tracker (15 Oct).
- The tracker auto-run fires 30 s after every restart and every 6 h; the evidence monitor runs every 300 s.
- Executive DOCX and Markdown need a `forecast_bundle_synthesis` row for the label; `ensure_bundle_synthesis` no longer generates one on demand.
- Check the Analysis Provenance table before deciding what a file contains.
- `runs/USER_STOP_20261021` blocks bundles and re-runs until removed.
- `append_review_notice` and `user_stop_active` hard-code "Q4 2026".
- Assessment windows for bundle topics come from the evidence protocols; a plain forecast-date-to-today assessment is refused.
- trafilatura is now installed in the wileytest venv; `SOURCE_CHECK_SPEC.md` §2 is stale on that point.

Engine (frozen)
- The ledger books 3× input and 2× output; $400 on the page is about $145 actual.
- An identical request is never re-sent without an owner receipt (`rejected_replies`, 8 Nov).
- The worker lease was 60 s with a 20 s heartbeat; composing nine review packets blocked the loop and the lease expired (now 300 s). A restart mid-stage leaves the stage in `provider_uncertain`.
- `prepare_continuation` did not carry `model_execution` or the draft-policy files (fixed 8 Nov).
- `topic_report_sample_limits.py` hard-codes per-job caps and the job id; its error message still quotes the old values.
- Tests must run from a tree without `runs/USER_STOP_*`; the marker fails 28 monitoring tests.
- Disabling the coordinator alone leaves monitoring-owned topics unscheduled (`managed_topic_names`).
- The Bedrock price table the engine's ledger reads expires 1 Dec 2026.

Models
- Opus 5 on Bedrock filters requests that carry the engine's system notes; test new notes with a $0.01 "Say hello" call first.
- Sonnet 5.5 supports only `thinking: adaptive`; `effort: max` can spend the whole output ceiling thinking; it rejects forced tool choice and `thinking: disabled`.
- Bedrock structured output rejects `minItems` > 1 and `prefixItems`; Sonnet returns placeholder output for small theme-only batches even when given the exact ids.
- Passage ids are `sNNpMMM`; models drop the leading zero.
- Detached runs need `AWS_MAX_ATTEMPTS=1` (service unit, not `.env`); the IAM user cannot invoke Opus.
- `gpt-5.4` is an alias to Bedrock Sonnet 4.5 with `thinking: disabled` and two fallbacks; code that branches on the alias name sends the wrong parameters.

Process
- Before any paid run: state what exists, the total cost to the deliverable, and the last route's cost. After two unexpected stops on one path, re-plan before spending again.

## Appendix C. Files touched

- On branch `q4-cycle` (working copy, then rsynced to the production tree): `app/services/topic_report_service.py` (generator restore with the §5.1 changes; `_state_sidecar_path`), `app/tasks/forecast_tracker_monitor.py` (canonical file plus the three wileytest-only insertions), `app/services/topic_report_monitoring_schedule.py` (empty set when frozen), `app/services/topic_report_freeze.py` (new; `engine_frozen`), `app/routes/topic_report_engine_routes.py` and `app/routes/topic_report_monitoring_routes.py` (dependency attached), `scripts/wiley_quarterly_cycle.py` (new), `tests/test_wiley_quarterly_cycle.py` (new), `docs/WILEY_QUARTERLY_RUNBOOK.md`, `docs/changes.md`; `git add` of the untracked modules listed in Step 0.1.
- wileytest service unit `Environment=` lines: `TOPIC_REPORT_MONITORING_WORKER_ENABLED=0`, `FORECAST_TRACKER_AUTO_RUN=0`, `WILEY_EVIDENCE_MONITOR_ENABLED=0` unless B-i, `WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0` if any topic lacks Q4 protocols, `WILEY_SKIP_PRECEDENCE=1` per the Step 0 decision.
- Canonical tree: source of the `forecast_tracker_monitor.py` sync and of the generator text; in Step 4.3 the operator ports the generator changes, the sidecar path, the freeze, the schedule change, the script, the tests and their wileytest-only dependencies back to it.
- Untracked on wileytest, content unchanged, added to git in Step 0: `app/sourcecheck/*`, `app/sourcecheck_host.py`, `app/services/forecast_source_manifest.py`, `app/services/topic_report_review.py`, `app/services/topic_report_html.py` (wileytest's extended copy; the Q3 re-render in Step 2.3 checks it still renders the ten sections), `app/services/wiley_processing_stop.py`, `alembic/versions/srcchk_*`.
- Reused unchanged and tracked: `app/services/wiley_evidence_window.py`, `app/services/report_lint.py`, `app/services/reference_check.py`, `app/services/report_corpus.py`, `app/services/wiley_delivery_service.py`, `app/services/wiley_bundle_supervisor.py`, `app/services/wiley_narrative_review.py`, `app/services/wiley_evidence_search.py`, `app/services/forecast_assessment_service.py`, `scripts/wiley_recover_and_assess.py`, `app/services/topic_report_docx.py`, `app/services/topic_report_pptx.py`.

## 12. Deviations recorded while building (9 Nov 2026)

- **`strike` edits the stored chapter run, not the renderers.** §5.5 said a render-time suppression list. Three renderers (HTML, DOCX, PPTX) read the run text in different places, so one stored-text edit with the original sentence kept in the `stripped` event's payload and in the cycle file is the smaller and auditable change. The chapter run is not a forecast of record.
- **Findings are addressed by id, not by `--topic --ref`.** `check` prints an eight-character id per finding (the claim hash prefix); `decide --id <id> --action ...`. One sentence can carry several `[n]`, so `--ref` was ambiguous.
- **The script keeps its own state file**, `data/topic_reports/cycle_<label>.json` (chapter runs, stage timestamps and costs, findings and decisions, struck sentences, source-check run ids, sign-off). `generate_topic_report` rewrites the sidecar on every render and keeps only `run_ids` and `review_findings`, so the sidecar cannot hold the cycle's record; the script re-merges `review_findings`, `struck_sentences` and `source_check_runs` into the sidecar after each render and check.
- **The tracker sync has four insertion points, not three**: the `_managed_monitoring_topics` function, the stop-marker early-returns in both tick functions, the `managed` subtraction in both, and `excluded_topics=managed` on the scheduled `deliver_bundle` call (wileytest's delivery service takes it; canonical's does not).
- **The stored route is not exempt from the fetch budget in the way §5.5 assumed.** With `Budget(fetches=0)` the stored body is read (free), the direct route is then refused for the budget, and liveness is `stored_only`; a stored body under 500 characters counts as `short` and leaves the sentence `unchecked`. The gate test uses bodies over 1,000 characters.
- **`.env` overrides the service unit** (`env_loader.py:25`, `override=True`), so the three flags are set in both; `FORECAST_TRACKER_AUTO_RUN` was `true` in `.env` and is now `0`.
- **pytest is now installed in the wileytest venv** (it was not; the tenant's tests had never been run with its own interpreter).
- **46 engine tests fail before and after the change** (`test_topic_report_update_engine.py` 32, `test_topic_report_monitoring_setup.py` 7, two others); they failed on the pre-change tree too and are not touched. The eight `test_topic_report_unified_workflow.py` failures the sidecar move caused are fixed by pointing that test's sidecar at its temp dir.
- **The forecast-of-record assessments predate the window binding.** The newest live assessment per topic is from 6 Oct 2026 (Attacks on Expertise: 2 Nov) and carries no `summary.window`, so `protocol_window_moved` returns None for every topic and the `assessments` stage skips them, which is the B-ii outcome. §5.3's "about 17 Oct" described the protocols (as of 20 Oct), not the assessments. The report's Evidence coverage paragraph must give the assessment dates, not the protocol date.
- **A recency quota was needed (AC2 failed on the first dry run).** Ranking the window by alignment alone gave 20% of each manifest from 18 Oct onward (8 of 40, 11 of 54). The generator now takes 40% of the sample first from articles published since `window_end − 22 days`, then the rest from the whole window; both figures are recorded in the run metadata.

## 13. Dry run measurements (Step 2, 9 Nov 2026)

| Item | Measured |
|---|---|
| Chapter run, per topic, first pass (no quota) | Patent Cliffs $0.19, Quantum Advantage $0.21; 262 s for both; 90 articles before the corpus screen, 40 and 54 after; Sonnet 4.5 answered both; cards written |
| Window spend split | about two thirds the chapter call, $0.08 humanizer, the rest the running service's own traffic |
| Gate (first pass) | 65 citations in 56 cited sentences (Patent Cliffs), 74 in 25 (Quantum Advantage); 7 and 3 undecided findings, all `unsupported` figures or names except one `unchecked`; 32 s, no model calls |
| Reference check | 94 manifest URLs: 60 ok, 30 blocked, 3 paywall, 1 dead |
| Q3 re-render from the delivered run ids | 17 s; ten sections per chapter, same names as the delivered Q3 report |
| Step 3 ceiling for `chapters` | 2 × $0.21 × 4 remaining topics ≈ $1.70; the stage prints a stop at `--ceiling-usd 3` |

## 14. Step 3 findings (9 Nov 2026, afternoon)

- **The B-ii "locked re-export" premise failed.** The saved Q4 brief cannot be rendered: `require_all_gates` refuses it with 115 listed errors, and the duplicate audit behind them has 376,922 undecided event pairs across 19,765 event rows for Q4 2026 (Attacks on Expertise 173,549; Open Science 70,774; U.S. Federal R&D 68,602; Quantum 44,505; Patent Cliffs 17,388; Scientific Publishing 2,104). They date from the 20–21 Oct evidence job, which was stopped mid-run. The build path's duplicate decider asks Jev once per pair: 51,192 calls on 20–21 Oct, 25,885 more in the 12 minutes before I stopped it on 9 Nov ($0.64). At that rate the remaining pairs are about 3 hours and $9 of Jev. The script's `bundle` stage now renders the saved brief (`from_saved=True`, the Deliverables panel's path) when no window moved, and the owner chooses whether to run the decider to the end, deliver the chapters first, or reuse the 21 Oct recovered deck (`work/codex_wiley_repair_20261021/Wiley_Q4_2026_quarterly_report_recovered.pptx`).
- **Six chapters written for $1.59** (first pass of two topics $0.40, second pass $0.41, four more $0.77; 47–57 articles each after the screen, 42–65% from 18 Oct onward). Ten sections per chapter in the render, same names as Q3.
- **The gate on the six chapters: 37 undecided findings** after the billion fix (15 `unchecked`: the cited page's stored body is missing or under 500 characters; 22 `unsupported`: a figure, name or date the matcher did not find in the stored body). Some `unsupported` are matcher limits a reader resolves at a glance ("$7 million" in the page title, "OMB" for Office of Management and Budget, "August 2026" from the page date). The spec's rule that `accept` is refused on `unsupported` forces a strike on those; whether to allow an owner's `accept --reason` after reading the source is the owner's call.

## 15. Decisions and state at 12:20, 9 Nov 2026

- **Accept rule changed by the owner ("check the sources", then "go").** `decide --action accept` on an `unsupported` finding now needs `--quote "<source line>"`; the quote goes into the `overridden` event's payload. I read the stored sources for all 22 `unsupported` findings: 15 had the figure or name in the cited page's title, summary line or short body (none of which the matcher reads), 2 were dates taken from the article's own date, 5 were real problems. Decided: 32 accepted (15 `unchecked` as "source body not stored or under 500 characters", 17 with the source line quoted), 5 struck (two "284 papers" sentences, a sum no source carries: the pages say 119, 165 and 56; "Canada, Europe, and Asia", no source mentions Asia; two Quantum Advantage sentences whose single cite covered half the sentence). Re-rendered; `check` finds 0 undecided, banner clear.
- **Status:** AC1 pass; AC2 fails on one topic, U.S. Federal R&D Pullback at 19% (9 of 48) recent after the corpus screen, the other five 41–65%; AC3 ten sections per chapter and 13–14 scenarios, same as Q3; AC4 pass (no assessment of a chapter run); AC5 pass; AC6 pass; AC8 pass ($0.89 in stage windows today plus $1.59 chapters earlier; the decider's Jev spend is separate); AC9 fails on five advisory lint findings: three figures that appear uncited in the executive-summary cards and a black-swan hypothetical (they are cited in the body: $300 billion and $65.2 billion to [35], 10,000 agents to [53]), and two false organisation hits on the word "PDFs"; AC7 and AC10 await the owner.
- **Delivered for the owner's read** by email (Resend id 01a1c006) at 12:14: the HTML and DOCX; PPTX on the server under `work/q4_cycle/Q4_2026__c4b7f4cb/`. Sign-off pending.
- **Front matter:** the duplicate decider (option 3) has been running detached since 12:00; 53,000 Jev calls and $1.30 by 12:20; the `bundle` stage renders the saved brief once it ends.
- **Two gate limits for the next cycle:** read the stored title and summary as well as the body; a figure found only on a short-body page should leave the sentence `unchecked`, not `unsupported`.
- **12:35: U.S. Federal R&D Pullback rewritten for recency** at the owner's request (`chapters --force --recent-share 0.7`, $0.29, 137 s): 36 articles after the screen, 31% from 18 Oct onward (was 19%). The recent pool for this topic is thin (72 qualifying articles since 18 Oct) and the corpus screen drops most of them. Its ten new findings were all supported by the cited pages (short bodies, the Globe's "MIT", the three 20 Sep articles' date) and accepted with quotes. Six chapter runs remain in the database; the superseded run was deleted. AC2 now passes on all six. The v2 HTML and DOCX went to the owner at 12:37 (Resend id 01a1c01c).

## 16. Front matter: second stop, re-plan (14:20, 9 Nov 2026)

- The duplicate decider ran 1 h 54 min (12:00–13:54): 376,922 open pairs → 151,280 recorded as distinct, 4,746 merged, 3,127 kept apart; 299,870 Jev calls in total today, $7.33 (the 26,000 from the stopped run included). Open duplicate pairs now 0.
- The saved brief still cannot be rendered. `require_all_gates` reads the brief's `evidence_run`, the 20–21 Oct evidence job: protocols done, embed_rejects done, extraction **failed** ("Interrupted at user request to preserve work and stop spending", 21 Oct 08:40), retrieval pending, judges and coverage never run. `_coverage_stage_gate` refuses any brief whose coverage stage is not `done`, and the merged rows from the decider left 51 scenario links undecided (`audit_merged_links`), which the `links` stage (Jev, running at 14:17, ~$1) clears.
- So the front matter needs the whole evidence job to the end (extraction with Kimi K2.5, retrieval, judges, coverage, then the window judge on Opus 5): that is B-i, the path the owner stopped on 21 Oct at $18 after two stages, with no complete cost figure. By the "two unexpected stops = re-plan" rule, no further spend on this path without the owner's decision.
- Options for the owner: (a) run the evidence job to the end and measure (unknown cost, tens of dollars at the 21 Oct rate; several hours); (b) deliver the six chapters now and reuse the 21 Oct recovered quarterly deck (`work/codex_wiley_repair_20261021/Wiley_Q4_2026_quarterly_report_recovered.pptx`) or the 17 Oct approved text as the front matter, rendered through a one-off path that bypasses the input gates for a saved, already-approved brief (a code change, flagged as such); (c) ship the chapters without front matter this quarter.

## 17. Review before acting: how the Q3 brief was built, and two ways to build the Q4 one the same way (14:50, 9 Nov 2026)

**What the 4 Aug build was.** Canonical commit `c5cd59fe` (4 Aug 2026, the day the Q3 bundle was built) has `wiley_bundle_supervisor.py` at 1,898 lines. Its pipeline: supervisor plan → briefing → recommendations → next_steps → events (extraction, non-fatal) → cross_topic → exec_summary → expert_commentary → humanize, then the reviewer and the render in `wiley_delivery_service.py` (`generate_bundle`, `generate_bundle_html/docx/markdown`, `deliver_bundle` all exist there). Inputs: the forecasts of record, each topic's latest assessment, the period's extracted events. No evidence job, no input gates, no duplicate decider, no link audit, no assessments-in-build, no narrative review, no publication freeze, no locks. Cost record: about $1.55 per attempt on gpt-5.4 (OpenAI), minutes per build.

**What today's build adds** (4,277 lines; every function below is new since 5 Aug): in front of the writers, `events → duplicate_decisions → assessments (in-build controller) → link_audit → input_gates`; after them, `save → narrative_review → narrative_gates → publication (freeze) → reviewer`; and `require_all_gates` on every export and download (seven call sites). All of it arrived with the 21 Oct "evidence repair" commit and the work after it. These are what refused the brief today.

**Route A: run the 4 Aug code as it was.** A git worktree of canonical at `c5cd59fe`, with today's `app/config/litellm_config.yaml` (the `gpt-5.4` alias now routes to Bedrock Sonnet 4.5; the OpenAI keys were removed on 6 Nov) and the wileytest `.env`, run from that tree against the live database. Checked: the two tables the August code writes (`forecast_bundle_synthesis`, `forecast_bundle_review`) gained only columns with defaults, so its writes still work; `list_extracted_events` keeps the August keyword signature; agent prompts and models come from the tenant's `data/auspex/agents/` (today: Sonnet 5.5 for the writers, Opus 5 for the reviewer), so the text is written by today's models with the August pipeline. Touches no production code. What it skips: everything added since 5 Aug, by construction. Risks: the August exports read the brief payload as August wrote it, so the Q4 brief row (locked keys, 51 MB of duplicate decisions in the payload) should be written under a fresh label or the row backed up first; the August renderer is the Q3 renderer, so the files match Q3 exactly. Estimated cost per build: $3–6 (the $1.55 of Q3, scaled for Sonnet 5.5 and Opus 5 prices); minutes.

**Route B: a "Q3 mode" switch in today's pipeline.** Existing switches cover two pieces (`WILEY_ASSESS_IN_BUILD=0`, `WILEY_SKIP_NARRATIVE_REVIEW=1`); new ones would be needed for `duplicate_decisions`, `link_audit`, `input_gates`, `publication`, and for `require_all_gates` at seven export sites. A change across a 4,277-line module and a 1,900-line service I have not read end to end, with the gated artefacts (publication snapshot, controller stamps) still expected by the render path. Higher risk of a third stop; leaves bypass switches in the live code.

**Recommendation: Route A**, as a dry run first: one build under a scratch period label, the three exports, today's source-check gate over the brief text (the same adapter as the chapters, no model calls), and the owner's read. Then the real build. Both of us see the output before anything is sent.

**Not decided here:** whether the brief should read the 6 Oct assessments as they are (B-ii) or wait for new ones. Route A reads whatever assessments exist, as Q3 did.
