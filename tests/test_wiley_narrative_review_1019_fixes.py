"""Fixes for group E of the 19 Oct 2026 Wiley review (narrative and prompts).

Each test runs the real review code. The database and the model calls are
replaced by small fakes that record what the code asks for, so the tests
check what the code does with a failed read, a silent judge or an invented
id. The row shapes follow wiley_pilot (SELECTs on 19 Oct 2026): event
retrieval is NULL on all 321 Q4 2026 rows, topics are stored as a list of
names, assessment ids are UUID strings.
"""
import asyncio
import json
import re
from pathlib import Path

import pytest

from app.services import wiley_evidence_state as wes
from app.services import wiley_narrative_review as nr

AGENTS = Path(__file__).resolve().parents[1] / "data" / "auspex" / "agents"
QA = "Quantum Advantage"
LQ = "Logical Qubit Transition Reshapes Roadmaps"
AID = "f91fbefb-119e-49c7-9f79-e38ff1748595"


def _scen(name, n_confirm=0, n_counter=0, assessment=None):
    st = wes.evidence_state(n_confirm, n_counter)
    out = {"name": name, "n_confirm": n_confirm, "n_counter": n_counter, "state": st["state"],
           "status": st["label"], "basis_kind": None, "basis_pct": None, "events": []}
    if assessment is not None:
        out["assessment"] = assessment
    return out


def _seg(text, topic="Quantum", path="topic_briefing.lede"):
    return {"target": f"{topic}.briefing.lede", "topic": topic, "kind": "topic", "path": path, "text": text}


# ── 1. The judge's errors are no longer demoted by phrase rules ─────────

IBM = {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk processor aimed at quantum advantage by 2026",
       "date": "2026-10-02"}
JUDGE_ERRORS = [
    ("IBM's Nighthawk processor shows quantum advantage has arrived.", "unsupported", "absent"),
    ("The baseline for the scenario moved 12 points.", "metric", "false"),
    ("Vendors could see logical qubits ship this year, as IBM already has.", "state", "false"),
    ("IBM integrated the chip into its cloud.", "state", "false"),
    ("Prepare a quantum-advantage title now that IBM has demonstrated advantage.", "absent", "absent"),
]


@pytest.mark.parametrize("text,check,status", JUDGE_ERRORS)
def test_judge_errors_stand_after_the_merge(text, check, status):
    seg = _seg(text)
    finding = "The verb \"integrated\" overstates \"agreed to integrate\"." if "integrated" in text else "No support."
    jud = nr._quote_gate([{"target": seg["target"], "severity": "error", "check": check, "claim_status": status,
                           "claim_text": text, "finding": finding}], [seg])
    scen = [_scen(QA, 3, 0)]
    ledger = {"Quantum": {"scenarios": scen, "events": [IBM], "historical": [], "tail_risks": []}}
    pre = nr.preflight([seg], ledger)
    merged = nr._merge(pre, jud, [IBM], scen_all=scen)
    judged = [f for f in merged if f.get("source") == "judge"]
    assert judged and judged[0]["severity"] == "error", (text, judged)


def test_preflight_owned_judge_error_is_still_advisory():
    seg = _seg("IBM shipped on 2 October.")
    jud = nr._quote_gate([{"target": seg["target"], "severity": "error", "check": "date", "claim_status": "false",
                           "claim_text": seg["text"], "finding": "x"}], [seg])
    merged = nr._merge([], jud)
    assert merged[0]["severity"] == "warning"


def test_phrase_demotion_helpers_are_gone():
    for name in ("_points_findings", "_POINTS", "_SHARE_PCT", "_paraphrases_event", "_SELF_CONTRADICTING",
                 "_HYPOTHESIS", "_ORG_ACTION", "_status_matches", "_ABOUT_FORECAST", "_VERDICT"):
        assert not hasattr(nr, name), name


# ── 2. Events carry their grounding to the judge ────────────────────────

def test_unmarked_pilot_row_is_summary_only():
    # wiley_pilot Q4 2026: retrieval NULL, origin 'auto'.
    assert nr._grounding_fields({"retrieval": None, "origin": "auto", "requires_review": False}) == \
        {"grounding": "summary_only", "premise_ok": False}
    assert nr._grounding_fields({"retrieval": "{}", "origin": "manual"})["grounding"] == "analyst"


