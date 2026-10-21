"""Review 3 (19 Oct 2026), group A: the assessment controller and the
publication. Each test runs the real controller loop, quote gate, pack
builder, Part A capture code or publication renderer; only the model, the
search and the database are stand-ins.
"""
import asyncio
import copy
import hashlib

import pytest

from app.services import wiley_assessment_controller as wac
from app.services import wiley_publication as pub
from tests.test_wiley_assessment_controller import (IBM_QUOTE, IBM_TEXT, SCEN, TOPIC, Model, assess, cap, event,
                                                    go, make_deps, one_support, pub_text, run)


def _fact(text, ev=("E1",)):
    return {"text": text, "kind": "fact", "evidence": list(ev)}


# ── Model-supplied fields of the wrong shape never crash a run ─────────

def test_verifier_finding_with_a_list_id_is_discarded_and_the_calls_are_kept():
    events, caps = one_support()
    arg = assess(what_changed=[_fact("IBM unveiled its Nighthawk processor with 120 qubits.")])
    bad = {"findings": [{"type": "misleading_inference", "statement_id": "what_changed.1",
                         "argument_quote": "IBM unveiled its Nighthawk processor",
                         "evidence_id": ["E1"], "passage_quote": IBM_QUOTE, "explanation": "x"}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg], verify=[bad]))
    out = go(deps)
    assert out["terminal_state"] == "ready", out["reasons"]
    row = store.rows[out["run_id"]]
    dropped = row["verification"]["discarded"]
    assert any("wrong shape" in d["dropped"] and "evidence_id" in d["dropped"] for d in dropped)
    assert [c["purpose"] for c in row["rounds"]["calls"]] == ["assess", "verify"]


def test_repair_with_bad_ids_is_logged_not_applied_and_the_run_goes_on():
    events, caps = one_support()
    arg = assess(what_changed=[_fact("IBM unveiled its Nighthawk processor with 120 qubits."),
                               {"text": "The scenario is holding.", "kind": "inference", "evidence": ["E1"]}])
    junk = {"repairs": [{"statement_id": 2, "replacement": {"text": "x"}},
                        {"statement_id": ["what_changed.2"], "replacement": None},
                        {"statement_id": "what_changed.2", "replacement": ["not", "a", "statement"]},
                        "free text"]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, junk, junk]))
    out = go(deps)
    assert out["terminal_state"] == "qualified"
    logs = [r["repairs"] for r in store.rows[out["run_id"]]["rounds"]["rounds"] if r["step"] == "repair"]
    whys = [x.get("why") or "" for log in logs for x in log]
    assert any("statement_id is a list" in w for w in whys)
    assert any("replacement is a list" in w for w in whys)
    assert any("not an object" in w for w in whys)
    assert "holding" not in pub_text(state["published"][(TOPIC, SCEN)]).lower()


def test_evidence_given_as_one_string_is_one_id():
    arg = wac.normalise_argument({"what_changed": [{"text": "A thing.", "kind": "fact", "evidence": "E12"}],
                                  "uncertainty": 7, "actions": [{"text": ["a", "b"]}]})
    assert arg["what_changed"][0]["evidence"] == ["E12"]
    assert arg["uncertainty"] == [] and arg["actions"] == []


def test_a_crash_midway_still_stores_the_paid_calls(monkeypatch):
    events, caps = one_support()
    arg = assess(what_changed=[_fact("IBM unveiled its Nighthawk processor with 120 qubits.")])
    deps, store, state = make_deps(events, caps, Model(assess=[arg]))

    def boom(*a, **k):
        raise RuntimeError("bug in the gate")
    monkeypatch.setattr(wac, "quote_gate", boom)
    out = go(deps)
    assert out["terminal_state"] == "blocked"
    row = store.rows[out["run_id"]]
    assert [c["purpose"] for c in row["rounds"]["calls"]] == ["assess", "verify"]
    assert any("the controller failed: RuntimeError: bug in the gate" in r for r in out["reasons"])
    # A crash is not the writer's fault.
    assert not any("assessment agent returned nothing" in r for r in out["reasons"])


# ── The passage quote may leave the page's markdown out ─────────────────

MD_TEXT = ("Armonk, Oct 1. [IBM](https://ibm.com/news) unveiled its **Nighthawk** processor with 120 qubits "
           "at its developer conference. The company said its roadmap still targets fault tolerance by 2029.")
MD_QUOTE = "[IBM](https://ibm.com/news) unveiled its **Nighthawk** processor with 120 qubits"


