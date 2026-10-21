"""Review 3 (19 Oct 2026), group D: the bundle build, delivery and routes.

Pure: fakes stand in for the database and the controller; the code under
test is the real supervisor, delivery service, gates and renderers.
"""
import asyncio

import pytest

import app.services.wiley_bundle_supervisor as wbs
import app.services.wiley_delivery_service as wds
import app.services.wiley_evidence_gates as gates
import app.services.wiley_publication as pub
from tests.test_wiley_evidence_gates import _cached_setup, _event, _link, _pipeline_stubs, _stamped
from tests.test_wiley_supervisor_delivery_fixes import _Facade2, _assessment, _regen_setup

_REAL_PUBLICATION_FOR_RENDER = wds._publication_for_render
_REAL_ASSESSMENT_CONTEXT = wbs._assessment_context


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    monkeypatch.setitem(wbs._ORG_CONTEXT_CACHE, "v", {})
    monkeypatch.setattr(gates, "_source_topic", lambda name: None)

    async def _no_narrative_findings(c, p):
        return []
    monkeypatch.setattr(wbs, "narrative_gate_findings", _no_narrative_findings)


# ── Blocker: a cached deck never stops the build that would rewrite it ──

def test_a_stale_cached_deck_runs_the_build_and_the_download_still_refuses(tmp_path, monkeypatch):
    """A deck is cached; the saved snapshot is no longer current (a new
    assessment version). The build job runs the pipeline instead of refusing
    on the old prose. The download path refreezes and shows the refusal."""
    when = _cached_setup(tmp_path, monkeypatch, [])
    monkeypatch.setattr(wds, "_publication_for_render", _REAL_PUBLICATION_FOR_RENDER)
    froze = []

    def _freeze(*a, **k):
        froze.append(k.get("frozen_by"))
        raise pub.PublicationError(["Quantum: topic_briefing was written against assessment version v1, "
                                    "and the current version is v2"])
    monkeypatch.setattr(wbs, "freeze_publication", _freeze)
    monkeypatch.setattr(wds, "_saved_runs", lambda c, items: {})
    monkeypatch.setattr(wds, "_saved_eos", lambda db, items, prior=None: {})
    ran = []

    async def _pipeline(cadence, **kw):
        ran.append(cadence)
        raise RuntimeError("writers ran")
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)

    with pytest.raises(RuntimeError, match="writers ran"):
        asyncio.run(wds.generate_bundle("quarterly", when=when))
    # The build never refroze the old prose; it went to the writers.
    assert ran == ["quarterly"] and froze == []

    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when, from_saved=True))
    assert "written against assessment version v1" in ei.value.findings[0]["finding"]
    assert froze == ["export"] and ran == ["quarterly"]


# ── Major: a later scenario's research can make an earlier one stale ────