def test_checked_passage_is_a_premise_unless_held():
    from app.services.wiley_event_extraction import event_text_hash
    # The passage is stamped with the wording it was checked against (here
    # the hash of a row with no event fields).
    ret = {"grounding": "passage", "passages": [{"quote": "IBM unveiled Nighthawk", "check": "supports",
                                                 "event_text_hash": event_text_hash({})}]}
    assert nr._grounding_fields({"retrieval": json.dumps(ret)}) == {"grounding": "passage", "premise_ok": True}
    assert nr._grounding_fields({"retrieval": ret, "requires_review": True})["premise_ok"] is False
    bad = {"grounding": "passage", "passages": [{"quote": "x", "check": "contradicts"}]}
    assert nr._grounding_fields({"retrieval": bad})["premise_ok"] is False


def test_ledger_events_and_scenario_events_carry_grounding(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_evidence_state as es
    row = {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "event_date": "2026-10-02",
           "event_state": "completed", "date_basis": "event", "retrieval": None, "origin": "auto"}

    def fake_payload(a, named_events=None, coverage=None):
        # The writer brief as it is today: no grounding on the scenario rows.
        return {"scenarios": [{"name": QA, "events": [{"actor": "IBM", "action": "unveiled", "subject": "Nighthawk",
                                                      "date": "2026-10-02", "direction": "confirms"}]}]}
    monkeypatch.setattr(sup, "_topic_data_payload", fake_payload)
    monkeypatch.setattr(es, "scenario_rows", lambda items, ev, cov: [])
    led = nr._ledger([({"topic": "Quantum", "summary": {}}, None, None)], {"Quantum": [row]})
    assert led["Quantum"]["events"][0]["grounding"] == "summary_only"
    assert led["Quantum"]["scenarios"][0]["events"][0]["grounding"] == "summary_only"
    assert "arts" not in led["Quantum"] and "articles" not in led["Quantum"]


# ── 3. One count definition: the agents never see the pack counts ───────

def test_agent_ledger_drops_pack_counts():
    a = {"state": "ready", "argument": {}, "cite_ids": [], "counts": {"supporting": 5, "challenging": 1}}
    led = {"Quantum": {"scenarios": [_scen(QA, 3, 0, assessment=a)], "events": []}}
    agent = nr._agent_ledger(led)
    assert "counts" not in agent["Quantum"]["scenarios"][0]["assessment"]
    assert led["Quantum"]["scenarios"][0]["assessment"]["counts"]["supporting"] == 5  # the full ledger is untouched


def test_prompts_say_which_count_may_be_written():
    for n in ("briefing", "recs", "next_steps", "exec_summary", "cross_topic", "expert_commentary"):
        text = (AGENTS / f"wiley_{n}_agent.md").read_text()
        assert "never quote its numbers" in text and "`grounding` is `passage`" in text, n
    judge = (AGENTS / "wiley_narrative_judge_agent.md").read_text()
    assert "assessment.counts" not in judge and "summary_only" in judge
    reviewer = (AGENTS / "wiley_reviewer_agent.md").read_text()
    assert "must match `assessment.state`, `assessment.counts`" not in reviewer


# ── Fakes for the database paths ────────────────────────────────────────

class _Facade:
    def __init__(self, synth=None, fail=False):
        self.synth, self.fail = synth, fail
        self.writes = []

    def _fetchone_with_rollback(self, stmt, params=None, operation_name="", mappings=False):
        if self.fail:
            raise RuntimeError("connection reset")
        return dict(self.synth) if self.synth is not None else None

    def _fetchall_with_rollback(self, *a, **k):
        return []

    def _execute_with_rollback(self, stmt, params=None):
        self.writes.append(("sql", str(stmt), params))

    def get_forecast_bundle_synthesis(self, c, p):
        return {}  # the old loader's answer on any error

    def patch_topic_summary_field(self, **kw):
        self.writes.append(("topic", kw["path"], kw["value"]))

    def patch_brief_field(self, c, p, *, path, value, edited_by=None, lock=None):
        self.writes.append(("brief", path, value))


class _DB:
    def __init__(self, facade):
        self.facade = facade


def _patch_db(monkeypatch, facade):
    import app.database as dbm
    monkeypatch.setattr(dbm, "get_database_instance", lambda: _DB(facade))


# ── 4. A failed read stops the review before anything is written ────────

def _synth(assessments):
    return {"cadence": "quarterly", "period_label": "Q4 2026", "topics": json.dumps(["Quantum"]),
            "locked_keys": [], "payload": {"scenario_assessments": assessments,
                                           "strategic_overview": "Prose."}}


def _review_env(monkeypatch, facade, actx_assessments):
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_delivery_service as wds
    import app.services.wiley_evidence_gates as gates
    _patch_db(monkeypatch, facade)
    monkeypatch.setattr(sup, "_organisation_context", lambda: {})
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic",
                        lambda db, n: {"id": AID, "topic": n, "summary": {}, "scenario_verdicts": []})
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)
    monkeypatch.setattr(gates, "_load_events", lambda c, p: ({}, set()))

    async def fake_actx(db, c, p, items):
        return {"assessments": actx_assessments, "stale": {}}
    monkeypatch.setattr(sup, "_assessment_context", fake_actx)


