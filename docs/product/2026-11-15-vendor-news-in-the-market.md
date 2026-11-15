# Vendor news that was missing from market pages, and removed articles that kept coming back
_15 Nov 2026 · market news pages and the market feed (AI in the SOC, Exposure Management, Securing AI)_

## What shipped
- A vendor's certification, rebrand, or new feature for the product it sells in the market now appears in that market's news.
- Articles the market had turned away no longer come back overnight.

## Why it matters
**Missing vendor news.** Since 14 Nov every article is asked "is this about the market?" before it joins one. For articles about a tracked vendor, that question knew six kinds of company news (funding, acquisitions, people moves, hiring, customers, breaches) and nothing about what the vendor sells. So Sekoia's ENS Alta certification, Sekoia's rebrand, Bricklayer AI's access-control release and Rapid7's SCIM release were all turned away. The question is now given the vendor's own description, and counts certifications, rebrands and new features of the in-market product. On AI in the SOC, 13 earlier refusals came back in, including Elastic's ISO 42001 certification and Elastic's change of chief executive.

**Refused articles coming back.** A nightly job that reads vendors' own pages and press releases was adding each one to the market without checking whether the market had turned it away. The morning after the check went live, 491 refused articles were back in AI in the SOC, 400 of them visible; 999 across the two Exposure Management markets; 190 in Securing AI. Events had been built on some of them. We fixed the job, removed the articles, and withdrew 215 events that rested only on them. Feed customers and page readers were seeing these for about 14 hours on 15 Nov.

## Release notes (copy-ready)
- Vendor certifications, rebrands and new features of in-market products now appear in market news.
- Job adverts no longer count as hiring news.

## Demo / walkthrough
After the next page build, Sekoia's news on aisocnews.com should show "Sekoia Obtains ENS Alta Certification for the Spanish Market" and "Sekoia's New Identity: Designed for Clarity". Both are in the market's data; the rendered page has not been checked.

## Positioning notes
None. This restores vendor news a buyer of vendor intelligence would expect to find.

## Limits and what's next
- The vendor-news change is live on AI in the SOC only. The Exposure Management and Securing AI sites get it after one clean nightly check.
- Vendors' LinkedIn posts use a separate question that was not changed. 899 refused posts on AI in the SOC have not been read for missed news.
- A vendor's research and how-to articles stay off the market's news unless they are about the market's products. They remain on the vendor's own record.
- We still have no measured rate of wrong refusals. Three of the 13 articles that came back are opinion pieces from vendor blogs that a stricter reader would leave out.
- No one has checked the rendered public pages since the removals.
