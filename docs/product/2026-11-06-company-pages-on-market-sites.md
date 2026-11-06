# A page for every company on our market sites
_6 November 2026 · aisocnews.com, securingainews.com, exposuremanagementnews.com, and the Cyberfuturists vendor directory_

## What shipped

- Every company we track on the three market sites now has its own public page.
- The company page shows where the company stands, its key facts and its latest news. It also lists, with real counts, what more the intelligence feed holds on that company.
- The Top 40 chart links each company to its page.
- On cyberfuturists.com, "Tracked on …" on a vendor's profile now opens that company's page on the market site. Before, it opened the front page.
- The Swimlane webinar with Oliver (12 November) is in the sponsor panel on all three market sites. The other current sponsored items now show on all three as well.

## Why it matters

**Readers who follow one company.** Before, a reader interested in Anvilogic had to piece it together from the Top 40, the maturity map and the news sections. Now one page shows:
- its place on the Market Maturity Map, for example "Executing · Growing";
- whether it is in this week's Top 40;
- its staff numbers and how they changed, open roles and last funding;
- its five latest developments, with sources.

**The intelligence feed.** The market pages are free to read, and what we sell is the data under them, delivered to the buyer's AI tools. The company page makes that concrete. It shows a summary and then says what the feed adds for *this* company. For Anvilogic that is:
- how it compares with its peers, and the 10 measures behind its map score;
- its full dated record of developments;
- its 2 open roles by title and location;
- 9 headcount readings since 27 August;
- all 208 articles and posts we hold about it.

A visitor sees exactly what they would get, then a "See plans and pricing" button.

**Cyberfuturists vendor directory.** A vendor profile used to send readers to the market site's front page, where they had to look for the company again. Now the link lands on the company.

**Search engines.** 368 company pages now exist across the three sites, linked from the Top 40, each with the company's name in the title.

## Release notes (copy-ready)

- New: a public page for every company we track on aisocnews.com, securingainews.com and exposuremanagementnews.com.
- Each page shows the company's place on the Market Maturity Map and in the Top 40, its key facts, and its latest developments with sources.
- Each page also says what the intelligence feed adds for that company: the peer comparison, the full record, open roles by title, headcount history and every article we hold.
- Company names in the Top 40 now link to their pages.
- On cyberfuturists.com, "Tracked on" opens the company's page on the market site.

## Demo / walkthrough

1. Open https://aisocnews.com/ and click any company name in the Top 40.
2. Or open https://cyberfuturists.com/vendors/anvilogic and click "Tracked on AI and Agentic SOC". It opens https://aisocnews.com/?vendor=49059.
3. On the company page, the sidebar box "More on Anvilogic in the intelligence feed" lists what a subscriber gets, then links to the pricing page.

## Positioning notes

The pages back up the pricing page's claim that the site shows the findings, not the data under them. They do it one company at a time, with counts a reader can see. The page also suggests a question to ask an AI assistant ("How does Anvilogic compare with its closest competitors?"), which shows how the feed is used.

## Limits and what's next

- The address is `/?vendor=<number>`, not the company's name, so it is not a readable link to share. A path like `/companies/anvilogic` needs an nginx change on each site.
- The first visit after a server restart takes 6 to 9 seconds while we work out the market's developments. Visits after that are fast.
- Large incumbents and companies not yet on the maturity map get a shorter "Where they stand" section.
- 24 of the 375 vendors in the Cyberfuturists directory are not tracked on any market site, so they have no company page.
- The "Elsewhere" box links to the Cyberfuturists directory as a whole, not to the company's own profile there.
