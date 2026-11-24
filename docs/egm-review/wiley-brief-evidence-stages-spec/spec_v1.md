# Wiley quarterly brief from traced evidence, built in stages: specification

- Status: draft for review; nothing executed
- Date: 9 Nov 2026
- Owner: Oliver Rochford
- Author: Claude, the operator agent in the 9 Nov session
- Companion: `docs/egm-review/wiley-q4-report-spec/spec.md` (the chapter cycle this spec takes as its template; §16–§17 there record why this spec exists)

## 1. Context

The Wiley quarterly deliverable has two halves. The six topic chapters are produced by the chapter cycle (`scripts/wiley_quarterly_cycle.py`, built and run on 9 Nov 2026: six chapters, $2.78, source-checked, awaiting the owner's sign-off). The other half is the quarterly brief: the executive summary, the quarterly letter, the strategic overview, the cross-cutting themes, the cross-topic decision framework, the expert commentary, and the tracked-scenario assessments ("what has changed since Q3"), delivered in Q3 as the Executive Summary and Letter documents and as slides in the horizons deck.

How the brief was built in Q3 (4 Aug 2026, canonical commit `c5cd59fe`): a supervisor plan, three topic writers (briefing, recommendations, next steps), event extraction, the cross-topic writers, the executive summary, the expert commentary, the humanizer, then a reviewer and the render. Inputs were the forecasts of record, each topic's latest Jev assessment and the period's extracted events. About $1.55 a build on gpt-5.4, minutes.

Why it was rebuilt in October: fourteen outside review rounds of the 8 Oct Q4 draft (16–17 Oct) kept finding claims that could not be traced to evidence (an expert view written from forecast-time sample headlines, a wrong company, stale counts, links lost in a merge, events placed in the window when the article never said when the thing happened), and scenario verdicts that came from a sample of articles plus a rule. The 21 Oct commit ("read everything, search both ways, verify every claim, refuse what cannot be traced") replaced that with an evidence pipeline: protocols per scenario, every window article read with checkpoints, directed search for and against each scenario, passage checks, reconcile, duplicate decider, link judge, window judge, coverage per scenario, a bounded controller that researches and writes an argument per scenario, a build that freezes one publication snapshot, and input gates that refuse any export whose evidence run is not complete.

What that pipeline has done on wileytest so far:
- 20–21 Oct: protocols and embed_rejects done; extraction interrupted by the owner at 08:40 on 21 Oct; retrieval, judges and coverage never ran. Spend in that 24 h on this site: $130, of which $85 was 8,073 extraction batches on Kimi K2.5 (18 articles each), $3.40 Opus 5 and $3.01 Sonnet 5.5 for protocols and judges, $2.62 Jev for the same-event, screen and passage checks.
- 9 Nov: the duplicate decider finished (376,922 open pairs → 151,280 distinct, 4,746 merged, 3,127 kept apart; $7.33 Jev); the link judge ran 25 minutes ($0.81) and was stopped by the operator's timeout; the brief's release approval was cleared by the rebuild; the input gates still refuse every export because the run's coverage stage is not `done`.
- The job's own estimate to finish from here (`scripts/wiley_evidence_run.py --period "Q4 2026" --estimate`, 9 Nov 15:05): 3,434 articles still to read ($4.54), retrieval $29.00, judges on 19,765 events $164.71; expected $198.25 at the 19–21 Oct measured rates. Not in that figure: the 29 scenario assessments (pilot: $2.56–$6.38 and 16–48 minutes each, serial under the period lock) and the build ($3–6).

## 2. Problem statement

Owner's requirement (9 Nov): the Q4 deliverable has to match Q3, so the brief is needed; its claims and verdicts have to be traceable to evidence, which is what the October rebuild was for; and it has to be produced by a process that does not stop with nothing to show, because the evidence pipeline has stopped three times (21 Oct, and twice on 9 Nov) with the brief unexportable each time.

The pipeline's parts work and are tested. What fails is the shape: one job of six stages, each a gate on the next, that must finish end to end before a single export is allowed, with the costliest stage (judges, $165) sitting after the cheap ones and no per-topic boundary. A stop anywhere leaves the brief where it was.

## 3. Goals and deliverable

G1. A Q4 2026 brief in the Q3 format (executive summary, letter, strategic overview, cross-cutting themes, decision framework, expert commentary; tracked-scenario assessments per topic), whose prose passes the code-only source-check gate and whose scenario verdicts are traced to judged events, for every topic whose evidence stages have run; a topic whose stages have not run is rendered on its last assessment with that stated in the Evidence coverage paragraph.

G2. Stages that are run, paid for and inspected one topic at a time, each leaving a finished record the next stage reads and the brief can be built from, with the cost measured and printed per stage and a ceiling per stage.

G3. One script (`scripts/wiley_brief_cycle.py`) that runs the stages in order per topic and reports status, so the Q1 2027 brief is produced from the runbook by someone other than the author.

## 4. Non-goals

- Changing what the judges, the controller or the writers decide or write.
- Lowering the evidence bar: no gate is removed; gates become per-topic and the brief states what each topic's evidence covers.
- Re-running the forecasts of record or the chapters.
- Finishing the Q4 brief tonight.

## 5. Design

### 5.1 Stage model

Every stage is a command on one topic (`--topics` already exists on every stage function) with a measured cost (the `llm_usage_log` window query from the chapter cycle), a ceiling (`--ceiling-usd`), and a written record in the brief payload's `evidence_run` (the existing per-stage `status`, `started_at`, `finished_at`, `error`, plus `topic` and `cost_usd`). A stage that stops leaves the earlier stages' records intact (true today: `run_evidence_job` skips stages marked done and resumes) and never blocks the brief from rendering; it changes what the brief says.

| Stage | Existing function | Reads | Writes | Model | Measured rate |
|---|---|---|---|---|---|
| S1 extraction | `run_evidence_job(stages=["extraction"], topics=[T])` → `_stage_extraction` (`wiley_evidence_search.py`, `EXTRACT_BATCH = 18`, checkpoints `ev_010`) | approved window articles not yet read | `extracted_events` rows, extraction checkpoints | Kimi K2.5 | $0.0105 per batch of 18 (20–21 Oct); 3,434 articles left ≈ $4.54 |
| S2 retrieval | `run_evidence_job(stages=["retrieval"])` (directed search for and against each scenario, `--budget` per provider: newsfirehose 8, thenewsapi 4, brightdata 1 queries per scenario per intent) | protocols | search ledger, admitted articles → more S1 work | search providers, Jev screen | $29 estimate |
| S3 judges | `judge_event_links_for_bundle`, `judge_event_window_for_bundle`, `judge_event_precedence_for_bundle` (off by default, `WILEY_SKIP_PRECEDENCE`), `reconcile_events_for_bundle`, `decide_duplicates_for_bundle` (`wiley_event_extraction.py`) | `extracted_events` for the topic | `scenario_relevance` links, `date_basis`/window membership, merges, duplicate decisions | Opus 5 (link, window, event judges; `_LINK_JUDGE_BATCH = 40`), Jev (same-event, link directions) | $164.71 estimate for 19,765 events; decider done |
| S4 coverage | `coverage_by_scenario` + passage checks (`wiley_event_passage_check`, Jev) | judged events, protocols | coverage per scenario in the payload | Jev | $0.60 for 17,466 checks (20–21 Oct) |
| S5 assessments | the controller's `assess_scenario` per scenario (`_prepare_assessments`, `wiley_bundle_supervisor.py:839`), or `scripts/wiley_recover_and_assess.py assess --topics T` | judged events, coverage, forecast of record | `forecast_assessments` row per scenario with window and verdicts | Opus 5 / Sonnet 5.5 per agent file | pilot: $2.56–$6.38 and 16–48 min per scenario; 29 scenarios |
| S6 writers | the supervisor stages briefing → recommendations → next_steps → cross_topic → exec_summary → expert_commentary → humanize (`_run_synthesis_pipeline`) | assessments, events, forecasts | brief payload keys | Sonnet 5.5 (agent files) | $3–6 per build (Q3 $1.55 on gpt-5.4) |
| S7 source check | the chapter cycle's gate adapter over the brief's prose keys | brief text, cited event sources | `source_check_*` rows, findings for the owner | none | $0 |
| S8 review | the reviewer (`wiley_reviewer_agent`, Opus 5), then the owner's read and approval | brief | `forecast_bundle_review` | Opus 5 | in the build figure |
| S9 export | `generate_bundle(from_saved=True)`, `generate_bundle_html/docx` | saved brief | files | none | seconds |

### 5.2 The one gate change: per-topic scope and a statement instead of a refusal

Today `run_input_gates` and `_coverage_stage_gate` refuse the whole brief when the run's coverage stage is not `done`. The change: the gates evaluate per topic from the per-topic stage records, and the brief renders for every topic, with each topic's Evidence coverage line saying one of:
- "Evidence read to <as_of>; <n> events judged; verdicts from assessment <date>" (all stages done);
- "Verdicts from the <date> assessment; evidence stages <list> not run for Q4" (a topic left on its last assessment).
A topic with a stage in `failed` state is still rendered with the second line. The link audit and the undecided-link gate stay as they are (they protect the judged topics), the protocol ledger gate stays, the narrative checks stay. `require_all_gates` keeps refusing an export only when a judged topic's own gates fail. This is the one piece of October machinery this spec changes, and it is the owner's decision to make.

### 5.3 Order of work and the one-topic rule

Scientific Publishing first (smallest: 635 qualifying window articles, 2,104 duplicate pairs before the decider, 5 scenarios). S1 → S3 → S4 → S5 for that topic, each stage's cost and time written down before the next starts; S2 (retrieval) only if the owner wants the search half ("search both ways") this quarter, since it feeds more articles into S1. Then the five other topics in size order, each stage across all topics before the next stage or topic by topic, whichever the one-topic measurements say is cheaper to stop. S6–S9 once; the brief says per topic what it rests on.

### 5.4 Cost ceilings

The owner sets a ceiling per stage from the one-topic measurement times the article or event share of the remaining topics. The script stops a stage at its ceiling and records `stopped_at_ceiling`; the brief still renders (§5.2). Starting estimates, from the job's own `--estimate` and the pilot: S1 $5; S2 $29 (optional); S3 $165 at Opus 5 for all 19,765 events, which is the figure to challenge first (judge only events linked to the 29 scenarios' candidates, or the link judge on Sonnet 5.5; both are owner decisions after the one-topic run); S4 $1; S5 $75–185; S6–S8 $3–6 per build, two builds; S9 $0. Range for the whole brief: $250–$390 at today's rates and models, less if S3 is scoped.

