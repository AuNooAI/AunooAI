"""Input gates for the Wiley bundle, and the evidence fingerprint.

Until 17 Oct 2026 the build checked the prose and the merged links, but never
its inputs. It would publish when extraction had read 200 of 2,098 approved
articles, when nobody had searched for evidence against a scenario, when an
active link had no judge on record, and when locked prose had been written
against a different set of events. The cached deck skipped even the checks
that did exist.

``run_input_gates`` returns one message per failed condition (plan Step 7).
An empty list means the inputs are complete. The supervisor turns a
non-empty list into ``BundleRequiresReviewError``, on a fresh build and on
the cached path.

``evidence_fingerprint`` summarises the evidence the deck rests on: for each
scenario, the supporting and challenging counts from the one canonical
projection (``wiley_evidence_state.scenario_row``) with the ids of those
events, the search coverage status and the baseline kind. Its ``hash`` changes when any of those change.
The lock setter still records it for each locked key in
``lock_fingerprint_by_key`` (bundle keys by path, topic keys as
``"<topic>:<path>"``), but the gates no longer compare them: locked prose
older than the evidence is named by the publication freeze from the
assessment_versions stamps (carried_locks_older). Its ``render_hash``
also covers every included event's id and last update, so the render cache
misses after any event edit. With ``with_content=True`` (the render cache)
it covers the saved prose too: the synthesis payload, the locked keys, each
topic's summary and locked keys, the review status and the overlays.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Optional

logger = logging.getLogger(__name__)

# Coverage statuses that mean no search ledger exists for a scenario.
_NO_LEDGER = {"not_recorded", "not_run"}


def _sha(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str).encode()).hexdigest()


# ── Loading ────────────────────────────────────────────────────────────

def _load_events(cadence: str, period_label: str) -> tuple:
    """``(included_by_topic, topics_with_any_row)``, raising on any error.

    The renderers' loader (``wiley_delivery_service._events_by_topic``) and
    ``facade.list_extracted_events`` both return an empty list when the
    query fails. For the gates that reads as "no events", every count 0, and
    a pass. So this one queries the table through ``_fetchall_with_rollback``,
    which re-raises, and the gates fail closed.
    """
    from sqlalchemy import text as sa_text
    from app.database import get_database_instance
    from app.services.wiley_delivery_service import _group_included_events
    facade = get_database_instance().facade
    raw = facade._fetchall_with_rollback(sa_text(
        "SELECT * FROM extracted_events WHERE cadence = :c AND period_label = :p "
        "ORDER BY event_date DESC NULLS LAST, id DESC"), {"c": cadence, "p": period_label},
        operation_name="input gates: extracted_events", mappings=True)
    rows = []
    for r in raw:
        rd = dict(r)
        # Same shape as list_extracted_events: dates as ISO strings.
        for k in ("event_date", "created_at", "updated_at"):
            if hasattr(rd.get(k), "isoformat"):
                rd[k] = rd[k].isoformat()
        rows.append(rd)
    return _group_included_events([e for e in rows if e.get("include_in_deck")]), \
        {e.get("topic") for e in rows}


def _load_inputs(cadence: str, period_label: str, items: Optional[list] = None) -> dict:
    """Everything the gates read, from the same loaders the renderers use.

    ``items`` is the build's own topic list. A fresh build passes it, because
    the saved brief's topics are only written after the gates, and a new
    period has none. A cached render passes nothing and uses the saved brief,
    which is what the deck was rendered from.
    """
    from app.database import get_database_instance
    from app.services.wiley_delivery_service import _apply_overlay_display_names
    from app.services.wiley_bundle_supervisor import latest_assessment_for_bundle_topic

    db = get_database_instance()
    synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    missing = []
    if items is None:
        items = []
        for entry in (synth.get("topics") or []):
            name = entry.get("topic") if isinstance(entry, dict) else entry
            if not name:
                continue
            a = latest_assessment_for_bundle_topic(db, name)
            if a:
                items.append((a, None, None))
            else:
                # Skipping it would leave its scenarios unchecked.
                missing.append(name)
        items = _apply_overlay_display_names(items)
    events, topics_with_rows = _load_events(cadence, period_label)
    payload = synth.get("payload") or {}
    return {
        "synth": synth,
        "payload": payload,
        "items": items,
        "events_by_topic": events,
        "topics_with_rows": topics_with_rows,
        "missing_topics": missing,
    }


def _ec_key(extraction_coverage: Optional[dict], topic: str) -> Optional[str]:
    """The key a topic's extraction record is stored under (display or source name)."""
    if not isinstance(extraction_coverage, dict):
        return None
    if topic in extraction_coverage:
        return topic
    src = _source_topic(topic)
    return src if src and src in extraction_coverage else None


def _day(value):
    from datetime import date
    return date.fromisoformat(str(value)[:10])


