"""Google Play and App Store reviews for Brand Watcher.

Spec: docs/APP_STORE_REVIEWS_SPEC.md.

A brand lists its apps in ``bw_brands.config['app_store_targets']``, one entry
per app per country store::

    {"store": "google_play", "app_id": "com.rementr", "country": "GB", "language": "en"}
    {"store": "app_store",   "app_id": "1556652646",  "country": "de"}

and turns the sources on with ``extra_sources: ["google_play", "app_store"]``.
``bw_official_sources.poll_official_sources`` calls :func:`fetch_app_reviews`
once a day per brand and lands the rows it returns like any other official
record. This module owns everything store-specific: the scraper calls, the
mapping of a review to an article row, the daily rating snapshot, the call log
and the monthly record cap.

We never store the reviewer's name. Health app reviews often describe the
writer's own conditions ("I'm severely disabled and have multiple health
conditions"), and a name next to that text is a list of named people with
their health details, which we have no reason to hold.

The scheduled path calls Bright Data's REST dataset API through the client the
Market Monitor already uses, with the site's ``BRIGHTDATA_API_KEY``. We found
and tested these datasets through Bright Data's MCP server on 13 Oct 2026
(snapshot sd_mv72982jnx6gz1cnh); MCP is for agents, not scheduled jobs.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

logger = logging.getLogger(__name__)

STORES = ("google_play", "app_store")

#: Bright Data's review scrapers, confirmed with get_scraper_details on
#: 13-14 Oct 2026.
GOOGLE_PLAY_DATASET = "gd_m6zagkt024uwvvwuyu"
APP_STORE_DATASET = "gd_m734msue16e0adkbit"

#: Google Play reviews asked for per target per call. The scraper does not
#: return newest first, so start_date does the windowing and this only caps
#: what one call can cost.
MAX_REVIEWS_PER_CALL = 50

#: Google Play's num_of_reviews caps a call; the App Store scraper takes only a
#: URL, so the most one call can return is unknown. This is the figure the cap
#: check assumes before an App Store call, until we have measured one.
APP_STORE_ASSUMED_RECORDS = 100

#: Records a site may fetch per calendar month across all its brands. At
#: $2.50 per 1,000 records, 4,000 is about $10.
DEFAULT_MONTHLY_RECORDS = 4000

#: Who writes a store review. A brand whose app is a health service sets
#: config.app_review_author_role = "patient".
DEFAULT_AUTHOR_ROLE = "customer"

SOURCE_LABEL = {"google_play": "Google Play", "app_store": "App Store"}


def _dataset(store: str) -> str:
    if store == "google_play":
        return os.getenv("BRIGHTDATA_GOOGLE_PLAY_REVIEWS_DATASET_ID", GOOGLE_PLAY_DATASET)
    return os.getenv("BRIGHTDATA_APP_STORE_REVIEWS_DATASET_ID", APP_STORE_DATASET)


def monthly_record_cap() -> int:
    try:
        return int(os.getenv("BW_APP_REVIEWS_MONTHLY_RECORDS", "") or DEFAULT_MONTHLY_RECORDS)
    except ValueError:
        return DEFAULT_MONTHLY_RECORDS


# ---------------------------------------------------------------------------
# Targets and URLs
# ---------------------------------------------------------------------------

def targets_for(cfg: Dict[str, Any], store: str) -> List[Dict[str, str]]:
    """The brand's valid targets for one store. Bad entries are logged and skipped."""
    out = []
    for t in (cfg or {}).get("app_store_targets") or []:
        if not isinstance(t, dict) or t.get("store") != store:
            continue
        app_id = str(t.get("app_id") or "").strip()
        country = str(t.get("country") or "").strip()
        if not app_id or not country:
            logger.warning("app reviews: target without app_id or country skipped: %r", t)
            continue
        if store == "app_store":
            app_id = app_id.lower().removeprefix("id")
            if not app_id.isdigit():
                logger.warning("app reviews: App Store id %r is not numeric, skipped", t.get("app_id"))
                continue
        out.append({"store": store, "app_id": app_id, "country": country,
                    "language": str(t.get("language") or "").strip()})
    return out


