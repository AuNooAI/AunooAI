# Goldfish Annotated Review Report

Status: resolved (auto accept, 9 Nov 2026) — all PROPOSE FIX items applied to the spec; two CONTEST sub-items (T-M13 generalisation replaced by the two observed counts; "gotchas" kept) bypassed.

**Target:** `/root/.claude/plans/witty-herding-breeze.md` (lines 1–106; Stage 7 findings from `critic_report.md`)

Resolver context used: the code the critics cite, plus the git-tracked version of `topic_report_service.py` at HEAD (the 3 Aug Q3 generator), which the critics did not read.

## The one fact that changes several findings

The Q3 chapters were made by `_rerun_future_horizons_for_topic` (git HEAD, `topic_report_service.py:588-700`): one Three Horizons call per topic over the topic's articles (`topic_alignment_score > 0.7`, 90–180 articles by model context), through `filter_report_corpus` + `screen_corpus_relevance`, using `_build_topic_report_prompt`, then `_humanize_report_prose`, saved as a `future_horizons_runs` row with `analysis_type: topic_report_rerun`, followed by `generate_executive_summary_for_run` for the cards. Codex replaced that function body on wileytest with an unconditional `raise` ("Fresh Topic Reports require a bounded, approved evidence packet", current line 1363–1372). The function, the prompt builder (line 929), the humanizer (line 1277) and the exec-summary generator (line 1121) are all still present. `has_recorded_source_order` already accepts `analysis_type == 'topic_report_rerun'`, and `_run_three_horizons` writes `citation_order_version: 1`.

So "the Q3 approach" is a restore of one function with two additions (a publication-date window; a marker so the tracker and the bundle ignore chapter runs), not a new driver around `_run_three_horizons`, and the overlay/assessment steps apply only to the forecast of record (the 21 Sep runs), not to chapter runs. That resolves D-B1, D-B2, D-B3 and D-M6 together, as set out below.

## Prioritized Findings & AI Suggestions

