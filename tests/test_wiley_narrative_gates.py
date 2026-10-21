"""The narrative review's claim gates after the 19 Oct 2026 review.

Only exact checks block in code: a count of a named scenario's evidence
against the canonical count, a baseline written as a measured share of
sources, and a short fixed list of verdict, probability and retired-label
wordings said of the forecast. Meaning (a milestone read as the outcome, a
vote between directions) is left to the judge and the assessment verifier.

These run the real preflight and helpers; no database, no model calls.
"""
import asyncio
from pathlib import Path

import pytest

from app.services import wiley_evidence_state as wes
from app.services import wiley_narrative_review as nr

LQ = "Logical Qubit Transition Reshapes Roadmaps"
TRIGGER = "A second vendor publishing logical-qubit error rates below threshold"


def _scen(name, n_confirm=0, n_counter=0, basis_kind=None, basis_pct=None, assessment=None):
    st = wes.evidence_state(n_confirm, n_counter)
    out = {"name": name, "n_confirm": n_confirm, "n_counter": n_counter, "state": st["state"],
           "status": st["label"], "basis_kind": basis_kind, "basis_pct": basis_pct, "events": []}
    if assessment is not None:
        out["assessment"] = assessment
    return out


def _ready(triggers=(TRIGGER,)):
    return {"state": "ready", "argument": {"triggers": [{"text": t, "evidence_ids": []} for t in triggers]},
            "cite_ids": []}


def _ledger(scen, topic="Quantum", events=()):
    return {topic: {"scenarios": scen, "events": list(events), "historical": [], "tail_risks": []}}


def _topic_seg(text, topic="Quantum"):
    return {"target": f"{topic}.briefing.lede", "topic": topic, "kind": "topic",
            "path": "topic_briefing.lede", "text": text}


def _own_seg(text, name=LQ, path="strategic_imperative", topic="Quantum"):
    return {"target": f"{topic}.scenario[{name}].{path}", "topic": topic, "kind": "verdict", "path": path,
            "scenario_name": name, "scenario_idx": 0, "text": text}


def _errors(seg, scen, claim_only=False):
    out = [f for f in nr.preflight([seg], _ledger(scen)) if f["severity"] == "error"]
    return [f for f in out if f.get("gate") == "claim"] if claim_only else out


PROBE = [_scen(LQ, 11, 2, assessment=_ready()), _scen("Credibility Crisis", 4, 0)]


# ── The review's probe sentences: trigger imperatives and key signals ──

@pytest.mark.parametrize("text", [
    "Commission a quantum-chemistry title once a second vendor demonstrates logical qubits at scale.",
    "Hold the commissioning budget until a vendor's roadmap shows error-corrected processors in commercial use.",
    "Prepare an editorial call for papers when any vendor delivers a fault-tolerant processor to customers.",
])
def test_trigger_imperatives_pass_every_gate(text):
    assert _errors(_own_seg(text), PROBE) == [], text


def test_key_signal_that_restates_a_trigger_passes():
    seg = _own_seg(TRIGGER, path="key_signals[0]")
    assert _errors(seg, PROBE) == []
    # A light paraphrase of the trigger still matches it.
    seg = _own_seg("Second vendor publishes logical-qubit error rates below the threshold", path="key_signals[1]")
    assert _errors(seg, PROBE) == []


def test_key_signal_with_no_event_no_trigger_and_no_watch_is_flagged_as_a_warning():
    # Word overlap is a heuristic: it warns (the judge sees it); it never blocks alone.
    seg = _own_seg("A regional biosimilar manufacturing hub opens", path="key_signals[0]")
    assert _errors(seg, PROBE) == []
    w = [f for f in nr.preflight([seg], _ledger(PROBE)) if f["severity"] == "warning"]
    assert w and w[0]["check"] == "unsupported" and "trigger" in w[0]["finding"]
    assert _errors(_own_seg("Watch: a regional manufacturing hub opening", path="key_signals[0]"), PROBE) == []


