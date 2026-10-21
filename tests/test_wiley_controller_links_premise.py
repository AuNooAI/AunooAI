"""Controller review round 3: links nobody ruled on, the premise rule for
analyst rows and hand edits, and the argument read-back."""
import copy

from app.services import wiley_assessment_controller as wac
from app.services import wiley_event_extraction as wee
from app.services import wiley_publication as pub
from tests.test_wiley_assessment_controller import (
    IBM_QUOTE, IBM_TEXT, SCEN, WINDOW, Model, assess, cap, event, go, make_deps, one_support)

URI = "https://ex.com/1"


def _pack(events, caps=None):
    caps = caps if caps is not None else {URI: cap(URI, IBM_TEXT, cid=1)}
    text = {}
    ins = {"scenario_name": SCEN, "window": WINDOW, "coverage": {"status": "executed_with_limits"},
           "events": [wac._event_input(e, caps, lambda c: c.get("text"), text)
                      for e in wac.select_events(events, SCEN, [])]}
    return wac.build_evidence_pack(ins)


def _one(**link):
    e = event(1, "confirms", IBM_QUOTE, URI, start=IBM_TEXT.index(IBM_QUOTE))
    e["scenario_relevance"] = [{"scenario": SCEN, "direction": "confirms", **link}]
    return e


def _verdict(pack):
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    return wac.decide_terminal(argument=arg, pack=pack, open_findings=[], stops=[])


# ---------------------------------------------------------------------------
# Links nobody ruled on
# ---------------------------------------------------------------------------

def test_an_active_link_with_no_ruling_is_unruled_and_the_run_is_qualified():
    # The pilot's common shape: judged=True, no decided_by (39 rows), or bare.
    for link in ({}, {"judged": True}, {"decided_by": "first-pass judge"}):
        pack = _pack([_one(**link)])
        item = pack["evidence"][0]
        assert item["links"]["unruled"] == ["confirms"], link
        assert item["direction"] == "confirms" and item["premise_ok"]
        state, reasons = _verdict(pack)
        assert state == "qualified"
        assert any("1 events carry links nobody ruled on (E1)" in r for r in reasons)


def test_the_house_rule_and_the_pack_agree_on_what_is_owed():
    e = _one()
    owed = wee.links_to_decide(e["scenario_relevance"], [], text_hash=wee.event_text_hash(e))
    assert [x["origin"] for x in owed] == ["previous"]
    assert "unruled" in _pack([e])["evidence"][0]["links"]


def test_a_judge_ruling_on_the_current_wording_settles_the_link():
    e = _one(decided_by="link judge", text_hash=None)
    e["scenario_relevance"][0]["text_hash"] = wee.event_text_hash(e)
    pack = _pack([e])
    assert "unruled" not in pack["evidence"][0]["links"]
    assert _verdict(pack)[0] == "ready"


def test_a_ruling_on_other_wording_is_owed_again():
    e = _one(decided_by="link judge", text_hash="older-wording")
    assert wee.links_to_decide(e["scenario_relevance"], [], text_hash=wee.event_text_hash(e))
    assert _pack([e])["evidence"][0]["links"]["unruled"] == ["confirms"]


def test_hand_links_and_manual_rows_are_not_owed():
    assert "unruled" not in _pack([_one(locked=True)])["evidence"][0]["links"]
    assert "unruled" not in _pack([_one(decided_by="hand (17 Oct 2026)")])["evidence"][0]["links"]
    e = _one()
    e["origin"] = "manual"
    assert "unruled" not in _pack([e])["evidence"][0]["links"]


def test_a_held_event_with_an_unruled_link_does_not_qualify_the_run():
    e = _one()
    e["requires_review"] = True
    pack = _pack([e, _one(decided_by="link judge") | {"id": 2}])
    assert pack["evidence"][0]["links"]["unruled"] and pack["evidence"][0]["held"]
    assert not any("nobody ruled on" in r for r in _verdict(pack)[1])


def test_the_controller_sends_unruled_links_to_the_judge_before_it_pins_the_pack():
    events, caps = one_support()
    arg = assess(what_changed=[{"text": "IBM unveiled its Nighthawk processor with 120 qubits.", "kind": "fact",
                                "evidence": ["E1"]}])
    deps, store, state = make_deps(events, caps, Model(assess=[arg]))
    out = go(deps)
    # make_deps' judge records a ruling, so the pinned pack has none owed.
    assert state["judged"] == [[1]]
    pack = store.rows[out["run_id"]]["evidence_pack"]
    assert "unruled" not in pack["evidence"][0]["links"]
    side = store.rows[out["run_id"]]["rounds"]["side_calls"]
    assert [(c["agent"], c["row_ids"]) for c in side] == [("link_judge", [1])]
    assert out["terminal_state"] == "ready", out["reasons"]


