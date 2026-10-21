"""Input gates, evidence fingerprint, render cache, overlay baselines and the
writer payloads (plan Steps 1.1 supervisor side, 1.2, 7; acceptance tests 1,
6 and 8 for the payload and data side).

Pure: fakes stand in for the database, no model is called, nothing is
written outside a temporary directory.
"""
import asyncio
import json
import os
import re

import pytest

import app.services.wiley_bundle_supervisor as wbs
import app.services.wiley_delivery_service as wds
import app.services.wiley_evidence_gates as gates
import app.services.wiley_overlay_generator as wog

# The real claim-check wrapper, before the autouse fixture stubs it.
_REAL_NARRATIVE_GATE = wbs.narrative_gate_findings


# ── Fixtures ───────────────────────────────────────────────────────────

def _verdict(name, idx=0, pct=65, kind="model_estimate", **extra_di):
    di = {"deck_key": name.lower(), "deck_scenario_name": name, "consensus_pct": pct}
    if kind:
        di["basis_kind"] = kind
    di.update(extra_di)
    return {"scenario_idx": idx, "scenario_title": f"raw {name}", "verdict_label": "Inconclusive",
            "horizon_type": "h1", "supports": 3, "contradicts": 1, "neutral": 6,
            "top_articles": {"deck_info": di}}


def _assessment(topic="Quantum", verdicts=None, locked=None):
    return {"id": "a1", "topic": topic, "summary": {}, "summary_locked_keys": locked or [],
            "scenario_verdicts": verdicts if verdicts is not None else [_verdict("S1"), _verdict("S2", 1)]}


def _link(scenario, direction="confirms", **kw):
    return {"scenario": scenario, "direction": direction, "decided_by": "link judge", **kw}


# Evidence lists count only source-checked rows (events_for_scenario), so
# test rows carry a checked passage.
_GROUNDED = {"grounding": "passage", "passages": [{"uri": "u", "capture_id": 1, "quote": "the source states it",
                                                   "start": 0, "end": 20, "check": "supports"}]}


def _stamped(row):
    """``row`` with _GROUNDED stamped with its text hash, as ground_event
    stamps every passage (an unstamped passage matches no wording)."""
    from app.services.wiley_event_extraction import event_text_hash
    th = event_text_hash(row)
    row["retrieval"] = {**_GROUNDED, "passages": [{**p, "event_text_hash": th} for p in _GROUNDED["passages"]]}
    return row


def _event(eid, links, topic="Quantum", date="2026-10-01"):
    return _stamped({"id": eid, "topic": topic, "actor": f"Actor{eid}", "action": "did", "subject": f"thing {eid}",
            "event_date": date, "updated_at": "2026-10-10T00:00:00", "scenario_relevance": links,
            "retrieval": _GROUNDED})


COVERED = {"status": "executed_with_limits"}


def _good_inputs():
    items = [(_assessment(), None, None)]
    events = {"Quantum": [_event(1, [_link("S1")]), _event(2, [_link("S2", "counters")])]}
    coverage = {"Quantum": {"S1": COVERED, "S2": COVERED}}
    synth = {"locked_keys": [], "payload": {
        "coverage": coverage,
        "extraction_coverage": {"Quantum": {"approved_in_window": 10, "admitted": 2, "read": 12,
                                            "batches_total": 3, "batches_failed": 0,
                                            "approved_skipped_by_filters": {"not_analyzed": 0,
                                                                            "no_alignment_score": 0,
                                                                            "low_alignment": 5},
                                            "window": {"start": "2026-09-21", "as_of": "2026-10-15"},
                                            "source_topics": ["Quantum"],
                                            "at": "2026-10-16T10:00:00+00:00"}}}}
    protocols = {"Quantum": {"S1": {"v": 1}, "S2": {"v": 1}}}
    return synth, items, events, protocols


def _snap_for(items, events_by_topic, payload=None, *, locked=(), evidence_hash=None, coverage=None, topics=None):
    """A real publication snapshot (M3) frozen from these inputs, pure."""
    from app.services import wiley_publication as pub
    from app.services.wiley_evidence_state import scenario_rows
    payload = dict(payload or {})
    cov = coverage if coverage is not None else (payload.get("coverage") or {})
    return pub.build_snapshot(
        cadence="quarterly", period_label="Q4 2026", items=items, payload=payload, locked_keys=list(locked),
        rows=scenario_rows(items, events_by_topic, cov), events_by_topic=events_by_topic, explorer_events=[],
        coverage=cov, assessments={}, evidence_hash=evidence_hash, frozen_at="2026-10-19T00:00:00+00:00",
        synth_topics=topics)


def _use_snapshot(monkeypatch, snap):
    """Exports render from this snapshot (the stored, current one)."""
    async def _f(c, p, fp, **kw):
        return snap, False
    monkeypatch.setattr(wds, "_publication_for_render", _f)


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    monkeypatch.setitem(wbs._ORG_CONTEXT_CACHE, "v", {})
    monkeypatch.setattr(gates, "_source_topic", lambda name: None)

    async def _no_narrative_findings(c, p):
        return []
    monkeypatch.setattr(wbs, "narrative_gate_findings", _no_narrative_findings)


# ── Step 7: every gate condition ───────────────────────────────────────

def test_complete_inputs_pass_every_gate():
    synth, items, events, protocols = _good_inputs()
    assert gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols) == []


@pytest.mark.parametrize("coverage_stage", [None, {"status": "running"},
                                            {"status": "failed", "error": "RuntimeError: Jev outage during "
                                                                          "the source check"}])
def test_an_unfinished_coverage_stage_fails(coverage_stage):
    """The coverage stage re-checks every event against its source; until it
    finishes, some events may never have been checked."""
    synth, items, events, protocols = _good_inputs()
    stages = {"retrieval": {"status": "done", "result": {"handed_to_extraction": {}}}}
    if coverage_stage:
        stages["coverage"] = coverage_stage
    synth["payload"]["evidence_run"] = {"stages": stages}
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert len(out) == 1 and "coverage stage is" in out[0]
    if coverage_stage and coverage_stage.get("error"):
        assert "Jev outage" in out[0]
    stages["coverage"] = {"status": "done"}
    assert gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols) == []


def test_extraction_short_read_fails():
    synth, items, events, protocols = _good_inputs()
    synth["payload"]["extraction_coverage"]["Quantum"]["read"] = 11
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert any("read 11 of 12" in m for m in out)


def test_extraction_failed_batch_fails():
    synth, items, events, protocols = _good_inputs()
    synth["payload"]["extraction_coverage"]["Quantum"]["batches_failed"] = 1
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert any("1 of 3 extraction batches are unresolved" in m for m in out)


def test_missing_extraction_record_fails():
    synth, items, events, protocols = _good_inputs()
    synth["payload"].pop("extraction_coverage")
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert any("no extraction coverage record" in m for m in out)


def test_scenario_without_protocol_fails():
    synth, items, events, protocols = _good_inputs()
    del protocols["Quantum"]["S2"]
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert out == ["Quantum / S2: no evidence protocol for this period"]


@pytest.mark.parametrize("cov", [None, {"status": "not_run"}])
def test_scenario_without_ledger_fails(cov):
    synth, items, events, protocols = _good_inputs()
    if cov is None:
        del synth["payload"]["coverage"]["Quantum"]["S1"]
    else:
        synth["payload"]["coverage"]["Quantum"]["S1"] = cov
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert len(out) == 1 and out[0].startswith("Quantum / S1: no search ledger")


def test_incomplete_coverage_builds():
    """Plan Step 7: incomplete coverage builds; it shows on the scenario."""
    synth, items, events, protocols = _good_inputs()
    synth["payload"]["coverage"]["Quantum"]["S1"] = {"status": "incomplete"}
    assert gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols) == []
    p = wbs._topic_data_payload(items[0][0], named_events=events["Quantum"], coverage=synth["payload"]["coverage"])
    assert p["scenarios"][0]["coverage_status"] == "incomplete"
    # No status sentence reaches a writer (M3); the coverage travels as it is.
    assert "status_text" not in p["scenarios"][0]


def test_active_link_without_judge_or_lock_fails():
    synth, items, events, protocols = _good_inputs()
    events["Quantum"].append(_event(3, [{"scenario": "S1", "direction": "confirms", "judged": True}]))
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert len(out) == 1 and "1 active links have no deciding judge" in out[0] and "event 3" in out[0]


def test_locked_rejected_and_candidate_links_pass_the_judge_gate():
    synth, items, events, protocols = _good_inputs()
    events["Quantum"].append(_event(3, [{"scenario": "S1", "direction": "confirms", "locked": True},
                                        {"scenario": "S2", "direction": "confirms", "candidate": True},
                                        {"scenario": "S2", "direction": "counters", "rejected": True}]))
    assert gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols) == []


def _lock_notes(synth, items, events):
    """The lock notes on their own: they no longer block a build (review 4),
    the publication freeze discloses old locked text instead."""
    fp = gates.fingerprint_from(items, events, synth["payload"]["coverage"])
    return gates._lock_gate(synth, items, fp)


def test_lock_without_recorded_fingerprint_fails():
    synth, items, events, protocols = _good_inputs()
    synth["locked_keys"] = ["exec_summary"]
    out = _lock_notes(synth, items, events)
    assert len(out) == 1 and "no evidence fingerprint recorded at lock time (exec_summary)" in out[0]


def test_topic_lock_counts_as_a_lock():
    synth, items, events, protocols = _good_inputs()
    items = [(_assessment(locked=["topic_briefing"]), None, None)]
    out = _lock_notes(synth, items, events)
    assert len(out) == 1 and "1 of 1 locked narrative keys" in out[0] and "Quantum:topic_briefing" in out[0]
    # With its own recorded fingerprint, the topic lock passes.
    fp = gates.fingerprint_from(items, events, synth["payload"]["coverage"])
    synth["payload"]["lock_fingerprint_by_key"] = {"Quantum:topic_briefing": {"hash": fp["hash"]}}
    assert _lock_notes(synth, items, events) == []


def _lock(synth, key, fp):
    synth["payload"]["lock_fingerprint"] = fp
    synth["payload"].setdefault("lock_fingerprint_by_key", {})[key] = {"hash": fp["hash"]}


def test_lock_a_then_evidence_changes_then_lock_b_fails():
    """Locking B against the new evidence does not vouch for A's prose."""
    synth, items, events, protocols = _good_inputs()
    cov = synth["payload"]["coverage"]
    synth["locked_keys"] = ["exec_summary.letter", "strategic_overview"]
    _lock(synth, "exec_summary.letter", gates.fingerprint_from(items, events, cov))
    events["Quantum"].append(_event(3, [_link("S1")]))
    _lock(synth, "strategic_overview", gates.fingerprint_from(items, events, cov))
    out = _lock_notes(synth, items, events)
    assert len(out) == 1 and "written against different evidence (exec_summary.letter)" in out[0]
    assert "strategic_overview" not in out[0]


def test_lock_with_a_recorded_error_fails_even_after_a_later_lock():
    synth, items, events, protocols = _good_inputs()
    cov = synth["payload"]["coverage"]
    items = [(_assessment(locked=["topic_briefing"]), None, None)]
    synth["locked_keys"] = ["exec_summary"]
    synth["payload"]["lock_fingerprint_by_key"] = {"Quantum:topic_briefing": {"hash": None, "error": "db down"}}
    _lock(synth, "exec_summary", gates.fingerprint_from(items, events, cov))
    out = _lock_notes(synth, items, events)
    assert len(out) == 1 and "1 of 2 locked narrative keys" in out[0]
    assert "Quantum:topic_briefing (db down)" in out[0]


def test_lock_fingerprint_matching_passes_and_stale_fails():
    synth, items, events, protocols = _good_inputs()
    synth["locked_keys"] = ["exec_summary"]
    _lock(synth, "exec_summary", gates.fingerprint_from(items, events, synth["payload"]["coverage"]))
    assert _lock_notes(synth, items, events) == []
    # A new supporting event after the lock: the prose was written without it.
    events["Quantum"].append(_event(3, [_link("S1")]))
    out = _lock_notes(synth, items, events)
    assert len(out) == 1 and "written against different evidence" in out[0]
    assert "Quantum / S1: n_support 1 → 2" in out[0]


def test_gates_fail_closed_when_protocols_cannot_be_read(monkeypatch):
    synth, items, events, protocols = _good_inputs()
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, it=None: {"synth": synth, "payload": synth["payload"],
                                                                      "items": items, "events_by_topic": events})
    monkeypatch.setattr(gates, "_load_recount", lambda *a, **kw: None)
    import builtins
    real_import = builtins.__import__

    def _no_search(name, *a, **kw):
        if name == "app.services.wiley_evidence_search":
            raise ImportError("not built yet")
        return real_import(name, *a, **kw)
    monkeypatch.setattr(builtins, "__import__", _no_search)
    out = gates.run_input_gates("quarterly", "Q4 2026")
    assert out and out[0].startswith("evidence protocols could not be read")


def test_gates_fail_closed_when_inputs_cannot_load(monkeypatch):
    def _boom(c, p, it=None):
        raise RuntimeError("db down")
    monkeypatch.setattr(gates, "_load_inputs", _boom)
    assert gates.run_input_gates("quarterly", "Q4 2026") == ["input gates could not load the bundle inputs: db down"]


# ── Fingerprint and render cache ───────────────────────────────────────

def test_fingerprint_counts_coverage_and_hash():
    synth, items, events, _ = _good_inputs()
    fp = gates.fingerprint_from(items, events, synth["payload"]["coverage"])
    assert [(s["scenario"], s["n_support"], s["n_challenge"], s["coverage_status"]) for s in fp["scenarios"]] == \
        [("S1", 1, 0, "executed_with_limits"), ("S2", 0, 1, "executed_with_limits")]
    assert fp["hash"] == gates.fingerprint_from(items, events, synth["payload"]["coverage"])["hash"]
    # An event edit leaves the counts alone but changes the render hash.
    events["Quantum"][0]["updated_at"] = "2026-10-11T00:00:00"
    fp2 = gates.fingerprint_from(items, events, synth["payload"]["coverage"])
    assert fp2["hash"] == fp["hash"] and fp2["render_hash"] != fp["render_hash"]


def test_render_cache_key_includes_fingerprint():
    a = wds._render_cache_key("quarterly", "Q4 2026", False, "aaaa")
    b = wds._render_cache_key("quarterly", "Q4 2026", False, "bbbb")
    assert a != b and "aaaa" in a


def test_invalidate_drops_every_fingerprint_and_the_old_names(tmp_path, monkeypatch):
    monkeypatch.setattr(wds, "_render_cache_dir", lambda: str(tmp_path))
    names = [wds._render_cache_key("quarterly", "Q4 2026", u, h) for u in (True, False) for h in ("a1", "b2")]
    names += ["quarterly_q4_2026_f.pptx", "quarterly_q4_2026_u.pptx"]
    keep = [wds._render_cache_key("quarterly", "Q4 2026 baseline", False, "a1"),
            wds._render_cache_key("quarterly", "Q3 2026", False, "a1")]
    for n in names + keep:
        (tmp_path / n).write_bytes(b"x")
    wds.invalidate_render_cache("quarterly", "Q4 2026")
    assert sorted(os.listdir(tmp_path)) == sorted(keep)


class _Facade:
    def get_forecast_bundle_review(self, c, p):
        return {"status": "approved", "reviewer_findings": []}

    def get_forecast_bundle_synthesis(self, c, p):
        return {"topics": ["Quantum"]}

    def _execute_with_rollback(self, stmt, params=None, operation_name=None):
        # clear_release_approval's write; nothing to record here
        return None


class _Db:
    facade = _Facade()


# The same brief _Facade returns, as the input gates would have read it.
_FAKE_INPUTS = {"synth": {"topics": ["Quantum"]}, "payload": {}, "items": [], "events_by_topic": {},
                "topics_with_rows": set()}


def _cached_setup(tmp_path, monkeypatch, problems):
    from datetime import datetime, timezone
    when = datetime(2026, 10, 17, tzinfo=timezone.utc)
    monkeypatch.setattr(wds, "_render_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.database.get_database_instance", lambda: _Db())
    monkeypatch.setattr(gates, "run_input_gates", lambda c, p, **kw: list(problems))
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, items=None: _FAKE_INPUTS)
    monkeypatch.setattr(gates, "evidence_fingerprint", lambda c, p, items=None, **kw: {"render_hash": "feedbeef"})
    monkeypatch.setattr(wbs, "link_audit_findings", lambda c, p: [])

    async def _no_pipeline(*a, **kw):
        raise AssertionError("cached path must not run the pipeline")
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _no_pipeline)
    # The cache key carries the publication hash (M3).
    snap = _snap_for([], {})
    _use_snapshot(monkeypatch, snap)
    (tmp_path / wds._render_cache_key("quarterly", "Q4 2026", False, "feedbeef", snap["hash"])).write_bytes(b"DECK")
    return when


def _build_runs_pipeline_instead(monkeypatch, when):
    """The build job (from_saved False) does not stop on the old brief's
    gate failure: it runs the pipeline, which rewrites that prose and gates
    again (blocker fix, 19 Oct 2026)."""
    ran = []

    async def _pipeline(cadence, **kw):
        ran.append(cadence)
        raise wbs.BundleRequiresReviewError(cadence, "Q4 2026", [{"severity": "error", "finding": "pipeline gate"}])
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when))
    assert ran == ["quarterly"] and ei.value.findings[0]["finding"] == "pipeline gate"


def test_cached_deck_is_gated(tmp_path, monkeypatch):
    when = _cached_setup(tmp_path, monkeypatch, ["Quantum / S1: no evidence protocol for this period"])
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when, from_saved=True))
    assert ei.value.findings[0]["finding"] == "Quantum / S1: no evidence protocol for this period"
    assert ei.value.findings[0]["severity"] == "error"
    _build_runs_pipeline_instead(monkeypatch, when)


def test_cached_deck_returned_when_gates_pass(tmp_path, monkeypatch):
    """The build serves the cached deck when the gates pass and every frozen
    scenario is ready and current (the controller would have nothing to do)."""
    when = _cached_setup(tmp_path, monkeypatch, [])
    snap = asyncio.run(wds._publication_for_render("quarterly", "Q4 2026", {}))[0]
    snap["scenarios"] = [{"topic": "Quantum", "scenario": "S1", "state": "ready"}]
    monkeypatch.setattr(wds, "_checked_brief_items", lambda db, c, p, fp: ({"payload": {}}, []))

    async def _fresh(*a):
        return []
    monkeypatch.setattr(wds, "frozen_stale_problems", _fresh)
    blob, period, topics, verdict, _ = asyncio.run(wds.generate_bundle("quarterly", when=when))
    assert (blob, period, topics, verdict) == (b"DECK", "Q4 2026", ["Quantum"], "approved")
    # The download serves the same deck whatever the bundle state.
    snap["scenarios"] = []
    assert asyncio.run(wds.generate_bundle("quarterly", when=when, from_saved=True))[0] == b"DECK"


