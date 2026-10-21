"""Focused repair M3: outputs read the verified assessment.

Writers receive each scenario's verified assessment and no article-share or
status fields; prose carries the assessment version it was written against;
the publication snapshot freezes what is published; every format renders from
it; approval binds to the release manifest; the cross-format check reads the
rendered bytes back.

Pure: fakes stand in for the database and the models. Nothing is written
outside memory.
"""
import asyncio
import copy
import io
import json
import re
from pathlib import Path

import pytest

import app.services.wiley_bundle_supervisor as wbs
import app.services.wiley_delivery_service as wds
import app.services.wiley_evidence_gates as gates
import app.services.wiley_publication as pub
from app.services.forecast_bundle_html import explorer_events
from app.services.wiley_evidence_state import scenario_rows
from tests import wiley_body_rows as body_rows


# ── Fixtures ───────────────────────────────────────────────────────────

def _verdict(name, idx=0):
    return {"scenario_idx": idx, "scenario_title": f"raw {name}", "verdict_label": "Inconclusive",
            "horizon_type": "h1", "supports": 3, "contradicts": 1, "current_consensus_pct": 41.0,
            "top_articles": {"deck_info": {"deck_scenario_name": name, "consensus_pct": 65,
                                           "basis_kind": "model_estimate"}}}


def _assessment(topic="Quantum", summary=None, locked=None):
    return {"id": "a1", "topic": topic, "summary": summary or {}, "summary_locked_keys": locked or [],
            "scenario_verdicts": [_verdict("S1"), _verdict("S2", 1)],
            "surprises": [{"label": "Logical qubits", "size": 4}]}


# A row grounded in a checked passage: only those count in the evidence lists.
_GROUNDED = {"grounding": "passage", "passages": [{"uri": "u", "capture_id": 1, "quote": "the source states it",
                                                   "start": 0, "end": 20, "check": "supports"}]}


def _stamped(row):
    """``row`` with _GROUNDED stamped with its text hash, as ground_event
    stamps every passage (an unstamped passage matches no wording)."""
    from app.services.wiley_event_extraction import event_text_hash
    th = event_text_hash(row)
    row["retrieval"] = {**_GROUNDED, "passages": [{**p, "event_text_hash": th} for p in _GROUNDED["passages"]]}
    return row


def _event(eid, scenario, direction="confirms", topic="Quantum"):
    return _stamped({"id": eid, "topic": topic, "actor": f"Actor{eid}", "action": "announced", "subject": f"thing {eid}",
            "event_date": "2026-10-01", "magnitude_value": 2.5, "magnitude_unit": "x",
            "scenario_relevance": [{"scenario": scenario, "direction": direction, "decided_by": "link judge"}],
            "retrieval": _GROUNDED})


EVENTS = {"Quantum": [_event(1, "S1"), _event(2, "S1"), _event(3, "S2", "counters")]}
COVERAGE = {"Quantum": {"S1": {"status": "executed_with_limits"}, "S2": {"status": "incomplete"}}}


def _record(version, text, *, state="ready", ehash="h1", ids=("ev:1",)):
    return {"assessment_version": version, "terminal_state": state, "evidence_hash": ehash,
            "argument": None if state == "blocked" else {
                "what_changed": [{"text": text, "evidence_ids": list(ids)}],
                "strongest_challenge": {"text": "Actor3 announced thing 3", "evidence_ids": ["ev:3"]},
                "alternatives": ["vendor roadmap slippage"], "uncertainty": "one vendor only",
                "implications_for_wiley": [{"text": "quantum-safe submission tooling", "evidence_ids": ["ev:1"]}],
                "actions": ["brief the integrity team"], "triggers": ["a second vendor reports logical qubits"]},
            "verification": {"open_findings": []}, "coverage": {"status": "executed_with_limits"},
            "counts": {"supporting": 2, "challenging": 1, "held": 0},
            "limits": ["one lane ran with a reduced query budget"],
            "reasons": ["missing passages for 2 material premises"] if state == "blocked" else []}


def _assessments(text="Actor1 announced thing 1", s2_state="blocked", version="run-7"):
    return {"Quantum": {"S1": _record(version, text),
                        "S2": _record(version + "b", "unused", state=s2_state, ehash="h2")}}


def _actx(assessments, items, stale=None):
    tv = pub.topic_versions_for(items, assessments, set(stale or {}))
    return {"assessments": assessments, "stale": stale or {}, "freshness_checked": True,
            "topic_versions": tv, "bundle_version": pub.bundle_version(tv)}


def _stamped_items(assessments, summary_extra=None):
    """Items whose prose was written against the current assessments."""
    items0 = [(_assessment(), {"id": "run1"}, None)]
    v = pub.topic_versions_for(items0, assessments)["Quantum"]
    summary = {"topic_briefing": {"headline": "H", "lede": "L", "tensions": []},
               "strategic_recommendations": [{"headline": "R", "rationale": "x", "horizon": "0-6 months"}],
               "next_steps": [{"category": "C", "action": "A"}],
               "assessment_versions": {"topic_briefing": v, "strategic_recommendations": v, "next_steps": v}}
    summary.update(summary_extra or {})
    return [(_assessment(summary=summary), {"id": "run1"}, None)]


def _payload(assessments, items):
    bv = pub.bundle_version(pub.topic_versions_for(items, assessments))
    return {"coverage": COVERAGE, "strategic_overview": "Overview.", "exec_summary": {"letter": "Letter."},
            "expert_commentary": "Commentary.",
            "assessment_versions": {"cross_topic": bv, "exec_summary": bv, "expert_commentary": bv}}


def _snapshot(assessments=None, *, stale=None, items=None, payload=None):
    assessments = assessments if assessments is not None else _assessments()
    items = items or _stamped_items(assessments)
    payload = payload or _payload(assessments, items)
    return pub.build_snapshot(
        cadence="quarterly", period_label="Q4 2026", items=items, payload=payload, locked_keys=[],
        rows=scenario_rows(items, EVENTS, COVERAGE), events_by_topic=EVENTS,
        explorer_events=explorer_events(EVENTS), coverage=COVERAGE, assessments=assessments, stale=stale,
        eos_per_topic={"Quantum": []}, evidence_hash="ev-hash", versions={"prompts": {"wiley_briefing_agent": "1.6.0"}},
        frozen_at="2026-10-19T00:00:00+00:00")


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    """Any database access fails the test."""
    def _boom(*a, **k):
        raise AssertionError("the database was touched")
    monkeypatch.setitem(wbs._ORG_CONTEXT_CACHE, "v", {})
    monkeypatch.setattr(gates, "_source_topic", lambda name: None)
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", _boom)


@pytest.fixture(scope="module")
def rendered():
    snap = _snapshot()
    return snap, pub.render_all(snap)


@pytest.fixture(scope="module")
def rendered_ok():
    """A snapshot with no blocked scenario (S2 qualified), so it can be approved."""
    a = _assessments(s2_state="qualified")
    snap = _snapshot(a)
    return snap, pub.render_all(snap)


def _keys(x):
    """Every key in a payload, leaving out the inside of coverage records
    (their own ``status`` is the search coverage, not a status label)."""
    out = set()
    if isinstance(x, dict):
        for k, v in x.items():
            out.add(k)
            if k != "coverage":
                out |= _keys(v)
    elif isinstance(x, list):
        for v in x:
            out |= _keys(v)
    return out


BANNED = {"article_share_status", "article_share_pct", "article_share_delta_pct", "supports", "contradicts",
          "status", "evidence_state", "status_text", "status_distribution", "status_sentence", "biggest_mover",
          "article_share_distribution", "largest_article_share_delta", "article_share_label_changes",
          "evidence_lists", "state_label", "state_text"}


# ── Writer inputs ─────────────────────────────────────────────────────

def test_writer_payloads_carry_the_assessment_and_no_article_share_or_status_fields():
    a = _assessments()
    items = [(_assessment(), None, None)]
    actx = _actx(a, items)
    topic = wbs._topic_data_payload(items[0][0], named_events=EVENTS["Quantum"], coverage=COVERAGE, actx=actx)
    cross = wbs._cross_topic_payload(items, "Q4 2026", {}, EVENTS, COVERAGE, actx=actx)
    exec_p = wbs._exec_summary_payload(items, "Q4 2026", {}, {}, actx=actx,
                                       calibration=[{"topic": "Quantum", "scenario": "S1", "n_confirm": 2,
                                                     "n_counter": 0, "state": "supporting",
                                                     "state_label": "Supporting only", "state_text": "x"}])
    expert = wbs._expert_commentary_payload(items, "Q4 2026", events_by_topic=EVENTS, actx=actx)
    review = wbs._reviewer_payload("Q4 2026", items, {}, {}, {}, {}, {}, {}, events_by_topic=EVENTS,
                                   coverage=COVERAGE, actx=actx)
    for name, p in (("topic", topic), ("cross", cross), ("exec", exec_p), ("expert", expert), ("review", review)):
        assert not (_keys(p) - {"metric_definitions"}) & BANNED, (name, _keys(p) & BANNED)
    s1, s2 = topic["scenarios"]
    assert s1["assessment"]["state"] == "ready"
    assert s1["assessment"]["argument"]["what_changed"][0]["text"] == "Actor1 announced thing 1"
    assert s1["assessment"]["cite_ids"] == ["ev:1", "ev:3"]
    assert "Descriptive" in s1["assessment"]["counts"]["note"]
    # A blocked scenario travels as blocked, with its reason and no argument to fill in from.
    assert s2["assessment"]["state"] == "blocked"
    assert s2["assessment"]["argument"] is None
    assert s2["assessment"]["reasons"] == ["missing passages for 2 material premises"]
    assert exec_p["assessment_lists"]["blocked"]["label"] == "1 of 2 scenarios"
    # The metric definitions no longer describe the removed fields.
    assert not {"status", "article_share_status", "article_share_pct", "supports / contradicts"} & set(
        wbs._METRIC_DEFINITIONS)


