# The intelligence feed now has a pricing page on aisocnews.com and aisecwire.com
_27 October 2026 · public market sites: aisocnews.com (AI in the SOC) and aisecwire.com (AI Security)_

## What shipped

- A pricing page that explains the intelligence feed and lists two products, each billed monthly or yearly.
- A short ad for the feed at the top of each site's front page.
- A "Pricing" link in each site's top bar, and at `/pricing`.
- The free AI and RSS feeds now cover the last 30 days, 50 items at most.
- aisecwire.com now has the Advisory page and the data-access request form that aisocnews.com already had.

## Why it matters

**Pricing page.** Before, a reader who wanted the data had a single line in the contact form ("ask about data access") and no price. Now the page says what the feed is, who it is for, why a team would not build it themselves, why a large advisory firm does not cover it, and what it costs. Product marketing, analyst relations and PR teams at vendors, investors, and CISOs evaluating products can all see in one place whether it fits. Buyers ask for a plan through a form, and we reply to set up access and invoice them.

| Product | What it includes | Monthly | Yearly |
|---|---|---|---|
| MCP feed | The curated dataset in the customer's own AI tools, with the source on every finding | $139 | $1,334 (20% off) |
| Advisory subscription | The MCP feed, alerts tailored to the vendors and topics the customer tracks, and a 60 minute analyst inquiry every month | $700 | $7,200 (about 14% off) |

**Front-page ad.** The feed had no presence on the front page, where most readers land. The new line reads: "All the data we collect and curate, in your AI tools. Curated weekly by former Gartner and IDC analysts, from $139 a month." It sits under the top bar on desktop and phone, and it stays out of the Sponsored box, so it never displaces a paying partner.

**Free feed limited to 30 days.** Anyone could ask the free feed for every dated launch, funding round and partnership back to August. That record is part of what the paid feed sells. Now the free feed covers the last 30 days. Current feed readers (an RSS reader, Feedly, an aggregator, AI assistants) ask for no more than that, so they see no change, and AI assistants can still read and cite the site.

**aisecwire.com.** The AI Security site was a version behind. It still sold MCP access by card and had no Advisory page. It now matches aisocnews.com, with its own market name.

## Release notes (copy-ready)

- New pricing page for the intelligence feed: MCP feed from $139 a month, advisory subscription from $700 a month, with yearly discounts.
- Ask for access through a short form; we set up your account and send an invoice.
- The advisory subscription adds tailored alerts and a monthly 60 minute call with an analyst.
- The free RSS and AI feeds now cover the last 30 days.

## Demo / walkthrough

1. Open aisocnews.com. The feed ad sits under the top bar; click "See plans and pricing".
2. Or click "Pricing" in the top bar, or go straight to aisocnews.com/pricing.
3. Scroll to "Pricing" for the two products, then to "Ask for access" for the form.
4. The same path works on aisecwire.com.

## Positioning notes

The page answers the two objections a buyer raises first. "We could build this ourselves": keeping the data accurate takes us two days of checking every week. "We already pay a large advisory firm": those firms keep emerging vendors at arm's length and do not show the data behind their positions, while every finding here shows its source. The page names "former Gartner and IDC analysts" as a credential but does not criticise any firm by name.

## Limits and what's next

- **No card checkout.** Every plan goes through the form and an invoice. The card checkout code is still there and can be turned back on.
- **Tailored alerts are not self-serve.** An analyst sets them up for each advisory customer. Sales should not promise a dashboard for them.
- **The two annual discounts differ:** 20% on the MCP feed, about 14% on the advisory subscription. If both should be 20%, advisory would be $6,720 a year.
- **No successful form submission was tested end to end**, because it would email Oliver. One real test submission should confirm the email arrives.
- **aisecwire.com's changes are not in version control** on that site. A future full copy from aisocnews.com's code base needs care with one database migration file (see `docs/changes.md`, 27 Oct).
- **The media pack figures** (320 readers a week, 759 AI reads, regions and the rest) were measured this session and sent to Oliver and Anna. They are a snapshot from 13–27 Oct and will need refreshing before the pack goes out again.
