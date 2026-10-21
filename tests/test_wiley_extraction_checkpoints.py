"""Extraction checkpoints and Jev retries (19 Oct 2026).

A 3.5-hour pass on the wiley_pilot copy read 1,121 batches, then one Jev read
timeout (6 s, no retry) in the write phase failed the stage, threw the read
away and recorded "read 0 of 8957". These tests pin the repair:

- the Jev client tries a transient failure again, and a 4xx not at all;
- every batch the model answers is stored under the run id, and a resume
  calls the model only for batches it has not stored;
- a failure in the write phase carries what was read and written.
"""
import asyncio
import io
import json
import urllib.error
from datetime import date
from types import SimpleNamespace

import app.services.typesafe_client as tc
import app.services.wiley_event_extraction as wee

C, P, T = "quarterly", "Q4 2026", "Quantum Advantage"


def run(coro):
    return asyncio.run(coro)


# ── Jev client ──

class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _ok_body():
    return _Resp(json.dumps({"model": "m", "answers": {"q": {"p": {"yes": 0.9}}}, "usage": {}}).encode())


def test_jev_client_retries_a_timeout_then_answers(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(timeout)
        if len(calls) < 3:
            raise TimeoutError("The read operation timed out")
        return _ok_body()
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setenv("TYPESAFE_RETRIES", "2")
    monkeypatch.setattr(tc.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(tc.time, "sleep", lambda s: None)
    monkeypatch.setattr(tc, "_log_usage", lambda *a, **k: None)
    out = tc.system_one({"s": 1}, {"q": {"type": "bool"}})
    assert out and "answers" in out and len(calls) == 3


def test_jev_client_gives_up_after_its_retries_and_never_retries_a_4xx(monkeypatch):
    calls = []

    def always_timeout(req, timeout=None):
        calls.append(1)
        raise TimeoutError("timed out")
    monkeypatch.setenv("TYPESAFE_API_KEY", "k")
    monkeypatch.setenv("TYPESAFE_RETRIES", "2")
    monkeypatch.setattr(tc.urllib.request, "urlopen", always_timeout)
    monkeypatch.setattr(tc.time, "sleep", lambda s: None)
    monkeypatch.setattr(tc, "_log_usage", lambda *a, **k: None)
    assert tc.system_one({"s": 1}, {"q": {}}) is None and len(calls) == 3

    calls.clear()

    def bad_request(req, timeout=None):
        calls.append(1)
        raise urllib.error.HTTPError("u", 422, "Unprocessable", {}, io.BytesIO(b"{}"))
    monkeypatch.setattr(tc.urllib.request, "urlopen", bad_request)
    assert tc.system_one({"s": 1}, {"q": {}}) is None and len(calls) == 1

    calls.clear()

    def server_error_then_ok(req, timeout=None):
        calls.append(1)
        if len(calls) == 1:
            raise urllib.error.HTTPError("u", 503, "busy", {}, io.BytesIO(b""))
        return _ok_body()
    monkeypatch.setattr(tc.urllib.request, "urlopen", server_error_then_ok)
    assert tc.system_one({"s": 1}, {"q": {}}) is not None and len(calls) == 2


# ── Checkpoints ──

class Fac:
    def __init__(self):
        self.rows = []

    def upsert_extracted_event_ex(self, row, same_event=None):
        self.rows.append(row)
        return {"id": len(self.rows), "fate": "inserted"}


def _articles(n):
    return [{"uri": f"u{i}", "title": f"IBM news {i}", "summary": "s", "publication_date": "2026-10-02"}
            for i in range(n)]


def _event(i):
    return {"actor": "IBM", "action": "unveiled", "subject": f"chip {i}", "source_index": 0,
            "event_date": "2026-10-01", "confidence": 0.9}


def test_a_resume_reuses_every_stored_batch_and_calls_the_model_only_for_the_rest():
    calls = []

    async def call(batch):
        calls.append([a["uri"] for a in batch])
        return {"events": [_event(batch[0]["uri"])]}
    arts = _articles(20)  # three batches of 8, 8, 4
    ck = wee.MemoryCheckpoint()
    fac = Fac()
    res = run(wee.extract_events_for_articles(SimpleNamespace(facade=fac), T, {}, arts, cadence=C, period_label=P,
                                              not_before=date(2026, 9, 21), as_of=date(2026, 10, 17), call=call,
                                              use_captures=False, checkpoint=ck))
    assert len(calls) == 3 and res["checkpoint"] == {"reused": 0, "stored": 3, "disabled": None}
    assert res["articles_returned"] == 20 and res["articles_read"] == 20 and len(fac.rows) == 3

    # The same run again: no model call, and no write either. Each batch's
    # write is recorded on its checkpoint (20 Oct 2026), so the resume
    # replays the counts instead of upserting the same events again.
    calls.clear()
    fac2 = Fac()
    ck.reused = ck.stored = 0
    res2 = run(wee.extract_events_for_articles(SimpleNamespace(facade=fac2), T, {}, arts, cadence=C, period_label=P,
                                               not_before=date(2026, 9, 21), as_of=date(2026, 10, 17), call=call,
                                               use_captures=False, checkpoint=ck))
    assert calls == [] and res2["checkpoint"]["reused"] == 3 and fac2.rows == []
    assert res2["batches_reused_written"] == 3
    assert res2["articles_read"] == 20 and res2["events_persisted"] == 3 and res2["fates"] == res["fates"]
    assert sorted(res2["read_uris"]) == sorted(res["read_uris"])
    assert all(b.get("reused_written") for b in res2["batches"])
    assert all(isinstance(v, dict) and v.get("written") for v in ck.data.values())

    # One more article: every stored batch is reused, including the short
    # last one (an appended article used to join it and change its key),
    # and the model reads only the new article.
    calls.clear()
    ck.reused = ck.stored = 0
    more = arts + [{"uri": "u99", "title": "t", "summary": "s", "publication_date": "2026-10-03"}]
    res3 = run(wee.extract_events_for_articles(SimpleNamespace(facade=Fac()), T, {}, more,
                                               cadence=C, period_label=P, not_before=date(2026, 9, 21),
                                               as_of=date(2026, 10, 17), call=call, use_captures=False,
                                               checkpoint=ck))
    assert calls == [["u99"]] and res3["checkpoint"] == {"reused": 3, "stored": 1, "disabled": None}

    # An article inserted in the middle of the window (a hand-added row, a
    # late arrival) must not shift every later batch to a new key: the
    # stored batches are reused wherever their articles now sit, and only
    # the new article goes to the model.
    calls.clear()
    ck.reused = ck.stored = 0
    mid = arts[:3] + [{"uri": "u55", "title": "t", "summary": "s", "publication_date": "2026-10-02"}] + arts[3:]
    res4 = run(wee.extract_events_for_articles(SimpleNamespace(facade=Fac()), T, {}, mid,
                                               cadence=C, period_label=P, not_before=date(2026, 9, 21),
                                               as_of=date(2026, 10, 17), call=call, use_captures=False,
                                               checkpoint=ck))
    assert calls == [["u55"]] and res4["checkpoint"] == {"reused": 3, "stored": 1, "disabled": None}
    assert res4["articles_read"] == 21


def test_a_batch_whose_write_failed_is_written_on_the_resume():
    async def call(batch):
        return {"events": [_event(batch[0]["uri"])]}

    class JevDies(Fac):
        def upsert_extracted_event_ex(self, row, same_event=None):
            if len(self.rows) == 1:
                raise wee.JevUnavailable("Jev gave no same-event answer")
            return super().upsert_extracted_event_ex(row, same_event)
    ck = wee.MemoryCheckpoint()
    try:
        run(wee.extract_events_for_articles(SimpleNamespace(facade=JevDies()), T, {}, _articles(16), cadence=C,
                                            period_label=P, not_before=date(2026, 9, 21), as_of=date(2026, 10, 17),
                                            call=call, use_captures=False, checkpoint=ck))
        assert False
    except wee.JevUnavailable:
        pass
    # Batch 1 was written and carries its record; batch 2 was read but not written.
    written = [bool(wee._record_parts(v)[1]) for v in ck.data.values()]
    assert sorted(written) == [False, True]
    class Later(Fac):  # ids a real database would not reuse
        def upsert_extracted_event_ex(self, row, same_event=None):
            r = super().upsert_extracted_event_ex(row, same_event)
            return {**r, "id": r["id"] + 100}
    fac = Later()
    res = run(wee.extract_events_for_articles(SimpleNamespace(facade=fac), T, {}, _articles(16), cadence=C,
                                              period_label=P, not_before=date(2026, 9, 21), as_of=date(2026, 10, 17),
                                              call=call, use_captures=False, checkpoint=ck))
    assert len(fac.rows) == 1 and res["batches_reused_written"] == 1 and res["events_persisted"] == 2
    assert all(wee._record_parts(v)[1] for v in ck.data.values())


def test_a_failed_leaf_is_not_a_checkpoint_and_is_called_again():
    down = {"u0"}

    async def call(batch):
        # Every leaf holding u0 fails, down to the single article: the
        # batch comes back with one failed leaf, so it is not a checkpoint.
        if any(a["uri"] in down for a in batch):
            raise RuntimeError("model down")
        return {"events": [_event(batch[0]["uri"])]}
    arts = _articles(8)
    ck = wee.MemoryCheckpoint()
    res = run(wee.extract_events_for_articles(SimpleNamespace(facade=Fac()), T, {}, arts, cadence=C, period_label=P,
                                              not_before=date(2026, 9, 21), as_of=date(2026, 10, 17), call=call,
                                              use_captures=False, checkpoint=ck))
    assert res["batches"][0]["status"] == "failed" and res["batches"][0]["failed_uris"] == ["u0"]
    assert ck.stored == 0 and res["articles_returned"] == 7
    down.clear()
    run(wee.extract_events_for_articles(SimpleNamespace(facade=Fac()), T, {}, arts, cadence=C, period_label=P,
                                        not_before=date(2026, 9, 21), as_of=date(2026, 10, 17), call=call,
                                        use_captures=False, checkpoint=ck))
    assert ck.stored == 1


def test_a_write_phase_failure_carries_what_was_read_and_written():
    async def call(batch):
        return {"events": [_event(batch[0]["uri"])]}

    class JevDies(Fac):
        def upsert_extracted_event_ex(self, row, same_event=None):
            if len(self.rows) == 1:
                raise wee.JevUnavailable("Jev gave no same-event answer for a new event against row 7")
            return super().upsert_extracted_event_ex(row, same_event)
    ck = wee.MemoryCheckpoint()
    try:
        run(wee.extract_events_for_articles(SimpleNamespace(facade=JevDies()), T, {}, _articles(16), cadence=C,
                                            period_label=P, not_before=date(2026, 9, 21), as_of=date(2026, 10, 17),
                                            call=call, use_captures=False, checkpoint=ck))
        assert False, "the stage must fail on a Jev outage"
    except wee.JevUnavailable as e:
        partial = e.partial
    assert partial["articles_returned"] == 16 and ck.stored == 2
    assert partial["write_failed_at"]["batches_written"] == 1 and partial["write_failed_at"]["batches_total"] == 2
    assert "Jev gave no same-event answer" in partial["write_failed_at"]["error"]


def test_a_checkpoint_store_without_the_table_turns_itself_off_and_the_run_goes_on():
    class NoTable:
        def extraction_batch_get(self, *a):
            raise RuntimeError('relation "wiley_extraction_batches" does not exist')

        def extraction_batch_put(self, *a):
            raise AssertionError("never reached once disabled")
    ck = wee.ExtractionCheckpoint(SimpleNamespace(facade=NoTable()), "run1", C, P, T)
    assert ck.get("k") is None and ck.disabled and "does not exist" in ck.disabled
    ck.put("k", ["u"], [])
    assert ck.stored == 0


def test_the_batch_key_changes_with_the_capture_text_and_the_scenarios():
    arts = _articles(2)
    k1 = wee._batch_key(arts, None, [{"name": "A"}])
    assert k1 == wee._batch_key(list(arts), None, [{"name": "A"}])
    assert k1 != wee._batch_key(arts, None, [{"name": "B"}])
    assert k1 != wee._batch_key(arts, {"u0": {"text_hash": "h1"}}, [{"name": "A"}])
    assert wee._batch_key(arts, {"u0": {"text_hash": "h1"}}, [{"name": "A"}]) != \
        wee._batch_key(arts, {"u0": {"text_hash": "h2"}}, [{"name": "A"}])


# ── Protocol checker issues are named, not summarised as "revise" ──

def test_every_open_checker_issue_is_named_in_coverage_reasons():
    from app.services import wiley_evidence_search as wes
    protocol = {"scenario_name": "S", "claim": "c", "components": [], "conditions": [],
                "check_result": {"verdict": "revise", "issues": [
                    {"where": "components[3].claim", "problem": "imports the overlay's 1,500-qubit figure",
                     "fix": "state it as the forecast does"},
                    {"where": "conditions[6]", "problem": "built on the overlay figure"},
                    "not a dict", {"where": "x"}]}}
    lines = wes.checker_issues(protocol)
    assert lines == ["protocol checker: components[3].claim: imports the overlay's 1,500-qubit figure",
                     "protocol checker: conditions[6]: built on the overlay figure"]
    assert wes.checker_issues({"check_result": {"verdict": "pass"}}) == []


# ── Protocol faithfulness detector ──

def test_a_figure_or_overlay_mention_outside_the_forecast_text_is_a_structural_fault():
    from app.services import wiley_evidence_search as wes
    forecast = [{"title": "Logical Qubit Transition Reshapes Hardware Roadmaps", "timeframe": "2029-2037",
                 "description": "Providers shift from physical to logical qubits. The transition creates "
                                "opportunities for early adopters."}]
    protocol = {"claim": "Providers shift to logical qubits. The overlay (not the forecast text) adds a "
                         "1,500-qubit threshold for mid-size enterprises.",
                "components": [{"id": "c1", "claim": "Providers announce roadmaps by 2037."},
                               {"id": "c3", "claim": "A system at roughly the 1500-qubit threshold reaches "
                                                     "mid-size enterprises."}],
                "conditions": [{"id": "c1.s1", "text": "A provider publishes a logical-qubit roadmap.",
                                "observable": "The overlay's 1,500-qubit figure may appear here."}]}
    out = wes.faithfulness_problems(protocol, forecast)
    assert any(o.startswith("claim mentions the overlay") for o in out)
    assert any("claim contains the figure '1,500'" in o for o in out)
    assert any("components[1].claim contains the figure '1500'" in o for o in out)
    # The forecast's own year is allowed; the observable is not checked.
    assert not any("2037" in o for o in out) and not any("conditions[0]" in o for o in out)
    assert wes.faithfulness_problems({"claim": "Providers shift to logical qubits by 2037.", "components": [],
                                      "conditions": []}, forecast) == []


# ── Reconcile's candidate-pair scan ──

def test_the_fast_candidate_pair_scan_matches_the_double_loop():
    import random
    rnd = random.Random(7)
    actors = ["IBM", "Google Quantum AI", "IonQ", "Quantinuum", "QuEra", "PsiQuantum", "Microsoft", "Rigetti"]
    subjects = ["logical qubit roadmap", "error correction milestone", "Nighthawk processor", "fault-tolerant target",
                "quantum advantage claim", "funding round", "SkyWater acquisition", "qubit count record"]
    rows = []
    for i in range(160):
        d = f"2026-{rnd.choice(['09', '10'])}-{rnd.randint(1, 28):02d}" if rnd.random() > 0.08 else None
        rows.append({"id": i, "actor": rnd.choice(actors), "subject": rnd.choice(subjects), "event_date": d,
                     "source_urls": [f"https://ex.com/{rnd.randint(1, 40)}"]})
    generic = wee.pair_generic_words("Quantum Advantage", ["Quantum Computing"])
    assert "quantum" in generic and "computing" in generic and "advantage" in generic and "inc" in generic
    assert wee._candidate_pairs(rows, generic) == wee._candidate_pairs_slow(rows, generic)
    assert wee._candidate_pairs(rows) == wee._candidate_pairs_slow(rows)
    assert len(wee._candidate_pairs(rows, generic)) > 0
    assert wee._candidate_pairs([]) == [] and wee._candidate_pairs(rows[:1]) == []


def test_the_measured_pair_rule_needs_two_specific_words_or_one_and_a_shared_source():
    """20 Oct 2026, wiley_pilot: pairs sharing one specific word and no URL
    were the same event 0.2% of the time; see pair_is_candidate."""
    g = wee.pair_generic_words("Quantum Advantage", ["Quantum Computing"])
    a = {"actor": "IBM Quantum", "subject": "Nighthawk processor", "event_date": "2026-10-01",
         "source_urls": ["https://ex.com/1"]}
    b = {"actor": "IBM", "subject": "Nighthawk chip", "event_date": "2026-10-02", "source_urls": ["https://ex.com/2"]}
    assert wee.specific_shared(a, b, g) == 2 and wee.pair_is_candidate(a, b, g)
    # Only "quantum" and "researchers" in common: generic, not a candidate.
    c = {"actor": "University researchers", "subject": "quantum error correction", "event_date": "2026-10-02",
         "source_urls": ["https://ex.com/3"]}
    d = {"actor": "Quantum researchers", "subject": "silicon qubits", "event_date": "2026-10-03",
         "source_urls": ["https://ex.com/4"]}
    assert wee.could_be_same(c, d) and not wee.pair_is_candidate(c, d, g)
    # One specific word plus a shared source URL is a candidate.
    e = {"actor": "IBM", "subject": "quantum roadmap", "event_date": "2026-10-02", "source_urls": ["https://ex.com/9"]}
    f = {"actor": "IBM", "subject": "logical qubits", "event_date": "2026-10-03", "source_urls": ["https://ex.com/9"]}
    assert wee.specific_shared(e, f, g) == 1 and wee.pair_is_candidate(e, f, g)
    assert not wee.pair_is_candidate(e, {**f, "source_urls": ["https://ex.com/8"]}, g)
    # The 7-day rule still applies.
    assert not wee.pair_is_candidate(a, {**b, "event_date": "2026-10-20"}, g)


# ── The duplicate decider: same pairing rule, one read per pass ──

def test_near_duplicate_pairs_counts_the_topic_words_as_generic():
    rows = [{"id": 1, "topic": "Quantum Advantage", "actor": "Quantum researchers", "subject": "quantum computing study",
             "event_date": "2026-10-01", "source_urls": ["u1"], "confidence": 0.8},
            {"id": 2, "topic": "Quantum Advantage", "actor": "Quantum team", "subject": "quantum computing grant",
             "event_date": "2026-10-02", "source_urls": ["u2"], "confidence": 0.7},
            {"id": 3, "topic": "Quantum Advantage", "actor": "IBM", "subject": "Nighthawk processor",
             "event_date": "2026-10-02", "source_urls": ["u3"], "confidence": 0.9},
            {"id": 4, "topic": "Quantum Advantage", "actor": "IBM Quantum", "subject": "Nighthawk chip",
             "event_date": "2026-10-03", "source_urls": ["u4"], "confidence": 0.6}]
    pairs = wee.near_duplicate_pairs(rows)
    assert [(p["a"], p["b"]) for p in pairs] == [(3, 4)]


def test_record_duplicate_decision_reads_once_per_context_and_sees_its_own_decisions():
    reads = {"rows": 0, "payload": 0}
    written = {}

    class Fac:
        def list_extracted_events(self, **kw):
            reads["rows"] += 1
            return [{"id": 1, "actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "event_date": "2026-10-01",
                     "topic": "T", "source_urls": ["u1"]},
                    {"id": 2, "actor": "IBM", "action": "announced", "subject": "Nighthawk chip",
                     "event_date": "2026-10-01", "topic": "T", "source_urls": ["u2"]},
                    {"id": 3, "actor": "IonQ", "action": "bought", "subject": "SkyWater", "event_date": "2026-10-01",
                     "topic": "T", "source_urls": ["u3"]}]

        def get_forecast_bundle_synthesis(self, c, p):
            reads["payload"] += 1
            return {"payload": {"duplicate_review": {}}}

        def set_bundle_payload_path(self, c, p, section, key, entry):
            written[key] = entry
    db = SimpleNamespace(facade=Fac())
    ctx = wee.DecisionContext(db, C, P)
    assert reads == {"rows": 1, "payload": 1}
    e1 = wee.record_duplicate_decision(C, P, 1, 2, "distinct", "Jev 0.1", "jev same-event check", db=db, ctx=ctx)
    e2 = wee.record_duplicate_decision(C, P, 1, 3, "distinct", "Jev 0.2", "jev same-event check", db=db, ctx=ctx)
    assert reads == {"rows": 1, "payload": 1} and len(written) == 2
    assert e1["decision"] == "distinct" and e2["decision"] == "distinct"
    # The decision just made is visible to the next one through the context.
    again = wee.record_duplicate_decision(C, P, 1, 2, "distinct", "again", "hand (analyst)", db=db, ctx=ctx)
    assert again["decided_by"] == "hand (analyst)"
    kept = wee.record_duplicate_decision(C, P, 1, 2, "distinct", "auto again", "jev same-event check", db=db, ctx=ctx)
    assert kept["decided_by"] == "hand (analyst)", "a hand decision stands and is read from the context"
    # Without a context the function reads for itself, as before.
    wee.record_duplicate_decision(C, P, 2, 3, "distinct", "x", "jev same-event check", db=db)
    assert reads == {"rows": 2, "payload": 2}


def test_a_decider_pass_writes_its_distinct_decisions_once_and_asks_jev_in_parallel():
    """20 Oct 2026: the build's decider stage rewrote the multi-megabyte
    payload once per decision and asked Jev one pair at a time (a pair every
    two seconds over about 1,400 pairs). A pass now asks Jev
    _DECIDER_JEV_WORKERS pairs at a time and writes its "distinct" decisions
    in one statement; a merge still writes at once with its rows."""
    import asyncio, threading, time
    from types import SimpleNamespace
    from app.services import wiley_event_extraction as wee
    rows = [{"id": i, "actor": "IonQ", "action": "opened", "subject": f"centre {i}", "event_date": "2026-10-01",
             "topic": "T", "source_urls": [f"u{i}"], "event_state": "announced"} for i in range(1, 8)]
    writes = {"path": 0, "merge": 0, "entries": {}}

    class Fac:
        def list_extracted_events(self, **kw):
            return [dict(r) for r in rows]

        def get_forecast_bundle_synthesis(self, c, p):
            return {"payload": {"duplicate_review": {}}}

        def set_bundle_payload_path(self, c, p, section, key, entry):
            writes["path"] += 1

        def merge_bundle_payload_section(self, c, p, section, entries):
            writes["merge"] += 1
            writes["entries"].update(entries)
            return True
    db = SimpleNamespace(facade=Fac())
    pairs = [{"a": 1, "b": j} for j in range(2, 8)]  # six pairs, all below the same-event bar
    in_flight = {"now": 0, "max": 0}
    lock = threading.Lock()

    def jev(a, b):
        with lock:
            in_flight["now"] += 1
            in_flight["max"] = max(in_flight["max"], in_flight["now"])
        time.sleep(0.05)
        with lock:
            in_flight["now"] -= 1
        return 0.2
    ctx = wee.DecisionContext(db, "quarterly", "Q4 2026")
    ctx.batch = True
    out = {"open": 6, "distinct": 0, "merged": 0, "kept_apart_unmerged": 0, "kept_apart_pairs": [], "passes": 1}
    merged = asyncio.run(wee._decide_pairs("quarterly", "Q4 2026", pairs, {r["id"]: r for r in rows}, jev, out,
                                           ctx=ctx))
    assert merged is False and out["distinct"] == 6 and in_flight["max"] > 1
    assert writes["path"] == 0 and len(ctx.pending) == 6 and len(ctx.review) == 6
    assert ctx.flush(db, "quarterly", "Q4 2026") == 6 and writes["merge"] == 1 and len(writes["entries"]) == 6
    assert ctx.pending == {} and ctx.flush(db, "quarterly", "Q4 2026") == 0 and writes["merge"] == 1
