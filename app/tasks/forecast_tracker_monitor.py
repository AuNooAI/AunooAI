"""Scheduled re-runs of forecast assessments.

For every stored horizons run that has a matching deck overlay, this monitor
kicks off a full-window assessment if the last one is older than the
staleness threshold, so the tracker keeps scoring each forecast until the
next one replaces it. Topics outside any bundle get a live + placebo pair;
the Wiley pair runs its placebo half only with ``WILEY_ASSESS_PLACEBO=1``.

Since 19 Oct 2026 every scheduled run is full-window, read through
``app/services/wiley_evidence_window.py``. There is no newest-2,000 cut, no
8-week cut and no sampling.

* A topic outside any Wiley bundle reads every approved article from the
  forecast date to today.
* A topic in a Wiley bundle goes through ``assess_pair_for_wiley``, so the
  bundle's narrative, locks and synthesis carry over. Its window is the one in
  the period's evidence protocols, which ``build_protocols`` freezes when it
  first writes them. Until something moves that window's end forward, the pair
  re-reads the same days. The weekly evidence job (``wiley_evidence_monitor``)
  moves it every ``WILEY_EVIDENCE_MONITOR_INTERVAL_DAYS``. We record
  ``window_lag_days`` (today minus the window's end) on every run and log at
  ERROR when it is over the tolerance: that interval plus one day, unless
  ``FORECAST_TRACKER_WINDOW_LAG_TOLERANCE_DAYS`` is set.
* A bundle run is due early, before its 30 days, once the protocol window
  ends later than the window its newest live row read.
* The active Wiley period of each cadence (quarterly and monthly) is the
  newest saved bundle with archived topics left out, the same rule the weekly
  evidence job uses (``wiley_evidence_monitor.active_periods``), not the
  calendar period. So the Q4 forecasts stay tracked after 1 Jan until a Q1
  bundle exists. Unlike that job, membership does not need evidence
  protocols: a bundle topic without them goes to ``assess_pair_for_wiley``,
  which refuses (``WindowMismatch`` / ``MissingEvidenceProtocol``) rather
  than letting the plain path write a row on another window.
* A topic whose newest row was built against evidence protocols is never
  re-assessed without them.
* For a bundle topic the monitor assesses the run of record (the run of the
  topic's newest live row). A newer forecast run on the topic gets no job: the
  tick records it as refused (``NewForecastNeedsDecision``, ERROR) until it
  is adopted. The next period's bundle
  build adopts it (``adopt_new_forecasts_for_build``), or
  ``scripts/wiley_recover_and_assess.py assess --adopt-new-forecast`` does.
  At most one scheduled job runs per topic.
* A live row with no placebo partner is rescheduled at most
  REFUSAL_ESCALATE_AFTER times in a row, then left until its staleness mark
  with an ERROR in ``last_error``.
* Each pair holds a Postgres advisory lock on its topic
  (``topic_lock_key``), taken on the direct Postgres port. If the lock can't
  be read, the run is refused, not run unlocked.
  scripts/wiley_recover_and_assess.py takes the same lock; the manual routes
  do not yet, so they are caught only by the in-process task check.

A run counts as fresh only when its newest completed live row has a placebo
partner, a stored baseline correction, or a ``placebo_skipped`` note (the
Wiley pair with its placebo half off). Refusals say whether any row was
written, and a run refused again and again is raised to ERROR and shown in
``last_error``. Each run logs its cost and run time.

Disabled by default: set ``FORECAST_TRACKER_AUTO_RUN=true`` in the tenant env
to enable. Don't enable on tenants that don't use the brief.

State lives in the existing ``forecast_assessments`` table; the last
assessment timestamp per run is the "when did we last check this?" signal.
"""
from __future__ import annotations

import asyncio
import logging
import os
import time
from datetime import date, datetime, timezone, timedelta
from pathlib import Path
import json

from sqlalchemy import text

logger = logging.getLogger(__name__)

# Tunables (override via env if needed). Defaults are monthly cadence —
# staleness=30d means a topic gets re-assessed once a month. The check loop
# only inspects "should we run?" — actual work only happens at the staleness
# boundary, so a 6h check interval is plenty.
CHECK_INTERVAL_SECONDS = int(os.getenv("FORECAST_TRACKER_CHECK_INTERVAL_SEC", "21600"))  # 6 h
STALENESS_DAYS = int(os.getenv("FORECAST_TRACKER_STALENESS_DAYS", "30"))
# No WINDOW_WEEKS and no MAX_ARTICLES: scheduled runs read the whole window
# from the forecast date to today (19 Oct 2026). The old 8-week and
# newest-2,000 cuts were removed, not made configurable.

#: Bundle cadences checked for Wiley membership, in order of precedence.
BUNDLE_CADENCES = ("quarterly", "monthly")

#: The LLM ledger batches writes every 5 seconds; wait this long before
#: summing a job's cost so its last calls are in.
COST_FLUSH_WAIT_SEC = float(os.getenv("FORECAST_TRACKER_COST_FLUSH_WAIT_SEC", "6"))

def _default_lag_tolerance() -> int:
    """The weekly evidence job moves the window every N days (default 7), so
    a lag up to N days is normal. One more day covers the job's own run."""
    try:
        interval = int(os.getenv("WILEY_EVIDENCE_MONITOR_INTERVAL_DAYS", "7") or 7)
    except ValueError:
        interval = 7
    return max(1, interval) + 1


#: Days a Wiley pair's window may end before today without an ERROR.
WINDOW_LAG_TOLERANCE_DAYS = int(os.getenv("FORECAST_TRACKER_WINDOW_LAG_TOLERANCE_DAYS", "")
                                or _default_lag_tolerance())

#: Refusals in a row for one run before it is logged at ERROR and shown in
#: ``last_error``.
REFUSAL_ESCALATE_AFTER = int(os.getenv("FORECAST_TRACKER_REFUSAL_ESCALATE_AFTER", "3"))

#: Task-name prefixes of jobs that write assessment rows for a topic.
PAIR_TASK_PREFIXES = ("forecast_paired", "forecast_assessment", "assess_pair",
                      "wiley_recover_and_assess", "forecast_adopt")

# run_id -> refusals in a row. Cleared when the run completes.
_REFUSAL_STREAK: dict = {}

# run_id -> pairs rescheduled in a row because the newest live row had no
# placebo partner. After REFUSAL_ESCALATE_AFTER the run is left until its
# staleness mark, so a placebo half that keeps failing does not write a new
# live row every tick. Cleared when a paired row is seen.
_UNPAIRED_STREAK: dict = {}

_status = {
    "enabled": False,
    "running": False,
    "last_check_time": None,
    "last_error": None,
    "last_kicked_off": [],  # list of (topic, run_id, kicked_at)
    "last_delivery_check": None,
    "last_delivery_results": [],  # list of {cadence, period_label, topics, ok, at}
    "last_results": [],  # list of {topic, run_id, path, outcome, seconds, cost_usd, ...}
}

# run_id -> task_id of the scheduled assessment currently running for it.
# Repeated monitor ticks must not stack jobs on the same run: the paired job
# takes ~15 minutes, and a hung or slow one would otherwise be relaunched on
# every tick. Cleared in the job's finally block, so a failure cannot wedge a
# run out of scheduling permanently.
_ACTIVE_RUN_JOBS: dict = {}
# run_id -> the asyncio task handle, so a job that was cancelled or died before
# its body ran (and therefore never reached the finally that clears the marker)
# can still be detected as finished.
_ACTIVE_TASK_HANDLES: dict = {}
# run_id -> topic of that scheduled job, so one topic gets one job at a time.
_ACTIVE_RUN_TOPICS: dict = {}


