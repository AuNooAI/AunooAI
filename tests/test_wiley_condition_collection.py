"""Tests for app/services/wiley_condition_collection.py (plan Step 9.4).

Everything runs against an in-memory store and a fake Jev call: no database
writes, no paid model calls.
"""
import asyncio
import importlib.util
import os
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest

from app.collectors.query_expression import And, Or, parse_expression
from app.services import wiley_condition_collection as wcc


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

def _protocol(version=1, conditions=None, current=("Quantum Computing",), sisters=(), start="2026-07-01"):
    return {
        "topic": "Quantum", "scenario_key": "s1", "scenario_name": "Quantum advantage by 2027",
        "version": version, "claim": "A quantum computer beats classical on a useful task by 2027",
        "window": {"start": start, "as_of": "2026-10-01"},
        "conditions": conditions if conditions is not None else [
            {"id": "c1.s1", "component_id": "c1", "intent": "support", "text": "A vendor shows advantage",
             "queries": ["IBM quantum advantage demonstration", "Google quantum supremacy useful task",
                         "quantum advantage chemistry simulation"]},
            {"id": "c1.x1", "component_id": "c1", "intent": "challenge", "text": "Classical simulation catches up",
             "queries": ["classical simulation beats quantum", "tensor network quantum claim refuted",
                         "quantum advantage claim disputed"]},
        ],
        "source_topics": [{"topic": t, "reason": "overlap"} for t in sisters],
        "source_topics_review": {"current": list(current), "proposed": []},
    }


class FakeStore:
    def __init__(self, protocols, topics=("Quantum Computing", "Semiconductors")):
        self._protocols = protocols
        self.topics = set(topics)
        self.groups = {}       # id -> {name, topic, is_active}
        self.keywords = {}     # id -> {group_id, keyword}
        self.mapping = []      # rows
        self.kam = []          # {article_uri, keyword_ids, group_id, detected_at, relevance_status}
        self.articles = {}     # uri -> article dict
        self.texts = {}
        self.admissions = {}   # (cadence, period, topic, uri) -> {reason, retrieval}
        self.jev = {}
        self.calls = []
        self.locked = False     # True: someone else holds the period lock
        self.fail_upsert = set()  # condition ids whose mapping write raises
        self.fail_admit = set()   # uris whose admission raises
        self._ids = iter(range(1, 10_000))

    @contextmanager
    def lock(self, cadence, period_label):
        yield not self.locked

    def protocols(self, cadence, period_label):
        return self._protocols

    def known_topics(self):
        return set(self.topics)

    def find_group(self, name):
        for gid, g in self.groups.items():
            if g["name"] == name:
                return {"id": gid, **g}
        return None

    def create_group(self, name, topic, intent):
        assert name not in {g["name"] for g in self.groups.values()}
        gid = next(self._ids)
        self.groups[gid] = {"name": name, "topic": topic, "is_active": True, "providers": wcc.GROUP_PROVIDERS,
                            "paused_by_module": False}
        self.calls.append(("create_group", name, topic))
        return gid

    def set_group_active(self, gid, active):
        self.groups[gid]["is_active"] = active
        self.groups[gid]["paused_by_module"] = not active

    def paused_by_module(self, gid):
        return self.groups[gid].get("paused_by_module", False)

    def keyword_by_id(self, kid):
        k = self.keywords.get(kid)
        return {"id": kid, **k} if k else None

    def keyword_id(self, gid, kw):
        return next((k for k, v in self.keywords.items() if v["group_id"] == gid and v["keyword"] == kw), None)

    def add_keyword(self, gid, kw):
        assert self.keyword_id(gid, kw) is None
        kid = next(self._ids)
        self.keywords[kid] = {"group_id": gid, "keyword": kw}
        return kid

    def delete_keyword(self, kid):
        self.keywords.pop(kid)

    def group_keyword_count(self, gid):
        return sum(1 for v in self.keywords.values() if v["group_id"] == gid)

    def mapping_rows(self, cadence=None, period_label=None, active_only=False):
        return [dict(r) for r in self.mapping
                if (cadence is None or r["cadence"] == cadence)
                and (period_label is None or r["period_label"] == period_label)
                and (r["active"] or not active_only)]

    def active_periods(self):
        return sorted({(r["cadence"], r["period_label"]) for r in self.mapping if r["active"]})

    def upsert_mapping(self, row):
        if row["condition_id"] in self.fail_upsert:
            raise RuntimeError("write failed")
        row = {"hand_change": None, **row}
        key = wcc._row_key(row)
        for r in self.mapping:
            if r["cadence"] == row["cadence"] and r["period_label"] == row["period_label"] and wcc._row_key(r) == key:
                r.update(row, active=True)
                return "updated"
        self.mapping.append({**row, "id": next(self._ids), "active": True,
                             "created_at": "2026-10-01 00:00:00+00", "deactivated_at": None})
        return "inserted"

    def update_mapping_version(self, mapping_id, version):
        # The real constraint includes protocol_version: a clash would raise.
        row = next(r for r in self.mapping if r["id"] == mapping_id)
        assert not any(r is not row and wcc._row_key(r) == wcc._row_key({**row, "protocol_version": version})
                       for r in self.mapping)
        row["protocol_version"] = version

    def record_sweep(self, cadence, period_label, record):
        self.sweeps = getattr(self, "sweeps", []) + [record]

    def deactivate_mappings(self, ids):
        for r in self.mapping:
            if r["id"] in ids:
                r["active"] = False
                r["deactivated_at"] = datetime.now(timezone.utc)

    def keyword_in_use(self, kid):
        return any(r["active"] and r["keyword_id"] == kid for r in self.mapping)

    def matches(self, cadence, period_label):
        out = []
        recent = datetime.now(timezone.utc) - timedelta(days=wcc.RECENTLY_DEACTIVATED_DAYS)
        for m in self.mapping:
            if m["cadence"] != cadence or m["period_label"] != period_label:
                continue
            if not m["active"] and not (m.get("deactivated_at") and m["deactivated_at"] >= recent):
                continue
            for k in self.kam:
                if k["group_id"] == m["group_id"] and str(m["keyword_id"]) in k["keyword_ids"].split(","):
                    a = self.articles[k["article_uri"]]
                    kw = (self.keywords.get(m["keyword_id"]) or {}).get("keyword") or m["keyword"]
                    out.append({"mapping_id": m["id"], "wiley_topic": m["wiley_topic"],
                                "source_topic": m["source_topic"], "scenario_key": m["scenario_key"],
                                "condition_id": m["condition_id"], "intent": m["intent"], "keyword": kw,
                                "keyword_id": m["keyword_id"], "group_id": m["group_id"],
                                "protocol_version": m["protocol_version"], "mapping_active": m["active"],
                                "uri": k["article_uri"], "detected_at": k["detected_at"],
                                "relevance_status": k["relevance_status"], **a})
        return out

    def admitted(self, cadence, period_label):
        return {(t, u) for (c, p, t, u) in self.admissions if c == cadence and p == period_label}

    def article_texts(self, uris):
        return {u: self.texts.get(u, "") for u in uris}

    def admit(self, cadence, period_label, wiley_topic, uri, *, reason, retrieval):
        if uri in self.fail_admit:
            raise RuntimeError("insert failed")
        key = (cadence, period_label, wiley_topic, uri)
        if key in self.admissions:
            return False
        self.admissions[key] = {"reason": reason, "retrieval": retrieval}
        return True

    def jev_cache_get(self, key):
        return self.jev.get(key)

    def jev_cache_put(self, key, question, result):
        self.jev[key] = result


