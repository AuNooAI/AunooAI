"""Second review of the Wiley repair, group B (extraction and records),
19 Oct 2026. Each test runs the real code: the facade's upsert on an
in-memory store (FakeFacade overrides only the storage primitives), the
real reconcile, duplicate decider, window judge, capture_for and the
extraction stage, with fake model calls."""
import asyncio
import time
from datetime import date
from types import SimpleNamespace

import app.services.wiley_event_extraction as wee
import app.services.wiley_evidence_search as wes_real  # bound before the autouse stub replaces it
import app.services.wiley_source_capture as wsc
from tests.test_wiley_record_integrity import (  # noqa: F401  (the guards are autouse fixtures)
    ASSESSMENT, C, NOW, P, T, WIN, FakeFacade, ev, grounded, new_event, no_real_db, no_real_jev, use_db)

TITLE = "IBM unveils Nighthawk quantum processor"
BODY = ("IBM said on Tuesday that it had unveiled Nighthawk, a 120-qubit quantum processor, at its "
        "developer conference in New York.\n\nThe company did not claim quantum advantage for the chip. "
        "Researchers said logical qubits remain years away.\n\n") + ("Background paragraph about the "
                                                                     "industry and its many players. " * 30)
QUOTE = "it had unveiled Nighthawk, a 120-qubit quantum processor"
WINDOW = dict(not_before=date(2026, 9, 21), as_of=date(2026, 10, 17))


def run(coro):
    return asyncio.run(coro)


def _cap(text=BODY, uri="good", cid=7):
    return {"uri": uri, "id": cid, "text": text, "quality": "usable", "text_hash": wsc.text_hash(text)}


def _supports(row, sources):
    return {"relation": "supports", "per_source": [True] * len(sources)}


def _row_kw():
    return dict(topic=T, cadence=C, period_label=P, assessment_id="a1", retrieval=None, now=NOW, **WINDOW)


# ── 1. The extractor's doubt is data, not a hold (captures on) ──────────

def test_a_doubtful_but_grounded_event_is_not_held_and_its_doubt_is_kept():
    batch = [{"uri": "good", "title": TITLE, "publication_date": "2026-10-02"}]
    doubtful = {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk processor", "source_index": 0,
                "event_date": "2026-10-01", "confidence": 0.55, "requires_review": True, "quote": QUOTE}
    row, why = wee._event_row(doubtful, batch, captures={"good": _cap()}, **_row_kw())
    assert why is None and row["requires_review"] is False
    assert row["retrieval"]["extractor_review"] == {"requires_review": True, "confidence": 0.55}
    counts = run(wee.check_passages([row], {"good": _cap()}, check=_supports))
    assert counts == {"supports": 1} and row["requires_review"] is False and wee.source_checked(row)
    # A machine reason still holds it: a quote that is not in the text.
    row2, _ = wee._event_row({**doubtful, "quote": "words that appear nowhere in the captured article"},
                             batch, captures={"good": _cap()}, **_row_kw())
    assert row2["requires_review"] is True and row2["retrieval"]["grounding"] == "no_passage"
    # Without captures there is no machine check, and the old rule stands.
    row3, _ = wee._event_row(doubtful, batch, captures=None, **_row_kw())
    assert row3["requires_review"] is True


def test_the_extractor_prompt_asks_for_every_source_and_no_hold_for_doubt():
    text = open("data/auspex/agents/wiley_event_extractor_agent.md").read()
    assert "requires_review: true` rather than leaving it out" not in text
    assert "pick the clearest" not in text
    assert "One row per article per event" in text and "does not remove the event" in text


# ── 2. No duplicate pair waits for an analyst ──────────────────────────

def _pair():
    return [ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", source_urls=["a"]),
            ev(2, "IonQ Inc", "agreed to buy", "SkyWater", event_state="agreed", source_urls=["b"])]


def test_a_jev_same_pair_reconcile_left_apart_is_decided_provisionally(monkeypatch):
    f = FakeFacade(_pair())
    use_db(monkeypatch, f)
    assert [(p["a"], p["b"]) for p in wee.audit_duplicate_decisions(C, P)] == [(1, 2)]
    out = run(wee.decide_duplicates_for_bundle(C, P, same_event=lambda a, b: 0.7))
    assert out == {"open": 1, "distinct": 0, "merged": 0, "kept_apart_unmerged": 1, "passes": 1,
                   "kept_apart_pairs": [{"a": 1, "b": 2, "jev": 0.7, "why": "Jev below the automatic merge bar"}]}
    assert wee.audit_duplicate_decisions(C, P) == []
    (dec,) = f.payload["duplicate_review"].values()
    assert dec["decision"] == "distinct" and dec["provisional"] is True
    assert dec["decided_by"] == "duplicate decider" and "0.70" in dec["reason"]
    # Provisional: the next reconcile may still group the pair.
    a, b = f.rows[1], f.rows[2]
    assert wee._is_distinct(f.payload["duplicate_review"], a, b)
    assert not wee._is_distinct(f.payload["duplicate_review"], a, b, final_only=True)


