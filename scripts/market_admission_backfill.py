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


POLICY = "one-question-2026-11-15"
#: Rows the one question does not decide: a followed account's post is the
#: follow review's, and a vendor's LinkedIn post has its own question.
_NOT_THE_QUESTIONS = "(ma.method = 'watchlist' OR COALESCE(a.bias_source, '') = 'vendor:linkedin')"


def one_question(conn, market_id, topic, *, answers=None, apply=False, backup=None,
                 workers=4, asker=None, save_to=None, out=print):
    """Put every article in the market's list or its refusals to the one
    market question and make the two tables say what it answered.

    Until 15 Nov 2026 the collection step's relevance score decided for
    articles collected for the market's own topic: admitted unasked at 0.4,
    refused unasked when rejected. This pass asks them all.

    - Refused, and the question says yes: the article joins the list with the
      verdict on its row, and the refusal is removed.
    - Refused, and it says no: the refusal now records the question's answer.
    - In the list, never asked: a yes is stamped on the row; a no moves the
      article to the refusals.
    - In the list and already asked: left alone. An article is asked once.
    - No answer: nothing changes.

    ``answers`` is a list of ``{"uri", "answer"}`` from an earlier dry run; an
    article in it is not asked again."""
    from concurrent.futures import ThreadPoolExecutor
    from datetime import datetime, timezone
    from app.routes.brand_watcher_routes import _mentions
    from app.services import market_corpus as mc

    asker = asker or door.ask
    known = {a["uri"]: a["answer"] for a in (answers or []) if a.get("answer") is not None}
    rows = [dict(r) for r in conn.execute(text(f"""
        SELECT a.uri, a.title, a.summary, a.topic, 'held' AS state, ma.method,
               (ma.review_check->'relevance'->>'engine') AS asked_by
          FROM bw_market_articles ma JOIN articles a ON a.uri = ma.article_uri
         WHERE ma.market_id = :m AND NOT {_NOT_THE_QUESTIONS}
        UNION ALL
        SELECT a.uri, a.title, a.summary, a.topic, 'refused', rf.entered_by, rf.engine
          FROM bw_market_refusals rf JOIN articles a ON a.uri = rf.article_uri
         WHERE rf.market_id = :m AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
           AND NOT EXISTS (SELECT 1 FROM bw_market_articles ma WHERE ma.market_id = :m AND ma.article_uri = a.uri)
    """), {"m": market_id}).mappings().all()]
    gate = door.Door(conn, market_id, topic)
    about = gate.about()
    profiles = door.vendor_profiles(conn, market_id)
    vendors = mc.vendor_name_terms(conn, market_id)
    domains = mc._domain_brands(conn, market_id)

    def tie(r):
        host = mc._host(r["uri"])
        for d in sorted(domains, key=len, reverse=True):
            if host and (host == d or host.endswith("." + d)):
                return int(domains[d]), "owned_page", True
        hits = mc._vendor_hits(mc._matchable(f"{r['title'] or ''} {r['summary'] or ''}"), vendors)
        if hits:
            return int(hits[0][0]["brand_id"]), "vendor_name", _mentions(r["title"] or "", hits[0][1])
        return None, "phrase", False

    # Held rows the question has already answered are not asked again.
    todo = [r for r in rows if not (r["state"] == "held" and r["asked_by"] in (door.ENGINE, door.OPERATOR_ENGINE))]

    def answer(r):
        if r["uri"] in known:
            return known[r["uri"]]
        bid, _, _ = tie(r)
        v = asker(r["title"] or "", r["summary"] or "", about, profiles.get(bid) if bid else None)
        return None if v is None else v["score"]

    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        scores = list(ex.map(answer, todo))
    if save_to:
        json.dump([{"uri": r["uri"], "answer": s} for r, s in zip(todo, scores)], open(save_to, "w"))

    c = {"in the list or refused": len(rows), "already asked and left alone": len(rows) - len(todo),
         "asked": len(todo), "unanswered": 0, "refused and now admitted": 0, "refused and still refused": 0,
         "in the list and confirmed": 0, "in the list and now refused": 0}
    now = datetime.now(timezone.utc).isoformat()
    leaving = []
    for r, s in zip(todo, scores):
        if s is None:
            c["unanswered"] += 1
            continue
        bid, route, in_title = tie(r)
        yes = s >= 0.5
        verdict = {"accepted": yes, "score": round(float(s), 3), "threshold": 0.5, "engine": door.ENGINE,
                   "policy": POLICY, "topic": topic, "entered_by": route, "read_at": now}
        key = (("refused and now admitted" if yes else "refused and still refused") if r["state"] == "refused"
               else ("in the list and confirmed" if yes else "in the list and now refused"))
        c[key] += 1
        if not apply:
            continue
        if r["state"] == "refused":
            old = conn.execute(text("SELECT * FROM bw_market_refusals WHERE market_id = :m AND article_uri = :u"),
                               {"m": market_id, "u": r["uri"]}).mappings().first()
            if old is None:
                continue
            if yes:
                backup.write(json.dumps({"_table": "bw_market_refusals", "_action": "refusal_removed",
                                         **{k: old[k] for k in REFUSAL_COLUMNS}}, default=str) + "\n")
                backup.write(json.dumps({"_table": "bw_market_articles", "_action": "article_admitted",
                                         "market_id": market_id, "article_uri": r["uri"]}) + "\n")
                by_name = route == "vendor_name"
                conn.execute(text("""
                    INSERT INTO bw_market_articles
                        (market_id, article_uri, matched_terms, title_terms, body_terms, score, method, origin)
                    VALUES (:m, :uri, '{}', :tt, :bt, :score, :method, :origin)
                    ON CONFLICT (market_id, article_uri) DO NOTHING"""),
                    {"m": market_id, "uri": r["uri"], "tt": 1 if in_title else 0, "bt": 0 if in_title else 1,
                     "score": mc.TITLE_WEIGHT if (in_title or not by_name) else mc.BODY_WEIGHT,
                     "method": {"owned_page": mc.OWNED_DOMAIN_METHOD, "vendor_name": mc.NAME_MATCH_CORPUS_METHOD}.get(route, "term_match"),
                     "origin": "collected" if (topic and r["topic"] == topic) else "corpus"})
                conn.execute(text("""UPDATE bw_market_articles
                                        SET review_check = COALESCE(review_check, '{}'::jsonb)
                                            || jsonb_build_object('relevance', CAST(:v AS JSONB))
                                      WHERE market_id = :m AND article_uri = :uri"""),
                             {"m": market_id, "uri": r["uri"], "v": json.dumps(verdict)})
                conn.execute(text("DELETE FROM bw_market_refusals WHERE market_id = :m AND article_uri = :uri"),
                             {"m": market_id, "uri": r["uri"]})
            else:
                backup.write(json.dumps({"_table": "bw_market_refusals", "_action": "refusal_updated",
                                         **{k: old[k] for k in REFUSAL_COLUMNS}}, default=str) + "\n")
                conn.execute(text("""UPDATE bw_market_refusals
                                        SET score = :s, threshold = 0.5, engine = :e, asked_at = NOW()
                                      WHERE market_id = :m AND article_uri = :u"""),
                             {"s": verdict["score"], "e": door.ENGINE, "m": market_id, "u": r["uri"]})
        elif yes:
            conn.execute(text("""UPDATE bw_market_articles
                                    SET review_check = COALESCE(review_check, '{}'::jsonb)
                                        || jsonb_build_object('relevance', CAST(:v AS JSONB))
                                  WHERE market_id = :m AND article_uri = :uri"""),
                         {"m": market_id, "uri": r["uri"], "v": json.dumps(verdict)})
        else:
            leaving.append((r, verdict))
        conn.commit()
    if apply and leaving:
        uris = [r["uri"] for r, _ in leaving]
        for row in conn.execute(text("SELECT * FROM bw_market_articles WHERE market_id = :m AND article_uri = ANY(:u)"),
                                {"m": market_id, "u": uris}).fetchall():
            backup.write(json.dumps({"_table": "bw_market_articles", "_action": "article_refused",
                                     **dict(row._mapping)}, default=str) + "\n")
        conn.execute(text("DELETE FROM bw_market_articles WHERE market_id = :m AND article_uri = ANY(:u)"),
                     {"m": market_id, "u": uris})
        for r, v in leaving:
            door.refuse(conn, market_id, r["uri"], v, v["entered_by"])
        conn.commit()
    return c


