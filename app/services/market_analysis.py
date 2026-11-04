"""Cross-sectional analysis of a market: what the stored data can honestly say.

Separate from ``market_publish`` on purpose. That module is about outputs — a
dataset, a feed, a brief. This one is about aggregates, and the outputs consume
it rather than the other way round.

Every function returns its own **coverage**: how many vendors or records the
figure rests on, out of how many it could have. A market where 19 of 38 funded
vendors have a Crunchbase reading is not a market with no investor overlap, and
a panel that does not say so invites the reader to conclude the wrong thing.
Coverage is not a footnote here, it is part of the return value, because a
caller that has to remember to ask for it will forget.

Nothing here calls a model or a provider. It reads rows.
"""

import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from app.services.market_corpus import _iso_days_ago

from app.services import entity_flags
from app.services import market_metrics as mm
# The findings-first layer: deduplicated material developments, vendor
# observation states, candidate findings and synthesis. Kept in its own module
# for size, and re-exported here so ``market_analysis.material_developments``
# is the name callers reach for.
from app.services.market_assessment import (  # noqa: F401
    assess as assess_market, candidate_findings, distribution, is_noise,
    market_synthesis, material_developments, source_coverage,
    vendor_observation)
from app.services.market_corpus import (earned_sql, own_voice_sql,
                                        vendor_domain_sql)

logger = logging.getLogger(__name__)

ANALYSES = ("formation", "signal_noise", "funding", "hiring",
            "share_of_voice")


# ``bw_article_categories`` holds one row per (article, brand, **category**),
# so a post filed under three categories appears three times. Every count that
# joins through it has to deduplicate on (brand, article) first or it inflates:
# 562 reviewed posts came back as 783 before this was added.
_POST_BRANDS = """
    SELECT DISTINCT bac.brand_id, bac.article_uri
    FROM bw_article_categories bac
"""


def _coverage(measured: int, total: int, unit: str) -> Dict[str, Any]:
    """The honest denominator, in a shape the UI can render without thinking."""
    return {
        "measured": measured,
        "total": total,
        "unit": unit,
        "complete": measured >= total,
        "label": (f"all {total} {unit}" if measured >= total
                  else f"{measured} of {total} {unit}"),
    }


# ---------------------------------------------------------------------------
# 1. Market formation
# ---------------------------------------------------------------------------

def formation(conn, market_id: int) -> Dict[str, Any]:
    """When the vendors were founded, against when they started announcing.

    Two series that only mean something together. Founding years say a category
    appeared; announcement volume says it started competing. On SOC Automation
    the founding years cluster hard in 2023-2026 and the announcements only
    pick up from early 2026, which is the difference between a market existing
    and a market being contested.

    Founded years come from the registry, so they cover the whole market.
    Announcements come from reviewed vendor posts, so they cover only the
    vendors whose LinkedIn page we collect — stated in ``coverage``.
    """
    from app.services.market_publish import is_unranked
    # Same vendor set as list_markets and the rankings (acquired and adjacent
    # left out), so every tool gives one vendor count.
    founded = [dict(r) for r in conn.execute(text(f"""
        SELECT (mb.baseline->>'founded_year')::int AS year, COUNT(*) AS vendors
        FROM bw_market_brands mb
        WHERE mb.market_id = :m AND mb.role <> 'excluded' AND NOT {is_unranked("mb")}
          AND mb.baseline->>'founded_year' ~ '^[0-9]{{4}}$'
        GROUP BY 1 ORDER BY 1
    """), {"m": market_id}).mappings().all()]

    in_scope, with_year = conn.execute(text(f"""
        SELECT COUNT(*),
               COUNT(*) FILTER (WHERE mb.baseline->>'founded_year' ~ '^[0-9]{{4}}$')
        FROM bw_market_brands mb
        WHERE mb.market_id = :m AND mb.role <> 'excluded' AND NOT {is_unranked("mb")}
    """), {"m": market_id}).fetchone()

    # Announcements by month. Only rows with a parseable ISO date — a post with
    # a broken date would otherwise land in whatever month the cast produced.
    announcements = [dict(r) for r in conn.execute(text("""
        SELECT TO_CHAR(DATE_TRUNC('month', a.publication_date::timestamp),
                       'YYYY-MM') AS month,
               COUNT(*) FILTER (WHERE ma.review_verdict = 'signal') AS signal,
               COUNT(*) FILTER (WHERE ma.review_verdict = 'commentary')
                   AS commentary,
               COUNT(*) AS posts
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        WHERE ma.market_id = :m AND ma.review_verdict IS NOT NULL
          AND a.publication_date ~ '^[0-9]{4}-[0-9]{2}-[0-9]{2}'
        GROUP BY 1 ORDER BY 1
    """), {"m": market_id}).mappings().all()]

    posting_vendors, reviewed = conn.execute(text(f"""
        WITH pb AS ({_POST_BRANDS})
        SELECT COUNT(DISTINCT pb.brand_id), COUNT(DISTINCT ma.article_uri)
        FROM bw_market_articles ma
        JOIN pb ON pb.article_uri = ma.article_uri
        WHERE ma.market_id = :m AND ma.review_verdict IS NOT NULL
    """), {"m": market_id}).fetchone()

    recent = sum(r["vendors"] for r in founded if r["year"] and r["year"] >= 2023)

    return {
        "founded_by_year": founded,
        "announcements_by_month": announcements,
        "founded_since_2023": recent,
        "vendors_in_scope": in_scope or 0,
        "reviewed_posts": reviewed or 0,
        "coverage": _coverage(with_year or 0, in_scope or 0,
                              "vendors have a founding year"),
        "announcement_coverage": _coverage(
            posting_vendors or 0, in_scope or 0, "vendors post on LinkedIn"),
    }


# ---------------------------------------------------------------------------
# 2. Signal to noise
# ---------------------------------------------------------------------------

# Below this a ratio is arithmetic on too little to mean anything. A vendor
# with two posts, both announcements, is not "the most substantive vendor in
# the market".
MIN_POSTS_FOR_RATIO = 8

# The floor a social post must clear to count as an outside voice on this
# market. Term matching attaches anything carrying a market phrase, and phrases
# collide across fields: "AI SoC" (a chip) trips the "AI SOC" (SOC platform)
# term, so semiconductor and stock-market posts term-matched in with alignment
# 0 and rendered on the public page because the voices queries filtered only on
# review_verdict, never on alignment. 0.4 is the same cut the rest of the
# customer-facing selections use. Applied to every social query below.
MIN_SOCIAL_ALIGNMENT = 0.4


def signal_noise(conn, market_id: int, *, days: Optional[int] = None
                 ) -> Dict[str, Any]:
    """Which vendors announce things, and which just post.

    Counts of the three review verdicts per vendor. ``signal_share`` is the
    fraction of a vendor's posts that state a fact, and is only computed above
    ``MIN_POSTS_FOR_RATIO`` — a ratio over three posts sorts to the top of any
    league table and means nothing.
    """
    window = ""
    params: Dict[str, Any] = {"m": market_id}
    if days:
        window = "AND COALESCE(a.publication_date, a.submission_date) >= :since"
        params["since"] = _iso_days_ago(days)

    rows = [dict(r) for r in conn.execute(text(f"""
        WITH pb AS ({_POST_BRANDS})
        SELECT b.id AS brand_id, b.display_name AS vendor,
               COUNT(*) FILTER (WHERE ma.review_verdict = 'signal') AS signal,
               COUNT(*) FILTER (WHERE ma.review_verdict = 'commentary')
                   AS commentary,
               COUNT(*) FILTER (WHERE ma.review_verdict = 'noise') AS noise,
               COUNT(*) AS posts
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        JOIN pb ON pb.article_uri = ma.article_uri
        JOIN bw_brands b ON b.id = pb.brand_id
        JOIN bw_market_brands mb ON mb.brand_id = b.id AND mb.market_id = :m
        WHERE ma.market_id = :m AND ma.review_verdict IS NOT NULL
              {window}
        GROUP BY 1, 2
        ORDER BY signal DESC, posts DESC
    """), params).mappings().all()]

    for row in rows:
        row["signal_share"] = (round(row["signal"] / row["posts"], 3)
                               if row["posts"] >= MIN_POSTS_FOR_RATIO else None)

    kinds = [dict(r) for r in conn.execute(text(f"""
        SELECT ma.review_kind AS kind, COUNT(*) AS n
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        WHERE ma.market_id = :m AND ma.review_verdict = 'signal'
              AND ma.review_kind IS NOT NULL
              {window}
        GROUP BY 1 ORDER BY n DESC, kind
    """), params).mappings().all()]

    from app.services.market_publish import is_unranked
    # Acquired vendors are no longer independent, so not in scope.
    in_scope = conn.execute(text(f"""
        SELECT COUNT(*) FROM bw_market_brands mb
        WHERE market_id = :m AND role <> 'excluded'
          AND NOT {is_unranked("mb")}
    """), {"m": market_id}).scalar() or 0

    return {
        "vendors": rows,
        "signal_kinds": kinds,
        "min_posts_for_ratio": MIN_POSTS_FOR_RATIO,
        "totals": {
            "signal": sum(r["signal"] for r in rows),
            "commentary": sum(r["commentary"] for r in rows),
            "noise": sum(r["noise"] for r in rows),
        },
        "coverage": _coverage(len(rows), in_scope,
                              "vendors have posts we have read"),
    }


# ---------------------------------------------------------------------------
# 3. Funding and momentum
# ---------------------------------------------------------------------------

# Crunchbase's last_funding_type values, in round-progression order, so the
# stage-mix chart reads seed -> growth -> exit instead of by vendor count.
_FUNDING_STAGE_ORDER = [
    "pre_seed", "seed", "series_a", "series_b", "series_c", "series_d",
    "series_e", "series_f", "series_g", "series_h", "series_unknown",
    "corporate_round", "convertible_note", "debt_financing",
    "equity_crowdfunding", "non_equity_assistance", "grant",
    "private_equity", "secondary_market", "post_ipo_equity",
    "post_ipo_debt", "post_ipo_secondary", "funding_round",
    "initial_coin_offering", "undisclosed", "ipo",
]


def _funding_stage_sort_key(stage: str):
    """Known stages in round order; anything unseen (incl. 'not stated') last."""
    try:
        return (0, _FUNDING_STAGE_ORDER.index(stage))
    except ValueError:
        return (1, stage)


def funding(conn, market_id: int) -> Dict[str, Any]:
    """Stage mix, momentum, and which investors appear more than once.

    All three read the latest ``funding`` snapshot per vendor, which is a
    Crunchbase record. Coverage matters more here than anywhere else: an
    investor appears to back one vendor when we have only read half the
    market's Crunchbase pages, and a reader who does not know that will read a
    fragmented market where there may be a concentrated one.
    """
    latest = """
        SELECT DISTINCT ON (s.brand_id) s.brand_id, s.data, b.display_name
        FROM bw_vendor_snapshots s
        JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                                 AND mb.market_id = :m AND mb.role <> 'excluded'
        JOIN bw_brands b ON b.id = s.brand_id
        WHERE s.snapshot_type = 'funding'
        ORDER BY s.brand_id, s.observed_at DESC
    """

    stages = [dict(r) for r in conn.execute(text(f"""
        WITH latest AS ({latest})
        SELECT COALESCE(NULLIF(data->>'last_funding_type', ''), 'not stated')
                   AS stage,
               COUNT(*) AS vendors
        FROM latest GROUP BY 1
    """), {"m": market_id}).mappings().all()]
    stages.sort(key=lambda r: _funding_stage_sort_key(r["stage"]))

    momentum = [dict(r) for r in conn.execute(text(f"""
        WITH latest AS ({latest})
        SELECT brand_id, display_name AS vendor,
               (data->>'growth_score')::numeric AS growth_score,
               (data->>'heat_score')::numeric AS heat_score,
               data->>'growth_trend' AS growth_trend,
               data->>'heat_trend' AS heat_trend,
               (data->>'cb_rank')::numeric AS cb_rank,
               (data->>'num_funding_rounds')::numeric AS rounds
        FROM latest
        WHERE data->>'growth_score' IS NOT NULL
           OR data->>'heat_score' IS NOT NULL
        ORDER BY heat_score DESC NULLS LAST
    """), {"m": market_id}).mappings().all()]
    for row in momentum:
        for key in ("growth_score", "heat_score", "cb_rank", "rounds"):
            if row[key] is not None:
                row[key] = float(row[key])

    # The same calculation as the full investors list (market_lists.investors), so the panel and the
    # list agree: spellings of one investor are merged, and the true total is reported beside the
    # top 25 shown. (This used to group exact strings and stop at LIMIT 25, so "25" read as a count.)
    from app.services.market_lists import investors as _shared_investors
    shared = _shared_investors(conn, market_id, min_vendors=2, page=1, page_size=500)
    investors_total = shared.get("meta", {}).get("pagination", {}).get("total", len(shared["data"]))
    investors = [
        {"investor": e["investor"], "vendors": e["vendor_count"],
         "backing": [v["vendor"] for v in e["vendors"]]}
        for e in shared["data"][:25]
    ]

    read, with_url = conn.execute(text("""
        SELECT (SELECT COUNT(DISTINCT s.brand_id)
                  FROM bw_vendor_snapshots s
                  JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                                           AND mb.market_id = :m
                                           AND mb.role <> 'excluded'
                 WHERE s.snapshot_type = 'funding'),
               (SELECT COUNT(DISTINCT i.brand_id)
                  FROM bw_vendor_identifiers i
                  JOIN bw_market_brands mb ON mb.brand_id = i.brand_id
                                           AND mb.market_id = :m
                                           AND mb.role <> 'excluded'
                 WHERE i.kind = 'crunchbase_url' AND i.valid_to IS NULL)
    """), {"m": market_id}).fetchone()

    mom = funding_momentum(conn, market_id)

    return {
        "raised": most_raised(conn, market_id),
        "stages": stages,
        "momentum": momentum,
        "shared_investors": investors,
        "shared_investors_total": investors_total,
        "by_month": mom["by_month"],
        "momentum_events": mom["momentum_events"],
        # Score jumps that are Crunchbase's data changing, not the company.
        "data_changes": mom["data_changes"],
        "coverage": _coverage(read or 0, with_url or 0,
                              "vendors with a Crunchbase page have been read"),
    }


