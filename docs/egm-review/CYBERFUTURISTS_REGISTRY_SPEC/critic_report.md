# Stage 7: Critic Review

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md` (lines 1-133, sections 1-4)
**Reviewers:** egm-design and egm-structural against `feature-spec-standard.md`; egm-style
**Date:** 2026-11-03

## Totals

| Lens | Blocker | Major | Nit |
|---|---|---|---|
| Design | 0 | 10 | 5 |
| Structural | 2 | 6 | 6 |
| Style | 0 | 7 | 13 |

## Findings raised by more than one lens

These were raised independently, so they carry the most weight.

| Finding | Lenses |
|---|---|
| No Risks and mitigations section | design M3, structural B1 |
| Alternatives weighed for only one of four decisions; investor modelling choice never raised | design M2, structural B2 (also zoom-out stage 5) |
| No problem statement, goals or non-goals | design M1, structural M1 |
| Israel stated "in" by 4.3 and questioned by 13 Q2; 4.1 "recommended" but under "Decisions" | design M7, structural M2, style M1-M2 (also comprehension M2) |
| Category count says three, there are four, the fourth has no sub-categories | design M10, structural M3, style M3 (also comprehension M3) |
| Budget is one tenant-wide env var, not per market; §9's 100 USD cannot be set | design M5, structural M5, style M7 (also comprehension M4) |
| Memory-note names cited as references | design N5, structural M6, style M4 (also stage 5, stage 6) |
| Public-surface description of aisocnews incomplete | design N2, structural N4 (also comprehension N4) |

## Design lens (egm-design): 0 Blocker, 10 Major, 5 Nit

### 🟡 Major
- **D-M1. No problem statement, goals or non-goals (L1-8, §1, §3).** The spec never says what business or user problem the registry solves, who reads it (investors, buyers, vendors, analysts) or how success is judged. Add "Problem and goals" with audience, business purpose and non-goals; without it nobody can judge §4's trade-offs.
- **D-M2. Only one alternative weighed (§4.1-4.4).** Expected alternatives: a statically generated directory instead of new session-less routes; extending `market_lists.investors()` with an alias table only instead of four tables and a public registry; keeping the Supabase site and changing only its data source; a small standalone service reading the registry. Give each decision a rejected alternative with a reason.
- **D-M3. No risks section; public exposure undercuts the paid tier (§3 item 2, L71-74).** Per-vendor pages needing a login is the paywall, not a gap: `market_report` (routes ~1456) serves anonymous readers a capped, blurred view, and the full dataset is sold by subscriber key. Vendor facts are stored per brand, not per market, so a free public vendor page on the new market gives away aisocnews's paid data for shared brands (Binalyze, Sekoia, future overlap). The spec also doesn't limit new no-session routes to `is_public` markets, though port 10004 serves the EV, Wiley and other markets too. Add a risks section; 404 every public route unless the market is `is_public`; define the free field set against the subscription tier; decide shared-brand handling; cover scraping and cache bypass (the nginx conf notes query-string floods get past the micro-cache).
- **D-M4. A public registry on the "bugfixing" tenant (DB `test`); blast radius not discussed (§4.1).** The working and bug-fixing instance would carry a second public, revenue-facing site; every deploy or restart hits aisocnews.com and cyberfuturists.com together. The new-tenant alternative is weighed on build cost only. Compare on operational risk and state the release discipline, or the trigger for splitting it out.
- **D-M5. Budget reasoning misreads the cap (L94-95).** `market_monitor._monthly_budget()` reads one env var applied per market, so each market gets the same ceiling; §9's 100 USD can't be configured. A second market raises the tenant's reachable paid spend from 150 to 300 USD a month on one Bright Data account. Policies are per brand but runs are recorded against one `market_id`, so which cap pays for shared-brand reads is undefined.
- **D-M6. Unbounded scope against a fixed budget (§4.3).** All of Europe plus UK, Switzerland, Ukraine, Balkans, Türkiye and Israel, every security product and service including MSSPs and training, could be hundreds or thousands of vendors. Only the 38 migrated are sized. Estimate vendor count, steady-state monthly cost per vendor, and the growth limit at the chosen budget.
- **D-M7. Scope rule contradicts the open questions and leaves common cases undecided (§4.3).** Israel decided and open; no rule for European-founded companies that moved HQ to the US, or European companies bought by non-European parents (Hornetsecurity is `acquired`); "Balkans" undefined; Russia and Belarus unaddressed. Use an explicit country list and rules for founding vs HQ and foreign-acquired vendors.
- **D-M8. The add script and audit don't read the scope criteria (L116-117).** `inclusion_criteria`/`exclusion_criteria` are free text shown on the report page; `market_add_vendor.py` never reads them and has no decline path. Add it to §3 as new work or drop the claim.
- **D-M9. Incumbents need product-level search names, and the flag is tenant-wide (L117-119).** The checklist says search an incumbent by product; "Ericsson", "Thales", "Rohde & Schwarz" would flood news and social search with defence and telecom coverage. `status: incumbent` runs `UPDATE bw_brands SET enabled = FALSE`, which switches Brand Watcher off for that brand on the whole tenant.
- **D-M10. Category scheme contradicts itself and has no source for migrated vendors (§4.4).** Four categories, fourth without sub-categories though the add script requires one; `vendordata` has no category field and nobody is named to assign them for the 38; single category is a poor fit for multi-product vendors (Acronis, WithSecure, Thales), unacknowledged.

### 🟢 Nit
1. **Update links have nowhere to go (§4.2).** About 34 of 38 migrated vendors have no contact on file; any submitter's email becomes the contact without proof it belongs to the company; one analyst reviewing every change is an unstated bottleneck.
2. **Public surface today is incomplete (L71-72).** Inquiry and subscribe pages, beacon, robots and llms files are also public; matters for trimming the copied nginx conf.
3. **Investor figures overstate today's code (L52-55).** `investors()` reads only `investors`, not `lead_investors`; 387 names is an upper bound including spelling variants.
4. **Brand reuse matches exact display name.** "SEKOIA.IO" would create a duplicate brand with paid reads twice; the add script queues `FIRST_READS` even for existing brands, so attaching Binalyze and Sekoia still costs about three paid reads each. Attach by brand id.
5. **Memory-note references (L98, L101)** cannot be followed; inline the facts.

Files cited by this reviewer: `scripts/market_add_vendor.py` (add 183-347, audit 413-478), `app/tasks/market_monitor.py` (143-147, 304-316), `app/services/entity_scheduler.py` (192), `app/services/market_lists.py` (1028-1147), `app/routes/market_monitor_routes.py` (1436-1477, 1734, 2549-2597, 4073), `alembic/versions/mm_007_market_scope.py`.

## Structural lens (egm-structural), lines 1-133: 2 Blocker, 6 Major, 6 Nit

Heading hierarchy is clean (no skipped levels, sequential numbering, well-formed tables).

### 🔴 Blocker
- **ST-B1. No Risks and mitigations section (whole file).** The feature-spec standard requires failure modes, security implications and limits with mitigations. Risks are only implied or scattered: second-market vocabulary bleed (L101), shared budget ceiling (L94-95), unauthenticated vendor input (4.2), spam on new public forms, public exposure of Crunchbase-derived investor links (only open question 3), the bearer-token update link (4.2, 7.2). Add `## Risks and mitigations` after §4 (risk, impact, mitigation, phase) and move the 4.1 gotchas into it.
- **ST-B2. Alternatives evaluated for only one of four decisions (§4, L83-132).** Only 4.1 names an alternative. 4.2 doesn't weigh keeping auth, magic links or the app's own accounts; 4.3 has no alternative scope (EU/EEA-only, HQ vs R&D); 4.4 doesn't compare reusing market 2's taxonomy. The bigger choice, a separate investor entity (§5.1) vs extending `bw_entity_*`, is not raised in §4 at all. 4.1's alternative is rejected on cost alone, then reopened as Q1. Give each decision an "Options considered / why rejected" block and add the investor-modelling decision.

