"""The market's outputs: a dataset, a feed, and a brief.

Collection fills a corpus; this is what a reader actually consumes.

- **Dataset** — the registry joined to its latest observations, one row per
  vendor. CSV for a spreadsheet, JSON for anything else. This is the thing you
  hand someone who asks "what is in this market".
- **Feed** — the market's timeline as RSS, so the wire can be subscribed to
  rather than visited.
- **Brief** — the weekly rollup and standing summary the timeline already
  generates, assembled into one document.

Nothing here collects or calls a provider. It reads what the monitor stored.
"""

import csv
import io
import json
import logging
import statistics
from datetime import datetime, timezone
from email.utils import format_datetime
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import urlencode
from xml.sax.saxutils import escape

from sqlalchemy import bindparam, text

from app.services import profile_comparability
from app.services.market_corpus import earned_sql, own_voice_sql

# "The vendor is actually speaking". A reshare is the vendor
# amplifying somebody else, so it is not an owned post.
_OWN_VOICE = own_voice_sql("a")

logger = logging.getLogger(__name__)


#: Vendors needed before a market-wide headcount average means anything. Below
#: this the movers are shown and the average is withheld, because a mean of two
#: numbers is not a market trend. Sized to match the intent of
#: market_analysis.MIN_POSTS_FOR_RATIO rather than to any statistical claim.
MIN_VENDORS_FOR_HEADCOUNT_AVERAGE = 5

#: What counts as a headcount reading, as one clause so that everything reading
#: headcount applies the same rule. A LinkedIn profile may report a size band
#: ("51-200") instead of a number, and the provider returns 0 for a company
#: whose staff count it does not have. Neither is a measurement, so neither may
#: reach any arithmetic. The benchmark in market_benchmark uses this same
#: clause, because a vendor counted here and skipped there would put the
#: benchmark and the market total permanently out of step.
EXACT_HEADCOUNT = profile_comparability.exact_profile_count("s")


def _feed_author() -> Dict[str, str]:
    from app.services import market_brand
    return market_brand.feed_author()


def not_incumbent(mb: str = "mb") -> str:
    """SQL: the registry row ``mb`` is not marked a large incumbent.

    An incumbent's headcount is a whole company's (Microsoft, CrowdStrike), so
    every size figure leaves it out: one of them would outweigh the rest of
    the market's staff together. It still counts for coverage and posts.
    """
    return (f"NOT EXISTS (SELECT 1 FROM bw_market_vendor_controls vc"
            f" WHERE vc.market_id = {mb}.market_id AND vc.brand_id = {mb}.brand_id"
            f" AND vc.status = 'incumbent')")


def is_acquired(mb: str = "mb") -> str:
    """SQL: the registry row ``mb`` is marked acquired on the horizon controls.

    A bought company is no longer an independent vendor, so every vendor count
    leaves it out and reports it under ``acquired`` instead. Its collection is
    left as it is; the acquirer's news about it is still worth reading.
    """
    return (f"EXISTS (SELECT 1 FROM bw_market_vendor_controls vc"
            f" WHERE vc.market_id = {mb}.market_id AND vc.brand_id = {mb}.brand_id"
            f" AND vc.status = 'acquired')")


#: Statuses that keep a vendor in the registry and its collection running, but
#: out of every vendor count and ranking: bought (``acquired``), or selling
#: next to this market rather than in it (``adjacent``). Added 3 Nov 2026 for
#: the exposure management market, where bug bounty platforms, endpoint suites
#: and threat intelligence feeds are worth following but are not the market.
UNRANKED_STATUSES = ("acquired", "adjacent")


def is_unranked(mb: str = "mb") -> str:
    """SQL: the registry row ``mb`` is acquired or adjacent, so it is left out
    of vendor counts, the chart and the map. Its collection is unchanged."""
    statuses = ", ".join(f"'{s}'" for s in UNRANKED_STATUSES)
    return (f"EXISTS (SELECT 1 FROM bw_market_vendor_controls vc"
            f" WHERE vc.market_id = {mb}.market_id AND vc.brand_id = {mb}.brand_id"
            f" AND vc.status IN ({statuses}))")


def unranked_ids(conn, market_id: int) -> set:
    """Brand ids marked acquired or adjacent on this market."""
    return {int(r[0]) for r in conn.execute(text(
        "SELECT brand_id FROM bw_market_vendor_controls"
        " WHERE market_id = :m AND status IN :s").bindparams(
            bindparam("s", expanding=True)),
        {"m": market_id, "s": list(UNRANKED_STATUSES)}).fetchall()}


def acquired_ids(conn, market_id: int) -> set:
    """Brand ids marked acquired on this market."""
    return {int(r[0]) for r in conn.execute(text(
        "SELECT brand_id FROM bw_market_vendor_controls"
        " WHERE market_id = :m AND status = 'acquired'"), {"m": market_id}).fetchall()}


def _vendor_coverage(conn, market_id: int) -> Dict[str, Any]:
    """Registry size split by role and collection state.

    The one query every "how many vendors" figure on this market should read
    from. Before this helper, ``build_brief``'s version of this query had no
    role filter at all (an excluded vendor counted as "watching" if its own
    collection flag happened to be on), and ``build_overview``'s ``registry``
    included excluded vendors while ``vendors`` (list_markets, the header/tab
    count) did not — two vendor counts on the same screen that could
    legitimately disagree by exactly the excluded count. ``vendors`` here is
    the canonical figure: watching + paused, matching list_markets.

    An acquired vendor (:func:`is_acquired`) is in none of watching, paused or
    vendors; ``acquired`` counts it, so registry = excluded + acquired +
    watching + paused.
    """
    row = dict(conn.execute(text(f"""
        SELECT COUNT(*) AS registry,
               COUNT(*) FILTER (WHERE role = 'excluded') AS excluded,
               COUNT(*) FILTER (WHERE role <> 'excluded' AND {is_acquired("mb")})
                   AS acquired,
               COUNT(*) FILTER (WHERE role <> 'excluded' AND {is_unranked("mb")}
                                AND NOT {is_acquired("mb")}) AS adjacent,
               COUNT(*) FILTER (WHERE collection_enabled AND role <> 'excluded'
                                AND NOT {is_unranked("mb")}) AS watching,
               COUNT(*) FILTER (WHERE NOT collection_enabled AND role <> 'excluded'
                                AND NOT {is_unranked("mb")}) AS paused
        FROM bw_market_brands mb WHERE market_id = :m
    """), {"m": market_id}).mappings().first() or {})
    row["vendors"] = (row.get("watching") or 0) + (row.get("paused") or 0)
    return row


# ---------------------------------------------------------------------------
# Dataset
# ---------------------------------------------------------------------------

DATASET_COLUMNS = [
    "vendor", "slug", "role", "collecting", "sub_category", "category",
    "country", "founded_year", "headcount_workbook", "headcount_linkedin",
    "followers_linkedin", "funding_status", "total_funding_musd",
    "funding_rounds", "last_round", "investors", "lead_investors",
    "growth_score", "heat_score", "cb_rank", "ipo_status",
    "website", "linkedin_url", "crunchbase_url",
    "posts_30d", "open_jobs", "articles_attributed", "last_observed",
]


