# A fourth sponsor item in the sidebar, and cleaner new-vendor suggestions
_25 October 2026 · aisocnews.com and aisecwire.com sidebar; the internal vendor review queue_

## What shipped
- The sponsors sidebar on the market sites can now show a fourth item. Spectrum's SIEM Waste Report 2026 is the first to use it, on both aisocnews.com and aisecwire.com.
- The vendor review queue gets suggestions of companies that just raised money again, and the suggestions are company names.

## Why it matters
**Sidebar.** Before, a market site showed at most three featured items in total, across the strip at the top and the sidebar. aisocnews.com already had three, so a fourth sponsored report had nowhere to go. Now up to six load. Sponsors and the team placing them feel the difference: one more paid slot per site without removing an existing one.

**Vendor suggestions.** Every day we scan funding news for companies that are not yet on a market's vendor list and put them in a review queue. From 25 August to 24 October that queue received nothing, because a database change broke the step that saves suggestions. When it started working again, about a third of the names it produced were not companies, such as "Israel" or "Embed Security Tools". We tested both versions on 5,852 funding headlines. The new one produces 350 names where the old one produced 604, and about 1 in 20 is wrong. It also catches rounds in euros and pounds that it missed before. The analyst who maintains each market's vendor list feels this. The queue is now short enough to read, and most of what is in it is a real company.

## Release notes (copy-ready)
- Market sites: the sponsors sidebar now holds up to four items.
- Spectrum's SIEM Waste Report 2026 now appears in the sponsors sidebar on aisocnews.com and aisecwire.com.

The vendor suggestion work is internal only and not for client copy.

## Demo / walkthrough
Open aisocnews.com on a desktop browser. The sidebar on the right lists the featured reports, with the SIEM Waste Report last. The sidebar does not show on phones.

## Positioning notes
None for the sidebar beyond more sponsor inventory. The vendor suggestions support the claim that the vendor lists track new entrants, because funding news now reaches the review queue every day.

## Limits and what's next
- About 1 in 20 suggestions is still a person or a place, for example "Ben Lamm" or "Jammu". They only reach the internal queue, never a public page.
- Nine other customer sites have the fixed code but use it only after their next restart. Until then their scans keep failing to save suggestions.
- aisecwire.com loads the six-item limit at its next restart. It has one sidebar item now, so nothing is hidden there yet.
