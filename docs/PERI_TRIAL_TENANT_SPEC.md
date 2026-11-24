# PERI trial: tenant design

**Date:** 20 October 2026
**Status:** Design. Build status is at the end.
**Source of the brief:** `PERI Trial Research Brief.md` at the repo root. Ermir Shehaj approved the scope on 14 October 2026 (Gmail threads `1a13b66a766e2958` for scope and competitors, `1a13adf4796549d1` for the questions). The launch date and the first review date are not set.

## What the site has to do

PERI wants to know where demand for formwork, scaffolding and rental equipment is emerging, where Doka, MEVA and BrandSafway are strengthening their position, and which contractors and rental businesses may become customers or partners. Coverage is international.

The brief asks for three research tracks that share one source collection and one event register:

- **Q2, demand changes:** projects moving towards construction, and the negative signals too (postponed, cancelled, funding withdrawn).
- **Q5, competitor expansion:** Doka, MEVA and BrandSafway adding factories, branches, depots, yards or rental fleet, plus acquisitions. Upcoming projects they may supply and contract wins are in scope, and detecting their involvement early is the priority.
- **Q8, contractor and rental expansion:** any contractor, scaffolder or rental company entering a market or adding capacity. It does not have to be on a watchlist first.

The output is a short weekly brief grouped under Q2, Q5 and Q8, plus reviewed alerts for material developments. Each finding states the company, project, location, what changed, the dates, the source and what it establishes, its status (early indication, confirmed award, planned expansion, operating facility) and why it may matter to PERI, with analysis kept apart from fact.

Most of this is collection and analysis the platform already does. Three things are missing, and section 6 covers them: procurement collection (TED, Find a Tender), an event register that merges repeat coverage of one event, and the weekly brief.

## 1. Where to build it

Build a dedicated site, `peri.aunoo.ai`, by the same route as Jabra on 20 October (see `docs/JABRA_POV_TENANT_SPEC.md` section 1):

