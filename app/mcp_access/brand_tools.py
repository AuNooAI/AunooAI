"""Brand Watcher and Market Monitor over MCP.

The catalogue in ``tools.py`` grew out of the topic tools, so a connected
model could read articles and social posts but not the brand and market
views the site itself shows: category counts, perception, who is talking
and what each audience thinks, alerts, market vendors, the Maturity Map,
top voices, briefings. These handlers expose those views by calling the
same route functions and services the UI calls, so a number here is the
number on screen.

Every route parameter is passed explicitly: FastAPI ``Query(...)`` defaults
are descriptor objects when a route function is called directly, not values.
Results go through ``_plain`` so rows, dates and Decimals serialise.
"""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any, Optional

from sqlalchemy import text

from . import grants as _grants
from .errors import ToolError


def _plain(obj: Any) -> Any:
    """JSON-safe copy: pydantic response models, SQLAlchemy rows, dates, Decimals."""
    def enc(o: Any) -> Any:
        if hasattr(o, "model_dump"):
            return o.model_dump()
        if hasattr(o, "_mapping"):
            return dict(o._mapping)
        if hasattr(o, "dict") and callable(o.dict) and not isinstance(o, dict):
            return o.dict()
        return str(o)
    return json.loads(json.dumps(obj, default=enc, ensure_ascii=False))


def _module_on(module_id: str) -> None:
    from app.core.modules import is_module_enabled
    if not is_module_enabled(module_id):
        raise ToolError(f"{module_id} is not enabled on this site")


def _conn():
    from app.database import get_database_instance
    return get_database_instance()._temp_get_connection()


def _brand_row(conn, brand: Optional[str], brand_id: Optional[int]) -> tuple[int, str]:
    """(id, display_name) from a name or an id; the primary brand when neither is given."""
    if brand_id is not None:
        row = conn.execute(text("SELECT id, display_name FROM bw_brands WHERE id = :b"),
                           {"b": int(brand_id)}).fetchone()
    elif brand:
        name = brand.strip()
        for prefix in ("Brand Monitoring ", "Market Monitoring "):
            if name.startswith(prefix):
                name = name[len(prefix):]
        row = conn.execute(text("""
            SELECT id, display_name FROM bw_brands
             WHERE LOWER(display_name) = LOWER(:n) OR LOWER(name) = LOWER(:n)
             ORDER BY enabled DESC, is_primary DESC LIMIT 1"""), {"n": name}).fetchone()
    else:
        g = _grants.current.get()
        if g.restricted and g.own_brand_ids:
            # An MKIntelUser's "the brand" is its own vendor, not the site's primary.
            row = conn.execute(text("SELECT id, display_name FROM bw_brands WHERE id = :b"),
                               {"b": min(g.own_brand_ids)}).fetchone()
        else:
            row = conn.execute(text("""
                SELECT id, display_name FROM bw_brands WHERE enabled = true
                 ORDER BY is_primary DESC, display_name LIMIT 1""")).fetchone()
    if not row:
        raise ToolError("brand not found; call list_brands for the names this site tracks")
    _grants.require_brand(int(row[0]))
    return int(row[0]), row[1]


def _market_id(conn, market: Optional[str], market_id: Optional[int]) -> int:
    if market_id is not None:
        row = conn.execute(text("SELECT id FROM bw_markets WHERE id = :m"), {"m": int(market_id)}).fetchone()
    elif market:
        row = conn.execute(text("""
            SELECT id FROM bw_markets WHERE LOWER(name) = LOWER(:n) OR slug = LOWER(:n)
             ORDER BY enabled DESC LIMIT 1"""), {"n": market.strip()}).fetchone()
    else:
        g = _grants.current.get()
        if g.restricted and g.market_ids:
            row = (min(g.market_ids),)
        else:
            row = conn.execute(text("SELECT id FROM bw_markets WHERE enabled = true ORDER BY id LIMIT 1")).fetchone()
    if not row:
        raise ToolError("market not found; call list_markets for the names this site tracks")
    _grants.require_market(int(row[0]))
    return int(row[0])


# ---------------------------------------------------------------------------
# Brand Watcher
# ---------------------------------------------------------------------------

