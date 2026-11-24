# Wiley Q4 2026 delivery: what the files must be

- Status: draft 3, 11 Nov 2026, revised after goldfish stages 5, 6 and 7 (section 13)
- Owner: Oliver Rochford
- Author: Claude, the operator agent in the 8 to 11 Nov sessions
- Replaces steps A5 and A6 (make the release; owner approves) of the plan, `/root/.claude/plans/witty-herding-breeze.md`. The evidence, the 29 assessments and the 21 wording edits recorded there stand. Terms not defined in section 3 are in the plan's Terms table. The working rules are the plan's Rules 1 to 7.

## 1. Context

The owner's requirement since 8 Nov has been a Q4 report as good as the Q3 one, by the same approach and in the same format.

On 11 Nov the operator sent the owner two sets of Q4 files, built to pass the pipeline's own checks and never compared with what Wiley received for Q3. The first set held a 218-page Word brief. The second cut that to 13 pages and fixed formatting in an 85-page chapters Word file. The owner then said the files do not look like the Q3 ones. He is right. Of the six Q3 files, one has a Q4 file that matches it (section 5).

The cause goes deeper than length. Since October the quarterly files have been written for an auditor: every scenario carries an assessment state, evidence counts, coverage status and evidence ids, and the files print them. Q3's files were written for a reader. This spec defines a reader edition of the Q4 quarterly files, measured against the Q3 files themselves, and leaves the auditor's edition as a backing set that is not delivered.

The owner's rule, 11 Nov: similar to Q3, and where it differs it must be better for the reader.

## 2. Goal and non-goals

Goal: Q4 files that a Wiley reader would recognise as the next issue of what they received in August. Every difference from Q3 is listed in section 6.2 with its reason. The owner sees Q3 and Q4 side by side at two checkpoints before the set is finished.

Not in this spec:
- Any change to the evidence or the 29 scenario assessments.
- Any model call, and any build.
- Any change to what the live service renders. The reader edition is an option on the renderers that is off by default (6.1).
- The pipeline backlog (Part B of the plan).
- Sending to Wiley. The owner sends.

## 3. Terms

| Term | Meaning |
|---|---|
| Q3 set | The six files in section 4, delivered 4 Aug 2026 |
| Topic report | The six topic chapters. Q3 named its files "Topic Report" |
| Quarterly report | The cross-topic brief. Q3 named its files "Quarterly Bundle", "Quarterly Report" and "Quarterly Letter" |
| Letter | The executive summary in five headed paragraphs: the bottom line; what happened this quarter; the headline tail risk; what this means for Wiley; next quarter |
| Scenario slide | One slide per scenario in the quarterly deck, built by `_add_scenario_slide` |
| Full edition | The quarterly files as the renderers make them today: deck, page, Word file, Markdown, audit file. Written for an auditor |
| Reader edition | The same record rendered for a reader: files D4, D5 and D6 of this spec |
| Backing set | The full edition of the release, kept in the release folder and not delivered |
| Argument | The verified text of one scenario's assessment. It has seven parts, among them "what changed" and "strongest challenge". Each statement lists the evidence ids it cites |
| Linked events | The events a judge linked to a scenario as supporting or challenging. A scenario's row in the frozen record holds them in two lists, `supporting` and `challenging` |
| Evidence id | "E" and a number, such as E16531. It names one event |
| Pipeline phrase | One of the phrases in section 9, check 4. They describe our process, not the subject |
| Display list | A file of text the owner approves for display: one "what changed" line per scenario, events not to show, and the "what to watch" lines (6.5) |
| Card | One of the six executive-summary items in a chapter. The topic deck gives each card one or two slides |
| Operator, owner | The agent running the session; Oliver Rochford |

## 4. The Q3 set (the reference)

The files are in `/home/orochford/`. Step 1 copies them to `data/wiley_releases/Q3_2026_reference/` on wileytest.

