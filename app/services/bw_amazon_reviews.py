"""Amazon product reviews for Brand Watcher.

Spec: docs/BRIGHTDATA_BRAND_MARKET_SOURCES.md ("Amazon product reviews").

A brand lists its products in ``bw_brands.config['amazon_targets']``, one entry
per product per Amazon store::

    {"asin": "B00ODRSN0A", "domain": "com",   "product": "Evolve 65"}
    {"asin": "B086KBXB3G", "domain": "co.uk", "product": "Evolve2 65"}

and turns the source on with ``"amazon"`` in ``extra_sources``.
``bw_official_sources.poll_official_sources`` triggers one Bright Data batch a day
per brand and lands its reviews a few polls later, once the batch is ready.

Pick one ASIN per product. Amazon pools the reviews of every colour and
connector variant of a product, and we ask for them pooled
(``variation_specific`` false), so two variants of one product would fetch the
same reviews twice.

Each call passes the review IDs we already hold as ``reviews_to_not_include``,
so a daily call returns only new reviews and costs little. The first call for a
product fetches up to :data:`FIRST_CALL_REVIEWS` older reviews as a baseline.

Like app reviews, we never store the reviewer's name. The call log, the monthly
record cap and the rating snapshots are shared with ``bw_app_reviews``
(store ``amazon``, app_id = ASIN, country = Amazon domain).
"""

from __future__ import annotations

import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

from app.services import bw_app_reviews as ar

logger = logging.getLogger(__name__)

STORE = "amazon"
NEWS_SOURCE = "Amazon"

#: Bright Data "Amazon Reviews", inputs confirmed from the dataset metadata on
#: 27 Oct 2026: url, max_reviews, reviews_to_not_include, variation_specific.
REVIEWS_DATASET = "gd_le8e811kzy4ggddlq"

#: Reviews asked for on a product's first call (the baseline) and on later
#: calls (new reviews only). At $2.50 per 1,000 records, 20 products cost about
#: $5 for the baseline.
FIRST_CALL_REVIEWS = 100
LATER_CALL_REVIEWS = 30

#: Review IDs sent back as reviews_to_not_include. The newest are enough: the
#: scraper reads newest first, so older IDs never come up again.
MAX_EXCLUDED_IDS = 500

#: Only reviews posted this recently go to the adverse-risk screen. Alerts are
#: windowed by when a risk is found, so screening a baseline of old reviews
#: would raise alerts today about complaints from years ago.
SCREEN_DAYS = 14

DOMAINS = ("com", "co.uk", "de", "fr", "it", "es", "nl", "se", "pl", "ca", "com.au",
           "co.jp", "in", "com.mx", "com.br", "ae", "sa", "sg", "com.tr", "com.be")


def _dataset() -> str:
    return os.getenv("BRIGHTDATA_AMAZON_REVIEWS_DATASET_ID", REVIEWS_DATASET)


def targets_for(cfg: Dict[str, Any]) -> List[Dict[str, str]]:
    """The brand's valid Amazon targets. Bad entries are logged and skipped."""
    out = []
    for t in (cfg or {}).get("amazon_targets") or []:
        if not isinstance(t, dict):
            continue
        asin = str(t.get("asin") or "").strip().upper()
        domain = str(t.get("domain") or "com").strip().lower().removeprefix("amazon.")
        if len(asin) != 10 or not asin.isalnum() or domain not in DOMAINS:
            logger.warning("amazon reviews: bad target skipped: %r", t)
            continue
        out.append({"store": STORE, "app_id": asin, "country": domain,
                    "product": str(t.get("product") or "").strip()})
    return out


def product_url(target: Dict[str, str]) -> str:
    return f"https://www.amazon.{target['country']}/dp/{target['app_id']}"


def review_uri(target: Dict[str, str], review_id: str) -> str:
    """Amazon's own page for one review."""
    return f"https://www.amazon.{target['country']}/gp/customer-reviews/{review_id}"


def known_review_ids(conn, target: Dict[str, str]) -> List[str]:
    rows = conn.execute(text("""
        SELECT split_part(uri, '/gp/customer-reviews/', 2)
        FROM articles
        WHERE news_source = :ns AND uri LIKE :prefix
          AND social_meta->>'asin' = :asin
        ORDER BY publication_date DESC NULLS LAST
        LIMIT :n
    """), {"ns": NEWS_SOURCE, "prefix": f"https://www.amazon.{target['country']}/gp/customer-reviews/%",
           "asin": target["app_id"], "n": MAX_EXCLUDED_IDS}).fetchall()
    return [r[0] for r in rows if r[0]]


_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august",
           "september", "october", "november", "december")


