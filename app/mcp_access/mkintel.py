"""Provision an MKIntelUser: a vendor's MCP-only account on a market site.

Used by the Cyberfuturists feed-provision actions
(app/services/market_feed_provision.py) and by scripts/mcp_mkintel.py.
Every function is synchronous; the route calls them off the event loop.

The account's username is the vendor's email. Its password is random and
returned once; the account signs in only to pass the OAuth consent step, and
can change the password from /connector. Grants (market, own brand, named
competitors, cap) live in mcp_grants; see grants.py.
"""

from __future__ import annotations

import logging
import secrets
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text

from . import grants as _grants, store

logger = logging.getLogger(__name__)

ROLE = _grants.MKINTEL_ROLE


class MKIntelError(ValueError):
    pass


def _facade():
    from app.database import get_database_instance
    return get_database_instance().facade


def _new_password() -> str:
    return secrets.token_urlsafe(12)


def _set_password(username: str, password: str) -> None:
    from app.security.auth import get_password_hash
    _facade().update_user(username, password_hash=get_password_hash(password),
                          force_password_change=False)


def revoke_credentials(username: str) -> dict[str, int]:
    """Every key and every connected app of the account stops working."""
    keys = 0
    for k in store.list_api_keys(username, include_inactive=False):
        if store.revoke_api_key(int(k["id"])):
            keys += 1
    apps = 0
    for c in store.list_user_connections(username):
        apps += store.revoke_user_connection(username, c["client_id"])
    return {"keys_revoked": keys, "connections_revoked": apps}


def ensure_account(email: str, *, name: str | None = None) -> tuple[dict[str, Any], str]:
    """Create the account, or reactivate it with a fresh password. Returns
    (user row, plaintext password)."""
    username = email.strip().lower()
    if "@" not in username:
        raise MKIntelError("email is not valid")
    f = _facade()
    user = f.get_user_by_username(username)
    password = _new_password()
    if user is None:
        from app.security.auth import get_password_hash
        user = f.create_user(username=username, email=username, password_hash=get_password_hash(password),
                             role=ROLE, is_active=True, force_password_change=False,
                             completed_onboarding=True)
        logger.info("mkintel: created account %s", username)
    else:
        if (user.get("role") or "user") != ROLE:
            raise MKIntelError(f"{username} already has a {user.get('role')} account on this site; "
                               "it cannot become an MCP-only account")
        f.update_user(username, is_active=True, completed_onboarding=True)
        _set_password(username, password)
        revoke_credentials(username)
        user = f.get_user_by_username(username)
        logger.info("mkintel: reactivated account %s", username)
    return user, password


def set_grant(username: str, *, market: str | int, own_brand: str | int | None,
              competitors: list[str | int], max_competitors: int | None,
              created_by: str | None, cf_ref: str | None = None) -> dict[str, Any]:
    conn = _grants._conn()
    try:
        try:
            resolved = _grants.validate_grant(conn, market=market, own_brand=own_brand,
                                              competitors=competitors, max_competitors=max_competitors)
        except ValueError as e:
            raise MKIntelError(str(e))
    finally:
        conn.close()
    row = store.upsert_grant(username=username, market_id=resolved["market_id"],
                             own_brand_id=resolved["own_brand_id"], competitor_ids=resolved["competitor_ids"],
                             max_competitors=resolved["max_competitors"], created_by=created_by, cf_ref=cf_ref)
    return {**resolved, "grant_id": row.get("id")}


def reissue(username: str) -> str:
    """A new password; every key and connected app stops working."""
    user = _facade().get_user_by_username(username)
    if not user or (user.get("role") or "") != ROLE:
        raise MKIntelError("no such MCP-only account")
    password = _new_password()
    _set_password(username, password)
    revoke_credentials(username)
    return password


def set_active(username: str, active: bool) -> None:
    f = _facade()
    user = f.get_user_by_username(username)
    if not user or (user.get("role") or "") != ROLE:
        raise MKIntelError("no such MCP-only account")
    f.update_user(username, is_active=bool(active))
    if not active:
        revoke_credentials(username)
    _grants.invalidate(username)


def usage(usernames: list[str]) -> dict[str, dict[str, Any]]:
    """Calls in 30 days and the last call, per account."""
    if not usernames:
        return {}
    conn = _grants._conn()
    try:
        rows = conn.execute(text("""
            SELECT u.username, u.is_active,
                   (SELECT COUNT(*) FROM mcp_tool_calls t WHERE t.username = u.username
                     AND t.created_at > NOW() - INTERVAL '30 days') AS calls,
                   (SELECT MAX(t.created_at) FROM mcp_tool_calls t WHERE t.username = u.username) AS last_call
              FROM users u WHERE u.username = ANY(:names)"""), {"names": [u.lower() for u in usernames]}).fetchall()
    finally:
        conn.close()
    iso = lambda d: d.isoformat() if d else None  # noqa: E731
    return {r[0]: {"active": bool(r[1]), "mcp_calls_30d": int(r[2] or 0), "mcp_last_used_at": iso(r[3])}
            for r in rows}


def connect_info(username: str) -> dict[str, Any]:
    from . import config
    from urllib.parse import urlparse
    return {
        "username": username,
        # The address a customer is given: the news domain where there is one.
        "login_url": f"{config.customer_url()}/login",
        "connector_page": f"{config.customer_url()}/connector",
        "mcp_url": f"{config.customer_url()}/mcp",
        "site": urlparse(config.customer_url()).netloc,
    }