def _md_case():
    uri = "https://ex.com/1"
    events = [event(1, "confirms", MD_QUOTE, uri, start=MD_TEXT.index(MD_QUOTE))]
    return events, {uri: cap(uri, MD_TEXT, cid=1)}


def test_a_plain_word_quote_of_a_markdown_passage_is_kept():
    events, caps = _md_case()
    arg = assess(what_changed=[_fact("IBM's processor shows quantum advantage has arrived.")])
    finding = {"findings": [{"type": "misleading_inference", "statement_id": "what_changed.1",
                             "argument_quote": "IBM's processor shows quantum advantage has arrived",
                             "evidence_id": "E1", "passage_quote": "IBM unveiled its Nighthawk processor",
                             "explanation": "The passage reports a processor, not quantum advantage."}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, {"repairs": []}, {"repairs": []}],
                                                       verify=[finding, finding, finding]))
    out = go(deps)
    assert out["open_findings"].get("misleading_inference") == 1, out
    assert out["terminal_state"] == "qualified"
    assert "quantum advantage" not in pub_text(state["published"][(TOPIC, SCEN)]).lower()


def test_markup_is_forgiven_but_a_changed_word_is_not():
    texts = [MD_TEXT]
    assert wac.passage_quote_found("IBM unveiled its Nighthawk processor", texts)
    assert wac.passage_quote_found("[IBM](https://ibm.com/news) unveiled its **Nighthawk** processor", texts)
    assert not wac.passage_quote_found("IBM unveiled its Nighthawk quantum computer", texts)
    assert not wac.passage_quote_found("Google unveiled its Nighthawk processor", texts)


# ── A finding cannot borrow another statement's weak evidence ──────────

def test_a_weak_id_the_statement_does_not_cite_needs_a_passage_quote():
    events, caps = one_support()
    events.append(event(7, "confirms", grounding="summary_only", actor="Google"))
    pack_arg = assess(what_changed=[_fact("IBM unveiled its Nighthawk processor with 120 qubits.")])
    finding = {"findings": [{"type": "unsupported_premise", "statement_id": "what_changed.1",
                             "argument_quote": "IBM unveiled its Nighthawk processor", "evidence_id": "E7",
                             "passage_quote": "", "explanation": "rests on E7"}]}
    deps, store, state = make_deps(events, caps, Model(assess=[pack_arg], verify=[finding]))
    out = go(deps)
    assert out["terminal_state"] == "ready", out["reasons"]
    dropped = store.rows[out["run_id"]]["verification"]["discarded"]
    assert any(d["dropped"].startswith("passage quote not found") for d in dropped)


# ── A repair starts only with room for its re-check ─────────────────────

def _uncited():
    return assess(what_changed=[_fact("IBM unveiled its Nighthawk processor with 120 qubits."),
                                {"text": "Vendors moved their targets.", "kind": "fact", "evidence": []}])


def test_no_repair_without_room_for_the_recheck_ends_qualified_not_blocked():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[_uncited(), {"repairs": []}]))
    out = go(deps, budget={"model_calls": 3})
    assert out["terminal_state"] == "qualified", out["reasons"]
    assert any("no room for a repair and its re-check" in r for r in out["reasons"])
    calls = store.rows[out["run_id"]]["rounds"]["calls"]
    assert [c["purpose"] for c in calls] == ["assess", "verify"]
    pub_rec = state["published"][(TOPIC, SCEN)]
    assert any(w["statement_id"] == "what_changed.2" for w in pub_rec["withheld_statements"])


def test_with_room_the_repair_and_recheck_run():
    events, caps = one_support()
    fix = {"repairs": [{"statement_id": "what_changed.2", "replacement": None}]}
    deps, store, state = make_deps(events, caps, Model(assess=[_uncited(), fix]))
    out = go(deps, budget={"model_calls": 4})
    assert out["terminal_state"] == "ready", out["reasons"]


# ── A locked record is not researched or assessed ──────────────────────

def test_a_locked_scenario_spends_nothing():
    events, caps = one_support()
    model = Model(assess=[assess()])
    deps, store, state = make_deps(events, caps, model)
    deps.locked = lambda topic, key: (f"scenario_assessments.{topic}.{key} is locked"
                                      if key == SCEN else None)
    out = go(deps)
    assert out["publication_status"] == "locked" and out["terminal_state"] is None
    assert out["run_id"] is None and not store.rows
    assert not state["research_calls"] and not model.payloads


