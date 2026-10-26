"""paid_call_guard: paid calls with no collector of their own are counted in
the shared ledger, refused while the key is paused, and pause the key on every
site when the provider says stop."""

import asyncio
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app.services import paid_call_guard as g
from app.services import shared_ledger


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    led = shared_ledger.SharedLedger(str(tmp_path / "ledger.sqlite"))
    monkeypatch.setattr(shared_ledger, "_default", led)
    return led


def _pause_left(led, provider, key):
    with led._connect() as conn:
        row = led._row(conn, provider, shared_ledger.key_fingerprint(key))
    until = shared_ledger._parse(row["quota_exhausted_until"]) if row else None
    return (until - datetime.now(timezone.utc)) if until else None


def test_counts_and_allows_without_budget(ledger):
    assert g.refuse("opoint", "k1") is None
    assert g.refuse("opoint", "k1") is None
    with ledger._connect() as conn:
        assert ledger._row(conn, "opoint", shared_ledger.key_fingerprint("k1"))["used"] == 2


def test_no_key_is_not_counted(ledger):
    assert g.refuse("opoint", None) is None
    g.report("opoint", None, status=429)


def test_rate_limit_pauses_fifteen_minutes(ledger):
    g.report("google_cse", "k", status=429, body="Quota exceeded for quota metric 'Queries'")
    left = _pause_left(ledger, "google_cse", "k")
    assert timedelta(minutes=14) < left <= timedelta(minutes=15)
    assert "paused" in g.refuse("google_cse", "k")
    assert g.refuse("google_cse", "other-key") is None  # another key is unaffected


def test_no_credits_pauses_six_hours(ledger):
    g.report("firecrawl", "k", status=402, body={"error": "Insufficient credits"})
    assert timedelta(hours=5, minutes=59) < _pause_left(ledger, "firecrawl", "k") <= timedelta(hours=6)


def test_retry_after_wins(ledger):
    g.report("opoint", "k", status=429, retry_after=60)
    assert _pause_left(ledger, "opoint", "k") <= timedelta(seconds=60)


def test_ordinary_errors_do_not_pause(ledger):
    g.report("opoint", "k", status=500, body="internal error")
    g.report("opoint", "k", status=404, body="not found")
    assert g.refuse("opoint", "k") is None


def test_broken_ledger_never_blocks(monkeypatch):
    class Broken:
        def reserve(self, *a, **k):
            raise OSError("disk gone")

    monkeypatch.setattr(shared_ledger, "_default", Broken())
    assert g.refuse("opoint", "k") is None
    g.report("opoint", "k", status=429)  # must not raise


def test_guarded_firecrawl(ledger):
    class App:
        calls = 0

        def scrape(self, url, **kw):
            App.calls += 1
            return {"markdown": url}

        other = "passes through"

    app = g.GuardedFirecrawl(App(), "fk")
    assert app.scrape("u", formats=["markdown"]) == {"markdown": "u"}
    assert app.other == "passes through"
    g.report("firecrawl", "fk", status=402)
    with pytest.raises(g.PaidCallRefused):
        app.scrape("u")
    assert App.calls == 1


def test_httpx_hooks(ledger):
    answers = iter([httpx.Response(200, json={"ok": 1}), httpx.Response(429, text="rate limit")])
    transport = httpx.MockTransport(lambda request: next(answers))

    async def run():
        async with httpx.AsyncClient(transport=transport, event_hooks=g.httpx_hooks("openwebninja", "ok")) as c:
            assert (await c.get("https://api.example/a")).status_code == 200
            assert (await c.get("https://api.example/b")).status_code == 429
            with pytest.raises(g.PaidCallRefused):
                await c.get("https://api.example/c")

    asyncio.run(run())
    assert _pause_left(ledger, "openwebninja", "ok") is not None


def test_closed_service_is_refused_without_a_key_or_ledger(monkeypatch):
    from datetime import date
    monkeypatch.setitem(g.CLOSED_FROM, "google_cse", date(2000, 1, 1))
    assert "closed" in g.refuse("google_cse", "k")
    assert "closed" in g.refuse("google_cse", None)
    monkeypatch.setitem(g.CLOSED_FROM, "google_cse", date(2999, 1, 1))
    assert g.refuse("google_cse", None) is None


def test_mcp_web_search_offered_with_bright_data_alone(monkeypatch):
    from app.mcp_access import config, tools
    for k in ("GOOGLE_API_KEY", "GOOGLE_SEARCH_API_KEY", "GOOGLE_CSE_ID", "GOOGLE_SEARCH_ENGINE_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("BRIGHTDATA_MCP_TOKEN", "t")
    spec = tools.TOOLS["google_web_search"] if hasattr(tools, "TOOLS") else None
    assert config.web_search_configured()
    if spec is not None:
        assert spec.method == "web_search" and tools._offered(spec)
