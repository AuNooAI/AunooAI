# The Wiley quarterly pipeline as built (wileytest, 16 Nov 2026)

This document says what the code on wileytest does today, stage by stage, and what the code, its
docstrings and its commits say about why. I wrote it by reading the code in the live tree
`/home/orochford/tenants/wileytest.aunoo.ai`. Every statement cites a file and line. Paths are relative
to that tree unless a path says otherwise.

It describes, it does not propose. Where I could not establish something from the code or the data,
it says **not established**.

**Review.** An independent fact-check on 16 Nov re-read every citation and recomputed the tables from
the database and the frozen record. It found eight errors in the first version, mostly in the causal
claims (sections 1.6, 1.7, 2, 3, 4, 5 and 9). A second fact-check found that the settle pass was not the cause of the `qualified` states and that the
judge does see Jev's score for Jev's own proposals; both are corrected. This version corrects them; I re-checked the three largest
corrections myself (the controller's own coverage, the audit's scope, the settle pass). Line numbers may
still drift by a few lines.

## 0. The two documents that describe the process, and how old they are

- `docs/WILEY_QUARTERLY_RUNBOOK.md` is the operating procedure. It was written on 15 Oct 2026 and last
  changed on 17 Oct (`f79e59bb`). It describes the process before the 21 Oct rebuild, so it does not
  mention the evidence job, the protocols, the coverage ledger or the publication snapshot.
- `docs/TOPICS_FORECAST_REPORTS_SPEC.md` is the design reference the runbook points to.

The runbook's own summary of the job (lines 13–21): a quarter produces four things that must point at
the same forecast run per topic:

| Object | Where it lives |
|---|---|
| Forecast: a Three Horizons run, 12–14 raw scenarios per topic | `future_horizons_runs` |
| Deck overlay: folds the raw scenarios into the 4–5 that Wiley sees | `data/wiley_horizons/*_deck_overlay.json` |
| Assessment: how the forecast is tracking against the articles since | `forecast_assessments`, `forecast_scenario_verdicts`, `forecast_article_verdicts` |
| Deliverables: the quarterly bundle and the topic report deck | `forecast_bundle_synthesis`, `forecast_bundle_review`, a render cache |

How the quarters have run (runbook lines 27–31): Q3 forecasts on 3 Aug, assessed on 3–4 Aug, bundle on
4 Aug. The Q4 forecasts were made on 21 Sep, assessed on 6 Oct over 97–366 articles per topic, and the
bundle was built on 8 Oct.

## 1. The brief's evidence job (added 17–21 Oct 2026)

**What it is.** `scripts/wiley_evidence_run.py` runs `run_evidence_job` (`app/services/wiley_evidence_search.py:4198`).
The job runs six stages in a fixed order and records each one in the bundle payload's `evidence_run` section,
so a crash resumes at the first stage that did not finish (`:4246-4284`). Re-running a stage sends every
later stage back to pending (`:4255-4265`). A failed stage stops the job (`:4278-4283`).

The order is protocols → embed_rejects → extraction → retrieval → judges → coverage (module docstring,
`:25`).

**Why it exists.** The module docstring (`wiley_evidence_search.py:1-24`) says: "Before 17 Oct 2026 the only
evidence the bundle saw was whatever the topic's keyword collection happened to bring in. Nothing searched
for signs that a scenario was failing, and nothing recorded what had been searched." The job adds four
things: a written evidence protocol per scenario, a directed search in both directions, a ledger of every
query, and a checkpointed run.

### 1.1 Stage `protocols`: one search plan per scenario, written by a model

- `build_protocols` (`:1472`). One model writes each scenario's protocol from the forecast text and the
  deck overlay. The protocol holds the claim, its parts, and the conditions that would support or
  challenge it, each with 3–5 search queries. A second model checks it against the forecast text.
- Rows go into `wiley_evidence_protocols`, versioned per period. The protocol also fixes the evidence
  window, from the forecast date to an as-of date (`:1-24`).
- `advance_window` (`:1625`) moves a stored protocol's end date with no model call. The Q4 run used it to
  move the window end from 20 Oct to 9 Nov.
- The stage fails if any protocol fails or a topic has no scenarios (`_stage_protocols`, `:4019`).

### 1.2 Stage `embed_rejects`

`_stage_embed_rejects` (`:3851`) runs a script that embeds the window's rejected articles, so the meaning
search can find them too. This means the directed search reaches articles the topic's relevance gate
turned away.

### 1.3 Stage `extraction`: a model reads every approved article in the window and lists events

- `_stage_extraction` (`:3934`) calls `run_event_extraction` (`app/services/wiley_event_extraction.py:3353`)
  with the judges off; they run later, in their own stage.
- **What is read.** For each topic, the code takes the topic's latest assessment
  (`_assessment_for`, `wiley_event_extraction.py:3174`, which calls
  `get_latest_forecast_assessment_by_topic`). It looks up that assessment's source topics, then reads every
  article in the window with an alignment score above 0.3 (`list_window_articles(src, start, as_of,
  min_alignment=_MIN_ALIGNMENT)`, `:3446`; `_MIN_ALIGNMENT = 0.3` at `:2084`). It adds articles the
  directed search admitted (`:3454-3458`).
- **Why the sister topics are not read in full.** The comment at `:3442-3446` says that reading them cost
  58,463 reads for six topics whose own windows held 4,350 articles on 21 Oct, because the protocol writer
  had attached "AI and Machine Learning" to five topics.
- **Who reads.** `wiley_event_extractor_agent` (`data/auspex/agents/wiley_event_extractor_agent.md`, model
  `bedrock-kimi-k2-5`), 8 articles per call (`_BATCH_SIZE`, `:2064`). With source captures on it gets up to
  12,000 characters per article (`_CAPTURE_CHARS`, `:2173`); otherwise a 1,500-character summary and
  6,000 characters of text (`:2065-2066`).
