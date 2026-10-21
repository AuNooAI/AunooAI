"""Third round of the 19 Oct 2026 record-integrity fixes (group
B-extraction-records): what a fold on Jev's word may change, stage rows
before the window, the link judge's locked write, empty legacy
protections, the capture switch and the facade's import guard."""
import asyncio
import copy
import os
import subprocess
from types import SimpleNamespace

import pytest

import app.services.wiley_event_extraction as wee
import app.services.wiley_source_capture as wsc
from app.database_query_facade import DatabaseQueryFacade
from tests.test_wiley_record_integrity import (  # noqa: F401  (the guards are autouse fixtures)
    ASSESSMENT, C, P, T, FakeFacade, ev, grounded, new_event, no_real_db, no_real_jev, use_db)

PA = "Practical Advantage"


def run(coro):
    return asyncio.run(coro)


def _same(a, b):
    return 0.9  # Jev calls every pair one development


# ── State changes the deterministic check must catch ─────────────────────

def test_a_withdrawal_from_the_same_article_is_its_own_row_not_a_fold():
    on_track = ev(1, "IBM", "is on track for", "logical-qubit target", event_state="reported", source_urls=["u"])
    f = FakeFacade([on_track])
    res = f.upsert_extracted_event_ex(new_event("IBM", "withdrew", "logical-qubit target", event_state="withdrawn",
                                                source_urls=["u"]), same_event=_same)
    assert res["fate"] == "inserted_stage" and res["related_id"] == 1
    new_row = f.rows[res["id"]]
    assert new_row["action"] == "withdrew" and new_row["include_in_deck"] is True
    assert new_row["retrieval"]["development"]["why"] == "state withdrawn vs reported"
    # An empty state is how many articles word one report (1,171 of 1,496
    # wiley_pilot rows), so a stated state next to it joins on Jev's word,
    # as under the same key; a withdrawal next to it is still its own row.
    f2 = FakeFacade([ev(1, "IBM", "updated", "roadmap", event_state=None, source_urls=["u"])])
    assert f2.upsert_extracted_event_ex(new_event("IBM", "completed", "roadmap", source_urls=["u"]),
                                        same_event=_same)["fate"] == "joined_live"
    f2w = FakeFacade([ev(1, "IBM", "updated", "roadmap", event_state=None, source_urls=["u"])])
    assert f2w.upsert_extracted_event_ex(new_event("IBM", "withdrew", "roadmap", event_state="withdrawn",
                                                   source_urls=["u"]), same_event=_same)["fate"] == "inserted_stage"
    # "reported" next to no state says nothing new: Jev's word stands.
    f3 = FakeFacade([ev(1, "IBM", "said", "roadmap", event_state=None, source_urls=["u"])])
    assert f3.upsert_extracted_event_ex(new_event("IBM", "stated", "its roadmap", event_state="reported",
                                                  source_urls=["u"]), same_event=_same)["fate"] == "joined_live"


def test_a_historical_stage_row_stays_out_of_the_deck():
    live = ev(1, "NIST", "announced", "a grant programme", event_state="announced", source_urls=["u"])
    f = FakeFacade([live])
    hist = new_event("NIST", "cancelled", "a grant programme", "2026-06-01", event_state="historical",
                     include_in_deck=False, source_urls=["u"])
    res = f.upsert_extracted_event_ex(hist, same_event=_same)
    assert res["fate"] == "inserted_stage"
    row = f.rows[res["id"]]
    assert row["event_state"] == "historical" and row["include_in_deck"] is False
    # So the deck reader leaves it out.
    deck = f.list_extracted_events(topic=T, cadence=C, period_label=P, include_excluded=False)
    assert [r["id"] for r in deck] == [1]


# ── A fold changes nothing the folded report did not say ────────────────

def test_a_fold_keeps_the_rows_confidence_hold_and_sources():
    row = ev(1, "IBM", "unveiled", "Nighthawk processor", confidence=0.5, requires_review=True, source_urls=["u1"])
    f = FakeFacade([row])
    res = f.upsert_extracted_event_ex(new_event("IBM Research", "introduced", "the Nighthawk chip",
                                                confidence=0.95, requires_review=False, source_urls=["u1", "n1"]),
                                      same_event=_same)
    assert res == {"id": 1, "fate": "joined_live"}
    kept = f.rows[1]
    assert kept["confidence"] == 0.5 and kept["requires_review"] is True and kept["source_urls"] == ["u1"]
    (ab,) = kept["retrieval"]["absorbed"]
    assert ab["source_urls"] == ["u1", "n1"] and ab["confidence"] == 0.95
    assert wee.absorbed_urls(kept) == ["u1", "n1"]
    # A re-run reading only the folded article finds the row through absorbed:
    # no new row, and the record is not written twice.
    again = new_event("IBM Research", "introduced", "the Nighthawk chip", confidence=0.95,
                      requires_review=False, source_urls=["n1"])
    res2 = f.upsert_extracted_event_ex(again, same_event=_same)
    assert res2["id"] == 1 and len(f.rows) == 1
    assert f.rows[1]["source_urls"] == ["u1"] and f.rows[1]["confidence"] == 0.5


