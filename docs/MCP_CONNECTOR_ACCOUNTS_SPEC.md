# Vendor MCP accounts (MKIntelUser)

Built 10 Nov 2026 on bugfixing (AI SOC market) and ctem (exposure management
markets), managed from cyberfuturists.com/admin, Subscriptions.

## What it is

A vendor on a market gets an account that reads that market through an AI
assistant and nothing else. The account's role is `MKIntelUser`. It signs in
only to pass the OAuth consent step when claude.ai (or another client)
connects; every page of the web app redirects it to `/connector`, which
repeats the connection steps and lets it change its password. The account
reads:

- the market tools for its market (vendors, analysis, horizon, briefings, top
  voices, benchmark);
- the brand, entity, timeline and social tools for its own brand and the
  competitors named for it, chosen from the market's vendor list, up to a cap
  (default 5);
- the topic tools for the market's collection topic (the default when no topic
  is given) and the per-brand topics of those brands.

Tools that read outside any scope (web search, external news search, judging
any article, rating any page or source, Trust Signals) are left out of its
tool list and refused if called. Admin and ordinary users are unchanged.

## How it is made

Cyberfuturists Admin, Subscriptions, Grant access, plan "Vendor intelligence":
choose the feed (aisocnews = bugfixing market 2, ctem = ctem market 2), search
the vendor, pick competitors up to the cap, enter the email. Cyberfuturists
stores the row in `feed_subscriptions` (plan `vendor_intel`, migration 023)
and calls the feed site's signed `feed-provision` endpoint:

| action | what the site does |
|---|---|
| `vendors` | the market's vendor list, for the pickers |
| `mkintel_activate` | create (or reactivate) the account, write the grant, return the one-time password |
| `mkintel_scope` | change competitors or the cap |
| `mkintel_reissue` | new password; every key and connected app revoked |
| `mkintel_set_status` | `cancelled` deactivates the account; `past_due` keeps access |
| `mkintel_info` | status, competitors, calls in 30 days, last call |

Cyberfuturists mails the vendor the sign-in details and the connection steps
(`_mail_vendor_intel` in api/billing.py). "Edit competitors" in the
subscription sheet calls `mkintel_scope`; "Reset sign-in" calls
`mkintel_reissue`; "End subscription" deactivates the account.

On the site itself, `scripts/mcp_mkintel.py` does the same from the shell
(`create`, `scope`, `show`, `reissue`, `revoke`, `vendors`).

## Where the code is (monolith)

- `app/mcp_access/grants.py`: the `Grants` object, loaded per call from
  `mcp_grants` + `mcp_grant_competitors` (migration `mcp_002`, which also adds
  the role to the `check_user_role` constraint), cached 60 s, carried on
  `McpAuthContext` and in a contextvar for the resolvers.
- `app/mcp_access/dispatcher.py` `apply_grants`: refuses `site_wide` tools,
  checks a given topic, fills in the default topic.
- Resolvers that check the grant: `_market_id` and `_brand_row` in
  `brand_tools.py`, the topic path in `timeline_tools._resolve_scope`, the brand
  lookup in `tools._social_posts_sync`. List tools filter their output
  (`list_capabilities`, `list_brands`, `list_markets`, `list_entities`,
  `list_timelines`, horizons and consensus topic lists, perception, alerts, app
  ratings).
- `app/mcp_access/mkintel.py`: account creation, grant writing, reissue,
  deactivation, usage. `app/services/market_feed_provision.py`: the actions.
- `app/middleware/mkintel_gate.py`: the redirect. `app/mcp_access/connector_page.py`
  and `templates/mcp_connector.html`: the page. Login handlers in
  `app/routes/auth_routes.py` and `app/main.py` send the role to `/connector`
  (or to the OAuth `next`).
- Tests: `tests/test_mcp_grants.py`.

## Checked live (10 Nov 2026, bugfixing)

Activation through the signed endpoint; a second activation answers 409; four
competitors against a cap of three and a brand off the market are refused;
`tools/list` hides the seven site-wide tools; `list_capabilities` lists only
the granted topics, brands and market; a foreign topic, `__all__`, a foreign
brand, a foreign market, a foreign entity and a foreign brand's social posts
are refused; the default topic and default brand are the grant's; entities,
brands, timelines and perception list only the granted brands; after reissue
the old key is refused; after cancel the account cannot sign in. A signed-in
MKIntelUser session lands on `/connector`, every app page redirects there,
and every `/api/` path answers 403 except its own MCP settings. The
Cyberfuturists admin routes (vendors, grant, scope, reissue, cancel) were run
against bugfixing with a real mailbox.

## Not done

- securingainews (aisecurity) does not have the code yet; its tree lags
  canonical on several of the touched files, so it needs the patch-and-verify
  route rather than a file copy. Picking "Securing AI" with the vendor plan
  answers "Unknown action" until then.
- No daily call cap per account yet. `mcp_tool_calls` has the data.
- Per-vendor social collection on the market tenants is still the market's
  social group; add the vendor's terms there when a vendor asks for social.
