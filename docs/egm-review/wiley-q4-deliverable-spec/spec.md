# Wiley Q4 2026 delivery: make the files with the code that made Q3

- Status: draft 5, 11 Nov 2026, revised after three goldfish reviewers read draft 4 (section 14)
- Owner: Oliver Rochford
- Author: Claude, the operator agent in the 8 to 11 Nov sessions
- Replaces draft 3 (kept beside this file as `spec_draft3.md`), which proposed a new "reader edition" inside the live renderers. It also replaces steps A5 and A6 of the plan at `/root/.claude/plans/witty-herding-breeze.md`. The evidence, the 29 assessments and the 21 wording edits recorded in that plan stand.

## Summary

- Wiley accepted the Q3 files in August. The owner rejected the Q4 files of 11 Nov because they do not look like Q3.
- The Q4 text and evidence are finished and saved. Only the rendering is wrong.
- This spec renders the saved Q4 content with the renderer code as it stood on the day Q3 was delivered (commit `c5cd59fe`, 4 Aug 2026), run from a scratch copy. The live site's code is not changed.
- A new script, the driver, prepares the inputs. It cleans leftover markup and ids, rewords three sentences, and chooses which themes and events the old code is given.
- The old code gets one patch of five strings, so that it no longer says a figure was measured from sources when we cannot show that.
- Each scenario slide keeps Q3's "READ" line. The owner decided this on 11 Nov.
- Five files are delivered, named as in Q3. The audit-style files from 11 Nov stay where they are as backing and are not delivered.
- Cost: no model call, $0. Nothing is written to the database before the owner approves. After approval the three reworded sentences are saved there.
- The owner has one step: read one email and reply "approve", or name changes. Two defaults in that email are the owner's to overturn (section 12). Until the live code is fixed, the owner should not use the site's download buttons for delivery.
- Three trials on 11 Nov already produced these files in rough form. Their measurements are in section 5.

## 1. Context

The Q3 set was made on 4 Aug 2026 and delivered. In October the brief's pipeline was rebuilt so that every statement rests on recorded evidence. The renderers were rebuilt with it, and they now print the pipeline's own bookkeeping: assessment states, evidence-pack counts, event ids, search limits.

On 11 Nov the owner received two Q4 sets and rejected both. Measured against Q3:

| | Q3 | Q4 as sent on 11 Nov |
|---|---|---|
| Brief deck | 118 slides, 731 words of speaker notes | 134 slides, 301,729 words of notes |
| Brief page, printed | 27 pages | 450 pages |
| Brief in Word | 2 pages | 13 pages |
| A scenario slide's verdict | "Consensus holding — sources expected this and the evidence is bearing it out." | "Assessment qualified. Evidence pack: 14 supporting, 2 challenging, 1350 held" |

The owner's instruction: the Q4 files should be like Q3, and where they differ they should be better. On the one open design choice the owner chose Q3's "READ" line.

## 2. Goal and non-goals

Goal: five Q4 files that a Wiley reader would recognise as the next issue of the Q3 files, built from the Q4 text and evidence already saved, and approved by the owner by reply.

Not in this spec:

- Any change to the live renderers, or a restart of the wileytest service. A reader mode in the live code is the right fix for Q1 2027 and is a follow-up (section 11).
- Any model call, build or re-freeze.
- New text. The only text changes are the three sentences in section 6.3.
- The topic report letter, the 2-page Word summary of the chapters that Q3 had. It needs a stored summary that does not exist for Q4, and making one is a paid model run. See open point 2.
- Sending to Wiley. The owner sends.

## 3. Terms

