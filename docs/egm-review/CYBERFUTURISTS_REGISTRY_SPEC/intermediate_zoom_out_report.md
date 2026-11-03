# Stage 8: Intermediate Zoom Out Review

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md` (lines 1-349, full file, unedited since stage 5)
**Reviewer:** egm-zoom-out, against `zoom-out-standard.md`, with the stage 5, 6 and 7 reports
**Date:** 2026-11-03

**Verdict:** no blocker. The overall plan holds: a new market on the existing Market Monitor, the add script as the only write path, no vendor logins, and a copy of the aisocnews nginx config. The spec is still over-built in three places: the investor tables (5.1), the update flow (5.3, 7.2) and the public routes (6). Stages 6 and 7 would push it into more detail than a draft for discussion needs, and one stage 7 mitigation rests on access rules the code no longer has.

**Checked by the orchestrator:** `app/services/market_entitlements.py:resolve()` returns `FULL` for every reader. Its docstring records Oliver's decision of 2026-09-22 that "the thing we sell is MCP access, not the right to read a page without a blur over it." Stage 7's D-M3 paywall concern is therefore out of date. Its other half, refusing private markets, still stands.

## Findings

### 🟡 Major: Section 6 builds new public routes beside ones that already exist
`market_report` (`market_monitor_routes.py:1437-1573`) already serves a public market anonymously, with one access check (line 1507: signed link, session, subscriber key or `is_public`) and extra pages chosen by `page=` (`allowed_pages`, line 1557). The aisocnews nginx config already maps friendly paths onto them with 302s (`/inquiry`, `/subscribe`). `market_vendor_html.render` already draws the vendor page (via `_vendor_html`, line 4400). `market_lists.funding_vendors`, `investors(min_vendors=1)` and `investor_vendors()` already return the `{data, meta}` envelope, behind a login at lines 2516, 2549 and 2579.
**Recommendation:** make directory, investor and vendor pages three more `page=` values on `market_report`, and let the `funding/*` list routes answer anonymously when the market is `is_public`, with public fields only. Section 6 shrinks to "which pages, which fields", and the route clash (comprehension M11) disappears. Ship first: directory HTML and JSON, vendor pages, submit form. Per-entity JSON, sitemap and CORS wait for a consumer.

### 🟡 Major: Section 5.1 investor model is too big, and moving investors into `bw_brands` is the wrong fix
`bw_investors` carries logo, colour, LinkedIn, Crunchbase, HQ, description and focus with no reader in section 6. `bw_investor_contacts` has no reader. `bw_investor_vendors` stores round dates no source supplies (`market_lists.py:1014`).
**Minimal model:** `bw_investors(id, slug, display_name, investor_type, website_url, is_public, notes)`, `bw_investor_aliases(alias, investor_id, reviewed_at)`, and a link table only for links no Crunchbase snapshot backs: `(investor_id, brand_id, market_id, relation, source, source_url)`. No nightly resolver: look up aliases at read time in `investors()` and `investor_vendors()` (stage 5 option b).
**Not `bw_brands`:** stage 5's alternative would tie investors to Brand Watcher, the market tick and the add script's `FIRST_READS`, and `bw_brands.enabled` is tenant-wide (`market_add_vendor.py:57, 311-312`). A separate small table is the simpler boundary.

### 🟡 Major: Sections 4.2, 5.3, 7.2: defer the update flow
It relies on a `pending` observation status the database does not allow (`ei_001_entity_observations.py:92-93`). Logins were used rarely and few migrated vendors have a contact on file. In v1 a vendor wanting a correction uses the submission form; a request for an already-listed company is matched to its `brand_id` and goes through the same queue. If a link is wanted later, use the stateless HMAC pattern (`_market_report_token`, line 1397), not `market_listing_tokens`. This deletes phase 4's token and pending-observation work and section 8's second review source.

### 🟡 Major: Section 7.1 asks vendors for facts the first paid reads already fetch
HQ country, founding year, size band and funding stage are filled by the LinkedIn and Crunchbase reads; vendor-typed values would compete with them. Required: company, website, LinkedIn, contact email, category, description, consent. Everything else optional. This also shrinks comprehension M8 and M15.

### 🟡 Major: Section 6 does not say public routes refuse private markets
Port 10004 also serves the EV, Wiley and other markets. State in one line that every public route returns 404 unless the market is `is_public`, reusing the line-1507 check. Drop stage 7 D-M3's tier design (see the note above).

### 🟡 Major: Section 6 does not say which vendors are public
`bw_market_brands.is_public` already means the hand-picked "public ten" and stays false (`MARKET_VENDOR_ONBOARDING.md:56`). One rule is needed: the directory lists every `role='vendor'` row of a public market, incumbents included; `excluded` rows never appear. No new flag.

### 🟡 Major: Sections 4.1 and 9: there is no per-market budget
`_monthly_budget()` reads one environment variable for the whole tenant (`market_monitor.py:143-147`), so section 9's 100 USD cannot be set. Accept the existing ceiling, drop the 100, and don't add a per-market key unless spending shows a need. Add one sentence: the scope has no size limit, so the analyst controls how many vendors are added.

### 🟡 Major: Section 12: phase 1 needs tables phases 2 and 4 create
Real (comprehension B1) but a one-line fix: all schema changes in phase 1, as one migration, much smaller after the trims above.

### 🟡 Major: Sections 4.3, 4.4, 9: incumbents and categories for the migrated vendors
`status: incumbent` turns the brand off tenant-wide (`market_add_vendor.py:311-312`); Ericsson, Thales and Rohde & Schwarz need product-level search names. "Three categories" are four, and Services and training has no sub-categories. Say the analyst assigns categories to the 38 during import.

### 🟢 Nits
- Section 11: ship `list_investors` only, as a thin wrapper over the `market_lists` function the pages use.
- Section 5.4: drop `directory` and `public_paths`; hardcode and use relative links.
- Section 10: follow the existing 302-onto-`page=` pattern; add `listing-request` to the POST allow-list regex (conf line 131); front page cache is 90 s; drop `warm_*.sh`.
- Line 55: the "reviewed alias table" wording is in `_normalize_investor`'s docstring.
- Lines 98, 101: delete the memory-note names; the facts are inline.
- Line 136: continue `mm_` numbering, not `cf_`.

## Earlier findings to drop as over-building

| Stage | Finding | Why drop |
|---|---|---|
| 5 | Investors as `bw_brands` rows | Ties them to collection machinery |
| 5 | Import the scrape as `workbook` observations as well as add-script specs | One path, the add script |
| 6 | M5, M6, M7 (slugs, active snapshot, truncation, unique index, token format) | Moot once round fields, resolver and token table go; otherwise implementation detail |
| 6 | M9 full typed JSON schemas | "Agree the shape with the landing-page builder" is the right level |
| 6 | M11 route clash | Moot with `page=` reuse |
| 6 | M13 robots, llms, holding page detail | Implementation |
| 6 | Nits 1, 2, 5, 7 (glossary) | Wording |
| 7 | ST-B1 Risks section as a Blocker | Three lines suffice: 404 on private markets, shared tenant, confirmation-email abuse |
| 7 | ST-B2 alternatives for every decision | Only investor modelling and the public-route approach need them |
| 7 | D-M3 tier and paywall design | Based on access rules removed 2026-09-22 |
| 7 | D-M7 edge-case country rules | Plain country list plus analyst judgement in `exclusion_criteria` |
| 7 | D-M8 add script enforcing scope | Drop the claim instead |
| 7 | Style nits 1-13, S-M5, S-M6 | Wording only |

## Earlier findings to keep
Phase order (comprehension B1); budget (comprehension M4, design D-M5); which vendors are public (comprehension M10); the POST location (comprehension M12); a status backfill for existing request rows, `'approved'` or `'legacy'`, so they don't flood the queue (comprehension M8); incumbents (design D-M9); categories (design D-M10, comprehension M3); the Israel contradiction (comprehension M2).