def test_topic_reports_without_an_assessment_context_get_no_assessment_key():
    p = wbs._topic_data_payload(_assessment(), named_events=EVENTS["Quantum"], coverage=COVERAGE)
    assert all("assessment" not in s for s in p["scenarios"])
    assert not _keys(p) & BANNED


def test_controller_records_in_stored_shape_are_read():
    """The controller stores statement lists with ``evidence`` ids,
    decision_triggers, and keys a record by scenario_key with the name in
    scenario_name."""
    rec = {"assessment_version": "r9", "terminal_state": "qualified", "evidence_hash": "h",
           "scenario_name": "S1",
           # build_evidence_pack's own keys, as records written before the
           # 19 Oct fix store them (wiley_pilot Q4 2026).
           "counts": {"confirms": 1, "counters": 0, "mixed": 0, "neutral": 0, "undecided": 0, "no_link": 0,
                      "rejected": 0, "held": 2, "summary_only": 0, "out_of_window": 0, "premise_ok": 1},
           "argument": {"what_changed": [{"id": "what_changed.1", "text": "IBM shipped X", "kind": "fact",
                                          "evidence": ["e12"]}],
                        "decision_triggers": [{"text": "a second shipment", "evidence": []}]},
           "withheld_statements": [{"text": "withheld"}], "limits": []}
    found = pub.assessment_for({"Quantum": {"s1-key": rec}}, "Quantum", "S1")
    v = pub.writer_assessment(pub.scenario_view(found))
    assert v["state"] == "qualified"
    assert v["argument"]["what_changed"][0]["evidence_ids"] == ["e12"]
    assert v["argument"]["triggers"][0]["text"] == "a second shipment"
    assert v["cite_ids"] == ["e12"] and v["open_findings"] == [{"text": "withheld"}]
    assert {k: v["counts"][k] for k in ("supporting", "challenging", "held")} == \
        {"supporting": 1, "challenging": 0, "held": 2}


# ── Fresh evidence reaches every writer and every format ─────────────

def test_fresh_evidence_reaches_drafts_recommendations_summary_and_every_format(monkeypatch):
    fresh = "Quantinuum demonstrated 48 logical qubits on 9 October"
    a = _assessments(text=fresh, version="run-8")
    items = [(_assessment(), None, None)]
    actx = _actx(a, items)
    seen = {}

    async def _fake_agent(name, payload, **kw):
        seen[name] = json.dumps(payload)
        return {"headline": "h", "recommendations": [{"headline": "r"}], "next_steps": [{"action": "n"}]}
    monkeypatch.setattr(wbs, "_call_agent", _fake_agent)
    plan = {"plan": [{"stage": s, "targets": ["Quantum"]} for s in ("briefing", "recommendations", "next_steps")]}
    asyncio.run(wbs._run_briefings(items, plan, EVENTS, COVERAGE, actx))
    asyncio.run(wbs._run_recommendations(items, plan, EVENTS, COVERAGE, actx))
    asyncio.run(wbs._run_next_steps(items, plan, EVENTS, COVERAGE, actx))
    for agent in ("wiley_briefing_agent", "wiley_recs_agent", "wiley_next_steps_agent"):
        assert fresh in seen[agent], agent
    assert fresh in json.dumps(wbs._cross_topic_payload(items, "Q4 2026", {}, EVENTS, COVERAGE, actx=actx))
    assert fresh in json.dumps(wbs._exec_summary_payload(items, "Q4 2026", {}, {}, actx=actx))
    assert fresh in json.dumps(wbs._expert_commentary_payload(items, "Q4 2026", events_by_topic=EVENTS, actx=actx))

    snap = _snapshot(a)
    files = pub.render_all(snap)
    for fmt in pub.FORMATS:
        reg = pub.extract_register(fmt, files[fmt])
        assert reg[("quantum", "s1")]["key_text"] == f"What changed: {fresh}", fmt
    assert pub.cross_format_problems(snap, files) == []


# ── Old prose cannot pass as the new assessment ──────────────────────

def test_old_cached_prose_cannot_pose_as_the_new_assessment():
    old = _assessments(version="run-7")
    new = _assessments(text="a newer finding", version="run-8")
    items = _stamped_items(old)          # prose written against run-7
    payload = _payload(old, items)
    with pytest.raises(pub.PublicationError) as e:
        _snapshot(new, items=items, payload=payload)
    joined = " ".join(e.value.problems)
    assert "Quantum: topic_briefing was written against assessment version" in joined
    assert "bundle: exec_summary was written against assessment version" in joined
    # The build rewrites exactly the stale stages, keeping what the plan wanted too.
    actx = _actx(new, items)
    forced = wbs._stale_prose_targets(items, payload, [], actx)
    assert forced == {"briefing": {"Quantum"}, "recommendations": {"Quantum"}, "next_steps": {"Quantum"},
                      "cross_topic": True, "exec_summary": True, "expert_commentary": True}
    plan = wbs._force_stages({"plan": [{"stage": "briefing", "targets": ["Other"]}]}, items, forced)
    assert {s["stage"]: s.get("targets") for s in plan["plan"]}["briefing"] == ["Other", "Quantum"]
    # Prose stamped with the new version freezes.
    fresh_items = _stamped_items(new)
    assert _snapshot(new, items=fresh_items, payload=_payload(new, fresh_items))["assessment_version"] != \
        _snapshot(old)["assessment_version"]


def test_a_section_locked_as_a_whole_is_kept_and_named_not_rewritten_or_restamped():
    old = _assessments(version="run-7")
    new = _assessments(version="run-8")
    items = _stamped_items(old)
    # Every topic section locked as a whole: none is rewritten, none refused.
    items[0][0]["summary_locked_keys"] = ["topic_briefing", "strategic_recommendations", "next_steps"]
    actx = _actx(new, items)
    forced = wbs._stale_prose_targets(items, {}, [], actx)
    assert "Quantum" not in forced.get("briefing", set())
    # A stamp is never written over a section the writer did not rewrite.
    wbs._stamp_topic(None, items, "Quantum", "topic_briefing", "run-8-version")
    assert items[0][0]["summary"]["assessment_versions"]["topic_briefing"] != "run-8-version"
    # The freeze no longer refuses a whole-locked section (review 5, 19 Oct
    # 2026): it is carried as it is, and named as written against older
    # evidence so the bundle reads as qualified.
    snap = _snapshot(new, items=items, payload=_payload(new, items))
    assert snap
    old_locks = wbs.stale_carried_locks(items, _payload(new, items), {"Quantum": "run-8-version"}, None)
    assert any(x["path"] == "topic_briefing" and x.get("whole_lock") for x in old_locks)
    payload = {"exec_summary": {"letter": "x"}}
    wbs._stamp_bundle(payload, "exec_summary", "v2", ["exec_summary"])
    assert "assessment_versions" not in payload


def test_one_locked_sentence_does_not_hold_back_its_section():
    """A lock inside a section: the build rewrites the section, puts the
    locked text back, stamps it and names the carried-over text. The freeze
    then passes with no person stepping in."""
    old = _assessments(version="run-7")
    new = _assessments(version="run-8")
    items = _stamped_items(old)
    a = items[0][0]
    a["summary"]["topic_briefing"]["tensions"] = [{"body": "B", "display": "Kept by the analyst."}]
    a["summary_locked_keys"] = ["topic_briefing.tensions[0].display"]
    actx = _actx(new, items)
    assert "Quantum" in wbs._stale_prose_targets(items, {}, [], actx)["briefing"]
    reply = {"headline": "H2", "lede": "L2", "tensions": [{"body": "B2", "display": "Model rewrite."}]}
    kept = wbs._with_topic_locks(a, "topic_briefing", reply)
    assert kept["lede"] == "L2" and kept["tensions"][0] == {"body": "B2", "display": "Kept by the analyst."}
    a["summary"]["topic_briefing"] = kept
    want = actx["topic_versions"]["Quantum"]
    for key in pub.TOPIC_STAGES:
        wbs._stamp_topic(None, items, "Quantum", key, want)
    stamps = a["summary"]["assessment_versions"]
    assert stamps["topic_briefing"] == want
    assert stamps[wbs.CARRIED_KEY] == {"topic_briefing": ["topic_briefing.tensions[0].display"]}
    bv = pub.bundle_version(pub.topic_versions_for(items, new))
    snap = _snapshot(new, items=items, payload={**_payload(new, items),
                                                "assessment_versions": {s: bv for s in pub.BUNDLE_STAGES}})
    frozen = snap["items"][0]["assessment"]["summary"]["assessment_versions"]
    assert frozen[wbs.CARRIED_KEY] == {"topic_briefing": ["topic_briefing.tensions[0].display"]}
    # Bundle sections the same way.
    payload = {"exec_summary": {"letter": "x", "signoff": "y"}}
    wbs._stamp_bundle(payload, "exec_summary", "v2", ["exec_summary.signoff"])
    # The locked sign-off had no stamp, so it was written against no assessment.
    assert payload["assessment_versions"] == {"exec_summary": "v2",
                                              wbs.CARRIED_KEY: {"exec_summary": ["exec_summary.signoff"]},
                                              wbs.CARRIED_VERSIONS_KEY: {"exec_summary.signoff": "none"}}