def build_dataset(conn, market_id: int) -> List[Dict[str, Any]]:
    """One row per vendor: the registry plus its most recent observations.

    Workbook headcount and LinkedIn headcount are separate columns on purpose.
    They disagree — the workbook is a point in time and LinkedIn is today — and
    collapsing them would hide the very delta a market monitor exists to show.
    """
    rows = conn.execute(text("""
        SELECT
            b.id, b.display_name, b.name AS slug, mb.role, mb.collection_enabled,
            mb.baseline,
            (SELECT s.data FROM bw_vendor_snapshots s
             WHERE s.brand_id = b.id AND s.snapshot_type = 'profile'
             ORDER BY s.observed_at DESC LIMIT 1) AS profile,
            (SELECT s.data FROM bw_vendor_snapshots s
             WHERE s.brand_id = b.id AND s.snapshot_type = 'funding'
             ORDER BY s.observed_at DESC LIMIT 1) AS funding,
            0 AS jobs,
            (SELECT COUNT(*) FROM bw_article_categories bac
             WHERE bac.brand_id = b.id) AS articles,
            (SELECT MAX(s.observed_at) FROM bw_vendor_snapshots s
             WHERE s.brand_id = b.id) AS last_observed
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m
        ORDER BY mb.sort_order, b.display_name
    """), {"m": market_id}).mappings().all()

    posts = dict(conn.execute(text(f"""
        SELECT bac.brand_id, COUNT(DISTINCT a.uri)
        FROM bw_article_categories bac
        JOIN articles a ON a.uri = bac.article_uri
        WHERE a.bias_source = 'vendor:linkedin'
          AND {_OWN_VOICE}
          AND COALESCE(a.publication_date, a.submission_date)
              >= (NOW() - INTERVAL '30 days')::text
        GROUP BY 1
    """)).fetchall())

    # Roles open now, from the same list a reader opens from the figure. This
    # used to count every job_posting snapshot ever written for the vendor,
    # so the registry said 7ai had 72 open roles while the hiring analysis on
    # the same page said 32: five runs' worth of rows, LinkedIn and the
    # careers page both counted, against one deduplicated present-now count.
    from app.services import market_lists as _mlists
    open_now: Dict[int, int] = {}
    try:
        _jobs = _mlists.jobs(conn, market_id, page_size=1, include_all=True)
        for _row in _jobs.get("_all") or []:
            if _row["status"] in ("currently_observed", "newly_observed",
                                  "first_observation"):
                open_now[int(_row["brand_id"])] = \
                    open_now.get(int(_row["brand_id"]), 0) + 1
    except Exception as exc:                                      # noqa: BLE001
        logger.warning("dataset: jobs list failed: %s", exc)

    idents = {}
    for brand_id, kind, value in conn.execute(text("""
        SELECT i.brand_id, i.kind, i.display_value
        FROM bw_vendor_identifiers i
        JOIN bw_market_brands mb ON mb.brand_id = i.brand_id AND mb.market_id = :m
        WHERE i.valid_to IS NULL
          AND i.kind IN ('website_url', 'linkedin_company_url', 'crunchbase_url')
    """), {"m": market_id}).fetchall():
        idents.setdefault(brand_id, {})[kind] = value

    out: List[Dict[str, Any]] = []
    for r in rows:
        base = r["baseline"] if isinstance(r["baseline"], dict) else {}
        tax = base.get("taxonomy") or {}
        fund = base.get("funding_baseline") or {}
        metrics = base.get("metrics") or {}
        prof = r["profile"] if isinstance(r["profile"], dict) else {}
        cb = r["funding"] if isinstance(r["funding"], dict) else {}
        ids = idents.get(r["id"], {})
        out.append({
            "vendor": r["display_name"],
            "slug": r["slug"],
            "role": r["role"],
            "collecting": r["collection_enabled"],
            "sub_category": tax.get("sub_category"),
            "category": tax.get("category"),
            "country": base.get("hq_country"),
            "founded_year": base.get("founded_year"),
            "headcount_workbook": metrics.get("employee_count"),
            # A small-band estimate is published as the band LinkedIn gave
            # ("2-10 employees"), never as a count it did not give.
            "headcount_linkedin": (prof.get("employee_band")
                                   if prof.get("employee_count_from_band")
                                   else prof.get("employee_count")),
            "followers_linkedin": prof.get("followers"),
            "funding_status": fund.get("status"),
            # Empty for Undisclosed and Bootstrapped, and that is the data.
            "total_funding_musd": fund.get("total_musd"),
            "funding_rounds": cb.get("num_funding_rounds"),
            "last_round": cb.get("last_funding_type"),
            "investors": cb.get("num_investors"),
            "lead_investors": "; ".join(cb.get("lead_investors") or []),
            "growth_score": cb.get("growth_score"),
            "heat_score": cb.get("heat_score"),
            "cb_rank": cb.get("cb_rank"),
            "ipo_status": cb.get("ipo_status"),
            "website": ids.get("website_url"),
            "linkedin_url": ids.get("linkedin_company_url"),
            "crunchbase_url": ids.get("crunchbase_url"),
            "posts_30d": posts.get(r["id"], 0),
            "open_jobs": open_now.get(r["id"], 0),
            "articles_attributed": r["articles"],
            "last_observed": r["last_observed"].isoformat() if r["last_observed"] else None,
        })
    return out


def dataset_csv(rows: List[Dict[str, Any]]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=DATASET_COLUMNS, extrasaction="ignore")
    writer.writeheader()
    for r in rows:
        writer.writerow(r)
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Feed
# ---------------------------------------------------------------------------

def _esc(v: Any) -> str:
    return escape(str(v)) if v not in (None, "") else ""


# All four kinds are in the feed. Vendor LinkedIn posts used to be excluded
# wholesale — 562 of them against 122 news articles buries everything — but
# every post is now read once and judged, and ``articles()`` only returns the
# ones judged to state a fact. 107 of the 562 do, including 42 launches, 16
# partnerships, 11 named customers, 2 raises and an acquisition, which are
# exactly the events a market monitor exists to catch.
DEFAULT_FEED_CLASSES = ("news", "vendor", "research", "social")


def _parse_stamp(value) -> Optional[datetime]:
    """A publication date out of a TEXT column, or None.

    ``articles.publication_date`` is TEXT in this schema and holds several
    shapes. A feed item with a wrong date sorts wrongly forever, so anything
    unparseable returns None and the caller falls back rather than guessing.
    """
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    text_value = (str(value) if value is not None else "").strip()
    if not text_value:
        return None
    cleaned = text_value.replace("Z", "+00:00")
    for candidate in (cleaned, cleaned[:19], cleaned[:10]):
        try:
            stamp = datetime.fromisoformat(candidate)
            return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None


class _FeedLinks:
    """Where a feed's own links point. Built from the app's base URL by
    default: the front page is the report route, the timeline is /explore.
    On a public host (aisocnews.com serves market 2 at ``/``, its feeds at
    /feed.xml and /feed.json) everything points there instead, because a
    subscriber who follows an item to the app host lands on a login page.
    The RSS logo stays on the app host, where /static is served."""

    def __init__(self, site: str, market_id: int, public_base: Optional[str] = None):
        self.site = site.rstrip("/")
        self.market_id = market_id
        self.public = (public_base or "").rstrip("/") or None
        self.report = f"{self.site}/api/market-monitor/markets/{market_id}/report.html"

    def home(self) -> str:
        return f"{self.public}/" if self.public else f"{self.site}/explore"

    def page(self, **params: Any) -> str:
        """The front page with a query: a briefing, a section, the analyst view."""
        if self.public:
            return f"{self.public}/?{urlencode(params)}"
        return f"{self.report}?{urlencode(params)}"

    def event(self, event_id: int) -> str:
        # The public site has no timeline page with event anchors; the
        # analyst view is where the developments and their evidence live.
        if self.public:
            return self.page(days=30, view="report")
        return f"{self.site}/explore#market-event-{event_id}"

    def feed(self, name: str) -> str:
        if self.public:
            return f"{self.public}/{name}"
        return f"{self.site}/api/market-monitor/markets/{self.market_id}/{name}"


def _verified_feed_items(conn, market, days):
    from app.services import market_publication_store

    generation = market_publication_store.read(
        conn, market, min(days or market_publication_store.HISTORY_DAYS,
                          market_publication_store.HISTORY_DAYS))
    for card in generation["developments"] + generation["wider"]:
        if not card.get("approved_claim_version"):
            continue
        stamp = _parse_stamp(card.get("date"))
        yield {
            "stamp": stamp or datetime.now(timezone.utc),
            "dated": bool(stamp and card.get("date_established")),
            "title": card["headline"], "link": card["headline_uri"],
            "guid": f"market-occurrence-{card['event_id']}", "permalink": False,
            "description": card["dek"], "source": None, "kind": "event",
            "review_kind": card["event_type"], "categories": ["event", card["event_type"]],
            "publication_digest": generation["publication_digest"],
            "claim_version": card["approved_claim_version"],
        }


