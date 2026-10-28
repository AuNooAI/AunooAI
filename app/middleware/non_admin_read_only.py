"""Keep non-admin accounts away from shared data (NON_ADMIN_READ_ONLY=1).

Most write routes check only that someone is logged in, so any account could
delete a topic, a brand, a keyword group or a market. With this switch on, a
logged-in account whose role is not 'admin' may send POST, PUT, PATCH or
DELETE only to the routes below: signing in and setting a password, MCP sign-in
and MCP calls (MCP refuses write tools for non-admins on its own, in
app/mcp_access/dispatcher.py), Auspex chat and research, a few read-only
POSTs, and settings that belong to the account itself. Everything else gets
403 before the route runs. Reads (GET, HEAD, OPTIONS) are not affected, and
requests with no session pass through to the route's own login check.

Switched on per site in .env. With it off (the default) nothing changes.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time

logger = logging.getLogger(__name__)

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

# Write routes a non-admin account may call. Exact paths, then prefixes.
ALLOWED_EXACT = frozenset({
    # Signing in and passwords
    "/login", "/logout", "/auth/logout", "/reset-password", "/change_password",
    "/api/change-password", "/api/users/me/change-password",
    # MCP sign-in and calls
    "/oauth/register", "/oauth/consent", "/oauth/token", "/mcp",
    # Chat and research
    "/api/chat", "/api/auspex/block-options", "/api/auspex/consensus-analysis", "/api/auspex/research",
    # Read-only POSTs (they compute or search; they store nothing shared)
    "/api/markdown_to_html", "/api/vector-summary", "/api/vector-summary-raw",
    "/api/timeline/articles", "/api/brand-watcher/wikidata/search",
    # The account's own settings
    "/api/briefing-preference", "/api/briefing-hide", "/api/incident-preference",
    "/api/notifications/mark-all-read", "/api/notifications/read",
})
ALLOWED_PREFIXES = (
    "/api/auspex/chat/",            # own chat sessions and messages (owner-checked)
    "/api/auspex/research/jobs/",   # cancel own research job
    "/api/saved-dashboards/",       # own saved dashboards (owner-checked)
    "/api/notifications/",          # own notifications; /create is refused below
)
REFUSED_EVEN_WITH_PREFIX = frozenset({"/api/notifications/create"})

_ROLE_TTL_SECONDS = 30.0
_role_cache: dict[str, tuple[str | None, float]] = {}


def read_only_enabled() -> bool:
    return (os.getenv("NON_ADMIN_READ_ONLY") or "").strip().lower() in ("1", "true", "yes", "on")


def allowed_for_non_admin(path: str) -> bool:
    path = path.rstrip("/") or "/"
    if path in REFUSED_EVEN_WITH_PREFIX:
        return False
    if path in ALLOWED_EXACT:
        return True
    return any((path + "/").startswith(p) for p in ALLOWED_PREFIXES)


def _session_identity(session: dict) -> tuple[str | None, str | None]:
    """(username, email) of the logged-in account, either may be None."""
    user = session.get("user")
    if isinstance(user, str) and user:
        return user, None
    if isinstance(user, dict):
        return user.get("username"), user.get("email")
    oauth = session.get("oauth_user")
    if isinstance(oauth, dict):
        return None, oauth.get("email")
    return None, None


def _lookup_role(username: str | None, email: str | None) -> str | None:
    from app.database import get_database_instance
    facade = get_database_instance().facade
    row = facade.get_user_by_username(username) if username else None
    if row is None and email:
        row = facade.get_user_by_email(email)
    return (row or {}).get("role")


async def _role_for(username: str | None, email: str | None) -> str | None:
    key = f"{(username or '').lower()}|{(email or '').lower()}"
    hit = _role_cache.get(key)
    now = time.monotonic()
    if hit and now - hit[1] < _ROLE_TTL_SECONDS:
        return hit[0]
    role = await asyncio.to_thread(_lookup_role, username, email)
    _role_cache[key] = (role, now)
    return role


class NonAdminReadOnlyMiddleware:
    """Must sit inside SessionMiddleware, so scope['session'] is filled."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope.get("type") != "http" or not read_only_enabled()
                or scope.get("method", "GET").upper() in _SAFE_METHODS):
            return await self.app(scope, receive, send)
        path = scope.get("path") or "/"
        if allowed_for_non_admin(path):
            return await self.app(scope, receive, send)
        session = scope.get("session") or {}
        username, email = _session_identity(session)
        if not username and not email:
            # No login: the route's own check answers (401 or a login redirect).
            return await self.app(scope, receive, send)
        role = await _role_for(username, email)
        if role == "admin":
            return await self.app(scope, receive, send)
        logger.warning("read-only account %s refused %s %s", username or email, scope.get("method"), path)
        body = json.dumps({"detail": "This account can read but not change shared settings. "
                                     "Ask an administrator to make this change."}).encode()
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})