def test_prose_written_with_no_assessment_context_loses_its_stamp(monkeypatch):
    """A topic report or an "all" bundle rewrites the shared topic row with
    no assessment: the older quarterly stamp must not stay on that prose."""
    import app.services.forecast_narrative as fn
    persisted = []
    monkeypatch.setattr(fn, "_persist_summary_key", lambda db, aid, k, v: persisted.append((k, v)))
    a = _assessments()
    items = _stamped_items(a)
    v = pub.topic_versions_for(items, a)["Quantum"]
    wbs._mark_topic(None, items, "Quantum", "topic_briefing", None)
    stamps = items[0][0]["summary"]["assessment_versions"]
    assert "topic_briefing" not in stamps and stamps["next_steps"] == v
    assert persisted == [("assessment_versions", stamps)]
    # The freeze now names that prose as written against no assessment.
    with pytest.raises(pub.PublicationError) as e:
        _snapshot(a, items=items, payload=_payload(a, items))
    assert any("topic_briefing was written against assessment version none" in p for p in e.value.problems)
    # With a context, the stamp is written.
    wbs._mark_topic(None, items, "Quantum", "topic_briefing", _actx(a, items))
    assert items[0][0]["summary"]["assessment_versions"]["topic_briefing"] == v


def test_an_assessment_older_than_its_evidence_is_stale():
    rec = _record("run-7", "x", ehash="old")
    assert pub.stale_reason_for(rec, "old") is None
    reason = pub.stale_reason_for(rec, "new")
    view = pub.scenario_view(rec, stale_reason=reason)
    assert view["state"] == "stale" and view["argument"] is None and view["reasons"][0] == reason
    items = [(_assessment(), None, None)]
    a = _assessments()
    assert pub.topic_version(a, "Quantum", ["S1", "S2"]) != pub.topic_version(
        a, "Quantum", ["S1", "S2"], stale={("Quantum", "S1")})


def test_render_cache_key_includes_the_publication_hash():
    a = wds._render_cache_key("quarterly", "Q4 2026", False, "fp", "pubaaaa")
    b = wds._render_cache_key("quarterly", "Q4 2026", False, "fp", "pubbbbb")
    assert a != b and a.startswith("quarterly__q4_2026__f__fp")


def test_snapshot_source_key_tracks_the_saved_brief():
    snap = _snapshot()
    items = _stamped_items(_assessments())
    payload = _payload(_assessments(), items)
    assert pub.is_current(snap, payload, items, [], "ev-hash")
    # The snapshot itself and the approval record are not content.
    assert pub.is_current(snap, {**payload, pub.PUBLICATION_KEY: snap, "release_approval": {"x": 1}},
                          items, [], "ev-hash")
    assert not pub.is_current(snap, {**payload, "strategic_overview": "Edited."}, items, [], "ev-hash")
    assert not pub.is_current(snap, payload, items, [], "other-evidence")
    tampered = copy.deepcopy(snap)
    tampered["scenarios"][0]["counts"]["supporting"] = 9
    assert pub.snapshot_problems(tampered)


# ── Manifest and approval ────────────────────────────────────────────

def test_rendering_the_same_snapshot_twice_gives_the_same_bytes(rendered):
    snap, files = rendered
    again = pub.render_all(snap)
    assert pub.build_manifest(snap, again) == pub.build_manifest(snap, files)


def test_approval_goes_stale_when_any_byte_changes(rendered):
    snap, files = rendered
    approved = pub.build_manifest(snap, files)
    assert pub.manifest_problems(approved, pub.build_manifest(snap, files)) == []
    for fmt in pub.FORMATS:
        changed = dict(files)
        b = bytearray(files[fmt])
        b[len(b) // 2] ^= 0x01
        changed[fmt] = bytes(b)
        problems = pub.manifest_problems(approved, pub.build_manifest(snap, changed))
        assert problems and fmt in problems[0], fmt
    assert pub.manifest_problems(None, approved)
    assert pub.manifest_problems({**approved, "manifest_hash": None}, approved)
    other = _snapshot(_assessments(text="something else"))
    assert "publication changed" in pub.manifest_problems(approved, pub.build_manifest(other, files))[0]


def test_send_refuses_a_stale_or_missing_approval_and_sends_the_approved_bytes(monkeypatch, rendered):
    snap, files = rendered
    sent = []

    class _Facade:
        def get_forecast_bundle_review(self, c, p):
            return {"status": "approved", "approved_by": "oliver", "approved_at": "t"}

        def get_forecast_topic_delivery_configs(self):
            return [{"topic": "Quantum", "recipient_email": "x@example.org"}]

        def upsert_forecast_bundle_review(self, *a, **k):
            return {}

        def set_forecast_topic_last_delivered(self, *a):
            pass

        def set_bundle_payload_path(self, *a, **k):
            # The send record, written before and after the email.
            return True

    class _Db:
        facade = _Facade()

    class _Email:
        def send_email(self, **kw):
            sent.append(kw)
            return True

    import app.database
    import app.services.email_service as es
    monkeypatch.setattr(app.database, "get_database_instance", lambda: _Db())
    monkeypatch.setattr(es, "get_email_service", lambda: _Email())
    good = {"manifests": {"full": pub.build_manifest(snap, files)}, "publication_hash": snap["hash"]}

    def _approved(record):
        async def _f(c, p):
            return _Facade().get_forecast_bundle_review(c, p), {}, [(_assessment(), None, None)], {}, snap, record
        return _f

    monkeypatch.setattr(wds, "_approved_release", _approved(good))
    out = asyncio.run(wds.deliver_bundle("all", updates_only=False))
    assert out["ok"] and sent[-1]["attachments"][0]["content"] == files["pptx"]

    stale = copy.deepcopy(good)
    stale["manifests"]["full"]["files"]["docx"] = "0" * 64
    for record in (stale, {"publication_hash": snap["hash"], "manifests": {}}):
        monkeypatch.setattr(wds, "_approved_release", _approved(record))
        n = len(sent)
        with pytest.raises(wbs.ReleaseNotApprovedError):
            asyncio.run(wds.deliver_bundle("all", updates_only=False))
        assert len(sent) == n


def test_approval_records_the_release_manifests(monkeypatch, rendered_ok):
    snap, _files = rendered_ok
    written = {}

    class _Facade:
        def update_bundle_payload_section(self, c, p, key, value, edited_by=None):
            written[key] = value

        def upsert_forecast_bundle_review(self, *a, **k):
            return {"status": k.get("status")}

        def get_forecast_bundle_review(self, c, p):
            # Approval reads the LLM review's open errors (none here).
            return {}

    class _Db:
        facade = _Facade()

    async def _gates(c, p):
        return {"release_hash": "rh", "render_hash": "rr", "hash": "ev-hash"}, {}

    async def _fresh(c, p, snap, items):
        # The approval's evidence re-check reads the database;
        # tests/test_wiley_review3_group_d.py covers it.
        return []
    monkeypatch.setattr(wds, "frozen_stale_problems", _fresh)

    async def _pubfor(c, p, fp, **k):
        return snap, False
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: _Db())
    monkeypatch.setattr(wds, "require_all_gates", _gates)
    monkeypatch.setattr(wds, "_publication_for_render", _pubfor)
    monkeypatch.setattr(wds, "_checked_brief_items", lambda db, c, p, fp: (
        {"payload": {"x": 1, pub.PUBLICATION_KEY: snap}}, [(_assessment(), None, None)]))
    row = asyncio.run(wds.approve_release("quarterly", "Q4 2026", "oliver", publication_hash=snap["hash"]))
    rec = written[gates.RELEASE_KEY]
    assert row["status"] == "approved"
    assert rec["publication_hash"] == snap["hash"]
    assert (rec["bundle_state"], rec["terminal_state"]) == ("qualified", "qualified_final_package")
    assert set(rec["manifests"]) == {"full", "updates"}
    for m in rec["manifests"].values():
        assert set(m["files"]) == set(pub.FORMATS) and m["renderer_version"] == pub.RENDERER_VERSION


# ── Cross-format check and blocked scenarios ─────────────────────────

def test_a_blocked_scenario_renders_as_blocked_in_every_format(rendered):
    snap, files = rendered
    assert pub.cross_format_problems(snap, files) == []
    for fmt in pub.FORMATS:
        reg = pub.extract_register(fmt, files[fmt])
        assert reg[("quantum", "s2")]["state"] == "blocked", fmt
        assert reg[("quantum", "s2")]["key_text"] == "Reason: missing passages for 2 material premises", fmt
        assert reg[("quantum", "s1")]["state"] == "ready", fmt
        assert reg[("quantum", "s1")]["counts"] == {"supporting": 2, "challenging": 1, "held": 0}, fmt


def test_a_missing_assessment_is_said_and_counts_are_labelled_as_linked_events():
    a = {"Quantum": {"S1": _record("run-7", "x")}}
    snap = _snapshot(a)
    e = {x["scenario"]: x for x in snap["scenarios"]}["S2"]
    assert e["state"] == "missing" and e["counts_basis"] == "linked_events"
    assert e["counts"] == {"supporting": 0, "challenging": 1, "held": 0}
    assert "No verified assessment. Linked events: 0 supporting, 1 challenging, 0 held." in e["line"]


def test_the_cross_format_check_blocks_on_any_difference(rendered):
    snap, files = rendered
    bad = dict(files)
    bad["html"] = files["html"].replace(b"Evidence pack: 2 supporting", b"Evidence pack: 3 supporting", 1)
    problems = pub.cross_format_problems(snap, bad)
    assert problems and all(p.startswith("html:") for p in problems)
    gone = dict(files)
    gone["md"] = re.sub(rb"- Quantum \xe2\x80\x94 S2:[^\n]*\n", b"", files["md"])
    assert any("md: quantum / s2 is missing" in p for p in pub.cross_format_problems(snap, gone))
    assert any(p.startswith("audit:") for p in pub.cross_format_problems(snap, {k: v for k, v in files.items()
                                                                                 if k != "audit"}))