def feed_items(conn, market: Dict[str, Any], *, base_url: str,
               limit: int = 50, kind: str = "all",
               classes: Optional[Sequence[str]] = None,
               days: Optional[int] = None,
               allowed_brand_ids: Optional[List[int]] = None,
               public_base: Optional[str] = None) -> List[Dict[str, Any]]:
    """The items both feeds are built from: the matched articles, the
    timeline's events and the approved briefings, newest first, cut to
    ``limit``, and — for a shared subscriber — with every item that names a
    withheld vendor dropped. See ``build_feed`` for the rules.
    """
    from app.services import market_corpus as mcorp, market_publication_store

    verified = market_publication_store.policy_enabled(market)
    topic = (market.get("config") or {}).get("collection", {}).get("topic_name")
    if not topic:
        topic = f"Market Monitoring {market['name']}"

    site = base_url.rstrip("/")
    market_id = market["id"]
    links = _FeedLinks(site, market_id, public_base)
    wanted = tuple(classes) if classes else DEFAULT_FEED_CLASSES
    items: List[Dict[str, Any]] = []

    if kind == "articles" or (kind == "all" and not verified):
        has_corpus = conn.execute(
            text("SELECT to_regclass('bw_market_articles')")).scalar()
        if has_corpus:
            for row in mcorp.articles(conn, market_id, limit=limit * 3,
                                      days=days, classes=wanted):
                stamp = _parse_stamp(row.get("published"))
                items.append({
                    "stamp": stamp or datetime.now(timezone.utc),
                    "dated": stamp is not None,
                    "title": row.get("title") or row["uri"],
                    "link": row["uri"],
                    "guid": row["uri"],
                    "permalink": True,
                    "description": row.get("summary") or row.get("title") or "",
                    "source": row.get("news_source"),
                    "kind": row["article_class"], "review_kind": row.get("review_kind"),
                    # The review's kind ("launch", "partnership") is a better
                    # category than a phrase match for a post that was judged
                    # rather than matched.
                    "categories": ([row["article_class"]]
                                   + ([row["review_kind"]]
                                      if row.get("review_kind") else [])
                                   + list(row.get("matched_terms") or [])[:5]),
                })

    if verified and kind in ("all", "events"):
        items.extend(_verified_feed_items(conn, market, days))
    elif kind in ("all", "events"):
        events = conn.execute(text("""
            SELECT id, title, description, event_type, significance, event_date,
                   article_count, created_at
            FROM timeline_events
            WHERE scope_type = 'topic' AND scope_id = :sid AND is_stale = false
            ORDER BY event_date DESC, id DESC LIMIT :lim
        """), {"sid": topic, "lim": limit}).mappings().all()
        for e in events:
            stamp = _parse_stamp(e["event_date"]) or _parse_stamp(e["created_at"])
            items.append({
                "stamp": stamp or datetime.now(timezone.utc),
                "dated": stamp is not None,
                "title": e["title"],
                # An event has no source URL of its own, so it links to the
                # market's own page rather than to somebody else's article.
                "link": links.event(int(e["id"])),
                "guid": f"market-event-{e['id']}",
                "permalink": False,
                "description": e["description"] or e["title"],
                "source": None, "kind": "event", "review_kind": None,
                "categories": ["event", e["event_type"], e["significance"]],
            })

    if kind in ("all", "articles", "briefings"):
        # An approved briefing is an item too. It links to its own page on
        # the report, and its description is the briefing's opening
        # paragraph; the withheld-vendor drop below applies to it like any
        # other item, so a shared subscriber sees it only if that paragraph
        # names nobody it may not see.
        from app.services import market_briefing as mbr
        for b in mbr.approved_listing(conn, market_id, limit=limit):
            stamp = _parse_stamp(b.get("updated_at"))
            full = mbr.get(conn, market_id, int(b["id"])) or {}
            items.append({
                "stamp": stamp or datetime.now(timezone.utc),
                "dated": stamp is not None,
                "title": b.get("title") or f"{market['name']} — {b.get('period_label', '')}",
                "link": links.page(view="briefing", id=b["id"]),
                "guid": f"market-briefing-{b['id']}",
                "permalink": False,
                "description": mbr.feed_summary(full.get("report_content") or "")
                               or b.get("title") or "",
                "source": "Aunoo Market Monitor", "kind": "briefing", "review_kind": None,
                "categories": ["briefing", str(b.get("period_label") or "")],
            })

    items.sort(key=lambda i: i["stamp"], reverse=True)
    items = items[:limit]

    # A shared subscriber sees only items about vendors it is entitled to.
    #
    # Dropped at the item level rather than by refusing the feed: this route is
    # deliberately anonymous so a feed reader can subscribe, and failing closed
    # on the whole document would leave every public market with a permanently
    # broken feed. An item is dropped when its own text names a withheld vendor,
    # which also covers the case the row filter cannot — an article about two
    # companies, attributed to one.
    if allowed_brand_ids is not None:
        from app.services import market_entitlements as ent
        withheld = ent.withheld_names(conn, market["id"], allowed_brand_ids)
        if withheld:
            import re as _re
            pattern = _re.compile(
                "|".join(rf"(?<!\w){_re.escape(n)}(?!\w)" for n in withheld),
                _re.IGNORECASE)
            # Every field, not just the prose. A vendor's name reaches the
            # feed through its own domain in `link` and `guid` as readily as
            # through a headline — exaforce survived a title-and-summary filter
            # on the strength of exaforce.com appearing in the item URL, and
            # the specification names URLs explicitly.
            def _mentions(item: Dict[str, Any]) -> bool:
                blob = " ".join(str(v) for v in item.values() if v is not None)
                return bool(pattern.search(blob))

            # A briefing item is ours, not an article about one vendor: its
            # description is cut to the sentences naming nobody withheld, the
            # same card a shared reader gets on the report, and then it is
            # judged like every other item.
            from app.services import market_briefing as mbr
            for it in items:
                if str(it.get("guid", "")).startswith("market-briefing-"):
                    it["description"] = (mbr.safe_sentences(it["description"], withheld)
                                         or it["title"])
            items = [it for it in items if not _mentions(it)]

    return items


def build_feed(conn, market: Dict[str, Any], *, base_url: str,
               limit: int = 50, kind: str = "all",
               classes: Optional[Sequence[str]] = None,
               days: Optional[int] = None,
               allowed_brand_ids: Optional[List[int]] = None,
               public_base: Optional[str] = None) -> bytes:
    """The market as a subscribable feed: its articles and its events.

    An aggregator, not a change log. Items are the articles that matched the
    market's phrases — linked to the original publication, not to us — merged
    with the timeline's events and sorted by date.

    Each article item carries its kind as the first ``<category>``: news,
    vendor, social or research. A reader who cannot tell a vendor's own blog
    post from a trade-press story is being misled by the feed, and the
    distinction costs one element.

    Hand-rolled like the rest of this codebase's feed output — no third-party
    dependency for eighty lines of XML.
    """
    items = feed_items(conn, market, base_url=base_url, limit=limit, kind=kind,
                       classes=classes, days=days, allowed_brand_ids=allowed_brand_ids,
                       public_base=public_base)
    site = base_url.rstrip("/")
    market_id = market["id"]
    links = _FeedLinks(site, market_id, public_base)
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        ('<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" '
         'xmlns:dc="http://purl.org/dc/elements/1.1/">'),
        "<channel>",
        f"<title>{_esc(market['name'])} — Market Monitor</title>",
        f"<link>{_esc(links.home())}</link>",
        f"<description>{_esc(market.get('question') or market['name'])}</description>",
        "<language>en</language>",
        f'<atom:link href="{_esc(links.feed("feed.xml"))}" rel="self" type="application/rss+xml" />',
        f"<lastBuildDate>{format_datetime(datetime.now(timezone.utc))}</lastBuildDate>",
        # The current Aunoo mark, as used by saas.aunoo.ai — not the older
        # static/aunoo_logo.png the monolith carries elsewhere. RSS 2.0 caps
        # the channel image at 144px wide, and readers want a raster, so this
        # is the brand SVG rendered to PNG at exactly that width. The mark's
        # letterforms are near-white, so the brand's dark ground is baked in
        # rather than left transparent, which would make it vanish against a
        # light feed reader.
        "<image>",
        f"<url>{_esc(site)}/static/aunoo-feed-logo.png</url>",
        f"<title>{_esc(market['name'])} — Market Monitor</title>",
        f"<link>{_esc(links.home())}</link>",
        "<width>144</width>",
        "<height>83</height>",
        "</image>",
    ]
    for item in items:
        parts += [
            "<item>",
            f"<title>{_esc(item['title'])}</title>",
            f"<link>{_esc(item['link'])}</link>",
            f'<guid isPermaLink="{"true" if item["permalink"] else "false"}">'
            f"{_esc(item['guid'])}</guid>",
            f"<description>{_esc(item['description'])}</description>",
        ]
        for cat in item["categories"]:
            if cat:
                parts.append(f"<category>{_esc(str(cat))}</category>")
        # dc:creator, not <source>. RSS 2.0's <source> requires a url
        # attribute pointing at the originating feed, and we do not know the
        # publication's feed URL — only its name. Putting our own URL there
        # would claim we published it.
        if item["source"]:
            parts.append(f"<dc:creator>{_esc(item['source'])}</dc:creator>")
        # An item with no usable date gets none rather than today's, which
        # would make it look new every time the feed is rebuilt.
        if item["dated"]:
            parts.append(f"<pubDate>{format_datetime(item['stamp'])}</pubDate>")
        parts.append("</item>")
    parts += ["</channel>", "</rss>"]
    rendered = "\n".join(parts)

    # Same rule as the report: a shared feed must not name a vendor the
    # subscriber is not entitled to. This feed disclosed 20 of the market's 84
    # vendors anonymously, through article titles rather than any roster.
    #
    # Fails closed rather than filtering items, because an item can name a
    # vendor in its title while being attributed to another.
    if allowed_brand_ids is not None:
        from app.services import market_entitlements as ent
        rendered = ent.enforce_no_withheld(
            rendered, ent.withheld_names(conn, market["id"], allowed_brand_ids),
            context=f'market {market["id"]} feed')

    return rendered.encode("utf-8")


# ---------------------------------------------------------------------------
# Brief
# ---------------------------------------------------------------------------

