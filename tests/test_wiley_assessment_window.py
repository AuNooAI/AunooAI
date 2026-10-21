"""Wiley evidence repair, builder 4: relevance gate and assessment.

Covers plan Steps 4.2, 4.3 and 6 and the assessment side of acceptance
test 3 ("challenging evidence with low topic-title overlap reaches scenario
review"). Pure tests: no database, no encoder, no model calls.
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from datetime import date

import pytest

from app.retrieval import reranker
from app.services import forecast_assessment_service as fas
from app.services import wiley_article_recovery as rec

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load_script(name):
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "scripts", f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


embed_script = _load_script("wiley_embed_window_rejects")
gate = _load_script("wiley_gate_measure")


# ── Fakes ──────────────────────────────────────────────────────────────────

class _Result:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return list(self._rows)

    def fetchall(self):
        return list(self._rows)

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def scalar(self):
        r = self.fetchone()
        if r is None:
            return None
        return r[0] if isinstance(r, (tuple, list)) else next(iter(r.values()))


class FakeConn:
    """Records SQL; ``handler(sql, params)`` returns the rows.

    SQLAlchemy Insert statements (``_save_assessment``) are kept per table in
    ``inserts``, from ``.values(...)`` or from an executemany list.
    ``fail_on_insert`` names a table whose insert raises.
    """

    def __init__(self, handler=None, fail_on_insert=None):
        self.calls = []
        self.commits = 0
        self.rollbacks = 0
        self.inserts: dict = {}
        self.fail_on_insert = fail_on_insert
        self.handler = handler or (lambda sql, params: [])

    def execute(self, sql, params=None):
        from sqlalchemy.sql.dml import Insert
        if isinstance(sql, Insert):
            name = sql.table.name
            if name == self.fail_on_insert:
                raise RuntimeError(f"insert into {name} failed")
            rows = [dict(p) for p in params] if isinstance(params, list) else [dict(sql.compile().params)]
            self.inserts.setdefault(name, []).extend(rows)
            self.calls.append((f"INSERT INTO {name}", rows))
            return _Result([])
        s = str(sql)
        p = dict(params) if isinstance(params, dict) else {}
        self.calls.append((s, p))
        return _Result(self.handler(s, p))

    def commit(self):
        self.commits += 1

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


class _FakeCE:
    """Cross-encoder stand-in: a pair scores 0.9 when the query names a word
    of the document, else 0.1. Counts calls."""

    def __init__(self, fail_on_call=None):
        self.calls = []
        self.fail_on_call = fail_on_call

    def predict(self, pairs, batch_size=32, show_progress_bar=False):
        self.calls.append(len(pairs))
        if self.fail_on_call is not None and len(self.calls) == self.fail_on_call:
            raise RuntimeError("boom")
        import re
        words = lambda t: set(re.findall(r"[a-z0-9]+", t.lower()))  # noqa: E731
        return [0.9 if words(d) & words(q) else 0.1 for d, q in pairs]


def _enable_ce(monkeypatch, model):
    monkeypatch.setattr(reranker, "RERANK_ENABLED", True)
    monkeypatch.setattr(reranker, "_get_model", lambda: model)


def run(coro):
    return asyncio.run(coro)


# ── Reranker chunking ──────────────────────────────────────────────────────

def test_score_matrix_scores_every_pair_in_chunks(monkeypatch):
    ce = _FakeCE()
    _enable_ce(monkeypatch, ce)
    docs = [f"doc{i} alpha" for i in range(25)]
    queries = ["alpha", "beta", "gamma"]
    m = run(reranker.score_matrix(docs, queries, chunk_pairs=10))
    assert len(m) == 25 and all(len(r) == 3 for r in m)
    assert sum(ce.calls) == 75 and max(ce.calls) <= 10      # 8 chunks, none over the ceiling
    assert m[0][0] == pytest.approx(0.9) and m[0][1] == pytest.approx(0.1)


def test_score_matrix_refuses_when_off_or_failing(monkeypatch):
    monkeypatch.setattr(reranker, "RERANK_ENABLED", False)
    with pytest.raises(reranker.RerankerUnavailable):
        run(reranker.score_matrix(["a"], ["a"]))
    _enable_ce(monkeypatch, _FakeCE(fail_on_call=2))
    with pytest.raises(reranker.RerankerUnavailable):   # never a partial matrix
        run(reranker.score_matrix(["a"] * 30, ["a"], chunk_pairs=10))


def test_assign_exclusive_refuses_past_the_pair_ceiling_and_has_no_chunked_path(monkeypatch):
    # Full-window mode scores through score_matrix; assign_exclusive keeps
    # only its ceiling refusal (the chunked branch had no production caller).
    _enable_ce(monkeypatch, _FakeCE())
    monkeypatch.setattr(reranker, "RERANK_MAX_PAIRS", 10)
    scen = [{"title": "alpha", "description": ""}, {"title": "beta", "description": ""}]
    arts = [{"title": "alpha news"} for _ in range(20)]       # 40 pairs > 10
    old = run(reranker.assign_exclusive(scen, arts, margin=0.1))
    assert all(a["scenario_idx"] is None for a in old)
    with pytest.raises(TypeError):
        run(reranker.assign_exclusive(scen, arts, margin=0.1, chunked=True))
    m = run(reranker.score_matrix(["alpha news"] * 20, ["alpha.", "beta."], chunk_pairs=10))
    assert all(reranker._assignment_row(r, 0.1)["scenario_idx"] == 0 for r in m)


# ── Probes and buckets (acceptance test 3, assessment side) ────────────────

SCEN = [
    {"title": "Federal R&D funding decline", "description": "budgets fall", "timeframe": "2026",
     "scenario_key": "k1", "_deck_meta": {"deck_scenario_name": "Federal R&D funding decline",
                                           "minority_view": "Congress restores science budgets",
                                           "decision_fork": "{'favorable': 'x', 'adverse': 'appropriations rise'}"}},
    {"title": "Private open source innovation", "description": "industry fills gap", "timeframe": "2026",
     "scenario_key": "k2", "_deck_meta": {"deck_scenario_name": "Private open source innovation"}},
]


def _by_kind(probes):
    return {p["kind"]: p for p in probes}


def test_challenge_probe_from_protocol_and_overlay_fallback():
    protos = {"Federal R&D funding decline": {"conditions": [
        {"id": "c1", "intent": "challenge", "text": "administrator downplays proposed cuts"},
        {"id": "c2", "intent": "support", "text": "agency grants cancelled"}]}}
    probes = fas.scenario_probes(SCEN, protos)
    kinds = _by_kind(probes[0])
    assert set(kinds) == {"scenario", "support", "challenge"}
    assert kinds["challenge"]["text"] == "administrator downplays proposed cuts"
    assert kinds["challenge"]["condition_id"] == "c1" and kinds["scenario"]["condition_id"] is None
    # No protocol: the overlay's minority view and adverse fork.
    fallback = _by_kind(fas.scenario_probes(SCEN, None)[0])
    assert fallback["challenge"]["condition_id"] == "overlay"
    assert "Congress restores science budgets" in fallback["challenge"]["text"]
    assert "appropriations rise" in fallback["challenge"]["text"]
    done = [dict(SCEN[0], _status="done")]
    assert fas.scenario_probes(done, protos) == [[]]


def test_low_title_overlap_challenge_reaches_review_and_multi_scenario_articles_go_to_both():
    probes = [[{"kind": "scenario", "text": "s0", "condition_id": None},
               {"kind": "challenge", "text": "c0", "condition_id": "c1"}],
              [{"kind": "scenario", "text": "s1", "condition_id": None}]]
    pool = [{"uri": "challenge"}, {"uri": "both"}, {"uri": "noise"}]
    matrix = [
        [0.05, 0.92, 0.10],   # weak on the scenario text, strong on what would challenge it
        [0.80, 0.20, 0.75],   # bears on both scenarios
        [0.10, 0.10, 0.10],
    ]
    # top_k=1: the challenge condition also claims its single best-ranked
    # article, which is the challenge article itself.
    buckets, ambiguous, by_kind = fas.full_window_buckets(SCEN, pool, probes, matrix, min_score=0.5, top_k=1)
    b0 = {a["uri"]: s for a, s in buckets[0]}
    assert b0["challenge"]["probe"] == "challenge" and b0["challenge"]["score"] == pytest.approx(0.92)
    assert b0["challenge"]["condition_id"] == "c1"
    assert "both" in b0 and "both" in {a["uri"] for a, _ in buckets[1]}
    assert [a["uri"] for a, _ in ambiguous] == ["noise"]
    assert by_kind == {"challenge": 1, "scenario": 2}


def test_challenge_article_under_the_score_floor_is_claimed_by_rank_and_judged(monkeypatch):
    # The real NASA article: 0.0004 on its scenario's own text, 0.12 on the
    # challenge condition, under the floor on every probe, but ranked high
    # on that condition.
    cond = PROTOS["Federal R&D funding decline"]["conditions"][0]["text"]
    assert 0.12 < fas.FULL_WINDOW_MIN_SCORE

    def matrix(doc, queries):
        if "downplays" in doc:
            return [0.12 if q == cond else 0.0004 for q in queries]
        if "budget" in doc:
            return [0.8 if "federal" in q.lower() and q != cond else 0.01 for q in queries]
        if any(f"story {i} " in doc.lower() + " " for i in range(13)):
            return [0.3 if q == cond else 0.02 for q in queries]   # 13 rank above it
        return [0.02 for _ in queries]

    pool = _budget_pool(60) + [{"uri": "nasa", "title": "NASA administrator downplays proposed cuts",
                                "summary": "", "publication_date": "2026-10-02"}]
    pool += [{"uri": f"n{i}", "title": f"Unrelated story {i}", "summary": "",
              "publication_date": "2026-10-03"} for i in range(200)]
    jev = {("nasa", "Federal R&D funding decline"): "contradicts"}
    db, _ = _setup_run(monkeypatch, pool, matrix, jev)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN, protocols=PROTOS,
                       require_protocols=True))
    got = [v for v in db.article_verdicts if v["article_uri"] == "nasa"]
    assert len(got) == 1 and got[0]["scenario_idx"] == 0 and got[0]["verdict"] == "contradicts"
    assert db.saved["summary"]["selected_by"]["rank"] >= 1
    # The same claim, read off the buckets: by rank, on the challenge probe.
    probes = fas.scenario_probes(SCEN, PROTOS)
    queries = [p["text"] for ps in probes for p in ps]
    texts = [fas._article_text(a) for a in pool]
    m = [matrix(t, queries) for t in texts]
    col = queries.index(cond)
    rank = sorted(range(len(pool)), key=lambda i: -m[i][col]).index(len(pool) - 201)
    assert rank == 13 < fas.condition_top_k(len(pool))          # 14th, inside top_k
    buckets, _, _ = fas.full_window_buckets(SCEN, pool, probes, m)
    claim = [s for a, s in buckets[0] if a["uri"] == "nasa"][0]
    assert claim["selected_by"] == "rank" and claim["probe"] == "challenge"


# ── Full-window assess_run end to end ──────────────────────────────────────

class FakeFacade:
    """Run lookups. Saves go through ``_save_assessment`` into the conn."""

    def __init__(self):
        self.empty_saved = []

    def get_future_horizons_analysis(self, run_id):
        return {"topic": "U.S. Federal R&D Pullback", "created_at": "2026-09-21T22:00:00",
                "raw_output": {"scenarios": [
                    {"title": "raw decline", "description": "budgets fall", "type": "h1"},
                    {"title": "raw private", "description": "industry", "type": "h2"}]}}

    def get_forecast_topic_metadata(self, topic):
        return {"source_topics": ["U.S. Federal R&D Pullback", "University Grants"]}

    def get_forecast_user_scenarios(self, run_id):
        return []

    def get_forecast_scenario_statuses(self, run_id):
        return {"addendums": {}, "by_key": {}, "originals": {}}

    def save_forecast_assessment(self, **kw):     # only _persist_empty still uses it
        self.empty_saved.append(kw)
        return True


class FakeDB:
    def __init__(self, conn=None):
        self.facade = FakeFacade()
        self.conn = conn or FakeConn()

    def _temp_get_connection(self):
        return self.conn

    # What _save_assessment wrote, decoded.
    @property
    def saved(self) -> dict:
        rows = self.conn.inserts.get("forecast_assessments") or []
        if not rows:
            return {}
        out = dict(rows[-1])
        for k in ("summary", "config", "surprises"):
            if isinstance(out.get(k), str):
                out[k] = json.loads(out[k])
        return out

    @property
    def verdicts(self) -> list:
        out = []
        for r in self.conn.inserts.get("forecast_scenario_verdicts") or []:
            r = dict(r)
            for k in ("top_articles", "synthesis"):
                if isinstance(r.get(k), str):
                    r[k] = json.loads(r[k])
            out.append(r)
        return out

    @property
    def article_verdicts(self) -> list:
        return list(self.conn.inserts.get("forecast_article_verdicts") or [])


OVERLAY = {"topic": "U.S. Federal R&D Pullback",
           "scenario_title_to_deck_key": {"raw decline": "decline", "raw private": "private"},
           "deck_scenarios": {
               "decline": {"deck_scenario_name": "Federal R&D funding decline",
                           "primary_signal": "federal science budgets fall",
                           "minority_view": "Congress restores science budgets"},
               "private": {"deck_scenario_name": "Private open source innovation",
                           "primary_signal": "industry fills the gap"}}}


def _setup_run(monkeypatch, pool, matrix_fn=None, jev=None):
    db = FakeDB()
    import app.database as appdb
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(fas, "_load_deck_overlay", lambda topic, scenarios=None: OVERLAY)
    seen = {}

    async def fake_fetch(*, eval_topics, start, as_of, admissions=None):
        seen["fetch"] = (list(eval_topics), start, as_of)
        seen.setdefault("fetches", []).append((start, as_of, admissions))
        return [dict(a) for a in pool]

    monkeypatch.setattr(fas, "_fetch_full_window_articles", fake_fetch)

    async def fake_matrix(documents, queries, **kw):
        seen["matrix"] = (len(documents), list(queries))
        return [matrix_fn(d, queries) for d in documents]

    monkeypatch.setattr(reranker, "score_matrix", fake_matrix)

    async def fake_jev(*, forecast_iso, scenario, article):
        verdict = (jev or {}).get((article["uri"], scenario["title"]), "neutral_context")
        return {"verdict": verdict, "evidence_type": "milestone", "confidence": 0.9,
                "best_alt_scenario_idx": None, "rationale": "fake"}

    monkeypatch.setattr(fas, "_classify_with_jev", fake_jev)
    monkeypatch.setattr(fas, "FORECAST_JUDGE", "jev")
    monkeypatch.setattr(fas, "_find_surprises", lambda **kw: [])

    async def no_label(topic, clusters):
        return clusters

    monkeypatch.setattr(fas, "_label_clusters_with_llm", no_label)
    monkeypatch.setattr(fas, "_hydrate_assessment_by_id", lambda db_, aid: {
        "id": aid, "evidence_count": db.saved.get("evidence_count"),
        "summary": db.saved.get("summary"), "scenario_verdicts": db.verdicts})
    monkeypatch.setattr(fas, "_judge_label", lambda judged_by, m: "jev")
    return db, seen


def _keyword_matrix(doc, queries):
    # The challenge article shares no words with the scenario text, only
    # with what would contradict it: here the overlay's minority view, the
    # challenge probe when there is no protocol.
    if "downplays" in doc:
        return [0.9 if "congress restores" in q.lower() else 0.05 for q in queries]
    if "budget" in doc:
        return [0.8 if "federal" in q.lower() else 0.1 for q in queries]
    return [0.1 for _ in queries]


def test_full_window_reads_every_article_and_challenge_evidence_is_judged(monkeypatch):
    pool = [{"uri": "u-chal", "title": "NASA administrator downplays proposed cuts", "summary": "",
             "publication_date": "2026-10-02", "has_embedding": False}]
    pool += [{"uri": f"u{i}", "title": f"Story {i} on budget", "summary": "",
              "publication_date": "2026-10-01T10:00:00Z", "has_embedding": True} for i in range(2500)]
    jev = {("u-chal", "Federal R&D funding decline"): "contradicts"}
    db, seen = _setup_run(monkeypatch, pool, _keyword_matrix, jev)
    out = run(fas.assess_run("run1", mode="live", full_window=True,
                             window=(date(2026, 9, 21), date(2026, 10, 19))))
    # Every article read: no newest-2,000 cut, no sample.
    assert seen["matrix"][0] == 2501
    assert db.saved["evidence_count"] == 2501 == out["evidence_count"]
    s = db.saved["summary"]
    assert s["articles_in_window"] == s["articles_scored"] == s["articles_analysed"] == 2501
    assert s["evidence_pool"] == 2501 and s["full_window"] is True
    assert s["articles_without_embedding"] == 1
    assert s["window"] == {"start": "2026-09-21", "as_of": "2026-10-19"}
    assert "directed" in s["limitation"]
    # The challenging article reached the decline scenario's review.
    chal = [v for v in db.article_verdicts if v["article_uri"] == "u-chal"]
    assert len(chal) == 1 and chal[0]["scenario_idx"] == 0 and chal[0]["verdict"] == "contradicts"
    assert chal[0]["article_date"] == "2026-10-02"           # publication date, the window's date
    assert s["assigned_by_probe"].get("challenge") == 1
    # Shared window and source topics.
    assert seen["fetch"] == (["U.S. Federal R&D Pullback", "University Grants"],
                             date(2026, 9, 21), date(2026, 10, 19))


def test_full_window_fetch_uses_shared_window_predicate_and_no_limit(monkeypatch):
    db = FakeDB()
    import app.database as appdb
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    run(fas._fetch_full_window_articles(eval_topics=["T"], start=date(2026, 9, 21), as_of=date(2026, 10, 19)))
    sql, params = db.conn.calls[0]
    from app.services.wiley_evidence_window import window_clause
    assert window_clause("publication_date") in sql
    assert "LIMIT" not in sql.upper() and "AND embedding IS NOT NULL" not in sql
    assert "submission_date::timestamp" not in sql
    # Event extraction's rule: not a reject state, alignment above its floor.
    rule = fas.window_article_rule()
    assert params["rejects"] == list(rule["reject_states"]) and params["min_al"] == rule["min_alignment"]
    assert "topic_alignment_score > :min_al" in sql
    assert params["win_start"] == date(2026, 9, 21) and params["win_end"] == date(2026, 10, 19)
    # Without a period no admission can bring an article in.
    assert "wiley_article_admissions" not in sql and "FALSE AS recovered" in sql


def test_placebo_uses_equal_length_window_before_forecast_and_is_cut_to_live_size(monkeypatch):
    assert fas.placebo_window(date(2026, 9, 21), date(2026, 10, 19)) == (date(2026, 8, 23), date(2026, 9, 20))
    pool = [{"uri": f"p{i}", "title": "budget", "summary": "", "publication_date": "2026-09-01"}
            for i in range(900)]
    db, seen = _setup_run(monkeypatch, pool, _keyword_matrix)
    run(fas.assess_run("run1", mode="placebo", full_window=True, pool_size_target=300,
                       window=(date(2026, 9, 21), date(2026, 10, 19))))
    assert seen["fetch"][1:] == (date(2026, 8, 23), date(2026, 9, 20))
    assert seen["matrix"][0] == 300 and db.saved["evidence_count"] == 300
    s = db.saved["summary"]
    assert s["placebo"]["base_count"] == 900 and s["articles_in_window"] == 900
    assert s["placebo"]["rule"] == "equal_length_cut_evenly"
    assert s["window"] == {"start": "2026-08-23", "as_of": "2026-09-20"}


def test_live_pool_is_never_cut_even_with_a_target(monkeypatch):
    pool = [{"uri": f"l{i}", "title": "budget", "summary": "", "publication_date": "2026-10-01"}
            for i in range(50)]
    db, seen = _setup_run(monkeypatch, pool, _keyword_matrix)
    run(fas.assess_run("run1", mode="live", full_window=True, pool_size_target=10,
                       window=(date(2026, 9, 21), date(2026, 10, 19))))
    assert db.saved["evidence_count"] == 50


def test_renamed_deck_scenario_stops_before_any_scoring(monkeypatch):
    db, seen = _setup_run(monkeypatch, [{"uri": "a", "title": "budget", "summary": ""}], _keyword_matrix)
    names = fas.deck_names_from_scenarios(
        fas.build_original_scenarios("run1", FakeFacade().get_future_horizons_analysis("run1")["raw_output"]["scenarios"],
                                     OVERLAY)[0])
    renamed = dict(names)
    renamed[next(iter(renamed))] = "A different name"
    with pytest.raises(fas.DeckScenarioMismatch):
        run(fas.assess_run("run1", mode="live", full_window=True, expected_deck_names=renamed,
                           window=(date(2026, 9, 21), date(2026, 10, 19))))
    assert "matrix" not in seen and "fetch" not in seen
    fas.check_deck_names(names, dict(names))   # unchanged names pass


def test_carry_over_puts_narrative_locks_and_synthesis_on_the_new_row(monkeypatch):
    prev = {"id": "old", "run_id": "run1",
            "summary": json.dumps({"topic_briefing": "B", "strategic_recommendations": ["r"],
                                   "next_steps": ["n"], "evidence_pool": 300, "custom": "x"}),
            "summary_locked_keys": ["topic_briefing", "custom"],
            "scenario_verdicts": [
                {"scenario_key": None, "scenario_title": "Federal R&D funding decline",
                 "top_articles": json.dumps({"deck_info": {"deck_scenario_name": "Federal R&D funding decline"}}),
                 "synthesis": json.dumps(json.dumps({"text": "syn decline"}))}]}
    carry = fas.carry_over_from(prev)
    assert carry["summary"] == {"topic_briefing": "B", "strategic_recommendations": ["r"],
                                "next_steps": ["n"], "custom": "x"}
    assert carry["summary_locked_keys"] == ["topic_briefing", "custom"]
    pool = [{"uri": "a", "title": "budget", "summary": "", "publication_date": "2026-10-01"}]
    db, _ = _setup_run(monkeypatch, pool, _keyword_matrix)
    run(fas.assess_run("run1", mode="live", full_window=True, carry_over=carry,
                       window=(date(2026, 9, 21), date(2026, 10, 19))))
    s = db.saved["summary"]
    assert s["topic_briefing"] == "B" and s["custom"] == "x" and s["carried_over_from"] == "old"
    assert s["evidence_pool"] == 1                       # stats are the new run's, not carried
    syn = {r["scenario_title"]: r.get("synthesis") for r in db.verdicts}
    assert syn["Federal R&D funding decline"] == {"text": "syn decline"}
    # The locks go in with the row itself, in the same transaction.
    assert db.saved["summary_locked_keys"] == ["topic_briefing", "custom"]
    assert db.conn.commits == 1


def test_narrative_keys_match_the_supervisor():
    try:
        from app.services.wiley_bundle_supervisor import TOPIC_NARRATIVE_KEYS
    except Exception as e:  # another builder is editing it
        pytest.skip(f"supervisor not importable: {e}")
    assert set(TOPIC_NARRATIVE_KEYS) <= set(fas.NARRATIVE_SUMMARY_KEYS)


def test_pair_runs_live_then_placebo_at_live_size_and_records_the_pair(monkeypatch):
    prev = {"id": "old", "run_id": "run1", "topic": "U.S. Federal R&D Pullback", "summary": {},
            "summary_locked_keys": [], "scenario_verdicts": [
                {"scenario_key": "k1", "scenario_title": "A", "top_articles": {"deck_info": {"deck_scenario_name": "A"}}}]}
    db = FakeDB()
    db.facade.get_latest_forecast_assessment_by_topic = lambda t: prev
    import app.database as appdb
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    calls = []

    async def fake_assess(run_id, **kw):
        calls.append(kw)
        n = 412 if kw["mode"] == "live" else min(412, kw["pool_size_target"])
        return {"id": kw["mode"], "evidence_count": n, "scenario_verdicts": prev["scenario_verdicts"]}

    monkeypatch.setattr(fas, "assess_run", fake_assess)
    got = {}
    monkeypatch.setattr(fas, "apply_baseline_correction",
                        lambda **kw: got.update(kw) or {"ok": 1})
    out = run(fas.assess_pair_for_wiley("U.S. Federal R&D Pullback", ("2026-09-21", "2026-10-19"),
                                        cadence="quarterly", period_label="2026-Q4",
                                        protocols={"A": {"window": {"start": "2026-09-21",
                                                                    "as_of": "2026-10-19"}}},
                                        with_placebo=True))
    live, placebo = calls
    assert live["mode"] == "live" and live["full_window"] and live["carry_over"]["from_assessment_id"] == "old"
    assert live["cadence"] == placebo["cadence"] == "quarterly" and live["period_label"] == "2026-Q4"
    assert live["require_protocols"] is True and placebo["require_protocols"] is True
    assert live["expected_deck_names"] == {"k1": "A"}
    assert placebo["mode"] == "placebo" and placebo["pool_size_target"] == 412
    assert placebo.get("carry_over") is None
    assert out["equal_size"] is True and got["pair"]["live_n"] == got["pair"]["placebo_n"] == 412
    assert live["window"] == (date(2026, 9, 21), date(2026, 10, 19))
    assert out["window_source"] == "evidence protocols"


def _pair_setup(monkeypatch, live_summary=None):
    prev = {"id": "old", "run_id": "run1", "topic": TOPIC, "summary": {}, "summary_locked_keys": [],
            "scenario_verdicts": [{"scenario_key": "k1", "scenario_title": "A",
                                   "top_articles": {"deck_info": {"deck_scenario_name": "A"}}}]}
    db = FakeDB()
    db.facade.get_latest_forecast_assessment_by_topic = lambda t: prev
    import app.database as appdb
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    calls = []

    async def fake_assess(run_id, **kw):
        calls.append(kw)
        if kw["mode"] == "live":
            return {"id": "L", "evidence_count": 412, "summary": live_summary or {},
                    "scenario_verdicts": prev["scenario_verdicts"]}
        return {"id": "P", "evidence_count": kw["pool_size_target"], "summary": {},
                "scenario_verdicts": prev["scenario_verdicts"]}

    monkeypatch.setattr(fas, "assess_run", fake_assess)
    got = {}
    monkeypatch.setattr(fas, "apply_baseline_correction", lambda **kw: got.update(kw) or {"ok": 1})
    return calls, got


FROZEN = {"A": {"window": {"start": "2026-09-21", "as_of": "2026-10-19"}}}


def test_pair_takes_the_window_from_the_protocols(monkeypatch):
    calls, _ = _pair_setup(monkeypatch)
    out = run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4",
                                        protocols=FROZEN))
    assert calls[0]["window"] == (date(2026, 9, 21), date(2026, 10, 19))
    assert out["window"] == {"start": "2026-09-21", "as_of": "2026-10-19"}


def test_a_typed_window_that_differs_from_the_protocol_stops_before_scoring(monkeypatch):
    calls, _ = _pair_setup(monkeypatch)
    with pytest.raises(fas.WindowMismatch, match="differs from the protocol window"):
        run(fas.assess_pair_for_wiley(TOPIC, ("2026-09-21", "2026-10-26"), cadence="quarterly",
                                      period_label="2026-Q4", protocols=FROZEN))
    assert calls == []
    # Protocols that disagree with each other, or have no window, also stop it.
    two = dict(FROZEN, B={"window": {"start": "2026-09-21", "as_of": "2026-10-12"}})
    with pytest.raises(fas.WindowMismatch, match="different windows"):
        run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4", protocols=two))
    with pytest.raises(ValueError, match="not frozen"):
        run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4",
                                      protocols={"A": {"conditions": []}}))
    # No protocols: a typed window is refused unless the overlay fallback is chosen.
    with pytest.raises(fas.WindowMismatch, match="no evidence protocol window"):
        run(fas.assess_pair_for_wiley(TOPIC, WIN, cadence="quarterly", period_label="2026-Q4",
                                      protocols={}))
    assert calls == []
    out = run(fas.assess_pair_for_wiley(TOPIC, WIN, cadence="quarterly", period_label="2026-Q4",
                                        protocols={}, allow_overlay_fallback=True))
    assert out["window_source"].startswith("passed in")


def test_placebo_matches_the_live_pool_without_accept_only_recoveries(monkeypatch):
    calls, got = _pair_setup(monkeypatch, {"articles_recovered_below_rule": 12})
    out = run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4",
                                        protocols=FROZEN, with_placebo=True))
    assert calls[1]["pool_size_target"] == 400
    assert out["live_n"] == out["placebo_n"] == 400 and out["equal_size"] is True
    assert out["live_n_all"] == 412 and out["live_recovered_below_rule"] == 12


# ── Recovery ───────────────────────────────────────────────────────────────

class FakeAsyncDB:
    def __init__(self):
        self.updates = []

    async def get_raw_article_async(self, uri):
        return None

    async def update_article_with_enrichment(self, article):
        self.updates.append(dict(article))
        return True


class FakeSvc:
    def __init__(self, analyzed=True, score=0.12):
        self.async_db = FakeAsyncDB()
        self.analyzed, self.score = analyzed, score
        self.calls = []

    def enrich_article_with_bias(self, a):
        self.calls.append("bias")
        return a

    async def _analyze_article_content_async(self, a, topic):
        self.calls.append("analysis")
        a = dict(a)
        if self.analyzed:
            a.update({"analyzed": True, "summary": "AI summary", "category": "Grant Funding"})
        else:
            a["analysis_error"] = "timeout"
        return a

    def score_article_relevance(self, a, topic, keywords, threshold=None):
        self.calls.append("alignment")
        return {"relevance_score": self.score, "topic_alignment_score": self.score}

    async def _score_article_relevance_async(self, *a, **k):    # the gate: must not be used
        raise AssertionError("recovery re-ran a relevance gate")

    async def process_articles_batch(self, *a, **k):
        raise AssertionError("recovery went through process_articles_batch")

    async def _upsert_to_vector_db_async(self, a, raw=None):
        self.calls.append("embedding")
        return True


ROW = {"uri": "https://x/nasa", "title": "NASA administrator downplays proposed cuts",
       "summary": "The administrator said the proposed cuts would not ...", "topic": "U.S. Federal R&D Pullback",
       "ingest_status": "filtered_relevance", "topic_alignment_score": 0.4,
       "publication_date": "2026-10-02", "submission_date": "2026-10-03T08:00:00"}


BUNDLE_TOPICS = ("T", "U.S. Federal R&D Pullback", "Open Science Transition", "Patent Cliffs")


def _patch_recovery(monkeypatch, row=ROW, columns=("relevance_accepted_applied",), created=True):
    log = []
    monkeypatch.setattr(rec, "_load_article", lambda db, uri: dict(row))
    monkeypatch.setattr(rec, "_article_columns", lambda db: set(columns))
    # The period's topic list (check_bundle_topic runs for real against it).
    monkeypatch.setattr(rec, "_bundle_topics", lambda db, c, p: list(BUNDLE_TOPICS))

    def ins(db, **kw):
        log.append(("admission", kw))
        return 7, created

    monkeypatch.setattr(rec, "_insert_admission", ins)
    monkeypatch.setattr(rec, "_update_admission", lambda db, i, p: log.append(("update", p)))
    monkeypatch.setattr(rec, "_withdraw_admission", lambda db, i: log.append(("withdraw", i)))
    monkeypatch.setattr(rec, "_record_decision", lambda db, uri, by, why, s: log.append(("decision", by)) or True)
    monkeypatch.setattr(rec, "_forget_ledger", lambda db, uri: log.append(("ledger", uri)) or 1)
    return log


def test_recovery_records_the_accept_first_and_bypasses_both_gates(monkeypatch):
    log = _patch_recovery(monkeypatch)
    svc = FakeSvc(score=0.12)                       # the fresh score would fail any gate
    out = run(rec.recover_article(object(), ROW["uri"], "U.S. Federal R&D Pullback", cadence="quarterly",
                                  period_label="2026-Q4", decided_by="claude:gate-measure",
                                  reason="re-judged on topic", svc=svc))
    assert out["status"] == "recovered" and out["admission_id"] == 7
    assert log[0][0] == "admission" and log[0][1]["decided_by"] == "claude:gate-measure"
    assert log[0][1]["retrieval"]["previous"]["ingest_status"] == "filtered_relevance"
    assert svc.calls == ["bias", "analysis", "alignment", "embedding"]
    saved = svc.async_db.updates[0]
    assert saved["ingest_status"] == "approved" and saved["topic_alignment_score"] == 0.12
    assert "submission_date" not in saved                     # the window date is not touched
    assert "relevance gates were not re-run" in saved["overall_match_explanation"]
    assert ("decision", "claude:gate-measure") in log and ("ledger", ROW["uri"]) in log
    assert log[-1][1]["recovery"]["status"] == "recovered"


def test_enrichment_update_never_writes_the_window_dates():
    from app.services.async_db import build_enrichment_update
    q, _ = build_enrichment_update(dict(ROW, ingest_status="approved", analyzed=True))
    assert "submission_date" not in q and "publication_date" not in q


def test_recovery_without_a_recorded_accept_changes_nothing(monkeypatch):
    _patch_recovery(monkeypatch)

    def boom(db, **kw):
        raise RuntimeError('relation "wiley_article_admissions" does not exist')

    monkeypatch.setattr(rec, "_insert_admission", boom)
    svc = FakeSvc()
    with pytest.raises(rec.RecoveryError):
        run(rec.recover_article(object(), ROW["uri"], "T", cadence="quarterly", period_label="2026-Q4",
                                decided_by="hand:oliver", reason="on topic", svc=svc))
    assert svc.calls == [] and svc.async_db.updates == []
    with pytest.raises(ValueError):
        run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                                decided_by="", reason="x", svc=svc))


def test_failed_analysis_does_not_approve_and_withdraws_its_admission(monkeypatch):
    log = _patch_recovery(monkeypatch)
    svc = FakeSvc(analyzed=False)
    out = run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                                  decided_by="hand:oliver", reason="on topic", svc=svc))
    assert out["status"] == "analysis_failed" and svc.async_db.updates == []
    # Extraction reads every admission as admitted, so the row this call
    # created is deleted again.
    assert log[-1] == ("withdraw", 7) and out["admission_id"] is None
    assert out["steps"]["admission"] == "withdrawn"


def test_failed_recovery_keeps_an_earlier_admission_and_notes_the_failure(monkeypatch):
    log = _patch_recovery(monkeypatch, created=False)      # a directed-search hit admitted it first
    out = run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                                  decided_by="hand:oliver", reason="on topic", svc=FakeSvc(analyzed=False)))
    assert out["status"] == "analysis_failed" and out["admission_id"] == 7
    assert not [x for x in log if x[0] == "withdraw"]
    assert log[-1][0] == "update" and log[-1][1]["recovery"]["status"] == "analysis_failed"


def test_failed_save_withdraws_the_admission_and_raises(monkeypatch):
    log = _patch_recovery(monkeypatch)
    svc = FakeSvc()

    async def no_row(article):
        return False

    svc.async_db.update_article_with_enrichment = no_row
    with pytest.raises(rec.RecoveryError):
        run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                                decided_by="hand:oliver", reason="on topic", svc=svc))
    assert ("withdraw", 7) in log and not [x for x in log if x[0] == "decision"]


def test_site_without_decision_columns_still_recovers(monkeypatch):
    log = _patch_recovery(monkeypatch, columns=())
    out = run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                                  decided_by="hand:oliver", reason="on topic", svc=FakeSvc()))
    assert out["status"] == "recovered"
    assert out["steps"]["decision_columns"] == "site has no decision columns"
    assert not [x for x in log if x[0] == "decision"]


# ── Embedding script ───────────────────────────────────────────────────────

def _embed_conn(rows):
    state = {"served": False}

    def handler(sql, params):
        if sql.startswith("SELECT topic, COUNT(*)"):
            return [{"topic": "T", "rejects": len(rows), "embedded": 0, "no_title": 0}]
        if sql.startswith("SELECT uri, title"):
            if state["served"]:
                return []
            state["served"] = True
            return rows
        return []
    return FakeConn(handler)


def test_embed_script_counts_only_without_apply():
    conn = _embed_conn([("u1", "t", "s", "T")])
    rep = embed_script.run(conn, topics=["T"], start=date(2026, 9, 21), as_of=date(2026, 10, 19),
                           apply=False, encode=lambda t, b: [0.0])
    assert rep["applied"] is False and rep["before"]["T"]["rejects"] == 1
    assert not [c for c in conn.calls if c[0].startswith("UPDATE")]


def test_embed_script_fills_only_null_vectors_in_the_window():
    rows = [("u1", "Title one", "Sum", "T"), ("u2", "Title two", "", "T")]
    conn = _embed_conn(rows)
    seen = []
    rep = embed_script.run(conn, topics=["T"], start=date(2026, 9, 21), as_of=date(2026, 10, 19),
                           apply=True, encode=lambda t, b: seen.append((t, b)) or [0.5, 0.25], workers=1)
    ups = [c for c in conn.calls if c[0].startswith("UPDATE")]
    assert len(ups) == 2 and all("embedding IS NULL" in u[0] for u in ups)
    assert ups[0][1]["e"] == "[0.5,0.25]" and rep["embedded_now"] == {"T": 2}
    assert ("Title one", "Sum") in seen                      # title + summary, as the backfill
    sel = [c for c in conn.calls if c[0].startswith("SELECT uri, title")][0][0]
    from app.services.wiley_evidence_window import window_clause
    assert window_clause("publication_date") in sel and "embedding IS NULL" in sel


def test_embed_script_stops_when_the_encoder_is_down(monkeypatch):
    monkeypatch.setattr(embed_script, "MAX_CONSECUTIVE_FAILURES", 2)
    rows = [("u1", "a", "", "T"), ("u2", "b", "", "T")]
    conn = _embed_conn(rows)

    def down(t, b):
        raise RuntimeError("encoder unreachable")

    rep = embed_script.run(conn, topics=["T"], start=date(2026, 9, 21), as_of=date(2026, 10, 19),
                           apply=True, encode=down, workers=1)
    assert rep["stopped_early"] and len(rep["failed_now"]["T"]) == 2


# ── Gate measurement ───────────────────────────────────────────────────────

def test_rejection_paths():
    long = "x" * 120
    assert gate.classify_rejection_path({"summary": "", "ingest_status": "filtered_relevance"}, None) == "no_text"
    assert gate.classify_rejection_path({"summary": long, "ingest_status": "enrichment_failed"}, None) == "no_text"
    assert gate.classify_rejection_path({"summary": long, "ingest_status": "filtered_relevance"}, True) == "ledger"
    assert gate.classify_rejection_path({"summary": long, "analyzed": True}, False) == "final_gate"
    assert gate.classify_rejection_path({"summary": long, "sentiment": "Negative"}, None) == "final_gate"
    assert gate.classify_rejection_path({"summary": long, "analyzed": False}, None) == "quick_gate"


def test_engine_parsing_prefers_the_recorded_engine():
    e = "Hybrid scoring: hybrid+llm_fallback (embed=0.50, class=0.03)"
    assert gate.parse_engine(e) == "hybrid+llm_fallback"
    assert gate.parse_engine(e, reading_method="jev") == "jev"
    assert gate.parse_engine(e, decision_engine="cross_encoder") == "cross_encoder"
    assert gate.parse_engine("Brand coverage: not coverage of this brand") == "brand_decision"
    assert gate.parse_engine("Retail deal listing (title 'Prime Day'): not news") == "deal_listing"


def test_ledger_held_only_under_the_current_gate_version():
    from app.services.rejected_candidates import GATE_IMPLEMENTATION_VERSION
    from app.collectors.url_identity import canonical_url
    a, b = "https://example.com/a", "https://example.com/b"

    def handler(sql, params):
        if "to_regclass" in sql:
            return [(True,)]
        return [(canonical_url(a), GATE_IMPLEMENTATION_VERSION + ":abc"), (canonical_url(b), "early_gate_v0:x")]

    held = gate.ledger_status(FakeConn(handler), [a, b])
    assert held == {a: True, b: False}
    no_table = gate.ledger_status(FakeConn(lambda s, p: [(False,)]), [a])
    assert no_table == {a: None}


def test_summary_rates_paths_directions_and_window_estimate():
    rows = []
    for i in range(10):   # random: 2 of 10 wrongly rejected
        rows.append({"wiley_topic": "W", "sample": "random", "path": "quick_gate" if i < 6 else "final_gate",
                     "relevant": i < 2, "direction": "challenges" if i == 0 else "neither"})
    rows.append({"wiley_topic": "W", "sample": "near_condition", "path": "quick_gate", "relevant": True,
                 "condition_intent": "challenge", "direction": "challenges"})
    rows.append({"wiley_topic": "W", "sample": "near_condition", "path": "no_text", "relevant": None,
                 "condition_intent": "support", "judge_error": "timeout"})
    s = gate.summarise(rows, {"W": 1000})["W"]
    assert s["random"]["rate"] == 0.2 and s["random"]["judged"] == 10
    lo, hi = s["random"]["interval_95"]
    assert lo < 0.2 < hi
    assert s["estimated_wrong_rejects_in_window"]["articles"] == 200
    assert s["by_path"]["random"]["quick_gate"]["wrongly_rejected"] == 2
    assert s["by_condition_intent"]["challenge"]["rate"] == 1.0
    assert s["by_condition_intent"]["support"]["judged"] == 0
    assert s["wrong_rejects_by_direction"]["challenges"] == 2
    assert s["judge_errors"] == 1


def test_judge_prompt_is_neutral_and_replies_parse():
    msgs = gate.judge_prompt("Patent Cliffs", "Tracking patent expirations", ["Revenue disruption"],
                             [{"title": "t", "summary": "s", "publication_date": "2026-10-01"}])
    assert "Judge only against the definition" in msgs[0]["content"]
    assert "Tracking patent expirations" in msgs[1]["content"]
    got = gate.parse_judgments('```json\n{"items": [{"id": 1, "relevant": true, "direction": "CHALLENGES"}]}\n```', 2)
    assert got[0] is None and got[1]["relevant"] is True and got[1]["direction"] == "challenges"


def test_conditions_fall_back_to_the_overlay_in_both_directions():
    conds = gate.conditions_for("U.S. Federal R&D Pullback", None, {"deck_scenarios": {
        "decline": {"deck_scenario_name": "Decline", "primary_signal": "budgets fall",
                    "minority_view": "budgets restored", "decision_fork": "{'adverse': 'cuts reversed'}"}}})
    intents = {c["intent"]: c["text"] for c in conds}
    assert intents["support"] == "budgets fall"
    assert "budgets restored" in intents["challenge"] and "cuts reversed" in intents["challenge"]


def test_gate_sampling_sql_uses_window_and_exact_scan():
    from app.services.wiley_evidence_window import window_clause
    assert window_clause("publication_date") in gate.random_sql()
    near = gate.near_sql()
    assert "MATERIALIZED" in near and window_clause("publication_date") in near
    assert "filtered_relevance" in gate._base_where()


def test_sampled_mode_still_runs_after_the_split(monkeypatch):
    """The routes still call the old path: newest rows, even sample, exclusive."""
    db, _ = _setup_run(monkeypatch, [], _keyword_matrix)
    pool = [{"uri": f"s{i}", "title": "budget", "summary": "", "submission_date": "2026-10-01"}
            for i in range(10)]

    async def fake_fetch(**kw):
        return [dict(a) for a in pool]

    async def fake_assign(*, scenarios, articles, margin, scenario_text_fn, article_text_fn):
        return [{"scenario_idx": 0, "score": 0.9, "margin": 0.2, "best_alt_scenario_idx": 1}
                for _ in articles]

    monkeypatch.setattr(fas, "_fetch_window_articles", fake_fetch)
    monkeypatch.setattr(reranker, "assign_exclusive", fake_assign)
    monkeypatch.setattr(reranker, "RERANK_ENABLED", True)
    run(fas.assess_run("run1", mode="live"))
    assert db.saved["evidence_count"] == 10
    assert "full_window" not in db.saved["summary"]
    # One judgment per story: ten syndicated copies of "budget" collapse to one.
    assert len(db.article_verdicts) == 1


# ── 19 Oct round: paths that had no tests ─────────────────────────────────

TOPIC = "U.S. Federal R&D Pullback"
WIN = (date(2026, 9, 21), date(2026, 10, 19))


def _budget_pool(n, prefix="a"):
    return [{"uri": f"{prefix}{i}", "title": f"Item {i} on budget", "summary": "",
             "publication_date": "2026-10-01", "has_embedding": True} for i in range(n)]


def test_carry_over_takes_an_edit_made_during_the_run(monkeypatch):
    """The start-of-run carry-over came from row "old"; an editor then
    locked a new briefing on row "newer" of the same run. The save re-reads
    that run's newest row and keeps the edit."""
    db, _ = _setup_run(monkeypatch, _budget_pool(3), _keyword_matrix)
    start_carry = fas.carry_over_from({"id": "old", "run_id": "run1",
                                       "summary": {"topic_briefing": "stale"},
                                       "summary_locked_keys": []})
    seen = []

    def latest(db_, topic, run_id=None):
        seen.append((topic, run_id))
        return {"id": "newer", "run_id": "run1", "summary": {"topic_briefing": "edited mid-run"},
                "summary_locked_keys": ["topic_briefing"], "scenario_verdicts": []}

    monkeypatch.setattr(fas, "_latest_live_row", latest)
    run(fas.assess_run("run1", mode="live", full_window=True, carry_over=start_carry, window=WIN))
    s = db.saved["summary"]
    assert s["topic_briefing"] == "edited mid-run" and s["carried_over_from"] == "newer"
    assert db.saved["summary_locked_keys"] == ["topic_briefing"]
    assert seen == [(TOPIC, "run1")]                # looked up by topic AND run


