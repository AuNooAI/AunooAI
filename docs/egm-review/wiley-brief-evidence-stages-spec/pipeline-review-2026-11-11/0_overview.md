# Wiley Q4 brief pipeline: review of every stage, 11 Nov 2026

This is the overview. The function-by-function walkthroughs are in files 1 to 8 in this folder, one per stage. File 9 is the output of the rehearsal run.

How the review was done:
- Eight reviewers each read one part of the code end to end (34,700 lines in 21 files). Each report has a walkthrough of every function, a defect list with file and line, and a small-batch test for each paid stage.
- A rehearsal drove the real freeze, render and approval code against the live data with database writes and model calls blocked (`work/q4_brief/e2e_dry.py` on wileytest).
- Nothing was paid for and nothing was written to the database.

"Confirmed" below means a run or a query showed it. "Read" means a reviewer followed the code path end to end but nothing was run. "Suspected" means the code allows it and nobody has seen it happen.

## 1. How the pipeline works

| # | Stage | What it does | Models | Size on Q4 | State today |
|---|---|---|---|---|---|
| 1 | Collect | The site gathers articles per topic and gives each a relevance decision | in-process scorer | about 7,000 approved in the window | Done. Cutoff added today |
| 2 | Evidence job | Writes a search plan ("protocol") per scenario, reads every article and stores events, searches for more, links events to scenarios, records coverage | Kimi (extraction), Jev (screening, duplicates), Opus 5 (link and window judges) | 8,087 articles read, 29,037 events, 3,926 articles added by searches | Done 10 Nov, $18.36 |
| 3 | Assess | Per scenario: build an evidence pack, one model writes the assessment, a second verifies it | Sonnet 5.5 writes, Opus 5 verifies | 29 scenarios, 73 to 3,965 items per pack, about $2.62 each | Done. 29 "qualified", 0 "ready" |
| 4 | Build start | Black Swan scenarios, duplicate check, assessment check, link audit, input gates | Jev; Opus only if a merge happens | — | Passed in today's build |
| 5 | Plan and write | A planner picks sections; writers produce three sections per topic, cross-topic themes, the letter, the expert view | Kimi plans, Sonnet 5.5 writes | inputs of 110,000 to 570,000 characters per call | Done today, $4.34. Text saved |
| 6 | Clean-up | Humanizer, checks on figures, names and events, a format check on the letter | Sonnet 4.5 | — | Done today |
| 7 | Model review | A judge reads every section against the evidence and a repair model fixes what it flags | Opus 5 judges, Sonnet 5.5 repairs | 20 judge calls, one of 701,692 tokens | Ran, $20.81. 17 errors flagged, 0 repaired |
| 8 | Code checks on text | Counts in sentences against the evidence ledger; banned verdict wording | none | — | Pass |
| 9 | Freeze | Copies text, assessments, events and counts into one frozen record | none | 180 MB as coded | Fails to save |
| 10 | Reviewer | A last model review of the whole brief | Opus 5 | input 1,039,000 characters | Never run |
| 11 | Render | PPTX, HTML, DOCX, Markdown, audit file from the frozen record | none | 1,097 slides | Works in rehearsal |
| 12 | Approve | A person approves a named frozen record | none | row would be 307 MB | Would fail |
| 13 | Send | Emails the approved files | none | — | Not reached |

## 2. Problems, in the order they would hit

### A. These stop the brief from finishing

1. **The frozen record cannot be saved.** It copies the 65 MB duplicate-decision log, which no renderer reads, and the row passes PostgreSQL's 256 MB limit for one JSON object. Confirmed by the failed write at 08:24 and by the rehearsal. `wiley_publication.py:1142`.
2. **Approval cannot be saved either.** `approve_release` stores a second full copy of the frozen record in the same row: 307 MB after the first fix. A re-approval after a send keeps a third copy. Nothing reads that copy. Confirmed by rehearsal arithmetic. `wiley_delivery_service.py:1651`, `wiley_publication.py:1385`.
3. **The repair step can never run on Q4.** It sends the whole evidence ledger (17,763 events, 29 assessments) whatever was flagged: 2.5 million tokens against a 1 million limit. One line calls the unbounded ledger where a bounded one exists. Confirmed. `wiley_narrative_review.py:2630`.
4. **The reviewer's input is about 260,000 tokens and has no size check.** A comment in the code records a 164,885-token input being refused. If refused, the build ends "reviewer did not run" after everything is paid. Read. `wiley_bundle_supervisor.py:2653-2714, 3538`.

### B. These waste money on every run

5. **The model review has no cap and repeats itself.** Round 2 re-judged every section with identical prompts ($4.33 for nothing). A pass over display lines ran with nothing to review ($4.03). One call sends all six topics' ledgers (701,692 tokens, $3.89). A clean pass costs about $12; the worst case is about $37. Confirmed from the usage ledger. `wiley_narrative_review.py:2410, 2523-2537, 375-398`.
6. **A second build would pay for the model review again even if it wrote nothing new.** A stage merely named in the plan triggers it, and the planner is told to re-run flagged stages. Read. `wiley_bundle_supervisor.py:3429`.
7. **One merged duplicate starts the Opus link judge on every topic with no filter.** Read by two reviewers independently. `wiley_bundle_supervisor.py:2727-2732`.
8. **The assessment loop has no spend cap inside the build.** Up to 3 passes over 29 scenarios, about $435. The settle switch and the two judge switches are set only on my command line, not in the site's settings, so a build started from the web page runs everything at full price. Read. `wiley_bundle_supervisor.py:906-941`.
9. **Failed database reads start paid work.** A failed read of events returns an empty list and the build then extracts every topic again. A failed read of the brief looks like "no saved brief" and a download starts a full build. Read. `wiley_bundle_supervisor.py:2785`, `wiley_delivery_service.py:1179-1205`.
10. **The spend cap I used is weak.** It resets on each run, counts all site spend, polls every 60 seconds, and treats a failed ledger read as "under the cap". Builds from the web page have no cap. Read. `wiley_run_budget.py:98-113`.