def test_the_default_lock_reader_uses_the_house_lock_rule():
    assert wac.publication_locked(TOPIC, SCEN, [f"scenario_assessments.{TOPIC}"])
    assert not wac.publication_locked(TOPIC, SCEN, ["scenario_assessments.Other"])


# ── Freshness tells new code from new evidence ─────────────────────────

def test_a_code_change_alone_does_not_make_the_assessment_stale(monkeypatch):
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    out = go(deps)
    row = store.rows[out["run_id"]]
    inputs = row["config"]["recorded_inputs"]
    rows = copy.deepcopy(state["events"])
    assert wac.pack_hash_now(inputs, rows, deps.capture_text, SCEN) == row["evidence_hash"]
    # The pack rules change with a deploy: the evidence did not.
    monkeypatch.setattr(wac, "CONTEXT_CHARS", 50)
    assert wac.pack_hash_now({k: v for k, v in inputs.items() if k != "raw_inputs_hash"}, rows,
                             deps.capture_text, SCEN) != row["evidence_hash"]
    assert wac.pack_hash_now(inputs, rows, deps.capture_text, SCEN) == row["evidence_hash"]
    # The evidence changes: stale.
    rows[0]["subject"] = "a different processor"
    assert wac.pack_hash_now(inputs, rows, deps.capture_text, SCEN) != row["evidence_hash"]


# ── Capture: one budget per run, a deadline instead of a cancel ─────────

def _capture_controller(fetch_log, store, *, budget=None, clock=None):
    from app.services.wiley_source_capture import capture_for

    async def refuse(url, max_chars):
        fetch_log.append(url)
        return {"error": "HTTP 403 forbidden", "status": 403}

    async def capture(uris, cb, deadline=None):
        return await capture_for(uris, cb, store=store, deadline=deadline,
                                 fetchers={"direct_fetch": refuse, "firecrawl": refuse, "brightdata_fetch": refuse})
    events, caps = one_support()
    deps, _s, _st = make_deps(events, caps, Model(), clock=clock)
    deps.capture = capture
    return wac.Controller("quarterly", "Q4 2026", TOPIC, SCEN, deps=deps, budget=budget)


def test_a_route_that_refused_in_round_one_is_not_paid_for_again():
    from app.services.wiley_source_capture import MemoryCaptureStore
    fetched = []
    store = MemoryCaptureStore()
    c = _capture_controller(fetched, store)
    notes = []
    run(c._capture(["https://ex.com/gone"], notes))
    assert len(fetched) == 3 and c.budget.fetches == 3
    run(c._capture(["https://ex.com/gone"], notes))
    # Round two: every route already refused in this run, so none is tried
    # and nothing more is charged.
    assert len(fetched) == 3 and c.budget.fetches == 3
    assert c._cap_budget.used == 3


def test_capture_gets_a_deadline_and_keeps_what_it_captured():
    from app.services.wiley_source_capture import MemoryCaptureStore
    fetched, seen = [], []
    now = [0.0]
    store = MemoryCaptureStore()
    c = _capture_controller(fetched, store, budget={"runtime_s": 100}, clock=lambda: now[0])
    real = c.deps.capture

    async def spy(uris, cb, deadline=None):
        seen.append(deadline)
        return await real(uris, cb, deadline=deadline)
    c.deps.capture = spy
    now[0] = 95.0  # 5 s left: the deadline (5 - margin) has passed
    notes = []
    caps = run(c._capture(["https://ex.com/a"], notes))
    assert seen == [0.0]
    assert "https://ex.com/a" in caps and not fetched
    assert any("runtime deadline" in f for f in c.step_failures)


# ── The protocol's alternatives reach the writer and the verifier ──────

def test_protocol_alternatives_reach_both_agents():
    from tests.test_wiley_assessment_controller import protocol
    events, caps = one_support()
    p = protocol()
    p["alternatives"] = [{"explanation": "pilot announced for marketing, not adoption",
                          "would_show": "no follow-on order within six months"}]
    model = Model(assess=[assess()])
    deps, store, state = make_deps(events, caps, model, protocols={TOPIC: {SCEN: p}})
    go(deps)
    for agent, payload in model.payloads:
        assert payload["scenario"]["alternatives"][0]["explanation"].startswith("pilot announced"), agent


def test_discovery_is_planned_once():
    from tests.test_wiley_assessment_controller import protocol
    from app.services.wiley_evidence_search import protocol_conditions
    p = protocol()
    p["discovery"] = [{"text": "something new", "queries": ["quantum new"]}]
    lanes = wac.with_discovery(p, TOPIC)
    disc = [c for c in protocol_conditions(lanes) if c.get("intent") == "discovery"]
    assert len(disc) == 1