def test_a_new_forecast_run_gets_no_prose_from_another_run(monkeypatch):
    """Topic X's newest live row belongs to run0 and has a briefing, locks
    and synthesis. A live run of run1 (a new forecast) must start clean,
    whether the old row comes from the re-read or was passed in."""
    db, _ = _setup_run(monkeypatch, _budget_pool(3), _keyword_matrix)
    old_row = {"id": "r0row", "run_id": "run0", "summary": {"topic_briefing": "about run0"},
               "summary_locked_keys": ["topic_briefing"],
               "scenario_verdicts": [{"scenario_key": None, "scenario_title": "Federal R&D funding decline",
                                      "top_articles": {"deck_info": {"deck_scenario_name":
                                                                     "Federal R&D funding decline"}},
                                      "synthesis": {"text": "run0 synthesis"}}]}
    # The real run-keyed read: rows of run0 do not match run1.
    monkeypatch.setattr(fas, "_latest_live_row",
                        lambda db_, topic, run_id=None: old_row if run_id in (None, "run0") else {})
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN,
                       carry_over=fas.carry_over_from(old_row)))
    s = db.saved["summary"]
    assert "topic_briefing" not in s and s.get("carried_over_from") is None
    assert db.saved["summary_locked_keys"] == []
    assert all(not v.get("synthesis") for v in db.verdicts)


