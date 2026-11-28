"""Turning provider records into rows — the half of collection that writes.

Monolith port. Shared by the market monitor loop and the Bright Data callback,
so a manual refresh and a scheduled batch land identically. Everything here is
synchronous and writes on the caller's connection; nothing commits.

The split that matters: **posts become articles, profiles become snapshots.**
A post is something the vendor published — it has a date, a URL and a body, so
it belongs in ``articles`` with every other piece of coverage, attributed
through ``bw_article_categories`` exactly as ``bw_official_sources`` does for
SEC filings. A profile is a measurement of the company. Rendering one as an
article would put a fabricated headline under a real company's name, and
nothing downstream could tell the difference afterwards.
"""

import hashlib
import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy import text
from app.utils.timestamps import submission_stamp

logger = logging.getLogger(__name__)

LINKEDIN_POST_SOURCE = "linkedin_company_post"
VENDOR_WEB_SOURCE = "vendor_web"

# Bright Data pay-as-you-go: $1.50 per 1,000 records delivered, billed on
# success only, so a record returned as a provider error is not charged. This
# is the provider's published rate rather than a local preference, which is why
# it is a constant here and not an environment variable — if Bright Data
# changes the rate, this line changes with it.
PRICE_PER_1K_RECORDS_USD = 1.50

# The sources whose records come from a paid provider. Defined here because
# close_run is the one function every collector path reaches, so this is where
# a record can be priced; app.routes.market_monitor_routes imports it rather
# than keeping a second copy, so a new paid source cannot be added to one list
# and silently missed by the other.
PAID_SOURCES = frozenset({
    "linkedin_company_post", "linkedin_company_profile",
    "crunchbase_company", "linkedin_jobs",
    "pitchbook_company", "zoominfo_company", "indeed_jobs",
})

# Without an entry here a record whose text matches no category keyword is
# stored but attributed to nothing — and the Brand Watcher UI reads through
# bw_article_categories, so it would be invisible rather than uncategorised.
DEFAULT_CATEGORY: Dict[str, str] = {
    LINKEDIN_POST_SOURCE: "Product & Innovation",
    VENDOR_WEB_SOURCE: "Product & Innovation",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def content_hash(payload: Dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, default=str).encode()
    ).hexdigest()


def _categorize(title: str, summary: str) -> List[str]:
    """Keyword categorisation, imported late.

    ``BW_CATEGORIES`` lives in the routes module. Importing it at module scope
    would drag the whole route tree into the monitor loop's import graph.
    """
    from app.routes.brand_watcher_routes import _categorize_article_keywords

    return _categorize_article_keywords(title or "", summary or "", {})


# ---------------------------------------------------------------------------
# Runs
# ---------------------------------------------------------------------------

def open_run(conn, *, market_id: int, source: str, provider: str,
             brand_id: Optional[int] = None, request_hash: Optional[str] = None,
             status: str = "running") -> int:
    """Record a run before the provider call, not after.

    A snapshot id that arrives with no row to attach it to is unrecoverable:
    the callback carries no session, and this row is the only thing that can
    tell it which market the records belong to.
    """
    return conn.execute(text("""
        INSERT INTO bw_collection_runs
            (market_id, brand_id, source, provider, status, request_hash)
        VALUES (:m, :b, :s, :p, :st, :rh)
        RETURNING id
    """), {"m": market_id, "b": brand_id, "s": source, "p": provider,
           "st": status, "rh": request_hash}).scalar()


def attach_job(conn, run_id: int, job_id: str) -> None:
    conn.execute(text("UPDATE bw_collection_runs SET job_id = :j WHERE id = :r"),
                 {"j": job_id, "r": run_id})


def outcome_status(received: int, stored: int, provider_errors: int = 0) -> str:
    """Map a delivered batch to a run status.

    A batch where every record is a provider error is not a success. Recording
    it as one turns source health green on a source producing nothing, which is
    exactly the signal health exists to give. Observed on the LinkedIn jobs
    dataset: 20 records received, all of them `proxy` errors, run marked
    succeeded.
    """
    if received and provider_errors >= received:
        return "failed"
    if provider_errors:
        return "partial"
    return "succeeded"


def close_run(conn, run_id: int, *, status: str, received: int = 0, new: int = 0,
              skipped: int = 0, error: Optional[str] = None,
              provider_errors: int = 0,
              cost_amount: Optional[float] = None,
              cost_currency: Optional[str] = None) -> None:
    """Close a run and price it.

    Spend is derived here rather than at the thirty-odd call sites, because
    this is the one function every collector path reaches — the same reason the
    entity hook below lives here. The price is applied from the run's own
    ``source`` inside the UPDATE, so a free internal source keeps a NULL cost
    and is distinguishable from a paid batch that happened to cost nothing.

    ``provider_errors`` is what the batch was not charged for. Bright Data
    bills on success, so a delivery of twenty records where all twenty came
    back as proxy errors costs nothing, and pricing it as twenty records would
    make the budget gate refuse work that was never paid for.

    An explicit ``cost_amount`` still wins, for the day a provider returns a
    real price with a job.
    """
    if provider_errors and not error:
        error = f"provider returned {provider_errors} error record(s)"
    # clock_timestamp(), not NOW(): NOW() is transaction-start time, so a run
    # opened and closed inside one transaction — which is every internal
    # source — would report zero latency forever.
    conn.execute(text("""
        UPDATE bw_collection_runs
        SET status = :st, records_received = :rec, records_new = :new,
            records_skipped = :skip, error = :err,
            cost_amount = COALESCE(:cost, CASE WHEN source = ANY(:paid)
                                               THEN :billable * :unit END),
            cost_currency = COALESCE(:cur, CASE WHEN source = ANY(:paid)
                                                THEN 'USD' END),
            completed_at = clock_timestamp(),
            latency_ms = GREATEST(0, EXTRACT(EPOCH FROM
                (clock_timestamp() - started_at)) * 1000)
        WHERE id = :r
    """), {"st": status, "rec": received, "new": new, "skip": skipped,
           "err": (str(error)[:2000] if error else None), "cost": cost_amount,
           "cur": cost_currency, "r": run_id,
           "paid": list(PAID_SOURCES),
           "billable": max(0, received - max(0, provider_errors)),
           "unit": PRICE_PER_1K_RECORDS_USD / 1000.0})

    # Turn what this run collected into entity observations, links and
    # mentions. Every collector path reaches this function, so wiring it here
    # rather than at each of the twenty-seven call sites is what stops a new
    # source silently skipping the entity layer.
    #
    # It never raises and it is a no-op while ENTITY_INTELLIGENCE_ENABLED is
    # off. The provider rows are already durable above; processing them is a
    # separate concern that must not be able to fail the run that paid for
    # them.
    from app.services import entity_ingest
    entity_ingest.on_run_closed(conn, run_id, status)


