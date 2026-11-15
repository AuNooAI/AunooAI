"""The one-time re-ask of the vendor-route refusals
(scripts/market_admission_backfill.py --reask-vendor): a yes moves the article
into the market, a no updates the refusal, no answer changes nothing, and a
dry run writes nothing. The database is a stub that records the statements."""
import importlib.util
import io
import json
import pathlib

import pytest

from app.services import market_corpus as mc

TOPIC = "Market Monitoring SOC Automation"
_SPEC = importlib.util.spec_from_file_location(
    "market_admission_backfill",
    pathlib.Path(__file__).resolve().parents[1] / "scripts" / "market_admission_backfill.py")
backfill = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(backfill)


class _Result:
    def __init__(self, rows=(), rowcount=1): self._rows, self.rowcount = list(rows), rowcount
    def mappings(self): return self
    def all(self): return self._rows
    def fetchall(self): return self._rows


def _refusal(uri, title, route="vendor_name", topic="AI and Machine Learning"):
    return {"market_id": 2, "article_uri": uri, "score": 0.3, "threshold": 0.5,
            "engine": "jev_market_door", "model": "old", "entered_by": route,
            "asked_at": "2026-11-14 22:00:00", "uri": uri, "title": title, "summary": "", "topic": topic}


class _Conn:
    def __init__(self, refusals): self.refusals, self.writes, self.commits = refusals, [], 0
    def execute(self, stmt, params=None):
        sql = " ".join(str(stmt).split())
        if sql.startswith("SELECT rf.market_id"): return _Result(self.refusals)
        self.writes.append((sql, params)); return _Result()
    def commit(self): self.commits += 1
    def wrote(self, start): return [p for sql, p in self.writes if sql.startswith(start)]


class _Gate:
    def __init__(self, conn, market_id, topic): pass
    def about(self): return "the AI in the SOC market"
    def vendor(self, brand_id): return {"name": f"brand {brand_id}", "about": "sells an AI SOC platform"}


@pytest.fixture
def market(monkeypatch):
    monkeypatch.setattr(backfill.door, "Door", _Gate)
    monkeypatch.setattr(mc, "vendor_name_terms", lambda conn, m: [
        {"brand_id": 11, "vendor": "Sekoia", "terms": ["Sekoia"], "excludes": []}])
    monkeypatch.setattr(mc, "_domain_brands", lambda conn, m: {"rapid7.com": 22})


def _run(conn, answers, **kw):
    asked = []
    def asker(title, summary, about, vendor):
        asked.append((title, vendor["name"]))
        p = answers.get(title)
        return None if p is None else {"accepted": p >= 0.5, "score": p, "threshold": 0.5,
                                       "engine": "jev_market_door", "model": "new"}
    lines = []
    counts = backfill.reask_vendor(conn, 2, TOPIC, asker=asker, out=lines.append, **kw)
    return counts, asked, lines


def test_a_yes_moves_the_article_into_the_market(market):
    conn = _Conn([_refusal("u1", "Sekoia Obtains ENS Alta Certification", topic=TOPIC),
                  _refusal("https://www.rapid7.com/blog/scim", "SCIM on Command Platform", route="owned_domain")])
    backup = io.StringIO()
    counts, asked, _ = _run(conn, {"Sekoia Obtains ENS Alta Certification": 0.9,
                                   "SCIM on Command Platform": 0.8}, apply=True, backup=backup)
    assert counts["admitted"] == 2 and counts["still_refused"] == 0
    assert asked == [("Sekoia Obtains ENS Alta Certification", "brand 11"), ("SCIM on Command Platform", "brand 22")]
    by_name, by_page = conn.wrote("INSERT INTO bw_market_articles")
    # the row the scan writes for each route
    assert (by_name["method"], by_name["origin"], by_name["score"], by_name["tt"]) == ("vendor_name", "collected", mc.TITLE_WEIGHT, 1)
    assert (by_page["method"], by_page["origin"], by_page["score"]) == ("owned_domain", "corpus", mc.TITLE_WEIGHT)
    stamped = json.loads(conn.wrote("UPDATE bw_market_articles")[0]["v"])
    assert stamped["accepted"] and stamped["topic"] == TOPIC and stamped["entered_by"] == "vendor_name" and stamped["read_at"]
    assert [p["uri"] for p in conn.wrote("DELETE FROM bw_market_refusals")] == ["u1", "https://www.rapid7.com/blog/scim"]
    saved = [json.loads(line) for line in backup.getvalue().splitlines()]
    assert [r["_action"] for r in saved] == ["refusal_removed", "article_admitted"] * 2
    assert saved[0]["model"] == "old" and saved[0]["asked_at"]      # the whole old row


