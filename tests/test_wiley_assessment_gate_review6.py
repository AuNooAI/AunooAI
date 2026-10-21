"""Review 6 (19 Oct 2026), group F-assessment-gate.

Covers: recoveries filed under the bundle topic name; the gate CSV's topic
name and missing overlays; the gate's original decision fields kept on
recovery; per-scenario judge failures; the judge-read limit; Stage D call
ceilings; limits read only for their own window; query-first cross-encoder
pairs; the lock gate no longer running on every gate pass.
"""
from __future__ import annotations

import json
import os
import uuid

import pytest

from app.retrieval import reranker
from app.services import forecast_assessment_service as fas
from app.services import wiley_article_recovery as rec
from app.services import wiley_evidence_gates as gates
from tests.test_wiley_assessment_window import (
    ROW, WIN, FakeSvc, _budget_pool, _enable_ce, _FakeCE, _keyword_matrix, _load_script,
    _patch_recovery, _setup_run, run,
)

gate = _load_script("wiley_gate_measure")

OPEN_SCIENCE = {"topic": "Open Science Transition Uncertainty", "display_name": "Open Science Transition",
                "deck_scenarios": {"hybrid": {"deck_scenario_name": "Hybrid Models Gain Traction",
                                              "primary_signal": "publishers mix models"}}}
PATENT = {"topic": "Patent Cliffs", "deck_scenarios": {}}


@pytest.fixture
def overlays(tmp_path, monkeypatch):
    for name, ov in (("open_science", OPEN_SCIENCE), ("patent", PATENT)):
        (tmp_path / f"{name}_deck_overlay.json").write_text(json.dumps(ov), encoding="utf-8")
    monkeypatch.setattr(fas, "DECK_OVERLAY_DIR", tmp_path)
    return tmp_path


# ── Recoveries are filed under the bundle's topic name ─────────────────────

def test_recovery_files_the_admission_under_the_bundle_topic(monkeypatch, overlays):
    log = _patch_recovery(monkeypatch)
    out = run(rec.recover_article(object(), ROW["uri"], "Open Science Transition Uncertainty",
                                  cadence="quarterly", period_label="Q4 2026", decided_by="hand:oliver",
                                  reason="on topic", svc=FakeSvc()))
    assert out["status"] == "recovered"
    ins = log[0][1]
    # Event extraction reads list_article_admissions(wiley_topic=<bundle name>).
    assert ins["wiley_topic"] == "Open Science Transition"
    assert ins["retrieval"]["requested_topic"] == "Open Science Transition Uncertainty"
    block = log[-1][1]["recovery"]
    assert block["wiley_topic"] == "Open Science Transition"
    assert block["requested_topic"] == "Open Science Transition Uncertainty"


def test_bundle_topic_name_keeps_names_without_a_display_name(overlays):
    assert rec.bundle_topic_name("Patent Cliffs") == "Patent Cliffs"
    assert rec.bundle_topic_name("Open Science Transition") == "Open Science Transition"
    assert rec.bundle_topic_name("No Overlay Topic") == "No Overlay Topic"


# ── The gate CSV carries the bundle name; missing overlays are an error ───

class _Facade:
    def get_forecast_topic_metadata(self, t):
        return {"source_topics": [t]}


def test_gate_measure_rows_use_the_bundle_name_and_keep_the_source(overlays, monkeypatch):
    monkeypatch.setattr(gate, "ROOT", "/")
    topics = gate._wiley_topics(_Facade(), {})
    by = {t["wiley_topic"]: t for t in topics}
    assert set(by) == {"Open Science Transition", "Patent Cliffs"}
    assert by["Open Science Transition"]["overlay_topic"] == "Open Science Transition Uncertainty"
    # Articles are still read under the source topic.
    assert by["Open Science Transition"]["source_topics"] == ["Open Science Transition Uncertainty"]


