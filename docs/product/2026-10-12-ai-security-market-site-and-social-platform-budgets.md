# A site for the AI security market, and a budget for the social platforms that cost real money
_2026-10-12 · aisecurity.aunoo.ai (new site) · social collection on every site that uses Xpoz_

**Audience note.** The new site is our own market watch, not a customer deliverable yet, and the
budget is an operator control. Nothing here changes what a customer sees on their site. This note is
for the team, not for sending out.

## What shipped
- A new site, aisecurity.aunoo.ai, that follows the companies securing AI applications and AI
  agents: AI and LLM gateways, prompt-injection and runtime protection, guardrails, red teaming, and
  agent governance and identity. It has news, social, brand monitoring and a market watcher with 53
  vendors on day one.
- A daily spending allowance for Instagram and TikTok on each site that collects from them. X and
  Reddit are cheap and stay unlimited.
- A fix to the job that refreshes like and comment counts on stored posts, so it respects the same
  platform setting the collector does.

## Why it matters
**We can now watch the AI security market the way we watch AI in the SOC.** The registry holds 39
startups, 9 large vendors tracked by product name (Prisma AIRS, Cisco AI Defense, Lakera and the
rest), and 5 companies marked as acquired so the counts stay honest. On its first evening the site
collected 21,851 articles and approved 7,222 of them, and the top-scored ones were exactly on topic:
the Bifrost gateway vulnerability, MCP prompt-injection coverage, new papers on indirect prompt
injection. Forty-six vendors already have a headcount from LinkedIn. The maturity map fills in after
the second weekly reading.

**Social collection was quietly expensive, and the money was going to the wrong place.** Our Xpoz
plan includes 120,000 credits a month. We used all of it in nine days. Xpoz charges 2 credits for a
search on X or Reddit but 12 for Instagram, and for Instagram it charges 12 for every single post
we look up afterwards. A background job that re-checks likes on posts we already have was spending
more on Instagram than every search on every site combined, about 7,700 credits a day, to update
numbers almost nobody reads. Operators now see where the credits go, by site and platform, from one
command.

**Each site now pays for its own Instagram and TikTok, and only if it needs them.** Most of our
clients today do not. The five sites that currently collect from those platforms keep doing so,
inside a daily allowance of 300 Instagram credits and 100 TikTok credits each. A consumer-brand
client that needs more gets two lines in its settings and that is the whole setup. Searches come
first: the like-count refresh only spends while more than half of the day's allowance is still free.
If the budget file is ever unreadable, calls go through, so the budget can only save money, never
stop collection.

## Release notes (internal only)
- New site aisecurity.aunoo.ai: AI security market with 53 vendors, news and social collection,
  brand monitoring and the market watcher.
- Instagram and TikTok collection is capped per site per day; X and Reddit are not capped.
- The engagement refresh job now follows the site's platform setting.
- The shared Xpoz key had been paused by our own quota check since 10 October even though it still
  worked; the pause was cleared on 11 October.

## Demo / walkthrough
Log in at aisecurity.aunoo.ai as admin (credentials with Oliver). Explore shows the News Feed for
the topic "Market Monitoring AI Security". The Market Monitor tab lists the AI Security market, its
vendors with logos and colours, and the maturity map, which stays unrated until the second weekly
headcount reading. Brand Watcher shows each vendor as a brand once the first full classification
run has been made.

Today's social spend by site and platform:

```
cd /home/orochford/tenants/bugfixing.aunoo.ai && .venv/bin/python -m app.services.xpoz_budget
```

## Positioning notes
The AI security market is the second market built on the same machinery as AI in the SOC
(aisocnews.com). It is private for now. Whether it becomes a public page like aisocnews.com is an
open decision; the registry, scope and collection are ready for it.

## Limits and what's next
- **Instagram like-count refresh is effectively off at the current allowance.** The refresh looks
  up posts in batches of 50, and a batch of 50 Instagram posts costs 600 credits, more than a day's
  allowance of 300. The budget refuses the batch, which is correct, but it means Instagram engagement
  numbers stay as they were when the post was found. The follow-on is to refresh Instagram in small
  batches so some of the allowance can go to it.
- Two small spenders are not under the budget: profile lookups for Top Voices and the saas
  story-reach sweeps. Both use X and Reddit only, at 2 credits a call.
- The quota ledger still assumes a calendar month for Xpoz, whose plan renews on the 6th. A future
  "limit exceeded" answer in the last days of a month would pause the key through the renewal.
- On aisecurity: nexos.ai is not in the registry because no LinkedIn page could be verified; three
  vendors lack a logo or colour (Cisco, Lumeus.ai, Airia); per-vendor timelines are off until the
  registry settles; the Brand Watcher news view needs one full classification run.
- On a market site the Brand Watcher perception table is mostly blank at the default window, because it deliberately leaves out a vendor's own posts and pages and counts only what others say. Over 90 days most vendors have a few dozen outside items; over 7 days almost none. A longer default window for market sites is the obvious follow-on.