def _sync(store, **kw):
    return wcc.sync_condition_keywords_blocking("quarterly", "2026-Q4", store=store, **kw)


def _add_article(store, uri, cond_id, intent="support", pub="2026-08-10", status="filtered_relevance",
                 detected="2026-10-05 10:00:00+02", source_topic="Quantum Computing"):
    row = next(r for r in store.mapping if r["condition_id"] == cond_id and r["active"]
               and r["source_topic"] == source_topic)
    store.articles[uri] = {"title": f"Title {uri}", "summary": f"Summary {uri}", "topic": source_topic,
                           "publication_date": pub, "news_source": "example.com",
                           "ingest_status": "filtered_relevance" if status == "filtered_relevance" else "approved"}
    store.texts[uri] = f"Body of {uri}"
    existing = next((k for k in store.kam if k["article_uri"] == uri and k["group_id"] == row["group_id"]), None)
    if existing:
        existing["keyword_ids"] += f",{row['keyword_id']}"
    else:
        store.kam.append({"article_uri": uri, "keyword_ids": str(row["keyword_id"]), "group_id": row["group_id"],
                          "detected_at": detected, "relevance_status": status})


def _labeller(labels):
    """A screen function returning a fixed label per article uri."""
    def screen(jev, protocol, condition, hit):
        lab = labels.get((hit["uri"], condition["id"]), labels.get(hit["uri"], "irrelevant"))
        if lab == "unscreened":
            return {"label": "unscreened", "error": "Jev down", "cached": False}
        return {"label": lab, "p": {lab: 0.9}, "cached": False, "error": None}
    return screen


# ---------------------------------------------------------------------------
# Conditions to keywords
# ---------------------------------------------------------------------------

def test_query_term_strips_operators_quotes_and_stop_words():
    assert wcc.query_term('"quantum advantage" OR (IBM, -hype)') == "quantum advantage IBM hype"
    assert wcc.query_term("the rise of the logical qubit and its error correction milestone") == \
        "rise logical qubit error"  # four words at most
    assert wcc.query_term("quantum") is None  # one common word collects everything
    assert wcc.query_term("NISQ") == "NISQ"   # acronyms are distinctive
    assert wcc.query_term("AND OR NOT") is None


def test_condition_keyword_respects_newsfirehose_limits():
    cond = {"queries": [f"term{i} quantum advantage word{i} extra" for i in range(12)], "text": "x y"}
    kw = wcc.condition_keyword(cond)
    terms = kw.split(" OR ")
    assert len(terms) == wcc.MAX_OR_TERMS
    assert all(2 <= len(t.split()) <= wcc.MAX_WORDS_PER_TERM for t in terms)
    # The shared parser reads it as an OR of AND terms, which is what
    # NewsFirehose and the other collectors are sent.
    root = parse_expression(kw).root
    assert isinstance(root, Or) and all(isinstance(c, And) for c in root.children)


def test_condition_keyword_dedupes_and_falls_back_to_condition_text():
    kw = wcc.condition_keyword({"queries": ["IBM quantum advantage", "ibm QUANTUM advantage", "of the"],
                                "text": "ignored"})
    assert kw == "IBM quantum advantage"
    assert wcc.condition_keyword({"queries": ["quantum", "the"], "text": "Classical simulation catches up"}) == \
        "Classical simulation catches up"
    assert wcc.condition_keyword({"queries": [], "text": "the"}) is None


def test_source_topics_current_plus_included_sisters_and_legacy_shape():
    p = _protocol(current=("Quantum Computing",), sisters=("Semiconductors",))
    assert wcc.protocol_source_topics(p) == ["Quantum Computing", "Semiconductors"]
    legacy = {"topic": "Quantum", "source_topics": {"current": ["Quantum Computing"], "proposed": [
        {"topic": "Semiconductors", "include": True}, {"topic": "Biotech", "include": False}]}}
    assert wcc.protocol_source_topics(legacy) == ["Quantum Computing", "Semiconductors"]
    assert wcc.protocol_source_topics({"topic": "Quantum"}) == ["Quantum"]


def test_plan_rows_one_per_condition_and_source_topic_and_skips_unknown_topics():
    p = _protocol(current=("Quantum Computing", "Semiconductors", "Not A Topic"))
    rows, skipped = wcc.plan_rows({"Quantum": {"Quantum advantage by 2027": p}}, "quarterly", "2026-Q4",
                                  {"Quantum Computing", "Semiconductors"})
    assert len(rows) == 4  # 2 conditions x 2 real source topics
    assert {r["intent"] for r in rows} == {"support", "challenge"}
    assert any(s.get("source_topic") == "Not A Topic" for s in skipped)


# ---------------------------------------------------------------------------
# Sync
# ---------------------------------------------------------------------------

def test_sync_creates_one_group_per_source_topic_and_intent_with_source_topic():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol(
        current=("Quantum Computing", "Semiconductors"))}})
    out = _sync(store)
    assert out["groups_created"] == 4 and out["keywords_added"] == 4 and out["mappings_inserted"] == 4
    names = {g["name"]: g["topic"] for g in store.groups.values()}
    assert names == {
        "Wiley evidence watch (support): Quantum Computing": "Quantum Computing",
        "Wiley evidence watch (challenge): Quantum Computing": "Quantum Computing",
        "Wiley evidence watch (support): Semiconductors": "Semiconductors",
        "Wiley evidence watch (challenge): Semiconductors": "Semiconductors",
    }
    for r in store.mapping:
        assert store.keywords[r["keyword_id"]]["keyword"] == r["keyword"]
        assert store.groups[r["group_id"]]["topic"] == r["source_topic"]
        assert r["intent"] in store.groups[r["group_id"]]["name"]


def test_sync_is_idempotent():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    _sync(store)
    before = (dict(store.groups), dict(store.keywords), len(store.mapping))
    out = _sync(store)
    assert out["groups_created"] == 0 and out["keywords_added"] == 0 and out["deactivated"] == 0
    assert out["mappings_updated"] == 2 and out["mappings_inserted"] == 0
    assert (dict(store.groups), dict(store.keywords), len(store.mapping)) == before


