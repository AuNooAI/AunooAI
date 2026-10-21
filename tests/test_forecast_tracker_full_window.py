"""Scheduled tracker assessments read the whole window (Plan Step 9.3).

The monitor used to assess the newest 2,000 articles of the last 8 weeks,
sampled down. Since 19 Oct 2026 it reads every approved article from the
forecast date to today, Wiley bundle topics go through the bundle's own pair
(narrative and locks carried over), and a row built against evidence
protocols is never replaced by a run without them.

Everything is stubbed: no database, no model calls. pytest-asyncio is not
installed, so async code runs under asyncio.run().
"""

import asyncio
import logging
from datetime import date, datetime, timezone
from unittest.mock import Mock

import pytest

import app.database as appdb
import app.services.forecast_assessment_service as fas
import app.tasks.forecast_tracker_monitor as mon

TOPIC = "Quantum Advantage"
RUN = "run-1"


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(mon, "COST_FLUSH_WAIT_SEC", 0)
    monkeypatch.setattr(mon, "_llm_cost_since", lambda a, b: 1.23)
    monkeypatch.setattr(mon, "_rows_written_since", lambda run_id, since: 0)
    monkeypatch.setattr(mon, "_busy_task_for", lambda topic, own: None)
    monkeypatch.setattr(mon._TopicLock, "acquire", lambda self: True)
    monkeypatch.setattr(mon._TopicLock, "release", lambda self, unlock=True: None)
    mon._status["last_results"] = []
    mon._status["last_error"] = None
    mon._REFUSAL_STREAK.clear()
    yield


def _today():
    return datetime.now(timezone.utc).date()


def _bundled(monkeypatch):
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {
        TOPIC: {"cadence": "quarterly", "period_label": "Q4 2026", "bundle_topic": TOPIC}})


def _fake_pair(monkeypatch, as_of=None, seen=None, exc=None):
    seen = {} if seen is None else seen

    async def fake_pair(topic, window=None, **kw):
        seen.update(topic=topic, window=window, **kw)
        if exc is not None:
            raise exc
        return {"live_id": "L", "placebo_id": "P", "live_n": 50, "placebo_n": 50,
                "window": {"start": "2026-09-21", "as_of": (as_of or _today()).isoformat()}}

    monkeypatch.setattr(fas, "assess_pair_for_wiley", fake_pair)
    return seen


def _db(prev=None, created_at="2026-07-01T09:00:00+00:00"):
    db = Mock()
    db.facade.get_latest_forecast_assessment_by_topic = Mock(return_value=prev or {})
    db.facade.get_future_horizons_analysis = Mock(return_value={"id": RUN, "created_at": created_at})
    db.facade.get_forecast_bundle_synthesis = Mock(return_value={})
    return db


def _stub_assess(monkeypatch, live_n=120, below=4):
    calls = []

    async def fake_assess_run(run_id, **kw):
        calls.append({"run_id": run_id, **kw})
        if kw["mode"] == "live":
            return {"id": "live-1", "evidence_count": live_n,
                    "summary": {"full_window": True, "articles_recovered_below_rule": below}}
        return {"id": "plac-1", "evidence_count": kw.get("pool_size_target"),
                "summary": {"placebo": {"window": {"start": "2026-03-01"}, "rule": "cut_even"}}}

    corrections = []
    monkeypatch.setattr(fas, "assess_run", fake_assess_run)
    monkeypatch.setattr(fas, "apply_baseline_correction",
                        lambda **kw: corrections.append(kw) or {"status": "ok"})
    return calls, corrections


def test_no_newest_cut_and_no_week_cut_remain():
    assert not hasattr(mon, "MAX_ARTICLES")
    assert not hasattr(mon, "WINDOW_WEEKS")