async def list_brands(ctx=None) -> dict[str, Any]:
    _module_on("brand_watcher")

    def _work():
        conn = _conn()
        try:
            rows = conn.execute(text("""
                SELECT b.id, b.name, b.display_name, b.description, b.is_primary, b.enabled,
                       b.brand_keywords, b.product_keywords,
                       COALESCE((SELECT string_agg(m.name, ', ' ORDER BY m.name)
                                   FROM bw_market_brands mb JOIN bw_markets m ON m.id = mb.market_id
                                  WHERE mb.brand_id = b.id AND mb.role <> 'excluded'), '') AS markets
                  FROM bw_brands b
                 ORDER BY b.is_primary DESC, b.enabled DESC, b.display_name
            """)).mappings().all()
            g = _grants.current.get()
            rows = [r for r in rows if g.allows_brand(int(r["id"]))]
            brands = _grants.own_brand_first([_plain(dict(r)) for r in rows], "id")
            return {"brands": brands,
                    "note": "Pass display_name as `brand` to the other brand tools. "
                            + ("The primary brand is this account's own; the rest are its competitors."
                               if g.restricted and g.own_brand_ids else
                               "The primary brand is the site's own; the rest are competitors.")}
        finally:
            conn.close()

    return await asyncio.to_thread(_work)


async def get_brand_stats(ctx=None, brand: str | None = None, brand_id: int | None = None,
                          days_back: int = 90) -> dict[str, Any]:
    _module_on("brand_watcher")
    from app.routes.brand_watcher_routes import get_stats, get_category_distribution
    conn = _conn()
    try:
        bid, name = _brand_row(conn, brand, brand_id)
    finally:
        conn.close()
    days = max(0, min(int(days_back), 730))
    stats = await get_stats(brand_id=bid, brand_ids=None, topics=None, days_back=days, session=None)
    cats = await get_category_distribution(brand_id=bid, brand_ids=None, topics=None,
                                           days_back=days, session=None)
    out = {"brand": name, "brand_id": bid, "days_back": days,
           "stats": _plain(stats), "categories": _plain(cats)}
    owned = (out["stats"] or {}).get("owned_articles") or 0
    out["note"] = ("Counts here are earned coverage only: social posts and the brand's own "
                   "blog, press page and LinkedIn are excluded, because a brand writing about "
                   "itself is not coverage. get_brand_articles is deliberately wider and keeps "
                   "owned rows (flagged is_owned), so it can return articles while these counts "
                   "are zero. owned_articles says how many were left out.")
    if owned and not (out["stats"] or {}).get("total_articles"):
        out["note"] += (f" Here that is the whole picture: no earned coverage in {days} days, "
                        f"against {owned} of the brand's own items.")
    return out


async def get_brand_articles(ctx=None, brand: str | None = None, brand_id: int | None = None,
                             categories: str | None = None, days_back: int = 30,
                             sort_by: str = "date", page: int = 1, per_page: int = 25) -> dict[str, Any]:
    _module_on("brand_watcher")
    from app.routes.brand_watcher_routes import get_articles
    conn = _conn()
    try:
        bid, name = _brand_row(conn, brand, brand_id)
    finally:
        conn.close()
    res = await get_articles(brand_id=bid, brand_ids=None, topics=None, categories=categories,
                             days_back=max(0, min(int(days_back), 730)), sort_by=sort_by,
                             page=max(1, int(page)), per_page=max(1, min(int(per_page), 200)),
                             session=None)
    out = _plain(res)
    out["brand"] = name
    out["brand_id"] = bid
    return out


async def get_brand_perception(ctx=None, days_back: int = 90) -> dict[str, Any]:
    _module_on("brand_watcher")
    from app.routes.brand_watcher_routes import get_perception_dimensions
    res = await get_perception_dimensions(days_back=max(1, min(int(days_back), 730)), session=None)
    out = _plain(res)
    g = _grants.current.get()
    if g.restricted and isinstance(out, dict):
        out["brands"] = _grants.own_brand_first(
            [b for b in out.get("brands") or [] if g.allows_brand(int(b.get("brand_id", -1)))], "brand_id")
    out["note"] = ("Per brand, five perception surfaces: media (news sentiment), social, community "
                   "(Reddit), employee (Glassdoor), investor. score = (positive - negative) / n x 100.")
    return out


