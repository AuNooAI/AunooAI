"""Review 3 (19 Oct 2026), group B-extraction-records: folded reports,
the passage claim, reconcile on a Jev outage, withdrawals in reconcile,
failed sources in merges, the judge's grouping ruling, sources found by
quote, legacy deletes, tombstone fields, the insert race, short original
text, fetches off the event loop, lock fingerprints and the merge API."""
import asyncio
import importlib.util
import json
import logging
import os
import pathlib
import subprocess
import threading
from datetime import date
from types import SimpleNamespace

import pytest

import app.services.wiley_event_extraction as wee
import app.services.wiley_source_capture as wsc
from app.database_query_facade import DatabaseQueryFacade
from tests.test_wiley_record_integrity import (  # noqa: F401  (the guards are autouse fixtures)
    ASSESSMENT, C, P, T, FakeFacade, ev, grounded, new_event, no_real_db, no_real_jev, use_db)

ROOT = pathlib.Path(__file__).resolve().parents[1]
WINDOW = dict(not_before=date(2026, 9, 21), as_of=date(2026, 10, 17))
TITLE = "IBM unveils Nighthawk quantum processor"
BODY = ("IBM said on Tuesday that it had unveiled Nighthawk, a 120-qubit quantum processor, at its "
        "developer conference in New York.\n\n") + ("Background paragraph about the industry. " * 40)
OTHER_TITLE = "Funder withdraws quantum grant programme"
OTHER = ("The funder said on Monday it had withdrawn the quantum grant programme after a review "
         "of its budget.\n\n") + ("More background on research funding and grants. " * 40)


def run(coro):
    return asyncio.run(coro)


def _same(a, b):
    return 0.9


def _supports(row, sources):
    return {"relation": "supports", "per_source": [True] * len(sources)}


# ── 0. A grounded report is its own row; folded reports are listed ─────

def test_a_grounded_report_jev_joins_to_a_live_row_gets_its_own_linked_row():
    legacy = ev(1, "IBM", "unveiled", "Nighthawk processor", source_urls=["u1"])  # summary-only legacy row
    f = FakeFacade([legacy])
    twin = new_event("IBM Research", "introduced", "the Nighthawk chip", source_urls=["u1"],
                     retrieval=grounded("IBM introduced the Nighthawk chip", "u1"))
    res = f.upsert_extracted_event_ex(twin, same_event=_same)
    assert res["fate"] == "inserted_grounded" and res["related_id"] == 1
    row = f.rows[res["id"]]
    assert row["retrieval"]["development"]["related_row"] == 1 and wee.source_checked(row)
    assert f.rows[1]["retrieval"] is None  # nothing folded into the legacy row
    # A re-run finds the new row by its key: no third row.
    again = f.upsert_extracted_event_ex(dict(twin), same_event=_same)
    assert again == {"id": res["id"], "fate": "merged_existing"} and len(f.rows) == 2
    # An unchecked report still folds, and an excluded match still folds.
    f2 = FakeFacade([ev(1, "IBM", "unveiled", "Nighthawk processor", source_urls=["u1"])])
    assert f2.upsert_extracted_event_ex(new_event("IBM Research", "introduced", "the Nighthawk chip",
                                                  source_urls=["u1"]), same_event=_same)["fate"] == "joined_live"
    f3 = FakeFacade([ev(1, "IBM", "unveiled", "Nighthawk processor", source_urls=["u1"], include_in_deck=False)])
    assert f3.upsert_extracted_event_ex(dict(twin), same_event=_same)["fate"] == "joined_excluded"


def test_folded_and_contradicting_reports_are_listed_for_the_assessment():
    row = ev(1, "Acme", "raised", "Series B", magnitude_value=10.0, magnitude_unit="USD million",
             source_urls=["a"])
    f = FakeFacade([row])
    res = f.upsert_extracted_event_ex(new_event("Acme", "raised", "Series B", magnitude_value=12.0,
                                                magnitude_unit="USD million", source_urls=["b"]), same_event=_same)
    assert res["fate"] == "absorbed_conflict" and f.rows[1]["magnitude_value"] == 10.0
    f.upsert_extracted_event_ex(new_event("Acme Corp", "closed", "its Series B round", source_urls=["a"]),
                                same_event=_same)
    got = wee.folded_reports(f.rows[1])
    kinds = sorted((x["kind"], tuple(x["source_urls"])) for x in got)
    assert kinds == [("absorbed", ("a",)), ("contradicts", ("b",))]
    (c,) = [x for x in got if x["kind"] == "contradicts"]
    assert c["magnitude_value"] == 12.0 and c["why"] == "figure 12.0 vs 10.0"
    # Bad shapes from a model or an old row are skipped, not raised.
    assert wee.folded_reports({"retrieval": {"absorbed": ["x", None], "conflict_hold": "bad"}}) == []
    assert wee.folded_reports({"retrieval": "{not json"}) == []