def most_raised(conn, market_id: int, *, limit: int = 10) -> Dict[str, Any]:
    """Vendors ranked by disclosed total funding, large incumbents left out.

    The total is ``funding_baseline.total_musd``, the figure we keep up to date
    by hand. ``metrics.total_funding_musd`` is the original workbook import and
    is missing for vendors added or corrected since. An incumbent's total
    (Arctic Wolf's $900M, Torq's $332M) is a different kind of company's, so it
    is counted under ``incumbents_left_out`` instead of topping the ranking.
    Acquired vendors are left out too, as in every other vendor count.
    """
    from app.services.market_publish import is_unranked, not_incumbent

    rows = [dict(r) for r in conn.execute(text(f"""
        SELECT b.id AS brand_id, b.display_name AS vendor,
               NULLIF(mb.baseline->'funding_baseline'->>'total_musd', '')::numeric
                   AS total_musd,
               mb.baseline->'funding_baseline'->>'status' AS status,
               {not_incumbent("mb")} AS eligible_size
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m AND mb.role <> 'excluded'
          AND NOT {is_unranked("mb")}
    """), {"m": market_id}).mappings().all()]

    eligible = [r for r in rows if r["eligible_size"]]
    disclosed = sorted(
        ({"brand_id": r["brand_id"], "vendor": r["vendor"],
          "total_musd": float(r["total_musd"])}
         for r in eligible if r["total_musd"] is not None),
        key=lambda r: (-r["total_musd"], r["vendor"]))
    amounts = sorted(r["total_musd"] for r in disclosed)
    median = None
    if amounts:
        mid = len(amounts) // 2
        median = (amounts[mid] if len(amounts) % 2
                  else (amounts[mid - 1] + amounts[mid]) / 2)
    no_amount = [r for r in eligible if r["total_musd"] is None]
    return {
        "top": disclosed[:limit],
        "median_musd": median,
        "eligible": len(eligible),
        "disclosed": len(disclosed),
        # Undisclosed and bootstrapped are answers; no status is a gap in our data.
        "declared_no_amount": sum(1 for r in no_amount if (r["status"] or "").strip()),
        "not_found": sum(1 for r in no_amount if not (r["status"] or "").strip()),
        "incumbents_left_out": len(rows) - len(eligible),
        "coverage": _coverage(len(disclosed), len(eligible),
                              "vendors have a disclosed total"),
    }


def funding_momentum(conn, market_id: int, *, months: int = 12) -> Dict[str, Any]:
    """Market-wide funding-score history: a monthly as-of level, and real moves.

    growth_score/heat_score/cb_rank are Crunchbase's own point-in-time
    scores, read at most weekly (app/tasks/market_monitor.py) and only
    written as a new snapshot row when the value actually changed. by_month
    is therefore a step function (last-observation-carried-forward, same
    approach as market_publish.headcount_trend) — label it "as of" in the
    UI, not "trend": most months repeat the prior reading, since PitchBook
    and ZoomInfo (snapshot_type='firmographic') are manual-only and never
    contribute here. momentum_events is where the real signal is: only the
    vendor snapshots where a score genuinely moved from the one before it.

    data_changes holds the moves that are not a trend: a reading of a
    different Crunchbase profile, or a jump of SCORE_JUMP_DATA_CHANGE points
    or more with no new funding round beside it. Readers must not present
    these as growth or decline (see _score_data_change).
    """
    # bw_vendor_snapshots cannot predate bw_market_brands, which is created
    # with the market — see market_publish.headcount_trend for the same fix
    # and the reasoning. Without this, a young market's by_month asks for
    # months that structurally could never have a reading.
    market_created = conn.execute(text(
        "SELECT created_at FROM bw_markets WHERE id = :m"),
        {"m": market_id}).scalar() or "1970-01-01"
    by_month = [dict(r) for r in conn.execute(text("""
        WITH months AS (
            SELECT generate_series(
                GREATEST(date_trunc('month', now() - (:months || ' months')::interval),
                         date_trunc('month', CAST(:market_created AS timestamptz))),
                date_trunc('month', now()), '1 month'::interval) AS month_start
        ),
        vendors AS (
            SELECT b.id AS brand_id
            FROM bw_market_brands mb JOIN bw_brands b ON b.id = mb.brand_id
            WHERE mb.market_id = :m AND mb.role <> 'excluded'
        ),
        asof AS (
            SELECT mo.month_start, v.brand_id, s.growth_score, s.heat_score, s.cb_rank
            FROM months mo CROSS JOIN vendors v
            LEFT JOIN LATERAL (
                SELECT (data->>'growth_score')::numeric AS growth_score,
                       (data->>'heat_score')::numeric AS heat_score,
                       (data->>'cb_rank')::numeric AS cb_rank
                FROM bw_vendor_snapshots
                WHERE brand_id = v.brand_id AND snapshot_type = 'funding'
                  AND observed_at <= mo.month_start + interval '1 month'
                ORDER BY observed_at DESC LIMIT 1
            ) s ON TRUE
        )
        SELECT TO_CHAR(month_start, 'YYYY-MM-DD') AS month,
               COUNT(*) FILTER (WHERE heat_score IS NOT NULL) AS n_vendors,
               AVG(heat_score) AS avg_heat_score,
               AVG(growth_score) AS avg_growth_score,
               AVG(cb_rank) AS avg_cb_rank
        FROM asof GROUP BY month_start ORDER BY month_start
    """), {"m": market_id, "months": months,
           "market_created": market_created}).mappings().all()]
    for row in by_month:
        for key in ("avg_heat_score", "avg_growth_score", "avg_cb_rank"):
            row[key] = round(float(row[key]), 1) if row[key] is not None else None

    momentum_events = [dict(r) for r in conn.execute(text("""
        WITH ordered AS (
            SELECT s.brand_id, b.display_name AS vendor, s.observed_at,
                   (s.data->>'heat_score')::numeric AS heat_score,
                   (s.data->>'growth_score')::numeric AS growth_score,
                   LAG((s.data->>'heat_score')::numeric) OVER w AS prev_heat,
                   LAG((s.data->>'growth_score')::numeric) OVER w AS prev_growth,
                   LAG(s.observed_at) OVER w AS prev_observed_at,
                   s.data->>'name' AS cb_name,
                   LAG(s.data->>'name') OVER w AS prev_cb_name,
                   s.data->>'crunchbase_id' AS cb_id,
                   LAG(s.data->>'crunchbase_id') OVER w AS prev_cb_id,
                   CONCAT_WS('|', s.data->>'num_funding_rounds',
                             s.data->>'last_funding_type') AS cb_round,
                   LAG(CONCAT_WS('|', s.data->>'num_funding_rounds',
                                 s.data->>'last_funding_type')) OVER w
                       AS prev_cb_round
            FROM bw_vendor_snapshots s
            JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                                     AND mb.market_id = :m AND mb.role <> 'excluded'
            JOIN bw_brands b ON b.id = s.brand_id
            WHERE s.snapshot_type = 'funding'
            WINDOW w AS (PARTITION BY s.brand_id ORDER BY s.observed_at)
        )
        SELECT vendor, observed_at, prev_observed_at,
               heat_score - prev_heat AS heat_delta,
               growth_score - prev_growth AS growth_delta,
               COALESCE(cb_name, '') <> COALESCE(prev_cb_name, '')
                   OR COALESCE(cb_id, '') <> COALESCE(prev_cb_id, '')
                   AS profile_changed,
               cb_round IS DISTINCT FROM prev_cb_round AS round_changed
        FROM ordered
        WHERE prev_heat IS NOT NULL
          AND (heat_score IS DISTINCT FROM prev_heat
               OR growth_score IS DISTINCT FROM prev_growth)
        ORDER BY observed_at DESC LIMIT 50
    """), {"m": market_id}).mappings().all()]
    for row in momentum_events:
        row["observed_at"] = (row["observed_at"].isoformat()
                               if row["observed_at"] else None)
        row["prev_observed_at"] = (row["prev_observed_at"].isoformat()
                                    if row["prev_observed_at"] else None)
        row["heat_delta"] = (round(float(row["heat_delta"]), 1)
                              if row["heat_delta"] is not None else None)
        row["growth_delta"] = (round(float(row["growth_delta"]), 1)
                                if row["growth_delta"] is not None else None)

    data_changes = []
    for row in momentum_events:
        reason = _score_data_change(row)
        row.pop("profile_changed", None)
        row.pop("round_changed", None)
        if reason:
            row["reason"] = reason
            data_changes.append(row)
    momentum_events = [r for r in momentum_events if "reason" not in r]

    return {"by_month": by_month, "momentum_events": momentum_events,
            "data_changes": data_changes}


# A one-reading move this large is a change in Crunchbase's data, not in the
# company. On AI in the SOC (540 week-to-week moves to 4 Nov 2026) the median is
# 1 point and 99 in 100 are under 24; the four of 40 or more came with no new
# round, and one (Artemis Security, growth 20 -> 91 on 1 Nov) followed a single
# press release while the other 77 vendors read that day moved 2 on average.
SCORE_JUMP_DATA_CHANGE = 40


def _score_data_change(row: Dict[str, Any]) -> Optional[str]:
    """Why a Crunchbase score move is a data change, or None if it is a move.

    Two readings of two different Crunchbase entities are not a change.
    "Andesite" (heat 89) followed by "Andesite AI" (heat 5) read as
    attention falling 84 points, when the lookup had resolved to a different
    profile. A jump of SCORE_JUMP_DATA_CHANGE or more counts as a move only
    when a new funding round arrived in the same reading.
    """
    if row.get("profile_changed"):
        return "different Crunchbase profile"
    if row.get("round_changed"):
        return None
    jump = max(abs(row.get("growth_delta") or 0), abs(row.get("heat_delta") or 0))
    if jump >= SCORE_JUMP_DATA_CHANGE:
        return (f"score moved {jump:g} points in one reading with no new "
                "funding round")
    return None


# ---------------------------------------------------------------------------
# 4. Hiring posture
# ---------------------------------------------------------------------------

# Job functions collapse into these. LinkedIn's own labels are inconsistent —
# "Information Technology" and "Engineering and Information Technology" are the
# same thing for this purpose — and leaving them apart splits a small sample
# into an unreadable one.
_FUNCTION_GROUPS = (
    # First, so "Health Care Provider and Other" is clinical, not other. The
    # groups below were written for the security market; on Oviva, 36 of 40
    # roles were LinkedIn's "Health Care Provider" and all read as "other".
    ("clinical", ("health care", "healthcare", "medical", "clinical",
                  "nursing", "pharma", "pharmacy", "pharmacist")),
    ("engineering", ("engineering", "information technology", "research",
                     "product development", "r&d", "software")),
    ("sales", ("sales", "business development")),
    ("marketing", ("marketing", "product management", "product")),
    ("operations", ("management", "manufacturing", "administrative",
                    "human resources", "finance", "operations")),
)


