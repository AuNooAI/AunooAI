#!/usr/bin/env python3
"""Weekly visitor note for aisocnews.com, emailed on Monday morning. Since
6 Nov 2026 it ends with cyberfuturists.com's week (cyberfuturists_note).

Reads the nginx access log (shared with other sites; the last field is the
host) for last Monday to Sunday, counts the visitors that look like people,
and mails a short note in plain paragraphs. Form submissions come from the
database, not the log.

A visitor is an address and browser pair on one day that opened a page with
an ordinary browser and also did one more thing a crawler rarely does: a
second page, a link from another site, or the site icon. Same test as the
September baseline (about 48 a day, 23 Sep to 7 Oct 2026).

Run as root (the logs are readable by root and adm only):
    .venv/bin/python scripts/aisocnews_weekly_visitors.py [--dry-run] [--to ADDR] [--week-ending YYYY-MM-DD]
Cron: Mondays 07:00, see root's crontab.
"""

import argparse
import collections
import datetime as dt
import glob
import gzip
import html
import json
import re
import statistics
import sys
import urllib.request
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
HOST = "aisocnews.com"
MARKET_ID = 2
# A site's earlier names, so the days before a rename still count. The old
# name only redirects afterwards, and redirects are not page views.
OLD_HOSTS = {"securingainews.com": ("aisecwire.com",)}


def host_names(host):
    """The host and any name it had before."""
    return (host, *OLD_HOSTS.get(host, ()))


OWN_IPS = {"5.9.100.178", "127.0.0.1"}   # this server
DEFAULT_TO = "oliver.rochford@gmail.com"
HISTORY = ROOT / "data" / "aisocnews_weekly_visitors.json"   # week-ending Sunday -> totals

LINE = re.compile(r'^(\S+) - \S+ \[([^\]]+)\] "(\S+) (\S+) [^"]*" (\d+) \d+ "([^"]*)" "([^"]*)" (\S+)$')
BOT = re.compile(
    r"bot|crawl|spider|slurp|headless|python|curl|wget|go-http|java|feed|monitor|preview|scan|"
    r"fetch|http-client|okhttp|axios|node|lighthouse|facebookexternalhit|semrush|ahrefs|gptbot|"
    r"claude|perplexity|chatgpt|^Mozilla/5\.0 test$|^Mozilla/5\.0$", re.I)


def read_env():
    env = {}
    for line in (ROOT / ".env").read_text(errors="replace").splitlines():
        m = re.match(r"^([A-Za-z_][A-Za-z0-9_.]*)=(.*)$", line.strip())
        if m:
            env[m.group(1)] = m.group(2).strip().strip('"').strip("'")
    return env


# AI assistants a person clicked through from: the referrer host, or the
# utm_source tag ChatGPT adds to its links (chatgpt.com, openai).
AI_SOURCES = {
    "chatgpt.com": "ChatGPT", "chat.openai.com": "ChatGPT", "openai.com": "ChatGPT", "openai": "ChatGPT",
    "perplexity.ai": "Perplexity", "perplexity": "Perplexity",
    "claude.ai": "Claude", "claude": "Claude",
    "gemini.google.com": "Gemini", "gemini": "Gemini",
    "copilot.microsoft.com": "Copilot", "copilot": "Copilot",
    "you.com": "You.com", "chat.mistral.ai": "Mistral", "grok.com": "Grok", "chat.deepseek.com": "DeepSeek",
}


def ai_source(hosts):
    for h in hosts:
        h = re.sub(r"^(www|l|lm|m)\.", "", (h or "").lower())
        if h in AI_SOURCES:
            return AI_SOURCES[h]
    return None


def source_of(hosts):
    ai = ai_source(hosts)
    if ai:
        return ai
    hs = {re.sub(r"^(www|l|lm|m)\.", "", h) for h in hosts}
    if any("linkedin" in h or "lnkd" in h for h in hs):
        return "LinkedIn"
    if any("google" in h for h in hs):
        return "Google"
    if any("reddit" in h for h in hs):
        return "Reddit"
    if hs:
        return "other sites"
    return "no referrer"