def test_a_sure_jev_same_pair_with_matching_facts_is_merged_by_the_decider(monkeypatch):
    # merge_duplicate_events is now reached from the pipeline, not only tests.
    rows = _pair()
    rows[1]["source_urls"] = ["b", "c"]  # the better-sourced row survives
    f = FakeFacade(rows)
    use_db(monkeypatch, f)
    out = run(wee.decide_duplicates_for_bundle(C, P, same_event=lambda a, b: 0.95))
    assert out["merged"] == 1 and out["kept_apart_unmerged"] == 0 and out["kept_apart_pairs"] == []
    assert f.rows[1]["merged_into"] == 2 and f.rows[1]["include_in_deck"] is False
    assert set(f.rows[2]["source_urls"]) == {"a", "b", "c"}
    (dec,) = f.payload["duplicate_review"].values()
    assert dec["decision"] == "same" and dec["decided_by"] == "duplicate decider" and dec["kept"] == 2
    assert wee.audit_duplicate_decisions(C, P) == []


def test_a_sure_jev_pair_with_different_figures_stays_apart_and_is_listed(monkeypatch):
    rows = _pair()
    rows[0]["magnitude_value"], rows[1]["magnitude_value"] = 100.0, 140.0
    f = FakeFacade(rows)
    use_db(monkeypatch, f)
    out = run(wee.decide_duplicates_for_bundle(C, P, same_event=lambda a, b: 0.95))
    assert out["merged"] == 0 and out["kept_apart_unmerged"] == 1
    assert "figure" in out["kept_apart_pairs"][0]["why"] and not f.rows[2].get("merged_into")


def test_reconcile_records_the_judges_rejection_as_a_ruling(monkeypatch):
    f = FakeFacade(_pair())
    use_db(monkeypatch, f)
    calls = []

    async def agent(name, payload):
        calls.append(name)
        if name == "wiley_event_reconciler_agent":
            return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IonQ", "action": "agreed to acquire",
                                 "subject": "SkyWater", "event_state": "agreed", "event_date": "2026-10-01"}]}
        # The judge rules the grouping wrong (review 3: only that is final).
        return {"verdicts": [{"keep_id": 1, "ok": False, "grouping_wrong": True,
                              "problems": ["two different deals"]}]}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                            same_event=lambda a, b: 0.9))
    assert st["rejected"] == 1 and st["kept_apart_by_judge"] == 1 and not f.rows[2]["merged_into"]
    (dec,) = f.payload["duplicate_review"].values()
    assert dec["decided_by"] == "reconcile judge" and "two different deals" in dec["reason"]
    assert not dec.get("provisional")
    # Nothing is left for an analyst, and the next run does not regroup it.
    assert wee.audit_duplicate_decisions(C, P) == []
    calls.clear()
    run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                       same_event=lambda a, b: 0.9))
    assert calls == []


def test_a_record_that_fails_the_checks_is_provisional_and_regrouped_next_run(monkeypatch):
    f = FakeFacade(_pair())
    use_db(monkeypatch, f)
    calls = []

    async def agent(name, payload):
        calls.append(name)
        return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IonQ", "action": "agreed to acquire",
                             "subject": "SkyWater", "event_state": "agreed", "magnitude_value": 5e9,
                             "event_date": "2026-10-01"}]}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                            same_event=lambda a, b: 0.9))
    assert st["rejected"] == 1 and calls == ["wiley_event_reconciler_agent"]
    (dec,) = f.payload["duplicate_review"].values()
    assert dec["provisional"] is True and "appears in no source row" in dec["reason"]
    run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                       same_event=lambda a, b: 0.9))
    assert calls == ["wiley_event_reconciler_agent"] * 2


# ── 3. A figure written as a string keeps its passages citable ─────────