def test_latest_live_row_for_carry_over_filters_by_run():
    conn = FakeConn()
    fas._latest_live_row(FakeDB(conn), TOPIC, run_id="run1")
    sql, params = conn.calls[0]
    assert "a.run_id = :r" in sql and params == {"t": TOPIC, "r": "run1"}


def test_pair_for_a_different_run_is_refused_before_any_work(monkeypatch):
    # A new run's deck scenario keys are derived from its own run id, so
    # they can never match the previous row's; the old "no carry-over"
    # branch always died in check_deck_names. Now it stops up front.
    calls, _ = _pair_setup(monkeypatch)
    with pytest.raises(ValueError, match="not the run of the previous live row"):
        run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4",
                                      protocols=FROZEN, run_id="run-new"))
    assert calls == []
    calls, _ = _pair_setup(monkeypatch)
    run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4",
                                  protocols=FROZEN, run_id="run1"))
    assert calls[0]["carry_over"]["from_assessment_id"] == "old"


def test_carry_over_keeps_the_prose_version_stamp():
    prev = {"id": "a", "run_id": "r", "summary": {"topic_briefing": "B", "next_steps": ["n"],
                                                  "assessment_versions": {"topic_briefing": "V"}},
            "summary_locked_keys": []}
    carry = fas.carry_over_from(prev)
    assert carry["summary"]["assessment_versions"] == {"topic_briefing": "V"}
    assert carry["from_run_id"] == "r"


