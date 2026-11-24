"""The Wiley assessment controller (M2, Part B).

Pass/fail cases from the M2 spec:
  - 1 support + 0 counters cannot yield "holding" or any verdict word;
    11 vs 2 must produce reasoning text citing evidence.
  - A decisive counter event survives merge and the pack, and appears in
    the strongest challenge.
  - A summary-only event cannot be a cited factual premise.
  - The verifier flags "IBM's processor shows quantum advantage has arrived"
    when the passage only reports a processor.
  - A missing-evidence finding triggers a supplemental run with a new run id
    and a new evidence hash.
  - Budget exhaustion ends qualified or blocked with exact reasons; no
    infinite loop; no human prompt.
  - Replay with no network reproduces the evidence hash and counts.
  - Quotes not found verbatim are rejected (passages and verifier findings).

Everything runs on fakes: no database, no network, no model calls.
"""
from app.services import wiley_assessment_controller as wac_mod
import asyncio
import builtins
import copy
import hashlib
import json
import importlib.util
import os
import sys
import time

import pytest

from app.services import wiley_assessment_controller as wac

TOPIC = "Quantum Advantage"
SCEN = "Logical Qubit Transition Reshapes Roadmaps"
WINDOW = {"start": "2026-09-21", "as_of": "2026-10-17"}


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def no_human(monkeypatch):
    """Nothing in the controller may ask a person anything."""
    def refuse(*a, **k):
        raise AssertionError("the controller asked for human input")
    monkeypatch.setattr(builtins, "input", refuse)


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

def protocol():
    return {"scenario_key": "logical-qubit", "scenario_name": SCEN, "version": 3, "protocol_id": 41,
            "claim": "Logical qubits replace physical-qubit counts as the roadmap metric",
            "population": "quantum hardware vendors", "window": dict(WINDOW),
            "components": [{"id": "c1", "claim": "Vendors set roadmap targets in logical qubits"}],
            "conditions": [
                {"id": "c1.s1", "component_id": "c1", "intent": "support", "text": "a vendor states a logical-qubit target",
                 "queries": ["logical qubit roadmap", "logical qubits target", "error-corrected qubits roadmap"]},
                {"id": "c1.x1", "component_id": "c1", "intent": "challenge",
                 "text": "a vendor keeps physical-qubit counts", "queries": ["physical qubit count record",
                                                                            "qubit count roadmap", "1000 qubits"]}],
            "check_result": {"verdict": "pass"}}


class FakeRunStore:
    def __init__(self):
        self.rows, self.n = {}, 0

    def insert_run(self, row):
        self.n += 1
        rid = f"run{self.n}"
        self.rows[rid] = {**copy.deepcopy(row), "id": rid, "terminal_state": None, "finished_at": None,
                          "argument": None, "verification": None, "rounds": None, "reasons": None, "costs": None}
        return rid

    def record_progress(self, rid, fields):
        assert self.rows[rid]["finished_at"] is None
        self.rows[rid].update({"argument": copy.deepcopy(fields["argument"]),
                               "verification": copy.deepcopy(fields["verification"]),
                               "rounds": {"rounds": fields["rounds"], "calls": copy.deepcopy(fields["calls"]),
                                          "runtime_stops": copy.deepcopy(fields.get("runtime_stops") or [])}})

    def finish_run(self, rid, fields):
        # Append-only: a closed row is never written again.
        assert self.rows[rid]["finished_at"] is None, f"{rid} written after it was closed"
        self.rows[rid].update(copy.deepcopy(fields))
        self.rows[rid]["finished_at"] = "now"

    def get_run(self, rid):
        return copy.deepcopy(self.rows.get(rid))


def ledger(run_id, lanes=("support", "challenge", "discovery"), state="succeeded"):
    cid = {"support": "c1.s1", "challenge": "c1.x1", "discovery": "c1.d1"}
    return [{"id": i, "intent": lane, "provider": prov, "state": state, "submitted_query": f"{lane} q",
             "condition_id": cid[lane], "protocol_version": 3, "round": 1, "results_n": 3, "admitted_n": 1,
             "error": None, "details": {"run_id": run_id}}
            for i, (lane, prov) in enumerate([(l, p) for l in lanes for p in ("stored_ann", "newsfirehose")])]


def event(eid, direction=None, quote=None, uri=None, *, grounding=None, merged_into=None, scen=SCEN,
          requires_review=False, start=None, run_id=None, actor="IBM", action="unveiled", subject="a processor",
          decided_by=None):
    uri = uri or f"https://ex.com/{eid}"
    links = [{"scenario": scen, "direction": direction, **({"decided_by": decided_by} if decided_by else {})}] \
        if direction else []
    ret = {"run_id": run_id}
    if quote:
        # Part A stamps each passage with its check; only "supports" grounds.
        ret["passages"] = [{"uri": uri, "capture_id": eid, "quote": quote, "start": start,
                            "end": (start + len(quote)) if start is not None else None, "check": "supports"}]
        ret["grounding"] = "passage"
    if grounding:
        ret["grounding"] = grounding
    row = {"id": eid, "topic": TOPIC, "actor": actor, "action": action, "subject": subject,
           "event_date": "2026-10-01", "date_basis": "stated", "event_state": "announced",
           "source_urls": [uri], "scenario_relevance": links, "retrieval": ret,
           "requires_review": requires_review, "merged_into": merged_into, "include_in_deck": True}
    # Part A's ground_event stamps each passage with the wording it checked.
    from app.services.wiley_event_extraction import event_text_hash
    for p in ret.get("passages") or []:
        p["event_text_hash"] = event_text_hash(row)
    return row


class Model:
    """Scripted replies per agent; a reply may be a function of the payload."""

    def __init__(self, assess=(), verify=()):
        self.q = {wac.ASSESSMENT_AGENT: list(assess), wac.VERIFIER_AGENT: list(verify)}
        self.payloads = []

    async def __call__(self, agent, payload):
        self.payloads.append((agent, payload))
        q = self.q[agent]
        reply = q.pop(0) if q else ({"findings": []} if agent == wac.VERIFIER_AGENT else None)
        if callable(reply):
            reply = reply(payload)
        return {"parsed": reply, "raw": None if reply is None else str(reply), "model": "fake",
                "prompt_version": "1.0.0", "prompt_sha256": "x", "error": None}


def make_deps(events, captures, model, *, research=None, protocols=None, clock=None):
    store = FakeRunStore()
    state = {"events": events, "research_calls": [], "published": {}}

    async def default_research(topic, proto, budget, run_id):
        state["research_calls"].append((run_id, proto, budget))
        return {"run_id": run_id, "ledger_rows": ledger(run_id), "admitted_uris": [], "by_state": {"succeeded": 6}}

    def capture(uris, budget):
        return {u: captures[u] for u in uris if u in captures}

    def write_publication(topic, key, content):
        state["published"][(topic, key)] = copy.deepcopy(content)

    def judge_links(topic, ids):
        # Stands in for the link judge: it keeps every active link and
        # candidate on the rows it is sent, as a ruling on record.
        state.setdefault("judged", []).append(list(ids))
        for e in state["events"]:
            if e["id"] in ids:
                e["scenario_relevance"] = [
                    {k: v for k, v in x.items() if k != "candidate"} | {"decided_by": "link judge"}
                    if not x.get("rejected") else x for x in e.get("scenario_relevance") or []]
        return {"judged": len(ids), "links_kept": len(ids)}

    def capture_text(c):
        # By id, as the real reader does: recorded captures carry no text.
        return c.get("text") or next((x["text"] for x in captures.values()
                                      if c.get("id") is not None and x.get("id") == c.get("id")), None)

    deps = wac.Deps(
        store=store, protocols=lambda: protocols if protocols is not None else {TOPIC: {SCEN: protocol()}},
        build_protocol=lambda t: None, research=research or default_research,
        events=lambda t: copy.deepcopy(state["events"]), capture=capture,
        capture_text=capture_text, extract=lambda *a: {"events_persisted": 0},
        judge_links=judge_links, call_model=model, write_publication=write_publication,
        usage=lambda a, b: {"rows": []}, revision=lambda: {"revision": "abc", "dirty": True},
        prompt_info=lambda a: {"version": "1.0.0"}, clock=clock or (lambda: 0.0))
    return deps, store, state


def _room(b):
    """Fetches a capture call may still make: an int, or a CaptureBudget's
    allowance less its spend."""
    return b if isinstance(b, int) else b.fetches - b.used


def cap(uri, text, quality="usable", cid=None):
    return {"id": cid, "uri": uri, "text": text, "quality": quality, "method": "stored_raw",
            "text_hash": hashlib.sha256(text.encode()).hexdigest(), "chars": len(text)}


IBM_TEXT = ("Armonk, 2 October. IBM unveiled its Nighthawk processor with 120 qubits on Thursday. "
            "The company said its roadmap still targets fault tolerance by 2029.")
IBM_QUOTE = "IBM unveiled its Nighthawk processor with 120 qubits"


def one_support():
    uri = "https://ex.com/1"
    return [event(1, "confirms", IBM_QUOTE, uri, start=IBM_TEXT.index(IBM_QUOTE))], {uri: cap(uri, IBM_TEXT, cid=1)}


def assess(**sections):
    base = {"what_changed": [], "strongest_challenge": [{"text": "The pinned evidence holds no counter-evidence; "
                                                                 "coverage limits could hide some.",
                                                         "kind": "inference", "evidence": []}],
            "alternative_explanations": [], "uncertainty": [], "implications_for_wiley": [], "actions": [],
            "decision_triggers": []}
    base.update(sections)
    return base


def pub_text(content):
    arg = content.get("argument") or {}
    return " ".join(s["text"] for sec in wac.SECTIONS for s in arg.get(sec) or [])


def go(deps, budget=None):
    return run(wac.assess_scenario("quarterly", "Q4 2026", TOPIC, SCEN, deps=deps, budget=budget))


# ---------------------------------------------------------------------------
# 1 support + 0 counters; 11 vs 2
# ---------------------------------------------------------------------------

def test_one_support_cannot_yield_holding_even_if_the_writer_insists():
    events, caps = one_support()
    holding = assess(what_changed=[
        {"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact", "evidence": ["E1"]},
        {"text": "With this support the scenario is holding.", "kind": "inference", "evidence": ["E1"]}])
    # The repair round keeps the verdict both times.
    keep = {"repairs": [{"statement_id": "what_changed.2",
                         "replacement": {"text": "So the scenario is holding.", "kind": "inference"}}]}
    model = Model(assess=[holding, keep, keep])
    deps, store, state = make_deps(events, caps, model)
    out = go(deps)
    pub = state["published"][(TOPIC, SCEN)]
    assert out["terminal_state"] == "qualified"
    assert "holding" not in pub_text(pub).lower()
    assert any("holding" in w["text"] for w in pub["withheld_statements"])
    assert any("verdict" in r for r in out["reasons"])
    assert out["rounds_used"] == 2


