"""Review 6 (19 Oct 2026), group B: extraction records.

Passages kept for other wording are re-checked, reconcile writes each
record in one locked transaction (and never collides with a group row's
key), stale coverage lines are redone, the precedence stage is gone from
the event pipeline, development links are readable, provider text is only
an outside hit's text, fetches go to missing text first, a quote is looked
for past a link line, a month is not a stated day, and one rule says when
two reports differ.

Most tests use the in-memory facade (the real orchestration, fake SQL).
The tests marked "scratch" run the real SQL on a scratch Postgres database
(WILEY_SCRATCH_PG_URL, a database named scratch*), and skip without one.
"""
import asyncio
import copy
import importlib.util
import json
import logging
import pathlib

import pytest

import app.services.wiley_event_extraction as wee
import app.services.wiley_source_capture as wsc
from app.database_query_facade import DatabaseQueryFacade
from tests.test_wiley_record_integrity import (  # noqa: F401  (the guards are autouse fixtures)
    _EE_BASE_DDL, C, P, T, FakeFacade, ev, grounded, new_event, no_real_db, no_real_jev, use_db)

ROOT = pathlib.Path(__file__).resolve().parents[1]


def run(coro):
    return asyncio.run(coro)


def _same(a, b):
    return 0.9


def _supports(row, sources):
    return {"relation": "supports", "per_source": [True] * len(sources)}


def _says_nothing(row, sources):
    return {"relation": "says_nothing", "per_source": [False] * len(sources)}


def _agents(records, verdicts, calls, on_judge=None):
    async def call(name, payload):
        calls.append((name, payload))
        if name == "wiley_event_reconciler_agent":
            return {"records": records}
        if on_judge:
            on_judge()
        return {"verdicts": verdicts}
    return call


def _stamped(row, quote, uri, cid=1):
    """A checked passage stamped for ``row``'s wording."""
    return {"uri": uri, "capture_id": cid, "quote": quote, "start": 0, "end": len(quote), "check": "supports",
            "event_text_hash": wee.event_text_hash(row)}


# ── 1. Passages kept for other wording ─────────────────────────────────

def test_a_stateless_row_takes_the_state_and_the_passage_stamped_for_it():
    """The split compares against the row as it will be after the merge."""
    legacy = ev(1, "IBM", "unveiled", "Nighthawk processor", event_state=None, source_urls=["u0"])
    f = FakeFacade([legacy])
    rep = new_event("IBM", "unveiled", "Nighthawk processor", event_state="completed", source_urls=["u1"])
    rep["retrieval"] = {"grounding": "passage", "passages": [_stamped(rep, "IBM unveiled Nighthawk", "u1")]}
    assert f.upsert_extracted_event_ex(rep, same_event=_same)["fate"] == "merged_existing"
    row = f.rows[1]
    assert row["event_state"] == "completed" and "passages_other_wording" not in row["retrieval"]
    assert wee.source_checked(row)


def _other_wording_row():
    """A legacy row and a same-key report whose unit is worded differently:
    merge_event_fields keeps the report's passage apart."""
    legacy = ev(1, "Acme", "raised", "Series B", magnitude_value=40, magnitude_unit="million USD",
                source_urls=["u0"])
    f = FakeFacade([legacy])
    rep = new_event("Acme", "raised", "Series B", magnitude_value=40, magnitude_unit="USD million",
                    source_urls=["u1"])
    rep["retrieval"] = {"grounding": "passage", "passages": [_stamped(rep, "Acme raised $40 million", "u1")]}
    assert f.upsert_extracted_event_ex(rep, same_event=_same)["fate"] == "merged_existing"
    ret = f.rows[1]["retrieval"]
    assert ret["passages_other_wording"][0]["needs_check"] and not wee.source_checked(f.rows[1])
    return f


