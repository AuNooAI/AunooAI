# Weekly LinkedIn posts now explain what each vendor shipped
_2026-11-09 · The weekly "last week in the market" post mailed to the editors for AI in the SOC (aisocnews.com) and Securing AI (securingainews.com)_

Audience note: this is the post Oliver pastes to LinkedIn each week. Readers are CISOs and senior security buyers. The change is to how the post is written, not to any screen in the product.

## What shipped
- The post now says what each product or deal does, in plain words, instead of repeating the opening line of the vendor's LinkedIn post.
- Every analyst mention gives the report's title. Every partnership says what the partner is.
- The post is written by the largest model we run, once a week per site.
- Both of this week's posts were rewritten and re-sent.

## Why it matters
Before: the writer only saw the first line of each vendor's social post, so when a vendor opened with a teaser the post repeated the teaser. This week that produced "launched a named feature that keeps the hunt running as new activity appears" and "says it was mentioned in a recent Gartner report". A CISO reading that learns nothing and can tell a machine wrote it.

Now: the writer reads the whole post and is told who the reader is. The same items came out as "Detections AI launched Continuous Hunt Watching, which keeps checking for matches after an initial threat hunt and reassesses new matches as the underlying intelligence changes" and "Twine Security says it is named a sample vendor in the 2026 Gartner Emerging Tech Impact Radar: AI Cybersecurity Ecosystem". Who feels it: whoever reads the post on LinkedIn, and Oliver, who no longer has to rewrite it before posting.

## Release notes (copy-ready)
Internal only. Nothing here is customer-facing copy.
- Weekly market post: the writer now reads each vendor post in full and explains what shipped for a buyer who does not follow the vendor.
- Weekly market post runs on Opus 5.
- This week's AI in the SOC and Securing AI posts re-issued.

## Demo / walkthrough
None. The post arrives by email to the editors and is pasted to LinkedIn by hand. The latest stored post for a market is at `/api/market-monitor/markets/<id>/weekly-post.txt` for a signed-in user.

## Positioning notes
None. This is quality of our own outbound copy, not a product capability.

## Limits and what's next
- The post is only as good as the vendor's own text. A post that never says what the product does is left out rather than guessed at.
- The voice rule is new and has been checked on one week's data for each site. Next Sunday's posts are the first unattended test.
- Two sites still run the old code in memory until their next restart (dalet, jabra). Neither sends a weekly post.
- The post still cites only vendor posts and press; it does not pull from the vendor's product page for a fuller description.
