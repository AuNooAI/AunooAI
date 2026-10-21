"""Second review of the Wiley repair, group A (19 Oct 2026): the assessment
controller and the publication snapshot.

Each test runs the real controller or publication code on fakes for the
database, the network and the models.
"""
import copy
import hashlib
import json

from app.services import wiley_assessment_controller as wac
from app.services import wiley_publication as pub
from tests.test_wiley_assessment_controller import (
    IBM_QUOTE, IBM_TEXT, SCEN, TOPIC, WINDOW, Model, assess, cap, event, go, ledger, make_deps, one_support)


def _pack(events, caps=None, **inputs):
    caps = caps or {}
    chosen = wac.select_events(events, SCEN, inputs.pop("run_ids", []))
    text = {}
    ins = {"scenario_name": SCEN, "window": WINDOW,
           "events": [wac._event_input(e, caps, lambda c: c.get("text"), text) for e in chosen], **inputs}
    return wac.build_evidence_pack(ins)


# ---------------------------------------------------------------------------
# Merge chains
# ---------------------------------------------------------------------------

def test_a_counter_link_two_merges_deep_reaches_the_chain_end():
    """A -> B -> C. A carries a judged counter link; B and C have none. The
    selection follows the chain to C, and C carries A's link."""
    a = event(1, "counters", decided_by="link judge", merged_into=2)
    b = event(2, merged_into=3)
    c = event(3)
    chosen = wac.select_events([a, b, c], SCEN, [])
    assert [int(e["id"]) for e in chosen] == [1, 2, 3]
    pack = _pack([a, b, c])
    assert [e["id"] for e in pack["evidence"]] == ["E3"]
    e3 = pack["evidence"][0]
    # A's ruling was on A's wording: on C it is a candidate for the judge,
    # which keeps the run from "ready" until ruled (review 4, 19 Oct 2026).
    assert e3["merged_from"] == [1, 2]
    assert e3["links"]["candidates"] == ["counters"] and e3["direction"] == "undecided"


def test_a_row_merged_into_a_missing_row_stays_with_a_limit():
    """wiley_pilot row 2249 is merged into 2360, which does not exist."""
    lost = event(2249, "counters", decided_by="link judge", merged_into=2360)
    pack = _pack([lost])
    assert [e["id"] for e in pack["evidence"]] == ["E2249"]
    assert pack["evidence"][0]["direction"] == "counters"
    assert any("E2249 is merged into row 2360" in x for x in pack["limits"])


# ---------------------------------------------------------------------------
# The strongest challenge must engage usable counter-evidence
# ---------------------------------------------------------------------------

def _support_and_counter():
    events, caps = one_support()
    text = "Paris, 3 October. Pasqal said its logical qubit plans slipped to 2031 after a failed test."
    quote = "Pasqal said its logical qubit plans slipped to 2031"
    uri = "https://ex.com/2"
    events.append(event(2, "counters", quote, uri, start=text.index(quote), actor="Pasqal",
                        decided_by="link judge"))
    caps[uri] = cap(uri, text, cid=2)
    return events, caps


def test_a_challenge_that_ignores_the_counter_event_is_withheld_as_a_whole():
    events, caps = _support_and_counter()
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}],
                 strongest_challenge=[{"text": "Costs remain high.", "kind": "fact", "evidence": ["E1"]},
                                      {"text": "Vendors may slip.", "kind": "fact", "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg, {"repairs": []}, {"repairs": []}]))
    out = go(deps)
    content = state["published"][(TOPIC, SCEN)]
    assert out["terminal_state"] == "qualified", out["reasons"]
    assert content["argument"]["strongest_challenge"] == []
    withheld = {w["statement_id"] for w in content["withheld_statements"]}
    assert {"strongest_challenge.1", "strongest_challenge.2"} <= withheld
    assert any(r.startswith("open missing_counter_evidence at strongest_challenge") for r in out["reasons"])


def test_a_repair_may_rewrite_a_statement_of_a_flagged_section():
    events, caps = _support_and_counter()
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}],
                 strongest_challenge=[{"text": "Costs remain high.", "kind": "fact", "evidence": ["E1"]}])
    fix = {"repairs": [{"statement_id": "strongest_challenge.1", "replacement": {
        "text": "Pasqal said its logical qubit plans slipped to 2031.", "kind": "fact", "evidence": ["E2"]}}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, fix]))
    go(deps)
    sc = state["published"][(TOPIC, SCEN)]["argument"]["strongest_challenge"]
    assert [s["evidence"] for s in sc] == [["E2"]]


