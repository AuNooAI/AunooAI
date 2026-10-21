"""Review round 3 (19 Oct 2026), group E: narrative review and prompts.

The tests run the real review code. Only the database and the model calls
are faked, and the fakes keep what was written so a later round reads it
back. Row shapes follow wiley_pilot (SELECT on 19 Oct 2026): Q4 2026 has
317 'auto' and 4 'manual' event rows, and retrieval is NULL on all of them.
"""
import asyncio
import inspect
import json
from pathlib import Path

import pytest

from app.services import wiley_narrative_review as nr

AGENTS = Path(__file__).resolve().parents[1] / "data" / "auspex" / "agents"
WRITERS = ("briefing", "recs", "next_steps", "exec_summary", "cross_topic", "expert_commentary")
LQ = "Logical Qubit Transition Reshapes Roadmaps"
AID = "f91fbefb-119e-49c7-9f79-e38ff1748595"


def _read(name):
    return (AGENTS / f"{name}.md").read_text()


# ── 1. The judge and the writers rule on premise_ok ─────────────────────

def _ledger_for(rows, monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_evidence_state as es

    def fake_payload(a, named_events=None, coverage=None):
        return {"scenarios": [{"name": LQ, "events": [
            {"actor": r["actor"], "action": r["action"], "subject": r["subject"],
             "date": str(r["event_date"]), "direction": "confirms"} for r in rows]}]}
    monkeypatch.setattr(sup, "_topic_data_payload", fake_payload)
    monkeypatch.setattr(es, "scenario_rows", lambda items, ev, cov: [])
    return nr._ledger([({"topic": "Quantum", "summary": {}}, None, None)], {"Quantum": rows})


def test_judge_gets_premise_ok_false_for_a_contradicted_passage_and_true_for_an_analyst_row(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    contradicted = {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "event_date": "2026-10-02",
                    "origin": "auto", "retrieval": json.dumps({"grounding": "passage",
                                                               "source_check": {"verdict": "contradicts"}})}
    manual = {"actor": "Wiley", "action": "paused", "subject": "quantum title", "event_date": "2026-10-05",
              "origin": "manual", "retrieval": None, "requires_review": False}
    led = _ledger_for([contradicted, manual], monkeypatch)
    seen = {}

    async def fake_call(name, payload):
        seen[name] = payload
        return {"findings": []}
    monkeypatch.setattr(sup, "_call_agent", fake_call)
    asyncio.run(nr.judge([{"target": "Quantum.briefing.lede", "topic": "Quantum", "text": "Prose."}], led, {}))
    evs = seen["wiley_narrative_judge_agent"]["ledger"]["Quantum"]["events"]
    by_actor = {e["actor"]: e for e in evs}
    assert by_actor["IBM"]["grounding"] == "passage" and by_actor["IBM"]["premise_ok"] is False
    assert by_actor["Wiley"]["grounding"] == "analyst" and by_actor["Wiley"]["premise_ok"] is True
    scen_evs = seen["wiley_narrative_judge_agent"]["ledger"]["Quantum"]["scenarios"][0]["events"]
    assert {e["actor"]: e["premise_ok"] for e in scen_evs} == {"IBM": False, "Wiley": True}


def test_prompts_rule_on_premise_ok_not_the_raw_mark():
    judge = _read("wiley_narrative_judge_agent")
    assert "Only `passage` means the event was checked" not in judge
    assert "Rule on `premise_ok`" in judge and "an analyst entered" in judge
    assert "event whose `grounding` is not `passage`" not in judge
    repair = _read("wiley_repair_agent")
    assert "`grounding` is not `passage`" not in repair and "Read `premise_ok`, not `grounding`" in repair
    for n in WRITERS:
        text = _read(f"wiley_{n}_agent")
        assert "checked fact only when its `premise_ok` is true" in text, n
        assert "or an analyst entered it" in text, n
    assert "GROUND TRUTH" not in _read("wiley_briefing_agent")


# ── 3. Reported speech never hides a verdict on a named scenario ───────

@pytest.mark.parametrize("text", [
    f"{LQ} is on track, as IBM expected.",
    f"{LQ} is holding, analysts said.",
    f"{LQ} is 70% likely, according to our estimate.",
])
def test_reporting_verb_does_not_exempt_a_named_scenario(text):
    assert nr.banned_wording(text, [LQ]), text


def test_a_source_verdict_on_something_else_still_passes():
    assert nr.banned_wording("Analysts said the IBM roadmap is on track.", [LQ]) == []


# ── 4. A revert also restores the in-memory text ────────────────────────

class _Facade:
    """The saved brief, updated by every write so the next round reads it."""

    def __init__(self, overview):
        self.synth = {"cadence": "quarterly", "period_label": "Q4 2026", "topics": json.dumps(["Quantum"]),
                      "locked_keys": [], "payload": {"strategic_overview": overview}}
        self.overview_writes = []

    def _fetchone_with_rollback(self, stmt, params=None, operation_name="", mappings=False):
        return json.loads(json.dumps(self.synth))

    def _fetchall_with_rollback(self, *a, **k):
        return []

    def _execute_with_rollback(self, *a, **k):
        pass

    def patch_topic_summary_field(self, **kw):
        pass

    def patch_brief_field(self, c, p, *, path, value, edited_by=None, lock=None):
        if path == "strategic_overview":
            self.overview_writes.append((value, edited_by))
            self.synth["payload"]["strategic_overview"] = value


class _DB:
    def __init__(self, facade):
        self.facade = facade


S0 = "Vendors have reached the goal."
S1 = "Vendors have reached the goal already."
S2 = "Vendors have reached the goal for good."
ERRORS = {S0: 1, S1: 2, S2: 3}


def _env(monkeypatch, facade, repair_out):
    import app.database as dbm
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_delivery_service as wds
    import app.services.wiley_evidence_gates as gates
    monkeypatch.setattr(dbm, "get_database_instance", lambda: _DB(facade))
    monkeypatch.setattr(sup, "_organisation_context", lambda: {})
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic",
                        lambda db, n: {"id": AID, "topic": n, "summary": {}, "scenario_verdicts": []})
    monkeypatch.setattr(sup, "_topic_data_payload", lambda a, named_events=None, coverage=None: {"scenarios": []})
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)
    monkeypatch.setattr(gates, "_load_events", lambda c, p: ({}, set()))

    async def no_eos(items):
        return {}
    monkeypatch.setattr(wds, "_ensure_eos_for_bundle", no_eos)

    async def fake_actx(db, c, p, items):
        return {"assessments": {}, "stale": {}}
    monkeypatch.setattr(sup, "_assessment_context", fake_actx)
    sent_to_repair = []

    async def fake_call(name, payload):
        if name == "wiley_narrative_judge_agent":
            out = []
            for s in payload["segments"]:
                for i in range(ERRORS.get(s["text"], 0)):
                    out.append({"target": s["target"], "severity": "error", "check": f"state{i}",
                                "claim_status": "false", "claim_text": s["text"], "finding": f"bad {i}"})
            return {"findings": out}
        if name == "wiley_repair_agent":
            seg = payload["segments"][0]
            sent_to_repair.append(seg["text"])
            return {"segments": [{"target": seg["target"], "text": repair_out[len(sent_to_repair) - 1]}]}
        return {}
    monkeypatch.setattr(sup, "_call_agent", fake_call)
    return sent_to_repair