def test_a_numeric_string_figure_hashes_like_the_stored_float():
    base = {"actor": "Acme", "action": "raised", "subject": "funding", "event_date": "2026-10-01"}
    assert wee.event_text_hash({**base, "magnitude_value": "40"}) == wee.event_text_hash({**base, "magnitude_value": 40.0})
    assert wee.event_text_hash({**base, "magnitude_value": "1,200"}) == wee.event_text_hash({**base, "magnitude_value": 1200})
    assert wee.magnitude_number(True) is None and wee.magnitude_number("about forty") is None
    row, _ = wee._event_row({**base, "magnitude_value": "40", "source_index": 0, "confidence": 0.9},
                            [{"uri": "u", "publication_date": "2026-10-02"}], **_row_kw())
    assert row["magnitude_value"] == 40.0
    prompt = open("data/auspex/agents/wiley_event_reconciler_agent.md").read()
    assert '"magnitude_value": "<N>"' not in prompt


def test_reconcile_writes_a_string_figure_as_a_number_and_the_survivor_stays_citable(monkeypatch):
    a = ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", magnitude_value=2e9,
           magnitude_unit="USD", source_urls=["a"], retrieval=grounded("IonQ agreed to acquire SkyWater for $2bn", "a"))
    b = ev(2, "IonQ Inc", "agreed to buy", "SkyWater", event_state="agreed", magnitude_value=2e9,
           magnitude_unit="USD", source_urls=["b"], retrieval=grounded("IonQ will buy SkyWater for $2bn", "b"))
    f = FakeFacade([a, b])
    use_db(monkeypatch, f)

    async def agent(name, payload):
        if name == "wiley_event_reconciler_agent":
            return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IonQ", "action": "agreed to acquire",
                                 "subject": "SkyWater Technology", "event_state": "agreed",
                                 "magnitude_value": "2000000000", "magnitude_unit": "USD",
                                 "event_date": "2026-10-01"}]}
        return {"verdicts": [{"keep_id": 1, "ok": True}]}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                            same_event=lambda x, y: 0.9, passage_check=_supports))
    kept = f.rows[1]
    assert st["records"] == 1 and kept["magnitude_value"] == 2e9 and isinstance(kept["magnitude_value"], float)
    # Read back as Postgres returns it (a float), the row is still citable.
    assert kept["text_hash"] == wee.event_text_hash(kept) and wee.source_checked(kept)


# ── 4. Ungrounded extraction is a failure, not a pass ───────────────────

class _RunFacade(FakeFacade):
    def __init__(self, arts):
        super().__init__(assessments={T: ASSESSMENT}, payload={"window": dict(WIN)}, articles=arts)


def _good_article():
    return {"uri": "good", "title": TITLE, "summary": "IBM shows a new processor.", "content": "short",
            "publication_date": "2026-10-02", "news_source": "x", "topic": T, "ingest_status": "approved"}


def _run_stage(monkeypatch, use_captures):
    import app.services.report_corpus as rc
    import app.services.wiley_bundle_supervisor as sup
    f = _RunFacade([_good_article()])
    use_db(monkeypatch, f)
    monkeypatch.setattr(rc, "_source_topics_for", lambda db, t: [T])

    async def capture_for(uris, budget=None, **k):
        return {u: _cap(uri=u) for u in uris}
    monkeypatch.setattr(wsc, "capture_for", capture_for)

    async def agent(name, payload):
        return {"events": [{"actor": "IBM", "action": "unveiled", "subject": "Nighthawk processor",
                            "source_index": 0, "event_date": "2026-10-01", "confidence": 0.9, "quote": QUOTE}]}
    monkeypatch.setattr(sup, "_call_agent", agent)
    out = run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}, judges=False,
                                       use_captures=use_captures))
    return out["extraction"][T]


def test_passages_jev_never_read_make_the_coverage_record_fail(monkeypatch):
    # The guard turns Jev off, so the passage check gets no answer.
    cov = _run_stage(monkeypatch, True)
    assert cov["capture"]["passage_checks"] == {"unchecked": 1}
    assert "the passage check did not answer for 1 events" in cov["error"]


def test_captures_off_is_said_in_the_coverage_record(monkeypatch):
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: True)
    cov = _run_stage(monkeypatch, False)
    assert "no event is grounded in a passage" in cov["captures_off"] and "capture" not in cov
    assert not cov.get("error")


def test_captures_off_because_the_table_is_missing_is_an_error(monkeypatch):
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: False)
    monkeypatch.delenv("WILEY_SOURCE_CAPTURES", raising=False)
    cov = _run_stage(monkeypatch, False)
    assert "wiley_source_captures table is missing" in cov["error"]
    # The existing reader stops on it.
    assert any("table is missing" in x for x in wes_real.extraction_failures({"extraction": {T: cov}}))


def test_captures_off_by_env_is_not_an_error(monkeypatch):
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: False)
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", "0")
    cov = _run_stage(monkeypatch, False)
    assert "WILEY_SOURCE_CAPTURES" in cov["captures_off"] and not cov.get("error")