def _group_function(label: Optional[str]) -> str:
    text_label = (label or "").strip().lower()
    if not text_label:
        return "not stated"
    for name, needles in _FUNCTION_GROUPS:
        if any(n in text_label for n in needles):
            return name
    return "other"


# A title that names the role outright beats the department. Method Security
# files its software and security engineers under "Product Development" and its
# forward deployed engineer under "Business Development", so the department
# alone counted them as marketing and sales (4 Nov 2026). Sales engineers are
# pre-sales staff and count as sales wherever the board files them: LinkedIn
# put 7AI's under "Sales" and D3 Security's under "Engineering".
_PRESALES_TITLE = re.compile(
    r"\b(?:sales|solutions?|pre-?sales|channel|customer) engineer|sales engineering"
    r"|solutions? architect|\bpre-?sales\b", re.I)
_ENGINEERING_TITLE = re.compile(
    r"\bengineer(?:s|ing)?\b|\bdeveloper\b|\bscientist\b|\bprogrammer\b"
    r"|\bdevops\b|\bSRE\b|\barchitect\b|\bresearcher\b", re.I)


_NOT_ENGINEERING_TITLE = re.compile(r"recruit|talent|marketing|account executive", re.I)


def _group_title(title: Optional[str]) -> Optional[str]:
    t = title or ""
    if _PRESALES_TITLE.search(t):
        return "sales"
    if _ENGINEERING_TITLE.search(t) and not _NOT_ENGINEERING_TITLE.search(t):
        return "engineering"
    return None


def _group_listing(row: Dict[str, Any]) -> str:
    """The group for one listing: the board's own department first, then the
    collector's reading of the title when the department is a word no group
    knows.

    ATS boards name departments in their own words, and the department wins
    over the title in ``market_lists.jobs``. 7AI files its engineers under
    "R&D" and TENEX.AI under "FDE", neither matches a group, so all eleven of
    7AI's engineering roles counted as "other" (4 Nov 2026). The ATS collector
    already reads the title into ``function_hint`` for this case.
    """
    by_title = _group_title(row.get("title"))
    if by_title:
        return by_title
    group = _group_function(row.get("function"))
    if group == "other":
        hint = _group_function(row.get("function_hint"))
        if hint != "not stated":
            group = hint
    return group


# Job locations arrive as free text — "Tel Aviv District, Israel", "Paris,
# Île-de-France, France", or bare "United States". The country is the last
# comma-separated part, which holds for every shape seen so far, and anything
# unrecognised keeps its own text rather than being bucketed into "other".
_REGIONS = {
    "united states": "North America", "usa": "North America",
    "canada": "North America", "mexico": "North America",
    "united kingdom": "Europe", "ireland": "Europe", "france": "Europe",
    "germany": "Europe", "spain": "Europe", "netherlands": "Europe",
    "italy": "Europe", "poland": "Europe", "sweden": "Europe",
    "switzerland": "Europe", "portugal": "Europe", "belgium": "Europe",
    "israel": "Middle East", "united arab emirates": "Middle East",
    "saudi arabia": "Middle East", "qatar": "Middle East",
    "india": "Asia Pacific", "singapore": "Asia Pacific",
    "australia": "Asia Pacific", "japan": "Asia Pacific",
    "remote": "Remote",
}


# US postings often stop at the state — "Boston, MA", "McLean, VA" — with no
# country at all, so the last comma-separated part is a state code and taking
# it as the country produced a region called "MA".
_US_STATES = {
    "al", "ak", "az", "ar", "ca", "co", "ct", "de", "fl", "ga", "hi", "id",
    "il", "in", "ia", "ks", "ky", "la", "me", "md", "ma", "mi", "mn", "ms",
    "mo", "mt", "ne", "nv", "nh", "nj", "nm", "ny", "nc", "nd", "oh", "ok",
    "or", "pa", "ri", "sc", "sd", "tn", "tx", "ut", "vt", "va", "wa", "wv",
    "wi", "wy", "dc",
}


def _country_of(location: Optional[str]) -> str:
    text_value = (location or "").strip()
    if not text_value:
        return "not stated"
    tail = text_value.split(",")[-1].strip()
    if tail.lower() in _US_STATES:
        return "United States"
    return tail or "not stated"


def _region_of(country: str) -> str:
    return _REGIONS.get(country.strip().lower(), country or "not stated")


# Job titles carry a location, a seniority and a team in one string —
# "Enterprise Account Executive - Boston", "Sales Engineer - Chicago",
# "Security Analyst - Tier 2". Counting them raw gives a list where every entry
# appears once and nothing can be seen. These patterns reduce a title to the
# role it is, in the order they should be tested: the first match wins, so
# "Sales Engineer" must be checked before the broader "Engineer".
_ROLE_PATTERNS = (
    ("Account Executive", ("account executive", "account exec")),
    ("Sales Engineer", ("sales engineer", "solutions engineer",
                        "solution engineer", "sales development",
                        "channel sales")),
    ("Security Engineer", ("security engineer", "detection engineer")),
    ("Security Analyst", ("security analyst", "soc analyst", "threat analyst")),
    ("Security Researcher", ("security researcher", "threat researcher",
                             "research engineer")),
    ("AI / ML Engineer", ("ai engineer", "ml engineer", "machine learning")),
    ("Software Engineer", ("software engineer", "backend", "frontend",
                           "full stack", "fullstack", "platform engineer",
                           "forward deployed")),
    ("Product Manager", ("product manager", "product management")),
    ("Marketing", ("marketer", "marketing", "demand generation", "content")),
    ("Revenue / Ops", ("revenue operations", "sales operations",
                       "business operations", "legal operations",
                       "operations manager", "finance")),
    ("Customer Success", ("customer success", "solutions architect",
                          "technical account")),
    ("Leadership", ("chief ", "vp ", "vice president", "head of", "director")),
)


def _role_of(title: Optional[str]) -> str:
    """The role a job title describes, with its location and tier removed."""
    text_value = (title or "").strip().lower()
    if not text_value:
        return "not stated"
    for label, needles in _ROLE_PATTERNS:
        if any(n in text_value for n in needles):
            return label
    # Nothing matched. Keep the title's own words up to the first separator,
    # so an unrecognised role reads as itself rather than as "other".
    head = re.split(r"[-–(,]", title.strip())[0].strip()
    return head[:40] or "not stated"


#: A large incumbent's open roles are a whole company's (Leidos, CrowdStrike,
#: WeightWatchers), so market-wide hiring figures leave it out, as the size
#: figures already did (docs/MARKET_ADD_VENDOR_CHECKLIST.md). A single
#: vendor's own list still shows its listings.
_NOT_INCUMBENT_MB = ("NOT EXISTS (SELECT 1 FROM bw_market_vendor_controls vc"
                     " WHERE vc.market_id = mb.market_id AND vc.brand_id = mb.brand_id"
                     " AND vc.status = 'incumbent')")


#: The statuses ``market_lists.jobs`` gives a listing a recent run still saw.
_OPEN_STATUSES = ("currently_observed", "newly_observed")


def open_listings(conn, market_id: int, brand_id: Optional[int] = None, *,
                  days: Optional[int] = None) -> List[Dict[str, Any]]:
    """Job listings open as far as we can tell: present in the latest run
    that fully covered the vendor, or, where no run can say yet, first seen
    within ``days`` (default 30).

    This used to filter snapshots on ``observed_at``. An unchanged listing
    writes no new snapshot, so that date is when we first saw a listing, not
    when we last saw it open: the 7-day page counted the roles that appeared
    that week (115) and called them open roles, and a role open since
    September dropped out of the count. The runs record what they saw
    (``market_collect.record_run_coverage``), and ``market_lists.jobs`` reads
    that, so the count and the list behind it now agree.

    Market-wide, large incumbents are left out, as ``market_lists.jobs``
    does: their hundreds of openings would swamp the specialists'.
    """
    from app.services import market_lists as ml

    rows = ml.jobs(conn, market_id, brand_id=brand_id, page_size=1,
                   include_all=True).get("_all") or []
    since = _iso_days_ago(days or 30)
    out = []
    for r in rows:
        first = r.get("first_seen")
        first_iso = first.strftime("%Y-%m-%dT%H:%M:%S") if hasattr(first, "strftime") \
            else str(first or "")
        if r["status"] in _OPEN_STATUSES or (
                r["status"] == "first_observation" and first_iso >= since):
            out.append(r)
    return out


def hiring(conn, market_id: int, *, days: Optional[int] = None) -> Dict[str, Any]:
    """What the market is hiring for, grouped and per vendor.

    Engineering-heavy against sales-heavy hiring is the cheapest read available
    on whether a vendor is still building or has started selling. It is also
    the thinnest analysis here — job listings exist for a handful of vendors —
    so the coverage figure is the first thing a reader should see.

    Counts the listings open now (``open_listings``). ``days`` only decides
    how far back a listing no run has confirmed yet may have been first seen.
    """
    rows = open_listings(conn, market_id, days=days)

    by_function: Dict[str, int] = {}
    by_role: Dict[str, int] = {}
    by_seniority: Dict[str, int] = {}
    by_country: Dict[str, int] = {}
    by_region: Dict[str, int] = {}
    # Function against region, which is the cross-cut that says something:
    # engineering in one place and sales in another is a company expanding, not
    # a company hiring.
    function_by_region: Dict[str, Dict[str, int]] = {}
    per_vendor: Dict[int, Dict[str, Any]] = {}
    for row in rows:
        group = _group_listing(row)
        by_function[group] = by_function.get(group, 0) + 1
        role = _role_of(row.get("title"))
        by_role[role] = by_role.get(role, 0) + 1
        level = (row["seniority"] or "not stated").strip() or "not stated"
        by_seniority[level] = by_seniority.get(level, 0) + 1
        country = _country_of(row.get("location"))
        region = _region_of(country)
        by_country[country] = by_country.get(country, 0) + 1
        by_region[region] = by_region.get(region, 0) + 1
        function_by_region.setdefault(region, {})
        function_by_region[region][group] = \
            function_by_region[region].get(group, 0) + 1
        entry = per_vendor.setdefault(row["brand_id"], {
            "brand_id": row["brand_id"], "vendor": row["vendor"],
            "openings": 0, "engineering": 0, "sales": 0,
            # Every function and role for this vendor, so a row can be expanded
            # rather than only counted.
            "by_function": {}, "by_role": {},
        })
        entry["openings"] += 1
        if group in ("engineering", "sales"):
            entry[group] += 1
        entry["by_function"][group] = entry["by_function"].get(group, 0) + 1
        entry["by_role"][role] = entry["by_role"].get(role, 0) + 1

    from app.services.market_publish import is_unranked
    # Acquired vendors are no longer independent, so not in scope.
    in_scope = conn.execute(text(f"""
        SELECT COUNT(*) FROM bw_market_brands mb
        WHERE market_id = :m AND role <> 'excluded'
          AND NOT {is_unranked("mb")}
    """), {"m": market_id}).scalar() or 0

    return {
        "openings": len(rows),
        "by_function": [{"function": k, "openings": v}
                        for k, v in sorted(by_function.items(),
                                           key=lambda kv: -kv[1])],
        "by_role": [{"role": k, "openings": v}
                    for k, v in sorted(by_role.items(),
                                       key=lambda kv: (-kv[1], kv[0]))],
        "by_seniority": [{"seniority": k, "openings": v}
                         for k, v in sorted(by_seniority.items(),
                                            key=lambda kv: -kv[1])],
        "by_country": [{"country": k, "openings": v}
                       for k, v in sorted(by_country.items(),
                                          key=lambda kv: -kv[1])],
        "by_region": [{"region": k, "openings": v}
                      for k, v in sorted(by_region.items(),
                                         key=lambda kv: -kv[1])],
        "function_by_region": [
            {"region": region, **counts}
            for region, counts in sorted(function_by_region.items(),
                                         key=lambda kv: -sum(kv[1].values()))],
        "by_vendor": sorted(per_vendor.values(),
                            key=lambda v: -v["openings"]),
        "coverage": _coverage(len(per_vendor), in_scope,
                              "vendors have public job listings"),
    }


_DAYS_AWARE = {"signal_noise", "hiring", "share_of_voice",
               "material_developments", "observation"}


def run(conn, market_id: int, name: str, *, days: Optional[int] = None
       ) -> Dict[str, Any]:
    """Dispatch by name. Raises ValueError on an unknown analysis.

    ``days`` only reaches the analyses that have a real "in this period"
    meaning (see ``_DAYS_AWARE``) — formation (founding years) and funding
    (current stage mix, investor overlap) describe the market's present
    state, not activity in a window, so a period filter would not mean
    anything there and is silently ignored.
    """
    fn = {"formation": formation, "signal_noise": signal_noise,
          "funding": funding, "hiring": hiring,
          "share_of_voice": share_of_voice,
          # Not in ANALYSES: the Analysis view and the export bundle list
          # that tuple, and these two are the report's lead rather than a
          # panel. Reachable by name through the same endpoint.
          "material_developments": material_developments,
          "observation": vendor_observation}.get(name)
    if not fn:
        raise ValueError(f"unknown analysis: {name}")
    if name in _DAYS_AWARE:
        return fn(conn, market_id, days=days)
    return fn(conn, market_id)