def test_reconcile_rechecks_passages_kept_for_other_wording():
    f = _other_wording_row()
    seen = []

    def check(row, sources):
        seen.append(wee._event_claim(row))
        return _supports(row, sources)
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=_agents([], [], []),
                                            same_event=_same, passage_check=check))
    row = f.rows[1]
    # Checked against the row's own wording, then stamped with it.
    assert seen == ["Acme raised Series B (40 million USD); stage: completed; on 2026-10-01"]
    assert wee.source_checked(row) and "passages_other_wording" not in row["retrieval"]
    assert row["retrieval"]["passages"][0]["event_text_hash"] == wee.event_text_hash(row)
    assert st["other_wording"]["supports"] == 1 and st["other_wording"]["written"] == 1


def test_a_passage_that_does_not_state_the_row_moves_to_unsupported():
    f = _other_wording_row()
    run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=_agents([], [], []),
                                       same_event=_same, passage_check=_says_nothing))
    ret = f.rows[1]["retrieval"]
    assert not wee.source_checked(f.rows[1]) and "passages_other_wording" not in ret
    assert ret["passages_unsupported"][0]["check"] == "says_nothing"
    assert f.rows[1]["requires_review"] is False  # a failed re-check of another report holds nothing


def test_no_answer_leaves_the_passages_waiting_and_the_stage_failed():
    f = _other_wording_row()
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=_agents([], [], []),
                                            same_event=_same, passage_check=lambda r, s: None))
    assert f.rows[1]["retrieval"]["passages_other_wording"][0]["needs_check"]
    assert st["passages_unchecked"] == 1 and wee._stage_failed(st)


def test_a_row_reworded_meanwhile_is_not_written():
    f = _other_wording_row()

    def check(row, sources):
        f.rows[1]["subject"] = "Series B round"  # an analyst edit while Jev answers
        return _supports(row, sources)
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=_agents([], [], []),
                                            same_event=_same, passage_check=check))
    assert st["other_wording"]["changed"] == 1 and f.rows[1]["retrieval"]["passages_other_wording"]


# ── 2. Reconcile: survivor by key, key conflicts, locked writes ────────

def _pair():
    a = ev(1, "IBM", "unveiled", "Nighthawk", source_urls=["a"], event_state="completed")
    b = ev(2, "IBM Research", "introduced", "the Nighthawk chip", source_urls=["b"], event_state="completed",
           retrieval=grounded("IBM introduced the Nighthawk chip", "b"))
    return a, b


def _b_wording(keep=1, merge=(2,)):
    return {"keep_id": keep, "merge_ids": list(merge), "actor": "IBM Research", "action": "introduced",
            "subject": "the Nighthawk chip", "event_state": "completed", "event_date": "2026-10-01"}


def test_a_record_with_a_group_rows_key_keeps_that_row():
    """The writer copied the grounded row's wording onto the other row: that
    row survives, so nothing collides and its passages still count."""
    f = FakeFacade(list(_pair()))
    st = run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P, call_agent=_agents([_b_wording()], [{"keep_id": 1, "ok": True}], []),
        same_event=_same, passage_check=_supports))
    assert st["records"] == 1 and st["survivor_by_key"] == 1
    assert f.rows[1]["merged_into"] == 2 and f.rows[2]["merged_into"] is None
    assert wee.source_checked(f.rows[2]) and set(f.rows[2]["source_urls"]) == {"a", "b"}


def test_a_key_held_by_a_row_outside_the_group_refuses_the_record():
    a, b = _pair()
    gone = ev(9, "IBM", "launched", "Nighthawk", source_urls=["z"], merged_into=4, include_in_deck=False)
    other = ev(4, "IBM", "launched", "Nighthawk system", source_urls=["y"])
    f = FakeFacade([a, b, gone, other])
    before = copy.deepcopy(f.rows)
    rec = {**_b_wording(), "actor": "IBM", "action": "launched", "subject": "Nighthawk"}
    calls = []
    st = run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P, call_agent=_agents([rec], [{"keep_id": 1, "ok": True}], calls),
        same_event=lambda x, y: 0.9 if {x["id"], y["id"]} == {1, 2} else 0.0, passage_check=_supports))
    assert st["key_conflicts"] == 1 and st["records"] == 0 and st["merged"] == 0
    assert {i: f.rows[i] for i in (1, 2, 4, 9)} == {i: before[i] for i in (1, 2, 4, 9)}
    # Refused as a provisional distinct, so a later run may still merge.
    (entry,) = f.payload["duplicate_review"].values()
    assert entry["decision"] == "distinct" and entry["provisional"] is True