def test_new_protocol_version_deactivates_old_rows_and_removes_unused_keywords():
    v1 = _protocol(version=1)
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": v1}})
    _sync(store)
    old_support_kid = next(r["keyword_id"] for r in store.mapping if r["condition_id"] == "c1.s1")
    old_challenge_kid = next(r["keyword_id"] for r in store.mapping if r["condition_id"] == "c1.x1")
    # Version 2 rewrites the support condition and keeps the challenge one as is.
    v2 = _protocol(version=2)
    v2["conditions"][0] = {"id": "c1.s1", "component_id": "c1", "intent": "support", "text": "Error correction",
                           "queries": ["logical qubit error correction", "fault tolerant quantum milestone",
                                       "below threshold surface code"]}
    store._protocols = {"Quantum": {"Quantum advantage by 2027": v2}}
    old_challenge_row = next(r["id"] for r in store.mapping if r["condition_id"] == "c1.x1")
    out = _sync(store)
    # Only the rewritten condition gets a new row; the unchanged one moves
    # its version in place.
    assert out["deactivated"] == 1 and out["keywords_removed"] == 1 and out["keywords_added"] == 1
    assert out["mappings_inserted"] == 1 and out["mappings_updated"] == 1
    active = [r for r in store.mapping if r["active"]]
    assert {r["protocol_version"] for r in active} == {2} and len(store.mapping) == 3
    assert all(not r["active"] for r in store.mapping if r["protocol_version"] == 1)
    assert old_support_kid not in store.keywords          # no longer watched
    assert old_challenge_kid in store.keywords            # v2 still uses it
    x = next(r for r in active if r["condition_id"] == "c1.x1")
    assert x["keyword_id"] == old_challenge_kid and x["id"] == old_challenge_row


def test_weekly_window_moves_keep_one_row_per_condition_and_count_each_hit_once():
    """A window advance changes only as_of. The mapping must not gain a
    copy per week, and the sweep must not see a hit twice."""
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol(version=1)}})
    _sync(store)
    _add_article(store, "u1", "c1.s1", pub="2026-10-01")
    for v in (2, 3, 4):
        store._protocols = {"Quantum": {"Quantum advantage by 2027": _protocol(version=v)}}
        out = _sync(store)
        assert out["mappings_inserted"] == 0 and out["deactivated"] == 0 and out["mappings_updated"] == 2
    assert len(store.mapping) == 2 and {r["protocol_version"] for r in store.mapping} == {4}
    res = wcc.sweep_condition_hits_blocking("quarterly", "2026-Q4", as_of=date(2026, 10, 19), store=store,
                                            jev=object(), screen=lambda j, p, c, h: {"label": "supports"})
    assert res["matches"] == 1 and res["admitted"] == 1


def test_dropped_source_topic_pauses_its_empty_groups():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol(
        current=("Quantum Computing", "Semiconductors"))}})
    _sync(store)
    store._protocols = {"Quantum": {"Quantum advantage by 2027": _protocol(version=2)}}
    out = _sync(store)
    assert out["groups_paused"] == 2
    paused = {g["name"] for g in store.groups.values() if not g["is_active"]}
    assert paused == {"Wiley evidence watch (support): Semiconductors",
                      "Wiley evidence watch (challenge): Semiconductors"}
    # Bringing the topic back resumes the group rather than creating another.
    store._protocols = {"Quantum": {"Quantum advantage by 2027": _protocol(
        version=3, current=("Quantum Computing", "Semiconductors"))}}
    out = _sync(store)
    assert out["groups_created"] == 0 and out["groups_resumed"] == 2


def test_keyword_shared_by_two_periods_survives_retiring_one():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    wcc.sync_condition_keywords_blocking("quarterly", "2026-Q4", store=store)
    wcc.sync_condition_keywords_blocking("quarterly", "2027-Q1", store=store)
    assert len(store.keywords) == 2 and len(store.mapping) == 4
    out = wcc.retire_period_blocking("quarterly", "2026-Q4", store=store)
    assert out["deactivated"] == 2 and out["keywords_removed"] == 0
    out = wcc.retire_period_blocking("quarterly", "2027-Q1", store=store)
    assert out["keywords_removed"] == 2 and out["groups_paused"] == 2


def test_groups_collect_from_newsfirehose_only():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    _sync(store)
    assert all(g["providers"] == ["newsfirehose"] for g in store.groups.values())


def test_group_paused_by_hand_stays_paused_and_is_reported():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    _sync(store)
    gid = next(g for g, v in store.groups.items() if "(support)" in v["name"])
    store.groups[gid]["is_active"] = False  # a person paused it in the UI
    v2 = _protocol(version=2)
    v2["conditions"][0]["queries"] = ["logical qubit error correction"]
    store._protocols = {"Quantum": {"Quantum advantage by 2027": v2}}
    out = _sync(store)
    assert store.groups[gid]["is_active"] is False and out["groups_resumed"] == 0
    assert any(s.get("reason") == "paused by hand" and s.get("group_id") == gid for s in out["skipped"])
    # The support condition's old row stays as it was; nothing was added to the paused group.
    assert any(r["active"] and r["condition_id"] == "c1.s1" and r["protocol_version"] == 1 for r in store.mapping)
    assert sum(1 for k in store.keywords.values() if k["group_id"] == gid) == 1


def test_keyword_removed_by_hand_is_not_added_back():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    _sync(store)
    row = next(r for r in store.mapping if r["condition_id"] == "c1.s1")
    store.delete_keyword(row["keyword_id"])  # a person deleted it
    out = _sync(store)
    assert out["keywords_added"] == 0 and out["status"] == "ok"
    assert [h["change"] for h in out["hand_changes"]] == [wcc.HAND_REMOVED]
    # A weekly window move (new version, same conditions) keeps honouring it.
    store._protocols = {"Quantum": {"Quantum advantage by 2027": _protocol(version=2)}}
    out = _sync(store)
    assert out["keywords_added"] == 0 and [h["change"] for h in out["hand_changes"]] == [wcc.HAND_REMOVED]
    assert not any(k["keyword"] == row["keyword"] for k in store.keywords.values())


def test_keyword_edited_by_hand_is_kept_swept_and_left_on_retire():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    _sync(store)
    row = next(r for r in store.mapping if r["condition_id"] == "c1.s1")
    kid = row["keyword_id"]
    store.keywords[kid]["keyword"] = "IBM quantum advantage"  # a person edited it
    out = _sync(store)
    assert out["keywords_added"] == 0 and [h["change"] for h in out["hand_changes"]] == [wcc.HAND_EDITED]
    assert store.keywords[kid]["keyword"] == "IBM quantum advantage"
    _add_article(store, "u1", "c1.s1")
    _sweep(store, {"u1": "supports"})
    r = store.admissions[("quarterly", "2026-Q4", "Quantum", "u1")]["retrieval"]
    assert r["keyword_id"] == kid and r["keyword"] == "IBM quantum advantage"
    out = wcc.retire_period_blocking("quarterly", "2026-Q4", store=store)
    assert kid in store.keywords and out["left_by_hand"][0]["keyword_id"] == kid