async def get_brand_voices(ctx=None, brand: str | None = None, brand_id: int | None = None,
                           days_back: int = 90, with_digest: bool = True,
                           roles: str | None = None, posts_per_role: int = 20) -> dict[str, Any]:
    _module_on("brand_watcher")
    if os.getenv("BW_VOICES_ENABLED", "1").strip().lower() in ("0", "false", "no", "off"):
        raise ToolError("Voices is not enabled on this site")
    from app.services import audience_voices
    from app.routes.brand_watcher_routes import _voices_mention_read
    conn = _conn()
    try:
        bid, name = _brand_row(conn, brand, brand_id)
        days = max(1, min(int(days_back), 730))
        mention_read = _voices_mention_read()
        res = await asyncio.to_thread(
            audience_voices.voices, conn, brand_id=bid, display_name=name,
            days_back=days, mention_read=mention_read, min_relevance=0.4,
            per_role_limit=max(1, min(int(posts_per_role), 60)))
        wanted = [r.strip().lower() for r in (roles or "").split(",") if r.strip()] or list(res["focus"])
        if with_digest:
            res["digests"] = {}
            for role in wanted:
                if any(r["role"] == role for r in res["roles"]):
                    res["digests"][role] = await audience_voices.digest(
                        conn, brand_id=bid, display_name=name, role=role,
                        days_back=days, mention_read=mention_read)
        for r in res["roles"]:
            for p in r["posts"]:
                p["text"] = (p.get("text") or "")[:600]
        res["note"] = ("Roles come from the social evaluation of each post (patient, clinician, "
                       "customer, employee, journalist, brand ...), overridden by the author's "
                       "account profile or post history where one exists. `focus` is the pair "
                       "the Voices tab opens on. Quotes in a digest are copied from the posts. "
                       "To render this as the site's HTML report, run the `voices_report` prompt "
                       "(prompts/get); it carries the layout, the CSS and the rules.")
        return _plain(res)
    finally:
        conn.close()


async def get_brand_alerts(ctx=None, limit: int = 50, unacked_only: bool = False) -> dict[str, Any]:
    _module_on("brand_watcher")
    from app.routes.brand_watcher_routes import list_alert_events
    res = await list_alert_events(limit=max(1, min(int(limit), 200)), unacked_only=bool(unacked_only),
                                  session=None)
    out = _plain(res) if isinstance(res, dict) else {"alerts": _plain(res)}
    g = _grants.current.get()
    if g.restricted:
        for key in ("events", "alerts"):
            if isinstance(out.get(key), list):
                out[key] = [e for e in out[key] if g.allows_brand(int(e.get("brand_id") or -1))]
    return out


# ---------------------------------------------------------------------------
# Market Monitor
# ---------------------------------------------------------------------------

async def list_markets(ctx=None) -> dict[str, Any]:
    _module_on("market_monitor")
    from app.routes.market_monitor_routes import list_markets as _list
    res = _plain(await _list(session=None))
    g = _grants.current.get()
    if g.restricted:
        items = res.get("markets") if isinstance(res, dict) else res
        kept = [m for m in (items or []) if isinstance(m, dict) and g.allows_market(int(m.get("id", -1)))]
        res = {**res, "markets": kept} if isinstance(res, dict) else kept
    return {"markets": res,
            "note": ("Pass `name` as `market` (or `id` as `market_id`) to the other market tools. "
                     "The same name works as `topic` in the tools that take a topic "
                     "(what_changed, get_timeline, get_topic_articles, get_consensus ...).")}


_DIGEST_ROWS = 25