def _protocol_scope(protocols: Optional[dict], topic: str) -> tuple:
    """``(window, source_topics)`` from the topic's latest protocols.

    ``window`` is ``{"start", "as_of"}`` as ISO days, or None when no protocol
    carries one; ``source_topics`` is the sister topics the checker included,
    across all the topic's scenarios. The protocol is the scope extraction
    has to cover, so the gate checks the extraction record against it."""
    tprot = _by_topic(protocols, topic)
    if not isinstance(tprot, dict):
        return None, []
    window, sources = None, []
    for p in tprot.values():
        if not isinstance(p, dict):
            continue
        w = p.get("window") if isinstance(p.get("window"), dict) else {}
        if window is None and w.get("start") and w.get("as_of"):
            window = {"start": str(w["start"])[:10], "as_of": str(w["as_of"])[:10]}
        for st in (p.get("source_topics") if isinstance(p.get("source_topics"), list) else []):
            name = st.get("topic") if isinstance(st, dict) else st
            if isinstance(name, str) and name.strip() and name.strip() not in sources:
                sources.append(name.strip())
    return window, sources


def _load_recount(db, cadence: str, period_label: str, items: list,
                  extraction_coverage: Optional[dict], protocols: Optional[dict] = None) -> dict:
    """What extraction should have read, counted now rather than taken from
    the extraction run's own record: the approved articles in the window and
    source topics, and the period's admissions. Raises on error.

    The window and the sister topics come from the latest protocols when
    they carry them, and from the extraction record otherwise. A recount
    from the record alone repeats the record's own scope, so a protocol
    rebuilt later (a later as-of day, an added sister topic) would pass.

    {topic: {"window_uris": set, "admissions": [rows], "batch_read": set}};
    topics with no usable record are left out (the gate already fails
    them). ``batch_read`` is every URI in the evidence run's stored
    extractor batches for the topic: the proof the extractor read it,
    whatever admitted it and whenever (20 Oct 2026: an approved window
    article the run had read was admitted again by a later directed
    search, and the gate called it unread)."""
    out = {}
    run_id = None
    try:
        synth_now = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
        run_id = ((synth_now.get("payload") or {}).get("evidence_run") or {}).get("run_id")
    except Exception:  # noqa: BLE001
        run_id = None
    for a, _r, _p in items:
        topic = a.get("topic") or "—"
        key = _ec_key(extraction_coverage, topic)
        ec = (extraction_coverage or {}).get(key) if key else None
        if not isinstance(ec, dict) or ec.get("approved_in_window") is None:
            continue
        p_win, p_sources = _protocol_scope(protocols, topic)
        win = p_win or ec.get("window") or {}
        # The reader's scope is the configured collection topics the record
        # names; the protocol's sister topics are search scope (21 Oct 2026).
        sources = list(ec.get("source_topics") or [])
        if not sources or not win.get("start") or not win.get("as_of"):
            raise RuntimeError(f"{topic}: the extraction record has no window or source topics to recount from")
        arts = db.facade.list_window_articles(sources, _day(win["start"]), _day(win["as_of"]))
        adm = db.facade.list_article_admissions(cadence, period_label, wiley_topic=key)
        batch_read: set = set()
        if run_id and hasattr(db.facade, "extraction_batch_uris"):
            for k in {k for k in (topic, key, _source_topic(topic)) if k}:
                try:
                    batch_read |= set(db.facade.extraction_batch_uris(run_id, k) or set())
                except Exception as e:  # noqa: BLE001
                    logger.warning("input gates: extractor batches of %s not read: %s", k, e)
        out[topic] = {"window_uris": {x.get("uri") for x in (arts or []) if x.get("uri")},
                      "admissions": list(adm or []),
                      "controller_read": controller_read_uris(db, cadence, period_label,
                                                              [k for k in (topic, key, _source_topic(topic)) if k]),
                      "batch_read": batch_read}
    return out


def _table_exists(db, name: str) -> bool:
    from sqlalchemy import text as sa_text
    rows = db.facade._fetchall_with_rollback(sa_text("SELECT to_regclass(:n) AS t"), {"n": name},
                                             operation_name="input gates: table check", mappings=True)
    rows = list(rows or [])
    return bool(rows and dict(rows[0]).get("t"))


