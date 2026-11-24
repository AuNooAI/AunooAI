"""MKIntelUser grants: what a restricted account may read through MCP.

No database: the Grants object is built by hand and the dispatcher's checks
run against stub tools. The leak test walks every tool the catalogue offers
and checks that a restricted account either cannot see it, or that calling
it with no scope argument fills in the account's market topic."""

import pytest

from app.mcp_access import dispatcher, grants, tools
from app.mcp_access.errors import ToolError


def _restricted():
    return grants.Grants(
        restricted=True, market_ids=frozenset({2}), own_brand_ids=frozenset({112}),
        brand_ids=frozenset({112, 5, 9}),
        topics=("Market Monitoring SOC Automation", "7AI - Brand Watch"),
        default_topic="Market Monitoring SOC Automation",
        market_names=("AI in the SOC",), brand_names=("7AI", "Dropzone AI", "Prophet Security"),
        _topic_keys=frozenset({"market monitoring soc automation", "7ai - brand watch"}),
    )


def test_everything_allows_all():
    g = grants.EVERYTHING
    assert g.allows_market(99) and g.allows_brand(99) and g.allows_topic("anything")


def test_restricted_checks():
    g = _restricted()
    assert g.allows_market(2) and not g.allows_market(1)
    assert g.allows_brand(5) and not g.allows_brand(6)
    assert g.allows_topic("market monitoring soc automation") and not g.allows_topic("EV Battery Cells")
    assert g.topic_spelling("7ai - brand watch") == "7AI - Brand Watch"


def test_require_helpers_use_contextvar():
    token = grants.current.set(_restricted())
    try:
        grants.require_market(2)
        with pytest.raises(ToolError):
            grants.require_market(1)
        with pytest.raises(ToolError):
            grants.require_brand(6)
        assert grants.require_topic("7ai - brand watch") == "7AI - Brand Watch"
        with pytest.raises(ToolError):
            grants.require_topic("__all__")
    finally:
        grants.current.reset(token)


def test_site_wide_tools_hidden_and_refused():
    g = _restricted()
    offered = {t.name for t in tools.available_tools(g)}
    for name in ("search_news", "google_web_search", "judge_articles", "typed_judgment",
                 "check_sources", "check_page", "get_trust_signals"):
        assert name not in offered
        spec = tools.TOOLS[name]
        with pytest.raises(ToolError):
            dispatcher.apply_grants(spec, {}, g)
    assert "get_topic_articles" in offered and "get_market_vendors" in offered


def test_default_topic_filled_and_foreign_topic_refused():
    g = _restricted()
    spec = tools.TOOLS["get_topic_articles"]
    assert dispatcher.apply_grants(spec, {}, g)["topic"] == "Market Monitoring SOC Automation"
    assert dispatcher.apply_grants(spec, {"topic": "7ai - brand watch"}, g)["topic"] == "7AI - Brand Watch"
    with pytest.raises(ToolError):
        dispatcher.apply_grants(spec, {"topic": "EV Battery Cells"}, g)
    with pytest.raises(ToolError):
        dispatcher.apply_grants(spec, {"topic": "__all__"}, g)


def test_scope_argument_suppresses_default_topic():
    g = _restricted()
    spec = tools.TOOLS["get_social_posts"]
    out = dispatcher.apply_grants(spec, {"brand": "7AI"}, g)
    assert "topic" not in out


def test_every_offered_tool_is_scoped_for_a_restricted_account():
    """A tool a restricted account can see must either take a scope argument
    (checked where it is resolved) or be refused. Nothing may read the site."""
    g = _restricted()
    scoped = set(dispatcher._SCOPE_ARGS) | {"topic", "text", "request", "name", "entity", "arguments"}
    for spec in tools.available_tools(g):
        if spec.name in ("list_capabilities", "list_brands", "list_markets", "list_timelines", "list_entities",
                         "get_brand_perception", "get_brand_alerts", "get_app_ratings", "get_playbook",
                         "suggest_tool", "check_ai_tells"):
            continue  # list tools filter their output; the rest read nothing site-wide
        assert scoped & set(spec.properties), f"{spec.name} has no scope argument and is not site_wide"


def test_unrestricted_passthrough():
    spec = tools.TOOLS["search_news"]
    assert dispatcher.apply_grants(spec, {"query": "x"}, grants.EVERYTHING) == {"query": "x"}


def test_primary_flag_follows_the_accounts_own_vendor():
    """The site's primary brand (Dropzone AI on aisocnews) is not the main
    brand of a vendor account; its own vendor is, and that row comes first."""
    rows = [{"id": 5, "display_name": "Dropzone AI", "is_primary": True},
            {"id": 9, "display_name": "Prophet Security", "is_primary": False},
            {"id": 112, "display_name": "7AI", "is_primary": False}]
    tok = grants.current.set(_restricted())
    try:
        out = grants.own_brand_first([dict(r) for r in rows], "id")
    finally:
        grants.current.reset(tok)
    assert [r["display_name"] for r in out] == ["7AI", "Dropzone AI", "Prophet Security"]
    assert [r["is_primary"] for r in out] == [True, False, False]
    assert grants.own_brand_first([dict(r) for r in rows], "id") == rows   # unrestricted: unchanged
