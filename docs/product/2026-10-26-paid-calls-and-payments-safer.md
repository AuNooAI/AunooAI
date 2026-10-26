# Paid services and payments made safer
_26 October 2026 · every customer site, the AI web search tool, saas billing_

**Audience note.** Most of this release is internal. It protects our spending and our payment setup, and customers will not see a difference. Two parts reach customers: web search through the AI assistant tool, and the Reader Pro Plus plan. Only the release notes for those two parts may be shared outside the company.

## What shipped
- Web search in the AI assistant tool now runs through Bright Data on every site, and it will keep working after Google shuts down its search service on 1 January 2027.
- New subscribers can no longer buy Reader Pro Plus. Accounts already on it keep it.
- Internal: every paid data service now counts against a shared limit, and when a provider says we are out of credits, every site stops calling it.
- Internal: we get an hourly email and Discord alert if any site's AI spend runs well above its normal day.
- Internal: trial sites no longer hold live payment keys, and the payment system refuses messages it cannot verify.
- Internal: we get an alert when the social-data provider (Xpoz) runs out of credits, and the busiest user of those credits has a daily cap.

## Why it matters
**Web search.** The AI assistant's web search tool used Google's search service, which Google is closing on 1 January 2027. Without this change, the tool would have stopped working on that date. It now uses Bright Data first on every running site, and the tool keeps its name, so customer setups need no changes.

**Reader Pro Plus.** We decided to stop selling the plan. The 3 accounts on it are test or free accounts, and they keep the plan.

**Paid services.** Some calls to paid providers did not count against any limit: page fetching (Firecrawl), Google search, Glassdoor ratings, the Opoint news feed and social profile lookups. When one of those providers ran out of credits, each site kept calling it, and nobody was told. Now all of them count against a shared limit, and one "out of credits" answer pauses that provider on every site for a few hours.

**AI spend.** Nothing watched how much each site spent on AI in a day. An alert now fires when a site passes three times its usual daily spend, or $5, whichever is higher. A runaway job will now be caught within an hour instead of on the monthly bill.

**Payments.** Four trial sites held copies of the live payment key, so a leak on any of them could have charged real cards. We removed the key from all four. Separately, a site whose payment settings were incomplete would accept a forged "payment received" message. It now refuses any message it cannot verify.

**Social data.** On 23 October our Xpoz credits ran out, and nobody noticed for three days. We now get an alert when credits run out, when they come back, and when they run low. The honeypot service, which spends the most credits, is capped at 2,500 credits a day.

## Release notes (copy-ready)
- Web search in the AI assistant tool now uses Bright Data and will keep working after Google retires its search service on 1 January 2027. No changes are needed on your side.
- Reader Pro Plus is no longer offered to new subscribers. If you already have it, nothing changes.

Internal only:
- All paid data providers count against a shared limit, and one "out of credits" answer pauses that provider on every site.
- An hourly AI spend alert covers every site.
- Live payment keys are removed from the trial sites, and unsigned payment messages are refused.
- Xpoz credit alerts are on, and the honeypot has a daily cap.

## Demo / walkthrough
None. The search change sits inside the AI assistant tool, so it looks the same as before. The other changes have no screen.

## Positioning notes
None. This work reduces risk and does not change the product.

## Limits and what's next
- **Alerts only.** The AI spend alert never stops a site's AI calls, because stopping them would also stop collection and reports. Someone still has to act on the alert.
- **skunkworkx removed.** The skunkworkx site is deleted (a backup is kept), so the spend alert no longer needs to cover it.
- **Shared search budget.** Bright Data searches share one budget of 150 a day across all sites. On 25 October the sites used 120 of it. If the AI assistant tool gets heavy use, searches will hit that limit, and the budget will need raising.
- **One manual step left.** The old Google login client still exists in Google Cloud, and only Oliver can delete it, in the Cloud Console. Its secret was removed from our files, and no site uses Google login.
- **wiley stopped.** The wiley site is switched off. wileytest serves the Wiley customer.