def _is_job_active(task_manager, run_id: str) -> bool:
    """True while this run's scheduled assessment is still going.

    The in-memory marker is authoritative for this process. It is cross-checked
    against the task manager so a task that died without unwinding (process
    restart, cancelled task) does not block the run forever.
    """
    task_id = _ACTIVE_RUN_JOBS.get(run_id)
    if not task_id:
        return False
    try:
        status = (task_manager.get_task_status(task_id) or {}).get("status")
    except Exception:
        status = None
    if status in ("completed", "failed", "cancelled", "error", None):
        _ACTIVE_RUN_JOBS.pop(run_id, None)
        return False
    if status == "pending":
        # A queued task is legitimately pending while it waits for a slot, but
        # a task cancelled before its body ran also stays pending forever and
        # never clears the marker — which would wedge this run out of
        # scheduling for the life of the process. Trust the asyncio task, not
        # the persisted status.
        handle = _ACTIVE_TASK_HANDLES.get(run_id)
        if handle is None or handle.done():
            _ACTIVE_RUN_JOBS.pop(run_id, None)
            _ACTIVE_TASK_HANDLES.pop(run_id, None)
            return False
    return True


# Override day-of-month + month checks for testing (e.g.
# FORECAST_DELIVERY_FORCE_DAY=22 to make today behave as the 1st of the month).
_FORCE_DAY = int(os.getenv("FORECAST_DELIVERY_FORCE_DAY", "0") or 0)
_FORCE_QUARTER_MONTH = os.getenv("FORECAST_DELIVERY_FORCE_QUARTER", "").lower() in ("1", "true", "yes")


def get_task_status() -> dict:
    return dict(_status)


async def run_forecast_tracker_monitor():
    """Main loop. Gated by env flag — exits immediately if unset."""
    if os.getenv("FORECAST_TRACKER_AUTO_RUN", "").lower() not in ("1", "true", "yes"):
        logger.info("Forecast tracker auto-run disabled (FORECAST_TRACKER_AUTO_RUN unset)")
        return

    _status["enabled"] = True
    _status["running"] = True
    logger.info(
        "Forecast tracker monitor started (interval=%ds, staleness=%dd, full window)",
        CHECK_INTERVAL_SECONDS, STALENESS_DAYS,
    )

    while True:
        try:
            _status["last_check_time"] = datetime.now(timezone.utc).isoformat()
            await _check_and_kick_off()
            await _check_delivery_cadences()
        except Exception as e:
            logger.error("Forecast tracker monitor loop error: %s", e, exc_info=True)
            _status["last_error"] = str(e)
        await asyncio.sleep(CHECK_INTERVAL_SECONDS)


async def _check_delivery_cadences():
    """Fire monthly / quarterly bundle deliveries on calendar boundaries.

    Runs once per check-loop iteration. Idempotent: ``last_delivered_at`` on
    each topic guards against double-sends within the same period.

    Boundaries:
    * monthly  → day-of-month == 1
    * quarterly → day-of-month == 1 AND month in (1, 4, 7, 10)
    """
    from app.database import get_database_instance
    from app.services.wiley_delivery_service import deliver_bundle

    now = datetime.now(timezone.utc)
    _status["last_delivery_check"] = now.isoformat()

    day = _FORCE_DAY or now.day
    if day != 1:
        return  # only fire on the 1st of the month

    is_quarter_start = (now.month in (1, 4, 7, 10)) or _FORCE_QUARTER_MONTH

    db = get_database_instance()
    configs = db.facade.get_forecast_topic_delivery_configs()

    # Decide whether each cadence needs to fire — guarded by checking whether
    # any topic in that cadence hasn't been delivered yet for this period.
    monthly_due = _period_due(configs, "monthly", now)
    quarterly_due = is_quarter_start and _period_due(configs, "quarterly", now)

    for cadence, due in (("monthly", monthly_due), ("quarterly", quarterly_due)):
        if not due:
            continue
        try:
            # scheduled=True: send the latest approved, unsent period (the
            # quarter that just ended), never the one that just began.
            result = await deliver_bundle(cadence, updates_only=True, scheduled=True)
            _status["last_delivery_results"] = (
                [{
                    "cadence": cadence,
                    "period_label": result.get("period_label"),
                    "topics": result.get("topics"),
                    "ok": result.get("ok"),
                    "at": now.isoformat(),
                }]
                + _status["last_delivery_results"][:9]
            )
            logger.info("Scheduled %s delivery: ok=%s topics=%s",
                        cadence, result.get("ok"), result.get("topics"))
        except Exception as e:
            logger.error("Scheduled %s delivery failed: %s", cadence, e, exc_info=True)


def _period_due(configs: list, cadence: str, now: datetime) -> bool:
    """True if ANY topic with the given cadence hasn't been delivered yet
    in the current month (monthly) or quarter (quarterly)."""
    selected = [c for c in configs if (c.get("cadence") or "").lower() == cadence]
    if not selected:
        return False
    for c in selected:
        last = c.get("last_delivered_at")
        if not last:
            return True
        last_dt = _ensure_aware(last)
        if last_dt is None:
            return True
        if cadence == "monthly":
            if (last_dt.year, last_dt.month) < (now.year, now.month):
                return True
        else:  # quarterly
            last_q = (last_dt.month - 1) // 3
            now_q = (now.month - 1) // 3
            if (last_dt.year, last_q) < (now.year, now_q):
                return True
    return False