### [Issue 1] [`egm-design` B1, B2, B3, M6, M9] - Severity: High
*   **Affected Scope:** lines 85–94, 97, 104–105 (3.2 Approach, 3.3, 3.4)
*   **Discrepancy Description:** Overlay step missing; same-day assessments have an empty live window and the bundle keeps the 21 Sep runs; `_run_three_horizons` makes scenario-only runs with no executive-summary cards; the corpus window and 50-article cap are not what the spec says; no retry policy on the forecast call.
*   **Rationale:** verified in code by the critic.
*   ***AI Suggestion:*** PROPOSE FIX (with a different remedy from the critic's for B1/B2)
*   ***Justification:*** The critic assumed chapter runs must enter the forecast-of-record machinery (overlays, assessments, adoption). In the Q3 cycle they did not: chapter runs were `topic_report_rerun` rows made at report time and rendered directly; the tracked forecasts (then the Aug runs, now the 21 Sep runs) kept their overlays and assessments. The missing piece is that nothing today stops the tracker (`forecast_tracker_monitor.py:237-260`, `SELECT DISTINCT ON (topic) ... ORDER BY created_at DESC`) or the bundle's `adopt_new_forecasts_for_build` from picking a chapter run as "newest". That is the 15 Oct trap, and it is a two-line filter on `raw_output->'metadata'->>'analysis_type'`.
*   ***Proposed Edit:***
    *   3.2 becomes two tracks: **A. Chapters** — restore `_rerun_future_horizons_for_topic` from git HEAD into wileytest with (i) a `publication_date BETWEEN :start AND :end` window (4 Aug 2026 to report date) instead of the unbounded alignment query, (ii) the existing `filter_report_corpus` + `screen_corpus_relevance`, (iii) `analysis_type: topic_report_chapter`, then `generate_executive_summary_for_run`; retry policy: one retry on non-JSON/zero scenarios, then stop. **B. Forecast of record** — the 21 Sep runs stay; refresh their assessments over the full live window (runbook step 3); overlays unchanged.
    *   NEW guard (both callers): the tracker's run query and `adopt_new_forecasts_for_build` exclude `analysis_type IN ('topic_report_chapter','topic_report_rerun')`.
    *   3.3 gains: "each chapter run has `analysis_type = topic_report_chapter`, `citation_order_version = 1`, an exec-summary cache row, and ≥ N articles (state N from the Q3 runs' `articles_analyzed`)"; "no assessment row exists for any chapter run"; "the bundle log shows `kept the forecast of record` for all six topics".
    *   Files touched gains `topic_report_service.py` (restore + window + marker), `forecast_tracker_monitor.py` (filter), and the adoption helper.

### [Issue 2] [`egm-design` B4] - Severity: High
*   **Affected Scope:** line 91 (3.2 step 3), 105
*   **Discrepancy Description:** The Q4 bundle is fully locked; `generate_bundle` re-exports 8–17 Oct text.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Justification:*** Runbook 4a confirms it.
*   ***Proposed Edit:*** step 3 = unlock the five bundle keys and the three topic keys on all six topics; `generate_bundle("quarterly", updates_only=True)`; `review_and_repair("quarterly","Q4 2026", max_rounds=2)`; lock; renew the approval stamp; `invalidate_render_cache`. Verification: log lines `adopted`/`kept the forecast of record` and the diff of deck text against the last sent deck (runbook 4a point 5).

### [Issue 3] [`egm-design` B5, N1, N4; `egm-style` M9, N2, N15] - Severity: High
*   **Affected Scope:** lines 18, 90, 101, 104–105
*   **Discrepancy Description:** Cost figures rest on a failed bundle attempt and a retired path; Bright Data and fetches are outside the ledger; "source check free" is only true for tokens; `screen_corpus_relevance` cost omitted; "lint errors zero" is untestable; Jev arithmetic inconsistent.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Proposed Edit:*** replace 3.4 with a per-stage table (chapter run incl. screen and exec cards; assessments; bundle with all judges; render; source check fetches) each with "measured by": `llm_usage_log` query, Bright Data dashboard, wall clock. Mark every number "to be measured on the bugfixing dry run" until measured; keep $25 as the ceiling for the wileytest run only after the dry run reports under it. "Lint: no findings". Assessments: "two per run (Jev), about $0.12 per run, $0.75 for six".

### [Issue 4] [`egm-design` B6; `egm-structural` B1, B2, M1, M2, M3, M7, M8] - Severity: High
*   **Affected Scope:** whole document
*   **Discrepancy Description:** No Alternatives Considered, Risks & Mitigations, Dependencies, Rollout/Rollback sections; problem statement merged into Context; non-goals 60 lines from goals; Part 2 misplaced.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Proposed Edit:*** restructure Part 3 in the standard's order: 3.1 Problem statement; 3.2 Deliverable (goals, labelled); 3.3 Non-goals (from 3.7); 3.4 Proposed cycle (two tracks, from Issue 1); 3.5 Alternatives considered (engine as is; engine with retries and relaxed validators; the 27–28 Oct agent route made repeatable; hybrid with the engine's Open Science chapter; the Q3 cycle, chosen) each with cost, time, format fit and recurrence risk; 3.6 Dependencies (restored function, tracker/adoption filter, `app/sourcecheck` + `srcchk_*` migrations, Bedrock models and the price table expiring 1 Dec 2026, `AWS_MAX_ATTEMPTS` in the service unit); 3.7 Risks and mitigations (one line each: tracker auto-run → `FORECAST_TRACKER_AUTO_RUN` off during the cycle; stray runs → delete per runbook SQL; stop marker; bundle adoption; empty assessment window; `/tmp` sidecar loss; price table expiry; Opus filter if any stage is moved; one-shot call → one retry); 3.8 Acceptance criteria AC1–ACn; 3.9 Cost and time (Issue 3); 3.10 Rollout, steps and rollback (freeze reversible by the `.env` flag; snapshot branch; fallback deliverable = 31 Oct export with banner if the cycle fails inside the ceiling); 3.11 Verification citing AC labels. Part 2 moves to an appendix with only the Quarterly-cycle and Process items kept in the body as risks.

