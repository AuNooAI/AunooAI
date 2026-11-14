#!/usr/bin/env python
"""Repair timeline events recorded before 13 Nov 2026.

Two things were wrong with the events the daily extraction wrote:

1. Every event was dated the day we collected its articles, whatever day
   those articles were published. This re-dates each extracted event to the
   publication day of the newest article it cites (``evidence_date``).
2. The same event told again under a reworded title, or more than 14 days
   later, was stored as a second event. This folds each repeat into the
   event it repeats (``timeline_same_event``): the first row takes the
   repeat's articles, occurrence count and last-seen date, and the repeat row
   is deleted.
3. A market's "new sources" and "coverage spike" events were computed over
   articles that are no longer in the market's scope (phrase matches nobody
   had reviewed: Amazon's Ring drone was five "new sources" for the SOC
   market on 11 November). Each such event is computed again for its day
   under the current scope rule: rewritten if it still holds, deleted if not.

Dry run by default: prints what would change. ``--apply`` writes, after
saving every row it touches to ``--backup`` (JSON lines).

    PYTHONPATH=. .venv/bin/python scripts/timeline_redate_and_merge.py
    PYTHONPATH=. .venv/bin/python scripts/timeline_redate_and_merge.py --apply --backup /path/rows.jsonl
"""
import argparse
import json
import sys
from collections import defaultdict
from datetime import date, datetime

from sqlalchemy import text

from app.database import get_database_instance
from app.services.timeline_events import (
    _detect_source_shift, _detect_volume_spike, _fetch_day_articles, _published_day, evidence_date)
from app.services.timeline_same_event import find_earlier


