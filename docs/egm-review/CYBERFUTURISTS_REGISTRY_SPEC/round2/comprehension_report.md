# Stage 6: Comprehension Test (round 2)

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md`
**FeatureRange:** lines 1-258. **DetailedRange:** lines 259-568.
**Reviewer:** `egm:egm-comprehension`, against `re-implementation-standard.md`
**Date:** 2026-11-03

**Verdict: not ready. No blockers, 13 majors, 11 nits.** Lines 1-258 read clearly and define
their terms. Lines 259-568 leave a fresh engineer to make design choices in several places.

## 🟡 Major

1. **Lines 554, 437-439: `--from-request` is never defined.** No section says which script gets
   it or what it does.
2. **Lines 520-531: nginx redirects to pages it never proxies.** No location serves
   `/api/market-monitor/markets/<id>/report.html` or a logo route on cyberfuturists.com, so "5 min
   on the target" has no cache block. Also missing: where the landing page and `/reports/` live on
   disk, the new zone names, whether the deny snippet is reused, and that `<id>` exists only after
   phase 1.
3. **Lines 187-191: no country-to-region table, and normalisation is shown only by example.**
   Turkey, Russia, the UK and the Middle East are unplaced.
4. **Lines 208-211, 230-231, 476: an area can be primary, against the rule.** "CTEM Large
   incumbent" maps to an area with no capability. What fills `sub_category`? Do area tags count
   toward the limit of five? Is the vendor `untagged`?
5. **Lines 254, 478-482: keyword match unspecified.** Two distinct terms or two occurrences; case
   and word boundaries ("ASM" inside "CASM"); whether offering tags match; tie-break; the cap of
   five.
6. **Lines 449-451, 316: cross-source matching unspecified.** Domain extraction, LinkedIn URL
   canonical form, name normalisation, and how a form submission is matched to a listed brand.
7. **Lines 371, 332-333: `tracked_at` and `origin` are loose.** Which URL (the vendor's page or
   the site's home), built how per source; no JSON shape for `origin`.
8. **Lines 305-306: where an unresolved investor name is held.** `bw_investor_links.investor_id`
   has no pending state; does the weekly run raise the same task again?
9. **Lines 340-355, 374-376: public contract gaps.** Parameter formats (`tag` slug, facet
   qualified? `region` label or slug?), `meta` contents, empty and error cases (unknown slug,
   private investor slug), and what `consensus`/`horizons` return under `kind = "registry"`.
10. **Lines 422-431: admin routes lack prefixes and bodies.** `/tags` has no market; `PUT
    /listings/{brand_id}` body undefined (replace or merge?); `"new": {...}` undefined; error
    cases; merging when a brand carries both tags breaks the primary key, and which stays primary.
11. **Lines 386-403: a correction is not distinguished from a new listing.** Must a vendor re-fill
    every required field? Validation rules, `consent_at` semantics and error shape missing.
12. **Line 446: `registry_reader` configuration.** Where its credentials live and which tables it
    reads.
13. **Lines 369, 488-495: `bw_market_vendor_controls` is used but never introduced.** It is the
    source of public `status`; its columns and writers for registry vendors are not given.

## 🟢 Nits

14. Lines 99, 253, 509-510: 38 + 121 + 53 + 90 = 302, less 12 + 3 overlaps = 287, not 289; risk 2
    and line 375 say 290. One reconciled figure is needed for the done-when test.
15. Lines 437, 506: the cron command omits the required `--market <id>`.
16. Lines 489-491: old investor types other than `VC` and empty are not mapped.
17. Lines 326, 354: the add step never states the `role` it sets.
18. Line 454: no fallback when no sentence ends before 300 characters.
19. Line 361: is `bw_brands.name` a URL-safe, unique slug?
20. Line 467: which table holds `segment`?
21. Lines 255, 405: the per-IP limit's value and the confirmation mailer are not stated.
22. Lines 363, 503: the logo route is unnamed; who runs `fetch_vendor_logos.py`?
23. Line 529 vs line 82: `/reports/` PDFs.
24. CTEM, PTaaS, RBVM, MDR, SASE and DFIR are not expanded; "the EV, Wiley or test-automation
    markets" and "Goldfish review" unexplained; `bw_review_tasks` payload per task kind not given.