def test_a_lock_and_a_source_added_while_the_judge_reads_are_kept(monkeypatch):
    a, b = _pair()
    f = FakeFacade([a, b])
    use_db(monkeypatch, f)
    lock = {"scenario": "Hype Correction", "direction": "counters", "locked": True, "decided_by": "hand: editor"}

    def analyst():
        f.rows[2]["scenario_relevance"] = [lock]
        f.rows[2]["source_urls"] = ["b", "c"]
    st = run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P,
        call_agent=_agents([_b_wording(keep=2, merge=(1,))], [{"keep_id": 2, "ok": True}], [], on_judge=analyst),
        same_event=_same, passage_check=_supports))
    assert st["records"] == 1
    assert lock in f.rows[2]["scenario_relevance"] and set(f.rows[2]["source_urls"]) == {"a", "b", "c"}


def test_a_row_reworded_while_the_judge_reads_leaves_the_group_for_the_next_run():
    a, b = _pair()
    f = FakeFacade([a, b])

    def analyst():
        f.rows[1]["subject"] = "Nighthawk processor"
    st = run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P,
        call_agent=_agents([_b_wording(keep=2, merge=(1,))], [{"keep_id": 2, "ok": True}], [], on_judge=analyst),
        same_event=_same, passage_check=_supports))
    assert st["changed_meanwhile"] == 1 and st["records"] == 0
    assert f.rows[1]["merged_into"] is None and f.rows[1]["subject"] == "Nighthawk processor"
    assert "duplicate_review" not in f.payload  # no decision: the next run decides


# ── 3. One rule for "these reports differ" ─────────────────────────────

def test_proposed_and_agreed_stay_apart_everywhere():
    a = ev(1, "Acme", "proposed", "merger with QubitCo", event_state="proposed", source_urls=["a"])
    b = ev(2, "Acme", "agreed", "merger with QubitCo", event_state="agreed", source_urls=["b"])
    assert wee.distinct_report(a, b) and wee.state_change(a, b) and wee.reports_differ(a, b)
    f = FakeFacade([a, b])
    calls = []
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=_agents([], [], calls),
                                            same_event=_same))
    assert st["kept_apart_by_stage"] == 1 and calls == [] and f.rows[2]["merged_into"] is None
    # A vague state still joins any state, and a withdrawal never does.
    assert not wee.state_change({"event_state": "reported"}, {"event_state": "agreed"})
    assert wee.state_change({"event_state": None}, {"event_state": "withdrawn"})
    # Under one key a stage change is a contradiction, not a merge.
    assert wee.same_key_contradiction({"event_state": "announced"}, {"event_state": "completed"})


# ── 4. Coverage lines follow the frozen window ─────────────────────────

class _CovFacade(FakeFacade):
    def __init__(self, wc, counts, locked=()):
        super().__init__(payload={"window": {"start": "2026-09-21", "as_of": "2026-10-19"}, "whats_changed": wc})
        self.counts, self.locked = counts, list(locked)

    def count_relevant_articles_for_topic_window(self, topic, start, end):
        return self.counts[start]

    def get_forecast_bundle_synthesis(self, cadence, period_label):
        return {**super().get_forecast_bundle_synthesis(cadence, period_label), "locked_keys": self.locked}


OLD_LINE = "Quantum Advantage: press coverage more than doubled (1857 vs 428 on-topic articles)"