def controller_read_uris(db, cadence: str, period_label: str, topics: list) -> set:
    """Admitted URIs a finished assessment-controller run's own research
    handed to extraction and extraction read with no failed batch.

    The controller's research admits articles and extracts them itself, but
    records that only on its own run and on the search ledger, never on the
    evidence run's retrieval stage. Without this the input gate called
    those articles "admitted after extraction ran and never read" in the
    same build that read them. A URI counts only when a ledger row of one
    of the run's research runs lists it in ``details.extracted_uris`` (set
    after a batch with no failure) and that research run recorded no error.
    Raises on a failed read; returns an empty set before migration ev_006."""
    from sqlalchemy import bindparam, text as sa_text
    topics = sorted({t for t in topics or [] if t})
    if not topics or not _table_exists(db, "wiley_assessment_runs"):
        return set()
    runs = db.facade._fetchall_with_rollback(sa_text(
        "SELECT config FROM wiley_assessment_runs WHERE cadence = :c AND period_label = :p "
        "AND topic IN :t AND finished_at IS NOT NULL").bindparams(bindparam("t", expanding=True)),
        {"c": cadence, "p": period_label, "t": topics},
        operation_name="input gates: controller runs", mappings=True)
    run_ids, failed = set(), set()
    for r in runs or []:
        cfg = dict(r).get("config")
        if isinstance(cfg, str):
            try:
                cfg = json.loads(cfg)
            except ValueError:
                cfg = {}
        cfg = cfg if isinstance(cfg, dict) else {}
        for rr in cfg.get("research_runs") or []:
            if isinstance(rr, dict) and rr.get("run_id"):
                (failed if rr.get("error") else run_ids).add(str(rr["run_id"]))
        inputs = cfg.get("recorded_inputs") if isinstance(cfg.get("recorded_inputs"), dict) else {}
        run_ids |= {str(x) for x in inputs.get("research_run_ids") or [] if x}
    run_ids -= failed
    if not run_ids:
        return set()
    rows = db.facade._fetchall_with_rollback(sa_text(
        "SELECT details FROM wiley_evidence_ledger WHERE cadence = :c AND period_label = :p "
        "AND topic IN :t AND details->>'run_id' IN :r").bindparams(bindparam("t", expanding=True),
                                                                  bindparam("r", expanding=True)),
        {"c": cadence, "p": period_label, "t": topics, "r": sorted(run_ids)},
        operation_name="input gates: controller hand-off", mappings=True)
    out = set()
    for r in rows or []:
        d = dict(r).get("details")
        if isinstance(d, str):
            try:
                d = json.loads(d)
            except ValueError:
                d = {}
        out |= {u for u in ((d or {}).get("extracted_uris") or []) if u}
    return out


def _source_topic(display_name: str) -> Optional[str]:
    try:
        from app.services.forecast_assessment_service import source_topic_for_display_name
        return source_topic_for_display_name(display_name)
    except Exception:
        return None


def _by_topic(mapping: Optional[dict], topic: str):
    """A per-topic entry stored under the display name or the source topic."""
    if not isinstance(mapping, dict):
        return None
    if topic in mapping:
        return mapping[topic]
    src = _source_topic(topic)
    return mapping.get(src) if src else None


def _lookup_ci(mapping: Optional[dict], key: str):
    if not isinstance(mapping, dict):
        return None
    if key in mapping:
        return mapping[key]
    want = (key or "").strip().lower()
    for k, v in mapping.items():
        if str(k).strip().lower() == want:
            return v
    return None


# ── Fingerprint ────────────────────────────────────────────────────────

def fingerprint_from(items: list, events_by_topic: dict, coverage_payload: Optional[dict]) -> dict:
    """The fingerprint from already-loaded inputs (pure; used by the tests)."""
    from app.services.wiley_evidence_state import scenario_rows

    rows = scenario_rows(items, events_by_topic, coverage_payload)
    # The event ids are in the hash too: swap one cited event for another
    # and the counts stay the same, but locked prose may name the old one.
    scenarios = [{
        "topic": r["topic"], "scenario": r["scenario"],
        "n_support": r["n_support"], "n_challenge": r["n_challenge"],
        "support_ids": _event_ids(r.get("supporting")), "challenge_ids": _event_ids(r.get("challenging")),
        "coverage_status": r["coverage_status"],
        "basis_kind": r.get("basis_kind"), "basis_pct": r.get("basis_pct"),
    } for r in rows]
    scenarios.sort(key=lambda s: (s["topic"], s["scenario"]))
    events = sorted(
        (str(e.get("topic")), int(e.get("id") or 0), str(e.get("updated_at") or ""))
        for evs in (events_by_topic or {}).values() for e in (evs or []) if isinstance(e, dict))
    h = _sha(scenarios)
    return {"scenarios": scenarios, "hash": h, "render_hash": _sha([h, events]),
            "n_scenarios": len(scenarios), "n_events": len(events)}


def _event_ids(events) -> list:
    return sorted(int(e["id"]) for e in (events or []) if isinstance(e, dict) and e.get("id") is not None)


# The payload key holding the release approval record. It is not content:
# the hashes leave it out, so recording an approval does not change them.
RELEASE_KEY = "release_approval"


def _content_payload(synth: dict):
    payload = (synth or {}).get("payload")
    if isinstance(payload, dict) and RELEASE_KEY in payload:
        payload = {k: v for k, v in payload.items() if k != RELEASE_KEY}
    return payload