## 6. Alternatives considered

| Route | What | Cost | Traceability | Decision |
|---|---|---|---|---|
| Finish the October job as it is | `wiley_evidence_run.py --period "Q4 2026"` to the end, then the build | $198 + assessments + build, several hours; three stops so far | full | Rejected as a shape: any stop leaves nothing exportable |
| Run the 4 Aug code (Q3-spec §17 Route A) | worktree at `c5cd59fe`, today's model routing | $3–6, minutes | prose source-checkable; verdicts from the 6 Oct sample assessments | Available as the fallback for Q4 if the owner wants a brief before the stages run |
| Q3-mode switches in today's pipeline (§17 Route B) | skip gates and the pre-stages by flags | $3–6 | as Route A | Rejected: bypasses in live code, higher risk |
| This spec | stages per topic, gates per topic, brief says what it rests on | $250–390, measured as it goes | full for judged topics, stated for others | **Proposed** |

## 7. Dependencies

- The 21 Oct code on wileytest as deployed (`wiley_evidence_search.py`, `wiley_event_extraction.py`, `wiley_evidence_gates.py`, `wiley_bundle_supervisor.py`, `wiley_delivery_service.py`, migrations `ev_001`–`ev_010`, `rt_001`–`rt_002`): untracked on wileytest; the Q4 chapter branch `q4-cycle` is where this work also commits.
- `scripts/wiley_evidence_run.py` (stages, `--topics`, `--force`, `--budget`, `--estimate`, `--confirm-budget`), `scripts/wiley_recover_and_assess.py`, the chapter cycle's cost query and gate adapter (`scripts/wiley_quarterly_cycle.py`).
- The period lock (`wiley_evidence_monitor.period_lock`): one runner per period or per topic; the script holds it per topic.
- Models: Kimi K2.5 (extractor), Opus 5 (judges, reviewer, controller), Sonnet 5.5 (writers), Jev (same-event, screen, passage checks), per `data/auspex/agents/*.md`.
- Background jobs stay off during the work (`FORECAST_TRACKER_AUTO_RUN=0`, `WILEY_EVIDENCE_MONITOR_ENABLED=0`, worker flag 0) so no tick starts a competing run.
- The brief's release approval is cleared by every build; the owner approves once at the end.