def test_a_topic_outside_any_bundle_is_assessed_over_the_full_window(monkeypatch):
    db = _db()
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {})
    calls, corrections = _stub_assess(monkeypatch)

    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    today = datetime.now(timezone.utc).date()
    assert out["outcome"] == "completed" and out["path"] == "full_window"
    assert [c["mode"] for c in calls] == ["live", "placebo"]
    for c in calls:
        assert c["full_window"] is True
        assert c["window"] == (date(2026, 7, 1), today)
        assert "max_articles" not in c and "window_weeks" not in c
    # The placebo matches the live pool drawn by the rule.
    assert calls[1]["pool_size_target"] == 116
    assert corrections[0]["pair"]["live_n"] == 116
    assert corrections[0]["pair"]["window"] == {"start": "2026-07-01", "as_of": today.isoformat()}


def test_a_bundle_topic_goes_through_the_wiley_pair_with_the_monitors_run(monkeypatch):
    db = _db(prev={"id": "old", "run_id": RUN})
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    _bundled(monkeypatch)
    calls, _ = _stub_assess(monkeypatch)
    seen = _fake_pair(monkeypatch)

    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["outcome"] == "completed" and out["path"] == "wiley_pair"
    assert out["window_lag_days"] == 0 and out["window_stale"] is False
    assert mon._status["last_error"] is None
    assert seen["topic"] == TOPIC and seen["cadence"] == "quarterly"
    assert seen["period_label"] == "Q4 2026"
    # The run the monitor picked, not the previous row's run.
    assert seen["run_id"] == RUN
    # The protocols give the window, so no competing window is passed.
    assert seen["window"] is None
    assert calls == [], "a bundle topic must not get a plain assess_run"


def test_a_protocol_built_row_is_not_replaced_without_the_protocols(monkeypatch):
    prev = {"id": "old", "run_id": RUN,
            "summary": {"full_window": True, "protocols_used": ["Scenario A"]}}
    db = _db(prev=prev)
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {})
    calls, _ = _stub_assess(monkeypatch)

    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["outcome"] == "refused"
    assert "NeedsWileyPair" in out["reason"]
    assert calls == []


def test_a_plain_full_window_row_may_be_refreshed(monkeypatch):
    prev = {"id": "old", "summary": {"full_window": True, "protocols_used": []}}
    db = _db(prev=prev)
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {})
    calls, _ = _stub_assess(monkeypatch)

    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["outcome"] == "completed" and len(calls) == 2


def test_a_service_refusal_is_returned_and_recorded_not_raised(monkeypatch):
    db = _db()
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {})

    async def refuse(run_id, **kw):
        raise fas.FullWindowAssessed("newest row is full-window")

    monkeypatch.setattr(fas, "assess_run", refuse)

    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["outcome"] == "refused" and "FullWindowAssessed" in out["reason"]
    assert mon._status["last_results"][0]["outcome"] == "refused"


def test_an_unexpected_error_is_raised_and_still_recorded(monkeypatch):
    db = _db()
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {})

    async def boom(run_id, **kw):
        raise fas.JudgeFailures("too many judge errors")

    monkeypatch.setattr(fas, "assess_run", boom)

    with pytest.raises(fas.JudgeFailures):
        asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))
    assert mon._status["last_results"][0]["outcome"] == "failed"


def test_cost_and_run_time_are_logged_and_kept(monkeypatch, caplog):
    db = _db()
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {})
    _stub_assess(monkeypatch)

    with caplog.at_level(logging.INFO, logger=mon.logger.name):
        asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    rec = mon._status["last_results"][0]
    assert rec["cost_usd"] == 1.23
    assert isinstance(rec["seconds"], float)
    line = next(r.getMessage() for r in caplog.records if "Scheduled assessment completed" in r.getMessage())
    assert "cost_usd=1.23" in line and "seconds=" in line