- **What it returns.** Events, each with actor, action, subject, optional magnitude, date and confidence.
  It also tags each event with the scenarios it thinks the event bears on, given the scenario names and
  claims in its input (`_extractor_payload`, `:2210-2232`). These tags are proposals only.
- **Merging duplicates.** An event with the same actor, action, subject and date as an existing row is
  merged into it (module docstring, `:14-20`; `decide_upsert`, `:1003`).
- **What it records.** The stage writes `extraction_coverage` per topic: approved articles in the window,
  articles read, articles skipped by the filters, failed batches, and the URI digests read (`:3478-3510`).
- **Q4 numbers.** 8,087 articles read across the six topics (frozen record,
  `extraction_coverage[*].read`).

### 1.4 Stage `retrieval`: directed search over our store and three outside APIs

- `run_directed_retrieval` (`:3144`) runs every protocol query against five providers (`PROVIDERS`, `:77`):
  - `stored_ann`: meaning search over our stored articles, all topics, rejects included;
  - `stored_ilike`: keyword search over our stored articles;
  - `newsfirehose`, `thenewsapi` and `brightdata`: outside APIs (`OUTSIDE_PROVIDERS`, `:79`).
- **Budgets per scenario, per intent, per provider** (`DEFAULT_BUDGET`, `:85-88`): our store unlimited,
  NewsFirehose 8, TheNewsAPI 4, Bright Data 1. Bright Data also shares a host-wide budget of 150 calls a
  day (comment at `:80-84`).
- **Screening.** The Jev model screens each hit against its condition. Kept hits go into
  `wiley_article_admissions` and are sent to the extractor (`_hand_off`, `:2570`).
- **The ledger.** One row per query, per provider, per round, in `wiley_evidence_ledger`. Its state
  separates "found nothing", "failed", "timed out", "rate-limited" and "our budget ran out" (`:66-73`).
  At most two rounds: round 2 retries failed rows (`MAX_ROUNDS`, `:75`).
- **Source check.** After the search, the stage checks every live event against its source text with Jev
  (`source_check_period`, `:3131`). An event the source contradicts, or says nothing of, is held out of
  the counts.
- **Q4 numbers** (query on `wiley_evidence_ledger`, period `Q4_2026%`, run 16 Nov). This table sums the
  evidence job's run (`96354aee…`, 9–10 Nov) and 36 later search runs made by the assessment controller
  during the 10 Nov build (08:31–21:32):

  | Provider | Succeeded | Found nothing | Failed / timed out / rate-limited | Budget ran out |
  |---|---|---|---|---|
  | stored_ann | 5,780 | 0 | 0 | 0 |
  | stored_ilike | 3,475 | 2,060 | 0 | 0 |
  | newsfirehose | 869 | 1,608 | 0 | 3,303 |
  | thenewsapi | 310 | 122 | 8,595 | 1,665 |
  | brightdata | 85 | 4 | 1,643 | 5,246 |

  **In the evidence job's own run, the outside APIs found almost nothing** (fact-check, recounted by run):
  TheNewsAPI 0 succeeded, all 8,595 failed with `AttributeError … no attribute 'collect'` in both rounds;
  NewsFirehose 0 succeeded, 1,569 found nothing and 2,042 ran out of budget; Bright Data 55 succeeded. All
  869 NewsFirehose and 310 TheNewsAPI successes came from the later controller runs. The TheNewsAPI bug was
  fixed on 10 Nov at 07:41, after the job's retrieval finished at 05:27 (`:1911-1914`); the NewsFirehose
  timezone error was fixed the same morning (`app/collectors/newsfirehose_collector.py:327`). Our own store's
  searches succeeded throughout.

### 1.5 Stage `judges`: four steps that decide which events count, and for which scenario

`_stage_judges` (`:3956`) runs, in order:

1. **reconcile** (`reconcile_events_for_bundle`, `wiley_event_extraction.py:4668`): one record per
   real-world event, with a state (proposed, agreed, completed, withdrawn …). Merged rows stay in the table
   with `merged_into` set and leave the deck.
2. **duplicates** (`decide_duplicates_for_bundle`, `:1817`): decides every open near-duplicate pair, "so no
   pair waits for an analyst".
3. **links** (`judge_event_links_for_bundle`, `:5753`; per topic `judge_event_links_for_topic`, `:4865`).
   This is the step that attaches events to scenarios. See 1.6.
4. **window** (`judge_event_window_for_bundle`, `:5227`): reads each event against its source and marks it
   in-window, historical or unknown. Historical events leave the deck. The comment at `:5055-5066` gives the
   reason: an article in the window that revisits an earlier action was counted as a new event.

The **precedence** step, which searches the web for an earlier announcement, runs only when
`WILEY_PRECEDENCE_APPLY=1` (`:3952-3954`), because it spends the shared Bright Data allowance.

Any judge failure fails the whole stage (`:4013-4015`).

### 1.6 How an event becomes evidence for a scenario

**The scenarios.** They are the deck scenarios of the topic's latest assessment that have a protocol
(`_scenarios_with_protocols(_deck_scenarios(assessment), …)`, `:4891`). These are the 4–5 overlay scenarios
per topic, 29 in all.

**Step 1: Jev scores every event against every scenario, both ways** (`:4904-4936`).
- `_jev_link` (`:4708`) asks Jev two separate questions: "Is the event direct evidence that the scenario's
  claim is coming true?" and "Is the event direct evidence against the scenario's claim?" The question
  tells Jev that a different subject in the topic, an adjacent sector or background context counts as "no".
- A direction scoring 0.6 or more becomes a proposal (`_LINK_MIN = 0.6`, `:4705`).
- A "against" score from 0.3 up to 0.6 also becomes a proposal, as a check for missed challenges
  (`_MISSED_COUNTER_MIN = 0.3`, `:4757`; `:4933-4936`). No such lower path exists for "for".