def render_content_from(synth: dict, items: list, review: Optional[dict], overlays: dict, *,
                        with_review: bool = True) -> str:
    """A hash of everything besides the evidence that a rendered deck shows
    (pure; used by the tests). Until 19 Oct 2026 the render cache key
    covered only the evidence, so an editor PATCH, a lock, a regenerated
    stage or an overlay re-tag left the old PPTX in the cache while the HTML
    and Word exports re-rendered with the new prose.

    ``with_review=False`` leaves the review status out. The release
    approval is bound to that hash: approving changes the status, and the
    approval must still match the content it approved."""
    topics = sorted(
        [{"topic": a.get("topic"), "id": a.get("id"), "summary": a.get("summary"),
          "summary_locked_keys": a.get("summary_locked_keys"),
          "scenario_verdicts": a.get("scenario_verdicts")} for a, _r, _p in (items or [])],
        key=lambda t: (str(t["topic"]), str(t["id"])))
    body = {"payload": _content_payload(synth), "locked_keys": (synth or {}).get("locked_keys"),
            "topics_list": (synth or {}).get("topics"), "topics": topics,
            "overlays": {k: (v or {}).get("deck_scenarios") for k, v in sorted((overlays or {}).items())}}
    if with_review:
        body["review_status"] = (review or {}).get("status")
    return _sha(body)


def deck_overlays(items: list) -> dict:
    """{topic: saved deck overlay} for the bundle's topics. Raises on error."""
    from app.services.forecast_assessment_service import _load_deck_overlay
    overlays = {}
    for a, _r, _p in items or []:
        topic = a.get("topic") or ""
        overlays[topic] = _load_deck_overlay(_source_topic(topic) or topic) or {}
    return overlays


def snapshot_source(inp: dict) -> dict:
    """The topic list and deck overlays a publication snapshot's source key
    covers (``build_snapshot`` and ``is_current`` keyword arguments). The
    freeze and every currency check pass the same values, so a topic-list
    or overlay change marks the snapshot stale. Raises on error."""
    # A topic with no overlay keys the same as one never looked up.
    overlays = {t: o for t, o in deck_overlays(inp.get("items") or []).items() if o}
    return {"synth_topics": (inp.get("synth") or {}).get("topics"), "overlays": overlays or None}


def _render_content(cadence: str, period_label: str, inp: dict, *, with_review: bool = True) -> str:
    """``render_content_from`` with the review row and overlays loaded. Raises on error."""
    from app.database import get_database_instance
    review = get_database_instance().facade.get_forecast_bundle_review(cadence, period_label) or {}
    return render_content_from(inp["synth"], inp["items"], review, deck_overlays(inp["items"]),
                               with_review=with_review)


def evidence_fingerprint(cadence: str, period_label: str, items: Optional[list] = None, *,
                         inputs: Optional[dict] = None, with_content: bool = False) -> dict:
    """Per-scenario canonical counts, coverage statuses and baseline kinds, with a hash.

    ``inputs`` (from ``_load_inputs``) reuses a load, so the gates, the
    fingerprint and the render all read the same events. ``with_content``
    folds the saved prose into ``render_hash``; the lock fingerprint leaves
    it out, because ``hash`` is about evidence only.

    Raises when the inputs cannot be loaded: a lock or a cache key must never
    be recorded against an empty read."""
    inp = inputs if inputs is not None else _load_inputs(cadence, period_label, items)
    fp = fingerprint_from(inp["items"], inp["events_by_topic"], inp["payload"].get("coverage"))
    if with_content:
        evidence_render = fp["render_hash"]
        fp["content_hash"] = _render_content(cadence, period_label, inp)
        fp["render_hash"] = _sha([evidence_render, fp["content_hash"]])
        # What a release approval is bound to: evidence and content, without
        # the review status (approving changes the status).
        fp["release_hash"] = _sha([evidence_render, _render_content(cadence, period_label, inp,
                                                                   with_review=False)])
    return fp


def fingerprint_diff(old: Optional[dict], new: dict) -> list:
    """Scenarios whose fingerprint entry changed, as short sentences."""
    def _key(s):
        return (s.get("topic"), s.get("scenario"))
    before = {_key(s): s for s in ((old or {}).get("scenarios") or []) if isinstance(s, dict)}
    after = {_key(s): s for s in (new.get("scenarios") or [])}
    out = []
    for k in sorted(set(before) | set(after), key=lambda k: (str(k[0]), str(k[1]))):
        b, a = before.get(k), after.get(k)
        if b is None:
            out.append(f"{k[0]} / {k[1]}: not in the evidence when the narrative was locked")
        elif a is None:
            out.append(f"{k[0]} / {k[1]}: in the locked evidence, no longer a scenario")
        else:
            changed = [f"{f} {b.get(f)} → {a.get(f)}" for f in
                       ("n_support", "n_challenge", "coverage_status", "basis_kind", "basis_pct")
                       if b.get(f) != a.get(f)]
            for f, word in (("support_ids", "supporting"), ("challenge_ids", "challenging")):
                # A fingerprint recorded before 19 Oct 2026 has no ids.
                if f in b and b.get(f) != a.get(f):
                    gone = sorted(set(b.get(f) or []) - set(a.get(f) or []))
                    new = sorted(set(a.get(f) or []) - set(b.get(f) or []))
                    changed.append(f"{word} events changed (removed {gone or 'none'}, added {new or 'none'})")
            if changed:
                out.append(f"{k[0]} / {k[1]}: " + ", ".join(changed))
    return out


