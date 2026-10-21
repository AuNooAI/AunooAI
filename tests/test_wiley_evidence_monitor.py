"""Tests for the weekly Wiley evidence monitor (plan Step 9.1-9.2).

Most tests use a fake job, store, lock and task manager. The two-tick test
runs the real run_evidence_job and run_directed_retrieval against a fake
store, a fake provider and a fake Jev. Nothing here makes a model call or
writes to a database. One test takes and frees an advisory lock on this
site's database, which writes nothing; it skips when the database is down."""
import asyncio
import functools
import logging
import threading
import uuid
from datetime import date, datetime, timedelta, timezone

import pytest

from app.tasks import wiley_evidence_monitor as m

NOW = datetime(2026, 10, 19, 12, 0, tzinfo=timezone.utc)
WEEK = timedelta(days=7)
STAGES = m.DEFAULT_STAGES


def run(coro):
    return asyncio.run(coro)


def done_state(created, **extra):
    st = {"run_id": "r1", "created_at": created.isoformat(),
          "stages": {s: {"status": "done", "attempts": 1} for s in STAGES}}
    st.update(extra)
    return st


# -- active periods ---------------------------------------------------------

def rows():
    return [
        {"cadence": "quarterly", "period_label": "Q3 2026", "topics": ["A", "Old Name"],
         "created_at": datetime(2026, 8, 4, tzinfo=timezone.utc)},
        {"cadence": "quarterly", "period_label": "Q4 2026", "topics": ["A", "B", "C"],
         "created_at": datetime(2026, 10, 8, tzinfo=timezone.utc)},
        {"cadence": "all", "period_label": "All topics · 2026-10-15", "topics": ["A", "Z"],
         "created_at": datetime(2026, 10, 15, tzinfo=timezone.utc)},
        {"cadence": "topic_report", "period_label": "Q3_2026__x", "topics": ["Q"],
         "created_at": datetime(2026, 8, 3, tzinfo=timezone.utc)},
    ]


def test_newest_bundle_per_cadence_is_active_and_adhoc_bundles_ignored():
    out = m.active_periods(rows(), lambda t: False, ["quarterly", "monthly"])
    assert out == [{"cadence": "quarterly", "period_label": "Q4 2026", "topics": ["A", "B", "C"],
                    "all_topics": True}]


def test_topic_only_in_an_older_bundle_is_not_revived():
    out = m.active_periods(rows(), lambda t: False, ["quarterly"])
    assert all("Old Name" not in p["topics"] for p in out)


def test_archived_topics_are_left_out_and_empty_period_dropped():
    out = m.active_periods(rows(), lambda t: t == "B", ["quarterly"])
    assert out[0]["topics"] == ["A", "C"] and out[0]["all_topics"] is False
    assert m.active_periods(rows(), lambda t: True, ["quarterly"]) == []


def test_dict_topics_and_string_timestamps():
    rs = [{"cadence": "monthly", "period_label": "Sep 2026", "topics": [{"topic": "A"}],
           "created_at": "2026-09-01T00:00:00"},
          {"cadence": "monthly", "period_label": "Oct 2026", "topics": [{"topic": "A"}, "B"],
           "created_at": "2026-10-01T00:00:00+02:00"}]
    out = m.active_periods(rs, lambda t: False, ["monthly"])
    assert out[0]["period_label"] == "Oct 2026" and out[0]["topics"] == ["A", "B"]


def test_newer_empty_bundle_row_does_not_hide_the_period(caplog):
    # update_bundle_payload_section inserts an empty-topics row for a period
    # with no bundle (e.g. a mistyped hand run). The real bundle stays active.
    rs = rows() + [{"cadence": "quarterly", "period_label": "Q4 2O26", "topics": [],
                    "created_at": datetime(2026, 10, 18, tzinfo=timezone.utc)},
                   {"cadence": "quarterly", "period_label": "Q1 2027", "topics": "[]",
                    "created_at": datetime(2026, 10, 19, tzinfo=timezone.utc)}]
    out = m.active_periods(rs, lambda t: False, ["quarterly"])
    assert [p["period_label"] for p in out] == ["Q4 2026"]


def test_cadence_with_bundles_but_no_active_period_is_warned(caplog):
    problems = []
    rs = [{"cadence": "quarterly", "period_label": "Q4 2026", "topics": [],
           "created_at": datetime(2026, 10, 18, tzinfo=timezone.utc)}]
    with caplog.at_level(logging.WARNING, logger=m.logger.name):
        assert m.active_periods(rs, lambda t: False, ["quarterly", "monthly"], problems) == []
        assert m.active_periods(rows(), lambda t: True, ["quarterly"], problems) == []
    assert len(problems) == 2 and "Q4 2026" in problems[0] and "archived" in problems[1]
    assert sum(r.levelno == logging.WARNING for r in caplog.records) == 2
    # A cadence with no bundle at all (monthly here) is not a problem.
    assert not any("monthly" in p for p in problems)


class ScanStore:
    """A store whose bundle table holds only the given rows."""
    def __init__(self, rows_):
        self.rows_ = rows_

        class Facade:
            def get_forecast_topic_metadata(self, name):
                return {}

        class Db:
            facade = Facade()
        self.db = Db()

    def _all(self, sql, params):
        return [r for r in self.rows_ if r["cadence"] in params["c"]]


def test_loop_sets_last_error_when_bundles_exist_but_no_period(monkeypatch, caplog):
    monkeypatch.setenv("WILEY_EVIDENCE_MONITOR_ENABLED", "1")
    store = ScanStore([{"cadence": "quarterly", "period_label": "Q4 2026", "topics": [],
                        "created_at": NOW}])
    calls = []
    real = m.run_once

    async def one_pass(**kw):
        calls.append(1)
        return await real(store=store, job=Recorder().job, conditions=False, **kw)
    monkeypatch.setattr(m, "run_once", one_pass)
    states = iter([False, True])
    monkeypatch.setattr(m, "_shutting_down", lambda: next(states))

    async def no_sleep(_):
        return None
    monkeypatch.setattr(m.asyncio, "sleep", no_sleep)
    m._status["last_error"] = None
    with caplog.at_level(logging.WARNING, logger=m.logger.name):
        run(m.run_wiley_evidence_monitor())
    assert calls == [1]
    assert "no active period" in (m._status["last_error"] or "") and "Q4 2026" in m._status["last_error"]
    assert any("no active period" in r.message for r in caplog.records if r.levelno == logging.WARNING)


def test_site_with_no_bundles_is_quiet(caplog):
    with caplog.at_level(logging.INFO, logger=m.logger.name):
        res = run(m.run_once(store=ScanStore([]), job=Recorder().job, conditions=False))
    assert res == [] and m._status["last_scan"]["no_active_period"] is None
    assert not any(r.levelno >= logging.WARNING for r in caplog.records)