def test_latest_live_row_is_keyed_by_topic_like_the_bundle():
    conn = FakeConn()
    assert fas._latest_live_row(FakeDB(conn), TOPIC) == {}
    sql, params = conn.calls[0]
    assert "a.topic = :t" in sql and "run_id" not in sql and params == {"t": TOPIC}


def test_sampled_run_refused_when_another_run_of_the_topic_is_full_window(monkeypatch):
    """The monitor assesses the newest horizons run; the bundle reads the
    topic's newest live row. A sampled row for a new run must not replace a
    full-window row of an older run."""
    db, _ = _setup_run(monkeypatch, [], _keyword_matrix)
    monkeypatch.setattr(fas, "_latest_live_row", lambda db_, topic: {
        "id": "fw", "run_id": "run-sept", "summary": json.dumps({"full_window": True})})
    fetched = []

    async def fetch(**kw):
        fetched.append(kw)
        return []

    monkeypatch.setattr(fas, "_fetch_window_articles", fetch)
    with pytest.raises(fas.FullWindowAssessed, match="run-sept"):
        run(fas.assess_run("run-oct", mode="live"))
    assert fetched == [] and db.saved == {}


def test_empty_sampled_live_run_is_not_written_over_hand_state(monkeypatch):
    db, _ = _setup_run(monkeypatch, [], _keyword_matrix)

    async def fetch(**kw):
        return []

    monkeypatch.setattr(fas, "_fetch_window_articles", fetch)
    hand = {"id": "prev", "run_id": "run1", "summary": {"topic_briefing": "B"},
            "summary_locked_keys": ["topic_briefing"], "scenario_verdicts": []}
    monkeypatch.setattr(fas, "_latest_live_row", lambda db_, topic, run_id=None: hand)
    with pytest.raises(fas.EmptyAssessmentWindow):
        run(fas.assess_run("run1", mode="live"))
    assert db.facade.empty_saved == []
    # A placebo row is never the bundle's row, so an empty one is written.
    run(fas.assess_run("run1", mode="placebo"))
    assert len(db.facade.empty_saved) == 1 and db.facade.empty_saved[0]["mode"] == "placebo"
    # And with no hand state on the newest live row, an empty live row is written.
    monkeypatch.setattr(fas, "_latest_live_row", lambda db_, topic, run_id=None: {})
    run(fas.assess_run("run1", mode="live"))
    assert db.facade.empty_saved[-1]["mode"] == "live"


def test_empty_full_window_live_run_writes_nothing(monkeypatch):
    db, _ = _setup_run(monkeypatch, [], _keyword_matrix)
    with pytest.raises(fas.EmptyAssessmentWindow):
        run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert db.saved == {} and db.facade.empty_saved == []


def test_placebo_pool_reaches_back_when_the_equal_window_is_short(monkeypatch):
    from datetime import timedelta
    p_start, p_end = fas.placebo_window(*WIN)
    far = p_end - timedelta(days=fas.PLACEBO_MAX_LOOKBACK_DAYS - 1)
    wide = [{"uri": f"w{i}", "publication_date": (p_end - timedelta(days=i)).isoformat()} for i in range(50)]
    calls = []

    async def fetch(*, eval_topics, start, as_of, admissions=None):
        calls.append((start, as_of))
        return wide[:5] if start == p_start else list(wide)

    monkeypatch.setattr(fas, "_fetch_full_window_articles", fetch)
    pool, info = run(fas._placebo_pool(eval_topics=["T"], start=WIN[0], as_of=WIN[1], target=30))
    assert len(pool) == 30 and info["rule"] == "extended_back" and info["base_count"] == 5
    assert calls == [(p_start, p_end), (far, p_end)]
    assert info["window"] == {"start": wide[29]["publication_date"], "as_of": p_end.isoformat()}
    pool, info = run(fas._placebo_pool(eval_topics=["T"], start=WIN[0], as_of=WIN[1], target=80))
    assert len(pool) == 50 and info["rule"] == "extended_back_short"
    assert info["window"]["start"] == far.isoformat()


def test_save_assessment_writes_all_or_nothing():
    conn = FakeConn(fail_on_insert="forecast_article_verdicts")
    row = {"scenario_idx": 0, "horizon_type": "h1", "scenario_title": "A", "verdict_label": "Inconclusive"}
    with pytest.raises(RuntimeError):
        fas._save_assessment(FakeDB(conn), assessment={"id": "a1", "run_id": "r", "topic": "T", "summary": {}},
                             scenario_rows=[row], article_rows=[{"article_uri": "u", "verdict": "contradicts"}],
                             summary_locked_keys=["topic_briefing"])
    assert conn.rollbacks == 1 and conn.commits == 0
    ok = FakeConn()
    fas._save_assessment(FakeDB(ok), assessment={"id": "a1", "run_id": "r", "topic": "T", "summary": {}},
                         scenario_rows=[row], article_rows=[], summary_locked_keys=["topic_briefing"])
    assert ok.commits == 1 and ok.inserts["forecast_assessments"][0]["status"] == "completed"
    assert ok.inserts["forecast_assessments"][0]["summary_locked_keys"] == ["topic_briefing"]


# ── Recovered articles beat the alignment floor ───────────────────────────

ADM = {"cadence": "quarterly", "period_label": "2026-Q4", "topics": ["W", "T"]}


def test_fetch_takes_articles_with_a_recovery_accept_whatever_their_score(monkeypatch):
    conn = FakeConn(lambda sql, p: [(True,)] if "to_regclass" in sql else [])
    db = FakeDB(conn)
    import app.database as appdb
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    run(fas._fetch_full_window_articles(eval_topics=["T"], start=WIN[0], as_of=WIN[1], admissions=ADM))
    sql, params = [c for c in conn.calls if "FROM articles" in c[0]][0]
    # The accept is an alternative to the topic and score rule, not an extra filter.
    assert "OR EXISTS" in sql and "wiley_article_admissions" in sql
    assert params["adm_c"] == "quarterly" and params["adm_p"] == "2026-Q4"
    assert params["adm_topics"] == ["W", "T"] and params["adm_statuses"] == list(fas.RECOVERY_STATUSES)
    # The window and the reject states still apply to recovered rows.
    from app.services.wiley_evidence_window import window_clause
    where = sql.split("WHERE", 1)[1]
    assert window_clause("publication_date") in where and "<> ALL(:rejects)" in where
    # A site without the table (ev_003 not applied) reads as before.
    conn2 = FakeConn(lambda sql, p: [(False,)] if "to_regclass" in sql else [])
    db.conn = conn2
    run(fas._fetch_full_window_articles(eval_topics=["T"], start=WIN[0], as_of=WIN[1], admissions=ADM))
    sql2 = [c for c in conn2.calls if "FROM articles" in c[0]][0][0]
    assert "wiley_article_admissions" not in sql2 and "FALSE AS recovered" in sql2


def test_assessment_counts_recovered_articles(monkeypatch):
    pool = _budget_pool(4)
    pool.append({"uri": "nasa", "title": "NASA administrator downplays proposed cuts", "summary": "",
                 "publication_date": "2026-10-02", "topic": "Space Policy", "topic_alignment_score": 0.2,
                 "recovered": True})
    pool.append({"uri": "ok", "title": "Recovered and above the floor", "summary": "",
                 "publication_date": "2026-10-02", "topic": TOPIC, "topic_alignment_score": 0.8,
                 "recovered": True})
    db, seen = _setup_run(monkeypatch, pool, _keyword_matrix)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN,
                       cadence="quarterly", period_label="2026-Q4"))
    adm = seen["fetches"][0][2]
    # Only this topic's own recoveries: a sister topic's recoveries belong to it.
    assert adm == {"cadence": "quarterly", "period_label": "2026-Q4", "topics": [TOPIC]}
    s = db.saved["summary"]
    assert s["articles_analysed"] == 6 and s["articles_recovered"] == 2
    assert s["articles_recovered_below_rule"] == 1
    assert s["window_rule"]["recovered_admissions"] == adm
    # Without a period nothing is admitted by decision.
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert seen["fetches"][-1][2] is None


# ── Evidence protocols are required for the pair ──────────────────────────

PROTOS = {"Federal R&D funding decline": {"conditions": [
    {"id": "c1", "intent": "challenge", "text": "administrator downplays proposed cuts"}]},
    "Private open source innovation": {"conditions": [
        {"id": "c2", "intent": "challenge", "text": "industry labs cut open releases"}]}}


def test_missing_challenge_protocol_stops_before_scoring_when_required(monkeypatch):
    db, seen = _setup_run(monkeypatch, _budget_pool(3), _keyword_matrix)
    with pytest.raises(fas.MissingEvidenceProtocol, match="Private open source innovation"):
        run(fas.assess_run("run1", mode="live", full_window=True, window=WIN, require_protocols=True,
                           protocols={"Federal R&D funding decline": PROTOS["Federal R&D funding decline"]}))
    assert "fetch" not in seen and db.saved == {}
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN, require_protocols=True,
                       protocols=PROTOS))
    assert db.saved["summary"]["challenge_from_overlay"] == []
    # Not required: it runs on the overlay and says which scenarios did.
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert set(db.saved["summary"]["challenge_from_overlay"]) == set(PROTOS)


def test_pair_requires_cadence_and_period():
    with pytest.raises(TypeError):
        run(fas.assess_pair_for_wiley(TOPIC, WIN))
    with pytest.raises(ValueError, match="cadence and period_label"):
        run(fas.assess_pair_for_wiley(TOPIC, WIN, cadence="", period_label="2026-Q4"))


def test_scenarios_without_challenge_protocol_skips_done_and_promoted():
    scen = [dict(SCEN[0]), dict(SCEN[1], _status="done"), {"title": "Promoted", "origin": "user_promoted"}]
    assert fas.scenarios_without_challenge_protocol(scen, None) == ["Federal R&D funding decline"]
    assert fas.scenarios_without_challenge_protocol(scen, PROTOS) == []
    support_only = {"Federal R&D funding decline": {"conditions": [{"intent": "support", "text": "x"}]}}
    assert fas.scenarios_without_challenge_protocol(scen, support_only) == ["Federal R&D funding decline"]


# ── No verdict from counts ─────────────────────────────────────────────────

def test_full_window_rows_carry_no_count_derived_label(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(30), _keyword_matrix,
                       {(f"a{i}", "Federal R&D funding decline"): "supports_trajectory" for i in range(30)})
    monkeypatch.setattr(fas, "_decide_verdict_label", lambda **kw: "On-track")
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    rows = db.verdicts
    assert rows and all(r["verdict_label"] == fas.FULL_WINDOW_VERDICT_LABEL for r in rows)
    assert fas.FULL_WINDOW_VERDICT_LABEL == "not_labelled"
    assert "Inconclusive" not in json.dumps(rows)
    assert all("Verdict" not in (r["summary_md"] or "") for r in rows)
    assert "On-track" not in json.dumps(db.saved) and "On-track" not in json.dumps(rows)
    decline = [r for r in rows if r["scenario_title"] == "Federal R&D funding decline"][0]
    assert decline["supports"] == 30 and "30 supporting" in decline["summary_md"]


