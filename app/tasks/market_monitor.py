"""Market Monitor collection loop.

Vendors collect on their own twelve- or twenty-four-hour cadence. Nothing in a
vendor market moves faster than that in a way anyone could act on: a funding
round, a product launch or a rebrand is no less true half a day later.

Four surfaces, cheapest first:

1. **Feed discovery** — find a vendor's RSS/Atom feeds once and register them.
   Free after the first look.
2. **Page state** — the parts of a site with no feed: pricing, customers,
   partners, careers, trust. A fetch produces a snapshot; a semantic diff
   against the last one is the signal.
3. **LinkedIn company posts** — vendor-authored coverage, via Bright Data.
4. **LinkedIn company profiles** — headcount and followers, weekly. Slowest and
   most expensive per unit of news, so it goes last and least often.

Unlike the SaaS build there is no Redis leader lock: the monolith runs one
process, so the loop cannot race itself across workers.

Every provider call is bracketed by a ``bw_collection_runs`` row, so "failed"
and "nothing new" are different states in the UI rather than a shared silence.
"""

import asyncio
import threading
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

from app.database import get_database_instance
from app.services import market_collect as mc

logger = logging.getLogger(__name__)

# Short outer sleep so a newly-enabled market starts within minutes; the real
# spacing is the per-(market, source) cadence below.
OUTER_SLEEP_SECONDS = 10 * 60

INITIAL_LOOKBACK = timedelta(days=30)

# Consecutive failures before a source is left alone for a cycle. A provider
# outage should cost one attempt per tick, not one per vendor per tick.
CIRCUIT_THRESHOLD = 3

SOURCE_POSTS = "linkedin_company_post"
SOURCE_PROFILE = "linkedin_company_profile"
SOURCE_PAGES = "vendor_web"
SOURCE_PUBLISHER_ARTICLES = "vendor_publisher_articles"
SOURCE_DISCOVERY = "vendor_web_discovery"
SOURCE_ATS_JOBS = "ats_jobs"
SOURCE_ATS_DISCOVERY = "ats_discovery"
SOURCE_CANDIDATES = "funding_discovery"
SOURCE_CRUNCHBASE = mc.CRUNCHBASE_SOURCE
SOURCE_JOBS = mc.JOBS_SOURCE
# Manual-only for now (queued only from a vendor's own "Fetch now", never on
# the market-wide cadence below): PitchBook and ZoomInfo need a URL an
# operator entered by hand, since neither can be guessed the way Crunchbase's
# can, and Indeed's employer-attribution field (posted_by) is an inference
# from the request sample's field name, not yet confirmed against a real
# response. None of the three are in _poll_market's scheduled branches.
SOURCE_PITCHBOOK = mc.PITCHBOOK_SOURCE
SOURCE_ZOOMINFO = mc.ZOOMINFO_SOURCE
SOURCE_INDEED = mc.INDEED_SOURCE
# Reads the article corpus we already hold. Calls no provider,
# so it is not subject to the budget cap.
SOURCE_CORPUS = "corpus_match"
SOURCE_FOLLOW = "watchlist_posts"   # followed accounts' timelines, kept when they touch the market
# Reads vendor posts we already collected and judges each one.
# Costs a cheap model call per 20 posts, not a provider fetch.
SOURCE_POST_REVIEW = "post_review"
# Turns reviewed posts, profile readings, funding, page changes and job
# postings into entity events, which the Findings view reads. Local, free;
# gated by ENTITY_INTELLIGENCE_EVENTS_ENABLED. Until 31 August 2026 nothing
# scheduled the extractors, so Findings froze on the backfill's last day.
SOURCE_EVENTS = "entity_events"
# Writes the previous month's briefing, once that month is over.
SOURCE_BRIEFING = "monthly_briefing"
# Writes the previous week's (Monday to Sunday) briefing, once that week is
# over. Until 4 November 2026 only the monthly one was scheduled, so every
# "Week of" row was written by hand from the Reports tab, days late or never.
SOURCE_WEEKLY_BRIEFING = "weekly_briefing"
# Profiles the most active voices that have no profile yet, a few a day.
# Each one is two xpoz calls and one short model call.
SOURCE_VOICE_PROFILES = "voice_profiles"
# Jev reads each new practitioner post once: on topic, and saying something.
SOURCE_SOCIAL_CHECK = "social_check"
# The "Wider market" strip: other companies' news, written and checked.
SOURCE_WIDER_REVIEW = "wider_review"
# Each company an item is credited to must be one its sources say did it.
SOURCE_ACTOR_REVIEW = "actor_review"
# Reddit posts that look seeded (docs/SPEC_reddit_seeding_detection.md).
SOURCE_SEEDING = "seeding_detection"

PROVIDER_BRIGHTDATA = "brightdata"
PROVIDER_INTERNAL = "internal"

_background_task_status: Dict[str, Any] = {
    "running": False,
    "last_check_time": None,
    "last_error": None,
    "markets_polled": 0,
}


def get_task_status() -> Dict[str, Any]:
    return _background_task_status.copy()


def _env_int(name: str, default: int) -> int:
    try:
        return max(1, int(os.getenv(name, "") or default))
    except ValueError:
        return default


def _enabled() -> bool:
    return (os.getenv("MARKET_MONITORING_ENABLED", "false").strip().lower()
            in ("1", "true", "yes", "on"))


def _max_vendors_per_run() -> int:
    return _env_int("MARKET_MAX_VENDORS_PER_RUN", 20)


def _posts_per_vendor() -> int:
    """How many recent posts to buy per vendor per run.

    Bright Data bills per record delivered and its posts dataset cannot filter
    by date, so this bound is the only cost lever the post source has. Left at
    the client default of 25 it bought 2,020 records a run twice a day for the
    AI-in-the-SOC market and kept about three of them, which was 98% of that
    market's provider spend (91.29 of 92.85 in September 2026).

    Five covers the busiest single day any one vendor managed over the two
    weeks to 21 Sep 2026; the median vendor posts 1.2 times a day and the 95th
    percentile is 2. Raise it if the cadence goes slower than daily, because
    the bound is per run and a missed post is not re-offered.
    """
    return _env_int("MARKET_POSTS_PER_VENDOR", 5)


def _monthly_budget() -> float:
    try:
        return float(os.getenv("MARKET_MONTHLY_BUDGET_USD", "") or 0)
    except ValueError:
        return 0.0


# The floor. A market source polled faster than this is spending money to learn
# nothing sooner — the whole reason market topics are off the 15-minute loop.
MIN_INTERVAL_HOURS = 6


def source_config(conn, market_id: int) -> Dict[str, Any]:
    """Per-source overrides from ``bw_markets.config['sources']``."""
    cfg = conn.execute(text(
        "SELECT config->'sources' FROM bw_markets WHERE id = :m"),
        {"m": market_id}).scalar()
    return cfg if isinstance(cfg, dict) else {}


def source_enabled(conn, market_id: int, source: str) -> bool:
    """A source is on unless the market says otherwise."""
    entry = source_config(conn, market_id).get(source)
    if isinstance(entry, dict) and entry.get("enabled") is False:
        return False
    return True


def cadence_for(conn, market_id: int, source: str) -> timedelta:
    """The market's own interval for a source, or the default.

    Clamped at the floor: an operator can slow a source down as far as they
    like, and speed it up only to the point where the next reading could
    plausibly differ from the last.
    """
    entry = source_config(conn, market_id).get(source)
    if isinstance(entry, dict) and entry.get("interval_hours"):
        try:
            hours = max(MIN_INTERVAL_HOURS, int(entry["interval_hours"]))
            return timedelta(hours=hours)
        except (TypeError, ValueError):
            pass
    return cadence(source)


def cadence(source: str) -> timedelta:
    """Default hours between runs of a source.

    Two knobs, not eight. Posts and pages move on the fast cadence; profiles
    and rediscovery on the slow one, multiplied out because a headcount that
    changes by one person a week does not repay a daily reading.
    """
    fast = timedelta(hours=_env_int("MARKET_POLL_INTERVAL_HOURS", 12))
    slow = timedelta(hours=_env_int("MARKET_SLOW_POLL_INTERVAL_HOURS", 24))
    return {
        SOURCE_POSTS: fast,
        SOURCE_PAGES: fast,
        SOURCE_PUBLISHER_ARTICLES: timedelta(hours=4),
        SOURCE_PROFILE: slow * 7,     # weekly
        SOURCE_CRUNCHBASE: slow * 7,  # weekly — rounds do not close daily
        SOURCE_JOBS: slow * 3,        # twice weekly — the spec's hiring signal
        SOURCE_CANDIDATES: slow,      # daily — reads what we already collected
        SOURCE_CORPUS: timedelta(hours=4),  # free and local; a daily read left the news river a day stale
        SOURCE_FOLLOW: fast,          # followed accounts: a timeline read per account
        SOURCE_POST_REVIEW: slow,     # daily — reads what posts arrived
        SOURCE_EVENTS: slow,          # daily — after the review, reads what it judged
        SOURCE_BRIEFING: slow,        # daily check; writes once a month
        SOURCE_WEEKLY_BRIEFING: slow, # daily check; writes once a week
        SOURCE_VOICE_PROFILES: slow,  # daily, capped by MARKET_PROFILE_DAILY
        SOURCE_SOCIAL_CHECK: timedelta(hours=4),  # with the corpus match
        SOURCE_WIDER_REVIEW: timedelta(hours=4),  # with the corpus match
        SOURCE_ACTOR_REVIEW: timedelta(hours=4),  # with the corpus match
        SOURCE_SEEDING: slow,         # daily; local, plus a capped number of Xpoz lookups
        SOURCE_DISCOVERY: slow * 30,  # monthly, plus after a redirect
    }.get(source, slow)


# ---------------------------------------------------------------------------
# Scheduling state, read from the run log rather than a second table
# ---------------------------------------------------------------------------

def _last_success(conn, market_id: int, source: str) -> Optional[datetime]:
    """When the market-wide sweep for this source last completed usefully.

    Market-wide only (``brand_id IS NULL``). A vendor's own "Fetch now" is a
    run for the same source, and counting it here restarted the weekly clock
    every time somebody read one vendor by hand: the Crunchbase sweep ran on
    20 August and then never, because a single-vendor read landed inside
    every following week, and 66 of 86 vendors were never read at all.
    A provider batch with documented per-vendor errors also closes the market
    cadence. Successful vendors must not be billed again every ten minutes
    because another vendor's page is dead; the failed policies retain their
    error/backoff and the run remains visibly partial.
    """
    return conn.execute(text("""
        SELECT MAX(started_at) FROM bw_collection_runs
        WHERE market_id = :m AND source = :s
          AND (status = 'succeeded' OR (status = 'partial'
               AND (metrics ? 'provider_error_brand_ids'
                    OR (source = 'vendor_publisher_articles' AND metrics ? 'publisher_channels'))))
          AND brand_id IS NULL
    """), {"m": market_id, "s": source}).scalar()


def _in_flight(conn, market_id: int, source: str) -> bool:
    """Whether a batch for this source is already with the provider.

    Without this the cadence check only looks at the last *success*, so a job
    that takes longer than one tick looks overdue and fires again — two paid
    batches for the same twelve-hour window. Observed once: run 8 was still
    collecting when run 9 was queued ten minutes later.
    """
    return bool(conn.execute(text("""
        SELECT 1 FROM bw_collection_runs
        WHERE market_id = :m AND source = :s AND status IN ('queued', 'running')
        LIMIT 1
    """), {"m": market_id, "s": source}).fetchone())


_INPUT_RECEIPTS = (SOURCE_POSTS, SOURCE_PAGES, SOURCE_FOLLOW, SOURCE_PROFILE,
                   SOURCE_CRUNCHBASE, SOURCE_ATS_JOBS, SOURCE_JOBS)
_PUBLICATION_DEPENDENCIES = {
    SOURCE_CORPUS: (SOURCE_PAGES, SOURCE_FOLLOW),
    SOURCE_POST_REVIEW: (SOURCE_POSTS, SOURCE_PAGES, SOURCE_CORPUS, SOURCE_FOLLOW,
                         SOURCE_PUBLISHER_ARTICLES),
    SOURCE_EVENTS: (*_INPUT_RECEIPTS, SOURCE_POST_REVIEW),
    SOURCE_WIDER_REVIEW: (SOURCE_CORPUS, SOURCE_POST_REVIEW),
    SOURCE_ACTOR_REVIEW: (SOURCE_POST_REVIEW, SOURCE_CORPUS, SOURCE_EVENTS, SOURCE_WIDER_REVIEW),
}


def _market_topic_has_fresh_articles(conn, market_id):
    return bool(conn.execute(text("""
        SELECT EXISTS (
            SELECT 1 FROM bw_markets m
            JOIN articles a ON a.topic=m.config->'collection'->>'topic_name'
            WHERE m.id=:market AND COALESCE(a.article_origin,'') <> 'report'
              AND (m.config->'publication'->>'build_verified_generation'='true'
                   OR m.config->'publication'->>'require_verified_generation'='true')
              AND a.submission_date >= (NOW() - INTERVAL '2 days')::text
              AND a.submission_date::timestamptz > COALESCE(
                     (SELECT MAX(started_at) FROM bw_collection_runs
                       WHERE market_id=:market AND source=:source AND status='succeeded'),
                     '-infinity')
              AND NOT EXISTS (SELECT 1 FROM bw_market_articles ma
                               WHERE ma.market_id=m.id AND ma.article_uri=a.uri)
              AND NOT EXISTS (SELECT 1 FROM bw_market_refusals rf
                               WHERE rf.market_id=m.id AND rf.article_uri=a.uri)
        )
    """), {"market":market_id,"source":SOURCE_CORPUS}).scalar())