def test_the_cost_query_reads_the_assessment_service_rows(monkeypatch):
    monkeypatch.undo()  # use the real _llm_cost_since
    seen = {}

    class Conn:
        def execute(self, stmt, params):
            seen["sql"], seen["params"] = str(stmt), params
            return Mock(fetchone=lambda: (2.5,))

        def close(self):
            pass

    db = Mock()
    db._temp_get_connection = lambda: Conn()
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    a = datetime(2026, 10, 19, 8, tzinfo=timezone.utc)
    b = datetime(2026, 10, 19, 9, tzinfo=timezone.utc)

    assert mon._llm_cost_since(a, b) == 2.5
    assert "llm_usage_log" in seen["sql"]
    assert "services.forecast_assessment_service:%" in seen["sql"]
    assert seen["params"]["a"] == a and seen["params"]["b"] > b


def test_bundle_index_falls_back_to_calendar_periods_and_maps_display_names(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_evidence_search as ses

    db = Mock()

    def synth(cadence, period):
        if (cadence, period) == ("quarterly", "Q4 2026"):
            return {"topics": ["Scientific Publishing", "Patent Cliffs"]}
        if (cadence, period) == ("monthly", "October 2026"):
            return {"topics": ["Patent Cliffs", "Monthly Only"]}
        return {}

    db.facade.get_forecast_bundle_synthesis = synth
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic", lambda db, name: {
        "Scientific Publishing": {"topic": "Scientific Publishers - General Monitoring"}}.get(name, {}))
    monkeypatch.setattr(ses, "latest_protocols", lambda c, p: (
        {"New Quarter Topic": {}} if c == "quarterly" else {}))
    # The weekly evidence job's code is missing here: calendar periods.
    monkeypatch.setattr(mon, "_active_bundle_periods", lambda db: None)

    idx = mon.wiley_bundle_index(db, now=datetime(2026, 10, 19, tzinfo=timezone.utc))

    assert idx["Scientific Publishers - General Monitoring"]["bundle_topic"] == "Scientific Publishing"
    assert idx["New Quarter Topic"]["period_label"] == "Q4 2026"
    # Quarterly wins when a topic is in both.
    assert idx["Patent Cliffs"]["cadence"] == "quarterly"
    assert idx["Monthly Only"] == {"cadence": "monthly", "period_label": "October 2026",
                                   "bundle_topic": "Monthly Only"}


def test_window_bounds_read_every_stored_date_shape():
    today = date(2026, 10, 19)
    for v in ("2026-07-01", "2026-07-01T09:00:00+02:00", "2026-07-01 09:00:00.123456",
              datetime(2026, 7, 1, 9, tzinfo=timezone.utc)):
        assert mon.full_window_bounds(v, today) == (date(2026, 7, 1), today)
    with pytest.raises(ValueError):
        mon.full_window_bounds("2026-11-01", today)
    with pytest.raises(ValueError):
        mon.full_window_bounds(None, today)


def test_the_job_wrapper_releases_the_run_however_it_ends(monkeypatch):
    async def boom(run_id, topic, cb=None):
        raise RuntimeError("x")

    monkeypatch.setattr(mon, "run_scheduled_assessment", boom)
    mon._ACTIVE_RUN_JOBS[RUN] = "task"
    mon._ACTIVE_TASK_HANDLES[RUN] = Mock()

    with pytest.raises(RuntimeError):
        asyncio.run(mon._build_paired_job(RUN, TOPIC)())
    assert RUN not in mon._ACTIVE_RUN_JOBS and RUN not in mon._ACTIVE_TASK_HANDLES


# ── Verifier round, 19 Oct: frozen window, quarter boundary, new runs ────

def test_a_protocol_window_ending_before_today_is_flagged(monkeypatch, caplog):
    """build_protocols freezes the window's end. A pair that re-reads an old
    window must say so, not just report completed."""
    from datetime import timedelta
    db = _db(prev={"id": "old", "run_id": RUN})
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    _bundled(monkeypatch)
    _fake_pair(monkeypatch, as_of=_today() - timedelta(days=18))

    with caplog.at_level(logging.ERROR, logger=mon.logger.name):
        out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["window_lag_days"] == 18 and out["window_stale"] is True
    rec = mon._status["last_results"][0]
    assert rec["window_lag_days"] == 18
    assert "18 days before today" in (mon._status["last_error"] or "")
    assert any(r.levelno == logging.ERROR and "18 days" in r.getMessage() for r in caplog.records)