async def _check_and_kick_off():
    """Start paired assessments for forecast runs that need one.

    Freshness is a property of a RUN, not of a topic. This used to compare the
    newest assessment for the *topic* against the threshold, so generating a new
    forecast for a topic assessed last week left that new run unassessed until
    the topic's 30-day clock expired — the tracker showed a fresh forecast with
    no evidence against it, and the report pipeline pinned a run nothing had
    scored. Each run now carries its own clock, and a run that has never been
    assessed is due immediately.

    At most one job per topic is started in a tick. For a Wiley bundle topic
    that job is for the run of record (the run of the topic's newest live
    row, as ``get_latest_forecast_assessment_by_topic`` returns it). A newer
    forecast run on that topic is refused here, in the tick, and no job is
    started for it: a job for it would only refuse, and while it ran it made
    the run of record's job refuse as TopicBusy, so the forecast of record
    went unassessed from the day a new forecast was generated.

    A bundle run is also due before its 30 days when the period's protocol
    window ends later than the window on its newest live row: the weekly
    evidence job has moved the window on, and the verdicts should follow.
    """
    from app.database import get_database_instance
    from app.services.background_task_manager import get_task_manager

    db = get_database_instance()

    # Enumerate (topic → most-recent run_id) for topics that have a deck overlay.
    topics_with_overlays = _load_overlay_topics()
    if not topics_with_overlays:
        logger.debug("No deck overlays found; nothing to schedule")
        return

    conn = db._temp_get_connection()
    try:
        # For each topic, pick the most-recent horizons run.
        most_recent_runs = conn.execute(
            text(
                "SELECT DISTINCT ON (topic) topic, id, created_at "
                "FROM future_horizons_runs "
                "WHERE topic = ANY(:topics) "
                "ORDER BY topic, created_at DESC"
            ),
            {"topics": list(topics_with_overlays)},
        ).fetchall()
    finally:
        try:
            conn.close()
        except Exception:
            pass

    bundles = _tick_bundle_index(db)

    # One candidate per topic: (topic, run_id, bundle or None, record row).
    candidates: list = []
    for r in most_recent_runs:
        topic, newest = r._mapping["topic"], r._mapping["id"]
        bundle = (bundles or {}).get(topic)
        if not bundle:
            candidates.append((topic, newest, None, None))
            continue
        record = _run_of_record(db, topic)
        rec_run = record.get("run_id")
        if rec_run and rec_run != newest:
            _refuse_new_forecast_in_tick(newest, topic, rec_run, bundle)
            candidates.append((topic, rec_run, bundle, record))
        else:
            candidates.append((topic, newest, bundle, record))

    # Freshness per RUN, not per topic, and only a COMPLETED live row
    # with its placebo partner (or a note that none was run) counts. A failed row, or a live row whose
    # placebo then failed, must not look like the run has been scored, or
    # it would sit uncorrected for the whole staleness period.
    run_ids = list(dict.fromkeys(rid for _, rid, _, _ in candidates))
    last_by_run: dict = {}
    paired_by_run: dict = {}
    if run_ids:
        conn = db._temp_get_connection()
        try:
            last_assessments = conn.execute(
                text(
                    "SELECT DISTINCT ON (a.run_id) a.run_id, a.assessed_at AS last, "
                    "(EXISTS (SELECT 1 FROM forecast_assessments p "
                    "         WHERE p.run_id = a.run_id AND p.mode='placebo' "
                    "           AND p.status='completed' AND p.assessed_at >= a.assessed_at) "
                    " OR a.summary->'baseline_correction' IS NOT NULL "
                    # Rows saved by _save_assessment hold the summary as a
                    # JSON string, where ->'key' finds nothing; a text match
                    # works on both shapes and cannot fail on a bad cast.
                    " OR strpos(a.summary::text, 'placebo_skipped') > 0) AS paired "
                    "FROM forecast_assessments a "
                    "WHERE a.run_id = ANY(:run_ids) AND a.mode='live' AND a.status='completed' "
                    "ORDER BY a.run_id, a.assessed_at DESC"
                ),
                {"run_ids": run_ids},
            ).fetchall()
        finally:
            try:
                conn.close()
            except Exception:
                pass
        last_by_run = {r._mapping["run_id"]: r._mapping["last"] for r in last_assessments}
        paired_by_run = {r._mapping["run_id"]: bool(r._mapping.get("paired"))
                         for r in last_assessments}

    staleness_threshold = datetime.now(timezone.utc) - timedelta(days=STALENESS_DAYS)
    tm = get_task_manager()

    for topic, run_id, bundle, record in candidates:
        last = last_by_run.get(run_id)
        moved = None
        unpaired = False
        if last:
            aware = _ensure_aware(last)
            # An unparseable timestamp must not decide scheduling either way;
            # treat it as unknown and let the run be assessed.
            if aware is not None and aware > staleness_threshold:
                if bundle and record and record.get("run_id") == run_id:
                    moved = protocol_window_moved(record, bundle)
                if paired_by_run.get(run_id):
                    _UNPAIRED_STREAK.pop(run_id, None)
                    if not moved:
                        continue
                if moved:
                    logger.info(
                        "Run %s (topic %r): the protocol window now ends %s, after the %s "
                        "its newest live row read; re-assessing before the %d-day mark",
                        run_id, topic, moved[1], moved[0], STALENESS_DAYS)
                else:
                    unpaired = True
            else:
                # Due by age: a fresh start for the unpaired count.
                _UNPAIRED_STREAK.pop(run_id, None)

        # Repeated ticks must not stack jobs on the same run. The paired job
        # takes ~15 minutes and the loop wakes every 6 hours, but a hung or
        # slow run would otherwise be launched again on every tick, unbounded.
        if _is_job_active(tm, run_id):
            logger.info(
                "Scheduled assessment already active for run %s (topic %r) — skipping",
                run_id, topic,
            )
            continue
        # Nor two scheduled jobs on one topic: the second would refuse as
        # TopicBusy while the first runs.
        other = _active_run_for_topic(tm, topic, run_id)
        if other:
            logger.info(
                "Scheduled assessment for run %s already active on topic %r — skipping run %s",
                other, topic, run_id,
            )
            continue
        # Counted only when a job would really start.
        if unpaired:
            if not _unpaired_retry_allowed(run_id, topic, last):
                continue
            logger.warning(
                "Run %s (topic %r) has a live row from %s with no placebo partner; "
                "rescheduling the pair (attempt %d of %d)", run_id, topic, last,
                _UNPAIRED_STREAK.get(run_id, 0), REFUSAL_ESCALATE_AFTER)

        logger.info(
            "Kicking off scheduled paired assessment for topic '%s' (run_id=%s, last=%s)",
            topic, run_id, last or "never",
        )

        # Use the same job pattern the route uses, but call directly so we can
        # await the structure without going through HTTP.
        task_id = tm.create_task(
            name=f"forecast_paired_scheduled:{run_id}",
            total_items=100,
            metadata={"run_id": run_id, "topic": topic, "scheduled": True,
                      "full_window": True},
        )

        _ACTIVE_RUN_JOBS[run_id] = task_id
        _ACTIVE_RUN_TOPICS[run_id] = topic
        _ACTIVE_TASK_HANDLES[run_id] = asyncio.create_task(
            tm.run_task(task_id, _build_paired_job(run_id, topic))
        )
        _status["last_kicked_off"] = (
            [{"topic": topic, "run_id": run_id, "at": datetime.now(timezone.utc).isoformat()}]
            + _status["last_kicked_off"][:9]
        )


def _unpaired_retry_allowed(run_id: str, topic: str, last) -> bool:
    """Count one more reschedule of an unpaired live row. Past
    REFUSAL_ESCALATE_AFTER in a row, say so in ``last_error`` and leave the
    run until its staleness mark."""
    tries = _UNPAIRED_STREAK.get(run_id, 0)
    if tries >= REFUSAL_ESCALATE_AFTER:
        msg = (f"scheduled assessment of {topic!r} (run {run_id}): the live row from {last} still has "
               f"no placebo partner after {tries} rescheduled pair(s); not rescheduled again until "
               f"the {STALENESS_DAYS}-day mark. Check why the placebo half fails")
        logger.error(msg)
        _status["last_error"] = msg
        return False
    _UNPAIRED_STREAK[run_id] = tries + 1
    return True


def _tick_bundle_index(db) -> dict | None:
    """The bundle index for one tick; None when it can't be read. With None
    each topic's newest run is scheduled and its job stops on the same
    error, so the failure shows in the job results."""
    try:
        return wiley_bundle_index(db)
    except Exception as e:  # noqa: BLE001
        msg = f"forecast tracker: Wiley bundle index unreadable this tick: {e}"
        logger.error(msg)
        _status["last_error"] = msg
        return None


def _run_of_record(db, topic: str) -> dict:
    """The topic's newest live row, read the same way the job reads it."""
    try:
        return db.facade.get_latest_forecast_assessment_by_topic(topic) or {}
    except Exception as e:  # noqa: BLE001
        logger.warning("run of record unreadable for %r: %s", topic, e)
        return {}