def _has_new_publication_inputs(conn, market_id, source):
    if source == SOURCE_CORPUS and _market_topic_has_fresh_articles(conn, market_id):
        return True
    dependencies = _PUBLICATION_DEPENDENCIES.get(source)
    if not dependencies:
        return False
    return bool(conn.execute(text("""
        SELECT 1
          FROM bw_collection_runs up
          JOIN bw_markets m ON m.id=up.market_id
         WHERE up.market_id=:market AND up.source=ANY(:upstream)
           AND (m.config->'publication'->>'build_verified_generation'='true'
                OR m.config->'publication'->>'require_verified_generation'='true')
           AND up.status IN ('partial', 'succeeded') AND COALESCE(up.records_new,0)>0
           AND up.completed_at > COALESCE(
                 (SELECT MAX(down.started_at) FROM bw_collection_runs down
                   WHERE down.market_id=up.market_id AND down.source=:source
                     AND down.status='succeeded'), '-infinity')
         LIMIT 1
    """), {"market":market_id, "upstream":list(dependencies), "source":source}).scalar())


def _is_due(conn, market_id: int, source: str, now: datetime) -> Optional[datetime]:
    """``since`` for this source, or None when it is not due yet."""
    if not source_enabled(conn, market_id, source):
        return None
    if _in_flight(conn, market_id, source):
        return None
    last = _last_success(conn, market_id, source)
    if last is None:
        return now - INITIAL_LOOKBACK
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if (now - last < cadence_for(conn, market_id, source)
            and not _has_new_publication_inputs(conn, market_id, source)):
        return None
    return last


# How long an open circuit stays open before it allows one probe. Without this
# the breaker deadlocks: it opens after N failures, a success is the only thing
# that closes it, and it blocks the attempt that would produce one. A fixed bug
# could then never recover without someone editing the database.
CIRCUIT_COOLDOWN = timedelta(hours=1)


def _circuit_open(conn, market_id: int, source: str) -> bool:
    """True when the last few runs all failed and the cooldown has not elapsed.

    Half-open after ``CIRCUIT_COOLDOWN``: one attempt is allowed through, and
    its outcome decides whether the circuit closes or reopens.
    """
    rows = conn.execute(text("""
        SELECT status, started_at FROM bw_collection_runs
        WHERE market_id = :m AND source = :s
          AND status IN ('succeeded','failed')
        ORDER BY started_at DESC LIMIT :n
    """), {"m": market_id, "s": source, "n": CIRCUIT_THRESHOLD}).fetchall()
    if len(rows) < CIRCUIT_THRESHOLD or any(r[0] != "failed" for r in rows):
        return False

    last_failure = rows[0][1]
    if last_failure is None:
        return True
    if last_failure.tzinfo is None:
        last_failure = last_failure.replace(tzinfo=timezone.utc)
    if datetime.now(timezone.utc) - last_failure >= CIRCUIT_COOLDOWN:
        logger.info("market %s: %s circuit half-open, allowing one attempt",
                    market_id, source)
        return False
    return True


def _budget_blocks(conn, market_id: int, name: str) -> bool:
    """Whether paid collection should pause. Warns on the way up.

    Only paid sources consult this. Feed discovery and page fetches cost
    bandwidth, not provider credits, so a budget freeze must not also blind the
    market to its vendors' own websites.
    """
    cap = _monthly_budget()
    if cap <= 0:
        return False
    spent = float(conn.execute(text("""
        SELECT COALESCE(SUM(cost_amount), 0) FROM bw_collection_runs
        WHERE market_id = :m AND started_at >= date_trunc('month', NOW())
    """), {"m": market_id}).scalar() or 0.0)
    ratio = spent / cap
    if ratio >= 1.0:
        logger.warning("market %s (%s): monthly provider budget exhausted "
                       "(%.2f/%.2f) — paid collection paused", market_id, name,
                       spent, cap)
        return True
    if ratio >= 0.9:
        logger.warning("market %s (%s): 90%% of provider budget used (%.2f/%.2f)",
                       market_id, name, spent, cap)
    elif ratio >= 0.7:
        logger.info("market %s (%s): 70%% of provider budget used (%.2f/%.2f)",
                    market_id, name, spent, cap)
    return False


def _claim_manual_runs(conn, market_id: int) -> Dict[Tuple[str, Optional[int]], int]:
    """Rows the manual-run endpoint queued, one per (source, vendor).

    The endpoint returns 202 with a durable row rather than doing the work in
    the request, so this is where that row is picked up. Keyed on the vendor
    too: a whole-market request (``brand_id`` NULL) and a single vendor's
    "Fetch now" for the same source are different batches and must not fold
    into each other.
    """
    rows = conn.execute(text("""
        SELECT id, source, brand_id FROM bw_collection_runs
        WHERE market_id = :m AND status = 'queued' AND job_id IS NULL
        ORDER BY started_at
    """), {"m": market_id}).fetchall()
    claimed: Dict[Tuple[str, Optional[int]], int] = {}
    for run_id, source, brand_id in rows:
        key = (source, brand_id)
        if key in claimed:
            # A second manual request for the same (source, vendor) already
            # claimed this tick would duplicate the batch. Fold it into the
            # first.
            conn.execute(text("""
                UPDATE bw_collection_runs
                SET status = 'cancelled', completed_at = NOW(),
                    error = 'superseded by run ' || :keep
                WHERE id = :r
            """), {"keep": str(claimed[key]), "r": run_id})
            continue
        conn.execute(text(
            "UPDATE bw_collection_runs SET status = 'running' WHERE id = :r"),
            {"r": run_id})
        claimed[key] = run_id
    conn.commit()
    return claimed


# ---------------------------------------------------------------------------
# Tick
# ---------------------------------------------------------------------------

async def tick() -> Dict[str, Any]:
    """One pass over every enabled market. Safe to call often — a no-op cycle
    is a handful of indexed SELECTs."""
    summary = {"markets": 0, "runs": 0, "errors": 0}
    conn = get_database_instance()._temp_get_connection()
    try:
        # One policy row per (vendor, source), refreshed before anything is
        # dispatched. Dispatch claims vendors from these rows, so a vendor
        # without one is invisible to collection — and eligibility changes on
        # its own as identifiers are added, which is why this is recomputed
        # every pass rather than once at import. Idempotent: an upsert per
        # eligible pair, a handful of indexed writes.
        #
        # Nothing called this outside the tests, so the rows in production were
        # seeded by hand. That was survivable while dispatch read the vendor
        # table directly; it stopped being survivable when dispatch moved to
        # claiming policies, because a vendor added afterwards would simply
        # never be collected and nothing would say so.
        try:
            from app.services import entity_scheduler as sch

            seeded = sch.seed_policies(conn)
            conn.commit()
            if seeded.get("created"):
                logger.info("seeded %d new collection policy row(s)",
                            seeded["created"])
        except Exception:                                       # noqa: BLE001
            # Seeding is preparation, not the work. A fault here must not stop
            # the pass from collecting for the vendors already covered.
            conn.rollback()
            logger.exception("could not refresh collection policies")

        markets = conn.execute(text(
            # config is read by the foresight refresh (topic and profile);
            # without it that step found no topic and never ran.
            "SELECT id, name, config FROM bw_markets WHERE enabled = TRUE ORDER BY id"
        )).mappings().all()
        now = datetime.now(timezone.utc)
        for market in markets:
            summary["markets"] += 1
            try:
                summary["runs"] += await _poll_market(conn, dict(market), now)
            except Exception:
                conn.rollback()
                summary["errors"] += 1
                logger.exception("market %s poll failed", market["id"])
            try:
                await _refresh_horizon(conn, dict(market), now)
            except Exception:
                conn.rollback()
                summary["errors"] += 1
                logger.exception("market %s horizon refresh failed",
                                 market["id"])
            try:
                await _refresh_topics(conn, dict(market), now)
            except Exception:
                conn.rollback()
                summary["errors"] += 1
                logger.exception("market %s topics refresh failed",
                                 market["id"])
            try:
                await _refresh_chart(dict(market))
            except Exception:
                conn.rollback()
                summary["errors"] += 1
                logger.exception("market %s vendor chart refresh failed",
                                 market["id"])
            try:
                # The public Consensus and Three-Horizons pages read the
                # newest stored run; one new run of each a month.
                from app.services import market_foresight as mf
                await mf.refresh(conn, dict(market), now)
            except Exception:
                conn.rollback()
                summary["errors"] += 1
                logger.exception("market %s foresight refresh failed",
                                 market["id"])
    finally:
        conn.close()
    return summary


# The front page renders the newest stored map (``market_horizon.latest``);
# until 2 Sep 2026 nothing recomputed it except a person pressing the
# dashboard button, so vendors' dots stood still while the readings under
# them moved. One map a day is enough: the inputs move on daily cadences.
HORIZON_MAX_AGE_HOURS = 24


async def _refresh_horizon(conn, market: Dict[str, Any], now: datetime) -> None:
    """Recompute and store the Market Maturity Map when the stored one is
    a day old. The age check is one indexed SELECT per tick; the compute is
    a long synchronous read, so it runs in a thread on its own connection
    rather than blocking the event loop."""
    last = conn.execute(text(
        "SELECT MAX(computed_at) FROM bw_market_horizon WHERE market_id = :m"
    ), {"m": market["id"]}).scalar()
    conn.commit()
    if last is not None and (now - last) < timedelta(hours=HORIZON_MAX_AGE_HOURS):
        return

    def _work() -> int:
        from app.services import market_horizon as mh
        own = get_database_instance()._temp_get_connection()
        try:
            result = mh.compute(own, market)
            return mh.store(own, result)  # store() commits
        finally:
            own.close()

    row_id = await asyncio.to_thread(_work)
    logger.info("market %s: stored maturity map row %s (daily refresh)",
                market["id"], row_id)


# A market with a post day tries its weekly post at most this often, so a
# compose or mail that fails is not repeated on every tick.
POST_RETRY_HOURS = 6
_POST_RETRY_AFTER: Dict[Tuple[int, Any], datetime] = {}


async def _refresh_chart(market: Dict[str, Any]) -> None:
    """Freeze the weekly vendor chart once a week is ready, then, for a
    market that has the weekly LinkedIn post on, compose and mail it. Most
    ticks find nothing to do; the freeze runs in a thread on its own
    connection, since a backfill is several sequential reads."""
    from app.services import market_chart as mc

    def _work() -> list:
        own = get_database_instance()._temp_get_connection()
        try:
            return mc.refresh(own, market["id"])
        finally:
            own.close()

    weeks = await asyncio.to_thread(_work)
    if weeks:
        logger.info("market %s: froze vendor chart weeks %s", market["id"],
                    ", ".join(w.isoformat() for w in weeks))
    if not mc.post_enabled(market):
        return
    day = mc.post_weekday(market)
    if day is None:
        # No post day set: mail when the week is frozen, on the Monday.
        if not weeks:
            return
        week = weeks[-1]
    else:
        # A post day is set (config.chart.post_weekday): from that day on,
        # mail the newest frozen week once. send() skips a week already
        # mailed; the retry gap keeps a failing compose, which is a model
        # call, from repeating every tick.
        now = datetime.now(timezone.utc)
        today = datetime.now(mc._TZ).date()
        if today.weekday() < day:
            return
        week = mc.last_frozen_week(today)
        key = (int(market["id"]), week)
        if _POST_RETRY_AFTER.get(key, now) > now:
            return
    from app.services import market_weekly_post as mwp
    own = get_database_instance()._temp_get_connection()
    try:
        if day is not None:
            # compose() reads the newest stored chart, so after a failed freeze it would describe the
            # week before as this one (review, 10 Nov 2026). A week not frozen yet is left for the next
            # tick, with no retry gap, so the post goes out on the first tick after the freeze lands.
            if not mc.week_frozen(own, market["id"], week):
                logger.info("market %s: chart week %s not frozen yet; the weekly post waits",
                            market["id"], week)
                return
            _POST_RETRY_AFTER[key] = now + timedelta(hours=POST_RETRY_HOURS)
        if await mwp.send(own, market, week):
            logger.info("market %s: mailed weekly post for %s", market["id"], week)
    except Exception:
        own.rollback()
        logger.exception("market %s: weekly post failed", market["id"])
    finally:
        own.close()


# "Being discussed" and "Emerging" on the front page read the newest stored
# run. One a day matches the corpus: matching lags publication by days, so a
# run every tick would show the same groups with the newest one under-read.
TOPICS_MAX_AGE_HOURS = 24
# The tick runs about every 15 minutes. A naming call that fails must not be
# retried 96 times a day, so a failed market waits before its next attempt.
_TOPICS_RETRY_AFTER: Dict[int, datetime] = {}