def test_trigger_texts_read_text_and_observable():
    sc = _scen(LQ, assessment={"state": "ready", "argument": {"triggers": [
        {"text": "A rival ships", "observable": "a shipping notice"}, "a bare string"]}})
    assert nr._trigger_texts(sc) == ["A rival ships", "a shipping notice", "a bare string"]
    assert nr._trigger_texts(_scen(LQ, assessment={"state": "blocked", "argument": None})) == []
    assert nr._trigger_texts(None) == []


# ── Evidence-quality reasoning and reasoned judgements pass ────────────

@pytest.mark.parametrize("text", [
    "Two of the eleven supporting events come from a single press release, so they are not independent.",
    f"Two of the eleven supporting events for the {LQ} scenario come from a single press release.",
    f"IBM's withdrawal of its 2027 target weakens the case for the {LQ} scenario.",
    "Three of the 13 linked events are holding companies.",
    f"The {LQ} scenario has eleven supporting events, two of them from one press release.",
])
def test_evidence_quality_reasoning_is_not_blocked(text):
    assert _errors(_topic_seg(text), PROBE) == [], text
    assert _errors(_own_seg(text), PROBE, claim_only=True) == [], text


def test_a_wrong_count_of_a_named_scenario_still_blocks():
    f = _errors(_topic_seg(f"The {LQ} scenario drew ten supporting events."), PROBE, claim_only=True)
    assert f and f[0]["check"] == "contradiction" and f"{LQ}: 11" in f[0]["finding"]
    # In the scenario's own imperative the count is held without the name.
    f = _errors(_own_seg("Ten supporting events back this view."), PROBE, claim_only=True)
    assert f and "11" in f[0]["finding"]
    # A sub-count with no total is held, and the fix says how to write a part.
    f = _errors(_topic_seg(f"Only two supporting events for {LQ} are independent."), PROBE, claim_only=True)
    assert f and "N of the M" in f[0]["suggested_fix"]


def test_an_unnamed_count_is_left_to_the_judge():
    assert _errors(_topic_seg("Ten confirming events arrived this quarter."), PROBE, claim_only=True) == []


# ── Sweeps over one direction ──────────────────────────────────────────

def test_sweep_over_no_challenging_observations_reads_the_counts():
    seg = _topic_seg("All scenarios have no challenging observations so far.")
    two_supporting = [_scen("A Scenario Name", 3, 0), _scen("B Scenario Name", 2, 0)]
    assert nr._sweep_findings(seg, two_supporting) == []
    one_challenged = [_scen("A Scenario Name", 3, 0), _scen("B Scenario Name", 2, 1)]
    f = nr._sweep_findings(seg, one_challenged)
    assert f and "B Scenario Name: 1" in f[0]["finding"]
    # The evidence-state sweep still works.
    assert nr._sweep_findings(_topic_seg("All three scenarios have no observations collected."),
                              [_scen("A", 1, 0), _scen("B"), _scen("C")])


# ── The fixed wording list ─────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "With one confirming event, Quantum Advantage is holding.",
    "Quantum Advantage is bearing out this quarter.",
    "The Credibility Crisis scenario is on track.",
    "The forecast has not materialised.",
    "The forecast trajectory is materialising.",
    "The Credibility Crisis is now more likely than at forecast time.",
    "The Credibility Crisis looks increasingly likely.",
    "With 11 supporting observations, the Credibility Crisis is well supported.",
    "Quantum Advantage was rated 70% likely at forecast time.",
    "The Credibility Crisis has been vindicated.",
    "Of 5 scenarios: 2 too early, 2 unconfirmed, 1 holding.",
    "The two scenarios remain too early for direct confirmation.",
])
def test_banned_list_blocks_verdicts_probabilities_and_labels(text):
    scen = [_scen("Quantum Advantage", 1, 0), _scen("Credibility Crisis", 11, 1)]
    f = nr._banned_word_findings(_topic_seg(text), scen)
    assert f and f[0]["check"] == "count verdict" and f[0]["severity"] == "error", text