# ── 1. The passage claim carries state and date ───────────────────────

def test_the_passage_claim_includes_state_and_stated_date():
    row = {"actor": "IBM", "action": "delivered", "subject": "Starling", "magnitude_value": 200,
           "magnitude_unit": "logical qubits", "event_state": "completed", "event_date": "2026-10-03",
           "date_basis": "stated"}
    assert wee._event_claim(row) == ("IBM delivered Starling (200 logical qubits); stage: completed; "
                                     "on 2026-10-03")
    # An inferred date is the extractor's reading, never put to the passage.
    assert "2026-10-03" not in wee._event_claim({**row, "date_basis": "inferred"})
    # An article-basis date is the article's own date, not a claim.
    assert "2026-10-03" not in wee._event_claim({**row, "date_basis": "article"})
    claims = []

    def check(r, sources):
        claims.append(wee._event_claim(r))
        return _supports(r, sources)
    r = {**row, "retrieval": grounded("IBM plans to deliver Starling by 2029")}
    run(wee.check_passages([r], None, check=check))
    assert "stage: completed" in claims[0] and "on 2026-10-03" in claims[0]


# ── 2. A Jev outage in reconcile fails the stage and records nothing ──

def test_reconcile_with_no_passage_answer_fails_and_records_no_decision(monkeypatch):
    a = ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", source_urls=["a"],
           retrieval=grounded("IonQ agreed to acquire SkyWater", "a"))
    b = ev(2, "IonQ Inc", "agreed to buy", "SkyWater", event_state="agreed", source_urls=["b"])
    f = FakeFacade([a, b])
    use_db(monkeypatch, f)

    async def agent(name, payload):
        if name == "wiley_event_reconciler_agent":
            return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IonQ", "action": "agreed to acquire",
                                 "subject": "SkyWater Technology", "event_state": "agreed",
                                 "event_date": "2026-10-01"}]}
        return {"verdicts": [{"keep_id": 1, "ok": True}]}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                            same_event=_same, passage_check=lambda r, s: None))
    assert st["passages_unchecked"] == 1 and st["records"] == 0 and st["rejected"] == 0
    assert wee._stage_failed({T: st})
    assert not f.payload.get("duplicate_review")  # no decision, so the next run retries
    assert f.rows[2]["merged_into"] is None and f.rows[1]["subject"] == "SkyWater"


# ── 3. A review note does not stand in for a passage check ────────────

def test_a_review_note_does_not_make_a_foreign_passage_count():
    ret = {"grounding": "passage", "passages": [{"uri": "u", "capture_id": 1, "quote": "x" * 30, "start": 0,
                                                 "end": 30, "check": "supports", "event_text_hash": "otherhash"}]}
    noted = {"actor": "X", "action": "raised", "subject": "funds", "magnitude_value": 2e9,
             "edited_by": "claude: fixed date", "retrieval": ret}
    assert wee.hand_field_set(noted) == set(wee.EDITABLE_FIELDS)
    assert not wee.source_checked(noted)
    edited = {**noted, "edited_by": "hand: editor", "hand_fields": ["magnitude_value"]}
    assert wee.source_checked(edited)


# ── 4. Reconcile never groups a withdrawal with a report ──────────────

def test_reconcile_keeps_a_withdrawal_apart_from_a_report(monkeypatch):
    rows = [ev(1, "Funder X", "announced", "grant programme Y", event_state="reported", source_urls=["a"]),
            ev(2, "Funder X", "withdrew", "grant programme Y", event_state="withdrawn", source_urls=["b"])]
    f = FakeFacade(rows)
    use_db(monkeypatch, f)
    calls = []

    async def agent(name, payload):
        calls.append(name)
        return {}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent, same_event=_same))
    assert calls == [] and st["kept_apart_by_decision"] == 1 and st["kept_apart_by_stage"] == 1
    assert wee.withdrawal_apart(rows[0], rows[1]) and not wee.different_stage(rows[0], rows[1])
    assert wee.withdrawal_apart({"event_state": None}, {"event_state": "withdrawn"})
    assert not wee.withdrawal_apart({"event_state": "withdrawn"}, {"event_state": "withdrawn"})


