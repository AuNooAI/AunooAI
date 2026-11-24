"""Feed subscriptions sold on Cyberfuturists, fulfilled here.

Cyberfuturists (cyberfuturists.aunoo.ai, a separate app) runs the checkout,
billing and subscriber management for the data feeds. When a buyer pays,
it asks the feed site to issue the buyer's credentials: the same access link
and ``aunoo_`` MCP key the site's own subscription flow mints. It also asks
it to rotate them, to cut them off when the subscription ends, and how the
site is doing.

Each row is tagged with Cyberfuturists' subscription id, stored as
``stripe_session_id = "cf:<id>"`` (the column is unique, and these rows never
have a Checkout session of their own). No mail goes out from here:
Cyberfuturists holds the plaintexts once and mails the buyer itself.

Requests are signed: HMAC-SHA256 over "<timestamp>.<body>" with the
site's ``FEED_PROVISION_SECRET``. Without the secret every route answers 404.
"""

import hmac
import logging
import os
import subprocess
import time
from hashlib import sha256
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import text

from app.services import market_subscription as msub

logger = logging.getLogger(__name__)

MAX_SKEW_SECONDS = 300
REF_PREFIX = "cf:"
STATUSES = ("active", "past_due", "cancelled")


class ProvisionError(Exception):
    def __init__(self, status: int, message: str, **extra: Any):
        super().__init__(message)
        self.status, self.message, self.extra = status, message, extra


def secret() -> Optional[str]:
    return os.getenv("FEED_PROVISION_SECRET") or None


def signature_ok(timestamp: Optional[str], signature: Optional[str], body: bytes,
                 *, now: Optional[float] = None) -> bool:
    key = secret()
    if not key or not timestamp or not signature:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    if abs((now or time.time()) - ts) > MAX_SKEW_SECONDS:
        return False
    want = hmac.new(key.encode(), f"{ts}.".encode() + body, sha256).hexdigest()
    return hmac.compare_digest(want, signature)


def public_site() -> str:
    """The address buyers use for this feed (aisocnews.com, aisecwire.com);
    the app's own address when the feed has no public domain yet."""
    return (os.getenv("FEED_PUBLIC_SITE") or os.getenv("APP_URL") or "").rstrip("/")


def _row(c, ref: str) -> Optional[Dict[str, Any]]:
    got = c.execute(text("SELECT * FROM market_subscriptions WHERE stripe_session_id = :s"),
                    {"s": REF_PREFIX + ref}).mappings().first()
    return dict(got) if got else None


# Seats (pricing of 10 Nov 2026): a plan covers one or more named users, each with their own key. The
# first user is the subscription's own row (``cf:<ref>``); every further seat is a row of its own tagged
# ``cf:<ref>#<n>``, so one key can be revoked without touching the others.
MAX_SEATS = 25


def _seat_ref(ref: str, seat: int) -> str:
    return REF_PREFIX + ref + (f"#{seat}" if seat > 1 else "")


def _seat_rows(c, ref: str) -> List[Dict[str, Any]]:
    """Every row of the subscription, the primary first, then seats in order."""
    rows = c.execute(text("SELECT * FROM market_subscriptions WHERE stripe_session_id = :s OR stripe_session_id LIKE :p"),
                     {"s": REF_PREFIX + ref, "p": REF_PREFIX + ref + "#%"}).mappings().all()
    return sorted((dict(r) for r in rows), key=lambda r: _seat_no(r["stripe_session_id"]))


def _seat_no(tag: str) -> int:
    return int(tag.rsplit("#", 1)[1]) if "#" in tag else 1


def _insert_seat(c, market: Dict[str, Any], primary: Dict[str, Any], ref: str, seat: int) -> Dict[str, Any]:
    row = dict(c.execute(text("""
        INSERT INTO market_subscriptions (market_id, plan, amount_cents, currency, name, email, site,
                                          stripe_session_id, stripe_customer_id, stripe_subscription_id,
                                          status, activated_at, notified_editors, notified_buyer)
        VALUES (:m, 'mcp', 0, 'usd', :name, :email, :site, :ref, :cust, :sub, 'active', NOW(), true, true)
        RETURNING *
    """), {"m": market["id"], "name": f"{primary.get('name') or primary['email']} (user {seat})",
           "email": primary["email"], "site": primary.get("site"), "ref": _seat_ref(ref, seat),
           "cust": primary.get("stripe_customer_id"), "sub": primary.get("stripe_subscription_id")}).mappings().first())
    c.commit()
    return row