def test_revert_restores_the_text_the_next_repair_and_snapshot_use(monkeypatch):
    facade = _Facade(S0)
    sent = _env(monkeypatch, facade, [S1, S2])

    async def no_displays(*a, **k):
        return []
    monkeypatch.setattr(nr, "finish_displays", no_displays)
    res = asyncio.run(nr.review_and_repair("quarterly", "Q4 2026", max_rounds=2))
    # Round 2 repairs the restored S0, not the reverted S1.
    assert sent == [S0, S0]
    # The worse S2 is reverted to S0; S1 is never written back.
    assert facade.synth["payload"]["strategic_overview"] == S0
    assert (S1, "narrative-repair-revert") not in facade.overview_writes
    assert res["verdict"] == "blocked" and res["errors"] == 1


# ── 5. A finding moves to the segment that holds its quote ──────────────

def test_quote_gate_moves_a_finding_to_the_segment_that_has_the_sentence():
    a = {"target": "A.briefing.lede", "text": "Quantum advantage has arrived. More text."}
    b = {"target": "B.briefing.lede", "text": "Something else entirely."}
    out = nr._quote_gate([{"target": "B.briefing.lede", "severity": "error", "claim_status": "false",
                           "check": "state", "claim_text": "Quantum advantage has arrived.", "finding": "x"}], [a, b])
    assert out[0]["target"] == "A.briefing.lede" and out[0]["severity"] == "error"


