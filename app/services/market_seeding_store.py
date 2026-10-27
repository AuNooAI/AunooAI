"""Run the Reddit seeding detector against a market and store what it found.

The rules live in market_seeding (no database access). This module loads
the posts, looks up missing account creation dates, writes the exclusion on
each seed post's market row, restores posts that no longer qualify, and
records the run. Spec: docs/SPEC_reddit_seeding_detection.md, sections 6.2,
6.6 and 6.8-6.11.

Exclusions live on ``bw_market_articles``: ``review_verdict = 'excluded'``,
``review_kind = 'seeding'``, with the row's earlier verdict saved in
``review_check.seeding`` so it can be put back. Every market reader already
leaves out excluded rows, so nothing else needs changing.

Nothing here changes a market row unless ``write`` is true, which the
scheduler takes from ``SEEDING_WRITE=1``.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set

from sqlalchemy import text

from app.services import market_seeding as ms

logger = logging.getLogger(__name__)

WINDOW_DAYS = 90
#: An author whose account was looked up within this many days is not asked
#: again, whether Xpoz found the account or not.
LOOKUP_REFRESH_DAYS = 30
#: How many accounts a run may look up per market (2 credits each).
DEFAULT_MAX_LOOKUPS = 25
#: Vendor own content read for P4, per vendor.
VENDOR_CONTENT_DAYS = 365
VENDOR_CONTENT_LIMIT = 300


def _now() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Loading
# ---------------------------------------------------------------------------

def load_market(conn, market_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute(text("SELECT id, name, config FROM bw_markets WHERE id = :m"),
                       {"m": market_id}).mappings().first()
    return dict(row) if row else None


def _has_column(conn, table: str, column: str) -> bool:
    return bool(conn.execute(text("""
        SELECT 1 FROM information_schema.columns
         WHERE table_name = :t AND column_name = :c
    """), {"t": table, "c": column}).first())


def theme_groups(conn, market_id: Optional[int] = None) -> List[Dict[str, Any]]:
    """Keyword groups that are Reddit themes (6.13), for one market or all."""
    if not _has_column(conn, "keyword_groups", "theme_market_id"):
        return []
    where = "theme_market_id IS NOT NULL" + (" AND theme_market_id = :m" if market_id else "")
    rows = conn.execute(text(f"""
        SELECT id, name, topic, is_active, subreddits, theme_market_id
          FROM keyword_groups WHERE {where} ORDER BY id
    """), {"m": market_id}).mappings().all()
    return [dict(r) for r in rows]


def scope_topics(conn, market: Dict[str, Any]) -> List[str]:
    """The market topic plus the topics of its mapped themes."""
    from app.services.market_corpus import market_topic_name
    topics = [market_topic_name(market)]
    for g in theme_groups(conn, int(market["id"])):
        if g.get("topic") and g["topic"] not in topics:
            topics.append(g["topic"])
    return topics


def load_posts(conn, market_id: int, topics: Sequence[str], *,
               days: int = WINDOW_DAYS, now: Optional[datetime] = None) -> List[ms.Post]:
    """Reddit posts in the scope's topics from the last ``days`` days (6.2).

    Posts that readers already leave out are kept as evidence, marked
    ``hidden``: those the relevance decision hides, and those excluded from
    the market for another reason. A copy is a copy whether or not another
    check liked the post. On bugfixing market 2 the relevance decision hides
    291 of 502 Reddit posts, and one of the August group's copies is excluded
    as off-topic; leaving them out loses that group. Rows excluded for
    seeding are not hidden, so this run can confirm or restore them.
    """
    from app.services.article_visibility import decision_sql
    from app.services.daily_briefing_ranking import parse_publication_time
    from app.services.social_profile_service import norm_handle

    now = now or _now()
    since = now - timedelta(days=days)
    visible_sql = decision_sql('a')
    try:
        conn.execute(text(f"SELECT {visible_sql} FROM articles a LIMIT 0"))
    except Exception:  # noqa: BLE001
        # A site whose articles table predates a column the relevance decision
        # reads (a sweep run from this tree against another site's database).
        # Every post then counts as visible; nothing is written in a sweep.
        conn.rollback()
        visible_sql = "true"
    rows = conn.execute(text(f"""
        SELECT a.uri, a.title, a.summary, a.publication_date, a.social_meta,
               (ma.id IS NOT NULL) AS has_row,
               ({visible_sql}
                AND NOT (COALESCE(ma.review_verdict, '') = 'excluded'
                         AND COALESCE(ma.review_kind, '') <> 'seeding')) AS visible
          FROM articles a
          LEFT JOIN bw_market_articles ma
                 ON ma.article_uri = a.uri AND ma.market_id = :m
         WHERE a.topic = ANY(:topics)
           AND a.social_meta->>'platform' = 'reddit'
    """), {"m": market_id, "topics": list(topics)}).mappings().all()
    posts: List[ms.Post] = []
    seen: Set[str] = set()
    for r in rows:
        if r["uri"] in seen:
            continue
        meta = r["social_meta"] if isinstance(r["social_meta"], dict) else \
            json.loads(r["social_meta"] or "{}")
        author = str(meta.get("author") or "").strip()
        if not author or author.lower() in ("[deleted]", "automoderator"):
            continue
        t = parse_publication_time(meta.get("created_at")) or \
            parse_publication_time(r["publication_date"])
        if t is not None and t < since:
            continue
        likes = meta.get("likes")
        try:
            likes = int(likes) if likes is not None else None
        except (TypeError, ValueError):
            likes = None
        seen.add(r["uri"])
        posts.append(ms.Post(
            uri=r["uri"], author=norm_handle("reddit", author), author_display=author,
            subreddit=str(meta.get("subreddit") or "").lower(), time=t,
            title=r["title"] or "", body=r["summary"] or "", likes=likes,
            has_market_row=bool(r["has_row"]), hidden=not r["visible"]))
    return posts


def load_vendor_terms(conn, market_id: int):
    """Matchers and the vendors whose short names an operator set (6.3)."""
    from app.services.market_corpus import vendor_name_terms
    terms = vendor_name_terms(conn, market_id)
    overrides: Dict[str, Optional[List[str]]] = {}
    rows = conn.execute(text("""
        SELECT b.display_name, b.config->'short_names' AS sn
          FROM bw_market_brands mb JOIN bw_brands b ON b.id = mb.brand_id
         WHERE mb.market_id = :m AND jsonb_typeof(b.config->'short_names') = 'array'
    """), {"m": market_id}).fetchall()
    for name, sn in rows:
        overrides[name] = [str(x) for x in (sn or [])]
    return ms.vendor_matchers(terms, overrides), set(overrides)


def vendor_content_loader(conn, market_id: int):
    """A callable giving each named vendor's own posts and pages (for P4)."""
    def _load(vendors: Sequence[str]) -> Dict[str, List[str]]:
        rows = conn.execute(text("""
            SELECT b.display_name, a.title, a.summary
              FROM bw_market_brands mb
              JOIN bw_brands b ON b.id = mb.brand_id
              JOIN LATERAL (
                   SELECT em.article_uri FROM bw_entity_mentions em
                    WHERE em.brand_id = b.id AND em.channel IN ('owned_social', 'owned_web')
                      AND em.created_at >= now() - make_interval(days => :d)
                    ORDER BY em.created_at DESC LIMIT :lim) em ON true
              JOIN articles a ON a.uri = em.article_uri
             WHERE mb.market_id = :m AND b.display_name = ANY(:v)
        """), {"m": market_id, "v": list(vendors), "d": VENDOR_CONTENT_DAYS,
               "lim": VENDOR_CONTENT_LIMIT}).fetchall()
        out: Dict[str, List[str]] = {}
        for name, title, summary in rows:
            out.setdefault(name, []).append(f"{title or ''} {summary or ''}")
        return out
    return _load


