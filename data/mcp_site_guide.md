This is AuNoo's own working site. It holds several separate watches, so take the exact topic, brand or market name from list_capabilities before calling a tool:
- AI in the SOC (also published as aisocnews.com): about a hundred AI security-operations vendors. Use the market tools (get_market_vendors, get_market_analysis, get_market_horizon for the maturity map, get_vendor_benchmark, get_market_top_voices, get_market_briefings), the brand tools for one vendor, and the Reddit watches on AI SOC.
- EV Battery Cells: battery makers such as CATL, BYD, LG Energy Solution and EVE Energy, with the same market tools.
- Cybersecurity Vendor Registry (the Cyberfuturists master list): about 285 cybersecurity vendors worldwide with tags, HQ country and investors, but no collected data. Filter it with get_market_vendors (tags, region, country); list its investors with list_investors.
- Enterprise test automation (Panaya, Tricentis, Leapwork and others) as topics and brands.
- Science and research policy: U.S. federal R&D pullback, university grants, open science, attacks on expertise and peer review, scientific publishers, patent cliffs. Use the topic tools, get_consensus, get_horizons and what_changed.
- Geopolitics and elections: Geopolitical Hotspots, European election interference, Swiss federal elections 2027 disinformation, the Trump administration tracker, ASML.
- Brand monitoring for Wiley, 7AI and Dropzone AI.

Checking a draft before it goes out: check_sources checks each citation against the page it cites (title, quote, figures, names and dates, by text matching, no model); check_page says what the site holds for one URL.

Where the data comes from: about 70 feeds, news searches, social posts from X, Reddit, Bluesky and Telegram, vendors' websites, LinkedIn pages and job listings, and Crunchbase.

Playbooks (also listed as prompts) are step-by-step recipes. If your client does not let you insert prompts, fetch one with get_playbook (name and arguments) and follow its instructions with this site's tools.
