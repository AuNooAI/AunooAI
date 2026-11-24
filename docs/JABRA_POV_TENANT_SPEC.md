# Jabra PoV: tenant design

**Date:** 20 October 2026
**Status:** Site built and collecting since 20 October, 07:20 UK. See "Build status" at the end.
**Source of the brief:** "Jabra PoV Research Specification" (prepared 15 October 2026; the PDF is at the repo root as `Jabra PoV Research Specification.pdf`, and page 10 is Vlad's driver slide), Vlad Moza's email of 12 October (Gmail thread `1a12fe3594f493dd`, five questions and the driver slide), the Gemini call notes of 12 October (thread `1a12f5cfca12d8f4`), and Vlad's healthcare introduction of 19 October (thread `1a15422e53f03590`).
**Dates that are now fixed:** internal build and review on Wednesday 21 October, 11:00–12:00 BST. Customer demonstration on **Wednesday 28 October, 14:00–15:00 UK**: Vlad accepted it on 19 October and the invite has gone out. The research spec still lists the demo date as open, so update it.
**People:** Vlad Moza (contact). Possible attendees are Ricardo, Lisa and Stefan Heise. Stefan is Director, Future Concepts and Technologies, in Jabra's EDGE team, and owns the healthcare ambient-audio interest. Vlad wants AuNoo compared with AlphaSense, Gartner and Futuresource, and his team already buys market-share data from IDC, Stackline and Context.

## What the tenant has to do

The research spec asks for a research product, not a monitoring dashboard. The deliverables are documents: a brief, an adoption table, a sector matrix, a driver update, an evidence pack and three worked cases. The tenant's job is to:

1. Collect public evidence against the five questions, and keep collecting until the demo.
2. Keep every item traceable to an original source with its dates.
3. Hold the structured records the spec defines: source register, evidence records, adoption observations, sector assessments and hypothesis tests.
4. Produce the deliverables from those records, so that the demo can be reproduced from the evidence pack.

Most of the collection and analysis already exists. Four things are missing, and section 8 covers them: PDF ingest, multi-label membership, a structured evidence store, and hypothesis testing without a forecast run.

## 1. Where to build it

Build a dedicated site, `jabra.aunoo.ai`. Do not put it on bugfixing, because bugfixing's org profile, brands and topics are AI-SOC material, and the org profile frames every generated report.

Use the aisecurity route from 11 October, not the bwtemplate dump, because the template is weeks behind canonical:

- `rsync` the bugfixing tree with the usual anchored excludes (`/models/`, `/cache/`, `/chromadb/`, `.venv/`, `.git/`, `.env*`, `saasmvp-app`, `data/training`, backups). Copy bugfixing's `.venv` and symlink `models` to shared-models.
- Build the database from a fresh `pg_dump --schema-only` of `test`, plus the reference rows aisecurity copied: mediabias, keyword_monitor_settings and status, analysis_versions, generic org profiles and the admin user. Do not reuse `/var/tmp/aisecurity_schema_from_test.dump`, because it is from 11 October and the schema has moved on since. **Watch out:** `test` has two rows in `alembic_version` (`rt_002_drop_pam_tables` and `ev_002_date_basis`). Copy both rows, then run `alembic heads` on the new site before anything else.
- Port: 10029 is free. Ports 10002–10028 and 10040 are bound in places, so confirm with `ss -ltn` at build time.
- Make it Bedrock-only by copying aisecurity's `litellm_config.yaml`. Use `bedrock-kimi-k2-5` for the AI analysis step and nova-lite for the relevance check. Run nothing per article on Sonnet-class or flagship models.
- `.env`: start from aisecurity's file with new site values and new signing keys. Set `ENABLED_MODULES` to empty, or to the minimum the routes need. Market Monitor and Brand Watcher are not part of this PoV (see section 9).
- Install `pypdf` in the site's `.venv`. There is no PDF library anywhere in the venv today.
- Org profile: create "Jabra (GN Group) — enterprise audio" as the default profile, built only from what we know. Jabra sells professional headsets and speakerphones B2B, with headsets bought as part of IT peripherals. Its existing sources are IDC, Stackline, Context and Gartner. Its planning questions are the five in the brief. Leave risk tolerance, decision style and the other judgement fields NULL.
- Credentials go to `/var/tmp/jabra_credentials.txt` (root only), with a forced password change on first login.

## 2. The collection: one topic with four workstream labels

The spec asks for one Jabra collection with four labels, and for an item to carry more than one label when it answers more than one question. The platform stores one topic and one category per article (`articles.topic`, `articles.category`), with no join table. A URL saved under a second topic collides on the primary key. So the design is:

- **One topic**, `Jabra — Workplace AI and Audio Demand`, created through the Add-Topic wizard or `save-topic` so its list of allowed labels is filled in. An empty list silently blocks the AI analysis step.
- **Several keyword groups feeding that one topic**, one or more per workstream. `keyword_article_matches.group_id` already records which group matched an article. An article that matches two groups therefore already carries two workstream labels, with no new schema.
- **Workstream labels stored in `articles.tags`**, as `ws:adoption`, `ws:voice`, `ws:regional` and `ws:demand`. Keyword-collected items get theirs from the matched groups. RSS and manually added items get theirs from one labelling pass that asks four yes/no questions per article through Jev's `typed_judgment`. Add `ws:health` for the bounded healthcare example. See E2.
- **Republished coverage** is handled by the duplicate and press-release labelling that already runs at insert (`story_identity.py`: `duplicate_of`, `source_type`). Nothing is deleted. Readers hide copies, and press releases are hidden unless the topic sets `include_press_releases: true`. Set that flag on this topic, because vendor releases are evidence here. Evidence records count independent sources only. Announcement, pilot, general availability and deployment of the same product are separate records, linked by the milestone field.
- **Categories** (one per article) carry the finer theme. They are what the Explore views, Consensus and Emerging Topics group by.

### List of allowed categories

AI seat and licence disclosures · AI features in productivity and UC suites · Voice and speech interfaces · Meeting AI and ambient capture · Contact-centre AI and agent staffing · Healthcare ambient documentation · Workforce change and hiring · Office use, hybrid work and meeting rooms · IT budgets and procurement · PC and device refresh · Professional audio products and certification · Battery and product regulation · Sector conditions: automotive · Sector conditions: consulting · Sector conditions: banking · APAC capability centres and workplace demand.

For future signals, sentiment, time to impact and driver types, use the standard platform lists from bugfixing's first topic. They only need to be non-empty and consistent.

## 3. Keyword groups

These are seeds to check against the first collection pass. A few facts constrain them:

- NewsFirehose is English only. It accepts at most eight OR terms per query, and a multi-word term means AND of its words.
- TheNewsAPI is the only collector with Japanese and German press. It searches the article body with AND of words, and its 100-requests-a-day account is shared with the paying sites. Run its groups every 12 hours, not hourly.
- Quote common-word names only. On the PoV sites, loose AND-of-words search found real items that quoted phrases missed (data quality review, 5 October).
- Each group can set its own `language` and `country` (`keyword_groups.language`, `.country`).

| Group | Workstream | Providers, cadence | Seed terms |
|---|---|---|---|
| G1 AI adoption | ws:adoption | firehose + thenewsapi, 12h | "Microsoft 365 Copilot" seats; Copilot "paid seats"; "ChatGPT Enterprise" users; "Gemini Enterprise"; Workspace Gemini customers; "Claude Enterprise"; Anthropic business customers; "Zoom AI Companion"; "Apple Intelligence" enterprise; Copilot rollout employees |
| G2 Workflows and voice | ws:voice | firehose + thenewsapi, 12h | "voice agent" enterprise; "voice mode" workplace; dictation AI office; "speech interface"; "AI note taker"; "meeting transcription"; "Teams Copilot" meeting; "contact center" AI agent; "Copilot Voice" |
| G3 Regional verticals, English | ws:regional | firehose + thenewsapi, 12h | automotive hiring OR layoffs OR restructuring; consulting headcount AI; bank AI workforce; "global capability centre" India; GCC Bengaluru hiring; bank office expansion; carmaker IT spending |
| G3-JA | ws:regional | thenewsapi, language `ja`, 24h | 生成AI 導入 企業; 働き方改革 オフィス; 自動車 人員削減; 銀行 生成AI; ヘッドセット 法人 |
| G3-DE | ws:regional | thenewsapi, language `de`, 24h | KI Einführung Unternehmen; Autoindustrie Stellenabbau; Banken KI Arbeitsplätze; Büro Rückkehr Pflicht |
| G4 Headset demand drivers | ws:demand | firehose + thenewsapi, 12h | Jabra; "GN Store Nord"; "Jabra Evolve3"; "Zone Vibe Pro"; "Yealink OfficeZen"; "Focus 6" headset (the slide's product names); "Poly headset" OR "HP Poly"; "Logitech Zone"; Yealink headset; "EPOS" headset; "DECT headset"; speakerphone enterprise; "Teams certified" headset; "replaceable battery" regulation; "PC refresh" enterprise; "IT budget" 2027; "return to office" mandate |
| G5 Healthcare example | ws:voice + ws:health | firehose, 24h | "Dragon Copilot"; "ambient clinical documentation"; "ambient scribe"; Abridge; "ambient listening" hospital |
| G6 Social sample (optional) | ws:demand | xpoz reddit, 24h | "Jabra Evolve"; "Jabra Engage"; "Poly Voyager"; "Logitech Zone" |

On G6: the spec makes Reddit optional and separately assessed, and says completion must not depend on ThinkPol. The xpoz Reddit route is ours, so it does not carry ThinkPol's licensing mismatch. The spec's warning still applies: judge relevance to enterprise Evolve and Engage use before quoting any mention volume. Turn G6 on only if the first look shows enterprise buyers talking, rather than consumer earbud chat.

Vlad said on the call that Jabra "barely appears in the news". Expect G4 to be thin, and expect the vendor newsrooms (section 4) to carry most of the portfolio evidence.

## 4. Sources that are not keyword searches

The spec's core sources are mostly primary documents and datasets that keyword news search will not reach. Each one gets one of four collection routes, and the source register records which route was tested and whether it worked.

| Route | Used for | Mechanism |
|---|---|---|
| **RSS** | Microsoft 365 roadmap and blog, Google Workspace updates, Zoom newsroom, OpenAI and Anthropic news, GN/Jabra, Logitech, HP Poly and Yealink newsrooms, Eurostat news releases, BLS releases | `rss_feeds` rows on the Jabra topic. Feeds bypass keyword matching but still go through the AI analysis step. Set `relevance_threshold` per feed: 0 for the vendor newsrooms (keep everything), and a normal threshold for broad feeds like Microsoft's blog. Test every URL with `POST /api/rss-feeds/test-url` before registering it. Do not assume a feed exists. |
| **Primary document** | Earnings releases and transcripts (Microsoft, Zoom, Alphabet, Apple, Logitech, GN, HP, Yealink), 10-Q/10-K and annual reports, the EU battery regulation and Commission guidance, Dragon Copilot documentation, JETRO and nasscom reports, employer annual reports | New script E1: fetch the URL or PDF, extract the text, store it as an article on the topic, and record the URL and document identifier. BrightData `fetch_page` for HTML pages, a direct download plus `pypdf` for PDFs. |
| **Dataset extract** | Anthropic Economic Index, US Census BTOS, Eurostat enterprise AI tables, ILOSTAT, BLS occupational projections, OECD AI and work | No collector. Download the specific table by hand or by script, store the file under `data/jabra_pov/datasets/` with its retrieval date, and write the figures we use into evidence records with table references. These are not articles. |
| **Manual** | Anything behind a form or login, and Jabra's own reports if Vlad supplies them | Record the route as manual in the source register, with who collected it and when. |

**Starting source register.** The spec PDF links 20 sources. They seed `sources.json` with route `untested` until each one is tried:

| Source | URL | Likely route |
|---|---|---|
| Microsoft FY2026 Q4 earnings | https://www.microsoft.com/en-us/investor/events/fy-2026/earnings-fy-2026-q4 | Primary document |
| Zoom quarterly results | https://investors.zoom.us/financial-information/quarterly-results | Primary document |
| Microsoft 365 roadmap | https://www.microsoft.com/en-us/microsoft-365/roadmap | RSS if offered, otherwise page fetch |
| Google Workspace updates | https://workspaceupdates.googleblog.com/ | RSS (Blogger feed) |
| Anthropic Economic Index | https://www.anthropic.com/research/the-anthropic-economic-index | Dataset extract |
| US Census BTOS | https://www.census.gov/programs-surveys/btos.html | Dataset extract |
| Eurostat enterprise AI (`isoc_eb_ain2`) | https://ec.europa.eu/eurostat/databrowser/product/view/ISOC_EB_AIN2 | Dataset extract (Eurostat API) |
| ILOSTAT | https://ilostat.ilo.org/data/ | Dataset extract |
| BLS occupational projections | https://www.bls.gov/emp/data/occupational-data.htm | Dataset extract |
| OECD AI and work | https://www.oecd.org/en/topics/ai-and-work.html | Primary document |
| GN financial reports | https://www.gn.com/Investor/Financial-reports | Primary document (PDF) |
| Logitech press releases | https://news.logitech.com/press-releases/ | RSS if offered, otherwise page fetch |
| HP InfoComm 2026 release (Poly) | https://www.hp.com/us-en/newsroom/press-releases/2026/HP-debuts-ai-powered-unified-collaboration-ecosystem-at-infocomm-2026.html | Primary document |
| Yealink news | https://www.yealink.com/en/news | Page fetch |
| Dragon Copilot documentation | https://learn.microsoft.com/en-us/industry/healthcare/dragon-copilot/ | Primary document |
| EU battery removability and replaceability guidelines (C/2025/214) | https://eur-lex.europa.eu/eli/C/2025/214/oj/eng/pdf | Primary document (PDF) |
| JETRO investment resources | https://www.jetro.go.jp/en/invest/resource/ | Primary document |
| nasscom India GCC landscape report | https://community.nasscom.in/index.php/communities/nasscom-insights/india-gcc-landscape-report-5-year-journey | Primary document (may sit behind a form, so manual) |

The other links in the PDF are internal: Gmail messages, the call-notes doc, the source-dependency doc and the calendar block. The EU battery guidelines are guidance. The spec also asks for "the underlying regulation", Regulation (EU) 2023/1542, so add that to the register by hand.

The BrightData budget is 150 calls a day on a ledger shared across sites. The primary-document backfill will be about 60–80 documents, so spread it over two days, or use direct downloads where the URL is a plain PDF.

## 5. Vlad's driver slide: the list of assumptions to test

The slide is page 10 of the spec PDF. Its title is "2027 global headset drivers: price and mix lead, volume follows in 2028", and its subtitle is "MIP Mid Scenario logic for the global enterprise headset market". Each item cites a slide number (2 to 11) from a deck we do not have.

The spec's six hypotheses are summaries of this slide. The driver update deliverable, however, has to classify **every** assumption on it. So the slide becomes its own register, `drivers.json`. Each driver links to the spec hypothesis it falls under, or to a direct factual check.

The six spec hypotheses, H1–H6, in the spec's order:

- **H1** AI licence growth expands the market for professional audio.
- **H2** Voice could rival text as a workplace AI interface.
- **H3** AI and PC spending crowd out headset refresh budgets.
- **H4** Battery requirements cause a portfolio refresh and affect price or mix.
- **H5** APAC growth offsets weaker demand elsewhere.
- **H6** Price and mix improve before unit demand.

| # | Driver as stated on the slide | Spec hypothesis | What has to be checked |
|---|---|---|---|
| **Pushing the market up** | | | |
| D1 | EU battery rule forces a Bluetooth refresh across vendors. Q1 2027 is the last sell-in for old products; the rest of the year will only be products with replaceable batteries, so ASP goes up. (Slide 2) | H4 | The application date and product scope in Regulation 2023/1542 and guidelines C/2025/214, including whether headsets fall under any exception. Whether "last sell-in" matches the "placing on the market" rule. Vendor announcements of redesigned products. |
| D2 | New portfolios across the market and AI: Evolve3 and Focus 6, Logi Zone Vibe Pro and Yealink OfficeZen are all new, with more advertising lifting interest in the category. (Slide 2) | H4, H6 | Launch dates, availability and prices from vendor releases. "Focus 6" has no vendor on the slide, so confirm which product it is. "Lifting interest" needs buyer or search-interest evidence, not launch counts. |
| D3 | Bluetooth keeps its share in the US and UK. The wireless mix supports ASP and partly offsets the corded decline. (Slide 3) | H6 | Public evidence on the connection-type mix is likely thin. Expect an evidence gap. |
| D4 | APAC keeps adding volume. India's GCC build-out and low headset penetration in Japan offset EMEA softness. (Slide 10) | H5 | nasscom GCC headcount and centre counts, JETRO and Japanese workplace sources. "Low Japan penetration" needs a measure, not an assertion. |
| D5 | Steady knowledge-worker base. The global base grows about 1.7% a year; this sizes the replacement pool but does not time purchases. (Slide 5) | none (context) | Find where the 1.7% comes from. ILOSTAT and BLS give occupation counts, not a global "knowledge worker" figure, so the definition matters. |
| **Holding the market back** | | | |
| D6 | Low-end price pressure. Yealink and Logitech share gains compress market ASP and cap the recovery. "Market share gain 23–25". (Slide 4) | H6 | The "23–25" figure has no unit or source on the slide; ask Vlad. Public evidence: vendor pricing and results commentary. |
| D7 | IT budgets go to AI and PCs. AI infrastructure and high PC and RAM costs absorb hardware budgets; PCs are estimated at a 7% price increase in 2027. (Slide 4) | H3 | Find the source of the 7% PC price figure. Look for buyer procurement evidence, which the spec requires, not only supplier commentary. |
| D8 | Higher cost of capital. The Fed, ECB and RBA all raised rates in 2026; the US 10-year yield is near a 24-year high. (Slide 7) | none (macro) | A direct factual check against central-bank decisions and Treasury yield data. Verify it; do not argue it. |
| D9 | Corded and DECT keep shrinking. Bluetooth conversion only partly offsets the units lost. US and EU governments cut spending, while Bluetooth security and technology replace the corded and DECT selling points. (Slide 3) | H6 | Public-sector procurement notices (TED in the EU, SAM.gov in the US). The slide itself puts a question mark on the selling-point claim. |
| D10 | EMEA stays soft. EMEA is half of global value; German and UK projects are stalled, public funds are held back, channel inventory is still high, and automotive and manufacturing are struggling. (Slide 10) | H5, Q3 | Feeds the sector matrix directly: automotive in EMEA. Channel inventory is in GN's and Logitech's reports. Check "half of global value" against GN's regional split. |
| **Could go either way** (the slide's Mid scenario assumes the "lift" outcome for the first four) | | | |
| D11 | US midterm elections. Lift: policy and tariff clarity frees held capex. Drag: no clarity, budgets stay on hold. (Slide 9) | none (macro) | The election is on 3 November 2026, after the demo, so this stays unresolved on 28 October. Say so. |
| D12 | Tariff path. Lift: tariffs ease in late 2026. Drag: tariffs last through 2027. (Slide 8) | none (macro) | Current tariff schedule for headsets and the country of origin of the main vendors' manufacturing. |
| D13 | Iran war and energy prices. Lift: the war ends by Q4 2026 and energy eases by mid-2027. Drag: the war and costly energy run through 2027. (Slide 8) | none (macro) | Status as of the demo, from news collection plus primary energy-price data. |
| D14 | Replacement cycle deferred. Lift: refresh starts in H2 2027. Drag: longer cycles push it to 2028. (Slide 6) | H3, H6 | Buyer evidence on device lifecycles, plus the PC refresh link, if any. |
| D15 | AI licence growth. Lift: AI features pull premium forward and lift the mix. Drag: AI seats absorb budget and trim user headcount. (Slide 11) | H1, Q2 | The adoption baseline and the three-step chain in worked case 1: seats, then tasks, then audio purchasing. |
| D16 | Note: a very strong El Niño is forecast for winter 2026–27 (NOAA, 10 September 2026). It could affect APAC through drought, food prices and inflation in India and Australia. Not assumed in the scenarios. (Slide 11) | H5 | Check the NOAA statement. Keep this outside the scenarios, as the slide does. |

What this means for the build:

- **Macro drivers (D8, D11–D13) need no keyword group.** They are factual checks against primary sources: central-bank decisions, Treasury yield data, tariff schedules and energy prices. Do them by hand into `evidence.json` in the last refresh before the demo, because they move fastest.
- **The slide's own figures** (1.7%, 7%, "23–25", "half of global value") are Jabra's. We test them against public sources where any exist. Where none do, we say they are unresolved rather than confirm them. Ask Vlad whether the backing deck (slides 2–11) can be shared. It would tell us what each figure measures.
- **The slide timing claim** ("price and mix lead, volume follows in 2028") is H6, and it is the spine of the driver update.

## 6. Structured records: the evidence store

The spec defines five record types with required fields. No existing table fits them:

- `extracted_events` (the Wiley extractor) is tied to forecast assessments and Wiley's judges.
- `bw_entity_events` is tied to market vendors.
- Jev returns typed answers but stores nothing.

Keep the records as **versioned JSON files in the tenant**, at `data/jabra_pov/`, with a validator script. Do not add database tables. The reasons:

- The PoV needs tens of records, not thousands. Files are reviewable in a diff and are reproducible, which the acceptance criteria ask for.
- A Jabra-only migration would give this site an Alembic head nobody else has, which is the drift that has cost time on wiley and wileytest.
- If the PoV extends, the same schema becomes tables in a normal migration on canonical.

Files:

| File | One record per | Required fields (from the spec) |
|---|---|---|
| `sources.json` | source | name, URL, publisher, language, geography, workstream, collection route, access status, cadence, last successful collection, known limitations |
| `evidence.json` | evidence item | id, question (Q1–Q5), entity, product, employer, task or event, country, event date, publication date, detection date, original URL, passage or table reference, claim, evidence type (primary / buyer-reported / supplier claim / independent reporting / dataset / AuNoo inference), milestone (announcement / pilot / general availability / deployment), passage in the original language plus an English translation, article uri if one exists |
| `assessments.json` | evidence item | evidence id, relevance to professional audio, deployment or event status, confidence (high / medium / low), reason for the confidence, contradicting evidence ids, Jabra implication, next verification step |
| `adoption.json` | provider × product × metric | provider, product, metric definition, value, unit, paid / bundled / free / trial, period or as-of date, geography, population, source evidence id, overlap and comparability notes |
| `sectors.json` | sector × region cell | region, countries behind the evidence, sector, relevant occupations, observed conditions, purchasing mechanism, two-to-three-year scenario, triggers, evidence gaps, evidence ids, or `status: gap` |
| `drivers.json` | slide driver (D1–D16) | the slide's wording, slide reference, linked hypothesis or `direct check`, evidence ids, classification (supported / challenged / unresolved), what changed and why |
| `hypotheses.json` | hypothesis | starting hypothesis, required test, supporting evidence ids, counter-evidence ids, confidence, next observable trigger, consequence for Jabra if wrong, classification (supported / challenged / unresolved) |

**The validator** (`scripts/jabra_pov_validate.py`) enforces the acceptance criteria that can be checked mechanically. A build fails when:

- a claim has no source URL or no date;
- an unknown field is left blank instead of being written as `unknown`;
- an adoption row has no metric definition, unit, period or paid/bundled status;
- a figure is written as zero where the source says "not disclosed";
- a sector cell has neither evidence nor `status: gap`;
- a regional conclusion cites no country;
- a hypothesis has no counter-evidence field. The field can be an empty list with a written reason, but it cannot be missing;
- a slide driver from D1–D16 is missing from `drivers.json`, or has no classification.

**The renderer** refuses to add adoption rows together across providers or across metric types. It has no "total seats" figure at all. Paid seats, active users, organisations and revenue are different measures, and the spec forbids combining them.

Evidence records are written by an analyst (us, or a research agent with a human check). The platform helps in two ways. Jev's `judge_articles` pre-sorts candidate articles for each question. Auspex deep research finds candidates across the corpus and the web. A record is only written once its passage has been checked against the original. "All quantities checked against their original sources" is an acceptance criterion, so the check is a step in the process, not an option.

## 7. How each deliverable is produced

| Deliverable | Produced by | Notes |
|---|---|---|
| Executive brief (~2 pages) | Five Auspex deep-research jobs, one per question, `research_mode=hybrid` (corpus plus web). The query text is the question plus its "required answer" text from the spec. Then an analyst rewrites the brief from the evidence store. | Auspex output is a draft and a source finder. The brief cites evidence ids, not Auspex's sources directly. Writing is capped at 20,000 tokens per job, which is fine for one question. |
| AI adoption baseline | `adoption.json` rendered as a table | Providers with no disclosed figure appear as "not disclosed", so the coverage is visible. Keep similarly named Copilot products as separate rows. |
| Workflow and voice assessment | Evidence records tagged ws:voice, grouped by task; one healthcare example from G5 and the Dragon Copilot sources | Three statuses kept apart: feature available, employer deployed, evidence of use. A workflow that uses audio does not by itself mean a headset is needed. |
| Regional sector matrix | `sectors.json` rendered as a 3 × 3 grid (automotive, consulting, banking × EMEA, North America, APAC) | Each cell holds an assessment or an explicit gap. No ranking. |
| Driver update | `drivers.json` laid out like Vlad's slide (up, back, either way), with `hypotheses.json` and the Forecast Tracker run in E3 behind it | Every one of D1–D16 is marked supported, challenged or unresolved, with the evidence that changed it. Wherever counter-evidence exists, it is shown. |
| Evidence pack | 8–12 cards selected from `evidence.json` + `assessments.json` | Each card shows the source passage, the dates, and separate fact and analysis fields. |
| Collection handover | `sources.json`, the keyword groups from section 3 written out as query intent, plus live status from `rss_feeds` and `keyword_groups.last_error` | Lists collection failures separately from "no relevant events". |
| Three worked cases | Written from the cards: (1) AI seats to purchasing; (2) personal voice versus ambient capture; (3) a challenge to one headset-demand assumption | Each case cites card ids only, so it can be reproduced from the pack. |

All of these render into one HTML pack through `html_report_common.py`, with the analysis in a service and the renderer only rendering (`scripts/jabra_pov_render.py`). It gets a Docs or PDF export for the customer.

In the demo itself, the live platform shows the topic in Explore (filtered by workstream tag), one Consensus run on the topic, Emerging Topics, and the Forecast Tracker view of the hypotheses. These are the views Vlad would weigh against AlphaSense.

## 8. Engineering before and during collection

Effort is for an AI operator. Collection time is separate.

**E1. Primary-document ingest (about 2 AI hours).** `scripts/pov_add_document.py --topic T --url U [--title --publisher --published --doc-id]`. It fetches HTML through BrightData `fetch_page`, or downloads a PDF and extracts the text with `pypdf`. It saves the result through the facade's `upsert_article` with `news_source` set to the publisher, tags `primary-document` and the workstream, and the document identifier in the summary metadata. Then it runs the normal AI analysis step on the row. It writes nothing else and adds no route. It lives in the Jabra tree only, because features go to the requesting site. If it proves useful, port it to canonical later.

**E2. Workstream labelling (about 1 AI hour).** A script that (a) sets `ws:*` tags from `keyword_article_matches.group_id` for keyword-collected items, and (b) for RSS and manually added items with no `ws:*` tag, asks Jev the four yes/no workstream questions and writes the tags. Run it after each collection pass. Before writing, check how `articles.tags` is stored and read, so that the Explore tag filter actually sees the new values.

**E3. Hypothesis testing in the Forecast Tracker (about 1 AI hour).** `assess_run` needs a `future_horizons_runs` row and will not run on user scenarios alone. Insert one synthetic run through `facade.save_future_horizons_analysis`, whose `raw_output.scenarios` are the six spec hypotheses H1–H6, and only those. Do not add the sixteen slide drivers as scenarios. The reranker gives each article to exactly one scenario, and on Wiley, 13 overlapping scenarios sent about 97% of articles to the ambiguous bucket. The drivers are tested through their linked hypothesis or by direct check (section 5). Date it **15 October 2025**, so that the "live" window is the spec's 12-month baseline and the placebo window is the year before. Then run the paired assessment with `full_window=True`. The output is a Supports / Contradicts / Neutral verdict per article and hypothesis, with the evidence type. That is the starting candidate list for `hypotheses.json`, not the finding.

Two cautions. The reranker gives each article to exactly one hypothesis, so an article relevant to two hypotheses is counted once. And with a corpus this small, the placebo comparison may say little. Report the counts, not a verdict label, unless the pools are above the tracker's minimum of 6 articles per hypothesis.

**E4. Evidence store, validator and renderer (about half an AI day).** As section 6 describes, plus `drivers.json` from section 5.

**E5. Backfill.** Run the firehose to 12 months if its history goes back that far. Check its earliest date on day one; if it does not, the baseline year comes from primary documents, and the brief says so. TheNewsAPI covers 30 days, in one pass, because of the shared quota. The primary-document list goes through E1 over two days.

Nothing here touches canonical code or the other sites.

## 9. Out of scope for the PoV

- **Market Monitor for the audio vendors.** It would add LinkedIn posts, headcount and a maturity map for Jabra, Poly, Logitech, Yealink and EPOS. That costs paid reads and a week of readings before the map says anything, and the spec asks for portfolio changes, which the newsrooms cover. It is a good extension item.
- **Brand Watcher for Jabra.** Vlad's team mines Amazon reviews for product perception today. That is a separate offer, and not one of the five questions.
- **A full healthcare workstream.** The spec bounds healthcare to one example. Stefan's direct conversation with our healthcare specialist is a separate thread.
- **Market sizing.** The spec says plainly that a headset market size is not an expected output.
- **Jabra confidential data and new paid data subscriptions.**

## 10. Timeline

| When | Work |
|---|---|
| Tue 20 Oct, evening | Provision the site, schema, Bedrock config, org profile and `pypdf`. Create the topic, groups G1–G5 and the tested RSS feeds. Start collection. Build E1. Start the primary-document list with the Q2 adoption sources first, because they take longest to check. |
| Wed 21 Oct, 11:00 BST | Internal review. Realistic contents: this design, the source register with tested routes, first collection counts per group after the relevance check, and a first draft of the adoption table from primary documents. The full set of outputs is not realistic for this session; say so in the invite rather than in the room. |
| Wed 21 – Fri 23 Oct | E2–E4. Evidence records for Q1, Q2 and Q5. Auspex runs for all five questions. Sector cells and the hypothesis run. Prune noisy keywords after the first pass. |
| Mon 26 Oct | Evidence pack, matrix, driver update (D1–D16) and the three worked cases. Run the validator to a clean result. Internal check of the most consequential conclusions, as the spec requires. |
| Tue 27 Oct | Refresh material developments, including the macro checks D8 and D11–D13. Check the investor calendars: Microsoft, Alphabet and Logitech usually report their autumn quarter in the last week of October, so a result may land in demo week and change the adoption table. Rehearse. Freeze the pack. |
| **Wed 28 Oct, 14:00–15:00 UK** | Customer demonstration. Record the team's scores on relevance, useful additions, traceability, time saved and which assumptions changed. |

## 11. Risks and open items

- **The slide's backing deck is missing.** The slide cites slides 2–11 of a deck we have not seen, and several of its figures have no unit or source on the slide: 1.7%, 7%, "23–25" and "half of global value". Ask Vlad for the deck, or for the definitions behind those figures. Without them, the driver update can test the claims but not the numbers.
- **"Focus 6" has no vendor on the slide.** Confirm which product it is before G4 searches for it.
- **The battery regulation's dates and scope must come from the regulation text**, not from the call notes or memory. The slide says Q1 2027 is the last sell-in for products without replaceable batteries (D1). Check the applicable article, its start date, which products it covers, and its exceptions, before any hypothesis cites it.
- **G4 will be thin.** Jabra is rarely in the news. The demand workstream will rest on newsrooms, earnings documents and buyer evidence, not press volume.
- **Quotas shared with paying sites.** TheNewsAPI allows 100 requests a day and BrightData 150 calls a day across sites, and xpoz has hit 429s before. Keep cadences at 12–24 hours, and do the backfill once.
- **The firehose's history depth is unchecked.** If it does not cover 12 months, the baseline year rests on primary documents.
- **Non-English analysis.** On Sunstar, Japanese press approved almost nothing at the relevance check. Check twenty G3-JA articles by hand on day one before relying on Japanese evidence.
- **Multi-label is through tags, not topics.** Topic-level views (Consensus, Explore topic filter) see one collection. Per-workstream views use the tag filter. If a view cannot filter by tag, use the categories instead.
- **Attendees and trial terms remain open,** as do the priority countries per region, the value of a deeper healthcare investigation, and the use of Jabra's own datasets. These are questions for the 28 October session, not the build.
- **Prospect language.** Jabra is a prospect. Anything written for the demo calls it a "demonstration" or "case study", never "customer".

## Build status (20 October 2026, 08:00 UK)

**What exists.**
- **Site:** `jabra.aunoo.ai` runs on port 10029 (`jabra.aunoo.ai.service`, enabled). It was copied from the bugfixing tree. The database `jabra` holds a fresh copy of `test`'s schema with both `alembic_version` rows. The code's single head is `ev_010`, so the Wiley extraction migrations `ev_003`–`ev_010` are not applied, exactly as on bugfixing.
- **Admin:** password in `/var/tmp/jabra_credentials.txt`, with a forced change on first login.
- **Org profile:** id 8, "Jabra (GN Group) — enterprise audio", is the default.
- **Settings:** `ENABLED_MODULES=none`. An empty value would enable every module.
- **Model routing:** Bedrock-only, copied from aisecurity.
- **BrightData:** web-access token copied from bugfixing.
- **nginx and TLS:** done at 08:00 with `setup_site.py --no-enable-modsec`, the same flags as aisecurity. The Let's Encrypt certificate runs to 18 January 2027. https://jabra.aunoo.ai/login answers 200, and the API answers 401 without a session.

**Changes from the design, and why.**
- **TheNewsAPI runs only on the G3 groups (EN, JA and DE).** With it on every group, the site would use about 93 of the shared 100 requests a day; on G3 alone it uses about 23. G1, G2, G4 and G5 use NewsFirehose only.
- **G6 (Reddit) is not created.** It stays optional, as the spec says.
- **Relevance threshold is 0.3, not 0.4,** on the groups and the feeds (30). The first pass rejected relevant stories at 0.3: Microsoft's Copilot app for business users, Jamie Dimon barring outside AI agents at JPMorgan, and Genesys agentic orchestration.
- **The topic description was rewritten, and this mattered more than the threshold.** The final score comes from the nova-lite judge, which reads the description. The first version led with "demand for professional headsets", so the judge scored workplace-AI stories with no headset in them 0.1–0.2, even when the embedding similarity was 0.58–0.75. The new description lists the five kinds of story that are relevant without mentioning audio, and the probe scores rose to 0.3–0.5. The description is cached for the life of the process, so the service was restarted at 07:49. Every row rejected under the old description was then re-run (`/var/tmp/jabra_rescore_band.py`). Backup: `app/config/config.json.bak-desc-20261020`.

**Collection routes tested.**
- **RSS, working:** Google Workspace Updates, Microsoft 365 Roadmap, Microsoft 365 Blog, OpenAI News, No Jitter, AV Interactive.
- **RSS, failed or missing:**
  - Zoom newsroom feed: HTTP 500.
  - Anthropic: no feed.
  - Logitech: feed blocked (403).
  - HP, Yealink, Jabra and GN (including GN's Cision feed): no feed found (404).
- The source register (`data/jabra_pov/sources.json`) records each result.

**Document ingest (E1): `scripts/pov_add_document.py`, working.** It takes the first of these that succeeds:
1. a PDF, read with pypdf;
2. a .docx file;
3. the main text of a plain HTML fetch;
4. a BrightData page fetch.
`--text-file` takes a local PDF or text file for the manual route. Three things were learnt while building it:
- **Microsoft:** the earnings event page is an index. The release, transcript and 10-K are .docx files on Microsoft's CDN, and BrightData returns only the navigation of the HTML release.
- **EUR-Lex:** it answers every script with HTTP 202 (a bot challenge), and BrightData times out on it. The battery guidelines and Regulation 2023/1542 are therefore on the manual route.
- **Long documents:** the analysis step writes a 50-word summary, and on a 58,000-character transcript it summarised the opening disclaimer. The script now gives the analysis the passages that mention the PoV's terms (at most 12,000 characters, in document order) and keeps the full text in `raw_articles`.
Loaded so far: the Microsoft FY2026 Q4 press release and transcript.

**Evidence store (E4, part 1).**
- `data/jabra_pov/` holds:
  - `sources.json`: 28 sources with their tested routes;
  - `hypotheses.json`: H1–H6;
  - `drivers.json`: D1–D16, transcribed from the slide;
  - `sectors.json`: 9 cells, all marked as gaps;
  - `evidence.json`, `assessments.json` and `adoption.json`, still empty.
- `scripts/jabra_pov_validate.py` passes on the store. On a planted bad copy it caught all nine planted errors: a zero instead of "not disclosed", a figure with no source or passage, a regional cell with no country or purchasing mechanism, a missing driver, and a dangling evidence id.
- The renderer is not built yet.

**Adoption baseline draft (Q2), 20 October, 08:30 UK.**
- **What it holds:** `data/jabra_pov/adoption.json` has 40 rows from original disclosures. 32 have figures and 8 say "not disclosed". A research agent checked every quoted passage word for word against the page or file it downloaded. The checking script passes.
- **The latest sources** are Microsoft FY2026 Q4 (29 July), Alphabet Q2 (22 July) and Zoom Q2 FY2027 (25 August). Microsoft FY2027 Q1 and Alphabet Q3 are due in late October, which is demo week.
- **The Microsoft figure is "over 30 million" paid Microsoft 365 Copilot seats,** not "30 million". The analysis summary of the press release says "30 million", which is one more reason figures come from passages, not summaries.
- **Not disclosed:**
  - Microsoft: Teams, and the Copilot Chat user count.
  - Google: Workspace paid seats, and Gemini for Workspace users.
  - Zoom: the AI Companion user count, and Workplace and Contact Center customer totals.
  - Anthropic: total business customers, Claude Enterprise seats, and the Claude Code user count.
  - Apple: Apple Intelligence in the enterprise.
- **Unverified and flagged:** OpenAI's "more than 2 million businesses" (31 July) was found only in PYMNTS, so it is labelled independent reporting. openai.com refuses scripts (HTTP 403), so the agent read its posts through Wayback Machine copies and says so in each row. Google's "11 million paying Workspace customers" appears only on third-party sites and was left out.
- **Documents:** 19 source documents are listed in `data/jabra_pov/documents_q2.json` and are being loaded through E1.

**E2, workstream labels: `scripts/jabra_ws_labels.py`, working.**
- **How labels are set:** the matched keyword group sets the label (G1 adoption, G2 voice, G3 regional, G4 demand, G5 voice + health). Approved articles that no group matched get one Jev call with five yes/no questions, and a probability of 0.5 or more adds the label. Labels are only ever added.
- **First run:** 93 of 95 approved articles were labelled. Jev judged 5. Five articles carry two labels.
- **Missing labels:** there are no `ws:demand` or `ws:health` labels yet, because G4, G5 and G3-DE had not had a collection slot.
- **When to run it:** after every collection pass, because the analysis step rewrites `tags` when it re-analyses an article.

**E3, hypotheses in the Forecast Tracker: `scripts/jabra_hypothesis_run.py`, working.**
- **The run:** `2f384ccb-46db-4524-8a2a-10c0826bbd99`, dated 15 October 2025, with H1–H6 as its six scenarios (scenario keys stamped). It does not include the slide drivers.
- **Window:** the scheduled tracker (every 6 hours, `FORECAST_TRACKER_AUTO_RUN=true`) reassesses it over the window from the run date to today, so the live window is the baseline year. The minimum relevance score in that window is 0.3, the same as the collection threshold.
- **First assessment:** a live full-window assessment was started at 08:35 on a corpus that was still being re-scored, so its counts are preliminary.
- **Placebo:** the placebo window is the year before October 2025, and collection does not reach back that far. Expect it to be empty. Report counts, not the baseline-corrected verdict.

**The analysis step invents figures from unreadable input (found 20 October, 08:00 UK).**
- **What happened:** Microsoft serves two of its transcripts as Word files with no `.docx` extension. The script did not recognise them, so BrightData returned the files' raw zip bytes as "text", and the script stored them. The analysis step then wrote fluent summaries with specific financial figures ("revenue of $70.1 billion… diluted EPS of $3.46") that it could not have read from those bytes.
- **Fixed in the script:** both rows were deleted. The script now recognises a Word file by its contents, and refuses raw Office or PDF bytes returned as page text. Both transcripts were reloaded and read correctly (55,075 and 51,709 characters).
- **Not fixed in the platform:** the analysis step has no check that its input is readable text. On any site, a collector that hands it binary or a block page gets back a confident, invented summary.
- **The rule that follows:** no figure goes into an evidence record from an article summary, only from the stored source passage. The checking script enforces that a passage is present, but a person has to compare it with the claim.

**E4, the evidence pack renderer: working.**
- **Data:** `app/services/jabra_pov_pack.py` builds the view model. It reads the store files, plus the keyword groups, feeds, article counts, workstream label counts and the latest hypothesis assessment from the site's database. All joining and counting happens there.
- **Layout:** `scripts/jabra_pov_render.py` only lays it out, on the shared report frame (`html_report_common.html_document`, which carries the EU AI Act disclosure). It writes `data/jabra_pov/out/jabra_pov_pack.html`, or `--out PATH`. `--no-db` renders from the files alone.
- **Sections:** cover with the checking script's result; brief (Q1–Q5); adoption table; workflow and voice; 3 × 3 sector matrix; driver update laid out like Vlad's slide, with the H1–H6 table and the tracker's candidate counts; evidence cards; collection handover; worked cases.
- **Empty sections** say what is missing instead of disappearing. The cover lists every problem the checking script reports, so an unfinished pack cannot pass for a finished one.
- **No totals:** the adoption table is grouped by provider and has no total row. The service never adds rows together.
- **Two optional files** fill the last sections: `brief.json` (`{"Q1": {"answer", "unresolved", "evidence": [ids]}}`) and `cases.json` (`[{"number", "title", "text", "cards": [ids]}]`).
- **Cards:** an evidence record with `"card": true` becomes a card. With none marked, every record becomes a card while there are no more than 12.
- **Tested:** a copy of the store with two sample records (`JABRA_POV_STORE=<dir>`) rendered both cards, the assessed matrix cell and the German translation, and escaped a planted `<script>` tag.
- **Not checked by eye:** there is no headless browser on the host.

**AI news comes from wileytest, not from jabra's own collection (Oliver, 20 October, 08:40 UK).**
- **The decision:** saas and wileytest already collect and score AI news, so jabra does not collect it again. Groups G1 (AI adoption) and G2 (workflows and voice) are off. The OpenAI News feed is off too, because saas collects openai.com: 224 posts since July. The re-score of rejected rows was stopped at 400 of 3,167, since most of those rows came from G1 and G2. The Microsoft 365 blog and roadmap, Google Workspace updates, No Jitter and AV Interactive stay on: neither saas nor wileytest collects them, and they are the spec's core workflow sources.
- **How it comes in:** `scripts/jabra_import_ai.py` reads wileytest's "AI and Machine Learning" topic: 52,122 approved articles since 15 October 2025, all embedded. It asks Jev the five workstream questions about every one and copies the articles placed in at least one workstream into the Jabra topic. Each copy keeps its labels and the tag `src:wileytest`.
  - It is read-only on wileytest and resumable from `data/jabra_pov/import_ai_checkpoint.json`.
  - It judges about 300 articles every 10 seconds, at about $0.04 per million Jev input tokens.
- **Why Jev and not embeddings.** Embedding similarity to the question texts was measured first, across all 52,122 articles, and it does not separate relevant from irrelevant. Rank 1 was "The use of artificial intelligence within the design of automobile roads" and rank 4 an "AI humanizer" advert; 45,609 articles scored above 0.8.
- **The regional question was tightened** after a dry run kept data-centre investments, a Saudi market report and chip-design hiring under "regional". It now asks about change for office or contact-centre workers at employers in the named sectors, and says that infrastructure investment alone does not count. The change is in `scripts/jabra_ws_labels.py`, so E2 uses the same wording. With it, the dry run kept 12 of 600 (2%): the India call-centre chatbot story, Citigroup's developer hours, an ambient-documentation study and Indian voice-AI start-ups, plus a little noise.
- **Known limits of the copied rows:**
  - `category` is wileytest's AI category, not one of Jabra's sixteen.
  - `topic_alignment_score` is Jev's highest probability, not the Jabra relevance check's score.
  - Duplicate labelling does not run on a direct insert, so it is run separately afterwards.
- **saas** (117,908 scored AI articles in the window) is not imported yet. Its schema differs (a `topic_ids` array, no embedding column). It is the source for openai.com posts if they are needed.

**wileytest import finished (20 October, about 09:20 UK).**
- **Result:** Jev judged 51,843 approved AI articles and kept 830: voice 335, adoption 264, regional 232, healthcare 47, demand 22.
- **Duplicate labelling:** the import copied wileytest's `source_type` with each row, so the labeller would have skipped them. That field was cleared on the imported rows and `story_identity.label_unlabelled` was run over the Jabra topic. It found 33 copies of stories already in the collection, which readers hide, and 55 press releases, which this topic keeps (`include_press_releases`).
- **Labels:** E2 was re-run over the 1,263 approved articles.

**In the app and over MCP (Oliver, 20 October): an Explore tab, not a separate page.**
- **Module:** the pack is a registered analysis module, following Swiss Election Watch. `jabra_pov` in `app/core/modules.py` has routes `app/routes/jabra_pov_routes.py` under `/api/pov` and the tab id `pov`. It is enabled only on jabra (`ENABLED_MODULES=jabra_pov`).
- **Routes**, each behind `verify_session_api`:
  - `GET /api/pov/pack`: the view model as JSON (`jabra_pov_pack.to_json`).
  - `GET /api/pov/articles?workstream=`: approved articles carrying a whole `ws:` tag, newest first.
  - `GET /api/pov/export.html`: the emailed pack, as a download.
  - The HTML layout moved to `app/services/jabra_pov_html.py`. `scripts/jabra_pov_render.py` is now a wrapper, and its output is unchanged apart from the live counts.
- **Explore tab "PoV Research":** `ui-next/src/explore/tabs/pov/` (`Pov.tsx`, `panels.tsx`, `usePov.ts`), with `ui/src/services/povApi.ts` reached through `@monolith/povApi`.
  - It has one entry in `lib/tabs.ts` (`module: 'pov'`) and one line in `Explore.tsx`.
  - Sub-tabs: Overview, AI adoption, Workflows and voice, Sectors, Drivers and hypotheses (linking to the Forecast Tracker), Evidence, Articles (workstream picker), Sources and collection, Worked cases. The header has Refresh and Export HTML.
- **jabra now serves the new UI** (`AUNOO_UI_NEXT=1`), as bugfixing does.
- **How the UI was built.** jabra's ui-next source and `ui/src` were copied into `/home/orochford/scratch-jabra-ui`, using bugfixing's `node_modules`.
  - A base build without the tab matched jabra's live assets except `anticipate-*.js`: bugfixing's Anticipate source has Brief-editor changes made after jabra's 18 October bundle.
  - So only the two changed Explore files (`explore-C8zvWRW0.js`, `GeoGlobe-C42P9e0z.js`) and `templates/explore_next.html` were installed. Nothing was deleted, and Anticipate stays on its live bundle.
  - Backup of the previous UI: `/home/orochford/tenants/jabra-ui-bak-pov-20261020/`.
- **MCP:** `app/mcp_access/jabra_pov_tools.py` adds four tools: `get_pov_overview`, `get_pov_section`, `get_pov_evidence` and `list_pov_articles`.
  - They are registered in `tools.py` and refuse to run where the module is off.
  - They carry a `display` text with the pack's rules: no totals, "not disclosed" kept, supplier claims labelled, gaps shown as gaps.
  - The dispatcher still drops rows under 0.4 relevance under `articles`, so MCP shows fewer articles than the tab. The tool description says so.
  - Recipe `pov_question` (Q1–Q5). `Recipe` gained an optional `module` field, so a recipe is listed and served only where its module is on.
- **Tests:** `tests/test_mcp_jabra_pov_tools.py` has 9 tests, covering tools, the module gate, the recipe gate and the routes (401 without a session). All 69 MCP tests pass.

**MCP tested end to end on https://jabra.aunoo.ai/mcp (20 October, about 09:30 UK): 35 of 35 checks pass.**
- **The suite** (`/var/tmp/jabra_mcp_test.py`) used a one-day admin API key, revoked afterwards. It checks:
  - the initialize handshake, the four tools and the `pov_question` playbook in the listings, and 401 for a missing or wrong key;
  - `list_capabilities`, the overview, and all ten sections (adoption matches `adoption.json` row for row);
  - error answers for a bad section, a missing argument, an unknown evidence id and a misspelt workstream;
  - each workstream's total against a direct database count, paging, the `since` filter, and full pages of 50;
  - the playbook's text.
- **OAuth discovery** for a claude.ai connector matches Oviva and Panaya. The unauthenticated 401 carries `resource_metadata`, and dynamic registration is at `/oauth/register`.
- **Two bugs found and fixed:**
  1. **Wrong totals in `list_pov_articles`.** It reported "total 4" for 344 adoption articles. The dispatcher drops rows under 0.4 relevance from a page and then sets `total` to the rows left on that page. The tool now applies the same floor in the query (`workstream_articles(min_alignment=...)`), so the dispatcher has nothing to drop and the totals are right: 314 adoption, 366 voice, 417 regional, 26 demand and 46 health at 0.4 or above. The Explore tab still lists from 0.3.
  2. **Full pages were cut into unreadable text.** A page of 50 exceeded the default 32 KB cap, because primary-document summaries reach about 4,000 characters, and the dispatcher cut it into an unparseable string. Summaries in the MCP answer are now shortened to 600 characters (`summary_shortened: true`), and this tool's cap is 96 KB. A full page is now 32–34 KB.
- **Shared test changed:** `tests/test_mcp_jsonrpc.py::test_prompts` now checks the seven site-wide playbooks in order, and accepts after them only playbooks whose module is on. All 70 MCP tests pass.

**Vendor newsrooms through Market Monitor (Oliver, 20 October: "yes, set it up with a $20 cap").**
- **Why Market Monitor:** the audio vendors' newsrooms have no RSS feeds. The platform's existing route for a vendor's own pages is Market Monitor's vendor tracking: page snapshots in `bw_vendor_snapshots`, the `web_diff` events, and LinkedIn posts and profiles. No new scraper was written.
- **Settings:** jabra's `.env` now has `ENABLED_MODULES=jabra_pov,brand_watcher,market_monitor`, `MARKET_MONITORING_ENABLED=true` and `MARKET_MONTHLY_BUDGET_USD=20`. The budget counts per market, at $1.50 per 1,000 paid records.
- **Market 1, "Professional Audio"** (`/var/tmp/jabra_market_setup.py`, private):
  - It uses the Jabra org profile (id 8) for foresight and creates no profile.
  - Context and exclude terms are set before the first tick. The exclusions cover hearing aids (GN Hearing, ReSound), gaming audio and printers.
  - Sources on: `vendor_web`, `vendor_web_discovery`, `linkedin_company_post`, `linkedin_company_profile`. Sources off: `linkedin_jobs` (HP and Logitech list thousands of jobs) and `crunchbase_company`.
  - There is no market news group or social group. G4 already searches the news for these vendors, and duplicate collection was ruled out.
- **Six vendors,** all marked `incumbent` (collected, but kept off the maturity map and out of Brand Watcher's name matching). Specs are in `/var/tmp/jabra_vendors/`.

| Brand id | Vendor | Website | LinkedIn |
|---|---|---|---|
| 2 | Jabra | jabra.com | /company/jabra |
| 3 | GN Store Nord | gn.com | /company/gn-store-nord |
| 4 | HP Poly | hp.com/us-en/poly.html | /company/poly |
| 5 | Logitech for Business | logitech.com business page | /showcase/logitech-business |
| 6 | Yealink | yealink.com | /company/yealink |
| 7 | EPOS | eposaudio.com | /company/eposaudio |

  - Colliding names use compound keywords only, for example "Poly headset" and "EPOS Audio".
  - GN, Logitech, Yealink and EPOS link their LinkedIn pages from their own sites. Jabra's site builds its footer by script, and HP's Poly page links only HP's main account, so `/company/jabra` and `/company/poly` were taken from LinkedIn's answer (999 = exists, as opposed to 404). Whether Poly's page still posts, and whether the collector reads showcase pages (Logitech), is checked on the first reads.
  - Funding is recorded as "Undisclosed" with a note, because the script has no status for a listed company or a division. Incumbents are not sized, so nothing shown depends on it.
- **First reads:** the script queued LinkedIn profile and post reads. Six Crunchbase reads it also queued were cancelled, since the source is off. `vendor_web` reads were queued by hand for all six vendors. The service was restarted and all three modules registered.

**Executive brief and sector matrix, 20 October, 11:45 UK.**

- **Research:** three agents, one per sector, each covering EMEA, North America and APAC. They searched the jabra collection read-only, primary documents (Destatis, BMW, the Accenture 10-K, Capgemini H1 2026, BLS) and press where companies had not published. They wrote staging files that a merge script renumbered as E13–E35. The new records have `card: false`, so the pack keeps its 12 cards. Store backup: `/var/tmp/jabra_pov_store.bak-20261020-114057`.
- **Fixes before merge:** the Santander passage was checked word for word against the page. Prose in `contradicting_evidence` moved to `contradicting_note`, because that field holds only ids. Two sentences that went beyond their sources were removed or reworded: uncited Porsche and VW cuts, and a guess about where Standard Chartered's cuts fall.
- **Matrix:** all 9 cells assessed. Each cell now has a new `direction` field (grow / hold / decline / unclear) for the workforce that buys headsets. Decline: automotive EMEA (Germany), banking EMEA (Norway, UK), banking North America (US). Hold: automotive North America, consulting EMEA and North America. Grow: consulting and banking APAC, both India. Unclear: automotive APAC (Japan down, India up). The HTML pack and the Explore tab show the direction, the triggers and the gaps (Explore bundle `explore-zYL3QCPf.js`).
- **Drivers:** D10 is supported for the sectors and countries checked. D4 and H5 stay unresolved, because the India build-out is evidenced but no source measures it against EMEA on the same scale. D5 is unresolved, with a warning that 6 of 9 cells hold or shrink.
- **Brief:** `brief.json` answers Q1–Q5 in about 970 words, citing evidence ids, each with a "not yet established" line.
- **Checks:** the validator reports 0 problems, readiness now counts cards separately from records, and the 10 PoV tests pass. The pack was rendered and emailed as an attachment (Resend id `01a158b5`).
- **Incident:** `~/bin/restart_tenant_services.sh` ignores its arguments and restarts skunkworkx, staging and testing. It was run by mistake with `--check jabra.aunoo.ai` and restarted skunkworkx (back up at 11:43). The safe check is `scripts/restart_when_quiet.sh --check <site>`.

**Gap round: China, Middle East and Japan, 20 October, 12:20 UK.**

- **Research:** three agents, one per geography, searched in Chinese, Arabic, Hebrew and Japanese as well as English. They added E36–E59 (China E36–E43, Middle East E44–E52, Japan E53–E59). `scratchpad/sectors/merge_gaps.py` appended the findings to the cells. Store backup: `/var/tmp/jabra_pov_store.bak-20261020-121652`.
- **Checks:** `verify.py` fetched each source again and matched quoted fragments, or every figure for table passages. Corrections:
  - removed an unread AFP claim about Deloitte and PwC in Dubai from E48;
  - put the Lucid passage back in source order;
  - set guessed publication dates for Al Rajhi, Emirates NBD and NRI to unknown;
  - marked that the 43% Emiratisation figure is Emirates NBD's UAE bank, not the group;
  - recorded the prior-year filing URLs for Toyota and NRI.
- **Changes:**
  - Banking APAC moves from grow to unclear, split by country: India grows, China declines, Japan holds, Australia is flat.
  - Consulting APAC stays grow, with India and Japan growing and China declining.
  - Every cell's gap text has been rewritten.
  - D4 and H5 now treat APAC as separate countries.
  - D13 has its first evidence (E48, E45).
  - The brief's Q3 and Q4 are updated; the brief is now about 1,080 words.
- **Result:** the validator reports 0 problems. The pack was rendered and emailed.

**Driver research, 20 October, 12:40 UK.**

- **Research:** three agents covered vendors and products (D2, D3, D6, D9), budgets and cycles (D5, D7, D14, D15) and macro (D8, D11, D12, D13, D16). They added E60–E110 (vendors E60–E75, budgets E76–E90, macro E91–E110). Store backup: `/var/tmp/jabra_pov_store.bak-20261020-124001`.
- **Checks:** every passage was checked against its source or the agent's download, every figure was found, and calculated sums are labelled as ours.
  - We re-ran the USAspending (PSC 5965) and TED (CPV 32342100) API queries; both reproduced exactly.
  - GN's two-column PDFs scramble the extracted text, so we checked those passages fragment by fragment.
- **Classifications:**
  - D6 is challenged: Logitech's headset sales fell 3%, and margins rose at GN and Yealink.
  - D8 is supported: the Fed raised once, the ECB twice and the RBA four times in 2026, and the 10-year yield peaked at 5.31% on 5 October, the highest since May 2002.
  - D16 is supported: NOAA's statement is quoted correctly.
  - Totals: 2 challenged (D1, D6), 3 supported (D8, D10, D16), 11 unresolved, each with what would settle it.
  - Unsourced slide figures: "7%" (PCs 2027), "23–25" and "1.7%" could not be traced to any source.
- **Pack updates:** H3 and H6 have new supporting and counter evidence; the brief's Q4 caveat is updated. The validator reports 0 problems.

**Scheduled collection, 20 October, 12:50 UK.** Three jobs in root's crontab; the old crontab is backed up at `/var/tmp/root_crontab.bak-20261020`.

- **Daily 05:30 — `scripts/jabra_daily.sh`:**
  - moves the wileytest import checkpoint back 3 days, so late approvals are still seen;
  - runs `jabra_import_ai.py`, then `jabra_ws_labels.py`;
  - skips the run if either `.env` is missing (it is encrypted while a service is stopped);
  - logs to `/var/log/jabra_daily.log`.
  - The first test run judged about 300 articles, kept 1 and took 11 seconds.
- **Monday 06:00 — `scripts/jabra_doc_watch.py`:** loads new primary documents through `pov_add_document.py` and emails a list of them.
  - Sources: SEC EDGAR for Microsoft, Alphabet, Zoom, Logitech and HP (8-K item 2.02 exhibit 99 and 10-Q/10-K); GN's report page; Yealink's reports on cninfo; Fed FOMC statements; NOAA's ENSO discussion; EIA's short-term energy outlook.
  - The ECB deposit rate comes from the ECB data API, which records one observation per change, so it is reported in the email but not loaded.
  - The RBA site refuses scripts, so RBA decisions are not watched.
  - We seeded the state with the 116 documents listed today, so there is no backfill.
  - The end-to-end test loaded Logitech's Q1 FY27 exhibit 99 as approved with `primary-document,ws:demand`.
- **Monday 07:30 — `jabra_hypothesis_run.py --assess`:** a Forecast Tracker run with the challenge probes.
- **Not automated:** turning documents into evidence records and driver changes stays a research-and-verify pass.

**Monday pack email, 20 October, 13:30 UK.** The Monday 07:30 job is now `scripts/jabra_weekly_pack.sh`. It runs the Forecast Tracker with the challenge probes, re-renders the pack, and emails it as an attachment through `scripts/jabra_email_pack.py`. The email gives the pack's state and the tracker's candidate counts per hypothesis. Log: `/var/log/jabra_weekly_pack.log`; crontab backup: `/var/tmp/root_crontab.bak2-20261020`. The message was tested with `--dry-run`; the first real send is Monday 26 October.

**Workflow and voice round, 20 October, 14:00 UK.**

- **Research:** three agents covered meeting and office voice AI, contact centres, and the devices bought for AI work. They added E111–E148: meetings E111–E125, contact centres E126–E140, devices E141–E148. We dropped the devices agent's copy of the Teams Rooms speaker-recognition page as a duplicate of E121. Store backup: `/var/tmp/jabra_pov_store.bak-20261020-135052`.
- **Checks:** every passage was re-fetched and matched. `verify.py` now sends an SEC-style User-Agent for sec.gov, which confirmed the Concentrix and TaskUs 10-K figures. We fixed two date fields (E112, E140).
- **New status:** `workforce change` joins the three voice statuses, for headcount records. The renderer and the Explore tab explain it (bundle `explore-S-4c48kj.js`).
- **Pack updates:** the brief's Q1 and Q5 are rewritten, H2 has supporting and counter evidence, and worked case 2 records what was since checked (E141, E120). The brief is about 1,230 words.
- **Incident:** after the duplicate was dropped, the devices ids shifted down by one; the validator caught a citation of E149, and we fixed it.
- **Agent note:** one research agent put the user's email address in the User-Agent of one SEC full-text search request, then switched to a generic contact string.

**Review prep, 20 October, 14:40 UK.**

- **Live MCP:** 36 of 36 checks pass. The evidence check now fetches E1 and expects a refusal for an unknown id. Test key 3 was minted for one day, used, then revoked.
- **Pack links:** a new appendix, "Supporting evidence register", gives every non-card record a link target. Before it, links from the brief, matrix and drivers to E13–E148 went nowhere. Now 148 links resolve to 148 targets.
- **Commit:** `315d94f7` on branch `feature/jabra-pov` in the canonical repo, not pushed. It was built in a temporary worktree from HEAD `25e222ba`, which has since been removed. The commit holds the module, routes, MCP tools, Explore tab, scripts, tests, the evidence store JSON and this spec. Left out: the customer's PDF, datasets, rendered output and job state. The cron lines live only in root's crontab, as logged above.

**Cards swapped, 20 October, 14:55 UK.** At the user's approval, the 12 cards are now E1, E2, E6, E8, E11, E13, E24, E69, E91, E119, E132 and E141; the pre-swap file is backed up at `/var/tmp/jabra_evidence.bak-cards-20261020`. Each card has a full assessment. The pack was re-rendered (0 problems, no dead links) and emailed for the review. Commit `315d94f7` still carries the old card flags in `data/jabra_pov/evidence.json`.

**Keyword fix, 20 October, 15:30 UK.** At the user's request, keyword 40 in G4 ("Jabra G4 Headset demand drivers") changed from "Yealink OfficeZen" to "Yealink ZenOffice32". No Yealink product called OfficeZen exists; the ZenOffice32 is the closest. The client setup document (`data/jabra_pov/out/jabra_site_setup.html`, generated by `/var/tmp/jabra_setup_doc.py`) was rebuilt and re-sent. Vlad's slide text in `drivers.json` still quotes "Yealink OfficeZen", because that is what the slide says.

**Noisy search terms replaced, 21 October, 10:30 CEST.** The collection held 13,564 rejected articles against 1,425 approved. The news search treats a multi-word term as "all these words anywhere", so four generic terms pulled in unrelated stories: "IT budget 2027" (5,027 rejected, 40 approved), "bank office expansion" (1,583 / 28), "global capability centre India" (1,331 / 121) and "return to office mandate" (760 / 18). Samples of the rejects were Malaysian and US public budgets, pension news and weather warnings, all scored 0.10 by the relevance check; only 20 rejected articles scored 0.3 or more. At the user's request we renamed four keywords in place (ids 50, 25, 23, 51 → "enterprise IT spending 2027", "bank headquarters lease", "GCC India headcount", "office attendance mandate employees") and added four (57 "CIO budget headsets", 58 "IT spending forecast Gartner" in G4; 59 "bank opens office hub", 60 "capability centre bank Hyderabad" in G3), then ran G3 and G4 by hand. Renaming in place keeps the old matches pointing at the old ids, so per-keyword counts before 21 October read under the new names.

**"bank opens office hub" removed, 21 October, 10:55 CEST.** Its first run brought 186 articles and the relevance check rejected all 186 (municipal elections, high-street closures, flight news). We deleted keyword 59 at the user's request; it had no alerts or suggestions attached. The same day we also removed internal working notes from the source register (S30 dropped) and the pack's collection section, committed as `5abcedd7`.

**Vendor monitoring brought into the pack, 21 October, 14:40 CEST.**

- **Market link:** the "Professional Audio" market had no collection topic, so its page warned "No collection configured", and two jobs skipped silently: the vendor-post check and the new-company scan. We set `bw_markets.config.collection.topic_name` to the Jabra topic, as peri's market is set up; G4 already searches the vendor and headset terms. Config backup: `/var/tmp/jabra_market1_config.bak-20261021.json`. The vendor-post check then ran by hand: 9 posts, 5 kept, 4 turned away.
- **Evidence:** E149–E161 come from the market's events and articles. They cover Jabra's WorkLife 2026 survey (E149–E151), Jabra Plus service plans (E152, E153), EPOS IMPACT 400 Wireless (E154, E155), HP Poly Focus 6 pricing (E156), Jabra Perform 55 (E157), Evolve3 in India and Yealink's India release (E158, E159), Logitech's battery-repair programme (E160) and Logitech on energy-driven remote-work policy (E161). Each has an assessment. They are linked into D1, D2, D4, D6, D13, D14 and D15 and H1, H2, H4, H5 and H6, and no classification changed. Script: `/var/tmp/jabra_vendor_evidence_20261021.py`; store backups `/var/tmp/jabra_*.bak-20261021-vendor`.
- **Vendor activity section:** it is in the pack, the Explore tab (bundle `explore-DuY1_pBi.js`) and the connector (`get_pov_section vendor_activity`). `select_vendor_events()` in `jabra_pov_pack.py` filters with the market's own context and exclusion terms (`market_corpus`), and drops events whose posts the vendor-post check all rejected. An event's links come from the evidence records that cite its source. Today it shows 11 events and leaves out 12: 7 off-topic, 3 excluded terms (gaming, esports) and 2 rejected posts.
- **Checks:** validator 0 problems; 16 tests pass (`tests/test_jabra_pov_vendor_activity.py`, `tests/test_mcp_jabra_pov_tools.py`); the live connector passes 37 of 37 checks with key 6, minted for one day and then revoked. Jabra restarted at 14:36.