def test_archived_check_uses_display_and_source_names(monkeypatch):
    class Facade:
        def get_forecast_topic_metadata(self, name):
            return {"status": "archived"} if name == "Source Name" else {"status": "active"}
    import app.services.forecast_assessment_service as fas
    monkeypatch.setattr(fas, "source_topic_for_display_name",
                        lambda n: "Source Name" if n == "Display Name" else None)
    check = m._archived_check(Facade())
    assert check("Display Name") is True
    assert check("Other") is False


# -- decide -----------------------------------------------------------------

def decide(state, held=None):
    return m.decide(state, now=NOW, interval=WEEK, attempts_cap=3, stages=STAGES, held_elsewhere=held)


def test_no_state_starts_a_new_run():
    assert decide(None)[0] == "new"
    assert decide({})[0] == "new"


def test_finished_run_waits_for_the_interval_then_starts_fresh():
    assert decide(done_state(NOW - timedelta(days=2)))[0] == "skip"
    assert decide(done_state(NOW - timedelta(days=8)))[0] == "new"


def test_stage_left_running_with_no_live_runner_is_resumed_whenever_it_started():
    # Started before or after this process booted: with no lock holder and
    # no hand run alive, it is an orphan either way.
    for started in (NOW - timedelta(hours=3), NOW - timedelta(minutes=1)):
        st = done_state(NOW - timedelta(days=1))
        st["stages"]["retrieval"] = {"status": "running", "attempts": 1, "started_at": started.isoformat()}
        st["stages"]["judges"] = {}
        st["stages"]["coverage"] = {}
        action, reason = decide(st)
        assert action == "resume" and "retrieval" in reason


def test_live_runner_elsewhere_is_left_alone():
    st = done_state(NOW - timedelta(days=1))
    st["stages"]["judges"] = {"status": "running", "attempts": 1, "started_at": NOW.isoformat()}
    assert decide(st, held="the period lock is held")[0] == "skip"
    assert decide(None, held="pid 7")[0] == "skip"


def test_failed_stage_retried_until_cap_then_waits():
    st = done_state(NOW - timedelta(days=1))
    st["stages"]["coverage"] = {"status": "failed", "attempts": 2}
    assert decide(st)[0] == "resume"
    st["stages"]["coverage"] = {"status": "failed", "attempts": 3}
    assert decide(st)[0] == "skip"


def test_stale_unfinished_run_is_replaced():
    st = done_state(NOW - timedelta(days=10))
    st["stages"]["coverage"] = {"status": "failed", "attempts": 9}
    assert decide(st)[0] == "new"


# -- fakes for run_once -------------------------------------------------------

class FakeStore:
    def __init__(self, state=None, protocol_rows=None):
        self.sections = {"evidence_run": state} if state is not None else {}
        self.protocol_rows = list(protocol_rows or [])

    def payload(self, cadence, period_label):
        return dict(self.sections)

    def set_payload_section(self, cadence, period_label, key, value):
        self.sections[key] = value

    def protocols(self, cadence, period_label):
        best = {}
        for r in self.protocol_rows:
            k = (r["topic"], r["scenario_key"])
            if k not in best or r["version"] > best[k]["version"]:
                best[k] = r
        return list(best.values())

    def insert_protocol(self, row):
        v = 1 + max([r["version"] for r in self.protocol_rows
                     if (r["topic"], r["scenario_key"]) == (row["topic"], row["scenario_key"])] or [0])
        self.protocol_rows.append({**row, "version": v, "id": len(self.protocol_rows) + 1})
        return v


class FakeLock:
    """Records acquire/release; ``free=False`` acts as a lock held elsewhere."""
    log = []

    def __init__(self, cadence, period_label, free=True):
        self.key, self.free = (cadence, period_label), free

    def acquire(self):
        FakeLock.log.append(("acquire", self.key, self.free))
        return self.free

    def release(self):
        FakeLock.log.append(("release", self.key))


def held_lock(cadence, period_label):
    return FakeLock(cadence, period_label, free=False)


def no_hand_runs(cadence, period_label):
    return []


def all_topics_ok(store, topic):
    return {"scenarios": [{"scenario_key": "s"}], "forecast_date": date(2026, 9, 21)}


class Recorder:
    def __init__(self, with_retrospective=True, stages=None):
        self.calls = []
        result_stages = stages or {s: {"status": "done"} for s in STAGES}
        if with_retrospective:
            async def job(cadence, period_label, *, topics=None, stages=None, force=False, as_of=None,
                          budget=None, store=None, stage_fns=None, new_run=False, retrospective=None):
                self.calls.append(dict(cadence=cadence, period_label=period_label, topics=topics,
                                       as_of=as_of, new_run=new_run, retrospective=retrospective,
                                       has_retro=True))
                return {"run_id": "r2", "created_at": NOW.isoformat(), "stages": dict(result_stages)}
        else:
            async def job(cadence, period_label, *, topics=None, stages=None, force=False, as_of=None,
                          budget=None, store=None, stage_fns=None, new_run=False):
                self.calls.append(dict(cadence=cadence, period_label=period_label, topics=topics,
                                       as_of=as_of, new_run=new_run, has_retro=False))
                return {"run_id": "r2", "stages": {}}
        self.job = job


PERIOD = {"cadence": "quarterly", "period_label": "Q4 2026", "topics": ["A", "B"], "all_topics": True}


def once(store, job, **kw):
    kw.setdefault("periods", [PERIOD])
    kw.setdefault("now", NOW)
    kw.setdefault("lock_factory", FakeLock)
    kw.setdefault("hand_run_check", no_hand_runs)
    kw.setdefault("inputs_fn", all_topics_ok)
    return run(m.run_once(store=store, job=job, **kw))


def proto_row(topic, key, as_of, version=1):
    return {"topic": topic, "scenario_key": key, "scenario_name": key.upper(), "version": version,
            "protocol": {"window": {"start": "2026-09-21", "as_of": as_of}, "conditions": [{"id": "c1.s1"}],
                         "claim": "x"},
            "check_result": {"verdict": "pass"}}


# -- run_once -----------------------------------------------------------------

def test_new_run_moves_windows_then_runs_job_with_today_and_no_fixed_label():
    r = Recorder()
    store = FakeStore(None, [proto_row("A", "a1", "2026-10-12")])
    res = once(store, r.job)
    assert r.calls == [{"cadence": "quarterly", "period_label": "Q4 2026", "topics": None,
                        "as_of": date(2026, 10, 19), "new_run": True, "retrospective": None,
                        "has_retro": True}]
    assert res[0]["action"] == "new" and res[0]["run_id"] == "r2"
    assert res[0]["windows_advanced"][0]["as_of"] == ["2026-10-12", "2026-10-19"]