def _world_setup(monkeypatch, *, bump_forever=False):
    """S1 and S2 in one topic. Running S2 adds evidence to S1 (its research
    judges new events against every scenario). With ``bump_forever`` every
    run of either scenario moves the other's evidence on."""
    world = {"S1": "h1", "S2": "h1"}
    records: dict = {"Quantum": {}}
    calls = []
    n = {"bump": 0}

    class _C:
        @staticmethod
        async def assess_scenario(cadence, period_label, topic, scenario):
            calls.append(scenario)
            records["Quantum"][scenario] = {"assessment_version": f"run-{len(calls)}", "terminal_state": "ready",
                                            "evidence_hash": world[scenario], "written_at": f"t{len(calls)}",
                                            "argument": None, "counts": {}}
            other = "S1" if scenario == "S2" else "S2"
            if scenario == "S2" and n["bump"] == 0 or bump_forever:
                n["bump"] += 1
                world[other] = f"h{n['bump'] + 1}"
            return {"terminal_state": "ready", "reasons": []}

    class _Reader:
        def __init__(self, db, c, p):
            pass

        def run(self, run_id):
            return {"config": {"recorded_inputs": {}}}

        def events(self, topic):
            return []

        def capture_text(self, cap):
            return None

    class D:
        facade = _Facade2(records)
    monkeypatch.setattr(wbs, "_controller", lambda: _C)
    monkeypatch.setattr(wbs, "_EvidenceReader", _Reader)
    # The evidence hash the controller would give each scenario's pack now.
    monkeypatch.setattr(wbs, "current_evidence_hash",
                        lambda rec, run, events, cap: world[rec["scenario_name"]]
                        if rec.get("scenario_name") else None)
    monkeypatch.setattr(wbs, "_pre_controller_findings", lambda db, c, p, items: [])
    refreshed = []

    async def _refresh(db, c, p, topics):
        refreshed.append(list(topics))
        return []
    monkeypatch.setattr(wbs, "_refresh_after_controller", _refresh)
    monkeypatch.delenv("WILEY_ASSESS_IN_BUILD", raising=False)
    # Records carry their scenario name, as the controller writes them.
    orig = _C.assess_scenario

    async def _named(cadence, period_label, topic, scenario):
        out = await orig(cadence, period_label, topic, scenario)
        records["Quantum"][scenario]["scenario_name"] = scenario
        return out
    _C.assess_scenario = staticmethod(_named)
    return calls, D(), refreshed


def test_a_scenario_made_stale_by_a_later_run_is_assessed_again(monkeypatch):
    calls, db, refreshed = _world_setup(monkeypatch)
    out = asyncio.run(wbs._prepare_assessments(db, "quarterly", "Q4 2026", [(_assessment(), None, None)]))
    # S1, S2, then S1 again because S2's research moved S1's evidence.
    assert calls == ["S1", "S2", "S1"]
    assert out["stale"] == {} and out["controller"] == "ran" and out["controller_passes"] == 2
    assert out["controller_notes"] == []
    # Coverage and extraction were brought up to date after each pass.
    assert refreshed == [["Quantum"], ["Quantum"]]


def test_scenarios_that_keep_going_stale_stop_at_the_pass_limit_and_say_so(monkeypatch):
    calls, db, _r = _world_setup(monkeypatch, bump_forever=True)
    out = asyncio.run(wbs._prepare_assessments(db, "quarterly", "Q4 2026", [(_assessment(), None, None)]))
    assert out["controller_passes"] == wbs.ASSESS_MAX_PASSES
    assert out["stale"], "the last pass still leaves a scenario stale"
    assert any("still stale after 3 controller pass(es)" in n for n in out["controller_notes"])


# ── A failed assessment read stops before any writer ─────────────────

def test_a_failed_assessment_read_stops_the_build_before_any_writer(monkeypatch):
    agent_calls = []
    _pipeline_stubs(monkeypatch, [], agent_calls)

    class _C:
        @staticmethod
        def assess_scenario(*a):
            pytest.fail("no controller run on a failed read")
    monkeypatch.setattr(wbs, "_controller", lambda: _C)

    def _boom(db, c, p):
        raise wbs.AssessmentsUnreadable("OperationalError: connection reset")
    monkeypatch.setattr(wbs, "_load_assessments", _boom)
    stages = []
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        async def _run():
            async for u in wbs.run_pipeline([(_assessment(), None, None)], cadence="quarterly",
                                            period_label="Q4 2026", eos_per_topic={}):
                stages.append((u.get("stage"), u.get("status")))
        asyncio.run(_run())
    assert "could not be read" in ei.value.findings[0]["finding"]
    assert ("assessments", "failed") in stages and agent_calls == []


def test_regenerate_on_a_failed_assessment_read_writes_nothing(monkeypatch):
    saved, a = _regen_setup(monkeypatch, {"lede": "New lede."})
    monkeypatch.setattr(wbs, "_assessment_context", _REAL_ASSESSMENT_CONTEXT)

    def _boom(db, c, p):
        raise wbs.AssessmentsUnreadable("OperationalError: connection reset")
    monkeypatch.setattr(wbs, "_load_assessments", _boom)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wbs._regenerate_stage_body(cadence="quarterly", period_label="Q4 2026", stage="briefing"))
    assert "could not be read" in ei.value.findings[0]["finding"]
    assert saved == {"summary": [], "synthesis": [], "bundle": []}
    assert a["summary"]["topic_briefing"] == {"lede": "Saved lede."}


