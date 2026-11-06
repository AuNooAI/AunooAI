# Paper downloads work, the home page shows how much we process, and the RFP beta has a sign-up
_6 November 2026 (afternoon) · cyberfuturists.com home, Research, Contact and vendor directory pages; company pages on aisocnews.com, securingainews.com and exposuremanagementnews.com_

## What shipped

- **Paper downloads work.** Every gated paper on cyberfuturists.com can be downloaded again. Signing in with Google from a paper page now works too.
- **New home page figures.** The home page shows three counts for the last 30 days: data points processed, signals reviewed and signals published.
- **RFP Builder beta sign-up.** The home page has a "Join the beta" card for the AI SOC RFP Builder. It says the builder is free for enterprises and asks for a company email.
- **Approval for personal email addresses.** An end user who signs up with a Gmail, Outlook or similar address waits for our approval before they can use the RFP Builder or download research.
- **Find a vendor.** It shows up to 50 matches in a list that scrolls. It sits at the foot of the home and Research pages, and /vendors uses the same search.
- **Research items.**
  - CTEM in Europe is free to download without an account.
  - A new presentation, "Platformization vs Best-of-Breed", is under Tools and working material.
  - The market map is renamed "AI SOC Vendor Strategies".
- **Contact page.** It has a "Book a call" button. "Schedule a Meeting" now uses the same booking page.
- **Home page wording.** The intro says our research is data-driven and transparent. The line under it reads "Independent · Data-driven".
- **Company pages on the market sites.** They show the company's whole description. The box on the intelligence feed now pitches the feed the way the subscribe page does.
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

**Approval for personal email addresses.** The RFP Builder and our research are meant for people at companies. Before, anyone could sign up with any address. Now a sign-up with a personal address still creates the account, but holds it until we approve it:
- We get an email at once.
- The person sees a page saying their account is waiting for approval, which suggests signing up again with a company email.
- Staff approve or reject the account in Admin > Accounts, and approval emails the person that they can sign in.

Company addresses work exactly as before.

**Find a vendor.** Before, typing a common letter showed six vendors and nothing more. It shows up to 50 now. It also used to sit first under the hero on every page, ahead of the research. Now the page leads with research, and the search is at the foot.

**CTEM in Europe free to download.** Oliver decides for each paper whether it needs an account. This one is now open to anyone. The setting is the Access field in Admin > Content.

**Company pages.** Company descriptions stopped after 420 characters with "…", which cut off most of them. Readers now see the whole description.

The box on the intelligence feed used to read like a list of database fields. It is now headed "Track <company> in the intelligence feed" and uses the subscribe page's pitch: the page is free, our analysts check the feed every week with a source on every finding, and it goes straight into the reader's AI tools. Each item then says what the reader learns about that company, with the company's own count as evidence. For Anvilogic, that includes 209 articles and posts and 9 headcount readings since 27 August.

## Release notes (copy-ready)

- Fixed: research PDFs on cyberfuturists.com download again, and Google sign-in from a paper page works.
- New: the home page shows data points processed, signals reviewed and signals published over the last 30 days.
- New: sign up for the AI SOC RFP Builder beta from the home page. It is free for enterprises.
- New: accounts created with a personal email address wait for our approval before they can use the RFP Builder or download research.
- New: "Platformization vs Best-of-Breed", a presentation under Tools and working material.
- Changed: CTEM in Europe no longer needs an account to download.
- Changed: the market map is now called "AI SOC Vendor Strategies".
- Changed: Find a vendor shows up to 50 matches, and /vendors uses the same search.
- Changed: company pages on aisocnews.com, securingainews.com and exposuremanagementnews.com show the full company description and explain what the intelligence feed adds for that company.

## Demo / walkthrough

1. Open https://cyberfuturists.com/ and read the right-hand card in the hero.
2. Scroll to the market sites section, past "Markets we track", to see the RFP Builder beta card. "Join the beta" opens sign-up.
3. At the foot of the page, type a letter into Find a vendor and scroll the list.
4. Open https://cyberfuturists.com/research/ctem-in-europe and press "Download the PDF". It downloads without signing in.
5. Open https://cyberfuturists.com/research/platformization-vs-best-of-breed. Press the button while signed out to go to sign-in, or while signed in to download.
6. Open https://securingainews.com/?vendor=25 (Aembit) to see the full description and the "Track Aembit in the intelligence feed" box.

## Positioning notes

The figures back up "every finding sourced" with numbers a visitor can read. Most of what we take in never reaches the page: 332 of 16,652 reviewed signals were published. That ratio is the evidence bar, and the card now shows it in figures.

## Limits and what's next

- **What "data points" counts.** It covers the vendors on the three market sites (AI SOC, Securing AI, Exposure Management). It leaves out the Europe market and the other markets on the "Markets we track" list.
- **When the figures update.** Only when the site rebuilds: on a content change in Admin > Content, or the Monday weekly sync.
- **Raw company copy.** Some company descriptions are the company's own LinkedIn text and include lines like "We're hiring". We show them as written.
- **The list of personal providers is fixed.** About 40 common providers are on it. A personal address at a provider not on the list gets in without approval. Google sign-up with a personal Google account was not tested with a live login.
- **The /vendors search is a copy.** It duplicates the home page's search card. Changes to one need copying to the other.