def test_advance_windows_moves_only_the_end_and_copies_the_rest():
    store = FakeStore(None, [proto_row("A", "a1", "2026-10-12"), proto_row("B", "b1", "2026-10-19"),
                             proto_row("C", "c1", "2026-10-01")])
    out = m.advance_windows(store, "quarterly", "Q4 2026", ["A", "B"], date(2026, 10, 19), now=NOW)
    assert [o["topic"] for o in out] == ["A"]          # B is current, C not in scope
    new = store.protocols("quarterly", "Q4 2026")
    a = next(r for r in new if r["topic"] == "A")
    assert a["version"] == 2 and a["created_by"] == "wiley_evidence_search:window_advance"  # one rule, one label
    assert a["protocol"]["window"] == {"start": "2026-09-21", "as_of": "2026-10-19"}
    assert a["protocol"]["conditions"] == [{"id": "c1.s1"}] and a["protocol"]["claim"] == "x"
    assert a["protocol"]["window_history"] == [{"version": 1, "as_of": "2026-10-12"}]
    assert a["check_result"] == {"verdict": "pass"}
    # Run twice on the same day: nothing new is written.
    assert m.advance_windows(store, "quarterly", "Q4 2026", None, date(2026, 10, 19), now=NOW) == [
        {"topic": "C", "scenario_name": "C1", "from_version": 1, "version": 2,
         "as_of": ["2026-10-01", "2026-10-19"]}]
    assert m.advance_windows(store, "quarterly", "Q4 2026", None, date(2026, 10, 19), now=NOW) == []


def test_resume_after_restart_keeps_the_run_id_and_its_window():
    st = done_state(NOW - timedelta(days=1))
    st["stages"]["extraction"] = {"status": "running", "attempts": 1,
                                  "started_at": (NOW - timedelta(hours=2)).isoformat()}
    r = Recorder()
    store = FakeStore(st, [proto_row("A", "a1", "2026-10-18")])
    res = once(store, r.job)
    assert res[0]["action"] == "resume"
    assert r.calls[0]["new_run"] is False and r.calls[0]["as_of"] == date(2026, 10, 18)
    assert len(store.protocol_rows) == 1          # a resume never moves the window


def test_resume_uses_the_stored_as_of_then_the_protocol_window():
    # A hand run with a frozen as_of: its protocols end on 10-10, though the
    # run started on 10-18. The resume keeps 10-10.
    st = done_state(NOW - timedelta(days=1))
    st["stages"]["judges"] = {"status": "failed", "attempts": 1}
    r = Recorder()
    once(FakeStore(dict(st), [proto_row("A", "a1", "2026-10-10")]), r.job)
    assert r.calls[0]["as_of"] == date(2026, 10, 10)
    # A stored as_of wins over everything.
    r = Recorder()
    once(FakeStore(dict(st, as_of="2026-10-05"), [proto_row("A", "a1", "2026-10-10")]), r.job)
    assert r.calls[0]["as_of"] == date(2026, 10, 5)
    # Nothing to go on: the run's start day.
    r = Recorder()
    once(FakeStore(dict(st)), r.job)
    assert r.calls[0]["as_of"] == date(2026, 10, 18)


def test_recent_finished_run_is_skipped_without_calls():
    r = Recorder()
    res = once(FakeStore(done_state(NOW - timedelta(days=3))), r.job)
    assert res[0]["action"] == "skip" and r.calls == []


def test_partial_topics_passed_when_some_archived():
    r = Recorder()
    once(FakeStore(None), r.job, periods=[{**PERIOD, "topics": ["A"], "all_topics": False}])
    assert r.calls[0]["topics"] == ["A"]


def test_topic_without_a_forecast_is_left_out_not_fatal(caplog):
    r = Recorder()

    def inputs(store, topic):
        return {"scenarios": []} if topic == "B" else all_topics_ok(store, topic)
    with caplog.at_level(logging.ERROR, logger=m.logger.name):
        res = once(FakeStore(None), r.job, inputs_fn=inputs)
    assert r.calls[0]["topics"] == ["A"]
    assert res[0]["topics_left_out"][0]["topic"] == "B"
    assert any("left out" in rec.message for rec in caplog.records)


def test_job_without_retrospective_parameter_still_runs():
    r = Recorder(with_retrospective=False)
    once(FakeStore(None), r.job)
    assert r.calls and r.calls[0]["has_retro"] is False


def test_one_failing_period_does_not_stop_the_next():
    calls = []

    async def job(cadence, period_label, **kw):
        calls.append(period_label)
        if period_label == "Q4 2026":
            raise RuntimeError("boom")
        return {"run_id": "x", "stages": {}}
    periods = [PERIOD, {"cadence": "monthly", "period_label": "Oct 2026", "topics": ["A"], "all_topics": True}]
    res = once(FakeStore(None), job, periods=periods)
    assert calls == ["Q4 2026", "Oct 2026"]
    assert res[0]["action"] == "error" and res[1]["action"] == "new"


def test_never_two_passes_at_once():
    r = Recorder()
    assert m._RUN_LOCK.acquire(blocking=False)
    try:
        res = once(FakeStore(None), r.job)
    finally:
        m._RUN_LOCK.release()
    assert res == [] and r.calls == []


def test_concurrent_passes_from_two_threads_run_one_job():
    started, release = threading.Event(), threading.Event()
    calls = []

    async def slow_job(cadence, period_label, **kw):
        calls.append(period_label)
        started.set()
        await asyncio.to_thread(release.wait, 5)
        return {"run_id": "x", "stages": {}}
    out = {}

    def first():
        out["a"] = once(FakeStore(None), slow_job)
    t = threading.Thread(target=first)
    t.start()
    assert started.wait(5)
    out["b"] = once(FakeStore(None), slow_job)
    release.set()
    t.join(5)
    assert out["b"] == [] and calls == ["Q4 2026"] and out["a"][0]["action"] == "new"


def test_shutdown_stops_before_the_next_period(monkeypatch):
    monkeypatch.setattr(m, "_shutting_down", lambda: True)
    r = Recorder()
    res = once(FakeStore(None), r.job)
    assert res == [] and r.calls == []


# -- the period lock and hand runs ---------------------------------------------

def test_period_lock_held_during_the_job_and_released_after():
    FakeLock.log = []
    seen = []

    async def job(cadence, period_label, **kw):
        seen.append(list(FakeLock.log))
        return {"run_id": "x", "stages": {}}
    once(FakeStore(None), job)
    assert seen == [[("acquire", ("quarterly", "Q4 2026"), True)]]
    assert FakeLock.log[-1] == ("release", ("quarterly", "Q4 2026"))


def test_period_lock_released_when_the_job_raises():
    FakeLock.log = []

    async def job(*a, **k):
        raise RuntimeError("boom")
    once(FakeStore(None), job)
    assert FakeLock.log[-1] == ("release", ("quarterly", "Q4 2026"))