def page_of(path):
    u = urlparse(path)
    q = u.query
    if u.path.endswith("/inquiry"):
        return "Advisory"
    if u.path != "/":
        return None
    if "page=about" in q:
        return "About"
    if "view=report" in q:
        return "Analyst View"
    if "view=news" in q:
        return "News river"
    if "section=" in q or "piece=" in q:
        return "a section or article"
    return "front page"


# Paths only a vulnerability scanner asks for: dot-files (.git, .env, .aws), encoded dots, and the admin
# and debug pages of servers and CMSs we do not run. A browser that asks for one is not a reader.
PROBE = re.compile(r"(^|/)\.(?!well-known/)|%2e|/actuator|/server-status|/debug/|/wp-|xmlrpc|phpmyadmin|"
                   r"cgi-bin|^/manager(/|$)|\.php\b|\.env\b|/phpunit|/telescope|/_profiler|/solr/|/boaform", re.I)


def scan_logs(first, last, host=HOST, market_id=MARKET_ID, is_view=None, page_name=None):
    """{day: {(ip, ua): record}} for days first..last inclusive, for one
    public host. scripts/market_log_visitors.py reads the other sites with it.
    ``is_view(path)`` and ``page_name(full_path)`` replace the market site's
    rules for a site laid out differently (cyberfuturists.com)."""
    if is_view is None:
        is_view = lambda p: p == "/" or p.startswith(f"/api/market-monitor/markets/{market_id}/")  # noqa: E731
    page_name = page_name or page_of
    hosts = host_names(host)
    days = collections.defaultdict(dict)
    earliest = None
    for f in sorted(glob.glob("/var/log/nginx/access.log*")):
        opener = gzip.open if f.endswith(".gz") else open
        with opener(f, "rt", errors="replace") as fh:
            for line in fh:
                m = LINE.match(line.strip())
                if not m:
                    continue
                ip, ts, meth, path, status, ref, ua, vhost = m.groups()
                day = dt.datetime.strptime(ts.split()[0], "%d/%b/%Y:%H:%M:%S").date()
                earliest = day if earliest is None or day < earliest else earliest
                if vhost not in hosts or day < first or day > last:
                    continue
                if ip in OWN_IPS or "Mozilla" not in ua or BOT.search(ua):
                    continue
                r = days[day].setdefault((ip, ua), {"views": 0, "ext": False, "fav": False,
                                                    "refs": set(), "pages": set()})
                p = urlparse(path).path
                if PROBE.search(path):
                    # A scanner looking for secrets or admin pages. Cyberfuturists answers every path
                    # with 200 (its web app catches them), so the status check below misses these.
                    r["probe"] = True
                    continue
                if p.startswith("/favicon"):
                    r["fav"] = True
                    continue
                if meth != "GET" or not status.startswith("2"):
                    continue
                if is_view(p):
                    r["views"] += 1
                    pg = page_name(path)
                    if pg:
                        r["pages"].add(pg)
                    if ref and ref != "-" and not any(h in ref for h in hosts):
                        r["ext"] = True
                        r["refs"].add(urlparse(ref).hostname or ref)
                    tag = parse_qs(urlparse(path).query).get("utm_source", [""])[0].lower()
                    if tag:
                        r["ext"] = True
                        r["refs"].add(tag)
                    if " Claude/" in ua:   # the Claude desktop app's own browser
                        r["refs"].add("claude.ai")
    people = {d: {k: r for k, r in recs.items()
                  if r["views"] and not r.get("probe") and (r["views"] >= 2 or r["ext"] or r["fav"])}
              for d, recs in days.items()}
    return people, earliest


def summarise(people, first, last):
    daily = []
    sources, pages = collections.Counter(), collections.Counter()
    ips_days = collections.Counter()
    d = first
    while d <= last:
        recs = people.get(d, {})
        src = collections.Counter(source_of(r["refs"]) for r in recs.values())
        daily.append((d, len(recs), src))
        sources.update(src)
        for (ip, _), r in recs.items():
            ips_days[ip] += 1
            pages.update(r["pages"])
        d += dt.timedelta(days=1)
    counts = [n for _, n, _ in daily]
    return {"daily": daily, "total": sum(counts), "median": statistics.median(counts),
            "addresses": len(ips_days),
            "returning": sum(1 for v in ips_days.values() if v >= 2),
            "sources": sources, "pages": pages}