@pytest.mark.parametrize("text", [
    "IBM announced a 1,000-qubit processor on 1 October.",
    "Quantum Advantage has one supporting observation and no challenging ones; the search is incomplete.",
    "IBM's processor milestone keeps its 2029 roadmap on track.",
    "The forecast is neither validated nor challenged right now.",
    "At present, the expected forecast trajectory cannot be confirmed or refuted.",
    "Whether the Credibility Crisis becomes more likely depends on the March ruling.",
    "The Edinburgh result is at odds with the Credibility Crisis framing.",
    "Congress is likely to cut the NSF budget again in March.",
    "Google confirmed quantum advantage on a benchmark.",
    "Edinburgh researchers refuted Quantum Advantage claims for random circuit sampling.",
    "IBM holds 30 patents in this field.",
    "Hybrid Models Gaining Traction has ten supporting observations and no challenging ones.",
    "Retractions at holding companies rose this quarter.",
    "Hold the budget until the scenario is borne out by a second vendor.",
])
def test_banned_list_passes_descriptions_conditions_and_reports(text):
    scen = [_scen("Quantum Advantage", 1, 0), _scen("Credibility Crisis", 11, 1),
            _scen("Hybrid Models Gaining Traction", 10, 0)]
    assert nr._banned_word_findings(_topic_seg(text), scen) == [], text


def test_own_scenario_segment_reads_it_as_the_scenario():
    assert nr._banned_word_findings(_own_seg("It is on track."), PROBE, own_scenario=LQ)
    assert nr._banned_word_findings(_own_seg("It is on track."), PROBE) == []


def test_topic_name_as_subject_is_the_forecast():
    seg = _topic_seg("The patent cliff is materialising on schedule.", topic="Patent Cliffs")
    assert nr._banned_word_findings(seg, [_scen("Revenue Concentration Risk", 10, 0)])


@pytest.mark.parametrize("text", [
    # Meaning, not wording: the judge and the verifier read these.
    "Google's Willow chip marks the arrival of Quantum Advantage.",
    "The new processor delivers Quantum Advantage.",
    "Supporting observations for the Credibility Crisis outnumber challenging ones.",
    "With eleven confirming events, Quantum Advantage is gaining momentum.",
])
def test_meaning_judgements_are_not_claim_gates(text):
    scen = [_scen("Quantum Advantage", 11, 0), _scen("Credibility Crisis", 11, 1)]
    assert _errors(_topic_seg(text), scen, claim_only=True) == [], text


def test_controller_flags_every_core_word_the_review_blocks():
    """An argument statement the controller passes must pass the review once
    a writer copies it. For the shared core list the controller's check (any
    sentence whose subject is the forecast) matches the review's, so each
    review block below is a controller block.
    The review's extra forms (materialised / materialising, "holds with /
    firm / true", "bearing out") are not in the controller's list yet."""
    from app.services.wiley_assessment_controller import wording_problems
    name = "Credibility Crisis"
    for text in ("The Credibility Crisis is holding.", "The Credibility Crisis scenario is on track.",
                 "The Credibility Crisis is now more likely.",
                 "The Credibility Crisis is borne out.", "The Credibility Crisis remains in doubt.",
                 "The Credibility Crisis is well supported.", "The Credibility Crisis is rated 70% likely.",
                 "The Credibility Crisis has been vindicated.", "The Credibility Crisis is playing out."):
        assert nr.banned_wording(text, [name]), text
        assert wording_problems(text, name), text


# ── Invented evidence ids block ────────────────────────────────────────

def _items_with_ids(topic_ids, imperative_ids):
    import json
    return [({"topic": "Quantum", "id": 1,
              "summary": {"strategic_recommendations": [{"headline": "Pilot X", "evidence_ids": topic_ids}]},
              "scenario_verdicts": [{"scenario_idx": 0, "scenario_title": LQ,
                                     "top_articles": {"deck_info": {"deck_scenario_name": LQ}},
                                     "synthesis": json.dumps({"strategic_imperative": "Hold.",
                                                              "evidence_ids": imperative_ids})}]},
             None, None)]