def test_sampled_rows_keep_the_stage_e_label(monkeypatch):
    db, _ = _setup_run(monkeypatch, [], _keyword_matrix)
    pool = _budget_pool(5, "s")

    async def fetch(**kw):
        return [dict(a) for a in pool]

    async def assign(*, scenarios, articles, margin, scenario_text_fn, article_text_fn):
        return [{"scenario_idx": 0, "score": 0.9, "margin": 0.2, "best_alt_scenario_idx": 1} for _ in articles]

    monkeypatch.setattr(fas, "_fetch_window_articles", fetch)
    monkeypatch.setattr(reranker, "assign_exclusive", assign)
    monkeypatch.setattr(fas, "_decide_verdict_label", lambda **kw: "On-track")
    run(fas.assess_run("run1", mode="live"))
    assert {r["verdict_label"] for r in db.verdicts} == {"On-track"}


def test_baseline_is_described_with_an_interval_and_no_label():
    # About ten extra supporting articles on a 1,958-article window: the old
    # rule called this "Above baseline"; the interval spans zero.
    live = {"evidence_count": 1958, "scenario_verdicts": [{"scenario_idx": 0, "supports": 30}]}
    placebo = {"evidence_count": 1958}
    out = fas.describe_baseline(live, placebo, {0: {"supports": 20}})
    row = out["per_scenario"][0]
    assert out["status"] == "available" and "label" not in row and "net_rate" not in row
    assert row["difference_points"] == pytest.approx(100 * 10 / 1958, abs=1e-3)
    lo, hi = row["difference_interval_95_points"]
    assert lo < 0 < row["difference_points"] < hi
    assert "30 of 1,958" in row["description"] and "20 of 1,958" in row["description"]
    for word in ("Above", "Below", "baseline", "Strengthening", "Cooling"):
        assert word not in row["description"]


def test_baseline_unavailable_when_placebo_is_empty_or_much_smaller():
    live = {"evidence_count": 1958, "scenario_verdicts": [{"scenario_idx": 0, "supports": 30}]}
    for placebo_n in (0, 500):
        out = fas.describe_baseline(live, {"evidence_count": placebo_n}, {})
        row = out["per_scenario"][0]
        assert out["status"] == "unavailable" and out["unavailable_reason"]
        assert row["available"] is False and "live_rate" not in row and "net_rate" not in row
        assert row["difference_points"] is None and row["difference_interval_95_points"] is None
        assert "label" not in row and "No pre-forecast comparison" in row["description"]
        assert row["live_supports"] == 30 and row["placebo_pool"] == placebo_n


def test_pair_correction_writes_figures_only(monkeypatch):
    live = {"id": "L", "evidence_count": 100, "scenario_verdicts": [{"scenario_idx": 0, "supports": 9}]}
    placebo = {"id": "P", "evidence_count": 100, "scenario_verdicts": [{"scenario_idx": 0, "supports": 3}]}
    db = FakeDB()
    db.facade.get_latest_forecast_assessment_by_id = lambda aid: live
    import app.database as appdb
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(fas, "_load_assessment_by_id", lambda aid: placebo)
    written = []
    monkeypatch.setattr(fas, "_write_correction", lambda db_, aid, c: written.append((aid, c)))
    out = fas.apply_baseline_correction(live_assessment_id="L", placebo_assessment_id="P",
                                        pair={"live_n": 100, "placebo_n": 100})
    assert written[0][0] == "L" and out["pair"] == {"live_n": 100, "placebo_n": 100}
    assert "label" not in json.dumps(out["per_scenario"])
    assert "net_rate" not in json.dumps(out["per_scenario"])
    # The sampled Forecast Tracker path is unchanged.
    legacy = fas.apply_baseline_correction(live_assessment_id="L", placebo_assessment_id="P")
    assert legacy["per_scenario"][0]["label"] == "Above baseline"


def test_baseline_says_how_many_were_judged_and_leaves_out_accept_only_recoveries():
    live = {"evidence_count": 1000, "scenario_verdicts": [{"scenario_idx": 0, "supports": 25}],
            "summary": json.dumps({
                "articles_recovered_below_rule": 10,
                "per_scenario_judging": {"0": {"pairs_attempted": 120, "judge_errors": 3,
                                               "pairs_judged": 117, "supports_below_rule": 5}}})}
    placebo = {"evidence_count": 990, "summary": {"per_scenario_judging": {
        "0": {"pairs_attempted": 100, "judge_errors": 0, "pairs_judged": 100, "supports_below_rule": 0}}}}
    out = fas.describe_baseline(live, placebo, {0: {"supports": 18}})
    row = out["per_scenario"][0]
    # The comparison uses the rule-drawn pools on both sides.
    assert row["live_pool"] == 990 and row["live_supports"] == 20 and row["placebo_pool"] == 990
    assert row["live_supports_all"] == 25 and row["live_pool_all"] == 1000
    assert row["live_recovered_below_rule"] == 10 and row["live_supports_recovered_below_rule"] == 5
    assert row["difference_points"] == pytest.approx(100 * 2 / 990, abs=1e-3)
    d = row["description"]
    assert "Of 1,000 articles read since the forecast, 117 were judged against this scenario" in d
    assert "25 were judged supporting" in d and "20 of 990" in d and "18 of 990" in d
    assert "leaves out 10 recovered articles" in d and "5 of them judged supporting" in d
    # Missing judgments are visible in the figures and the sentence.
    assert row["live_judge_errors"] == 3 and row["live_pairs_attempted"] == 120
    assert "3 of 120 since the forecast" in d and "in the window before it" not in d.split("failed")[1]


def test_stage_d_records_judging_per_scenario(monkeypatch):
    pool = _budget_pool(6)
    pool.append({"uri": "nasa", "title": "budget cut recovered", "summary": "", "publication_date": "2026-10-02",
                 "topic": "Space Policy", "topic_alignment_score": 0.1, "recovered": True})
    jev = {("nasa", "Federal R&D funding decline"): "supports_trajectory",
           ("a0", "Federal R&D funding decline"): "supports_trajectory"}
    db, _ = _setup_run(monkeypatch, pool, _keyword_matrix, jev)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN,
                       cadence="quarterly", period_label="2026-Q4"))
    s = db.saved["summary"]
    j = s["per_scenario_judging"]["0"]
    assert j["pairs_attempted"] == j["pairs_judged"] == 7 and j["judge_errors"] == 0
    assert j["supports_below_rule"] == 1
    assert s["articles_analysed"] == 7 and s["articles_analysed_by_rule"] == 6


def test_writer_payload_has_no_above_or_below_for_a_difference_spanning_zero():
    try:
        from app.services.wiley_bundle_supervisor import _topic_data_payload
    except Exception as e:  # another builder is editing it
        pytest.skip(f"supervisor not importable: {e}")
    live = {"evidence_count": 1958, "scenario_verdicts": [{"scenario_idx": 0, "supports": 40}]}
    bc = fas.describe_baseline(live, {"evidence_count": 1958}, {0: {"supports": 30}})
    lo, hi = bc["per_scenario"][0]["difference_interval_95_points"]
    assert lo < 0 < hi
    assessment = {"topic": TOPIC, "summary": {"baseline_correction": {
        "per_scenario": {"0": bc["per_scenario"][0]}}},
        "scenario_verdicts": [{"scenario_idx": 0, "scenario_title": "A", "horizon_type": "h1",
                               "verdict_label": fas.FULL_WINDOW_VERDICT_LABEL, "supports": 40,
                               "top_articles": {"deck_info": {"deck_scenario_name": "A"}}}]}
    payload = _topic_data_payload(assessment, [], None)
    text = json.dumps(payload["scenarios"]).lower()
    for word in ("above", "below", "inconclusive", "strengthening", "cooling"):
        assert word not in text, word


# ── Judge failures are counted, not neutral ────────────────────────────────

def test_unparseable_or_empty_replies_are_failures():
    for reply in ("", "not json", '{"rationale": "no verdict"}', "[1, 2]"):
        assert fas._parse_classifier_json(reply).get("judge_error")
    good = fas._parse_classifier_json('```json\n{"verdict": "contradicts", "confidence": 0.8}\n```')
    assert good["verdict"] == "contradicts" and "judge_error" not in good


def test_failed_judgments_are_counted_and_left_out(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(40), _keyword_matrix)
    monkeypatch.setattr(fas, "JUDGE_MAX_ERROR_RATE", 0.5)

    async def jev(*, forecast_iso, scenario, article):
        if article["uri"] == "a0":
            return None                                   # Jev unavailable for this one
        return {"verdict": "neutral_context", "evidence_type": "commentary", "confidence": 0.9,
                "best_alt_scenario_idx": None, "rationale": "fake"}

    async def llm(**kw):
        return fas._failed_verdict("Empty model response")

    monkeypatch.setattr(fas, "_classify_with_jev", jev)
    monkeypatch.setattr(fas, "_classify_with_llm", llm)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    s = db.saved["summary"]
    assert s["judge_errors"] >= 1 and s["judge_errors"] == s["judge_fallbacks"]
    assert s["pairs_attempted"] == s["pairs_judged"] + s["judge_errors"]
    assert "a0" not in {v["article_uri"] for v in db.article_verdicts}
    assert s["articles_judged"] == len({v["article_uri"] for v in db.article_verdicts})
    assert s["judge_error_examples"][0]["article_uri"] == "a0"


def test_too_many_failed_judgments_stop_a_full_window_run(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(10), _keyword_matrix)

    async def jev(**kw):
        raise TimeoutError("jev timed out")

    monkeypatch.setattr(fas, "_classify_with_jev", jev)
    with pytest.raises(fas.JudgeFailures):
        run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert db.saved == {}


# ── Embedding: no-text rejects get a title-only vector ─────────────────────

def test_embed_script_embeds_no_text_rejects_from_the_title():
    rows = [("u1", "Title one", "leftover text", "T", "enrichment_failed"),
            ("u2", "Title two", "Body", "T", "filtered_relevance")]
    conn = _embed_conn(rows)
    seen = []
    rep = embed_script.run(conn, topics=["T"], start=WIN[0], as_of=WIN[1], apply=True,
                           encode=lambda t, b: seen.append((t, b)) or [0.1], workers=1)
    assert ("Title one", "") in seen and ("Title two", "Body") in seen
    assert rep["embedded_now"] == {"T": 2}
    sel = [c for c in conn.calls if c[0].startswith("SELECT uri, title")][0]
    assert "enrichment_failed" in sel[1]["states"] and "ingest_status" in sel[0]


# ── Entry point script ─────────────────────────────────────────────────────

cli = _load_script("wiley_recover_and_assess")


def test_cli_reads_relevant_rows_from_the_gate_csv(tmp_path):
    import csv as _csv
    p = tmp_path / "gate_measure.csv"
    with open(p, "w", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=gate.CSV_FIELDS)
        w.writeheader()
        jm = {"judge_model": "bedrock-kimi-k2-5", "judge_read": gate.JUDGE_READ}
        w.writerow({"wiley_topic": "W", "uri": "u1", "relevant": True, "reason": "on topic", **jm})
        w.writerow({"wiley_topic": "W", "uri": "u1", "relevant": True, **jm})           # duplicate
        w.writerow({"wiley_topic": "W", "uri": "u2", "relevant": False, **jm})
        w.writerow({"wiley_topic": "W", "uri": "u3", "relevant": "", "judge_error": "timeout", **jm})
        w.writerow({"wiley_topic": "X", "uri": "u4", "relevant": True, **jm})
    rows = cli.load_recovery_rows(str(p))
    assert [(r["wiley_topic"], r["uri"]) for r in rows] == [("W", "u1"), ("X", "u4")]
    assert [r["uri"] for r in cli.load_recovery_rows(str(p), ["X"])] == ["u4"]
    assert rows[0]["decided_by"] == "gate-measure:bedrock-kimi-k2-5"
    assert rows[0]["provenance"]["judge_read"] == gate.JUDGE_READ


def test_cli_recover_lists_without_apply_and_records_each_result():
    calls = []

    async def fake_recover(db, uri, wiley_topic, **kw):
        calls.append((uri, kw))
        if uri == "bad":
            raise RuntimeError("no article row")
        return {"status": "recovered", "admission_id": 3, "steps": {}}

    rows = [{"wiley_topic": "W", "uri": "u1", "judge_reason": "on topic"}, {"wiley_topic": "W", "uri": "bad"}]
    dry = run(cli.run_recover(None, rows, cadence="quarterly", period_label="2026-Q4", decided_by="hand:o",
                              reason="why", apply=False, recover=fake_recover, log=lambda *a: None))
    assert calls == [] and dry["by_status"] == {"would_recover": 2}
    rep = run(cli.run_recover(None, rows, cadence="quarterly", period_label="2026-Q4", decided_by="hand:o",
                              reason="why", apply=True, recover=fake_recover, log=lambda *a: None))
    assert rep["by_status"] == {"recovered": 1, "error": 1}
    assert calls[0][1]["decided_by"] == "hand:o" and calls[0][1]["period_label"] == "2026-Q4"
    assert "on topic" in calls[0][1]["reason"]


def test_cli_recover_exit_counts_every_status_that_is_not_a_success():
    assert cli.recover_failures({"by_status": {"recovered": 3, "already_approved": 1}}) == 0
    assert cli.recover_failures({"by_status": {"would_recover": 4}}) == 0
    assert cli.recover_failures({"by_status": {"recovered": 1, "analysis_failed": 2, "error": 1}}) == 3


def test_cli_assess_without_dates_leaves_the_window_to_the_protocols():
    got = []

    async def fake_pair(topic, window, **kw):
        got.append(window)
        return {"live_id": "L"}

    rep = run(cli.run_assess(None, ["A"], window=None, cadence="quarterly", period_label="2026-Q4",
                             apply=True, assess=fake_pair, log=lambda *a: None))
    assert got == [None] and rep["window"] == "from the evidence protocols"


def test_cli_assess_passes_cadence_period_and_fallback_choice():
    got = []

    async def fake_pair(topic, window, **kw):
        got.append((topic, window, kw))
        return {"live_id": "L"}

    rep = run(cli.run_assess(None, ["A"], window=WIN, cadence="quarterly", period_label="2026-Q4",
                             apply=True, assess=fake_pair, log=lambda *a: None))
    assert rep["topics"]["A"]["status"] == "done"
    t, w, kw = got[0]
    assert w == WIN and kw["cadence"] == "quarterly" and kw["period_label"] == "2026-Q4"
    assert kw["allow_overlay_fallback"] is False


# ── Closed minors, 19 Oct round ───────────────────────────────────────────