# ── Gates ──────────────────────────────────────────────────────────────

def _ts(value):
    """A timezone-aware datetime from a datetime or an ISO string, else None."""
    from datetime import datetime, timezone
    if value is None:
        return None
    if not isinstance(value, datetime):
        try:
            value = datetime.fromisoformat(str(value))
        except ValueError:
            return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _retrieval_stage(evidence_run: Optional[dict]) -> dict:
    return (((evidence_run or {}).get("stages") or {}).get("retrieval") or {}) \
        if isinstance(evidence_run, dict) else {}


def _handoff_ok(evidence_run: Optional[dict], topic_keys: list) -> tuple:
    """(ok, finished_at): did directed search hand this topic's hits to
    extraction, with every batch resolved?"""
    st = _retrieval_stage(evidence_run)
    if st.get("status") != "done":
        return False, None
    handed = ((st.get("result") or {}).get("handed_to_extraction") or {})
    res = next((handed[k] for k in topic_keys if k and isinstance(handed.get(k), dict)), None)
    if res is None:
        return False, None
    if any((b or {}).get("status") == "failed" for b in (res.get("batches") or [])):
        return False, None
    return True, _ts(st.get("finished_at"))


def _handoff_gate(evidence_run: Optional[dict]) -> list:
    """Directed search extracts its own hits. A failed batch there means
    admitted articles were never read, whatever the coverage status says."""
    st = _retrieval_stage(evidence_run)
    out = []
    if st.get("status") == "failed":
        out.append(f"directed search did not finish: {str(st.get('error') or '')[:200]}")
    handed = ((st.get("result") or {}).get("handed_to_extraction") or {})
    for topic, res in sorted(handed.items(), key=lambda kv: str(kv[0])):
        if not isinstance(res, dict):
            continue
        bad = [b for b in (res.get("batches") or []) if (b or {}).get("status") == "failed"]
        if bad:
            n = sum(int((b or {}).get("n_articles") or 0) for b in bad)
            out.append(f"{topic}: {len(bad)} directed-search extraction batches failed ({n} admitted "
                       "articles not read)")
    return out


def _coverage_stage_gate(evidence_run: Optional[dict]) -> list:
    """The coverage stage re-checks every live event against its source. If
    it did not finish (a Jev outage, say), some events were never checked
    and the coverage it wrote cannot be trusted, so the build waits. A
    payload with no evidence run at all is left to the ledger gate."""
    if not isinstance(evidence_run, dict) or not (evidence_run.get("stages") or {}):
        return []
    st = (evidence_run.get("stages") or {}).get("coverage") or {}
    status = st.get("status")
    if status == "done":
        return []
    why = f": {str(st.get('error') or '')[:300]}" if st.get("error") else ""
    return [f"the evidence run's coverage stage is {status or 'not run'}{why}; events may not have been "
            "checked against their source. Run the coverage stage again."]


def _recount_messages(topic: str, ec: dict, recount: dict, evidence_run: Optional[dict]) -> list:
    """Admissions and approvals that arrived after the extraction run.

    An admission made after the run is covered only when directed search
    handed that topic's hits to extraction, finished after the admission,
    with no failed batch. Anything else (a recovered article, say) was
    never read."""
    at = _ts(ec.get("at"))
    keys = [topic, _source_topic(topic)]
    ok, finished = _handoff_ok(evidence_run, keys)
    # Read by a finished assessment-controller run's own research.
    by_controller = set(recount.get("controller_read") or set())
    # Read by the extractor in this run (a stored batch holds the URI).
    batch_read = set(recount.get("batch_read") or set())
    late, earlier = [], set()
    for adm in recount.get("admissions") or []:
        created = _ts(adm.get("created_at"))
        uri = adm.get("article_uri")
        if at is None or created is None or created > at:
            covered = (uri in batch_read
                       or (ok and adm.get("admitted_by") == "wiley_evidence_search"
                           and created is not None and finished is not None and created <= finished)
                       or (adm.get("admitted_by") == "wiley_evidence_search" and uri in by_controller))
            if not covered:
                late.append(uri)
        else:
            earlier.add(uri)
    out = []
    if late:
        out.append(f"{topic}: {len(late)} articles were admitted after extraction ran and were never read "
                   f"(e.g. {', '.join(str(u) for u in late[:3])}); run extraction again")
    # Both sides count unique articles. Extraction's "admitted" leaves out
    # admissions already in its approved set (wiley_event_extraction builds
    # it from admissions whose URI is not in the window list), and the union
    # here counts an approved, admitted article once.
    now = len(set(recount.get("window_uris") or set()) | earlier)
    counted = int(ec.get("approved_in_window") or 0) + int(ec.get("admitted") or 0)
    if now > counted:
        out.append(f"{topic}: {now} articles are approved or admitted in the window now, but extraction "
                   f"counted {counted}; run extraction again")
    return out


