"""Keep MKIntelUser accounts out of the web app.

An MKIntelUser (app/mcp_access/grants.py) is a vendor's MCP-only account. It
signs in only so the OAuth consent step can run, so a signed-in session with
that role may reach: signing in and out, its password, the OAuth endpoints,
its own connector settings, and the /connector page that explains what to do.
Every other page redirects to /connector; every other API answers 403.

Sits inside SessionMiddleware (added before it in app/middleware/setup.py)
so scope["session"] is filled. The role lookup is cached for 30 s by the
read-only middleware's helper, which this reuses.
"""

from __future__ import annotations

import json
import logging
import re

from app.middleware.non_admin_read_only import _role_for, _session_identity

logger = logging.getLogger(__name__)

MKINTEL_ROLE = "MKIntelUser"
CONNECTOR_PATH = "/connector"

ALLOWED_EXACT = frozenset({
    "/login", "/logout", "/auth/logout", "/reset-password", "/change_password",
    "/api/change-password", "/api/users/me/change-password", "/api/users/me",
    CONNECTOR_PATH, "/api/modules", "/favicon.ico",
})
ALLOWED_PREFIXES = (
    "/oauth/", "/.well-known/", "/mcp", "/api/mcp/me/",
    "/static/", "/assets/", "/connector/",
)


# The public pages of a market's news site. They need no sign-in, and since
# the connector also answers on the news domain a vendor's session cookie now
# reaches them: without this the front page answered that vendor with 403.
PUBLIC_MARKET_PATH = re.compile(
    r"^/api/market-monitor/markets/\d+/(report\.html|feed\.json|feed\.xml|beacon|trial-request|"
    r"vendor-request|news-tip|contact-request|(inquiry|subscribe)(/[a-z]+)?)$")


def allowed_for_mkintel(path: str) -> bool:
    if path in ALLOWED_EXACT:
        return True
    if PUBLIC_MARKET_PATH.match(path):
        return True
    return any(path.startswith(p) for p in ALLOWED_PREFIXES)


class MKIntelGateMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        path = scope.get("path") or "/"
        if allowed_for_mkintel(path):
            return await self.app(scope, receive, send)
        session = scope.get("session") or {}
        username, email = _session_identity(session)
        if not username and not email:
            return await self.app(scope, receive, send)
        role = await _role_for(username, email)
        if role != MKINTEL_ROLE:
            return await self.app(scope, receive, send)
        if path.startswith("/api/"):
            body = json.dumps({"detail": "This account connects AI assistants only. "
                                         "It has no access to the web app."}).encode()
            await send({"type": "http.response.start", "status": 403,
                        "headers": [(b"content-type", b"application/json"),
                                    (b"content-length", str(len(body)).encode())]})
            await send({"type": "http.response.body", "body": body})
            return
        await send({"type": "http.response.start", "status": 302,
                    "headers": [(b"location", CONNECTOR_PATH.encode()), (b"content-length", b"0")]})
        await send({"type": "http.response.body", "body": b""})
