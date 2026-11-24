"""One company's public page on a market site: ``/?vendor=<brand id>`` on
aisocnews.com, securingainews.com and exposuremanagementnews.com.

Cyberfuturists' vendor directory links here ("Tracked on ..."), and so does
the Top 40 chart on the front page.

What the page shows, free: who the company is, where it sits on the Market
Maturity Map and in the Top 40, its last funding, its headcount and open
roles as numbers, and its five latest developments. All of that is already
readable on the front page or the maturity map; this page puts it in one
place.

What it keeps back for the intelligence feed (user, 6 Nov 2026: "keep
something good back to justify signing up"): the measures behind the map
score and the comparison with peers, the full dated record, the open roles
by title and place, the headcount history and every article we hold. The
page says how many of each there are, so the reader can see what the key
adds. Each item matches one in ``market_subscription._whats_inside``, which
names only what a key can reach today.
"""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from app.services.market_report_html import (
    CF_SITE, DARK_CSS, EXTRA_CSS, NEWS_CSS, V2_CSS, V2_SECTIONS, _FONT_LINK_V2,
    _book_link, _brand_line, _cf_network_market, _contact_panel, _feed_links, _pricing_link,
    _relink, _theme_toggle, _v2_logos, _v2_stories, _v2_theme_css, esc,
    v2_document)

logger = logging.getLogger(__name__)

# The market's developments take 3-6 s to work out, and every company page
# needs them. One computation per market serves every company page for this
# long; the front page keeps its own.
_DEV_TTL = 15 * 60
_DEV_DAYS = 180
_dev_cache: Dict[int, tuple] = {}
_dev_lock = threading.Lock()
_dev_refreshing: set = set()

SHOWN_DEVELOPMENTS = 5

_CSS = """
.mm-v2 .v2-mast.vp-head { display:block; }
.mm-v2 .vp-mast { display:flex; justify-content:flex-start; gap:var(--s-5); align-items:flex-start; }
.mm-v2 .vp-mast > div { flex:1 1 auto; min-width:0; }
.mm-v2 .v2-main.vp-main { grid-template-columns:minmax(0,1fr); align-content:start; }
.mm-v2 .vp-logo { width:56px; height:56px; border-radius:10px; object-fit:contain;
  background:#fff; border:1px solid var(--sidebar-border); padding:6px; display:block; margin:0 0 var(--s-3); }
.mm-v2 .vp-facts { display:grid; grid-template-columns:max-content 1fr; gap:var(--s-2) var(--s-5);
  margin:0; font-size:.95rem; }
.mm-v2 .vp-facts dt { color:var(--n-muted); }
.mm-v2 .vp-facts dd { margin:0; }
.mm-v2 .vp-big { font-size:1.5rem; font-weight:600; line-height:1.2; }
.mm-v2 .vp-note { color:var(--n-muted); font-size:.875rem; margin:var(--s-2) 0 0; }
.mm-v2 .vp-key { border-top:3px solid var(--accent); }
.mm-v2 .vp-key ul { margin:var(--s-3) 0 var(--s-4); padding-left:1.1rem; }
.mm-v2 .vp-key li { margin:0 0 var(--s-2); }
.mm-v2 .vp-btn { display:inline-block; padding:.55rem 1rem; border-radius:6px; background:var(--accent);
  color:#fff !important; font-weight:600; text-decoration:none; }
.mm-v2 .vp-ask { font-style:italic; color:var(--n-muted); }
"""


def _developments(conn, market: Dict[str, Any]) -> List[Dict[str, Any]]:
    """The market's developments for the last 180 days. A fresh copy comes from
    the cache; a stale one is served at once while a background thread works
    out the next, so only the first page after a restart waits."""
    from app.services import market_assessment as ma

    mid = int(market["id"])
    with _dev_lock:
        hit = _dev_cache.get(mid)
        if hit and time.time() - hit[0] < _DEV_TTL:
            return hit[1]
        if hit:
            if mid not in _dev_refreshing:
                _dev_refreshing.add(mid)
                threading.Thread(target=_refresh, args=(dict(market),), daemon=True).start()
            return hit[1]
    devs = ma.material_developments(conn, mid, _DEV_DAYS, market=market)["developments"]
    with _dev_lock:
        _dev_cache[mid] = (time.time(), devs)
    return devs


