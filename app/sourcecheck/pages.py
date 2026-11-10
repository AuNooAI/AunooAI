"""The page layer: one URL in, one :class:`PageRecord` out.

resolve → capture → extract → identity, liveness, quality. Keyed by the
canonical URL. A usable capture younger than ``TEXT_TTL`` is reused; a
liveness answer younger than ``LIVENESS_TTL`` is reused; ``fresh=True``
forces a fetch. Every attempt is stored, failures included, before the
record is returned.
"""
from __future__ import annotations

import time
from datetime import timedelta
from typing import Any, Dict, List, Optional

from app.sourcecheck import extract as ex
from app.sourcecheck import methods as me
from app.sourcecheck.checks import Identity, Liveness, Origin, Quality, Reputation
from app.sourcecheck.fetchers import LASTING_FAILURE_DAYS, capture_chain
from app.sourcecheck.types import Budget, Capture, PageRecord, USABLE_QUALITIES
from app.sourcecheck.urls import canonical, is_wrapper, unwrap

TEXT_TTL = timedelta(days=30)
LIVENESS_TTL = timedelta(hours=24)


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _variants(url: str) -> List[str]:
    """Spellings an alias table may hold: with and without www, scheme, slash."""
    c = canonical(url)
    out = {url, c}
    for base in (url, c):
        for scheme in ("http://", "https://"):
            for prefix in ("", "www."):
                rest = base.split("://", 1)[-1]
                rest_nw = rest[4:] if rest.startswith("www.") else rest
                out.add(f"{scheme}{prefix}{rest_nw}")
                out.add(f"{scheme}{prefix}{rest_nw}".rstrip("/"))
    return sorted(out)


