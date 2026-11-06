# Paper downloads work, the home page shows how much we process, and the RFP beta has a sign-up
_6 November 2026 (afternoon) · cyberfuturists.com home, Research, Contact and vendor directory pages; company pages on aisocnews.com, securingainews.com and exposuremanagementnews.com_

## What shipped

- **Paper downloads work.** Every gated paper on cyberfuturists.com can be downloaded again. Signing in with Google from a paper page now works too.
- **New home page figures.** The home page shows three counts for the last 30 days: data points processed, signals reviewed and signals published.
- **RFP Builder beta sign-up.** The home page has a "Join the beta" card for the AI SOC RFP Builder.
- **Find a vendor.** It shows up to 50 matches in a list that scrolls. It sits at the foot of the home and Research pages, and /vendors uses the same search.
- **Research items.**
  - CTEM in Europe is free to download without an account.
  - A new presentation, "Platformization vs Best-of-Breed", is under Tools and working material.
  - The market map is renamed "AI SOC Vendor Strategies".
- **Contact page.** It has a "Book a call" button.
- **Company pages on the market sites.** They show the company's whole description. The box on what subscribers get is shorter and plainer.
- **Spacing.** Every page has the same 140px between the menu and the first card.

## Why it matters

**Paper downloads.** Before this fix, no reader could download a gated paper. The button did nothing, because its script failed as the page loaded. A reader who signed in with Google also came back to the paper page still signed out. Both are fixed. This matters most for vendors and buyers who come for the CTEM in Europe report or When Marketing Fails, which are our main reasons for a reader to create an account.

**The home page figures.** The card said "Signals: 332", which made 30 days of work look small. That number counts only what passed our evidence bar and went on the market pages. The card now shows the whole funnel, so a visitor can see the work behind each published signal:

| Row | Last 30 days | What it counts |
|---|---|---|
| Data points | 28,844 | articles, posts and vendor readings (job postings, staff counts, funding, website changes) we processed |
| Signals reviewed | 16,652 | candidate records the three market sites checked |
| Signals published | 332 | what passed the evidence bar |

The intro now says the research is data-driven and transparent, and that every finding shows its sources.

**RFP Builder beta.** Before, there was no way into the beta from the home page. Now a buyer can sign up in one click and lands in the builder.

**Find a vendor.** Before, typing a common letter showed six vendors and nothing more. It shows up to 50 now. It also used to sit first under the hero on every page, ahead of the research. Now the page leads with research, and the search is at the foot.

**CTEM in Europe free to download.** Oliver decides for each paper whether it needs an account. This one is now open to anyone. The setting is the Access field in Admin > Content.

**Company pages.** Company descriptions stopped after 420 characters with "…", which cut off most of them. Readers now see the whole description. The subscriber box now lists what a subscriber gets in short sentences. It no longer offers developments the page already shows.

## Release notes (copy-ready)

- Fixed: research PDFs on cyberfuturists.com download again, and Google sign-in from a paper page works.
- New: the home page shows data points processed, signals reviewed and signals published over the last 30 days.
- New: sign up for the AI SOC RFP Builder beta from the home page.
- New: "Platformization vs Best-of-Breed", a presentation under Tools and working material.
- Changed: CTEM in Europe no longer needs an account to download.
- Changed: the market map is now called "AI SOC Vendor Strategies".
- Changed: Find a vendor shows up to 50 matches, and /vendors uses the same search.
- Changed: company pages on aisocnews.com, securingainews.com and exposuremanagementnews.com show the full company description.

## Demo / walkthrough

1. Open https://cyberfuturists.com/ and read the right-hand card in the hero.
2. Scroll to the market sites section, past "Markets we track", to see the RFP Builder beta card. "Join the beta" opens sign-up.
3. At the foot of the page, type a letter into Find a vendor and scroll the list.
4. Open https://cyberfuturists.com/research/ctem-in-europe and press "Download the PDF". It downloads without signing in.
5. Open https://cyberfuturists.com/research/platformization-vs-best-of-breed. Press the button while signed out to go to sign-in, or while signed in to download.
6. Open https://securingainews.com/?vendor=25 (Aembit) to see the full description and the "What subscribers get on Aembit" box.

## Positioning notes

The figures back up "every finding sourced" with numbers a visitor can read. Most of what we take in never reaches the page: 332 of 16,652 reviewed signals were published. That ratio is the evidence bar, and the card now shows it in figures.

## Limits and what's next

- **What "data points" counts.** It covers the vendors on the three market sites (AI SOC, Securing AI, Exposure Management). It leaves out the Europe market and the other markets on the "Markets we track" list.
- **When the figures update.** Only when the site rebuilds: on a content change in Admin > Content, or the Monday weekly sync.
- **Raw company copy.** Some company descriptions are the company's own LinkedIn text and include lines like "We're hiring". We show them as written.
- **Two booking links on Contact.** The new "Book a call" button and the older "Schedule a Meeting" link go to different booking pages. Oliver has not yet said whether to merge them.
- **The /vendors search is a copy.** It duplicates the home page's search card. Changes to one need copying to the other.
