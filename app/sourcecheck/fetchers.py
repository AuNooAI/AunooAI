"""The routes a page's text can come from, and the chain that tries them.

Order: stored text first when it passes the quality classifier, then a
direct fetch, then Firecrawl, then Bright Data. Each later route runs only
when the one before failed in a way it can fix: a 403, 429 or bot wall
goes on to Firecrawl and Bright Data; a 404 or 410 stops the chain; a
timeout is tried once more by the same route. A route that failed for a
URL in a lasting way in the last seven days is skipped (the store keeps
the attempts).

Every attempt, failed ones included, is a :class:`types.Capture`. The
direct fetcher runs :func:`urls.fetch_allowed` before any request, follows
at most five redirects, reads at most ``max_bytes`` and refuses non-HTML
content. Firecrawl and Bright Data are called through callables the host
hands in, so this module has no credentials of its own.
"""
from __future__ import annotations

import asyncio
import hashlib
import re
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Dict, List, Optional, Protocol, Tuple

from app.sourcecheck import extract as ex
from app.sourcecheck.redact import redact
from app.sourcecheck.types import Capture
from app.sourcecheck.urls import canonical, fetch_allowed

LASTING_FAILURE_DAYS = 7
MAX_REDIRECTS = 5
#: Status codes after which a later route may do better.
ESCALATE_STATUSES = frozenset({401, 403, 406, 429, 451, 503})
#: Status codes that settle the question: the page is gone.
FINAL_STATUSES = frozenset({404, 410})


def _hash(text: Optional[str]) -> Optional[str]:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest() if text else None


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# Transport: (url, timeout, max_bytes) → (status, final_url, html, markdown, headers)
Transport = Callable[[str, float, int], Awaitable[Tuple[Optional[int], Optional[str], Optional[str], Optional[str], Dict[str, str]]]]


class Fetcher(Protocol):
    name: str

    def available(self) -> bool: ...
    async def fetch(self, url: str, *, timeout: float, max_bytes: int) -> Capture: ...
    # Optional: ``applies(url) -> bool``. A route that serves one platform
    # (Bluesky's public API) answers False for every other URL and is skipped.


async def _finish(cap: Capture, *, html: Optional[str] = None, markdown: Optional[str] = None,
                  title_hint: Optional[str] = None, summary: Optional[str] = None, cap_chars: Optional[int] = None) -> Capture:
    """Extract and classify a fetched page into the capture. trafilatura is
    synchronous and slow on a large page, so it runs in a worker thread: this
    code runs inside the chat service's event loop."""
    if html:
        cap.html_hash = _hash(html)
        got = await asyncio.to_thread(ex.extract_html, html)
        if got.get("error"):
            cap.error = got["error"]
            cap.quality = "unchecked"
            return cap
        cap.extractor, cap.extractor_version = got.get("extractor"), got.get("extractor_version")
        cap.page_title = got.get("title") or title_hint
        cap.full_text = got.get("full")
        cap.body_text = got.get("body")
        if cap.full_text:
            cap.regions = {k: v for k, v in ex.mark_regions(cap.full_text, cap.page_title).items()}
    elif markdown is not None:
        cap.extractor, cap.extractor_version = "markdown", ex.EXTRACTOR_VERSION
        cap.full_text = markdown.replace("\x00", "").strip() or None
        if cap.full_text:
            first = next((ln.strip("# ").strip() for ln in cap.full_text.split("\n") if ln.strip()), None)
            cap.page_title = title_hint or first
            body, regions = ex.body_from_markdown(cap.full_text, cap.page_title)
            cap.body_text = body
            cap.regions = regions
    # Quality is judged on the whole text (the headline counts for the title
    # check), then the body length sets the floor: a page whose body is under
    # 500 characters once the furniture is gone grounds nothing.
    cap.quality = ex.classify(cap.full_text or cap.body_text, title=title_hint or cap.page_title, summary=summary,
                              cap=cap_chars)
    body_len = len((cap.body_text or "").strip())
    if cap.quality in ex.USABLE and body_len < ex.MIN_SHORT_USABLE_CHARS:
        cap.quality = "short"
    elif cap.quality == "usable" and body_len < ex.MIN_CHARS:
        cap.quality = "short_usable"
    cap.body_hash = _hash(cap.body_text)
    cap.chars = body_len
    if cap.quality in ("missing",) and cap.full_text and not cap.body_text:
        cap.error = cap.error or "extractor found no article text (navigation, paywall or consent page)"
    return cap


