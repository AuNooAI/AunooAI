# Market pages: how a collected post becomes a posted item

Status: built on aisocnews.com (market 2), 17 Nov 2026. Code: `app/services/market_post_review.py`,
`app/services/market_collect.py`. Test set: `eval/market_review_regression/`.

## What the product is

A market intelligence service. Every item has to be complete, correct, written as our own
analysis (our headline, not the vendor's sentence), and provable against the source.
Nothing collected is dropped: an item that fails a check stays on the site as a vendor
update, without the claim that failed.

## Why items were wrong

Measured on aisocnews.com on 17 Nov 2026.

| Stage | What happened | Measured |
|---|---|---|
| Collection, LinkedIn | The collector kept the first 1,000 characters of a post | 16% of 7,534 posts were cut |
| Collection, vendor websites | Later steps read a one-sentence AI summary, although the full article was stored | 92% of 1,084 items gave the writer under 300 characters |
| Collection, press and wire | Same, and the full article is rarely stored | 74% under 300 characters; full text held for 10% |
| Writing | A model wrote the item from that short text, 20 posts per call | 33% of drafts disputed when checked against the article, against 12% when written from it |
| Checking | Jev and the weekly grader read the same short text | Neither could see an invented detail |

## The pipeline

1. **One source text.** The collector stores the whole post or article in `raw_articles`.
   `source_body()` cleans it and every later step reads it: writer, Jev, corrector, judge
   and the weekly grader. Where we hold no full text, they read the stored summary.
2. **One post per call, read twice.** The writer reads each post alone, twice. A reading
   that finds a development wins over one that does not.
3. **Jev checks.** Is it news, the kind, the acting company, headline and summary supported,
   summary details, new release, customer. Thresholds are in the module.
4. **Corrector.** Rewrites what Jev disputes, then Jev checks again.
5. **Judge before posting.** A second model (`MARKET_REVIEW_JUDGE_MODEL`, default
   `claude-opus-5`) reads the source and the item. An item it marks wrong goes back to the
   corrector with the judge's objection, through Jev, and to the judge again.
6. **Hold.** An item the judge still does not mark right is not posted as a development.
   It stays in the vendor's feed as a vendor update.

## Rules set by the owner

- Nothing is dropped.
- A post that reports on a quarter, month or year and lists the named products it released
  is a launch, and is shown (17 Nov 2026).

## Measured on 120 recent posted items

| | Before | This pipeline |
|---|---|---|
| Items the judge calls wrong | 28 (23%) | 0 posted as they were: 14 rewritten, 14 held |
| Good items kept | 89 | 82 |

## Known gaps

- LinkedIn posts cut before 17 Nov stay cut unless collected again (Bright Data cost).
- Press and wire: full text held for 10%.
- Some vendor pages from 2022 to 2025 are stored with recent dates.
- A post with several developments produces one item.
- The judge held about 3 real items in 89.

## Cost

Judge: 3 to 4 cents per posted item, about $20 to $25 a month per site. Reading each post
twice doubles the writer's cost, to about $2 a week per site.

## Acceptance

- The 38 regression cases pass over three runs.
- Weekly sample (grader reading the full text): no more than 2 wrong in 80 over four weeks.
