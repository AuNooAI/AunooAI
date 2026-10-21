"""Review 6 (19 Oct 2026), group D: adopting a new forecast, the tracker's
unpaired retries, the build's evidence-id lists, writer omissions, the
legacy retry rule and the delivery render's single load.

Fakes stand in for the database, the models and the scorer; the code under
test (the tracker, the script, the supervisor, the delivery service) runs
for real. Nothing is written outside memory.
"""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import app.services.forecast_assessment_service as fas
import app.services.wiley_bundle_supervisor as wbs
import app.services.wiley_delivery_service as wds
import app.services.wiley_evidence_gates as gates
import app.services.wiley_publication as pub
import app.tasks.forecast_tracker_monitor as mon
from tests.test_wiley_supervisor_delivery_fixes import _assessment, _regen_setup

TOPIC = "Quantum Advantage"
OLD_RUN, NEW_RUN = "run-q4", "run-q1"
# The new forecast was made two days ago; the old one a quarter before.
NEW_DAY = (datetime.now(timezone.utc) - timedelta(days=2)).replace(tzinfo=None, microsecond=0)
OLD_DAY = NEW_DAY - timedelta(days=90)
NEW_ISO, OLD_ISO = NEW_DAY.date().isoformat(), OLD_DAY.date().isoformat()


# ── A fake site: two forecast runs, one live row ─────────────────────

class _Conn:
    def __init__(self, world):
        self.world = world

    def execute(self, stmt, params=None):
        sql = str(stmt)
        assert "FROM future_horizons_runs" in sql, sql
        runs = sorted((r for r in self.world["runs"].values() if r["topic"] == params["t"]),
                      key=lambda r: r["created_at"], reverse=True)
        row = (runs[0]["id"], runs[0]["created_at"]) if runs else None

        class R:
            def fetchone(self_inner):
                return row
        return R()

    def close(self):
        pass


def _site(monkeypatch, *, protocols=None, assess_raises=None, writes_row=True):
    world = {"runs": {OLD_RUN: {"id": OLD_RUN, "topic": TOPIC, "created_at": OLD_DAY},
                      NEW_RUN: {"id": NEW_RUN, "topic": TOPIC, "created_at": NEW_DAY}},
             "record": {"id": "a-q4", "run_id": OLD_RUN, "topic": TOPIC},
             "assess_calls": [], "locks": []}

    class F:
        def get_latest_forecast_assessment_by_topic(self, t):
            return dict(world["record"]) if t == TOPIC else {}

        def get_future_horizons_analysis(self, rid):
            return dict(world["runs"].get(rid) or {})

        def get_forecast_topic_delivery_configs(self):
            return [{"topic": TOPIC, "cadence": "quarterly"}]

    class D:
        facade = F()

        def _temp_get_connection(self):
            return _Conn(world)

    db = D()
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: db)
    monkeypatch.setattr(fas, "_load_deck_overlay", lambda t: {})
    monkeypatch.setattr(fas, "_wiley_protocols_for", lambda names, c, p: protocols)

    async def _assess_run(run_id, **kw):
        world["assess_calls"].append((run_id, kw))
        if assess_raises:
            raise assess_raises
        if writes_row:
            world["record"] = {"id": "a-q1", "run_id": run_id, "topic": TOPIC}
        return {"id": "a-q1"}
    monkeypatch.setattr(fas, "assess_run", _assess_run)

    class _Lock:
        def __init__(self, topic):
            world["locks"].append(topic)

        def acquire(self):
            return True

        def release(self, *a, **k):
            pass
    monkeypatch.setattr(mon, "_TopicLock", _Lock)
    monkeypatch.setattr(mon, "_busy_task_for", lambda topic, own: None)
    return world, db


def _protocols(forecast_date, window=None):
    window = window or (NEW_ISO, (NEW_DAY.date() + timedelta(days=7)).isoformat())
    return {f"S{i}": {"forecast_date": forecast_date, "window": {"start": window[0], "as_of": window[1]},
                      "conditions": []} for i in (1, 2)}


# ── Adopting a new forecast ──────────────────────────────────────────

def test_the_newer_run_is_found_and_an_older_one_is_not(monkeypatch):
    world, db = _site(monkeypatch)
    assert mon.newer_forecast_run(db, TOPIC) == NEW_RUN
    world["runs"][NEW_RUN]["created_at"] = OLD_DAY - timedelta(days=1)   # older than the record's run
    assert mon.newer_forecast_run(db, TOPIC) is None


