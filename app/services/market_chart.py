"""The weekly vendor chart: a Top 40 of the market, ranked by momentum.

Each week runs Monday to Sunday, Berlin time. A vendor's place is its
momentum on the Market Maturity Map run that closed the week: the map's
composite of headcount change, open roles, launches and partnerships, earned
mentions, Crunchbase growth and the vendor's own posts over 90 days, each a
percentile among the rated vendors, with weights printed on the map. Ties
break on scale, then name.

The map stores a run a day, so a closed week has a frozen reading already.
The chart still copies its 40 places into ``bw_market_vendor_chart`` when
the week closes: the map's weights and inputs are configuration and will
change, and "weeks at #1" must not change with them. Movement, peak, weeks on
the chart and weeks at #1 are derived from the stored rows when read.
"""

import json
import logging
from datetime import date, datetime, time, timedelta
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.services.market_publish import unranked_ids

logger = logging.getLogger(__name__)

CHART_SIZE = 40
# The first run fills this many weeks back, as far as stored map runs go.
# Market 2's runs start on 27 Aug 2026.
BACKFILL_WEEKS = 8

_TZ = ZoneInfo("Europe/Berlin")

# The Top 40s a market can freeze each week. "default" ranks the map's
# default view, the start-ups; "incumbents" ranks the map's with_incumbents
# view, for a market that tracks large incumbents (map_place_incumbents).
VARIANTS = ("default", "incumbents")


def _rated_of(result: Dict[str, Any], variant: str) -> List[Dict[str, Any]]:
    """The rated vendors of one stored map run for this variant; empty when
    the run has no such view (runs before 22 Oct 2026 have no incumbents)."""
    result = result or {}
    if variant == "incumbents":
        return (result.get("with_incumbents") or {}).get("rated") or []
    return result.get("rated") or []


DEFAULT_TITLE = "Top {n} Movers"