# ── Exporters read nothing but the snapshot ──────────────────────────

RENDERERS = ("app/services/forecast_pptx_export.py", "app/services/forecast_bundle_pptx.py",
             "app/services/forecast_bundle_html.py", "app/services/forecast_bundle_docx.py",
             "app/services/forecast_bundle_markdown.py", "app/services/wiley_publication.py")


def test_no_exporter_imports_a_database_facade_method():
    root = Path(__file__).resolve().parents[1]
    for rel in RENDERERS:
        src = (root / rel).read_text()
        for word in ("facade", "get_database_instance", "sqlalchemy", "_load_inputs", "list_extracted_events"):
            assert word not in src, (rel, word)


def test_render_all_runs_with_the_database_unavailable():
    # The autouse fixture makes any database access fail. The audit export
    # carries the versions.
    snap = _snapshot()
    files = pub.render_all(snap)
    assert pub.cross_format_problems(snap, files) == []
    audit = json.loads(files["audit"])
    assert audit["publication_hash"] == snap["hash"]
    assert audit["versions"]["prompts"]["wiley_briefing_agent"] == "1.6.0"
    assert len(audit["scenarios"]) == 2


def test_prepare_assessments_runs_the_controller_by_default_and_env_only_turns_it_off(monkeypatch):
    calls = []

    class _C:
        @staticmethod
        async def assess_scenario(c, p, topic, scenario):
            calls.append((topic, scenario))

    async def _ctx(db, c, p, items):
        return {"assessments": {}, "stale": {}, "topic_versions": {}, "bundle_version": "none"}
    monkeypatch.setattr(wbs, "_controller", lambda: _C)
    # The pre-controller link audit and extraction check read the database.
    monkeypatch.setattr(wbs, "_pre_controller_findings", lambda db, c, p, items: [])
    monkeypatch.setattr(wbs, "_assessment_context", _ctx)
    items = [(_assessment(), None, None)]
    monkeypatch.delenv("WILEY_ASSESS_IN_BUILD", raising=False)
    out = asyncio.run(wbs._prepare_assessments(None, "quarterly", "Q4 2026", items))
    assert calls == [("Quantum", "S1"), ("Quantum", "S2")] and out["controller"] == "ran"
    calls.clear()
    monkeypatch.setenv("WILEY_ASSESS_IN_BUILD", "0")
    out = asyncio.run(wbs._prepare_assessments(None, "quarterly", "Q4 2026", items))
    assert calls == [] and out["controller"] == "off"
    monkeypatch.setenv("WILEY_ASSESS_IN_BUILD", "1")
    monkeypatch.setattr(wbs, "_controller", lambda: None)
    assert asyncio.run(wbs._prepare_assessments(None, "quarterly", "Q4 2026", items))["controller"] == "not_installed"


def test_bundle_state_from_the_frozen_scenarios():
    def snap(*states):
        return {"scenarios": [{"topic": "T", "scenario": f"S{i}", "state": st} for i, st in enumerate(states)]}
    assert wbs.bundle_state_from(snap("ready", "ready"))["terminal_state"] == "ready_for_final_approval"
    assert wbs.bundle_state_from(snap("ready", "qualified"))["state"] == "qualified"
    for bad in ("blocked", "missing", "stale"):
        st = wbs.bundle_state_from(snap("ready", "qualified", bad))
        assert st["state"] == "blocked" and st["terminal_state"] == "blocked_final_report"
        assert st["not_assessed"] == [f"T / S2: {bad}"]
    assert wbs.bundle_state_from({"scenarios": []})["state"] == "blocked"


# ── run_pipeline: order, stale prose, stamps and the freeze ──────────

def test_build_assesses_before_writing_rewrites_stale_prose_and_freezes_after_the_gates(monkeypatch):
    import app.database
    import app.services.forecast_narrative as fn
    import app.services.wiley_event_extraction as wee
    import app.services.wiley_humanizer as wh
    a = _assessments(text="fresh finding", version="run-8")
    items = _stamped_items(_assessments(version="run-7"))     # topic prose is one version behind
    bv = pub.bundle_version(pub.topic_versions_for(items, a))
    payload = {"coverage": COVERAGE, "strategic_overview": "o", "exec_summary": {"letter": "L"},
               "expert_commentary": "c", pub.ASSESSMENTS_KEY: a,
               "assessment_versions": {"cross_topic": bv, "exec_summary": bv, "expert_commentary": bv}}
    rec = {"agents": [], "frozen": {}, "persisted": []}

    class F:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": payload, "locked_keys": [], "topics": ["Quantum"]}

        def get_forecast_bundle_review(self, c, p):
            return {"status": "awaiting_approval", "reviewer_findings": []}

        def list_extracted_events(self, **kw):
            return EVENTS["Quantum"]

        def upsert_forecast_bundle_review(self, *a, **kw):
            pass

        def _execute_with_rollback(self, *a, **kw):
            pass

        def _fetchone_with_rollback(self, *a, **kw):
            return ("quarterly",)

        def update_bundle_payload_section(self, c, p, key, value, edited_by=None):
            rec["frozen"][key] = value

    class D:
        facade = F()

    async def _agent(name, p, **kw):
        rec["agents"].append(name)
        if name == "wiley_supervisor_agent":
            return {"plan": []}                               # the planner wants nothing rewritten
        if name in ("wiley_briefing_agent", "wiley_recs_agent", "wiley_next_steps_agent"):
            assert "fresh finding" in json.dumps(p)
        return {"headline": "h", "recommendations": [{"headline": "r"}], "next_steps": [{"action": "n"}]}

    async def _none(*a, **k):
        return []

    async def _same(text, *a, **kw):
        return {"text": text, "changed": False}

    monkeypatch.setattr(app.database, "get_database_instance", lambda: D())
    monkeypatch.setattr(wbs, "_call_agent", _agent)
    monkeypatch.setattr(wbs, "_controller", lambda: None)
    monkeypatch.setattr(wbs, "_events_by_topic", lambda db, c, p: EVENTS)
    monkeypatch.setattr(wbs, "link_audit_findings", lambda c, p: [])
    monkeypatch.setattr(wbs, "narrative_gate_findings", _none)
    monkeypatch.setattr(wbs, "ensure_tension_displays", _none)
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda db, c, p: None)
    monkeypatch.setattr(gates, "run_input_gates", lambda c, p, **kw: [])
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, items_=None, **kw: {
        "synth": {"payload": payload, "locked_keys": []}, "payload": payload, "items": items,
        "events_by_topic": EVENTS, "topics_with_rows": {"Quantum"}})
    monkeypatch.setattr(wds, "invalidate_render_cache", lambda c, p: None)
    monkeypatch.setattr(wh, "humanize_enabled", lambda: False)
    monkeypatch.setattr(wh, "strip_forecast_verdicts", _same)
    monkeypatch.setattr(fn, "_persist_summary_key", lambda db, aid, k, v: rec["persisted"].append(k))
    monkeypatch.setattr(fn, "_persist_scenario_synthesis", lambda *a, **k: None)
    monkeypatch.setenv("WILEY_SKIP_NARRATIVE_REVIEW", "1")

    # The fake database cannot re-read the evidence; this test is about
    # order, so freshness is reported checked (the unchecked case has its own test).
    async def _fresh(*a, **k):
        return {}, True
    monkeypatch.setattr(wbs, "_stale_map", _fresh)

    async def _drain():
        return [u async for u in wbs.run_pipeline(items, cadence="quarterly", period_label="Q4 2026",
                                                  eos_per_topic={"Quantum": [{"title": "Grid collapse"}]})]
    stages = [(u["stage"], u["status"]) for u in asyncio.run(_drain())]
    order = [s for s, _st in stages]
    assert order.index("assessments") < order.index("supervisor") < order.index("briefing")
    assert ("supervisor", "stale_prose") in stages
    assert order.index("narrative_gates") < order.index("publication") < order.index("reviewer")
    # The planner asked for nothing; the stale topic prose was rewritten anyway.
    assert {"wiley_briefing_agent", "wiley_recs_agent", "wiley_next_steps_agent"} <= set(rec["agents"])
    # ...and stamped with the new version, so it freezes.
    want = pub.topic_versions_for(items, a)["Quantum"]
    assert items[0][0]["summary"]["assessment_versions"] == {
        "topic_briefing": want, "strategic_recommendations": want, "next_steps": want}
    snap = rec["frozen"][pub.PUBLICATION_KEY]
    assert pub.snapshot_problems(snap) == []
    assert {e["scenario"]: e["state"] for e in snap["scenarios"]} == {"S1": "ready", "S2": "blocked"}
    # The prompt version on file, whatever it is now.
    from app.services.tool_loader import get_tool_loader as _tl
    assert snap["versions"]["prompts"]["wiley_briefing_agent"] == \
        (_tl().get_agent("wiley_briefing_agent").metadata or {}).get("version")
    # S2 is blocked, so the bundle is blocked: it does not end as a pass.
    assert snap["bundle_state"]["state"] == "blocked" and pub.snapshot_problems(snap) == []
    assert stages[-1] == ("complete", "revision_requested")
    assert ("assessments", "completed") in stages


# ── Verifier round, 19 Oct 2026 ──────────────────────────────────────