def test_stale_computed_lines_are_redone_for_the_frozen_window():
    """wiley_pilot Q4: the old 90-day rule said "more than doubled"; the
    frozen window gives 694 vs 630, under the 35% bar, so no line."""
    f = _CovFacade({"coverage_shifts": [OLD_LINE]}, {"2026-09-21": 694, "2026-08-23": 630})
    wee._sync_events_into_payload(f, C, P)
    wc = f.payload["whats_changed"]
    assert wc["coverage_shifts"] == [] and wc["coverage_shifts_auto"]["window"] == ["2026-09-21", "2026-10-19"]
    # Same window next time: not recomputed.
    f.counts = None
    wee._sync_events_into_payload(f, C, P)
    # A changed window is recomputed again.
    f.payload["window"] = {"start": "2026-09-22", "as_of": "2026-10-19"}
    f.counts = {"2026-09-22": 900, "2026-08-25": 400}
    wee._sync_events_into_payload(f, C, P)
    assert f.payload["whats_changed"]["coverage_shifts"] == [
        "Quantum Advantage: press coverage more than doubled (900 vs 400 on-topic articles)"]


def test_an_analysts_lines_and_a_locked_key_stay():
    mine = ["Quantum Advantage: trade press attention moved to error correction"]
    f = _CovFacade({"coverage_shifts": mine}, None)
    wee._sync_events_into_payload(f, C, P)
    assert f.payload["whats_changed"]["coverage_shifts"] == mine
    # Computed lines an analyst edited are the analyst's.
    edited = {"coverage_shifts": [OLD_LINE + " (checked)"],
              "coverage_shifts_auto": {"window": ["2026-01-01", "2026-02-01"], "lines": [OLD_LINE]}}
    f = _CovFacade(edited, None)
    wee._sync_events_into_payload(f, C, P)
    assert f.payload["whats_changed"]["coverage_shifts"] == [OLD_LINE + " (checked)"]
    f = _CovFacade({"coverage_shifts": [OLD_LINE]}, None, locked=["whats_changed.coverage_shifts"])
    wee._sync_events_into_payload(f, C, P)
    assert f.payload["whats_changed"]["coverage_shifts"] == [OLD_LINE]


# ── 5. Development links are readable ─────────────────────────────────

def test_rows_linked_as_one_development_share_an_id():
    rows = [ev(1, "Acme", "agreed", "deal", event_state="agreed"),
            ev(2, "Acme", "completed", "deal", event_state="completed",
               retrieval={"development": {"related_row": 1, "why": "state agreed vs completed"}}),
            ev(3, "Acme", "closed", "deal", merged_into=2, include_in_deck=False),
            ev(4, "Other", "did", "thing"),
            ev(5, "Acme", "won", "approval", retrieval={"development": {"related_row": "x"}})]
    got = wee.development_ids(rows)
    assert got[1] == got[2] == got[3] == 1 and got[4] == 4 and got[5] == 5


# ── 6. Provider text, fetch order, truncation ─────────────────────────

TITLE = "IBM unveils Nighthawk quantum processor"
BODY = ("IBM said on Tuesday that it had unveiled Nighthawk, a 120-qubit quantum processor, at its "
        "developer conference in New York.\n\n") + ("Background paragraph about the industry. " * 40)


def _art(uri, text=BODY):
    return {"uri": uri, "title": TITLE, "summary": "s", "publication_date": "2026-10-02", "text": text}


def test_a_stored_articles_content_is_not_provider_text():
    seen = {}

    async def capture_for(uris, budget, *, meta=None, texts=None):
        seen["texts"] = texts
        return {}
    stored = {"uri": "s", "content": BODY[:1600], "content_len": 9000, "title": TITLE}
    outside = {"uri": "o", "content": BODY, "content_kind": "page_text", "content_truncated": True, "title": TITLE}
    run(wee._capture_or_mark([stored, outside], None, capture_for=capture_for))
    assert set(seen["texts"]) == {"o"} and seen["texts"]["o"]["truncated"] is True


def test_provider_text_is_reused_and_a_cut_text_is_possibly_truncated():
    store = wsc.MemoryCaptureStore({})
    texts = {"o": {"text": BODY, "method": "provider_text", "truncated": True}}
    meta = {"o": {"title": TITLE, "summary": "s"}}
    first = run(wsc.capture_for(["o"], None, store=store, meta=meta, texts=texts))["o"]
    assert first["quality"] == "possibly_truncated" and first["truncated"] is True
    again = run(wsc.capture_for(["o"], None, store=store, meta=meta, texts=texts))["o"]
    assert [r["method"] for r in store.rows].count("provider_text") == 1
    assert again["id"] == first["id"]