def load_run(conn, run_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute(text("""
        SELECT id, market_id, brand_id, source, provider, job_id, status,
               started_at
        FROM bw_collection_runs WHERE id = :r
    """), {"r": run_id}).mappings().first()
    return dict(row) if row else None


# ---------------------------------------------------------------------------
# Snapshots
# ---------------------------------------------------------------------------

def store_snapshot(conn, *, market_id: int, brand_id: int, source: str,
                   snapshot_type: str, provider_item_id: str,
                   data: Dict[str, Any], observed_at=None, published_at=None,
                   run_id: Optional[int] = None) -> bool:
    """Insert a snapshot unless an identical one already exists.

    Identity is (source, item, content hash), so re-reading an unchanged
    profile adds no row. A changed value produces a new row, and the pair is
    what a metric delta is computed from later.

    A re-read does bump ``last_seen_at`` on the existing row. Without it a
    vendor whose profile never changes looks stale to every freshness check,
    because ``observed_at`` stays at the day we first stored it.

    The reading is stored for every market that holds the vendor, not only
    the one that fetched it (mm_045). Each market's pages read their own
    rows, so a vendor on two markets (the European exposure management
    market and the global one) needs the reading on both; the copies carry
    no run id, because the run belongs to the fetching market.
    Returns True only when a new row was inserted for ``market_id``.
    """
    params = {"m": market_id, "b": brand_id, "src": source, "st": snapshot_type,
              "pid": provider_item_id, "obs": observed_at, "pub": published_at,
              "d": json.dumps(data, default=str), "h": content_hash(data),
              "run": run_id}
    row = conn.execute(text("""
        INSERT INTO bw_vendor_snapshots
            (market_id, brand_id, source, snapshot_type, provider_item_id,
             observed_at, published_at, data, content_hash, collection_run_id,
             last_seen_at)
        VALUES (:m, :b, :src, :st, :pid, COALESCE(:obs, NOW()), :pub,
                CAST(:d AS JSONB), :h, :run, NOW())
        ON CONFLICT (market_id, source, provider_item_id, content_hash)
            DO UPDATE SET last_seen_at = NOW()
        RETURNING (xmax = 0) AS inserted
    """), params).first()
    conn.execute(text("""
        INSERT INTO bw_vendor_snapshots
            (market_id, brand_id, source, snapshot_type, provider_item_id,
             observed_at, published_at, data, content_hash, collection_run_id,
             last_seen_at)
        SELECT mb.market_id, :b, :src, :st, :pid, COALESCE(:obs, NOW()), :pub,
               CAST(:d AS JSONB), :h, NULL, NOW()
          FROM bw_market_brands mb
         WHERE mb.brand_id = :b AND mb.market_id <> :m AND mb.role <> 'excluded'
        ON CONFLICT (market_id, source, provider_item_id, content_hash)
            DO UPDATE SET last_seen_at = NOW()
    """), params)
    return bool(row and row[0])


# ---------------------------------------------------------------------------
# Articles
# ---------------------------------------------------------------------------

def land_article(conn, *, uri: str, title: str, summary: str, news_source: str,
                 published_at: Optional[str], topic: str,
                 category: str, bias_source: str,
                 social_meta: Optional[Dict[str, Any]] = None) -> bool:
    """Insert one article. Returns True when it was new.

    Mirrors ``bw_official_sources._land_and_attribute`` so market records look
    like every other externally-fetched record in this database. Deliberately
    *not* stamped with a credibility tier: a vendor's own post is evidence of
    what the vendor said, and stamping it authoritative would let source
    weighting treat marketing as corroboration.

    ``social_meta`` carries reach and shape for a post — likes, comments,
    shares, hashtags, post type. The provider returns all of it and we were
    dropping it on the floor, which meant we paid for the only available
    measure of whether an announcement reached anyone and then could not answer
    the question. It is updated on re-read even when the row already exists,
    because engagement is the one field on a post that genuinely changes after
    publication.
    """
    now_iso = _now_iso()
    payload = json.dumps(social_meta) if social_meta else None
    row = conn.execute(text("""
        INSERT INTO articles (uri, title, summary, news_source,
            publication_date, submission_date, topic, category, analyzed,
            topic_alignment_score, bias_source, auto_ingested, social_meta)
        VALUES (:uri, :title, :summary, :ns, :pub, :sub, :topic, :cat, false,
                1.0, :bsrc, true, CAST(:meta AS JSONB))
        ON CONFLICT (uri) DO NOTHING
        RETURNING uri
    """), {"uri": uri, "title": (title or "")[:500], "summary": summary,
           "ns": news_source, "pub": published_at or now_iso, "sub": submission_stamp(now_iso),
           "topic": topic, "cat": category, "bsrc": bias_source,
           "meta": payload}).fetchone()
    if row:
        _translate_landed(conn, uri, title, summary)
    if not row and payload:
        conn.execute(text("""
            UPDATE articles SET social_meta = CAST(:meta AS JSONB)
            WHERE uri = :uri
        """), {"uri": uri, "meta": payload})
    return bool(row)


def keep_full_text(conn, uri: str, content: Optional[str], topic: str) -> bool:
    """Store a post's whole text in ``raw_articles``, where a web article's
    full text already lives and nothing later rewrites it. Returns True when
    a row was written. A shorter text never replaces a longer one."""
    body = (content or "").strip()
    if not uri or not body:
        return False
    row = conn.execute(text("""
        INSERT INTO raw_articles (uri, raw_markdown, topic, last_updated)
        VALUES (:uri, :body, :topic, CURRENT_TIMESTAMP)
        ON CONFLICT (uri) DO UPDATE
           SET raw_markdown = EXCLUDED.raw_markdown,
               last_updated = CURRENT_TIMESTAMP
         WHERE length(COALESCE(raw_articles.raw_markdown, '')) < length(EXCLUDED.raw_markdown)
            -- A stored scraper failure is not a text to keep.
            OR raw_articles.raw_markdown LIKE 'Error scraping article:%'
        RETURNING uri
    """), {"uri": uri, "body": body, "topic": topic}).fetchone()
    return bool(row)


def _translate_landed(conn, uri: str, title: str, summary: str) -> None:
    """Put a newly landed non-English post into English, keeping the original.

    Every other collector translates at insert through the facade
    (``database_query_facade.create_article``); this path inserts directly and
    skipped it, so SOCNova's Turkish posts reached the report untranslated.
    Only a new row is translated, and ``english_fields`` calls the model only
    for text that does not already read as English, so a re-read of the same
    post costs nothing.
    """
    import re

    from app.utils.title_translation import english_fields, looks_english_text

    title = (title or "")[:500]
    body = summary or ""
    # A vendor post's title is "Vendor: first line of the post". The body
    # decides the language, and the "Vendor: " part is kept out of the model
    # call, which otherwise drops it ("Torq: #FalCon2026, done." came back as
    # "#FalCon2026, done.").
    prefix, head = "", title
    m = re.match(r"^([^:\n]{1,80}:\s+)(.*)$", title, flags=re.S)
    if m and body.startswith(m.group(2).rstrip(" ….")[:40]):
        prefix, head = m.group(1), m.group(2)
    if looks_english_text(body or head):
        return
    record = {"title": head, "summary": body}
    try:
        if not english_fields(record):
            return
    except Exception as exc:                                    # noqa: BLE001
        logger.warning("translation failed for %s: %s", uri, exc)
        return
    record["title"] = prefix + (record["title"] or "")
    if record.get("original_title"):
        record["original_title"] = title
    conn.execute(text("""
        UPDATE articles
           SET title = :title, summary = :summary,
               original_title = COALESCE(:otitle, original_title),
               original_summary = COALESCE(:osummary, original_summary)
         WHERE uri = :uri
    """), {"uri": uri, "title": (record["title"] or "")[:500],
           "summary": record["summary"],
           "otitle": record.get("original_title"),
           "osummary": record.get("original_summary")})


def attribute(conn, *, brand_id: int, uri: str, title: str, summary: str,
              source: str, method: str = "market") -> int:
    """Link an article to a vendor with at least one category."""
    cats = _categorize(title, summary) or [
        DEFAULT_CATEGORY.get(source, "Media & Advertising")
    ]
    written = 0
    for cat in cats:
        conn.execute(text("""
            INSERT INTO bw_article_categories
                (article_uri, brand_id, category, classification_method,
                 confidence, relevance_score)
            VALUES (:uri, :bid, :cat, :method, 1.0, 1.0)
            ON CONFLICT (article_uri, brand_id, category) DO NOTHING
        """), {"uri": uri, "bid": brand_id, "cat": cat, "method": method})
        written += 1
    return written


# ---------------------------------------------------------------------------
# Ingest
# ---------------------------------------------------------------------------

def linkedin_url_map(conn, market_id: int) -> Tuple[Dict[str, int], Dict[int, str]]:
    """``{normalized linkedin key: brand_id}`` and ``{brand_id: display_name}``.

    Only vendors with collection switched on, so a record arriving late from a
    batch queued before an operator toggled a vendor off is discarded rather
    than charged for twice.
    """
    from app.services.brightdata_linkedin import normalize_linkedin_key

    rows = conn.execute(text("""
        SELECT i.normalized_value, i.brand_id, b.display_name
        FROM bw_vendor_identifiers i
        JOIN bw_market_brands mb ON mb.brand_id = i.brand_id
                                 AND mb.market_id = :m
        JOIN bw_brands b ON b.id = i.brand_id
        WHERE i.kind = 'linkedin_company_url' AND i.valid_to IS NULL
          AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id)) AND mb.role <> 'excluded'
    """), {"m": market_id}).fetchall()
    url_map: Dict[str, int] = {}
    names: Dict[int, str] = {}
    for normalized, brand_id, display_name in rows:
        key = normalize_linkedin_key(normalized)
        if key:
            url_map[key] = brand_id
        names[brand_id] = display_name
    return url_map, names


# ISO-3166 alpha-2 -> the country-name spelling already used in the registry
# import (``bw_market_brands.baseline->>'hq_country'``), so a LinkedIn-sourced
# backfill lines up with the Country filter instead of adding a second spelling
# for the same country. Covers the countries already on file for this market
# plus common vendor HQs; an unmapped code is stored as-is rather than dropped.
_LINKEDIN_COUNTRY_NAMES = {
    "US": "United States", "GB": "United Kingdom", "IL": "Israel",
    "IN": "India", "AU": "Australia", "FR": "France", "DE": "Germany",
    "ES": "Spain", "IT": "Italy", "NL": "Netherlands", "TR": "Turkey",
    "SA": "Saudi Arabia", "AE": "United Arab Emirates", "RO": "Romania",
    "BH": "Bahrain", "CA": "Canada", "SG": "Singapore",
}


def _country_name(raw: Any) -> Optional[str]:
    """One country name from LinkedIn's ``country`` field.

    The field is not always a single code. A company with offices in more than
    one country comes back comma-joined — Intezer reads ``"US,IL"`` — and
    feeding that through the name map produced the literal string ``US,IL`` in
    ``hq_country``, which matches nothing in the Vendors Country filter and is
    not the name of any country. Take the first code: where we can check it
    against the same record's ``headquarters`` field, the first code is the
    headquarters country (Intezer's reads "New York, NY", and ``US`` leads).

    A single code we have no name for is still stored as-is — "XK" in the
    filter is ugly but true and selectable, where dropping it would leave a
    blank that reads as "never collected".
    """
    if not isinstance(raw, str):
        return None
    # Some records separate with a slash rather than a comma.
    first = re.split(r"[,/]", raw)[0].strip()
    if not first:
        return None
    return _LINKEDIN_COUNTRY_NAMES.get(first.upper(), first)


# A LinkedIn profile reading whose staff count we do not believe is stored
# under this type instead of "profile", so nothing counts it as a headcount.
IMPLAUSIBLE_PROFILE = "profile_implausible"
# Below this the previous count is too small for a ratio to mean anything.
HEADCOUNT_COLLAPSE_MIN_PRIOR = 100
# A count under a tenth of last week's is not a staffing change.
HEADCOUNT_COLLAPSE_RATIO = 0.10
# Two readings in a row within this share of each other confirm one another.
HEADCOUNT_CONFIRM_WITHIN = 0.20
# A company this large does not gain or lose a third of its staff in a week.
HEADCOUNT_LARGE_MIN_PRIOR = 1000
HEADCOUNT_LARGE_MOVE = 0.30
# Its repeat reading has to agree more closely before the move is believed.
HEADCOUNT_LARGE_CONFIRM_WITHIN = 0.10


def implausible_headcount(conn, *, market_id: int, brand_id: int,
                          mapped: Dict[str, Any]) -> Optional[str]:
    """Why this reading's staff count cannot be right, or None when it can.

    On 17 Nov 2026 the provider returned 31 staff for Cisco and 1 for Palo
    Alto Networks, on records whose own size band still read "10,001+
    employees". A week later the counts were back at 95,356 and 24,078, and
    the Securing AI page reported headcount growth of 307,500% and
    2,407,700%. The same thing happened to BYD (13) and LG Energy Solution
    (1) on 13 Nov.

    The rule: a count under a tenth of the last accepted count for the same
    LinkedIn page, where that count was at least 100, is set aside. The size
    band cannot decide this, because it is self-reported and several real
    pages sit far below theirs (Gotion High-Tech: 681 staff, band "10,001+").

    A second rule covers large companies. On 24 and 25 Nov 2026 the provider
    returned 4,612 and then 5,059 staff for SentinelOne, after 2,997 on every
    reading for five weeks, and the page reported growth of 53.9%. Rapid7
    went from 3,312 to 4,930 the same week. So where the last accepted count
    was at least 1,000, a move of more than 30% either way is set aside.

    A count that is real shows up again. So a reading that agrees with the
    one set aside just before it is accepted, and the series carries on from
    there: within 20% of it, or within 10% for a large company.
    """
    count = mapped.get("employee_count")
    if not isinstance(count, (int, float)) or isinstance(count, bool) \
            or count <= 0 or mapped.get("employee_count_from_band"):
        return None
    rows = conn.execute(text("""
        SELECT snapshot_type, data->>'employee_count' AS n,
               data->>'employee_count_rejected' AS rejected,
               data->>'employee_count_from_band' AS from_band,
               data->>'company_id' AS company_id
          FROM bw_vendor_snapshots
         WHERE market_id = :m AND brand_id = :b
           AND source = 'linkedin_company_profile'
           AND snapshot_type IN ('profile', :bad)
         ORDER BY COALESCE(last_seen_at, observed_at) DESC, id DESC
         LIMIT 8
    """), {"m": market_id, "b": brand_id, "bad": IMPLAUSIBLE_PROFILE}).mappings().all()
    if not rows:
        return None

    def number(value: Any) -> Optional[float]:
        return float(value) if isinstance(value, str) and value.isdigit() else None

    page = str(mapped.get("company_id") or "")
    prior = None
    for row in rows:
        value = number(row["n"])
        if row["snapshot_type"] != "profile" or not value or row["from_band"] == "true":
            continue
        if page and row["company_id"] and row["company_id"] != page:
            return None                   # a different LinkedIn page, not a change
        prior = value
        break
    large = bool(prior and prior >= HEADCOUNT_LARGE_MIN_PRIOR)

    newest = rows[0]
    if newest["snapshot_type"] == IMPLAUSIBLE_PROFILE:
        before = number(newest["rejected"])
        within = HEADCOUNT_LARGE_CONFIRM_WITHIN if large else HEADCOUNT_CONFIRM_WITHIN
        if before and abs(count - before) <= within * max(count, before):
            return None                   # the same count twice: believe it
    if not prior:
        return None
    if prior >= HEADCOUNT_COLLAPSE_MIN_PRIOR and count < prior * HEADCOUNT_COLLAPSE_RATIO:
        return (f"LinkedIn returned {int(count)} staff a reading after "
                f"{int(prior)}; a fall of more than 90% between two "
                f"readings is a bad reading, not a staffing change")
    if large and abs(count - prior) > HEADCOUNT_LARGE_MOVE * prior:
        return (f"LinkedIn returned {int(count)} staff a reading after "
                f"{int(prior)}; a company of 1,000 or more does not move by "
                f"more than 30% between two readings, so this waits for the "
                f"next reading to agree")
    return None


def _backfill_baseline_from_profile(conn, *, market_id: int, brand_id: int,
                                    profile: Dict[str, Any]) -> None:
    """Fill in registry fields a LinkedIn profile can answer, but only the
    ones still blank.

    A vendor added through "Add vendor" gets ``baseline = {}`` — nothing ever
    filled in country, founded year or headcount for it, because those fields
    were only ever populated once, by the CSV registry import
    (``market_import.py``). The LinkedIn profile collector already fetches
    exactly this data into ``bw_vendor_snapshots`` on every run; this is what
    promotes it into the ``baseline`` fields the Vendors table and its filters
    actually read. Never overwrites a value the import (or an earlier run)
    already set — a live reading is a fallback for "we never had this",
    not a correction to a curated one.
    """
    baseline = dict(conn.execute(text("""
        SELECT baseline FROM bw_market_brands WHERE market_id = :m AND brand_id = :b
    """), {"m": market_id, "b": brand_id}).scalar() or {})
    changed = False

    country = _country_name(profile.get("country"))
    if country and not baseline.get("hq_country"):
        baseline["hq_country"] = country
        changed = True

    founded = profile.get("founded")
    if founded and not baseline.get("founded_year"):
        baseline["founded_year"] = founded
        changed = True

    employees = profile.get("employee_count")
    if employees is not None:
        metrics = dict(baseline.get("metrics") or {})
        if metrics.get("employee_count") is None:
            metrics["employee_count"] = employees
            baseline["metrics"] = metrics
            changed = True

    if changed:
        conn.execute(text("""
            UPDATE bw_market_brands SET baseline = CAST(:b AS JSONB), updated_at = NOW()
            WHERE market_id = :m AND brand_id = :bid
        """), {"b": json.dumps(baseline), "m": market_id, "bid": brand_id})


def ingest_profiles(conn, *, run: Dict[str, Any], records: List[dict],
                    url_to_brand: Dict[str, int]) -> Dict[str, int]:
    """Map Bright Data company profiles onto snapshots.

    A record whose company URL we cannot resolve is counted as unmatched rather
    than guessed at: an unresolvable profile is a broken identifier, which is a
    review task, not a measurement of some other vendor.
    """
    from app.services.brightdata_linkedin import (
        map_company_profile, normalize_linkedin_key,
    )

    stored = unchanged = unmatched = provider_errors = implausible = 0
    for raw in records:
        if not isinstance(raw, dict):
            continue
        if raw.get("error") or raw.get("error_code"):
            provider_errors += 1
            unmatched += 1
            continue
        mapped = map_company_profile(raw)
        key = normalize_linkedin_key(mapped.get("url"))
        brand_id = url_to_brand.get(key or "")
        if not brand_id and isinstance(raw.get("input"), dict):
            # LinkedIn redirects a renamed page (intezer-labs -> intezer), and
            # the record carries the new URL. The URL we asked for still names
            # the vendor; without this fallback the profile is thrown away.
            input_key = normalize_linkedin_key(raw["input"].get("url"))
            if url_to_brand.get(input_key or ""):
                key, brand_id = input_key, url_to_brand[input_key]
                logger.info("linkedin profile %s now resolves to %s; matched "
                            "by the requested URL", input_key, mapped.get("url"))
        if not brand_id:
            unmatched += 1
            continue
        reason = implausible_headcount(conn, market_id=run["market_id"],
                                       brand_id=brand_id, mapped=mapped)
        if reason:
            # Kept, under its own type, so no page reads it as a headcount
            # and the next reading can be compared with it.
            implausible += 1
            logger.warning("linkedin profile for brand %s set aside: %s",
                           brand_id, reason)
            store_snapshot(
                conn, market_id=run["market_id"], brand_id=brand_id,
                source="linkedin_company_profile",
                snapshot_type=IMPLAUSIBLE_PROFILE,
                provider_item_id=key or str(mapped.get("company_id") or brand_id),
                data={**mapped, "employee_count": None,
                      "employee_count_rejected": mapped.get("employee_count"),
                      "employee_count_reject_reason": reason},
                run_id=run["id"],
            )
            continue
        created = store_snapshot(
            conn, market_id=run["market_id"], brand_id=brand_id,
            source="linkedin_company_profile", snapshot_type="profile",
            provider_item_id=key or str(mapped.get("company_id") or brand_id),
            data=mapped, run_id=run["id"],
        )
        if created:
            stored += 1
            _backfill_baseline_from_profile(
                conn, market_id=run["market_id"], brand_id=brand_id, profile=mapped)
        else:
            unchanged += 1
    return {"stored": stored, "unchanged": unchanged, "unmatched": unmatched,
            "provider_errors": provider_errors, "implausible": implausible}


def _post_social_meta(mapped: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Reach and shape for one post, for ``articles.social_meta``.

    Only the fields worth keeping. The mapper also returns the full post body,
    which is already the article summary, and the post's image, kept since
    2026-08-29 so the front page can show it.
    """
    engagement = mapped.get("engagement")
    engagement = engagement if isinstance(engagement, dict) else {}
    meta = {
        "platform": "linkedin",
        "author": mapped.get("author"),
        "post_type": mapped.get("post_type"),
        # Carried so the entity layer can tell the company speaking from the
        # company resharing somebody else, and from a person's post that the
        # discovery happened to return. Both were being recorded as the
        # vendor's own claim.
        "account_type": mapped.get("account_type"),
        "is_repost": mapped.get("is_repost"),
        "hashtags": (mapped.get("hashtags") or [])[:20],
        "likes": engagement.get("likes"),
        "comments": engagement.get("comments"),
        "shares": engagement.get("shares"),
        "followers": engagement.get("followers"),
        "image_url": mapped.get("image_url"),
    }
    # A row of nothing but nulls is worse than no row — it reads as "measured,
    # and measured zero".
    if not any(meta[k] is not None for k in
               ("likes", "comments", "shares", "followers")) \
            and not meta["hashtags"] and not meta["post_type"]:
        return None
    return {k: v for k, v in meta.items() if v is not None and v != []}


def posts_max_age_days() -> int:
    """How far back an ingested company post may be dated. 0 disables it."""
    import os
    try:
        return max(0, int(os.getenv("MARKET_POSTS_MAX_AGE_DAYS", "") or 90))
    except ValueError:
        return 90


def ingest_posts(conn, *, run: Dict[str, Any], records: List[dict],
                 url_to_brand: Dict[str, int],
                 brand_names: Dict[int, str]) -> Dict[str, int]:
    """Map company posts onto articles and attribute them.

    Attribution is direct: we asked for this company's page, so a post from it
    is that company's. No term gate — unlike a full-text search against SEC or
    Crossref, a vendor's own post routinely never names the vendor.

    **Old posts are dropped here.** The posts dataset cannot filter by date and
    over-delivers against ``limit_per_input``, so a run returns a slice of a
    company's history rather than its latest few. ``trigger_posts`` already
    said recency was "enforced when the records are ingested"; it was not, and
    the consequence showed on the oviva market: of 387 posts collected in a
    month only 18 were published in that month, the rest reaching back a year.
    Each one became an event dated when it was published, so a 30-day report
    saw almost nothing while the review model was paid to read all of them.

    A post with no date is kept — we cannot say it is old.
    """
    max_age = posts_max_age_days()
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_age)) if max_age else None
    from app.services.brightdata_linkedin import (
        map_company_post, normalize_linkedin_key,
    )

    stored = attributed = full_texts = dropped = unmatched = stale = 0
    provider_errors = sum(1 for r in records if isinstance(r, dict)
                          and (r.get("error") or r.get("error_code")))
    for raw in records:
        if not isinstance(raw, dict):
            continue
        mapped = map_company_post(raw)
        if not mapped:
            # No stable id or no text: an item we cannot dedup would re-land on
            # every single run.
            dropped += 1
            continue
        key = normalize_linkedin_key(mapped.get("company_url"))
        brand_id = url_to_brand.get(key or "")
        uri = mapped.get("url")
        if not brand_id or not uri:
            unmatched += 1
            continue
        display_name = brand_names.get(brand_id, "")
        published = mapped.get("published_at")
        if (cutoff is not None and isinstance(published, datetime)
                and published.astimezone(timezone.utc) < cutoff):
            stale += 1
            continue
        is_new = land_article(
            conn, uri=uri, title=mapped["title"], summary=mapped.get("summary"),
            news_source="linkedin", topic=f"{display_name} - Brand Watch",
            published_at=(published.strftime("%Y-%m-%dT%H:%M:%S.%fZ")
                          if isinstance(published, datetime) else None),
            category="Product & Innovation", bias_source="vendor:linkedin",
            social_meta=_post_social_meta(mapped),
        )
        if is_new:
            stored += 1
        # The whole post, on every pass so a post the provider returns again
        # is filled in. The article's summary keeps only the first 1,000
        # characters, and the review was reading that: 16% of the AI SOC
        # market's posts were cut, and a summary written from a cut post
        # supplied what was missing ("Free", weekly sample W44).
        full_texts += int(keep_full_text(conn, uri, mapped.get("content"),
                                         f"{display_name} - Brand Watch"))
        # Attribute on every pass, not just the first: an article that landed
        # before this vendor joined the market still needs the link.
        attributed += 1 if attribute(
            conn, brand_id=brand_id, uri=uri, title=mapped["title"],
            summary=mapped.get("summary") or "", source=LINKEDIN_POST_SOURCE,
        ) else 0
    return {"stored": stored, "attributed": attributed, "full_texts": full_texts,
            "dropped": dropped, "unmatched": unmatched, "stale": stale,
            "provider_errors": provider_errors}


# ---------------------------------------------------------------------------
# Collection setup — market terms, not 82 vendor names
# ---------------------------------------------------------------------------
#
# The point of a market is to report on the market. What gets collected is
# therefore the market's own language — "SOC automation", "autonomous SOC",
# "alert triage AI" — and the vendor registry is what we measure that coverage
# against, not 82 separate things to monitor.
#
# Searching all 82 names instead would be worse on every axis. A third of this
# registry is single-word and several are ordinary words (Nua, Joon, Mave,
# Cantina), so it pulls a media company, a first name and a restaurant. It
# spends provider quota proportional to registry size. And it answers the wrong
# question: a market brief is about where the category is moving, not about who
# was mentioned most often.
#
# Vendor names stay available as an opt-in second set for the cases where a
# specific company's coverage matters — but they are off by default.

# Sensible starting terms when a market has none configured. Editable per
# market through ``bw_markets.config['collection_terms']``.
DEFAULT_MARKET_TERMS: List[str] = []

# Names that are not safe to search bare. Most are ordinary words that happen
# to be vendor names, where the bare term is a noise generator; the length
# check below also catches anything short.
#
# "uipath" is here for a different reason. It is distinctive, but the company
# is a general automation platform tracked in the Enterprise Test Automation
# market for its testing line only, so a bare search returns its whole RPA and
# agentic-automation output. Qualified, the collector demands the market's
# qualifier word alongside it, which is exactly the scope that market wants.
_AMBIGUOUS_NAMES = {
    "nua", "joon", "mave", "zaun", "cantina", "mate", "beacon", "sevii",
    "crogl", "prophet", "radiant", "method", "variance", "intrinsic",
    "andesite", "almanax", "opnova", "cotool", "elezar",
    "uipath",
}

# Appended to an ambiguous name so the collector requires both words.
#: Identifier kind holding what a vendor should be *searched* as, when that
#: differs from how the report should *name* it.
#:
#: The planner used to build a vendor's keyword from ``display_name`` alone,
#: and a display name is written for a reader, not for a search engine.
#: sunstar's oral-care market tracks "P&G Oral-B", which tells a reader who
#: owns the brand and appears in its own corpus **zero** times against 380 for
#: "Oral-B". The generated keyword was correct and matched nothing.
#:
#: Fixing that by hand in ``monitored_keywords`` does not hold: the next
#: ``setup_market_collection`` syncs the group to the plan by difference, so a
#: keyword the plan no longer contains is deleted. The override belongs in the
#: registry, where the planner reads it and a re-run regenerates the same
#: answer.
#:
#: Only the display name is replaced. Qualification, quoting and the
#: ambiguous-name rules all still apply to whatever is set here.
SEARCH_NAME_KIND = "search_name"

DEFAULT_QUALIFIER = "security"

# Below this, a single-word name is too short to stand alone whatever it says.
MIN_STANDALONE_LENGTH = 6


# Vendor names that are also ordinary English words. Deliberately narrower
# than ``_AMBIGUOUS_NAMES`` above, which is a *collection search* list: a
# search provider returns junk for a short query whatever the word is, so that
# list includes distinctive-but-short names like "crogl" and "opnova".
#
# Classification is a different problem. It matches against an article already
# in hand, with word boundaries, so a short distinctive name is safe — measured
# against 48,012 analysed articles, "Crogl" matched none and "7ai" matched one.
# Only real words still over-match: "Intrinsic" 15 and "Variance" 13, none of
# them about either company. Qualifying the distinctive names as well would
# make the classifier miss the mentions it exists to find.
_WORD_NAMES = {
    "variance", "intrinsic", "prophet", "beacon", "method", "radiant",
    "cantina", "mate", "sage", "spark", "summit", "vertex", "apex",
}


def brand_keywords_for_vendor(display_name: str, aliases=(),
                              qualifier: str = DEFAULT_QUALIFIER) -> List[str]:
    """Keywords safe to hand Brand Watcher's classifier for one vendor.

    Different job from ``keyword_for_vendor``, which builds a *search* term for
    a collection provider. This builds the list the classifier matches against
    an article it already has, and the failure mode is the same one in reverse:
    an ordinary word used as a company name attributes unrelated articles to
    that company.

    A multi-word name is specific enough on its own. A single word gets the
    qualifier only when it is a word in its own right.
    """
    names = [n for n in ([display_name] + list(aliases)) if n and n.strip()]
    out: List[str] = []
    for raw in names:
        name = raw.split("(")[0].strip() if "(" in raw else raw.strip()
        if not name:
            continue
        needs_qualifier = " " not in name and name.lower() in _WORD_NAMES
        term = f"{name} {qualifier}" if needs_qualifier else name
        if term not in out:
            out.append(term)
    return out


def keyword_for_vendor(display_name: str, qualifier: str = DEFAULT_QUALIFIER) -> tuple:
    """Return ``(keyword, qualified)`` for one vendor name.

    A multi-word name is already specific enough to stand alone. A single word
    is only safe when it is long and not an ordinary word; otherwise it gets a
    qualifier so the collector demands both terms.
    """
    name = (display_name or "").strip()
    # Drop a parenthetical: "Variance (was Intrinsic)" searches as "Variance".
    if "(" in name:
        name = name.split("(")[0].strip()
    if not name:
        return "", False
    if " " in name:
        # Quoted, so the firehose searches the words as an adjacent phrase.
        # Bare, a multi-word name is an AND of its words anywhere in the
        # document: "Mate Security" matched every article containing "mate"
        # and "security" (166 in 30 days, none about the vendor), "Command
        # Zero" matched Zelenskyy and Kim Jong Un. The collector passes a lone
        # quoted phrase through intact (see NewsFirehoseCollector._normalize_query).
        return f'"{name}"', False
    if len(name) >= MIN_STANDALONE_LENGTH and name.lower() not in _AMBIGUOUS_NAMES:
        return name, False
    return f"{name} {qualifier}", True


# The keyword normalizer truncates anything longer at the last word boundary,
# so a term written past this length silently becomes a shorter, broader one —
# "threat detection startup Series A" collects as "threat detection startup".
MAX_KEYWORD_CHARS = 30


def check_term(term: str) -> Optional[str]:
    """Return what a term will actually be searched as, if it differs."""
    t = (term or "").strip().strip('"')
    if len(t) <= MAX_KEYWORD_CHARS:
        return None
    cut = t[:MAX_KEYWORD_CHARS]
    space = cut.rfind(" ")
    return (cut[:space] if space > MAX_KEYWORD_CHARS // 2 else cut).strip()


def market_terms(conn, market_id: int) -> List[str]:
    """The market's own search language, from its config."""
    cfg = conn.execute(text(
        "SELECT config FROM bw_markets WHERE id = :m"), {"m": market_id}).scalar()
    cfg = cfg if isinstance(cfg, dict) else {}
    terms = cfg.get("collection_terms")
    if isinstance(terms, list):
        return [str(t).strip() for t in terms if str(t).strip()]
    return list(DEFAULT_MARKET_TERMS)


# Which vendors get searched by name alongside the market's own terms.
#   none   — market language only
#   funded — vendors with a disclosed raise. The ones with money are the ones
#            shipping, hiring and being written about, so this is the set worth
#            paying to follow by name.
#   all    — every active vendor, including the ones nobody covers
VENDOR_NAME_MODES = ("none", "funded", "all")
DEFAULT_VENDOR_NAME_MODE = "funded"


#: A corpus smaller than this cannot tell a dead keyword from a new market.
#: On a tenant with 200 articles every term matches nothing and the warning is
#: noise; on sunstar's 26,766 a zero means the term is wrong.
MIN_CORPUS_FOR_ZERO_MATCH = 2000


def zero_match_keywords(conn, keywords: Sequence[str]) -> List[Dict[str, Any]]:
    """Planned keywords that match nothing in the articles we already hold.

    A keyword that matches nothing fails silently and permanently. Nothing
    errors, no alert fires, and a term returning no results looks exactly like
    a company having a quiet month — sunstar's oral-care market searched for
    the phrase "P&G Oral-B", which appears zero times in its own 26,766
    articles against 380 for "Oral-B", and would have run daily forever
    finding nothing.

    Checked against our own corpus rather than the providers, because that is
    free and already here. It is a **warning, not a verdict**: the collector
    searches outside, so a term can be sound and still have no local history,
    which is the normal case for a market whose subject we have never
    collected. Below ``MIN_CORPUS_FOR_ZERO_MATCH`` articles the question
    cannot be answered at all and nothing is reported.

    Matching uses ``market_corpus``'s own regex so this agrees with what the
    corpus scan would do, rather than inventing a second rule that could say
    a keyword works when the scan disagrees.
    """
    from app.services.market_corpus import _term_regex

    total = conn.execute(text(
        "SELECT COUNT(*) FROM articles")).scalar() or 0
    if total < MIN_CORPUS_FOR_ZERO_MATCH:
        return []

    out: List[Dict[str, Any]] = []
    for kw in keywords or []:
        # The quotes are the collector's phrase marker, not part of the text.
        term = (kw or "").strip().strip('"')
        rx = _term_regex(term)
        if not rx:
            continue
        hit = conn.execute(text("""
            SELECT 1 FROM articles
             WHERE (COALESCE(title,'') || ' ' || COALESCE(summary,'')) ~* :rx
             LIMIT 1
        """), {"rx": rx}).scalar()
        if not hit:
            out.append({"term": kw, "searched_as": term})
    return out


def plan_market_keywords(conn, market_id: int,
                         qualifier: str = DEFAULT_QUALIFIER,
                         vendor_names: str = DEFAULT_VENDOR_NAME_MODE,
                         check_zero_match: bool = True,
                         ) -> Dict[str, Any]:
    """What a market's collection group would search for. Reads only.

    ``check_zero_match=False`` skips the zero-match warning, which costs one
    full regex scan of ``articles`` per term that matches nothing (14s on
    bugfixing's 233k articles). The market page loads the plan on every visit
    and never shows the warning, so it must not pay for it.

    The market's own language always. Vendor names by mode — funded by default,
    because a raise is the best available proxy for a vendor being active
    enough to generate coverage, and searching all 82 spends quota on companies
    nobody writes about.
    """
    if vendor_names not in VENDOR_NAME_MODES:
        vendor_names = DEFAULT_VENDOR_NAME_MODE

    terms = market_terms(conn, market_id)
    keywords: List[str] = list(dict.fromkeys(terms))
    qualified: List[str] = []
    vendor_keywords: List[str] = []

    rows = conn.execute(text("""
        SELECT b.display_name,
               mb.baseline->'funding_baseline'->>'status' AS funding_status,
               (mb.baseline->'funding_baseline'->>'total_musd')::numeric AS raised,
               -- Every search name, oldest first: one vendor can sell under
               -- two names (Splunk and Cisco XDR are one Cisco SOC offer).
               ARRAY(SELECT i.display_value
                       FROM bw_vendor_identifiers i
                      WHERE i.brand_id = b.id AND i.kind = :search_kind
                        AND i.valid_to IS NULL
                      ORDER BY i.id) AS search_names
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id))
          AND mb.role <> 'excluded'
        ORDER BY mb.sort_order
    """), {"m": market_id, "search_kind": SEARCH_NAME_KIND}).fetchall()

    if vendor_names != "none":
        for display_name, funding_status, raised, search_names in rows:
            if vendor_names == "funded" and (funding_status or "") != "Disclosed":
                continue
            for name in ([n for n in (search_names or []) if n] or [display_name]):
                kw, was_qualified = keyword_for_vendor(name, qualifier)
                if not kw or kw in keywords:
                    continue
                keywords.append(kw)
                vendor_keywords.append(kw)
                if was_qualified:
                    qualified.append(kw)

    # Surface truncation rather than letting a term quietly broaden.
    truncated = [
        {"term": term, "searched_as": shortened}
        for term in keywords
        for shortened in [check_term(term)] if shortened
    ]
    # And surface a term that matches nothing we hold, for the same reason:
    # both fail without saying so. This one is checked at planning time
    # because that is when it costs nothing to change the term.
    try:
        zero_match = (zero_match_keywords(conn, keywords)
                      if check_zero_match else None)
    except Exception as exc:                                       # noqa: BLE001
        # A warning that cannot be computed must not stop a market being set
        # up. Say it is unknown rather than implying every term is fine.
        logger.warning("market %s: zero-match check failed: %s", market_id, exc)
        zero_match = None

    return {
        "market_terms": terms,
        "truncated": truncated,
        "zero_match": zero_match,
        "vendor_keywords": vendor_keywords,
        "keywords": keywords,
        "qualified": qualified,
        "vendors": len(rows),
        "funded_vendors": sum(1 for _n, st, _r, _sn in rows
                              if (st or "") == "Disclosed"),
        "search_name_overrides": {n: sn for n, _st, _r, sn in rows if sn},
        "qualifier": qualifier,
        "vendor_names": vendor_names,
    }


#: Stands in for "&" while a keyword goes through ``normalize_keyword``.
#: A letter run, so nothing else in the normalizer touches it: the boolean-word
#: filter works on whole words, and the invalid-character class is punctuation.
_AMP = "zzampzz"


def normalize_plan_keywords(keywords: List[str]) -> List[str]:
    """Normalize planned keywords, keeping a quoted phrase quoted and its
    ampersand intact.

    ``normalize_keyword`` strips double quotes as invalid characters, which
    would silently turn the phrase search ``keyword_for_vendor`` asks for back
    into the bare AND-of-words form. Normalize the text inside the quotes and
    put them back.

    It strips ``&`` from the same character class, and that is worse, because
    nothing about the result looks wrong. Setting up sunstar's Oral Care market
    wrote P&G's keyword as ``"PG Oral-B"`` — a phrase search for something no
    publication has ever printed, which would have matched nothing silently and
    indefinitely. Any vendor carrying an ampersand has the same problem:
    Procter & Gamble, Johnson & Johnson, AT&T, H&M.

    The ampersand is protected through the call rather than allowed in
    ``normalize_keyword`` itself, which has nineteen call sites whose current
    answers other things depend on. This is the one place that plans a market's
    keywords, so it is the right place to be narrow.
    """
    from app.utils.keyword_normalizer import normalize_keyword
    out: List[str] = []
    for raw in keywords or []:
        if not isinstance(raw, str):
            continue
        term = raw.strip()
        quoted = len(term) >= 2 and term[0] == '"' and term[-1] == '"'
        inner = normalize_keyword(
            (term[1:-1] if quoted else term).replace("&", _AMP))
        if not inner:
            continue
        inner = inner.replace(_AMP, "&")
        kw = f'"{inner}"' if quoted else inner
        if kw not in out:
            out.append(kw)
    return out


def existing_collection_group(conn, market_id: int) -> Optional[Dict[str, Any]]:
    """The keyword group a market's collection already runs through, by id.

    Reads ``bw_markets.config.collection.group_id`` (written by
    ``setup_market_collection``) and returns that group's id, name and topic,
    or None when the market has never been set up or the group is gone.
    """
    gid = conn.execute(text(
        "SELECT config->'collection'->>'group_id' FROM bw_markets WHERE id = :m"),
        {"m": market_id}).scalar()
    if not gid:
        return None
    try:
        gid = int(gid)
    except (TypeError, ValueError):
        return None
    row = conn.execute(text(
        "SELECT id, name, topic FROM keyword_groups WHERE id = :g"),
        {"g": gid}).mappings().fetchone()
    return dict(row) if row else None


def stored_collection_settings(conn, market_id: int) -> Dict[str, str]:
    """The qualifier and vendor-name mode the market was last set up with.

    A re-run that falls back to the defaults instead quietly narrows the
    search: market 2 was set up as "funded", every vendor added after 26 Aug
    was never re-synced, and 52 of 97 vendors went unsearched by name.
    """
    cfg = conn.execute(text(
        "SELECT config->'collection' FROM bw_markets WHERE id = :m"),
        {"m": market_id}).scalar()
    cfg = cfg if isinstance(cfg, dict) else {}
    mode = cfg.get("vendor_names")
    return {
        "qualifier": cfg.get("qualifier") or DEFAULT_QUALIFIER,
        "vendor_names": mode if mode in VENDOR_NAME_MODES
        else DEFAULT_VENDOR_NAME_MODE,
    }


def resync_market_keywords(conn, db, market_id: int, market_name: str
                           ) -> Optional[Dict[str, Any]]:
    """Re-sync an already set-up market's keyword group with its registry.

    Called after a vendor is added, so a new vendor is searched for by name
    from the next cycle. A market that was never set up is left alone: setting
    collection up is a choice that spends quota, and adding a vendor is not
    that choice.
    """
    if not existing_collection_group(conn, market_id):
        return None
    settings = stored_collection_settings(conn, market_id)
    return setup_market_collection(conn, db, market_id, market_name,
                                   qualifier=settings["qualifier"],
                                   vendor_names=settings["vendor_names"],
                                   dry_run=False)


def setup_market_collection(conn, db, market_id: int, market_name: str, *,
                            qualifier: str = DEFAULT_QUALIFIER,
                            vendor_names: str = DEFAULT_VENDOR_NAME_MODE,
                            dry_run: bool = True) -> Dict[str, Any]:
    """Create (idempotently) the market's collection topic and keyword group.

    Two things have to exist together. The keyword group is what collects; the
    config.json topic is what lets the analysis step enrich what was collected.
    A group with no matching topic collects forever and enriches nothing, and
    does it silently.
    """
    plan = plan_market_keywords(conn, market_id, qualifier, vendor_names)
    # A market that already has a collection group is found by the group id
    # stored on the market, never by name. Names drift: market 2 was renamed
    # from "SOC Automation" to "AI in the SOC" after setup, and a re-run keyed
    # on the new name created a second group, a second config.json topic and
    # repointed config.collection at them (2026-09-03). The existing group's
    # topic is kept for the same reason.
    existing_group = existing_collection_group(conn, market_id)
    if existing_group:
        group_name, topic_name = existing_group["name"], existing_group["topic"]
    else:
        group_name = f"{market_name} - Market Watch"
        topic_name = f"Market Monitoring {market_name}"
    plan.update({"group_name": group_name, "topic_name": topic_name,
                 "existing_group_id": existing_group["id"] if existing_group else None,
                 "dry_run": dry_run})
    if not plan["keywords"]:
        # No terms means no collection. Creating an empty group would leave a
        # market that looks configured and gathers nothing.
        plan["error"] = (
            "This market has no collection terms. Add them under "
            "config.collection_terms before setting collection up."
        )
        return plan
    if dry_run:
        return plan

    import json as _json
    import os

    from app.database_query_facade import DatabaseQueryFacade
    from app.routes.brand_watcher_routes import BW_CATEGORIES

    # 1. Topic in config.json. This file is live, UI-edited state, so it is
    #    written atomically and only ever appended to.
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    config_path = os.path.join(base_dir, "config", "config.json")
    with open(config_path) as f:
        config = _json.load(f)
    existing = [t["name"] for t in config.get("topics", [])]
    topic_created = False
    if topic_name not in existing:
        standard = config["topics"][0] if config.get("topics") else {}
        config["topics"].append({
            "name": topic_name,
            "description": (
                f"Market monitoring topic for {market_name}. Tracks vendor "
                "coverage, positioning and material change across the market's "
                "registry."
            ),
            "categories": list(BW_CATEGORIES.keys()),
            "future_signals": [
                "Vendor gaining momentum", "Vendor losing momentum",
                "New entrant", "Consolidation underway",
                "Category boundary shifting", "Funding cycle turning",
                "Customer adoption accelerating", "Competitive threat detected",
            ],
            "sentiment": standard.get("sentiment", [
                "Optimistic", "Cautious", "Neutral", "Concerned", "Pessimistic"]),
            "time_to_impact": standard.get("time_to_impact", [
                "Immediate", "Short-term", "Mid-term", "Long-term"]),
            "driver_types": standard.get("driver_types", [
                "Catalyst", "Accelerator", "Delayer", "Blocker", "Initiator",
                "Terminator", "Unknown"]),
        })
        temp_path = f"{config_path}.temp"
        with open(temp_path, "w") as f:
            _json.dump(config, f, indent=2)
        os.replace(temp_path, config_path)
        topic_created = True
        logger.info("market %s: created config topic '%s'", market_id, topic_name)

    # 2. Keyword group, synced to the plan by difference on a re-run: a vendor
    #    toggled off stops being searched for, a newly funded one starts, and
    #    every keyword that is still planned keeps its row. Deleting and
    #    re-inserting the whole set gave every keyword a new id, which cut
    #    keyword_article_matches.keyword_ids loose from the keyword text and
    #    reset last_checked so the next cycle re-searched everything.
    facade = DatabaseQueryFacade(db, logger)
    group_created = False
    if existing_group:
        group_id = existing_group["id"]
    else:
        group = facade.get_keyword_group_id_by_name_and_topic(group_name, topic_name)
        if group:
            group_id = group[0]
        else:
            group_id = facade.create_group(group_name, topic_name)
            group_created = True

    normalized = normalize_plan_keywords(plan["keywords"])
    current = {row["keyword"]: row["id"]
               for row in facade.get_keywords_for_group(group_id)}
    added = [kw for kw in normalized if kw not in current]
    removed = [kw for kw in current if kw not in normalized]
    for kw in added:
        facade.add_keywords_to_group(group_id, kw)
    for kw in removed:
        facade.delete_keyword(current[kw])
    logger.info("market %s: group %s keywords synced — %d added, %d removed, %d kept",
                market_id, group_id, len(added), len(removed),
                len(normalized) - len(added))

    # Merge into config.collection, not over it: a top-level || replaced the
    # whole collection object and dropped social_group_ids on every re-sync.
    conn.execute(text("""
        UPDATE bw_markets
        SET config = jsonb_set(
                COALESCE(config, '{}'::jsonb), '{collection}',
                COALESCE(config->'collection', '{}'::jsonb) || CAST(:p AS JSONB)),
            updated_at = NOW()
        WHERE id = :m
    """), {"m": market_id, "p": _json.dumps({
        "group_id": group_id, "group_name": group_name,
        "topic_name": topic_name, "keywords": len(normalized),
        "qualifier": qualifier, "vendor_names": vendor_names,
    })})

    plan.update({"group_id": group_id, "group_created": group_created,
                 "topic_created": topic_created,
                 "keywords_written": len(normalized),
                 "keywords_added": added, "keywords_removed": removed})
    return plan


# ---------------------------------------------------------------------------
# Crunchbase and job listings
# ---------------------------------------------------------------------------

CRUNCHBASE_SOURCE = "crunchbase_company"
JOBS_SOURCE = "linkedin_jobs"
#: Listings asked for per company in a LinkedIn jobs run. A company that comes
#: back with this many may have more, so its missing listings say nothing.
JOBS_PER_COMPANY = 20
PITCHBOOK_SOURCE = "pitchbook_company"
ZOOMINFO_SOURCE = "zoominfo_company"
INDEED_SOURCE = "indeed_jobs"


def crunchbase_url_map(conn, market_id: int) -> Dict[str, int]:
    """``{canonical crunchbase url: brand_id}`` for collecting vendors."""
    from app.services.brightdata_linkedin import normalize_crunchbase_key

    rows = conn.execute(text("""
        SELECT i.normalized_value, i.brand_id
        FROM bw_vendor_identifiers i
        JOIN bw_market_brands mb ON mb.brand_id = i.brand_id AND mb.market_id = :m
        WHERE i.kind = 'crunchbase_url' AND i.valid_to IS NULL
          AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id)) AND mb.role <> 'excluded'
    """), {"m": market_id}).fetchall()
    out: Dict[str, int] = {}
    for value, brand_id in rows:
        key = normalize_crunchbase_key(value)
        if key:
            out[key] = brand_id
    return out


def identifier_url_map(conn, market_id: int, kind: str) -> Dict[str, int]:
    """``{url: brand_id}`` for vendors with a manually-recorded identifier of
    this kind.

    Unlike ``crunchbase_url_map``, there is no guess here and no
    normalisation — PitchBook and ZoomInfo profile URLs end in an opaque
    numeric id that cannot be derived from a company name, so a vendor has
    one only if an operator entered it. Whatever they typed is what gets
    collected.
    """
    rows = conn.execute(text("""
        SELECT i.normalized_value, i.brand_id
        FROM bw_vendor_identifiers i
        JOIN bw_market_brands mb ON mb.brand_id = i.brand_id AND mb.market_id = :m
        WHERE i.kind = :k AND i.valid_to IS NULL
          AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id)) AND mb.role <> 'excluded'
    """), {"m": market_id, "k": kind}).fetchall()
    return {value: brand_id for value, brand_id in rows if value}


def ingest_crunchbase(conn, *, run: Dict[str, Any], records: List[dict],
                      url_to_brand: Dict[str, int]) -> Dict[str, int]:
    """Store funding records, and fold the durable facts into the registry.

    The snapshot is the dated observation. The baseline gets the handful of
    fields a vendor table and a filter actually read — round count, last round
    type, investors, and Crunchbase's momentum scores. Dollar amounts are not
    among them because this dataset does not carry any.
    """
    from app.services.brightdata_linkedin import (
        map_crunchbase_company, normalize_crunchbase_key,
    )

    stored = unchanged = unmatched = provider_errors = 0
    for raw in records:
        if not isinstance(raw, dict):
            continue
        if raw.get("error") or raw.get("error_code"):
            provider_errors += 1
            unmatched += 1
            continue
        key = normalize_crunchbase_key(
            (raw.get("input") or {}).get("url") if isinstance(raw.get("input"), dict)
            else None) or normalize_crunchbase_key(raw.get("url"))
        brand_id = url_to_brand.get(key or "")
        mapped = map_crunchbase_company(raw)
        if not brand_id or not mapped:
            unmatched += 1
            continue

        if store_snapshot(
            conn, market_id=run["market_id"], brand_id=brand_id,
            source=CRUNCHBASE_SOURCE, snapshot_type="funding",
            provider_item_id=key or mapped["crunchbase_id"] or str(brand_id),
            data=mapped, run_id=run["id"],
        ):
            stored += 1
        else:
            unchanged += 1

        conn.execute(text("""
            UPDATE bw_market_brands
            SET baseline = baseline || jsonb_build_object('funding_crunchbase',
                                                          CAST(:p AS JSONB)),
                updated_at = NOW()
            WHERE market_id = :m AND brand_id = :b
        """), {"m": run["market_id"], "b": brand_id, "p": json.dumps({
            "rounds": mapped["num_funding_rounds"],
            "last_round": mapped["last_funding_type"],
            "investors": mapped["num_investors"],
            "lead_investors": mapped["lead_investors"],
            "ipo_status": mapped["ipo_status"],
            "operating_status": mapped["operating_status"],
            "growth_score": mapped["growth_score"],
            "heat_score": mapped["heat_score"],
            "cb_rank": mapped["cb_rank"],
            "observed_at": datetime.now(timezone.utc).isoformat(),
        }, default=str)})
    return {"stored": stored, "unchanged": unchanged, "unmatched": unmatched,
            "provider_errors": provider_errors}


def record_run_coverage(conn, run_id: int, *, seen_item_ids: List[str],
                        uncovered_brand_ids: Sequence[int] = ()) -> None:
    """Record on a run which listings it saw, and which vendors it did not
    fully cover.

    ``store_snapshot`` writes nothing for an unchanged listing, so without
    this a run cannot say a listing was still there, and an open role reads
    as last seen on the day we first saw it. ``market_lists.jobs`` compares
    runs on these fields to tell open listings from gone ones.

    Merged as sets, so a batch delivered twice (webhook and poll) records the
    same thing once.
    """
    conn.execute(text("""
        UPDATE bw_collection_runs
           SET metrics = COALESCE(metrics, '{}'::jsonb) || jsonb_build_object(
                   'seen_item_ids', (
                       SELECT COALESCE(jsonb_agg(DISTINCT x), '[]'::jsonb) FROM (
                           SELECT jsonb_array_elements_text(
                                      COALESCE(metrics->'seen_item_ids', '[]'::jsonb)) AS x
                           UNION
                           SELECT jsonb_array_elements_text(CAST(:seen AS JSONB))
                       ) u),
                   'uncovered_brand_ids', (
                       SELECT COALESCE(jsonb_agg(DISTINCT y), '[]'::jsonb) FROM (
                           SELECT jsonb_array_elements(
                                      COALESCE(metrics->'uncovered_brand_ids', '[]'::jsonb)) AS y
                           UNION
                           SELECT jsonb_array_elements(CAST(:unc AS JSONB))
                       ) v))
         WHERE id = :r
    """), {"r": run_id, "seen": json.dumps([str(i) for i in seen_item_ids]),
           "unc": json.dumps(sorted({int(b) for b in uncovered_brand_ids}))})


def ingest_jobs(conn, *, run: Dict[str, Any], records: List[dict],
                url_to_brand: Dict[str, int]) -> Dict[str, int]:
    """Store job listings as hiring observations, one per posting, and record
    on the run which listings it saw (``record_run_coverage``)."""
    from app.services.brightdata_linkedin import (
        map_job_listing, normalize_linkedin_key,
    )

    seen: List[str] = []
    per_brand: Dict[int, int] = {}
    stored = unchanged = unmatched = 0
    provider_errors = sum(
        1 for r in records
        if isinstance(r, dict) and (r.get("error") or r.get("error_code")))
    for raw in records:
        if not isinstance(raw, dict):
            continue
        mapped = map_job_listing(raw)
        if not mapped:
            unmatched += 1
            continue
        key = normalize_linkedin_key(mapped.get("company_url"))
        brand_id = url_to_brand.get(key or "")
        if not brand_id:
            unmatched += 1
            continue
        if not mapped.get("function"):
            # Bright Data stopped sending job_function on 2026-10-01. A posting
            # we saw before then keeps LinkedIn's own label, and with it the
            # record matches the stored one instead of looking changed.
            earlier = conn.execute(text("""
                SELECT data->>'function' FROM bw_vendor_snapshots
                WHERE source = :src AND provider_item_id = :pid
                  AND NULLIF(data->>'function', '') IS NOT NULL
                ORDER BY observed_at DESC LIMIT 1
            """), {"src": JOBS_SOURCE, "pid": mapped["posting_id"]}).scalar()
            if earlier:
                mapped["function"] = earlier
                mapped.pop("function_hint", None)
        seen.append(mapped["posting_id"])
        per_brand[brand_id] = per_brand.get(brand_id, 0) + 1
        if store_snapshot(
            conn, market_id=run["market_id"], brand_id=brand_id,
            source=JOBS_SOURCE, snapshot_type="job_posting",
            provider_item_id=mapped["posting_id"], data=mapped, run_id=run["id"],
        ):
            stored += 1
        else:
            unchanged += 1
    # A company at the cap may have listings we were not sent. A run with
    # error records closes as "partial", which market_lists already ignores.
    record_run_coverage(
        conn, run["id"], seen_item_ids=seen,
        uncovered_brand_ids=[b for b, n in per_brand.items() if n >= JOBS_PER_COMPANY])
    return {"stored": stored, "unchanged": unchanged, "unmatched": unmatched,
            "provider_errors": provider_errors}


def fill_job_functions(conn, run_id: int) -> int:
    """Ask Jev for the function of this run's jobs that still have none.

    Runs after the ingest is committed. It commits before calling Jev, so no
    transaction stays open across the HTTP calls, and the caller must not
    run it on the event loop. The title word list in map_job_listing goes
    first, because it was right more often where it had a guess (60 of 80
    against LinkedIn's own labels on bugfixing, 52 of 75 on panaya); Jev
    covers the titles it has no word for, which on sunstar and oviva is most
    of them. A job Jev does not answer for stays without a function.
    """
    from app.services.job_function_jev import read_functions

    rows = conn.execute(text("""
        SELECT id, data->>'title' AS title, data->>'company' AS company
        FROM bw_vendor_snapshots
        WHERE collection_run_id = :r AND source = :src
          AND NULLIF(data->>'function', '') IS NULL
          AND NULLIF(data->>'function_hint', '') IS NULL
    """), {"r": run_id, "src": JOBS_SOURCE}).mappings().all()
    conn.commit()
    if not rows:
        return 0
    labels = read_functions([dict(r) for r in rows])
    filled = 0
    for row, label in zip(rows, labels):
        if not label or label == "Other":
            continue
        conn.execute(text("""
            UPDATE bw_vendor_snapshots
            SET data = data || jsonb_build_object('function_hint', CAST(:h AS TEXT))
            WHERE id = :id
        """), {"h": label, "id": row["id"]})
        filled += 1
    conn.commit()
    return filled


def ingest_pitchbook(conn, *, run: Dict[str, Any], records: List[dict],
                     url_to_brand: Dict[str, int]) -> Dict[str, int]:
    """Store PitchBook records as firmographic snapshots.

    Same attribution shape as ``ingest_crunchbase`` — a straight collect by
    URL, matched back to a vendor via the URL Bright Data echoes in
    ``input``/``discovery_input``, not by name.
    """
    from app.services.brightdata_linkedin import map_pitchbook_company

    stored = unchanged = unmatched = 0
    for raw in records:
        if not isinstance(raw, dict):
            continue
        inp = raw.get("input") or raw.get("discovery_input")
        url = (inp or {}).get("url") if isinstance(inp, dict) else raw.get("url")
        brand_id = url_to_brand.get(url or "")
        mapped = map_pitchbook_company(raw)
        if not brand_id or not mapped:
            unmatched += 1
            continue
        if store_snapshot(
            conn, market_id=run["market_id"], brand_id=brand_id,
            source=PITCHBOOK_SOURCE, snapshot_type="firmographic",
            provider_item_id=url or str(brand_id), data=mapped, run_id=run["id"],
        ):
            stored += 1
        else:
            unchanged += 1
    return {"stored": stored, "unchanged": unchanged, "unmatched": unmatched}


def ingest_zoominfo(conn, *, run: Dict[str, Any], records: List[dict],
                    url_to_brand: Dict[str, int]) -> Dict[str, int]:
    """Store ZoomInfo records as firmographic snapshots. Same shape as
    ``ingest_pitchbook``."""
    from app.services.brightdata_linkedin import map_zoominfo_company

    stored = unchanged = unmatched = 0
    for raw in records:
        if not isinstance(raw, dict):
            continue
        inp = raw.get("input") or raw.get("discovery_input")
        url = (inp or {}).get("url") if isinstance(inp, dict) else raw.get("url")
        brand_id = url_to_brand.get(url or "")
        mapped = map_zoominfo_company(raw)
        if not brand_id or not mapped:
            unmatched += 1
            continue
        if store_snapshot(
            conn, market_id=run["market_id"], brand_id=brand_id,
            source=ZOOMINFO_SOURCE, snapshot_type="firmographic",
            provider_item_id=url or str(brand_id), data=mapped, run_id=run["id"],
        ):
            stored += 1
        else:
            unchanged += 1
    return {"stored": stored, "unchanged": unchanged, "unmatched": unmatched}


def ingest_indeed_jobs(conn, *, run: Dict[str, Any],
                       records: List[dict]) -> Dict[str, int]:
    """Store Indeed listings as hiring observations, pooled with LinkedIn's
    under the same ``job_posting`` snapshot type — two views of the same
    signal, kept apart only by ``source`` and ``provider_item_id``'s separate
    id namespace, so neither can collide with or double the other.

    Attribution is the ``company_name`` Indeed reports, checked against the
    vendor with ``employer_matches``. The previous plan read
    ``discovery_input.posted_by``; the dataset sample shows ``discovery_input``
    arriving as ``null``, so every record would have gone unmatched — the safe
    failure that was documented, and still a collector returning nothing.

    The check matters because ``keyword_search`` matches job titles as well as
    company names, so a search for one vendor legitimately returns other
    employers' listings. Anything whose reported employer does not contain every
    identifying word of the vendor's name is dropped, and the count is logged
    rather than left to look like an empty market.
    """
    from app.services.brightdata_linkedin import (employer_matches,
                                                  map_indeed_job)

    name_to_brand = {
        name.split("(")[0].strip().lower(): brand_id
        for name, brand_id in conn.execute(text("""
            SELECT b.display_name, b.id FROM bw_brands b
            JOIN bw_market_brands mb ON mb.brand_id = b.id
                                     AND mb.market_id = :m
        """), {"m": run["market_id"]}).fetchall()
    }

    stored = unchanged = unmatched = expired = 0
    # A record the provider could not fetch is not a listing we looked for and
    # did not find. Without this the run closes as `succeeded` with nothing
    # stored, which reads as "Indeed ran and this market has no jobs" — the
    # measured-zero claim the whole metric contract exists to prevent.
    #
    # Not hypothetical: the first live control returned five records for
    # Louisiana-Pacific and every one was `{"error": "Crawler error: ...too
    # many requests", "error_code": "rate_limit"}`. ``ingest_jobs`` has counted
    # these since the LinkedIn dataset did the same thing with `proxy` errors;
    # this ingest was written without it.
    provider_errors = sum(
        1 for r in records
        if isinstance(r, dict) and (r.get("error") or r.get("error_code")))
    for raw in records:
        if not isinstance(raw, dict):
            continue
        mapped = map_indeed_job(raw)
        if not mapped:
            unmatched += 1
            continue
        # An expired listing is not an open role. Kept out rather than stored
        # and filtered later, because the hiring counts read every stored
        # job_posting row and would include it.
        if mapped.get("is_expired"):
            expired += 1
            continue

        # Attribution is the employer Indeed reports, checked against the
        # vendor we searched for. `discovery_input` was the previous plan and
        # the dataset sample shows it arriving as null, so nothing would have
        # matched. `company_name` is the field that is populated.
        #
        # The check is not a formality: `keyword_search` matches job titles as
        # well as companies, so a search for one vendor legitimately returns
        # other employers' jobs.
        reported = (mapped.get("company") or "").strip()
        brand_id = None
        for name, bid in name_to_brand.items():
            if employer_matches(name, reported):
                brand_id = bid
                break
        if not brand_id:
            unmatched += 1
            continue
        if store_snapshot(
            conn, market_id=run["market_id"], brand_id=brand_id,
            source=INDEED_SOURCE, snapshot_type="job_posting",
            provider_item_id=mapped["posting_id"], data=mapped, run_id=run["id"],
        ):
            stored += 1
        else:
            unchanged += 1
    if unmatched:
        logger.info("indeed: %d listing(s) belonged to another employer and "
                    "were dropped", unmatched)
    if provider_errors:
        logger.info("indeed: %d of %d records were provider errors, so this run "
                    "is not evidence that these vendors have no listings",
                    provider_errors, len(records))
    return {"stored": stored, "unchanged": unchanged, "unmatched": unmatched,
            "expired": expired, "provider_errors": provider_errors}


def seed_crunchbase_urls(conn, market_id: int) -> Dict[str, int]:
    """Give each collecting vendor a guessed Crunchbase URL.

    Crunchbase's slug usually matches the company name slugified — measured at
    roughly two in three on this registry. A miss returns a dead page, costs one
    record, and is recorded as unverified so it can be corrected rather than
    silently retried forever.
    """
    from app.services.brightdata_linkedin import crunchbase_url_for

    rows = conn.execute(text("""
        SELECT mb.brand_id, b.name AS slug FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id))
          AND mb.role <> 'excluded'
          AND NOT EXISTS (SELECT 1 FROM bw_vendor_identifiers i
                          WHERE i.brand_id = mb.brand_id
                            AND i.kind = 'crunchbase_url' AND i.valid_to IS NULL)
    """), {"m": market_id}).fetchall()
    added = 0
    for brand_id, slug in rows:
        url = crunchbase_url_for(slug)
        # A guess we closed for this vendor (wrong company) stays closed.
        # Without the brand check the next run re-opened the same URL, and
        # four vendors read a stranger's funding again from 9 Oct 2026.
        added += conn.execute(text("""
            INSERT INTO bw_vendor_identifiers
                (brand_id, kind, normalized_value, display_value, provenance)
            SELECT :b, 'crunchbase_url', CAST(:u AS TEXT), :u,
                   CAST(:p AS JSONB)
            WHERE NOT EXISTS (
                SELECT 1 FROM bw_vendor_identifiers
                WHERE kind = 'crunchbase_url'
                  AND normalized_value = CAST(:u AS TEXT) AND valid_to IS NULL)
              AND NOT EXISTS (
                SELECT 1 FROM bw_vendor_identifiers
                WHERE kind = 'crunchbase_url' AND brand_id = :b
                  AND normalized_value = CAST(:u AS TEXT))
        """), {"b": brand_id, "u": url,
               "p": json.dumps({"source": "slug_guess", "verified": False})}).rowcount
    return {"seeded": added, "candidates": len(rows)}


def _ingest_for_source(conn, *, run: Dict[str, Any],
                      records: List[dict]) -> Dict[str, int]:
    """Route a delivered batch to the right ingest by its run's source.

    One dispatcher so the poll loop, the reconciler and the webhook cannot
    drift apart about what a source means.
    """
    source = run["source"]
    if source == LINKEDIN_POST_SOURCE:
        url_map, names = linkedin_url_map(conn, run["market_id"])
        return ingest_posts(conn, run=run, records=records,
                            url_to_brand=url_map, brand_names=names)
    if source == CRUNCHBASE_SOURCE:
        return ingest_crunchbase(conn, run=run, records=records,
                                 url_to_brand=crunchbase_url_map(conn, run["market_id"]))
    if source == JOBS_SOURCE:
        url_map, _ = linkedin_url_map(conn, run["market_id"])
        return ingest_jobs(conn, run=run, records=records, url_to_brand=url_map)
    if source == PITCHBOOK_SOURCE:
        return ingest_pitchbook(
            conn, run=run, records=records,
            url_to_brand=identifier_url_map(conn, run["market_id"], "pitchbook_url"))
    if source == ZOOMINFO_SOURCE:
        return ingest_zoominfo(
            conn, run=run, records=records,
            url_to_brand=identifier_url_map(conn, run["market_id"], "zoominfo_url"))
    if source == INDEED_SOURCE:
        return ingest_indeed_jobs(conn, run=run, records=records)
    url_map, _ = linkedin_url_map(conn, run["market_id"])
    return ingest_profiles(conn, run=run, records=records, url_to_brand=url_map)


def _record_provider_error_coverage(conn, run: Dict[str, Any],
                                    records: List[dict], result: Dict[str, int]) -> None:
    """Keep a failed input distinct from a vendor successfully returning zero."""
    errors = [r for r in records if isinstance(r, dict)
              and (r.get("error") or r.get("error_code"))]
    if not errors:
        return
    from app.services import brightdata_linkedin as bd

    if run["source"] == CRUNCHBASE_SOURCE:
        url_map = crunchbase_url_map(conn, run["market_id"])
        normalize = bd.normalize_crunchbase_key
    elif run["source"] in (LINKEDIN_POST_SOURCE, "linkedin_company_profile", JOBS_SOURCE):
        url_map, _ = linkedin_url_map(conn, run["market_id"])
        normalize = bd.normalize_linkedin_key
    else:
        url_map, normalize = {}, lambda value: None
    failed = set()
    unmatched = 0
    for record in errors:
        inputs = [record.get("input"), record.get("discovery_input")]
        urls = [i.get("url") for i in inputs if isinstance(i, dict)]
        urls.extend([record.get("company_url"), record.get("url")])
        brand = None
        for url in urls:
            brand = url_map.get(normalize(url) or "")
            if brand is not None:
                break
        if brand is not None:
            failed.add(int(brand))
        else:
            unmatched += 1
    conn.execute(text("""UPDATE bw_collection_runs
        SET metrics = COALESCE(metrics, '{}'::jsonb) || CAST(:coverage AS JSONB)
        WHERE id = :r"""), {"r": run["id"], "coverage": json.dumps({
            "provider_error_records": len(errors),
            "provider_error_brand_ids": sorted(failed),
            "unattributed_provider_errors": unmatched})})
    result["provider_errors"] = len(errors)


def ingest_for_source(conn, *, run: Dict[str, Any],
                      records: List[dict]) -> Dict[str, int]:
    """Ingest once and preserve failed-input coverage before closing the run.

    Both webhook delivery and polling use this dispatcher. Failed brands are
    matched only by registered input URLs, never by employer display names.
    """
    result = _ingest_for_source(conn, run=run, records=records)
    _record_provider_error_coverage(conn, run, records, result)
    return result