async def _refresh_topics(conn, market: Dict[str, Any], now: datetime) -> None:
    """Gather the last 30 days' headlines, have the model group and name
    them, and store the run when the stored one is a day old. The gather
    runs in a thread on its own connection; the one model call is awaited
    on the loop; the store is another short thread hop."""
    from app.services import market_topics as mt

    market_id = int(market["id"])
    if _TOPICS_RETRY_AFTER.get(market_id, now) > now:
        return
    last = conn.execute(text(
        "SELECT MAX(computed_at) FROM bw_market_topics WHERE market_id = :m"
    ), {"m": market_id}).scalar()
    conn.commit()
    if last is not None and (now - last) < timedelta(hours=TOPICS_MAX_AGE_HOURS):
        return

    def _compute() -> Dict[str, Any]:
        own = get_database_instance()._temp_get_connection()
        try:
            return mt.compute(own, market)
        finally:
            own.close()

    result = await asyncio.to_thread(_compute)
    if not result.get("items"):
        logger.info("market %s: no topics stored (%s)", market_id,
                    result.get("reason"))
        _TOPICS_RETRY_AFTER[market_id] = now + timedelta(hours=TOPICS_MAX_AGE_HOURS)
        return
    try:
        await mt.group(result, market["name"])
    except Exception as exc:
        logger.warning("market %s: topic grouping failed, previous run stands: %s",
                       market_id, exc)
        _TOPICS_RETRY_AFTER[market_id] = now + timedelta(hours=2)
        return
    mt.rank(result)

    def _store() -> int:
        own = get_database_instance()._temp_get_connection()
        try:
            return mt.store(own, result)
        finally:
            own.close()

    row_id = await asyncio.to_thread(_store)
    _TOPICS_RETRY_AFTER.pop(market_id, None)
    logger.info("market %s: stored topics row %s (%d subjects over %d of %d "
                "headlines, %d discussed, %d emerging)", market_id, row_id,
                len(result["clusters"]), result.get("assigned", 0), result.get("n", 0),
                len(result["being_discussed"]), len(result["emerging"]))


async def _poll_market(conn, market: Dict[str, Any], now: datetime) -> int:
    market_id = market["id"]
    manual = _claim_manual_runs(conn, market_id)

    def _vendor_claims(source: str) -> List[Tuple[int, int]]:
        """(brand_id, run_id) pairs from a vendor's own "Fetch now" — separate
        from the market-wide manual['source'] claim, which stays keyed by
        ``brand_id is None``."""
        return [(bid, rid) for (src, bid), rid in manual.items()
                if src == source and bid is not None]

    vendors = [dict(r) for r in conn.execute(text("""
        SELECT mb.brand_id, b.display_name
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id))
          AND mb.role <> 'excluded'
        ORDER BY mb.sort_order
    """), {"m": market_id}).mappings().all()]
    if not vendors:
        return 0

    runs = 0
    # Before spending on anything new, claim what is already paid for.
    runs += await _reconcile_open_jobs(conn, market)
    from app.services import market_publisher_channels

    runs += await market_publisher_channels.poll(conn, market, now)
    runs += _discover_candidates(conn, market, now)
    # The corpus scan is synchronous SQL plus scoring over up to 50,000
    # articles; on the event loop it froze bugfixing for 69s (9 Oct 2026).
    runs += await asyncio.to_thread(_match_corpus, conn, market, now)
    runs += await _detect_seeding(conn, market, now)
    review_runs = await _review_posts(conn, market, now)
    event_runs = _extract_events(conn, market, now)
    runs += review_runs + event_runs
    runs += await _collect_followed(conn, market, now)
    runs += await _write_briefing(conn, market, now)
    runs += await _profile_voices(conn, market, now)
    runs += await _check_social(conn, market, now)
    wider_runs = await _review_wider(conn, market, now)
    actor_runs = await _review_actors(conn, market, now)
    runs += wider_runs + actor_runs
    if review_runs or event_runs or wider_runs or actor_runs:
        from app.services import market_publication_store

        if market_publication_store.policy_enabled(market):
            try:
                with conn.begin_nested():
                    market_publication_store.stage_scheduled_candidates(conn, market)
                conn.commit()
            except Exception:
                logger.exception("market %s could not stage a verified publication", market["id"])
    runs += await _discover_feeds(conn, market, vendors, now,
                                  forced_run_id=manual.get((SOURCE_DISCOVERY, None)))
    runs += await _poll_pages(conn, market, vendors, now,
                              forced_run_id=manual.get((SOURCE_PAGES, None)))
    # A vendor's own "Fetch now" for its website: the same sweep, scoped to
    # that one vendor. Until this existed, a vendor-scoped vendor_web or
    # vendor_web_discovery run was claimed and then failed by
    # _fail_undispatched ("no collector dispatched"), so a vendor added
    # between sweeps could not be read on demand (BlinkOps and NextSOC,
    # runs 1537 and 1538, 9 September 2026).
    for source, poller in ((SOURCE_DISCOVERY, _discover_feeds),
                           (SOURCE_PAGES, _poll_pages)):
        for brand_id, run_id in _vendor_claims(source):
            scoped = [v for v in vendors if int(v["brand_id"]) == brand_id]
            if not scoped:
                mc.close_run(conn, run_id, status="failed",
                             error="vendor is not collecting in this market")
                conn.commit()
                continue
            runs += await poller(conn, market, scoped, now, forced_run_id=run_id)
    # Free and unauthenticated, so outside the provider-budget gate below.
    runs += await _discover_ats(conn, market, vendors, now,
                                forced_run_id=manual.get((SOURCE_ATS_DISCOVERY, None)))
    runs += await _poll_ats_jobs(conn, market, now,
                                 forced_run_id=manual.get((SOURCE_ATS_JOBS, None)))

    from app.services.brightdata_linkedin import linkedin_enabled

    if linkedin_enabled():
        # A manual run is an operator decision; the budget cap is not
        # negotiable by it, because the point of the cap is that nothing
        # spends past it. That applies the same to a single vendor's "Fetch
        # now" as to a whole-market manual run.
        paid_sources = (SOURCE_POSTS, SOURCE_PROFILE, SOURCE_CRUNCHBASE,
                        SOURCE_JOBS, SOURCE_PITCHBOOK, SOURCE_ZOOMINFO,
                        SOURCE_INDEED)
        if _budget_blocks(conn, market_id, market["name"]):
            for source in paid_sources:
                pending = [manual.get((source, None))] + \
                    [rid for _, rid in _vendor_claims(source)]
                for run_id in pending:
                    if run_id:
                        mc.close_run(conn, run_id, status="failed",
                                     error="monthly provider budget exhausted")
            conn.commit()
        else:
            runs += await _poll_linkedin(conn, market, SOURCE_POSTS, now,
                                         forced_run_id=manual.get((SOURCE_POSTS, None)))
            runs += await _poll_linkedin(conn, market, SOURCE_PROFILE, now,
                                         forced_run_id=manual.get((SOURCE_PROFILE, None)))
            runs += await _poll_dataset(conn, market, SOURCE_CRUNCHBASE, now,
                                        forced_run_id=manual.get((SOURCE_CRUNCHBASE, None)))
            runs += await _poll_dataset(conn, market, SOURCE_JOBS, now,
                                        forced_run_id=manual.get((SOURCE_JOBS, None)))
            # A vendor's own "Fetch now" — one extra scoped batch per source
            # the vendor actually requested, on top of the market's own cadence.
            for source in (SOURCE_POSTS, SOURCE_PROFILE):
                for brand_id, run_id in _vendor_claims(source):
                    runs += await _poll_linkedin(conn, market, source, now,
                                                 forced_run_id=run_id,
                                                 forced_brand_id=brand_id)
            # PitchBook, ZoomInfo and Indeed are manual-only: they are absent
            # from the market-wide cadence calls above on purpose, but a
            # vendor's own "Fetch now" still has to reach the provider. Until
            # they were added here, _claim_manual_runs flipped their queued
            # rows to 'running' and nothing ever dispatched them, so every run
            # of these three stranded — 15 rows, none of which ever reached
            # succeeded or failed. A stranded row is not inert: _in_flight
            # counts 'running', so it also blocked the source forever.
            for source in (SOURCE_CRUNCHBASE, SOURCE_JOBS, SOURCE_PITCHBOOK,
                           SOURCE_ZOOMINFO, SOURCE_INDEED):
                for brand_id, run_id in _vendor_claims(source):
                    runs += await _poll_dataset(conn, market, source, now,
                                                forced_run_id=run_id,
                                                forced_brand_id=brand_id)

    # Anything claimed at the top of this pass and not handed to a poller
    # would sit at 'running' forever, because only a poller can close a run.
    # Fail it loudly instead: a source in KNOWN_SOURCES that nothing here
    # dispatches is a wiring bug, and silence is how the last one survived
    # five runs apiece across three sources.
    _fail_undispatched(conn, market_id, manual)
    from app.services import market_publication_worker

    try:
        await market_publication_worker.advance(conn, market)
    except Exception:
        conn.rollback()
        logger.exception("market %s publication continuation failed", market_id)
    return runs


def _fail_undispatched(conn, market_id: int,
                       manual: Dict[Tuple[str, Optional[int]], int]) -> None:
    """Close any run this pass claimed but never dispatched.

    ``_claim_manual_runs`` marks every queued row 'running' before anything
    has been triggered, so a source it claims but ``_poll_market`` does not
    handle is stranded past the end of the pass. Those rows still hold no
    ``job_id``, which puts them out of reach of ``_reconcile_open_jobs`` as
    well — it only looks at rows that reached the provider.
    """
    stranded = [rid for rid in manual.values() if rid]
    if not stranded:
        return
    rows = conn.execute(text("""
        SELECT id, source FROM bw_collection_runs
        WHERE id = ANY(:ids) AND status = 'running' AND job_id IS NULL
    """), {"ids": stranded}).fetchall()
    for run_id, source in rows:
        logger.error("market %s: claimed %s run %s but nothing dispatched it",
                     market_id, source, run_id)
        mc.close_run(conn, run_id, status="failed",
                     error=f"no collector dispatched source '{source}'")
    if rows:
        conn.commit()


# ── Claiming jobs the callback never delivered ──────────────────────────────

# How long to let the webhook do its job before polling the provider. Long
# enough that a healthy delivery is never raced, short enough that a lost one
# is claimed within a cycle.
RECONCILE_AFTER_MINUTES = 10


async def _reconcile_open_jobs(conn, market: Dict[str, Any]) -> int:
    """Claim finished provider jobs whose callback never arrived.

    The webhook is an optimisation, not a guarantee: a delivery can be dropped,
    refused while the app restarts, or simply never sent. Records are billed
    when the provider collects them, so a run stuck in ``running`` is money
    already spent sitting behind a message that is not coming. The job id on
    the run row is what makes it recoverable.
    """
    from app.services.brightdata_linkedin import (
        BrightDataError, LinkedInDatasetClient, api_key,
    )

    rows = conn.execute(text("""
        SELECT id, source, job_id FROM bw_collection_runs
        WHERE market_id = :m AND provider = :p AND job_id IS NOT NULL
          AND status IN ('queued', 'running')
          AND started_at < NOW() - (:mins || ' minutes')::INTERVAL
        ORDER BY id
    """), {"m": market["id"], "p": PROVIDER_BRIGHTDATA,
           "mins": str(RECONCILE_AFTER_MINUTES)}).fetchall()
    if not rows:
        return 0

    key = api_key()
    if not key:
        return 0
    client = LinkedInDatasetClient(key)
    claimed = 0

    for run_id, source, job_id in rows:
        try:
            progress = await client.snapshot_status(job_id)
        except BrightDataError as e:
            logger.warning("market %s: progress check failed for %s: %s",
                           market["id"], job_id, e)
            continue
        state = str(progress.get("status") or "").lower()
        if state in ("running", "collecting", "building", "pending"):
            continue
        if state not in ("ready", "done", "finished"):
            mc.close_run(conn, run_id, status="failed",
                         error=f"provider reported {state or 'unknown'}")
            conn.commit()
            continue

        try:
            records = await client.fetch_snapshot(job_id)
        except BrightDataError as e:
            logger.warning("market %s: snapshot fetch failed for %s: %s",
                           market["id"], job_id, e)
            continue

        run = mc.load_run(conn, run_id)
        try:
            result = mc.ingest_for_source(conn, run=run, records=records)
            mc.close_run(
                conn, run_id,
                status=mc.outcome_status(len(records), result.get("stored", 0),
                                         result.get("provider_errors", 0)),
                provider_errors=result.get("provider_errors", 0),
                received=len(records),
                new=result.get("stored", 0),
                skipped=(result.get("unchanged", 0) + result.get("unmatched", 0)
                         + result.get("dropped", 0)),
            )
            conn.commit()
            claimed += 1
            logger.info("market %s: claimed %s job %s by polling — %s",
                        market["id"], source, job_id, result)
            if source == mc.JOBS_SOURCE:
                try:
                    filled = await asyncio.to_thread(
                        mc.fill_job_functions, conn, run_id)
                    logger.info("market %s: Jev named the function of %d jobs",
                                market["id"], filled)
                except Exception as e:  # noqa: BLE001 - the jobs are stored either way
                    conn.rollback()
                    logger.warning("market %s: job function fill failed: %s",
                                   market["id"], e)
        except Exception as e:
            conn.rollback()
            mc.close_run(conn, run_id, status="failed", error=str(e))
            conn.commit()
    return claimed


# ── New entrants ────────────────────────────────────────────────────────────

