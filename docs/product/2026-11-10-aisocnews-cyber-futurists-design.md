# aisocnews.com moves to the Cyber Futurists design
_10 November 2026 · aisocnews.com, every page · live since 19:49_

## What shipped
- aisocnews.com uses the same design as cyberfuturists.com: the same type, colours, buttons, cards and menus.
- The front page follows Mariam's layout. There is a dark header with the live time and the period filters, a section bar that stays at the top while you scroll, and the Top 40 chart with small trend lines beside the sponsored items.
- Every other page shares the same header and footer: the Analyst View, the News river, Consensus, Three horizons, vendor pages, Pricing and Advisory. Each has a "Front page" link first in the bar.
- The page still shows live data. Nothing is copied or cached outside the app.
- The commercial parts stay where readers see them: the data-feed card beside the Top 40 chart, Pricing, Advisory, Submit news, the RFP Builder, the RFP framework, the European market map and the sponsored items.
- The feed card and the pricing page say the data is "curated weekly by dedicated analysts". Gartner's name is no longer used in product copy. Oliver's own biography lines are unchanged.
- The About and piece pages open in well under a second. Before, they took up to 28 seconds on a first visit.
- The "Who's Funding Who?" investor map loads about five times less data before it draws.

## Why it matters
- **Readers.** Before, aisocnews.com looked like a different product from cyberfuturists.com, which owns it. Now a reader who moves between the two sites sees one brand, and can get back to the front page from any page in one click.
- **Phones.** Every page fits a phone screen without scrolling sideways. On the front page, the movers chart comes first, then the feed card and the sponsored items.
- **Oliver and Mariam.** Mariam's design tokens stay the one source for colours and type. A change to them is a one-command rebuild of the stylesheet, not a page-by-page edit.
- **Sales.** The paid offers keep a visible place: the feed card beside the chart, Pricing in the bar, and data access in the footer form. The wording no longer rests on another firm's name.
- **AI agents and search engines.** The pages are plain server-rendered HTML, as before, so crawlers and AI assistants read them without running scripts. An agent read the site this evening and found the front page, feeds, framework and guide files all readable.

## Release notes (copy-ready)
- aisocnews.com has a new look, the same as cyberfuturists.com.
- A section bar stays at the top of the front page, so you can jump to Market moves, Hiring, Social and the rest.
- The weekly Top 40 shows each vendor's momentum as a small trend line.
- Every page has a "Front page" link in the bar, and every page works on a phone.
- About and piece pages open at once instead of waiting for the market figures.

## Demo / walkthrough
Open aisocnews.com.
- Use Views in the top bar to reach the Analyst View, the News river, Consensus and Three horizons; "Front page" brings you back from any of them.
- Use the period tabs in the header to switch between 7, 30 and 90 days, and the vendor tabs for European vendors.
- Scroll down: the section bar lights up the section you are reading.
- Click a vendor's name in the Top 40 to open its page.
- Submit news jumps to the form at the foot of the page.

## Positioning notes
Mariam built the design for cyberfuturists.com. Using it here puts the news site and the research brand under one face, and so it supports the claim that the market news and the analysis come from the same analysts.

## Limits and what's next
- A view nobody has opened recently takes 10 to 30 seconds to build the first time; after that it answers at once and is refreshed in the background. The build cost itself is the next thing to cut.
- The Analyst View, Consensus, Three horizons, vendor pages, Pricing and Advisory keep their existing inner layout in the new frame. Mariam redrew some of those pages, and porting that is the next design step.
- "By the numbers" is gone from the front page, as in Mariam's design.
- The light/dark switch is gone, because the design has one theme.
- The About page and the footer both name Aunoo AI Ltd (16402069) as the owner, as cyberfuturists.com does. Neither site gives a registered office address.
- The other market sites (securingainews.com, exposuremanagementnews.com) keep their current look. Each can be switched on separately. They have the new "dedicated analysts" wording in their code but show it only after their next restart.