### 🟡 Major
- **ST-M1. No explicit problem statement or goals and non-goals (L1-82).** Non-goals are scattered (landing page L7, no blog §9, no upload §7.1, no logins 4.2). Add Problem and Goals/Non-goals up front.
- **ST-M2. "Decisions" contradicts the open questions.** 4.3 settles Israel, Q2 reopens it; 4.1 is "recommended" and reopened as Q1; only 4.1 carries a status tag. Uniform Decided/Proposed/Open markers.
- **ST-M3. Category count wrong (4.4 L123, L131-132).** Three stated, four exist; the fourth has no sub-categories but every vendor needs one.
- **ST-M4. §3 "Five things" list incomplete (L67-81).** Missing admin views (§8), MCP tools (§11), request-table changes and `--from-request` (§5.2), update tokens (§5.3), nightly resolver (§5.1). List all, or add a cross-reference table to §§5-11 and the §12 phases.
- **ST-M5. Budget claim implies a per-market setting that doesn't exist (L94-95).** `app/tasks/market_monitor.py:143-147,303-316` sums spend per market but caps it with one process-wide env value (150). §9's 100 USD needs new code. Reword to "counted per market against one tenant-wide cap", or add a per-market override.
- **ST-M6. Unresolvable internal references (L98, L101).** `project_aisecurity_tenant` and `reference_second_market_on_a_tenant` are not repository files. Replace with paths or inline the facts.