# ---------------------------------------------------------------------------
# Drilldown — the vendors behind a number
# ---------------------------------------------------------------------------
#
# Every figure on the overview was a dead end. "62 vendors with no signal" is
# the most interesting number on that page and there was no way to see which
# 62. These are the sets behind the figures, named so a link can carry one.

# "The vendor is actually speaking", as SQL. Defined in market_corpus so this
# module and the entity layer cannot drift apart on what an owned post is.
_OWN_VOICE = own_voice_sql("a")


def consistent_voice_min_posts() -> int:
    """Relevant posts before an account counts as a voice rather than a post.

    One post is a post. Ranking a list by engagement and calling it "top
    voices" put 81 single-post accounts of this market's 87 above the one
    account that posted nine times, which inverts the question being asked:
    who is driving this conversation, not which single post did numbers.

    Configurable because three is a judgement, not a measurement.
    """
    try:
        return max(1, int(os.getenv("MARKET_CONSISTENT_VOICE_MIN_POSTS", "3")))
    except ValueError:
        return 3


DRILLDOWNS = ("quiet", "watched", "paused", "observed", "unobserved",
              "disclosed", "undisclosed", "no_linkedin", "posting", "hiring")


def drilldown(conn, market_id: int, name: str) -> Dict[str, Any]:
    """The vendors behind one overview figure.

    Returns the same shape whatever the filter, so the UI renders one table.
    """
    where = {
        "quiet": """NOT EXISTS (SELECT 1 FROM bw_article_categories bac
                                WHERE bac.brand_id = b.id)
                    AND NOT EXISTS (SELECT 1 FROM bw_vendor_snapshots s
                                    WHERE s.brand_id = b.id
                                      AND s.snapshot_type = 'job_posting')""",
        "watched": "mb.collection_enabled",
        "paused": "NOT mb.collection_enabled",
        "observed": """EXISTS (SELECT 1 FROM bw_vendor_snapshots s
                               WHERE s.brand_id = b.id)""",
        "unobserved": """NOT EXISTS (SELECT 1 FROM bw_vendor_snapshots s
                                     WHERE s.brand_id = b.id)""",
        "disclosed":
            "mb.baseline->'funding_baseline'->>'status' = 'Disclosed'",
        "undisclosed":
            "COALESCE(mb.baseline->'funding_baseline'->>'status','') "
            "<> 'Disclosed'",
        "no_linkedin": """NOT EXISTS (SELECT 1 FROM bw_vendor_identifiers i
                                      WHERE i.brand_id = b.id
                                        AND i.kind = 'linkedin_company_url'
                                        AND i.valid_to IS NULL)""",
        "posting": """EXISTS (SELECT 1 FROM bw_market_articles ma
                              JOIN bw_article_categories bac
                                   ON bac.article_uri = ma.article_uri
                              WHERE bac.brand_id = b.id
                                AND ma.review_verdict = 'signal')""",
        "hiring": """EXISTS (SELECT 1 FROM bw_vendor_snapshots s
                             WHERE s.brand_id = b.id
                               AND s.snapshot_type = 'job_posting')""",
    }.get(name)
    if not where:
        raise ValueError(f"unknown drilldown: {name}")

    rows = [dict(r) for r in conn.execute(text(f"""
        SELECT b.id AS brand_id, b.display_name AS vendor,
               mb.role, mb.collection_enabled,
               mb.baseline->>'hq_country' AS country,
               mb.baseline->>'founded_year' AS founded,
               mb.baseline->'funding_baseline'->>'status' AS funding_status,
               (mb.baseline->'funding_baseline'->>'total_musd')::numeric AS musd,
               -- A zero here is a blank cell in the imported workbook, not
               -- a company with no staff, so it reads as unknown. The
               -- observation path already drops these (see
               -- entity_observations._map_workbook_metric); this is the
               -- legacy baseline read catching up.
               NULLIF((mb.baseline->'metrics'->>'employee_count')::numeric, 0)
                   AS staff,
               (SELECT COUNT(DISTINCT ma.article_uri)
                  FROM bw_market_articles ma
                  JOIN bw_article_categories bac
                       ON bac.article_uri = ma.article_uri
                 WHERE bac.brand_id = b.id
                   AND ma.review_verdict = 'signal') AS announcements,
               -- DISTINCT on the provider's own id, to match job_postings()
               -- below. A posting seen twice is one opening; counting rows
               -- made this number drift away from the list it drills into as
               -- soon as a source re-observed anything.
               (SELECT COUNT(DISTINCT s.provider_item_id)
                  FROM bw_vendor_snapshots s
                 WHERE s.brand_id = b.id
                   AND s.snapshot_type = 'job_posting') AS openings
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m AND mb.role <> 'excluded' AND ({where})
        ORDER BY b.display_name
    """), {"m": market_id}).mappings().all()]
    for row in rows:
        for key in ("musd", "staff"):
            if row[key] is not None:
                row[key] = float(row[key])

    return {"drilldown": name, "vendors": rows, "count": len(rows)}


def job_postings(conn, market_id: int,
                 brand_id: Optional[int] = None, *,
                 days: Optional[int] = None) -> List[Dict[str, Any]]:
    """The job listings themselves, with their URLs: the open listings the
    hiring count is made of (``open_listings``), so a list shown under a count
    of open roles is the roles that count is made of.
    """
    rows = open_listings(conn, market_id, brand_id, days=days)
    for row in rows:
        row.setdefault("posted_date", row.get("posted_at"))
        row.setdefault("observed_at", row.get("last_seen"))
        row["function_group"] = _group_listing(row)
    rows.sort(key=lambda r: (r["vendor"], r["title"] or ""))
    return rows


# ---------------------------------------------------------------------------
# 5. Share of voice
# ---------------------------------------------------------------------------
#
# Who the market is talking about, and who is doing the talking. Two different
# questions that are easy to conflate:
#
#   share of voice — how much of the market's coverage mentions a vendor,
#                    counted separately for what the vendor said about itself
#                    and what everyone else said about it. Collapsing those
#                    lets a vendor buy its way up the table by posting.
#   top voice      — the accounts driving the conversation, which are mostly
#                    not vendors at all.

# Below this, a vendor's percentage of earned mentions is a percentage of
# almost nothing — 4 of 9 total reads as "44% share of voice" when it is four
# mentions. Same reasoning as MIN_POSTS_FOR_RATIO, sized for the denominator
# here rather than a per-vendor post count.
MIN_EARNED_FOR_SHARE = 20