async def _collect_followed(conn, market: Dict[str, Any], now: datetime) -> int:
    """Read the followed accounts' timelines and keep what touches the
    market. One xpoz (or Bluesky) read per account; nothing when the follow
    list is empty."""
    market_id = market["id"]
    if _is_due(conn, market_id, SOURCE_FOLLOW, now) is None:
        return 0
    from app.services import market_follow as mf

    if not mf.followed(conn, market_id, limit=1):
        return 0
    run_id = mc.open_run(conn, market_id=market_id, source=SOURCE_FOLLOW,
                         provider="xpoz")
    conn.commit()
    try:
        result = await asyncio.to_thread(mf.collect_followed, conn, market)
        mc.close_run(conn, run_id, status="succeeded",
                     received=result["fetched"], new=result["stored"],
                     skipped=result["fetched"] - result["matched"],
                     error=("; ".join(result["skipped"])[:500] or None))
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s followed-accounts read failed: %s", market_id, exc)
    return 1


async def _write_briefing(conn, market: Dict[str, Any], now: datetime) -> int:
    """Write last month's and last week's briefings, each once, after its
    period has ended. Both stay drafts until an analyst approves them."""
    runs = await _write_period_briefing(conn, market, now, SOURCE_BRIEFING, "month")
    runs += await _write_period_briefing(conn, market, now,
                                         SOURCE_WEEKLY_BRIEFING, "week")
    return runs


async def _write_period_briefing(conn, market: Dict[str, Any], now: datetime,
                                 source: str, kind: str) -> int:
    """Write the last complete ``kind`` period's briefing, once.

    The cadence check is daily but the work happens once a period: the row for
    a period is unique, so a period already written is skipped without a model
    call. Scheduling it weekly or monthly instead would mean a missed run waits
    a whole period for the next attempt.
    """
    market_id = market["id"]
    if _is_due(conn, market_id, source, now) is None:
        return 0

    from app.services import market_briefing as mbr

    start, end, label = mbr.period_bounds(kind, mbr.default_ref(kind, now.date()))

    existing = conn.execute(text("""
        SELECT id FROM bw_market_briefings
        WHERE market_id = :m AND period_label = :label
    """), {"m": market_id, "label": label}).scalar()
    if existing:
        # Nothing to do, and no run row: a source that logs a run every day for
        # doing nothing makes source health unreadable.
        return 0

    run_id = mc.open_run(conn, market_id=market_id, source=source,
                         provider="local")
    conn.commit()
    try:
        result = await mbr.generate(conn, market, start=start, end=end,
                                    period_label=label)
        mc.close_run(
            conn, run_id,
            status="partial" if result["generation"] == "fallback" else "succeeded",
            received=result["item_count"], new=1,
            error=("the model returned nothing usable; stored the assembled "
                   "facts instead")
            if result["generation"] == "fallback" else None)
        conn.commit()
        logger.info("market %s briefing %s written (%s, %d items)",
                    market_id, label, result["generation"], result["item_count"])
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s briefing %s failed: %s", market_id, label, exc)
    return 1


def _post_review_retry_ready(conn, market_id: int, now: datetime) -> bool:
    """A failed review may retry sooner than daily, but not on every tick."""
    last = conn.execute(text("""
        SELECT MAX(started_at) FROM bw_collection_runs
         WHERE market_id = :m AND source = :s AND brand_id IS NULL
           AND status IN ('failed', 'partial')
    """), {"m": market_id, "s": SOURCE_POST_REVIEW}).scalar()
    if last is None:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    return now - last >= timedelta(hours=1)


def _post_review_outcome(result: Dict[str, Any]) -> Tuple[str, Optional[str]]:
    """A green run means both readers completed, including individual posts."""
    problems = list(result.get("errors") or [])
    completed = 0
    for label, part in (("vendor", result), ("press", result.get("earned") or {})):
        failed = int(part.get("failed_posts") or 0)
        batches = int(part.get("failed_batches") or 0)
        retryable = int((part.get("validation") or {}).get("retryable") or 0)
        completed += max(0, int(part.get("reviewed") or 0) - retryable)
        if failed or batches or retryable:
            problems.append(f"{label}: {failed} posts failed, {batches} batches failed, "
                            f"{retryable} posts awaiting retry")
    if not problems:
        return "succeeded", None
    return ("partial" if completed else "failed"), "; ".join(problems)


async def _review_posts(conn, market: Dict[str, Any], now: datetime) -> int:
    """Read vendor posts that arrived since the last pass and judge each one.

    Runs on the same cadence as the corpus match and for the same reason: new
    posts land every cycle, and an unreviewed post is invisible to the feed,
    the timeline and the observers. It calls a model rather than a provider,
    so it is bounded by the batch size instead of by the provider budget.
    """
    market_id = market["id"]
    if _is_due(conn, market_id, SOURCE_POST_REVIEW, now) is None:
        return 0
    if not _post_review_retry_ready(conn, market_id, now):
        return 0

    from app.services import market_post_review as mpr

    run_id = mc.open_run(conn, market_id=market_id, source=SOURCE_POST_REVIEW,
                         provider="local")
    conn.commit()
    try:
        result = await mpr.review(
            conn, market_id, market["name"],
            limit=int(os.getenv("MARKET_POST_REVIEW_LIMIT", "200")))
        counts = dict(result["counts"])

        # Trade press, read in the same run and the same way. The pass above
        # establishes what the companies said about themselves; this one is
        # the only thing that can corroborate it, and it is far smaller — tens
        # of articles a month against hundreds of posts. A failure here does
        # not fail the vendor pass that already succeeded.
        try:
            earned = await mpr.review_earned(
                conn, market_id, market["name"],
                limit=int(os.getenv("MARKET_EARNED_REVIEW_LIMIT", "100")))
            result["earned"] = earned
            result["candidates"] += earned["candidates"]
            for verdict, n in earned["counts"].items():
                counts[verdict] = counts.get(verdict, 0) + n
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            result.setdefault("errors", []).append("press review failed")
            logger.warning("market %s earned review failed: %s", market_id, exc)
        # Whether each new customer post is a deal in this market, with the
        # vendor as the supplier. Reads only posts not yet checked, on its own
        # connection; this one must not sit idle in a transaction meanwhile.
        try:
            conn.commit()
            await asyncio.to_thread(mpr.check_customer_posts, market_id, days=31)
        except Exception as exc:  # noqa: BLE001
            result.setdefault("errors", []).append("customer check failed")
            logger.warning("market %s customer check failed: %s", market_id, exc)
        # The relevance assessment for the posts just reviewed, against the
        # market's topic (market_post_relevance); ingest never sees them.
        try:
            from app.services import market_post_relevance as mprel

            def _assess() -> Dict[str, Any]:
                own = get_database_instance()._temp_get_connection()
                try:
                    return mprel.assess(own, market)
                finally:
                    own.close()

            result["relevance"] = await asyncio.to_thread(_assess)
        except Exception as exc:  # noqa: BLE001
            result.setdefault("errors", []).append("post relevance failed")
            logger.warning("market %s post relevance failed: %s", market_id, exc)
        status, error = _post_review_outcome(result)
        mc.close_run(conn, run_id, status=status,
                     received=result["candidates"],
                     new=counts["signal"],
                     skipped=counts["commentary"] + counts["noise"],
                     error=error)
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s post review failed: %s", market_id, exc)
    return 1


async def _check_social(conn, market: Dict[str, Any], now: datetime) -> int:
    """Have Jev read the practitioner posts that arrived since the last pass.

    In a worker thread on its own connection: each post is one call, and the
    tick must not stall on them.
    """
    market_id = market["id"]
    if _is_due(conn, market_id, SOURCE_SOCIAL_CHECK, now) is None:
        return 0
    from app.services import market_post_review as mpr

    run_id = mc.open_run(conn, market_id=market_id, source=SOURCE_SOCIAL_CHECK,
                         provider="local")
    conn.commit()
    try:
        result = await asyncio.to_thread(mpr.check_social_posts, market_id, days=7)
        mc.close_run(conn, run_id, status="succeeded",
                     received=result["candidates"], new=result["shown"],
                     skipped=result["checked"] - result["shown"])
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s social check failed: %s", market_id, exc)
    return 1


async def _review_wider(conn, market: Dict[str, Any], now: datetime) -> int:
    """Write and check the "Wider market" strip's items that have no reading.

    The strip shows only items this passed (market_wider_review), so until it
    runs a new item waits rather than showing the article's own text.
    """
    market_id = market["id"]
    if _is_due(conn, market_id, SOURCE_WIDER_REVIEW, now) is None:
        return 0
    from app.services import market_wider_review as mwr

    run_id = mc.open_run(conn, market_id=market_id, source=SOURCE_WIDER_REVIEW,
                         provider="local")
    conn.commit()
    try:
        result = await mwr.review(conn, market_id, days=30)
        mc.close_run(conn, run_id, status="succeeded",
                     received=result["candidates"], new=result["passed"],
                     skipped=result["failed"])
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s wider review failed: %s", market_id, exc)
    return 1


async def _review_actors(conn, market: Dict[str, Any], now: datetime) -> int:
    """Check that each company an item is credited to did it
    (market_actor_review). An item waits on the page until this has run."""
    market_id = market["id"]
    if _is_due(conn, market_id, SOURCE_ACTOR_REVIEW, now) is None:
        return 0
    from app.services import market_actor_review as mar

    run_id = mc.open_run(conn, market_id=market_id, source=SOURCE_ACTOR_REVIEW,
                         provider="local")
    conn.commit()
    try:
        result = await mar.review(conn, market_id, days=30)
        mc.close_run(conn, run_id, status="succeeded",
                     received=result["candidates"], new=result["confirmed"],
                     skipped=result["rejected"])
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s actor review failed: %s", market_id, exc)
    return 1


def _seeding_lookups() -> int:
    """Xpoz account lookups per market per run (2 credits each); 0 turns them off."""
    try:
        return max(0, int(os.getenv("SEEDING_MAX_LOOKUPS", "") or 25))
    except ValueError:
        return 25


async def _detect_seeding(conn, market: Dict[str, Any], now: datetime) -> int:
    """Look for seeded Reddit posts in the market topic and its themes.

    Daily. The detection is local arithmetic over stored posts, plus at most
    SEEDING_MAX_LOOKUPS Xpoz account lookups. It changes market rows only when
    SEEDING_WRITE=1; otherwise it stores the run and changes nothing else.
    Runs in a thread on its own connection so it never blocks the loop.
    """
    market_id = market["id"]
    if _is_due(conn, market_id, SOURCE_SEEDING, now) is None:
        return 0
    from app.services import market_seeding_store as mss

    run_id = mc.open_run(conn, market_id=market_id, source=SOURCE_SEEDING,
                         provider="xpoz")
    conn.commit()

    def _work() -> Dict[str, Any]:
        own = get_database_instance()._temp_get_connection()
        try:
            return mss.run_seeding_detection(own, int(market_id),
                                             write=mss.write_enabled(),
                                             max_lookups=_seeding_lookups())
        finally:
            own.close()

    try:
        result = await asyncio.to_thread(_work)
        groups = result.get("groups") or []
        mc.close_run(conn, run_id,
                     status="failed" if result.get("error") else "succeeded",
                     received=int(result.get("posts_scanned") or 0),
                     new=sum(1 for g in groups if g.get("grade") == "probable"),
                     skipped=int(result.get("lookups_left") or 0),
                     error=result.get("error"))
        conn.commit()
        if groups:
            logger.info("market %s seeding: %d groups (%d probable), %d excluded, "
                        "%d restored, %d lookups, write=%s", market_id, len(groups),
                        sum(1 for g in groups if g.get("grade") == "probable"),
                        result.get("excluded", 0), result.get("restored", 0),
                        result.get("lookups_made", 0), result.get("wrote"))
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s seeding detection failed: %s", market_id, exc)
    return 1


def _profiles_per_day() -> int:
    """How many unprofiled voices to profile per market per day; 0 turns it off."""
    try:
        return max(0, int(os.getenv("MARKET_PROFILE_DAILY", "") or 25))
    except ValueError:
        return 25


async def _profile_voices(conn, market: Dict[str, Any], now: datetime) -> int:
    """Profile the busiest voices that have none, a few each day.

    Until 25 Sep 2026 profiles were built only from the page's button. The
    last run was on 8 Sep, and 24 of the market's top 30 voices showed no
    role, so a promoter and an analyst looked the same in the Social panel.
    The daily cap keeps the xpoz key, which other sites share, and the model
    spend small. The tick waits for the job: it runs under asyncio.run, which
    cancels a task left pending when the tick returns (see mvp.wait).
    """
    market_id = market["id"]
    per_day = _profiles_per_day()
    if not per_day or _is_due(conn, market_id, SOURCE_VOICE_PROFILES, now) is None:
        return 0

    from app.services import market_analysis as man
    from app.services import market_voice_profiles as mvp

    if mvp.running(market_id):
        return 0
    run_id = mc.open_run(conn, market_id=market_id,
                         source=SOURCE_VOICE_PROFILES, provider="xpoz")
    conn.commit()
    try:
        voices = (man.top_voices(conn, market_id, days=30, limit=200)
                  .get("voices") or [])
        todo = [v for v in voices
                if (v.get("platform") or "").lower() in mvp.PROFILABLE
                and not (v.get("account") or {}).get("profiled")][:per_day]
        conn.commit()  # no transaction held open across the minutes the job takes
        mvp.start_many(get_database_instance(), market_id, market["name"], todo)
        job = await mvp.wait(market_id)
        failed = int(job.get("failed") or 0)
        mc.close_run(conn, run_id,
                     status="partial" if failed and job.get("built") else
                            "failed" if failed else "succeeded",
                     received=len(voices), new=int(job.get("built") or 0),
                     skipped=failed,
                     error="; ".join(job.get("errors") or [])[:500] or None)
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s voice profiling failed: %s", market_id, exc)
    return 1