# ── stored text ───────────────────────────────────────────────────────────

@dataclass
class StoredFetcher:
    host: Any
    name: str = "stored"

    def available(self) -> bool:
        return True

    async def fetch(self, url: str, *, timeout: float = 0, max_bytes: int = 0, article=None,
                    summary: Optional[str] = None) -> Capture:
        started = time.monotonic()
        cap = Capture(url=url, canonical_url=canonical(url), method="stored", fetched_at=_now())
        if article is None:
            cap.error, cap.quality = "no article for this url", "missing"
            return cap
        text = await self.host.stored_text(article)
        if not text:
            cap.error, cap.quality = "no stored text", "missing"
            return cap
        looks_html = "<" in text[:2000] and ">" in text[:2000] and "</" in text
        if looks_html:
            await _finish(cap, html=text, title_hint=getattr(article, "title", None), summary=summary)
        else:
            await _finish(cap, markdown=text, title_hint=getattr(article, "title", None), summary=summary, cap_chars=65_000)
        cap.extractor = cap.extractor or "stored"
        cap.cost_ms = int((time.monotonic() - started) * 1000)
        return cap


# ── direct fetch ──────────────────────────────────────────────────────────

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
       "Chrome/126.0.0.0 Safari/537.36")


async def httpx_transport(url: str, timeout: float, max_bytes: int):
    import httpx
    headers = {"User-Agent": _UA,
               "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
               "Accept-Language": "en-US,en;q=0.9"}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=True, max_redirects=MAX_REDIRECTS,
                                 headers=headers) as client:
        async with client.stream("GET", url) as resp:
            ctype = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
            if ctype and not (ctype.startswith("text/") or "html" in ctype or ctype.endswith("+xml")):
                return resp.status_code, str(resp.url), None, None, {"content-type": ctype}
            buf = bytearray()
            async for chunk in resp.aiter_bytes():
                buf.extend(chunk)
                if len(buf) >= max_bytes:
                    break
            enc = resp.charset_encoding or "utf-8"
            try:
                text = buf.decode(enc, errors="replace")
            except LookupError:
                text = buf.decode("utf-8", errors="replace")
            return resp.status_code, str(resp.url), text, None, {"content-type": ctype}


@dataclass
class DirectFetcher:
    transport: Transport = httpx_transport
    guard: Callable[[str], Tuple[bool, str]] = fetch_allowed
    name: str = "direct"

    def available(self) -> bool:
        return True

    async def fetch(self, url: str, *, timeout: float, max_bytes: int, title_hint: Optional[str] = None,
                    summary: Optional[str] = None) -> Capture:
        started = time.monotonic()
        cap = Capture(url=url, canonical_url=canonical(url), method="direct", fetched_at=_now())
        ok, why = self.guard(url)
        if not ok:
            cap.error, cap.quality = f"not fetched: {why}", "missing"
            return cap
        try:
            status, final_url, html, markdown, headers = await self.transport(url, timeout, max_bytes)
        except asyncio.TimeoutError:
            cap.error, cap.retryable, cap.quality = f"timeout after {timeout:.0f}s", True, "missing"
            return cap
        except Exception as e:  # noqa: BLE001
            name = type(e).__name__
            cap.error = redact(f"{name}: {e}")[:300]
            cap.retryable = "Timeout" in name or "Connect" in name or "Read" in name
            cap.quality = "missing"
            cap.cost_ms = int((time.monotonic() - started) * 1000)
            return cap
        cap.status, cap.final_url = status, final_url
        if html is None and markdown is None:
            cap.error = f"not a web page ({headers.get('content-type') or 'unknown type'})"
            cap.quality = "missing"
        elif status and status >= 400:
            cap.error = f"HTTP {status}"
            cap.retryable = status in (429, 500, 502, 503, 504)
            # Keep the page text: a 403 with a bot wall or a 404 page is evidence for liveness.
            await _finish(cap, html=html, markdown=markdown, title_hint=title_hint, summary=summary)
            if cap.quality in ex.USABLE:
                cap.quality = "missing"   # an error page never grounds a passage
        else:
            await _finish(cap, html=html, markdown=markdown, title_hint=title_hint, summary=summary)
        cap.cost_ms = int((time.monotonic() - started) * 1000)
        return cap