# ── The controller's own work reaches what the gates read ────────────

def test_after_the_controller_extraction_reruns_for_new_protocols_and_coverage_is_rewritten(monkeypatch):
    import app.services.wiley_evidence_search as wes
    import app.services.wiley_event_extraction as wee
    ec = {"Quantum": {"window": {"start": "2026-09-21", "as_of": "2026-10-15"}, "source_topics": ["Quantum"],
                      "protocol_versions": {"S1": 1}},
          "Other": {"window": {"start": "2026-09-21", "as_of": "2026-10-15"}, "source_topics": ["Other"],
                    "protocol_versions": {"S1": 1}}}
    protocols = {"Quantum": {"S1": {"version": 1}, "S2": {"version": 1}},   # S2 built by the controller
                 "Other": {"S1": {"version": 1}}}

    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {"extraction_coverage": ec}}

    class D:
        facade = F()
    did = {"extract": [], "coverage": 0}

    async def _extract(*, cadence, period_label, topics, **kw):
        did["extract"].append(list(topics))
        return {}

    def _coverage(c, p, **kw):
        did["coverage"] += 1
        return {}
    monkeypatch.setattr(wes, "latest_protocols", lambda c, p, **kw: protocols)
    monkeypatch.setattr(wes, "coverage_by_scenario", _coverage)
    monkeypatch.setattr(wee, "run_event_extraction", _extract)
    notes = asyncio.run(wbs._refresh_after_controller(D(), "quarterly", "Q4 2026", ["Quantum", "Other"]))
    assert notes == [] and did == {"extract": [["Quantum"]], "coverage": 1}

    # A failed step is named, never silent.
    def _fail(c, p, **kw):
        raise RuntimeError("db down")
    monkeypatch.setattr(wes, "coverage_by_scenario", _fail)
    notes = asyncio.run(wbs._refresh_after_controller(D(), "quarterly", "Q4 2026", ["Other"]))
    assert len(notes) == 1 and "coverage was not rewritten" in notes[0]


def test_no_paid_controller_run_when_the_extraction_record_is_missing(monkeypatch):
    import app.services.wiley_event_extraction as wee
    calls = []

    class _C:
        @staticmethod
        async def assess_scenario(c, p, topic, scenario):
            calls.append(scenario)

    class D:
        facade = _Facade2({})
    monkeypatch.setattr(wbs, "_controller", lambda: _C)
    for name in ("audit_merged_links_for_bundle", "audit_duplicate_decisions", "audit_link_registry"):
        monkeypatch.setattr(wee, name, lambda c, p: [])
    monkeypatch.delenv("WILEY_ASSESS_IN_BUILD", raising=False)
    out = asyncio.run(wbs._prepare_assessments(D(), "quarterly", "Q4 2026", [(_assessment(), None, None)]))
    assert calls == [] and out["controller"] == "held_by_gate"
    assert "no extraction coverage record" in out["controller_notes"][0]


# ── Retry decided by the controller's flag ───────────────────────────

def test_the_controllers_retryable_flag_decides_a_retry():
    blocked = {"terminal_state": "blocked", "reasons": ["research run r1: 3 of 5 extraction batches failed"]}
    assert wbs._transient_block(blocked) is True                          # legacy record: reason text
    assert wbs._transient_block({**blocked, "retryable": False}) is False
    assert wbs._transient_block({"terminal_state": "blocked", "reasons": ["link judging failed"],
                                 "retryable": True}) is True
    assert wbs._transient_block({"terminal_state": "ready", "retryable": True}) is False


# ── Locked text from an older assessment version is disclosed ────────