def build_feed_json(conn, market: Dict[str, Any], *, base_url: str,
                    limit: int = 50, kind: str = "all",
                    classes: Optional[Sequence[str]] = None,
                    days: Optional[int] = None,
                    allowed_brand_ids: Optional[List[int]] = None,
               public_base: Optional[str] = None) -> bytes:
    """The same items as the RSS feed, as JSON Feed 1.1
    (https://jsonfeed.org/version/1.1) — for assistants and scripts, which
    read JSON without a parser library. Each item carries the kind (news,
    vendor, social, research, event, briefing), the review's kind when
    there is one, and the matched phrases as ``tags``; the publication is
    the ``authors`` name; ``_aunoo`` holds the same in named fields."""
    items = feed_items(conn, market, base_url=base_url, limit=limit, kind=kind,
                       classes=classes, days=days, allowed_brand_ids=allowed_brand_ids,
                       public_base=public_base)
    site = base_url.rstrip("/")
    market_id = market["id"]
    links = _FeedLinks(site, market_id, public_base)
    out_items = []
    for it in items:
        cats = [str(c) for c in it["categories"] if c]
        entry: Dict[str, Any] = {
            "id": it["guid"],
            "url": it["link"],
            "title": it["title"],
            "content_text": it["description"],
            "tags": cats,
            "_aunoo": {"kind": it.get("kind"), "review_kind": it.get("review_kind"),
                       "source": it["source"], "external": bool(it["permalink"])},
        }
        if it.get("claim_version"):
            entry["_aunoo"]["publication_digest"] = it["publication_digest"]
            entry["_aunoo"]["claim_version"] = it["claim_version"]
        if it["source"]:
            entry["authors"] = [{"name": it["source"]}]
        if it["dated"]:
            entry["date_published"] = it["stamp"].isoformat()
        out_items.append(entry)
    doc = {
        "version": "https://jsonfeed.org/version/1.1",
        "title": f"{market['name']} — Market Monitor",
        "home_page_url": links.home(),
        "feed_url": links.feed("feed.json"),
        "description": market.get("question") or market["name"],
        "language": "en",
        "authors": [_feed_author()],
        "_aunoo": {"market_id": market_id, "kinds": ["news", "vendor", "social", "research",
                                                     "event", "briefing"],
                   "ai_disclosure": "Contains AI-generated content produced by AunooAI. "
                                    "Verify against cited sources before external use.",
                   "rss": links.feed("feed.xml")},
        "items": out_items,
    }
    return json.dumps(doc, ensure_ascii=False, indent=1).encode("utf-8")


def build_brief(conn, market: Dict[str, Any], *, days: int = 7) -> Dict[str, Any]:
    """The market brief: what changed, who moved, and what is still unknown.

    Assembled from stored rows, not generated fresh — the timeline already did
    the extraction, and re-asking a model to summarise what it summarised
    yesterday costs money to produce a different answer to the same question.
    """
    from app.services.timeline_rollup import get_state_doc

    topic = (market.get("config") or {}).get("collection", {}).get("topic_name")
    if not topic:
        topic = f"Market Monitoring {market['name']}"

    events = [dict(r) for r in conn.execute(text("""
        SELECT id, title, description, event_type, event_subtype, significance,
               event_date, article_count, article_uris, entities,
               occurrence_count, granularity
        FROM timeline_events
        WHERE scope_type = 'topic' AND scope_id = :sid AND is_stale = false
          AND event_date >= CURRENT_DATE - (:d || ' days')::INTERVAL
        ORDER BY CASE significance WHEN 'critical' THEN 0 WHEN 'high' THEN 1
                                   WHEN 'medium' THEN 2 ELSE 3 END,
                 event_date DESC
    """), {"sid": topic, "d": str(days)}).mappings().all()]

    # Headcount movement, from two LinkedIn readings only. See
    # headcount_market for why the old workbook-vs-LinkedIn comparison was
    # replaced: it treated two different measurements as one series.
    hc = headcount_market(conn, market)
    movers = hc["movers"]
    pct_values = [m["pct"] for m in movers if m["pct"] is not None]
    # An average across one vendor is that vendor's number wearing a market
    # statistic's clothes. The panel read "Average +1.3% / Median +1.3% across
    # 1 vendor", which is Dropzone AI's +1.3% printed three times.
    #
    # Same guard the market already applies to a share of voice below
    # MIN_EARNED_FOR_SHARE and a per-post ratio below MIN_POSTS_FOR_RATIO:
    # withhold the aggregate rather than compute one from too little, and let
    # the caller show the movers themselves instead.
    if len(pct_values) < MIN_VENDORS_FOR_HEADCOUNT_AVERAGE:
        pct_values = []
    headcount_avg_pct = round(sum(pct_values) / len(pct_values), 1) if pct_values else None
    headcount_median_pct = (
        round(statistics.median(pct_values), 1) if pct_values else None)

    loudest = [dict(r) for r in conn.execute(text(f"""
        SELECT b.display_name AS vendor, COUNT(DISTINCT a.uri) AS posts
        FROM bw_article_categories bac
        JOIN bw_brands b ON b.id = bac.brand_id
        JOIN bw_market_brands mb ON mb.brand_id = b.id AND mb.market_id = :m
        JOIN articles a ON a.uri = bac.article_uri
        WHERE a.bias_source = 'vendor:linkedin'
          AND {_OWN_VOICE}
          AND COALESCE(a.publication_date, a.submission_date)
              >= (NOW() - (:d || ' days')::INTERVAL)::text
        GROUP BY 1 ORDER BY 2 DESC LIMIT 10
    """), {"m": market["id"], "d": str(days)}).mappings().all()]

    # Market-wide top posts/articles: whatever matched this market's phrases
    # in the window, ranked by engagement first so a viral practitioner post
    # outranks a quiet trade-press item, recency as the tiebreak. The reader
    # gets titles and links via the same /timeline/articles lookup a Wire
    # event's "Show articles" already uses.
    top_articles = [r[0] for r in conn.execute(text("""
        SELECT a.uri
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        WHERE ma.market_id = :m
          AND COALESCE(a.publication_date, a.submission_date)
              >= (NOW() - (:d || ' days')::INTERVAL)::text
        ORDER BY (
            COALESCE((a.social_meta->>'likes')::numeric, 0)
            + COALESCE((a.social_meta->>'comments')::numeric, 0)
            + COALESCE((a.social_meta->>'reposts')::numeric,
                       (a.social_meta->>'shares')::numeric, 0)
        ) DESC,
        COALESCE(a.publication_date, a.submission_date) DESC
        LIMIT 15
    """), {"m": market["id"], "d": str(days)}).fetchall()]

    coverage = _vendor_coverage(conn, market["id"])

    gaps = [dict(r) for r in conn.execute(text("""
        SELECT severity, kind, COUNT(*) AS n FROM bw_review_tasks
        WHERE market_id = :m AND status = 'open'
        GROUP BY 1,2 ORDER BY 3 DESC
    """), {"m": market["id"]}).mappings().all()]

    try:
        state = get_state_doc(conn, "topic", topic)
    except Exception:  # noqa: BLE001 — a brief without the standing summary is still a brief
        state = None

    return {
        "market": market["name"],
        "question": market.get("question"),
        "period_days": days,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "standing_summary": (state or {}).get("summary"),
        "events": events,
        "headcount_movers": movers[:10],
        "headcount_avg_pct": headcount_avg_pct,
        "headcount_median_pct": headcount_median_pct,
        "headcount_n": len(pct_values),
        # The market's own size, which needs only one reading per vendor and so
        # is available now even though movement mostly is not.
        "observed_market_headcount": hc["observed_market_headcount"],
        "headcount_cohort": hc["cohort"],
        "headcount_insufficient": hc["insufficient_total"],
        "headcount_baseline": hc["baseline_comparison"],
        "headcount_metric": hc["metric"],
        "loudest_vendors": loudest,
        "top_article_uris": top_articles,
        "coverage": dict(coverage or {}),
        "open_questions": gaps,
    }