def restore_events(conn, backup_paths, *, apply=False, out=print):
    """Put back event evidence a clean-up removed, where its article is in a
    market's list again, and bring the event back with it."""
    from app.services import entity_events

    saved = {}
    for path in backup_paths:
        for line in open(path):
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if rec.get("_table") == "bw_entity_event_evidence" and rec.get("article_uri"):
                saved[int(rec["id"])] = rec
    if not saved:
        out("events: no backed-up evidence given")
        return {"evidence": 0, "events": 0}
    uris = sorted({r["article_uri"] for r in saved.values()})
    in_a_market = {r[0] for r in conn.execute(text(
        "SELECT DISTINCT article_uri FROM bw_market_articles WHERE article_uri = ANY(:u)"), {"u": uris}).fetchall()}
    have = {r[0] for r in conn.execute(text(
        "SELECT id FROM bw_entity_event_evidence WHERE id = ANY(:i)"), {"i": list(saved)}).fetchall()}
    back = [r for i, r in saved.items() if r["article_uri"] in in_a_market and i not in have]
    events = sorted({int(r["event_id"]) for r in back})
    out(f"events: {len(saved)} backed-up evidence rows; {len(back)} cite an article that is in a market again, on {len(events)} events")
    if not apply or not back:
        return {"evidence": len(back), "events": len(events)}
    cols = [c for c in back[0] if not c.startswith("_")]
    alive = {r[0] for r in conn.execute(text("SELECT id FROM bw_entity_events WHERE id = ANY(:i)"), {"i": events}).fetchall()}
    for r in back:
        if int(r["event_id"]) not in alive:
            continue
        conn.execute(text(f"INSERT INTO bw_entity_event_evidence ({', '.join(cols)}) "
                          f"VALUES ({', '.join(':' + c for c in cols)}) ON CONFLICT DO NOTHING"),
                     {c: r.get(c) for c in cols})
    conn.execute(text("""UPDATE bw_entity_events SET status = 'active', updated_at = NOW()
                          WHERE id = ANY(:i) AND status = 'rejected'"""), {"i": events})
    for eid in events:
        if eid in alive:
            entity_events.recompute_corroboration(conn, eid)
            entity_events.project_to_markets(conn, eid)
    conn.commit()
    out(f"   put back; {len(alive & set(events))} events live again")
    return {"evidence": len(back), "events": len(events)}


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
    ap.add_argument("--one-question", action="store_true",
                    help="put every article in a market's list or refusals to the one market question")
    ap.add_argument("--answers", help="with --one-question: a file of answers from an earlier dry run, used instead of asking again")
    ap.add_argument("--save-answers", help="with --one-question: write the answers here")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--restore-from", action="append",
                    help="with --one-question: backup file(s) holding withdrawn event evidence to put back where its article is in a market again")
    ap.add_argument("--refused-held", action="store_true",
                    help="remove articles that are both in a market's list and in its refusals (runs alone)")
    args = ap.parse_args()
    if args.apply and not args.backup and not (args.restore_from and not args.one_question):
        ap.error("--apply needs --backup")
    conn = get_database_instance()._temp_get_connection()
    if args.undo_reask:
        undo_reask(conn, args.undo_reask)
        return 0
    markets = conn.execute(text("""
        SELECT id, name, COALESCE(config->'collection'->>'topic_name', 'Market Monitoring ' || name)
        FROM bw_markets WHERE enabled AND COALESCE(config->>'post_relevance', 'true') <> 'false'
          AND (:m IS NULL OR id = :m) ORDER BY id"""), {"m": args.market}).fetchall()
    backup = open(args.backup, "a") if (args.apply and args.backup) else None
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
    if args.restore_from and not args.one_question:
        restore_events(conn, args.restore_from, apply=args.apply)
        return 0
    if not args.one_question:
        ap.error("choose a pass: --one-question, --reask-vendor, --refused-held or --undo-reask")
    answers = json.load(open(args.answers)) if args.answers else None
    for mid, name, topic in markets:
        print(f"market {mid} {name}:")
        c = one_question(conn, mid, topic, answers=answers, apply=args.apply, backup=backup,
                         workers=args.workers, save_to=args.save_answers)
        print("   " + ", ".join(f"{k} {v}" for k, v in c.items()))
    clean_evidence(conn, args.apply, backup)
    restore_events(conn, args.restore_from or [], apply=args.apply)
    if backup:
        backup.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