- Every score is stored on the event as `retrieval.link_screen` (`:5040-5041`).
- **Why 0.6 and not higher.** The comment at `:4702-4704` says that at 0.7, with unrelated capped at 0.3,
  "only 15 links survived across 29 scenarios and two topics had none (16 Oct 2026), which is the gate
  doing the judge's job". So the design makes Jev a loose filter and the model judge the decider.

**Step 2: code decides what goes to the model judge** (`links_to_decide`, `:1248`).
- It sends this run's proposals, the row's stored candidates, active links no judge has ruled on, and
  decisions whose event text changed. Locks and hand rejections are never re-decided.
- **The Q4 filter.** With `scored_only` on (env `WILEY_LINK_JUDGE_SCORED_ONLY`, `:1240-1245`), a stored
  candidate below 0.3 is not sent. The docstring (`:1258-1263`) gives the reason: "the extractor tags every
  event with scenarios as proposals only, 15,777 of them on the Q4 rows". The Q4 judge runs had it on
  (`work/q4_brief/step7a_link_judge.log:276`, `step8a_link_judge.log:122`).
- **The exception.** A candidate that was inherited from a merged-away row is sent whatever its score
  (`:1294`: `… and not x.get("inherited_from")`). The comment at `:1291-1293` gives the reason: "the build's
  link audit refuses a survivor that holds such a link undecided."

**Where inherited candidates come from** (`inherit_links`, `:1144`). When rows merge, every link on the
merged-away row passes to the survivor. A candidate, an active link, or a lock the survivor cannot take
becomes a candidate carrying `inherited_from`, with its `p` copied (`:1196-1199`). An extractor tag has no
score, so it arrives with `p: null`. So an extractor's unscored tag on a duplicate row becomes an inherited
candidate that skips the score filter.

**The audit is narrower than the exception.** `audit_merged_links` (`:1413`) checks only **active** links
on merged-away rows (`:1443-1444`: `if not _is_active_link(x): continue`). It requires each one to reach the
survivor as an active link or a rejection with a reason. Extractor candidates are not active, so the audit
does not require them to be judged. The exception at `:1294` exempts every inherited candidate, which is far
wider than the audit needs. The fact-check traced the 146 kept inherited links that Jev scored below 0.3:
only 22 came from an active link the audit protects; 90 came from extractor tags, 33 from other candidates
and 1 from a rejection. The runbook gives the audit's origin as 74 links lost in the 16 Oct merge;
`wiley_bundle_supervisor.py:2874` says nine countering links. The two sources disagree.

**Step 3: the model judge rules** (`_judge_links`, called at `:4965`). The agent is
`wiley_link_judge_agent` (`data/auspex/agents/wiley_link_judge_agent.md`, model `claude-opus-5`). It
gets each link as `{event_id, scenario, direction, source, p, event}` (`:4958-4959`; sent in batches by
`_judge_links`, `:4844`). `p` is Jev's score when Jev proposed the link. For an inherited candidate `p` is
the copied value, `null` for an extractor tag, **even though Jev scored that same pair earlier in the same
call** (`screen`, `:4928-4930`) and that score is never attached. Its source line reads "inherited from
merged row N, which was rated counters" (`:1209`), which presents an unscored tag as a rating. `resolve_links` (`:1305`) writes
its keep/reject verdicts. If the judge says an event points the other way, a reversal is queued and judged
in the same call.

**No code compares the judge's ruling with Jev's score.** After `resolve_links`, the only code check is
that the scenario is one of the topic's deck scenarios (`:5012-5021`).

**The judge also runs outside this stage.** The assessment controller and the build run the link judge on
new rows too (section 2). Event 12266's link, for example, came from a row (28808) that a controller search
created on 10 Nov at 13:48, judged at 23:00.

