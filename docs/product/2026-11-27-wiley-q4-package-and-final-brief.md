# Wiley Horizons Q4: one package, a final executive brief, chapters checked against primary sources
_27 November 2026 · the Wiley quarterly report (executive brief and five topic chapters)_

**Audience note.** This describes a client deliverable and the tool that makes it. The package has
been emailed to Oliver. It has not been sent to Wiley. Do not forward this note outside AuNoo.

## What shipped
- A single 243-page PDF: opening slides, contents, coverage, the executive brief and five chapters.
- An executive brief that is marked final, with every disputed judgment decided by an editor.
- A comparison table that says, row by row, whether a deal is reported as live or only announced.
- An opening page that says what changed since last quarter and gives Wiley one decision.
- Five chapters checked against primary sources: Wiley's own filing and results, a signed US law,
  an official Canadian letter.
- A look back at last quarter that separates an early signal from the outcome Q3 described.
- A check that runs before export and stops it if a source number, a quotation or a page layout is wrong.

## Why it matters
- **An already-signed law was printed as a forecast.** A review found the report asking whether a
  funding bill would be signed, when it had been signed on 2 September. The report was built from
  news articles that stopped in August. It now quotes the law and forecasts what happens when the
  law's block ends on 11 December. The reader at Wiley gets a forecast that can still come true.
- **Wiley's own position was described from a secondhand report.** The chapter said Wiley chose
  subscriptions over one-off sales, from a Korean newspaper. Wiley's own presentation lists model
  training alongside subscription feeds. The report now cites Wiley.
- **"In line with Q3" was claimed too easily.** In the Scientific Publishing chapter, five items
  were marked as in line with last quarter. Under the stricter rule one is, and six are early
  signals. A reader can now see which Q3 expectations have evidence and which only have a first sign.
- **The editor's work used to have no end.** Each recheck could raise a new objection to a sentence
  nobody had changed. Each sentence is now judged once, so a review finishes.
- **Announced deals read as live.** The comparison now marks five of twelve arrangements as
  announced or signed, six as launched or available, and one as not stated.

## Release notes (copy-ready, internal only)
- Wiley Horizons Q4 package assembled as one PDF (243 pages).
- Executive brief exported as final: ten developments, a twelve-row comparison, six Q3 items.
- Three primary sources added: Wiley's 28 October page on medical societies in OpenEvidence, Public
  Law 119-103, and Wiley's first-quarter presentation.
- Chapters: 60 disputed sentences decided, 50 reworded and 10 kept as written.
- New pre-export check for citations, quotations, formats and layout.

## Demo / walkthrough
None in the product UI. The files are on the server:
- package: `/home/orochford/wiley-q4-rewrite/package_20261127/Wiley_Horizons_Q4_2026_package.pdf`
- what was decided for each disputed chapter sentence: `chapter_sentences_for_the_editor.html` in
  the same folder (open in a browser).

## Positioning notes
The client's reviewer tested the Q3 and early Q4 material with an AI review and found claims that
went beyond their sources. The answer this quarter is that every figure and quotation is checked by
a program, judgments are checked against their evidence, and an editor decides the disputed ones.
That is a claim we can make for the executive brief. For the chapters it is weaker: see Limits.

## Limits and what's next
- **The 50 reworded chapter sentences were decided by Claude on Oliver's instruction and were not
  put through the reasoning check a second time.** Code confirmed their citations and figures.
- **One source could not be re-read.** Wiley's site refuses our server, so the sentence about eleven
  medical societies rests on an excerpt copied from a browser. Someone should open the page once.
- **Primary sources were added by hand.** The step that finds them by itself is written but
  untested, because web search was unavailable. Under the agreed acceptance criteria, adding
  evidence by hand fails a pilot.
- **The US funding chapter still lacks a source for researchers who actually moved abroad.** It now
  says they are seeking grants, which is what the evidence shows.
- **The generator cannot yet run on another quarter or client.** The chapter side still assumes
  Wiley's Q4 inputs. The two pilots in the acceptance criteria have not started.
- **Cost.** The Q4 work has cost $62.34 in model calls. Estimates for the chapter checks were low:
  the longest chapters cost about twice the shortest.
- **Package form.** PDF only, with page numbers in the contents but no clickable links. The cover
  is a chapter cover and does not name the whole package.
- **Bright Data.** The page-fetch fix is on one site and untested until web access returns on
  Monday 30 November.