def market_movers(conn, market: Dict[str, Any], *, days: int = 30,
                  limit: int = 6) -> Dict[str, Any]:
    """Who moved, across every metric that can state a change.

    Three metric families, and they do not all qualify at the same time.
    Headcount needs two readings of the same vendor. Outside coverage needs
    the period before this one to have been one we were collecting in, which
    a market created last week does not have. Open roles need two successful
    job runs for that vendor.

    A metric that cannot state a change is named in ``unavailable`` with the
    reason, rather than left out. "No movers" and "we cannot measure movement"
    are different answers and the second one is the true one here.
    """
    from datetime import datetime, timedelta, timezone

    from app.services.market_analysis import _POST_BRANDS, collection_started, comparison_baseline
    from app.services.market_corpus import earned_sql, _iso_days_ago

    movers: List[Dict[str, Any]] = []
    unavailable: List[Dict[str, str]] = []

    # "0 → 7 items, +7 from none" ranked six vendors as the market's fastest
    # risers on a market eight days old. The earlier window was one nothing
    # was collecting in, so the zero was never a measurement.
    started = collection_started(conn, market["id"])
    # Vendor counts before brand decisions gated the links were made under the
    # looser name match (docs/BRAND_RELEVANCE_MARKET_VENDORS.md).
    baseline = comparison_baseline(conn, market["id"])
    prev_window_start = datetime.now(timezone.utc) - timedelta(days=days * 2)
    coverage_comparable = bool(baseline) and prev_window_start >= baseline

    # --- Headcount -----------------------------------------------------
    head = headcount_market(conn, market)
    for m in (head.get("movers") or []):
        pct = m.get("pct")
        movers.append({
            "vendor": m.get("vendor"), "brand_id": m.get("brand_id"),
            "metric": "Staff",
            "value": (f'{pct:+.1f}%' if isinstance(pct, (int, float))
                      else f'{m.get("delta", 0):+.0f}'),
            "sort": abs(pct if isinstance(pct, (int, float)) else 0),
            "detail": f'{int(m.get("previous", 0))} → {int(m.get("latest", 0))}',
            # The numbers as numbers. A caller wanting the net change should
            # not have to parse them back out of the label.
            "from": int(m.get("previous", 0)), "to": int(m.get("latest", 0)),
        })
    if not head.get("movers"):
        short = len(head.get("insufficient_history") or [])
        unavailable.append({"metric": "Staff",
                            "reason": "too early to show a change"})

    # --- Coverage by somebody other than the vendor --------------------
    # Both windows in one pass. Two calls to share_of_voice cannot express
    # "the period before this one" — its window is always "the last N days".
    rows = [] if not coverage_comparable else conn.execute(text(f"""
        WITH pb AS ({_POST_BRANDS})
        SELECT b.id AS brand_id, b.display_name AS vendor,
               COUNT(DISTINCT a.uri) FILTER (
                   WHERE COALESCE(a.publication_date, a.submission_date) >= :cur
                     AND {earned_sql("a", "bac", ":m")}) AS now_n,
               COUNT(DISTINCT a.uri) FILTER (
                   WHERE COALESCE(a.publication_date, a.submission_date) >= :prev
                     AND COALESCE(a.publication_date, a.submission_date) < :cur
                     AND {earned_sql("a", "bac", ":m")}) AS prev_n
          FROM bw_market_brands bmb
          JOIN bw_brands b ON b.id = bmb.brand_id
          LEFT JOIN pb bac ON bac.brand_id = b.id
          LEFT JOIN articles a ON a.uri = bac.article_uri
         WHERE bmb.market_id = :m AND bmb.role <> 'excluded'
         GROUP BY 1, 2
    """), {"m": market["id"], "cur": _iso_days_ago(days),
           "prev": _iso_days_ago(days * 2)}).mappings().all()
    if not coverage_comparable:
        unavailable.append({
            "metric": "Written about by others",
            "reason": ("no earlier period to compare with yet"
                       + (f' — collection began {started:%-d %B %Y}'
                          if started else ""))})
    for row in rows:
        now_n, prev_n = int(row["now_n"] or 0), int(row["prev_n"] or 0)
        if now_n == prev_n:
            continue
        delta = now_n - prev_n
        # A percentage off a base of zero is not a percentage. Where the vendor
        # had no coverage last period the honest statement is the count.
        value = (f'{(delta / prev_n) * 100:+.0f}%' if prev_n
                 else f'{delta:+d} from none')
        movers.append({
            "vendor": row["vendor"], "brand_id": row["brand_id"],
            "metric": "Written about by others",
            "value": value, "sort": abs(delta),
            "detail": f'{prev_n} → {now_n} items',
            "from": prev_n, "to": now_n})

    # --- Open roles ----------------------------------------------------
    from app.services import market_lists as ml
    try:
        # market_id, not the market dict, and there is no `days` here: a job
        # listing is a stock of what is open now, so it has no window.
        jobs = ml.jobs(conn, market["id"], include_all=True)
    except Exception as exc:                                      # noqa: BLE001
        logger.warning("movers: jobs list failed: %s", exc)
        jobs = None
    if jobs:
        fresh: Dict[str, int] = {}
        comparable = 0
        for row in jobs.get("data") or []:
            if row.get("runs_covering_vendor", 0) >= 2:
                comparable += 1
                if row.get("status") == "newly_observed":
                    fresh[row.get("vendor") or ""] = fresh.get(
                        row.get("vendor") or "", 0) + 1
        for vendor, n in fresh.items():
            movers.append({"vendor": vendor, "brand_id": None,
                           "metric": "Open roles", "value": f"+{n}",
                           "sort": n, "detail": "new since the last check",
                           "from": None, "to": None})
        if not fresh:
            unavailable.append({
                "metric": "Open roles",
                "reason": ("too early to show a change" if not comparable
                           else "unchanged")})

    movers.sort(key=lambda m: (-m["sort"], m["vendor"] or ""))
    return {"movers": movers[:limit], "unavailable": unavailable,
            "window_days": days,
            "collection_started": started.isoformat() if started else None}


def headcount_market(conn, market: Dict[str, Any]) -> Dict[str, Any]:
    """Observed market headcount, and the vendors that moved.

    Two rules make this defensible, and the previous version broke both.

    **Only exact counts are summed.** A LinkedIn profile may report a size band
    ("51-200") instead of a number. A band is not a measurement of anything, so
    it is never added to a total; the vendor is reported as having no exact
    reading. Zero is treated the same way, because the provider returns 0 for a
    company whose staff count it does not have.

    **A mover needs two readings of the same kind.** The old query compared the
    latest LinkedIn reading against the April workbook baseline, which are two
    different measurements of two different things taken four months apart, and
    called the difference growth. Every vendor therefore looked like a mover.
    Movement now requires two LinkedIn readings, each with its own date.

    Today that yields very few movers, because most vendors have exactly one
    reading — the first full sweep only happened on 2026-08-26. That is the
    honest answer and it fills in on its own as the next sweep lands. Vendors
    with one reading are returned under ``insufficient_history`` rather than
    being shown as having not moved, which is a claim we cannot make.

    The workbook comparison is still returned, under its own key and labelled
    with its own source. It is useful; it is just not a LinkedIn measurement.
    """
    from app.services import market_metrics as mm

    market_id = market["id"]
    profile_state = mm.collection_state(conn, market_id,
                                        'linkedin_company_profile')
    cadence = profile_state["freshness"]["expected_interval_seconds"]

    rows = [dict(r) for r in conn.execute(text(f"""
        WITH readings AS (
            -- observed_at here is when we last saw the reading: an unchanged
            -- re-read bumps last_seen_at and adds no row.
            SELECT s.brand_id, s.id,
                   COALESCE(s.last_seen_at, s.observed_at) AS observed_at,
                   CASE WHEN {EXACT_HEADCOUNT}
                        THEN (s.data->>'employee_count')::numeric END AS headcount,
                   {profile_comparability.linked_in_employee_series("s")} AS series
              FROM bw_vendor_snapshots s
              JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                   AND mb.market_id = :m AND mb.role <> 'excluded'
                   AND {not_incumbent("mb")}
             WHERE s.snapshot_type = 'profile'
               AND s.source = 'linkedin_company_profile'
        ), ranked AS (
            SELECT brand_id, observed_at, headcount,
                   ROW_NUMBER() OVER w AS rn,
                   COUNT(*) OVER (PARTITION BY brand_id) AS readings,
                   {profile_comparability.comparable("series", "FIRST_VALUE(series) OVER w")}
                       AS same_series
              FROM readings
            WINDOW w AS (PARTITION BY brand_id ORDER BY observed_at DESC, id DESC)
        )
        SELECT b.id AS brand_id, b.display_name AS vendor,
               MAX(r.headcount) FILTER (WHERE r.rn = 1) AS latest,
               MAX(r.observed_at) FILTER (WHERE r.rn = 1) AS latest_at,
               MAX(r.headcount) FILTER (WHERE r.rn = 2 AND r.same_series) AS previous,
               MAX(r.observed_at) FILTER (WHERE r.rn = 2 AND r.same_series) AS previous_at,
               MAX(r.readings) AS readings,
               NULLIF((mb.baseline->'metrics'->>'employee_count')::numeric, 0)
                   AS workbook
          FROM bw_market_brands mb
          JOIN bw_brands b ON b.id = mb.brand_id
          LEFT JOIN ranked r ON r.brand_id = b.id AND r.rn <= 2
         WHERE mb.market_id = :m AND mb.role <> 'excluded'
           AND {not_incumbent("mb")}
         GROUP BY b.id, b.display_name, mb.baseline
         ORDER BY b.display_name
    """), {"m": market_id}).mappings().all()]

    now = datetime.now(timezone.utc)
    cohort, movers, insufficient = [], [], []
    workbook_only = 0
    for row in rows:
        latest, latest_at = row["latest"], row["latest_at"]
        if latest is None:
            # No exact LinkedIn reading at all. Say which fallback exists
            # rather than reporting the vendor as zero staff.
            insufficient.append({
                "vendor": row["vendor"], "brand_id": row["brand_id"],
                "reason": ("no exact employee count has been read from LinkedIn"
                           + (" — the imported workbook figure is the only one "
                              "on file" if row["workbook"] else "")),
                "workbook": (float(row["workbook"]) if row["workbook"] else None),
            })
            if row["workbook"]:
                workbook_only += 1
            continue

        # Fresh means "inside two of this collector's own intervals". A weekly
        # profile poll cannot be judged against a twelve-hour threshold.
        fresh = bool(latest_at and
                     (now - latest_at).total_seconds() <= cadence * 2)
        entry = {
            "vendor": row["vendor"], "brand_id": row["brand_id"],
            "latest": float(latest),
            "latest_at": latest_at.isoformat() if latest_at else None,
            "fresh": fresh,
        }
        if fresh:
            cohort.append(entry)

        if row["previous"] is not None:
            was, now_count = float(row["previous"]), float(latest)
            delta = now_count - was
            movers.append({**entry,
                           "previous": was,
                           "previous_at": (row["previous_at"].isoformat()
                                           if row["previous_at"] else None),
                           "delta": delta,
                           "pct": (round(delta / was * 100, 1) if was else None)})
        else:
            insufficient.append({
                "vendor": row["vendor"], "brand_id": row["brand_id"],
                "reason": ("only one LinkedIn headcount collected so far, so there is "
                           "nothing to compare it with"),
                "latest": float(latest),
                "latest_at": latest_at.isoformat() if latest_at else None,
            })

    movers.sort(key=lambda m: abs(m["delta"]), reverse=True)
    total = int(sum(c["latest"] for c in cohort))

    # Kept apart from everything above. Same numbers, different measurement,
    # and the label travels with it.
    baseline_rows = []
    for row in rows:
        if row["latest"] is not None and row["workbook"]:
            was, now_count = float(row["workbook"]), float(row["latest"])
            baseline_rows.append({
                "vendor": row["vendor"], "brand_id": row["brand_id"],
                "workbook": was, "latest": now_count,
                "delta": now_count - was,
                "pct": round((now_count - was) / was * 100, 1) if was else None,
            })
    baseline_rows.sort(key=lambda m: abs(m["delta"]), reverse=True)

    return {
        "observed_market_headcount": total,
        "cohort": len(cohort),
        "registry_total": profile_state["coverage"]["registry_total"],
        "with_exact_reading": sum(1 for r in rows if r["latest"] is not None),
        "workbook_only": workbook_only,
        "increases": [m for m in movers if m["delta"] > 0][:10],
        "decreases": [m for m in movers if m["delta"] < 0][:10],
        "movers": movers[:10],
        "movers_total": len(movers),
        "insufficient_history": insufficient,
        "insufficient_total": len(insufficient),
        "baseline_comparison": {
            "rows": baseline_rows[:10],
            "total": len(baseline_rows),
            "source": "imported workbook baseline vs latest LinkedIn headcount",
            "caution": ("Two different measurements taken months apart. Useful "
                        "as a rough direction, not as observed growth."),
        },
        "metric": mm.metric(
            "observed_market_headcount",
            label="Total staff across the market",
            definition=(
                "We add up the most recent employee count each vendor shows on "
                "LinkedIn. Some companies publish a range instead of a number, "
                "like 51-200. We leave those out rather than guess, and we "
                "leave out vendors we have no headcount for rather than count "
                "them as zero."),
            numerator="the latest exact employee count for each vendor",
            denominator="vendors whose LinkedIn profile we have read recently",
            collection=profile_state,
            value=total,
            limitations=[
                "This is a floor, not the real total. Vendors publishing a "
                "range instead of a number are missing from it.",
                "LinkedIn headcount is self-reported by each company.",
                ("Movement needs the headcount on two dates. %d of %d vendors have "
                 "it on one so far." % (len(insufficient), len(rows))),
            ]),
    }


