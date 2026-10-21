"""Review round 6 (19 Oct 2026), group E: narrative review and prompts.

The tests run the real gate, ledger and judge code. Only the model call
and the evidence-state projection are faked.
"""
import asyncio
import re
from pathlib import Path

import pytest

from app.services import wiley_narrative_review as nr

AGENTS = Path(__file__).resolve().parents[1] / "data" / "auspex" / "agents"
LQ = "Logical Qubit Transition"
SCEN = [{"name": LQ, "basis_kind": "model_estimate", "basis_pct": 65, "n_confirm": 3, "n_counter": 1}]


def _read(name):
    return (AGENTS / f"{name}.md").read_text()


def _share(text, scen=SCEN):
    return [f["check"] for f in nr._measured_share_findings({"target": "t", "text": text}, scen)]


# ── Measured share: the framing word must sit in the share's own clause ──

@pytest.mark.parametrize("text", [
    "Nature reported that 2% of articles contained fabricated citations, more than expected.",
    "Most analysts expect IBM to deliver logical qubits by 2027, which bears on the Logical Qubit Transition.",
])
def test_a_reported_figure_is_not_a_measured_share(text):
    assert _share(text) == [], text


@pytest.mark.parametrize("text", [
    "65% of sources expected the Logical Qubit Transition.",
    "Most analysts expected the Logical Qubit Transition to arrive by 2027.",
    "At forecast time 65% of sources framed this as likely.",
    "The Logical Qubit Transition had a 65% consensus.",
    # A comma-set aside does not hide the framing or the name (recheck).
    "Some 65% of sources, according to the baseline, anticipated the Logical Qubit Transition.",
])
def test_a_baseline_written_as_a_share_of_sources_still_blocks(text):
    assert _share(text) == ["measured share"], text


def test_a_measured_share_passes_when_the_ledger_has_one():
    scen = [dict(SCEN[0], basis_kind="measured_source_share")]
    assert _share("65% of sources expected the Logical Qubit Transition.", scen) == []


# ── Probability: a source's own per-cent chance ──────────────────────────

def test_a_source_s_per_cent_chance_passes():
    assert nr.banned_wording("Gartner put a 30% chance on a quantum winter before 2028.", [LQ]) == []


@pytest.mark.parametrize("text", [
    "Gartner put a 30% chance on the Logical Qubit Transition.",   # names our scenario
    "We put a 70% chance on a quantum winter.",                      # ours
    "There is a 70% chance of a quantum winter.",                    # unattributed
    "Analysts said the scenario has a 70% chance.",                  # names "the scenario"
    # Our own work as the subject of put/gave is not a source (recheck).
    "The assessment puts a 70% chance on a quantum winter before 2028.",
    "This quarter's evidence puts a 60% chance on a quantum winter.",
    "The evidence gives a 60% chance that IBM ships logical qubits by 2027.",
])
def test_a_per_cent_chance_about_our_forecast_or_unattributed_blocks(text):
    assert any("probability" in w for w in nr.banned_wording(text, [LQ])), text


# ── Modals: "should be on track" is a verdict ────────────────────────────

@pytest.mark.parametrize("text", [
    "The scenario should be on track by Q2.",
    "The Logical Qubit Transition will be borne out by 2027.",
    "The forecast may be likely by year end.",
])
def test_a_verdict_after_a_modal_blocks(text):
    assert nr.banned_wording(text, [LQ]), text


@pytest.mark.parametrize("text", [
    "Track whether the scenario will be on track by Q2.",
    "Commission the title once the scenario is borne out.",
    "IBM is likely to ship the chip in 2027.",
])
def test_triggers_and_plain_likely_still_pass(text):
    assert nr.banned_wording(text, [LQ]) == [], text


# ── Trigger words still pass ────────────────────────────────────────────

@pytest.mark.parametrize("text", [
    "Prepare a budget call when the scenario is borne out.",
    "When the scenario is on track, raise the budget.",
    "If the scenario was on track, the vendors would say so.",
])
def test_when_and_if_triggers_still_pass(text):
    assert nr.banned_wording(text, [LQ]) == [], text


def test_two_own_subject_names_do_not_collide():
    # The banned-word subject stays a pattern string; the source check has
    # its own compiled name.
    assert isinstance(nr._OWN_SUBJECT, str)
    assert nr._banned_patterns(nr._OWN_SUBJECT)
    assert nr._OUR_WORK_SUBJECT.fullmatch("assessment")
    assert nr._outside_source("Gartner's model") and not nr._outside_source("the assessment")


# ── Ledger: the writer brief's own marks are kept ────────────────────────

