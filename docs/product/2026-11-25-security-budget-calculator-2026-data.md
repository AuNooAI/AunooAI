# Security Budget Calculator: 2026 business counts and a lower security ceiling
_25 November 2026 · cyberfuturists.com, the Security Budget Calculator at /research/security-budget-calculator_

## What shipped
- The two US market views count businesses as of April 2026. They used January 2024 counts.
- The weighted-average security range now runs from 7% to 11% of the IT budget. It ran to 12%.
- The "How the numbers are worked out" section gives the new dates and says what changed.
- The page's text is rewritten in Oliver's first person, in shorter and plainer sentences. "Weighted Average" is now called "All industries".

## Why it matters
**Business counts.** A vendor sizing a market on the page was reading counts almost three years
old. The page now counts 18,391,147 US businesses, up from 17,980,728. The modelled US security
budget is $194B, down from $197B, because there are fewer businesses in the bands above $100M in
revenue, and those bands hold most of the money.

**Security ceiling.** Security's share of the IT budget has fallen since 2024. Spending on AI has
grown IT budgets faster than security budgets. The IANS and Artico Search survey of security
leaders puts the average share at 11.9% in 2024, 10.9% in 2025 and 9.9% in 2026. A 12% ceiling
described 2024. Someone pricing against the top of the range now sees 11%.

**Method text.** A reader can see that the ranges were compiled in 2024, checked in November 2026,
and changed in one place, with the survey figures behind that change.

## Release notes (copy-ready)
- The Security Budget Calculator now uses April 2026 counts of US businesses by revenue.
- The weighted-average security range is 7% to 11% of the IT budget, reflecting the fall in
  security's share since 2024.

## Demo / walkthrough
Open cyberfuturists.com/research/security-budget-calculator.
- "US businesses by revenue" and "US market by sector" tabs: the new counts and totals.
- "Industry benchmarks" tab: the All industries security bar ends at 11%.
- "How the numbers are worked out": the Benchmark ranges and US business counts paragraphs.

## Positioning notes
None. This is a data refresh of an existing free tool.

## Limits and what's next
- Nine of the ten industry rows, and every IT-budget range, are still the 2024 figures. The newer
  per-industry numbers from Gartner, Avasant and IANS need a subscription. With access to those
  tables we can update all ten rows.
- The one free figure for IT spending as a share of revenue, Avasant's 2025 median of 2.9% across
  all sectors, is well below the page's 5.5% weighted average. Deloitte's 5.49% for 2022 matches
  the page. We left the IT ranges alone because the sources disagree.
- The typical weighted-average security value stays at 9.5%, close to the 2026 survey average of 9.9%.
- The original open-source Streamlit app on GitHub has not been updated.
- Counts are for the United States only, and the market totals remain a ceiling, as the page explains.
