# Wrong headcount figures and duplicate rows removed from the Hiring section

_27 November 2026 · the Hiring section on securingainews.com, aisocnews.com and exposuremanagementnews.com_

## What shipped

- A staff count from LinkedIn that cannot be right is no longer published as a headcount change.
- Each vendor appears once in the list of headcount changes.
- The Advisory/Projects PDF shows the current feed price, $279 a month per user.

## Why it matters

**Wrong headcounts.** A colleague checking Securing AI found Cisco listed as growing 307,500% and Palo
Alto Networks 2,407,700%. The cause was one bad reading: on 17 November our LinkedIn data provider
returned 31 staff for Cisco and 1 for Palo Alto Networks. A week later the real numbers were back, and
the page reported the difference as growth. A reader who sees a figure like that has reason to doubt
every other number on the page.

The sites now compare each new count with the last one we accepted for the same company:

- A count under a tenth of the previous one is set aside.
- For a company of 1,000 staff or more, a move of more than 30% in a single reading is set aside too.
- A set-aside count is accepted if the next reading agrees with it.

The second rule came from SentinelOne, which read 2,997 staff for five weeks and then 4,612 and 5,059 on
consecutive days. Securing AI showed that as 53.9% growth. Across everything we have stored, the rule
would have set aside 6 of about 346 readings of large companies.

**Duplicate rows.** The same section listed Promptfoo, Oasis Security and Portkey twice and Enkrypt AI
three times, and its heading counted 13 vendors where there were 8. Two parts of the site each produced
a row for the same reading. The list now keeps one row per vendor, the latest.

**Price in the sales document.** The PDF still showed $139 a month, the price before 10 November. A
buyer comparing it with the site would have seen two prices.

## Release notes (copy-ready)

Internal only. These are fixes, and public posts list what is new for readers.

- Headcount changes on the market sites no longer include readings where LinkedIn returned an
  impossible staff count.
- The Hiring section lists each vendor once.

## Demo / walkthrough

1. Open securingainews.com and choose Hiring, then "All".
2. The headcount block reads "7 vendors whose LinkedIn headcount moved 10% or more".
3. Each vendor is listed once. Cisco, Palo Alto Networks and SentinelOne are not in the list.

## Positioning notes

None. This restores numbers a reader could already expect to be right.

## Limits and what's next

- **LinkedIn collection is down.** Our data provider has refused every request since the evening of
  26 November with "Customer is not active". No vendor posts, job listings or headcounts are arriving on
  any of the three sites until the account is reactivated. This needs Oliver.
- **The new rules have not run on a live reading yet**, for the same reason. They pass their tests and
  were checked against stored history.
- **A large jump comes back if it repeats.** If next week's SentinelOne reading agrees with this week's,
  the site will accept it and show the change. The two readings so far are within 10% of each other, so
  this is likely. Treating a confirmed shift as a new starting point, not as growth, would need a
  further change.
- **We do not know whether LinkedIn or the provider is at fault.** We store the provider's number as it
  arrives and keep no raw records. Several large companies shifted on the same days (14 October down,
  24 and 25 November up), which suggests the count's definition changes at the source.
- **Tiny companies still produce large percentages.** Promptfoo shows "3 to 1, -66.7%". The numbers are
  what LinkedIn reports, but a percentage on three people says little.
- **An older SentinelOne event is still stored on the AI SOC site** ("headcount shrank from 3,642 to
  2,997", 14 October). It has the same cause and is outside the 30 days the page shows.
- **The PDF's feed card still says "For you and your team"** under a per-user price.
- **The "Top 40 Movers" chart keeps its name** with 39 vendors. The name was fixed at 40 on 27 October.