def test_an_extract_call_with_unchecked_passages_counts_as_failed():
    f = FakeFacade()

    async def call(batch):
        return {"events": [{"actor": "IBM", "action": "unveiled", "subject": "Nighthawk processor",
                            "source_index": 0, "event_date": "2026-10-01", "confidence": 0.9, "quote": QUOTE}]}
    res = run(wee.extract_events_for_articles(f, T, ASSESSMENT, [_good_article()], cadence=C, period_label=P,
                                              call=call, captures={"good": _cap()}, same_event=lambda a, b: 0.0,
                                              passage_check=lambda r, s: None, **WINDOW))
    assert res["passages_unchecked"] == 1 and wee._stage_failed(res)


# ── 5. An analyst's correction keeps the event's checked passage ────────

def test_an_analyst_text_edit_keeps_a_checked_passage_counting():
    row = ev(1, "IBM", "unveiled", "Nighthawk processor", retrieval=grounded())
    row["retrieval"]["passages"][0]["event_text_hash"] = wee.event_text_hash(row)
    assert wee.source_checked(row)
    edited = {**row, "event_date": "2026-09-30"}
    assert not wee.source_checked(edited)  # a machine rewrite needs a new check
    assert wee.source_checked({**edited, "hand_fields": ["event_date"]})
    # A hand edit of a non-text field does not excuse a stale passage.
    assert not wee.source_checked({**edited, "hand_fields": ["include_in_deck"]})
    # And a hand edit never makes a failed passage count.
    bad = {**edited, "hand_fields": ["event_date"], "retrieval": {
        "grounding": "passage", "passages": [{**row["retrieval"]["passages"][0], "check": "says_nothing"}]}}
    assert not wee.source_checked(bad)


# ── 6. Same key, different figure or state: folded, not merged ─────────

def test_a_corrected_figure_under_the_same_key_is_absorbed_and_noted_without_a_hold():
    old = ev(1, "IonQ", "reports", "quarterly revenue", magnitude_value=10.0, magnitude_unit="USD m",
             event_state="reported", source_urls=["a"], retrieval=grounded("IonQ reported revenue of $10m", "a"))
    f = FakeFacade([old])
    new = new_event("IonQ", "reports", "quarterly revenue", magnitude_value=12.0, magnitude_unit="USD m",
                    event_state="reported", source_urls=["b"],
                    retrieval=grounded("IonQ corrected its revenue to $12m", "b"))
    res = f.upsert_extracted_event_ex(new, same_event=lambda a, b: 0.0)
    assert res == {"id": 1, "fate": "absorbed_conflict"}
    row = f.rows[1]
    assert row["magnitude_value"] == 10.0 and row["source_urls"] == ["a"]
    assert [p["uri"] for p in row["retrieval"]["passages"]] == ["a"]
    (ab,) = row["retrieval"]["absorbed"]
    assert ab["magnitude_value"] == 12.0 and ab["source_urls"] == ["b"] and ab["passages"][0]["uri"] == "b"
    # Kept as data, not a hold: no autonomous step would release a hold.
    ch = row["retrieval"]["conflict_hold"]
    assert row["requires_review"] is False and ch["holds_row"] is False and "figure 12.0 vs 10.0" in ch["why"]
    assert [r["source_urls"] for r in ch["reports"]] == [["b"]]
    assert wee.source_checked(row)


def test_state_label_noise_under_the_same_key_merges_without_a_conflict():
    # 1,171 of 1,496 wiley_pilot rows have no state; "announced" vs
    # "reported" is wording, not a contradiction.
    for old_state, new_state in (("announced", "reported"), (None, "completed"), ("reported", "agreed")):
        old = ev(1, "IonQ", "reports", "quarterly revenue", event_state=old_state, source_urls=["a"],
                 retrieval=grounded("IonQ reported revenue", "a"))
        f = FakeFacade([old])
        res = f.upsert_extracted_event_ex(new_event("IonQ", "reports", "quarterly revenue", event_state=new_state,
                                                    source_urls=["b"]), same_event=lambda a, b: 0.0)
        row = f.rows[1]
        assert res["fate"] == "merged_existing", (old_state, new_state)
        assert row["requires_review"] is False and "conflict_hold" not in (row["retrieval"] or {})