def test_one_support_repaired_verdict_reaches_ready():
    events, caps = one_support()
    holding = assess(what_changed=[
        {"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact", "evidence": ["E1"]},
        {"text": "The scenario is holding.", "kind": "inference", "evidence": ["E1"]}])
    fix = {"repairs": [{"statement_id": "what_changed.2", "replacement": {
        "text": "One processor launch is a single data point about IBM's hardware, not about how vendors set "
                "roadmap targets.", "kind": "inference", "evidence": ["E1"]}}]}
    deps, store, state = make_deps(events, caps, Model(assess=[holding, fix]))
    out = go(deps)
    assert out["terminal_state"] == "ready", out["reasons"]
    assert "holding" not in pub_text(state["published"][(TOPIC, SCEN)]).lower()


def test_eleven_versus_two_needs_reasoning_that_cites_evidence():
    text = "Vendor {n} announced a logical-qubit roadmap target for 2028."
    events, caps = [], {}
    for n in range(1, 14):
        uri = f"https://ex.com/{n}"
        q = text.format(n=n)
        caps[uri] = cap(uri, "Lead. " + q + " More text.", cid=n)
        events.append(event(n, "confirms" if n <= 11 else "counters", q, uri, actor=f"Vendor {n}"))
    vote = assess(what_changed=[{"text": "Eleven supporting events outnumber two challenging ones, so the "
                                         "scenario is holding.", "kind": "fact", "evidence": []}],
                  strongest_challenge=[])
    reasoned = {"repairs": [
        {"statement_id": "what_changed.1", "replacement": {
            "text": "Vendor 3 announced a logical-qubit roadmap target for 2028.", "kind": "fact",
            "evidence": ["E3"]}},
        {"statement_id": None, "section": "strongest_challenge", "replacement": {
            "text": "Vendor 12 also announced a 2028 target, but the link judge read it as counter-evidence, so "
                    "the targets may not mean what the scenario assumes.", "kind": "inference",
            "evidence": ["E12"]}}]}
    model = Model(assess=[vote, reasoned])
    deps, store, state = make_deps(events, caps, model)
    out = go(deps)
    first = store.rows[out["run_id"]]["rounds"]["rounds"][0]["findings"]
    # The vote by count is the verifier's to judge; code catches the verdict
    # word and the uncited fact.
    assert any(f["type"] == "overclaim" and "holding" in f["explanation"] for f in first)
    assert any(f["type"] == "unsupported_premise" and f["statement_id"] == "what_changed.1" for f in first)
    assert any(f["type"] == "missing_counter_evidence" for f in first)
    pub = state["published"][(TOPIC, SCEN)]
    assert out["terminal_state"] == "ready", out["reasons"]
    assert pub["argument"]["what_changed"][0]["evidence"] == ["E3"]
    assert "E12" in pub["evidence_ids_cited"]
    # Counts reach the model as description, not as the decision.
    assert out["counts"]["confirms"] == 11 and out["counts"]["counters"] == 2


# ---------------------------------------------------------------------------
# A decisive counter survives merge and reaches the strongest challenge
# ---------------------------------------------------------------------------

def test_decisive_counter_survives_merge_and_reaches_strongest_challenge():
    uri5, uri6 = "https://ex.com/5", "https://ex.com/6"
    t5 = "Quantinuum said it will keep reporting physical qubit counts and dropped its logical-qubit target."
    t6 = "Quantinuum updated its roadmap on 3 October."
    # The link judge ruled the counter link on row 5 before the merge. The
    # DB merge (inherit_links) then put it on the survivor as a candidate,
    # which the run's link judge rules on against the survivor's wording.
    events = [event(5, "counters", t5, uri5, merged_into=6, actor="Quantinuum", decided_by="link judge: kimi"),
              event(6, None, t6, uri6, actor="Quantinuum")]
    events[1]["scenario_relevance"] = [{"scenario": SCEN, "direction": "counters", "candidate": True,
                                        "inherited_from": 5}]
    caps = {uri5: cap(uri5, t5, cid=5), uri6: cap(uri6, t6, cid=6)}
    first = assess(strongest_challenge=[{"text": "No vendor has pushed back.", "kind": "inference", "evidence": []}])
    fix = {"repairs": [{"statement_id": "strongest_challenge.1", "replacement": {
        "text": "Quantinuum dropped its logical-qubit target and kept physical qubit counts.", "kind": "fact",
        "evidence": ["E6"]}}]}
    deps, store, state = make_deps(events, caps, Model(assess=[first, fix]))
    out = go(deps)
    pack = store.rows[out["run_id"]]["evidence_pack"]
    e6 = next(e for e in pack["evidence"] if e["id"] == "E6")
    assert e6["direction"] == "counters" and e6["merged_from"] == [5]
    assert any(p["quote"] == t5 and p["valid"] for p in e6["passages"])
    pub = state["published"][(TOPIC, SCEN)]
    assert pub["argument"]["strongest_challenge"][0]["evidence"] == ["E6"]


# ---------------------------------------------------------------------------
# Summary-only evidence
# ---------------------------------------------------------------------------

def test_summary_only_event_cannot_be_a_cited_premise():
    events, caps = one_support()
    events.append(event(3, "confirms", None, "https://ex.com/3", grounding="summary_only", actor="Google"))
    arg = assess(what_changed=[{"text": "Google set a logical-qubit target.", "kind": "fact", "evidence": ["E3"]}])
    same = {"repairs": [{"statement_id": "what_changed.1", "replacement": {
        "text": "Google set a logical-qubit target.", "kind": "fact", "evidence": ["E3"]}}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, same, same]))
    out = go(deps)
    pack = store.rows[out["run_id"]]["evidence_pack"]
    e3 = next(e for e in pack["evidence"] if e["id"] == "E3")
    assert e3["grounding"] == "summary_only" and e3["premise_ok"] is False
    assert out["terminal_state"] == "blocked"
    assert any("summary only" in r for r in out["reasons"])
    assert state["published"][(TOPIC, SCEN)]["argument"] is None


def test_summary_only_premise_relabelled_as_inference_is_allowed():
    events, caps = one_support()
    events.append(event(3, "confirms", None, "https://ex.com/3", grounding="summary_only"))
    arg = assess(what_changed=[
        {"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact", "evidence": ["E1"]},
        {"text": "Google set a logical-qubit target.", "kind": "fact", "evidence": ["E3"]}])
    # An inference may name the weak event only beside grounded evidence.
    fix = {"repairs": [{"statement_id": "what_changed.2", "replacement": {
        "text": "Next to IBM's launch, a summary-only report suggests Google may have set a target; no original "
                "text backs it.", "kind": "inference", "evidence": ["E1", "E3"]}}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, fix]))
    out = go(deps)
    assert out["terminal_state"] == "ready", out["reasons"]
    pub = state["published"][(TOPIC, SCEN)]
    assert pub["evidence_ids_cited"] == ["E1"] and pub["weak_evidence_ids"] == ["E3"]
    st = pub["argument"]["what_changed"][1]
    assert st["evidence"] == ["E1"] and st["weak_evidence"] == ["E3"]
    # The bundle readers see E1 as the only source.
    pubmod = pytest.importorskip("app.services.wiley_publication")
    assert pubmod.evidence_ids(pubmod.normalise_argument(pub["argument"])) == ["E1"]


# ---------------------------------------------------------------------------
# The verifier and the quote gate
# ---------------------------------------------------------------------------

IBM_CLAIM = "IBM's processor shows quantum advantage has arrived."


def test_verifier_flags_processor_read_as_quantum_advantage():
    """Plumbing only: the finding here is scripted, so this proves the quote
    gate keeps it and the run withholds the statement. That the real
    verifier prompt produces the finding is shown by the recorded response
    in tests/test_wiley_controller_review3_1019.py."""
    events, caps = one_support()
    arg = assess(what_changed=[{"text": IBM_CLAIM, "kind": "fact", "evidence": ["E1"]}])
    flag = {"findings": [
        {"type": "misleading_inference", "statement_id": "what_changed.1",
         "argument_quote": "IBM's processor shows quantum advantage has arrived", "evidence_id": "E1",
         "passage_quote": "IBM unveiled its Nighthawk processor",
         "explanation": "The passage reports a processor, not quantum advantage."},
        # Invented passage text: discarded.
        {"type": "overclaim", "statement_id": "what_changed.1", "argument_quote": "quantum advantage has arrived",
         "evidence_id": "E1", "passage_quote": "IBM achieved quantum advantage", "explanation": "x"},
        # Invented argument text: discarded.
        {"type": "overclaim", "statement_id": "what_changed.1", "argument_quote": "IBM has won the race",
         "evidence_id": "E1", "passage_quote": "IBM unveiled", "explanation": "x"}]}
    fix = {"repairs": [{"statement_id": "what_changed.1", "replacement": {
        "text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact", "evidence": ["E1"]}}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, fix], verify=[flag, {"findings": []}]))
    out = go(deps)
    rounds = store.rows[out["run_id"]]["rounds"]["rounds"]
    kept = rounds[0]["findings"]
    assert [f["type"] for f in kept if f["source"] == "verifier"] == ["misleading_inference"]
    assert len(rounds[0]["discarded"]) == 2
    assert {d["dropped"] for d in rounds[0]["discarded"]} == {
        "passage quote not found verbatim in a pinned passage", "argument quote not found verbatim"}
    assert out["terminal_state"] == "ready", out["reasons"]
    assert "quantum advantage" not in pub_text(state["published"][(TOPIC, SCEN)]).lower()


def test_verifier_sees_every_pinned_passage_not_only_cited_ones():
    events, caps = one_support()
    uri = "https://ex.com/2"
    t = "Rigetti kept its physical qubit roadmap."
    events.append(event(2, "counters", t, uri, actor="Rigetti"))
    caps[uri] = cap(uri, t, cid=2)
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}],
                 strongest_challenge=[{"text": "Rigetti kept its physical qubit roadmap.", "kind": "fact",
                                       "evidence": ["E2"]}])
    model = Model(assess=[arg])
    deps, store, state = make_deps(events, caps, model)
    go(deps)
    verify_payload = next(p for a, p in model.payloads if a == wac.VERIFIER_AGENT)
    ids = {e["id"] for e in verify_payload["evidence"]}
    assert ids == {"E1", "E2"}
    assert all(p["quote"] for e in verify_payload["evidence"] for p in e["passages"])


def test_passage_quotes_must_be_exact_substrings_of_the_capture():
    uri = "https://ex.com/1"
    text = IBM_TEXT
    good = event(1, "confirms", IBM_QUOTE, uri, start=0)  # wrong offsets, quote present: found by search
    bad = event(2, "confirms", "IBM unveiled  its Nighthawk processor", "https://ex.com/2")  # extra space
    para = event(3, "confirms", "IBM launched a 120-qubit chip", "https://ex.com/3")  # paraphrase
    caps = {uri: cap(uri, text, cid=1), "https://ex.com/2": cap("https://ex.com/2", text, cid=2),
            "https://ex.com/3": cap("https://ex.com/3", text, cid=3)}
    tc = {}
    inputs = {"scenario_name": SCEN, "window": WINDOW,
              "events": [wac._event_input(e, caps, lambda c: c.get("text"), tc) for e in (good, bad, para)]}
    pack = wac.build_evidence_pack(inputs)
    by = {e["id"]: e for e in pack["evidence"]}
    assert by["E1"]["premise_ok"] and by["E1"]["passages"][0]["valid"]
    for eid in ("E2", "E3"):
        assert not by[eid]["premise_ok"]
        assert by[eid]["held"] == "no passage found exactly in a capture (machine hold)"
        assert by[eid]["passages"][0]["problem"] == "quote not found exactly in capture"
    assert pack["counts"]["held"] == 2


