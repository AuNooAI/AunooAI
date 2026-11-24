# Dalet trial: tenant design

**Date:** 22 October 2026
**Status:** Design. Build status is at the end.
**Source of the brief:** Juan Miguel Hernández's requirements email of 15 October 2026 (Gmail thread `1a0d81aa868bb3e9`), Oliver's reply the same day, and the files Juan sent by WeTransfer on 16 October, now in `dalet/` at the repo root: the trial plan (`Dalet PoV (1).docx`), the battlecard reference deck, the Solution Suites one-pager and the source sheet. Trial start Monday 26 October 2026, three months. Oliver is the contact; Lamine and Alvaro are copied.

## What the site has to do

Dalet wants a battlecard agent in their own Claude, fed by AuNoo's MCP, that tracks nine competitors and Dalet itself for launches, funding, hiring, partnerships, pricing changes, executive moves, awards and event announcements, filtered for relevance, and that can later take a customer watchlist. Seven topics frame the market: MAM, PAM, NRCS, NPS, agentic AI in media workflows, content provenance and C2PA, and MCP and open standards in newsroom and media technology.

Most of this is what the Market Monitor and Brand Watcher already do: vendor newsrooms and LinkedIn posts (launches, partnerships, executive moves, awards, events), Crunchbase (funding), LinkedIn jobs (hiring), and news and social collection on the brands and the topics. Pricing changes have no collector; they come from vendor pages and press, and the battlecard says when a price claim has no source.

Four things are specific to this trial, and section 6 covers them: the source coverage answer Juan asked for, a relevance labelling loop they can run themselves, the MCP connection into Dalet's Claude, and the battlecard recipe.

## 1. Where to build it

Dedicated site `dalet.aunoo.ai`, built by the PERI route of 20 October (`docs/PERI_TRIAL_TENANT_SPEC.md` section 1):

- `rsync` of the bugfixing tree with the anchored excludes, bugfixing's `.venv` copied, `models` symlinked to shared-models, `pypdf` installed in the venv, `scripts/pov_add_document.py` copied from peri for PDFs and primary documents (the battlecard deck and one-pager are the first two).
- Database `dalet` from a fresh `pg_dump --schema-only` of `test` plus the reference rows (mediabias, keyword monitor settings and status, analysis versions, generic org profiles, admin user). `test` now carries `alembic_version` rows `ev_002_date_basis` and `mm_038`; copy both. The code's heads are `ev_010` and `mm_038`, so the Wiley extraction migrations stay unapplied, as on bugfixing.
- Port 10031. Ports to 10030 and 10040 are bound.
- Bedrock-only routing, `litellm_config.yaml` copied from peri. Kimi for the AI analysis step, nova-lite for the relevance check, nothing per article on a Sonnet-class model.
- `.env` from peri's with site values and new signing keys. `ENABLED_MODULES=brand_watcher,market_monitor`. `MARKET_MONTHLY_BUDGET_USD=40`: ten vendors with jobs and Crunchbase on. `TYPESAFE_DECIDE_RELEVANCE_MIN=0.6` stays, because single-vendor trade-press news is exactly what the shared theme-auditor prompt marks down (PERI, 20 October). Report branding: Aunoo, "MEDIA TECHNOLOGY COMPETITIVE INTELLIGENCE", sector "media asset management and newsroom systems". `WILEY_CANDIDATE_SCAN_ENABLED=false` (added 22 October): the weekly Wiley candidate scan has no profile on this tenant and only logged an error.
- Org profile "Dalet — media asset management and newsroom systems" as the default: Dalet, Paris, makes media asset management (Dalet Flex), newsroom and news production (Dalet Pyramid) and media-native AI (Dalia, Dalet AI Services) for broadcasters, media companies and, since 2026, business teams (Solution Suites). Its planning questions are the battlecard questions. Judgement fields NULL.
- Credentials to `/var/tmp/dalet_credentials.txt`, forced password change on first login. Added to the collector health check list.

## 2. Brands and the market