def test_bundle_periods_follow_the_newest_bundle_across_the_quarter_boundary(monkeypatch):
    """On 2 Jan 2027 with no Q1 bundle yet, Q4 stays the active period, as it
    does for the weekly evidence job."""
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_evidence_search as ses

    rows = [
        {"cadence": "quarterly", "period_label": "Q3 2026", "topics": ["Patent Cliffs"],
         "created_at": datetime(2026, 8, 4, tzinfo=timezone.utc)},
        {"cadence": "quarterly", "period_label": "Q4 2026",
         "topics": [{"topic": "Patent Cliffs"}, "Scientific Publishing"],
         "created_at": datetime(2026, 10, 8, tzinfo=timezone.utc)},
    ]
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic", lambda db, name: {})
    monkeypatch.setattr(ses, "latest_protocols", lambda c, p: {})
    db = Mock()
    db.facade._fetchall_with_rollback = Mock(return_value=rows)
    db.facade.get_forecast_topic_metadata = Mock(return_value={})
    db.facade.get_forecast_bundle_synthesis = Mock(side_effect=AssertionError("calendar path used"))

    for now in (datetime(2026, 12, 31, tzinfo=timezone.utc), datetime(2027, 1, 2, tzinfo=timezone.utc)):
        idx = mon.wiley_bundle_index(db, now=now)
        assert idx["Patent Cliffs"]["period_label"] == "Q4 2026", now
        assert idx["Scientific Publishing"]["period_label"] == "Q4 2026", now


def test_a_bundle_topic_with_protocols_keeps_its_pair_after_new_year(monkeypatch):
    """The 2 Jan case end to end: the Q4 bundle is still newest, so the topic
    gets its Wiley pair instead of NeedsWileyPair."""
    import app.services.wiley_evidence_search as ses
    prev = {"id": "old", "run_id": RUN,
            "summary": {"full_window": True, "protocols_used": ["Scenario A"]}}
    db = _db(prev=prev)
    db.facade._fetchall_with_rollback = Mock(return_value=[
        {"cadence": "quarterly", "period_label": "Q4 2026", "topics": [TOPIC],
         "created_at": datetime(2026, 10, 8, tzinfo=timezone.utc)}])
    db.facade.get_forecast_topic_metadata = Mock(return_value={})
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(ses, "latest_protocols", lambda c, p: {})
    seen = _fake_pair(monkeypatch)

    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["outcome"] == "completed" and out["path"] == "wiley_pair"
    assert seen["period_label"] == "Q4 2026"


def test_a_failed_period_read_stops_the_run_instead_of_guessing(monkeypatch):
    db = Mock()
    db.facade._fetchall_with_rollback = Mock(side_effect=RuntimeError("db down"))
    with pytest.raises(mon.BundleIndexUnavailable):
        mon.wiley_bundle_index(db)


def test_calendar_periods_are_used_only_when_the_evidence_monitor_is_missing(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "app.tasks.wiley_evidence_monitor", None)
    assert mon._active_bundle_periods(Mock()) is None


def test_a_new_forecast_run_on_a_bundle_topic_is_refused_loudly(monkeypatch):
    """The pair would score the new run with the old forecast's protocols and
    narrative. Nothing runs, and the lead sees it in last_error."""
    db = _db(prev={"id": "old", "run_id": "run-of-record"})
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    _bundled(monkeypatch)
    seen = _fake_pair(monkeypatch)

    out = asyncio.run(mon.run_scheduled_assessment("run-new", TOPIC))

    assert out["outcome"] == "refused"
    assert "NewForecastNeedsDecision" in out["reason"]
    assert seen == {}, "the pair must not run"
    assert out["rows_written"] == 0
    assert "run-new" in (mon._status["last_error"] or "")