# ---------------------------------------------------------------------------
# Supplemental research
# ---------------------------------------------------------------------------

def test_missing_evidence_triggers_supplemental_run_with_new_ids_and_hash():
    events, caps = one_support()
    t9 = "Pasqal said logical-qubit targets slipped to 2031."
    uri9 = "https://ex.com/9"
    caps[uri9] = cap(uri9, t9, cid=9)
    calls = []

    async def research(topic, proto, budget, run_id):
        calls.append((run_id, proto))
        if len(calls) == 2:  # the supplemental search finds a counter event
            events.append(event(9, "counters", t9, uri9, run_id=run_id, actor="Pasqal"))
        return {"run_id": run_id, "ledger_rows": ledger(run_id) if len(calls) == 1 else
                ledger(run_id, lanes=("challenge",)), "admitted_uris": [uri9] if len(calls) == 2 else []}

    arg1 = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                 "evidence": ["E1"]}])
    missing = {"findings": [{"type": "missing_counter_evidence", "statement_id": "strongest_challenge.1",
                             "argument_quote": "The pinned evidence holds no counter-evidence",
                             "explanation": "Delays to logical-qubit targets were not searched for.",
                             "suggested_queries": ["logical qubit target delayed", "logical qubit roadmap slip"]}]}
    arg2 = assess(what_changed=arg1["what_changed"],
                  strongest_challenge=[{"text": "Pasqal said logical-qubit targets slipped to 2031.",
                                        "kind": "fact", "evidence": ["E9"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg1, arg2], verify=[missing, {"findings": []}]),
                                   research=research)
    out = go(deps)
    assert len(calls) == 2 and calls[0][0] != calls[1][0]
    sup = calls[1][1]
    assert [c["queries"] for c in sup["conditions"]] == [["logical qubit target delayed", "logical qubit roadmap slip"]]
    assert all(c["intent"] == "challenge" for c in sup["conditions"])
    first, second = store.rows["run1"], store.rows["run2"]
    assert first["terminal_state"] == wac.SUPERSEDED and "run2" in first["reasons"][0]
    assert second["config"]["supersedes"] == "run1"
    assert first["evidence_hash"] != second["evidence_hash"]
    assert out["run_id"] == "run2" and out["terminal_state"] == "ready", out["reasons"]
    assert state["published"][(TOPIC, SCEN)]["assessment_version"] == "run2"
    assert out["research_run_ids"] == [calls[0][0], calls[1][0]]


def test_research_request_with_no_rounds_left_is_an_open_reason_not_a_loop():
    events, caps = one_support()
    n = []

    async def research(topic, proto, budget, run_id):
        n.append(run_id)
        return {"run_id": run_id, "ledger_rows": ledger(run_id)}

    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    missing = {"findings": [{"type": "missing_counter_evidence", "statement_id": "strongest_challenge.1",
                             "argument_quote": "The pinned evidence holds no counter-evidence",
                             "explanation": "not searched", "suggested_queries": ["q1"]}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg], verify=[missing] * 5), research=research)
    out = go(deps, budget={"repair_rounds": 0})
    assert len(n) == 1
    assert out["terminal_state"] == "qualified"
    assert any("queries not run: q1" in r for r in out["reasons"])


# ---------------------------------------------------------------------------
# Budgets and integrity
# ---------------------------------------------------------------------------

def test_model_call_budget_exhaustion_ends_qualified_with_exact_reason():
    events, caps = one_support()
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]},
                               {"text": "The scenario is on track.", "kind": "inference", "evidence": []}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg] * 5))
    out = go(deps, budget={"model_calls": 2})
    assert out["terminal_state"] == "qualified"
    assert "stopped: repair not run: model call budget of 2 spent" in out["reasons"]
    assert store.rows[out["run_id"]]["costs"]["budget_used"]["model_calls"] == 2


def test_no_budget_for_the_verifier_blocks():
    events, caps = one_support()
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg]))
    out = go(deps, budget={"model_calls": 1})
    assert out["terminal_state"] == "blocked"
    assert any("not checked by the verifier" in r for r in out["reasons"])
    assert "stopped: verifier not run: model call budget of 1 spent" in out["reasons"]


def test_runtime_budget_stops_the_loop():
    events, caps = one_support()
    t = {"now": 0.0}

    def clock():
        t["now"] += 1000.0
        return t["now"]
    arg = assess(what_changed=[{"text": "This scenario is on track.", "kind": "inference", "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg] * 9, verify=[{"findings": []}] * 9), clock=clock)
    out = go(deps, budget={"runtime_s": 2500})
    assert out["terminal_state"] in ("qualified", "blocked")
    assert any("runtime budget of 2500 s spent" in r for r in out["reasons"])


def test_writer_that_returns_nothing_blocks_without_retrying_forever():
    events, caps = one_support()
    model = Model(assess=[None])
    deps, store, state = make_deps(events, caps, model)
    out = go(deps)
    assert out["terminal_state"] == "blocked"
    assert "no argument: the assessment agent returned nothing usable" in out["reasons"]
    assert len(model.payloads) == 1


def test_provider_outage_that_leaves_a_lane_unrun_blocks():
    events, caps = one_support()

    async def research(topic, proto, budget, run_id):
        rows = ledger(run_id, lanes=("support", "discovery")) + ledger(run_id, lanes=("challenge",), state="timeout")
        return {"run_id": run_id, "ledger_rows": rows}
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg]), research=research)
    out = go(deps)
    assert out["terminal_state"] == "blocked"
    assert "the challenge lane was not run: every query ended timeout" in out["reasons"]


def test_missing_protocol_blocks_with_reason():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(), protocols={})
    out = go(deps)
    assert out["terminal_state"] == "blocked"
    assert out["reasons"][0] == "no evidence protocol for this scenario"


def test_discovery_lane_is_added_and_searched():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    go(deps)
    proto = state["research_calls"][0][1]
    disc = [c for c in proto["conditions"] if c["intent"] == "discovery"]
    assert len(disc) == 1 and disc[0]["queries"]
    assert {c["intent"] for c in proto["conditions"]} == {"support", "challenge", "discovery"}


def test_repair_changes_only_flagged_statements():
    arg = wac.normalise_argument({"what_changed": ["A.", "B."], "uncertainty": ["C."]})
    findings = [{"statement_id": "what_changed.2", "section": "what_changed", "type": "overclaim"}]
    new, log = wac.apply_repairs(arg, [
        {"statement_id": "what_changed.2", "replacement": {"text": "B2.", "kind": "inference"}},
        {"statement_id": "what_changed.1", "replacement": {"text": "changed", "kind": "inference"}},
        {"statement_id": None, "section": "uncertainty", "replacement": {"text": "added"}}], findings)
    assert [s["text"] for s in new["what_changed"]] == ["A.", "B2."]
    assert [s["text"] for s in new["uncertainty"]] == ["C."]
    assert [x["applied"] for x in log] == [True, False, False]



def test_a_repair_after_a_deletion_in_the_same_section_is_applied():
    # 19 Nov 2026, wileytest Q4 build: the writer deleted what_changed.1 and
    # then replaced what_changed.2; the lookup hit the deleted None and the
    # whole scenario run crashed (TypeError), ending blocked.
    arg = wac.normalise_argument({"what_changed": ["A.", "B."]})
    findings = [{"statement_id": "what_changed.1", "section": "what_changed", "type": "overclaim"},
                {"statement_id": "what_changed.2", "section": "what_changed", "type": "overclaim"}]
    new, log = wac.apply_repairs(arg, [
        {"statement_id": "what_changed.1", "replacement": None},
        {"statement_id": "what_changed.2", "replacement": {"text": "B2.", "kind": "inference"}},
        {"statement_id": "what_changed.1", "replacement": {"text": "again", "kind": "inference"}}], findings)
    assert [s and s["text"] for s in new["what_changed"]] in (["B2."], [None, "B2."])
    assert [x["applied"] for x in log] == [True, True, False]
    assert log[2]["why"] == "no such statement"

# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------

def test_replay_reproduces_hash_counts_and_outcome_without_network():
    events, caps = one_support()
    arg = assess(what_changed=[{"text": IBM_CLAIM, "kind": "fact", "evidence": ["E1"]}])
    flag = {"findings": [{"type": "misleading_inference", "statement_id": "what_changed.1",
                          "argument_quote": "shows quantum advantage has arrived", "evidence_id": "E1",
                          "passage_quote": "Nighthawk processor with 120 qubits", "explanation": "no"}]}
    fix = {"repairs": [{"statement_id": "what_changed.1", "replacement": {
        "text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact", "evidence": ["E1"]}}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, fix], verify=[flag, {"findings": []}]))
    out = go(deps)
    rep = run(wac.replay_run(out["run_id"], store=store))
    assert rep["hash_matches"] and rep["evidence_hash"] == out["evidence_hash"]
    assert rep["counts_match"] and rep["counts"] == out["counts"]
    assert rep["terminal_matches"] and rep["terminal_state"] == out["terminal_state"]
    assert rep["findings_match"] and rep["argument_matches"]


def test_replay_of_a_superseded_run_reproduces_the_research_request():
    events, caps = one_support()

    async def research(topic, proto, budget, run_id):
        return {"run_id": run_id, "ledger_rows": ledger(run_id)}
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    missing = {"findings": [{"type": "missing_counter_evidence", "statement_id": "strongest_challenge.1",
                             "argument_quote": "The pinned evidence holds no counter-evidence",
                             "explanation": "not searched", "suggested_queries": ["q1"]}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, arg], verify=[missing, {"findings": []}]),
                                   research=research)
    go(deps)
    rep = run(wac.replay_run("run1", store=store))
    assert rep["terminal_state"] == wac.SUPERSEDED and rep["terminal_matches"] and rep["hash_matches"]


def test_evidence_hash_changes_with_the_evidence():
    events, caps = one_support()
    inputs = {"scenario_name": SCEN, "window": WINDOW,
              "events": [wac._event_input(e, caps, lambda c: c.get("text"), {}) for e in events]}
    h1 = wac.evidence_hash(wac.build_evidence_pack(inputs))
    assert h1 == wac.evidence_hash(wac.build_evidence_pack(copy.deepcopy(inputs)))
    inputs["events"][0]["scenario_relevance"] = [{"scenario": SCEN, "direction": "counters"}]
    assert wac.evidence_hash(wac.build_evidence_pack(inputs)) != h1


def test_wording_rules():
    assert wac.wording_problems("The scenario is holding.", SCEN)
    assert wac.wording_problems("Logical Qubit Transition is on track.", SCEN)
    assert wac.wording_problems("There is a 70% chance the scenario happens.", SCEN)
    assert wac.wording_problems("The scenario has a leaning status.", SCEN)
    assert not wac.wording_problems("IBM holds a patent on the coupler.", SCEN)
    assert not wac.wording_problems("The two reports are at odds with each other.", SCEN)


