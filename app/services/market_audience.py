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
    return {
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
        "SELECT day, visitors, page_views, sources, pages, ai_reads, ai_index FROM bw_market_log_visitors"
        " WHERE market_id = :m AND day >= :since ORDER BY day"),
        {"m": market_id, "since": since}).mappings().all()
    by_day = {r["day"]: r for r in rows}
    series, sources, pages = [], collections.Counter(), collections.Counter()
    ai_reads, ai_index = collections.Counter(), collections.Counter()
    for i in range(days):
        d = since + timedelta(days=i)
        r = by_day.get(d)
        reads = {k: int(v) for k, v in ((r["ai_reads"] if r else None) or {}).items()}
        refs = {k: int(v) for k, v in ((r["sources"] if r else None) or {}).items() if k in AI_SOURCE_NAMES}
        series.append({"day": d.isoformat(),
                       "visitors": int(r["visitors"]) if r else None,
                       "page_views": int(r["page_views"]) if r else None,
                       "ai_reads": sum(reads.values()) if r else None,
                       "ai_referrals": sum(refs.values()) if r else None})
        if r:
            sources.update({k: int(v) for k, v in (r["sources"] or {}).items()})
            pages.update({k: int(v) for k, v in (r["pages"] or {}).items()})
            ai_reads.update(reads)
            ai_index.update({k: int(v) for k, v in (r["ai_index"] or {}).items()})
    first = conn.execute(text(
        "SELECT MIN(day) FROM bw_market_log_visitors WHERE market_id = :m AND visitors > 0"),
        {"m": market_id}).scalar()
    have = [s for s in series if s["visitors"] is not None]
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
                "confirmed_readers", "confirmed_views", "engaged_reads", "outside_link_clicks"])
    log = {s["day"]: s for s in (result.get("log") or {}).get("daily", [])}
    for s in result["daily"]:
        lg = log.get(s["day"]) or {}
        w.writerow([s["day"], "" if lg.get("visitors") is None else lg["visitors"],
                    "" if lg.get("page_views") is None else lg["page_views"],
                    "" if lg.get("ai_referrals") is None else lg["ai_referrals"],
                    "" if lg.get("ai_reads") is None else lg["ai_reads"],
                    s["visitors"], s["page_views"], s["engaged"], s["clicks"]])
    return buf.getvalue()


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
