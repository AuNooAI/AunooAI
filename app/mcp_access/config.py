"""Site-level constants for the MCP server.

One place for the public base URL (which the OAuth issuer, audience and
discovery documents all derive from) so the value cannot drift between
modules the way it did in the saas tree.
"""

from __future__ import annotations

import os
from contextvars import ContextVar
from datetime import timedelta
from urllib.parse import urlparse

PROTOCOL_VERSION = "2024-11-05"
# Versions we will echo back if the client asks for one of them. Claude.ai
# sends the newest; older clients send nothing.
ACCEPTED_PROTOCOL_VERSIONS = {"2024-11-05", "2025-03-26", "2025-06-18"}

SERVER_VERSION = "0.1.0"

ACCESS_TOKEN_TTL = timedelta(hours=1)
REFRESH_TOKEN_TTL = timedelta(days=90)
AUTHORIZATION_CODE_TTL = timedelta(minutes=5)
PENDING_CONSENT_TTL = timedelta(minutes=5)

WORKSPACE_SCOPE = "mcp:workspace"

# Default per-call limits. Tool-specific overrides live in tools.py.
TOOL_TIMEOUT_SECONDS = 20.0
MAX_RESPONSE_BYTES = 32 * 1024
TRUNCATION_MARKER = "…truncated; narrow the query or lower the limit"

# How many tool calls may run at once. Each one occupies a worker thread
# for its whole duration (the Auspex tools do synchronous database work),
# and a timed-out call keeps its thread until it finishes on its own.
MAX_CONCURRENT_TOOL_CALLS = 4


# The origin the current request arrived on, when it is one of the site's
# extra public origins. Set per request by ``PublicOriginMiddleware``.
_request_origin: ContextVar[str | None] = ContextVar("mcp_request_origin", default=None)


def extra_origins() -> tuple[str, ...]:
    """Other public origins this site's connector answers on, from
    ``MCP_EXTRA_ORIGINS`` (comma-separated, e.g. ``https://aisocnews.com``).

    A market site has a public news domain as well as its app domain, and a
    customer should be given the news domain. Each origin is its own OAuth
    issuer and audience: a token issued at one is refused at the other."""
    out = []
    for raw in (os.getenv("MCP_EXTRA_ORIGINS") or "").split(","):
        o = raw.strip().rstrip("/").lower()
        if o.startswith("https://") and o not in out:
            out.append(o)
    return tuple(out)


def origin_for_host(host: str | None) -> str | None:
    """The extra origin a request's Host header names, or None."""
    h = (host or "").strip().lower()
    if not h:
        return None
    o = f"https://{h}"
    return o if o in extra_origins() else None


def customer_url() -> str:
    """The origin to print in mail to a customer: ``MCP_PUBLIC_ORIGIN`` when
    it is one of the extra origins, else the app's own."""
    o = (os.getenv("MCP_PUBLIC_ORIGIN") or "").strip().rstrip("/").lower()
    return o if o and o in extra_origins() else default_base_url()


class PublicOriginMiddleware:
    """Pure ASGI: remembers which public origin a request came in on, so the
    discovery documents, the token issuer and audience, and the pages all
    name the address the client is using."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            return await self.app(scope, receive, send)
        host = None
        for k, v in scope.get("headers") or ():
            if k == b"host":
                host = v.decode("latin-1")
                break
        origin = origin_for_host(host)
        if origin is None:
            return await self.app(scope, receive, send)
        token = _request_origin.set(origin)
        try:
            return await self.app(scope, receive, send)
        finally:
            _request_origin.reset(token)


def base_url() -> str:
    """Public origin for the current request, without a trailing slash: the
    extra origin it arrived on, else the site's own (``default_base_url``)."""
    return _request_origin.get() or default_base_url()


def default_base_url() -> str:
    """Public origin of this site, without a trailing slash.

    ``APP_URL`` is the documented variable. ``DOMAIN`` is the fallback every
    tenant .env carries. The last resort keeps imports working in a test
    process that has neither.
    """
    raw = (os.getenv("APP_URL") or "").strip().rstrip("/")
    if raw:
        return raw
    domain = (os.getenv("DOMAIN") or "").strip().rstrip("/")
    if domain:
        if domain.startswith("http://") or domain.startswith("https://"):
            return domain
        return f"https://{domain}"
    return "http://localhost"


def host_name() -> str:
    return urlparse(base_url()).netloc or base_url()


def mcp_audience() -> str:
    return f"{base_url()}/mcp"


def issuer() -> str:
    return base_url()


def server_name() -> str:
    return f"Aunoo — {host_name()}"


def signing_secret() -> str:
    """Secret for OAuth access tokens. Same key the app uses for its own
    JWTs (``app/security/auth.py``), so one rotation covers both."""
    secret = os.getenv("NORN_SECRET_KEY")
    if not secret:
        raise RuntimeError(
            "NORN_SECRET_KEY is not set; the MCP OAuth flow cannot sign tokens"
        )
    return secret


def web_search_configured() -> bool:
    """Bright Data or Google can answer a web search on this site."""
    return bool(os.getenv("BRIGHTDATA_MCP_TOKEN")) or google_search_configured()


def google_search_configured() -> bool:
    key = os.getenv("GOOGLE_API_KEY") or os.getenv("GOOGLE_SEARCH_API_KEY")
    cse = os.getenv("GOOGLE_CSE_ID") or os.getenv("GOOGLE_SEARCH_ENGINE_ID")
    return bool(key and cse)


def saas_skills_url() -> str:
    """Base URL of the saas Skills API that rates outlets and articles for this
    site (Trust Signals). Empty when the site has no saas key."""
    return (os.getenv("SAAS_SKILLS_URL") or "").strip().rstrip("/")


def saas_skills_key() -> str:
    return (os.getenv("SAAS_SKILLS_KEY") or "").strip()


def saas_skills_configured() -> bool:
    return bool(saas_skills_url() and saas_skills_key())