def test_period_held_elsewhere_is_skipped_and_warned_once_past_the_interval(caplog):
    r = Recorder()
    st = done_state(NOW - timedelta(days=9))
    st["stages"]["judges"] = {"status": "running", "attempts": 1, "started_at": NOW.isoformat()}
    with caplog.at_level(logging.WARNING, logger=m.logger.name):
        res = once(FakeStore(st), r.job, lock_factory=held_lock)
    assert res[0]["action"] == "skip" and "lock is held" in res[0]["reason"] and r.calls == []
    assert any(rec.levelno == logging.WARNING and "past its 7d interval" in rec.message for rec in caplog.records)


def test_live_hand_run_blocks_the_monitor():
    r = Recorder()
    res = once(FakeStore(None), r.job, hand_run_check=lambda c, p: [4242])
    assert res[0]["action"] == "skip" and "4242" in res[0]["reason"] and r.calls == []


def test_unreachable_lock_skips_the_period_with_an_error():
    class Broken(FakeLock):
        def acquire(self):
            raise OSError("db down")
    r = Recorder()
    res = once(FakeStore(None), r.job, lock_factory=Broken)
    assert res[0]["action"] == "skip" and "db down" in res[0]["error"] and r.calls == []


def test_real_advisory_lock_excludes_a_second_holder():
    """Takes and frees an advisory lock on this site's database; writes nothing."""
    label = f"test-{uuid.uuid4().hex}"
    a, b = m.PeriodLock("test", label), m.PeriodLock("test", label)
    try:
        if not a.acquire():
            pytest.fail("a fresh key was already locked")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"database not reachable: {e}")
    try:
        assert b.acquire() is False
    finally:
        a.release()
    c = m.PeriodLock("test", label)
    try:
        assert c.acquire() is True
    finally:
        c.release()


# -- failures are loud -----------------------------------------------------------

class FakeTM:
    def __init__(self):
        self.created, self.status = [], {}

    def create_task(self, name, total_items=0, metadata=None):
        self.created.append((name, metadata))
        return "t1"

    async def run_task(self, task_id, fn, *a, **kw):
        progress = []
        try:
            await fn(progress_callback=lambda p, msg=None: progress.append(p))
            self.status[task_id] = {"status": "completed", "progress": progress}
        except Exception as e:  # mirrors the real manager: it swallows and records
            self.status[task_id] = {"status": "failed", "error": str(e)}

    def get_task_status(self, task_id):
        return self.status.get(task_id)


def test_job_runs_as_a_task_manager_task_so_restarts_are_gated():
    r = Recorder()
    tm = FakeTM()
    res = once(FakeStore(None), r.job, task_manager=tm)
    assert tm.created[0][0] == "wiley_evidence_monitor:quarterly:Q4 2026"
    assert tm.status["t1"]["status"] == "completed" and tm.status["t1"]["progress"][-1] == 100
    assert res[0]["task_id"] == "t1" and res[0]["run_id"] == "r2" and "error" not in res[0]


def test_task_manager_failure_is_reported():
    async def job(*a, **k):
        raise RuntimeError("stage blew up")
    tm = FakeTM()
    res = once(FakeStore(None), job, task_manager=tm)
    assert res[0]["error"] == "stage blew up"


def test_failed_stage_returned_without_raising_fails_the_task_and_logs_error(caplog):
    """The real job records a failed stage and returns; it never raises."""
    stages = {"protocols": {"status": "done"}, "embed_rejects": {"status": "done"},
              "extraction": {"status": "failed", "attempts": 3, "error": "RuntimeError: extractor down"}}
    r = Recorder(stages=stages)
    tm = FakeTM()
    store = FakeStore(None)
    with caplog.at_level(logging.ERROR, logger=m.logger.name):
        res = once(store, r.job, task_manager=tm)
    assert tm.status["t1"]["status"] == "failed" and "extractor down" in tm.status["t1"]["error"]
    assert "extractor down" in res[0]["error"] and res[0]["stages"]["extraction"] == "failed"
    msgs = [rec.message for rec in caplog.records if rec.levelno == logging.ERROR]
    assert any("extractor down" in s and "reached 3 attempts" in s for s in msgs)
    # The failed run is still on record.
    assert store.sections["evidence_runs"][-1]["stages"]["extraction"]["status"] == "failed"


def test_shutdown_mid_job_is_logged_as_interrupted_not_failed(caplog):
    class CancelTM(FakeTM):
        async def run_task(self, task_id, fn, *a, **kw):
            # The real manager catches CancelledError and marks the task cancelled.
            self.status[task_id] = {"status": "cancelled"}

    with caplog.at_level(logging.INFO, logger=m.logger.name):
        res = once(FakeStore(None), Recorder().job, task_manager=CancelTM())
    assert res[0].get("interrupted") is True and "error" not in res[0]
    assert not any(r.levelno >= logging.ERROR for r in caplog.records)
    assert any("interrupted by shutdown" in r.message for r in caplog.records)


def test_failed_stage_without_task_manager_is_reported_too():
    r = Recorder(stages={"protocols": {"status": "failed", "attempts": 1, "error": "2 protocol(s) failed"}})
    res = once(FakeStore(None), r.job)
    assert "2 protocol(s) failed" in res[0]["error"]


def test_attempts_cap_skip_logs_error(caplog):
    st = done_state(NOW - timedelta(days=1))
    st["stages"]["coverage"] = {"status": "failed", "attempts": 3}
    r = Recorder()
    with caplog.at_level(logging.ERROR, logger=m.logger.name):
        res = once(FakeStore(st), r.job)
    assert res[0]["action"] == "skip" and r.calls == []
    assert any(rec.levelno == logging.ERROR and "failed 3 times" in rec.message for rec in caplog.records)


def test_run_history_survives_a_fresh_run():
    old = done_state(NOW - timedelta(days=8))
    old["stages"]["coverage"]["result"] = {"scenarios_by_status": {"executed_with_limits": 4}}
    store = FakeStore(old)
    once(store, Recorder().job)
    runs = store.sections["evidence_runs"]
    assert [r["run_id"] for r in runs] == ["r1", "r2"]
    assert runs[0]["coverage"] == {"executed_with_limits": 4} and runs[0]["finished"] is True


# -- loop gating --------------------------------------------------------------

def test_on_by_default_and_disabled_env_exits_immediately(monkeypatch):
    monkeypatch.delenv("WILEY_EVIDENCE_MONITOR_ENABLED", raising=False)
    assert m.is_enabled() is True
    monkeypatch.setenv("WILEY_EVIDENCE_MONITOR_ENABLED", "1")
    assert m.is_enabled() is True
    for off in ("0", "off", "False"):
        monkeypatch.setenv("WILEY_EVIDENCE_MONITOR_ENABLED", off)
        assert m.is_enabled() is False
    monkeypatch.setenv("WILEY_EVIDENCE_MONITOR_ENABLED", "false")
    called = []
    monkeypatch.setattr(m, "run_once", lambda **k: called.append(1))
    run(m.run_wiley_evidence_monitor())
    assert called == []