def _refresh(market: Dict[str, Any]) -> None:
    from app.database import get_database_instance
    from app.services import market_assessment as ma

    mid = int(market["id"])
    try:
        conn = get_database_instance()._temp_get_connection()
        try:
            devs = ma.material_developments(conn, mid, _DEV_DAYS, market=market)["developments"]
        finally:
            conn.close()
        with _dev_lock:
            _dev_cache[mid] = (time.time(), devs)
    except Exception as exc:                                      # noqa: BLE001
        logger.warning("company page: developments refresh for market %s failed: %s", mid, exc)
    finally:
        with _dev_lock:
            _dev_refreshing.discard(mid)


def _safe(conn, what: str, fn, *args, **kwargs):
    """One input to the page; a failure leaves that part out rather than the page."""
    try:
        return fn(*args, **kwargs)
    except Exception as exc:                                      # noqa: BLE001
        logger.warning("company page: %s failed: %s", what, exc)
        try:
            conn.rollback()
        except Exception:                                         # noqa: BLE001
            pass
        return None


def _vendor(conn, market_id: int, brand_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute(text("""
        SELECT b.id AS brand_id, b.display_name, mb.role,
               p.hq_country, p.founded_year, p.employee_count, p.funding_total_musd,
               p.last_funding_type, p.operating_status, p.description,
               c.segment, c.status, c.acquired_by,
               (SELECT vi.display_value FROM bw_vendor_identifiers vi
                 WHERE vi.brand_id = b.id AND vi.kind = 'website_url' AND vi.valid_to IS NULL
                 ORDER BY vi.id LIMIT 1) AS website
          FROM bw_market_brands mb
          JOIN bw_brands b ON b.id = mb.brand_id
          LEFT JOIN bw_entity_profiles p ON p.brand_id = b.id
          LEFT JOIN bw_market_vendor_controls c ON c.market_id = mb.market_id AND c.brand_id = mb.brand_id
         WHERE mb.market_id = :m AND mb.brand_id = :b AND mb.role <> 'excluded'
    """), {"m": market_id, "b": brand_id}).mappings().first()
    return dict(row) if row else None


def _held_counts(conn, brand_id: int) -> Dict[str, Any]:
    """How much the key adds for this company, counted from what we hold."""
    row = conn.execute(text("""
        SELECT
          (SELECT COUNT(DISTINCT article_uri) FROM bw_article_categories WHERE brand_id = :b) AS articles,
          (SELECT COUNT(*) FROM bw_vendor_snapshots WHERE brand_id = :b AND snapshot_type = 'profile') AS profile_obs,
          (SELECT MIN(observed_at) FROM bw_vendor_snapshots WHERE brand_id = :b AND snapshot_type = 'profile') AS profile_since
    """), {"b": brand_id}).mappings().first()
    return dict(row) if row else {}


def _when(value: Any) -> str:
    """'4 Nov 2026' from a date, a datetime or an ISO string; '' when there is none."""
    if not value:
        return ""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value[:19])
        except ValueError:
            return value[:10]
    return f"{value.day} {value.strftime('%b %Y')}"


def _plural(n: int, one: str, many: Optional[str] = None) -> str:
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def _round(value: Any) -> str:
    """'series_c' -> 'Series C'; 'pre_seed' -> 'Pre seed'."""
    words = str(value).replace("_", " ").split()
    return " ".join(w.upper() if len(w) == 1 else (w.capitalize() if i == 0 else w) for i, w in enumerate(words))


def _url_text(url: str) -> str:
    return url.split("://", 1)[-1].removeprefix("www.").rstrip("/")


