# Stage 7: Critic Review (round 2)

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md`, FeatureRange lines 1-258
**Reviewers:** `egm:egm-design` and `egm:egm-structural` (against `feature-spec-standard.md`),
`egm:egm-style` (persona checks only)
**Date:** 2026-11-03

**Verdicts:** design, needs revision (1 blocker, 7 majors). Structural, passes with changes
(3 majors). Style, approve with changes (4 majors).

**Checked by the orchestrator:** the blocker is real and affects the live aisocnews.com forms
today. `market_vendor_request` takes the IP from the first `X-Forwarded-For` entry
(`market_monitor_routes.py:1749-1751`), and the nginx config sets that header with
`$proxy_add_x_forwarded_for`, which appends to whatever the client sent. nginx also sends
`X-Real-IP $remote_addr`, which the app ignores. nginx's own `limit_req` zones key on the real
address and are not affected.

## Design (`egm:egm-design`)

### 🔴 Blocker

- **D-B1. Line 255, risk 4: the per-IP limit can be bypassed.** The client chooses the first
  `X-Forwarded-For` entry, so a new fake IP per request removes the 20-a-day limit. With the new
  confirmation email, the form could mail any address without limit from AuNoo's sending domain.
  Use `X-Real-IP` or the last trusted entry; add a per-recipient and a global hourly limit; or
  drop the confirmation email. Fix the existing forms the same way.

### 🟡 Major

- **D-M1. Line 253, risk 2: `collection_enabled = FALSE` covers only per-vendor reads.** Enabling
  the market runs `_poll_market` (market-level searches), the horizon, topic and chart refreshes
  and `market_foresight.refresh` (likely AI calls) (`market_monitor.py:410-448`).
  `_read_careers_counts` (`1638-1645`) ignores `collection_enabled`. Make the tick skip
  `config.kind = "registry"` whatever `enabled` says, and test it.
- **D-M2. Line 252, risk 1 is narrower than the exposure.** A broad `/api/` pass-through on the
  new domain would publish other markets; and once the registry is public, `view=report`, `news`,
  `briefing`, `section=`, `feed.json` and `feed.xml` open on it too (`market_monitor_routes.py`
  1293, 1348, 1549-1585). Allow-list exact upstream paths in nginx; make the registry kind 404 on
  every view except the new pages.
- **D-M3. Lines 166-174: a static export is not considered.** The weekly run could write the
  JSON and HTML as static files; that removes risk 1 and keeps anonymous traffic off the app. The
  "standalone tables" rejection overstates the saving, since the spec builds new tag and investor
  tables, a renderer, a tag editor and six admin routes anyway.
- **D-M4. Lines 119-123, 160-162: add-step side effects.** The add reuses a brand by exact
  `display_name` (`market_add_vendor.py:218`); about 170 imported names could hit an unrelated
  EV, Wiley or geopolitics brand and publish it. The inventory omits `seed_query_terms`
  (`288-289`), social account registration and the logo fetch; keeping query terms would make
  170 disabled brands match in bugfixing's articles. Match by domain or LinkedIn first; name-only
  matches go to review.
- **D-M5. Lines 16-18, 103-105: data ownership and licensing.** Are `ctem` and `aisecurity`
  AuNoo's own sites or customer data? Descriptions in `bw_entity_profiles` are LinkedIn "About"
  text collected through Bright Data; republishing them verbatim carries terms-of-service and
  copyright risk. Add a risk row.
- **D-M6. Line 257, risk 6: the mitigation does not catch closures or acquisitions.** The run
  never overwrites and does not copy status from `bw_market_vendor_controls`. Copy status, flag
  listings not reviewed in N months, or accept staleness explicitly.
- **D-M7. Lines 248-257: missing risks.** The `registry_reader` role (credentials, table scope,
  blast radius); keyword tags published without review, against goal 4's spirit.

### 🟢 Nits

- **D-N1. Line 211:** MCP market listing defaults to `enabled = true` markets (`tools.py:463`,
  `brand_tools.py:83`), so the registry is not advertised, though lookup by name works.
- **D-N2. Lines 99, 253:** counts do not reconcile (302 less 15 overlaps is 287, not 289; risk 2
  says 290).
- **D-N3. Lines 125-128:** say that `bw_market_brands.is_public` is ignored, so every attached
  brand is public once the market is; another reason a wrong attach is dangerous.

## Structural (`egm:egm-structural`)

### 🟡 Major

- **ST-M1. 4.2, 4.3 lack "Options rejected" blocks.** 4.3 (going international, the largest
  scope change) records no alternative, such as staying Europe-only.
- **ST-M2. Risks sit under "Proposed decisions" (4.5).** Promote to their own section; add
  scalability (whole list on one page, weekly read of three databases) and the cross-database
  role.
- **ST-M3. No architecture or data-flow overview.** Sources → `registry_sync` → registry market →
  pages and JSON → nginx → landing page. Add a short flow after section 2.

### 🟢 Nits

Unnumbered "Problem and goals"; Goals and Non-goals as bold labels, not H3; the terms list has no
heading; "Domains" defined for a table without that column; "Q2" used though section 13 is not
labelled Q1-Q4; cross-references to "section 9" should be 9.2; risk rows numbered inside text
cells; counts disagree (260, 289, 290); facet glosses not parallel; code references in mixed
styles.

## Style (`egm:egm-style`)

### 🟡 Major

- **S-M1. Lines 34, 99, 105, 253: totals disagree** (260, 289, 290; 302 less overlaps is 287).
  Use one figure, or explain domains versus vendors once.
- **S-M2. "Paid reads" is central (goal 7, a rejected option, a risk) and never defined.**
- **S-M3. Lines 172-174: "slower and harder to cache" has no figure.** Back it or cut it to the
  verifiable part.
- **S-M4. Line 246: "covers most vendors" has no number**, yet it is the reason AI tagging is
  rejected.

### 🟢 Nits

Revision history in the header; Oliver's role not stated; "the analyst" undefined; "built
elsewhere" vague; "a short page" vague; the seventh login unexplained; switch to "we"; "Mixed" has
no count; "about 10, including 6"; "barely overlap"; `enabled = FALSE` explained three times;
"page shell" jargon; "in a year" unsupported; the aisocnews tag-coverage claim unverifiable here;
"Group Unit" undefined; vendor, brand and registry-only brand used interchangeably; risk 4's
mitigation is a fragment with no figure.