**Q4 result** (frozen record, the 581 checked event–scenario links on the 29 scenario rows; another 48 sit
in the rows' `*_unchecked` lists; recomputed by the fact-check):

| Jev score for that scenario and direction | For (337) | Against (244) |
|---|---|---|
| 0.6 or more | 214 | 30 |
| 0.3 to 0.6 | 36 | 132 |
| below 0.3 | 87 (78 inherited) | 82 (68 inherited) |

Example: under Open Science, "Open Infrastructure Transformation" counts Google restricting the Gemini 4
Argon release (event 21403) and a US DHS order to remove DeepSeek (event 12266) as evidence against.
Jev scored them 0.01 and 0.06 against. Both arrived inherited from merged rows (21056 and 28808), and the
judge kept them.

### 1.7 Stage `coverage`: a status per scenario

`coverage_by_scenario` (`wiley_evidence_search.py:3682`) writes payload section `coverage`, with one status
per scenario from `scenario_coverage` (`:3263`). The three statuses (docstring `:3266-3272`):

- `not_run`: nothing was sent to any provider.
- `incomplete`: any of these reasons applies (`:3283-3341`):
  - a condition was never searched;
  - a query's last attempt failed, timed out or was rate-limited (`open_rows`, `:3289-3292`);
  - Jev could not screen some hits;
  - a component has no challenge condition, or the protocol has no discovery searches;
  - the protocol checker's verdict was not "pass" (`:3313-3317`);
  - no outside provider searched any challenge condition (`:3333-3336`). The reason line reads "only
    stored articles were searched".

  Queries an outside provider did not run (`:3326-3332`) go into the coverage's `limits`, not its reasons
  (`:3360`); `not_run` is a final state (`:69`).

  More reasons are added later: machine-set holds on linked events (`_add_source_check_holds`,
  `:3643-3644`), and live events with no current source check (`:3773`, `:3787`, `:3794`).
- `executed_with_limits`: every condition searched and every row final. **The code never calls a search
  complete**: "Each provider still returned at most its limit, so this is never called complete" (`:3270-3272`).

So a failed outside query marks a scenario `incomplete` when its last attempt failed; a successful retry in
round 2 replaces it (`_heads`, `:2360-2363`). In Q4 the retries failed as well (5,357 round-2 rows left failed, timed out or rate-limited, 5,157 of them TheNewsAPI).

**Q4 result.** All 29 scenarios are `incomplete` in the payload's `coverage` section. The recorded reasons,
counted over all 29:

- failed outside queries still open: 29;
- live events with no current source check: 29;
- machine-set holds on linked events: 29;
- protocol checker verdict "revise": 23 (the checker last ran on 20 Oct);
- rate-limited queries still open: 16.

**This section's status is not the one the assessments use.** The assessment controller computes its own
coverage (section 2).

## 2. The assessment controller: one checked argument per scenario (added 19 Oct 2026)

**What it is.** `app/services/wiley_assessment_controller.py`. One bounded run per scenario (module
docstring, `:1-41`):

1. Freeze the run's settings.
2. Make sure a protocol exists and add discovery searches.
3. Search again through the same directed retrieval.
4. Capture original text and re-extract events that have no passage.
5. Pin an "evidence pack" of events, passages, link decisions, holds, coverage and limits, and hash it
   into `wiley_assessment_runs`.
6. Ask `wiley_scenario_assessment_agent` (model `claude-sonnet-5-5`) for an argument. Every factual
   statement must cite evidence IDs from the pack, and "counts never decide".
7. Check the argument in code (citations, held evidence, banned verdict words), then with
   `wiley_assessment_verifier_agent` (model `claude-opus-5`).
8. Repair at most twice.
9. End in `ready`, `qualified` or `blocked`, with reasons.
10. Store every prompt and reply so the run can be replayed.
11. Write the argument to payload section `scenario_assessments`.

**Why it exists.** The docstring (`:3-4`): "Before 19 Oct 2026 the bundle turned link counts into a
scenario verdict (`_calibration_read`) and no step read the reasoning against the sources."

**Budget per scenario** (`DEFAULT_BUDGET`, `:96-115`): 10 model calls, 40 side calls (link judge and
re-extraction), 600,000 tokens, 2 repair rounds, one hour. Its searches use the same outside API budgets as
the evidence job.

**How the state is decided** (`decide_terminal`, `:1188-1251`):
- `blocked`: no argument, or an integrity finding.
- `qualified`: any open finding, any stop, any failed step, any event with an undecided link, search
  coverage other than `executed_with_limits` (`:1227-1231`), countering evidence that cannot be a premise,
  no passage-grounded evidence, or open protocol-checker issues.
- `ready`: none of those.

**The controller's coverage is its own.** It is computed from the controller's own main search run, on
the support and challenge conditions only (`:2262-2271`), not from the payload `coverage` in section 1.7. In a
settle pass it reuses the coverage of the run it settles.

**The settle pass.** The Q4 assessments were finished by a settle pass (`WILEY_ASSESS_SETTLE=1`,
`wiley_bundle_supervisor.py:871-877`). Its comment gives the reason: "one scenario's research adds events to
its whole topic, so on a large topic every pass left the siblings stale again". Its budget sets fetches,
re-extraction and side model calls to zero (`SETTLE_BUDGET`, `:800-801`), so it runs no new search, no
re-extraction and no link judge. Every one of the 29 records says so in its limits.

**Why all 29 are `qualified`** (frozen record, `bundle.scenario_assessments`, checked by me):
- 29 of 29: "step failed: N articles without a passage were not re-extracted: extraction budget spent";
- 29 of 29: "N events carry links nobody ruled on";
- 27 of 29: coverage `incomplete`. The other two (Scientific Publishing / peer review transformation and
  Attacks / integrated intelligence networks) have `executed_with_limits` and are still `qualified`;
- 23: open protocol-checker issues; many also have open verifier findings.

**The settle pass is not the cause.** The 34 full-budget controller runs before it (10 Nov, 08:13–20:23 UTC)
also ended with 0 `ready`: 34 of 34 had "links nobody ruled on" and 29 of 34 had articles "not
re-extracted: extraction budget of 40 spent" (`wiley_assessment_runs`, period Q4, `config.budget.fetches`
not 0; checked by me). The normal budget allows 40 re-extracted articles and 40 side model calls per scenario
(`DEFAULT_BUDGET`, `:96-115`), while each scenario owed hundreds to thousands of events: for example,
credibility_crisis_operations had about 2,000 events with unruled links and about 680 articles without a
passage. The settle pass only changed the wording of the reasons. It ran in two sweeps on 10 Nov (3 runs
at 21:20 UTC, then 29 runs at 22:12–22:51 UTC), with link-judge passes between them.

## 3. The build: the writers and the gates (`run_pipeline`)

**What it is.** `run_pipeline` in `app/services/wiley_bundle_supervisor.py:2745`. The module docstring
(`:1-26`) describes it as a planner, then writer agents, then an LLM-as-judge reviewer on `claude-opus-5`,
then a gate (errors block, warnings annotate), then render.

The stages, in order, from the `yield` markers in `run_pipeline`:

1. **events**: event extraction, but only when the period has no events yet (`:2777-2795`). For Q4 the
   evidence job had already extracted them.
2. **duplicate_decisions** and **assessments**: `_prepare_assessments` (`:842`) sends any scenario with no
   assessment, an outdated one, or a temporarily blocked one to the controller in section 2, before any
   writer runs. `WILEY_ASSESS_IN_BUILD=0` turns this off (`:804`).
3. **link_audit**: stops the build when `audit_merged_links` finds an undecided inherited link
   (section 1.6).
4. **input_gates** (`wiley_input_gate`, `:1763`): fail-closed checks on the inputs. `wiley_evidence_gates.py`
   holds them, including the extraction gate (`_skipped_messages`, `:761`) and the hand-off gate
   (`_handoff_gate`, `:616`).
5. **supervisor**: a planner agent picks which writer stages to rerun. A fully locked bundle skips the
   writers.