Ten brands, one of them Dalet. Each is a Brand Watcher brand (news, social, perception, alerts) and a Market Monitor vendor (pages, LinkedIn posts and profile, jobs, Crunchbase). The market is "Media Asset Management and Newsroom Systems", private, with Dalet included so its own position is read the same way as the competitors'.

| Brand | Names and products from the brief | Notes for the name match |
|---|---|---|
| Dalet | Dalet, Dalet Flex, Dalet Pyramid, Dalia, Dalet AI Services | "Dalia" alone is a given name; match it next to Dalet |
| Mimir | Mimir, Mimir Editor | "Mimir" is Norse myth and a Pokémon-style name in games; needs a media or Fonn context |
| Saga | Saga newsroom system | "Saga" is a common word; compounds only: "Saga newsroom", "Fonn Saga" |
| Fonn Group | parent of Mimir and Saga | distinctive |
| Scoreplay | Scoreplay, Scoreplay Creator, Studio, Pulse | "Studio" and "Pulse" only next to Scoreplay |
| IPV | IPV, IPV Curator | "IPV" is also inactivated polio vaccine and other acronyms; compounds: "IPV Curator", "IPV media" |
| Avid | Avid Content Core, Avid Assist, MediaCentral, Wolftech News, iNEWS, Interplay | bare "Avid" is an adjective; use "Avid Technology", "Avid MediaCentral", "iNEWS", "Wolftech"; incumbent on the market |
| Frame.io | Frame.io, Frame.io Drive | distinctive; Adobe-owned, incumbent |
| Moments Lab | Moments Lab (formerly Newsbridge), MXT, Discovery Agent, Studio | "MXT" next to Moments Lab |
| Twelve Labs | Twelve Labs, Marengo, Pegasus, Jockey | "Pegasus" and "Jockey" only next to Twelve Labs |

The exact websites, LinkedIn pages and Crunchbase slugs are verified before the registry is written (the add script refuses a vendor without a LinkedIn page). Context terms for the market: media asset management, MAM, PAM, newsroom, NRCS, broadcast, video, production, post-production, archive, playout, metadata, journalist, sports media. Exclude terms: polio, vaccine, the Norse Mimir, Saga holidays and Saga insurance.

**Customer monitoring** waits for the customer list Oliver asked for on 15 October. When it comes, customers become Brand Watcher brands in a second group with no market role.

## 3. Topics and keyword groups

Articles carry one topic. One topic, `Dalet — Media Technology Competitors and Newsroom Systems`, with `include_press_releases: true`, because vendor releases are evidence here. The seven themes and the eight event kinds are the topic's categories, and Jev tags each approved article with the event kind (`ev:launch`, `ev:funding`, `ev:hiring`, `ev:partnership`, `ev:pricing`, `ev:exec`, `ev:award`, `ev:event`) so the battlecard can ask for one kind at a time.

### Allowed categories

Product launches and updates · Funding and acquisitions · Hiring and workforce · Partnerships and integrations · Pricing and packaging · Executive moves · Awards · Events and trade shows · Customer wins and deployments · Media asset management (MAM) · Production asset management (PAM) · Newsroom systems (NRCS and NPS) · Agentic AI in media workflows · Content provenance and C2PA · MCP and open standards in media technology · Market analysis and outlooks.

Future signals, sentiment, time to impact and driver types use bugfixing's standard lists.

### Keyword groups

NewsFirehose is English and takes at most eight OR terms a query, a multi-word term meaning AND of its words. TheNewsAPI's 100 requests a day are shared with the paying sites, so it runs on the French and German groups only, every 24 hours. Threshold 0.3; the first run searches back 90 days, then 30.

| Group | Providers, cadence | Seed terms |
|---|---|---|
| D1 Competitors EN | firehose, 12h | "Dalet"; "Fonn Group"; "Mimir" media; "Scoreplay"; "IPV Curator"; "Avid Technology"; "Avid MediaCentral"; "iNEWS"; "Wolftech"; "Frame.io"; "Moments Lab"; "Newsbridge"; "Twelve Labs" |
| D2 Market themes EN | firehose, 12h | "media asset management"; "newsroom computer system"; "news production system"; "production asset management"; "C2PA"; "content provenance" media; "Model Context Protocol" media; "agentic AI" broadcast; "AI video understanding" |
| D3 Competitors FR/DE | thenewsapi `fr`, `de`, 24h | Dalet; Avid MediaCentral; "Moments Lab"; "gestion des médias" MAM; Medienproduktion KI |
| D4 Social | bluesky + xpoz twitter/reddit, 24h, 0.45 | the brand names with their qualifiers, and C2PA, MAM, NRCS |

