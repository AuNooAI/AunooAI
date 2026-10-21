"""Record integrity for the Wiley event pipeline (plan Steps 2.1-2.6, 4.4;
acceptance test 7), 17 Oct 2026.

No database and no model calls: a small in-memory facade stands in for
Postgres. It subclasses the real facade, so the real upsert orchestration
runs; only the SQL primitives are replaced. Jev and the agents are fakes.
"""
import asyncio
import copy
import json
import logging
import re
import sys
import types
from datetime import date
from types import SimpleNamespace

import pytest

import app.services.wiley_event_extraction as wee
from app.database_query_facade import DatabaseQueryFacade

C, P, T = "quarterly", "Q4 2026", "Quantum Advantage"
NOW = "2026-10-17T14:00:00+00:00"


@pytest.fixture(autouse=True)
def no_real_jev(monkeypatch):
    """Guard: a test that reaches the real Jev client fails instead of paying."""
    from app.services import typesafe_client

    def boom(*a, **k):
        raise AssertionError("real Jev call in a test")
    monkeypatch.setattr(typesafe_client, "system_one", boom)
    monkeypatch.setattr(typesafe_client, "is_configured", lambda: False)
    monkeypatch.setenv("WILEY_SKIP_PRECEDENCE", "1")


@pytest.fixture(autouse=True)
def no_real_db(monkeypatch):
    """Guard: no test reaches the live database. The default instance is an
    empty fake; use_db swaps in a test's own. The evidence-search module
    (another builder's) is replaced so latest_protocols reads nothing."""
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: SimpleNamespace(facade=FakeFacade()))
    fake_search = types.ModuleType("app.services.wiley_evidence_search")
    fake_search.latest_protocols = lambda c, p: {}
    monkeypatch.setitem(sys.modules, "app.services.wiley_evidence_search", fake_search)


WIN = {"start": "2026-09-21", "as_of": "2026-10-17"}


def ev(id, actor, action, subject, day="2026-10-01", **kw):
    row = {"id": id, "topic": T, "cadence": C, "period_label": P, "actor": actor,
           "actor_normalized": wee._normalize(actor), "action": action, "subject": subject,
           "subject_normalized": wee._normalize(subject), "event_date": day, "magnitude_value": None,
           "magnitude_unit": None, "source_urls": [], "confidence": 0.8, "requires_review": False,
           "include_in_deck": True, "scenario_relevance": [], "origin": "auto", "edited_by": None,
           "hand_fields": [], "merged_into": None, "date_basis": "stated", "event_state": "completed",
           "retrieval": None, "text_hash": None}
    row.update(kw)
    # ground_event stamps every passage with the row's text hash; an
    # unstamped passage matches no wording, so the fixture stamps it too.
    ret = row.get("retrieval")
    if isinstance(ret, dict) and ret.get("passages"):
        th = wee.event_text_hash(row)
        ret["passages"] = [{**p, "event_text_hash": th} if isinstance(p, dict) and "event_text_hash" not in p
                           else p for p in ret["passages"]]
    return row


def grounded(quote="the source text states the event", uri="u", **ret):
    """A retrieval grounded in one checked passage."""
    return {"grounding": "passage", "passages": [{"uri": uri, "capture_id": 1, "quote": quote, "start": 0,
                                                  "end": len(quote), "check": "supports"}], **ret}


def _split_top(s: str) -> list:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += ch
    out.append(cur)
    return [x.strip() for x in out if x.strip()]


class FakeFacade(DatabaseQueryFacade):
    """In-memory stand-in for the event tables and the bundle payload."""

    def __init__(self, rows=(), tombstones=(), payload=None, assessments=None, articles=(), admissions=(),
                 topics=(T,)):
        self.logger = logging.getLogger("fake-facade")
        self.session = SimpleNamespace(commit=lambda: None)
        self.rows = {int(r["id"]): copy.deepcopy(r) for r in rows}
        self.next_id = max(self.rows or [100]) + 1
        self.tombstones = [dict(t) for t in tombstones]
        self.payload = copy.deepcopy(payload or {})
        self.topics = list(topics)
        self.assessments = assessments or {}
        self.articles = [dict(a) for a in articles]
        self.admissions = [dict(a) for a in admissions]
        self.updates = []
        self.jev_store = {}

    @property
    def facade(self):
        # The stages take a db object and read db.facade; the fake is both.
        return self

    # ── event primitives ──
    def _key(self, r):
        return (r.get("cadence"), r.get("period_label"), r.get("topic"), r.get("actor_normalized"),
                r.get("action"), r.get("subject_normalized"), str(r.get("event_date") or "")[:10])

    def _ee_find_exact(self, event):
        k = self._key(event)
        hit = next((r for r in sorted(self.rows.values(), key=lambda r: r["id"]) if self._key(r) == k), None)
        return copy.deepcopy(hit) if hit else {}

    def _ee_rows_sharing_urls(self, event):
        urls = set(event.get("source_urls") or [])
        return [copy.deepcopy(r) for r in self.rows.values()
                if (r["cadence"], r["period_label"], r["topic"]) == (event["cadence"], event["period_label"], event["topic"])
                and urls & (set(r.get("source_urls") or []) | set(wee.absorbed_urls(r)))]

    def _ee_fated_rows(self, event):
        return [copy.deepcopy(r) for r in sorted(self.rows.values(), key=lambda r: r["id"])
                if (r["cadence"], r["period_label"], r["topic"]) == (event["cadence"], event["period_label"], event["topic"])
                and (r.get("include_in_deck") is False or r.get("merged_into"))]

    def list_deleted_events(self, *, cadence=None, period_label=None, topic=None):
        return [dict(t) for t in self.tombstones
                if t.get("cadence") == cadence and t.get("period_label") == period_label
                and (not topic or t.get("topic") == topic)]

    def get_extracted_event(self, event_id):
        r = self.rows.get(int(event_id))
        return copy.deepcopy(r) if r else {}

    def _ee_insert(self, event):
        if self._ee_find_exact(event):
            return None
        rid = self.next_id
        self.next_id += 1
        row = ev(rid, event["actor"], event["action"], event["subject"], event.get("event_date"))
        row.update({k: copy.deepcopy(v) for k, v in event.items() if k != "id"})
        row["id"] = rid
        self.rows[rid] = row
        return rid

    def _ee_update_merge(self, event_id, fields):
        self.rows[int(event_id)].update(copy.deepcopy(fields))

    def _ee_merge_locked(self, event_id, compute):
        # The real one reads FOR UPDATE inside a transaction; here the
        # current row stands in for that read.
        self.locked_reads = getattr(self, "locked_reads", 0) + 1
        self._ee_update_merge(event_id, compute(copy.deepcopy(self.rows[int(event_id)])))

    def _ee_links_locked(self, event_id, compute):
        # As the real one: compute from the row as it is now, then set the
        # links, text hash and only retrieval's link_screen key.
        rid = int(event_id)
        vals = compute(copy.deepcopy(self.rows[rid]))
        if vals is None:
            return False
        row = self.rows[rid]
        row["scenario_relevance"] = copy.deepcopy(vals["scenario_relevance"])
        row["text_hash"] = vals.get("text_hash")
        ret = row.get("retrieval")
        row["retrieval"] = {**(ret if isinstance(ret, dict) else {}), "link_screen": copy.deepcopy(vals["link_screen"])}
        self.updates.append((rid, "links"))
        return True

    def list_extracted_events(self, *, topic=None, cadence=None, period_label=None, include_excluded=True):
        out = [copy.deepcopy(r) for r in self.rows.values()
               if (not topic or r["topic"] == topic) and (not cadence or r["cadence"] == cadence)
               and (not period_label or r["period_label"] == period_label)
               and (include_excluded or r.get("include_in_deck"))]
        return sorted(out, key=lambda r: r["id"])

    def _execute_with_rollback(self, stmt, params=None, operation_name="query"):
        """Applies the UPDATE extracted_events statements the stages issue."""
        sql = " ".join(str(stmt).split())
        params = params or {}
        if sql.startswith("UPDATE extracted_events k SET protected_fields"):
            # The merge's protected-field carry: the other row's true review
            # hold and non-null date basis move to the survivor, provenance
            # merged_from:<id>, without overwriting an entry it already has.
            keep, other = self.rows[int(params["k"])], self.rows[int(params["o"])]
            kp = dict(keep.get("protected_fields") or {})
            for key, val in (other.get("protected_fields") or {}).items():
                if key in kp or not isinstance(val, dict):
                    continue
                ok = (key == "requires_review" and bool(val.get("value"))) or \
                    (key == "date_basis" and val.get("value") is not None)
                if ok:
                    kp[key] = {**val, "provenance": f"merged_from:{other['id']}"}
            keep["protected_fields"] = kp
            self.updates.append((int(params["k"]), sql))
            return
        m = re.match(r"UPDATE extracted_events SET (.*) WHERE id ?= ?:(\w+)$", sql)
        assert m, f"unexpected SQL in a test: {sql}"
        rid = int(params[m.group(2)])
        row = self.rows[rid]
        self.updates.append((rid, sql))
        for assign in _split_top(m.group(1)):
            col, expr = [x.strip() for x in assign.split("=", 1)]
            if expr == "NOW()":
                continue
            if expr in ("false", "true"):
                row[col] = expr == "true"
            elif mm := re.fullmatch(r"'([^']*)'", expr):
                row[col] = mm.group(1)
            elif re.fullmatch(r":\w+", expr):
                row[col] = params[expr[1:]]
            elif mm := re.fullmatch(r"CAST\(:(\w+) AS jsonb\)", expr):
                row[col] = json.loads(params[mm.group(1)])
            elif mm := re.fullmatch(r"CAST\(:(\w+) AS date\)", expr):
                row[col] = params[mm.group(1)]
            elif mm := re.fullmatch(r"jsonb_set\(COALESCE\(retrieval, '\{\}'::jsonb\), '\{(\w+)\}', CAST\(:(\w+) AS jsonb\), true\)", expr):
                ret = dict(row.get("retrieval") or {})
                ret[mm.group(1)] = json.loads(params[mm.group(2)])
                row[col] = ret
            elif mm := re.fullmatch(r"COALESCE\((\w+), :(\w+)\)", expr):
                row[col] = row.get(mm.group(1)) or params[mm.group(2)]
            elif expr.startswith("CASE WHEN COALESCE(edited_by"):
                note = params["e"]
                row[col] = note if not row.get("edited_by") else f"{row['edited_by']} | {note}"
            else:
                raise AssertionError(f"unhandled assignment {assign}")
        return None

    # ── payload ──
    def get_forecast_bundle_synthesis(self, cadence, period_label):
        return {"payload": copy.deepcopy(self.payload), "topics": [{"topic": t} for t in self.topics]}

    def update_bundle_payload_section(self, cadence, period_label, key, value, *, edited_by=None):
        self.payload[key] = copy.deepcopy(value)
        return True

    def set_bundle_payload_path(self, cadence, period_label, section, subkey, value):
        if not isinstance(self.payload.get(section), dict):
            self.payload[section] = {}
        self.payload[section][subkey] = copy.deepcopy(value)
        return True

    def merge_bundle_payload_section(self, cadence, period_label, section, entries):
        if not isinstance(self.payload.get(section), dict):
            self.payload[section] = {}
        self.payload[section].update(copy.deepcopy(entries))
        self.section_merges = getattr(self, "section_merges", 0) + 1
        return True

    def get_latest_forecast_assessment_by_topic(self, topic):
        return copy.deepcopy(self.assessments.get(topic) or {})

    # ── articles and admissions ──
    def list_window_articles(self, topics, start, as_of, *, min_alignment=0.3, content_chars=6000):
        from app.services.wiley_evidence_window import in_window
        return [dict(a) for a in self.articles if a["topic"] in topics and in_window(a["publication_date"], start, as_of)
                and a.get("ingest_status") not in ("filtered_relevance",)]

    def get_window_articles_by_uris(self, uris, *, content_chars=6000):
        return [dict(a) for a in self.articles if a["uri"] in set(uris)]

    def count_window_articles_skipped(self, topics, start, as_of, *, min_alignment=0.3):
        return {"not_analyzed": 0, "no_alignment_score": 0, "low_alignment": 0}

    def record_article_admission(self, cadence, period_label, wiley_topic, article_uri, *, admitted_by, reason=None,
                                 retrieval=None):
        if not any(a["article_uri"] == article_uri and a["wiley_topic"] == wiley_topic for a in self.admissions):
            self.admissions.append({"cadence": cadence, "period_label": period_label, "wiley_topic": wiley_topic,
                                    "article_uri": article_uri, "admitted_by": admitted_by, "retrieval": retrieval})
        return True

    def list_article_admissions(self, cadence, period_label, *, wiley_topic=None):
        return [dict(a) for a in self.admissions if a["cadence"] == cadence and a["period_label"] == period_label
                and (not wiley_topic or a["wiley_topic"] == wiley_topic)]

    def merge_duplicate_events(self, cadence, period_label, keep_id, other_id, *, links=None, urls=None, note,
                               entry_key, entry, retrieval=None, compute=None):
        # All or nothing, like the real single transaction.
        if keep_id not in self.rows or other_id not in self.rows:
            raise ValueError("a row is missing")
        if compute is not None:
            vals = compute(copy.deepcopy(self.rows[keep_id]), copy.deepcopy(self.rows[other_id]))
            links, urls, retrieval = vals["links"], vals["urls"], vals.get("retrieval")
        self.rows[keep_id].update(scenario_relevance=copy.deepcopy(links), source_urls=list(urls))
        if retrieval is not None:
            self.rows[keep_id]["retrieval"] = copy.deepcopy(retrieval)
        o = self.rows[other_id]
        o.update(include_in_deck=False, merged_into=keep_id,
                 edited_by=note if not o.get("edited_by") else f"{o['edited_by']} | {note}")
        self.set_bundle_payload_path(cadence, period_label, "duplicate_review", entry_key, entry)
        return True

    def reconcile_merge_group(self, cadence, period_label, keep_id, merge_ids, *, compute):
        # As the real one: compute from the rows as they are now, refuse a
        # wording that is another row's dedupe key, then write it all.
        ids = [int(keep_id)] + [int(m) for m in merge_ids]
        if any(i not in self.rows for i in ids):
            return {"ok": False, "reason": "missing"}
        if any(self.rows[i].get("merged_into") for i in ids):
            return {"ok": False, "reason": "merged"}
        vals = compute(copy.deepcopy(self.rows[int(keep_id)]), [copy.deepcopy(self.rows[m]) for m in ids[1:]])
        if not isinstance(vals, dict) or vals.get("abort"):
            return {"ok": False, "reason": (vals or {}).get("abort")}
        keep = self.rows[int(keep_id)]
        t = vals.get("text")
        if t:
            moved = {**keep, **{k: v for k, v in t.items() if k != "text_hash"},
                     "actor_normalized": wee._normalize(t["actor"]), "subject_normalized": wee._normalize(t["subject"])}
            if any(r["id"] != keep["id"] and self._key(r) == self._key(moved) for r in self.rows.values()):
                return {"ok": False, "reason": "key_conflict"}
        self.updates.append((int(keep_id), "reconcile_merge_group"))
        if t:
            keep.update({k: v for k, v in t.items()})
            keep.update(actor_normalized=wee._normalize(t["actor"]), subject_normalized=wee._normalize(t["subject"]))
        keep.update(source_urls=list(vals["urls"]), scenario_relevance=copy.deepcopy(vals["links"]),
                    confidence=vals.get("confidence"))
        if vals.get("retrieval") is not None:
            keep["retrieval"] = copy.deepcopy(vals["retrieval"])
        if vals.get("hold"):
            keep["requires_review"] = True
        for m in ids[1:]:
            o = self.rows[m]
            pf = (o.get("protected_fields") or {}).get("requires_review")
            kp = dict(keep.get("protected_fields") or {})
            if isinstance(pf, dict) and pf.get("value") and "requires_review" not in kp:
                kp["requires_review"] = {**pf, "provenance": f"merged_from:{m}"}
                keep["protected_fields"] = kp
            if o.get("requires_review") and ("requires_review" in (o.get("protected_fields") or {})
                                             or "requires_review" in (o.get("hand_fields") or [])
                                             or o.get("origin") == "manual"):
                keep["requires_review"] = True
            o.update(include_in_deck=False, merged_into=int(keep_id))
        return {"ok": True}

    def jev_cache_get(self, key):
        return self.jev_store.get(key)

    def jev_cache_put(self, key, question, result):
        self.jev_store[key] = result


def use_db(monkeypatch, facade):
    import app.database
    db = SimpleNamespace(facade=facade)
    monkeypatch.setattr(app.database, "get_database_instance", lambda: db)
    return db


def new_event(actor, action, subject, day="2026-10-01", **kw):
    r = ev(None, actor, action, subject, day, **kw)
    r.pop("id")
    return r


ASSESSMENT = {"id": "a1", "topic": T, "scenario_verdicts": [
    {"scenario_title": "Quantum Advantage Achieved", "verdict_label": "Watching",
     "top_articles": {"deck_info": {"deck_scenario_name": "Practical Advantage", "primary_signal": "useful advantage"}}},
    {"scenario_title": "Hype Correction", "verdict_label": "Watching",
     "top_articles": {"deck_info": {"deck_scenario_name": "Hype Correction"}}}],
    "summary": {"forecast_generated_at": "2026-09-21"}}


# ── Step 2.1: what counts as hand-set ─────────────────────────────────

def test_hand_set_definition():
    assert wee.is_hand_set({"origin": "manual"})
    assert wee.is_hand_set({"edited_by": "hand (fourteenth review)"})
    assert wee.is_hand_set({"edited_by": "Claude: duplicate of 12"})
    assert wee.is_hand_set({"hand_fields": ["subject"]})
    assert wee.is_hand_set({"hand_fields": json.dumps(["subject"])})
    assert not wee.is_hand_set({"edited_by": "window judge: occurred 2026-06-01"})
    assert not wee.is_hand_set({"origin": "auto", "hand_fields": []})
    assert wee.hand_field_set({"hand_fields": ["subject", "date_basis"]}) == {"subject", "date_basis"}
    assert "requires_review" in wee.hand_field_set({"origin": "manual"})


# ── Step 2.2: upsert ──────────────────────────────────────────────────

def test_upsert_key_includes_the_period_and_never_crosses_periods():
    src = open("alembic/versions/ev_003_evidence_integrity.py").read()
    assert re.search(r'"uq_extracted_events_dedupe", "extracted_events",\s*\[\s*"cadence", "period_label", "topic"', src)
    assert 'down_revision = "ev_002_date_basis"' in src
    assert "cadence IS NOT DISTINCT FROM :cadence" in DatabaseQueryFacade._EE_KEY_SQL
    assert "period_label IS NOT DISTINCT FROM :period_label" in DatabaseQueryFacade._EE_KEY_SQL
    assert "period_label IS NOT DISTINCT FROM :period_label" in DatabaseQueryFacade._EE_PERIOD_SQL
    q3 = ev(1, "IonQ", "announced", "a 64-qubit system", period_label="Q3 2026", source_urls=["u1"],
            include_in_deck=False)
    f = FakeFacade([q3])
    res = f.upsert_extracted_event_ex(new_event("IonQ", "announced", "a 64-qubit system", source_urls=["u1"]),
                                      same_event=lambda a, b: pytest.fail("other period consulted"))
    assert res["fate"] == "inserted" and res["id"] != 1
    assert f.rows[1] == q3  # the Q3 row is untouched
    assert f.rows[res["id"]]["period_label"] == P and f.rows[res["id"]]["include_in_deck"] is True