def test_adopting_before_the_period_has_protocols_reads_from_the_forecast_date(monkeypatch):
    """A new period has no protocols yet: they are built from the topic's
    newest live row, so adoption writes that row first, with no carry-over."""
    world, _db = _site(monkeypatch, protocols=None)
    out = asyncio.run(mon.adopt_new_forecast(TOPIC, cadence="quarterly", period_label="Q1 2027",
                                             adopted_by="test"))
    assert out["status"] == "adopted" and out["run_id"] == NEW_RUN and out["live_id"] == "a-q1"
    assert out["superseded_run_id"] == OLD_RUN and out["superseded_assessment_id"] == "a-q4"
    (run_id, kw), = world["assess_calls"]
    assert run_id == NEW_RUN and kw["mode"] == "live" and kw["full_window"] is True
    assert kw["carry_over"] is None and kw["protocols"] is None and kw["require_protocols"] is False
    assert kw["window"] == (NEW_DAY.date(), datetime.now(timezone.utc).date())
    adopted = kw["summary_extra"]["adopted_forecast"]
    assert adopted["superseded_run_id"] == OLD_RUN and adopted["period_label"] == "Q1 2027"
    # The monitor counts the row as fresh, not as a live row missing its placebo.
    assert "placebo_skipped" in kw["summary_extra"]
    assert world["locks"] == [TOPIC]


def test_adoption_uses_protocols_built_for_the_new_forecast(monkeypatch):
    world, _db = _site(monkeypatch, protocols=_protocols(NEW_ISO))
    out = asyncio.run(mon.adopt_new_forecast(TOPIC, NEW_RUN, cadence="quarterly", period_label="Q1 2027",
                                             adopted_by="test"))
    (_rid, kw), = world["assess_calls"]
    assert kw["require_protocols"] is True and kw["protocols"]
    week = NEW_DAY.date() + timedelta(days=7)
    assert kw["window"] == (NEW_DAY.date(), week)
    assert out["window"] == {"start": NEW_ISO, "as_of": week.isoformat()} and out["protocols_used"] is True


def test_a_period_built_on_the_old_forecast_is_never_switched(monkeypatch):
    """Protocols written for the old forecast mean the period is under way on
    it: no mid-period swap, and nothing is scored."""
    world, _db = _site(monkeypatch, protocols=_protocols(OLD_ISO))
    with pytest.raises(mon.AdoptionRefused, match=f"built for the forecast of {OLD_ISO}"):
        asyncio.run(mon.adopt_new_forecast(TOPIC, NEW_RUN, cadence="quarterly", period_label="Q4 2026",
                                           adopted_by="test"))
    assert world["assess_calls"] == []


def test_an_older_or_current_run_is_refused(monkeypatch):
    _world, db = _site(monkeypatch)
    with pytest.raises(mon.AdoptionRefused, match="already the run of record"):
        mon.adoption_plan(db, TOPIC, OLD_RUN, cadence="quarterly", period_label="Q1 2027")
    _world["runs"]["run-older"] = {"id": "run-older", "topic": TOPIC, "created_at": OLD_DAY - timedelta(days=9)}
    with pytest.raises(mon.AdoptionRefused, match="not newer"):
        mon.adoption_plan(db, TOPIC, "run-older", cadence="quarterly", period_label="Q1 2027")


def test_nothing_to_adopt_is_reported_as_current(monkeypatch):
    world, _db = _site(monkeypatch)
    del world["runs"][NEW_RUN]
    out = asyncio.run(mon.adopt_new_forecast(TOPIC, cadence="quarterly", period_label="Q1 2027",
                                             adopted_by="test"))
    assert out == {"topic": TOPIC, "status": "current", "run_id": OLD_RUN} and world["assess_calls"] == []


def test_an_adoption_whose_row_is_not_the_newest_fails_loudly(monkeypatch):
    _site(monkeypatch, writes_row=False)
    with pytest.raises(RuntimeError, match="still run run-q4"):
        asyncio.run(mon.adopt_new_forecast(TOPIC, NEW_RUN, cadence="quarterly", period_label="Q1 2027",
                                           adopted_by="test"))


