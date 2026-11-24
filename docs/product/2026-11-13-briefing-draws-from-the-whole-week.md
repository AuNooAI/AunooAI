# Your Briefing now draws from the whole date range and every topic
_13 November 2026 · Explore > Your Briefing (live on the Wiley site)_

## What shipped
- The briefing picks its stories from the full date range you selected, across all your topics.
- It skips stories it already gave you on an earlier day.
- A refreshed briefing stays when you reload the page.
- Articles you add with "Add to briefing" are always considered, however old they are within the range.
- The 24-hour and 7-day briefings are kept separately.

## Why it matters
**Before.** The briefing looked only at the 50 most recent articles, whatever date range was set. On the Wiley site that was about 8 hours of news. 35 of those 50 came from one high-volume topic, Geopolitical Hotspots, and only 1 came from a publishing topic. So the model chose the day's stories from a small, lopsided set.

An analyst felt this in three ways:
- The same stories kept coming up.
- Switching between CEO, CTO, CMO and CISO changed little. On 13 November the CEO briefing shared 6 of its 8 stories with the CISO one.
- Asking for 8 stories in place of 6 just took two more from the same set.

**Now.** The briefing reads every article in the selected range and gives each topic a share before filling the rest by volume. On the same data the set of 50 covered 19 topics, with at most 7 articles from any one. The first briefing generated this way had 8 stories from 8 topics, among them an Elsevier R&D report, a Wiley journals partnership and a content-licensing deal.

**Refresh.** Before, a refreshed briefing was shown once and the earlier one came back on the next load. Now the refreshed one is kept. A refresh costs us about 17 cents in model fees, measured on 13 November, so analysts can use it freely.

## Release notes (copy-ready)
- Your Briefing now selects from the full date range across all your topics, where before it used only the most recent 50 articles.
- Stories from an earlier day's briefing are not offered again.
- A refreshed briefing is now kept when you reload.
- Articles you add to the briefing are always considered if they fall in the date range.

## Demo / walkthrough
1. Open **Explore**. The panel is titled **Your briefing**.
2. Set the date range to 7 days and leave the topic on all topics.
3. Change the **Briefing persona** selector between CEO, CTO, CMO and CISO.
4. Press **Write a new briefing** (the refresh control) to get a fresh one.
5. Reload the page. The briefing you last generated for that persona is the one shown.

## Positioning notes
None. This restores behaviour customers already expected; it is not a new capability to sell.

## Limits and what's next
- Personas still choose from the same 50 articles on a given day. The set is now varied enough for them to differ, but we have not yet measured by how much.
- "Already given" means any persona's briefing on an earlier day. A story the CEO briefing used yesterday is not offered to the CTO briefing today.
- With a single topic selected, the briefing still takes that topic's 50 newest articles.
- The scheduled daily briefing snapshot uses the older selection. It runs one topic at a time, so the crowding problem does not apply to it.
- We tested with the site's own data and one real briefing. We have not yet watched a signed-in analyst use it.
- Only the Wiley site has the change live today.