def test_upsert_never_clears_a_hand_requires_review_or_overwrites_hand_date_basis():
    hand = ev(1, "NIST", "finalised", "post-quantum standard", requires_review=True, date_basis="stated",
              edited_by="hand: date checked against the NIST release", source_urls=["u1"])
    auto = ev(2, "IBM", "announced", "Starling roadmap", requires_review=True, date_basis="stated", source_urls=["u2"])
    held = ev(3, "Google", "reported", "error rates", requires_review=True,
              retrieval={"source_check": {"verdict": "contradicts"}}, source_urls=["u3"])
    f = FakeFacade([hand, auto, held])
    for r in (hand, auto, held):
        new = new_event(r["actor"], r["action"], r["subject"], requires_review=False, date_basis="article",
                        source_urls=["u9"], confidence=0.95)
        f.upsert_extracted_event_ex(new, same_event=lambda a, b: 0.0)
    assert f.rows[1]["requires_review"] is True and f.rows[1]["date_basis"] == "stated"
    # A hand note covers the confidence too: it is not raised (19 Oct 2026).
    assert f.rows[1]["source_urls"] == ["u1", "u9"] and f.rows[1]["confidence"] == 0.8
    assert f.rows[2]["confidence"] == 0.95
    # An automated flag still clears on a confident re-extraction; a source-check hold does not.
    assert f.rows[2]["requires_review"] is False and f.rows[2]["date_basis"] == "article"
    assert f.rows[3]["requires_review"] is True
    # Text and notes never change on a merge.
    assert f.rows[1]["edited_by"].startswith("hand:") and f.rows[1]["subject"] == "post-quantum standard"


def test_upsert_routes_urls_to_the_final_survivor():
    s = ev(1, "Quantinuum", "demonstrated", "logical qubits", source_urls=["a"])
    m1 = ev(2, "Quantinuum", "showed", "logical qubits at scale", include_in_deck=False, merged_into=1, source_urls=["b"])
    m2 = ev(3, "Quantinuum Ltd", "reported", "logical qubit result", include_in_deck=False, merged_into=2, source_urls=["c"])
    f = FakeFacade([s, m1, m2])
    res = f.upsert_extracted_event_ex(new_event("Quantinuum Ltd", "reported", "logical qubit result", source_urls=["z"]),
                                      same_event=lambda a, b: 0.0)
    assert res == {"id": 1, "fate": "routed_to_survivor"}
    assert f.rows[1]["source_urls"] == ["a", "z"]
    assert f.rows[3]["source_urls"] == ["c"] and len(f.rows) == 3


def test_reextraction_of_excluded_merged_or_deleted_event_inherits_its_fate():
    excluded = ev(1, "D-Wave", "claimed", "quantum supremacy", include_in_deck=False, source_urls=["ux"],
                  edited_by="window judge: occurred 2025-03-01")
    survivor = ev(2, "IBM", "unveiled", "Nighthawk processor", source_urls=["um", "us"])
    merged = ev(3, "IBM", "launched", "Nighthawk chip", include_in_deck=False, merged_into=2, source_urls=["um"])
    tomb = {"id": 9, "cadence": C, "period_label": P, "topic": T, "event_id": 44, "actor": "Rigetti",
            "action": "raised", "subject": "funding", "event_date": "2026-10-02", "source_urls": ["ud"]}
    f = FakeFacade([excluded, survivor, merged], tombstones=[tomb])
    asked = []

    def same(a, b):
        asked.append((a["actor"], b.get("actor")))
        return 0.9

    # Different wording of each, from the same article.
    r1 = f.upsert_extracted_event_ex(new_event("D-Wave Quantum", "asserted", "supremacy claim", source_urls=["ux"]), same_event=same)
    r2 = f.upsert_extracted_event_ex(new_event("IBM Research", "introduced", "the Nighthawk processor", source_urls=["um"]), same_event=same)
    r3 = f.upsert_extracted_event_ex(new_event("Rigetti Computing", "closed", "a funding round", source_urls=["ud"]), same_event=same)
    # The deleted event in its own words: no Jev call is needed.
    n_before = len(asked)
    r4 = f.upsert_extracted_event_ex(new_event("Rigetti", "raised", "funding", "2026-10-02", source_urls=["other"]),
                                     same_event=same)
    assert r1 == {"id": 1, "fate": "joined_excluded"} and f.rows[1]["include_in_deck"] is False
    assert r2 == {"id": 2, "fate": "routed_to_survivor"}
    assert r3["id"] is None and r3["fate"] == "suppressed_deleted"
    assert r4["fate"] == "suppressed_deleted" and len(asked) == n_before
    assert len(f.rows) == 3  # nothing revived, nothing new
    # A different development from the same article is a new row.
    r5 = f.upsert_extracted_event_ex(new_event("IBM", "hired", "a new research head", source_urls=["um"]),
                                     same_event=lambda a, b: 0.1)
    assert r5["fate"] == "inserted"
    # Jev silent: the write stops rather than guessing.
    with pytest.raises(wee.JevUnavailable):
        f.upsert_extracted_event_ex(new_event("IBM", "showed", "Loon chip", source_urls=["us"]), same_event=lambda a, b: None)
    # An analyst's own manual row is never matched against a tombstone.
    r6 = f.upsert_extracted_event_ex(new_event("Rigetti", "raised", "funding", "2026-10-02", origin="manual"),
                                     same_event=same)
    assert r6["fate"] == "inserted"


def test_new_extractor_tags_on_an_existing_row_are_candidates_and_never_revive_a_rejection():
    row = ev(1, "IonQ", "announced", "roadmap", source_urls=["u"], scenario_relevance=[
        {"scenario": "Practical Advantage", "direction": "confirms", "rejected": True, "rejected_by": "hand: no"}])
    f = FakeFacade([row])
    new = new_event("IonQ", "announced", "roadmap", source_urls=["u"], scenario_relevance=[
        {"scenario": "Practical Advantage", "direction": "confirms", "candidate": True},
        {"scenario": "Hype Correction", "direction": "counters", "candidate": True}])
    f.upsert_extracted_event_ex(new, same_event=lambda a, b: 0.0)
    links = f.rows[1]["scenario_relevance"]
    assert [x for x in links if x.get("rejected")] == row["scenario_relevance"]
    assert [(x["scenario"], x.get("candidate")) for x in links if not x.get("rejected")] == [("Hype Correction", True)]


# ── Step 2.4: links ───────────────────────────────────────────────────

def test_extractor_tags_are_stored_as_candidates_not_evidence():
    batch = [{"uri": "u0", "publication_date": "2026-10-03T08:00:00Z"}]
    row, why = wee._event_row({"actor": "IBM", "action": "announced", "subject": "Starling", "source_index": 0,
                               "confidence": 0.9, "scenario_relevance": [
                                   {"scenario": "Practical Advantage", "direction": "confirms"},
                                   {"scenario": "Hype Correction", "direction": "neutral"}]},
                              batch, topic=T, cadence=C, period_label=P, assessment_id="a1", retrieval=None,
                              not_before=date(2026, 9, 21), as_of=date(2026, 10, 17), now=NOW)
    assert why is None
    assert row["scenario_relevance"] == [{"scenario": "Practical Advantage", "direction": "confirms",
                                          "candidate": True, "origin": "extractor", "proposed_at": NOW}]
    assert wee.events_for_scenario([row], "Practical Advantage") == ([], [])


def test_a_proposal_with_no_verdict_stays_a_candidate():
    decided = wee.links_to_decide([], [{"scenario": "S", "direction": "confirms", "p": 0.8, "origin": "jev"}])
    out, st = wee.resolve_links([], decided, {}, now=NOW, decided_by="link judge", text_hash="h1")
    assert out[0]["candidate"] is True and not wee._normalize_scenario_relevance(out)
    assert st["unresolved"] == 1 and st["kept"] == 0
    # A verdict with no keep/drop is no verdict.
    out2, _ = wee.resolve_links([], decided, {("s", "confirms"): {"rationale": "?"}}, now=NOW, decided_by="link judge")
    assert out2[0]["candidate"] is True


def test_a_reversed_direction_is_queued_as_a_new_candidate():
    old = [{"scenario": "Hype Correction", "direction": "confirms", "candidate": True, "origin": "extractor"}]
    decided = wee.links_to_decide(old, [], text_hash="h1")
    out, st = wee.resolve_links(old, decided, {("hype correction", "confirms"): {
        "keep": False, "actual_direction": "counters", "rationale": "revenue grew, against the claim"}},
        now=NOW, decided_by="link judge", text_hash="h1")
    rej = [x for x in out if x.get("rejected")]
    cand = [x for x in out if x.get("candidate")]
    assert len(rej) == 1 and rej[0]["direction"] == "confirms" and rej[0]["text_hash"] == "h1"
    assert cand == [{"scenario": "Hype Correction", "direction": "counters", "candidate": True, "origin": "reversal",
                     "reversed_from": "confirms", "proposed_at": NOW, "rationale": "revenue grew, against the claim"}]
    assert st["reversed"] == 1
    # The next run sends the reversal to the judge and not the rejection.
    nxt = wee.links_to_decide(out, [], text_hash="h1")
    assert [(x["direction"], x["origin"]) for x in nxt] == [("counters", "candidate")]
    assert "points this way" in wee._link_source(nxt[0])


def test_a_hand_rejection_is_permanent():
    old = [{"scenario": "S", "direction": "confirms", "rejected": True, "rejected_by": "hand: adjacent sector",
            "text_hash": "old"}]
    # Text changed, Jev re-proposes it, the extractor re-tags it: still not judged.
    assert wee.links_to_decide(old, [{"scenario": "S", "direction": "confirms", "p": 0.9}], text_hash="new") == []
    assert wee.add_link_candidates(old, [{"scenario": "S", "direction": "confirms"}]) == old
    out, _ = wee.resolve_links(old, [], {}, now=NOW, decided_by="link judge", text_hash="new")
    assert out == old
    assert wee.links_to_decide([{"scenario": "S", "direction": "counters", "rejected": True,
                                 "rejected_by": "analyst lock"}], [], text_hash="x") == []


def test_an_automated_rejection_is_rejudged_only_when_the_text_hash_changes():
    rej = {"scenario": "S", "direction": "counters", "rejected": True, "rejected_by": "link judge", "text_hash": "h1"}
    kept = {"scenario": "K", "direction": "confirms", "judged": True, "decided_by": "link judge", "text_hash": "h1"}
    prop = [{"scenario": "S", "direction": "counters", "p": 0.9}, {"scenario": "K", "direction": "confirms", "p": 0.9}]
    assert wee.links_to_decide([rej, kept], prop, text_hash="h1") == []
    todo = {(x["scenario"], x["origin"]) for x in wee.links_to_decide([rej, kept], [], text_hash="h2")}
    assert todo == {("S", "rejudge"), ("K", "previous")}
    # A rejection recorded before hashes existed counts as made on the current text.
    legacy = {k: v for k, v in rej.items() if k != "text_hash"}
    assert wee.links_to_decide([legacy], prop[:1], text_hash="h2") == []
    # No verdict on a re-judge: the rejection stands as it was.
    out, _ = wee.resolve_links([rej], wee.links_to_decide([rej], [], text_hash="h2"), {}, now=NOW,
                               decided_by="link judge", text_hash="h2")
    assert out == [rej]


def test_only_undecided_links_or_links_on_changed_text_reach_the_judge():
    first_pass = {"scenario": "A", "direction": "confirms", "decided_by": "first-pass judge"}
    hand = {"scenario": "B", "direction": "counters", "locked": True}
    assert [x["scenario"] for x in wee.links_to_decide([first_pass, hand], [], text_hash="h")] == ["A"]
    assert wee.links_to_decide([first_pass], [], text_hash="h", all_locked=True) == []


def _two_scenarios(n):
    return {"id": "a1", "topic": T, "scenario_verdicts": [
        {"scenario_title": f"S{i}", "verdict_label": "Watching", "top_articles": {"deck_info": {"deck_scenario_name": f"S{i}"}}}
        for i in range(n)]}


def test_link_judge_runs_in_batches_of_40_and_fails_on_a_missing_verdict():
    rows = [ev(i, f"Actor{i}", "did", f"thing {i}") for i in range(1, 4)]
    f = FakeFacade(rows, assessments={T: _two_scenarios(15)})
    sizes = []

    def jev(e, s):
        return {"confirms": 0.8, "counters": 0.1}

    def call_complete(drop_one):
        async def call(name, payload):
            assert name == "wiley_link_judge_agent"
            sizes.append(len(payload["links"]))
            links = [{**{k: x[k] for k in ("event_id", "scenario", "direction")}, "keep": True,
                      "actual_direction": x["direction"], "rationale": "bears on it"} for x in payload["links"]]
            return {"links": links[1:] if drop_one else links}
        return call

    with pytest.raises(wee.StageIncomplete):
        asyncio.run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=call_complete(True),
                                                    jev_link=jev, protocols={}))
    assert f.updates == []  # nothing written when a verdict is missing
    assert sizes[:2] == [40, 5] and max(sizes) <= 40
    sizes.clear()
    st = asyncio.run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=call_complete(False),
                                                     jev_link=jev, protocols={}))
    assert sizes == [40, 5] and st["links_kept"] == 45 and st["rows_written"] == 3
    x = f.rows[1]["scenario_relevance"][0]
    assert x["decided_by"] == "link judge" and x["text_hash"] == wee.event_text_hash(f.rows[1])
    # A second run judges nothing: every link is decided on unchanged text.
    sizes.clear()
    st2 = asyncio.run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=call_complete(False),
                                                      jev_link=jev, protocols={}))
    assert sizes == [] and st2["judged"] == 0 and st2["rows_written"] == 0


def test_jev_is_asked_both_directions_and_a_silent_jev_stops_the_stage(monkeypatch):
    seen = {}

    def fake_cached(use_case, state, questions):
        seen["q"] = set(questions)
        return {"answers": {"supports": {"probabilities": {"yes": 0.7}},
                            "challenges": {"probabilities": {"yes": 0.65}}}}
    monkeypatch.setattr(wee, "_jev_cached", fake_cached)
    assert wee._jev_link(ev(1, "A", "b", "c"), {"name": "S"}) == {"confirms": 0.7, "counters": 0.65}
    assert seen["q"] == {"supports", "challenges"}
    f = FakeFacade([ev(1, "A", "b", "c")], assessments={T: _two_scenarios(1)})
    sent = []

    async def call(name, payload):
        sent.extend(payload["links"])
        return {"links": [{**x, "keep": False, "actual_direction": "neither", "rationale": "no"} for x in payload["links"]]}
    asyncio.run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=call,
                                                jev_link=wee._jev_link, protocols={}))
    assert {x["direction"] for x in sent} == {"confirms", "counters"}
    with pytest.raises(wee.JevUnavailable):
        asyncio.run(wee.judge_event_links_for_topic(FakeFacade([ev(1, "A", "b", "c")], assessments={T: _two_scenarios(1)}),
                                                    T, cadence=C, period_label=P, call_agent=call,
                                                    jev_link=lambda e, s: None, protocols={}))


# ── Step 2.3: reconcile ───────────────────────────────────────────────

def _writer_and_judge(records, verdicts, calls):
    async def call(name, payload):
        calls.append((name, payload))
        if name == "wiley_event_reconciler_agent":
            return {"records": records}
        return {"verdicts": verdicts}
    return call


def test_reconcile_missing_judge_verdict_changes_nothing():
    rows = [ev(1, "Sanofi", "agreed", "antibody deal", source_urls=["a"]),
            ev(2, "Sanofi SA", "signed", "antibody alliance", source_urls=["b"])]
    f = FakeFacade(rows)
    calls = []
    rec = {"keep_id": 1, "merge_ids": [2], "actor": "Sanofi", "action": "expanded", "subject": "antibody alliance",
           "event_state": "agreed", "event_date": "2026-10-01"}
    st = asyncio.run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P,
                                                    call_agent=_writer_and_judge([rec], [], calls),
                                                    same_event=lambda a, b: 0.9))
    assert st["unjudged"] == 1 and st["records"] == 0
    assert f.updates == [] and f.rows[2]["merged_into"] is None
    assert [n for n, _ in calls] == ["wiley_event_reconciler_agent", "wiley_event_judge_agent", "wiley_event_judge_agent"]


def test_reconcile_never_rewrites_singletons_or_hand_text_and_keeps_the_reviewed_row():
    auto = ev(1, "Sanofi", "agreed", "antibody deal", source_urls=["a"],
              scenario_relevance=[{"scenario": "S", "direction": "counters", "rejected": True, "rejected_by": "link judge",
                                   "rejected_reason": "adjacent"},
                                  {"scenario": "T", "direction": "confirms", "candidate": True}])
    hand = ev(2, "Sanofi SA", "signed", "antibody alliance", source_urls=["b"], edited_by="hand: checked the filing")
    single = ev(3, "Pfizer", "lost", "patent case", "2026-10-05")
    f = FakeFacade([auto, hand, single])
    calls = []
    # The writer keeps the automated row and rewrites the wording.
    rec = {"keep_id": 1, "merge_ids": [2], "actor": "Sanofi", "action": "expanded", "subject": "a new alliance",
           "event_state": "agreed", "event_date": "2026-10-01"}
    st = asyncio.run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P, call_agent=_writer_and_judge([rec], [{"keep_id": 2, "ok": True}], calls),
        same_event=lambda a, b: 0.9 if {a["id"], b["id"]} == {1, 2} else 0.1))
    writer_payload = calls[0][1]
    assert [[r["id"] for r in g] for g in writer_payload["groups"]] == [[1, 2]]  # no singleton sent
    assert any(r.get("reviewed") for r in writer_payload["groups"][0] if r["id"] == 2)
    assert st["records"] == 1 and st["merged"] == 1
    assert f.rows[1]["merged_into"] == 2 and f.rows[1]["include_in_deck"] is False
    assert f.rows[2]["subject"] == "antibody alliance" and f.rows[2]["action"] == "signed"  # hand text kept
    assert f.rows[2]["source_urls"] == ["b", "a"]
    links = f.rows[2]["scenario_relevance"]
    assert any(x.get("rejected") and x["scenario"] == "S" and x["inherited_from"] == 1 for x in links)
    assert any(x.get("candidate") and x["scenario"] == "T" and x["inherited_from"] == 1 for x in links)
    assert f.rows[3] == single


def test_reconcile_stops_when_jev_cannot_answer():
    f = FakeFacade([ev(1, "IBM", "set", "a record"), ev(2, "IBM", "broke", "a record")])
    with pytest.raises(wee.JevUnavailable):
        asyncio.run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P,
                                                   call_agent=_writer_and_judge([], [], []), same_event=lambda a, b: None))
    assert f.updates == []