def test_the_duplicate_decider_records_a_withdrawal_pair_as_distinct(monkeypatch):
    rows = [ev(1, "Funder X", "announced", "grant programme Y", event_state="reported", source_urls=["a"]),
            ev(2, "Funder X", "withdrew", "grant programme Y", event_state="withdrawn", source_urls=["b"])]
    f = FakeFacade(rows)
    use_db(monkeypatch, f)
    out = run(wee.decide_duplicates_for_bundle(C, P, same_event=lambda a, b: 0.99))
    assert out["merged"] == 0 and out["distinct"] == 1 and not f.rows[2]["merged_into"]
    (dec,) = f.payload["duplicate_review"].values()
    assert dec["decided_by"] == "lifecycle rule" and "withdrawn" in dec["reason"]


# ── 5. A failed source never joins another row's sources ──────────────

def test_a_contradicting_source_stays_off_the_row_in_both_merge_paths():
    live = ev(1, "IBM", "unveiled", "Nighthawk", source_urls=["A"], retrieval=grounded("IBM unveiled Nighthawk", "A"))
    bad_ret = {"grounding": "no_passage", "passages": [],
               "passage_check": {"relation": "contradicts"},
               "passage_hold": {"by": "passage_check", "reason": "the quoted passage does not state the event"}}
    new = new_event("IBM", "unveiled", "Nighthawk", source_urls=["B"], retrieval=bad_ret, requires_review=True)
    f = FakeFacade([live])
    assert f.upsert_extracted_event_ex(new, same_event=_same)["fate"] == "merged_existing"
    row = f.rows[1]
    assert row["source_urls"] == ["A"] and row["retrieval"]["grounding"] == "passage"
    (rec,) = row["retrieval"]["source_checks_merged"]
    assert rec["urls"] == ["B"] and rec["passage_check"]["relation"] == "contradicts"
    merged = wee.merge_into_survivor(live, [{**new, "id": 5}], "now")
    assert merged["urls"] == ["A"] and merged["held_merged"] == [5]


# ── 6. Only a judge ruling on the grouping is final ───────────────────

@pytest.mark.parametrize("flag,final", [(None, False), ("yes", False), (False, False), (True, True)])
def test_a_judge_rejection_is_final_only_when_it_says_the_grouping_is_wrong(monkeypatch, flag, final):
    rows = [ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", source_urls=["a"]),
            ev(2, "IonQ Inc", "agreed to buy", "SkyWater", event_state="agreed", source_urls=["b"])]
    f = FakeFacade(rows)
    use_db(monkeypatch, f)

    async def agent(name, payload):
        if name == "wiley_event_reconciler_agent":
            return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IonQ", "action": "paid for",
                                 "subject": "SkyWater", "event_state": "agreed", "event_date": "2026-10-01"}]}
        v = {"keep_id": 1, "ok": False, "problems": ["record says paid, rows say agreed"]}
        if flag is not None:
            v["grouping_wrong"] = flag
        return {"verdicts": [v]}
    run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent, same_event=_same))
    (dec,) = f.payload["duplicate_review"].values()
    assert bool(dec.get("provisional")) is (not final)


def test_the_judge_prompt_defines_grouping_wrong():
    text = (ROOT / "data" / "auspex" / "agents" / "wiley_event_judge_agent.md").read_text()
    assert "grouping_wrong: {type: boolean}" in text and "`grouping_wrong` to true only when" in text


# ── 7. A passage's context comes from its own capture ─────────────────

def test_passage_context_is_cut_only_from_the_passages_own_capture():
    q = "it had unveiled Nighthawk, a 120-qubit quantum processor"
    s = BODY.index(q)
    p = {"uri": "u", "capture_id": 11, "quote": q, "start": s, "end": s + len(q)}
    old = {"id": 10, "uri": "u", "text": "Unrelated older text. " * 40, "quality": "usable"}
    new = {"id": 11, "uri": "u", "text": BODY, "quality": "usable"}
    # Keyed by uri with the wrong capture: the quote alone.
    assert wee._passage_sources({"passages": [p]}, {"u": old})[0]["text"] == q
    # Keyed by (uri, capture id): the quote with its context.
    ctx = wee._passage_sources({"passages": [p]}, {("u", 10): old, ("u", 11): new})[0]["text"]
    assert q in ctx and len(ctx) > len(q)


# ── 8. An event with a bad source_index is placed by its quote ────────

