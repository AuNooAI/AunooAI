# Cyberfuturists site: report pages, the scribes explorer and the budget calculator in the new design
_20 November 2026 · cyberfuturists.com: the two research reports, the ambient scribes explorer, the Security Budget Calculator, the ticker, About and Commissioned Research_

## What shipped
- The two report pages (AI and Productivity, Ambient Scribes) have a wider report card, larger
  chapter headings and a "Discuss the report" band in the site's own style.
- The ambient scribes explorer and its preview now sit inside the site, with the normal menu and
  page header. The report's summary page shows the preview on the page itself.
- The Security Budget Calculator has the designer's restyled layout.
- The news ticker at the top of every page is quieter: dimmer text, a slower scroll, no green label.
- The About page shows Ryan Marohn's photo.
- The agenda cards on Commissioned Research lost an empty row at the top.

## Why it matters
**Report pages.** Before, the explorer and preview were standalone pages with no site menu, so a
reader who landed on one had no way back to the rest of the site except the browser's back button.
They now look and navigate like every other page. This matters most to a reader who arrives from a
shared link.

**The preview on the summary page.** The preview used to load in a frame, which scrolled separately
from the page around it. It is now part of the page, so it scrolls with it and reads on a phone.

**Calculator.** The numbers and the wording are the same as before. Only the layout changed, so
anyone who has already used or quoted the calculator gets the same results.

**Downloads stay open.** The designer's copy asked for a sign-in before the two report PDFs. Both
reports are public today, so we kept them as plain downloads. Nobody who could download a report
yesterday is blocked today.

**Nothing was reworded.** We compared the text of each rebuilt page with the earlier version. It
matches word for word. The one visible difference is that the explorer now lists every row of its
claims table up front, where it used to show fewer.

## Release notes (copy-ready)
- Research reports: a wider reading layout with clearer chapter headings.
- Ambient scribes: the explorer and preview now have the site menu and header, and the preview
  appears directly on the report page.
- Security Budget Calculator: new layout, same figures.
- A calmer news ticker across the site.
- About: Ryan Marohn's photo added.

## Demo / walkthrough
- Reports: Research > "AI and Productivity", or go to `/research/ai-and-productivity/` and
  `/research/ambient-scribes/`. Scroll to the bottom for the "Discuss the report" band.
- Explorer: from the Ambient Scribes page, open the explorer (`/research/ambient-scribes/explore/`).
  The site menu is at the top.
- Calculator: `/research/security-budget-calculator/`.
- Ticker: the strip above the menu on any page.
- About: `/about/`, the team section.

## Positioning notes
None. This is a design refresh of existing pages. It adds no new research, tool or offer, so it
changes nothing in how the site is positioned.

## Limits and what's next
- **The home page is unchanged.** The designer restyled a single "RFP" band for the home page. The
  home page currently shows two cards side by side (the market guide and the RFP Builder), as
  Oliver asked on 7 Nov, so the restyled band is not in use. Oliver to decide which he wants.
- **The research list and the market map page are unchanged.** The designer's versions had fixed
  lists typed into the page. The live ones are filled from the admin content screen and the guide's
  data, so we kept them.
- **The report PDFs were not regenerated.** The files the PDF builders read were moved, and the
  builders point at the new place, but we did not run them to confirm.
- **The calculator's sector counts are now updated by hand.** The script that used to produce them
  no longer feeds the page directly.
- **Six of the site's 80 automated page checks fail.** They failed before this work too. Their
  reference measurements are older than the 12 Nov home page changes and need refreshing.
- **The home page figures were not re-checked for freshness.** The data source for them timed out
  once during the publish. The page shows figures, which may be the last saved ones.