def test_env_tunables(monkeypatch):
    monkeypatch.delenv("WILEY_EVIDENCE_MONITOR_INTERVAL_DAYS", raising=False)
    assert m.interval_days() == 7
    monkeypatch.setenv("WILEY_EVIDENCE_MONITOR_INTERVAL_DAYS", "3")
    monkeypatch.setenv("WILEY_EVIDENCE_MONITOR_CADENCES", "quarterly")
    assert m.interval_days() == 3 and m.cadences() == ["quarterly"]
    monkeypatch.setenv("WILEY_EVIDENCE_MONITOR_INTERVAL_DAYS", "junk")
    assert m.interval_days() == 7


def test_registered_in_app_factory():
    src = open("app/core/app_factory.py", encoding="utf-8").read()
    assert '("app.tasks.wiley_evidence_monitor", "run_wiley_evidence_monitor"' in src


def test_real_job_signature_is_compatible():
    """The kwargs we send are accepted by Builder 3's run_evidence_job."""
    import inspect
    from app.services.wiley_evidence_search import run_evidence_job
    kw = m._job_kwargs(run_evidence_job, topics=None, as_of=date(2026, 10, 19), new_run=True)
    inspect.signature(run_evidence_job).bind("quarterly", "Q4 2026", store=None, **kw)


# -- two weekly ticks of the real job ------------------------------------------

def test_two_weekly_ticks_of_the_real_job_read_new_articles_as_live(monkeypatch):
    """Tick 1 on 12 Oct, tick 2 on 19 Oct. The second run must search up to
    19 Oct, admit the article published on 15 Oct, and label its searches
    live. The real run_evidence_job and run_directed_retrieval run; the
    store, the provider, Jev and the stages that need a database are fakes."""
    from app.services import wiley_evidence_search as wes
    from tests import test_wiley_evidence_search as ts

    async def no_paid_agent(name, payload):
        raise AssertionError(f"paid agent {name} called")
    monkeypatch.setattr(wes, "_default_call_agent", no_paid_agent)

    clock = {"now": datetime(2026, 10, 12, 9, 0, tzinfo=timezone.utc)}
    monkeypatch.setattr(wes, "_now", lambda: clock["now"])

    assessment = {"topic": ts.TOPIC, "id": "a1", "summary": {"forecast_generated_at": "2026-09-21"},
                  "scenario_verdicts": [{"scenario_title": ts.SCEN, "scenario_key": "nisq",
                                         "top_articles": {"deck_info": {"deck_key": "nisq",
                                                                        "deck_scenario_name": ts.SCEN}}}]}
    store = ts.FakeStore(assessment=assessment)
    # Tick 1's protocols stage wrote this protocol on 12 Oct.
    first = ts.protocol([ts.SUPPORT, ts.CHALLENGE])
    first.pop("version")
    first["window"] = {"start": "2026-09-21", "as_of": "2026-10-12"}
    # Written by the current writer and checker prompts (else it is rewritten).
    first["prompts"] = wes.prompt_stamp()
    store.insert_protocol({"cadence": "quarterly", "period_label": "Q4 2026", "topic": ts.TOPIC,
                           "scenario_key": "nisq", "scenario_name": ts.SCEN, "protocol": first,
                           "created_by": "test", "check_result": {"verdict": "pass"}})

    world = [  # what the outside provider can return once it is published
        {"uri": "https://news.example/old", "title": "IBM keeps HPC budget", "pub": date(2026, 10, 5)},
        {"uri": "https://news.example/new", "title": "IBM moves workloads", "pub": date(2026, 10, 15)},
    ]
    seen_windows = []

    async def firehose(ctx, query, condition, limit):
        seen_windows.append((ctx.run_id, ctx.start, ctx.as_of))
        items = [{"uri": a["uri"], "url": a["uri"], "title": a["title"], "summary": a["title"],
                  "content": "x" * 500, "publication_date": a["pub"].isoformat(),
                  "news_source": "news.example", "stored": False}
                 for a in world if a["pub"] <= clock["now"].date()]
        return wes.ProviderResult("succeeded", items=items, executed_query=query)

    extracted = []

    async def extract(topic, assessment, articles, **kw):
        extracted.append((kw.get("as_of"), [a["uri"] for a in articles]))
        return {"events_persisted": 0, "batches": [{"status": "ok", "n_articles": len(articles)}]}

    async def retrieval(cadence, period_label, topics, store, run_id=None, budget=None, retrospective=None, **_):
        return await wes.run_directed_retrieval(
            cadence, period_label, topics=topics, budget=budget, run_id=run_id, store=store,
            providers=ts.only(newsfirehose=firehose), jev_call=ts.jev_by_title({"IBM": "supports"}),
            embed=lambda t: [0.0] * 4, rerank=ts.no_rerank, extract=extract, retry_pause_s=0,
            retrospective=retrospective)

    stage_windows = []

    def window_probe(name):
        def fn(cadence, period_label, topics, store, **_):
            for scen in wes.latest_protocols(cadence, period_label, store=store).values():
                for p in scen.values():
                    stage_windows.append((name, p["window"]["as_of"]))
            return {"ok": True}
        return fn

    def coverage(cadence, period_label, topics, store, **_):
        cov = wes.coverage_by_scenario(cadence, period_label, store=store)
        return {"scenarios_by_status": {c["status"]: 1 for s in cov.values() for c in s.values()}}

    job = functools.partial(wes.run_evidence_job, stage_fns={
        "embed_rejects": window_probe("embed_rejects"), "extraction": window_probe("extraction"),
        "retrieval": retrieval, "judges": window_probe("judges"), "coverage": coverage})
    period = {"cadence": "quarterly", "period_label": "Q4 2026", "topics": [ts.TOPIC], "all_topics": True}

    def tick(now):
        clock["now"] = now
        res = run(m.run_once(store=store, job=job, periods=[period], now=now, lock_factory=FakeLock,
                             hand_run_check=no_hand_runs))
        assert "error" not in res[0], res[0]
        return res[0]

    r1 = tick(datetime(2026, 10, 12, 9, 0, tzinfo=timezone.utc))
    assert r1["action"] == "new" and r1["windows_advanced"] == []
    run1 = r1["run_id"]
    r2 = tick(datetime(2026, 10, 19, 9, 0, tzinfo=timezone.utc))
    assert r2["action"] == "new" and r2["run_id"] != run1
    assert r2["windows_advanced"][0]["as_of"] == ["2026-10-12", "2026-10-19"]

    # The second run's searches use the new window end; the start is unchanged.
    assert {(s, a) for rid, s, a in seen_windows if rid == run1} == {(date(2026, 9, 21), date(2026, 10, 12))}
    assert {(s, a) for rid, s, a in seen_windows if rid == r2["run_id"]} == {(date(2026, 9, 21),
                                                                              date(2026, 10, 19))}
    # Every other stage read the moved window too.
    assert ("extraction", "2026-10-19") in stage_windows and ("judges", "2026-10-19") in stage_windows
    assert ("embed_rejects", "2026-10-19") in stage_windows

    rows1 = [r for r in store.ledger if r["details"]["run_id"] == run1 and r["state"] == "succeeded"]
    rows2 = [r for r in store.ledger if r["details"]["run_id"] == r2["run_id"] and r["state"] == "succeeded"]
    assert rows1 and rows2
    # The article from 15 Oct is admitted in week two, not in week one.
    admitted1 = {u for r in rows1 for u in r["details"]["admitted_uris"]}
    admitted2 = {u for r in rows2 for u in r["details"]["admitted_uris"]}
    assert "https://news.example/new" not in admitted1
    assert "https://news.example/new" in admitted2
    # Both weeks' searches ran inside their window, so both are live.
    assert all(r["retrospective"] is False for r in rows1 + rows2)
    assert {r["protocol_version"] for r in rows2} == {2}
    # Extraction was told the moved window end.
    assert extracted[-1][0] == date(2026, 10, 19)
    # Both runs are on record, and coverage reads the newest run.
    assert [r["run_id"] for r in store.payload_sections["evidence_runs"]] == [run1, r2["run_id"]]
    cov = store.payload_sections["coverage"][ts.TOPIC][ts.SCEN]
    assert cov["window"]["as_of"] == "2026-10-19" and cov["retrospective"] is False