# ---------------------------------------------------------------------------
# Ready only when every step succeeded and no link is undecided
# ---------------------------------------------------------------------------

def _clean_argument():
    return assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                 "evidence": ["E1"]}])


def _with_coverage(monkeypatch):
    import app.services.wiley_evidence_search as wes
    monkeypatch.setattr(wes, "scenario_coverage", lambda p, rows: {
        "status": "executed_with_limits", "conditions": 2, "conditions_searched": 2, "limits": [], "reasons": []})


def test_a_clean_run_is_ready_and_pins_the_searched_count(monkeypatch):
    _with_coverage(monkeypatch)
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[_clean_argument()]))
    out = go(deps)
    assert out["terminal_state"] == "ready", out["reasons"]
    pack = store.rows[out["run_id"]]["evidence_pack"]
    # scenario_coverage names it conditions_searched.
    assert pack["coverage"]["searched"] == 2


def test_an_undecided_link_keeps_the_run_from_ready(monkeypatch):
    _with_coverage(monkeypatch)
    events, caps = one_support()
    # A merged row's link nobody ruled on reaches E1 as a candidate.
    events.append(event(5, "counters", merged_into=1))
    deps, store, state = make_deps(events, caps, Model(assess=[_clean_argument()]))
    out = go(deps)
    assert out["terminal_state"] == "qualified"
    assert any("1 events carry links nobody ruled on (E1)" in r for r in out["reasons"]), out["reasons"]


def test_a_held_events_undecided_link_does_not_block_ready(monkeypatch):
    """The pack does not weigh a held event, so its unruled link is not a
    link the pack relies on."""
    _with_coverage(monkeypatch)
    events, caps = one_support()
    # A held row, and a merged row whose unruled link reaches it as a candidate.
    events += [event(6, "confirms", requires_review=True, decided_by="link judge"),
               event(7, "counters", merged_into=6)]
    deps, store, state = make_deps(events, caps, Model(assess=[_clean_argument()]))
    out = go(deps)
    pack = store.rows[out["run_id"]]["evidence_pack"]
    e6 = next(e for e in pack["evidence"] if e["id"] == "E6")
    assert e6["held"] and e6["links"]["candidates"]
    assert not any("nobody ruled on" in r for r in out["reasons"]), out["reasons"]
    assert out["terminal_state"] == "ready", out["reasons"]


def test_a_failed_link_judge_in_research_qualifies_the_run(monkeypatch):
    _with_coverage(monkeypatch)
    events, caps = one_support()

    async def research(topic, proto, budget, run_id):
        return {"run_id": run_id, "ledger_rows": ledger(run_id), "admitted_uris": [],
                "summary": {"link_judge": {"error": "Bedrock throttled"}}}
    deps, store, state = make_deps(events, caps, Model(assess=[_clean_argument()]), research=research)
    out = go(deps)
    assert out["terminal_state"] == "qualified"
    assert any("link judge failed on its new events: Bedrock throttled" in r for r in out["reasons"])


def test_a_failed_judge_after_re_extraction_qualifies_the_run(monkeypatch):
    _with_coverage(monkeypatch)
    events, caps = one_support()
    text = "Delft, 4 October. QuTech reported a new logical qubit result."
    uri = "https://ex.com/7"
    events.append(event(7, "confirms", uri=uri, grounding="summary_only", decided_by="link judge"))
    caps[uri] = cap(uri, text, cid=7)
    deps, store, state = make_deps(events, caps, Model(assess=[_clean_argument()]))
    deps.extract = lambda *a: {"events_persisted": 1, "event_ids": [7]}

    def judge(topic, ids):
        raise RuntimeError("judge down")
    deps.judge_links = judge
    out = go(deps)
    assert out["terminal_state"] == "qualified"
    assert any(r == "step failed: link judge failed: judge down" for r in out["reasons"]), out["reasons"]