def store_url(target: Dict[str, str]) -> str:
    if target["store"] == "google_play":
        return f"https://play.google.com/store/apps/details?id={target['app_id']}"
    return f"https://apps.apple.com/{target['country'].lower()}/app/id{target['app_id']}"


def review_uri(target: Dict[str, str], review_id: str) -> str:
    """A stable, unique article URI for one review.

    Neither scraper returns a link to the review itself. Google Play opens a
    review from ``reviewId``; the App Store has no per-review page, so the
    fragment only keeps the URI unique.
    """
    if target["store"] == "google_play":
        return f"{store_url(target)}&reviewId={review_id}"
    return f"{store_url(target)}#review-{review_id}"


# ---------------------------------------------------------------------------
# Mapping
# ---------------------------------------------------------------------------

def _review_day(value: Any) -> Optional[str]:
    """YYYY-MM-DD from the scraper's review_date, or None."""
    s = str(value or "").strip()
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return s[:10] if len(s) >= 10 and s[4] == "-" else None


def _rating(value: Any) -> Optional[int]:
    try:
        r = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return r if 1 <= r <= 5 else None


def _sentiment(rating: Optional[int]) -> Optional[str]:
    if rating is None:
        return None
    return "Positive" if rating >= 4 else "Negative" if rating <= 2 else "Neutral"


def _head(textv: str, n: int = 80) -> str:
    one_line = " ".join((textv or "").split())
    return one_line if len(one_line) <= n else one_line[: n - 1].rstrip() + "…"


def map_review(rec: Dict[str, Any], target: Dict[str, str],
               brand_name: str) -> Optional[Dict[str, Any]]:
    """One scraper record → the row ``_land_and_attribute`` expects, plus
    ``social_meta``. Returns None for records we cannot use (errors, no id)."""
    if rec.get("error") or rec.get("error_code"):
        return None
    rid = str(rec.get("review_id") or "").strip()
    if not rid:
        return None
    body = str(rec.get("review") or "").strip()
    title_text = str(rec.get("review_title") or "").strip()  # App Store only
    rating = _rating(rec.get("review_rating"))
    label = SOURCE_LABEL[target["store"]]
    stars = f" ({rating}/5)" if rating is not None else ""
    headline = title_text or _head(body) or "Review"
    summary = body
    if title_text and body:
        summary = f"{title_text}. {body}"
    reply = str(rec.get("developer_response") or "").strip()
    if reply:
        summary = f"{summary}\n\n{brand_name} replied: {reply}"
    meta = {
        "store": target["store"],
        "app_id": target["app_id"],
        "country": target["country"],
        "rating": rating,
        "found_helpful": rec.get("found_helpful"),
        "app_version": rec.get("app_latest_version"),
        "has_developer_reply": bool(reply),
    }
    return {
        "title": f"{label} review{stars}: {headline}"[:300],
        "summary": summary[:4000] or None,
        "url": review_uri(target, rid),
        "author": None,
        "published_at": _review_day(rec.get("review_date")),
        "sentiment": _sentiment(rating),
        "social_meta": {k: v for k, v in meta.items() if v is not None},
    }


def app_figures(records: List[Dict[str, Any]], target: Dict[str, str]) -> Optional[Dict[str, Any]]:
    """The app's own figures from a batch, for the daily snapshot.

    Google Play repeats ``app_rating``, ``app_number_of_reviews`` and
    ``app_downloads`` on every record. The App Store scraper returns no
    app-level rating, so its snapshot holds only what we can count:
    reviews fetched and the share that carry a developer reply.
    """
    good = [r for r in records if not (r.get("error") or r.get("error_code"))]
    if not good:
        return None
    if target["store"] == "google_play":
        first = good[0]

        def _num(v, cast):
            try:
                return cast(v) if v is not None else None
            except (TypeError, ValueError):
                return None
        rating = _num(first.get("app_rating"), float)
        return {
            "rating": round(rating, 2) if rating is not None else None,
            "review_count": _num(first.get("app_number_of_reviews"), int),
            "downloads": _num(first.get("app_downloads"), int),
            "data": {"app_title": first.get("app_title"),
                     "app_country": first.get("app_country"),
                     "app_content_rating": first.get("app_content_rating"),
                     "fetched": len(good)},
        }
    replied = sum(1 for r in good if str(r.get("developer_response") or "").strip())
    return {
        "rating": None, "review_count": None, "downloads": None,
        "data": {"fetched": len(good), "with_reply": replied,
                 "reply_share": round(replied / len(good), 3),
                 "app_latest_version": good[0].get("app_latest_version")},
    }