- `rsync` the bugfixing tree with the anchored excludes, copy its `.venv`, symlink `models` to shared-models.
- Database `peri` from a fresh `pg_dump --schema-only` of `test`, with both `alembic_version` rows, plus the reference rows: mediabias, keyword monitor settings and status, analysis versions, generic org profiles and the admin user.
- Port 10030. Ports up to 10029 and 10040 are bound.
- Bedrock-only model routing, copied from jabra. Kimi for the AI analysis step, nova-lite for the relevance check.
- `.env` from jabra's, with new site values and new signing keys. `ENABLED_MODULES=brand_watcher,market_monitor`, because the competitor watch in section 4 is a Market Monitor market. `MARKET_MONTHLY_BUDGET_USD=20`.
- Install `pypdf` in the site's `.venv`: bugfixing's venv, which the site copies, does not have it (it went into jabra's only; installed on peri 20 October). Copy `scripts/pov_add_document.py` from jabra, and change its focus terms to the PERI questions, for the PDF and primary-document route; Doka and MEVA publish customer magazines as PDFs.
- Org profile "PERI — formwork, scaffolding and rental" as the default. PERI SE, Weißenhorn, Germany, sells and rents formwork and scaffolding systems worldwide. Its planning questions are Q2, Q5 and Q8. Leave risk tolerance, decision style and the other judgement fields NULL.
- Credentials to `/var/tmp/peri_credentials.txt` (root only), with a forced password change on first login.

## 2. The collection: one topic, three track labels

Articles carry one topic, so the tracks are tags, as on Jabra:

- **One topic,** `PERI — Construction Demand and Competitor Expansion`, with `include_press_releases: true`, because company releases are evidence here.
- **Track tags** in `articles.tags`: `trk:q2`, `trk:q5`, `trk:q8`. Keyword-collected items take them from the group that matched (`keyword_article_matches.group_id`). Feed items get them from one Jev labelling pass with three yes/no questions, adapted from `jabra_ws_labels.py`. An article can carry more than one.
- **Repeat coverage** is labelled at insert by `story_identity.py` (`duplicate_of`). The event register in section 6 does the merging that matters for the brief.

### Allowed categories

Competitor factory and production capacity · Competitor branches, depots and yards · Competitor rental fleet and partnerships · Competitor acquisitions · Competitor project supply and contract wins · Contractor market entry and expansion · Rental and scaffolding business expansion · Project funding and approval · Procurement and tenders · Contract awards · Construction start and mobilisation · Project delays, cancellations and funding withdrawals · Market statistics and outlooks.

Future signals, sentiment, time to impact and driver types use bugfixing's standard lists.

## 3. Keyword groups

NewsFirehose is English only, takes at most eight OR terms per query, and treats a multi-word term as AND of its words. TheNewsAPI is the only collector with German, Spanish and French press, and its 100 requests a day are shared with the paying sites, so it runs on the non-English groups only, every 24 hours. Search back 90 days on the first run for the baseline the brief asks for, then 30.

| Group | Track | Providers, cadence | Seed terms |
|---|---|---|---|
| P1 Competitors, EN | q5 | firehose, 12h | Doka formwork; MEVA formwork; BrandSafway; Hünnebeck; Huennebeck; AT-PAC scaffolding; Aluma Systems; SGB scaffolding; "Brand Access Solutions"; "Brand Energy & Infrastructure Services"; Lyndon SGB |
| P1-DE | q5 | thenewsapi `de`, 24h | Doka Schalung; MEVA Schalung; Hünnebeck Gerüst; BrandSafway |
| P2 Competitor events, EN | q5 | firehose, 12h | Doka new branch; Doka acquisition; Doka factory; MEVA subsidiary; MEVA new branch; BrandSafway acquisition; BrandSafway new location; BrandSafway contract |
| P3 Demand milestones, EN | q2 | firehose, 12h | bridge construction contract awarded; tunnel contract awarded; metro line contract awarded; dam construction contract; notice to proceed construction; groundbreaking high-rise tower; infrastructure project cancelled; construction project postponed; funding withdrawn infrastructure |
| P3-DE | q2 | thenewsapi `de`, 24h | Spatenstich Brücke; Spatenstich Hochhaus; Tunnelbau Auftrag; Brückenbau Auftrag vergeben; Bauprojekt gestoppt |
| P3-ES | q2 | thenewsapi `es`, 24h | adjudicación construcción puente; licitación túnel; inicio de obras metro |
| P3-FR | q2 | thenewsapi `fr`, 24h | attribution marché viaduc; lancement travaux tunnel; premier coup de pioche tour |
| P4 Contractors and rental, EN | q8 | firehose, 12h | Sunbelt Rentals; Herc Rentals; Acrow (reworked 20 Oct, see below) |

Layher is no longer a watched competitor. It stays in P4 only where it appears as evidence of a rental business expanding, as the brief says.

These are seeds. Check them against the first pass, as Jabra's were: there, the judge's reading of the topic description mattered more than the threshold. Start the threshold at 0.3 and write the topic description as the list of story kinds that count, not as "formwork demand", so that a bridge award with no formwork mention still scores.

## 4. Competitor newsrooms and LinkedIn: a Market Monitor market

The brief's first source rows are the competitors' own newsrooms. Few of them are likely to have RSS. The Market Monitor already watches vendor pages (`vendor_web`, with discovery) and LinkedIn company posts, which is where branch and depot openings are often announced first. Jabra uses it the same way (`/var/tmp/jabra_market_setup.py`).

- Market "Formwork and Scaffolding", private, budget $20 a month, foresight on the PERI profile, no chart post.
- Vendors, each needing a verified LinkedIn page: Doka, AT-PAC, MEVA, BrandSafway, Hünnebeck, SGB, Aluma Systems. Brand Access Solutions and Brand Energy & Infrastructure Services are added if their pages verify.
- Sources: `vendor_web` and discovery on; LinkedIn posts and profile on; jobs off (recruitment may prompt investigation but cannot be presented as expansion, and it costs reads); Crunchbase off.
- `context_terms` and `exclude_terms` set before the first tick. Context: formwork, scaffolding, shoring, rental, depot, branch, construction, contractor, Schalung, Gerüst. Exclude: "Doka" outside construction (the name is also a Japanese word and a Slovak surname), MEVA outside formwork.

## 5. Feeds and procurement

**RSS.** Test each with `POST /api/rss-feeds/test-url` before registering; do not assume a feed exists. Candidates: Doka press, MEVA news (en-gb and de-de), BrandSafway media, VINCI Construction newsroom, L&T media, United Rentals releases, Boels news, International Rental News, Scaffmag, MEED (subscription). Threshold 0 on the competitor newsrooms, normal on the trade press. The source register records each result.

**Procurement (new, E1).** TED and Find a Tender both answered without a key on 20 October; a TED full-text search for "Doka" returned a Polish road notice from July 2026. SAM.gov needs an API key, which we do not hold yet. The World Bank, ADB, India CPPP, Saudi Etimad and Chile Mercado Público are second-wave.

## 6. What has to be built

**E1. Procurement collection.** TED is built (`scripts/peri_ted_collector.py` in the peri tree, 20 October), and so is Find a Tender (`scripts/peri_fts_collector.py`, same day; see below). The TED collector runs three saved searches and stores each kept notice as an article on the topic, with the notice's English detail page as its URL, tags `src:procurement`, `src:ted`, the stage (`ted:prior`, `ted:tender`, `ted:award`) and the track. It is PERI-only, because features go to the site that asked.

- **S1, competitor named (Q5):** a watched competitor is a winner or tenderer, or is named in the notice.
- **S2, scaffolding awards (Q8):** award notices under CPV 45262100/110/120 and 44212310/317. There is no CPV code for formwork, which public buyers purchase inside concrete and civil works.
- **S3, large civil works (Q2):** prior information, tender and award notices for bridges, tunnels, dams, rail, roads, power plants, harbours and industrial buildings, worth EUR 50m or more.

What testing showed:

- **TED's name search is fuzzy.** A full-text search for "Doka" returned 807 notices in three months, and none of the samples were about Doka. "Doka" also matches the Croatian firm DOK-ING, and "MEVA" matches MEVA-TEC. In German vehicle tenders "DoKa" means a double cab (*Doppelkabine*). The collector therefore keeps a notice only when its own whole-word pattern matches, and Doka counts only next to a formwork or scaffolding word and never in a vehicle tender. That rule keeps 1 of 798 name matches over 90 days. The risk is that a Doka win written up without any trade word is missed.
- **The CPV filter is loose too,** so S2 and S3 recheck the notice's own CPV codes against a prefix list.
- **Values are in the buyer's currency.** 25m forints is about EUR 62,000. S3 queries with a raw floor of 40m and converts to euros with a fixed rate table, which is approximate near the floor.
- **Volume over 90 days:** S1 1, S2 171, S3 207, so about four notices a day.
- **S2 reads each notice's lots (20 Oct).** TED gives a notice the scaffolding code when any one lot is scaffolding, so the first 90-day run kept 171 notices and counted 704 "winners", most of them lift, electrical and tiling firms on multi-lot French housing jobs. S2 now downloads each candidate's eForms XML and follows lot → lot result → winning tender → tendering party → organisation. A notice is kept only when a scaffolding lot (lot CPV starting 452621 or 4421231, or a scaffolding word in the lot title) has a winner TED marks `selec-w`. The stored text lists only those winners, with town, NUTS region, lot title and lot amount, and labels the notice value "Total value of the notice". On the 171 held notices this kept 123 (93 distinct scaffolding winners) and rejected 48, tagged `ted:s2-no-scaffolding-lot`: 42 with no scaffolding lot and 4 closed without a winner (`clos-nw`). One-off script: `/var/tmp/peri_q8/s2_restate.py`. Both TED calls retry on HTTP 429.
- **P3 and P4 reworked (20 Oct).** P3 lost "data center construction begins": it filled Q2 with opinion pieces and local debate about data centres. P4's thirteen phrase terms matched 3,866 articles in the first run, 63 were approved and Jev found none of them to be Q8. The firehose is general news (NewsData) and carries almost no rental or scaffolding trade press. Its English stemming turns "scaffolding" into "scaffold", which matches biomedical research, and multi-word terms only AND their stems, so "construction firm enters market" returns university course pages. Measured over 90 days, only distinctive company names returned company news: Sunbelt Rentals (45), Herc Rentals (24), Acrow (17). Loxam, Kiloutou, Cramo, Altrad, ULMA and Layher returned nothing usable; United Rentals and Coates Hire match ordinary words. TheNewsAPI phrase queries did no better. P4 is now those three names, and Q8 news comes from two trade feeds added the same day: Vertikal.net (access, crane and equipment rental) and Construction News (UK contractors). Contractor newsrooms (L&T, Skanska, Strabag, Webuild, Hochtief, Porr, Implenia) and rental newsrooms (Altrad, Layher, Loxam, Kiloutou) have no working feed; they would need the market page watcher.
- **Relevance cut-off for Jev lowered to 0.6 (20 Oct, peri .env only).** The trade feeds were almost all rejected: Construction Enquirer 0 of 10, NCE 0 of 10, ENR 2 of 30, GCR 3 of 24, and all 35 first items from Vertikal.net and Construction News. The AI relevance check gave them 0.1–0.2. The PERI topic uses the shared strict theme-auditor prompt (`hybrid_relevance_service._compute_llm_score`), whose materiality rule marks 'purely local or single-institution items' down to 0.1–0.3, and single-firm and single-project news is what PERI wants. The shared prompt is unchanged. Instead `TYPESAFE_DECIDE_RELEVANCE_MIN=0.6` lets Jev's accept tier (already on) approve an article at on-topic 0.6 before the AI check runs. Of 15,040 rejected articles, 410 have Jev 0.6 or more; a sample was mostly real Q2/Q8 news. Jev's track questions still decide Q2/Q5/Q8. The 410 were re-run the same day (`/var/tmp/peri_q8/rerun_jev06.py`, relevance passed, prior tags restored): 410 saved, 0 errors; 66 TED notices kept their tags. After Jev labelled them: 1,430 approved, Q2 869, Q5 39, Q8 140, none 524. New non-TED Q8 items include VINCI's US tunnelling and Canadian acquisitions, Cardinal's $358m Florida deal, Gamuda's Australian contracts and Accès Industrie buying Gyger Nacelles.
- **P4 result after rework:** 85 articles (Sunbelt 44, Herc 24, Acrow 17), 8 approved. Most name hits are investor news, which the topic excludes; Sunbelt's capex raise (fleet investment, Q8) was rejected at Jev 0.12.
- **Keyword groups no longer set track tags (20 Oct).** `GROUP_LABELS` in `peri_track_labels.py` is empty. Of the P3 articles Jev had judged, it found 92 Q2 and 103 not; of P4's, none Q8. One-off `/var/tmp/peri_q8/reconcile_tracks.py` set every non-TED, non-page-watcher article's tracks to Jev's answers: 96 Q2 tags removed. After it: Q2 552, Q5 39, Q8 127 (123 of them TED scaffolding awards), none 428, of 1,012 approved.
- **Winner town and region** come from the XML (or the search fields `winner-city`, `winner-country-sub`). Q8's first five events (EV028–EV032) came from comparing a scaffolder's home NUTS region with where it wins work.
- **Competitor appointments are rare in public procurement,** because contractors buy formwork, not public buyers. The one real hit is Hünnebeck Romania, which won scaffolding erection and dismantling framework awards in April 2025 and February 2026. TED's main value is Q2 (large projects at the tender and award stages) and Q8 (who wins scaffolding work).

**E2. Event register: built 20 October** as `scripts/peri_events.py` in the peri tree. Commands: `add`, `attach` (a source, from an article uri or a URL), `status` (a status change, with history), `sync`, `check`, `list` and `candidates` (approved articles not yet in any event). Every command that writes runs the check first and writes nothing if it fails. The tool computes two fields from the evidence instead of taking them as typed. The publication date is the earliest source date. The detection time is AuNoo's first collection of any linked article, or `not collected` when the event came from outside the corpus, which counts as a miss in the review. On top of the rules below, the check fails:

- a status that no source establishes (`prompted_by` signals can justify `early indication` and nothing more);
- a `confirmed` supplier with no company, project-owner, contractor, procurement or planning source (press reporting makes it `reported`);
- a Q5 event with no watched competitor;
- a capacity event that does not say whether it adds capacity or relocates it;
- a non-English passage with no translation;
- two events with the same company, project, type and country, which should be merged.

The first event, EV001, is the CFR rail award. It shows why the status rules matter: the award is conditional, and the contract is signed only once funding is secured, which CFR expects to take up to 12 months.

The original design for this item: `data/peri_trial/events.json` with a validator, on the Jabra pattern of JSON files rather than tables, to avoid a PERI-only Alembic head. One record per real-world event with the fields the brief lists: company, project, location, customer or contractor, event date, publication date, AuNoo detection time, original source, supporting passage (original language plus English), status, competitor relationship, PERI relevance, and the article uris that report it. Project status and supplier involvement are separate fields. A supplier field is `unknown` until a source names the supplier, and recruitment, photographs or a nearby depot can set `prompted_by` but never set supplier or status. The validator fails a record with no source URL or dates, a blank field that should read `unknown`, or a status the evidence does not support. Each record carries `historical: true` if it was found by the 90-day backfill.

**E3. Track labels: built 20 October** as `scripts/peri_track_labels.py` in the peri tree, root cron every six hours at :40. Labels come from three places, and the script combines them: the keyword group that matched, tags the collectors set (TED, the page watcher), and one Jev call per article with three yes/no questions. Jev judges every article once, not only those no group matched, because a competitor's contract win is Q5 and also Q2. Jev's answers are kept in `data/peri_trial/track_labels.json`, and each run re-applies them, because re-analysis rewrites `tags`. An article placed in no track is tagged `trk:none`.

First run (279 approved articles): Q2 218, Q5 48, Q8 35, none 83. Most of the 83 are competitor product pages and brochures. A sample of 16 had one error, AT-PAC's charity partnership with Habitat for Humanity counted as Q5, so the Q5 question now says commercial or rental partnerships only. A collector must not set a track tag without judging the article: the 97 re-run page-watcher articles were all tagged Q5 at first, and 66 of those tags were removed.

**E4. Weekly brief: built 20 October.** `app/services/peri_brief.py` builds the content and `app/services/peri_brief_html.py` lays it out. `scripts/peri_brief_render.py [--week-ending D]` writes `data/peri_trial/out/peri_brief_<date>.html`. Root cron renders it on Mondays at 07:15 and sends it nowhere. Every finding comes from the event register, never straight from articles. The page shows:

- the register check's result, at the top;
- reviewed alerts (this week's high-relevance events);
- one section per question, showing events that are new or changed status in the week, newest change first, each with its facts, sources, passages and translations, and AuNoo's analysis in a separate column;
- each event's detection timing, with backfill finds labelled as saying nothing about speed;
- the other open events;
- a coverage section for the trial review: articles collected and approved, TED and page-watcher counts, live versus historical events, the median detection delay, and events AuNoo did not collect.

Each track also states how many approved articles in the week are not yet reviewed into the register. The first render, for the week to 20 October, had one finding (EV001), with 167 Q2, 43 Q5 and 68 Q8 articles waiting for review.

The original design for this item: A service builds the view model from `events.json` and the database; a script lays it out on the shared report frame (`html_report_common.html_document`, which carries the EU AI Act disclosure). Grouped under Q2, Q5 and Q8, newest status first, with detection delay shown as AuNoo detection time against the earliest verified public source. That number is the trial's main measure.

**E5. Doka newsroom: built 20 October** as `scripts/peri_doka_newsroom.py` in the peri tree, root cron daily at 06:30. Until then the site held no Doka release at all. Doka has no feed (the "RSS feed" link in its menu points to the home page), and its list pages are drawn by JavaScript, so neither the RSS monitor nor the market page watcher saw anything. The script:

- fetches the press list and the news list rendered, through Bright Data's page fetch (two paid calls a day on the shared ledger);
- parses each entry's title, `DD.MM.YYYY` date and link;
- reads each new release page directly, since those pages are plain HTML, cutting off the site menu at the release title;
- stores each release through `pov_add_document.py` with the tag `src:doka-newsroom`.

It exits 1 if a list parses empty, so a change to Doka's page shows in the log. Doka's "All news" page did not render (Bright Data returned its template placeholders), and DokaXpress sits in an Issuu viewer, so neither is collected. The first run stored ten 2026 releases. Five of them named projects Doka supplies (EV023–EV027): the Central Business Tower in Frankfurt for ZÜBLIN, Flyover ES-26 on Poland's S19, the Vienna U2xU5 metro for STRABAG and PORR, the Neusiedl drinking-water reservoir, and the Storstrøm Bridge for Itinera.

### Find a Tender (UK)

`scripts/peri_fts_collector.py` in the peri tree, built 20 October. UK buyers have published on Find a Tender since Brexit, not TED. FTS has no search: its OCDS endpoint (`/api/1.0/ocdsReleasePackages`, no key) returns every release updated in a window, about 470 a weekday, so the script reads the whole window and applies the TED searches itself with TED's patterns, CPV prefixes and EUR 50m floor. It runs daily at 06:20 from root's crontab, logging to `/var/log/peri_fts.log`; the last window end is kept in `data/peri_trial/fts_state.json`, and each run re-reads the last 3 days.

- **F1, competitor named (Q5):** TED's S1 patterns. None in 90 days, as expected; see the note on competitor appointments above.
- **F2, scaffolding awards (Q8):** an award whose scaffolding lot has a winner, written with the winner's town and ITL region. Award notices list lots with no title and no codes, so such a lot is read by the notice's title and codes; the first version, which read only lot fields, kept 2 awards in 90 days instead of 21. Descriptions are not read (a roof-repair award mentioned scaffolding there), and titles naming a licence, monitor or audit are dropped (a Network Rail oversailing licence, a radiation "scaffold monitor", inspection audits).
- **F3, large civil works (Q2):** planning, tender, award and cancellation notices with a civil CPV code, EUR 50m or more, where at least half the notice's codes are works codes. Procurement Act notices have no main code and list dozens, so one civil code proved little: of 17 notices that passed on code and value alone, 10 were bus shelters, train signalling kits, EV charging, road barriers and compliance services. The half-works rule kept the 7 construction frameworks.
- **Rate limit:** 12 requests, then HTTP 429 with a 2-minute wait. Pages are fetched 5.5 s apart. The 90-day pull (30,082 releases, 301 pages) took about 40 minutes.
- **First run (90 days to 20 Oct, tagged `backfill`):** 28 stored, 21 F2 and 7 F3. All 21 F2 awards passed; 5 of the 7 F3 notices failed the topic's normal relevance check, as TED's large-works notices can: CM 3548 (water tunnelling, EUR 3.5bn), Fusion21 (building framework, EUR 878m), a rail permanent-way framework, a recycling plant and an electrical framework. The two kept are an EUR 8.7bn energy civils and buildings framework and a EUR 292m transport framework. Release pull: `/var/tmp/peri_q8/fts_90d.json`.
- **Values and lot titles (20 Oct review).** Procurement Act notices often give only `amountGross`; the collector now reads it, which added one F3 notice (EUR 526m, rejected by relevance) and the EEM framework's GBP 207m ceiling. A framework award states one value for all its winners, so the stored text says "award value shared by N winners". Award notices carry no lot titles; the titles are in the procedure's earlier tender notice, which `/api/1.0/ocdsRecordPackages/{ocid}` returns. Since 20 Oct the collector fetches that record for every award with more than one untitled lot (about 8 a weekday, 720 in the 90 days) and copies the lot titles and items across (`fill_lot_titles`; `--no-lot-titles` skips it). A lot now counts as scaffolding by its own title or codes; only when no lot does, and the notice title or codes do, do all lots count.
- **Q8 review of the 21 awards (20 Oct):** one event, EV074, EEM's scaffolding framework, whose national lot went only to three firms from outside the Midlands. The rest are local scaffolders on local housing repairs, two single jobs 150–200 km from the winner's base (Leeds, Swindon), and three awards where scaffolding is a side item (a roofer, a decorator, fuel-tank cleaning). None names a competitor or a system supplier.
- **Lot-title back-run (20 Oct):** 720 multi-lot awards looked up, 713 filled, 7 failed (FTS 502s and empty replies). F2 rose from 21 to 25 awards and F3 from 8 to 10. The first pass let in Hull's window-replacement award, because its procedure had a scaffolding lot awarded elsewhere; the notice-wide fallback now applies only when lots are unnamed. New scaffolding lots: Merthyr Tydfil Housing Association (five South Wales firms), Hull City Council re-roofs (Tilson Scaffolding, Snug Services), Great Places Housing Group (a fire and security firm, Security and Fire Experts of Bury, won the scaffolding lot, estimate GBP 674,000). None made the register: all are local firms on local housing work. New F3: National Framework for Major Works 2026 (EUR 1.5bn, approved) and National Framework for Developer Led Schemes (EUR 19bn, rejected by relevance).
- **Framework values and the Q2 review (21 Oct):** a multi-lot award notice gives one value per lot and none for the notice, and the collector reported the largest lot as the notice total. Major Works showed GBP 1.3bn against GBP 5.0bn across its five lots. The stored text now lists each lot's value and their sum, marked as ceilings rather than committed work; the 35 stored texts were rewritten and 5 changed. The keep rule still uses the largest value. Review: EV076, Major Works (Q2, low), kept for its list of 56 contractors, 15 of them on the GBP 30m+ lots. Developer Led Schemes stays out: its building lots went to developers and its other lots to consultants and lawyers, and it names no works.

### E6. Trial tab in the app and over MCP (asked 22 October)

The register and the brief existed only as files, so nobody could see them in the app. E6 follows the Jabra PoV pattern (docs/JABRA_POV_TENANT_SPEC.md, "In the app and over MCP"). It is PERI-only, because features go to the site that asked.

- **Module** `peri_trial` in `app/core/modules.py`, with routes in `app/routes/peri_trial_routes.py` under `/api/peri-trial` and tab id `peri_trial`. It is switched on only on peri (`ENABLED_MODULES`), and there is no background task: the view is built on request.
- **View model:** `app/services/peri_trial_pack.py`. It reuses the brief's `_finding()` for each event, so the tab and the brief cannot disagree. It holds:
  - every event, with its tracks, status, supplier, sources and quoted passages, analysis, relevance, and whether it was found live or by the back-run;
  - the register check's problems;
  - detection timing over the live events only;
  - the run state of each daily job: TED and Find a Tender from their state files, and the Doka newsroom and track labeller from the last lines of their logs, with any warning;
  - the stored procurement notices (TED and Find a Tender): stage, the search that kept each one, relevance outcome, and the event it is in, if any;
  - article counts by track, and how many approved articles per track are in no event yet.
- **Routes,** each behind `verify_session_api`:
  - `GET /pack`: the view model as JSON.
  - `GET /articles?track=q2|q5|q8|none`: approved articles with a whole `trk:` tag, newest first, paged.
  - `GET /brief.html?week_ending=`: the weekly brief for that week, which defaults to today, as a download.
- **Explore tab "PERI Trial":** in `ui-next/src/explore/tabs/peri/`, with `ui/src/services/periTrialApi.ts`. Sub-tabs:
  - Overview: counts, the register check, detection timing, and the collection jobs' last runs.
  - Events: a filter by track, live or back-run, and status, with each event showing its sources and passages.
  - Procurement: the stored notices.
  - Articles: by track.
  - How it works: the register's rules, written for a reader.
  - The header has Refresh and Download brief.
- **MCP:** `app/mcp_access/peri_trial_tools.py` has five tools, registered in `tools.py`. Each refuses to run where the module is off.
  - `get_peri_overview` returns counts, the check result, timing and job state.
  - `list_peri_events` filters by track, status, live or back-run, and relevance.
  - `get_peri_event` returns one event by id.
  - `list_peri_notices` lists the stored procurement notices.
  - `list_peri_articles` lists approved articles by track.

  Each tool's `display` text carries the register's rules:
  - project status and supplier involvement are separate, and an unknown supplier stays unknown;
  - what a source says stays apart from AuNoo's analysis;
  - back-run events say nothing about detection delay;
  - a procurement notice does not show that work has started;
  - a framework's value is a ceiling, not committed work.
- **Tests:** `tests/test_mcp_peri_trial_tools.py`.

### Register expansion and miss check (22 October)

The register went from 78 to 190 events. Six agents drafted the work, and nothing was added until its quoted passages were re-read against the stored text or the live page and the register check passed. Working files are in `/var/tmp/peri_review/`: `verify.py` checks passages and `merge.py` dry-runs and applies.

- **Supplier lookup:** we searched the 45 events with an unknown supplier and named none. Most of those projects are at tender or award stage, before a supplier is public. The searches turned up one status change: Tenerife South's terminal tender drew no bids, so EV047 is now postponed.
- **Backlog review:**
  - Q2 procurement: 253 procedures gave 27 events and 4 source updates.
  - Q2 news: 545 articles gave 38 events and 5 updates.
  - Q5: 23 articles gave 3 events, all about AT-PAC's moves in 2025, including its entry into Germany (EV079).
  - Q8: 83 flagged scaffolding awards gave no event, because none showed a winner expanding.
- **Miss check, Germany and Poland, 22 Sep to 22 Oct:** the sweep found 53 qualifying events, and AuNoo had caught 4 of them.
  - AuNoo never collected 46. Three of those are left out of the register as unverifiable (Eurailpress, behind a paywall), and two failed the bar. The other 41 are in the register as `not collected`.
  - AuNoo collected and approved 1 but never put it in the register.
  - AuNoo held 2 under another topic and never judged them.
  - Not one was rejected by the relevance check, so the gap is in collection: German and Polish trade press and owners' press releases are not read. The PERI topic holds 64 articles from .de sites and no Polish news; for Poland it sees only TED.
- **Brand-watch topics:** the market page stores the competitors' LinkedIn posts under seven "<vendor> - Brand Watch" topics, 33 posts in all, which the PERI topic never reads. Three became events, including Hünnebeck's formwork carriages on the A281 Weser tunnel (EV188), and one became an extra source for EV019. They count as `not collected` with a `found_by` note.
- **What the register holds now:** 44 events not collected, 5 found live, and 19 with a confirmed supplier.

### Closing the two collection gaps (22 October)

- **Competitors' own posts:** the new script `scripts/peri_brandwatch_bridge.py` copies each new post from the seven Brand Watch topics into the PERI topic. Root cron runs it every six hours at :25, before the track labeller at :40.
  - The copy is stored under the post's address plus `?peri=1`, because `canonical_url` strips a `#fragment` and the copy would collide with the original.
  - The original stays where Brand Watcher expects it.
  - Copies get the normal relevance check and the tags `src:brand-watch` and `bw:<brand>`.
  - First run: 33 posts, of which 14 passed the check and 19 failed (sponsorships, greetings, product videos); the labeller put 6 in Q5.
  - Log: `/var/log/peri_brandwatch_bridge.log`.
- **German and Polish press:** nine RSS feeds, ids 16 to 24.
  - German: ABZ, Entwicklungsstadt, DataCenter-Insider, HOCHTIEF press releases and THIS.
  - Polish: Inżynieria.com, Rynek Kolejowy, Rynek Infrastruktury and WNP.PL's construction section.
  - Feeds that show only their last 10 to 15 items are polled every 2 hours.
  - The relevance check is off (threshold 0) for the seven construction-only feeds. On the first poll it had dropped German project news, such as the Brenner Base Tunnel overrun and the 030BLN tower, at scores of 0.1 to 0.2. The 24 ABZ and Entwicklungsstadt items it had rejected were re-run with the check off.
  - DataCenter-Insider and HOCHTIEF keep threshold 30, because they carry mostly IT and group news.
  - No feed exists for Deutsche Bahn, Autobahn GmbH, DEGES, PKP PLK, GDDKiA, Eurobuild or Builder.
- **Polish keyword groups on TheNewsAPI:** "PERI P3 Demand milestones PL" has 8 terms and "PERI P1 Competitors PL" has 4. Four terms were added to the German milestone group. TheNewsAPI now takes about 36 calls a day, against the collector's cap of 100.

## 7. Trial evaluation

For the two-week trial, the review with Ermir covers: which findings were useful or already known, detection delay from the earliest verified public source, whether supplier involvement was found before later publicity, and missed events, duplicates and gaps by country, language and source type. The event register holds what is needed to answer each of these.

## Open items

- Launch and first review dates.
- A SAM.gov API key, if US federal procurement is wanted in the first two weeks.
- MEED access depends on PERI's or our subscription.