def _extract_events(conn, market: Dict[str, Any], now: datetime) -> int:
    """Run the entity-event extractors, which feed the Findings view.

    Events are per vendor, not per market, so one pass covers every brand;
    the run is recorded against the market whose cadence triggered it. The
    extractors are idempotent (fingerprint upserts), so a second market
    running the pass the same day costs time and creates nothing.
    """
    from app.services import entity_flags
    if not entity_flags.events_enabled():
        return 0
    market_id = market["id"]
    if _is_due(conn, market_id, SOURCE_EVENTS, now) is None:
        return 0
    from app.services.entity_event_extractors import run_all
    run_id = mc.open_run(conn, market_id=market_id, source=SOURCE_EVENTS, provider="local")
    conn.commit()
    try:
        summary = run_all(conn)
        errors = [k for k, v in summary["by_extractor"].items() if v.get("error")]
        candidates = sum(int(v.get("candidates") or v.get("readings_compared")
                             or v.get("pages_examined") or v.get("postings_read") or 0)
                         for v in summary["by_extractor"].values())
        mc.close_run(conn, run_id,
                     status="partial" if errors else "succeeded",
                     received=candidates, new=summary["events_created"],
                     skipped=summary["events_merged"],
                     error=(f"extractors failed: {', '.join(errors)}" if errors else None))
        conn.commit()
        logger.info("market %s entity events: %d created, %d merged",
                    market_id, summary["events_created"], summary["events_merged"])
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s entity events failed: %s", market_id, exc)
    return 1


def _match_corpus(conn, market: Dict[str, Any], now: datetime) -> int:
    """Match the article corpus against the market's phrases.

    Runs alongside the paid sources because the result belongs in the same
    place, not because it costs anything: it reads ``articles`` and writes
    ``bw_market_articles``, and touches no provider. New articles arrive every
    cycle from every other topic in the system, so yesterday's scan is always
    slightly stale.
    """
    market_id = market["id"]
    if _is_due(conn, market_id, SOURCE_CORPUS, now) is None:
        return 0

    from app.services import market_corpus as mcorp

    run_id = mc.open_run(conn, market_id=market_id, source=SOURCE_CORPUS,
                         provider="local")
    # Committed before the scan so a failure can roll the scan back without
    # taking the run row with it — an error with no run row is an error nobody
    # can see in source health.
    conn.commit()
    try:
        result = mcorp.scan(
            conn, market_id,
            topic_name=mcorp.market_topic_name(market),
            limit=int(os.getenv("MARKET_CORPUS_SCAN_LIMIT", "50000")),
        )
        if result.get("error"):
            mc.close_run(conn, run_id, status="failed", error=result["error"])
        else:
            mc.close_run(conn, run_id, status="succeeded",
                         received=result["scanned"],
                         new=result["inserted"], skipped=result["updated"])
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(exc)[:500])
        conn.commit()
        logger.warning("market %s corpus scan failed: %s", market_id, exc)
    return 1


def _discover_candidates(conn, market: Dict[str, Any], now: datetime) -> int:
    """Scan the market's own funding coverage for vendors we do not have.

    Costs nothing external: it reads articles already collected. Daily is
    plenty — a funding round stays newsworthy for longer than that.
    """
    from app.services import market_discovery as md

    if _is_due(conn, market["id"], SOURCE_CANDIDATES, now) is None:
        return 0
    run_id = mc.open_run(conn, market_id=market["id"], source=SOURCE_CANDIDATES,
                         provider=PROVIDER_INTERNAL)
    try:
        result = md.discover_funding_candidates(conn, market["id"], days=14)
        mc.close_run(conn, run_id, status="succeeded",
                     received=result.get("scanned", 0),
                     new=result.get("candidates", 0),
                     error=result.get("error"))
        conn.commit()
        if result.get("candidates"):
            logger.info("market %s: %d candidate vendors from funding coverage",
                        market["id"], result["candidates"])
    except Exception as e:
        conn.rollback()
        mc.close_run(conn, run_id, status="failed", error=str(e))
        conn.commit()
    return 1


# ── Feeds ───────────────────────────────────────────────────────────────────


def _vendor_feed_topic(conn, market: Dict[str, Any], vendor: Dict[str, Any],
                       market_topic: str) -> str:
    """Topic a vendor's discovered feeds are filed under.

    The market's collection topic by default. A market whose config sets
    ``collection.vendor_feed_topics = "brand"`` files each vendor's feeds under
    that vendor's own brand topic when the site has one. Oviva's market sent
    every feed to "Brand Monitoring Oviva", so Noom's blog read as Oviva news
    (42 articles, Sep 2026).
    """
    own = f"Brand Monitoring {vendor.get('display_name') or ''}".strip()
    try:
        mode = conn.execute(text(
            "SELECT config->'collection'->>'vendor_feed_topics' FROM bw_markets WHERE id = :m"),
            {"m": market["id"]}).scalar()
        if mode != "brand":
            return market_topic
        if conn.execute(text("SELECT 1 FROM keyword_groups WHERE topic = :t LIMIT 1"),
                        {"t": own}).scalar():
            return own
    except Exception:  # noqa: BLE001 - fall back to the market topic
        logger.debug("vendor feed topic lookup failed", exc_info=True)
    return market_topic

async def _discover_feeds(conn, market: Dict[str, Any], vendors: List[dict],
                          now: datetime, forced_run_id: Optional[int] = None) -> int:
    """Record each vendor's RSS/Atom feeds and the pages worth watching."""
    from app.collectors import vendor_web_collector as vw
    from app.services import entity_scheduler as sch

    only: Optional[set] = None
    if forced_run_id is None:
        if _is_due(conn, market["id"], SOURCE_DISCOVERY, now) is None:
            # The sweep is monthly, but a vendor added between sweeps has no
            # watched pages and no feed for up to four weeks ("Site changes:
            # no monitored pages" on its vendor page, 31 August 2026). A
            # collecting vendor never tried makes a run due now, and that run
            # probes only those vendors, so the monthly cadence is untouched.
            #
            # "Never tried" is the scheduler's policy row, not the baseline
            # stamp. The stamp version of this rule (31 August) looped: a
            # vendor with no domain, or one cut off by the per-run cap, never
            # got stamped, so every tick started another full sweep of the
            # other 84 sites -- 18 runs in six hours on 1 September. The
            # policy row is eligible only with a domain on file, and a failed
            # probe backs it off, so neither case can fire this again.
            fresh = [int(r[0]) for r in conn.execute(text("""
                SELECT p.brand_id
                FROM bw_entity_source_policies p
                JOIN bw_market_brands mb
                  ON mb.brand_id = p.brand_id AND mb.market_id = :m
                WHERE p.source = :s AND p.enabled AND p.eligible
                  AND p.last_attempt_at IS NULL AND p.consecutive_failures = 0
                  AND mb.role = 'vendor' AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id))
            """), {"m": market["id"], "s": SOURCE_DISCOVERY}).fetchall()]
            if not fresh or _in_flight(conn, market["id"], SOURCE_DISCOVERY):
                return 0
            only = set(fresh)
        run_id = mc.open_run(conn, market_id=market["id"],
                             source=SOURCE_DISCOVERY, provider=PROVIDER_INTERNAL)
    else:
        run_id = forced_run_id

    # Feeds land under the market's collection topic, so vendor blog posts
    # join the same corpus the keyword group fills and get the same ontology.
    topic_name = conn.execute(text(
        "SELECT config->'collection'->>'topic_name' FROM bw_markets WHERE id = :m"),
        {"m": market["id"]}).scalar() or f"Market Monitoring {market['name']}"

    # The run row is committed before any probing, and every vendor commits its
    # own result. This used to be one transaction across the whole sweep, with
    # HTTP awaited inside it — so the database connection sat idle-in-
    # transaction while a site was fetched, and PostgreSQL here is configured
    # with idle_in_transaction_session_timeout = 60s. One slow domain killed the
    # backend, the next INSERT died with "SSL connection has been closed
    # unexpectedly", and the rollback threw away every vendor already probed:
    # run 345 spent 452 seconds and saved nothing. Committing per vendor keeps
    # each transaction to milliseconds of database work and makes a failure cost
    # one vendor instead of eighty-five.
    conn.commit()

    # Never-probed vendors first, then the oldest probe, so the per-run cap
    # paces a sweep across runs instead of dropping whoever sorts last. With
    # the list in registry order and the cap at 85, the 86th and 87th vendors
    # (Bricklayer AI and StrikeReady, added 31 August) were never reached.
    stamped = {int(r[0]): r[1] for r in conn.execute(text("""
        SELECT brand_id, baseline->>'web_discovered_at'
        FROM bw_market_brands WHERE market_id = :m
    """), {"m": market["id"]}).fetchall()}
    conn.commit()
    if only is not None:
        vendors = [v for v in vendors if int(v["brand_id"]) in only]
    vendors = sorted(vendors, key=lambda v: (
        stamped.get(int(v["brand_id"])) is not None,
        stamped.get(int(v["brand_id"])) or ""))

    found = failed = 0
    try:
        for vendor in vendors[: _max_vendors_per_run()]:
            domain = conn.execute(text("""
                SELECT normalized_value FROM bw_vendor_identifiers
                WHERE brand_id = :b AND kind = 'domain' AND valid_to IS NULL
                LIMIT 1
            """), {"b": vendor["brand_id"]}).scalar()
            if not domain:
                continue

            # The read above opened a transaction, and probing a site can take
            # longer than this database's idle_in_transaction_session_timeout of
            # 60 seconds. Awaiting the probe with it still open is what killed
            # the backend mid-sweep: run 345 and run 675 both died on "SSL
            # connection has been closed unexpectedly" at the first statement
            # after the await. Release it before touching the network, the same
            # way the ATS discovery sweep below does.
            conn.commit()
            try:
                sources = await vw.discover_sources(domain, probe_pages=True)
            except Exception as probe_error:
                failed += 1
                logger.debug("feed discovery failed for %s", domain, exc_info=True)
                # Backed off rather than left untouched. A policy that is
                # neither advanced nor failed keeps next_due_at NULL, which
                # reads as due forever, so a domain that always throws is
                # re-probed on every pass and never backs off.
                sch.record_failure(conn, SOURCE_DISCOVERY,
                                   [vendor["brand_id"]], str(probe_error))
                conn.commit()
                continue
            # Credited whatever the probe found, because the question this
            # source answers is "have we looked at this vendor's site", and we
            # have. Without it every policy row stayed at last_success_at NULL
            # and the panel reported the source as never collected immediately
            # after a run that swept the whole registry — the same gap the ATS
            # discovery sweep above had.
            sch.record_success(conn, SOURCE_DISCOVERY, [vendor["brand_id"]])

            # Register the feeds so the existing RSS collector polls them.
            # Recording them only in the baseline would leave a vendor's blog
            # "discovered" and never read.
            feed_topic = _vendor_feed_topic(conn, market, vendor, topic_name)
            for feed_url in sources.feeds:
                conn.execute(text("""
                    INSERT INTO rss_feeds (name, url, topic, description, is_active)
                    SELECT :n, :u, :t, :d, TRUE
                    WHERE NOT EXISTS (SELECT 1 FROM rss_feeds WHERE url = :u)
                """), {"n": f"{vendor['display_name']} feed"[:255], "u": feed_url,
                       "t": feed_topic[:255],
                       "d": f"Discovered on {sources.domain} by Market Monitor"})
                found += 1

            # Remember what is worth fetching so the page poll does not
            # re-probe a whole site every twelve hours. Pages added by hand
            # ("manual": true) are kept: discovery cannot see a site that
            # blocks it (avid.com) or pages at paths it does not try
            # (dalet.com/customer-stories/), and used to wipe them weekly.
            kept = conn.execute(text("""
                SELECT baseline->'web_pages' FROM bw_market_brands
                WHERE market_id = :m AND brand_id = :b
            """), {"m": market["id"], "b": vendor["brand_id"]}).scalar() or []
            manual = [p for p in kept if isinstance(p, dict) and p.get("manual")]
            found_urls = {p.get("url") for p in manual}
            pages_out = manual + [p for p in sources.pages if p.get("url") not in found_urls]
            conn.execute(text("""
                UPDATE bw_market_brands
                SET baseline = baseline || CAST(:p AS JSONB), updated_at = NOW()
                WHERE market_id = :m AND brand_id = :b
            """), {"m": market["id"], "b": vendor["brand_id"],
                   "p": json.dumps({
                       "web_pages": pages_out,
                       "web_feeds": sources.feeds,
                       "web_discovered_at": now.isoformat(),
                   }, default=str)})
            # This vendor's feeds and pages are durable from here. A later
            # vendor failing no longer un-discovers it.
            conn.commit()
            await asyncio.sleep(0.5)
        mc.close_run(conn, run_id, status="succeeded", new=found, skipped=failed)
        conn.commit()
    except Exception as e:
        conn.rollback()
        # Partial, not failed: the vendors already committed keep their pages,
        # and reporting the whole sweep as a failure would hide that.
        mc.close_run(conn, run_id, status="partial" if found else "failed",
                     new=found, skipped=failed, error=str(e))
        conn.commit()
        logger.warning("feed discovery stopped after %d vendor(s): %s", found, e)
    return 1


