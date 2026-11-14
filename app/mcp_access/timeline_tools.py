"""MCP tools that expose the timeline mementos: the per-brand and per-topic
memory of what happened, kept current by the scheduler whether or not anyone
is asking.

Three tools, registered into the catalogue by ``tools.py``:

``list_timelines``  every scope that has a timeline (enabled brands and active
    topics), with how many events it holds and the date of the latest one.

``get_timeline``  one scope's memory: the maintained state document (summary,
    trend, key entities), pinned analyst notes, the latest monthly and weekly
    rollups, and the daily events in a window. Every event carries the article
    URIs it was computed from, so the caller can cite or fetch them.

``what_changed``  the same scope read as a diff against a date: events that
    first appeared since then (``new``) and older events that resurfaced in
    the window (``ongoing``, with their occurrence count), plus the rollups
    written in the window. This is the "catch me up" call.

A scope is named the way the other tools name things: ``brand`` (a display
name, as list_brands returns it) or ``topic`` (as list_capabilities returns
it). A "Brand Monitoring <name>" topic resolves to the brand's timeline, which
also carries its risk, alert and story mementos.

All three are read-only and metered like every tool call. They never raise on
data problems; a scope with no timeline yet returns empty lists, so a caller
can tell "nothing happened" from "not tracked" by the ``has_timeline`` flag.
"""
from __future__ import annotations

import asyncio
import json
from datetime import date, datetime, timedelta
from typing import Any, Awaitable, Callable, Optional

from sqlalchemy import text

from .errors import ToolError
from .tools import ToolSpec

MAX_EVENTS = 60
MAX_ARTICLE_LOOKUP = 60
# Answers go back over MCP with a byte cap, so descriptions are trimmed:
# a daily event is a headline with a line of context, a rollup is a paragraph.
DAILY_DESC_CHARS = 400
ROLLUP_DESC_CHARS = 1500
_RESPONSE_BYTES = 192 * 1024
_COLLECTION_TYPES = frozenset({"volume_spike", "source_shift"})

_EVENT_COLS = ("id, event_type, event_subtype, title, description, significance, "
               "entities, article_uris, article_count, event_date, last_seen_date, "
               "occurrence_count, granularity, is_stale, superseded_by_id, created_at")


def _conn():
    from app.database import get_database_instance
    return get_database_instance()._temp_get_connection()


def _has_timeline_tables(conn) -> bool:
    return bool(conn.execute(text("SELECT to_regclass('public.timeline_events')")).scalar())


def _iso(v: Any) -> Any:
    if isinstance(v, (date, datetime)):
        return v.isoformat()
    return v


def _json_list(v: Any) -> list:
    if isinstance(v, list):
        return v
    try:
        out = json.loads(v or "[]")
        return out if isinstance(out, list) else []
    except (TypeError, ValueError):
        return []


def _clip(s: Any, n: int) -> Any:
    if not isinstance(s, str) or len(s) <= n:
        return s
    return s[: n - 1].rstrip() + "…"


def _event(r) -> dict[str, Any]:
    gran = r[12]
    desc_chars = DAILY_DESC_CHARS if gran == "daily" else ROLLUP_DESC_CHARS
    return {
        "id": r[0], "event_type": r[1], "event_subtype": r[2], "title": r[3],
        "description": _clip(r[4], desc_chars), "significance": r[5], "entities": _json_list(r[6]),
        "article_uris": _json_list(r[7]), "article_count": r[8],
        # event_date is when it happened, as far as the cited articles show:
        # the publication day of the newest article reporting it. first_recorded
        # is the day it reached this timeline, which can be much later.
        "event_date": _iso(r[9]), "last_seen_date": _iso(r[10]),
        "first_recorded": _iso(r[15].date() if isinstance(r[15], datetime) else r[15]),
        "occurrence_count": r[11], "granularity": r[12], "is_stale": bool(r[13]),
        "superseded": r[14] is not None,
        # A count spike or a newly seen source describes what we collected,
        # which grows as we add vendors and sources. It is not a development.
        "about_collection": r[1] in _COLLECTION_TYPES,
    }