def _assessments(ids):
    # The stored shape on wiley_pilot (payload.scenario_assessments).
    return {"Quantum": {LQ: {"terminal_state": "ready", "assessment_version": "v1",
                             "argument": {"what_changed": [{"text": "A change.", "evidence_ids": ids}]}}}}


def test_invented_evidence_ids_block_as_claim_errors():
    items = _items_with_ids(["E1"], ["E1"])
    assert nr._citation_findings(items, {}, _assessments(["E1"])) == []
    items = _items_with_ids(["E1", "E99"], ["E7"])
    f = nr._citation_findings(items, {"strategic_overview": "x", "cross_cutting_themes": [{"evidence_ids": ["E5"]}]},
                              _assessments(["E1"]))
    by_target = {x["target"]: x for x in f}
    assert set(by_target) == {"Quantum.strategic_recommendations", f"Quantum.scenario[{LQ}].imperative",
                              "bundle.cross_cutting_themes"}
    assert all(x["gate"] == "claim" and x["severity"] == "error" for x in f)
    assert "E99" in by_target["Quantum.strategic_recommendations"]["finding"]
    assert nr._blocking_messages(f, {})


def test_a_blocked_assessment_has_no_ids_to_cite():
    items = _items_with_ids(["E1"], [])
    blocked = {"Quantum": {LQ: {"terminal_state": "blocked", "argument": None, "reasons": ["no evidence"]}}}
    assert nr._citation_findings(items, {}, blocked)


# ── Stored findings keep every error ───────────────────────────────────

def test_stored_findings_keep_every_error_first():
    findings = [{"severity": "warning", "n": i} for i in range(60)] + [{"severity": "error", "n": i} for i in range(30)]
    kept = nr._stored_findings(findings)
    assert len(kept) == 80 and sum(1 for f in kept if f["severity"] == "error") == 30
    assert all(f["severity"] == "error" for f in kept[:30])
    many = [{"severity": "error"}] * 120
    assert len(nr._stored_findings(many)) == 120


# ── Prompts ────────────────────────────────────────────────────────────

AGENTS = Path(__file__).resolve().parents[1] / "data" / "auspex" / "agents"


def _model(name):
    import re
    return re.search(r"^  model: (\S+)", (AGENTS / f"{name}.md").read_text(), re.M).group(1)


def test_judges_run_on_opus_and_writers_on_sonnet_5_5():
    assert _model("wiley_narrative_judge_agent") == "claude-opus-5"
    assert _model("wiley_reviewer_agent") == "claude-opus-5"
    for name in ("wiley_repair_agent", "wiley_display_agent", "wiley_briefing_agent", "wiley_recs_agent",
                 "wiley_next_steps_agent", "wiley_exec_summary_agent", "wiley_cross_topic_agent",
                 "wiley_expert_commentary_agent"):
        assert _model(name) == "claude-sonnet-5-5", name


def test_writer_prompts_never_guess_search_timing():
    for name in ("briefing", "recs", "next_steps", "exec_summary", "cross_topic"):
        text = (AGENTS / f"wiley_{name}_agent.md").read_text()
        assert "treat it as\n  retrospective" not in text and "say nothing about\n  when the search ran" in text, name


def test_reviewer_makes_an_invented_id_an_error_and_drops_writer_instructions():
    text = (AGENTS / "wiley_reviewer_agent.md").read_text()
    block = text[text.index("## Verified assessment"):]
    assert "is a `warning`" not in block and "An invented id passes for provenance" in block
    assert "write from `assessment.argument`" not in block and "on the item you write" not in block


def test_display_prompt_version_moved_with_its_rules():
    assert "version: 1.0.4" in (AGENTS / "wiley_display_agent.md").read_text()