# ── Hiring system (ATS) ─────────────────────────────────────────────────────
#
# LinkedIn was our only source of job listings and most of these companies do
# not hire through it. See app/collectors/ats_collector for why the careers page
# itself is not the answer either: the listings are fetched in the browser, so
# they are not in the HTML we store.
#
# Both steps are free and unauthenticated, so neither sits behind the provider
# budget gate.


async def _discover_ats(conn, market: Dict[str, Any], vendors: List[dict],
                        now: datetime,
                        forced_run_id: Optional[int] = None) -> int:
    """Record which hiring system each vendor uses, from its careers page."""
    from app.collectors import ats_collector as ats
    from app.services import entity_scheduler as sch_mod

    if forced_run_id is None:
        if _is_due(conn, market["id"], SOURCE_ATS_DISCOVERY, now) is None:
            return 0
        run_id = mc.open_run(conn, market_id=market["id"],
                             source=SOURCE_ATS_DISCOVERY,
                             provider=PROVIDER_INTERNAL)
    else:
        run_id = forced_run_id

    # Committed before any fetching, and again per vendor. Awaiting HTTP inside
    # an open transaction exposes the connection to the 60-second
    # idle-in-transaction timeout on this database, which took out an earlier
    # sweep after 452 seconds with nothing saved.
    conn.commit()

    found = unchanged = missing = 0
    # Least recently probed first. The sweep is capped per run, and taking the
    # first N by sort_order meant the vendors past the cap were never probed
    # at all — 16 of 116 on AI in the SOC — while the same 100 were re-read
    # every fortnight.
    probed_at = {int(r[0]): r[1] for r in conn.execute(text("""
        SELECT brand_id, last_success_at FROM bw_entity_source_policies
        WHERE source = :s
    """), {"s": SOURCE_ATS_DISCOVERY}).fetchall()}
    vendors = sorted(vendors, key=lambda v: (
        probed_at.get(int(v["brand_id"])) is not None,
        probed_at.get(int(v["brand_id"])) or datetime.min.replace(tzinfo=timezone.utc)))
    try:
        for vendor in vendors[: _max_vendors_per_run()]:
            pages = conn.execute(text("""
                SELECT baseline->'web_pages' FROM bw_market_brands
                WHERE market_id = :m AND brand_id = :b
            """), {"m": market["id"], "b": vendor["brand_id"]}).scalar() or []
            # A careers page if one was discovered, else /careers and the site
            # root. The board is often linked from a nav bar or a footer, and
            # discover_board follows a careers link one hop from any page it
            # reads: Prophet Security has six roles on an Ashby board embedded
            # in /about-us/, which /careers (a 404) never reached.
            candidates = [p["url"] for p in pages
                          if isinstance(p, dict) and p.get("url")
                          and re.search(r"career|job", p["url"], re.I)]
            if not candidates:
                domain = conn.execute(text("""
                    SELECT normalized_value FROM bw_vendor_identifiers
                    WHERE brand_id = :b AND kind = 'domain' AND valid_to IS NULL
                    LIMIT 1
                """), {"b": vendor["brand_id"]}).scalar()
                if not domain:
                    continue
                candidates = [f"https://{domain}/careers", f"https://{domain}/"]

            # Every read for this vendor is done; release the transaction
            # before touching the network. The reads above open one, and this
            # database kills a connection that sits idle in a transaction for
            # 60 seconds — a slow careers page would otherwise take the whole
            # sweep with it. The probe itself lives in the collector and holds
            # no connection at all.
            conn.commit()
            board = await ats.discover_board(candidates[:3])

            # Recorded whatever the outcome, because the question this source
            # answers is "have we looked", and we have. Without it every
            # discovery policy row stayed at last_success_at NULL and the panel
            # reported the source as never collected straight after a
            # successful run.
            sch_mod.record_success(conn, SOURCE_ATS_DISCOVERY,
                                   [vendor["brand_id"]])

            if board is None:
                # Not an error. Several of these companies publish no listings
                # anywhere machine-readable, and recording that is the point.
                missing += 1
                conn.commit()
                continue

            existing = conn.execute(text("""
                SELECT normalized_value FROM bw_vendor_identifiers
                WHERE brand_id = :b AND kind = :k AND valid_to IS NULL
                LIMIT 1
            """), {"b": vendor["brand_id"],
                   "k": ats.IDENTIFIER_KIND}).scalar()
            if existing == board.key:
                unchanged += 1
                conn.commit()
                continue

            # A company that migrated systems gets its old board closed rather
            # than deleted, so the listings collected through it keep a reason
            # for existing.
            if existing:
                conn.execute(text("""
                    UPDATE bw_vendor_identifiers SET valid_to = NOW()
                    WHERE brand_id = :b AND kind = :k AND valid_to IS NULL
                """), {"b": vendor["brand_id"], "k": ats.IDENTIFIER_KIND})
            conn.execute(text("""
                INSERT INTO bw_vendor_identifiers
                    (brand_id, kind, normalized_value, display_value,
                     provenance)
                VALUES (:b, :k, :v, :d, CAST(:p AS JSONB))
            """), {"b": vendor["brand_id"], "k": ats.IDENTIFIER_KIND,
                   "v": board.key, "d": board.board_url,
                   "p": json.dumps({"source": SOURCE_ATS_DISCOVERY,
                                    "system": board.system})})
            found += 1
            conn.commit()

        mc.close_run(conn, run_id, status="succeeded",
                     received=found + unchanged + missing, new=found,
                     skipped=unchanged + missing)
        conn.commit()
        if found:
            # Newly discovered boards have no policy row yet, so collection
            # would not pick them up until the next seeding pass.
            sch_mod.seed_policies(conn, ats.SOURCE_JOBS)
            conn.commit()
            logger.info("market %s: discovered %d hiring board(s)",
                        market["id"], found)
    except Exception as e:                                        # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id,
                     status="partial" if found else "failed",
                     new=found, skipped=missing, error=str(e))
        conn.commit()
        logger.warning("ats discovery stopped after %d vendor(s): %s", found, e)
    return 1


async def _read_careers_counts(conn, market: Dict[str, Any], run_id: int) -> int:
    """Each ``careers_count`` vendor's open-role total, stored as one
    ``job_count`` snapshot. The same total re-read only bumps last_seen_at;
    a failed read stores nothing, so it never reads as zero."""
    from app.collectors import careers_count as cc

    specs = [dict(r) for r in conn.execute(text("""
        SELECT mb.brand_id, b.display_name, i.normalized_value AS spec
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        JOIN bw_vendor_identifiers i ON i.brand_id = mb.brand_id
             AND i.kind = :k AND i.valid_to IS NULL
        WHERE mb.market_id = :m AND mb.role <> 'excluded'
    """), {"m": market["id"], "k": cc.IDENTIFIER_KIND}).mappings().all()]
    conn.commit()  # no transaction open across the HTTP reads
    stored = 0
    for row in specs:
        try:
            n = await cc.count_open_roles(row["spec"])
        except cc.CountError as exc:
            logger.info("careers count: %s (%s) — %s", row["display_name"], row["spec"], exc)
            continue
        mc.store_snapshot(
            conn, market_id=market["id"], brand_id=row["brand_id"],
            source=SOURCE_ATS_JOBS, snapshot_type=cc.SNAPSHOT_TYPE,
            provider_item_id=f"job_count:{row['brand_id']}",
            data={"open_roles": n, "spec": row["spec"]}, run_id=run_id)
        conn.commit()
        stored += 1
    if specs:
        logger.info("market %s: careers counts — %d of %d read",
                    market["id"], stored, len(specs))
    return stored


async def _poll_ats_jobs(conn, market: Dict[str, Any], now: datetime,
                         forced_run_id: Optional[int] = None) -> int:
    """Job listings from each vendor's own hiring system."""
    from app.collectors import ats_collector as ats
    from app.services import entity_scheduler as sch

    if forced_run_id is None:
        if _is_due(conn, market["id"], SOURCE_ATS_JOBS, now) is None:
            return 0
        run_id = mc.open_run(conn, market_id=market["id"],
                             source=SOURCE_ATS_JOBS,
                             provider=PROVIDER_INTERNAL)
    else:
        run_id = forced_run_id

    boards = [dict(r) for r in conn.execute(text("""
        SELECT mb.brand_id, b.display_name, i.normalized_value AS board
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        JOIN bw_vendor_identifiers i ON i.brand_id = mb.brand_id
             AND i.kind = :k AND i.valid_to IS NULL
        WHERE mb.market_id = :m AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id))
          AND mb.role <> 'excluded'
        ORDER BY mb.sort_order
    """), {"m": market["id"], "k": ats.IDENTIFIER_KIND}).mappings().all()]

    # Large incumbents: one open-role total each, not every listing.
    await _read_careers_counts(conn, market, run_id)

    # Recorded on the run so the read path can tell which vendors this run
    # covered — that is what makes "absent from the last two runs" a claim
    # about a vendor rather than about the market.
    covered = [b["brand_id"] for b in boards]
    conn.execute(text("""
        UPDATE bw_collection_runs SET requested_brand_ids = :ids WHERE id = :r
    """), {"ids": covered, "r": run_id})
    conn.commit()

    if not boards:
        mc.close_run(conn, run_id, status="succeeded")
        conn.commit()
        return 1

    received = new = failed = 0
    failed_ids: List[int] = []
    # Which listings this run actually saw.
    #
    # It cannot be derived from the snapshots afterwards: store_snapshot skips
    # a row whose content has not changed, so an unchanged listing keeps the
    # collection_run_id of the *first* run that saw it. Run 450 read all 97 of
    # these listings and stored none, and every one then read as though it had
    # not been seen since run 433 — the same "unchanged payload writes no row"
    # trap that made the profile collector look broken, one level down.
    #
    # Recorded on the run instead, in a jsonb column that already exists.
    seen_items: List[str] = []
    try:
        for row in boards:
            board = ats.parse_board(row["board"])
            if board is None:
                failed += 1
                failed_ids.append(row["brand_id"])
                continue
            try:
                postings = await ats.fetch_jobs(board)
            except ats.AtsError as exc:
                failed += 1
                failed_ids.append(row["brand_id"])
                logger.info("ats jobs: %s (%s) — %s", row["display_name"],
                            board.key, exc)
                conn.commit()
                continue

            for posting in postings:
                received += 1
                seen_items.append(posting["posting_id"])
                payload = dict(posting)
                payload.setdefault("company", row["display_name"])
                payload["company_id"] = row["brand_id"]
                if mc.store_snapshot(
                        conn, market_id=market["id"],
                        brand_id=row["brand_id"], source=SOURCE_ATS_JOBS,
                        snapshot_type="job_posting",
                        provider_item_id=posting["posting_id"],
                        data=payload, published_at=posting.get("posted_date"),
                        run_id=run_id):
                    new += 1
            # Per vendor, for the idle-in-transaction reason above.
            sch.record_success(conn, ats.SOURCE_JOBS, [row["brand_id"]])
            conn.commit()

        # A board that could not be read is not evidence its listings closed.
        mc.record_run_coverage(conn, run_id, seen_item_ids=seen_items,
                               uncovered_brand_ids=failed_ids)
        if failed_ids:
            sch.record_failure(conn, ats.SOURCE_JOBS, failed_ids,
                               error="hiring board unreadable")
        # An unreadable board is already recorded above: uncovered on the run,
        # so its listings are never called closed, and backed off in its
        # policy. The run itself succeeded for every board it did read.
        # Closing it as "partial" made the due gate, which counts succeeded
        # runs only, re-fire the sweep on every ten-minute tick for as long
        # as one board stayed down: 68 runs in eleven hours on aisecurity on
        # 12 Oct 2026, every other company's board re-read each time, and no
        # listing ever counted as open because the read path ignores partial
        # runs. "failed" is kept for a run that read nothing at all.
        mc.close_run(conn, run_id,
                     status="failed" if failed and not received else "succeeded",
                     received=received, new=new, skipped=received - new,
                     error=(f"{failed} board(s) unreadable" if failed else None))
        conn.commit()
        logger.info("market %s: ats jobs — %d listing(s) from %d board(s), "
                    "%d new, %d unreadable", market["id"], received,
                    len(boards) - failed, new, failed)
    except Exception as e:                                        # noqa: BLE001
        conn.rollback()
        mc.close_run(conn, run_id,
                     status="partial" if received else "failed",
                     received=received, new=new, error=str(e))
        conn.commit()
        logger.warning("ats jobs stopped after %d listing(s): %s", received, e)
    return 1


# ── Page state ──────────────────────────────────────────────────────────────