def test_failed_new_row_keeps_the_old_row_watching():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    _sync(store)
    old = next(r for r in store.mapping if r["condition_id"] == "c1.s1")
    v2 = _protocol(version=2)
    v2["conditions"][0]["queries"] = ["logical qubit error correction"]
    store._protocols = {"Quantum": {"Quantum advantage by 2027": v2}}
    store.fail_upsert.add("c1.s1")
    out = _sync(store)
    assert out["status"] == "partial" and out["errors"][0]["condition_id"] == "c1.s1"
    assert old["active"] and old["keyword_id"] in store.keywords
    # The unchanged challenge condition moved to version 2 in place.
    xs = [r for r in store.mapping if r["condition_id"] == "c1.x1"]
    assert len(xs) == 1 and xs[0]["active"] and xs[0]["protocol_version"] == 2


def test_retire_replaced_periods_only_when_a_newer_period_of_the_cadence_is_active():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    wcc.sync_condition_keywords_blocking("quarterly", "2026-Q3", store=store)
    wcc.sync_condition_keywords_blocking("quarterly", "2026-Q4", store=store)
    # No active quarterly period read: nothing is retired.
    assert wcc.retire_replaced_periods_blocking([("monthly", "2026-10")], store=store) == []
    out = wcc.retire_replaced_periods_blocking([("quarterly", "2026-Q4")], store=store)
    assert [o["period_label"] for o in out] == ["2026-Q3"] and out[0]["status"] == "ok"
    assert store.active_periods() == [("quarterly", "2026-Q4")]


def test_dry_run_writes_nothing():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    out = _sync(store, dry_run=True)
    assert out["mappings_inserted"] == 2 and len(out["groups"]) == 2
    assert not store.groups and not store.keywords and not store.mapping


# ---------------------------------------------------------------------------
# Sweep
# ---------------------------------------------------------------------------

def _swept_store():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    _sync(store)
    return store


def _sweep(store, labels, **kw):
    return wcc.sweep_condition_hits_blocking("quarterly", "2026-Q4", as_of=date(2026, 10, 19), store=store,
                                             jev=object(), screen=_labeller(labels), **kw)


def test_sweep_admits_both_directions_with_provenance_including_gate_rejects():
    store = _swept_store()
    _add_article(store, "u-sup", "c1.s1", status="filtered_relevance")
    _add_article(store, "u-chal", "c1.x1", status="approved")
    _add_article(store, "u-noise", "c1.s1")
    out = _sweep(store, {"u-sup": "supports", "u-chal": "challenges", "u-noise": "neutral"})
    assert out["admitted"] == 2 and out["rejected"] == 1 and out["status"] == "ok"
    sup = store.admissions[("quarterly", "2026-Q4", "Quantum", "u-sup")]
    r = sup["retrieval"]
    assert r["kind"] == "condition_keyword" and r["condition_id"] == "c1.s1" and r["intent"] == "support"
    assert r["keyword"] == next(m["keyword"] for m in store.mapping if m["condition_id"] == "c1.s1")
    assert r["relevance_status"] == "filtered_relevance" and r["ingest_status"] == "filtered_relevance"
    assert r["screen"]["label"] == "supports" and r["protocol_version"] == 1
    assert r["window"] == {"start": "2026-07-01", "as_of": "2026-10-19"}
    # Found on 5 Oct, after the protocol window's as_of of 1 Oct.
    assert r["retrospective"] is True
    chal = store.admissions[("quarterly", "2026-Q4", "Quantum", "u-chal")]["retrieval"]
    assert chal["intent"] == "challenge" and chal["screen"]["label"] == "challenges"


def test_intent_is_provenance_only_a_challenge_keyword_can_find_support():
    store = _swept_store()
    _add_article(store, "u1", "c1.x1")
    out = _sweep(store, {"u1": "supports"})
    r = store.admissions[("quarterly", "2026-Q4", "Quantum", "u1")]["retrieval"]
    assert out["admitted"] == 1 and r["intent"] == "challenge" and r["screen"]["label"] == "supports"


def test_sweep_respects_window_and_skips_already_admitted():
    store = _swept_store()
    _add_article(store, "u-old", "c1.s1", pub="2026-06-01")      # before the forecast
    _add_article(store, "u-future", "c1.s1", pub="2026-11-01")   # after as_of
    _add_article(store, "u-done", "c1.s1")
    store.admissions[("quarterly", "2026-Q4", "Quantum", "u-done")] = {"reason": "directed", "retrieval": {}}
    out = _sweep(store, {"u-old": "supports", "u-future": "supports", "u-done": "supports"})
    assert out["admitted"] == 0 and out["already_admitted"] == 1 and out["pairs"] == 0
    assert store.admissions[("quarterly", "2026-Q4", "Quantum", "u-done")]["reason"] == "directed"


def test_article_matching_two_conditions_is_admitted_once_with_both_hits():
    store = _swept_store()
    _add_article(store, "u1", "c1.s1")
    _add_article(store, "u1", "c1.x1")
    out = _sweep(store, {("u1", "c1.s1"): "neutral", ("u1", "c1.x1"): "challenges"})
    assert out["admitted"] == 1 and out["pairs"] == 2
    r = store.admissions[("quarterly", "2026-Q4", "Quantum", "u1")]["retrieval"]
    assert r["condition_id"] == "c1.x1" and [h["condition_id"] for h in r["hits"]] == ["c1.x1"]


def test_jev_failure_never_admits_and_holds_hits_until_the_outage_rule_stops_calls():
    store = _swept_store()
    for i in range(25):
        _add_article(store, f"u{i:02d}", "c1.s1")
    out = _sweep(store, {f"u{i:02d}": "unscreened" for i in range(25)})
    # 20 failed calls trip the rule; the other 5 are not asked at all.
    assert out["admitted"] == 0 and not store.admissions
    assert out["held_jev_error"] == 20 and out["held_jev_outage"] == 5
    assert out["status"] == "jev_outage" and out["rejected"] == 0


