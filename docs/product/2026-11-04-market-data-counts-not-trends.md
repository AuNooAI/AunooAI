# Market data you can compare month to month
_4 November 2026 · Market Monitor timelines, hiring analysis, vendor counts and weekly briefings, on aisocnews.com and every customer site with a market_

## What shipped

- The market timeline only cites articles that pass the same relevance check as the market page.
- A Reddit post shared to several subreddits counts once.
- Summaries no longer describe growth in our own collection as a market trend.
- The market analysis shows, month by month, how many vendors and sources we added, with a like-for-like count of vendor posts.
- Job roles are grouped by what the title says first, so engineers count as engineering and sales engineers count as sales.
- Every view gives the same vendor count.
- A Crunchbase score that jumps with no funding round is reported as a data change, not growth.
- Weekly briefings are written automatically each Monday as drafts for approval.
- Assistants connected to the site can read a briefing's full text.

## Why it matters

**Off-topic articles in the timeline.** Before: the weekly summary for the AI in the SOC market cited stories about Nigerian forests, Cambodian floods and a Trump rally. Each had matched one phrase, "security operations", and the relevance check had already rejected each one. Now the timeline uses the same rule as the market page, and "security operations" alone no longer counts, because it also means military and police work. Analysts reading the timeline, and anyone quoting it, see only market stories.

**Our growth read as the market's.** Before: October showed twice as many vendor posts as September. Part of the rise was ours: we started tracking 25 more vendors in October. One summary called the market "escalating" because of a day with 777 articles, which was history we back-filled that day. Now summaries leave article counts out, a code check removes any count sentence that slips through, and the analysis gives a like-for-like figure. Counting only vendors we already tracked, October rose by about two fifths over September (868 posts against 610), not double. Analysts and readers can tell market activity from our own collection changes.

**Hiring by function.** Before: some companies' engineers counted as "other" or "marketing", because their job boards use their own department names ("R&D", "Product Development"). Sales engineers landed in sales or engineering depending on where LinkedIn filed them. Now a clear job title decides first. On AI in the SOC, 7AI went from no engineering roles to 11, and the market total went from 98 to 123. Buyers comparing who is building and who is selling get a fair picture.

**One vendor count.** Before: three tools reported 125, 121 and 119 vendors for the same market. Now all report 119, the count on the market page. Months before a market existed are marked as history, not shown as "0 vendors".

**Weekly briefings.** Before: only the monthly briefing was written automatically, so weekly ones depended on someone writing them by hand. Now both are written on schedule. They stay drafts until an analyst approves them, so nothing is published unread.

## Release notes (copy-ready)

- Market timelines now cite only articles that pass the market's relevance check, and count a cross-posted Reddit post once.
- Summaries no longer report article counts or treat growth in our collection as a market trend.
- New: month-by-month collection changes beside the post counts, with a like-for-like figure for comparing months.
- Hiring analysis groups roles by job title first; sales engineers count as sales.
- Vendor counts now match across every view.
- Crunchbase score jumps with no funding round are flagged as data changes.
- Weekly market briefings are now drafted automatically every Monday for review.
- Connected assistants can open a briefing's full text by its id.

## Demo / walkthrough

- **Weekly briefings:** Market Monitor → the market → Reports tab. The week of 26 October appears as a draft. Approve it there to publish.
- **Timeline:** read it through the connector's `get_timeline` for the market topic. The week of 26 October cites only market stories. Events about our collection are marked as such.
- **Hiring:** the market's hiring analysis. Method Security's engineers now appear under engineering.

## Positioning notes

Market reports are only worth paying for if a reader can trust that a rising number means the market moved. Showing what we added to collection beside each count answers that question directly, and the answer comes from the data, not a claim. It also guards against our own tools, and assistants reading them, over-reading growth.

## Limits and what's next

- On bugfixing (aisocnews), we removed the count sentences from summaries already written. On the other sites, existing summaries keep them until the site rewrites them; new ones are clean.
- Weekly briefings still need someone to approve them. The public weekly card on aisocnews shows the week of 14 September until the newer drafts are approved.
- One geopolitics story remains in the 26 October week (US troops in Colombia), because its own text mentions cyber defence training.
- The job-title rules are word lists. A title with an unusual name for an engineering or pre-sales role can still land in the department's group.
- Weekly briefings add one AI-written report per market per week on every site with a market.