async def _poll_pages(conn, market: Dict[str, Any], vendors: List[dict],
                      now: datetime, forced_run_id: Optional[int] = None) -> int:
    from app.collectors import vendor_web_collector as vw
    from app.services import entity_scheduler as sch

    if forced_run_id is None:
        if _is_due(conn, market["id"], SOURCE_PAGES, now) is None:
            return 0
        if _circuit_open(conn, market["id"], SOURCE_PAGES):
            return 0
        run_id = mc.open_run(conn, market_id=market["id"], source=SOURCE_PAGES,
                             provider=PROVIDER_INTERNAL)
    else:
        run_id = forced_run_id

    # Committed before fetching, and again before every page fetch — same
    # reason as _discover_feeds: awaiting HTTP inside an open transaction
    # exposes the connection to the 60-second idle-in-transaction timeout, and
    # a single transaction across the sweep loses every vendor when it trips.
    conn.commit()

    fetched = changed = unchanged = errors = 0
    try:
        for vendor in vendors[: _max_vendors_per_run()]:
            pages = conn.execute(text("""
                SELECT baseline->'web_pages' FROM bw_market_brands
                WHERE market_id = :m AND brand_id = :b
            """), {"m": market["id"], "b": vendor["brand_id"]}).scalar() or []
            polled = vendor_errors = 0
            for page in pages:
                if not isinstance(page, dict) or not page.get("url"):
                    continue
                url = page["url"]
                prior = conn.execute(text("""
                    SELECT data, content_hash FROM bw_vendor_snapshots
                    WHERE brand_id = :b AND provider_item_id = :u
                      AND snapshot_type = 'page_state'
                    ORDER BY observed_at DESC LIMIT 1
                """), {"b": vendor["brand_id"], "u": url}).first()
                prior_data = (prior[0] if prior else None) or {}
                # Both reads for this page are done. The only commit in this
                # loop used to sit inside the "changed materially" branch
                # below, so a vendor whose pages were all unchanged — the
                # common case — held one transaction open across every fetch
                # and tripped the 60-second idle-in-transaction timeout.
                conn.commit()
                result = await vw.fetch_page(
                    url, etag=prior_data.get("etag"),
                    last_modified=prior_data.get("last_modified"),
                    prior_hash=prior[1] if prior else None,
                )
                fetched += 1
                if result.error:
                    errors += 1
                    vendor_errors += 1
                    continue
                polled += 1
                if not result.changed:
                    unchanged += 1
                    continue
                diff = vw.diff_pages(prior_data.get("text"), result.text)
                if not diff["material"]:
                    # Reflow, not news. Storing it would put a change on the
                    # vendor's timeline nobody could point at.
                    unchanged += 1
                    continue
                mc.store_snapshot(
                    conn, market_id=market["id"], brand_id=vendor["brand_id"],
                    source=SOURCE_PAGES, snapshot_type="page_state",
                    provider_item_id=url,
                    data={"url": result.url, "kind": page.get("kind"),
                          "title": result.title, "text": result.text,
                          "etag": result.etag,
                          "last_modified": result.last_modified,
                          "diff": diff, "http_status": result.status},
                    observed_at=result.fetched_at, run_id=run_id,
                )
                changed += 1
                conn.commit()
                await asyncio.sleep(0.3)  # courtesy spacing on one host

            # Credited on having read the vendor's pages, not on having found
            # a change in them. A snapshot is only written when a page changes
            # materially, and reconcile_from_history reads snapshots, so a
            # vendor with a stable website was indistinguishable from one never
            # fetched: nineteen vendors were credited here while sixty-four
            # read as unmeasured after a sweep that fetched all of them.
            if polled:
                sch.record_success(conn, SOURCE_PAGES, [vendor["brand_id"]])
                conn.commit()
            elif vendor_errors:
                # Every page for this vendor failed. Backed off rather than
                # left untouched, so a host that is always down stops taking a
                # slot on every pass.
                sch.record_failure(conn, SOURCE_PAGES, [vendor["brand_id"]],
                                   "all discovered pages failed to fetch")
                conn.commit()
            # A vendor with no discovered pages is neither credited nor failed.
            # There is nothing to read for it, and saying we measured it would
            # hide that feed discovery found it no pages.
        mc.close_run(conn, run_id, status="succeeded", received=fetched,
                     new=changed, skipped=unchanged + errors)
        conn.commit()
    except Exception as e:
        conn.rollback()
        mc.close_run(conn, run_id,
                     status="partial" if changed else "failed",
                     received=fetched, new=changed,
                     skipped=unchanged + errors, error=str(e))
        conn.commit()
        logger.warning("page poll stopped after %d change(s): %s", changed, e)
    return 1


# ── Crunchbase and job listings ─────────────────────────────────────────────

async def _poll_dataset(conn, market: Dict[str, Any], source: str,
                        now: datetime, forced_run_id: Optional[int] = None,
                        forced_brand_id: Optional[int] = None) -> int:
    """Queue one Bright Data batch for a non-LinkedIn-post dataset.

    Same shape as ``_poll_linkedin``: the run row is committed before the
    trigger, because a callback that arrives with nowhere to land is a batch
    paid for and lost. ``forced_brand_id`` narrows the batch to one vendor —
    set from that vendor's own "Fetch now", never from the market-wide cadence.
    """
    from app.routes.market_monitor_routes import callback_url
    from app.services.brightdata_linkedin import (
        BrightDataError, LinkedInDatasetClient, api_key, webhook_auth_value,
    )

    from app.services import entity_scheduler as sch

    # Refuse before opening a run. A market-wide PitchBook/ZoomInfo/Indeed
    # request used to be admitted, claimed, and then failed as undispatched —
    # one failed run per source per scheduler cycle, which buries real
    # failures. Paused sources are refused the same way.
    try:
        sch.admit_request(conn, source, forced_brand_id)
    except ValueError as exc:
        logger.info("market %s: %s not dispatched — %s",
                    market["id"], source, exc)
        return 0

    # Crunchbase is the one paid source whose identifier can be derived instead
    # of entered, so deriving it is identifier maintenance and not collection.
    # It has to happen before every gate below, because all of them return
    # early: this used to sit after the claim, where a pass with nothing due
    # returns at the `not claimed_brand_ids` guard, and a pass outside the
    # weekly cadence returns at `_is_due`. A vendor added to the registry could
    # therefore never get a URL, never become eligible, and never be claimed —
    # a deadlock rather than a delay. 44 of this market's 84 vendors sat that
    # way. Seeding is a local slug guess against the vendor's own name: no
    # provider call, no cost, and a no-op once every vendor has one.
    if source == SOURCE_CRUNCHBASE:
        try:
            seeded = mc.seed_crunchbase_urls(conn, market["id"])
            if seeded.get("seeded"):
                # A URL only makes a vendor collectable once its policy row
                # agrees, and claim_due reads the policy. Same reason the ATS
                # sweep re-seeds after discovering a hiring board.
                sch.seed_policies(conn, source)
                logger.info("market %s: seeded %d Crunchbase URL(s)",
                            market["id"], seeded["seeded"])
            conn.commit()
        except Exception:                                       # noqa: BLE001
            # Preparation, not the work. A fault here must not stop the batch
            # for the vendors that already have a URL.
            conn.rollback()
            logger.exception("market %s: could not seed Crunchbase URLs",
                             market["id"])

    if forced_run_id is None:
        if _is_due(conn, market["id"], source, now) is None:
            return 0
        if _circuit_open(conn, market["id"], source):
            return 0

    key = api_key()
    if not key:
        return 0

    # Which vendors this batch is for. Claimed from the per-vendor policies so
    # successive passes sweep the roster instead of re-reading the first
    # twenty by sort_order, which left sixty-four vendors never collected.
    claimed_brand_ids: list = []
    if forced_brand_id is None and source in sch.SCHEDULED_SOURCES:
        # This market's vendors only, and for the two batch datasets the whole
        # roster: one Crunchbase or LinkedIn jobs batch is meant to read every
        # vendor, and the market's cadence gate above already decided it is
        # time. See claim_due for what the global, capped, due-only claim did.
        claimed_brand_ids = sch.claim_due(
            conn, source, market_id=market["id"],
            whole_market=source in (SOURCE_CRUNCHBASE, SOURCE_JOBS))
        conn.commit()
        if not claimed_brand_ids:
            return 0

    companies: list = []
    if source == SOURCE_CRUNCHBASE:
        # Seeded above, before the gates.
        url_map = mc.crunchbase_url_map(conn, market["id"])
        urls = ([u for u, bid in url_map.items() if bid == forced_brand_id]
                if forced_brand_id is not None else list(url_map.keys()))
    elif source in (SOURCE_PITCHBOOK, SOURCE_ZOOMINFO):
        # No seeding step, unlike Crunchbase — there is no guess to seed. A
        # vendor has a URL here only if an operator entered one.
        kind = "pitchbook_url" if source == SOURCE_PITCHBOOK else "zoominfo_url"
        url_map = mc.identifier_url_map(conn, market["id"], kind)
        urls = ([u for u, bid in url_map.items() if bid == forced_brand_id]
                if forced_brand_id is not None else list(url_map.keys()))
    elif source == SOURCE_INDEED:
        rows = conn.execute(text("""
            SELECT b.display_name FROM bw_market_brands mb
            JOIN bw_brands b ON b.id = mb.brand_id
            WHERE mb.market_id = :m AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id))
              AND mb.role <> 'excluded'
              AND (:bid IS NULL OR mb.brand_id = :bid)
            ORDER BY mb.sort_order
        """), {"m": market["id"], "bid": forced_brand_id}).fetchall()
        # `location` is a required Indeed input with no "anywhere" value, so
        # each search needs one. The vendor's own LinkedIn headquarters is the
        # best answer we hold — 70 of 82 vendors have one — and the country
        # comes from the same reading. Falling back to the United States is a
        # guess and is the reason a miss here reads as "no listings" rather
        # than "wrong place"; the employer check downstream stops it becoming
        # somebody else's jobs either way.
        companies = []
        for row in rows:
            employer = row[0].split("(")[0].strip()
            profile = conn.execute(text("""
                SELECT data->>'headquarters' AS hq, data->>'country' AS country
                  FROM bw_vendor_snapshots
                 WHERE brand_id = (SELECT id FROM bw_brands WHERE display_name = :n)
                   AND snapshot_type = 'profile'
                 ORDER BY observed_at DESC LIMIT 1
            """), {"n": row[0]}).mappings().first()
            hq = (profile or {}).get("hq")
            country = ((profile or {}).get("country") or "US").split(",")[0].strip()
            companies.append({
                "employer": employer,
                "location": hq or "United States",
                "country": country or "US",
            })
        if forced_brand_id is None:
            companies = companies[: _max_vendors_per_run()]
        urls = [c["employer"] for c in companies]
    elif source == SOURCE_JOBS:
        # Job discovery works on employer name, not URL. Attribution still
        # happens on the company_url the provider returns, matched against the
        # vendor's stored identifier — a name match alone is too loose to
        # attribute a posting.
        # The employer name LinkedIn itself uses, when we have read the
        # vendor's company page: the registry's display name is often not it
        # ("Twelve Labs" finds nothing, "TwelveLabs" finds 13 roles; "Avid
        # Technology" finds a staffing firm, "Avid" finds Avid). Measured on
        # dalet, 26 Oct 2026.
        rows = conn.execute(text("""
            SELECT mb.brand_id, b.display_name,
                   mb.baseline->>'hq_country' AS country,
                   (SELECT NULLIF(s.data->>'name', '') FROM bw_vendor_snapshots s
                     WHERE s.brand_id = mb.brand_id AND s.source = 'linkedin_company_profile'
                       AND s.snapshot_type = 'profile'
                     ORDER BY s.observed_at DESC LIMIT 1) AS linkedin_name
            FROM bw_market_brands mb
            JOIN bw_brands b ON b.id = mb.brand_id
            WHERE mb.market_id = :m AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id))
              AND mb.role <> 'excluded'
              AND (:bid IS NULL OR mb.brand_id = :bid)
            ORDER BY mb.sort_order
        """), {"m": market["id"], "bid": forced_brand_id}).fetchall()
        companies = [{"brand_id": int(r[0]),
                      "name": (r[3] or r[1]).split("(")[0].strip(),
                      "location": r[2] or "United States"} for r in rows]
        if claimed_brand_ids:
            # The batch is the claimed vendors, all of them. This used to slice
            # the first N by sort_order while the claimed set was recorded as
            # requested: Bright Data was sent one list and the policies were
            # stamped for another, so the 16 vendors past the cap were never
            # searched yet read as covered, and the vendors searched but not
            # claimed never had their listings' presence recorded.
            claimed = set(claimed_brand_ids)
            companies = [c for c in companies if c["brand_id"] in claimed]
        elif forced_brand_id is None:
            companies = companies[: _max_vendors_per_run()]
        urls = [c["name"] for c in companies]
    else:
        urls = list(mc.linkedin_url_map(conn, market["id"])[0].keys())
    if claimed_brand_ids:
        # The batch is exactly the vendors this pass claimed. Slicing the
        # first N by sort_order is what pinned collection to the same
        # nineteen vendors while sixty-four were never collected at all.
        claimed = set(claimed_brand_ids)
        if source in (SOURCE_CRUNCHBASE, SOURCE_PITCHBOOK, SOURCE_ZOOMINFO):
            urls = [u for u, bid in url_map.items() if bid in claimed]
    elif source != SOURCE_JOBS and forced_brand_id is None:
        urls = urls[: _max_vendors_per_run()]

    # Only the vendors actually going up in this batch advance on the callback.
    # A claimed vendor that is not in it — no URL, not in this market's list —
    # is released now rather than stamped as collected, because recording a
    # success for a vendor the provider was never asked about is how a gap in
    # collection turns into a confident zero (same rule as _poll_linkedin).
    if source == SOURCE_JOBS:
        dispatched_brand_ids = [c["brand_id"] for c in companies
                                if c.get("brand_id") is not None]
    elif source in (SOURCE_CRUNCHBASE, SOURCE_PITCHBOOK, SOURCE_ZOOMINFO):
        dispatched_brand_ids = [url_map[u] for u in urls if u in url_map]
    else:
        dispatched_brand_ids = []
    if claimed_brand_ids:
        dispatched = set(dispatched_brand_ids)
        stranded = [b for b in claimed_brand_ids if b not in dispatched]
        if stranded:
            sch.release_claims(conn, source, stranded)
            conn.commit()

    if not urls:
        if claimed_brand_ids:
            # Claimed but nothing dispatchable: release rather than leaving
            # the vendors locked until the claim times out.
            sch.release_claims(conn, source, claimed_brand_ids)
            conn.commit()
        if forced_run_id:
            mc.close_run(conn, forced_run_id, status="succeeded",
                         error="no vendors with a usable URL for this source")
            conn.commit()
        return 0

    run_id = forced_run_id or mc.open_run(
        conn, market_id=market["id"], source=source,
        provider=PROVIDER_BRIGHTDATA, status="queued")
    if claimed_brand_ids and dispatched_brand_ids:
        # Recorded on the run so a batch that succeeds with zero
        # records still advances these vendors. Without it they
        # stay permanently due and the same batch goes up again
        # on every pass. The dispatched set, not the claimed one:
        # the read path takes this list as the vendors the run
        # looked at, and a listing absent from a run that never
        # asked about its vendor is not a listing that closed.
        conn.execute(text("""
            UPDATE bw_collection_runs SET requested_brand_ids = :ids
             WHERE id = :r
        """), {'ids': dispatched_brand_ids, 'r': run_id})
    conn.commit()

    client = LinkedInDatasetClient(key)
    try:
        if source == SOURCE_CRUNCHBASE:
            result = await client.trigger_crunchbase(
                urls, webhook_url=callback_url(run_id),
                webhook_auth=webhook_auth_value())
        elif source == SOURCE_PITCHBOOK:
            result = await client.trigger_pitchbook(
                urls, webhook_url=callback_url(run_id),
                webhook_auth=webhook_auth_value())
        elif source == SOURCE_ZOOMINFO:
            result = await client.trigger_zoominfo(
                urls, webhook_url=callback_url(run_id),
                webhook_auth=webhook_auth_value())
        elif source == SOURCE_INDEED:
            result = await client.trigger_indeed_discover(
                companies, webhook_url=callback_url(run_id),
                webhook_auth=webhook_auth_value())
        else:
            result = await client.trigger_jobs(
                companies, limit_per_input=mc.JOBS_PER_COMPANY,
                webhook_url=callback_url(run_id),
                webhook_auth=webhook_auth_value())
    except BrightDataError as e:
        mc.close_run(conn, run_id, status="failed", error=str(e))
        if claimed_brand_ids and dispatched_brand_ids:
            sch.record_failure(conn, source, dispatched_brand_ids, error=str(e))
        conn.commit()
        logger.warning("market %s: %s trigger failed: %s", market["id"], source, e)
        return 1

    mc.attach_job(conn, run_id, result.snapshot_id)
    conn.execute(text("""
        UPDATE bw_collection_runs SET status = 'running', request_hash = :rh,
               records_received = :n WHERE id = :r
    """), {"rh": result.request_hash, "n": result.requested, "r": run_id})
    conn.commit()
    logger.info("market %s: queued %s batch %s for %d vendors",
                market["id"], source, result.snapshot_id, result.requested)
    return 1


