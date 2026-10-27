"""Xpoz collector — social brand mentions across Twitter/X, Reddit, Instagram, TikTok.

Uses the xpoz.ai SDK (``pip install xpoz``) to run one keyword search per platform
and return standardized article dicts. Built for the social brand-monitoring path
(high volume, cheap downstream eval), mirroring ``reddit_collector.py``.

Auth: ``XPOZ_API_KEY`` (or ``PROVIDER_XPOZ_API_KEY``).
Platforms: ``XPOZ_PLATFORMS`` env, comma-separated (default: all four).

The SDK client is synchronous, so the whole per-search workload runs in a worker
thread via ``asyncio.to_thread`` to keep the collector's ``async`` contract.
Xpoz serves a rolling ~60-day window; older ``start_date`` values are best-effort.

Quota (work package 20): every platform search reserves a unit in the
host-wide ledger first and reports the answer afterwards. The SDK raises
``OperationFailedError`` with "Usage limit exceeded" when the key is spent;
that pauses the key for every site on the host and the run reports
``quota_exhausted`` instead of an empty success.

Identity (work package 5): a post without a public permalink keeps its
platform and external id and gets the internal identity
``xpoz://<platform>/<external_id>`` as its ``url``; see ``_row``.
"""
import os
import re
import asyncio
import concurrent.futures
import logging
import threading
import time
import unicodedata
from typing import Dict, List, Optional
from datetime import datetime

from app.services import xpoz_budget
from .base_collector import ArticleCollector, CONTENT_SOCIAL_POST
from app.collectors.contracts import (
    CollectionResult, STATUS_FAILED, STATUS_PARTIAL, STATUS_SUCCESS, describe_exception,
)
from app.collectors.dates import parse_date
from app.services.provider_quota import QuotaGuard

logger = logging.getLogger(__name__)

_USAGE_LIMIT_TEXT = "usage limit exceeded"


def _is_usage_limit(exc: BaseException) -> bool:
    """The SDK's exhaustion signal: OperationFailedError carrying
    "Usage limit exceeded" (2,100 of them across seven sites in a week)."""
    return _USAGE_LIMIT_TEXT in str(exc).lower()

_ALL_PLATFORMS = ("twitter", "reddit", "instagram", "tiktok")

# Xpoz returns a minimal default projection, so URL/metric fields must be requested
# explicitly per platform or they come back null (and rows get dropped for lack of URL).
_FIELDS = {
    "twitter": ["id", "text", "author_username", "like_count", "retweet_count",
                "reply_count", "media_urls", "created_at", "created_at_date"],
    "reddit": ["id", "title", "selftext", "permalink", "post_url", "url",
               "thumbnail", "author_username", "subreddit_name", "score",
               "comments_count", "created_at", "created_at_date"],
    "instagram": ["id", "caption", "code_url", "image_url", "username",
                  "like_count", "comment_count", "media_type", "created_at",
                  "created_at_date"],
    "tiktok": ["id", "description", "username", "video_url", "video_thumbnail",
               "like_count", "comment_count", "play_count", "created_at",
               "created_at_date"],
}


def _api_key() -> Optional[str]:
    return os.getenv("XPOZ_API_KEY") or os.getenv("PROVIDER_XPOZ_API_KEY")


def _platforms() -> List[str]:
    raw = os.getenv("XPOZ_PLATFORMS", "")
    if not raw.strip():
        return list(_ALL_PLATFORMS)
    want = [p.strip().lower() for p in raw.split(",") if p.strip()]
    return [p for p in want if p in _ALL_PLATFORMS] or list(_ALL_PLATFORMS)


def _max_per_platform() -> int:
    """Hard cap on posts fetched per platform per keyword (cost control).

    The keyword monitor passes its global page_size (often 100), which — multiplied
    by keywords × 4 platforms × 4 brands — is a large paid-API + eval bill. Cap it
    low for brand-monitoring volume; override with XPOZ_MAX_RESULTS.
    """
    try:
        return max(1, int(os.getenv("XPOZ_MAX_RESULTS", "25")))
    except ValueError:
        return 25


def _to_date_str(value) -> Optional[str]:
    """Coerce a datetime/ISO string to the ``YYYY-MM-DD`` xpoz expects."""
    if not value:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    s = str(value)
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        return s[:10] if len(s) >= 10 else None