def test_cached_deck_for_other_evidence_is_not_served(tmp_path, monkeypatch):
    """A deck rendered from different evidence has a different key: it misses
    and the full build runs."""
    when = _cached_setup(tmp_path, monkeypatch, [])
    monkeypatch.setattr(gates, "evidence_fingerprint", lambda c, p, items=None, **kw: {"render_hash": "0ther"})
    with pytest.raises(AssertionError, match="must not run the pipeline"):
        asyncio.run(wds.generate_bundle("quarterly", when=when))


def _pipeline_stubs(monkeypatch, problems, agent_calls):
    """Fakes for run_pipeline up to the gates; returns what the gate saw."""
    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {}, "locked_keys": [], "topics": []}

        def get_forecast_bundle_review(self, c, p):
            return {}

        def list_extracted_events(self, **kw):
            return [_event(1, [_link("S1")])]

        def upsert_forecast_bundle_review(self, *a, **kw):
            pass

        def _execute_with_rollback(self, stmt, params=None, operation_name=None):
            pass

    class D:
        facade = F()

    async def _agent(name, payload, **kw):
        agent_calls.append(name)
        return {"plan": [{"stage": "briefing"}, {"stage": "recommendations"}]}

    monkeypatch.setattr("app.database.get_database_instance", lambda: D())
    monkeypatch.setattr(wbs, "_call_agent", _agent)
    # The real controller would research with paid providers.
    monkeypatch.setattr(wbs, "_controller", lambda: None)
    monkeypatch.setattr(wbs, "_events_by_topic", lambda db, c, p: {"Quantum": [_event(1, [_link("S1")])]})
    import app.services.wiley_event_extraction as wee
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda db, c, p: None)
    monkeypatch.setattr(wee, "audit_merged_links_for_bundle", lambda c, p: [])
    monkeypatch.setattr(wee, "audit_duplicate_decisions", lambda c, p, ctx=None: [])
    monkeypatch.setattr(wee, "audit_link_registry", lambda c, p: [])

    # The decider runs before the assessment context on every build of an
    # assessed cadence; with nothing open it is a read. Tests that want it
    # to merge set their own stub after this one.
    async def _no_open(c, p):
        return {"open": 0, "distinct": 0, "merged": 0, "kept_apart_unmerged": 0, "passes": 1, "kept_apart_pairs": []}
    monkeypatch.setattr(wee, "decide_duplicates_for_bundle", _no_open)
    seen = {}

    def _gates(c, p, items=None, **kw):
        seen["items"] = items
        seen["inputs"] = kw.get("inputs")
        return list(problems)
    monkeypatch.setattr(gates, "run_input_gates", _gates)
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, items=None: {
        "synth": {}, "payload": {}, "items": items or [], "events_by_topic": {"Quantum": [_event(1, [_link("S1")])]},
        "topics_with_rows": {"Quantum"}})
    return seen


def test_run_pipeline_raises_on_a_failed_input_gate(monkeypatch):
    """The gates run before the planner and every writer, with this build's
    own topics, even when the plan would run the briefing."""
    calls = []
    seen = _pipeline_stubs(monkeypatch, ["Quantum / S2: no search ledger (coverage status not_recorded)"], calls)
    stages = []
    items = [(_assessment(), None, None)]

    async def _run():
        async for u in wbs.run_pipeline(items, cadence="quarterly",
                                        period_label="Q4 2026", eos_per_topic={}):
            stages.append((u["stage"], u["status"]))
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(_run())
    assert ("input_gates", "failed") in stages
    assert "no search ledger" in ei.value.findings[0]["finding"]
    assert calls == [], f"no model may run before the gates ({calls})"
    assert seen["items"] is items
    # The gates read the same load the writers get: one load, no second
    # fail-open read to reconcile.
    assert seen["inputs"]["events_by_topic"] == {"Quantum": [_event(1, [_link("S1")])]}


def test_run_pipeline_stops_on_the_link_audit_before_any_model(monkeypatch):
    calls = []
    _pipeline_stubs(monkeypatch, [], calls)
    import app.services.wiley_event_extraction as wee
    monkeypatch.setattr(wee, "audit_link_registry",
                        lambda c, p: [{"row_id": 7, "scenario": "Gone", "direction": "confirms"}])

    async def _run():
        async for _ in wbs.run_pipeline([(_assessment(), None, None)], cadence="quarterly",
                                        period_label="Q4 2026", eos_per_topic={}):
            pass
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(_run())
    assert "not one of the topic's scenarios" in ei.value.findings[0]["finding"] and calls == []


def test_markdown_export_needs_a_saved_brief_and_runs_no_pipeline(monkeypatch):
    """The Markdown is a view of the saved brief. With none it refuses; it
    never runs the writers (which cleared the release approval)."""
    class F(_Facade):
        def get_forecast_bundle_synthesis(self, c, p):
            return {}

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())

    async def _no_pipeline(*a, **kw):
        raise AssertionError("must not run the pipeline")
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _no_pipeline)
    from datetime import datetime, timezone
    with pytest.raises(ValueError, match="No generated brief"):
        asyncio.run(wds.generate_bundle_markdown("quarterly", when=datetime(2026, 10, 17, tzinfo=timezone.utc)))


class _ExportFacade(_Facade):
    def get_forecast_bundle_synthesis(self, c, p):
        return {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "x"}}}

    def get_latest_forecast_assessment_by_topic(self, t):
        raise AssertionError("an export must not load anything before the gates pass")


@pytest.mark.parametrize("export", ["generate_bundle_html", "generate_bundle_docx", "generate_bundle_markdown"])
def test_saved_brief_exports_are_gated(monkeypatch, export):
    class D:
        facade = _ExportFacade()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())
    monkeypatch.setattr(wbs, "link_audit_findings", lambda c, p: [])
    monkeypatch.setattr(gates, "run_input_gates", lambda c, p, **kw: ["Quantum / S1: no evidence protocol for this period"])
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, items=None: _FAKE_INPUTS)
    from datetime import datetime, timezone
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(getattr(wds, export)("quarterly", when=datetime(2026, 10, 17, tzinfo=timezone.utc)))
    assert ei.value.findings[0]["finding"] == "Quantum / S1: no evidence protocol for this period"


def test_cached_deck_runs_the_link_audits(tmp_path, monkeypatch):
    when = _cached_setup(tmp_path, monkeypatch, [])
    monkeypatch.setattr(wbs, "link_audit_findings",
                        lambda c, p: [{"severity": "error", "artefact_key": "events", "finding": "undecided pair"}])
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when, from_saved=True))
    assert ei.value.findings[0]["finding"] == "undecided pair"
    _build_runs_pipeline_instead(monkeypatch, when)


# ── Loading: the build's own topics, and a fail-closed event load ──────

def _adm(uri, at="2026-10-16T09:00:00+00:00", by="wiley_evidence_search"):
    return {"article_uri": uri, "created_at": at, "admitted_by": by}


class _GateFacade:
    """Window: 10 approved articles; admissions: 2, made before extraction ran.
    ``controller_runs`` / ``ledger``: rows of wiley_assessment_runs and
    wiley_evidence_ledger; None means the runs table does not exist."""
    def __init__(self, synth, rows, fail=False, window_uris=None, admissions=None,
                 controller_runs=None, ledger=None, batch_read=None):
        self.synth, self.rows, self.fail = synth, rows, fail
        self.batch_read = set(batch_read or [])
        self.window_uris = window_uris if window_uris is not None else [f"w{i}" for i in range(10)]
        self.admissions = admissions if admissions is not None else [_adm("x1"), _adm("x2")]
        self.controller_runs, self.ledger = controller_runs, ledger or []
        self.queries = []

    def get_forecast_bundle_synthesis(self, c, p):
        return self.synth

    def _fetchall_with_rollback(self, stmt, params=None, operation_name="query", mappings=False):
        if self.fail:
            raise RuntimeError("connection reset")
        sql = str(stmt)
        self.queries.append((sql, dict(params or {})))
        assert mappings
        if "to_regclass" in sql:
            return [{"t": "wiley_assessment_runs" if self.controller_runs is not None else None}]
        if "FROM wiley_assessment_runs" in sql:
            assert "finished_at IS NOT NULL" in sql
            return [r for r in self.controller_runs or [] if r.get("topic") in params["t"]]
        if "FROM wiley_evidence_ledger" in sql:
            return [r for r in self.ledger if r.get("topic") in params["t"]
                    and (r.get("details") or {}).get("run_id") in params["r"]]
        assert "FROM extracted_events" in sql
        return list(self.rows)

    def list_window_articles(self, topics, start, as_of, **kw):
        return [{"uri": u} for u in self.window_uris]

    def list_article_admissions(self, c, p, *, wiley_topic=None):
        return list(self.admissions)

    def extraction_batch_uris(self, run_id, topic):
        return set(self.batch_read)


def _gate_db(monkeypatch, synth, rows, fail=False, **kw):
    fac = _GateFacade(synth, rows, fail, **kw)

    class D:
        facade = fac
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())
    import app.services.wiley_evidence_search as wes
    monkeypatch.setattr(wes, "latest_protocols", lambda c, p, **kw: {"Quantum": {"S1": {}, "S2": {}}})


def _rows(events):
    return [{**e, "include_in_deck": True} for evs in events.values() for e in evs]


def test_first_build_of_a_new_period_checks_the_builds_topics(monkeypatch):
    """A new period's saved brief has topics '[]' until the build saves it;
    the gates check the build's own items instead."""
    synth, items, events, _ = _good_inputs()
    synth["topics"] = []
    _gate_db(monkeypatch, synth, _rows(events))
    assert gates.run_input_gates("quarterly", "Q1 2027", items=items) == []
    # Without the items it falls back to the saved brief, which is empty.
    assert "the bundle has no scenarios to check" in gates.run_input_gates("quarterly", "Q1 2027")


def test_gates_fail_closed_when_the_events_cannot_load(monkeypatch):
    """The real facade code, on a connection whose query raises.
    list_extracted_events would swallow that and return []; the gates do not."""
    import logging
    from app.database_query_facade import DatabaseQueryFacade
    synth, items, events, _ = _good_inputs()

    class _BadConn:
        def execute(self, *a, **kw):
            raise RuntimeError("connection reset")

        def rollback(self):
            pass

        def close(self):
            pass

    fac = DatabaseQueryFacade.__new__(DatabaseQueryFacade)
    fac.logger = logging.getLogger("test")
    fac._get_connection = lambda: _BadConn()
    fac.get_forecast_bundle_synthesis = lambda c, p: synth
    # The facade's own reader hides the failure: the reason for the direct query.
    assert fac.list_extracted_events(cadence="quarterly", period_label="Q4 2026") == []

    class D:
        facade = fac
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())
    import app.services.wiley_evidence_search as wes
    monkeypatch.setattr(wes, "latest_protocols", lambda c, p, **kw: {"Quantum": {"S1": {}, "S2": {}}})
    assert gates.run_input_gates("quarterly", "Q4 2026", items=items) == \
        ["input gates could not load the bundle inputs: connection reset"]
    with pytest.raises(RuntimeError):
        gates.evidence_fingerprint("quarterly", "Q4 2026", items=items)


def _passes(monkeypatch, **kw):
    synth, items, events, _ = _good_inputs()
    _gate_db(monkeypatch, synth, _rows(events), **kw)
    return gates.run_input_gates("quarterly", "Q4 2026", items=items), synth, items, events


def test_recount_matching_the_record_passes(monkeypatch):
    out, *_ = _passes(monkeypatch)
    assert out == []


def test_an_admission_recorded_after_extraction_fails(monkeypatch):
    """A recovered reject admitted after the run was never read."""
    out, *_ = _passes(monkeypatch, admissions=[_adm("x1"), _adm("x2"),
                                               _adm("r1", at="2026-10-17T08:00:00+00:00", by="recovery")])
    assert any("1 articles were admitted after extraction ran and were never read" in m for m in out)


def test_a_late_admission_of_an_article_the_extractor_read_is_covered(monkeypatch):
    """20 Oct 2026, wiley_pilot: an approved window article the run had read
    was admitted again by a later directed search, and the gate called it
    unread. A stored extractor batch holding the URI is the proof of the
    read, whoever admitted it and whenever; an admission the batches do not
    hold still fails."""
    synth, items, events, _ = _good_inputs()
    synth["payload"]["evidence_run"] = {"run_id": "run1", "stages": {}}
    _gate_db(monkeypatch, synth, _rows(events), batch_read=["w1", "d1"],
             admissions=[_adm("x1"), _adm("x2"), _adm("d1", at="2026-10-17T08:00:00+00:00", by="recovery")])
    assert gates.run_input_gates("quarterly", "Q4 2026", items=items) == []
    _gate_db(monkeypatch, synth, _rows(events), batch_read=["w1"],
             admissions=[_adm("x1"), _adm("x2"), _adm("d1", at="2026-10-17T08:00:00+00:00", by="recovery")])
    out = gates.run_input_gates("quarterly", "Q4 2026", items=items)
    assert any("1 articles were admitted after extraction ran and were never read" in m for m in out)


def test_a_late_directed_search_admission_is_covered_by_its_hand_off(monkeypatch):
    synth, items, events, _ = _good_inputs()
    synth["payload"]["evidence_run"] = {"stages": {"retrieval": {
        "status": "done", "finished_at": "2026-10-17T09:00:00+00:00",
        "result": {"handed_to_extraction": {"Quantum": {"batches": [{"status": "ok", "n_articles": 1}]}}}},
        "coverage": {"status": "done"}}}
    _gate_db(monkeypatch, synth, _rows(events),
             admissions=[_adm("x1"), _adm("x2"), _adm("d1", at="2026-10-17T08:00:00+00:00")])
    assert gates.run_input_gates("quarterly", "Q4 2026", items=items) == []


def _controller_gate(monkeypatch, *, runs, ledger, late_by="wiley_evidence_search"):
    synth, items, events, _ = _good_inputs()
    _gate_db(monkeypatch, synth, _rows(events), controller_runs=runs, ledger=ledger,
             admissions=[_adm("x1"), _adm("x2"), _adm("d1", at="2026-10-17T08:00:00+00:00", by=late_by)])
    return gates.run_input_gates("quarterly", "Q4 2026", items=items)


_CTRL_RUN = {"topic": "Quantum", "config": {"research_runs": [{"run_id": "r1", "error": None}],
                                            "recorded_inputs": {"research_run_ids": ["r1"]}}}
_CTRL_LEDGER = [{"topic": "Quantum", "details": {"run_id": "r1", "admitted_uris": ["d1"], "extracted_uris": ["d1"]}}]


def test_an_admission_the_assessment_controller_read_is_covered(monkeypatch):
    """Review 19 Oct 2026: the in-build controller admits and extracts its
    own hits, but recorded that only on its run and the ledger, so the gate
    stopped the same build with "admitted after extraction ran and never
    read". A hit its finished run's research extracted now counts as read."""
    assert _controller_gate(monkeypatch, runs=[_CTRL_RUN], ledger=_CTRL_LEDGER) == []
    # A JSON string config (as some drivers return jsonb) reads the same.
    import json as _json
    as_text = {**_CTRL_RUN, "config": _json.dumps(_CTRL_RUN["config"])}
    assert _controller_gate(monkeypatch, runs=[as_text], ledger=_CTRL_LEDGER) == []


@pytest.mark.parametrize("runs,ledger,by", [
    # Its research run failed: what it admitted may not have been read.
    ([{**_CTRL_RUN, "config": {"research_runs": [{"run_id": "r1", "error": "Jev outage"}]}}], _CTRL_LEDGER,
     "wiley_evidence_search"),
    # Admitted, but extraction never finished a batch with it.
    ([_CTRL_RUN], [{"topic": "Quantum", "details": {"run_id": "r1", "admitted_uris": ["d1"]}}],
     "wiley_evidence_search"),
    # Another topic's run.
    ([{**_CTRL_RUN, "topic": "Other"}], _CTRL_LEDGER, "wiley_evidence_search"),
    # No assessment-run table (before migration ev_006).
    (None, _CTRL_LEDGER, "wiley_evidence_search"),
    # A recovered article is not a directed-search hit.
    ([_CTRL_RUN], _CTRL_LEDGER, "recovery"),
])
def test_an_admission_the_controller_did_not_read_still_fails(monkeypatch, runs, ledger, by):
    out = _controller_gate(monkeypatch, runs=runs, ledger=ledger, late_by=by)
    assert any("1 articles were admitted after extraction ran and were never read" in m for m in out), out


def test_an_all_topics_bundle_is_not_stopped_by_the_protocol_gate(monkeypatch):
    """Review 19 Oct 2026: an "all" bundle's period (the day) never has
    protocols or a search ledger, so the gate stopped every one before
    review. It is review-only (bundle_state_from blocks its release), so the
    protocol and ledger gate runs only for quarterly and monthly bundles."""
    synth, items, events, _ = _good_inputs()
    synth["payload"]["coverage"] = {}
    _gate_db(monkeypatch, synth, _rows(events))
    import app.services.wiley_evidence_search as wes
    monkeypatch.setattr(wes, "latest_protocols", lambda c, p, **kw: {})
    q = gates.run_input_gates("quarterly", "Q4 2026", items=items)
    assert any("no evidence protocol for this period" in m for m in q)
    assert any("no search ledger" in m for m in q)
    out = gates.run_input_gates("all", "All topics · 2026-10-19", items=items)
    assert not any("no evidence protocol" in m or "no search ledger" in m for m in out), out
    # The release stays blocked, and the reason says why.
    st = wbs.bundle_state_from({"scenarios": []})
    assert "review-only" in wbs.blocked_bundle_finding("all", st, None)["finding"]


def test_a_failed_hand_off_batch_fails(monkeypatch):
    synth, items, events, _ = _good_inputs()
    synth["payload"]["evidence_run"] = {"stages": {"retrieval": {
        "status": "done", "finished_at": "2026-10-17T09:00:00+00:00",
        "result": {"handed_to_extraction": {"Quantum": {"batches": [
            {"status": "ok", "n_articles": 4}, {"status": "failed", "n_articles": 3, "error": "timeout"}]}}}}}}
    _gate_db(monkeypatch, synth, _rows(events),
             admissions=[_adm("x1"), _adm("x2"), _adm("d1", at="2026-10-17T08:00:00+00:00")])
    out = gates.run_input_gates("quarterly", "Q4 2026", items=items)
    assert any("1 directed-search extraction batches failed (3 admitted articles not read)" in m for m in out)
    # The late admission is no longer covered by the hand-off either.
    assert any("admitted after extraction ran" in m for m in out)


def test_articles_approved_after_extraction_fail(monkeypatch):
    out, *_ = _passes(monkeypatch, window_uris=[f"w{i}" for i in range(13)])
    assert any("15 articles are approved or admitted in the window now, but extraction counted 12" in m
               for m in out)


def test_protocol_failure_still_reports_the_other_gates(monkeypatch):
    synth, items, events, _ = _good_inputs()
    synth["payload"]["extraction_coverage"]["Quantum"]["read"] = 5
    _gate_db(monkeypatch, synth, _rows(events))
    import app.services.wiley_evidence_search as wes

    def _boom(c, p, **kw):
        raise RuntimeError("relation wiley_evidence_protocols does not exist")
    monkeypatch.setattr(wes, "latest_protocols", _boom)
    out = gates.run_input_gates("quarterly", "Q4 2026", items=items)
    assert out[0].startswith("evidence protocols could not be read")
    assert any("read 5 of 12" in m for m in out)
    assert not any("no evidence protocol for this period" in m for m in out)