def share_of_voice(conn, market_id: int, days: Optional[int] = None,
                   until_days_ago: Optional[int] = None) -> Dict[str, Any]:
    """Coverage per vendor, split by who produced it.

    ``until_days_ago`` closes the window at the top as well as the bottom, so
    the same function can answer for the period before this one. Without it a
    caller wanting "the previous 30 days" has to write the query again, and two
    copies of a window definition drift.
    """
    window = ""
    params: Dict[str, Any] = {"m": market_id}
    if days:
        window = ("AND COALESCE(a.publication_date, a.submission_date) >= :since")
        params["since"] = _iso_days_ago(days)
    if until_days_ago:
        window += (" AND COALESCE(a.publication_date, a.submission_date)"
                   " < :until")
        params["until"] = _iso_days_ago(until_days_ago)

    rows = [dict(r) for r in conn.execute(text(f"""
        WITH pb AS ({_POST_BRANDS})
        SELECT b.id AS brand_id, b.display_name AS vendor,
               COUNT(DISTINCT a.uri) FILTER (
                   WHERE COALESCE(a.bias_source,'') = 'vendor:linkedin'
                     AND {_OWN_VOICE}) AS own_posts,
               -- A reshare counts as neither. It is not the vendor speaking,
               -- and it is not somebody else covering the vendor either, so
               -- adding it to earned would be the same error the other way.
               COUNT(DISTINCT a.uri) FILTER (
                   WHERE COALESCE(a.bias_source,'') = 'vendor:linkedin'
                     AND NOT {_OWN_VOICE}) AS reshared,
               -- A post on the vendor's own site is the vendor speaking, the
               -- same as its LinkedIn. It carries no bias_source, so it used to
               -- fall through to earned: eleven of Dropzone AI's blog posts and
               -- one of Radiant Security's counted as third parties covering
               -- them, which was half this market's earned coverage.
               COUNT(DISTINCT a.uri) FILTER (
                   WHERE COALESCE(a.bias_source,'') <> 'vendor:linkedin'
                     AND {vendor_domain_sql("a", "pb")}) AS owned_web,
               COUNT(DISTINCT a.uri) FILTER (
                   WHERE {earned_sql("a", "pb")}) AS earned,
               COUNT(DISTINCT a.uri) AS total
        FROM pb
        JOIN articles a ON a.uri = pb.article_uri
        JOIN bw_brands b ON b.id = pb.brand_id
        JOIN bw_market_brands mb ON mb.brand_id = b.id AND mb.market_id = :m
                                 AND mb.role <> 'excluded'
        WHERE TRUE {window}
        GROUP BY 1, 2
        ORDER BY earned DESC, total DESC
    """), params).mappings().all()]

    # Engagement on a vendor's own posts. Volume alone says who shouts most;
    # reactions per post says whether anyone is listening, and the two often
    # disagree — the loudest account in a market is frequently the least heard.
    reach = {r[0]: r for r in conn.execute(text(f"""
        WITH pb AS ({_POST_BRANDS})
        SELECT pb.brand_id,
               SUM(COALESCE((a.social_meta->>'likes')::numeric, 0))
                 + SUM(COALESCE((a.social_meta->>'comments')::numeric, 0))
                 + SUM(COALESCE((a.social_meta->>'reposts')::numeric,
                                (a.social_meta->>'shares')::numeric, 0))
                   AS reactions,
               COUNT(*) FILTER (WHERE (a.social_meta IS NOT NULL AND a.social_meta::text <> 'null')) AS measured
        FROM pb
        JOIN articles a ON a.uri = pb.article_uri
        WHERE COALESCE(a.bias_source,'') = 'vendor:linkedin'
          AND {_OWN_VOICE} {window}
        GROUP BY 1
    """), params).fetchall()}

    # Earned attention, by channel, from the entity layer's resolved mentions.
    #
    # bw_entity_mentions already holds this — 1,933 rows across 53 brands, with
    # channel and platform kept separate exactly as they should be — and no
    # Market Monitor read path referenced it, while
    # ENTITY_INTELLIGENCE_MENTION_READ was on. So practitioner discussion of a
    # vendor was being resolved and then ignored: `earned` here counts 22
    # articles where the mentions table has 43 across news, Twitter, Bluesky,
    # Reddit and Glassdoor.
    #
    # Added beside `earned` rather than replacing it. `earned` comes from
    # bw_article_categories and existing callers compare against it; a number
    # that silently doubles is worse than two numbers whose sources are stated.
    mentions: Dict[int, Dict[str, Any]] = {}
    if entity_flags.mention_read():
        mwindow = ""
        if days:
            mwindow = ("AND COALESCE(a.publication_date, a.submission_date) "
                       ">= :since")
        for r in conn.execute(text(f"""
            SELECT m.brand_id, m.channel, m.platform,
                   COUNT(DISTINCT m.article_uri) AS items
              FROM bw_entity_mentions m
              JOIN bw_market_brands mb ON mb.brand_id = m.brand_id
                                       AND mb.market_id = :m
              JOIN articles a ON a.uri = m.article_uri
             WHERE mb.role <> 'excluded' {mwindow}
             GROUP BY 1, 2, 3
        """), params).mappings().all():
            # Keyed by (channel, platform) and split afterwards. Aggregating
            # platform independently mixed the vendor's own LinkedIn posts into
            # a platform breakdown labelled earned attention — 72 next to a
            # total of 13, which is not a rounding disagreement, it is two
            # different measures under one heading.
            bucket = mentions.setdefault(int(r["brand_id"]), {})
            key = (r["channel"] or "unknown", r["platform"])
            bucket[key] = bucket.get(key, 0) + int(r["items"])

    earned_total = sum(r["earned"] for r in rows) or 0
    own_total = sum(r["own_posts"] for r in rows) or 0
    # A percentage of a handful of mentions turns noise into a ranking — a
    # vendor with 4 of 9 total mentions reads as "44% share" when it is really
    # "four mentions". reactions_per_post already gated on a per-row minimum;
    # this is the market-wide equivalent for the denominator itself.
    share_reliable = earned_total >= MIN_EARNED_FOR_SHARE
    for row in rows:
        # Owned social is the vendor's own channel and is already counted as
        # own_posts; including it here would double it under a different name.
        # Excluded from both breakdowns, not just the channel one.
        by_channel: Dict[str, int] = {}
        by_platform: Dict[str, int] = {}
        for (channel, platform), items in (
                mentions.get(row["brand_id"]) or {}).items():
            if channel == "owned_social":
                continue
            by_channel[channel] = by_channel.get(channel, 0) + items
            if platform:
                by_platform[platform] = by_platform.get(platform, 0) + items
        row["attention"] = {
            "by_channel": by_channel,
            "by_platform": by_platform,
            "total": sum(by_channel.values()),
        }
        hit = reach.get(row["brand_id"])
        row["reactions"] = int(hit[1] or 0) if hit else 0
        row["measured_posts"] = int(hit[2] or 0) if hit else 0
        # Per-post reach, only where enough posts were measured for an average
        # to mean anything.
        row["reactions_per_post"] = (
            round(row["reactions"] / row["measured_posts"], 1)
            if row["measured_posts"] >= 5 else None)
        # Share of *earned* coverage, not of everything. A vendor that posts a
        # hundred times has a hundred posts, not a hundred mentions.
        row["earned_share"] = (round(row["earned"] / earned_total, 4)
                               if share_reliable else None)
        row["own_share"] = (round(row["own_posts"] / own_total, 4)
                            if own_total else None)

    from app.services.market_publish import is_unranked
    # Acquired vendors are no longer independent, so not in scope.
    in_scope = conn.execute(text(f"""
        SELECT COUNT(*) FROM bw_market_brands mb
        WHERE market_id = :m AND role <> 'excluded'
          AND NOT {is_unranked("mb")}
    """), {"m": market_id}).scalar() or 0

    # Read once and reused by the quiet/unmeasured split and by the metric
    # block, so the two cannot disagree about whether this source worked.
    post_collection = mm.collection_state(conn, market_id,
                                          'linkedin_company_post')

    loudest = sorted((r for r in rows if r["own_posts"]),
                     key=lambda r: -r["own_posts"])[:10]

    # The actual quiet end of the market: vendors with zero own LinkedIn posts
    # in the window. `rows` only has vendors with at least one article (own or
    # earned) at all — a vendor with none never reaches it — so this reads the
    # full in-scope registry instead of deriving "quietest" from `loudest`
    # (the earlier version was `loudest[-10:]` reversed: the bottom of the top
    # ten, not the vendors that actually say nothing).
    # Silence is only silence if somebody listened. A vendor whose post
    # collection has never succeeded has no posts on file, so the query above
    # returned it as quiet — the dashboard accused 57 companies of saying
    # nothing when nothing had ever been collected from them. Quiet now
    # requires a successful run for that vendor; the rest are reported as
    # unmeasured, which is a different claim and an honest one.
    #
    # The gate is the per-vendor policy row, not the presence of posts. Reading
    # it from content would be circular: no posts is exactly the condition
    # under test.
    quiet_sql = f"""
        SELECT b.id AS brand_id, b.display_name AS vendor,
               p.last_success_at AS collected_at,
               -- All-time, deliberately unbounded by the selected window. A
               -- vendor quiet this month may have posted last month, and
               -- "last posted: never" when it posted in June is a lie the
               -- window would tell.
               (SELECT MAX(COALESCE(a.publication_date, a.submission_date))
                  FROM bw_article_categories bac
                  JOIN articles a ON a.uri = bac.article_uri
                 WHERE bac.brand_id = b.id
                   AND COALESCE(a.bias_source,'') = 'vendor:linkedin'
                   AND {_OWN_VOICE}) AS last_posted_at
        FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        LEFT JOIN bw_entity_source_policies p
               ON p.brand_id = b.id AND p.source = 'linkedin_company_post'
        WHERE mb.market_id = :m AND mb.role <> 'excluded'
          AND NOT EXISTS (
              SELECT 1 FROM bw_article_categories bac
              JOIN articles a ON a.uri = bac.article_uri
              WHERE bac.brand_id = b.id
                AND COALESCE(a.bias_source,'') = 'vendor:linkedin'
                AND {_OWN_VOICE}
                {window}
          )
          AND p.last_success_at IS {{null_test}}
        ORDER BY b.display_name
    """
    quietest = [dict(r) for r in conn.execute(
        text(quiet_sql.format(null_test="NOT NULL")),
        params).mappings().all()]
    # Not quiet and not loud: not measured. Kept as its own list so no caller
    # can accidentally fold it back into the quiet count.
    unmeasured = [dict(r) for r in conn.execute(
        text(quiet_sql.format(null_test="NULL")),
        params).mappings().all()]
    for row in quietest + unmeasured:
        row["posts_in_selected_window"] = 0
    quietest_total = len(quietest)
    unmeasured_total = len(unmeasured)

    return {
        "vendors": rows,
        "loudest": loudest,
        "quietest": quietest,
        "quietest_total": quietest_total,
        # Vendors we cannot describe either way. Separate from quiet by
        # design — see the comment on quiet_sql.
        "unmeasured": unmeasured,
        "unmeasured_total": unmeasured_total,
        "metric": mm.metric(
            "owned_post_volume",
            label="Posts the vendors published themselves",
            definition=(
                "Posts a vendor put out on its own LinkedIn account during the "
                "period. If a vendor reshared somebody else's post, we count "
                "that separately, because resharing is not the same as having "
                "something to say."),
            numerator="posts from the vendors' own LinkedIn accounts",
            denominator="vendors whose posts we managed to collect",
            window={"days": days},
            collection=post_collection,
            value=own_total,
            limitations=[
                "LinkedIn only. A vendor that is busy on another network "
                "will look quieter here than it is.",
                "We only started recording whether a post was a reshare "
                "part-way through. Older posts all count as the vendor's own.",
                "When we say somebody wrote about a vendor, we mean somebody "
                "other than the vendor. A post on the vendor's own site counts "
                "as the vendor talking, not as coverage of it.",
            ]),
        "reactions_total": sum(r["reactions"] for r in rows),
        "earned_total": earned_total,
        "earned_share_reliable": share_reliable,
        "min_earned_for_share": MIN_EARNED_FOR_SHARE,
        "own_total": own_total,
        "silent": sum(1 for r in rows if r["total"] == 0),
        "days": days,
        "coverage": _coverage(len([r for r in rows if r["total"]]), in_scope,
                              "vendors appear in any coverage"),
    }


def social_highlights(conn, market_id: int, days: Optional[int] = None,
                      limit: int = 3) -> List[Dict[str, Any]]:
    """The individual posts that travelled furthest, with what they said.

    ``top_voices`` ranks accounts. This ranks posts, because a quote is a post
    and not an account — the sidebar needs the sentence somebody wrote, not a
    handle and a total.

    Vendors' own LinkedIn posts are excluded on the same rule the rest of the
    report uses: a company promoting itself is volume, and this panel is about
    who else is talking.
    """
    window = ""
    # Over-fetch: the Jev check below turns some away.
    params: Dict[str, Any] = {"m": market_id, "lim": limit * 8}
    if days:
        window = "AND COALESCE(a.publication_date, a.submission_date) >= :since"
        params["since"] = _iso_days_ago(days)

    rows = [dict(r) for r in conn.execute(text(f"""
        SELECT a.uri, a.title, a.summary,
               a.social_meta->>'author' AS author,
               COALESCE(a.social_meta->>'platform',
                        SPLIT_PART(a.news_source, ':', 2),
                        a.news_source) AS platform,
               COALESCE((a.social_meta->>'likes')::numeric, 0)
                 + COALESCE((a.social_meta->>'comments')::numeric, 0)
                 + COALESCE((a.social_meta->>'reposts')::numeric,
                            (a.social_meta->>'shares')::numeric, 0)
                 AS engagement,
               COALESCE(a.publication_date, a.submission_date) AS published,
               ma.review_check
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        WHERE ma.market_id = :m
          AND COALESCE(ma.review_verdict, '') <> 'excluded'
          AND (a.social_meta IS NOT NULL AND a.social_meta::text <> 'null')
          AND a.social_meta->>'author' IS NOT NULL
          AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
          AND COALESCE(a.topic_alignment_score, 0) >= {MIN_SOCIAL_ALIGNMENT}
          {window}
        ORDER BY engagement DESC,
                 COALESCE(a.publication_date, a.submission_date) DESC
        LIMIT :lim
    """), params).mappings().all()]

    out: List[Dict[str, Any]] = []
    for row in rows:
        # The post's own words. Title first: for a social item the title is
        # usually the post, and the summary is a truncation of it.
        quote = (row.get("title") or row.get("summary") or "").strip()
        # A training log or a job hunt is not an outside voice on the market.
        if not quote or is_noise(f"{row.get('title') or ''} {row.get('summary') or ''}"):
            continue
        from app.services.market_post_review import social_passes
        if not social_passes(row):
            continue
        out.append({
            "uri": row["uri"],
            "author": row["author"],
            "platform": row["platform"],
            "engagement": int(row["engagement"] or 0),
            "published": row["published"],
            "quote": quote,
        })
        if len(out) >= limit:
            break
    return out


