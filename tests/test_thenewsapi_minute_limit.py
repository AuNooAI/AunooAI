"""TheNewsAPI's 30-a-minute limit must not pause the shared key until midnight.

On 2026-10-30 every site sat paused for a day at a time because a 429 with
code ``rate_limit_reached`` (the per-minute limit) was read as daily quota
exhaustion, while the daily allowance had 9,844 of 10,000 requests left.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from app.services import shared_ledger as sl

MINUTE = {"error": {"code": "rate_limit_reached", "message": "The rate limit for this account has been reached."}}
DAILY = {"error": {"code": "usage_limit_reached", "message": "The usage limit for this plan has been reached."}}
OK = {"meta": {"found": 1, "returned": 1, "limit": 3, "page": 1},
      "data": [{"uuid": "u1", "title": "t", "url": "https://example.com/a", "snippet": "s",
                "published_at": "2026-10-30T10:00:00.000000Z", "source": "example.com"}]}


@pytest.fixture
def ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("AUNOO_SHARED_LEDGER_PATH", str(tmp_path / "ledger.sqlite"))
    monkeypatch.setenv("AUNOO_TENANT_NAME", "t-test")
    sl._default = None
    yield sl.get_ledger()
    sl._default = None


def _collector(monkeypatch, answers):
    from app.collectors import thenewsapi_collector as mod
    monkeypatch.setenv("PROVIDER_THENEWSAPI_API_KEY", "k-thenewsapi")
    monkeypatch.setenv("PROVIDER_THENEWSAPI_KEY", "k-thenewsapi")
    replies = list(answers)
    calls = []

    async def fake_get_json(session, url, params=None, **kw):
        calls.append(dict(params or {}))
        status, body = replies.pop(0)
        return status, body, {}

    class _S:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    sleeps = []

    async def fake_sleep(s):
        sleeps.append(s)

    monkeypatch.setattr(mod, "get_json", fake_get_json)
    monkeypatch.setattr(mod, "_session", lambda: _S())
    monkeypatch.setattr(mod.asyncio, "sleep", fake_sleep)
    return mod.TheNewsAPICollector(), calls, sleeps


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def _until(ledger):
    return ledger.exhausted_until("thenewsapi", "k-thenewsapi")


def test_minute_limit_waits_and_retries(monkeypatch, ledger):
    col, calls, sleeps = _collector(monkeypatch, [(429, MINUTE), (200, OK)])
    res = _run(col.collect("q", "T", max_results=3))
    assert len(calls) == 2 and sleeps == [61]
    assert len(res.items) == 1 and not res.failed
    assert _until(ledger) is None


def test_minute_limit_twice_pauses_one_minute_not_a_day(monkeypatch, ledger):
    col, calls, sleeps = _collector(monkeypatch, [(429, MINUTE), (429, MINUTE)])
    _run(col.collect("q", "T", max_results=3))
    until = _until(ledger)
    assert until is not None
    assert until - datetime.now(timezone.utc) <= timedelta(seconds=70)


def test_daily_limit_still_pauses_to_end_of_day(monkeypatch, ledger):
    col, calls, sleeps = _collector(monkeypatch, [(402, DAILY)])
    _run(col.collect("q", "T", max_results=3))
    until = _until(ledger)
    assert until is not None and (until.hour, until.minute) == (0, 0)
    assert sleeps == []