def _scope_messages(topic: str, ec: dict, protocols: Optional[dict]) -> list:
    """The extraction record against the topic's latest protocols: the same
    window, every sister topic the protocol names, and the same protocol
    versions when the record lists them. A protocol rebuilt after extraction
    (a later as-of day, an added sister topic) means articles in the new
    scope were never read."""
    p_win, p_sources = _protocol_scope(protocols, topic)
    out = []
    win = ec.get("window") if isinstance(ec.get("window"), dict) else {}
    got = {"start": str(win.get("start") or "")[:10], "as_of": str(win.get("as_of") or "")[:10]}
    if p_win and got != p_win:
        out.append(f"{topic}: extraction read the window {got['start'] or '?'} to {got['as_of'] or '?'}, "
                   f"but the protocol's window is {p_win['start']} to {p_win['as_of']}; run extraction again")
    # The protocol's sister topics are the directed search's scope, not the
    # reader's (21 Oct 2026); the window is what the reader must match.
    versions = ec.get("protocol_versions")
    tprot = _by_topic(protocols, topic)
    if isinstance(versions, dict) and isinstance(tprot, dict):
        stale = [name for name, p in tprot.items()
                 if isinstance(p, dict) and p.get("version") is not None
                 and _lookup_ci(versions, name) != p.get("version")]
        if stale:
            out.append(f"{topic}: extraction ran against older protocol versions for {', '.join(stale[:6])}; "
                       "run extraction again")
    return out


def extraction_record_problems(items: list, extraction_coverage: Optional[dict]) -> list:
    """The part of the extraction gate the assessment controller cannot
    change: a topic with no extraction record, or one whose extraction did
    not finish. The build checks this before any paid controller run."""
    out = []
    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        ec = _by_topic(extraction_coverage, topic)
        if not isinstance(ec, dict):
            out.append(f"{topic}: no extraction coverage record, so there is no proof every approved "
                       "article in the window was read")
        elif ec.get("error"):
            out.append(f"{topic}: extraction did not finish: {ec.get('error')}")
    return out


def extraction_scope_problems(topic: str, extraction_coverage: Optional[dict], protocols: Optional[dict]) -> list:
    """The scope gate's messages for one topic: the extraction record read a
    different window, source topics or protocol versions than the latest
    protocols set. A topic with no record is left to the extraction gate."""
    ec = _by_topic(extraction_coverage, topic)
    return _scope_messages(topic, ec, protocols) if isinstance(ec, dict) else []


def _skipped_messages(topic: str, skipped) -> list:
    """Approved window articles the extraction read left out.

    Not analysed, or analysed with no alignment score: nobody has judged
    them, so they fail the gate. A score at or below the floor is the
    relevance model saying the article is off topic, so those count as not
    approved and are only recorded."""
    if not isinstance(skipped, dict):
        return [f"{topic}: the extraction record has no count of approved articles it skipped"]
    if skipped.get("error"):
        return [f"{topic}: extraction could not count the approved articles it skipped: {skipped['error']}"]
    out = []
    n_na, n_ns = int(skipped.get("not_analyzed") or 0), int(skipped.get("no_alignment_score") or 0)
    if n_na:
        out.append(f"{topic}: {n_na} approved articles in the window were never analysed, so extraction "
                   "did not read them; analyse them and run extraction again")
    if n_ns:
        out.append(f"{topic}: {n_ns} analysed articles in the window have no alignment score, so extraction "
                   "did not read them; score them and run extraction again")
    return out