| Term | Meaning |
|---|---|
| Brief | The cross-topic quarterly report. Q3 named its files "Quarterly Bundle" (deck), "Quarterly Report" (web page) and "Quarterly Letter" (Word) |
| Chapters | The six topic chapters. Q3 named its files "Topic Report" (deck and web page) |
| Live tree | `/home/orochford/tenants/wileytest.aunoo.ai`. Every relative path in this spec starts there |
| Working copy | `/home/orochford/tenants/wileytest.aunoo.ai.q4`, branch `q4-cycle`. Commits are made here, never in the live tree |
| Release folder | `data/wiley_releases/Q4_2026/da220c5a95a17cdae556f4fd5570ed71dfdd3fb431331a2c62459676b0292e33-r2/`, written on 11 Nov. It is not changed except that this spec adds a subfolder to it |
| Frozen record | `frozen_record.json.gz` in the release folder: one saved copy of the brief's text, assessments and events. Called `R` below |
| Q3 renderer | The files under `app/` at commit `c5cd59fe` of the repository at `/home/orochford/tenants/bugfixing.aunoo.ai` (4 Aug 2026, 09:22). An unpatched copy is at `work/q4_brief/aug_c5cd59fe/`. File names in section 7 are under its `app/services/` |
| Q3 files | In `/home/orochford/`: `Wiley_Horizons_Quarterly_Bundle_Q3_2026.pptx`, `Wiley_Horizons_Quarterly_Report_Q3_2026.html`, `Wiley_Horizons_Quarterly_Letter_Q3_2026.docx`, `Wiley_Horizons_Topic_Report_Q3_2026.pptx`, `Wiley_Horizons_Topic_Report_Q3_2026.html` |
| Scenario | One forecast claim under a topic. Q4 has 29 across six topics |
| Evidence pack | For one scenario, the events its assessment checked and counted as supporting or challenging: `R["scenario_rows"][n]["supporting"]` and `["challenging"]` |
| Basis figure | The percentage on each scenario slide, for example 75%. It is `deck_info.consensus_pct` on the scenario, the same field Q3 printed |
| READ line | The one-line verdict at the foot of a scenario slide. The Q3 renderer computes it from the basis figure and the numbers of confirming and countering events (`_calibration_read` in `forecast_pptx_export.py`) |
| Theme | An emerging theme: a cluster of recent articles outside the scenarios, stored in `surprises` on a topic's assessment |
| Operator | The agent running the session. The operator does every step |
| Owner | Oliver Rochford. One step: the approval in section 8, step 7 |

## 4. The route

1. The Q4 content is read from saved inputs. Nothing is recomputed.
   - Brief: the frozen record alone. Trial 3 rendered all three brief files from that one file with the database and model calls blocked.
   - Chapters: the six pinned chapter runs. `work/q4_brief/chap_dump.py` reads them once with the live code's `resolve_items`, with writes blocked, and saves them as `work/q4_brief/chap_inputs.pkl`. It is a separate script because it needs the live code, and the driver's `app` package is the Q3 renderer.
2. The driver prepares those inputs (section 6).
3. The driver calls the Q3 renderer's own functions on them (section 7).
4. The driver writes the five files and a manifest and runs the checks in section 9.

Why this route and not a new mode in the live renderers: the Q3 look comes from about 4,700 lines of deck, page and Word code that Wiley has already accepted. Reproducing that look inside the rebuilt renderers means changing about a dozen slide builders and a page that a script assembles in the browser, then proving the result matches. Running the accepted code needs a driver of about 250 lines and a five-string patch.

## 5. What the trials showed

Three trials ran on 11 Nov with no model call. Their output is in `work/q4_brief/out_aug/`, `out_aug2/` and `out_aug3/`. Trial 3 (`q3style_trial3.py`) is the closest to this spec. The chapters trial is `chap_aug_render.py`.

| File | Q3 delivered | Q4 trial | Note |
|---|---|---|---|
| Brief deck | 118 slides, notes 731 words | 83 slides, notes 804 words on 7 slides | Same slide kinds as Q3. The gap is theme slides: Q3 had 52, the trial 16 |
| Brief page | 27 printed pages, nine sections | 73 printed pages, the same nine sections | Longer because Q4 has 514 evidence events against Q3's 129 |
| Brief letter (Word) | 2 pages, 511 words | 2 pages, 730 words | |
| Chapters deck | 242 slides, notes 2,189 words on 7 slides | 221 slides, notes 2,281 words on 7 slides | Same slide kinds as Q3 except theme slides: Q3 had 23, the trial none |
| Chapters page | 105 printed pages | 130 printed pages | |

The scenario slides came out in Q3's form: "FORECAST BASIS", "NEW EVIDENCE SINCE FORECAST · confirming", "COUNTER-EVIDENCE", "READ". The headline findings slide carries Q3's "Most expect this — but it isn't happening yet" panel.

The trials also showed five faults. Each is handled in section 6 or 7.