def test_review_runs_with_a_trigger_signal_end_to_end(monkeypatch):
    """preflight + quote-gated judge merge on a ledger built by _ledger's
    real agent view: a trigger key signal and a trigger imperative leave the
    review clear."""
    seg_sig = _own_seg(TRIGGER, path="key_signals[0]")
    seg_imp = _own_seg("Commission a title once a second vendor demonstrates logical qubits at scale.")
    ledger = _ledger(PROBE)
    pre = nr.preflight([seg_sig, seg_imp], ledger)
    merged = nr._merge(pre, [], [], scen_all=PROBE)
    assert [f for f in merged if f["severity"] == "error"] == []
    agent = nr._agent_ledger(ledger)
    assert agent["Quantum"]["scenarios"][0]["assessment"]["argument"]["triggers"][0]["text"] == TRIGGER
    assert asyncio.iscoroutinefunction(nr.review_and_repair)


# ── Meaning is the judge's: the phrase layer is gone ───────────────────

EVIDENCE_REASONING = [
    "Vendor press releases are driving the supporting count, so the evidence says more about marketing than adoption.",
    "Roadmap announcements are outpacing independent replication, which weakens the supporting evidence.",
]


@pytest.mark.parametrize("text", EVIDENCE_REASONING)
def test_evidence_reasoning_raises_nothing(text):
    assert nr.preflight([_topic_seg(text)], _ledger(PROBE)) == []
    seg = {"target": "bundle.strategic_overview", "kind": "bundle", "path": "strategic_overview", "text": text}
    assert nr.preflight([seg], _ledger(PROBE)) == []


def test_type_count_and_historical_overlap_no_longer_block():
    """The old token-overlap checks raised errors on 'ten agreements' for a
    ledger of launches and on any sentence sharing words with a historical
    row. Both were meaning checks; the judge owns them now."""
    ev = [{"actor": "IBM", "action": "launched", "subject": f"processor {i}", "date": "2026-10-01"} for i in range(11)]
    scen = [dict(_scen(LQ, 11, 2), events=ev), _scen("Credibility Crisis", 4, 0)]
    led = _ledger(scen, events=ev)
    led["Quantum"]["historical"] = [{"actor": "National Institutes Health", "action": "terminated",
                                    "subject": "Alzheimer kidney disease grants", "date": "2026-06-01"}]
    text = "IBM signed eleven agreements, and NIH terminated Alzheimer kidney disease grants."
    errs = [f for f in nr.preflight([_topic_seg(text)], led) if f["severity"] == "error"]
    assert [f for f in errs if f["check"] in ("state", "window")] == [], errs
    assert not hasattr(nr, "_type_count_findings") and not hasattr(nr, "_historical_findings")
    assert not hasattr(nr, "_judge_hints") and not hasattr(nr, "_advisory")