| # | Q3 file | Length | What it is |
|---|---|---|---|
| R1 | `Wiley_Horizons_Topic_Report_Q3_2026.pptx` | 242 slides; notes on 7 slides, 2,189 words | The six chapters as a deck |
| R2 | `Wiley_Horizons_Topic_Report_Q3_2026.html` | 503 KB; prints to 105 pages | The six chapters as a page, ten sections per topic |
| R3 | `Wiley_Horizons_Topic_Report_Letter_Q3_2026.docx` | 2 pages | A letter for the topic report |
| R4 | `Wiley_Horizons_Quarterly_Bundle_Q3_2026.pptx` | 118 slides; notes on 7 slides, 731 words | The quarterly report as a deck |
| R5 | `Wiley_Horizons_Quarterly_Report_Q3_2026.html` | 133 KB; prints to 27 pages | The quarterly report as a page |
| R6 | `Wiley_Horizons_Quarterly_Letter_Q3_2026.docx` | 2 pages, 511 words | The letter for the quarterly report |

R5 has nine sections, in this order: Executive summary; Expert view — emerging themes; Calibration — where consensus and evidence diverge; What's changed; Strategic overview; Cross-cutting themes; Executive decision framework; By topic; Events explorer.

`Wiley_Horizons_Executive_Summary_Q3_2026.docx` (3 Aug) has the same text as R3 and is an earlier copy of it.

## 5. Where the 11 Nov Q4 files stand against Q3

Measured on 11 Nov from the second release folder, `data/wiley_releases/Q4_2026/da220c5a…-r2/`. The owner has these pairs as a 59-sheet PDF (checkpoint 1, `data/wiley_releases/Q4_2026/review/`).

| Q3 file | Q4 file sent | Same as Q3? |
|---|---|---|
| R1 topic deck, 242 slides | `chapters.pptx`, 285 slides | No. See 5.1 |
| R2 topic page, 105 printed pages | `chapters.html`, 109 printed pages, same ten sections per topic | Yes |
| R3 topic letter, 2 pages | None. An 85-page `chapters.docx` was sent, which Q3 never had | No |
| R4 quarterly deck, 118 slides | `brief.pptx`, 134 slides, same template | No. See 5.2 to 5.4 |
| R5 quarterly page, 27 printed pages | `brief.html`, 450 printed pages | No. See 5.5 |
| R6 quarterly letter, 2 pages | `brief.docx`, 13 pages | No |

### 5.1 The topic deck

| Kind of slide, topic 1 | Q3 | Q4 |
|---|---|---|
| Scenario slides | 14 | 13 |
| Executive-summary card slides | 6 | 12 |
| Article-reference slides | 2 | 7 |
| Emerging-theme slides | 4 | 0 |
| All slides in the topic | 41 | 46 |

- Cards. The renderer gives a card a second slide when any of its fields passes a length threshold (`topic_report_pptx.py`). The second slide adds no text; it shows the decision fork and action window in larger boxes. All 36 Q4 cards pass a threshold.
- Themes. The topic deck takes emerging themes only from an assessment of the chapter's own forecast run. The Q4 chapters were written fresh on 9 Nov and have no such assessment, so the deck has no theme slides.
- Speaker notes: 23,261 words on 84 slides against Q3's 2,189 on 7. Each card slide's notes hold the card as raw JSON. Notes travel inside the file Wiley opens.
- A "What We Monitor" slide is in Q3. The operator has not confirmed whether Q4 has it; step 1 does.

### 5.2 The quarterly deck

Same in both: cover, headline findings, letter, strategic overview, what's changed, cross-cutting themes, decision framework, three horizons overview, and per topic a divider, future horizons, briefing synthesis, scenario slides, emerging themes, black swans, then methodology.

Different in Q4:
- 11 scenario-assessment register slides and 16 assessment-history slides. Q3 had neither.
- 6 key-insights, 6 strategic-recommendations and 6 next-steps slides. Q3 had these in the topic deck only.
- The letter takes two slides. The renderer splits a letter over 330 words; that rule was added on 16 Oct after a review called a one-slide letter "a 500-word essay at small type". Q3's 511 words were on one slide.
- 22 emerging-theme slides against Q3's 52.
- Speaker notes of 301,729 words on 59 slides, against Q3's 731 words on 7.
- Evidence ids in the prose of recommendation slides, for example "(E28158, E28159)", with nothing in the deck to resolve them.