# -- 19 Oct review, group C ---------------------------------------------------

class ProtocolScanStore(ScanStore):
    """ScanStore plus the protocol table: None means the table is missing."""
    def __init__(self, rows_, protocol_periods):
        super().__init__(rows_)
        self.protocol_periods = protocol_periods

    def payload(self, cadence, period_label):
        return {}

    def set_payload_section(self, *a):
        pass

    def protocols(self, cadence, period_label):
        return []

    def _all(self, sql, params=None):
        if "to_regclass('wiley_evidence_protocols')" in sql:
            return [{"ok": self.protocol_periods is not None}]
        if "FROM wiley_evidence_protocols" in sql:
            return [{"cadence": c, "period_label": p} for c, p in self.protocol_periods or []]
        return super()._all(sql, params)


def test_only_a_quarterly_bundle_with_protocols_is_monitored(monkeypatch, caplog):
    """Finding 7: a site with a bundle but no evidence protocols (wileytest
    today: no ev_003 table) makes no call at all, and says so quietly."""
    monkeypatch.delenv("WILEY_EVIDENCE_MONITOR_CADENCES", raising=False)
    bundle = [{"cadence": "quarterly", "period_label": "Q4 2026", "topics": ["A"], "created_at": NOW},
              {"cadence": "monthly", "period_label": "Oct 2026", "topics": ["A"], "created_at": NOW}]
    assert m.cadences() == ["quarterly"]
    for periods in (None, [], [("quarterly", "Q3 2026")]):
        r = Recorder()
        with caplog.at_level(logging.INFO, logger=m.logger.name):
            res = run(m.run_once(store=ProtocolScanStore(bundle, periods), job=r.job, conditions=False,
                                 lock_factory=FakeLock, hand_run_check=no_hand_runs, inputs_fn=all_topics_ok,
                                 now=NOW))
        assert res == [] and r.calls == []
        assert m._status["last_scan"]["no_active_period"] is None
        assert not any(x.levelno >= logging.WARNING for x in caplog.records)
    r = Recorder()
    res = run(m.run_once(store=ProtocolScanStore(bundle, [("quarterly", "Q4 2026")]), job=r.job,
                         conditions=False, lock_factory=FakeLock, hand_run_check=no_hand_runs,
                         inputs_fn=all_topics_ok, now=NOW))
    assert [x["period_label"] for x in res] == ["Q4 2026"] and len(r.calls) == 1


class _CondLog:
    def __init__(self):
        self.calls = []

    async def sweep(self, cadence, period_label, as_of, topics=None):
        self.calls.append(("sweep", as_of, topics))
        return {"status": "ok"}

    async def sync(self, cadence, period_label, topics=None):
        self.calls.append(("sync", topics))
        return {"status": "ok"}

    async def retire_replaced(self, active):
        return []


def test_a_resumed_run_sweeps_up_to_its_own_window_and_only_its_topics():
    """Findings 21 and 22: the sweep ends at the run's as_of, not today, and
    a topic with no forecast is not swept or synced."""
    # The monitor started this run without B, so the run records ["A"].
    st = done_state(NOW - timedelta(days=3), as_of="2026-10-16", topics=["A"])
    st["stages"]["retrieval"] = {"status": "failed", "attempts": 1}
    # The resume still has extraction to do, so a sweep's admissions get read.
    st["stages"]["extraction"] = {"status": "pending", "attempts": 0}
    conds = _CondLog()

    def inputs(store, topic):
        return all_topics_ok(store, topic) if topic == "A" else {}
    r = Recorder()
    once(FakeStore(st), r.job, inputs_fn=inputs, conditions=conds)
    assert r.calls[0]["as_of"] == date(2026, 10, 16)
    assert conds.calls == [("sweep", date(2026, 10, 16), ["A"]), ("sync", ["A"])]


def test_condition_step_is_off_on_a_site_without_its_table():
    class Store:
        db = object()

        def _all(self, sql, params=None):
            return [{"ok": False}]
    assert m._conditions_for(Store(), None) is None


def test_hand_run_script_takes_the_period_lock_and_refuses_when_it_is_held(monkeypatch, capsys):
    """Finding 6: the CLI holds the same lock as the monitor."""
    import importlib.util
    import sys as _sys
    spec = importlib.util.spec_from_file_location("wiley_evidence_run_cli", "scripts/wiley_evidence_run.py")
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    # A run starts only with a confirmed budget (21 Oct 2026).
    monkeypatch.setenv("WILEY_RUN_BUDGET_USD", "1")
    from app.services import llm_usage_logger as _ledger
    monkeypatch.setattr(_ledger, "spend_since", lambda since, **kw: 0.0)
    jobs = []

    async def job(*a, **k):
        jobs.append(a)
        return {"run_id": "r", "stages": {}}
    monkeypatch.setattr(cli.wes, "DbStore", lambda: object())
    monkeypatch.setattr(cli.wes, "run_evidence_job", job)
    FakeLock.log = []
    monkeypatch.setattr(m, "PeriodLock", held_lock)
    monkeypatch.setattr(_sys, "argv", ["wiley_evidence_run.py", "--period", "Q4 2026"])
    assert cli.main() == 2 and jobs == []
    assert "in progress" in capsys.readouterr().err
    monkeypatch.setattr(m, "PeriodLock", FakeLock)
    assert cli.main() == 0 and len(jobs) == 1
    assert FakeLock.log[-2:] == [("acquire", ("quarterly", "Q4 2026"), True), ("release", ("quarterly", "Q4 2026"))]


