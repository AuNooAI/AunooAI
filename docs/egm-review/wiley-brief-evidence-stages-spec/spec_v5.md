# Wiley Q4 2026 brief: release decision and stage-by-stage evidence run

- Status: fifth cut, after the three Stage 7 critiques (design, structure, style); draft for review; nothing executed
- Date: 9 Nov 2026
- Owner: Oliver Rochford
- Author: Claude, the operator agent in the 9 Nov session
- Runbook: `docs/WILEY_QUARTERLY_RUNBOOK.md` (wileytest tree); its section 4a is "Regenerating a reviewed bundle"
- Earlier cuts in this folder: `spec_v1.md` to `spec_v4.md`; review reports beside them
- Companion: `../wiley-q4-report-spec/spec.md` (the chapter cycle that produced the six Q4 chapters on 9 Nov; its §16–§17 are the background). This document supersedes that spec's §17 recommendation to run the August code; that route is kept only as the fallback in §7.

## 0. The decision the owner makes before anything runs

Bold terms are defined in §1. The question:

**May the Q4 brief carry a topic whose scenarios have no Q4 assessment?**

| Answer | **No: keep the October rule** | **Yes: label the topics without a Q4 assessment** |
|---|---|---|
| What Wiley sees | Every scenario's status rests on events read and judged this quarter, with a written argument for each | The same for Scientific Publishing, the only topic with Q4 assessments; the other five topics marked "No verified assessment" / "Why not assessed". No controller assessment exists for Q4 at all today (the brief's payload has no `scenario_assessments`; checked 9 Nov), so those 24 scenarios are `missing`, and their prose, if left locked, is the 17 Oct text written on the October tracker scores that the October reviews found untraceable |
| Ready when | After steps 0–7 of §5: all six job stages, 29 assessments, build, review, approval. Elapsed machine time, serial: 17–33 hours (sum of §5 durations; two to four working days of 8 hours) | After steps 0–5 and 6.1, then the build: 11–14 hours (one to two working days) |
| Cost | $116–$543 (§6), plus two items not yet measured, reconcile and the link judge's Opus pass; step 4.1 bounds both | $61–$153 less: the 24 skipped assessments. The judges and the coverage still run for every topic, because the job runs them for all topics at once |
| Code change | None | One small change, reversible by reverting the branch: a scenario with no Q4 assessment makes the brief "qualified" instead of "blocked" (`bundle_state_from`), so it can be exported. Because the 24 are `missing`, not `stale`, the approval check for stale assessments (`frozen_stale_problems`) does not fire, and the publication's version check treats a topic with no record as legacy and passes its prose unchanged. Every other export check runs unchanged (§3) |
| Risk | Any stop leaves the brief unexportable until the next stage runs. The owner stopped this job once, on 21 Oct (the three 9 Nov stops were a brief build and two judge calls, not this job) | 24 of the 29 scenarios carry no Q4 argument, with a label, while their slides show Q4 event counts beside October prose; a reader may treat the label as a footnote |

**Recommendation: No.** The judges and the coverage run for every topic under either answer, so "Yes" saves only the assessments, $61–$153, and gives up traceability on 24 of 29 scenarios for it.

**Fallback trigger.** Step 4.1 measures the three judges on Scientific Publishing (599 events). The remaining five topics hold 14,335 events, about 24 times as many, so the stage's cost is about 24 × the 4.1 figure. If that exceeds $250, or if 24 × the 4.1 elapsed time exceeds a working day, stop and decide again with the figures in hand: $250 is the point at which the judges alone would carry the total past the top of the §6 range even with no stale re-runs. "Yes" is then the way to a brief this month.

Owner's answer: ______ (date ______)
Caps confirmed or changed (§5): ______

## 1. Words used in this document