def test_a_failed_writer_event_load_raises_instead_of_reading_as_no_events(monkeypatch):
    """Writers and the exec rows read the gates' fail-closed loader for a
    Wiley bundle: a failed query raises, never zero counts. (Until 19 Oct
    2026 they read a fail-open loader and a second gate compared counts.)"""
    synth, items, events, _ = _good_inputs()
    _gate_db(monkeypatch, synth, _rows(events), fail=True)
    with pytest.raises(RuntimeError, match="connection reset"):
        wbs._events_by_topic(None, "quarterly", "Q4 2026")
    with pytest.raises(RuntimeError, match="connection reset"):
        wbs._compute_calibration(items, "quarterly", "Q4 2026")
    # The same load succeeds for the writers and the gates alike.
    _gate_db(monkeypatch, synth, _rows(events))
    inp = wbs.wiley_input_gates_load("quarterly", "Q4 2026", items)
    ev, cov = wbs.writer_inputs(inp)
    assert ev == wbs._events_by_topic(None, "quarterly", "Q4 2026")
    assert cov == synth["payload"]["coverage"]
    problems, h = wbs.wiley_input_gate("quarterly", "Q4 2026", items, inp)
    assert problems == [] and h == gates.fingerprint_from(items, ev, cov)["hash"]


def test_excluded_rows_do_not_count_but_prove_extraction_ran(monkeypatch):
    synth, items, events, _ = _good_inputs()
    rows = _rows(events) + [{**_event(9, [_link("S1")]), "include_in_deck": False}]
    _gate_db(monkeypatch, synth, rows)
    fp = gates.evidence_fingerprint("quarterly", "Q4 2026", items=items)
    assert [s["n_support"] for s in fp["scenarios"]] == [1, 0]


def test_read_articles_with_no_event_rows_fail_unless_recorded_as_none():
    synth, items, _events, protocols = _good_inputs()
    out = gates.gates_from(synth=synth, items=items, events_by_topic={}, protocols=protocols,
                           topics_with_rows=set())
    assert any("read 12 articles but the period has no event rows" in m for m in out)
    synth["payload"]["extraction_coverage"]["Quantum"]["events_persisted"] = 0
    out = gates.gates_from(synth=synth, items=items, events_by_topic={}, protocols=protocols,
                           topics_with_rows=set())
    assert not any("no event rows" in m for m in out)


def test_extraction_record_with_an_error_fails():
    synth, items, events, protocols = _good_inputs()
    synth["payload"]["extraction_coverage"]["Quantum"] = {"error": "evidence window not frozen",
                                                          "read": 0, "approved_in_window": None}
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert "Quantum: extraction did not finish: evidence window not frozen" in out
    assert "Quantum: the extraction record has no count of approved articles in the window" in out


def test_synthesis_save_keeps_sections_other_jobs_wrote(monkeypatch):
    """One statement: the build's own keys, and the external sections taken
    from the row as the statement runs, never from the build's copy."""
    sent = {}

    class F:
        def _fetchone_with_rollback(self, stmt, params, operation_name=None):
            sent.update(sql=str(stmt), params=params)
            return ("quarterly",)

        def save_forecast_bundle_synthesis(self, *a, **kw):
            raise AssertionError("the whole-payload save must not be used")

    class D:
        facade = F()
    cleared = []
    monkeypatch.setattr(wds, "invalidate_render_cache", lambda c, p: cleared.append((c, p)))
    wbs._save_synthesis(D(), "quarterly", "Q4 2026",
                        {"coverage": {"stale": 1}, "exec_summary": {"letter": "new"}}, ["Quantum"])
    assert json.loads(sent["params"]["built"]) == {"exec_summary": {"letter": "new"}}
    assert json.loads(sent["params"]["topics"]) == ["Quantum"]
    assert set(sent["params"]["ext"]) == set(wbs._EXTERNAL_SECTIONS)
    assert "ON CONFLICT" in sent["sql"] and "jsonb_each(" in sent["sql"]
    assert cleared == [("quarterly", "Q4 2026")]


def test_topic_report_save_leaves_the_wiley_cache_alone(monkeypatch):
    class F:
        def _fetchone_with_rollback(self, stmt, params, operation_name=None):
            return ("topic_report",)

    class D:
        facade = F()
    cleared = []
    monkeypatch.setattr(wds, "invalidate_render_cache", lambda c, p: cleared.append((c, p)))
    wbs._save_synthesis(D(), "topic_report", "Q3_2026__x", {"exec_summary": {}}, [])
    assert cleared == []


def test_synthesis_save_failure_raises():
    class F:
        def _fetchone_with_rollback(self, stmt, params, operation_name=None):
            raise RuntimeError("db down")

    class D:
        facade = F()
    with pytest.raises(RuntimeError):
        wbs._save_synthesis(D(), "quarterly", "Q4 2026", {"exec_summary": {}}, [])


# ── Topic reports share run_pipeline but have no Wiley inputs ──────────

def test_topic_report_run_does_not_call_the_input_gates(monkeypatch):
    calls = []
    seen = _pipeline_stubs(monkeypatch, ["Quantum: no extraction coverage record"], calls)
    stages = []

    async def _run():
        async for u in wbs.run_pipeline([(_assessment(), None, None)], cadence="topic_report",
                                        period_label="Q3_2026__2cec74a7", eos_per_topic={}):
            stages.append((u["stage"], u["status"]))
            if u["stage"] == "supervisor":
                break
    asyncio.run(_run())
    assert "items" not in seen, "topic reports must not run the Wiley input gates"
    assert not any(st == "input_gates" for st, _ in stages)
    assert ("supervisor", "started") in stages


@pytest.mark.parametrize("cadence", ["quarterly", "monthly", "all"])
def test_wiley_cadences_run_the_input_gates(monkeypatch, cadence):
    calls = []
    seen = _pipeline_stubs(monkeypatch, ["Quantum: no extraction coverage record"], calls)

    async def _run():
        async for _ in wbs.run_pipeline([(_assessment(), None, None)], cadence=cadence,
                                        period_label="Q4 2026", eos_per_topic={}):
            pass
    with pytest.raises(wbs.BundleRequiresReviewError):
        asyncio.run(_run())
    assert "items" in seen


# ── Render cache: the key covers the saved prose, not only the evidence ─

def _content(**over):
    synth, items, _events, _p = _good_inputs()
    synth = {**synth, "payload": {**synth["payload"], "exec_summary": {"letter": "Dear reader"}},
             "topics": ["Quantum"]}
    args = {"synth": synth, "items": items, "review": {"status": "approved"},
            "overlays": {"Quantum": {"deck_scenarios": {"s1": {"basis_kind": "model_estimate"}}}}}
    args.update(over)
    return gates.render_content_from(args["synth"], args["items"], args["review"], args["overlays"])


def test_render_content_changes_with_every_prose_input():
    base = _content()
    assert base == _content()
    synth, items, _e, _p = _good_inputs()
    patched = {**synth, "payload": {**synth["payload"], "exec_summary": {"letter": "Dear reader, edited"}},
               "topics": ["Quantum"]}
    locked = {**synth, "payload": {**synth["payload"], "exec_summary": {"letter": "Dear reader"}},
              "topics": ["Quantum"], "locked_keys": ["exec_summary"]}
    a = items[0][0]
    summary_edit = [({**a, "summary": {"topic_briefing": {"lede": "new"}}}, None, None)]
    topic_lock = [({**a, "summary_locked_keys": ["topic_briefing"]}, None, None)]
    others = {
        "prose patch": _content(synth=patched),
        "lock": _content(synth=locked),
        "topic summary": _content(items=summary_edit),
        "topic lock": _content(items=topic_lock),
        "review status": _content(review={"status": "revision_requested"}),
        "overlay re-tag": _content(overlays={"Quantum": {"deck_scenarios": {"s1": {"basis_kind": "unavailable"}}}}),
    }
    for what, h in others.items():
        assert h != base, f"{what} must change the render key"


def test_build_patch_prose_build_again_misses_the_cache(tmp_path, monkeypatch):
    """Build, patch the prose, generate again: the second call must not get
    the first deck."""
    from datetime import datetime, timezone
    when = datetime(2026, 10, 17, tzinfo=timezone.utc)
    state = {"letter": "v1"}
    synth, items, events, _p = _good_inputs()

    gated = gates.fingerprint_from(items, events, synth["payload"]["coverage"])["hash"]

    def _inputs(c, p, items_=None):
        # The build froze the saved brief into the publication snapshot.
        payload = {**synth["payload"], "exec_summary": {"letter": state["letter"]}}
        # The real freeze keys the snapshot on the brief's topic list too.
        snap = _snap_for(items, events, payload, evidence_hash=gated, topics=["Quantum"])
        # Every scenario assessed and ready: the build may serve the cache
        # only then (a blocked bundle always rebuilds).
        for e in snap.get("scenarios") or []:
            e["state"] = "ready"
        from app.services import wiley_publication as pub
        snap["hash"] = pub.sha({k: v for k, v in snap.items() if k != "hash"})
        payload["publication_snapshot"] = snap
        return {"synth": {**synth, "topics": ["Quantum"], "payload": payload},
                "payload": payload, "items": items, "events_by_topic": events, "topics_with_rows": {"Quantum"}}

    async def _fresh(*a):
        return []
    monkeypatch.setattr(wds, "frozen_stale_problems", _fresh)
    monkeypatch.setattr(wds, "_checked_brief_items", lambda db, c, p, fp: (_inputs(c, p)["synth"], items))

    class _F(_Facade):
        def get_forecast_bundle_synthesis(self, c, p):
            return _inputs(c, p)["synth"]

    class _D:
        facade = _F()
    monkeypatch.setattr(wds, "_render_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.database.get_database_instance", lambda: _D())
    monkeypatch.setattr(gates, "_load_inputs", _inputs)
    monkeypatch.setattr(gates, "run_input_gates", lambda c, p, **kw: [])
    monkeypatch.setattr(gates, "_render_content",
                        lambda c, p, inp, **kw: gates.render_content_from(inp["synth"], inp["items"], {}, {}, **kw))
    monkeypatch.setattr(wbs, "link_audit_findings", lambda c, p: [])
    builds = []

    async def _pipeline(cadence, **kw):
        builds.append(state["letter"])
        return items, "Q4 2026", {}, {}, "approved", [], gated
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)
    import app.services.forecast_bundle_pptx as fbp
    monkeypatch.setattr(fbp, "build_bundle_pptx", lambda *a, **kw: f"DECK {state['letter']}".encode())
    monkeypatch.setattr(wds, "_data_quality_note", lambda: None)

    first = asyncio.run(wds.generate_bundle("quarterly", when=when))[0]
    again = asyncio.run(wds.generate_bundle("quarterly", when=when))[0]
    assert (first, again, builds) == (b"DECK v1", b"DECK v1", ["v1"]), "unchanged content must hit the cache"
    state["letter"] = "v2"
    patched = asyncio.run(wds.generate_bundle("quarterly", when=when))[0]
    assert patched == b"DECK v2" and builds == ["v1", "v2"]


def test_fresh_render_uses_the_fail_closed_event_load(tmp_path, monkeypatch):
    """A failed event read after the pipeline stops the render; it never
    produces (and caches) a deck where every scenario reads 0/0."""
    from datetime import datetime, timezone
    when = datetime(2026, 10, 17, tzinfo=timezone.utc)
    _synth, items, _events, _p = _good_inputs()
    monkeypatch.setattr(wds, "_render_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.database.get_database_instance", lambda: _Db())

    def _boom(c, p, items=None):
        raise RuntimeError("connection reset")
    monkeypatch.setattr(gates, "_load_inputs", _boom)

    async def _pipeline(cadence, **kw):
        return items, "Q4 2026", {}, {}, "approved", []
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)
    monkeypatch.setattr(wds, "_events_by_topic", lambda c, p: {})
    import app.services.forecast_bundle_pptx as fbp
    monkeypatch.setattr(fbp, "build_bundle_pptx", lambda *a, **kw: pytest.fail("must not render"))
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when))
    assert "could not be loaded" in ei.value.findings[0]["finding"]
    assert os.listdir(tmp_path) == []


def test_html_renders_the_events_the_gates_passed(monkeypatch):
    gated = {"Quantum": [_event(9, [_link("S1")])]}
    monkeypatch.setattr(wds, "_require_gates", lambda c, p: ({"render_hash": "x"}, gated))
    monkeypatch.setattr(wds, "_events_by_topic", lambda c, p: pytest.fail("must not use the fail-open loader"))
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)
    monkeypatch.setattr(wds, "_data_quality_note", lambda: None)

    class F(_Facade):
        def get_forecast_bundle_synthesis(self, c, p):
            return {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "x"}}}

        def get_latest_forecast_assessment_by_topic(self, t):
            return _assessment()

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())
    got = {}
    import app.services.forecast_bundle_html as fbh
    monkeypatch.setattr(fbh, "build_bundle_html", lambda *a, **kw: got.update(kw) or b"<html>")
    # The export renders from the publication snapshot frozen from the gated events (M3).
    snap = _snap_for([(_assessment(), None, None)], gated)
    _use_snapshot(monkeypatch, snap)
    from datetime import datetime, timezone
    asyncio.run(wds.generate_bundle_html("quarterly", when=datetime(2026, 10, 17, tzinfo=timezone.utc)))
    assert got["events_by_topic"] == gated and got["publication"]["hash"] == snap["hash"]


def _saved_brief_facade(monkeypatch):
    class F(_Facade):
        def get_forecast_bundle_synthesis(self, c, p):
            return {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "x"}}}

        def get_latest_forecast_assessment_by_topic(self, t):
            return _assessment()

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())


def test_docx_renders_the_events_the_gates_passed(monkeypatch):
    """Acceptance 8: without the events the Word export has no scenario table."""
    gated = {"Quantum": [_event(9, [_link("S1")])]}
    monkeypatch.setattr(wds, "_require_gates", lambda c, p: ({"render_hash": "x"}, gated))
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)
    _saved_brief_facade(monkeypatch)
    got = {}
    import app.services.forecast_bundle_docx as fbd
    monkeypatch.setattr(fbd, "build_bundle_docx", lambda *a, **kw: got.update(kw) or b"DOCX")
    snap = _snap_for([(_assessment(), None, None)], gated)
    _use_snapshot(monkeypatch, snap)
    from datetime import datetime, timezone
    asyncio.run(wds.generate_bundle_docx("quarterly", when=datetime(2026, 10, 17, tzinfo=timezone.utc)))
    assert got["events_by_topic"] == gated and got["publication"]["hash"] == snap["hash"]


def test_exports_find_a_topic_saved_under_its_display_name(monkeypatch):
    """The gates find 'AI in the SOC' through its overlay; the HTML and Word
    exports must not drop it."""
    seen = []
    monkeypatch.setattr(wbs, "latest_assessment_for_bundle_topic",
                        lambda db, name: seen.append(name) or _assessment())
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)

    class D:
        facade = _Facade()
    items = wds._saved_brief_items(D(), {"topics": ["AI in the SOC", {"topic": "Quantum"}, ""]})
    assert seen == ["AI in the SOC", "Quantum"] and len(items) == 2


def _fresh_render_setup(tmp_path, monkeypatch, *, saved_payload, saved_items, pipeline_items, gated=True):
    synth, _items, events, _p = _good_inputs()
    payload = {**synth["payload"], **saved_payload}
    h = gates.fingerprint_from(saved_items, events, synth["payload"]["coverage"])["hash"] if gated else None
    # The build froze the saved prose with this build's runs (M3).
    snap_items = [(sa, r, pr) for (sa, _r0, _p0), (_a, r, pr) in zip(saved_items, pipeline_items)]
    payload["publication_snapshot"] = _snap_for(snap_items, events, payload, evidence_hash=h)
    monkeypatch.setattr(wds, "_render_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.database.get_database_instance", lambda: _Db())
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, items_=None: {
        "synth": {**synth, "payload": payload}, "payload": payload, "items": saved_items,
        "events_by_topic": events, "topics_with_rows": {"Quantum"}})
    monkeypatch.setattr(gates, "_render_content", lambda c, p, inp, **kw: "content")

    async def _pipeline(cadence, **kw):
        return pipeline_items, "Q4 2026", {"exec_summary": {"letter": "in memory"}}, {}, "approved", [], h
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)
    monkeypatch.setattr(wds, "_data_quality_note", lambda: None)
    return events


def test_markdown_renders_the_stored_snapshot_and_keeps_the_approval(monkeypatch):
    """Finding 19 Oct 2026: GET bundle.md re-ran every writer and cleared
    the approval. It now renders the stored snapshot after the gates."""
    gated = {"Quantum": [_event(9, [_link("S1")])]}
    monkeypatch.setattr(wds, "_require_gates", lambda c, p: ({"render_hash": "x"}, gated))
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)
    _saved_brief_facade(monkeypatch)

    async def _no_pipeline(*a, **kw):
        raise AssertionError("must not run the pipeline")
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _no_pipeline)
    monkeypatch.setattr(wds, "clear_release_approval", lambda *a, **kw: pytest.fail("approval must stay"))
    got = {}
    import app.services.forecast_bundle_markdown as fbm
    monkeypatch.setattr(fbm, "build_bundle_markdown", lambda items, **kw: got.update(kw, items=items) or b"MD")
    snap = _snap_for([(_assessment(), {"run": 1}, {"prior": 1})], gated, {"exec_summary": {"letter": "saved"}})
    _use_snapshot(monkeypatch, snap)
    from datetime import datetime, timezone
    blob = asyncio.run(wds.generate_bundle_markdown("quarterly", when=datetime(2026, 10, 17, tzinfo=timezone.utc)))[0]
    assert got["events_by_topic"] == gated and got["publication"]["hash"] == snap["hash"]
    assert got["bundle_synthesis"]["exec_summary"]["letter"] == "saved"
    assert blob.publication_hash == snap["hash"]


def test_fresh_deck_renders_the_saved_letter_not_the_in_memory_one(tmp_path, monkeypatch):
    """The HTML and Word exports read the saved row, so the deck must too."""
    from datetime import datetime, timezone
    _fresh_render_setup(tmp_path, monkeypatch, saved_payload={"exec_summary": {"letter": "saved"},
                                                              "whats_changed": {"events": ["synced"]}},
                        saved_items=[(_assessment(), None, None)], pipeline_items=[(_assessment(), None, None)])
    got = {}
    import app.services.forecast_bundle_pptx as fbp
    monkeypatch.setattr(fbp, "build_bundle_pptx", lambda items, **kw: got.update(kw) or b"DECK")
    asyncio.run(wds.generate_bundle("quarterly", when=datetime(2026, 10, 17, tzinfo=timezone.utc)))
    assert got["bundle_synthesis"]["exec_summary"]["letter"] == "saved"
    assert got["bundle_synthesis"]["whats_changed"] == {"events": ["synced"]}


