"""News tips: accepting one puts its link on the market's pages.

A tip from the public form was stored and mailed to the editors, and that
was all. The one tip that became an article before this (Simbian's benchmark,
31 Aug 2026) was inserted by hand. Accepting a tip now does what a collector
does for a page it found itself:

1. fetch the link and keep its text;
2. store it as an article, credited to the vendor when the page is on a
   tracked vendor's own site;
3. enter it in the market's list, with the editor's decision on the row in
   place of the market question's (the editor has overruled or pre-empted it,
   as an Accept in the review queue does);
4. have the post review read it and the extractors record its events
   (:func:`market_review.read_article_now`), the same two steps the nightly
   run makes.

A tip whose link the market already holds is closed without a fetch, and
:func:`close_covered` does that for every open tip whenever the tab is
opened, so a tip a collector has since caught up with does not wait for a
person.
"""

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from urllib.parse import urlsplit, urlunsplit

from sqlalchemy import text

logger = logging.getLogger(__name__)

ORIGIN = "tip"
METHOD = "manual"

# How a tip's link is compared with a stored article: without its fragment
# and without a trailing slash.
_SAME_LINK = "rtrim(split_part({a}, '#', 1), '/') = rtrim(split_part({b}, '#', 1), '/')"


# Query parameters that say who shared a link or which campaign it came from,
# not which page it is. LinkedIn's ``rcm`` identifies the member who copied
# the link; none of it belongs in a stored address shown on a public page.
_TRACKING = {"rcm", "trk", "origin", "fbclid", "gclid", "mc_cid", "mc_eid",
             "highlightedupdateurn", "highlightedupdatetype", "ref", "ref_src"}


def _clean(url: str) -> str:
    """The link without its fragment and its tracking parameters. Other
    query parameters stay: some sites route on them."""
    from urllib.parse import parse_qsl, urlencode

    parts = urlsplit((url or "").strip())
    kept = [(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True)
            if k.lower() not in _TRACKING and not k.lower().startswith("utm_")]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(kept), ""))


def close_covered(conn, market_id: int) -> int:
    """Mark open tips accepted when the market already holds their link."""
    rows = conn.execute(text(f"""
        UPDATE market_news_tips t
           SET status = 'accepted', article_uri = ma.article_uri,
               handled_at = NOW(), handled_by = 'collection',
               outcome = jsonb_build_object('already_held', true)
          FROM bw_market_articles ma
         WHERE t.market_id = :m AND t.status = 'new' AND t.spam_reason IS NULL
           AND ma.market_id = t.market_id
           AND {_SAME_LINK.format(a='ma.article_uri', b='t.url')}
        RETURNING t.id"""), {"m": int(market_id)}).fetchall()
    conn.commit()
    return len(rows)


def list_tips(conn, market_id: int, *, handled_days: int = 30) -> Dict[str, Any]:
    """Open tips, oldest first, and the ones handled lately with what the
    read made of each."""
    closed = close_covered(conn, market_id)
    rows = conn.execute(text("""
        SELECT t.id, t.created_at, t.url, t.note, t.email, t.status,
               t.article_uri, t.handled_at, t.handled_by, t.outcome,
               ma.review_verdict, ma.review_kind, ma.review_headline
          FROM market_news_tips t
          LEFT JOIN bw_market_articles ma ON ma.market_id = t.market_id
                                         AND ma.article_uri = t.article_uri
         WHERE t.market_id = :m AND t.spam_reason IS NULL
           AND (t.status = 'new'
                OR t.handled_at >= NOW() - make_interval(days => :d))
         ORDER BY (t.status = 'new') DESC,
                  CASE WHEN t.status = 'new' THEN t.created_at END ASC,
                  t.handled_at DESC"""),
        {"m": int(market_id), "d": int(handled_days)}).mappings().all()
    return {"items": [dict(r) for r in rows], "closed_as_covered": closed}


def _tip(conn, market_id: int, tip_id: int) -> Dict[str, Any]:
    row = conn.execute(text("""
        SELECT * FROM market_news_tips
         WHERE id = :i AND market_id = :m AND spam_reason IS NULL"""),
        {"i": int(tip_id), "m": int(market_id)}).mappings().first()
    if not row:
        raise ValueError("no such news tip")
    if row["status"] != "new":
        raise ValueError(f"this tip was already {row['status']}")
    return dict(row)