6. **briefing**, **recommendations** and **next_steps**: per-topic writers, given each scenario's checked
   assessment and its judged events (`_scenario_assessment`, `:1013`; `_cap_by_direction`, `:585`).
7. **cross_topic**: the strategic overview, the cross-cutting themes and the decision framework.
8. **exec_summary**: the executive letter. Code gates require five bold sections and 400 words, and forbid
   severity words in the writer's own voice (runbook section 4).
9. **expert_commentary**: a short expert view on the quarter's emerging themes (`:2129`).
10. **humanize**: a model rewrite to remove AI-sounding wording (`humanize_bundle_payload`). The letter is
    then judged against the Q2 letter the customer called good (`_golden_gate`, `:2546`, run at `:3347`).
11. **narrative_review** (`wiley_narrative_review.py`, `review_and_repair`): code checks on every date,
    figure and count against the evidence ledger, then a quoting judge and up to two repairs.
12. **narrative_gates** (`:3490-3499`): the code claim checks on the saved text, as blocking findings.
13. **publication**: `freeze_publication` (`:1435`, run at `:3501-3525`), described in section 4. It runs
    **before** the reviewer.
14. **reviewer** and **gate** (from `:3527`): errors block; a person must approve a release. The reviewer's
    own "approved" is stored as awaiting approval (`review_status_for`, `:234`).

**The bundle's state** (`bundle_state_from`, `:1405`): blocked if any scenario is blocked, missing or
outdated; qualified if any scenario is qualified; otherwise ready. With all 29 `qualified`, the Q4 bundle
can only be `qualified`.

**Models in the Q4 build** (frozen record, `versions.models`): Sonnet 5.5, Opus 5 and Kimi.

## 4. The publication snapshot and the files (added 19–21 Oct 2026)

**What it is.** `app/services/wiley_publication.py`. Its docstring (`:1-23`) says that after the writers and
the narrative review, the build freezes everything it will publish into payload section
`publication_snapshot`, with a sha256 over it:

- each scenario's checked assessment;
- the events and counts the deck shows;
- the coverage and the limits;
- the writers' text;
- the model and prompt versions.

"The deck, HTML, Word, Markdown and the audit export render only from this snapshot."

**The register line.** Each scenario has one line built in code (`body_line`, `wiley_publication.py:889-899`):
"Assessment qualified. Evidence pack: N supporting, N challenging, N held. Coverage: …". The words come from
`STATE_WORDS` (`:58-60`). The deck prints it as the scenario slide's evidence line, and every other format
prints it too.

**The cross-format check.** `cross_format_problems` (`:1535-1556`) reads each scenario's register line back
out of every format in `FORMATS = ("pptx", "html", "docx", "md", "audit")` (`:43`), and the argument lines out
of the HTML and Markdown only (`ARGUMENT_FORMATS`, `:1474`). For the deck it reads slide text, not notes
(`:1439-1446`). A missing or changed line is a problem. Approval runs the check on both the full and the
updates-only file sets and refuses on any problem (`wiley_delivery_service.py:1612-1622`, via `release_files`,
`:1539-1545`). Downloads render from the same snapshot (`_render_download`, `:874-882`).

So on the release path every file must carry the register line ("Assessment qualified. Evidence pack: …")
on each scenario. The check does not make the files identical: the deck notes, for example, are never
compared. A file made outside the release path (as `q3style.py` did) is not checked at all.

**Why.** The commit that brought this in, `48434b8e` (21 Oct, bugfixing repo), says the build "freezes one
publication snapshot, renders every format from it with a cross-format check, and binds approval to the
publication hash". The aim was that every file agrees and every statement traces to a record. I found no
document that specified a separate file for Wiley's readers before the 11 Nov draft spec
(`docs/egm-review/wiley-q4-deliverable-spec/spec_draft3.md:14`, in the bugfixing tree).

**The verdict line Q3 had is retired.** `app/services/wiley_evidence_state.py:1-16` replaces
`_calibration_read` and gives the reason: the old rule "turned raw event counts plus an AI-estimated
baseline into verdicts … One supporting event at a 65% estimate read 'the evidence is bearing it out', with
no record of whether anyone had searched for evidence the other way". The new state is descriptive only:
"Supporting observations only", "Observations both ways" and so on (`:24-30`). The comment at
`forecast_pptx_export.py:789-791` records the retirement on 17 Oct.

**Why the Q4 files were so long** (measured by the file-output investigation on the 11 Nov `brief.*`
files; the code lines I checked myself):

- **Deck notes, 301,729 words.** The scenario slide's notes print every item of the assessment's
  `limits` list (`forecast_pptx_export.py:1025-1026`). 227,194 of the words are "Limit:" lines. A function
  that groups repeated limits exists (`displayed_limits`, `wiley_publication.py:792`), and the HTML and
  Markdown use it, but the deck notes do not.
- **Brief page, 450 printed pages.** Commit `1d743fe8` (17 Oct, "HTML exports every judged record …")
  removed the six-per-scenario cap. The page also embeds the whole events explorer: 11,775 events.

## 5. The forecast assessments, where the themes come from

**What it is.** `app/services/forecast_assessment_service.py`, docstring `:1-16`. Given a forecast run, it
scores each scenario against articles published after the forecast:

- A. meaning search per scenario;
- B. reranking;
- C. assigning each article to one scenario;
- D. a model classifies each article–scenario pair. The judge defaults to Jev (`FORECAST_JUDGE`, `:70`,
  `:486-489`); `bedrock-kimi-k2-5` (`:45`) is only the fallback classifier. All six assessments the Q4 brief
  used have `model_used = jev-1.13.0`;
- E. a verdict per scenario;
- F. **clustering of the articles no scenario claimed** into "surprises", the emerging themes.

A cluster gets a name and a `label_rationale` only when the labeller agent answers
(`_label_clusters_with_llm`, `:1729`).

**Which assessments the Q4 brief used** (frozen record, `items[*].assessment.summary`, checked by me):