def build_market_vendor_page(conn, market: Dict[str, Any], brand_id: int, *, days: int = 30,
                             link_params: Optional[Dict[str, Any]] = None,
                             feed_params: Optional[Dict[str, Any]] = None) -> bytes:
    """The company page. Raises LookupError for a company this market does not track."""
    from app.services import market_analysis as man
    from app.services import market_chart as mch
    from app.services import market_horizon as mh
    from app.services import market_subscription as msub

    mid = int(market["id"])
    v = _vendor(conn, mid, int(brand_id))
    if v is None:
        raise LookupError(f"no vendor {brand_id} in market {mid}")
    name = v["display_name"]
    link_params = dict(link_params or {})
    front = "?" + _relink(link_params, days=days, view="v2")
    map_href = "?" + _relink(link_params, days=days, view="report") + "#mm-horizon"
    pricing = msub.subscribe_href(mid)

    logos = _safe(conn, "logos", _v2_logos, conn, mid) or {}
    stored = _safe(conn, "maturity map", mh.latest, conn, mid, n=1) or []
    horizon = stored[0] if stored else {}
    rated = next((r for r in horizon.get("rated") or [] if r.get("brand_id") == v["brand_id"]), None)
    tiers = horizon.get("tiers") or {}
    bands = horizon.get("bands") or {}
    seg_label = {s.get("key"): s.get("label") for s in horizon.get("segments") or []}

    chart_row = None
    for variant in (None, "incumbents"):
        chart = _safe(conn, "top 40", mch.chart, conn, mid, **({"variant": variant} if variant else {})) or {}
        chart_row = next((r for r in chart.get("rows") or [] if r.get("brand_id") == v["brand_id"]), None)
        if chart_row:
            chart_row = dict(chart_row, _incumbents=bool(variant), _week=chart.get("week_start"))
            break

    all_devs = _safe(conn, "developments", _developments, conn, market) or []
    devs = [d for d in all_devs if any(x.get("brand_id") == v["brand_id"] for x in d.get("vendors") or [])]
    devs.sort(key=lambda d: str(d.get("date") or ""), reverse=True)
    roles = _safe(conn, "open roles", man.open_listings, conn, mid, v["brand_id"]) or []
    held = _safe(conn, "counts", _held_counts, conn, v["brand_id"]) or {}

    # ---- the top bar, as on the front page's own pages
    jump = "".join(f'<a href="?{_relink(link_params, days=days, view="v2", section=k)}">{esc(s["heading"])}</a>'
                   for k, s in V2_SECTIONS.items() if k != "analysis")
    pages = (f'<a href="{front}">Front page</a>'
             f'<a href="?{_relink(link_params, days=days, view="report")}">Analyst View</a>'
             f'<a href="?{_relink(link_params, days=days, view="news")}">News river</a>'
             + _feed_links(days, feed_params) + _pricing_link(market) + _book_link(market))
    body: List[str] = [
        f"{_FONT_LINK_V2}<style>{EXTRA_CSS}{NEWS_CSS}{DARK_CSS}{V2_CSS}{_v2_theme_css(market)}{_CSS}</style>",
        '<div class="mm-news mm-v2">',
        '<div class="n-top">' + _brand_line()
        + '<nav class="n-jump" aria-label="Sections">' + jump + '</nav>'
        f'<nav class="n-pages" aria-label="Pages">{pages}{_theme_toggle()}</nav>'
        f'<span class="n-market">{esc(market["name"])}</span></div>']

    # ---- masthead
    logo = logos.get(name)
    segment = seg_label.get((rated or {}).get("segment") or v.get("segment")) or ""
    kicker = " · ".join(x for x in (esc(market["name"]), "Company profile", esc(segment)) if x)
    desc = (v.get("description") or "").strip()
    body.append(
        '<header class="v2-mast vp-head"><div class="vp-mast">'
        + '<div>' + (f'<img class="vp-logo" src="{esc(logo)}" alt="">' if logo else "")
        + f'<div class="n-kicker">{kicker}</div><h1>{esc(name)}</h1>'
        + (f'<p class="n-sub">{esc(desc)}</p>' if desc else "")
        + '</div></div></header>')

    main: List[str] = []
    side: List[str] = []

    # ---- where they stand: the maturity map and the Top 40
    stand: List[str] = []
    if rated:
        tier = (tiers.get(rated.get("tier")) or {}).get("label") or ""
        band = (bands.get(rated.get("band")) or {}).get("label") or ""
        stand.append(f'<div class="vp-big">{esc(tier)}{" · " + esc(band) if band else ""}</div>')
        bits = []
        if rated.get("tier") in tiers:
            bits.append(f'{esc(tier)}: {esc(str((tiers[rated["tier"]].get("means") or "")).split(":")[0])}')
        if band:
            bits.append(f'{esc(band)}: {esc(bands[rated["band"]].get("means") or "")}')
        if rated.get("innovating"):
            bits.append("Marked as innovating: launches and research above the market's usual level")
        stand.append('<p class="vp-note">' + ". ".join(bits) + f'. <a href="{map_href}">See the map</a>.</p>')
    elif v.get("role") == "incumbent" or v.get("status") == "incumbent":
        stand.append('<p>A large incumbent, followed for news but not rated on the map, '
                     'because its size does not compare with the specialists\'.</p>')
    else:
        stand.append('<p>Not rated on the Market Maturity Map yet.</p>')
    if chart_row:
        which = "Top 40 with large incumbents" if chart_row["_incumbents"] else "Top 40 Movers"
        moved = ""
        lw = chart_row.get("last_week")
        if lw and chart_row.get("rank"):
            diff = int(lw) - int(chart_row["rank"])
            moved = (f", up {diff} from last week" if diff > 0 else
                     f", down {-diff} from last week" if diff < 0 else ", the same as last week")
        elif chart_row.get("rank"):
            moved = ", new this week"
        weeks = int(chart_row.get("weeks_on") or 0)
        stand.append(f'<p><strong>No. {int(chart_row["rank"])}</strong> in this week\'s {which}{moved}. '
                     f'Highest place {int(chart_row.get("peak") or chart_row["rank"])}, '
                     f'{_plural(weeks, "week")} on the chart. <a href="{front}#v2-chart">See the chart</a>.</p>')
    elif rated:
        stand.append(f'<p>Not in this week\'s Top 40. <a href="{front}#v2-chart">See the chart</a>.</p>')
    main.append('<section class="v2-card"><h2>Where they stand</h2>' + "".join(stand) + "</section>")

    # ---- latest developments
    shown = devs[:SHOWN_DEVELOPMENTS]
    if shown:
        more = len(devs) - len(shown)
        note = (f'<p class="vp-note">The {len(shown)} latest of {len(devs)} in the last {_DEV_DAYS} days. '
                f'Subscribers see all of them, with sources.</p>' if more > 0 else
                f'<p class="vp-note">Everything we recorded in the last {_DEV_DAYS} days.</p>')
        main.append('<section class="v2-card"><h2>Latest developments</h2>'
                    + _v2_stories(shown, {}, logos) + note + "</section>")
    else:
        main.append('<section class="v2-card"><h2>Latest developments</h2>'
                    f'<p>Nothing met our evidence bar in the last {_DEV_DAYS} days.</p></section>')

    # ---- facts
    facts: List[str] = []
    if v.get("website"):
        url = v["website"] if "://" in v["website"] else "https://" + v["website"]
        facts.append(f'<dt>Website</dt><dd><a href="{esc(url)}" rel="noopener">{esc(_url_text(url))}</a></dd>')
    if v.get("hq_country"):
        facts.append(f'<dt>Headquarters</dt><dd>{esc(v["hq_country"])}</dd>')
    if v.get("founded_year"):
        facts.append(f'<dt>Founded</dt><dd>{int(v["founded_year"])}</dd>')
    if v.get("employee_count"):
        hc = f'about {int(v["employee_count"]):,}'
        pct = (((rated or {}).get("inputs") or {}).get("headcount_pct") or {}).get("value")
        if pct is not None:
            hc += f', {float(pct):+.1f}% in the last {int(horizon.get("days") or 90)} days'
        facts.append(f'<dt>Staff</dt><dd>{hc}</dd>')
    if roles:
        facts.append(f'<dt>Open roles</dt><dd>{len(roles):,}</dd>')
    if v.get("funding_total_musd"):
        facts.append(f'<dt>Funding disclosed</dt><dd>${float(v["funding_total_musd"]):,.0f} million</dd>')
    funded = (rated or {}).get("funded") or {}
    if funded.get("date"):
        rnd = funded.get("round") or v.get("last_funding_type") or "Funding"
        facts.append(f'<dt>Last funding</dt><dd>{esc(_round(rnd))}, '
                     f'{esc(_when(funded["date"]))}</dd>')
    elif v.get("last_funding_type"):
        facts.append(f'<dt>Last funding</dt><dd>{esc(_round(v["last_funding_type"]))}</dd>')
    if v.get("status") == "acquired" or v.get("operating_status") == "acquired":
        facts.append('<dt>Status</dt><dd>Acquired' + (f' by {esc(v["acquired_by"])}' if v.get("acquired_by") else "")
                     + '</dd>')
    if facts:
        side.append('<section class="v2-card"><h2>Company</h2><dl class="vp-facts">' + "".join(facts)
                    + '</dl><p class="vp-note">From the company\'s pages, LinkedIn and Crunchbase.</p></section>')

    # ---- what the feed adds, in the subscribe page's terms, with this company's own counts
    # (user, 6 Nov 2026: match /markets/<id>/subscribe, not an inventory of fields)
    held_items: List[str] = []
    if rated:
        held_items.append(f'How {esc(name)} compares with the market on headcount, hiring, funding and press '
                          'coverage, with its rank and the market median.')
    if devs:
        held_items.append(f'A dated record of {esc(name)}’s launches, funding rounds and partnerships, '
                          'with the source of each.')
    if roles:
        held_items.append(f'Which roles {esc(name)} is hiring for, and where '
                          f'({_plural(len(roles), "open role")} now).')
    if int(held.get("profile_obs") or 0) > 1:
        held_items.append(f'Its headcount and follower history, with the source and date of every figure '
                          f'({_plural(int(held["profile_obs"]), "reading")} since {esc(_when(held.get("profile_since")))}).')
    if int(held.get("articles") or 0):
        held_items.append(f'Every article and post we collected about {esc(name)}, searchable, with its source and '
                          f'date ({int(held["articles"]):,} so far).')
    if held_items:
        side.append(
            '<section class="v2-card vp-key"><h2>Track ' + esc(name) + ' in the intelligence feed</h2>'
            '<p>This page stays free to read. The feed is the data underneath it, checked by our analysts every '
            'week, with the source on every finding. It goes straight into Claude, ChatGPT, Copilot or your own '
            'agents. On ' + esc(name) + ' it includes:</p>'
            '<ul>' + "".join(f"<li>{x}</li>" for x in held_items) + '</ul>'
            f'<p class="vp-ask">Then ask your assistant: “How does {esc(name)} compare with its closest competitors?”</p>'
            f'<a class="vp-btn" href="{esc(pricing)}">See plans and pricing</a></section>')

    from urllib.parse import quote
    links = [f'<a href="{CF_SITE}/vendors" rel="noopener">The Cyberfuturists vendor directory</a>']
    cf_market = _cf_network_market(mid)
    if cf_market:
        links.append(f'<a href="{CF_SITE}/investors?market={quote(cf_market)}#network" rel="noopener">'
                     'Who invests in this market</a>')
    side.append('<section class="v2-card"><h2>Elsewhere</h2><p>' + " · ".join(links) + '</p></section>')

    grid = ('<main class="v2-grid"><div class="v2-main vp-main">' + "".join(main) + '</div>'
            '<aside class="v2-side">' + "".join(side) + '</aside></main>')
    generated = datetime.now(timezone.utc)
    from app.services.market_report_html import cf_design
    market_cf = cf_design(market)
    if market_cf is not None:
        ctx = market_cf.lite_ctx(market, days=days, link_params=link_params, feed_params=feed_params)
        content = grid
        return market_cf.legacy_page(
            ctx, content, title=name, eyebrow=" · ".join(x for x in (market["name"], "Company profile", segment) if x),
            sub=desc[:400], corner="Generated " + generated.strftime("%-d %B %Y, %H:%M UTC"),
            doc_title=f'{name} — {market["name"]}', extra_css=_CSS).encode("utf-8")
    body.append(grid)
    body.append('<div class="n-foot">' + _brand_line()
                + f'<span>{esc(market["name"])} · {esc(name)} · generated '
                f'{generated.strftime("%d %B %Y, %H:%M UTC")}</span></div>')
    body.append(_contact_panel(mid, market["name"], trial=False, public=bool(market.get("is_public"))))
    body.append("</div>")
    return v2_document(f'{name} — {market["name"]}', "".join(body)).encode("utf-8")