def test_letter_fallback_is_saved_before_the_claim_gates(monkeypatch):
    saves = []
    monkeypatch.setattr(wbs, "_save_synthesis", lambda db, c, p, payload, topics: saves.append(payload))
    monkeypatch.setattr(wbs, "_quote_titles_with_banned_words", lambda letter, titles: letter)
    monkeypatch.setattr(wbs, "_letter_defects", lambda letter: ["severity word"] if "bad" in letter else [])
    payload = {"exec_summary": {"letter": "bad letter", "subject": "s"}, "x": 1}
    out, es = wbs._fix_letter_and_save(None, "quarterly", "Q4 2026", payload, ["Quantum"], [], [], "gated letter")
    assert es == {"letter": "gated letter", "subject": "s"} and out["x"] == 1
    assert saves == [out]
    # Nothing changes: nothing is saved. A locked letter is left alone.
    saves.clear()
    wbs._fix_letter_and_save(None, "quarterly", "Q4 2026", {"exec_summary": {"letter": "fine"}}, [], [], [], "g")
    wbs._fix_letter_and_save(None, "quarterly", "Q4 2026", payload, [], ["exec_summary.letter"], [], "gated letter")
    assert saves == []


def test_writer_payloads_carry_no_verdict_labels():
    """Strengthening / Stable / Cooling are banned in every prompt; the
    payloads never hand them to a writer. Since M3 (19 Oct 2026) the
    article-share tallies are gone from the writer inputs too."""
    v = _verdict("S1")
    a = {**_assessment(verdicts=[v]),
         "summary": {"baseline_correction": {"per_scenario": {"0": {"label": "Above baseline", "net_rate": 0.2}}}}}
    prior = {**a, "summary": {"baseline_correction": {"per_scenario": {"0": {"label": "Below baseline"}}}}}
    blob = json.dumps([wbs._topic_data_payload(a, named_events=[], coverage={}),
                       wbs._cross_topic_payload([(a, None, None)], "Q4 2026", {}, {}, {}),
                       wbs._exec_summary_payload([(a, None, prior)], "Q4 2026", {}, {})])
    for word in ("Strengthening", "Stable", "Cooling", "to_cooling", "to_strengthening", '"flips"',
                 "placebo share", "article_share"):
        assert word not in blob, word
    e = wbs._exec_summary_payload([(a, None, prior)], "Q4 2026", {}, {})
    assert "article_share_label_changes" not in e["per_topic_detail"][0]


# ── Acceptance 1 and 8: writer payloads ────────────────────────────────

def test_one_supporting_event_without_coverage_makes_no_holding_claim():
    """Acceptance 1 (payload side). The scenario carries descriptive counts
    and its coverage; no status label or status sentence (M3)."""
    a = _assessment(verdicts=[_verdict("S1")])
    p = wbs._topic_data_payload(a, named_events=[_event(1, [_link("S1")])], coverage={})
    sc = p["scenarios"][0]
    assert sc["n_confirm"] == 1 and sc["n_counter"] == 0 and sc["coverage_status"] == "not_recorded"
    assert "Descriptive" in sc["counts_note"]
    for k in ("status", "evidence_state", "status_text"):
        assert k not in sc, k
    blob = json.dumps({k: v for k, v in p.items() if k != "metric_definitions"}).lower()
    for word in ("holding", "bearing it out", "outweigh", "crowd", "outlier confirming", "\"read\""):
        assert word not in blob, word


def test_exec_payload_lists_are_renamed_and_carry_no_verdict(monkeypatch):
    monkeypatch.setattr(wbs, "_events_by_topic", lambda db, c, p: {"Quantum": [_event(1, [_link("S1")])]})
    monkeypatch.setattr(wbs, "_coverage_payload", lambda db, c, p: {})
    monkeypatch.setattr("app.database.get_database_instance", lambda: _Db())
    items = [(_assessment(), None, None)]
    cal = wbs._compute_calibration(items, "quarterly", "Q4 2026")
    assert [(c["scenario"], c["n_confirm"]) for c in cal] == [("S1", 1), ("S2", 0)]
    assert all("read" not in c for c in cal)
    p = wbs._exec_summary_payload(items, "Q4 2026", {}, {}, calibration=cal)
    assert "divergences" not in p
    # The evidence-state lists are gone (M3); the letter's lists are by
    # assessment state, and with no assessment context none is assessed.
    assert "evidence_lists" not in p
    assert p["calibration_label"] == "2 of 2 scenarios"
    blob = json.dumps(p["calibration"])
    for k in ('"state"', '"state_label"', '"state_text"'):
        assert k not in blob, k


def test_writer_counts_match_the_fingerprint():
    """Acceptance 8 (payload side): one projection, the same counts."""
    synth, items, events, _ = _good_inputs()
    cov = synth["payload"]["coverage"]
    fp = gates.fingerprint_from(items, events, cov)
    p = wbs._topic_data_payload(items[0][0], named_events=events["Quantum"], coverage=cov)
    assert {(s["scenario"]): (s["n_support"], s["n_challenge"]) for s in fp["scenarios"]} == \
        {s["name"]: (s["n_confirm"], s["n_counter"]) for s in p["scenarios"]}
    # Coverage states agree too (acceptance 8).
    assert {s["scenario"]: s.get("coverage_status") for s in fp["scenarios"]} == \
        {s["name"]: s["coverage_status"] for s in p["scenarios"]}


def test_capped_lists_say_n_of_m():
    evs = [_event(i, [_link("S1")], date=f"2026-10-{1 + i % 28:02d}") for i in range(55)]
    a = _assessment(verdicts=[_verdict("S1")])
    p = wbs._topic_data_payload(a, named_events=evs, coverage={})
    assert len(p["named_events"]) == 40 and p["named_events_total"] == 55
    assert p["named_events_label"] == "40 of 55 events, newest first"
    assert p["scenarios"][0]["events_label"] == "55 of 55 judged events"
    ct = wbs._cross_topic_payload([(a, None, None)], "Q4 2026", {}, {"Quantum": evs}, {})
    t = ct["topics"][0]
    assert t["named_events_label"] == "20 of 55 events, newest first"
    assert t["scenarios"][0]["events_label"] == "8 of 55 supporting and 0 of 0 challenging judged events"
    ec = wbs._expert_commentary_payload([(a, None, None)], "Q4 2026", events_by_topic={"Quantum": evs})
    assert ec["named_events_label"]["Quantum"] == "25 of 55 events, newest first"


def test_cross_topic_cap_keeps_challenging_events():
    """9 supporting and 1 challenging: the writer sees the challenging one,
    and the label says how many of each it got."""
    evs = ([_event(i, [_link("S1")], date=f"2026-10-{1 + i:02d}") for i in range(9)]
           + [_event(20, [_link("S1", "counters")], date="2026-10-20")])
    a = _assessment(verdicts=[_verdict("S1")])
    t = wbs._cross_topic_payload([(a, None, None)], "Q4 2026", {}, {"Quantum": evs}, {})["topics"][0]
    s = t["scenarios"][0]
    assert len(s["events"]) == 8
    assert [e["direction"] for e in s["events"]].count("counters") == 1
    assert s["events_label"] == "7 of 9 supporting and 1 of 1 challenging judged events"
    many = evs + [_event(30 + i, [_link("S1", "counters")], date="2026-10-21") for i in range(9)]
    s = wbs._cross_topic_payload([(a, None, None)], "Q4 2026", {}, {"Quantum": many}, {})["topics"][0]["scenarios"][0]
    assert s["events_label"] == "4 of 9 supporting and 4 of 10 challenging judged events"


def test_writer_events_drop_rejected_and_candidate_links():
    e = _event(1, [_link("S1"), {"scenario": "S2", "direction": "counters", "rejected": True},
                   {"scenario": "S2", "direction": "confirms", "candidate": True}])
    p = wbs._topic_data_payload(_assessment(), named_events=[e], coverage={})
    assert p["named_events"][0]["scenarios"] == [{"scenario": "S1", "direction": "confirms"}]


def test_writers_never_see_events_held_for_review():
    """A held row counts for nothing on the evidence slides; the writers'
    lists and their N of M totals leave it out too."""
    held = {**_event(2, [_link("S2", "counters")]), "requires_review": True}
    merged = {**_event(3, [_link("S1")]), "merged_into": 1}
    evs = [_event(1, [_link("S1")]), held, merged]
    a = _assessment()
    p = wbs._topic_data_payload(a, named_events=evs, coverage={})
    assert [e["actor"] for e in p["named_events"]] == ["Actor1"]
    assert p["named_events_total"] == 1 and p["named_events_label"] == "1 of 1 events"
    assert {s["name"]: (s["n_confirm"], s["n_counter"]) for s in p["scenarios"]} == {"S1": (1, 0), "S2": (0, 0)}
    ct = wbs._cross_topic_payload([(a, None, None)], "Q4 2026", {}, {"Quantum": evs}, {})
    assert [e["actor"] for e in ct["topics"][0]["named_events"]] == ["Actor1"]
    ec = wbs._expert_commentary_payload([(a, None, None)], "Q4 2026", events_by_topic={"Quantum": evs})
    assert [e["actor"] for e in ec["named_events"]["Quantum"]] == ["Actor1"]
    assert ec["named_events_label"]["Quantum"] == "1 of 1 events"


def test_cross_topic_and_exec_keys_mean_one_thing():
    """No status distribution, biggest mover or article-share tally reaches
    the cross-topic or exec writers (M3, 19 Oct 2026): each scenario's
    verified assessment does that job."""
    v = _verdict("S1")
    a = {**_assessment(verdicts=[v]),
         "summary": {"baseline_correction": {"per_scenario": {"0": {"label": "Below baseline", "net_rate": -0.3}}}}}
    evs = [_event(1, [_link("S1")])]
    t = wbs._cross_topic_payload([(a, None, None)], "Q4 2026", {}, {"Quantum": evs}, {})["topics"][0]
    e = wbs._exec_summary_payload([(a, None, None)], "Q4 2026", {}, {})
    for k in ("status_distribution", "biggest_mover", "article_share_distribution", "largest_article_share_delta"):
        assert k not in t and k not in e, k
    assert t["scenarios"][0]["n_confirm"] == 1


def test_counts_stay_as_labelled_descriptive_metadata():
    """S2 has 1 supporting and 2 challenging: the counts travel as they
    are, labelled, and nothing ranks the scenarios by them."""
    evs = [_event(1, [_link("S1")]), _event(2, [_link("S2")]), _event(3, [_link("S2", "counters")]),
           _event(4, [_link("S2", "counters")])]
    p = wbs._topic_data_payload(_assessment(), named_events=evs, coverage={})
    assert "biggest_mover" not in p
    assert {s["name"]: (s["n_confirm"], s["n_counter"]) for s in p["scenarios"]} == {"S1": (1, 0), "S2": (1, 2)}
    assert all("Descriptive" in s["counts_note"] for s in p["scenarios"])


# ── Acceptance 6: baselines ────────────────────────────────────────────

def test_estimate_and_unknown_baselines_never_read_as_measured():
    """Acceptance 6 (data side)."""
    for kind in ("model_estimate", None):
        a = _assessment(verdicts=[_verdict("S1", kind=kind)])
        sc = wbs._topic_data_payload(a, named_events=[], coverage={})["scenarios"][0]
        assert "original_consensus_pct" not in sc
        assert not re.search(r"\d+% of sources", sc["basis_text"] or "")
    a = _assessment(verdicts=[_verdict("S1", kind="model_estimate")])
    assert wbs._topic_data_payload(a, coverage={})["scenarios"][0]["basis_text"] == "AI estimate at forecast time: 65%"
    m = _assessment(verdicts=[_verdict("S1", pct=40, kind="measured_source_share",
                                       basis_numerator=8, basis_denominator=20)])
    sc = wbs._topic_data_payload(m, coverage={})["scenarios"][0]
    # The measured share reaches the writer only as worded basis_text, never
    # as a bare percentage it could frame a probability with.
    assert "original_consensus_pct" not in sc and "40% of sources (8 of 20)" in sc["basis_text"]


def test_exec_baseline_average_ignores_estimates():
    est = (_assessment(verdicts=[{**_verdict("S1"), "current_consensus_pct": 30.0}]), None, None)
    p = wbs._exec_summary_payload([est], "Q4 2026", {}, {})
    assert "vs_deck_overlay" not in p["per_topic_detail"][0]
    meas = (_assessment(verdicts=[{**_verdict("S1", pct=50, kind="measured_source_share"),
                                   "current_consensus_pct": 30.0}]), None, None)
    p = wbs._exec_summary_payload([meas], "Q4 2026", {}, {})
    # No baseline average reaches the exec writer, measured or not, and the
    # article share is not defined for the writers at all.
    assert "vs_deck_overlay" not in p["per_topic_detail"][0]
    assert "authored_pct" not in json.dumps(p) and "original_consensus_pct" not in json.dumps(p)
    assert "article_share_pct" not in p["metric_definitions"]


def test_article_share_never_travels_as_a_consensus_pct():
    """The sampled-article share reaches no writer, under any name (M3)."""
    a = _assessment(verdicts=[{**_verdict("S1"), "current_consensus_pct": 75.0}])
    p = wbs._topic_data_payload(a, named_events=[], coverage={})
    sc = p["scenarios"][0]
    assert "current_consensus_pct" not in sc and "article_share_pct" not in sc
    assert "75.0" not in json.dumps({k: v for k, v in p.items() if k != "metric_definitions"})
    assert "article_share_pct" not in p["metric_definitions"]


def test_precedence_review_survives_a_whole_payload_save():
    assert "precedence_review" in wbs._EXTERNAL_SECTIONS


def test_overlay_provenance_reaches_old_assessment_rows():
    """Assessments written before the tagging carry the bare number; the
    overlay's provenance replaces it at render time."""
    a = _assessment(verdicts=[_verdict("S1", kind=None)])
    overlay = {"deck_scenarios": {"s1": {"deck_scenario_name": "S1", "consensus_pct": 65,
                                         "basis_kind": "model_estimate", "basis_as_of": "2026-09-21",
                                         "basis_note": "AI estimate"}}}
    out = wds._with_overlay_basis(a, overlay)
    di = out["scenario_verdicts"][0]["top_articles"]["deck_info"]
    assert di["basis_kind"] == "model_estimate" and di["basis_as_of"] == "2026-09-21"
    assert "basis_kind" not in a["scenario_verdicts"][0]["top_articles"]["deck_info"]  # input untouched
    # An overlay with no provenance leaves the row as it was.
    assert wds._with_overlay_basis(a, {"deck_scenarios": {"s1": {"consensus_pct": 65}}}) is a


def _gen_overlay():
    return {"deck_scenarios": {"s1": {"deck_scenario_name": "S1", "consensus_pct": 70},
                               "s2": {"deck_scenario_name": "S2", "consensus_pct": 55}},
            "scenario_title_to_deck_key": {"raw a": "s1", "raw b": "s1", "raw c": "s2"}}


def test_overlay_generator_never_keeps_a_model_baseline():
    ov = wog.null_baseline(_gen_overlay())
    for s in ov["deck_scenarios"].values():
        assert s["consensus_pct"] is None and s["basis_kind"] == "unavailable"
        assert s["basis_source_assessment_id"] is None and s["basis_denominator"] is None


def test_overlay_payload_gives_the_model_no_percentages_and_no_article_tallies():
    """A live assessment is post-forecast and sampled: its per-scenario
    supports/contradicts counts must not reach the overlay agent."""
    a = {"scenario_verdicts": [{"scenario_title": "raw a", "supports": 300, "contradicts": 5,
                                "current_consensus_pct": 75.0}],
         "summary": {"topic_briefing": {"lede": "L"}}, "surprises": [{"label": "x", "size": 3}]}
    p = wog._build_agent_payload("T", {"id": "r", "raw_scenarios": []}, a)
    text = json.dumps(p)
    assert "consensus" not in text and "supports" not in text and "contradicts" not in text
    assert "300" not in text
    assert p["latest_assessment"] == {"topic_briefing": {"lede": "L"}, "surprises": [{"label": "x", "size": 3}]}
    assert not hasattr(wog, "apply_measured_basis")


def test_overlay_prompt_names_no_article_counts():
    text = open(os.path.join(os.path.dirname(__file__), "..", "data", "auspex", "agents",
                             "wiley_overlay_agent.md")).read()
    assert "supports`/`contradicts" not in text


def test_overlay_prompt_forbids_estimates():
    text = open(os.path.join(os.path.dirname(__file__), "..", "data", "auspex", "agents",
                             "wiley_overlay_agent.md")).read()
    assert "estimate from confidence" not in text
    assert "Never estimate" in text
    import yaml
    front = yaml.safe_load(text.split("---")[1])
    props = front["output_schema"]["properties"]["deck_scenarios"]["additionalProperties"]
    assert "consensus_pct" not in props["required"]
    assert "null" in props["properties"]["consensus_pct"]["type"]


def test_tag_script_marks_estimates_and_cites_the_assessment(tmp_path):
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "tag", os.path.join(os.path.dirname(__file__), "..", "scripts", "wiley_tag_overlay_basis.py"))
    tag = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tag)
    ov = {"topic": "T", "deck_scenarios": {
        "a": {"deck_scenario_name": "A", "consensus_pct": 75},
        "b": {"deck_scenario_name": "B", "consensus_pct": 60, "basis_kind": "measured_source_share"},
        "c": {"deck_scenario_name": "C", "consensus_pct": None}}}
    ch = tag.tag_overlay(ov, written_at="2026-09-21T20:37:00+00:00",
                         assessment={"id": "0df6", "assessed_at": "2026-09-21 22:15:23+02", "evidence_count": 0})
    assert ch == [("a", "A", 75, "model_estimate")]
    a = ov["deck_scenarios"]["a"]
    assert a["basis_kind"] == "model_estimate" and a["consensus_pct"] == 75
    assert a["basis_provenance"] == "model_estimate"
    assert a["basis_source_assessment_id"] == "0df6" and "evidence_count=0" in a["basis_note"]
    assert ov["deck_scenarios"]["b"]["basis_kind"] == "measured_source_share"
    # Dry run writes nothing; --apply writes once and keeps a backup.
    f = tmp_path / "t_deck_overlay.json"
    f.write_text(json.dumps({"topic": "T", "deck_scenarios": {"a": {"consensus_pct": 75}}}))
    assert tag.main(["--dir", str(tmp_path)]) == 0
    assert "basis_kind" not in f.read_text()
    assert tag.main(["--dir", str(tmp_path), "--apply"]) == 0
    a = json.loads(f.read_text())["deck_scenarios"]["a"]
    # No --db: nothing was traced, so the value is kept but marked unknown.
    # The file was written just now; the note still cites the 21 Sep write.
    assert a["basis_kind"] == "unavailable" and a["basis_provenance"] == "unknown"
    assert a["consensus_pct"] == 75 and a["basis_as_of"] == "2026-09-21"
    assert "2026-09-21" in a["basis_note"] and "could not be traced" in a["basis_note"]
    assert len(list(tmp_path.glob("t_deck_overlay.json.pre-basis-tag-*"))) == 1
    tag.main(["--dir", str(tmp_path), "--apply"])  # already tagged: no second backup
    assert tag.main(["--dir", str(tmp_path), "--written-at", "2026-09-21T22:37"]) == 2  # no offset
    assert len(list(tmp_path.glob("t_deck_overlay.json.pre-basis-tag-*"))) == 1