def test_inherit_links_keeps_locks_candidates_and_rejections():
    out = wee.inherit_links([], [(7, [{"scenario": "L", "direction": "counters", "locked": True, "rationale": "hand"},
                                      {"scenario": "C", "direction": "confirms", "candidate": True},
                                      {"scenario": "R", "direction": "confirms", "rejected": True,
                                       "rejected_by": "hand: no", "rejected_reason": "no"}])], NOW)
    by = {x["scenario"]: x for x in out}
    assert by["L"]["locked"] and not by["L"].get("candidate") and by["L"]["inherited_from"] == 7
    assert by["C"]["candidate"] and by["C"]["inherited_from"] == 7
    assert by["R"]["rejected"] and by["R"]["rejected_by"] == "hand: no"
    # A second lock on a scenario the survivor already locked waits as a candidate.
    out2 = wee.inherit_links([{"scenario": "L", "direction": "confirms", "locked": True}],
                             [(8, [{"scenario": "L", "direction": "counters", "locked": True}])], NOW)
    assert [x.get("candidate") for x in out2] == [None, True]


def test_distinct_companies_milestones_survive_reconcile_and_the_duplicate_decider(monkeypatch):
    ibm = ev(1, "IBM", "advanced to", "Stage C of DARPA Quantum Benchmarking Initiative", "2026-10-08", confidence=0.9)
    diraq = ev(2, "Diraq", "advanced to", "Stage C of DARPA Quantum Benchmarking Initiative", "2026-10-07")
    f = FakeFacade([ibm, diraq])
    use_db(monkeypatch, f)
    calls = []
    st = asyncio.run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P,
                                                    call_agent=_writer_and_judge([], [], calls),
                                                    same_event=lambda a, b: 0.12))
    assert calls == [] and st["merged"] == 0
    assert f.rows[1]["include_in_deck"] and f.rows[2]["include_in_deck"]
    assert [(p["a"], p["b"]) for p in wee.audit_duplicate_decisions(C, P)] == [(1, 2)]
    out = asyncio.run(wee.decide_duplicates_for_bundle(C, P, same_event=lambda a, b: 0.12))
    assert out == {"open": 1, "distinct": 1, "merged": 0, "kept_apart_unmerged": 0, "kept_apart_pairs": [],
                   "passes": 1}
    assert wee.audit_duplicate_decisions(C, P) == []
    (key, dec), = f.payload["duplicate_review"].items()
    assert key == wee.pair_content_key(ibm, diraq) and dec["decision"] == "distinct"
    assert dec["decided_by"] == "jev same-event check"
    assert f.rows[1]["include_in_deck"] and f.rows[2]["include_in_deck"]


def test_duplicate_decisions_never_overwrite_a_hand_decision_and_read_legacy_keys(monkeypatch):
    a, b = ev(1, "OpenAI", "reported", "influence networks"), ev(2, "OpenAI", "disclosed", "influence operations")
    f = FakeFacade([a, b], payload={"duplicate_review": {"1|2": {"decision": "same", "kept": 1, "other": 2,
                                                                 "decided_by": "hand (fourteenth review)"}}})
    use_db(monkeypatch, f)
    assert wee.audit_duplicate_decisions(C, P) == []  # the legacy id key still counts
    got = wee.record_duplicate_decision(C, P, 1, 2, "distinct", "Jev below the bar", "jev same-event check")
    assert got["decided_by"] == "hand (fourteenth review)"
    assert list(f.payload["duplicate_review"]) == ["1|2"] and f.rows[2]["merged_into"] is None


# ── Step 2.5: window judge ────────────────────────────────────────────

def test_window_judge_appends_notes_and_leaves_hand_rows_alone(monkeypatch):
    hand = ev(1, "NIH", "cut", "grants", edited_by="hand: kept as reported", source_urls=["u1"])
    auto = ev(2, "NSF", "cancelled", "contracts", edited_by="extractor note", source_urls=["u2"],
              retrieval=grounded("NSF cancelled the contracts in February 2025, the report said.", "u2"))
    f = FakeFacade([hand, auto], assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {})
    import app.services.wiley_bundle_supervisor as sup

    async def call(name, payload):
        return {"events": [{"id": e["id"], "membership": "historical", "occurrence_date": "2025-02",
                            "reason": "February 2025 cancellations"} for e in payload["events"]]}
    monkeypatch.setattr(sup, "_call_agent", call)
    out = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    assert out["skipped_hand_edited"] == 1 and out["applied"] == 1
    assert f.rows[1] == hand
    assert f.rows[2]["edited_by"].startswith("extractor note | window judge: occurred 2025-02-01")
    assert f.rows[2]["include_in_deck"] is False


def test_precedence_counts_every_event_and_records_n_of_m(monkeypatch):
    f = FakeFacade([ev(1, "A", "b", "c"), ev(2, "D", "e", "f"), ev(3, "G", "h", "i", edited_by="hand: x")],
                   assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    fake_bd = types.ModuleType("app.services.brightdata_web")
    fake_bd.configured = lambda: False
    monkeypatch.setitem(sys.modules, "app.services.brightdata_web", fake_bd)
    import app.services as services_pkg
    monkeypatch.setattr(services_pkg, "brightdata_web", fake_bd, raising=False)
    out = asyncio.run(wee.judge_event_precedence_for_bundle(C, P, topics=[T]))
    # The default budget is a finite 60 searches, not every eligible event.
    assert out["eligible"] == 2 and out["budget"] == 60 and out["skipped_hand_edited"] == 1
    assert out["not_checked_budget"] == 0
    assert out["checked_of"] == "0 of 2" and f.payload["precedence_review"]["checked_of"] == "0 of 2"


# ── Step 4.4: extraction reads everything ─────────────────────────────

def _articles(n, topic="Quantum Computing", day="2026-10-02", **kw):
    return [{"uri": f"u{i}", "title": f"t{i}", "summary": "s", "content": "full text", "publication_date": day,
             "news_source": "x", "topic": topic, "ingest_status": "approved", **kw} for i in range(n)]


def test_extraction_reads_every_article_with_no_cap():
    f = FakeFacade()
    seen = []

    async def call(batch):
        seen.extend(a["uri"] for a in batch)
        return {"events": []}
    res = asyncio.run(wee.extract_events_for_articles(f, T, ASSESSMENT, _articles(250), cadence=C, period_label=P,
                                                      not_before=date(2026, 9, 21), as_of=date(2026, 10, 17),
                                                      call=call, same_event=lambda a, b: 0.0))
    assert res["articles_read"] == 250 and len(seen) == 250 and len(set(seen)) == 250
    assert len(res["batches"]) == 32 and all(b["status"] == "ok" for b in res["batches"])
    # The prompt input carries the claims and the full text.
    payload = wee._extractor_payload(T, wee._scenario_briefs(ASSESSMENT, {}), _articles(1))
    assert payload["articles"][0]["text"] == "full text" and payload["scenario_claims"][0]["name"] == "Practical Advantage"


def test_a_failed_batch_is_split_and_retried_and_its_status_recorded():
    f = FakeFacade()
    arts = _articles(8)

    async def call(batch):
        if any(a["uri"] == "u5" for a in batch):
            return {}  # what _call_agent returns on a truncated or failed reply
        if len(batch) > 2:
            return {}
        return {"events": [{"actor": f"A{batch[0]['uri']}", "action": "did", "subject": "x", "source_index": 0,
                            "confidence": 0.9}]}
    res = asyncio.run(wee.extract_events_for_articles(f, T, ASSESSMENT, arts, cadence=C, period_label=P,
                                                      not_before=date(2026, 9, 21), as_of=date(2026, 10, 17),
                                                      call=call, same_event=lambda a, b: 0.0))
    (b,) = res["batches"]
    assert b["status"] == "failed" and b["failed_uris"] == ["u5"] and b["error"]
    # [u0,u1], [u2,u3], [u4] and [u6,u7] come back; u5 fails twice on its own.
    assert res["articles_read"] == 7 and res["events_persisted"] == 4

    async def call_ok_when_small(batch):
        return {"events": []} if len(batch) <= 2 else {}
    res2 = asyncio.run(wee.extract_events_for_articles(f, T, ASSESSMENT, arts, cadence=C, period_label=P,
                                                       not_before=date(2026, 9, 21), as_of=date(2026, 10, 17),
                                                       call=call_ok_when_small, same_event=lambda a, b: 0.0))
    assert res2["batches"][0]["status"] == "split_ok" and res2["articles_read"] == 8


def test_date_fallback_reads_publication_date():
    batch = [{"uri": "u0", "publication_date": "2026-10-03 09:15:00"}]
    kw = dict(topic=T, cadence=C, period_label=P, assessment_id="a1", retrieval=None,
              not_before=date(2026, 9, 21), as_of=date(2026, 10, 17), now=NOW)
    base = {"actor": "IBM", "action": "announced", "subject": "x", "source_index": 0, "confidence": 0.9}
    row, _ = wee._event_row(dict(base), batch, **kw)
    assert row["event_date"] == "2026-10-03" and row["date_basis"] == "article" and not row["requires_review"]
    row, _ = wee._event_row({**base, "event_date": "2027-04-01", "date_basis": "stated"}, batch, **kw)
    assert row["event_date"] == "2026-10-03" and row["date_basis"] == "article"
    row, _ = wee._event_row({**base, "event_date": "2026-09-30", "date_basis": "stated"}, batch, **kw)
    assert row["event_date"] == "2026-09-30" and row["date_basis"] == "stated"
    # Dated before the window: kept as a historical row, out of the deck.
    row, why = wee._event_row({**base, "event_date": "2026-06-01", "event_state": "completed"}, batch, **kw)
    assert why is None and row["event_state"] == "historical" and row["include_in_deck"] is False
    assert row["retrieval"]["window"]["before_window"] is True and row.pop("_before_window") is True
    assert row["retrieval"]["window"]["stated_state"] == "completed"


def test_explicit_article_list_records_admissions_and_retrieval():
    f = FakeFacade()
    hit = _articles(1, topic="University Grants", ingest_status="filtered_relevance")[0]
    retrieval = {"kind": "directed_search", "intent": "challenge", "query": "NSF grant restored",
                 "admitted_by": "directed search"}

    async def call(batch):
        return {"events": [{"actor": "NSF", "action": "restored", "subject": "grants", "source_index": 0,
                            "confidence": 0.9}]}
    res = asyncio.run(wee.extract_events_for_articles(f, T, ASSESSMENT, [hit], cadence=C, period_label=P,
                                                      retrieval=retrieval, not_before=date(2026, 9, 21),
                                                      as_of=date(2026, 10, 17), call=call, same_event=lambda a, b: 0.0))
    assert res["events_persisted"] == 1
    (row,) = f.rows.values()
    assert row["topic"] == T and row["retrieval"] == retrieval and row["source_urls"] == ["u0"]
    assert f.admissions == [{"cadence": C, "period_label": P, "wiley_topic": T, "article_uri": "u0",
                             "admitted_by": "directed search", "retrieval": retrieval}]


def test_run_event_extraction_reads_window_and_admissions_writes_coverage(monkeypatch):
    arts = (_articles(3) + _articles(1, day="2026-08-01")
            + [{**_articles(1)[0], "uri": "rej", "ingest_status": "filtered_relevance"},
               {**_articles(1)[0], "uri": "adm", "ingest_status": "filtered_relevance"}])
    payload = {"window": {"start": "2026-09-21", "as_of": "2026-10-17"}}
    f = FakeFacade(payload=payload, assessments={T: ASSESSMENT}, articles=arts,
                   admissions=[{"cadence": C, "period_label": P, "wiley_topic": T, "article_uri": "adm",
                                "retrieval": {"intent": "challenge"}}])
    use_db(monkeypatch, f)
    import app.services.report_corpus as rc
    monkeypatch.setattr(rc, "_source_topics_for", lambda db, t: ["Quantum Computing"])
    read = []

    async def fake_extract(db, topic, assessment, articles, **kw):
        read.extend(a["uri"] for a in articles)
        return {"batches": [{"status": "ok"}], "articles_read": len(articles), "events_persisted": 0}
    monkeypatch.setattr(wee, "extract_events_for_articles", fake_extract)
    for name in ("reconcile_events_for_bundle", "judge_event_links_for_bundle", "judge_event_window_for_bundle"):
        async def ok(*a, **k):
            return {}
        monkeypatch.setattr(wee, name, ok)

    async def none_open(*a, **k):
        return {"open": 0}
    monkeypatch.setattr(wee, "decide_duplicates_for_bundle", none_open)
    out = asyncio.run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}))
    assert sorted(read) == ["adm", "u0", "u1", "u2"]  # the reject only through its admission
    cov = f.payload["extraction_coverage"][T]
    assert (cov["approved_in_window"], cov["admitted"], cov["read"]) == (3, 1, 4)
    assert cov["window"] == {"start": "2026-09-21", "as_of": "2026-10-17"} and cov["batches_failed"] == 0
    assert out["extraction"][T]["read"] == 4


def test_each_judge_stage_runs_on_its_own(monkeypatch):
    f = FakeFacade(assessments={T: ASSESSMENT})
    use_db(monkeypatch, f)
    ran = []

    def stage(name, fail=False, result=None):
        async def fn(*a, **k):
            ran.append(name)
            if fail:
                raise RuntimeError(f"{name} broke")
            return result if result is not None else {T: {}}
        return fn
    monkeypatch.setattr(wee, "reconcile_events_for_bundle", stage("reconcile", fail=True))
    monkeypatch.setattr(wee, "decide_duplicates_for_bundle", stage("duplicates", result={"open": 0}))
    monkeypatch.setattr(wee, "judge_event_links_for_bundle", stage("links", result={T: {"error": "StageIncomplete"}}))
    monkeypatch.setattr(wee, "judge_event_window_for_bundle", stage("window", result={"events": 0}))
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda db, c, p: ran.append("sync"))
    out = asyncio.run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}))
    assert ran == ["reconcile", "duplicates", "links", "window", "sync"]
    st = out["stages"]
    assert st["reconcile"]["status"] == "failed" and "reconcile broke" in st["reconcile"]["error"]
    assert st["duplicates"]["status"] == "ok" and st["links"]["status"] == "failed"
    assert st["window"]["status"] == "ok" and st["sync"]["status"] == "ok"
    # No frozen window: the topic is recorded as not read, never read with an invented window.
    assert out["extraction"][T]["error"] == "evidence window not frozen"


# ── What's Changed ────────────────────────────────────────────────────

def test_whats_changed_ranks_on_active_links_only_with_the_review_rule():
    rejected_only = ev(1, "Elsevier", "launched", "an AI screen", confidence=0.99, scenario_relevance=[
        {"scenario": "S", "direction": "confirms", "rejected": True},
        {"scenario": "T", "direction": "counters", "rejected": True},
        {"scenario": "U", "direction": "confirms", "candidate": True}], retrieval=grounded())
    one_active = ev(2, "Wiley", "retracted", "papers", confidence=0.5, retrieval=grounded(),
                    scenario_relevance=[{"scenario": "S", "direction": "confirms", "decided_by": "link judge"}])
    held = ev(3, "Springer", "paused", "a journal", requires_review=True, confidence=0.99, retrieval=grounded(),
              scenario_relevance=[{"scenario": "S", "direction": "confirms", "decided_by": "link judge"}])
    rows = [rejected_only, one_active, held]
    shown, eligible = wee.whats_changed_events(rows, window=(date(2026, 9, 21), date(2026, 10, 17)), cap=1)
    assert [e["id"] for e in shown] == [2] and {e["id"] for e in eligible} == {1, 2}
    # The evidence slides apply the same review rule.
    assert wee.events_for_scenario(rows, "S") == ([one_active], [])


def test_whats_changed_sync_has_no_letter_boost_and_writes_by_key(monkeypatch):
    rows = [ev(1, "Elsevier", "launched", "an AI screen", confidence=0.99, retrieval=grounded()),
            ev(2, "Wiley", "retracted", "papers", "2026-10-03", confidence=0.4, retrieval=grounded(),
               scenario_relevance=[{"scenario": "S", "direction": "confirms", "decided_by": "link judge"}])]
    f = FakeFacade(rows, payload={"exec_summary": {"letter": "Elsevier launched an AI screen"},
                                  "whats_changed": {"emerging": ["kept"], "coverage_shifts": ["kept"]},
                                  "window": {"start": "2026-09-21", "as_of": "2026-10-17"}})
    monkeypatch.setattr(wee, "_DECK_CAP", 1)
    wee._sync_events_into_payload(f, C, P)
    wc = f.payload["whats_changed"]
    assert wc["event_ids"] == [2] and wc["events_total"] == 2
    assert wc["emerging"] == ["kept"] and wc["coverage_shifts"] == ["kept"]
    assert f.payload["exec_summary"] == {"letter": "Elsevier launched an AI screen"}


# ── Facade helpers ────────────────────────────────────────────────────

class CaptureFacade(DatabaseQueryFacade):
    def __init__(self):
        self.logger = logging.getLogger("capture")
        self.session = SimpleNamespace(commit=lambda: None)
        self.calls = []

    def _fetchone_with_rollback(self, stmt, params=None, operation_name="query", mappings=False):
        self.calls.append(("one", " ".join(str(stmt).split()), params))
        return ("quarterly",)

    def _fetchall_with_rollback(self, stmt, params=None, operation_name="query", mappings=False):
        self.calls.append(("all", stmt, params))
        return []

    def _execute_with_rollback(self, stmt, params=None, operation_name="query"):
        self.calls.append(("exec", " ".join(str(stmt).split()), params))