def _pack_inputs(rows):
    """Recorded controller inputs for scenario S1, with the events as the
    controller records them (its own _event_input)."""
    from app.services import wiley_assessment_controller as c
    base = {"controller_version": c.CONTROLLER_VERSION, "topic": "Quantum", "scenario_key": "S1",
            "scenario_name": "S1", "protocol": {"claim": "S1 holds"}, "window": {}, "research_run_ids": ["rr1"],
            "ledger": [], "main_ledger_n": 0, "captures": {}, "coverage": {"status": "executed_with_limits"},
            "limits": [], "integrity": []}
    relevant = [r for r in rows if any(x.get("scenario") == "S1" for x in r.get("scenario_relevance") or [])]
    events = [c._event_input(r, {}, lambda cap: None, {}) for r in relevant]
    return {**base, "events": events}


def _row(eid, scenario="S1", action="announced", direction="confirms"):
    return {"id": eid, "actor": f"Actor{eid}", "action": action, "subject": f"thing {eid}",
            "event_date": "2026-10-01", "source_urls": [f"https://example.org/{eid}"],
            "scenario_relevance": [{"scenario": scenario, "direction": direction, "decided_by": "link judge"}],
            "retrieval": {}}


class _Reader:
    def __init__(self, run, rows):
        self._run, self.rows = run, rows

    def run(self, run_id):
        return self._run

    def events(self, topic):
        return self.rows

    def capture_text(self, cap):
        return None


def test_a_changed_evidence_pack_marks_the_scenario_stale_with_the_real_controller():
    """Nothing in the controller is patched: the pack is rebuilt with its own
    build_evidence_pack and evidence_hash from the run's recorded inputs and
    the events as they are now."""
    from app.services import wiley_assessment_controller as c
    rows = [_row(1), _row(2), _row(3, "S2", direction="counters")]
    inputs = _pack_inputs(rows)
    h = c.evidence_hash(c.build_evidence_pack(inputs))
    rec = {**_record("run-1", "x", ehash=h), "topic": "Quantum", "scenario_name": "S1"}
    a = {"Quantum": {"S1": rec}}
    items = [(_assessment(), None, None)]
    run = {"config": {"recorded_inputs": inputs}}

    def stale(rows_now):
        return asyncio.run(wbs._stale_map("quarterly", "Q4 2026", items, a, reader=_Reader(run, rows_now)))

    assert stale(rows) == ({}, True)
    assert wbs.current_evidence_hash(rec, run, rows, lambda cap: None) == h
    # An edited event, a new linked event, and a merge each change the pack.
    for rows_now in ([_row(1, action="withdrew"), _row(2), rows[2]],
                     rows + [_row(4)],
                     [_row(1), {**_row(2), "merged_into": 1}, rows[2]]):
        out, checked = stale(rows_now)
        assert checked and set(out) == {("Quantum", "S1")}, rows_now
        assert "the assessment rests on evidence" in out[("Quantum", "S1")]
    # An event linked only to another scenario does not.
    assert stale(rows + [_row(5, "S2")]) == ({}, True)
    # A run that ended before a pack has nothing to compare.
    assert asyncio.run(wbs._stale_map("quarterly", "Q4 2026", items, a,
                                      reader=_Reader({"config": {}}, rows))) == ({}, True)
    # A failed read is not a pass: freshness is reported unchecked.

    class _Broken(_Reader):
        def events(self, topic):
            raise RuntimeError("connection reset")
    assert asyncio.run(wbs._stale_map("quarterly", "Q4 2026", items, a,
                                      reader=_Broken(run, rows))) == ({}, False)


def _approve_setup(monkeypatch, snap, payload, items):
    written = {}

    class _Facade:
        def update_bundle_payload_section(self, c, p, key, value, edited_by=None):
            written[key] = value

        def upsert_forecast_bundle_review(self, *a, **k):
            return {"status": k.get("status")}

        def get_forecast_bundle_review(self, c, p):
            # Approval reads the LLM review's open errors (none here).
            return {}

    class _Db:
        facade = _Facade()

    async def _gates(c, p):
        return {"release_hash": "rh", "render_hash": "rr", "hash": "ev-hash"}, {}
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: _Db())
    monkeypatch.setattr(wds, "require_all_gates", _gates)
    monkeypatch.setattr(gates, "_load_inputs", lambda c, p, **kw: {
        "payload": payload, "synth": {"payload": payload, "locked_keys": []}, "items": items})
    monkeypatch.setattr(wds, "_checked_brief_items", lambda db, c, p, fp: (
        {"payload": payload}, items))
    monkeypatch.setattr(wbs, "freeze_publication", lambda *a, **k: pytest.fail("an approval never refreezes"))
    async def _fresh(c, p, snap, items):
        # The approval's evidence re-check reads the database;
        # tests/test_wiley_review3_group_d.py covers it.
        return []
    monkeypatch.setattr(wds, "frozen_stale_problems", _fresh)
    return written


def test_an_approval_binds_to_the_reviewed_snapshot_and_never_refreezes(monkeypatch, rendered_ok):
    snap, _files = rendered_ok
    a = _assessments(s2_state="qualified")
    items = _stamped_items(a)
    payload = {**_payload(a, items), pub.PUBLICATION_KEY: snap,
               "release_approval": {"publication_hash": "older", "manifests": {}, "approved_by": "ann",
                                    "sends": [{"sent_at": "t"}], "snapshot": {"hash": "older"}}}
    written = _approve_setup(monkeypatch, snap, payload, items)
    # The reviewer saw another publication: refused.
    with pytest.raises(wbs.BundleRequiresReviewError) as e:
        asyncio.run(wds.approve_release("quarterly", "Q4 2026", "oliver", publication_hash="0" * 64))
    assert "download the bundle again" in e.value.findings[0]["finding"] and not written
    # The publication the reviewer saw: approved, bound to it, earlier release kept.
    asyncio.run(wds.approve_release("quarterly", "Q4 2026", "oliver", publication_hash=snap["hash"]))
    rec = written[gates.RELEASE_KEY]
    assert rec["publication_hash"] == rec["reviewed_hash"] == snap["hash"] and rec["snapshot"] == snap
    assert rec["history"] == [{"publication_hash": "older", "release_hash": None, "render_hash": None,
                               "manifests": {}, "approved_by": "ann", "approved_at": None, "reviewed_hash": None,
                               "sends": [{"sent_at": "t"}], "snapshot": {"hash": "older"}}]
    # The saved brief changed since the files were rendered: stale, refused, nothing frozen.
    written.clear()
    edited = {**payload, "strategic_overview": "Edited after the download."}
    _approve_setup(monkeypatch, snap, edited, items)
    with pytest.raises(wbs.BundleRequiresReviewError) as e:
        asyncio.run(wds.approve_release("quarterly", "Q4 2026", "oliver", publication_hash=snap["hash"]))
    assert "download the bundle again" in e.value.findings[0]["finding"]


def test_an_approval_that_names_no_files_or_a_blocked_bundle_is_refused(monkeypatch, rendered, rendered_ok):
    # No hash: refused before any gate runs.
    async def _no_gates(c, p):
        raise AssertionError("the gates ran")
    monkeypatch.setattr(wds, "require_all_gates", _no_gates)
    with pytest.raises(wbs.BundleRequiresReviewError) as e:
        asyncio.run(wds.approve_release("quarterly", "Q4 2026", "oliver"))
    assert "does not name the files you reviewed" in e.value.findings[0]["finding"]
    # A blocked bundle (S2 blocked), with the right hash: refused, nothing written.
    snap, _files = rendered
    a = _assessments()
    items = _stamped_items(a)
    written = _approve_setup(monkeypatch, snap, {**_payload(a, items), pub.PUBLICATION_KEY: snap}, items)

    async def _pubfor(c, p, fp, **k):
        return snap, False
    monkeypatch.setattr(wds, "_publication_for_render", _pubfor)
    with pytest.raises(wbs.BundleRequiresReviewError) as e:
        asyncio.run(wds.approve_release("quarterly", "Q4 2026", "oliver", publication_hash=snap["hash"]))
    f = e.value.findings[0]
    assert f["artefact_key"] == "assessments" and "blocked_final_report" in f["finding"]
    assert "Quantum / S2: blocked" in f["finding"] and not written
    # An "all" bundle says why it can never be released.
    with pytest.raises(wbs.BundleRequiresReviewError) as e:
        asyncio.run(wds.approve_release("all", "2026-10-19", "oliver", publication_hash=snap["hash"]))
    assert "'all' bundle is review-only" in e.value.findings[0]["finding"] and not written


def test_kept_history_keeps_sent_snapshots_and_drops_unsent_ones():
    sent = {"publication_hash": "p1", "snapshot": {"hash": "p1"}, "sends": [{"sent_at": "t"}], "history": []}
    unsent = {"publication_hash": "p2", "snapshot": {"hash": "p2"}, "sends": [],
              "history": pub.carried_history(sent)}
    hist = pub.carried_history(unsent)
    assert [h["publication_hash"] for h in hist] == ["p1", "p2"]
    assert hist[0]["snapshot"] == {"hash": "p1"} and "snapshot" not in hist[1]
    assert pub.carried_history(None) == []


def test_review_downloads_are_the_bytes_the_manifest_hashes(monkeypatch, rendered):
    """The reviewer's HTML and Word files are byte for byte the approved
    ones, whatever the review verdict says."""
    snap, files = rendered

    class _Facade:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {"x": 1}, "topics": ["Quantum"]}

        def get_forecast_bundle_review(self, c, p):
            return {"status": "revision_requested", "reviewer_findings": [{"severity": "error", "finding": "f"}]}

    class _Db:
        facade = _Facade()

    async def _gates(c, p):
        return {"render_hash": "x", "hash": "ev-hash"}, {}

    async def _pubfor(c, p, fp, **k):
        return snap, False
    import app.database
    from datetime import datetime, timezone
    monkeypatch.setattr(app.database, "get_database_instance", lambda: _Db())
    monkeypatch.setattr(wds, "require_all_gates", _gates)
    monkeypatch.setattr(wds, "_checked_brief_items", lambda db, c, p, fp: ({"payload": {}}, []))
    monkeypatch.setattr(wds, "_publication_for_render", _pubfor)
    when = datetime(2026, 10, 17, tzinfo=timezone.utc)
    assert asyncio.run(wds.generate_bundle_html("quarterly", when=when))[0] == files["html"]
    assert asyncio.run(wds.generate_bundle_docx("quarterly", when=when))[0] == files["docx"]
    assert pub.render_format(snap, "pptx") == files["pptx"]