# ── Publication ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("state,label", [("missing", "Why not assessed"), ("stale", "Why out of date"),
                                         ("qualified", "Why qualified"), ("blocked", "Why blocked")])
def test_why_labels_read_as_words(state, label):
    lines = pub.argument_lines({"topic": "Quantum", "scenario": "S2", "state": state, "reasons": ["because"]})
    assert lines == [f"Quantum — S2 · {label}: because"]


def test_the_deck_prints_the_argument_and_the_check_reads_it():
    from tests.test_wiley_publication import _snapshot
    snap = _snapshot()
    files = pub.render_all(snap)
    want = [ln for e in snap["scenarios"] for ln in e["argument_lines"]]
    assert want and "pptx" in pub.ARGUMENT_FORMATS
    assert pub.read_argument_lines("pptx", files["pptx"], pub.argument_heads(snap)) == want
    assert pub.cross_format_problems(snap, files) == []


def test_a_dropped_deck_argument_line_blocks():
    from pptx import Presentation
    import io
    from tests.test_wiley_publication import _snapshot
    snap = _snapshot()
    files = pub.render_all(snap)
    first = next(ln for e in snap["scenarios"] for ln in e["argument_lines"])
    prs = Presentation(io.BytesIO(files["pptx"]))
    for slide in prs.slides:
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                for p in shape.text_frame.paragraphs:
                    for r in p.runs:
                        if r.text == first:
                            r.text = "dropped"
    buf = io.BytesIO()
    prs.save(buf)
    problems = pub.cross_format_problems(snap, {**files, "pptx": buf.getvalue()})
    assert any(p.startswith("pptx: the argument line") for p in problems), problems


def test_a_topic_name_with_a_dash_does_not_block_approval():
    from tests.test_wiley_publication import _snapshot
    snap = _snapshot()
    e = dict(snap["scenarios"][0])
    e["topic"] = "Quantum — Hardware"
    e["line"] = pub.register_line(e)
    e["argument_lines"] = pub.argument_lines(e)
    snap2 = {**snap, "scenarios": [e] + snap["scenarios"][1:]}
    md = "\n".join(f"- {ln}" for ln in pub.register_lines(snap2)).encode()
    assert pub.register_problems(snap2, "md", md) == []
    assert pub.argument_problems(snap2, "md", md) == []


def test_cli_exits_3_when_a_lock_stops_the_run_before_it_starts(monkeypatch):
    import sys
    from tests.test_wiley_assessment_controller import _cli
    cli = _cli()
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    deps.locked = lambda topic, key: "scenario_assessments is locked"
    real = cli.wac.assess_scenario

    async def with_fakes(*a, **k):
        return await real(*a, deps=deps, **k)
    monkeypatch.setattr(cli.wac, "assess_scenario", with_fakes)
    monkeypatch.setattr(sys, "argv", ["x", "--period", "Q4 2026", "--topic", TOPIC, "--scenario", SCEN])
    assert cli.main() == 3
    assert not store.rows and not state["research_calls"]


# ── Recorded real verifier responses (claude-opus-5, 19 Oct 2026) ───────

def _recorded():
    import json
    import os
    path = os.path.join(os.path.dirname(__file__), "fixtures", "wiley_verifier_recorded_1019.json")
    with open(path) as fh:
        return json.load(fh)


def _gate_recorded(case):
    rec = _recorded()[case]
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[rec["argument"]]))
    out = go(deps, budget={"repair_rounds": 0})
    pack = store.rows[out["run_id"]]["evidence_pack"]
    argument = wac.normalise_argument(rec["argument"])
    kept, dropped = wac.quote_gate(rec["parsed"]["findings"], argument, pack)
    return rec, kept, dropped


def test_recorded_verifier_catches_the_processor_read_as_quantum_advantage():
    rec, kept, dropped = _gate_recorded("ibm_processor_read_as_quantum_advantage")
    assert rec["verifier_model"] == "claude-opus-5" and not rec["error"]
    assert any(f["type"] == "misleading_inference" and f["statement_id"] == "what_changed.1" for f in kept), dropped


def test_recorded_verifier_catches_one_support_read_as_holding():
    rec, kept, dropped = _gate_recorded("one_support_read_as_holding")
    assert rec["verifier_model"] == "claude-opus-5" and not rec["error"]
    assert any(f["statement_id"] == "what_changed.2" and f["type"] in ("overclaim", "milestone_as_outcome")
               for f in kept), dropped
