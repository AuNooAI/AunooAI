"""The callable routes (Firecrawl, Bright Data) and the chain's escalation rules, with fake callables."""
import asyncio

from app.sourcecheck.fetchers import CallableFetcher, DirectFetcher, StoredFetcher, capture_chain, next_route_may_help
from app.sourcecheck.host import FakeHost
from app.sourcecheck.pages import check_page
from tests.sourcecheck.conftest import page


def run(coro):
    return asyncio.run(coro)


def _callable(name, fn, **kw):
    return CallableFetcher(name, fn, **kw)


def test_a_blocked_direct_fetch_escalates_to_the_next_route(host):
    calls = []

    async def firecrawl(url):
        calls.append(url)
        return {"status": 200, "html": page("article_with_sidebar.html")}
    host.fetchers = lambda: [StoredFetcher(host), *host_direct(host), _callable("firecrawl", firecrawl)]
    rec = run(check_page("https://blocked.example/story", host=host))
    assert calls == ["https://blocked.example/story"]
    assert [a.method for a in rec.attempts if a.method != "stored"] == ["direct", "firecrawl"]
    assert rec.capture.method == "firecrawl" and rec.quality in ("usable", "short_usable")
    assert rec.liveness == "live"        # the route that got the page decides liveness


def test_a_404_stops_the_chain(host):
    calls = []

    async def firecrawl(url):
        calls.append(url)
        return {"status": 200, "html": "<html><body><p>should not be asked</p></body></html>"}
    host.fetchers = lambda: [StoredFetcher(host), *host_direct(host), _callable("firecrawl", firecrawl)]
    rec = run(check_page("https://healthwire.example/gone", host=host))
    assert calls == [] and rec.liveness == "dead"


def test_an_unconfigured_route_is_skipped_and_a_refused_budget_is_unchecked(host):
    async def never(url):
        raise AssertionError("must not be called")
    host.denied_providers["brightdata_web"] = "daily budget spent"

    async def bd(url):
        raise AssertionError("budget should stop this call")
    host.fetchers = lambda: [StoredFetcher(host), *host_direct(host),
                             _callable("firecrawl", never, is_available=lambda: False),
                             _callable("brightdata", bd, provider="brightdata_web", host=host)]
    rec = run(check_page("https://blocked.example/story", host=host))
    methods = [(a.method, a.quality, (a.error or "")[:20]) for a in rec.attempts]
    assert ("brightdata", "unchecked", "budget: daily budget") in methods
    assert not any(m == "firecrawl" for m, _, _ in methods)


def test_a_route_error_and_a_markdown_route(host):
    async def firecrawl(url):
        return {"error": "firecrawl returned no page", "retryable": True}

    async def bd(url):
        return {"markdown": "# Oviva raises funding\n\n" + "Oviva said it had raised 60 million euros to extend its programme. " * 20, "cap": 65000}
    host.fetchers = lambda: [StoredFetcher(host), *host_direct(host), _callable("firecrawl", firecrawl), _callable("brightdata", bd)]
    rec = run(check_page("https://blocked.example/story", host=host))
    assert [a.method for a in rec.attempts if a.method != "stored"] == ["direct", "firecrawl", "brightdata"]
    assert rec.capture.method == "brightdata" and rec.capture.extractor == "markdown" and rec.usable()


def test_next_route_rules():
    from app.sourcecheck.types import Capture
    c = Capture(url="u", canonical_url="u", method="direct", fetched_at="2026-01-01T00:00:00Z", status=403, quality="missing")
    assert next_route_may_help(c)
    c.status, c.quality = 404, "missing"
    assert not next_route_may_help(c)
    c.status, c.quality = 200, "usable"
    assert not next_route_may_help(c)


def host_direct(host):
    """The fake host's direct fetcher, reused beside custom callable routes."""
    return [f for f in FakeHost.fetchers(host) if f.name == "direct"]