def _ledger(monkeypatch, brief_events, rows):
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_evidence_state as es

    def payload(a, named_events=None, coverage=None):
        return {"scenarios": [{"name": LQ, "events": [dict(e) for e in brief_events]}]}
    monkeypatch.setattr(sup, "_topic_data_payload", payload)
    monkeypatch.setattr(es, "scenario_rows", lambda items, ev, cov: [])
    led = nr._ledger([({"topic": "Quantum", "summary": {}}, None, None)], {"Quantum": rows})
    return led["Quantum"]["scenarios"][0]["events"]


ANALYST = {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "event_date": "2026-10-02",
           "origin": "manual", "retrieval": None, "requires_review": False}
SUMMARY = {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "event_date": "2026-10-02",
           "origin": "auto", "retrieval": None, "requires_review": False}


def test_a_summary_only_brief_event_is_not_promoted_by_a_checked_twin(monkeypatch):
    brief = [{"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "date": "2026-10-02",
              "grounding": "summary_only", "premise_ok": False}]
    evs = _ledger(monkeypatch, brief, [ANALYST, SUMMARY])
    assert evs[0]["premise_ok"] is False and evs[0]["grounding"] == "summary_only"


def test_an_unmarked_brief_event_takes_the_weakest_of_its_same_key_rows(monkeypatch):
    brief = [{"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "date": "2026-10-02"}]
    assert _ledger(monkeypatch, brief, [ANALYST, SUMMARY])[0]["premise_ok"] is False
    assert _ledger(monkeypatch, brief, [SUMMARY, ANALYST])[0]["premise_ok"] is False
    assert _ledger(monkeypatch, brief, [ANALYST])[0]["premise_ok"] is True


# ── Judge: one call per topic and one for the bundle ─────────────────────

LEDGER = {"Quantum": {"scenarios": [], "events": []}, "Patents": {"scenarios": [], "events": []}}
SEGS = [{"target": "Quantum.briefing.lede", "topic": "Quantum", "text": "Quantum prose here."},
        {"target": "Patents.briefing.lede", "topic": "Patents", "text": "Patent prose here."},
        {"target": "strategic_overview", "topic": None, "text": "Overview prose here."}]


def test_judge_calls_once_per_topic_with_that_topic_s_ledger(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    calls = []

    async def fake(name, payload):
        calls.append(payload)
        s = payload["segments"][0]
        return {"findings": [{"target": s["target"], "severity": "error", "claim_status": "false",
                              "check": "state", "claim_text": s["text"], "finding": "bad"},
                             # A quote from another group's segment is dropped by the quote gate.
                             {"target": "x", "severity": "error", "claim_status": "false",
                              "check": "state", "claim_text": "Overview prose here.", "finding": "stray"}]}
    monkeypatch.setattr(sup, "_call_agent", fake)
    out = asyncio.run(nr.judge(SEGS, LEDGER, {}))
    assert len(calls) == 3
    by_targets = {tuple(s["target"] for s in c["segments"]): set(c["ledger"]) for c in calls}
    assert by_targets[("Quantum.briefing.lede",)] == {"Quantum"}
    assert by_targets[("Patents.briefing.lede",)] == {"Patents"}
    assert by_targets[("strategic_overview",)] == {"Quantum", "Patents"}
    assert sorted(f["target"] for f in out if f["finding"] == "bad") == sorted(s["target"] for s in SEGS)
    # The stray quote survives only in the bundle call, where the overview is.
    assert [f["target"] for f in out if f["finding"] == "stray"] == ["strategic_overview"]


def test_one_failed_topic_call_blocks_without_losing_the_others(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup

    async def fake(name, payload):
        s = payload["segments"][0]
        if s["topic"] == "Patents":
            return {}
        return {"findings": [{"target": s["target"], "severity": "error", "claim_status": "false",
                              "check": "state", "claim_text": s["text"], "finding": "bad"}]}
    monkeypatch.setattr(sup, "_call_agent", fake)
    out = asyncio.run(nr.judge(SEGS, LEDGER, {}))
    failed = [f for f in out if f["check"] == "review_failed"]
    assert len(failed) == 1 and "for Patents" in failed[0]["finding"]
    assert {f["target"] for f in out if f["finding"] == "bad"} == {"Quantum.briefing.lede", "strategic_overview"}


# ── Prompts ──────────────────────────────────────────────────────────────

def test_judge_prompt_lists_errors_first_and_has_room():
    text = _read("wiley_narrative_judge_agent")
    assert "placebo" not in text
    assert "List every `error` before any `warning`" in text
    assert int(re.search(r"max_tokens: (\d+)", text).group(1)) >= 16000


def test_writer_prompts_drop_fields_they_no_longer_get():
    for name in ("wiley_briefing_agent", "wiley_recs_agent", "wiley_next_steps_agent",
                 "wiley_cross_topic_agent", "wiley_exec_summary_agent"):
        text = _read(name)
        assert "original_consensus_pct" not in text, name
        assert "confirmation Δ" not in text, name
    exec_ = _read("wiley_exec_summary_agent")
    assert "14 to 114" not in exec_
    assert "and `top_black_swan`" in exec_


def test_repair_keeps_a_historical_development_as_labelled_context():
    text = _read("wiley_repair_agent")
    assert "earlier context" in text and "marks `historical`, or one no longer in the\n  ledger, leaves" not in text


def test_protocol_faithfulness_covers_components_and_conditions():
    writer = _read("wiley_evidence_protocol_agent")
    assert "Faithfulness covers every part you write" in writer
    assert "never becomes a component" in writer
    checker = _read("wiley_evidence_protocol_checker_agent")
    assert "a condition's `text` claims more than its component" in checker


# ── Recheck: other outside sources still pass ────────────────────────────

@pytest.mark.parametrize("text", [
    "Gartner's model puts a 30% chance on a quantum winter before 2028.",
    "According to Gartner, there is a 30% chance of a quantum winter.",
    "Analysts gave a 40% chance that IBM ships logical qubits by 2027.",
])
def test_an_outside_source_s_per_cent_chance_still_passes(text):
    assert nr.banned_wording(text, [LQ]) == [], text


# ── Recheck: a source's share of a count is not the scenario's total ─────

def _counts(text, scen=SCEN):
    return [f["severity"] for f in nr._event_count_findings({"target": "t", "text": text}, scen)]


@pytest.mark.parametrize("text", [
    "The Logical Qubit Transition has two confirming events from IBM and one from Quantinuum.",
    "Two confirming events for the Logical Qubit Transition come from IBM.",
    "Of the Logical Qubit Transition's confirming events, two come from IBM.",
])
def test_a_source_subset_of_the_count_passes(text):
    assert _counts(text) == [], text


@pytest.mark.parametrize("text", [
    "The Logical Qubit Transition drew two confirming events.",
    "The Logical Qubit Transition drew nine confirming events from IBM.",   # larger than the count
    "The Logical Qubit Transition drew two confirming events by June.",     # a date, not a source
])
def test_a_wrong_total_still_blocks(text):
    assert _counts(text) == ["error"], text


def test_an_aside_does_not_join_a_reported_figure_to_the_next_clause():
    # One comma is a clause end, not an aside.
    assert _share("Nature reported that 2% of articles contained fabricated citations, more than expected.") == []


def test_ledger_events_are_bounded_to_what_the_prose_refers_to_plus_the_newest(monkeypatch):
    """20 Oct 2026: a five-assessment topic's ledger ran to 733,000 tokens
    and claude-opus-5 refused the judge's call, so no sentence was checked.
    The judge gets every event the prose names or quotes a figure from,
    then the newest up to the cap, and is told how many were left out."""
    from app.services import wiley_narrative_review as nr
    monkeypatch.setattr(nr, "LEDGER_EVENTS_CAP", 4)
    evs = [{"actor": f"Vendor {i}", "action": "announced", "subject": f"thing {i}", "date": f"2026-10-{i:02d}",
            "magnitude": None} for i in range(1, 11)]
    evs[1]["magnitude"] = "440,000 USD"           # a figure the prose quotes
    evs[2]["actor"] = "IonQ"                       # an actor the prose names
    texts = ["IonQ opened a centre. The programme cost 440,000 last quarter."]
    out, omitted = nr.events_for_prose(evs, texts)
    assert omitted == 6 and len(out) == 4
    assert out[0]["actor"] == "IonQ" and out[1]["actor"] == "Vendor 2"      # mentioned first, newest first
    assert [e["date"] for e in out[2:]] == ["2026-10-10", "2026-10-09"]      # then the newest
    small, none_left = nr.events_for_prose(evs[:3], texts)
    assert none_left == 0 and len(small) == 3
    ledger = {"T": {"events": evs, "scenarios": [{"name": "S", "events": evs[:6]}]}}
    b = nr._bounded_ledger(ledger, texts)
    assert b["T"]["events_omitted"] == 6 and "6 of 10 events are not listed" in b["T"]["events_note"]
    assert b["T"]["scenarios"][0]["events_omitted"] == 2 and len(b["T"]["scenarios"][0]["events"]) == 4
    assert ledger["T"]["events"] is evs  # the ledger itself is untouched