| Fault seen in the trial files | Count | Handled in |
|---|---|---|
| Raw markdown and internal ids in Black Swan text, for example `**TRAJECTORY**: The amplification pathway amp_001 identifies…` | 24 in the brief deck, 96 in the chapters deck | 6.1 |
| Event ids in prose, for example "(E28158, E28159)" | 33 visible in the brief page | 6.1 |
| Three sentences that use the pipeline's word "qualified" | 3 | 6.3 |
| One topic's themes are unnamed keyword clusters from other subjects: "quantum, entanglement, qubit" and "pmy-phd" under Attacks on Expertise | 188 themes | 6.2 |
| The basis line says "75% of sources framed this as likely at forecast time" | 29 slides, 29 page entries | 7.2 |

## 6. What the driver does to the inputs

The driver is one new file, `work/q4_brief/q3style.py`. It changes only the copies it holds in memory. It never writes to the database.

### 6.1 Text cleaning

Both rules apply to string values only. Other values are left as they are.

1. Event ids in prose. In every string of `R["bundle"]`, each topic's assessment `summary`, `R["eos_per_topic"]` and the chapter inputs, each bracketed group of ids is removed, matched by `\s*\((?:E\d+(?:,\s*)?)+\)`. A bare id left in prose after this is not removed. It fails check 6 instead, so that a sentence is never silently broken. Lists stored under a key ending `evidence_ids` are emptied: the Q3 renderer never reads them, and left in they sit in the page's source.
2. Labelled paragraphs and pathway ids. In the tail-risk scenarios only (`R["eos_per_topic"]` and the Black Swan fields of the chapter inputs), each string goes through `plain_labelled_text` from the live tree's `app/services/topic_report_text.py`. It turns `**TRAJECTORY**: …` into "Trajectory: …" and removes ids that start `amp_`, `sig_` or `evt_`. This function produced the corrected chapters on 11 Nov. The driver loads that one file by its path with `importlib`.

Rule 2 is kept to the tail-risk text because the function removes every `**`, and the Q3 renderer needs those markers in the letter, the strategic overview and the expert commentary, where it turns them into bold.

### 6.2 Which themes and events the renderer is given

**Themes.** A theme is given to the renderer only when it has a written name, which the data marks with a `label_rationale` field. There is no cap; Q3 had none.

On today's data that is 15 themes: Open Science 4, Patent Cliffs 2, Quantum 5, Scientific Publishing 1, Federal R&D 3. Attacks on Expertise has none, because its 188 clusters were never named and are off-subject. In the brief deck the theme slides, the headline slide's "Emerging themes" tile and the contents slide all read the same list, so they will show 15.

The chapter inputs carry no themes. The driver sets each chapter item's `surprises` to the same list the brief uses for that topic. The Q3 chapters deck shows at most four themes per topic, the largest first (`topic_report_pptx.py`, lines 1896 to 1901), so Quantum shows four there and five in the brief deck. The chapters page shows no themes, as in Q3. The trials did not run this; step 5 is its first run. If the chapters deck fails with themes set, the driver is run with `--no-chapter-themes`, and the email says the chapters deck has no theme slides.

**Events.** For each scenario the renderer is given that scenario's evidence pack: `supporting` as confirming, `challenging` as countering. On today's data that is 337 supporting and 244 challenging entries over 514 distinct events. Events the assessment did not check are not given.

The driver passes one copy of an event for each scenario it belongs to, each copy with a single entry: `scenario_relevance=[{"scenario": <scenario name>, "direction": "confirms" or "counters"}]`. That is the shape the Q3 renderer's `events_for_scenario` reads. Per topic, the copies are grouped by scenario; within a scenario's list, events that its written argument cites (`R["scenarios"][n]["evidence_ids"]`) come first, then the others by confidence, highest first. Separate copies are needed because the renderer reads one list per topic in order, so a shared event would otherwise keep the place its first scenario gave it.

What the reader then sees:

- A scenario slide lists the first four confirming and the first three countering events, with no count.
- The page lists the first six of each for a scenario.
- The READ line is computed from the full lengths of both lists.
- The page's events explorer lists every event given, after the renderer merges copies with the same actor, action, subject and date. It may therefore show slightly fewer than 514.

Why the evidence pack and not every judged link: the pack is what each assessment was reviewed against, so the READ line rests on the counts the brief's text was written from.

