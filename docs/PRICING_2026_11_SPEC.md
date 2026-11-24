# Pricing 2026-11: feed per user, Advisory by the quarter, card checkout with a trial

_Draft 1, 10 Nov 2026, from Oliver's decisions on the pasted proposal. **Built and live the same evening**
(see `docs/changes.md`, 2026-11-10, "Pricing 2026-11 built" and "Design rollout"): Stripe prices created and the
old feed prices retired; migration 024 applied; checkout with seats and the trial; per-seat keys on the three market
sites; the calls ledger in the admin; the pricing pages and llms.txt on the four sites. Verified by four live
Checkout sessions (expired afterwards), a $0-due-today feed trial, and a seat test on the Exposure Management feed.
Open: `CF_ADVISORY_BOOKING_URL` once the 45-minute booking page exists; bugfixing's restart for the pricing code was
queued at its next ingest boundary._

## Decisions (Oliver, 10 Nov 2026)

| Item | Decision |
|---|---|
| Where the feed is sold | On all four sites: aisocnews.com, securingainews.com, exposuremanagementnews.com and cyberfuturists.com |
| Advisory minimum term | Billed by the quarter: $2,100 every three months, or $7,200 a year |
| Extra user | $99 a month, $950 a year |
| Users included in Advisory | Two. "We want them to book Advisory." |
| Unused calls | Carry over one month, then lapse |
| Monthly to annual switch | Suggested below |
| Invoicing entity | Aunoo AI Ltd |
| "Aunoo for Agents" card on the pricing page | Keep (10 Nov, 21:00); replaced later that evening by a card linking the other two market sites (Oliver, 22:30) |
| Analyst firms in copy | None named (10 Nov rule) |
| Calls | Counted monthly: two 45-minute calls each month |
| Alerts | None. Already removed from the live copy on 10 Nov |

Suggested, open to change: **switching to annual within the first three months credits every monthly payment
made so far; after three months the annual plan starts fresh.** It matches the three-month Advisory term, it is
one coupon or customer-balance credit in Stripe, and it needs no code.

VAT (Oliver, 10 Nov): Aunoo AI Ltd is not VAT-registered, below the threshold. So no Stripe Tax on checkout,
prices as shown, invoices with no VAT line. The UK threshold is £90,000 of taxable turnover in any twelve months;
if feed and Advisory sales approach it, registration and Stripe Tax become a change to this spec.

Still needed from Oliver: a 45-minute booking page in the calendar, used only for Advisory subscribers' two
monthly calls. Single calls keep today's 30 and 60-minute pages.

## Prices

All in US dollars. Annual is 20% off twelve months on the feed and the extra user, as today.

| Plan | Monthly | Quarterly | Annual | Includes |
|---|---|---|---|---|
| MCP feed | $279 | | $2,680 | One user. The market's dataset through the MCP server. 7-day free trial, card taken at sign-up. |
| Extra user | $99 | $297 | $950 | One more named user at the same company, either plan. Priced per interval because Stripe needs every item of a subscription on one interval. |
| Advisory | | $2,100 | $7,200 | Two users on the feed and two 45-minute analyst calls a month. |
| 30-minute call | $250 once | | | One question about one vendor. |
| 60-minute call | $400 once | | | A question that spans the market. |

Today: feed $139 / $1,334 (it was $279 until 8 Oct 2026), Advisory $700 / $7,200, calls $400 / $700. Nobody pays
for the feed today (`market_subscriptions` is empty; Cyberfuturists `feed_subscriptions` holds only the three
vendor-intelligence accounts), and Advisory clients are invoiced by hand, so there is no migration.

## Where things run

One checkout, four shop windows. Oliver chose on 4 Nov 2026 that Cyberfuturists runs checkout and billing for
every feed (one Stripe account, `api/billing.py`, `scripts/stripe_setup.py`, the `feed_plans` and
`feed_subscriptions` tables) and that each market site issues its own keys through the signed
`markets/{id}/feed-provision` endpoint. That stays. "Sold on all four sites" means each market site's pricing page
carries the plans and its buttons open the Cyberfuturists checkout for that site's feed; cyberfuturists.com/feeds
lists all three feeds. The market sites' own card checkout (`market_subscription.PLANS`, `STRIPE_PRICE_SUB_MCP`)
is retired, not maintained twice.

Single calls stay where they are: paid on each market site's Advisory page through its own Stripe prices
(`STRIPE_PRICE_INQUIRY_30/60`), as today.

## Build

### 1. Stripe prices (Cyberfuturists `scripts/stripe_setup.py`, `feed_plans`)
Per feed, lookup keys as now (`cf-<slug>-<plan>-<interval>`): feed month $279 and year $2,680; advisory quarter
$2,100 (`recurring.interval = month, interval_count = 3`) and year $7,200; extra user month $99 and year $950.
`feed_plans` gains `billing_interval` value `quarter` (migration) and a `seat` plan row, so the admin Feeds tab
and `/feeds` list them. The two feed prices carry the trial: `subscription_data.trial_period_days = 7` and
`payment_method_collection = always` on the Checkout session, so the card is taken at sign-up.

### 2. Seats (Cyberfuturists `api/billing.py`, the market sites' `market_feed_provision.py`)
Checkout gets a second line item, the extra-user price with `adjustable_quantity` (0 to 20). Advisory includes
two seats, so its Checkout starts the seat line at 0 and the subscription record carries `seats = 2 + quantity`.
`feed_subscriptions` gains `seats` (migration). The provision endpoint's `activate` and a new `set_seats` take a
seat count and return that many keys; the welcome mail lists them, one per named user. A Stripe
`customer.subscription.updated` with a changed quantity calls `set_seats`; keys past the new count are revoked.
On the market sites the keys are rows of `market_subscriptions` as now, one per seat, tagged with the
Cyberfuturists subscription id (`stripe_session_id = 'cf:<uuid>'`) and a seat number.