def test_gate_measure_names_protocol_topics_without_an_overlay(overlays, monkeypatch):
    monkeypatch.setattr(gate, "ROOT", "/")
    topics = gate._wiley_topics(_Facade(), {})
    protos = {"Quantum Advantage": {"S1": {}}, "Open Science Transition": {"S2": {}}}
    assert gate.missing_overlays(topics, protos) == ["Quantum Advantage"]
    # Requested by either name is fine; an unknown name is reported.
    assert gate.missing_overlays(topics, protos, ["Open Science Transition Uncertainty"]) == []
    assert gate.missing_overlays(topics, protos, ["Quantum Advantage", "Patent Cliffs"]) == ["Quantum Advantage"]


def test_gate_measure_lookup_finds_a_measurement_under_either_name(overlays):
    measure = {"window": {"start": "2026-09-21", "as_of": "2026-10-19"},
               "topics": {"Open Science Transition": {"random": {"rate": 0.02, "sampled": 10, "judged": 10}}}}
    for name in ("Open Science Transition", "Open Science Transition Uncertainty"):
        gm = fas.gate_measure_for_topic(measure, name, ("2026-09-21", "2026-10-19"))
        assert gm and gm["window_matches"] is True, name
    old = {"topics": {"Open Science Transition Uncertainty": {"random": {"rate": 0.1}}}}
    assert fas.gate_measure_for_topic(old, "Open Science Transition", None)


# ── Recovery keeps the gate's original decision fields ─────────────────────

def test_recovery_keeps_the_gate_decision_fields_in_previous(monkeypatch):
    row = dict(ROW, relevance_engine_scores={"ce": 0.4, "llm": 0.2}, relevance_policy_version="v3",
               relevance_decision_group_id=11, relevance_threshold_applied=0.5)
    log = _patch_recovery(monkeypatch, row=row)
    run(rec.recover_article(object(), ROW["uri"], "T", cadence="q", period_label="p",
                            decided_by="hand:oliver", reason="on topic", svc=FakeSvc()))
    prev = log[0][1]["retrieval"]["previous"]
    assert prev["relevance_engine_scores"] == {"ce": 0.4, "llm": 0.2}
    assert prev["relevance_policy_version"] == "v3"
    assert prev["relevance_decision_group_id"] == 11 and prev["relevance_threshold_applied"] == 0.5


def _test_engine():
    try:
        from dotenv import dotenv_values
        from sqlalchemy import create_engine
        from sqlalchemy.engine import URL
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        v = dotenv_values(os.path.join(root, ".env"))
        if not v.get("DB_NAME"):
            return None
        e = create_engine(URL.create("postgresql+psycopg2", username=v.get("DB_USER"),
                                     password=v.get("DB_PASSWORD"), host=v.get("DB_HOST") or "localhost",
                                     port=int(v.get("DB_PORT") or 5432), database=v["DB_NAME"]))
        e.connect().close()
        return e
    except Exception:
        return None


class _KeepOpen:
    """The real connection, with close() a no-op so the temp table lives."""

    def __init__(self, conn):
        self._c = conn

    def __getattr__(self, name):
        return getattr(self._c, name)

    def close(self):
        pass


def test_record_decision_merges_the_scores_on_postgres():
    """The real UPDATE, run against a session temp table named ``articles``
    (it shadows the real table in this session only)."""
    engine = _test_engine()
    if engine is None:
        pytest.skip("no PostgreSQL test database reachable")
    from sqlalchemy import text
    conn = engine.connect()
    try:
        conn.execute(text("""CREATE TEMP TABLE articles (uri text primary key,
            relevance_accepted_applied boolean, relevance_decision_engine varchar,
            relevance_engine_scores jsonb, relevance_policy_version varchar)"""))
        uris = [f"test://review6/{uuid.uuid4()}" for _ in range(2)]
        conn.execute(text("INSERT INTO articles VALUES (:a, false, 'ce', CAST(:s AS jsonb), 'v3'), "
                          "(:b, false, 'ce', 'null'::jsonb, 'v3')"),
                     {"a": uris[0], "b": uris[1], "s": json.dumps({"ce": 0.4})})
        conn.commit()

        class DB:
            def _temp_get_connection(self):
                return _KeepOpen(conn)

        for u in uris:
            assert rec._record_decision(DB(), u, "hand:oliver", "on topic", 0.12) is True
        got = {r[0]: r[1] for r in conn.execute(text(
            "SELECT uri, relevance_engine_scores FROM articles")).fetchall()}
        assert got[uris[0]]["ce"] == 0.4                       # the gate's score survives
        assert got[uris[0]]["recovery"]["decided_by"] == "hand:oliver"
        assert got[uris[1]] == {"recovery": {"decided_by": "hand:oliver", "reason": "on topic",
                                             "alignment_score": 0.12}}
    finally:
        conn.close()
        engine.dispose()


