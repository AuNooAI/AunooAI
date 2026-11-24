# Market pages now report incidents, check press stories, and count hiring honestly
_7 October 2026 · Market Monitor pages on every site that has one: Oviva, abm, Panaya, Sunstar and aisocnews.com_

## What shipped
- Data breaches, outages, lawsuits, regulator action and recalls now appear as developments, marked "Incident".
- News stories that only the press reported now appear on the page.
- Every press story is checked a second time before it can lead the page.
- Customer market pages carry the customer's own look, with no aisocnews branding or empty Analysis section.
- Private market pages show RSS and AI feed links that work in a feed reader.
- Hiring figures leave out the large incumbents and count each job once.
- Clinical jobs get their own group in the hiring breakdown.
- Several sentences on the page that were wrong now read correctly.
- Vendor websites that block our reader are now read another way, so their blog and news posts come in.
- An advertising campaign no longer counts as a product launch.
- Social figures no longer count news articles as social posts.
- Customer market pages carry the Aunoo name throughout; aisocnews.com keeps its own.
- Panaya's market page now reads trade press, so press-only stories and outside confirmation of vendor announcements appear there.
- Sunstar's oral care market now collects the vendors' news it was missing.

## Why it matters

**Incidents.** Before, a market page could only show launches, funding, customers, partnerships, acquisitions and hires. HelloBetter's data breach, covered by heise and other German press, never appeared on Oviva's page. Now it heads the "Market moves" section, marked as reported by multiple independent sources. Analysts tracking a competitor see the bad news as well as the announcements.

**Press-only stories.** Before, a story reported by the press but never announced by the vendor was silently dropped. That hid HelloBetter's breach and a Noom story in Adweek. Now these appear under the publisher's own headline.

**A second check on press stories.** Before, the first AI reading of a press article went straight to the page. Oviva's top story became Noom's new ad campaign, filed as a "product launch". Now a second model checks each press story's type. A story it does not clearly agree with can still be listed, but cannot lead the page. Readers get a top story they can trust.

**The customer's own page.** Oviva's page carried aisocnews's byline, its About page and an empty Analysis section. Those are gone. The page now reads as Oviva's market monitor.

**Feeds on private markets.** Before, the RSS and AI feed links only appeared on public markets. A customer could not subscribe to their own private market. Now signed-in viewers get feed links that work in a feed reader for a year.

**Honest hiring numbers.** Three things inflated or blurred the hiring panel:
- LinkedIn lists one job once per city, so Noom's open roles counted some jobs three times.
- Large companies such as WeightWatchers, Leidos and Torq sat in the top five, with hiring at a scale the specialists cannot match.
- Oviva's clinical roles all showed as "other".

Each job now counts once, the large incumbents are listed separately, and Oviva's breakdown reads "clinical 36" of 40 roles. On aisocnews the 30-day count went from 224 to 157, which is the specialists' real hiring.

**Correct sentences.** The acquisitions highlight on aisocnews read "Leidos acquired Leidos". It now reads "Leidos acquired Analogic". Smaller slips such as "1 vendors" and a summary printed twice are also fixed.

**Sites that block us.** Some vendor websites refuse our reader outright. HelloBetter, Voy, Juniper and BlinkOps all did. Their own blogs and news posts never reached the page. Now we read those sites through an outside fetching service, and only when a site refuses us. HelloBetter's blog feed is now collected on Oviva, and BlinkOps's blog feed on aisocnews works again after stopping in July.

**Ad campaigns.** Noom's new ad campaign, covered by Adweek, was listed as a product launch. A campaign is marketing, not a product. It no longer counts as a development.

**Social figures.** Some social figures counted news articles as social posts. On aisocnews, 34 of 223 "social mentions" in the last 30 days were really news articles. They are now counted as news.

**One name per site.** The market pages were written for aisocnews.com, which the Cyberfuturists publish. Customer sites carried that byline and an About page with the Cyberfuturists' legal details. Now each site has a setting, and Oviva, abm, Panaya and Sunstar show the Aunoo name with no About page. aisocnews.com is unchanged.

**Press on Panaya.** Panaya's page only read the vendors' own posts. It now reads trade press too. On the first run, outside articles confirmed 5 vendor announcements, and UiPath's Test Cloud launch is now marked as reported by several independent sources.

**Sunstar's missing news.** Sunstar's oral care market used phrases written for the security market, so most articles naming Colgate, Oral-B or Haleon were set aside. With oral care phrases, the news it keeps about those vendors went from 6 to 46 articles in 30 days.

## Release notes (copy-ready)
- New: incidents (data breaches, outages, lawsuits, regulator action, recalls) appear as developments on market pages.
- New: stories reported only by the press now appear, under the publisher's headline.
- New: press stories get a second check; only well-supported stories can be the top story.
- New: RSS and AI feed links on private market pages.
- Changed: hiring counts list each job once and leave out large incumbents.
- Changed: clinical jobs have their own group in the hiring breakdown.
- Fixed: customer market pages no longer show aisocnews branding or an empty Analysis section.
- Fixed: the acquisitions highlight names the right buyer and target.
- Fixed: social posts from TikTok, Instagram, YouTube and Facebook name their platform.
- New: vendor websites that block our reader are read through an outside service, so their blogs and news posts come in.
- Changed: advertising and marketing campaigns are no longer counted as product launches.
- Fixed: social mention figures no longer include news articles.
- Changed: customer market pages show the Aunoo name and no About page.
- New: Panaya's market page reads trade press.
- Fixed: Sunstar's market collects news about its vendors that a wrong phrase list had set aside.

## Demo / walkthrough
1. Open Oviva's market page: Market Monitor → Report (`/api/market-monitor/markets/1/report.html`).
2. Under "Market moves", see the HelloBetter data breach marked "Incident", with heise and stadt-bremerhaven as sources.
3. Under "Hiring", see 115 open roles, with Oviva's roles grouped as clinical. WeightWatchers is not in the top five.
4. In the top bar, use the RSS or AI feed link. It opens the feed without a login.
5. Open "Full map with names" from the Market Maturity Map. WeightWatchers is listed under "Large incumbents".

## Positioning notes
- Incident tracking answers the obvious buyer question, "would this have told me about a competitor's breach?". Before today the honest answer was no.
- The second check on press stories supports the claim that every item on the page has been checked, not just extracted.
- Feeds on private markets make the product usable in a customer's own reader or AI assistant, not only in our UI.

## Limits and what's next
- Zanadio has no LinkedIn figures. Its parent company's page was linked by mistake and has been removed, and no Zanadio page of its own could be found.
- Reading blocked sites costs money for each page read. Voy and Juniper publish no feed, so for them we read one page each (Juniper's media centre) rather than a blog.
- Sunstar's new phrases also bring in consumer posts, such as people asking which toothbrush to buy. Our checks filter most of them, but some will reach the Social section. Worth a look after a day or two.
- Panaya and Sunstar run older copies of the code, so today's fixes were patched into each by hand. New fixes will need the same care.
- A new customer site set up from our template will need its brand setting and its key for blocked sites added by hand.
- Second Nature shows 8 roles as "other" because LinkedIn itself labels them "Other".
