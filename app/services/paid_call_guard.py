"""One check before, and one report after, a paid call that has no collector.

The collectors (NewsAPI, NewsData, Xpoz search and the rest) go through
``QuotaGuard``. Several paid calls did not: Firecrawl outside source checks,
Google Custom Search, OpenWebNinja (Glassdoor ratings), Opoint and Xpoz
profile lookups. Nothing counted them, and a provider saying "out of
credits" to one of them paused nothing, so every site kept calling.

    why = paid_call_guard.refuse("firecrawl", key)
    if why: ... skip the call, log ``why`` ...
    ... send the request ...
    paid_call_guard.report("firecrawl", key, status=resp.status_code, body=body)

``refuse`` claims one unit in the host-wide ledger
(``_shared/collector_ledger.sqlite``). It refuses only when the key is paused
or a budget for the provider in ``_shared/quota_policy.json`` is spent; with
no budget there it counts and allows. ``report`` pauses the key for every
site when the answer means stop: 15 minutes for a rate limit (HTTP 429), 6
hours for used-up credits (HTTP 402 or a usage-limit message), so a top-up
takes effect the same day. A Retry-After from the provider wins. Both fail
open: a broken ledger never stops a call.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timezone
from typing import Any, Optional

logger = logging.getLogger(__name__)

RATE_LIMIT_PAUSE_S = 15 * 60
NO_CREDITS_PAUSE_S = 6 * 3600

# The phrases provider_quota.looks_exhausted uses, plus the ones Firecrawl and
# Google send. Kept here because importing provider_quota first pulls in every
# collector, which imports it back (a circular import outside the app).
_STOP_PHRASES = ("rate limit", "ratelimit", "too many requests", "usage limit", "api credits",
                 "insufficient credits", "quota", "limit reached", "payment required")


def _means_stop(status: Optional[int], body: Any) -> bool:
    if status in (402, 429):
        return True
    if status is not None and status < 400:
        return False
    low = str(body or "").lower()
    return any(p in low for p in _STOP_PHRASES)


#: Services that stop answering on a known date. Google announced that the
#: Custom Search JSON API closes on 1 January 2027; from then on Bright Data
#: answers web searches alone (auspex_tools.web_search tries it first).
CLOSED_FROM = {"google_cse": date(2027, 1, 1)}


def refuse(provider: str, key: Optional[str], *, units: int = 1) -> Optional[str]:
    """Why this call must not be sent, or None to send it."""
    closed = CLOSED_FROM.get(provider)
    if closed and datetime.now(timezone.utc).date() >= closed:
        return f"{provider}: the service closed on {closed:%d %b %Y}"
    if not key:
        return None
    try:
        from app.services.shared_ledger import get_ledger

        res = get_ledger().reserve(provider, key, units=units)
    except Exception as exc:  # noqa: BLE001
        logger.warning("quota ledger unavailable for %s: %s", provider, exc)
        return None
    if res.ok:
        return None
    why = {"exhausted": "key paused after the provider said its credits are used up",
           "budget": "daily budget spent across all sites",
           "share": "this site's share of the budget spent"}.get(res.reason, res.reason)
    return f"{provider}: {why}"


def report(provider: str, key: Optional[str], *, status: Optional[int] = None,
           body: Any = None, retry_after: Optional[float] = None) -> None:
    """Pause the key on every site when the answer means the credits are gone."""
    if not key:
        return
    try:
        if not _means_stop(status, body):
            return
        if not retry_after:
            retry_after = RATE_LIMIT_PAUSE_S if status == 429 else NO_CREDITS_PAUSE_S
        from app.services.shared_ledger import get_ledger

        until = get_ledger().record_response(provider, key, "quota", retry_after_seconds=retry_after,
                                             detail=f"HTTP {status}: {str(body)[:200]}")
        logger.warning("%s says its credits are used up; paused on every site until %s", provider, until)
    except Exception as exc:  # noqa: BLE001
        logger.warning("could not record %s quota answer: %s", provider, exc)


class PaidCallRefused(RuntimeError):
    """A paid call the ledger refused. Raised where callers already catch errors."""


FirecrawlRefused = PaidCallRefused


def httpx_hooks(provider: str, key: Optional[str]) -> dict:
    """``event_hooks`` for an ``httpx.AsyncClient`` that talks to one paid API.

    Every request through the client claims a unit first (and raises
    PaidCallRefused when refused); every non-2xx answer goes to ``report``.
    """

    async def on_request(request: Any) -> None:
        why = refuse(provider, key)
        if why:
            raise PaidCallRefused(why)

    async def on_response(response: Any) -> None:
        if response.status_code < 400:
            return
        try:
            await response.aread()
            body = response.text
        except Exception:  # noqa: BLE001
            body = ""
        retry = response.headers.get("retry-after")
        report(provider, key, status=response.status_code, body=body,
               retry_after=float(retry) if retry and retry.isdigit() else None)

    return {"request": [on_request], "response": [on_response]}


class GuardedFirecrawl:
    """A Firecrawl SDK client whose ``scrape`` goes through the ledger.

    research.py, bulk_research.py and url_lookup_service.py call the SDK's
    ``scrape`` in five places; wrapping the client where it is built covers
    all of them. Everything else passes straight through to the client.
    """

    def __init__(self, app: Any, key: Optional[str]):
        self._app = app
        self._key = key

    def scrape(self, *args: Any, **kwargs: Any) -> Any:
        why = refuse("firecrawl", self._key)
        if why:
            raise PaidCallRefused(why)
        try:
            return self._app.scrape(*args, **kwargs)
        except Exception as exc:
            status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
            report("firecrawl", self._key, status=status if isinstance(status, int) else None, body=str(exc))
            raise

    def __getattr__(self, name: str) -> Any:
        return getattr(self._app, name)