### 5.3 The headline findings slide

Both have four tiles (topics, scenarios, articles analysed, emerging themes) and a "WHAT TO WATCH THIS QUARTER" panel.

- Q3's panel: "Most expect this — but it isn't happening yet", then a scenario; "Few expected this — but it's starting to happen", then a scenario or "No clear gap this quarter".
- Q4's panel: "Verified assessments — 29 of 29 scenarios (showing 4 of 29)", then four lines ending "Assessment qualified", then "Not assessed (blocked, missing or out of date) — 0 of 29 scenarios". It points the reader to the register slides.
- Q4's emerging-themes tile says 203. The deck shows 22.

### 5.4 The scenario slide: the largest difference a reader sees

A Q3 scenario slide reads:
- "FORECAST BASIS · 80% of sources framed this as likely at forecast time"
- "Outlier watch: …"
- "NEW EVIDENCE SINCE FORECAST · confirming", then up to four dated events
- "COUNTER-EVIDENCE", then events or "None this cycle."
- "READ: Consensus holding — sources expected this and the evidence is bearing it out."

A Q4 scenario slide reads:
- "Horizon: H1 — Declining System · Assessment qualified"
- "BASELINE · 75% at forecast time (source not recorded; not a measured share of sources)"
- "Outlier watch: …"
- "SUPPORTING LINKED EVENTS SINCE FORECAST (13) · showing 2 of 13, full list in notes · +1 reported, source text not checked (in notes)", then two events with numbered outlets
- "CHALLENGING LINKED EVENTS (1) · …", then one event
- "EVIDENCE: Assessment qualified. Evidence pack: 14 supporting, 2 challenging, 1350 held. Reported, source text not checked: 1 supporting, 1 challenging. Coverage: Search incomplete."
- No "READ" line.

The October rebuild removed "READ" because in Q3 it was computed from event counts, and a count is not a verdict. Nothing readable was put in its place.

The assessments do hold a statement of what changed for every scenario. Measured across the 29 first what-changed statements in the frozen record:

| Measure | Count of 29 |
|---|---|
| Stated as fact (the other 2 as inference) | 27 |
| 240 characters or fewer | 18 |
| Longer, with no sentence end by 240 characters | 11 |
| Contain auditor's wording ("the pack records", "pinned", "component c1", "in the window") | 10 |
| Cite at least one linked supporting event | 14 |

So the statements cannot be printed as they are on every slide, and the events an argument cites are often not the linked events the slide can show with a date and outlet.

One slide lists a hard-drive failure statistic as challenging a scenario about AI and research credibility. It is not a ranking accident. That scenario was written with a component about hard-drive failure rates, and its assessment cites this event against that component. A reader will still find it odd.

### 5.5 The quarterly page

Q4 has all of Q3's sections except one, and four more.
- Lost: "Calibration — where consensus and evidence diverge", a grid of consensus against evidence with a drawer of events per scenario. Its slot now holds a grid titled "Evidence by scenario", whose drawer prints "Assessment qualified (29 of 29)", "Linked supporting events", "Search coverage" and event ids.
- Added: "Scenario assessments", "Evidence index", "Stored assessment history". With the long drawers they make up nearly all of the page's 130,913 words.
- Q3's events explorer had a filter by direction. Q4's has none.

## 6. The Q4 set

| # | Q4 file | For | Made from |
|---|---|---|---|
| D1 | `Wiley_Horizons_Topic_Report_Q4_2026.pptx` | R1 | The six chapter runs, re-rendered |
| D2 | `Wiley_Horizons_Topic_Report_Q4_2026.html` | R2 | `chapters.html` of the second release, unchanged |
| D4 | `Wiley_Horizons_Quarterly_Bundle_Q4_2026.pptx` | R4 | The frozen record, reader edition |
| D5 | `Wiley_Horizons_Quarterly_Report_Q4_2026.html` | R5 | The frozen record, reader edition |
| D6 | `Wiley_Horizons_Quarterly_Letter_Q4_2026.docx` | R6 | The frozen record, reader edition |

