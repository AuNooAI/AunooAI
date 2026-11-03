# Stage 5: Initial Zoom Out Review

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md` (lines 1-348, full file)
**Reviewer:** egm-zoom-out, against `zoom-out-standard.md`
**Date:** 2026-11-03

No blocker. The reviewer agrees with the high-altitude call (a new market on the existing Market Monitor rather than a new tenant or a rebuild of the Lovable site) and says sections 1-4 give a fresh reader enough context. The findings are about what is layered on top of that.

## Findings

### 🟡 Major — Section 5.1 (lines 138-161): the investor model reinvents `bw_brands` and its identifier layer
`bw_investors` carries `slug, display_name, website_url, linkedin_url, crunchbase_url, hq_country, description, logo_data, logo_source, color`. That is the column set of `bw_brands` plus `bw_vendor_identifiers`, which already has kinds `website_url`, `linkedin_company_url`, `crunchbase_url` and `alias`/`former_name` (`alembic/versions/mm_001_market_monitor.py:101`), logo columns (`mm_020_brand_logo.py`), colour fitting (`market_add_vendor.py:fit_colour`), `scripts/fetch_vendor_logos.py`, `bw_entity_profiles`, and the `get_entity`/`list_entities` MCP tools. The only thing an investor genuinely lacks is a vendor link. Recommendation: model an investor as a `bw_brands` row (a brand `kind`, or a new `bw_market_brands.role`; the CHECK at `mm_001:89` is `vendor|watch|excluded` and would need one value added) and keep one new table for the investor-to-vendor link. `bw_investor_aliases` becomes `bw_vendor_identifiers kind='alias'` with its existing `provenance`/`verified_at` columns doing the "reviewed" job. If a separate table is preferred, at minimum drop `logo_data, logo_source, color` (no page in section 6 draws an investor logo or colour) from the first cut.

### 🟡 Major — Section 5.1 `bw_investor_vendors` (lines 152-157): built for round-level data that does not exist
The table has `round_type, round_date, snapshot_id, status, relation='acquirer'` and a UNIQUE keyed on `coalesce(round_date, '1900-01-01')`. Section 2 (lines 52-53) and `market_lists.py:1013-1015` ("There is no round-level amount or date") say the only automated source is a per-vendor investor name list; the resolver would write `round_date=NULL` on every row and the UNIQUE expression is dead weight. Acquirers already sit on the funding snapshot (`acquired_by`, `market_monitor_routes.py:4123-4130`). Recommendation: `(investor_id, brand_id, market_id, relation, source, source_url)` and nothing else until a source with dates exists (the form's free-text investors field does not supply them either).

### 🟡 Major — Section 5.1 `bw_investor_contacts` (lines 159-160): YAGNI by the spec's own evidence
Line 17: "No contacts or comments were ever filled in" on the old site. Nothing in sections 6-8 reads or writes this table. Remove it; a `notes` column already exists on `bw_investors`.

### 🟡 Major — Section 5.1 resolver (lines 163-171): a second nightly pass over snapshots the normaliser already reads
`app/services/entity_observations.py:247-250` already lifts `investors` and `lead_investors` out of every Crunchbase funding snapshot during normalisation, and `market_lists.investors()` already groups them by `_normalize_investor` at read time. A new `app/tasks/investor_resolver.py` reading the same snapshots a second time is duplicate data flow. Two simpler placements: (a) hook the alias lookup into the existing normalisation pass; or (b) do the alias lookup at read time in `market_lists.investors()` (the public pages are nginx-cached, so cost is not a concern) and store only the links that have no snapshot behind them (old site, vendor submitted). Option (b) removes the Crunchbase-sourced rows from `bw_investor_vendors` entirely. Also: the old-site scrape is exactly what the existing `workbook` source is for (`entity_observations.py:280`, authority 40 in `entity_field_registry.py:121`); importing the 38 `vendordata` rows as low-authority observations through the existing import path, rather than only as add-script specs, keeps provenance in the one place the review tab already reads.

### 🟡 Major — Sections 4.2, 5.3, 7.2 (lines 105-110, 184-194, 253-257): the update flow invents a token table and an observation status that do not exist, when the request queue already does the job
(1) `bw_entity_observations.status` is CHECK-constrained to `active|retracted|rejected|superseded` (`alembic/versions/ei_001_entity_observations.py:81-93`); there is no `pending`, so "the existing resolver leaves out of canonical fields" (lines 193-194) is not true today. (2) `FieldPolicy.accepts()` is a per-field allow-list (`entity_field_registry.py:104-108`); a `vendor_submitted` source is refused for every field until every policy is edited and `ENTITY_FIELD_POLICY_VERSION` bumped. Phase 4's "one day" (line 328) does not include that. (3) The codebase already has two stateless signed-link patterns: `_market_report_token` (HMAC + `exp`, `market_monitor_routes.py:1397-1405`) and the admin-initiated password reset link (`auth_routes.py:167-247`, 24 h, no table). Since every vendor change is analyst-reviewed anyway, single-use buys nothing. Recommendation: treat an update as a listing request with `brand_id` pre-set (section 5.2 already adds `brand_id` and `status`), opened by an HMAC link over `(market_id, brand_id, email, exp)`, reviewed in the same queue and applied by the same add-script path. That deletes `market_listing_tokens`, the new observation status, the policy edits and the second review source in section 8.

### 🟡 Major — Section 6 (lines 202-226): eight public endpoints, a sitemap and CORS for a consumer that reads two JSON files
Lines 223-224 state the landing page reads `directory.json` and `investors.json`. `vendors/{slug}.json` and `investors/{slug}.json` have no named consumer. Open question 3 (lines 341-343) concedes the investor pages will be near-empty at launch under the stricter reading. Recommendation: phase 3 ships `directory.html`, `directory.json`, `vendors/{slug}.html` and `submit.html`; investor pages, per-entity JSON, sitemap and the CORS clause (lines 225-226, conditional on a hosting decision not yet made) wait for a consumer or the alias review to finish. The phase table (line 327) should split accordingly.

### 🟢 Nit — Section 6 line 212: point the vendor page at the renderer that already exists
`app/services/market_vendor_html.py` already renders the vendor page as a self-contained, no-JavaScript HTML file with the same panels as the screen, including the investor tag lists (lines 602-607). The spec names only `market_report_html.py`'s shell. Name `market_vendor_html.py` as the thing `vendors/{slug}.html` wraps, minus the review-task and provenance panels.

### 🟢 Nit — Section 11 (lines 309-317): three MCP tools with no named consumer
`get_market_vendors` and `get_entity` already return the funding snapshot with `investors`; `get_market_analysis` already has "shared investors" (`app/mcp_access/tools.py:310`). `get_vendor_investors(vendor)` duplicates that. Ship at most `list_investors`, as a thin call over the same service function the public JSON uses, and only once section 6's JSON exists.

### 🟢 Nit — Section 5.4 (lines 196-200): two speculative config keys
`public_paths`: absolute links today come from `APP_URL` (`market_monitor_routes.py:1427`) and nginx forwards `Host $host`; section 6's paths are all under one prefix that nginx maps, so relative links need no base URL. `directory` (card fields, default sort): one market, one renderer; hardcode it.

### 🟢 Nit — Section 8 (lines 259-269): merge UI before there is anything to merge
Section 9 (line 281) de-duplicates the 75 old rows by hand in the import script, leaving ~68. An edit/merge/publish row-action set in React for that volume is premature; a list with a publish toggle, or SQL, covers the first quarter. The review-queue "Add" button is good reuse of the add script.

### 🟢 Nit — Section 5 line 136: `cf_` migration prefix
Market Monitor migrations run `mm_001` to `mm_044` and entity ones `ei_`; the proposed tables are Market Monitor tables. A per-site prefix splits one lineage. Continue `mm_045…`.

### 🟢 Nit — Sections 6 and 10 (lines 204, 299): "5 minutes like the front page"
The front page is cached 90 s (`aisocnews.nginx.conf:75`, checklist line 119). Either value is fine; the comparison is wrong.

### 🟢 Nit — Section 4.1 lines 98, 101 and section 10 line 306: references a fresh reader cannot follow
`project_aisecurity_tenant`, `reference_second_market_on_a_tenant` and `warm_*.sh` do not exist in the repository. The two gotchas on lines 101-103 are inlined, which is enough; drop the memory names or point at a docs file.

### 🟢 Nit — Altitude: section 5.1 DDL and section 7.1 field-to-column table
Column-by-column DDL, enum lists and a UNIQUE expression are implementation, not design, in a "draft for discussion"; the 7.1 mapping should simply say the payload is the add-script spec JSON (checklist section 3), so `--from-request` is a file-read substitute and the two shapes cannot drift.

## What is right and should stay
New market on bugfixing (4.1); no vendor logins (4.2); scope in `bw_markets.inclusion_criteria` (4.3, exists in `mm_007`); one category and one sub-category reusing the market taxonomy (4.4); extending `market_vendor_requests` with `payload/status/brand_id` and closing the "nothing marks a request done" gap (5.2); the add script as the single write path (5.2, 9); copying the aisocnews nginx config (10).