def test_a_refusal_after_the_live_row_was_saved_says_so(monkeypatch, caplog):
    """DeckScenarioMismatch is raised after the live row is saved."""
    db = _db(prev={"id": "old", "run_id": RUN})
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    _bundled(monkeypatch)
    _fake_pair(monkeypatch, exc=fas.DeckScenarioMismatch("names changed"))
    monkeypatch.setattr(mon, "_rows_written_since", lambda run_id, since: 1)

    with caplog.at_level(logging.WARNING, logger=mon.logger.name):
        out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["outcome"] == "refused" and out["rows_written"] == 1
    msgs = [r.getMessage() for r in caplog.records]
    assert not any("nothing written" in m for m in msgs)
    assert any("1 row(s) written" in m for m in msgs)
    assert mon._status["last_error"]


def test_repeated_refusals_are_raised_to_error(monkeypatch):
    prev = {"id": "old", "run_id": RUN,
            "summary": {"full_window": True, "protocols_used": ["Scenario A"]}}
    db = _db(prev=prev)
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {})
    monkeypatch.setattr(mon, "REFUSAL_ESCALATE_AFTER", 3)

    for i in range(1, 3):
        out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))
        assert out["refusals_in_a_row"] == i
        assert mon._status["last_error"] is None
    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))
    assert out["refusals_in_a_row"] == 3
    assert "NeedsWileyPair" in mon._status["last_error"]


def test_a_completed_run_clears_its_refusal_streak(monkeypatch):
    db = _db()
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {})
    _stub_assess(monkeypatch)
    mon._REFUSAL_STREAK[RUN] = 2

    asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert RUN not in mon._REFUSAL_STREAK


def test_a_topic_busy_with_another_pair_is_not_started(monkeypatch):
    db = _db(prev={"id": "old", "run_id": RUN})
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    _bundled(monkeypatch)
    seen = _fake_pair(monkeypatch)
    monkeypatch.setattr(mon, "_busy_task_for", lambda topic, own: f"forecast_paired:{RUN}")

    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["outcome"] == "refused" and "TopicBusy" in out["reason"]
    assert seen == {}


def test_a_topic_locked_by_another_process_is_not_started(monkeypatch):
    db = _db(prev={"id": "old", "run_id": RUN})
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    _bundled(monkeypatch)
    seen = _fake_pair(monkeypatch)
    monkeypatch.setattr(mon._TopicLock, "acquire", lambda self: False)

    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["outcome"] == "refused" and "assessment lock" in out["reason"]
    assert seen == {}


def test_the_busy_check_sees_running_manual_pairs_for_the_topic(monkeypatch):
    import app.services.background_task_manager as btm
    monkeypatch.undo()
    tm = Mock()
    tm.list_tasks = Mock(return_value=[
        {"name": "forecast_paired_scheduled:run-1", "status": "running", "metadata": {"topic": TOPIC}},
        {"name": "forecast_paired:run-9", "status": "completed", "metadata": {"topic": TOPIC}},
        {"name": "forecast_paired:run-8", "status": "running", "metadata": {"topic": "Other"}},
        {"name": "wiley_bundle:quarterly", "status": "running", "metadata": {"topic": TOPIC}},
    ])
    monkeypatch.setattr(btm, "get_task_manager", lambda: tm)
    assert mon._busy_task_for(TOPIC, "forecast_paired_scheduled:run-1") is None
    tm.list_tasks.return_value.append(
        {"name": "forecast_paired:run-7", "status": "running", "metadata": {"topic": TOPIC}})
    assert mon._busy_task_for(TOPIC, "forecast_paired_scheduled:run-1") == "forecast_paired:run-7"