def test_wording_rules_leave_source_statements_to_the_verifier():
    """Review finding (19 Oct 2026): three factual sentences were flagged.
    Votes by count and source verbs are the verifier's overclaim to judge."""
    name = "Logical Qubit Transition Reshapes Roadmaps"
    assert not wac.wording_problems("Google reported a logical error probability below 0.1 per cycle.", name)
    assert not wac.wording_problems(
        "Quantinuum said its logical qubit roadmap was validated by an independent lab.", name)
    assert not wac.wording_problems("The weight of evidence in the Nature paper rests on two experiments.", name)
    assert not wac.wording_problems("Supporting events outnumber challenging ones.", name)


def test_event_with_no_grounding_mark_counts_as_summary_only():
    """Part A's rule (grounding_of): an event nobody checked against a
    capture can never be cited as fact, and it is not held either."""
    old = event(4, "confirms", None, "https://ex.com/4")
    old["retrieval"] = {"run_id": None}
    pack = wac.build_evidence_pack({"scenario_name": SCEN, "window": WINDOW,
                                    "events": [wac._event_input(old, {}, lambda c: None, {})]})
    e4 = pack["evidence"][0]
    assert e4["grounding"] == "summary_only" and not e4["premise_ok"] and e4["held"] is None
    assert pack["counts"]["summary_only"] == 1 and pack["counts"]["confirms"] == 1


def test_counts_fetches_from_capture_attempts():
    events, caps = one_support()
    caps["https://ex.com/1"]["details"] = {"attempts": [
        {"method": "stored_raw"}, {"method": "direct_fetch"}, {"method": "firecrawl", "skipped": True},
        {"method": "brightdata_fetch", "budget_spent": True}]}
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    out = go(deps)
    assert store.rows[out["run_id"]]["costs"]["budget_used"]["fetches"] == 1


def test_contract_with_part_a_capture_and_passage():
    """Part A's capture_for and find_passage output feeds the pack as a
    valid, citable passage; a changed capture text invalidates it."""
    sc = pytest.importorskip("app.services.wiley_source_capture")
    uri = "https://ex.com/a"
    body = ("Armonk, 2 October.\n\n" + IBM_TEXT + " ") * 20
    store = sc.MemoryCaptureStore({uri: {"uri": uri, "title": "IBM Nighthawk processor qubits", "text": body}})
    caps = run(sc.capture_for([uri], budget=0, store=store))
    assert sc.is_usable(caps[uri])
    p = sc.find_passage(caps[uri], IBM_QUOTE)
    ev = event(7, "confirms", None, uri)
    # Part A's passage check stamps the passage it found, and the wording
    # it checked (ground_event).
    from app.services.wiley_event_extraction import event_text_hash
    ev["retrieval"] = {"passages": [{**p, "check": "supports", "event_text_hash": event_text_hash(ev)}],
                       "grounding": "passage"}
    inputs = {"scenario_name": SCEN, "window": WINDOW,
              "events": [wac._event_input(ev, caps, lambda c: c.get("text"), {})]}
    e7 = wac.build_evidence_pack(inputs)["evidence"][0]
    assert e7["premise_ok"] and e7["passages"][0]["valid"]
    changed = {uri: {**caps[uri], "text": body.replace("Nighthawk", "Heron")}}
    inputs2 = {"scenario_name": SCEN, "window": WINDOW,
               "events": [wac._event_input(ev, changed, lambda c: c.get("text"), {})]}
    e7b = wac.build_evidence_pack(inputs2)["evidence"][0]
    assert not e7b["premise_ok"] and e7b["grounding"] == "no_passage"


# ---------------------------------------------------------------------------
# Verifier round 2: decisions on merge, mixed citations, quote pool, keys
# ---------------------------------------------------------------------------

def test_hand_rejection_on_the_survivor_survives_a_merge():
    """A merged row's link does not bring back a direction the survivor
    rejected by hand."""
    uri5, uri6 = "https://ex.com/5", "https://ex.com/6"
    t5, t6 = "Quantinuum kept physical counts.", "Quantinuum updated its roadmap."
    e5 = event(5, "counters", t5, uri5, merged_into=6)
    e6 = event(6, None, t6, uri6)
    e6["scenario_relevance"] = [{"scenario": SCEN, "direction": "counters", "rejected": True,
                                 "decided_by": "hand:oliver", "reason": "not about roadmaps"}]
    caps = {uri5: cap(uri5, t5, cid=5), uri6: cap(uri6, t6, cid=6)}
    inputs = {"scenario_name": SCEN, "window": WINDOW,
              "events": [wac._event_input(e, caps, lambda c: c.get("text"), {}) for e in (e5, e6)]}
    e6p = wac.build_evidence_pack(inputs)["evidence"][0]
    assert e6p["id"] == "E6" and e6p["links"]["active"] == []
    assert e6p["direction"] == "rejected"
    assert e6p["links"]["not_inherited"] == ["counters"]
    assert e6p["links"]["rejected"][0]["by"] == "hand:oliver"


def test_mixed_citation_flags_the_summary_only_id():
    """A fact citing one passage-grounded event and one summary-only event
    does not pass: the summary-only id is flagged, and if it stays the
    statement is withheld, so E3 is never published as a cited premise."""
    events, caps = one_support()
    events.append(event(3, "confirms", None, "https://ex.com/3", grounding="summary_only", actor="Google"))
    stmt = {"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
            "evidence": ["E1", "E3"]}
    arg = assess(what_changed=[stmt])
    same = {"repairs": [{"statement_id": "what_changed.1", "replacement": stmt}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, same, same]))
    out = go(deps)
    pack = store.rows[out["run_id"]]["evidence_pack"]
    found = wac.preflight(wac.normalise_argument(arg), pack)
    assert [(f["type"], f["evidence_id"]) for f in found] == [("unsupported_premise", "E3")]
    assert out["terminal_state"] != "ready"
    pub = state["published"][(TOPIC, SCEN)]
    assert "E3" not in pub["evidence_ids_cited"]

    # Dropping the bad id is a valid repair.
    fix = {"repairs": [{"statement_id": "what_changed.1", "replacement": {**stmt, "evidence": ["E1"]}}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, fix]))
    out = go(deps)
    assert out["terminal_state"] == "ready", out["reasons"]
    assert state["published"][(TOPIC, SCEN)]["evidence_ids_cited"] == ["E1"]


def test_finding_quoting_an_invalid_passage_is_discarded():
    uri = "https://ex.com/2"
    bad_quote = "IBM claims quantum advantage is here today"
    events, caps = one_support()
    events.append(event(2, "confirms", bad_quote, uri))
    caps[uri] = cap(uri, IBM_TEXT, cid=2)
    inputs = {"scenario_name": SCEN, "window": WINDOW,
              "events": [wac._event_input(e, caps, lambda c: c.get("text"), {}) for e in events]}
    pack = wac.build_evidence_pack(inputs)
    arg = wac.normalise_argument(assess(what_changed=[{"text": "IBM unveiled a processor.", "kind": "fact",
                                                       "evidence": ["E1"]}]))
    raw = [{"type": "overclaim", "statement_id": "what_changed.1", "argument_quote": "IBM unveiled a processor",
            "evidence_id": e, "passage_quote": bad_quote, "explanation": "x"} for e in ("E2", None)]
    kept, dropped = wac.quote_gate(raw, arg, pack)
    assert kept == [] and len(dropped) == 2


def test_quote_gate_holds_a_finding_to_the_statement_that_contains_the_quote():
    events, caps = one_support()
    inputs = {"scenario_name": SCEN, "window": WINDOW,
              "events": [wac._event_input(e, caps, lambda c: c.get("text"), {}) for e in events]}
    pack = wac.build_evidence_pack(inputs)
    arg = wac.normalise_argument(assess(
        what_changed=[{"text": "IBM unveiled a processor.", "kind": "fact", "evidence": ["E1"]}],
        actions=[{"text": "Brief the editors on logical qubits.", "kind": "action"}]))
    pq = "IBM unveiled its Nighthawk processor"
    raw = [
        # Wrong statement id: re-assigned to the statement holding the quote.
        {"type": "overclaim", "statement_id": "what_changed.1", "argument_quote": "Brief the editors",
         "evidence_id": "E1", "passage_quote": pq, "explanation": "x"},
        # A quote across two statements: dropped.
        {"type": "overclaim", "statement_id": "what_changed.1",
         "argument_quote": "a processor. Brief the editors", "evidence_id": "E1", "passage_quote": pq,
         "explanation": "x"}]
    kept, dropped = wac.quote_gate(raw, arg, pack)
    assert [(f["statement_id"], f["section"], f.get("reassigned_from")) for f in kept] == [
        ("actions.1", "actions", "what_changed.1")]
    assert len(dropped) == 1


def test_blocked_record_is_published_under_the_scenario_name():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(), protocols={})
    go(deps)
    assert list(state["published"]) == [(TOPIC, SCEN)]
    assert state["published"][(TOPIC, SCEN)]["terminal_state"] == "blocked"


def test_publication_is_read_back_by_the_bundle_reader():
    """Controller write, then wiley_publication.assessment_for read."""
    pubmod = pytest.importorskip("app.services.wiley_publication")
    events, caps = one_support()
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg]))
    out = go(deps)
    payload = {}
    for (topic, key), content in state["published"].items():
        payload.setdefault(topic, {})[key] = content
    rec = pubmod.assessment_for(payload, TOPIC, SCEN)
    assert rec is not None and rec["assessment_version"] == out["run_id"]
    assert rec["scenario_key"] == "logical-qubit"


def test_repair_rounds_cannot_be_raised_past_two():
    assert wac.merge_budget({"repair_rounds": 9})["repair_rounds"] == 2
    assert wac.merge_budget({"repair_rounds": 1})["repair_rounds"] == 1
    assert wac.merge_budget(None)["repair_rounds"] == 2


def test_bare_likely_about_the_forecast_is_a_probability():
    assert wac.wording_problems("The scenario now looks likely.", SCEN)
    assert wac.wording_problems("The Logical Qubit Transition is unlikely this year.", SCEN)
    assert not wac.wording_problems("IBM is likely to ship the chip in 2027.", SCEN)


def test_re_extraction_and_link_judge_are_recorded_per_call():
    uri = "https://ex.com/9"
    text = "Google set a 100 logical qubit target for 2029."
    events = [event(9, "confirms", None, uri, grounding="summary_only", actor="Google")]
    caps = {uri: cap(uri, text, cid=9)}
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    deps.extract = lambda *a: {"events_persisted": 1, "event_ids": [10]}
    judged = []
    deps.judge_links = lambda t, ids: judged.append(ids) or {"judged": 1, "links_kept": 1}
    out = go(deps)
    side = store.rows[out["run_id"]]["rounds"]["side_calls"]
    # The judge runs on the new rows, then once on row 9, whose link the
    # pack relies on and nobody ruled on. This judge records no ruling, so
    # the run stays qualified and row 9 is not sent again.
    assert [c["agent"] for c in side] == ["event_extraction", "link_judge", "link_judge"]
    assert side[0]["uris"] == [uri] and side[0]["event_ids"] == [10]
    assert side[1]["row_ids"] == [10] and side[1]["judged"] == 1
    assert side[2]["row_ids"] == [9] and side[2]["purpose"] == "judge links on events the pack relies on"
    assert judged == [[10], [9]]
    assert out["costs"]["side_calls_n"] == 3
    assert any("links nobody ruled on (E9)" in r for r in out["reasons"])
    assert store.rows[out["run_id"]]["config"]["budget_notes"]


