"""Social account profiles — lean, xpoz-powered per-account brand intelligence.

Given a social handle (X / Reddit / Instagram / TikTok), build a lean profile:
identity + reach (followers/engagement), recent post history, brand-relative
sentiment (via SocialEvalService), and an LLM summary + topics + brand-context.
Persisted to `social_accounts`. Built ON-DEMAND only (never bulk/auto) for cost.

No threat/dimensional/AI-tell/MBFC machinery — that was deliberately dropped for
the brand use-case (see Phase 2 plan). Reddit degrades to profile-stats only
(xpoz exposes no reddit post-history/connections API).
"""
import os
import re
import json
import asyncio
import logging
import threading
import concurrent.futures
from datetime import datetime, timezone
from typing import Dict, List, Optional

from sqlalchemy import text as sql_text

logger = logging.getLogger(__name__)

_PLATFORMS = ("twitter", "reddit", "instagram", "tiktok", "bluesky")
#: A profile that sells marketing services, whatever the model called it.
_MARKETER = re.compile(r"\bseo\b|growth\s+hack|digital\s+marketing|"
                       r"marketing\s+(consultant|expert|agency)", re.I)
# An account run by software: feed and RSS bots, auto-posters, moderator bots,
# news tickers. The model read them as people: on 14 Oct 2026 aisecwire's
# voices card listed reddit/ClaudeAI-mod-bot as a practitioner, and bugfixing
# had skypilot-bot, cscr-bot and a dozen news-mirror bots as analyst / press.
# Strict on purpose, since a person called Talbot is not a bot.
_BOT_NAME_PARTS = {"bot", "bots"}
_BOT_HANDLES = {"automoderator"}
#: "<word>bot" counts only for these words, so "jtalbot" and "abbot" do not.
_BOT_PREFIXES = ("feed", "news", "rss", "sec", "infosec", "cyber", "cve", "mod", "auto",
                 "post", "repost", "alert", "arxiv", "paper", "crawl", "headline", "ticker",
                 "deal", "job", "price", "zpravo", "link", "digest", "update")
_BOT_LABEL = re.compile(r"\[bot\]|\(bot\)|:bot:", re.I)
_BOT_BIO = re.compile(
    r"\b(?:i am|i'm|this is|just|only) an? (?:\w+ )?bot\b|\bunofficial bot\b|\bbot account\b"
    r"|\bautomat(?:ed|ic|ically) (?:account|bot|feed|news|posts?|posting|reposts?)\b"
    r"|\bautomatically (?:posts?|shares?|reposts?|publishes)\b|\bposts? automatically\b"
    r"|\brss[ -]?feed\b|\bfrom (?:the|its|their) rss\b|\bdal feed rss\b", re.I)


