# Weekly LinkedIn posts now read every vendor post in full and explain what shipped
_2026-11-09 · The weekly "last week in the market" post mailed to the editors for AI in the SOC (aisocnews.com) and Securing AI (securingainews.com)_

Audience note: this is the post Oliver pastes to LinkedIn each week. Its readers are CISOs and senior security buyers. The change is to how the post is written, not to any screen in the product.

## What shipped
- The post is written the way our Observer agents work: the writer reads each vendor post in full and decides item by item, instead of skimming a list of opening lines.
- Every item names the product, partner or report and says in plain words what it does for a security team.
- Items that fail our checks are left out rather than written vaguely: too long, marketing words, the wrong vendor named, or a large incumbent with no specialist involved. The editors' mail lists each one with the reason.
- The post is written by the largest model we run, Opus 5. About eleven small calls a week per site.
- Both of this week's posts were rewritten and re-sent.

## Why it matters
Before: the writer saw only the first line of each vendor's social post, so when a vendor opened with a teaser the post repeated the teaser. This week that produced "launched a named feature that keeps the hunt running as new activity appears" and "says it was mentioned in a recent Gartner report". A CISO reading that learns nothing and can tell a machine wrote it. Last week's post happened to read well only because the vendors put the news in their first lines.

Now: the same two items came out as "Detections.ai launched Continuous Hunt Watching. It keeps re-running a threat hunt after the first search finds nothing, re-checks new matches as the underlying intelligence is updated, and lets a team set how often and for how long the watch runs." and "Twine Security says it is named a sample vendor in the 2026 Gartner report 'Emerging Tech Impact Radar: AI Cybersecurity Ecosystem'." Who feels it: whoever reads the post on LinkedIn, and Oliver, who no longer has to rewrite it before posting.

## Release notes (copy-ready)
Internal only. Nothing here is customer-facing copy.
- Weekly market post: the writer reads each vendor post in full and explains what shipped for a buyer who does not follow the vendor.
- Items the checks reject are dropped, not written vaguely.
- Weekly market post runs on Opus 5.
- This week's AI in the SOC and Securing AI posts re-issued.

## Demo / walkthrough
None. The post arrives by email to the editors and is pasted to LinkedIn by hand. The latest stored post for a market is at `/api/market-monitor/markets/<id>/weekly-post.txt` for a signed-in user.

## Positioning notes
None. This is the quality of our own outbound copy, not a product capability.

## Limits and what's next
- An item the writer cannot say in two sentences under 45 words is dropped. The editors' mail now lists every dropped item with the reason, the sentence and the link, so a good item lost to a strict check is one paste away. This week that list held 14 items for AI in the SOC, among them Twine Security's Gartner mention at 48 words.
- The post is only as good as the vendor's own text. A post that never says what the product does is left out rather than guessed at.
- The first unattended run on the new writer is Sunday 16 November. This week's two posts were run by hand and read before sending.
- Two sites that do not send a weekly post (dalet, jabra) still hold the older writer in memory until their next restart.
