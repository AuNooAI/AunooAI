# Stage 5: Initial Zoom Out Review (round 2)

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md`, full file (568 lines, the international version with tags)
**Reviewer:** `egm:egm-zoom-out` (registered reviewer, no CLAUDE.md), against `zoom-out-standard.md`
**Date:** 2026-11-03

**Verdict: no blocker; approve once the changes below are made.** The goal is clear, and syncing
from the three markets fixes the cause of the old site's decay (nobody updated it). A list-only
market on bugfixing is a sound reuse. Most findings are scope that can be cut, or claims about
existing code that are wrong.

**Checked by the orchestrator:** no route in `app/routes` serves a logo; logos are data URIs in
`bw_brands.logo_data`, inlined at `market_report_html.py:5291`. The existing `vendor-request`
route emails only the operator (`_notify_vendor_request`, `market_monitor_routes.py:1703`).

## 🟡 Major

1. **Line 363: the "existing logo route" does not exist.** Decide between a new logo route (with
   nginx caching) and inline data URIs (about 290 in one `directory.json`) before phase 4.
2. **Lines 520-531: the nginx table never defines the location that serves the pages.** The short
   paths 302 to `/api/market-monitor/...report.html?page=...`, so every URL readers share is an
   `/api/` URL, and "5 min on the target" has no location behind it. Copy aisocnews' pattern: one
   cached location (for example `location = /registry`) proxying `report.html` with the query
   string; short paths redirect to `/registry?page=...`.
3. **§2.2 line 119, §5.3 lines 319-331: `list_only` branches the wrong add path.**
   `market_add_vendor.add()` requires funding and keywords, fetches the logo, overwrites keywords,
   seeds query terms, social groups and policies, queues paid reads, and stops if the brand is
   already in the market. `list_only` would be a second function behind a flag. The app's Add
   button today is `POST /markets/{id}/vendors` (`market_monitor_routes.py:615`), not the script,
   and rewiring it for every market is scope creep. Write one small registry add function (brand,
   market row with collection off, identifiers, tags) used by the sync, form approval and admin
   action. `add()` already fetches logos with `find_mark`, so §9.4's `fetch_vendor_logos.py`
   duplicates it.
4. **§4.4, §7 line 399, §8 lines 417-420: the tag editor and tag suggestions are not needed yet.**
   About 45 tags on 290 vendors needs no rename/merge UI, `tag_suggestion` task or `suggested_tag`
   field on day one. Seed the vocabulary from a file that is re-run when it changes. The Offering
   facet has no stated reader need.
5. **§5.2 lines 302-306, §8 line 415: investor alias review will flood the queue.** Every unknown
   Crunchbase name from 260 vendors becomes a task and is hidden until resolved: likely hundreds
   at first, then a weekly stream. Create unknown names as private investors automatically and
   link them; review only to merge or publish. `is_public` already gates what shows. Also say why
   `market_lists.investors()` and `investor_vendors()` cannot be reused for the market vendors.
6. **§7 lines 405-406, risk 4 line 255: the confirmation email is a new feature that creates
   its own risk.** Show the sentence on the page instead; risk 4 disappears.

## 🟢 Nits

7. §6: `market_report`'s access check is inline (lines 1489-1508). `directory.json` and
   `tags.json` need it as a helper anyway; once extracted, a separate registry route is cleaner
   than about 8 `page=` branches in a large route. Line 352 says "public or session", but the
   check also admits signed links and subscriber keys; say whether those apply.
8. §11: extending `get_market_vendors` (`tools.py:297`) with tag and country filters might replace
   `search_registry`; `get_market_analysis` already returns shared investors.
9. Line 451: "never overwrite analyst fields" needs per-field provenance the baseline lacks. Say
   instead: the sync fills only empty fields.
10. Line 529: `/reports/` PDFs contradict line 82 and the non-goals.
11. Line 554: `--from-request` is defined nowhere else.
12. Line 396: `consent_at` should be stamped by the server; the form sends a boolean.
13. §9.3 lines 488-493: investor dedupe detail belongs in an appendix or test fixture.
14. Line 446: reading other tenants' schemas is fragile (they drifted before, see `mm_036` in
    `docs/changes.md`). Precedent: `scripts/sourcecheck_shadow_wiley.py` with
    `SOURCECHECK_READ_DSN`. Read a fixed column list and fail loudly on mismatch.

## Sound

List-only market over the alternatives; reuse of the form, review queue, `envelope()`,
`_require_admin` and page shell; the public-field allow-list; `collection_enabled = FALSE` as a
second lock; no AI tagging; clear non-goals.