def test_fetches_go_to_missing_text_before_short_usable_text():
    short = ("IBM unveils Nighthawk quantum processor in New York. " * 12)[:900]
    store = wsc.MemoryCaptureStore({"short": _art("short", short), "gone": _art("gone", "")})
    assert wsc.classify(short, title=TITLE)["quality"] == "short_usable"
    fetched = []

    async def fetch(url, max_chars):
        fetched.append(url)
        return {"text": BODY}
    caps = run(wsc.capture_for(["short", "gone"], {"fetches": 1, "methods": ["direct_fetch"]}, store=store,
                               fetchers={"direct_fetch": fetch}))
    assert fetched == ["gone"] and caps["gone"]["quality"] == "usable"
    assert caps["short"]["quality"] == "short_usable"
    assert caps["short"]["details"]["attempts"][-1]["budget_spent"]
    assert list(caps) == ["short", "gone"]


# ── 7. Quotes: the right article, the right occurrence ─────────────────

LINKED = ("Top stories:\n\n- [IonQ buys Elisity for 1.3 billion dollars](https://x.com/a)\n\n"
          "IonQ buys Elisity for 1.3 billion dollars, the company said on Monday, in its largest deal.\n\n"
          + "More on the deal and the networking market. " * 40)


def _cap(text, uri="u", cid=7):
    return {"id": cid, "uri": uri, "text": text, "quality": "usable", "text_hash": wsc.text_hash(text)}


def test_the_body_occurrence_wins_over_a_link_line():
    cap = _cap(LINKED)
    q = "IonQ buys Elisity for 1.3 billion dollars"
    first = wsc.find_passage(cap, q)
    assert wsc.is_link_passage(cap, first)  # the first occurrence is the link
    ret, held = wee.ground_event({}, {"quote": q}, "u", cap, title="IonQ deal")
    assert not held and ret["grounding"] == "passage"
    assert ret["passages"][0]["start"] > first["start"] and not wsc.is_link_passage(cap, ret["passages"][0])


def test_a_wrong_index_is_corrected_by_the_quote():
    batch = [{"uri": f"u{i}"} for i in range(8)]
    caps = {f"u{i}": _cap(BODY if i != 5 else LINKED, f"u{i}", i) for i in range(8)}
    ev_ = {"source_index": 2, "quote": "the company said on Monday, in its largest deal"}
    art, how = wee.event_source(ev_, batch, caps)
    assert art["uri"] == "u5" and how == "quote"
    # A quote the indexed article holds keeps the index.
    assert wee.event_source({"source_index": 2, "quote": "developer conference in New York"}, batch, caps)[1] \
        == "index"


# ── 8. A month is not a stated day ─────────────────────────────────────

def test_the_window_judge_writes_a_month_as_inferred(monkeypatch):
    import app.services.wiley_bundle_supervisor as wbs
    rows = [ev(1, "IBM", "unveiled", "Nighthawk", retrieval=grounded("IBM unveiled Nighthawk in June", "u")),
            ev(2, "IBM", "shipped", "Heron", retrieval=grounded("IBM shipped Heron on 2026-06-12", "u2"))]
    f = FakeFacade(rows, payload={"window": {"start": "2026-09-21", "as_of": "2026-10-19"}})
    use_db(monkeypatch, f)
    monkeypatch.setattr(wee, "_passage_contexts", lambda db, rs: {
        1: ["IBM unveiled Nighthawk in June"], 2: ["IBM shipped Heron on 2026-06-12, in June"]})

    async def judge(name, payload):
        return {"events": [{"id": 1, "membership": "historical", "occurrence_date": "2026-06", "reason": "June"},
                           {"id": 2, "membership": "historical", "occurrence_date": "2026-06-12", "reason": "d"}]}
    monkeypatch.setattr(wbs, "_call_agent", judge)
    out = run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    assert out["applied"] == 2
    assert (f.rows[1]["event_date"], f.rows[1]["date_basis"]) == ("2026-06-01", "inferred")
    assert (f.rows[2]["event_date"], f.rows[2]["date_basis"]) == ("2026-06-12", "stated")
    assert "on 2026-06-01" not in wee._event_claim(f.rows[1])