def test_review_stops_when_the_brief_cannot_be_read(monkeypatch):
    facade = _Facade(fail=True)
    _review_env(monkeypatch, facade, {})
    with pytest.raises(RuntimeError, match="connection reset"):
        asyncio.run(nr.review_and_repair("quarterly", "Q4 2026"))
    assert facade.writes == []


def test_review_stops_when_assessments_are_on_file_but_none_load(monkeypatch):
    facade = _Facade(synth=_synth({"Quantum": {QA: {"terminal_state": "ready"}}}))
    _review_env(monkeypatch, facade, {})  # the swallowing loader came back empty
    with pytest.raises(RuntimeError, match="on file but none could be loaded"):
        asyncio.run(nr.review_and_repair("quarterly", "Q4 2026"))
    assert facade.writes == []


def test_gate_blocks_when_the_brief_is_missing_and_raises_when_unreadable(monkeypatch):
    _patch_db(monkeypatch, _Facade(synth=None))
    msgs = nr.narrative_preflight_blocking("quarterly", "Q4 2026")
    assert msgs and "no prose was checked" in msgs[0]
    _patch_db(monkeypatch, _Facade(fail=True))
    with pytest.raises(RuntimeError):
        nr.narrative_preflight_blocking("quarterly", "Q4 2026")


def test_gate_reads_topics_stored_as_a_json_string(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_delivery_service as wds
    import app.services.wiley_evidence_gates as gates
    _patch_db(monkeypatch, _Facade(synth=_synth({})))
    monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic", lambda db, n: None)
    monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)
    monkeypatch.setattr(gates, "_load_events", lambda c, p: ({}, set()))
    msgs = nr.narrative_preflight_blocking("quarterly", "Q4 2026")
    assert msgs[0].startswith("Quantum: saved in the brief, but no assessment could be loaded")


# ── 6. A judge that did not answer blocks ───────────────────────────────

