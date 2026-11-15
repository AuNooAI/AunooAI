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

``--reask-vendor`` is a separate pass and runs alone. The question for an
article that names a tracked vendor, or sits on its site, changed on 15 Nov
2026 (docs/MARKET_ADMISSION_VENDOR_NEWS_SPEC.md): it is now told what the
vendor sells, and counts a rebrand, a certification and a release of the
in-market product. The scan will not ask the earlier refusals again by itself
(a refused vendor page is already linked and tagged, so the scan skips it), so
this pass asks them: a yes moves the article into the market, a no updates the
refusal. Its dry run makes model calls and writes nothing. ``--undo-reask``
reverses a run from its backup file.

    ... --market 2 --reask-vendor [--uri URI ...]
    ... --market 2 --reask-vendor --apply --backup data/backups/reask.jsonl
    ... --undo-reask data/backups/reask.jsonl
"""
import argparse
import json
import sys

from sqlalchemy import text

from app.database import get_database_instance
from app.services import market_admission as door

NOT_THE_DOORS = ("watchlist", "post_review")
VENDOR_ROUTES = ("vendor_name", "owned_page", "owned_domain")
REFUSAL_COLUMNS = ("market_id", "article_uri", "score", "threshold", "engine", "model",
                   "entered_by", "asked_at")


def _find_vendor(route, row, vendors, domains):
    """``(brand_id, name_in_title)`` the way the scan finds it, or ``None``."""
    from app.routes.brand_watcher_routes import _mentions
    from app.services import market_corpus as mc

    if route == "vendor_name":
        hits = mc._vendor_hits(mc._matchable(f"{row['title'] or ''} {row['summary'] or ''}"), vendors)
        if hits:
            vendor, term = hits[0]
            return int(vendor["brand_id"]), _mentions(row["title"] or "", term)
    host = mc._host(row["uri"])
    for d in sorted(domains, key=len, reverse=True):
        if host and (host == d or host.endswith("." + d)):
            return int(domains[d]), True
    return None


def reask_vendor(conn, market_id, topic, *, asker=None, apply=False, backup=None,
                 uris=None, limit=5000, out=print):
    """Ask the model's earlier refusals on the vendor routes again, under the
    current question. Returns the counts. Writes only when ``apply``."""
    from datetime import datetime, timezone
    from app.services import market_corpus as mc

    asker = asker or door.ask
    rows = [dict(r) for r in conn.execute(text("""
        SELECT rf.market_id, rf.article_uri, rf.score, rf.threshold, rf.engine, rf.model,
               rf.entered_by, rf.asked_at, a.uri, a.title, a.summary, a.topic
          FROM bw_market_refusals rf JOIN articles a ON a.uri = rf.article_uri
         WHERE rf.market_id = :m AND rf.engine = :engine AND rf.entered_by = ANY(:routes)
           AND (CAST(:uris AS TEXT[]) IS NULL OR rf.article_uri = ANY(CAST(:uris AS TEXT[])))
         ORDER BY rf.article_uri"""),
        {"m": market_id, "engine": door.ENGINE, "routes": list(VENDOR_ROUTES),
         "uris": list(uris) if uris else None}).mappings().all()]
    counts = {"refusals": len(rows), "asked": 0, "admitted": 0, "still_refused": 0,
              "unanswered": 0, "no_vendor": 0, "waiting": 0}
    if not rows:
        return counts
    gate = door.Door(conn, market_id, topic)
    about = gate.about()
    vendors = mc.vendor_name_terms(conn, market_id)
    domains = mc._domain_brands(conn, market_id)
    for r in rows:
        found = _find_vendor(r["entered_by"], r, vendors, domains)
        if found is None:
            counts["no_vendor"] += 1
            continue
        if counts["asked"] >= limit:
            counts["waiting"] += 1
            continue
        brand_id, in_title = found
        counts["asked"] += 1
        v = asker(r["title"] or "", r["summary"] or "", about, gate.vendor(brand_id))
        if v is None:
            counts["unanswered"] += 1
            continue
        old = {k: r[k] for k in REFUSAL_COLUMNS}
        if uris:
            out(f"   {v['score']:.2f} (was {float(r['score'] or 0):.2f})  {(r['title'] or '')[:100]}")
        if not v.get("accepted"):
            counts["still_refused"] += 1
            if apply:
                backup.write(json.dumps({"_table": "bw_market_refusals", "_action": "refusal_updated", **old}, default=str) + "\n")
                conn.execute(text("""UPDATE bw_market_refusals
                                        SET score = :s, threshold = :t, model = :model, asked_at = NOW()
                                      WHERE market_id = :m AND article_uri = :u"""),
                             {"s": v.get("score"), "t": v.get("threshold"), "model": v.get("model"),
                              "m": market_id, "u": r["uri"]})
                conn.commit()
            continue
        counts["admitted"] += 1
        if not uris:
            out(f"   in {v['score']:.2f} (was {float(r['score'] or 0):.2f})  {(r['title'] or '')[:100]}")
        if not apply:
            continue
        by_name = r["entered_by"] == "vendor_name"
        v.update({"topic": topic, "entered_by": r["entered_by"],
                  "read_at": datetime.now(timezone.utc).isoformat()})
        backup.write(json.dumps({"_table": "bw_market_refusals", "_action": "refusal_removed", **old}, default=str) + "\n")
        backup.write(json.dumps({"_table": "bw_market_articles", "_action": "article_admitted",
                                 "market_id": market_id, "article_uri": r["uri"]}) + "\n")
        conn.execute(text("""
            INSERT INTO bw_market_articles
                (market_id, article_uri, matched_terms, title_terms, body_terms, score, method, origin)
            VALUES (:m, :uri, '{}', :tt, :bt, :score, :method, :origin)
            ON CONFLICT (market_id, article_uri) DO NOTHING"""),
            {"m": market_id, "uri": r["uri"],
             "tt": (1 if in_title else 0) if by_name else 0,
             "bt": (0 if in_title else 1) if by_name else 0,
             "score": (mc.TITLE_WEIGHT if in_title else mc.BODY_WEIGHT) if by_name else mc.TITLE_WEIGHT,
             "method": mc.NAME_MATCH_CORPUS_METHOD if by_name else mc.OWNED_DOMAIN_METHOD,
             "origin": "collected" if (by_name and topic and r["topic"] == topic) else "corpus"})
        conn.execute(text("""UPDATE bw_market_articles
                                SET review_check = COALESCE(review_check, '{}'::jsonb)
                                    || jsonb_build_object('relevance', CAST(:v AS JSONB))
                              WHERE market_id = :m AND article_uri = :uri"""),
                     {"m": market_id, "uri": r["uri"], "v": json.dumps(v, default=str)})
        conn.execute(text("DELETE FROM bw_market_refusals WHERE market_id = :m AND article_uri = :uri"),
                     {"m": market_id, "uri": r["uri"]})
        conn.commit()
    return counts


def remove_refused_held(conn, market_id, *, apply=False, backup=None, out=print):
    """Take out of a market's list every article that is also in its
    refusals. The vendor-content review wrote refused vendor pages back
    until 15 Nov 2026 (``market_post_review.candidates``). Followed accounts'
    posts and LinkedIn posts are not the door's and are left."""
    rows = conn.execute(text("""
        SELECT ma.* FROM bw_market_articles ma
          JOIN bw_market_refusals rf ON rf.market_id = ma.market_id AND rf.article_uri = ma.article_uri
          JOIN articles a ON a.uri = ma.article_uri
         WHERE ma.market_id = :m AND ma.method <> 'watchlist'
           AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'"""), {"m": market_id}).fetchall()
    shown = sum(1 for r in rows if r._mapping.get("review_verdict") in ("signal", "commentary"))
    out(f"   {len(rows)} articles both in the list and in the refusals ({shown} read as signal or commentary)")
    if not apply or not rows:
        return len(rows)
    for row in rows:
        backup.write(json.dumps({"_table": "bw_market_articles", "_action": "refused_removed",
                                 **dict(row._mapping)}, default=str) + "\n")
    conn.execute(text("DELETE FROM bw_market_articles WHERE id = ANY(:i)"),
                 {"i": [r._mapping["id"] for r in rows]})
    conn.commit()
    return len(rows)