- **Brief**: the cross-topic half of the quarterly deliverable: executive summary, quarterly letter, strategic overview, cross-cutting themes, decision framework, expert commentary, and per topic the tracked-scenario assessments. The code calls it the bundle; code identifiers keep that word. Stored as one row per period in `forecast_bundle_synthesis` (its `payload`).
- **Chapters**: the six topic chapters, produced separately by the chapter cycle on 9 Nov. Not touched here.
- **Forecast of record**: the one Three Horizons run per topic (21 Sep 2026) that scenario tracking reads from. Three Horizons is the forecasting frame: scenarios in three time horizons.
- **Scenario**: one of the 29 named futures across the six topics (Appendix B). Its **assessment** is the controller's written, checked argument for the quarter, with a **state**: `ready` (argument checked, no open issue), `qualified` (checked, with a stated limitation), `blocked` (a check failed), `missing` (none yet), `stale` (the evidence changed since it was written).
- **Evidence job**: the six-stage job (code committed 21 Oct 2026) that builds the evidence behind the brief. Stages, in order: `protocols` (what would confirm or counter each scenario), `embed_rejects` (re-admit window articles the ingest rejected whose text embeds close to a scenario), `extraction` (read every window article; one row per event into `extracted_events`), `retrieval` (search for and against each scenario; its hits are extracted in the same stage), `judges` (reconcile, decider, link judge, window judge; precedence is a fifth, off), `coverage` (which protocol conditions each scenario's evidence covers). Progress is one record per period, `evidence_run`, in the brief's payload.
- **Judges**: **reconcile** (group rows that describe the same real-world event and merge them, with the Opus 5 event judge deciding the groups in batches of 20); the **decider** (duplicate check: are two remaining rows the same event); the **link judge** (does an event confirm or counter a scenario; a Jev pass proposes, an Opus pass decides); the **window judge** (did the event happen inside the quarter's evidence window, or is it historical); **precedence** (was the development announced before the window; proposals only, applied only when `WILEY_PRECEDENCE_APPLY=1`; left off for Q4).
- **Gate**: a code check that refuses the export while its condition is unmet. The brief passes through several: the coverage-stage gate, the handoff gate, the protocol-ledger gate, the undecided-link gate, the link audit, the narrative checks, and the release state.
- **Models**: Opus 5 and Sonnet 5.5 (Anthropic, on Bedrock), Kimi K2.5 (Moonshot, on Bedrock), **Jev** (TypeSafe's small decision model, called per question, about $0.000025 a call; used for the decider, the link proposals, the article screen and the passage checks).
- **Controller**: `wiley_assessment_controller.assess_scenario`, the per-scenario researcher and writer: it searches for support, for challenge and for new material, captures source text into an evidence pack, writes the argument, checks it in code, repairs it at most twice.
- **Narrative review**: `review_and_repair`, the brief's prose gate: a code check (the preflight) that every date, figure, count, actor and key signal in the prose is in the judged events, then a judge that must quote the sentence it objects to, then at most two targeted repairs.
- **Reviewer**: the Opus 5 review agent that reads the finished brief; the owner accepts or dismisses each finding.
- **Cross-format check**: code that the deck, the HTML and the Word file carry the same text.
- **Status text**: the words the brief prints beside each scenario's state (`STATE_WORDS` in `app/services/wiley_publication.py:58–66`: "No verified assessment", "Assessment out of date", and so on).
- **Cap**: a dollar limit passed as `--confirm-budget USD`; the process reads its own spend from the usage ledger once a minute and stops itself when spending reaches the cap, so a cap can be overshot by up to a minute of calls (five parallel Opus batches for the window judge). The ledger counts every non-Nova call on the site in the window, so the site's own traffic can trip a cap early; on a stop, read the ledger by `use_case` before raising it. **Query quota**: a count of searches per scenario per provider (not money).
- **Three ledgers**, kept apart: the **usage ledger** (`llm_usage_log`, what every model call cost), the **search ledger** (which searches ran for which scenario), the **narrative ledger** (the judged events the writers may cite).
- **Background jobs**: the forecast tracker, the weekly evidence monitor, the report engine worker. Their switches and state are a fact row in §4.
- **The October rule**: the 21 Oct commit's principle, "refuse what cannot be traced". Where the code enforces it is a fact row in §4.
- **Pilots**: the window-judge pilot (19–20 Oct, on a copy of wileytest: 2,700 rows, 90 minutes, about $25 per 3,000 events) and the controller pilot (same days: $2.56–$6.38 and 16–48 minutes per scenario).
- **Places**: the live Wiley site, `/home/orochford/tenants/wileytest.aunoo.ai`, where every command runs; its git working copy, `/home/orochford/tenants/wileytest.aunoo.ai.q4`, branch `q4-cycle`, where code is committed and from which it is copied to the live site; this document's repository, the bugfixing tree.

## 2. Problem and purpose

The brief is unexportable. Its gates read the evidence run of 20–21 Oct, which stopped at extraction when the owner interrupted it to stop spending; retrieval, judges and coverage never ran, and the coverage-stage gate refuses any export until they have. On 9 Nov three attempts to get past that each stopped: a brief build that started the decider without a cap (stopped by the operator at $0.66); the decider run to its end (1 h 54 min, $7.33 including that $0.66) followed by the same refusal, because coverage had never run; and the link judge, killed at 25 minutes by the operator's own command timeout. Spend on the brief's evidence so far: $130 on 20–21 Oct, $8.14 on 9 Nov. The six chapters, by contrast, were produced on 9 Nov for $2.78 by a cycle that runs one stage at a time with a cap and a printed cost.

This document does two things. It puts the one decision the owner must make first (§0). And it lays out how to run the existing evidence job to the end the way the chapter cycle ran: one stage at a time, each with a cap, an expected result and a measured cost written down before the next stage starts. It adds no new code path and does not change the job's state record.

## 3. Goals and non-goals

Goals: all six job stages `done` for Q4 2026; a controller assessment for each of the 29 scenarios; one brief built, reviewed by the narrative review and the reviewer, read and approved by the owner, exported in the three formats; every step's cost and duration measured and written into §6 and the runbook.

Non-goals: no judge, controller or writer decides differently; no gate is removed; under §0 "No" no gate changes, under "Yes" exactly one function changes (`bundle_state_from`) and the coverage-stage gate, the handoff gate, the protocol-ledger gate, the undecided-link gate and the link audit run as they stand; the forecasts of record and the chapters are untouched; the brief's locked prose is unlocked only at step 7, because new assessments make it stale by definition. `WILEY_ASSESS_IN_BUILD=0` is set for the Q4 build and reverted after the release, so a Q1 2027 build behaves as the code intends.

## 4. Facts established on 9 Nov

| Question | Answer | Where checked |
|---|---|---|
| State of the Q4 run | run id `96354aee…`, topics: all six. `protocols` done, `embed_rejects` done (20 Oct); `extraction` `failed` ("Interrupted at user request to preserve work and stop spending", 21 Oct 08:40); `retrieval`, `judges`, `coverage` pending | `scripts/wiley_evidence_run.py --period "Q4 2026" --status` |
| Does the job resume | Yes: `run_evidence_job` (`app/services/wiley_evidence_search.py:4182`) runs the stages in order, skips a stage marked `done`, re-runs one marked `failed`, and resumes at the first unfinished one (`:4226`). The script's `--stages` runs one stage; `--confirm-budget` is the cap | code |
| What extraction read and cost | 58,463 articles for $77.29 on Kimi K2.5, the measured `read_article` rate (`app/services/wiley_run_budget.py:31`), inside $85 of Kimi calls that day and $130 of all model calls on the site that day. The script's estimate prints 3,434 articles still to read, $4.54; how `_estimate` reaches 3,434 is not shown by the script, so step 2's result confirms it | `--estimate`; usage ledger 20–21 Oct |
| Is the paid extraction kept on resume | Yes while the same run is resumed: extraction checkpoints are per run id (`wiley_extraction_batches`, migration `ev_010`; `_stage_extraction`, `wiley_evidence_search.py:3919–3921`). `--new-run` mints a new id and discards them: do not use it for Q4 | code |
| Events in the period | 19,765 rows; 4,828 merged away (4,746 by the 9 Nov decider, 82 earlier); 14,937 live; 14,934 live and either selected for the deck or historical (the link judge's set); 12,813 live and selected for the deck (the window judge's set). Live and judgeable by display topic: Attacks on Expertise & Peer Review 4,821; Open Science Transition 3,271; Quantum Advantage 2,866; U.S. Federal R&D Pullback 2,461; Patent Cliffs 916; Scientific Publishing 599 | `SELECT … FROM extracted_events WHERE period_label='Q4 2026' …` (Appendix B) |
| Link judge: two tiers | Jev scores every live event against every scenario of its topic; each call asks both whether the event confirms and whether it counters the scenario (73,754 event–scenario pairs; about $1.80). Only proposals with probability ≥ 0.6 (`_LINK_MIN`, `app/services/wiley_event_extraction.py:4671`) go to the Opus 5 link judge in batches of 40 (`_LINK_JUDGE_BATCH`, `:4742`; agent file `data/auspex/agents/wiley_link_judge_agent.md`, reply limit 8,000 tokens). The Opus cost depends on the proposal count, unmeasured. Jev runs first inside the same function, so the count exists before Opus is called, but the operator sees it only when the function returns: the cap in step 4.1 is the protection | `judge_event_links_for_topic`, `wiley_event_extraction.py:4790–4900` |
| Window judge | Opus 5 (`wiley_window_judge_agent.md`, reply limit 6,000 tokens), rows selected for the deck only (12,813), batches of 15 at concurrency 5. The pilot took 90 minutes for 2,700 rows. The `judge_event` rate, $25 per 3,000 events (`wiley_run_budget.py:33`), is the pilot's, so $107 for 12,813 rows is an upper bound, not a measurement. A row is not re-judged only when it already holds an applied `in_window` or `historical` ruling for the same window and the same text; `unknown` rulings, hand-set rows, protected `date_basis` rows and rows whose text reconcile or the decider changed are judged again. Reconcile itself is Opus 5 (`wiley_event_judge_agent.md`, batches of 20) and is unpriced; step 4.1 measures it | `judge_event_window_for_bundle`, `wiley_event_extraction.py:5141–5190, 5267–5302`; reconcile `:4115–4167` |
| Which assessment the brief reads | The controller's (§1). CLI: `scripts/wiley_assess_scenario.py --cadence quarterly --period "Q4 2026" --topic <display topic> --scenario <name> --confirm-budget <USD>`; exit 0 written, 1 did not finish, 2 no brief row, 3 an analyst lock covers the record. $2.56–$6.38 per scenario in the controller pilot. `scripts/wiley_recover_and_assess.py assess` is the Forecast Tracker's article-scoring assessment, a different record, not used here | script docstrings |
| Can retrieval be skipped | No: `earlier_stage_problem` (`wiley_evidence_search.py:4134`) refuses `judges` while `retrieval` is pending, and `_protocol_ledger_gate` (`app/services/wiley_evidence_gates.py:680–690`) fails every scenario with no search ledger. Retrieval extracts its own hits inside its stage, so step 2 does not re-run after step 3 | code |
| How brief prose is checked | It cites events by name; the narrative review (§1) is its gate. The chapter cycle's numbered-citation gate does not apply | runbook lines 112–135 |
| What clears the approval | Every brief build, by design (`clear_release_approval`, `app/services/wiley_delivery_service.py:1450–1470`); the owner approves once at the end | code |
| Does a build pay for assessments | Yes unless told not to: `_prepare_assessments` (`app/services/wiley_bundle_supervisor.py:839`, on by default) hands every `missing`, `stale` or temporarily blocked scenario to the controller, up to three passes, with no cap. `WILEY_ASSESS_IN_BUILD=0` turns it off, read by the web service's own process (the build runs inside the service), so it goes into the service unit and `.env` with a restart. The build also runs the decider over open pairs before the assessments, uncapped, whatever that flag says | code |
| Do controller runs stale their neighbours | Yes: a run adds event rows and judges them against every scenario of its topic, so scenarios assessed earlier in the same topic go `stale` (`_stale_map`, `wiley_bundle_supervisor.py:689`); in-build this is handled by up to three passes. The per-scenario CLI does not refresh coverage afterwards; in-build `_refresh_after_controller` (`:956`) rewrites coverage from the ledger. So after step 6 the coverage stage runs again | code |
| Do Q4 controller assessments exist today | No: the brief's payload has no `scenario_assessments` key; all 29 are `missing`. The "6 Oct assessments" are the Forecast Tracker's article scores in `forecast_assessments`, a different record | `forecast_bundle_synthesis` payload, 9 Nov |
| Where the October rule is enforced | `_coverage_stage_gate` (`wiley_evidence_gates.py:505–518`): no export while the run's coverage stage is not `done`. `bundle_state_from` (`wiley_bundle_supervisor.py:1395–1410`): the brief is `blocked` while any scenario is `blocked`, `missing` or `stale` | code |
| Are the background jobs off | Yes since 9 Nov 10:45: `FORECAST_TRACKER_AUTO_RUN=0`, `WILEY_EVIDENCE_MONITOR_ENABLED=0`, `TOPIC_REPORT_MONITORING_WORKER_ENABLED=0` in the service unit and `.env`; the journal shows "Forecast tracker auto-run disabled"; `--status` shows no runner holding the period lock | journal; `--status` |
| Spend so far on the brief's evidence | 20–21 Oct $130 (all model calls on the site that day). 9 Nov $8.14: decider $7.33 (376,922 undecided event pairs examined; 151,280 recorded as distinct, 4,746 merged, 3,127 kept apart for lack of a sure answer; the rest were settled by an earlier merge in the same pass), link judge Jev pass $0.81 (killed at 25 min, partial) | usage ledger by time window |

## 5. The plan: run the existing job one stage at a time, each with a cap and an expected result

Operating rules. Every command runs from the live site as `sudo -u orochford env PYTHONPATH=. .venv/bin/python …`. Every paid step runs detached (`nohup setsid … > work/q4_brief/<step>.log 2>&1 &`); the operator reads `--status` and the log; the cap stops the process itself, so detachment loses nothing. Steps run serially. After each step the operator reads the usage ledger for the step's time window (the running site's own calls fall in the same window, so the figure is an upper bound) and writes cost and duration into §6 before the next step. `--new-run` is not used.

| Step | Command (from the live site) | Cap | Basis | Expected result | Duration |
|---|---|---|---|---|---|
| 0 | Owner answers §0 and confirms the caps | | | §0 filled in | |
| 1 | Commit the deployed evidence code in the working copy (Appendix A) | | | `git status` clean for those paths; `cmp` equal to the live site | minutes |
| 2 | `scripts/wiley_evidence_run.py --period "Q4 2026" --stages extraction --confirm-budget 8` | $8 | 3,434 × $77.29/58,463 = $4.54 | exit 0; `--status` shows `extraction done`; ledger ≤ $8 | 191 batches of 18 articles; under an hour at October's pace (about 3,300 batches in 12 hours) |
| 3 | `scripts/wiley_evidence_run.py --period "Q4 2026" --stages retrieval --confirm-budget 40` | $40 | 29 scenarios × $1 (the script's rate, `wiley_run_budget.py`); query quota per scenario per intent: newsfirehose 8, thenewsapi 4, brightdata 1 | exit 0; `retrieval done`; Bright Data dashboard shows at most 58 queries (29 × 1 × 2 intents) against the host's 150-a-day quota | unmeasured; the stage has never run |
| 4.1 | `work/q4_brief/judge_one_topic.py` (Appendix C): reconcile, then link judge, then window judge on Scientific Publishing only, by direct call, with the usage ledger installed, under the topic lock and a $20 cap. `evidence_run.judges` stays pending | $20 | 599 events; pilot rate says $5 for the window judge; reconcile and the Opus link pass unpriced | exit 0 only if no returned dict has an `error` key and the window result has no failed batches or missing verdicts; the three return values printed (reconcile groups and merges, proposal count, window batches); three ledger figures; duration | window judge: 599/15 = 40 batches, about 20 minutes at the pilot's pace; reconcile and links unknown |
| 4.2 | Owner sets the cap for the whole judges stage from 4.1 (× 24 by events; the Opus share differs by topic, so the cap limits spend, not the estimate) and checks the §0 trigger | | | the cap written in §0 | |
| 4.3 | `scripts/wiley_evidence_run.py --period "Q4 2026" --stages judges --confirm-budget <4.2>` (reconcile, decider, link judge, window judge for all topics; precedence off) | 4.2 | 4.1 × 24, plus the decider's new pairs (Jev, from the events steps 2–3 added; the 9 Nov decisions come from the Jev cache) | exit 0; `judges done`; Scientific Publishing's already-ruled rows skipped, its changed rows re-judged (small, not zero); ledger ≤ cap | window judge: 12,214 remaining rows / 15 ≈ 814 batches, about 7 hours at the pilot's pace; reconcile and link judge from 4.1 × 24 |
| 5 | `scripts/wiley_evidence_run.py --period "Q4 2026" --stages coverage --confirm-budget 3` | $3 | $0.60 for 17,466 Jev passage checks in October | exit 0; `--status` shows all six stages done | minutes |
| 6.1 | `scripts/wiley_assess_scenario.py --cadence quarterly --period "Q4 2026" --topic "Scientific Publishing" --scenario "<name>" --confirm-budget 7`, once per scenario (Appendix B), serial | $7 each | $2.56–$6.38 in the controller pilot | exit 0 and the state printed (`ready`, `qualified` or `blocked`); a `blocked` scenario is reported, not retried | 16–48 min each: 1.5–4 hours |
| 6.2 | The same for the other 24 scenarios (Appendix B), smallest topic first | $7 each | 6.1 measured | as 6.1; two `blocked` in a row stops the step | 6.5–19 hours |
| 6.3 | After each topic's scenarios: read the stale map (`work/q4_brief/stale_map.py`, a read-only call to `_stale_map`) and re-run only that topic's `stale` scenarios with the 6.1 command, at most two passes per topic; report what is still stale and move on | $7 each | one controller run stales its siblings (§4) | each topic ends with its scenarios `ready` or `qualified`, or the stale ones named | up to one more run per scenario |
| 6.4 | `work/q4_brief/decide_pairs.py`: `decide_duplicates_for_bundle("quarterly", "Q4 2026")` under the usage ledger and a $10 cap, so the build's own decider has nothing open to pay for | $10 | the controller runs added rows; the 9 Nov decider cost $7.33 for 376,922 pairs | `open` and `merged` printed; exit 0 | minutes to an hour |
| 6.5 | `scripts/wiley_evidence_run.py --period "Q4 2026" --stages coverage --force --confirm-budget 3`: coverage again, now over the events the controller runs added | $3 | as step 5 | exit 0; `coverage done` with a later timestamp | minutes |
| 7 | Build and release, steps 7.1–7.7 below | none exists for a build; $3–6 each measured for writers and reviewer; two expected | | `require_all_gates` passes; narrative review ends with no error; `forecast_bundle_review.approved_by` set; the approval's reviewed hash equals the downloaded files' publication hash; three files | build minutes; the owner's read about an hour |

Step 7 in full (the runbook's section 4a, with the additions marked):
- 7.1 The operator sets `WILEY_ASSESS_IN_BUILD=0` in the wileytest service unit and `.env` and restarts the site when quiet (`scripts/restart_when_quiet.sh --check wileytest`, then without `--check`), so the build, which runs inside the web service, never pays for a controller run. Expected: the journal shows the restart; the flag is in both files. (Addition.)
- 7.2 The operator unlocks the 23 narrative keys so the writers may rewrite text written on the October tracker scores: the five brief-level keys `strategic_overview`, `cross_cutting_themes`, `executive_decision_framework`, `exec_summary`, `expert_commentary` on the synthesis row (`db.facade.toggle_brief_lock("quarterly", "Q4 2026", path=<key>, locked=False)`, or the Quarterly Brief Editor's lock toggles), and `topic_briefing`, `strategic_recommendations`, `next_steps` on each of the six topics' assessment rows (the editor's topic lock toggle, `patch_topic_summary_field(..., lock=False)`). Expected: `locked_keys = []` on the synthesis row and `summary_locked_keys = []` on all six assessments.
- 7.3 The operator builds: Deliverables panel, cadence quarterly, "updates only" (which affects only the prior-period comparison), generate (`wiley_delivery_service.generate_bundle("quarterly", updates_only=True)` behind the button). The build runs the decider over open pairs (none after 6.4), the writers, the narrative review and the reviewer, and renders. Expected: the build ends `ready` or `qualified`; the ledger shows $3–6.
- 7.4 If the build ends `blocked` on `stale` scenarios, the operator re-runs those by name with the 6.1 command and cap, repeats 6.4 and 6.5, then 7.3. Exception path, bounded at one repeat; beyond that, stop and report. (Addition.)
- 7.5 The operator downloads `/api/forecast/deliverables/bundle.pptx`, `.html` and `.docx` (cadence quarterly, updates only); each response carries the publication hash in `X-Publication-Hash`. Expected: three files whose text agrees (the cross-format check runs in the render), one hash.
- 7.6 The owner reads the three files and the reviewer's findings in the Quarterly Brief Editor. For each finding of severity `error`, the owner either regenerates that stage in the editor (which clears the approval and re-runs the narrative review; then 7.5 again) or overrides the finding by name (`override_reviewer`, recorded). Expected: no undecided `error` finding.
- 7.7 The owner approves in the editor; `approve_release` records the hash of the files read. Expected: `forecast_bundle_review.status` approved, `approved_by` set, `release_approval.reviewed_hash` equal to the downloaded files' hash. Approval is the release gate. Afterwards the operator reverts `WILEY_ASSESS_IN_BUILD` (§3).

Under §0 "Yes", step 7 runs after 6.1, 6.3 for that topic, 6.4 and 6.5, with the one code change made first on the branch.

## 6. Cost and duration, by step

| Step | Estimate | Cap | Measured cost | Measured duration | Note |
|---|---|---|---|---|---|
| 2 extraction | $4.54 | $8 | | | script's estimate at the measured rate |
| 3 retrieval | $29 | $40 | | | provider fees outside the ledger |
| 4.1 judges, one topic: reconcile (Opus) | unknown | $20 total | | | groups among 599 rows |
| 4.1 judges, one topic: Jev | ~$0.07 | | | | 599 × 5 pairs |
| 4.1 judges, one topic: Opus link pass | unknown | | | | proposal count unknown |
| 4.1 judges, one topic: window | ~$5 at the pilot rate | | | | 599 rows |
| 4.3 judges, all topics: reconcile (Opus) | unknown; 4.1 × 24 | 4.2 | | | |
| 4.3 judges, all topics: decider, new pairs | small; Jev-priced | | | | new events × topic rows; 9 Nov decisions cached |
| 4.3 judges, all topics: Jev link pass | at most ~$1.75 | | | | 73,754 pairs; the 9 Nov partial pass is cached |
| 4.3 judges, all topics: Opus link pass | unknown; at a 10% proposal rate about 185 batches of 40, cost per batch unmeasured | | | | step 4.1 gives the per-batch figure |
| 4.3 judges, all topics: window | at most $102 at the pilot rate | | | | 12,214 remaining rows |
| 5 coverage | ~$0.60 | $3 | | | October: $0.60 for 17,466 checks |
| 6.1 assessments, 5 | $13–$32 | $7 each | | | controller pilot |
| 6.2 assessments, 24 | $61–$153 | $7 each | | | |
| 6.3 stale re-runs | up to the same again: $0–$185 | $7 each | | | at most two passes per topic |
| 6.4 decider after the controller runs | small; Jev-priced | $10 | | | |
| 6.5 coverage again | ~$0.60 | $3 | | | |
| 7 builds, two | $6–$12 | none | | | Q3 and October measurements |
| **Total, excluding reconcile and the Opus link pass** | **$116 with the window judge at $0 and no stale re-runs; $543 with the window judge at the pilot rate and every scenario re-run once** | | | | 4.1 bounds reconcile and the link pass |

Already spent on the brief's evidence: $130 (20–21 Oct), $8.14 (9 Nov). Chapters: $2.78 (9 Nov).

## 7. Alternatives considered

- A per-topic orchestrator with per-topic stage records in `evidence_run` (this spec's first cut). Rejected: the job already resumes by stage; a per-topic record on the Q4 run would have minted a new run id and discarded the paid extraction.
- The chapter cycle's numbered-citation gate over the brief's prose. Rejected: brief prose cites events by name, and the narrative review already checks it.
- A code pre-filter for the window judge from the extractor's own `date_basis`. Rejected: it would let the extractor decide what the judge was built to check. The count of events with an explicit date is still worth one query, for information.
- A Sonnet 5.5 versus Opus 5 agreement study on the link judge. Rejected: the agent file fixes the model, and nothing in the requirement asks for a model study. If step 4.1 shows the link judge is the cost centre, a model change is proposed then, as a judge change.
- Running the 4 Aug code as it was (the companion spec's §17 Route A): a brief in the Q3 format for $3–6 with the October assessments. Not this document's route; it remains the fallback if the owner wants a brief before the job finishes.
- The "Yes" release policy: decided in §0.

## 8. Risks

| Id | Risk | Mitigation |
|---|---|---|
| R1 | The window judge's real cost is above the §0 trigger when scaled | step 4.1 measures it on 599 events before 12,214 more; the trigger stops the stage |
| R2 | A stage stops at its cap | the job resumes at that stage; the owner raises the cap with the figure in hand |
| R3 | New assessments make the 17 Oct prose stale and the writers rewrite sixteen rounds of reviewed text | accepted: the rewrite is the point; the narrative review and the reviewer run on the new text and the owner reads it before approval |
| R4 | A scenario's controller run ends `blocked` | reported in the status text; two in a row stops step 6 |
| R5 | The build re-runs the controller on stale scenarios, or the decider on new pairs, without a cap | `WILEY_ASSESS_IN_BUILD=0` in the service unit before the build (7.1); stale scenarios re-run by name under the 6.1 cap (6.3, 7.4); the decider run capped at 6.4 so the build's own has nothing open |
| R6 | Cost attribution noise from the running site | serial steps; the window figure is an upper bound |
| R7 | An operator-side timeout kills paid work | every paid step detached; the cap stops it |
| R10 | A provider outage (Jev unavailable, a model reply that is empty) fails a stage or a controller run | both are resumable with the same cap; the stage record says which batch failed |
| R11 | The site's own traffic trips a cap early | read the ledger by `use_case` before raising the cap (§1, Cap) |
| R8 | Security | no new network surface or data path; the only external calls are the existing search providers under their query quotas and the model providers under the caps |
| R9 | Scale | the window judge's 814 remaining batches are the long pole (about 7 hours); every other stage scales linearly with events or scenarios now that the decider has run |

## 9. Acceptance

- AC1. `--status` shows all six stages `done` for the Q4 run.
- AC2. All 29 scenarios have a controller assessment in state `ready` or `qualified`, or the brief's status text says which are `blocked` and why; under §0 "Yes", the 24 scenarios without a Q4 assessment carry "No verified assessment" and the brief is `qualified`; the coverage stage has still run for every topic.
- AC3. `require_all_gates` passes on the export; the narrative review ends with no error; the owner has regenerated or overridden each `error` finding of the reviewer; `forecast_bundle_review.approved_by` is set and `release_approval.reviewed_hash` equals the downloaded files' publication hash.
- AC4. Every step's measured cost and duration are in §6 and the total is within the caps the owner set.
- AC5. The runbook gains a subsection "4b. Running the evidence job stage by stage" holding the §5 table and the §6 figures, so Q1 2027 runs the same way.

## Appendix A. Files committed at step 1

In the working copy (`/home/orochford/tenants/wileytest.aunoo.ai.q4`, branch `q4-cycle`), copied from the live site and `git add`ed before any change: `app/services/wiley_evidence_search.py`, `app/services/wiley_event_extraction.py`, `app/services/wiley_evidence_gates.py`, `app/services/wiley_evidence_state.py`, `app/services/wiley_assessment_controller.py`, `app/services/wiley_publication.py`, `app/services/wiley_run_budget.py`, `app/services/wiley_bundle_supervisor.py`, `app/services/wiley_delivery_service.py`, `app/services/wiley_narrative_review.py`, `app/tasks/wiley_evidence_monitor.py`, `scripts/wiley_evidence_run.py`, `scripts/wiley_assess_scenario.py`, `alembic/versions/ev_001…ev_010`, `alembic/versions/rt_001`, `rt_002`. Check: `cmp` of each against the live site reports no difference.

## Appendix B. Topics and their 29 scenarios

| Display topic | Live judgeable events | Scenarios |
|---|---|---|
| Scientific Publishing | 599 | AI-Powered Research Intelligence Emerging; Decentralized Validation and DAOs Disrupting Control; Legacy Publishing Model Under Pressure; Hybrid Open Access Models Fragmenting Market; Peer Review Systems Reaching Limits |
| Patent Cliffs | 916 | Biosimilar Partnership Models; Ecosystem Business Models; Geopolitical Portfolio Resilience; Revenue Concentration Risk |
| U.S. Federal R&D Pullback | 2,461 | Open-Source and Multi-Stakeholder Governance Emerges; Collapse of Traditional Federal Research Infrastructure; International Bodies and Regional Clusters Fill U.S. Void; Political Centralization of Research Funding; Private Capital Drives AI Innovation Leadership |
| Quantum Advantage | 2,866 | Error Correction Unlocks Practical Applications; Logical Qubit Transition Reshapes Roadmaps; NISQ Limitations Sustain Classical Infrastructure; Open Ecosystems vs. Proprietary Platforms; Quantum-Native Models Disrupt Industries |
| Open Science Transition | 3,271 | Hybrid Models Gain Traction; Open Infrastructure Transformation; Proprietary Inertia Persists; Regulatory Transparency Mandates; Reputation Economy Emerges |
| Attacks on Expertise & Peer Review | 4,821 | Credibility Crisis from AI Operations & Security Gaps; Decentralized Verification Networks Challenge Centralized Authority; Hybrid Human-AI Validation Systems Emerge; Integrated Intelligence Networks Replace Traditional Peer Review; Quantum Verification & Predictive Expertise Markets |

Source: `latest_protocols("quarterly", "Q4 2026")`; event counts from `extracted_events` (live, deck-included or historical), 9 Nov.

## Appendix C. Step 4.1: `work/q4_brief/judge_one_topic.py`

Committed on the branch before it runs. The preamble is the one `scripts/wiley_evidence_run.py` uses (lines 36–44 and 63–69): change to the site's directory, put it on `sys.path`, load its `.env` before any `app.services` import, install the usage ledger. Without the ledger install, no call is logged and the cap never trips.

```python
"""Judge one topic's events by direct call: reconcile, links, window; ledger on, topic lock, cap."""
import asyncio, json, os, sys, time
ROOT = "/home/orochford/tenants/wileytest.aunoo.ai"
os.chdir(ROOT); sys.path.insert(0, ROOT)
from dotenv import load_dotenv; load_dotenv(os.path.join(ROOT, ".env"))
from app.services.llm_usage_logger import install, spend_since; install()
from app.tasks.wiley_evidence_monitor import period_lock
from app.services.wiley_run_budget import BudgetWatch
from app.services.wiley_event_extraction import (reconcile_events_for_bundle, judge_event_links_for_bundle,
                                                 judge_event_window_for_bundle)

TOPIC = sys.argv[1] if len(sys.argv) > 1 else "Scientific Publishing"
CAP = float(sys.argv[2]) if len(sys.argv) > 2 else 20.0

def bad(result) -> bool:
    if isinstance(result, dict) and "error" in result:
        return True
    return any(isinstance(v, dict) and ("error" in v or v.get("failed_batches") or v.get("missing_verdicts"))
               for v in (result.values() if isinstance(result, dict) else []))

async def main() -> int:
    with period_lock("quarterly", "Q4 2026", TOPIC) as held:
        if not held:
            print("another runner holds the lock"); return 2
        watch = BudgetWatch(CAP, spend_since); watch.start()
        try:
            rc = 0
            for name, fn in (("RECONCILE", reconcile_events_for_bundle), ("LINKS", judge_event_links_for_bundle),
                             ("WINDOW", judge_event_window_for_bundle)):
                t0 = time.time(); start = time.time()
                out = await fn("quarterly", "Q4 2026", topics=[TOPIC])
                print(name, round(time.time() - t0), "s", "spend this call $%.2f" % spend_since(start),
                      json.dumps(out, default=str)[:700])
                if bad(out):
                    rc = 1
            return rc
        finally:
            watch.stop()

sys.exit(asyncio.run(main()))
```

Expected result: three lines, none with an `error` key, the link line's `proposed` count and the window line's batch count readable, a spend figure on each line, exit 0. The same preamble serves `stale_map.py` (step 6.3, a read-only call to `wiley_bundle_supervisor._stale_map`) and `decide_pairs.py` (step 6.4, `decide_duplicates_for_bundle` under the cap). Two points the design critique raised stand: the topic lock protects only against a concurrent monitor or controller, both off, and does not and need not exclude the later period-wide stage; `BudgetWatch`'s constructor arguments are as the two scripts use them and are checked against `wiley_run_budget.py` when the script is committed.