def test_judge_payload_carries_no_hints(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    seen = {}

    async def fake_call(name, payload):
        seen.update(payload)
        return {"findings": []}
    monkeypatch.setattr(sup, "_call_agent", fake_call)
    seg = _topic_seg(EVIDENCE_REASONING[0])
    asyncio.run(nr.judge([seg], _ledger(PROBE), {}))
    assert "hints" not in seen and seen["segments"][0]["text"] == EVIDENCE_REASONING[0]
    assert "hints" not in (AGENTS / "wiley_narrative_judge_agent.md").read_text()


# ── Counts are held per scenario, parts to their whole ─────────────────

CC = "Credibility Crisis Deepens"
TWO = [_scen(LQ, 11, 2), _scen(CC, 4, 0)]


@pytest.mark.parametrize("text", [
    f"{LQ} drew eleven supporting events, and {CC} drew nine supporting events.",
    f"{CC} drew nine supporting events, and {LQ} drew eleven supporting events.",
])
def test_right_count_for_one_scenario_does_not_cover_another(text):
    for seg in (_topic_seg(text), {"target": "bundle.strategic_overview", "kind": "bundle",
                                   "path": "strategic_overview", "text": text}):
        f = [x for x in nr.preflight([seg], _ledger(TWO)) if x.get("gate") == "claim"]
        assert f and f[0]["check"] == "contradiction" and f"{CC}: 4" in f[0]["finding"], (text, f)


@pytest.mark.parametrize("text", [
    f"Fifteen of the eleven supporting events for {LQ} came from IBM.",
    f"Fifteen of the {LQ} scenario's supporting events came from IBM.",
    f"Three of the {LQ} scenario's challenging events came from IBM.",
    f"Two of the nine supporting events for {LQ} come from one release.",
])
def test_part_larger_than_its_whole_or_wrong_whole_blocks(text):
    assert _errors(_topic_seg(text), TWO, claim_only=True), text


@pytest.mark.parametrize("text", [
    f"Two of the eleven supporting events for {LQ} come from a single press release, so they are not independent.",
    f"Eleven of the {LQ} scenario's supporting events are vendor claims.",
    f"{LQ} drew eleven supporting events, two of them from IBM.",
    f"{LQ} drew eleven supporting events and {CC} drew four supporting events.",
])
def test_true_parts_and_counts_pass(text):
    assert _errors(_topic_seg(text), TWO) == [], text


# ── Time words are not conditions ───────────────────────────────────────

# 19 Oct 2026 (lead decision): the gate keeps no time-clause layer. A
# trigger word earlier in the sentence ("when") lets the verdict word pass,
# and the judge reads the meaning. "Since", "after" and "before" are plain
# time words, not triggers, so those forms block (review 3).
@pytest.mark.parametrize("text", [
    f"When IBM shipped its chip the {CC} scenario was borne out.",
])
def test_time_clause_is_left_to_the_judge(text):
    assert nr.banned_wording(text, [LQ, CC]) == [], text


@pytest.mark.parametrize("text", [
    f"Since IBM's October launch the {CC} scenario is on track.",
    f"After IBM's October launch the {CC} scenario is on track.",
    f"Before IBM's October launch the {CC} scenario was on track.",
])
def test_since_clause_still_blocks_a_verdict(text):
    f = _errors(_topic_seg(text), TWO, claim_only=True)
    assert f and f[0]["check"] == "count verdict", text


@pytest.mark.parametrize("text", [
    f"Prepare a call for papers when the {CC} scenario is borne out.",
    f"We will know when the {CC} scenario is borne out.",
    f"Hold the budget until the {LQ} scenario is borne out.",
    f"If the {LQ} scenario is borne out, commission a title.",
])
def test_real_conditions_still_pass(text):
    assert nr.banned_wording(text, [LQ, CC]) == [], text


def test_geography_checker_is_on_bedrock_opus():
    txt = (AGENTS / "wiley_geography_agent.md").read_text()
    assert "model: claude-opus-5\n" in txt and "gpt-" not in txt


def test_judge_owns_meaning_errors():
    """A quote-gated judge 'causal' error stands even where no phrase check
    fired; a judge 'figure' error the preflight passed stays advisory."""
    text = "Patent expiries are forcing publishers to restructure."
    seg = _topic_seg(text)
    jud = nr._quote_gate([{"target": seg["target"], "severity": "error", "check": "causal",
                           "claim_status": "absent", "claim_text": text, "finding": "No event states the link."},
                          {"target": seg["target"], "severity": "error", "check": "figure",
                           "claim_status": "false", "claim_text": text, "finding": "x"}], [seg])
    merged = nr._merge([], jud, [], scen_all=PROBE)
    by_check = {f["check"]: f["severity"] for f in merged}
    assert by_check == {"causal": "error", "figure": "warning"}


# ── A bare "holds" is a description, "holds with" a verdict ────────────

def test_bare_holds_is_not_a_verdict():
    assert _errors(_topic_seg(f"The {LQ} scenario holds eleven supporting observations, but nine trace back to IBM."),
                   PROBE) == []
    assert _errors(_own_seg("It holds eleven supporting observations, nine from IBM."), PROBE) == []
    f = _errors(_topic_seg(f"The {LQ} scenario holds with eleven supporting observations."), PROBE, claim_only=True)
    assert f and f[0]["check"] == "count verdict"


def test_key_signal_paraphrase_matches_trigger_by_stem():
    seg = _own_seg("Rival vendors disclose logical error rates under the threshold", path="key_signals[0]")
    assert _errors(seg, PROBE) == []