# ── Bluesky posts through the public AT Protocol API ──────────────────────

_BSKY_POST = re.compile(r"^https?://bsky\.app/profile/([^/]+)/post/([A-Za-z0-9]+)")


async def bsky_transport(url: str, timeout: float) -> Dict[str, Any]:
    """The post thread as JSON from public.api.bsky.app (no key, no login)."""
    import httpx
    m = _BSKY_POST.match(url)
    if not m:
        raise ValueError("not a bsky.app post url")
    handle, rkey = m.group(1), m.group(2)
    async with httpx.AsyncClient(timeout=timeout) as client:
        did = handle
        if not handle.startswith("did:"):
            r = await client.get("https://public.api.bsky.app/xrpc/com.atproto.identity.resolveHandle",
                                 params={"handle": handle})
            r.raise_for_status()
            did = r.json()["did"]
        r = await client.get("https://public.api.bsky.app/xrpc/app.bsky.feed.getPostThread",
                             params={"uri": f"at://{did}/app.bsky.feed.post/{rkey}", "depth": 0, "parentHeight": 0})
        if r.status_code == 404:
            return {"status": 404}
        r.raise_for_status()
        return {"status": 200, "thread": r.json().get("thread") or {}}


@dataclass
class BlueskyFetcher:
    """A Bluesky post's own text, from the public API. The web page at
    bsky.app is a JavaScript shell that a plain fetch reads as a 300-character
    stub, so without this route every Bluesky citation came back
    `unreachable` (briefing 26, 25 Oct 2026)."""
    transport: Callable[[str, float], Awaitable[Dict[str, Any]]] = bsky_transport
    name: str = "bluesky"

    def available(self) -> bool:
        return True

    def applies(self, url: str) -> bool:
        return bool(_BSKY_POST.match(url or ""))

    async def fetch(self, url: str, *, timeout: float, max_bytes: int, title_hint: Optional[str] = None,
                    summary: Optional[str] = None) -> Capture:
        started = time.monotonic()
        cap = Capture(url=url, canonical_url=canonical(url), method=self.name, fetched_at=_now())
        try:
            got = await self.transport(url, max(timeout, 10.0))
        except Exception as e:  # noqa: BLE001
            cap.error, cap.retryable, cap.quality = redact(f"{type(e).__name__}: {e}")[:300], True, "missing"
            cap.cost_ms = int((time.monotonic() - started) * 1000)
            return cap
        cap.status = got.get("status")
        post = ((got.get("thread") or {}).get("post") or {})
        record = post.get("record") or {}
        text = (record.get("text") or "").strip()
        if cap.status == 404 or (got.get("thread") or {}).get("notFound"):
            cap.error, cap.quality = "HTTP 404 (post not found)", "missing"
            return cap
        if not text:
            cap.error, cap.quality = "post has no text", "missing"
            return cap
        author = (post.get("author") or {})
        who = author.get("displayName") or author.get("handle") or ""
        # Link cards and quoted posts carry text a reader sees too.
        extra = []
        embed = post.get("embed") or {}
        ext = (embed.get("external") or {}) if isinstance(embed, dict) else {}
        for k in ("title", "description"):
            if ext.get(k):
                extra.append(str(ext[k]))
        full = text + ("\n\n" + "\n".join(extra) if extra else "")
        cap.page_title = f"{who}: {text[:80]}".strip(": ")
        cap.body_text = text
        cap.full_text = full
        cap.extractor, cap.extractor_version = "bluesky_api", "1"
        cap.body_hash = _hash(text)
        cap.chars = len(text)
        # A post is a short original by nature: 500 characters is not a floor here.
        cap.quality = "short_usable" if len(text) >= 40 else "short"
        cap.regions = {"title": [], "links": [], "furniture": []}
        cap.cost_ms = int((time.monotonic() - started) * 1000)
        return cap