def headcount_trend(conn, market: Dict[str, Any], *, weeks: int = 26) -> Dict[str, Any]:
    """Market-wide headcount trend, as-of each week, normalized to each vendor's baseline.

    bw_vendor_snapshots only gains a new row when a poll's payload changed
    (market_collect.store_snapshot dedups on content hash), so a plain GROUP
    BY week would swing on which vendors happened to get re-scraped that
    week, not on real headcount movement. Instead, for each week this takes
    each vendor's most recent profile snapshot as of that week
    (last-observation-carried-forward via a LATERAL join) and averages the %
    change against that vendor's own baseline — the same normalization
    build_brief() uses for headcount_avg_pct, so the two surfaces agree.
    n_vendors ships with every point so a chart can flag weeks with thin
    as-of coverage rather than reading a coverage-driven ramp as real growth.
    """
    # bw_vendor_snapshots cannot predate bw_market_brands, which is created
    # with the market. Asking for 26 weeks on a market 4 days old produced 25
    # weeks that were never able to have data — not thin, structurally empty
    # — reading as a single stranded dot instead of one real point on a
    # 1-week line. Clipping the window to the market's own age fixes that.
    market_created = market.get("created_at") or "1970-01-01"
    rows = conn.execute(text(f"""
        WITH weeks AS (
            SELECT generate_series(
                GREATEST(date_trunc('week', now() - (:weeks || ' weeks')::interval),
                         date_trunc('week', CAST(:market_created AS timestamptz))),
                date_trunc('week', now()), '7 days'::interval) AS week_start
        ),
        vendors AS (
            SELECT b.id AS brand_id,
                   NULLIF((mb.baseline->'metrics'->>'employee_count')::numeric, 0)
                       AS baseline_count
            FROM bw_market_brands mb
            JOIN bw_brands b ON b.id = mb.brand_id
            WHERE mb.market_id = :m AND mb.role <> 'excluded'
              AND {not_incumbent("mb")}
        ),
        asof AS (
            SELECT w.week_start, v.brand_id, v.baseline_count, s.employee_count
            FROM weeks w
            CROSS JOIN vendors v
            LEFT JOIN LATERAL (
                SELECT (data->>'employee_count')::numeric AS employee_count
                FROM bw_vendor_snapshots
                WHERE brand_id = v.brand_id AND snapshot_type = 'profile'
                  AND observed_at <= w.week_start + interval '7 days'
                ORDER BY observed_at DESC LIMIT 1
            ) s ON TRUE
        )
        SELECT TO_CHAR(week_start, 'YYYY-MM-DD') AS week,
               COUNT(*) FILTER (WHERE employee_count IS NOT NULL) AS n_vendors,
               AVG(CASE WHEN baseline_count > 0 AND employee_count IS NOT NULL
                        THEN (employee_count - baseline_count) / baseline_count * 100 END)
                   AS avg_pct_vs_baseline,
               PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY
                   CASE WHEN baseline_count > 0 AND employee_count IS NOT NULL
                        THEN (employee_count - baseline_count) / baseline_count * 100 END)
                   AS median_pct_vs_baseline
        FROM asof
        GROUP BY week_start ORDER BY week_start
    """), {"m": market["id"], "weeks": weeks,
           "market_created": market_created}).mappings().all()

    watching = conn.execute(text("""
        SELECT COUNT(*) FROM bw_market_brands
        WHERE market_id = :m AND role <> 'excluded' AND collection_enabled
    """), {"m": market["id"]}).scalar() or 0

    points = []
    for r in rows:
        avg_pct = (float(r["avg_pct_vs_baseline"])
                   if r["avg_pct_vs_baseline"] is not None else None)
        med_pct = (float(r["median_pct_vs_baseline"])
                   if r["median_pct_vs_baseline"] is not None else None)
        points.append({
            "week": r["week"],
            "n_vendors": r["n_vendors"],
            "avg_pct_vs_baseline": round(avg_pct, 1) if avg_pct is not None else None,
            "median_pct_vs_baseline": round(med_pct, 1) if med_pct is not None else None,
            "thin_coverage": watching > 0 and r["n_vendors"] < 0.5 * watching,
        })
    return {"weeks": weeks, "watching": watching, "points": points}


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------

