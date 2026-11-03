"""The market switch (global / Europe) on the market front page."""
from unittest import mock

from app.routes import market_monitor_routes as r
from app.services.market_report_html import _market_switch_nav

CFG = {"market_switch": [{"label": "Global", "market_id": 2},
                         {"label": "Europe", "market_id": 1,
                          "public_href": "https://example.test/europe"}]}


def test_no_switch_without_two_entries():
    assert r._market_switch_links({"id": 1, "config": {}}, days=30,
                                  signed_exp=None, full_view=False) == []
    assert _market_switch_nav([]) == ""


def test_signed_link_is_signed_again_for_the_other_market():
    with mock.patch.object(r, "_market_report_token", lambda m, e: f"tok{m}-{e}"):
        links = r._market_switch_links({"id": 1, "config": CFG}, days=7,
                                       signed_exp=99, full_view=False)
    assert links[0]["href"] == "/api/market-monitor/markets/2/report.html?days=7&exp=99&token=tok2-99"
    assert links[1]["current"] and not links[0]["current"]


def test_public_market_uses_public_address():
    links = r._market_switch_links({"id": 2, "is_public": True, "config": CFG}, days=30,
                                   signed_exp=None, full_view=False)
    assert links[1]["href"] == "https://example.test/europe"
    assert links[0]["href"].endswith("markets/2/report.html?days=30")


def test_nav_marks_the_current_scope():
    html = _market_switch_nav([{"label": "Global", "href": "/a", "current": False},
                               {"label": "Europe", "href": "/b", "current": True}])
    assert 'aria-label="Market scope"' in html
    assert '<a href="/b" aria-current="page">Europe</a>' in html