def test_a_judge_that_leaves_links_unruled_makes_the_run_qualified():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    deps.judge_links = lambda t, ids: {"judged": 0, "links_kept": 0}
    out = go(deps)
    assert out["terminal_state"] == "qualified"
    assert any("links nobody ruled on (E1)" in r for r in out["reasons"])


def test_no_side_budget_means_no_judge_and_a_named_step_failure():
    events, caps = one_support()
    deps, store, state = make_deps(events, caps, Model(assess=[assess()]))
    out = go(deps, budget={"side_model_calls": 0})
    assert "judged" not in state
    assert out["terminal_state"] == "qualified"
    assert any("link judge not run on 1 events the pack relies on" in r for r in out["reasons"])


# ---------------------------------------------------------------------------
# Premise rule: Part A's source_checked
# ---------------------------------------------------------------------------

def test_a_manual_row_is_analyst_grounded_and_can_be_a_premise():
    e = event(1, "confirms", None, URI)
    e["origin"] = "manual"
    item = _pack([e], caps={})["evidence"][0]
    assert item["grounding"] == "analyst" and item["premise_ok"] and not item["held"]
    assert wee.source_checked(e)


def test_a_hand_wording_edit_keeps_a_passage_checked_on_the_earlier_wording():
    e = _one(decided_by="link judge")
    e["retrieval"]["passages"][0]["event_text_hash"] = "earlier-wording"
    plain = _pack([copy.deepcopy(e)])["evidence"][0]
    assert not plain["premise_ok"]
    assert plain["passages"][0]["problem"] == "the passage was checked against other wording of the event"
    e["hand_fields"] = ["subject"]
    item = _pack([e])["evidence"][0]
    assert item["passages"][0]["valid"] and item["premise_ok"]
    # A note alone is not a text edit: only fields the editor recorded count
    # (review 4, 19 Oct 2026), so the wording-hash check stays on.
    e2 = {k: v for k, v in e.items() if k != "hand_fields"} | {"edited_by": "hand (fourteenth review): fixed"}
    assert not _pack([e2])["evidence"][0]["premise_ok"]


def test_the_events_select_reads_origin_hand_fields_and_edited_by():
    import inspect
    src = inspect.getsource(wac.default_deps)
    assert "origin, hand_fields, edited_by FROM extracted_events" in src


# ---------------------------------------------------------------------------
# Argument read-back
# ---------------------------------------------------------------------------

def test_a_black_swan_title_with_a_dash_is_not_read_as_an_argument_line():
    import tests.test_wiley_publication as tp
    a = tp._assessments()
    items = tp._stamped_items(a)
    snap = pub.build_snapshot(
        cadence="quarterly", period_label="Q4 2026", items=items, payload=tp._payload(a, items), locked_keys=[],
        rows=tp.scenario_rows(items, tp.EVENTS, tp.COVERAGE), events_by_topic=tp.EVENTS,
        explorer_events=tp.explorer_events(tp.EVENTS), coverage=tp.COVERAGE, assessments=a, stale=None,
        eos_per_topic={"Quantum": [{"category": "black_swan", "title": "Grid collapse — a cascade",
                                    "description": "x", "impact_rating": 7, "probability": 0.2}]},
        evidence_hash="ev-hash", versions={}, frozen_at="2026-10-19T00:00:00+00:00")
    files = pub.render_all(snap)
    assert "Grid collapse — a cascade" in files["md"].decode()
    assert pub.cross_format_problems(snap, files) == []
    heads = pub.argument_heads(snap)
    for fmt in pub.ARGUMENT_FORMATS:
        got = pub.read_argument_lines(fmt, files[fmt], heads)
        assert not any("Grid collapse" in ln for ln in got), fmt


def test_an_unstamped_passage_follows_part_a_is_citable():
    e = _one(decided_by="link judge")
    del e["retrieval"]["passages"][0]["event_text_hash"]
    from app.services.wiley_source_capture import is_citable
    item = _pack([e])["evidence"][0]
    # Whatever Part A decides for an unstamped passage, the pack agrees.
    assert item["premise_ok"] == is_citable(e["retrieval"], wee.event_text_hash(e))