def _vendor_summary(v: dict[str, Any]) -> dict[str, Any]:
    """One vendor in a line: who it is, its standing in the market, its size
    and funding. The full row (web pages we watch, identifiers, the import
    record) is 2.4 KB a vendor, which made the list of 129 ten times the
    response cap; ask for one vendor by name to get it."""
    base = v.get("baseline") or {}
    metrics = base.get("metrics") or {}
    cb = base.get("funding_crunchbase") or {}
    domain = next((i.get("normalized") for i in (v.get("identifiers") or [])
                   if isinstance(i, dict) and i.get("kind") == "domain"), None)
    row = {
        "brand_id": v.get("brand_id"), "vendor": v.get("display_name"),
        "role": v.get("role"), "market_status": v.get("market_status"),
        "acquired_by": v.get("acquired_by"),
        "funding_total_musd": v.get("funding_total_musd"),
        "funding_status": v.get("funding_status"),
        "last_round": cb.get("last_round"),
        "employees": metrics.get("employee_count"),
        "founded": base.get("founded_year"), "hq_country": base.get("hq_country"),
        "segment": (base.get("taxonomy") or {}).get("sub_category"),
        "domain": domain,
        "collecting": v.get("collection_enabled"),
    }
    return {k: val for k, val in row.items() if val not in (None, "", [])}


async def get_market_vendors(ctx=None, market: str | None = None, market_id: int | None = None,
                             role: str | None = None, collecting_only: bool = False,
                             vendor: str | None = None, detail: bool = False) -> dict[str, Any]:
    _module_on("market_monitor")
    from app.routes.market_monitor_routes import list_vendors
    conn = _conn()
    try:
        mid = _market_id(conn, market, market_id)
    finally:
        conn.close()
    if role not in (None, "vendor", "watch", "excluded"):
        raise ToolError("role must be vendor, watch or excluded")
    res = await list_vendors(market_id=mid, role=role, collecting_only=bool(collecting_only), session=None)
    vendors = _plain(res)
    # A client ranking vendors by funding read Torq and Arctic Wolf as missing
    # totals: it read the stale workbook field, and nothing said both are large
    # incumbents that every ranking leaves out. Say both things per vendor.
    conn = _conn()
    try:
        controls = {int(r[0]): (r[1], r[2]) for r in conn.execute(text(
            "SELECT brand_id, status, acquired_by FROM bw_market_vendor_controls"
            " WHERE market_id = :m"), {"m": mid}).fetchall()}
    finally:
        conn.close()
    if role is None and isinstance(vendors, list):
        # "All but excluded" is what the tool says it returns by default. It
        # returned the excluded vendors too: 4 of 129 on the SOC market.
        vendors = [v for v in vendors if v.get("role") != "excluded"]
    for v in vendors if isinstance(vendors, list) else []:
        status, acquired_by = controls.get(int(v.get("brand_id") or 0), ("active", None))
        v["market_status"] = status or "active"
        if acquired_by:
            v["acquired_by"] = acquired_by
        fb = ((v.get("baseline") or {}).get("funding_baseline") or {})
        v["funding_total_musd"] = fb.get("total_musd")
        v["funding_status"] = fb.get("status")
    full = bool(detail)
    if vendor and isinstance(vendors, list):
        key = vendor.strip().lower()
        vendors = [v for v in vendors
                   if key in (str(v.get("display_name") or "").lower(), str(v.get("slug") or "").lower())]
        if not vendors:
            raise ToolError(f"vendor {vendor!r} is not on this market's list; call "
                            "get_market_vendors without `vendor` for the names")
        full = True
    total = len(vendors) if isinstance(vendors, list) else 0
    if not full and isinstance(vendors, list):
        vendors = [_vendor_summary(v) for v in vendors]
    return {
        "market_id": mid,
        "vendor_count": total,
        "vendors": vendors,
        "detail": ("full" if full else
                   "summary; pass `vendor` with a name for that vendor's full record "
                   "(watched pages, identifiers, Crunchbase figures)"),
        "note": ("Funding: use `funding_total_musd` and `funding_status` (copied from "
                 "baseline.funding_baseline, kept up to date by hand). "
                 "baseline.metrics.total_funding_musd is the original workbook import "
                 "and is missing for vendors added or corrected since; do not use it. "
                 "Undisclosed and Bootstrapped are answers, not gaps. "
                 "`market_status`: active vendors are the ones ranked and compared. "
                 "'incumbent' marks a large company (CrowdStrike, Arctic Wolf, Torq) "
                 "that is in the market but left out of every ranking, size and funding "
                 "comparison and the Maturity Map; 'acquired' vendors are no longer "
                 "independent and are left out of vendor counts. The funding analysis "
                 "(get_market_analysis name=funding, `raised`) already applies this."),
    }