def test_no_changed_rows_means_no_judge_run_and_side_calls_are_counted(monkeypatch):
    _with_coverage(monkeypatch)
    events, caps = one_support()
    # Every link already has a ruling, so nothing is owed to the judge.
    events[0]["scenario_relevance"][0]["decided_by"] = "link judge"
    uri = "https://ex.com/7"
    events.append(event(7, "confirms", uri=uri, grounding="summary_only", decided_by="link judge"))
    caps[uri] = cap(uri, "Delft, 4 October. QuTech reported a result.", cid=7)
    judged = []
    deps, store, state = make_deps(events, caps, Model(assess=[_clean_argument()]))
    deps.extract = lambda *a: {"events_persisted": 3, "event_ids": [], "batches": [{"status": "ok"}] * 2}
    deps.judge_links = lambda t, ids: judged.append(ids) or {}
    out = go(deps)
    assert judged == []
    assert out["costs"]["budget_used"]["side_model_calls"] == 2


def test_a_failed_supplemental_search_qualifies_and_does_not_block(monkeypatch):
    _with_coverage(monkeypatch)
    events, caps = one_support()
    calls = []

    async def research(topic, proto, budget, run_id):
        calls.append(run_id)
        if len(calls) > 1:
            raise RuntimeError("newsfirehose 502")
        return {"run_id": run_id, "ledger_rows": ledger(run_id), "admitted_uris": []}
    ask = {"findings": [{"type": "missing_counter_evidence", "statement_id": "what_changed.1",
                         "argument_quote": "IBM unveiled its Nighthawk processor",
                         "explanation": "no search for delays", "suggested_queries": ["logical qubit delay"]}]}
    deps, store, state = make_deps(events, caps, Model(assess=[_clean_argument()] * 3, verify=[ask, ask, ask]),
                                   research=research)
    out = go(deps)
    # The main run, then one supplemental try per repair round (two).
    assert len(calls) == 3
    assert out["terminal_state"] == "qualified", out["reasons"]
    assert any("supplemental search" in r and "newsfirehose 502" in r for r in out["reasons"])
    assert state["published"][(TOPIC, SCEN)]["argument"] is not None


# ---------------------------------------------------------------------------
# Part A's citability rule
# ---------------------------------------------------------------------------

def _one(**passage):
    events, caps = one_support()
    events[0]["retrieval"]["passages"][0].update(passage)
    return _pack(events, caps)["evidence"][0]


def test_a_passage_the_check_did_not_support_is_not_a_premise():
    e = _one(check="says_nothing")
    assert e["premise_ok"] is False and e["passages"][0]["valid"] is False
    assert "passage check" in e["passages"][0]["problem"]
    assert _one(check="unchecked")["premise_ok"] is False


def test_a_passage_checked_against_other_wording_is_not_a_premise():
    events, _ = one_support()
    from app.services.wiley_event_extraction import event_text_hash
    assert _one(check="supports", event_text_hash="0" * 16)["premise_ok"] is False
    assert _one(check="supports", event_text_hash=event_text_hash(events[0]))["premise_ok"] is True
    assert _one()["premise_ok"] is True
    # A passage nobody checked (no check key) does not ground, as in Part A.
    events, caps = one_support()
    del events[0]["retrieval"]["passages"][0]["check"]
    e = _pack(events, caps)["evidence"][0]
    assert e["premise_ok"] is False and "never checked" in e["passages"][0]["problem"]