# ── Judge failures per scenario; what the judge read ───────────────────────

def _two_scenario_pool():
    return _budget_pool(38) + [{"uri": f"ind{i}", "title": f"industry deal {i}", "summary": "",
                                "publication_date": "2026-10-01", "has_embedding": True} for i in range(2)]


def _two_scenario_matrix(doc, queries):
    if "industry" in doc:
        return [0.8 if "industry" in q.lower() else 0.1 for q in queries]
    return _keyword_matrix(doc, queries)


def test_one_scenario_losing_its_judgments_stops_the_run(monkeypatch):
    db, _ = _setup_run(monkeypatch, _two_scenario_pool(), _two_scenario_matrix)
    good = {"verdict": "neutral_context", "evidence_type": "commentary", "confidence": 0.9,
            "best_alt_scenario_idx": None, "rationale": "fake"}

    async def jev(*, forecast_iso, scenario, article):
        if "private" in scenario["title"].lower():
            raise TimeoutError("judge timed out")
        return dict(good)

    monkeypatch.setattr(fas, "_classify_with_jev", jev)
    with pytest.raises(fas.JudgeFailures) as ei:
        run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    # 2 of 40 run-wide is within the 5% limit; the scenario lost all of its.
    assert "Private open source innovation: 2 of 2 failed" in str(ei.value)
    assert db.saved == {}


def test_scenario_failures_below_the_floor_are_disclosed_not_fatal():
    per = {0: {"pairs_attempted": 40, "judge_errors": 1}, 1: {"pairs_attempted": 3, "judge_errors": 1}}
    assert fas.scenario_judge_failures(per) == []
    assert fas.scenario_judge_failures({1: {"pairs_attempted": 4, "judge_errors": 2}}) == [(1, 2, 4)]
    s = {"full_window": True, "judge_errors": 2, "pairs_attempted": 43,
         "per_scenario_judging": {"0": {"scenario": "Decline", "pairs_attempted": 40, "judge_errors": 1},
                                  "1": {"scenario": "Private", "pairs_attempted": 3, "judge_errors": 1},
                                  "2": {"scenario": "Clean", "pairs_attempted": 5, "judge_errors": 0}}}
    out = fas.assessment_limits(s)
    assert "Decline: 1 of 40 article judgments failed and are not counted." in out
    assert "Private: 1 of 3 article judgments failed and are not counted." in out
    assert not any(x.startswith("Clean:") for x in out)
    assert fas.JUDGE_READ_LIMIT in out


def test_scenario_summary_says_how_many_of_its_judgments_failed():
    row = {"supports": 0, "contradicts": 0, "neutral": 0, "deck_info": {"deck_scenario_name": "Private"}}
    fas._describe_without_verdict(row, {"title": "raw private"}, {},
                                  {"pairs_attempted": 40, "judge_errors": 38})
    assert "0 supporting, 0 challenging" in row["summary_md"]
    assert "38 of 40 judgments for this scenario failed and are not counted." in row["summary_md"]
    clean = {"supports": 1, "contradicts": 0, "neutral": 0}
    fas._describe_without_verdict(clean, {"title": "x"}, {}, {"pairs_attempted": 5, "judge_errors": 0})
    assert "failed" not in clean["summary_md"]


def test_a_full_window_run_discloses_what_the_judge_read(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(5), _keyword_matrix)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert fas.JUDGE_READ_LIMIT in db.saved["summary"]["assessment_limits"]


# ── Stage D call ceilings ──────────────────────────────────────────────────