async def get_market_analysis(ctx=None, market: str | None = None, market_id: int | None = None,
                              name: str | None = None, days: int | None = None) -> dict[str, Any]:
    _module_on("market_monitor")
    from app.services import market_analysis as man
    from app.routes.market_monitor_routes import _load_market
    conn = _conn()
    try:
        mid = _market_id(conn, market, market_id)
        _load_market(conn, mid)
        names = [name] if name else list(man.ANALYSES)
        bad = [n for n in names if n not in man.ANALYSES]
        if bad:
            raise ToolError(f"unknown analysis {bad[0]!r}; one of {', '.join(man.ANALYSES)}")
        out: dict[str, Any] = {"market_id": mid, "analyses": {}}
        for n in names:
            try:
                out["analyses"][n] = await asyncio.to_thread(man.run, conn, mid, n, days=days)
            except Exception as exc:  # noqa: BLE001 - one failing analysis must not blank the rest
                out["analyses"][n] = {"error": str(exc)}
        # Every count here moves when we add vendors or sources. An assistant
        # comparing October with September read 25 new vendors as the market
        # doubling its output (4 Nov 2026), so the collection record travels
        # with the figures.
        try:
            out["collection_changes"] = await asyncio.to_thread(
                man.collection_changes, conn, mid)
        except Exception as exc:  # noqa: BLE001
            out["collection_changes"] = {"error": str(exc)}
        out = _plain(out)
        if not name:
            # All five analyses in full are 118 KB, and the answer used to be
            # cut a quarter of the way in. Asked for together they are a
            # digest: each per-vendor list keeps its first rows (they are
            # ranked) and says how many it left out. One analysis by name
            # comes back whole.
            short: dict[str, dict[str, int]] = {}
            for aname, body in (out.get("analyses") or {}).items():
                if not isinstance(body, dict):
                    continue
                for key, rows in list(body.items()):
                    if isinstance(rows, list) and len(rows) > _DIGEST_ROWS:
                        short[f"{aname}.{key}"] = {"returned": _DIGEST_ROWS, "total": len(rows)}
                        body[key] = rows[:_DIGEST_ROWS]
            if short:
                out["shortened"] = short
                out["note"] = ("All analyses together: lists in `shortened` show their first "
                               f"{_DIGEST_ROWS} rows. Pass `name` for one analysis in full.")
        return out
    finally:
        conn.close()


async def get_market_top_voices(ctx=None, market: str | None = None, market_id: int | None = None,
                                days: int | None = None, limit: int = 25) -> dict[str, Any]:
    _module_on("market_monitor")
    from app.routes.market_monitor_routes import market_voices
    conn = _conn()
    try:
        mid = _market_id(conn, market, market_id)
    finally:
        conn.close()
    res = await market_voices(market_id=mid, days=days, limit=max(1, min(int(limit), 200)), session=None)
    out = _plain(res)
    # The profile block was 1.4 KB an account (bio, avatar, topic list, a
    # paragraph on its relation to the market) and each account can sit in
    # three lists, so 25 voices were 210 KB. Keep what identifies the account.
    seen: set[tuple] = set()
    for key in ("voices", "consistent", "breakout"):
        rows = out.get(key) if isinstance(out, dict) else None
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            acct = row.get("account")
            ident = (row.get("platform"), row.get("author"))
            if isinstance(acct, dict):
                if ident in seen:
                    # Already described in an earlier list: keep the counts
                    # that differ between lists and drop the description.
                    row["account"] = {"role": acct.get("role"), "org": acct.get("org")}
                    for dup in ("vendor_tag", "audience", "terms", "vendors", "profile_url"):
                        row.pop(dup, None)
                else:
                    slim = {k: acct.get(k) for k in ("display_name", "followers", "role", "org",
                                                    "verified", "watchlisted")}
                    summary = acct.get("summary") or acct.get("bio")
                    if summary:
                        slim["summary"] = summary if len(summary) <= 220 else summary[:219].rstrip() + "…"
                    row["account"] = {k: v for k, v in slim.items() if v not in (None, "", [])}
            seen.add(ident)
            for drop in [k for k, v in row.items() if v in (None, "", [], {})]:
                row.pop(drop)
    out["market_id"] = mid
    out["note"] = ("Accounts ranked by engagement on this market's social posts. `account.role` "
                   "is the profiled market role (vendor, vendor_staff, practitioner, "
                   "analyst_or_press ...); `audience` is which audience the account belongs to "
                   "(patient, clinician, customer ...), from the profile or from its posts.")
    return out


