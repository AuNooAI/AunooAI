# EGM Stage 6: Comprehension Test

Target: `/root/.claude/plans/witty-herding-breeze.md`. Reviewer: `egm:egm-comprehension` (isolated; read the plan and the runbook; checked named files and functions under wileytest). Date: 9 Nov 2026.

**Verdict:** a new engineer could not run this to completion from the document alone. Parts 1–2 read as history; 3.2 and 3.5 lean on institutional knowledge exactly where paid actions and DB changes happen. Four blockers are places where following the text literally produces the wrong artefact or none.

## Blocker

**B1. L89/L130: step 1 has no runnable entry point; the runbook's is retired.** `_run_three_horizons(topic, candidate, *, org_profile, model_name, pinned_articles, database, monitoring_setup)` (`wiley_candidate_pipeline.py:637`) takes a `candidate` dict of `article_uris`, has no window argument, and caps at `article_uris[:50]` (l.673) unless `pinned_articles` is given. Nothing says who selects the Q4 articles, the window SQL, the order of `filter_report_corpus`/`screen_corpus_relevance`, whether screened rows go in as `pinned_articles`, or which model/profile. The Topic Reports "re-run" path raises unconditionally (`topic_report_service.py:1363-1372`). The glue is NEW and unlisted. Question: exact article selection, model, and is this a new `scripts/` file?

**B2. 3.2 (L88–94) omits the overlay step.** Runbook step 2: every new forecast run needs an approved deck overlay or the assessment falls back to raw scenarios and the deck shows 13 instead of 5 (checks 6.3 and 6.5 fail). The word "overlay" is absent; 3.4 has no overlay line. Question: intentional, or missing with its own cost/time?

**B3. L91: `generate_bundle` "for Q4 2026" re-exports the locked bundle, not a new one.** Runbook 4a: the Q4 bundle is reviewed with every narrative key locked; generate on a fully locked bundle is re-export only. The spec never says to unlock, request revision, change the label, or clear `forecast_bundle_synthesis`/`forecast_bundle_review`. Actual signature: `generate_bundle(cadence, *, updates_only=False, when=None, progress_callback=None, from_saved=False, reviewed_report_period_label=None)` (`wiley_delivery_service.py:1107-1115`); no period-label argument. Question: unlock-and-rebuild or fresh label; how does it pick up the new assessments?

**B4. L92/L113: "pinned to the step-1 runs (sidecar `run_ids`)" and "pin explicitly" name no mechanism.** The sidecar is written by the build from whatever runs it resolved (`topic_report_service.py:1552-1559`, "newest run per topic"); no route or UI accepts `run_ids` for a legacy report. "Pin explicitly" is hand-editing JSON under `/tmp/topic_report_render_cache_wileytest/`, deleting strays, or a code change. Question: which, and does the next generate overwrite the sidecar (l.752 "re-pinned by the next build")?

**B5. L125: `scripts/report_source_check.py <label>` has unspecified inputs, outputs and citation grammar.** Where the rendered HTML comes from; whether `<label>` is "Q4 2026" or the cache key `Q4_2026__<hash>` (`topic_report_service.py:1839`); where the JSON is written; which column is the stored body; the `decision` values and who sets them. HTML citations are `<a class="cite" href="#ref-{topic_idx}-{n}">[n]</a>` plus `[Q3:n]` (`topic_report_html.py:211-214, 733`): `[n]` is per topic and `[Q3:n]` must be excluded; no per-topic resolution rule is stated.

**B6. L124: the `(text, sources)` wrapper hides the design.** `check_document(doc, *, host)` (`runner.py:135`) needs a `Document(caller, document_ref, site, citations=[Citation(...)], policy, budget)` and a `Host` with `lookup_article`, `stored_text`, `store()`, `reserve`, `fetchers`, `setting` (`host.py:30-38`), persists runs and respects a fetch budget. Not stated: which Host (production or `FakeHost`), which policy, persistence, whether network fetches are allowed. "A few pure text checks" is not enumerated beyond `Passage`, `Datapoints`, `qualifier_conflicts`.

## Major

