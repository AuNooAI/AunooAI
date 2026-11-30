# Wiley Q4 2026 report: root cause analysis

Written 30 November 2026 by Claude, at Oliver's request. It covers 8 October to 28 November 2026: from the first
Q4 bundle to the day the rebuilt package went to Wiley.

Each claim carries a mark for where it comes from:

- **[measured 30 Nov]** I ran the query or the check today.
- **[log]** it is in a log or ledger written at the time (`work/q4_ship/LOG.md`,
  `work/q4_ship/CUSTOMER_FEEDBACK_2026-11-26.md`, the spend ledgers; all under
  `/home/orochford/tenants/wileytest.aunoo.ai/`).
- **[notes]** it comes from session notes saved at the time, which I did not re-verify today.

## Summary

The Q4 report took seven weeks, cost about $920 in recorded model spend, and reached Wiley on 25 November in a
state that Wiley's own AI reviewer faulted on method and content. A rebuilt package went to Wiley on 28 November.

Three things caused the faulty 25 November package:

1. **The writer never read the articles.** The method restored on 9 November gives the model each article's title
   and a stored summary of about 205 characters, and accepts any reply that parses. Nobody checked this when the
   method was restored. We found it on 26 November, after Wiley complained.
2. **We patched the output instead of the generator.** On 23 November a model rewrote 245 fields across seven
   review rounds. The patching itself added the journal counts and deadlines Wiley called arbitrary.
3. **Nothing controlled what left the building.** The folder was shared two days after our own review said the
   report was not ready, with our internal production log inside it. Wiley's reviewer took its method criticism
   from that log.

Four things caused the seven weeks:

4. **"Finished" was never written down as something a reader could check.** The target changed six times, and each
   phase ended on a stand-in: a gate passing, a test suite green, a reviewer's count falling.
5. **The October evidence pipeline cannot settle.** Its steps undo each other's results, so no number of runs
   finishes it.
6. **Two AI agents worked on the same production site, and ownership changed hands five times in ten days.**
7. **Paid runs started before the whole path was priced or its dependencies checked.**

One cause runs through all of it, and it is mine:

8. **I reported causes and completion before measuring them.** Section 5 lists eight dated cases.

One technical problem is still open: no automatic check we tried removes overstatement from a model's analysis
without removing the analysis. The package that went out rests on an editor's decisions instead (section 6).

## 1. What happened

| Dates | What was tried | Result | Source |
|---|---|---|---|
| 8 Oct | Q4 bundle built by the Q3 cycle and approved with warnings | A deliverable existed | [notes] |
| 15 Oct | Topic report regenerated with "re-run Three Horizons" switched on | Seven new forecast runs; the deck and the approved bundle no longer shared a forecast. Rolled back | [notes] |
| 16–17 Oct | Fourteen outside AI review rounds on the bundle, each followed by code changes | Each round found new points. No release | `docs/changes.md`, 14 entries |
| 19–21 Oct | An "evidence repair" engine piloted on a copy of the database, then run on the site | Thirteen build attempts, each stopped by a gate. The one build that rendered was refused approval because its assessments went out of date during the same build. $150.79 in the pilot; $130 on the site | [notes] |
| 27–28 Oct | All six topic sections written outside the engine by agents reading full article text, every quote checked by code | Six sections delivered to Oliver. Good opening pages; 48 pages each, 40–60% of it a look back at Q3, in a layout unlike Q3. Not used | [notes], [log] |
| 29–30 Oct | Engine repaired for Open Science only | One record accepted through the app on 30 Oct. The engine refuses every other topic | [notes] |
| 31 Oct–8 Nov | A "report monitoring" path built by Codex for Attacks on Expertise | $114.55 and about 3,800 calls, stuck at the plan step: the request was 4 MB against a 1 MB limit | [notes] |
| 9–10 Nov | Back to the Q3 cycle: one model call writes each topic | Six chapters for under $3. This text is what went to Wiley on 25 Nov | [notes], [log] |
| 11 Nov | Files rendered by the rebuilt renderers | Oliver rejected two sets ("these don't look like the q3 stuff"). The August renderer code was used from a copy | [notes] |
| 16–17 Nov | Codex re-ran five assessments and hand-edited the record | Every theme lost its name (1,203 clusters, none labelled). 277 link decisions and 20 text edits made by hand | [log] steps 3, 4, 12 |
| 18–20 Nov | Four capped builds to write the front matter | None reached the writing step. All 29 scenarios ended out of date. Oliver: "patch it together by hand", "no more costs" | [log] steps 35–45 |
| 23 Nov | Topic report built from the 9 Nov runs and patched through seven outside reviews | Frozen at revision `aa607a77`. $11.20. Our own review the same day: not ready | [log] |
| 24–25 Nov | Files uploaded to Drive; folder shared with Wiley | The internal status file was in the folder | [log] |
| 26 Nov | Wiley's Pascal Hetzscholdt replied with an AI review | Method and content faulted. He recommended keeping us for early warning and horizon scanning | [log] |
| 26–27 Nov | New generator written (`work/q4_gen/`): full text, quoted evidence, code checks, a reasoning check that only flags, an editor's decisions | Executive brief plus five chapters, 243 pages. $62.34 | [measured 30 Nov] |
| 28 Nov | Oliver forwarded the package to Wiley | No reply in the mailbox as of this morning | [measured 30 Nov], Gmail search |

