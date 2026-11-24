# Wiley Q4 2026 brief: the release decision, the facts, and running the evidence job stage by stage

- Status: recut after the Stage 5 Goldfish review (`zoom_out_report.md`); draft for review; nothing executed
- Date: 9 Nov 2026
- Owner: Oliver Rochford
- Author: Claude, the operator agent in the 9 Nov session
- Supersedes: `spec_v1.md` (per-topic orchestrator; withdrawn: the job already resumes by stage, the cost controls already exist, and the per-topic record would have discarded paid work)
- Companion: `../wiley-q4-report-spec/spec.md` (the chapter cycle; §16–§17 there are the background)

## 0. The decision that matters, first

**May a Q4 brief carry a topic whose scenarios have no Q4 assessment?**

The October rule (commit of 21 Oct 2026): "refuse what cannot be traced". The code enforces it in two places: `_coverage_stage_gate` refuses any export while the evidence run's coverage stage is not `done`, and `bundle_state_from` marks the brief `blocked` when any scenario is `blocked`, `missing` or `stale`. Under that rule the Q4 brief is exportable only when every stage has run for all six topics and all 29 scenarios have a Q4 assessment.

Two answers:

- **No (keep the rule).** The brief ships when the whole job is done. Every stop leaves the brief unexportable until the next stage runs. This is what the owner stopped on 21 Oct and what happened three times on 9 Nov. It is also the only answer under which every verdict in the brief is traced.
- **Yes, labelled (reverse the rule for topics not yet judged).** A topic whose stages have not run is rendered on its last assessment, marked with the publication's own words, which already exist: `STATE_WORDS["missing"] = "No verified assessment"`, `WHY_WORDS["missing"] = "Why not assessed"`, `COVERAGE_WORDS["not_run"] = "Search not run"` (`wiley_publication.py:58–66`). The change is at `bundle_state_from` (`missing` yields `qualified`, not `blocked`) and at `_coverage_stage_gate` (scoped to the topics whose stages ran). This is a reversal of the October rule for those topics, with a label; fourteen review rounds in October found the 6 Oct verdicts untraceable, and a label does not make them traceable.

My recommendation is **No**, for one reason: the job's cost is now known well enough (§2) to finish it, and finishing it is what the October work was for. The "yes" answer is the fallback if the measured stages come in far above the figures below. Either way the owner decides before any paid stage runs.

## 1. What this spec is

Not a new orchestrator. The evidence job (`run_evidence_job`, `wiley_evidence_search.py:4182`) already runs its six stages in order, records each in the brief payload's `evidence_run`, skips stages marked `done`, and resumes at the first unfinished one. The script `scripts/wiley_evidence_run.py` already takes `--stages` (one stage at a time), `--topics`, `--estimate` (the finish-from-here figure at measured rates), and `--confirm-budget USD`, a hard cap that marks the running stage failed when passed (`wiley_run_budget.BudgetWatch`). The per-scenario assessment has its own CLI (`scripts/wiley_assess_scenario.py --confirm-budget`). What was missing was a plan that uses them one stage at a time with a number in front of each, and the facts to set those numbers. This document is that plan.

## 2. Facts established on 9 Nov (the fact checks the Stage 5 review asked for)

