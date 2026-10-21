"""Review 6, group A (controller and publication), 19 Oct 2026.

Each test runs the real code path: the controller on the fakes its own
suite uses (no database, no network), and the publication snapshot and
renderers on the fixtures of test_wiley_publication.
"""
import copy
import json
import re
from io import BytesIO

import pytest

import app.services.wiley_publication as pub
from app.services import wiley_assessment_controller as wac
from app.services.forecast_bundle_html import explorer_events
from app.services.wiley_evidence_state import evidence_index_lines, evidence_state, scenario_row, scenario_rows
from tests import test_wiley_assessment_controller as tc
from tests import test_wiley_publication as tp


@pytest.fixture(autouse=True)
def _no_db(monkeypatch):
    def _boom(*a, **k):
        raise AssertionError("the database was touched")
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", _boom)


# ── Linked events whose source text nobody checked ──────────────────────

def _unchecked(eid, scenario, direction="confirms"):
    """A row as wiley_pilot holds them: retrieval NULL, so summary_only."""
    return {"id": eid, "topic": "Quantum", "actor": f"Rep{eid}", "action": "reported", "subject": f"item {eid}",
            "event_date": "2026-10-05", "source_urls": [f"https://ex.com/{eid}"], "retrieval": None,
            "scenario_relevance": [{"scenario": scenario, "direction": direction, "decided_by": "link judge"}]}


EVENTS_U = {"Quantum": [tp._event(1, "S1"), tp._event(2, "S1"), tp._event(3, "S2", "counters"),
                        _unchecked(41, "S2"), _unchecked(42, "S2", "counters"), _unchecked(43, "S2")]}


def test_scenario_row_keeps_unchecked_rows_apart_and_never_says_none_collected():
    v = tp._verdict("S2", 1)
    only_unchecked = {"Quantum": [_unchecked(41, "S2"), _unchecked(42, "S2", "counters")]}
    r = scenario_row("Quantum", v, only_unchecked["Quantum"], {})
    assert (r["n_support"], r["n_challenge"]) == (0, 0)
    assert [e["id"] for e in r["supporting_unchecked"]] == [41]
    assert [e["id"] for e in r["challenging_unchecked"]] == [42]
    assert r["short"] != "None collected" and "No supporting or challenging" not in r["text"]
    assert "reported, source text not checked" in r["text"]
    # Without unchecked rows the old words stand.
    assert evidence_state(0, 0, None)["short"] == "None collected"


def _snap_u(events=EVENTS_U):
    a = tp._assessments()
    items = tp._stamped_items(a)
    return pub.build_snapshot(
        cadence="quarterly", period_label="Q4 2026", items=items, payload=tp._payload(a, items), locked_keys=[],
        rows=scenario_rows(items, events, tp.COVERAGE), events_by_topic=events,
        explorer_events=explorer_events(events), coverage=tp.COVERAGE, assessments=a,
        eos_per_topic={"Quantum": []}, evidence_hash="ev-hash", frozen_at="2026-10-19T00:00:00+00:00")


def test_register_line_counts_unchecked_reports_and_parses_back():
    snap = _snap_u()
    s2 = next(e for e in snap["scenarios"] if e["scenario"] == "S2")
    assert "Reported, source text not checked: 2 supporting, 1 challenging." in s2["line"]
    parsed = pub.parse_line(s2["line"])
    assert parsed["unchecked"] == {"supporting": 2, "challenging": 1}
    assert parsed["state"] == "blocked" and parsed["key_text"].startswith("Reason:")
    # A scenario with none keeps the old line exactly.
    s1 = next(e for e in snap["scenarios"] if e["scenario"] == "S1")
    assert "source text not checked" not in s1["line"] and pub.parse_line(s1["line"])["unchecked"] == {
        "supporting": 0, "challenging": 0}
    row = pub.frozen_row(snap, "Quantum", "S2")
    assert (row["n_support_unchecked"], row["n_challenge_unchecked"]) == (2, 1)