def test_get_relevant_articles_for_topic_excludes_rejects():
    from sqlalchemy.dialects import postgresql
    f = CaptureFacade()
    f.get_relevant_articles_for_topic("Quantum Computing")
    sql = str(f.calls[0][1].compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    assert re.search(r"ingest_status IS NULL OR \(?articles\.ingest_status NOT IN \(", sql)
    assert "'filtered_relevance'" in sql and "'enrichment_failed'" in sql


def test_list_window_articles_uses_the_window_and_leaves_rejects_out():
    f = CaptureFacade()
    f.list_window_articles(["Quantum Computing"], date(2026, 9, 21), date(2026, 10, 17))
    _kind, stmt, params = f.calls[0]
    sql = " ".join(str(stmt).split())
    assert "NOT IN ('filtered_relevance'" in sql and "LIMIT" not in sql.upper()
    assert ":win_start" in sql and ":win_end" in sql and "LEFT JOIN raw_articles" in sql
    assert params["win_start"] == date(2026, 9, 21) and params["topics"] == ["Quantum Computing"]


def test_payload_section_writes_are_single_atomic_statements():
    f = CaptureFacade()
    assert f.update_bundle_payload_section(C, P, "coverage", {"x": 1})
    assert f.set_bundle_payload_path(C, P, "duplicate_review", "h:abc", {"decision": "distinct"})
    assert [c[0] for c in f.calls] == ["one", "one"]  # no read before the write
    for _k, sql, _p in f.calls:
        assert sql.startswith("INSERT INTO forecast_bundle_synthesis") and "ON CONFLICT (cadence, period_label)" in sql
    assert "|| jsonb_build_object(CAST(:k AS text), CAST(:v AS jsonb))" in f.calls[0][1]
    assert "ARRAY[CAST(:s AS text), CAST(:k AS text)]" in f.calls[1][1]


def test_locking_records_the_evidence_fingerprint(monkeypatch):
    f = CaptureFacade()
    stored = {}
    monkeypatch.setattr(f, "get_forecast_bundle_synthesis", lambda c, p: {"locked_keys": []})
    monkeypatch.setattr(f, "update_bundle_payload_section",
                        lambda c, p, k, v, edited_by=None: stored.__setitem__(k, v))
    monkeypatch.setattr(f, "set_bundle_payload_path",
                        lambda c, p, s, k, v: stored.setdefault(s, {}).__setitem__(k, v))
    gates = types.ModuleType("app.services.wiley_evidence_gates")
    gates.evidence_fingerprint = lambda c, p: {"hash": "fp1", "scenarios": {}}
    monkeypatch.setitem(sys.modules, "app.services.wiley_evidence_gates", gates)
    f.toggle_brief_lock(C, P, path="exec_summary.letter", locked=True)
    assert stored["lock_fingerprint"]["hash"] == "fp1"
    assert stored["lock_fingerprint_by_key"]["exec_summary.letter"]["hash"] == "fp1"
    stored.clear()
    f.toggle_brief_lock(C, P, path="exec_summary.letter", locked=False)
    assert stored == {}  # unlocking records nothing
    monkeypatch.setitem(sys.modules, "app.services.wiley_evidence_gates", types.ModuleType("empty"))
    f.toggle_brief_lock(C, P, path="strategic_overview", locked=True)
    assert stored["lock_fingerprint_by_key"]["strategic_overview"]["hash"] is None
    assert stored["lock_fingerprint_by_key"]["strategic_overview"]["error"]


def test_editor_patch_records_hand_fields_and_marks_the_edit(monkeypatch):
    f = CaptureFacade()
    monkeypatch.setattr(f, "get_extracted_event", lambda i: {"id": i, "actor": "A", "action": "b", "subject": "c"})
    f.patch_extracted_event(5, {"subject": "new", "date_basis": "stated", "edited_by": "hand: editor"}, hand=True)
    _k, sql, params = f.calls[0]
    assert "hand_fields = (SELECT COALESCE(jsonb_agg(DISTINCT f)" in sql
    assert params["hand_fields"] == ["date_basis", "subject"]
    f.calls.clear()
    f.patch_extracted_event(5, {"include_in_deck": False})
    assert "hand_fields" not in f.calls[0][1]
    # The route marks the edit even when the client sends no edited_by.
    import app.routes.forecast_assessment_routes as routes
    seen = {}

    class DB:
        class facade:
            @staticmethod
            def patch_extracted_event(event_id, fields, hand=False):
                seen.update(fields=fields, hand=hand)
                return {}

            # The route reads the row first, so only changed fields count.
            @staticmethod
            def get_extracted_event(event_id):
                return {"id": event_id, "actor": "A", "action": "b", "subject": "c"}
    import app.database
    monkeypatch.setattr(app.database, "get_database_instance", lambda: DB)
    monkeypatch.setattr(routes, "_editor_enabled", lambda: True)
    asyncio.run(routes.patch_brief_event(5, routes._EventPatch(subject="x")))
    # The default note does not start with "hand", so it never reads as a
    # review round that vouches for the whole row.
    assert seen == {"fields": {"subject": "x", "edited_by": "editor"}, "hand": True}


def test_delete_leaves_a_tombstone_in_the_same_statement(monkeypatch):
    """The DELETE and the tombstone are one statement, so they commit or
    fail together: a failed delete never leaves a tombstone on a live row."""
    f = CaptureFacade()
    assert f.delete_extracted_event(5, deleted_by="hand: editor", reason="not an event")
    (kind, sql, params), = f.calls
    assert kind == "one"
    assert sql.startswith("WITH d AS (DELETE FROM extracted_events WHERE id = :id RETURNING")
    assert "INSERT INTO deleted_events" in sql and "FROM d RETURNING id" in sql
    assert params == {"id": 5, "by": "hand: editor", "r": "not an event"}

    def fail(stmt, params=None, operation_name="query", mappings=False):
        raise RuntimeError("relation deleted_events does not exist")
    monkeypatch.setattr(f, "_fetchone_with_rollback", fail)
    assert f.delete_extracted_event(5) is False
    # No such row: nothing deleted, no tombstone, False.
    monkeypatch.setattr(f, "_fetchone_with_rollback", lambda *a, **k: None)
    assert f.delete_extracted_event(6) is False


# ── Acceptance test 7, end to end: the whole event pipeline run twice ──

def test_acceptance_7_rerunning_the_pipeline_keeps_every_decision(monkeypatch):
    """Extraction, reconcile, the duplicate decider, the link judge, the
    window judge and the sync, run twice over one period. Re-runs never
    revive a hand rejection or an excluded, merged or deleted event, never
    rewrite a hand-set field, and two companies' milestones stay apart."""
    PA = "Practical Advantage"
    hand_rej = {"scenario": PA, "direction": "confirms", "rejected": True, "rejected_by": "hand: adjacent sector",
                "rejected_reason": "a standard, not an advantage"}
    hand = ev(1, "NIST", "finalised", "post-quantum standard", requires_review=True, date_basis="stated",
              confidence=0.5, edited_by="hand: date checked", hand_fields=["subject", "confidence"],
              source_urls=["u0"], scenario_relevance=[hand_rej])
    excluded = ev(2, "D-Wave", "claimed", "quantum supremacy", include_in_deck=False, source_urls=["u1"])
    survivor = ev(3, "IBM", "unveiled", "Nighthawk processor", source_urls=["u3"])
    merged = ev(4, "IBM", "launched", "Nighthawk chip", include_in_deck=False, merged_into=3, source_urls=["u2"],
                scenario_relevance=[{"scenario": PA, "direction": "confirms", "rejected": True,
                                     "rejected_by": "link judge", "rejected_reason": "a chip launch"}])
    ibm = ev(5, "IBM", "advanced to", "Stage C of DARPA Quantum Benchmarking Initiative", "2026-10-08", source_urls=["u5"])
    diraq = ev(6, "Diraq", "advanced to", "Stage C of DARPA Quantum Benchmarking Initiative", "2026-10-07",
               source_urls=["u6"])
    tomb = {"id": 9, "cadence": C, "period_label": P, "topic": T, "event_id": 44, "actor": "Rigetti",
            "action": "raised", "subject": "funding", "event_date": "2026-10-02", "source_urls": ["u4"]}
    arts = [{"uri": f"u{i}", "title": f"u{i}", "summary": "s", "content": "text", "publication_date": "2026-10-10",
             "news_source": "x", "topic": "Quantum Computing", "ingest_status": "approved"} for i in (0, 1, 2, 4, 5, 6, 7)]
    payload = {"window": {"start": "2026-09-21", "as_of": "2026-10-17"},
               "whats_changed": {"emerging": ["kept"], "coverage_shifts": ["kept"]}}
    f = FakeFacade([hand, excluded, survivor, merged, ibm, diraq], tombstones=[tomb], payload=payload,
                   assessments={T: ASSESSMENT}, articles=arts)
    use_db(monkeypatch, f)
    before = copy.deepcopy(f.rows)

    tag = [{"scenario": PA, "direction": "confirms"}]
    said = {  # each article's events, worded differently from the stored rows
        "u0": [("NIST", "finalised", "post-quantum standard", "2026-10-01"),  # the same key
               ("NIST", "published", "the PQC standard FIPS 206", "2026-10-01")],
        "u1": [("D-Wave Quantum", "asserted", "a supremacy claim", "2026-10-01")],
        "u2": [("IBM Research", "introduced", "the Nighthawk processor", "2026-10-01")],
        "u4": [("Rigetti Computing", "closed", "a funding round", "2026-10-02")],
        "u5": [("IBM", "advanced to", "Stage C of DARPA Quantum Benchmarking Initiative", "2026-10-08")],
        "u6": [("Diraq", "reached", "Stage C of the DARPA benchmarking programme", "2026-10-07")],
        "u7": [("Quantinuum", "demonstrated", "48 logical qubits", "2026-10-09")],
    }

    async def agent(name, payload):
        if name == "wiley_event_extractor_agent":
            return {"events": [{"actor": a, "action": b, "subject": c, "event_date": d, "date_basis": "stated",
                                "source_index": art["index"], "confidence": 0.9, "event_state": "completed",
                                "scenario_relevance": tag}
                               for art in payload["articles"] for a, b, c, d in said[art["title"]]]}
        if name == "wiley_link_judge_agent":
            return {"links": [{**{k: x[k] for k in ("event_id", "scenario", "direction")}, "keep": True,
                               "actual_direction": x["direction"], "rationale": "bears on it"} for x in payload["links"]]}
        if name == "wiley_window_judge_agent":
            return {"events": [{"id": e["id"], "membership": "in_window"} for e in payload["events"]]}
        raise AssertionError(f"unexpected agent {name}: no group should reach the reconcile writer")

    import app.services.wiley_bundle_supervisor as sup
    import app.services.report_corpus as rc
    monkeypatch.setattr(sup, "_call_agent", agent)
    monkeypatch.setattr(rc, "_source_topics_for", lambda db, t: ["Quantum Computing"])
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {})
    # Jev: rows that share an article report one development; nothing else does.
    monkeypatch.setattr(wee, "same_event_probability",
                        lambda a, b: 0.9 if set(a.get("source_urls") or []) & set(b.get("source_urls") or []) else 0.1)
    monkeypatch.setattr(wee, "_jev_link", lambda e, s: {"confirms": 0.9 if s["name"] == PA else 0.1, "counters": 0.1})

    out = asyncio.run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}))
    assert {k: v["status"] for k, v in out["stages"].items()} == {
        "reconcile": "ok", "duplicates": "ok", "links": "ok", "window": "ok", "sync": "ok"}
    cov = out["extraction"][T]
    assert (cov["approved_in_window"], cov["read"], cov["batches_failed"]) == (7, 7, 0)
    assert cov["fates"] == {"merged_existing": 2, "joined_live": 2, "joined_excluded": 1,
                            "routed_to_survivor": 1, "suppressed_deleted": 1, "inserted": 1}

    # Nothing revived: one new row (Quantinuum), no second D-Wave, Nighthawk or Rigetti row.
    assert len(f.rows) == 7
    new = [r for r in f.rows.values() if r["id"] not in before]
    assert [r["actor"] for r in new] == ["Quantinuum"]
    assert f.rows[2]["include_in_deck"] is False and f.rows[2]["source_urls"] == ["u1"]
    assert f.rows[4]["merged_into"] == 3 and f.rows[4]["include_in_deck"] is False
    assert f.rows[4]["scenario_relevance"] == merged["scenario_relevance"]
    # A report folded in on Jev's word is recorded, not made a source (19 Oct 2026).
    assert f.rows[3]["source_urls"] == ["u3"] and wee.absorbed_urls(f.rows[3]) == ["u2"]
    assert not any(str(r["actor"]).startswith("Rigetti") for r in f.rows.values())

    # The hand-set row: text, flag, date basis, hand confidence and the hand rejection all stand.
    h = f.rows[1]
    for k in ("actor", "action", "subject", "event_date", "date_basis", "requires_review", "edited_by",
              "confidence", "hand_fields", "include_in_deck"):
        assert h[k] == hand[k], k
    assert h["scenario_relevance"] == [hand_rej]

    # Two companies' milestones stay two events, and the pair is decided as distinct.
    assert f.rows[5]["include_in_deck"] and f.rows[6]["include_in_deck"]
    assert not f.rows[5]["merged_into"] and not f.rows[6]["merged_into"]
    (dec,) = [d for d in f.payload["duplicate_review"].values() if {d["kept"], d["other"]} == {5, 6}]
    assert dec["decision"] == "distinct"

    # Extractor tags became evidence only through the judge.
    for rid in (3, 5, 6):
        (link,) = [x for x in f.rows[rid]["scenario_relevance"] if x["scenario"] == PA]
        assert link["decided_by"] == "link judge" and not link.get("candidate")
    assert f.payload["whats_changed"]["emerging"] == ["kept"]

    # A second run changes nothing at all.
    after_first = copy.deepcopy(f.rows)
    payload_first = copy.deepcopy({k: v for k, v in f.payload.items() if k != "extraction_coverage"})
    out2 = asyncio.run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}))
    assert all(v["status"] == "ok" for v in out2["stages"].values())
    assert out2["stages"]["links"]["result"][T]["judged"] == 0
    assert f.rows == after_first
    assert {k: v for k, v in f.payload.items() if k != "extraction_coverage"} == payload_first


def test_prompts_ask_for_every_event_and_the_actual_direction():
    """The extractor no longer says 'when in doubt, skip'; the link judge
    reports which way an event points; the writer and judge rule on every
    group and record (plan Steps 2.3, 2.4, 4.4)."""
    def body(name):
        return open(f"data/auspex/agents/{name}.md").read()
    ext = body("wiley_event_extractor_agent")
    assert "every material event" in ext.lower() and "either direction" in ext.lower()
    assert "when in doubt" not in ext.lower() and "handful" not in ext.lower()
    assert re.search(r"max_tokens:\s*(\d+)", ext) and int(re.search(r"max_tokens:\s*(\d+)", ext).group(1)) >= 16000
    lj = body("wiley_link_judge_agent")
    assert "actual_direction" in lj and "drop, don't flip" not in lj.lower()
    assert "every input link appears" in lj.lower()
    assert "every group must get a record" in body("wiley_event_reconciler_agent").lower()
    assert "every input record gets exactly one verdict" in body("wiley_event_judge_agent").lower()


def test_locking_a_topic_key_records_the_fingerprint_in_its_bundles(monkeypatch):
    """A topic narrative lock is recorded as "<topic>:<path>" in each bundle
    that lists the topic, by its own name or by its display name, which is
    the key the build's lock gate reads."""
    f = CaptureFacade()
    stored = {}

    def one(stmt, params=None, operation_name="query", mappings=False):
        sql = " ".join(str(stmt).split())
        if sql.startswith("SELECT summary_locked_keys"):
            return (["topic_briefing"],)
        if sql.startswith("SELECT topic FROM forecast_assessments"):
            return ("Scientific Publishers - General Monitoring",)
        return None

    def all_(stmt, params=None, operation_name="query", mappings=False):
        return [("quarterly", "Q4 2026", ["Scientific Publishing", "Patent Cliffs"]),
                ("quarterly", "Q3 2026", ["Patent Cliffs"])]
    monkeypatch.setattr(f, "_fetchone_with_rollback", one)
    monkeypatch.setattr(f, "_fetchall_with_rollback", all_)
    monkeypatch.setattr(f, "update_bundle_payload_section",
                        lambda c, p, k, v, edited_by=None: stored.setdefault((c, p), {}).__setitem__(k, v))
    monkeypatch.setattr(f, "set_bundle_payload_path",
                        lambda c, p, s, k, v: stored.setdefault((c, p), {}).setdefault(s, {}).__setitem__(k, v))
    gates = types.ModuleType("app.services.wiley_evidence_gates")
    gates.evidence_fingerprint = lambda c, p: {"hash": f"fp-{p}"}
    monkeypatch.setitem(sys.modules, "app.services.wiley_evidence_gates", gates)
    import app.services.forecast_assessment_service as fas
    monkeypatch.setattr(fas, "source_topic_for_display_name",
                        lambda n: "Scientific Publishers - General Monitoring" if n == "Scientific Publishing" else n)
    f.toggle_topic_summary_lock(assessment_id="a9", path="topic_briefing", locked=True)
    assert list(stored) == [("quarterly", "Q4 2026")]
    rec = stored[("quarterly", "Q4 2026")]["lock_fingerprint_by_key"]
    assert rec == {"Scientific Publishers - General Monitoring:topic_briefing": {"hash": "fp-Q4 2026", "at": rec[
        "Scientific Publishers - General Monitoring:topic_briefing"]["at"]}}
    stored.clear()
    f.toggle_topic_summary_lock(assessment_id="a9", path="topic_briefing", locked=False)
    assert stored == {}


# ── 19 Oct 2026 review round (b2-records) ─────────────────────────────

HAND_REJ = {"scenario": "Practical Advantage", "direction": "confirms", "rejected": True,
            "rejected_by": "hand (thirteenth review)", "rejected_reason": "a lab result, not a practical one"}


@pytest.mark.parametrize("survivor_entry", [
    {"scenario": "Practical Advantage", "direction": "confirms", "candidate": True, "origin": "extractor"},
    {"scenario": "Practical Advantage", "direction": "confirms"},  # legacy active link, no decided_by
], ids=["candidate", "legacy-active"])
def test_a_merged_rows_rejection_replaces_an_undecided_link_on_the_survivor(survivor_entry):
    out = wee.inherit_links([survivor_entry], [(1, [HAND_REJ])], NOW)
    (x,) = out
    assert x["rejected"] and x["rejected_by"] == "hand (thirteenth review)" and x["inherited_from"] == 1
    assert wee.links_to_decide(out, [{"scenario": "Practical Advantage", "direction": "confirms", "p": 0.9}],
                               text_hash="h") == []
    # An automated rejection also settles an undecided link.
    auto = {**HAND_REJ, "rejected_by": "link judge", "text_hash": "h"}
    (y,) = wee.inherit_links([survivor_entry], [(1, [auto])], NOW)
    assert y["rejected"] and y["rejected_by"] == "link judge"
    assert wee.links_to_decide([y], [], text_hash="h") == []


def test_a_judged_link_on_the_survivor_yields_only_to_a_hand_rejection():
    judged = {"scenario": "Practical Advantage", "direction": "confirms", "judged": True,
              "decided_by": "link judge", "text_hash": "h"}
    auto = {**HAND_REJ, "rejected_by": "link judge"}
    assert wee.inherit_links([judged], [(1, [auto])], NOW) == [judged]
    (x,) = wee.inherit_links([judged], [(1, [HAND_REJ])], NOW)
    assert x["rejected"] and x["replaced"]["decided_by"] == "link judge"
    # A lock on the survivor always stays.
    lock = {"scenario": "Practical Advantage", "direction": "confirms", "locked": True}
    assert wee.inherit_links([lock], [(1, [HAND_REJ])], NOW) == [lock]


