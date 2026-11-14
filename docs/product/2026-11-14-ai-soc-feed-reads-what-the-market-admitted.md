# The AI SOC feed now serves only what the market admitted
_14 November 2026 · the AI in the SOC connector (MCP feed) and the aisocnews.com market page_

## What shipped
- Every article is asked "is this about this market?" before it joins the market.
- The feed and the public page now show the same list of events.
- Each event appears once, with the date its sources were published.
- The large market answers (vendor list, maturity map, top voices, analysis) come back complete.
- Feed customers get approved briefings only.
- A check runs every night and alerts us if any of this breaks.

## Why it matters
**Off-topic items.** Before, an article joined the AI SOC market if it contained a market phrase or named a tracked vendor. Amazon's Ring home drone came in on "autonomous security", and a Microsoft 365 outage came in because Microsoft is on the vendor list. Now each article is asked whether it is about the market before it is written to it. About 2,400 articles left the market's list of 13,800. A reader of the feed or the page no longer sees them.

**Wrong dates and repeats.** Before, an event carried the day we collected its articles. A funding round from 22 October showed as new on 12 November because a late repost arrived. More than half of the stored events (1,356 of 2,459) were dated later than their sources. Now an event takes the date of its newest source, and a later report of the same event updates the first entry.

**Cut-off answers.** Before, the vendor list came back as the first dozen of 129 vendors in text an assistant could not read. That was true of every call for a month. Now the list returns one line per vendor, all of them, and the full record for one vendor on request.

**Drafts.** Before, the feed listed weekly briefings nobody had approved. Now a customer account sees approved briefings only.

**Who feels it.** Vendors reading the feed through an assistant, and analysts who quote the page.

## Release notes (copy-ready)
- The AI in the SOC feed now shows each market event once, dated by its sources.
- Vendor lists, the maturity map and top voices return in full.
- Coverage that only shares a phrase or a company name with the market is no longer included.
- The market's name ("AI in the SOC") works wherever the feed asks for a topic.
- Briefings in the feed are the approved ones.

## Demo / walkthrough
In an assistant connected to the AI SOC feed:
1. Ask "what changed in the AI in the SOC market this week?" Each event names its source list and how many outlets other than the vendor reported it.
2. Ask "list the vendors in AI in the SOC". All 125 come back.
3. Ask for one vendor by name to get its full record.

## Positioning notes
This is a correctness release, with nothing new to sell. It closes the objection a feed reader raised on 13 November: that the feed's dates and scope could not be trusted without checking each item by hand.

## Limits and what's next
- A source that reports an old announcement late still gives the event the late date. The feed says the date is the latest the event can have happened.
- We have not measured how often the market question wrongly turns away a relevant article. We read the 61 closest calls and found one class of error (news about a tracked vendor as a company), which is fixed.
- The four weekly briefings from 12 October to 8 November are drafts written before these fixes. They need regenerating before approval.
- The exposure management site has all of these fixes. The AI security site has the data fixes (scope, dates, repeats) but not the feed fixes, because nobody uses its feed yet.
- EV Battery Cells is switched off.