# ---------------------------------------------------------------------------
# Verifier round 3
# ---------------------------------------------------------------------------

GOOGLE = "Google set a 100 logical qubit target for 2029."


def _google_events():
    events, caps = one_support()
    events.append(event(3, "confirms", None, "https://ex.com/3", grounding="summary_only", actor="Google"))
    return events, caps


@pytest.mark.parametrize("label", ["inference", "trigger", "action"])
def test_a_label_cannot_carry_a_summary_only_event_into_print(label):
    """The probe: an unhedged factual sentence labelled inference (or
    trigger, outside its section) citing only a summary-only event."""
    events, caps = _google_events()
    stmt = {"text": GOOGLE, "kind": label, "evidence": ["E3"]}
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}, stmt])
    same = {"repairs": [{"statement_id": "what_changed.2", "replacement": stmt}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, same, same]))
    out = go(deps)
    norm = wac.normalise_argument(arg)
    assert norm["what_changed"][1]["kind"] == ("inference" if label == "inference" else "fact")
    found = wac.preflight(norm, store.rows[out["run_id"]]["evidence_pack"])
    assert [(f["type"], f["statement_id"], f["evidence_id"], f["integrity"]) for f in found] == [
        ("unsupported_premise", "what_changed.2", "E3", True)]
    assert out["terminal_state"] == "blocked"
    pub = state["published"][(TOPIC, SCEN)]
    assert pub["argument"] is None and "E3" not in pub["evidence_ids_cited"]


def test_action_and_trigger_labels_stand_only_in_their_sections():
    arg = wac.normalise_argument({"actions": [{"text": "Brief editors.", "kind": "action"}],
                                  "decision_triggers": [{"text": "IBM ships.", "kind": "trigger"}],
                                  "uncertainty": [{"text": "x", "kind": "action"}],
                                  "actions_extra": []})
    assert arg["actions"][0]["kind"] == "action" and arg["decision_triggers"][0]["kind"] == "trigger"
    assert arg["uncertainty"][0]["kind"] == "fact"


def test_action_citing_only_weak_evidence_is_flagged_but_not_integrity():
    events, caps = _google_events()
    pack = wac.build_evidence_pack({"scenario_name": SCEN, "window": WINDOW, "events": [
        wac._event_input(e, caps, lambda c: c.get("text"), {}) for e in events]})
    arg = wac.normalise_argument(assess(
        what_changed=[{"text": "IBM unveiled its Nighthawk processor.", "kind": "fact", "evidence": ["E1"]}],
        actions=[{"text": "Ask Google for its roadmap.", "kind": "action", "evidence": ["E3"]}]))
    found = wac.preflight(arg, pack)
    assert [(f["statement_id"], f["integrity"]) for f in found] == [("actions.1", False)]


def _merge_pack(e5_links, e6_links):
    uri5, uri6 = "https://ex.com/5", "https://ex.com/6"
    t5, t6 = "Quantinuum kept physical counts.", "Quantinuum updated its roadmap."
    e5, e6 = event(5, None, t5, uri5, merged_into=6), event(6, None, t6, uri6)
    e5["scenario_relevance"], e6["scenario_relevance"] = e5_links, e6_links
    caps = {uri5: cap(uri5, t5, cid=5), uri6: cap(uri6, t6, cid=6)}
    inputs = {"scenario_name": SCEN, "window": WINDOW,
              "events": [wac._event_input(e, caps, lambda c: c.get("text"), {}) for e in (e5, e6)]}
    return wac.build_evidence_pack(inputs)["evidence"][0]


def test_unjudged_merged_link_arrives_as_a_candidate():
    e6 = _merge_pack([{"scenario": SCEN, "direction": "counters"}], [])
    assert e6["links"]["active"] == [] and e6["links"]["candidates"] == ["counters"]
    assert e6["direction"] == "undecided"
    # A first-pass verdict is not a ruling either (house _decided_active).
    e6 = _merge_pack([{"scenario": SCEN, "direction": "counters", "decided_by": "first-pass judge"}], [])
    assert e6["direction"] == "undecided"


def test_lock_on_the_survivor_survives_a_merge():
    """Probe 1: a hand lock on the survivor plus a house-inherited
    candidate; the merged row's active counter link adds nothing."""
    e6 = _merge_pack(
        [{"scenario": SCEN, "direction": "counters", "decided_by": "link judge: kimi"}],
        [{"scenario": SCEN, "direction": "confirms", "locked": True, "decided_by": "hand: editor"},
         {"scenario": SCEN, "direction": "counters", "candidate": True, "inherited_from": 5}])
    assert e6["direction"] == "confirms" and e6["links"]["active"] == ["confirms"]
    assert e6["links"]["not_inherited"] == ["counters"]


def test_claude_decision_on_the_survivor_survives_a_merge():
    """Probe 2: a review round's ruling counts as a hand decision."""
    e6 = _merge_pack(
        [{"scenario": SCEN, "direction": "counters", "decided_by": "link judge: kimi"}],
        [{"scenario": SCEN, "direction": "neutral", "decided_by": "claude: review 14"}])
    assert e6["direction"] == "neutral" and e6["links"]["active"] == ["neutral"]
    assert e6["links"]["not_inherited"] == ["counters"]
    # An analyst ruling and the hand flag count too.
    for x in ({"decided_by": "analyst: jo"}, {"hand": True, "decided_by": "x"}):
        e6 = _merge_pack([{"scenario": SCEN, "direction": "counters", "decided_by": "link judge: kimi"}],
                         [{"scenario": SCEN, "direction": "neutral", **x}])
        assert e6["direction"] == "neutral"


def test_pack_hash_now_is_read_only_and_tracks_changes():
    events, caps = one_support()
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg]))
    out = go(deps)
    inputs = store.rows[out["run_id"]]["config"]["recorded_inputs"]

    def now():
        return wac.pack_hash_now(inputs, state["events"], deps.capture_text, SCEN)
    h = now()
    assert h == out["evidence_hash"]
    pubmod = pytest.importorskip("app.services.wiley_publication")
    assert pubmod.stale_reason_for(state["published"][(TOPIC, SCEN)], h) is None
    # A changed link changes the hash, and the supervisor's check sees it.
    state["events"][0]["scenario_relevance"] = [{"scenario": SCEN, "direction": "counters"}]
    h2 = now()
    assert h2 != h and pubmod.stale_reason_for(state["published"][(TOPIC, SCEN)], h2)
    # A new event that links to the scenario is picked up too.
    state["events"][0]["scenario_relevance"] = [{"scenario": SCEN, "direction": "confirms"}]
    state["events"].append(event(8, "counters", None, "https://ex.com/8", grounding="summary_only"))
    assert now() != h


def test_hung_model_call_is_cut_off_by_the_runtime_budget():
    events, caps = one_support()

    async def hang(agent, payload):
        await asyncio.sleep(30)

    deps, store, state = make_deps(events, caps, hang, clock=time.monotonic)
    t0 = time.monotonic()
    out = go(deps, budget={"runtime_s": 0.3})
    assert time.monotonic() - t0 < 5
    assert out["terminal_state"] == "blocked"
    assert any("runtime budget of 0.3 s spent during the wiley_scenario_assessment_agent assess call" in r
               for r in out["reasons"]), out["reasons"]
    calls = store.rows[out["run_id"]]["rounds"]["calls"]
    assert calls[0]["error"] == "timed out" and calls[0]["stop"]


def test_hung_research_is_cut_off_and_blocks():
    events, caps = one_support()

    async def hang(topic, proto, budget, run_id):
        await asyncio.sleep(30)

    deps, store, state = make_deps(events, caps, Model(assess=[assess()]), research=hang, clock=time.monotonic)
    out = go(deps, budget={"runtime_s": 0.3})
    assert out["terminal_state"] == "blocked"
    assert any("spent during the main research" in r for r in out["reasons"]), out["reasons"]


def test_replay_applies_the_recorded_runtime_stop():
    """A live run stopped by the clock before its repair round replays to
    the same terminal state, with no clock."""
    events, caps = one_support()
    t = {"now": 0.0}

    def verify(payload):
        t["now"] = 10_000.0  # the verifier call took the rest of the hour
        return {"findings": []}
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]},
                               {"text": "The scenario is on track.", "kind": "inference", "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg], verify=[verify]), clock=lambda: t["now"])
    out = go(deps)
    assert "stopped: repair not run: runtime budget of 3600 s spent" in out["reasons"]
    assert store.rows[out["run_id"]]["rounds"]["runtime_stops"]
    rep = run(wac.replay_run(out["run_id"], store=store))
    assert rep["terminal_matches"] and rep["findings_match"] and rep["argument_matches"], rep


def test_publication_lock_skips_the_write_and_says_so():
    assert wac.publication_locked(TOPIC, SCEN, ["scenario_assessments"])
    assert wac.publication_locked(TOPIC, SCEN, [f"scenario_assessments.{TOPIC}"])
    assert wac.publication_locked(TOPIC, SCEN, [f"scenario_assessments.{TOPIC}.{SCEN}"])
    assert not wac.publication_locked(TOPIC, SCEN, ["exec_summary", f"scenario_assessments.{TOPIC}.Other"])
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    deps.write_publication = lambda t, k, c: {"skipped": f"{wac.publication_path(t, k)} is locked"}
    out = go(deps)
    assert out["publication_status"] == "locked"
    assert out["publication_note"].startswith("publication content not written:")


def _cli():
    # A run starts only with a confirmed budget (21 Oct 2026); the tests
    # confirm one and read no ledger.
    os.environ["WILEY_RUN_BUDGET_USD"] = "1"
    from app.services import llm_usage_logger as _ledger
    _ledger.spend_since = lambda since, **kw: 0.0
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts",
                        "wiley_assess_scenario.py")
    cwd = os.getcwd()
    spec = importlib.util.spec_from_file_location("wiley_assess_scenario_cli", path)
    mod = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(mod)
    finally:
        os.chdir(cwd)
    return mod


@pytest.mark.parametrize("status,note,code", [("written", None, 0), ("failed", "no row", 2),
                                              ("locked", "locked", 3)])
def test_cli_exits_non_zero_when_the_record_is_not_written(monkeypatch, status, note, code):
    cli = _cli()

    async def fake(*a, **k):
        return {"run_id": "r", "terminal_state": "ready", "reasons": [], "publication": {},
                "publication_status": status, "publication_note": note}
    monkeypatch.setattr(cli.wac, "assess_scenario", fake)
    monkeypatch.setattr(sys, "argv", ["x", "--period", "Q4 2026", "--topic", TOPIC, "--scenario", SCEN])
    assert cli.main() == code