# ── routes the host supplies as callables ─────────────────────────────────

@dataclass
class CallableFetcher:
    """Firecrawl or Bright Data behind a host-supplied coroutine:
    ``fn(url) -> {status?, html?|markdown?, final_url?, error?, retryable?, skipped?}``."""
    name: str
    fn: Callable[[str], Awaitable[Dict[str, Any]]]
    is_available: Callable[[], bool] = lambda: True
    provider: Optional[str] = None            # ledger provider key, when the route is metered
    host: Any = None

    def available(self) -> bool:
        try:
            return bool(self.is_available())
        except Exception:  # noqa: BLE001
            return False

    async def fetch(self, url: str, *, timeout: float, max_bytes: int, title_hint: Optional[str] = None,
                    summary: Optional[str] = None) -> Capture:
        started = time.monotonic()
        cap = Capture(url=url, canonical_url=canonical(url), method=self.name, fetched_at=_now())
        if self.provider and self.host is not None:
            why = self.host.reserve(self.provider)
            if why:
                cap.error, cap.quality = f"budget: {why}", "unchecked"
                return cap
        try:
            got = await asyncio.wait_for(self.fn(url), timeout=max(timeout, 30.0))
        except asyncio.TimeoutError:
            cap.error, cap.retryable, cap.quality = f"timeout after {max(timeout, 30.0):.0f}s", True, "missing"
            return cap
        except Exception as e:  # noqa: BLE001
            cap.error, cap.retryable, cap.quality = redact(f"{type(e).__name__}: {e}")[:300], True, "missing"
            return cap
        if got.get("skipped"):
            cap.error, cap.quality = str(got.get("error") or "route not configured"), "unchecked"
            return cap
        if got.get("error") and not (got.get("html") or got.get("markdown")):
            cap.error = redact(str(got["error"]))[:300]
            cap.retryable = bool(got.get("retryable"))
            cap.status = got.get("status")
            cap.quality = "missing"
            cap.cost_ms = int((time.monotonic() - started) * 1000)
            return cap
        cap.status, cap.final_url = got.get("status"), got.get("final_url")
        await _finish(cap, html=got.get("html"), markdown=got.get("markdown"), title_hint=title_hint, summary=summary,
                      cap_chars=got.get("cap"))
        cap.cost_ms = int((time.monotonic() - started) * 1000)
        return cap


# ── the chain ─────────────────────────────────────────────────────────────

def next_route_may_help(cap: Capture) -> bool:
    """Whether a later route should be tried after this attempt."""
    if cap.quality in ex.USABLE:
        return False
    if cap.status in FINAL_STATUSES:
        return False
    if cap.quality == "unchecked" and str(cap.error or "").startswith("budget"):
        return True
    return True


async def capture_chain(url: str, fetchers: List[Any], *, timeout: float, max_bytes: int, article=None,
                        summary: Optional[str] = None, title_hint: Optional[str] = None,
                        skip_methods: Optional[set] = None, take_fetch: Optional[Callable[[], bool]] = None) -> List[Capture]:
    """Run the routes in order until one yields usable text or the chain is
    settled. Returns every attempt."""
    attempts: List[Capture] = []
    skip = skip_methods or set()
    for f in fetchers:
        if f.name in skip:
            continue
        if not f.available():
            continue
        applies = getattr(f, "applies", None)
        if applies is not None and not applies(url):
            continue
        if f.name != "stored" and take_fetch is not None and not take_fetch():
            attempts.append(Capture(url=url, canonical_url=canonical(url), method=f.name, fetched_at=_now(),
                                    error="budget: document fetch budget spent", quality="unchecked"))
            break
        kw: Dict[str, Any] = {"timeout": timeout, "max_bytes": max_bytes}
        if f.name == "stored":
            kw.update({"article": article, "summary": summary})
        else:
            kw.update({"title_hint": title_hint, "summary": summary})
        cap = await f.fetch(url, **kw)
        attempts.append(cap)
        if cap.retryable and f.name != "stored" and "timeout" in (cap.error or ""):
            cap2 = await f.fetch(url, **kw)
            attempts.append(cap2)
            cap = cap2
        if not next_route_may_help(cap):
            break
    return attempts
