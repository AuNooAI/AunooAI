# Stage 6: Comprehension Test

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md`
**FeatureRange:** lines 1-133 (sections 1-4). **DetailedRange:** lines 134-348 (sections 5-13).
**Reviewer:** egm-comprehension, against `re-implementation-standard.md`
**Date:** 2026-11-03

**Verdict: does not pass the re-implementation standard.** 1 Blocker, 15 Majors, 12 Nits. Sections 1-4 are mostly clear to a newcomer, but point to memory notes the reader can't open and contradict themselves in places. Sections 5-13 leave output schemas, enum values, field mappings, nginx URL mapping and phase dependencies for the implementer to guess.

## 🔴 Blocker

### B1. Section 12 phases vs sections 5 and 9: phase 1 writes to tables that don't exist until phases 2 and 4
Phase 1 ("38 vendors and 68 investors in") runs the section 9 import. That import writes `bw_investors` and `bw_investor_vendors` links (`source='old_site'`), which `cf_001` creates in phase 2, and a Hornetsecurity `market_vendor_requests` row with `status='approved'`, whose `status` and `payload` columns come from section 5.2 and are only exercised in phase 4. An implementer following the phases in order hits missing tables or columns. Fix: move all schema migrations into phase 0 or 1, or split the import so the investor and request parts run after phases 2/4, and state the dependency order.

## 🟡 Major

### M1. Lines 98 and 101: references the reader can't open
`project_aisecurity_tenant` and `reference_second_market_on_a_tenant` are the author's memory notes, not repository files. Add every gotcha inline, or link a repository file.

### M2. Section 4.3 vs 13 Q2: Israel is both in scope and an open question
Section 4.3 says "Türkiye and Israel are in"; Q2 asks whether Israel is in scope. Mark it provisional or drop the question. Also: "US subsidiaries of European firms are in under the parent" doesn't say whether the subsidiary gets its own listing.

### M3. Section 4.4: "three top-level categories" is really four, and one has no sub-categories
"Services and training" has no sub-category values, yet every vendor gets one category and one sub-category. MSSPs and training vendors can't be classified and the 7.1 form's list is undefined. List the full set as exact stored strings.

### M4. Sections 4.1 vs 9: per-market budget mechanism missing, figures conflict
Section 4.1 says the budget is per market (`MARKET_MONTHLY_BUDGET_USD`, 150); section 9 says budget this market at 100 USD. `app/tasks/market_monitor.py:_monthly_budget()` reads one environment variable for the whole tenant, so every market gets the same ceiling. Say how 100 would be set (a `bw_markets.config` key, which needs code) or accept 150.

### M5. Section 5.1 resolver: rules for new rows, alias form, lead investors and "active" are missing
1. New rows: slug generation and collisions, which spelling becomes `display_name`, default `investor_type`.
2. Alias form: say the column stores `_normalize_investor(alias)` exactly (it also collapses whitespace and strips trailing `.,`), or lookups miss.
3. A name in both `investors` and `lead_investors`: one link or two? The existing `investors()` reads only `investors`.
4. "Active funding snapshot" is undefined; existing code uses the latest per brand. Is a link retired when a newer snapshot drops a name, and who sets it?
5. No detection rule for truncation entries like "+ 4 Other investors".

### M6. Section 5.1: UNIQUE clause uses an expression
`UNIQUE (…, coalesce(round_date, …))` is not valid as a Postgres table constraint; it must be a unique index, and `ON CONFLICT` must repeat the expression. Crunchbase snapshots carry no round dates, so `round_type`/`round_date` and section 11's "round and date where known" will almost always be empty. State the index, the conflict target, and where round data comes from.

### M7. Sections 5.3 and 7.2: vendor-submitted observations depend on undefined pieces
"The existing resolver" could mean the new investor resolver or the canonical-field resolver. No literal value for "authority low". "Review tab" undefined. Section 4.2 calls the link "signed" but 5.3 stores `token_hash` (implying a random token); format, length and hash are not given, nor behaviour on expired or used tokens. "The contact on file", the auto-mint email, "the operator" address and the editable fields are all unspecified.

### M8. Section 5.2: existing request rows, payload-to-spec mapping and run mechanism
Existing market-2 rows get no backfill rule for `status`; if it defaults to `'new'` every historic request lands in the queue. The form's funding stage doesn't map to the add-script's `Disclosed/Undisclosed/Bootstrapped` + `total_musd` + `sources`; `employee_band` has no spec field; `brand_keywords`, `search_name`, `colour` have no source. Section 8's "Add" button running `--from-request` from a web request has no stated mechanism (import or subprocess, sync or async, errors) and doesn't mention it triggers paid reads.

### M9. Section 6: public JSON and HTML output not specified
No row fields for `directory.json` (description source, headcount bands, funding format, links shape), no schemas for the other JSON endpoints, no filter parameter names or pagination. "The panels the session-gated page already renders" are React panels, not server HTML. Give a field list with types per endpoint.

### M10. Section 6: which vendors are public is undefined, and `is_public` has three meanings
`is_public` appears on `bw_investors`, `bw_markets` and already on `bw_market_brands`, where the onboarding doc says it "stays false" (the earned public ten). Does the directory list every vendor or only `is_public` rows? Are excluded, incumbent or pending vendors shown? Define the filter and name the column each time.

### M11. Section 6: route clash with existing vendor routes
`GET /markets/{id}/vendors/{slug}.html` shares a prefix with the session-only `/markets/{market_id}/vendors/{brand_id}` (integer, line 4073). FastAPI matches in declaration order and doesn't fall through on a type error, so `vendors/acme.html` returns 422 if the old route is first. Declare the public routes first or use a separate prefix such as `public/vendors/…`.

### M12. Section 10 vs 6/7: nginx-to-app mapping missing, form POST not proxied
No location-to-upstream table (`/vendors` → `directory.html`? `/vendors/acme` → `vendors/acme.html`?). The 7.1 POST goes to `…/listing-request`, but the copied aisocnews config only passes `trial-request|vendor-request|…` and redirects everything else to `/`. Add an explicit table and the POST location.

### M13. Sections 6 and 10: cache duration and headers contradict the reference config
The aisocnews front page caches 90 s, not 5 minutes. That config needs `proxy_ignore_headers Cache-Control Expires` because the app marks pages private; the spec doesn't say what the new endpoints send. The beacon rule is hard-coded to market 2; the unknown-path fallback, `robots.txt`, `llms.txt`, holding page and `sitemap.xml` routing aren't mentioned.

### M14. Section 9: investor arithmetic doesn't add up, and type mapping is missing
75 rows minus 3 exact repeats and 2 same-firm merges leaves 70, not "about 68". No mapping from old `type` values to the new enum beyond empty-type. The corrected spelling of "Startup Wiuse Guys" isn't stated.

### M15. Section 9: vendor import mapping breaks the add-vendor checklist
The scrape holds the last round only; `total_musd` must be the sum of all disclosed rounds, and currency isn't handled. No spec field for employee band; `brand_keywords`, `search_name`, `colour`, `sub_category` aren't derived, so "audit shows no gap except headcounts" can't be met (the checklist requires a colour). ISO country codes must become names. Only Hornetsecurity gets a request row, so where do Picus' and Fennsec's emails go? Auguria isn't mentioned.

## 🟢 Nits

1. Lines 12-21: "Lovable", "Bright Data", "Supabase edge functions", "Oliver" need a one-line gloss.
2. Line 51: "market tick" undefined (link the onboarding doc); same for "Review tab", "Curate", "baseline".
3. Line 55: the "reviewed alias table" wording is in `_normalize_investor`'s docstring, not `investors()`'s.
4. Line 71: aisocnews also serves inquiry/subscribe/advisory pages, `robots.txt`, `llms.txt` and the beacon publicly.
5. Line 60: "MCP" never expanded.
6. Line 107: "used four times" could mean four accounts or four logins.
7. Line 87: "tenant", "bugfixing", "DB `test`" unexplained.
8. Line 199: `public_paths` holds one base URL; call it `public_base_url`.
9. Line 220: `market_report_html.py` has no path given.
10. Line 273: file is `.backup.gz` but described as plain COPY text; say how that was confirmed.
11. Line 282: row says "Crunchbase names on market 2" but describes the new market.
12. Line 306 and section 11: `warm_*.sh` and "the bugfixing site guide" have no location; 7.1 lacks the full funding-stage and size-band value lists and the per-address limit; doesn't say whether the old `vendor-request` route stays; the confirmation email to any typed address needs abuse control.