@pytest.mark.parametrize("survivor_entry", [
    {"scenario": "Practical Advantage", "direction": "confirms", "candidate": True, "origin": "extractor"},
    {"scenario": "Practical Advantage", "direction": "confirms"},
], ids=["candidate", "legacy-active"])
def test_reconcile_then_link_judge_never_revives_a_hand_rejection(survivor_entry):
    a = ev(1, "Sanofi", "agreed", "antibody deal", source_urls=["a"], scenario_relevance=[dict(HAND_REJ)])
    b = ev(2, "Sanofi SA", "signed", "antibody alliance", source_urls=["b"], scenario_relevance=[dict(survivor_entry)])
    f = FakeFacade([a, b], assessments={T: ASSESSMENT})
    rec = {"keep_id": 2, "merge_ids": [1], "actor": "Sanofi", "action": "signed", "subject": "antibody alliance",
           "event_state": "agreed", "event_date": "2026-10-01"}
    st = asyncio.run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P, call_agent=_writer_and_judge([rec], [{"keep_id": 2, "ok": True}], []),
        same_event=lambda x, y: 0.9))
    assert st["merged"] == 1 and f.rows[1]["merged_into"] == 2
    sent = []

    async def judge(name, payload):
        sent.extend(payload["links"])
        return {"links": [{**{k: x[k] for k in ("event_id", "scenario", "direction")}, "keep": True,
                           "actual_direction": x["direction"], "rationale": "bears on it"} for x in payload["links"]]}
    asyncio.run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=judge,
                                                jev_link=lambda e, s: {"confirms": 0.9, "counters": 0.1},
                                                protocols={}))
    assert not any(x["scenario"] == "Practical Advantage" and x["direction"] == "confirms" for x in sent)
    pa = [x for x in f.rows[2]["scenario_relevance"] if wee._link_key(x) == ("practical advantage", "confirms")]
    assert len(pa) == 1 and pa[0]["rejected"] and pa[0]["rejected_by"] == "hand (thirteenth review)"
    assert wee.audit_merged_links(list(f.rows.values())) == []


def test_audit_flags_a_hand_rejection_missing_from_the_survivor():
    m = ev(1, "A", "b", "c", merged_into=2, include_in_deck=False, scenario_relevance=[dict(HAND_REJ)])
    s = ev(2, "A", "b", "c d", scenario_relevance=[{"scenario": "Practical Advantage", "direction": "confirms",
                                                     "candidate": True}])
    (o,) = wee.audit_merged_links([m, s])
    assert o["problem"] == "hand rejection not carried to the survivor" and o["survivor_id"] == 2
    s["scenario_relevance"] = [dict(HAND_REJ, inherited_from=1)]
    assert wee.audit_merged_links([m, s]) == []


def test_a_manual_events_links_are_locked_on_merge_and_never_judged():
    existing = ev(1, "NIH", "cut", "grants", scenario_relevance=[
        {"scenario": "Hype Correction", "direction": "confirms", "candidate": True, "origin": "extractor"}])
    manual = new_event("NIH", "cut", "grants", origin="manual", scenario_relevance=[
        {"scenario": "Hype Correction", "direction": "counters", "rationale": "analyst"}])
    fields = wee.merge_event_fields(existing, manual)
    hc = [x for x in fields["scenario_relevance"] if x["scenario"] == "Hype Correction"]
    lock = [x for x in hc if x.get("locked")]
    assert len(lock) == 1 and lock[0]["direction"] == "counters" and lock[0]["decided_by"] == "hand: editor"
    assert all(x.get("rejected") for x in hc if not x.get("locked"))
    # An extractor tag still joins as a candidate.
    plain = wee.merge_event_fields(existing, new_event("NIH", "cut", "grants", scenario_relevance=[
        {"scenario": "Practical Advantage", "direction": "confirms"}]))
    assert any(x.get("candidate") and x["scenario"] == "Practical Advantage" for x in plain["scenario_relevance"])


def test_link_judge_treats_a_manual_rows_own_links_as_locked():
    row = ev(1, "NIH", "cut", "grants", origin="manual",
             scenario_relevance=[{"scenario": "Hype Correction", "direction": "counters", "rationale": "analyst"}])
    f = FakeFacade([row], assessments={T: ASSESSMENT})
    sent = []

    async def judge(name, payload):
        sent.extend(payload["links"])
        return {"links": [{**{k: x[k] for k in ("event_id", "scenario", "direction")}, "keep": False,
                           "actual_direction": "neither", "rationale": "no"} for x in payload["links"]]}
    asyncio.run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=judge,
                                                jev_link=lambda e, s: {"confirms": 0.9, "counters": 0.9},
                                                protocols={}))
    assert not any(x["scenario"] == "Hype Correction" for x in sent)
    (hc,) = [x for x in f.rows[1]["scenario_relevance"] if x["scenario"] == "Hype Correction"]
    assert hc["locked"] and hc["direction"] == "counters" and not hc.get("rejected")


def test_a_reversal_is_judged_in_the_same_call():
    f = FakeFacade([ev(1, "IonQ", "missed", "revenue target")], assessments={T: _two_scenarios(1)})
    rounds = []

    async def judge(name, payload):
        rounds.append([(x["direction"], x["source"]) for x in payload["links"]])
        out = []
        for x in payload["links"]:
            k = {k: x[k] for k in ("event_id", "scenario", "direction")}
            if x["direction"] == "confirms":
                out.append({**k, "keep": False, "actual_direction": "counters", "rationale": "points against"})
            else:
                out.append({**k, "keep": True, "actual_direction": "counters", "rationale": "points against"})
        return {"links": out}
    st = asyncio.run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=judge,
                                                     jev_link=lambda e, s: {"confirms": 0.8, "counters": 0.1},
                                                     protocols={}))
    assert len(rounds) == 2 and rounds[1][0][0] == "counters" and "points this way" in rounds[1][0][1]
    assert st["reversals_judged"] == 1 and st["counters"] == 1
    (active,) = wee._normalize_scenario_relevance(f.rows[1]["scenario_relevance"])
    assert active["direction"] == "counters"
    (kept,) = [x for x in f.rows[1]["scenario_relevance"] if x.get("judged")]
    assert kept["reversed_from"] == "confirms" and kept["origin"] == "reversal"


def test_window_judge_failure_marks_the_stage_failed(monkeypatch):
    f = FakeFacade([ev(1, "NSF", "cancelled", "contracts", source_urls=["u"],
                       retrieval=grounded("NSF cancelled the contracts in February 2025.", "u"))],
                   assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {})
    import app.services.wiley_bundle_supervisor as sup

    async def boom(name, payload):
        raise RuntimeError("model down")
    monkeypatch.setattr(sup, "_call_agent", boom)
    out = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    # The batch fails, the retry of its rows fails too: two failed batches.
    assert out["failed_batches"] == 2 and out["missing_verdicts"] == 1 and out["unknown"] == 0
    assert wee._stage_failed(out)
    assert not wee._stage_failed({"in_window": 3, "failed_batches": 0, "missing_verdicts": 0})


def test_extraction_with_no_window_refuses_to_run():
    async def call(batch):
        return {"events": []}
    with pytest.raises(ValueError, match="window"):
        asyncio.run(wee.extract_events_for_articles(FakeFacade(), T, ASSESSMENT, _articles(1), cadence=C,
                                                    period_label=P, call=call, same_event=lambda a, b: 0.0))


def test_every_protocol_condition_is_sent_and_text_cuts_are_recorded():
    conds = [{"intent": "support", "text": f"s{i}"} for i in range(12)] + \
            [{"intent": "challenge", "text": f"c{i}"} for i in range(10)]
    prot = {"practical advantage": {"claim": "x", "conditions": conds}}
    (pa, _hc) = wee._scenario_briefs(ASSESSMENT, prot)
    assert len(pa["supported_if"]) == 12 and len(pa["challenged_if"]) == 10
    sc = wee._scenarios_with_protocols(wee._deck_scenarios(ASSESSMENT), prot)
    assert len(sc[0]["supported_if"]) == 12 and len(sc[0]["challenged_if"]) == 10
    long = _articles(1)[0] | {"content": "x" * (wee._CONTENT_CHARS + 500)}
    (item,) = wee._extractor_payload(T, [], [long])["articles"]
    assert item["cut"] == f"text: {wee._CONTENT_CHARS} of {wee._CONTENT_CHARS + 500} characters"

    async def call(batch):
        return {"events": []}
    res = asyncio.run(wee.extract_events_for_articles(FakeFacade(), T, ASSESSMENT, [long] + _articles(2)[1:],
                                                      cadence=C, period_label=P, not_before=date(2026, 9, 21),
                                                      as_of=date(2026, 10, 17), call=call, same_event=lambda a, b: 0.0))
    assert res["texts_cut"] == 1 and res["texts_cut_detail"][0]["uri"] == "u0"


def test_reconcile_counts_a_group_with_no_record_as_unjudged():
    f = FakeFacade([ev(1, "Sanofi", "agreed", "antibody deal"), ev(2, "Sanofi SA", "signed", "antibody alliance")])
    st = asyncio.run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P,
                                                    call_agent=_writer_and_judge([], [], []),
                                                    same_event=lambda a, b: 0.9))
    assert st["no_record"] == 1 and st["unjudged"] == 1 and f.updates == []
    # A group without a verdict after the retry is a named limit, not a
    # stage failure (20 Oct 2026); the rows stay as they are.
    assert not wee._stage_failed({T: st})
    assert wee.stage_limits({T: st}) == [f"{T}: 1 groups without a judge verdict after the retry; left as they are"]


def test_precedence_appends_its_note():
    import inspect
    src = inspect.getsource(wee.judge_event_precedence_for_bundle)
    # Since review 3 (finding 17) the stage writes no row at all, so it can
    # neither overwrite nor append a note.
    assert "edited_by = :e" not in src and "UPDATE extracted_events" not in src


# ── 19 Oct 2026 review round: revival, hand decisions, manual adds ────

def test_same_event_from_a_new_article_in_new_words_keeps_its_fate():
    """No shared URL: an excluded, merged or deleted event reported by
    another article is matched through reconcile's pre-filter and Jev."""
    excluded = ev(1, "D-Wave", "claimed", "quantum supremacy", include_in_deck=False, source_urls=["u1"])
    survivor = ev(2, "IBM", "unveiled", "Nighthawk processor", source_urls=["u2"])
    merged = ev(3, "IBM", "launched", "Nighthawk chip", include_in_deck=False, merged_into=2, source_urls=["u3"])
    tomb = {"id": 9, "cadence": C, "period_label": P, "topic": T, "event_id": 44, "actor": "Rigetti",
            "action": "raised", "subject": "funding", "event_date": "2026-10-02", "source_urls": ["u4"]}
    f = FakeFacade([excluded, survivor, merged], tombstones=[tomb])
    asked = []

    def same(a, b):
        asked.append((a["actor"], b.get("actor")))
        return 0.9 if a["actor"].split()[0] == str(b.get("actor")).split()[0] else 0.05

    r1 = f.upsert_extracted_event_ex(new_event("D-Wave Systems", "asserted", "a supremacy claim", "2026-10-02",
                                               source_urls=["n1"]), same_event=same)
    r2 = f.upsert_extracted_event_ex(new_event("IBM", "debuted", "its Nighthawk quantum processor", "2026-10-03",
                                               source_urls=["n2"]), same_event=same)
    r3 = f.upsert_extracted_event_ex(new_event("Rigetti Computing", "secured", "new funding", "2026-10-03",
                                               source_urls=["n3"]), same_event=same)
    assert r1 == {"id": 1, "fate": "joined_excluded"} and f.rows[1]["include_in_deck"] is False
    assert f.rows[1]["source_urls"] == ["u1"] and wee.absorbed_urls(f.rows[1]) == ["n1"]
    assert r2 == {"id": 2, "fate": "routed_to_survivor"}
    assert r3["fate"] == "suppressed_deleted" and r3["id"] is None
    assert len(f.rows) == 3
    # An unrelated event passes no pre-filter: no Jev call, a new row.
    n = len(asked)
    r4 = f.upsert_extracted_event_ex(new_event("Pasqal", "opened", "a Chicago lab", "2026-10-05",
                                               source_urls=["n4"]), same_event=same)
    assert r4["fate"] == "inserted" and len(asked) == n
    # Outside the 7-day pre-filter window, even the same actor is a new row.
    r5 = f.upsert_extracted_event_ex(new_event("D-Wave", "claimed", "quantum supremacy again", "2026-10-30",
                                               source_urls=["n5"]), same_event=same)
    assert r5["fate"] == "inserted"


def test_reconcile_never_groups_a_pair_recorded_as_distinct(monkeypatch):
    a = ev(1, "Microsoft", "announced", "Majorana 1 chip", source_urls=["a"])
    b = ev(2, "Microsoft", "announced", "Majorana 2 roadmap", "2026-10-02", source_urls=["b"])
    c = ev(3, "Google", "reported", "Willow error rates", source_urls=["c"])
    d = ev(4, "Google", "published", "Willow error-rate paper", source_urls=["d"])
    for review in ({wee.pair_content_key(a, b): {"decision": "distinct", "decided_by": "hand: analyst"}},
                   {"1|2": {"decision": "distinct", "decided_by": "hand (fourteenth review)"}}):
        f = FakeFacade([a, b, c, d], payload={"duplicate_review": review})
        calls = []
        rec = {"keep_id": 3, "merge_ids": [4], "actor": "Google", "action": "reported", "subject": "Willow error rates",
               "event_state": "completed", "event_date": "2026-10-01"}
        asked = []

        def same(x, y):
            asked.append({x["id"], y["id"]})
            return 0.9
        st = asyncio.run(wee.reconcile_events_for_topic(
            f, T, cadence=C, period_label=P, call_agent=_writer_and_judge([rec], [{"keep_id": 3, "ok": True}], calls),
            same_event=same))
        assert {1, 2} not in asked  # not even asked
        assert st["kept_apart_by_decision"] == 1 and st["merged"] == 1
        assert f.rows[2]["merged_into"] is None and f.rows[2]["include_in_deck"] is True
        assert [[r["id"] for r in g] for g in calls[0][1]["groups"]] == [[3, 4]]


def test_reconcile_keeps_a_hand_confidence_on_a_reviewed_survivor():
    for hand_kw in ({"hand_fields": ["confidence"]}, {"edited_by": "hand (fourteenth review): checked"}):
        hand = ev(1, "Quantinuum", "demonstrated", "48 logical qubits", confidence=0.5, source_urls=["a"], **hand_kw)
        auto = ev(2, "Quantinuum Ltd", "showed", "logical qubit result", confidence=0.9, source_urls=["b"])
        f = FakeFacade([hand, auto])
        rec = {"keep_id": 2, "merge_ids": [1], "actor": "Quantinuum", "action": "showed", "subject": "x",
               "event_state": "completed", "event_date": "2026-10-01", "confidence": 0.95}
        st = asyncio.run(wee.reconcile_events_for_topic(
            f, T, cadence=C, period_label=P, call_agent=_writer_and_judge([rec], [{"keep_id": 1, "ok": True}], []),
            same_event=lambda x, y: 0.9))
        assert st["merged"] == 1 and f.rows[2]["merged_into"] == 1
        assert f.rows[1]["confidence"] == 0.5 and f.rows[1]["source_urls"] == ["a", "b"]
    # Without a hand confidence the group's highest still applies.
    plain = ev(1, "Quantinuum", "demonstrated", "48 logical qubits", confidence=0.5, source_urls=["a"],
               hand_fields=["subject"])
    f = FakeFacade([plain, ev(2, "Quantinuum Ltd", "showed", "logical qubit result", confidence=0.9, source_urls=["b"])])
    rec = {"keep_id": 1, "merge_ids": [2], "actor": "Quantinuum", "action": "showed", "subject": "x",
           "event_state": "completed", "event_date": "2026-10-01"}
    asyncio.run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P, call_agent=_writer_and_judge([rec], [{"keep_id": 1, "ok": True}], []),
        same_event=lambda x, y: 0.9))
    assert f.rows[1]["confidence"] == 0.9


def test_merge_event_fields_keeps_confidence_and_state_on_a_hand_noted_row():
    row = ev(1, "A", "b", "c", confidence=0.4, event_state="announced", edited_by="claude: checked the source")
    got = wee.merge_event_fields(row, new_event("A", "b", "c", confidence=0.95, event_state="completed"))
    assert got["confidence"] == 0.4 and got["event_state"] == "announced"


def test_a_manual_add_is_never_merged_into_another_row():
    first = ev(1, "New actor", "announced", "New event subject", origin="manual", edited_by="hand: editor",
               source_urls=[])
    excl = ev(2, "IonQ", "announced", "a roadmap", include_in_deck=False, source_urls=["u"])
    f = FakeFacade([first, excl])
    # A second placeholder add on the same day: an explicit conflict, not the first row's id.
    with pytest.raises(wee.EventKeyConflict) as ei:
        f.upsert_extracted_event_ex(new_event("New actor", "announced", "New event subject", origin="manual"),
                                    same_event=lambda a, b: pytest.fail("a manual row is never matched"))
    assert ei.value.existing_id == 1
    # A manual add with an excluded auto row's key is not hidden in that row either.
    with pytest.raises(wee.EventKeyConflict):
        f.upsert_extracted_event_ex(new_event("IonQ", "announced", "a roadmap", origin="manual"),
                                    same_event=lambda a, b: pytest.fail("a manual row is never matched"))
    assert f.rows[1] == first and f.rows[2] == excl and len(f.rows) == 2
    # Any other manual add is inserted, even next to an excluded same-event row.
    r = f.upsert_extracted_event_ex(new_event("IonQ", "unveiled", "its roadmap", origin="manual"),
                                    same_event=lambda a, b: pytest.fail("a manual row is never matched"))
    assert r["fate"] == "inserted" and f.rows[r["id"]]["include_in_deck"] is True
    assert wee.decide_upsert(new_event("A", "b", "c", origin="manual"), exact=first, url_rows=[], tombstones=[],
                             get_row=None, same_event=None) == ("insert", None)


def test_editor_patch_appends_its_note_keeps_hand_fields_and_updates_key_columns(monkeypatch):
    f = CaptureFacade()
    before = {"id": 5, "actor": "A", "action": "b", "subject": "c",
              "edited_by": "hand (fourteenth review): same event as 2579", "hand_fields": []}
    monkeypatch.setattr(f, "get_extracted_event", lambda i: dict(before))
    f.patch_extracted_event(5, {"subject": "Willow chip", "actor": "Google Quantum AI",
                                "edited_by": "analyst"}, hand=True)
    _k, sql, params = f.calls[0]
    assert "edited_by = CASE WHEN COALESCE(edited_by, '') = '' THEN :edited_by" in sql
    assert "ELSE edited_by || ' | ' || :edited_by END" in sql and "edited_by = :edited_by" not in sql
    # The review note covered every field, so every field stays hand-set.
    assert params["hand_fields"] == sorted(wee.EDITABLE_FIELDS)
    assert "subject_normalized = :subject_normalized" in sql and "actor_normalized = :actor_normalized" in sql
    assert params["subject_normalized"] == wee._normalize("Willow chip")
    assert params["actor_normalized"] == wee._normalize("Google Quantum AI")
    # A row with no note before: only the changed fields.
    f.calls.clear()
    before.update(edited_by=None, hand_fields=["confidence"])
    f.patch_extracted_event(5, {"subject": "x", "edited_by": "analyst"}, hand=True)
    assert f.calls[0][2]["hand_fields"] == ["confidence", "subject"]