D3, a topic-report letter for R3, is open point 2. The default is not to make one for Q4.

Nothing else is delivered. The 85-page chapters Word file and the 13-page brief Word file are dropped. The backing set stays in the release folder.

### 6.1 The reader edition

One new keyword, `edition`, on `build_bundle_pptx` (`forecast_bundle_pptx.py`), `build_bundle_html` (`forecast_bundle_html.py`), `build_bundle_docx` (`forecast_bundle_docx.py`), `append_history` (`wiley_report_history.py`) and `render_format` (`wiley_publication.py`). Its default, `"full"`, leaves every output as it is today. `"reader"` applies section 6.4.

- The live service never passes it, so its downloads, its approval path and its cross-format check do not change. `RENDERER_VERSION` is unchanged.
- Proof: before and after the code change, the rehearsal renders the full edition from one frozen record and the sha256 of each of the five full files must be equal.
- The rules that choose text and events for the reader edition live in one new module, `app/services/wiley_reader_edition.py`, as pure functions over the frozen record and the display list. The deck, the page and the checks call the same functions.

### 6.2 Differences from Q3, and why each is better or necessary

"Done" means the 11 Nov files already have it. "This spec" means it is made here.

| Difference | Where | Reason | State |
|---|---|---|---|
| Every chapter citation checked against its stored source; 47 findings settled in the stored chapter text | D1, D2 | Better: Q3's citations were not checked | Done |
| Black Swans text with formatted labels and no internal ids | D1, D2 | Better: a re-render of Q3 shows raw markdown | Done |
| About 7 article-reference slides per topic, against 2 | D1 | Better: each Q4 chapter cites about 50 articles and lists them | Done |
| Two slides per executive-summary card, against 1 | D1 | Better: Q4's card text is longer, and the second slide shows the fork and window at readable size | Done |
| No emerging-theme slides | D1 | Necessary: the Q4 chapters have no tracked assessment to take themes from. The themes are in D4 | Done |
| Scenario slides name the outlet for each event, by number | D4 | Better: Q3 gave events with no source | Done |
| "WHAT CHANGED" on each scenario slide where Q3 had "READ" | D4, D5 | Better: a statement from the verified assessment, in wording the owner approves. Q3's "READ" was computed from a count | This spec |
| Forecast basis worded as an estimate | D4, D5 | Necessary: Q3's figure was a share of sources. Q4's is the forecast model's estimate, and the slide must not suggest otherwise | This spec |
| Key insights, recommendations and next steps per topic, 18 slides | D4 | Better: the reader gets the actions without opening the topic deck | Done |
| The letter on two slides | D4 | Better: the 16 Oct review found one slide unreadable at that length | Done |
| "What to watch" gives the quarter's main changes, not consensus gaps | D4 | Necessary: Q3's gaps were computed from counts, the same fault as "READ" | This spec |
| The grid in the calibration slot shows events per scenario, with no consensus axis | D5 | Necessary: same reason | This spec |
| One sentence saying what the evidence read did not cover | D4, D5, D6 | Better: Q3 said nothing about coverage | Done |
| At most six emerging-theme slides per topic, 22 in all, against 52 | D4 | Necessary: Q4's themes per topic are 188, 4, 2, 5, 1 and 3 | Done |
| "None this quarter." where Q3 said "None this cycle." | D4, D5 | Better: the reader's word | This spec |
| No evidence ids in the text | D4, D5, D6 | Necessary: the index that resolves them is in the backing set. The evidence is offered on request | This spec |

### 6.3 Rules for every delivered file