# ── 19 Oct round: build, render and editor paths ───────────────────────

def _full_pipeline(monkeypatch, *, save_error=None, narrative=None, review_status="approved", reviewer=None):
    """run_pipeline end to end with nothing to write: every narrative key
    cached, the plan empty, the review already approved. No model runs.
    ``reviewer`` is the reviewer's reply ({} is a failed call)."""
    rec = {"reviews": [], "saved": []}

    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {"strategic_overview": "o", "exec_summary": {"letter": "L"},
                                "expert_commentary": "c"}, "locked_keys": [], "topics": ["Quantum"]}

        def get_forecast_bundle_review(self, c, p):
            return {"status": review_status, "reviewer_findings": []}

        def list_extracted_events(self, **kw):
            return [_event(1, [_link("S1")])]

        def upsert_forecast_bundle_review(self, *a, **kw):
            rec["reviews"].append(kw)

        def _execute_with_rollback(self, stmt, params=None, operation_name=None):
            # clear_release_approval: the status it sets, approver cleared
            rec["reviews"].append({"status": params["s"], "approved_by": None, "cleared": True})

        def _fetchone_with_rollback(self, stmt, params, operation_name=None):
            if save_error:
                raise save_error
            rec["saved"].append(params)
            return ("quarterly",)

        def update_bundle_payload_section(self, c, p, key, value, edited_by=None):
            rec.setdefault("sections", {})[key] = value
            return True

    class D:
        facade = F()

    async def _agent(name, payload, **kw):
        if name == "wiley_supervisor_agent":
            return {"plan": []}
        if name == "wiley_reviewer_agent":
            return {"findings": [], "summary": {"verdict": "approved"}} if reviewer is None else reviewer
        return {}

    monkeypatch.setattr("app.database.get_database_instance", lambda: D())
    monkeypatch.setattr(wbs, "_call_agent", _agent)
    monkeypatch.setattr(wbs, "_controller", lambda: None)
    events = {"Quantum": [_event(1, [_link("S1")])]}
    monkeypatch.setattr(wbs, "_events_by_topic", lambda db, c, p: events)
    import app.services.wiley_event_extraction as wee
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda db, c, p: None)
    monkeypatch.setattr(wbs, "link_audit_findings", lambda c, p: [])
    monkeypatch.setattr(gates, "run_input_gates", lambda c, p, **kw: [])
    # The publication freeze reads the saved brief without passing items:
    # it sees the build's topics, as the real loader would.
    seen_items = {"v": []}

    def _load(c, p, items=None):
        if items is not None:
            seen_items["v"] = items
        return {"synth": {}, "payload": {}, "items": seen_items["v"], "events_by_topic": events,
                "topics_with_rows": {"Quantum"}}
    monkeypatch.setattr(gates, "_load_inputs", _load)
    monkeypatch.setattr(wds, "invalidate_render_cache", lambda c, p: None)
    import app.services.wiley_humanizer as wh
    monkeypatch.setattr(wh, "humanize_enabled", lambda: False)

    async def _same(text, *a, **kw):
        return {"text": text, "changed": False}
    monkeypatch.setattr(wh, "strip_forecast_verdicts", _same)
    if narrative is not None:
        async def _narr(c, p):
            return list(narrative)
        monkeypatch.setattr(wbs, "narrative_gate_findings", _narr)
    return rec, events


def _drain(items, cadence="quarterly"):
    stages = []

    async def _run():
        # One Black Swan per topic: the freeze refuses a topic with none.
        eos = {(a.get("topic") or "—"): [{"title": "Grid collapse"}] for a, _r, _p in items}
        async for u in wbs.run_pipeline(items, cadence=cadence, period_label="Q4 2026", eos_per_topic=eos):
            stages.append(u)
    asyncio.run(_run())
    return stages


def test_a_failed_synthesis_save_stops_the_build(monkeypatch):
    """The review stage used to re-read the old row and the render shipped
    the previous build's prose."""
    _full_pipeline(monkeypatch, save_error=ValueError("NaN is not valid JSON"))
    stages = []
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        async def _run():
            async for u in wbs.run_pipeline([(_assessment(), None, None)], cadence="quarterly",
                                            period_label="Q4 2026", eos_per_topic={}):
                stages.append((u["stage"], u["status"]))
        asyncio.run(_run())
    assert ("save", "failed") in stages
    assert not any(st == "complete" for st, _ in stages)
    assert "could not be saved" in ei.value.findings[0]["finding"]
    assert "NaN" in str(ei.value)  # the message names the reason for a failed job


def test_a_clean_build_reports_the_evidence_its_gates_passed(monkeypatch):
    _rec, events = _full_pipeline(monkeypatch)
    items = [(_assessment(), None, None)]
    stages = _drain(items)
    done = stages[-1]
    # No scenario has an assessment, so the bundle is blocked and says so.
    assert done["stage"] == "complete" and done["status"] == "revision_requested"
    assert done["payload"]["bundle_state"]["terminal_state"] == "blocked_final_report"
    assert any(f["artefact_key"] == "assessments" and "blocked_final_report" in f["finding"]
               for f in done["payload"]["findings"])
    started = next(u for u in stages if u["stage"] == "assessments" and u["status"] == "completed")
    assert started["payload"]["controller"] == "not_installed"
    assert done["payload"]["gated_hash"] == gates.fingerprint_from(items, events, None)["hash"]
    assert ("narrative_gates", "completed") in [(u["stage"], u["status"]) for u in stages]
    # The publication froze the evidence the gates passed (M3).
    assert _rec["sections"]["publication_snapshot"]["evidence_hash"] == done["payload"]["gated_hash"]


def test_claim_gates_run_on_a_build_with_nothing_to_write(monkeypatch):
    """A fully cached re-export wrote no prose, and still gets the claim checks."""
    _full_pipeline(monkeypatch, narrative=[{"severity": "error", "artefact_key": "exec_summary.letter",
                                            "finding": "says 10 confirming, canonical count is 11"}])
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        _drain([(_assessment(), None, None)])
    assert "canonical count is 11" in ei.value.findings[0]["finding"]


def test_topic_reports_skip_the_claim_gates(monkeypatch):
    _full_pipeline(monkeypatch, narrative=[{"severity": "error", "finding": "would block"}])
    assert _drain([(_assessment(), None, None)], cadence="topic_report")[-1]["stage"] == "complete"


def test_a_blocked_narrative_review_requests_revision_over_an_approval(monkeypatch):
    rec, _ = _full_pipeline(monkeypatch)
    import app.services.wiley_narrative_review as wnr

    async def _review(c, p, **kw):
        return {"verdict": "blocked", "errors": 1, "findings": [
            {"severity": "error", "target": "exec_summary.letter", "finding": "verdict from counts"},
            {"severity": "warning", "target": "x", "finding": "style"}]}
    monkeypatch.setattr(wnr, "review_and_repair", _review)
    monkeypatch.setattr(wbs, "_load_items_for_period", lambda c, p: _async_value([(_assessment(), None, None)]))
    # Force the review stage: the planner asks for the expert commentary.

    async def _agent(name, payload, **kw):
        return {"plan": [{"stage": "expert_commentary"}]} if name == "wiley_supervisor_agent" \
            else {"commentary": "New text."}
    monkeypatch.setattr(wbs, "_call_agent", _agent)
    done = _drain([(_assessment(), None, None)])[-1]
    assert done["status"] == "revision_requested"
    assert any("[narrative review] verdict from counts" in f["finding"] for f in done["payload"]["findings"])
    assert rec["reviews"][-1]["status"] == "revision_requested"


async def _async_value(v):
    return v


def test_render_refuses_evidence_that_changed_after_the_gates(tmp_path, monkeypatch):
    """Acceptance 8: a link judge landing while the writers ran must not put
    ungated counts on the deck, nor into the cache."""
    from datetime import datetime, timezone
    synth, items, events, _p = _good_inputs()
    monkeypatch.setattr(wds, "_render_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.database.get_database_instance", lambda: _Db())
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, items_=None: {
        "synth": synth, "payload": synth["payload"], "items": items, "events_by_topic": events,
        "topics_with_rows": {"Quantum"}})
    monkeypatch.setattr(gates, "_render_content", lambda c, p, inp, **kw: "content")
    gated_before = gates.fingerprint_from(items, events, synth["payload"]["coverage"])["hash"]
    events["Quantum"].append(_event(3, [_link("S1")]))  # judged while the writers ran

    async def _pipeline(cadence, **kw):
        return items, "Q4 2026", {}, {}, "approved", [], gated_before
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)
    import app.services.forecast_bundle_pptx as fbp
    monkeypatch.setattr(fbp, "build_bundle_pptx", lambda *a, **kw: pytest.fail("must not render"))
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=datetime(2026, 10, 17, tzinfo=timezone.utc)))
    assert "evidence changed while the bundle was being written" in ei.value.findings[0]["finding"]
    assert os.listdir(tmp_path) == []


def test_render_refuses_a_build_with_no_gated_evidence(tmp_path, monkeypatch):
    from datetime import datetime, timezone
    synth, items, events, _p = _good_inputs()
    monkeypatch.setattr(wds, "_render_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.database.get_database_instance", lambda: _Db())
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, items_=None: {
        "synth": synth, "payload": synth["payload"], "items": items, "events_by_topic": events,
        "topics_with_rows": {"Quantum"}})
    monkeypatch.setattr(gates, "_render_content", lambda c, p, inp, **kw: "content")

    async def _pipeline(cadence, **kw):
        return items, "Q4 2026", {}, {}, "approved", []
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=datetime(2026, 10, 17, tzinfo=timezone.utc)))
    assert "did not record the evidence its gates passed" in ei.value.findings[0]["finding"]


def test_cached_deck_runs_the_claim_gates(tmp_path, monkeypatch):
    when = _cached_setup(tmp_path, monkeypatch, [])

    async def _narr(c, p):
        return [{"severity": "error", "artefact_key": "narrative", "finding": "measured-share wording on an estimate"}]
    monkeypatch.setattr(wbs, "narrative_gate_findings", _narr)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when, from_saved=True))
    assert ei.value.findings[0]["finding"] == "measured-share wording on an estimate"
    _build_runs_pipeline_instead(monkeypatch, when)


def test_input_and_claim_gate_findings_are_reported_together(monkeypatch):
    def _input(c, p):
        raise wbs.BundleRequiresReviewError(c, p, [{"severity": "error", "finding": "no protocol"}])
    monkeypatch.setattr(wds, "_require_gates", _input)

    async def _narr(c, p):
        return [{"severity": "error", "finding": "wrong count"}]
    monkeypatch.setattr(wbs, "narrative_gate_findings", _narr)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.require_all_gates("quarterly", "Q4 2026"))
    assert [f["finding"] for f in ei.value.findings] == ["no protocol", "wrong count"]


# ── The claim-check wrapper itself ─────────────────────────────────────

def test_missing_claim_checks_fail_closed(monkeypatch):
    import app.services.wiley_narrative_review as wnr
    monkeypatch.delattr(wnr, "narrative_preflight_blocking", raising=False)
    out = asyncio.run(_REAL_NARRATIVE_GATE("quarterly", "Q4 2026"))
    assert len(out) == 1 and "not available" in out[0]["finding"] and out[0]["severity"] == "error"


def test_claim_checks_that_raise_fail_closed(monkeypatch):
    import app.services.wiley_narrative_review as wnr

    def _boom(c, p):
        raise RuntimeError("db down")
    monkeypatch.setattr(wnr, "narrative_preflight_blocking", _boom, raising=False)
    out = asyncio.run(_REAL_NARRATIVE_GATE("quarterly", "Q4 2026"))
    assert "could not run: db down" in out[0]["finding"]


@pytest.mark.parametrize("is_async", [False, True])
def test_claim_check_findings_are_normalised(monkeypatch, is_async):
    import app.services.wiley_narrative_review as wnr
    found = [{"severity": "error", "target": "exec_summary.letter", "finding": "10 vs 11"},
             {"severity": "warning", "finding": "style"}, "bare string problem"]

    def _sync(c, p):
        return found

    async def _async(c, p):
        return {"findings": found}
    monkeypatch.setattr(wnr, "narrative_preflight_blocking", _async if is_async else _sync, raising=False)
    out = asyncio.run(_REAL_NARRATIVE_GATE("quarterly", "Q4 2026"))
    assert [(f["artefact_key"], f["finding"]) for f in out] == [
        ("exec_summary.letter", "10 vs 11"), ("narrative", "bare string problem")]
    assert all(f["severity"] == "error" for f in out)


# ── Regenerate is gated ────────────────────────────────────────────────

def _regen_stubs(monkeypatch, problems, rec):
    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {}, "locked_keys": [], "topics": ["Quantum"]}

        def upsert_forecast_bundle_review(self, *a, **kw):
            rec.setdefault("reviews", []).append(kw)

        def get_forecast_bundle_review(self, c, p):
            return dict(rec.get("row") or {})

        def _execute_with_rollback(self, stmt, params=None, operation_name=None):
            rec.setdefault("cleared", []).append(params["s"])
            rec.setdefault("kept_held", []).append("held" in params)

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())
    monkeypatch.setattr(wbs, "_load_items_for_period", lambda c, p: _async_value([(_assessment(), None, None)]))
    monkeypatch.setattr(wbs, "_events_by_topic", lambda db, c, p: {})
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, items=None: {
        "synth": {}, "payload": {}, "items": items or [], "events_by_topic": {}, "topics_with_rows": set()})

    def _gates(c, p, **kw):
        rec["inputs"] = kw.get("inputs")
        return list(problems)
    monkeypatch.setattr(gates, "run_input_gates", _gates)

    async def _body(**kw):
        rec["body"] = kw["stage"]
        rec["body_events"] = kw.get("events_by_topic")
    monkeypatch.setattr(wbs, "_regenerate_stage_body", _body)
    monkeypatch.setattr(wbs, "link_audit_findings", lambda c, p: list(rec.get("audits") or []))
    monkeypatch.setenv("WILEY_SKIP_NARRATIVE_REVIEW", "1")


def test_regenerate_stops_on_the_input_gates_before_the_writer(monkeypatch):
    rec = {}
    _regen_stubs(monkeypatch, ["Quantum / S1: no evidence protocol for this period"], rec)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="briefing"))
    assert "no evidence protocol" in ei.value.findings[0]["finding"]
    assert "body" not in rec
    # The gates checked the one load the writer would get.
    assert rec["inputs"]["events_by_topic"] == {}


def test_regenerate_hands_the_gated_load_to_the_writer_and_keeps_a_reviewer_hold(monkeypatch):
    """The writer gets the gated events; the approval is cleared with
    keep_held, so a reviewer's revision_requested is not reset."""
    rec = {}
    _regen_stubs(monkeypatch, [], rec)

    async def _no_findings(c, p):
        return []
    monkeypatch.setattr(wbs, "narrative_gate_findings", _no_findings)
    asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="briefing"))
    assert rec["body"] == "briefing" and rec["body_events"] == {}
    assert rec["cleared"] == ["awaiting_approval"] and rec["kept_held"] == [True]


def test_regenerate_stops_on_the_link_audits_before_the_writer(monkeypatch):
    rec = {"audits": [{"severity": "error", "artefact_key": "events", "finding": "merged row 3 → survivor 1: lost link"}]}
    _regen_stubs(monkeypatch, [], rec)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="briefing"))
    assert ei.value.findings[-1]["finding"] == "merged row 3 → survivor 1: lost link"
    assert "body" not in rec


def _brief_gates(monkeypatch, reads):
    """require_all_gates over stub input gates; the facade returns the
    briefs in ``reads`` in turn (the input gates' read comes first)."""
    seq = iter(reads)

    class F(_Facade):
        def get_forecast_bundle_synthesis(self, c, p):
            return next(seq)

        def get_latest_forecast_assessment_by_topic(self, t):
            return _assessment()

        def get_forecast_bundle_review(self, c, p):
            return {}

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())

    monkeypatch.setattr(gates, "deck_overlays", lambda items: {})

    def key(s):
        return wds._brief_key(s, wds._saved_brief_items(D(), s), {})

    def _gates(c, p):
        return {"render_hash": "x", "brief_key": key(next(seq))}, {}
    monkeypatch.setattr(wds, "_require_gates", _gates)

    # The claim-gate re-read goes through the gates' loader.
    def _inputs(c, p, items=None):
        s = next(seq)
        return {"synth": s, "items": wds._saved_brief_items(D(), s)}
    monkeypatch.setattr(gates, "_load_inputs", _inputs)

    async def _narr(c, p):
        return []
    monkeypatch.setattr(wbs, "narrative_gate_findings", _narr)
    return key


def test_a_brief_saved_while_the_checks_ran_fails_the_gates(monkeypatch):
    old = {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "checked"}}}
    new = {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "unchecked"}}}
    _brief_gates(monkeypatch, [old, new])
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.require_all_gates("quarterly", "Q4 2026"))
    assert "changed while the checks ran" in ei.value.findings[0]["finding"]
    key = _brief_gates(monkeypatch, [old, old])
    fp, _ev = asyncio.run(wds.require_all_gates("quarterly", "Q4 2026"))
    assert fp["brief_key"] == key(old)


def test_html_export_refuses_a_brief_saved_after_the_checks(monkeypatch):
    """The export re-reads the brief after the gates and renders from that
    read; prose saved in between never reaches the export."""
    old = {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "checked"}}}
    new = {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "unchecked"}}}
    # export's first read, input gates, claim-gate re-read, export's re-read
    _brief_gates(monkeypatch, [old, old, old, new])
    import app.services.forecast_bundle_html as fbh
    monkeypatch.setattr(fbh, "build_bundle_html", lambda *a, **kw: pytest.fail("must not render"))
    from datetime import datetime, timezone
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle_html("quarterly", when=datetime(2026, 10, 17, tzinfo=timezone.utc)))
    assert "changed after the checks ran" in ei.value.findings[0]["finding"]


def test_regenerate_runs_the_claim_gates_on_what_it_wrote(monkeypatch):
    rec = {}
    _regen_stubs(monkeypatch, [], rec)

    async def _narr(c, p):
        return [{"severity": "error", "artefact_key": "narrative", "finding": "holding from one event"}]
    monkeypatch.setattr(wbs, "narrative_gate_findings", _narr)
    with pytest.raises(wbs.BundleRequiresReviewError):
        asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="exec_summary"))
    assert rec["body"] == "exec_summary"
    # The approval is cleared before the writer, then the errors hold the brief.
    assert rec["cleared"] == ["awaiting_approval", "revision_requested"]
    assert rec["reviews"][-1]["reviewer_findings"][0]["finding"] == "holding from one event"


def test_regenerate_that_passes_records_nothing(monkeypatch):
    rec = {}
    _regen_stubs(monkeypatch, [], rec)
    asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="cross_topic"))
    # No findings recorded, but the rewritten text voids any approval.
    assert rec["body"] == "cross_topic" and "reviews" not in rec
    assert rec["cleared"] == ["awaiting_approval"]


