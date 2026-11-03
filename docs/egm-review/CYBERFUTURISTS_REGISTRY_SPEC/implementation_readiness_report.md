# Stage 9: Implementation Readiness Test

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md`, lines 134-349 of the version reviewed (sections 5-13)
**Reviewers:** egm-implementation-readiness and egm-codebase-details against `implementation-readiness-standard.md`; egm-style
**Date:** 2026-11-03

All three reviewers read the spec as it stood before the revision made after stage 8. Line numbers refer to that version. The "Status after revision" table at the end says what the revised spec does with each blocker.

## Totals

| Lens | Blocker | Major | Nit |
|---|---|---|---|
| Implementation readiness | 9 | 17 | 8 |
| Codebase details | 3 | 12 | 7 |
| Style | 0 | 16 | 21 |

## Implementation readiness lens (egm-implementation-readiness), lines 134-349: 9 Blocker, 17 Major, 8 Nit

Verdict: FAIL against the standard. Extra files read: `ei_001_entity_observations.py`, `mm_013_market_vendor_requests.py`, `mm_014_vendor_requests_source.py`, `entity_field_registry.py`, `entity_resolution.py`, `market_monitor.py`, `brand_tools.py`.

### 🔴 Blocker
- **IR-B1. §5.3/7.2: `status='pending'` and "authority low" can't be written.** `ei_001` CHECK allows `active|retracted|rejected|superseded`; `authority` is SMALLINT 0-100; `FieldPolicy.authority` is the accepted-source allow-list and no field lists `vendor_submitted`. NOT NULL `source_record_id`, `normalizer_version`, `content_hash` and the accept/reject transitions are undefined.
- **IR-B2. §9: the import can't produce valid add-script specs.** `add()` requires `category`, `sub_category`, `brand_keywords` and raises without them; takes `crunchbase_slug` not a URL; has no description or employee band fields; audit flags missing `colour` (`_gaps` L446-447). The scrape has no category, keywords or colour. State who assigns them and how, the keyword, colour and URL→slug rules, where description and band go, or relax the audit criterion.
- **IR-B3. §12: phase order impossible.** Phase 1 writes investor tables from phase 2 and request columns from phase 4; `--from-request` is phase 4.
- **IR-B4. No test plan.** Resolver cases, a public-JSON leak test for private keys, token lifecycle, form validation and rate limit, import dry-run counts, nginx routing.
- **IR-B5. §6, §12: JSON contract deferred.** No keys, types, enums, sort or pagination for the four JSON endpoints.
- **IR-B6. §6, §10, Q4: URL scheme undecided.** Paths vs subdomain open; no public URL → upstream table; no locations for the POSTs, sitemap, robots/llms or JSON.
- **IR-B7. §8: admin features have no backend API.** No endpoints for investor edit/merge/publish, queue accept/reject, "Add", "send update link". Running the add CLI from a web request is undecided; refactor `add()` into a shared service function.
- **IR-B8. §5.2/7.1: payload → spec mapping undefined.** Form stages don't map to `Disclosed/Undisclosed/Bootstrapped`; `total_musd` semantics differ; no keywords or colour; URL not slug; `audit()` returns 1 whenever headcount is pending, so "success" is undefined; existing-brand `SystemExit` vs `duplicate` status.
- **IR-B9. §13: open questions Q2-Q5 leave design choices to the implementer.**

### 🟡 Major
- **IR-M1. Resolver.** No "active" snapshot (use latest per brand); no "daily slot" in `market_monitor.py` (scheduling is by `SOURCE_*` cadence); retirement, `market_id` for shared brands, lead investor rows, always-NULL `round_date`, slug rule, truncation pattern undefined.
- **IR-M2. Schema.** No types, nullability, FKs, ON DELETE, indexes; the coalesce UNIQUE must be an expression index; alias folding unclear; no `down_revision`.
- **IR-M3. Request backfill.** Every historic row, including `top_voices`, would enter the queue as `new`; give default, backfill and queue market scope.
- **IR-M4. Access model unstated.** `bw_markets.is_public` required? Which vendors listed (`bw_market_brands.is_public` "stays false")? Excluded and incumbents? Non-public investors on vendor pages?
- **IR-M5. Vendor page.** Reuse `_vendor_html` (L4400) with a public flag or new renderer? Use an allow-list, not a deny-list.
- **IR-M6. Route registration.** `/vendors/{brand_id}` (L4073) captures `vendors/acme.html` → 422; guard slugs colliding with `facets`, `collection`.
- **IR-M7. Bands and stages undefined.** `bw_entity_profiles` stores `employee_count`; "stage" has three vocabularies.
- **IR-M8. Form model.** JSON or form body; field names; validation; error responses.
- **IR-M9. Confirmation email to an unverified address** can be aimed at anyone; decide whether to send, wording, sender.
- **IR-M10. Tokens.** Signed vs hashed; length; algorithm; concurrent tokens; editable fields → `field_key`; error page; token in nginx access logs; cache exclusion.
- **IR-M11. Attaching Binalyze and Sekoia via `add()` damages market 2.** It overwrites `brand_keywords` and `logo_data` and re-adds identifiers on global brand rows. Specify a membership-only insert into `bw_market_brands`.
- **IR-M12. Funding.** `Disclosed` needs the sum of all rounds; the scrape has the last round only.
- **IR-M13. Investor count** 75 → 70, not 68; old `type` mapping and slug rule missing; put the merge list in the script as data.
- **IR-M14. Logins row contradicts itself;** only Hornetsecurity has a request row.
- **IR-M15. 100 USD budget has no mechanism** (`market_monitor.py:143, 310`).
- **IR-M16. Landing page assets would be redirected** by the copied `location / { return 302 /; }`; cache zone, `proxy_ignore_headers`, per-IP zone, deny list and market-2 beacon reuse undefined.
- **IR-M17. Merge semantics.** Link conflicts after a move, contacts, losing row; UI file names.

### 🟢 Nit
1. Front page cache is 90 s, not 5 minutes.
2. `public_paths` plural, one value; `directory` key schema; relation to `_public_base(request)`.
3. Setting `bw_markets.is_public` also makes this market's `report.html` and feeds anonymous; say it's intended.
4. Nothing writes `bw_investor_contacts` or investor `logo_data`/`color`.
5. Row label "Crunchbase names on market 2" contradicts its text.
6. Import script CLI (dump path, `--market`) not given.
7. `get_investor` and `get_vendor_investors` take no market argument, unlike `brand_tools.py`; site guide file not named.
8. `bw_brands.name` is a slug only for add-script brands; Binalyze and Sekoia may differ.

## Codebase details lens (egm-codebase-details): 3 Blocker, 12 Major, 7 Nit

### 🔴 Blocker
- **CD-B1. Pending vendor observations can't be stored.** `ei_001:92-93` CHECK excludes `pending`; `record_observation` (`entity_observations.py:155-157`) raises unless the field policy accepts the source, and always inserts `active` (line 183); `entity_resolution._eligible` (73-77) drops unlisted sources; authority is 0-100 (`_A_WORKBOOK=40` to `_A_MANUAL=95`).
- **CD-B2. Form fields with nowhere to go.** The entity registry has no key for employee band, LinkedIn URL, website, X or Bluesky; category accepts only `manual` and `workbook`; the add spec has no `employee_band`, `description` or `investors`.
- **CD-B3. New routes collide with `/vendors/{brand_id}`** (`market_monitor_routes.py:4073-4075`), the trap the file itself notes at 2547-2548.

### 🟡 Major
- **CD-M1.** No daily slot in `tick()` (`market_monitor.py:372-451`); time-based work uses per-source cadence (`SOURCE_CANDIDATES` is the daily example, line 203).
- **CD-M2.** No "active" snapshot (`mm_001:149-167`); snapshot `market_id` holds market 2 for shared brands, so join via `bw_market_brands`; `map_crunchbase_company` (`brightdata_linkedin.py:837-879`) stores flat lists (40 investors, 20 leads) with no round data; `acquired_by` is captured (line 880).
- **CD-M3.** Resolver scope contradicts itself: nightly over all snapshots would queue market 2's 387 names into the new registry.
- **CD-M4.** Expression UNIQUE must be `CREATE UNIQUE INDEX` (as `mm_001:193-195`, `mm_014:30-32`); alias folding should be `_normalize_investor`.
- **CD-M5.** `market_vendor_requests.source` and its unique index `uq_market_vendor_requests_auto` (`mm_014:23-32`); `top_voices` rows (`market_voice_profiles.py:194`) and ~20 historic rows would flood the queue.
- **CD-M6.** Add spec mismatch: `brand_keywords` required (200-201); `crunchbase_slug` not URL (268-271); funding status vocabulary (196-197); status only `active|incumbent` (303-304) though controls support `acquired` (`mm_016:34-36`); provenance convention.
- **CD-M7.** Attaching existing brands via `add()` overwrites keywords (252-255), logo (293-296) and colour (297-299) shared with market 2; incumbent `enabled = FALSE` is global (311-313).
- **CD-M8.** Audit also flags missing `crunchbase_url`, colour, logo and `policies < 8` (`_gaps` 413-460).
- **CD-M9.** No per-market budget (`market_monitor.py:143-147, 310`).
- **CD-M10.** Use `market_inquiry._shell` (313-332) as the page shell; `market_vendor_html.render` (739-769) always includes review and identifier panels and uses app CSS; `_public_base()` (88-97) assumes the market is at `/`; access before publication and the vendor filter unstated.
- **CD-M11.** Reuse `market_lists.envelope` (46-82); say whether `funding/investors` switches to the registry; map stages onto `STAGE_GROUPS` (869-902).
- **CD-M12.** No admin API; no "Curate" in `ui/src`; reuse `bw_review_tasks` with new kinds; phase order broken; several Alembic heads, so give `down_revision` (`mm_044`) and apply by name.

### 🟢 Nit
1. Front page cache is 90 s; add `proxy_ignore_headers Cache-Control Expires` (conf line 81) because the app sends `Cache-Control: private` (routes 1603).
2. Form POSTs need the regex allow-list location (conf 131) or they redirect to `/`.
3. Beacon is injected only by `report.html` (1593-1601); new pages must carry it with the new market id; sharing `aisoc_perip` shares counters.
4. `warm_*.sh` is not in the repo.
5. MCP registration needs a `ToolSpec` in `tools.py` and a `brand_tools.HANDLERS` entry; site guide is `data/mcp_site_guide.md`; tools need a market argument via `_market_id`.
6. Reuse `market_subscription.hash_key` or `_market_report_token` for tokens; a token in the URL path lands in nginx logs.
7. Submission URLs should go to `payload.*` and become identifiers on approval; unpublished investors on vendor pages unspecified.

### Checked and accurate
`bw_brands.name` is a slug on every creation path; the add script refuses a vendor without LinkedIn; ~114 first reads (3 × 38); the vendor-request route's shared per-IP limit (20 a day) and email check; store-then-email; `bw_markets.config`, `is_public`, `inclusion_criteria`, `exclusion_criteria`; `bw_market_vendor_controls.note`; `MARKET_SITE_BRAND` default; `ui/deploy-react-ui.sh` and `MarketMonitorTab.tsx`.

## Style lens (egm-style), lines 134-349: 0 Blocker, 16 Major, 21 Nit

### 🟡 Major
1. **§13 Q2 vs §4.3: Israel** decided and open at once.
2. **§12 L325-326: phase order.** Phase 1 loads investors; the tables arrive in phase 2.
3. **§9 L281, L282, L325: investor count.** 75 − 3 − 2 = 70, not 68; later lines use 68 as exact.
4. **Funding has three names** ("funding status" L210, "stage" L210, "Funding stage" L243, `funding.status` L278). One term, one key.
5. **Company size has three names** ("headcount band", "Company size band", `employee_band`), values never listed.
6. **L243 "`pre-seed` to `series-d-plus`"**: list every value.
7. **L278**: says what `funding.status` is without an amount, not with one; casing differs from other values.
8. **L193 "`authority` low"** is not a writable value.
9. **L168 "with the snapshot as source"**: say `source='crunchbase'` and `snapshot_id`.
10. **L205-206 "never `notes`, contacts, analyst notes"**: overlapping; give exact `table.column` names.
11. **L232 "per-address" vs L303 "per-IP"**: one term.
12. **L256 "emails the operator"**: name the recipient.
13. **Alias review location**: "Review tab" (L169, L326) vs Investors view under Curate (§8 L263).
14. **§10 L298-301 nginx mapping**: give a public path → upstream path table with cache settings.
15. **L289-290 100 USD**: no cost per call, no way to set it, conflicts with 150 in §4.1.
16. **L321 "AI working time"**: undefined unit.

### 🟢 Nit
1. L136 say "schema changes"; numbering scheme not stated.
2. L163-164 "nightly" vs "daily slot".
3. L165 give `_normalize_investor`'s module path; "today" goes stale.
4. L171 write "+ N Other investors" as a pattern.
5. L182 "Today nothing marks a request done; this fixes that" is commentary.
6. 30-day expiry stated twice (L188, L256).
7. L198-199 `public_paths` holds one URL; rename.
8. L200 passive "once the migration is reviewed": who sets `bw_markets.is_public`, when.
9. L212 name the page or component behind "the panels".
10. L213 does "The same, as JSON" use the `{data, meta}` envelope?
11. L214 reword "number of registry vendors backed, the vendors".
12. L220-221 "reads as one thing" is vague.
13. L223, L225 "wherever it is built", "(Vercel, say)": filler.
14. L239 contact name/email mapping lists in different orders.
15. L246 "→ identifiers": name the target.
16. L257 "says plainly", L269 "Both are small additions": filler.
17. L273-274 fragment; "Dry by default" is jargon.
18. L281 give the corrected "Startup Wise Guys".
19. L282 row label says market 2, action is on the new market; "expect most" isn't measurable.
20. L284-286 "now (still live)" goes stale; "the 20 objects" unsupported in §1; Picus and Fennsec have no request rows; Auguria omitted.
21. Loose terms in §10-13: "beacon rule", "if the site turns out to be slow", "mirroring the vendor ones", "bugfixing site guide", "should be agreed" (no owner), "AI-SOC registry", "shows both" (and no reviewed flag exists for the stricter option).


## Status after revision

The spec was revised after stage 8 on Oliver's instruction ("fix the spec with the stage 8 recommendations"). The stage 9 findings that the revision overlaps were folded in at the same time.

| Blocker | Status |
|---|---|
| IR-B1, CD-B1 pending observations | Removed: there is no update flow or pending status (4.2); a correction is a form request reviewed like any other |
| IR-B2, CD-B2 import and form can't make valid specs | Fixed: analyst category CSV, keyword and slug rules, colour via the existing tools, description as a `manual` observation, form asks only for what has a destination (7, 9) |
| IR-B3 phase order | Fixed: one migration `mm_045_registry` in phase 1 (5, 12) |
| IR-B4 no test plan | Fixed: a test column per phase, including the 404 and public-field tests (12) |
| IR-B5 JSON contract deferred | Fixed: field allow-list with types and the `envelope()` shape (6) |
| IR-B6 URL scheme | Fixed for the assumed paths option: public URL to upstream table (10); Q4 still open |
| IR-B7 no admin API | Fixed: route table and reuse of `bw_review_tasks` (8) |
| IR-B8 payload to spec mapping | Fixed: mapping table and success rule (5.2, 7) |
| IR-B9 open questions | Open: Q1-Q5 are Oliver's decisions |
| CD-B3 route collision | Removed: public pages are `page=` values on `report.html` (6) |
