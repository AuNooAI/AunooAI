# Vendor news restored to AI in the SOC, and one check now decides what belongs
_15 Nov 2026 · AI in the SOC market pages and feed (aisocnews.com)_

## What shipped
- One check now decides whether an article belongs to the market, for every article.
- Vendor news that had been wrongly kept out is back: funding rounds, an acquisition, senior appointments, certifications, product releases.

## Why it matters
The app used to decide "does this belong to the market?" three different ways, and the weakest of the three could overrule the others. That one scores an article against the topic's description and knows nothing about vendors. It rated a vendor's AI detection partnership 0.1 out of 1. From 14 Nov its rejection was final, and two clean-ups then removed what it had rejected.

On AI in the SOC that kept out, or removed, news such as Nebulock's $25M Series A, BlinkOps's $50M Series B, Snowflake's investment in Anvilogic, and SentinelOne's acquisition of Prompt Security.

Now one question, answered by one model that is told who the vendor is and what it sells, decides for every article. 901 articles came back and 76 withdrawn developments are live again. 560 articles that had been let in on the old score alone, and do not belong, left.

## Release notes (copy-ready)
- Restored vendor funding, acquisition, appointment, certification and release news that was missing from AI in the SOC between 14 and 15 November.

## Demo / walkthrough
None checked. The data is restored; the rendered pages have not been looked at since.

## Positioning notes
None. This repairs a fault we introduced.

## Limits and what's next
- **Only AI in the SOC is fixed.** Exposure Management and Securing AI still run the old rule. The new check is not accurate enough on those markets yet: on 24 known Exposure Management cases it gets 17 right, and it wrongly refuses a vendor's financial results and a research award.
- 83 developments withdrawn on 14 and 15 November were not restored, because the articles behind them were not among those brought back. Some of those were junk; they have not been sorted.
- Vendors' LinkedIn posts and followed accounts are still judged by their own separate checks.
- About one answer in three among the restored articles sits close to the pass mark. A few of those are weak, such as a trade-show invitation.