1. Same sections in the same order as its Q3 counterpart, except for a difference listed in 6.2.
2. Length within the figure section 6.4 gives for that file.
3. No pipeline phrase in the visible text or in speaker notes.
4. No raw markdown, no evidence ids, no JSON, in the visible text or in speaker notes.
5. Speaker notes hold only what Q3's held: the numbered key on the Three Horizons overview slide and the per-topic horizons slides, 7 slides in each Q3 deck.
6. Any other difference from Q3 found in review is a defect.

### 6.4 File by file

**D1, topic deck.** Re-rendered from the six pinned chapter runs by the cycle script's render stage (`scripts/wiley_quarterly_cycle.py`, as on 11 Nov). The run ids are those in `data/topic_reports/cycle_Q4_2026__c4b7f4cb.json`.
- Change 1, speaker notes. The card slides stop writing the card as JSON to the notes, and their footer "full scenario names in notes" is reworded to name the scenarios or dropped (`topic_report_pptx.py`). The code check that reads those notes (`topic_report_artifact_checks.py`) applies to reviewed-report decks, not to this deck; the operator confirms that in step 1 before changing the writer.
- Change 2, the "What We Monitor" slide. If step 1 finds it missing, the operator finds which render path dropped it and restores it. Its figures are counted at render time, so the slide carries the date.
- No other change. Check: the text of every slide of D1 equals the 11 Nov `chapters.pptx`, slide for slide, except the card footers and the monitoring slide.
- Length: 285 or 286 slides against Q3's 242. The difference is 36 more card slides and about 30 more reference slides, less 23 theme slides; all three are in 6.2.

**D2, topic page.** `chapters.html` of the second release, renamed. If it fails check 4 of section 9, the fault is fixed in the renderer and both D1 and D2 are re-rendered.

**D4, quarterly deck, reader edition.**
- Not printed: the register slides, the assessment-history slides, the evidence index.
- Speaker notes per rule 5. Each writer of notes in `forecast_pptx_export.py` and `forecast_bundle_pptx.py` is switched off in the reader edition except the horizons key. Two visible pointers are reworded: "+N more — see speaker notes" becomes "+N more in the HTML report"; a slide that shortens text and kept the full text in its notes ends "Full text in the HTML report."
- Evidence ids in parentheses, such as "(E28158, E28159)", are removed from prose at render.
- Headline findings. The tiles stay. The emerging-themes tile gives the number of theme slides in the deck. "WHAT TO WATCH THIS QUARTER" prints the lines the display list gives (6.5), at most four.
- Scenario slide:

| Line | Reader edition |
|---|---|
| Horizon | "Horizon: H1 — Declining System". No state |
| Basis | "FORECAST BASIS · estimated 75% likely at forecast time". When the record marks a measured share: "FORECAST BASIS · 80% of sources framed this as likely at forecast time", as Q3 |
| Outlier watch | Kept, as Q3 |
| Evidence heading | "NEW EVIDENCE SINCE FORECAST · confirming" |
| Events shown | From the row's `supporting` list only. Those the argument's what-changed statements cite come first, in the order cited; then the others in the renderer's present order. At most three |
| Counter heading | "COUNTER-EVIDENCE" |
| Counter events | From the row's `challenging` list only. Those the argument's strongest-challenge statements cite come first. At most two, and at most one when three supporting events are shown, because the slide has room for four rows. None: "None this quarter." |
| Source row | The numbered outlets at the foot, as now |
| Closing line | "WHAT CHANGED:" and the scenario's line from the display list |

  - An event on the display list's "do not show" list is skipped.
  - Events marked "reported, source text not checked" are not shown.
  - A cited id that is not a linked event has no date or outlet and is not shown.
  - If the lines do not fit, the closing line stays, then supporting rows, then counter rows.
- The methodology slide gains one sentence: "Forecast-basis percentages are the forecast model's estimate at forecast time unless a slide says they are a share of sources."
- Length: 134 minus 11 register and 16 history slides: 107. Limit 118.