def top_voices(conn, market_id: int, days: Optional[int] = None,
               limit: int = 25) -> Dict[str, Any]:
    """The accounts posting about this market, vendor and otherwise.

    Read from ``articles.social_meta``, which carries the author for a
    practitioner post. A vendor's own LinkedIn post has no author of this kind
    — it is the company account — so those are counted separately rather than
    ranked against individuals.
    """
    window = ""
    params: Dict[str, Any] = {"m": market_id, "lim": limit}
    if days:
        window = "AND COALESCE(a.publication_date, a.submission_date) >= :since"
        params["since"] = _iso_days_ago(days)

    # Sorted and cut to `limit` by engagement, not post count — "top voices"
    # naming a table ordered by volume let a 9-post, 0-reaction account rank
    # first over a 1-post, 28-reaction one. engagement has to be computed and
    # sorted on here, in SQL, before LIMIT — doing it in Python after the fact
    # would only re-sort whichever `limit` accounts posts DESC happened to cut.
    voices = [dict(r) for r in conn.execute(text(f"""
        SELECT a.social_meta->>'author' AS author,
               COALESCE(a.social_meta->>'platform',
                        SPLIT_PART(a.news_source, ':', 2),
                        a.news_source) AS platform,
               COUNT(*) AS posts,
               SUM(COALESCE((a.social_meta->>'likes')::numeric, 0)) AS likes,
               SUM(COALESCE((a.social_meta->>'comments')::numeric, 0)) AS comments,
               SUM(COALESCE((a.social_meta->>'reposts')::numeric,
                            (a.social_meta->>'shares')::numeric, 0)) AS reposts,
               SUM(COALESCE((a.social_meta->>'likes')::numeric, 0))
                 + SUM(COALESCE((a.social_meta->>'comments')::numeric, 0))
                 + SUM(COALESCE((a.social_meta->>'reposts')::numeric,
                                (a.social_meta->>'shares')::numeric, 0))
                   AS engagement,
               MAX(COALESCE(a.publication_date, a.submission_date)) AS last_seen,
               -- The most recent post, so a row can be read at its source.
               (ARRAY_AGG(COALESCE(a.url, a.uri)
                          ORDER BY COALESCE(a.publication_date,
                                            a.submission_date) DESC))[1]
                   AS latest_url,
               (ARRAY_AGG(a.title
                          ORDER BY COALESCE(a.publication_date,
                                            a.submission_date) DESC))[1]
                   AS latest_title
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        WHERE ma.market_id = :m
          AND COALESCE(ma.review_verdict, '') <> 'excluded'
          AND (a.social_meta IS NOT NULL AND a.social_meta::text <> 'null')
          AND a.social_meta->>'author' IS NOT NULL
          AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
          AND COALESCE(a.topic_alignment_score, 0) >= {MIN_SOCIAL_ALIGNMENT}
          {window}
        GROUP BY 1, 2
        ORDER BY engagement DESC, posts DESC
        LIMIT :lim
    """), params).mappings().all()]
    for v in voices:
        for key in ("likes", "comments", "reposts"):
            v[key] = int(v[key] or 0)
        v["engagement"] = v["likes"] + v["comments"] + v["reposts"]
        v["profile_url"] = profile_url(v["platform"], v["author"])
        v["latest_post"] = {"url": v.pop("latest_url", None),
                            "title": v.pop("latest_title", None)}

    # How the whole population splits, not just the `limit` rows shown. A
    # table where every row says "1 post" needs the reader told whether that
    # is the table or the market.
    accounts_total, accounts_multi = conn.execute(text(f"""
        SELECT COUNT(*), COUNT(*) FILTER (WHERE posts > 1) FROM (
            SELECT a.social_meta->>'author', COUNT(*) AS posts
            FROM bw_market_articles ma
            JOIN articles a ON a.uri = ma.article_uri
            WHERE ma.market_id = :m
              AND COALESCE(ma.review_verdict, '') <> 'excluded'
              AND a.social_meta->>'author' IS NOT NULL
              AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
              AND COALESCE(a.topic_alignment_score, 0) >= {MIN_SOCIAL_ALIGNMENT}
              {window}
            GROUP BY 1) t
    """), {k: v for k, v in params.items() if k != "lim"}).fetchone()

    # The list has to include the accounts that keep posting even when their
    # reactions are low. The engagement LIMIT above cut them: on one market the
    # two accounts with three and four posts sat below twenty single posts
    # that each drew more reactions, and the report said no account posted
    # more than once or twice. So the repeat posters are fetched on their own
    # and added to the list where the cut dropped them.
    threshold = consistent_voice_min_posts()
    have = {(v["author"], v["platform"]) for v in voices}
    for r in conn.execute(text(f"""
        SELECT a.social_meta->>'author' AS author,
               COALESCE(a.social_meta->>'platform',
                        SPLIT_PART(a.news_source, ':', 2),
                        a.news_source) AS platform,
               COUNT(*) AS posts,
               SUM(COALESCE((a.social_meta->>'likes')::numeric, 0)) AS likes,
               SUM(COALESCE((a.social_meta->>'comments')::numeric, 0)) AS comments,
               SUM(COALESCE((a.social_meta->>'reposts')::numeric,
                            (a.social_meta->>'shares')::numeric, 0)) AS reposts,
               MAX(COALESCE(a.publication_date, a.submission_date)) AS last_seen,
               (ARRAY_AGG(COALESCE(a.url, a.uri)
                          ORDER BY COALESCE(a.publication_date,
                                            a.submission_date) DESC))[1]
                   AS latest_url,
               (ARRAY_AGG(a.title
                          ORDER BY COALESCE(a.publication_date,
                                            a.submission_date) DESC))[1]
                   AS latest_title
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        WHERE ma.market_id = :m
          AND COALESCE(ma.review_verdict, '') <> 'excluded'
          AND (a.social_meta IS NOT NULL AND a.social_meta::text <> 'null')
          AND a.social_meta->>'author' IS NOT NULL
          AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
          AND COALESCE(a.topic_alignment_score, 0) >= {MIN_SOCIAL_ALIGNMENT}
          {window}
        GROUP BY 1, 2
        HAVING COUNT(*) >= :threshold
        ORDER BY posts DESC, 4 DESC
        LIMIT :lim
    """), {**params, "threshold": threshold}).mappings().all():
        if (r["author"], r["platform"]) in have:
            continue
        v = dict(r)
        for key in ("likes", "comments", "reposts"):
            v[key] = int(v[key] or 0)
        v["engagement"] = v["likes"] + v["comments"] + v["reposts"]
        v["profile_url"] = profile_url(v["platform"], v["author"])
        v["latest_post"] = {"url": v.pop("latest_url", None),
                            "title": v.pop("latest_title", None)}
        voices.append(v)
        have.add((v["author"], v["platform"]))

    # Who each handle belongs to. Brand monitoring already keeps account
    # profiles in social_accounts — bio, reach, topics, brand-relative
    # sentiment, watchlist state — and Top Voices was listing handles beside
    # them without ever joining the two, so the same account was a stranger
    # here and a profile one screen away.
    #
    # Reports whether a profile exists; does not build one.
    # social_profile_service is explicit that profiles are built "ON-DEMAND
    # only (never bulk/auto) for cost", and this list is 87 accounts.
    # `handle_canonical` is returned so a caller can hand it straight to
    # /accounts/profile, which is keyed on (platform, handle_canonical).
    if voices:
        # Accounts are keyed on the profile service's canonical handle, so
        # "/u/name" from the Reddit RSS collector must become "name" here too,
        # or a profiled Reddit account reads as unprofiled.
        from app.services.social_profile_service import norm_handle

        def _canon(v):
            return (norm_handle(str(v["platform"]).lower(), str(v["author"])),
                    str(v["platform"]).lower())
        pairs = {_canon(v) for v in voices}
        accounts = {
            (r["handle_canonical"], r["platform"]): dict(r)
            for r in conn.execute(text("""
                SELECT platform, handle_canonical, id AS account_id, handle,
                       display_name, followers_count, summary,
                       EXISTS (SELECT 1 FROM market_follows mf
                                WHERE mf.market_id = :m
                                  AND mf.account_id = social_accounts.id) AS watchlisted,
                       tags, bio, profile_url, topics, verified, brand_context,
                       avatar_url, posts_count, last_profiled_at,
                       metadata->>'market_role' AS role,
                       metadata->>'audience_role' AS audience_role,
                       metadata->>'market_org' AS org,
                       last_profiled_at IS NOT NULL AS profiled
                  FROM social_accounts
                 WHERE (platform, handle_canonical) IN (
                     SELECT lower(p), lower(h) FROM UNNEST(:plats, :handles)
                          AS t(p, h))
            """), {"plats": [p for _, p in pairs],
                   "handles": [a for a, _ in pairs],
                   "m": market_id}).mappings().all()
        }
        for v in voices:
            hit = accounts.get(_canon(v))
            # Absent is a real answer: an author we have seen posting but never
            # registered as an account. Saying so beats an empty dict that
            # reads as "profiled, and empty".
            v["account"] = ({
                "account_id": hit["account_id"],
                "handle": hit["handle"],
                "handle_canonical": hit["handle_canonical"],
                "display_name": hit["display_name"],
                "followers": hit["followers_count"],
                "summary": hit["summary"],
                "bio": hit["bio"],
                "profile_url": hit["profile_url"],
                "watchlisted": bool(hit["watchlisted"]),
                "tags": hit["tags"] or [],
                "topics": hit["topics"] or [],
                "verified": bool(hit["verified"]),
                "posts_count": hit["posts_count"],
                "avatar_url": hit["avatar_url"],
                # The service stores it under the brand's name; for a market
                # it is the account's part in the market.
                "relation": hit["brand_context"],
                # "practitioner" is the profiler's catch-all for anyone in the
                # market's field: on oviva it covered 62 patients, 12
                # clinicians and 8 customers, and readers took it for
                # "clinician". The same profile read names the audience, so
                # that is the role shown; the raw reading stays in market_role.
                "role": (hit["audience_role"]
                         if hit["role"] == "practitioner"
                         and hit["audience_role"] not in (None, "", "unknown")
                         else hit["role"]),
                "market_role": hit["role"],
                "org": hit["org"],
                "last_profiled_at": (str(hit["last_profiled_at"])
                                     if hit["last_profiled_at"] else None),
                "profiled": bool(hit["profiled"]),
            } if hit else None)
            if v["account"] and v["account"].get("profile_url"):
                v["profile_url"] = v["account"]["profile_url"]

    # Vendors' own accounts stay on the list — a vendor posting about the
    # market is part of the conversation — but are tagged, so a reader does
    # not take a company's marketing for an outside voice. The tag comes from
    # the profile's role reading where there is one, and from the handle or
    # display name matching a tracked vendor where there is not.
    tracked = _tracked_vendor_names(conn, market_id)
    for v in voices:
        v["vendor_tag"] = _vendor_tag(v, tracked)

    # Which audience each account belongs to, for the accounts nobody has
    # profiled: the social evaluation names the author's role on every
    # on-brand post, and an account whose posts keep reading the same way
    # (patient, clinician, journalist ...) is that thing. A profiled account
    # answers from its profile instead. Absent when neither can say.
    if voices:
        try:
            from app.services.audience_voices import ROLE_LABELS, account_audiences
            aud = account_audiences(conn, {(str(v["platform"]).lower(),
                                            str(v["author"]).lower()) for v in voices})
            for v in voices:
                hit = aud.get((str(v["platform"]).lower(), str(v["author"]).lower()))
                v["audience"] = ({
                    "role": hit["role"],
                    "label": ROLE_LABELS.get(hit["role"], {}).get("label", hit["role"]),
                    "source": hit["source"],
                    "n": hit.get("n"),
                } if hit else None)
        except Exception as exc:  # noqa: BLE001 - the list stands without it
            logger.debug("top_voices: audience lookup failed: %s", exc)
            for v in voices:
                v.setdefault("audience", None)

    # What each account is actually talking about. A ranked list of handles
    # with no subject is a list of strangers — the useful question is who is
    # driving which conversation, and about whom.
    if voices:
        handles = [v["author"] for v in voices]
        subjects: Dict[str, Dict[str, Any]] = {
            h: {"terms": {}, "vendors": {}} for h in handles}

        for author, term in conn.execute(text(f"""
            SELECT a.social_meta->>'author' AS author, term
            FROM bw_market_articles ma
            JOIN articles a ON a.uri = ma.article_uri,
                 UNNEST(ma.matched_terms) AS term
            WHERE ma.market_id = :m
              AND COALESCE(ma.review_verdict, '') <> 'excluded'
              AND a.social_meta->>'author' = ANY(:handles)
              {window}
        """), {**params, "handles": handles}).fetchall():
            bucket = subjects.get(author)
            if bucket is not None:
                bucket["terms"][term] = bucket["terms"].get(term, 0) + 1

        for author, vendor in conn.execute(text(f"""
            SELECT a.social_meta->>'author' AS author, b.display_name
            FROM bw_market_articles ma
            JOIN articles a ON a.uri = ma.article_uri
            JOIN bw_article_categories bac ON bac.article_uri = a.uri
            JOIN bw_brands b ON b.id = bac.brand_id
            JOIN bw_market_brands mb ON mb.brand_id = b.id AND mb.market_id = :m
            WHERE ma.market_id = :m
              AND COALESCE(ma.review_verdict, '') <> 'excluded'
              AND a.social_meta->>'author' = ANY(:handles)
              {window}
        """), {**params, "handles": handles}).fetchall():
            bucket = subjects.get(author)
            if bucket is not None:
                bucket["vendors"][vendor] = bucket["vendors"].get(vendor, 0) + 1

        for v in voices:
            bucket = subjects.get(v["author"], {"terms": {}, "vendors": {}})
            v["terms"] = [{"term": t, "n": n} for t, n in
                          sorted(bucket["terms"].items(),
                                 key=lambda kv: (-kv[1], kv[0]))[:4]]
            v["vendors"] = [{"vendor": t, "n": n} for t, n in
                            sorted(bucket["vendors"].items(),
                                   key=lambda kv: (-kv[1], kv[0]))[:4]]

    total, with_author = conn.execute(text(f"""
        SELECT COUNT(*), COUNT(a.social_meta->>'author')
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        WHERE ma.market_id = :m
          AND COALESCE(ma.review_verdict, '') <> 'excluded'
          AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
          AND COALESCE(a.topic_alignment_score, 0) >= {MIN_SOCIAL_ALIGNMENT}
          AND (a.news_source = 'bluesky' OR a.news_source LIKE 'xpoz%')
          {window}
    """), params).fetchone()

    # Two different questions, split rather than blended. `voices` stays as it
    # was so existing callers keep working; it is the union, still engagement-
    # ranked.
    for v in voices:
        v["sample_of_one"] = int(v["posts"] or 0) <= 1

    # Who is actually driving the conversation: ranked by how much they say
    # first, because that is the claim the word "voice" makes.
    consistent = sorted(
        (v for v in voices if int(v["posts"] or 0) >= threshold),
        key=lambda v: (-int(v["posts"] or 0), -int(v["engagement"] or 0),
                       str(v.get("last_seen") or "")))
    # Individual posts that travelled, including from accounts with only one.
    # Legitimate, and not a voice.
    breakout = [v for v in voices if int(v["posts"] or 0) < threshold]

    return {
        "voices": voices,
        "consistent": consistent,
        "breakout": breakout,
        "consistent_min_posts": threshold,
        "accounts": int(accounts_total or 0),
        "accounts_multi_post": int(accounts_multi or 0),
        "profiled": sum(1 for v in voices
                        if (v.get("account") or {}).get("profiled")),
        "days": days,
        "coverage": _coverage(with_author or 0, total or 0,
                              "practitioner posts name an author"),
    }


