# Market pages: how a collected post becomes a posted item

Status: live on aisocnews.com, securingainews.com and exposuremanagementnews.com, 18 Nov 2026. Code: `app/services/market_post_review.py`,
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
   and the weekly grader. A stored scraper failure ("Error scraping article:") is not a
   text. Where we hold no full text, the steps read the stored summary; for press items
   the review first tries a plain page request.
2. **One post per call, read twice.** The writer reads each post alone, twice. A reading
   that finds a development wins over one that does not.
3. **Second look.** Jev reads every post the writer did not call a development. One it
   reads as a development goes to the corrector, then through the checks below.
4. **Jev checks.** Is it news, the type, the acting company, headline and summary supported,
   summary details, new release (launches), done or planned (customers, partnerships),
   customer. Thresholds are in the module.
5. **Corrector.** Rewrites what Jev disputes, then Jev checks again.
6. **Judge before posting.** A second model (`MARKET_REVIEW_JUDGE_MODEL`, default
   `claude-opus-5`) reads the source and the item. An item it marks wrong goes back to the
   corrector with the judge's objection, through Jev, and to the judge again. When only
   the summary is wrong, the summary is removed and the item is judged without it.
7. **Hold.** An item the judge still does not mark right is not posted as a development.
   It stays in the vendor's feed as a vendor update.

Press articles go through the same steps in `review_earned`, except that the page shows
the publisher's title, so there is no headline to write or correct; the judge can correct
the type and our note of what happened.

## Registrations

- A vendor that is one product of a larger company must be registered with the product's
  own LinkedIn page (Google SecOps: `company/googlecloudsecurity`).
- Where no such page exists, the parent's page is registered with `parent_page: true` in
  the identifier's provenance, and only the parent's posts that name the product are read
  as the vendor's (FortiRecon on Fortinet's page).
- A vendor that rebrands gets the new name as an `alias` identifier.

## Rules set by the owner

- Nothing is dropped.
- A post that reports on a quarter, month or year and lists the named products it released
  is a launch, and is shown (17 Nov 2026).
- Marketplace listings and programme memberships are their own type, "listing", not
  "award" (17 Nov 2026).

## Measured

Weekly grader (Opus, reading the full source) on posted items since 1 October, after
every stored item was re-read, 18 Nov 2026. The grader and the judge are the same model
family, so this is weaker than a hand check.

| Site | Wrong |
|---|---|
| aisocnews.com, before | 8 of 69 (12%) |
| aisocnews.com, after | 4 of 120 (3%) |
| securingainews.com, after | 5 of 120 (4%) |
| exposuremanagementnews.com, after | 5 of 120 (4%) |

## Known gaps

- LinkedIn posts cut before 17 Nov stay cut unless collected again (Bright Data cost).
- Press and wire: full text held for 10%.
- Some vendor pages from 2022 to 2025 are stored with recent dates.
- A post with several developments produces one item.
- Readings vary between runs. A second read of the items that came off the two other
  sites put 37 of 88 back. The judge still holds some real items.
- A vendor's own website (`owned:` domain) is not covered by the parent-page rule.

## Cost

Judge: 3 to 4 cents per posted item, about $20 to $25 a month per site. Reading each post
twice doubles the writer's cost, to about $2 a week per site.

## Acceptance

- The 38 regression cases pass over three runs.
- Weekly sample (grader reading the full text): no more than 2 wrong in 80 over four weeks.
