"""Read-only rule for non-admin accounts (app/middleware/non_admin_read_only.py)
and the matching refusal of MCP write tools (app/mcp_access/dispatcher.py)."""

import asyncio
from types import SimpleNamespace

import pytest
from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.middleware.sessions import SessionMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from app.middleware import non_admin_read_only as ro

ROLES = {"admin": "admin", "reader": "user"}


async def _login(request: Request):
    request.session["user"] = request.path_params["name"]
    return JSONResponse({"ok": True})


async def _handler(request: Request):
    return JSONResponse({"reached": True})


def _client(monkeypatch, enabled=True):
    monkeypatch.setenv("NON_ADMIN_READ_ONLY", "1" if enabled else "0")
    monkeypatch.setattr(ro, "_lookup_role", lambda u, e: ROLES.get(u))
    ro._role_cache.clear()
    paths = ["/api/topic/{t}", "/api/brand-watcher/brands/{b}", "/api/keyword-monitor/groups",
             "/api/market-monitor/markets/{m}", "/api/auspex/chat/message", "/api/saved-dashboards/save",
             "/api/users/me/change-password", "/mcp", "/oauth/token", "/api/notifications/create",
             "/api/notifications/{n}/mark-read", "/api/briefing-preference"]
    routes = [Route("/test-login/{name}", _login, methods=["GET"])]
    routes += [Route(p, _handler, methods=["GET", "POST", "PUT", "PATCH", "DELETE"]) for p in paths]
    app = Starlette(routes=routes, middleware=[
        Middleware(SessionMiddleware, secret_key="test"),
        Middleware(ro.NonAdminReadOnlyMiddleware),
    ])
    return TestClient(app)


SHARED_WRITES = [
    ("DELETE", "/api/topic/Jabra"),
    ("DELETE", "/api/brand-watcher/brands/2"),
    ("PUT", "/api/brand-watcher/brands/2"),
    ("POST", "/api/keyword-monitor/groups"),
    ("PATCH", "/api/market-monitor/markets/1"),
    ("DELETE", "/api/market-monitor/markets/1"),
    ("POST", "/api/notifications/create"),
]
PERSONAL_WRITES = [
    ("POST", "/api/auspex/chat/message"),
    ("POST", "/api/saved-dashboards/save"),
    ("POST", "/api/users/me/change-password"),
    ("POST", "/mcp"),
    ("POST", "/oauth/token"),
    ("POST", "/api/notifications/7/mark-read"),
    ("POST", "/api/briefing-preference"),
]


@pytest.mark.parametrize("method,path", SHARED_WRITES)
def test_non_admin_cannot_change_shared_data(monkeypatch, method, path):
    c = _client(monkeypatch)
    c.get("/test-login/reader")
    r = c.request(method, path)
    assert r.status_code == 403
    assert "reached" not in r.text


@pytest.mark.parametrize("method,path", SHARED_WRITES)
def test_admin_changes_still_reach_the_route(monkeypatch, method, path):
    c = _client(monkeypatch)
    c.get("/test-login/admin")
    assert c.request(method, path).json() == {"reached": True}


@pytest.mark.parametrize("method,path", PERSONAL_WRITES)
def test_non_admin_keeps_chat_mcp_password_and_own_settings(monkeypatch, method, path):
    c = _client(monkeypatch)
    c.get("/test-login/reader")
    assert c.request(method, path).json() == {"reached": True}


def test_non_admin_can_still_read(monkeypatch):
    c = _client(monkeypatch)
    c.get("/test-login/reader")
    assert c.get("/api/topic/Jabra").json() == {"reached": True}


def test_no_session_is_left_to_the_route(monkeypatch):
    c = _client(monkeypatch)
    assert c.delete("/api/topic/Jabra").json() == {"reached": True}


def test_unknown_account_is_treated_as_non_admin(monkeypatch):
    c = _client(monkeypatch)
    c.get("/test-login/ghost")
    assert c.delete("/api/topic/Jabra").status_code == 403


def test_switch_off_changes_nothing(monkeypatch):
    c = _client(monkeypatch, enabled=False)
    c.get("/test-login/reader")
    assert c.delete("/api/topic/Jabra").json() == {"reached": True}


def test_trailing_slash_and_prefix_tricks(monkeypatch):
    assert ro.allowed_for_non_admin("/api/auspex/chat/message/")
    assert not ro.allowed_for_non_admin("/api/auspex/chatter")
    assert not ro.allowed_for_non_admin("/api/notifications/create/")
    assert not ro.allowed_for_non_admin("/mcp-keys")


# ── MCP write tools ─────────────────────────────────────────────────────────

def _run_dispatch(monkeypatch, role, tool_name, enabled=True):
    from app.mcp_access import dispatcher, tools
    from app.mcp_access.errors import ToolError

    monkeypatch.setenv("NON_ADMIN_READ_ONLY", "1" if enabled else "0")
    called = {}

    async def fake_tool(ctx=None):
        called["yes"] = True
        return {"ok": True}

    spec = SimpleNamespace(name=tool_name, method=None, timeout=5, max_bytes=10_000, properties={}, required=())
    monkeypatch.setattr(tools, "resolve", lambda n: (spec, fake_tool))
    monkeypatch.setattr(dispatcher, "coerce_arguments", lambda s, a: dict(a))

    async def no_record(ctx, **kw):
        return None
    monkeypatch.setattr(dispatcher, "record_tool_call", no_record)
    ctx = SimpleNamespace(role=role, username="u", api_key_id=None, oauth_client_id="c", auth_kind="oauth")
    loop = asyncio.new_event_loop()
    try:
        try:
            loop.run_until_complete(dispatcher.dispatch(ctx, tool_name=tool_name, arguments={}))
            return "ran" if called else "no-call"
        except ToolError as e:
            return "refused: " + str(e)
    finally:
        loop.close()


def test_mcp_write_tool_refused_for_non_admin(monkeypatch):
    assert _run_dispatch(monkeypatch, "user", "add_dalet_battlecard_note").startswith("refused")


def test_mcp_write_tool_allowed_for_admin(monkeypatch):
    assert _run_dispatch(monkeypatch, "admin", "add_dalet_battlecard_note") == "ran"


def test_mcp_read_tool_allowed_for_non_admin(monkeypatch):
    assert _run_dispatch(monkeypatch, "user", "get_pov_overview") == "ran"


def test_mcp_write_tool_unchanged_when_switch_off(monkeypatch):
    assert _run_dispatch(monkeypatch, "user", "add_dalet_battlecard_note", enabled=False) == "ran"