def _norm_name(value: Optional[str]) -> str:
    return re.sub(r"[^a-z0-9]", "", (value or "").lower())


SOCIAL_IDENTIFIER_KIND = "social_account"


def _tracked_vendor_names(conn, market_id: int) -> Dict[str, Dict[str, Any]]:
    """normalised name or alias -> {brand_id, display}, for this market's
    vendors; plus, under ``"_linked"``, the social accounts already recorded
    on a vendor profile (``platform:handle`` -> brand_id)."""
    out: Dict[str, Any] = {}
    for brand_id, name, display in conn.execute(text("""
        SELECT b.id, b.name, b.display_name
          FROM bw_market_brands mb JOIN bw_brands b ON b.id = mb.brand_id
         WHERE mb.market_id = :m AND mb.role <> 'excluded'
        UNION
        SELECT b.id, vi.normalized_value, b.display_name
          FROM bw_vendor_identifiers vi
          JOIN bw_brands b ON b.id = vi.brand_id
          JOIN bw_market_brands mb ON mb.brand_id = b.id AND mb.market_id = :m
         WHERE vi.kind IN ('alias', 'former_name') AND vi.valid_to IS NULL
    """), {"m": market_id}).fetchall():
        for key in (name, display):
            k = _norm_name(key)
            if len(k) >= 4:
                out[k] = {"brand_id": brand_id, "display": display}
    out["_linked"] = {
        r[0]: r[1] for r in conn.execute(text("""
            SELECT vi.normalized_value, vi.brand_id
              FROM bw_vendor_identifiers vi
              JOIN bw_market_brands mb ON mb.brand_id = vi.brand_id
                   AND mb.market_id = :m
             WHERE vi.kind = :k AND vi.valid_to IS NULL
        """), {"m": market_id, "k": SOCIAL_IDENTIFIER_KIND}).fetchall()}
    return out


def social_identifier(platform: Optional[str], handle: Optional[str]) -> str:
    """The value recorded on a vendor profile for one of its social accounts."""
    return f"{(platform or '').lower()}:{(handle or '').strip().lstrip('@').lower()}"


def _vendor_tag(v: Dict[str, Any], tracked: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    acct = v.get("account") or {}
    role = acct.get("role")
    linked_to = (tracked.get("_linked") or {}).get(
        social_identifier(v.get("platform"), v.get("author")))
    names = {k: x for k, x in tracked.items() if k != "_linked"}

    def _tag(label: str, hit: Optional[Dict[str, Any]], org: Optional[str], source: str):
        return {"label": label,
                "org": hit["display"] if hit else org,
                "brand_id": hit["brand_id"] if hit else linked_to,
                "tracked": bool(hit or linked_to),
                # Recorded on the vendor's profile already (or just now).
                "linked": linked_to is not None,
                "source": source}

    if role in ("vendor", "vendor_staff"):
        org = acct.get("org")
        hit = names.get(_norm_name(org)) if org else None
        label = "vendor" if role == "vendor" else "vendor staff"
        # The company's own account carries its name in the handle or the
        # display name. A founder posting under their own name is the vendor
        # speaking, but not the vendor's account, and must not be recorded on
        # the vendor profile as one.
        if label == "vendor":
            org_key = _norm_name(hit["display"] if hit else org)
            carries = org_key and len(org_key) >= 4 and any(
                org_key in _norm_name(c) for c in (v.get("author"), acct.get("display_name")))
            if not carries:
                label = "vendor staff"
        return _tag(label, hit, org, "profile")
    if role:
        # The profile read the account and it is not a vendor. Trust it.
        return None
    for candidate in (v.get("author"), acct.get("display_name")):
        k = _norm_name(candidate)
        if not k:
            continue
        hit = names.get(k)
        if not hit:
            # "dropzoneai" for "Dropzone", "torq_io" for "Torq": the handle
            # begins with the vendor's name and adds a suffix.
            for key, x in names.items():
                if len(key) >= 5 and k.startswith(key) and len(k) - len(key) <= 4:
                    hit = x
                    break
        if hit:
            return _tag("vendor", hit, None, "name")
    return None


_PROFILE_URLS = {
    "twitter": "https://x.com/{h}",
    "x": "https://x.com/{h}",
    "bluesky": "https://bsky.app/profile/{h}",
    "reddit": "https://www.reddit.com/user/{h}",
    "tiktok": "https://www.tiktok.com/@{h}",
    "instagram": "https://www.instagram.com/{h}",
    "linkedin": "https://www.linkedin.com/in/{h}",
}


def profile_url(platform: Optional[str], handle: Optional[str]) -> Optional[str]:
    """Where the account lives on its platform, from the handle alone."""
    h = (handle or "").strip().lstrip("@")
    tpl = _PROFILE_URLS.get((platform or "").lower())
    if not h or not tpl or "/" in h or " " in h:
        return None
    return tpl.format(h=h)


# ---------------------------------------------------------------------------
# 6. Leaderboards — per-network rankings, and who joined
# ---------------------------------------------------------------------------

_PLATFORM_EXPR = ("COALESCE(a.social_meta->>'platform', "
                  "SPLIT_PART(a.news_source, ':', 2), a.news_source)")

# How many top entries a per-platform ranking keeps.
LEADERBOARD_LIMIT = 5


def network_leaderboard(conn, market_id: int, *, days: Optional[int] = None
                        ) -> Dict[str, Any]:
    """Per-platform rankings: who's discussed, whose posts spread, what's trending.

    Three different questions, kept separate rather than one blended score:

    - **most_discussed** — earned mentions only. A vendor's own post about
      itself is not evidence anyone else is discussing it; same owned/earned
      split ``share_of_voice()`` already draws, applied per platform.
    - **most_shared** / **top_posts** — any post, owned or earned. Virality
      does not care who posted it, and a vendor's own post going viral is
      itself the finding.

    LinkedIn is almost entirely vendor company posts in this schema (posts
    from practitioners rarely carry ``bias_source = 'vendor:linkedin'`` set
    to false there), so it can be strong on most_shared/top_posts and nearly
    empty on most_discussed — that split is real, not a bug.
    """
    window = ""
    params: Dict[str, Any] = {"m": market_id}
    if days:
        window = "AND COALESCE(a.publication_date, a.submission_date) >= :since"
        params["since"] = _iso_days_ago(days)

    discussed_rows = conn.execute(text(f"""
        WITH pb AS ({_POST_BRANDS})
        SELECT {_PLATFORM_EXPR} AS platform, b.display_name AS vendor,
               b.id AS brand_id, COUNT(DISTINCT a.uri) AS mentions
        FROM pb
        JOIN articles a ON a.uri = pb.article_uri
        JOIN bw_brands b ON b.id = pb.brand_id
        JOIN bw_market_brands mb ON mb.brand_id = b.id AND mb.market_id = :m
        WHERE COALESCE(a.bias_source, '') <> 'vendor:linkedin'
          AND (a.social_meta IS NOT NULL AND a.social_meta::text <> 'null')
          {window}
        GROUP BY 1, 2, 3
    """), params).mappings().all()

    shared_rows = conn.execute(text(f"""
        WITH pb AS ({_POST_BRANDS})
        SELECT {_PLATFORM_EXPR} AS platform, b.display_name AS vendor,
               b.id AS brand_id,
               SUM(COALESCE((a.social_meta->>'reposts')::numeric,
                            (a.social_meta->>'shares')::numeric, 0)) AS shares
        FROM pb
        JOIN articles a ON a.uri = pb.article_uri
        JOIN bw_brands b ON b.id = pb.brand_id
        JOIN bw_market_brands mb ON mb.brand_id = b.id AND mb.market_id = :m
        WHERE (a.social_meta IS NOT NULL AND a.social_meta::text <> 'null')
          {window}
        GROUP BY 1, 2, 3
        HAVING SUM(COALESCE((a.social_meta->>'reposts')::numeric,
                            (a.social_meta->>'shares')::numeric, 0)) > 0
    """), params).mappings().all()

    post_rows = conn.execute(text(f"""
        SELECT {_PLATFORM_EXPR} AS platform, a.uri, a.title,
               COALESCE(a.social_meta->>'author_name', a.social_meta->>'author')
                   AS author,
               a.news_source,
               COALESCE(a.bias_source, '') = 'vendor:linkedin' AS is_owned,
               -- On the vendor's channel but not the vendor's words. Kept
               -- beside is_owned rather than folded into it, so a reshare is
               -- labelled as one instead of silently becoming third-party
               -- coverage.
               (COALESCE(a.bias_source, '') = 'vendor:linkedin'
                AND NOT {_OWN_VOICE}) AS is_reshare,
               COALESCE((a.social_meta->>'likes')::numeric, 0)
                 + COALESCE((a.social_meta->>'comments')::numeric, 0)
                 + COALESCE((a.social_meta->>'reposts')::numeric,
                            (a.social_meta->>'shares')::numeric, 0)
                 AS engagement
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        WHERE ma.market_id = :m AND COALESCE(ma.review_verdict, '') <> 'excluded'
          AND (a.social_meta IS NOT NULL AND a.social_meta::text <> 'null') {window}
        ORDER BY engagement DESC
        LIMIT 500
    """), params).mappings().all()

    by_platform: Dict[str, Dict[str, Any]] = {}

    def _bucket(platform: Optional[str]) -> Optional[Dict[str, Any]]:
        # An empty-string platform is a real gap in this schema — social_meta
        # can hold "" rather than NULL — not a fourth network worth a card.
        if not platform:
            return None
        return by_platform.setdefault(platform, {
            "platform": platform, "most_discussed": [], "most_shared": [],
            "top_posts": [], "total_mentions": 0,
        })

    discussed_by_platform: Dict[str, List[Dict[str, Any]]] = {}
    for r in discussed_rows:
        b = _bucket(r["platform"])
        if b is None:
            continue
        discussed_by_platform.setdefault(r["platform"], []).append(dict(r))
        b["total_mentions"] += r["mentions"]

    shared_by_platform: Dict[str, List[Dict[str, Any]]] = {}
    for r in shared_rows:
        b = _bucket(r["platform"])
        if b is None:
            continue
        shared_by_platform.setdefault(r["platform"], []).append(
            {**dict(r), "shares": float(r["shares"])})

    posts_by_platform: Dict[str, List[Dict[str, Any]]] = {}
    for r in post_rows:
        b = _bucket(r["platform"])
        if b is None or r["engagement"] <= 0:
            continue
        posts_by_platform.setdefault(r["platform"], []).append(
            {**dict(r), "engagement": float(r["engagement"])})

    for platform, bucket in by_platform.items():
        bucket["most_discussed"] = sorted(
            discussed_by_platform.get(platform, []),
            key=lambda x: -x["mentions"])[:LEADERBOARD_LIMIT]
        bucket["most_shared"] = sorted(
            shared_by_platform.get(platform, []),
            key=lambda x: -x["shares"])[:LEADERBOARD_LIMIT]
        bucket["top_posts"] = sorted(
            posts_by_platform.get(platform, []),
            key=lambda x: -x["engagement"])[:LEADERBOARD_LIMIT]

    networks = sorted(by_platform.values(), key=lambda b: -b["total_mentions"])
    for b in networks:
        del b["total_mentions"]

    return {"networks": networks, "days": days}


def career_moves(conn, market_id: int, *, days: Optional[int] = None,
                 limit: int = 25) -> Dict[str, Any]:
    """Named hires and senior appointments, drawn from the review pass.

    Not a new signal — ``review_kind = 'hiring'`` already means the reviewer
    read a "welcome to the team" style post and named who joined in
    ``review_reason`` ("Ryan Burke as VP Sales"). This just surfaces those
    rows as their own list instead of leaving them folded into the general
    announcement count, where "who joined" was invisible next to "who has an
    open role" (a completely different signal, sourced from job listings,
    not from posts).
    """
    window = ""
    params: Dict[str, Any] = {"m": market_id, "lim": limit}
    if days:
        window = "AND COALESCE(a.publication_date, a.submission_date) >= :since"
        params["since"] = _iso_days_ago(days)

    rows = [dict(r) for r in conn.execute(text(f"""
        WITH pb AS ({_POST_BRANDS})
        SELECT DISTINCT ON (a.uri)
               b.display_name AS vendor, b.id AS brand_id, a.title, a.uri,
               ma.review_reason,
               COALESCE(a.publication_date, a.submission_date) AS published
        FROM pb
        JOIN articles a ON a.uri = pb.article_uri
        JOIN bw_brands b ON b.id = pb.brand_id
        JOIN bw_market_brands mb ON mb.brand_id = b.id AND mb.market_id = :m
        JOIN bw_market_articles ma ON ma.article_uri = a.uri AND ma.market_id = :m
        WHERE ma.review_kind = 'hiring' AND ma.review_verdict = 'signal'
          {window}
        ORDER BY a.uri, published DESC
    """), params).mappings().all()]
    rows.sort(key=lambda r: r.get("published") or "", reverse=True)

    from app.services.market_publish import is_unranked
    # Acquired vendors are no longer independent, so not in scope.
    in_scope = conn.execute(text(f"""
        SELECT COUNT(*) FROM bw_market_brands mb
        WHERE market_id = :m AND role <> 'excluded'
          AND NOT {is_unranked("mb")}
    """), {"m": market_id}).scalar() or 0
    vendors_with_moves = len({r["brand_id"] for r in rows})

    return {
        "moves": rows[:limit],
        "days": days,
        "coverage": _coverage(vendors_with_moves, in_scope,
                              "vendors have a named hire this period"),
    }


def collection_started(conn, market_id: int):
    """When we began collecting this market, as a timezone-aware datetime.

    The earlier of the market's own creation and its first collection run
    that succeeded. Anything dated before this was not observed as it
    happened: it was either collected later as backlog (a LinkedIn post
    carries its publication date whenever we fetch it) or not at all. A
    figure for a window that starts before this date is a floor, and a
    comparison between two such windows is not a comparison.
    """
    from datetime import datetime, timezone

    row = conn.execute(text("""
        SELECT LEAST(
            (SELECT created_at FROM bw_markets WHERE id = :m),
            (SELECT MIN(started_at) FROM bw_collection_runs
              WHERE market_id = :m AND status = 'succeeded'))
    """), {"m": market_id}).scalar()
    if row is None:
        return None
    if isinstance(row, str):
        row = datetime.fromisoformat(row)
    if row.tzinfo is None:
        row = row.replace(tzinfo=timezone.utc)
    return row


def vendor_decisions_since(conn, market_id: int):
    """When brand decisions started gating this market's vendor links
    (``config.vendor_decisions_since``, docs/BRAND_RELEVANCE_MARKET_VENDORS.md),
    as a timezone-aware datetime, or None."""
    from datetime import datetime, timezone

    cfg = conn.execute(text("SELECT config FROM bw_markets WHERE id = :m"), {"m": market_id}).scalar()
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            cfg = {}
    raw = (cfg or {}).get("vendor_decisions_since") if isinstance(cfg, dict) else None
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def comparison_baseline(conn, market_id: int):
    """The earliest start a comparison window may have: the later of
    collection_started and vendor_decisions_since. Vendor counts before the
    switch-on were made under the looser name match, so a fall across that
    date is a change of rule, not of coverage."""
    started = collection_started(conn, market_id)
    since = vendor_decisions_since(conn, market_id)
    if started is None:
        return since
    return max(started, since) if since else started


def period_comparison(conn, market_id: int, *, days: int = 30) -> Dict[str, Any]:
    """This reporting period against the immediately preceding one, same length.

    ``comparable`` says whether the earlier window was one we were collecting
    in. On a market created eight days ago the "previous 30 days" is a window
    nothing was watching, and a table of "398 → 655" against it reads as a
    rise that never happened. The counts are still returned, because they
    are true counts of dated records; the caller decides not to show them as
    a change.

    Deliberately narrow: only counts that are cheap and exact to bound by
    date — announcement-kind counts, job postings observed, and matched
    coverage volume. Headcount and Crunchbase already have their own as-of
    windowed trend charts elsewhere (``market_publish.headcount_trend``,
    ``funding_momentum``); re-deriving a delta for them here on a different
    date-bounding approach would risk quietly disagreeing with those charts.
    """
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc)
    curr_start_dt = now - timedelta(days=days)
    prev_start_dt = now - timedelta(days=days * 2)
    curr_start, curr_end = _iso_days_ago(days), _iso_days_ago(0)
    prev_start, prev_end = _iso_days_ago(days * 2), curr_start

    def _kinds(start: str, end: str) -> Dict[str, int]:
        rows = conn.execute(text("""
            SELECT COALESCE(ma.review_kind, 'other') AS kind,
                   COUNT(DISTINCT a.uri) AS n
            FROM bw_market_articles ma
            JOIN articles a ON a.uri = ma.article_uri
            WHERE ma.market_id = :m AND ma.review_verdict = 'signal'
              AND COALESCE(a.publication_date, a.submission_date) >= :start
              AND COALESCE(a.publication_date, a.submission_date) < :end
            GROUP BY 1
        """), {"m": market_id, "start": start, "end": end}).fetchall()
        return {kind: n for kind, n in rows}

    def _jobs(start_dt, end_dt) -> int:
        return conn.execute(text(f"""
            SELECT COUNT(DISTINCT s.provider_item_id)
            FROM bw_vendor_snapshots s
            JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                                     AND mb.market_id = :m
                                     AND {_NOT_INCUMBENT_MB}
            WHERE s.snapshot_type = 'job_posting'
              AND s.observed_at >= :start AND s.observed_at < :end
        """), {"m": market_id, "start": start_dt, "end": end_dt}).scalar() or 0

    def _coverage_volume(start: str, end: str) -> int:
        return conn.execute(text("""
            SELECT COUNT(*) FROM bw_market_articles ma
            JOIN articles a ON a.uri = ma.article_uri
            WHERE ma.market_id = :m
              AND COALESCE(ma.review_verdict, '') <> 'excluded'
              AND COALESCE(a.publication_date, a.submission_date) >= :start
              AND COALESCE(a.publication_date, a.submission_date) < :end
        """), {"m": market_id, "start": start, "end": end}).scalar() or 0

    current = _kinds(curr_start, curr_end)
    previous = _kinds(prev_start, prev_end)
    current["_jobs"] = _jobs(curr_start_dt, now)
    previous["_jobs"] = _jobs(prev_start_dt, curr_start_dt)
    current["_coverage"] = _coverage_volume(curr_start, curr_end)
    previous["_coverage"] = _coverage_volume(prev_start, prev_end)

    all_keys = set(current) | set(previous)
    deltas = {k: current.get(k, 0) - previous.get(k, 0) for k in all_keys}

    started = collection_started(conn, market_id)
    baseline = comparison_baseline(conn, market_id)
    since = vendor_decisions_since(conn, market_id)
    comparable = bool(baseline) and prev_start_dt >= baseline
    comparable_from = (baseline + timedelta(days=days * 2)) if baseline else None

    return {
        "days": days,
        "current_range": (curr_start[:10], curr_end[:10]),
        "previous_range": (prev_start[:10], prev_end[:10]),
        "current": current,
        "previous": previous,
        "deltas": deltas,
        "comparable": comparable,
        "collection_started": started.isoformat() if started else None,
        "vendor_decisions_since": since.isoformat() if since else None,
        "comparable_from": (comparable_from.date().isoformat()
                            if comparable_from else None),
    }