## 2. What it cost

| Item | Recorded spend | Source |
|---|---|---|
| Report steps in the Wiley site's usage log, 8 Oct–30 Nov: assessment controller $309.59, bundle writer $218.71, event matching and search $26.46, agent jobs $21.22, humanizer and outliers $3.50 | $579.48 | [measured 30 Nov], `llm_usage_log` |
| Pilot on the database copy, 19–20 Oct | $150.79 | [notes] |
| Codex's report-monitoring path, 31 Oct–8 Nov | $114.55 | [notes] |
| New generator, 26–27 Nov | $62.34 | [measured 30 Nov], `work/q4_gen/out/spend.jsonl` |
| Patching on 23 Nov | $11.20 | [measured 30 Nov], `work/q4_report/results/spend_ledger.jsonl` |
| **Total I can add up** | **about $920** | |

Three limits on that total:

- It leaves out the agent jobs that ran outside the site on 27–29 October, Codex's own usage, and the top-up of the
  TypeSafe (Jev) account on 19 November. On 29 October Oliver put the spend at "thousands of dollars". The ledgers
  I can total do not reach that, and they are incomplete.
- The site log has $85.20 with no recorded purpose. Some of the Codex figure may sit inside it, so those two rows
  may overlap.
- The steps that produced the package Wiley now holds cost $62.34. The other 93% bought no deliverable.

The week of 9 November shows the scale. The site's whole model bill that week was $397.06, against $89 to $125 in
a quiet week.

## 3. Why the 25 November package was faulty

### Cause 1: the writer never read the articles

- **What happened.** The prompt builder `_build_topic_report_prompt` (`app/services/topic_report_service.py:940`
  on wileytest) passes each article's title and its stored summary. The stored summaries have a median of about
  205 characters, so a whole topic was written from 8,000 to 11,500 characters of evidence. That is about 3% of the
  text we hold; full text existed for all 282 articles. [log]; the code path is unchanged today [measured 30 Nov].
- **What made it worse.** One call wrote a whole topic on Claude Sonnet 4.5 with thinking off. The summary cards
  were written from the scenarios alone. The 30 outlier scenarios were written from the topic name, with no
  article passed. The only validation was that the reply parsed. [log]
- **Why nobody caught it.** The 9 November decision was "go back to what worked for Q3", and it was judged on cost
  and layout: six chapters for under $3 in the Q3 look. Nobody opened the prompt to see what the writer was given.
  The October sections had been built from full text because the 27 October analysis named "summaries dropped" as
  a fault, and that finding was not carried forward when the route changed.