def _name_parts(value: str) -> List[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", value or "")
    return [w for w in re.split(r"[^a-z0-9]+", spaced.lower()) if w]


def looks_automated(handle: Optional[str], display_name: Optional[str] = None,
                    bio: Optional[str] = None) -> Optional[str]:
    """Why this account reads as software, or None when it reads as a person
    or an organisation."""
    if (handle or "").strip().lower() in _BOT_HANDLES:
        return f"handle '{handle}'"
    for part in _name_parts(handle or "") + _name_parts(display_name or ""):
        if part in _BOT_NAME_PARTS:
            return f"name part '{part}'"
        if part.endswith("bot") and part[:-3] in _BOT_PREFIXES:
            return f"name part '{part}'"
    if _BOT_LABEL.search(display_name or ""):
        return "bot label in the display name"
    m = _BOT_BIO.search(bio or "")
    if m:
        return f"bio says '{m.group(0)}'"
    return None


#: Roles that put an account on a market's voices card. A bot read as one of
#: these is moved to promoter_or_bot; vendor, reseller and investor readings
#: stand, because a vendor's product account named "...bot" is still the
#: vendor's, and that reading feeds vendor linking.
_PERSON_ROLES = ("practitioner", "analyst_or_press")

# The part an account plays in a market, when profiled for one. Stored in
# social_accounts.metadata as market_role / market_org / market.
MARKET_ROLES = ("vendor", "vendor_staff", "practitioner", "analyst_or_press",
                "reseller", "promoter_or_bot", "investor", "unrelated")
# Audience words the model sometimes writes in the market-role slot. Each is
# a person in the market's field, which is what "practitioner" means, so the
# role is read as practitioner and the word kept as the audience. On abm,
# @thedigitalcreatress came back role "professional" twice and was stored
# with no role at all (9 Oct 2026).
_FIELD_AUDIENCE_WORDS = {"patient", "clinician", "caregiver", "customer", "professional",
                         "academic", "dental_professional", "researcher"}
# Audience words with a market role of their own. Every other person-type word
# in the site's audience list (wileytest's "reader", "librarian", "student")
# is someone in the market's field, i.e. a practitioner. Words with no safe
# market role stay unmapped.
_AUDIENCE_TO_ROLE = {"journalist": "analyst_or_press", "employee": "vendor_staff",
                     "brand": "vendor", "retailer": "reseller"}
_NO_MARKET_ROLE = {"unknown", "competitor", "unclassified"}


def _role_from_audience_word(word: str) -> Optional[str]:
    """The market role an audience word written in the role slot stands for."""
    if word in _AUDIENCE_TO_ROLE:
        return _AUDIENCE_TO_ROLE[word]
    if word in _NO_MARKET_ROLE:
        return None
    try:
        from app.services.social_eval_service import author_roles
        site = set(author_roles())
    except ImportError:
        site = set()
    return "practitioner" if word in (site | _FIELD_AUDIENCE_WORDS) else None
_HAS_POST_HISTORY = {"twitter", "instagram", "tiktok", "bluesky"}  # reddit: none via xpoz
_BSKY_API = "https://public.api.bsky.app/xrpc"  # bluesky is NOT xpoz — use its public API

# Explicit get_user field sets (xpoz returns a minimal default projection otherwise).
_USER_FIELDS = {
    "twitter": ["id", "username", "name", "description", "followers_count",
                "following_count", "tweet_count", "media_count", "profile_image_url",
                "verified", "is_verified", "created_at"],
    "reddit": ["id", "username", "profile_description", "profile_title", "link_karma",
               "comment_karma", "total_karma", "profile_pic_url", "verified",
               "created_at_date"],
    "instagram": ["id", "username", "full_name", "biography", "follower_count",
                  "following_count", "media_count", "profile_pic_url", "is_verified",
                  "external_url"],
    "tiktok": ["id", "username", "nickname", "signature", "follower_count",
               "following_count", "post_count", "avatar", "is_verified", "region",
               "created_at"],
}
_POST_FIELDS = {
    # NB: do NOT request `created_at` — xpoz's pydantic model rejects posts whose
    # created_at is an int epoch (old posts), failing the whole fetch. Use created_at_date.
    "twitter": ["id", "text", "like_count", "retweet_count", "reply_count",
                "media_urls", "created_at_date"],
    "instagram": ["id", "caption", "code_url", "image_url", "like_count",
                  "comment_count", "created_at_date"],
    "tiktok": ["id", "description", "video_url", "video_thumbnail", "like_count",
               "comment_count", "play_count", "created_at_date"],
}


def _api_key() -> Optional[str]:
    return os.getenv("XPOZ_API_KEY") or os.getenv("PROVIDER_XPOZ_API_KEY")


def norm_handle(platform: str, handle: str) -> str:
    h = (handle or "").strip()
    h = re.sub(r"^https?://(www\.)?[^/]+/", "", h)      # strip profile URL prefix
    h = h.lstrip("@").lstrip("/").rstrip("/")   # "/u/name" from the Reddit RSS collector
    if platform == "reddit":
        h = re.sub(r"^(u|user)/", "", h, flags=re.IGNORECASE)
    return h.split("/")[0].lower()


def _pub_iso(p) -> str:
    ca = getattr(p, "created_at", None)
    if isinstance(ca, (int, float)) and ca:
        try:
            return datetime.fromtimestamp(ca, tz=timezone.utc).isoformat()
        except (OverflowError, OSError, ValueError):
            pass
    if isinstance(ca, str) and ca.strip():
        return ca
    return str(getattr(p, "created_at_date", "") or "")


def _clean(t: Optional[str], n: int = 600) -> str:
    return re.sub(r"\s+", " ", str(t or "")).strip()[:n]


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()



_DEFAULT_AUDIENCE_FIELD = (
    '"audience": "<exactly one of: patient (uses, is prescribed or referred to a '
    "vendor's health service), caregiver (speaks for a patient), clinician (doctor, "
    "GP, nurse, dietitian, pharmacist, therapist speaking as such), dental_professional "
    "(dentist, hygienist, orthodontist, dental clinic or dental student), customer (end "
    "user or buyer of a non-health product), academic, professional (works in the "
    "field but not for a vendor: analyst, commissioner, partner organisation), "
    "employee (of a vendor), journalist, investor, retailer (a shop, pharmacy, online "
    "seller or distributor selling vendors' products), brand (a vendor's own or affiliate "
    'account), unknown>"'
)


def _audience_field() -> str:
    """The "audience" line of the profile prompt, listing this site's roles.

    The standard text names the health and consumer roles; a site with its own
    persona set (voices_personas, e.g. a publisher) lists that set instead.
    """
    from app.services import voices_personas
    alt = voices_personas.active_set()
    if alt is None:
        return _DEFAULT_AUDIENCE_FIELD
    roles = ", ".join(f"{k} ({v[0].lower() + v[1:]})" for k, v in alt.reasons.items())
    return '"audience": "<exactly one of: ' + roles + '>"'

def lookup_timeout() -> float:
    """How long one provider lookup may take, in seconds (env
    XPOZ_LOOKUP_TIMEOUT, default 120: a profile is two Xpoz calls, and the
    collector allows 25 for one search).

    Before this cap a call that never answered waited forever. On aisecurity a
    Twitter profile lookup started 31 Oct 2026 at 11:28 was still waiting on
    3 Nov, and the market tick that awaited it waited with it: no map run, no
    chart freeze and no weekly post for the week of 26 Oct. The lookup runs
    in a thread the cap cannot stop, so the thread is left to the provider
    and the caller moves on."""
    try:
        return float(os.getenv("XPOZ_LOOKUP_TIMEOUT") or 120)
    except ValueError:
        return 120.0


async def _capped(fn, *args, what: str):
    """``fn`` on a thread of its own, abandoned after ``lookup_timeout()``
    seconds with ProfileLookupUnavailable.

    Not ``asyncio.to_thread``: that uses the loop's default executor, and the
    market tick runs each tick under ``asyncio.run``, whose shutdown joins
    the default executor's threads. A hung lookup there would hold the tick
    at shutdown (five minutes on Python 3.12) after the cap had already
    fired. A daemon thread is left to the provider and holds nothing."""
    cap = lookup_timeout()
    done: concurrent.futures.Future = concurrent.futures.Future()

    def _work() -> None:
        try:
            result = fn(*args)
        except BaseException as exc:  # noqa: BLE001 - handed to the awaiter
            try:
                done.set_exception(exc)
            except concurrent.futures.InvalidStateError:
                pass
            return
        try:
            done.set_result(result)
        except concurrent.futures.InvalidStateError:
            pass  # abandoned already

    threading.Thread(target=_work, name="xpoz-lookup", daemon=True).start()
    try:
        return await asyncio.wait_for(asyncio.wrap_future(done), timeout=cap)
    except asyncio.TimeoutError:
        logger.warning("xpoz %s: no answer within %.0fs, giving up on it", what, cap)
        raise ProfileLookupUnavailable(
            f"The provider did not answer within {cap:.0f} seconds") from None


class ProfileLookupUnavailable(RuntimeError):
    """The provider could not serve the lookup right now (quota, rate limit,
    outage). Distinct from "no such account" so callers do not tell the user
    an account does not exist when the truth is that we could not ask. The
    message is user-facing and deliberately says nothing about credits or
    quotas."""

    USER_MESSAGE = ("Account lookup is temporarily unavailable. "
                    "Please try again in a few minutes.")

    def __init__(self, reason: str = ""):
        super().__init__(self.USER_MESSAGE)
        self.reason = reason


class SocialProfileService:
    def __init__(self):
        self.api_key = _api_key()

    # ---- xpoz fetch (sync, runs in a worker thread) -----------------------

    @staticmethod
    def _charge(platform: str, credits: int) -> bool:
        """Count a lookup's credits in the shared Xpoz credit file. Refuses
        (False) only where the site set an allowance for the platform and it
        is spent; elsewhere the credits are recorded and the lookup goes ahead,
        because a profile lookup is asked for by a person in the UI."""
        from app.services import xpoz_budget
        if platform in xpoz_budget.BUDGETED and xpoz_budget.allowances().get(platform, 0) > 0:
            return xpoz_budget.reserve(platform, credits)
        xpoz_budget.record(platform, credits)
        return True

    def _fetch_sync(self, platform: str, handle: str, max_posts: int) -> Optional[Dict]:
        from app.services import paid_call_guard, xpoz_budget
        # The shared Xpoz pause applies here too: a lookup used to call Xpoz
        # while every collector was paused for running out of credits.
        why = paid_call_guard.refuse("xpoz", self.api_key)
        if why:
            raise ProfileLookupUnavailable(why)
        if not self._charge(platform, xpoz_budget.SEARCH_COST.get(platform, 2)):
            raise ProfileLookupUnavailable(xpoz_budget.last_reason or f"{platform} daily allowance spent")
        from xpoz import XpozClient
        client = XpozClient(self.api_key, check_update=False)
        try:
            ns = getattr(client, platform, None)
            if ns is None:
                return None
            try:
                user = ns.get_user(handle, fields=_USER_FIELDS.get(platform))
            except Exception as e:  # noqa: BLE001
                # Only a malformed handle means "no such account" here. Every
                # other failure (usage limit, 429, outage) is the provider not
                # answering, and used to fall through to "No X account found"
                # in the UI (oviva, 2026-09-08, during an xpoz quota outage).
                msg = str(e)
                if "Validation failed" in msg or "Invalid" in msg:
                    logger.info("xpoz get_user(%s/%s): rejected handle: %s", platform, handle, msg[:160])
                    return None
                logger.warning("xpoz get_user(%s/%s) unavailable: %s", platform, handle, msg[:200])
                paid_call_guard.report("xpoz", self.api_key, status=getattr(e, "status_code", None), body=msg)
                raise ProfileLookupUnavailable(msg) from e
            if user is None:
                return None
            ident = self._map_identity(platform, user)
            posts: List[Dict] = []
            if platform in _HAS_POST_HISTORY and self._charge(
                    platform, xpoz_budget.lookup_cost(platform, max_posts)):
                try:
                    fetch = ns.get_posts_by_author if platform == "twitter" else ns.get_posts_by_user
                    res = fetch(handle, fields=_POST_FIELDS.get(platform), limit=max_posts)
                    posts = [self._map_post(platform, p) for p in (getattr(res, "data", None) or [])]
                    posts = [p for p in posts if p]
                except Exception as e:  # noqa: BLE001
                    logger.warning("xpoz post history (%s/%s) failed: %s", platform, handle, e)
            ident["posts"] = posts
            return ident
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    def fetch_identity(self, db, platform: str, handle: str) -> str:
        """Look up only an account's identity (creation date), for the seeding
        detector. One ``get_user`` call through the same guard and credit
        record as a profile lookup, with no posts and no model call.

        Returns "found", "not_found" or "rejected" (a malformed handle).
        Raises :class:`ProfileLookupUnavailable` when Xpoz cannot answer, so
        the caller records "not looked up", never "not found".

        Writes narrowly: a profile's summary, topics, sample posts and brand
        context are left as they are, which ``_upsert`` would overwrite.
        """
        from app.services import paid_call_guard, xpoz_budget
        why = paid_call_guard.refuse("xpoz", self.api_key)
        if why:
            raise ProfileLookupUnavailable(why)
        if not self._charge(platform, xpoz_budget.SEARCH_COST.get(platform, 2)):
            raise ProfileLookupUnavailable(xpoz_budget.last_reason or f"{platform} daily allowance spent")
        canon = norm_handle(platform, handle)
        from xpoz import XpozClient
        client = XpozClient(self.api_key, check_update=False)
        try:
            ns = getattr(client, platform, None)
            if ns is None:
                return "rejected"
            try:
                user = ns.get_user(handle, fields=_USER_FIELDS.get(platform))
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                if "Validation failed" in msg or "Invalid" in msg:
                    return "rejected"
                if "not found" in msg.lower() or getattr(e, "status_code", None) == 404:
                    user = None
                else:
                    paid_call_guard.report("xpoz", self.api_key,
                                           status=getattr(e, "status_code", None), body=msg)
                    raise ProfileLookupUnavailable(msg) from e
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass
        # Xpoz answers a deleted or never-existing Reddit account with an empty
        # record, every field None, rather than an error (WatestacyrDisal881,
        # 27 Oct 2026).
        if user is not None and not (getattr(user, "id", None) or getattr(user, "username", None)):
            user = None

        conn = db._temp_get_connection()
        now = _now()
        if user is None:
            conn.execute(sql_text("""
                INSERT INTO social_accounts (platform, handle, handle_canonical, created_at, metadata)
                VALUES (:p, :h, :c, :now, jsonb_build_object('xpoz_not_found_at', CAST(:now AS text)))
                ON CONFLICT (platform, handle_canonical) DO UPDATE SET
                  metadata = COALESCE(social_accounts.metadata, '{}'::jsonb)
                             || jsonb_build_object('xpoz_not_found_at', CAST(:now AS text))
            """), {"p": platform, "h": handle, "c": canon, "now": now})
            conn.commit()
            return "not_found"
        ident = self._map_identity(platform, user)
        created = ident.get("account_created_at")
        conn.execute(sql_text("""
            INSERT INTO social_accounts (platform, handle, handle_canonical, profile_url,
                                         account_created_at, created_at, metadata)
            VALUES (:p, :h, :c, :url, :created, :now,
                    jsonb_build_object('xpoz_identity_at', CAST(:now AS text)))
            ON CONFLICT (platform, handle_canonical) DO UPDATE SET
              handle = EXCLUDED.handle,
              account_created_at = COALESCE(EXCLUDED.account_created_at,
                                            social_accounts.account_created_at),
              metadata = (COALESCE(social_accounts.metadata, '{}'::jsonb) - 'xpoz_not_found_at')
                         || jsonb_build_object('xpoz_identity_at', CAST(:now AS text))
        """), {"p": platform, "h": ident.get("handle") or handle, "c": canon,
               "url": ident.get("profile_url"),
               "created": str(created)[:10] if created else None, "now": now})
        conn.commit()
        return "found"

    def _map_identity(self, platform: str, u) -> Dict:
        g = lambda *names: next((getattr(u, n) for n in names if getattr(u, n, None) not in (None, "")), None)  # noqa: E731
        username = g("username") or ""
        if platform == "twitter":
            base = {"display_name": g("name"), "bio": g("description"),
                    "followers_count": g("followers_count"), "following_count": g("following_count"),
                    "posts_count": g("tweet_count"), "avatar_url": g("profile_image_url"),
                    "verified": bool(g("verified") or g("is_verified")),
                    "account_created_at": g("created_at"),
                    "profile_url": f"https://x.com/{username}"}
        elif platform == "reddit":
            base = {"display_name": g("profile_title") or username, "bio": g("profile_description"),
                    "followers_count": None, "following_count": None,
                    "posts_count": g("link_karma"),  # reddit has no post count; surface link karma
                    "avatar_url": g("profile_pic_url"), "verified": bool(g("verified")),
                    "account_created_at": g("created_at_date"),
                    "profile_url": f"https://www.reddit.com/user/{username}"}
        elif platform == "instagram":
            base = {"display_name": g("full_name"), "bio": g("biography"),
                    "followers_count": g("follower_count"), "following_count": g("following_count"),
                    "posts_count": g("media_count"), "avatar_url": g("profile_pic_url"),
                    "verified": bool(g("is_verified")), "account_created_at": None,
                    "profile_url": f"https://www.instagram.com/{username}/"}
        else:  # tiktok
            base = {"display_name": g("nickname"), "bio": g("signature"),
                    "followers_count": g("follower_count"), "following_count": g("following_count"),
                    "posts_count": g("post_count"), "avatar_url": g("avatar"),
                    "verified": bool(g("is_verified")), "account_created_at": g("created_at"),
                    "profile_url": f"https://www.tiktok.com/@{username}"}
        base["handle"] = username or handle_of(u)
        base["platform"] = platform
        return base

    def _map_post(self, platform: str, p) -> Optional[Dict]:
        pid = getattr(p, "id", None)
        if not pid:
            return None
        if platform == "twitter":
            text_ = _clean(getattr(p, "text", None), 4000)
            media = getattr(p, "media_urls", None)
            return {"id": str(pid), "text": text_, "created_at": _pub_iso(p),
                    "likes": getattr(p, "like_count", None), "reposts": getattr(p, "retweet_count", None),
                    "comments": getattr(p, "reply_count", None),
                    "thumbnail": media[0] if isinstance(media, (list, tuple)) and media else None,
                    "url": f"https://x.com/i/status/{pid}"}
        if platform == "instagram":
            return {"id": str(pid), "text": _clean(getattr(p, "caption", None), 4000), "created_at": _pub_iso(p),
                    "likes": getattr(p, "like_count", None), "comments": getattr(p, "comment_count", None),
                    "thumbnail": getattr(p, "image_url", None), "url": getattr(p, "code_url", None)}
        # tiktok
        return {"id": str(pid), "text": _clean(getattr(p, "description", None), 4000), "created_at": _pub_iso(p),
                "likes": getattr(p, "like_count", None), "comments": getattr(p, "comment_count", None),
                "plays": getattr(p, "play_count", None), "thumbnail": getattr(p, "video_thumbnail", None),
                "url": getattr(p, "video_url", None)}

    # ---- bluesky fetch (public AT-proto API; not xpoz) --------------------

    async def _bluesky_fetch(self, handle: str, cap: int, with_conns: bool = False) -> Optional[Dict]:
        import aiohttp
        prof, feed, follows = None, [], []
        timeout = aiohttp.ClientTimeout(total=25)
        try:
            async with aiohttp.ClientSession(timeout=timeout) as s:
                async with s.get(f"{_BSKY_API}/app.bsky.actor.getProfile", params={"actor": handle}) as r:
                    if r.status != 200:
                        return None
                    prof = await r.json()
                async with s.get(f"{_BSKY_API}/app.bsky.feed.getAuthorFeed",
                                 params={"actor": handle, "limit": str(min(cap, 100))}) as r:
                    if r.status == 200:
                        feed = (await r.json()).get("feed", []) or []
                if with_conns:
                    async with s.get(f"{_BSKY_API}/app.bsky.graph.getFollows",
                                     params={"actor": handle, "limit": "24"}) as r:
                        if r.status == 200:
                            follows = (await r.json()).get("follows", []) or []
        except Exception as e:  # noqa: BLE001
            logger.warning("bluesky fetch failed for %s: %s", handle, e)
            if prof is None:
                return None
        if not prof:
            return None
        h = prof.get("handle") or handle
        posts: List[Dict] = []
        for item in feed:
            post = (item or {}).get("post") or {}
            if not post.get("uri"):
                continue
            rec = post.get("record") or {}
            emb = post.get("embed") or {}
            imgs = emb.get("images") or (emb.get("media") or {}).get("images") or []
            thumb = imgs[0].get("thumb") if isinstance(imgs, list) and imgs else None
            rkey = str(post["uri"]).split("/")[-1]
            posts.append({
                "id": post["uri"], "text": _clean(rec.get("text"), 4000),
                "created_at": rec.get("createdAt") or post.get("indexedAt"),
                "likes": post.get("likeCount"), "reposts": post.get("repostCount"),
                "comments": post.get("replyCount"), "thumbnail": thumb,
                "url": f"https://bsky.app/profile/{h}/post/{rkey}",
            })
        return {
            "platform": "bluesky", "handle": h,
            "display_name": prof.get("displayName"), "bio": prof.get("description"),
            "avatar_url": prof.get("avatar"), "verified": False,
            "followers_count": prof.get("followersCount"), "following_count": prof.get("followsCount"),
            "posts_count": prof.get("postsCount"), "account_created_at": prof.get("createdAt"),
            "profile_url": f"https://bsky.app/profile/{h}",
            "posts": posts,
            "connections": [{"handle": f.get("handle"), "name": f.get("displayName"), "followers": None} for f in follows],
        }

    # ---- enrichment (LLM summary + topics + brand context) ----------------

    @staticmethod
    def _market_posts(db, platform: str, handle: str, limit: int = 8) -> List[str]:
        """This account's posts that the site collected about the market's vendors.

        The platform fetch returns the account's latest posts, which for a
        patient logging their weight or a GP in a prescribing thread rarely
        mention the vendor at all, so the model read 24 of 40 Oviva authors as
        "no clear connection". The posts that brought the account here are
        the evidence of its part in the market; they go in first.
        """
        try:
            conn = db._temp_get_connection()
            try:
                rows = conn.execute(sql_text("""
                    SELECT COALESCE(a.summary, a.title) AS body,
                           COALESCE(a.author_role, '') AS role
                      FROM articles a
                     WHERE LOWER(a.social_meta->>'author') = LOWER(:h)
                       AND LOWER(COALESCE(a.social_meta->>'platform',
                                          SPLIT_PART(a.news_source, ':', 2))) = LOWER(:p)
                       AND (a.author_role IS NOT NULL OR a.topic LIKE 'Brand Monitoring %'
                            OR a.topic LIKE 'Market Monitoring %')
                     ORDER BY a.publication_date DESC NULLS LAST
                     LIMIT :lim
                """), {"h": handle, "p": platform, "lim": limit}).fetchall()
            finally:
                conn.close()
            return [str(r[0]).strip()[:300] for r in rows if r[0] and str(r[0]).strip()]
        except Exception as e:  # noqa: BLE001 - evidence is an enhancement, never a blocker
            logger.debug("profile market posts lookup failed for %s/%s: %s", platform, handle, e)
            return []

    async def _summarize(self, ident: Dict, posts: List[Dict], brand: Optional[str],
                         context: Optional[str] = None,
                         market_posts: Optional[List[str]] = None) -> Dict:
        try:
            from app.ai_models import LiteLLMModel
            model = LiteLLMModel.get_instance(os.getenv("SOCIAL_EVAL_MODEL", "claude-haiku-4-5"))
        except Exception:
            model = None
        if not model:
            return {}
        sample = "\n".join(f"- {p['text'][:200]}" for p in posts[:12] if p.get("text")) or "(no post text available)"
        market_block = ""
        if context and not brand and market_posts:
            market_block = ("\n\nPOSTS BY THIS ACCOUNT ABOUT THE MARKET'S VENDORS (judge their part "
                            "in the market from these first; the recent posts only show who "
                            "they are in general):\n"
                            + "\n".join(f"- {t}" for t in market_posts[:8]))
        # A market frames the account differently from a brand: the question
        # is what part it plays in the market (vendor staff, customer, analyst,
        # reseller, promoter, bot), not whether it likes one company.
        role_fields = ""
        if context and not brand:
            brand_line = (f'The account is being profiled for the market "{context}". ')
            relation = ("<1-2 sentences on this account's part in that market: vendor "
                        "staff, customer or practitioner in the market's own field, analyst or press, reseller, "
                        "promoter or bot, or 'No clear connection.' A person using, prescribed, "
                        "referred to or treated with a vendor's product or service has a part in the "
                        "market; 'unrelated' is only for accounts whose posts never engage with it.>")
            # A fixed label beside the prose, so the reading can be tagged
            # and grouped without parsing a sentence.
            role_fields = (
                ', "role": "<exactly one of: vendor (the company\'s own account), '
                'vendor_staff (a person employed by or founding a vendor), practitioner '
                "(works in the market's field or uses its products: a clinician or patient "
                "for a health market, a security team member for a security market, a "
                "librarian or researcher for a publishing market), analyst_or_press, reseller, "
                'promoter_or_bot (also any account run by software: feed or RSS bots, '
                'auto-posters, moderator bots, news tickers, even when what they post is about '
                'the market), investor (an investor, fund or VC account), unrelated>", '
                '"organisation": "<the company the account is or works for, or null>", '
                # Which side of the market the account speaks from. "practitioner"
                # covers both the GP who prescribes and the patient on the
                # programme; the Voices view needs them apart.
                + _audience_field())
        else:
            brand_line = f'The account is being profiled in the context of the brand "{brand}". ' if brand else ""
            relation = "<1-2 sentences on this account's relationship to the brand, or 'No clear connection.' >"
        sys = (
            "You are a brand-monitoring analyst. Given a social account's bio and recent posts, "
            "produce a compact, factual profile. Respond with ONLY a JSON object: "
            '{"summary": "<2-3 sentence plain description of who this account is and what they post about>", '
            '"topics": ["<3-6 short topic tags>"], '
            f'"brand_context": "{relation}"{role_fields}}}'
            " No prose outside the JSON."
        )
        usr = (f"{brand_line}ACCOUNT: @{ident.get('handle')} ({ident.get('platform')})\n"
               f"NAME: {ident.get('display_name') or ''}\nBIO: {ident.get('bio') or ''}"
               f"{market_block}\n\nRECENT POSTS:\n{sample}")
        try:
            from fastapi.concurrency import run_in_threadpool
            content = await run_in_threadpool(model.generate_response,
                                              [{"role": "system", "content": sys}, {"role": "user", "content": usr}])
            m = re.search(r"\{[\s\S]*\}", content or "")
            obj = json.loads(m.group()) if m else {}
            topics = obj.get("topics") or []
            if isinstance(topics, str):
                topics = [topics]
            out = {"summary": obj.get("summary"), "topics": topics[:8],
                   "brand_context": obj.get("brand_context")}
            if role_fields:
                role = str(obj.get("role") or "").strip().lower().replace(" ", "_")
                aud = str(obj.get("audience") or "").strip().lower().replace(" ", "_")
                if role == "journal_society":
                    # A journal or society account. Whether it is the market
                    # vendor's own (a journal the publisher runs) needs the
                    # market's vendor list, so _resolve_journal decides later.
                    out["journal"] = True
                    role = "practitioner"
                if role not in MARKET_ROLES:
                    mapped = _role_from_audience_word(role)
                    if mapped:
                        if aud in ("", "unknown", "none", "null"):
                            aud = role
                        role = mapped
                out["role"] = role if role in MARKET_ROLES else None
                org = obj.get("organisation")
                out["organisation"] = (str(org).strip()[:120]
                                       if org and str(org).strip().lower() not in ("null", "none", "") else None)
                try:
                    from app.services.social_eval_service import author_roles
                    site_roles = author_roles()
                except ImportError:
                    site_roles = ()
                if out["role"] in ("vendor", "reseller", "promoter_or_bot"):
                    aud = "brand"   # the company's own voice, whatever it posts about
                out["audience"] = aud if aud in site_roles else None
            return out
        except Exception as e:  # noqa: BLE001
            logger.debug("profile summarize failed: %s", e)
            return {}

    async def _sentiment(self, posts: List[Dict], brand: Optional[str]) -> Dict:
        """Returns {agg: {pos,neu,neg,scored,net}, by_id: {post_id: 'positive'|...}}."""
        if not posts or not brand:
            return {"agg": None, "by_id": {}}
        try:
            from app.services.social_eval_service import SocialEvalService
            svc = SocialEvalService()
            eval_posts = [{"uri": p["id"], "title": "", "summary": p.get("text", "")} for p in posts]
            scored = await svc.evaluate_posts(eval_posts, brand)
        except Exception as e:  # noqa: BLE001
            logger.debug("profile sentiment failed: %s", e)
            return {"agg": None, "by_id": {}}
        pos = neu = neg = 0
        by_id: Dict = {}
        for s in scored:
            v = (s.get("sentiment") or "").lower()
            norm = "positive" if "pos" in v else "negative" if "neg" in v else "neutral" if "neu" in v else None
            if norm:
                by_id[s.get("uri")] = norm
            if norm == "positive": pos += 1
            elif norm == "negative": neg += 1
            elif norm == "neutral": neu += 1
        scored_n = pos + neu + neg
        net = round(((pos - neg) / scored_n) * 100) if scored_n else None
        return {"agg": {"pos": pos, "neu": neu, "neg": neg, "scored": scored_n, "net": net} if scored_n else None,
                "by_id": by_id}

    # ---- public API -------------------------------------------------------

    async def build_profile(self, db, platform: str, handle: str, brand: Optional[str] = None,
                            max_posts: Optional[int] = None,
                            context: Optional[str] = None) -> Optional[Dict]:
        """``brand`` frames the summary and scores post sentiment against it.
        ``context`` frames the summary only (a market name, say) and costs no
        per-post sentiment calls."""
        platform = (platform or "").lower()
        if platform not in _PLATFORMS:
            raise ValueError(f"Unsupported platform '{platform}'")
        if platform != "bluesky" and not self.api_key:
            raise RuntimeError("Xpoz API key not configured")
        canon = norm_handle(platform, handle)
        if not canon:
            raise ValueError("Empty handle")
        cap = int(max_posts or os.getenv("XPOZ_PROFILE_MAX", "50"))
        if platform == "bluesky":
            ident = await self._bluesky_fetch(canon, cap)
        else:
            ident = await _capped(self._fetch_sync, platform, canon, cap,
                                  what=f"get_user({platform}/{canon})")
        if not ident:
            return None
        ident.pop("connections", None)
        posts = ident.pop("posts", [])
        market_posts = self._market_posts(db, platform, canon) if (context and not brand) else None
        summary, sentiment = await asyncio.gather(
            self._summarize(ident, posts, brand, context, market_posts=market_posts),
            self._sentiment(posts, brand))
        by_id = sentiment.get("by_id", {})
        for p in posts:
            p["sentiment"] = by_id.get(p["id"])
        top = sorted(posts, key=lambda p: (p.get("likes") or 0), reverse=True)
        row = {
            **ident,
            "handle_canonical": canon,
            "topics": summary.get("topics") or [],
            "post_sentiment": sentiment.get("agg"),
            "summary": summary.get("summary"),
            "brand_context": summary.get("brand_context"),
            "sample_posts": top[:12],
            "last_profiled_at": _now(),
            "metadata": self._market_meta(self._resolve_journal(db, summary, context), context, ident),
        }
        return self._upsert(db, row)

    @staticmethod
    def _resolve_journal(db, summary: Dict, context: Optional[str]) -> Dict:
        """A journal or society account is the publisher's own voice when its
        organisation is one of the market's vendors (or the market itself, on
        a site whose "market" is the brand): Acta Paediatrica on the Wiley
        market. Otherwise it stays a practitioner, someone in the field."""
        if not summary.get("journal") or not context:
            return summary
        org = (summary.get("organisation") or "").strip().lower()
        if not org:
            return summary
        names = {context.strip().lower()}
        try:
            conn = db._temp_get_connection()
            names |= {str(r[0]).strip().lower() for r in conn.execute(sql_text("""
                SELECT b.display_name FROM bw_markets m
                  JOIN bw_market_brands mb ON mb.market_id = m.id
                  JOIN bw_brands b ON b.id = mb.brand_id
                 WHERE LOWER(m.name) = LOWER(:ctx)"""), {"ctx": context}).fetchall() if r[0]}
        except Exception as e:  # noqa: BLE001 - site without markets: the context alone
            logger.debug("journal vendor lookup failed: %s", e)
        # Whole-word match only: a bare substring let an organisation "AI"
        # match the market "AI in the SOC".
        if any(n and (org == n or re.search(rf"\b{re.escape(n)}\b", org)) for n in names):
            return {**summary, "role": "vendor", "audience": "brand"}
        return summary

    @staticmethod
    def _market_meta(summary: Dict, context: Optional[str],
                     ident: Optional[Dict] = None) -> Dict:
        if not context:
            return {}
        role = summary.get("role")
        # A marketer who writes about the market is not press: "Apoorv Sharma
        # | LLM + SaaS SEO Expert" was listed on aisocnews as Analyst / press.
        who = f"{(ident or {}).get('display_name') or ''} {(ident or {}).get('bio') or ''}"
        if role == "analyst_or_press" and _MARKETER.search(who):
            role = "promoter_or_bot"
        bot_reason = None
        if role in _PERSON_ROLES:
            bot_reason = looks_automated((ident or {}).get("handle"),
                                         (ident or {}).get("display_name"),
                                         (ident or {}).get("bio"))
            if bot_reason:
                role = "promoter_or_bot"
        meta = {"market_role": role,
                "market_org": summary.get("organisation"),
                "audience_role": summary.get("audience"),
                "market": context, "market_read_at": _now()}
        if bot_reason:
            meta["automated"] = bot_reason
        return meta

    async def reread(self, db, platform: str, handle: str, context: str) -> Optional[Dict]:
        """Run the model step again over the stored bio and sample posts.

        No platform call: for adding the market role to profiles built before
        it existed, at the cost of one short model call each."""
        stored = self.get_stored(db, platform, handle)
        if not stored:
            return None
        ident = {"handle": stored.get("handle"), "platform": platform,
                 "display_name": stored.get("display_name"), "bio": stored.get("bio")}
        posts = [p for p in (stored.get("sample_posts") or []) if isinstance(p, dict)]
        market_posts = self._market_posts(db, platform, stored.get("handle_canonical") or handle)
        summary = await self._summarize(ident, posts, None, context, market_posts=market_posts)
        if not summary:
            return None
        conn = db._temp_get_connection()
        conn.execute(sql_text("""
            UPDATE social_accounts
               SET summary = :summary, topics = CAST(:topics AS jsonb),
                   brand_context = :brand_context,
                   metadata = COALESCE(metadata, '{}'::jsonb) || CAST(:metadata AS jsonb)
             WHERE id = :id
        """), {"summary": summary.get("summary"), "topics": json.dumps(summary.get("topics") or []),
               "brand_context": summary.get("brand_context"),
               "metadata": json.dumps(self._market_meta(self._resolve_journal(db, summary, context),
                                                        context, ident)), "id": stored["id"]})
        try:
            conn.commit()
        except Exception:  # noqa: BLE001
            pass
        return self.get_stored(db, platform, handle)

    def _upsert(self, db, row: Dict) -> Dict:
        conn = db._temp_get_connection()
        params = dict(row)
        for k in ("topics", "post_sentiment", "sample_posts"):
            params[k] = json.dumps(params.get(k)) if params.get(k) is not None else None
        params["metadata"] = json.dumps(params.get("metadata") or {})
        params.setdefault("created_at", _now())
        conn.execute(sql_text("""
            INSERT INTO social_accounts
              (platform, handle, handle_canonical, display_name, avatar_url, bio, profile_url,
               verified, followers_count, following_count, posts_count, account_created_at,
               topics, post_sentiment, summary, brand_context, sample_posts, last_profiled_at, created_at,
               metadata)
            VALUES
              (:platform, :handle, :handle_canonical, :display_name, :avatar_url, :bio, :profile_url,
               :verified, :followers_count, :following_count, :posts_count, :account_created_at,
               CAST(:topics AS jsonb), CAST(:post_sentiment AS jsonb), :summary, :brand_context,
               CAST(:sample_posts AS jsonb), :last_profiled_at, :created_at,
               CAST(:metadata AS jsonb))
            ON CONFLICT (platform, handle_canonical) DO UPDATE SET
               handle=EXCLUDED.handle, display_name=EXCLUDED.display_name, avatar_url=EXCLUDED.avatar_url,
               bio=EXCLUDED.bio, profile_url=EXCLUDED.profile_url, verified=EXCLUDED.verified,
               followers_count=EXCLUDED.followers_count, following_count=EXCLUDED.following_count,
               posts_count=EXCLUDED.posts_count, account_created_at=EXCLUDED.account_created_at,
               topics=EXCLUDED.topics, post_sentiment=EXCLUDED.post_sentiment, summary=EXCLUDED.summary,
               brand_context=EXCLUDED.brand_context, sample_posts=EXCLUDED.sample_posts,
               last_profiled_at=EXCLUDED.last_profiled_at,
               -- merged, not replaced: the entity layer keeps its own keys here
               metadata=COALESCE(social_accounts.metadata, '{}'::jsonb) || EXCLUDED.metadata
        """), params)
        try:
            conn.commit()
        except Exception:  # noqa: BLE001
            pass
        return self.get_stored(db, row["platform"], row["handle_canonical"])

    _SELECT = ("id, platform, handle, handle_canonical, display_name, avatar_url, bio, profile_url, "
               "verified, followers_count, following_count, posts_count, account_created_at, topics, "
               "post_sentiment, summary, brand_context, sample_posts, tags, annotation, last_profiled_at, "
               "watchlisted, metadata")

    def _row_to_dict(self, r) -> Dict:
        keys = [c.strip() for c in self._SELECT.split(",")]
        return dict(zip(keys, r))

    def get_stored(self, db, platform: str, handle: str) -> Optional[Dict]:
        conn = db._temp_get_connection()
        canon = norm_handle(platform, handle)
        r = conn.execute(sql_text(f"SELECT {self._SELECT} FROM social_accounts "
                                  "WHERE platform=:p AND handle_canonical=:h"),
                         {"p": platform.lower(), "h": canon}).fetchone()
        return self._row_to_dict(r) if r else None

    def list_profiles(self, db, limit: int = 200) -> List[Dict]:
        conn = db._temp_get_connection()
        # Profiled or watched only. social_accounts also holds bare rows: every
        # post author on entity tenants, and accounts registered as a
        # company's own, which have no profile to show.
        rows = conn.execute(sql_text(f"SELECT {self._SELECT} FROM social_accounts "
                                     "WHERE last_profiled_at IS NOT NULL OR watchlisted "
                                     "ORDER BY watchlisted DESC, last_profiled_at DESC NULLS LAST "
                                     "LIMIT :lim"),
                            {"lim": limit}).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def set_watchlist(self, db, account_id: int, watchlisted: bool) -> Optional[Dict]:
        conn = db._temp_get_connection()
        conn.execute(sql_text("UPDATE social_accounts SET watchlisted=:w WHERE id=:id"),
                     {"w": bool(watchlisted), "id": account_id})
        try: conn.commit()
        except Exception: pass
        return self._by_id(db, account_id)

    def set_tags(self, db, account_id: int, tags: List[str]) -> Optional[Dict]:
        conn = db._temp_get_connection()
        conn.execute(sql_text("UPDATE social_accounts SET tags=CAST(:t AS jsonb) WHERE id=:id"),
                     {"t": json.dumps(tags or []), "id": account_id})
        try: conn.commit()
        except Exception: pass
        return self._by_id(db, account_id)

    def set_annotation(self, db, account_id: int, note_text: str, by: Optional[str]) -> Optional[Dict]:
        conn = db._temp_get_connection()
        ann = {"text": note_text, "by": by, "at": _now()} if note_text else None
        conn.execute(sql_text("UPDATE social_accounts SET annotation=CAST(:a AS jsonb) WHERE id=:id"),
                     {"a": json.dumps(ann) if ann else None, "id": account_id})
        try: conn.commit()
        except Exception: pass
        return self._by_id(db, account_id)

    def _by_id(self, db, account_id: int) -> Optional[Dict]:
        conn = db._temp_get_connection()
        r = conn.execute(sql_text(f"SELECT {self._SELECT} FROM social_accounts WHERE id=:id"),
                         {"id": account_id}).fetchone()
        return self._row_to_dict(r) if r else None

    def delete_profile(self, db, account_id: int) -> bool:
        conn = db._temp_get_connection()
        conn.execute(sql_text("DELETE FROM social_accounts WHERE id=:id"), {"id": account_id})
        try:
            conn.commit()
        except Exception:  # noqa: BLE001
            pass
        return True

    # ---- deep dive (on-demand deeper pull; no tracking cron) ---------------

    _CONN_FIELDS = {
        "twitter": ["username", "name", "followers_count"],
        "instagram": ["username", "full_name", "follower_count"],
    }

    def _deep_sync(self, platform: str, handle: str, cap: int) -> Optional[Dict]:
        from app.services import paid_call_guard, xpoz_budget
        why = paid_call_guard.refuse("xpoz", self.api_key)
        if why:
            raise ProfileLookupUnavailable(why)
        from xpoz import XpozClient
        client = XpozClient(self.api_key, check_update=False)
        try:
            ns = getattr(client, platform, None)
            if ns is None:
                return None
            posts: List[Dict] = []
            # Up to XPOZ_DEEP_MAX_RESULTS posts: on Instagram, 12 credits each.
            if platform in _HAS_POST_HISTORY and self._charge(platform, xpoz_budget.lookup_cost(platform, cap)):
                try:
                    fetch = ns.get_posts_by_author if platform == "twitter" else ns.get_posts_by_user
                    res = fetch(handle, fields=_POST_FIELDS.get(platform), limit=cap)
                    posts = [self._map_post(platform, p) for p in (getattr(res, "data", None) or [])]
                    posts = [p for p in posts if p]
                except Exception as e:  # noqa: BLE001
                    logger.warning("deep post history (%s/%s) failed: %s", platform, handle, e)
            connections: List[Dict] = []
            if platform in self._CONN_FIELDS and self._charge(platform, xpoz_budget.SEARCH_COST.get(platform, 2)):
                try:
                    cres = ns.get_user_connections(handle, "following", fields=self._CONN_FIELDS[platform])
                    for u in (getattr(cres, "data", None) or [])[:24]:
                        connections.append({
                            "handle": getattr(u, "username", None),
                            "name": getattr(u, "name", None) or getattr(u, "full_name", None),
                            "followers": getattr(u, "followers_count", None) or getattr(u, "follower_count", None),
                        })
                except Exception as e:  # noqa: BLE001
                    logger.warning("connections (%s/%s) failed: %s", platform, handle, e)
            return {"posts": posts, "connections": connections}
        finally:
            try:
                client.close()
            except Exception:  # noqa: BLE001
                pass

    async def deep_dive(self, db, platform: str, handle: str, brand: Optional[str] = None) -> Optional[Dict]:
        from collections import defaultdict
        platform = (platform or "").lower()
        if platform not in _PLATFORMS:
            raise ValueError(f"Unsupported platform '{platform}'")
        if not self.api_key:
            raise RuntimeError("Xpoz API key not configured")
        canon = norm_handle(platform, handle)
        cap = int(os.getenv("XPOZ_DEEP_MAX_RESULTS", "200"))
        if platform == "bluesky":
            fetched = await self._bluesky_fetch(canon, cap, with_conns=True)
            data = {"posts": fetched.get("posts", []), "connections": fetched.get("connections", [])} if fetched else None
        else:
            data = await _capped(self._deep_sync, platform, canon, cap,
                                 what=f"deep dive({platform}/{canon})")
        if not data:
            return None
        posts = data["posts"]
        byday = defaultdict(lambda: {"count": 0, "likes": 0})
        for p in posts:
            d = (p.get("created_at") or "")[:10]
            if not d:
                continue
            byday[d]["count"] += 1
            byday[d]["likes"] += (p.get("likes") or 0)
        timeline = [{"date": k, "count": v["count"], "likes": v["likes"]} for k, v in sorted(byday.items())]
        likes = [p.get("likes") or 0 for p in posts]
        comments = [p.get("comments") or 0 for p in posts]
        top = sorted(posts, key=lambda p: (p.get("likes") or 0), reverse=True)[:10]
        engagement = {
            "posts": len(posts),
            "total_likes": sum(likes), "total_comments": sum(comments),
            "avg_likes": round(sum(likes) / len(likes)) if likes else 0,
            "max_likes": max(likes) if likes else 0,
        }
        return {
            "platform": platform, "handle": canon, "brand": brand,
            "posts_analyzed": len(posts), "timeline": timeline,
            "engagement": engagement, "connections": data["connections"], "top_posts": top,
        }


def handle_of(u) -> str:
    return getattr(u, "username", None) or ""