**Mode.** The brief deck and page are built with `updates_only=False`, as Q3's were: the Q3 cover has no "WHAT'S CHANGED" suffix and the Q3 deck has no per-topic recommendation slides. The letter is built with `updates_only=True`, as Q3's was.

**Evidence note.** `R["data_quality_note"]` is passed to the deck and the page. It reads: "Evidence note: 11 approved articles in the evidence window were approved after the evidence read and are not covered by this brief (Open Science Transition 1, Patent Cliffs 1, Quantum Advantage 9); the read covered 8,087 articles." It prints on the Methodology slide and in the page.

### 6.3 Three sentences reworded

These three sentences sit in topic briefings and print on the "Briefing Synthesis" slides. They use "qualified", a pipeline state the reader has no key to. The Quantum one is also wrong: all five of its assessments are in that state, not four.

| Topic, field | Now | Becomes |
|---|---|---|
| Patent Cliffs, `summary.topic_briefing.lede` | Each of the four scenario assessments is qualified, because its search coverage is incomplete. | The evidence search was incomplete for all four scenarios. |
| Quantum Advantage, `summary.topic_briefing.lede` | Four of the five scenario assessments are qualified, with search coverage still incomplete; the fifth, on quantum-native business models, has almost no judged evidence in this window. | The evidence search was incomplete for all five scenarios, and the one on quantum-native business models has almost no evidence in this window. |
| Scientific Publishing, `summary.topic_briefing.lede` | All five scenario assessments are qualified, with every search still incomplete, so these are observations that bear on the forecast and not a verdict on it. | The evidence search was incomplete for all five scenarios, so these are observations that bear on the forecast and not a verdict on it. |

Seven other sentences say in plain words that searches were incomplete. They stay, because they tell the reader why a missing event is not a finding.

The three pairs are kept in `work/q4_brief/wording_list_r3.json` as `[{topic, assessment_id, path, old, new}]`. The driver replaces each `old` with its `new` in the record it holds in memory. Each `old` must be found exactly once in its field, or the driver stops. The manifest lists the three.

Nothing is saved to the database before the owner approves. This follows the 11 Nov plan, where no wording was saved before the owner agreed. Step 8 saves the approved sentences.

## 7. The Q3 renderer and its one patch

### 7.1 Functions called

| Delivered file | Function | Arguments |
|---|---|---|
| `Wiley_Horizons_Quarterly_Bundle_Q4_2026.pptx` | `forecast_bundle_pptx.build_bundle_pptx(items, …)` | `period_label="Q4 2026"`, `cadence="quarterly"`, `updates_only=False`, `bundle_synthesis`, `eos_per_topic`, `events_by_topic`, `data_quality_note` |
| `Wiley_Horizons_Quarterly_Report_Q4_2026.html` | `forecast_bundle_html.build_bundle_html(items, …)` | the same |
| `Wiley_Horizons_Quarterly_Letter_Q4_2026.docx` | `forecast_bundle_docx.build_bundle_docx(items, …)` | `period_label`, `cadence`, `updates_only=True`, `bundle_synthesis`, `eos_per_topic`. This builder has no `events_by_topic` or `data_quality_note` parameter |
| `Wiley_Horizons_Topic_Report_Q4_2026.pptx` | `topic_report_pptx.build_topic_report_pptx(items, period_label="Q4 2026")` | the chapter items from `chap_inputs.pkl` |
| `Wiley_Horizons_Topic_Report_Q4_2026.html` | `topic_report_html.build_topic_report_html(items, period_label="Q4 2026")` | the chapter items |

Inputs for the brief:

- `items` is `[(i["assessment"], i["run"], i["prior"]) for i in R["items"]]`, after 6.2 has replaced each assessment's `surprises` and 6.3 has reworded the three fields.
- `bundle_synthesis` is `R["bundle"]`; `eos_per_topic` is `R["eos_per_topic"]`; `data_quality_note` is `R["data_quality_note"]`.
- `events_by_topic` maps each topic to its list of event copies, built as in 6.2.

Guards. The driver puts the patched Q3 renderer copy first on the import path and replaces `litellm.completion` and `litellm.acompletion` with functions that raise. For the three brief files and the chapters page it also replaces `app.database.get_database_instance` with one that raises; none of those four builders uses the database.

