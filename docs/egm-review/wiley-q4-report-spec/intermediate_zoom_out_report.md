# EGM Stage 8: Intermediate Zoom Out Review

Target: `/root/.claude/plans/witty-herding-breeze.md` as revised after Stages 5 and 7 (272 lines). Reviewer: `egm:egm-zoom-out` (isolated; read both standards, the Stage 5 and 7 reports, the runbook, the git-HEAD generator in `topic_report_service.py.bak-minialias:576-841`, and the canonical tracker, delivery service, renderer, review module, stop module and `app/sourcecheck/{runner,store}.py`). Date: 9 Nov 2026.

**Overall:** the chosen route (restored Q3 generator, model-free gate, one cycle script) is still the right and cheapest one, and every Stage 5 finding has been acted on. But the Stage 7 fixes added a layer the codebase already provides: the canonical tracker and bundle already refuse to adopt or assess a newer run on a bundle topic, the renderer already reads pins from the sidecar, and the source-check store already records human decisions. The marker-plus-guard design is also a dead-end for the next quarter (G2).

## Blocker

**B1. The `topic_report_chapter` marker and the §5.2 guard make the cycle non-repeatable for Q1 2027.** Lines 61, 69, 76–84, 111, 141, 160. In a normal quarter there is one run set per topic: the forecast made at quarter start is assessed, bundled, overlaid and rendered as the chapters; runbook check 6.1 requires the topic report's pins to equal the bundle's assessment run ids. Line 61's "the same split the Q3 cycle used" is false; Q3 was single-track. Two tracks is a Q4-only workaround forced by the 21 Sep runs already having protocols and a reviewed bundle. With the marker and guard hard-wired, Q1 2027 chapter runs can never become the forecast of record (`adoption_plan`, canonical 650–655; `adopt_new_forecasts_for_build`, 724–757), so the Q1 bundle stays on the 21 Sep forecasts or the operator makes a second unmarked run per topic (the 15 Oct desync class). **Remedy:** drop the marker and the guard. Make "forecast of record or not" a stage decision: `chapters --no-adopt` for Q4 (runs stay unadopted; existing refusal code keeps the record), plain `chapters` for Q1 2027 (normal runbook steps 1–4). State that Q4 breaks runbook check 6.1 on purpose and Q1 2027 restores it.

## Major

**M1. The five-call-site guard duplicates refusals the canonical code already makes.** `adoption_plan` raises `AdoptionRefused` when the period's protocols were built for another forecast (canonical 638–646); `adopt_new_forecasts_for_build` files it under `kept`; `_adopt_new_forecasts` logs `kept the forecast of record` (`wiley_delivery_service.py:246-247`); `WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0` exists as a switch. `_refuse_new_forecast_in_tick` (canonical 536–554, called at 357–359) keeps assessing the run of record when a newer run exists on a bundle topic, at the cost of one ERROR line per topic per tick. The other three readers are manual UI paths or already pinned. **Remedy:** delete §5.2, the helper, its call sites and the predicate test; keep the tracker sync, `FORECAST_TRACKER_AUTO_RUN` off during the cycle, and the pins.

**M2. Track B spends under B-ii for no new evidence.** Lines 88–95, 139–140, 160, 175–177, 203. Under B-ii the protocol window does not move, so re-assessing re-scores the same articles, and new assessment rows make `_stale_prose_targets` rewrite the 17 Oct reviewed text once the keys are unlocked. Runbook 4a's "nothing changed" case is a 95-second locked re-export. **Remedy:** `assessments` runs only when `summary.window.as_of < protocol as_of` (`protocol_window_moved`, canonical 760–783); `bundle` is a locked re-export plus approval renewal unless `assessments` wrote a row. Under B-i both run as written.

**M3. Sidecar persistence is over-built.** `_state_sidecar_path` is one function (`topic_report_service.py:796-803`) that every reader and writer uses, including lint and reference check (1569–1572, 1596–1604); the render path round-trips `review_findings` (1528, 1539, 1559); `app.sourcecheck.runner.record_event` writes human decisions to the append-only `source_check_events` table (`runner.py:282-286`, `store.py:117-128`; kinds `approved | stripped | overridden`). **Remedy:** point `_state_sidecar_path` at `data/topic_reports/` (one line; copy the existing sidecar once); the gate writes only undecided findings into `review_findings`; decisions and the sign-off are `source_check_events` rows. Drops four code changes.

**M4. `generate_topic_report(run_ids=...)` is proposed as new; the function already reads pins** from `_read_state_sidecar(period_label)["run_ids"]` (1528–1529). **Remedy:** `invalidate_render_cache(label)`, write the sidecar, call it unchanged.

**M5. The consequences of two tracks for the chapters are not stated.** Chapter runs have no assessment, so Briefing / Recommendations / Next Steps render from the forecast's own fields (`topic_report_pptx.py:2468-2482`) with no scenario verdicts, and the front matter is written on the 21 Sep scenario titles while the chapters contain new ones. **Remedy:** one paragraph in §5 and a line in R7.

## Nit

- N1. "Window derived from the period label" is not derivable; use a `--since` argument defaulting to the previous period's sign-off date, recorded in `metadata`.
- N2. `user_stop_active` already returns `False` for any label other than `Q4 2026` (`wiley_processing_stop.py:8-9`); drop that change, keep only the banner-label fix.
- N3. Month-stratified sampling before the dry run shows clustering: bound the query by window first; stratify only if the two-topic dry run fails AC2.
- N4. `citation_numbers` is one line; `qualifier_conflicts` sits beside `sourcecheck_frozen` in `topic_report_plan_evidence.py`, which already builds the stored-body `Capture` the gate needs. `git add` that one module or copy both helpers; say which.
- N5. Cost query reuse: `scripts/ai_spend_alert.py:41-44` (SUM by window) and `wiley_recover_and_assess.py:424-428` (ledger install).
- N6. Deleting the twelve 21 Oct runs is the runbook's own remedy and the only "newest run" cleanup left once the guard is dropped.

## Stage 5 findings: status

All resolved: the retired chapter generator is named and restored; the gate feeds `check_document`; Open Science is regenerated; the freeze is router-level; RC10/RC11 added; one cycle script. Partly: decisions still go to a sidecar merge instead of `source_check_events` (M3). New since Stage 5 and not needed: the chapter-run marker and five-site guard (B1, M1), unconditional Track B spend (M2), sidecar dual-write/fallback/merge and decision filter (M3), the `run_ids` parameter (M4), label-derived window and stop-marker names (N1, N2), stratified sampling (N3). The B-i/B-ii decision is a genuine owner choice and stays.

## What is sound and should stay
ALT5; the restored generator with the manifest, model-branch, retry and exec-card changes; the model-free gate at `Budget(fetches=0)` reading per-sentence results; the router-level freeze; both background-job flags off before the restart; commit-to-branch before code changes; the dry run before the wileytest run; the owner's single read as the release gate; one cycle script with idempotent stages.