# ── 9. The pipeline no longer runs the precedence search ──────────────

def test_precedence_is_not_a_pipeline_stage():
    import inspect
    src = inspect.getsource(wee.run_event_extraction)
    assert "judge_event_precedence_for_bundle(" not in src


# ── 10. Lock fingerprints after the first build ───────────────────────

def test_a_topic_lock_writes_a_bundle_that_only_has_a_snapshot():
    written = []

    class F(DatabaseQueryFacade):
        def __init__(self):
            self.logger = logging.getLogger("t")

        def _fetchone_with_rollback(self, stmt, params=None, **kw):
            return (T,)

        def _fetchall_with_rollback(self, stmt, params=None, **kw):
            sql = " ".join(str(stmt).split())
            # Released means a release approval; a snapshot is read apart.
            assert "payload ? 'release_approval') AS released" in sql
            return [("quarterly", "Q4 2026", [{"topic": T}], False, True)]

        def _record_lock_fingerprint(self, cadence, period_label, path, *, key=None):
            written.append((cadence, period_label))
    assert F()._record_topic_lock_fingerprint("a1", "x") == [("quarterly", "Q4 2026")] == written


# ── 11. ev_009's downgrade deletes no capture row ─────────────────────

def test_ev_009_downgrade_deletes_nothing():
    src = (ROOT / "alembic/versions/ev_009_capture_methods.py").read_text()
    assert "DELETE" not in src.split("def downgrade")[1]


# ── Real SQL on a scratch database ────────────────────────────────────