def _seat_creds(c, row: Dict[str, Any], seat: int, *, revoke_old: bool = False) -> Dict[str, Any]:
    access_token, mcp_key = msub.issue_credentials(c, row, revoke_old=revoke_old)
    creds = _credentials(row, access_token, mcp_key)
    return {"seat": seat, "row_id": row["id"], "access_url": creds["access_url"], "mcp_key": mcp_key}


def _seat_count(body: Dict[str, Any], default: int = 1) -> int:
    try:
        seats = int(body.get("seats") or default)
    except (TypeError, ValueError):
        raise ProvisionError(400, "seats must be a number")
    if not 1 <= seats <= MAX_SEATS:
        raise ProvisionError(400, f"seats must be 1 to {MAX_SEATS}")
    return seats


def set_seats(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    """Match the subscription's seat rows to ``seats``: new seats get a key each (returned in ``added``),
    seats past the count are cancelled."""
    ref = _clean_ref(body.get("ref"))
    rows = _seat_rows(c, ref)
    if not rows:
        raise ProvisionError(404, "no such subscription")
    primary = rows[0]
    if primary["status"] == "cancelled":
        raise ProvisionError(409, "cancelled")
    seats = _seat_count(body)
    live = {_seat_no(r["stripe_session_id"]): r for r in rows if r["status"] != "cancelled"}
    dead = {_seat_no(r["stripe_session_id"]): r for r in rows if r["status"] == "cancelled"}
    added = []
    for n in range(2, seats + 1):
        if n in live:
            continue
        if n in dead:
            # A seat dropped earlier comes back as the same row with fresh keys (the tag is unique per seat).
            c.execute(text("UPDATE market_subscriptions SET status = 'active', activated_at = NOW() WHERE id = :i"),
                      {"i": dead[n]["id"]})
            c.commit()
            added.append(_seat_creds(c, dead[n], n, revoke_old=True))
        else:
            added.append(_seat_creds(c, _insert_seat(c, market, primary, ref, n), n))
    removed = 0
    for n, r in live.items():
        if n > seats:
            msub.cancel_row(c, r["id"])
            removed += 1
    logger.info("feed provision: %s now %s seats (+%s, -%s)", ref, seats, len(added), removed)
    creds = _credentials(primary, "", None)
    return {"row_id": primary["id"], "seats": seats, "added": added, "removed": removed,
            "access_url": "", "help_url": creds["help_url"], "mcp_url": creds["mcp_url"]}


def _credentials(row: Dict[str, Any], access_token: str, mcp_key: Optional[str]) -> Dict[str, Any]:
    market_id = int(row["market_id"])
    return {"row_id": row["id"], "access_token": access_token,
            "access_url": msub.access_href(row.get("site"), market_id, access_token),
            "mcp_key": mcp_key,
            "mcp_url": (os.getenv("APP_URL") or "").rstrip("/") + "/mcp",
            "help_url": msub.help_href(row.get("site"), market_id)}


def _clean_ref(ref: Any) -> str:
    if not isinstance(ref, str) or not (8 <= len(ref) <= 64) or not ref.replace("-", "").isalnum():
        raise ProvisionError(400, "ref must be Cyberfuturists' subscription id")
    return ref


def activate(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    ref = _clean_ref(body.get("ref"))
    email = (body.get("email") or "").strip().lower()
    if not msub.EMAIL_RE.match(email):
        raise ProvisionError(400, "email is not valid")
    existing = _row(c, ref)
    if existing:
        raise ProvisionError(409, "exists", row_id=existing["id"])
    row = dict(c.execute(text("""
        INSERT INTO market_subscriptions (market_id, plan, amount_cents, currency, name, email, site,
                                          stripe_session_id, stripe_customer_id, stripe_subscription_id,
                                          status, activated_at, notified_editors, notified_buyer)
        VALUES (:m, 'mcp', :cents, 'usd', :name, :email, :site, :ref, :cust, :sub,
                'active', NOW(), true, true)
        RETURNING *
    """), {"m": market["id"], "cents": int(body.get("amount_cents") or msub.PLANS["mcp"]["cents"]),
           "name": (body.get("name") or "")[:200] or None, "email": email, "site": public_site()[:200],
           "ref": REF_PREFIX + ref, "cust": body.get("stripe_customer_id") or None,
           "sub": body.get("stripe_subscription_id") or None}).mappings().first())
    c.commit()
    access_token, mcp_key = msub.issue_credentials(c, row)
    seats = _seat_count(body)
    extra = [_seat_creds(c, _insert_seat(c, market, row, ref, n), n) for n in range(2, seats + 1)]
    logger.info("feed provision: subscription %s activated for Cyberfuturists %s (%s seats)", row["id"], ref, seats)
    return {**_credentials(row, access_token, mcp_key), "seats": extra}


def reissue(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    row = _row(c, _clean_ref(body.get("ref")))
    if not row:
        raise ProvisionError(404, "no such subscription")
    if row["status"] == "cancelled":
        raise ProvisionError(409, "cancelled")
    access_token, mcp_key = msub.issue_credentials(c, row, revoke_old=True)
    ref = _clean_ref(body.get("ref"))
    extra = [_seat_creds(c, r, _seat_no(r["stripe_session_id"]), revoke_old=True)
             for r in _seat_rows(c, ref)[1:] if r["status"] != "cancelled"]
    logger.info("feed provision: subscription %s credentials re-issued (%s seats)", row["id"], 1 + len(extra))
    return {**_credentials(row, access_token, mcp_key), "seats": extra}


def set_status(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    row = _row(c, _clean_ref(body.get("ref")))
    status = body.get("status")
    if status not in STATUSES:
        raise ProvisionError(400, "status must be active, past_due or cancelled")
    if not row:
        raise ProvisionError(404, "no such subscription")
    if row["status"] == "cancelled" and status != "cancelled":
        raise ProvisionError(409, "a cancelled subscription stays cancelled; activate a new one")
    rows = _seat_rows(c, _clean_ref(body.get("ref")))
    for r in rows:
        if status == "cancelled":
            if r["status"] != "cancelled":
                msub.cancel_row(c, r["id"])
        elif status != r["status"]:
            c.execute(text("UPDATE market_subscriptions SET status = :t WHERE id = :i AND status <> 'cancelled'"),
                      {"t": status, "i": r["id"]})
            c.commit()
    return {"row_id": row["id"], "status": status, "seats": len([r for r in rows if r["status"] != "cancelled"])}


def info(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    refs = body.get("refs") or []
    if not isinstance(refs, list) or len(refs) > 500:
        raise ProvisionError(400, "refs must be a list of at most 500 ids")
    refs = [_clean_ref(r) for r in refs]
    if not refs:
        return {"rows": []}
    rows = c.execute(text("""
        SELECT s.stripe_session_id, s.id, s.status, s.activated_at, s.cancelled_at,
               k.last_used_at,
               (SELECT COUNT(*) FROM mcp_tool_calls t
                 WHERE t.api_key_id = s.mcp_key_id AND t.created_at > NOW() - INTERVAL '30 days') AS calls
          FROM market_subscriptions s LEFT JOIN mcp_api_keys k ON k.id = s.mcp_key_id
         WHERE s.stripe_session_id = ANY(:refs)
    """), {"refs": [REF_PREFIX + r for r in refs]}).mappings().all()
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    return {"rows": [{"ref": r["stripe_session_id"][len(REF_PREFIX):], "row_id": r["id"], "status": r["status"],
                      "activated_at": iso(r["activated_at"]), "cancelled_at": iso(r["cancelled_at"]),
                      "mcp_key_last_used_at": iso(r["last_used_at"]), "mcp_calls_30d": int(r["calls"] or 0)}
                     for r in rows]}


# ---------------------------------------------------------------------------
# Vendor intelligence accounts (MKIntelUser): an MCP-only account for one
# vendor on this market, with named competitors. app/mcp_access/mkintel.py.
# ---------------------------------------------------------------------------

def _mk():
    from app.mcp_access import mkintel
    return mkintel


def _mk_grant_or_404(ref: str) -> Dict[str, Any]:
    from app.mcp_access import store as mcp_store
    g = mcp_store.grant_by_cf_ref(ref)
    if not g:
        raise ProvisionError(404, "no such vendor account")
    return g


def _mk_result(grant: Dict[str, Any], password: Optional[str] = None) -> Dict[str, Any]:
    out = {**_mk().connect_info(grant["username"]), "row_id": grant["id"],
           "market": grant.get("market_name"), "vendor": grant.get("own_brand_name"),
           "competitors": grant.get("competitor_names") or [], "max_competitors": grant.get("max_competitors")}
    if password:
        out["password"] = password
    return out


def vendors(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    """The market's vendor list, for choosing a vendor and its competitors."""
    from app.mcp_access import grants as mcp_grants
    found = mcp_grants.market_vendor_ids(c, market["id"])
    return {"market_id": market["id"], "market_name": market["name"],
            "vendors": [{"id": i, "name": n} for i, n in sorted(found.items(), key=lambda kv: kv[1].lower())]}


def mkintel_activate(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    ref = _clean_ref(body.get("ref"))
    email = (body.get("email") or "").strip().lower()
    if not msub.EMAIL_RE.match(email):
        raise ProvisionError(400, "email is not valid")
    from app.mcp_access import store as mcp_store
    if mcp_store.grant_by_cf_ref(ref):
        raise ProvisionError(409, "exists")
    mk = _mk()
    try:
        user, password = mk.ensure_account(email, name=body.get("name"))
        g = mk.set_grant(user["username"], market=market["id"], own_brand=body.get("vendor"),
                         competitors=list(body.get("competitors") or []),
                         max_competitors=body.get("max_competitors"), created_by="cyberfuturists", cf_ref=ref)
    except mk.MKIntelError as e:
        raise ProvisionError(400, str(e))
    grant = _mk_grant_or_404(ref)
    logger.info("feed provision: vendor account %s activated for Cyberfuturists %s", user["username"], ref)
    return _mk_result(grant, password)


def mkintel_reissue(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    grant = _mk_grant_or_404(_clean_ref(body.get("ref")))
    try:
        password = _mk().reissue(grant["username"])
    except _mk().MKIntelError as e:
        raise ProvisionError(409, str(e))
    return _mk_result(grant, password)


def mkintel_scope(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    """Change the vendor, the competitor list or the cap."""
    ref = _clean_ref(body.get("ref"))
    grant = _mk_grant_or_404(ref)
    mk = _mk()
    try:
        mk.set_grant(grant["username"], market=grant["market_id"],
                     own_brand=body.get("vendor", grant.get("own_brand_id")),
                     competitors=list(body.get("competitors") if body.get("competitors") is not None
                                      else grant.get("competitor_ids") or []),
                     max_competitors=body.get("max_competitors", grant.get("max_competitors")),
                     created_by="cyberfuturists", cf_ref=ref)
    except mk.MKIntelError as e:
        raise ProvisionError(400, str(e))
    return _mk_result(_mk_grant_or_404(ref))


def mkintel_set_status(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    grant = _mk_grant_or_404(_clean_ref(body.get("ref")))
    status = body.get("status")
    if status not in STATUSES:
        raise ProvisionError(400, "status must be active, past_due or cancelled")
    # past_due keeps access, as for feed keys; cancelled cuts it off.
    try:
        _mk().set_active(grant["username"], status != "cancelled")
    except _mk().MKIntelError as e:
        raise ProvisionError(409, str(e))
    return {"row_id": grant["id"], "status": status}


def mkintel_info(c, market: Dict[str, Any], body: Dict[str, Any]) -> Dict[str, Any]:
    refs = body.get("refs") or []
    if not isinstance(refs, list) or len(refs) > 500:
        raise ProvisionError(400, "refs must be a list of at most 500 ids")
    refs = [_clean_ref(r) for r in refs]
    if not refs:
        return {"rows": []}
    from app.mcp_access import store as mcp_store
    grants = [g for g in mcp_store.list_grants() if g.get("cf_ref") in set(refs)]
    use = _mk().usage([g["username"] for g in grants])
    rows = []
    for g in grants:
        u = use.get(g["username"], {})
        rows.append({"ref": g["cf_ref"], "row_id": g["id"], "status": "active" if u.get("active") else "cancelled",
                     "username": g["username"], "vendor": g.get("own_brand_name"),
                     "competitors": g.get("competitor_names") or [], "max_competitors": g.get("max_competitors"),
                     "mcp_key_last_used_at": u.get("mcp_last_used_at"), "mcp_calls_30d": u.get("mcp_calls_30d", 0)})
    return {"rows": rows}


ACTIONS = {"activate": activate, "reissue": reissue, "set_status": set_status, "info": info, "set_seats": set_seats,
           "vendors": vendors, "mkintel_activate": mkintel_activate, "mkintel_reissue": mkintel_reissue,
           "mkintel_scope": mkintel_scope, "mkintel_set_status": mkintel_set_status, "mkintel_info": mkintel_info}


def _scalar(c, sql: str, params: Dict[str, Any]) -> Any:
    """One health figure. A figure that cannot be computed is None, never an error."""
    try:
        return c.execute(text(sql), params).scalar()
    except Exception as exc:  # noqa: BLE001
        logger.warning("feed health: %s", exc)
        c.rollback()
        return None


def _git_sha() -> Optional[str]:
    try:
        root = Path(__file__).resolve().parents[2]
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=3)
        return out.stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


def health(c, market: Dict[str, Any]) -> Dict[str, Any]:
    m = {"m": market["id"]}
    last_article = _scalar(c, "SELECT MAX(submission_date) FROM articles", {})
    last_run = _scalar(c, """SELECT MAX(s.observed_at) FROM bw_vendor_snapshots s
                              JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                             WHERE mb.market_id = :m AND mb.role = 'vendor'""", m)
    return {
        "market_id": market["id"], "market_name": market["name"],
        # submission_date is text in local time; comparing with the same text shape is what the
        # collector health check does, and it uses the index.
        "articles_24h": _scalar(c, """SELECT COUNT(*) FROM articles WHERE submission_date >=
                                       to_char(NOW() - INTERVAL '24 hours', 'YYYY-MM-DD HH24:MI:SS')""", {}),
        "last_article_at": last_article,
        "vendors": _scalar(c, "SELECT COUNT(*) FROM bw_market_brands WHERE market_id = :m AND role = 'vendor'", m),
        "last_market_run_at": last_run.isoformat() if hasattr(last_run, "isoformat") else last_run,
        "mcp_calls_24h": _scalar(c, "SELECT COUNT(*) FROM mcp_tool_calls WHERE created_at > NOW() - INTERVAL '24 hours'", {}),
        "subscribers_active": _scalar(c, """SELECT COUNT(*) FROM market_subscriptions
                                             WHERE market_id = :m AND status IN ('active', 'past_due')""", m),
        "git_sha": _git_sha(),
        # Data points we processed for this market's vendors in 30 days: articles and posts tied to a
        # vendor, plus vendor readings (job postings, staff counts, funding, website changes). Funding
        # records we matched to the wrong company are left out. Cyberfuturists shows the total.
        "articles_30d": _scalar(c, """SELECT COUNT(DISTINCT ac.article_uri) FROM bw_article_categories ac
                                       JOIN bw_market_brands mb ON mb.brand_id = ac.brand_id
                                      WHERE mb.market_id = :m AND mb.role = 'vendor'
                                        AND ac.classified_at > NOW() - INTERVAL '30 days'""", m),
        "vendor_readings_30d": _scalar(c, """SELECT COUNT(*) FROM bw_vendor_snapshots s
                                              JOIN bw_market_brands mb ON mb.brand_id = s.brand_id
                                             WHERE mb.market_id = :m AND mb.role = 'vendor'
                                               AND s.observed_at > NOW() - INTERVAL '30 days'
                                               AND s.snapshot_type <> 'funding_wrong_company'""", m),
        **_developments_30d(c, market),
    }


def developments(c, market: Dict[str, Any], days: int = 180) -> Dict[str, Any]:
    """The market page's curated developments for the last ``days``, compact, for Cyberfuturists' vendor
    pages: the same list the page shows, so a vendor page never says more than the market page does."""
    from app.services import market_assessment as ma
    days = max(1, min(int(days or 180), 365))
    out = []
    publication = ma.material_developments(c, market["id"], days, market=market)
    for d in publication["developments"]:
        out.append({
            "date": d.get("date"),
            "event_type": d.get("event_type"),
            "type_label": d.get("event_type_label"),
            "headline": d.get("headline"),
            "dek": d.get("dek"),
            "url": d.get("headline_uri"),
            "provenance": d.get("provenance_label"),
            "vendors": [v.get("vendor") for v in d.get("vendors") or [] if v.get("vendor")],
        })
    result = {"market_id": market["id"], "market_name": market["name"],
              "days": days, "developments": out}
    if publication.get("publication_digest"):
        result["publication_digest"] = publication["publication_digest"]
        for row, development in zip(out, publication["developments"]):
            row["event_id"] = development["event_id"]
            row["claim_version"] = development.get("approved_claim_version")
    return result


def _developments_30d(c, market: Dict[str, Any]) -> Dict[str, Any]:
    """The market page's own count for the last 30 days: developments, plus hiring and
    headcount signals. Cyberfuturists adds these up for its front page. None if it fails."""
    try:
        from app.services import market_assessment as ma
        found = ma.material_developments(c, market["id"], 30, market=market)
        devs = found["developments"]
        signals = sum(1 for d in devs if ma.is_signal(d))
        # records_considered: every candidate record the page reviewed to find these (signals reviewed).
        return {"developments_30d": len(devs) - signals, "signals_30d": signals,
                "records_considered_30d": found.get("records_considered")}
    except Exception as exc:  # noqa: BLE001
        logger.warning("feed health: developments: %s", exc)
        try:
            c.rollback()
        except Exception:  # noqa: BLE001
            pass
        return {"developments_30d": None, "signals_30d": None, "records_considered_30d": None}