def _active_run_for_topic(tm, topic: str, run_id: str) -> str | None:
    """Another run with a scheduled job still active on this topic."""
    for other, t in list(_ACTIVE_RUN_TOPICS.items()):
        if other == run_id or t != topic:
            continue
        if _is_job_active(tm, other):
            return other
        _ACTIVE_RUN_TOPICS.pop(other, None)
    return None


#: Where a newer forecast on a bundle topic is adopted. Named in every
#: refusal so the log says what to run.
ADOPT_PATH = ("the next period's bundle build adopts it (adopt_new_forecasts_for_build), or run "
              "scripts/wiley_recover_and_assess.py assess --adopt-new-forecast --cadence C --period P "
              "--topics T --apply")


def _refuse_new_forecast_in_tick(new_run: str, topic: str, rec_run: str, bundle: dict) -> None:
    """Record the refusal of a newer forecast run on a bundle topic without
    starting a job for it. Logged at ERROR every tick until the new forecast
    is adopted; the message names the adoption path (ADOPT_PATH)."""
    reason = (
        f"NewForecastNeedsDecision: run {new_run} is newer than the bundle's run of record "
        f"{rec_run} for {topic!r} ({bundle['cadence']} {bundle['period_label']}). Scoring it "
        "on this period would use the old forecast's protocols and narrative, so it waits for "
        f"adoption: {ADOPT_PATH}. Until then the monitor assesses the run of record {rec_run}")
    now = datetime.now(timezone.utc).isoformat()
    result = {"topic": topic, "run_id": new_run, "started_at": now, "scheduled": True,
              "path": "wiley_pair", "cadence": bundle["cadence"],
              "period_label": bundle["period_label"], "outcome": "refused",
              "reason": reason, "rows_written": 0, "refused_in_tick": True,
              "run_of_record": rec_run, "seconds": 0.0, "cost_usd": 0.0}
    logger.warning("Scheduled assessment of %r (run %s) refused, nothing written: %s",
                   topic, new_run, reason)
    _escalate(new_run, topic, result, now_error=True)
    _record(dict(result))


# ── Adopting a new forecast on a bundle topic ────────────────────────────

class AdoptionRefused(RuntimeError):
    """The new forecast cannot be adopted for this period (see the message)."""


def _run_created(db, run_id: str):
    try:
        return (db.facade.get_future_horizons_analysis(run_id) or {}).get("created_at")
    except Exception as e:  # noqa: BLE001
        logger.warning("forecast run %s unreadable: %s", run_id, e)
        return None


def newer_forecast_run(db, topic: str, record: dict | None = None) -> str | None:
    """The topic's newest horizons run when it is newer than the run of
    record (the run of the topic's newest live row); None otherwise."""
    record = record if record is not None else _run_of_record(db, topic)
    conn = db._temp_get_connection()
    try:
        row = conn.execute(text(
            "SELECT id, created_at FROM future_horizons_runs WHERE topic = :t "
            "ORDER BY created_at DESC LIMIT 1"), {"t": topic}).fetchone()
    finally:
        try:
            conn.close()
        except Exception:
            pass
    if not row:
        return None
    newest, created = row[0], row[1]
    rec_run = (record or {}).get("run_id")
    if not rec_run or newest == rec_run:
        return None
    rec_created = _ensure_aware(_run_created(db, rec_run))
    if rec_created is not None and _ensure_aware(created) is not None and _ensure_aware(created) <= rec_created:
        return None
    return newest


def adoption_plan(db, topic: str, run_id: str, *, cadence: str, period_label: str,
                  today: date | None = None) -> dict:
    """What adopting ``run_id`` for this period would read, without scoring.

    The period's evidence protocols for the topic decide it:
    * none yet: the new forecast is assessed from its own date to today with
      no protocols; the period's protocols are then built from that row
      (protocols are always written from the topic's newest live row);
    * built for the new forecast (their forecast_date is its date): the
      protocol window and protocols are used;
    * built for another forecast: refused. That period was built on the old
      forecast, and a forecast is never swapped mid-period.
    Raises AdoptionRefused."""
    from app.services import forecast_assessment_service as fas
    from app.services.wiley_evidence_window import parse_day
    record = _run_of_record(db, topic)
    if not record.get("run_id"):
        raise AdoptionRefused(f"{topic!r} has no live assessment; there is nothing to supersede")
    if record["run_id"] == run_id:
        raise AdoptionRefused(f"run {run_id} is already the run of record for {topic!r}")
    run = db.facade.get_future_horizons_analysis(run_id) or {}
    if not run:
        raise AdoptionRefused(f"no forecast run {run_id}")
    if run.get("topic") and run["topic"] != topic:
        raise AdoptionRefused(f"run {run_id} is a forecast of {run['topic']!r}, not {topic!r}")
    rec_created = _ensure_aware(_run_created(db, record["run_id"]))
    new_created = _ensure_aware(run.get("created_at"))
    if new_created is None:
        raise AdoptionRefused(f"forecast date of run {run_id} unreadable")
    if rec_created is not None and new_created <= rec_created:
        raise AdoptionRefused(f"run {run_id} is not newer than the run of record {record['run_id']}")
    forecast_day = parse_day(run.get("created_at"))
    display = None
    try:
        display = (fas._load_deck_overlay(topic) or {}).get("display_name")
    except Exception:  # noqa: BLE001
        pass
    protocols = fas._wiley_protocols_for([topic, display], cadence, period_label) or None
    plan = {"topic": topic, "run_id": run_id, "cadence": cadence, "period_label": period_label,
            "superseded_assessment_id": record.get("id"), "superseded_run_id": record["run_id"],
            "forecast_date": forecast_day.isoformat() if forecast_day else None}
    if protocols:
        dates = sorted({str(parse_day((p or {}).get("forecast_date")) or "unknown")
                        for p in protocols.values()})
        if dates != [str(forecast_day)]:
            raise AdoptionRefused(
                f"the {cadence} {period_label} evidence protocols for {topic!r} were built for the "
                f"forecast of {', '.join(dates)}, not run {run_id} of {forecast_day}; that period "
                "stays on the run of record. A new forecast is adopted when the next period is "
                "built, before its protocols exist")
        start, as_of = fas.protocol_window(protocols)
        plan.update(window=(start, as_of), protocols=protocols, protocols_used=True,
                    window_source="evidence protocols built for this forecast")
    else:
        end = today or datetime.now(timezone.utc).date()
        start, as_of = full_window_bounds(run.get("created_at"), end)
        plan.update(window=(start, as_of), protocols=None, protocols_used=False,
                    window_source=(f"forecast date to today: no {cadence} {period_label} protocols "
                                   "yet; they are built from this row"))
    return plan