def test_the_build_adopts_keeps_or_stops(monkeypatch):
    # Adopted.
    world, _db = _site(monkeypatch)
    out = asyncio.run(mon.adopt_new_forecasts_for_build("quarterly", "Q1 2027", [TOPIC]))
    assert [r["run_id"] for r in out["adopted"]] == [NEW_RUN] and not out["failed"]
    # Kept: the period's protocols are the old forecast's.
    _site(monkeypatch, protocols=_protocols(OLD_ISO))
    out = asyncio.run(mon.adopt_new_forecasts_for_build("quarterly", "Q4 2026", [TOPIC]))
    assert out["adopted"] == [] and OLD_ISO in out["kept"][0]
    # Failed: the build stops before it reads any item.
    _site(monkeypatch, assess_raises=RuntimeError("scorer down"))

    def _no_items(*a, **k):
        raise AssertionError("the build read its items after a failed adoption")
    monkeypatch.setattr(wds, "_resolve_items", _no_items)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds._run_synthesis_pipeline("quarterly", updates_only=False,
                                                when=datetime(2027, 1, 2, tzinfo=timezone.utc),
                                                progress_callback=None))
    assert "could not be adopted" in ei.value.findings[0]["finding"]
    assert "scorer down" in ei.value.findings[0]["finding"]
    # Off by env: nothing is looked at.
    monkeypatch.setenv("WILEY_ADOPT_NEW_FORECAST_IN_BUILD", "0")
    assert asyncio.run(mon.adopt_new_forecasts_for_build("quarterly", "Q1 2027", [TOPIC])) == {
        "adopted": [], "kept": [], "failed": []}


# ── The tick: the refusal names the path; unpaired retries are capped ─

def test_the_tick_refusal_names_the_adoption_path(monkeypatch):
    from tests.test_forecast_tracker_scheduling import BUNDLE, RUN_NEW, RUN_OLD, TOPIC as T, _drive, _row
    record = {"id": "a1", "run_id": RUN_OLD, "topic": T}
    _drive(monkeypatch, runs=[_row(topic=T, id=RUN_NEW, created_at=datetime.now(timezone.utc))],
           assessments_by_run={RUN_OLD: datetime.now(timezone.utc) - timedelta(days=40)},
           records={T: record}, bundles={T: BUNDLE})
    reason = mon._status["last_results"][0]["reason"]
    assert "--adopt-new-forecast" in reason and "next period's bundle build" in reason


def test_an_unpaired_live_row_is_rescheduled_a_bounded_number_of_times(monkeypatch):
    """The placebo half keeps failing after the live row saved. Each retry
    wrote another live row, every 6 hours, with no end."""
    from tests.test_forecast_tracker_scheduling import RUN_NEW, TOPIC as T, _drive, _row, _scheduled_run_ids
    mon._UNPAIRED_STREAK.clear()
    yesterday = datetime.now(timezone.utc) - timedelta(days=1)
    runs = [_row(topic=T, id=RUN_NEW, created_at=datetime.now(timezone.utc))]
    scheduled = []
    for _ in range(mon.REFUSAL_ESCALATE_AFTER + 2):
        tm, _ = _drive(monkeypatch, runs=runs, assessments_by_run={RUN_NEW: yesterday}, unpaired={RUN_NEW})
        scheduled.append(_scheduled_run_ids(tm))
    assert scheduled == [[RUN_NEW]] * mon.REFUSAL_ESCALATE_AFTER + [[], []]
    assert "no placebo partner" in mon._status["last_error"]
    # A paired row clears the count.
    _drive(monkeypatch, runs=runs, assessments_by_run={RUN_NEW: yesterday})
    assert RUN_NEW not in mon._UNPAIRED_STREAK
    # And a run due by age is scheduled whatever the count was.
    mon._UNPAIRED_STREAK[RUN_NEW] = 99
    tm, _ = _drive(monkeypatch, runs=runs, unpaired={RUN_NEW},
                   assessments_by_run={RUN_NEW: datetime.now(timezone.utc) - timedelta(days=40)})
    assert _scheduled_run_ids(tm) == [RUN_NEW] and RUN_NEW not in mon._UNPAIRED_STREAK


# ── The script's --adopt-new-forecast ────────────────────────────────