def test_too_many_claimed_pairs_are_refused_before_any_call(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(12), _keyword_matrix)
    monkeypatch.setattr(fas, "JUDGE_MAX_PAIRS", 10)
    calls = []

    async def jev(**kw):
        calls.append(1)
        return None

    monkeypatch.setattr(fas, "_classify_with_jev", jev)
    with pytest.raises(fas.JudgeBudgetExceeded):
        run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert calls == [] and db.saved == {}


def test_a_jev_outage_spends_at_most_the_fallback_budget(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(40), _keyword_matrix)
    monkeypatch.setattr(fas, "JUDGE_FALLBACK_FLOOR", 5)
    monkeypatch.setattr(fas, "JUDGE_MAX_FALLBACK_SHARE", 0.1)
    monkeypatch.setattr(fas, "STAGE_D_CONCURRENCY", 1)
    jev_calls, llm_calls = [], []

    async def jev(**kw):
        jev_calls.append(1)
        return None                                        # Jev down

    async def llm(**kw):
        llm_calls.append(1)
        return {"verdict": "neutral_context", "evidence_type": "commentary", "confidence": 0.9,
                "best_alt_scenario_idx": None, "rationale": "llm"}

    monkeypatch.setattr(fas, "_classify_with_jev", jev)
    monkeypatch.setattr(fas, "_classify_with_llm", llm)
    with pytest.raises(fas.JudgeFailures) as ei:
        run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert len(llm_calls) == 5                             # max(5, 10% of 40)
    # Once the run had failed, the remaining pairs called nothing at all.
    assert len(jev_calls) < 40
    assert "fallback budget" in str(ei.value) or "failure limit" in str(ei.value)
    assert db.saved == {}


def test_fallbacks_within_budget_still_finish_and_record_the_ceilings(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(10), _keyword_matrix)

    async def jev(*, forecast_iso, scenario, article):
        return None if article["uri"] == "a0" else {
            "verdict": "neutral_context", "evidence_type": "commentary", "confidence": 0.9,
            "best_alt_scenario_idx": None, "rationale": "fake"}

    async def llm(**kw):
        return {"verdict": "neutral_context", "evidence_type": "commentary", "confidence": 0.9,
                "best_alt_scenario_idx": None, "rationale": "llm"}

    monkeypatch.setattr(fas, "_classify_with_jev", jev)
    monkeypatch.setattr(fas, "_classify_with_llm", llm)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    s = db.saved["summary"]
    assert s["judge_fallbacks"] == 1 and s["judge_errors"] == 0
    assert s["judge_ceilings"] == {"max_pairs": fas.JUDGE_MAX_PAIRS, "llm_fallback_cap": 50}


# ── Limits are read only for their own window ──────────────────────────────

def _live_row(window):
    return {"summary": {"full_window": True, "live_window": window, "window": window,
                        "assessment_limits": ["limit one"]}}


def test_limits_from_another_window_are_unknown(monkeypatch):
    monkeypatch.setattr(fas, "_latest_live_row", lambda db, topic, run_id=None: _live_row(
        {"start": "2026-09-21", "as_of": "2026-10-19"}))
    assert fas.latest_assessment_limits(None, "T") == ["limit one"]          # no window: as before
    assert fas.latest_assessment_limits(None, "T", window=("2026-09-21", "2026-10-19")) == ["limit one"]
    from datetime import date
    assert fas.latest_assessment_limits(None, "T", window=(date(2026, 9, 21), date(2026, 10, 19))) == ["limit one"]
    # The weekly job moved as_of: the old row's limits are not this window's.
    assert fas.latest_assessment_limits(None, "T", window=("2026-09-21", "2026-10-26")) is None


def test_placebo_window_is_not_mistaken_for_the_live_one():
    s = {"live_window": {"start": "2026-09-21", "as_of": "2026-10-19"},
         "window": {"start": "2026-06-01", "as_of": "2026-10-19"}}
    assert fas.summary_window_matches(s, ("2026-09-21", "2026-10-19"))
    assert not fas.summary_window_matches(s, ("2026-06-01", "2026-10-19"))


# ── Cross-encoder pairs are query first ────────────────────────────────────