@pytest.fixture
def scratch(monkeypatch):
    import os
    url = os.environ.get("WILEY_SCRATCH_PG_URL")
    if not url:
        pytest.skip("set WILEY_SCRATCH_PG_URL to a scratch database to run the real SQL")
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    assert make_url(url).database.startswith("scratch"), "only a database named scratch* may be used"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS extracted_events, deleted_events, wiley_evidence_protocols, "
                          "wiley_evidence_ledger, wiley_article_admissions, jev_cache, "
                          "forecast_bundle_synthesis, wiley_source_captures CASCADE"))
        conn.execute(text(_EE_BASE_DDL))
        conn.execute(text(
            "CREATE TABLE forecast_bundle_synthesis (cadence varchar(16), period_label varchar(64), "
            "payload jsonb NOT NULL, topics jsonb, created_at timestamptz DEFAULT now(), "
            "updated_at timestamptz DEFAULT now(), PRIMARY KEY (cadence, period_label))"))
        spec = importlib.util.spec_from_file_location("ev003", str(ROOT / "alembic/versions/ev_003_evidence_integrity.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()

    class DB:
        def _temp_get_connection(self):
            return engine.connect()
    f = DatabaseQueryFacade(DB(), logging.getLogger("scratch"))

    def insert(rid, actor, action, subject, **kw):
        cols = {"id": rid, "topic": T, "cadence": C, "period_label": P, "actor": actor,
                "actor_normalized": wee._normalize(actor), "action": action, "subject": subject,
                "subject_normalized": wee._normalize(subject), "event_date": "2026-10-01",
                "event_state": "completed", "date_basis": "stated", "source_urls": json.dumps([f"u{rid}"]), **kw}
        for k in ("retrieval", "protected_fields", "scenario_relevance"):
            if isinstance(cols.get(k), (dict, list)):
                cols[k] = json.dumps(cols[k])
        names = ", ".join(cols)
        vals = ", ".join(f"CAST(:{k} AS jsonb)" if k in ("source_urls", "retrieval", "protected_fields",
                                                          "scenario_relevance") else f":{k}" for k in cols)
        with engine.begin() as conn:
            conn.execute(text(f"INSERT INTO extracted_events ({names}) VALUES ({vals})"), cols)
    f._insert = insert
    use_db(monkeypatch, f)
    return f


def test_scratch_reconcile_merge_group_is_all_or_nothing(scratch):
    f = scratch
    hold = {"provenance": "legacy_unknown", "value": True}
    basis = {"provenance": "legacy_unknown", "value": "article"}
    f._insert(1, "IBM", "unveiled", "Nighthawk")
    f._insert(2, "IBM Research", "introduced", "the Nighthawk chip", requires_review=True, date_basis="article",
              protected_fields={"requires_review": hold, "date_basis": basis})
    f._insert(3, "IBM", "launched", "Nighthawk", merged_into=1, include_in_deck=False)
    keep_before = f.get_extracted_event(1)

    def compute_with(text_):
        def compute(k, ms):
            assert [m["id"] for m in ms] == [2]
            return {"urls": ["u1", "u2"], "links": [], "retrieval": {"grounding": "summary_only"},
                    "confidence": 0.9, "hold": False, "text": text_}
        return compute
    clash = {"actor": "IBM", "action": "launched", "subject": "Nighthawk", "event_date": "2026-10-01",
             "event_state": "completed", "magnitude_value": None, "magnitude_unit": None, "text_hash": "x"}
    got = f.reconcile_merge_group(C, P, 1, [2], compute=compute_with(clash))
    assert got["ok"] is False and got["reason"] == "key_conflict"
    after = f.get_extracted_event(1)
    assert after["subject"] == keep_before["subject"] and after["source_urls"] == keep_before["source_urls"]
    assert f.get_extracted_event(2)["merged_into"] is None
    assert f.reconcile_merge_group(C, P, 1, [2], compute=lambda k, ms: {"abort": "changed"}) == \
        {"ok": False, "reason": "changed"}
    new = {**clash, "action": "presented", "subject": "Nighthawk processor", "text_hash": "h"}
    assert f.reconcile_merge_group(C, P, 1, [2], compute=compute_with(new)) == {"ok": True}
    k, o = f.get_extracted_event(1), f.get_extracted_event(2)
    assert (k["action"], k["subject_normalized"], k["text_hash"]) == ("presented", wee._normalize(new["subject"]), "h")
    assert o["merged_into"] == 1 and o["include_in_deck"] is False
    # The review hold travels; the merged row's date basis stays on it.
    pf = k["protected_fields"]
    assert k["requires_review"] is True and pf["requires_review"]["provenance"] == "merged_from:2"
    assert "date_basis" not in pf and k["date_basis"] == "stated"
    # A merged row cannot be merged again.
    assert f.reconcile_merge_group(C, P, 1, [2], compute=compute_with(None))["reason"] == "merged"


def test_scratch_merge_duplicate_events_leaves_a_date_basis_entry_on_the_merged_row(scratch):
    f = scratch
    f._insert(1, "IBM", "unveiled", "Nighthawk")
    f._insert(2, "IBM Research", "introduced", "the Nighthawk chip", date_basis="article",
              protected_fields={"date_basis": {"provenance": "legacy_unknown", "value": "article"}})
    assert f.merge_duplicate_events(C, P, 1, 2, compute=lambda k, o: wee.merge_into_survivor(k, [o], "now"),
                                    note="dup", entry_key="k", entry={"decision": "same"})
    k = f.get_extracted_event(1)
    assert "date_basis" not in (k["protected_fields"] or {}) and k["date_basis"] == "stated"


def test_scratch_reconcile_keeps_the_row_whose_key_the_record_takes(scratch):
    f = scratch
    a, b = _pair()
    f._insert(1, a["actor"], a["action"], a["subject"])
    f._insert(2, b["actor"], b["action"], b["subject"], retrieval=b["retrieval"])
    from types import SimpleNamespace
    st = run(wee.reconcile_events_for_topic(
        SimpleNamespace(facade=f), T, cadence=C, period_label=P,
        call_agent=_agents([_b_wording()], [{"keep_id": 1, "ok": True}], []),
        same_event=_same, passage_check=_supports))
    assert st["records"] == 1 and st["survivor_by_key"] == 1
    assert f.get_extracted_event(1)["merged_into"] == 2 and f.get_extracted_event(2)["merged_into"] is None
    assert wee.source_checked(f.get_extracted_event(2))
