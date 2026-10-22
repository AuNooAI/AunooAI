# Brand Watcher agents now read app-store reviews and competitor coverage
_2026-10-22 · Brand Watcher observer agents and social collection on dedicated Brand Watcher sites (Oviva, wbm), plus Sunstar's social monitoring_

## What shipped

- An adverse-media agent on a dedicated Brand Watcher site now reads a brand's app-store reviews and official sources, not only its press and social posts.
- A competitor-monitoring agent that lists competitors in its "Entities to Monitor" box now reads every competitor's coverage instead of the home brand's own.
- Google Play and App Store reviews always count as being about the brand. The relevance check no longer scores "easy to navigate" as off-brand and hides it.
- Sunstar's social search on X, Bluesky, Reddit, Instagram and TikTok now uses product terms such as "Sunstar GUM" and "Ora2" rather than the bare company name, and the collectors drop posts that do not contain every word of the term.
- Sunstar's adverse-media agent looks back seven days instead of two.

## Why it matters

**Oviva's daily alert emails had been empty since 14 October, and the reason was invisible from the email.** The agent ran on time every morning and judged what it was given: Oviva's own blog posts, Oviva's own Instagram posts, and tweets from a gamer who uses the handle OVIVA. Nothing adverse was in that pile, so the model was right every day. The reviews that mattered were stored under a second topic the agent never opened. A one-star Google Play review from 16 October, from a patient whose prescribed medication became unavailable, waited there for six days. The analyst reading the alerts had no way to know anything was missing.

**Now the agent reads both of a brand's topics.** On its first run after the fix it raised the 16 October review as a high-severity alert, then an App Store review calling the company "an absolute disgrace" once the review scores were repaired. Oviva's competitor agent, which had not raised an alert since 11 September, raised fourteen on its first run: the HelloBetter data breach, Numan and Juniper cutting Mounjaro prices through referral codes, a hedge fund cutting its WeightWatchers stake. This is the difference between a daily email that says nothing and one that says what a competitor did yesterday.

**App-store reviews were being hidden everywhere, not just from the agents.** The system asks every social post "is this about the brand?" and drops posts below a threshold. Applied to reviews of the brand's own app, that question made no sense: 194 of 211 Oviva Google Play reviews scored as not about Oviva. Reviews now keep full relevance, so the Social tab, the Voices panel and the agents all see them.

**Sunstar's social feed was mostly other Sunstars.** The company name belongs to a Philippine newspaper, a Mega Man villain, a stationery maker and a photography term. Over sixty days the bare term kept 3 of 245 X posts. The search now runs on product terms, and the collectors drop any post missing a word of the term before it costs an evaluation. On the first run Bluesky went from two kept posts in sixty days to seventy in one pass, nearly all Sunstar launches and real Ora2 customers.

## Release notes (copy-ready)

- Adverse-media and competitor agents on dedicated Brand Watcher sites now read app-store reviews, LinkedIn posts and official sources alongside press and social.
- Competitor agents read every listed competitor's coverage when the "Entities to Monitor" field is filled.
- Google Play and App Store reviews are always treated as on-brand.
- Social searches for Sunstar use product terms, and posts that do not contain the full term are dropped at collection.

## Demo / walkthrough

Oviva, Brand Watcher, Alerts: the entries dated 22 October from "Adverse Media Monitor — Oviva" and "Competitor Monitoring". The adverse alerts link to the Google Play and App Store reviews. Brand Watcher, Social, filtered to Google Play or App Store, now lists the reviews that were hidden before.

Sunstar, Brand Watcher, Social: posts collected since 22 October 19:00 come from the narrowed terms. The "Sunstar - Social" keyword group under Gather holds the six terms.

## Positioning notes

Adverse-media screening is the Brand Watcher story. An agent that misses a one-star review about an unavailable prescription for a week undercuts it, and no competitor comparison matters until the agent reads its own data. This closes that gap. Nothing new to claim externally beyond "reviews are in scope".

## Limits and what's next

- The topic fix applies to dedicated Brand Watcher sites. On sites that run Brand Watcher alongside other modules, a brand agent still reads only the "Brand Monitoring" topic. Those sites have no app reviews today, so nothing is lost yet; the same pairing should go into that branch before any of them collects reviews.
- Oviva is the only site collecting app-store reviews. Sunstar's apps are toothbrush companions, and we chose not to add them.
- English X posts about Sunstar oral care are close to zero on either term set. The Japanese terms carry X for Sunstar, and they are unchanged.
- Sunstar's Instagram and TikTok searches on the new terms have not run yet, because the daily credit allowance was spent before the first pass. The first measurement comes on 23 October.
- Bluesky's search is loose, and the new gate drops about a quarter of what it returns. The remainder that contains both words but is still off-topic goes to the relevance check as before.
- Resend reported the team's daily email quota at its limit. The alert emails in this session went through. The journals on this host account for 29 of the 100 sends, so the rest must be found in the Resend dashboard.