These are seeds. The first pass decides: on Jabra and PERI the topic description mattered more than the threshold, so the description lists the kinds of story that count.

## 4. Sources

Juan's sheet is a CRM export, not a feed list: 1,456 companies, 152 marked as trade publications, 109 to review, 1,195 broadcasters, vendors, associations and events. The website column is inferred from email domains, and Lamine's spot check on 16 October found many links broken or wrong (Asia-Pacific Broadcasting pointing at wanadoo.fr). Oliver's reading (22 October): the sheet says what kind of press Dalet reads, broadcast and media-technology trade titles, not which URLs to poll.

So the coverage test treats it as a theme:

1. **Named titles.** For the 261 rows marked Yes or Review: does the sheet URL answer, does the page carry the title's name, and is there an RSS or Atom feed, found by the page's own feed link or the usual paths. Each result goes into `dalet/source_coverage.xlsx` with the reason.
2. **The firehose's own coverage of the theme.** Query the firehose for the market terms and the brand names over 90 days and list which sources carried them. This measures what the keyword groups will see without any feed.
3. **Alternatives.** A list of broadcast and media-technology trade titles with working feeds that the sheet does not name, tested the same way.

Working feeds from 1 and 3 are registered on the topic. Vendor newsrooms are read by the market page watcher, with discovery on, so no feed is needed for them.

## 5. Relevance labelling

Juan asked for a way to mark relevant and irrelevant articles and train the filter. The platform has `user_relevance_feedback` (per topic, per user, with a reason) behind the training routes, and the Gather and Explore views let a reader mark an article. The loop for the trial:

- Dalet marks items in the app. Each mark stores a label and a short reason.
- Weekly, the labels are compared with Jev's track and event tags and the relevance score, and the topic description, context terms and exclude terms are changed where the labels disagree with the filter. The description change is what moves the judge; the threshold rarely does.
- A first batch is reviewed together on the first call, as Oliver proposed.

Labels are never fed to a retrain of the shared relevance model mid-trial (brand relevance spec rule: never auto-rescore).

## 6. What has to be built

**E1. Source coverage report.** Script in the scratchpad, results in `dalet/source_coverage.xlsx` and a short note for Juan: coverage, gaps and alternatives, per section 4.

**E2. MCP connection.** The monolith MCP server (`app/mcp_access`, `POST /mcp`, bearer keys and OAuth 2.1) is in the tree. Mint a key for a `dalet` user with `scripts/mcp_keys.py`, and write the connector instructions for Claude (Team or Enterprise: Settings, Connectors, add custom connector, `https://dalet.aunoo.ai/mcp`, OAuth or the key). Test every brand and market tool against the site before sending. Oliver asked on 15 October which Claude environment Dalet uses and who can add the connector; still open.

**E3. Battlecard recipe.** The reference deck's format, per competitor: who they are (size, revenue, staff, ownership), what they do (product), what they do not do well, why people buy them, why people move away, how to fight (Flex and Pyramid USPs), references, and what changed recently (the eight event kinds, dated, each with its source). A `battlecard` recipe in `app/mcp_access/recipes` builds it from `get_brand_stats`, `get_brand_articles`, `get_entity`, `get_timeline`, `get_market_vendors` and `get_trust_signals`, and marks every claim with no AuNoo source as "Dalet to supply". The first example is IPV (the deck's own worked case). Dalet's approved product information is still to come; until then the "how to fight" column quotes the 2023 and 2024 kick-off decks only.

**E4. Trust Signals in the output.** `get_trust_signals` rates a source's credibility and bias. The recipe shows, per cited source, the rating or "unrated", and lists identified concerns separately from the absence of a rating. To be checked in Dalet's Claude, which Juan asked for.

