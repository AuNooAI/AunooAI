#!/usr/bin/env python3
"""False-alarm sweep for the Reddit seeding detector, on the current site.

Runs the detector read-only (no Xpoz lookups, no writes, no run row) for
every market in this site's database and writes
docs/egm-review/reddit-seeding-detection/sweep_<site>.md: each group's grade,
authors, signals, first seed post, and the embedding cosine of each copy pair
(so word overlap can be compared with embeddings, spec section 5).

Run it from each site's tree with that site's .venv and .env:

    .venv/bin/python scripts/seeding_sweep.py [--out DIR]

Spec: docs/SPEC_reddit_seeding_detection.md, step 6 and section 8, item 2.
"""
import argparse
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.getcwd())

from dotenv import load_dotenv  # noqa: E402

load_dotenv(".env")

from sqlalchemy import text  # noqa: E402

from app.database import get_database_instance  # noqa: E402
from app.services import market_seeding_store as st  # noqa: E402
from app.services import seeding_shared  # noqa: E402


def _cosine(conn, a: str, b: str):
    try:
        return conn.execute(text("""
            SELECT 1 - (x.embedding <=> y.embedding)
              FROM articles x, articles y
             WHERE x.uri = :a AND y.uri = :b
               AND x.embedding IS NOT NULL AND y.embedding IS NOT NULL
        """), {"a": a, "b": b}).scalar()
    except Exception:  # noqa: BLE001
        conn.rollback()
        return None


def _first_text(conn, uri: str) -> str:
    row = conn.execute(text("SELECT title, summary FROM articles WHERE uri = :u"),
                       {"u": uri}).first()
    if not row:
        return ""
    return " ".join(f"{row[0] or ''} {row[1] or ''}".split())[:300]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    ap.add_argument("--site", default=None)
    args = ap.parse_args()
    site = args.site or seeding_shared.site_name()
    out_dir = args.out or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                                       "docs", "egm-review", "reddit-seeding-detection")
    conn = get_database_instance()._temp_get_connection()
    markets = conn.execute(text("SELECT id, name FROM bw_markets ORDER BY id")).fetchall()

    lines = [f"# Seeding sweep: {site}", "",
             f"Run {datetime.now(timezone.utc).strftime('%d %b %Y %H:%M UTC')}, read-only, "
             f"no account lookups, last {st.WINDOW_DAYS} days.", ""]
    totals = {"probable": 0, "possible": 0}
    for market_id, name in markets:
        r = st.run_seeding_detection(conn, int(market_id), write=False, max_lookups=0,
                                     store=False)
        lines.append(f"## Market {market_id}: {name}")
        lines.append("")
        lines.append(f"- Reddit posts scanned: {r['posts_scanned']}")
        lines.append(f"- Topics: {', '.join(r['diagnostics'].get('topics') or [])}")
        dropped = r["diagnostics"].get("short_names_dropped") or []
        if dropped:
            lines.append("- Short names dropped as common words: "
                         + ", ".join(f"{d[1]} ({d[0]}, {d[2]:.1%})" for d in dropped))
        if r["error"]:
            lines.append(f"- Error: {r['error']}")
        groups = r["groups"]
        lines.append(f"- Groups: {len(groups)} "
                     f"({sum(1 for g in groups if g['grade'] == 'probable')} probable)")
        lines.append("")
        for g in groups:
            totals[g["grade"]] = totals.get(g["grade"], 0) + 1
            ps, acc = g["post_signals"], g["account_signals"]
            on = [k for k in ("P1", "P2", "P2+", "P3", "P4") if ps.get(k) is True]
            lines.append(f"### {g['grade'].capitalize()}: {len(g['authors'])} accounts, "
                         f"{len(g['seed_posts'])} seed posts, "
                         f"{(g['first_post'] or '')[:10]} to {(g['last_post'] or '')[:10]}")
            lines.append("")
            lines.append(f"- Post signals: {', '.join(on) or 'none'}; P5 (low engagement): {ps.get('P5')}")
            lines.append(f"- A1 creation wave: {acc.get('A1_status')} "
                         f"(wave {', '.join(acc.get('wave') or []) or '-'}; "
                         f"{acc.get('dated')} of {len(g['authors'])} dated); "
                         f"A2 young: {acc.get('A2')}; A4 odd handle: {acc.get('A4')}")
            lines.append(f"- Authors: {', '.join(g['authors'])}")
            lines.append(f"- Subreddits: {', '.join(g['subreddits'])}")
            if ps.get("vendor_counts"):
                lines.append("- Vendors named: " + ", ".join(
                    f"{v} ({c})" for v, c in ps["vendor_counts"].items()))
            for s in ps.get("vendor_swaps") or []:
                lines.append(f"- Vendor swap: {', '.join(s['dropped'])} → {', '.join(s['added'])} "
                             f"(by {s['later_author']})")
            for c in ps.get("copies") or []:
                cos = _cosine(conn, c["a"], c["b"])
                lines.append(f"- Copy {c['score']:.2f} (embedding cosine "
                             f"{'n/a' if cos is None else f'{cos:.2f}'}): "
                             f"{c['authors'][0]} / {c['authors'][1]}")
            for b in ps.get("bursts") or []:
                lines.append(f"- Burst {b['start'][:16]} naming {b['vendor']}: "
                             f"{len(b['authors'])} authors in {', '.join(b['subreddits'])}")
            first = sorted(g["seed_posts"], key=lambda p: p.get("time") or "")[0]
            lines.append(f"- First seed post ({first['author']}, r/{first['subreddit']}): "
                         f"\"{_first_text(conn, first['uri'])}\"")
            lines.append("- Verdict: _real copy or burst evidence / organic / can't tell_")
            lines.append("")
    lines.insert(4, f"Totals: {totals.get('probable', 0)} probable, "
                    f"{totals.get('possible', 0)} possible.\n")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"sweep_{site}.md")
    with open(path, "w") as fh:
        fh.write("\n".join(lines) + "\n")
    print(path, totals)


if __name__ == "__main__":
    main()