def db_counts(env, first, last):
    import psycopg2
    conn = psycopg2.connect(host=env.get("DB_HOST", "localhost"), port=env.get("DB_PORT", "5432"),
                            dbname=env["DB_NAME"], user=env["DB_USER"], password=env["DB_PASSWORD"])
    lo, hi = first, last + dt.timedelta(days=1)
    out = {}
    with conn, conn.cursor() as cur:
        q = "SELECT {c} FROM {t} WHERE market_id = %s AND created_at >= %s AND created_at < %s"
        cur.execute(q.format(c="surface, COUNT(*)", t="market_trial_requests") + " GROUP BY 1",
                    (MARKET_ID, lo, hi))
        for surface, n in cur.fetchall():
            out[{"advisory": "advisory", "data": "data"}.get(surface, "trial")] = \
                out.get({"advisory": "advisory", "data": "data"}.get(surface, "trial"), 0) + n
        cur.execute(q.format(c="COUNT(*)", t="market_vendor_requests"), (MARKET_ID, lo, hi))
        out["vendor"] = cur.fetchone()[0]
        try:
            cur.execute(q.format(c="COUNT(*)", t="market_news_tips"), (MARKET_ID, lo, hi))
            out["tips"] = cur.fetchone()[0]
        except Exception:  # noqa: BLE001 — table name differs on old trees
            conn.rollback()
        cur.execute("SELECT COUNT(*), COALESCE(SUM(amount_cents), 0) FROM market_inquiries "
                    "WHERE market_id = %s AND status = 'paid' AND paid_at >= %s AND paid_at < %s",
                    (MARKET_ID, lo, hi))
        out["calls"], out["call_cents"] = cur.fetchone()
    conn.close()
    return out


def fmt_day(d):
    return f"{d:%a} {d.day} {d:%b}"


def plural(n, one, many=None):
    return f"{n} {one if n == 1 else (many or one + 's')}"


def write_note(week, prev, forms, first, last):
    days_txt = ", ".join(f"{fmt_day(d)} {n}" for d, n, _ in week["daily"])
    paras = []
    lead = (f"aisocnews.com had {week['total']} visitors from {fmt_day(first)} to {fmt_day(last)}, "
            f"a median of {week['median']:g} a day.")
    if prev:
        change = week["total"] - prev["total"]
        pct = (change / prev["total"] * 100) if prev["total"] else 0
        lead += (f" That is {abs(change)} {'more' if change >= 0 else 'fewer'} than the week before "
                 f"({prev['total']}, {pct:+.0f}%).")
    lead += (f" They came from {week['addresses']} different addresses, and "
             f"{week['returning']} of those came back on a second day or later.")
    paras.append(lead)
    paras.append(f"By day: {days_txt}.")

    spikes = [(d, n, src) for d, n, src in week["daily"]
              if week["median"] and n >= 1.5 * week["median"]]
    if spikes:
        parts = []
        for d, n, src in spikes:
            top, k = src.most_common(1)[0]
            how = "had no referrer" if top == "no referrer" else f"came from {top}"
            parts.append(f"{fmt_day(d)} had {n}, of whom {k} {how}")
        txt = "; ".join(parts)
        if any(src.most_common(1)[0][0] == "no referrer" for _, _, src in spikes):
            txt += (". Visits with no referrer come from email, chat apps such as Slack or Teams, "
                    "or a typed address, and the log cannot tell those apart")
        paras.append(f"The busy days: {txt}.")

    s = week["sources"]
    order = [k for k, _ in s.most_common() if k != "no referrer"]
    src_txt = ", ".join(f"{k} {s[k]}" for k in order) or "none"
    paras.append(f"Where visitors came from, counted once per visitor per day: {src_txt}, "
                 f"and {s.get('no referrer', 0)} with no referrer.")

    p = week["pages"]
    names = {"a section or article": "a section or article", "Analyst View": "the Analyst View",
             "News river": "the News river", "About": "the About page"}
    reads = [f"{v} {p[k]}" for k, v in names.items() if p.get(k)]
    reading = (", ".join(reads[:-1]) + " and " + reads[-1]) if len(reads) > 1 else \
        (reads[0] if reads else "")
    paras.append((f"Besides the front page, the pages visitors opened were {reading}. " if reading else "")
                 + f"The Advisory page had {plural(p.get('Advisory', 0), 'visitor')}.")

    f = forms
    bits = [plural(f.get("advisory", 0), "advisory proposal request"),
            plural(f.get("data", 0), "data access request"),
            plural(f.get("vendor", 0), "vendor submission"),
            plural(f.get("calls", 0), "paid call")
            + (f" (${f['call_cents'] / 100:,.0f})" if f.get("calls") else "")]
    if "tips" in f:
        bits.insert(3, plural(f["tips"], "news tip"))
    if f.get("trial"):
        bits.append(plural(f["trial"], "trial request"))
    paras.append("From the forms: " + ", ".join(bits[:-1]) + " and " + bits[-1] + ".")
    paras.append("A visitor here is a normal browser that opened a page and also viewed a second "
                 "page, came from another site, or loaded the site icon. Crawlers, scripts and "
                 "our own server are left out, and so are "
                 f"{plural(week.get('automated', 0), 'visit')} from cloud and hosting networks or "
                 "from China and Hong Kong, which are almost always automated.")
    return paras


