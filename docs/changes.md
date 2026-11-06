## 2026-11-06 — Public company pages on the three market sites; Cyberfuturists traffic stats and weekly email; investor graph v2; About and Speaking pages written as the firm; Swimlane webinar sponsored

### Goal

This entry covers the afternoon of 5 Nov and the morning of 6 Nov, after the 5 Nov docs commit (`75b1262d`). Oliver asked for:
- a richer investor graph;
- the About, Speaking and Advisory pages to describe the firm rather than him;
- traffic stats for cyberfuturists.com like the ones aisocnews.com has, added to the Monday email;
- the "Tracked on AI and Agentic SOC" link on a Cyberfuturists vendor page to open the company's profile on aisocnews.com. That profile did not exist, so we built one, and Oliver asked us to "keep something good back to justify signing up".

Cyberfuturists SHAs (repo `/home/orochford/sites/cyberfuturists`, which has no docs folder) are marked "cf".

### Feature: a public page for each company on the market sites (`d4fe97e3`, `b5ab4795`, cf `9bb0553`)

Before this, aisocnews.com, securingainews.com and exposuremanagementnews.com had no page for a single company. The public site is one page, and every other path redirects to it. The Cyberfuturists "Tracked on" button therefore went to the front page.

**`app/services/market_vendor_page.py`** (new) builds the page, which `report.html?vendor=<brand id>` serves. On the public hosts that is `/?vendor=<brand id>`: nginx already passes the query string through to `report.html`, so nginx needed no change. **`app/routes/market_monitor_routes.py`** gained the `vendor` query parameter. A brand the market does not track, or one with `role = 'excluded'`, gets a 404.

**What the page shows for free:**
- name, logo, segment and description;
- its tier and band on the Market Maturity Map;
- its Top 40 place, last week's place, its highest place and weeks on the chart, also checking the large-incumbents Top 40;
- website, headquarters, founding year, and staff with the change over the map's period;
- open roles (`market_analysis.open_listings`) and last funding;
- its five latest developments from the last 180 days, using the front page's story cards.

**What it holds back, with this company's own counts.** A box lists what the intelligence feed adds, then a "See plans and pricing" button and a sample question to ask an AI assistant. For Anvilogic it reads:
- the peer comparison and the 10 measures behind its map score;
- the full dated record (3 developments);
- its 2 open roles by title and location;
- 9 headcount readings since 27 Aug;
- all 208 articles and posts we hold.

Each item matches one in `market_subscription._whats_inside`, which names only what a key can reach today.

**Speed.** `material_developments` for the whole market takes about 6 s. The page keeps one copy per market for 15 minutes (`_DEV_TTL`). When the copy is stale it serves it straight away and refreshes it in a background thread (`b5ab4795`). Only the first page after a restart waits; a stale copy is served in 0.04 s.

**Front page.** `_v2_chart` takes a `vendor_href`, so each name in the Top 40 links to its company page. The link carries the reader's signed token or key through `_relink`.

**Cyberfuturists.**
- `scripts/sync_tracked.py` now stores each site's link as `https://<site>/?vendor=<brand id>`.
- `db/load.merge_market_facts` refreshes the link for a site a vendor already lists. Before, it only added new sites.
- `api/vendor_profile.py` uses the stored link when it has `?vendor=` in it, and falls back to the site's front page otherwise.

We ran `scripts/weekly_sync.sh` by hand, which gave 351 of 375 vendors a company link. The other 24 have an empty `tracked_at`, so no market site tracks them.

### Feature: cyberfuturists.com traffic, the same way aisocnews.com counts it (`caadc87f`, `e3f5ad82`, `23228a91`, cf `5d825e9`, `b1d4a5a`, `872fde2`)

