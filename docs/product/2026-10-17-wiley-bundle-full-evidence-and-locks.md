# The report shows all its evidence, and a reviewed bundle stays reviewed
_17 October 2026 · Wiley quarterly report bundle: the HTML report, the deck, the executive briefing document, and the Quarterly Brief Editor_

## What shipped
- The HTML report lists every judged evidence record for every scenario, with the full list in the print version too.
- The calibration matrix in the HTML has three consensus rows, high, middle and low, matching the thresholds the methodology states.
- Every event in the HTML, on the evidence slides and in the "What's Changed" list says how its date is known: stated by the source, reported on the article's date, or inferred.
- A sentence that groups developments as international is checked development by development, and a U.S. one is removed.
- A web check looks for an earlier announcement of each deck event and proposes which ones predate the quarter, for a person to confirm.
- Once a bundle is reviewed and locked, rebuilding it is a plain re-export: nothing is rewritten and the three files come out in under two minutes.

## Why it matters
**Evidence lists.** Before, a scenario could say "10 confirming events" while its ledger in the HTML showed six, because the export kept six rows per scenario. An analyst checking the count against the list found them in disagreement and could not tell which was right. Now the count and the list are the same records, and the printed version expands them in full.

**Consensus rows.** Before, every scenario under 60% consensus was drawn in the "low consensus" row, so a scenario at 58% was labelled an outlier. Now there is a middle band for 41 to 59%, and only scenarios at 40% or less are called outliers. A reader comparing the chart with the methodology page finds the same thresholds in both.

**Date provenance.** Before, a date with no qualifier could be the day the action happened, the day an article mentioned it, or a date the extractor inferred. Now each date carries its basis in every place it appears, and a record with no basis says so instead of showing a bare date.

**Geography.** The executive letter had listed a U.S. university's prize under "internationally". A judge now says where each named development takes place, with the place of the development rather than the company's head office, so a British centre opened by a U.S. company still counts as international.

**Earlier announcements.** An article inside the quarter can report an action announced before it. The new web check finds such announcements and lists them for an analyst. On its first run two of the rows it called certain turned out to be earlier stages of the same story, so it proposes and never applies on its own.

**A reviewed bundle stays reviewed.** Twice today a plain rebuild changed reviewed text: once a model pass added a comma to a sentence a reviewer had specified, and once the build decided to rewrite the whole letter and the automatic review then "repaired" it into vaguer prose. Both got through because a lock on a whole section was not honoured for the fields inside it. Locks now cover everything under them, and a bundle with every section locked is rebuilt without any writing at all. For the person signing off, the text they approved is the text that ships.

## Release notes (copy-ready)
- HTML report: every judged evidence record is listed per scenario; counts and lists agree.
- HTML report: the calibration matrix has high, middle and low consensus rows at the thresholds the methodology states.
- Every event date is labelled with how it is known (stated, reported, inferred).
- International groupings are checked development by development.
- An earlier-announcement check proposes events that predate the quarter for analyst review.
- A locked, reviewed bundle rebuilds as a plain re-export in under two minutes, with no text changes.

## Demo / walkthrough
Open the HTML report, click any scenario chip in the calibration matrix: the drawer's "Confirming (n)" matches the number of rows below it. Print preview shows the same lists expanded. In the events explorer, each row's date carries its basis. In the Quarterly Brief Editor, lock the five bundle sections and the three sections of each topic, then generate from the Deliverables panel: the progress log shows "bundle fully locked" and the files come out without a writer running.

## Positioning notes
The bundle's claim is that every sentence traces to a record a reader can check. These changes close the two gaps a careful reader found this week: the HTML showed fewer records than it counted, and the chart used a different threshold from the methodology. The lock work supports the sign-off story: what a reviewer approved is what goes out.

## Limits and what's next
- The earlier-announcement check searches the web for at most 60 events per build and proposes only; someone has to read its list. The host's daily search budget is shared with research.
- A fully locked bundle does not notice record edits. After changing a record, unlock, run the review, lock again; the runbook has the sequence.
- Hand edits in the editor are kept but not re-checked against the records while the bundle is locked.
- The judges on the Wiley sites run on Claude Sonnet 4.5 through the gpt-5.4 alias; a stronger model would need a route added to the site's model configuration.
- The HTML was checked from its source and embedded data, not rendered in a browser; the deck was checked with python-pptx, not rendered to images.
- The hand-run review-and-build sequence lives in a session scratchpad, not in the repo.