def test_a_merged_rows_passage_is_checked_against_the_survivors_wording():
    """Survivor: IonQ revenue 10M, its own passage says_nothing. Merged row:
    12M, passage 'supports' under the 12M wording. The 12M passage must not
    ground the 10M statement; Part A's source_checked agrees."""
    from app.services.wiley_event_extraction import event_text_hash, source_checked
    text = "College Park, 5 October. IonQ reports quarterly revenue of 12 million USD, up from 10 million."
    q10 = "up from 10 million"
    q12 = "IonQ reports quarterly revenue of 12 million USD"
    uri = "https://ex.com/ionq"
    kw = dict(actor="IonQ", action="reports", subject="quarterly revenue")
    surv = event(1, "confirms", q10, uri, start=text.index(q10), **kw)
    surv.update(magnitude_value=10, magnitude_unit="million USD")
    merged = event(2, "confirms", q12, uri, start=text.index(q12), merged_into=1, decided_by="link judge", **kw)
    merged.update(magnitude_value=12, magnitude_unit="million USD")
    surv["retrieval"]["passages"][0].update(check="says_nothing", capture_id=9,
                                            event_text_hash=event_text_hash(surv))
    merged["retrieval"]["passages"][0].update(capture_id=9, event_text_hash=event_text_hash(merged))
    assert event_text_hash(surv) != event_text_hash(merged)
    caps = {uri: cap(uri, text, cid=9)}
    e = _pack([surv, merged], caps)["evidence"][0]
    assert e["id"] == "E1" and e["merged_from"] == [2]
    # Both quotes are found in the capture, and neither grounds the survivor.
    assert e["premise_ok"] is False
    p12 = next(p for p in e["passages"] if p["quote"] == q12)
    assert p12["valid"] is False and "other wording" in p12["problem"]
    # Part A's rule on the survivor with the merged passage attached.
    both = {**surv, "retrieval": {**surv["retrieval"],
                                  "passages": surv["retrieval"]["passages"] + merged["retrieval"]["passages"]}}
    assert source_checked(both) is False


def test_every_passage_is_read_before_the_cap():
    """Ten passages, only the last two found in the capture: both are kept
    and the eight dropped are counted."""
    events, caps = one_support()
    good = events[0]["retrieval"]["passages"][0]
    bad = [{"uri": good["uri"], "capture_id": 1, "quote": f"not in the text {i}"} for i in range(8)]
    events[0]["retrieval"]["passages"] = bad + [good, {**good, "quote": "Armonk, 2 October.", "start": 0,
                                                       "end": 18}]
    e = _pack(events, caps)["evidence"][0]
    assert sum(p["valid"] for p in e["passages"]) == 2 and e["premise_ok"]
    assert e["passages_dropped"] == 6


def test_the_models_never_see_an_invalid_passages_quote():
    e = _one(check="says_nothing")
    shown = wac._evidence_for_model({"evidence": [e]})[0]["passages"][0]
    assert "quote" not in shown and shown["valid"] is False


# ---------------------------------------------------------------------------
# Rejected links, wording
# ---------------------------------------------------------------------------

def test_a_fact_resting_on_a_rejected_link_is_flagged():
    events, caps = one_support()
    events[0]["scenario_relevance"] = [{"scenario": SCEN, "direction": "confirms", "rejected": True,
                                        "rejected_by": "hand (thirteenth review)"}]
    pack = _pack(events, caps)
    arg = wac.normalise_argument(assess(what_changed=[{"text": "IBM unveiled its processor.", "kind": "fact",
                                                       "evidence": ["E1"]}]))
    found = [f for f in wac.preflight(arg, pack) if f["type"] == "citation_mismatch"]
    assert found and "rejected (hand (thirteenth review))" in found[0]["explanation"]


def test_wording_uses_the_shared_list_with_the_reported_speech_guard():
    assert wac.wording_problems("The scenario is holding.", SCEN)
    assert not wac.wording_problems("IBM said its logical qubit roadmap is on track for 2027.", SCEN)
    assert not hasattr(wac, "_NO_COUNTER") and not hasattr(wac, "_VERDICT")


# ---------------------------------------------------------------------------
# Publication
# ---------------------------------------------------------------------------

def _view(state="qualified", argument=None, reasons=()):
    return pub.scenario_view({"terminal_state": state, "argument": argument, "reasons": list(reasons),
                              "assessment_version": "v", "evidence_hash": "h", "pack_built": True,
                              "coverage": {"status": "executed_with_limits"}, "counts": {}})