def test_every_format_prints_the_unchecked_count_and_the_deck_lists_them():
    from pptx import Presentation
    snap = _snap_u()
    files = pub.render_all(snap)
    assert pub.cross_format_problems(snap, files) == []
    prs = Presentation(BytesIO(files["pptx"]))
    found = False
    for slide in prs.slides:
        body = "\n".join(sh.text_frame.text for sh in slide.shapes if getattr(sh, "has_text_frame", False))
        if "SUPPORTING LINKED EVENTS SINCE FORECAST (0)" in body and "S2" in body:
            found = True
            assert "None collected this cycle." not in body.split("SUPPORTING LINKED EVENTS")[1].split(
                "CHALLENGING")[0]
            assert "None source-checked; 2 reported, source text not checked" in body
            notes = slide.notes_slide.notes_text_frame.text
            assert "Linked supporting reports (source text not checked) (2):" in notes
            assert "Rep41 reported item 41" in notes and "Rep43 reported item 43" in notes
    assert found, "no S2 scenario slide"
    html = files["html"].decode()
    data = json.loads(re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)[1])
    t = next(x for x in data["trends"] if x["scenario"] == "S2")
    assert [e["id"] for e in t["supporting_unchecked"]] == ["E41", "E43"]
    assert all(e["checked"] is False for e in t["supporting_unchecked"])
    # The explorer labels them too.
    ev = {e["id"]: e for e in data["events"]}
    assert ev["E41"]["checked"] is False and ev["E1"]["checked"] is True


def test_theme_events_put_checked_rows_first_and_label_the_rest():
    from pptx import Presentation
    from pptx.util import Inches
    from app.services.forecast_pptx_export import _add_cross_cutting_themes_slide
    te = pub.theme_events_for(EVENTS_U)["Quantum"]
    assert [e["source_checked"] for e in te] == [True, True, True, False, False, False]
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    _add_cross_cutting_themes_slide(prs, [{"lead": "Quantum moves", "body": "Quantum hardware advanced."}],
                                    theme_events={"Quantum": te})
    notes = prs.slides[0].notes_slide.notes_text_frame.text
    assert "Rep41 reported item 41 (dated 2026-10-05) — https://ex.com/41 [reported, source text not checked]" in notes
    assert "Actor1 announced thing 1" in notes and "Actor1 announced thing 1 (dated 2026-10-01) [reported" not in notes


# ── Whole-locked prose that cites an id the new argument dropped ────────

def test_whole_locked_prose_citing_a_dropped_id_is_carried_and_named_not_refused():
    a = tp._assessments()
    items = tp._stamped_items(a, {"strategic_recommendations": [
        {"headline": "Keep the tooling plan", "evidence_ids": ["E400"]}]})
    items[0][0]["summary_locked_keys"] = ["strategic_recommendations"]
    payload = tp._payload(a, items)
    kw = dict(cadence="quarterly", period_label="Q4 2026", items=items, payload=payload, locked_keys=[],
              rows=scenario_rows(items, tp.EVENTS, tp.COVERAGE), events_by_topic=tp.EVENTS,
              explorer_events=explorer_events(tp.EVENTS), coverage=tp.COVERAGE, assessments=a)
    snap = pub.build_snapshot(**kw)
    assert any("strategic_recommendations (locked) cites evidence id E400" in x for x in snap["limits"])
    # Unlocked, the same text is still refused.
    items[0][0]["summary_locked_keys"] = []
    with pytest.raises(pub.PublicationError) as e:
        pub.build_snapshot(**kw)
    assert "strategic_recommendations cites evidence id E400" in str(e.value)


def test_whole_locked_bundle_prose_is_carried_too():
    a = tp._assessments()
    items = tp._stamped_items(a)
    payload = {**tp._payload(a, items), "expert_commentary": {"text": "x", "evidence_ids": ["E999"]}}
    kw = dict(cadence="quarterly", period_label="Q4 2026", items=items, payload=payload,
              rows=scenario_rows(items, tp.EVENTS, tp.COVERAGE), events_by_topic=tp.EVENTS,
              explorer_events=[], coverage=tp.COVERAGE, assessments=a)
    with pytest.raises(pub.PublicationError):
        pub.build_snapshot(**kw, locked_keys=[])
    snap = pub.build_snapshot(**kw, locked_keys=["expert_commentary"])
    assert any("bundle: expert_commentary (locked) cites evidence id E999" in x for x in snap["limits"])