def _resolve_scope(conn, brand: Optional[str], brand_id: Optional[int],
                   topic: Optional[str]) -> tuple[str, str, str]:
    """(scope_type, scope_id, label). Brand wins when both are given, because
    the brand timeline also holds the risk and alert mementos."""
    if brand or brand_id is not None:
        from .brand_tools import _brand_row
        bid, name = _brand_row(conn, brand, brand_id)
        return "brand", str(bid), name
    if topic:
        from app.services.timeline_rollup import resolve_scope_for_topic
        from app.services.timeline_events import scope_label
        from . import grants as _grants
        topic = _grants.require_topic(topic) or topic
        st, sid = resolve_scope_for_topic(conn, topic.strip())
        if st == "topic":
            exists = conn.execute(text(
                "SELECT 1 FROM keyword_groups WHERE LOWER(topic) = LOWER(:t) LIMIT 1"),
                {"t": sid}).fetchone()
            if not exists:
                raise ToolError(f"topic {topic!r} not found; call list_timelines for the names this site tracks")
            # Keep the stored spelling so the scope_id matches the rows.
            sid = conn.execute(text(
                "SELECT topic FROM keyword_groups WHERE LOWER(topic) = LOWER(:t) LIMIT 1"),
                {"t": sid}).scalar()
        return st, sid, scope_label(conn, st, sid)
    raise ToolError("name a brand or a topic; call list_timelines for what this site keeps a timeline for")


# ── a market's events come from the market's own record ─────────────────────
#
# Until 14 Nov 2026 a market's `what_changed` read only timeline_events, which
# a nightly job writes from the day's articles with one model call. The market
# monitor keeps its own record of the same events for the public page
# (market_assessment.material_developments): one entry per event however many
# posts reported it, a date only when one is established, and a count of
# independent sources. The feed served the cruder copy: Mave's round twice,
# the Clutch talks twice, both misdated, while the page had each once. 85% of
# the timeline's events for the SOC market were about a tracked vendor, so
# they were a second telling of what the record already held.
#
# Now the vendor events come from that record, the same list the page shows,
# and the timeline contributes only what the record does not hold (see _Record).

_MARKET_WINDOW_DAYS = 120


def _market_for_topic(conn, topic: str) -> Optional[tuple[int, str]]:
    if not conn.execute(text("SELECT to_regclass('public.bw_markets')")).scalar():
        return None
    row = conn.execute(text("""
        SELECT id, name FROM bw_markets
        WHERE COALESCE(config->'collection'->>'topic_name', 'Market Monitoring ' || name) = :t
        ORDER BY enabled DESC, id LIMIT 1"""), {"t": topic}).fetchone()
    return (int(row[0]), row[1]) if row else None


def _vendor_names(conn, market_id: int) -> list[str]:
    return [r[0].lower() for r in conn.execute(text("""
        SELECT b.display_name FROM bw_market_brands mb JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m AND mb.role <> 'excluded' AND length(b.display_name) >= 3"""),
        {"m": market_id}).fetchall()]


def _lead_vendor(title: str, vendors: list[str]) -> Optional[str]:
    low = (title or "").lower()
    for v in vendors:
        if low.startswith(v) and not low[len(v):len(v) + 1].isalnum():
            return v
    return None