def test_link_judge_and_undecided_link_gate_use_one_hand_set_rule():
    """Only a manual row's links, or a link with its own lock, are hand-set.
    A hand note, or scenario_relevance in hand_fields, does not vouch for an
    undecided link: the judge rules on it and the gate fails it until then.
    The judge's rule and the gate's rule cover the same links (19 Oct 2026)."""
    from app.services.wiley_evidence_gates import _undecided_link_gate
    PA = "Practical Advantage"
    undecided = {"scenario": PA, "direction": "confirms"}
    hand = ev(1, "IonQ", "announced", "a roadmap", edited_by="hand (twelfth review): kept",
              scenario_relevance=[dict(undecided), {"scenario": "Hype Correction", "direction": "counters",
                                                     "candidate": True}])
    plain = ev(2, "Pasqal", "opened", "a lab", scenario_relevance=[dict(undecided)])
    fields = ev(3, "Quantinuum", "set", "a target", hand_fields=["scenario_relevance"], edited_by="editor",
                scenario_relevance=[dict(undecided), {"scenario": "Hype Correction", "direction": "counters",
                                                      "locked": True, "decided_by": "hand: Oliver"}])
    manual = ev(4, "Rigetti", "shipped", "a chip", origin="manual", scenario_relevance=[dict(undecided)])
    for r in (hand, plain, fields):
        assert _undecided_link_gate({T: [r]}), r["id"]
    assert _undecided_link_gate({T: [manual]}) == []
    f = FakeFacade([hand, plain, fields, manual], assessments={T: ASSESSMENT})
    sent = []

    async def call(name, payload):
        sent.extend(payload["links"])
        return {"links": [{**{k: x[k] for k in ("event_id", "scenario", "direction")}, "keep": True,
                           "actual_direction": x["direction"], "rationale": "ok"} for x in payload["links"]]}
    asyncio.run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=call,
                                                jev_link=lambda e, s: {"confirms": 0.1, "counters": 0.1},
                                                protocols={}))
    assert {(x["event_id"], x["scenario"]) for x in sent} == {(1, PA), (1, "Hype Correction"), (2, PA), (3, PA)}
    for rid in (1, 3):
        (h,) = [x for x in f.rows[rid]["scenario_relevance"] if x["scenario"] == PA]
        assert h["decided_by"] == "link judge" and not h.get("locked")
    (lk,) = [x for x in f.rows[3]["scenario_relevance"] if x["scenario"] == "Hype Correction"]
    assert lk["locked"] and lk["decided_by"] == "hand: Oliver"
    (m,) = f.rows[4]["scenario_relevance"]
    assert m["locked"]
    assert _undecided_link_gate({T: list(f.rows.values())}) == []


def test_run_event_extraction_without_judges_and_with_outside_hits(monkeypatch):
    arts = _articles(2)
    outside = {"title": "NewsFirehose hit", "summary": "a challenge", "publication_date": "2026-10-05",
               "news_source": "example.org", "content": "full outside text", "date_basis": "stated"}
    adms = [{"cadence": C, "period_label": P, "wiley_topic": T, "article_uri": "https://ext/1",
             "retrieval": {"intent": "challenge", "article": outside}},
            {"cadence": C, "period_label": P, "wiley_topic": T, "article_uri": "https://ext/2",
             "retrieval": json.dumps({"intent": "support"})},  # no article, not stored
            {"cadence": C, "period_label": P, "wiley_topic": T, "article_uri": "u0",
             "retrieval": {"intent": "support"}}]  # already in the window list
    f = FakeFacade(payload={"window": {"start": "2026-09-21", "as_of": "2026-10-17"}},
                   assessments={T: ASSESSMENT}, articles=arts, admissions=adms)
    monkeypatch.setattr(f, "count_window_articles_skipped",
                        lambda *a, **k: {"not_analyzed": 4, "no_alignment_score": 1, "low_alignment": 7})
    use_db(monkeypatch, f)
    import app.services.report_corpus as rc
    monkeypatch.setattr(rc, "_source_topics_for", lambda db, t: ["Quantum Computing"])
    got = []

    async def fake_extract(db, topic, assessment, articles, **kw):
        got.extend(articles)
        return {"batches": [{"status": "ok"}], "articles_read": len(articles), "events_persisted": 0}
    monkeypatch.setattr(wee, "extract_events_for_articles", fake_extract)
    for name in ("reconcile_events_for_bundle", "decide_duplicates_for_bundle", "judge_event_links_for_bundle",
                 "judge_event_window_for_bundle", "judge_event_precedence_for_bundle"):
        monkeypatch.setattr(wee, name, lambda *a, **k: pytest.fail("a judge ran with judges=False"))
    synced = []
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda db, c, p: synced.append(1))
    out = asyncio.run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}, judges=False))
    assert list(out["stages"]) == ["sync"] and synced == [1]
    hit = next(a for a in got if a["uri"] == "https://ext/1")
    assert hit["title"] == "NewsFirehose hit" and hit["content"] == "full outside text"
    assert hit["retrieval"]["intent"] == "challenge"
    assert sorted(a["uri"] for a in got) == ["https://ext/1", "u0", "u1"]
    cov = f.payload["extraction_coverage"][T]
    assert (cov["approved_in_window"], cov["admitted"], cov["read"]) == (2, 2, 3)
    assert cov["admitted_unreadable"] == ["https://ext/2"]
    assert cov["approved_skipped_by_filters"] == {"not_analyzed": 4, "no_alignment_score": 1, "low_alignment": 7}
    # The evidence job's own check fails the stage on the unreadable admission.
    assert out["extraction"][T]["read"] < cov["approved_in_window"] + cov["admitted"]
    assert "judges" in __import__("inspect").signature(wee.run_event_extraction).parameters


def test_precedence_counts_a_failed_judge_call_and_a_missing_verdict(monkeypatch):
    f = FakeFacade([ev(1, "IonQ", "announced", "roadmap"), ev(2, "Pasqal", "opened", "lab"),
                    ev(3, "QuEra", "raised", "funding")], assessments={T: ASSESSMENT},
                   payload={"window": {"start": "2026-09-21", "as_of": "2026-10-17"}})
    use_db(monkeypatch, f)
    fake_bd = types.ModuleType("app.services.brightdata_web")
    fake_bd.configured = lambda: True

    class _Budget:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    fake_bd.run_budget = lambda calls: _Budget()

    async def search(q, max_results=8):
        return {"articles": [{"title": q, "url": "https://x/" + q.replace(" ", "-"), "summary": "s"}]}
    fake_bd.web_search = search
    monkeypatch.setitem(sys.modules, "app.services.brightdata_web", fake_bd)
    import app.services as services_pkg
    monkeypatch.setattr(services_pkg, "brightdata_web", fake_bd, raising=False)
    monkeypatch.setattr(wee, "_period_window", lambda db, c, p, t: ("2026-09-21", "2026-10-17"))
    import app.services.wiley_bundle_supervisor as sup
    n = {"calls": 0}

    async def call(name, payload):
        n["calls"] += 1
        if n["calls"] == 1:
            return {"events": [{"id": payload["events"][0]["id"], "earlier_report": False}]}
        raise RuntimeError("model down")
    monkeypatch.setattr(sup, "_call_agent", call)
    out = asyncio.run(wee.judge_event_precedence_for_bundle(C, P, topics=[T], batch=2))
    assert out["searched"] == 3 and out["failed_batches"] == 1 and out["missing_verdicts"] == 1
    assert wee._stage_failed(out)


def test_acceptance_7_new_articles_hand_distinct_and_hand_confidence_end_to_end(monkeypatch):
    """The whole pipeline, twice, where re-extraction comes from new
    articles in new words (no shared URL), an analyst recorded a pair as
    distinct, and a reviewed row carries a hand confidence."""
    excluded = ev(1, "D-Wave", "claimed", "quantum supremacy", include_in_deck=False, source_urls=["u1"])
    survivor = ev(2, "IBM", "unveiled", "Nighthawk processor", source_urls=["u2"])
    merged = ev(3, "IBM", "launched", "Nighthawk chip", include_in_deck=False, merged_into=2, source_urls=["u3"])
    tomb = {"id": 9, "cadence": C, "period_label": P, "topic": T, "event_id": 44, "actor": "Rigetti",
            "action": "raised", "subject": "funding", "event_date": "2026-10-02", "source_urls": ["u4"]}
    hand = ev(5, "Quantinuum", "demonstrated", "48 logical qubits", confidence=0.4, source_urls=["u5"],
              edited_by="hand (fourteenth review): checked against the paper")
    auto = ev(6, "Quantinuum Ltd", "showed", "a logical qubit result", confidence=0.9, source_urls=["u6"])
    ms1 = ev(7, "Microsoft", "announced", "Majorana 1 chip", source_urls=["u7"])
    ms2 = ev(8, "Microsoft", "announced", "Majorana 2 roadmap", "2026-10-02", source_urls=["u8"])
    payload = {"window": {"start": "2026-09-21", "as_of": "2026-10-17"},
               "duplicate_review": {wee.pair_content_key(ms1, ms2): {
                   "decision": "distinct", "kept": 7, "other": 8, "decided_by": "hand: analyst",
                   "reason": "two different chips"}}}
    arts = [{"uri": u, "title": u, "summary": "s", "content": "text", "publication_date": "2026-10-10",
             "news_source": "x", "topic": "Quantum Computing", "ingest_status": "approved"}
            for u in ("n1", "n2", "n3")]
    f = FakeFacade([excluded, survivor, merged, hand, auto, ms1, ms2], tombstones=[tomb], payload=payload,
                   assessments={T: ASSESSMENT}, articles=arts)
    use_db(monkeypatch, f)
    said = {"n1": [("D-Wave Systems", "asserted", "a supremacy claim", "2026-10-02")],
            "n2": [("IBM", "debuted", "its Nighthawk quantum processor", "2026-10-03")],
            "n3": [("Rigetti Computing", "secured", "new funding", "2026-10-03")]}

    async def agent(name, payload):
        if name == "wiley_event_extractor_agent":
            return {"events": [{"actor": a, "action": b, "subject": c, "event_date": d, "date_basis": "stated",
                                "source_index": art["index"], "confidence": 0.95, "event_state": "completed"}
                               for art in payload["articles"] for a, b, c, d in said[art["title"]]]}
        if name == "wiley_event_reconciler_agent":
            # The writer prefers the automated row; the reviewed one must win.
            return {"records": [{"keep_id": 6, "merge_ids": [5], "actor": "Quantinuum", "action": "showed",
                                 "subject": "logical qubits", "event_state": "completed", "event_date": "2026-10-01",
                                 "confidence": 0.99} for g in payload["groups"]]}
        if name == "wiley_event_judge_agent":
            return {"verdicts": [{"keep_id": r["keep_id"], "ok": True} for r in payload["records"]]}
        if name == "wiley_link_judge_agent":
            return {"links": []}
        if name == "wiley_window_judge_agent":
            return {"events": [{"id": e["id"], "membership": "in_window"} for e in payload["events"]]}
        raise AssertionError(name)

    import app.services.wiley_bundle_supervisor as sup
    import app.services.report_corpus as rc
    monkeypatch.setattr(sup, "_call_agent", agent)
    monkeypatch.setattr(rc, "_source_topics_for", lambda db, t: ["Quantum Computing"])
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {})
    # Jev: same company's same development. Microsoft's pair would pass too:
    # only the analyst's decision keeps it apart.
    monkeypatch.setattr(wee, "same_event_probability",
                        lambda a, b: 0.9 if str(a.get("actor")).split()[0] == str(b.get("actor")).split()[0] else 0.05)
    monkeypatch.setattr(wee, "_jev_link", lambda e, s: {"confirms": 0.1, "counters": 0.1})

    out = asyncio.run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}))
    assert all(v["status"] == "ok" for v in out["stages"].values()), out["stages"]
    assert out["extraction"][T]["fates"] == {"joined_excluded": 1, "routed_to_survivor": 1, "suppressed_deleted": 1}
    assert sorted(f.rows) == [1, 2, 3, 5, 6, 7, 8]  # nothing revived, nothing new
    assert f.rows[1]["include_in_deck"] is False and f.rows[1]["source_urls"] == ["u1"]
    assert wee.absorbed_urls(f.rows[1]) == ["n1"] and wee.absorbed_urls(f.rows[2]) == ["n2"]
    assert f.rows[2]["source_urls"] == ["u2"] and f.rows[3]["merged_into"] == 2
    # The reviewed row survives with its text and its hand confidence.
    assert f.rows[6]["merged_into"] == 5 and not f.rows[5]["merged_into"]
    for k in ("actor", "action", "subject", "confidence", "edited_by"):
        assert f.rows[5][k] == hand[k], k
    # The analyst's distinct pair stays two live events.
    assert not f.rows[7]["merged_into"] and not f.rows[8]["merged_into"]
    assert f.rows[7]["include_in_deck"] and f.rows[8]["include_in_deck"]
    assert out["stages"]["reconcile"]["result"][T]["kept_apart_by_decision"] == 1

    after = copy.deepcopy(f.rows)
    out2 = asyncio.run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={}))
    assert all(v["status"] == "ok" for v in out2["stages"].values())
    assert f.rows == after


# ── The real SQL, on a scratch Postgres database (opt-in) ─────────────
#
# Set WILEY_SCRATCH_PG_URL to an empty database whose name starts with
# "scratch" (never a site database). The test builds extracted_events as it
# was before ev_003, runs ev_003's upgrade(), then drives the facade's own
# SQL: the IS NOT DISTINCT FROM key, `source_urls ?|`, ON CONFLICT DO NOTHING
# on the new constraint, the editor PATCH and the one-statement delete.

_EE_BASE_DDL = """
CREATE TABLE extracted_events (
    id serial PRIMARY KEY, assessment_id varchar(36), topic text NOT NULL, cadence varchar(16),
    period_label varchar(64), actor text NOT NULL, actor_normalized text NOT NULL, action text NOT NULL,
    subject text NOT NULL, subject_normalized text NOT NULL, magnitude_value double precision,
    magnitude_unit text, event_date date, source_urls jsonb DEFAULT '[]'::jsonb NOT NULL,
    confidence double precision, requires_review boolean DEFAULT false NOT NULL,
    include_in_deck boolean DEFAULT true NOT NULL, scenario_relevance jsonb,
    origin varchar(16) DEFAULT 'auto' NOT NULL, edited_by text,
    created_at timestamptz DEFAULT now() NOT NULL, updated_at timestamptz DEFAULT now() NOT NULL,
    event_state text, merged_into integer, date_basis text,
    CONSTRAINT uq_extracted_events_dedupe UNIQUE (topic, actor_normalized, action, subject_normalized, event_date))
"""