| Question | Answer | Where checked |
|---|---|---|
| What has the Q4 run done? | protocols done, embed_rejects done (20 Oct); extraction interrupted 21 Oct 08:40 ("preserve work and stop spending"); retrieval, judges, coverage pending | `wiley_evidence_run.py --status` |
| What did extraction read and cost? | 58,463 articles for $77.29 on Kimi K2.5 (the measured `read_article` rate); 3,434 articles left, $4.54 | `wiley_run_budget.py:31`; `--estimate` |
| Is the extraction work kept on resume? | Yes, as long as the run is resumed (no `--new-run`); checkpoints are keyed by the run id, and `--new-run` mints a new one | `run_evidence_job` docstring; `ev_010_extraction_checkpoints` |
| How many events are there to judge? | 14,933 live, deck-included or historical rows, not 19,765 (that count includes 4,746 merged-away rows). By topic: Attacks 4,821; Open Science 3,271; Quantum 2,866; U.S. Federal 2,461; Patent Cliffs 916; Scientific Publishing 599 | `extracted_events`, 9 Nov 15:40 |
| What does the link judge cost? | It is a cascade. Jev scores every live event against every scenario of its topic in both directions (73,754 pairs; about $1.80 at the measured $0.0000246 a call); only proposals with p ≥ 0.6 (`_LINK_MIN`) go to the Opus 5 judge in batches of 40 (`_LINK_JUDGE_BATCH`). The Opus cost depends on the proposal count, which nobody has measured. The Jev pass is cheap and runs first, so the count can be read before the Opus calls start | `judge_event_links_for_topic` (4790–4900), agent file `wiley_link_judge_agent.md` (`claude-opus-5`, 8,000 tokens) |
| What does the window judge cost? | Opus 5, 6,000 tokens, every deck-included event in batches; "180 batches, 90 minutes" on the pilot. The `judge_event` rate ($25 per 3,000 events) is the pilot's, not a wileytest measurement | `judge_event_window_for_bundle` (5141), `wiley_window_judge_agent.md`, `wiley_run_budget.py:33` |
| Which assessment is the brief's? | The controller's `assess_scenario` (`wiley_assessment_controller.py`), which researches, pins an evidence pack, writes and checks an argument per scenario and writes it into the brief payload; CLI `scripts/wiley_assess_scenario.py --topic --scenario --confirm-budget`. Measured $2.56–$6.38 per scenario; 29 scenarios. `wiley_recover_and_assess.py assess` is the Forecast Tracker's article-scoring assessment, a different record | script docstrings; Stage 5 review M2 |
| Can retrieval be skipped? | Not for a judged topic: `earlier_stage_problem` refuses `judges` while `retrieval` is pending, and `_protocol_ledger_gate` fails every scenario with no search ledger. Retrieval also admits articles that extraction then reads | `wiley_evidence_search.py:4134`, `wiley_evidence_gates.py:680–690` |
| How is brief prose checked? | It cites events by name; the narrative review (`review_and_repair`) runs a preflight on every date, figure, count, actor and key signal against the ledger, then a quoting judge, then at most two targeted repairs; the reviewer runs after. The chapter cycle's `[n]` gate does not apply | runbook lines 112–135 |
| What clears the approval? | Every build (`generate_bundle(from_saved=False)`), by design; the owner approves once at the end | `wiley_delivery_service.py:1455–1470` |
| Spend so far on the Q4 evidence | 20–21 Oct: $130 in 24 h on this site ($85 extraction). 9 Nov: decider $7.33 (376,922 pairs → 151,280 distinct, 4,746 merged, 3,127 kept apart), link judge Jev pass $0.81 (stopped by the operator's timeout; partial) | `llm_usage_log` |

Open checks, to run before the stage they affect (each is a query or a one-topic run, no design): the proposal count after the Jev link pass on Scientific Publishing; the share of events whose window membership can be decided from an explicit date in code (§3, item 2); the window judge's measured cost on one topic.

## 3. Doing it as cheaply as the design patterns allow

From `docs/AI_DESIGN_PATTERNS.md`, applied to this job:

1. **Tiered cascade with a confidence gate (pattern 2.1).** Free or near-free deciders take the confident cases; the paid model sees only the uncertain band. The link judge already works this way (Jev at $0.0000246 a pair, Opus only above 0.6). Keep it, and read the Jev proposal count before the Opus calls run.
2. **Code decides what code can decide (patterns 6.8, 8.1).** The window judge sends every event to Opus 5 to say whether it falls in the window. An event whose `event_date` is explicit and whose `date_basis` is not "article" needs no model to compare two dates. Proposed, as a measured option: count those rows first (one query); if the share is large, add a code pre-filter to `judge_event_window_for_bundle` so only ambiguous dates reach the model. Not a change to what the judge decides, only to which rows it is asked about.
3. **Cheapest model that fits (standing cost rule).** The three judges are on Opus 5 by their agent files. Before the five large topics run, judge Scientific Publishing's link proposals with Sonnet 5.5 as well and have code count the agreement with Opus 5 on the same batch. The count informs the owner's model choice; no model approves anything.
4. **Per-call usage ledger (7.3).** The evidence agents are logged as `services.wiley_bundle_supervisor:_call_agent`, so a stage's cost is only readable from its time window, which includes the running service's traffic. Run stages serially and read the window; if two things must run at once, tag the agent calls with a `use_case` first (one line in `_call_agent`).
5. **Resume, never restart.** The job's checkpoints and the Jev cache (116,000 answers) make a rerun cheaper than a first run. `--new-run` is never used for Q4.
6. **Bounded repair, not open rounds (6.9).** The narrative review already caps repairs at two and holds the draft with its findings. Keep it; it is the brief's prose gate.

## 4. The plan: the existing job, one stage at a time, a number in front of each

All commands run from `/home/orochford/tenants/wileytest.aunoo.ai` with its `.venv`, `PYTHONPATH=.`, background jobs off (tracker, evidence monitor, engine worker, as today). Each step prints its measured cost from the ledger window and the operator writes the figure into the table in §5 before the next step.

| Step | Command | Confirm budget | Basis | Stop rule |
|---|---|---|---|---|
| 0 | Owner answers §0; sets the ceilings below or changes them | | | |
| 1 | Commit the untracked evidence modules as deployed on branch `q4-cycle` (`wiley_evidence_search.py`, `wiley_event_extraction.py`, `wiley_evidence_gates.py`, `wiley_evidence_state.py`, `wiley_assessment_controller.py`, `wiley_publication.py`, `wiley_run_budget.py`, the three scripts, migrations `ev_*`, `rt_*`), so every later change has a diff | | | |
| 2 | `scripts/wiley_evidence_run.py --period "Q4 2026" --stages extraction --confirm-budget 8` | $8 | $4.54 estimate at the measured rate | the cap |
| 3 | `--stages retrieval --confirm-budget 40` (default provider budget: newsfirehose 8, thenewsapi 4, brightdata 1 queries per scenario per intent) | $40 | $29 estimate | the cap; Bright Data count read on its dashboard |
| 4a | Link judge, Jev pass only, Scientific Publishing: count the proposals (a Python call to `judge_event_links_for_topic` with a `call_agent` that records and refuses) | $0.10 | 599 × 5 pairs | |
| 4b | Judges on Scientific Publishing: `--stages judges --topics "Scientific Publishing" --confirm-budget 15`; record the Opus cost per proposal batch and per window batch | $15 | 599 events; pilot rate would say $5 | the cap |
| 4c | Owner sets the judges' ceiling for the five other topics from 4b (events scale linearly: 14,334 remaining; proposals scale with 4a's rate) and chooses the model (§3 item 3) | | | |
| 4d | `--stages judges --confirm-budget <4c>` | owner's | 4b measured × 24 | the cap |
| 5 | `--stages coverage --confirm-budget 3` | $3 | $0.60 for 17,466 Jev checks in Oct | |
| 6a | `scripts/wiley_assess_scenario.py --cadence quarterly --period "Q4 2026" --topic "Scientific Publishing" --scenario <each of 5> --confirm-budget 7`, serial | $7 each | $2.56–$6.38 measured | a scenario ending `blocked` is reported, not retried |
| 6b | The other 24 scenarios, same way, serial, in topic size order | $7 each | 6a measured | two blocked scenarios in a row = stop and report |
| 7 | Build: unlock the eight narrative keys (the 17 Oct text was written on the 6 Oct assessments and is stale by construction), `generate_bundle("quarterly", updates_only=True)` with the narrative review on; reviewer; the owner reads; approval; exports | $10 | $3–6 per build; two builds | |