def test_a_withdrawal_under_the_same_key_is_absorbed_as_a_conflict_and_the_row_stays_usable():
    old = ev(1, "Acme", "funds", "QubitCo programme", event_state="announced", source_urls=["a"],
             retrieval=grounded("Acme funds QubitCo programme", "a"))
    old["retrieval"]["passages"][0]["event_text_hash"] = wee.event_text_hash(old)
    f = FakeFacade([old])
    res = f.upsert_extracted_event_ex(new_event("Acme", "funds", "QubitCo programme", event_state="withdrawn",
                                                source_urls=["b"]), same_event=lambda a, b: 0.0)
    row = f.rows[1]
    assert res["fate"] == "absorbed_conflict" and row["requires_review"] is False
    assert "withdrawn vs announced" in row["retrieval"]["conflict_hold"]["why"]
    assert row["retrieval"]["absorbed"][0]["event_state"] == "withdrawn" and row["source_urls"] == ["a"]


def test_a_reread_of_the_same_source_still_merges_as_before():
    old = ev(1, "IonQ", "reports", "quarterly revenue", event_state="agreed", source_urls=["a"],
             retrieval=grounded("IonQ reported revenue", "a"))
    f = FakeFacade([old])
    res = f.upsert_extracted_event_ex(new_event("IonQ", "reports", "quarterly revenue", event_state="completed",
                                                source_urls=["a"]), same_event=lambda a, b: 0.0)
    assert res["fate"] == "merged_existing" and f.rows[1]["requires_review"] is False


# ── 7. A reversal of a deleted event is kept, and a drop is visible ────

TOMB = {"id": 5, "event_id": 77, "cadence": C, "period_label": P, "topic": T, "actor": "Acme Quantum",
        "action": "announces", "subject": "acquisition of QubitCo", "event_date": "2026-10-01", "source_urls": ["a"]}


def test_a_withdrawal_matched_to_a_deleted_announcement_is_inserted_and_linked():
    f = FakeFacade(tombstones=[TOMB])
    res = f.upsert_extracted_event_ex(new_event("Acme Quantum", "withdraws", "acquisition of QubitCo",
                                                event_state="withdrawn", source_urls=["a"]),
                                      same_event=lambda a, b: 0.9)
    assert res["fate"] == "inserted_stage" and res["related_tombstone_id"] == 5
    dev = f.rows[res["id"]]["retrieval"]["development"]
    assert dev["related_fate"] == "deleted" and dev["related_deleted_row"] == 77 and "withdrawn" in dev["why"]


def test_a_reworded_report_of_the_deleted_event_stays_deleted_and_is_listed():
    f = FakeFacade(tombstones=[TOMB])
    art = {"uri": "a", "title": "Acme to buy QubitCo", "summary": "s", "publication_date": "2026-10-02"}

    async def call(batch):
        return {"events": [{"actor": "Acme Quantum", "action": "announced", "subject": "deal for QubitCo",
                            "event_state": "announced", "source_index": 0, "event_date": "2026-10-01",
                            "confidence": 0.9}]}
    res = run(wee.extract_events_for_articles(f, T, ASSESSMENT, [art], cadence=C, period_label=P, call=call,
                                              same_event=lambda a, b: 0.9, use_captures=False, **WINDOW))
    assert res["fates"] == {"suppressed_deleted": 1} and not f.rows
    (s,) = res["suppressed_deleted"]
    assert (s["tombstone_id"], s["action"], s["subject"], s["source_urls"]) == (5, "announced", "deal for QubitCo",
                                                                               ["a"])
    # A deleted withdrawal stays deleted when a withdrawal is extracted again.
    gone = {**TOMB, "action": "withdraws"}
    assert wee.distinct_from_deleted({"event_state": "withdrawn"}, gone) is None


# ── 8. Link lists never ground an event ────────────────────────────────

LINKS = BODY + "\n\nRelated stories:\n\n- [IonQ achieves 99.99% two-qubit fidelity on Tempo system](https://x.com/a)\n" \
    "- ![chip photo](https://x.com/i.png)\n"


def test_a_quote_from_a_related_stories_list_is_rejected_and_never_sent():
    cap = _cap(LINKS)
    q = "IonQ achieves 99.99% two-qubit fidelity on Tempo system"
    p = wsc.find_passage(cap, q)
    assert p and wsc.is_link_passage(cap, p) and not wsc.is_title_passage(cap, p, TITLE)
    ret, held = wee.ground_event(None, {"quote": q}, "good", cap, TITLE)
    assert held and ret["passage_hold"]["reason"] == "only a linked headline of another article was quoted"
    excerpt = wsc.capture_view_sections(LINKS, {"ionq", "fidelity"}, 200000)[0]
    assert "IonQ achieves" not in excerpt and "chip photo" not in excerpt and "Nighthawk" in excerpt
    # A body sentence with an inline link is body text.
    inline = BODY.replace("IBM said", "[IBM](https://ibm.com) said", 1)
    p2 = wsc.find_passage(_cap(inline), QUOTE)
    assert p2 and not wsc.is_link_passage(_cap(inline), p2)


