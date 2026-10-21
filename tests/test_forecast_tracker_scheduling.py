"""Assessment freshness is a property of a forecast run, not of a topic.

The monitor compared the newest assessment for a *topic* against the staleness
threshold. Generating a new forecast for a topic assessed last week therefore
left that new run unassessed until the topic's 30-day clock expired: the tracker
showed a fresh forecast with no evidence scored against it, and the report
pipeline could pin a run nothing had assessed.

It also had no guard against launching the same job twice. The paired job takes
about fifteen minutes and the loop wakes every six hours, so in practice ticks
rarely overlapped — but a hung or slow run was relaunched on every tick with no
bound.

The monitor is driven here with a stubbed connection and task manager; it never
touches the database. pytest-asyncio is not installed, so the async entrypoint
is driven with asyncio.run() from a plain test function.
"""

import asyncio
from datetime import date, datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

TOPIC = "Quantum Advantage"
RUN_OLD = "run-old-assessed"
RUN_NEW = "run-new-unassessed"


def _row(**kw):
    return Mock(_mapping=kw)


class _Conn:
    """Answers the monitor's two queries and records what it was asked."""

    def __init__(self, runs, assessments_by_run, records=(), unpaired=()):
        self._runs = runs
        self._assessments = assessments_by_run
        self._records = list(records)
        self._unpaired = set(unpaired)
        self.queries = []

    def execute(self, stmt, params=None):
        sql = str(stmt)
        self.queries.append((sql, params or {}))
        if "FROM future_horizons_runs" in sql:
            return Mock(fetchall=lambda: self._runs)
        if "FROM forecast_assessments" in sql and "DISTINCT ON (topic)" in sql:
            return Mock(fetchall=lambda: self._records)
        if "FROM forecast_assessments" in sql:
            rows = [_row(run_id=rid, last=ts, paired=rid not in self._unpaired)
                    for rid, ts in self._assessments.items()]
            return Mock(fetchall=lambda: rows)
        return Mock(fetchall=lambda: [])

    def close(self):
        pass


BUNDLE = {"cadence": "quarterly", "period_label": "Q4 2026", "bundle_topic": TOPIC}


def _drive(monkeypatch, runs, assessments_by_run, task_status="running", records=None,
           unpaired=(), bundles=None):
    """Run one monitor tick and return the task manager it used.

    ``records`` maps topic -> the row ``get_latest_forecast_assessment_by_topic``
    returns (the run of record); ``bundles`` is the Wiley bundle index."""
    import app.database as appdb
    import app.services.background_task_manager as btm
    import app.tasks.forecast_tracker_monitor as mon

    conn = _Conn(runs, assessments_by_run, unpaired=unpaired)
    db = Mock()
    db._temp_get_connection = lambda: conn
    db.facade.get_latest_forecast_assessment_by_topic = (
        lambda topic: dict((records or {}).get(topic) or {}))
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "_load_overlay_topics", lambda: {TOPIC})
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: dict(bundles or {}))
    monkeypatch.setattr(mon, "protocol_window_moved", lambda record, bundle: None)
    mon._ACTIVE_RUN_TOPICS.clear()
    mon._REFUSAL_STREAK.clear()
    mon._status["last_results"] = []
    mon._status["last_error"] = None

    tm = Mock()
    tm.create_task = Mock(side_effect=lambda **kw: f"task-for-{kw['metadata']['run_id']}")
    tm.get_task_status = Mock(return_value={"status": task_status})
    # run_task returns a plain value and create_task is stubbed out, so no real
    # coroutine is created and none is left un-awaited.
    tm.run_task = Mock(return_value=None)
    monkeypatch.setattr(btm, "get_task_manager", lambda: tm)

    monkeypatch.setattr(mon.asyncio, "create_task", lambda coro: Mock())
    monkeypatch.setattr(mon, "_build_paired_job", lambda run_id, topic: (lambda **k: None))

    mon._ACTIVE_RUN_JOBS.clear()
    asyncio.run(mon._check_and_kick_off())
    return tm, conn


def _scheduled_run_ids(tm):
    return [c.kwargs["metadata"]["run_id"] for c in tm.create_task.call_args_list]


def test_a_new_unassessed_run_is_scheduled_even_if_the_topic_was_just_assessed(monkeypatch):
    """The whole failure: run B is newer than the topic's last assessment, so
    under per-topic freshness it waited a month for evidence."""
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    tm, _ = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
        assessments_by_run={RUN_OLD: yesterday},   # the OLD run was assessed
    )

    assert _scheduled_run_ids(tm) == [RUN_NEW]