# ── Passage quotes cut at 300 characters say so ─────────────────────────

def test_a_cut_passage_quote_carries_an_ellipsis():
    long_q = "IBM reported a logical qubit " + "x" * 290 + " in simulation only."
    e = {**tp._event(7, "S1"), "retrieval": {"grounding": "passage", "passages": [{"quote": long_q}]}}
    snap = {"scenarios": [{"evidence_ids": ["E7"]}], "events_by_topic": {"Quantum": [e]}}
    line = evidence_index_lines(snap)[0]
    quote = line.split("Passage: “")[1].rstrip("”")
    assert quote.endswith("…") and len(quote) == 301 and "in simulation only" not in quote
    short = {**e, "retrieval": {"passages": [{"quote": "short passage"}]}}
    assert evidence_index_lines({"scenarios": [{"evidence_ids": ["E7"]}],
                                 "events_by_topic": {"Quantum": [short]}})[0].endswith("Passage: “short passage”")


# ── Strategic Domains card labels inferences and ids ───────────────────

def test_domain_card_prints_kind_and_ids():
    from app.services.forecast_pptx_export import _domain_card_from_publication
    snap = {"scenarios": [{"topic": "Quantum", "scenario": "S1", "state": "ready", "argument": {
        "what_changed": [{"kind": "inference", "text": "Vendors are shifting roadmaps", "evidence_ids": ["E12"]},
                         {"kind": "fact", "text": "IBM set a target", "evidence_ids": ["E3", "E4"]}],
        "implications_for_wiley": [{"text": "Review tooling", "evidence_ids": []}]}}]}
    sub, signals, imp, label = _domain_card_from_publication(snap, "Quantum")
    assert signals == ["Inference (E12): Vendors are shifting roadmaps", "Fact (E3, E4): IBM set a target"]
    assert imp == "Statement (no evidence id): Review tooling" and label == "IMPLICATION FOR WILEY"


# ── The notes failure path logs instead of raising NameError ───────────

def test_scenario_slide_survives_a_notes_failure(monkeypatch, caplog):
    from pptx import Presentation
    from app.services import forecast_pptx_export as fx
    import app.services.wiley_evidence_state as wes
    monkeypatch.setattr(wes, "coverage_notes", lambda c: (_ for _ in ()).throw(UnicodeEncodeError(
        "utf-8", "x", 0, 1, "lone surrogate")))
    prs = Presentation()
    fx._add_scenario_slide(prs, tp._verdict("S1"), None, [], [], topic="Quantum")
    assert "scenario slide notes not written for S1" in caplog.text


# ── The customer HTML cannot be broken out of ──────────────────────────

def test_html_data_block_and_links_resist_scraped_text():
    hostile = {**tp._event(5, "S1"), "subject": "x</script><img src=x onerror=alert(1)>",
               "source_urls": ["javascript:alert(1)"]}
    events = {"Quantum": tp.EVENTS["Quantum"] + [tp._stamped(hostile)]}
    html = pub.render_format(_snap_u(events), "html").decode()
    block = re.search(r'<script type="application/json" id="data">(.*?)</script>', html, re.S)[1]
    assert "<" not in block
    data = json.loads(block)
    assert any("</script><img" in (e.get("subject") or "") for e in data["events"])
    assert "function safeUrl" in html and "srcLink(e,' ')" in html
    assert "esc(e.sources[0])" not in html


# ── Controller: Part A's usable set, retryable causes, crash after a supplemental search ──

def test_short_usable_capture_is_re_extracted():
    uri = "https://ex.com/9"
    text = tc.GOOGLE
    events = [tc.event(9, "confirms", None, uri, grounding="summary_only", actor="Google")]
    deps, store, state = tc.make_deps(events, {uri: tc.cap(uri, text, quality="short_usable", cid=9)},
                                      tc.Model(assess=[tc.assess()]))
    seen = []
    deps.extract = lambda *a: seen.append(a) or {"events_persisted": 0}
    tc.go(deps)
    assert seen, "a short_usable capture was not re-extracted"
    assert not hasattr(wac, "USABLE_QUALITIES") and not hasattr(wac, "FETCH_METHODS")
    assert not hasattr(wac, "_hand_fields")