### 3. Advisory by the quarter
A quarterly Stripe price is an ordinary subscription with a three-month interval; nothing else enforces the term.
Advisory activates the feed with two seats and mails the 45-minute booking link.

### 4. Calls ledger (Cyberfuturists, admin only)
Table `advisory_calls (subscription_id, month, used, carried)`; the admin Subscriptions sheet shows calls used
this month and the carry-over, and has a "Log a call" button. Rule: each month grants 2; unused ones carry
into the next month only. Stripe cannot track this; it is a hand-kept ledger, as Oliver logs the calls.

### 5. Copy, on the four sites
Pricing page (`market_subscription.build_pricing_page` on the three market sites; `/feeds` on Cyberfuturists):
the heading and intro, the two cards, the single-call block and the five questions from the proposal, with these
changes: no analyst firm named; no alerts; Advisory "includes the MCP feed for two users"; "Two 45-minute calls a
month with our analysts"; the feed line "updated daily, checked weekly by our analysts"; the "Aunoo for Agents"
card is replaced by a card linking the other two market sites. The feed card beside the Top 40 and the v2 strip: "from $279 a month". `llms.txt` on each site:
the new prices. Advisory page: calls $250 and $400 (`market_inquiry.OPTIONS` and the two Stripe prices on each
site). The "Ask for access" form becomes a short "Company licence or invoice" form.

### 6. Switching to annual
By hand: a customer-balance credit in Stripe for the monthly payments made in the first three months. Written
into the Questions block on the pricing page.

## Verification
- `stripe_setup.py --dry-run` lists the twelve prices per feed before `--apply`.
- A $0 promo checkout on cyberfuturists.com for each feed: the webhook provisions the right number of keys on
  the right site, the mail lists them, the keys answer on that site's MCP endpoint and not on the others.
- Seat change in the Stripe dashboard: keys added or revoked within one webhook.
- Advisory quarterly checkout: two keys, the booking link mailed, the calls ledger shows 2 for the month.
- The four pricing pages, three Advisory pages and four `llms.txt` files grep clean for "$139", "Gartner",
  "IDC", "alert" and "60 minute".

## Effort (AI doing the work)
Prices and plans 1 h; seats end to end on four codebases 3 h; quarterly Advisory and the calls ledger 2 h;
copy on four sites 1 h; tests and the live replay 1 h. About 8 h, plus Oliver's own steps: the 45-minute booking
page, and the Stripe secrets on the three market sites that auto mode could not write.

## Rollout of the Cyber Futurists design to securingainews.com and exposuremanagementnews.com

Oliver (10 Nov): "we also need to update the two other news sites to the new UI at the same time". The design is
per market (`bw_markets.config.design = "cf"`), so the rollout is the code plus one flag per market: aisecurity
market 1 (Securing AI), ctem markets 1 (European Exposure Management Market) and 2 (Exposure Management Market).

**Code to carry over** (all in the bugfixing tree, uncommitted): `app/services/market_cf.py`,
`market_cf_assets/`, `scrape_errors.py`, `deploy/aisocnews-design/`, and the edits to `market_report_html.py`
(`cf_design`, `_build_cf`, `_front_extras`, `_sorted_section`, `guide_urls`, `rfp_url`, the About owner text),
`market_foresight.py`, `market_inquiry.py`, `market_vendor_page.py`, `market_chart.py` (`week_frozen`),
`market_monitor_routes.py` (the build cap) and the review fixes. Drift against canonical HEAD, measured 10 Nov:
ctem is close (`market_report_html.py` 24 lines, `market_chart.py` 16, `market_subscription.py` 8, the rest 0),
so it takes straight copies after a three-way check of those three files; aisecurity lags (`market_report_html.py`
223 lines, `market_monitor_routes.py` 63), so it takes the patch-and-verify route: apply the same diff, render
each page offline with the flag forced in memory, compare with aisocnews.

**What differs per site**
- Market colour: the front page's bars, sparkline gradient and chip tones use the AI SOC indigo (`chip-soc`).
  Mariam's tokens give Securing AI green (`chip-aisec`) and Exposure Management blue (`chip-ctem`). One mapping,
  `config.design_tone` on the market (default `soc`), read by `market_cf` for the bar fill, the sparkline gradient
  and the section-nav accent; ~30 min.
- ctem has two markets with the Global / Europe switch: `_scope_tabs` already renders `market_switch`, to be
  checked on a render of each.
- The Cyberfuturists brand line and investor network: `market_brand.is_cyberfuturists()` and
  `CF_INVESTOR_NETWORK` are set on both sites (Securing AI; Exposure Management for both ctem markets).
- The hosts are already in `market_cf.SITE_HOSTS`, so their own links stay in the same tab.
- No nginx change: the design's CSS and icons are inline.

**Order:** the design rollout goes first on each site, then the pricing copy, so the sites change look once. Each
site needs one quiet restart (the pending Gartner-wording and alert-removal edits ride along). Flag on, cache not
purged (90 s is enough), the same ten-page check as aisocnews.

**Effort (AI):** ctem ~1 h, aisecurity ~2 h, the market-colour mapping 30 min, renders and checks 30 min: about
4 h on top of the pricing build's 8 h.