def _horizon_row(row: dict[str, Any], full: bool) -> dict[str, Any]:
    if full:
        return row
    out = {k: v for k, v in row.items()
           if k not in ("inputs", "innovation_inputs") and v not in (None, "", [], {})}
    funded = out.get("funded")
    if isinstance(funded, dict):
        out["funded"] = {k: funded[k] for k in ("date", "round") if funded.get(k)}
    return out


async def get_market_horizon(ctx=None, market: str | None = None, market_id: int | None = None,
                             vendor: str | None = None) -> dict[str, Any]:
    _module_on("market_monitor")
    from app.routes.market_monitor_routes import market_horizon
    conn = _conn()
    try:
        mid = _market_id(conn, market, market_id)
    finally:
        conn.close()
    res = await market_horizon(market_id=mid, session=None)
    out = _plain(res)
    if not isinstance(out, dict):
        return {"market_id": mid, "horizon": out}
    out["market_id"] = mid
    # The map was 339 KB: every vendor carried the ten inputs behind its two
    # scores, and `with_incumbents` repeated all 103 rated vendors to add 19
    # incumbents. The list now gives each vendor's position; the inputs come
    # with one vendor asked for by name; `with_incumbents` holds the
    # incumbents only.
    rated = out.get("rated") if isinstance(out.get("rated"), list) else []
    wi = out.get("with_incumbents") if isinstance(out.get("with_incumbents"), dict) else None
    everyone = (wi.get("rated") if wi and isinstance(wi.get("rated"), list) else None) or rated
    if vendor:
        key = vendor.strip().lower()
        hit = [r for r in everyone if str(r.get("vendor") or "").lower() == key]
        if not hit:
            raise ToolError(f"vendor {vendor!r} is not rated on this market's map; call "
                            "get_market_horizon without `vendor` for the names")
        return {"market_id": mid, "vendor": hit[0],
                "is_incumbent": not any(r.get("brand_id") == hit[0].get("brand_id") for r in rated),
                "generated_at": out.get("generated_at"),
                "note": "`inputs` and `innovation_inputs` are the measures behind the scores, "
                        "each with its weight and the vendor's percentile in the market."}
    rated_ids = {r.get("brand_id") for r in rated}
    out["rated"] = [_horizon_row(r, False) for r in rated]
    if wi is not None:
        incumbents = [_horizon_row(r, False) for r in (wi.get("rated") or [])
                      if r.get("brand_id") not in rated_ids]
        wi = {k: v for k, v in wi.items() if k != "rated"}
        wi["incumbents"] = incumbents
        wi["note"] = ("Counts and tiers here include the incumbents; `incumbents` lists them. "
                      "The rated vendors are in the top-level `rated` list.")
        out["with_incumbents"] = wi
    out["detail"] = ("positions only; pass `vendor` with a name for the inputs behind "
                     "that vendor's scores")
    return out