def test_full_window_live_row_gets_figures_only_even_without_pair(monkeypatch):
    live = {"id": "L", "evidence_count": 100, "summary": json.dumps({"full_window": True}),
            "scenario_verdicts": [{"scenario_idx": 0, "supports": 9}]}
    placebo = {"id": "P", "evidence_count": 100, "scenario_verdicts": [{"scenario_idx": 0, "supports": 3}]}
    db = FakeDB()
    db.facade.get_latest_forecast_assessment_by_id = lambda aid: live
    import app.database as appdb
    monkeypatch.setattr(appdb, "get_database_instance", lambda: db)
    monkeypatch.setattr(fas, "_load_assessment_by_id", lambda aid: placebo)
    written = []
    monkeypatch.setattr(fas, "_write_correction", lambda db_, aid, c: written.append((aid, c)))
    out = fas.apply_baseline_correction(live_assessment_id="L", placebo_assessment_id="P")
    blob = json.dumps(out["per_scenario"])
    assert written and "label" not in blob and "net_rate" not in blob and "baseline" not in blob
    assert out["per_scenario"][0]["difference_points"] is not None


def test_full_window_rows_carry_no_consensus_share(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(30), _keyword_matrix,
                       {(f"a{i}", "Federal R&D funding decline"): "supports_trajectory" for i in range(30)})
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert db.verdicts and all(r.get("current_consensus_pct") is None for r in db.verdicts)
    decline = [r for r in db.verdicts if r["scenario_title"] == "Federal R&D funding decline"][0]
    assert decline["supports"] == 30


def test_limitation_says_rejected_articles_count_only_after_recovery():
    text = fas.ASSESSMENT_LIMITATION
    assert "rejected" in text and "recovery accept" in text and "sample" in text


GATE = {"window": {"start": "2026-09-21", "as_of": "2026-10-19"}, "model": "m", "dry_run": False,
        "topics": {TOPIC: {"window_rejects": 5000,
                           "random": {"sampled": 200, "judged": 198, "wrongly_rejected": 12,
                                      "rate": 0.0606, "interval_95": [0.035, 0.103]},
                           "estimated_wrong_rejects_in_window": {"articles": 303, "low": 175, "high": 515}}}}


def test_gate_measure_for_topic_cuts_the_summary_and_checks_the_window():
    gm = fas.gate_measure_for_topic(GATE, TOPIC, ("2026-09-21", "2026-10-19"))
    assert gm["false_reject_rate"] == 0.0606 and gm["window_rejects"] == 5000
    assert gm["estimated_wrong_rejects_in_window"]["articles"] == 303 and gm["window_matches"] is True
    assert fas.gate_measure_for_topic(GATE, TOPIC, ("2026-09-21", "2026-10-26"))["window_matches"] is False
    assert fas.gate_measure_for_topic(GATE, "Other topic") is None
    assert fas.gate_measure_for_topic(None, TOPIC) is None


def test_pair_carries_the_measured_false_reject_rate(monkeypatch):
    calls, got = _pair_setup(monkeypatch, live_summary={"articles_recovered": 7})
    out = run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4",
                                        protocols=FROZEN, gate_measure=GATE, with_placebo=True))
    gm = got["pair"]["gate_measure"]
    assert gm["false_reject_rate"] == 0.0606 and gm["articles_recovered"] == 7
    assert gm["window_matches"] is True and out["gate_measure"] == gm
    # The measurement goes into the live row's own insert, not only the patch.
    assert calls[0]["summary_extra"]["gate_measure"]["false_reject_rate"] == 0.0606
    _, got = _pair_setup(monkeypatch)
    run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4", protocols=FROZEN,
                                  with_placebo=True))
    assert "gate_measure" not in got["pair"]


def test_pair_without_placebo_runs_live_only_and_marks_the_row(monkeypatch):
    calls, got = _pair_setup(monkeypatch, live_summary={"articles_recovered": 2})
    monkeypatch.setattr(fas, "WILEY_ASSESS_PLACEBO", False)
    out = run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4",
                                        protocols=FROZEN, gate_measure=GATE))
    assert [c["mode"] for c in calls] == ["live"] and got == {}      # no correction written
    assert calls[0]["summary_extra"]["placebo_skipped"] == fas.PLACEBO_SKIPPED_REASON
    assert out["placebo_id"] is None and out["baseline_correction"] is None
    assert out["gate_measure"]["articles_recovered"] == 2 and out["live_n"] == 412


# ── F-assessment-gate review fixes, 19 Oct ────────────────────────────────

def test_state_only_judgments_are_counted_as_challenging_in_the_description(monkeypatch):
    # The LLM fallback can return supports_state_contradicts_trajectory; it
    # used to vanish from all three printed counts.
    pool = _budget_pool(3)
    jev = {("a0", "Federal R&D funding decline"): "supports_state_contradicts_trajectory",
           ("a1", "Federal R&D funding decline"): "contradicts",
           ("a2", "Federal R&D funding decline"): "supports_trajectory"}
    db, _ = _setup_run(monkeypatch, pool, lambda d, qs: [0.9 for _ in qs], jev)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    row = [v for v in db.verdicts if v["scenario_title"] == "Federal R&D funding decline"][0]
    assert "1 supporting, 2 challenging (1 of them back the current state" in row["summary_md"]
    assert row["contradicts"] == 1                  # the column keeps its meaning
    assert "state_only" not in row                   # helper field is not a column


def test_saved_row_lists_its_limits_and_scenarios_without_a_challenge_probe(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(3), _keyword_matrix)
    db.facade.get_forecast_user_scenarios = lambda run_id: [
        {"id": 41, "title": "Promoted: state funds step in", "description": "states fund labs",
         "horizon_type": "h2"}]
    gm = fas.gate_measure_for_topic(GATE, TOPIC, ("2026-09-21", "2026-10-19"))
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN,
                       summary_extra={"gate_measure": gm}))
    s = db.saved["summary"]
    # The promoted scenario and "private" (no minority view) get no challenge
    # probe at all; "decline" gets the overlay's.
    assert s["challenge_probe_missing"] == ["Private open source innovation",
                                            "Promoted: state funds step in"]
    limits = s["assessment_limits"]
    assert limits[0].endswith(fas.ASSESSMENT_LIMITATION)
    assert limits[0].startswith("The assessment reads approved articles filed under")
    joined = " ".join(limits)
    assert "Evidence against Federal R&D funding decline was searched with the overlay" in joined
    assert "Private open source innovation, Promoted: state funds step in had no search" in joined
    assert ("m re-read a random sample of 198 articles the relevance gate rejected and judged 12 of "
            "them relevant (6.1%, 95% interval 3.5% to 10.3%)") in joined
    assert "one model disagreeing with the gate, not a checked count" in joined
    assert "about 303 of the window's rejects relevant (175 to 515)" in joined
    assert s["gate_measure"]["articles_recovered"] == 0     # filled from this row


def test_limits_report_failed_and_fallback_judgments_and_a_partial_gate_sample():
    out = fas.assessment_limits({"judge_errors": 4, "pairs_attempted": 100, "judge_fallbacks": 3,
                                 "judge_fallbacks_to": "bedrock-kimi-k2-5",
                                 "gate_measure": {"false_reject_rate": None, "random_partial": True,
                                                  "window_matches": False}})
    assert "4 of 100 article judgments failed and are not counted." in out
    assert "3 judgments fell back from Jev to bedrock-kimi-k2-5." in out
    assert any("not measured" in x for x in out) and any("different window" in x for x in out)
    assert fas.assessment_limits({}) == []


def test_baseline_live_pool_matches_evidence_count_with_accept_only_recoveries():
    live = {"evidence_count": 2000, "scenario_verdicts": [{"scenario_idx": 0, "supports": 40}],
            "summary": {"articles_recovered_below_rule": 30}}
    out = fas.describe_baseline(live, {"evidence_count": 1970}, {0: {"supports": 20}})
    # The single-topic deck prints live_pool as "Articles analysed".
    assert out["live_pool"] == 2000 and out["comparison_live_pool"] == 1970
    assert out["per_scenario"][0]["live_pool"] == 1970


def test_recovery_keeps_its_status_when_the_decision_columns_fail(monkeypatch):
    log = _patch_recovery(monkeypatch)

    def broken(db, uri, by, why, score):
        raise RuntimeError("deadlock detected")

    monkeypatch.setattr(rec, "_record_decision", broken)
    svc = FakeSvc()
    out = run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                                  decided_by="hand:oliver", reason="on topic", svc=svc))
    # The article is approved, so its admission must say "recovered".
    assert svc.async_db.updates[0]["ingest_status"] == "approved"
    assert out["status"] == "recovered" and log[-1][1]["recovery"]["status"] == "recovered"
    assert out["steps"]["decision_columns"].startswith("failed: deadlock detected")
    assert "embedding" in svc.calls                  # the later steps still ran


def test_gate_random_rate_is_withheld_when_the_call_budget_cut_the_sample():
    rows = [{"wiley_topic": "W", "sample": "random", "path": "quick_gate", "relevant": True},
            {"wiley_topic": "W", "sample": "random", "path": "quick_gate", "relevant": False}]
    rows += [{"wiley_topic": "W", "sample": "random", "path": "quick_gate", "relevant": None,
              "judge_error": gate.BUDGET_ERROR} for _ in range(6)]
    s = gate.summarise(rows, {"W": 1000})["W"]
    assert s["random"]["partial"] is True and s["random"]["rate"] is None
    assert s["random"]["interval_95"] is None and s["random"]["rate_of_judged"] == 0.5
    assert s["estimated_wrong_rejects_in_window"] is None
    gm = fas.gate_measure_for_topic({"topics": {"W": s}}, "W")
    assert gm["random_partial"] is True and gm["false_reject_rate"] is None
    # A full sample keeps its rate.
    full = gate.summarise(rows[:2], {"W": 1000})["W"]["random"]
    assert full["partial"] is False and full["rate"] == 0.5


def _period_db(pairs, missing_table=None):
    def handler(sql, params):
        if missing_table and missing_table in sql:
            raise RuntimeError(f'relation "{missing_table}" does not exist')
        return list(pairs) if "wiley_evidence_protocols" in sql else []
    return FakeDB(FakeConn(handler))


def test_cli_stops_on_a_period_label_no_bundle_or_protocol_uses():
    db = _period_db([("quarterly", "Q4 2026")])
    cli.check_period(db, "quarterly", "Q4 2026")
    with pytest.raises(cli.UnknownPeriod, match=r"'2026-Q4'.*\['Q4 2026'\]"):
        cli.check_period(db, "quarterly", "2026-Q4")
    # A site without one of the tables still reads the other.
    cli.check_period(_period_db([("quarterly", "Q4 2026")], "forecast_bundle_synthesis"),
                     "quarterly", "Q4 2026")
    calls = []

    async def fake_recover(db_, uri, wiley_topic, **kw):
        calls.append(uri)
        return {"status": "recovered"}

    with pytest.raises(cli.UnknownPeriod):
        run(cli.run_recover(db, [{"wiley_topic": "W", "uri": "u1"}], cadence="quarterly",
                            period_label="2026-Q4", decided_by="hand:o", reason="why", apply=True,
                            recover=fake_recover, log=lambda *a: None))
    assert calls == []                               # nothing written


def _pg_error(cls, msg):
    # Wrapped the way SQLAlchemy raises it, so _missing_table sees .orig.pgcode.
    from sqlalchemy.exc import ProgrammingError
    return ProgrammingError("SELECT", {}, cls(msg))


def test_cli_period_read_error_is_not_reported_as_an_unknown_label():
    import psycopg2.errors as pge

    def handler_for(cls):
        def handler(sql, params):
            raise _pg_error(cls, "permission denied for table x")
        return handler

    # Permission denied on both tables: the operator is told the read failed.
    db = FakeDB(FakeConn(handler_for(pge.InsufficientPrivilege)))
    with pytest.raises(cli.PeriodReadError, match="could not read periods.*permission denied"):
        cli.check_period(db, "quarterly", "Q4 2026")
    assert not isinstance(cli.PeriodReadError("x"), cli.UnknownPeriod)

    # A real missing-table error on one table still counts as "no table".
    def missing_one(sql, params):
        if "forecast_bundle_synthesis" in sql:
            raise _pg_error(pge.UndefinedTable, 'relation "forecast_bundle_synthesis" does not exist')
        return [("quarterly", "Q4 2026")]
    cli.check_period(FakeDB(FakeConn(missing_one)), "quarterly", "Q4 2026")

    # One table readable with the label, the other denied: the label is found.
    def denied_one(sql, params):
        if "forecast_bundle_synthesis" in sql:
            raise _pg_error(pge.InsufficientPrivilege, "permission denied")
        return [("quarterly", "Q4 2026")]
    cli.check_period(FakeDB(FakeConn(denied_one)), "quarterly", "Q4 2026")
    # ... but a label it lacks is a read error, since the denied table may hold it.
    with pytest.raises(cli.PeriodReadError):
        cli.check_period(FakeDB(FakeConn(denied_one)), "quarterly", "2026-Q4")


def test_latest_assessment_limits_reads_the_saved_sentences(monkeypatch):
    summary = {"judge_errors": 4, "pairs_attempted": 100, "judge_fallbacks": 3}
    summary["assessment_limits"] = fas.assessment_limits(summary)
    assert summary["assessment_limits"]
    seen = []

    def latest(db_, topic, run_id=None):
        seen.append((topic, run_id))
        return {"id": "a", "run_id": "r1", "summary": json.dumps(summary)}

    monkeypatch.setattr(fas, "_latest_live_row", latest)
    assert fas.latest_assessment_limits(object(), TOPIC, "r1") == summary["assessment_limits"]
    assert seen == [(TOPIC, "r1")]
    # A sampled row, or no row at all, recorded no limits: unknown (None),
    # which the controller states, not an empty list that reads as "none".
    monkeypatch.setattr(fas, "_latest_live_row", lambda db_, t, r=None: {"summary": {"full_window": False}})
    assert fas.latest_assessment_limits(object(), TOPIC) is None
    monkeypatch.setattr(fas, "_latest_live_row", lambda db_, t, r=None: {})
    assert fas.latest_assessment_limits(object(), TOPIC) is None
    # A full-window row with the key but nothing in it has no limits.
    monkeypatch.setattr(fas, "_latest_live_row", lambda db_, t, r=None: {"summary": {"assessment_limits": []}})
    assert fas.latest_assessment_limits(object(), TOPIC) == []


# ── F-assessment-gate review 2, 19 Oct: bounded scoring and provenance ────

_REAL_SCORE_MATRIX = reranker.score_matrix

def test_score_matrix_scores_only_the_pairs_asked_for(monkeypatch):
    ce = _FakeCE()
    _enable_ce(monkeypatch, ce)
    m = run(reranker.score_matrix(["alpha doc", "beta doc"], ["alpha", "beta", "gamma"],
                                  only=[[0, 2], []], chunk_pairs=10))
    assert sum(ce.calls) == 2                         # two pairs read, not six
    assert m[0][0] == pytest.approx(0.9) and m[0][1] is None and m[0][2] == pytest.approx(0.1)
    assert m[1] == [None, None, None]
    with pytest.raises(ValueError):
        run(reranker.score_matrix(["a"], ["a"], only=[[0], [0]]))