def decline(conn, market_id: int, tip_id: int, who: str) -> Dict[str, Any]:
    _tip(conn, market_id, tip_id)
    conn.execute(text("""
        UPDATE market_news_tips
           SET status = 'declined', handled_at = NOW(), handled_by = :w
         WHERE id = :i"""), {"i": int(tip_id), "w": (who or "")[:120]})
    conn.commit()
    return {"ok": True, "id": int(tip_id), "status": "declined"}


def _spellings(url: str) -> List[str]:
    """The link as stored with or without its trailing slash. An exact match
    on these uses the index; the SQL comparison above would scan."""
    bare = url.rstrip("/")
    return [url, bare, bare + "/"]


def _held_uri(conn, market_id: int, url: str) -> Optional[str]:
    return conn.execute(text("""
        SELECT article_uri FROM bw_market_articles
         WHERE market_id = :m AND article_uri = ANY(:u) LIMIT 1"""),
        {"m": int(market_id), "u": _spellings(url)}).scalar()


def _stored_uri(conn, url: str) -> Optional[str]:
    return conn.execute(text("SELECT uri FROM articles WHERE uri = ANY(:u) LIMIT 1"),
                        {"u": _spellings(url)}).scalar()


def _finish(conn, tip_id: int, who: str, uri: str, outcome: Dict[str, Any]) -> None:
    conn.execute(text("""
        UPDATE market_news_tips
           SET status = 'accepted', article_uri = :u, handled_at = NOW(),
               handled_by = :w, outcome = CAST(:o AS JSONB)
         WHERE id = :i"""),
        {"i": int(tip_id), "u": uri, "w": (who or "")[:120],
         "o": json.dumps(outcome, default=str)})
    conn.commit()


def _enter(conn, market_id: int, uri: str, topic: str, who: str) -> None:
    """Put a stored article in the market's list on the editor's say-so,
    and clear a refusal the market question gave it earlier."""
    verdict = {"accepted": True, "engine": "operator", "entered_by": "news_tip",
               "topic": topic, "by": who,
               "read_at": datetime.now(timezone.utc).isoformat()}
    from app.services.market_corpus import TITLE_WEIGHT

    conn.execute(text("""
        INSERT INTO bw_market_articles
            (market_id, article_uri, matched_terms, title_terms, body_terms,
             score, method, origin)
        VALUES (:m, :uri, '{}', 1, 0, :score, :method, :origin)
        ON CONFLICT (market_id, article_uri) DO NOTHING"""),
        {"m": int(market_id), "uri": uri, "score": TITLE_WEIGHT,
         "method": METHOD, "origin": ORIGIN})
    conn.execute(text("""
        UPDATE bw_market_articles
           SET review_check = COALESCE(review_check, '{}'::jsonb)
                              || jsonb_build_object('relevance', CAST(:v AS JSONB))
         WHERE market_id = :m AND article_uri = :uri"""),
        {"m": int(market_id), "uri": uri, "v": json.dumps(verdict)})
    conn.execute(text("""DELETE FROM bw_market_refusals
                          WHERE market_id = :m AND article_uri = :uri"""),
                 {"m": int(market_id), "uri": uri})


def _credit_owner(conn, market_id: int, uri: str, title: str, summary: str) -> Optional[int]:
    """Credit a page on a tracked vendor's own site to that vendor, as
    ``market_corpus.attribute_owned_pages`` does for a page a collector
    found. Returns the vendor, or None for a third party's page."""
    from app.services import market_corpus as mcorp
    from app.services.market_collect import _categorize

    domains = mcorp._domain_brands(conn, market_id)
    host = mcorp._host(uri)
    domain = next((d for d in sorted(domains, key=len, reverse=True)
                   if host == d or host.endswith("." + d)), None)
    if not domain:
        return None
    brand_id = domains[domain]
    conn.execute(text("""UPDATE articles SET bias_source = :tag
                          WHERE uri = :uri AND bias_source IS NULL"""),
                 {"tag": f"owned:{domain}", "uri": uri})
    cats = _categorize(title or "", summary or "")
    conn.execute(text("""
        INSERT INTO bw_article_categories
            (article_uri, brand_id, category, classification_method, confidence)
        SELECT :uri, :bid, :cat, :method, 1.0
         WHERE NOT EXISTS (SELECT 1 FROM bw_article_categories x
                            WHERE x.article_uri = :uri AND x.brand_id = :bid)"""),
        {"uri": uri, "bid": brand_id,
         "cat": cats[0] if cats else "Product & Innovation",
         "method": mcorp.OWNED_DOMAIN_METHOD})
    mcorp._link_entity(conn, uri, brand_id, domain, method="domain")
    return int(brand_id)