def test_regenerate_keeps_the_reviewers_findings_and_replaces_only_narrative_checks(monkeypatch):
    """Review 19 Oct 2026: a failing Regenerate overwrote the LLM reviewer's
    findings with its own, so the reviewer's letter error vanished, and a
    later passing Regenerate left stale narrative errors on the row."""
    reviewer = {"severity": "error", "artefact_key": "exec_summary.letter", "finding": "letter misnames S1"}
    rec = {"row": {"status": "revision_requested", "reviewer_findings": [reviewer]}}
    _regen_stubs(monkeypatch, [], rec)
    narr = [[{"severity": "error", "artefact_key": "narrative", "finding": "count 3 vs 2"}]]

    async def _narr(c, p):
        return narr[0]
    monkeypatch.setattr(wbs, "narrative_gate_findings", _narr)
    with pytest.raises(wbs.BundleRequiresReviewError):
        asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="briefing"))
    saved = rec["reviews"][-1]["reviewer_findings"]
    assert saved[0] == reviewer
    assert [(f["finding"], f["source"]) for f in saved[1:]] == [("count 3 vs 2", "narrative_check")]
    # The next Regenerate passes: the stale narrative error goes, the
    # reviewer's error stays, and so does the hold.
    rec["row"] = {"status": "revision_requested", "reviewer_findings": saved}
    rec["cleared"] = []
    narr[0] = []
    asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="briefing"))
    assert rec["reviews"][-1]["reviewer_findings"] == [reviewer]
    assert rec["cleared"] == ["awaiting_approval"]  # the keep_held clear only


def test_a_passing_regenerate_lifts_a_hold_that_only_narrative_checks_made(monkeypatch):
    stale = {"severity": "error", "artefact_key": "narrative", "finding": "old", "source": "narrative_check"}
    warn = {"severity": "warning", "artefact_key": "x", "finding": "style"}
    rec = {"row": {"status": "revision_requested", "reviewer_findings": [warn, stale]}}
    _regen_stubs(monkeypatch, [], rec)

    async def _none(c, p):
        return []
    monkeypatch.setattr(wbs, "narrative_gate_findings", _none)
    asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="briefing"))
    assert rec["reviews"][-1]["reviewer_findings"] == [warn]
    assert rec["cleared"] == ["awaiting_approval", "awaiting_approval"]
    assert rec["kept_held"] == [True, False]


def test_regenerate_events_and_topic_reports_are_not_gated(monkeypatch):
    rec = {}
    _regen_stubs(monkeypatch, ["would block"], rec)
    asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="events"))
    asyncio.run(wbs.regenerate_single_stage(cadence="topic_report", period_label="x", stage="briefing"))
    assert "published" not in rec
    with pytest.raises(ValueError):
        asyncio.run(wbs.regenerate_single_stage(cadence="quarterly", period_label="Q4 2026", stage="nope"))


# ── Extraction against the current protocol ───────────────────────────

def _proto(window=("2026-09-21", "2026-10-15"), sources=(), version=1):
    return {"window": {"start": window[0], "as_of": window[1]}, "version": version,
            "source_topics": [{"topic": t, "reason": ""} for t in sources]}


def test_extraction_matching_the_protocol_passes():
    synth, items, events, _p = _good_inputs()
    protocols = {"Quantum": {"S1": _proto(), "S2": _proto()}}
    assert gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols) == []


def test_a_protocol_rebuilt_with_a_later_as_of_fails():
    synth, items, events, _p = _good_inputs()
    protocols = {"Quantum": {"S1": _proto(("2026-09-21", "2026-10-19")), "S2": _proto(("2026-09-21", "2026-10-19"))}}
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert out == ["Quantum: extraction read the window 2026-09-21 to 2026-10-15, but the protocol's window is "
                   "2026-09-21 to 2026-10-19; run extraction again"]


def test_a_sister_topic_on_the_protocol_is_search_scope_not_reader_scope():
    """21 Oct 2026: the reader read every sister topic the protocol writer
    attached, in full, once per Wiley topic (58,463 reads for six topics
    whose own windows held 4,350 articles). Sister topics are the directed
    search's scope now; the gate no longer asks the reader to cover them."""
    synth, items, events, _p = _good_inputs()
    protocols = {"Quantum": {"S1": _proto(sources=["University Grants"]), "S2": _proto()}}
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert out == []


def test_a_newer_protocol_version_fails_when_the_record_lists_versions():
    synth, items, events, _p = _good_inputs()
    synth["payload"]["extraction_coverage"]["Quantum"]["protocol_versions"] = {"S1": 1, "S2": 1}
    protocols = {"Quantum": {"S1": _proto(version=2), "S2": _proto()}}
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert out == ["Quantum: extraction ran against older protocol versions for S1; run extraction again"]


def test_recount_uses_the_protocol_window_and_the_readers_topics(monkeypatch):
    """The recount reads the protocol's window (a protocol rebuilt with a
    later as-of must not pass on the record's own window) over the topics
    the reader covers; the protocol's sister topics are search scope, not
    reader scope (21 Oct 2026)."""
    synth, items, events, _ = _good_inputs()
    _gate_db(monkeypatch, synth, _rows(events))
    import app.database as adb
    fac = adb.get_database_instance().facade
    calls = []
    real = fac.list_window_articles

    def _spy(topics, start, as_of, **kw):
        calls.append((list(topics), str(start), str(as_of)))
        return real(topics, start, as_of, **kw)
    fac.list_window_articles = _spy
    import app.services.wiley_evidence_search as wes
    protocols = {"Quantum": {"S1": _proto(("2026-09-21", "2026-10-19"), sources=["Grants"]), "S2": _proto()}}
    monkeypatch.setattr(wes, "latest_protocols", lambda c, p, **kw: protocols)
    out = gates.run_input_gates("quarterly", "Q4 2026", items=items)
    assert calls == [(["Quantum"], "2026-09-21", "2026-10-19")]
    assert any("protocol's window is 2026-09-21 to 2026-10-19" in m for m in out)


# ── Hand-set links ─────────────────────────────────────────────────────

def test_links_are_judged_one_at_a_time_on_a_hand_edited_row():
    synth, items, events, protocols = _good_inputs()
    undecided = [{"scenario": "S1", "direction": "confirms"}]
    stamped = [{"scenario": "S1", "direction": "confirms", "decided_by": "hand:analyst", "locked": True}]
    events["Quantum"].append({**_event(3, stamped), "hand_fields": ["scenario_relevance"]})
    events["Quantum"].append({**_event(4, undecided), "origin": "manual"})
    assert gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols) == []
    # scenario_relevance in hand_fields does not vouch for an unstamped link.
    events["Quantum"].append({**_event(5, undecided), "hand_fields": ["scenario_relevance"]})
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert len(out) == 1 and "event 5" in out[0]


def test_a_direction_click_on_one_link_leaves_its_sibling_undecided():
    """The editor sends the whole link list on a click. Only the changed
    link is stamped; the other stays undecided and fails the gate."""
    from app.routes.forecast_assessment_routes import merge_link_patch
    synth, items, events, protocols = _good_inputs()
    stored = [{"scenario": "S1", "direction": "confirms"}, {"scenario": "S2", "direction": "confirms"}]
    sent = [{"scenario": "S1", "direction": "counters"}, {"scenario": "S2", "direction": "confirms"}]
    links = merge_link_patch(stored, sent, "analyst", "2026-10-19T00:00:00+00:00")
    s1, s2 = links
    assert s1["locked"] and s1["decided_by"] == "hand:analyst"
    assert not s2.get("locked") and not s2.get("decided_by")
    events["Quantum"].append({**_event(9, links), "hand_fields": ["scenario_relevance"],
                              "edited_by": "analyst"})
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert len(out) == 1 and "event 9 → S2 (confirms)" in out[0] and "S1" not in out[0].split("e.g.")[1]


def test_a_hand_note_alone_does_not_vouch_for_the_links():
    """A "hand" note on edited_by (a review round, or the editor's stamp
    before 19 Oct 2026) must not exempt the row's links from the gate."""
    synth, items, events, protocols = _good_inputs()
    events["Quantum"].append({**_event(6, [{"scenario": "S1", "direction": "confirms"}]),
                              "edited_by": "hand: editor", "hand_fields": ["include_in_deck"]})
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert len(out) == 1 and "event 6" in out[0]


@pytest.mark.parametrize("skipped, needle", [
    ({"not_analyzed": 3, "no_alignment_score": 0, "low_alignment": 0}, "3 approved articles in the window were never analysed"),
    ({"not_analyzed": 0, "no_alignment_score": 2, "low_alignment": 0}, "2 analysed articles in the window have no alignment score"),
    ({"error": "OperationalError: gone"}, "could not count the approved articles it skipped"),
    (None, "no count of approved articles it skipped"),
])
def test_approved_articles_the_extraction_skipped_fail(skipped, needle):
    synth, items, events, protocols = _good_inputs()
    synth["payload"]["extraction_coverage"]["Quantum"]["approved_skipped_by_filters"] = skipped
    out = gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols)
    assert len(out) == 1 and needle in out[0]


def test_low_alignment_skips_are_recorded_not_failed():
    synth, items, events, protocols = _good_inputs()
    synth["payload"]["extraction_coverage"]["Quantum"]["approved_skipped_by_filters"]["low_alignment"] = 400
    assert gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols) == []


def test_swapping_a_cited_event_changes_the_lock_hash():
    """Same counts, different event: locked prose may name the old one."""
    _synth, items, events, _p = _good_inputs()
    cov = {"Quantum": {"S1": COVERED, "S2": COVERED}}
    before = gates.fingerprint_from(items, events, cov)
    swapped = {"Quantum": [_event(7, [_link("S1")]), events["Quantum"][1]]}
    after = gates.fingerprint_from(items, swapped, cov)
    assert [s["n_support"] for s in before["scenarios"]] == [s["n_support"] for s in after["scenarios"]]
    assert before["hash"] != after["hash"]
    diff = gates.fingerprint_diff(before, after)
    assert diff == ["Quantum / S1: supporting events changed (removed [1], added [7])"]


def test_a_direction_click_from_an_old_client_keeps_every_decision():
    """The editor sent {scenario, direction} only; the stored rejection,
    lock and judge fields survive, and the changed link is stamped."""
    from app.routes.forecast_assessment_routes import merge_link_patch
    stored = [{"scenario": "S1", "direction": "confirms", "decided_by": "link judge", "text_hash": "h1"},
              {"scenario": "S2", "direction": "counters", "rejected": True, "rejected_by": "hand: oliver"},
              {"scenario": "S3", "direction": "confirms", "locked": True, "decided_by": "hand:ana"}]
    sent = [{"scenario": "S1", "direction": "counters"}, {"scenario": "S2", "direction": "counters"},
            {"scenario": "S3", "direction": "confirms"}]
    out = merge_link_patch(stored, sent, "oliver", "2026-10-19T09:00:00+00:00")
    s1, s2, s3 = out
    assert s1["direction"] == "counters" and s1["decided_by"] == "hand:oliver" and s1["locked"] is True
    assert s1["decided_at"] == "2026-10-19T09:00:00+00:00" and s1["text_hash"] == "h1"
    assert s2 == stored[1]
    assert s3 == stored[2]


def test_a_rejection_is_never_lifted_and_left_out_links_are_kept():
    from app.routes.forecast_assessment_routes import merge_link_patch
    stored = [{"scenario": "S1", "direction": "confirms", "rejected": True, "rejected_by": "link judge"},
              {"scenario": "S2", "direction": "confirms", "candidate": True}]
    out = merge_link_patch(stored, [{"scenario": "S1", "direction": "confirms", "rejected": False}], "x", "t")
    assert out[0]["rejected"] is True and out[0]["rejected_by"] == "link judge"
    assert out[1] == stored[1]


def test_a_new_link_and_a_candidate_click_are_hand_decisions():
    from app.routes.forecast_assessment_routes import merge_link_patch
    stored = [{"scenario": "S1", "direction": "confirms", "candidate": True}]
    out = merge_link_patch(stored, [{"scenario": "S1", "direction": "counters", "candidate": True},
                                    "S4"], "x", "t")
    assert out[0]["direction"] == "counters" and "candidate" not in out[0] and out[0]["locked"] is True
    assert out[1] == {"scenario": "S4", "direction": "neutral", "decided_by": "hand:x", "decided_at": "t",
                      "locked": True}


def test_merged_links_pass_the_undecided_link_gate():
    from app.routes.forecast_assessment_routes import merge_link_patch
    synth, items, events, protocols = _good_inputs()
    links = merge_link_patch([{"scenario": "S1", "direction": "confirms"}],
                             [{"scenario": "S1", "direction": "counters"}], "x", "t")
    events["Quantum"].append(_event(3, links))
    assert gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols) == []


def test_editor_keeps_every_link_field():
    src = open(os.path.join(os.path.dirname(__file__), "..", "ui", "src", "components",
                            "QuarterlyBriefEditor.tsx")).read()
    body = src[src.index("function _normRel"):src.index("function EventTable")]
    assert "{ ...r, direction" in body
    assert "{ scenario: r.scenario, direction" not in body


# ── Overlay baseline validation ────────────────────────────────────────

def _overlay(**sc):
    base = {"deck_scenario_name": "S1", "horizon": "h1", "consensus_pct": 40}
    base.update(sc)
    return {"topic": "T", "deck_scenarios": {"s1": base}}


def test_measured_share_needs_its_numbers():
    from app.routes.forecast_assessment_routes import _validate_overlay
    out = _validate_overlay(_overlay(basis_kind="measured_source_share"), "T")
    assert any("basis_numerator" in m for m in out) and any("basis_denominator" in m for m in out)
    assert any("basis_as_of" in m for m in out) and any("basis_source_assessment_id" in m for m in out)
    good = dict(basis_kind="measured_source_share", basis_numerator=8, basis_denominator=20,
                basis_as_of="2026-09-21", basis_source_assessment_id="a1")
    assert _validate_overlay(_overlay(**good), "T") == []
    out = _validate_overlay(_overlay(**{**good, "basis_numerator": 9}), "T")
    assert out == ["deck_scenarios['s1']: consensus_pct 40 is not basis_numerator / basis_denominator "
                   "(9 of 20 is 45%)"]
    assert _validate_overlay(_overlay(**{**good, "basis_denominator": 0}), "T")


def test_unknown_basis_kind_is_rejected_and_estimates_pass():
    from app.routes.forecast_assessment_routes import _validate_overlay
    assert _validate_overlay(_overlay(basis_kind="guess"), "T") == [
        "deck_scenarios['s1']: basis_kind 'guess' must be one of measured_source_share, model_estimate, unavailable"]
    assert _validate_overlay(_overlay(basis_kind="model_estimate"), "T") == []
    assert _validate_overlay(_overlay(basis_kind="unavailable", consensus_pct=None), "T") == []


# ── Routes: preview deck gated, gate failures are 409 ──────────────────

def _route_db(monkeypatch):
    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "x"}}}

        def get_forecast_bundle_review(self, c, p):
            return {"status": "approved"}

        def list_extracted_events(self, **kw):
            raise AssertionError("the preview must not use the fail-open event loader")

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())


def test_preview_deck_is_gated(monkeypatch):
    import app.routes.forecast_assessment_routes as far
    _route_db(monkeypatch)
    monkeypatch.setattr(far, "_editor_enabled", lambda: True)
    monkeypatch.setattr(wbs, "_load_items_for_period", lambda c, p: _async_value([(_assessment(), None, None)]))

    async def _refuse(c, p):
        raise wbs.BundleRequiresReviewError(c, p, [{"severity": "error", "finding": "no search ledger"}])
    monkeypatch.setattr(wds, "require_all_gates", _refuse)
    import app.services.forecast_bundle_pptx as fbp
    monkeypatch.setattr(fbp, "build_bundle_pptx", lambda *a, **kw: pytest.fail("must not render"))
    resp = asyncio.run(far.preview_brief_pptx("quarterly", "Q4 2026"))
    assert resp.status_code == 409
    assert json.loads(resp.body)["findings"][0]["finding"] == "no search ledger"


def test_preview_deck_renders_the_gated_events(monkeypatch):
    import app.routes.forecast_assessment_routes as far
    _route_db(monkeypatch)
    monkeypatch.setattr(far, "_editor_enabled", lambda: True)
    monkeypatch.setattr(wds, "_saved_brief_items", lambda db, synth: [(_assessment(), None, None)])
    gated = {"Quantum": [_event(9, [_link("S1")])]}

    async def _pass(c, p):
        return {"render_hash": "x"}, gated
    monkeypatch.setattr(wds, "require_all_gates", _pass)
    monkeypatch.setattr(wds, "_data_quality_note", lambda: None)
    # The preview renders from the publication snapshot only (M3).
    snap = _snap_for([(_assessment(), None, None)], gated)
    _use_snapshot(monkeypatch, snap)
    got = {}
    import app.services.forecast_bundle_pptx as fbp
    monkeypatch.setattr(fbp, "build_bundle_pptx", lambda *a, **kw: got.update(kw) or b"PPTX")
    resp = asyncio.run(far.preview_brief_pptx("quarterly", "Q4 2026"))
    assert resp.status_code == 200 and got["events_by_topic"] == gated
    assert got["publication"]["hash"] == snap["hash"] and resp.headers["X-Publication-Hash"] == snap["hash"]


@pytest.mark.parametrize("route,fn", [("export_bundle_pptx", "generate_bundle"),
                                      ("export_bundle_markdown", "generate_bundle_markdown"),
                                      ("export_bundle_html", "generate_bundle_html"),
                                      ("export_bundle_docx", "generate_bundle_docx")])
def test_bundle_routes_return_409_with_the_findings(monkeypatch, route, fn):
    import app.routes.forecast_assessment_routes as far

    async def _refuse(cadence, **kw):
        raise wbs.BundleRequiresReviewError(cadence, "Q4 2026", [{"severity": "error", "finding": "read 1 of 9"}])
    monkeypatch.setattr(wds, fn, _refuse)
    resp = asyncio.run(getattr(far, route)(cadence="quarterly", updates_only=False))
    body = json.loads(resp.body)
    assert resp.status_code == 409 and body["findings"][0]["finding"] == "read 1 of 9"


def test_a_saved_topic_with_no_assessment_fails_the_gates(monkeypatch):
    """A saved topic whose assessment cannot be loaded is reported, not
    skipped; skipping it left its scenarios unchecked (integration dry run,
    19 Oct 2026: 'Open Science Transition' dropped out of every gate)."""
    class F(_Facade):
        def get_forecast_bundle_synthesis(self, c, p):
            return {"topics": ["Quantum", {"topic": "Open Science Transition"}], "payload": {}}

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())
    monkeypatch.setattr(wbs, "latest_assessment_for_bundle_topic",
                        lambda db, name: _assessment() if name == "Quantum" else None)
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)
    monkeypatch.setattr(gates, "_load_events", lambda c, p: ({}, set()))
    inp = gates._load_inputs("quarterly", "Q4 2026")
    assert inp["missing_topics"] == ["Open Science Transition"] and len(inp["items"]) == 1

    monkeypatch.setattr(gates, "_load_recount", lambda *a, **kw: {})
    monkeypatch.setattr(gates, "gates_from", lambda **kw: [])
    monkeypatch.setattr("app.services.wiley_evidence_search.latest_protocols", lambda c, p: {})
    out = gates.run_input_gates("quarterly", "Q4 2026", inputs=inp)
    assert out == ["Open Science Transition: saved in the brief, but no assessment could be loaded for it, "
                   "so its scenarios were not checked"]