def test_a_bad_source_index_is_recovered_from_the_quote():
    store = wsc.MemoryCaptureStore({
        "a1": {"uri": "a1", "title": TITLE, "summary": "s", "publication_date": "2026-10-02", "text": BODY},
        "a2": {"uri": "a2", "title": OTHER_TITLE, "summary": "s", "publication_date": "2026-10-05", "text": OTHER}})
    caps = run(wsc.capture_for(["a1", "a2"], 0, store=store))
    arts = [{"uri": "a1", "title": TITLE, "summary": "s", "publication_date": "2026-10-02"},
            {"uri": "a2", "title": OTHER_TITLE, "summary": "s", "publication_date": "2026-10-05"}]

    async def call(batch):
        return {"events": [
            {"actor": "The funder", "action": "withdrew", "subject": "quantum grant programme", "source_index": 9,
             "event_state": "withdrawn", "event_date": "2026-10-05",
             "quote": "it had withdrawn the quantum grant programme after a review"},
            # A quote in neither article: still dropped.
            {"actor": "Nobody", "action": "said", "subject": "anything", "source_index": None,
             "event_date": "2026-10-05", "quote": "words that are in no article of this batch at all"}]}
    f = FakeFacade([])
    res = run(wee.extract_events_for_articles(f, T, ASSESSMENT, arts, cadence=C, period_label=P, call=call,
                                              same_event=lambda a, b: 0.0, captures=caps, passage_check=_supports,
                                              **WINDOW))
    (row,) = f.rows.values()
    assert row["source_urls"] == ["a2"] and row["retrieval"]["grounding"] == "passage"
    assert res["source_by_quote"] == 1 and res["dropped"] == {"no_source": 1}
    assert res["by_uri"]["a2"]["events"] == 1
    # A quote both articles hold names no single source.
    both = "Background paragraph about the industry."
    assert wee._source_by_quote({"quote": both}, arts, {"a1": caps["a1"], "a2": {**caps["a2"], "text": BODY}}) is None


# ── 9. Legacy deletes: no env hook, and the limit is stated ───────────

def test_without_a_backup_the_coverage_states_the_legacy_delete_limit(monkeypatch, tmp_path):
    path = tmp_path / "events.json"
    path.write_text(json.dumps([ev(2551, "ShinyHunters", "claimed breach of", "FBI jobs portal")]))
    monkeypatch.setenv("WILEY_LEGACY_EVENTS_PATH", str(path))  # ignored now
    f = FakeFacade(payload={"window": {"start": "2026-09-21", "as_of": "2026-10-17"}},
                   assessments={T: ASSESSMENT}, articles=[])
    use_db(monkeypatch, f)
    import app.services.report_corpus as rc
    monkeypatch.setattr(rc, "_source_topics_for", lambda db, t: ["Quantum Computing"])

    async def fake_extract(db, topic, assessment, articles, **kw):
        return {"batches": [], "articles_read": 0, "events_persisted": 0}
    monkeypatch.setattr(wee, "extract_events_for_articles", fake_extract)
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda db, c, p: None)
    prot = {T: {"Practical Advantage": {"scenario_name": "Practical Advantage", "version": 1,
                                        "window": {"start": "2026-09-21", "as_of": "2026-10-17"}}}}
    out = run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols=prot, judges=False,
                                       use_captures=False))
    assert "legacy" not in out and f.tombstones == []
    assert f.payload["extraction_coverage"][T]["limits"] == [wee.LEGACY_DELETE_LIMIT]


# ── 10. A tombstone carries state and figure ──────────────────────────

def test_a_tombstone_with_state_lets_a_later_stage_through():
    gone = ev(2001, "IBM", "announced", "Starling", "2026-09-01", event_state="announced", magnitude_value=200,
              magnitude_unit="logical qubits", source_urls=["g"])
    (tomb,) = wee.legacy_tombstones([gone], [], [], cadence=C, period_label=P)
    assert (tomb["event_state"], tomb["magnitude_value"], tomb["date_basis"]) == ("announced", 200.0, "stated")
    f = FakeFacade([], tombstones=[{**tomb, "id": 1}])
    done = f.upsert_extracted_event_ex(new_event("IBM", "completed", "Starling", "2026-09-03",
                                                 event_state="completed", source_urls=["n"]), same_event=_same)
    assert done["fate"] == "inserted_stage" and done["related_tombstone_id"] == 1
    # The same report again stays deleted.
    same = new_event("IBM", "announced", "Starling", "2026-09-02", event_state="announced", magnitude_value=200,
                     magnitude_unit="logical qubits", source_urls=["m"])
    assert f.upsert_extracted_event_ex(same, same_event=_same)["fate"] == "suppressed_deleted"


def test_the_delete_and_tombstone_sql_copy_the_new_fields():
    seen = []

    class F(DatabaseQueryFacade):
        def __init__(self):
            self.logger = logging.getLogger("t")
            self.session = SimpleNamespace(commit=lambda: None)

        def _fetchone_with_rollback(self, stmt, params=None, **kw):
            seen.append((" ".join(str(stmt).split()), params))
            return (1,)
    F().delete_extracted_event(5, deleted_by="editor")
    sql = seen[0][0]
    assert "RETURNING id, cadence, period_label, topic, actor, action, subject, event_date, source_urls, " \
           "event_state, magnitude_value, magnitude_unit, date_basis" in sql
    assert "event_state, magnitude_value, magnitude_unit, date_basis FROM d" in sql
    F().insert_legacy_tombstones([{"event_id": 3, "event_state": "agreed", "magnitude_value": 5.0,
                                   "magnitude_unit": "USD bn", "date_basis": "stated"}])
    assert seen[1][1]["st"] == "agreed" and seen[1][1]["mv"] == 5.0 and seen[1][1]["db"] == "stated"