class _Record:
    """What the market record holds, indexed to answer one question: is this
    timeline event already in it?

    It is when the two cite an article in common, when their titles are the
    same event (timeline_same_event), or when the event leads with a tracked
    vendor and the record has a development of the same kind for that vendor
    within two weeks. Starting with a vendor's name is not enough on its own:
    "Palo Alto Networks in talks to acquire Clutch" leads with a tracked
    vendor, and the record did not hold it.
    """

    def __init__(self, developments: list[dict[str, Any]], vendors: list[str]):
        from app.services.timeline_same_event import event_class
        self.vendors = vendors
        self.uris: set[str] = set()
        self.rows: list[tuple[str, Optional[date], set[str], str]] = []
        for d in developments:
            for e in d.get("evidence") or []:
                if e.get("uri"):
                    self.uris.add(e["uri"])
            head = d.get("headline") or ""
            try:
                day = date.fromisoformat(str(d.get("date"))[:10]) if d.get("date") else None
            except ValueError:
                day = None
            names = {str(v.get("vendor") or "").lower() for v in d.get("vendors") or []}
            self.rows.append((head, day, names, event_class(head)))

    def holds(self, event: dict[str, Any]) -> bool:
        from app.services.timeline_same_event import event_class, same_event
        if any(u in self.uris for u in event.get("article_uris") or []):
            return True
        title = event.get("title") or ""
        try:
            day = date.fromisoformat(str(event.get("event_date"))[:10])
        except ValueError:
            day = None
        vendor = _lead_vendor(title, self.vendors)
        kind = event_class(title)
        for head, d_day, names, d_kind in self.rows:
            if same_event(title, head, day, d_day):
                return True
            if (vendor and vendor in names and kind == d_kind and day and d_day
                    and abs((day - d_day).days) <= 14):
                return True
        return False


def _development_event(dev: dict[str, Any]) -> dict[str, Any]:
    """A development from the market record, in the shape of a timeline event."""
    evidence = dev.get("evidence") or []
    days = sorted(str(e.get("published"))[:10] for e in evidence if e.get("published"))
    day = str(dev.get("date"))[:10] if dev.get("date") else None
    out = {
        "id": dev.get("event_id"), "source": "market_record",
        "event_type": dev.get("event_type"), "title": dev.get("headline"),
        "description": _clip(dev.get("summary"), DAILY_DESC_CHARS),
        "significance": dev.get("importance"),
        "entities": [v.get("vendor") for v in dev.get("vendors") or [] if v.get("vendor")],
        "article_uris": [e.get("uri") for e in evidence if e.get("uri")][:10],
        "article_count": dev.get("evidence_count") or len(evidence),
        "event_date": day,
        # False: nobody stated when it happened, and the date is our best
        # reading. Do not quote such a date as the announcement date.
        "date_established": bool(dev.get("date_established")),
        "last_seen_date": days[-1] if days else day,
        "independent_sources": dev.get("independent_source_count"),
        "provenance": dev.get("provenance_label") or dev.get("provenance"),
        "why_it_matters": dev.get("why_it_matters"),
        "about_collection": False,
    }
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def _market_events(conn, market_id: int, start: date, limit: int
                   ) -> tuple[list[dict], list[dict], list[dict], "_Record"]:
    """(new, ongoing, undated, record) from the market record for a window from ``start``."""
    from app.services import market_assessment as massess
    span = max(1, (date.today() - start).days)
    res = massess.material_developments(conn, market_id, min(max(span * 2, 30), _MARKET_WINDOW_DAYS))
    new, ongoing, undated = [], [], []
    for dev in sorted((d for d in res.get("developments") or [] if massess.shown_on_page(d)),
                      key=massess.rank_key):
        ev = _development_event(dev)
        day, seen = ev.get("event_date"), ev.get("last_seen_date")
        if not day:
            undated.append(ev)
        elif day >= start.isoformat():
            new.append(ev)
        elif seen and seen >= start.isoformat():
            ongoing.append(ev)
    everything = list(res.get("developments") or []) + list(res.get("held_out") or [])
    return new[:limit], ongoing[:limit], undated[:10], _Record(everything, _vendor_names(conn, market_id))