CF_API_ENV = Path("/home/orochford/sites/cyberfuturists/api/.env")


def cyberfuturists_note(first, last):
    """cyberfuturists.com's week, from its own database: the server-log days
    scripts/market_log_visitors.py writes each hour (site_log_visitors), the
    page script's confirmed readers (page_events) and the forms. Returns
    (paragraphs, visitors), or ([], None) when the site isn't on this server."""
    import psycopg2
    if not CF_API_ENV.exists():
        return [], None
    dsn = next((l.split("=", 1)[1].strip().strip('"').strip("'")
                for l in CF_API_ENV.read_text(errors="replace").splitlines()
                if l.startswith("CF_DATABASE_URL=")), None)
    if not dsn:
        return [], None
    conn = psycopg2.connect(dsn)
    pfirst, plast = first - dt.timedelta(days=7), first - dt.timedelta(days=1)
    with conn, conn.cursor() as cur:
        cur.execute("SELECT day, visitors, page_views, sources, pages, automated FROM site_log_visitors"
                    " WHERE day BETWEEN %s AND %s ORDER BY day", (pfirst, last))
        rows = cur.fetchall()
        cur.execute("SELECT MIN(day) FROM site_log_visitors WHERE visitors > 0")
        start = cur.fetchone()[0]
        lo, hi = first, last + dt.timedelta(days=1)
        cur.execute("SELECT COUNT(DISTINCT (reader, (created_at AT TIME ZONE 'Europe/Berlin')::date))"
                    " FILTER (WHERE kind = 'view'), COUNT(*) FILTER (WHERE kind = 'engaged')"
                    " FROM page_events WHERE created_at >= %s AND created_at < %s", (lo, hi))
        readers, engaged = cur.fetchone()
        cur.execute("SELECT COUNT(*) FROM contact_messages WHERE created_at >= %s AND created_at < %s", (lo, hi))
        messages = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM vendors WHERE created_at >= %s AND created_at < %s", (lo, hi))
        vendors = cur.fetchone()[0]
    conn.close()
    week = [r for r in rows if first <= r[0] <= last]
    if not week or not start:
        return ["cyberfuturists.com: no visitors counted yet."], None
    total = sum(r[1] for r in week)
    views = sum(r[2] for r in week)
    automated = sum(r[5] for r in week)
    since = f" Counting started on {fmt_day(start)}, so this week is partial." if start > first else ""
    lead = (f"cyberfuturists.com had {plural(total, 'visitor')} and {plural(views, 'page view')} "
            f"from {fmt_day(first)} to {fmt_day(last)}.{since}")
    prev = [r for r in rows if pfirst <= r[0] <= plast]
    if prev and start <= pfirst:
        ptotal = sum(r[1] for r in prev)
        change = total - ptotal
        lead += (f" That is {abs(change)} {'more' if change >= 0 else 'fewer'} than the week before "
                 f"({ptotal}).")
    paras = [lead, "By day: " + ", ".join(f"{fmt_day(r[0])} {r[1]}" for r in week if r[0] >= start) + "."]
    src = collections.Counter()
    pages = collections.Counter()
    for r in week:
        src.update(r[3] or {})
        pages.update(r[4] or {})
    order = [k for k, _ in src.most_common() if k != "no referrer"]
    paras.append("Where visitors came from: " + (", ".join(f"{k} {src[k]}" for k in order) or "no other sites")
                 + f", and {src.get('no referrer', 0)} with no referrer.")
    top = [f"{k} {v}" for k, v in pages.most_common() if k != "/"][:6]
    if top:
        paras.append(f"Besides the home page ({pages.get('/', 0)}), the most opened pages were "
                     + ", ".join(top) + ".")
    paras.append(f"The page script confirmed {plural(readers, 'reader')}, with "
                 f"{plural(engaged, 'engaged read')} (20 seconds or half the page). "
                 f"From the forms: {plural(messages, 'contact message')} and "
                 f"{plural(vendors, 'vendor submission')}. "
                 f"We left out {plural(automated, 'automated visit')} from cloud and hosting networks.")
    return paras, total


