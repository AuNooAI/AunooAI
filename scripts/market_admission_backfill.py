#!/usr/bin/env python
"""Put the articles a market already holds through the door, once.

``market_admission`` asks each article that was not collected for a market
whether it is about it, before the article is written to the market. Rows
written before 14 Nov 2026 were never asked. This asks them the same question:

- accepted: the row stays and carries the verdict;
- refused: the row moves from ``bw_market_articles`` to ``bw_market_refusals``,
  and a stored event whose every article is refused is set to 'rejected', so
  what the page and the feed read is what the market admitted.

Watch-list posts and review-written rows are not the door's paths and are left
alone (a verdict the earlier late check wrote on them is removed).

Dry run by default. ``--apply`` writes, after saving every row it removes to
``--backup`` (JSON lines).

    PYTHONPATH=. .venv/bin/python scripts/market_admission_backfill.py [--market 2]
    PYTHONPATH=. .venv/bin/python scripts/market_admission_backfill.py --apply --backup data/backups/x.jsonl
"""
import argparse
import json
import sys

from sqlalchemy import text

from app.database import get_database_instance
from app.services import market_admission as door

NOT_THE_DOORS = ("watchlist", "post_review")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--market", type=int)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup")
    ap.add_argument("--ask-limit", type=int, default=5000)
    args = ap.parse_args()
    if args.apply and not args.backup:
        ap.error("--apply needs --backup")
    conn = get_database_instance()._temp_get_connection()
    markets = conn.execute(text("""
        SELECT id, name, COALESCE(config->'collection'->>'topic_name', 'Market Monitoring ' || name)
        FROM bw_markets WHERE enabled AND COALESCE(config->>'post_relevance', 'true') <> 'false'
          AND (:m IS NULL OR id = :m) ORDER BY id"""), {"m": args.market}).fetchall()
    backup = open(args.backup, "a") if args.apply else None
    for mid, name, topic in markets:
        rows = [dict(r) for r in conn.execute(text("""
            SELECT ma.id, a.uri, a.title, a.summary, a.topic, a.bias_source, ma.method,
                   ma.review_check->'relevance' AS verdict, a.topic_alignment_score AS alignment
              FROM bw_market_articles ma JOIN articles a ON a.uri = ma.article_uri
             WHERE ma.market_id = :m AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
               AND (COALESCE(a.topic, '') <> :t OR a.topic_alignment_score < :floor)"""),
            {"m": mid, "t": topic, "floor": door.PLATFORM_FLOOR}).mappings().all()]
        stay = strip = asked = accepted = unanswered = 0
        refuse = []
        about = None
        for r in rows:
            v = r["verdict"] if isinstance(r["verdict"], dict) else None
            if r["method"] in NOT_THE_DOORS:
                if v and v.get("engine") in ("jev_outside_article", door.ENGINE):
                    strip += 1
                    if args.apply:
                        conn.execute(text("UPDATE bw_market_articles SET review_check = review_check - 'relevance' WHERE id = :i"), {"i": r["id"]})
                continue
            if v is None:
                if asked >= args.ask_limit or not args.apply:
                    unanswered += 1 if args.apply else 0
                    asked += 0 if args.apply else 1
                    continue
                about = about or door.Door(conn, mid, topic).about()
                asked += 1
                v = door.ask(r["title"] or "", r["summary"] or "", about)
                if v is None:
                    unanswered += 1
                    continue
                v.update({"topic": topic, "entered_by": r["method"]})
                if v["accepted"]:
                    conn.execute(text("""UPDATE bw_market_articles SET review_check = COALESCE(review_check, '{}'::jsonb)
                                         || jsonb_build_object('relevance', CAST(:v AS JSONB)) WHERE id = :i"""),
                                 {"v": json.dumps(v, default=str), "i": r["id"]})
            if v.get("accepted"):
                accepted += 1; stay += 1
            else:
                refuse.append((r, v))
        print(f"market {mid} {name}: {len(rows)} articles from another topic or accepted under a lowered floor; "
              f"{stay} admitted, {len(refuse)} refused, {strip} watch-list/review rows left alone"
              + (f", {asked} never asked (asked on --apply)" if not args.apply and asked else "")
              + (f", {unanswered} unanswered" if unanswered else ""))
        if not args.apply:
            continue
        uris = [r["uri"] for r, _ in refuse]
        full = conn.execute(text("SELECT * FROM bw_market_articles WHERE market_id = :m AND article_uri = ANY(:u)"),
                            {"m": mid, "u": uris}).fetchall()
        for row in full:
            backup.write(json.dumps(dict(row._mapping), default=str) + "\n")
        for r, v in refuse:
            door.refuse(conn, mid, r["uri"], v, r["method"])
        conn.execute(text("DELETE FROM bw_market_articles WHERE market_id = :m AND article_uri = ANY(:u)"),
                     {"m": mid, "u": uris})
        # Stored events that rest only on refused articles.
        dead = [r[0] for r in conn.execute(text("""
            SELECT me.id FROM bw_market_events me
             WHERE me.market_id = :m AND me.status = 'active' AND me.entity_event_id IS NOT NULL
               AND EXISTS (SELECT 1 FROM bw_entity_event_evidence ev
                            WHERE ev.event_id = me.entity_event_id AND ev.article_uri IS NOT NULL)
               AND NOT EXISTS (SELECT 1 FROM bw_entity_event_evidence ev
                                WHERE ev.event_id = me.entity_event_id
                                  AND (ev.article_uri IS NULL
                                       OR NOT EXISTS (SELECT 1 FROM bw_market_refusals rf
                                                       WHERE rf.market_id = :m AND rf.article_uri = ev.article_uri)))
        """), {"m": mid}).fetchall()]
        if dead:
            conn.execute(text("UPDATE bw_market_events SET status = 'rejected', updated_at = NOW() WHERE id = ANY(:i)"), {"i": dead})
        conn.commit()
        print(f"   moved {len(uris)} articles to the refusals; {len(dead)} stored events that rested only on them set to rejected")
    # Articles collected for a market's own topic that ingest's relevance
    # check rejected: the door refuses them now, so the ones already written
    # move out the same way.
    from app.services.article_visibility import decision_sql
    from app.services import entity_events
    for mid, name, topic in markets:
        rows = conn.execute(text(f"""
            SELECT ma.article_uri FROM bw_market_articles ma JOIN articles a ON a.uri = ma.article_uri
             WHERE ma.market_id = :m AND a.topic = :t AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
               AND ma.method NOT IN ('watchlist', 'post_review')
               AND NOT {decision_sql('a')}"""), {"m": mid, "t": topic}).fetchall()
        uris = [r[0] for r in rows]
        print(f"market {mid} {name}: {len(uris)} articles collected for it that ingest had rejected")
        if not args.apply or not uris:
            continue
        for row in conn.execute(text("SELECT * FROM bw_market_articles WHERE market_id = :m AND article_uri = ANY(:u)"),
                                {"m": mid, "u": uris}).fetchall():
            backup.write(json.dumps(dict(row._mapping), default=str) + "\n")
        for u in uris:
            door.refuse(conn, mid, u, {"engine": door.INGEST_ENGINE}, "own_topic")
        conn.execute(text("DELETE FROM bw_market_articles WHERE market_id = :m AND article_uri = ANY(:u)"),
                     {"m": mid, "u": uris})
        conn.commit()

    # Evidence: an event must not rest on an article no market admitted.
    ev = conn.execute(text("""
        SELECT ev.id, ev.event_id FROM bw_entity_event_evidence ev
         WHERE ev.article_uri IS NOT NULL
           AND EXISTS (SELECT 1 FROM bw_market_refusals rf WHERE rf.article_uri = ev.article_uri)
           AND NOT EXISTS (SELECT 1 FROM bw_market_articles ma WHERE ma.article_uri = ev.article_uri)
    """)).fetchall()
    events = sorted({r[1] for r in ev})
    print(f"evidence: {len(ev)} rows on {len(events)} events cite an article every market refused"
          + ("" if args.apply else " (counted before the step above is applied)"))
    if args.apply and ev:
        for row in conn.execute(text("SELECT * FROM bw_entity_event_evidence WHERE id = ANY(:i)"),
                                {"i": [r[0] for r in ev]}).fetchall():
            backup.write(json.dumps({"_table": "bw_entity_event_evidence", **dict(row._mapping)}, default=str) + "\n")
        conn.execute(text("DELETE FROM bw_entity_event_evidence WHERE id = ANY(:i)"), {"i": [r[0] for r in ev]})
        emptied = [r[0] for r in conn.execute(text("""
            SELECT e.id FROM bw_entity_events e WHERE e.id = ANY(:i)
               AND NOT EXISTS (SELECT 1 FROM bw_entity_event_evidence x WHERE x.event_id = e.id)"""),
            {"i": events}).fetchall()]
        if emptied:
            conn.execute(text("UPDATE bw_entity_events SET status = 'rejected', updated_at = NOW() WHERE id = ANY(:i)"), {"i": emptied})
            conn.execute(text("UPDATE bw_market_events SET status = 'rejected', updated_at = NOW() WHERE entity_event_id = ANY(:i)"), {"i": emptied})
        for eid in events:
            if eid not in emptied:
                entity_events.recompute_corroboration(conn, eid)
                entity_events.project_to_markets(conn, eid)
        conn.commit()
        print(f"   removed; {len(emptied)} events left with no evidence set to rejected, {len(events) - len(emptied)} recounted")
    if backup:
        backup.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