## 8. Risks

| Id | Risk | Mitigation |
|---|---|---|
| R1 | S3 at Opus 5 over 19,765 events is the cost centre ($165) and may be mostly events no scenario needs | One-topic measurement first; scope the judges to candidate events; owner decides model and scope before the other five topics |
| R2 | A stage stops mid-topic (provider 529s, a gate) | Checkpoints exist for extraction; per-topic records; the brief renders on what finished (§5.2) |
| R3 | Merges from the decider make assessments stale (20 Oct defect) | Decider is done for Q4; S5 runs after S3/S4 per topic; `_prepare_assessments` already re-runs stale scenarios |
| R4 | The per-topic gate change weakens the bar | Only the scope changes; a judged topic is held to every gate; an unjudged topic is labelled, never passed off as judged |
| R5 | Writers rewrite the sixteen reviewed rounds of 17 Oct prose | Locked keys stay locked unless the owner unlocks; new assessments make the narrative stale by design, and `review_and_repair` handles sentences a record contradicts |
| R6 | Spend without a number | Every stage prints its cost; ceilings per stage; two unexpected stops on one stage = re-plan |
| R7 | The brief's payload is 51 MB after the decider; builds and exports read it whole | Measure build time on the first build; if over ten minutes, move the duplicate decisions out of the payload (a migration, out of scope here) |