async def accept(market_id: int, tip_id: int, who: str) -> Dict[str, Any]:
    """Store the tip's link as a market article. Returns ``uri`` and
    ``read`` (True when the caller should now run :func:`read_and_record`).

    Raises ``ValueError`` with a sentence for the editor when the tip cannot
    be accepted: already handled, or the page could not be read. A page that
    cannot be read leaves the tip open.
    """
    import asyncio

    from app.collectors import vendor_web_collector as vw
    from app.database import get_database_instance
    from app.services import market_collect as mcol

    def _before() -> Dict[str, Any]:
        conn = get_database_instance()._temp_get_connection()
        try:
            tip = _tip(conn, market_id, tip_id)
            url = _clean(tip["url"])
            held = _held_uri(conn, market_id, url)
            if held:
                _finish(conn, tip_id, who, held, {"already_held": True})
                return {"done": {"ok": True, "id": tip_id, "uri": held,
                                 "already_held": True, "read": False}}
            topic = conn.execute(text("""
                SELECT COALESCE(config->'collection'->>'topic_name',
                                'Market Monitoring ' || name)
                  FROM bw_markets WHERE id = :m"""), {"m": int(market_id)}).scalar() or ""
            return {"url": url, "topic": topic, "stored": _stored_uri(conn, url)}
        finally:
            conn.close()

    start = await asyncio.to_thread(_before)
    if start.get("done"):
        return start["done"]

    page = None
    if not start["stored"]:
        page = await vw.fetch_page(start["url"])
        if page.error or not (page.text or "").strip():
            raise ValueError("Could not read the page ("
                             + (page.error or "no text on it")
                             + "). The tip is still open.")

    def _store() -> Dict[str, Any]:
        conn = get_database_instance()._temp_get_connection()
        try:
            _tip(conn, market_id, tip_id)   # nobody handled it meanwhile
            if page is not None:
                uri = _clean(page.url or start["url"])
                # A redirect may land on a page the market already holds.
                held = _held_uri(conn, market_id, uri)
                if held:
                    _finish(conn, tip_id, who, held, {"already_held": True})
                    return {"ok": True, "id": tip_id, "uri": held,
                            "already_held": True, "read": False}
                body = page.text.strip()
                title = (page.title or body[:120]).strip()
                mcol.land_article(conn, uri=uri, title=title, summary=body[:1000],
                                  news_source=urlsplit(uri).hostname or "",
                                  published_at=None, topic=start["topic"],
                                  category="", bias_source=None)
                mcol.keep_full_text(conn, uri, body, start["topic"])
            else:
                uri = start["stored"]
            row = conn.execute(text("SELECT title, summary FROM articles WHERE uri = :u"),
                               {"u": uri}).mappings().first() or {}
            vendor = _credit_owner(conn, market_id, uri, row.get("title") or "",
                                   row.get("summary") or "")
            _enter(conn, market_id, uri, start["topic"], who)
            _finish(conn, tip_id, who, uri,
                    {"fetched": page is not None, "vendor_id": vendor, "reading": True})
            logger.info("news tip %s accepted by %s: %s (vendor %s)", tip_id, who, uri, vendor)
            return {"ok": True, "id": tip_id, "uri": uri, "vendor_id": vendor,
                    "already_held": False, "read": True}
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    return await asyncio.to_thread(_store)


async def read_and_record(market_id: int, tip_id: int, uri: str) -> Dict[str, Any]:
    """Have the accepted article read now and write what came of it on the
    tip, where the News tips tab shows it."""
    import asyncio

    from app.database import get_database_instance
    from app.services import market_review

    result = await market_review.read_article_now(market_id, uri)

    def _write() -> None:
        conn = get_database_instance()._temp_get_connection()
        try:
            conn.execute(text("""
                UPDATE market_news_tips
                   SET outcome = (COALESCE(outcome, '{}'::jsonb) - 'reading')
                                 || CAST(:r AS JSONB)
                 WHERE id = :i"""),
                {"i": int(tip_id), "r": json.dumps({
                    "read_as": result.get("read_as"),
                    "events": result.get("events") or [],
                    "error": result.get("error")}, default=str)})
            conn.commit()
        finally:
            conn.close()

    await asyncio.to_thread(_write)
    logger.info("news tip %s: read %s: %s", tip_id, uri, result)
    return result