def title(market: Dict[str, Any], n: int) -> str:
    """The card's name: ``config.chart.title`` with ``{n}`` for the number
    of places, or the default."""
    cfg = market.get("config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            cfg = {}
    tmpl = ((cfg.get("chart") or {}).get("title") or DEFAULT_TITLE)
    return tmpl.replace("{n}", str(n))


def _ordinal(n: int) -> str:
    if 10 <= n % 100 <= 20:
        return f"{n}th"
    return f"{n}" + {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")


def last_frozen_week(today: Optional[date] = None) -> date:
    """The Monday of the newest week that has closed."""
    today = today or datetime.now(_TZ).date()
    ready = today - timedelta(days=7)
    return ready - timedelta(days=ready.weekday())


def week_frozen(conn, market_id: int, week_start: date) -> bool:
    """Whether ``refresh`` has stored the chart for ``week_start``."""
    return bool(conn.execute(text("""
        SELECT 1 FROM bw_market_vendor_chart
        WHERE market_id = :m AND week_start = :w LIMIT 1
    """), {"m": market_id, "w": week_start}).scalar())


def _week_bounds(week_start: date):
    start = datetime.combine(week_start, time.min, _TZ)
    return start, start + timedelta(days=7)


def rank_rated(rated: List[Dict[str, Any]], skip: set = frozenset(),
               size: int = CHART_SIZE) -> List[Dict[str, Any]]:
    """The map's rated vendors in chart order."""
    rows = [r for r in rated
            if r.get("brand_id") is not None and r.get("momentum") is not None
            and int(r["brand_id"]) not in skip]
    rows.sort(key=lambda r: (-float(r["momentum"]), -float(r.get("scale") or 0),
                             str(r.get("vendor") or "").lower()))
    return [{"brand_id": int(r["brand_id"]), "vendor": r.get("vendor"),
             "rank": i + 1, "momentum": float(r["momentum"]),
             "scale": r.get("scale"), "band": r.get("band")}
            for i, r in enumerate(rows[:size])]


def compute_week(conn, market_id: int, week_start: date,
                 size: int = CHART_SIZE, variant: str = "default") -> List[Dict[str, Any]]:
    """Rank the vendors on the newest map run inside the week. Empty when
    the map stored no run that week."""
    start, end = _week_bounds(week_start)
    row = conn.execute(text("""
        SELECT id, result FROM bw_market_horizon
        WHERE market_id = :m AND computed_at >= :start AND computed_at < :end
        ORDER BY computed_at DESC LIMIT 1
    """), {"m": market_id, "start": start, "end": end}).mappings().first()
    if row is None:
        return []
    # A frozen map run still lists a vendor removed from the market since, so
    # skip excluded vendors here as well as acquired and adjacent ones.
    excluded = {int(b) for (b,) in conn.execute(text("""
        SELECT brand_id FROM bw_market_brands
        WHERE market_id = :m AND role = 'excluded'
    """), {"m": market_id}).fetchall()}
    rows = rank_rated(_rated_of(row["result"], variant),
                      skip=set(unranked_ids(conn, market_id)) | excluded, size=size)
    return [dict(r, horizon_id=row["id"]) for r in rows]


def store_week(conn, market_id: int, week_start: date,
               rows: List[Dict[str, Any]], variant: str = "default") -> int:
    conn.execute(text("""
        DELETE FROM bw_market_vendor_chart
        WHERE market_id = :m AND week_start = :w AND variant = :v
    """), {"m": market_id, "w": week_start, "v": variant})
    for r in rows:
        conn.execute(text("""
            INSERT INTO bw_market_vendor_chart
                (market_id, week_start, brand_id, rank, momentum, scale, band,
                 horizon_id, variant)
            VALUES (:m, :w, :b, :rank, :momentum, :scale, :band, :h, :v)
        """), {"m": market_id, "w": week_start, "b": r["brand_id"], "v": variant,
               "rank": r["rank"], "momentum": r["momentum"],
               "scale": r.get("scale"), "band": r.get("band"),
               "h": r.get("horizon_id")})
    conn.commit()
    return len(rows)


def latest_week(conn, market_id: int, variant: str = "default") -> Optional[date]:
    return conn.execute(text(
        "SELECT MAX(week_start) FROM bw_market_vendor_chart"
        " WHERE market_id = :m AND variant = :v"
    ), {"m": market_id, "v": variant}).scalar()


def refresh(conn, market_id: int, today: Optional[date] = None) -> List[date]:
    """Freeze every ready week newer than the newest stored one, for each
    variant. A variant with nothing in a week's map run stores nothing, so
    the incumbents chart starts with the first week the map carries it."""
    target = last_frozen_week(today)
    done = []
    for variant in VARIANTS:
        last = latest_week(conn, market_id, variant)
        week = (last + timedelta(days=7) if last
                else target - timedelta(days=7 * (BACKFILL_WEEKS - 1)))
        while week <= target:
            rows = compute_week(conn, market_id, week, variant=variant)
            if rows:  # a week with no map run stays off the chart
                store_week(conn, market_id, week, rows, variant=variant)
                if variant == "default":
                    done.append(week)
            week += timedelta(days=7)
    return done


def derive(history: Dict[date, Dict[int, int]]) -> List[Dict[str, Any]]:
    """The newest week's places, with movement and runs worked out.

    ``history`` maps each stored week to ``{brand_id: rank}``.
    """
    weeks = sorted(history)
    if not weeks:
        return []
    current, previous = weeks[-1], (weeks[-2] if len(weeks) > 1 else None)
    out = []
    for brand_id, rank in sorted(history[current].items(), key=lambda kv: kv[1]):
        ranks = [history[w][brand_id] for w in weeks if brand_id in history[w]]
        last = history[previous].get(brand_id) if previous else None
        if last is not None:
            move = last - rank
            status = "up" if move > 0 else "down" if move < 0 else "same"
        else:
            move = None
            # On the first stored week every vendor is new; after that a
            # vendor seen before but absent last week has come back.
            status = "reentry" if len(ranks) > 1 else "new"
        out.append({
            "brand_id": brand_id, "rank": rank, "last_week": last,
            "move": move, "status": status, "peak": min(ranks),
            "weeks_on": len(ranks),
            "weeks_at_1": sum(1 for r in ranks if r == 1),
        })
    return out


# What a row says moved the vendor, in reader's words. Own posts and the
# Crunchbase score are left out: a vendor posting more is not news, and the
# Crunchbase score is a second-hand reading.
_DRIVERS = ("launches", "headcount_pct", "jobs_open", "mentions")
# Only an input in the top quarter of the rated vendors counts as a driver.
_DRIVER_PERCENTILE = 75.0
_STAGES = {"executors": "Executing", "innovators": "Scaling",
           "established": "Building", "emerging": "Emerging"}
_BANDS = {"accelerating": "Accelerating", "growing": "Growing",
          "holding": "Holding"}


def _driver_text(key: str, value: float) -> Optional[str]:
    n = round(value)
    if key == "launches" and n > 0:
        return f"{n} launch{'es' if n != 1 else ''} and partnerships"
    if key == "headcount_pct" and value > 0:
        return f"headcount +{value:.0f}%"
    if key == "jobs_open" and n > 0:
        return f"{n} open role{'s' if n != 1 else ''}"
    if key == "mentions" and n > 0:
        return f"{n} earned mention{'s' if n != 1 else ''}"
    return None


def describe(rated: Dict[str, Any], week_end: date,
             days: int = 90) -> Dict[str, Any]:
    """The map's reading of one vendor, as the card's metadata line: its
    stage and band, the two inputs that most lifted its momentum, and a
    funding round inside the momentum window."""
    inputs = rated.get("inputs") or {}
    ranked = sorted(
        ((k, inputs[k]) for k in _DRIVERS
         if isinstance(inputs.get(k), dict)
         and float(inputs[k].get("percentile") or 0) >= _DRIVER_PERCENTILE),
        key=lambda kv: -float(kv[1].get("percentile") or 0))
    drivers = [t for t in (_driver_text(k, float(v.get("value") or 0))
                           for k, v in ranked) if t][:2]
    # A large incumbent placed on the incumbents map carries segment
    # 'incumbent'. Its row must say so, and its Crunchbase "last round" is
    # noise for a listed company (Palo Alto Networks read "raised Series C,
    # Oct 2026" on 22 Oct 2026), so no funding line for it.
    incumbent = rated.get("segment") == "incumbent"
    funded = None
    f = {} if incumbent else (rated.get("funded") or {})
    try:
        when = date.fromisoformat(str(f.get("date"))[:10]) if f.get("date") else None
    except ValueError:
        when = None
    if when and f.get("round") and week_end - timedelta(days=days) <= when <= week_end:
        funded = f"{f['round']}, {when.strftime('%b %Y')}"
    return {"stage": _STAGES.get(rated.get("tier") or ""),
            "band_label": _BANDS.get(rated.get("band") or ""),
            "drivers": drivers, "funded": funded, "incumbent": incumbent}


# How many weeks of momentum each row's line shows.
TREND_WEEKS = 12


def _trends(conn, market_id: int, weeks: List[date],
            variant: str = "default") -> Dict[int, List[Optional[float]]]:
    """Each vendor's momentum at the close of each chart week, oldest first,
    None where the map did not rate it. Read from the map run each week was
    taken from, which rates every vendor, so a line runs on through weeks
    the vendor spent outside the 40."""
    if not weeks:
        return {}
    runs = conn.execute(text("""
        SELECT week_start, MIN(horizon_id) AS horizon_id
        FROM bw_market_vendor_chart
        WHERE market_id = :m AND week_start = ANY(:w) AND horizon_id IS NOT NULL
          AND variant = :v
        GROUP BY 1
    """), {"m": market_id, "w": weeks, "v": variant}).fetchall()
    run_week = {h: w for w, h in runs}
    if not run_week:
        return {}
    points: Dict[int, Dict[date, float]] = {}
    path = "h.result->'with_incumbents'->'rated'" if variant == "incumbents" else "h.result->'rated'"
    for h, brand_id, momentum in conn.execute(text(f"""
        SELECT h.id, (v->>'brand_id')::int, (v->>'momentum')::float
        FROM bw_market_horizon h,
             jsonb_array_elements(COALESCE({path}, '[]'::jsonb)) v
        WHERE h.id = ANY(:ids) AND v ? 'brand_id' AND v->>'brand_id' IS NOT NULL
    """), {"ids": list(run_week)}).fetchall():
        if momentum is not None:
            points.setdefault(brand_id, {})[run_week[h]] = momentum
    return {b: [p.get(w) for w in weeks] for b, p in points.items()}


def _incumbent_trends(conn, market_id: int,
                      history: Dict[date, Dict[int, int]]) -> Dict[int, List[Optional[float]]]:
    """The momentum lines for the incumbents chart. A start-up scores the
    same with or without incumbents, so its line runs over the start-up
    chart's weeks, read from the same map runs. An incumbent's line starts
    with the first week the incumbents chart was stored, from that chart's
    own rows."""
    default_weeks = [w for (w,) in conn.execute(text("""
        SELECT DISTINCT week_start FROM bw_market_vendor_chart
        WHERE market_id = :m AND variant = 'default'
    """), {"m": market_id}).fetchall()]
    weeks = sorted(set(default_weeks) | set(history))[-TREND_WEEKS:]
    base = _trends(conn, market_id, [w for w in weeks if w in set(default_weeks)], "default")
    base_weeks = [w for w in weeks if w in set(default_weeks)]
    points: Dict[int, Dict[date, float]] = {
        b: {w: v for w, v in zip(base_weeks, line) if v is not None}
        for b, line in base.items()}
    for w, b, momentum in conn.execute(text("""
        SELECT week_start, brand_id, momentum FROM bw_market_vendor_chart
        WHERE market_id = :m AND variant = 'incumbents' AND week_start = ANY(:w)
    """), {"m": market_id, "w": weeks}).fetchall():
        points.setdefault(b, {}).setdefault(w, float(momentum))
    return {b: [p.get(w) for w in weeks] for b, p in points.items()}


def chart(conn, market_id: int, variant: str = "default") -> Dict[str, Any]:
    """The newest stored week, ready for the front page card."""
    rows = conn.execute(text("""
        SELECT c.week_start, c.brand_id, c.rank, c.momentum, c.band,
               c.horizon_id, b.display_name AS vendor
        FROM bw_market_vendor_chart c
        JOIN bw_brands b ON b.id = c.brand_id
        WHERE c.market_id = :m AND c.variant = :v
        ORDER BY c.week_start, c.rank
    """), {"m": market_id, "v": variant}).mappings().all()
    if not rows:
        return {"week_start": None, "rows": []}
    history: Dict[date, Dict[int, int]] = {}
    info: Dict[int, Dict[str, Any]] = {}
    for r in rows:
        history.setdefault(r["week_start"], {})[r["brand_id"]] = r["rank"]
        info[r["brand_id"]] = r  # ends on the newest week's row
    week = max(history)
    # The map run the newest week was taken from, for the metadata line.
    horizon_ids = {info[b]["horizon_id"] for b in history[week]
                   if info[b]["horizon_id"] is not None}
    # Each row reads the map run it was taken from. A run older than the
    # incumbents view has only the start-up map, whose scores are the same
    # as the incumbents view's (incumbents never join the ruler), so a
    # start-up row on the incumbents chart reads it.
    by_run: Dict[int, Dict[int, Dict[str, Any]]] = {}
    if horizon_ids:
        for (h, result) in conn.execute(text(
                "SELECT id, result FROM bw_market_horizon WHERE id = ANY(:ids)"),
                {"ids": list(horizon_ids)}).fetchall():
            by_run[h] = {int(v["brand_id"]): v
                         for v in (_rated_of(result, variant) or _rated_of(result, "default"))
                         if v.get("brand_id") is not None}
    trends = (_incumbent_trends(conn, market_id, history)
              if variant == "incumbents"
              else _trends(conn, market_id, sorted(history)[-TREND_WEEKS:], variant))
    out = []
    for d in derive(history):
        r = info[d["brand_id"]]
        rated_row = (by_run.get(r["horizon_id"]) or {}).get(d["brand_id"]) or {}
        meta = describe(rated_row, week + timedelta(days=6))
        meta["trend"] = trends.get(d["brand_id"]) or []
        out.append(dict(d, **meta, vendor=r["vendor"], momentum=r["momentum"],
                        band=r["band"]))
    # weeks_stored lets the card leave out moves on a chart's first week,
    # where every row would otherwise read "New".
    return {"week_start": week, "rows": out, "weeks_stored": len(history)}


# ---------------------------------------------------------------------------
# Helpers for the weekly LinkedIn post (market_weekly_post)
# ---------------------------------------------------------------------------

# A move smaller than this is not called out by name: one or two places is
# the chart breathing, not news.
POST_MIN_MOVE = 3


def _config(market: Dict[str, Any]) -> Dict[str, Any]:
    cfg = market.get("config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            cfg = {}
    return cfg.get("chart") or {}


def post_enabled(market: Dict[str, Any]) -> bool:
    return bool(_config(market).get("linkedin_post"))


_WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def post_weekday(market: Dict[str, Any]) -> Optional[int]:
    """The day the weekly post is mailed (0 = Monday), from
    ``config.chart.post_weekday``: a day name such as "wednesday", or 0-6.
    None when unset: the post goes out as soon as the week's chart is
    frozen, which is the Monday after the week closes."""
    value = _config(market).get("post_weekday")
    if isinstance(value, str) and value.strip().lower() in _WEEKDAYS:
        return _WEEKDAYS.index(value.strip().lower())
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 6:
        return value
    return None


def _names(items: List[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def _span(week: date) -> str:
    """"5 to 11 October": no dash, which reads as machine-written in a post."""
    end = week + timedelta(days=6)
    if week.month == end.month:
        return f"{week.day} to {end.day} {end.strftime('%B')}"
    return f"{week.day} {week.strftime('%B')} to {end.day} {end.strftime('%B')}"