async def enrich_page(rec: PageRecord, *, host, methods: Optional[List[str]] = None) -> PageRecord:
    """Run the enabled enrichers (outlet reputation via saas, AI-tells scan of
    the body) and record their findings on the page. Never changes a verdict."""
    names = me.enrichers(me.enabled(methods))
    if "mbfc_reputation" in names:
        try:
            data = await me.ENRICHERS["mbfc_reputation"]().enrich(host, rec)
        except Exception as e:  # noqa: BLE001
            data = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        f = Reputation().run(rec, data)
        rec.reputation = f.outcome
        rec.findings.append(f)
    if "ai_tells" in names:
        try:
            data = await me.ENRICHERS["ai_tells"]().enrich(host, rec)
        except Exception as e:  # noqa: BLE001
            data = {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        f = Origin().run(rec, data)
        rec.origin = f.outcome
        rec.findings.append(f)
    return rec


async def check_page(url: str, *, host, budget: Optional[Budget] = None, run_id: Optional[int] = None,
                     take_fetch=None, fresh: Optional[bool] = None, printed_title: Optional[str] = None,
                     methods: Optional[List[str]] = None) -> PageRecord:
    budget = budget or Budget()
    fresh = budget.fresh if fresh is None else fresh
    store = host.store()
    rec = PageRecord(url=url, canonical_url=canonical(url), checked_at=_now())

    # 1. resolve
    target, wrapper_unopened = url, False
    if is_wrapper(url):
        inner = unwrap(url)
        if inner:
            target = inner
            rec.canonical_url = canonical(inner)
        else:
            wrapper_unopened = True
    article = await host.lookup_article(rec.canonical_url, _variants(target))
    rec.article_id = article.id if article else None
    rec.published = getattr(article, "published", None) if article else None
    rec.stored_title = getattr(article, "title", None) if article else None
    f_id = Identity().run(rec, article, wrapper_unopened)
    rec.identity = f_id.outcome
    rec.findings.append(f_id)

    # 2. capture, cache first
    attempts: List[Capture] = []
    cached: Optional[Capture] = None
    if not fresh:
        cached = await store.latest_capture(rec.canonical_url, max_age=TEXT_TTL, usable_only=True)
    reused_live: Optional[Capture] = None
    skip: Dict[str, str] = {}
    if cached is not None and cached.method != "stored":
        # A live capture younger than the text TTL answers liveness without a fetch.
        reused_live = cached
        rec.capture = cached
        rec.capture_id = cached.id
        rec.from_cache = True
        if article is not None:
            # The stored text is still the content of record (it is what our models
            # read), so it is read again: free, no network. The reused live text stays
            # a second place the passage finder looks.
            held = await capture_chain(target, [f for f in host.fetchers() if f.name == "stored"],
                                       timeout=budget.fetch_timeout_s, max_bytes=budget.max_bytes,
                                       article=article, summary=article.summary,
                                       title_hint=article.title or printed_title, skip_methods=set(), take_fetch=take_fetch)
            record = next((a for a in held if a.quality in USABLE_QUALITIES), None)
            if record is not None:
                record.run_id = run_id
                await store.add_capture(record)
                rec.capture = record
                rec.capture_id = record.id
                attempts = [record]
        rec.attempts = attempts + [cached]
    else:
        skip = dict(await store.recent_failures(rec.canonical_url, days=LASTING_FAILURE_DAYS))
        title_hint = (article.title if article else None) or printed_title
        summary = article.summary if article else None
        if cached is not None:
            # A usable stored-text capture exists: it is the content of record (it is what
            # our own models read). The direct route still runs, for liveness; its text is
            # a second place the passage finder looks, never a replacement.
            attempts = await capture_chain(target, [f for f in host.fetchers() if f.name == "direct"],
                                           timeout=budget.fetch_timeout_s, max_bytes=budget.max_bytes,
                                           article=article, summary=summary, title_hint=title_hint,
                                           skip_methods=set(skip), take_fetch=take_fetch)
            best = cached
        else:
            attempts = await capture_chain(target, host.fetchers(), timeout=budget.fetch_timeout_s,
                                           max_bytes=budget.max_bytes, article=article, summary=summary,
                                           title_hint=title_hint, skip_methods=set(skip), take_fetch=take_fetch)
            best = next((a for a in attempts if a.quality in USABLE_QUALITIES), None)
            if best is not None and best.method == "stored":
                # Stored text answers the content question and stays the content of
                # record: a live extraction can drop table rows and captions the stored
                # markdown holds (wileytest, 25 Oct 2026: five quotes in stored text,
                # none in the trafilatura body). The direct route still runs, for
                # liveness, and its text is a second place the passage finder looks.
                # It is free. No escalation to the paid routes when text is already held.
                live = await capture_chain(target, [f for f in host.fetchers() if f.name == "direct"],
                                           timeout=budget.fetch_timeout_s, max_bytes=budget.max_bytes,
                                           article=article, summary=summary, title_hint=title_hint,
                                           skip_methods=set(skip), take_fetch=take_fetch)
                attempts.extend(live)
        for a in attempts:
            a.run_id = run_id
            await store.add_capture(a)
        rec.attempts = attempts
        rec.capture = best
        rec.capture_id = best.id if best else None
        rec.from_cache = best is cached if best is not None else False

    # 3. page checks
    rec.page_title = (rec.capture.page_title if rec.capture else None) or next(
        (a.page_title for a in attempts if a.page_title), None) or (article.title if article else None)
    rec.final_url = next((a.final_url for a in attempts if a.final_url), None)
    f_live = Liveness().run(rec, attempts, recent=skip)
    if f_live.outcome == "stored_only" and reused_live is not None:
        f_live = Liveness().finding("live", "A live capture younger than the text TTL is reused.",
                                    capture_id=reused_live.id, fetched_at=reused_live.fetched_at)
    rec.liveness = f_live.outcome
    rec.findings.append(f_live)
    f_q = Quality().run(rec, rec.capture or (attempts[-1] if attempts else None))
    rec.quality = f_q.outcome
    rec.findings.append(f_q)
    return await enrich_page(rec, host=host, methods=methods)