def test_the_topic_lock_is_committed_at_once_and_released(monkeypatch):
    """The DB ends sessions idle in a transaction after a minute, so the
    lock must be committed, then unlocked explicitly before the pooled
    connection goes back."""
    monkeypatch.undo()
    log = []

    class Conn:
        def execute(self, stmt, params):
            log.append(("sql", str(stmt), params["k"]))
            return Mock(scalar=lambda: True)

        def commit(self):
            log.append(("commit",))

        def close(self):
            log.append(("close",))

    monkeypatch.setattr(mon._TopicLock, "_connect", lambda self: Conn())
    lock = mon._TopicLock(TOPIC)
    assert lock.acquire() is True
    assert log[0][1].startswith("SELECT pg_try_advisory_lock") and log[1] == ("commit",)
    lock.release()
    assert "pg_advisory_unlock" in log[2][1] and log[-1] == ("close",)
    assert log[0][2] == log[2][2] == mon.topic_lock_key(TOPIC)
    assert mon.topic_lock_key(TOPIC) != mon.topic_lock_key("Other")


# ── Verifier round 2, 19 Oct: lag tolerance and the topic lock ───────────

def test_the_lag_tolerance_follows_the_evidence_monitor_interval(monkeypatch):
    """The weekly evidence job moves the window every 7 days, so a lag up
    to that is normal and must not raise an ERROR."""
    monkeypatch.delenv("WILEY_EVIDENCE_MONITOR_INTERVAL_DAYS", raising=False)
    assert mon._default_lag_tolerance() == 8
    monkeypatch.setenv("WILEY_EVIDENCE_MONITOR_INTERVAL_DAYS", "14")
    assert mon._default_lag_tolerance() == 15


def test_a_window_inside_the_evidence_interval_is_not_flagged(monkeypatch, caplog):
    from datetime import timedelta
    monkeypatch.setattr(mon, "WINDOW_LAG_TOLERANCE_DAYS", 8)
    db = _db(prev={"id": "old", "run_id": RUN})
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    _bundled(monkeypatch)
    _fake_pair(monkeypatch, as_of=_today() - timedelta(days=6))

    with caplog.at_level(logging.ERROR, logger=mon.logger.name):
        out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["window_lag_days"] == 6 and out["window_stale"] is False
    assert mon._status["last_error"] is None
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


def test_an_unreadable_topic_lock_refuses_the_run(monkeypatch):
    """Running unlocked could interleave two pairs on one topic."""
    monkeypatch.undo()
    monkeypatch.setattr(mon, "COST_FLUSH_WAIT_SEC", 0)
    monkeypatch.setattr(mon, "_llm_cost_since", lambda a, b: 0.0)
    monkeypatch.setattr(mon, "_rows_written_since", lambda run_id, since: 0)
    monkeypatch.setattr(mon, "_busy_task_for", lambda topic, own: None)
    monkeypatch.setattr(mon, "wiley_bundle_index", lambda db, now=None: {})
    db = _db()

    class Conn:
        dropped = False

        def execute(self, stmt, params):
            raise RuntimeError("connection reset")

        def invalidate(self):
            Conn.dropped = True

        def close(self):
            pass

    monkeypatch.setattr(mon._TopicLock, "_connect", lambda self: Conn())
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    calls, _ = _stub_assess(monkeypatch)

    out = asyncio.run(mon.run_scheduled_assessment(RUN, TOPIC))

    assert out["outcome"] == "refused" and "TopicLockUnavailable" in out["reason"]
    assert calls == [], "nothing may be scored without the lock"
    assert Conn.dropped


