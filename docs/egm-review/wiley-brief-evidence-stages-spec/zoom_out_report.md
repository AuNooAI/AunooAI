# EGM Stage 5: Initial Zoom Out Review

Target: `spec.md` in this folder (134 lines, 9 Nov 2026). Reviewer: `egm:egm-zoom-out` (isolated; read the companion Q4 spec, the runbook, the evidence pipeline modules, the gates, the supervisor, the delivery service and the three scripts). Date: 9 Nov 2026, 15:20.

**Verdict: not ready.** Well-researched and honest about its unknowns, but it builds a per-topic orchestrator and a new state model to solve what is a release-policy decision plus flags that already exist, and it buries the one decision that matters (render topics whose evidence stages have not run, or not) in a sub-section.

## Blocker

**B1. Two independent decisions treated as one design; the larger one is not needed for the stated problem.** `run_evidence_job` already keeps every finished stage and resumes at the first unfinished one; what makes a stop "leave nothing" is the release policy alone (`_coverage_stage_gate`, `bundle_state_from` "blocked when any scenario is blocked, missing or stale"). The cost controls already exist: `--stages` one at a time with resume, `--estimate --topics T`, `--confirm-budget` (a hard cap that fails the running stage), the per-topic period lock. The alternatives table omits the minimal route: keep the job, run it stage by stage with a confirmed budget per stage, change only the release policy. Remedy: split the spec; add the no-code route to §6 with the reason it is or is not enough.

**B2. "Per-topic stage records in `evidence_run`" is a state-model change, not an addition.** `evidence_run` is one record per period with one `run_id` and a topic list fixed at start; a one-topic run on the Q4 record (topics = all) is refused unless `--new-run`, which replaces the record and mints a new run id; extraction checkpoints are keyed by run id, so the spec has not shown the $85 of paid extraction survives. Six readers (`earlier_stage_problem`, the later-stage reset, `_coverage_stage_gate`, `_handoff_gate`, `_recount_messages`, the status printer) read the single-run shape. "Additive" and "reverts with the branch" are not credible. Remedy: keep the period-level record and run the existing job per stage over all topics, or write the state change out with its migration and a test that `--new-run --topics T` does not discard paid extraction.

## Major

- **M1. §5.2 reverses the October rule without saying so.** Rendering a topic on its 6 Oct assessment is rendering the verdicts fourteen reviews found untraceable, with a label. May be the owner's right call, but name it as the policy reversal it is and move it to the top. The publication layer already has the words (`STATE_WORDS["missing"] = "No verified assessment"`, `COVERAGE_WORDS["not_run"]`) and `bundle_state_from` computes `not_assessed` per scenario; the change belongs there (allow `missing` → `qualified`), not in a new renderer line. AC3 cannot be met by §5.2 alone because the freeze is a second gate.
- **M2. S5 conflates two assessment mechanisms.** `wiley_recover_and_assess.py assess` runs the Forecast Tracker's Jev article-scoring assessment (`forecast_assessments`); the controller's `assess_scenario` (`wiley_assessment_controller.py:2735`, CLI `scripts/wiley_assess_scenario.py` with `--confirm-budget`) writes `scenario_assessments`, which is what the publication snapshot freezes and what the $2.56–$6.38 pilot figure measured. S5 must be the controller.
- **M3. Retrieval cannot be optional for a judged topic.** `earlier_stage_problem` refuses `judges` while `retrieval` is pending; `_protocol_ledger_gate` fails every scenario with no search ledger, which AC4 requires to pass. Retrieval also feeds extraction. Either S2 is mandatory ($29 in the floor) or the spec lists the gate changes that make it optional.
- **M4. The $165 judges figure is a pilot rate over an inflated denominator.** `RATES["judge_event"] = 25/3000` is "pilot judges"; the 19–21 Oct measurement covered reading only; `_estimate` counts events with `include_excluded=True`, so the 19,765 includes the 4,746 merged-away rows and every excluded row, while the window judge reads deck-included events only. The link-judge model is asserted as Opus 5; the runbook says Jev; the agent file decides. Remedy: `--estimate` with excluded rows out, read `wiley_link_judge_agent.md`, replace the rate with a one-topic measurement. An afternoon's fact check.
- **M5. S7 applies the chapter citation gate to prose that may not carry `[n]` citations.** The brief's prose is governed by the narrative review ledger, `narrative_gate_findings` and the cross-format check; brief prose cites events by name. S7 as a new stage duplicates or trivially passes. Delete it; the existing narrative gate is S7.
- **M6. One-topic extrapolation is linear over inputs that are not.** Pairwise work (duplicates, links) grows with the square of events per topic (Scientific Publishing 2,104 pairs; Attacks on Expertise 173,549). State the scaling rule per stage or measure the second-smallest topic before setting ceilings for the largest.
- **M7. Per-topic cost is not measurable as specified.** The time-window query includes the service's own traffic and, with topic locks allowing parallel topics, other topics' calls. Either run strictly serially and say so, or pass a `use_case` through `_call_agent`.
- **M8. Dependencies are untracked production code.** "Reverts with the branch" is false when the base is not in git. Add "commit the untracked evidence modules as deployed" as step 0.5.

## Nit
- The §5.1 table is an operator's map with code detail; move it to an appendix.
- `WILEY_SKIP_PRECEDENCE` is not what `_stage_judges` reads; it reads `WILEY_PRECEDENCE_APPLY`.
- `estimate_run` already accepts `assessments` and `build`; `_estimate` just does not pass them (two lines).
- G3's fourth script wraps three that exist; if operability is the goal, the runbook section is the deliverable.
- Decide stage-across-topics vs topic-by-topic after the first measurement and say so.
- R7 (51 MB payload) correct and honestly scoped out; keep.

## Sound and should stay
The §2 diagnosis that the parts work and the release behaviour fails (the fix lands at a different layer); measure one small topic first with a hard ceiling and the cost printed; the non-goals; R3 and R5 as accurate readings; background jobs off; one owner approval at the end; the gate decision in the owner's hands (moved to the front, named as a reversal); the stage table as an appendix.

## Recut proposed by the reviewer
(1) the release-policy decision with the October rule quoted; (2) the fact checks in M2, M4, M5; (3) the existing job run stage by stage with confirmed budgets; (4) per-topic orchestration only if (3) proves insufficient.