def test_freshness_is_queried_per_run_and_only_for_completed_assessments(monkeypatch):
    """A failed or partial row must not look like the run has been scored, or a
    run that keeps failing would never retry."""
    _, conn = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
        assessments_by_run={},
    )

    sql = next(s for s, _ in conn.queries
               if "FROM forecast_assessments" in s and "DISTINCT ON (topic)" not in s)
    assert "run_id = ANY(:run_ids)" in sql, "freshness must be keyed on the run"
    assert "status='completed'" in sql, "only completed assessments count as fresh"
    assert "GROUP BY topic" not in sql


def test_a_recently_assessed_run_is_left_alone(monkeypatch):
    """The staleness threshold still applies to runs that have been assessed."""
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    tm, _ = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
        assessments_by_run={RUN_NEW: yesterday},
    )

    assert _scheduled_run_ids(tm) == []


def test_a_stale_run_is_rescheduled(monkeypatch):
    long_ago = datetime.now(timezone.utc) - timedelta(days=90)
    tm, _ = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
        assessments_by_run={RUN_NEW: long_ago},
    )

    assert _scheduled_run_ids(tm) == [RUN_NEW]


def test_a_second_tick_does_not_launch_the_same_run_again(monkeypatch):
    """Repeated ticks while a job is still running must not stack jobs."""
    import app.tasks.forecast_tracker_monitor as mon

    runs = [_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))]
    tm, _ = _drive(monkeypatch, runs=runs, assessments_by_run={})
    assert _scheduled_run_ids(tm) == [RUN_NEW]
    assert mon._ACTIVE_RUN_JOBS.get(RUN_NEW), "the run must be marked in progress"

    # Second tick, same state, job still running — must not schedule again.
    import app.database as appdb
    import app.services.background_task_manager as btm

    conn = _Conn(runs, {})
    db = Mock()
    db._temp_get_connection = lambda: conn
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(btm, "get_task_manager", lambda: tm)

    asyncio.run(mon._check_and_kick_off())

    assert _scheduled_run_ids(tm) == [RUN_NEW], "the second tick scheduled a duplicate"


def test_a_finished_job_releases_the_run(monkeypatch):
    """A task that ended must not block the run from ever being assessed again."""
    import app.tasks.forecast_tracker_monitor as mon

    tm = Mock()
    tm.get_task_status = Mock(return_value={"status": "completed"})
    mon._ACTIVE_RUN_JOBS[RUN_NEW] = "task-1"

    assert mon._is_job_active(tm, RUN_NEW) is False
    assert RUN_NEW not in mon._ACTIVE_RUN_JOBS


def test_a_task_the_manager_has_lost_releases_the_run(monkeypatch):
    """After a process restart the marker can outlive its worker; an unknown
    task must not wedge the run out of scheduling forever."""
    import app.tasks.forecast_tracker_monitor as mon

    tm = Mock()
    tm.get_task_status = Mock(return_value=None)
    mon._ACTIVE_RUN_JOBS[RUN_NEW] = "task-gone"

    assert mon._is_job_active(tm, RUN_NEW) is False


def test_a_live_row_without_its_placebo_is_not_fresh(monkeypatch):
    """If the live row saves and the placebo then fails, the run has no
    baseline correction. It must be rescheduled, not left for 30 days."""
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    tm, conn = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
        assessments_by_run={RUN_NEW: yesterday},
        unpaired={RUN_NEW},
    )

    assert _scheduled_run_ids(tm) == [RUN_NEW]
    sql = next(s for s, _ in conn.queries
               if "FROM forecast_assessments" in s and "DISTINCT ON (topic)" not in s)
    assert "mode='placebo'" in sql and "baseline_correction" in sql