def test_a_carried_lock_keeps_the_version_it_was_written_against():
    stamps = wbs._with_stamp({"exec_summary": "v1"}, "exec_summary", "v1", ["exec_summary.signoff"])
    assert stamps[wbs.CARRIED_VERSIONS_KEY] == {"exec_summary.signoff": "v1"}
    # The controller re-ran: V2. The locked sign-off is still V1 text.
    stamps = wbs._with_stamp(stamps, "exec_summary", "v2", ["exec_summary.signoff"])
    assert stamps["exec_summary"] == "v2" and stamps[wbs.CARRIED_VERSIONS_KEY] == {"exec_summary.signoff": "v1"}
    old = wbs.stale_carried_locks([], {"assessment_versions": stamps}, {}, "v2")
    assert old == [{"where": "bundle", "path": "exec_summary.signoff", "written_against": "v1", "current": "v2"}]
    # Unlocked: the record goes with it.
    stamps = wbs._with_stamp(stamps, "exec_summary", "v2", [])
    assert wbs.CARRIED_VERSIONS_KEY not in stamps and wbs.CARRIED_KEY not in stamps


def test_a_bundle_carrying_older_locked_text_is_qualified_not_ready():
    snap = {"scenarios": [{"topic": "T", "scenario": "S1", "state": "ready"}]}
    assert wbs.bundle_state_from(snap)["state"] == "ready"
    snap["carried_locks_older"] = [{"where": "T", "path": "topic_briefing.lede", "written_against": "v1",
                                    "current": "v2"}]
    st = wbs.bundle_state_from(snap)
    assert st["state"] == "qualified" and "topic_briefing.lede" in st["qualified_because"][0]


# ── Approval and send re-check the frozen assessments' evidence ──────

def test_approval_and_send_refuse_a_ready_assessment_whose_evidence_moved(monkeypatch):
    world = {"S1": "h1", "S2": "h1"}
    records = {"Quantum": {n: {"assessment_version": f"run-{n}", "terminal_state": "ready", "evidence_hash": "h1",
                               "scenario_name": n, "written_at": "t"} for n in ("S1", "S2")}}

    class _Reader:
        def __init__(self, db, c, p):
            pass

        def run(self, run_id):
            return {"config": {"recorded_inputs": {}}}

        def events(self, topic):
            return []

        def capture_text(self, cap):
            return None

    class D:
        facade = _Facade2(records)
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    monkeypatch.setattr(wbs, "_EvidenceReader", _Reader)
    monkeypatch.setattr(wbs, "current_evidence_hash", lambda rec, run, ev, cap: world[rec["scenario_name"]])
    snap = {"scenarios": [{"topic": "Quantum", "scenario": "S1", "state": "ready"},
                          {"topic": "Quantum", "scenario": "S2", "state": "blocked"}]}
    items = [(_assessment(), None, None)]
    assert asyncio.run(wds.frozen_stale_problems("quarterly", "Q4 2026", snap, items)) == []
    # An event behind both scenarios was revised after the freeze.
    world.update(S1="h2", S2="h2")
    out = asyncio.run(wds.frozen_stale_problems("quarterly", "Q4 2026", snap, items))
    # Only the frozen ready one matters; the blocked one cannot be approved anyway.
    assert len(out) == 1 and out[0].startswith("Quantum / S1: the assessment is older than its evidence")


# ── Every format resolves the evidence ids it prints ─────────────────

def _cited_snapshot():
    e = _stamped(_event(1, [_link("S1")]))
    e["source_urls"] = ["https://example.org/a"]
    e["date_basis"] = "article"
    line = "Quantum — S1: Assessment ready."
    return {"hash": "x", "period_label": "Q4 2026", "cadence": "quarterly",
            "scenarios": [{"topic": "Quantum", "scenario": "S1", "state": "ready", "line": line,
                           "argument_lines": ["Quantum — S1 · What changed (premise; E1, E9): text"],
                           "evidence_ids": ["E1", "E9"]}],
            "events_by_topic": {"Quantum": [e]}}