### [Issue 5] [`egm-design` M1, M2, M3, M7] - Severity: Medium
*   **Affected Scope:** lines 86, 92–94, 101, 131
*   **Discrepancy Description:** Pins/decisions/sign-off in `/tmp`; gate volume and decision kinds unspecified and "decided" is an accept-all loophole; regeneration loop unbounded; gate imports untracked and frozen-engine code.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Proposed Edit:*** persist the sidecar (pins, findings, decisions, sign-off) under `data/topic_reports/<label>/` and copy it into the changes entry; AC: "sidecar survives a restart". Gate: explicit `Budget(fetches=0)` on the wileytest run (stored bodies only; `customer_report_strict`), run first against the Q3 HTML and record the finding count; decision kinds `regenerate`, `strike`, `accept with reason`, and `accept` forbidden on an `unsupported` datapoint. Regeneration: at most one re-run per chapter; otherwise strike the sentence. `git add app/sourcecheck alembic/versions/srcchk_*` and the restored function before step 2; copy `qualifier_conflicts` and `citation_numbers` into the gate module so it imports nothing from the engine.

### [Issue 6] [`egm-design` M4; `egm-style` M11; `egm-comprehension` M7] - Severity: Medium
*   **Affected Scope:** lines 89, 97, 100, 130
*   **Discrepancy Description:** Open Science contradicts the acceptance criteria and uses the mixed-report path.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Proposed Edit:*** regenerate Open Science as a chapter run like the other five (one path, one provenance table); the accepted engine chapter stays available as a separate document and is named in Alternatives as the rejected hybrid.

### [Issue 7] [`egm-design` M5] - Severity: Medium
*   **Affected Scope:** lines 89–90
*   **Discrepancy Description:** The tracker auto-run races the cycle.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Proposed Edit:*** with the analysis_type filter (Issue 1) the auto-run cannot see chapter runs; additionally set `FORECAST_TRACKER_AUTO_RUN` off for the duration of the cycle and run step 3 (assessments) by hand; AC: "exactly one new live assessment per forecast-of-record run, none for chapter runs".

### [Issue 8] [`egm-design` M8; `egm-structural` M7] - Severity: Medium
*   **Affected Scope:** line 9 vs Part 3
*   **Discrepancy Description:** "Stop recurring" has no deliverable.
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Proposed Edit:*** add `scripts/wiley_quarterly_cycle.py` with idempotent stages (`chapters`, `assessments`, `bundle`, `render`, `check`, `status`), each printing its measured cost from `llm_usage_log`; goal: "Q1 2027 can be run from the script by someone other than the author"; the runbook's steps 1–6 point at it.

### [Issue 9] [`egm-structural` M4, M5, M6, N1–N7] - Severity: Low
*   **Affected Scope:** headings and numbering throughout
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Proposed Edit:*** one numbering scheme (unnumbered H2s, decimal H3s); Part 1 demoted to `## Background: why the engine route failed` with RC1–RC10 as compact entries (RC10 = "the engine work retired the Q3 cycle's chapter generator", with the two line references); metadata block under the title; headings without prose; blank line after every heading; acceptance criteria labelled; "Files touched" as an appendix.

