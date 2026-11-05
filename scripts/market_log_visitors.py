#!/usr/bin/env python3
"""Daily visitors of each public market site, from the nginx access log,
stored for the Readers tab (table bw_market_log_visitors, mm_040).

Uses the weekly visitor note's own test (scripts/aisocnews_weekly_visitors.py):
a visitor is an address and browser pair on one day that opened a page with
an ordinary browser and also viewed a second page, came from another site, or
loaded the site icon. Crawlers, scripts and our own server are left out.

The log is readable by root only, so this runs from root's crontab, hourly.
By default it rewrites today and yesterday; --all rewrites every day the
logs still hold (about 14). It also counts AI traffic: pages AI assistants
fetched because a person asked (ai_reads), pages AI search engines indexed
(ai_index), and people who clicked through from an AI (in sources).

    .venv/bin/python scripts/market_log_visitors.py [--all] [--dry-run]
"""

import argparse
import collections
import datetime as dt
import glob
import gzip
import json
import re
import sys
from urllib.parse import urlparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import aisocnews_weekly_visitors as weekly  # noqa: E402
import visitor_networks as networks  # noqa: E402

# Public host -> (customer site tree whose .env names the database, market id)
SITES = {
    "aisocnews.com": ("/home/orochford/tenants/bugfixing.aunoo.ai", 2),
    # aisecwire.com until 5 Nov 2026; that name now only redirects here.
    "securingainews.com": ("/home/orochford/tenants/aisecurity.aunoo.ai", 1),
    "exposuremanagementnews.com": ("/home/orochford/tenants/ctem.aunoo.ai", 2),
}

# cyberfuturists.com: an Astro site plus a React app, with its own database.
# A page view is a request for a page, not for an asset, an API call, the
# investor graph embedded in the market sites, or a signed-in area.
CF_HOST = "cyberfuturists.com"
CF_API_ENV = "/home/orochford/sites/cyberfuturists/api/.env"
_CF_SKIP = ("/api/", "/.well-known/", "/assets/", "/_astro/", "/images/", "/cf/", "/lovable-uploads/", "/embed/",
            "/admin", "/portal", "/account", "/profile", "/auth", "/feeds/done")


def cf_is_view(p):
    return not p.startswith(_CF_SKIP) and "." not in p.rsplit("/", 1)[-1]


def cf_page(full_path):
    """'/about/' and '/about' are the same page; each vendor profile counts as one page."""
    p = urlparse(full_path).path.rstrip("/") or "/"
    if p.startswith("/vendors/"):
        return "/vendors/(a vendor)"
    return p[:80]


# AI agents by user agent. A "read" is a fetch a person caused by asking the
# assistant something; "index" is an AI search engine filling its index.
# Training crawlers (GPTBot, ClaudeBot) are in neither.
AI_READERS = [("claude-code", "Claude Code"), ("Claude-User", "Claude"), ("ChatGPT-User", "ChatGPT"),
              ("Perplexity-User", "Perplexity"), ("MistralAI-User", "Mistral"),
              ("DuckAssistBot", "DuckDuckGo AI"), ("Gemini-User", "Gemini")]
AI_INDEXERS = [("OAI-SearchBot", "ChatGPT search"), ("PerplexityBot", "Perplexity"),
               ("Claude-SearchBot", "Claude search"), ("YouBot", "You.com")]


def _agent(ua, table):
    for needle, name in table:
        if needle in ua:
            return name
    return None


def scan_ai(first, last, host, market_id, is_view=None):
    """{day: {"reads": Counter, "index": Counter}} of page fetches by AI agents."""
    if is_view is None:
        is_view = lambda p: p == "/" or p.startswith(f"/api/market-monitor/markets/{market_id}/")  # noqa: E731
    out = collections.defaultdict(lambda: {"reads": collections.Counter(),
                                           "index": collections.Counter()})
    hosts = weekly.host_names(host)
    for f in sorted(glob.glob("/var/log/nginx/access.log*")):
        opener = gzip.open if f.endswith(".gz") else open
        with opener(f, "rt", errors="replace") as fh:
            for line in fh:
                if not any(h in line for h in hosts):
                    continue
                m = weekly.LINE.match(line.strip())
                if not m:
                    continue
                ip, ts, meth, path, status, ref, ua, vhost = m.groups()
                if vhost not in hosts or meth != "GET" or not status.startswith("2"):
                    continue
                p = urlparse(path).path
                if not is_view(p):
                    continue
                day = dt.datetime.strptime(ts.split()[0], "%d/%b/%Y:%H:%M:%S").date()
                if day < first or day > last:
                    continue
                name = _agent(ua, AI_READERS)
                if name:
                    out[day]["reads"][name] += 1
                    continue
                name = _agent(ua, AI_INDEXERS)
                if name:
                    out[day]["index"][name] += 1
    return out