**D5, quarterly page, reader edition.**
- Q3's nine sections in Q3's order. "Scenario assessments", "Evidence index" and "Stored assessment history" are not printed.
- The calibration slot keeps a grid and a drawer per scenario, as Q3 had. Title: "Evidence by scenario". Each cell gives the scenario and its numbers of linked supporting and challenging events, labelled "supporting" and "challenging". The drawer gives the basis line, the what-changed line and the linked events with date and outlet, all by the same functions as D4. No state, coverage or ids.
- The events explorer lists linked events only and regains Q3's filter by direction.
- The data embedded in the page holds only the fields the page prints.
- Size: measured from a trial render in step 4 and recorded here; it must be under 1 MB and print to under 60 pages.

**D6, quarterly letter, reader edition.** Title, period, the five headed paragraphs, the sign-off, the evidence sentence ("Evidence note: 11 approved articles in the evidence window were approved after the evidence read and are not covered by this brief…", as the frozen record words it), and the AI disclosure line. No register, tables or history. Two pages.

**D3, topic letter.** Not made by default. In Q3 it was written by the letter stage of the quarterly pipeline over the topic report's data. A single-stage call exists (`regenerate_single_stage`, stage "exec_summary"), but it is a model call, and it reads assessments that the Q4 chapters do not have. The alternatives are in open point 2.

### 6.5 Three lists of text the owner approves

Nothing in these lists is saved or rendered before the owner agrees it. Each is presented as the 11 Nov wording list was: item by item, before and after.

1. **The letter cut.** The letter is 702 words and Q3's was 511. D6 must be two pages. The operator proposes whole sentences to cut until the Word file is two pages, expected at about 600 words, without rewording. Saved with `db.facade.patch_brief_field` on `exec_summary.letter`, then `clear_release_approval`, as on 11 Nov; this appends to the brief row's `edit_history`, touches the review row and changes the publication hash. The full old letter is kept in the list file.
2. **Prose with pipeline phrases.** The operator lists every sentence in the saved prose that contains a pipeline phrase, such as "The directed search for evidence is unfinished for these scenarios" and the ten topic-level sentences about incomplete search coverage that were left in place on 11 Nov. For each: delete, or reword without adding a fact. Saved with `patch_brief_field` or `patch_topic_summary_field`, as on 11 Nov.
3. **The display list.** A file, `display_list.json`, in the release folder. It is not saved to the database. It holds:
   - for each of the 29 scenarios, the "what changed" line: the first what-changed statement, word for word where it is 240 characters or fewer and has no auditor's wording (13 of the 29, counted on the frozen record), otherwise shortened by removing clauses, with no added fact;
   - events not to show, by evidence id, with the reason, starting with the hard-drive event of 5.4 if the owner wants it off the slide;
   - up to four "what to watch" lines for the headline findings slide, each one a scenario's what-changed line.

## 7. Alternatives considered

| Decision | Chosen | Rejected, and why |
|---|---|---|
| How to get reader files | A reader edition that is off by default | Change the renderers outright: the live service's downloads, approval path and cross-format check would change with them |
| The scenario slide's closing line | "WHAT CHANGED", worded from the assessment and approved by the owner | Q3's "READ" verdict: computed from counts. A renderer rule that cuts the stored statement at 240 characters: 11 of 29 have no sentence end by then and 10 hold auditor's wording |
| Which events a slide shows | Linked events in the judged direction, with those the argument cites first | Events the argument cites, by the part of the argument that cites them: one event can be cited in two parts, and half the first statements cite no linked supporting event |
| An off-topic-looking event | Owner decides per event on the display list | Hide by the search screen's label: the label is not known to reach the renderers and the assessment would still rest on the event |
| The evidence material Q3 did not have | Kept as the backing set | Inside the delivered files: that produced 1,097 slides and 218 pages. A new appendix file for Wiley: a 7 MB page in pipeline phrases for a reader who has not asked for it |
| Full arguments in the deck | Not printed in the reader edition | The owner decided on 19 Oct that the deck prints them. His choice of option (a) on 11 Nov (plan, step A2) reversed that; this spec keeps the reversal |
| The calibration grid | Events per scenario, no consensus axis | Q3's grid: a verdict from counts. A plain table: Q3 had a grid and drawer, and the drawer is where a reader sees a scenario's events |
| The letter in the deck | Two slides | One slide as Q3: the 16 Oct review rejected it at this length |
| Cards and themes in the topic deck | As rendered on 11 Nov | One slide per card: smaller type for longer text. Themes from the tracked assessments: the renderer forbids mixing another run's data into a chapter, because the formats then disagreed |
| Topic letter | Not made by default | See open point 2 |

