"""What an MKIntelUser account may read through MCP.

An MKIntelUser is a vendor's account on a market site (bugfixing for the AI
SOC market, ctem for exposure management). It signs in only to connect an
assistant over OAuth; the web app itself redirects it to /connector. Each such
account holds one grant per market: the market, the vendor's own brand, and
up to ``max_competitors`` competitors chosen from that market's vendor list.

From a grant the account may read:

- the market tools for the granted markets (vendors, analysis, horizon,
  briefings, top voices, benchmark);
- the brand, entity and timeline tools for the own brand and the named
  competitors;
- the topic tools for the markets' collection topics and the per-brand
  topics ("<brand> - Brand Watch", "Brand Monitoring <brand>") of those brands.

Everything else is refused before the handler runs. Admins and ordinary users
carry ``EVERYTHING`` and nothing changes for them.

The current call's grants sit in a contextvar so the resolvers deep in the
tool modules (``_market_id``, ``_brand_row``, the topic lookups) can check
them without every handler threading ``ctx`` through.
"""

from __future__ import annotations

import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Iterable

from sqlalchemy import text

from .errors import ToolError

MKINTEL_ROLE = "MKIntelUser"
DEFAULT_MAX_COMPETITORS = 5
_CACHE_TTL_SECONDS = 5.0   # a scope change or a reactivation must show within seconds


@dataclass(frozen=True)
class Grants:
    restricted: bool = False
    market_ids: frozenset[int] = frozenset()
    own_brand_ids: frozenset[int] = frozenset()
    brand_ids: frozenset[int] = frozenset()          # own + competitors
    topics: tuple[str, ...] = ()                     # stored spelling, market topics first
    default_topic: str | None = None                 # the first market's collection topic
    market_names: tuple[str, ...] = ()
    brand_names: tuple[str, ...] = ()
    _topic_keys: frozenset[str] = field(default=frozenset(), repr=False)

    # ── checks ──────────────────────────────────────────────────────────
    def allows_market(self, market_id: int) -> bool:
        return not self.restricted or int(market_id) in self.market_ids

    def allows_brand(self, brand_id: int) -> bool:
        return not self.restricted or int(brand_id) in self.brand_ids

    def allows_topic(self, topic: str | None) -> bool:
        if not self.restricted:
            return True
        return bool(topic) and topic.strip().lower() in self._topic_keys

    def topic_spelling(self, topic: str) -> str:
        """The stored spelling of an allowed topic (case-insensitive match)."""
        key = topic.strip().lower()
        for t in self.topics:
            if t.lower() == key:
                return t
        return topic

    def describe(self) -> dict[str, Any]:
        return {
            "markets": list(self.market_names),
            "brands": list(self.brand_names),
            "topics": list(self.topics),
            "default_topic": self.default_topic,
        }


EVERYTHING = Grants()

current: ContextVar[Grants] = ContextVar("mcp_grants", default=EVERYTHING)


def _refusal(what: str) -> ToolError:
    g = current.get()
    return ToolError(
        f"{what} is not available to this account. It may read: markets "
        f"{', '.join(g.market_names) or '-'}; brands {', '.join(g.brand_names) or '-'}; "
        f"topics {', '.join(g.topics) or '-'}. Call list_capabilities for the exact names."
    )


def require_market(market_id: int) -> None:
    if not current.get().allows_market(market_id):
        raise _refusal("that market")


def require_brand(brand_id: int) -> None:
    if not current.get().allows_brand(brand_id):
        raise _refusal("that brand")


def require_topic(topic: str | None) -> str | None:
    """Return the stored spelling, or raise when the topic is outside the grant."""
    g = current.get()
    if not g.restricted:
        return topic
    if not g.allows_topic(topic):
        raise _refusal(f"topic {topic!r}")
    return g.topic_spelling(topic or "")


def filter_brand_ids(ids: Iterable[int]) -> list[int]:
    g = current.get()
    return [int(i) for i in ids if g.allows_brand(int(i))]


def own_brand_first(rows: list[dict[str, Any]], id_key: str) -> list[dict[str, Any]]:
    """For a vendor account, ``is_primary`` means the account's own vendor, and
    that row leads the list. The site's own primary brand is a fact about our
    set-up: shown to 7AI, it marked Dropzone AI as the main brand of 7AI's
    account. Rows of an unrestricted caller are returned unchanged."""
    g = current.get()
    if not (g.restricted and g.own_brand_ids):
        return rows
    for r in rows:
        if "is_primary" in r:
            r["is_primary"] = int(r.get(id_key, -1)) in g.own_brand_ids
    return sorted(rows, key=lambda r: not r.get("is_primary"))