async def get_market_briefings(ctx=None, market: str | None = None, market_id: int | None = None,
                               limit: int = 5, briefing_id: int | None = None) -> dict[str, Any]:
    _module_on("market_monitor")
    from app.routes.market_monitor_routes import market_briefings
    conn = _conn()
    try:
        mid = _market_id(conn, market, market_id)
    finally:
        conn.close()
    # A draft is a model's text that nobody has approved. Only an admin may
    # read one, to check it before approving. Until 14 Nov 2026 every account
    # got the drafts, customers' vendor accounts included: the feed listed
    # four unapproved weekly briefings, one of them reporting Google's video
    # model as an AI SOC development.
    may_see_drafts = (getattr(ctx, "role", None) or "") == "admin"
    if briefing_id is not None:
        # One briefing in full: its text and the facts it was written from, so
        # an admin can check a draft before approving it. The listing alone
        # gave titles and dates only (4 Nov 2026).
        from fastapi import HTTPException
        from app.routes.market_monitor_routes import market_briefing_detail
        try:
            row = _plain(await market_briefing_detail(market_id=mid, briefing_id=int(briefing_id),
                                                      session=None))
        except HTTPException:
            raise ToolError(f"no briefing {briefing_id} on this market; list them without briefing_id")
        if isinstance(row, dict) and row.get("status") != "approved" and not may_see_drafts:
            raise ToolError(f"no briefing {briefing_id} on this market; list them without briefing_id")
        if isinstance(row, dict):
            # The facts run to 150-200 KB, past the tool's 64 KB cap. The text
            # cites articles as [A12]; the facts stay on the Reports tab.
            row.pop("facts", None)
            row["cited_article_count"] = len(row.pop("article_uris", None) or [])
            row.pop("config", None)
        if isinstance(row, dict) and row.get("status") != "approved":
            row["note"] = ("This briefing is a " + str(row.get("status")) + ": nobody has approved "
                           "it, so do not quote it as published.")
        return {"market_id": mid, "briefing": row}
    res = await market_briefings(market_id=mid, limit=max(1, min(int(limit), 120)), session=None)
    out = _plain(res)
    out = out if isinstance(out, dict) else {"market_id": mid, "briefings": out}
    if not may_see_drafts and isinstance(out.get("briefings"), list):
        out["briefings"] = [b for b in out["briefings"]
                            if isinstance(b, dict) and b.get("status") == "approved"]
    return out


async def get_vendor_benchmark(ctx=None, vendor: str | None = None,
                               vendor_id: int | None = None, market: str | None = None,
                               market_id: int | None = None, days: int = 30,
                               metrics: str | None = None) -> dict[str, Any]:
    """One vendor against the measured market: its value, rank, percentile and
    the market median for each metric, with the top vendors named. The same
    comparison as the operator's Benchmark view; none of it is on the public
    pages."""
    _module_on("market_monitor")
    from app.services import market_benchmark as mbench
    from app.routes.market_monitor_routes import _load_market
    conn = _conn()
    try:
        mid = _market_id(conn, market, market_id)
        if vendor_id is None and not vendor:
            # An MKIntelUser's "the vendor" is its own brand.
            g = _grants.current.get()
            if g.restricted and g.own_brand_ids:
                vendor_id = min(g.own_brand_ids)
        if vendor_id is None:
            if not vendor:
                raise ToolError("pass vendor (a name from get_market_vendors) or vendor_id")
            row = conn.execute(text("""
                SELECT b.id FROM bw_market_brands mb JOIN bw_brands b ON b.id = mb.brand_id
                 WHERE mb.market_id = :m AND mb.role <> 'excluded'
                   AND (LOWER(b.display_name) = LOWER(:n) OR LOWER(b.name) = LOWER(:n))
                 LIMIT 1"""), {"m": mid, "n": vendor.strip()}).fetchone()
            if not row:
                raise ToolError(f"no vendor {vendor!r} in this market; see get_market_vendors")
            vendor_id = int(row[0])
        keys = [k.strip() for k in metrics.split(",") if k.strip()] if metrics else None
        if keys:
            bad = [k for k in keys if k not in mbench.METRICS]
            if bad:
                raise ToolError(f"unknown metric {bad[0]!r}; one of {', '.join(mbench.METRICS)}")
        market_row = _load_market(conn, mid)
        try:
            res = await asyncio.to_thread(
                mbench.benchmarks, conn, market_row, int(vendor_id),
                days=max(1, min(int(days), 365)), metric_keys=keys, include_cohort=True)
        except KeyError as exc:
            raise ToolError(str(exc).strip("'\""))
        return _plain(res)
    finally:
        conn.close()