async def adopt_new_forecast(topic: str, run_id: str | None = None, *, cadence: str,
                             period_label: str, adopted_by: str, progress_callback=None,
                             take_lock: bool = True) -> dict:
    """Make ``run_id`` (default: the topic's newest run, when newer than the
    run of record) the forecast of record for a bundle topic.

    Writes one full-window live row for the new run, with no carry-over from
    the old forecast (its narrative, locks and synthesis belong to the old
    scenarios). The summary records what it superseded under
    ``adopted_forecast``, and ``placebo_skipped`` so the monitor counts it as
    fresh. Returns {"status": "current"} when there is nothing to adopt.
    Raises AdoptionRefused, TopicBusy or the service's own errors."""
    from app.database import get_database_instance
    from app.services import forecast_assessment_service as fas
    db = get_database_instance()
    if run_id is None:
        run_id = newer_forecast_run(db, topic)
        if not run_id:
            return {"topic": topic, "status": "current",
                    "run_id": _run_of_record(db, topic).get("run_id")}
    plan = adoption_plan(db, topic, run_id, cadence=cadence, period_label=period_label)
    lock = _TopicLock(topic) if take_lock else None
    if lock is not None:
        busy = _busy_task_for(topic, f"forecast_adopt:{run_id}")
        if busy:
            raise TopicBusy(f"{busy} is running for {topic!r}")
        if not lock.acquire():
            raise TopicBusy(f"another process holds the assessment lock for {topic!r}")
    try:
        start, as_of = plan["window"]
        adopted = {"superseded_assessment_id": plan["superseded_assessment_id"],
                   "superseded_run_id": plan["superseded_run_id"], "adopted_by": adopted_by,
                   "adopted_at": datetime.now(timezone.utc).isoformat(),
                   "cadence": cadence, "period_label": period_label,
                   "protocols_used": plan["protocols_used"], "window_source": plan["window_source"]}
        live = await fas.assess_run(
            run_id, mode="live", full_window=True, window=(start, as_of),
            protocols=plan["protocols"], carry_over=None, cadence=cadence, period_label=period_label,
            require_protocols=plan["protocols_used"], progress_callback=progress_callback,
            summary_extra={"adopted_forecast": adopted,
                           "placebo_skipped": getattr(fas, "PLACEBO_SKIPPED_REASON", "placebo not run")})
    finally:
        if lock is not None:
            lock.release()
    now_rec = _run_of_record(db, topic)
    if now_rec.get("run_id") != run_id:
        raise RuntimeError(f"adoption of run {run_id} for {topic!r} wrote row {(live or {}).get('id')}, "
                           f"but the topic's newest live row is still run {now_rec.get('run_id')}")
    _REFUSAL_STREAK.pop(run_id, None)
    _UNPAIRED_STREAK.pop(run_id, None)
    logger.info("Adopted forecast run %s for %r (%s %s), superseding run %s (assessment %s)",
                run_id, topic, cadence, period_label, plan["superseded_run_id"],
                plan["superseded_assessment_id"])
    return {"topic": topic, "status": "adopted", "run_id": run_id, "live_id": (live or {}).get("id"),
            "window": {"start": start.isoformat(), "as_of": as_of.isoformat()},
            **{k: plan[k] for k in ("superseded_assessment_id", "superseded_run_id",
                                    "protocols_used", "window_source")}}


def adopt_in_build_enabled() -> bool:
    """On by default; WILEY_ADOPT_NEW_FORECAST_IN_BUILD=0 turns it off."""
    return (os.getenv("WILEY_ADOPT_NEW_FORECAST_IN_BUILD", "1") or "1").strip().lower() not in (
        "0", "false", "no", "off")


async def adopt_new_forecasts_for_build(cadence: str, period_label: str, topics: list,
                                        progress_callback=None) -> dict:
    """Run at the start of a Wiley bundle build, before its items are read.

    For each topic with a newer forecast than its run of record, adopt it for
    this period (``adopt_new_forecast``). Returns {"adopted": [...],
    "kept": ["topic: why"], "failed": ["topic: error"]}. A topic whose
    period protocols were built for the old forecast is kept on it (that is
    a period already under way). A failed adoption is reported, and the
    caller stops the build: building on the old forecast would write this
    period's protocols for it."""
    from app.database import get_database_instance
    out: dict = {"adopted": [], "kept": [], "failed": []}
    if cadence not in BUNDLE_CADENCES or not adopt_in_build_enabled():
        return out
    db = get_database_instance()
    for topic in topics or []:
        try:
            run_id = newer_forecast_run(db, topic)
        except Exception as e:  # noqa: BLE001
            out["failed"].append(f"{topic}: the newest forecast run could not be read: {e}"[:400])
            continue
        if not run_id:
            continue
        try:
            res = await adopt_new_forecast(topic, run_id, cadence=cadence, period_label=period_label,
                                           adopted_by=f"build:{cadence} {period_label}",
                                           progress_callback=progress_callback)
            out["adopted"].append(res)
        except AdoptionRefused as e:
            out["kept"].append(f"{topic}: {e}"[:400])
        except Exception as e:  # noqa: BLE001
            out["failed"].append(f"{topic}: adopting run {run_id} failed: {type(e).__name__}: {e}"[:400])
    return out


def protocol_window_moved(record: dict, bundle: dict) -> tuple | None:
    """(row as_of, protocol as_of) when the period's protocol window ends
    after the window the record row read; None otherwise or when unknown."""
    try:
        from app.services.wiley_evidence_window import parse_day
        from app.services.wiley_evidence_search import latest_protocols
        from app.services.forecast_assessment_service import protocol_window
    except Exception:  # noqa: BLE001
        return None
    summary = _loads((record or {}).get("summary")) or {}
    row_as_of = parse_day(((summary.get("window") if isinstance(summary, dict) else None)
                           or {}).get("as_of"))
    if row_as_of is None:
        return None
    try:
        protos = latest_protocols(bundle["cadence"], bundle["period_label"]) or {}
        mine = protos.get(bundle.get("bundle_topic")) or protos.get(record.get("topic")) or {}
        win = protocol_window(mine)
    except Exception as e:  # noqa: BLE001
        logger.warning("protocol window unreadable for %r: %s", bundle.get("bundle_topic"), e)
        return None
    if not win or win[1] <= row_as_of:
        return None
    return row_as_of, win[1]


def _build_paired_job(run_id: str, topic: str):
    """Closure binding the run_id so the same monitor loop can fan out
    multiple jobs at once without race conditions.

    Clears this run's in-progress marker on the way out, however the job ends,
    so a failure cannot wedge the run out of scheduling forever.
    """

    async def _job(progress_callback=None):
        try:
            return await run_scheduled_assessment(run_id, topic, progress_callback)
        finally:
            _ACTIVE_RUN_JOBS.pop(run_id, None)
            _ACTIVE_TASK_HANDLES.pop(run_id, None)
            _ACTIVE_RUN_TOPICS.pop(run_id, None)

    return _job


# ── Full-window scheduled assessment ─────────────────────────────────────

def _refusal_types() -> tuple:
    """Assessment errors that mean "declined on purpose". Some are raised
    after the live row is saved (DeckScenarioMismatch), so the caller checks
    what was written.

    They come from Builder 4's service; a missing one is simply not caught."""
    names = ("FullWindowAssessed", "EmptyAssessmentWindow", "WindowMismatch",
             "MissingEvidenceProtocol", "DeckScenarioMismatch")
    own = (NeedsWileyPair, NewForecastNeedsDecision, TopicBusy, TopicLockUnavailable)
    try:
        import app.services.forecast_assessment_service as fas
    except Exception:  # noqa: BLE001
        return own
    return own + tuple(getattr(fas, n) for n in names
                       if isinstance(getattr(fas, n, None), type))


class NeedsWileyPair(RuntimeError):
    """The topic's newest live row was built against evidence protocols, but
    the topic is in no active Wiley bundle. A run without the protocols
    would replace that row with one on a different window, so none is made."""