def send(env, to, subject, paras):
    text = "\n\n".join(paras) + "\n"
    body = "".join(f"<p>{html.escape(p)}</p>" for p in paras)
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps({"from": env.get("RESEND_FROM_EMAIL", "noreply@aunoo.ai"), "to": [to],
                         "subject": subject, "html": body, "text": text}).encode(),
        headers={"Authorization": f"Bearer {env['RESEND_API_KEY']}",
                 "Content-Type": "application/json",
                 "User-Agent": "aunoo-mailer/1.0"})   # Cloudflare refuses an empty UA
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.status, r.read().decode()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="print, do not mail")
    ap.add_argument("--to", default=DEFAULT_TO)
    ap.add_argument("--week-ending", help="the Sunday that ends the week (default: last Sunday)")
    a = ap.parse_args()

    today = dt.date.today()
    last = (dt.date.fromisoformat(a.week_ending) if a.week_ending
            else today - dt.timedelta(days=today.weekday() + 1))
    first = last - dt.timedelta(days=6)
    pfirst, plast = first - dt.timedelta(days=7), first - dt.timedelta(days=1)

    people, earliest = scan_logs(pfirst, last)
    # People only: cloud, hosting and China/Hong Kong networks are counted
    # apart (scripts/visitor_networks.py), as on the Readers tab since 27 Oct.
    import visitor_networks as networks
    automated = sum(1 for d, recs in people.items() if first <= d <= last
                    for (ip, _ua) in recs if networks.lookup(ip)["automated"])
    people = {d: {k: r for k, r in recs.items() if not networks.lookup(k[0])["automated"]}
              for d, recs in people.items()}
    week = summarise(people, first, last)
    week["automated"] = automated
    # The logs keep 14 days, so by Monday the week before is usually cut short.
    # Each run saves its week's total; compare with the saved one, or with the
    # logs when they still hold the whole week.
    hist = json.loads(HISTORY.read_text()) if HISTORY.exists() else {}
    prev = None
    # Weeks saved before 27 Oct 2026 counted automated visits too, so they
    # are not compared with a people-only week.
    if str(plast) in hist and hist[str(plast)].get("people_only"):
        prev = {"total": hist[str(plast)]["total"]}
    elif earliest and earliest <= pfirst:
        prev = summarise(people, pfirst, plast)
    env = read_env()
    forms = db_counts(env, first, last)
    paras = write_note(week, prev, forms, first, last)
    subject = f"aisocnews.com visitors, week to {fmt_day(last)}: {week['total']}"
    try:
        cf_paras, cf_total = cyberfuturists_note(first, last)
    except Exception as e:  # noqa: BLE001 — the aisocnews.com note still goes out
        cf_paras, cf_total = [f"cyberfuturists.com: the figures didn't load ({e.__class__.__name__})."], None
    paras += cf_paras
    if cf_total is not None:
        subject += f" · cyberfuturists.com: {cf_total}"
    if a.dry_run:
        print(subject + "\n\n" + "\n\n".join(paras))
        return 0
    status, resp = send(env, a.to, subject, paras)
    hist[str(last)] = {"total": week["total"], "median": week["median"],
                       "returning": week["returning"], "automated": week["automated"],
                       "people_only": True}
    HISTORY.write_text(json.dumps(hist, indent=1, sort_keys=True))
    print(f"{dt.datetime.now():%Y-%m-%d %H:%M} sent to {a.to}: {status} {resp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
