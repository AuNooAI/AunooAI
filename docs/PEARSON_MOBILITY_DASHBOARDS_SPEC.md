# Pearson mobility intelligence — dashboard specs for team discussion

**Date:** 2026-08-11
**Status:** Draft for discussion. Nothing in this document is built yet.
**Customer context:** Kátia Oliveira (Pearson) argues that the English-testing decline is driven by immigration policy, not by Duolingo. The opportunity she sees: non-English destinations (Germany first), city-level rather than country-level targeting, and mid-career professionals rather than students. Suggested contact: Dan Doyle, head of PTE at Pearson.

## What exists today (stood up 2026-08-11)

The pearson.aunoo.ai tenant is live again (port 10012, revived from the June clone, Bedrock-first). It carries:

- Six news topics: Immigration Policy (US/UK/AU/CA), Skilled Migration Opening (Germany & EU), Germany Labour Shortage (Cities & Sectors), Language Testing Market, Origin-Country Mobility Signals, International Student Flows.
- Brand watch: Pearson (primary, now including PTE product keywords) plus Duolingo, IDP Education (IELTS), and ETS (TOEFL). The Wiley-era brands are disabled.
- GeoHotSpots is enabled, so articles can already be pinned to named cities on a map.

That covers the narrative layer. The three specs below cover what news alone cannot answer.

---

## Spec A — Immigration Policy Tracker (per country)

### Problem
Policy changes are the leading indicator in Kátia's causal chain: policy → migration feasibility → test purchases. Today we collect immigration policy news as articles, but nothing turns them into a structured record of what changed, where, and in which direction.

### What we have
The `policy_tracker` module already does semantic classification of articles into policy actions, but its prompt and categories are hardcoded to the Trump Action Tracker methodology. It is disabled on the pearson tenant. The module registry, route wiring, and UI tab pattern are all reusable.

### Proposal
A country-scoped policy action tracker:

- **Classification** (LLM pass over articles from the two immigration topics): country; policy area (work visas, student visas, post-study routes, family reunification); lifecycle stage (proposed → passed → in force → struck down / reversed); direction (tightening ↔ loosening); affected groups (students, skilled workers, healthcare workers).
- **Storage**: new `policy_actions` table via Alembic (article URI, country, area, stage, direction, effective date, confidence). One row per detected action, deduplicated by (country, area, action identity), so ten articles about the same bill update one action rather than creating ten.
- **API**: list actions by country/direction/stage; a per-country "policy stance" rollup (net direction over trailing 12 months).
- **UI**: reuse the policy tracker tab pattern — a per-country timeline, and a world-map coloring destinations by direction. The per-country stance chip is also consumed by the corridor dashboard (Spec C).

### Model and cost
Classification on the cheap enrichment tier (current default routing, Bedrock Haiku / kimi-class). Volume is low — only articles matching the two immigration topics — so cost is negligible.

### Effort (AI)
1–2 days: prompt + schema + migration + endpoints ~1 day, UI adaptation of the existing tab ~half a day, validation pass on a few hundred articles ~half a day.

### Open questions for the team
1. Do we generalize the existing `policy_tracker` module in place (one module, configurable methodology) or fork a second module? In place is less code but touches the Wiley tenants' disabled module.
2. Which countries in v1? Proposal: US, UK, Australia, Canada (tightening side); Germany, Japan, South Korea (opening side).

---

## Spec B — City-level labour demand dashboard

### Problem
"Which specific cities have unmet labour demand, and at what seniority" is a quantitative question. News gives evidence and stories; it cannot give a ranked table of cities. Pearson tracks to country level today, so city level is the differentiated piece.

### What we have
- GeoHotSpots: LLM location extraction to named city with lat/long, and a hotspot map UI.
- The Germany Labour Shortage topic collecting shortage narratives.
- Nothing that ingests structured time series. This is the genuinely new engineering.

### Data sources (v1, all free)
1. **Bundesagentur für Arbeit Jobsuche API** — official German vacancy postings, filterable by city and occupation group. The backbone for Germany.
2. **Adzuna API** — job postings with city, category, and salary facets; covers DE plus UK/AU for contrast corridors. Free tier is rate-limited but sufficient for weekly snapshots.
3. **BA Engpassanalyse / EU shortage occupation lists** — quarterly official shortage-occupation ratings; slow-moving ground truth to calibrate against.

Commercial upgrade path (deferred decision): Lightcast/Textkernel for real seniority parsing and multi-country coverage.