def test_a_bundle_topic_with_a_newer_run_schedules_only_the_run_of_record(monkeypatch):
    """A new forecast run on a bundle topic must not stop the monitoring of
    the forecast the bundle reads. The newer run gets no job (it would only
    refuse, and while running it made the record's job refuse as TopicBusy);
    the tick records its refusal itself, at ERROR."""
    import app.tasks.forecast_tracker_monitor as mon
    record = {"id": "a1", "run_id": RUN_OLD, "topic": TOPIC,
              "summary": {"full_window": True, "protocols_used": ["Scenario A"]}}
    tm, _ = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
        assessments_by_run={RUN_OLD: datetime.now(timezone.utc) - timedelta(days=40)},
        records={TOPIC: record}, bundles={TOPIC: BUNDLE},
    )

    assert _scheduled_run_ids(tm) == [RUN_OLD]
    rec = mon._status["last_results"][0]
    assert rec["run_id"] == RUN_NEW and rec["outcome"] == "refused"
    assert rec["rows_written"] == 0 and rec["run_of_record"] == RUN_OLD
    assert "NewForecastNeedsDecision" in rec["reason"]
    assert "NewForecastNeedsDecision" in (mon._status["last_error"] or "")


def test_a_pre_repair_sampled_record_is_still_the_run_tracked(monkeypatch):
    """The record row need not be built with protocols: for a bundle topic
    the run of record is tracked whatever built its row."""
    record = {"id": "a1", "run_id": RUN_OLD, "topic": TOPIC, "summary": {"sampled": True}}
    tm, _ = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
        assessments_by_run={RUN_OLD: datetime.now(timezone.utc) - timedelta(days=40)},
        records={TOPIC: record}, bundles={TOPIC: BUNDLE},
    )

    assert _scheduled_run_ids(tm) == [RUN_OLD]


def test_a_bundle_topic_with_no_row_yet_schedules_its_newest_run(monkeypatch):
    tm, _ = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
        assessments_by_run={}, records={}, bundles={TOPIC: BUNDLE},
    )

    assert _scheduled_run_ids(tm) == [RUN_NEW]


def test_a_plain_run_of_record_is_not_kept_once_a_newer_run_exists(monkeypatch):
    """Outside a bundle the newer run simply replaces the old one."""
    record = {"id": "a1", "run_id": RUN_OLD, "topic": TOPIC, "summary": {"full_window": True}}
    tm, _ = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
        assessments_by_run={RUN_OLD: datetime.now(timezone.utc) - timedelta(days=40)},
        records={TOPIC: record},
    )

    assert _scheduled_run_ids(tm) == [RUN_NEW]


def test_a_bundle_run_is_due_early_when_the_protocol_window_moved(monkeypatch):
    """The weekly evidence job moves the window; the verdicts must not wait
    out the 30-day staleness clock."""
    import app.tasks.forecast_tracker_monitor as mon
    record = {"id": "a1", "run_id": RUN_OLD, "topic": TOPIC,
              "summary": {"window": {"start": "2026-09-21", "as_of": "2026-10-05"}}}
    fresh = datetime.now(timezone.utc) - timedelta(days=3)
    seen = []

    def moved(rec, bundle):
        seen.append((rec["run_id"], bundle["period_label"]))
        return (date(2026, 10, 5), date(2026, 10, 12))

    tm, _ = _drive(monkeypatch, runs=[_row(topic=TOPIC, id=RUN_OLD, created_at=fresh)],
                   assessments_by_run={RUN_OLD: fresh}, records={TOPIC: record},
                   bundles={TOPIC: BUNDLE})
    assert _scheduled_run_ids(tm) == [], "fresh and window unmoved: left alone"

    monkeypatch.setattr(mon, "protocol_window_moved", moved)
    tm.create_task.reset_mock()
    mon._ACTIVE_RUN_JOBS.clear()
    asyncio.run(mon._check_and_kick_off())
    assert _scheduled_run_ids(tm) == [RUN_OLD]
    assert seen == [(RUN_OLD, "Q4 2026")]


def test_protocol_window_moved_compares_the_row_window_with_the_protocols(monkeypatch):
    import app.services.wiley_evidence_search as wes
    import app.tasks.forecast_tracker_monitor as mon
    protos = {TOPIC: {"Scenario A": {"window": {"start": "2026-09-21", "as_of": "2026-10-12"}}}}
    monkeypatch.setattr(wes, "latest_protocols", lambda c, p: protos)
    row = {"topic": TOPIC, "summary": {"window": {"start": "2026-09-21", "as_of": "2026-10-05"}}}

    assert mon.protocol_window_moved(row, BUNDLE) == (date(2026, 10, 5), date(2026, 10, 12))
    row["summary"]["window"]["as_of"] = "2026-10-12"
    assert mon.protocol_window_moved(row, BUNDLE) is None
    assert mon.protocol_window_moved({"summary": {}}, BUNDLE) is None