def _uris(v):
    if isinstance(v, list):
        return v
    try:
        out = json.loads(v or "[]")
        return out if isinstance(out, list) else []
    except (TypeError, ValueError):
        return []


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup")
    ap.add_argument("--scope", help="only this scope_id")
    ap.add_argument("--show", type=int, default=25)
    args = ap.parse_args()
    if args.apply and not args.backup:
        ap.error("--apply needs --backup")

    conn = get_database_instance()._temp_get_connection()
    q = ("SELECT id, scope_type, scope_id, title, event_date, last_seen_date, occurrence_count, "
         "article_uris, article_count, created_at, superseded_by_id FROM timeline_events "
         "WHERE event_subtype = 'llm_extracted' AND granularity = 'daily'")
    p = {}
    if args.scope:
        q += " AND scope_id = :s"; p["s"] = args.scope
    rows = [dict(r._mapping) for r in conn.execute(text(q + " ORDER BY id"), p).fetchall()]
    all_uris = sorted({u for r in rows for u in _uris(r["article_uris"])})
    published = {}
    for i in range(0, len(all_uris), 2000):
        for uri, pub in conn.execute(text(
                "SELECT uri, publication_date FROM articles WHERE uri = ANY(:u)"),
                {"u": all_uris[i:i + 2000]}).fetchall():
            published[uri] = _published_day(pub)

    redated = []
    for r in rows:
        cited = [{"published": published.get(u)} for u in _uris(r["article_uris"])]
        new_day = evidence_date(cited, r["event_date"]) if cited else r["event_date"]
        if new_day < r["event_date"]:
            redated.append((r, r["event_date"], new_day))
            r["new_event_date"] = new_day

    by_scope = defaultdict(list)
    for r in rows:
        by_scope[(r["scope_type"], r["scope_id"])].append(r)
    merges = []
    for scope, evs in by_scope.items():
        kept = []
        for r in evs:
            seen_day = r["last_seen_date"] or r["event_date"]
            hit = find_earlier(r["title"], seen_day,
                               [{"title": k["title"], "event_date": k["last_seen_date"] or k["event_date"],
                                 "row": k} for k in kept])
            if hit:
                first = hit[0]["row"]
                merges.append((first, r, hit[1]))
                # The kept row now covers the repeat's reports too.
                first["last_seen_date"] = max(first["last_seen_date"] or first["event_date"], seen_day)
                first["occurrence_count"] = (first["occurrence_count"] or 1) + (r["occurrence_count"] or 1)
                first["article_uris"] = list(dict.fromkeys(_uris(first["article_uris"]) + _uris(r["article_uris"])))[:50]
                first["article_count"] = (first["article_count"] or 0) + (r["article_count"] or 0)
                first["new_event_date"] = min(first.get("new_event_date") or first["event_date"],
                                              r.get("new_event_date") or r["event_date"])
                first["touched"] = True
            else:
                kept.append(r)

    print(f"{len(rows)} extracted daily events; {len(redated)} dated later than their newest "
          f"cited article; {len(merges)} repeat an earlier event")
    gaps = sorted(((old - new).days for _, old, new in redated), reverse=True)
    if gaps:
        print(f"  re-dated by: 1-3 days {sum(1 for g in gaps if g <= 3)}, 4-30 days "
              f"{sum(1 for g in gaps if 3 < g <= 30)}, over 30 days {sum(1 for g in gaps if g > 30)}; "
              f"largest {gaps[0]} days")
    print("\nLargest date corrections:")
    for r, old, new in sorted(redated, key=lambda x: (x[2] - x[1]).days)[:args.show]:
        print(f"  #{r['id']} [{r['scope_id'][:30]}] {old} -> {new}  {r['title'][:90]}")
    print("\nRepeats folded into the first report:")
    for first, rep, why in merges[:args.show * 2]:
        print(f"  #{rep['id']} {rep['event_date']} {rep['title'][:80]}\n     -> #{first['id']} "
              f"{first['event_date']} {first['title'][:80]}  ({why})")
    # 3. collection events on market topics, recomputed under the current scope
    market_topics = [r[0] for r in conn.execute(text(
        "SELECT COALESCE(config->'collection'->>'topic_name', 'Market Monitoring ' || name) "
        "FROM bw_markets")).fetchall()]
    q3 = ("SELECT id, scope_id, event_type, title, event_date, article_uris FROM timeline_events "
          "WHERE scope_type = 'topic' AND scope_id = ANY(:t) AND granularity = 'daily' "
          "AND event_type IN ('source_shift', 'volume_spike')")
    p3 = {"t": market_topics}
    if args.scope:
        q3 += " AND scope_id = :s"; p3["s"] = args.scope
    drop3, rewrite3, keep3 = [], [], 0
    day_cache = {}
    for eid, sid, etype, title, day, cited in conn.execute(text(q3 + " ORDER BY id"), p3).fetchall():
        key = (sid, day)
        if key not in day_cache:
            day_cache[key] = _fetch_day_articles(conn, "topic", sid, day)
        arts = day_cache[key]
        now = None
        if arts:
            now = (_detect_source_shift(conn, "topic", sid, day, arts) if etype == "source_shift"
                   else _detect_volume_spike(conn, "topic", sid, day, len(arts), arts))
        if now is None:
            drop3.append((eid, sid, day, title))
        elif now["title"] != title or (etype == "source_shift" and
                                       sorted(_uris(cited)) != sorted((now.get("article_uris") or [])[:50])):
            rewrite3.append((eid, sid, day, title, now))
        else:
            keep3 += 1
    print(f"\nNew-source and spike events on market topics: {keep3} unchanged, "
          f"{len(rewrite3)} to rewrite, {len(drop3)} no longer hold")
    for eid, sid, day, title in drop3[:args.show]:
        print(f"  drop    #{eid} {day} {title[:95]}")
    for eid, sid, day, title, now in rewrite3[:args.show]:
        print(f"  rewrite #{eid} {day} {title[:70]}\n       -> {now['title'][:95]}")

    if not args.apply:
        print("\nDry run. Nothing written.")
        return 0

    touched_ids = sorted({r["id"] for r, _, _ in redated} | {f["id"] for f, _, _ in merges}
                         | {r["id"] for _, r, _ in merges}
                         | {x[0] for x in drop3} | {x[0] for x in rewrite3})
    full = conn.execute(text("SELECT * FROM timeline_events WHERE id = ANY(:i)"),
                        {"i": touched_ids}).fetchall()
    with open(args.backup, "w") as fh:
        for row in full:
            fh.write(json.dumps(dict(row._mapping), default=str) + "\n")
    print(f"\nSaved {len(full)} rows to {args.backup}")

    gone = {r["id"] for _, r, _ in merges}
    try:
        if gone:
            conn.execute(text("UPDATE timeline_events SET superseded_by_id = NULL "
                              "WHERE superseded_by_id = ANY(:i)"), {"i": sorted(gone)})
            conn.execute(text("DELETE FROM timeline_events WHERE id = ANY(:i)"), {"i": sorted(gone)})
        for r in rows:
            if r["id"] in gone:
                continue
            if r.get("touched"):
                conn.execute(text("""
                    UPDATE timeline_events SET event_date = :d, last_seen_date = :ls,
                           occurrence_count = :oc, article_uris = CAST(:u AS jsonb), article_count = :n
                    WHERE id = :i"""),
                    {"d": r.get("new_event_date") or r["event_date"], "ls": r["last_seen_date"],
                     "oc": r["occurrence_count"], "u": json.dumps(r["article_uris"]),
                     "n": r["article_count"], "i": r["id"]})
            elif r.get("new_event_date"):
                conn.execute(text("""
                    UPDATE timeline_events
                    SET event_date = :d, last_seen_date = COALESCE(last_seen_date, :old)
                    WHERE id = :i"""),
                    {"d": r["new_event_date"], "old": r["event_date"], "i": r["id"]})
        if drop3:
            ids3 = [x[0] for x in drop3]
            conn.execute(text("UPDATE timeline_events SET superseded_by_id = NULL "
                              "WHERE superseded_by_id = ANY(:i)"), {"i": ids3})
            conn.execute(text("DELETE FROM timeline_events WHERE id = ANY(:i)"), {"i": ids3})
        for eid, sid, day, title, now in rewrite3:
            conn.execute(text("""
                UPDATE timeline_events SET title = :t, description = :d, significance = :sig,
                       event_data = CAST(:ed AS jsonb), article_uris = CAST(:u AS jsonb)
                WHERE id = :i"""),
                {"t": now["title"][:500], "d": now.get("description") or "",
                 "sig": now.get("significance", "medium"), "ed": json.dumps(now.get("event_data") or {}),
                 "u": json.dumps((now.get("article_uris") or [])[:50]), "i": eid})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    print(f"Applied: {len(redated)} re-dated, {len(gone)} repeats folded and removed, "
          f"{len(drop3)} collection events removed, {len(rewrite3)} rewritten.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