def test_passage_is_read_against_the_capture_it_was_cut_from():
    uri = "https://ex.com/1"
    old_text = IBM_TEXT
    new_text = "Updated. " + IBM_TEXT
    ev = event(1, "confirms", None, uri)
    ev["retrieval"] = {"grounding": "passage", "passages": [
        {"uri": uri, "capture_id": None, "quote": IBM_QUOTE, "check": "supports",
         "capture_hash": hashlib.sha256(old_text.encode()).hexdigest()}]}
    from app.services.wiley_event_extraction import event_text_hash
    ev["retrieval"]["passages"][0]["event_text_hash"] = event_text_hash(ev)
    caps = {uri: cap(uri, new_text, cid=None)}
    e1 = wac.build_evidence_pack({"scenario_name": SCEN, "window": WINDOW, "events": [
        wac._event_input(ev, caps, lambda c: c.get("text"), {})]})["evidence"][0]
    assert not e1["premise_ok"] and "hash differs" in e1["passages"][0]["problem"]
    caps = {uri: cap(uri, old_text, cid=None)}
    e1 = wac.build_evidence_pack({"scenario_name": SCEN, "window": WINDOW, "events": [
        wac._event_input(ev, caps, lambda c: c.get("text"), {})]})["evidence"][0]
    assert e1["premise_ok"]
    # A passage naming no capture at all is never valid.
    del ev["retrieval"]["passages"][0]["capture_hash"]
    e1 = wac.build_evidence_pack({"scenario_name": SCEN, "window": WINDOW, "events": [
        wac._event_input(ev, caps, lambda c: c.get("text"), {})]})["evidence"][0]
    assert not e1["premise_ok"] and e1["passages"][0]["problem"].startswith("passage names no capture")


def test_config_is_frozen_before_research_and_a_crash_still_closes_a_blocked_row():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    seen = []

    def boom(topic):
        seen.append(topic)
        raise RuntimeError("database went away")
    deps.events = boom
    out = go(deps)
    assert out["terminal_state"] == "blocked"
    assert any("the controller failed: RuntimeError: database went away" in r for r in out["reasons"])
    row = store.rows[out["run_id"]]
    assert row["finished_at"] and row["config"]["code"] == {"revision": "abc", "dirty": True}
    assert row["config"]["frozen_at"] and row["config"]["protocol_version"] == 3
    # The research ran before the crash, under the frozen config.
    assert state["research_calls"]


# ── 19 Oct (lead): uncited inference, weak-premise findings, no-passage packs, replay parity ──
def _pack_one(premise_ok):
    return {"scenario_name": "S", "integrity": [], "coverage": {"status": "executed_with_limits"},
            "evidence": [{"id": "E1", "direction": "confirms", "premise_ok": premise_ok, "passages": [],
                          "grounding": "passage" if premise_ok else "summary_only", "held": None}]}


def test_uncited_inference_in_what_changed_is_flagged():
    from app.services import wiley_assessment_controller as c
    arg = c.normalise_argument({"what_changed": [{"text": "Google set a 100 logical-qubit target for 2028.",
                                                  "kind": "inference", "evidence": []}],
                                "strongest_challenge": [{"text": "No challenge found.", "kind": "inference",
                                                         "evidence": []}]})
    out = c.preflight(arg, _pack_one(True))
    assert any(f["type"] == "unsupported_premise" and f.get("statement_id") == "what_changed.1" for f in out)


def test_verifier_finding_on_a_weak_premise_is_kept_without_a_passage_quote():
    from app.services import wiley_assessment_controller as c
    arg = c.normalise_argument({"what_changed": [{"text": "Google set a 100 logical-qubit target for 2028.",
                                                  "kind": "inference", "evidence": []}]})
    kept, dropped = c.quote_gate([{"type": "unsupported_premise", "statement_id": "what_changed.1",
                                   "argument_quote": "Google set a 100 logical-qubit target",
                                   "passage_quote": "", "evidence_id": "E1"}], arg, _pack_one(False))
    assert len(kept) == 1 and not dropped


def test_a_pack_with_no_passage_grounded_evidence_cannot_be_ready():
    from app.services import wiley_assessment_controller as c
    state, reasons = c.decide_terminal(argument={"what_changed": []}, pack=_pack_one(False),
                                       open_findings=[], stops=[])
    assert state == "qualified"
    assert any("no passage-grounded evidence" in r for r in reasons)


def test_summary_only_fact_restated_as_uncited_inference_is_withheld():
    events, caps = one_support()
    events.append(event(3, "confirms", None, "https://ex.com/3", grounding="summary_only", actor="Google",
                        action="set", subject="a 100 logical-qubit target for 2028"))
    arg = assess(what_changed=[
        {"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact", "evidence": ["E1"]},
        {"text": "Google set a 100 logical-qubit target for 2028, so vendors now plan in logical qubits.",
         "kind": "inference", "evidence": []}])
    flag = {"findings": [{"type": "unsupported_premise", "statement_id": "what_changed.2",
                          "argument_quote": "Google set a 100 logical-qubit target for 2028",
                          "evidence_id": "E3", "passage_quote": "", "explanation": "summary only"}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg], verify=[flag]))
    out = go(deps)
    assert out["terminal_state"] != "ready"
    assert "Google" not in pub_text(state["published"][(TOPIC, SCEN)])


def test_replay_matches_live_when_budget_stops_the_supplemental_search():
    events, caps = one_support()

    async def research(topic, proto, budget, run_id):
        return {"run_id": run_id, "ledger_rows": ledger(run_id)}
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    missing = {"findings": [{"type": "missing_counter_evidence", "statement_id": "strongest_challenge.1",
                             "argument_quote": "The pinned evidence holds no counter-evidence",
                             "explanation": "not searched", "suggested_queries": ["q1"]}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, arg], verify=[missing, {"findings": []}]),
                                   research=research)
    out = go(deps, budget={"model_calls": 2})
    rep = run(wac_mod.replay_run(out["run_id"], store=store))
    assert out["terminal_state"] == "qualified" and rep["terminal_state"] == "qualified" and rep["terminal_matches"]


def test_empty_pack_with_only_inferences_is_not_ready():
    deps, store, state = make_deps([], {}, Model(assess=[assess(what_changed=[
        {"text": "IBM has demonstrated 48 logical qubits.", "kind": "inference", "evidence": []}])]))
    assert go(deps)["terminal_state"] != "ready"


# ---------------------------------------------------------------------------
# Review fixes, 19 Oct 2026 (group A: controller and publication)
# ---------------------------------------------------------------------------

def _eleven_two():
    text = "Vendor {n} announced a logical-qubit roadmap target for 2028."
    events, caps = [], {}
    for n in range(1, 14):
        uri = f"https://ex.com/{n}"
        q = text.format(n=n)
        caps[uri] = cap(uri, "Lead. " + q + " More text.", cid=n)
        events.append(event(n, "confirms" if n <= 11 else "counters", q, uri, actor=f"Vendor {n}"))
    return events, caps


def test_published_record_is_read_by_the_publication_with_real_counts_and_coverage():
    """The controller's real record, fed to wiley_publication: 11 confirming
    and 2 countering events print as 11 supporting, 2 challenging, with this
    run's coverage and its open findings."""
    from app.services import wiley_publication as pub
    events, caps = _eleven_two()
    arg = assess(what_changed=[{"text": "Vendor 3 announced a logical-qubit roadmap target for 2028.",
                                "kind": "fact", "evidence": ["E3"]}],
                 strongest_challenge=[{"text": "Vendor 12 announced the same target, read as counter-evidence.",
                                       "kind": "fact", "evidence": ["E12"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg]))
    out = go(deps)
    content = state["published"][(TOPIC, SCEN)]
    assert content["counts"] == {"supporting": 11, "challenging": 2, "mixed": 0, "held": 0}
    assert content["pack_counts"]["confirms"] == 11 and content["pack_built"] is True
    assert content["coverage"]["status"] == store.rows[out["run_id"]]["evidence_pack"]["coverage"]["status"]
    assert content["verification"] == {"open_findings": []}
    rec = pub.assessment_for({TOPIC: {SCEN: content}}, TOPIC, SCEN)
    view = pub.scenario_view(rec)
    assert view["counts"] == {"supporting": 11, "challenging": 2, "held": 0}
    e = pub._entry(TOPIC, SCEN, view, {"coverage_status": "incomplete", "n_support": 99})
    assert e["counts_basis"] == "evidence_pack"
    assert "Evidence pack: 11 supporting, 2 challenging, 0 held" in e["line"]
    # This run's coverage, not the row's older status.
    assert e["coverage_status"] == (content["coverage"]["status"] or "not_recorded")


def test_mixed_event_counts_on_both_sides():
    assert wac.publication_counts({"confirms": 3, "counters": 1, "mixed": 2, "held": 1}) == \
        {"supporting": 5, "challenging": 3, "mixed": 2, "held": 1}


def test_open_findings_reach_the_publication_record():
    events, caps = one_support()
    holding = assess(what_changed=[
        {"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact", "evidence": ["E1"]},
        {"text": "The scenario is holding.", "kind": "inference", "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[holding, None]))
    out = go(deps)
    content = state["published"][(TOPIC, SCEN)]
    assert out["terminal_state"] == "qualified"
    assert any(f["statement_id"] == "what_changed.2" and f["type"] == "overclaim"
               for f in content["verification"]["open_findings"])


def test_counter_evidence_that_cannot_be_a_premise_stops_ready():
    """E2 counters but rests on a summary. Whether a challenge that says
    there is no counter-evidence is wrong is the verifier's call (review
    finding, 19 Oct 2026: no phrase list in code). Code still keeps the run
    from ending ready while E2 cannot be weighed."""
    events, caps = one_support()
    events.append(event(2, "counters", None, "https://ex.com/2", grounding="summary_only", actor="Pasqal"))
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}],
                 strongest_challenge=[{"text": "The pinned evidence contains no counter-evidence.",
                                       "kind": "inference", "evidence": []}])
    fix = {"repairs": [{"statement_id": "strongest_challenge.1", "replacement": {
        "text": "A Pasqal report counters the claim, but only its summary could be read.", "kind": "inference",
        "evidence": []}}]}
    deps, store, state = make_deps(events, caps, Model(assess=[arg, fix]))
    out = go(deps)
    first = store.rows[out["run_id"]]["rounds"]["rounds"][0]["findings"]
    assert not any(f["type"] == "missing_counter_evidence" and f["source"] == "preflight" for f in first)
    assert out["terminal_state"] == "qualified", out["reasons"]
    assert any(r.startswith("countering evidence E2 cannot be a premise (summary only)") for r in out["reasons"])


def test_missing_coverage_is_a_reason_not_ready():
    events, caps = one_support()
    inputs = {"scenario_name": SCEN, "window": WINDOW,
              "events": [wac._event_input(e, caps, lambda c: c.get("text"), {}) for e in events]}
    pack = wac.build_evidence_pack(inputs)
    arg = wac.normalise_argument(assess())
    state, reasons = wac.decide_terminal(argument=arg, pack=pack, open_findings=[], stops=[])
    assert state == "qualified" and "search coverage was not computed" in reasons


def test_added_statement_never_reuses_a_live_id():
    arg = wac.normalise_argument(assess(what_changed=[{"text": t, "kind": "inference"} for t in ("a", "b", "c")]))
    f2 = [{"statement_id": "what_changed.2", "section": "what_changed"}]
    arg, _ = wac.apply_repairs(arg, [{"statement_id": "what_changed.2", "replacement": None}], f2)
    assert [s["id"] for s in arg["what_changed"]] == ["what_changed.1", "what_changed.3"]
    arg, log = wac.apply_repairs(arg, [{"section": "what_changed", "replacement": {"text": "d", "kind": "inference"}}],
                                 [{"statement_id": None, "section": "what_changed"}])
    ids = [s["id"] for s in arg["what_changed"]]
    assert ids == ["what_changed.1", "what_changed.3", "what_changed.4"] and len(set(ids)) == 3


def test_no_protocol_does_not_blame_the_assessment_agent():
    events, caps = one_support()
    model = Model()
    deps, store, state = make_deps(events, caps, model, protocols={})
    out = go(deps)
    assert out["terminal_state"] == "blocked"
    assert not any("assessment agent" in r for r in out["reasons"]), out["reasons"]
    assert model.payloads == []
    # The record says no pack was built, so the publication shows linked events.
    from app.services import wiley_publication as pub
    content = state["published"][(TOPIC, SCEN)]
    assert content["pack_built"] is False
    e = pub._entry(TOPIC, SCEN, pub.scenario_view(content), {"n_support": 3, "n_challenge": 1})
    assert e["counts_basis"] == "linked_events" and e["counts"]["supporting"] == 3


def test_research_fetches_count_against_the_run_budget():
    events, caps = one_support()
    rooms = []

    async def research(topic, proto, budget, run_id):
        return {"run_id": run_id, "ledger_rows": ledger(run_id), "admitted_uris": [], "fetches_used": 25}
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]), research=research)
    real_capture = deps.capture
    deps.capture = lambda uris, room: rooms.append(room) or real_capture(uris, room)
    out = go(deps)
    # The controller passes its one CaptureBudget; the room is what is left.
    assert rooms and _room(rooms[0]) == 5
    assert out["costs"]["budget_used"]["fetches"] == 25