def build_overview(conn, market: Dict[str, Any], *, days: int = 30
                   ) -> Dict[str, Any]:
    """One screen that answers "what is the state of this market".

    The brief answers "what changed in the last week". That is a different
    question, and asking a reader to infer the standing picture from a list of
    recent changes is why the tab had no overview worth reading. This is the
    standing picture: how much of the market is being watched, how much money
    is in it, who is active, what the coverage is about, and when we last
    looked.

    Every figure is a count of stored rows. Nothing here is generated, so no
    number in it can be a model's guess.
    """
    market_id = market["id"]
    since = f"(NOW() - INTERVAL '{int(days)} days')::text"
    # Same rule as the posts list uses for `ownership=earned`, so the index
    # channel and the drill-down a reader opens from it count the same set.
    earned = earned_sql("a3", "bac3")

    coverage = _vendor_coverage(conn, market_id)

    # How much of the registry we have actually observed, as opposed to
    # switched on. The gap between "watching" and "observed" is the honest
    # measure of coverage.
    # ``role <> 'excluded'`` to match every other figure in this block. Without
    # it the excluded vendor was counted here and nowhere else, so the tile read
    # "38 of 82 watched, 83 observed at least once" — more observed than exist.
    coverage["observed"] = conn.execute(text(f"""
        SELECT COUNT(DISTINCT s.brand_id) FROM bw_vendor_snapshots s
        JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                                 AND mb.market_id = :m
                                 AND mb.role <> 'excluded'
                                 AND NOT {is_unranked("mb")}
    """), {"m": market_id}).scalar() or 0

    funding = dict(conn.execute(text("""
        SELECT COUNT(*) FILTER (
                   WHERE baseline->'funding_baseline'->>'status' = 'Disclosed')
                   AS disclosed,
               COUNT(*) FILTER (
                   WHERE COALESCE(baseline->'funding_baseline'->>'status','')
                         <> 'Disclosed') AS undisclosed,
               SUM((baseline->'funding_baseline'->>'total_musd')::numeric)
                   AS total_musd
        FROM bw_market_brands
        WHERE market_id = :m AND role <> 'excluded'
    """), {"m": market_id}).mappings().first() or {})
    funding["total_musd"] = (float(funding["total_musd"])
                             if funding.get("total_musd") is not None else None)

    top_funded = [dict(r) for r in conn.execute(text("""
        SELECT b.display_name AS vendor, b.id AS brand_id,
               (mb.baseline->'funding_baseline'->>'total_musd')::numeric AS musd,
               -- The round lives under funding_crunchbase, written by
               -- ingest_crunchbase. The importer only ever writes status,
               -- total_musd and notes into funding_baseline, so reading
               -- last_round from there returned NULL for every vendor and the
               -- UI's round label never appeared.
               mb.baseline->'funding_crunchbase'->>'last_round' AS last_round
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m AND mb.role <> 'excluded'
          AND (mb.baseline->'funding_baseline'->>'total_musd') IS NOT NULL
        ORDER BY musd DESC NULLS LAST LIMIT 10
    """), {"m": market_id}).mappings().all()]
    for row in top_funded:
        row["musd"] = float(row["musd"]) if row["musd"] is not None else None

    activity = [dict(r) for r in conn.execute(text(f"""
        SELECT b.id AS brand_id, b.display_name AS vendor,
               (SELECT COUNT(DISTINCT a.uri)
                  FROM bw_article_categories bac
                  JOIN articles a ON a.uri = bac.article_uri
                 WHERE bac.brand_id = b.id
                   AND a.bias_source = 'vendor:linkedin'
                   AND {_OWN_VOICE}
                   AND COALESCE(a.publication_date, a.submission_date) >= {since}
               ) AS posts,
               -- Jobs are filled in below from the same rules the hiring
               -- drill-down applies, not counted here. `COUNT(*)` over the
               -- snapshots read 209 listings against that list's 149: it
               -- counted a listing again each time its payload changed, kept
               -- the LinkedIn copy of a role already on the company's own
               -- board, and kept listings last seen to be gone. An overview
               -- figure 40% above the list behind it is the failure the
               -- drill-downs exist to prevent.
               0 AS jobs,
               -- Windowed to match `posts` — this used to count every article
               -- ever seen for the vendor regardless of period, so the sort
               -- mixed a period figure (posts) with an all-time one (articles)
               -- under one combined "signals" score.
               (SELECT COUNT(DISTINCT a2.uri) FROM bw_article_categories bac2
                  JOIN articles a2 ON a2.uri = bac2.article_uri
                 WHERE bac2.brand_id = b.id
                   AND COALESCE(a2.publication_date, a2.submission_date) >= {since}
               ) AS articles,
               -- Coverage by somebody other than the vendor. Kept apart from
               -- `articles` because `articles` counts everything matched to
               -- the vendor, and on this market 2516 of 2531 of those are the
               -- vendor's own LinkedIn posts. Scoring the Activity Index on
               -- `articles` therefore weighted the posts channel twice and
               -- called the result a third, independent channel.
               -- DISTINCT because a row here is (article, vendor, category)
               -- and Brand Watcher's classifier writes one per category, so a
               -- story filed under two headings counted as two stories.
               (SELECT COUNT(DISTINCT a3.uri) FROM bw_article_categories bac3
                  JOIN articles a3 ON a3.uri = bac3.article_uri
                 WHERE bac3.brand_id = b.id
                   AND {earned}
                   AND COALESCE(a3.publication_date, a3.submission_date) >= {since}
               ) AS earned
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m AND mb.role <> 'excluded'
    """), {"m": market_id}).mappings().all()]
    # Currently observed listings, from `market_lists.jobs` so this figure and
    # the list a reader opens from it are the same measurement. Present-now is
    # `currently_observed` plus `newly_observed`; the latter is a subset of the
    # former in spec 4.8 terms — present in the latest successful uncapped run,
    # and additionally absent from the one before it.
    from app.services import market_lists as _mlists
    _jobs = _mlists.jobs(conn, market_id, page_size=1, include_all=True)
    _present: Dict[int, int] = {}
    for _row in _jobs.get("_all") or []:
        # `first_observation` is a listing seen on a vendor's only run so
        # far. It is open now; it is only not yet known to be new.
        if _row["status"] in ("currently_observed", "newly_observed",
                              "first_observation"):
            _present[int(_row["brand_id"])] = \
                _present.get(int(_row["brand_id"]), 0) + 1
    for _row in activity:
        _row["jobs"] = _present.get(int(_row["brand_id"]), 0)

    # Whether each channel was measured for each vendor, then the index. A
    # vendor missing one channel gets no index rather than a low one — see
    # `market_metrics.activity_index`.
    from app.services import market_metrics as _mmet
    _health = _mmet.vendor_channel_health(conn, market_id)
    _mmet.activity_index(activity, _health)

    # There used to be a `signals` column here, posts + jobs. It was dropped
    # because the sum has no meaning to recover: `posts` counts what a vendor
    # published inside the selected period, `jobs` counts listings standing open
    # right now. Adding a flow to a stock produces a number that changes when
    # either the period or the hiring freeze changes and cannot be read as
    # either. The three real measures ship on their own.
    #
    # Ordering is the Activity Index, which is a composite but a legible one:
    # each channel becomes a percentile before they are averaged, so it cannot
    # be the jobs column wearing a broader name the way `signals` was. Vendors
    # whose index was withheld follow, ranked on the raw measures — earned
    # coverage first, then the two owned ones — because they still have real
    # counts and dropping them would hide most of the market on a young
    # collection. `index_unavailable_because` says why, per vendor.
    #
    # Deterministic tie-break at the cutoff, per spec 4.0: ranking value, then
    # earned mentions, then the canonical name. Without the last one, two
    # vendors on the same figures could swap places between two requests and
    # a restricted report's Top 10 would not be stable.
    activity.sort(key=lambda r: (r["activity_index"] is None,
                                 -(r["activity_index"] or 0),
                                 -(r["earned"] or 0), -(r["posts"] or 0),
                                 -(r["jobs"] or 0), r["vendor"] or ""))
    # Quiet still means quiet on everything matched to the vendor, `articles`
    # rather than `earned`: a vendor whose own posts are the only thing we saw
    # is not a vendor we saw nothing from.
    # Counted against coverage["vendors"], which leaves acquired vendors out.
    _acq = unranked_ids(conn, market_id)
    quiet = [r for r in activity
             if not r["posts"] and not r["jobs"] and not r["articles"]
             and r.get("brand_id") not in _acq]

    corpus: Dict[str, Any] = {}
    if conn.execute(text("SELECT to_regclass('bw_market_articles')")).scalar():
        from app.services import market_corpus as mcorp
        corpus = mcorp.summary(conn, market_id, days=days)

    last_runs = [dict(r) for r in conn.execute(text("""
        SELECT DISTINCT ON (source) source, status, records_received,
               started_at, completed_at, error
        FROM bw_collection_runs WHERE market_id = :m
        ORDER BY source, started_at DESC
    """), {"m": market_id}).mappings().all()]

    topic = (market.get("config") or {}).get("collection", {}).get("topic_name") \
        or f"Market Monitoring {market['name']}"
    latest_events = [dict(r) for r in conn.execute(text("""
        SELECT id, title, event_type, significance, event_date, article_count
        FROM timeline_events
        WHERE scope_type = 'topic' AND scope_id = :sid AND is_stale = false
        ORDER BY event_date DESC, id DESC LIMIT 8
    """), {"sid": topic}).mappings().all()]

    return {
        "market": market["name"],
        "market_id": market_id,
        "question": market.get("question"),
        "period_days": days,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "coverage": coverage,
        "funding": funding,
        "top_funded": top_funded,
        # Full ranked list. The cut to Top X is applied by the caller, because
        # it is an entitlement decision rather than a display one: a restricted
        # reader must never receive the rows the page then hides, and an
        # authorised one wants every row to sort and group client-side.
        "most_active": activity,
        "activity_index": {
            "scored": sum(1 for r in activity
                          if r["activity_index"] is not None),
            "withheld": sum(1 for r in activity
                            if r["activity_index"] is None),
            "channels": ["posts", "jobs", "mentions"],
        },
        "quiet_vendors": len(quiet),
        "corpus": corpus,
        "last_runs": last_runs,
        "latest_events": latest_events,
    }