### C. These make the output poor even when the build finishes

11. **Nothing limits what goes in the deck.** Every stored event is marked "in deck" by default. There is no cap, ranking or requirement that an event is linked to a scenario. That is why 17,763 events flow into every later stage: the writers' inputs, the judge's inputs, the frozen record. Read. Database facade line 14886; `wiley_event_extraction.py`.
12. **The deck is 1,097 slides.** Confirmed in rehearsal: 656 slides of scenario-assessment registers, 203 of emerging themes, 136 of evidence index, about 100 of actual brief.
13. **No scenario can reach "ready".** 23 of 29 search plans were marked "revise" by their checker and are never rewritten; coverage is "incomplete" for all 29 for further reasons (failed outside searches, held events, events without a source check). Settle runs cannot change it. So the brief says "qualified" 29 times, and the writers put "every search is still incomplete" into the executive letter. Read, with the counts from the database.
14. **The evidence job found nothing in outside news.** Before the 10 Nov fix one provider failed on all 8,595 calls and the other returned nothing on 1,608; failures were recorded as "searched, nothing found" and are never retried. After the fix 1,179 calls succeeded, during the assessments. Confirmed by query.
15. **Searches admit off-topic articles.** One rule admits an article at 30% "challenges" even when the screen's top label is "irrelevant": 376 of 3,926 admissions, 348 of them labelled irrelevant. Read, counts from the database. `wiley_evidence_search.py:138, 151-157`.
16. **The checks on the letter can remove true statements.** The event check uses the first 60 of 29,000 events as "the only verified events". The geography check matched ordinary phrases such as "in China"; both geography errors on record are false. Read. `wiley_humanizer.py:104`, `wiley_narrative_review.py:1621`.
17. **A failed writer call is silent.** A topic writer or the expert view that returns nothing is skipped; the build pays for everything after it and stops at the freeze. Read. `wiley_bundle_supervisor.py:2980-3008, 3199`.
18. **The Markdown file lacks the evidence note** about the 11 left-out articles. Confirmed in rehearsal.

### D. These can undo finished work

19. **Anything that touches an event row can mark assessments out of date.** The list is long: a duplicate merge, a link judge ruling, the window judge re-dating a row, an analyst edit, a search adding a link. Each stale scenario costs about $2.62 and changes the version stamp, which forces that topic's text and all bundle-level text to be rewritten. Read. `wiley_assessment_controller.py:2906-2937`, `wiley_publication.py:570-592`.
20. **The brief's fingerprint includes things background jobs write.** One such write after the freeze makes the frozen record stale and voids an approval. Read, frequency unknown. `wiley_publication.py:52, 683`.
21. **Faults in my patches from this morning.** The live recount of unjudged articles has no collection cutoff, so a newly collected article fails that gate again. The article-by-article check credits only readings stored under the evidence job's run id. The left-out list is dropped if extraction is re-run for the topic. Read. `wiley_evidence_gates.py:212-214, 198-201, 220-221`.
22. **The evidence monitor is on unless a setting says off**, has no spend cap, and on a new run re-versions all 29 search plans. It is off today in both places it is read. Read. `wiley_evidence_monitor.py:126-130`.

## 3. Small-batch tests, before any paid step

Free, against the live data:
- Gates, link audit, out-of-date check, freeze in memory, render, cross-format check, approval checks: `e2e_dry.py` (done, passes except sizes).
- Every writer's input: `inputs_dry.py` (done, 13 of 13 build).
- Size of each judge and repair prompt per topic, before sending: to write.
- A count of geography matches and a replay of the 17 stored findings: to write.
- Per topic and scenario, how many events the brief would print: to write.

Paid, small:
- Judge one topic's sections with a one-topic ledger: about $0.50. `_judge_one` takes a subset.
- Repair one flagged section with a bounded ledger: cents.
- One writer for one topic without saving: $0.02 to $0.45.
- One scenario assessment: about $2.62, and it changes that topic's version stamp.

Not possible as the code stands: the whole build on one topic, the duplicate decider on a subset, the model review on one topic through its normal entry point.

## 4. Where this leaves the Q4 brief

The text exists and is saved. The remaining work is fixes to code and to 17 sentences, not another build:
1. Freeze and approval size (items 1, 2): code changes, tested free in the rehearsal.
2. The 17 flagged sentences (item 3): two are false alarms; the rest need a repair that works on one section at a time, or a hand edit.
3. Deck size (items 11, 12): a decision on what the deck prints, then a code change, tested free by rendering.
4. The "all 29 qualified, every search incomplete" sentences in the letter (item 13): an editorial decision.

A second full build should not be run until items 5 to 10 are fixed, because it would pay for the model review again and could start paid work on a failed read.