# ── 19 Oct 2026, M1 b5: editor links, PATCH scope, render races ────────

def test_a_direction_change_on_a_rejected_link_is_refused():
    """The ui-next editor sends a rejected chip back with a new direction.
    Saving it recorded a rejection of a direction nobody rejected and locked
    the scenario; now it is refused and nothing changes."""
    from app.routes.forecast_assessment_routes import LinkRejectedError, merge_link_patch
    stored = [{"scenario": "S", "direction": "confirms", "rejected": True, "rejected_by": "link judge"}]
    with pytest.raises(LinkRejectedError) as ei:
        merge_link_patch(stored, [{"scenario": "S", "direction": "counters"}], "ed", "t")
    assert '"S" is rejected' in str(ei.value)
    # Sent back unchanged (or with no direction): kept exactly as stored.
    for sent in ({"scenario": "S", "direction": "confirms"}, {"scenario": "S"}):
        assert merge_link_patch(stored, [sent], "ed", "t") == stored


def test_a_client_cannot_reject_a_link_through_the_patch():
    from app.routes.forecast_assessment_routes import merge_link_patch
    out = merge_link_patch([{"scenario": "S", "direction": "confirms"}],
                           [{"scenario": "S", "direction": "confirms", "rejected": True, "rejected_by": "x"}],
                           "ed", "t")
    assert out == [{"scenario": "S", "direction": "confirms"}]


class _LockConn:
    """A connection that records statements; the row holds ``links``."""

    def __init__(self, links):
        self.links, self.sql, self.done = links, [], []

    def execute(self, stmt, params=None):
        self.sql.append((str(stmt), params))

        class R:
            def fetchone(_s):
                return (json.dumps(self.links),)
        return R()

    def commit(self):
        self.done.append("commit")

    def rollback(self):
        self.done.append("rollback")

    def close(self):
        self.done.append("close")


def _lock_db(conn, row):
    class F:
        def _get_connection(self):
            return conn

        def get_extracted_event(self, i):
            return dict(row)

        def patch_extracted_event(self, i, fields, hand=False):
            F.patched = (fields, hand)
            return {"id": i}

    class D:
        facade = F()
    return D


def test_link_merge_reads_and_writes_under_one_row_lock():
    import app.routes.forecast_assessment_routes as far
    conn = _LockConn([{"scenario": "S", "direction": "confirms"}])
    out = far._merge_links_locked(_lock_db(conn, {})(), 5, [{"scenario": "S", "direction": "counters"}],
                                  "ed", "t")
    assert out[0]["direction"] == "counters" and out[0]["locked"] is True
    (sel, _), (upd, params) = conn.sql
    assert sel.endswith("FOR UPDATE") and upd.startswith("UPDATE extracted_events SET scenario_relevance")
    assert "UNION SELECT 'scenario_relevance'" in upd and json.loads(params["links"]) == out
    assert conn.done == ["commit", "close"]


def test_patch_on_a_rejected_link_answers_409_and_writes_nothing(monkeypatch):
    import app.database
    import app.routes.forecast_assessment_routes as far
    from fastapi import HTTPException
    conn = _LockConn([{"scenario": "S", "direction": "confirms", "rejected": True}])
    D = _lock_db(conn, {"id": 5, "actor": "A"})
    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    monkeypatch.setattr(far, "_editor_enabled", lambda: True)
    with pytest.raises(HTTPException) as ei:
        asyncio.run(far.patch_brief_event(5, far._EventPatch(
            scenario_relevance=[{"scenario": "S", "direction": "counters"}])))
    assert ei.value.status_code == 409 and "lift the rejection" in ei.value.detail
    assert len(conn.sql) == 1 and conn.done == ["rollback", "close"]
    assert not hasattr(D.facade, "patched")


def test_patch_marks_only_the_fields_that_changed(monkeypatch):
    """The edit form sends every field. An untouched date sent back must not
    become hand-set, or the window and precedence checks skip it for good."""
    import app.database
    import app.routes.forecast_assessment_routes as far
    row = {"id": 5, "actor": "A", "action": "b", "subject": "c", "event_date": "2026-10-01",
           "magnitude_value": 3, "source_urls": ["u"], "include_in_deck": True}
    D = _lock_db(_LockConn([]), row)
    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    monkeypatch.setattr(far, "_editor_enabled", lambda: True)
    asyncio.run(far.patch_brief_event(5, far._EventPatch(
        actor="A", action="b", subject="new", event_date="2026-10-01", magnitude_value=3.0, source_urls=["u"])))
    assert D.facade.patched == ({"subject": "new", "edited_by": "editor"}, True)
    del D.facade.__class__.patched
    # Nothing changed: no write, so nothing becomes hand-set.
    got = asyncio.run(far.patch_brief_event(5, far._EventPatch(include_in_deck=True, edited_by="ed")))
    assert got["event"] == row and not hasattr(D.facade, "patched")


def _render_race(monkeypatch, tmp_path, reads, narrative=()):
    """A fresh build whose render loads the saved brief from ``reads`` in
    turn (render load, then the re-read after the claim checks)."""
    synth, items, events, _p = _good_inputs()
    seq = iter(reads)
    monkeypatch.setattr(wds, "_render_cache_dir", lambda: str(tmp_path))
    monkeypatch.setattr("app.database.get_database_instance", lambda: _Db())

    gated = gates.fingerprint_from(items, events, synth["payload"]["coverage"])["hash"]

    def _inputs(c, p, items_=None):
        letter = next(seq)
        payload = {**synth["payload"], "exec_summary": {"letter": letter}}
        # The build froze each saved brief (M3).
        payload["publication_snapshot"] = _snap_for(items, events, payload, evidence_hash=gated)
        s = {**synth, "payload": payload}
        return {"synth": s, "payload": payload, "items": items, "events_by_topic": events,
                "topics_with_rows": {"Quantum"}}
    monkeypatch.setattr(gates, "_load_inputs", _inputs)
    monkeypatch.setattr(gates, "_render_content", lambda c, p, inp, **kw: "content")

    async def _pipeline(cadence, **kw):
        return items, "Q4 2026", {}, {}, "approved", [], gated
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _pipeline)

    async def _narr(c, p):
        return list(narrative)
    monkeypatch.setattr(wbs, "narrative_gate_findings", _narr)
    import app.services.forecast_bundle_pptx as fbp
    monkeypatch.setattr(fbp, "build_bundle_pptx", lambda *a, **kw: kw["bundle_synthesis"]["exec_summary"]["letter"].encode())
    monkeypatch.setattr(wds, "_data_quality_note", lambda: None)


def test_prose_saved_after_the_pipeline_gates_is_checked_again(tmp_path, monkeypatch):
    """The pipeline's claim checks run before the reviewer (minutes). Prose
    an editor saves in that window is checked again before the render."""
    from datetime import datetime, timezone
    when = datetime(2026, 10, 17, tzinfo=timezone.utc)
    bad = [{"severity": "error", "artefact_key": "exec_summary", "finding": "holding from one event"}]
    _render_race(monkeypatch, tmp_path, ["saved later", "saved later"], narrative=bad)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when))
    assert ei.value.findings == bad and os.listdir(tmp_path) == []
    # The brief changes while the checks run: refused, nothing cached.
    _render_race(monkeypatch, tmp_path, ["checked", "changed"])
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.generate_bundle("quarterly", when=when))
    assert "changed while the claim checks ran" in ei.value.findings[0]["finding"]
    _render_race(monkeypatch, tmp_path, ["checked", "checked"])
    assert asyncio.run(wds.generate_bundle("quarterly", when=when))[0] == b"checked"


def test_a_topic_prose_edit_after_the_checks_is_refused_by_the_exports(monkeypatch):
    """brief_key covers each topic's saved prose and locks, not only the
    synthesis payload."""
    brief = {"topics": ["Quantum"], "payload": {"exec_summary": {"letter": "x"}}}
    checked = _assessment()
    checked["summary"] = {"topic_briefing": {"lede": "checked"}}
    edited = {**checked, "summary": {"topic_briefing": {"lede": "unchecked"}}}
    locked = {**checked, "summary_locked_keys": ["topic_briefing.lede"]}
    key = wds._brief_key(brief, [(checked, None, None)], {})
    assert key != wds._brief_key(brief, [(edited, None, None)], {})
    assert key != wds._brief_key(brief, [(locked, None, None)], {})
    monkeypatch.setattr(gates, "deck_overlays", lambda items: {})

    class D:
        class facade:
            @staticmethod
            def get_forecast_bundle_synthesis(c, p):
                return brief
    monkeypatch.setattr(wds, "_saved_brief_items", lambda db, s: [(edited, None, None)])
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        wds._checked_brief_items(D, "quarterly", "Q4 2026", {"brief_key": key})
    assert "changed after the checks ran" in ei.value.findings[0]["finding"]
    monkeypatch.setattr(wds, "_saved_brief_items", lambda db, s: [(checked, None, None)])
    assert wds._checked_brief_items(D, "quarterly", "Q4 2026", {"brief_key": key})[1][0][0] is checked


def test_preview_reads_its_topics_after_the_gates(monkeypatch):
    import app.routes.forecast_assessment_routes as far
    _route_db(monkeypatch)
    monkeypatch.setattr(far, "_editor_enabled", lambda: True)
    order = []

    async def _pass(c, p):
        order.append("gates")
        return {"render_hash": "x"}, {}
    monkeypatch.setattr(wds, "require_all_gates", _pass)
    monkeypatch.setattr(wds, "_saved_brief_items", lambda db, s: order.append("items") or [(_assessment(), None, None)])
    monkeypatch.setattr(wbs, "_load_items_for_period", lambda c, p: pytest.fail("topics read before the gates"))
    monkeypatch.setattr(wds, "_data_quality_note", lambda: None)
    _use_snapshot(monkeypatch, _snap_for([(_assessment(), None, None)], {}))
    import app.services.forecast_bundle_pptx as fbp
    monkeypatch.setattr(fbp, "build_bundle_pptx", lambda *a, **kw: b"PPTX")
    assert asyncio.run(far.preview_brief_pptx("quarterly", "Q4 2026")).status_code == 200
    assert order == ["gates", "items"]


def test_exec_payload_never_puts_article_share_beside_a_measured_share():
    meas = (_assessment(verdicts=[{**_verdict("S1", pct=50, kind="measured_source_share"),
                                   "current_consensus_pct": 30.0}]), None, None)
    detail = wbs._exec_summary_payload([meas], "Q4 2026", {}, {})["per_topic_detail"][0]
    assert "article_share_pct" not in json.dumps(detail) and "vs_deck_overlay" not in detail


# ── Release approval: only a person releases a bundle (19 Oct 2026) ───

def test_a_rebuild_stores_the_reviewers_approval_as_awaiting_a_person(monkeypatch):
    """The reviewer always runs, even over an earlier approval, and its own
    "approved" is stored as awaiting_approval with the approver cleared."""
    rec, _ = _full_pipeline(monkeypatch, review_status="approved")
    # This test is about the review row, so the bundle state is set ready
    # (a blocked bundle has its own test).
    monkeypatch.setattr(wbs, "bundle_state_from", lambda snap: {
        "state": "ready", "terminal_state": "ready_for_final_approval", "counts": {}, "not_assessed": []})
    done = _drain([(_assessment(), None, None)])
    assert any(u["stage"] == "reviewer" and u["status"] == "completed" for u in done)
    assert not any(u.get("status") == "skipped_already_approved" for u in done)
    cleared = [r for r in rec["reviews"] if r.get("cleared")]
    assert cleared and cleared[-1]["status"] == "awaiting_approval"
    assert all(r.get("status") != "approved" for r in rec["reviews"])


def test_a_failed_reviewer_call_is_not_a_clean_review(monkeypatch):
    """_call_agent returns {} on a model or JSON failure: no review happened."""
    rec, _ = _full_pipeline(monkeypatch, reviewer={})
    monkeypatch.setattr(wbs, "bundle_state_from", lambda snap: {
        "state": "ready", "terminal_state": "ready_for_final_approval", "counts": {}, "not_assessed": []})
    done = _drain([(_assessment(), None, None)])[-1]
    assert done["status"] == "revision_requested"
    assert [f["artefact_key"] for f in done["payload"]["findings"]] == ["reviewer"]
    assert "reviewer did not run" in done["payload"]["findings"][0]["finding"]
    cleared = [r for r in rec["reviews"] if r.get("cleared")]
    assert cleared[-1]["status"] == "revision_requested"


def test_review_status_for_maps_only_errors_to_a_hold():
    assert wbs.review_status_for("revision_requested") == "revision_requested"
    for v in ("approved", "approved_with_warnings", None):
        assert wbs.review_status_for(v) == "awaiting_approval"


def test_release_hash_ignores_the_review_status_and_the_approval_record():
    synth, items, _e, _p = _good_inputs()
    a = gates.render_content_from(synth, items, {"status": "awaiting_approval"}, {}, with_review=False)
    b = gates.render_content_from(synth, items, {"status": "approved"}, {}, with_review=False)
    recorded = {**synth, "payload": {**synth["payload"], gates.RELEASE_KEY: {"release_hash": "x"}}}
    c = gates.render_content_from(recorded, items, {"status": "approved"}, {}, with_review=False)
    assert a == b == c
    edited = {**synth, "payload": {**synth["payload"], "exec_summary": {"letter": "edited"}}}
    assert gates.render_content_from(edited, items, {}, {}, with_review=False) != a


_APPROVED = {"status": "approved", "approved_by": "oliver", "approved_at": "2026-10-19T10:00:00+00:00"}
# The release manifest the stub render below gives (M3).
_MANIFEST = {"publication_hash": "pub1", "renderer_version": "r", "files": {"pptx": "d"}, "manifest_hash": "m1"}
_RECORD = {"release_hash": "h1", "approved_by": "oliver", "approved_at": "2026-10-19T12:00:00+02:00",
           "publication_hash": "pub1", "manifests": {"full": _MANIFEST, "updates": _MANIFEST}}


def test_release_problems_pass_only_a_persons_approval_of_this_content():
    assert wds.release_problems(_APPROVED, _RECORD, {"release_hash": "h1"}) == []
    # The LLM reviewer's own verdicts, and an approval with no approver.
    for row in ({"status": "approved"}, {"status": "approved_with_warnings"},
                {"status": "awaiting_approval"}, {"status": "under_review"}, {"status": "awaiting_synth"},
                {**_APPROVED, "approved_by": None}, {**_APPROVED, "approved_at": None}, {}):
        assert wds.release_problems(row, _RECORD, {"release_hash": "h1"}), row
    # Approved, then edited: the content hash moved.
    probs = wds.release_problems(_APPROVED, _RECORD, {"release_hash": "h2"})
    assert any("changed after the approval" in p for p in probs)
    # No record of what was approved (an approval made by the old code).
    assert wds.release_problems(_APPROVED, None, {"release_hash": "h1"})
    # A different approval on the row than the one recorded.
    assert wds.release_problems({**_APPROVED, "approved_by": "someone"}, _RECORD, {"release_hash": "h1"})


def _deliver_stubs(monkeypatch, review, record, fp_hash):
    sent = {"emails": [], "rendered": 0, "shipped": []}

    class F:
        def get_forecast_bundle_review(self, c, p):
            return dict(review)

        def get_forecast_topic_delivery_configs(self):
            return [{"topic": "Quantum", "recipient_email": "a@example.com"}]

        def upsert_forecast_bundle_review(self, *a, **kw):
            sent["shipped"].append(kw)

        def set_bundle_payload_path(self, c, p, section, key, value):
            sent.setdefault("kept", []).append((section, key, value))
            return True

        def set_forecast_topic_last_delivered(self, t, now):
            pass

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())

    async def _gates(c, p):
        return {"release_hash": fp_hash, "brief_key": "k"}, {"Quantum": []}
    monkeypatch.setattr(wds, "require_all_gates", _gates)
    synth = {"payload": {"exec_summary": {"letter": "L"}, gates.RELEASE_KEY: record}, "topics": ["Quantum"]}
    monkeypatch.setattr(wds, "_checked_brief_items",
                        lambda db, c, p, fp: (synth, [({"topic": "Quantum", "id": 1}, None, None)]))

    # Every format renders from the approved snapshot; the manifest is what
    # the approval recorded.
    async def _snap(c, p, fp, **kw):
        assert kw.get("allow_refreeze") is False, "the send path never freezes a new snapshot"
        return {"hash": "pub1"}, False
    monkeypatch.setattr(wds, "_publication_for_render", _snap)

    def _render(snap, *, updates_only):
        sent["rendered"] += 1
        return {"pptx": b"DECK"}, dict(_MANIFEST), []
    monkeypatch.setattr(wds, "release_files", _render)

    async def _no_pipeline(*a, **kw):
        raise AssertionError("the send path must not rebuild the bundle")
    monkeypatch.setattr(wds, "_run_synthesis_pipeline", _no_pipeline)

    class E:
        def send_email(self, **kw):
            sent["emails"].append(kw)
            return True
    import app.services.email_service as es
    monkeypatch.setattr(es, "get_email_service", lambda: E())
    return sent


def _deliver():
    from datetime import datetime, timezone
    return asyncio.run(wds.deliver_bundle("quarterly", when=datetime(2026, 10, 19, tzinfo=timezone.utc)))


def test_an_llm_approved_bundle_is_not_sent(monkeypatch):
    sent = _deliver_stubs(monkeypatch, {"status": "approved", "reviewer_findings": []}, None, "h1")
    with pytest.raises(wbs.ReleaseNotApprovedError) as ei:
        _deliver()
    assert sent["emails"] == [] and sent["rendered"] == 0
    assert "no approver" in " ".join(f["finding"] for f in ei.value.findings)


def test_an_approval_followed_by_an_edit_is_not_sent(monkeypatch):
    sent = _deliver_stubs(monkeypatch, _APPROVED, _RECORD, "h2")
    with pytest.raises(wbs.ReleaseNotApprovedError) as ei:
        _deliver()
    assert sent["emails"] == [] and sent["rendered"] == 0
    assert "changed after the approval" in ei.value.findings[0]["finding"]


def test_an_approved_unchanged_bundle_is_sent_without_a_rebuild(monkeypatch):
    sent = _deliver_stubs(monkeypatch, _APPROVED, _RECORD, "h1")
    out = _deliver()
    assert out["ok"] and out["recipients"] == ["a@example.com"] and sent["rendered"] == 1
    assert sent["emails"][0]["attachments"][0]["content"] == b"DECK"
    assert any("shipped_at" in kw for kw in sent["shipped"])
    # The send is kept in the approval record, with the manifest of what went out.
    section, key, sends = sent["kept"][-1]
    assert (section, key) == (gates.RELEASE_KEY, "sends")
    assert sends[-1]["manifest_hash"] == "m1" and sends[-1]["recipients"] == ["a@example.com"]