class NewForecastNeedsDecision(RuntimeError):
    """A newer forecast run exists for a Wiley bundle topic.

    ``assess_pair_for_wiley`` would take the deck names, narrative and locks
    from the old forecast's row and the window start from protocols built for
    the old forecast. Either the names differ and every tick stops, or the new
    forecast is scored from the old forecast's date with its narrative. A
    person decides when the new forecast replaces the old one (new protocols,
    no carry-over). The tick does not start a job for such a run; this is
    the job's own check in case the run of record changed in between."""


class TopicBusy(RuntimeError):
    """Another job is writing assessment rows for this topic right now."""


class TopicLockUnavailable(RuntimeError):
    """The topic's advisory lock could not be read, so we can't tell whether
    another process is writing a pair. The run is refused, not run unlocked."""


class BundleIndexUnavailable(RuntimeError):
    """The active Wiley periods could not be read. Guessing would send a
    bundle topic down the plain path, so the run stops."""


def _active_bundle_periods(db) -> list | None:
    """The tracker's active periods: the newest saved bundle of each
    BUNDLE_CADENCES cadence, archived topics left out.

    The same newest-bundle rule as the weekly evidence job
    (``wiley_evidence_monitor.active_periods``), but its own read: that job
    keeps only periods with evidence protocols and only its configured
    cadences (quarterly by default). Reusing it emptied the index on a site
    without the protocols table and never indexed a monthly bundle, so
    bundle topics went down the plain path. None when that code can't be
    imported. A failed read raises BundleIndexUnavailable."""
    try:
        from app.tasks.wiley_evidence_monitor import active_periods, _archived_check
    except Exception as e:  # noqa: BLE001
        logger.warning("evidence monitor periods unavailable (%s); using calendar periods", e)
        return None
    try:
        rows = db.facade._fetchall_with_rollback(
            text("SELECT cadence, period_label, topics, created_at FROM forecast_bundle_synthesis "
                 "WHERE cadence = ANY(:c)"), {"c": list(BUNDLE_CADENCES)}, mappings=True)
        periods = active_periods([dict(r) for r in rows or []], _archived_check(db.facade),
                                 wanted_cadences=list(BUNDLE_CADENCES))
    except Exception as e:  # noqa: BLE001
        raise BundleIndexUnavailable(f"active Wiley periods unreadable: {e}") from e
    return [{"cadence": p["cadence"], "period_label": p["period_label"],
             "topics": list(p.get("topics") or [])} for p in periods or []]


def _calendar_periods(db, now: datetime) -> list:
    """Fallback: the calendar period of each cadence and its saved bundle."""
    try:
        from app.services.wiley_delivery_service import _period_label
    except Exception as e:  # noqa: BLE001
        logger.warning("Wiley period labels unavailable (%s); no topic treated as bundled", e)
        return []
    out = []
    for cadence in BUNDLE_CADENCES:
        period = _period_label(cadence, now)
        names: list = []
        try:
            synth = db.facade.get_forecast_bundle_synthesis(cadence, period) or {}
            names = [t.get("topic") if isinstance(t, dict) else t for t in (synth.get("topics") or [])]
        except Exception as e:  # noqa: BLE001
            logger.warning("bundle read failed for %s %s: %s", cadence, period, e)
        out.append({"cadence": cadence, "period_label": period, "topics": names})
    return out


def wiley_bundle_index(db, now: datetime | None = None, periods: list | None = None) -> dict:
    """{assessment topic: {cadence, period_label, bundle_topic}} for the
    active period of each bundle cadence.

    The active period is the newest saved bundle of the cadence, as the
    weekly evidence job (``wiley_evidence_monitor.load_active_periods``)
    sees it. A forecast is tracked until the next one replaces it, so the
    Q4 bundle stays active after 1 Jan until a Q1 bundle is saved. Only when
    that module can't be imported does this fall back to calendar periods.

    A topic is in a bundle when the bundle lists it or the period has
    evidence protocols for it. Protocols are not needed for membership. The bundle names some topics by their overlay
    display name, so each is mapped back to the topic its assessments are
    filed under.
    """
    now = now or datetime.now(timezone.utc)
    if periods is None:
        periods = _active_bundle_periods(db)
    if periods is None:
        periods = _calendar_periods(db, now)
    order = {c: i for i, c in enumerate(BUNDLE_CADENCES)}
    periods = sorted((p for p in periods if p.get("cadence") in order),
                     key=lambda p: order[p["cadence"]])
    try:
        from app.services.wiley_bundle_supervisor import latest_assessment_for_bundle_topic
    except Exception:  # noqa: BLE001
        latest_assessment_for_bundle_topic = None
    try:
        from app.services.wiley_evidence_search import latest_protocols
    except Exception:  # noqa: BLE001
        latest_protocols = None

    index: dict = {}
    for p in periods:
        cadence, period = p["cadence"], p["period_label"]
        names: list = [t.get("topic") if isinstance(t, dict) else t for t in (p.get("topics") or [])]
        if latest_protocols is not None:
            try:
                names += list((latest_protocols(cadence, period) or {}).keys())
            except Exception as e:  # noqa: BLE001
                logger.warning("protocol read failed for %s %s: %s", cadence, period, e)
        for name in dict.fromkeys(n for n in names if n):
            topic = name
            if latest_assessment_for_bundle_topic is not None:
                try:
                    topic = (latest_assessment_for_bundle_topic(db, name) or {}).get("topic") or name
                except Exception:  # noqa: BLE001
                    topic = name
            index.setdefault(topic, {"cadence": cadence, "period_label": period, "bundle_topic": name})
    return index


def _loads(v):
    for _ in range(3):
        if not isinstance(v, str):
            break
        try:
            v = json.loads(v)
        except Exception:
            break
    return v


def built_with_protocols(row: dict) -> bool:
    """True when a stored live row was assessed against evidence protocols
    (the Wiley pair). Only the pair may replace such a row."""
    summary = _loads((row or {}).get("summary")) or {}
    if not isinstance(summary, dict) or not summary.get("full_window"):
        return False
    return bool(summary.get("protocols_used"))


def full_window_bounds(forecast_created_at, today: date | None = None) -> tuple:
    """(forecast day, today), both inclusive, read with the shared window
    module so the day matches every other Wiley stage."""
    from app.services.wiley_evidence_window import parse_day
    start = parse_day(forecast_created_at)
    end = today or datetime.now(timezone.utc).date()
    if start is None:
        raise ValueError(f"forecast date unreadable: {forecast_created_at!r}")
    if start > end:
        raise ValueError(f"forecast date {start} is after today {end}")
    return start, end


async def _plain_full_window_pair(run_id: str, topic: str, window: tuple, progress_callback):
    """Live and placebo full-window runs for a topic outside any Wiley
    bundle, at equal pool size, with the figures-only baseline correction."""
    from app.services.forecast_assessment_service import assess_run, apply_baseline_correction

    def _cb_for(lo, hi):
        def _emit(pct, msg):
            if progress_callback:
                progress_callback(lo + int((hi - lo) * pct / 100), msg)
        return _emit

    live = await assess_run(run_id, mode="live", full_window=True, window=window,
                            progress_callback=_cb_for(0, 48))
    summary = _loads((live or {}).get("summary")) or {}
    below = int((summary.get("articles_recovered_below_rule") if isinstance(summary, dict) else 0) or 0)
    live_n = int((live or {}).get("evidence_count") or 0) - below
    placebo = await assess_run(run_id, mode="placebo", full_window=True, window=window,
                               pool_size_target=live_n, progress_callback=_cb_for(48, 96))
    placebo_n = int((placebo or {}).get("evidence_count") or 0)
    p_summary = _loads((placebo or {}).get("summary")) or {}
    p_info = (p_summary.get("placebo") if isinstance(p_summary, dict) else None) or {}
    pair = {"live_n": live_n, "placebo_n": placebo_n, "equal_size": live_n == placebo_n,
            "window": {"start": window[0].isoformat(), "as_of": window[1].isoformat()},
            "window_source": "forecast date to today (scheduled tracker)",
            "placebo_window": p_info.get("window"), "placebo_rule": p_info.get("rule")}
    correction = apply_baseline_correction(
        live_assessment_id=(live or {}).get("id"),
        placebo_assessment_id=(placebo or {}).get("id"), pair=pair)
    return {"live_id": (live or {}).get("id"), "placebo_id": (placebo or {}).get("id"),
            "baseline_correction": (correction or {}).get("status") if correction else None,
            **pair}