def _pub_iso(post) -> Optional[str]:
    """ISO timestamp from a post's created_at (unix seconds or ISO text) or
    its created_at_date. Missing or unparseable stays None: nothing
    substitutes the current time (work package 7)."""
    ca = getattr(post, "created_at", None)
    parsed = parse_date(ca) if ca not in (None, "", 0) else None
    if parsed is not None and parsed.known:
        return parsed.iso()
    cad = getattr(post, "created_at_date", None)
    parsed = parse_date(cad) if cad else None
    return parsed.iso() if parsed is not None and parsed.known else None


def _clean_url(value: Optional[str]) -> Optional[str]:
    """A usable URL from a provider field.

    Reddit thumbnails arrive HTML-escaped — ``?width=140&amp;height=78`` — so
    the browser requests a query string containing "amp;height" and the image
    never loads. Both stored thumbnails had this.
    """
    import html as html_mod

    if not value:
        return None
    url = html_mod.unescape(str(value)).strip()
    return url or None


def _clean(text: Optional[str], limit: int = 1000) -> str:
    """Collapse whitespace, including the escaped kind, and decode entities.

    The provider returns some posts with a literal backslash-n — two
    characters, not a newline — so the whitespace pattern never matched it and
    39 stored titles read "...INTO A FIXED BUG IN 4 MINUTES" followed by two
    visible escape sequences. Turn those into real whitespace, then collapse.
    It also ships HTML entities in post text ("&gt;" where the author typed
    ">"); 41 stored rows carried them onto the cards, so decode those first.
    """
    import html as html_mod

    if not text:
        return ""
    value = html_mod.unescape(str(text))
    value = re.sub(r"\\+[nrt]", " ", value)
    return re.sub(r"\s+", " ", value).strip()[:limit]


def _strict_terms_enabled() -> bool:
    """Kill-switch for the term gate (XPOZ_STRICT_TERMS=0 disables)."""
    return os.getenv("XPOZ_STRICT_TERMS", "1").strip().lower() not in ("0", "false", "no", "off")


def _theme_matchers(market_id) -> list:
    """The mapped market's vendor matchers, for the theme filter."""
    if not market_id:
        return []
    try:
        from app.database import get_database_instance
        from app.services import market_seeding as ms
        from app.services.market_seeding_store import load_vendor_terms
        conn = get_database_instance()._temp_get_connection()
        try:
            matchers, _ = load_vendor_terms(conn, int(market_id))
            return matchers
        finally:
            conn.close()
    except Exception as e:  # noqa: BLE001
        logger.warning("Xpoz theme: vendor names for market %s unavailable: %s", market_id, e)
        return []


def _safe_close(client) -> None:
    """Best-effort xpoz client close; runs in a daemon thread so a hung in-flight
    request can't block the collector's return (and get its results discarded)."""
    try:
        client.close()
    except Exception:  # noqa: BLE001
        pass


def _platform_timeout(platform: Optional[str] = None) -> float:
    """Per-platform xpoz call cap in seconds (env XPOZ_PLATFORM_TIMEOUT, default 25).

    With 4 platforms the worst case (4 * 25 = 100s) stays under the keyword_monitor
    120s SEARCH_TIMEOUT_SECONDS, so a single hung platform no longer causes the whole
    keyword's results to be discarded.

    ``XPOZ_<PLATFORM>_TIMEOUT`` overrides it for one platform. Reddit is the
    slow one: 8 of its searches on market 2 ran past 25s between 22 and 25 Sep
    2026, while Twitter's never did.
    """
    names = ["XPOZ_PLATFORM_TIMEOUT"]
    if platform:
        names.insert(0, f"XPOZ_{platform.upper()}_TIMEOUT")
    for name in names:
        raw = os.getenv(name)
        if raw:
            try:
                return max(1.0, float(raw))
            except ValueError:
                continue
    return 25.0


#: One more try after this many seconds when xpoz refuses to start a search.
#: "Failed to start operation" comes back at once and the next attempt
#: usually starts: 8 Reddit searches on market 2 failed this way in 4 days.
_START_RETRY_WAIT = 3.0