def test_a_gate_failure_blocks_an_approved_send(monkeypatch):
    sent = _deliver_stubs(monkeypatch, _APPROVED, _RECORD, "h1")

    async def _fail(c, p):
        raise wbs.BundleRequiresReviewError(c, p, gates.gate_findings(["coverage incomplete"]))
    monkeypatch.setattr(wds, "require_all_gates", _fail)
    with pytest.raises(wbs.BundleRequiresReviewError):
        _deliver()
    assert sent["emails"] == []


def test_approve_release_records_the_checked_content(monkeypatch):
    rec = {}

    class F:
        def update_bundle_payload_section(self, c, p, key, value, **kw):
            rec["record"] = (key, value)
            return True

        def upsert_forecast_bundle_review(self, c, p, **kw):
            rec["row"] = kw
            return kw

        def get_forecast_bundle_review(self, c, p):
            # The LLM reviewer left an error; a person approves over it.
            return {"status": "revision_requested",
                    "reviewer_findings": [{"severity": "error", "finding": "letter overstates S1"},
                                          {"severity": "warning", "finding": "style"}]}

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())

    async def _gates(c, p):
        return {"release_hash": "h1", "render_hash": "r1", "brief_key": "k"}, {}
    monkeypatch.setattr(wds, "require_all_gates", _gates)
    snap = {"hash": "pub1", "scenarios": [{"topic": "Quantum", "scenario": "S1", "state": "ready"}]}

    async def _fresh(c, p, snap, items):
        # The approval's evidence re-check reads the database;
        # tests/test_wiley_review3_group_d.py covers it.
        return []
    monkeypatch.setattr(wds, "frozen_stale_problems", _fresh)

    async def _snap(c, p, fp, **kw):
        assert kw.get("allow_refreeze") is False, "an approval never freezes a new snapshot"
        return snap, False
    monkeypatch.setattr(wds, "_publication_for_render", _snap)
    monkeypatch.setattr(wds, "release_files", lambda s, *, updates_only: ({}, dict(_MANIFEST), []))
    monkeypatch.setattr(wds, "_checked_brief_items",
                        lambda db, c, p, fp: ({"payload": {"x": 1, "publication_snapshot": snap},
                                               "topics": ["Quantum"]}, [({}, None, None)]))
    # A plain approval is refused while the reviewer's error is open.
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.approve_release("quarterly", "Q4 2026", "oliver", publication_hash="pub1"))
    assert ei.value.findings[0]["artefact_key"] == "reviewer"
    assert "letter overstates S1" in ei.value.findings[0]["finding"] and "record" not in rec
    row = asyncio.run(wds.approve_release("quarterly", "Q4 2026", "oliver", publication_hash="pub1",
                                          override_reviewer=True))
    key, value = rec["record"]
    assert key == gates.RELEASE_KEY and value["release_hash"] == "h1" and value["approved_by"] == "oliver"
    assert value["publication_hash"] == "pub1" and value["snapshot"] == snap
    assert value["manifests"] == {"full": _MANIFEST, "updates": _MANIFEST}
    assert row["status"] == "approved" and row["approved_by"] == "oliver"
    # The row and the record carry the same approval time, so the send path accepts it.
    assert wds.release_problems({**row, "approved_at": row["approved_at"].isoformat()}, value,
                                {"release_hash": "h1"}) == []
    assert value["terminal_state"] == "ready_for_final_approval"
    # The override of the reviewer's open error is on file.
    assert value["review_status_at_approval"] == "revision_requested"
    assert value["approved_over_reviewer_errors"] == ["letter overstates S1"]
    assert value["override_reviewer"] is True
    with pytest.raises(ValueError):
        asyncio.run(wds.approve_release("quarterly", "Q4 2026", "  ", publication_hash="pub1"))


def test_approve_release_refuses_a_bundle_that_fails_a_gate(monkeypatch):
    async def _fail(c, p):
        raise wbs.BundleRequiresReviewError(c, p, gates.gate_findings(["claim gate"]))
    monkeypatch.setattr(wds, "require_all_gates", _fail)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        asyncio.run(wds.approve_release("quarterly", "Q4 2026", "oliver", publication_hash="pub1"))
    assert "claim gate" in ei.value.findings[0]["finding"]


def test_clear_release_approval_nulls_the_approver(monkeypatch):
    seen = []

    class F:
        def _execute_with_rollback(self, stmt, params=None, operation_name=None):
            seen.append((str(stmt), params))

    class D:
        facade = F()
    monkeypatch.setattr("app.database.get_database_instance", lambda: D())
    wds.clear_release_approval("quarterly", "Q4 2026", "awaiting_approval")
    wds.clear_release_approval("quarterly", "Q4 2026", "awaiting_approval", keep_held=True)
    plain, held = seen
    assert "approved_by = NULL" in plain[0] and "approved_at = NULL" in plain[0] and "held" not in plain[1]
    assert "CASE WHEN" in held[0] and "revision_requested" in held[1]["held"]


# ── Editor links: rejections cannot be made or moved by a client ───────

def test_a_new_link_sent_as_rejected_is_saved_active_and_hand_decided():
    from app.routes.forecast_assessment_routes import merge_link_patch
    out = merge_link_patch([], [{"scenario": "T", "direction": "confirms", "rejected": True,
                                 "rejected_by": "link judge", "rejection_reason": "x"}], "ed", "t")
    assert out == [{"scenario": "T", "direction": "confirms", "decided_by": "hand:ed",
                    "decided_at": "t", "locked": True}]


def test_create_brief_event_strips_rejection_from_manual_links():
    from app.routes.forecast_assessment_routes import _hand_stamp
    out = _hand_stamp({"scenario": "T", "direction": "counters", "rejected": True, "rejected_by": "link judge",
                       "rejected_at": "x", "rejection_reason": "y", "candidate": True}, "ed", "t")
    assert not any(k in out for k in ("rejected", "rejected_by", "rejected_at", "rejection_reason", "candidate"))
    assert out["locked"] is True and out["decided_by"] == "hand:ed"


def test_leaving_out_a_rejected_link_edits_the_active_one():
    """Position-first matching paired the edit with the rejected link at
    index 0 and answered 409."""
    from app.routes.forecast_assessment_routes import merge_link_patch
    rejected = {"scenario": "S", "direction": "confirms", "rejected": True, "rejected_by": "link judge"}
    active = {"scenario": "S", "direction": "counters", "decided_by": "link judge"}
    out = merge_link_patch([rejected, active], [{"scenario": "S", "direction": "neutral"}], "ed", "t")
    assert rejected in out
    edited = [x for x in out if not x.get("rejected")]
    assert len(edited) == 1 and edited[0]["direction"] == "neutral" and edited[0]["locked"] is True


def test_a_client_that_keeps_fields_matches_links_by_state():
    from app.routes.forecast_assessment_routes import merge_link_patch
    rejected = {"scenario": "S", "direction": "confirms", "rejected": True, "rejected_by": "link judge"}
    active = {"scenario": "S", "direction": "counters", "decided_by": "link judge"}
    # The editor sends the active link first and the rejected one unchanged.
    out = merge_link_patch([rejected, active], [{**active, "direction": "confirms"}, dict(rejected)], "ed", "t")
    assert rejected in out and len(out) == 2
    assert [x["direction"] for x in out if not x.get("rejected")] == ["confirms"]


def test_an_old_client_clicking_a_rejected_chip_still_gets_409():
    from app.routes.forecast_assessment_routes import LinkRejectedError, merge_link_patch
    rejected = {"scenario": "S", "direction": "confirms", "rejected": True}
    active = {"scenario": "S", "direction": "counters"}
    with pytest.raises(LinkRejectedError):
        merge_link_patch([rejected, active], [{"scenario": "S", "direction": "counters"},
                                              {"scenario": "S", "direction": "counters"}], "ed", "t")
    # Sent back unchanged, in order, nothing changes.
    assert merge_link_patch([rejected, active], [{"scenario": "S", "direction": "confirms"},
                                                 {"scenario": "S", "direction": "counters"}], "ed", "t") \
        == [rejected, active]


def test_single_topic_deck_is_refused_only_for_bundle_topics():
    from app.routes.forecast_assessment_routes import wiley_bundle_topic
    overlay = {"deck_scenarios": {"s1": {"deck_scenario_name": "A"}}}
    cfg = [{"topic": "Quantum", "cadence": "quarterly"}, {"topic": "Other", "cadence": "none"}]
    assert wiley_bundle_topic("Quantum", overlay, cfg)
    assert not wiley_bundle_topic("Other", overlay, cfg)
    assert not wiley_bundle_topic("Quantum", {}, cfg)
    assert not wiley_bundle_topic("Unlisted", overlay, cfg)


def _tag_module():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "tag", os.path.join(os.path.dirname(__file__), "..", "scripts", "wiley_tag_overlay_basis.py"))
    tag = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tag)
    return tag


@pytest.mark.parametrize("assessment,looked_up,why", [
    (None, True, "no live assessment was found"),
    (None, False, "no database was given"),
    ({"id": "9a", "assessed_at": "2026-09-21 22:15:23+02", "evidence_count": 12}, True, "evidence_count=12"),
    ({"id": "9b", "assessed_at": "2026-09-21 22:15:23+02", "evidence_count": None}, True, "evidence_count=None"),
])
def test_tag_script_marks_untraced_values_unknown_and_keeps_them(assessment, looked_up, why):
    tag = _tag_module()
    ov = {"topic": "T", "deck_scenarios": {"a": {"deck_scenario_name": "A", "consensus_pct": 75}}}
    ch = tag.tag_overlay(ov, written_at="2026-09-21T20:37:00+00:00", assessment=assessment, looked_up=looked_up)
    a = ov["deck_scenarios"]["a"]
    assert ch == [("a", "A", 75, "unavailable")]
    assert a["basis_kind"] == "unavailable" and a["basis_provenance"] == "unknown" and a["consensus_pct"] == 75
    assert why in a["basis_note"] and "AI estimate" not in a["basis_note"]
    assert "evidence_count=0" not in a["basis_note"]
    # No renderer prints an untraced value as a share of sources or as an estimate.
    from app.services.wiley_evidence_state import basis_text
    assert basis_text({"consensus_pct": 75, **{k: a.get(k) for k in a}}) in (None, "")


def test_a_lock_without_a_fingerprint_no_longer_blocks_the_build():
    synth, items, events, protocols = _good_inputs()
    synth["locked_keys"] = ["exec_summary"]
    assert gates.gates_from(synth=synth, items=items, events_by_topic=events, protocols=protocols) == []
    assert _lock_notes(synth, items, events)


def test_the_build_decides_open_duplicate_pairs_before_the_link_audit(monkeypatch):
    """20 Oct 2026: the controller's research adds events after the judges
    stage, so their pairs had no decision and the link audit stopped the
    build (40 pairs on the pilot). The decider runs in the build before the
    assessment context is read (its merges made every assessment stale when
    it ran after, build 11 on the pilot), and again after the build's own
    controller added rows; a decider outage is a finding."""
    import app.services.wiley_event_extraction as wee
    agent_calls, order = [], []
    _pipeline_stubs(monkeypatch, [], agent_calls)

    async def _decide(c, p):
        order.append("decider")
        return {"open": 3, "distinct": 2, "merged": 1, "kept_apart_unmerged": 0, "passes": 2, "kept_apart_pairs": []}
    monkeypatch.setattr(wee, "decide_duplicates_for_bundle", _decide)

    async def _links(c, p, **kw):
        # A merge moved links onto a survivor as candidates: the link judge rules on them.
        order.append("links")
        return {"Quantum": {"judged": 2, "links_kept": 1, "links_rejected": 1, "links_unresolved": 0}}
    monkeypatch.setattr(wee, "judge_event_links_for_bundle", _links)
    # The stage runs only when this build's controller ran.

    async def _prepared(db, c, p, items):
        return {"controller": "ran", "topic_versions": {}, "bundle_version": None}
    monkeypatch.setattr(wbs, "_prepare_assessments", _prepared)
    monkeypatch.setattr(wbs, "link_audit_findings", lambda c, p: (order.append("audit") or []))
    stages = []

    async def _run():
        async for u in wbs.run_pipeline([(_assessment(), None, None)], cadence="quarterly",
                                        period_label="Q4 2026", eos_per_topic={}):
            stages.append((u.get("stage"), u.get("status")))
            if u.get("stage") == "link_audit":
                break
    asyncio.run(_run())
    # Before the context, then again after the controller ran, then the audit.
    assert order == ["decider", "links", "decider", "links", "audit"]
    assert stages.index(("duplicate_decisions", "completed")) < stages.index(("assessments", "started"))
    assert ("link_audit", "completed") in stages

    async def _boom(c, p):
        raise wee.JevUnavailable("Jev gave no same-event answer for pair 1/2")
    monkeypatch.setattr(wee, "decide_duplicates_for_bundle", _boom)
    with pytest.raises(wbs.BundleRequiresReviewError) as ei:
        async def _run2():
            async for _u in wbs.run_pipeline([(_assessment(), None, None)], cadence="quarterly",
                                             period_label="Q4 2026", eos_per_topic={}):
                pass
        asyncio.run(_run2())
    assert "duplicate decider could not decide" in ei.value.findings[0]["finding"]


def test_the_overlay_directory_follows_wiley_horizons_dir(monkeypatch, tmp_path):
    """A site that runs a shared code tree through symlinks resolves the
    overlays to the code tree's data directory, not its own, and two topics'
    display names were missed on the Q4 pilot (20 Oct 2026). The variable
    points the lookup at the site's directory."""
    import importlib
    from app.services import forecast_assessment_service as fas
    (tmp_path / "x_deck_overlay.json").write_text(
        '{"topic": "Open Science Transition Uncertainty", "display_name": "Open Science Transition", "scenarios": []}')
    monkeypatch.setenv("WILEY_HORIZONS_DIR", str(tmp_path))
    importlib.reload(fas)
    try:
        assert fas.DECK_OVERLAY_DIR == tmp_path
        assert (fas._load_deck_overlay("Open Science Transition Uncertainty") or {}).get("display_name") == \
            "Open Science Transition"
    finally:
        monkeypatch.delenv("WILEY_HORIZONS_DIR")
        importlib.reload(fas)
        assert fas.DECK_OVERLAY_DIR.name == "wiley_horizons"


def test_banned_severity_words_get_a_sentence_rewrite_not_a_failed_build(monkeypatch):
    """The whole-letter retry kept "crisis" three times out of three on the
    Q4 pilot (20 Oct 2026). Only the sentences that carry a banned word are
    rewritten; a rewrite that still carries one is not applied; quoted
    titles stay."""
    import asyncio, json
    from app.services import wiley_bundle_supervisor as sup

    class Model:
        async def agenerate_response(self, messages, **kw):
            sent = json.loads(messages[1]["content"])["sentences"]
            assert [x["n"] for x in sent] == [1, 2]
            return json.dumps({"sentences": [
                "Funding for the programme fell from $40M to $12M in September.",
                "The second sentence is still a crisis.",  # not applied
            ]})
    monkeypatch.setattr(sup.AIModelFactory, "get_model", staticmethod(lambda name=None: Model()))
    letter = ('**The bottom line.** The "Credibility Crisis" scenario has twelve confirming events. '
              'Funding for the programme is in crisis after September cuts. '
              'Nothing else changed. Observers call the field a collapse waiting to happen.')
    out, rep = asyncio.run(sup._rewrite_severity_sentences(letter))
    assert rep == {"sentences": 2, "rewritten": 1, "kept": 1}
    assert "Funding for the programme fell from $40M to $12M in September." in out
    assert '"Credibility Crisis"' in out and "collapse waiting" in out
    assert sup._severity_sentences(out) == ["Observers call the field a collapse waiting to happen."]


def test_prior_bundle_scenario_titles_are_quotable():
    from app.services import wiley_bundle_supervisor as sup
    prior = {"scenario_assessments": {"Attacks on Expertise & Peer Review": [
        {"name": "Credibility Crisis from AI Operations & Security Gaps"}]}}
    titles = sup._bundle_titles([], {}, prior)
    assert "Credibility Crisis from AI Operations & Security Gaps" in titles
    quoted = sup._quote_titles_with_banned_words("the Credibility Crisis scenario held", titles)
    assert quoted.startswith('the "Credibility Crisis"')


def _cross_topic_pipeline(monkeypatch, replies):
    """Run the pipeline through the cross-topic stage with the cross-topic
    writer answering from ``replies`` in turn; returns (agent calls, stages,
    error)."""
    agent_calls, stages = [], []
    _pipeline_stubs(monkeypatch, [], agent_calls)
    import app.services.wiley_event_extraction as wee

    async def _decide(c, p):
        return {"open": 0, "distinct": 0, "merged": 0, "kept_apart_unmerged": 0, "passes": 1, "kept_apart_pairs": []}
    monkeypatch.setattr(wee, "decide_duplicates_for_bundle", _decide)

    async def _prepared(db, c, p, items):
        return {"controller": "off", "topic_versions": {}, "bundle_version": "v1", "assessments": {}, "stale": {}}
    monkeypatch.setattr(wbs, "_prepare_assessments", _prepared)
    monkeypatch.setattr(wbs, "link_audit_findings", lambda c, p: [])
    seq = list(replies)

    async def _agent(name, payload, **kw):
        agent_calls.append((name, payload.get("structure_defects")))
        if name == "wiley_supervisor_agent" or "supervisor" in name:
            return {"plan": [{"stage": "cross_topic"}]}
        if name == "wiley_cross_topic_agent":
            return seq.pop(0) if seq else {}
        return {}
    monkeypatch.setattr(wbs, "_call_agent", _agent)
    err = None

    async def _run():
        async for u in wbs.run_pipeline([(_assessment(), None, None)], cadence="quarterly",
                                        period_label="Q4 2026", eos_per_topic={}):
            stages.append((u.get("stage"), u.get("status")))
            if u.get("stage") == "cross_topic" and u.get("status") == "completed":
                break
    try:
        asyncio.run(_run())
    except wbs.BundleRequiresReviewError as e:
        err = e
    return agent_calls, stages, err


def test_a_partial_cross_topic_reply_is_asked_again_for_its_missing_keys(monkeypatch):
    """20 Oct 2026, build 12 on the pilot: one key missing, the older text
    carried under the older version stamp, and the publication refused the
    bundle for it. The writer is asked again for the missing keys."""
    full = {"strategic_overview": "overview", "cross_cutting_themes": [{"theme": "t"}],
            "executive_decision_framework": [{"decision": "d"}]}
    calls, stages, err = _cross_topic_pipeline(monkeypatch, [{"strategic_overview": "overview"}, full])
    ct = [c for c in calls if c[0] == "wiley_cross_topic_agent"]
    assert err is None and len(ct) == 2 and ct[0][1] is None
    assert "cross_cutting_themes, executive_decision_framework" in ct[1][1]
    assert ("cross_topic", "failed") not in stages


def test_a_cross_topic_reply_still_partial_after_retries_stops_the_build(monkeypatch):
    calls, stages, err = _cross_topic_pipeline(monkeypatch, [{"strategic_overview": "o"}] * 3)
    ct = [c for c in calls if c[0] == "wiley_cross_topic_agent"]
    assert len(ct) == 3 and err is not None
    assert "returned no cross_cutting_themes, executive_decision_framework" in str(err)
    assert ("cross_topic", "failed") in stages