async def _wiley_pair(run_id: str, topic: str, bundle: dict, progress_callback):
    """The bundle's own pair. The window comes from the period's evidence
    protocols, the one extraction and the directed search read.
    ``assess_pair_for_wiley`` refuses any other window (WindowMismatch), so
    passing (forecast date, today) would stop every run once the protocols
    froze an earlier as-of. The caller records how far that window ends
    before today (``window_lag_days``).

    ``run_id`` is the run the monitor picked. The pair refuses it unless it
    is the run of the topic's newest live row, the same check as
    ``NewForecastNeedsDecision`` above, made again where the row is read."""
    from app.services.forecast_assessment_service import assess_pair_for_wiley
    return await assess_pair_for_wiley(
        topic, None, cadence=bundle["cadence"], period_label=bundle["period_label"],
        run_id=run_id, progress_callback=progress_callback)


def _llm_cost_since(started_at: datetime, ended_at: datetime) -> float | None:
    """USD the assessment service spent between two instants, from the LLM
    ledger. Attributed by call site and time, so a manual assessment running
    at the same moment would be counted too."""
    try:
        from app.database import get_database_instance
        conn = get_database_instance()._temp_get_connection()
    except Exception as e:  # noqa: BLE001
        logger.warning("cost lookup unavailable: %s", e)
        return None
    try:
        row = conn.execute(text(
            "SELECT COALESCE(SUM(cost_usd), 0) FROM llm_usage_log "
            "WHERE created_at >= :a AND created_at <= :b "
            "AND use_case LIKE 'services.forecast_assessment_service:%'"),
            {"a": started_at, "b": ended_at + timedelta(seconds=COST_FLUSH_WAIT_SEC)}).fetchone()
        return round(float(row[0] or 0), 4) if row else 0.0
    except Exception as e:  # noqa: BLE001
        logger.warning("cost lookup failed: %s", e)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def _evidence_monitor_on() -> bool:
    """The same rule as wiley_evidence_monitor: on unless the env turns it off."""
    return (os.getenv("WILEY_EVIDENCE_MONITOR_ENABLED", "") or "").strip().lower() not in (
        "0", "false", "no", "off")


def _record(result: dict) -> None:
    _status["last_results"] = [result] + _status["last_results"][:19]


def window_lag_days(window, today: date | None = None) -> int | None:
    """Days between the window's end and today; None when unreadable."""
    try:
        from app.services.wiley_evidence_window import parse_day
        as_of = parse_day((window or {}).get("as_of"))
    except Exception:  # noqa: BLE001
        return None
    if as_of is None:
        return None
    return ((today or datetime.now(timezone.utc).date()) - as_of).days