def test_ev_007_follows_ev_006_and_matches_the_capture_qualities():
    path = ROOT / "alembic" / "versions" / "ev_007_review3_records.py"
    spec = importlib.util.spec_from_file_location("ev_007", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.down_revision == "ev_006_assessment_runs" and tuple(mod.QUALITIES) == wsc.QUALITIES
    others = [p.name for p in (ROOT / "alembic" / "versions").glob("*.py")
              if p.name != path.name and 'down_revision = "ev_006_assessment_runs"' in p.read_text()]
    assert others == [], f"two heads after ev_006: {others}"


# ── 11. The insert race still checks for a contradiction ──────────────

def test_a_report_that_loses_the_insert_race_is_checked_for_a_contradiction():
    class Race(FakeFacade):
        hidden = True

        def _ee_find_exact(self, event):
            if self.hidden:  # the concurrent insert is not visible yet
                self.hidden = False
                return {}
            return super()._ee_find_exact(event)
    f = Race([ev(1, "Acme", "raised", "Series B", magnitude_value=10.0, magnitude_unit="USD million",
                 source_urls=["a"])])
    res = f.upsert_extracted_event_ex(new_event("Acme", "raised", "Series B", magnitude_value=12.0,
                                                magnitude_unit="USD million", source_urls=["b"]),
                                      same_event=lambda a, b: 0.0)
    assert res == {"id": 1, "fate": "absorbed_conflict"}
    row = f.rows[1]
    assert row["magnitude_value"] == 10.0 and row["source_urls"] == ["a"]
    assert row["retrieval"]["conflict_hold"]["why"] == "figure 12.0 vs 10.0"


# ── 12. Short original text can ground a narrow claim ─────────────────

def test_short_original_text_that_matches_the_title_is_short_usable():
    lede = ("IBM unveils Nighthawk quantum processor at its developer conference. IBM said on Tuesday that "
            "it had unveiled Nighthawk, a 120-qubit quantum processor. ") * 4
    assert 500 <= len(lede) < wsc.MIN_CHARS
    got = wsc.classify(lede, title=TITLE)
    assert got["quality"] == "short_usable" and wsc.is_usable({**got, "text": lede})
    assert wsc.classify(lede, title="Bread baking with sourdough starters")["quality"] == "short"
    assert wsc.classify(lede)["quality"] == "short"  # no title to check against
    assert wsc.classify(lede[:400], title=TITLE)["quality"] == "short"
    store = wsc.MemoryCaptureStore({"s": {"uri": "s", "title": TITLE, "summary": "x", "text": lede}})
    tried = []

    async def direct(url, n):
        tried.append(url)
        return {"error": "HTTP 403", "status": 403}
    caps = run(wsc.capture_for(["s"], 1, store=store, fetchers={"direct_fetch": direct}))
    # A fetch is tried while the budget lasts; the short text stays the capture.
    assert tried == ["s"] and caps["s"]["quality"] == "short_usable"
    assert wsc.find_passage(caps["s"], "it had unveiled Nighthawk, a 120-qubit quantum processor")
    s = wsc.capture_summary(caps)
    assert s["short_usable"] == 1 and "short text" in s["short_usable_limit"]

    async def full(url, n):
        return {"text": BODY, "status": 200}
    caps2 = run(wsc.capture_for(["s"], 1, store=wsc.MemoryCaptureStore(
        {"s": {"uri": "s", "title": TITLE, "summary": "x", "text": lede}}), fetchers={"direct_fetch": full}))
    assert caps2["s"]["quality"] == "usable" and caps2["s"]["method"] == "direct_fetch"


# ── 13. Page reading runs off the event loop ──────────────────────────

def test_page_text_is_extracted_in_a_worker_thread(monkeypatch):
    import app.collectors.vendor_web_collector as vwc
    threads = []

    class Resp:
        status_code = 200
        headers = {"content-type": "text/html"}
        text = "<html><body><p>hello</p></body></html>"

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url):
            return Resp()

    def extract(html):
        threads.append(threading.current_thread())
        return "t", "hello"
    monkeypatch.setattr(vwc, "_client", lambda: Client())
    # The page reader is the capture module's own (trafilatura only; the
    # vendor reader's tag-strip fallback is not article text).
    monkeypatch.setattr(wsc, "_article_text", extract)
    got = run(wsc._direct_fetch("https://x", 1000))
    assert got["text"] == "hello" and threads and threads[0] is not threading.main_thread()