The chapters deck is the one exception. Its intro slides read coverage counts from the database (`topic_report_pptx.py`, lines 792, 812 and 897), as they did in Q3. For that one build the driver leaves the database readable and wraps the cursor's `execute` so that any statement which, after leading whitespace is removed, does not start with `SELECT` or `WITH` is counted and raises. The driver prints the count; the expected number is 0. A count above 0 fails check 1 even though the renderer swallows the error.

### 7.2 The patch

The basis figure is the forecast's consensus figure for the scenario. Nothing recorded shows that it was counted from sources: all 29 scenarios have an empty `basis_kind`. Three places in the Q3 code say it was measured. The patch changes these five strings and nothing else.

| File and lines in the Q3 renderer copy | Q3 text | Q4 text |
|---|---|---|
| `forecast_pptx_export.py`, 885 (scenario slide) | `…% of sources framed this as likely at forecast time` | `…% consensus at forecast time` |
| `forecast_bundle_html.py`, 364 and 403 (page) | `…%</span> of sources framed this as likely at forecast time.` | `…% consensus</span> at forecast time.` |
| `forecast_pptx_export.py`, 2528 to 2529 (Methodology slide) | "At forecast time we measure the share of sources framing it as likely" | "At forecast time we record the consensus view of how likely it is" |
| `forecast_bundle_html.py`, 309 to 310 (page's method note) | "consensus measured at forecast time" | "consensus recorded at forecast time" |

Kept as in Q3, by the owner's decision on READ: the READ lines ("sources expected this"), the headline slide's "what most expert sources expect" (`forecast_bundle_pptx.py`, 483) and the page's "what most sources expected". They describe a consensus view in ordinary words and state no measured share. Section 10 tells the owner they remain.

The operator makes the patched copy and the patch file like this:

1. `mkdir work/q4_brief/q3_renderer` and `git -C /home/orochford/tenants/bugfixing.aunoo.ai archive c5cd59fe app | tar -x -C work/q4_brief/q3_renderer/`.
2. Edit the five strings in `work/q4_brief/q3_renderer/app/services/`.
3. `diff -ru work/q4_brief/aug_c5cd59fe/app work/q4_brief/q3_renderer/app > work/q4_brief/q3_renderer.patch`.

Passing: the patch touches two files, `forecast_pptx_export.py` and `forecast_bundle_html.py`, at the lines above and nowhere else. The copy at `aug_c5cd59fe/` stays unpatched.

## 8. Work, in order

Rules carried from the 11 Nov plan:

- Scripts run from the live tree root as `sudo -u orochford env PYTHONPATH=. .venv/bin/python <script>`.
- Nothing is committed in the live tree. Helper scripts are copied to the working copy and committed there.
- No step writes to the `extracted_events` table.
- The operator stops and tells the owner if a step needs a model call or a database write not named here. A failed check may be fixed in the driver and re-run once; if the same check fails again, the operator stops.

Steps:

1. Write `work/q4_brief/wording_list_r3.json` (6.3). The three assessment ids are read from `R["items"][n]["assessment"]["id"]`. Check: each `old` is found exactly once in its field of the frozen record.
2. Make the patched renderer copy and the patch file (7.2).
3. Run `work/q4_brief/chap_dump.py`. Passing output: six topics listed, `writes refused 0 | model calls refused 0`, and `work/q4_brief/chap_inputs.pkl` written.
4. Write `work/q4_brief/q3style.py` from the trial scripts `q3style_trial3.py` and `chap_aug_render.py`. Usage: `q3style.py <release folder> <renderer copy> [--no-chapter-themes]`. It reads the frozen record and `chap_inputs.pkl`, prepares the inputs (section 6) and renders (section 7). It writes the five files and `delivered_manifest.json` to `<release folder>/q3style_<n>/`, where `<n>` is 1 for the first run and one more for each later run, so no run overwrites another. The manifest holds each file's sha256, the frozen record's hash, the renderer commit, the patch file's sha256, the three reworded sentences and the time. It also writes `read_lines.txt`: for each of the 29 scenarios the topic, the scenario, the basis figure, the two counts and the READ line.
5. Run the driver. It runs checks 1 to 8, 10 and 11.
6. Read the files as pages (check 9) and build the side-by-side PDF:
   - Convert each deck and the letter with `soffice --headless --convert-to pdf`, each in its own folder so the outputs do not overwrite each other. Print each web page with the Chromium at `/root/.cache/ms-playwright/chromium-1248/chrome-linux64/chrome --headless --no-sandbox --print-to-pdf=<out> --no-pdf-header-footer file://<page>`. Do the same for the five Q3 files, where not already done on 11 Nov.
   - `work/q4_brief/pairs_q3style.py` is a copy of `pairs.py` that pairs the five files, drops the "topic report letter" pair, and labels the right-hand side "Q4, rendered as Q3". It takes the folder of PDFs laid out as `pairs.py` expects, the folder with the two Q4 decks, and an output path. Output: `<release folder>/q3style_<n>/Wiley_Q3_vs_Q4_side_by_side.pdf`.
7. Email the owner. A new script, `work/q4_brief/send_q3style.py`, is `send_checkpoint.py` extended to take several attachments. It sends the five files and the side-by-side PDF, and prints the total attachment size first; above 30 MB it sends the two chapter files in a second email. The body, written to a text file beside the manifest, holds: what was read in check 9 and what was not, the three before-and-after sentences, the table in section 10, the 29 READ lines, the two open points, the request not to use the site's download buttons for delivery, and the checksum (the sha256 of `delivered_manifest.json`). The owner replies "approve", or names changes.
8. On approval:
   - Check that the manifest's sha256 still equals the checksum that was emailed, then save the owner's reply, its date and that checksum as `approval.txt` in the `q3style_<n>` folder.
   - Save the three sentences to the database, so the stored text matches what was delivered. For each: `db.facade.patch_topic_summary_field(topic=<topic>, assessment_id=<id>, path="topic_briefing.lede", value=<the whole field with the sentence changed>, edited_by="operator-q4-release", lock=None)`, then `clear_release_approval("quarterly", "Q4 2026", "awaiting_approval", keep_held=True)` from `app/services/wiley_delivery_service.py`, as the editor's routes do. That is three field writes and three touches of the review row. Check: each field read back holds the new sentence and not the old, and the stored object has no key it did not have before. Undo: the same call with the field's old value from `wording_list_r3.json`.
   - Commit the driver, the patch, the wording list and the helper scripts in the working copy.

Changes the owner names: a wording change is made in `wording_list_r3.json`, a rendering change in the driver. Either way the driver is run again from step 5, which gives a new `q3style_<n>` folder and a new checksum. Earlier folders are kept.

Time for an AI operator: about 40 minutes to step 7, most of it rendering and reading pages.

## 9. Checks

The driver prints each of checks 1 to 8, 10 and 11 as PASS or FAIL and exits non-zero on any FAIL. Check 9 is the operator's.

How text is taken from a file: for a deck, the text of every shape and table cell on every slide, and the notes separately; for the letter, the text of every paragraph; for a web page, every string value in its embedded data (the `<script type="application/json">` block) together with the page's text outside `<script>` and `<style>`.

How slides are recognised: a scenario slide contains "FORECAST BASIS"; a theme slide has "EMERGING THEME" as a whole line. In checks 2 and 10 a title counts for a slide when it is in the slide's first line of text.

| # | Check | Passing value |
|---|---|---|
| 1 | Model calls attempted; database statements refused during the chapters deck build | 0; 0 |
| 2 | Brief deck against the Q3 brief deck. Each of these titles is on the same number of slides in both: "HEADLINE FINDINGS", "Executive Summary", "Expert View", "Strategic Overview", "What's Changed", "Strategic Domains", "Black Swans & Wild Card Scenarios", "Cross-Cutting Strategic Themes", "Executive Decision Framework", "Topics in this bundle", "Three Horizons Overview", "Briefing Synthesis", "FUTURE HORIZONS", "Methodology" | Equal counts for all 14. None of "Key Insights from Evidence Synthesis", "Strategic Recommendations", "Next Steps", "Evidence index" is on any slide |
| 3 | Brief deck size | 75 to 125 slides; notes under 1,500 words |
| 4 | Scenario slides in the brief deck | 29. Each has a "READ" line, and none has "of sources framed" |
| 5 | Letter | 2 pages when converted with `soffice --headless --convert-to pdf` |
| 6 | Leftover text in all five files and both decks' notes | 0 of each: an event id `\bE\d{4,6}\b`; a pathway id `\b(amp|sig|evt)_\d+\b`; "evidence pack"; "of sources framed". 0 of `**` in the decks and the letter. 0 of "qualified" in the six `topic_briefing` fields after 6.3 |
| 7 | Themes in the brief deck | Every theme slide's title is the label of a theme with a `label_rationale` in the record; the headline tile equals the number of theme slides |
| 8 | Evidence counts | For each scenario in the page's data (`trends`), `n_confirm` and `n_counter` equal the lengths of that scenario's `supporting` and `challenging` in the record. The number of events in the page's `events` is printed beside 514 |
| 9 | Pages read by the operator | Every page of the letter. In each deck: the cover, the headline findings, one topic's full run of slides, one theme slide if there is one, the Methodology slide. The first 15 printed pages of each web page. Passing: the operator finds no raw markup, no internal id, no cut-off text and no empty slide on those pages, and the email says what was read and what was not |
| 10 | Chapters deck against the Q3 chapters deck | 215 to 250 slides. Each of these is on six slides in both: "KEY INSIGHTS", "Strategic Recommendations", "Executive Decision Framework", "Next Steps", "Briefing Synthesis", "ABOUT THIS ANALYSIS", "KEY SUPPORTING ARTICLES" |
| 11 | Evidence note | The note's full text is in the brief deck and the brief page |

## 10. Differences from Q3 that remain, and why

The email to the owner carries this table.

| Difference | Why |
|---|---|
| The basis line says "75% consensus at forecast time", and two method sentences say "record" where Q3 said "measure" | We cannot show the figure was counted from sources (7.2) |
| The READ lines, the headline slide and one page sentence still speak of what "sources expected" | Q3's wording, kept by the owner's decision on READ |
| READ gives a one-line verdict on each scenario, while three topic briefings say the evidence is "not a verdict" and all 29 evidence searches were incomplete | READ is computed from event counts, as in Q3. All 29 READ lines are in the email so they can be read against the text |
| Brief deck: about 83 slides against 118, because it has 15 theme slides against Q3's 52 | Only named themes are shown. One topic has none this quarter |
| Chapters deck: at most four themes per topic, taken from the brief's list; Q3 had 23 theme slides | The chapter runs carry no themes of their own |
| The brief page prints longer: about 73 pages against 27 | Q4 has 514 evidence events against 129. On screen the page has the same nine sections, and the extra length is the events list at the end |
| The chapters page prints to about 130 pages against 105 | The Q4 chapters are longer |
| Events are linked to 26 of 29 scenarios, where Q3 had events on 10 of 24 | More events were extracted and checked this quarter |
| An evidence note on the Methodology slide | 11 approved articles were not read, and the reader is told |
| The coverage slide in the chapters deck shows counts as of the day the files are made | That slide reads the live database, as it did in Q3 |
| The chapters were written on 9 Nov and the brief's evidence finished on 10 Nov, by different routes, so a figure may differ between a chapter and the brief | Carried from the 11 Nov plan. The owner decides on reading whether any difference matters |
| No topic report letter | Open point 2 |

## 11. Risks, alternatives, follow-up

| Risk | What the operator does |
|---|---|
| The Q3 renderer fails on a Q4 field shape the trials did not meet | The trials rendered all five files without error. A new failure is fixed in the driver by reshaping the input, never by editing the renderer beyond the patch |
| A READ line contradicts the scenario's written argument | The 29 READ lines go to the owner in the email. The READ rule itself is not changed |
| The database keeps the old three sentences until approval | Intended. Step 8 saves them. If the owner never approves, nothing was written |
| The site's download buttons still produce the audit-style files | The owner is asked in the email not to use them for delivery |

| Alternative | Why not |
|---|---|
| A reader mode inside the live renderers (draft 3) | About a dozen builders and a browser-assembled page to change and prove, for a look the old code already gives |
| Deliver the 11 Nov files with further fixes | The owner rejected their form twice |
| Replace READ with the assessment's "what changed" sentence | The owner chose READ. 16 of the 29 sentences would need shortening by hand |
| Give the renderer every judged event link (663 events) | The counts would not be the ones the text was written from |
| Save the three sentences to the database first and freeze a new record (draft 4) | It adds database writes before approval and a gate run that can fail on new data, for three sentences the driver can reword in memory |

Follow-up, not part of this spec: put a reader mode in the live renderers before Q1 2027, with the Q4 delivered files as its reference, and decide then whether READ gives way to the assessment's own statement. Both go on the backlog in the plan, Part B.

## 12. Open points for the owner

Each has a default. The work proceeds on the defaults, and the owner can change either in the approval reply.

1. Basis wording. Default: "75% consensus at forecast time" (7.2). The other choice is Q3's sentence unchanged, which needs no patch.
2. Topic report letter. Default: not made. Q3's was a 2-page Word summary of the chapters. For Q4 it needs a stored cross-chapter summary that was never generated, and generating one is a paid model run. The operator would state the cost before running it.

## 13. Files

New, in `work/q4_brief/` of the live tree, copied to the working copy and committed there:

- `q3style.py`: the driver.
- `q3_renderer.patch`: the five strings.
- `wording_list_r3.json`: the three sentences, old and new.
- `send_q3style.py`: sends the approval email.

- `pairs_q3style.py`: builds the side-by-side PDF (step 6).

Reused unchanged: `chap_dump.py`.

Not changed: anything under `app/` in the live tree or the working copy, and the existing contents of the release folder.

Written by the run: `q3style_<n>/` in the release folder, holding the five files, `delivered_manifest.json`, `read_lines.txt`, the side-by-side PDF, the email body and, after approval, `approval.txt`.

## 14. Review record

Drafts 1 to 3 went through goldfish stages 5 to 9 on 11 Nov. The findings on draft 3 that still apply were taken up in draft 4: the basis wording makes no claim about where the figure came from; the owner's load is one email; a summary block opens the document; the remaining differences from Q3 are listed; the frozen record is the input; delivered names follow Q3. The findings about passing a flag through the live builders no longer apply, because the live builders are not used.

Draft 4 was read by three of the plugin's isolated reviewers on 11 Nov. They saw the spec and the files it names, not the session. Their reports were returned in the session.

| Reviewer | Findings | Main changes made in draft 5 |
|---|---|---|
| Zoom-out | 5 major, 5 minor | The three sentences are reworded in the driver and saved only after approval, which removes the re-freeze step and its gate risk. Section 10 gained six rows. The theme cap was dropped. A plain "approve" is accepted. All 29 READ lines go in the email |
| Codebase details | 1 blocker, 6 major, 3 minor | Corrected what a slide shows (four and three events, no count). One event copy per scenario, so the order holds. Chapters deck shows at most four themes. The patch names five strings with their lines, and the kept "sources" wording is listed. Text cleaning narrowed so bold markers survive where the renderer needs them. The read-only guard ignores leading whitespace |
| Implementation readiness | 4 blockers, 6 major, 1 minor | The failing re-freeze step is gone. A new send script replaces the reuse of `send_release.py`. Check 6 says how text is taken from each file type. Checks 2 and 10 name the titles compared. `chap_dump.py` is its own step. Render commands, `pairs.py` changes, re-run folders and the undo call are stated |

## 15. Run record, 11 Nov 2026

Steps 1 to 7 were carried out on 11 Nov. The set is in `q3style_1/` of the release folder.

- Checks 1 to 8, 10 and 11: all PASS on the third run. The first run failed check 6 (event ids left in the page's embedded data, fixed by emptying the `evidence_ids` lists) and check 2. The second run failed check 2 again; the cause was the check, which matched a title anywhere in a slide's first three lines, and the deck was unchanged by the correction. The two earlier outputs are kept as `.failed_q3style_1` and `.failed_q3style_1b`.
- Measured: brief deck 81 slides, notes 804 words; letter 2 pages, 730 words; brief page 72 printed pages; chapters deck 240 slides with 14 theme slides; chapters page 130 printed pages; 15 theme slides in the brief deck; 514 events in the page's explorer.
- Model calls 0. Database statements refused 0. Nothing written to the database.
- Emailed to the owner (Resend id 01a1ca7c-3b5d-7e1a-9e43-f9ad15d944ec) with the side-by-side PDF (51 sheets) and `read_lines.txt`. Checksum of `delivered_manifest.json`: 6b40bfec28125c20d13a555a4d8bbe0c36d80a501def6cc6ef93b705107637b5.
- Step 8 (approval, the three database saves, the commit) is waiting on the owner.