def test_event_sql_on_a_scratch_postgres_database():
    import os
    url = os.environ.get("WILEY_SCRATCH_PG_URL")
    if not url:
        pytest.skip("set WILEY_SCRATCH_PG_URL to a scratch database to run the real SQL")
    import importlib.util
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
            "payload jsonb NOT NULL, topics jsonb, updated_at timestamptz DEFAULT now(), "
            "PRIMARY KEY (cadence, period_label))"))
        # Rows that exist before ev_003, as on wileytest: legacy values.
        for rid, rr, basis in ((2551, True, "stated"), (2747, True, "article"), (2692, False, "article")):
            conn.execute(text(
                "INSERT INTO extracted_events (id, topic, cadence, period_label, actor, actor_normalized, action, "
                "subject, subject_normalized, event_date, requires_review, date_basis, source_urls) VALUES "
                "(:i, :t, :c, :p, :a, :an, 'did', :s, :sn, '2026-10-01', :rr, :b, CAST(:u AS jsonb))"),
                {"i": rid, "t": T, "c": C, "p": P, "a": f"Actor {rid}", "an": wee._normalize(f"Actor {rid}"),
                 "s": f"thing {rid}", "sn": wee._normalize(f"thing {rid}"), "rr": rr, "b": basis,
                 "u": json.dumps([f"https://src/{rid}"])})
        spec = importlib.util.spec_from_file_location("ev003", "alembic/versions/ev_003_evidence_integrity.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()
        # ev_007 adds the tombstone's state and figure columns, which the
        # delete now writes. Its other half changes a constraint on
        # wiley_source_captures, so a minimal table stands in for that.
        conn.execute(text("CREATE TABLE wiley_source_captures (id serial PRIMARY KEY, quality text)"))
        spec7 = importlib.util.spec_from_file_location("ev007", "alembic/versions/ev_007_review3_records.py")
        mod7 = importlib.util.module_from_spec(spec7)
        spec7.loader.exec_module(mod7)
        with Operations.context(MigrationContext.configure(conn)):
            mod7.upgrade()

    class DB:
        def _temp_get_connection(self):
            return engine.connect()
    f = DatabaseQueryFacade(DB(), logging.getLogger("scratch"))
    no, yes = (lambda a, b: 0.0), (lambda a, b: 0.9)
    # The backfill protected the values that were set (a true review flag,
    # a date basis); re-extraction keeps them.
    for rid, rr, basis in ((2551, True, "stated"), (2747, True, "article"), (2692, False, "article")):
        row = f.get_extracted_event(rid)
        pf = wee.protected_fields(row)
        assert ("requires_review" in pf) is rr and pf["date_basis"]["value"] == basis
        assert {pf[k]["provenance"] for k in pf} == {"legacy_unknown"}
        res = f.upsert_extracted_event_ex(new_event(f"Actor {rid}", "did", f"thing {rid}", requires_review=False,
                                                    date_basis="stated", source_urls=["n"]), same_event=no)
        assert res == {"id": rid, "fate": "merged_existing"}
        row = f.get_extracted_event(rid)
        assert (row["requires_review"], row["date_basis"]) == (rr, basis) and "n" in row["source_urls"]
    # A legacy tombstone is written once.
    tomb = wee.legacy_tombstones([ev(2001, "Gone", "was", "deleted", source_urls=["g"])], [], [],
                                 cadence=C, period_label=P)
    assert f.insert_legacy_tombstones(tomb) == 1 and f.insert_legacy_tombstones(tomb) == 0
    assert f.upsert_extracted_event_ex(new_event("Gone Inc", "was", "deleted", source_urls=["g"]),
                                       same_event=yes)["fate"] == "suppressed_deleted"
    # A duplicate merge carries the protected review flag to the survivor;
    # with ``compute`` the merged values come from the rows read FOR UPDATE.
    seen = []

    def compute(k_row, o_row):
        seen.append((k_row["id"], o_row["id"]))
        return wee.merge_into_survivor(k_row, [o_row], NOW)
    assert f.merge_duplicate_events(C, P, 2692, 2551, compute=compute, note="dup", entry_key="k",
                                    entry={"decision": "same"})
    assert seen == [(2692, 2551)]
    surv = f.get_extracted_event(2692)
    assert surv["requires_review"] is True and set(surv["source_urls"]) == {"https://src/2692", "https://src/2551", "n"}
    # A manual add is marked as the analyst's own; a source the analyst
    # removes takes its passage with it.
    rm = f.upsert_extracted_event_ex(new_event("NIST", "issued", "a standard", origin="manual"), same_event=no)
    assert f.get_extracted_event(rm["id"])["retrieval"] == {"grounding": "analyst", "passages": []}
    rp = f.upsert_extracted_event_ex(new_event("Pasqal", "opened", "a lab", source_urls=["p1", "p2"],
                                               retrieval=grounded("Pasqal opened a lab in Chicago today", "p1")),
                                     same_event=no)
    row = f.patch_extracted_event(rp["id"], {"source_urls": ["p2"]})
    assert row["retrieval"]["passages"] == [] and row["retrieval"]["grounding"] == "summary_only"
    assert row["retrieval"]["passages_removed_with_source"][0]["uri"] == "p1"
    r1 = f.upsert_extracted_event_ex(new_event("IonQ", "announced", "a roadmap", source_urls=["u1"]), same_event=no)
    assert r1["fate"] == "inserted"
    assert f.upsert_extracted_event_ex(new_event("IonQ", "announced", "a roadmap", source_urls=["u2"]),
                                       same_event=no) == {"id": r1["id"], "fate": "merged_existing"}
    rn = f.upsert_extracted_event_ex(new_event("IonQ", "teased", "a chip", None), same_event=no)
    assert f.upsert_extracted_event_ex(new_event("IonQ", "teased", "a chip", None, source_urls=["x"]),
                                       same_event=no)["id"] == rn["id"]
    assert f.upsert_extracted_event_ex(new_event("IonQ", "announced", "a roadmap", period_label="Q3 2026"),
                                       same_event=no)["fate"] == "inserted"
    rx = f.upsert_extracted_event_ex(new_event("D-Wave", "claimed", "supremacy", source_urls=["ux"]), same_event=no)
    f.patch_extracted_event(rx["id"], {"include_in_deck": False})
    assert [r["id"] for r in f._ee_rows_sharing_urls(new_event("x", "y", "z", source_urls=["zz", "ux"]))] == [rx["id"]]
    assert f.upsert_extracted_event_ex(new_event("D-Wave Systems", "said", "supremacy", "2026-10-03",
                                                 source_urls=["new"]), same_event=yes) == \
        {"id": rx["id"], "fate": "joined_excluded"}
    with pytest.raises(wee.EventKeyConflict):
        f.upsert_extracted_event_ex(new_event("IonQ", "announced", "a roadmap", origin="manual"), same_event=no)
    with engine.begin() as conn:
        conn.execute(text("UPDATE extracted_events SET edited_by = 'hand (review): x' WHERE id = :i"), {"i": r1["id"]})
    f.patch_extracted_event(r1["id"], {"subject": "Tempo roadmap", "edited_by": "analyst"}, hand=True)
    row = f.patch_extracted_event(r1["id"], {"confidence": 0.3, "edited_by": "analyst"}, hand=True)
    assert row["edited_by"] == "hand (review): x | analyst"
    assert sorted(row["hand_fields"]) == sorted(wee.EDITABLE_FIELDS)
    assert row["subject_normalized"] == wee._normalize("Tempo roadmap")
    assert f.delete_extracted_event(r1["id"], deleted_by="hand: editor")
    assert not f.get_extracted_event(r1["id"]) and f.delete_extracted_event(r1["id"]) is False
    (tomb,) = [t for t in f.list_deleted_events(cadence=C, period_label=P, topic=T) if t["event_id"] == r1["id"]]
    assert tomb["event_date"] == "2026-10-01"


# ── 19 Oct 2026 round: hand duplicate decisions hold ──────────────────

def test_a_third_row_never_joins_a_pair_recorded_as_distinct(monkeypatch):
    """Rows 1 and 2 are distinct by hand; row 3 matches both. Grouping splits
    the component, and a writer record spanning 1 and 2 is never applied."""
    a = ev(1, "IonQ", "announced", "a 64-qubit system", source_urls=["a"])
    b = ev(2, "IonQ", "announced", "a networking deal", source_urls=["b"])
    c = ev(3, "IonQ", "announced", "a system and a deal", source_urls=["c"])
    review = {wee.pair_content_key(a, b): {"decision": "distinct", "kept": 1, "other": 2,
                                           "decided_by": "hand: analyst"}}
    f = FakeFacade([a, b, c], payload={"duplicate_review": review})
    calls = []
    rec = {"keep_id": 1, "merge_ids": [2, 3], "actor": "IonQ", "action": "announced", "subject": "a system",
           "event_state": "completed", "event_date": "2026-10-01"}
    st = asyncio.run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P, call_agent=_writer_and_judge([rec], [{"keep_id": 1, "ok": True}], calls),
        same_event=lambda x, y: 0.9))
    groups = [{r["id"] for r in g} for g in calls[0][1]["groups"]]
    assert not any({1, 2} <= g for g in groups) and st["split_by_decision"] == 1
    assert f.rows[2]["merged_into"] is None and f.rows[1]["merged_into"] is None
    assert st["merged"] == 0
    # The record check is a backstop on its own.
    assert wee._is_distinct(review, a, b)


def test_a_hand_distinct_pair_stays_apart_after_a_merge_rewrites_one_rows_text(monkeypatch):
    """A merge of row 3 into row 1 rewrites row 1's text, so the pair's text
    hash changes. The decision is still found by the ids it names, so the
    next run keeps 1 and 2 apart and the decider leaves the pair alone."""
    a = ev(1, "IonQ", "announced", "a 64-qubit system", source_urls=["a"])
    b = ev(2, "IonQ", "announced", "a networking deal", source_urls=["b"])
    c = ev(3, "IonQ", "unveiled", "a 64-qubit machine", source_urls=["c"])
    review = {wee.pair_content_key(a, b): {"decision": "distinct", "kept": 1, "other": 2,
                                           "decided_by": "hand: analyst", "decided_at": "2026-10-18"}}
    f = FakeFacade([a, b, c], payload={"duplicate_review": review})
    use_db(monkeypatch, f)
    p = {frozenset({1, 3}): 0.95, frozenset({2, 3}): 0.7, frozenset({1, 2}): 0.9}
    same = lambda x, y: p[frozenset({x["id"], y["id"]})]  # noqa: E731
    rec = {"keep_id": 1, "merge_ids": [3], "actor": "IonQ", "action": "unveiled", "subject": "Tempo 64-qubit system",
           "event_state": "completed", "event_date": "2026-10-01"}
    st = asyncio.run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P, call_agent=_writer_and_judge([rec], [{"keep_id": 1, "ok": True}], []),
        same_event=same))
    assert st["merged"] == 1 and f.rows[3]["merged_into"] == 1
    assert f.rows[1]["subject"] == "Tempo 64-qubit system"
    assert wee.pair_content_key(f.rows[1], f.rows[2]) not in review  # the hash key no longer matches
    surv = wee.survivor_map(list(f.rows.values()))
    assert wee._decision_for(review, f.rows[1], f.rows[2], surv)["decision"] == "distinct"
    # Second run: 1 and 2 are not even asked about, and nothing merges.
    asked = []

    def same2(x, y):
        asked.append({x["id"], y["id"]})
        return 0.9
    calls = []
    st2 = asyncio.run(wee.reconcile_events_for_topic(
        f, T, cadence=C, period_label=P, call_agent=_writer_and_judge([], [], calls), same_event=same2))
    assert {1, 2} not in asked and calls == [] and st2.get("merged", 0) == 0
    assert f.rows[2]["merged_into"] is None
    # The decider sees the hand decision and records nothing over it.
    assert wee.audit_duplicate_decisions(C, P) == []
    got = wee.record_duplicate_decision(C, P, 1, 2, "same", "Jev says same", "jev same-event check")
    assert got["decided_by"] == "hand: analyst" and f.rows[2]["merged_into"] is None


def test_a_same_decision_cannot_join_rows_recorded_as_distinct(monkeypatch):
    """Row 1 is merged into row 3. Rows 1 and 2 are distinct by hand. A
    'same' decision for 3 and 2 would put 1 and 2 in one record."""
    a = ev(1, "IonQ", "announced", "a 64-qubit system", merged_into=3, include_in_deck=False)
    b = ev(2, "IonQ", "announced", "a networking deal")
    c = ev(3, "IonQ", "unveiled", "Tempo")
    d = ev(4, "IonQ", "unveiled", "Tempo system")
    review = {wee.pair_content_key(a, b): {"decision": "distinct", "kept": 1, "other": 2,
                                           "decided_by": "hand: analyst"}}
    f = FakeFacade([a, b, c, d], payload={"duplicate_review": review})
    use_db(monkeypatch, f)
    with pytest.raises(ValueError, match="recorded as distinct"):
        wee.record_duplicate_decision(C, P, 3, 2, "same", "looks the same", "hand: Oliver")
    assert f.rows[2]["merged_into"] is None and len(f.payload["duplicate_review"]) == 1
    # A merge with no such clash writes the rows and the decision together.
    got = wee.record_duplicate_decision(C, P, 3, 4, "same", "same launch", "hand: Oliver")
    assert f.rows[4]["merged_into"] == 3 and got["decision"] == "same"
    assert f.payload["duplicate_review"][wee.pair_content_key(c, d)]["kept"] == 3


def test_merge_duplicate_events_is_one_transaction():
    """The FOR UPDATE read, both row updates and the payload entry share one
    connection and one commit; a missing row rolls everything back. Since
    review 3 the merged values always come from ``compute`` on the rows
    read inside the transaction."""
    class Res:
        def __init__(self, n, rows=()):
            self.rowcount, self.rows = n, list(rows)

        def mappings(self):
            return SimpleNamespace(all=lambda: self.rows)

    class Conn:
        def __init__(self, counts):
            self.counts, self.sql, self.events = list(counts), [], []

        def execute(self, stmt, params=None):
            self.sql.append(" ".join(str(stmt).split()))
            if self.sql[-1].startswith("SELECT"):
                return Res(2, [ev(1, "IBM", "unveiled", "Nighthawk", source_urls=["a"]),
                               ev(2, "IBM", "showed", "Nighthawk", source_urls=["u"])])
            return Res(self.counts.pop(0) if self.counts else 1)

        def commit(self):
            self.events.append("commit")

        def rollback(self):
            self.events.append("rollback")

        def close(self):
            self.events.append("close")

    f = CaptureFacade()
    ok = Conn([1, 1])
    f._get_connection = lambda: ok

    def compute(k, o):
        return wee.merge_into_survivor(k, [o], NOW)
    assert f.merge_duplicate_events(C, P, 1, 2, compute=compute, note="n", entry_key="h:x",
                                    entry={"decision": "same"})
    # Five statements: lock, survivor update, protected-field carry, merged-row update, decision.
    assert len(ok.sql) == 5 and ok.events == ["commit", "close"]
    assert "protected_fields" in ok.sql[2]
    assert "FOR UPDATE" in ok.sql[0] and "merged_into = :k" in ok.sql[3] and "duplicate_review" in ok.sql[4]
    # Counts per statement after the lock: survivor update, protected-field
    # carry, merged-row update (missing: 0 rows).
    bad = Conn([1, 1, 0])
    f._get_connection = lambda: bad
    with pytest.raises(ValueError):
        f.merge_duplicate_events(C, P, 1, 2, compute=compute, note="n", entry_key="h:x", entry={})
    assert len(bad.sql) == 4 and bad.events == ["rollback", "close"]
    # Precomputed values are no longer accepted.
    with pytest.raises(TypeError):
        f.merge_duplicate_events(C, P, 1, 2, links=[], urls=["u"], note="n", entry_key="h:x", entry={})


def test_the_editor_stamp_covers_only_its_recorded_fields():
    stamped = {"edited_by": "hand: editor", "hand_fields": ["subject"]}
    assert wee.hand_field_set(stamped) == {"subject"} and wee.is_hand_set(stamped)
    assert not wee._hand_note({"edited_by": "hand: editor"})
    assert not wee._hand_note({"edited_by": "editor"})
    assert wee._hand_note({"edited_by": "hand: editor | hand (tenth review): dates checked"})
    assert wee._hand_note({"edited_by": "window judge: occurred 2026-06 | hand: kept as reported"})
    assert wee.hand_field_set({"edited_by": "claude: duplicate of 12"}) == set(wee.EDITABLE_FIELDS)
    # An editor-only row is not forced to survive a merge or frozen whole.
    assert "confidence" not in wee.hand_field_set(stamped)


def test_no_frozen_window_stops_the_window_stages_and_whats_changed_records_why(monkeypatch):
    f = FakeFacade([ev(1, "NSF", "cancelled", "contracts")], assessments={T: ASSESSMENT})
    use_db(monkeypatch, f)
    import app.services.wiley_evidence_search as wes
    monkeypatch.setattr(wes, "latest_protocols", lambda c, p: {})
    with pytest.raises(ValueError, match="no frozen evidence window"):
        wee._period_window(f, C, P, [T])
    with pytest.raises(ValueError):
        asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    wee._sync_events_into_payload(f, C, P)
    assert "no frozen evidence window" in f.payload["whats_changed"]["skipped"]
    assert "events" not in f.payload["whats_changed"]
    f.payload["window"] = dict(WIN)
    assert wee._period_window(f, C, P, [T]) == ("2026-09-21", "2026-10-17")


# ── 19 Oct 2026, M1: protected legacy fields and legacy deletes ───────
#
# The rows the dry run on a copy damaged, as the 19 Oct backup holds them
# (/home/orochford/backups/wiley_q4_20261019/events.json): requires_review
# was cleared on 2551, 2552, 2747 and 2795, and date_basis was overwritten
# with "stated" on the other 15 (2747 is in both lists). None of them
# carried a hand marker.
LEGACY_ROWS = [
    (2551, "Attacks on Expertise & Peer Review", "ShinyHunters", "claimed breach of", "FBI jobs portal", "2026-09-23", True, "stated"),
    (2552, "Attacks on Expertise & Peer Review", "Cyberattackers", "increased", "blockchain-embedded malware attacks", "2026-09-21", True, "stated"),
    (2747, "Quantum Advantage", "Edinburgh researchers", "developed", "algorithm for quantum simulations", "2026-10-14", True, "article"),
    (2795, "Scientific Publishing", "Publishers (unnamed consortium)", "agreed to share", "20 million research papers", "2026-10-06", True, "stated"),
    (2634, "Open Science Transition", "Google", "halted", "open-source bug bounty program", "2026-10-08", False, "inferred"),
    (2692, "Patent Cliffs", "Johnson & Johnson", "reported sales growth despite", "STELARA patent expiration headwinds", "2026-10-06", False, "article"),
    (2693, "Patent Cliffs", "OPM Biosciences", "launched", "cell culture media platform", "2026-09-22", False, "article"),
    (2697, "Patent Cliffs", "Roche", "entered licensing agreement for", "Parkinson's disease therapy", "2026-10-05", False, "article"),
    (2715, "Quantum Advantage", "IBM", "demonstrated", "quantum computational advantage", "2026-09-30", False, "article"),
    (2721, "Quantum Advantage", "Diraq", "opened", "quantum R&D laboratory in Albuquerque", "2026-09-30", False, "article"),
    (2722, "Quantum Advantage", "Infleqtion and Riverlane", "formed", "error correction partnership", "2026-09-30", False, "article"),
    (2739, "Quantum Advantage", "IonQ", "demonstrated", "scheduled qLDPC error correction", "2026-10-12", False, "article"),
    (2741, "Quantum Advantage", "Rutgers, IBM and collaborating institutions", "demonstrated", "quantum computer self-monitoring", "2026-10-12", False, "article"),
    (2759, "Quantum Advantage", "IonQ", "completed", "acquisitions of SkyWater, Nexus Photonics, and Elisity", "2026-10-13", False, "inferred"),
    (2761, "Quantum Advantage", "University of Saskatchewan", "developed", "hyperbolic surface codes", "2026-10-10", False, "article"),
    (2762, "Quantum Advantage", "Xanadu", "achieved", "4-fold cost reduction for quantum ROM", "2026-10-10", False, "article"),
    (2774, "Quantum Advantage", "Infleqtion, Honeywell Aerospace, and UC Santa Barbara", "developed", "optical cavity prototype", "2026-10-06", False, "article"),
    (2776, "Quantum Advantage", "University of Illinois researchers", "achieved", "quantum storage on a microchip", "2026-10-06", False, "article"),
]
REVIEW_IDS = {2551, 2552, 2747, 2795}
BASIS_IDS = {2634, 2692, 2693, 2697, 2715, 2721, 2722, 2739, 2741, 2747, 2759, 2761, 2762, 2774, 2776}


def _legacy_row(rid, topic, actor, action, subject, day, rr, basis, *, protect=True):
    r = ev(rid, actor, action, subject, day, topic=topic, requires_review=rr, date_basis=basis,
           source_urls=[f"https://src/{rid}"])
    if protect:
        r["protected_fields"] = wee.legacy_protection(r)
    return r


def _reextract(f, rows):
    """The dry run's re-extraction: the same key, an unflagged review and a
    'stated' date basis."""
    for r in rows:
        new = new_event(r["actor"], r["action"], r["subject"], r["event_date"], topic=r["topic"],
                        requires_review=False, date_basis="stated", source_urls=[f"https://new/{r['id']}"])
        assert f.upsert_extracted_event_ex(new, same_event=lambda a, b: 0.0)["fate"] == "merged_existing"


def test_the_dry_run_damage_is_reproduced_without_protection():
    """Control: with no protected_fields (the dry run's state) the upsert
    clears the 4 flags and overwrites the 15 date bases."""
    rows = [_legacy_row(*x, protect=False) for x in LEGACY_ROWS]
    f = FakeFacade(rows, topics=sorted({r["topic"] for r in rows}))
    _reextract(f, rows)
    assert {i for i in REVIEW_IDS if not f.rows[i]["requires_review"]} == REVIEW_IDS
    assert {i for i in BASIS_IDS if f.rows[i]["date_basis"] == "stated"} == BASIS_IDS


def test_legacy_review_flags_and_date_bases_survive_reextraction():
    """Rows 2551, 2552, 2747, 2795 keep requires_review; the 15 rows keep
    their date_basis; the backup value stays in protected_fields."""
    rows = [_legacy_row(*x) for x in LEGACY_ROWS]
    before = {r["id"]: (r["requires_review"], r["date_basis"]) for r in rows}
    f = FakeFacade(rows, topics=sorted({r["topic"] for r in rows}))
    _reextract(f, rows)
    for rid, (rr, basis) in before.items():
        row = f.rows[rid]
        assert (row["requires_review"], row["date_basis"]) == (rr, basis), rid
        pf = wee.protected_fields(row)
        # Only set values are protected: a true review flag and a date basis.
        assert ("requires_review" in pf) == rr and (not rr or pf["requires_review"]["value"] is True)
        assert pf["date_basis"]["value"] == basis and pf["date_basis"]["provenance"] == "legacy_unknown"
        # The sources still merge in; only the protected fields hold.
        assert f"https://new/{rid}" in row["source_urls"]
        # Protection is per field: the row is not hand-set as a whole.
        assert not wee.is_hand_set(row)
    assert all(f.rows[i]["requires_review"] for i in REVIEW_IDS)


