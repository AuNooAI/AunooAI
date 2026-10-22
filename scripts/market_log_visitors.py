#!/usr/bin/env python3
"""Daily visitors of each public market site, from the nginx access log,
stored for the Readers tab (table bw_market_log_visitors, mm_040).

Uses the weekly visitor note's own test (scripts/aisocnews_weekly_visitors.py):
a visitor is an address and browser pair on one day that opened a page with
an ordinary browser and also viewed a second page, came from another site, or
loaded the site icon. Crawlers, scripts and our own server are left out.

The log is readable by root only, so this runs from root's crontab, hourly.
By default it rewrites today and yesterday; --all rewrites every day the
logs still hold (about 14).

    .venv/bin/python scripts/market_log_visitors.py [--all] [--dry-run]
"""

import argparse
import collections
import datetime as dt
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aisocnews_weekly_visitors as weekly  # noqa: E402

# Public host -> (customer site tree whose .env names the database, market id)
SITES = {
    "aisocnews.com": ("/home/orochford/tenants/bugfixing.aunoo.ai", 2),
    "aisecwire.com": ("/home/orochford/tenants/aisecurity.aunoo.ai", 1),
}


def read_env(tree):
    env = {}
    for line in (Path(tree) / ".env").read_text(errors="replace").splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*)=(.*)$", line.strip())
        if m:
            env[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return env


def daily_rows(people, first, last):
    rows = []
    d = first
    while d <= last:
        recs = people.get(d, {})
        sources = collections.Counter(weekly.source_of(r["refs"]) for r in recs.values())
        pages = collections.Counter()
        for r in recs.values():
            pages.update(r["pages"])
        rows.append({"day": d, "visitors": len(recs),
                     "page_views": sum(r["views"] for r in recs.values()),
                     "sources": dict(sources), "pages": dict(pages)})
        d += dt.timedelta(days=1)
    return rows


def store(tree, market_id, rows):
    import psycopg2
    env = read_env(tree)
    conn = psycopg2.connect(host=env.get("DB_HOST", "localhost"), port=env.get("DB_PORT", "5432"),
                            dbname=env["DB_NAME"], user=env["DB_USER"], password=env["DB_PASSWORD"])
    with conn, conn.cursor() as cur:
        for r in rows:
            cur.execute(
                "INSERT INTO bw_market_log_visitors (market_id, day, visitors, page_views, sources, pages, updated_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, NOW())"
                " ON CONFLICT (market_id, day) DO UPDATE SET visitors = EXCLUDED.visitors,"
                " page_views = EXCLUDED.page_views, sources = EXCLUDED.sources,"
                " pages = EXCLUDED.pages, updated_at = NOW()",
                (market_id, r["day"], r["visitors"], r["page_views"],
                 json.dumps(r["sources"]), json.dumps(r["pages"])))
    conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--all", action="store_true", help="every day the logs still hold")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    today = dt.date.today()
    first = today - dt.timedelta(days=30 if a.all else 1)
    for host, (tree, market_id) in SITES.items():
        people, earliest = weekly.scan_logs(first, today, host=host, market_id=market_id)
        # A day only partly in the logs would read low; start at the first whole day.
        start = max(first, earliest + dt.timedelta(days=1)) if earliest else today
        rows = daily_rows(people, start, today)
        print(host, ", ".join(f"{r['day']:%d %b} {r['visitors']}" for r in rows))
        if not a.dry_run:
            store(tree, market_id, rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