def test_the_url_lookup_sql_also_reads_absorbed_urls():
    calls = []

    class F(DatabaseQueryFacade):
        def __init__(self):
            pass

        def _fetchall_with_rollback(self, stmt, params=None, **kw):
            calls.append((" ".join(str(stmt).split()), params))
            return []
    F()._ee_rows_sharing_urls({"cadence": C, "period_label": P, "topic": T, "source_urls": ["n1"]})
    sql, params = calls[0]
    assert "source_urls ?| CAST(:urls AS text[])" in sql and "retrieval->'absorbed'" in sql
    assert params["urls"] == ["n1"]


# ── The link judge writes under a lock, onto the row as it is now ───────

def _link_jev(monkeypatch):
    monkeypatch.setattr(wee, "_jev_cached", lambda uc, state, q: {"answers": {
        "supports": {"probabilities": {"yes": 0.9 if state["scenario"]["name"] == PA else 0.05}},
        "challenges": {"probabilities": {"yes": 0.05}}}})


def test_link_judge_keeps_a_lock_and_passages_added_while_it_ran(monkeypatch):
    _link_jev(monkeypatch)
    row = ev(1, "IBM", "demonstrated", "useful advantage", source_urls=["u"],
             retrieval=grounded("IBM demonstrated useful advantage", "u"))
    f = FakeFacade([row], assessments={T: ASSESSMENT})
    real = f._ee_links_locked

    def concurrent_then_write(event_id, compute):
        # An analyst locks a Hype Correction link and an upsert merges an
        # absorbed report, after the judge read the row.
        r = f.rows[int(event_id)]
        r["scenario_relevance"] = r["scenario_relevance"] + [
            {"scenario": "Hype Correction", "direction": "counters", "locked": True, "decided_by": "hand: editor"}]
        r["retrieval"] = {**r["retrieval"], "absorbed": [{"actor": "IBM", "source_urls": ["n"]}]}
        return real(event_id, compute)
    f._ee_links_locked = concurrent_then_write

    async def judge(name, payload):
        return {"links": [{**{k: x[k] for k in ("event_id", "scenario", "direction")}, "keep": True,
                           "actual_direction": x["direction"], "rationale": "the passage states it"}
                          for x in payload["links"]]}
    st = run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=judge, protocols={}))
    assert st["rows_written"] == 1
    out = f.rows[1]
    locked = [x for x in out["scenario_relevance"] if x.get("locked")]
    assert [(x["scenario"], x["direction"]) for x in locked] == [("Hype Correction", "counters")]
    assert any(x["scenario"] == PA and x["direction"] == "confirms" and not x.get("rejected")
               for x in out["scenario_relevance"])
    ret = out["retrieval"]
    assert ret["absorbed"] == [{"actor": "IBM", "source_urls": ["n"]}] and ret["passages"]
    assert ret["link_screen"]["threshold"] == wee._LINK_MIN


def test_link_judge_leaves_a_row_whose_text_changed_while_it_ran(monkeypatch):
    _link_jev(monkeypatch)
    f = FakeFacade([ev(1, "IBM", "demonstrated", "useful advantage", source_urls=["u"])],
                   assessments={T: ASSESSMENT})
    real = f._ee_links_locked

    def edit_then_write(event_id, compute):
        f.rows[int(event_id)]["subject"] = "a processor milestone"
        return real(event_id, compute)
    f._ee_links_locked = edit_then_write

    async def judge(name, payload):
        return {"links": [{**{k: x[k] for k in ("event_id", "scenario", "direction")}, "keep": True,
                           "actual_direction": x["direction"], "rationale": "r"} for x in payload["links"]]}
    st = run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=judge, protocols={}))
    assert st["rows_written"] == 0 and st["rows_stale"] == 1 and f.rows[1]["scenario_relevance"] == []


def test_the_real_locked_link_write_sets_only_link_screen():
    executed = []

    class Conn:
        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            executed.append((sql, params))
            if sql.startswith("SELECT"):
                return SimpleNamespace(mappings=lambda: SimpleNamespace(first=lambda: dict(ev(
                    7, "IBM", "demonstrated", "x", retrieval={"passages": [1]}))))
            return SimpleNamespace(rowcount=1)

        def commit(self):
            executed.append(("COMMIT", None))

        def rollback(self):
            executed.append(("ROLLBACK", None))

        def close(self):
            pass

    class F(DatabaseQueryFacade):
        def __init__(self):
            import logging
            self.logger = logging.getLogger("t")

        def _get_connection(self):
            return Conn()
    seen = []
    assert F()._ee_links_locked(7, lambda row: seen.append(row) or {
        "scenario_relevance": [{"scenario": PA}], "text_hash": "h", "link_screen": {"at": "now"}}) is True
    assert "FOR UPDATE" in executed[0][0] and seen[0]["id"] == 7
    upd, params = executed[1]
    assert "jsonb_set(" in upd and "'{link_screen}'" in upd and "CAST(:ret" not in upd
    assert params["ls"] == '{"at": "now"}' and executed[-1][0] == "COMMIT"
    executed.clear()
    assert F()._ee_links_locked(7, lambda row: None) is False
    assert executed[-1][0] == "ROLLBACK" and not any(s.startswith("UPDATE") for s, _ in executed)


