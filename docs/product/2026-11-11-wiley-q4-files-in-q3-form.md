# Wiley Q4 2026 report: files in the form Wiley accepted for Q3
_11 November 2026 · Wiley quarterly foresight report (the cross-topic brief and the six topic chapters)_

**Status: not delivered.** The files are with Oliver for approval. Nothing here should be sent to Wiley or quoted to them until he approves.

## What shipped

- Five Q4 files that look and read like the Q3 set: the quarterly deck, the quarterly web page, the two-page quarterly letter, the topic report deck and the topic report web page.
- A side-by-side comparison of every Q4 file against its Q3 counterpart, for the approval read.
- A list of the one-line verdict ("READ") on all 29 forecast scenarios, with the event counts behind each.

## Why it matters

**Before.** The first two Q4 sets came from the report code as rebuilt in October. That code prints its own bookkeeping. A scenario slide said "Assessment qualified. Evidence pack: 14 supporting, 2 challenging, 1350 held". The quarterly deck carried about 300,000 words of speaker notes, the web page printed to 450 pages, and the Word brief ran to 13 pages where Q3's letter had two. Oliver rejected both sets because a Wiley reader would not recognise them as the next issue of Q3.

**Now.** The Q4 text and evidence are put through the same code that made the Q3 files Wiley accepted. A scenario slide again shows the forecast basis, the new evidence, the counter-evidence and a one-line read. The letter is two pages. The decks are close to Q3's length: 81 slides against 118 for the quarterly deck, and 240 against 242 for the topic report.

**Who feels it.** The Wiley reader gets a report in the form they already know. Oliver gets one email to approve, with the differences from Q3 listed.

## Release notes (copy-ready, internal until approved)

- The Q4 2026 quarterly report follows the Q3 layout: executive letter, headline findings, one slide per scenario with its evidence and a one-line read, emerging themes, and methodology.
- Each scenario now lists the events checked against it this quarter. 26 of 29 scenarios have at least one, where Q3 had events on 10 of 24.
- The forecast basis is shown as "75% consensus at forecast time". Q3's wording said it was a share of sources; we cannot show that it was counted that way, so the wording changed.
- The methodology slide says that 11 approved articles were not read for this issue.
- Only emerging themes with a written name are shown: 15 this quarter.

## Demo / walkthrough

None in the product. The files were made by a script outside the site and are in the release folder on the Wiley site's server (`data/wiley_releases/Q4_2026/…-r2/q3style_1/`). The site's own download buttons still produce the long audit-style files and should not be used for delivery.

## Positioning notes

None new. This restores the report format Wiley already accepted. The evidence record built in October still sits behind it: the audit-style files are kept as backing, not delivered.

## Limits and what's next

- **Approval is outstanding.** Three reworded sentences are in the files and are saved to the database only when Oliver approves.
- **The one-line reads are blunt.** They come from counting supporting and challenging events, as in Q3. Nine of 29 say "The crowd may be wrong here", including all five on U.S. Federal R&D, in a quarter where every evidence search was incomplete. Oliver has the full list to read against the text.
- **Some listed events sit loosely under their scenario.** They are the events each assessment counted. None was removed.
- **No topic report letter.** Q3 had a two-page Word summary of the chapters. Making one for Q4 needs a paid model run.
- **The quarterly web page prints long:** 72 pages against Q3's 27, because it lists 514 evidence events against 129.
- **Fewer theme slides than Q3:** 15 against 52. One topic has none, because its article clusters were never named.
- **This is a one-off route for Q4.** The site's own report code still produces the audit-style files and cannot save a report of Q4's size. Giving that code a reader-facing mode before Q1 2027 is the follow-up, along with 19 open pipeline items found in the 11 November review.
- **Cost of getting here.** Model spend on the Wiley report was $42.28 on 9 Nov, $214.24 on 10 Nov and $25.26 on 11 Nov (usage log). Of the last, $20.81 went on an automated review that found 17 problems and could fix none. The final files cost nothing to render.