def test_the_evidence_index_resolves_each_cited_id_and_names_a_missing_one():
    from app.services.wiley_evidence_state import evidence_index_lines
    lines = evidence_index_lines(_cited_snapshot())
    assert lines[0] == ("E1: Actor1 did thing 1 (reported 2026-10-01) · Quantum. Source: https://example.org/a. "
                        "Passage: “the source states it”")
    assert lines[1].startswith("E9: not among the events this publication froze")


def test_the_evidence_index_resolves_a_cited_event_outside_the_deck():
    """A cited event the deck left out resolves from the snapshot's
    cited_events; a deck event with the same id still wins."""
    from app.services.wiley_evidence_state import evidence_index_lines
    snap = _cited_snapshot()
    off = _stamped(_event(9, [_link("S1")]))
    off.update(topic="Quantum", include_in_deck=False, source_urls=["https://example.org/b"])
    dup = dict(off, id=1, actor="Someone else")
    snap["cited_events"] = [off, dup]
    lines = evidence_index_lines(snap)
    assert lines[0].startswith("E1: Actor1 did thing 1")
    assert lines[1].startswith("E9: Actor9 did thing 9") and "https://example.org/b" in lines[1]


def test_markdown_word_html_and_deck_print_the_evidence_index(monkeypatch):
    from app.services.forecast_bundle_markdown import _render_evidence_index as md_index
    from app.services.forecast_bundle_html import build_bundle_html, explorer_events
    snap = _cited_snapshot()
    md = md_index(snap)
    assert "## Evidence index" in md and "- E1: Actor1 did thing 1" in md
    html = build_bundle_html([], period_label="Q4 2026", cadence="quarterly", bundle_synthesis={},
                             events_by_topic=snap["events_by_topic"], publication=snap).decode()
    assert 'id="evidence-index"' in html and "E1: Actor1 did thing 1" in html
    # The explorer rows carry the id the argument cites.
    assert explorer_events(snap["events_by_topic"])[0]["id"] == "E1"

    from docx import Document as _Doc
    from app.services.forecast_bundle_docx import _render_evidence_index as docx_index
    doc = _Doc()
    docx_index(doc, snap)
    text = "\n".join(p.text for p in doc.paragraphs)
    assert "Evidence index" in text and "E9: not among the events" in text

    from pptx import Presentation
    from app.services.forecast_pptx_export import _add_assessment_register_slides
    from app.services.wiley_evidence_state import evidence_index_lines
    prs = Presentation()
    _add_assessment_register_slides(prs, evidence_index_lines(snap), title="Evidence index", per_slide=6,
                                    subtitle="Each evidence id the assessments cite.")
    shapes = [s.text_frame.text for s in prs.slides[0].shapes if s.has_text_frame]
    assert "Evidence index" in shapes and any(t.startswith("E1: Actor1") for t in shapes)


# ── Checker round (19 Oct 2026): a blocked cached deck is rebuilt ────

def test_a_cached_deck_of_a_blocked_bundle_runs_the_build(tmp_path, monkeypatch):
    """The cached snapshot holds a scenario the controller left blocked by a
    retryable failure. Build runs the pipeline (and so the controller)
    instead of serving the cached deck; the download still serves it."""
    when = _cached_setup(tmp_path, monkeypatch, [])
    snap = asyncio.run(wds._publication_for_render("quarterly", "Q4 2026", {}))[0]
    snap["scenarios"] = [{"topic": "Quantum", "scenario": "S1", "state": "ready"},
                         {"topic": "Quantum", "scenario": "S2", "state": "blocked"}]
    assert wbs.bundle_state_from(snap)["state"] == "blocked"
    ran = []

    async def _pipeline(cadence, **kw):
        ran.append(cadence)
        raise RuntimeError("pipeline ran")
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)
    with pytest.raises(RuntimeError, match="pipeline ran"):
        asyncio.run(wds.generate_bundle("quarterly", when=when))
    assert ran == ["quarterly"]
    assert asyncio.run(wds.generate_bundle("quarterly", when=when, from_saved=True))[0] == b"DECK"
    assert ran == ["quarterly"]


