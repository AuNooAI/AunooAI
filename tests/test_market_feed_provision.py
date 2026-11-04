"""Feed subscriptions sold on Cyberfuturists and fulfilled here: the signed
requests, issuing credentials once, rotating them, cutting them off, and the
health figures.

The DB tests write rows tagged with refs starting ``pytestfeed`` and the email
pytest-feed@example.com, and delete them (and their MCP keys) afterwards.
"""

from __future__ import annotations

import hmac
import json
import time
import uuid
from hashlib import sha256

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.routes.market_feed_provision_routes import router
from app.services import market_feed_provision as prov
from app.services import market_subscription as msub

SECRET = "pytest-feed-secret"
EMAIL = "pytest-feed@example.com"
MARKET = 2


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("FEED_PROVISION_SECRET", SECRET)
    monkeypatch.setenv("FEED_PUBLIC_SITE", "https://aisocnews.com")
    app = FastAPI()
    app.include_router(router, prefix="/api/market-monitor")
    return TestClient(app)


@pytest.fixture()
def db():
    from app.database import get_database_instance

    try:
        c = get_database_instance()._temp_get_connection()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"no database available: {exc}")
    if c.execute(text("SELECT to_regclass('market_subscriptions')")).scalar() is None:
        pytest.skip("market_subscriptions not migrated here")
    if not c.execute(text("SELECT 1 FROM bw_markets WHERE id = :m"), {"m": MARKET}).scalar():
        pytest.skip("market 2 not here")
    try:
        yield c
    finally:
        c.rollback()
        c.execute(text("DELETE FROM market_subscriptions WHERE email = :e"), {"e": EMAIL})
        c.execute(text("DELETE FROM mcp_api_keys WHERE name LIKE :n"), {"n": f"%({EMAIL})"})
        c.commit()
        c.close()


def _ref() -> str:
    return "pytestfeed" + uuid.uuid4().hex[:16]


def _signed(body: bytes, ts: int | None = None, secret: str = SECRET):
    ts = ts or int(time.time())
    sig = hmac.new(secret.encode(), f"{ts}.".encode() + body, sha256).hexdigest()
    return {"X-Feed-Timestamp": str(ts), "X-Feed-Signature": sig, "Content-Type": "application/json"}


def _post(client, payload, **kw):
    body = json.dumps(payload).encode()
    return client.post(f"/api/market-monitor/markets/{MARKET}/feed-provision", content=body,
                       headers=_signed(body, **kw))


def test_no_secret_means_the_routes_do_not_exist(client, monkeypatch):
    monkeypatch.delenv("FEED_PROVISION_SECRET")
    assert _post(client, {"action": "info", "refs": []}).status_code == 404


def test_a_wrong_signature_is_refused(client):
    assert _post(client, {"action": "info", "refs": []}, secret="guess").status_code == 401


def test_an_old_signature_is_refused(client):
    assert _post(client, {"action": "info", "refs": []}, ts=int(time.time()) - 3600).status_code == 401


def test_unknown_action_is_a_bad_request(client):
    assert _post(client, {"action": "drop_table"}).status_code == 400


def test_activate_issues_credentials_once(client, db):
    ref = _ref()
    r = _post(client, {"action": "activate", "ref": ref, "email": EMAIL, "name": "Py Test",
                       "stripe_subscription_id": "sub_pytestfeed_" + ref[-8:]})
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["access_token"].startswith("dsk_") and got["mcp_key"]
    assert got["access_url"].startswith("https://aisocnews.com/?key=dsk_")
    assert msub.active_by_key(db, MARKET, got["access_token"])["id"] == got["row_id"]
    again = _post(client, {"action": "activate", "ref": ref, "email": EMAIL})
    assert again.status_code == 409 and again.json()["row_id"] == got["row_id"]


def test_activate_needs_a_real_email_and_ref(client, db):
    assert _post(client, {"action": "activate", "ref": _ref(), "email": "nope"}).status_code == 400
    assert _post(client, {"action": "activate", "ref": "x';--", "email": EMAIL}).status_code == 400


def test_reissue_rotates_and_revokes_the_old_key(client, db):
    ref = _ref()
    first = _post(client, {"action": "activate", "ref": ref, "email": EMAIL}).json()
    old_key_id = db.execute(text("SELECT mcp_key_id FROM market_subscriptions WHERE id = :i"),
                            {"i": first["row_id"]}).scalar()
    second = _post(client, {"action": "reissue", "ref": ref})
    assert second.status_code == 200
    new = second.json()
    assert new["access_token"] != first["access_token"] and new["mcp_key"] != first["mcp_key"]
    assert msub.active_by_key(db, MARKET, first["access_token"]) is None
    assert msub.active_by_key(db, MARKET, new["access_token"]) is not None
    assert db.execute(text("SELECT revoked_at IS NOT NULL OR NOT is_active FROM mcp_api_keys WHERE id = :k"),
                      {"k": old_key_id}).scalar()
    assert _post(client, {"action": "reissue", "ref": _ref()}).status_code == 404


def test_cancelling_cuts_access_and_cannot_be_undone(client, db):
    ref = _ref()
    got = _post(client, {"action": "activate", "ref": ref, "email": EMAIL}).json()
    assert _post(client, {"action": "set_status", "ref": ref, "status": "past_due"}).json()["status"] == "past_due"
    assert msub.active_by_key(db, MARKET, got["access_token"]) is not None  # retry window keeps access
    assert _post(client, {"action": "set_status", "ref": ref, "status": "cancelled"}).status_code == 200
    assert msub.active_by_key(db, MARKET, got["access_token"]) is None
    key_id = db.execute(text("SELECT mcp_key_id FROM market_subscriptions WHERE id = :i"),
                        {"i": got["row_id"]}).scalar()
    assert db.execute(text("SELECT revoked_at IS NOT NULL OR NOT is_active FROM mcp_api_keys WHERE id = :k"),
                      {"k": key_id}).scalar()
    assert _post(client, {"action": "set_status", "ref": ref, "status": "active"}).status_code == 409
    assert _post(client, {"action": "reissue", "ref": ref}).status_code == 409


def test_info_reports_each_subscription(client, db):
    ref = _ref()
    got = _post(client, {"action": "activate", "ref": ref, "email": EMAIL}).json()
    rows = _post(client, {"action": "info", "refs": [ref, _ref()]}).json()["rows"]
    assert len(rows) == 1 and rows[0]["ref"] == ref and rows[0]["row_id"] == got["row_id"]
    assert rows[0]["status"] == "active" and rows[0]["mcp_calls_30d"] == 0


def test_health_reports_figures(client, db):
    ts = int(time.time())
    r = client.get(f"/api/market-monitor/markets/{MARKET}/feed-health", headers=_signed(b"", ts=ts))
    assert r.status_code == 200, r.text
    h = r.json()
    for k in ("articles_24h", "last_article_at", "vendors", "last_market_run_at",
              "mcp_calls_24h", "subscribers_active", "git_sha"):
        assert k in h
    assert h["vendors"] and h["vendors"] > 0
    assert client.get(f"/api/market-monitor/markets/{MARKET}/feed-health").status_code == 401


def test_signature_check_unit():
    import os
    os.environ["FEED_PROVISION_SECRET"] = SECRET
    try:
        body = b'{"a":1}'
        h = _signed(body)
        assert prov.signature_ok(h["X-Feed-Timestamp"], h["X-Feed-Signature"], body)
        assert not prov.signature_ok(h["X-Feed-Timestamp"], h["X-Feed-Signature"], body + b" ")
    finally:
        del os.environ["FEED_PROVISION_SECRET"]
