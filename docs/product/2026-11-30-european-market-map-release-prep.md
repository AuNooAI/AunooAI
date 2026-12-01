# European market map: ready to open to the public, with live figures and labelled profiles
_30 November 2026 · European AI in European SOCs Market Map on cyberfuturists.com, and the Market Maturity Map on aisocnews.com_

## What shipped

- A release date switch. From the date we set, the market map opens without a sign-in. Until we set it, the page
  still asks readers to sign in.
- Live staffing and momentum figures. The page reads them from our AI SOC market map each time it loads, so
  they stay current without anyone editing the report.
- A label on every vendor profile that says where it came from: "Reviewed by the vendor" or "Derived from
  public data".
- Two more vendor reviews, from Imperum and Sekoia. Seven of the 19 vendors have now checked their own profile.
- Ratings for very small vendors on the maturity map. A company that shows only a size range on LinkedIn, such
  as "2-10 employees", now gets a place on the map.

## Why it matters

**Opening the page.** Before, a reader had to create an account to see the report. Oliver decided it will be
open from next week. The change is now one setting and a restart, with no code work left for release day.

**Live figures.** Before, the staffing and momentum numbers were typed into the report and went stale within
days. Now a buyer sees the same numbers the market map holds that day. If the map cannot be reached, the page
shows the last figures it read.

**Labelled profiles.** Twelve profiles have not been checked by the vendor. A buyer can now tell these apart
from the seven that have. The wording says what we did, which is build the profile from public sources. It
gives vendors a reason to review their profile, and the reminder mail tells them so.

**Vendor text stays as the vendor wrote it.** When a vendor reviews a profile, their wording goes on the page
unchanged, including the customers they name. We only turn "we" and "your" into third person. This is now a
fixed rule after we edited some reviewed text during a style pass and had to restore it.

**Small vendors on the map.** VinciLogic, AISOC and NextSOC had no rating because LinkedIn shows a size range
for them and no exact number. The map now uses the middle of a small range to place them. On the newest map,
105 of 106 vendors are rated. The one left out, SOCAI, has no LinkedIn figures at all.

## Release notes (copy-ready)

- The European AI in European SOCs Market Map can be opened without an account from its release date.
- Staffing and momentum figures in the report now come from the live AI SOC market map.
- Each vendor profile says whether the vendor reviewed it or we derived it from public data.
- Imperum and Sekoia have reviewed their profiles.
- The Market Maturity Map now rates vendors whose LinkedIn page shows a size range of 50 or fewer and no
  exact headcount. The tooltip marks these as estimates, for example "≈6 (2-10 band)".

## Demo / walkthrough

- Report: cyberfuturists.com/research/european-ai-soc-market-guide. Sign in for now. Open "European vendor
  momentum" for the live chart, and open any vendor profile to see the label under its name.
- VinciLogic's profile shows its staff as "Fewer than 10".
- Maturity map: aisocnews.com, Market Maturity Map. Hover VinciLogic to see the estimated headcount.

## Positioning notes

The label is honest about coverage: seven of 19 profiles are vendor-reviewed, and the page says so profile by
profile. The live figures tie the report to the market map, which is the product behind it.

## Limits and what's next

- The page is not public yet. We still need the release date from Oliver. On that day we also change the card
  text on the research page and the words "preview edition" in the vendor invite mail.
- Twelve vendors have not reviewed their profile.
- A headcount taken from a size range is an estimate. The map uses it for size only and never for growth.
- The small-vendor change runs on the AI SOC map only. The exposure management and AI security maps do not
  have it yet.
- Open errors remain in the report's own text, found by the two style reviews and not fixed in this work. The
  main ones: "four routes" where the text lists three, an adoption figure of 1% to 5% beside one of 79%, and
  Mindflow counted as an investigation agent. The report text has been edited further since, so each needs a
  fresh check.
- Three of the site's 94 page tests fail today. They concern the section order and the landing page, which
  changed after this work. Nobody has looked at them yet.
- HoundBytes, Seculyze and VinciLogic sent details through the aisocnews directory form. Those submissions are
  waiting in Admin > Submissions and are not in the report.
- We have not told VinciLogic that all 15 of its named customers are now published.
- None of this is committed in either code repository.