- **M1. L126:** the banner condition is not in `append_review_notice` (it only renders findings, `topic_report_review.py:14-50`); the heuristic is in `source_order_findings` (l.5) and `report_lint.py:201`, reading `_citation_order_status` set at `topic_report_pptx.py:2498` from `has_recorded_source_order(raw)` (`forecast_source_manifest.py:53-55`). The two-mode rule (old heuristic vs file rule) is not spelled out.
- **M2. L110/L97:** "saves the article order and summaries" is never made concrete; the criterion is `raw_output.metadata.citation_order_version == 1` (set at `wiley_candidate_pipeline.py:770`, manifest at 771). "Summaries" names no field.
- **M3. L118:** `managed_topic_names(store, worker_scope)` reads store state only (`topic_report_monitoring_schedule.py:98-114`); the only disable signal is the env var read in `topic_report_monitoring_monitor.py:80`. The spec does not say to read it in the schedule module.
- **M4. L119:** "the spend/mutation POSTs" is not a list: 24 engine + 17 monitoring POSTs, several mutations without spend (`acceptance`, `approve-section`, `artifact-review`, `cancel`). Which survive?
- **M5. L120:** `ContinuationControls` is in `MonitoringWorkflow.tsx:566`, not `MonitoringWorkspace.tsx`; the default view there is `'report'` (l.16), so hiding it leaves the default pointing at nothing. No document describes a "wileytest ui-next build base".
- **M6. L140:** `tests/test_report_renderer_contracts.py` exists only in bugfixing; the step-2 files exist only in wileytest (untracked). Neither tree can run the command as written; the "dry run on bugfixing" needs copied files, unstated.
- **M7. L89 vs L130 vs L97:** Open Science is contradictory; an engine chapter has no `future_horizons_runs` row, so L97 and L100 cannot hold for it; the reviewed-sections path (`prepare_mixed_report_state`, `topic_report_service.py:180`) needs a `report_id` not given.
- **M8. L97:** "within 48 hours of the run date" is circular unless "run date" is the cycle's execution day.
- **M9. L131:** regenerating a chapter is a new forecast run: new pin, overlay (B2), assessment (auto-run fires 30 s after a restart and every 6 h), and the 15 Oct desync trap. No re-entry procedure.
- **M10. L94/L125:** "decision" and "sign-off" have no schema or location; no sign-off field exists in `topic_report_service.py`.
- **M11. L113:** eight-character run-id prefixes; table and SQL not named (runbook l.320-333 has the recipe, unreferenced).
- **M12. L139:** the record id is truncated; the full id is only in `work/step_models_20261108/section_approval_ef556b0d.json`.
- **M13. L93:** `screen_corpus_relevance` is async and model-backed (`report_corpus.py:465`); 3.4 lists no screening cost.

## Nit

- L83 says "six chapters (…)" then lists ten section names; six are topics, the list is the per-chapter set.
- L7 vs L100: the banner is `REVIEW COPY — SOURCE CHECKS UNRESOLVED` (`topic_report_review.py:17`); the doc uses two partial names.
- L73: `runs/USER_STOP_<date>` suggests any date; the code checks the literal `runs/USER_STOP_20261021` in three places (`wiley_processing_stop.py:11`, `topic_report_monitoring.py:85`, `topic_report_update_service.py:163`).
- L93: runbook step 6 is five hand checks; lint and reference check are step 5.
- L105: "$1.10 for six" vs runbook "$1.08 for seven".
- L114: `data/topic_report_*` matches nothing on wileytest; `tar` would fail.
- L121: `--check` only; the runbook says `--check` then without it.
- L139, L141: name the log line and the sidecar key (`review_findings`).
- L135: memory-note location not given. L127: no fixture sentences. L138: "quiet window" undefined.

## Terms used before or without definition

bundle (L5; partly at L91), Topic Reports renderer/panel (L5), banner (L7), Codex (L7), one-shot stages / grants / continuations / ledgers / worker leases / owner receipt (L7, L18, L33), Kimi / Opus 5 / Sonnet 5.5 / Bedrock (L30, L49-50), forecast of record (L39), pins/pinned (L39), sidecar (L68; schema not given), label / period label (L67; two forms, neither defined), agent route / agent-stages runner (L27, L36), Jev (L90), reviewed-sections path (L130), re-run box (L92; retired), wileytest / bugfixing (L116, L138), the 21 Oct fix (L110), Aug review spot-check items (L140), Q3 layout / section set (L83), overlay (absent; required).

## Steps whose inputs or outputs are not named

3.2 step 1 (article set, window SQL, run-id storage, model); step 3 (period passing, state of the locked bundle); step 4 (how `run_ids` are set); step 5 (HTML location, findings location/format, body column); step 6 (sign-off key and writer); 3.5 step 0 bullet 4 ("mark", "pin explicitly"); 3.5 step 2 bullet 1 (`sources` type, Host, policy); 3.5 step 3 (re-entry after a chapter regeneration); 3.6 L140 (which tree runs pytest).