## 9. Acceptance criteria

- AC1. Each stage, for each topic, has a record with status, timestamps and measured cost; `status` prints them.
- AC2. Scientific Publishing has S1, S3, S4 and S5 done, with its five scenarios assessed against judged events, before any other topic's S3 starts.
- AC3. The brief renders at every point after S1 of the first topic, with the Evidence coverage line per topic exactly as §5.2.
- AC4. For judged topics, the link audit, undecided-link gate and protocol ledger gate pass; for others the line says so.
- AC5. The brief's prose passes the source-check gate with every finding decided (same rule as the chapters: accept on `unsupported` only with the source line quoted).
- AC6. Total model spend within the owner's ceilings; printed per stage.
- AC7. The owner's approval recorded after reading the rendered brief; `forecast_bundle_review.approved_by` set.
- AC8. Runbook updated: the brief's stages, the one-topic rule, the ceilings, and the per-topic Evidence coverage statement.

## 10. Rollout

0. Owner decisions: proceed; S2 (retrieval) this quarter or not; the S3 scope and model question to be answered after the first topic; ceilings for S1 and S3 on the first topic (proposed $2 and $20).
1. Code, on the `q4-cycle` branch: `scripts/wiley_brief_cycle.py` (per-topic stage runner over the existing functions, cost per stage, ceilings, status); per-topic stage records in `evidence_run`; the §5.2 gate scope change in `wiley_evidence_gates.py` and the Evidence coverage line in the brief renderers; tests for the gate scope and the status print. Copy to the production tree as the chapter cycle was.
2. Scientific Publishing: S1, S3, S4, S5; write the measured figures into §5.4.
3. Owner decides S3 scope and ceilings for the five remaining topics from those figures.
4. Remaining topics; S6–S9; the owner reads and approves; export.
5. Record: changes entry, runbook, memory.

Rollback: the stage records are additive; the gate scope change reverts with the branch; nothing is sent before the owner's approval.

## Appendix: gotchas from 9 Nov on this pipeline

- A build (`generate_bundle(from_saved=False)`) runs the decider and the gates before anything else and clears the release approval; a download (`from_saved=True`) runs the gates and the render only.
- The decider asks Jev once per open pair; Jev answers are cached (`jev_cache`, 116,000 rows), so a rerun is cheaper than a first run. The link judge re-judges every undecided link in the period, not only the ones a merge left open.
- `_coverage_stage_gate` refuses on `evidence_run.stages.coverage.status != "done"`; the Q4 run has that stage `pending` since 21 Oct.
- The ledger attributes the evidence agents' calls to `services.wiley_bundle_supervisor:_call_agent`; per-stage cost needs the stage's own time window.
- The job's `--estimate` gives the finish-from-here figure at the 19–21 Oct rates; use it before every paid stage.