async def get_app_ratings(ctx=None, brand: str | None = None,
                          brand_id: int | None = None) -> dict[str, Any]:
    """App store ratings for one brand, or for every brand that lists apps
    (docs/APP_STORE_REVIEWS_SPEC.md)."""
    _module_on("brand_watcher")
    from app.routes.brand_watcher_routes import get_brand_app_ratings
    conn = _conn()
    try:
        if brand or brand_id is not None:
            ids = [_brand_row(conn, brand, brand_id)]
        else:
            ids = [(int(r[0]), r[1]) for r in conn.execute(text("""
                SELECT id, display_name FROM bw_brands
                 WHERE enabled = true AND config ? 'app_store_targets'
                 ORDER BY is_primary DESC, display_name""")).fetchall()
                   if _grants.current.get().allows_brand(int(r[0]))]
    finally:
        conn.close()
    brands = []
    for bid, name in ids:
        res = _plain(await get_brand_app_ratings(bid, session=None))
        for a in res.get("apps") or []:
            a.pop("history", None)  # the daily series; the latest figures are enough here
        brands.append({"brand": name, "brand_id": bid, "configured": res.get("configured"),
                       "apps": res.get("apps") or [],
                       "reviews_last_30_days_by_stars": res.get("recent_reviews_30d") or {}})
    return {"brands": brands,
            "note": ("rating is the store's own average (Google Play only; the App Store "
                     "scraper returns none). rating_change_30d compares the latest daily "
                     "snapshot with the first inside 30 days. Reviews are collected daily "
                     "from Google Play and weekly from the App Store.")}


async def get_app_reviews(ctx=None, brand: str | None = None, brand_id: int | None = None,
                          days_back: int = 30, store: str | None = None,
                          max_stars: int | None = None, limit: int = 100) -> dict[str, Any]:
    """The text of one brand's app store reviews, newest first. Reviewer names
    are never stored, so none are returned."""
    _module_on("brand_watcher")
    stores = {"google_play": "Google Play", "app_store": "App Store"}
    if store and store not in stores:
        raise ToolError("store must be google_play or app_store")
    conn = _conn()
    try:
        bid, name = _brand_row(conn, brand, brand_id)
        sources = [stores[store]] if store else list(stores.values())
        params: dict[str, Any] = {"b": bid, "src": sources,
                                  "since": f"{max(1, min(int(days_back), 730))} days",
                                  "lim": max(1, min(int(limit), 500))}
        star_clause = ""
        if max_stars is not None:
            star_clause = ("AND (a.social_meta->>'rating') ~ '^[1-5]$' "
                           "AND CAST(a.social_meta->>'rating' AS int) <= :ms")
            params["ms"] = max(1, min(int(max_stars), 5))
        rows = conn.execute(text(f"""
            SELECT DISTINCT a.uri, a.news_source, a.publication_date, a.title, a.summary,
                   a.original_summary, a.sentiment, a.social_meta
              FROM articles a
              JOIN bw_article_categories c ON c.article_uri = a.uri AND c.brand_id = :b
             WHERE a.news_source = ANY(:src)
               AND a.publication_date >= to_char(NOW() - CAST(:since AS interval), 'YYYY-MM-DD')
               {star_clause}
             ORDER BY a.publication_date DESC
             LIMIT :lim"""), params).mappings().all()
    finally:
        conn.close()
    reviews = []
    for r in rows:
        meta = r["social_meta"] if isinstance(r["social_meta"], dict) else {}
        reviews.append({
            "store": meta.get("store"), "country": meta.get("country"), "app_id": meta.get("app_id"),
            "date": str(r["publication_date"] or "")[:10], "stars": meta.get("rating"),
            "sentiment": r["sentiment"], "title": r["title"],
            "text": r["summary"], "original_text": r["original_summary"],
            "developer_replied": bool(meta.get("has_developer_reply")),
            "found_helpful": meta.get("found_helpful"), "url": r["uri"],
        })
    return {"brand": name, "brand_id": bid, "days_back": int(days_back),
            "count": len(reviews), "reviews": reviews}


HANDLERS = {
    "get_app_ratings": get_app_ratings,
    "get_app_reviews": get_app_reviews,
    "list_brands": list_brands,
    "get_brand_stats": get_brand_stats,
    "get_brand_articles": get_brand_articles,
    "get_brand_perception": get_brand_perception,
    "get_brand_voices": get_brand_voices,
    "get_brand_alerts": get_brand_alerts,
    "list_markets": list_markets,
    "get_market_vendors": get_market_vendors,
    "get_market_analysis": get_market_analysis,
    "get_market_top_voices": get_market_top_voices,
    "get_market_horizon": get_market_horizon,
    "get_market_briefings": get_market_briefings,
    "get_vendor_benchmark": get_vendor_benchmark,
}