def test_default_research_shares_one_fetch_budget_across_extraction_chunks(monkeypatch):
    """The real research dependency: four extraction chunks share one
    CaptureBudget, so 30 fetches cap the whole call, and the call reports
    what it used."""
    from app.services import wiley_evidence_search as wes
    from app.services import wiley_event_extraction as wee
    from app.services.wiley_source_capture import CaptureBudget

    class FakeWs:
        def __init__(self, db):
            pass

        def ledger_rows(self, c, p):
            return []

        def events_for_run(self, c, p, run_id):
            return []

    class Ctx:
        def __init__(self, **kw):
            self.__dict__.update(kw)
            self.unsent_for_outage = 0

    seen = []

    async def fake_extract(db, topic, assessment, articles, *, capture_budget=None, **kw):
        b = CaptureBudget.of(capture_budget)
        seen.append(b)
        for _ in range(18):  # each chunk would like 18 fetches
            b.take()
        return {"events_persisted": 0}

    async def fake_retrieve(ctx, protocols, prior_rows=None):
        for _ in range(4):
            await ctx.extract(TOPIC, {}, [], cadence="quarterly", period_label="Q4 2026")
        return {"by_state": {}}
    monkeypatch.setattr(wes, "DbStore", FakeWs)
    monkeypatch.setattr(wes, "RetrievalContext", Ctx)
    monkeypatch.setattr(wes, "JevCache", lambda *a: None)
    monkeypatch.setattr(wes, "window_bounds", lambda p: (None, None))
    monkeypatch.setattr(wes, "retrieve_for_protocols", fake_retrieve)
    monkeypatch.setattr(wee, "extract_events_for_articles", fake_extract)
    deps = wac.default_deps("quarterly", "Q4 2026", db=object())
    proto = {**protocol(), "conditions": [c for c in protocol()["conditions"] if c["intent"] != "discovery"]}
    res = run(deps.research(TOPIC, proto, {"_capture_fetches": 30}, "rid"))
    assert len(seen) == 4 and all(b is seen[0] for b in seen)
    assert seen[0].used == 30 and res["fetches_used"] == 30


def test_json_retry_is_recorded_and_counted_as_two_calls(monkeypatch):
    import app.ai_models as aim
    import app.services.tool_loader as tl

    class Agent:
        content, version, metadata = "system prompt", "1.0.0", {"model_config": {"model": "claude-opus-5"}}

    class Loader:
        def get_agent(self, name):
            return Agent()

    class M:
        replies = ["not json {", '{"findings": []}']

        async def agenerate_response(self, messages, **kw):
            return self.replies.pop(0)
    monkeypatch.setattr(tl, "get_tool_loader", lambda: Loader())
    monkeypatch.setattr(aim.AIModelFactory, "get_model", staticmethod(lambda name: M()))
    deps = wac.Deps(store=None, protocols=None, build_protocol=None, research=None, events=None, capture=None,
                    capture_text=None, extract=None, judge_links=None, call_model=wac._model_call,
                    write_publication=None, usage=None, revision=None, prompt_info=None)
    budget = wac.Budget(wac.merge_budget(None), clock=lambda: 0.0)
    calls = []
    parsed, stop = run(wac._call(deps, budget, calls, wac.VERIFIER_AGENT, "verify", {"x": 1}))
    assert parsed == {"findings": []} and stop is None
    assert budget.model_calls == 2
    rec = calls[0]
    assert rec["retried"] and rec["first_response_raw"] == "not json {" and "not valid JSON" in rec["retry_message"]
    # Replay counts the recorded retry the same way.
    b2 = wac.Budget(wac.merge_budget(None), clock=lambda: 0.0)
    b2.replay_stops = {}
    deps.call_model = wac.RecordedCaller(calls)
    run(wac._call(deps, b2, [], wac.VERIFIER_AGENT, "verify", {"x": 1}))
    assert b2.model_calls == 2


def test_supplemental_pass_does_not_re_extract_the_same_articles():
    uri = "https://ex.com/9"
    events = [event(9, "confirms", None, uri, grounding="summary_only", actor="Google")] + one_support()[0]
    caps = {uri: cap(uri, GOOGLE, cid=9), **one_support()[1]}
    extracted = []

    async def research(topic, proto, budget, run_id):
        return {"run_id": run_id, "ledger_rows": ledger(run_id), "admitted_uris": []}
    missing = {"findings": [{"type": "missing_counter_evidence", "statement_id": "strongest_challenge.1",
                             "argument_quote": "The pinned evidence holds no counter-evidence",
                             "explanation": "Delays were not searched for.",
                             "suggested_queries": ["logical qubit target delayed"]}]}
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg, arg], verify=[missing, {"findings": []}]),
                                   research=research)
    deps.extract = lambda topic, uris, *a: extracted.append(list(uris)) or {"events_persisted": 0}
    out = go(deps)
    assert len(store.rows) == 2  # one supplemental pass ran
    assert extracted == [[uri]]


def test_each_merged_source_keeps_a_passage_slot_and_the_cut_is_recorded():
    def ev(eid, quotes, merged_into=None, direction="confirms"):
        e = {"id": eid, "actor": "A", "action": "b", "subject": "c", "event_date": "2026-10-01",
             "source_urls": [f"u{eid}"], "scenario_relevance": [{"scenario": SCEN, "direction": direction}],
             "grounding": "passage", "merged_into": merged_into, "include_in_deck": True, "passages": []}
        for q in quotes:
            e["passages"].append({"uri": f"u{eid}", "quote": q, "excerpt": {"offset": 0, "text": f"x {q} y"}})
        return e
    survivor = ev(1, ["p1", "p2", "p3", "p4"])
    merged = ev(2, ["announced, not completed"], merged_into=1, direction="counters")
    pack = wac.build_evidence_pack({"scenario_name": SCEN, "window": WINDOW, "events": [survivor, merged]})
    item = pack["evidence"][0]
    quotes = [p["quote"] for p in item["passages"]]
    assert "announced, not completed" in quotes and len(quotes) == wac.MAX_PASSAGES_PER_EVENT
    assert item["passages_dropped"] == 1
    assert any("1 passages were left out" in x for x in pack["limits"])


def test_freshness_uses_one_shared_function():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    out = go(deps)
    inputs = store.rows[out["run_id"]]["config"]["recorded_inputs"]
    assert wac.pack_hash_now(inputs, copy.deepcopy(events), deps.capture_text) == out["evidence_hash"]


def test_frozen_config_names_the_code_files_by_hash():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    out = go(deps)
    files = store.rows[out["run_id"]]["config"]["code_files"]
    with open(wac.__file__, "rb") as fh:
        assert files["wiley_assessment_controller.py"] == hashlib.sha256(fh.read()).hexdigest()
    assert set(files) == set(wac.CODE_FILES)


def test_discovery_lane_limit_is_disclosed():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    out = go(deps)
    limits = store.rows[out["run_id"]]["evidence_pack"]["limits"]
    # Review 3 (19 Oct): the search admits an on-subject neutral discovery
    # hit, so the pack must say that, not "supports or challenges only".
    from app.services.wiley_evidence_search import admit_reason
    assert admit_reason("neutral", {}, "discovery") == "discovery_on_subject"
    assert any("discovery hits on the claim's subject are admitted even when they bear on it neither way" in x
               for x in limits)
    assert not any("admits only hits that support or challenge" in x for x in limits)


@pytest.mark.parametrize("field", ["argument_matches", "findings_match", "terminal_matches"])
def test_cli_replay_fails_when_argument_or_findings_differ(monkeypatch, field):
    cli = _cli()
    good = {"hash_matches": True, "counts_match": True, "terminal_state": "ready", "terminal_matches": True,
            "argument_matches": True, "findings_match": True}

    async def fake(run_id):
        return {**good, field: False}
    monkeypatch.setattr(cli.wac, "replay_run", fake)
    monkeypatch.setattr(sys, "argv", ["x", "--replay", "r1"])
    assert cli.main() == 1
    assert wac.replay_ok(good) is True
    # A run blocked before any model call has nothing more to compare.
    assert wac.replay_ok({"hash_matches": True, "counts_match": True}) is True


def test_replay_of_a_live_run_passes_the_full_check():
    events, caps = one_support()
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg]))
    out = go(deps)
    rep = run(wac.replay_run(out["run_id"], store=store))
    assert wac.replay_ok(rep), rep


# ---------------------------------------------------------------------------
# Re-check round, 19 Oct 2026 (group A)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("failure", [RuntimeError("provider down"), asyncio.TimeoutError()])
def test_research_fetches_still_count_when_research_fails(failure):
    """The controller owns the research call's CaptureBudget, so pages
    fetched before a timeout or an exception still count, and _capture gets
    only what is left."""
    events, caps = one_support()
    rooms, seen = [], []

    async def research(topic, proto, budget, run_id):
        b = budget["_capture_budget"]
        seen.append(b)
        b.used = 22  # spent by extraction chunks before the failure
        raise failure
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]), research=research)
    real_capture = deps.capture
    deps.capture = lambda uris, room: rooms.append(room) or real_capture(uris, room)
    out = go(deps)
    assert seen and seen[0].fetches == 30
    assert out["costs"]["budget_used"]["fetches"] >= 22
    assert rooms and _room(rooms[0]) == 8


