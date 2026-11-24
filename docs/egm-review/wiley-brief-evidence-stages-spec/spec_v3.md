# Wiley Q4 2026 brief: the release decision, the facts, and running the evidence job stage by stage

- Status: third cut, after the Stage 5 re-audit and the Stage 6 comprehension test (reports in this folder); draft for review; nothing executed
- Date: 9 Nov 2026
- Owner: Oliver Rochford
- Author: Claude, the operator agent in the 9 Nov session
- Earlier cuts: `spec_v1.md` (a per-topic orchestrator; withdrawn, see §1), `spec_v2.md`
- Companion: `../wiley-q4-report-spec/spec.md` (the chapter cycle that produced the six Q4 chapters on 9 Nov; its §16–§17 are the background to this document)

## Words used in this document

- **Brief** (also called the bundle in the code): the cross-topic half of the quarterly deliverable, written by model "writers" from the forecasts, the scenario assessments and the period's events: executive summary, quarterly letter, strategic overview, cross-cutting themes, decision framework, expert commentary, and per topic the tracked-scenario assessments. Stored as one row per period in `forecast_bundle_synthesis` (its `payload`).
- **Chapters**: the six topic chapters, produced separately by the chapter cycle on 9 Nov. Not touched here.
- **Forecast of record**: the one Three Horizons run per topic (21 Sep 2026) that the scenario tracking reads from.
- **Scenario**: one of the 29 named futures across the six topics (listed in §4, step 6). A scenario **assessment** is the controller's written, checked argument about it for the quarter, with a state: `ready`, `qualified`, `blocked`, `missing` (none yet), `stale` (evidence changed since).
- **Evidence job**: the six-stage job of 21 Oct 2026 that builds the evidence behind the brief: `protocols` (what would confirm or counter each scenario), `embed_rejects`, `extraction` (read every window article, write one row per event into `extracted_events`), `retrieval` (search for and against each scenario; its hits are extracted in the same stage), `judges` (reconcile, duplicate decider, link judge, window judge), `coverage` (which protocol conditions each scenario's evidence covers). Its progress is one record per period, `evidence_run`, inside the brief's payload.
- **Judges**: the **decider** (are two event rows the same event), the **link judge** (does an event confirm or counter a scenario), the **window judge** (did the event happen inside the quarter's evidence window, or is it historical).
- **Jev**: TypeSafe's small decision model, called per question, about $0.000025 a call. Used for the same-event check, the link proposals, the screen and the passage checks.
- **Controller**: `wiley_assessment_controller.assess_scenario`, the bounded per-scenario researcher and writer (support, challenge and discovery lanes, an evidence pack, an argument, checks, at most two repairs).
- **Narrative review**: `review_and_repair`, the brief's prose gate: a code preflight on every date, figure, count, actor and key signal against the events, then a quoting judge, then at most two targeted repairs.
- **Reviewer**: the Opus 5 review agent that reads the finished brief; its findings go to the owner.
- **Three ledgers**, kept apart here: the **usage ledger** (`llm_usage_log`, what every model call cost), the **search ledger** (which searches ran for which scenario), the **narrative ledger** (the judged events the writers may cite).
- **Background jobs**: the forecast tracker (`FORECAST_TRACKER_AUTO_RUN`), the weekly evidence monitor (`WILEY_EVIDENCE_MONITOR_ENABLED`), the report engine worker (`TOPIC_REPORT_MONITORING_WORKER_ENABLED`). All three are set to `0` in the wileytest service unit and `.env` since 9 Nov 10:45; the journal line "Forecast tracker auto-run disabled" and `wiley_evidence_run.py --status` confirm nothing else is running.
- **The October rule**: the 21 Oct commit's principle, "refuse what cannot be traced". The code enforces it at `_coverage_stage_gate` (`app/services/wiley_evidence_gates.py:505–518`: no export while the run's coverage stage is not `done`) and `bundle_state_from` (`app/services/wiley_bundle_supervisor.py:1395–1410`: the brief is `blocked` while any scenario is `blocked`, `missing` or `stale`).
- **The three stops on 9 Nov**: a bundle build that started the duplicate decider without a number in front of it (stopped by the operator at $0.64); the decider run to its end (1 h 54 min, $7.33) followed by the gates still refusing the export because coverage had never run; the link judge killed at 25 minutes by the operator's own command timeout.

## 0. The decision that matters, first

**May the Q4 brief carry a topic whose scenarios have no Q4 assessment?**

| | **No: keep the October rule** | **Yes: label the un-assessed topics** |
|---|---|---|
| What Wiley sees | A brief in which every scenario's status rests on events read, judged and counted this quarter, with the controller's argument behind it | The same for Scientific Publishing (the first topic through); the other five topics marked "No verified assessment" / "Why not assessed", their status from the 6 Oct assessments, which fourteen review rounds in October found untraceable |
| Ready when | After steps 2–7 of §4: all six stages for all topics, 29 assessments, build, review, approval. Wall clock: about two working days of machine time run serially (§4 durations) | After steps 2–5 and 6a, then build: about one working day |
| Cost | $115–$360 plus the Opus link pass (§5) | $61–$153 less (the 24 skipped assessments); the judges and coverage still run for every topic because the job runs them period-wide |
| Code change | None to the gates | Two: `bundle_state_from` lets `missing` and `stale` yield `qualified` instead of `blocked`; `freeze_publication` stops refusing prose written against an older assessment version. Both reversible by reverting the branch. Nothing else is skipped: the job's coverage stage runs for all topics, so `_coverage_stage_gate`, the link audit, the protocol ledger gate and the undecided-link gate pass as they stand |
| Risk | Any stop leaves the brief unexportable until the next stage; the owner has stopped this job once (21 Oct) | 24 of 29 verdicts are the October ones, labelled; a reader may take the label as a footnote |

**Recommendation: No.** The judges and coverage have to run for every topic under either answer, so "Yes" saves only the assessments, $61–$153, and gives up traceability on 24 of 29 verdicts for it. **Fallback trigger:** if step 4a's measured judge cost, multiplied up for the five remaining topics, exceeds $250, stop and decide again with the figure in hand; "Yes" is then the way to a brief this month. The owner decides before any paid step runs.

## 1. What this document is, and is not

Not a new orchestrator and no change to the job's state record. The evidence job (`run_evidence_job`, `app/services/wiley_evidence_search.py:4182`) already runs its six stages in order, records each in `evidence_run`, skips a stage marked `done`, re-runs a stage marked `failed`, and resumes at the first unfinished one. `scripts/wiley_evidence_run.py` already takes `--stages` (one stage at a time), `--estimate`, `--status`, and `--confirm-budget USD`, a hard cap (`wiley_run_budget.BudgetWatch`) that stops the process itself when passed. `scripts/wiley_assess_scenario.py` runs one scenario's controller with the same cap. The first cut of this spec proposed a script over these, per-topic stage records in `evidence_run`, and a citation gate from the chapter cycle; the Stage 5 review showed the records would have discarded paid work and the gate does not fit prose that cites events by name, so they are withdrawn. What was missing was a plan that uses the existing commands one stage at a time with a number and an expected result in front of each. This is that plan.

## 2. Facts established on 9 Nov

| Question | Answer | Where checked |
|---|---|---|
| State of the Q4 run | run id `96354aee…`, topics: all six. `protocols` done, `embed_rejects` done (20 Oct); `extraction` `failed` ("Interrupted at user request to preserve work and stop spending", 21 Oct 08:40); `retrieval`, `judges`, `coverage` pending. A `failed` stage re-runs on resume without `--force` | `scripts/wiley_evidence_run.py --period "Q4 2026" --status`; `wiley_evidence_search.py:4226` |
| What extraction read and cost | 58,463 articles for $77.29 on Kimi K2.5 (the measured `read_article` rate in `app/services/wiley_run_budget.py:31`); all Kimi calls that day $85. The script's estimate prints 3,434 articles still to read, $4.54 (how `_estimate` arrives at 3,434 is not shown by the script; the figure is the script's, to be confirmed by step 2's result) | `--estimate`; usage ledger 20–21 Oct |
| Is the paid extraction kept on resume | Yes while the same run is resumed: extraction checkpoints are per run id (`wiley_extraction_batches`, migration `ev_010`; `_stage_extraction`). `--new-run` mints a new id and is never used for Q4 | `wiley_evidence_search.py:3919–3921` |
| Events to judge | 14,933 live rows that are deck-included or historical (the script's 19,765 counts the 4,746 rows the decider merged away). By display topic: Attacks on Expertise & Peer Review 4,821; Open Science Transition 3,271; Quantum Advantage 2,866; U.S. Federal R&D Pullback 2,461; Patent Cliffs 916; Scientific Publishing 599 | `SELECT topic, count(*) … FROM extracted_events WHERE period_label='Q4 2026' AND merged_into IS NULL AND (include_in_deck IS DISTINCT FROM false OR event_state='historical') GROUP BY 1` |
| Link judge cost | A cascade. Jev scores every live event against every scenario of its topic (events × scenarios: 73,754 pairs, both directions asked in one call each; about $1.80). Only proposals with probability ≥ 0.6 (`_LINK_MIN`, `app/services/wiley_event_extraction.py:4671`) go to the Opus 5 link judge in batches of 40 (`_LINK_JUDGE_BATCH`, `:4742`; agent file `data/auspex/agents/wiley_link_judge_agent.md`, 8,000 tokens). The Opus cost depends on the proposal count, unmeasured; the Jev pass runs first inside the same call, so the count is known before the Opus calls | `judge_event_links_for_topic`, `wiley_event_extraction.py:4790–4900` |
| Window judge cost | Opus 5 (`wiley_window_judge_agent.md`, 6,000 tokens), deck-included rows only, batches of 15 at concurrency 5; the pilot took 90 minutes for 2,700 rows. The `judge_event` rate ($25 per 3,000 events, `wiley_run_budget.py:33`) is the pilot's, so $125 for 14,933 is an upper bound, not a measurement. It skips rows already ruled on the same window and text | `judge_event_window_for_bundle`, `wiley_event_extraction.py:5141–5190` |
| Which assessment the brief reads | The controller's (§Words). CLI `scripts/wiley_assess_scenario.py --cadence quarterly --period "Q4 2026" --topic <display topic> --scenario <name> --confirm-budget <USD>`; exit 0 written, 1 did not finish, 2 no brief row, 3 an analyst lock covers the record. Measured $2.56–$6.38 per scenario (the script's own help text). `scripts/wiley_recover_and_assess.py assess` is the Forecast Tracker's article-scoring assessment, a different record, not used here | script docstrings |
| Can retrieval be skipped | No for a judged topic: `earlier_stage_problem` (`wiley_evidence_search.py:4134`) refuses `judges` while `retrieval` is pending, and `_protocol_ledger_gate` (`wiley_evidence_gates.py:680–690`) fails every scenario with no search ledger. Retrieval extracts its own hits inside the retrieval stage, so step 2 does not re-run after step 3 | code as cited |
| How brief prose is checked | It cites events by name; the narrative review (§Words) is its gate; the chapter cycle's `[n]` citation gate does not apply | runbook lines 112–135 |
| What clears the approval | Every build, by design (`clear_release_approval`, `app/services/wiley_delivery_service.py:1450–1470`); the owner approves once at the end | code |
| Does a build pay for assessments | Yes unless told not to: `_prepare_assessments` (`wiley_bundle_supervisor.py:839`, on by default) hands every `missing`, `stale` or transiently blocked scenario to the controller, up to three passes, with no cap. `WILEY_ASSESS_IN_BUILD=0` turns it off | code |
| Spend so far on the Q4 brief's evidence | 20–21 Oct: $130 in 24 h on this site. 9 Nov: decider $7.33 (376,922 pairs → 151,280 distinct, 4,746 merged, 3,127 kept apart, 1 h 54 min), link judge Jev pass $0.81 (killed at 25 min, partial) | usage ledger, by time window |

Open checks before the steps they affect: the proposal count and the window judge cost on Scientific Publishing (step 4a measures both); the share of events whose window membership an explicit date would settle (one query, information only).

## 3. Doing it as cheaply as the design patterns allow

From `docs/AI_DESIGN_PATTERNS.md` (bugfixing tree), applied here without changing what any judge decides:

1. **Tiered cascade with a confidence gate (pattern 2.1).** The link judge already works this way: Jev at $0.000025 a pair decides the confident cases; Opus 5 sees only proposals above 0.6. Keep it; read the proposal count from step 4a before the five large topics run.
2. **Resume, never restart.** Checkpoints per run id and the Jev answer cache (116,000 rows) make a rerun cheaper than a first run; `--new-run` is never used.
3. **Bounded repair (pattern 6.9).** The narrative review caps repairs at two and holds the draft with its findings; the controller caps its repairs at two. Both stay.
4. **Code proves what it can, the person attests only what code cannot (Part 8).** The gates, the narrative preflight and the cross-format check prove; the owner reads and approves once.
5. **Cost read per step (pattern 7.3).** The usage ledger files the evidence agents' calls as `services.wiley_bundle_supervisor:_call_agent`, so a step's cost is read from its time window, which also holds the running service's traffic. Steps run serially; the figure is an upper bound. Tagging calls with a `use_case` was considered and is not promised: whether `_call_agent` forwards litellm `metadata` is unverified.
6. **Detached execution.** Every paid step runs detached (`nohup setsid … > work/q4_brief/<step>.log 2>&1 &`) and the operator reads `--status` and the log; the budget cap stops the process itself, so detachment loses nothing. One of the three 9 Nov stops was the operator's own command timeout killing paid work.

Two ideas from the second cut were dropped on review: a code pre-filter for the window judge from the extractor's own `date_basis` (it would let the extractor decide what the judge was built to check), and a Sonnet 5.5 versus Opus 5 agreement study on the link judge (the agent file fixes the model; nothing in the requirement asks for a model study). If step 4a shows the window judge is the cost centre, a judge change can be proposed then, named as such.

## 4. The plan: the existing job, one stage at a time, a number and an expected result in front of each

Every command runs from `/home/orochford/tenants/wileytest.aunoo.ai` as `sudo -u orochford env PYTHONPATH=. .venv/bin/python …`, detached as in §3 item 6, background jobs off (§Words). After each step the operator reads the usage ledger for the step's window and writes the figure and the duration into §5 before the next step.

| Step | Command | Cap | Basis | Expected result | Duration (known figures) |
|---|---|---|---|---|---|
| 0 | Owner: answer §0; confirm or change the caps below | | | written in this file | |
| 1 | Commit the deployed evidence code so every later change has a diff: in the working copy `/home/orochford/tenants/wileytest.aunoo.ai.q4` (branch `q4-cycle`, which holds the chapter cycle), `git add` `app/services/wiley_evidence_search.py`, `wiley_event_extraction.py`, `wiley_evidence_gates.py`, `wiley_evidence_state.py`, `wiley_assessment_controller.py`, `wiley_publication.py`, `wiley_run_budget.py`, `wiley_bundle_supervisor.py`, `wiley_delivery_service.py`, `wiley_narrative_review.py`, `scripts/wiley_evidence_run.py`, `scripts/wiley_assess_scenario.py`, `alembic/versions/ev_*.py`, `alembic/versions/rt_*.py`, then commit | | | `git status` clean for those paths; the copy's files equal the production tree's (`cmp`) | minutes |
| 2 | `scripts/wiley_evidence_run.py --period "Q4 2026" --stages extraction --confirm-budget 8` | $8 | 3,434 × $77.29/58,463 = $4.54 | exit 0; `--status` shows `extraction done`; ledger window ≤ $8 | 3,434/18 ≈ 191 Kimi batches; under an hour at the October rate |
| 3 | `--stages retrieval --confirm-budget 40` (default provider budget: newsfirehose 8, thenewsapi 4, brightdata 1 queries per scenario per intent) | $40 | $29 estimate (29 scenarios × $1) | exit 0; `retrieval done`; Bright Data dashboard: 29 × 1 × 2 intents = at most 58 queries against the host's 150-a-day budget | unmeasured; the only run was never reached |
| 4a | One topic, direct calls, before any period-wide judge spend: a 20-line script `work/q4_brief/judge_one_topic.py` that takes the topic lock (`wiley_evidence_monitor.period_lock("quarterly", "Q4 2026", topic)`), wraps the process in `BudgetWatch(15, …)`, then runs `judge_event_links_for_bundle("quarterly", "Q4 2026", topics=["Scientific Publishing"])` and `judge_event_window_for_bundle("quarterly", "Q4 2026", topics=["Scientific Publishing"])`, printing each call's return (`stats["proposed"]`, batches) and the ledger window before and after each. `evidence_run.judges` stays `pending` | $15 | 599 events; pilot rate would say $5 | the two dicts printed; the proposal count; two ledger figures (link Opus pass, window pass); duration | window judge: 599/15 = 40 batches; pilot 90 min for 2,700 rows → about 20 min |
| 4b | Owner sets the judges' cap for the whole stage from 4a: events scale linearly (14,334 remaining); the proposal rate is per topic, so the cap, not the rate, is the protection. Fallback trigger from §0 applies here | | 4a × 24 as the starting point | the cap written in this file | |
| 4c | `--stages judges --confirm-budget <4b>` (runs reconcile, decider, links, window for all topics; precedence is left off: `WILEY_PRECEDENCE_APPLY` unset). Scientific Publishing's rows are skipped as already judged; the decider's 9 Nov decisions are read, not re-asked (Jev cache) | owner's | 4b | exit 0; `judges done`; ledger window ≤ cap | window judge: 14,334/15 ≈ 956 batches; at the pilot's pace about 8 hours; links unknown |
| 5 | `--stages coverage --confirm-budget 3` | $3 | $0.60 for 17,466 Jev passage checks in October | exit 0; `coverage done`; `--status` shows all six stages done | minutes |
| 6a | Scientific Publishing's five scenarios, serial: `scripts/wiley_assess_scenario.py --cadence quarterly --period "Q4 2026" --topic "Scientific Publishing" --scenario "<name>" --confirm-budget 7` for AI-Powered Research Intelligence Emerging; Decentralized Validation and DAOs Disrupting Control; Legacy Publishing Model Under Pressure; Hybrid Open Access Models Fragmenting Market; Peer Review Systems Reaching Limits | $7 each | $2.56–$6.38 measured | exit 0 and the record's state (`ready`, `qualified` or `blocked`) printed; a `blocked` scenario is reported, not retried | pilot: 16–48 min each |
| 6b | The other 24 scenarios, same command, serial, smallest topic first: Patent Cliffs (Biosimilar Partnership Models; Ecosystem Business Models; Geopolitical Portfolio Resilience; Revenue Concentration Risk), U.S. Federal R&D Pullback (Open-Source and Multi-Stakeholder Governance Emerges; Collapse of Traditional Federal Research Infrastructure; International Bodies and Regional Clusters Fill U.S. Void; Political Centralization of Research Funding; Private Capital Drives AI Innovation Leadership), Quantum Advantage (Error Correction Unlocks Practical Applications; Logical Qubit Transition Reshapes Roadmaps; NISQ Limitations Sustain Classical Infrastructure; Open Ecosystems vs. Proprietary Platforms; Quantum-Native Models Disrupt Industries), Open Science Transition (Hybrid Models Gain Traction; Open Infrastructure Transformation; Proprietary Inertia Persists; Regulatory Transparency Mandates; Reputation Economy Emerges), Attacks on Expertise & Peer Review (Credibility Crisis from AI Operations & Security Gaps; Decentralized Verification Networks Challenge Centralized Authority; Hybrid Human-AI Validation Systems Emerge; Integrated Intelligence Networks Replace Traditional Peer Review; Quantum Verification & Predictive Expertise Markets) | $7 each | 6a measured | as 6a; two `blocked` in a row = stop and report | about a day serial |
| 7 | Build and release, runbook §4a's sequence with one addition: (i) unlock the narrative keys so the writers may rewrite text written on the 6 Oct assessments: the five bundle keys `strategic_overview`, `cross_cutting_themes`, `executive_decision_framework`, `exec_summary`, `expert_commentary` and the three topic keys `topic_briefing`, `strategic_recommendations`, `next_steps` for each of six topics (23 keys; `db.facade.toggle_brief_lock("quarterly", "Q4 2026", path=…, locked=False)` or the Quarterly Brief Editor); (ii) build with `WILEY_ASSESS_IN_BUILD=0` in the environment so the build never pays for a controller run: the Deliverables panel, cadence quarterly, "updates only", generate (`wiley_delivery_service.generate_bundle("quarterly", updates_only=True)` behind it), which runs the writers, the narrative review and the reviewer and renders; (iii) if the build ends `blocked` on `stale` scenarios, re-run those by name with the step 6 command and cap, then build again; (iv) the owner reads the deck preview and the reviewer's findings in the Quarterly Brief Editor and approves there (approval is the release gate); (v) download `/api/forecast/deliverables/bundle.pptx`, `.html`, `.docx` (cadence quarterly, updates only) | no cap exists for a build; $3–6 per build measured in Q3 and October; two builds expected | | `require_all_gates` passes (`wiley_delivery_service.py:591`); narrative review ends with no error; `forecast_bundle_review.status` approved with `approved_by` set; three files | build: minutes; the owner's read: an hour |

Under "Yes" in §0, step 7 runs after 6a instead of 6b, with the two code changes from §0 made first on the branch.

## 5. Cost, measured and estimated

| Item | Figure | Status |
|---|---|---|
| Extraction, remaining | $4.54 | script's estimate at the measured rate; confirmed by step 2 |
| Retrieval | $29 | estimate; provider fees outside the ledger |
| Link judge, Jev pass | ~$1.80 | derived from the measured Jev rate |
| Link judge, Opus pass | unknown; step 4a bounds it (at a 10% proposal rate about 185 batches of 40) | to be measured |
| Window judge | at most $125 at the pilot rate; step 4a measures | to be measured |
| Coverage | ~$1 | measured rate |
| Assessments, 29 scenarios | $74–$185 | measured per scenario |
| Builds (two) | $6–$12 | measured |
| **Range, excluding the Opus link pass** | **$115–$360**, the window judge the swing until 4a | |

Already spent on the Q4 brief's evidence: $130 (20–21 Oct), $8.14 (9 Nov). Chapters: $2.78 (9 Nov).

## 6. What this does not change

No judge, controller or writer decides differently. Under §0 "No" no gate changes; under "Yes" exactly the two named functions change. The forecasts of record and the chapters are untouched. The brief's locked prose is unlocked only at step 7, because new assessments make it stale by construction.

## 7. Risks

| Id | Risk | Mitigation |
|---|---|---|
| R1 | The window judge's real cost is far above the pilot rate | step 4a measures it on 599 events before 14,334 more; the §0 fallback trigger |
| R2 | A stage stops at its cap | the job resumes at that stage; the cap is raised only by the owner with the figure in hand |
| R3 | New assessments make the 17 Oct prose stale and the writers rewrite sixteen rounds of reviewed text | by design; the narrative review and the reviewer run on the new text; the owner reads before approval |
| R4 | A scenario's controller run ends `blocked` | reported in the brief's state words; two in a row stops step 6 |
| R5 | The build re-runs the controller on stale scenarios without a cap | `WILEY_ASSESS_IN_BUILD=0` at step 7; stale scenarios re-run by name under the step 6 cap |
| R6 | Cost attribution noise from the running service | serial steps; the window figure is an upper bound |
| R7 | An operator-side timeout kills paid work | every paid step detached; the budget cap, not the shell, stops it |

## 8. Acceptance

- AC1. `--status` shows all six stages `done` for the Q4 run (or, under §0 "Yes", the brief's state words name every scenario without a Q4 assessment).
- AC2. All 29 scenarios have a controller assessment with state `ready` or `qualified`, or the brief says which are `blocked` and why.
- AC3. `require_all_gates` passes on the export; the narrative review ends with no error; the reviewer's findings are decided; `forecast_bundle_review.approved_by` is set.
- AC4. Every step's measured cost and duration are in §5 and the total is within the caps the owner set.
- AC5. The runbook gains a subsection "4b. Running the evidence job stage by stage" with the §4 table and the measured figures, so Q1 2027 runs the same way.