# ── loading ─────────────────────────────────────────────────────────────────

_cache: dict[str, tuple[Grants, float]] = {}


def invalidate(username: str | None = None) -> None:
    if username is None:
        _cache.clear()
    else:
        _cache.pop(username.lower(), None)


def _conn():
    from app.database import get_database_instance
    return get_database_instance()._temp_get_connection()


def _market_topic(conn, market_id: int, market_name: str) -> str:
    stored = conn.execute(text(
        "SELECT config->'collection'->>'topic_name' FROM bw_markets WHERE id = :m"),
        {"m": market_id}).scalar()
    return stored or f"Market Monitoring {market_name}"


# ── a market's name is also a name for its topic ────────────────────────────

_alias_cache: tuple[dict[str, str], dict[str, str], float] | None = None
_ALIAS_TTL_SECONDS = 60.0


def _load_topic_aliases() -> tuple[dict[str, str], dict[str, str]]:
    """({alias: topic}, {topic: market name}) for every market on the site."""
    conn = _conn()
    try:
        if not conn.execute(text("SELECT to_regclass('public.bw_markets')")).scalar():
            return {}, {}
        real = {r[0].lower() for r in conn.execute(text(
            "SELECT DISTINCT topic FROM keyword_groups WHERE topic IS NOT NULL")).fetchall()}
        aliases: dict[str, str] = {}
        names: dict[str, str] = {}
        for mid, name, slug, enabled in conn.execute(text(
                "SELECT id, name, slug, enabled FROM bw_markets ORDER BY enabled, id DESC")).fetchall():
            topic = _market_topic(conn, int(mid), name or "")
            names[topic] = name
            short = topic[len("Market Monitoring "):] if topic.startswith("Market Monitoring ") else None
            for alias in (name, slug, f"Market Monitoring {name}", short):
                key = (alias or "").strip().lower()
                # A topic that really carries this name keeps it.
                if key and key not in real:
                    aliases[key] = topic
        return aliases, names
    finally:
        conn.close()


def _aliases() -> tuple[dict[str, str], dict[str, str]]:
    global _alias_cache
    now = time.monotonic()
    if _alias_cache is None or now - _alias_cache[2] > _ALIAS_TTL_SECONDS:
        try:
            aliases, names = _load_topic_aliases()
        except Exception:  # noqa: BLE001 - a lookup failure must not fail the call
            return {}, {}
        _alias_cache = (aliases, names, now)
    return _alias_cache[0], _alias_cache[1]


def canonical_topic(topic: str | None) -> str | None:
    """The stored topic for a name a caller may reasonably use.

    list_markets calls the market "AI in the SOC"; its articles and timeline
    are stored under the topic "Market Monitoring SOC Automation". Nine tools
    take a topic, and all nine refused the market's own name (13 Nov 2026).
    A market's name or slug now stands for its topic. Synchronous.
    """
    if not topic or not str(topic).strip():
        return topic
    return _aliases()[0].get(str(topic).strip().lower(), topic)


def market_name_for_topic(topic: str | None) -> str | None:
    """The market a topic belongs to, as list_markets names it, or None."""
    return _aliases()[1].get(topic or "")


def _brand_topics(conn, display_names: list[str]) -> list[str]:
    """Per-brand topics that exist in keyword_groups, in their stored spelling."""
    if not display_names:
        return []
    wanted = set()
    for n in display_names:
        wanted.add(f"{n} - brand watch".lower())
        wanted.add(f"brand monitoring {n}".lower())
    rows = conn.execute(text(
        "SELECT DISTINCT topic FROM keyword_groups WHERE LOWER(topic) = ANY(:names)"),
        {"names": list(wanted)}).fetchall()
    return sorted(r[0] for r in rows if r[0])


def build_from_rows(conn, rows: list[dict[str, Any]]) -> Grants:
    """``rows`` are mcp_grants rows (dicts) with a ``competitor_ids`` list each."""
    if not rows:
        return Grants(restricted=True)
    market_ids: list[int] = []
    market_names: list[str] = []
    own: set[int] = set()
    brands: set[int] = set()
    topics: list[str] = []
    for r in rows:
        mid = int(r["market_id"])
        market_ids.append(mid)
        market_names.append(r.get("market_name") or str(mid))
        topics.append(_market_topic(conn, mid, r.get("market_name") or ""))
        if r.get("own_brand_id") is not None:
            own.add(int(r["own_brand_id"]))
            brands.add(int(r["own_brand_id"]))
        for b in r.get("competitor_ids") or []:
            brands.add(int(b))
    names = [r[0] for r in conn.execute(text(
        "SELECT display_name FROM bw_brands WHERE id = ANY(:ids) ORDER BY display_name"),
        {"ids": sorted(brands)}).fetchall()] if brands else []
    topics.extend(_brand_topics(conn, names))
    seen: list[str] = []
    for t in topics:
        if t and t not in seen:
            seen.append(t)
    return Grants(
        restricted=True,
        market_ids=frozenset(market_ids),
        own_brand_ids=frozenset(own),
        brand_ids=frozenset(brands),
        topics=tuple(seen),
        default_topic=seen[0] if seen else None,
        market_names=tuple(market_names),
        brand_names=tuple(names),
        _topic_keys=frozenset(t.lower() for t in seen),
    )