def _flat_probes():
    # Two scenarios: own text plus three conditions each.
    flat = []
    for s in (0, 1):
        flat.append((s, {"kind": "scenario"}))
        flat += [(s, {"kind": "challenge"}), (s, {"kind": "support"}), (s, {"kind": "support"})]
    return flat


def test_prefilter_keeps_every_article_and_gives_each_probe_its_closest_articles():
    flat = _flat_probes()
    # Article 0 is close to scenario 0, article 1 to scenario 1; article 2
    # has no embedding.
    sim = [[0.9, 0.8, 0.1, 0.7, 0.2, 0.2, 0.2, 0.2],
           [0.1, 0.1, 0.1, 0.1, 0.9, 0.3, 0.8, 0.6],
           None]
    only = fas.prefilter_pairs(sim, flat, scenarios_per_article=1, conditions_per_scenario=1,
                               articles_per_probe=1)
    assert only[0] >= {0, 1} and only[1] >= {4, 6}
    assert only[2] == set(range(8))                   # no embedding: every probe
    # Each probe's single closest article reads it, so no condition is left
    # without candidates for its top-K.
    for col in range(8):
        best = max((0, 1), key=lambda i: sim[i][col])
        assert col in only[best]
    assert all(only)                                  # no article dropped


def test_probe_similarity_reads_stored_embeddings_and_marks_missing_ones(monkeypatch):
    import app.vector_store_pgvector as vsp
    import app.database as appdb
    monkeypatch.setattr(vsp, "embed_query", lambda q: [1.0, 0.0] if "a" in q else [0.0, 1.0])

    def handler(sql, params):
        assert "embedding <=>" in sql and params["uris"] == ["u1", "u2"]
        assert params["vecs"] == ["[1.0,0.0]", "[0.0,1.0]"]
        return [("u1", 2, 0.25), ("u1", 1, 0.75)]       # u2 has no embedding

    monkeypatch.setattr(appdb, "get_database_instance", lambda: FakeDB(FakeConn(handler)))
    sim = run(fas._probe_similarity([{"uri": "u1"}, {"uri": "u2"}], ["a probe", "other"]))
    assert sim == [[0.75, 0.25], None]


def test_a_large_window_goes_through_the_prefilter_and_the_limits_say_so(monkeypatch):
    pool = _budget_pool(6)
    db, seen = _setup_run(monkeypatch, pool, _keyword_matrix)
    ce = _FakeCE()
    _enable_ce(monkeypatch, ce)
    # Put the real score_matrix back (the setup stubs it) so the sparse path runs.
    monkeypatch.setattr(reranker, "score_matrix", _REAL_SCORE_MATRIX)
    monkeypatch.setattr(fas, "FULL_SCORE_MAX_PAIRS", 5)
    monkeypatch.setattr(fas, "PREFILTER_SCENARIOS_PER_ARTICLE", 1)
    sims = {}

    async def fake_sim(pool_, queries):
        sims["n"] = (len(pool_), len(queries))
        return [[1.0 if j == 0 else 0.0 for j in range(len(queries))] for _ in pool_]

    monkeypatch.setattr(fas, "_probe_similarity", fake_sim)
    monkeypatch.setattr(fas, "PREFILTER_ARTICLES_PER_PROBE", 1)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    s = db.saved["summary"]
    n_probes = sims["n"][1]
    assert s["scoring"]["method"] == "embedding_prefilter"
    assert s["scoring"]["pairs_possible"] == 6 * n_probes
    assert s["pairs_scored"] == sum(ce.calls) < 6 * n_probes      # what the model read
    assert s["articles_scored"] == 6                               # no article dropped
    assert any("cross-encoder read" in line and "embedding prefilter" in line
               for line in s["assessment_limits"])


def test_a_failed_prefilter_stops_before_any_scoring(monkeypatch):
    db, seen = _setup_run(monkeypatch, _budget_pool(6), _keyword_matrix)
    monkeypatch.setattr(fas, "FULL_SCORE_MAX_PAIRS", 5)
    import app.vector_store_pgvector as vsp

    def down(q):
        raise RuntimeError("encoder down")

    monkeypatch.setattr(vsp, "embed_query", down)
    with pytest.raises(fas.PrefilterUnavailable):
        run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert "matrix" not in seen and not db.saved


def test_unscored_cells_claim_nothing_and_take_no_rank():
    scen = [{"title": "S"}]
    probes = [[{"kind": "scenario", "text": "s", "condition_id": None},
               {"kind": "challenge", "text": "c", "condition_id": "c1"}]]
    pool = [{"uri": f"a{i}"} for i in range(3)]
    matrix = [[None, None], [0.6, 0.05], [None, 0.01]]
    buckets, ambiguous, _ = fas.full_window_buckets(scen, pool, probes, matrix, top_k=1)
    got = {a["uri"]: s["selected_by"] for a, s in buckets[0]}
    # a1 by score; a2 is the only other scored article on the challenge
    # column, but a1 outranks it, so the top-1 rank claim goes to a1.
    assert got == {"a1": "score"}
    assert [a["uri"] for a, _ in ambiguous] == ["a0", "a2"]


def test_condition_top_k_is_fixed_whatever_the_window_size():
    assert fas.condition_top_k(106) == fas.condition_top_k(8957) == fas.CONDITION_TOP_K == 20


def test_the_limitation_names_every_topic_the_assessment_read(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(3), _keyword_matrix)
    protos = {"Federal R&D funding decline": {
        "source_topics": [{"topic": "AI and Machine Learning"}],
        "conditions": [{"intent": "challenge", "text": "Congress restores budgets"}]}}
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN, protocols=protos))
    s = db.saved["summary"]
    assert s["eval_topics"] == ["U.S. Federal R&D Pullback", "University Grants", "AI and Machine Learning"]
    assert s["limitation"].startswith(
        "The assessment reads approved articles filed under U.S. Federal R&D Pullback, University "
        "Grants (the topic's own source topics) and under AI and Machine Learning (sister topics "
        "named in the evidence protocols).")
    assert "reads only" not in " ".join(s["assessment_limits"])


def test_the_gate_measure_sentence_names_the_judge_and_claims_no_truth():
    gm = fas.gate_measure_for_topic(dict(GATE, model="bedrock-kimi-k2-5"), TOPIC,
                                    ("2026-09-21", "2026-10-19"))
    line = [x for x in fas.assessment_limits({"gate_measure": gm}) if "re-read" in x][0]
    assert line.startswith("bedrock-kimi-k2-5 re-read a random sample of 198 articles")
    assert "wrongly rejected" not in line and "not a checked count" in line


def test_a_scheduled_run_keeps_the_gate_measure_for_the_same_window(monkeypatch):
    calls, _ = _pair_setup(monkeypatch)
    gm = fas.gate_measure_for_topic(GATE, TOPIC, ("2026-09-21", "2026-10-19"))
    prev_summary = {"gate_measure": dict(gm, articles_recovered=4)}
    import app.database as appdb
    db = appdb.get_database_instance()
    prev = db.facade.get_latest_forecast_assessment_by_topic(TOPIC)
    prev["summary"] = json.dumps(prev_summary)
    run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4", protocols=FROZEN))
    carried = calls[0]["summary_extra"]["gate_measure"]
    assert carried["false_reject_rate"] == 0.0606 and carried["carried_from_assessment"] == "old"
    assert "articles_recovered" not in carried                    # refilled from the new row
    # A measurement of another window is dropped, not carried.
    calls.clear()
    moved = {"A": {"window": {"start": "2026-09-21", "as_of": "2026-10-26"}}}
    run(fas.assess_pair_for_wiley(TOPIC, cadence="quarterly", period_label="2026-Q4", protocols=moved))
    assert "gate_measure" not in (calls[0]["summary_extra"] or {})


def test_a_cleared_row_at_save_time_wins_over_the_start_of_run_read(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(3), _keyword_matrix)
    start_carry = fas.carry_over_from({"id": "old", "run_id": "run1",
                                       "summary": {"topic_briefing": "old prose"},
                                       "summary_locked_keys": ["topic_briefing"]})
    # The editor cleared the narrative and every lock during the run.
    monkeypatch.setattr(fas, "_latest_live_row", lambda db_, topic, run_id=None: {
        "id": "old", "run_id": "run1", "summary": {}, "summary_locked_keys": [],
        "scenario_verdicts": []})
    run(fas.assess_run("run1", mode="live", full_window=True, carry_over=start_carry, window=WIN))
    s = db.saved["summary"]
    assert "topic_briefing" not in s and db.saved["summary_locked_keys"] == []
    # A failed re-read still falls back to the start-of-run read.
    def boom(db_, topic, run_id=None):
        raise RuntimeError("db down")
    monkeypatch.setattr(fas, "_latest_live_row", boom)
    assert fas._fresh_carry_over(object(), TOPIC, start_carry, run_id="run1") is start_carry


def test_full_window_top_contradicting_articles_rank_by_judge_confidence():
    verdicts = [
        {"article_uri": "nasa", "verdict": "contradicts", "confidence": 0.9, "rerank_score": 0.12,
         "_article_title": "NASA administrator downplays proposed cuts"},
        {"article_uri": "w1", "verdict": "contradicts", "confidence": 0.6, "rerank_score": 0.7},
        {"article_uri": "w2", "verdict": "contradicts", "confidence": 0.6, "rerank_score": 0.75},
    ]
    kw = dict(scenario={"title": "S"}, s_idx=0, verdicts=verdicts, elapsed_days=28, deck_overlay={})
    fw = fas._aggregate_scenario(full_window=True, **kw)
    assert [a["article_uri"] for a in fw["top_articles"]["contradicts"]] == ["nasa", "w2"]
    sampled = fas._aggregate_scenario(**kw)
    assert "nasa" not in [a["article_uri"] for a in sampled["top_articles"]["contradicts"]]


def test_impossible_dates_are_not_cast():
    import re
    from datetime import date as _d, timedelta
    from app.services import wiley_evidence_window as ww
    rx = re.compile(ww.VALID_DATE_RE)
    d = _d(1999, 1, 1)
    while d.year < 2102:
        assert rx.match(d.isoformat()), d
        d += timedelta(days=1)
    for bad in ("2026-02-30", "2026-13-01", "2026-04-31", "2025-02-29", "2100-02-29", "0000-01-01"):
        assert not rx.match(bad), bad
    assert rx.match("2024-02-29T10:00:00Z") and rx.match("2000-02-29")
    assert ww.VALID_DATE_RE in ww.pub_date_sql("x").replace("{{", "{").replace("}}", "}")


def test_impossible_dates_do_not_abort_a_postgres_window_query():
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool
    from app.services import wiley_evidence_window as ww
    try:
        from app.config.settings import db_settings
        eng = create_engine(db_settings.get_sync_database_url(), poolclass=NullPool)
        conn = eng.connect()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no Postgres for this test: {exc}")
    try:
        rows = conn.execute(text(
            f"SELECT v, {ww.pub_date_sql('v')} FROM (VALUES ('2026-02-30T00:00'), ('2026-13-01'), "
            "('2024-02-29 10:00:00'), ('2026-10-19T08:00:00+00:00'), ('Mon, 19 Oct')) t(v)")).fetchall()
    finally:
        conn.close()
        eng.dispose()
    got = {r[0]: r[1] for r in rows}
    assert got["2026-02-30T00:00"] is None and got["2026-13-01"] is None
    assert str(got["2024-02-29 10:00:00"]) == "2024-02-29"
    assert str(got["2026-10-19T08:00:00+00:00"]) == "2026-10-19"


def test_a_recovery_over_an_existing_admission_keeps_who_why_and_the_state_before(monkeypatch):
    log = _patch_recovery(monkeypatch, created=False)
    prov = {"source": "wiley_gate_measure", "judge_model": "bedrock-kimi-k2-5"}
    out = run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                                  decided_by="gate-measure:bedrock-kimi-k2-5", reason="on topic",
                                  svc=FakeSvc(), provenance=prov))
    assert out["status"] == "recovered"
    block = log[-1][1]["recovery"]
    assert block["status"] == "recovered" and block["decided_by"] == "gate-measure:bedrock-kimi-k2-5"
    assert block["reason"] == "on topic" and block["provenance"] == prov
    assert block["previous"]["topic_alignment_score"] == 0.4          # the gate's own score
    assert block["previous"]["ingest_status"] == "filtered_relevance"
    assert block["admission_created"] is False and block["decided_at"]
    assert log[0][1]["retrieval"]["provenance"] == prov               # the insert carries it too


def test_already_approved_and_failed_recoveries_record_the_same_block(monkeypatch):
    log = _patch_recovery(monkeypatch, row=dict(ROW, ingest_status="approved"), created=False)
    run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                            decided_by="hand:o", reason="why", svc=FakeSvc()))
    block = log[-1][1]["recovery"]
    assert block["status"] == "already_approved" and block["decided_by"] == "hand:o"
    assert block["previous"]["ingest_status"] == "approved"
    log = _patch_recovery(monkeypatch, created=False)
    run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                            decided_by="hand:o", reason="why", svc=FakeSvc(analyzed=False)))
    block = log[-1][1]["recovery"]
    assert block["status"] == "analysis_failed" and block["reason"] == "why"


def _gate_csv(tmp_path, judge=True, summary=None):
    import csv as _csv
    p = tmp_path / "gate_measure.csv"
    with open(p, "w", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=gate.CSV_FIELDS)
        w.writeheader()
        row = {"wiley_topic": "Quantum Advantage", "article_topic": "AI and Machine Learning",
               "uri": "u1", "relevant": True, "reason": "on topic", "sample": "random",
               "path": "final_gate", "direction": "neither"}
        if judge:
            row.update(judge_model="bedrock-kimi-k2-5", judge_model_identity="kimi-k2.5",
                       judge_read=gate.JUDGE_READ)
        w.writerow(row)
    if summary is not None:
        (tmp_path / "gate_measure_summary.json").write_text(json.dumps(summary))
    return str(p)


def test_csv_recoveries_are_recorded_under_the_judge_with_what_it_read(tmp_path):
    rows = cli.load_recovery_rows(_gate_csv(tmp_path))
    calls = []

    async def fake_recover(db, uri, wiley_topic, **kw):
        calls.append(kw)
        return {"status": "recovered", "admission_id": 1, "steps": {}}

    rep = run(cli.run_recover(None, rows, cadence="quarterly", period_label="Q4 2026", decided_by=None,
                              reason="re-judged", apply=True, recover=fake_recover, log=lambda *a: None))
    assert rep["by_status"] == {"recovered": 1}
    kw = calls[0]
    assert kw["decided_by"] == "gate-measure:bedrock-kimi-k2-5"
    prov = kw["provenance"]
    assert prov["judge_model_identity"] == "kimi-k2.5" and prov["article_topic"] == "AI and Machine Learning"
    assert "900 characters" in prov["judge_read"] and prov["csv"].endswith("gate_measure.csv")
    assert prov["sample"] == "random" and prov["rejection_path"] == "final_gate"
    # A typed decider is refused for CSV rows.
    with pytest.raises(ValueError, match="not accepted with --from-csv"):
        run(cli.run_recover(None, rows, cadence="quarterly", period_label="Q4 2026",
                            decided_by="claude:gate-measure", reason="re-judged", apply=True,
                            recover=fake_recover, log=lambda *a: None))
    # A hand-picked article still needs one.
    with pytest.raises(ValueError, match="decided_by is required"):
        run(cli.run_recover(None, [{"wiley_topic": "W", "uri": "u"}], cadence="q", period_label="p",
                            decided_by=None, reason="why", apply=False, log=lambda *a: None))