class _RecordingCE(_FakeCE):
    def __init__(self):
        super().__init__()
        self.pairs = []

    def predict(self, pairs, **kw):
        self.pairs.extend(pairs)
        return super().predict([(q, d) for q, d in pairs], **kw)


def test_score_matrix_sends_query_first_like_rerank(monkeypatch):
    ce = _RecordingCE()
    _enable_ce(monkeypatch, ce)
    m = run(reranker.score_matrix(["doc about alpha"], ["alpha", "beta"]))
    assert ce.pairs == [("alpha", "doc about alpha"), ("beta", "doc about alpha")]
    assert m[0][0] == pytest.approx(0.9)
    assert reranker.SCORE_MATRIX_PAIR_ORDER == "query_document"


def test_a_full_window_run_records_the_pair_order(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(3), _keyword_matrix)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert db.saved["summary"]["scoring"]["pair_order"] == "query_document"


# ── The lock gate no longer runs on every gate pass ────────────────────────

def test_gates_from_does_not_run_the_lock_comparison(monkeypatch):
    called = []
    monkeypatch.setattr(gates, "_lock_gate", lambda *a, **k: called.append(1) or ["stale"])
    monkeypatch.setattr(gates, "fingerprint_from", lambda *a, **k: called.append(2) or {"hash": "x"})
    synth = {"payload": {"coverage": {}}, "locked_keys": ["exec_summary"]}
    gates.gates_from(synth=synth, items=[], events_by_topic={}, protocols={}, require_protocols=False)
    assert called == []


# ── Round 2 (checker, 19 Oct 2026) ─────────────────────────────────────────

class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _PeriodConn:
    """Answers the two period-topic reads; a table missing raises."""

    def __init__(self, bundle=None, protocols=None):
        self.bundle, self.protocols, self.rollbacks = bundle, protocols, 0

    def execute(self, sql, params):
        q = str(sql)
        if "forecast_bundle_synthesis" in q:
            if self.bundle is None:
                raise RuntimeError('relation "forecast_bundle_synthesis" does not exist')
            return _Rows([(self.bundle,)])
        if self.protocols is None:
            raise RuntimeError('relation "wiley_evidence_protocols" does not exist')
        return _Rows([(t,) for t in self.protocols])

    def rollback(self):
        self.rollbacks += 1

    def close(self):
        pass


class _PeriodDB:
    def __init__(self, conn):
        self.conn = conn

    def _temp_get_connection(self):
        return self.conn


Q4_TOPICS = ["Attacks on Expertise & Peer Review", "Open Science Transition", "Patent Cliffs",
             "Quantum Advantage", "Scientific Publishing", "U.S. Federal R&D Pullback"]


def test_period_topics_read_the_bundle_list_and_the_protocols():
    # The bundle's topics column comes back as a list (jsonb) or as text.
    db = _PeriodDB(_PeriodConn(bundle=Q4_TOPICS, protocols=["Quantum Advantage"]))
    assert rec._bundle_topics(db, "quarterly", "Q4 2026") == Q4_TOPICS
    db = _PeriodDB(_PeriodConn(bundle=json.dumps(["Patent Cliffs"]), protocols=["Quantum Advantage"]))
    assert rec._bundle_topics(db, "quarterly", "Q4 2026") == ["Patent Cliffs", "Quantum Advantage"]
    # One table missing is fine; the other still answers.
    conn = _PeriodConn(bundle=None, protocols=["Quantum Advantage"])
    assert rec._bundle_topics(_PeriodDB(conn), "quarterly", "Q4 2026") == ["Quantum Advantage"]
    assert conn.rollbacks == 1
    with pytest.raises(rec.RecoveryError):
        rec._bundle_topics(_PeriodDB(_PeriodConn()), "quarterly", "Q4 2026")


def _stale_open_science(tmp_path, monkeypatch):
    # The 29 Jul overlay in this tree: no display_name.
    stale = dict(OPEN_SCIENCE)
    stale.pop("display_name")
    (tmp_path / "open_science_deck_overlay.json").write_text(json.dumps(stale), encoding="utf-8")
    monkeypatch.setattr(fas, "DECK_OVERLAY_DIR", tmp_path)