def _script():
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "scripts", "wiley_recover_and_assess.py")
    spec = importlib.util.spec_from_file_location("wiley_recover_and_assess_g6", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_period_label_shape_check():
    s = _script()
    assert s.period_label_ok("quarterly", "Q1 2027") and not s.period_label_ok("quarterly", "2027-Q1")
    assert s.period_label_ok("monthly", "January 2027") and not s.period_label_ok("monthly", "Jan 2027")


def test_the_script_plans_then_adopts_under_its_own_lock(monkeypatch):
    s = _script()
    world, db = _site(monkeypatch)
    plan = asyncio.run(s.run_assess(db, [TOPIC], window=None, cadence="quarterly", period_label="Q1 2027",
                                    apply=False, adopt=True, log=lambda *a: None))
    got = plan["topics"][TOPIC]
    assert got["status"] == "would_adopt" and got["run_id"] == NEW_RUN and got["window"][0] == NEW_ISO
    assert world["assess_calls"] == []

    held = []

    class _Lock:
        def __init__(self, name):
            self.name = name

        def acquire(self):
            held.append(self.name)
            return True

        def release(self):
            pass
    out = asyncio.run(s.run_assess(db, [TOPIC], window=None, cadence="quarterly", period_label="Q1 2027",
                                   apply=True, adopt=True, log=lambda *a: None, lock_factory=_Lock))
    assert out["topics"][TOPIC]["status"] == "adopted" and held == [TOPIC]
    # run_assess held the lock, so the adoption took none of its own.
    assert world["locks"] == []
    assert world["assess_calls"][0][1]["summary_extra"]["adopted_forecast"]["adopted_by"] == \
        "cli:wiley_recover_and_assess"


# ── Evidence-id lists follow the text they belong to ─────────────────

def test_overview_ids_are_replaced_only_by_a_fresh_unlocked_overview():
    reply = {"strategic_overview": "New.", "evidence_ids": ["E12", 40, None, " "]}
    assert wbs._overview_evidence_ids(True, reply, []) == ["E12", "40"]
    assert wbs._overview_evidence_ids(False, {"strategic_overview": "Cached."}, []) is None   # cached payload
    assert wbs._overview_evidence_ids(True, reply, ["strategic_overview"]) is None           # locked text
    assert wbs._overview_evidence_ids(True, {"strategic_overview": "New.", "evidence_ids": "E1"}, []) == []


def test_regenerate_cross_topic_saves_the_overviews_ids(monkeypatch):
    reply = {"strategic_overview": "New overview.", "cross_cutting_themes": [{"title": "T2"}],
             "executive_decision_framework": {"rows": [1]}, "evidence_ids": ["E7", "E9"]}
    saved, _a = _regen_setup(monkeypatch, reply)
    asyncio.run(wbs._regenerate_stage_body(cadence="quarterly", period_label="Q4 2026", stage="cross_topic"))
    assert saved["bundle"][-1]["strategic_overview_evidence_ids"] == ["E7", "E9"]


def test_regenerate_expert_commentary_saves_its_ids(monkeypatch):
    saved, _a = _regen_setup(monkeypatch, {"commentary": "A new view.", "evidence_ids": ["E3"]})
    import app.services.wiley_humanizer as wh
    monkeypatch.setattr(wh, "humanize_enabled", lambda: False)

    async def _same(text, *a, **k):
        return {"text": text, "changed": False}
    monkeypatch.setattr(wh, "strip_forecast_verdicts", _same)
    asyncio.run(wbs._regenerate_stage_body(cadence="quarterly", period_label="Q4 2026",
                                           stage="expert_commentary"))
    assert saved["bundle"][-1]["expert_commentary"] == "A new view."
    assert saved["bundle"][-1]["expert_commentary_evidence_ids"] == ["E3"]


# ── A scenario the recommendations writer left out ───────────────────

def test_a_left_out_scenario_is_found_forced_and_named(monkeypatch):
    import app.services.forecast_narrative as fn
    monkeypatch.setattr(fn, "_persist_summary_key", lambda *a, **k: None)
    monkeypatch.setattr(fn, "_persist_scenario_synthesis", lambda *a, **k: None)
    a = _assessment()
    for v in a["scenario_verdicts"]:
        v["synthesis"] = {"key_signals": ["k"], "strategic_imperative": "Old", "assessment_version": "v1"}
    items = [(a, None, None)]
    reply = {"recommendations": [{"headline": "r"}],
             "scenario_imperatives": [{"scenario": "S1", "imperative": "New", "key_signals": ["k2"]}]}
    assert wbs._persist_recommendations(None, items, "Quantum", reply, version="v2")
    assert wbs.writer_omissions(items) == [("Quantum", "S2")]
    # The next build sends the topic back to the writer, even though the
    # emptied record carries the current version.
    forced = wbs._stale_prose_targets(items, {}, [], {"topic_versions": {"Quantum": "v2"}})
    assert forced.get("recommendations") == {"Quantum"}
    # The bundle cannot read as ready while the gap stands.
    st = wbs.bundle_state_from({"scenarios": [{"topic": "Quantum", "scenario": "S1", "state": "ready"}],
                                "writer_omissions": ["Quantum / S2"]})
    assert st["state"] == "qualified" and "Quantum / S2" in st["qualified_because"][0]


def test_the_freeze_names_a_left_out_scenario(monkeypatch):
    from tests.test_wiley_supervisor_delivery_fixes import _freeze_setup
    a = _assessment()
    a["scenario_verdicts"][1]["synthesis"] = {"key_signals": [], "strategic_imperative": "",
                                              "assessment_version": "v2", "evidence_ids": []}
    items = [(a, None, None)]
    db, written = _freeze_setup(monkeypatch, items, {})
    snap = wbs.freeze_publication(db, "quarterly", "Q4 2026",
                                  actx={"assessments": {}, "stale": {}, "freshness_checked": True})
    assert snap["writer_omissions"] == ["Quantum / S2"]
    assert any("Quantum / S2: the recommendations writer gave no key signals" in x for x in snap["limits"])
    assert pub.snapshot_problems(snap) == []


# ── The legacy retry rule never counts a budget stop ─────────────────

def test_a_legacy_budget_block_is_not_retried():
    legacy = {"terminal_state": "blocked",
              "reasons": ["the challenge lane was not run: the query budget was spent"]}
    assert wbs._transient_block(legacy) is False
    assert wbs._transient_block({**legacy, "reasons": ["the challenge lane was not run: timeout"]}) is True
    # A flag of the wrong type is no flag: the reason text decides.
    assert wbs._transient_block({**legacy, "retryable": "yes"}) is False
    assert wbs._transient_block({"terminal_state": "blocked", "reasons": "protocol build failed: x"}) is True
    assert wbs._transient_block({"terminal_state": "blocked", "reasons": {"bad": "shape"}}) is False


# ── The render reuses the gates' load ────────────────────────────────

def test_the_render_uses_the_load_the_gates_ran_on(monkeypatch):
    payload = {"x": 1}
    inp = {"synth": {"payload": payload, "locked_keys": []}, "payload": payload, "items": [],
           "events_by_topic": {}}
    seen = {}

    def _no_load(*a, **k):
        raise AssertionError("the period was loaded again")
    monkeypatch.setattr(gates, "_load_inputs", _no_load)

    async def _ctx(db, c, p, items):
        return {"assessments": {}, "stale": {}, "freshness_checked": True}

    def _freeze(db, c, p, **kw):
        seen.update(kw)
        return {"hash": "h"}
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: None)
    monkeypatch.setattr(wbs, "_assessment_context", _ctx)
    monkeypatch.setattr(wbs, "freeze_publication", _freeze)
    monkeypatch.setattr(wds, "_saved_runs", lambda c, items: {})
    monkeypatch.setattr(wds, "_saved_eos", lambda db, items, prior=None: {})
    fp = wds._GatedFingerprint({"hash": "e", "brief_key": "K"})
    fp.inputs = inp
    snap, refrozen = asyncio.run(wds._publication_for_render("quarterly", "Q4 2026", fp))
    assert refrozen and seen["inputs"] is inp and seen["brief_key"] == "K"


def test_after_a_freeze_one_load_rekeys_and_an_edit_in_between_is_refused(monkeypatch):
    payload = {"strategic_overview": "Checked."}
    inp = {"synth": {"payload": payload, "locked_keys": []}, "payload": payload, "items": [],
           "events_by_topic": {}}
    loads = []

    def _load(c, p, **k):
        loads.append(1)
        return inp
    monkeypatch.setattr(gates, "_load_inputs", _load)
    monkeypatch.setattr(gates, "deck_overlays", lambda items: {})
    monkeypatch.setattr(gates, "evidence_fingerprint",
                        lambda c, p, inputs=None, **k: {"hash": "e", "render_hash": "r2"})
    key = wds._brief_key(inp["synth"], [])
    fp = wds._fingerprint_after_freeze("quarterly", "Q4 2026", {"hash": "e", "brief_key": key})
    assert loads == [1] and fp["render_hash"] == "r2" and fp["brief_key"] == key and fp.inputs is inp
    payload["strategic_overview"] = "Edited while the freeze ran."
    with pytest.raises(wbs.BundleRequiresReviewError, match="changed while the publication was frozen"):
        wds._fingerprint_after_freeze("quarterly", "Q4 2026", {"hash": "e", "brief_key": key})