def test_an_older_csv_takes_its_judge_from_the_summary_or_is_refused(tmp_path):
    path = _gate_csv(tmp_path, judge=False, summary={"model": "bedrock-kimi-k2-5", "model_identity": "k",
                                                     "dry_run": False})
    rows = cli.load_recovery_rows(path)
    assert rows[0]["decided_by"] == "gate-measure:bedrock-kimi-k2-5"
    assert rows[0]["provenance"]["judge_read"] == cli.DEFAULT_JUDGE_READ
    bare = tmp_path / "bare"
    bare.mkdir()
    with pytest.raises(cli.UnknownJudge):
        cli.load_recovery_rows(_gate_csv(bare, judge=False))
    dry = tmp_path / "dry"
    dry.mkdir()
    with pytest.raises(cli.UnknownJudge):              # a dry run judged nothing
        cli.load_recovery_rows(_gate_csv(dry, judge=False, summary={"model": None, "dry_run": True}))


class _FakeLock:
    held: dict = {}

    def __init__(self, topic):
        self.topic = topic

    def acquire(self):
        if _FakeLock.held.get(self.topic):
            return False
        _FakeLock.held[self.topic] = True
        return True

    def release(self, unlock=True, drop=False):
        _FakeLock.held.pop(self.topic, None)


def test_assess_holds_the_topic_lock_and_skips_a_busy_topic():
    _FakeLock.held = {"Busy topic": True}
    seen = []

    class _DB:
        class facade:
            @staticmethod
            def get_latest_forecast_assessment_by_topic(t):
                return {"topic": "Filed topic" if t == "Shown" else t}

    async def fake_assess(t, window, **kw):
        seen.append((t, dict(_FakeLock.held)))
        return {"live_id": "L"}

    rep = run(cli.run_assess(_DB(), ["Shown", "Busy topic"], window=None, cadence="quarterly",
                             period_label="Q4 2026", apply=True, assess=fake_assess,
                             log=lambda *a: None, lock_factory=_FakeLock))
    # Both names the monitor might lock were held during the run, then freed.
    assert seen == [("Shown", {"Busy topic": True, "Shown": True, "Filed topic": True})]
    assert _FakeLock.held == {"Busy topic": True}
    assert rep["topics"]["Shown"]["status"] == "done"
    assert rep["topics"]["Busy topic"]["status"] == "busy"


def test_assess_uses_the_monitor_lock_by_default(monkeypatch):
    import app.tasks.forecast_tracker_monitor as mon
    _FakeLock.held = {}
    monkeypatch.setattr(mon, "_TopicLock", _FakeLock)

    async def fake_assess(t, window, **kw):
        assert _FakeLock.held.get(t)
        return {}

    rep = run(cli.run_assess(None, ["T"], window=None, cadence="q", period_label="p", apply=True,
                             assess=fake_assess, log=lambda *a: None))
    assert rep["topics"]["T"]["status"] == "done" and _FakeLock.held == {}


# ── Review 3, group F-assessment-gate ─────────────────────────────────────

def test_judge_relevant_strings_parse_strictly_and_a_string_false_is_never_recovered(tmp_path):
    reply = json.dumps({"items": [{"id": 0, "relevant": "false"}, {"id": 1, "relevant": "no"},
                                  {"id": 2, "relevant": " TRUE "}, {"id": 3, "relevant": 1},
                                  {"id": 4, "relevant": False}]})
    got = gate.parse_judgments(reply, 5)
    assert [g["relevant"] for g in got] == [False, None, True, None, False]
    assert "relevant field unreadable: 'no'" in got[1]["judge_error"]
    assert "judge_error" not in got[0] and "judge_error" not in got[2]
    # Through the CSV the recover command reads: only the real true comes back.
    import csv as _csv
    p = tmp_path / "gate_measure.csv"
    with open(p, "w", newline="") as fh:
        w = _csv.DictWriter(fh, fieldnames=gate.CSV_FIELDS)
        w.writeheader()
        for i, g in enumerate(got):
            w.writerow({"wiley_topic": "W", "article_topic": "T", "uri": f"u{i}", "sample": "random",
                        "path": "final_gate", "relevant": g["relevant"], "judge_model": "bedrock-kimi-k2-5",
                        "judge_model_identity": "kimi-k2.5", "judge_read": gate.JUDGE_READ})
    assert [r["uri"] for r in cli.load_recovery_rows(str(p))] == ["u2"]


def _random_rows(n_true, n_false, n_failed):
    rows = [{"wiley_topic": "W", "sample": "random", "path": "quick_gate", "relevant": True}
            for _ in range(n_true)]
    rows += [{"wiley_topic": "W", "sample": "random", "path": "quick_gate", "relevant": False}
             for _ in range(n_false)]
    rows += [{"wiley_topic": "W", "sample": "random", "path": "quick_gate", "relevant": None,
              "judge_error": "no verdict in reply"} for _ in range(n_failed)]
    return rows


def test_a_few_judge_errors_keep_the_rate_and_the_limits_say_how_many_went_unjudged():
    s = gate.summarise(_random_rows(10, 88, 2), {"W": 1000})["W"]
    assert s["random"]["rate"] == round(10 / 98, 4) and s["random"]["judge_failed"] == 2
    gm = fas.gate_measure_for_topic({"topics": {"W": s}}, "W")
    out = fas.assessment_limits({"gate_measure": gm})
    assert any("re-read a random sample of 98 articles" in x for x in out)
    assert ("2 of the 100 sampled articles were never judged (judge errors), so that rate is "
            "measured on the 98 that were, not on the whole random sample.") in out


def test_many_judge_errors_withhold_the_rate_and_an_old_summary_does_not_crash_the_limits():
    s = gate.summarise(_random_rows(10, 80, 10), {"W": 1000})["W"]
    assert s["random"]["rate"] is None and s["random"]["withheld_reason"] == "judge_errors"
    assert s["estimated_wrong_rejects_in_window"] is None
    gm = fas.gate_measure_for_topic({"topics": {"W": s}}, "W")
    out = fas.assessment_limits({"gate_measure": gm})
    assert any("10 of the 100 sampled articles were never judged" in x and "not measured" in x
               for x in out)
    # A gate_measure saved before random_sample_size existed.
    old = dict(gm, random_sample_size=None)
    assert any("10 of the sampled articles were never judged" in x
               for x in fas.assessment_limits({"gate_measure": old}))


class _AdmissionStore:
    """The admission's retrieval column, with the jsonb ``||`` merge the
    real UPDATE does: a top-level key is replaced whole."""

    def __init__(self):
        self.retrieval = {}

    def update(self, db, admission_id, patch):
        self.retrieval = {**self.retrieval, **json.loads(json.dumps(patch, default=str))}

    def recovery(self, db, admission_id):
        return self.retrieval.get("recovery")


def test_a_recovery_rerun_keeps_the_gate_state_from_the_first_run(monkeypatch):
    store = _AdmissionStore()
    _patch_recovery(monkeypatch, created=False)
    monkeypatch.setattr(rec, "_update_admission", store.update)
    monkeypatch.setattr(rec, "_existing_recovery", store.recovery)
    run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                            decided_by="gate-measure:bedrock-kimi-k2-5", reason="on topic",
                            svc=FakeSvc()))
    first = store.retrieval["recovery"]
    assert first["previous"]["ingest_status"] == "filtered_relevance"
    # The re-run finds the row approved by the first run.
    _patch_recovery(monkeypatch, row=dict(ROW, ingest_status="approved", topic_alignment_score=0.9),
                    created=False)
    monkeypatch.setattr(rec, "_update_admission", store.update)
    monkeypatch.setattr(rec, "_existing_recovery", store.recovery)
    out = run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                                  decided_by="gate-measure:bedrock-kimi-k2-5", reason="on topic",
                                  svc=FakeSvc()))
    assert out["status"] == "already_approved"
    block = store.retrieval["recovery"]
    assert block["status"] == "already_approved"
    assert block["previous"]["ingest_status"] == "filtered_relevance"      # the gate's state
    assert block["previous"]["topic_alignment_score"] == 0.4
    assert block["state_at_rerun"]["ingest_status"] == "approved"
    assert [e["status"] for e in block["earlier_runs"]] == ["recovered"]
    assert "previous" not in block["earlier_runs"][0]


def test_an_unreadable_earlier_block_still_records_the_rerun(monkeypatch):
    store = _AdmissionStore()
    _patch_recovery(monkeypatch, row=dict(ROW, ingest_status="approved"), created=False)
    monkeypatch.setattr(rec, "_update_admission", store.update)

    def broken(db, i):
        raise RuntimeError("connection reset")

    monkeypatch.setattr(rec, "_existing_recovery", broken)
    run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                            decided_by="hand:o", reason="why", svc=FakeSvc()))
    assert store.retrieval["recovery"]["status"] == "already_approved"
    assert "connection reset" in store.retrieval["recovery"]["previous_merge"]


def test_enrichment_failed_rows_with_text_embed_title_and_summary():
    long_summary = "A long article summary " * 10
    rows = [
        ("u-text", "T1", long_summary, "X", "enrichment_failed",
         "Enrichment failed: analysis produced no result (usually no usable article text)"),
        ("u-nosum", "T2", long_summary, "X", "enrichment_failed",
         "Enrichment failed: the source returned no summary or body text, so the ..."),
        ("u-short", "T3", "short", "X", "enrichment_failed", "Enrichment failed: analysis ..."),
        ("u-rej", "T4", long_summary, "X", "filtered_relevance", "Below threshold"),
    ]
    seen = {}

    def encode(title, body):
        seen[title] = body
        return [0.0]

    done, failed = embed_script.embed_rows(rows, encode, workers=1)
    assert not failed and len(done) == 4
    assert seen["T1"].startswith("A long article summary")
    assert seen["T2"] == "" and seen["T3"] == ""
    assert seen["T4"].startswith("A long article summary")
    # The count the script prints uses the same rule.
    assert ":min_text" in embed_script.count_sql() and ":no_summary" in embed_script.count_sql()


def _scoped_pool():
    return [{"uri": "own", "title": "Item on budget", "summary": "", "topic": "U.S. Federal R&D Pullback",
             "publication_date": "2026-10-01", "has_embedding": True},
            {"uri": "sister", "title": "Model makers on budget", "summary": "", "topic": "AI and Machine Learning",
             "publication_date": "2026-10-01", "has_embedding": True}]


def test_a_sister_topic_article_is_judged_only_for_the_scenario_whose_protocol_named_it(monkeypatch):
    db, seen = _setup_run(monkeypatch, _scoped_pool(), lambda d, q: [0.9 for _ in q])
    only = {}

    async def matrix(documents, queries, **kw):
        only["only"] = kw.get("only")
        return [[0.9 if (kw.get("only") is None or c in kw["only"][i]) else None
                 for c in range(len(queries))] for i in range(len(documents))]

    monkeypatch.setattr(reranker, "score_matrix", matrix)
    judged = []
    real_jev = fas._classify_with_jev

    async def jev(*, forecast_iso, scenario, article):
        judged.append((article["uri"], scenario["title"]))
        return await real_jev(forecast_iso=forecast_iso, scenario=scenario, article=article)

    monkeypatch.setattr(fas, "_classify_with_jev", jev)
    protos = {"Federal R&D funding decline": {
        "source_topics": [{"topic": "AI and Machine Learning"}],
        "conditions": [{"intent": "challenge", "text": "Congress restores budgets"}]}}
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN, protocols=protos))
    titles = {t for _, t in judged}
    assert len(titles) == 2                                   # both scenarios were judged
    decline = next(t for t in titles if "decline" in t.lower())
    assert {t for u, t in judged if u == "own"} == titles
    assert {t for u, t in judged if u == "sister"} == {decline}
    assert only["only"] is not None and len(only["only"][1]) < len(only["only"][0])
    s = db.saved["summary"]
    assert s["articles_analysed_own_topics"] == 1 and s["articles_analysed_sister_topics"] == 1
    assert s["scenario_topic_scope"] == {"Federal R&D funding decline": ["AI and Machine Learning"]}
    assert s["scoring"]["pairs_outside_scenario_scope"] > 0
    assert any("1 are filed under the topic's own source topics and 1 under sister topics "
               "(AI and Machine Learning 1)" in x and "searched only for the scenarios" in x
               for x in s["assessment_limits"])
    # Private could not claim the sister article, so it is not "unclaimed" there.
    per = {r["scenario"]: r for r in s["per_scenario_judging"].values()}
    priv = per["Private open source innovation"]
    assert priv["articles_in_scope"] == 1 and priv["articles_not_claimed"] == 0
    assert not any("no scenario search claimed them" in x for x in s["assessment_limits"])


def test_the_limits_say_how_many_scored_articles_no_search_claimed(monkeypatch):
    pool = _budget_pool(3) + [{"uri": f"off{i}", "title": f"Unrelated {i}", "summary": "",
                               "publication_date": "2026-10-01", "has_embedding": True} for i in range(2)]
    db, _ = _setup_run(monkeypatch, pool, _keyword_matrix)
    monkeypatch.setattr(fas, "CONDITION_TOP_K", 0)          # no claims by rank
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    s = db.saved["summary"]
    assert s["articles_scored"] == 5 and s["articles_not_claimed"] == 2
    line = next(x for x in s["assessment_limits"] if "no scenario search claimed them" in x)
    assert line.startswith("2 of 5 articles were scored but no scenario search claimed them "
                           f"(score under {fas.FULL_WINDOW_MIN_SCORE} on every search")
    assert "Federal R&D funding decline 2" in line and "Private open source innovation 5" in line
    # Nothing unclaimed anywhere: no sentence.
    assert fas._unjudged_limits({"full_window": True, "articles_scored": 5, "articles_not_claimed": 0,
                                 "per_scenario_judging": {"0": {"scenario": "A",
                                                                "articles_not_claimed": 0}}}) == []
    # Every article claimed by some scenario, but one scenario missed two.
    got = fas._unjudged_limits({"full_window": True, "articles_scored": 5, "articles_not_claimed": 0,
                                "per_scenario_judging": {"0": {"scenario": "A",
                                                               "articles_not_claimed": 2}}})
    assert len(got) == 1 and got[0].startswith("0 of 5") and "A 2" in got[0]