### [Issue 10] [`egm-style` B1, B2, B3, M1–M18, N1–N17] - Severity: Low–Medium
*   **Affected Scope:** lines 1–106
*   ***AI Suggestion:*** PROPOSE FIX, with two exceptions below
*   ***Proposed Edit:*** apply the critic's rewrites: 3.1 as six topic chapters each with the bulleted Q3 section set; one banner name (`REVIEW COPY — SOURCE CHECKS UNRESOLVED`, then "the review banner"); line 7 split with one cost basis; define "actual spend" vs ledger at first use; name actors (owner, Codex, the author as operator); define bundle, Topic Reports renderer, forecast of record, pins, sidecar, label, Jev, agent route at first use; "report date" instead of "run date"; reconcile "two accepted sections" with "six sections" (window ended 17 Oct, layout differs); consistent "D Mon YYYY" dates; remove flourishes and fragments listed in the critic report.
*   ***CONTEST (T-M13):*** "a run fails almost every time" — the observed record is: every engine run since 31 Oct needed at least one manual intervention; the 8 Nov run needed eleven. I will state those two facts instead of the generalisation, which is the critic's own remedy; recorded here because the counts are from the session log, not a document the reviewer could see.
*   ***CONTEST (T-N17):*** "gotchas" stays as a word; it is the owner's term.