def channel_mix(conn, market_id: int, days: Optional[int] = None
                ) -> Dict[str, Any]:
    """How the market's coverage splits across kinds of source, over time."""
    from app.services import market_corpus as mcorp

    rows = mcorp.articles(conn, market_id, limit=20000, days=days,
                          require_signal_for_social=False)
    by_class: Dict[str, int] = {}
    by_month: Dict[str, Dict[str, int]] = {}
    for row in rows:
        kind = row["article_class"]
        by_class[kind] = by_class.get(kind, 0) + 1
        month = (row.get("published") or "")[:7]
        if len(month) == 7:
            by_month.setdefault(month, {})[kind] = \
                by_month.setdefault(month, {}).get(kind, 0) + 1

    series = [{"month": m, **counts} for m, counts in sorted(by_month.items())]
    return {
        "by_class": [{"kind": k, "articles": v}
                     for k, v in sorted(by_class.items(), key=lambda kv: -kv[1])],
        "by_month": series,
        "total": len(rows),
        "days": days,
    }


def collection_changes(conn, market_id: int, *, months: int = 6) -> Dict[str, Any]:
    """What we changed in collection each month, beside what it produced.

    A count that rises across a month in which we added vendors or sources
    is partly our own doing. On AI in the SOC, October 2026 had 1,575 vendor
    posts (own posts, reshares left out) against 793 in September, which read
    as the market doubling its output. Twenty-five vendors joined the
    registry in October. Counting only vendors already tracked when each
    month began, the figures are 894 against 639: a rise of two fifths, not a
    doubling. Months before collection began hold backlog fetched later and
    are not comparable at all.

    So each month carries ``vendor_posts`` (everything collected) and
    ``vendor_posts_like_for_like`` (posts from vendors already tracked when
    the month began). Compare months on the second. ``new_sources`` counts
    publications first matched to the market in that month, which raises
    coverage counts the same way.
    """
    from app.services.market_publish import is_unranked
    # The same vendors the market list and every ranking count: not excluded,
    # not acquired or adjacent. Three tools used three rules and gave 125, 121
    # and 119 for the same market (4 Nov 2026).
    ranked = f"b.role <> 'excluded' AND NOT {is_unranked('b')}"
    created = conn.execute(text("SELECT created_at FROM bw_markets WHERE id = :m"),
                           {"m": market_id}).scalar()
    rows = conn.execute(text(f"""
        WITH m AS (
            SELECT generate_series(
                date_trunc('month', now()) - make_interval(months => :n),
                date_trunc('month', now()), interval '1 month') AS ms
        ),
        first_src AS (
            SELECT a.news_source, MIN(ma.matched_at) AS f
            FROM bw_market_articles ma JOIN articles a ON a.uri = ma.article_uri
            WHERE ma.market_id = :mid AND a.news_source IS NOT NULL
              AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
            GROUP BY 1
        ),
        posts AS (
            SELECT DISTINCT a.uri, bac.brand_id, b.created_at AS tracked_from,
                   date_trunc('month', CAST(LEFT(COALESCE(a.publication_date,
                       a.submission_date::text), 10) AS date)) AS ms
            FROM bw_market_articles ma
            JOIN articles a ON a.uri = ma.article_uri
            JOIN bw_article_categories bac ON bac.article_uri = a.uri
            JOIN bw_market_brands b ON b.brand_id = bac.brand_id
                                    AND b.market_id = :mid AND {ranked}
            WHERE ma.market_id = :mid AND a.bias_source = 'vendor:linkedin'
              AND COALESCE(ma.review_verdict, '') <> 'excluded'
              AND {_OWN_VOICE}
              AND COALESCE(a.publication_date, a.submission_date::text)
                  ~ '^[0-9]{{4}}-[0-9]{{2}}-[0-9]{{2}}'
        )
        SELECT m.ms::date,
               (SELECT COUNT(*) FROM bw_market_brands b WHERE b.market_id = :mid
                  AND {ranked} AND b.created_at < m.ms) AS tracked_at_start,
               (SELECT COUNT(*) FROM bw_market_brands b WHERE b.market_id = :mid
                  AND {ranked} AND b.created_at >= m.ms
                  AND b.created_at < m.ms + interval '1 month') AS vendors_added,
               (SELECT COUNT(*) FROM first_src WHERE f >= m.ms
                  AND f < m.ms + interval '1 month') AS new_sources,
               (SELECT COUNT(DISTINCT uri) FROM posts p WHERE p.ms = m.ms) AS vendor_posts,
               (SELECT COUNT(DISTINCT uri) FROM posts p WHERE p.ms = m.ms
                  AND p.tracked_from < m.ms) AS like_for_like
        FROM m ORDER BY 1
    """), {"mid": market_id, "n": max(1, min(int(months), 24)) - 1}).fetchall()
    first_month = created.date().replace(day=1) if created else None
    out = []
    for r in rows:
        # A month before the market existed holds posts we fetched later as
        # history. Nobody was "tracked" then, so a 0 there read as a market
        # with no vendors producing hundreds of posts.
        before = bool(first_month and r[0] < first_month)
        out.append({"month": r[0].isoformat()[:7],
                    "before_market_existed": before,
                    "vendors_tracked_at_start": None if before else r[1],
                    "vendors_added": None if before else r[2], "new_sources": r[3],
                    "vendor_posts": r[4],
                    "vendor_posts_like_for_like": None if before else r[5]})
    return {
        "months": out,
        "counts": "vendor posts are the vendor's own posts; reshares are left out",
        "note": ("Counts rise when we add vendors or sources. Before calling a "
                 "month-on-month change a trend, compare vendor_posts_like_for_like "
                 "and check vendors_added and new_sources for both months. The "
                 "current month is incomplete. Months with before_market_existed true "
                 "hold history fetched after the market was set up; do not compare "
                 "them with later months. Vendor counts are the ranked vendors, the "
                 "same set list_markets and the rankings count."),
        "market_created": created.date().isoformat() if created else None,
    }