def test_headline_findings_and_body_rows_print_the_register(rendered):
    """The blocked scenario is listed as not assessed on the headline slide;
    the tables and evidence slides print the register's state, counts and
    coverage. Link counts decide nothing."""
    snap, files = rendered
    for fmt in ("md", "docx", "html", "pptx"):
        body = body_rows.extract_body(fmt, files[fmt])
        assert body, fmt
        # List headers carry a count, not a state; body_problems checks them.
        s2 = [r for r in body if r["scenario"] == "S2" and r["where"] != "evidence list"]
        assert s2 and all(r["state"] == "blocked" for r in s2), (fmt, s2)
        for r in s2:
            if "supporting" in r:
                assert (r["supporting"], r["challenging"], r["coverage_status"]) == (2, 1, "executed_with_limits")
        assert body_rows.body_problems(snap, fmt, body) == [], fmt
    heads = [r for r in body_rows.extract_body("pptx", files["pptx"]) if r["where"] == "headline findings"]
    assert {(r["scenario"], r["state"]) for r in heads} == {("S1", "ready"), ("S2", "blocked")}
    from pptx import Presentation
    import io
    text = " ".join(sh.text_frame.text for sl in Presentation(io.BytesIO(files["pptx"])).slides
                    for sh in sl.shapes if getattr(sh, "has_text_frame", False) and sh.has_text_frame)
    assert "1 challenging, 0 supporting" not in text and "Not assessed" in text


def _rehash(snap):
    snap = pub.roundtrip(snap)
    snap["hash"] = pub.sha({k: v for k, v in snap.items() if k != "hash"})
    return snap


def test_tables_and_slides_print_the_frozen_row_and_entry_values():
    """Review finding (19 Oct 2026): the build-time body check re-read values
    the renderers copy from publication_row, so it could not catch anything.
    This test does the job instead: change the frozen row's and entry's
    counts and coverage, render, and every table, grid and evidence slide
    prints the changed values, never a recount of the linked events."""
    snap = _snapshot(_assessments(s2_state="qualified"))
    snap = copy.deepcopy(snap)
    for e in snap["scenarios"]:
        if e["scenario"] == "S2":
            e["counts"] = {"supporting": 17, "challenging": 13, "held": 0}
            e["coverage_status"] = "incomplete"
            e["line"] = pub.register_line(e)
    by = {pub._row_key(e["topic"], e["scenario"]): e for e in snap["scenarios"]}
    snap["scenario_rows"] = [pub.publication_row(r, by[pub._row_key(r["topic"], r["scenario"])])
                             for r in snap["scenario_rows"]]
    snap = _rehash(snap)
    files = pub.render_all(snap)
    assert pub.cross_format_problems(snap, files) == []
    for fmt in ("md", "docx", "html", "pptx"):
        rows = [r for r in body_rows.extract_body(fmt, files[fmt]) if r["scenario"] == "S2" and "supporting" in r]
        assert rows, fmt
        assert all((r["supporting"], r["challenging"], r["coverage_status"]) == (17, 13, "incomplete")
                   for r in rows), (fmt, rows)
        assert body_rows.body_problems(snap, fmt, body_rows.extract_body(fmt, files[fmt])) == [], fmt


def test_the_snapshot_holds_the_theme_events_and_new_emerging_themes():
    """Filtering the themes slide's events and diffing against the prior run
    happen before the freeze, not in the exporter."""
    held = {**_event(9, "S1"), "requires_review": True}
    snap = pub.build_snapshot(
        cadence="quarterly", period_label="Q4 2026",
        items=[(_assessment(), None, {**_assessment(), "surprises": []})], payload={}, locked_keys=[],
        rows=[], events_by_topic={"Quantum": EVENTS["Quantum"] + [held]}, explorer_events=[], coverage={},
        assessments={})
    assert [e["id"] for e in snap["theme_events"]["Quantum"]] == [1, 2, 3]
    assert snap["new_surprise_labels"] == {"Quantum": ["Logical qubits"]}


# ── Verifier round 2, 19 Oct 2026 ────────────────────────────────────

def _slide_text(prs, index=-1):
    out = []
    for shape in prs.slides[index].shapes:
        if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
            out.append(shape.text_frame.text)
    return "\n".join(out)


def _deck():
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    return prs


def test_strategic_domains_card_follows_the_assessment_state_not_counts():
    from app.services.forecast_pptx_export import _add_five_domains_summary_slide
    # S1 comes first and has the counts and the stale imperative; it is blocked.
    a = {"Quantum": {"S1": _record("v1", "unused", state="blocked"),
                     "S2": _record("v2", "Second vendor reported logical qubits")}}
    snap = _snapshot(a)
    item = copy.deepcopy(_stamped_items(a)[0][0])
    item["scenario_verdicts"][0].update({"supports": 90, "contradicts": 40,
                                         "synthesis": {"key_signals": ["OLD SIGNAL"],
                                                       "strategic_imperative": "OLD IMPERATIVE"}})
    item["summary"]["baseline_correction"] = {"per_scenario": {"0": {"net_rate": 0.9}, "1": {"net_rate": 0.0}}}
    prs = _deck()
    _add_five_domains_summary_slide(prs, [(item, None, None)], publication=snap)
    text = _slide_text(prs)
    assert "Second vendor reported logical qubits" in text
    assert "quantum-safe submission tooling" in text and "IMPLICATION FOR WILEY" in text
    assert "Scenario: S2 (Assessment ready)" in text
    assert "OLD" not in text
    # No usable assessment: the card says so and gives the reason.
    b = {"Quantum": {"S1": _record("v1", "x", state="blocked"), "S2": _record("v2", "y", state="blocked")}}
    prs = _deck()
    _add_five_domains_summary_slide(prs, [(item, None, None)], publication=_snapshot(b))
    text = _slide_text(prs)
    assert "No scenario in this topic has a ready or qualified assessment" in text
    assert "missing passages for 2 material premises" in text and "OLD" not in text


def test_a_stale_scenario_imperative_blocks_the_freeze_and_is_rewritten():
    a = _assessments()
    items = _stamped_items(a)
    v = pub.topic_versions_for(items, a)["Quantum"]
    items[0][0]["scenario_verdicts"][0]["synthesis"] = {"key_signals": ["x"], "strategic_imperative": "Lean in"}
    payload = _payload(a, items)
    problems = pub.prose_version_problems(items, payload, [], pub.topic_versions_for(items, a))
    assert any("key signals and imperative of S1" in p for p in problems), problems
    with pytest.raises(pub.PublicationError):
        _snapshot(a, items=items, payload=payload)
    assert wbs._stale_prose_targets(items, payload, [], _actx(a, items)) == {"recommendations": {"Quantum"}}
    # The same text stamped with the current version passes.
    items[0][0]["scenario_verdicts"][0]["synthesis"]["assessment_version"] = v
    assert pub.prose_version_problems(items, payload, [], pub.topic_versions_for(items, a)) == []
    assert wbs._stale_prose_targets(items, payload, [], _actx(a, items)) == {}


def test_recommendations_empty_an_imperative_they_did_not_rewrite(monkeypatch):
    import app.services.forecast_narrative as fn
    written = []
    monkeypatch.setattr(fn, "_persist_summary_key", lambda *a, **k: None)
    monkeypatch.setattr(fn, "_persist_scenario_synthesis", lambda db, aid, idx, p: written.append((idx, p)))
    items = [(_assessment(), None, None)]
    for v in items[0][0]["scenario_verdicts"]:
        v["synthesis"] = {"key_signals": ["old"], "strategic_imperative": "Old", "assessment_version": "v1"}
    wbs._persist_recommendations(None, items, "Quantum", {
        "recommendations": [{"headline": "R"}],
        "scenario_imperatives": [{"scenario": "S1", "imperative": "New", "key_signals": ["k"]}]}, version="v2")
    got = dict(written)
    assert got[0]["strategic_imperative"] == "New" and got[0]["assessment_version"] == "v2"
    assert got[1] == {"key_signals": [], "strategic_imperative": "", "assessment_version": "v2", "evidence_ids": []}


def test_the_freeze_refuses_an_assessment_whose_evidence_was_not_rechecked():
    a = _assessments()
    items = _stamped_items(a)
    kw = dict(cadence="quarterly", period_label="Q4 2026", items=items, payload=_payload(a, items),
              locked_keys=[], rows=scenario_rows(items, EVENTS, COVERAGE), events_by_topic=EVENTS,
              explorer_events=[], coverage=COVERAGE, assessments=a)
    with pytest.raises(pub.PublicationError) as e:
        pub.build_snapshot(**kw, freshness_checked=False)
    assert "could not be re-read" in str(e.value) and "Quantum / S1" in str(e.value)
    # Nothing ready or qualified: nothing would print "Assessment ready", so it freezes.
    b = {"Quantum": {"S1": _record("v1", "x", state="blocked"), "S2": _record("v2", "y", state="blocked")}}
    items_b = _stamped_items(b)
    snap = pub.build_snapshot(**{**kw, "items": items_b, "payload": _payload(b, items_b), "assessments": b},
                              freshness_checked=False)
    assert {e["state"] for e in snap["scenarios"]} == {"blocked"}