def test_the_migration_backfill_protects_every_pre_existing_row():
    import importlib.util
    spec = importlib.util.spec_from_file_location("ev003", "alembic/versions/ev_003_evidence_integrity.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    sql = " ".join(mod.LEGACY_BACKFILL_SQL.split())
    # Only values someone set: a date_basis that is not NULL, a review flag that is true.
    assert sql.endswith("WHERE requires_review OR date_basis IS NOT NULL")
    assert "'requires_review', CASE WHEN requires_review THEN jsonb_build_object('provenance', 'legacy_unknown'" in sql
    assert "'date_basis', CASE WHEN date_basis IS NOT NULL THEN jsonb_build_object('provenance', 'legacy_unknown'" in sql
    assert "jsonb_strip_nulls(" in sql
    for f in wee.PROTECTED_LEGACY_FIELDS:
        assert f"'value', to_jsonb({f})" in sql
    import inspect
    src = inspect.getsource(mod.upgrade)
    assert src.index('"protected_fields"') < src.index("LEGACY_BACKFILL_SQL")


def test_window_judge_and_precedence_never_overwrite_a_protected_date(monkeypatch):
    rows = [_legacy_row(*x) for x in LEGACY_ROWS if x[1] == T]
    f = FakeFacade(rows, assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {})
    import app.services.wiley_bundle_supervisor as sup
    hist = {2715: "2025-02", 2721: None}

    async def call(name, payload):
        return {"events": [{"id": e["id"], "membership": "historical" if e["id"] in hist else "in_window",
                            "occurrence_date": hist.get(e["id"]), "reason": "earlier"} for e in payload["events"]]}
    monkeypatch.setattr(sup, "_call_agent", call)
    before = copy.deepcopy(f.rows)
    out = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    assert out["kept_protected"] == 2 and out["apply_failed"] == 0
    assert {r["id"] for r in out["protected_rows"]} == {2715, 2721}
    # A protected row is left exactly as it was: the ruling is recorded, not
    # applied (it used to go historical and out of the deck with its date).
    assert f.rows == before and not f.updates
    assert all(p["kept"] == "row unchanged (protected legacy date basis)" for p in out["protected_rows"])
    for rid in BASIS_IDS & set(f.rows):
        assert f.rows[rid]["date_basis"] == before[rid]["date_basis"]


def test_a_failed_ruling_update_fails_the_window_stage(monkeypatch):
    f = FakeFacade([ev(1, "NSF", "cancelled", "contracts", source_urls=["u"],
                       retrieval=grounded("NSF cancelled the contracts in February 2025.", "u"))],
                   assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {})
    import app.services.wiley_bundle_supervisor as sup

    async def call(name, payload):
        return {"events": [{"id": 1, "membership": "historical", "occurrence_date": "2025-02", "reason": "x"}]}
    monkeypatch.setattr(sup, "_call_agent", call)

    def collide(*a, **k):
        raise RuntimeError("duplicate key value violates unique constraint")
    monkeypatch.setattr(f, "_execute_with_rollback", collide)
    out = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    assert out["apply_failed"] == 1 and out["applied"] == 0
    assert wee._stage_status(out) == "failed"
    assert wee._stage_status({"search_failed": 2}) == "failed"
    assert wee._stage_status({"skipped": "web search not configured", "checked_of": "0 of 9"}) == "incomplete"
    assert wee._stage_status({"applied": 0}) == "ok"


def test_reconcile_carries_a_protected_review_flag_to_the_survivor():
    held = _legacy_row(2551, T, "ShinyHunters", "claimed breach of", "FBI jobs portal", "2026-09-23", True, "stated")
    other = ev(9, "ShinyHunters group", "claimed hack of", "FBI jobs site", "2026-09-24", source_urls=["u9"])
    f = FakeFacade([held, other])
    rec = {"keep_id": 9, "merge_ids": [2551], "actor": "ShinyHunters", "action": "claimed breach of",
           "subject": "FBI jobs portal", "event_state": "reported", "event_date": "2026-09-24"}
    st = asyncio.run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P,
                                                    call_agent=_writer_and_judge([rec], [{"keep_id": 9, "ok": True}], []),
                                                    same_event=lambda a, b: 0.9))
    merged = [r for r in f.rows.values() if r.get("merged_into")]
    assert merged, st
    survivor = f.rows[merged[0]["merged_into"]]
    assert survivor["requires_review"] is True and st.get("review_flags_carried") == 1


def test_the_extractor_is_told_about_a_cut_the_facade_made_in_sql():
    """The facade returns at most 6,000 characters and the stored length in
    content_len. Before 19 Oct the cut was invisible (texts_cut 0)."""
    art = _articles(1)[0] | {"content": "x" * wee._CONTENT_CHARS, "content_len": 20000}
    (item,) = wee._extractor_payload(T, [], [art])["articles"]
    assert item["cut"] == f"text: {wee._CONTENT_CHARS} of 20000 characters"

    async def call(batch):
        return {"events": []}
    res = asyncio.run(wee.extract_events_for_articles(FakeFacade(), T, ASSESSMENT, [art] + _articles(3)[1:],
                                                      cadence=C, period_label=P, not_before=date(2026, 9, 21),
                                                      as_of=date(2026, 10, 17), call=call, same_event=lambda a, b: 0.0))
    assert res["texts_cut"] == 1
    for name in ("list_window_articles", "get_window_articles_by_uris"):
        import inspect
        assert "LENGTH(r.raw_markdown) AS content_len" in inspect.getsource(getattr(DatabaseQueryFacade, name))


def test_an_event_with_no_resolvable_source_is_dropped_and_counted():
    arts = _articles(2)
    kw = dict(topic=T, cadence=C, period_label=P, assessment_id="a1", retrieval=None,
              not_before=date(2026, 9, 21), as_of=date(2026, 10, 17), now=NOW)
    base = {"actor": "IonQ", "action": "announced", "subject": "a roadmap", "event_date": "2026-10-01"}
    row, why = wee._event_row({**base, "source_index": "1"}, arts, **kw)
    assert why is None and row["source_urls"] == ["u1"]
    for bad in (None, 7, "x", True):
        assert wee._event_row({**base, "source_index": bad}, arts, **kw) == (None, "no_source")
    # One article in the batch: that article is the source.
    row, why = wee._event_row(dict(base), arts[:1], **kw)
    assert row["source_urls"] == ["u0"]

    async def call(batch):
        return {"events": [dict(base)]}
    res = asyncio.run(wee.extract_events_for_articles(FakeFacade(), T, ASSESSMENT, _articles(2), cadence=C,
                                                      period_label=P, not_before=date(2026, 9, 21),
                                                      as_of=date(2026, 10, 17), call=call, same_event=lambda a, b: 0.0))
    assert res["dropped"] == {"no_source": 1} and res["events_persisted"] == 0


class LegacyFacade(FakeFacade):
    def insert_legacy_tombstones(self, rows):
        n = 0
        for t in rows:
            if any(x.get("event_id") == t["event_id"] and x.get("period_label") == t["period_label"]
                   for x in self.tombstones):
                continue
            self.tombstones.append(dict(t, id=len(self.tombstones) + 1))
            n += 1
        return n


def test_a_backup_row_deleted_without_a_tombstone_stays_deleted(monkeypatch, tmp_path):
    """Backup 2247 (merged into 2685) and 2551 are gone from the live table
    with no tombstone. Seeding gives them legacy tombstones; re-extraction
    from the same URL, or the same event in new words, stays suppressed.
    Rows still present (2685) are not tombstoned."""
    PC = "Patent Cliffs"
    sa = "https://seekingalpha.com/news/4648864-teva-and-samsung-bioepis-partner-on-up-to-six-biosimilars?feed_item_type=news"
    ip = "https://www.indianpharmapost.com/news/samsung-bioepis-and-teva-strike-global-deal-six-biosimilars-22055"
    b2247 = ev(2247, "Samsung Bioepis and Teva", "expanded global partnership for",
               "up to six biosimilar candidates including SB41 (Fasenra) and SB44 (Ilaris)", topic=PC,
               source_urls=[sa, ip], include_in_deck=False, merged_into=2685, origin="manual")
    b2685 = ev(2685, "Samsung Bioepis", "expanded partnership with",
               "Teva for up to six biosimilar candidates including SB41 (Fasenra) and SB44 (Ilaris)",
               "2026-10-03", topic=PC, source_urls=[ip, sa])
    b2551 = _legacy_row(2551, T, "ShinyHunters", "claimed breach of", "FBI jobs portal", "2026-09-23", True, "stated")
    path = tmp_path / "events.json"
    path.write_text(json.dumps([b2247, b2685, b2551]))
    f = LegacyFacade([b2685], topics=[PC, T])
    use_db(monkeypatch, f)
    res = wee.seed_legacy_tombstones(f, C, P, wee.load_legacy_events(str(path)), source=str(path))
    assert res["tombstones_written"] == 2 and sorted(res["event_ids"]) == [2247, 2551]
    assert all(t["deleted_by"] == "legacy_unknown" for t in f.tombstones)
    assert "merged into 2685" in next(t for t in f.tombstones if t["event_id"] == 2247)["reason"]
    # Idempotent.
    assert wee.seed_legacy_tombstones(f, C, P, wee.load_legacy_events(str(path)), source="x")["tombstones_written"] == 0
    # Same URL, other words: Jev calls it the same event -> suppressed.
    new = new_event("Teva", "partnered with", "Samsung Bioepis on six biosimilars", "2026-10-01", topic=PC,
                    source_urls=[sa])
    seen = []

    def same(a, b):
        seen.append(b.get("event_id") or b.get("id"))
        return 0.95 if (b.get("event_id") == 2247) else 0.0
    out = f.upsert_extracted_event_ex(new, same_event=same)
    assert out["fate"] == "suppressed_deleted" and 2247 in seen
    # The same event in new words from another article: matched by the pre-filter and Jev.
    new2 = new_event("ShinyHunters hackers", "claimed breach of", "FBI jobs portal data", "2026-09-24",
                     source_urls=["https://other/1"])
    assert f.upsert_extracted_event_ex(new2, same_event=lambda a, b: 0.9)["fate"] == "suppressed_deleted"
    assert set(f.rows) == {2685}


def test_run_event_extraction_seeds_legacy_tombstones_first_and_records_protocol_versions(monkeypatch, tmp_path):
    path = tmp_path / "events.json"
    path.write_text(json.dumps([ev(2551, "ShinyHunters", "claimed breach of", "FBI jobs portal")]))
    f = LegacyFacade(payload={"window": dict(WIN)}, assessments={T: ASSESSMENT}, articles=_articles(1))
    use_db(monkeypatch, f)
    import app.services.report_corpus as rc
    monkeypatch.setattr(rc, "_source_topics_for", lambda db, t: ["Quantum Computing"])
    order = []

    async def fake_extract(db, topic, assessment, articles, **kw):
        order.append(("extract", len(f.tombstones)))
        return {"batches": [{"status": "ok"}], "articles_read": len(articles), "events_persisted": 0}
    monkeypatch.setattr(wee, "extract_events_for_articles", fake_extract)
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda db, c, p: None)
    # Review 3: the backup is passed explicitly; the env hook is gone.
    prot = {T: {"Practical Advantage": {"scenario_name": "Practical Advantage", "version": 3,
                                        "window": dict(WIN)}}}
    out = asyncio.run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols=prot, judges=False,
                                               legacy_events_path=str(path)))
    assert order == [("extract", 1)] and out["legacy"]["event_ids"] == [2551]
    assert f.payload["extraction_coverage"][T]["protocol_versions"] == {"Practical Advantage": 3}
    # An unreadable backup stops the run instead of reviving deletes.
    with pytest.raises(FileNotFoundError):
        asyncio.run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols=prot, judges=False,
                                             legacy_events_path=str(tmp_path / "missing.json")))


def test_reconcile_keeps_the_date_of_a_survivor_with_a_protected_date_basis():
    keep = _legacy_row(2747, T, "Edinburgh researchers", "developed", "algorithm for quantum simulations",
                       "2026-10-14", True, "article")
    dup = ev(9, "University of Edinburgh", "developed", "quantum simulation algorithm", "2026-10-12", source_urls=["u9"])
    f = FakeFacade([keep, dup])
    rec = {"keep_id": 2747, "merge_ids": [9], "actor": "Edinburgh researchers", "action": "developed",
           "subject": "an algorithm for quantum simulations", "event_state": "completed", "event_date": "2026-10-12"}
    st = asyncio.run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P,
                                                    call_agent=_writer_and_judge([rec], [{"keep_id": 2747, "ok": True}], []),
                                                    same_event=lambda a, b: 0.9))
    assert st["records"] == 1 and f.rows[9]["merged_into"] == 2747
    r = f.rows[2747]
    assert (r["event_date"], r["date_basis"], r["requires_review"]) == ("2026-10-14", "article", True)


def test_window_judge_skips_rows_it_already_ruled_on_for_this_window(monkeypatch):
    """20 Oct 2026: every run re-judged every live row. A ruling is kept on
    the row and reused while the wording and the window are the same."""
    a = ev(1, "NSF", "cancelled", "contracts", edited_by="extractor note", source_urls=["u1"],
           retrieval=grounded("NSF cancelled the contracts on 3 October 2026, the report said.", "u1"))
    b = ev(2, "NIH", "cut", "grants", source_urls=["u2"],
           retrieval=grounded("NIH cut the grants on 5 October 2026.", "u2"))
    f = FakeFacade([a, b], assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {})
    import app.services.wiley_bundle_supervisor as sup
    calls = []

    async def call(name, payload):
        calls.append([e["id"] for e in payload["events"]])
        return {"events": [{"id": e["id"], "membership": "in_window", "reason": "dated inside the window"}
                           for e in payload["events"]]}
    monkeypatch.setattr(sup, "_call_agent", call)
    out = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    assert calls == [[1, 2]] and out["in_window"] == 2 and out["marked"] == 2 and out["skipped_unchanged"] == 0
    assert f.rows[1]["retrieval"]["window_judge"]["membership"] == "in_window"
    assert f.rows[1]["retrieval"]["window_judge"]["text_hash"] == wee.event_text_hash(f.rows[1])
    # The same window again: nothing is sent.
    out2 = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    assert calls == [[1, 2]] and out2["skipped_unchanged"] == 2 and out2["events"] == 0
    # A reworded row is judged again; the other is still skipped.
    f.rows[2]["subject"] = "research grants"
    out3 = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    assert calls[-1] == [2] and out3["skipped_unchanged"] == 1 and out3["events"] == 1
    # A dry run (apply=False) records nothing, so a later real run still judges.
    f.rows[2]["subject"] = "all grants"
    out4 = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T], apply=False))
    assert out4["marked"] == 0 and "window_judge" in f.rows[1]["retrieval"]


def test_window_judge_merges_a_move_that_collides_with_an_existing_row(monkeypatch):
    """20 Oct 2026: four of 79 moves on wiley_pilot failed the stage on the
    dedupe key. The moved row is the same event as the key holder, so it is
    merged into it through the duplicate decision path."""
    holder = ev(1, "NSF", "cancelled", "contracts", event_date="2025-02-01", date_basis="stated",
                source_urls=["h"], retrieval=grounded("NSF cancelled the contracts on 1 February 2025.", "h"))
    mover = ev(2, "NSF", "cancelled", "contracts", event_date="2026-10-02", source_urls=["u2"],
               retrieval=grounded("NSF cancelled the contracts on 1 February 2025, the report said.", "u2"))
    f = FakeFacade([holder, mover], assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {})
    import app.services.wiley_bundle_supervisor as sup

    async def call(name, payload):
        return {"events": [{"id": e["id"], "membership": "historical" if e["id"] == 2 else "in_window",
                            "occurrence_date": "2025-02-01", "reason": "February 2025"} for e in payload["events"]]}
    monkeypatch.setattr(sup, "_call_agent", call)
    real_exec = f._execute_with_rollback

    class UniqueViolation(Exception):
        pass

    def exec_(stmt, params=None, operation_name="query"):
        sql = " ".join(str(stmt).split())
        if sql.startswith("UPDATE extracted_events SET event_date") and int(params["id"]) == 2:
            raise UniqueViolation('duplicate key value violates unique constraint "uq_extracted_events_dedupe"')
        return real_exec(stmt, params, operation_name)
    monkeypatch.setattr(f, "_execute_with_rollback", exec_)
    out = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    assert out["apply_failed"] == 0 and out["merged_on_collision"] == 1 and out["applied"] == 0
    assert f.rows[2]["merged_into"] == 1 and f.rows[2]["include_in_deck"] is False
    (dec,) = [d for d in f.payload["duplicate_review"].values() if d.get("decided_by") == "window judge"]
    assert dec["decision"] == "same" and dec["kept"] == 1 and dec["other"] == 2


def test_window_judge_asks_once_more_for_rows_the_model_left_out(monkeypatch):
    """20 Oct 2026: 3 of 2,597 rows came back without a verdict and failed the
    stage. Such rows are sent again once, in a batch of their own."""
    rows = [ev(i, "NSF", "cancelled", f"contracts {i}", source_urls=[f"u{i}"],
               retrieval=grounded(f"NSF cancelled the contracts {i} on 3 October 2026.", f"u{i}")) for i in (1, 2, 3)]
    f = FakeFacade(rows, assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {})
    import app.services.wiley_bundle_supervisor as sup
    calls = []

    async def call(name, payload):
        ids = [e["id"] for e in payload["events"]]
        calls.append(ids)
        # The first answer leaves row 2 out; the retry answers it.
        answer = [e for e in payload["events"] if not (len(calls) == 1 and e["id"] == 2)]
        return {"events": [{"id": e["id"], "membership": "in_window", "reason": "dated inside"} for e in answer]}
    monkeypatch.setattr(sup, "_call_agent", call)
    out = asyncio.run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    assert calls == [[1, 2, 3], [2]] and out["retried_rows"] == 1
    assert out["missing_verdicts"] == 0 and out["in_window"] == 3 and out["marked"] == 3


def test_a_missing_ruling_after_the_retry_is_a_limit_not_a_stage_failure():
    """20 Oct 2026: one reconcile group and three window rows without a
    verdict failed a five-hour judges stage. They are named limits now; an
    error, a failed batch or a failed apply still fails the stage."""
    assert not wee._stage_failed({"in_window": 3, "failed_batches": 0, "missing_verdicts": 3})
    assert wee.stage_limits({"in_window": 3, "missing_verdicts": 3}) == \
        ["3 rows without a window ruling after the retry; left as they are"]
    assert not wee._stage_failed({"Quantum Advantage": {"records": 7, "unjudged": 1}})
    assert wee.stage_limits({"Quantum Advantage": {"records": 7, "unjudged": 1}}) == \
        ["Quantum Advantage: 1 groups without a judge verdict after the retry; left as they are"]
    assert wee._stage_failed({"in_window": 3, "failed_batches": 1})
    assert wee._stage_failed({"Quantum Advantage": {"apply_failed": 1}})
    assert wee.stage_limits({"in_window": 3}) == []