| Topic | Assessed | Window | Articles | Themes named |
|---|---|---|---|---|
| Open Science, Patent Cliffs, Quantum, Scientific Publishing, US R&D | 6 Oct | 15 days after the 21 Sep forecast | 97–364 (`evidence_count` on the rows: 300, 364, 300, 118, 97) | 4, 2, 5, 1, 3 |
| Attacks on Expertise | 2 Nov | 21 Sep–31 Oct, full window | 13,432 | 0 of 188 |

So five of the six topics' themes come from 15 days of articles, assessed on 6 Oct. The Attacks pool held
609 of the topic's own articles and 12,823 from sister topics, 8,367 of them from AI and Machine Learning.
11,388 of the pool were claimed by no scenario, and those were clustered. `llm_usage_log` has no labeller
calls (`wiley_bundle_supervisor:_call_agent`) on 2 Nov, which is why none of the 188 clusters has a name.

All six forecasts are the 21 Sep runs (`items[*].run.created_at`).

## 6. The chapters: a separate route (Q4 only)

**What it is.** `scripts/wiley_quarterly_cycle.py`, stage `chapters` (`:241-294`), calls
`_rerun_future_horizons_for_topic` (`app/services/topic_report_service.py:1387`). Its docstring (`:1392-1404`)
says this is "the Q3 2026 chapter generator … with the changes the Q4 2026 cycle spec lists": a date window,
a source manifest, a retry, and a recency quota.

**What it does.** It writes a **new** Three Horizons forecast for each topic, 12–14 scenarios, from a sample
of up to about 90 articles in the window (`calculate_optimal_sample_size`, `:1430-1433`). The Q4 runs used
4 Aug–9 Nov and kept 36–57 articles each after a relevance screen (data-gaps investigation).

**Why there are two routes.** The cycle spec (`docs/egm-review/wiley-q4-report-spec/spec.md:62`, bugfixing
tree): "In Q3 one run per topic was both the chapter and the forecast of record … For Q4 the 21 Sep runs
stay the forecast of record because the tracker, the deck and the bundle have been reading them all
quarter, while the chapters are written now; so chapter runs and forecast-of-record runs are different rows
this once." Line 30 adds that "the engine work disabled the Q3 cycle's chapter generator on wileytest".

**The consequence.** The chapters are new forecasts made on 9 Nov. The brief assesses the 21 Sep
forecasts. They share no scenario titles. Their figures were written by different model runs from
different article sets. Example: the Patent Cliffs chapter says Fresenius–WuXi grows "from 23 to 66
molecules", but the source and the brief say 29 (`chapters.html` and `brief.md` in the release folder,
checked by me).

**The topic report letter.** Q3's letter is the bundle Word renderer run on a stored `topic_report`
synthesis row, which the Q3 code wrote with a paid run the first time the letter was downloaded. The live
`ensure_bundle_synthesis` refuses to write one: "Require existing legacy synthesis. Exporting never starts
inference." (`topic_report_service.py:1899-1909`). No Q4 row exists, so there is no letter.

## 7. How Q3 was made, for comparison

From the database (`forecast_assessments` and `extracted_events`, queried 16 Nov):

- **Assessments.** On 3 Aug, each topic's forecast was assessed over the newest 2,000 articles
  (`evidence_count` 2000 on all six). The forecasts were 68–213 days old: made between January and late May.
  So Q3 assessed forecasts that had run for a quarter or more.
- **Events.** 129 events for Q3 2026, all in the deck. Q4 2026 has 29,037 event rows, 17,763 of them in
  the deck.
- **Verdict line.** `_calibration_read` turned the confirming and countering counts plus the forecast's
  baseline percentage into a verdict ("Consensus holding", "The crowd may be wrong here"), with no search
  record behind it (section 4).
- **Chapters.** One run per topic served as both the chapter and the forecast of record (cycle spec
  `:62`).
- **Renderer.** The code at commit `c5cd59fe` (4 Aug).

- **Themes.** The `surprises` column holds double-encoded JSON. Decoded, the latest 3 Aug row per topic
  holds 10 + 4 + 15 + 13 + 8 + 2 = 52 named themes, each with a `label_rationale`. That matches the 52 theme
  slides in the Q3 deck. Q4 has 15.

## 8. What the 11 Nov Q4 files were made from

The set sent to the owner on 11 Nov (`q3style_1`) did not come from the site's pipeline output. It came from
`work/q4_brief/q3style.py`, which:

- reads the frozen record of the 10 Nov build (`frozen_record.json.gz`);
- runs the 4 Aug renderer code from a scratch copy (`work/q4_brief/q3_renderer/`), with a five-string patch, and applies a list of three reworded sentences;
- feeds it each scenario's linked events from the record's `scenario_rows`, so the old verdict rule counts
  links made by the Q4 link judge (section 1.6) against search coverage it never sees.

The site's own download buttons still produce the audit-style files (section 4).

## 9. Why the pipeline is the way it is, in one place

Every change since mid-October was made to answer a specific failure, and the code records each one:

| Change | Date | The failure it answered, as the code or commit says |
|---|---|---|
| Directed search, protocols and the ledger | 17 Oct | Nothing searched for signs that a scenario was failing, and nothing recorded what was searched (`wiley_evidence_search.py:1-24`) |
| Verdict rule retired | 17 Oct | One supporting event at a 65% estimate read "bearing it out", with no search the other way (`wiley_evidence_state.py:1-16`) |
| HTML prints every judged record | 17 Oct | `1d743fe8` |
| Merge audit on active links | 17 Oct | Links were lost in the 16 Oct merge: 74 per the runbook, nine countering ones per `wiley_bundle_supervisor.py:2874` |
| Jev bar lowered to 0.6, judge decides | 16 Oct | At 0.7, only 15 links survived across 29 scenarios (`wiley_event_extraction.py:4702-4704`) |
| Assessment controller | 19 Oct | Link counts became verdicts and nothing read the reasoning against the sources (`wiley_assessment_controller.py:3-4`) |
| Publication snapshot and cross-format check | 19–21 Oct | Every file must agree, and approval binds to one hash (`48434b8e`) |
| Export never starts a model run | 9 Nov or earlier | Reviewed periods must be render-only (`wileytest/docs/TOPIC_REPORT_REVIEWED_UPDATES.md:548-550`) |
| Inherited candidates skip the Jev filter | not dated | The build's link audit refuses an undecided inherited link (`wiley_event_extraction.py:1291-1294`) |
| Settle pass with a zero budget | 10 Nov | Each scenario's research made its sibling scenarios stale again (`wiley_bundle_supervisor.py:871-877`) |

