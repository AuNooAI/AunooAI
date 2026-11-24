# Vendor posts show their tone, and Microsoft's roadmap stops repeating itself
_26 October 2026 · Market Monitor and social views on every running customer site; Microsoft 365 roadmap source on jabra.aunoo.ai_

## What shipped

- **Vendor LinkedIn posts now show a tone and who posted them.** This covers every post on every running site, old ones included.
- **The Microsoft 365 roadmap source skips items that only ship to US government clouds**, so each feature appears once.
- **The Jabra site's data was cleaned before Wednesday's demo.** Hidden groups stay hidden, rejected posts stay out, titles read in English, and two evidence links go to the exact search they quote.

## Why it matters

**Vendor posts.** The market monitor collects what each vendor posts on its own LinkedIn page: launches, studies and hiring news. Until now these posts sat in the social views with no tone and no author, because the step that scores social posts only looked at Reddit, Bluesky, X and Telegram. An analyst comparing vendors could see what each one said, but couldn't filter by tone or tell a vendor's own announcement from someone else's post. Each post is now marked as posted by the company, with a positive, neutral or negative tone. Across the eleven running sites that is 9,939 posts, and only one is still blank.

**Roadmap items.** Microsoft lists many features twice on its roadmap: once for its main cloud and once for the US government clouds. A reader tracking what Microsoft ships saw the same feature arrive several times. On the live feed, 189 of 2,188 items were government-only copies. We now skip them when we collect, and on jabra we hid the 58 copies we had already stored. Microsoft's share of Jabra's approved articles fell from 82 to 72 of 768.

**Jabra clean-up.** The data check found 578 articles from two keyword groups Jabra had switched off that could still appear in lists. It also found 4 vendor posts the vendor-post check had rejected and 3 Japanese headlines. All are fixed. Two procurement records in the evidence pack now link straight to the EU and US government searches they quote, instead of to the sites' home pages, so a reader can check the figure in one click.

**Who feels it:** analysts using the market and social views, and the Jabra team at Wednesday's demo.

## Release notes (copy-ready)

- Improved: posts from vendors' own LinkedIn pages now show a tone and are marked as posted by the company, including older posts.
- Improved: the Microsoft 365 roadmap source no longer repeats features that ship only to US government clouds.

## Demo / walkthrough

1. Open the social posts for a vendor on any site with Market Monitor. Vendor posts now carry a tone and are marked as posted by the company. We checked this in the data, not on screen, so check how the chips look before showing it.
2. On jabra.aunoo.ai, the articles list for the Microsoft roadmap source shows each feature once.

## Positioning notes

Vendor posts are the most direct record of what a competitor wants buyers to hear. Scoring their tone lets an analyst set a vendor's own messaging against what customers and the press say about it. This answers a common question in market reviews: "is the vendor more upbeat than the market?"

## Limits and what's next

- **Tone, not relevance:** the new step only adds tone and author. Whether a post belongs on the market page is still decided by the existing vendor-post check.
- **One post blank:** one post on the internal site has a title and text too thin for the model to answer.
- **Roadmap fix on jabra only:** other sites that read the Microsoft roadmap feed haven't had it yet.
- **Stopped sites:** sites that are switched off get the vendor-post change when they are next brought up to date.
- **Two Japanese headlines on jabra are only partly translated.** They were translated when collected, but a few words were left in Japanese. We didn't change them today.
- **Cost:** we measured about $0.001 per post, so roughly $9 for the backfill. The usage log recorded less than that for these runs, so it is an estimate.
