# Goldfish review: Cyberfuturists registry spec

**Target:** `docs/CYBERFUTURISTS_REGISTRY_SPEC.md`
**Date:** 2026-11-03
**Mode:** all five stages, run without stopping. Stage reports are in this folder.

## Verdict

The first draft did not pass. Every reviewer agreed with the overall plan: a new market on the
existing Market Monitor, the add script as the only way in, no vendor logins, and a copy of the
aisocnews nginx config. The draft over-built the investor tables, the update flow and the public
routes, and left the build sections too loose to implement.

The spec was revised along stage 8's lines, with the stage 9 code findings folded in. It has not
been re-reviewed since.

## What changed in the spec

| Area | Before | After |
|---|---|---|
| Investor data | four tables, round dates, contacts, a nightly resolver | three small tables; Crunchbase names resolved through aliases when read |
| Vendor corrections | emailed token links writing "pending" observations the database cannot store | the same submission form, reviewed in the same queue |
| Public pages | eight new routes that collided with an existing one | five `page=` values on the existing public route, plus `directory.json` |
| Form | asked for facts the paid reads already collect | asks only for what has somewhere to go |
| Budget | a per-market 100 USD that cannot be set | the existing tenant-wide 150 USD cap, stated plainly |
| Phases | phase 1 needed tables from phases 2 and 4 | one migration first; a test per phase |
| Existing brands | add step would overwrite Binalyze's and Sekoia's keywords and logo on market 2 | new `attach_only` option |
| Missing sections | no goals, risks or rejected options | added |

## Still open

1. Q1 to Q5 in section 13: tenant choice, Israel, which investor links to show, paths or a
   subdomain, and who receives submissions.
2. The field list for `directory.json` should be agreed with the landing-page builder before
   phase 4.
3. A second review pass on the revised spec, if wanted.

## Traceability

| Consolidated item | Raw findings |
|---|---|
| Investor model too big | Stage 5 majors 1-4; stage 8 major 2; comprehension M5, M6; IR-M1, M2; CD-M1 to M4 |
| Update flow can't work | Stage 5 major 5; stage 8 major 3; comprehension M7; IR-B1, M10; CD-B1 |
| Public routes | Stage 5 major 6; stage 8 majors 1, 5, 6; comprehension M9 to M11; IR-B5, M4 to M6; CD-B3, M10, M11 |
| Form and mapping | Stage 8 major 4; comprehension M8, M15; IR-B2, B8; CD-B2, M6 |
| Phase order | Comprehension B1; stage 8 major 8; IR-B3; CD-M12 |
| Budget | Comprehension M4; design D-M5; structural ST-M5; IR-M15; CD-M9 |
| Categories, scope, Israel, incumbents | Comprehension M2, M3; design D-M7, D-M9, D-M10; structural ST-M2, ST-M3 |
| Goals, risks, alternatives | Structural ST-B1, ST-B2, ST-M1; design D-M1 to D-M4 |
| Existing brands overwritten | IR-M11; CD-M7 |
| nginx | Comprehension M12, M13; IR-B6, M16; CD nits 1 to 3 |
| Admin API and queue | IR-B7; CD-M12 |
| Memory-note references and wording | All stages; style reports |

## Later change, 3 Nov 2026: master list, no collection

After this review, Oliver said the registry is a master list, not a market to collect for. The
spec was rewritten around a list-only market (`enabled = FALSE`, `list_only` adds, no paid reads).
Several findings above no longer apply: the budget items, the second-market search terms, the
incumbent search names, the Crunchbase alias reads in `market_lists`, and the use of
`market_vendor_html.render`. The rewrite has not been reviewed.

## Later change, 3 Nov 2026: international, with tags

The registry now lists vendors worldwide. It imports the vendors of aisocnews.com, aisecwire.com
and CTEM Europe as well as the old site, about 289 in all, and re-runs the import weekly. Each
vendor is classified with tags from a fixed vocabulary instead of one category. The Israel question
and the European scope rule no longer apply. This version has not been reviewed either.