def test_a_firecrawl_rate_limit_is_retryable(monkeypatch):
    from app.services import firecrawl_fetch
    monkeypatch.setattr(firecrawl_fetch, "available", lambda: True)

    async def detailed(url):
        return {"status": 429, "raw": None, "error": "rate limited"}
    monkeypatch.setattr(firecrawl_fetch, "fetch_raw_detailed", detailed, raising=False)
    got = run(wsc._firecrawl_fetch("https://x", 1000))
    assert got["status"] == 429 and wsc.is_retryable(got["error"], got["status"])
    monkeypatch.delattr(firecrawl_fetch, "fetch_raw_detailed")

    async def none(url):
        return None
    monkeypatch.setattr(firecrawl_fetch, "fetch_raw", none)
    got = run(wsc._firecrawl_fetch("https://x", 1000))
    assert wsc.is_retryable(got["error"], got.get("status"))  # no reason given: not a lasting refusal


# ── 14. A lock writes only into the latest unreleased bundle ──────────

def test_a_topic_lock_writes_only_the_latest_unreleased_bundle_per_cadence():
    written = []

    class F(DatabaseQueryFacade):
        def __init__(self):
            self.logger = logging.getLogger("t")

        def _fetchone_with_rollback(self, stmt, params=None, **kw):
            return (T,)

        def _fetchall_with_rollback(self, stmt, params=None, **kw):
            assert "release_approval" in str(stmt) and "publication_snapshot" in str(stmt)
            # Newest first, as the SQL orders them.
            return [("quarterly", "Q4 2026", [{"topic": T}], False),
                    ("all", "All topics · 2026-10-15", [T], True),
                    ("quarterly", "Q3 2026", [{"topic": T}], False),
                    ("all", "All topics · 2026-05-28", [T], False),
                    ("topic_report", "Q3_2026__x", ["Other"], False)]

        def _record_lock_fingerprint(self, cadence, period_label, path, *, key=None):
            written.append((cadence, period_label, key))
    out = F()._record_topic_lock_fingerprint("a1", "scenario_assessments.x")
    assert out == [("quarterly", "Q4 2026")]
    assert written == [("quarterly", "Q4 2026", f"{T}:scenario_assessments.x")]