# ── 9. Each capture call gets its own time limit ──────────────────────

def _thin(uri):
    return {"uri": uri, "title": TITLE, "summary": "s", "publication_date": "2026-10-02", "text": "Error scraping"}


def test_the_deadline_is_per_call_so_a_later_topic_still_fetches():
    store = wsc.MemoryCaptureStore({"u1": _thin("u1"), "u2": _thin("u2")})
    tried = []

    async def direct(url, n):
        tried.append(url)
        return {"error": "HTTP 403", "status": 403}
    b = wsc.CaptureBudget.of({"fetches": 5, "methods": ["direct_fetch"], "deadline_s": 0.2})
    run(wsc.capture_for(["u1"], b, store=store, fetchers={"direct_fetch": direct}))
    time.sleep(0.3)
    run(wsc.capture_for(["u2"], b, store=store, fetchers={"direct_fetch": direct}, deadline=5))
    assert tried == ["u1", "u2"] and b.deadline is None and b.used == 2


def test_a_timeout_or_budget_refusal_is_retried_in_the_same_run_and_a_refusal_is_not():
    store = wsc.MemoryCaptureStore({"u": _thin("u")})
    answers = [{"error": "timeout after 15s"}, {"error": "HTTP 503", "status": 503}, {"error": "HTTP 403", "status": 403}]
    tried = []

    async def direct(url, n):
        tried.append(url)
        return answers[len(tried) - 1]
    b = wsc.CaptureBudget.of({"fetches": 10, "methods": ["direct_fetch"]})
    for _ in range(4):
        got = run(wsc.capture_for(["u"], b, store=store, fetchers={"direct_fetch": direct}))
    assert len(tried) == 3  # timeout, 503, then 403; the fourth round skips the refusal
    assert got["u"]["details"]["attempts"][-1]["skipped_failed"] is True
    assert [r["details"]["retryable"] for r in store.rows if r["method"] == "direct_fetch"] == [True, True, False]
    assert wsc.is_retryable("this research run's Bright Data budget is spent")


# ── 10. A reconcile rewrite is checked again by Jev ────────────────────

def test_a_rewrite_no_passage_states_is_refused_and_both_rows_stay_citable(monkeypatch):
    a = ev(1, "IBM", "demonstrated", "logical qubits", source_urls=["a"],
           retrieval=grounded("IBM demonstrated logical qubits", "a"))
    b = ev(2, "Google", "demonstrated", "logical qubits", source_urls=["b"],
           retrieval=grounded("Google demonstrated logical qubits", "b"))
    f = FakeFacade([a, b])
    use_db(monkeypatch, f)

    async def agent(name, payload):
        if name == "wiley_event_reconciler_agent":
            return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IBM and Google", "action": "demonstrated",
                                 "subject": "logical qubits", "event_state": "completed", "event_date": "2026-10-01"}]}
        return {"verdicts": [{"keep_id": 1, "ok": True}]}

    def says_nothing(row, sources):
        return {"relation": "says_nothing", "per_source": [False] * len(sources)}
    run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                       same_event=lambda x, y: 0.9, passage_check=says_nothing))
    # Checked before any write: no passage states "IBM and Google", so the
    # record is refused and both grounded rows stay exactly as they were.
    kept, other = f.rows[1], f.rows[2]
    assert kept["actor"] == "IBM" and not kept.get("requires_review")
    assert other.get("merged_into") is None and other["actor"] == "Google"
    assert kept["retrieval"]["passages"] and other["retrieval"]["passages"]


# ── 11. The window judge restamps what it changed ──────────────────────