**E5. Trial tab in the app and over MCP (asked 22 October, evening).** The battlecard existed only as a file and a recipe, so, as for Jabra and PERI, the trial got its own Explore tab and MCP tools. Dalet-only (`ENABLED_MODULES` on dalet), no background task; the view is built on request.

- **Module** `dalet_trial` in `app/core/modules.py`, routes `app/routes/dalet_trial_routes.py` under `/api/dalet-trial`, tab id `dalet_trial`, icon Target.
- **View model** `app/services/dalet_trial_pack.py`: the ten brands from the market registry with their LinkedIn and Crunchbase reads (headcount, followers, funding) and position on the latest market map; the entity events as dated developments, each mapped to one of the brief's kinds (launch, funding, hiring, partnership, pricing, exec, award, event, customer); the articles the Brand Watcher assigned to each brand plus the brand's own LinkedIn posts, filed under a kind by category; the collection (feeds with their state, keyword groups with match counts, article counts, the source-sheet coverage summary from `data/dalet_trial/coverage_summary.json`); and the relevance labels readers leave. `battlecard(brand)` assembles the recipe's sections from the same data, with first-party domains flagged and sources marked unrated, and `battlecard_markdown()` renders the download. `add_feedback()` is the one write: it stores a reader's useful or irrelevant label with a reason in `user_relevance_feedback` as `more_like_this` or `less_like_this`, one row per reader and article, never applied automatically.
- **Routes:** `GET /pack`, `GET /articles?brand=&kind=&days=`, `GET /battlecard?brand=`, `GET /battlecard.md?brand=` (download), `POST /feedback {uri, label, reason}`; all behind `verify_session_api`.
- **Explore tab "Dalet Trial"** (`ui-next/src/explore/tabs/dalet/`, `ui/src/services/daletTrialApi.ts`): Overview (counts, the ten brands with size, map band and the window's developments and articles, a banner naming the brands with nothing collected), Battlecards (competitor select, the sections, Download battlecard), Developments (brand and kind filters, sources with excerpts, corroboration), Articles (brand and kind filters; each article has Useful and Irrelevant buttons with a reason field; recent labels below), Sources (feeds, keyword groups, the sheet test, categories), How it works.
- **MCP:** `app/mcp_access/dalet_trial_tools.py`, four tools: `get_dalet_overview`, `list_dalet_developments` (brand, kind, in_window), `get_dalet_battlecard` (brand, days; returns the sections and the Markdown), `list_dalet_articles` (brand, kind, days). Each refuses where the module is off, and each answer carries a `display` text with the battlecard rules.
- **Tests:** `tests/test_mcp_dalet_trial_tools.py` (5 tests, database-free).
- **Build:** scratch tree `/home/orochford/scratch-dalet-ui` (dalet's `ui-next/src` plus the new files, `node_modules` linked from bugfixing), `ui-next/deploy.sh`; only `explore-9sbKJNDv.js`, `GeoGlobe-C7LbxQbl.js`, the manifest and `templates/explore_next.html` were installed on dalet. Backup `/home/orochford/tenants/dalet-ui-bak-trial-20261022/`.
- **Brand relevance floor, found while building the first card:** IPV's two newest blog posts scored 0.30 and 0.34 for brand relevance, under the 0.4 floor the Brand Watcher views apply, so `get_brand_articles` returned nothing for IPV although both posts are approved. The ten brands had no description (the registry script leaves it empty, and the judge reads it); descriptions were written, IPV re-classified, the scores unchanged. Not rescored by hand. The recipe and the tab's view both fall back past the floor: the recipe to `search_articles_by_keywords`, the tab to the classified rows at any score, shown with the score.

## 7. Timeline

| When | Work |
|---|---|
| Thu 22 Oct | Site built, brands, market, topic, groups, feeds from the coverage test. First collection pass (90 days). Vendor first reads queued. Coverage note drafted. |
| Fri 23 Oct | Review the first pass: prune noisy terms, fix the topic description, run the event-kind labeller. MCP key and connector instructions. First battlecard (IPV) in Claude over the MCP. |
| Mon 26 Oct | Trial starts. Review call (Oliver offered Mon 15:00, Tue 15:00 or Wed 12:00 CET on 22 October). First batch labelled together. |
| Weekly | Label review and filter adjustment; battlecards for the remaining competitors in the agreed format. |

## Open items

- Customer watchlist, approved Dalet product information, Claude environment and the connector owner (asked 15 October).
- Whether Dalet wants the French and German press (Dalet is French; the sheet has Italian, German, Spanish, Russian and Latin American titles).
- A Market Monitor read on Avid and Adobe is a read on a large company: jobs and posts volumes are high and the budget cap applies.

## Build status (22 October 2026, 17:00 CEST)

**Done.**
- Site tree at `/home/orochford/tenants/dalet.aunoo.ai`, copied from bugfixing (branch `fix/ingest-pipeline-spec`) with `.venv`, `models` symlinked, `pypdf` installed, `scripts/pov_add_document.py` from peri, Juan's four files under `data/dalet_trial/inputs/`.
- Database `dalet` / `dalet_user` on 5432: 243 tables from a fresh schema dump of `test`, both `alembic_version` rows (`ev_002_date_basis`, `mm_038`), mediabias (4,435 rows), keyword monitor settings and status, analysis versions, generic org profiles 2–7, the admin user; sequences reset. `alembic current` agrees with the code's heads.
- `.env` from peri's with the site values (port 10031, modules `brand_watcher,market_monitor`, budget 40, report branding), new signing keys and a new LinkedIn webhook secret.
- Unit `dalet.aunoo.ai.service` identical to peri's modulo the name, with the torch-threads drop-in. nginx vhost and Let's Encrypt certificate to 20 January 2027.
- `config.json` with the one Dalet topic and sixteen categories; `litellm_config.yaml` (Bedrock-only) from peri; org profile 8 "Dalet — media asset management and newsroom systems" is the default.
- Keyword groups 1–5 (D1 competitors EN 13 terms, D2 market themes EN 12, D3 FR 4, D3 DE 3, D4 social 14), 90-day first search on the news groups.
- Market 1 "Media Asset Management and Newsroom Systems", all six sources on, pages routed to the Dalet topic, foresight on profile 8. No vendors yet.
- MCP recipe `battlecard` in `app/mcp_access/recipes.py` (dalet tree only): competitor, days_back, own_brand, approved_points.
- Build scripts: `/var/tmp/dalet_rsync.sh`, `/var/tmp/dalet_groups.py`, `/var/tmp/dalet_market_setup.py`; schema dump `/var/tmp/dalet_schema_from_test.dump`; DB password `/var/tmp/dalet_dbpw`.

**Done after auto mode was switched off (17:00–17:30 CEST).**
- Admin password reset (forced change on first login); `.env` encrypted; `dalet.aunoo.ai.service` enabled and running; `/health` and `/login` answer. Logins and the MCP key emailed to Oliver through Resend (`/var/tmp/dalet_send_creds.py`). `dalet` added to the collector health check.
- All ten brands in market 1 (brand ids 1, 3, 4, 7–13), Dalet marked primary, per-vendor timelines on. First reads queued and dispatched: LinkedIn profile 10 of 10 succeeded, posts 8 of 10 by 17:25, Crunchbase and jobs still running.
- User `dalet` (for Juan) with MCP key #1, valid to 19 February 2027. Live test `/var/tmp/dalet_mcp_test.py`: initialize, 40 tools, 8 prompts including `battlecard`, and nine tool calls all pass. `get_trust_signals` rates sources through the Trust Signals service on port 10017.
- 58 feeds registered (`/var/tmp/dalet_feeds.py`): 51 trade and industry titles at threshold 30, 7 vendor newsrooms at 0 (Dalet blog, Fonn Group press, Mimir news, Saga news, IPV blog, Frame.io Insider, C2PA).
- Coverage test results in `dalet/source_coverage.xlsx`; connector steps in `dalet/mcp_connection_for_dalet.md`; reply to Juan drafted in Gmail (attach the workbook by hand).

**First pass, what it showed (17:05–17:30).**
- The firehose ANDs the words of an unquoted term: `media asset management` matched 3,395 articles in minutes (a Pakistan politics story among them) and `Avid Technology` 638, so the pipeline spent half an hour scoring noise. The collector passes a lone quoted phrase through intact, so every multi-word term in D1 and D2 is now quoted (`/var/tmp/dalet_fix_keywords.py`); `iNEWS` was dropped because the firehose's `iNEWS` is a Guyanese news site. D1 and D2 are back to a 30-day window; D3 and D4 stay at 90 until their first fetch.
- Of the 71 articles naming a watched brand, none was rejected by the relevance check. The rejections are off-theme vendor news from the trade feeds (NAB Show exhibitors, ESPN ratings), which is what the topic description asks for.
- Feed items reach the relevance check with their short feed summary (about 100 characters), and the TypeSafe (Jev) shadow call timed out 31 times under the flood. Both to watch once the noise drains.
- `app.research` logs "Default topic 'AI and Machine Learning' not found" at startup: a hard-coded default in `app/research.py` that falls back to the first topic. Harmless.

**Evening (18:00–19:00 CEST).** Brand Watcher classification run twice (90 then 400 days: 62 articles over the ten brands); market catch-up by hand (post review 38 signal, 11 developments, 7 actors, map row 2 rating seven vendors); the IPV battlecard written twice (`dalet/battlecard_ipv_2026-10-22.md`) and E5 built. The multi-word keywords were quoted after the first pass matched 3,395 articles on 'media asset management'. The service restart that switches the module on waits for the ingest pass to drain.

**Night (19:00–20:00 CEST).** Nine battlecards generated by `scripts/dalet_trial/build_cards.py` and emailed; the tab checked in a headless browser. The service was restarted at 19:46 so the tab and the MCP tools serve the corrected view model. The earlier 18:24 restart had cut off an ingest run, which stranded 487 group-2 articles with no ingest status (the pipeline never retries an interrupted run); `scripts/dalet_trial/stranded.py` pushed them through the pipeline at the group's 0.3 threshold, none relevant. The group-2 theme terms pull in generic agentic-AI news that the gate rejects (18 kept of 3,400 in the first pass), which is worth a term review in week one. The Wiley weekly candidate scan was switched off in `.env`.

**Group 2 term review (22 October, 21:25 CEST).** Measured per term after the quoting fix: "agentic AI" matched 3,061 and kept 16, none about media; "Model Context Protocol" matched 299 and kept 10, none about newsrooms; "newsroom AI" matched 1,556 and kept 6, all on theme. Media-scoped AND forms ("agentic AI newsroom" and the like) still return generic AI news because the firehose matches every word anywhere in the full text. The precise phrases return 0 to 11 hits a month, which is the coverage finding again: the trade press is not in the firehose, the 58 feeds carry it. Applied: dropped "agentic AI" and "Model Context Protocol", kept the rest, added "NAB Show" (336 hits a month, media-industry coverage) and "IBC2026". Match history for the dropped terms stays in keyword_article_matches.

**23 October, morning: why the corpus looked thin.** Every source was on and producing (10 brands labelled, 10 vendors read through Bright Data, 367 social posts evaluated, 61 feeds healthy). The relevance gate was the throttle: of about 500 trade-press articles the feeds delivered, it kept one. Most rejections were right (programming, rights and streaming-revenue stories from Deadline, Variety, C21Media, Broadband TV News). It also rejected the production-technology and newsroom-AI stories the theme part of the trial wants (Grass Valley MXL, EBU IP production, Facilis storage for Avid, Nieman Lab), because the LLM auditor marks down single-vendor items and Jev only decided above 0.6. Two changes, both measured on all 495 trade rows: (1) clause (2) of the topic description in `app/config/config.json` now names the production-technology neighbours, newsroom-AI reporting, standards bodies and trade shows (backup `/var/tmp/dalet_config_before_theme_2026-10-23.json`); under it Jev's on-topic reading of those stories rose from about 0.05 to 0.3-0.75 while 478 off-topic rows stayed under 0.3. (2) `TYPESAFE_DECIDE_RELEVANCE_MIN` 0.6 to 0.3 (Jev accept-only; it never rejects). `scripts/dalet_trial/rerun_trade_feeds.py` re-scored the rejected trade rows: 12 approved, 483 still rejected, none of them on theme. The running service keeps the old description and floor until the next restart (deferred: users on the site).

**Observer agents (23 October, 11:15 CEST).** Four daily agents created by `scripts/dalet_trial/observers.py`, reports to oliver.rochford@aunoo.ai for the pre-trial week: Competitor moves (07:00), Buyer decisions (07:15), Dalet in the market (07:30), Market themes (07:45). Model bedrock-kimi-k2-5, 7 days back, 300 articles, chunked search, PERI's alert bar. Their first run from the live monitor failed in `_observer_window` (the facade returns `last_run_at` as text; every scheduled run after the first failed this way on every site since 4394d4e3, logged as a success with 0 alerts). Fixed on all ten trees and committed as a6d8dec6 on `fix/observer-window-text`; the four agents were then run by hand at 11:15: 9 alerts and 3 report emails, among them CBC/Radio-Canada selecting Dalet Pyramid (high) and the EBU and NVIDIA sovereign-AI expansion (high). The live service needs a restart before tomorrow's 07:00 run. MCP retested the same morning: 44 tools, 8 prompts, all checks pass. The admin account's email is now oliver.rochford@aunoo.ai.

**Battlecard trust ratings (26 October).** The battlecard's Sources and trust list had written "unrated" for every domain without asking. It now sends one cited URL per domain to Trust Signals and shows the outlet's factual-record rating and owner where the registry has them; a failed or slow lookup (over 20 s) reads "not checked". The registry covers mainstream outlets through Media Bias/Fact Check, so vendor sites, LinkedIn and most broadcast trade press (TVBEurope, TV Technology, SVG) still read "unrated". Of dalet's 25 most-cited domains, four had a rating. Commit 58aa93bc.

**Trade titles in the registry (26 October).** Forty-nine media-technology trade titles (the 50 trade feeds less five already rated, plus SVG Europe, The Broadcast Bridge, NewscastStudio and Digital TV Europe) were added to saas's curated source registry (`mbfc_sources`, aunoo_saas_prod) as analyst rows: least-biased, mostly-factual, media type "trade publication", with one audit entry per field. It is a class rating stated in each row's rationale, not a per-title review; script `/var/tmp/saas_trade_titles_2026-10-26.sql`. saas's inferred layer (`source_bias_inferred`, 1,645 domains) was no use here: it holds political lean only, with no factual grade, at 0.27 to 0.35 confidence, and Trust Signals does not read it. The battlecard now shows the factual grade from the Source station's reasons ("mostly factual reporting"), because the station's headline missed hyphenated grades; that saas fix is commit 4b6e20ad in saasmvp-app, deployed 26 Oct.

**Battlecard data-quality check (26 October).** Oliver: "there is fuck all here" (Frame.io card). Findings:
- The card read only Brand Watcher's article assignments that passed the article gate. Independent mentions in `bw_entity_mentions` (Reddit, Bluesky, X, and news that arrived through social collection) never reached it: the Reddit thread "My clients hated frame.io", the Frame.io phishing campaign, "CBC/Radio-Canada Chooses Dalet", FISU with ScorePlay. Job postings in `bw_vendor_snapshots` were unused.
- Noise: the bare names "Saga" and "iNEWS" matched ordinary words and iNews Guyana / the i newspaper. Both query terms now need a qualifier, 11 mentions are `false_positive`, and the Avid brand keyword and the social term are "Avid iNEWS".
- The gate did not lose independent coverage of the competitors: searching every stored item for the brand names finds none rejected. The corpus simply holds little: 17 independent news items and 11 social or community posts across ten brands. Collection is the gap: no review sites, no forums beyond the Reddit that Xpoz returns, job postings for ScorePlay only.
- Built (commit 32588ce5): "What others say", evidence under "What they do not do well" (critical or negative mentions and incident events; the judgement stays Dalet's), "Open roles". The backend file is on dalet; the restart and the UI switch were blocked by auto mode and wait on `/var/tmp/dalet_battlecard_deploy.sh`.

**New sources, 26 October (afternoon).** Oliver: "why is this still so sparse? compared to aisocnews.com this is really bare". Measured against aisocnews (bugfixing market 2): 17.8 developments per vendor in 90 days there against 2.3 here; 183 LinkedIn post runs since 20 Aug against 17 since 22 Oct; 5,582 job rows against 11. Causes and what was done:
- **Age, no back-fill.** The monitor buys the 5 newest LinkedIn posts per vendor per run, so the 90-day window held four days of posts. One-off back-fill: 40 posts per vendor (runs 468-477, about $0.60).
- **No trade press in NewsFirehose.** Quoted search works there (checked with "climate change"), but it holds nothing on Dalet or Frame.io. Ten Google News search feeds, one per vendor (`scripts/dalet_trial/gnews_feeds.py`; threshold 0, or 30 for Avid, Mimir and Saga). First hour: 184 kept, among them ITN deploying Moments Lab, TV 2 Norway selecting Mimir, GMA on IPV Curator.
- **Reviews.** G2 through Bright Data (`scripts/dalet_trial/g2_reviews.py`, identifiers `g2_product_url` for Frame.io, Avid MediaCentral, Dalet Flex, IPV Curator, ScorePlay; 136 reviews). Twelve Labs, Mimir, Moments Lab, Saga and Fonn have none. TrustRadius's scraper failed to parse Frame.io's page; Capterra has no scraper.
- **Reddit.** Bright Data keyword search on distinctive product names (`scripts/dalet_trial/reddit_search.py`; 16 threads kept of 117 returned).
- **Jobs.** The jobs search sent the registry name; LinkedIn knows "TwelveLabs" (13 roles) and "Avid" ("Avid Technology" is a staffing firm). `_poll_linkedin` jobs branch now uses the LinkedIn profile's name (bugfixing, dalet, aisecurity; peri, jabra, oviva, panaya, sunstar have their own copies, not patched). European vendors post few LinkedIn jobs; job-board discovery found only ScorePlay's.
- Weekly cron for G2 and Reddit waits on `/var/tmp/dalet_weekly_cron.sh` (auto mode refused the crontab edit).

**Next.** Customer watchlist, approved product information and the Claude environment from Dalet; switch the observer recipients to Dalet's users once they have accounts; restart when the site is quiet.

### Data quality review, 26 October 2026 (afternoon)

- **Avid's news was missing.** Avid's names were "Avid Technology", "Avid iNEWS" and similar, so stories that
  say just "Avid" (the STG take-private, the 2024 CEO change, the Google Cloud partnership, every Media Composer
  release) were kept in the corpus but never linked to Avid. Avid, Mimir and IPV now also match on their plain
  names, gated by a per-vendor context list (`bw_brands.config.name_context`): "Avid" counts only next to Media
  Composer, NEXIS, broadcast, newsroom and similar words. Avid's news mentions went from 22 to 115. Pages on
  another tracked vendor's site (21 Frame.io blog tips about Avid) were marked `false_positive`, because the
  any-tracked-vendor's-site shortcut in `attribute_vendors` filed them as Avid's own web. Backups:
  `/var/tmp/dalet_brands_backup_20261026.csv`, `/var/tmp/dalet_avid_wrong_owned_*_20261026.csv`.
- **Fonn Group, Mimir and Saga are one group.** Pages on fonngroup.com, mimir.app and saganews.com about a
  sister brand are that group's own web, not news (6 mentions relabelled).
- **Analysis rules added (`battlecard_analysis.py`):** any tracked vendor's site is vendor material and Dalet's
  site is Dalet's; a weakness or reason to leave needs an independent item from the last three years and a
  reason to buy any item from the last three years (`DALET_ANALYSIS_MAX_AGE_DAYS`); points that guess beyond
  their source ("indicating", "may push") are dropped; `analysis_rejections.json` lists sources read and
  rejected by hand, so a weekly run cannot bring the same misread back.
- **Jobs.** LinkedIn jobs ran with the employer-name fix: Avid 4 roles, Twelve Labs 13, ScorePlay 12 (with its
  Ashby board). Fonn, IPV, Moments Lab, Mimir, Saga, Frame.io (Adobe hires for it) and Dalet show none.