def test_one_jev_failure_holds_that_hit_and_the_next_sweep_admits_it():
    store = _swept_store()
    _add_article(store, "u-ok", "c1.s1")
    _add_article(store, "u-err", "c1.s1")
    out = _sweep(store, {"u-ok": "supports", "u-err": "unscreened"})
    assert out["admitted"] == 1 and out["held_jev_error"] == 1 and out["status"] == "jev_errors"
    assert ("quarterly", "2026-Q4", "Quantum", "u-err") not in store.admissions
    out = _sweep(store, {"u-err": "supports"})
    assert out["admitted"] == 1 and out["status"] == "ok"


def test_rows_deactivated_long_ago_are_not_swept():
    store = _swept_store()
    _add_article(store, "u1", "c1.s1")
    store.deactivate_mappings([r["id"] for r in store.mapping])
    for r in store.mapping:
        r["deactivated_at"] = datetime.now(timezone.utc) - timedelta(days=wcc.RECENTLY_DEACTIVATED_DAYS + 1)
    out = _sweep(store, {"u1": "supports"})
    assert out["matches"] == 0 and out["admitted"] == 0


def test_hits_of_a_just_replaced_keyword_are_still_swept():
    store = _swept_store()
    _add_article(store, "u-old-kw", "c1.s1")
    v2 = _protocol(version=2)
    v2["conditions"][0]["queries"] = ["logical qubit error correction"]
    store._protocols = {"Quantum": {"Quantum advantage by 2027": v2}}
    _sync(store)
    out = _sweep(store, {"u-old-kw": "supports"})
    assert out["admitted"] == 1


def test_undated_matches_are_counted_not_dropped():
    store = _swept_store()
    _add_article(store, "u-nodate", "c1.s1", pub=None)
    _add_article(store, "u-junk", "c1.s1", pub="sometime last week")
    _add_article(store, "u-ok", "c1.s1")
    out = _sweep(store, {"u-ok": "supports", "u-nodate": "supports", "u-junk": "supports"})
    assert out["no_publication_date"] == 2 and out["admitted"] == 1


def test_retrospective_compares_find_time_with_window_as_of():
    assert wcc._retrospective("2026-10-05 10:00:00+02", date(2026, 10, 19)) is False
    assert wcc._retrospective("2026-10-20 10:00:00+02", date(2026, 10, 19)) is True
    assert wcc._retrospective(None, date(2026, 10, 19)) is None
    assert wcc._retrospective("2026-10-05", None) is None


def test_failed_admission_makes_the_sweep_partial():
    store = _swept_store()
    _add_article(store, "u1", "c1.s1")
    _add_article(store, "u2", "c1.s1")
    store.fail_admit.add("u2")
    out = _sweep(store, {"u1": "supports", "u2": "supports"})
    assert out["admitted"] == 1 and out["status"] == "partial" and out["errors"][0]["uri"] == "u2"


def test_locked_period_is_skipped_by_sync_sweep_and_retire():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    store.locked = True
    assert _sync(store)["status"] == "locked" and not store.groups and not store.mapping
    assert _sweep(store, {})["status"] == "locked"
    assert wcc.retire_period_blocking("quarterly", "2026-Q4", store=store)["status"] == "locked"


def test_sweep_uses_builder3_jev_cache_and_screen_without_repeat_calls():
    pytest.importorskip("app.services.wiley_evidence_search")
    from app.services.wiley_evidence_search import JevCache
    store = _swept_store()
    _add_article(store, "u1", "c1.x1")
    calls = []

    def fake_call(state, questions, use_case):
        calls.append(use_case)
        return {"answers": {"bearing": {"choice": "challenges",
                                        "probabilities": {"challenges": 0.8, "supports": 0.1, "neutral": 0.05,
                                                          "irrelevant": 0.05}}}}

    jev = JevCache(store, call=fake_call)
    out = wcc.sweep_condition_hits_blocking("quarterly", "2026-Q4", as_of=date(2026, 10, 19), store=store, jev=jev)
    assert out["admitted"] == 1 and len(calls) == 1
    # A second sweep with the admission removed asks Jev nothing new.
    store.admissions.clear()
    jev2 = JevCache(store, call=fake_call)
    out = wcc.sweep_condition_hits_blocking("quarterly", "2026-Q4", as_of=date(2026, 10, 19), store=store, jev=jev2)
    assert out["admitted"] == 1 and len(calls) == 1 and jev2.hits == 1


def test_sweep_never_touches_the_ingest_gate():
    """The module has no code path that writes articles or match statuses."""
    src = open(wcc.__file__).read().lower()
    for forbidden in ("update articles", "update keyword_article_matches", "ingest_status =",
                      "relevance_status =", "process_articles_batch"):
        assert forbidden not in src


def test_no_protocols_is_reported_not_an_error():
    store = FakeStore({})
    out = _sweep(store, {})
    assert out["status"] == "no_protocols"


def test_async_entry_points_run():
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()}})
    out = asyncio.run(wcc.sync_condition_keywords("quarterly", "2026-Q4", store=store))
    assert out["mappings_inserted"] == 2
    out = asyncio.run(wcc.sweep_condition_hits("quarterly", "2026-Q4", store=store, jev=object(),
                                               screen=_labeller({}), as_of=date(2026, 10, 19)))
    assert out["status"] == "ok"


# ---------------------------------------------------------------------------
# Migration
# ---------------------------------------------------------------------------