### Seniority
Postings data carries seniority only implicitly. V1 derives a `seniority_band` (entry / mid-career / senior / lead) from title and description parsing ("berufserfahren", "3+ Jahre", "Senior", "Junior"). We report mid-career demand as "share of postings requiring 3+ years experience" and say so on the dashboard — an honest proxy, not a claim of ground truth. This directly addresses Kátia's mid-career thesis.

### Storage
Two tables via Alembic:
- `labor_demand_series`: source, city, occupation_code, seniority_band, metric (vacancy_count, median_salary, fill_time), value, period (week/quarter), collected_at.
- `labor_demand_cities`: city, region code, country, lat/long, population — the join key to the hotspot map.

### Ingestion
Not an ArticleCollector — a scheduled stats-ingest service following the `automated_ingest_service` pattern: weekly pull per source, upsert by (source, city, occupation, seniority, metric, period). Failures alert through the existing collector health check.

### UI
New module tab "Labour Demand" (registered in the module registry like GeoHotSpots):
- Germany map with city markers sized by vacancy count, colored by trend — same Leaflet pattern as the hotspot map.
- City × occupation table, sortable by mid-career share and growth.
- Click-through from a city to its news evidence: the GeoHotSpots articles for that city, joining the quantitative and narrative layers. That join is the demo moment — "Leipzig logistics vacancies up 40% quarter on quarter, and here are the local press stories explaining why."

### Effort (AI)
3–5 days: BA + Adzuna ingesters ~1.5 days, schema + API ~1 day, map/table UI ~1 day, seniority parsing + validation against the Engpassanalyse ~1 day.

### Open questions for the team
1. Germany-only v1, or Germany + one contrast country (UK) from the start?
2. Occupation granularity: BA Berufsgruppen (~150 groups) or a curated shortlist (~20 groups relevant to migration corridors)? Shortlist proposed.
3. Is weekly resolution enough? (Proposal: yes for sales targeting; daily adds cost and noise.)
4. Budget appetite for Lightcast if Pearson engagement gets serious.

---

## Spec C — Corridor dashboard

### Problem
Test demand forms along corridors: someone in Kerala deciding whether Frankfurt is feasible. Country-level views hide this. The corridor is the unit Pearson can act on — which test to push, in which origin market, for which destination.

### What we have
After Specs A and B: per-country policy stance, per-city demand series, plus the six news topics (including Origin-Country Mobility Signals, which collects the origin side). Nothing joins them.

### Proposal
- **Corridor definitions** table: origin country × destination (country, optionally city), plus the language test that benefits (PTE/IELTS/TOEFL for English routes; TestDaF/Goethe/telc for German routes). Seeded with ~10 corridors, editable.
- **Aggregation endpoint** per corridor, returning three components side by side:
  1. Policy: destination stance from Spec A (direction + latest actions).
  2. Demand: destination vacancy trend from Spec B (city-level where defined).
  3. Narrative: article volume and sentiment from the origin and destination topics over trailing 90 days.
- **UI**: corridor list ranked by movement, one row per corridor with the three components as small multiples; click opens the corridor detail (policy timeline, city map filtered to the destination, article feed filtered to the corridor's keywords).

Deliberately **no composite score in v1**. The three components stay visible and separate. We have been burned before by composite scores inflating on thin baselines (the brand risk score incident); a corridor "heat number" can come later, calibrated against something real (visa issuance statistics as the lagging check).

### Effort (AI)
2–3 days once A and B exist: definitions + aggregation ~1 day, UI ~1–1.5 days.

### Open questions for the team
1. Seed corridors. Proposal: India→Germany, Philippines→Germany (healthcare), Vietnam→Germany, India→UK, India→US, Nigeria→UK, Brazil→Portugal/Germany, India→Australia — mix of opening and tightening so the contrast shows.
2. Do corridors belong on the Pearson tenant only, or is this a general platform module? (It is generic — R&D flight tracking for Wiley is the same shape.)
3. Should visa issuance statistics (Destatis, UK Home Office quarterly) be added as a fourth, lagging component in v1 or v2? They are quarterly CSVs, cheap to ingest, and they are the calibration data for any future score.

---

## Suggested sequence

1. **Now (running):** tenant collects on the six topics for 4–6 weeks; German-language collection needs a validation pass (are the enrichment verdicts sane on German text?).
2. **Sprint 1:** Spec A (policy tracker) — smallest, reuses the most, immediately demo-able.
3. **Sprint 2:** Spec B (labour demand) — the differentiated piece and the long pole.
4. **Sprint 3:** Spec C (corridors) — the story that ties it together for Dan Doyle.

Total new engineering: roughly 6–10 AI-days spread over the collection window.