def test_silent_judge_is_a_blocking_error(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup

    async def silent(name, payload):
        return {}
    monkeypatch.setattr(sup, "_call_agent", silent)
    out = asyncio.run(nr.judge([_seg("Prose.")], {"Quantum": {"scenarios": [], "events": []}}, {}))
    assert out[0]["severity"] == "error" and out[0]["gate"] == "claim"
    assert nr._blocking_messages(out, {})


# ── 8. Retired labels: only the explicit forms block ────────────────────

@pytest.mark.parametrize("text", [
    "The Logical Qubit Transition is contested by IBM's revised roadmap, which moves logical qubits to 2029.",
    "Quantum Advantage remains contested among vendors.",
    # The word "scenario" in the subject is still reasoning (checker probe).
    "The Logical Qubit Transition scenario is contested by IBM's revised roadmap, which moves logical qubits to 2029.",
    "The Quantum Advantage scenario remains contested among vendors.",
    "This scenario is contested by IBM's withdrawal of its 2027 target.",
    "Two scenarios are contested by the revised roadmap.",
])
def test_reasoning_with_a_label_word_passes(text):
    assert nr.banned_wording(text, [LQ, QA]) == [], text


@pytest.mark.parametrize("text", ["Two scenarios remain too early.", "It carries a holding status.",
                                  "The topic reads 2 too early, 1 holding.",
                                  f"The two scenarios ({LQ} and {QA}) remain too early for direct confirmation."])
def test_explicit_label_forms_still_block(text):
    assert nr.banned_wording(text, [LQ, QA]), text


# ── 12 and 13. Invented ids: checked everywhere, stripped where unlocked ─

def _items(rec_ids, imp_ids, locks=()):
    return [({"topic": "Quantum", "id": AID, "summary_locked_keys": list(locks),
              "summary": {"topic_briefing": {"lede": "L", "evidence_ids": rec_ids},
                          "strategic_recommendations": [{"headline": "Pilot X", "evidence_ids": rec_ids}]},
              "scenario_verdicts": [{"scenario_idx": 0, "scenario_title": LQ,
                                     "top_articles": {"deck_info": {"deck_scenario_name": LQ}},
                                     "synthesis": json.dumps({"strategic_imperative": "Hold.",
                                                              "evidence_ids": imp_ids})}]},
             None, None)]


ASSESS = {"Quantum": {LQ: {"terminal_state": "ready", "assessment_version": "v1",
                           "argument": {"what_changed": [{"text": "A change.", "evidence_ids": ["E1"]}]}}}}


def test_overview_and_expert_ids_are_checked():
    payload = {"strategic_overview": "x", "strategic_overview_evidence_ids": ["E9"],
               "expert_commentary": "y", "expert_commentary_evidence_ids": ["E1"]}
    f = nr._citation_findings(_items(["E1"], ["E1"]), payload, ASSESS)
    assert [x["target"] for x in f] == ["bundle.strategic_overview"] and "E9" in f[0]["finding"]


def test_invented_ids_are_stripped_from_unlocked_prose_only():
    facade = _Facade()
    payload = {"cross_cutting_themes": [{"lead": "x", "evidence_ids": ["E1", "E5"]}],
               "strategic_overview_evidence_ids": ["E7"]}
    items = _items(["E1", "E99"], ["E1", "E7"], locks=["strategic_recommendations"])
    notes = nr._strip_invented_ids(_DB(facade), "quarterly", "Q4 2026", items, payload, ASSESS,
                                   ["strategic_overview"])
    writes = {(k, p): v for k, p, v in [w for w in facade.writes if w[0] != "sql"]}
    # The briefing's ids lose E99; the locked recommendations keep theirs.
    assert writes[("topic", "topic_briefing.evidence_ids")] == ["E1"]
    assert not any(p.startswith("strategic_recommendations") for k, p in writes)
    assert writes[("brief", "cross_cutting_themes[0].evidence_ids")] == ["E1"]
    assert ("brief", "strategic_overview_evidence_ids") not in writes  # locked under strategic_overview
    sql = [w for w in facade.writes if w[0] == "sql"]
    assert len(sql) == 1 and json.loads(sql[0][2]["v"]) == ["E1"] and sql[0][2]["a"] == AID
    assert {n["target"] for n in notes} == {"Quantum.topic_briefing", f"Quantum.scenario[{LQ}].imperative",
                                            "bundle.cross_cutting_themes"}
    assert all(n["severity"] == "warning" for n in notes)
    # What is left after the strip is the locked recommendations' id, which still blocks.
    items[0][0]["summary"]["topic_briefing"]["evidence_ids"] = ["E1"]
    left = nr._citation_findings(items, {"cross_cutting_themes": [{"evidence_ids": ["E1"]}]}, ASSESS)
    assert {x["target"] for x in left} == {"Quantum.strategic_recommendations", f"Quantum.scenario[{LQ}].imperative"}


# ── Prompts ─────────────────────────────────────────────────────────────

def test_judge_prompt_has_no_articles_and_three_blocking_values():
    text = (AGENTS / "wiley_narrative_judge_agent.md").read_text()
    assert "`articles`" not in text and "the articles contain" not in text
    assert "only three values can block" in text
    assert re.search(r"^version: 1\.10\.0$", text, re.M)


def test_reviewer_treats_an_old_event_presented_as_new_as_an_error():
    text = (AGENTS / "wiley_reviewer_agent.md").read_text()
    assert "it's in-window" not in text and "earlier context" in text


def test_exec_prompt_refers_only_to_inputs_it_gets():
    text = (AGENTS / "wiley_exec_summary_agent.md").read_text()
    head = text[:text.index("**NEVER name an internal field")]
    assert "events_by_topic" not in head and "briefing_imperatives" not in text
    assert "named_events" not in text.replace("`named_events`", "")  # no bare reference either
    assert "now evident" not in text.replace("never says a prediction is now evident", "")
    assert "No hedging verbs" not in text and "Keep the hedges" in text


def test_recs_prompt_covers_a_topic_with_no_usable_assessment():
    text = (AGENTS / "wiley_recs_agent.md").read_text()
    assert "When no scenario of the topic has a `ready` or `qualified` assessment" in text


def test_dead_retrieval_agent_is_gone():
    assert not (AGENTS / "wiley_retrieval_agent.md").exists()


# ── Second checker pass (19 Oct 2026) ───────────────────────────────────

@pytest.mark.parametrize("reply", [{"error": "throttled"}, {"result": []}, {"findings": "none"}, ["x"]])
def test_judge_reply_without_findings_list_blocks(monkeypatch, reply):
    import app.services.wiley_bundle_supervisor as sup

    async def odd(name, payload):
        return reply
    monkeypatch.setattr(sup, "_call_agent", odd)
    out = asyncio.run(nr.judge([_seg("Prose.")], {"Quantum": {"scenarios": [], "events": []}}, {}))
    assert len(out) == 1 and out[0]["check"] == "review_failed" and out[0]["severity"] == "error"
    assert nr._blocking_messages(out, {})


def test_judge_empty_findings_list_is_a_clear_review(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup

    async def clear(name, payload):
        return {"findings": []}
    monkeypatch.setattr(sup, "_call_agent", clear)
    assert asyncio.run(nr.judge([_seg("Prose.")], {"Quantum": {"scenarios": [], "events": []}}, {})) == []


def _pre(text, scen, target="Quantum.briefing.lede"):
    seg = dict(_seg(text), target=target)
    return nr.preflight([seg], {"Quantum": {"scenarios": scen, "events": []}})


def test_evidence_quality_silence_is_a_warning_not_a_block():
    # The checker's repro: a sentence about the kind of evidence, not a count.
    f = _pre("No record of an independent quantum advantage demonstration this quarter.",
             [_scen(QA, 3, 0), _scen(LQ)], target="Quantum.briefing.headline")
    assert [x for x in f if x["check"] == "contradiction"]
    assert not [x for x in f if x["severity"] == "error"]


def test_named_zero_count_against_canonical_count_still_blocks():
    f = _pre(f"{QA} has no confirming events.", [_scen(QA, 3, 0)])
    errs = [x for x in f if x["severity"] == "error" and x.get("gate") == "claim"]
    assert errs and nr._blocking_messages(errs, {})
    sil = nr._silence_findings(_seg(f"{QA} has no confirming events."), [_scen(QA, 3, 0)])
    assert sil[0]["severity"] == "error" and sil[0]["gate"] == "claim" and "3 confirming" in sil[0]["finding"]


def test_sweep_and_garble_are_warnings():
    scen = [_scen(QA, 3, 0), _scen(LQ, 0, 0)]
    f = _pre("All scenarios have no confirming events.", scen)
    f += _pre("Vendors previously requiring tasks previously requiring the most powerful machines.", scen)
    checks = {x["check"] for x in f}
    assert {"contradiction", "garble"} <= checks
    assert not [x for x in f if x["severity"] == "error"]


@pytest.mark.parametrize("check", ["date type", "geography"])
def test_judge_date_type_and_geography_errors_are_not_demoted(check):
    j = [{"target": "Quantum.briefing.lede", "severity": "error", "check": check, "claim_status": "false",
          "claim_text": "Medicare finalised the rule in March.", "finding": "x", "source": "judge"}]
    out = nr._merge([], j)
    assert out[0]["severity"] == "error"


def test_judge_date_error_on_a_sentence_preflight_passed_is_advisory():
    j = [{"target": "Quantum.briefing.lede", "severity": "error", "check": "date", "claim_status": "false",
          "claim_text": "Released on 3 March.", "finding": "x", "source": "judge"}]
    assert nr._merge([], j)[0]["severity"] == "warning"


def test_exec_prompt_has_no_press_attention_claims():
    txt = (AGENTS / "wiley_exec_summary_agent.md").read_text()
    assert "press attention" not in txt.lower() and "press-attention" not in txt.lower()


# ── Checker round 2 (19 Oct 2026) ──────────────────────────────────────

def _passage_ret(**extra):
    ret = {"grounding": "passage", "passages": [{"quote": "IBM unveiled Nighthawk", "check": "supports"}]}
    ret.update(extra)
    return ret


def test_premise_ok_follows_the_controller_rule():
    from app.services.wiley_event_extraction import event_text_hash
    row = {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "event_date": "2026-10-02",
           "event_state": "completed", "include_in_deck": True}
    now = event_text_hash(row)
    ok = _passage_ret(passages=[{"quote": "IBM unveiled Nighthawk", "check": "supports", "event_text_hash": now}])
    assert nr._grounding_fields({**row, "retrieval": ok})["premise_ok"] is True
    # A passage checked against wording the row no longer has.
    old = _passage_ret(passages=[{"quote": "IBM unveiled Nighthawk", "check": "supports",
                                  "event_text_hash": "0123456789abcdef"}])
    assert nr._grounding_fields({**row, "retrieval": old})["premise_ok"] is False
    # Excluded from the deck, or found contradicted by the source check.
    assert nr._grounding_fields({**row, "include_in_deck": False, "retrieval": ok})["premise_ok"] is False
    held = {**ok, "source_check": {"verdict": "contradicts"}}
    assert nr._grounding_fields({**row, "retrieval": held})["premise_ok"] is False
    # An analyst row marked as such is a premise, as in the controller.
    assert nr._grounding_fields({**row, "retrieval": {"grounding": "analyst"}})["premise_ok"] is True


PACK_SENT = "Quantum Advantage drew five supporting events, three of them vendor press releases."


def test_quoting_the_pack_count_warns_and_does_not_block():
    a = {"state": "ready", "argument": {}, "counts": {"supporting": 5, "challenging": 0, "held": 0}}
    found = nr.preflight([_seg(PACK_SENT)], {"Quantum": {"scenarios": [_scen(QA, 3, 0, assessment=a)],
                                                         "events": []}})
    counts = [f for f in found if "supporting events" in f.get("finding", "")]
    assert counts and all(f["severity"] == "warning" for f in counts)
    # A number that is neither count still blocks.
    found = nr.preflight([_seg(PACK_SENT.replace("five", "seven"))],
                         {"Quantum": {"scenarios": [_scen(QA, 3, 0, assessment=a)], "events": []}})
    assert any(f["severity"] == "error" and f.get("gate") == "claim" for f in found)
    # With no assessment on the scenario the pack count is unknown: it blocks.
    found = nr.preflight([_seg(PACK_SENT)], {"Quantum": {"scenarios": [_scen(QA, 3, 0)], "events": []}})
    assert any(f["severity"] == "error" and f.get("gate") == "claim" for f in found)


def test_blocking_gate_reads_the_saved_pack_counts(monkeypatch):
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_delivery_service as wds
    import app.services.wiley_evidence_gates as gates
    # Stored record shape as in wiley_pilot: the pack's confirms/counters keys.
    stored = {"Quantum": {QA: {"terminal_state": "ready", "argument": {},
                               "counts": {"confirms": 5, "counters": 0, "mixed": 0, "held": 0}}}}

    def run(lede):
        _patch_db(monkeypatch, _Facade(synth=_synth(stored)))
        monkeypatch.setattr(sup, "latest_assessment_for_bundle_topic",
                            lambda db, n: {"id": AID, "topic": n, "scenario_verdicts": [],
                                           "summary": {"topic_briefing": {"lede": lede}}})
        monkeypatch.setattr(wds, "_apply_overlay_display_names", lambda items: items)
        monkeypatch.setattr(gates, "_load_events", lambda c, p: ({}, set()))
        monkeypatch.setattr(sup, "_topic_data_payload", lambda a, named_events=None, coverage=None:
                            {"scenarios": [{"name": QA, "events": []}]})
        monkeypatch.setattr(wes, "scenario_rows", lambda items, ev, cov: [
            {"topic": "Quantum", "scenario": QA, "label": "Supporting", "state": "supporting", "text": "",
             "n_support": 3, "n_challenge": 0, "coverage_status": None, "basis_kind": None, "basis_pct": None}])
        return nr.narrative_preflight_blocking("quarterly", "Q4 2026")

    assert not [m for m in run(PACK_SENT) if "supporting events" in m]
    assert [m for m in run(PACK_SENT.replace("five", "seven")) if "supporting events" in m]


@pytest.mark.parametrize("text,blocks", [
    ("The forecast is likely to need a second look after IBM's roadmap change.", False),
    ("Quantum Advantage is unlikely to need new funding.", False),
    ("The forecast is likely to happen.", True),
    ("Quantum Advantage is increasingly likely to materialise.", True),
    ("Quantum Advantage is likely.", True),
])
def test_likely_to_counts_only_for_outcome_verbs(text, blocks):
    assert bool(nr.banned_wording(text, [QA])) is blocks


@pytest.mark.parametrize("text", [
    "Analysts said the forecast is on track.",
    "Analysts said Quantum Advantage is on track.",
    "IBM forecasts Quantum Advantage is on track.",
    "Quantum Advantage is on track.",
    # Nouns the controller once read as reporting verbs ("forecast", "States").
    "Quantum Advantage was rated 70% likely at forecast time.",
    "Quantum Advantage is on track in the United States.",
])
def test_gate_and_controller_give_one_answer(text):
    from app.services.wiley_assessment_controller import wording_problems
    assert bool(nr.banned_wording(text, [QA])) == bool(wording_problems(text, QA))
