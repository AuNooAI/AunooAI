# Every investor on Cyberfuturists now has a profile page
_7 November 2026 · cyberfuturists.com: investor database, investor graph, vendor pages, search and AI-agent access_

## What shipped
- A profile page for each of the 1,102 investors in our database, 851 of them filled in with Crunchbase data.
- Investor names in the directory, the investor graph and the vendor pages now open those profiles.
- A sitemap, so search engines can find the vendor and investor pages.
- Plain-text copies of every vendor and investor page for AI assistants, listed in our llms.txt.

## Why it matters
**Investor profiles.** Before, the investor database was mostly a list of names. Only the 70 firms on our own list had a website or a type, and the other 1,032 were names taken from vendors' funding records. Now each firm's page shows:
- what it does and where it is based;
- how many investments it has made across all sectors, and how many it led;
- its latest deals and notable exits;
- its partners and funds.

Next to that, the page shows our own view: which vendors in our directory the firm backs, which rounds it led, the stage of those vendors, and which other investors it backs them with. An analyst or founder can now answer "who is Ten Eleven Ventures and what do they back in our markets?" on one page.

**Links from the graph and the vendor pages.** The investor graph showed who funds whom, but a firm was a dead end. Now a second click on an investor opens its profile. On a vendor's page, clicking any investor in its network does the same.

**Search engines.** The site had no sitemap, so search engines had to discover the 379 vendor pages and the investor pages by following links. The sitemap now lists 1,294 pages.

**AI assistants.** Our vendor and investor pages are built in the browser, so an AI assistant that fetched one got an empty page. Each page now has a plain-text (Markdown) copy, and llms.txt lists all of them: 378 vendors and 895 investors. An assistant can now read what we know about a vendor or an investor and follow links between them.

## Release notes (copy-ready)
- New: a profile page for every investor in the Cyberfuturists investor database, with headquarters, track record, latest deals, exits, partners and funds from Crunchbase.
- New: each profile shows the vendors in our directory the investor backs, the rounds it led and the investors it backs them with.
- New: open an investor's profile from the investor directory, from the investor graph (click a firm twice) or from the investor network on any vendor page.
- New: a sitemap at cyberfuturists.com/sitemap.xml.
- New: plain-text copies of every vendor and investor page for AI assistants, listed at cyberfuturists.com/llms.txt.

## Demo / walkthrough
1. Go to cyberfuturists.com/investors and scroll to "Investors in our directory". Click any investor name, for example Ten Eleven Ventures.
2. On the profile, see the track record figures, then "Vendors it backs in our directory" with the rounds it led, then "Invests alongside".
3. Back on /investors, click a firm's ring in the "Who's Funding Who?" graph once to highlight its vendors, then click it again to open its profile.
4. Open any vendor page, for example /vendors/7ai, and click an investor in its investor network.
5. For AI access, open cyberfuturists.com/investors/ten-eleven-ventures.md or cyberfuturists.com/vendors/7ai.md.
6. Staff: Admin > Investors now lists all investors with their profile status, and each name links to the page.

## Positioning notes
Crunchbase and PitchBook give an investor's whole portfolio. Our profile adds the view they don't have: what the firm backs in the specific markets we track (AI and agentic SOC, securing AI, exposure management), whether it led, and who it co-invests with there. That supports the "investment intelligence" offer on the Investors page with something a visitor can use without contacting us.

## Limits and what's next
- **Crunchbase shows only each firm's 10 latest deals and exits** on its public page, so that is all the profiles have. The total investment counts are complete.
- **Angel investors (215) have no Crunchbase profile.** Our data source has no way to collect individual people's pages, so their profiles show only what our directory records.
- **36 investors have no profile at all.** We could not link 27 of them to a Crunchbase page with confidence, and the Crunchbase page of the other 9 (Index Ventures among them) did not load. Their pages show only our own data. Rather than risk showing the wrong firm, we do not guess.
- **Some Crunchbase fields are always empty,** such as the firm's own stated investment stages and founding year. The stage mix we show comes from its recent deals and the vendors it backs.
- **Profiles refresh every six months,** and new investors are added weekly. A firm's page can lag a recent deal by up to six months.
- **The sitemap has not been submitted** to Google Search Console yet. Someone with access to the account needs to submit it.