def _since(since: Optional[str], days: Optional[int], default_days: int) -> date:
    if since:
        try:
            return date.fromisoformat(str(since)[:10])
        except ValueError as e:
            raise ToolError(f"since must be an ISO date (YYYY-MM-DD): {e}")
    n = int(days) if days is not None else default_days
    if n < 1 or n > 3650:
        raise ToolError("days must be between 1 and 3650")
    return date.today() - timedelta(days=n)


def _fetch(conn, st: str, sid: str, granularity: str, *, since: Optional[date] = None,
           until: Optional[date] = None, limit: int, on: str = "event_date",
           include_stale: bool = False, exclude_superseded: bool = True) -> list[dict[str, Any]]:
    q = (f"SELECT {_EVENT_COLS} FROM timeline_events WHERE scope_type = :st AND scope_id = :sid "
         "AND granularity = :g")
    p: dict[str, Any] = {"st": st, "sid": sid, "g": granularity}
    if since is not None:
        q += f" AND {on} >= :since"; p["since"] = since
    if until is not None:
        q += f" AND {on} < :until"; p["until"] = until
    if not include_stale:
        q += " AND is_stale = false"
    if exclude_superseded:
        q += " AND superseded_by_id IS NULL"
    q += (" ORDER BY event_date DESC, CASE significance WHEN 'critical' THEN 0 WHEN 'high' THEN 1 "
          f"WHEN 'medium' THEN 2 ELSE 3 END, id DESC LIMIT {int(limit)}")
    return [_event(r) for r in conn.execute(text(q), p).fetchall()]