# ---------------------------------------------------------------------------
# Call log, cap and snapshots
# ---------------------------------------------------------------------------

def records_this_month(conn) -> int:
    return int(conn.execute(text("""
        SELECT COALESCE(SUM(records), 0) FROM bw_app_review_calls
        WHERE called_at >= date_trunc('month', NOW())
    """)).scalar() or 0)


def _log_call(conn, brand_id: int, target: Dict[str, str], records: int,
              ok: bool, error: Optional[str] = None) -> None:
    conn.execute(text("""
        INSERT INTO bw_app_review_calls
            (brand_id, store, app_id, country, records, ok, error)
        VALUES (:b, :s, :a, :c, :n, :ok, :e)
    """), {"b": brand_id, "s": target["store"], "a": target["app_id"],
           "c": target["country"], "n": records, "ok": ok,
           "e": (error or "")[:500] or None})


def save_snapshot(conn, brand_id: int, target: Dict[str, str],
                  figures: Dict[str, Any], day: Optional[str] = None) -> None:
    conn.execute(text("""
        INSERT INTO bw_app_snapshots
            (brand_id, store, app_id, country, snapshot_date,
             rating, review_count, downloads, data)
        VALUES (:b, :s, :a, :c, CAST(:d AS date), :r, :rc, :dl, CAST(:data AS jsonb))
        ON CONFLICT (brand_id, store, app_id, country, snapshot_date) DO UPDATE
            SET rating = EXCLUDED.rating, review_count = EXCLUDED.review_count,
                downloads = EXCLUDED.downloads, data = EXCLUDED.data
    """), {"b": brand_id, "s": target["store"], "a": target["app_id"],
           "c": target["country"],
           "d": day or datetime.now(timezone.utc).date().isoformat(),
           "r": figures.get("rating"), "rc": figures.get("review_count"),
           "dl": figures.get("downloads"),
           "data": json.dumps(figures.get("data") or {})})


# ---------------------------------------------------------------------------
# Fetch
# ---------------------------------------------------------------------------

def _payload(target: Dict[str, str], since: datetime) -> Dict[str, Any]:
    if target["store"] == "app_store":
        return {"url": store_url(target)}
    p: Dict[str, Any] = {"url": store_url(target), "num_of_reviews": MAX_REVIEWS_PER_CALL,
                         "country": target["country"].upper(),
                         # The scraper's date type is not documented further than
                         # "date"; reviews older than ``since`` are dropped below
                         # whatever it does with this.
                         "start_date": since.date().isoformat()}
    if target["language"]:
        p["language"] = target["language"]
    return p


#: How long to wait for a scrape Bright Data could not finish inside the
#: synchronous call. WeightWatchers' App Store page (14 Oct 2026) came back as
#: "still in progress" with a snapshot id instead of reviews.
SNAPSHOT_WAIT_SECONDS = 300
SNAPSHOT_POLL_SECONDS = 15


def _pending_snapshot(records: List[Dict[str, Any]]) -> Optional[str]:
    """The snapshot id when the sync call handed back a progress note instead
    of records, else None."""
    if len(records) == 1 and records[0].get("snapshot_id") and not records[0].get("review_id"):
        return str(records[0]["snapshot_id"])
    return None