Under answer "Yes" in §0, step 7 may run after step 6a with five topics labelled "No verified assessment"; under "No" it runs after 6b.

## 5. Cost, measured and estimated

| Item | Figure | Status |
|---|---|---|
| Extraction, remaining | $4.54 | estimate at the measured rate |
| Retrieval | $29 | estimate; search provider fees outside the ledger |
| Link judge, Jev pass | ~$1.80 for 73,754 pairs | derived from the measured Jev rate |
| Link judge, Opus pass | unknown until 4a | to be measured |
| Window judge | pilot rate $125 for 14,933 events; real figure from 4b | to be measured |
| Coverage | ~$1 | measured rate |
| Assessments, 29 scenarios | $74–$185 | measured per scenario |
| Builds (two) | $6–$12 | Q3 $1.55 scaled for Sonnet 5.5 and Opus 5 |
| **Range** | **$115–$360**, the window judge the swing | before 4a/4b |

Already spent on Q4 evidence: $130 (20–21 Oct), $8.14 (9 Nov). Chapters: $2.78 (9 Nov).

## 6. What this does not change

No judge, controller or writer decides differently. No gate is removed; under §0 "No" none is changed. The forecasts of record and the chapters are untouched. The brief's locked prose is unlocked only at step 7 and only because new assessments make it stale.

## 7. Risks

| Id | Risk | Mitigation |
|---|---|---|
| R1 | The window judge's real cost is far above the pilot rate | 4b measures it on 599 events before 14,334 more; §3 item 2 pre-filter if the explicit-date share is large |
| R2 | A stage stops at its cap | the job resumes at that stage; the cap is raised only by the owner with the measured figure in hand |
| R3 | New assessments make the 17 Oct prose stale and the writers rewrite sixteen rounds of reviewed text | by design; the narrative review and the reviewer run on the new text; the owner reads before approval |
| R4 | A scenario's controller run ends `blocked` | reported; the brief's state words say so; two in a row stops the step |
| R5 | The decider's merges have already changed survivors the 17 Oct text cites | `review_and_repair` repairs sentences the ledger contradicts |
| R6 | Cost attribution noise from the running service | serial stages; the window figure is an upper bound |

## 8. Acceptance

- AC1. Every stage of the Q4 run is `done` in `evidence_run` (or, under §0 "Yes", the brief's state words name every topic that is not).
- AC2. All 29 scenarios have a controller assessment, or the brief says which do not and why.
- AC3. `require_all_gates` passes on the export; the narrative review ends with no error; the reviewer's findings are decided; the owner's approval is recorded.
- AC4. Every step's measured cost is in §5, and the total is within the ceilings the owner set.
- AC5. The runbook's §4 gains this table (steps, commands, budgets, measured figures) so Q1 2027 runs the same way.