def test_stale_map_with_no_assessments_needs_no_evidence_reader():
    items = [(_assessment(), None, None)]
    # The autouse fixture makes the database unavailable, so the reader cannot be built.
    assert asyncio.run(wbs._stale_map("quarterly", "Q4 2026", items, {})) == ({}, True)
    assert asyncio.run(wbs._stale_map("quarterly", "Q4 2026", items, _assessments())) == ({}, False)


def test_a_build_never_writes_the_release_approval(monkeypatch):
    sent = {}

    class F:
        def _fetchone_with_rollback(self, sql, params, **kw):
            sent.update(params)

    class D:
        facade = F()
    monkeypatch.setattr(wds, "invalidate_render_cache", lambda c, p: None)
    wbs._save_synthesis(D(), "quarterly", "Q4 2026",
                        {"strategic_overview": "o", "release_approval": {"sends": ["stale copy"]}}, ["Quantum"])
    assert "release_approval" in sent["ext"]
    assert "release_approval" not in json.loads(sent["built"])


def test_the_deck_prints_frozen_tallies():
    from app.services.forecast_pptx_export import _add_key_insights_slide, _add_whats_changed_section_slide
    a = _assessments()
    items = _stamped_items(a)
    payload = {**_payload(a, items), "whats_changed": {"events": ["e1", "e2", " "], "events_total": 1}}
    snap = _snapshot(a, items=items, payload=payload)
    t = snap["tallies"]
    assert t["topics"]["Quantum"] == {"scenarios": 2, "assessed": 1, "not_assessed": 1}
    assert t["all"] == {"scenarios": 2, "assessed": 1, "not_assessed": 1}
    assert t["whats_changed_events_total"] == 2
    assert t["theme_events_total"] == {"Quantum": 3}
    # The slide prints the tally it is given, whatever the rows hold.
    prs = _deck()
    _add_key_insights_slide(prs, items[0][0], rows=[{"state": "blocked"}] * 5,
                            tally={"scenarios": 7, "not_assessed": 3})
    assert "3 of 7 scenarios have no verified assessment" in _slide_text(prs)
    prs = _deck()
    _add_whats_changed_section_slide(prs, {"events": ["IBM announced Starling", "IonQ opened a centre"]},
                                     period_label="Q4 2026", events_total=40)
    assert "Showing 2 of 40 named events" in _slide_text(prs)


def test_the_rendered_deck_carries_the_frozen_not_assessed_count(rendered):
    from pptx import Presentation
    from io import BytesIO
    snap, _files = rendered
    # Key Insights is in the updates-only deck.
    deck = Presentation(BytesIO(pub.render_format(snap, "pptx", updates_only=True)))
    text = "\n".join(_slide_text(deck, i) for i in range(len(deck.slides)))
    assert "1 of 2 scenario has no verified assessment" in text


def test_review_ledger_gives_the_agents_the_assessment_and_no_status(monkeypatch):
    import app.services.wiley_narrative_review as nr
    a = _assessments(text="Logical qubit yield rose 40% at a second vendor")
    items = [(_assessment(), None, None)]
    ledger = nr._ledger(items, EVENTS, {}, coverage=COVERAGE, actx=_actx(a, items))
    s1 = ledger["Quantum"]["scenarios"][0]
    # The preflight keeps its evidence-state fields...
    assert "status" in s1 and "n_confirm" in s1
    # ...and every scenario carries its verified assessment.
    assert s1["assessment"]["state"] == "ready"
    assert ledger["Quantum"]["scenarios"][1]["assessment"]["state"] == "blocked"
    agent = nr._agent_ledger(ledger)
    for sc in agent["Quantum"]["scenarios"]:
        assert not set(sc) & set(nr._AGENT_HIDDEN), set(sc) & set(nr._AGENT_HIDDEN)
        assert "assessment" in sc and "events" in sc
    assert not (_keys(agent) - {"coverage"}) & (BANNED - {"state"}), _keys(agent) & BANNED
    # The argument is a source: its text and its figures are facts.
    _dates, nums, corpus = nr._facts([ledger["Quantum"]])
    assert "logical qubit yield rose 40% at a second vendor" in corpus and "40" in nums
    # The judge and the repair agent receive the agent ledger.
    seen = {}

    async def _agent(name, payload, **kw):
        seen[name] = payload
        return {"findings": []} if name == "wiley_narrative_judge_agent" else {"segments": []}
    monkeypatch.setattr(wbs, "_call_agent", _agent)
    seg = {"target": "Quantum.briefing.lede", "topic": "Quantum", "kind": "topic", "path": "topic_briefing.lede",
           "text": "Some prose.", "assessment_id": "a1"}
    asyncio.run(nr.judge([seg], ledger, {}))
    asyncio.run(nr._repair_with_cadence(None, "quarterly", "Q4 2026", [seg],
                                        [{"target": seg["target"], "severity": "error", "finding": "f",
                                          "claim_text": "Some prose."}], ledger, {}))
    for name in ("wiley_narrative_judge_agent", "wiley_repair_agent"):
        for sc in seen[name]["ledger"]["Quantum"]["scenarios"]:
            assert not set(sc) & set(nr._AGENT_HIDDEN), (name, set(sc))
            assert sc["assessment"]["state"] in ("ready", "blocked")


def test_review_and_judge_prompts_carry_no_status_tallies():
    root = Path(__file__).resolve().parents[1] / "data" / "auspex" / "agents"
    judge = (root / "wiley_narrative_judge_agent.md").read_text()
    repair = (root / "wiley_repair_agent.md").read_text()
    for text in (judge, repair):
        # 1.8.0 dropped the status tallies; any later version keeps that.
        v = re.search(r"^version:\s*(\d+)\.(\d+)\.(\d+)", text, re.M)
        assert v and tuple(int(x) for x in v.groups()) >= (1, 8, 0)
        assert "n_confirm" not in text and "article_share_delta_pct" not in text
        assert "assessment.argument" in text
    assert "counted from the ledger's `status` values" not in repair



# ── Review fixes, 19 Oct 2026 (group A) ──────────────────────────────

# The one record on wiley_pilot (SELECT payload -> 'scenario_assessments'
# FROM forecast_bundle_synthesis, 19 Oct 2026), trimmed: blocked before
# research, so it never built a pack.
PILOT_RECORD = {
    "topic": "Quantum Advantage", "cadence": "quarterly", "period_label": "Q4 2026",
    "counts": {"held": 0, "mixed": 0, "neutral": 0, "no_link": 0, "confirms": 0, "counters": 0, "rejected": 0,
               "undecided": 0, "premise_ok": 0, "summary_only": 0, "out_of_window": 0},
    "limits": ["the support lane has no recorded search", "the challenge lane has no recorded search",
               "the discovery lane has no recorded search"],
    "reasons": ["no evidence protocol for this scenario",
                "no protocol on record; the protocol writer and checker were run"],
    "argument": None, "scenario_key": "Logical Qubit Transition Reshapes Roadmaps",
    "scenario_name": "Logical Qubit Transition Reshapes Roadmaps", "terminal_state": "blocked",
    "evidence_hash": "a7f39db26563dfe35e7c727974ae0c092d7a7737a714c5df79c2200864512f40",
    "assessment_version": "3ecef99f60034997b46716bfcd57754f", "weak_evidence_ids": [], "evidence_ids_cited": [],
    "withheld_statements": []}


def test_pack_counts_in_the_stored_shape_print_as_supporting_and_challenging():
    rec = {**_record("r1", "Actor1 announced thing 1"),
           "counts": {"confirms": 11, "counters": 2, "mixed": 1, "held": 1, "neutral": 3}}
    e = pub._entry("Quantum", "S1", pub.scenario_view(rec), None)
    # A mixed event both confirms and counters, so it is in both columns.
    assert e["counts"] == {"supporting": 12, "challenging": 3, "held": 1}
    assert "Evidence pack: 12 supporting, 3 challenging, 1 held" in e["line"]


def test_a_record_with_no_pack_shows_the_linked_events():
    view = pub.scenario_view(PILOT_RECORD)
    assert view["has_pack"] is False
    e = pub._entry("Quantum Advantage", "Logical Qubit Transition Reshapes Roadmaps", view,
                   {"n_support": 3, "n_challenge": 1, "coverage_status": "not_run"})
    assert e["state"] == "blocked" and e["counts_basis"] == "linked_events"
    assert "Assessment blocked. Linked events: 3 supporting, 1 challenging, 0 held." in e["line"]
    assert "Reason: no evidence protocol for this scenario" in e["line"]
    # The controller's flag decides when it is there.
    assert pub.has_pack({**PILOT_RECORD, "pack_built": True}) is True
    assert pub.has_pack({**PILOT_RECORD, "counts": {"confirms": 1}}) is True


def test_coverage_is_the_runs_own_not_the_rows():
    rec = {**_record("r1", "Actor1 announced thing 1"), "coverage": {"status": None}}
    e = pub._entry("Quantum", "S1", pub.scenario_view(rec), {"coverage_status": "executed_with_limits"})
    assert e["coverage_status"] == "not_recorded"


def test_a_citation_no_assessment_holds_stops_the_freeze():
    a = _assessments()
    items = _stamped_items(a, {"strategic_recommendations": [
        {"headline": "R", "rationale": "x", "horizon": "0-6 months", "evidence_ids": ["E999"]}]})
    with pytest.raises(pub.PublicationError) as e:
        _snapshot(a, items=items)
    assert any("cites evidence id E999, which no scenario assessment holds" in p for p in e.value.problems)


