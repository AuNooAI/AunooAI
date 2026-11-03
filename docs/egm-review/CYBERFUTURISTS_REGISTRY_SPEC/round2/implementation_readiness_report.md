# Stage 9: Implementation Readiness Test (round 2)

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md`, DetailedRange lines 259-568
**Reviewers:** `egm:egm-implementation-readiness` and `egm:egm-codebase-details` (against
`implementation-readiness-standard.md`), `egm:egm-style` (persona checks only)
**Date:** 2026-11-03

**Verdicts:** implementation readiness FAIL (2 blockers, 14 majors); codebase details FAIL
(4 blockers, 11 majors); style, needs revision (10 majors).

**Checked by the orchestrator:**
- IR-M2 is out of date: `_normalize_investor` exists (`app/services/market_lists.py:1028-1038`;
  case, whitespace and trailing `.,` only).
- IR-B1 holds: `VendorRequest` (`market_monitor_routes.py:1696-1700`) takes only company, optional
  website, email and note, and the live aisocnews form posts those.
- The vendor count is 287, not 289: the old-site domain extract had an empty line, and Detections
  AI has two domains on aisocnews. Less Ericsson Enterprise, the import should list 286.

## 🔴 Blockers

- **IR-B1. Lines 383-400: the vendor-request route is shared with aisocnews.com.** Making
  LinkedIn, country, tags, description and consent required breaks the live form with 422s. Say
  the new fields apply only when `config.kind = "registry"`, or use a separate model or route.
- **IR-B2 / CD-M9. Lines 516-531: nginx produces dead links.** Nothing proxies the 302 targets
  (`/api/market-monitor/markets/<id>/report.html`), `directory.json`, `/beacon` (added to every
  anonymous page, routes 1593) or logos; without the catch-all they fall to the landing page's
  404. Caching needs `proxy_ignore_headers` on those locations (the app sends `private,
  max-age=300`, routes 1603). The per-IP zone must be declared outside the server block (aisocnews
  uses `/etc/nginx/conf.d/aisoc-ratelimit.conf`).
- **CD-B1. Lines 319-330: the `list_only` table omits half of `add()`.** Not listed: logo and
  colour fetch (206, 297-299), `seed_query_terms` (288-289), social account registration
  (276-282), the `bw_market_vendor_controls` row (305-313). Contradicts "existing brand left as
  is": keywords are overwritten (252-255) and identifiers added (260-271). Hard failures: requires
  `linkedin_url` (202-203); `SystemExit` when already in the market (229-232), which the weekly
  run hits on every vendor.
- **CD-B2. Lines 325, 449-451: brand matching contradicts 9.1 and will crash.** `add()` reuses
  only on exact `display_name` (218-219). "Sekoia" against "Sekoia.io" creates a second brand,
  then `_identifier` raises because the domain belongs to the first (170-171); the slug can also
  hit the unique `bw_brands.name`. The function must take a pre-resolved `brand_id`.
- **CD-B3. Line 363: no logo route exists** (logos are data URIs in `bw_brands.logo_data`,
  `mm_020`).
- **CD-B4. Lines 319-320: the Add button calls `POST /markets/{id}/vendors` (routes 615-717),**
  not the script. Say whether it is rewired or blocked on the registry market; left as is, it
  creates enabled, collecting brands there (also IR-M5).

## 🟡 Major

- **IR-M1. Lines 267-298: pseudo-DDL.** No types, NOT NULL, defaults, foreign keys, ON DELETE,
  CHECKs; `bw_investor_links` has no unique key, so weekly runs duplicate links and the "second
  run adds nothing" test fails; `downgrade()` would drop request data; `status` default unstated.
- **IR-M3. Line 306 vs 370:** are unresolved and private investors shown by name?
- **IR-M6 / CD-M1. Lines 337-355: route changes unstated.** `market_report` checks `page` only
  under `view == "v2"` against three values, with no `slug`, `tag`, `region`, `country` or `q`
  parameters (routes 1437-1455, 1556-1560); nothing reads `config.kind`. Name the renderer and
  the `directory.json` and `tags.json` handlers.
- **CD-M2. No shared access helper.** The check is inline per route (1507, 1348) and also admits
  signed links and subscriber keys.
- **CD-M3. `bw_market_brands.is_public`** (`mm_001:83`, set by `PUT /vendors/visibility`) is
  silently ignored on this market; say so.
- **CD-M4. Status values.** Controls allow `active`, `acquired`, `closed`, `incumbent` (`mm_016`);
  the public field allows two; `add()` accepts only `active`/`incumbent`; `incumbent` overlaps the
  Incumbent tag. Define the mapping and `closed`.
- **CD-M5. `market_vendor_requests.source` and its partial unique index** (`mm_014`) are ignored;
  `market_voice_profiles.py:193-202` inserts non-form rows. Give the default `status`, the
  Hornetsecurity row's `source`, and whether auto rows raise tasks.
- **CD-M6 / IR form detail.** Model limits, server-side tag validation, who sets `consent_at`;
  the submitter email is new code.
- **CD-M7. Investor reuse missed.** `investors()`, `investor_vendors()` and
  `GET /markets/{id}/funding/investors` (routes 2549-2597) exist; explain the second
  `GET /markets/{id}/investors`, or reuse.
- **IR-M7. No country list, normalisation table or region mapping.**
- **IR-M8. Matching against bugfixing brands outside the registry** (Binalyze, Sekoia) undefined.
- **IR-M9 / CD-M8. `registry_reader`:** grants, creation, credentials, DSN variable.
- **IR-M10. Old-site dump parsing:** column-to-field mapping and delimiters.
- **IR-M11. Keyword rules:** distinct terms or occurrences, case, boundaries, the five-tag cap,
  ties, area tags as capabilities.
- **IR-M12. Review tasks and admin API contracts;** merge conflicts; dedupe messages.
- **IR-M13 / S-M2. `--from-request` undefined.**
- **IR-M14. MCP tools:** how they find the registry market, schemas, output caps, which tenants.
- **CD-M10. Weekly cron undefined** (schedule, user, venv, log, failure).
- **CD-M11. Baseline keys overlap.** `add()` writes `baseline.taxonomy` and `provenance`;
  `ei_001:335-341` reads `taxonomy`; `origin` duplicates `provenance`.
- **S-M1. Line 555 vs 523-526:** the test expects 200 from URLs that return 302.
- **S-M3. Line 319:** the importable function has no name or signature.
- **S-M4, S-M5. Lines 464-478:** multi-tag mapping rows do not mark the primary; ellipsis rows
  need exact source strings.
- **S-M6, S-M7, S-M8, S-M9.** Admin route prefix and `/tags` scope; invalid JSON in the alias
  body; `slug`/`name` source row; `origin` shape.
- **S-M10. Line 509:** "about 289" cannot be a pass/fail condition.

## 🟢 Nits

`envelope()` arguments; description cut fallback; cron details; migration test copy; phase tests
miss merge, alias flow, Add-route bypass and the 70-investor count. Alembic heads in the repo are
`mm_044`, `srcchk_002`, `ev_010_extraction_checkpoints` (`ev_002_date_basis` is the live
database's state; say "the database's current revisions"). `feed.json` already sends
`Access-Control-Allow-Origin: *` (routes 1371). `segment` is on `bw_market_vendor_controls`
(`mm_037`). Crunchbase slug must be parsed from URLs. `fetch_vendor_logos.py` refetches every
logo-less vendor and duplicates `find_mark`. `bw_brands.description` exists. MCP
`get_market_vendors` returns the full baseline, so `origin` would leak through MCP (the allow-list
does not cover it). Style nits 11-29 (wording, owners, "main" vs "primary", forward references).

**Confirmed:** `_require_admin`, `envelope()`, `_market_report_token`, `_shell`, `ToolSpec`,
`brand_tools.HANDLERS`, `mcp_site_guide.md`, deploy script, Review segment, `bw_review_tasks.kind`
length and `md5(message)` dedupe, `collection_enabled` gate in `entity_scheduler.py:343`,
`inclusion_criteria` on the About page, `Cache-Control` header.