def _articles_for(conn, events: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Title, source, date and link for the URIs the events cite, most
    significant events first, capped so a long timeline stays a small answer."""
    uris: list[str] = []
    seen: set[str] = set()
    for e in events:
        for u in e.get("article_uris") or []:
            if u not in seen:
                seen.add(u); uris.append(u)
            if len(uris) >= MAX_ARTICLE_LOOKUP:
                break
        if len(uris) >= MAX_ARTICLE_LOOKUP:
            break
    if not uris:
        return {}
    rows = conn.execute(text("""
        SELECT uri, title, news_source, publication_date
        FROM articles WHERE uri = ANY(:uris)
    """), {"uris": uris}).fetchall()
    # The uri is the article's link; nothing else to hand back for it.
    return {r[0]: {"title": r[1], "source": r[2], "published": _iso(r[3])} for r in rows}


def _state(conn, st: str, sid: str) -> Optional[dict[str, Any]]:
    from app.services.timeline_rollup import get_state_doc
    return get_state_doc(conn, st, sid)


def _count(conn, st: str, sid: str) -> tuple[int, Optional[str]]:
    row = conn.execute(text(
        "SELECT COUNT(*), MAX(event_date) FROM timeline_events WHERE scope_type = :st AND scope_id = :sid"),
        {"st": st, "sid": sid}).fetchone()
    return int(row[0] or 0), _iso(row[1])


# ── handlers ────────────────────────────────────────────────────────────────

async def list_timelines(ctx=None) -> dict[str, Any]:
    def _work():
        conn = _conn()
        try:
            if not _has_timeline_tables(conn):
                return {"timelines": [], "note": "this site does not keep timelines"}
            from app.services.timeline_events import get_timeline_scopes
            scopes = get_timeline_scopes(conn)
            counts = {(r[0], r[1]): (int(r[2]), _iso(r[3]), _iso(r[4])) for r in conn.execute(text("""
                SELECT scope_type, scope_id, COUNT(*), MAX(event_date), MAX(last_seen_date)
                FROM timeline_events GROUP BY scope_type, scope_id""")).fetchall()}
            docs = {(r[0], r[1]): _iso(r[2]) for r in conn.execute(text(
                "SELECT scope_type, scope_id, generated_at FROM timeline_state_docs")).fetchall()}
            from . import grants as _grants
            g = _grants.current.get()
            if g.restricted:
                scopes = [s for s in scopes if (
                    (s["scope_type"] == "brand" and str(s["scope_id"]).isdigit() and g.allows_brand(int(s["scope_id"])))
                    or (s["scope_type"] != "brand" and g.allows_topic(str(s["scope_id"]))))]
            out = []
            for s in scopes:
                key = (s["scope_type"], s["scope_id"])
                n, latest, seen = counts.get(key, (0, None, None))
                market = (_grants.market_name_for_topic(s["scope_id"])
                          if s["scope_type"] != "brand" else None)
                out.append({
                    "kind": s["scope_type"], "name": s["label"],
                    **({"market": market} if market else {}),
                    "event_count": n, "latest_event_date": latest, "last_seen_date": seen,
                    "state_doc_generated_at": docs.get(key),
                    "has_timeline": n > 0,
                })
            out.sort(key=lambda x: (not x["has_timeline"], -(x["event_count"])))
            return {"timelines": out,
                    "note": ("Pass a brand name as `brand` or a topic name as `topic` to "
                             "get_timeline or what_changed. A topic that belongs to a market "
                             "shows the market's name; either name works as `topic`.")}
        finally:
            conn.close()
    return await asyncio.to_thread(_work)


async def get_timeline(ctx=None, brand: str | None = None, brand_id: int | None = None,
                       topic: str | None = None, days: int | None = None,
                       since: str | None = None, limit: int = 30,
                       include_articles: bool = False) -> dict[str, Any]:
    lim = max(1, min(int(limit or 30), MAX_EVENTS))
    start = _since(since, days, default_days=90)

    def _work():
        conn = _conn()
        try:
            if not _has_timeline_tables(conn):
                raise ToolError("this site does not keep timelines")
            st, sid, label = _resolve_scope(conn, brand, brand_id, topic)
            total, latest = _count(conn, st, sid)
            out: dict[str, Any] = {
                "scope": {"kind": st, "name": label},
                "has_timeline": total > 0, "event_count": total, "latest_event_date": latest,
                "window": {"since": start.isoformat(), "until": date.today().isoformat()},
                "state": _state(conn, st, sid),
                "analyst_notes": _fetch(conn, st, sid, "permanent", limit=10,
                                        include_stale=True, exclude_superseded=False),
                "monthly": _fetch(conn, st, sid, "monthly", since=start, limit=3,
                                  exclude_superseded=False),
                "weekly": _fetch(conn, st, sid, "weekly", since=start, limit=8,
                                 exclude_superseded=False),
                "events": _fetch(conn, st, sid, "daily", since=start, limit=lim),
            }
            market = _market_for_topic(conn, sid) if st == "topic" else None
            if market:
                m_new, _m_ongoing, undated, record = _market_events(conn, market[0], start, lim)
                other = [dict(e, source="timeline") for e in out["events"]
                         if not e.get("about_collection") and not record.holds(e)]
                merged = sorted(m_new + other, key=lambda e: str(e.get("event_date") or ""), reverse=True)
                out["events"] = merged[:lim]
                out["market"] = market[1]
                if undated:
                    out["undated"] = undated
                out["sources_of_events"] = (
                    "source=market_record: the market's own record, as on its public page. "
                    "source=timeline: market news that record does not hold.")
            out["limit_reached"] = len(out["events"]) >= lim
            if include_articles:
                out["articles"] = _articles_for(conn, out["events"] + out["weekly"])
            out["note"] = ("Events are ordered newest first, most significant first within a day. "
                           "occurrence_count > 1 means the same story resurfaced; article_uris are "
                           "the evidence, fetch any with get_article_full. "
                           "event_date is the publication day of the newest article an "
                           "event cites (the latest it can have happened); first_recorded "
                           "is the day it reached this timeline. Events with "
                           "about_collection true report article counts or newly seen "
                           "sources; they grow when we add vendors and sources, so do not "
                           "read them as a market trend.")
            return out
        finally:
            conn.close()
    return await asyncio.to_thread(_work)


async def what_changed(ctx=None, brand: str | None = None, brand_id: int | None = None,
                       topic: str | None = None, since: str | None = None,
                       days: int | None = None, limit: int = 40,
                       include_articles: bool = False) -> dict[str, Any]:
    lim = max(1, min(int(limit or 40), MAX_EVENTS))
    start = _since(since, days, default_days=7)

    def _work():
        conn = _conn()
        try:
            if not _has_timeline_tables(conn):
                raise ToolError("this site does not keep timelines")
            st, sid, label = _resolve_scope(conn, brand, brand_id, topic)
            total, latest = _count(conn, st, sid)
            # New: dated inside the window. Ongoing: dated before it, but
            # reported again (or first reaching us) inside it. New leaves out
            # dailies a rollup has replaced, because the rollup says the same
            # thing once. Ongoing keeps them: an event from three weeks ago
            # that is reported again this week has long been rolled up, and
            # leaving it out made the second report look like nothing at all.
            new = _fetch(conn, st, sid, "daily", since=start, limit=lim)
            bumped = _fetch(conn, st, sid, "daily", since=start, limit=lim, on="last_seen_date",
                            exclude_superseded=False)
            new_ids = {e["id"] for e in new}
            ongoing = [e for e in bumped if e["id"] not in new_ids
                       and str(e.get("event_date") or "") < start.isoformat()]
            market = _market_for_topic(conn, sid) if st == "topic" else None
            undated: list[dict] = []
            if market:
                m_new, m_ongoing, undated, record = _market_events(conn, market[0], start, lim)
                # Events from the market record; from the timeline only what
                # the record does not hold, and nothing about what we
                # collected (those are our own counts, not market events).
                keep = lambda e: not record.holds(e)  # noqa: E731
                # Dailies a weekly rollup has replaced stay in: the rollups are
                # not what a market's lists are built from any more, and
                # leaving them out dropped the Palo Alto and Clutch talks
                # from the week they were reported in.
                dated_in = _fetch(conn, st, sid, "daily", since=start, limit=lim,
                                  exclude_superseded=False)
                in_ids = {e["id"] for e in dated_in}
                other_new = [dict(e, source="timeline") for e in dated_in
                             if keep(e) and not e.get("about_collection")]
                other_ongoing = [dict(e, source="timeline") for e in bumped
                                 if e["id"] not in in_ids and keep(e) and not e.get("about_collection")
                                 and str(e.get("event_date") or "") < start.isoformat()]
                # The market record fills the list; a quarter of it is kept for
                # the other news so a busy week of vendor events cannot push
                # all of it out.
                room = min(len(other_new), max(1, lim // 4))
                new = m_new[:lim - room] + other_new[:room]
                room = min(len(other_ongoing), max(1, lim // 4))
                ongoing = m_ongoing[:lim - room] + other_ongoing[:room]
            state = _state(conn, st, sid)
            out: dict[str, Any] = {
                "scope": {"kind": st, "name": label},
                "has_timeline": total > 0, "latest_event_date": latest,
                "window": {"since": start.isoformat(), "until": date.today().isoformat()},
                "trend": (state or {}).get("current_trend"),
                "state_summary": (state or {}).get("summary"),
                "new": new,
                "ongoing": ongoing,
                "rollups": (_fetch(conn, st, sid, "monthly", since=start, limit=2, exclude_superseded=False)
                            + _fetch(conn, st, sid, "weekly", since=start, limit=4, exclude_superseded=False)),
                "counts": {"new": len(new), "ongoing": len(ongoing)},
                "limit_reached": len(new) >= lim or len(bumped) >= lim,
            }
            if market:
                out["market"] = market[1]
                if undated:
                    out["undated"] = undated
                out["sources_of_events"] = (
                    "Events marked source=market_record are the market's own record, the same "
                    "list its public page shows: one entry per event, with independent_sources "
                    "counting outlets other than the vendor. Events marked source=timeline are "
                    "market news the record does not hold, mostly about companies this market does not "
                    "track. `undated` holds recorded "
                    "events with no established date; never give them one.")
            if include_articles:
                out["articles"] = _articles_for(conn, new + ongoing)
            out["how_to_read"] = (
                "`new` holds events dated inside the window. `ongoing` holds events dated "
                "before it that were reported again inside it; do not present those as new. "
                "event_date is the publication day of the newest article the event cites, "
                "so it is the latest the event can have happened, not a confirmed "
                "announcement date: a late article about an older announcement carries "
                "the article's date. Check the cited articles before stating a date as fact.")
            if total and not new and not ongoing:
                out["note"] = "Nothing new in the window. The timeline exists; see latest_event_date."
            elif not total:
                out["note"] = "No timeline yet for this scope; it fills in after the first daily run."
            return out
        finally:
            conn.close()
    return await asyncio.to_thread(_work)


# ── catalogue ───────────────────────────────────────────────────────────────

_BRAND = {"type": "string", "description": "Brand display name, as list_brands or list_timelines returns it."}
_BRAND_ID = {"type": "integer", "description": "Brand id, if known. Alternative to brand."}
_TOPIC = {"type": "string", "description": "Topic name, as list_capabilities or list_timelines returns it."}
_SINCE = {"type": "string", "description": "ISO date (YYYY-MM-DD). Overrides days."}
_ARTICLES = {"type": "boolean", "default": False,
             "description": "Also return title, source, date and link for the articles the events cite (capped at 60)."}

SPECS: dict[str, ToolSpec] = {
    "list_timelines": ToolSpec(
        name="list_timelines",
        description=(
            "The brands and topics this site keeps a timeline (memory) for, with how many "
            "events each holds and when the latest was. Call before get_timeline or "
            "what_changed when you do not know the exact name."
        ),
        properties={},
        timeout=20.0,
    ),
    "get_timeline": ToolSpec(
        name="get_timeline",
        description=(
            "A brand's or topic's memory: the maintained state summary and trend, pinned "
            "analyst notes, the latest monthly and weekly rollups, and the dated events in "
            "a window (default 90 days), newest first. Each event cites the article URIs it "
            "was computed from. Use this to answer 'what has happened with X' from the site's "
            "own record instead of a fresh search."
        ),
        properties={
            "brand": _BRAND, "brand_id": _BRAND_ID, "topic": _TOPIC,
            "days": {"type": "integer", "description": "Window length in days (default 90).", "default": 90},
            "since": _SINCE,
            "limit": {"type": "integer", "description": f"Max daily events (default 30, max {MAX_EVENTS}).", "default": 30},
            "include_articles": _ARTICLES,
        },
        timeout=30.0,
        max_bytes=_RESPONSE_BYTES,
    ),
    "what_changed": ToolSpec(
        name="what_changed",
        description=(
            "Catch up on a brand or topic since a date (default the last 7 days): events "
            "dated in the window ('new') and older events reported again in it ('ongoing', "
            "with how often they have been seen), plus any weekly or monthly rollup written "
            "in the window and the current trend. Use this for 'anything new on X?' and for "
            "telling a new development from a story that keeps coming back. A market's name "
            "from list_markets works as `topic`."
        ),
        properties={
            "brand": _BRAND, "brand_id": _BRAND_ID, "topic": _TOPIC,
            "since": _SINCE,
            "days": {"type": "integer", "description": "Window length in days (default 7).", "default": 7},
            "limit": {"type": "integer", "description": f"Max events per list (default 40, max {MAX_EVENTS}).", "default": 40},
            "include_articles": _ARTICLES,
        },
        timeout=30.0,
        max_bytes=_RESPONSE_BYTES,
    ),
}

HANDLERS: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    "list_timelines": list_timelines,
    "get_timeline": get_timeline,
    "what_changed": what_changed,
}