async def _scrape(store: str, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    import asyncio
    from app.services.brightdata_linkedin import LinkedInDatasetClient, api_key
    client = LinkedInDatasetClient(api_key())
    records = await client.scrape_sync(_dataset(store), [payload])
    snapshot = _pending_snapshot(records)
    if not snapshot:
        return records
    waited = 0
    while waited < SNAPSHOT_WAIT_SECONDS:
        await asyncio.sleep(SNAPSHOT_POLL_SECONDS)
        waited += SNAPSHOT_POLL_SECONDS
        status = str((await client.snapshot_status(snapshot)).get("status") or "").lower()
        if status == "ready":
            return await client.fetch_snapshot(snapshot)
        if status in ("failed", "canceled", "cancelled"):
            raise RuntimeError(f"Bright Data snapshot {snapshot} {status}")
    raise RuntimeError(f"Bright Data snapshot {snapshot} not ready after {SNAPSHOT_WAIT_SECONDS}s")


async def fetch_app_reviews(conn, brand: Dict[str, Any], cfg: Dict[str, Any],
                            store: str, since: datetime,
                            scrape=None) -> Tuple[List[Dict[str, Any]], bool]:
    """Fetch every target of one store for one brand.

    Returns ``(rows, complete)``. ``complete`` is False when any target failed
    or was skipped for the monthly cap, so the caller keeps the cursor where it
    was and the missed day is fetched again tomorrow. Each call is logged in
    ``bw_app_review_calls`` and committed with the caller's transaction.
    """
    scrape = scrape or _scrape
    since_day = since.date().isoformat()
    cap = monthly_record_cap()
    rows: List[Dict[str, Any]] = []
    complete = True
    for target in targets_for(cfg, store):
        expected = MAX_REVIEWS_PER_CALL if store == "google_play" else APP_STORE_ASSUMED_RECORDS
        used = records_this_month(conn)
        if used + expected > cap:
            logger.warning("app reviews: monthly cap reached (%d of %d records) — %s %s %s skipped",
                           used, cap, store, target["app_id"], target["country"])
            complete = False
            continue
        try:
            records = await scrape(store, _payload(target, since))
        except Exception as e:                                   # noqa: BLE001
            logger.error("app reviews: %s %s %s failed: %s",
                         store, target["app_id"], target["country"], e)
            _log_call(conn, brand["id"], target, 0, False, str(e))
            complete = False
            continue
        _log_call(conn, brand["id"], target, len(records), True)
        figures = app_figures(records, target)
        if figures:
            save_snapshot(conn, brand["id"], target, figures)
        for rec in records:
            row = map_review(rec, target, brand["display_name"])
            if row is None:
                continue
            if row["published_at"] and row["published_at"] < since_day:
                continue  # older than the window: the App Store has no date input
            rows.append(row)
    return rows, complete


def author_role_for(cfg: Dict[str, Any]) -> str:
    role = str((cfg or {}).get("app_review_author_role") or "").strip()
    return role or DEFAULT_AUTHOR_ROLE


def finish_landed(conn, landed: List[str], rows: List[Dict[str, Any]],
                  cfg: Dict[str, Any]) -> None:
    """Store social_meta and author role on newly landed reviews, and
    translate the ones that are not in English."""
    if not landed:
        return
    by_uri = {r["url"]: r for r in rows}
    role = author_role_for(cfg)
    for uri in landed:
        r = by_uri.get(uri)
        if r is None:
            continue
        conn.execute(text("""
            UPDATE articles SET social_meta = CAST(:m AS jsonb), author_role = :role,
                   author_role_reason = 'app store review'
            WHERE uri = :uri
        """), {"uri": uri, "m": json.dumps(r.get("social_meta") or {}), "role": role})
        try:
            from app.services.market_collect import _translate_landed
            _translate_landed(conn, uri, r.get("title") or "", r.get("summary") or "")
        except Exception as e:                                   # noqa: BLE001
            logger.warning("app reviews: translation skipped for %s: %s", uri, e)


# ---------------------------------------------------------------------------
# Alert checks (called from brand_watcher_monitor.evaluate_adverse_alerts)
# ---------------------------------------------------------------------------

def rating_drops(conn, brand_id: int, rating_drop: float, lookback_days: int,
                 min_span_days: int) -> List[Dict[str, Any]]:
    """Apps whose rating fell by at least ``rating_drop``: the oldest snapshot
    inside the lookback against the latest, at least ``min_span_days`` apart."""
    rows = conn.execute(text("""
        WITH w AS (
            SELECT store, app_id, country, snapshot_date, rating,
                   ROW_NUMBER() OVER (PARTITION BY store, app_id, country
                                      ORDER BY snapshot_date ASC) AS first_n,
                   ROW_NUMBER() OVER (PARTITION BY store, app_id, country
                                      ORDER BY snapshot_date DESC) AS last_n
            FROM bw_app_snapshots
            WHERE brand_id = :b AND rating IS NOT NULL
              AND snapshot_date >= CURRENT_DATE - CAST(:lb AS integer)
        )
        SELECT o.store, o.app_id, o.country, o.snapshot_date, o.rating,
               n.snapshot_date, n.rating
        FROM w o JOIN w n USING (store, app_id, country)
        WHERE o.first_n = 1 AND n.last_n = 1
    """), {"b": brand_id, "lb": int(lookback_days)}).fetchall()
    out = []
    for store, app_id, country, d_old, r_old, d_new, r_new in rows:
        if (d_new - d_old).days < min_span_days:
            continue
        if float(r_old) - float(r_new) + 1e-9 < rating_drop:
            continue
        out.append({"store": store, "app_id": app_id, "country": country,
                    "from": d_old, "to": d_new,
                    "rating_old": float(r_old), "rating_new": float(r_new)})
    return out


def _tracked_apps(conn, brand_id: int) -> Optional[set]:
    """The (store, app_id, COUNTRY) triples the brand tracks today, or None
    when it has no targets, in which case every review counts."""
    row = conn.execute(text("SELECT config FROM bw_brands WHERE id = :b"), {"b": brand_id}).fetchone()
    cfg = row[0] if row else None
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            cfg = {}
    keys = {(t["store"], t["app_id"], t["country"].upper())
            for store in STORES for t in targets_for(cfg or {}, store)}
    return keys or None


def negative_counts(conn, brand_id: int, baseline_weeks: int,
                    today: Optional[date] = None) -> Tuple[int, float, float]:
    """1-2 star reviews in the last 7 days, the weekly mean over the weeks
    before that, and how many weeks that mean rests on.

    The baseline only spans weeks we hold reviews for. The first scrape of an
    app reaches back a few weeks, not ``baseline_weeks``, and dividing by the
    full span made a quiet app look like a spike: on 23 Oct 2026 Noom's 10 low
    reviews over 2.4 weeks were reported as "1.2 a week over the 8 weeks
    before". Coverage starts at the oldest review we hold for an app the brand
    still tracks; reviews of apps dropped from its targets are ignored. The
    covered weeks are 0.0 when nothing precedes the recent window, and the
    caller decides how many weeks it needs before it trusts the mean.
    """
    today = today or date.today()
    window_start = today - timedelta(days=7)
    floor_limit = today - timedelta(days=7 * (int(baseline_weeks) + 1))
    tracked = _tracked_apps(conn, brand_id)
    rows = conn.execute(text("""
        SELECT DISTINCT a.uri, a.publication_date, a.social_meta->>'rating',
               a.social_meta->>'store', a.social_meta->>'app_id', a.social_meta->>'country'
        FROM articles a
        JOIN bw_article_categories c ON c.article_uri = a.uri AND c.brand_id = :b
        WHERE a.news_source IN ('Google Play', 'App Store')
    """), {"b": brand_id}).fetchall()
    oldest: Optional[date] = None
    recent = prior = 0
    for _uri, pub, rating, store, app_id, country in rows:
        if tracked is not None and store and (store, app_id, (country or "").upper()) not in tracked:
            continue
        try:
            day = date.fromisoformat(str(pub or "")[:10])
        except ValueError:
            continue
        if oldest is None or day < oldest:
            oldest = day
        if str(rating) not in ("1", "2"):
            continue
        if day >= window_start:
            recent += 1
        elif day >= floor_limit:
            prior += 1
    if oldest is None or oldest >= window_start or int(baseline_weeks) <= 0:
        return recent, 0.0, 0.0
    covered = min(float(baseline_weeks), (window_start - max(oldest, floor_limit)).days / 7)
    return recent, (prior / covered if covered else 0.0), round(covered, 2)


# ---------------------------------------------------------------------------
# Daily briefing source
# ---------------------------------------------------------------------------

BRIEFING_COMPETITOR_MOVE = 0.05   # store rating change over 7 days worth naming
BRIEFING_COMPETITOR_LOW = 3       # new 1-2 star reviews that make a competitor worth naming


def briefing_source(conn, hours: int = 24) -> Optional[Dict[str, Any]]:
    """App store facts for the daily briefing writer, as one source item, or
    None when nothing happened.

    The briefing writer and its checks hold every figure and quote to the
    source items, so this note states plain facts: each app's store rating and
    its 7-day change, new reviews and new 1-2 star reviews in the window, and
    up to three short complaints for the primary brand. A competitor is named
    only when its rating moved or it drew several low-star reviews.
    """
    # By the review's own date, not when we stored it: a first run stores a
    # month of reviews at once. Store review dates carry no time, so the
    # window starts at the beginning of the day ``hours`` ago.
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    window = "day" if hours == 24 else f"{hours // 24} days" if hours % 24 == 0 else f"{hours} hours"
    brands = conn.execute(text("""
        SELECT id, display_name, is_primary, config FROM bw_brands
         WHERE enabled = true AND config ? 'app_store_targets'
         ORDER BY is_primary DESC, display_name""")).fetchall()
    if not brands:
        return None
    lines: List[str] = []
    link = None
    for bid, name, primary, cfg in brands:
        cfg = cfg if isinstance(cfg, dict) else json.loads(cfg or "{}")
        targets = targets_for(cfg, "google_play") + targets_for(cfg, "app_store")
        new = conn.execute(text("""
            SELECT DISTINCT ON (a.uri) a.social_meta->>'store', a.social_meta->>'rating',
                   a.summary, a.publication_date
              FROM articles a
              JOIN bw_article_categories c ON c.article_uri = a.uri AND c.brand_id = :b
             WHERE a.news_source IN ('Google Play', 'App Store')
               AND a.publication_date >= :since
             ORDER BY a.uri"""), {"b": bid, "since": since.date().isoformat()}).fetchall()
        low = [r for r in new if str(r[1]) in ("1", "2")]
        moves = []
        for t in targets:
            if t["store"] != "google_play":
                continue
            snaps = conn.execute(text("""
                SELECT snapshot_date, rating FROM bw_app_snapshots
                 WHERE brand_id = :b AND store = 'google_play' AND app_id = :a
                   AND rating IS NOT NULL AND snapshot_date >= CURRENT_DATE - 8
                 ORDER BY snapshot_date"""), {"b": bid, "a": t["app_id"]}).fetchall()
            if not snaps:
                continue
            latest = float(snaps[-1][1])
            change = round(latest - float(snaps[0][1]), 2) if len(snaps) > 1 and snaps[0][0] != snaps[-1][0] else None
            moves.append((latest, change, snaps[0][0]))
            if primary and link is None:
                link = store_url(t)
        moved = any(c is not None and abs(c) >= BRIEFING_COMPETITOR_MOVE for _, c, _ in moves)
        if not primary and not moved and len(low) < BRIEFING_COMPETITOR_LOW:
            continue
        if primary and not new and not moved:
            continue
        parts = []
        for latest, change, since_day in moves:
            parts.append(f"Google Play rating {latest:.2f} stars"
                         + (f", {'up' if change > 0 else 'down'} {abs(change):.2f} since {since_day}"
                            if change else ", unchanged over the week" if change == 0 else ""))
        parts.append(f"{len(new)} app review{'' if len(new) == 1 else 's'} dated in the last {window}, "
                     f"{len(low)} of them 1 or 2 stars")
        line = f"{name}: " + "; ".join(parts) + "."
        if primary and low:
            quotes = []
            for r in low[:3]:
                q = " ".join(str(r[2] or "").split())
                if len(q) > 180:
                    q = q[:180].rsplit(" ", 1)[0].rstrip(",;:") + "…"
                if q:
                    quotes.append(f'"{q}" ({"Google Play" if r[0] == "google_play" else "App Store"}, {r[1]} star{"" if str(r[1]) == "1" else "s"})')
            if quotes:
                line += " Complaints: " + " ".join(quotes)
        lines.append(line)
    if not lines:
        return None
    today = datetime.now(timezone.utc).date().isoformat()
    return {
        "title": f"App store reviews and ratings, last {window}",
        "source": "Aunoo app review collection (Google Play and App Store)",
        "news_source": "App store reviews",
        "publication_date": today,
        "summary": " ".join(lines),
        # One item per day: the store page, with the day as a fragment.
        "uri": f"{link or 'https://play.google.com/store'}#app-reviews-{today}",
        "topic": "App store reviews",
    }