def _rows_written_since(run_id: str, since: datetime) -> int | None:
    """Assessment rows saved for the run since ``since``; None if unknown."""
    try:
        from app.database import get_database_instance
        conn = get_database_instance()._temp_get_connection()
    except Exception as e:  # noqa: BLE001
        logger.warning("row check unavailable: %s", e)
        return None
    try:
        row = conn.execute(text(
            "SELECT COUNT(*) FROM forecast_assessments "
            "WHERE run_id = :r AND assessed_at >= :s"), {"r": run_id, "s": since}).fetchone()
        return int(row[0] or 0) if row else 0
    except Exception as e:  # noqa: BLE001
        logger.warning("row check failed: %s", e)
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def topic_lock_key(topic: str) -> int:
    """Postgres advisory-lock key for one topic's assessment pair. Any job
    that writes a pair for the topic can take the same key."""
    import hashlib
    digest = hashlib.sha1(f"forecast_pair:{topic}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


def _busy_task_for(topic: str, own_name: str) -> str | None:
    """Name of a running in-process job that writes assessment rows for
    the topic, other than this one."""
    try:
        from app.services.background_task_manager import get_task_manager
        tasks = get_task_manager().list_tasks()
    except Exception as e:  # noqa: BLE001
        logger.warning("task list unavailable: %s", e)
        return None
    for t in tasks or []:
        name = str(t.get("name") or "")
        if name == own_name or (t.get("status") or "") != "running":
            continue
        if not name.startswith(PAIR_TASK_PREFIXES):
            continue
        if ((t.get("metadata") or {}).get("topic")) == topic:
            return name
    return None


class _TopicLock:
    """Holds a session advisory lock on the topic for the length of a pair.

    The lock is committed straight away: this database ends sessions idle in
    a transaction after one minute, which would drop the lock. It is freed
    in ``release`` and, if the process dies, when the connection closes.
    If unlocking fails, the connection is dropped from the pool
    (``invalidate``), which frees the lock, rather than returned still
    holding it. scripts/wiley_recover_and_assess.py takes it too; the manual
    route does not yet, so it is caught by the task check instead
    (in-process only).

    The connection is its own, on the direct Postgres port
    (``advisory_lock_url``, no pool), as PeriodLock does: through
    transaction-mode pgbouncer the lock and the unlock can land on
    different server sessions, and the lock then never goes."""

    def __init__(self, topic: str):
        self.key = topic_lock_key(topic)
        self.conn = None
        self._engine = None

    def _connect(self):
        from sqlalchemy import create_engine
        from sqlalchemy.pool import NullPool
        from app.services.wiley_condition_collection import advisory_lock_url
        self._engine = create_engine(advisory_lock_url(), poolclass=NullPool)
        return self._engine.connect()

    def acquire(self) -> bool:
        try:
            self.conn = self._connect()
            got = bool(self.conn.execute(text("SELECT pg_try_advisory_lock(:k)"),
                                         {"k": self.key}).scalar())
            self.conn.commit()
        except Exception as e:  # noqa: BLE001
            self.release(unlock=False, drop=True)
            raise TopicLockUnavailable(f"assessment lock unreadable: {e}") from e
        if not got:
            self.release(unlock=False)
        return got

    def release(self, unlock: bool = True, drop: bool = False) -> None:
        if self.conn is None:
            if self._engine is not None:
                self._engine.dispose()
                self._engine = None
            return
        try:
            if unlock:
                self.conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": self.key})
                self.conn.commit()
        except Exception as e:  # noqa: BLE001
            logger.error("topic unlock failed, closing the session to free it: %s", e)
            drop = True
        finally:
            conn, self.conn = self.conn, None
            try:
                if drop and hasattr(conn, "invalidate"):
                    conn.invalidate()
                conn.close()
            except Exception:
                pass
            if self._engine is not None:
                try:
                    self._engine.dispose()
                except Exception:
                    pass
                self._engine = None


def _escalate(run_id: str, topic: str, result: dict, now_error: bool) -> None:
    """Count refusals in a row; at the threshold (or at once when
    ``now_error``) log at ERROR and put it in ``last_error``."""
    streak = _REFUSAL_STREAK.get(run_id, 0) + 1
    _REFUSAL_STREAK[run_id] = streak
    result["refusals_in_a_row"] = streak
    if now_error or streak >= REFUSAL_ESCALATE_AFTER:
        msg = (f"scheduled assessment of {topic!r} (run {run_id}) refused {streak} time(s) "
               f"in a row: {result.get('reason')}")
        logger.error(msg)
        _status["last_error"] = msg


async def run_scheduled_assessment(run_id: str, topic: str, progress_callback=None) -> dict:
    """One scheduled full-window assessment pair for a run.

    Bundle topics use ``assess_pair_for_wiley`` on the protocol window;
    others a plain full-window pair from the forecast date to today. Nothing
    here samples. A refusal (the service or this monitor declined, on
    purpose) is returned, not raised, and says whether any row was written.
    Cost, run time and the window's lag behind today are logged and kept in
    the monitor status.
    """
    from app.database import get_database_instance
    db = get_database_instance()
    started_at = datetime.now(timezone.utc)
    t0 = time.monotonic()
    result: dict = {"topic": topic, "run_id": run_id, "started_at": started_at.isoformat()}
    refusals = _refusal_types()
    lock = _TopicLock(topic)
    try:
        bundle = wiley_bundle_index(db).get(topic)
        prev = db.facade.get_latest_forecast_assessment_by_topic(topic) or {}
        if bundle:
            result.update(path="wiley_pair", cadence=bundle["cadence"],
                          period_label=bundle["period_label"])
            if prev.get("run_id") and prev["run_id"] != run_id:
                raise NewForecastNeedsDecision(
                    f"run {run_id} is newer than the bundle's run of record {prev['run_id']} "
                    f"for {topic!r} ({bundle['cadence']} {bundle['period_label']}); the pair "
                    "would score it from the old forecast's protocols and carry the old "
                    f"narrative over. It waits for adoption: {ADOPT_PATH}")
        else:
            if built_with_protocols(prev):
                raise NeedsWileyPair(
                    f"newest live row {prev.get('id')} for {topic!r} was assessed against "
                    "evidence protocols, and the topic is in no active Wiley bundle")
            result.update(path="full_window")

        busy = _busy_task_for(topic, f"forecast_paired_scheduled:{run_id}")
        if busy:
            raise TopicBusy(f"{busy} is running for {topic!r}")
        if not lock.acquire():
            raise TopicBusy(f"another process holds the assessment lock for {topic!r}")

        if bundle:
            out = await _wiley_pair(run_id, topic, bundle, progress_callback)
        else:
            run = db.facade.get_future_horizons_analysis(run_id) or {}
            window = full_window_bounds(run.get("created_at"))
            out = await _plain_full_window_pair(run_id, topic, window, progress_callback)
        result.update(outcome="completed", window=(out or {}).get("window"),
                      live_id=(out or {}).get("live_id"), placebo_id=(out or {}).get("placebo_id"),
                      live_n=(out or {}).get("live_n"), placebo_n=(out or {}).get("placebo_n"))
        lag = window_lag_days(result["window"])
        result["window_lag_days"] = lag
        result["window_stale"] = lag is not None and lag > WINDOW_LAG_TOLERANCE_DAYS
        if result["window_stale"]:
            msg = (f"scheduled assessment of {topic!r} (run {run_id}) read a window ending "
                   f"{result['window'].get('as_of')}, {lag} days before today (tolerance "
                   f"{WINDOW_LAG_TOLERANCE_DAYS}): articles since then were not scored. The "
                   "period's protocol window has not moved forward"
                   + ("" if _evidence_monitor_on() else
                      "; the weekly evidence job is off (WILEY_EVIDENCE_MONITOR_ENABLED)"))
            logger.error(msg)
            _status["last_error"] = msg
        _REFUSAL_STREAK.pop(run_id, None)
        if progress_callback:
            progress_callback(100, "Scheduled full-window assessment complete")
        return {"scheduled": True, **result, "detail": out}
    except refusals as e:
        result.update(outcome="refused", reason=f"{type(e).__name__}: {e}")
        written = _rows_written_since(run_id, started_at)
        result["rows_written"] = written
        if written == 0:
            said = "nothing written"
        elif written is None:
            said = "rows written unknown"
        else:
            said = f"{written} row(s) written before the refusal"
        logger.warning("Scheduled assessment of %r (run %s) refused, %s: %s",
                       topic, run_id, said, result["reason"])
        _escalate(run_id, topic, result,
                  now_error=isinstance(e, NewForecastNeedsDecision) or bool(written))
        return {"scheduled": True, **result}
    except Exception as e:
        result.update(outcome="failed", reason=f"{type(e).__name__}: {e}")
        _status["last_error"] = f"scheduled assessment of {topic!r} (run {run_id}) failed: {result['reason']}"
        raise
    finally:
        lock.release()
        result["seconds"] = round(time.monotonic() - t0, 1)
        ended_at = datetime.now(timezone.utc)
        if COST_FLUSH_WAIT_SEC > 0:
            await asyncio.sleep(COST_FLUSH_WAIT_SEC)
        result["cost_usd"] = _llm_cost_since(started_at, ended_at)
        _record(dict(result))
        logger.info(
            "Scheduled assessment %s: topic=%r run=%s path=%s window=%s window_lag_days=%s "
            "live_n=%s placebo_n=%s seconds=%s cost_usd=%s",
            result.get("outcome", "failed"), topic, run_id, result.get("path"),
            result.get("window"), result.get("window_lag_days"), result.get("live_n"),
            result.get("placebo_n"), result["seconds"], result["cost_usd"])


def _load_overlay_topics() -> set[str]:
    """Read each overlay JSON's ``topic`` field. Cheap — done every check loop
    so newly-added overlays are picked up without a restart."""
    overlay_dir = Path("data/wiley_horizons")
    topics: set[str] = set()
    if not overlay_dir.exists():
        return topics
    for path in overlay_dir.glob("*_deck_overlay.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            topic = data.get("topic")
            if topic:
                topics.add(topic)
        except Exception as e:
            logger.warning("Failed to read overlay %s: %s", path.name, e)
    # An overlay file outlives the topic: the tracked overlays are in git,
    # so every tenant carries every customer's. A topic archived in this
    # tenant's metadata is not scheduled here, whatever files are on disk
    # (bugfixing kicked off three Wiley topics on 6 Sep 2026 this way).
    try:
        from app.database import get_database_instance
        facade = get_database_instance().facade
        archived = {t for t in topics
                    if (facade.get_forecast_topic_metadata(t) or {}).get("status") == "archived"}
        if archived:
            logger.debug("Skipping archived forecast topics: %s", sorted(archived))
            topics -= archived
    except Exception as e:  # noqa: BLE001 — metadata lookup is advisory
        logger.warning("Could not check forecast topic status: %s", e)
    return topics


def _ensure_aware(dt):
    """Postgres timestamps come back as either aware or naive depending on
    column type; normalise to UTC-aware for comparison."""
    if dt is None:
        return None
    if isinstance(dt, str):
        try:
            dt = datetime.fromisoformat(dt.replace("Z", "+00:00"))
        except Exception:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt
