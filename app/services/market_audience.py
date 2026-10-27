"""Who reads a public market site, counted so the numbers stand up in front
of a sponsor.

Server logs overstate readers. On aisocnews.com between 8 and 22 Oct 2026
they showed 200 to 320 browser addresses a day, and badaura taught us most
such addresses are scanners and crawlers wearing a Chrome user agent. So a
small script on the public pages (``BEACON_JS``) reports only what a person
did: a view once the tab is visible, a real input event has fired and 1.5
seconds of visible time have passed; an engaged read after 20 seconds or
half the page; a click on an outside link; and the read time on leaving.

Privacy: no IP, user agent or cookie is stored. ``visit`` is random per page
load. ``reader`` is a hash of IP and user agent under a salt that changes
each day and is deleted after it, so a reader counts once a day and cannot
be followed across days. That is the method Plausible uses, and it is why
"visitors" here are counted once per day: a 30-day figure is the sum of the
daily counts.
"""

from __future__ import annotations

import collections
import csv
import hashlib
import io
import re
import secrets
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit
from zoneinfo import ZoneInfo

from sqlalchemy import text

_TZ = ZoneInfo("Europe/Berlin")
KINDS = ("view", "engaged", "click", "leave")
#: No page load sends more than this; a script that does is not a reader.
MAX_EVENTS_PER_VISIT = 25
_VISIT_RE = re.compile(r"^[0-9a-f]{16,32}$")
#: The page parameters that name a page. Everything else is dropped, above
#: all a subscriber's ``key`` and a signed link's ``token``.
_PAGE_KEYS = ("view", "section", "page", "piece", "topic")
_BOT_UA = re.compile(
    r"bot|crawl|spider|slurp|headless|phantom|puppeteer|playwright|selenium|"
    r"lighthouse|preview|python|curl|wget|java|go-http|node-fetch|axios",
    re.I)


def _today() -> date:
    return datetime.now(_TZ).date()


def _salt(conn, day: date) -> str:
    """Today's salt, made on first use. Older salts are deleted, which is
    what makes yesterday's hashes impossible to match again."""
    row = conn.execute(text("SELECT salt FROM bw_market_audience_salts WHERE day = :d"),
                       {"d": day}).scalar()
    if row:
        return row
    conn.execute(text("""
        INSERT INTO bw_market_audience_salts (day, salt) VALUES (:d, :s)
        ON CONFLICT (day) DO NOTHING
    """), {"d": day, "s": secrets.token_hex(32)})
    conn.execute(text("DELETE FROM bw_market_audience_salts WHERE day < :d"), {"d": day})
    return conn.execute(text("SELECT salt FROM bw_market_audience_salts WHERE day = :d"),
                        {"d": day}).scalar()


def clean_page(raw: Optional[str]) -> str:
    """The page as a short path a person can read: '/' or
    '/?section=launches'. Unknown parameters are dropped."""
    parts = urlsplit(str(raw or "/")[:400])
    keep = [(k, v[:40]) for k, v in parse_qsl(parts.query) if k in _PAGE_KEYS and v]
    keep = [(k, v) for k, v in keep if not (k == "view" and v == "v2")]
    path = parts.path if parts.path.startswith("/") else "/"
    return (path[:80] + ("?" + urlencode(keep) if keep else ""))[:160]


def clean_source(page: Optional[str], referrer: Optional[str], own_hosts: tuple) -> str:
    """See _source; one name per network, so LinkedIn's site, app, short
    links and a utm tag all count as linkedin.com."""
    s = _source(page, referrer, own_hosts)
    if s == "t.co":
        return "x.com"
    for net in ("linkedin", "reddit", "slack", "facebook", "twitter", "bsky"):
        if net in s:
            return {"twitter": "x.com", "bsky": "bsky.app"}.get(net, f"{net}.com")
    return s


def _source(page: Optional[str], referrer: Optional[str], own_hosts: tuple) -> str:
    """Where the reader came from. A tag on the link (utm_source, ref) wins,
    because LinkedIn's app and Product Hunt send no referrer; then the
    referring site; else 'direct'. A click from one of our own pages is
    'internal'."""
    q = dict(parse_qsl(urlsplit(str(page or "")).query))
    tag = q.get("utm_source") or q.get("ref")
    if tag:
        return re.sub(r"[^a-z0-9._-]", "", tag.lower())[:80] or "tagged"
    ref = str(referrer or "")
    if ref.startswith("android-app://"):
        app = ref[len("android-app://"):].strip("/").split("/")[0]
        return (app.split(".")[1] if app.count(".") >= 1 else app)[:80]
    host = (urlsplit(ref).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if not host:
        return "direct"
    if host in own_hosts:
        return "internal"
    if host.startswith("lnkd.in") or host.endswith("linkedin.com"):
        return "linkedin.com"
    if re.match(r"^(google|bing|duckduckgo|yahoo)\.", host) or ".google." in host:
        return host.split(".")[0] + " search"
    return host[:80]


def clean_target(raw: Optional[str]) -> Optional[str]:
    """An outside link as host and path, without its query string."""
    parts = urlsplit(str(raw or "")[:600])
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return None
    host = parts.hostname.lower()
    return (host[4:] if host.startswith("www.") else host) + parts.path[:200]


def record(conn, market_id: int, event: Dict[str, Any], *, ip: str, user_agent: str,
           own_hosts: tuple) -> bool:
    """Store one event. False when it is turned away; the caller answers
    204 either way, so a script learns nothing from the answer."""
    kind = str(event.get("kind") or "")
    visit = str(event.get("visit") or "").lower()
    if kind not in KINDS or not _VISIT_RE.match(visit):
        return False
    if not user_agent or _BOT_UA.search(user_agent):
        return False
    sent = conn.execute(text(
        "SELECT COUNT(*) FROM bw_market_page_events WHERE visit = :v"), {"v": visit}).scalar()
    if sent >= MAX_EVENTS_PER_VISIT:
        return False
    if kind != "view":
        # Every other event belongs to a view this page load already sent.
        seen = conn.execute(text("""
            SELECT 1 FROM bw_market_page_events
            WHERE visit = :v AND kind = 'view' AND market_id = :m LIMIT 1
        """), {"v": visit, "m": market_id}).first()
        if not seen:
            return False
    elif sent:
        return False  # one view per page load
    target = clean_target(event.get("target")) if kind == "click" else None
    if kind == "click" and not target:
        return False
    day = _today()
    reader = hashlib.sha256(
        f"{_salt(conn, day)}|{ip}|{user_agent}".encode()).hexdigest()[:32]

    def _int(v, lo, hi):
        try:
            return max(lo, min(hi, int(float(v))))
        except (TypeError, ValueError):
            return None

    conn.execute(text("""
        INSERT INTO bw_market_page_events
            (market_id, visit, reader, kind, page, source, target, dwell_s, scroll_pct)
        VALUES (:m, :v, :r, :k, :p, :s, :t, :d, :sc)
    """), {"m": market_id, "v": visit, "r": reader, "k": kind,
           "p": clean_page(event.get("page")),
           "s": clean_source(event.get("page"), event.get("ref"), own_hosts),
           "t": target, "d": _int(event.get("dwell"), 0, 86400),
           "sc": _int(event.get("scroll"), 0, 100)})
    conn.commit()
    return True


def stats(conn, market_id: int, days: int = 30) -> Dict[str, Any]:
    """The period in numbers, for the Readers tab and the sponsor CSV."""
    since = datetime.now(_TZ).date() - timedelta(days=days - 1)
    p = {"m": market_id, "since": since}
    tz = "Europe/Berlin"
    daily = [dict(r) for r in conn.execute(text(f"""
        SELECT (created_at AT TIME ZONE '{tz}')::date AS day,
               COUNT(DISTINCT reader) FILTER (WHERE kind = 'view') AS visitors,
               COUNT(*) FILTER (WHERE kind = 'view') AS page_views,
               COUNT(*) FILTER (WHERE kind = 'engaged') AS engaged,
               COUNT(*) FILTER (WHERE kind = 'click') AS clicks
        FROM bw_market_page_events
        WHERE market_id = :m AND (created_at AT TIME ZONE '{tz}')::date >= :since
        GROUP BY 1 ORDER BY 1
    """), p).mappings().all()]
    by_day = {r["day"]: r for r in daily}
    series = []
    for i in range(days):
        d = since + timedelta(days=i)
        r = by_day.get(d) or {}
        series.append({"day": d.isoformat(), "visitors": int(r.get("visitors") or 0),
                       "page_views": int(r.get("page_views") or 0),
                       "engaged": int(r.get("engaged") or 0),
                       "clicks": int(r.get("clicks") or 0)})
    totals = {k: sum(s[k] for s in series) for k in ("visitors", "page_views", "engaged", "clicks")}
    read = conn.execute(text(f"""
        SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY dwell_s)
        FROM bw_market_page_events
        WHERE market_id = :m AND kind = 'leave' AND dwell_s IS NOT NULL
          AND (created_at AT TIME ZONE '{tz}')::date >= :since
    """), p).scalar()

    def _top(col: str, kind: str, n: int = 12, skip_internal: bool = False):
        extra = "AND source <> 'internal'" if skip_internal else ""
        return [{"name": r[0], "count": int(r[1])} for r in conn.execute(text(f"""
            SELECT {col}, COUNT(*) FROM bw_market_page_events
            WHERE market_id = :m AND kind = :k AND {col} IS NOT NULL {extra}
              AND (created_at AT TIME ZONE '{tz}')::date >= :since
            GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT {n}
        """), {**p, "k": kind}).fetchall()]

    first = conn.execute(text(
        "SELECT MIN(created_at) FROM bw_market_page_events WHERE market_id = :m"),
        {"m": market_id}).scalar()
    clicks_all = _top("target", "click", n=1000)
    return {
        "sponsors": _sponsor_clicks(conn, market_id, since, clicks_all),
        "log": _log_stats(conn, market_id, since, days),
        "days": days, "since": since.isoformat(),
        "counting_since": first.isoformat() if first else None,
        "totals": {**totals,
                   "engaged_share": round(totals["engaged"] / totals["page_views"], 3)
                   if totals["page_views"] else None,
                   "median_read_seconds": int(read) if read is not None else None},
        "daily": series,
        "sources": _top("source", "view", skip_internal=True),
        "pages": _top("page", "view"),
        "clicks": _top("target", "click", n=20),
    }


def _sponsor_clicks(conn, market_id: int, since, clicks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Clicks on each sponsored Featured item (market_featured) live in the
    period, for the sponsor's monthly report. A click counts when the page
    script's target matches the item's link (host and path). Views are the
    confirmed page views of the front page while the item was live, because
    the Featured card shows on every front page view."""
    rows = [dict(r) for r in conn.execute(text("""
        SELECT id, title, url, COALESCE(publisher, vendor, '') AS sponsor, kind,
               created_at, starts_at, ends_at, active
        FROM market_featured
        WHERE market_id = :m AND sponsored
          AND (ends_at IS NULL OR ends_at >= :since)
        ORDER BY sort_order, id
    """), {"m": market_id, "since": since}).mappings().all()]
    by_target = {c["name"]: c["count"] for c in clicks}
    out = []
    for r in rows:
        want = clean_target(r["url"]) or ""
        n = sum(v for k, v in by_target.items() if k and (k == want or k.rstrip("/") == want.rstrip("/")))
        live_from = max(filter(None, [r["starts_at"], r["created_at"]]))
        views = conn.execute(text("""
            SELECT COUNT(*) FROM bw_market_page_events
            WHERE market_id = :m AND kind = 'view' AND page = '/'
              AND created_at >= GREATEST(:f, CAST(:since AS date))
              AND (CAST(:e AS timestamptz) IS NULL OR created_at <= :e)
        """), {"m": market_id, "f": live_from, "since": since, "e": r["ends_at"]}).scalar() or 0
        out.append({"id": r["id"], "title": r["title"], "sponsor": r["sponsor"], "kind": r["kind"],
                    "url": r["url"], "clicks": int(n), "front_page_views": int(views),
                    "live": bool(r["active"]),
                    "ends": r["ends_at"].date().isoformat() if r["ends_at"] else None})
    return out


# Names scripts/aisocnews_weekly_visitors.py gives a visitor who came from an
# AI assistant (its AI_SOURCES values).
AI_SOURCE_NAMES = {"ChatGPT", "Perplexity", "Claude", "Gemini", "Copilot", "You.com", "Mistral",
                   "Grok", "DeepSeek"}


def _log_stats(conn, market_id: int, since, days: int) -> Dict[str, Any]:
    """Visitors from the nginx log (bw_market_log_visitors, written hourly by
    scripts/market_log_visitors.py with the weekly visitor note's test). This
    is the headline figure: it covers every day the logs held, not only the
    days since the page script went in."""
    rows = conn.execute(text(
        "SELECT day, visitors, page_views, sources, pages, ai_reads, ai_index,"
        " automated, automated_by, regions, countries, business FROM bw_market_log_visitors"
        " WHERE market_id = :m AND day >= :since ORDER BY day"),
        {"m": market_id, "since": since}).mappings().all()
    by_day = {r["day"]: r for r in rows}
    series, sources, pages = [], collections.Counter(), collections.Counter()
    ai_reads, ai_index = collections.Counter(), collections.Counter()
    automated_by, regions, countries, business = (collections.Counter(), collections.Counter(),
                                                  collections.Counter(), collections.Counter())
    weekday = weekend = 0
    # Days written before mm_042 counted automated visits as people and have
    # no regions; the network figures cover only the days that have them.
    network_days = 0
    for i in range(days):
        d = since + timedelta(days=i)
        r = by_day.get(d)
        reads = {k: int(v) for k, v in ((r["ai_reads"] if r else None) or {}).items()}
        refs = {k: int(v) for k, v in ((r["sources"] if r else None) or {}).items() if k in AI_SOURCE_NAMES}
        has_net = bool(r and (r["regions"] or r["automated"]))
        series.append({"day": d.isoformat(),
                       "visitors": int(r["visitors"]) if r else None,
                       "page_views": int(r["page_views"]) if r else None,
                       "ai_reads": sum(reads.values()) if r else None,
                       "ai_referrals": sum(refs.values()) if r else None,
                       "automated": int(r["automated"]) if has_net else None})
        if has_net:
            network_days += 1
            automated_by.update({k: int(v) for k, v in (r["automated_by"] or {}).items()})
            regions.update({k: int(v) for k, v in (r["regions"] or {}).items()})
            countries.update({k: int(v) for k, v in (r["countries"] or {}).items()})
            business.update({k: int(v) for k, v in (r["business"] or {}).items()})
            if d.weekday() < 5:
                weekday += int(r["visitors"])
            else:
                weekend += int(r["visitors"])
        if r:
            sources.update({k: int(v) for k, v in (r["sources"] or {}).items()})
            pages.update({k: int(v) for k, v in (r["pages"] or {}).items()})
            ai_reads.update(reads)
            ai_index.update({k: int(v) for k, v in (r["ai_index"] or {}).items()})
    first = conn.execute(text(
        "SELECT MIN(day) FROM bw_market_log_visitors WHERE market_id = :m AND visitors > 0"),
        {"m": market_id}).scalar()
    if first:  # days before the site's first visitor are before launch, not zero
        for s_ in series:
            if s_["day"] < first.isoformat():
                s_.update({"visitors": None, "page_views": None, "ai_reads": None, "ai_referrals": None,
                       "automated": None})
    have = [s for s in series if s["visitors"] is not None]
    people = sum(regions.values())
    share = lambda n: round(n / people, 3) if people else None  # noqa: E731
    return {
        "first_day": first.isoformat() if first else None,
        "days_with_data": len(have),
        "totals": {"visitors": sum(s["visitors"] for s in have),
                   "page_views": sum(s["page_views"] for s in have)},
        "daily": series,
        "sources": [{"name": k, "count": v, "ai": k in AI_SOURCE_NAMES} for k, v in sources.most_common()],
        "pages": [{"name": k, "count": v} for k, v in pages.most_common()],
        # AI traffic. referrals: people who clicked through from an AI
        # assistant. reads: pages an assistant fetched because a person asked
        # it something. index: pages AI search engines fetched for their index.
        # Network figures (mm_042): who connects from where. ``people`` is the
        # visitor count over the days that have them, the base for the shares.
        "networks": {
            "days": network_days,
            "people": people,
            "automated": sum(automated_by.values()),
            "automated_by": [{"name": k, "count": v} for k, v in automated_by.most_common()],
            "regions": [{"name": k, "count": v, "share": share(v)} for k, v in regions.most_common()],
            "countries": [{"name": k, "count": v, "share": share(v)}
                          for k, v in countries.most_common(15)],
            "business": {
                "work_network": business.get("gateway", 0),
                "work_network_share": share(business.get("gateway", 0)),
                "desktop": business.get("desktop", 0),
                "desktop_share": share(business.get("desktop", 0)),
                "mobile": business.get("mobile", 0),
                "weekday_share": round(weekday / (weekday + weekend), 3)
                if weekday + weekend else None,
            },
        },
        "ai": {
            "referrals": sum(v for k, v in sources.items() if k in AI_SOURCE_NAMES),
            "referrals_by": [{"name": k, "count": v} for k, v in sources.most_common() if k in AI_SOURCE_NAMES],
            "reads": sum(ai_reads.values()),
            "reads_by": [{"name": k, "count": v} for k, v in ai_reads.most_common()],
            "index": sum(ai_index.values()),
            "index_by": [{"name": k, "count": v} for k, v in ai_index.most_common()],
        },
    }


def stats_csv(result: Dict[str, Any]) -> str:
    """The daily figures as a CSV a sponsor can open. Visitors and page views
    come from the server log; the confirmed columns from the page script."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["day", "visitors", "page_views", "visitors_from_ai", "ai_assistant_reads",
                "automated_visits_left_out",
                "confirmed_readers", "confirmed_views", "engaged_reads", "outside_link_clicks"])
    log = {s["day"]: s for s in (result.get("log") or {}).get("daily", [])}
    for s in result["daily"]:
        lg = log.get(s["day"]) or {}
        w.writerow([s["day"], "" if lg.get("visitors") is None else lg["visitors"],
                    "" if lg.get("page_views") is None else lg["page_views"],
                    "" if lg.get("ai_referrals") is None else lg["ai_referrals"],
                    "" if lg.get("ai_reads") is None else lg["ai_reads"],
                    "" if lg.get("automated") is None else lg["automated"],
                    s["visitors"], s["page_views"], s["engaged"], s["clicks"]])
    return buf.getvalue()


def stats_html(result: Dict[str, Any], market_name: str, site: str = "") -> str:
    """The period as one self-contained HTML page to send a sponsor: the
    figures, a chart that names each day's numbers on hover, and the tables.
    No external files, so it opens offline."""
    import html as _h
    e = lambda x: _h.escape(str(x))
    log = result.get("log") or {}
    lt = log.get("totals") or {}
    ai = log.get("ai") or {}
    t = result["totals"]
    days = [d for d in log.get("daily") or [] if d.get("visitors") is not None]
    title = f"Readers: {market_name}" + (f" ({site})" if site else "")
    nice = lambda iso: f"{date.fromisoformat(iso).day} {date.fromisoformat(iso):%B %Y}"
    period = (f"{nice(days[0]['day'])} to {nice(days[-1]['day'])}" if days
              else f"last {result['days']} days")

    def tiles(items):
        return '<div class="tiles">' + "".join(
            f'<div class="tile"><div class="l">{e(l)}</div><div class="v">{e(v)}</div>'
            f'<div class="m">{e(m)}</div></div>' for l, v, m in items) + "</div>"

    def table(caption, header, rows):
        if not rows:
            return f'<section><h3>{e(caption)}</h3><p class="m">Nothing yet.</p></section>'
        body = "".join(f"<tr><td>{e(r['name'])}{' <span class=ai>AI</span>' if r.get('ai') else ''}</td>"
                       f"<td class=n>{r['count']:,}</td></tr>" for r in rows)
        return (f'<section><h3>{e(caption)}</h3><table><thead><tr><th>{e(header)}</th>'
                f'<th class=n>Count</th></tr></thead><tbody>{body}</tbody></table></section>')

    chart = ""
    if days:
        W, H, P = 760, 240, 34
        top = max(1, max(max(d["visitors"], d["page_views"]) for d in days))
        step = (W - 2 * P) / max(1, len(days) - 1)
        x = lambda i: P + i * step
        y = lambda v: H - P - (H - 2 * P) * v / top
        line = lambda k: " ".join(f"{x(i):.1f},{y(d[k]):.1f}" for i, d in enumerate(days))
        dots = "".join(
            f'<g class="pt"><rect x="{x(i) - step / 2:.1f}" y="{P}" width="{max(step, 8):.1f}" '
            f'height="{H - 2 * P}" fill="transparent"/>'
            f'<circle cx="{x(i):.1f}" cy="{y(d["visitors"]):.1f}" r="3" class="c1"/>'
            f'<circle cx="{x(i):.1f}" cy="{y(d["page_views"]):.1f}" r="3" class="c2"/>'
            f'<title>{e(d["day"])}: {d["visitors"]} visitors, {d["page_views"]} page views'
            f'{", %d AI assistant reads" % d["ai_reads"] if d.get("ai_reads") else ""}</title></g>'
            for i, d in enumerate(days))
        labels = "".join(f'<text x="{x(i):.1f}" y="{H - 10}" text-anchor="middle">{e(d["day"][5:])}</text>'
                         for i, d in enumerate(days) if len(days) <= 16 or i % 2 == 0)
        chart = (f'<section><h3>By day</h3><svg viewBox="0 0 {W} {H}" role="img" '
                 f'aria-label="Visitors and page views by day">'
                 f'<line x1="{P}" y1="{H - P}" x2="{W - P}" y2="{H - P}" class="ax"/>'
                 f'<text x="{P - 6}" y="{P + 4}" text-anchor="end">{top}</text>'
                 f'<text x="{P - 6}" y="{H - P + 4}" text-anchor="end">0</text>'
                 f'<polyline points="{line("page_views")}" class="l2"/>'
                 f'<polyline points="{line("visitors")}" class="l1"/>{dots}{labels}</svg>'
                 f'<p class="m"><span class="k1"></span> Visitors <span class="k2"></span> Page views. '
                 f'Hover a day for its numbers.</p></section>')

    med = t.get("median_read_seconds")
    net = log.get("networks") or {}
    biz = net.get("business") or {}
    pct = lambda x: "—" if x is None else f"{round(x * 100)}%"  # noqa: E731
    shared = lambda rows: [{"name": f"{r['name']} ({pct(r.get('share'))})", "count": r["count"]}  # noqa: E731
                           for r in rows]
    sponsors = result.get("sponsors") or []
    sponsor_rows = "".join(
        f"<tr><td>{e(r['title'])}<div class=m>{e(r['sponsor'])} · {e(r['kind'])}"
        f"{' · ends ' + e(r['ends']) if r.get('ends') else ''}</div></td>"
        f"<td class=n>{r['front_page_views']:,}</td><td class=n>{r['clicks']:,}</td></tr>"
        for r in sponsors)
    sponsor_html = (
        "<h2>Sponsored placements</h2>"
        + ("<section><table><thead><tr><th>Placement</th><th class=n>Front page views while live</th>"
           f"<th class=n>Clicks</th></tr></thead><tbody>{sponsor_rows}</tbody></table>"
           "<p class=m>Page script: confirmed views of the front page, where the placement shows, "
           "and clicks on its link, since the script went in.</p></section>"
           if sponsors else "<p class=m>No sponsored placements in this period.</p>"))
    network_html = ""
    if net.get("days"):
        network_html = (
            f"<h2>Who reads</h2><p class=m>From the server log, {net['days']} days, "
            f"{net['people']:,} visitors.</p>"
            + tiles([("On a work network", pct(biz.get("work_network_share")),
                      f"{biz.get('work_network', 0):,} visitors through a corporate security gateway"),
                     ("On a desktop", pct(biz.get("desktop_share")),
                      f"{biz.get('desktop', 0):,} desktop, {biz.get('mobile', 0):,} mobile"),
                     ("On weekdays", pct(biz.get("weekday_share")), "share of visitors Monday to Friday"),
                     ("Automated, left out", f"{net.get('automated', 0):,}",
                      "cloud and hosting networks, China and Hong Kong")])
            + '<div class="grid">'
            + table("By region", "Region", shared(net.get("regions") or []))
            + table("Top countries", "Country", shared(net.get("countries") or []))
            + table("Automated visits left out", "Reason", net.get("automated_by") or [])
            + "</div>")
    css = """
:root{--bg:#fff;--fg:#0f172a;--mut:#64748b;--line:#e2e8f0;--c1:#0E7C86;--c2:#7c3aed;--card:#f8fafc}
@media (prefers-color-scheme:dark){:root{--bg:#0b1120;--fg:#e5e7eb;--mut:#94a3b8;--line:#334155;--card:#111827}}
body{background:var(--bg);color:var(--fg);font:15px/1.5 system-ui,-apple-system,Segoe UI,sans-serif;margin:0;padding:24px 16px}
main{max-width:860px;margin:0 auto}h1{font-size:1.5rem;margin:0 0 4px}h2{font-size:1.1rem;margin:28px 0 8px}
h3{font-size:.95rem;margin:0 0 6px}.m{color:var(--mut);font-size:.82rem}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px;margin:12px 0}
.tile{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px}
.tile .l{color:var(--mut);font-size:.8rem}.tile .v{font-size:1.6rem;font-weight:600}.tile .m{font-size:.75rem}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:16px}
section{margin:14px 0}table{width:100%;border-collapse:collapse;font-size:.88rem}
th{text-align:left;color:var(--mut);font-weight:400}td,th{padding:4px 0;border-top:1px solid var(--line)}
.n{text-align:right;font-variant-numeric:tabular-nums}.ai{font-size:.7rem;background:var(--c2);color:#fff;border-radius:4px;padding:0 4px}
svg{width:100%;height:auto}svg text{fill:var(--mut);font-size:11px}.ax{stroke:var(--line)}
.l1,.l2{fill:none;stroke-width:2}.l1{stroke:var(--c1)}.l2{stroke:var(--c2)}.c1{fill:var(--c1)}.c2{fill:var(--c2)}
.pt circle{opacity:0}.pt:hover circle{opacity:1}
.k1,.k2{display:inline-block;width:10px;height:10px;border-radius:2px;margin:0 2px 0 8px}.k1{background:var(--c1)}.k2{background:var(--c2)}
"""
    parts = [
        f"<!doctype html><html lang=en><head><meta charset=utf-8>"
        f"<meta name=viewport content='width=device-width,initial-scale=1'><title>{e(title)}</title>"
        f"<style>{css}</style></head><body><main>",
        f"<h1>{e(title)}</h1><p class=m>{e(period)}. Generated "
        f"{datetime.now(_TZ):%d %B %Y, %H:%M} Berlin time.</p>",
        "<h2>Visitors</h2>",
        tiles([("Visitors", f"{lt.get('visitors', 0):,}", "from the server log"),
               ("Page views", f"{lt.get('page_views', 0):,}", "from the server log"),
               ("Confirmed readers", f"{t['visitors']:,}", "page script"),
               ("Engaged reads", f"{t['engaged']:,}",
                f"20 seconds or half the page; median read {seconds_text(med)}")]),
        chart,
        network_html,
        "<h2>AI</h2>",
        tiles([("Visitors from AI", f"{ai.get('referrals', 0):,}", "clicked through from an AI assistant"),
               ("AI assistant reads", f"{ai.get('reads', 0):,}", "an assistant read a page because a person asked"),
               ("AI search indexing", f"{ai.get('index', 0):,}", "pages read for an AI search index")]),
        '<div class="grid">',
        table("Clicked through from", "Assistant", ai.get("referrals_by") or []),
        table("Read by", "Assistant", ai.get("reads_by") or []),
        table("Indexed by", "Search engine", ai.get("index_by") or []),
        "</div><h2>Where visitors came from and what they read</h2><div class=grid>",
        table("Sources", "Source", log.get("sources") or []),
        table("Pages opened", "Page", log.get("pages") or []),
        table("Outside links clicked", "Link", result.get("clicks") or []),
        "</div>",
        sponsor_html,
        "<h2>How we count</h2><p class=m>A visitor is one address and browser on one day that "
        "opened a page in an ordinary browser and also opened a second page, came from another "
        "site, or loaded the site icon. Crawlers, scripts and our own server are left out, and "
        "so are visits from cloud and hosting networks or from China and Hong Kong, which are "
        "almost always automated; those are counted separately. Region, country and work "
        "network come from the visitor's address, looked up on our own server with DB-IP's "
        "free databases (IP geolocation by DB-IP, db-ip.com). A work network means the visit "
        "came through a corporate security gateway such as Zscaler or Netskope. "
        "Confirmed readers come from a script on the page that counts only when someone has "
        "moved the mouse, typed or touched the screen. AI assistant reads are pages fetched by "
        "ChatGPT, Claude, Perplexity and similar assistants because a person asked them "
        "something. No cookies are set, and no IP address or browser string is kept in these "
        "figures.</p>",
        "</main></body></html>",
    ]
    return "".join(parts)


def seconds_text(s) -> str:
    if s is None:
        return "not yet measured"
    return f"{s}s" if s < 60 else f"{s // 60}m {s % 60}s"


# The page script. It counts nothing until a person is plainly there: the
# tab visible, navigator.webdriver false, a real input event, and 1.5 s of
# VISIBLE time. Time in a background tab does not count as reading.
BEACON_JS = r"""<script>(function(){try{
if(navigator.webdriver||!window.JSON)return;
var U=%(url)s,a=new Uint8Array(12);(window.crypto||{}).getRandomValues?crypto.getRandomValues(a):a.forEach(function(_,i){a[i]=Math.random()*256|0});
var V=Array.prototype.map.call(a,function(b){return('0'+b.toString(16)).slice(-2)}).join('');
var vis=0,since=document.visibilityState==='visible'?Date.now():0,input=false,viewed=false,engaged=false,left=false,scroll=0,n=0;
function dwell(){return vis+(since?Date.now()-since:0)}
function send(k,x){if(n>=24)return;n++;var o={visit:V,kind:k,page:location.pathname+location.search,ref:document.referrer,dwell:Math.round(dwell()/1000),scroll:scroll};for(var i in x)o[i]=x[i];var b=JSON.stringify(o);
if(navigator.sendBeacon&&navigator.sendBeacon(U,new Blob([b],{type:'application/json'})))return;
try{fetch(U,{method:'POST',body:b,keepalive:true,headers:{'Content-Type':'application/json'}})}catch(e){}}
document.addEventListener('visibilitychange',function(){if(document.visibilityState==='visible'){since=Date.now()}else{if(since){vis+=Date.now()-since;since=0}if(viewed&&!left){left=true;send('leave')}}});
['pointerdown','pointermove','keydown','wheel','touchstart'].forEach(function(e){addEventListener(e,function(){input=true},{passive:true,once:true})});
addEventListener('scroll',function(){var h=document.documentElement,m=(h.scrollHeight-innerHeight)||1;scroll=Math.max(scroll,Math.min(100,Math.round(100*scrollY/m)))},{passive:true});
setInterval(function(){if(!viewed&&input&&since&&dwell()>=1500){viewed=true;send('view')}
if(viewed&&!engaged&&(dwell()>=20000||scroll>=50)){engaged=true;send('engaged')}},500);
document.addEventListener('click',function(e){var t=e.target&&e.target.closest&&e.target.closest('a[href]');if(!t||!viewed)return;
if(t.host&&t.host!==location.host&&/^https?:/.test(t.href))send('click',{target:t.href})},true);
addEventListener('pagehide',function(){if(viewed&&!left){left=true;send('leave')}});
}catch(e){}})();</script>"""


def beacon_tag(market_id: int) -> str:
    import json
    return BEACON_JS % {"url": json.dumps(f"/api/market-monitor/markets/{int(market_id)}/beacon")}