Taken together, the code was rebuilt to make every statement traceable and every file agree. Five
consequences follow from the code as written, and each has been checked against the code and the record:

1. **Nothing on the site produces a Q3-style file.** The release path requires each scenario's full
   register line ("{topic} — {scenario}: Assessment qualified. Evidence pack: …", `register_line`,
   `wiley_publication.py:901`) somewhere in every file, and blocks otherwise (section 4). The check does
   not forbid other content, but no renderer on the site has a reader layout.
2. **No Q4 scenario could reach `ready`, because each one owes far more work than its budget.** Every
   scenario's pack relies on hundreds to thousands of events with unruled links or no passage, against a
   budget of 40 re-extractions and 40 side calls. All 66 Q4 controller runs, with or without the settle
   pass, ended without `ready` (section 2). Search coverage is a further reason for 27 of the 29 records;
   the two `executed_with_limits` ones are also `qualified`.
3. **The link filter has a hole wider than its reason.** Every inherited candidate skips the Jev bar
   (`:1294`) to satisfy a merge audit that protects only active links and hand rejections. Of the 146 kept
   links that Jev scored below 0.3, 119 depended on that exemption. The judge sees Jev's score for Jev's own
   proposals, but an inherited link carries the merged row's old `p`: null for 120 of the 146, stale for 26
   (event 20814 was sent with 0.78; Jev scores it 0.02). No code compares the judge's ruling with the
   current score (section 1.6). A sample read of 14 low-scoring links found about half were real evidence,
   so neither Jev nor the judge is reliable alone.
4. **The front matter rests on early assessments.** Five topics' assessments and themes come from 15 days
   of articles on 6 Oct (97–364 articles each). Q3's came from 2,000 articles each, months after the
   forecasts. Q4 has 15 named themes; Q3 had 52 (sections 5 and 7).

5. **The run cannot finish.** The narrative review's repair prompt was 2,545,127 tokens against a 1M limit,
   so it repaired none of its 17 findings, and the freeze failed. The frozen record is 180 MB uncompressed,
   of which `bundle.duplicate_review` is 65 MB and `events_by_topic` 72 MB, and it is saved back inside the
   same payload row, which passes PostgreSQL's 256 MB limit (`docs/changes.md:379`; measured on the release
   folder's `frozen_record.json.gz`). The Q4 row holds no `publication_snapshot`, so the site has never
   rendered a Q4 file.

**What the five have in common.** The pipeline carries every event of the period (17,763 in the deck, 29,037
rows) through every step, while each step has a fixed limit: 40 re-extractions per scenario, a 1M-token
repair prompt, a 256 MB row. Q3 had 129 events. Conclusions 2 and 5 are this mismatch directly.

Separately, the evidence job's outside search found almost nothing because two collectors were broken
during it (section 1.4). Our own store was searched in full. The extraction read 8,087 articles: the 6,978
approved articles in the window, less 3 not analysed, plus 1,109 the directed search admitted.

**Not established:**
- Who changed `ensure_bundle_synthesis` to refuse every period, and when. The wileytest history before
  `114cc4b1` is a bulk snapshot.
- Whether any plan before 11 Nov specified a reader version of the files. The `wiley_publication.py`
  docstring names "focused repair M3, 19 Oct 2026", and I found no document for M3.

## 10. Proposal: one pipeline, end to end, that produces files Wiley can be sent

This section proposes; sections 0–9 describe. Each change names the code it changes and the defect from
sections 1–9 it removes. Nothing here has been built.

**Status: superseded draft.** It was written before the second fact-check and the sample read of dropped
links. Two of its changes rest on findings since corrected: A (a Jev bar alone would drop real evidence) and
E (the settle pass is not why no scenario is `ready`; the per-scenario budget against thousands of events
is). It does not address conclusion 5 (the repair prompt and the freeze cannot fit the volume). It will be
rewritten around the common cause in section 9: the pipeline carries every event through every step.

### 10.1 What "done" means

The quarter is done when one command on the site produces the six files Wiley had in Q3: the quarterly
deck, page and letter, and the topic report deck, page and letter. Every one of these tests must pass,
and each is checked by code unless it says otherwise:

1. **Layout like Q3.** Same sections in the same order; slide and page counts within 15% of Q3; deck
   notes under 1,500 words; no event IDs, assessment states, "evidence pack" counts or other pipeline
   wording in any reader file.
2. **Every event on a scenario slide passed the relevance bar.** Jev scored it at or above the bar for that
   scenario and direction, or an analyst set it by hand.