def _posted_day(value: Any) -> Optional[str]:
    """YYYY-MM-DD from Amazon's review date. The scraper returns the page's own
    words: "2 July 2020" on amazon.co.uk, "July 2, 2020" on amazon.com, sometimes
    after "Reviewed in the United Kingdom on". ISO dates pass through."""
    s = str(value or "").strip()
    if not s:
        return None
    iso = ar._review_day(s)
    if iso and iso[:4].isdigit() and iso[4] == "-":
        return iso
    m = re.search(r"(\d{1,2}) ([A-Za-z]+),? (\d{4})", s) or None
    if m and m.group(2).lower() in _MONTHS:
        d, mon, y = int(m.group(1)), _MONTHS.index(m.group(2).lower()) + 1, int(m.group(3))
    else:
        m = re.search(r"([A-Za-z]+) (\d{1,2}),? (\d{4})", s)
        if not m or m.group(1).lower() not in _MONTHS:
            return None
        d, mon, y = int(m.group(2)), _MONTHS.index(m.group(1).lower()) + 1, int(m.group(3))
    try:
        return datetime(y, mon, d).date().isoformat()
    except ValueError:
        return None


def _bool(value: Any) -> Optional[bool]:
    if isinstance(value, bool) or value is None:
        return value
    return str(value).strip().lower() in ("true", "1", "yes")