# ── Checker round: the freeze resolves cited events outside the deck ──

def _cited_freeze_setup(monkeypatch, rows=None, fail=False):
    from datetime import date
    from tests.test_wiley_supervisor_delivery_fixes import _freeze_setup
    db, written = _freeze_setup(monkeypatch, [(_assessment(), None, None)], {})
    asked = []

    def _fetch(stmt, params=None, operation_name=None, mappings=False):
        asked.append((str(stmt), params))
        if fail:
            raise RuntimeError("connection lost")
        return rows if rows is not None else [
            {"id": 9, "topic": "Quantum", "actor": "Actor9", "action": "did", "subject": "thing 9",
             "event_date": date(2026, 10, 3), "date_basis": "article", "include_in_deck": False,
             "source_urls": ["https://example.org/b"], "text_hash": "drop-me",
             "retrieval": {"passages": [{"quote": "the source says so"}]}}]
    db.facade._fetchall_with_rollback = _fetch
    actx = {"freshness_checked": True, "stale": {},
            "assessments": {"Quantum": {"S1": {"terminal_state": "ready", "assessment_version": "v1",
                                               "evidence_hash": "h", "written_at": "t", "counts": {},
                                               "argument": {"what_changed": [{"text": "A change.",
                                                                              "evidence_ids": ["E9"]}]}}}}}
    return db, written, asked, actx


def test_the_freeze_stores_cited_events_and_the_index_resolves_them(monkeypatch):
    from app.services.wiley_evidence_state import evidence_index_lines
    db, written, asked, actx = _cited_freeze_setup(monkeypatch)
    snap = wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx)
    assert asked and asked[0][1] == {"ids": [9]}
    ev = snap["cited_events"]
    assert [e["id"] for e in ev] == [9] and ev[0]["event_date"] == "2026-10-03" and "text_hash" not in ev[0]
    # The cited events sit inside the hash, and the stored snapshot is the one returned.
    assert pub.snapshot_problems(snap) == [] and written[pub.PUBLICATION_KEY] == snap
    lines = evidence_index_lines(snap)
    assert lines == ["E9: Actor9 did thing 9 (reported 2026-10-03) · Quantum. Source: https://example.org/b. "
                     "Passage: “the source says so”"]


def test_a_cited_id_with_no_row_stays_unresolved_and_a_failed_read_refuses_the_freeze(monkeypatch):
    from app.services.wiley_evidence_state import evidence_index_lines
    db, written, _asked, actx = _cited_freeze_setup(monkeypatch, rows=[])
    snap = wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx)
    assert "cited_events" not in snap
    assert evidence_index_lines(snap)[0].startswith("E9: not among the events this publication froze")
    db, written, _asked, actx = _cited_freeze_setup(monkeypatch, fail=True)
    with pytest.raises(pub.PublicationError) as e:
        wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx)
    assert "could not be read for the evidence index" in e.value.problems[0] and not written


def test_the_freeze_reads_nothing_when_every_cited_id_is_a_deck_event(monkeypatch):
    db, written, asked, actx = _cited_freeze_setup(monkeypatch)
    actx["assessments"]["Quantum"]["S1"]["argument"]["what_changed"][0]["evidence_ids"] = []
    snap = wbs.freeze_publication(db, "quarterly", "Q4 2026", actx=actx)
    assert asked == [] and "cited_events" not in snap


def test_the_evidence_index_names_each_date_basis():
    from app.services.wiley_evidence_state import evidence_index_lines
    snap = _cited_snapshot()
    e = snap["events_by_topic"]["Quantum"][0]
    words = {}
    for basis in ("article", "stated", "inferred", None):
        e["date_basis"] = basis
        words[basis] = evidence_index_lines(snap)[0].split("(")[1].split(" 2026")[0]
    assert words == {"article": "reported", "stated": "dated", "inferred": "inferred",
                     None: "date basis unknown,"}