# ── 6. No accepted-text exemption ───────────────────────────────────────

def test_review_has_no_accepted_parameter():
    assert "accepted" not in inspect.signature(nr.review_and_repair).parameters


# ── 7. A display or geography check that fails blocks ──────────────────

def test_failed_display_check_blocks_the_review(monkeypatch):
    facade = _Facade("Vendors are hiring.")
    _env(monkeypatch, facade, [])

    async def boom(*a, **k):
        raise RuntimeError("item reload failed")
    monkeypatch.setattr(nr, "finish_displays", boom)
    res = asyncio.run(nr.review_and_repair("quarterly", "Q4 2026", max_rounds=2))
    assert res["verdict"] == "blocked"
    assert any("display-sentence check failed" in line for line in res["blocking"])


def test_geography_judge_with_no_answer_blocks(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    nr._GEO_CACHE.clear()

    async def silent(name, payload):
        return {}
    monkeypatch.setattr(sup, "_call_agent", silent)
    ledger = {"Quantum": {"events": [{"actor": "WashU Medicine", "action": "won", "subject": "prize for imaging tool"}],
                          "scenarios": []}}
    seg = {"target": "strategic_overview", "text": "Internationally, WashU Medicine won a prize for its imaging tool."}
    out = asyncio.run(nr.geography_findings([seg], ledger))
    assert out and out[0]["check"] == "review_failed" and out[0]["gate"] == "claim"


# ── 9. The letter never credits our own prose to outside sources ───────

def test_letter_prompt_quotes_our_briefing_as_ours():
    text = _read("wiley_exec_summary_agent")
    assert "Analysts' own reporting concedes that \"the" not in text
    assert "MUST contain exactly one verbatim quote" not in text
    assert "MUST include **at least one direct quote**" not in text
    assert "credited to our own briefing" in text
    reviewer = _read("wiley_reviewer_agent")
    assert "draws its facts from the briefings by design" not in reviewer
    assert "presents our own writing as outside evidence = `error`" in reviewer


# ── 10. The reviewer leaves meaning to the judge ────────────────────────

def test_reviewer_no_longer_repeats_the_judge_rubric():
    text = _read("wiley_reviewer_agent")
    assert "Assessment accuracy" not in text
    assert "baseline written as a measured share" not in text
    assert "What the narrative judge owns" in text
    # What only the reviewer does stays.
    for kept in ("Surprise cluster quality", "Tail-risk consistency", "Internal names in prose",
                 "An invented id passes for provenance", "earlier context"):
        assert kept in text, kept


# ── 11. Bad shapes from the judge, geography judge and repair (checker, 19 Oct) ──

@pytest.mark.parametrize("bad", [
    {"claim_text": ["Quantum advantage has arrived."]},
    {"target": ["A.briefing.lede"]},
    {"severity": 2},
])
def test_quote_gate_drops_a_badly_shaped_finding_and_keeps_the_good_one(bad):
    seg = {"target": "A.briefing.lede", "text": "Quantum advantage has arrived. More text."}
    good = {"target": "A.briefing.lede", "severity": "error", "claim_status": "false",
            "check": "state", "claim_text": "Quantum advantage has arrived.", "finding": "x"}
    out = nr._quote_gate([{**good, **bad}, good], [seg])
    assert out == [{**good, "source": "judge"}]


def test_judge_call_that_raises_blocks_instead_of_aborting(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup

    async def boom(name, payload):
        raise RuntimeError("bedrock timeout")
    monkeypatch.setattr(sup, "_call_agent", boom)
    out = asyncio.run(nr.judge([{"target": "t", "topic": "Q", "text": "Prose."}], {}, {}))
    assert len(out) == 1 and out[0]["check"] == "review_failed" and out[0]["source"] == "judge"


def test_review_with_bad_judge_and_repair_shapes_still_finishes(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    facade = _Facade(S0)
    _env(monkeypatch, facade, [])

    async def no_displays(*a, **k):
        return []
    monkeypatch.setattr(nr, "finish_displays", no_displays)

    async def fake_call(name, payload):
        if name == "wiley_narrative_judge_agent":
            s = payload["segments"][0]
            return {"findings": [
                {"target": s["target"], "severity": 3, "claim_text": s["text"]},
                {"target": s["target"], "severity": "error", "claim_status": "false",
                 "claim_text": s["text"], "finding": "bad"}]}
        if name == "wiley_repair_agent":
            return {"segments": [{"target": ["strategic_overview"], "text": S1}, "junk"]}
        return {}
    monkeypatch.setattr(sup, "_call_agent", fake_call)
    res = asyncio.run(nr.review_and_repair("quarterly", "Q4 2026", max_rounds=1))
    # The good finding still blocks; the bad shapes neither crash nor write.
    assert res["verdict"] == "blocked"
    assert facade.synth["payload"]["strategic_overview"] == S0


@pytest.mark.parametrize("reply", [["not", "a", "dict"], {"developments": ["us", 3]},
                                   {"developments": [{"id": 0, "location": ["us"]}]}])
def test_geography_bad_shapes_never_crash(monkeypatch, reply):
    import app.services.wiley_bundle_supervisor as sup
    nr._GEO_CACHE.clear()

    async def odd(name, payload):
        return reply
    monkeypatch.setattr(sup, "_call_agent", odd)
    ledger = {"Quantum": {"events": [{"actor": "WashU Medicine", "action": "won", "subject": "prize for imaging tool"}],
                          "scenarios": []}}
    seg = {"target": "strategic_overview", "text": "Internationally, WashU Medicine won a prize for its imaging tool."}
    out = asyncio.run(nr.geography_findings([seg], ledger))
    if isinstance(reply, dict) and reply["developments"] and isinstance(reply["developments"][0], dict):
        # Placed, but a list location is not read as U.S.
        assert out == []
    else:
        # Unplaced: blocks through the unplaced path.
        assert out and out[0]["check"] == "review_failed"


def test_geography_keeps_good_placements_next_to_bad_items(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    nr._GEO_CACHE.clear()

    async def mixed(name, payload):
        return {"developments": ["junk", {"id": 0, "location": "us", "reason": "St. Louis"}]}
    monkeypatch.setattr(sup, "_call_agent", mixed)
    ledger = {"Quantum": {"events": [{"actor": "WashU Medicine", "action": "won", "subject": "prize for imaging tool"}],
                          "scenarios": []}}
    seg = {"target": "strategic_overview", "text": "Internationally, WashU Medicine won a prize for its imaging tool."}
    out = asyncio.run(nr.geography_findings([seg], ledger))
    assert [f["check"] for f in out] == ["geography"]


# ── 12. Scenario events take premise_ok from the topic's own row ────────

def test_scenario_event_with_grounding_but_no_premise_ok_gets_the_rows_mark(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_evidence_state as es
    manual = {"actor": "Wiley", "action": "paused", "subject": "quantum title", "event_date": "2026-10-05",
              "origin": "manual", "retrieval": None, "requires_review": False}

    def payload(a, named_events=None, coverage=None):
        # The writer brief carries grounding but not premise_ok.
        return {"scenarios": [{"name": LQ, "events": [
            {"actor": "Wiley", "action": "paused", "subject": "quantum title", "date": "2026-10-05",
             "grounding": "summary_only", "direction": "confirms"},
            {"actor": "Nobody", "action": "did", "subject": "nothing", "date": "2026-10-06",
             "grounding": "passage", "direction": "confirms"}]}]}
    monkeypatch.setattr(sup, "_topic_data_payload", payload)
    monkeypatch.setattr(es, "scenario_rows", lambda items, ev, cov: [])
    led = nr._ledger([({"topic": "Quantum", "summary": {}}, None, None)], {"Quantum": [manual]})
    evs = led["Quantum"]["scenarios"][0]["events"]
    assert evs[0]["grounding"] == "analyst" and evs[0]["premise_ok"] is True
    # No matching row: unchecked, whatever mark it carried.
    assert evs[1]["premise_ok"] is False


def test_reviewer_error_list_matches_the_rule_numbers():
    text = _read("wiley_reviewer_agent")
    only = text.split("Use `error` ONLY for:")[1].split("Everything else")[0]
    assert "surprise label (rule 8)" not in only and "rule 7" in only
    for item in ("internal name in prose", "tail risks", "customer's own", "meta-commentary opener"):
        assert item in only, item


# ── Checker round: a title prefix in lower case is a source's subject ────

@pytest.mark.parametrize("text", [
    "IBM said logical qubits are on track.",
    "Analysts said logical qubit roadmaps are holding.",
])
def test_lower_case_title_prefix_in_reported_speech_passes(text):
    assert nr.banned_wording(text, [LQ]) == [], text
    assert nr.reported_speech(text, [LQ]) is True


@pytest.mark.parametrize("text", [
    f"{LQ.lower()} is on track, analysts said.",          # full name, any case
    "Logical Qubit Transition is on track, IBM said.",    # title-cased prefix
    "Quantum is on track, analysts said.",                # topic name
])
def test_full_name_title_prefix_or_topic_still_names_the_forecast(text):
    assert nr.reported_speech(text, [LQ], ["Quantum"]) is False, text


def test_controller_wording_check_agrees_on_lower_case_prefix():
    from app.services.wiley_assessment_controller import wording_problems
    assert wording_problems("IBM said logical qubits are on track.", LQ) == []
    assert wording_problems(f"{LQ} is holding, analysts said.", LQ)


@pytest.mark.parametrize("text", [
    f"After IBM's launch, {LQ} is on track.",
    f"Before IBM's launch, {LQ} was on track.",
])
def test_plain_time_words_do_not_exempt_a_verdict(text):
    assert nr.banned_wording(text, [LQ]), text


@pytest.mark.parametrize("text", [
    f"Once IBM ships, {LQ} is on track.",
    f"Watch whether {LQ} is on track.",
])
def test_trigger_words_still_exempt(text):
    assert nr.banned_wording(text, [LQ]) == [], text


@pytest.mark.parametrize("bad_id", [-1, 1, 7, "-1"])
def test_geography_id_outside_the_list_is_skipped_not_misplaced(monkeypatch, bad_id):
    import app.services.wiley_bundle_supervisor as sup
    nr._GEO_CACHE.clear()

    async def reply(name, payload):
        return {"developments": [{"id": bad_id, "location": "us", "reason": "x"}]}
    monkeypatch.setattr(sup, "_call_agent", reply)
    ledger = {"Quantum": {"events": [{"actor": "WashU Medicine", "action": "won", "subject": "prize for imaging tool"}],
                          "scenarios": []}}
    seg = {"target": "strategic_overview", "text": "Internationally, WashU Medicine won a prize for its imaging tool."}
    out = asyncio.run(nr.geography_findings([seg], ledger))
    # The only development stays unplaced, so the review blocks instead of
    # reading a wrong placement.
    assert not nr._GEO_CACHE
    assert out and out[0]["check"] == "review_failed"