def _pilot(sql):
    try:
        out = subprocess.run(["sudo", "-n", "-u", "postgres", "psql", "-d", "wiley_pilot", "-Atc", sql],
                             capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def test_the_bundle_select_runs_on_the_pilot_copy():
    """A read-only SELECT on wiley_pilot (10 bundles, none released)."""
    if _pilot("SELECT 1") != "1":
        pytest.skip("wiley_pilot not reachable")
    got = _pilot("SELECT cadence, period_label, (jsonb_typeof(payload) = 'object' AND (payload ? 'release_approval' "
                 "OR payload ? 'publication_snapshot')) AS released FROM forecast_bundle_synthesis "
                 "ORDER BY updated_at DESC NULLS LAST, period_label DESC")
    assert got and got.splitlines()[0].startswith("quarterly|Q4 2026|")


# ── 16. The merge always computes from rows read inside the transaction ─

def test_merge_duplicate_events_requires_compute():
    import inspect
    sig = inspect.signature(DatabaseQueryFacade.merge_duplicate_events)
    assert sig.parameters["compute"].default is inspect.Parameter.empty
    assert not {"links", "urls", "retrieval"} & set(sig.parameters)


# ── Real SQL on a scratch database (skipped without one) ──────────────

def test_ev_007_and_the_delete_on_a_scratch_postgres_database(monkeypatch):
    """ev_005 + ev_007 on a scratch database, a short_usable capture row,
    and the real delete leaving a tombstone with state and figure. Needs
    WILEY_SCRATCH_PG_URL naming a database called scratch*."""
    url = os.environ.get("WILEY_SCRATCH_PG_URL")
    if not url:
        pytest.skip("set WILEY_SCRATCH_PG_URL to a scratch database to run the real SQL")
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    assert make_url(url).database.startswith("scratch"), "only a database named scratch* may be used"
    monkeypatch.setattr(wsc, "_TABLE_SEEN", False)

    def load(name):
        spec = importlib.util.spec_from_file_location(name, ROOT / "alembic" / "versions" / f"{name}.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS wiley_source_captures, articles, raw_articles, extracted_events, "
                          "deleted_events CASCADE"))
        conn.execute(text("DROP FUNCTION IF EXISTS wiley_source_captures_append_only() CASCADE"))
        conn.execute(text("CREATE TABLE articles (uri text PRIMARY KEY, title text, summary text, "
                          "publication_date text)"))
        conn.execute(text("CREATE TABLE raw_articles (uri text PRIMARY KEY, raw_markdown text)"))
        conn.execute(text("CREATE TABLE extracted_events (id serial PRIMARY KEY, cadence varchar(16), "
                          "period_label varchar(64), topic text, actor text, action text, subject text, "
                          "event_date date, source_urls jsonb, event_state text, magnitude_value double precision, "
                          "magnitude_unit text, date_basis text)"))
        # deleted_events as ev_003 creates it.
        conn.execute(text("CREATE TABLE deleted_events (id serial PRIMARY KEY, cadence varchar(16), "
                          "period_label varchar(64), topic text, event_id integer, actor text, action text, "
                          "subject text, event_date text, source_urls jsonb NOT NULL DEFAULT '[]'::jsonb, "
                          "deleted_by text, deleted_at timestamptz NOT NULL DEFAULT now(), reason text)"))
        with Operations.context(MigrationContext.configure(conn)):
            # ev_005 as a site that ran it before short_usable existed.
            old = load("ev_005_source_captures")
            monkeypatch.setattr(old, "QUALITIES", load("ev_007_review3_records").OLD_QUALITIES)
            old.upgrade()
            load("ev_007_review3_records").upgrade()
        conn.execute(text("INSERT INTO extracted_events (cadence, period_label, topic, actor, action, subject, "
                          "event_date, source_urls, event_state, magnitude_value, magnitude_unit, date_basis) "
                          "VALUES ('quarterly', 'Q4 2026', :t, 'IBM', 'announced', 'Starling', '2026-09-01', "
                          "'[\"g\"]', 'announced', 200, 'logical qubits', 'stated')"), {"t": T})

    class DB:
        def _temp_get_connection(self):
            return engine.connect()
    facade = DatabaseQueryFacade(DB(), logging.getLogger("scratch"))
    store = wsc.DbCaptureStore(SimpleNamespace(facade=facade))
    lede = ("IBM unveils Nighthawk quantum processor at its developer conference. IBM said on Tuesday that "
            "it had unveiled Nighthawk, a 120-qubit quantum processor. ") * 4
    rid = store.append({"uri": "s", "text_hash": wsc.text_hash(lede), "text": lede, "chars": len(lede),
                        "quality": "short_usable", "method": "stored_raw", "captured_at": "2026-10-19T10:00:00+00:00",
                        "truncated": False, "error": None, "details": {"chars": len(lede)}})
    assert store.captures_for(["s"])["s"][0]["id"] == rid
    with pytest.raises(Exception):
        store.append({"uri": "s", "text": "x", "chars": 1, "quality": "bogus", "method": "stored_raw",
                      "captured_at": "2026-10-19T10:00:00+00:00", "truncated": False})
    eid = engine.connect().execute(text("SELECT id FROM extracted_events")).scalar()
    assert facade.delete_extracted_event(eid, deleted_by="editor", reason="test")
    (tomb,) = facade.list_deleted_events(cadence="quarterly", period_label="Q4 2026", topic=T)
    assert (tomb["event_state"], tomb["magnitude_value"], tomb["date_basis"]) == ("announced", 200.0, "stated")
    later = new_event("IBM", "completed", "Starling", "2026-09-03", event_state="completed", source_urls=["n"])
    assert wee.distinct_from_deleted(later, tomb)


# ── Follow-up: a grounded report adds a row only when it adds grounding ──

def test_a_reworded_report_of_a_grounded_row_from_the_same_url_does_not_add_a_row():
    row = ev(1, "IBM", "unveiled", "Nighthawk processor", source_urls=["u1"],
             retrieval=grounded("IBM unveiled the Nighthawk processor", "u1"))
    assert wee.source_checked(row)
    f = FakeFacade([row])
    wordings = [("IBM Research", "introduced", "the Nighthawk chip"), ("IBM", "launched", "Nighthawk"),
                ("IBM Corp", "debuted", "its Nighthawk processor"), ("IBM", "showed", "the Nighthawk QPU")]
    fates = [f.upsert_extracted_event_ex(new_event(a, b, c, source_urls=["u1"],
                                                   retrieval=grounded(f"{a} {b} {c}", "u1")),
                                         same_event=_same)["fate"] for a, b, c in wordings]
    assert fates == ["joined_live"] * 4 and len(f.rows) == 1
    # The row's own passage is untouched; the reports are kept as data.
    assert wee.source_checked(f.rows[1])
    assert len([x for x in wee.folded_reports(f.rows[1]) if x["kind"] == "absorbed"]) == 4
    # A grounded report whose checked passage is from a URL the row has no
    # passage for still gets its own linked row: it grounds a source the
    # row lacks. (It shares u1, which is how the row is found.)
    res = f.upsert_extracted_event_ex(new_event("IBM Research", "introduced", "the Nighthawk chip",
                                                source_urls=["u1", "u2"],
                                                retrieval=grounded("IBM introduced Nighthawk", "u2")),
                                      same_event=_same)
    assert res["fate"] == "inserted_grounded" and res["related_id"] == 1 and len(f.rows) == 2