def test_a_failed_unlock_drops_the_connection_instead_of_pooling_it(monkeypatch):
    """A pooled connection still holding the session lock would keep the
    topic busy until the process restarts."""
    monkeypatch.undo()
    log = []

    class Conn:
        def execute(self, stmt, params):
            if "unlock" in str(stmt):
                raise RuntimeError("server closed the connection")
            return Mock(scalar=lambda: True)

        def commit(self):
            pass

        def invalidate(self):
            log.append("invalidate")

        def close(self):
            log.append("close")

    monkeypatch.setattr(mon._TopicLock, "_connect", lambda self: Conn())
    lock = mon._TopicLock(TOPIC)
    assert lock.acquire() is True
    lock.release()
    assert log == ["invalidate", "close"]


# ── F-assessment-gate review 2, 19 Oct: bundle membership and the lock ───

def test_bundle_membership_needs_no_protocols_and_covers_monthly_bundles(monkeypatch):
    """On a site without the protocols table (wileytest today) the index was
    empty, and monthly bundles were never indexed, so their topics went down
    the plain path. Membership now reads the bundles alone."""
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_evidence_search as ses
    monkeypatch.delenv("WILEY_EVIDENCE_MONITOR_CADENCES", raising=False)
    rows = [
        {"cadence": "quarterly", "period_label": "Q4 2026", "topics": [TOPIC, "Archived topic"],
         "created_at": datetime(2026, 10, 8, tzinfo=timezone.utc)},
        {"cadence": "monthly", "period_label": "October 2026", "topics": ["Monthly topic"],
         "created_at": datetime(2026, 10, 2, tzinfo=timezone.utc)},
    ]
    db = Mock()
    db.facade._fetchall_with_rollback = Mock(return_value=rows)
    db.facade.get_forecast_topic_metadata = Mock(
        side_effect=lambda t: {"status": "archived"} if t == "Archived topic" else {})
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic", lambda db, name: {})

    def no_table(c, p):
        raise RuntimeError('relation "wiley_evidence_protocols" does not exist')

    monkeypatch.setattr(ses, "latest_protocols", no_table)
    idx = mon.wiley_bundle_index(db)
    assert idx[TOPIC]["period_label"] == "Q4 2026"
    assert idx["Monthly topic"] == {"cadence": "monthly", "period_label": "October 2026",
                                    "bundle_topic": "Monthly topic"}
    assert "Archived topic" not in idx
    sql, params = db.facade._fetchall_with_rollback.call_args[0][:2]
    assert "forecast_bundle_synthesis" in str(sql) and params == {"c": ["quarterly", "monthly"]}


def test_the_topic_lock_holds_across_sessions_on_real_postgres(monkeypatch):
    """Two locks on one topic, each on its own direct connection: the second
    is refused until the first is released."""
    monkeypatch.undo()
    import uuid
    topic = f"pytest-topic-lock-{uuid.uuid4()}"
    first, second = mon._TopicLock(topic), mon._TopicLock(topic)
    try:
        got = first.acquire()
    except mon.TopicLockUnavailable as exc:
        pytest.skip(f"no Postgres for this test: {exc}")
    try:
        assert got is True
        assert second.acquire() is False
        assert second.conn is None and second._engine is None      # nothing left open
    finally:
        first.release()
    assert first.conn is None and first._engine is None
    third = mon._TopicLock(topic)
    assert third.acquire() is True
    third.release()


def test_the_topic_lock_uses_the_direct_postgres_port(monkeypatch):
    monkeypatch.undo()
    import app.services.wiley_condition_collection as wcc
    from sqlalchemy.engine import make_url
    seen = {}

    def fake_engine(url, poolclass=None):
        seen.update(url=url, poolclass=poolclass)
        raise RuntimeError("stop here")

    import sqlalchemy
    monkeypatch.setattr(sqlalchemy, "create_engine", fake_engine)
    monkeypatch.setattr(wcc, "advisory_lock_url", lambda: make_url("postgresql://u@h:5432/d"))
    with pytest.raises(mon.TopicLockUnavailable):
        mon._TopicLock(TOPIC).acquire()
    from sqlalchemy.pool import NullPool
    assert seen["url"].port == 5432 and seen["poolclass"] is NullPool