def read_env(tree):
    env = {}
    for line in (Path(tree) / ".env").read_text(errors="replace").splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*)=(.*)$", line.strip())
        if m:
            env[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return env


def daily_rows(people, first, last, ai=None):
    """One row per day. Visitors from cloud and hosting networks, or from China
    and Hong Kong, are counted under ``automated`` and left out of everything
    else (scripts/visitor_networks.py says why)."""
    ai = ai or {}
    rows = []
    d = first
    while d <= last:
        recs = people.get(d, {})
        humans, automated_by = {}, collections.Counter()
        regions, countries, business = (collections.Counter(), collections.Counter(),
                                        collections.Counter())
        for (ip, ua), r in recs.items():
            net = networks.lookup(ip)
            if net["automated"]:
                automated_by[net["automated"]] += 1
                continue
            humans[(ip, ua)] = r
            regions[net["region"]] += 1
            countries[net["country"]] += 1
            business[networks.device_of(ua)] += 1
            if net["gateway"]:
                business["gateway"] += 1
        sources = collections.Counter(weekly.source_of(r["refs"]) for r in humans.values())
        pages = collections.Counter()
        for r in humans.values():
            pages.update(r["pages"])
        rows.append({"day": d, "visitors": len(humans),
                     "page_views": sum(r["views"] for r in humans.values()),
                     "sources": dict(sources), "pages": dict(pages),
                     "ai_reads": dict(ai.get(d, {}).get("reads", {})),
                     "ai_index": dict(ai.get(d, {}).get("index", {})),
                     "automated": sum(automated_by.values()), "automated_by": dict(automated_by),
                     "regions": dict(regions), "countries": dict(countries),
                     "business": dict(business)})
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
                "INSERT INTO bw_market_log_visitors (market_id, day, visitors, page_views, sources, pages,"
                " ai_reads, ai_index, automated, automated_by, regions, countries, business, updated_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())"
                " ON CONFLICT (market_id, day) DO UPDATE SET visitors = EXCLUDED.visitors,"
                " page_views = EXCLUDED.page_views, sources = EXCLUDED.sources,"
                " pages = EXCLUDED.pages, ai_reads = EXCLUDED.ai_reads,"
                " ai_index = EXCLUDED.ai_index, automated = EXCLUDED.automated,"
                " automated_by = EXCLUDED.automated_by, regions = EXCLUDED.regions,"
                " countries = EXCLUDED.countries, business = EXCLUDED.business, updated_at = NOW()",
                (market_id, r["day"], r["visitors"], r["page_views"],
                 json.dumps(r["sources"]), json.dumps(r["pages"]),
                 json.dumps(r["ai_reads"]), json.dumps(r["ai_index"]),
                 r["automated"], json.dumps(r["automated_by"]), json.dumps(r["regions"]),
                 json.dumps(r["countries"]), json.dumps(r["business"])))
    conn.close()


def store_cf(rows):
    """Write cyberfuturists.com's days to its own database (site_log_visitors)."""
    import psycopg2
    dsn = None
    for line in Path(CF_API_ENV).read_text(errors="replace").splitlines():
        if line.startswith("CF_DATABASE_URL="):
            dsn = line.split("=", 1)[1].strip().strip('"').strip("'")
    conn = psycopg2.connect(dsn)
    with conn, conn.cursor() as cur:
        for r in rows:
            cur.execute(
                "INSERT INTO site_log_visitors (day, visitors, page_views, sources, pages, ai_reads, ai_index,"
                " automated, automated_by, regions, countries, business, updated_at)"
                " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, NOW())"
                " ON CONFLICT (day) DO UPDATE SET visitors = EXCLUDED.visitors,"
                " page_views = EXCLUDED.page_views, sources = EXCLUDED.sources, pages = EXCLUDED.pages,"
                " ai_reads = EXCLUDED.ai_reads, ai_index = EXCLUDED.ai_index, automated = EXCLUDED.automated,"
                " automated_by = EXCLUDED.automated_by, regions = EXCLUDED.regions,"
                " countries = EXCLUDED.countries, business = EXCLUDED.business, updated_at = NOW()",
                (r["day"], r["visitors"], r["page_views"], json.dumps(r["sources"]), json.dumps(r["pages"]),
                 json.dumps(r["ai_reads"]), json.dumps(r["ai_index"]), r["automated"],
                 json.dumps(r["automated_by"]), json.dumps(r["regions"]), json.dumps(r["countries"]),
                 json.dumps(r["business"])))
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
        ai = scan_ai(start, today, host, market_id)
        rows = daily_rows(people, start, today, ai)
        if not networks.available():
            print("  geo databases missing; run scripts/update_geo_db.sh. Not writing.")
            continue
        print(host, ", ".join(f"{r['day']:%d %b} {r['visitors']}+{r['automated']}" for r in rows))
        tot = lambda k: sum((collections.Counter(r[k]) for r in rows), collections.Counter())
        refs = sum((collections.Counter({k: v for k, v in r["sources"].items()
                                         if k in set(weekly.AI_SOURCES.values())}) for r in rows),
                   collections.Counter())
        print(f"  AI reads {dict(tot('ai_reads'))}; AI index {dict(tot('ai_index'))}; AI referrals {dict(refs)}")
        if not a.dry_run:
            store(tree, market_id, rows)
    if Path(CF_API_ENV).exists():
        people, earliest = weekly.scan_logs(first, today, host=CF_HOST, is_view=cf_is_view, page_name=cf_page)
        start = max(first, earliest + dt.timedelta(days=1)) if earliest else today
        rows = daily_rows(people, start, today, scan_ai(start, today, CF_HOST, 0, is_view=cf_is_view))
        print(CF_HOST, ", ".join(f"{r['day']:%d %b} {r['visitors']}+{r['automated']}" for r in rows))
        if not a.dry_run and networks.available():
            store_cf(rows)
    return 0


if __name__ == "__main__":
    sys.exit(main())