def test_a_no_updates_the_refusal_and_no_answer_changes_nothing(market):
    conn = _Conn([_refusal("u1", "Sekoia on the PlugX worm"), _refusal("u2", "Sekoia, the model is down")])
    backup = io.StringIO()
    counts, _, _ = _run(conn, {"Sekoia on the PlugX worm": 0.2}, apply=True, backup=backup)
    assert counts["still_refused"] == 1 and counts["unanswered"] == 1 and counts["admitted"] == 0
    (upd,) = conn.wrote("UPDATE bw_market_refusals")
    assert upd["u"] == "u1" and upd["s"] == 0.2 and upd["model"] == "new"
    assert not conn.wrote("INSERT INTO bw_market_articles") and not conn.wrote("DELETE")
    assert [json.loads(line)["_action"] for line in backup.getvalue().splitlines()] == ["refusal_updated"]


def test_a_refusal_whose_vendor_cannot_be_found_is_counted_and_skipped(market):
    conn = _Conn([_refusal("u1", "A story that names nobody we track")])
    counts, asked, _ = _run(conn, {}, apply=True, backup=io.StringIO())
    assert counts["no_vendor"] == 1 and asked == [] and conn.writes == []


def test_a_dry_run_asks_and_writes_nothing(market):
    conn = _Conn([_refusal("u1", "Sekoia Obtains ENS Alta Certification")])
    counts, asked, lines = _run(conn, {"Sekoia Obtains ENS Alta Certification": 0.9})
    assert counts["admitted"] == 1 and len(asked) == 1
    assert conn.writes == [] and conn.commits == 0
    assert any("Sekoia Obtains ENS Alta Certification" in line for line in lines)   # the title is printed


def test_undo_removes_what_was_admitted_and_puts_the_refusals_back(tmp_path):
    old = {k: v for k, v in _refusal("u1", "x").items() if k in backfill.REFUSAL_COLUMNS}
    path = tmp_path / "reask.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in [
        {"_table": "bw_market_refusals", "_action": "refusal_removed", **old},
        {"_table": "bw_market_articles", "_action": "article_admitted", "market_id": 2, "article_uri": "u1"},
        {"_table": "bw_market_refusals", "_action": "refusal_updated", **dict(old, article_uri="u2")},
    ]) + "\n")
    conn = _Conn([])
    done = backfill.undo_reask(conn, str(path), out=lambda _: None)
    assert done == {"removed": 1, "restored": 2}
    assert conn.wrote("DELETE FROM bw_market_articles") == [{"m": 2, "u": "u1"}]
    put_back = conn.wrote("INSERT INTO bw_market_refusals")
    assert [p["article_uri"] for p in put_back] == ["u1", "u2"] and put_back[0]["score"] == 0.3
    assert conn.commits == 1


def test_the_vendor_content_review_reads_only_what_the_market_holds():
    # A vendor page or wire release the door refused has no market row, and
    # the review must not write one (it wrote 491 back on 15 Nov 2026).
    from app.services import market_post_review as review

    seen = {}
    class _C:
        def execute(self, stmt, params=None):
            seen.setdefault("sql", " ".join(str(stmt).split()))
            return _Result([])
    review.candidates(_C(), 2, redo=True)
    assert "(a.bias_source = 'vendor:linkedin' OR ma.article_uri IS NOT NULL)" in seen["sql"]


def test_refused_articles_in_the_list_are_removed_with_a_backup():
    class _Row:
        def __init__(self, **kw): self._mapping = kw
    class _C(_Conn):
        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            if sql.startswith("SELECT ma.*"):
                return _Result([_Row(id=5, article_uri="u1", review_verdict="signal"),
                                _Row(id=6, article_uri="u2", review_verdict=None)])
            return super().execute(stmt, params)
    conn, backup = _C([]), io.StringIO()
    assert backfill.remove_refused_held(conn, 2, out=lambda _: None) == 2 and conn.writes == []   # dry run
    assert backfill.remove_refused_held(conn, 2, apply=True, backup=backup, out=lambda _: None) == 2
    assert conn.wrote("DELETE FROM bw_market_articles") == [{"i": [5, 6]}]
    assert [json.loads(line)["_action"] for line in backup.getvalue().splitlines()] == ["refused_removed"] * 2
