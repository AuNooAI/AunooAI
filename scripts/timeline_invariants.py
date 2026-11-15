#!/usr/bin/env python
"""Checks on the stored timelines that must always hold. Exit 1 if any fails.

Each check is a fault a customer found in the feed on 13 Nov 2026 before we
did. Run after the nightly timeline job and after a deploy:

    PYTHONPATH=. .venv/bin/python scripts/timeline_invariants.py [--days 30]

1. dated_after_evidence  an extracted event dated later than the newest
                         article it cites
2. repeated_event        two extracted events in one scope that are the same
                         event (timeline_same_event)
3. out_of_scope_evidence a market's new-source or spike event citing an
                         article that is not in the market's scope
4. excluded_cited        a market event citing an article an operator excluded
5. unasked_outside       an article in a market that was not collected for it
                         and was never asked whether it is about it. The door
                         (market_admission) asks before writing, so this is 0
                         unless a path into the market bypasses the door.
6. refused_still_held    an article the door refused that is still in the
                         market's list.
"""
import argparse
import json
import sys
from collections import defaultdict
from datetime import date, timedelta

from sqlalchemy import text

from app.database import get_database_instance
from app.services.timeline_events import _published_day, _topic_scope_sql, evidence_date
from app.services.timeline_same_event import find_earlier


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=30, help="check events recorded in the last N days")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    conn = get_database_instance()._temp_get_connection()
    since = date.today() - timedelta(days=args.days)
    found = defaultdict(list)

    rows = conn.execute(text("""
        SELECT id, scope_type, scope_id, title, event_date, last_seen_date, article_uris, created_at::date
        FROM timeline_events WHERE event_subtype = 'llm_extracted' AND granularity = 'daily'
        ORDER BY id""")).fetchall()
    uris = sorted({u for r in rows if r[7] >= since for u in (r[6] or [])})
    pub = {}
    for i in range(0, len(uris), 2000):
        for u, p in conn.execute(text("SELECT uri, publication_date FROM articles WHERE uri = ANY(:u)"),
                                 {"u": uris[i:i + 2000]}).fetchall():
            pub[u] = _published_day(p)
    by_scope = defaultdict(list)
    for r in rows:
        if r[7] >= since and r[6]:
            newest = evidence_date([{"published": pub.get(u)} for u in r[6]], r[4])
            if newest < r[4]:
                found["dated_after_evidence"].append(f"#{r[0]} {r[2][:30]} dated {r[4]}, newest article {newest}: {r[3][:70]}")
        by_scope[(r[1], r[2])].append(r)
    for scope, evs in by_scope.items():
        held = []
        for r in evs:
            seen = r[5] or r[4]
            if r[7] >= since:
                hit = find_earlier(r[3], seen, held)
                if hit:
                    found["repeated_event"].append(f"#{r[0]} {r[3][:60]} == #{hit[0]['id']} {hit[0]['title'][:60]} ({hit[1]})")
            held.append({"id": r[0], "title": r[3], "event_date": seen})

    topics = [r[0] for r in conn.execute(text(
        "SELECT COALESCE(config->'collection'->>'topic_name', 'Market Monitoring ' || name) FROM bw_markets")).fetchall()]
    scope_sql = _topic_scope_sql(conn)
    for eid, sid, title, cited in conn.execute(text("""
            SELECT id, scope_id, title, article_uris FROM timeline_events
            WHERE scope_type = 'topic' AND scope_id = ANY(:t) AND granularity = 'daily'
              AND event_type IN ('source_shift', 'volume_spike') AND created_at::date >= :since"""),
            {"t": topics, "since": since}).fetchall():
        cited = cited or []
        if not cited:
            continue
        ok = {r[0] for r in conn.execute(text(
            f"SELECT a.uri FROM articles a WHERE a.uri = ANY(:u) AND {scope_sql}"),
            {"u": cited, "t": sid}).fetchall()}
        bad = [u for u in cited if u not in ok]
        if bad:
            found["out_of_scope_evidence"].append(f"#{eid} {title[:60]}: {len(bad)} of {len(cited)} cited articles out of scope, e.g. {bad[0][:80]}")
    for eid, title, n in conn.execute(text("""
            SELECT e.id, e.title, count(*) FROM timeline_events e
            CROSS JOIN LATERAL jsonb_array_elements_text(e.article_uris::jsonb) u
            JOIN bw_market_articles ma ON ma.article_uri = u AND ma.review_verdict = 'excluded'
            WHERE e.scope_type = 'topic' AND e.scope_id = ANY(:t) AND e.created_at::date >= :since
            GROUP BY 1, 2"""), {"t": topics, "since": since}).fetchall():
        found["excluded_cited"].append(f"#{eid} {title[:70]}: {n} excluded article(s)")

    for mid, name, n in conn.execute(text("""
            SELECT m.id, m.name, count(*) FROM bw_market_articles ma
            JOIN articles a ON a.uri = ma.article_uri JOIN bw_markets m ON m.id = ma.market_id
            WHERE m.enabled AND COALESCE(m.config->>'post_relevance', 'true') <> 'false'
              AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
              AND COALESCE(a.topic, '') <> COALESCE(m.config->'collection'->>'topic_name',
                                                    'Market Monitoring ' || m.name)
              AND COALESCE(ma.review_verdict, '') <> 'excluded'
              AND NOT (COALESCE(ma.review_check, '{}'::jsonb) ? 'relevance')
              AND ma.method NOT IN ('watchlist', 'post_review')
            GROUP BY 1, 2""")).fetchall():
        found["unasked_outside"].append(f"market {mid} {name}: {n} articles in the market that never passed the door")
    for mid, name, n in conn.execute(text("""
            SELECT m.id, m.name, count(*) FROM bw_market_articles ma
            JOIN articles a ON a.uri = ma.article_uri JOIN bw_markets m ON m.id = ma.market_id
            WHERE m.enabled AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
              AND COALESCE(a.topic, '') <> COALESCE(m.config->'collection'->>'topic_name',
                                                    'Market Monitoring ' || m.name)
              AND ma.method NOT IN ('watchlist', 'post_review')
              AND ma.review_check->'relevance'->>'accepted' = 'false'
            GROUP BY 1, 2""")).fetchall():
        found["refused_still_held"].append(f"market {mid} {name}: {n} refused articles still in the market's list")
    # The same article in the market's list and in its refusals. Until 15 Nov
    # 2026 this rule skipped rows the vendor-content review wrote
    # (method 'post_review'), and that review was writing refused vendor
    # pages back: 491 on the AI SOC market the night after the door went in.
    # A followed account's post ('watchlist') is the judge's to admit, and a
    # LinkedIn post is never refused by the door.
    for mid, name, n in conn.execute(text("""
            SELECT m.id, m.name, count(*) FROM bw_market_articles ma
            JOIN bw_market_refusals rf ON rf.market_id = ma.market_id AND rf.article_uri = ma.article_uri
            JOIN articles a ON a.uri = ma.article_uri JOIN bw_markets m ON m.id = ma.market_id
            WHERE m.enabled AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
              AND ma.method <> 'watchlist'
            GROUP BY 1, 2""")).fetchall():
        found["refused_still_held"].append(f"market {mid} {name}: {n} articles both in the market's list and in its refusals")

    names = ("dated_after_evidence", "repeated_event", "out_of_scope_evidence", "excluded_cited",
             "unasked_outside", "refused_still_held")
    if args.json:
        print(json.dumps({n: found[n] for n in names}, indent=1))
    else:
        for n in names:
            print(f"{'FAIL' if found[n] else 'ok  '} {n}: {len(found[n])}")
            for line in found[n][:8]:
                print("      " + line)
    return 1 if any(found[n] for n in names) else 0


if __name__ == "__main__":
    sys.exit(main())
