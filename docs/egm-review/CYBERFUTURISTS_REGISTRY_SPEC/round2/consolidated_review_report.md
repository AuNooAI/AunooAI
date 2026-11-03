# Consolidated Goldfish review (round 2): international registry with tags

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md` (568 lines), the version that imports
aisocnews.com, aisecwire.com, CTEM Europe and the old site, and classifies vendors with tags.
**Date:** 2026-11-03. **Mode:** uninterrupted, all five stages. Reviewers were the registered
`egm:egm-*` agents, which do not read CLAUDE.md, so this round was isolated. The spec was not
edited during the review.

## Verdict

**The direction holds; the detailed half is not ready to build.** Every stage agreed on one
list-only market on bugfixing, filled by a weekly copy from the three markets, with a fixed tag
vocabulary and no AI or paid reads. The failures are in sections 5-10: the spec reuses the add
script and the vendor-request route without accounting for what they do today, and the nginx
plan has no location that serves the pages.

## Found outside the spec: a live bug

The public forms on aisocnews.com (trial request, vendor request, news tip, and one more at
`market_monitor_routes.py:1660, 1749, 1810, 1880`) take the client IP from the first
`X-Forwarded-For` entry, which the client controls. Anyone can reset the 20-a-day limit by sending
a fake header. nginx's own rate limit uses the real address and still applies. Fix: read
`X-Real-IP`, which nginx already sets. Not fixed; it needs a separate change.

## Blockers

| # | Problem | Fix |
|---|---|---|
| 1 | Changing the shared `vendor-request` route breaks the live aisocnews form (IR-B1) | New fields only when `config.kind = "registry"`, or a separate route |
| 2 | nginx redirects to `/api/...` paths it never proxies, so every page link is dead (IR-B2, CD-M9, stage 5 #2, stage 6 #2) | One cached location serving the registry pages, plus `directory.json`, `tags.json`, the form POST and `/beacon`; exact paths only |
| 3 | The `list_only` add is built on `add()`, which overwrites keywords, adds query terms, requires LinkedIn and exits if the vendor is already listed (CD-B1, stage 5 #3, stage 8 #4) | A small separate registry add function |
| 4 | Brand matching by exact name will create duplicates and crash on shared domains, or attach unrelated bugfixing brands and publish them (CD-B2, D-M4) | Match by domain, then LinkedIn; pass a resolved `brand_id`; name-only matches go to review |
| 5 | The logo route does not exist (CD-B3, stage 5 #1) | Decide: new logo route or inline data URIs |
| 6 | The app's Add button is a different route that creates collecting brands (CD-B4) | Block it on the registry market, or point it at the registry add function |

## Majors worth fixing (after stage 8's cuts)

1. **Decide who draws the list** (stage 8 #1, new): the landing page from `directory.json`, or the
   app's HTML pages. Building both doubles the work and causes most of the nginx and exposure
   problems.
2. **The tick must skip registry markets** even if `enabled` is set (D-M1).
3. **A registry market answers only its own pages**; other views and feeds return 404 (D-M2).
4. **Smaller investor model:** `bw_investors` with an aliases array plus links; unknown names
   become private investors automatically; a unique key on links so weekly runs do not duplicate
   them (stage 8 #5, IR-M1).
5. **Cut the tag editor, tag suggestions and `--from-request`** (stage 5 #4, stage 8 #6).
6. **Drop the confirmation email** (stage 5 #6; removes the abuse risk).
7. **LinkedIn descriptions:** add a risk and a decision on republishing scraped text; say whether
   `ctem` and `aisecurity` data is AuNoo's (D-M5).
8. **Tag rules:** an area tag can be primary for CTEM "Large incumbent"; mark the primary in every
   multi-tag mapping row; spell out exact source strings (stage 6 #4, S-M4, S-M5).
9. **Status:** copy `status` from source markets; map `closed` and `incumbent` (CD-M4, D-M6).
10. **Routes:** the new `market_report` parameters and the `kind` branch, an extracted access
    helper, the ignored `bw_market_brands.is_public` (IR-M6, CD-M1 to M3).
11. **Request table:** the existing `source` column and auto-inserted rows (CD-M5).
12. **`registry_reader` and the weekly cron:** grants, credentials, schedule, fixed column list
    that fails loudly (CD-M8, CD-M10, stage 5 #14).
13. **Schema as real DDL**, including keys and `downgrade()` (IR-M1).
14. **Counts:** 287 distinct vendors, 286 after Ericsson Enterprise; use one figure (all stages).
15. **MCP:** `get_market_vendors` returns the full baseline, so private keys like `origin` leak;
    consider extending it with tag filters instead of a new tool (CD nit, stage 5 #8).
16. **Region edge cases, "paid reads" definition, a one-line data flow** (stage 8 nits).

## Dropped as over-building (stage 8)

Per-recipient mail limits; static export; "flag after N months"; reviewing keyword tags; a
rejected-options block for going international; risks as their own section; a full region table;
keyword-match and normalisation detail beyond the principle; exact `meta`, `tracked_at` and
`origin` shapes before agreeing them with the landing-page builder; admin API bodies for the
tag editor (cut).

## Out of date

- IR-M2 "`_normalize_investor` does not exist": it does (`market_lists.py:1028`).

## Reports

`round2/zoom_out_report.md`, `comprehension_report.md`, `critic_report.md`,
`intermediate_zoom_out_report.md`, `implementation_readiness_report.md`.

## Status after revision (3 Nov 2026, "fix the spec with the stage 8 recommendations")

The spec was revised along stage 8's lines, plus the stage 9 blockers that stage 8's changes did
not already remove. It has not been re-reviewed.

| Item | Done |
|---|---|
| Stage 8 #1, who draws the pages | Landing page draws everything from JSON (4.2); app HTML pages rejected, kept as fallback in Q1 |
| Stage 8 #2, exact public paths; blocker 2 (nginx) | nginx passes four exact `/registry/...` paths; other markets' views 404 for a registry market (4.1, 11) |
| Stage 8 #3, tick guard | Tick skips `kind = "registry"` whatever `enabled` says (4.1, risk 2) |
| Stage 8 #4; blockers 3, 4, 6 | `add_listing()` in `app/services/registry.py`; match by domain then LinkedIn, name-only to review; Add button refuses registry markets (6.3, 10.1) |
| Stage 8 #5, investors | Two tables, `aliases` array, auto-created private investors, unique link key (4.6, 6.2) |
| Stage 8 #6, tag editor cut | Tags from `data/registry_tags.yaml`; no editor, no suggestions (4.5) |
| Stage 8 #7, LinkedIn text | Decision 4.7 with Q2; both other tenants stated as AuNoo's own |
| Stage 8 #8, area as primary | Allowed, `sub_category` empty; primary marked in every mapping row with exact strings (4.5, 10.2) |
| Stage 8 #9, counts | 287 distinct, 286 after Ericsson; 261 market vendors; 25 old-site vendors on keywords |
| Blocker 1, shared form route | Registry fields accepted only on registry markets; aisocnews form unchanged (8) |
| Blocker 5, logo route | New `logos/<slug>.png` route (7) |
| Stage 8 nits | `--from-request`, `/reports/` and the confirmation email removed; cron with `--market`; `bw_market_vendor_controls` introduced and status copied; `registry_reader` grants and DSNs; correction fields; server-stamped consent; region edge cases; "paid reads" defined; data flow 2.3; full paths |
| Also | Schema given as column tables with keys (IR-M1); MCP enabled-only filter (D-N1); existing `source` column (CD-M5); status mapping (CD-M4) |
| Not done | The `X-Forwarded-For` bug: a separate change, noted under risks |