def map_review(rec: Dict[str, Any], target: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """One scraper record → the row ``_land_and_attribute`` expects."""
    if rec.get("error") or rec.get("error_code"):
        return None
    rid = str(rec.get("review_id") or "").strip()
    if not rid:
        return None
    body = str(rec.get("review_text") or "").strip()
    header = str(rec.get("review_header") or "").strip()
    rating = ar._rating(rec.get("rating"))
    stars = f" ({rating}/5)" if rating is not None else ""
    product = target.get("product") or str(rec.get("product_name") or "")[:60]
    headline = header or ar._head(body) or "Review"
    summary = f"{header}. {body}" if header and body else (body or header)
    meta = {
        "store": STORE,
        "asin": target["app_id"],
        "domain": target["country"],
        "product": product or None,
        "rating": rating,
        "verified": _bool(rec.get("is_verified")),
        "vine": _bool(rec.get("is_amazon_vine")),
        "helpful_count": rec.get("helpful_count"),
        "variant": rec.get("variant_name"),
        "review_country": rec.get("review_country"),
    }
    prod = f" {product}" if product else ""
    return {
        "title": f"Amazon review{prod}{stars}: {headline}"[:300],
        "summary": summary[:4000] or None,
        "url": review_uri(target, rid),
        "author": None,
        "published_at": _posted_day(rec.get("review_posted_date")),
        "sentiment": ar._sentiment(rating),
        "social_meta": {k: v for k, v in meta.items() if v is not None},
    }


def product_figures(records: List[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """The product's overall rating and review count, repeated on every record."""
    good = [r for r in records if not (r.get("error") or r.get("error_code"))]
    if not good:
        return None
    first = good[0]

    def _num(v, cast):
        try:
            return cast(v) if v is not None else None
        except (TypeError, ValueError):
            return None
    rating = _num(first.get("product_rating"), float)
    count = _num(first.get("product_rating_count"), int) or _num(first.get("product_reviews_number"), int)
    return {"rating": round(rating, 2) if rating is not None else None,
            "review_count": count, "downloads": None,
            "data": {"product_name": first.get("product_name"), "brand": first.get("brand"),
                     "fetched": len(good)}}


#: How long a triggered batch may run before we give up on it and trigger
#: again. One product took over seven minutes on 27 Oct 2026.
PENDING_MAX = timedelta(hours=6)


def _target_for(rec: Dict[str, Any], by_asin: Dict[str, Dict[str, str]],
                by_url: Dict[str, Dict[str, str]]) -> Optional[Dict[str, str]]:
    """Which target a batch record belongs to: Bright Data's echo of our input
    URL first, then the ASIN in the record's URL, then its asin field."""
    inp = rec.get("input") if isinstance(rec.get("input"), dict) else {}
    url = str(inp.get("url") or "")
    if url in by_url:
        return by_url[url]
    for u in (url, str(rec.get("url") or "")):
        m = re.search(r"/dp/([A-Z0-9]{10})", u)
        if m and m.group(1) in by_asin:
            return by_asin[m.group(1)]
    for key in ("asin", "variant_asin"):
        a = str(rec.get(key) or "").upper()
        if a in by_asin:
            return by_asin[a]
    return None


async def _trigger(payloads: List[Dict[str, Any]]) -> str:
    from app.services.brightdata_linkedin import LinkedInDatasetClient, api_key
    res = await LinkedInDatasetClient(api_key()).trigger(_dataset(), payloads)
    return res.snapshot_id


async def _status(snapshot: str) -> str:
    from app.services.brightdata_linkedin import LinkedInDatasetClient, api_key
    return str((await LinkedInDatasetClient(api_key()).snapshot_status(snapshot)).get("status") or "").lower()


async def _download(snapshot: str) -> List[Dict[str, Any]]:
    from app.services.brightdata_linkedin import LinkedInDatasetClient, api_key
    return await LinkedInDatasetClient(api_key()).fetch_snapshot(snapshot)


async def fetch_amazon_reviews(conn, brand: Dict[str, Any], cfg: Dict[str, Any],
                               pending: Optional[Dict[str, Any]], now: datetime,
                               trigger=None, status=None, download=None
                               ) -> Tuple[List[Dict[str, Any]], str, Optional[Dict[str, Any]]]:
    """One step of the batch cycle for one brand.

    Amazon review scrapes take minutes per product, longer than a database
    transaction may sit idle, so nothing waits. With no batch pending, this
    triggers one Bright Data batch for every target and returns the pending
    record to save. With a batch pending, it checks it: still running → wait;
    ready → download, map and return the rows; failed or too old → drop it.

    Returns ``(rows, outcome, pending)``. ``outcome`` is ``triggered``,
    ``waiting``, ``landed``, ``failed`` or ``idle``; ``pending`` is what to keep
    in source_state (None to clear it).
    """
    trigger, status, download = trigger or _trigger, status or _status, download or _download
    targets = targets_for(cfg)
    if pending and pending.get("snapshot"):
        snap = pending["snapshot"]
        try:
            started = datetime.fromisoformat(pending.get("triggered_at") or "")
        except ValueError:
            started = now
        st = await status(snap)
        if st not in ("ready", "failed", "canceled", "cancelled"):
            if now - started > PENDING_MAX:
                logger.error("amazon reviews: batch %s still %r after %s, dropped", snap, st, PENDING_MAX)
                for t in targets:
                    ar._log_call(conn, brand["id"], t, 0, False, f"snapshot {snap} timed out")
                return [], "failed", None
            return [], "waiting", pending
        if st != "ready":
            for t in targets:
                ar._log_call(conn, brand["id"], t, 0, False, f"snapshot {snap} {st}")
            return [], "failed", None
        records = await download(snap)
        by_asin = {t["app_id"]: t for t in targets}
        by_url = {product_url(t): t for t in targets}
        grouped: Dict[str, List[Dict[str, Any]]] = {}
        unmatched = 0
        for rec in records:
            t = _target_for(rec, by_asin, by_url)
            if t is None:
                unmatched += 1
                continue
            grouped.setdefault(t["app_id"], []).append(rec)
        if unmatched:
            logger.warning("amazon reviews: %d records in %s matched no target", unmatched, snap)
        rows: List[Dict[str, Any]] = []
        for t in targets:
            if t["app_id"] not in (pending.get("asins") or []):
                continue
            recs = grouped.get(t["app_id"], [])
            ar._log_call(conn, brand["id"], t, len(recs), True)
            figures = product_figures(recs)
            if figures:
                ar.save_snapshot(conn, brand["id"], t, figures)
            known = set(known_review_ids(conn, t))
            for rec in recs:
                row = map_review(rec, t)
                if row is not None and row["url"].rsplit("/", 1)[-1] not in known:
                    rows.append(row)
        return rows, "landed", None

    if not targets:
        return [], "idle", None
    cap = ar.monthly_record_cap()
    used = ar.records_this_month(conn)
    payloads, asins = [], []
    for t in targets:
        known = known_review_ids(conn, t)
        want = LATER_CALL_REVIEWS if known else FIRST_CALL_REVIEWS
        if used + want > cap:
            logger.warning("amazon reviews: monthly cap reached (%d of %d records), %s.%s skipped",
                           used, cap, t["app_id"], t["country"])
            continue
        used += want
        p: Dict[str, Any] = {"url": product_url(t), "max_reviews": want, "variation_specific": False}
        if known:
            p["reviews_to_not_include"] = known
        payloads.append(p)
        asins.append(t["app_id"])
    if not payloads:
        return [], "failed", None
    try:
        snap = await trigger(payloads)
    except Exception as e:                                       # noqa: BLE001
        logger.error("amazon reviews: trigger failed: %s", e)
        for t in targets:
            if t["app_id"] in asins:
                ar._log_call(conn, brand["id"], t, 0, False, str(e))
        return [], "failed", None
    return [], "triggered", {"snapshot": snap, "triggered_at": now.isoformat(), "asins": asins}


def finish_landed(conn, landed: List[str], rows: List[Dict[str, Any]]) -> List[str]:
    """Store social_meta and author role on new reviews, translate the ones not
    in English, and return the URIs recent enough to screen for risks."""
    by_uri = {r["url"]: r for r in rows}
    cutoff = (datetime.now(timezone.utc) - timedelta(days=SCREEN_DAYS)).date().isoformat()
    recent = []
    import json
    for uri in landed:
        r = by_uri.get(uri)
        if r is None:
            continue
        conn.execute(text("""
            UPDATE articles SET social_meta = CAST(:m AS jsonb), author_role = 'customer',
                   author_role_reason = 'amazon review'
            WHERE uri = :uri
        """), {"uri": uri, "m": json.dumps(r.get("social_meta") or {})})
        try:
            from app.services.market_collect import _translate_landed
            _translate_landed(conn, uri, r.get("title") or "", r.get("summary") or "")
        except Exception as e:                                   # noqa: BLE001
            logger.warning("amazon reviews: translation skipped for %s: %s", uri, e)
        if r.get("published_at") and r["published_at"] >= cutoff:
            recent.append(uri)
    return recent
