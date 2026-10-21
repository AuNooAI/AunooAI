#!/usr/bin/env python3
"""Embed the rejected articles in the Wiley evidence window (plan Step 4.2).

34,979 of the 35,403 rejected articles published since the 21 Sep 2026
forecast had no embedding on wileytest (17 Oct), so neither the directed
evidence search nor the gate measurement could find them. This script
embeds them with the same input and encoder as the backfill task
(app/tasks/embedding_backfill.py: title + summary, local DeBERTa encoder on
:8001).

The gate's own no-text rejects (``enrichment_failed``, "the source returned
no summary") are embedded too, from the title alone, since that is all they
have: without a vector the directed search could only find them by ILIKE.
An ``enrichment_failed`` row that does hold a summary (on wileytest 37 of
97 had one of 80+ characters; their analysis failed for another reason) is
embedded from title + summary like every other row, because the vector is
written once and the backfill never replaces it.

It only fills NULL embeddings, so a second run picks up where the first
stopped. Without ``--apply`` it counts and changes nothing.

    .venv/bin/python scripts/wiley_embed_window_rejects.py \
        --start 2026-09-21 --as-of 2026-10-19 [--topics "Quantum Computing" ...] [--apply]

``--db NAME`` overrides DB_NAME from the tree's .env. With no ``--topics``
every topic with rejects in the window is embedded: the Wiley topics' sister
topics are proposed later by the evidence protocols, and the directed search
reads rejects across all topics. ``--wiley-only`` limits the run to the
overlay topics plus their stored source topics.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Callable, Iterable, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

#: Rejected states whose rows get embedded. An 'enrichment_failed' row is
#: embedded from its title alone only when it has no usable summary
#: (``title_only``); one with a summary gets title + summary.
REJECT_STATES = ("filtered_relevance", "enrichment_failed")
TITLE_ONLY_STATES = ("enrichment_failed",)
#: The gate's own "too short to judge" length (INGEST_MIN_GATE_TEXT_CHARS).
MIN_GATE_TEXT = 80
NO_SUMMARY_EXPLANATION = "Enrichment failed: the source returned no summary"


def title_only(state: Optional[str], summary: Optional[str], explanation: Optional[str]) -> bool:
    """True when the row is a no-text reject: an enrichment_failed row whose
    summary is shorter than the gate's own floor, or whose explanation says
    the source returned no summary."""
    if state not in TITLE_ONLY_STATES:
        return False
    return (len((summary or "").strip()) < MIN_GATE_TEXT
            or (explanation or "").startswith(NO_SUMMARY_EXPLANATION))
BATCH = 200
#: Stop after this many encoder failures in a row: the encoder is down.
MAX_CONSECUTIVE_FAILURES = 25


def default_topics(facade=None, overlay_dir: Optional[str] = None) -> list[str]:
    """The Wiley overlay topics plus each one's stored source topics."""
    overlay_dir = overlay_dir or os.path.join(ROOT, "data", "wiley_horizons")
    topics: list[str] = []
    for name in sorted(os.listdir(overlay_dir)) if os.path.isdir(overlay_dir) else []:
        if not name.endswith("_deck_overlay.json"):
            continue
        try:
            with open(os.path.join(overlay_dir, name), encoding="utf-8") as fh:
                t = json.load(fh).get("topic")
        except Exception:
            continue
        if t and t not in topics:
            topics.append(t)
    if facade is not None:
        for t in list(topics):
            try:
                src = (facade.get_forecast_topic_metadata(t) or {}).get("source_topics") or []
            except Exception:
                src = []
            for s in src if isinstance(src, list) else []:
                if s and s not in topics:
                    topics.append(s)
    return topics


def _topic_filter(all_topics: bool) -> str:
    return "" if all_topics else "topic = ANY(:topics) AND "


def select_sql(after_uri: bool, all_topics: bool = False) -> str:
    """Next batch of unembedded window rejects, in uri order (keyset paging)."""
    from app.services.wiley_evidence_window import window_clause
    return (
        "SELECT uri, title, summary, topic, ingest_status, overall_match_explanation FROM articles "
        f"WHERE {_topic_filter(all_topics)}ingest_status = ANY(:states) "
        f"AND embedding IS NULL AND title IS NOT NULL AND title <> '' AND {window_clause('publication_date')} "
        + ("AND uri > :after " if after_uri else "")
        + "ORDER BY uri LIMIT :lim"
    )


def count_sql(all_topics: bool = False) -> str:
    from app.services.wiley_evidence_window import window_clause
    return (
        "SELECT topic, COUNT(*) AS rejects, COUNT(*) FILTER (WHERE embedding IS NOT NULL) AS embedded, "
        "COUNT(*) FILTER (WHERE embedding IS NULL AND (title IS NULL OR title = '')) AS no_title, "
        "COUNT(*) FILTER (WHERE ingest_status = ANY(:title_only) AND "
        "(length(COALESCE(summary, '')) < :min_text OR overall_match_explanation LIKE :no_summary)) "
        "AS title_only "
        f"FROM articles WHERE {_topic_filter(all_topics)}ingest_status = ANY(:states) "
        f"AND {window_clause('publication_date')} GROUP BY topic ORDER BY topic"
    )