def _extraction_gate(items: list, extraction_coverage: Optional[dict],
                     topics_with_rows: Optional[set] = None, recount: Optional[dict] = None,
                     evidence_run: Optional[dict] = None, protocols: Optional[dict] = None) -> list:
    """``recount`` (from ``_load_recount``) checks the record against what
    the database holds now; ``protocols`` checks it against the scope the
    latest protocols set. The pure tests may leave either out."""
    out = []
    for a, _r, _p in items:
        topic = a.get("topic") or "—"
        ec = _by_topic(extraction_coverage, topic)
        if not isinstance(ec, dict):
            out.append(f"{topic}: no extraction coverage record, so there is no proof every approved "
                       "article in the window was read")
            continue
        if ec.get("error"):
            out.append(f"{topic}: extraction did not finish: {ec.get('error')}")
        if ec.get("approved_in_window") is None:
            out.append(f"{topic}: the extraction record has no count of approved articles in the window")
            continue
        out += _skipped_messages(topic, ec.get("approved_skipped_by_filters"))
        need = int(ec.get("approved_in_window") or 0) + int(ec.get("admitted") or 0)
        read = int(ec.get("read") or 0)
        if read < need:
            out.append(f"{topic}: extraction read {read} of {need} articles approved or admitted in the window")
        failed = int(ec.get("batches_failed") or 0)
        if failed:
            out.append(f"{topic}: {failed} of {int(ec.get('batches_total') or 0)} extraction batches are unresolved")
        out += _scope_messages(topic, ec, protocols)
        # Articles were read but the period has no event row for the topic.
        # That passes only when the record says extraction found none.
        if (topics_with_rows is not None and read > 0 and topic not in topics_with_rows
                and (_source_topic(topic) or topic) not in topics_with_rows
                and ec.get("events_persisted") != 0):
            out.append(f"{topic}: extraction read {read} articles but the period has no event rows for the "
                       "topic, and the extraction record does not say it found none")
        if recount is not None:
            if topic not in recount:
                out.append(f"{topic}: no recount of approved and admitted articles, so the record cannot be checked")
            else:
                out += _recount_messages(topic, ec, recount[topic], evidence_run)
    return out


def _protocol_ledger_gate(rows: list, protocols: Optional[dict], protocols_known: bool = True) -> list:
    """``protocols_known`` False: the protocols could not be read, which is
    reported once elsewhere; only the ledger is checked here."""
    out = []
    for r in rows:
        topic, name = r["topic"], r["scenario"]
        if protocols_known and _lookup_ci(_by_topic(protocols, topic), name) is None:
            out.append(f"{topic} / {name}: no evidence protocol for this period")
        if r["coverage_status"] in _NO_LEDGER:
            out.append(f"{topic} / {name}: no search ledger (coverage status {r['coverage_status']})")
    return out


def _undecided_link_gate(events_by_topic: dict) -> list:
    """Every active link needs a judge on record, a lock, or an analyst. A
    manual row counts as decided by hand.

    Links are checked one at a time. The editor sends the whole link list on
    a direction click, so ``scenario_relevance`` in hand_fields does not mean
    the analyst ruled on every link: merge_link_patch stamps and locks only
    the links the analyst changed or added. A hand note in ``edited_by``
    does not count either. The four such rows on wileytest (19 Oct 2026)
    carry notes about dates and precedence, not links."""
    from app.services.wiley_event_extraction import _is_active_link
    out = []
    for topic, evs in sorted((events_by_topic or {}).items(), key=lambda kv: str(kv[0])):
        bad = []
        for e in evs or []:
            if str(e.get("origin") or "").strip().lower() == "manual":
                continue
            for x in (e.get("scenario_relevance") or []):
                if _is_active_link(x) and not x.get("decided_by") and not x.get("locked"):
                    bad.append(f"event {e.get('id')} → {x.get('scenario')} ({x.get('direction')})")
        if bad:
            out.append(f"{topic}: {len(bad)} active links have no deciding judge and no lock, e.g. "
                       + "; ".join(bad[:5]))
    return out


def _locked_keys(synth: dict, items: list) -> list:
    """Every locked narrative key, as ``lock_fingerprint_by_key`` names it:
    bundle keys by path, topic keys as ``"<topic>:<path>"``."""
    keys = [(k, [k]) for k in (synth.get("locked_keys") or [])]
    for a, _r, _p in items:
        topic = a.get("topic") or ""
        src = _source_topic(topic)
        for k in (a.get("summary_locked_keys") or []):
            keys.append((f"{topic}:{k}", [f"{topic}:{k}"] + ([f"{src}:{k}"] if src and src != topic else [])))
    return keys


def _lock_gate(synth: dict, items: list, fp: dict) -> list:
    """Each locked key must carry the fingerprint it was locked against, and
    that fingerprint must be the current one. The latest lock alone is not
    enough: lock A against E1, the evidence changes, lock B against E2, and
    A's prose is still written against E1.

    Not called by ``gates_from`` since 19 Oct 2026: the assessment_versions
    stamps (carried_locks_older) are the staleness record readers see. It
    stays, pure, until the facade stops recording lock fingerprints."""
    locked = _locked_keys(synth, items)
    if not locked:
        return []
    payload = synth.get("payload") or {}
    by_key = payload.get("lock_fingerprint_by_key") if isinstance(payload.get("lock_fingerprint_by_key"), dict) else {}
    latest = payload.get("lock_fingerprint") if isinstance(payload.get("lock_fingerprint"), dict) else {}
    missing, stale = [], {}
    for name, aliases in locked:
        rec = next((by_key[a] for a in aliases if isinstance(by_key.get(a), dict)), None)
        h = (rec or {}).get("hash")
        if not h:
            missing.append(name + (f" ({rec['error']})" if rec and rec.get("error") else ""))
        elif h != fp["hash"]:
            stale.setdefault(h, []).append(name)
    out = []
    if missing:
        out.append(f"{len(missing)} of {len(locked)} locked narrative keys have no evidence fingerprint recorded "
                   "at lock time (" + ", ".join(missing[:8]) + "); unlock, review against the current "
                   "evidence and lock again")
    for h, names in stale.items():
        diff = fingerprint_diff(latest, fp) if latest.get("hash") == h else []
        out.append(f"locked narrative was written against different evidence ({', '.join(names[:8])}); "
                   "unlock, review and lock again. "
                   + ("Changed: " + "; ".join(diff[:8]) if diff else "The evidence changed after these were locked."))
    return out