def test_the_run_of_record_is_assessed_through_the_real_task_manager(monkeypatch):
    """End to end with the real BackgroundTaskManager and the real busy
    check: a newer run on a bundle topic must not block the run of record,
    and assess_pair_for_wiley must be called with the run of record."""
    import app.database as appdb
    import app.services.background_task_manager as btm
    import app.services.forecast_assessment_service as fas
    import app.tasks.forecast_tracker_monitor as mon

    record = {"id": "a1", "run_id": RUN_OLD, "topic": TOPIC,
              "summary": {"full_window": True, "protocols_used": ["Scenario A"]}}
    runs = [_row(topic=TOPIC, id=RUN_NEW, created_at=datetime.now(timezone.utc))]
    conn = _Conn(runs, {RUN_OLD: datetime.now(timezone.utc) - timedelta(days=40)})
    db = Mock()
    db._temp_get_connection = lambda: conn
    db.facade.get_latest_forecast_assessment_by_topic = lambda topic: dict(record)
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "_load_overlay_topics", lambda: {TOPIC})
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {TOPIC: BUNDLE})
    monkeypatch.setattr(mon, "COST_FLUSH_WAIT_SEC", 0)
    monkeypatch.setattr(mon, "_llm_cost_since", lambda a, b: 0.0)
    monkeypatch.setattr(mon, "_rows_written_since", lambda run_id, since: 0)
    monkeypatch.setattr(mon._TopicLock, "acquire", lambda self: True)
    monkeypatch.setattr(mon._TopicLock, "release", lambda self, unlock=True, drop=False: None)

    tm = btm.BackgroundTaskManager(db=Mock())
    monkeypatch.setattr(tm, "_persist_task", lambda info: None)
    monkeypatch.setattr(btm, "get_task_manager", lambda: tm)

    calls = []

    async def fake_pair(topic, window=None, **kw):
        calls.append(kw.get("run_id"))
        return {"live_id": "L", "placebo_id": "P", "live_n": 5, "placebo_n": 5,
                "window": {"start": "2026-09-21",
                           "as_of": datetime.now(timezone.utc).date().isoformat()}}

    monkeypatch.setattr(fas, "assess_pair_for_wiley", fake_pair)
    for d in (mon._ACTIVE_RUN_JOBS, mon._ACTIVE_RUN_TOPICS, mon._ACTIVE_TASK_HANDLES,
              mon._REFUSAL_STREAK):
        d.clear()

    async def tick():
        await mon._check_and_kick_off()
        await asyncio.gather(*list(mon._ACTIVE_TASK_HANDLES.values()))

    asyncio.run(tick())

    assert calls == [RUN_OLD]
    statuses = {t["name"]: t["status"] for t in tm.list_tasks()}
    assert statuses == {f"forecast_paired_scheduled:{RUN_OLD}": "completed"}
    done = [r for r in mon._status["last_results"] if r["run_id"] == RUN_OLD]
    assert done and done[0]["outcome"] == "completed"


def test_a_live_row_whose_placebo_was_switched_off_counts_as_fresh(monkeypatch):
    """The Wiley pair runs no placebo by default and marks its live row
    ``placebo_skipped``; without that clause every tick would re-run it."""
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    _, conn = _drive(
        monkeypatch,
        runs=[_row(topic=TOPIC, id=RUN_OLD, created_at=yesterday)],
        assessments_by_run={RUN_OLD: yesterday},
    )
    sql = next(s for s, _ in conn.queries
               if "FROM forecast_assessments" in s and "DISTINCT ON (a.run_id)" in s)
    # Text match, so the JSON-string summaries _save_assessment writes match too.
    assert "strpos(a.summary::text, 'placebo_skipped') > 0" in sql
    from app.services.forecast_assessment_service import PLACEBO_SKIPPED_REASON
    assert PLACEBO_SKIPPED_REASON


def test_evidence_monitor_flag_reads_the_same_as_the_monitor_itself(monkeypatch):
    import app.tasks.forecast_tracker_monitor as mon
    import app.tasks.wiley_evidence_monitor as evm
    for value in (None, "", "1", "true", "0", "false", "off", "no"):
        if value is None:
            monkeypatch.delenv("WILEY_EVIDENCE_MONITOR_ENABLED", raising=False)
        else:
            monkeypatch.setenv("WILEY_EVIDENCE_MONITOR_ENABLED", value)
        assert mon._evidence_monitor_on() == evm.is_enabled(), value
