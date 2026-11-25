# Security Budget Calculator: 2026 data, industry-typical framing
_25 November 2026 · cyberfuturists.com, the Security Budget Calculator at /research/security-budget-calculator_

## What shipped
- The page now says what an industry typically spends on security. It used to say it estimated one customer's budget.
- The two US market views use April 2026 business counts, and count only businesses with $500k or more in revenue.
- The security range for all industries runs from 7% to 11% of the IT budget. It ran to 12%.
- The method section is called "Basis for the data" and is written as a research note in the firm's voice.
- "Weighted Average" is now called "All industries".

## Why it matters
**Framing.** The benchmarks are survey averages by industry. They cannot tell a vendor what one
named customer spends, and the old wording implied they could. The page now makes the claim the
data supports: a company of this size in this industry typically has a security budget in this
range. A vendor uses that to test whether a price is realistic.

**Which businesses are counted.** The source sheet lists 18,391,147 US businesses. About 16.5
million of them have under $500k in revenue or no revenue on record, and businesses of that size
rarely have a security budget. The page used to count them and then warn the reader about them.
It now leaves them out, along with Public Administration, where almost no record carries a
revenue figure. The market views cover 1,918,134 businesses in 19 sectors, with a modelled
security budget of $167B. The earlier total was $194B.

**Security ceiling.** Security's share of the IT budget has fallen since 2024, because AI spending
has raised IT budgets faster than security budgets. IANS and Artico Search measured the average
share at 11.9% in 2024 and 9.9% in 2026. A 12% upper bound described 2024, so it is now 11%.

**Voice.** A reader told Oliver the page read as machine-written. The method text is now short
paragraphs that state the source, the date and the one change, as "we".

## Release notes (copy-ready)
- The Security Budget Calculator shows what an industry typically spends on security, by company size.
- The US market views use April 2026 counts and cover businesses with $500k or more in revenue.
- The security range for all industries is 7% to 11% of the IT budget.

## Demo / walkthrough
Open cyberfuturists.com/research/security-budget-calculator.
- Top of the page: the sentence under the sliders gives the typical range for the chosen industry and revenue.
- "US businesses by revenue" and "US market by sector" tabs: 1,918,134 businesses and $167B.
- "Industry benchmarks" tab: the All industries security bar ends at 11%.
- "Basis for the data": the benchmark ranges, the business counts and the limits of the market totals.
- cyberfuturists.com/research: the calculator's card carries the new one-line description.

## Positioning notes
None. This is a data refresh and a rewrite of an existing free tool.

## Limits and what's next
- Nine of the ten industry rows, and every IT-budget range, are still the 2024 figures. The newer
  per-industry numbers from Gartner, Avasant and IANS need a subscription. With access to those
  tables we can update all ten rows.
- The one free figure for IT spending as a share of revenue, Avasant's 2025 median of 2.9% across
  all sectors, is well below the page's 5.5% for all industries. Deloitte's 5.49% for 2022 matches
  the page. We left the IT ranges alone because the sources disagree.
- The market totals are budgets, which also pay for staff and services, so the share open to
  vendors is smaller. The page says so.
- Counts are for the United States only.
- The original open-source Streamlit app on GitHub has not been updated.