def protocols_required(cadence: Optional[str]) -> bool:
    """Whether a bundle of this cadence needs an evidence protocol and a
    search ledger per scenario. Only the Q-period bundles do: an "all"
    bundle's period is the day, which never has protocols, and such a
    bundle is review-only (``bundle_state_from`` blocks its release), so the
    gate would only stop every "all" build before anyone could review it."""
    from app.services.wiley_bundle_supervisor import ASSESS_CADENCES
    return cadence is None or cadence in ASSESS_CADENCES


def gates_from(*, synth: dict, items: list, events_by_topic: dict, protocols: Optional[dict],
               topics_with_rows: Optional[set] = None,
               recount: Optional[dict] = None, protocols_known: bool = True,
               require_protocols: bool = True) -> list:
    """Every Step 7 condition from already-loaded inputs (pure; used by the tests).
    ``require_protocols`` False (a review-only "all" bundle) skips the
    protocol and search-ledger gate."""
    from app.services.wiley_evidence_state import scenario_rows
    payload = synth.get("payload") or {}
    coverage = payload.get("coverage")
    rows = scenario_rows(items, events_by_topic, coverage)
    out = []
    out += _extraction_gate(items, payload.get("extraction_coverage"), topics_with_rows,
                            recount, payload.get("evidence_run"), protocols if protocols_known else None)
    out += _handoff_gate(payload.get("evidence_run"))
    out += _coverage_stage_gate(payload.get("evidence_run"))
    if require_protocols:
        out += _protocol_ledger_gate(rows, protocols, protocols_known)
    out += _undecided_link_gate(events_by_topic)
    # Locked narrative written before the evidence changed is not checked
    # here. The publication freeze names it from the assessment_versions
    # stamps and marks the bundle qualified (carried_locks_older); that is
    # the one staleness record a reader sees. The lock-fingerprint
    # comparison (_lock_gate) only reached a log line, so it no longer runs
    # on every gate pass (review 6, 19 Oct 2026).
    if not rows:
        out.append("the bundle has no scenarios to check")
    return out


def run_input_gates(cadence: str, period_label: str, *,
                    items: Optional[list] = None, inputs: Optional[dict] = None) -> list:
    """One message per failed input condition; empty when the inputs are complete.

    ``items`` is the build's topic list (fresh build); without it the saved
    brief's topics are used (cached render). ``inputs`` reuses a load from
    ``_load_inputs``, so a render can use the very events the gates passed.
    A gate that cannot run, or inputs that cannot be read, is a failure,
    never a pass.
    """
    # A protocol read failure is one message; the other gates still run, so
    # an operator sees every problem in one pass. The protocols are read
    # first because the recount takes its scope from them.
    head, protocols, known = [], {}, True
    need_protocols = protocols_required(cadence)
    try:
        from app.services.wiley_evidence_search import latest_protocols
        protocols = latest_protocols(cadence, period_label)
    except Exception as e:
        logger.warning("input gates: protocols unavailable: %s", e)
        protocols, known = {}, False
        if need_protocols:
            head = [f"evidence protocols could not be read: {e}"]
    try:
        inp = dict(inputs) if inputs is not None else _load_inputs(cadence, period_label, items)
        from app.database import get_database_instance
        inp["recount"] = _load_recount(get_database_instance(), cadence, period_label, inp["items"],
                                       inp["payload"].get("extraction_coverage"), protocols if known else None)
    except Exception as e:
        logger.warning("input gates: load failed: %s", e)
        return [f"input gates could not load the bundle inputs: {e}"]
    head += [f"{t}: saved in the brief, but no assessment could be loaded for it, so its scenarios were not checked"
             for t in inp.get("missing_topics") or []]
    try:
        return head + gates_from(synth=inp["synth"], items=inp["items"], events_by_topic=inp["events_by_topic"],
                                 protocols=protocols,
                                 topics_with_rows=inp.get("topics_with_rows"), recount=inp.get("recount"),
                                 protocols_known=known, require_protocols=need_protocols)
    except Exception as e:
        logger.warning("input gates failed: %s", e)
        return head + [f"input gates could not run: {e}"]


def gate_findings(messages: list) -> list:
    """Gate messages as reviewer-style findings for BundleRequiresReviewError."""
    return [{"severity": "error", "artefact_key": "evidence_inputs", "finding": m} for m in messages]