def test_the_window_judge_restamps_passages_when_it_moves_a_row(monkeypatch):
    row = ev(1, "Acme", "reported", "Q2 revenue of $5m", source_urls=["u1"],
             retrieval=grounded("Acme reported Q2 revenue of $5m in July 2026, the filing shows.", "u1"))
    row["retrieval"]["passages"][0]["event_text_hash"] = wee.event_text_hash(row)
    f = FakeFacade([row], assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    import app.services.wiley_bundle_supervisor as sup

    async def judge(name, payload):
        return {"events": [{"id": 1, "membership": "historical", "occurrence_date": "2026-07", "reason": "earlier"}]}
    monkeypatch.setattr(sup, "_call_agent", judge)
    out = run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    moved = f.rows[1]
    assert out["applied"] == 1 and moved["event_state"] == "historical"
    assert moved["text_hash"] == wee.event_text_hash(moved)
    p = moved["retrieval"]["passages"][0]
    assert p["event_text_hash"] == moved["text_hash"] and p["restamped_by"] == "window judge"
    assert wee.passage_quotes(moved)  # the next link run still sees its passage


# ── 12. Budgets, admissions and precedence ─────────────────────────────

def test_an_extract_call_without_a_budget_fetches_nothing(monkeypatch):
    monkeypatch.setenv("WILEY_CAPTURE_FETCHES", "20")
    seen = []

    async def capture_for(uris, budget=None, **k):
        seen.append(budget)
        return {}
    caps, err = run(wee._capture_or_mark([_good_article()], None, capture_for=capture_for))
    assert seen == [0] and err is None and not hasattr(wee, "_capture_budget_env")
    # The pipeline is the one reader of WILEY_CAPTURE_FETCHES.
    assert wee._pipeline_capture_budget()["fetches"] == 20


def test_only_a_directed_search_hit_records_an_admission():
    async def call(batch):
        return {"events": []}
    for retrieval, admitted in (({"kind": "assessment_capture", "run_id": "r"}, False),
                                ({"kind": "directed_search", "run_id": "r"}, True),
                                ({"kind": "assessment_capture", "admit": True}, True)):
        f = FakeFacade()
        run(wee.extract_events_for_articles(f, T, ASSESSMENT, [_good_article()], cadence=C, period_label=P,
                                            call=call, retrieval=retrieval, use_captures=False, **WINDOW))
        assert bool(f.admissions) is admitted, retrieval


def test_precedence_runs_only_when_its_findings_are_applied(monkeypatch):
    monkeypatch.delenv("WILEY_SKIP_PRECEDENCE", raising=False)
    monkeypatch.delenv("WILEY_PRECEDENCE_APPLY", raising=False)
    monkeypatch.delenv("WILEY_PRECEDENCE_PROPOSALS", raising=False)
    f = FakeFacade(assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    called = []

    async def other(*a, **k):
        return {}

    async def precedence(*a, **k):
        called.append(k)
        return {}
    for name in ("reconcile_events_for_bundle", "decide_duplicates_for_bundle", "judge_event_links_for_bundle",
                 "judge_event_window_for_bundle"):
        monkeypatch.setattr(wee, name, other)
    monkeypatch.setattr(wee, "judge_event_precedence_for_bundle", precedence)
    out = run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}, use_captures=False))
    assert called == [] and out["stages"]["precedence"]["result"]["off"] == wee.PRECEDENCE_OFF_REASON
    # Review 6 (19 Oct 2026): the stage changed no row and nothing read its
    # proposals, so the event pipeline no longer runs it, even with the
    # flags set; the record still says it did not run.
    for var in ("WILEY_PRECEDENCE_APPLY", "WILEY_PRECEDENCE_PROPOSALS"):
        monkeypatch.setenv(var, "1")
        out = run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}, use_captures=False))
        assert called == [] and out["stages"]["precedence"]["result"]["off"] == wee.PRECEDENCE_OFF_REASON


# ── Review round 3 (19 Oct 2026) ───────────────────────────────────────

# Shapes the plain rule missed on wiley_pilot: heading-marked link lines and
# lines ending in markdown line breaks, and link titles with escaped quotes.
LINK_SHAPES = [
    "### [IonQ achieves 99.99% two-qubit fidelity on Tempo system](https://x.com/a)",
    "- ##### [IonQ achieves 99.99% two-qubit fidelity on Tempo system](https://x.com/a)",
    "- [IonQ achieves 99.99% two-qubit fidelity on Tempo system](https://x.com/a)\\\\",
    "[**IonQ achieves 99.99% two-qubit fidelity on Tempo system**](https://x.com/a "
    "\"IonQ achieves \\\"99.99%\\\" fidelity\")",
]


def test_heading_and_line_break_link_lines_never_ground_an_event():
    q = "IonQ achieves 99.99% two-qubit fidelity on Tempo system"
    for line in LINK_SHAPES:
        assert wsc.is_link_only_line(line), line
        text = BODY + "\n\nMore news:\n\n" + line + "\n"
        cap = _cap(text)
        p = wsc.find_passage(cap, q)
        assert p and wsc.is_link_passage(cap, p), line
        ret, held = wee.ground_event(None, {"quote": q}, "good", cap, TITLE)
        assert held and ret["grounding"] == "no_passage", line
        excerpt = wsc.capture_view_sections(text, {"ionq", "fidelity"}, 200000)[0]
        assert "IonQ achieves" not in excerpt and "Nighthawk" in excerpt, line
    # A heading with words besides the link, and a hashtag, are not link lists.
    assert not wsc.is_link_only_line("### IonQ results, see [the filing](https://x.com/f)")
    assert not wsc.is_link_only_line("#quantum [IonQ](https://x.com/a)")