def _is_start_failure(exc: BaseException) -> bool:
    return (type(exc).__name__ == "OperationFailedError"
            and "failed to start" in str(exc).lower())


def _term_match_mode(topic: Optional[str] = None) -> str:
    """How many of a multi-word query's tokens a post must contain (XPOZ_TERM_MATCH).

    The brand root (first) token is ALWAYS required so a post lands in the right
    brand lane; this only controls the remaining product tokens:
    - ``root``     : product tokens optional — brand root alone qualifies (widest
                     recall; relies on the downstream topic_alignment_score>=0.4
                     filter to suppress the extra noise). Default.
    - ``majority`` : brand root + a majority of the product tokens.
    - ``all``      : every query token must appear (original, highest precision).

    ``XPOZ_TERM_MATCH_TOPICS`` overrides the mode for named topics, as
    ``Topic A=all;Topic B=majority``. A brand whose bare name is mostly other
    things (Sunstar: a Philippine newspaper, a Mega Man boss, a lens flare)
    needs its product terms enforced while the theme groups on the same site
    keep the wide default.
    """
    if topic:
        for entry in os.getenv("XPOZ_TERM_MATCH_TOPICS", "").split(";"):
            name, sep, mode = entry.rpartition("=")
            if sep and name.strip().lower() == topic.strip().lower():
                return mode.strip().lower()
    return os.getenv("XPOZ_TERM_MATCH", "root").strip().lower()


#: Japanese kana, CJK ideographs and Hangul. Before 30 Sep 2026 the term gate
#: only read [a-z0-9], so a Japanese keyword had no tokens and every post Xpoz
#: returned for it passed unchecked: on sunstar, 5,500 posts in 30 days for the
#: Japanese brand keywords, about 1 in 20 on topic.
_CJK = "぀-ヿㇰ-ㇿ㐀-䶿一-鿿豈-﫿가-힯"
_CJK_RUN = re.compile(f"[{_CJK}]+")
_TOKEN_RE = re.compile(f"[a-z0-9']+|[{_CJK}]+")


def _norm(text: str) -> str:
    """Lowercase, with half-width katakana and full-width letters folded (NFKC)."""
    return unicodedata.normalize("NFKC", text or "").lower()


def _term_tokens(term: str) -> List[str]:
    """Meaningful words of the search query, lowercased (punctuation/&/quotes dropped).

    Latin words need two letters or more. A run of Japanese, Chinese or Korean
    script counts as one word at any length, since one kanji can be a word.
    """
    return [t for t in _TOKEN_RE.findall(_norm(term))
            if len(t) >= 2 or _CJK_RUN.fullmatch(t)]


def _tok_present(tok: str, hay: str) -> bool:
    """Word-start match with light plural/singular tolerance.

    ``tok`` matches at a word start and may be a prefix of a longer word, so
    "wiley" hits "#Wiley"/"@wileyglobal"/"WileyGlobal". A trailing-``s`` stem
    variant is also tried so "publications" matches "publication" and vice-versa.
    Japanese and Chinese are written without spaces, so a CJK token matches
    anywhere in the text ("サンスター" inside "株式会社サンスター").
    """
    if _CJK_RUN.fullmatch(tok):
        return tok in hay
    variants = {tok, tok[:-1] if tok.endswith("s") and len(tok) > 4 else tok + "s"}
    return any(re.search(r"(?<![a-z0-9])" + re.escape(v), hay) for v in variants)


def _post_matches_terms(row: Dict, tokens: List[str], topic: Optional[str] = None) -> bool:
    """True when the post matches the query per the configured match mode.

    Xpoz keyword search is loose: a multi-word query like "Wiley eBooks"
    returns posts containing ANY of the words — which put a French Sony/
    PlayStation ebook complaint into the Wiley brand lane. The brand root
    (first) token is always required so a post stays in the right brand lane;
    XPOZ_TERM_MATCH decides how many of the remaining product tokens are needed.
    The author handle / subreddit count as brand context alongside the text.
    """
    if not tokens:
        return True
    meta = row.get("social_meta") or {}
    hay = _norm(" ".join(str(x) for x in (
        row.get("title"), row.get("summary"),
        meta.get("author"), meta.get("subreddit")) if x))

    root, rest = tokens[0], tokens[1:]
    if not _tok_present(root, hay):
        return False
    if not rest:
        return True

    mode = _term_match_mode(topic)
    if mode == "root":
        return True
    matched = sum(1 for t in rest if _tok_present(t, hay))
    if mode == "majority":
        return 2 * matched >= len(rest)
    return matched == len(rest)  # "all" (default fall-through): every token present