def test_a_judge_reply_of_the_wrong_shape_is_skipped_and_counted(monkeypatch):
    rows = [ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", source_urls=["a"]),
            ev(2, "IonQ Inc", "agreed to buy", "SkyWater", event_state="agreed", source_urls=["b"])]
    f = FakeFacade(rows)
    use_db(monkeypatch, f)

    async def agent(name, payload):
        if name == "wiley_event_reconciler_agent":
            return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IonQ", "action": "agreed to acquire",
                                 "subject": "SkyWater", "event_state": "agreed", "event_date": "2026-10-01"}]}
        return {"verdicts": ["bad", None, {"keep_id": "x", "ok": True}, {"keep_id": 1, "ok": True}]}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent, same_event=_same))
    assert st["bad_verdicts"] == 3 and st["merged"] == 1 and f.rows[2]["merged_into"] == 1

    # A reply that is not a dict, or whose verdicts are not a list, is
    # counted too and leaves the record unjudged instead of crashing.
    async def junk(name, payload):
        if name == "wiley_event_reconciler_agent":
            return await agent(name, payload)
        return ["not", "a", "dict"] if payload else {"verdicts": "ok"}
    f2 = FakeFacade([ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", source_urls=["a"]),
                     ev(2, "IonQ Inc", "agreed to buy", "SkyWater", event_state="agreed", source_urls=["b"])])
    use_db(monkeypatch, f2)
    st2 = run(wee.reconcile_events_for_topic(f2, T, cadence=C, period_label=P, call_agent=junk, same_event=_same))
    assert st2["bad_verdicts"] == 2 and st2["merged"] == 0 and f2.rows[2]["merged_into"] is None


def test_passage_sources_carry_the_article_date_so_relative_dates_resolve():
    """'IBM said on Tuesday' can only be checked against 'on 2026-10-13' if
    Jev knows the article's date (live check 19 Oct 2026: supports 0.99 with
    the date, says_nothing 0.97 without it)."""
    quote = "IBM said on Tuesday that it had unveiled Nighthawk"
    text = "Intro. " + quote + " Outro."
    ret = {"passages": [{"uri": "u", "capture_id": 1, "quote": quote, "start": 7, "end": 7 + len(quote)}]}
    caps = {"u": {"id": 1, "text": text, "publication_date": "2026-10-13T09:00:00+00:00"}}
    src = wee._passage_sources(ret, caps)
    assert src and src[0]["text"].startswith("[Article published 2026-10-13] ")


def test_the_decider_runs_in_passes_and_reads_the_period_once_per_pass(monkeypatch):
    """20 Oct 2026: a merge used to stop the pass and re-read every row and
    every decision, then re-audit all 55,300 pairs, for each merge. Now a
    merge is noted on the context, the pass goes on, and one more pass
    follows; a pass with no merge ends the run."""
    rows = [ev(1, "IBM", "unveiled", "Nighthawk processor", event_state="reported", source_urls=["a"],
               retrieval=grounded("IBM unveiled Nighthawk processor", "a")),
            ev(2, "IBM", "unveiled", "Nighthawk chip", event_state="reported", source_urls=["b"],
               retrieval=grounded("IBM unveiled Nighthawk chip", "b")),
            ev(3, "IonQ", "bought", "SkyWater", event_state="completed", source_urls=["c"]),
            ev(4, "IonQ Inc", "acquired", "SkyWater", event_state="completed", source_urls=["d"])]
    f = FakeFacade(rows)
    use_db(monkeypatch, f)
    reads = {"n": 0}
    real_list = f.list_extracted_events

    def counted(*a, **k):
        reads["n"] += 1
        return real_list(*a, **k)
    monkeypatch.setattr(f, "list_extracted_events", counted)
    same = lambda a, b: 0.97  # noqa: E731
    out = run(wee.decide_duplicates_for_bundle(C, P, same_event=same))
    assert out["merged"] == 2 and out["passes"] == 2 and out["open"] == 2
    assert f.rows[2]["merged_into"] == 1 and f.rows[4]["merged_into"] == 3
    # One read of the rows per pass (the context), plus the audit's own reads
    # are gone: never one per decision.
    assert reads["n"] <= 2 * out["passes"] + 2
    assert wee.audit_duplicate_decisions(C, P) == []