def test_a_budget_block_is_not_retryable():
    events, caps = tc.one_support()
    arg = tc.assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                   "evidence": ["E1"]}])
    deps, store, state = tc.make_deps(events, caps, tc.Model(assess=[arg]))
    out = tc.go(deps, budget={"model_calls": 1})
    assert out["terminal_state"] == "blocked"
    rec = state["published"][(tc.TOPIC, tc.SCEN)]
    assert rec["retryable"] is False and rec["retry_causes"] == []


def test_an_outage_block_is_retryable_with_its_cause_even_beside_an_integrity_line():
    events, caps = tc.one_support()

    async def research(topic, proto, budget, run_id):
        rows = tc.ledger(run_id, lanes=("support", "discovery")) + tc.ledger(run_id, lanes=("challenge",),
                                                                              state="timeout")
        return {"run_id": run_id, "ledger_rows": rows}
    arg = tc.assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                   "evidence": ["E1"]}])
    deps, store, state = tc.make_deps(events, caps, tc.Model(assess=[arg]), research=research)
    out = tc.go(deps)
    rec = state["published"][(tc.TOPIC, tc.SCEN)]
    assert out["terminal_state"] == "blocked" and rec["retryable"] is True
    assert any("challenge lane was not run (provider failure)" in c for c in rec["retry_causes"])


def test_a_lane_cut_by_the_budget_is_not_retryable():
    events, caps = tc.one_support()

    async def research(topic, proto, budget, run_id):
        rows = tc.ledger(run_id, lanes=("support", "discovery")) + tc.ledger(run_id, lanes=("challenge",),
                                                                              state="budget_exhausted")
        return {"run_id": run_id, "ledger_rows": rows}
    deps, store, state = tc.make_deps(events, caps, tc.Model(assess=[tc.assess()]), research=research)
    out = tc.go(deps)
    rec = state["published"][(tc.TOPIC, tc.SCEN)]
    assert out["terminal_state"] == "blocked" and rec["retryable"] is False


def test_a_failed_model_call_makes_a_block_retryable():
    events, caps = tc.one_support()

    async def broken(agent, payload):
        raise ConnectionError("bedrock unreachable")
    deps, store, state = tc.make_deps(events, caps, broken)
    out = tc.go(deps)
    rec = state["published"][(tc.TOPIC, tc.SCEN)]
    assert out["terminal_state"] == "blocked" and rec["retryable"] is True
    assert any("bedrock unreachable" in c for c in rec["retry_causes"])


def test_a_crash_after_a_supplemental_search_keeps_the_recorded_argument():
    events, caps = tc.one_support()
    n = {"events": 0}
    arg1 = tc.assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                    "evidence": ["E1"]}])
    missing = {"findings": [{"type": "missing_counter_evidence", "statement_id": "strongest_challenge.1",
                             "argument_quote": "The pinned evidence holds no counter-evidence",
                             "explanation": "Delays were not searched for.", "suggested_queries": ["q delayed"]}]}
    deps, store, state = tc.make_deps(events, caps, tc.Model(assess=[arg1], verify=[missing]))

    # The events read fails only after run1's progress was recorded, i.e.
    # in the pass after the supplemental search, before run2 is written.
    orig_progress = store.record_progress

    def progress(rid, fields):
        n["recorded"] = True
        return orig_progress(rid, fields)
    store.record_progress = progress

    def events_then_crash(topic):
        if n.get("recorded"):
            raise RuntimeError("database went away")
        return copy.deepcopy(events)
    deps.events = events_then_crash
    out = tc.go(deps)
    assert list(store.rows) == ["run1"]
    row = store.rows["run1"]
    assert row["finished_at"] and row["argument"] and row["argument"]["what_changed"]
    assert row["verification"]["findings"], "the recorded findings were wiped"
    assert row["rounds"]["rounds"], "the recorded rounds were wiped"
    assert any("the controller failed: RuntimeError" in r for r in out["reasons"])
