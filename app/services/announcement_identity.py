"""Tell when two vendor posts announce the same thing.

A vendor announces a launch several times: a blog post, a LinkedIn post, a
recap two days later. Each post is reviewed alone and each is a "launch", so
counting posts counts the announcement three times. On 23 Nov 2026 the AI SOC
map counted 410 launch and partnership posts in 90 days; Exaforce's ExaU launch
was five of its 18.

The identity is the named subject in the review's checked headline
(``bw_market_articles.review_headline``): "Exaforce launches ExaU, always-on AI
agents" names ExaU. The reviewer's one-line reason was used before and stopped
working when the second look began overwriting it with "Confirmed, matches
post": by 23 Nov only 170 of 410 reasons named anything, and 12 of 429 launch
events were folded.

Two posts by the same vendor are one announcement when they fall within
``WINDOW_DAYS`` of the first and every name in one headline also appears in the
other. Sharing a single name is not enough: "Virtus Cerebrum" and "Virtus
Sentinel" are two products, and every CrowdStrike headline says "Falcon".
Different version numbers keep two posts apart, so AIR 5.29 and AIR 5.30 stay
two releases.

Measured on those 410 posts: 59 groups folded, 410 posts become 326
announcements. Reading every group whose headlines differ found two wrong
merges, both a product family named alone in one headline: Spharaka's SAGE
model into Sphere On-Premises "with local SAGE reasoning", 12 days apart, and
UnderDefense's MAXI Service Desk into the MAXI platform, 5 days apart. The
shorter window for headlines that do not name exactly the same things removes
the first; the second remains. The rule errs towards keeping posts apart:
Exaforce's four Agentless AI Security posts fold to three.

No model is called. The headline was already written and checked by the review.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Dict, FrozenSet, Iterable, List, Optional, Tuple

WINDOW_DAYS = 14
# Headlines that name exactly the same things may be this far apart. When one
# only contains the other's names, the later post is a recap and comes sooner.
SUBSET_WINDOW_DAYS = 7

# Capitalised words that say what kind of thing was announced, not which one.
_GENERIC = frozenset(
    "ai soc security platform app store google play api mcp agent agents cloud "
    "data labs new the and for with siem xdr mdr edr soar llm it os".split())

_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9&.\-]*")
_VERSION = re.compile(r"\b\d+(?:\.\d+)+\b")


def headline_names(headline: Optional[str],
                   vendor_names: Iterable[str] = ()) -> FrozenSet[str]:
    """The names a checked headline gives the thing announced.

    A name is a word after the first that carries a capital or a digit. The
    vendor's own name is left out, because every one of its headlines has it.
    """
    vendor_words = set()
    for name in vendor_names:
        vendor_words.update(re.findall(r"[a-z0-9]+", (name or "").lower()))
    names = set()
    for i, token in enumerate(_TOKEN.findall(headline or "")):
        if i == 0:
            continue
        if not (token[0].isupper() or any(c.isupper() for c in token[1:])
                or any(c.isdigit() for c in token)):
            continue
        key = token.lower().strip(".")
        if len(key) < 3 or key in _GENERIC or key in vendor_words:
            continue
        names.add(key)
    return frozenset(names)


def headline_versions(headline: Optional[str]) -> FrozenSet[str]:
    return frozenset(_VERSION.findall(headline or ""))


def same_announcement(a: Tuple[FrozenSet[str], FrozenSet[str]],
                      b: Tuple[FrozenSet[str], FrozenSet[str]]) -> bool:
    """``a`` and ``b`` are (names, versions) of two headlines by one vendor."""
    a_names, a_versions = a
    b_names, b_versions = b
    if not a_names or not b_names:
        return False
    if a_versions and b_versions and a_versions != b_versions:
        return False
    return a_names <= b_names or b_names <= a_names


def _as_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def fold(items: List[Dict[str, Any]], vendor_names: Iterable[str] = (),
         window_days: int = WINDOW_DAYS) -> List[List[Dict[str, Any]]]:
    """Group one vendor's posts into announcements, oldest first.

    Each item needs ``headline`` and ``date`` (a date, datetime or ISO string).
    An item with no usable headline or date is an announcement of its own.
    """
    vendor_names = list(vendor_names)
    prepared = []
    for item in items:
        prepared.append((_as_date(item.get("date")), item,
                         (headline_names(item.get("headline"), vendor_names),
                          headline_versions(item.get("headline")))))
    prepared.sort(key=lambda p: (p[0] is None, p[0] or date.min))

    groups: List[List[Tuple[Optional[date], Dict[str, Any], Any]]] = []
    for when, item, ident in prepared:
        placed = False
        if when is not None and ident[0]:
            for group in groups:
                first = group[0][0]
                if first is None or (when - first).days > window_days:
                    continue
                if any(same_announcement(ident, member[2])
                       and (ident[0] == member[2][0] or member[0] is None
                            or (when - member[0]).days <= SUBSET_WINDOW_DAYS)
                       for member in group):
                    group.append((when, item, ident))
                    placed = True
                    break
        if not placed:
            groups.append([(when, item, ident)])
    return [[member[1] for member in group] for group in groups]


# ---------------------------------------------------------------------------
# A standing measure, so the fold cannot go quiet unnoticed again
# ---------------------------------------------------------------------------

#: Below this many launch posts a rate says nothing.
HEALTH_MIN_POSTS = 40
#: Share of launch headlines that must name what was launched. Measured on
#: 23 Nov 2026 over 30 days: 93% on AI in the SOC, 89% on Securing AI, 86% and
#: 87% on the two Exposure Management markets.
HEALTH_MIN_NAMED = 0.70
#: Share of launch posts that must fold into an earlier one. Measured the same
#: day: 21%, 18%, 7% and 11%. When the old reason-based fold broke it was
#: folding under 3% and nothing reported it.
HEALTH_MIN_FOLDED = 0.03


def health(posts_by_vendor: Dict[Any, List[Dict[str, Any]]],
           names_by_vendor: Dict[Any, List[str]]) -> Dict[str, Any]:
    """How well the fold is working on one market's launch posts.

    ``posts_by_vendor`` is what the map counts: each vendor's launch and
    partnership posts with ``headline`` and ``date``. Returns the figures and a
    list of problems in a reader's words, empty when the fold is healthy.
    """
    posts = sum(len(rows) for rows in posts_by_vendor.values())
    announcements = sum(len(fold(rows, names_by_vendor.get(vendor, [])))
                        for vendor, rows in posts_by_vendor.items())
    named = sum(1 for vendor, rows in posts_by_vendor.items() for row in rows
                if headline_names(row.get("headline"),
                                  names_by_vendor.get(vendor, [])))
    figures = {"posts": posts, "announcements": announcements, "named": named,
               "folded_share": round(1 - announcements / posts, 3) if posts else None,
               "named_share": round(named / posts, 3) if posts else None}
    problems: List[str] = []
    if posts >= HEALTH_MIN_POSTS:
        if named / posts < HEALTH_MIN_NAMED:
            problems.append(
                f"launch headlines that name what was launched: {named} of {posts} "
                f"({named / posts:.0%}), under the {HEALTH_MIN_NAMED:.0%} the repeat "
                "check needs; repeated announcements are being counted as new ones")
        if 1 - announcements / posts < HEALTH_MIN_FOLDED:
            problems.append(
                f"repeated launch posts folded: {posts - announcements} of {posts} "
                f"({1 - announcements / posts:.0%}), under {HEALTH_MIN_FOLDED:.0%}; "
                "the repeat check has stopped matching posts")
    return {"figures": figures, "problems": problems}