def test_key_text_names_the_reason_when_every_statement_was_withheld():
    v = _view(argument={sec: [] for sec in wac.SECTIONS},
              reasons=["open misleading_inference at what_changed.1: the passage reports a processor"])
    assert pub.key_text(v) == ("Reason: every statement was withheld pending open findings; open "
                               "misleading_inference at what_changed.1: the passage reports a processor")


def test_key_text_is_never_cut():
    long = ("IBM ran a 120-qubit logical memory experiment " + "with repeated rounds of error correction " * 6
            + "in simulation only, not on hardware.")
    v = _view(argument={"what_changed": [{"text": long, "evidence": ["E1"]}]})
    assert pub.key_text(v).endswith("in simulation only, not on hardware.")


def test_assessment_for_never_borrows_another_topics_scenario():
    rec = {"terminal_state": "ready", "scenario_name": "Regulatory Consolidation"}
    store = {"Topic A": {"Other": {"terminal_state": "ready"}}, "Topic B": {"Regulatory Consolidation": rec}}
    assert pub.assessment_for(store, "Topic A", "Regulatory Consolidation") is None
    assert pub.assessment_for(store, "topic b", "regulatory consolidation") is rec
    assert pub.assessment_for(store, "Display B", "Regulatory Consolidation", aliases=("Topic B",)) is rec


def test_roundtrip_gives_jsonb_key_order():
    # Checked on PostgreSQL 16 (wiley_pilot): SELECT '{"bb":1,"a":2,"ab":3,"c":4,"Z":5,"é":6}'::jsonb
    # gives {"Z": 5, "a": 2, "c": 4, "ab": 3, "bb": 1, "é": 6}.
    got = pub.roundtrip({"bb": 1, "a": 2, "ab": 3, "c": 4, "Z": 5, "é": 6, "n": [{"yy": 1, "x": 2}]})
    assert list(got) == ["Z", "a", "c", "n", "ab", "bb", "é"]
    assert list(got["n"][0]) == ["x", "yy"]


def test_a_snapshot_read_back_from_jsonb_renders_the_same_html():
    from tests.test_wiley_publication import _snapshot
    snap = _snapshot()
    # A JSONB read gives the same values; only key order could differ, and
    # roundtrip puts every key in that order before the hash.
    stored = pub.roundtrip(json.loads(json.dumps(snap, sort_keys=True)))
    assert json.dumps(stored) == json.dumps(snap)
    assert pub.render_format(stored, "html") == pub.render_format(snap, "html")


def test_every_document_format_prints_the_argument_and_the_check_reads_it_back():
    from tests.test_wiley_publication import _snapshot
    snap = _snapshot()
    s1 = next(e for e in snap["scenarios"] if e["scenario"] == "S1")
    s2 = next(e for e in snap["scenarios"] if e["scenario"] == "S2")
    assert "Quantum — S1 · Strongest challenge (statement; ev:3): Actor3 announced thing 3" in s1["argument_lines"]
    assert "Quantum — S2 · Why blocked: missing passages for 2 material premises" in s2["argument_lines"]
    files = pub.render_all(snap)
    assert pub.cross_format_problems(snap, files) == []
    for fmt in pub.ARGUMENT_FORMATS:
        assert pub.read_argument_lines(fmt, files[fmt], pub.argument_heads(snap)) == [ln for e in snap["scenarios"]
                                                            for ln in e["argument_lines"]], fmt
    md = files["md"].decode()
    cut = md.replace("- Quantum — S1 · Strongest challenge", "- dropped")
    problems = pub.cross_format_problems(snap, {**files, "md": cut.encode()})
    assert any(p.startswith("md: the argument line 'Quantum — S1 · Strongest challenge") for p in problems)


def test_the_freeze_writes_the_tallies_the_renderers_read():
    from tests.test_wiley_publication import _snapshot
    snap = _snapshot()
    t = snap["tallies"]
    assert t["headline"]["scenarios"] == 2 and t["emerging_fallback"] == ["Quantum: Logical qubits"]