def test_an_unstamped_passage_is_not_citable_for_any_wording():
    row = ev(1, "IBM", "unveiled", "Nighthawk processor")
    th = wee.event_text_hash(row)
    ret = grounded(QUOTE)  # no event_text_hash on the passage
    assert not wsc.is_citable(ret, th)
    assert wee.passage_quotes({**row, "retrieval": ret}) == []
    assert wee.restamp_passages(ret, th, "new", "test")["passages"][0].get("event_text_hash") is None
    ret["passages"][0]["event_text_hash"] = th
    assert wsc.is_citable(ret, th) and wee.passage_quotes({**row, "retrieval": ret}) == [QUOTE]


def test_an_empty_state_is_compatible_but_a_withdrawal_is_not():
    a = new_event("IonQ", "announced", "a deal", event_state="announced")
    none = new_event("IonQ", "announced", "a deal", event_state=None)
    assert wee.distinct_report(a, none) is None and wee.distinct_report(none, a) is None
    assert wee.distinct_report(a, {**none, "event_state": "reported"}) is None
    w = {**a, "event_state": "withdrawn"}
    assert "withdrawn" in wee.distinct_report(w, none)
    assert wee.distinct_report({**a, "event_state": "proposed"}, a)  # two stated states still differ


def test_the_decider_never_merges_a_hand_set_row_away(monkeypatch):
    # Row 2 is better sourced, so it would win on sources; row 1 was edited by hand.
    rows = _pair()
    rows[0]["hand_fields"] = ["subject"]
    rows[1]["source_urls"] = ["b", "c"]
    f = FakeFacade(rows)
    use_db(monkeypatch, f)
    out = run(wee.decide_duplicates_for_bundle(C, P, same_event=lambda a, b: 0.95))
    assert out["merged"] == 1
    assert f.rows[2]["merged_into"] == 1 and not f.rows[1].get("merged_into")
    assert f.rows[1]["include_in_deck"] is not False


def test_two_reviewed_rows_stay_apart_and_are_listed(monkeypatch):
    rows = _pair()
    rows[0]["hand_fields"] = ["subject"]
    rows[1]["origin"] = "manual"
    f = FakeFacade(rows)
    use_db(monkeypatch, f)
    out = run(wee.decide_duplicates_for_bundle(C, P, same_event=lambda a, b: 0.95))
    assert out["merged"] == 0 and out["kept_apart_unmerged"] == 1
    assert out["kept_apart_pairs"][0]["why"] == "two reviewed rows"
    assert not f.rows[1].get("merged_into") and not f.rows[2].get("merged_into")
    (dec,) = f.payload["duplicate_review"].values()
    assert dec["decision"] == "distinct" and dec["provisional"] is True


def test_an_automated_same_cannot_retire_a_hand_set_row_but_an_analyst_can(monkeypatch):
    rows = _pair()
    rows[1]["hand_fields"] = ["subject"]
    f = FakeFacade(rows)
    use_db(monkeypatch, f)
    try:
        wee.record_duplicate_decision(C, P, 1, 2, "same", "test", "duplicate decider")
    except ValueError as e:
        assert "set by hand" in str(e)
    else:
        raise AssertionError("an automated merge retired a hand-set row")
    assert not f.rows[2].get("merged_into")
    wee.record_duplicate_decision(C, P, 1, 2, "same", "same deal", "analyst: test")
    assert f.rows[2]["merged_into"] == 1


def test_the_decider_reads_rows_off_the_event_loop(monkeypatch):
    import threading
    f = FakeFacade(_pair())
    use_db(monkeypatch, f)
    main = threading.get_ident()
    seen = []
    real_audit, real_list = wee.audit_duplicate_decisions, f.list_extracted_events

    def audit(*a, **k):
        seen.append(("audit", threading.get_ident() != main))
        return real_audit(*a, **k)

    def listing(*a, **k):
        seen.append(("list", threading.get_ident() != main))
        return real_list(*a, **k)
    monkeypatch.setattr(wee, "audit_duplicate_decisions", audit)
    monkeypatch.setattr(f, "list_extracted_events", listing)
    run(wee.decide_duplicates_for_bundle(C, P, same_event=lambda a, b: 0.7))
    assert {n for n, _off in seen} == {"audit", "list"} and all(off for _n, off in seen)