def test_attributed_source_statements_sharing_the_scenario_words_pass():
    """Re-check finding: a source's own statement that shares the scenario's
    words is not a verdict or a probability about the forecast."""
    name = "Logical Qubit Transition Reshapes Roadmaps"
    assert not wac.wording_problems("IBM said its logical qubit roadmap is on track for 2027.", name)
    assert not wac.wording_problems(
        "Quantinuum said the logical qubit transition was likely to reshape its roadmaps.", name)
    assert not wac.wording_problems("IBM's logical qubit roadmap is on track for 2027.", name)
    # The forecast as the subject is still checked, reported or not.
    assert wac.wording_problems("Analysts said the scenario is on track.", name)
    assert wac.wording_problems("The Logical Qubit Transition is unlikely this year.", name)
    # A percentage likelihood next to the scenario's words is still caught.
    assert wac.wording_problems("The logical qubit transition reshapes roadmaps with 70% likelihood.", name)


def test_replay_names_both_controller_versions_when_the_hash_moves():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    out = go(deps)
    row = store.rows[out["run_id"]]
    cfg = row["config"] if isinstance(row["config"], dict) else json.loads(row["config"])
    assert cfg["controller_version"] == wac.CONTROLLER_VERSION
    cfg = {**cfg, "controller_version": "m2.1"}
    row["config"] = cfg
    row["evidence_hash"] = "0" * 64
    rep = run(wac.replay_run(out["run_id"], store=store))
    assert rep["hash_matches"] is False and rep["stored_controller_version"] == "m2.1"
    assert "m2.1" in rep["version_note"] and wac.CONTROLLER_VERSION in rep["version_note"]


# ── 19 Oct (lead): a word that looks like a reporting verb never exempts a probability ──
@pytest.mark.parametrize("text", [
    "Quantum Advantage was rated 70% likely at forecast time.",
    "Quantum Advantage is 70% likely to arrive in the United States.",
])
def test_a_probability_is_caught_even_next_to_a_verb_like_word(text):
    from app.services.wiley_assessment_controller import wording_problems
    probs = wording_problems(text, "Quantum Advantage")
    assert probs and any("probab" in p.lower() or "%" in p for p in probs), probs


def test_a_protocol_the_checker_did_not_pass_caps_the_result_at_qualified():
    """Review 6 F1 (19 Oct 2026): an unfaithful component in the protocol
    the search ran on cannot give a ready result; each issue is a named limit."""
    from app.services import wiley_assessment_controller as c
    pack = _pack_one(True)
    state, _ = c.decide_terminal(argument={"what_changed": []}, pack=pack, open_findings=[], stops=[])
    assert state == "ready"
    pack = {**pack, "limits": list(pack.get("limits") or []) + [
        "protocol checker verdict: revise",
        "protocol checker: components[3].claim: imports the overlay's 1,500-qubit figure"]}
    state, reasons = c.decide_terminal(argument={"what_changed": []}, pack=pack, open_findings=[], stops=[])
    assert state == "qualified"
    assert any("protocol checker left 1 open issue" in r for r in reasons)


def test_the_writer_view_drops_rejected_reports_and_bounds_the_passage_text(monkeypatch):
    """20 Oct 2026, wiley_pilot: the pilot pack held 855 items, 660 of them
    reports whose link the judge rejected, and came to 473,559 tokens. The
    writer gets premise items first with bounded passage text, then context
    items by statement only, and a count of everything left out."""
    from app.services import wiley_assessment_controller as c
    monkeypatch.setattr(c, "WRITER_PASSAGE_CHARS", 1400)

    def item(i, direction, premise_ok, held=None, n_pass=2):
        date = "2026-10-0%d" % (i % 9 + 1)
        return {"id": f"E{i}", "statement": f"statement {i}", "event_date": date, "date_basis": "stated",
                "event_state": "announced", "direction": direction, "grounding": "passage", "premise_ok": premise_ok,
                "held": held, "in_window": True, "sources": [f"https://ex.com/{i}"],
                "passages": [{"pid": f"E{i}.p{k}", "quote": "q" * 200, "context": "c" * 300, "valid": True}
                             for k in range(n_pass)]}
    pack = {"evidence": [item(1, "confirms", True), item(2, "counters", True), item(3, "rejected", True),
                         item(4, "rejected", False, held="held for review"), item(5, "confirms", False,
                                                                                 held="no passage")]}
    items, stats = c.writer_view(pack)
    assert [x["id"] for x in items] == ["E2", "E1", "E5"]          # premise first, newest first; context last
    assert stats["rejected_omitted"] == 2 and stats["items_sent"] == 3
    # 1,400 chars: two full passages (500 each) fit, then two quotes (200 each) without context.
    assert stats["passages_full"] == 2 and stats["passages_quote_only"] == 2
    e2, e1, e5 = items
    assert all(p.get("context") for p in e2["passages"]) and all(p.get("context_omitted") for p in e1["passages"])
    assert e5["passages"] == [] and e5["passages_omitted"] == 2 and stats["passages_omitted"] == 2
    assert c._evidence_for_model(pack) == items
    # The assess payload states the view to the writer.
    monkeypatch.setattr(c, "WRITER_PASSAGE_CHARS", 10 ** 9)
    full, st = c.writer_view(pack)
    assert st["passages_quote_only"] == 0 and st["passages_full"] == 4 and st["rejected_omitted"] == 2


def test_the_writer_view_fits_the_token_budget_by_stated_cuts(monkeypatch):
    """20 Oct 2026, wiley_pilot: a 525-event scenario's view came to 218,414
    tokens under the character cap alone and the run stopped ("the scenario
    needs a smaller pack"). The view trims itself to the budget: contexts
    first, then passages from the oldest premise items, then the oldest
    context items, then the oldest premise items, each cut counted."""
    from app.services import wiley_assessment_controller as c
    monkeypatch.setattr(c, "WRITER_PASSAGE_CHARS", 10 ** 9)

    def item(i, premise_ok, n_pass=2):
        return {"id": f"E{i:02d}", "statement": f"statement {i}", "event_date": "2026-10-%02d" % (i % 28 + 1),
                "date_basis": "stated", "event_state": "announced", "direction": "confirms", "grounding": "passage",
                "premise_ok": premise_ok, "held": None, "in_window": True, "sources": [f"https://ex.com/{i}"],
                "passages": [{"pid": f"E{i}.p{k}", "quote": "q" * 400, "context": "c" * 800, "valid": True}
                             for k in range(n_pass)]}
    pack = {"evidence": [item(i, True) for i in range(1, 11)] + [item(i, False) for i in range(11, 21)]}
    full, st0 = c.writer_view(pack, token_budget=10 ** 9)
    assert st0["trim"] == [] and st0["passages_full"] == 20 and st0["items_sent"] == 20

    # Budget 1: dropping every context is enough.
    _items, st1 = c.writer_view(pack, token_budget=int(st0["tokens_est"] * 0.5))
    assert [t["step"] for t in st1["trim"]] == ["contexts_dropped"]
    assert st1["passages_full"] == 0 and st1["passages_quote_only"] == 20 and st1["tokens_est"] <= st1["token_budget"]

    # Budget 2: quotes go from the oldest premise items first; newest keep theirs.
    items2, st2 = c.writer_view(pack, token_budget=int(st0["tokens_est"] * 0.38))
    assert [t["step"] for t in st2["trim"]][:2] == ["contexts_dropped", "passages_dropped_oldest_first"]
    newest, oldest = items2[0], [x for x in items2 if x["id"] == "E01"][0]
    assert newest["passages"] and not oldest["passages"] and oldest["passages_omitted"] == 2
    assert 0 < st2["passages_quote_only"] < 20 and st2["trim"][1]["passages"] == 20 - st2["passages_quote_only"]
    assert st2["tokens_est"] <= st2["token_budget"] and st2["items_sent"] == 20

    # Budget 3: context items go (oldest first), then premise items; never below one item.
    items3, st3 = c.writer_view(pack, token_budget=400)
    steps = [t["step"] for t in st3["trim"]]
    assert "context_items_dropped_oldest_first" in steps and "premise_items_dropped_oldest_first" in steps
    assert st3["context_omitted"] == 10 and 1 <= len(items3) == 10 - st3["premise_omitted"] < 10
    assert st3["tokens_est"] <= 400 and items3[0]["id"] == max(x["id"] for x in full[:10])
    # Never below one item, however small the budget.
    items4, st4 = c.writer_view(pack, token_budget=1)
    assert len(items4) == 1 and st4["premise_omitted"] == 9


def test_per_event_limit_lines_and_holds_are_grouped_for_the_writer():
    """20 Oct 2026, wiley_pilot: a 525-event scenario's pack carried 1,952
    per-event limit lines (100,658 tokens) and 635 holds, and the writer
    call could not run. The brief groups them with counts and ids; the
    pack keeps the full lists."""
    from app.services import wiley_assessment_controller as c
    limits = ["brightdata: at most 5 results per query"] + \
        [f"E{i}: a report absorbed it was kept as data, not as evidence (joined_live)" for i in range(1, 61)] + \
        [f"E{i}: a report absorbed it was kept as data, not as evidence (joined_live) — https://ex.com/{i}"
         for i in range(61, 66)] + \
        ["E99: a report contradicts it was kept as data, not as evidence (state announced)",
         "E7's passages were not carried to E8: the source check found the event elsewhere",
         "protocol checker verdict: revise"]
    out = c.writer_limits(limits)
    assert out[0] == "brightdata: at most 5 results per query" and out[1] == "protocol checker verdict: revise"
    # The source URL on a line does not keep it apart from its like.
    assert out[2].startswith("65 events: a report absorbed it was kept as data, not as evidence (joined_live) [E1, E2, ")
    assert out[2].endswith("E40 and 25 more]")
    assert out[3] == "1 events: a report contradicts it was kept as data, not as evidence (state announced) [E99]"
    assert out[4] == "1 events's passages were not carried to E_: the source check found the event elsewhere [E7]"
    holds = [{"id": f"E{i}", "reason": "held for review (source check: contradicts)"} for i in range(50)] + \
        [{"id": "E900", "reason": "no passage"}]
    g = c.writer_holds(holds)
    assert g[0]["events"] == 50 and len(g[0]["ids"]) == 40 and g[0]["more"] == 10
    assert g[1] == {"reason": "no passage", "events": 1, "ids": ["E900"]}
    pack = {"limits": limits, "holds": holds, "protocol": {}}
    brief = c._pack_brief(pack)
    assert brief["limits"] == out and brief["holds"] == g and pack["limits"] == limits


def test_the_evidence_view_leaves_room_for_the_rest_of_the_payload(monkeypatch):
    """20 Oct 2026, wiley_pilot: the view fitted its own budget while the
    brief beside it was 111,000 tokens, and the call could not run. The
    view's budget is what the rest of the payload leaves of the cap."""
    from app.services import wiley_assessment_controller as c
    monkeypatch.setattr(c, "MODEL_CONTEXT_TOKENS", 20000)
    monkeypatch.setattr(c, "WRITER_VIEW_TOKENS", 15000)
    assert c._view_budget({}) <= 15000
    part = {"x": "y" * 8000}  # about 2,000 tokens
    used = c.tokens_estimate(c.canonical_json(part))
    assert c._view_budget(part) == 20000 - used - c._PAYLOAD_HEADROOM_TOKENS
    huge = {"x": "y" * 80000}
    assert c._view_budget(huge) == 5000  # never below the floor