def load_for_user(username: str, role: str | None) -> Grants:
    """Synchronous; callers in the request path use ``asyncio.to_thread``."""
    if (role or "") != MKINTEL_ROLE:
        return EVERYTHING
    key = username.lower()
    hit = _cache.get(key)
    now = time.monotonic()
    if hit and now - hit[1] < _CACHE_TTL_SECONDS:
        return hit[0]
    from . import store
    conn = _conn()
    try:
        grants = build_from_rows(conn, store.list_grants(key))
    finally:
        conn.close()
    _cache[key] = (grants, now)
    return grants


# ── writing a grant (script and admin routes share this) ────────────────────

def market_vendor_ids(conn, market_id: int) -> dict[int, str]:
    rows = conn.execute(text("""
        SELECT b.id, b.display_name FROM bw_market_brands mb JOIN bw_brands b ON b.id = mb.brand_id
         WHERE mb.market_id = :m AND mb.role <> 'excluded'"""), {"m": market_id}).fetchall()
    return {int(r[0]): r[1] for r in rows}


def resolve_market(conn, market: str | int) -> tuple[int, str]:
    if isinstance(market, int) or str(market).isdigit():
        row = conn.execute(text("SELECT id, name FROM bw_markets WHERE id = :m"), {"m": int(market)}).fetchone()
    else:
        row = conn.execute(text(
            "SELECT id, name FROM bw_markets WHERE LOWER(name) = LOWER(:n) OR slug = LOWER(:n) LIMIT 1"),
            {"n": str(market).strip()}).fetchone()
    if not row:
        raise ValueError(f"market {market!r} not found")
    return int(row[0]), row[1]


def resolve_vendor(conn, market_id: int, vendor: str | int) -> tuple[int, str]:
    """A vendor by id or name, which must sit on the market's vendor list."""
    vendors = market_vendor_ids(conn, market_id)
    if isinstance(vendor, int) or str(vendor).isdigit():
        vid = int(vendor)
        if vid in vendors:
            return vid, vendors[vid]
        raise ValueError(f"brand id {vid} is not on market {market_id}'s vendor list")
    key = str(vendor).strip().lower()
    for vid, name in vendors.items():
        if name.lower() == key:
            return vid, name
    row = conn.execute(text(
        "SELECT id FROM bw_brands WHERE LOWER(name) = :n OR LOWER(display_name) = :n"), {"n": key}).fetchone()
    if row and int(row[0]) in vendors:
        return int(row[0]), vendors[int(row[0])]
    raise ValueError(f"vendor {vendor!r} is not on market {market_id}'s vendor list")


def validate_grant(conn, *, market: str | int, own_brand: str | int | None,
                   competitors: list[str | int], max_competitors: int | None) -> dict[str, Any]:
    """Resolve names to ids and apply the rules. Raises ValueError with a
    message meant for the operator."""
    mid, mname = resolve_market(conn, market)
    cap = int(max_competitors) if max_competitors is not None else DEFAULT_MAX_COMPETITORS
    if cap < 0:
        raise ValueError("max_competitors must be 0 or more")
    own_id = own_name = None
    if own_brand is not None and str(own_brand).strip():
        own_id, own_name = resolve_vendor(conn, mid, own_brand)
    comp: dict[int, str] = {}
    for c in competitors or []:
        cid, cname = resolve_vendor(conn, mid, c)
        if cid == own_id:
            raise ValueError(f"{cname} is the account's own brand, not a competitor")
        comp[cid] = cname
    if len(comp) > cap:
        raise ValueError(f"{len(comp)} competitors named, but this account may have at most {cap}")
    return {"market_id": mid, "market_name": mname, "own_brand_id": own_id, "own_brand_name": own_name,
            "competitor_ids": sorted(comp), "competitor_names": [comp[i] for i in sorted(comp)],
            "max_competitors": cap}