def test_migration_ev_004_chain_and_columns():
    path = os.path.join(os.path.dirname(__file__), "..", "alembic", "versions", "ev_004_condition_keywords.py")
    spec = importlib.util.spec_from_file_location("ev_004", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "ev_004_condition_keywords"
    assert mod.down_revision == "ev_003_evidence_integrity"
    src = open(path).read()
    for col in ("cadence", "period_label", "wiley_topic", "source_topic", "scenario_key", "condition_id",
                "intent", "keyword_id", '"keyword"', "protocol_version", "created_at", "active"):
        assert col in src, col


# ---------------------------------------------------------------------------
# Monitor wiring (the weekly job runs the sweep, then the sync, then the job)
# ---------------------------------------------------------------------------

from datetime import datetime as _dt  # noqa: E402

from app.tasks import wiley_evidence_monitor as mon  # noqa: E402

_NOW = _dt(2026, 10, 19, 9, 0, tzinfo=timezone.utc)
_PERIOD = {"cadence": "quarterly", "period_label": "2026-Q4", "topics": ["Quantum"], "all_topics": True}


class _MonStore:
    def payload(self, cadence, period_label):
        return {}

    def protocols(self, cadence, period_label):
        return []

    def set_payload_section(self, *a):
        pass


class _Lock:
    def __init__(self, cadence, period_label):
        pass

    def acquire(self):
        return True

    def release(self):
        pass


class _Conds:
    def __init__(self, sweep_status="ok", sync_status="ok", log=None):
        self.log = log if log is not None else []
        self.sweep_status, self.sync_status = sweep_status, sync_status

    async def sweep(self, cadence, period_label, as_of, topics=None):
        self.log.append(("sweep", period_label, as_of, topics))
        return {"status": self.sweep_status}

    async def sync(self, cadence, period_label, topics=None):
        self.log.append(("sync", period_label, topics))
        return {"status": self.sync_status}

    async def retire_replaced(self, active):
        self.log.append(("retire", sorted(active)))
        return []


def _job(log):
    async def job(cadence, period_label, *, topics=None, as_of=None, new_run=False, store=None,
                  retrospective=None):
        log.append(("job", period_label))
        return {"run_id": "r1", "stages": {"protocols": {"status": "done"}}}
    return job


def _mon_once(conds, log):
    return asyncio.run(mon.run_once(store=_MonStore(), job=_job(log), periods=[_PERIOD], now=_NOW,
                                    lock_factory=_Lock, hand_run_check=lambda c, p: [],
                                    inputs_fn=lambda s, t: {"scenarios": [1], "forecast_date": date(2026, 9, 1)},
                                    conditions=conds))


def test_monitor_retires_then_sweeps_then_syncs_before_the_job():
    log = []
    res = _mon_once(_Conds(log=log), log)
    assert [x[0] for x in log] == ["retire", "sweep", "sync", "job"]
    assert log[0][1] == [("quarterly", "2026-Q4")] and log[1][2] == date(2026, 10, 19)
    assert res[0]["condition_collection"]["error"] is None and "error" not in res[0]


@pytest.mark.parametrize("sweep,sync", [("jev_errors", "ok"), ("ok", "partial"), ("jev_outage", "ok")])
def test_monitor_fails_the_period_when_sweep_or_sync_reports_errors(sweep, sync):
    log = []
    res = _mon_once(_Conds(sweep, sync, log), log)
    assert ("job", "2026-Q4") in log  # the job still runs
    assert "condition" in (res[0].get("error") or "")


def test_monitor_without_a_database_skips_condition_collection():
    log = []
    res = _mon_once(None, log)  # _MonStore has no db
    assert [x[0] for x in log] == ["job"] and "condition_collection" not in res[0]


# -- 19 Oct review, group C ---------------------------------------------------

def test_sweep_records_every_intake_decision_with_its_reason():
    """Finding 8: a screened-out or held hit keeps its reason after a restart."""
    store = _swept_store()
    _add_article(store, "u-sup", "c1.s1")
    _add_article(store, "u-neutral", "c1.x1")
    _add_article(store, "u-old", "c1.s1", pub="2026-01-02")
    _add_article(store, "u-jev", "c1.s1")
    out = _sweep(store, {"u-sup": "supports", "u-neutral": "neutral", "u-jev": "unscreened"})
    assert out["recorded"] is True and out["decisions_n"] == 4 and "decisions" not in out
    rec = store.sweeps[-1]
    by_uri = {d["uri"]: d for d in rec["decisions"]}
    assert by_uri["u-sup"]["decision"] == "screened_in" and by_uri["u-sup"]["admission"] == "admitted"
    assert by_uri["u-neutral"]["decision"] == "screened_out" and by_uri["u-neutral"]["label"] == "neutral"
    assert by_uri["u-old"]["decision"] == "out_of_window"
    assert by_uri["u-jev"]["decision"] == "held_jev_error"
    assert rec["admitted"] == 1 and rec["rejected"] == 1


def test_topics_outside_the_monitored_list_are_not_swept_and_their_keywords_stop():
    """Finding 22."""
    p_other = dict(_protocol(), topic="Other")
    store = FakeStore({"Quantum": {"Quantum advantage by 2027": _protocol()},
                       "Other": {"Other scenario": p_other}})
    _sync(store)
    assert {r["wiley_topic"] for r in store.mapping if r["active"]} == {"Quantum", "Other"}
    out = _sync(store, topics=["Quantum"])
    assert {r["wiley_topic"] for r in store.mapping if r["active"]} == {"Quantum"}
    assert out["deactivated"] == 2
    # Both topics watch the same keyword, and the Other row was deactivated
    # just now (still inside the recent-rows sweep). Only Quantum is swept.
    _add_article(store, "u1", "c1.s1")
    res = _sweep(store, {"u1": "supports"}, topics=["Quantum"])
    assert res["matches"] == 1 and res["admitted"] == 1
    assert {k[2] for k in store.admissions} == {"Quantum"}


def test_sweep_screens_a_stored_scraper_error_as_no_text():
    """A stored 'Error scraping article' message is not the article's text."""
    store = _swept_store()
    _add_article(store, "u-err", "c1.s1")
    store.texts["u-err"] = "Error scraping article: 403 Forbidden"
    seen = []

    def screen(jev, protocol, condition, hit):
        seen.append(hit["content"])
        return {"label": "neutral", "p": {"neutral": 0.9}, "cached": False, "error": None}
    wcc.sweep_condition_hits_blocking("quarterly", "2026-Q4", as_of=date(2026, 10, 19), store=store,
                                      jev=object(), screen=screen)
    assert seen == [""]


def test_condition_store_article_texts_drops_scraper_errors():
    store = wcc.ConditionStore(db=object())
    store._all = lambda sql, params=None: [{"uri": "a", "raw_markdown": "Error scraping article: timeout"},
                                           {"uri": "b", "raw_markdown": "  Real body  "}]
    assert store.article_texts(["a", "b"]) == {"a": "", "b": "Real body"}


def test_sweep_decisions_go_to_the_ledger_one_row_per_condition():
    """Review 3 finding 18: every intake decision is kept in
    wiley_evidence_ledger (no payload history that trims itself). An
    already-admitted hit is counted on its condition's row, not listed."""
    store = _swept_store()
    _add_article(store, "u-sup", "c1.s1")
    _sweep(store, {"u-sup": "supports"})
    out = _sweep(store, {"u-sup": "supports"})
    assert out["already_admitted"] == 1
    rec = store.sweeps[-1]
    assert rec["decisions"] == [] and rec["decisions_n"] == 1 and rec["already_admitted"] == 1

    class Es:
        rows = []

        def insert_ledger(self, row):
            self.rows.append(row)
            return len(self.rows)
    es = Es()
    cs = wcc.ConditionStore(db=object())
    cs.evidence_store = lambda: es
    # One row per watched condition: c1.s1 had the repeat, c1.x1 had no hit
    # at all and is recorded as zero_results, not left out.
    assert cs.record_sweep("quarterly", "2026-Q4", rec) == 2
    by_cond = {r["condition_id"]: r for r in es.rows}
    row = by_cond["c1.s1"]
    assert row["provider"] == "condition_keyword" and row["condition_id"] == "c1.s1"
    assert row["details"]["already_admitted_n"] == 1 and row["state"] == "succeeded"
    empty = by_cond["c1.x1"]
    assert empty["state"] == "zero_results" and empty["results_n"] == 0 and empty["intent"] == "challenge"
    assert empty["submitted_query"] and empty["scenario_name"] == "Quantum advantage by 2027"
    # The rows have exactly the columns the evidence search's insert writes.
    from app.services.wiley_evidence_search import DbStore
    assert set(row) == set(DbStore._LEDGER_COLS) and set(empty) == set(DbStore._LEDGER_COLS)


def test_rejected_and_held_hits_keep_their_uri_and_reason_in_the_ledger():
    store = _swept_store()
    _add_article(store, "u-sup", "c1.s1")
    _add_article(store, "u-noise", "c1.s1")
    _add_article(store, "u-old", "c1.x1", intent="challenge", pub="2026-01-02")
    _add_article(store, "u-held", "c1.x1", intent="challenge")
    _sweep(store, {"u-sup": "supports", "u-noise": "neutral", "u-held": "unscreened"})
    rows = {r["condition_id"]: r for r in wcc.sweep_ledger_rows("quarterly", "2026-Q4", store.sweeps[-1])}
    sup, chal = rows["c1.s1"], rows["c1.x1"]
    assert sup["admitted_n"] == 1 and sup["details"]["admitted_uris"] == ["u-sup"]
    assert sup["rejected_n"] == 1 and sup["details"]["rejected_reasons"]["screened_neutral"] == 1
    noise = next(d for d in sup["details"]["decisions"] if d["uri"] == "u-noise")
    assert noise["decision"] == "screened_out" and noise["label"] == "neutral" and noise["keyword"]
    # The out-of-window hit is named; the held one marks the row failed.
    by_uri = {d["uri"]: d["decision"] for d in chal["details"]["decisions"]}
    assert by_uri == {"u-old": "out_of_window", "u-held": "held_jev_error"}
    assert chal["state"] == "failed" and "1 hits held" in chal["error"]
    # Swept on 19 Oct, after the protocol window ended on 1 Oct.
    assert sup["retrospective"] is True
    assert sup["details"]["run_id"].startswith("condition_sweep:")


# -- Real SQL on a scratch database (finding 25) -----------------------------

_SCRATCH = os.environ.get("WILEY_SCRATCH_PG_URL")


@pytest.mark.skipif(not _SCRATCH, reason="set WILEY_SCRATCH_PG_URL to a scratch copy of the Wiley tables")
def test_condition_store_sql_on_a_scratch_database():
    """ConditionStore and the real facade against Postgres: sync (group
    insert, provider UPDATE, mapping upsert), the sweep's matches query and
    admission, the sweep record, a weekly window move (version updated in
    place) and retire (keyword delete, group pause).

    The database must hold only scratch data: the test empties its tables.
    Build one with the schema of keyword_groups, monitored_keywords,
    keyword_article_matches, articles, raw_articles, wiley_condition_keywords,
    wiley_condition_groups, wiley_evidence_protocols, wiley_article_admissions,
    wiley_evidence_ledger, jev_cache and forecast_bundle_synthesis from a site at ev_004 or later
    (pg_dump -s -t ...), and the vector extension."""
    import logging
    from sqlalchemy import create_engine, text
    from app.database_query_facade import DatabaseQueryFacade
    from app.services import wiley_evidence_search as wes

    engine = create_engine(_SCRATCH)
    assert engine.url.database.startswith("wiley_scratch"), "refusing to empty a database not named wiley_scratch*"

    class ScratchDb:
        def _temp_get_connection(self):
            return engine.connect()
    db = ScratchDb()
    db.facade = DatabaseQueryFacade(db, logging.getLogger("scratch"))
    with engine.begin() as c:
        c.execute(text("TRUNCATE keyword_article_matches, monitored_keywords, keyword_groups, raw_articles, "
                       "articles, wiley_condition_keywords, wiley_condition_groups, wiley_evidence_protocols, "
                       "wiley_article_admissions, wiley_evidence_ledger, jev_cache, forecast_bundle_synthesis "
                       "RESTART IDENTITY CASCADE"))
        c.execute(text("INSERT INTO articles (uri, title, summary, topic, publication_date, news_source, "
                       "ingest_status) VALUES ('https://s.example/1', 'IBM shows quantum advantage', 's', "
                       "'Quantum Computing', '2026-10-05', 's.example', 'filtered_relevance')"))
        c.execute(text("INSERT INTO raw_articles (uri, raw_markdown) VALUES ('https://s.example/1', 'Body text')"))

    store = wcc.ConditionStore(db)
    store.known_topics = lambda: {"Quantum Computing"}

    @contextmanager
    def no_site_lock(cadence, period_label):
        yield True
    store.lock = no_site_lock
    es = store.evidence_store()
    es._readable = "true"
    p = _protocol()
    for k in ("topic", "scenario_name", "scenario_key"):
        p.pop(k, None)
    es.insert_protocol({"cadence": "quarterly", "period_label": "2026-Q4", "topic": "Quantum",
                        "scenario_key": "s1", "scenario_name": "Quantum advantage by 2027", "protocol": p,
                        "created_by": "test", "check_result": {"verdict": "pass"}})

    out = wcc.sync_condition_keywords_blocking("quarterly", "2026-Q4", store=store)
    assert out["status"] == "ok" and out["mappings_inserted"] == 2 and out["groups_created"] == 2
    rows = store.mapping_rows("quarterly", "2026-Q4", active_only=True)
    sup = next(r for r in rows if r["condition_id"] == "c1.s1")
    with engine.connect() as c:
        g = c.execute(text("SELECT providers, provider, source FROM keyword_groups WHERE id = :g"),
                      {"g": sup["group_id"]}).mappings().one()
        assert json_loads(g["providers"]) == ["newsfirehose"] and g["provider"] == "newsfirehose"
        assert c.execute(text("SELECT count(*) FROM wiley_condition_groups")).scalar() == 2
    with engine.begin() as c:
        c.execute(text("INSERT INTO keyword_article_matches (article_uri, keyword_ids, group_id, detected_at, "
                       "relevance_status) VALUES ('https://s.example/1', :k, :g, '2026-10-05 10:00:00+02', "
                       "'filtered_relevance')"), {"k": f"999,{sup['keyword_id']}", "g": sup["group_id"]})

    res = wcc.sweep_condition_hits_blocking("quarterly", "2026-Q4", as_of=date(2026, 10, 19), store=store,
                                            jev=object(), screen=_labeller({"https://s.example/1": "supports"}))
    assert res["status"] == "ok" and res["matches"] == 1 and res["admitted"] == 1 and res["recorded"] is True
    with engine.connect() as c:
        adm = c.execute(text("SELECT admitted_by, reason FROM wiley_article_admissions")).mappings().all()
        assert [a["admitted_by"] for a in adm] == [wcc.ADMITTED_BY]
        led = c.execute(text("SELECT details FROM wiley_evidence_ledger WHERE provider = 'condition_keyword'")).scalar()
        assert json_loads(led)["decisions"][0]["admission"] == "admitted"

    # A weekly window move: version 2, same keywords. The rows move in place.
    p2 = dict(p, window={"start": p["window"]["start"], "as_of": "2026-10-19"})
    es.insert_protocol({"cadence": "quarterly", "period_label": "2026-Q4", "topic": "Quantum",
                        "scenario_key": "s1", "scenario_name": "Quantum advantage by 2027", "protocol": p2,
                        "created_by": "test", "check_result": {"verdict": "pass"}})
    out = wcc.sync_condition_keywords_blocking("quarterly", "2026-Q4", store=store)
    assert out["mappings_inserted"] == 0 and out["mappings_updated"] == 2 and out["deactivated"] == 0
    all_rows = store.mapping_rows("quarterly", "2026-Q4")
    assert len(all_rows) == 2 and {r["protocol_version"] for r in all_rows} == {2}
    assert len(store.matches("quarterly", "2026-Q4")) == 1

    out = wcc.retire_period_blocking("quarterly", "2026-Q4", store=store)
    assert out["status"] == "ok" and out["keywords_removed"] == 2 and out["groups_paused"] == 2
    with engine.connect() as c:
        assert c.execute(text("SELECT bool_or(is_active) FROM keyword_groups")).scalar() is False
        assert c.execute(text("SELECT bool_and(paused_by_module) FROM wiley_condition_groups")).scalar() is True
    engine.dispose()


def json_loads(v):
    import json
    return json.loads(v) if isinstance(v, str) else v


# ---------------------------------------------------------------------------
# Review 2, finding 4: own topics only, and a per-site cap
# ---------------------------------------------------------------------------

def test_keywords_are_never_filed_in_sister_topics_and_old_sister_groups_stop():
    p = _protocol(sisters=("Semiconductors",))
    rows, _ = wcc.plan_rows({"Quantum": {"s": p}}, "quarterly", "2026-Q4", {"Quantum Computing", "Semiconductors"})
    assert {r["source_topic"] for r in rows} == {"Quantum Computing"}
    # A site synced before the change has Semiconductors groups: the next
    # sync deactivates those rows, removes the keywords and pauses the groups.
    store = FakeStore({"Quantum": {"s": _protocol(current=("Quantum Computing", "Semiconductors"))}})
    _sync(store)
    store._protocols = {"Quantum": {"s": _protocol(version=2, sisters=("Semiconductors",))}}
    out = _sync(store)
    assert out["deactivated"] == 2 and out["keywords_removed"] == 2 and out["groups_paused"] == 2
    assert {r["source_topic"] for r in store.mapping if r["active"]} == {"Quantum Computing"}


def _many(n_conditions, key):
    conds = [{"id": f"c{i}.s1", "component_id": f"c{i}", "intent": "support", "text": f"text {i}",
              "queries": [f"quantum milestone{i} result"]} for i in range(n_conditions)]
    return {**_protocol(conditions=conds), "scenario_key": key, "scenario_name": key}


def test_the_cap_is_shared_round_robin_across_scenarios_and_lists_every_cut(monkeypatch):
    protos = {"Quantum": {"a": _many(5, "a"), "b": _many(2, "b")}}
    rows, skipped = wcc.plan_rows(protos, "quarterly", "2026-Q4", None, cap=4)
    assert [(r["scenario_key"], r["condition_id"]) for r in rows] == [
        ("a", "c0.s1"), ("b", "c0.s1"), ("a", "c1.s1"), ("b", "c1.s1")]
    cut = [x for x in skipped if "over the site cap" in x["reason"]]
    assert [(x["scenario"], x["condition_id"]) for x in cut] == [("a", "c2.s1"), ("a", "c3.s1"), ("a", "c4.s1")]


def test_the_site_cap_counts_active_keywords_of_other_periods(monkeypatch):
    monkeypatch.setenv("WILEY_CONDITION_KEYWORDS_MAX", "5")
    store = FakeStore({"Quantum": {"a": _many(3, "a")}})
    out = wcc.sync_condition_keywords_blocking("monthly", "2026-10", store=store)
    assert out["mappings_inserted"] == 3 and out["cap"]["this_period"] == 5
    out = _sync(store)
    assert out["cap"] == {"site": 5, "other_periods": 3, "this_period": 2, "over_cap": 1}
    assert len([r for r in store.mapping if r["active"]]) == 5
    monkeypatch.setenv("WILEY_CONDITION_KEYWORDS_MAX", "0")
    assert wcc.plan_rows({"Quantum": {"a": _many(3, "a")}}, "q", "p", None, cap=0)[0] == []


def test_enabled_switch_only_turns_off(monkeypatch):
    monkeypatch.delenv("WILEY_CONDITION_KEYWORDS_ENABLED", raising=False)
    assert wcc.enabled()
    monkeypatch.setenv("WILEY_CONDITION_KEYWORDS_ENABLED", "0")
    assert not wcc.enabled()


def test_monitor_retires_every_keyword_when_the_env_turns_them_off(monkeypatch):
    """The env may only turn condition keywords off; when it does, the
    keywords already filed stop collecting."""
    mem = FakeStore({"Quantum": {"s": _protocol()}})
    _sync(mem)
    assert any(r["active"] for r in mem.mapping)
    monkeypatch.setattr(wcc, "ConditionStore", lambda db=None: mem)

    class DbStore(_MonStore):
        db = object()

        def _all(self, sql, params=None):
            return [{"ok": True}]
    log = []
    monkeypatch.setenv("WILEY_CONDITION_KEYWORDS_ENABLED", "0")
    res = asyncio.run(mon.run_once(store=DbStore(), job=_job(log), periods=[_PERIOD], now=_NOW,
                                   lock_factory=_Lock, hand_run_check=lambda c, p: [],
                                   inputs_fn=lambda s, t: {"scenarios": [1], "forecast_date": date(2026, 9, 1)}))
    assert not any(r["active"] for r in mem.mapping) and mem.keywords == {}
    assert all(not g["is_active"] for g in mem.groups.values())
    assert log == [("job", "2026-Q4")] and "condition_collection" not in res[0]
    # On by default: the same pass sweeps and syncs again.
    monkeypatch.delenv("WILEY_CONDITION_KEYWORDS_ENABLED")
    res = asyncio.run(mon.run_once(store=DbStore(), job=_job(log), periods=[_PERIOD], now=_NOW,
                                   lock_factory=_Lock, hand_run_check=lambda c, p: [],
                                   inputs_fn=lambda s, t: {"scenarios": [1], "forecast_date": date(2026, 9, 1)}))
    assert res[0]["condition_collection"]["sync"]["status"] in ("ok", "no_protocols")