### 🟢 Nit
1. Metadata block L3-8 renders as one paragraph in CommonMark; add breaks or a list.
2. §1 "worth keeping" (three items) vs §9, which also keeps the Hornetsecurity row, the PDF, blog links, images and login emails.
3. 6 profiles / 7 auth users: seventh unexplained; "used four times" undefined.
4. Public-surface description at L71-73 omits robots/llms files, beacon, short links, inquiry/subscribe pages; the catch-all is a 302.
5. Decision headings mix conclusions and topics; use one pattern.
6. Section cross-references are plain text; consider anchor links.

### Confirmed against code
`_normalize_investor` docstring asks for a reviewed alias table; `VendorRequest` has company, website, email, note; port 10004 and market 2 match nginx; `inclusion_criteria`/`exclusion_criteria` exist (`mm_007`); `lead_investors` is in funding snapshots; the five MCP tool names exist; `bw_entity_*` and `bw_vendor_identifiers` exist; `status: incumbent` is supported by the add script.

## Style lens (egm-style), lines 1-133: 0 Blocker, 7 Major, 13 Nit

### 🟡 Major
- **S-M1. §4 "Decisions" / §4.1 heading (L83-85).** Section is titled "Decisions" but 4.1 is "(recommended)" and §13 Q1 lists it as open. A skimmer takes the tenant choice as approved. Rename to "Proposed decisions" or tag each subsection Decided/Proposed (see §13 Qn).
- **S-M2. §4.3 L115.** Israel stated as "in"; §13 Q2 asks whether it is. "Headquartered in Europe" plus Israel and Türkiye is not a geographic rule. State a country list; mark Israel pending Q2.
- **S-M3. §4.4 L123 vs L131-132.** "Three top-level values", then a fourth ("Services and training") with no sub-categories, then "every vendor gets one category and one sub-category". Say four and give it sub-categories (e.g. MSSP, Training) or say it has none.
- **S-M4. §4.1 L97-98, L101.** `project_aisecurity_tenant` and `reference_second_market_on_a_tenant` are private note keys, not paths. Replace with repository paths or inline the facts.
- **S-M5. §4.1 L97-98.** "About a night of AI work plus a week of catch-up scripts" is not a unit. Use §12's units or the actual aisecurity figures.
- **S-M6. §4.2 L107.** "Accounts were used four times in a year" has no source; §1 gives account counts, not usage. Name the source (e.g. `last_sign_in_at` counts and date range).
- **S-M7. §4.1 L94.** One env var name is offered as proof of a per-market budget; "here" is unclear; §9 proposes 100 USD without saying where it is set. Say whether there is a per-market override and name the key.

### 🟢 Nit
1. "This tenant" used 5+ times before §4.1 names it; name it once early in §2.
2. L36 "does most of the vendor side already": delete "most of".
3. "Already" appears 7 times in §2; remove most.
4. §2 bullets mix bolded terms, bolded claims and process descriptions; use one form.
5. Undefined on first use: "Lovable-generated", "MCP", "market tick", "low-authority observation", "sized".
6. Informal idioms: "nothing to re-skin", "eating market 2's", "gotchas", "runs on its own", "goes live on its own".
7. §4.2 L109-110: "nothing a vendor types goes live on its own" repeats the previous clause.
8. §1 L30 "worth keeping" is a judgement with no criterion.
9. §1 L31-32 "The rest … is replaced": passive, and present tense conflicts with "nothing is built yet".
10. Mixed date formats (ISO, "3 Nov 2026", "23 Mar 2026"); use ISO.
11. §1 "6 / 7" profiles vs auth users not reconciled; "by Oliver" first name only.
12. §3 L71 "Only the single front page": "only" and "single" overlap.
13. Conversational headings and "we" in §1-§3.

Also noticed: "the Balkans" undefined (EU and/or non-EU); "US subsidiaries … under the parent" ambiguous.