def test_recovery_refuses_a_name_the_period_does_not_list(monkeypatch, tmp_path):
    _stale_open_science(tmp_path, monkeypatch)
    log = _patch_recovery(monkeypatch)
    monkeypatch.setattr(rec, "_bundle_topics", lambda db, c, p: list(Q4_TOPICS))
    svc = FakeSvc()
    with pytest.raises(rec.RecoveryError) as ei:
        run(rec.recover_article(object(), ROW["uri"], "Open Science Transition Uncertainty",
                                cadence="quarterly", period_label="Q4 2026", decided_by="hand:oliver",
                                reason="on topic", svc=svc))
    assert "'Open Science Transition'" in str(ei.value)       # names the bundle's topics
    assert log == [] and svc.calls == []                         # nothing filed, nothing changed


def test_recovery_takes_the_bundle_name_when_passed_directly(monkeypatch, tmp_path):
    _stale_open_science(tmp_path, monkeypatch)
    log = _patch_recovery(monkeypatch)
    monkeypatch.setattr(rec, "_bundle_topics", lambda db, c, p: list(Q4_TOPICS))
    run(rec.recover_article(object(), ROW["uri"], "Open Science Transition", cadence="quarterly",
                            period_label="Q4 2026", decided_by="hand:oliver", reason="on topic",
                            svc=FakeSvc()))
    assert log[0][1]["wiley_topic"] == "Open Science Transition"


def test_recovery_with_no_bundle_or_protocols_for_the_period_is_refused(monkeypatch):
    _patch_recovery(monkeypatch)
    monkeypatch.setattr(rec, "_bundle_topics", lambda db, c, p: [])
    with pytest.raises(rec.RecoveryError, match="no bundle or protocols"):
        run(rec.recover_article(object(), ROW["uri"], "T", cadence="quarterly", period_label="Q9 2026",
                                decided_by="hand:oliver", reason="on topic", svc=FakeSvc()))


def test_overlay_names_resolve_from_any_working_directory(tmp_path, monkeypatch):
    # The real overlay dir is absolute, so a script run from /tmp still maps.
    assert fas.DECK_OVERLAY_DIR.is_absolute()
    monkeypatch.chdir(tmp_path)
    assert rec.bundle_topic_name("Scientific Publishers - General Monitoring") == "Scientific Publishing"


def test_gate_measure_catches_a_stale_overlay_against_the_bundle(tmp_path, monkeypatch):
    _stale_open_science(tmp_path, monkeypatch)
    (tmp_path / "patent_deck_overlay.json").write_text(json.dumps(PATENT), encoding="utf-8")
    topics = gate._wiley_topics(_Facade(), {})
    # Without the bundle list the stale overlay looks fine.
    assert gate.missing_overlays(topics, {}, None) == []
    bundle = ["Open Science Transition", "Patent Cliffs"]
    assert gate.missing_overlays(topics, {}, None, bundle) == ["Open Science Transition"]
    # Requested by its source name, it still maps outside the bundle.
    assert gate.missing_overlays(topics, {}, ["Open Science Transition Uncertainty"], bundle) == [
        "Open Science Transition Uncertainty"]
    assert gate.missing_overlays(topics, {}, ["Patent Cliffs"], bundle) == []


# ── Scenario-text probes claim their top ranks ─────────────────────────────

def test_a_scenario_without_conditions_still_gets_its_top_ranked_articles():
    # Query-first scores sit far under the 0.5 floor; rank still claims.
    scen = [{"title": "S0"}, {"title": "S1"}]
    probes = [[{"kind": "scenario", "text": "s0", "condition_id": None}],
              [{"kind": "scenario", "text": "s1", "condition_id": None}]]
    pool = [{"uri": f"a{i}"} for i in range(6)]
    matrix = [[0.30, 0.01], [0.20, 0.02], [0.01, 0.25], [0.01, 0.01], [0.02, 0.03], [0.6, 0.0]]
    buckets, ambiguous, by_kind = fas.full_window_buckets(scen, pool, probes, matrix,
                                                          min_score=0.5, scenario_top_k=2)
    got0 = {a["uri"]: s["selected_by"] for a, s in buckets[0]}
    got1 = {a["uri"]: s["selected_by"] for a, s in buckets[1]}
    assert got0 == {"a5": "score", "a0": "rank"}
    assert got1 == {"a2": "rank", "a4": "rank"}
    assert [a["uri"] for a, _ in ambiguous] == ["a1", "a3"]
    # Off, only the floor claims (the old behaviour).
    b, _, _ = fas.full_window_buckets(scen, pool, probes, matrix, min_score=0.5, scenario_top_k=0)
    assert [a["uri"] for a, _ in b[0]] == ["a5"] and b[1] == []


