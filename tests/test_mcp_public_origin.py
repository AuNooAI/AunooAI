"""The connector answers on the site's app domain and on a market's news
domain (MCP_EXTRA_ORIGINS). Each is its own OAuth issuer and audience."""

import asyncio

import pytest

from app.mcp_access import config, oauth_service as svc
from app.middleware.mkintel_gate import allowed_for_mkintel


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("NORN_SECRET_KEY", "test-secret-test-secret-test-secret")
    monkeypatch.setenv("APP_URL", "https://bugfixing.aunoo.ai")
    monkeypatch.setenv("MCP_EXTRA_ORIGINS", "https://aisocnews.com, http://plain.example ,https://aisocnews.com/")
    monkeypatch.setenv("MCP_PUBLIC_ORIGIN", "https://aisocnews.com")


def _through_middleware(host):
    """What base_url() says inside a request carrying this Host header."""
    seen = {}

    async def app(scope, receive, send):
        seen["base"] = config.base_url()
        seen["token"] = svc.mint_access_token(username="v@example.com", client_id="c1")

    asyncio.run(config.PublicOriginMiddleware(app)(
        {"type": "http", "headers": [(b"host", host.encode())]}, None, None))
    return seen


def test_only_https_origins_from_the_list_count():
    assert config.extra_origins() == ("https://aisocnews.com",)
    assert config.origin_for_host("aisocnews.com") == "https://aisocnews.com"
    assert config.origin_for_host("AISOCNEWS.com") == "https://aisocnews.com"
    assert config.origin_for_host("evil.example") is None
    assert config.origin_for_host(None) is None


def test_request_on_the_news_domain_names_the_news_domain():
    assert _through_middleware("aisocnews.com")["base"] == "https://aisocnews.com"
    assert _through_middleware("bugfixing.aunoo.ai")["base"] == "https://bugfixing.aunoo.ai"
    assert _through_middleware("evil.example")["base"] == "https://bugfixing.aunoo.ai"
    assert config.base_url() == "https://bugfixing.aunoo.ai"      # nothing leaks out of the request


def test_a_token_from_one_domain_is_refused_on_the_other():
    news = _through_middleware("aisocnews.com")["token"]
    app_ = _through_middleware("bugfixing.aunoo.ai")["token"]
    assert svc.decode_access_token(app_)["sub"] == "v@example.com"   # app domain, as before
    assert svc.decode_access_token(news) is None                       # news token on the app domain
    tok = config._request_origin.set("https://aisocnews.com")
    try:
        assert svc.decode_access_token(news)["sub"] == "v@example.com"
        assert svc.decode_access_token(app_) is None
    finally:
        config._request_origin.reset(tok)


def test_customer_mail_names_the_news_domain(monkeypatch):
    assert config.customer_url() == "https://aisocnews.com"
    monkeypatch.setenv("MCP_PUBLIC_ORIGIN", "https://not-listed.example")
    assert config.customer_url() == "https://bugfixing.aunoo.ai"
    monkeypatch.delenv("MCP_EXTRA_ORIGINS")
    monkeypatch.setenv("MCP_PUBLIC_ORIGIN", "https://aisocnews.com")
    assert config.customer_url() == "https://bugfixing.aunoo.ai"


@pytest.mark.parametrize("path,ok", [
    ("/api/market-monitor/markets/2/report.html", True),
    ("/api/market-monitor/markets/2/feed.json", True),
    ("/api/market-monitor/markets/2/subscribe/help", True),
    ("/api/market-monitor/markets/2/vendors", False),
    ("/api/market-monitor/markets", False),
    ("/api/brand-watcher/stats", False),
])
def test_vendor_session_reaches_only_the_public_market_pages(path, ok):
    assert allowed_for_mkintel(path) is ok