# ---------------------------------------------------------------------------
# Data inventory and exports
# ---------------------------------------------------------------------------
#
# "Where can I see all of the data" was a fair question with no answer. The
# monitor writes to eight tables and the UI showed two of them. Everything the
# market has stored is listed here with a row count and a download, so nothing
# is collected into a place nobody can look at.

DATASETS = {
    "vendors": "One row per vendor: the registry plus its latest observations.",
    "articles": "News, vendor blogs and research matched to this market, with "
                "why each one matched. Vendor posts are in `posts`.",
    "posts": "Vendor LinkedIn posts with the review verdict on each.",
    "profiles": "LinkedIn company profiles: headcount, followers, location.",
    "funding": "Crunchbase records: rounds, investors, rank.",
    "jobs": "Open job listings seen at these vendors.",
    "pages": "Vendor web pages watched, and what changed on them.",
    "runs": "Every collection run: source, status, records, latency, error.",
    "tasks": "Data-quality questions raised during import or collection, open "
             "and resolved.",
}


def data_inventory(conn, market_id: int) -> List[Dict[str, Any]]:
    """What this market has stored, with row counts. Counts only."""
    counts = {
        "vendors": ("SELECT COUNT(*) FROM bw_market_brands WHERE market_id = :m",
                    "SELECT MAX(updated_at) FROM bw_market_brands WHERE market_id = :m"),
        # Counts must match what build_table() actually returns for the same
        # name, because the Data tab prints this count next to that download.
        # Social posts live in the `posts` dataset, so they are excluded here
        # or the two together claim 758 rows where 758 exist in total.
        "articles": ("""SELECT COUNT(*) FROM bw_market_articles ma
                        JOIN articles a ON a.uri = ma.article_uri
                        WHERE ma.market_id = :m
                          AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'""",
                     "SELECT MAX(matched_at) FROM bw_market_articles WHERE market_id = :m"),
        "posts": ("""SELECT COUNT(*) FROM bw_market_articles
                     WHERE market_id = :m AND review_verdict IS NOT NULL""",
                  """SELECT MAX(reviewed_at) FROM bw_market_articles
                     WHERE market_id = :m"""),
        "profiles": (_snapshot_count("profile"), _snapshot_latest("profile")),
        "funding": (_snapshot_count("funding"), _snapshot_latest("funding")),
        "jobs": (_snapshot_count("job_posting"), _snapshot_latest("job_posting")),
        "pages": (_snapshot_count("page_state"), _snapshot_latest("page_state")),
        "runs": ("SELECT COUNT(*) FROM bw_collection_runs WHERE market_id = :m",
                 "SELECT MAX(started_at) FROM bw_collection_runs WHERE market_id = :m"),
        # All tasks, not only open ones: build_table exports the full history,
        # and a resolved question is part of the record of how the registry
        # was cleaned up.
        "tasks": ("SELECT COUNT(*) FROM bw_review_tasks WHERE market_id = :m",
                  "SELECT MAX(created_at) FROM bw_review_tasks WHERE market_id = :m"),
    }
    out = []
    for name, (count_sql, latest_sql) in counts.items():
        try:
            rows = conn.execute(text(count_sql), {"m": market_id}).scalar() or 0
            latest = conn.execute(text(latest_sql), {"m": market_id}).scalar()
        except Exception as exc:  # noqa: BLE001 — one missing table is not a broken page
            logger.warning("inventory count failed for %s: %s", name, exc)
            rows, latest = 0, None
        out.append({
            "dataset": name,
            "description": DATASETS[name],
            "rows": rows,
            "last_updated": latest.isoformat() if hasattr(latest, "isoformat") else latest,
        })
    return out


def _snapshot_count(kind: str) -> str:
    return f"""SELECT COUNT(*) FROM bw_vendor_snapshots s
               JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                                        AND mb.market_id = :m
               WHERE s.snapshot_type = '{kind}'"""


def _snapshot_latest(kind: str) -> str:
    return f"""SELECT MAX(s.observed_at) FROM bw_vendor_snapshots s
               JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                                        AND mb.market_id = :m
               WHERE s.snapshot_type = '{kind}'"""


def _snapshot_rows(conn, market_id: int, kind: str,
                   fields: List[str]) -> List[Dict[str, Any]]:
    """Flatten one snapshot type into rows, one JSON key per column.

    A field may be a nested path — ``diff.added_count`` reads
    ``data->'diff'->>'added_count'``. Without that, page-change counts have to
    be left out entirely, because the collector nests them under ``diff``.

    Field names here must match what the mapper actually stores. They did not:
    this asked for ``job_title`` where the mapper writes ``title``, and five of
    the six job columns came back empty in the UI and in the CSV.
    """
    def _sql(field: str) -> str:
        if "." in field:
            head, tail = field.split(".", 1)
            return f"s.data->'{head}'->>'{tail}' AS \"{field}\""
        return f"s.data->>'{field}' AS \"{field}\""

    selected = ", ".join(_sql(f) for f in fields)
    return [dict(r) for r in conn.execute(text(f"""
        SELECT b.display_name AS vendor, s.observed_at, {selected}
        FROM bw_vendor_snapshots s
        JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                                 AND mb.market_id = :m
        JOIN bw_brands b ON b.id = s.brand_id
        WHERE s.snapshot_type = :k
        ORDER BY b.display_name, s.observed_at DESC
    """), {"m": market_id, "k": kind}).mappings().all()]


def build_table(conn, market_id: int, dataset: str) -> List[Dict[str, Any]]:
    """One dataset as a list of flat rows, ready for CSV or a table."""
    if dataset == "vendors":
        return build_dataset(conn, market_id)

    if dataset in ("articles", "posts"):
        from app.services import market_corpus as mcorp

        rows = mcorp.articles(conn, market_id, limit=5000,
                              require_signal_for_social=False)
        if dataset == "posts":
            rows = [r for r in rows if r["article_class"] == "social"]
        else:
            rows = [r for r in rows if r["article_class"] != "social"]
        return [{
            "vendor_or_source": r.get("news_source"),
            "title": r.get("title"),
            "published": r.get("published"),
            "url": r.get("uri"),
            "kind": r.get("article_class"),
            "collected_for_topic": r.get("topic"),
            "phrase_score": r.get("score"),
            "matched_phrases": ", ".join(r.get("matched_terms") or []),
            "review_verdict": r.get("review_verdict"),
            "review_kind": r.get("review_kind"),
            "review_reason": r.get("review_reason"),
            "analysed": r.get("analyzed"),
            "sentiment": r.get("sentiment"),
        } for r in rows]

    # Every name below is checked against the mapper that writes it:
    # brightdata_linkedin.map_company_profile / map_crunchbase_company /
    # map_job_listing, and the page_state dict in tasks/market_monitor.py.
    if dataset == "profiles":
        return _snapshot_rows(conn, market_id, "profile", [
            "employee_count", "followers", "headquarters", "country",
            "industry", "founded", "website", "specialties"])
    if dataset == "funding":
        return _snapshot_rows(conn, market_id, "funding", [
            "num_funding_rounds", "last_funding_type", "num_investors",
            "investors", "lead_investors", "founders", "cb_rank",
            "growth_score", "growth_trend", "heat_score", "heat_trend",
            "employee_band", "operating_status", "ipo_status", "acquired_by"])
    if dataset == "jobs":
        return _snapshot_rows(conn, market_id, "job_posting", [
            "title", "location", "seniority", "function", "employment_type",
            "posted_date", "url"])
    if dataset == "pages":
        # `text` is deliberately absent — it is the full page body and would
        # make the CSV unusable.
        return _snapshot_rows(conn, market_id, "page_state", [
            "url", "kind", "title", "http_status",
            "diff.added_count", "diff.removed_count", "diff.moved_count",
            "diff.material"])

    if dataset == "runs":
        return [dict(r) for r in conn.execute(text("""
            SELECT source, provider, status, records_received, records_new,
                   records_skipped, started_at, completed_at, latency_ms, error
            FROM bw_collection_runs WHERE market_id = :m
            ORDER BY started_at DESC
        """), {"m": market_id}).mappings().all()]

    if dataset == "tasks":
        return [dict(r) for r in conn.execute(text("""
            SELECT t.kind, t.severity, t.status, t.field, t.message,
                   b.display_name AS vendor, t.created_at
            FROM bw_review_tasks t
            LEFT JOIN bw_brands b ON b.id = t.brand_id
            WHERE t.market_id = :m
            ORDER BY t.created_at DESC
        """), {"m": market_id}).mappings().all()]

    raise ValueError(f"unknown dataset: {dataset}")


def table_csv(rows: List[Dict[str, Any]]) -> str:
    """Rows to CSV. Columns come from the first row's keys."""
    if not rows:
        return ""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()),
                            extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: ("" if v is None else v) for k, v in row.items()})
    return buf.getvalue()