def test_lock_url_skips_pgbouncer_port(monkeypatch):
    """pgbouncer (6432) in transaction mode does not keep a session lock, so
    the lock connects on the direct port; WILEY_LOCK_DB_PORT overrides."""
    from app.config.settings import db_settings
    from app.services import wiley_condition_collection as wcc
    monkeypatch.delenv("WILEY_LOCK_DB_PORT", raising=False)
    monkeypatch.setattr(db_settings, "DB_PORT", "6432")
    assert wcc.advisory_lock_url().port == 5432
    monkeypatch.setattr(db_settings, "DB_PORT", "5433")
    assert wcc.advisory_lock_url().port == 5433
    monkeypatch.setenv("WILEY_LOCK_DB_PORT", "5544")
    assert wcc.advisory_lock_url().port == 5544


def test_real_advisory_lock_on_a_pgbouncer_site_uses_the_direct_port(monkeypatch):
    """With DB_PORT set to pgbouncer's port, the real lock still connects on
    5432 and still keeps a second holder out. Writes nothing."""
    from app.config.settings import db_settings
    monkeypatch.delenv("WILEY_LOCK_DB_PORT", raising=False)
    if str(db_settings.DB_PORT) != "5432":
        pytest.skip("this site's database is not on 5432")
    monkeypatch.setattr(db_settings, "DB_PORT", "6432")
    label = f"test-{uuid.uuid4().hex}"
    a, b = m.PeriodLock("test", label), m.PeriodLock("test", label)
    try:
        if not a.acquire():
            pytest.fail("a fresh key was already locked")
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"database not reachable: {e}")
    try:
        from sqlalchemy import text
        assert a._engine.url.port == 5432
        assert a._conn.execute(text("SELECT inet_server_port()")).scalar() == 5432
        assert b.acquire() is False
    finally:
        a.release()


def _real_job(ran):
    """The real run_evidence_job with stage functions that only record."""
    from app.services import wiley_evidence_search as wes

    def stage(n):
        def fn(cadence, period, topics, store, **k):
            ran.append((n, topics))
            return {}
        return fn
    fns = {n: stage(n) for n in wes.STAGES}

    async def job(cadence, period_label, *, topics=None, as_of=None, new_run=False, store=None,
                  retrospective=None):
        return await wes.run_evidence_job(cadence, period_label, topics=topics, as_of=as_of, new_run=new_run,
                                          store=store, stage_fns=fns, retrospective=retrospective)
    return job


def test_a_one_topic_run_on_a_six_topic_bundle_resumes_on_its_own_topic():
    """Checker, 19 Oct: wiley_pilot's shape. The bundle has six topics and the
    run covers only Quantum Advantage. The monitor passed the period's topics
    (or None), so run_evidence_job refused every resume until the run aged out."""
    six = ["Quantum Advantage", "B", "C", "D", "E", "F"]
    st = done_state(NOW - timedelta(days=1), as_of="2026-10-18", topics=["Quantum Advantage"])
    st["stages"]["retrieval"] = {"status": "failed", "attempts": 1}
    st["stages"]["judges"] = {"status": "pending"}
    st["stages"]["coverage"] = {"status": "pending"}
    ran = []
    store = FakeStore(st, [proto_row("Quantum Advantage", "qa1", "2026-10-18")])
    period = {"cadence": "quarterly", "period_label": "Q4 2026", "topics": six, "all_topics": True}
    res = once(store, _real_job(ran), periods=[period])
    assert res[0]["action"] == "resume" and not res[0].get("error"), res
    assert ran == [(n, ["Quantum Advantage"]) for n in ("retrieval", "judges", "coverage")]
    assert store.sections["evidence_run"]["topics"] == ["Quantum Advantage"]


def test_an_all_topics_run_resumes_on_all_topics():
    st = done_state(NOW - timedelta(days=1), as_of="2026-10-18", topics=None)
    st["stages"]["coverage"] = {"status": "failed", "attempts": 1}
    ran = []
    period = {"cadence": "quarterly", "period_label": "Q4 2026", "topics": ["A", "B"], "all_topics": False}
    res = once(FakeStore(st), _real_job(ran), periods=[period])
    assert res[0]["action"] == "resume" and not res[0].get("error"), res
    assert ran == [("coverage", None)]


def test_a_resume_whose_run_covers_a_topic_with_no_forecast_now_starts_afresh():
    st = done_state(NOW - timedelta(days=1), as_of="2026-10-18", topics=["A", "B"])
    st["stages"]["coverage"] = {"status": "failed", "attempts": 1}

    def inputs(store, topic):
        return all_topics_ok(store, topic) if topic == "A" else {}
    r = Recorder()
    res = once(FakeStore(st), r.job, inputs_fn=inputs)
    assert res[0]["action"] == "new" and "B" in res[0]["reason"]
    assert r.calls[0]["topics"] == ["A"] and r.calls[0]["new_run"] is True


# ---------------------------------------------------------------------------
# Review 3, group C
# ---------------------------------------------------------------------------

def test_a_newer_bundle_without_protocols_still_retires_the_old_periods_keywords():
    """Finding 15: Q1 2027 is saved but has no protocols yet. Q4 2026 is
    replaced, so its condition keywords stop; the monitor runs neither."""
    from datetime import datetime as dt

    class Facade:
        def get_forecast_topic_metadata(self, name):
            return {}

    class Db:
        facade = Facade()

    class Store:
        db = Db()

        def _all(self, sql, params=None):
            if "forecast_bundle_synthesis" in sql:
                return [{"cadence": "quarterly", "period_label": "Q4 2026", "topics": ["A"],
                         "created_at": dt(2026, 9, 21, tzinfo=timezone.utc)},
                        {"cadence": "quarterly", "period_label": "Q1 2027", "topics": ["A"],
                         "created_at": dt(2026, 12, 21, tzinfo=timezone.utc)}]
            if "to_regclass" in sql:
                return [{"ok": True}]
            if "DISTINCT cadence, period_label" in sql:
                return [{"cadence": "quarterly", "period_label": "Q4 2026"}]
            raise AssertionError(sql)

    class Conds(_CondLog):
        def __init__(self):
            super().__init__()
            self.active = None

        async def retire_replaced(self, active):
            self.active = list(active)
            return []
    conds = Conds()
    r = Recorder()
    res = run(m.run_once(store=Store(), job=r.job, now=NOW, lock_factory=FakeLock, hand_run_check=no_hand_runs,
                         inputs_fn=all_topics_ok, conditions=conds))
    assert conds.active == [("quarterly", "Q1 2027")]
    assert res == [] and r.calls == []