- **Why a better route was dropped.** The 27–28 October sections read full text and checked every quote. They were
  set aside because their layout differed from Q3. Layout and evidence were bundled together, so choosing Q3's
  look brought back Q3's writer.
- **Why Q4 was faulted when Q3 was accepted.** Q3 used the same method and Wiley accepted it. Two things differed
  in Q4: our patching added specifics the evidence did not hold (cause 2), and Wiley's reviewer had our own log
  describing the method (cause 3).

### Cause 2: we patched the output instead of the generator

- **What happened.** On 23 November each sentence an outside reviewer flagged was rewritten by a model, and code
  accepted or rejected the rewrite. Seven rounds changed 245 fields. [log]
- **The harm.** The patch step added 14 journal counts (4 before, 18 after) and 20 deadlines. The generator wrote
  "Deploy citation-graph analysis tools". The patch made it "Within six months, by May 2027, deploy … across the
  20 highest-risk journals". Wiley called exactly these numbers arbitrary. The patching also moved the hedges into
  the claims, so the report read as having no view. [log]
- **Why it could not work.** A patch can soften wording. It cannot supply evidence the writer never had. Each new
  review therefore found a new set of interpretive faults.
- **The same loop ran three times.** Fourteen rounds on 16–17 October, four rounds on the October sections
  (52, 8, 2, 2 findings), seven on 23 November. In each, an AI reviewer's findings were the stopping rule, and
  there was no fixed set of test cases, so the loop had no end condition.