### [Issue 11] [`egm-design` N3, N5, N6] - Severity: Low
*   ***AI Suggestion:*** PROPOSE FIX
*   ***Proposed Edit:*** note that `append_review_notice` hard-codes 'Q4 2026' in the PPTX banner (fix in the cycle script's render stage or parametrise); state as fact that `_run_three_horizons` and the restored generator write `citation_order_version: 1` (drop the "first code fix" branch); note trafilatura is now installed (SOURCE_CHECK_SPEC §2 stale).

## Summary
10 findings groups PROPOSE FIX, 2 sub-items CONTEST. The fixes amount to a restructure of Part 3 and a changed approach for the chapter step (restore the Q3 generator rather than drive `_run_three_horizons`), plus the filter that keeps chapter runs out of the tracker and the bundle.

---

## Second resolution (after the Stage 7 re-audit; applied 9 Nov 2026, "resolve findings with agent")

All second-pass PROPOSE FIX items were applied to the spec. Facts checked first: the 3 Aug, 21 Sep and 21 Oct `future_horizons_runs` rows carry no `analysis_type` key at all (query on the wileytest DB), so the guard excludes only `topic_report_chapter` with a `COALESCE`; there are twelve 21 Oct runs (two per topic), not six; `latest_protocols` lives in `wiley_evidence_search.py:1653`; the git-HEAD generator branches on `startswith("gpt-5")` with a 16k/8k ceiling split and writes `analysis_type: topic_report_rerun` without a manifest.

Applied: Track B rewritten around the protocol-bound assessment window with an owner decision B-i/B-ii at Step 0 (D-B1); exact predicate and the five call sites behind one helper (D-B2, D-M1); sidecar read/write, decision-filtered `source_order_findings`, AC6 with the cache deleted (D-B3); the six generator changes incl. manifest, model_resolved, 16k ceiling, checked exec cards (D-M4, D-M6); month-stratified sample and AC2 (D-M3); runbook-4a "section rewritten" order, no duplicate `review_and_repair`, precedence-judge choice and AC8 scoped to the gate (D-M2, T-B3); both background-job flags before the restart (D-M8); label-derived window, banner and stop marker (D-M5); AC3 section inventory and the Q3 label re-render (D-M7); deliverable list labelled and Context pointing at it (T-B1); 90-article floor (T-B2); costs given once (T-M1); four weeks (T-M2); Open Science timeline reconciled and inferences marked (T-M3–M5); terms defined (T-M6–M8, M17); Track B agent named (T-M9); Check paragraph split (T-M10); garden path fixed (T-M11); "frozen" vs "pins" (T-M12); stub rate quantified (T-M13); RC8 relation stated (T-M14); RCA to Appendix A, Problem statement inside the spec, `## Spec` wrapper dropped, §5 sub-headings, Goals heading, ids for risks and alternatives, ACs cite risks (S-M1–M4, S-N3–N6).

Not applied: none contested in this round. Residual nits (wording) left for the author's final pass.

---

## Stage 8 resolution (auto accept, 9 Nov 2026)

Applied to the spec: working tree is the Step 0 wileytest branch, canonical only for the tracker sync (B1); guard reduced to the marker plus a tick-query filter, with the existing `_refuse_new_forecast_in_tick` and `adoption_plan` refusals named as the primary mitigation and AC4 rewritten (M1, N5); the two-track split declared Q4-only with Q1 2027 returning to one run per topic (M2); bundle and assessment stages routed by `protocol_window_moved` with the B-ii default a locked re-export (M3); `window_clause()`/`parse_day()` for the article window (M4); explicit `--start` recorded in metadata (M5); G2 and AC10 scoped to the report half of the cycle (M6); `_state_sidecar_path` moved to `data/topic_reports/` with no dual write (M7); pins via the `run_ids` parameter only (N1); regex inline, `qualifier_conflicts` copied (N2); sidecar named the single decision store (N3); mechanics trimmed (N4); R12 dropped to Appendix B (N6); why the Q3-era marker is not reused (N7). Nothing contested.

---

## Third resolution (Stage 8 Intermediate Zoom Out; applied 9 Nov 2026 under the owner's standing "auto accept")

Applied: no marker-based filter anywhere (the canonical tick refusal and `adoption_plan` are the guard; the marker stays as provenance only); Q4's two-track exception to runbook check 6.1 and its consequences for the chapters stated in §5 and R7; `assessments`/`bundle` keyed on `protocol_window_moved` (already present) kept; `generate_topic_report` unchanged (pins read from the sidecar), `invalidate_render_cache` first; `_state_sidecar_path` one-line move, no key-preservation or decision filter; decisions and sign-off as `source_check_events` rows via `runner.record_event`; `review_findings` holds only undecided findings; `wiley_processing_stop.py` change dropped (already inert for other labels); stratification only if AC2 fails on the dry run; cost query reuse cited. Not applied: none contested.

---

## Fourth resolution (Stage 9 Implementation Readiness; applied 9 Nov 2026 under the owner's standing "auto accept")

Applied, all nine blockers and the majors: §11 rewritten as numbered imperative steps with actor, command and expected output; working copy `/home/orochford/tenants/wileytest.aunoo.ai.q4` on branch `q4-cycle`, `git add` before the first commit, `rsync` of `app/ scripts/ tests/ alembic/` into the production tree and a `git diff --stat` check; flags set and service restarted before the stop marker is removed (new R16); generator source corrected to canonical lines 640–891 (not 588–700, not the `.bak`), new signature with `window_start`/`window_end`, direct call from the `chapters` stage, query written out, 12,000→16,000 `max_tokens`, `model_resolved = response.model` with the Bedrock Sonnet 4.5 id, `None` from the exec-summary function treated as failure, under-90 rows fails with the count; R9 baseline from the two dry-run chapters (Q3 runs have no manifest); Q3 re-render via `render --pins` from the Q3 Analysis Provenance ids; `_state_sidecar_path` creates `data/topic_reports/`; `decide` and `signoff` sub-commands with `strike` as render-time suppression, the `source_check_events` kind mapping (`stripped | overridden | superseded`, `approved` per chapter run), `MonolithHost`, `Document` fields and `deadline_s=600`; freeze dependency on `topic_report_engine_routes.router` and `topic_report_monitoring_routes.router` only, in a new `topic_report_freeze.py`, sharing the worker's flag test; tracker sync as three insertion points with an import check; `assess_pair_for_wiley` placed in `forecast_assessment_service.py`, full `assess` command, period lock noted; cost query from canonical `_llm_cost_since` without the `use_case` filter, `--ceiling-usd`; dump of eight tables with `pg_dump -Fc`, deletion by date plus id prefix with a count check; dry-run topics named (Patent Cliffs, Quantum Advantage) and kept; test list extended to the sixteen cases; `status` split into computed and owner-attested ACs; rollback keeps the tracker sync and the sidecar path; Appendix C rewritten with repository paths and no "filter"; banner label change deferred to Q1 2027. Not applied: none contested.