def clean_evidence(conn, apply, backup, out=print):
    """An event must not rest on an article no market admitted: delete such
    evidence rows, and reject events left with none."""
    from app.services import entity_events
    # Evidence: an event must not rest on an article no market admitted.
    ev = conn.execute(text("""
        SELECT ev.id, ev.event_id FROM bw_entity_event_evidence ev
         WHERE ev.article_uri IS NOT NULL
           AND EXISTS (SELECT 1 FROM bw_market_refusals rf WHERE rf.article_uri = ev.article_uri)
           AND NOT EXISTS (SELECT 1 FROM bw_market_articles ma WHERE ma.article_uri = ev.article_uri)
    """)).fetchall()
    events = sorted({r[1] for r in ev})
    out(f"evidence: {len(ev)} rows on {len(events)} events cite an article every market refused"
          + ("" if apply else " (counted before the step above is applied)"))
    if apply and ev:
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
        out(f"   removed; {len(emptied)} events left with no evidence set to rejected, {len(events) - len(emptied)} recounted")


def undo_reask(conn, path, out=print):
    """Reverse a ``--reask-vendor --apply`` run from its backup file."""
    removed = restored = 0
    for line in open(path):
        rec = json.loads(line)
        if rec.get("_action") == "article_admitted":
            removed += conn.execute(text(
                "DELETE FROM bw_market_articles WHERE market_id = :m AND article_uri = :u"),
                {"m": rec["market_id"], "u": rec["article_uri"]}).rowcount or 0
        elif rec.get("_action") in ("refusal_removed", "refusal_updated"):
            conn.execute(text("""
                INSERT INTO bw_market_refusals (market_id, article_uri, score, threshold, engine, model, entered_by, asked_at)
                VALUES (:market_id, :article_uri, :score, :threshold, :engine, :model, :entered_by, :asked_at)
                ON CONFLICT (market_id, article_uri) DO UPDATE
                   SET score = EXCLUDED.score, threshold = EXCLUDED.threshold, engine = EXCLUDED.engine,
                       model = EXCLUDED.model, entered_by = EXCLUDED.entered_by, asked_at = EXCLUDED.asked_at"""),
                {k: rec.get(k) for k in REFUSAL_COLUMNS})
            restored += 1
    conn.commit()
    out(f"undo: {removed} admitted articles removed, {restored} refusal rows put back")
    return {"removed": removed, "restored": restored}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--market", type=int)
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--backup")
    ap.add_argument("--ask-limit", type=int, default=5000)
    ap.add_argument("--reask-vendor", action="store_true",
                    help="ask the earlier vendor-route refusals again (runs alone; its dry run makes model calls)")
    ap.add_argument("--uri", action="append", help="with --reask-vendor: only these articles")
    ap.add_argument("--undo-reask", metavar="BACKUP", help="reverse a --reask-vendor --apply run")
    ap.add_argument("--refused-held", action="store_true",
                    help="remove articles that are both in a market's list and in its refusals (runs alone)")
    args = ap.parse_args()
    if args.apply and not args.backup:
        ap.error("--apply needs --backup")
    conn = get_database_instance()._temp_get_connection()
    if args.undo_reask:
        undo_reask(conn, args.undo_reask)
        return 0
    markets = conn.execute(text("""
        SELECT id, name, COALESCE(config->'collection'->>'topic_name', 'Market Monitoring ' || name)
        FROM bw_markets WHERE enabled AND COALESCE(config->>'post_relevance', 'true') <> 'false'
          AND (:m IS NULL OR id = :m) ORDER BY id"""), {"m": args.market}).fetchall()
    backup = open(args.backup, "a") if args.apply else None
    if args.refused_held:
        for mid, name, topic in markets:
            print(f"market {mid} {name}:")
            remove_refused_held(conn, mid, apply=args.apply, backup=backup)
        clean_evidence(conn, args.apply, backup)
        if backup:
            backup.close()
        return 0
    if args.reask_vendor:
        for mid, name, topic in markets:
            print(f"market {mid} {name}:")
            c = reask_vendor(conn, mid, topic, apply=args.apply, backup=backup,
                             uris=args.uri, limit=args.ask_limit)
            print(f"   {c['refusals']} vendor-route refusals, {c['asked']} asked: {c['admitted']} "
                  f"{'admitted' if args.apply else 'would be admitted'}, {c['still_refused']} still refused, "
                  f"{c['unanswered']} unanswered, {c['no_vendor']} with no vendor found, {c['waiting']} over the ask limit")
        if backup:
            backup.close()
        return 0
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

    clean_evidence(conn, args.apply, backup)
    if backup:
        backup.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