def test_a_citation_in_a_scenario_imperative_stops_the_freeze():
    a = _assessments()
    items = _stamped_items(a)
    v = pub.topic_versions_for(items, a)["Quantum"]
    verdicts = items[0][0]["scenario_verdicts"]
    target = next(x for x in verdicts if x.get("verdict_label") != "Done")
    target["synthesis"] = {"strategic_imperative": "Act now", "key_signals": ["k"], "evidence_ids": ["ev:404"],
                           "assessment_version": v}
    with pytest.raises(pub.PublicationError) as e:
        _snapshot(a, items=items)
    assert any("key signals cites evidence id ev:404" in p for p in e.value.problems)


def test_known_citations_freeze():
    a = _assessments()
    items = _stamped_items(a, {"strategic_recommendations": [
        {"headline": "R", "rationale": "x", "horizon": "0-6 months", "evidence_ids": ["ev:1"]}]})
    snap = _snapshot(a, items=items)
    assert snap["scenarios"][0]["evidence_ids"] == ["ev:1", "ev:3"]


def test_snapshot_limits_carry_the_reasons_and_pack_limits():
    """Review finding: the snapshot's limits were always []. They now list
    each scenario's pack limits, the reasons of any scenario not ready, and
    the data quality note, and the audit export prints them."""
    snap = _snapshot()
    assert "Quantum — S1: one lane ran with a reduced query budget" in snap["limits"]
    assert "Quantum — S2 (blocked): missing passages for 2 material premises" in snap["limits"]
    audit = json.loads(pub.render_audit_export(snap))
    assert audit["limits"] == snap["limits"]


# ── Re-check round, 19 Oct 2026 (group A) ────────────────────────────

def _pack_differs_snapshot():
    """S1's pack counts (7/4/3, stored shape) differ from its two linked
    supporting events, as they will for most assessed scenarios."""
    a = _assessments(s2_state="qualified")
    a["Quantum"]["S1"]["counts"] = {"confirms": 7, "counters": 4, "mixed": 0, "held": 3, "neutral": 1}
    return _snapshot(a)


def _md_table(head, rows):
    lines = ["## Quantum", "| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(r) + " |" for r in rows]
    return ("\n".join(lines) + "\n").encode()


def test_count_columns_must_say_what_they_count():
    snap = _pack_differs_snapshot()
    e = {x["scenario"]: x for x in snap["scenarios"]}["S1"]
    assert e["counts"] == {"supporting": 7, "challenging": 4, "held": 3} and e["counts_basis"] == "evidence_pack"
    row = pub.frozen_row(snap, "Quantum", "S1")
    assert row["counts_label"] == "Evidence pack" and len(row["supporting"]) == 2
    cov = pub.COVERAGE_WORDS[e["coverage_status"]]
    # The real Markdown and Word tables label their pack counts.
    files = pub.render_all(snap)
    for fmt in ("md", "docx", "html"):
        rows = [r for r in body_rows.extract_body(fmt, files[fmt]) if r["scenario"] == "S1"]
        assert rows and all(r["basis"] == "evidence_pack" for r in rows), (fmt, rows)
        assert body_rows.body_problems(snap, fmt, rows) == [], fmt
    cells = ["S1", "Assessment ready", "7", "4", cov]
    # Unlabelled "Supporting" over pack counts: flagged.
    bare = body_rows.extract_body("md", _md_table(["Scenario", "Evidence", "Supporting", "Challenging",
                                             "Search coverage"], [cells]))
    assert bare and bare[0]["basis"] is None
    assert any("not labelled by what they count" in p for p in body_rows.body_problems(snap, "md", bare))
    # Labelled in the header: passes.
    good = body_rows.extract_body("md", _md_table(["Scenario", "Evidence", "Evidence pack: supporting",
                                             "Evidence pack: challenging", "Search coverage"], [cells]))
    assert body_rows.body_problems(snap, "md", good) == []
    # Labelled per row, but with the wrong basis: flagged.
    wrong = body_rows.extract_body("md", _md_table(["Scenario", "Evidence", "Supporting", "Challenging",
                                              "Search coverage", "Counted from"], [cells + ["Linked events"]]))
    assert any("labelled as the linked events" in p for p in body_rows.body_problems(snap, "md", wrong))
    # An added column does not shift the read.
    extra = body_rows.extract_body("md", _md_table(["Scenario", "Horizon", "Evidence", "Supporting", "Challenging",
                                              "Search coverage", "Counted from", "Baseline"],
                                             [["S1", "H1", "Assessment ready", "7", "4", cov, "Evidence pack",
                                               "65%"]]))
    assert extra and body_rows.body_problems(snap, "md", extra) == []


def test_docx_count_columns_are_read_by_header():
    import docx
    snap = _pack_differs_snapshot()
    cov = pub.COVERAGE_WORDS[{x["scenario"]: x for x in snap["scenarios"]}["S1"]["coverage_status"]]

    def doc(head, cells):
        d = docx.Document()
        t = d.add_table(rows=2, cols=len(head))
        for i, h in enumerate(head):
            t.rows[0].cells[i].text = h
        for i, c in enumerate(cells):
            t.rows[1].cells[i].text = c
        buf = io.BytesIO()
        d.save(buf)
        return buf.getvalue()
    bare = doc(["Scenario", "Evidence", "Supporting", "Challenging", "Search coverage"],
               ["S1", "Assessment ready", "7", "4", cov])
    assert any("not labelled" in p for p in body_rows.body_problems(snap, "docx", body_rows.extract_body("docx", bare)))
    ok = doc(["Scenario", "Evidence", "Supporting", "Challenging", "Search coverage", "Counted from"],
             ["S1", "Assessment ready", "7", "4", cov, "Evidence pack"])
    assert body_rows.body_problems(snap, "docx", body_rows.extract_body("docx", ok)) == []


def test_html_grid_counts_must_carry_their_basis():
    snap = _pack_differs_snapshot()
    html = pub.render_all(snap)["html"].decode()
    m = re.search(r'(<script type="application/json" id="data">)(.*?)(</script>)', html, re.S)
    data = json.loads(m.group(2))

    def with_basis(fn):
        d = json.loads(json.dumps(data))
        for t in d["trends"]:
            fn(t)
        return (html[:m.start(2)] + json.dumps(d) + html[m.end(2):]).encode()
    unl = with_basis(lambda t: t.pop("counts_basis", None))
    assert any("evidence grid" in p and "not labelled" in p
               for p in body_rows.body_problems(snap, "html", body_rows.extract_body("html", unl)))
    lab = with_basis(lambda t: t.update(counts_basis="evidence_pack"))
    assert body_rows.body_problems(snap, "html", body_rows.extract_body("html", lab)) == []


def test_deck_list_headers_must_name_and_match_what_they_count():
    snap = _pack_differs_snapshot()
    rows = body_rows.extract_body("pptx", pub.render_all(snap)["pptx"])
    lists = [r for r in rows if r["where"] == "evidence list" and r["scenario"] == "S1"]
    assert {r["side"] for r in lists} == {"supporting", "challenging"}
    # The deck's linked-event headers give the linked counts (2 and 0).
    assert body_rows.body_problems(snap, "pptx", lists) == []
    sup = next(r for r in lists if r["side"] == "supporting")
    assert sup["basis"] == "linked_events" and sup["n"] == 2
    # A header giving the pack count over the linked list: flagged.
    assert any("gives 7" in p for p in body_rows.body_problems(snap, "pptx", [{**sup, "n": 7}]))
    # A header that names neither: flagged.
    assert any("does not say" in p for p in body_rows.body_problems(snap, "pptx", [{**sup, "basis": None}]))
    # Labelled as the pack, it must give the pack count.
    assert body_rows.body_problems(snap, "pptx", [{**sup, "basis": "evidence_pack", "n": 7}]) == []


def test_one_brief_key_covers_verdicts_topics_and_overlays():
    a = _assessments()
    items = _stamped_items(a)
    payload = _payload(a, items)
    synth = {"payload": payload, "topics": ["Quantum"], "locked_keys": []}
    k = pub.brief_key(synth, items)
    assert k == pub.brief_key(copy.deepcopy(synth), copy.deepcopy(items))
    # An edit to a scenario's saved verdict changes the key (the gap the
    # review found between source_key and _synth_key).
    items2 = copy.deepcopy(items)
    items2[0][0]["scenario_verdicts"][0]["synthesis"] = {"imperative": "Act now"}
    assert pub.brief_key(synth, items2) != k
    assert pub.brief_key({**synth, "topics": ["Quantum", "AI"]}, items) != k
    assert pub.brief_key(synth, items, {"Quantum": {"deck_scenarios": [{"name": "S1"}]}}) != k
    # The snapshot and is_current use the same key.
    snap = pub.build_snapshot(
        cadence="quarterly", period_label="Q4 2026", items=items, payload=payload, locked_keys=[],
        rows=scenario_rows(items, EVENTS, COVERAGE), events_by_topic=EVENTS,
        explorer_events=explorer_events(EVENTS), coverage=COVERAGE, assessments=a, evidence_hash="ev-hash",
        synth_topics=["Quantum"], overlays={"Quantum": {"deck_scenarios": []}})
    assert pub.is_current(snap, payload, items, [], "ev-hash", synth_topics=["Quantum"],
                          overlays={"Quantum": {"deck_scenarios": []}})
    assert not pub.is_current(snap, payload, items2, [], "ev-hash", synth_topics=["Quantum"],
                              overlays={"Quantum": {"deck_scenarios": []}})
    assert not pub.is_current(snap, payload, items, [], "ev-hash", synth_topics=["Quantum"],
                              overlays={"Quantum": {"deck_scenarios": [{"name": "S1"}]}})