class XpozCollector(ArticleCollector):
    """Collector for social posts via the xpoz.ai SDK (one search per platform)."""

    provider_name = "xpoz"

    def __init__(self, platforms: Optional[List[str]] = None,
                 theme: Optional[Dict] = None):
        """``theme`` turns this into a Reddit theme collector (see
        :meth:`_collect_theme`): ``{"subreddits": [...], "phrases": [...],
        "market_id": int}``."""
        self.theme = theme if theme and theme.get("subreddits") else None
        self._theme_lock = threading.Lock()
        self._theme_rows: Optional[List[Dict]] = None
        self._theme_returned: set = set()
        self._theme_calls = 0
        self._theme_diag: Dict = {}
        self.api_key = _api_key()
        if not self.api_key:
            raise ValueError(
                "Xpoz API key not configured. Set XPOZ_API_KEY environment variable."
            )
        # Explicit platform list (per-group setting) wins over the
        # XPOZ_PLATFORMS env default; unknown names are dropped.
        if platforms:
            want = [p.strip().lower() for p in platforms if p and p.strip()]
            self.platforms = [p for p in want if p in _ALL_PLATFORMS] or _platforms()
        else:
            self.platforms = _platforms()
        self.requests_today = 0  # rate-counter expected by keyword_monitor logging
        logger.info("XpozCollector initialized (platforms=%s)", ",".join(self.platforms))

    async def search_articles(
        self,
        query: str,
        topic: str,
        max_results: int = 10,
        start_date: Optional[datetime] = None,
        end_date: Optional[datetime] = None,
        language: str = "en",
        locale: Optional[str] = None,
        domains: Optional[List[str]] = None,
        exclude_domains: Optional[List[str]] = None,
        sort_by: Optional[str] = None,
        source_ids: Optional[List[str]] = None,
        exclude_source_ids: Optional[List[str]] = None,
        categories: Optional[List[str]] = None,
        exclude_categories: Optional[List[str]] = None,
        search_fields: Optional[List[str]] = None,
        page: int = 1,
    ) -> List[Dict]:
        """Search each configured platform for ``query`` and return standardized dicts.

        ``max_results`` is applied per platform, so up to ``max_results * len(platforms)``
        posts may be returned per cycle — appropriate for high-volume brand monitoring.
        Failures log and return what was found; use ``collect`` to see why.
        """
        result = await self.collect(query, topic, interval_start=start_date, interval_end=end_date,
                                    max_results=max_results)
        if result.failed:
            logger.error("Xpoz search failed: %s", result.error_message)
        return result.items

    async def collect(
        self,
        query: str,
        topic: Optional[str] = None,
        *,
        interval_start: Optional[datetime] = None,
        interval_end: Optional[datetime] = None,
        max_results: int = 10,
        continuation: Optional[Dict] = None,
        **kw,
    ) -> CollectionResult:
        """One search per platform, folded into one result. A platform that
        was out of quota, timed out or errored makes the whole run partial;
        all platforms out of quota makes it ``quota_exhausted``."""
        res = self.new_result(query, interval_start, interval_end)
        term = (query or "").strip()
        if not term:
            res.diagnostics["note"] = "empty query; no request sent"
            return self.finish(res)
        if self.theme:
            try:
                return self.finish(await asyncio.to_thread(self._collect_theme, term, topic, res))
            except Exception as e:  # noqa: BLE001
                logger.error("Xpoz theme collection failed: %s: %s", type(e).__name__, e)
                out = CollectionResult.from_exception(e, host="xpoz.ai")
                out.started_at = res.started_at
                return self.finish(out, query, interval_start, interval_end)
        per_platform = min(max(1, int(max_results or 10)), _max_per_platform())
        try:
            outcomes = await asyncio.to_thread(
                self._search_sync,
                term,
                topic,
                per_platform,
                _to_date_str(interval_start),
                _to_date_str(interval_end),
            )
        except Exception as e:  # noqa: BLE001 - best-effort collector
            logger.error("Xpoz search failed: %s: %s", type(e).__name__, e)
            out = CollectionResult.from_exception(e, host="xpoz.ai")
            out.started_at = res.started_at
            return self.finish(out, query, interval_start, interval_end)
        order = {STATUS_SUCCESS: 0, STATUS_PARTIAL: 1, STATUS_FAILED: 2}
        for outcome in sorted(outcomes, key=lambda r: order.get(r.status, 3)):
            res.merge(outcome)
        if outcomes and all(o.failed for o in outcomes):
            # merge() keeps the first route's status only when it has items;
            # with every platform failed the combination is failed.
            res.status = STATUS_FAILED
            res.coverage_complete = False
        res.diagnostics["platforms"] = list(self.platforms)
        return self.finish(res)

    def _search_sync(self, term, topic, per_platform, start_date, end_date) -> List[CollectionResult]:
        """One ``CollectionResult`` per platform. Runs in a worker thread."""
        from xpoz import XpozClient

        outcomes: List[CollectionResult] = []
        tokens = _term_tokens(term) if _strict_terms_enabled() else []
        client = XpozClient(self.api_key, check_update=False)
        # Cap each platform's blocking SDK call so one slow/hung platform can't
        # burn the caller's 120s budget and discard every platform's results.
        # Sequential (max_workers=1 per submit) — no extra concurrency on the
        # shared xpoz key; worst case len(platforms) * XPOZ_PLATFORM_TIMEOUT.
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=len(self.platforms) or 1)
        try:
            for plat in self.platforms:
                plat_timeout = _platform_timeout(plat)
                outcome = CollectionResult.ok([], provider=self.provider_name, scope=plat).mark_started()
                guard = QuotaGuard(self.provider_name, self.api_key, scope=f"{plat}:{term[:60]}")
                try:
                    ns = getattr(client, plat, None)
                    if ns is None:
                        continue
                    if not xpoz_budget.reserve(plat, xpoz_budget.SEARCH_COST.get(plat, 2)):
                        logger.info("Xpoz %s search skipped for '%s': %s",
                                    plat, term[:60], xpoz_budget.last_reason)
                        continue
                    blocked = guard.check()
                    if blocked is not None:
                        blocked.scope = plat
                        outcomes.append(blocked.mark_finished())
                        continue

                    def _submit():
                        return pool.submit(
                            ns.search_posts,
                            term,
                            fields=_FIELDS.get(plat),
                            start_date=start_date,
                            end_date=end_date,
                            limit=per_platform,
                        )

                    fut = _submit()
                    try:
                        try:
                            result = fut.result(timeout=plat_timeout)
                        except Exception as e:  # noqa: BLE001
                            if not _is_start_failure(e):
                                raise
                            logger.info("Xpoz %s could not start '%s'; retrying once",
                                        plat, term[:60])
                            time.sleep(_START_RETRY_WAIT)
                            fut = _submit()
                            result = fut.result(timeout=plat_timeout)
                    except concurrent.futures.TimeoutError:
                        fut.cancel()
                        guard.error("platform timeout")
                        logger.warning(
                            "Xpoz %s exceeded %.0fs for '%s' — skipping this platform, "
                            "keeping other platforms' posts",
                            plat, plat_timeout, term[:60],
                        )
                        fail = CollectionResult.from_exception(
                            concurrent.futures.TimeoutError(f"xpoz {plat} exceeded {plat_timeout:.0f}s"),
                            host="xpoz.ai", scope=plat)
                        fail.started_at = outcome.started_at
                        outcomes.append(fail.mark_finished())
                        continue
                    guard.ok()
                    posts = getattr(result, "data", None) or []
                    mapper = getattr(self, f"_map_{plat}")
                    dropped = 0
                    outcome.counts.received = len(posts)
                    for post in posts[:per_platform]:
                        row = mapper(post, topic)
                        if not row:
                            outcome.counts.invalid += 1
                            continue
                        if tokens and not _post_matches_terms(row, tokens, topic):
                            dropped += 1
                            continue
                        outcome.items.append(row)
                    outcome.counts.filtered = dropped
                    if len(posts) >= per_platform:
                        # A full page from a provider that does not page for
                        # us has no proven end, and asking again returns the
                        # same page, so it is a page cap (see contracts).
                        outcome.coverage_complete = False
                        outcome.truncated_reason = "page_cap"
                    logger.info(
                        "Xpoz %s returned %d posts for '%s'%s",
                        plat, len(posts), term[:60],
                        f" ({dropped} dropped: missing query terms)" if dropped else "",
                    )
                    outcomes.append(outcome.mark_finished())
                except Exception as e:  # noqa: BLE001 - one platform failing shouldn't kill the rest
                    logger.warning("Xpoz %s search error: %s: %s", plat, type(e).__name__, e)
                    if _is_usage_limit(e):
                        until = guard.exhausted(detail=describe_exception(e))
                        fail = guard.result_for_exhaustion(until, f"xpoz {plat}: {e}")
                        fail.scope = plat
                    else:
                        guard.error(describe_exception(e))
                        fail = CollectionResult.from_exception(e, host="xpoz.ai", scope=plat)
                    fail.started_at = outcome.started_at
                    outcomes.append(fail.mark_finished())
        finally:
            # Don't block on a hung search_posts thread; it dies with the process.
            pool.shutdown(wait=False, cancel_futures=True)
            # client.close() joins in-flight HTTP requests, so a still-hung
            # platform thread makes it block for the whole 120s wrapper budget —
            # discarding the posts we DID collect. Close in a daemon thread we
            # never wait on so _search_sync returns as soon as the loop is done.
            threading.Thread(target=_safe_close, args=(client,), daemon=True).start()
        self.requests_today += len(self.platforms)
        return outcomes

    # -- Reddit themes (docs/SPEC_reddit_seeding_detection.md, 6.13-6.14) ------

    def _theme_fetch(self) -> List[Dict]:
        """Read each of the theme's subreddits once per group check, and keep
        the posts that pass the theme filter.

        Route B of the spec: ``get_subreddit_with_posts`` returns a
        subreddit's latest 100 posts for 2 credits, which covered four days of
        r/cybersecurity, the busiest of them (27 Oct 2026). Searching each
        phrase inside each subreddit (route A) returned 0 to 6 posts a call.
        Each call is charged to the site's daily theme allowance
        (XPOZ_REDDIT_DAILY_CREDITS, default 100); when it is spent the rest of
        the subreddits wait for tomorrow and the run is partial.
        """
        with self._theme_lock:
            if self._theme_rows is not None:
                return self._theme_rows
            from xpoz import XpozClient
            from app.services import market_seeding as ms
            from app.services import paid_call_guard

            theme = self.theme or {}
            subs = [str(x).strip().removeprefix("r/") for x in theme.get("subreddits") or []
                    if str(x).strip()]
            phrases = [str(x) for x in theme.get("phrases") or [] if str(x).strip()]
            matchers = _theme_matchers(theme.get("market_id"))
            diag = {"subreddits": len(subs), "read": 0, "received": 0, "kept": 0,
                    "discarded": 0, "skipped_budget": [], "failed": {}, "by_subreddit": {}}
            rows: List[Dict] = []
            why = paid_call_guard.refuse("xpoz", self.api_key)
            if why:
                diag["paused"] = why
                self._theme_rows, self._theme_diag = rows, diag
                return rows
            client = XpozClient(self.api_key, check_update=False)
            try:
                for sub in subs:
                    if not xpoz_budget.reserve(xpoz_budget.REDDIT_THEME, xpoz_budget.SEARCH_COST["reddit"]):
                        diag["skipped_budget"].append(sub)
                        continue
                    try:
                        res = client.reddit.get_subreddit_with_posts(sub, post_fields=_FIELDS["reddit"])
                    except Exception as e:  # noqa: BLE001
                        diag["failed"][sub] = str(e)[:200]
                        if _is_usage_limit(e):
                            paid_call_guard.report("xpoz", self.api_key, status=None, body=str(e))
                            break
                        continue
                    diag["read"] += 1
                    kept = 0
                    posts = list(getattr(res, "posts", None) or [])
                    diag["received"] += len(posts)
                    for post in posts:
                        row = self._map_reddit(post, None)
                        if not row:
                            continue
                        meta = row.get("social_meta") or {}
                        check = ms.Post(uri=row["url"], author="", time=None,
                                        subreddit=str(meta.get("subreddit") or sub).lower(),
                                        title=row.get("title") or "", body=row.get("summary") or "")
                        if ms.theme_filter(check, subs, phrases, matchers):
                            rows.append(row)
                            kept += 1
                    diag["kept"] += kept
                    diag["discarded"] += len(posts) - kept
                    diag["by_subreddit"][sub] = {"received": len(posts), "kept": kept}
            finally:
                threading.Thread(target=_safe_close, args=(client,), daemon=True).start()
            logger.info("Xpoz theme: read %d of %d subreddits, kept %d of %d posts%s",
                        diag["read"], len(subs), diag["kept"], diag["received"],
                        f", {len(diag['skipped_budget'])} skipped (daily allowance spent)"
                        if diag["skipped_budget"] else "")
            self._theme_rows, self._theme_diag = rows, diag
            return rows

    def _collect_theme(self, term: str, topic: Optional[str], res: CollectionResult) -> CollectionResult:
        """Posts for one of the theme's phrases. The subreddits are read on the
        first call of the group check; each kept post is returned once, with
        the first phrase it contains, and posts kept only for naming a vendor
        come back with the first call."""
        import re as _re
        rows = self._theme_fetch()
        first = self._theme_calls == 0
        self._theme_calls += 1
        phrases = [str(x) for x in (self.theme or {}).get("phrases") or [] if str(x).strip()]

        def _has(phrase: str, text: str) -> bool:
            words = [_re.escape(w) for w in phrase.split() if w]
            return bool(words) and bool(_re.search(
                r"(?<![\w-])" + r"\s+".join(words) + r"(?![\w-])", text, _re.I))

        out = []
        for row in rows:
            if row["url"] in self._theme_returned:
                continue
            text = f"{row.get('title') or ''} {row.get('summary') or ''}"
            mine = _has(term, text)
            if not mine and first and not any(_has(p, text) for p in phrases):
                mine = True  # kept for naming a vendor
            if mine:
                row = dict(row)
                row["topic"] = topic
                out.append(row)
                self._theme_returned.add(row["url"])
        diag = self._theme_diag
        res.items.extend(out)
        res.counts.received = len(out)
        res.provider = self.provider_name
        res.scope = "reddit_theme"
        if first:
            res.diagnostics["theme"] = diag
            res.counts.filtered = int(diag.get("discarded") or 0)
        if diag.get("skipped_budget") or diag.get("failed") or diag.get("paused"):
            res.status = STATUS_PARTIAL
            res.coverage_complete = False
            res.truncated_reason = "budget" if diag.get("skipped_budget") else "provider_error"
        return res

    # -- per-platform mappers -> standardized article dict --------------------

    def _row(self, *, title, body, author, pub, url, platform, external_id, topic, meta):
        """One standardized row for a social post.

        A post with no public permalink is still a post. The ingest path
        keys articles by URI, so such a row gets the internal identity
        ``xpoz://<platform>/<external_id>`` as its ``url``: two posts stay
        two rows, the scheme is not http(s) so nothing ever tries to fetch
        it, and ``social_meta["permalink"]`` is None until a later
        observation supplies the real link (work package 5). A row with no
        external id at all cannot be identified and is dropped.
        """
        if not external_id:
            return None
        external_id = str(external_id)
        # social_meta carries what the ingest pipeline would otherwise discard:
        # normalized engagement (likes/reposts/comments/plays) + a thumbnail URL.
        social_meta = {"platform": platform, "external_id": external_id}
        if author:
            social_meta["author"] = author
        for k, v in (meta or {}).items():
            if v is not None and v != "":
                social_meta[k] = v
        raw = {"platform": platform, "external_id": external_id, "provider": "xpoz"}
        if url:
            social_meta["permalink"] = url
        else:
            url = f"xpoz://{platform}/{external_id}"
            social_meta["permalink"] = None
            raw["permalink_missing"] = True
        return {
            "title": _clean(title, 300) or (body[:120] if body else platform),
            "summary": body,
            "content": body,
            "content_kind": CONTENT_SOCIAL_POST,
            "authors": [author] if author else [],
            "published_date": pub,
            "url": url,
            "source": f"xpoz:{platform}",
            "topic": topic,
            "social_meta": social_meta,
            "raw_data": raw,
        }

    def _map_twitter(self, p, topic):
        author = getattr(p, "author_username", None)
        pid = getattr(p, "id", None)
        handle = author or "i"
        url = f"https://x.com/{handle}/status/{pid}" if pid else None
        media = getattr(p, "media_urls", None)
        return self._row(
            title=getattr(p, "text", None),
            body=_clean(getattr(p, "text", None)),
            author=author,
            pub=_pub_iso(p),
            url=url,
            platform="twitter",
            external_id=pid,
            topic=topic,
            meta={
                "likes": getattr(p, "like_count", None),
                "reposts": getattr(p, "retweet_count", None),
                "comments": getattr(p, "reply_count", None),
                "thumbnail": _clean_url(
                    media[0] if isinstance(media, (list, tuple)) and media else None),
            },
        )

    def _map_reddit(self, p, topic):
        permalink = getattr(p, "permalink", None)
        pid = getattr(p, "id", None)
        url = getattr(p, "post_url", None)
        if not url and permalink:
            url = permalink if permalink.startswith("http") else "https://www.reddit.com" + permalink
        if not url:
            url = getattr(p, "url", None) or (f"https://redd.it/{pid}" if pid else None)
        title = getattr(p, "title", None)
        body = _clean(getattr(p, "selftext", None)) or _clean(title)
        thumb = getattr(p, "thumbnail", None)
        if not (isinstance(thumb, str) and thumb.startswith("http")):
            thumb = None  # reddit uses 'self'/'default'/'nsfw' placeholders
        return self._row(
            title=title,
            body=body,
            author=getattr(p, "author_username", None),
            pub=_pub_iso(p),
            url=url,
            platform="reddit",
            external_id=getattr(p, "id", None),
            topic=topic,
            meta={
                "subreddit": getattr(p, "subreddit_name", None),
                "likes": getattr(p, "score", None),
                "comments": getattr(p, "comments_count", None),
                "thumbnail": thumb,
            },
        )

    def _map_instagram(self, p, topic):
        """An Instagram post. The profile URL is never used as the post URL:
        it stands for every post by that account, and using it collapsed
        distinct posts into one record at dedup (work package 5). Without
        ``code_url`` the row keeps the account URL beside the post id and
        gets the internal identity from ``_row``."""
        caption = _clean(getattr(p, "caption", None))
        username = getattr(p, "username", None)
        url = _clean_url(getattr(p, "code_url", None))
        account_url = f"https://www.instagram.com/{username}/" if username else None
        return self._row(
            title=caption,
            body=caption,
            author=username,
            pub=_pub_iso(p),
            url=url,
            platform="instagram",
            external_id=getattr(p, "id", None),
            topic=topic,
            meta={
                "account_url": account_url,
                "likes": getattr(p, "like_count", None),
                "comments": getattr(p, "comment_count", None),
                "media_type": getattr(p, "media_type", None),
                "thumbnail": getattr(p, "image_url", None),
            },
        )

    def _map_tiktok(self, p, topic):
        desc = _clean(getattr(p, "description", None))
        username = getattr(p, "username", None)
        pid = getattr(p, "id", None)
        url = getattr(p, "video_url", None)
        if not url and username and pid:
            url = f"https://www.tiktok.com/@{username}/video/{pid}"
        return self._row(
            title=desc,
            body=desc,
            author=username,
            pub=_pub_iso(p),
            url=url,
            platform="tiktok",
            external_id=pid,
            topic=topic,
            meta={
                "likes": getattr(p, "like_count", None),
                "comments": getattr(p, "comment_count", None),
                "plays": getattr(p, "play_count", None),
                "thumbnail": getattr(p, "video_thumbnail", None),
            },
        )

    async def fetch_article_content(self, url: str) -> Optional[Dict]:
        """Xpoz posts are self-contained (search returns full text) — no re-fetch."""
        return None