3. **One set of numbers.** Every figure that appears in two files is the same in both, and every figure
   traces to a stored source passage (the narrative review's existing checks, run on every file).
4. **Window counts.** Article counts are the quarter's, from the frozen record, never today's.
5. **A person reads every page** next to Q3 before anything is sent. This is the only manual test. The
   operator does it before the owner sees the files; the owner's review is the last step, not the test.

### 10.2 The pipeline, in order

| # | Stage | Exists today | Change |
|---|---|---|---|
| 1 | Forecasts and overlays | yes (runbook steps 1–2) | none |
| 2 | Evidence job: protocols, extraction, directed search, judges, coverage | yes (section 1) | 10.3 A, B, C |
| 3 | Forecast assessments over the full window, with themes | yes, `full_window=True` (section 5) | 10.3 D |
| 4 | Topic-wide link judging and re-extraction, once, before any scenario is assessed | no; done per scenario inside the controller (section 2) | 10.3 E |
| 5 | Scenario assessments on frozen events: no search, no writes | partly: the settle pass (section 2) | 10.3 E |
| 6 | Writers, narrative review, freeze | yes (section 3) | none |
| 7 | Reader files and the audit file from the same snapshot | audit only (section 4) | 10.3 F, G |
| 8 | Topic report deck, page and letter from the same forecast runs and assessments | separate route (section 6) | 10.3 H |
| 9 | Acceptance tests 10.1 | no | 10.3 I |

### 10.3 The changes

**A. Close the link filter's hole** (`wiley_event_extraction.py:1294`, `:4958`). Exempt an inherited candidate
from the Jev bar only when it was an active link on the merged row, which is the case the merge audit
protects (`:1443-1444`). Attach the Jev score from the same call (`screen`, `:4928`) to every link sent to the
judge. Make a link active only when Jev's score clears the bar **and** the judge keeps it, unless an analyst
set it by hand. Code decides; the model only filters further. For Q4 the stored scores
(`retrieval.link_screen`) are enough to re-apply this to the existing links without any model call.

**B. Count only our own store when deciding coverage, and disclose the outside APIs.** `scenario_coverage`
(`wiley_evidence_search.py:3263`) treats any failed outside query as incomplete. Our store holds every
article we collect, and its searches finished in full. Proposal: coverage status is decided by the stored
searches and the protocol; outside-API failures are listed as limits, as provider `not_run` rows already are
(`:3326-3332`, `:3360`). This is a rule change and needs the owner's agreement (10.4).

**C. Fail loudly when an outside provider is broken.** TheNewsAPI failed 8,595 times with the same
`AttributeError` and the job continued. A provider whose every query fails with the same error in round 1
should stop the stage with that error, not be retried 5,157 times and recorded as gaps.

**D. Assess over the full window, on the topic's own articles, and fail when themes go unnamed.**
- Re-run the five 6 Oct assessments with `full_window=True` over the evidence window (forecast date to
  as-of), as the Attacks one was on 2 Nov.
- Use the topic's own source topics, as the extraction already does since 21 Oct (`wiley_event_extraction.py:3442-3446`).
  The Attacks pool was 95% other topics' articles (section 5).
- `_label_clusters_with_llm` (`forecast_assessment_service.py:1729`) is best-effort and silent: a failed call
  keeps a keyword label with no name. Make a failed labeller call fail the assessment, so 188 unnamed
  themes cannot reach a build.

**E. Replace the settle pass with an order that cannot go stale.** The settle pass exists because one
scenario's search adds events to its whole topic and makes sibling scenarios stale
(`wiley_bundle_supervisor.py:871-877`). Its zero budget then leaves every scenario with unjudged links and
un-re-extracted articles, so none can be `ready` (section 2). Proposal: per topic, run every scenario's
search first; then re-extract and run the link judge once over the topic's events; then freeze the events;
then assess each scenario on the frozen events with no search and no writes. Nothing changes after the
freeze, so nothing goes stale.

**F. A reader edition of each file, from the same snapshot.**
- Add a reader mode to the five renderers (`forecast_bundle_pptx.py`, `forecast_bundle_html.py`,
  `forecast_bundle_docx.py`, `topic_report_pptx.py`, `topic_report_html.py`), with Q3's layout as its target.
- The audit export keeps the register line; the reader files print each scenario's descriptive evidence
  state (`wiley_evidence_state.py`) or the verdict line the owner chooses (10.4).
- Change `cross_format_problems` (`wiley_publication.py:1535`) so it requires the register line in the audit
  export only, and checks the reader files' counts against the snapshot instead.
- Deck notes use `displayed_limits` (`wiley_publication.py:792`) instead of every limit
  (`forecast_pptx_export.py:1025`).
- The page lists at most six events per scenario, as Q3 did, and its explorer holds the cited events only.

**G. Window counts on the coverage slide.** `topic_report_pptx.py:1527` already takes `pinned_coverage`;
pass the frozen `extraction_coverage[*].approved_in_window` counts instead of querying today's database.

**H. One run per topic for both reports.** In Q3 one run per topic was both the chapter and the forecast
of record (cycle spec `:62`). Render the topic report from the same forecast runs and assessments as the
brief, so their scenarios and figures cannot disagree. Letting `ensure_bundle_synthesis`
(`topic_report_service.py:1899`) write the topic report's summary when an operator asks gives back the
letter; that is one priced model run.

**I. One command and the acceptance tests.** Extend `scripts/wiley_quarterly_cycle.py` so stages 1–8 run in
order, each with its checks, and a final stage runs the code tests in 10.1 and prints a side-by-side of every
page against Q3 for the operator's read. Update `docs/WILEY_QUARTERLY_RUNBOOK.md` to match.

### 10.4 Decisions only the owner can make

1. **Coverage rule (B):** may a scenario be called searched when our own store was searched in full and
   the outside APIs failed?
2. **Verdict line (F):** Q3's READ line, or the descriptive evidence state? With A and E in place the READ
   line would count only links that cleared the bar, from a search that ran.
3. **Topic report for Q4 (H):** render it from the 21 Sep forecast runs, which matches the brief, or keep
   the 9 Nov chapters, which are newer but disagree with the brief?

### 10.5 What it would cost, and how to find out first

The code changes (A, B, C, F, G, I) need no model calls. The paid steps are D (re-running five
assessments and naming themes), E (the link judge and re-extraction on the topic's events), and H (the
topic report letter). **Not established:** their cost. Each can be sized free of charge before it runs, by
counting the articles, pairs and links each step would process and pricing them at the ledger's recorded
rates per call. Apply A to the stored links first: it costs nothing and shows how many scenarios keep
evidence.