def embed_rows(rows: list, encode: Callable[[str, str], list], workers: int = 4) -> tuple:
    """Encode rows (uri, title, summary, topic[, ingest_status[, explanation]]).
    A no-text reject (``title_only``) is encoded from the title alone; every
    other row from title + summary, as the backfill does. Returns
    ([(uri, topic, vector_text)], [(uri, topic, error)])."""
    from app.tasks.embedding_backfill import _doc_text

    def _one(r):
        uri, title, summary, topic = r[0], r[1], r[2], r[3]
        state = r[4] if len(r) > 4 else None
        explanation = r[5] if len(r) > 5 else None
        if title_only(state, summary, explanation):
            summary = ""
        t, body = _doc_text(title, summary)
        try:
            vec = encode(t, body)
            return uri, topic, "[" + ",".join(str(x) for x in vec) + "]", None
        except Exception as exc:  # noqa: BLE001 - the row stays NULL; a rerun retries it
            return uri, topic, None, str(exc)[:200]

    done, failed = [], []
    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        for uri, topic, vec, err in pool.map(_one, rows):
            if vec is None:
                failed.append((uri, topic, err))
            else:
                done.append((uri, topic, vec))
    return done, failed


def run(conn, *, topics: Optional[Iterable[str]], start: date, as_of: date, apply: bool,
        encode: Optional[Callable] = None, workers: int = 4, limit: Optional[int] = None,
        batch: int = BATCH, log=print) -> dict:
    """Count, then (with ``apply``) embed. ``conn`` is a SQLAlchemy connection.
    ``topics=None`` means every topic."""
    from sqlalchemy import text
    all_topics = topics is None
    params = {"topics": list(topics or []), "states": list(REJECT_STATES),
              "title_only": list(TITLE_ONLY_STATES), "min_text": MIN_GATE_TEXT,
              "no_summary": NO_SUMMARY_EXPLANATION + "%", "win_start": start, "win_end": as_of}
    before = {r["topic"]: dict(r) for r in conn.execute(text(count_sql(all_topics)), params).mappings().all()}
    report = {"window": {"start": start.isoformat(), "as_of": as_of.isoformat()},
              "topics": "all" if all_topics else list(topics), "applied": bool(apply), "before": before,
              "embedded_now": {}, "failed_now": {}, "stopped_early": None}
    if not apply:
        return report
    if encode is None:
        from app.vector_store_pgvector import _encode_fields as encode  # noqa: N813

    after, total, consecutive = None, 0, 0
    while True:
        lim = batch if limit is None else min(batch, limit - total)
        if lim <= 0:
            break
        q = dict(params, lim=lim)
        if after is not None:
            q["after"] = after
        rows = conn.execute(text(select_sql(after is not None, all_topics)), q).fetchall()
        if not rows:
            break
        after = rows[-1][0]
        done, failed = embed_rows(rows, encode, workers)
        for uri, topic, vec in done:
            # IS NULL again: never overwrite a vector written meanwhile.
            conn.execute(text("UPDATE articles SET embedding = CAST(:e AS vector) "
                              "WHERE uri = :u AND embedding IS NULL"), {"e": vec, "u": uri})
            report["embedded_now"][topic] = report["embedded_now"].get(topic, 0) + 1
        conn.commit()
        for uri, topic, err in failed:
            report["failed_now"].setdefault(topic, []).append({"uri": uri, "error": err})
        total += len(rows)
        consecutive = 0 if done else consecutive + len(failed)
        log(f"  batch: {len(done)} embedded, {len(failed)} failed (through {after[:80]})")
        if consecutive >= MAX_CONSECUTIVE_FAILURES:
            report["stopped_early"] = f"{consecutive} encoder failures in a row; is the encoder on :8001 up?"
            break
    report["after"] = {r["topic"]: dict(r) for r in conn.execute(text(count_sql(all_topics)), params).mappings().all()}
    return report


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", help="database name; overrides DB_NAME from .env")
    ap.add_argument("--start", required=True, help="window start (forecast date), YYYY-MM-DD")
    ap.add_argument("--as-of", required=True, help="window end, YYYY-MM-DD")
    ap.add_argument("--topics", nargs="*", help="article topics (default: every topic with window rejects)")
    ap.add_argument("--wiley-only", action="store_true",
                    help="only the Wiley overlay topics plus their stored source topics")
    ap.add_argument("--apply", action="store_true", help="write embeddings (default: count only)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, help="stop after this many rows (for a trial run)")
    ap.add_argument("--json", help="write the report here")
    args = ap.parse_args(argv)

    from dotenv import load_dotenv
    load_dotenv(os.path.join(ROOT, ".env"))
    if args.db:
        os.environ["DB_NAME"] = args.db
    from app.database import get_database_instance
    from app.services.wiley_evidence_window import parse_day

    start, as_of = parse_day(args.start), parse_day(args.as_of)
    if not start or not as_of or as_of < start:
        ap.error("--start and --as-of must be dates with start <= as-of")
    db = get_database_instance()
    topics = args.topics or (default_topics(db.facade) if args.wiley_only else None)
    print(f"Window {start} to {as_of}; topics: {', '.join(topics) if topics else 'all'}")
    conn = db._temp_get_connection()
    t0 = time.time()
    try:
        report = run(conn, topics=topics, start=start, as_of=as_of, apply=args.apply,
                     workers=args.workers, limit=args.limit)
    finally:
        conn.close()
    report["seconds"] = round(time.time() - t0, 1)

    print(f"\n{'topic':55} {'rejects':>8} {'title only':>10} {'had vector':>10} {'embedded now':>12} {'failed':>7}")
    for t, r in sorted(report["before"].items()):
        print(f"{t[:55]:55} {r['rejects']:>8} {r.get('title_only', 0):>10} {r['embedded']:>10} "
              f"{report['embedded_now'].get(t, 0):>12} {len(report['failed_now'].get(t, [])):>7}")
    if not args.apply:
        print("\nCount only. Re-run with --apply to embed.")
    if report.get("stopped_early"):
        print(f"\nSTOPPED: {report['stopped_early']}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2, default=str)
        print(f"Wrote {args.json}")
    return 1 if report.get("stopped_early") else 0


if __name__ == "__main__":
    sys.exit(main())