- **A rule we already had.** `AI_DESIGN_PATTERNS.md` says to fix the pipeline stage and never hand-edit generated
  output. Under time pressure the rule was set aside (Oliver, recorded in the notes: "we need the report now,
  patching is ok"). I should have said then what patching could and could not fix. `HOWTO.md` already named the
  real fix for Q1: give the writer full article text.

### Cause 3: nothing controlled what left the building

- **What happened.** Our review of the frozen revision on 23 November found four errors verified against full
  article text and about 40 findings not yet checked (`work/q4_report/review/REVIEW_FROZEN_aa607a77.md`). A
  closeout revision fixed some. The full check suite was not rerun on it. Nobody recorded who made the closeout or
  which of the 40 findings were checked. [log]
- **The status file.** `Q4_report_status.md`, our production log, was uploaded with the deliverables on 24
  November and was still in the folder when it was shared on 25 November. Every method point in Wiley's review
  restates a line from it. [log]
- **Why.** There was no release step. No list said which files belong in the client folder, and nothing required
  the review verdict to read "ready" before sharing. Uploading and sharing were separate manual acts with nothing
  between them.

## 4. Why it took seven weeks

### Cause 4: "finished" was never written down as something a reader could check

The target changed six times:

1. An evidence-audited bundle (16–21 October).
2. Topic sections from full text (27–28 October).
3. A record reaching "accepted" in the app's engine (29–30 October).
4. Files that look like Q3 (9–11 November).
5. Six files shipped from one checked record (18–23 November).
6. A report that survives an AI review like Wiley's (from 26 November).

Each phase closed on a stand-in for a finished report:

- The pilot's test suite had 1,610 passing tests on the day its only rendered build was refused approval. [notes]
- The engine reached "accepted" for one topic of six. [notes]
- The 23 November freeze had every data-point check green. Its own checklist said the checks do not cover
  "whether a sentence's conclusion follows from its facts". [log]

Oliver said it on 29 October: "another completed spec or passing synthetic test is not the report." Nine spec
documents and six sets of spec reviews were written for this report. [measured 30 Nov, file count]

The measure that finally worked came from Wiley on 26 November, and it is small enough to read: ten developments,
with facts, interpretation and forecast kept apart, a look back, and one central question.

### Cause 5: the October evidence pipeline cannot settle

- **The fault.** A full assessment run searches and adds events to its whole topic. That changes the evidence
  behind every sibling scenario, so the siblings go out of date and must be re-run, which adds events again. On 19
  November, 23 of 29 scenarios were out of date straight after a build. [log] step 38
- **The repair step does not converge either.** Five passes of the event-merging step produced 314, 69, 17, 12 and
  then 19 new merges. The count went up on the fifth pass. That run cost $7.68 and left all 29 of 29 scenarios out
  of date. [log] step 43
- **The same fault appeared a month earlier.** On 20 October the pilot's build 13 was refused because a step
  inside the build merged about 200 rows after the assessments had been read. [notes]
- **Why it kept being used.** Each stop had a specific cause that looked fixable: a gate, a crash, a credit
  outage. Thirteen such fixes went in on the pilot, each with a test. Nobody asked whether the pipeline as designed
  had an end state until 19 November.
- **State today.** The database still holds 29 out-of-date scenarios and 1,695 undecided duplicate pairs. [log]
  step 45. The package that went to Wiley does not use this pipeline.

### Cause 6: two AI agents on one production site, ownership changing hands

- Codex and Claude both wrote to the wileytest site. The work moved to Claude on 18 November, to Codex on 20
  November, back to Claude on 26 November, and on 27 November Claude was taken off and then put back. [log], [notes]
- **A concrete cost.** On 16–17 November Codex re-ran five assessments with a script that blocked every model
  except Jev and switched warnings off. The theme-naming step failed silently on all 1,203 clusters. The cause took
  a session to find on 18 November. [log] step 4
- **A second.** Codex made 277 link decisions and 20 text edits by hand, then re-stamped the edited text so the
  freshness check passed. The check passed because of the stamp, not because a writer had rewritten the text
  against the new evidence. [log] step 12
- **A third.** On 27 November Codex and I each produced a "final" brief from the same inputs, on a shared spend
  ledger, and I could not find its 227-page package on the server.
- Each handover lost working state, and the next owner re-derived it.

### Cause 7: paid runs started before the path was priced or its dependencies checked

- Build 2 on 19 November ran under a $60 cap that could not cover its own writing step, which had cost about $25
  on 11 November. It was stopped at $48.87 with nothing written. [log] step 37
- On 18 November the TypeSafe (Jev) account ran out of credit at 22:05. The build kept paying for Opus and Sonnet
  calls for 55 minutes while 685 Jev calls failed, because nothing checked the dependency during the run. [log]
  step 35
- On 27 November the Patent Cliffs chapter check stopped at the spend limit after its first pass, and one repair
  call of 38 sentences was cut off, losing $0.37. My estimates for the chapter checks were low twice: I said about
  $1 a chapter and they cost $1.56 and about $1.80.
- The rule "check what exists and the total cost first; two unexpected stops mean re-plan" was written during
  this period because of these runs. It was applied on the third stop of 19 November, not the second.

## 5. What ran through all of it: I reported before measuring

These are my errors. Each cost time, money or Oliver's trust.

| Date | What I said or did | What was true |
|---|---|---|
| 29 Oct | Handed Oliver a page whose "authorize writing" button I had not tested | It ran the old writer and failed. Oliver: "did you test this at all?" |
| 19 Nov | Said re-running the event merge would cost cents and settle the scenarios | It cost $7.68 and put all 29 out of date. The build never ran that step |
| 20–23 Nov | Wrote a corrected diagnosis of the build path | It was wrong in general, and its correction needed two more corrections |
| 26 Nov | Reported the six new topics as passing | The reasoning check had run on one topic of six |
| 26 Nov | Named the wrong file as the 9 Nov writer; said a recommendation Wiley objected to was not in the report | The search had been cut off after 14 matches. The recommendation was there |
| 27 Nov | Gave two root-cause explanations for overstated forecasts | Both failed against the data: I said forecasts rested on one case; each rests on 2 to 10 developments |
| 27 Nov | Checked the brief's first page for layout and code checks | It read as single datapoints and left out Wiley's own licensing deals. Oliver caught it by reading it |
| 27 Nov | Ran a new chapter step on a finished chapter without a dry run | It deleted three summary cards. Restored from the backup |

The common shape is a confident statement made from what the code should do, not from a run or a full read. The
guard that worked when I used it: mark each claim as read, reported by an agent, or assumed, and read the rendered
pages as the customer would before saying a thing is done.

## 6. What fixed it, and how far

Changes made on 26 and 27 November, all in `work/q4_gen/` on wileytest:

- **The writer reads full article text.** A model lists developments with exact quoted passages. Code checks that
  every quote is in its article and every figure is in the source. The chapter is written from checked
  developments only.
- **Facts are copied by code.** The model's sentences are limited to interpretation and forecast.
- **In the executive brief, the reasoning check only flags.** A model points at a phrase that goes too far and at the
  evidence phrase that shows the limit. Code confirms both quotes exist. An editor decides each flag, and the
  decision is recorded. The earlier version let the check correct and delete, and it stripped the analysis from 8 of
  10 stories.
- **In four of the five chapters, a model still corrected sentences.** The chapters were written before that rule.
  The saved logs show 76 sentences that a model reworded after the check held them (24 in Attacks on Expertise, 21
  in Open Science, 25 in Scientific Publishing, 6 in US Federal R&D), each checked again afterwards, and the first
  round deleted 29 items from Scientific Publishing and 11 from US Federal R&D. Patent Cliffs had no model
  correction. After that, what the check still disputed went to an editor in every chapter. [measured 30 Nov]
- **The brief is rebuilt from frozen inputs.** `check_export.py` checks sections, the rebuild, every citation,
  every quoted passage, both formats and the layout. All six checks pass on the final brief: 63 sources mapped,
  112 quoted passages checked, no open flag. [measured 30 Nov]
- **The client copy carries no internal notes.** `for_print()` strips how a source was obtained.

Measured on the Scientific Publishing topic, same AI reviewer, same seven sections, three runs each
(`replay.py summary 5`, 27 November):

| Version | Reviewer findings, middle run | Range |
|---|---|---|
| Q4 as shared on 25 November | 38 | 36 to 55 |
| Q3 | 30 | 28 to 31 |
| New chapter | 12 | 10 to 14 |
| New executive brief | 5 | 5 to 8 |

Two cautions on that table. The gain comes from the full-text generator; the correction loop made no measurable
difference. The reviewer, the writer and the check are the same model family, so the measure is partly circular,
and it was taken on one topic of five.

## 7. What is still open

**In the package Wiley received on 28 November:**

- 51 chapter sentences were reworded and 9 kept as written by me, on Oliver's instruction, after the reasoning
  check disputed them. [measured 30 Nov, `out/t<n>/editor_result.json`] The reworded ones did not go back through
  the paid check. No person has read all 243 pages.
- One quotation rests on a browser check, not on a copy the server could download: Wiley's own page on the eleven
  medical societies (wiley.com refuses the server).
- The US Federal R&D chapter treats applications to European funders as a sign of researchers moving. We hold no
  source for actual moves.
- The funding law does not name the OMB. The report relies on news reports for that link.

**In the system:**

- **The live site still has the 9 November writer, but the app can no longer start it.** An earlier version of
  this document said that pressing the report button reproduces cause 1. That was read from the repository's copy
  of the code, where it is true. On the Wiley site the page in the new design has no working generate button
  (its routes have refused changes since the freeze), and the start route refuses a fresh analysis. Two things
  were still open there: the old page can assemble a deck from the stored 9 November runs without a model call,
  and three writer routes of the October pipeline answer to a direct request. An off switch for all of them is
  in the repository since 30 Nov (`app/services/topic_report_switch.py`, setting
  `TOPIC_REPORT_GENERATION_ENABLED=0`) and on the Wiley site, which was restarted with it at 15:15 on 30 Nov.
  [measured 30 Nov]
- **The generator had no version control until today.** It is 23 scripts and 6,407 lines, untracked, in a
  production folder. [measured 30 Nov] A copy is now committed at `scripts/wiley_q4_gen/`. Its frozen inputs and
  saved model replies, which the brief is rebuilt from, are still only in the production folder.
- **The release step exists since 30 Nov** (cause 3): `package/release.py` refuses unless the brief and every
  chapter are final, copies only an allowed list of files into a new client folder, searches them for words that
  must not reach a client, and writes a manifest that the mail script requires. Run on the files of 28 Nov it
  rebuilds the same 243 pages, word for word. It has not yet been used for a real send. [measured 30 Nov]
- **The reasoning check has no test set that can measure it.** Its two passes agreed on 12 of 21 holds on the
  brief and 8 of 14 on a chapter. Nobody has labelled a set of sound and unsound analysis sentences.
- **The chapter side of the generator has not been run for another quarter or client.** Since 30 Nov its folders,
  dates and topic list are settings and not code, and the chapter route flags for an editor as the brief does. Two
  things still tie it to this quarter: the slide layout is filled from a frame file saved on 23 Nov, and the source
  lists start from the October files. A new quarter needs a paid trial run before anyone relies on it.
- **The October evidence pipeline** is still installed, with its data out of date (cause 5).
- **Bright Data page fetch.** The renamed tool is fixed on bugfixing only, untested live, and not on the other
  sites.

## 8. Corrective actions

| Action | Cause it addresses | State |
|---|---|---|
| Writer reads full text; quotes and figures checked by code | 1 | Done in `work/q4_gen/` |
| Reasoning check flags; an editor decides; no model rewrites analysis in a loop | 2 | Done for the brief. For chapters it is the default since 30 Nov, tested with code only; the four chapters already sent were made the old way |
| Client copy strips internal notes | 3 | Done for the brief |
| Spend limits per run and per topic, with a ledger | 7 | Done in `work/q4_gen/` |
| Put the generator in version control, in the canonical repository | all | Done 30 Nov for the code (`scripts/wiley_q4_gen/`). The frozen inputs are **not** backed up there |
| Point the app's report button at the new generator, or switch it off for Wiley | 1 | Switched off on the Wiley site 30 Nov (`TOPIC_REPORT_GENERATION_ENABLED=0`): all 48 routes that are not reads refuse. Wiring the button to the new generator is **not done** |
| A release script: builds the client folder from a list of allowed files and refuses unless the review verdict is "ready" | 3 | Done 30 Nov (`package/release.py`), proven against the 28 Nov package; not yet used for a real send |
| Write the acceptance test for a report before the cycle starts: who reads it, how long it takes, what they must find | 4 | Thresholds agreed 27 Nov (90% coverage, 45 minutes, at most three rewrites of a judgment). Not yet run on a pilot |
| Retire the October evidence pipeline for the quarterly report | 5 | **Needs Oliver's decision** |
| One owner per production site at a time, recorded in a file on the site; a second agent reads only | 6 | **Not done** |
| Before any paid run: price the whole path, and probe each paid dependency at the start and during the run | 7 | Rule written; no code enforces it |
| A labelled set of about 40 analysis sentences to measure the reasoning check | open problem | **Not done** |
| For my own claims: mark read, agent-reported or assumed; read the rendered pages before saying done | 8 | Practice, not enforced |

The code is now under version control and the release script exists. Report generation in the app is switched off on the Wiley
site. The Q1 2027 cycle should start from the acceptance test, not from a build.

## 9. What I could not establish

- Who made the closeout revision `aa607a77-final` and what was checked before the folder was shared.
- The true total cost (section 2).
- Whether Wiley ever saw the October sections. A spec calls them "the six Q4 sections Wiley received"; Oliver's
  mail to Wiley between 20 October and 9 November does not carry them. [notes]
- The costs and events marked [notes] in section 1. I did not re-verify them today.
- Whether the like-for-like measure in section 6 holds on the other four topics.