## 8. Risks

| Risk | What the operator does |
|---|---|
| The reader option changes the full edition by accident | The sha256 comparison in 6.1 runs after every code change |
| A scenario has no linked event in a direction | The slide prints "None this quarter." The what-changed line still states the change |
| Shortening a what-changed statement changes its meaning | The owner sees each line next to the full statement before it is used |
| The letter cut changes the publication hash | Expected. The release is made after the cut and the backing set is rendered from the same record |
| The owner rejects the direction at checkpoint 2 | Only the reader option and one slide exist by then, and the option is off by default; nothing delivered or live has changed |
| The live service picks up changed files at a restart | The default edition is byte-identical, so its output does not change |
| The files still do not look like Q3 | The owner sees pairs at two checkpoints and at the end |

## 9. Acceptance

The acceptance is the owner looking at Q3 and Q4 side by side. The scripts support that look; a passing script is not acceptance.

**How pairs are made** (`work/q4_brief/pairs.py`, used for checkpoint 1).
- Decks and Word files are rendered with `soffice --headless --convert-to pdf`, pages with `pdftoppm`.
- HTML pages are printed to PDF by headless Chromium through Playwright, at a 1200-pixel width, with every collapsed section opened first. LibreOffice does not run the pages' scripts.
- Letters are paired page by page. Decks are paired by kind of slide and topic: the first slide of each kind in each topic, Q3 left and Q4 right. A kind is recognised by its title or eyebrow text, with the list in `pairs.py`. Where one side has no such slide, the sheet says so. Pages are paired section by section.

**Checkpoint 1, done 11 Nov.** The six pairs from the 11 Nov files, 59 sheets, emailed to the owner.

**Checkpoint 2.** The owner receives: the three lists of 6.5 for approval; the pair for D6 with the cut letter; and three reader-edition scenario slides next to their Q3 equivalents, one with events both ways, one with none, one whose statement had to be shortened.

**Final checks.**
1. Pairs for all files, as above, with every slide of D4 and every page of D6.
2. Order: the sequence of slide kinds or section headings for each pair, and the differences. Each must be in 6.2.
3. Length against 6.4.
4. Wording: a script lists every match, in visible text and speaker notes, of: "Assessment qualified", "Assessment ready", "evidence pack", "linked events", "linked supporting", "search incomplete", "search coverage", "source text not checked", a number followed by "held", "the pack", "pinned", "component c" and a digit, "verified assessment", "register", an evidence id (`\bE\d{3,6}\b`), `**`, and a line beginning `{"`. For an HTML page, visible text is the rendered text and not the page's scripts. The operator reads the list and explains any match that is left.
5. One record, three files: the letter's text is the same in D4, D5 and D6 once bold marks, citations and line breaks are removed; each scenario's title, horizon, basis line, what-changed line and shown events are the same in D4 and D5. This is a new function, `reader_edition_problems`, in the new module. The existing `cross_format_problems` still runs on the full edition and must report 0.
6. Read: the operator reads every page of D6 and every slide of D4 as images, and states for D1, D2 and D5 what was read in full and what was sampled.
7. Unchanged: the text checks print 0; the 29 assessments are unchanged and none is out of date; the only database writes are lists 1 and 2 of 6.5; no model call was attempted.

## 10. Work, in order