**Server log.** **`scripts/market_log_visitors.py`** (root's crontab, hourly at :07) now also reads cyberfuturists.com. It writes into the Cyberfuturists database (`site_log_visitors`, cf migration `db/migrations/008_traffic.sql`), using the same visitor rule and DB-IP network check as the market sites. `cf_is_view` leaves out `/api/`, assets, signed-in areas, `/embed/` and `/.well-known/`. Each vendor profile counts as the page `/vendors/(a vendor)`. Counting starts on 5 Nov, because the old host cyberfuturists.aunoo.ai was mostly our own testing.

**Page script.** cf `api/traffic.py` is `market_audience` without the markets and sponsors.
- It serves `/api/traffic.js` and receives `POST /api/beacon`.
- It counts a reader only after a real input event, and stores a hash made with a daily salt: no IP address, no cookies.
- Both the Astro pages and the React app load it.

cf `b1d4a5a` removed the leftover Lovable `gptengineer.js` script from `web/index.html`.

**Admin > Traffic tab** (cf `web/src/components/admin/TrafficTab.tsx`). It now has:
- the visitors, page views, confirmed readers and engaged reads tiles, with periods of 7, 30 and 90 days;
- a by-day chart of visitors and page views;
- sources, pages and countries;
- an AI section as on aisocnews.com: visitors from AI, assistant reads, AI search indexing, and the three "by" lists (cf `872fde2`);
- outside links clicked;
- a "Daily figures (CSV)" button with the Readers tab's columns, built in the browser because admin calls carry a bearer token.

Chart animation is off, because the screenshot of the two-day chart drew no lines while it was still animating.

**Monday email.** **`scripts/aisocnews_weekly_visitors.py`** adds a cyberfuturists.com section (`cyberfuturists_note`): visitors, page views, by day, sources, top pages, confirmed readers, contact messages, vendor submissions and the automated visits left out. The subject adds "· cyberfuturists.com: N". A failure there leaves the aisocnews.com part intact. The first email goes out on Mon 9 Nov and says the week is partial.

### Fix: vulnerability scanners counted as visitors (`23228a91`)

cyberfuturists.com answers every path with 200, because the React app catches unknown routes. `scan_logs` dropped only non-2xx responses, so a scanner asking for `/.git/config`, `/.aws/config`, `/%2eenv`, `/actuator/env` and the like counted as a visitor, and each probe counted as a page. On 6 Nov 60 of the 68 page views were one scanner.

`PROBE` in `scripts/aisocnews_weekly_visitors.py` matches:
- dot-files, except `/.well-known/`;
- encoded dots (`%2e`);
- `actuator`, `server-status`, `/debug/`, `wp-`, `xmlrpc`, `phpmyadmin`, `cgi-bin`, `/manager`, `.php`, `.env` and similar paths.

A browser that asks for any of them is dropped for that day. This applies to every site the log job reads. The market sites answer these paths with 404, so it changes little there.

### Feature: investor graph v2 (cf `c90be75`, `fcdca30`, `067a241`; `818e5971`, `4ed200b7`, `ca6545fe`)

**Crunchbase rounds.** `brightdata_linkedin.map_crunchbase_company` (`818e5971`) keeps each round's type, its amount where disclosed and its investors, with a lead flag and whether each is a person. It also keeps every news headline that reads like a funding announcement. `scripts/backfill_crunchbase_rounds.py` re-ingests the Bright Data snapshots the provider still holds, with no new collection.

**Cyberfuturists.**
- `sync_tracked` writes each vendor's segment, last round and lead investors into `additional_info.market_facts` on every run.
- It dates the latest round from funding headlines, and ties a headline to a Crunchbase round only by round name, a size within 10%, or an investor named in it.
- `api/investor_types.py` sorts investors into venture capital, corporate, private equity, accelerator, public and angel, using hand-checked lists and name rules.
- The graph shows lead investors in bold and colours vendors by stage. It adds investor-type filters, with accelerators off by default, and "competing bets" (one investor backing two or more vendors in one segment).
- It also adds "Last 12 months only" and a Recent rounds list.

**Embed.** The embed on the market sites now has the side lists and posts its height; the market page resizes its frame (`4ed200b7`). `?europe=1` opens it with European vendors only (cf `067a241`).

**European vendors switch** (`ca6545fe`). On markets with `config.region_filter`, which today is aisocnews.com only, `?region=europe` limits the vendor views to vendors headquartered in Europe. Those views are the Top 40, who moved, attention, hiring and most active. News and totals still cover the whole market, and a note on the page says so.

### Fix: Cyberfuturists vendor pages (cf `9aaaad5`, `91a103d`, `970cc75`; `97abc80c`)

- **Tracked vendors read as untracked.** Tracking came only from developments in the last 180 days, so 197 of 351 tracked vendors said our sites did not track them. It now comes from `tracked_at`.
- **Incidents.** An untracked vendor gets one sentence instead of a "no incidents" claim we never checked. The panel, now called "Incidents and security flaws", shows only when there is one.
- **Security flaws as incidents.** In the market review (`market_post_review.py`, `market_actor_review.py`), a CVE or advisory for the vendor's own product now counts as an incident. A flaw the vendor found in someone else's product stays research. This applies to posts reviewed from now on; we did not redo earlier reviews.
- **Vendor search.** Hovering a search result rebuilt the list under the pointer, so a click never landed. Fixed.

### Copy: Cyberfuturists pages written as the firm (cf `0117640`, `6ec3e0e`, `dcebcb8`, `32dbdc9`)

- **The promise.** The Home and About lines now read "Transparent, explainable and no pay to play."
- **About.** "What we research now" and the coverage areas describe the firm's markets: AI and Agentic SOC, Securing AI, Exposure Management, Ambient AI in Healthcare and European Sovereign Technology. Before, they described one analyst.
- **Speaking, Advisory and Home webinars.** These now speak as "we" and "our analysts". They name Oliver as the person who leads the research.
- **`/analysts`.** It now goes to `/about#analysts`, and cf `web/src/pages/Analysts.tsx` was deleted.

At Oliver's request, the home hero line, the Contact card, the Curious AI newsletter and the "Led by Chief Futurist" card stay personal.

### Ops: sponsor panel (data only, no code)

We added the Swimlane webinar "AI Reasoning Meets Reliability: A Model for AI Security Operations" to aisocnews.com as `market_featured` #6:
- sponsored, placement both, sort -3, so it sits first;
- it ends at 2026-11-12 17:00 UTC;
- it links to the Zoom sign-up page from the LinkedIn post's comments, with the post's picture as its image.

On securingainews.com and on exposuremanagementnews.com (both markets 1 and 2), we added the four items live on aisocnews.com: Swimlane, Intezer, the Anvilogic whitepaper and the Spectrum report. securingainews.com already had Spectrum. We used `scripts/market_featured.py add` with the same fields, then purged the nginx micro-caches.

### Verification

- **Company pages built offline** (`/var/tmp/vp/render2.py`) on each site's own tree, with no part left out (no "company page:" warning):

  | Site | Pages | Failures | Time |
  |---|---|---|---|
  | bugfixing (market 2) | 121 | 0 | 10.6 s |
  | aisecurity (market 1) | 53 | 0 | 8.9 s |
  | ctem (market 2) | 194 | 0 | 3.8 s |

- **Company pages live:**
  - `https://aisocnews.com/?vendor=49059` answers 200 with the title "Anvilogic — AI in the SOC", in 9.1 s cold.
  - `?vendor=1` answers 404.
  - `securingainews.com/?vendor=18` (Adversa AI) and `exposuremanagementnews.com/?vendor=196` (Siemba) answer 200.
  - Top 40 rows link to `?days=30&view=v2&vendor=107`, and so on.
  - `/api/public/vendors/anvilogic` on Cyberfuturists returns `tracked_on` `https://aisocnews.com/?vendor=49059`. Playwright confirmed the button's link.
- **Scanner rule:** it matches `/.git/config`, `/%2eenv`, `/actuator/env`, `/manager`, `/server-status` and `/debug/vars`. It does not match `/.well-known/security.txt`, `/about`, `/vendors/anvilogic` or `/manager-tools`.
- **Log job re-run:**

  | Site and day | Before | After |
  |---|---|---|
  | cyberfuturists.com, 6 Nov | 4 visitors, 68 page views | 2 visitors, 8 page views |
  | cyberfuturists.com, 5 Nov | 19 visitors, 93 page views | unchanged |
  | aisocnews.com, 5 Nov | 26 visitors | 25 visitors |

- **Traffic tab:** a Playwright screenshot shows the AI section and both chart lines. The CSV downloaded with the ten expected columns.
- **Weekly email:** a dry run for the week to 8 Nov gave the subject "aisocnews.com visitors, week to Sun 8 Nov: 115 · cyberfuturists.com: 17". The cyberfuturists.com figure was taken before the scanner fix.
- **Sponsor items:** each of the four titles appears once on `securingainews.com/`, `exposuremanagementnews.com/` and `exposuremanagementnews.com/europe`.

### Propagation

- **Company page.** bugfixing has it. ctem got the three files copied, because they were identical to canonical HEAD. aisecurity's `market_report_html.py` and `market_monitor_routes.py` are older than canonical: it lacks `ca6545fe` and the adjacent-vendors line. So we copied the new module and applied the three small edits in place, rather than copying whole files. We restarted all three with `scripts/restart_when_quiet.sh`, then restarted bugfixing and aisecurity again (09:41 and 09:42) for `b5ab4795`. ctem's first restart (09:32) already had it.
- **`818e5971` and `97abc80c`.** Identical on aisecurity and ctem.
- **`ca6545fe`.** On bugfixing and ctem, not on aisecurity. It only acts where `config.region_filter` is set, and only bugfixing market 2 sets it.
- **Log job and email.** These run from bugfixing only (root cron), so nothing needed copying.
- **Cyberfuturists.** The web app was rebuilt and `cyberfuturists-site.service` restarted after each change.

### Lessons

- An app that catches every route answers 200 to scanners. A status-code filter alone does not keep them out of visitor counts.
- A Playwright session sets `navigator.webdriver`, so the page script never fires under it. Test the beacon with direct POSTs and delete the test rows.
- aisecurity has drifted from canonical in `market_report_html.py`. Patch it in place, or bring it up to date on purpose; do not copy the whole file.

### Later on 6 Nov: company pages show the whole description; cyberfuturists.com home, research and contact pages reworked

Oliver reviewed the company pages and cyberfuturists.com in the afternoon. The fixes below came out of that review, one request at a time. Cyberfuturists SHAs are marked "cf" as above.

**Company descriptions and the subscriber box (`da5e93d3`).** `app/services/market_vendor_page.py` cut the description at 420 characters with an ellipsis. Most descriptions are longer: 280 of the 396 profiles across the three sites run past 420, up to about 2,000. The page now shows the whole text. Oliver also asked us to rewrite the box on what the feed adds:
- It is now headed "What subscribers get on <company>" and opens "Subscribers ask their AI assistant and it answers from our data, which includes:".
- Each item is one short sentence.
- The developments item only appears when the page shows fewer developments than we hold (`len(devs) > SHOWN_DEVELOPMENTS`). Before, it offered "the full dated record" even when the page already showed all of it.

Some descriptions are the company's own LinkedIn copy, so the full text now shows things the cut used to hide, such as Anvilogic's "We're hiring" line.

**Feed health reports how much we processed (`a0254302`, `a3eb6f3d`).** `health()` in `app/services/market_feed_provision.py` returns three new 30-day figures for the market:
- `articles_30d`: distinct articles and posts tied to one of the market's vendors (`bw_article_categories.classified_at`).
- `vendor_readings_30d`: `bw_vendor_snapshots` rows for the market's vendors, leaving out `funding_wrong_company`.
- `records_considered_30d`: the candidate records `material_developments` reviewed to produce the page's developments.

cyberfuturists.com adds these up for its home page (below).

**cyberfuturists.com home hero (cf `1d4b62e`, `ad0db2c`, `aebf29e`, `aa7bcf7`).**
- **The card's rows.** We removed the "Analyst · Oliver Rochford" row. The card now reads as a funnel over 30 days: Data points, Signals reviewed, Signals published. Oliver asked for this because the old "Signals" row (332) looked far too small for 30 days' work. The 332 counts only what the market pages published.
- **Where the figures come from.** `_market_counts_30d()` in `api/main.py` replaces `_market_signals_30d()`. It reads each site's feed health. `site_stats` writes `datapoints_30d` and `signals_reviewed_30d` into the content snapshot, and keeps the last good value if a site does not answer.
- **Other hero changes.** The EU badge now follows the eyebrow text (`Eyebrow.astro`). The first button reads "Vendor? Submit your data". The intro adds "Our research is data-driven and transparent: every finding shows its sources."

**Home and Research page layout (cf `1d4b62e`, `6af1b4b`, `aa7bcf7`).**
- **Find a vendor.** The results list showed at most 6 matches and could not scroll. It now shows up to 50, in a list that scrolls inside the card (`SearchCard.tsx`, `SearchCard.css`). /vendors in the web app now uses the same search card. It is copied into `web/src/components/vendors/` with the marketing tokens it needs set on `.psearch`, because the web app does not define them.
- **Its position.** Find a vendor moved from just under the hero to the foot of the home and Research pages. Its own top padding is gone. Before, it stacked on the next section's padding and left a 240px gap.
- **RFP Builder beta card.** A new card, "Join the beta" (`/auth?as=end_user&tab=register&next=/rfp`), sits in the market sites section. It went first under Find a vendor, and Oliver said the two calls to action sat too close together.

**140px under the menu on every page (cf `e02bf6b`).** Marketing pages had 184px between the menu and the first card (`HeroSection` `pt-65`), and web app pages had 96px (`PageHero` `md:pt-24`). Both are now 140px (`pt-54` and `md:pt-[140px]`).

**Paper downloads (cf `e02bf6b`, `e4ac725`).** Oliver reported that the PDFs on `/research/ctem-in-europe` could not be downloaded. Two separate bugs caused it:
1. **The button never worked.** The page's browser script imported `content/papers.ts`, which imports `live.ts`, which uses Node's `process`. The script threw `ReferenceError: process is not defined` on load, so the button had no click handler for anyone. The labels it needs now live in `content/paper-page.ts`, which has no imports.
2. **Google sign-in came back signed out.** Google sign-in returns to the starting page with the session in the URL hash (`#cf_session=`). Only the web app read and stored that hash. `BaseLayout.astro` now does the same on every marketing page.

**Research items (DB changes, cyberfuturists `content_items`).** These went in by SQL, matching what Admin > Content writes, and the site was rebuilt after each:
- "AI SecOps Market Shape" is renamed "AI SOC Vendor Strategies". The slug stays `ai-secops-market-shape`, so old links work. The static fallback titles in `papers.ts` and `research-page.ts` match.
- We added "Platformization vs Best-of-Breed", Oliver's 23-page slide deck from 7 Aug 2025: id `070d3667-…`, kind `tool`, source "Presentation", access `end_user`. Page 1, rendered with `pdftoppm`, is its cover. It went in as a paper first and moved to "Tools and working material" at Oliver's request.
- CTEM in Europe is now `access = 'public'`.
- Oliver set the gating rule: which papers need sign-in varies per paper, and he decides it in Admin > Content > Access.

**Contact page (cf `1d4b62e`).** A "Book a call" button now opens `https://calendar.app.google/wFofEQQpr2F38jqf6`.

#### Verification (later on 6 Nov)

- **Company pages:** a live fetch of `securingainews.com/?vendor=25` returned a 980-character description and the heading "What subscribers get on Aembit". `aisocnews.com/?vendor=49059` returned 1,081 characters.
- **Feed health:** `_developments_30d` on bugfixing market 2 returned 116 developments, 19 signals and 4,125 records considered. `_market_counts_30d()` returned signals 332, data points 28,844 and reviewed 16,652.
- **Gaps:** a Playwright measurement of the menu-to-card gap gave 140px on `/`, `/contact`, `/research`, `/research/ctem-in-europe`, `/vendors`, `/investors` and `/rfp`.
- **Downloads:**
  - Signed out, the button went to `/auth?as=end_user&next=/research/ctem-in-europe`, with no page errors.
  - With a minted staff session, it downloaded "Cyberfuturists CTEM in Europe Report.pdf" (3,002,601 bytes). We deleted the session file afterwards.
  - After the access change, it downloaded signed out.
- **Sign-in hand-off:** a fake `#cf_session=` hash was stored in localStorage, and the hash was removed from the URL.
- **Search:** typing "a" gave 50 rows, with a list `scrollHeight` of 3,400 against a `clientHeight` of 408. /vendors also gave 50 rows.
- **Layout:** the section order from Playwright puts the RFP card after the market sites, and "Find a vendor" second to last on both pages.

#### Propagation (later on 6 Nov)

- **Code.** `market_vendor_page.py` and `market_feed_provision.py` were identical to canonical HEAD on aisecurity and ctem, so we copied the whole files.
- **Restarts.** We restarted all three sites with `scripts/restart_when_quiet.sh` three times:
  - 12:42–12:55, for `da5e93d3`;
  - 13:33–13:35, for `a0254302`;
  - 13:40–13:43, for `a3eb6f3d`.

  Each run reported 0 tracebacks. The first attempt passed full names (`bugfixing.aunoo.ai`), which the script turns into `bugfixing.aunoo.ai.aunoo.ai`. It restarted nothing, and we stopped it.
- **cyberfuturists.com.** We rebuilt it with `content.rebuild_site()` and `npm run build` in `web/`, and restarted `cyberfuturists-site.service`. `web/dist` held root-owned files from another build, which made `npm run build` fail with EACCES. `chown -R orochford web/dist` fixed it.

#### Lessons (later on 6 Nov)

- `restart_when_quiet.sh` takes short site names (`bugfixing aisecurity ctem`), not domains.
- In an Astro page, a `<script>` that imports a content module bundles everything that module imports. Anything touching `process`, `fs` or `path` breaks the page in the browser. Keep browser-side labels in a module with no imports.
- When listing an uploads folder, do not pipe it through `head`. A cut-off listing made us report the CTEM PDF as missing when it was there.

### Last changes on 6 Nov: company page feed box rewritten; home hero and Contact wording

**Feed box on company pages (`f98bf5b3`).** Oliver called the earlier rewrite "terrible" and pointed at the subscribe page (`/api/market-monitor/markets/2/subscribe`). The box in `app/services/market_vendor_page.py` now uses the subscribe page's terms:
- The heading is "Track <company> in the intelligence feed".
- The opening says the page stays free and the feed is the data underneath it. It says our analysts check the feed every week, with the source on every finding, and that it goes into Claude, ChatGPT, Copilot or the reader's own agents.
- Each list item says what the reader learns about the company, with the company's own count in brackets, such as "(209 so far)".
- "The 10 figures behind its place on the map" is gone, and so is the unused `inputs` count.
- The developments item shows again whenever the company has any, because the feed holds the dated record.

**cyberfuturists.com wording (cf `ce681f4`, `f983e56`, `86a9dc9`).**
- On Contact, "Schedule a Meeting" now uses the same booking page as "Book a call" (`wFofEQQpr2F38jqf6`). The old link (`AvgNABzyvbcPaPLH9`) is gone from the site.
- The hero intro ends "Our research is data-driven and transparent." It no longer adds "every finding shows its sources".
- The line under the intro reads "Independent · Data-driven". It used to read "Independent · Every finding sourced".

**Verification.**
- Live fetches after the restart returned "Track Aembit in the intelligence feed" on `securingainews.com/?vendor=25`, Anvilogic on aisocnews.com (`?vendor=49059`) and Siemba on exposuremanagementnews.com (`?vendor=196`).
- An offline render of Anvilogic showed the five items, with its counts: 2 open roles, 9 readings since 27 Aug 2026, and 209 articles and posts.
- On cyberfuturists.com, `/contact` has two links, both to `wFofEQQpr2F38jqf6`. The home page no longer contains "Every finding sourced".

**Propagation.**
- We copied `market_vendor_page.py` whole to aisecurity and ctem, because both matched canonical HEAD.
- `restart_when_quiet.sh` restarted bugfixing at 14:24, aisecurity at 14:25 and ctem at 14:28, with 0 tracebacks. systemd also shows the three services starting at 14:11–14:14, and the new box was live from then.
- We rebuilt cyberfuturists.com with `content.rebuild_site()`.

### Personal-email end users wait for approval; RFP card says "free for enterprises"

**RFP beta card (cf `06703e6`).** The home page card's note now reads "Free for enterprises. Sign up with your company email."

**Approval queue for personal-email sign-ups (cf `8000d32`).** Oliver first asked to block personal email domains, then asked to send those accounts to us for approval instead, "same as vendor submissions and corrections". Before this, sign-up accepted any address.
- **Migration.** `db/migrations/012_end_user_approval.sql` adds `profiles.approval` and `profiles.approval_reason`. `approval` is NULL for approved accounts (every existing one), `'pending'` or `'rejected'` otherwise. We applied it to the `cyberfuturists` database by hand with psql.
- **Sign-up.** `api/main.py` has `PERSONAL_DOMAINS`, about 40 providers such as gmail.com, outlook.com, yahoo.com, icloud.com, proton.me and gmx.de. When an end user signs up with one of these, by email (`/api/auth/signup`) or Google (`_google_end_user`, new accounts only), the account is created with `approval = 'pending'` and the reason "personal email address (<domain>)". `_approval_needed_mail` emails `CONTACT_NOTIFY` with a link to Admin > Accounts. Company addresses and vendor sign-ups are unchanged.
- **No rights while pending.** `caller()` returns the role `pending` for any account with an approval flag. The checks that need `end_user` therefore refuse it: `content._can_download` and the RFP API. The generic `/api/db` profile update now drops `approval` and `approval_reason` along with `user_type`, so users cannot approve themselves.
- **Admin.** `POST /api/admin/users/{uid}/review` takes `{approve}` and either clears the flag or sets it to `'rejected'`. Approving emails the user. The admin summary returns `accounts_pending`, and the Accounts tab label shows the count. `UsersTab.tsx` gets an "Accounts to approve" card with Approve and Reject buttons, plus a badge on held accounts.
- **What the user sees.** `ProtectedRoute` shows a new `AwaitingApproval` page while the profile has an approval flag. Its wording differs for pending and for rejected accounts. `RegisterForm` asks end users for a company email and says that a personal address waits for approval.

**Verification.** We ran the real app in-process with `TestClient`, with `_send_mail` replaced by a recorder, so no email went out:

| Check | Personal address (gmail.com) | Company address |
|---|---|---|
| Sign-up | 200, `approval: pending`, reason "personal email address (gmail.com)" | 200, no flag |
| Gated download | 403 | 200 |
| `GET /api/rfp/projects` | 403 | 200 |

- An `/api/db` update that tried to set `approval` to NULL left it at `pending`.
- `accounts_pending` showed 1. The review call returned `{'ok': True, 'approval': None}`.
- The recorded emails were: a confirmation to each user, the "account to approve" email to Oliver, the normal new-account email for the company address, and the "approved" email.
- We deleted both test accounts afterwards.
- Not tested: Google sign-up with a real personal Google account, because it needs a live login. It uses the same `_personal_email` check.

**Propagation.** cyberfuturists only. The web app was rebuilt and `cyberfuturists-site.service` restarted.

## 2026-11-05 — Cyberfuturists moves to cyberfuturists.com; Securing AI and Exposure Management in Europe on their own domains; site copy rewritten; Services merged into Vendors and End Users

### Goal

Oliver asked for the Cyberfuturists site (built at cyberfuturists.aunoo.ai) to take over cyberfuturists.com from the old GoDaddy site. Over the day he also renamed the AI Security market to "Securing AI" (aisecwire.com became securingainews.com), asked for the site copy to read like a real company website, added two analysts, and simplified the menu. Most of the work is in the Cyberfuturists repo (`/home/orochford/sites/cyberfuturists`, which has no docs folder of its own); the market-page changes are in this repo. Cyberfuturists SHAs are marked "cf".

### Ops: cyberfuturists.com points at this server (cf `62cf043`, `e0017f8`)

At GoDaddy, Oliver replaced the two A records on `@` (GoDaddy website builder, `13.248.243.5` and `76.223.105.230`) with one A record to `5.9.100.178`. MX, SPF and Microsoft 365 records were left alone; email still runs through Outlook. We issued a Let's Encrypt certificate for `cyberfuturists.com` and `www` (certbot `--webroot /var/www/html`).

The nginx file keeps its old name, `/etc/nginx/sites-available/cyberfuturists.aunoo.ai` (copy in cf `deploy/nginx-cyberfuturists.aunoo.ai.conf`). cyberfuturists.com is now the site. `www` and every page on cyberfuturists.aunoo.ai answer 301 to cyberfuturists.com, but the old host still serves `/api/` itself, because the market sites call it. Paths from the old GoDaddy site redirect to their new pages: `/about-the-cyber-futurists`, `/privacy-policy`, `/formats-and-fees`, `/resources`, `/ctem-in-europe`, `/when-marketing-fails`, `/security-pipeline-report` and `/secops-at-the-nexus-of-ai` (the last goes to Daylight's landing page). `CF_SITE_URL` in cf `api/.env` and `site` in `marketing/astro.config.mjs` are now cyberfuturists.com.

Google sign-in for staff was switched on. Oliver created the OAuth client with the redirect URI `https://cyberfuturists.com/api/auth/google/callback`; `CF_GOOGLE_CLIENT_ID` and `CF_GOOGLE_CLIENT_SECRET` are in cf `api/.env`. `GOOGLE_CALLBACK` in cf `api/main.py` reads an optional `CF_GOOGLE_CALLBACK` override, which is currently unset.

### Incident: a sponsored report was a free public download for about an hour (cf `8f1b5c5`, `987912c`)

The old GoDaddy site linked three PDFs on `img1.wsimg.com`. To make it safe to cancel GoDaddy's website builder, we copied them onto our site. One of them, filed as "Emerging Cybersecurity Technology", turned out to be the Security Telemetry Pipelines report under its series name. It is byte-for-byte the same file (md5 `6d0378f5…`), Auguria sponsored it, and our site gives it only to signed-in end users. For about an hour it was a public download, which broke the rule that we never ungate a sponsored paper.

We found it while relabelling the item, by reading the PDF's cover. The copy was moved out of `uploads/content`, and the "Emerging Cybersecurity Technology" content item went back to draft. The real Security Telemetry Pipelines page is unchanged and still gated. The other two PDFs, AI SecOps Market Shape and the Service Overview, name no sponsor and stay public.

### Feature: Exposure Management and Securing AI on their own domains (`14559946`, cf `987912c`, `5a0a943`)

**exposuremanagementnews.com.** Every Cyberfuturists link to the Exposure Management market now uses the new domain. That covers the market card, the "Markets we track" list, the latest-news feed (the old ctem feed URL had started redirecting to HTML), the vendor "tracked on" links and the weekly sync. In the cf database we updated the microsite card, the `feeds` row and 90 vendors' `tracked_at` links. `CF_SITE` in `app/services/market_report_html.py` is now cyberfuturists.com on bugfixing, aisecurity and ctem.

**Europe view at `/europe`.** The Global/Europe switch sent readers to ctem.aunoo.ai, because the new domain only served the global market. `/etc/nginx/sites-available/exposuremanagementnews.com` now proxies `/europe` to ctem market 1 with its own micro-cache entry. It also lets market 1's beacon and form paths through: the location regexes now match `markets/(1|2)`. On ctem, `bw_markets.config.market_switch` for markets 1 and 2 points Europe at `https://exposuremanagementnews.com/europe`. The page's section links are relative (`?section=…`), so they stay on `/europe`.

**Securing AI.** On aisecurity, `bw_markets.name` for market 1 became "Securing AI", and `config.chart.title` became "Securing AI Top 40 Movers". `CF_INVESTOR_NETWORK` in the aisecurity `.env` is now `1:Securing AI`. The internal topic name "Market Monitoring AI Security" stays, because articles are filed under it. On Cyberfuturists, the name, colours, links, latest feed and weekly sync changed, along with the market card, the `feeds` row and 53 vendors' `tracked_at` links. The internal key `aisecwire` stays.

### Fix: market page header and menu (`66b05d6d`, `d4c82816`)

**`app/services/market_report_html.py`** (bugfixing, aisecurity, ctem):
- **Long market names.** "European Exposure Management Market" filled the header's flex row, so the Global/Europe and 7/30/90 days buttons wrapped below the title. The title column now has `flex:1 1 20rem; min-width:0`, which makes the title wrap onto two lines while the buttons stay top right. On narrow screens the buttons still wrap below.
- **"Sections" label.** Removed from the section menu.
- **Aunoo link.** "made using Aunoo" no longer links to aunoo.ai on Cyberfuturists-branded sites, because Aunoo is now Cyberfuturists' own intelligence platform.

### Feature: site copy, analysts and menu (cf `79bba3e` … `89f9fd3`)

**Copy.** Oliver rejected the first rewrites as AI-sounding, then the Simplified Technical English pass as robotic. The final copy was written by hand on every page in a plain company voice, using his own phrases ("How we can work together", "Who's Funding Who?", "Check out the full network", "tracked continuously"). The research and market site cards live in the cf `content_items` table, and we edited them there.

**Analysts.** An Our Analysts section on About, with a "Meet Our Analysts" button in the leadership card:
- Oliver, with the new headshot from `83a.jpg`;
- Lamine Aouad, Chief of Research, covering cybersecurity and AI;
- Ryan Marohn, analyst for ambient AI in healthcare.

The new headshot replaced the old photo everywhere, including `/analysts`, which had loaded an old file from the previous site's Supabase storage.

**Menu.** "Market Sites" is now "Market Intelligence". "Sponsor Research" is now "Vendors" and sits before End Users. The Services tab is gone:
- Vendors took advertising, report sponsorship, AEO/GEO, analyst advice, supporting content, speaking and the Service Overview download.
- End Users took the data feeds, analyst calls and an investor card.
- About took Coverage Areas.
- `/services` answers 301 to `/sponsor-research`.

**Aunoo.**
- About has a "Data-Driven Research" section naming Aunoo as our intelligence platform, and the Data Feeds page names it too.
- "made using Aunoo" shows, unlinked, in the market intelligence sites section.
- The home hero shows "Powered by aunoo" under the four figures, as well as the corner badge.

**Home page.** It lists four market site cards, including "Exposure Management in Europe" (a `content_items` row), and eight tracked markets. The ambient AI market shows "with Ryan Marohn", linked to his analyst card. The market intelligence sites section now ends with Oliver's line "Available via MCP for AI as well as humans." (cf `1395db5`, reworded in the next commit).

### Verification

- **DNS:** `dig` at ns13/ns14.domaincontrol.com, 8.8.8.8 and 1.1.1.1 returned `5.9.100.178` for cyberfuturists.com, and the same for securingainews.com at ns41/ns42.
- **Redirects:** `curl` returned 301 for www, every old GoDaddy path listed above, cyberfuturists.aunoo.ai pages and `/services`.
- **APIs:** `cyberfuturists.aunoo.ai/api/auth/google/config` answered 200, and `/api/auth/google/config` reported `"enabled": true`.
- **Google sign-in:** following the start redirect landed on Google's sign-in page with no `redirect_uri_mismatch`.
- **PDFs:** `/api/content/<id>/file` served the AI SecOps Market Shape PDF (749,444 bytes), and `/downloads/cyberfuturists-service-overview.pdf` served 7,767,298 bytes. The removed copy now answers 404.
- **Exposure Management:** a Playwright click test went Global → Europe → Market moves → Global, and every step stayed on exposuremanagementnews.com. Measured header boxes after the fix: the Europe title column is 881 px wide and the buttons sit at x 1053.
- **Market sites:** after the restarts, `curl` found 0 `href="https://aunoo.ai` and 0 `n-jump-label">Sections` on aisocnews.com, securingainews.com and exposuremanagementnews.com.
- **Rendered pages:** every changed page was read as rendered text with Playwright (`/var/tmp/cfcheck/text.mjs`) and checked against screenshots. New copy passed `check_ai_tells` with a "clean" verdict.

### Propagation

- **Market pages** (`market_report_html.py`): bugfixing (canonical, committed), copied to aisecurity and ctem. Restarted with `scripts/restart_when_quiet.sh`: bugfixing 11:50 and 12:31, aisecurity 11:48 and 12:32, ctem 11:48 and 12:34. None of the restarts logged tracebacks. Other tenants don't use Cyberfuturists branding, so they need nothing.
- **Changes outside version control:**
  - `/etc/nginx/sites-available/exposuremanagementnews.com` (the `/europe` block and the market 1 paths) is in no repo; a backup is at `/var/tmp/cfcheck/nginx-emn.bak-*`.
  - The ctem `market_switch` config, the aisecurity market name and chart title, `CF_INVESTOR_NETWORK`, and the cf `api/.env` settings are database or `.env` state.
  - The cf `content_items`, `feeds` and `vendordata` edits are database rows.
- **Cyberfuturists:** all cf commits are on its `main`. The site is rebuilt and the API restarted.

### Lessons

- **Read a PDF's cover before publishing it.** Do this before attaching or ungating any PDF taken from an old site, because a file named after a series can be a sponsored report.
- **This server's DNS cache goes stale after a GoDaddy change.** It reported the old A records for both cyberfuturists.com and securingainews.com after they had switched. Run `resolvectl flush-caches`, or `dig @<authoritative NS>`, before telling Oliver a domain has not moved.

## 2026-10-27 — Reddit seeding detector built: finds coordinated Reddit posts in market topics, admin panel, theme collection

### Goal

Build the detector in `docs/SPEC_reddit_seeding_detection.md`. An analyst report showed nine young accounts seeding posts about Mate Security into security subreddits, and one of those posts became "Theme 7" in the AI SOC briefing. The detector finds groups like that from the posts themselves, and keeps their posts out of every market page.

### What it does

Once a day per market, `app/tasks/market_monitor._detect_seeding` (source `seeding_detection`) runs `market_seeding_store.run_seeding_detection` in a thread on its own connection:

- It loads the market topic's Reddit posts from the last 90 days, plus those of any Reddit theme mapped to the market.
- It links posts that are near-copies by different accounts, or that name the same vendor in a six-hour burst across subreddits. It keeps groups with at least three accounts.
- It looks up missing account creation dates through Xpoz, at most 25 per market per run (2 credits each), and grades each group. "Probable" needs accounts created within 21 days of each other plus two post signals.
- With `SEEDING_WRITE=1` it sets `review_verdict='excluded'`, `review_kind='seeding'` on the probable groups' posts in `bw_market_articles`, saving the earlier verdict in `review_check.seeding`. Every market reader already leaves out excluded rows. Posts that no longer qualify get their verdict back. Without the flag it stores the run and changes nothing else. **The flag is not set on any site yet.**

The rules are in `app/services/market_seeding.py`, which has no database access. On bugfixing market 2 they find exactly the two known groups: the Mate campaign (6 accounts, 7 posts) and the August copies (3 accounts, 4 posts), both probable.

### New files

- `app/services/market_seeding.py`, `app/services/market_seeding_store.py`: rules, and the run with its writes, restores and dismissals.
- `app/services/seeding_shared.py`: a shared list of flagged accounts at `_shared/seeding_accounts.sqlite`. Another site's flag marks posts as evidence only.
- `alembic/versions/mm_043_market_seeding.py`: `market_seeding_runs`, `market_seeding_dismissals`.
- `alembic/versions/mm_044_reddit_theme_groups.py`: `keyword_groups.subreddits`, `theme_market_id`.
- `scripts/seeding_measure.py`, `scripts/seeding_sweep.py`, `scripts/reddit_theme_route_probe.py`, `scripts/seed_reddit_themes.py`.
- `ui-next/src/explore/mm/views/voices/SeedingPanel.tsx`: the "Suspected seeding" panel in the Market Monitor Voices view. Only admins can see it, and an admin can dismiss a group, with a reason, as an optional undo.
- Tests: `tests/test_market_seeding.py`, `tests/test_seeding_identity.py`, fixture `tests/fixtures/market_seeding/ai_soc_reddit.json`.

### Changed files

- `app/services/social_profile_service.py`: `fetch_identity`, an account lookup that reads only the creation date and leaves stored profiles alone. Xpoz answers a missing Reddit account with an empty record, which counts as "not found".
- `app/collectors/xpoz_collector.py`, `app/tasks/keyword_monitor.py`: a keyword group with `subreddits` reads each subreddit once per check (`get_subreddit_with_posts`, 100 posts for 2 credits) and keeps the posts that pass the theme filter.
- `app/services/xpoz_budget.py`: the `reddit_theme` daily allowance (`XPOZ_REDDIT_DAILY_CREDITS`, default 100), separate from Reddit keyword searches.
- `app/services/market_briefing.py`: the facts carry `seeding_excluded`, a count with no names.
- `app/routes/market_monitor_routes.py`: `GET /markets/{id}/seeding` and `POST /markets/{id}/seeding/{group_key}/dismiss`, both admin-only.

### Ops

- bugfixing: `mm_043` and `mm_044` applied. Theme groups 1290 ("Reddit Watch: AI SOC") and 1291 ("Reddit Watch: AI security operations") created and switched off. Their topics were added to `app/config/config.json` (backup `config.json.bak-reddit-themes-20261027110552`).
- Route probe: 28 Xpoz credits.

## 2026-10-26 — Deep research: Stop ends the run, and one run per user (bugfixing, dalet, jabra, peri, wileytest)

### Goal

Oliver asked us to try Google's Elephant-Goldfish (EGM) spec-review plugin on a real spec. We ran it on `docs/AUSPEX_RESEARCH_JOBS_SPEC.md`, and he asked us to build the two fixes it found. Since 16 Oct, deep research runs as a server-side job so that a dropped connection no longer kills it. That change had two side effects nobody had noticed:

- **Stop no longer stopped anything.** Pressing Stop only stopped the browser following the run. The run went on making paid model calls for 10 to 20 minutes and saved a report the user had abandoned.
- **Nothing limited runs per user.** A reload, a second tab, or Stop followed by a new question each left an earlier paid run going. Before 16 Oct the open page stopped this; after it, nothing did.

### The EGM plugin

- Installed at user scope as `egm@egm` (Apache-2.0, files under `/root/.claude/plugins/cache/egm/egm/0.1.0/`).
- Its skills are marked user-only, so Claude cannot start them directly. A new user skill, `/goldfish [mode] <path>` (`~/.claude/skills/goldfish/SKILL.md`), reads the plugin's instructions and follows them. The default mode is `review`; the others are `loop`, `brainstorm`, `draft`, `drift`, `resolve` and `bootstrap`.
- We ran review stages 5 to 8 (`96cb0813`, reports in `docs/egm-review/auspex-research-jobs/`). The plugin's own reviewers only load after a Claude Code restart, so this run used stand-ins that could read CLAUDE.md, and the review was not fully independent.
- Stage 8 cut about 35 proposed fixes down to the two below and a few one-sentence spec edits. It turned down moving the job's database writes off the event loop, because `BackgroundTaskManager` makes the same synchronous writes for every other task.

### Fix: Stop ends the run (`9f0994e9`)

- **New endpoint** `POST /api/auspex/research/jobs/{id}/cancel`. Only the user who started the run, or an admin, can stop it. The job ends `cancelled` with "Stopped by the user.", and stopping a finished job changes nothing.
- **Edge case:** if a job's task is cancelled before it starts, Python never enters the task, so its cancel handler never runs and the job would have stayed `pending` for good. A `stop_requested` flag, checked first thing in `_run`, ends it as `cancelled` instead.
- **Explore panel** (`ui-next/src/shell/auspex/`): Stop now calls the endpoint. Switching chats or starting a new one still only stops following, so the report is still saved.
- **Floating chat** (`static/js/auspex-chat.js`): its progress panel had no Stop button at all, so we added one. Without it, the new limit would have left those users waiting up to 20 minutes.

### Fix: one run per user (`9f0994e9`)

- `POST /api/auspex/research` answers 409 when the user already has a run going. The reply names that run: `job_id`, `chat_id`, `query` and `started_at`.
- The check and the job start have no `await` between them, so two requests at once cannot both get through.
- Both chat UIs handle the 409. If the run is in the same chat, they follow it. If it is in another chat, they say a run is going and that its report will be saved in that chat.

### Spec (`9fda41f2`)

`docs/AUSPEX_RESEARCH_JOBS_SPEC.md` now covers the cancel endpoint and the 409. It also gives:

- the two final events every stream ends with
- what a clean shutdown and a hard kill each leave behind
- what the status endpoint returns once a job has left memory
- why research did not reuse `BackgroundTaskManager` or `detection_jobs.py`
- that the job registry works in one process only (every site runs one)

### Tests

Six new tests, for 18 in all, all passing (`tests/test_auspex_research_jobs.py`, `tests/test_auspex_research_routes.py`):

- cancel while the job is running
- cancel before its task starts
- cancel after it has finished
- a second run is refused with 409, while another user is not blocked
- cancel, then a new run, with the owner check (another user gets 403)
- an unknown job gets 404

The `9f0994e9` commit message says seven new tests; it was six.

Starlette's TestClient reads whole responses, so a test that holds a stream open blocks. The route tests start held runs on the app's own event loop through `client.portal.call`.

### Deployment

- **Which sites:** only five sites have the research-job code: bugfixing, dalet, jabra, peri and wileytest. Other active sites, such as sunstar, oviva and panaya, still use the old flow, where Stop already ends the run.
- **Backend files:** we copied the three changed files (`auspex_research_jobs.py`, `auspex_routes.py`, `auspex-chat.js`) to the four other sites, after checking that each site's copies matched HEAD. Backups are in `/home/orochford/tenants/<site>-bak-20261026-researchcancel`.
- **Explore panel:** a full rebuild renames most of the bundle's files, because the content hashes change along a shared chunk. bugfixing got a real rebuild (`AuspexPanel-DK7y1xUP.js`). For the other four, we built the new panel chunk in a scratch copy, pointed its imports at each site's existing file names (all of which matched), and copied it over `AuspexPanel-Bl647mRV.js`.
- **The bugfixing bundle** also contains other sessions' uncommitted `ui-next` work, so we did not commit it. The live site already serves it.
- **Restarts:** every site restarted through `scripts/restart_when_quiet.sh`. bugfixing and wileytest each waited for an ingest to finish first. Times: dalet 15:14, bugfixing 15:16, jabra 15:15, peri 15:19, wileytest 15:19. jabra restarted a second time at 15:19:41, which this session did not ask for.
- **Checks after the restarts:**
  - The cancel route answers on all five sites: logged out, it redirects to sign-in, and a made-up path gets a 404.
  - No errors on any site since its restart.
  - bugfixing's 74 errors all came from the old process timing out at shutdown.

## 2026-10-26 — Paid API calls and payments made safer: a shared limit on every paid call, an AI spend alert, Stripe off the trial sites, Bright Data web search on every site

### Goal
On 26 Oct Oliver pasted an 8-item list of risks from `docs/API_INTEGRATIONS.md` and asked us to fix items 2 to 7 and to ask him about 1 and 8. The items covered money that could leak (paid APIs with no limit, no cap on AI spend, live Stripe keys on trial sites, Stripe webhooks that accepted unsigned events) and two services changing under us (Google closing its search API, Xpoz running out of credits). Most of the work is in this repo. The saas side is in `saasmvp-app` commits `17ef46d9`, `867d6411`, `57143372` and `0dfd9eb5`, recorded in that repo's `docs/changes.md`.

### Ops: live Stripe keys removed from the four trial sites
dalet, jabra, panaya and peri had copies of the live Stripe secret key and both webhook secrets, so a bug or a leaked `.env` on a trial site could charge real cards. We deleted `STRIPE_SECRET_KEY`, `STRIPE_WEBHOOK_SECRET` and `STRIPE_SUB_WEBHOOK_SECRET` from each site's `.env` and from every `.env.bak*` beside it. With the key gone, `market_inquiry.is_configured()` returns False, so the paid buttons on those sites stay hidden. Re-checked on 26 Oct at 11:50: 0 matching lines on all four.

### Fix: Stripe webhooks refuse events when the signing secret is missing (`de1d8b5c`)
**`app/services/market_inquiry.py`** and **`app/services/market_subscription.py`**: `event_from_webhook` used to skip the signature check when `STRIPE_WEBHOOK_SECRET` (or `STRIPE_SUB_WEBHOOK_SECRET`) was unset, so anyone could post a made-up "payment succeeded" event. It now raises `ValueError`, and the routes answer 400. Tested by posting a forged event (refused) and a correctly signed one (accepted). Copied by patch to abm, aisecurity, bwtemplate, dalet, jabra, panaya and peri.

### Feature: every paid call with no collector goes through the shared limit (`48ebb6c7`)
The news collectors already check the shared ledger (`_shared/collector_ledger.sqlite`, the host-wide record of calls and pauses per API key) before each call. Several paid calls did not, so nothing counted them, and a provider saying "out of credits" paused nothing. Every site kept calling.

**`app/services/paid_call_guard.py`** (new) gives those calls the same two steps:
- `refuse(provider, key)` claims one unit in the ledger before the call. It refuses only when the key is paused or a budget in `_shared/quota_policy.json` is spent. If the ledger itself fails, the call goes ahead.
- `report(provider, key, status, body)` pauses the key on every site when the answer means stop: 15 minutes for HTTP 429, 6 hours for HTTP 402 or an "out of credits" message, so a top-up takes effect the same day. A Retry-After header from the provider wins.
- Helpers: `httpx_hooks()` for httpx clients, `GuardedFirecrawl` for the Firecrawl SDK client, and `PaidCallRefused`.

Wired into:
- **Firecrawl:** `firecrawl_fetch.fetch_raw`, `research.py`, `url_lookup_service.py`.
- **Google Custom Search:** `auspex_tools.py`, `tool_plugin_base.py`, `external_data/google_search.py`.
- **OpenWebNinja (Glassdoor ratings):** `bw_official_sources.py`.
- **Opoint:** `opoint_collector.py`.
- **Xpoz profile lookups:** `social_profile_service.py` now checks the Xpoz pause, records spend through the new `xpoz_budget.record()`, and reports errors.

`report()` has its own copy of the stop phrases, because importing `provider_quota` pulls in every collector and those import it back. Tests: `tests/test_paid_call_guard.py`. Copied to 12 sites, applied after a `patch` dry run. Two parts were left out because those sites lack the code they depend on: `social_profile_service` on wiley (no `xpoz_budget`) and `auspex_tools` on skunkworkx.

### Ops: hourly AI spend alert (`05f13efd`)
Nothing capped or watched a site's total AI spend in a day. **`scripts/ai_spend_alert.py`** reads each running site's `llm_usage_log` and compares today's spend (UTC) with the median of the previous 14 days. It alerts when today passes max($5, 3 × that median), by email through Resend and in the ops Discord channel, once per site per day. It never blocks a call, because stopping AI calls would stop collection and reports. One fixed number would not work: in the week to 26 Oct most sites spent under $2 a day, while wileytest's usual day is $24.57.

Installed as `/etc/cron.d/aunoo-ai-spend` at :23 past each hour, logging to `/var/log/aunoo-ai-spend.log`. A dry run at 11:50 on 26 Oct read 12 sites. All were under their limits; for example, wileytest was at $6.08 against an alert line of $73.72. It skipped skunkworkx, which has no `llm_usage_log` table; skunkworkx was stopped later the same day.

### Feature: web search moves to Bright Data; Google search refused from 1 Jan 2027 (`eb35e7a4`)
Google is closing the Custom Search JSON API on 1 Jan 2027.
- **`paid_call_guard.CLOSED_FROM`** holds `{"google_cse": 2027-01-01}`. From that date `refuse()` turns down every Google search call, so there are no failing calls to pay for or debug.
- **`app/mcp_access/tools.py`**: the MCP `google_web_search` tool now calls `web_search`, which tries Bright Data first. The tool keeps its name so existing clients keep working.
- **`app/mcp_access/config.py`**: the new `web_search_configured()` decides whether the tool is offered.

Only our hunks of `tools.py` were committed. Another session's uncommitted hunk near line 652 (`prose_tools`/sourcecheck) is still in the working tree.

Oliver asked for Bright Data on all 7 sites that lacked it: aisecurity, abm, oviva, panaya, sunstar, wbm and wiley. Each got `BRIGHTDATA_MCP_TOKEN` and `BRIGHTDATA_MCP_GROUPS=advanced_scraping` in `.env`, plus `brightdata_web.py` and the search hooks from `67ce069e` (`auspex_tools`, `search_router`, `deep_research_service`). panaya also got `shared_ledger.py`. wileytest got the MCP change. Bright Data searches share one budget of 150 a day across all sites (ledger provider `brightdata_web`). A live search from abm returned 5 results.

### Ops: example config files no longer carry real secrets (`1c07d99d`, `954e27ae`)
- **`.env.oauth.example`** had a real Google OAuth client ID and secret. We replaced both with placeholders. The client itself still exists in Google Cloud. Google has no API for deleting it, so Oliver has to delete it by hand in the Cloud Console (APIs & Services, then Credentials, client `316098467370-o7fck3g9ftk…`). No site uses Google login.
- **`.env.hub`**: `ADMIN_PASSWORD` is now `change_me_before_first_start`. Oliver confirmed nothing reads the old value.

### Incident: the MCP web search tool broke on aisecurity and oviva for a few minutes
Our first copy of the MCP change pointed `google_web_search` at a `web_search` method that aisecurity and oviva did not have, so the tool would have failed. We reverted it, then copied the Bright Data code to those sites properly before re-applying the change. Their logs show no calls to the tool while it was broken.

**Lesson:** before copying a change that calls a method by name (`getattr(service, spec.method)`), grep each target site for that method.

### Ops: wiley stopped
Oliver confirmed wiley is not in use (wileytest serves the Wiley customer). On 26 Oct we ran `systemctl disable --now wiley.aunoo.ai.service`, which frees about 2.7 GB of memory. Its `.env` is encrypted on stop, as with every site.

### Ops: skunkworkx stopped
Oliver said skunkworkx can go. On 26 Oct we stopped `skunkworkx.aunoo.ai.service`, which was already disabled at boot. Nothing in nginx or cron points at it. We then deleted the site at Oliver's request. First we saved a backup in `/home/orochford/backups/skunkworkx-20261026/` (1.2 GB, root-only):
- `skunkworkx.dump`: a pg_dump of the database (142 tables). Restore it with `pg_restore -C`.
- `skunkworkx-repo.bundle`: the whole git history. It holds 6 old commits that no other tree has, mostly newsletter and Auspex work on the Wiley branches.
- `uncommitted.diff` and `uncommitted-status.txt`: the 71 uncommitted changes in that tree.
- `site-data.tgz`: `data/`, the encrypted `.env` and other untracked files, but not the models, the venv or the ChromaDB folders.

Then we dropped the `skunkworkx` database. pgbouncer held 4 idle connections to it, so we used `dropdb --force`. We also deleted the folder, the systemd unit and `/etc/nginx/sites-available/skunkworkx.aunoo.ai`, which was not enabled. `nginx -t` passes. The `skunkworkx_user` role and its lines in `/etc/pgbouncer/userlist.txt` are still there; they are harmless, and removing them would need a pgbouncer reload. About 22 GB of disk was freed.

### Verification
- `.venv/bin/python -m pytest -q tests/test_paid_call_guard.py`: 11 passed.
- saas: `/usr/bin/python3 -m pytest -q tests/test_xpoz_daily_cap.py tests/test_closed_plans.py tests/test_newsletter_hold.py`: 10 passed. The `saasmvp-app/venv` lacks fastapi and stripe, so use the system Python, which the services use.
- Restarts with 0 tracebacks: aisecurity, abm, oviva, panaya, sunstar, wbm and wileytest (10:25 to 10:32); dalet, jabra, peri and skunkworkx earlier; bugfixing at 11:47 (HTTP 302 to login, 0 tracebacks).
- Known failures not caused by this work: `test_market_inquiry` `proposal_action` (2 tests), the auth-surface allowlist (3 public routes), and saas `test_retest_batch7` outlet names.

### Propagation
- **Code fixes** (`de1d8b5c`, `48ebb6c7`, `eb35e7a4`) are on every running monolith site except where noted above. All of those sites have restarted.
- **Bright Data** is now on every site.
- **Cron and saas prod:** the AI spend cron and the saas changes reached the server through `/var/tmp/aunoo_handoff_20261026.sh`, which Oliver ran, because auto mode blocked them.
- **Not committed:** `docs/API_INTEGRATIONS.md` (untracked) now marks items 1 to 7, 9 and 14 as done or partly done.

## 2026-10-23 — Desk briefing: "Finalize as written" for a reopened briefing; briefings 194 and 195 repaired by hand (wileytest)

### What Ryan asked
After the stub incident above, Ryan reopened briefing 194 at 13:45 to trim the summary (from about
12,000 characters to 955), saved it, and asked whether he could "save as finalized after editing"
or had to "hit write with AI again". The briefing sat as a draft holding his edit. Separately,
briefing 195 (admin, same day, 8 articles and 6 incidents) was still finalized with the stub text
"Briefing of 8 articles and 6 incidents." from 13:22, written before the synthesis fix was live.

### Cause
Editing never needed a reopen. The Summary tab of a finalized briefing keeps its Edit button, and
`PUT /api/desk-briefings/{id}/synthesis` (`update_desk_briefing_synthesis`) filters on id and
username only, so a save keeps the status. "Reopen to edit" exists for adding and removing
articles and incidents. Once reopened, the only way back to finalized was "Write with AI", which
replaces the summary, themes and actions. The finalize route's `override_review` path finalized a
stored draft without regenerating, but refused unless the reviewer had held it
(`metadata.review.status == "revision_requested"`).

### Feature: finalize a draft as it stands (canonical 273305e5)
**`app/routes/daily_reports_routes.py`.** `FinalizeBriefingRequest` takes `as_written` (default
false). With it, or with `override_review`, the route finalizes the stored summary, themes and
actions as they are, without calling the model. It refuses when the briefing has no summary. A
draft the reviewer held records the override on `metadata.review.override` as before, and
`override_review` on a draft that was not held is still refused; any other draft records
`metadata.finalized_as_written = {by, at, note}` so the audit trail shows who shipped it without a
rewrite. Log line: `Briefing N finalized as written by 'user'`.

**`ui/src/services/briefingDeskApi.ts`.** `finalizeBriefing(..., { as_written: true })` sends the
flag.

**`ui-next/src/explore/desk/BriefingDesk.tsx`, `tab/BriefingDetail.tsx`.** A draft that has a
summary and is not held by the reviewer shows "Finalize as written" (secondary button) next to
"Write with AI". A held draft keeps its own "Finalize anyway" panel. The older desk in `ui/` did not
get the button; Ryan uses the new one.

### Hand repairs on wileytest
**Briefing 194** was set back to finalized with one SQL update (status, finalized_at, updated_at,
and `metadata.finalized_as_written.by = "oliver.rochford@aunoo.ai (by hand, on request)"`), keeping
Ryan's 955-character summary, 4 themes and 5 actions.

**Briefing 195** was reopened and run through the finalize route from a script as admin
(`.venv/bin/python` in the wileytest tree, calling `finalize_briefing` with a `{"user": {"username":
"admin"}}` session), using the patched synthesis path. The first model reply was empty again; the
retry without the timeline background returned 12,874 characters (finish=stop). The reviewer gave
0 errors and 5 warnings, two repair passes spliced 5 then 3 replacements, the final review was
approved with 0 findings, and the route finalized it at 19:59:52. Stored: 1,147-character summary,
4 themes, 5 actions.

### Verification
- `python3 -m py_compile app/routes/daily_reports_routes.py` passes in canonical and in the
  wileytest tree after the patch (three hunks, offset 1 line).
- `ui-next/deploy.sh` (tsc + vite) built clean from the scratch copy; the explore chunk contains
  "Finalize as written" once, "Write with AI" once, "Finalize anyway" once.
- wileytest `https://wileytest.aunoo.ai/openapi.json` lists `as_written` on
  `FinalizeBriefingRequest` after the restart.
- `https://wileytest.aunoo.ai/static/aunoo-next/assets/explore-BgbwYwbH.js` serves 200,
  1,428,469 bytes, and contains the button label. `news_feed_routes.py` sets
  `templates.env.auto_reload = True`, so the swapped `explore_next.html` is picked up without a
  restart.
- Final rows on wileytest:

  | id | status | user | summary chars | themes | actions | review | note |
  |---|---|---|---|---|---|---|---|
  | 194 | finalized | ryan.marohn@aunoo.ai | 955 | 4 | 5 | approved, 0 findings | finalized_as_written by hand |
  | 195 | finalized | admin | 1,147 | 4 | 5 | approved, 1 info | written by the model, no stub |

### Propagation
- **Canonical:** 273305e5 on fix/ingest-pipeline-spec, source only. bugfixing's own new UI was
  **not** rebuilt: the live tree carries another session's uncommitted `ui-next/src` work
  (anticipate brief editor, consensus charts, shell error boundary), and a build there would mix it
  in. The next bugfixing build picks the button up.
- **wileytest backend:** `daily_reports_routes.py` patched from `git diff HEAD` (the file's only
  other drift from canonical is an unused `verify_session_api` import and the missing
  `briefing_id=` argument to `generate_synthesis`). Restarted by `restart_when_quiet.sh --max 60`
  at 18:07:59 (users 0, jobs 0, ingest had cleared); the script reported http 302 and 0 tracebacks.
- **wileytest UI:** wileytest's bundle was copied from the bugfixing live tree on 20 Oct 13:57, so
  its base is HEAD **plus** the live tree's uncommitted `ui-next/src` edits of 18 to 20 Oct. Built
  in the scratchpad from `git archive HEAD` with the live `ui-next/src`, `ui/src/services` and
  `ui/src/types` copied over; of 58 chunks only the explore chunk changed
  (`explore-D50GC2zx.js` → `explore-BgbwYwbH.js`). Deployed additively (`rsync -a`, no `--delete`)
  and only `templates/explore_next.html` and `static/aunoo-next/explore.html` were replaced; the
  other five `*_next.html` still point at the 20 Oct chunks. Backups:
  `tenants/wileytest-uinext-bak-aswritten-20261023{,-templates}`.
- **wiley and the other monolith tenants:** not deployed. Not pushed.

### Lessons
- A `git archive HEAD` build of ui-next differed from wileytest in every chunk, including vendor
  chunks like jspdf. That was not a toolchain change: the uncommitted `shell/ErrorBoundary.tsx`
  import in every entry cascades through every chunk hash. Before choosing a base, grep the
  tenant's live chunks for strings added by the uncommitted diff; shipping a HEAD-only build would
  have removed those edits from wileytest.
- Text edits to a briefing belong on the finalized Summary tab. Reopen only to change the item list.

## 2026-10-23 — Brand Watcher: the app-review spike alert measured its baseline over weeks that held no reviews (oviva)

### Goal

Oliver pasted an analysis of oviva alert 1573, "Noom: surge in 1-2 star app reviews", written by an agent reading the Oviva instance over MCP. It argued the alert was an artefact of the baseline and listed three data issues. We checked each claim against the code and the rows, fixed the baseline, and removed a stray recipient.

### Fix: `app_negative_spike` divided by eight weeks whatever the first scrape had reached (`81dcb274`)

The rule compares one- and two-star reviews in the last 7 days with the weekly mean of the 8 weeks before. `negative_counts` in **`app/services/bw_app_reviews.py`** computed that mean as the prior count divided by `baseline_weeks`, with no regard for how far back we hold reviews. Noom's first Google Play scrape on 14 October returned 40 records (`bw_app_review_calls`, cap 50) reaching back to 28 September, so the "8 weeks" held 2.4 weeks of data. Ten low reviews over 2.4 weeks became "1.2 a week over the 8 weeks before", and five in one week passed the 2× test. The same artefact raised alert 349 (Noom, 6 against 0.5) and 350 (WeightWatchers, 5 against 1.12) on 14 October, the first evening the collector ran.

`negative_counts(conn, brand_id, baseline_weeks)` now returns `(recent, weekly, covered_weeks)`. Coverage starts at the oldest review we hold for an app still in the brand's `app_store_targets`, capped at `baseline_weeks`; the weekly mean divides by the covered weeks. Reviews of apps dropped from the targets are ignored (Noom holds two App Store reviews from a target removed after the first run). The rule in **`app/tasks/brand_watcher_monitor.py`** gains `min_baseline_weeks` (default 2) and stays quiet below it; the alert body says "over the 2.4 weeks of reviews collected so far" when the history is shorter than the configured span, and the payload carries `covered_weeks`.

### Ops/config: oviva alert recipients

`bw_alert_config.email_recipients` on oviva held `wiley@aunoo.ai` beside Oliver's and Ryan's addresses, a leftover from the clone (wbm and wileytest carry the same entry, where it belongs). Removed by SQL at Oliver's request; the row now lists the two aunoo.ai addresses. The config is read on each alert run, no restart needed.

### Checked and left alone

- **Country on Google Play reviews.** Every Noom review carries `country: GB` while the text speaks of dollars and a state attorney general. The value is the store listing we read, copied from the target config in `map_review`; Google Play does not scope reviews by country and the dataset has no reviewer-country field. A labelling limit, not a scraper fault.
- **Developer replies.** `has_developer_reply` is false on all 52 Noom reviews although the 10 October reviewer writes that Noom replied. The Bright Data Google Play dataset carries no reply field; only the App Store dataset does (`docs/APP_STORE_REVIEWS_SPEC.md`, "App Store only"). Nothing to fix on our side.
- **Bright Data token.** Every Noom call between 11:44 and 14:06 on 21 October failed with `HTTP 401 Token expired`; the 14:13 call succeeded and the daily runs since have landed 1 to 3 reviews each.

### Verification

`tests/test_bw_app_reviews.py`: `test_negative_counts` updated for the three-value return and three tests added (short history gives a 2.43-week baseline and no spike, no history gives 0.0 covered, a dropped target's reviews are ignored). 21 passed in 2.46 s against a throwaway schema on the bugfixing DB.

The rule re-run read-only on every oviva brand with the new code, `multiplier` 2 and `min_count` 5:

| Brand | Low, last 7 days | Weekly baseline | Weeks covered | Fires |
|---|---|---|---|---|
| Noom | 5 | 4.12 | 2.43 | no |
| WeightWatchers | 2 | 6.18 | 2.43 | no |
| Voy | 3 | 2.19 | 4.57 | no |
| Oviva | 1 | 0.90 | 4.43 | no |
| Second Nature | 0 | 1.17 | 4.29 | no |
| Numan, Juniper, Zanadio, HelloBetter | 0 | ≤ 0.52 | 2.1–3.9 | no |

Alert 1573 and its email had already gone out and were left in place.

### Propagation

Canonical (bugfixing, `fix/ingest-pipeline-spec`): `81dcb274`, three files. Bugfixing holds no app reviews, so its behaviour does not change.

oviva (deploy copy, not committed): both files patched by the same script, backups `app/services/bw_app_reviews.py.bak-spikebaseline-20261023` and `app/tasks/brand_watcher_monitor.py.bak-spikebaseline-20261023`; `brand_watcher_monitor.py` on oviva differs from canonical elsewhere (no `readable_sql` import), so the block was patched in place rather than copied. Restarted 15:31 with the quiet-restart script, no tracebacks. The recipient change is a DB row on oviva only.

No other site has `app_store_targets`, so the fix applies elsewhere only once one collects reviews; the code is in canonical for that day.

### Lessons

- A rate against a baseline is only as good as the baseline's coverage. When a collector's first run back-fills, every rule that divides by a configured span must divide by the span it actually holds. Check `MIN(publication_date)` for the brand before reading the threshold.
- Review `country` on Google Play means the listing, not the reviewer. Do not present it as audience geography.

## 2026-10-23 — Desk briefing: the synthesis came back empty and the briefing shipped as a stub (wileytest)

### What Ryan saw
Briefing 194 (Daily Briefing — 2026-10-23, 8 articles, 6 incidents) finalized four times between
11:38 and 13:01 with the executive summary "Briefing of 8 articles and 6 incidents.", no themes and no
actions. The reviewer approved it (0 findings) and it was emailed to two readers at 13:04 and 13:07.
A page refresh during the run landed on the old Explore page: the session had expired, `/explore/next`
redirected to the login page, and the login landing is `/explore`. That part is not a defect.

### Cause
Every synthesis call to claude-sonnet-4-5 answered `finish_reason=content_filter` with 0 characters
and 1 completion token; the ledger logged it as success and `_run_synthesis` caught the JSON error and
returned its placeholder, which the route then finalized. Rebuilding the 9,400-token prompt and
bisecting it by block (`max_tokens=30`, about 3 cents a call): the six-topic timeline background was
the trigger, the Wiley block within it, and one line within that, the paper title "Wiley Publishes
Study on Arsenic Resistance Protein and Fungal Virulence in Botrytis cinerea". The model's safety
classifier refused the whole reply over it. The same prompt without the background produced an
11,348-character synthesis. The refusal is not deterministic: the rerun at 13:29 passed with the
background included.

### Fix (`app/services/daily_report_service.py`, canonical 19f63a4d)
- `_run_synthesis` logs the finish reason; on `content_filter` or an empty reply it calls the model
  once more without the background block (context, not evidence), and logs that too.
- If the reply is still empty, or the JSON cannot be read, it raises `SynthesisFailed` instead of
  returning the placeholder. `generate_synthesis` turns that into its error event and the finalize
  route leaves the briefing a draft, so a stub can no longer be finalized, reviewed or emailed.

### Verification
- Stubbed model: a filtered first reply followed by a good one gives the good synthesis and the
  second prompt carries no background; two empty replies raise `SynthesisFailed`; an empty reply
  with no background raises at once.
- Briefing 194 finalized again at 13:31 in a separate process with the patched module: 12,013
  characters from the model, reviewer 2 errors and 4 warnings, two repair rounds, approved; stored
  with 4 themes and 5 actions. Ryan can re-share it from the desk.

### Propagation
wileytest and wiley carry the same file; both patched (backups `/var/tmp/daily_report_service-*-20261023-132457.py`).
wiley restarted at 13:26 (quiet). wileytest had 7 users and an ingest running, so the restart is
queued with `restart_when_quiet.sh --max 240 wileytest`; until it lands, a finalize from the page
still runs the old code. The other monolith tenants have older versions of the file and are not
patched. Not pushed.

## 2026-10-22 — Brand Watcher observer agents: Oviva's agents read the right topics again, app-store reviews keep their relevance, and Sunstar's social search is narrowed to product terms

### Goal

Oliver asked whether Oviva's observer agents were running. They were, on schedule, and every run since 14 October had produced zero alerts. He asked whether the Resend email quota was the cause. It was not: an agent counts its alerts before it sends anything, and the counts were zero at that step. The real cause was two filters that hid the articles the agents exist to read. The second half of the session widened Sunstar's adverse-media window and narrowed its social search, which needed a per-topic switch on the Xpoz term gate and the same gate on the Bluesky collector.

### Fix: observer agents on a dedicated Brand Watcher site only read one of a brand's two topics (`a5d0b222`)

A brand's coverage lives under two topics. Press and social posts go to "Brand Monitoring X". App-store reviews, LinkedIn posts and official sources go to "X - Brand Watch", a topic written by `bw_official_sources.py`, `market_collect.py` and `brand_watcher_routes.py`. On a site with `BW_DEDICATED_MODE=1` the signal runner filtered `topic = 'Brand Monitoring X'`, so Oviva's Adverse Media Monitor judged 15 items a day: six of Oviva's own blog posts, five of its own Instagram posts, and tweets from a Japanese gamer whose handle is OVIVA. A one-star Google Play review of 16 October ("Worse than useless. I only joined for prescribed weight…") sat in the other topic for a week. The Competitor Monitoring agent was pinned to Oviva's own topic too, so it never saw a competitor article: 6 candidates in 7 days, no alert since 11 September.

**`app/routes/vector_routes.py`** gains `_dedicated_bw_topic_filter(topic, watches_other_brands)` and uses it at all three runner sites (the interactive run, the background run, and the scheduler's `_run_signal_instruction_internal`). A brand agent now reads `topic IN ('Brand Monitoring X', 'X - Brand Watch')`. An agent whose config has `entities_to_monitor` reads every brand's pair. That field is the editor's "Entities to Monitor" box, which survives a save; a custom config key would not, because `AddAgentModal.tsx` rebuilds the config from its form fields. The non-dedicated branch is unchanged.

### Fix: app-store reviews were scored as "not about the brand" and hidden from every reader (`a5d0b222`)

Reviews are inserted with `topic_alignment_score = 1.0`, but `evaluate_mentions_for_group` in **`app/services/social_eval_service.py`** then asked the model whether the review text was about Oviva. "Easy to navigate" scored 0, and the dual-write put that onto the article row. The site-wide readable filter (`alignment >= 0.4`) then hid 194 of 211 Google Play reviews and 32 of 44 App Store reviews from every reader, including the agent above once the topic fix let it look. A review of the brand's own app is about the brand by construction. Both evaluator paths now pin relevance to 1.0 for `APP_REVIEW_SOURCES = ("Google Play", "App Store")` and keep the model's sentiment and author role. `audience_voices.py` had already exempted those sources by hand, which was the hint.

On oviva we restored the score on the 242 review rows below 1.0 and the matching 242 `bw_entity_mentions` rows. Backups: `/tmp/oviva_app_reviews_alignment_before_20261022.csv` and `/tmp/oviva_app_review_mentions_before_20261022.csv`.

### Ops/config: Oviva's Competitor Monitoring agent now names the competitors

`signal_instructions` id 3 on oviva has `entities_to_monitor` set to Noom, WeightWatchers, Second Nature, Voy, Numan, Juniper, HelloBetter and Zanadio, so the runner reads every brand topic for it. Its instruction text already said "see Entities to Monitor" against an empty field.

### Ops/config: Sunstar's adverse-media agent looks back seven days

`signal_instructions` id 4 on sunstar had `days_back: 2`, which gave it one candidate article today. It is now 7. We asked about app-store reviews for Sunstar as well; Sunstar's apps are toothbrush companions (G·U·M PLAY, GUM Playbrush), so Oliver chose not to add them.

### Feature: Xpoz term gate takes a per-topic match mode (`fc96630a`)

Sunstar's rejected brand articles were name collisions, not misses: SunStar the Philippine newspaper, Sunstar the Mega Man boss, "sunstars" the lens flare, and Sunstar Stationery's character goods. Over 60 days the bare term "Sunstar" kept 3 of 245 X posts, 2 of 99 Bluesky posts and 0 of 32 Reddit posts, where "kept" means `topic_alignment_score >= 0.4`. Qualified terms could not help because **`app/collectors/xpoz_collector.py`** runs its gate in `XPOZ_TERM_MATCH=root` mode, where "Sunstar GUM" only requires "Sunstar". Flipping the site-wide mode would have hit the theme groups that rely on it ("mouth taping teeth" 222 kept / 1,042 rejected, "oral microbiome" 251 / 434, "Colgate Optic White" 753 / 431).

`_term_match_mode(topic)` now reads `XPOZ_TERM_MATCH_TOPICS`, as `Topic A=all;Topic B=majority`, before the site default. `_post_matches_terms(row, tokens, topic)` and its call site pass the topic through. Sunstar's `.env` sets `XPOZ_TERM_MATCH_TOPICS=Brand Monitoring Sunstar=all` (backup `.env.bak-xpozterms-20261022`).

### Ops/config: Sunstar's social collection moved to its own group with product terms

Keyword groups share one term list across news and social providers, so narrowing social meant a split. New `keyword_groups` row 23 "Sunstar - Social" (providers xpoz and bluesky, 12-hour interval, `min_relevance_threshold 0`, so it takes the light social pipeline) carries six terms: Sunstar GUM, Sunstar toothbrush, Sunstar toothpaste, Sunstar oral care, GUM toothbrush, Ora2. Group 1 "Sunstar - Brand Watch" keeps the bare "Sunstar" term for newsfirehose and thenewsapi, because the Nikkei and DIME stories carry nothing else, and no longer runs xpoz or bluesky. The Japanese group 13 (サンスター, オーラツー) was the productive X feed (19 of 135 and 12 of 26 kept over 60 days) and is untouched. Six terms replace five, so the Xpoz search count barely moves.

### Feature: the Bluesky collector runs the same term gate (`2ff62759`)

The first narrowed run showed Bluesky's own search is loose too: "GUM toothbrush" returned chewing-gum jokes and toothbrush chatter, and the collector passed all of it to the relevance eval. **`app/collectors/bluesky_collector.py`** now runs each post through the Xpoz gate functions (`_term_tokens`, `_post_matches_terms`) with the same per-topic mode. In canonical's paginated collector a dropped post counts as `filtered` and adds to a `missing_query_terms` diagnostic. The older collector that the tenant trees carry logs "Bluesky kept N of M posts for 'term' (K dropped: missing query terms)".

### Verification

Oviva, both agents re-run by setting `next_run_at = now()` and letting the scheduler pick them up:

| Agent | Before the fix | After |
|---|---|---|
| Competitor Monitoring | 0 alerts from 6 articles | 14 alerts from 86 (HelloBetter DiGA breach, Numan and Juniper referral discounts) |
| Adverse Media Monitor, topic fix only | 0 alerts from 15 | 1 alert from 17 (the 16 Oct one-star review) |
| Adverse Media Monitor, with review scores restored | | 3 alerts from 42 (plus an App Store review calling Oviva "an absolute disgrace") |

Both emails went through Resend (ids 01a16440 and 01a16443). `signal_alerts` on oviva since 17:30 today: 14 rows for agent 3, 4 for agent 2. All 211 Google Play and 44 App Store review rows on oviva now read 1.0.

wbm's one agent, Negative Social Sentinel — Wiley, re-run on the new code: 0 alerts from 200 articles.

Sunstar's adverse-media agent on the seven-day window: 0 alerts from 7 articles, up from 1 article. The seven are the only items in the topic that pass the relevance gate in a week, none critical.

Sunstar group 23, first run 18:56 (gate on Xpoz only): Bluesky returned 132 posts, 70 kept by the eval; X returned 25 per term and dropped all 25 each time. A raw root-mode search for "Sunstar GUM" on X returned Sunstar mall in Laguna, the Mega Man boss and a stationery sticker, so the X zero is genuine. Reddit mostly hit the 25-second platform timeout. Instagram and TikTok had already spent their daily credit allowance before the run, so they are untested until tomorrow.

Second run 19:39 (Bluesky gate on): kept 32 of 49 for "GUM toothbrush", 45 of 49 for "Ora2", 12 of 18 for "Sunstar GUM", 14 of 20 for "Sunstar oral care", 3 of 4 for "Sunstar toothpaste". 34 of 141 posts no longer reach the eval. `keyword_article_matches` for group 23: 136 rows, 70 at or above 0.4.

Gate unit checks in each venv: a Mega Man post fails "Sunstar GUM" on the Sunstar topic, a real "SUNSTAR GUM toothbrush" post passes, and a theme-topic post keeps the root-mode result.

### Propagation

Canonical (bugfixing, branch `fix/ingest-pipeline-spec`): `a5d0b222`, `fc96630a`, `2ff62759`. Restarted at 17:46 after its ingest finished, no tracebacks. Bugfixing is not a dedicated Brand Watcher site and holds no app reviews, so its behaviour does not change today.

The tenant trees are deploy copies and are not committed. The same replacements went in by script, with backups beside each file:
- **oviva**: `vector_routes.py` and `social_eval_service.py` (`*.bak-bwtopics-20261022`, `*.bak-appreviews-20261022`), `xpoz_collector.py` (`*.bak-topicmode-20261022`), `bluesky_collector.py` (`*.bak-termgate-20261022`). Restarted 17:33, 17:45 (quiet-restart script, once a viewer on the Brand Watcher tab left) and 19:40. oviva already ran `XPOZ_TERM_MATCH=all` site-wide, so Bluesky now matches Xpoz there.
- **wbm** (the other `BW_DEDICATED_MODE=1` site): the same four files. Restarted 17:43 and 19:40. No app-review rows, so no backfill. wbm runs root mode, so its Bluesky gate only enforces the brand root.
- **sunstar**: `xpoz_collector.py`, `bluesky_collector.py`, `.env`. Restarted 18:56 and 19:38.
- **jabra, dalet, peri**: nothing applied. None is dedicated mode, none has observer agents, none has app reviews, and their "- Brand Watch" topics hold only LinkedIn posts, which carry no sentiment and so never reach an agent. They pick the code up on their next sync from canonical.
- **wiley, wileytest, panaya**: not dedicated mode and no app reviews, so only the evaluator half would apply, and there is nothing for it to act on. Not applied.

The vendor code in the tenant trees sits on older collector layouts than canonical, so a future sync from canonical replaces these edits wholesale. That is fine: canonical carries the same behaviour.

### Resend quota notice

Resend reported 100 of 100 daily emails used for the team. The journals on this host account for 29 sends in the last 24 hours (saas-worker 15, wileytest 7, wbm 2, sunstar 2, oviva, bugfixing and aisecurity 1 each). Every tenant and the saas worker share one send-only key, which cannot list sent mail, so the other sends are only visible in the Resend dashboard. Both Oviva alert emails sent at 17:34 and 17:38 went through. Not investigated further.

### Lessons

- When an agent reports zero alerts, reproduce its candidate query per topic before reading the prompt. On Oviva the model was right every day for a week: nothing adverse was in its input.
- A "- Brand Watch" topic exists next to every "Brand Monitoring X" topic. Any reader that filters by topic name must take both. `brand_coverage.py` pairs them; the observer runner did not.
- A relevance score written by a later stage can silently undo a score set at insert. Check `topic_alignment_score` on the rows a reader expects before blaming the reader.
- Measure kept and rejected per search term with `keyword_article_matches.keyword_ids` (comma text, one entry per term that found the post) before changing any site's terms. On Sunstar that turned "drop X" into "narrow X", and showed the Japanese terms were the ones worth keeping.
- The Xpoz gate's root mode makes every multi-word term equal to its first word. Qualified terms do nothing until the topic is in `all` mode.
- Adding a search term adds searches on every platform, each costing Xpoz credits. Swap terms, do not append.

## 2026-10-22 — AI in the SOC market: incumbents behind a reader switch on the map and Top 40 (start-ups keep their order), segment colours, real open-role counts, recovery from an expired Bright Data key, a reader counter for sponsors (bugfixing), and the same map fixes on aisecwire.com

### Goal

Oliver asked to start tracking the large incumbents on aisocnews.com without letting them crowd out the start-ups. He also wanted the map to show which vendors are AI MDR and which are AI SOC, and he reported that open roles for the incumbents read close to zero. Later in the day "Most active vendors" emptied, because Bright Data's key had expired the day before.

### Feature: segment colours on the Maturity Map (`cc985a86`)

The map now colours each dot by the vendor's segment. Migration **`alembic/versions/mm_037_vendor_segment.py`** adds `segment` to `bw_market_vendor_controls`, where NULL means the market's default segment. Each market lists its segments in `bw_markets.config.map_segments` as `{key, label, colour}`, with the first one as the default. Market 2 uses AI SOC `#0d9488` and AI MDR `#7c3aed`. When an incumbent is placed on the map, **`app/services/market_horizon.py`** gives it the segment `incumbent` (`#64748b`). Nine vendors are AI MDR: TENEX.AI, Daylight, Tier4ai, HoundBytes, BEYON, Eventus, VigilBase, WiseBee and Camelot Secure.

### Feature: incumbents hidden by default, with a reader switch (`558cd91a`, `bccf51bc`)

`market_horizon.compute()` now builds the start-up-only map as before. When `config.map_place_incumbents` is true, it also stores a `with_incumbents` view, so incumbents are placed on the same scale as everyone else. `gather_inputs(..., keep_incumbents=True)` and `market_benchmark.metric_values(..., keep_incumbents=True)` keep incumbents in the inputs for that view only. We kept one formula for everyone. Oliver asked why CrowdStrike scores as less active than Exaforce, and he decided the result is fair.

The weekly Top 40 now freezes two charts. Migration **`mm_038_chart_variant.py`** adds `variant` (`default` or `incumbents`) to `bw_market_vendor_chart` and adds it to the unique key. In **`app/services/market_chart.py`**, `refresh` freezes both charts. The LinkedIn weekly post still uses the default chart.

**`app/services/market_report_html.py`** adds the switch to the map and the front-page Top 40 card. Its labels are "Start-ups only" and "Including incumbents (N)". The first version said "Hidden" and "Shown", which told a reader nothing, so we renamed them in `bb0d1334`. Swimlane and Sekoia were added as incumbents today, bringing the total to 19.

### Fix: the incumbents Top 40 shipped without incumbent labels (`0dbaf0e8`)

The first incumbents chart had three problems:
- Nothing marked a row as an incumbent.
- Palo Alto showed "raised Series C, Oct 2026", taken from Crunchbase's round type for a listed company.
- All 40 rows read "New", because only one week had been frozen.

Rows whose map segment is `incumbent` now start with "Large incumbent", and that covers 9 rows this week. Incumbents no longer show a funding line. On a chart's first frozen week, the movement column is blank, because `chart()` now returns `weeks_stored`.

### Fix: switching incumbents on reordered the start-ups (`923d3c1c`)

On the incumbents chart, 7AI fell from 1st to 8th and Exaforce rose to 1st, and few incumbents showed near the top. The map scores each input as a percentile rank among the rated vendors. The incumbents view added all 19 incumbents to that group, so every start-up was re-scored. Start-ups that lead on raw volume (posts, roles, mentions) dropped the most.

In **`app/services/market_horizon.py`**, the group every percentile is read against (`ruler_ids`) is now the rated start-ups only. A placed incumbent is scored against that group but never joins it. Each start-up keeps exactly the same score and order in both views, and the incumbents slot in between. The Innovating marker and the Hiring bar are also set by the start-ups only. The formula itself is unchanged. A dry run of the new code found 0 start-ups whose score differs between the two views. We stored map 131.

We rebuilt the stored incumbents chart for the week of 12 Oct with a one-off script (`rebuild_inc_week.py` in the session scratchpad). The start-ups come from map 113, the run that closed that week and that the default chart uses. The incumbents come from map 126, scored against map 113's start-ups with the same inputs and weights. The two runs are four days apart, because map 126 is the first run with incumbent readings. 7AI is now 1st in both charts. Eight incumbents are in the 40: Google SecOps is 10th, Palo Alto 20th, CrowdStrike 26th, Arctic Wolf 30th, Exabeam 32nd, Splunk 38th, Torq 39th and Fortinet 40th.

### Fix: the incumbents chart's rows had no stage, drivers or trend (`47c2807f`)

On the incumbents chart, start-up rows had no stage, band or "what moved it" line, and every row's trend covered one week. `chart()` in **`app/services/market_chart.py`** read each row from the incumbents view of its map run. Map 113 predates that view, so the start-ups found nothing. Each row now reads the run it was taken from, and falls back to the start-up map, whose scores are the same in both views. The new `_incumbent_trends()` draws start-ups' lines over the start-up chart's weeks, and incumbents' lines from the incumbents chart's own rows. The live page now reads "Trend, 7 wks" on both charts. "Last week" stays blank until the week of 19 Oct is frozen, because no earlier incumbents week exists.

### Fix: open roles for incumbents and for start-ups with their own careers pages (`bb0d1334`, `033b829d`)

Incumbents read close to zero open roles for two reasons:
- The job list filtered out incumbents.
- LinkedIn returns at most 20 jobs per company.

New **`app/collectors/careers_count.py`** reads one total from a careers site. It takes a `careers_count` identifier of the form `system:arg` and supports Workday, Greenhouse, SmartRecruiters, Oracle, Eightfold, Google, IBM, Rippling, Jobvite, Teamtailor RSS, WordPress, a regex page counter, Breezy, Comeet, BambooHR and JSON-list lengths. A failed read raises an error instead of storing zero, and an HTTP 429 gets one retry after 30 seconds.

`_read_careers_counts` in **`app/tasks/market_monitor.py`** runs inside the daily careers-board read and stores a `job_count` snapshot. In `market_benchmark._job_values`, the newest total from the last 14 days replaces the listing count. `market_lists.jobs(..., include_incumbents=)` stops filtering out incumbents. **`app/collectors/ats_collector.py`** gains Workday listings, paged SmartRecruiters and Workday detection.

Each count covers the same organisation as the vendor's headcount. Splunk uses Cisco's Workday searched for "Splunk", and Mandiant uses Google careers searched for "Mandiant". Market 2 now has 20 `ats_board` and 42 `careers_count` identifiers. 44 of 100 start-ups now show open roles, up from 25 of 119. On the incumbents, CrowdStrike reads 365 roles, which is 3.05 per 100 staff.

### Ops/config: vendor data fixes

- **Sekoia (brand 96957):** we added it from a submission (request 54) and marked it an incumbent. Its Crunchbase link is now `organization/sekoia-2` (identifier 87643), which David Greenwood at Sekoia confirmed by email. Run 11340 read the right company, a Series B. We closed two earlier wrong links: `sekoia-io` is a dead page, and `sekoia` is a Danish care-software firm.
- **Trellix:** its LinkedIn link pointed at a different firm. It now points to `/company/trellixsecurity` (3,754 staff). We retired the wrong Crunchbase link, rejected its readings and deleted their snapshots.
- **Elastic:** its Crunchbase link pointed at a sales-as-a-service firm. It now points to `/organization/elasticsearch`, and we checked the read.
- **Other incumbents:** we checked the LinkedIn pages of the other 18, and all of them were correct.

### Incident: an expired Bright Data key emptied "Most active vendors"

On 21 Oct every Bright Data read failed with "HTTP 401 Token expired". The Activity Index only scores a vendor when its posts, jobs and mentions channels are all healthy. That left 116 vendors with failed post reads and 117 with failed job reads. By the morning of 22 Oct, only Sekoia, which we had read by hand, still had a score. The new key, the same one jabra uses, was already in `.env`, and every read on 22 Oct succeeded.

Queuing market-wide runs by hand did not help, because `entity_scheduler.claim_due` still makes a vendor in failure backoff wait until its `next_due_at`. Run 11393 sent nobody, and run 11394 sent 1 vendor. To recover, we:
1. Set `next_due_at = NOW()` on the 233 policies whose `last_error` was the 401.
2. Ran LinkedIn jobs for 118 vendors (run 11421).
3. Ran LinkedIn posts for 100 vendors (run 11423), which is the batch cap.
4. Queued the 16 vendors left over, Torq among them, one by one (runs 11436–11451).

All 16 succeeded. 118 of 119 vendors are now scored. Torq ranks 13th on 74, just outside the top 10 the report shows.

### Fix: the map caption counted the start-up view only (`f9ee9576`)

The caption under the sidebar map ("97 of 100 vendors mapped") sat outside the incumbents switch, so it kept the start-up counts when a reader switched incumbents on. In **`app/services/market_report_html.py`**, `_v2_horizon` now puts the caption inside each view and reads that view's own `counts`. aisocnews.com reads "116 of 119" with incumbents on, and aisecwire.com reads "48 of 53".

### Feature: a reader counter on the public market site, for sponsors (`90abd328`)

Oliver needs reader numbers to show sponsors. Server logs overstate readers, because crawlers and scanners fetch the page too. The new counter only counts what a person does on the page.

- **`alembic/versions/mm_039_market_page_events.py`** adds `bw_market_page_events` (one row per view, engaged read, outside-link click or leave) and `bw_market_audience_salts` (one salt per day).
- **`app/services/market_audience.py`** holds the page script (`BEACON_JS`), the cleaning rules and the stats. The script sends a view only when the tab is visible, `navigator.webdriver` is false, a real mouse, key or touch event has fired, and 1.5 seconds of visible time have passed. It then sends "engaged" after 20 seconds or half the page scrolled, a click on any outside link, and a leave with read time and scroll depth.
- We store no IP, user agent or cookie. `reader` is a hash of a daily salt, the IP and the user agent; we delete old salts, so a reader counts once a day and cannot be followed across days. The page path keeps only the view, section, page, piece and topic parameters, so subscriber `key` and `token` values are never stored.
- The server refuses bot user agents, a second view per visit, events with no view before them, and more than 25 events per visit. The source comes from `utm_source`, then the referring site, then "direct". LinkedIn, Reddit and Slack hosts each collapse to one name, and `t.co` becomes x.com.
- **`app/routes/market_audience_routes.py`**: `POST /api/market-monitor/markets/{id}/beacon` always answers 204 and records only for a public market. `GET .../audience?days=&fmt=json|csv` needs a signed-in session. The report route adds the script only for anonymous readers.
- The market monitor has a new **Readers** tab (`ui-next/src/explore/mm/views/Readers.tsx`): visitors, page views, engaged reads, median read time, a daily chart, sources, pages, outside links clicked, and a CSV of daily figures to send a sponsor.
- nginx for aisocnews.com gets a POST-only location for the beacon, rate-limited with the site's per-IP zone and capped at 4 KB. The backup is `/etc/nginx/aisocnews.com.bak-beacon-20261022`.
- **aisecwire.com (market 1), added the same evening at Oliver's request.** We applied the report-route hunk to aisecwire's own `market_monitor_routes.py`, copied `market_audience.py`, `market_audience_routes.py` and mm_039, and migrated the `aisecurity` database to mm_039. nginx for aisecwire.com has the same beacon rule (backup `/etc/nginx/aisecwire.com.bak-beacon-20261022`). aisecwire runs the older React app, not ui-next, so we wrote **`ui/src/components/newsfeed/MarketReadersView.tsx`** and added a Readers tab to `MarketMonitorTab.tsx` (`'readers'` view, shares the Period picker).
- aisecwire's `ui/src` did not match its live bundle. On 14 Oct someone built it with the incidents UI files from `0e0ce9eb` (`HighlightsSection.tsx`, `useNarrativeExplorer.ts`, `NewsFeedPage.tsx`, `narrativeExplorerApi.ts`) and never copied them into its source. A scratch build of aisecwire's source plus those four files reproduced all 67 live assets by name. We built the Readers tab on top of that base in scratch. Only the MarketMonitorTab bundle changed in content; the other renamed bundles are identical with file names masked. aisecwire's `ui/src` now matches what it serves. Backups: `/var/tmp/aisecurity_backup_20261022_fixes/{ui-static,ui-src,templates}`.

### Fix: the Readers tab now leads with the nginx log, the same count as the Monday visitor email

The first Readers tab showed only the page script, which started counting at 20:16 on 22 Oct, so it read 0 while the server log showed 72 visitors that day. Oliver asked why we were not using the nginx logs. We already had a tested log count in **`scripts/aisocnews_weekly_visitors.py`** (8bf0a519, the Monday email), and we should have built on it from the start.

- **`scripts/aisocnews_weekly_visitors.py`**: `scan_logs` takes `host` and `market_id`, defaulting to aisocnews.com and market 2, so the weekly email is unchanged (dry run for the week to 18 Oct: 517 visitors, as before).
- **`alembic/versions/mm_040_market_log_visitors.py`** adds `bw_market_log_visitors` (market, day, visitors, page views, sources, pages). Applied to `test` and `aisecurity`.
- **`scripts/market_log_visitors.py`** applies the weekly email's visitor test to both public sites and writes one row per day. Root's crontab runs it hourly at :07 (the logs are root-only), rewriting today and yesterday; `--all` rewrites every day the logs hold. We backfilled 9 to 22 Oct: aisocnews.com 1,188 visitors and 3,245 page views, aisecwire.com 500 visitors since its launch on 12 Oct.
- **`app/services/market_audience.py`**: `stats()` returns a `log` block, and the CSV leads with the log's visitors and page views, followed by the page script's confirmed readers, engaged reads and clicks.
- Both Readers views (ui-next `Readers.tsx` on bugfixing, `MarketReadersView.tsx` in the older app on aisecwire) now show visitors and page views from the log, the daily chart, sources and pages from the log, and the page script's confirmed readers and engaged reads next to them.
- The logs keep about 14 days, so history older than that is lost, and stored rows are the only lasting record.

### Feature: AI traffic flagged on the Readers tab

Oliver asked to flag traffic from AI, especially OpenAI, Anthropic and Perplexity. The bot filter had dropped all of it. The Readers tab now has an AI panel with three counts from the nginx log, for both sites:
- **Visitors from AI:** people who clicked through from an assistant. `scripts/aisocnews_weekly_visitors.py` now names the source from the referrer host or the `utm_source` tag ChatGPT adds (`chatgpt.com`, `openai`), and treats the Claude desktop app's browser as Claude. A `utm_source` tag now also counts as "came from another site" in the visitor test, so a few days rose by one or two (14 Oct 80 to 82). These sources show "(AI)" in the sources table, and the Monday email lists them by name.
- **AI assistant reads:** pages fetched by ChatGPT-User, Claude-User, Perplexity-User and similar agents, which fetch because a person asked a question. Claude Code is counted separately, because some of it may be our own work.
- **AI search indexing:** pages fetched by OAI-SearchBot, PerplexityBot, Claude-SearchBot and YouBot for their indexes. Training crawlers (GPTBot, ClaudeBot) are in neither count.

**`alembic/versions/mm_041_market_log_ai.py`** adds `ai_reads` and `ai_index` to `bw_market_log_visitors` (applied to `test` and `aisecurity`). `scripts/market_log_visitors.py` fills them; `market_audience.stats()` returns a `log.ai` block; the CSV gains `visitors_from_ai` and `ai_assistant_reads`. Over 9 to 22 Oct, aisocnews.com had 8 visitors from ChatGPT, 579 assistant reads (ChatGPT 281, Claude 205, Claude Code 87, DuckDuckGo AI 6) and 732 indexing fetches (Perplexity 459, ChatGPT search 255, You.com 18). aisecwire.com had 69 assistant reads and 68 indexing fetches.

Not fixed: `/robots.txt` answers with a 302 on both sites, so AI crawlers cannot read it.

### Feature: robots.txt and llms.txt on both public sites

nginx's catch-all `location /` sent every unknown path to the front page with a 302, `/robots.txt` included, so crawlers and AI agents never saw crawler rules. Both sites now serve `/robots.txt`, `/llms.txt` and `/llm.txt` (the same file) as plain text from `/var/www/aisocnews` and `/var/www/aisecwire`. The source files are in **`deploy/public-sites/<host>/`**. robots.txt allows everything except the payment steps (`inquiry|subscribe/{checkout,done,cancelled,webhook,reissue}`) and the reader counter's endpoint, and points to llms.txt. llms.txt describes the site and lists the main pages, sections, feeds and the advisory, MCP access and MCP setup pages, using each site's own page names (aisocnews.com leaves out `/subscribe`, which now goes to the front page). nginx backups: `/etc/nginx/{aisocnews,aisecwire}.com.bak-robots-20261022`.

### Fix: the About page said the site has no analytics scripts

The privacy section said "The site has no accounts, cookies or analytics scripts", which stopped being true when the reader counter went in. `market_report_html.py` on both sites now says the site sets no cookies, that the access log is also used to count visitors and kept as daily totals only, and has a "Visit counting" paragraph on what the script sends and the daily code it keeps.

### Feature: HTML and CSV downloads on the Readers tab

The Readers tab links to both, for the period selected. `GET .../audience?fmt=html` returns `market_audience.stats_html()`: one self-contained page (no external files, light and dark) with the visitor and AI figures, a daily chart that names each day's numbers on hover, the AI, sources, pages and outside-link tables, and how we count. `_log_stats` now treats days before a site's first visitor as no data rather than zero, so aisecwire's figures start on 12 Oct.

### Ops: today's map and Top 40 fixes deployed to aisecwire.com

Oliver asked to deploy the fixes to aisecwire.com (the `aisecurity` site, market 1) and to switch incumbents on there too. Its tree has drifted from bugfixing (no Advisory page changes, no `tied_count`), so we did not copy whole files where they differ:
- `market_benchmark.py`, `market_report_html.py` and `tasks/market_monitor.py` got only today's diff (`cc985a86~1..47c2807f`), applied to aisecwire's own copies and checked hunk by hunk.
- `ats_collector.py`, `market_chart.py`, `market_horizon.py` and `market_lists.py` were identical to the old base, so we copied them from bugfixing, and added `careers_count.py`.
- We first tested the files in a scratch copy of the tree against the `aisecurity` database, then copied them in. The old files are in `/var/tmp/aisecurity_backup_20261022_fixes`.
- Migrations: aisecwire never applied mm_036, so we added a copy of mm_037 with `down_revision = 'mm_035'`, then mm_038. Its `alembic current` is mm_038. The reader counter (mm_039) is not on aisecwire.

Config on market 1: `map_place_incumbents = true`, and one segment, `AI security` in the site's teal `#0E7C86`. Without a segment, incumbents get no `incumbent` segment, so neither the map nor the Top 40 would mark them. We stored map 18 (39 start-ups, 48 with the 9 incumbents) and built the incumbents Top 40 for the week of 12 Oct with the same script as market 2: start-ups from map 11 (the run behind the default chart), incumbents from map 18. Five incumbents lead it (Kong, Palo Alto Networks, SentinelOne, CrowdStrike, Zscaler); F5, Cloudflare, Cisco and Check Point are also in the 40. The start-ups keep their default order (Aembit, Zenity, Vijil, ...).

### Verification

- The live aisocnews.com "Including incumbents" Top 40 first showed 9 "Large incumbent" rows (Torq 34th), with no "raised Series C" line. After `923d3c1c` it shows 8, and Torq is 39th. 7AI is 1st on both charts, and both read "Trend, 7 wks".
- `bw_market_vendor_chart`, market 2, week of 12 Oct: 40 rows in the `incumbents` chart; the default chart is unchanged.
- The careers-count read on 22 Oct read 42 of 42 counts.
- `build_overview(conn, market 2)` at 18:28: 118 of 119 vendors scored.
- No automated tests were added for `careers_count.py` or the chart variant. Both were checked against the live database only.
- Reader counter, checked with Playwright on the live site: a plain automated browser recorded nothing. A browser with `webdriver` hidden that moved the mouse and scrolled recorded a view, an engaged read, a click on cyberfuturists.com and a leave, all with source linkedin.com. We deleted those test rows. The audience endpoint returns 401 without a session. We did not open the Readers tab while signed in.
- aisecwire.com reader counter: a test browser reporting itself as HeadlessChrome sent events and the server refused all of them, as designed. With a normal user agent it recorded a view, an engaged read and a leave from linkedin.com, and `market_audience.stats` read 1 visitor, 1 engaged read, 10 s median. We deleted the three test rows. The audience endpoint returns 401 without a session. We did not open aisecwire's Readers tab while signed in.
- aisocnews.com, 20:16 to 21:27: no reader events. The front-page loads in that window were WordPress exploit scanners, cloud addresses that loaded nothing else, and one iPhone link preview, so zero is the right count.
- aisecwire.com: the public page shows "Including incumbents (9)" on the map and the Top 40, and 9 "Large incumbent" rows. A screenshot with the switch on showed grey incumbent dots and the legend "AI security 39, Incumbent 9". The restart logged no tracebacks.
- Map caption: a test render of both sites before the restart gave "97 of 100" / "116 of 119" (aisocnews) and "39 of 44" / "48 of 53" (aisecwire).

### Propagation

The incumbents switch, segments and open roles are features, so they stay on bugfixing, except aisecwire.com, which Oliver asked for. The reader counter is on bugfixing and aisecwire. The commits are on `fix/ingest-pipeline-spec`, not pushed. We applied migrations mm_037, mm_038 and mm_039 to the `test` database, and mm_037 (a copy), mm_038 and mm_039 to `aisecurity`. bugfixing restarted at 17:01, after 18:00, after each of `923d3c1c` and `47c2807f`, and at 21:21. aisecwire restarted at 21:16, 21:22 and 21:32. aisecwire's tree is not under git, so its changes live only in the copied files. We did not build the Readers UI files into git, because `static/aunoo-next` holds other sessions' builds.

### Lessons

- An expired provider key can silently empty a public ranking. Nothing alerted us; Oliver noticed it on the page. An alert when most vendors drop out of the Activity Index would catch it sooner. This is not built yet.
- A run queued by hand still respects each vendor's retry delay. After a provider outage, reset `next_due_at` for the failed policies before queuing runs.
- Name a reader switch by what the reader will see, never by the switch's state.
- When a second view adds vendors, score them against the first view's group, never add them to it. Otherwise a reader who flips the switch sees every existing row move.

## 2026-10-21 — Jabra PoV: cleaner collection, a client-ready pack, vendor evidence; Japanese false matches stop before the AI steps (jabra, sunstar)

### Goal

Get jabra.aunoo.ai ready for the internal review (21 Oct) and the customer demo (28 Oct). Oliver asked why so many articles were rejected, why internal notes showed in client views, what "unresolved" means, why switched-off groups were listed, and why the vendor monitoring did not feed the pack. Each question led to a change below.

### Ops: the Monday jobs run now, not next Monday

We ran the Monday document watch and the Monday tracker-and-pack job by hand instead of waiting for 26 October. The document watch found nothing new. The tracker read 1,396 articles, and the pack email went out (Resend `01a15d7b`).

### Fix: four search terms that pulled in thousands of unrelated stories

The collection held 13,564 rejected articles against 1,425 approved. The news search treats a multi-word term as "all these words anywhere", so four generic terms caused 8,701 of the rejects, among them "IT budget 2027" with 5,027 rejected against 40 kept. The relevance check rejected them correctly, so nothing wrong reached the pack, but each one cost a scoring call. We renamed the four keywords in place (ids 50, 25, 23 and 51) to narrower terms and added three new ones (57, 58 and 60), then ran G3 and G4 by hand. A fourth new term, "bank opens office hub" (id 59), had all 186 of its first articles rejected, so we deleted it. The spec records both changes (`4eb80851`, `6e0380cd`).

### Fix: internal notes in client views (`5abcedd7`)

The source register, the pack, the Explore tab and the connector showed working notes that name internal tools and other customers' sites, plus a row (S30) for an import that was never built. **`data/jabra_pov/sources.json`** now uses client wording: S30 is dropped (32 → 31 sources), and S27–S29 name AuNoo as publisher. **`app/services/jabra_pov_pack.py`** returns provider display names and keeps only the five workstream labels. **`app/services/jabra_pov_html.py`** no longer names a script in the tracker note. Backups: `/var/tmp/jabra_sources.bak-20261021`, `/var/tmp/jabra_evidence.bak-20261021`.

### Feature: what the verdicts mean, and a How it works page (`5602b02b`)

"Unresolved" had no definition anywhere. The code does not compute the driver and hypothesis verdicts: people set them by hand in research passes. `VERDICT_HELP` in **`jabra_pov_pack.py`** now explains the three verdicts and the four reasons a driver stays unresolved. `HOW_IT_WORKS` describes collection, the relevance check, labels, evidence records, verdicts and the schedule, and we checked each statement against the scripts and settings that do the work. Both appear in the HTML pack, as an Explore sub-tab and in the driver panel.

### Fix: switched-off groups listed, and raw collector errors shown (`883ca3f2`, `5e44786f`)

The pack, the Explore tab and the connector listed the two AI keyword groups and the OpenAI feed, all switched off, and the Japanese group showed the raw text "Partial: 5 article(s) failed in processing". The group and feed queries in **`jabra_pov_pack.py`** now filter on `is_active`. `_group_status()` turns the stored error into a short status such as "Last run: 5 articles could not be saved.", and a feed with an error shows "Last read failed.". We cleared group 4's stale `last_error`. Source S27's name no longer says "(G1 and G2 off)" (`5e44786f`). The client setup document (`/var/tmp/jabra_setup_doc.py`) now lists only active groups and feeds, with no Status column and without S21, and we re-sent it (Resend `01a15e55`).

### Fix: a dropped false match still went on to relevance and the AI analysis step (`92e50575`, canonical)

For Japanese, Chinese and Korean groups searched through TheNewsAPI, `_save_articles_batch` in **`app/tasks/keyword_monitor.py`** drops a result whose page lacks the search term, because TheNewsAPI returns such results. On jabra it dropped 213 of them on 21 Oct. The caller still passed the full list to `auto_ingest_pipeline`, so dropped results were scored and analysed. Five passed both, and then the save failed with 0 rows updated, which is where the five "failed" Japanese articles came from. Nothing was lost. `_save_articles_batch` now also returns the dropped URLs, and the caller removes them before the relevance check. New test: `test_a_dropped_phantom_never_reaches_ingest` in `tests/test_keyword_monitor_rounds.py`, which fails on the old code.

Sunstar runs an older, drifted copy of the file with the same flaw, and it runs Japanese searches. We patched it by hand: the batch function returns `(saved_count, phantom_dropped)`, and the caller filters the same way. Backup: `/var/tmp/keyword_monitor.py.sunstar.bak-20261021`.

### Ops/config: jabra's relevance model

The usage log showed that the relevance check's AI step on jabra ran on Nova Lite (12,712 calls, $2.62), not Haiku. Haiku had run 14 times, for $0.02, during setup on 20 Oct. We still set `RELEVANCE_MODEL` from `claude-haiku-4-5` to `bedrock-kimi-k2-5`, the code default. `RELEVANCE_FALLBACK_MODEL` stays on Haiku as the outage fallback.

### Ops/config: the vendor market had no collection topic

The "Professional Audio" market page warned "No collection configured", because `bw_markets.config` had no `collection` key. Two jobs need that key and skipped silently without it: the vendor-post check (`market_post_relevance.assess`) and the new-company scan. G4 already searches the vendor and headset terms, so we set `config.collection.topic_name` to the Jabra topic, as peri's market does. Backup: `/var/tmp/jabra_market1_config.bak-20261021.json`. We then ran the vendor-post check by hand: 9 posts, 5 kept, 4 turned away (a SteelSeries gaming post, GN's theatre-hearing post, and two Logitech room-booking posts).

### Feature: vendor evidence and a vendor activity section (`282a8e43`)

The market had collected 23 vendor events and 672 matched articles since 20 Oct, but **`jabra_pov_pack.py`** read none of them. Our evidence pass added E149–E161, each with a verbatim passage and an assessment. They cover:
- Jabra's WorkLife 2026 survey, which had been approved in the collection on 13 Oct but never used;
- Jabra Plus service plans;
- the EPOS IMPACT 400 Wireless;
- HP Poly Focus 6 pricing;
- Jabra Perform 55;
- Evolve3 in India, and Yealink's India release;
- Logitech's battery-repair programme;
- Logitech on energy-driven remote-work policy.

They are linked into D1, D2, D4, D6, D13, D14 and D15 and into H1, H2, H4, H5 and H6, and no classification changed. Script: `/var/tmp/jabra_vendor_evidence_20261021.py`. Backups: `/var/tmp/jabra_*.bak-20261021-vendor`.

`select_vendor_events()` is a pure function that decides which events the pack shows. It reuses the market's own `context_patterns()` and `exclude_patterns()` from `market_corpus`, so it filters with the same terms as the market page. It drops an event when all of its posts were rejected by the vendor-post check. It takes each event's links to drivers and hypotheses from the evidence records that cite the event's source, never from the event's text. `_vendor_activity()` reads the market whose collection topic is the Jabra topic. The section appears in the HTML pack, in an Explore sub-tab (`VendorActivityPanel`, bundle `explore-DuY1_pBi.js`) and as connector section `vendor_activity`. Today it shows 11 events and leaves out 12: 7 off-topic, 3 on excluded terms (gaming headset, esports) and 2 rejected posts. We re-sent the pack (Resend `01a15e98`).

### Verification

- `scripts/jabra_pov_validate.py`: 0 problems; 161 evidence records, 161 assessments.
- `pytest tests/test_jabra_pov_vendor_activity.py tests/test_mcp_jabra_pov_tools.py` (jabra venv): 16 passed.
- Canonical keyword monitor: the new test fails on the old code; 89 keyword-monitor and ingest tests pass.
- ui-next `tsc --noEmit`: clean; `deploy.sh` built in `/home/orochford/scratch-jabra-ui`.
- Live connector (`/var/tmp/jabra_mcp_test.py`): 37 of 37 checks pass, including `vendor_activity` with 11 events and no gaming items. Test key 6 was minted for one day and then revoked.
- The rendered pack contains no internal tool or other-customer names (grep count 0).
- Not verified: the Explore sub-tab has not been viewed in a browser; sunstar's patch was compile-checked only, because its venv has no pytest.

### Propagation

- **jabra:** everything above is live. It was restarted at 12:54, at 12:59 (the queued quiet restart) and at 14:36. Work is committed on `feature/jabra-pov` through a temporary index (`5abcedd7` … `282a8e43`); none of it is pushed. Built assets and templates were copied into jabra but not committed, as before.
- **Keyword monitor fix:** committed in canonical on `fix/ingest-pipeline-spec`. Copied to jabra (live), aisecurity and peri (not restarted, and neither runs Japanese, Chinese or Korean searches), and patched by hand into sunstar (restarted 13:55). Other sites still have the flaw if they run CJK groups through TheNewsAPI.
- **Database and config changes on jabra only:** keyword renames, additions and deletion; group 4 `last_error`; market 1 `config.collection`; the `.env` model setting.
- **Local leftovers:** `/tmp/jabra_idx_client_view_20261021`, the temporary git index, can be deleted.

### Lessons

- A market without `config.collection.topic_name` skips the vendor-post check and the new-company scan without logging anything visible. Set it whenever a market reads another topic's collection.
- When a filter drops items during a save step, the drop must also reach every later step that reads the same list.

## 2026-10-20 — Jabra PoV: new site, evidence pack in Explore and over MCP, research rounds, scheduled collection

### Goal
Jabra (GN Group) asked for a proof of value. Their contact is Vlad Moza. The internal review is
on 21 Oct at 11:00 BST and the customer demo is on 28 Oct at 14:00 UK. The research
specification asks for a set of documents: an executive brief answering five questions, an AI
adoption baseline, a workflow and voice assessment, a 3 × 3 sector matrix, an update of Vlad's
16-driver planning slide, an evidence pack of 8–12 cards, a collection handover and three
worked cases. The design and the full build log are in **`docs/JABRA_POV_TENANT_SPEC.md`**.

### Feature: the jabra.aunoo.ai site
- **Site:** a new customer site on port 10029, copied from bugfixing, with
  `ENABLED_MODULES=jabra_pov,brand_watcher,market_monitor` and `AUNOO_UI_NEXT=1`.
- **Collection:** one topic, "Jabra — Workplace AI and Audio Demand", with keyword groups G1–G5 and tested RSS feeds.
- **No AI collection of its own.** G1 and G2 are off, as the user asked: the site imports
  wileytest's already-scored AI articles instead. Jev, our cheap yes/no classifier, judged
  51,843 of them and the import kept 830 (`scripts/jabra_import_ai.py`).
- **Market Monitor:** watches six audio vendors under a $20 monthly cap
  (`MARKET_MONTHLY_BUDGET_USD=20`).
- **Collection state at 15:00 CEST:** 1,363 approved articles, 11,314 rejected by the
  relevance check, and 592 never processed. The unprocessed rows are ones only the AI groups
  matched; they were skipped on purpose.

### Feature: the pack as an analysis module, an Explore tab and MCP tools (`315d94f7`)
- **Module:** **`app/core/modules.py`** registers `jabra_pov`. It is off on every site unless
  `ENABLED_MODULES` names it, so it stays on the site that asked for it.
- **Routes:** **`app/routes/jabra_pov_routes.py`** serves `/api/pov/pack`,
  `/api/pov/articles` and `/api/pov/export.html`, all behind the session check.
- **Pack data:** **`app/services/jabra_pov_pack.py`** builds the pack's data from
  `data/jabra_pov/*.json` and the site's own articles. It never adds adoption figures together.
- **HTML:** **`app/services/jabra_pov_html.py`** renders the pack, including a new appendix
  that gives every cited evidence record a link target.
- **Explore tab:** "PoV Research" (`ui-next/src/explore/tabs/pov/`), built the same way as the
  Swiss Election Watch tab and shown only where the module is on.
- **MCP tools:** **`app/mcp_access/jabra_pov_tools.py`** adds four, `get_pov_overview`,
  `get_pov_section`, `get_pov_evidence` and `list_pov_articles`, which refuse where the module
  is off.
- **Playbook:** **`app/mcp_access/recipes.py`** gains an optional `module` field, so the
  `pov_question` playbook is listed only on sites with the module.

### Feature: the research rounds and the evidence store
Each round used research agents writing staging files, followed by a check before merging.
`verify.py` re-fetched every source and matched the quoted fragments, or every figure for table
passages. A merge script then renumbered the records into `data/jabra_pov/`.
- **Rounds:**
  - **Sectors:** E13–E35; then China, the Middle East and Japan, E36–E59.
  - **Drivers:** E60–E110.
  - **Workflow and voice:** E111–E148.
- **Result:** 148 evidence records and 12 cards (the user approved the card set). All 9 matrix
  cells are assessed. Of the 16 drivers, 2 are challenged (D1, D6), 3 supported (D8, D10, D16)
  and 11 unresolved, each with what would settle it.
- **Brief:** answers Q1–Q5 in about 1,230 words.
- **What the checks caught and fixed before merging:**
  - quotes that were a summary tool's rewording;
  - a claim no agent had actually read (Deloitte and PwC in Dubai);
  - passages out of source order;
  - publication dates guessed from reporting cycles;
  - a figure attributed to the whole Emirates NBD group that belongs to its UAE bank;
  - prose stored in `contradicting_evidence` fields, which hold ids only.
- **Status field:** "workforce change" joins the voice section's three statuses, for headcount records.

### Ops/config: scheduled collection
Three jobs are in root's crontab; the old crontab is backed up at `/var/tmp/root_crontab.bak-20261020`.
- **Daily 05:30 — `scripts/jabra_daily.sh`:** moves the wileytest import checkpoint back 3 days,
  imports, then labels the collection by workstream.
- **Monday 06:00 — `scripts/jabra_doc_watch.py`:** loads new primary documents and emails a list.
  - Sources: SEC EDGAR for Microsoft, Alphabet, Zoom, Logitech and HP; GN's reports; Yealink on
    cninfo; Fed statements; NOAA; EIA.
  - The ECB deposit rate comes from the ECB data API and is reported but not loaded.
  - We seeded it with the 116 documents listed today, so it does not backfill.
- **Monday 07:30 — `scripts/jabra_weekly_pack.sh`:** runs the Forecast Tracker with the
  challenge probes, re-renders the pack, and emails it (`scripts/jabra_email_pack.py`).

### Feature: client documentation of the site setup, and a keyword fix (`12a3faa1`)
- **Setup document:** `/var/tmp/jabra_setup_doc.py` reads the site's database and the PoV
  store and writes `data/jabra_pov/out/jabra_site_setup.html` in the jabra tree, for Jabra's
  own records. It has 11 sections: site and access, the research topic, keyword groups, feeds,
  the imported AI news, workstream labels, vendor monitoring, primary documents, the tracker's
  hypotheses, the source register and the schedule.
- **Scrubbed for the client:** the first draft named another customer's site, internal tools
  and file paths. The generator now rewrites six source descriptions (S01, S09, S21, S27, S28,
  S29), drops S30, and strips `scripts/` and `Files:` mentions. A text check of the output
  finds none of those names.
- **Emails:** we sent the user a plain-paragraph summary of the work, then the setup document
  as an attachment through Resend (`/var/tmp/jabra_send_summary.py`,
  `/var/tmp/jabra_send_setup.py`). The second send of the setup email carries the keyword fix.
- **Keyword fix:** at the user's request, keyword 40 in G4 changed from "Yealink OfficeZen" to
  "Yealink ZenOffice32". Yealink sells no product called OfficeZen. Vlad's slide text in
  `drivers.json` still says "OfficeZen", because that is what the slide says. The spec records
  the change, committed on the Jabra branch as `12a3faa1`.

### Incident: the restart script restarted the wrong site
`~/bin/restart_tenant_services.sh` ignores its arguments. Run as `--check jabra.aunoo.ai`, it
restarted skunkworkx.aunoo.ai. It then stopped at staging.aunoo.ai, a unit that no longer
exists. Skunkworkx was back up at 11:43 CEST, and nothing else was touched. The safe check is
`scripts/restart_when_quiet.sh --check <site>`.

### Incident: evidence links went nowhere, and a shifted id
- **Dead links:** the HTML pack linked every evidence id, but only the 12 cards had link
  targets. Links from the brief, matrix and drivers to E13–E148 led nowhere. The new appendix
  ("Supporting evidence register") fixed it.
- **Shifted id:** dropping a duplicate record shifted the devices records down by one, so the
  brief cited E149, which did not exist. The checking script caught it before the pack went out.

### Incident: the user's email address in one request header
One research agent put the user's email address in the User-Agent header of one SEC full-text
search request. It went to sec.gov only, and the agent switched to a generic contact string
afterwards. The scheduled jobs use the site's `noreply@aunoo.ai` address.

### Verification
- `scripts/jabra_pov_validate.py`: 0 problems, 148 records, 12 cards, 9 of 9 cells, 11 of 16 drivers unresolved.
- `pytest tests/test_mcp_*.py` in a worktree of the branch: 70 passed.
- The live MCP suite (`/var/tmp/jabra_mcp_test.py`) passed 36 of 36 against
  https://jabra.aunoo.ai/mcp with a one-day key, which we then revoked.
- The rendered pack has 148 evidence links and 148 targets.
- Test runs of the jobs:
  - **Daily job:** judged about 300 articles and kept 1, in 11 seconds.
  - **Document load:** loaded Logitech's Q1 FY27 exhibit 99 as approved.
  - **Tracker:** assessed 1,335 articles.
- The weekly pack email was only dry-run tested; the first real send is 26 Oct.

### Propagation
- **Commits:** `315d94f7`, `f847fbc3` and `12a3faa1` on branch `feature/jabra-pov`, built from `25e222ba`.
  The branch is not pushed and not merged.
- **Not on this branch:** this entry and `docs/JABRA_POV_TENANT_SPEC.md` live in the
  bugfixing working tree on `fix/ingest-pipeline-spec`. The spec is also committed on the
  Jabra branch.
- **jabra.aunoo.ai:** runs all of it.
- **Other sites:** none, because the module is off unless enabled.
- **Uncommittable state, in jabra only:**
  - jabra's `.env`;
  - the site's database rows (topic, groups, feeds, Market Monitor config, imported articles);
  - root's crontab lines;
  - the setup document and the two email scripts, which live in `/var/tmp`;
  - the Explore bundle `explore-S-4c48kj.js`, built in `/home/orochford/scratch-jabra-ui`.
- **Rebuilding the site:** a rebuild from the branch would need this state recreated by hand
  from the spec's build log.

### Lessons
- ALWAYS re-check an agent's quoted passages against the source page before merging. Agents
  paraphrase through fetch summaries, guess dates and occasionally cite text they did not read.
- NEVER use `~/bin/restart_tenant_services.sh` for a check; it ignores arguments.
- After dropping a record from a staging file, re-read the merged ids before writing prose that cites them.

## 2026-10-18 (afternoon) — Auspex: sending a message crashed the panel in current Chrome; the new pages now report crashes and contain them

### Goal
On bugfixing, Auspex crashed the moment an answer started to arrive. The steps were: open
Auspex on `/explore/next/market-monitor`, pick "Market Monitoring SOC Automation", send a
message. The console showed `Uncaught TypeError: l is not a function` in `shell-*.js`. The
answer itself was generated and saved; only the page broke.

### Fix: the panel's scroll effect returned a Promise (`80ed5ce2`)
**`ui-next/src/shell/auspex/AuspexPanel.tsx`** scrolled to the newest message with
`useEffect(() => end.current?.scrollIntoView({ block: 'end' }), [messages])`. Without braces,
the effect returns whatever `scrollIntoView` returns. Older Chrome returns `undefined`. The
user's Chrome 155 returns a Promise from scroll methods. React stores an effect's return value
as its cleanup, so it kept the Promise. On the next update, when the first chunk of the answer
arrived, it called the Promise and threw. The effect body now has braces and returns nothing.

This was the only effect in `ui-next` that returned the result of a DOM scroll or focus call.
We checked with a TypeScript-checker scan of all 356 effects, and a scan of the built bundles
for expression-bodied effects.

### Feature: crash reports with the component trail, and error boundaries (`855b822c`)
We could not reproduce the crash, so we made the page report it.
- **`ui-next/src/shell/ErrorBoundary.tsx`** (new) exports `rootOptions`. Every page's
  `createRoot` now takes it (`ui-next/src/*/main.tsx`, six entries). Uncaught errors and errors
  caught by a boundary are logged with React's component trail: `[aunoo] uncaught error:` or
  `[aunoo] error caught by a boundary:`, then `Component trail:`.
- **`ui-next/src/shell/AppShell.tsx`** wraps the page content and the Auspex panel in
  `ErrorBoundary`. A crash there now shows an error card with a Reload button for that part
  only, instead of blanking the page.

The first report from the user's browser named component `X` at `AuspexPanel-C-TugQXg.js:2:9429`.
We decoded that with source maps from a scratch build of the same commit, made with
`vite build --sourcemap hidden` into the scratchpad. Its chunks were byte-identical to the
deployed ones. The location mapped to `AuspexPanel.tsx:150`, the panel component itself.

### Why it took a long detour
Every test before the report ran in headless Chromium 1223, whose `scrollIntoView` still returns
`undefined`. That covered replaying the saved answer on a local copy of the app, two real Sonnet
answers on the live site through nginx, a sweep of every Explore tab, and a fake React DevTools
hook that inspected about 380,000 effects. All of them passed, so I wrongly pointed at the user's
browser extensions. The user's own log had the decisive clue earlier: a full stylesheet reload on
send. That was the user's browser re-rendering after the crash, not an extension.

### Verification
- In the test browser, `Element.prototype.scrollIntoView` was patched to return a Promise, as
  Chrome 155 does. The pre-fix development build then failed with React's warning
  "useEffect must not return anything besides a function … returned a Promise" and
  `destroy is not a function` in `<AuspexPanel>`. The deployed fix ran the same replay with no error.
- `npx tsc --noEmit -p .` was clean; `ui-next/deploy.sh` built and published both changes.
- The deployed `AuspexPanel-Bl647mRV.js` contains `useEffect)(()=>{J.current?.scrollIntoView({block:\`end\`})}`, which returns nothing.
- Test conversations 390, 392 and 393, which we created on bugfixing, were deleted. 388, 389 and
  391 are the user's own.

### Propagation
- **bugfixing:** live since 15:27 CEST via `deploy.sh`. Front end only, so no restart was needed.
- **Commits:** `855b822c` and `80ed5ce2` on `feat/aunoo-design-reskin`.
- **Other sites:** none. They do not serve the new pages (`AUNOO_UI_NEXT` is set only on
  bugfixing), and the old Auspex is plain JavaScript, not React.

### Lessons
- ALWAYS give a `useEffect` arrow a block body unless it returns a cleanup. `() => f()`
  returns `f()`'s value, and browser APIs can start returning Promises: scroll methods already do.
- Our headless Chromium lags real Chrome. When a crash reproduces only in the user's browser,
  check what changed in their Chrome version before blaming extensions.
- Ship crash reporting with the component trail early. It found this bug on the first report,
  after hours of failed reproduction.

## 2026-10-18 — Incident: the host ran out of memory and stalled; two reboots; caps, alerts and the first database backups added

### Goal
Every site on the shared host went unresponsive from about 09:40 and stayed that way until a
reboot at 10:55. It stalled again soon after the reboot, and a second reboot followed at about
11:12. We restored service, found the cause, and added guards so one service can no longer starve
the host. During that work we found there were no Postgres backups at all.

### Incident: memory thrash, no OOM kill (09:40–11:15)
The host has 62 GB of RAM. The apps' own memory, not counting file cache, climbed from 67% of RAM
on 16 Oct to 91% at 09:40 on 18 Oct. That left about 3 GB of file cache. The kernel then kept
evicting program code and database pages and reading them straight back. Nothing was killed, so
nothing failed outright, and the host slowed to a crawl instead. sysstat (`/var/log/sysstat/sa18`):

| Time | Load | CPU in kernel | Disk reads |
|---|---|---|---|
| 09:30 | 2 | 2% | 0.26 GB/s |
| 10:10 | 364 | 97% | 9.2 GB/s |
| 10:20 | 130 | 87% | 10.6 GB/s |

nginx workers hung on writes from 10:42 (kernel `blocked for more than 122 seconds`). Smaller
stalls had already happened on 17 Oct at 20:40–22:10, and on 18 Oct at 04:00 and 07:00. sysstat
keeps 9 days, and across all of them the host ran at 71–81% memory use, so headroom was always
thin. The biggest users at 10:27:
- LiteLLM proxy (laouad's, unused since 8 Sep): 9.4 GB
- saas.aunoo.ai, 4 workers: 5.8 GB
- saasmvp web and worker, back since 17 Oct for testing: about 5 GB
- the tenant apps, each 2–4 GB and growing with uptime

`vllm-qwen` and `vllm-phi3` both bind port 8765, so qwen crash-looped and reloaded an 8B model
each time. Swap (`md0`) is mirrored onto a 16 GB USB stick, so swapping ran at USB speed.

Right after the reboot, all services together used 20 GB of their own memory, against 59–60 GB
before the outage. The growth comes with uptime. No per-process history existed, so we could not
name the single process that tipped it over.

### Incident: a kill loop also SIGKILLed Postgres (11:13)
A `pgrep -f "…|litellm|…"` loop meant to kill and disable the model servers also matched the
Postgres backends of the DB user `litellm`. Their unit is `postgresql@16-main`, so the loop
SIGKILLed Postgres and disabled it. Postgres recovered cleanly from its log at 11:14:38 and was
re-enabled. The kill step failed with `Invalid argument` on the units it was aimed at, so those
kept running until a later `systemctl stop` by unit name.

### Incident: we caused a second slowdown (12:15)
I started the first database backup and a Phi-3 load together. Both read heavily from disk: the
backup reads each database, and Phi-3 reads about 7.6 GB of model weights as it loads. Meanwhile
`saas-worker-restart.timer` started saas-worker on its own, even though the unit was disabled. I/O wait reached 31% and
1.4 GB went to swap. Stopping all three cleared it within minutes.

### Ops: memory caps on the services that grew
New `MemoryHigh`/`MemoryMax` drop-ins in `/etc/systemd/system/<unit>.service.d/memory.conf`.
`MemoryHigh` makes the service reclaim its own memory, and `MemoryMax` restarts it.
- `saas.aunoo.ai`: 4G/5G. `workers.conf` cut from `--workers 4` to `2`; the old copy is
  `workers.conf.bak-2026-10-18`. The cap covers the master process plus both workers, about
  3.3 GB normally.
- `saas-skills-worker`: 768M/1G. **Raised to 2G/3G on 19 Oct at 12:34.** With the reranker
  (cross-encoder) loaded, the worker sat at about 860 MB. The kernel throttled it 100,676 times,
  and validation jobs 327 and 330, plus newsletter 329 running alongside, stalled for 16 to 20
  minutes with no log output. Newsletters on their own stayed under 768M. The old file is
  `memory.conf.bak-2026-10-19`. **Raised again to 3G/4G at 12:45.** On its own, validation job 332
  peaked at 2,050 MB (988 MB program, 923 MB file cache) and was throttled 705 times at 2G.
  Newsletter job 331 peaked at 410 MB. 3G covers both running at once. Host at the time: 58%
  memory used, 22.5 GB available.
- `saas-worker`: 5G/6G. It started at 3G/4G and was throttled 312,459 times while catching up on
  938 articles, so we raised it. `saas-worker-restart.timer` (every 4 h) is on again.
- `vllm-phi3`: 9G/10G. It stalled at 4G, because loading the model reads its weights through file
  cache that counts against the cap.

### Ops: services left off and disabled
- LiteLLM proxy: no tenant, saas config, cron job, unit or container uses port 4000. The proxy's
  own spend log has no request after 8 Sep.
- `vllm-qwen`: no user found, and it clashes with `vllm-phi3` on port 8765.
- saasmvp web and worker: they were test services.
- pearson: it was down before today.

`vllm-phi3` is back and needed. saas summaries (`summarize.py`) and entity extraction
(`extract_ner.py`) use it. When it's down, they fall back to the `article_analysis` model, which
is Bedrock Claude Haiku 4.5.

### Ops: Postgres
- `idle_in_transaction_session_timeout = '5min'` set cluster-wide with `ALTER SYSTEM`.
- `wiley_user` and `wileytest_user` are exempt (set to `0`), so a bundle build that holds a
  transaction during an LLM call isn't cut off.

### Ops: the first database backups
None existed. The 04:00 pull from 138.201.60.247 uses `rrsync -ro /home/orochford/tenants/`, which
copies code and `.env` files but not `/var/lib/postgresql`.
- **`/home/orochford/bin/pg_backup.sh`**, run from root cron at 01:30, does the following:
  - dumps one database at a time with `nice -n 19 ionice -c3 pg_dump -Fc`, paying tenants first
  - runs `pg_dumpall --globals-only` for the roles and passwords
  - dumps the `aunooscraper_pg` Docker instance on port 5431
- Output goes to `/home/orochford/tenants/_pgdumps/<date>/`, inside the folder the 04:00 pull
  copies. Each dump is written to `.partial`, checked with `pg_restore --list`, then renamed.
  Dated folders older than 7 days are pruned, but only after a run where every dump succeeded.
- **The first full run (01:30–05:10 on 19 Oct) ended with `done fail=0`**: 49 dumps, 111 GB.
  newsdb, in the Docker instance, was 40 GB and took 75 minutes, which pushed the run past the
  04:00 pull. That dump also set off the `newsdb_read_growth` alert at 05:30, and the run set off
  `memory_pressure` at 01:31.
- **On 19 Oct we moved newsdb to a weekly run.** `pg_backup.sh weekly` dumps only newsdb into
  `_pgdumps/weekly/<date>/` and keeps the 2 newest copies. Root cron runs it at 21:00 on Sundays
  (`0 21 * * 0`). The nightly run skips the databases listed in `WEEKLY_DOCKER_DBS`. We moved the
  19 Oct newsdb dump into `weekly/2026-10-19/`, so a copy exists before the first weekly run.
  Script backup: `pg_backup.sh.bak-2026-10-19`; crontab backup: `/root/crontab.bak-2026-10-19`.
  We checked the syntax and the database routing, but have not run the weekly mode end to end.

### Ops: alerting and metrics
- **Prometheus** was down after both reboots. It is now `restart: always` in
  `/opt/monitoring/docker-compose.yml` and on the container.
- **New rules** in `/opt/monitoring/prometheus/rules/alerts.yml`, both based on `MemAvailable` so
  file cache counts as free:
  - `MemoryUsageHigh`: above 85% for 30 minutes
  - `MemoryUsageCritical`: above 92% for 5 minutes
- **`/opt/monitoring/update-worker-metrics.sh`** now also writes
  `custom_systemd_unit_memory_bytes` for every running service, once a minute.

### Ops: evening alert cleanup (20:00–21:50)
- **The LiteLLM probe kept firing `ServiceProbeFailing`** for port 4000 after we turned the proxy
  off. We commented the probe out of `/opt/monitoring/prometheus/prometheus.yml` (backup
  `prometheus.yml.bak-litellm-off-20261018`). A HUP reload did not pick the edit up, because the
  file is bind-mounted into the container on its own and `sed -i` gives it a new inode. A
  `docker restart prometheus` did. Alertmanager had no active alerts from 20:27:16.
- **The `Nginx 5xx error spike` alert (Grafana, 278 errors in 5 minutes) was mostly a bot.** One
  address, 34.35.30.148, sent about 277 probes for `/.env`, `/phpinfo.php` and similar paths to
  n8n.aunoo.ai, and each got a 502. Nothing was listening on :5678. The rest came from the
  off-site server's uptime check on saasmvp (138.201.60.247, one 502 every few minutes, because
  saasmvp is off), two hits on the disabled bwtemplate site, and a 16-second gap on agentic.
- **We removed n8n.aunoo.ai from nginx.** We deleted the link `/etc/nginx/sites-enabled/n8n`; the
  file stays in `sites-available`. Requests for that name now go to `00-default-catchall`, which
  refuses the TLS handshake. Before removing it, we checked that n8n is unused: no container,
  unit or pm2 process; the `n8n_data` volume holds 3 workflows, all inactive, last edited
  13 Nov 2025, with 0 executions; no site folder, cron job or `/home/orochford/bin` script
  references `n8n.aunoo.ai` or port 5678. We left the volume and the image in place.
- **We deleted the n8n.aunoo.ai certificate** with `certbot delete --cert-name n8n.aunoo.ai`, so
  its renewal no longer fails. If n8n comes back, issue a new certificate first, because the
  `sites-available/n8n` file still names the deleted certificate files.
- **Another session restarted saas.aunoo.ai twice** (21:07:52 and 21:39:54, `systemctl restart
  saas.aunoo.ai.service saas-skills-worker.service`). Each restart left agentic, badaura and saas
  returning 502 for about 15 seconds. That stays under the 5xx alert's 20-error threshold.

### Ops: cron and kernel
- `brand_retry.py` on six sites went from every 30 minutes, all at :00 and :30, to every 4 hours
  at staggered minutes (`:02`–`:27`). Across the six logs since 6 Oct, about 3,400 runs found work
  17 times and saved nothing.
- `vm.swappiness=10` in `/etc/sysctl.d/60-swappiness.conf`.
- A one-off `at` job at 00:30 on 19 Oct runs `swapoff -a && swapon -a`, only if free memory
  exceeds swap use plus 8 GB.

### Verification
- **Disks:** both NVMe drives have 0 media errors, 0% wear and no critical warning
  (`nvme smart-log`). `md2` is idle with no resync; it has been running on 2 of its 3 members
  since setup.
- **Sites:** all 9 tenant sites and badaura returned 200 on `/login` in 5–85 ms after recovery.
  After Postgres restarted, the site logs showed no connection errors.
- **Alerts:** a test alert sent through the Alertmanager API arrived on Discord and by email.
  `promtool check rules`: 9 rules. Prometheus reports 41 per-service memory series.
- **Phi-3:** the saas worker logged `vLLM available for summarization` at 13:28. Phi-3 had handled
  121 requests by 13:29.
- **Backup:** the first run dumped globals plus wiley (2.7 GB), oviva (17 MB), sunstar (126 MB) and
  panaya (19 MB), each passing `pg_restore --list`. We stopped it during wbm at 12:17 to relieve
  the host. The full run first happens at 01:30 on 19 Oct. **We have not yet tested a restore
  into a scratch database.**
- **Stability:** from 12:40 to 14:47, available memory stayed at 32–35 GB, I/O wait at 0–1% and
  load at 1–15.

### Customer impact
- nginx logs between 09:40 and 11:15 show no customer browser sessions. The browser traffic came
  from two IPs that also hit bugfixing, saas and sunstar, which only we use.
- From 11:13 until 11:33, badaura, saas and agentic (the claude.ai connector) were down, because
  saas.aunoo.ai was stopped.
- Keyword collection runs every 12–24 hours per group. No group on wiley or oviva was due in the
  window, and none was overdue afterwards. Groups that ran 10:56–11:15 on bugfixing, abm and
  wileytest may have partial results.

### Propagation
Nothing here is in git. Every file lives on this host only:
- `/etc/systemd/system/*.service.d/memory.conf` and the saas `workers.conf`
- `/opt/monitoring/{update-worker-metrics.sh,prometheus/rules/alerts.yml,docker-compose.yml}`
- `/home/orochford/bin/pg_backup.sh`
- root crontab (backup copy at `/root/crontab.bak-2026-10-18`)
- `/etc/sysctl.d/60-swappiness.conf`
- the Postgres settings, in `postgresql.auto.conf` and the role settings
- `/opt/monitoring/prometheus/prometheus.yml` (LiteLLM probe commented out)
- the removed `/etc/nginx/sites-enabled/n8n` link and the deleted n8n.aunoo.ai certificate

A rebuilt host gets none of it. This entry is the only record.

### Lessons
- NEVER kill by `pgrep -f <word>` when the word is also a DB user or database name. The
  Postgres backends carry it in their process title. Kill by unit name.
- `saas-worker-restart.timer` starts saas-worker even when the unit is disabled. Stop the timer
  as well.
- A `MemoryHigh` cap counts file cache. For anything that loads large files, such as model
  weights, set it above what normal running needs.
- Don't start a full backup at the same time as a model load. Each is safe alone on this host.
- Two reboots left Prometheus down under `unless-stopped`. Check the monitoring stack after every
  reboot.
- After editing `prometheus.yml`, run `docker restart prometheus`. A HUP reload keeps the old
  copy, because the file is a single-file bind mount.
- When a service is switched off on purpose, also remove its probe and any nginx site for it.
  A probe left behind for a stopped service turns into a false alert.

## 2026-10-17 (late evening, fourteenth review) — Wiley Q4 bundle: no silent collapse at render time; the audit export reconciles to the published counts

The fourteenth review found the audit export counted 75 confirming links where the deck counted 62.
The difference came from a second hidden collapse: the deck's event loader (`_events_by_topic`,
`wiley_delivery_service.py`) ran `_collapse_near_dupes` over the included rows and dropped the
lower-confidence row of each pair, links and all, with no record. It dropped 16 rows. Eight were
real duplicates the merge step had missed; eight were distinct events fused on three ordinary
shared words ("open source research", "quantum error correction"), including IBM's and Diraq's
DARPA Stage C and Tencent's and IonQ's error-correction results.

- **`_events_by_topic`** counts every included row; it no longer collapses anything.
- **`near_duplicate_pairs`, `record_duplicate_decision`, `audit_duplicate_decisions`**
  (`wiley_event_extraction.py`): the collapse rule only proposes pairs. A pair is merged
  (`merged_into`, links inherited as candidates for the link judge) or recorded as distinct, with
  reason, decider and time in the payload's `duplicate_review`. The build stops while any pair is
  undecided.
- **`audit_link_registry`** and a registry step in the link judge: an active link to a name that is
  not one of the topic's deck scenarios is rejected with that reason, and the build stops if one
  remains (row 2580 carried a link named after the topic itself).
- **wileytest records**: 7 pairs merged and 9 recorded as distinct, each with a reason
  (`duplicate_decisions.csv`); survivors re-judged; the enabling-milestone policy applied to the
  two IBM rows now counted (Error Correction confirms rejected). Counts moved: Hybrid Models 9→10
  (AIPOCH's workbench counted again), Logical Qubit Transition 4→7 (IBM Research's execution
  model, IBM's DARPA Stage C, planqc and LOGIQC's competition selection), Credibility Crisis 12→11
  (the link judge rejected MI5's alert on re-reading: covert state funding of research is a
  peer-review integrity matter, not an AI-operations gap). Explorer 222→231 events.
- **Audit export v2** (`r19_export.py`): one line per link on every row, with event date and
  basis, row inclusion, canonical row, registered scenario, `count_in_report` computed with the
  deck's own loader and per-scenario split, and an exclusion reason for every link not counted.
  `reconciliation.txt` checks the export's counted links against the published HTML scenario by
  scenario: 29 of 29 match, 65 confirming and 7 countering. Neutral ratings are not evidence and
  are outside the merged-link invariant by design.

Verification: `tests/test_wiley_event_links.py` 11 passed; merged-link, duplicate and registry
audits empty; build 20:44 approved_with_warnings with 0 errors, narrative review clear; every
changed sentence read against the 20:25 deck.

## 2026-10-17 (evening, thirteenth review) — Wiley Q4 bundle: mixed evidence reads as mixed; enabling milestones are not outcomes; audit export

The thirteenth review read the merge-repair bundle. Counts and arrays agreed everywhere; the
interpretation did not.

- **`_calibration_read`** (`forecast_pptx_export.py`): confirming and countering events that net
  to zero read "Mixed evidence — N confirming and M countering; not enough to resolve the
  forecast" (category `contested`), whatever the consensus basis. Before, a high-consensus 1/1
  scenario read "the evidence isn't showing up" and sat on the headline gap list.
- **Rate check** (`wiley_narrative_review.py`): "faster than anticipated" and "ahead of schedule"
  are timing claims the counts cannot support; the exemption for them is gone.
- **wileytest records**: thirteen links rejected by hand with a recorded reason, applying the
  fourth review's rule (an enabling milestone is not the outcome a scenario claims) to both
  directions: five counters to NISQ Limitations Sustain Classical Infrastructure (2718, 2720,
  2724, 2726, 2727, 2729, 2730 across runs) and four confirms to Error Correction Unlocks
  Practical Applications (2724, 2727, 2733, 2764). Both scenarios are back to too early. The
  federal STEM announcement is described as the record has it (STEM education, 8 October), and
  "materialising faster than anticipated" is gone.
- **Audit export** (`link_audit_export.csv` / `.json`, session scratchpad, emailed): one line per
  scenario link on every Q4 row, 250 lines (179 active, 67 rejected, 4 hand-locked, 0 removed
  without record, 0 undecided), with before-repair standing and rationale, origin, disposition,
  reason, decider, time and judge identity. Restored-only versus combined statuses in
  `status_table.json`.

Verification: tests 10 passed; merged-link audit 0 gaps; build 20:24 approved_with_warnings, 0
errors, narrative review clear; HTML 62 confirming and 7 countering links, every array equal to
its count; every changed sentence read against the 12:16 deck. Emailed 20:25 (Resend
01a14b1c-e60d-7d5b-a7df-ed387e3286c4). The build overwrote the local copy of the 16:55 deck
because it reused the round-17 file names; round scripts must never write over a sent file.

## 2026-10-17 (late afternoon) — Wiley Q4 bundle: links lost in the duplicate merge, put back with provenance; a build fails on a silent loss

### Goal
A question from the user ("did we find zero counter-evidence?") led to the finding that the
duplicate-merge step of 16 Oct had dropped scenario links: it carried wording, dates and
sources to the kept row and not the merged rows' ratings, and the link judge then rebuilt the
survivors' links from nothing. The audit of all 321 rows for the quarter found 74 lost links
(65 confirming, 9 countering) on 35 surviving rows. The deck's counts matched its lists all
week because both read the same thinned record.

### Link provenance (`wiley_event_extraction.py`)
Every entry in `scenario_relevance` is now one of: an active link (`judged`, `decided_by`,
`decided_at`, `rationale`), a candidate (`candidate`, `inherited_from`, `inherited_at`), a
rejected link (`rejected`, `rejected_by`, `rejected_at`, `rejected_reason`, kept as the record),
or a hand-set link (`locked`). `_normalize_scenario_relevance` and therefore every count ignore
candidates and rejections. `inherit_links` runs in the merge: the merged rows' active links go
onto the survivor as candidates (a link the survivor already holds records the twin in
`also_from`; a rejected link is not re-litigated). `links_to_decide` gives the link judge, per
row, this run's proposals, the row's candidates and the links a previous run kept; the judge
prompt (1.1.0) carries each link's `source` and returns a decision with a direction for every
link. `resolve_links` writes the keep or the rejection with the judge's reason, leaves a
candidate undecided when the judge gave no verdict, records a candidate on a hand-locked
scenario as rejected by the lock, and allows one active link per scenario (the lower-probability
one of two kept directions is recorded as superseded). `judge_event_links_for_bundle(row_ids=…)`
re-judges chosen rows only.

### Build gate (`audit_merged_links`, `wiley_bundle_supervisor.py`)
After the events stage, every active link on a merged-away row must be on its final survivor as
an active link with the same scenario and direction, or as a rejection with a reason. Otherwise
the build raises `BundleRequiresReviewError` with one finding per gap ("link never carried to
the survivor", "undecided candidate on the survivor", "direction changed on the survivor with no
recorded decision", "survivor row missing" when ratings would be lost). A locked re-export is
gated the same way.

### Review checks (`wiley_narrative_review.py`)
An actor with two events in one sentence ("Anthropic's Claude filing a false tip … in parallel
with Anthropic's OpenEvidence partnership") had the label near one mention held against the
other event. A label now counts only around the mention whose stretch of text up to the next mention
carries the event's own subject words. The event-count check reads "zero counters" and "no
counter-evidence". A repetition check flags a two-word phrase repeated within four words (a
repair twice produced "previously requiring tasks previously requiring"). `review_and_repair`
takes an `accepted` snapshot of the last sent bundle's text: a judge-only error on a segment
identical to it is advisory, because the judge is not deterministic and its fresh errors on
reviewed text sent the repair agent over sentences it then garbled. The What's Changed list
ranks events the letter names first and shows them in the letter's order.

### Repair on wileytest (data)
Links backed up to the session scratchpad (`links_backup_before_repair.json`). Inheritance
applied to 41 survivors (54 candidates), link judge run on those rows (111 s; per topic it
rejected 0, 13, 21, 13, 2 and 6 links with reasons), audit after: zero gaps. Of the nine
counter ratings on merged rows: four stand on their survivors (OpenAI's 722 papers against Open
Infrastructure Transformation; the dropped NIH veto order against Political Centralization,
twice; the train-American-scientists initiative against Collapse), four were rejected by the
judge with a reason (Meta's weights, the AstraZeneca–Summit deal, AbbVie's Juvmo approval, the
veto withdrawal against Collapse), one was superseded by the judge's confirming reading of the
same event (Biocon's Perjeta settlement). Ten scenarios changed count or status; see
`count_changes.json`, with each link marked restored or fresh. Three status changes rest mainly
on fresh ratings the judge made when it re-read those rows: NISQ Limitations and Proprietary
Inertia to crowd_wrong, Error Correction Unlocks Practical Applications to holding.

### Verification
`tests/test_wiley_event_links.py`: 10 tests on the pure functions (inheritance with a conflict
and a twin, decisions for proposals, candidates and previous links, keep/reject/unresolved,
superseded directions, lock rejection, no re-litigation of a rejection, repeated runs stable,
audit naming each gap kind, counts ignoring rejections and candidates); green on the bugfixing
venv against the wileytest tree and against bugfixing. Live audit on wileytest: 74 gaps before,
0 after. The first build after the repair stopped at the gate on two undecided candidates
(correct behaviour; resolved, then clean). Final build 16:54: reviewer approved_with_warnings with zero errors, narrative review clear with no repairs in its last pass, 26 slides differ from the 12:16 deck in text (counts, statuses, evidence lists, repaired sentences, the What's Changed order), HTML 66 confirming and 11 countering records with no gaps.

### Propagation
Code on bugfixing (canonical), wileytest and wiley by patch script; commit the commit titled "Wiley bundle: links lost in the duplicate merge, put back with provenance". Data repair on
wileytest only. Restart queued after the commit.

### Lessons
- NEVER let a step that rewrites a row drop fields it does not understand. The merge wrote
  wording and left the links behind; nothing downstream could tell.
- A count that matches its list proves nothing about what the list lost upstream. Audit the
  rows that leave the deck, not only the rows on it.
- "Zero counter-evidence" is a finding to check, not a result to report. The pipeline still
  does not search for evidence against a scenario; this repair restores what was found.

## 2026-10-17 (afternoon) — Wiley Q4 bundle: a fully locked bundle is a plain re-export

Once every bundle narrative key and every topic's narrative keys are locked, a build no longer
asks the planner or runs a writer: `_bundle_fully_locked` in `wiley_bundle_supervisor.py` sets an
empty plan, the humanizer and the narrative review have nothing to do, and the reviewed text goes
to the reviewer and the render. A build-only run on wileytest went from ten to twenty minutes to
95 seconds, with the deck text-identical to the sent one. The trade: a locked bundle does not
notice evidence edits on its own, so the runbook rule after a record change stays unlock, rerun
the review, lock.

### Verification (whole day)
Each round was built on wileytest from the patched tree and checked before sending: reviewer
verdict `approved_with_warnings` with zero errors, stored narrative review `clear`, deck 100
slides with no ellipsis or overflow in the synthesis boxes, slide 87 "8 confirming events"
against eight sourced rows on slide 89, HTML embedded data with every trend's `n_confirm` equal
to its array length (55 confirming, 3 countering), no null `date_basis` over 222 explorer
records, matrix cell rules on rows 2/3/4, docx letter equal to the payload letter, served cache
md5 equal to the emailed file. The 12:16 and 15:07 decks are text-identical to the 10:51 deck
on every slide and notes page. Emails: 11:27 (tenth), 11:50 (eleventh), 12:16 (twelfth).
Precedence dry run: 60 events, 1056 s, 20 without results, 2 "verified" (both precursors), 9
unverified. Fully locked re-export: 95 s against ten to twenty minutes before.

### Propagation
Commits `557f36fb`, `1d743fe8`, `073418f3`, `08885812` on bugfixing (canonical). The same hunks
are on wileytest and wiley by patch script; the only supervisor difference left on the two
Wiley sites is their older local severity-word helper, not today's work. All three sites
restarted quiet on the final code at 15:09, 15:10 and 15:11. Record edits on wileytest
(`extracted_events` 2248, 2250, 2567, 2589, 2608) and the payload restores are data, not code,
and exist only on wileytest; their reasons are in `edited_by` and the edit history. The round
scripts live in the session scratchpad and are not in the repo.

### Lessons
- NEVER send from a build without diffing its deck text against the last sent deck. The
  planner is non-deterministic, the humanizer and the grounding checks are model rewrites, and
  the review stage reworks whatever it is handed.
- A lock on a parent path must cover its children at every check. Two exact-match checks
  (humanizer, exec stage) each let a reviewed letter be rewritten before `_is_locked` existed.
- Treat the window and precedence judges' outputs as proposals. The precedence judge's two
  "verified" rows were precursors of the event; it is propose-only now.
- The `gpt-5.4` alias on the Wiley sites is Claude Sonnet 4.5 on Bedrock
  (`app/config/litellm_config.yaml`); the judges are that model there.

## 2026-10-17 (early afternoon, twelfth review) — Wiley Q4 bundle: matrix cells on their rows; a parent lock covers its children everywhere

The twelfth review found the middle-row cells of the HTML matrix had no grid placement, so the low
cells sat beside the MIDDLE label. Fixed in the CSS (`#cell-mid-*` on row 3, `#cell-lo-*` on row 4)
and the build script now reads the grid rules back from the generated file.

The rebuild for that fix exposed a worse thing. The planner chose to regenerate the executive
letter on a plain rebuild, the lock on `exec_summary` was not honoured because the exec stage
looked only for `exec_summary.<field>`, and the in-pipeline narrative review then repaired the
fresh letter twice and rewrote six tension displays and a body. `_is_locked` and
`_exec_summary_locks` in `wiley_bundle_supervisor.py` now treat a locked parent as covering its
children at every lock check (overview, letter, expert commentary, the exec stage's restore). The
reviewed letter, lede, displays and body were restored by hand from the 10:51 files, and the sent
deck is text-identical to that one.

## 2026-10-17 (midday, eleventh review) — Wiley Q4 bundle: the HTML exports every judged record, three consensus bands, date bases on every row

The eleventh review read the HTML and the docx against the deck. The prose matched across the three
files; the HTML did not match its own totals. Four scenario ledgers listed six evidence rows
against declared totals of ten, ten, nine and eight (thirteen confirming records missing), the
calibration matrix read every basis under 60% as low consensus and so put a 58% scenario in the
outlier row, two records had no date basis, and inferred dates were shown bare.

- `forecast_bundle_html.py`: every confirming and countering record is exported (the `[:6]` cap is
  gone), so a drawer's "Confirming (10)" lists ten and the print ledgers expand the full lists. The
  matrix has three rows as the methodology defines them: high consensus at 60% or more, a middle
  band from 41% to 59% ("below the high-consensus threshold", leaning or undecided), low at 40% or
  less; only the low row carries the outlier reading, and an unknown basis goes to the middle row.
  Event lists label dates "reported" (article basis), "inferred", or "date basis unknown".
- `_sync_events_into_payload` and `_fmt_event_line`: "What's Changed" rows and evidence-slide lines
  say "inferred YYYY-MM-DD" for inferred dates, as the notes already did.
- The humanizer rewrote a locked, reviewed letter on a plain rebuild (an Oxford comma in the
  reviewer's sentence). `humanize_bundle_payload` matched locked paths exactly, so a lock on
  `exec_summary` did not cover `exec_summary.letter`; it now covers children and list items. The
  in-pipeline narrative review runs whenever the humanizer changed a field, not only after a writer
  stage (`wiley_bundle_supervisor.py`).
- wileytest records: 2248 (Sun Pharma) and 2250 (AI2 OlmoCore 3) had no date basis; the articles
  do not date the actions, so both are "reported" on the article date.

## 2026-10-17 (morning, tenth review) — Wiley Q4 bundle: where a development takes place, and whether it was announced before the window

One finding on slide 3. The letter's international sentence listed "WashU Medicine researchers'
prize-winning tool" under "non-U.S. research infrastructure". Washington University School of
Medicine is in St. Louis, and the university announced the award on 14 September 2026, a week
before the forecast; the 1 October article the extractor dated it by was later coverage. The
window judge could not see that, because the article never says when the award was made.

- `geography_findings` (`wiley_narrative_review.py`): a sentence framed as international ("Internationally",
  "non-U.S.", "outside the United States", "overseas", "in Europe") is read development by
  development. Each named event (actor words plus one of its own subject words in the sentence,
  so "IonQ's Cambridge centre" is one IonQ row, not all of them) goes to the new
  `wiley_geography_agent`, which says where the development takes place: `us`, `non_us`, `mixed`
  or `unknown`. The place is the development's, not the head office's, so IonQ's Cambridge centre
  and Google's access for 200 European researchers pass and the WashU prize is an error. Verdicts
  are cached per event for the run. "geography" is a preflight-owned category.
- `judge_event_precedence_for_bundle` (`wiley_event_extraction.py`, after the window judge): for
  each deck event, a Bright Data web search on the actor and the subject's distinctive words, then
  the new `wiley_precedence_judge_agent` reads the results and says whether the same action was
  announced before the window, citing the result and its date. A verdict is verified only when
  the cited result is one of the results the code sent, carries a date before the window that the
  code can read in its own title, snippet or URL, and names the actor, two subject words and the
  action word; the rest are unverified. The judge applies nothing on its own: both lists go into
  the synthesis payload under `precedence_review` for an analyst, and `WILEY_PRECEDENCE_APPLY=1`
  moves the verified rows to historical, dated by the announcement, out of the deck, with the
  "What's Changed" list re-synced. The
  search budget is the host's shared Bright Data allowance, so a run checks at most
  `WILEY_PRECEDENCE_SEARCHES` events (default 60): the ones the narrative names first, then the
  ones on an evidence slide, then the rest by confidence. `WILEY_SKIP_PRECEDENCE=1` skips the
  stage. The first dry run (17 Oct 2026, 60 events, 18 minutes, 20 searches without results) called two rows verified and both were precursors, not the action (CERN's 130 clusters in April for an October expansion to 139; an order being drafted on 20 September for its abandonment on the 23rd), and nine unverified, two of which were worth a hand edit: the 20,000-device Coathanger compromise cited in a 7 October Dutch warning was disclosed in 2024, so the record now says the warning is the development and the compromise its context, and CERN's expansion is "reported 15 October" because the article does not date it. So the judge applies nothing on its own: its proposals are stored in the synthesis payload under `precedence_review`, the verified tier also requires the action word, and `WILEY_PRECEDENCE_APPLY=1` is the only way it moves a row.
- `_sync_events_into_payload`: a "What's Changed" row whose date is the article's says "reported
  2026-10-02", as the evidence notes do; the HTML's ledger and event-explorer lists carry the same
  label (`forecast_bundle_html.py`).
- Prompts: judge 1.5.0 (geography), repair 1.5.0 (a U.S. development leaves the international
  list), exec summary 3.5.0 and cross-topic 1.4.0 (the place is the development's).
- wileytest records: 2608 (WashU prize) dated 2026-09-14, historical, out of the deck, hand note.
  Letter sentence replaced by hand with the reviewer's wording; the narrative review then ran
  clean over the whole bundle.

## 2026-10-16 (night, ninth review) — Wiley Q4 bundle: counts from the judged list, date provenance in the records

Two findings, both in the evidence records. A topic synthesis said "9 confirming events" for a
scenario whose evidence slide listed eight: the count had gone stale when a row left the ledger
and no deterministic check counted events per scenario. And the record for NSF's $1.4 billion
said "withheld on 2 October" when the report describes an amount accumulated over the preceding
year; the date-type check had let it through because a same-day event's subject words matched
the sentence.

- `_event_count_findings` (`wiley_narrative_review.py`): "N confirming/countering events" in a
  sentence that names a scenario (full name or its first two or three words; the looser
  two-word match read "partnership … biosimilar" as a scenario name) must equal that scenario's
  ledger count; a sentence naming none passes when any scenario has the count.
- `_date_basis_findings` narrows same-day events by actor first (initials count, matched in
  the date's own clause), then by subject words. Day-first dates ("2 October") were invisible
  to every date check, because the shared `_DATE_WORDS` pattern is month-first only; the
  review module now reads them too, in the date check, the date-type check and the figure
  stripping.
- `_historical_findings`: a sentence that restates a row the window audit holds as
  historical (three shared distinctive words, the actor named, no context marker) is a
  `window` error; the ledger now carries each topic's historical rows.
- Evidence-slide notes carry each row's date type ("reported", "dated", "inferred") and stage
  beside its source.
- Window judge 1.0.3: a season is its last month; a precursor's date (a tip, the cuts an
  initiative responds to, an amount accumulated over a year) is not the event's date. Its
  second pass on the Q4 set still over-reached on two rows and was not applied; the NIH record
  was dated by hand from the ACLU article (summer terminations, before the window) and left as
  context, and the $810 million rescission package was recorded from the White House PDF of
  25 September as a proposal across 11 accounts with $27.7 million for AHRQ research, judged
  confirming with a rationale that keeps it distinct from GAO's 7 October finding.

## 2026-10-16 (late night) — Wiley Q4 bundle after the eighth review

The eighth review read a deck whose overview, themes, decision framework and letter had been
regenerated one minute before it was sent. The round-seven review had run and passed; then a
rebuild for a one-line body edit let the planner rerun the cross-topic and letter stages, and
nothing reviewed what they wrote. The findings were the writers' usual classes on fresh text:
a causal link from pharmaceutical patent pressure to a publisher's portfolio review, rates and
capacity ("incidents are outpacing validation partnerships: ten events versus five") read off
scenario counts, a February 2025 contract cancellation dated 25 September 2026, article dates
written as occurrence dates, and theme bodies of five sentences shrunk and cut on the slide.

**The pipeline reviews what it writes** (`wiley_bundle_supervisor.py`). A new stage after the
bundle payload is saved runs `review_and_repair` whenever any writer stage ran in that build,
before the reviewer and the render, and reloads the repaired text. `WILEY_SKIP_NARRATIVE_REVIEW=1`
turns it off for a run. The hand-run scripts lock the bundle and topic narrative keys after
the review, so a planner regeneration restores the reviewed text.

**Window membership** (`judge_event_window_for_bundle`, `wiley_window_judge_agent` 1.0.1). The
extractor dates an event by its article; an in-window article that revisits an earlier action
became a new event. The judge reads each included event with its source article's title, date
and summary and classifies it in-window, historical (with the occurrence date the text gives)
or unknown. A statement made in the window (disclosed, apologised, reported) is in the window
whatever it describes. A historical row with an occurrence that ends before the window is dated
by it, marked `historical` and taken out of the deck; one without such a date stays as a report
(`date_basis` article). Year-only dates ("in 2026") place nothing before the window. It runs after
the link judge in `run_event_extraction`. On the Q4 2026 set it found the NCES row (set by hand
to 11 February 2025 from the AP report), the OpenAI scrape of UN data (April to June) and the
second-term climate cuts; five of its first verdicts over-reached and were reverted by hand.

**Three more checks** (`wiley_narrative_review.py`): `_rate_findings` (outpacing, faster than,
keeping pace, scale gap, can no longer absorb, is accelerating; passes when the sentence says the
counts do not measure it), `_bridge_findings` (two topics' terms in one sentence with a causal
connector, not marked separate; topic terms are the words unique to one topic's name, scenarios
and actors), `_length_findings` (theme body three sentences or 380 characters, overview seven or
1,000, framework body five or 720). The themes, overview and framework slides show whole
sentences and carry the full text in the notes, the themes with each named topic's judged events
and sources.

Prompts: judge 1.4.0, repair 1.4.0, cross-topic 1.3.0, letter 3.4.0, window judge 1.0.1.

## 2026-10-16 (late) — Wiley Q4 bundle after the seventh review

The seventh review was a targeted handoff: a wrong company on the expert view, breaches
placed at review platforms the ledger has no incident at, a causal link the events do not
state, an equity investment filed under licensing, a count of nine filings that included a
lawsuit, a swapped comparison baseline, and tension bodies cut mid-clause with an ellipsis
on the synthesis slides. Each is now a check in code, mirrored in the judge, repair and
writer prompts, and the slide shows a complete sentence. Commit below, same hunks on
wileytest and wiley.

**Who did it, where, and what kind** (`wiley_narrative_review.py`). Five deterministic
checks were added to the preflight. Actor attribution: a clause that shares three
distinctive words with a ledger event, one of them rare, and names another actor but not the
event's, is an identity error ("OpenAI models submitting false tips to police" for
Anthropic's Claude). Actor names include initials (NSF, GAO) and three-letter acronyms;
words shared by three or more actors (Quantum) name none; the check runs per clause so a
list of nine filings beside Samsung's deal does not become Samsung's. Transfer: a security
word and a peer-review or editorial-platform phrase in one sentence, with no ledger event at
such a platform and no analogy or hypothesis marker before the security word. Causal: "is
forcing", "accelerating demand for", "is prompting" between developments, unhedged. Deal
type: a transaction label (licensing, investment, acquisition, approval, settlement…) that
introduces a named event within 120 characters, or follows it within 40, must cover the
event's own kind; a colon list stays one clause. Comparison baseline: "once reserved for X"
keeps the event's X by head noun. The type-count check now allows adjectives between the
number and the type ("nine generic/biosimilar submissions") and compound types ("submissions
and approvals"); the Too-early progress check matches a scenario by its first two
distinctive words ("private research capital" for Private Capital Drives AI Innovation
Leadership) and counts "emergence" as a progress word. Judge errors in these categories on
a sentence the preflight passed are advisory.

**Display sentences** (`wiley_bundle_supervisor.py`, `forecast_pptx_export.py`,
`wiley_display_agent.md`). A tension body longer than the synthesis panel shows is
rendered as `display`: one complete sentence of at most 170 characters that the briefing
writer supplies, or that the new display agent writes from the body. `display_ok` checks it
in code (length, no ellipsis, a full stop, every figure and capitalised word from the
body; month names allowed). `finish_displays` then runs the preflight and the judge on the
displays, the judge seeing each display's body and flagging only what the display adds (a
changed actor or object, a gloss); a failing display is rewritten with the finding as
feedback, up to three passes, then dropped, and the slide falls back to the clause cut.
Sonnet 4.5 copied the body's first sentence until the agent was given a word budget (22)
and told not to copy. A repaired body drops its display; `review_and_repair` calls
`finish_displays` at the end. On the Q4 2026 bundle 17 of 18 displays passed; one was set
by hand after the judge rejected it on a scenario claim the sentence does not make. The
full body stays in the notes.

**Cross-topic writer sees the ledger.** `_cross_topic_payload` carried a headline, a
Strengthening/Stable/Cooling distribution and one theme label per topic, and no events;
that is where the review-platform breaches and the "emerging" reputation economy came from.
It now carries each topic's status sentence, scenarios with their judged events, the
reconciled events and the briefing lede, with the organisation and metric definitions.

Prompts: judge 1.3.0, repair 1.3.0, briefing 1.4.0 (`display`), cross-topic 1.2.0, recs
1.3.0, expert view 1.3.0, display agent 1.0.0.

## 2026-10-16 (night) — Wiley Q4 bundle after the sixth review

The sixth review confirmed the count, metric and transaction-state fixes and left findings
about meaning that survives a correct count. Commit below, same hunks on wileytest and wiley.

**Date type and statement dates.** The preflight now reads each date in a sentence against
the ledger: a date every matching event holds as an article date ("reported") cannot be
written as when the development happened, and a date whose event is a statement (apologised,
disclosed, warned) belongs to the statement, not to what it describes ("agents accessed
Medicare on 29 September" for an apology of that date about June). Ledger events carry
`date_basis`; the judge, repair and writer prompts carry the same rule.

**Event type and stage.** "Ten completed agreements" for a ledger of releases, platform
access and launches is an error: a count described by one type must match the actions of
that scenario's events. "Agreed to integrate" stays an agreement; "will host by summer 2027"
stays future.

**Hypothesis as fact.** An overview, theme, decision-framework or expert-view sentence that
describes a scenario with no judged events as emerging, accelerating or routing around
gatekeepers is an error unless it marks itself as a watch item or a hypothesis. The judge
also checks platform-breach claims against named incidents and recommendations against the
named tool's documented scope (a generation-time watermark on all published material).

**The expert view is reviewed.** Slide 4 was written from forecast-time sample headlines
and was never a review segment; it still said the administration was "asserting veto
authority". It is now written from the period's events (`named_events` per topic, with
state and date type) and reviewed with everything else.

**Synthesis slide layout.** Section positions come from the estimated height of the text
above them (about 60 characters per line at 9.5pt), bodies are cut at a sentence boundary
at 180 characters (120 if three still do not fit), and the full text sits in the notes.

## 2026-10-16 (evening) — Wiley Q4 bundle after the fifth review

The fifth outside review of the Q4 2026 deck found six P1 defects. Four of them had one
cause: the writers and the narrative judge saw each topic's events as one pool, so a
synthesis could credit a scenario with events its evidence slide never shows, count
statuses that matched no slide, and quote an event count as "10 points". Commit 6a8d85fb,
applied as the same hunks to wileytest and wiley (their writer prompts stay on Sonnet 4.5).

**Each scenario carries its own events.** `_topic_data_payload` lists, per scenario, the
events judged to bear on it with their direction, and a written-out tally
(`status_sentence`: "Of 5 scenarios: 2 holding, 3 too early."). The writers are told that
only a scenario's own `events` confirm or counter it. The narrative judge's ledger has the
same per-scenario lists, and a sentence crediting a scenario with any other event is
`absent`.

**Editor regeneration passed the writers no events.** `regenerate_single_stage` called
`_topic_data_payload(a)` without `named_events`, so every scenario read Too early to a
writer regenerated from the editor, and the round-seven ledes carried tallies from nowhere.
It now loads the same events the pipeline writers get.

**Article titles out of the writers' input, again.** The emerging-theme `sample_articles`
were forecast-time headlines; "Vought will reportedly be given veto power over all NIH
grants" (21 Sep) became a recommendation's present tense three weeks after the plan was
dropped. Themes are label and size only now.

**Four more deterministic checks in the narrative preflight.** Status counts in prose
("one holding, four too early") against the ledger tally; "no events" / "left no mark"
claims against the named scenario's counts (direction-aware: "no countering events" is only
wrong when there are some); "N points" against the article-share deltas and nothing else;
and every key signal must name an event from its scenario (or the topic) or start with
"Watch:". Judge `metric` findings block again, since the points check now owns the case
that made them advisory.

**Judge and repair prompts.** Event identity, "coverage is not behaviour" (an article-share
delta never shows investors pricing or analysts re-rating), "an enabling step is not the
outcome" (a review launched, a bond put on a 2028 ballot, an award), and a repair rule for
key signals.

**Hand-set links survive.** A scenario link with `"locked": true` is kept by the link judge.
The NIH abandonment event had lost its counter-link in the merge.

**Deck.** The briefing synthesis slide fits whole sentences at 9.5pt (tensions up to 300
characters, lede and view up to 1,050 together) and puts the full text in the notes instead
of shrinking to 8.5pt (and does not split a sentence at "U.S."). The Key Insights evidence count shows from one scenario, not two. The
methodology slide states the status thresholds (basis ≥60% high, ≤40% low) and the two
cutoffs (article-share assessment date; event window to export).

**Rows corrected by hand on wileytest** (`edited_by` says why): Informa / Taylor & Francis is
one record, 6 Oct, "announced plans to separate and launched an options review", outcome due
March 2027 (three duplicates merged, one of which said "separated to become independent");
the 23 Sep abandonment of the NIH veto order counters Political Centralization; planqc's
award is the Made in Europe Award 2026 of 16 Sep, out of window and unlinked (the article
summary had read "home and small business use" into a headline pun).

**Run scripts from the tenant tree.** Deck overlays live in `data/wiley_horizons` relative to
the working directory. A pipeline script started in the bugfixing tree against the wileytest
database used bugfixing's overlays, where Open Science has no display name, so that topic
dropped out of the narrative review and the regenerations.

## 2026-10-16 (late) — Wiley Q4 bundle after the round-four review

The fourth independent review found the narrative still out of step with the ledger in three
ways: a synthesis naming "supporting articles" the evidence slides never show, sweeping status
claims ("all five scenarios too early") that two ledgers contradicted, and event-to-scenario
links that accepted adjacent evidence (a novel-drug deal under a biosimilar scenario, an
error-correction milestone as a practical application). Commits f2166eda through 79eaf5b3,
live on bugfixing, wileytest and wiley.

**Writers and judge read events only.** The per-scenario `top_supports` / `top_contras` article
titles are no longer in the writers' input and the narrative judge's ledger, so a lede cannot
name "two supporting articles" that differ from its slide's two events.

**Wider review coverage.** The executive decision framework and every scenario's key signals and
strategic imperative (the text on the strategic-domain and scenario slides) are now review
segments, written back to `forecast_scenario_verdicts.synthesis` on repair.

**Two more deterministic checks.** A sweep over a topic's scenarios ("all five", "none of the")
must match every scenario's ledger status, or it is an error the judge cannot miss. A judge
error about a sentence that restates a ledger event almost word for word ("2,800 viruses" vs
"over 2,800 viruses") is wording, demoted in both the narrative review and the bundle reviewer.

**Links: Jev proposes, the judge decides.** Jev answers relevance only at 0.6; a second judge
(gpt-5.4, `wiley_link_judge_agent`) keeps or drops each proposed link with a one-line rationale
stored on the link, applying the rules about adjacent sectors, enabling milestones, single
instances and public funding. On Q4 it dropped 214 of Jev's proposals and kept 69. A first
attempt with those rules inside Jev's question left Quantum Advantage with no links at all;
that nuance belongs with the judge that reads the whole claim.

**Letter gate, again.** Titles carrying a banned word are quoted in three forms: the full title,
the shortest prefix that holds the word ("Credibility Crisis"), and any Title Case run of three
or more words (last quarter's tail risk, restated by the installment letter), case-insensitive.
The humanizer, the grounding check and the golden gate rewrite the letter after its gate; the
pipeline now re-quotes after them and keeps the gated letter if a rewrite reintroduces a word.

**Bundle reviewer sees the judged events.** Its per-topic data was built without events, so
every scenario read "Too early" and the reviewer called every correct lede an error.

**The loader that fed the writers (e882cc4d).** The pipeline's own event loader trimmed every
event to actor, action, subject and date, dropping the judged scenario links, so the writers
and the bundle reviewer saw every scenario as "Too early" while the exports, which use the
full rows, showed "Holding". That is why the writers kept producing "all five scenarios too
early" and the narrative review spent its repair rounds undoing it. The loader now returns the
full collapsed rows and the agents receive a trimmed copy with the links.

**Letter regeneration from the editor (28aa8d10, 7fb455e6).** The single-stage path had no
length or severity gate, and the humanizer and grounding check shortened a 420-word letter to
387 after the gate; both paths now gate, retry and keep the gated letter when a rewrite
breaks it. Grammar-only and self-approving reviewer findings are advisory.

**Extractor.** A retrospective account of earlier developments is `article`-dated, not
`stated`; the deck says "reported on" for those rows. A date later than the article is an
effective date (a licence "from April 2027"), so the article date stands in. The key-insights slide counts scenarios
without judged events, the same count the evidence slides show. Topic dividers label the
tracker date "Article-share assessment" next to the evidence window.