def test_period_lock_nests_within_a_run_but_not_across_runs():
    """Checker minor 3: the bundle build can hold the period lock around its
    whole evidence part while the controller takes it again per scenario.
    Another runner (a separate thread or task context) is still kept out.
    Real advisory lock on this site's database; writes nothing."""
    import threading
    label = f"test-{uuid.uuid4().hex}"
    try:
        outer = m.period_lock("test", label)
        held = outer.__enter__()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"database not reachable: {e}")
    try:
        assert held is True and m.period_lock_held_here("test", label)
        with m.period_lock("test", label) as inner:
            assert inner is True
        # The nested exit did not drop the outer hold.
        assert m.period_lock_held_here("test", label)
        seen = {}

        def other():
            with m.period_lock("test", label) as h:
                seen["held"] = h
            seen["here"] = m.period_lock_held_here("test", label)
        t = threading.Thread(target=other)
        t.start()
        t.join()
        assert seen == {"held": False, "here": False}
    finally:
        outer.__exit__(None, None, None)
    assert not m.period_lock_held_here("test", label)
    with m.period_lock("test", label) as again:
        assert again is True


def test_a_resumed_run_with_extraction_done_does_not_sweep_again():
    """Admissions made after a run's extraction finished are never read by
    that run and would block every build until the next fresh run."""
    st = done_state(NOW - timedelta(days=3), as_of="2026-10-16", topics=["A"])
    st["stages"]["retrieval"] = {"status": "failed", "attempts": 1}
    conds = _CondLog()

    def inputs(store, topic):
        return all_topics_ok(store, topic) if topic == "A" else {}
    r = Recorder()
    once(FakeStore(st), r.job, inputs_fn=inputs, conditions=conds)
    assert conds.calls == []


def test_an_approved_unsent_release_pauses_the_weekly_job(monkeypatch):
    """Review 6 (19 Oct 2026): a moving window would void an approval
    just before the scheduled send. The job waits until the send is out."""
    from app.tasks import wiley_evidence_monitor as m
    approved = {"status": "approved", "approved_by": "o", "approved_at": "2026-10-19T10:00:00+00:00"}
    unsent = {"release_approval": {"sends": []}}
    sent = {"release_approval": {"sends": [{"status": "sent"}]}}
    assert m.release_awaiting_send("quarterly", "Q4 2026", unsent, review=approved) == "release approved, awaiting send"
    assert m.release_awaiting_send("quarterly", "Q4 2026", sent, review=approved) is None
    assert m.release_awaiting_send("quarterly", "Q4 2026", unsent, review={"status": "needs_review"}) is None
    # No reader and no review: nothing is known to be approved, the job runs.
    assert m.release_awaiting_send("quarterly", "Q4 2026", unsent) is None
    # A reader that fails makes the job wait rather than guess.
    def boom(c, p):
        raise RuntimeError("db down")
    assert m.release_awaiting_send("quarterly", "Q4 2026", unsent, reader=boom).startswith("release approval state could not be read")


def test_a_running_bundle_build_holds_the_monitor_off_the_period():
    """Review 6: the build holds the period lock only around its
    assessments, so a build task in the task manager also blocks a tick."""
    class TM:
        def __init__(self, tasks):
            self.tasks = tasks

        def list_tasks(self):
            return list(self.tasks)

        def create_task(self, **kw):
            raise AssertionError("no job may start while a build runs")
    for name in ("wiley_bundle:quarterly", "regen_brief_stage:quarterly:Q4 2026:events"):
        r = Recorder()
        res = once(FakeStore(None), r.job, task_manager=TM([{"name": name, "status": "running"}]))
        assert res[0]["action"] == "skip" and "bundle build" in res[0]["reason"] and name in res[0]["reason"]
        assert r.calls == []
    # Finished builds, another cadence, and another period's stage do not count.
    tm = TM([{"name": "wiley_bundle:quarterly", "status": "completed"},
             {"name": "wiley_bundle:monthly", "status": "running"},
             {"name": "regen_brief_stage:quarterly:Q3 2026:events", "status": "pending"},
             {"name": "wiley_evidence_monitor:quarterly:Q4 2026", "status": "running"}])
    assert m.build_tasks_running(tm, "quarterly", "Q4 2026") == []
    assert m.build_tasks_running(None, "quarterly", "Q4 2026") == []


def test_a_topic_lock_shares_the_period_and_a_period_lock_covers_topic_calls(monkeypatch):
    """20 Oct 2026: five scenario assessments ran one at a time under the
    period lock (three hours). A topic-scoped lock takes the period shared
    and the topic exclusive; a period-wide holder covers nested topic
    calls; a topic holder does not pretend to hold the period."""
    from app.tasks import wiley_evidence_monitor as m
    taken = []

    class FakeLock:
        def __init__(self, cadence, period_label, topic=None):
            self.key = f"{cadence}|{period_label}" + (f"|{topic}" if topic else "")
            self.topic = topic
            self.held = False

        def acquire(self):
            self.held = True
            taken.append(("acquire", self.key))
            return True

        def release(self):
            taken.append(("release", self.key))
            self.held = False
    monkeypatch.setattr(m, "PeriodLock", FakeLock)
    with m.period_lock("quarterly", "Q4 2026", "Quantum") as held:
        assert held
        # The same topic again: re-entrant, no second session.
        with m.period_lock("quarterly", "Q4 2026", "Quantum") as again:
            assert again
        # Another topic: its own session.
        with m.period_lock("quarterly", "Q4 2026", "Patent Cliffs") as other:
            assert other
    assert taken == [("acquire", "quarterly|Q4 2026|Quantum"), ("acquire", "quarterly|Q4 2026|Patent Cliffs"),
                     ("release", "quarterly|Q4 2026|Patent Cliffs"), ("release", "quarterly|Q4 2026|Quantum")]
    taken.clear()
    with m.period_lock("quarterly", "Q4 2026") as held:
        assert held
        with m.period_lock("quarterly", "Q4 2026", "Quantum") as nested:
            assert nested  # the period-wide holder covers every topic
    assert taken == [("acquire", "quarterly|Q4 2026"), ("release", "quarterly|Q4 2026")]


def test_the_real_period_lock_keys_a_topic_under_its_period():
    from app.tasks.wiley_evidence_monitor import PeriodLock
    lk = PeriodLock("quarterly", "Q4 2026", "Quantum Advantage")
    assert lk.period_key == "quarterly|Q4 2026" and lk.key == "quarterly|Q4 2026|Quantum Advantage"
    assert PeriodLock("quarterly", "Q4 2026").key == "quarterly|Q4 2026"
    assert PeriodLock("quarterly", "Q4 2026", "  ").key == "quarterly|Q4 2026"