def load_accounts(conn, handles: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """Stored Reddit accounts by canonical handle: creation date, and whether
    Xpoz said the account does not exist."""
    hs = sorted(set(handles))
    if not hs:
        return {}
    rows = conn.execute(text("""
        SELECT handle_canonical, account_created_at, metadata
          FROM social_accounts
         WHERE platform = 'reddit' AND handle_canonical = ANY(:h)
    """), {"h": hs}).fetchall()
    out: Dict[str, Dict[str, Any]] = {}
    for h, created, meta in rows:
        meta = meta if isinstance(meta, dict) else {}
        out[h] = {"created_at": created or None,
                  "not_found": bool(meta.get("xpoz_not_found_at")) and not created,
                  "looked_up_at": meta.get("xpoz_identity_at") or meta.get("xpoz_not_found_at")}
    return out


def _needs_lookup(info: Optional[Dict[str, Any]], now: datetime) -> bool:
    if not info:
        return True
    if info.get("created_at"):
        return False
    seen = info.get("looked_up_at")
    if not seen:
        return True
    try:
        t = datetime.fromisoformat(str(seen).replace("Z", "+00:00"))
        if t.tzinfo is None:
            t = t.replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    return now - t > timedelta(days=LOOKUP_REFRESH_DAYS)


#: One Xpoz lookup may take this long. A call that never returned held the
#: whole run for over five minutes (27 Oct 2026).
LOOKUP_TIMEOUT_SECONDS = 60


def _with_timeout(fn, seconds: float):
    """Run ``fn`` in a daemon thread and give up after ``seconds``. A hung
    call is left to die with the process; the run carries on without it."""
    import threading
    box: Dict[str, Any] = {}

    def _run():
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001
            box["error"] = exc

    th = threading.Thread(target=_run, daemon=True)
    th.start()
    th.join(seconds)
    if th.is_alive():
        raise TimeoutError(f"Xpoz lookup took longer than {seconds:.0f}s")
    if "error" in box:
        raise box["error"]
    return box.get("value")


class _OneConn:
    """What SocialProfileService expects of ``db``, over our connection."""
    def __init__(self, conn):
        self._conn = conn

    def _temp_get_connection(self):
        return self._conn


def lookup_accounts(conn, det: ms.Detection, accounts: Dict[str, Dict[str, Any]],
                    max_lookups: int, now: datetime) -> Dict[str, int]:
    """Ask Xpoz for missing creation dates, groups with most post points first.
    An outage stops the lookups for this run; those authors are "not looked
    up" and are tried on the next run."""
    stats = {"made": 0, "left": 0, "unavailable": 0}
    todo: List[str] = []
    display: Dict[str, str] = {}
    for g in det.groups:  # already sorted by post points
        for i in sorted(g.seeds | g.context):
            display.setdefault(det.posts[i].author, det.posts[i].author_display)
        for a in sorted(g.authors):
            if a not in todo and _needs_lookup(accounts.get(a), now):
                todo.append(a)
    if not todo:
        return stats
    if max_lookups <= 0:
        stats["left"] = len(todo)
        return stats
    from app.services.social_profile_service import (ProfileLookupUnavailable,
                                                     SocialProfileService)
    svc = SocialProfileService()
    if not svc.api_key:
        stats["left"] = len(todo)
        return stats
    # Lookups write on their own connection: one that outlives its timeout
    # must not write on the connection this run is still using.
    lookup_conn = conn.engine.connect()
    db = _OneConn(lookup_conn)
    for k, a in enumerate(todo):
        if stats["made"] >= max_lookups:
            stats["left"] = len(todo) - k
            break
        try:
            _with_timeout(lambda: svc.fetch_identity(db, "reddit", display.get(a) or a),
                          LOOKUP_TIMEOUT_SECONDS)
            stats["made"] += 1
        except (ProfileLookupUnavailable, TimeoutError) as exc:
            logger.info("seeding lookups stopped: %s", getattr(exc, "reason", exc))
            stats["unavailable"] = 1
            stats["left"] = len(todo) - k
            break
        except Exception as exc:  # noqa: BLE001
            logger.warning("seeding lookup for %s failed: %s", a, exc)
            lookup_conn.rollback()
    if not stats["unavailable"]:
        lookup_conn.close()
    return stats


# ---------------------------------------------------------------------------
# Dismissals (6.10)
# ---------------------------------------------------------------------------

def load_dismissals(conn, market_id: int) -> List[Dict[str, Any]]:
    """Admin dismissals. A site without mm_043 (a read-only sweep) has none."""
    if not conn.execute(text("SELECT to_regclass('market_seeding_dismissals')")).scalar():
        return []
    rows = conn.execute(text("""
        SELECT id, group_key, post_uris, authors, dismissed_by, dismissed_at, reason
          FROM market_seeding_dismissals WHERE market_id = :m ORDER BY dismissed_at
    """), {"m": market_id}).mappings().all()
    return [dict(r) for r in rows]


def match_dismissal(seed_uris: Sequence[str], authors: Iterable[str],
                    dismissals: Sequence[Dict[str, Any]]):
    """(covering dismissal, earlier dismissal). A dismissal covers a group when
    at least half its seed posts are in it and the group adds no new author.
    A group that overlaps a dismissal but gained an author is graded again;
    the dismissal is returned second so the panel can note it."""
    seeds = set(seed_uris)
    auth = set(authors)
    earlier = None
    for d in reversed(list(dismissals)):
        uris = set(d.get("post_uris") or [])
        if not seeds & uris:
            continue
        if len(seeds & uris) * 2 >= len(seeds) and auth <= set(d.get("authors") or []):
            return d, None
        earlier = earlier or d
    return None, earlier


# ---------------------------------------------------------------------------
# Writing (6.8)
# ---------------------------------------------------------------------------

def _reason(summary: Dict[str, Any]) -> str:
    ps, acc = summary["post_signals"], summary["account_signals"]
    parts = []
    if ps.get("P1"):
        parts.append("a burst naming one vendor across subreddits")
    if ps.get("P2+"):
        parts.append("repeated near-copies by different accounts")
    elif ps.get("P2"):
        parts.append("a near-copy by another account")
    if ps.get("P3"):
        parts.append("the same vendor named outside the burst")
    if ps.get("P4"):
        parts.append("phrases from the vendor's own content")
    if acc.get("A1"):
        parts.append(f"{len(acc.get('wave') or [])} accounts created within {ms.WAVE_DAYS} days")
    return ("Suspected seeding: " + ", ".join(parts) + f" ({len(summary['authors'])} accounts)."
            )[:1000]


def apply_exclusions(conn, market_id: int, groups: Sequence[Dict[str, Any]],
                     run_at: datetime) -> List[str]:
    """Exclude the seed posts of probable, undismissed groups. Returns the URIs
    newly excluded. A row already excluded for seeding keeps its saved prior
    verdict and only gets the current group key."""
    newly: List[str] = []
    for g in groups:
        if g["grade"] != ms.GRADE_PROBABLE or g.get("dismissed"):
            continue
        uris = [p["uri"] for p in g["seed_posts"] if p.get("has_market_row")]
        if not uris:
            continue
        reason = _reason(g)
        res = conn.execute(text("""
            UPDATE bw_market_articles
               SET review_check = COALESCE(review_check, '{}'::jsonb)
                       || jsonb_build_object('seeding', jsonb_build_object(
                            'group_key', CAST(:k AS text), 'grade', 'probable',
                            'run_at', CAST(:t AS text),
                            'prior_verdict', review_verdict, 'prior_kind', review_kind,
                            'prior_reason', review_reason)),
                   review_verdict = 'excluded', review_kind = 'seeding',
                   review_reason = :reason
             WHERE market_id = :m AND article_uri = ANY(:u)
               AND NOT (COALESCE(review_verdict, '') = 'excluded'
                        AND COALESCE(review_kind, '') = 'seeding')
               AND COALESCE(review_verdict, '') <> 'excluded'
            RETURNING article_uri
        """), {"m": market_id, "u": uris, "k": g["group_key"], "t": run_at.isoformat(),
               "reason": reason})
        newly += [r[0] for r in res.fetchall()]
        conn.execute(text("""
            UPDATE bw_market_articles
               SET review_check = jsonb_set(jsonb_set(review_check, '{seeding,group_key}',
                                                      to_jsonb(CAST(:k AS text))),
                                            '{seeding,run_at}', to_jsonb(CAST(:t AS text))),
                   review_reason = :reason
             WHERE market_id = :m AND article_uri = ANY(:u)
               AND review_verdict = 'excluded' AND review_kind = 'seeding'
               AND review_check ? 'seeding'
        """), {"m": market_id, "u": uris, "k": g["group_key"], "t": run_at.isoformat(),
               "reason": reason})
    return newly


def restore_posts(conn, market_id: int, keep: Iterable[str], in_window: Iterable[str]
                  ) -> List[str]:
    """Give back the prior verdict to posts excluded for seeding that are
    still in the window but no longer seed posts of a probable group. Posts
    that aged out of the window stay excluded."""
    window = sorted(set(in_window) - set(keep))
    if not window:
        return []
    res = conn.execute(text("""
        UPDATE bw_market_articles
           SET review_verdict = review_check->'seeding'->>'prior_verdict',
               review_kind    = review_check->'seeding'->>'prior_kind',
               review_reason  = review_check->'seeding'->>'prior_reason',
               review_check   = NULLIF(review_check - 'seeding', '{}'::jsonb)
         WHERE market_id = :m AND article_uri = ANY(:u)
           AND review_verdict = 'excluded' AND review_kind = 'seeding'
        RETURNING article_uri
    """), {"m": market_id, "u": window})
    return [r[0] for r in res.fetchall()]


def mark_flagged_authors(conn, market_id: int, now: datetime) -> int:
    """Mark the other posts of authors with an excluded post in this market
    (``review_check.seeding_author``), and unmark authors no longer flagged.
    The mark is evidence; it does not exclude the post."""
    flagged_cte = """
        WITH flagged AS (
            SELECT lower(a.social_meta->>'author') AS au,
                   min(ma.review_check->'seeding'->>'group_key') AS gk
              FROM bw_market_articles ma JOIN articles a ON a.uri = ma.article_uri
             WHERE ma.market_id = :m AND ma.review_verdict = 'excluded'
               AND ma.review_kind = 'seeding'
             GROUP BY 1)
    """
    marked = conn.execute(text(flagged_cte + """
        UPDATE bw_market_articles ma
           SET review_check = COALESCE(ma.review_check, '{}'::jsonb)
                 || jsonb_build_object('seeding_author', jsonb_build_object(
                      'group_key', f.gk, 'flagged_at', CAST(:now AS text)))
          FROM articles a, flagged f
         WHERE ma.article_uri = a.uri AND ma.market_id = :m
           AND a.social_meta->>'platform' = 'reddit'
           AND lower(a.social_meta->>'author') = f.au
           AND COALESCE(ma.review_kind, '') <> 'seeding'
           AND NOT (COALESCE(ma.review_check, '{}'::jsonb) ? 'seeding_author')
    """), {"m": market_id, "now": now.isoformat()}).rowcount
    conn.execute(text(flagged_cte + """
        UPDATE bw_market_articles ma
           SET review_check = NULLIF(ma.review_check - 'seeding_author', '{}'::jsonb)
          FROM articles a
         WHERE ma.article_uri = a.uri AND ma.market_id = :m
           AND ma.review_check ? 'seeding_author'
           AND lower(a.social_meta->>'author') NOT IN (SELECT au FROM flagged)
    """), {"m": market_id})
    return int(marked or 0)


def mark_flagged_elsewhere(conn, market_id: int, site: str,
                           posts: Sequence[ms.Post]) -> int:
    """Mark posts by accounts another site has flagged (6.15). Evidence only."""
    from app.services import seeding_shared
    by_author: Dict[str, List[str]] = {}
    for p in posts:
        if p.has_market_row:
            by_author.setdefault(p.author, []).append(p.uri)
    elsewhere = seeding_shared.flagged_elsewhere(site, by_author.keys())
    n = 0
    all_uris = [u for us in by_author.values() for u in us]
    flagged_uris: List[str] = []
    for h, flags in elsewhere.items():
        f = flags[0]
        uris = by_author.get(h) or []
        flagged_uris += uris
        n += conn.execute(text("""
            UPDATE bw_market_articles
               SET review_check = COALESCE(review_check, '{}'::jsonb)
                     || jsonb_build_object('seeding_author_elsewhere', CAST(:f AS jsonb))
             WHERE market_id = :m AND article_uri = ANY(:u)
        """), {"m": market_id, "u": uris, "f": json.dumps(f)}).rowcount or 0
    clear = sorted(set(all_uris) - set(flagged_uris))
    if clear:
        conn.execute(text("""
            UPDATE bw_market_articles
               SET review_check = NULLIF(review_check - 'seeding_author_elsewhere', '{}'::jsonb)
             WHERE market_id = :m AND article_uri = ANY(:u)
               AND review_check ? 'seeding_author_elsewhere'
        """), {"m": market_id, "u": clear})
    return n


# ---------------------------------------------------------------------------
# Published pieces that cited a post (6.11)
# ---------------------------------------------------------------------------

def published_citations(conn, market_id: int, uris: Sequence[str]) -> List[Dict[str, Any]]:
    uris = [u for u in uris if u]
    if not uris:
        return []
    out: List[Dict[str, Any]] = []
    for kind, sql in (
        ("briefing", """
            SELECT id, COALESCE(title, period_label) AS label, created_at AS at,
                   ARRAY(SELECT u FROM unnest(CAST(:u AS text[])) u
                          WHERE u = ANY(COALESCE(article_uris, '{}'))
                             OR position(u IN COALESCE(report_content, '')) > 0
                             OR position(u IN COALESCE(facts::text, '')) > 0) AS cited
              FROM bw_market_briefings WHERE market_id = :m"""),
        ("topics", """
            SELECT id, 'Front-page subjects' AS label, computed_at AS at,
                   ARRAY(SELECT u FROM unnest(CAST(:u AS text[])) u
                          WHERE position(u IN result::text) > 0) AS cited
              FROM bw_market_topics WHERE market_id = :m
               AND computed_at >= now() - interval '120 days'"""),
        ("weekly_post", """
            SELECT id, 'Weekly post ' || week_start AS label, created_at AS at,
                   ARRAY(SELECT u FROM unnest(CAST(:u AS text[])) u
                          WHERE position(u IN COALESCE(content, '')) > 0
                             OR position(u IN COALESCE(sources::text, '')) > 0) AS cited
              FROM bw_market_weekly_posts WHERE market_id = :m"""),
    ):
        try:
            for r in conn.execute(text(sql), {"m": market_id, "u": uris}).mappings():
                if r["cited"]:
                    out.append({"kind": kind, "id": r["id"], "label": r["label"],
                                "at": r["at"].isoformat() if r["at"] else None,
                                "cited": list(r["cited"])})
        except Exception as exc:  # noqa: BLE001
            conn.rollback()
            logger.warning("seeding citations (%s) failed: %s", kind, exc)
    return out


# ---------------------------------------------------------------------------
# Dismissing a group: the one human step (6.10)
# ---------------------------------------------------------------------------

def latest_run(conn, market_id: int) -> Optional[Dict[str, Any]]:
    row = conn.execute(text("""
        SELECT * FROM market_seeding_runs WHERE market_id = :m
         ORDER BY run_at DESC LIMIT 1
    """), {"m": market_id}).mappings().first()
    return dict(row) if row else None


def dismiss_group(conn, market_id: int, group_key: str, user: Optional[str],
                  reason: str) -> Dict[str, Any]:
    """Restore a group's posts at once and stop later runs excluding them.
    The group is taken from the latest run. Commits."""
    from app.services import seeding_shared
    reason = (reason or "").strip()
    if not reason:
        raise ValueError("A reason is required.")
    if len(reason) > 1000:
        raise ValueError("The reason is limited to 1,000 characters.")
    run = latest_run(conn, market_id)
    group = next((g for g in (run or {}).get("groups") or []
                  if g.get("group_key") == group_key), None)
    if group is None:
        raise LookupError("That group is not in the latest run.")
    uris = [p["uri"] for p in group["seed_posts"]]
    conn.execute(text("""
        INSERT INTO market_seeding_dismissals
            (market_id, group_key, post_uris, authors, dismissed_by, reason)
        VALUES (:m, :k, :u, :a, :by, :r)
    """), {"m": market_id, "k": group_key, "u": uris, "a": group["authors"],
           "by": user, "r": reason})
    restored = restore_posts(conn, market_id, keep=[], in_window=uris)
    mark_flagged_authors(conn, market_id, _now())
    conn.commit()
    seeding_shared.clear_accounts(seeding_shared.site_name(), group_key)
    return {"group_key": group_key, "restored": len(restored)}


# ---------------------------------------------------------------------------
# The run
# ---------------------------------------------------------------------------

def run_seeding_detection(conn, market_id: int, *, write: bool,
                          max_lookups: int = DEFAULT_MAX_LOOKUPS,
                          store: bool = True, days: int = WINDOW_DAYS,
                          now: Optional[datetime] = None) -> Dict[str, Any]:
    """Detect, grade, and (with ``write``) exclude and restore. Stores the run
    row whatever happens unless ``store`` is false (the sweep). Commits."""
    from app.services import seeding_shared

    now = now or _now()
    result: Dict[str, Any] = {"market_id": market_id, "run_at": now, "window_days": days,
                              "posts_scanned": 0, "groups": [], "excluded": 0,
                              "restored": 0, "lookups_made": 0, "lookups_left": 0,
                              "wrote": bool(write), "diagnostics": {}, "error": None}
    try:
        market = load_market(conn, market_id)
        if market is None:
            raise LookupError(f"market {market_id} not found")
        topics = scope_topics(conn, market)
        posts = load_posts(conn, market_id, topics, days=days, now=now)
        matchers, overridden = load_vendor_terms(conn, market_id)
        det = ms.find_groups(posts, matchers,
                             vendor_content_text=vendor_content_loader(conn, market_id),
                             overridden=overridden)
        accounts = load_accounts(conn, {a for g in det.groups for a in g.authors})
        stats = lookup_accounts(conn, det, accounts, max_lookups, now)
        if stats["made"]:
            accounts = load_accounts(conn, {a for g in det.groups for a in g.authors})
        ms.finish(det, accounts)

        dismissals = load_dismissals(conn, market_id)
        summaries = []
        for g in det.groups:
            if g.grade is None:
                continue
            s = ms.group_summary(g, det.posts)
            covered, earlier = match_dismissal([p["uri"] for p in s["seed_posts"]],
                                               s["authors"], dismissals)
            if covered:
                s["dismissed"] = _dismissal_brief(covered)
            elif earlier:
                s["dismissed_earlier"] = _dismissal_brief(earlier)
            summaries.append(s)
        summaries.sort(key=lambda s: (s["grade"] != ms.GRADE_PROBABLE, -s["post_points"]))

        result.update(posts_scanned=len(posts), groups=summaries,
                      lookups_made=stats["made"], lookups_left=stats["left"])
        result["diagnostics"] = {
            "topics": topics,
            "copies_skipped": det.copies_skipped,
            "short_names_dropped": [list(x) for x in det.dropped_short_names],
            "lookups_unavailable": bool(stats["unavailable"]),
            "posts_without_time": sum(1 for p in posts if p.time is None),
        }

        if write:
            keep = {p["uri"] for s in summaries
                    if s["grade"] == ms.GRADE_PROBABLE and not s.get("dismissed")
                    for p in s["seed_posts"]}
            newly = apply_exclusions(conn, market_id, summaries, now)
            restored = restore_posts(conn, market_id, keep, [p.uri for p in posts])
            marked = mark_flagged_authors(conn, market_id, now)
            site = seeding_shared.site_name()
            elsewhere = mark_flagged_elsewhere(conn, market_id, site, posts)
            result.update(excluded=len(newly), restored=len(restored))
            result["diagnostics"].update(authors_marked=marked, marked_elsewhere=elsewhere)
            conn.commit()
            excluded_groups = [s for s in summaries
                               if s["grade"] == ms.GRADE_PROBABLE and not s.get("dismissed")]
            for s in excluded_groups:
                seeding_shared.flag_accounts(site, market_id, s["group_key"], s["grade"],
                                             s["authors"])
            seeding_shared.clear_accounts(site, keep_groups=[s["group_key"] for s in excluded_groups],
                                          market_id=market_id)
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        logger.exception("seeding detection failed for market %s", market_id)
        result["error"] = str(exc)[:500]

    if store:
        _store_run(conn, result)
    return result


def _dismissal_brief(d: Dict[str, Any]) -> Dict[str, Any]:
    at = d.get("dismissed_at")
    return {"id": d.get("id"), "by": d.get("dismissed_by"), "reason": d.get("reason"),
            "at": at.isoformat() if hasattr(at, "isoformat") else at}


def _store_run(conn, r: Dict[str, Any]) -> None:
    try:
        conn.execute(text("""
            INSERT INTO market_seeding_runs
                (market_id, run_at, window_days, posts_scanned, groups, excluded_count,
                 restored_count, lookups_made, lookups_left, wrote, diagnostics, error)
            VALUES (:m, :t, :w, :n, CAST(:g AS jsonb), :e, :r, :lm, :ll, :wrote,
                    CAST(:d AS jsonb), :err)
        """), {"m": r["market_id"], "t": r["run_at"], "w": r["window_days"],
               "n": r["posts_scanned"], "g": json.dumps(r["groups"], default=str),
               "e": r["excluded"], "r": r["restored"], "lm": r["lookups_made"],
               "ll": r["lookups_left"], "wrote": r["wrote"],
               "d": json.dumps(r["diagnostics"], default=str), "err": r["error"]})
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        logger.warning("could not store seeding run for market %s: %s", r["market_id"], exc)


def write_enabled() -> bool:
    return os.getenv("SEEDING_WRITE") == "1"