0. The owner answers section 11 or accepts the defaults. The operator proceeds on the defaults when the owner says to continue.
1. Reference folder. Confirm the "What We Monitor" slide and the scope of the notes check. Draft the three lists of 6.5 from the frozen record and the saved prose.
2. The `edition` keyword and the new module, with the default proven byte-identical. The reader scenario slide. The reader Word letter.
3. Checkpoint 2.
4. After the owner's answer: save lists 1 and 2. The rest of D4 (headline findings, notes, ids, removed slides). D5.
5. D1: the notes change and the monitoring slide. D2: renamed.
6. Release, by the `--release` option of `work/q4_brief/e2e_dry.py` extended for the reader edition. It refuses on the conditions of the plan's step A5.3 and on any problem from check 5. It writes `data/wiley_releases/Q4_2026/<publication hash>-reader/`: the delivered files under their names from section 6; `backing/` with the full deck, page, Word file, Markdown, audit file and frozen record; the three lists; the 11 Nov wording list; and `release_manifest.json` with the sha256 of each file. The release checksum is the sha256 of the manifest.
7. The final checks of section 9. Handover with the pairs and the check results. The owner approves by replying with the release checksum; the reply is saved as `approval.txt` in the folder.

## 11. Open points for the owner

Each has the default the operator takes when told to continue.

1. "WHAT CHANGED" in place of Q3's "READ" line, worded from the assessment and approved by you line by line, or a one-line verdict back? Default: "WHAT CHANGED".
2. The topic letter (R3 in Q3). Default: not made for Q4, because the Q4 chapters lack the data Q3's letter was written from. Alternatives: (a) the operator assembles one from chapter sentences for your approval; (b) one model call to the letter writer, tried once, cost to be measured first.
3. Keep the 18 key-insights, recommendations and next-steps slides in the quarterly deck? Default: keep.
4. The backing set: kept with us and offered on request, or sent to Wiley? Default: kept with us.
5. The hard-drive event on the "Credibility Crisis" slide: show it, as the assessment cites it, or leave it off? Default: leave it off the slide.
6. The topic deck keeps two slides per card and has no theme slides, both unlike Q3. Accept, or change? Default: accept.

## 12. Files changed

Code, in `app/services/`, edited in the working copy on branch `q4-cycle` and copied to the live tree by the plan's Rule 2:
- `wiley_reader_edition.py` (new): the event choice, the what-changed line, the phrase list, `reader_edition_problems`.
- `forecast_bundle_pptx.py`, `forecast_pptx_export.py`: the `edition` keyword; in the reader edition the scenario slide, headline findings, removed slides, notes and ids.
- `forecast_bundle_html.py`: the `edition` keyword; the nine sections, the grid and drawer, the explorer filter, the embedded data.
- `forecast_bundle_docx.py`: the `edition` keyword; the letter only.
- `wiley_report_history.py`, `wiley_publication.py`: pass `edition` through; no history pages in the reader edition.
- `topic_report_pptx.py`: card notes and footer; the monitoring slide if missing.

Scripts in `work/q4_brief/`: `pairs.py` (exists), `e2e_dry.py` (reader release and check 5), and new `lists_draft.py` for the three lists.

## 13. Review record

| Stage | Reviewer | Findings | Main changes made |
|---|---|---|---|
| 5 Zoom out | zoom-out | 3 blocker, 9 major | The Q3 page has nine sections and a calibration grid the first draft missed; no new appendix file; two owner checkpoints; HTML pairs rendered in a browser; speaker notes brought into scope |
| 6 Comprehension | comprehension | 7 blocker, 17 major | Rules stated in terms of the record's fields; builders and files named; the letter cut moved before the letter is shown; the phrase list closed; pairing rule defined |
| 7 Critic | design | 4 blocker, 11 major | The reader edition as an option that is off by default, so the live service and the full files do not change; events chosen from linked events in the judged direction; the what-changed line taken from an owner-approved display list after a count showed 11 of 29 statements cannot be cut by rule; the hard-drive event explained; topic deck left as rendered, with its differences listed; topic letter not made by default |