def _pilot(sql):
    """Read-only query on the wiley_pilot copy, or None when it is not reachable."""
    try:
        out = subprocess.run(["sudo", "-n", "-u", "postgres", "psql", "-d", "wiley_pilot", "-Atc", sql],
                             capture_output=True, text=True, timeout=30)
    except Exception:
        return None
    return out.stdout.strip() if out.returncode == 0 else None


def test_the_new_sql_plans_on_the_pilot_copy():
    """EXPLAIN plans a statement without running it, so this writes nothing."""
    if _pilot("SELECT 1") != "1":
        pytest.skip("wiley_pilot not reachable")
    ls = ("EXPLAIN UPDATE extracted_events SET scenario_relevance = CAST('[]' AS jsonb), text_hash = 'h', "
          "retrieval = jsonb_set(CASE WHEN jsonb_typeof(retrieval) = 'object' THEN retrieval ELSE '{}'::jsonb END, "
          "'{link_screen}', CAST('{\"at\": \"x\"}' AS jsonb)), updated_at = NOW() WHERE id = 1")
    assert _pilot(ls)
    absorbed = ("EXPLAIN SELECT * FROM extracted_events WHERE (source_urls ?| CAST(ARRAY['u'] AS text[]) "
                "OR EXISTS (SELECT 1 FROM jsonb_array_elements(CASE WHEN jsonb_typeof(retrieval->'absorbed') = 'array' "
                "THEN retrieval->'absorbed' ELSE '[]'::jsonb END) a "
                "WHERE jsonb_typeof(a->'source_urls') = 'array' AND (a->'source_urls') ?| CAST(ARRAY['u'] AS text[])))")
    assert _pilot(absorbed)


# ── Legacy protections: an empty value protects nothing ─────────────────

def test_empty_legacy_protections_protect_nothing():
    row = {"date_basis": None, "requires_review": False, "protected_fields": {
        "date_basis": {"provenance": "legacy_unknown", "value": None},
        "requires_review": {"provenance": "legacy_unknown", "value": False}}}
    assert wee.protected_fields(row) == {} and wee.protected_field_set(row) == set()
    kept = {"protected_fields": {"date_basis": {"provenance": "legacy_unknown", "value": "stated"},
                                 "requires_review": {"provenance": "legacy_unknown", "value": True}}}
    assert set(wee.protected_fields(kept)) == {"date_basis", "requires_review"}
    # The merge may now set a date basis on such a row, and clear a machine hold.
    held = ev(1, "A", "b", "c", requires_review=True, date_basis=None, protected_fields=row["protected_fields"])
    fields = wee.merge_event_fields(held, {**ev(2, "A", "b", "c"), "requires_review": False, "date_basis": "stated"})
    assert fields["date_basis"] == "stated" and fields["requires_review"] is False


def test_pilot_rows_with_empty_legacy_entries_read_as_unprotected():
    import json
    got = _pilot("SELECT protected_fields::text FROM extracted_events WHERE protected_fields->'date_basis'->'value' "
                 "= 'null'::jsonb AND protected_fields->'requires_review'->'value' = 'false'::jsonb LIMIT 1")
    if not got:
        pytest.skip("wiley_pilot not reachable or holds no such row")
    assert wee.protected_fields({"protected_fields": json.loads(got)}) == {}


# ── The capture switch: the env may only turn captures off ──────────────

@pytest.mark.parametrize("flag", ["0", "false", "No", "off"])
def test_any_off_word_turns_captures_off(monkeypatch, flag):
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: True)
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", flag)
    assert wee._capture_mode() is False


def test_the_env_cannot_force_captures_on_without_the_table(monkeypatch):
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: False)
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", "1")
    assert wee._capture_mode() is False
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: True)
    assert wee._capture_mode() is True


# ── The facade starts on a tree whose article_visibility lacks FAILED_STATES ──

def test_facade_imports_without_failed_states(tmp_path):
    import app.services.article_visibility as av
    import app.database_query_facade as dqf
    assert dqf.FAILED_STATES == av.FAILED_STATES  # the fallback matches the real list
    # An article_visibility.py like wileytest's, with no FAILED_STATES.
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = ("import sys, types, app.services.article_visibility as av\n"
            "m = types.ModuleType('app.services.article_visibility')\n"
            "m.readable_clause, m.story_clause = av.readable_clause, av.story_clause\n"
            "sys.modules['app.services.article_visibility'] = m\n"
            "import app.database_query_facade as f\n"
            "print(f.EXTRACTION_REJECT_STATES)\n")
    out = subprocess.run([os.path.join(root, ".venv", "bin", "python"), "-c", code], cwd=root,
                         capture_output=True, text=True, timeout=120,
                         env={**os.environ, "PYTHONPATH": root})
    assert out.returncode == 0, out.stderr[-2000:]
    assert "enrichment_failed" in out.stdout