# ── LinkedIn ────────────────────────────────────────────────────────────────

async def _poll_linkedin(conn, market: Dict[str, Any], source: str,
                         now: datetime, forced_run_id: Optional[int] = None,
                         forced_brand_id: Optional[int] = None) -> int:
    """Queue one async Bright Data batch for the market's vendors, or for one
    vendor when ``forced_brand_id`` is set from that vendor's "Fetch now"."""
    from app.routes.market_monitor_routes import callback_url
    from app.services.brightdata_linkedin import (
        BrightDataError, LinkedInDatasetClient, api_key, webhook_auth_value,
    )

    from app.services import entity_scheduler as sch

    # Refused before a run is opened, the same way the non-LinkedIn path does
    # it. Neither posts nor profiles are paused today, but a paused source that
    # still opened a run would write one failed row per cycle, which is what
    # buries real failures.
    try:
        sch.admit_request(conn, source, forced_brand_id)
    except ValueError as exc:
        logger.info("market %s: %s not dispatched — %s",
                    market["id"], source, exc)
        return 0

    since = _is_due(conn, market["id"], source, now)
    if forced_run_id is None:
        if since is None or _circuit_open(conn, market["id"], source):
            return 0
    elif since is None:
        # Forced: no cadence gate, but still only ask for what we have not
        # already collected.
        since = _last_success(conn, market["id"], source) or (now - INITIAL_LOOKBACK)

    key = api_key()
    if not key:
        if forced_run_id:
            mc.close_run(conn, forced_run_id, status="failed",
                         error="no Bright Data key configured")
            conn.commit()
        return 0

    # Which vendors this batch is for. Claimed from the per-vendor policies so
    # successive passes sweep the whole roster. Taking the first twenty by
    # sort_order — what this path used to do — pinned posts and profiles to the
    # same twenty vendors and left the other sixty-three never collected once,
    # so all of them read as a measured zero rather than as unmeasured.
    claimed_brand_ids: List[int] = []
    if forced_brand_id is None:
        # This market's vendors only. Policies are per vendor, so an unscoped
        # claim took whatever was due in any market and stranded the rest.
        # Profiles are one cheap record per vendor a week, so that batch is
        # the whole roster: capped at 100 by sort_order, the same 16 vendors
        # were behind every week and 22 follower counts always read stale.
        # Posts keep the cap, because each vendor costs several records.
        claimed_brand_ids = sch.claim_due(
            conn, source, market_id=market["id"],
            whole_market=source == SOURCE_PROFILE)
        conn.commit()
        if not claimed_brand_ids:
            return 0

    where_claimed = ""
    params: Dict[str, Any] = {"m": market["id"], "bid": forced_brand_id}
    if claimed_brand_ids:
        where_claimed = " AND mb.brand_id = ANY(:ids)"
        params["ids"] = claimed_brand_ids

    rows = conn.execute(text(f"""
        SELECT mb.brand_id, i.normalized_value
          FROM bw_vendor_identifiers i
          JOIN bw_market_brands mb ON mb.brand_id = i.brand_id
                                   AND mb.market_id = :m
         WHERE i.kind = 'linkedin_company_url' AND i.valid_to IS NULL
           AND mb.collection_enabled AND NOT EXISTS (SELECT 1 FROM bw_markets cur_m JOIN bw_market_brands src_mb ON src_mb.brand_id = mb.brand_id AND src_mb.market_id <> mb.market_id AND src_mb.collection_enabled AND src_mb.role <> 'excluded' WHERE cur_m.id = mb.market_id AND COALESCE(cur_m.config->'shares_collection_from', '[]'::jsonb) @> to_jsonb(src_mb.market_id)) AND mb.role <> 'excluded'
           AND (:bid IS NULL OR mb.brand_id = :bid){where_claimed}
         ORDER BY mb.sort_order
    """), params).fetchall()
    urls = [r[1] for r in rows]

    # Only the vendors actually going up in this batch advance on the callback.
    # A claimed vendor that no URL was found for is released instead, because
    # recording success for a vendor the provider was never asked about is how
    # a gap in collection turns into a confident zero.
    dispatched_brand_ids = [int(r[0]) for r in rows]
    dispatched = set(dispatched_brand_ids)
    stranded = [b for b in claimed_brand_ids if b not in dispatched]
    if stranded:
        sch.release_claims(conn, source, stranded)
        conn.commit()

    if not urls:
        if forced_run_id:
            mc.close_run(conn, forced_run_id, status="succeeded",
                         error="no vendors with a LinkedIn URL and collection enabled")
            conn.commit()
        return 0

    # The run row is committed BEFORE the trigger call. A callback that arrives
    # while we are still awaiting the HTTP response needs a row to land on, and
    # losing a snapshot id means paying for records we can never claim.
    run_id = forced_run_id or mc.open_run(
        conn, market_id=market["id"], source=source,
        provider=PROVIDER_BRIGHTDATA, status="queued")
    if dispatched_brand_ids:
        # Recorded on the run so a batch that succeeds with zero records still
        # advances these vendors. Without it they stay permanently due and the
        # same batch goes up again on every pass. It is also the only way the
        # post source can ever record a per-vendor success: posts become
        # articles rather than snapshots, so reconcile_from_history cannot see
        # them.
        conn.execute(text("""
            UPDATE bw_collection_runs SET requested_brand_ids = :ids
             WHERE id = :r
        """), {"ids": dispatched_brand_ids, "r": run_id})
    conn.commit()

    client = LinkedInDatasetClient(key)
    try:
        if source == SOURCE_POSTS:
            result = await client.trigger_posts(
                urls, since=since, limit_per_input=_posts_per_vendor(),
                webhook_url=callback_url(run_id),
                webhook_auth=webhook_auth_value())
        else:
            result = await client.trigger_profiles(
                urls, webhook_url=callback_url(run_id),
                webhook_auth=webhook_auth_value())
    except BrightDataError as e:
        mc.close_run(conn, run_id, status="failed", error=str(e))
        if dispatched_brand_ids:
            sch.record_failure(conn, source, dispatched_brand_ids, error=str(e))
        conn.commit()
        logger.warning("market %s: %s trigger failed (retryable=%s): %s",
                       market["id"], source, e.retryable, e)
        return 1

    mc.attach_job(conn, run_id, result.snapshot_id)
    conn.execute(text("""
        UPDATE bw_collection_runs
        SET status = 'running', request_hash = :rh, records_received = :n
        WHERE id = :r
    """), {"rh": result.request_hash, "n": result.requested, "r": run_id})
    conn.commit()
    logger.info("market %s: queued %s batch %s for %d vendors",
                market["id"], source, result.snapshot_id, result.requested)
    return 1


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def _close_stranded_runs(conn) -> int:
    """Fail the in-process runs a restart killed, so their sources can run.

    A run in ``running`` with no provider ``job_id`` is an in-process sweep
    (site checks, discovery, corpus match, post review); the process is the
    only thing that could finish it, and this is a new process. Twice on
    31 August 2026 such a row sat for days and ``_in_flight`` blocked its
    source the whole time. A running row *with* a ``job_id`` is a Bright
    Data batch: the provider still has it and the callback can still land,
    so those stay open. Scheduler claims held by the dead sweep release
    themselves after CLAIM_TIMEOUT (two hours).
    """
    rows = conn.execute(text("""
        UPDATE bw_collection_runs
           SET status = 'failed', completed_at = NOW(),
               error = 'found running at startup with no provider job; the '
                       'process that ran it is gone (closed by the monitor)'
         WHERE status = 'running' AND job_id IS NULL
        RETURNING id, source
    """)).fetchall()
    conn.commit()
    for run_id, source in rows:
        logger.warning("closed stranded run %s (%s) at startup", run_id, source)
    return len(rows)


async def _tick_off_loop() -> Dict[str, Any]:
    """Run tick() on its own thread and event loop, and wait for the result.

    The tick does its database work on a synchronous connection, inside async
    helpers as well as plain ones, so on the web server's loop every query
    froze the site. Moving the corpus scan alone (61780f80) cut the 13:40-style
    stalls from the length of the scan (35-74s) to 3-5s; the rest of the tick
    caused those. A daemon thread, so a restart never waits for a tick; work
    cut off mid-run is rolled back with its connection.
    """
    loop = asyncio.get_running_loop()
    done: asyncio.Future = loop.create_future()

    def _settle(result=None, exc=None) -> None:
        if done.done():
            return
        if exc is not None:
            done.set_exception(exc)
        else:
            done.set_result(result)

    def _run() -> None:
        try:
            result, exc = asyncio.run(tick()), None
        except BaseException as e:  # noqa: BLE001 - handed back to the caller
            result, exc = None, e
        try:
            loop.call_soon_threadsafe(_settle, result, exc)
        except RuntimeError:
            pass  # the web server's loop closed while the tick ran

    threading.Thread(target=_run, name="market-monitor-tick", daemon=True).start()
    return await done


async def run_market_monitor():
    """Background task registered by the module registry."""
    logger.info("Market Monitor background task started")
    _background_task_status["running"] = True
    try:
        conn = get_database_instance()._temp_get_connection()
        try:
            _close_stranded_runs(conn)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 — cleanup must never keep the monitor down
        logger.exception("stranded-run cleanup failed; continuing")
    while True:
        try:
            if _enabled():
                _background_task_status["last_check_time"] = datetime.now()
                summary = await _tick_off_loop()
                _background_task_status["markets_polled"] = summary["markets"]
                if summary["runs"]:
                    logger.info("Market Monitor: %s", summary)
        except asyncio.CancelledError:
            logger.info("Market Monitor cancelled")
            _background_task_status["running"] = False
            raise
        except Exception as e:
            _background_task_status["last_error"] = str(e)
            logger.exception("Market Monitor cycle failed")
        await asyncio.sleep(OUTER_SLEEP_SECONDS)
