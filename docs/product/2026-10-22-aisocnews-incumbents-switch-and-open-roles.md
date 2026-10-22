# Large incumbents on aisocnews.com, behind a switch
_22 October 2026 · aisocnews.com and aisecwire.com: Market Maturity Map, weekly Top 40, open roles, Most active vendors, reader counts_

## What shipped

- Readers can now see the large incumbents, such as CrowdStrike, Palo Alto Networks, Splunk and Torq, on the Market Maturity Map and the weekly Top 40. The incumbents stay hidden until the reader switches them on.
- The map colours each vendor by type: AI SOC, AI MDR or large incumbent.
- Open-role counts now come from each company's careers site, so large companies show their full totals.
- "Most active vendors" is full again after a supplier outage on 21 October.
- aisecwire.com has the same incumbents switch, with its 9 incumbents.
- We now count real readers of aisocnews.com and aisecwire.com, for sponsors.

## Why it matters

**Incumbents behind a switch.** Before today, the site ranked start-ups only, so a buyer comparing AI SOC options could not see where CrowdStrike or Google SecOps stand. Mixing them in by default would let a few very large companies push the start-ups down every list. Now the start-up view stays the default, and one switch above the map and the Top 40 adds the 19 incumbents. The switch reads "Start-ups only" and "Including incumbents (19)". On the Top 40, incumbent rows are labelled "Large incumbent". Switching incumbents on never moves the start-ups relative to each other: each start-up keeps the same score, and the incumbents slot in between them. With incumbents on, Google SecOps ranks 10th, Palo Alto Networks 20th and CrowdStrike 26th.

**Colours by type.** A buyer can now tell at a glance which vendors sell AI-run detection and response as a service (AI MDR, 9 vendors) and which sell AI SOC software.

**Open roles.** LinkedIn shows at most 20 jobs per company, so CrowdStrike, Microsoft and Palo Alto all appeared to be barely hiring. We now read each company's own careers site. CrowdStrike, for example, shows 365 open roles. Start-ups that list jobs only on their own website are counted too, and 44 of 100 start-ups now show open roles, up from 25.

**aisecwire.com.** The AI security site now has the same switch. Its 9 incumbents include Palo Alto Networks, CrowdStrike, Zscaler and Cisco. With incumbents on, Kong, Palo Alto Networks and SentinelOne lead its Top 40, and the start-ups keep their order below them.

**Reader counts for sponsors.** Sponsors ask how many people read the site. Our server logs could not answer that, because crawlers and scanners load the page too. The site now counts a reader only once the page is on screen and the person has moved the mouse, typed or touched the screen. It also counts engaged reads (20 seconds, or half the page scrolled), clicks through to vendor and sponsor sites, and read time. The Readers tab leads with visitors read from the server log, the same count as the Monday visitor email, so it has history from 9 October: aisocnews.com had 1,188 visitors in that time, and aisecwire.com 500 since 12 October. The page script adds confirmed readers, engaged reads and clicks through to vendor and sponsor sites. It sets no cookies and stores no IP addresses. The tab has a CSV of daily figures to send a sponsor.

**Most active vendors.** On 21 October the login key for our LinkedIn data supplier expired. Every vendor's LinkedIn reading failed, and the ranking emptied down to a single vendor. We replaced the key and re-read every vendor, and 118 of 119 vendors are ranked again.

## Release notes (copy-ready)

- New: a switch on the Market Maturity Map and the weekly Top 40 adds the large incumbents. Start-ups only is the default.
- New: map dots are coloured by type: AI SOC, AI MDR and large incumbent.
- Improved: open roles now come from each company's careers site, so large companies show their full totals.
- Fixed: Trellix and Elastic were matched to the wrong companies on LinkedIn and Crunchbase. Their figures now come from the right companies.
- Fixed: "Most active vendors" showed only one vendor after a data-supplier outage. It is complete again.
- New on aisecwire.com: the same switch adds the large incumbents to the map and the weekly Top 40.
- New (internal): a Readers tab counts people reading the public site, without cookies, for sponsor reporting.

## Demo / walkthrough

1. Open aisocnews.com and scroll to the weekly Top 40. It shows start-ups only.
2. Click "Including incumbents". The chart re-ranks with incumbents included and marks each one "Large incumbent".
3. Open the Market Maturity Map and use the same switch. Grey dots are incumbents, teal dots are AI SOC and purple dots are AI MDR.
4. On aisecwire.com, the same switch sits above the Top 40 and the map.
5. Signed in, open the market monitor for AI in the SOC and choose the Readers tab. Pick a period and use "Daily figures (CSV)" for a sponsor.

## Positioning notes

Analyst coverage of this market usually splits the start-ups from the platform vendors. The switch lets one page answer both questions, and the reader stays in control of which view they see. Counting roles from each company's careers site shows hiring at its true size. LinkedIn caps every company's list at 20 jobs, so any figure taken from LinkedIn alone would undercount the large vendors.

## Limits and what's next

- The incumbents Top 40 started on 12 October, so its "Last week" column is blank until the week of 19 October is frozen. Start-ups show their full trend line. Incumbents' trend lines start on 12 October, because we cannot recalculate the map for a past date.
- The incumbents chart's week of 12 October combines start-up scores from 18 October with incumbent readings from 22 October. That was the first day we held readings for the incumbents. From the week of 19 October, both come from the same day.
- 56 start-ups still show no open roles. Some list jobs only on LinkedIn, and some use careers pages that only load in a browser, such as FlintX, Legion and Nua.
- An expired supplier key emptied a public ranking, and nothing alerted us. We have not built that alert yet.
- Reader counting started on 22 October, so there is no history before that. Readers who block scripts are not counted, so the figures are a floor.
- Reader counting started on 22 October on both sites. Most traffic to the front page so far is scanners and link previews, which are rightly not counted.
- aisecwire.com's incumbents Top 40 has two weeks of history, so its trend lines are short.