def test_a_full_window_run_records_the_scenario_rank_claims(monkeypatch):
    import zlib

    def low(doc, queries):
        # Every score far under the floor, varied so each scenario is the
        # closest one for some articles.
        return [0.001 * (zlib.crc32((doc + q).encode()) % 100) for q in queries]

    db, _ = _setup_run(monkeypatch, _budget_pool(30), low)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    s = db.saved["summary"]
    assert s["scenario_top_k"] == fas.default_scenario_top_k() == fas.CONDITION_TOP_K
    # Nothing reached the floor; each scenario's text still claimed its top
    # ranks, so a scenario never ends up with no candidates at all.
    assert s["selected_by"]["score"] == 0 and s["selected_by"]["rank"] > 0
    assert all(int(n) > 0 for n in s["claimed_by_scenario"].values())
    line = next(x for x in s["assessment_limits"] if "no scenario search claimed them" in x)
    assert f"each scenario's top {fas.CONDITION_TOP_K}" in line


def test_runs_scored_document_first_say_so_in_their_limits():
    old = {"full_window": True, "scoring": {"method": "all_pairs", "pairs_possible": 10}}
    new = {"full_window": True, "scoring": {"method": "all_pairs", "pair_order": "query_document"}}
    assert any("document-first" in x for x in fas.assessment_limits(old))
    assert not any("document-first" in x for x in fas.assessment_limits(new))


# ── A transient judge error is retried once ────────────────────────────────

def test_a_transient_judge_error_is_retried_and_the_run_finishes(monkeypatch):
    db, _ = _setup_run(monkeypatch, _two_scenario_pool(), _two_scenario_matrix)
    good = {"verdict": "neutral_context", "evidence_type": "commentary", "confidence": 0.9,
            "best_alt_scenario_idx": None, "rationale": "fake"}
    seen: dict = {}

    async def jev(*, forecast_iso, scenario, article):
        key = (article["uri"], scenario["title"])
        seen[key] = seen.get(key, 0) + 1
        if "private" in scenario["title"].lower() and seen[key] == 1:
            raise TimeoutError("judge timed out")         # first try only
        return dict(good)

    monkeypatch.setattr(fas, "_classify_with_jev", jev)
    run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    s = db.saved["summary"]
    assert s["judge_errors"] == 0 and s["judge_retried"] == 2 and s["judge_recovered_on_retry"] == 2
    assert s["pairs_attempted"] == s["pairs_judged"]           # each pair counted once
    assert s["judged_by"]["jev"] == s["pairs_attempted"]
    assert "2 article judgments failed once and were retried; 2 succeeded on the retry." in \
        s["assessment_limits"]
    priv = [r for r in s["per_scenario_judging"].values() if "Private" in r["scenario"]][0]
    assert priv["judge_retried"] == 2 and priv["judge_errors"] == 0


def test_many_failures_are_not_retried(monkeypatch):
    db, _ = _setup_run(monkeypatch, _budget_pool(10), _keyword_matrix)
    monkeypatch.setattr(fas, "JUDGE_FALLBACK_FLOOR", 1)
    calls = []

    async def jev(**kw):
        calls.append(1)
        raise TimeoutError("jev timed out")

    monkeypatch.setattr(fas, "_classify_with_jev", jev)
    with pytest.raises(fas.JudgeFailures):
        run(fas.assess_run("run1", mode="live", full_window=True, window=WIN))
    assert db.saved == {}
    first = len(calls)
    assert first <= 10                                         # no second round
