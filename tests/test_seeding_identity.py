"""SocialProfileService.fetch_identity: the seeding detector's account lookup."""
import sys
import types
from types import SimpleNamespace

import pytest

from app.services import social_profile_service as sps


class _Conn:
    def __init__(self):
        self.calls = []

    def execute(self, stmt, params=None):
        self.calls.append((str(stmt), params or {}))

    def commit(self):
        pass


class _DB:
    def __init__(self):
        self.conn = _Conn()

    def _temp_get_connection(self):
        return self.conn


def _install_client(monkeypatch, *, user=None, exc=None):
    class _Reddit:
        def get_user(self, handle, fields=None):
            if exc:
                raise exc
            return user

    class _Client:
        def __init__(self, *a, **k):
            self.reddit = _Reddit()

        def close(self):
            pass

    monkeypatch.setitem(sys.modules, "xpoz", types.SimpleNamespace(XpozClient=_Client))
    from app.services import paid_call_guard
    monkeypatch.setattr(paid_call_guard, "refuse", lambda *a, **k: None)
    monkeypatch.setattr(paid_call_guard, "report", lambda *a, **k: None)
    monkeypatch.setattr(sps.SocialProfileService, "_charge", staticmethod(lambda p, c: True))


def _svc():
    s = sps.SocialProfileService()
    s.api_key = "test"
    return s


def test_found_writes_only_identity_columns(monkeypatch):
    user = SimpleNamespace(id="t2_x", username="Prestigious_Cat_6281",
                           created_at_date="2025-10-22", profile_title=None,
                           profile_description=None, link_karma=1, profile_pic_url=None,
                           verified=False)
    _install_client(monkeypatch, user=user)
    db = _DB()
    assert _svc().fetch_identity(db, "reddit", "Prestigious_Cat_6281") == "found"
    sql, params = db.conn.calls[-1]
    assert params["created"] == "2025-10-22"
    assert params["c"] == "prestigious_cat_6281"
    update = sql.split("DO UPDATE SET", 1)[1]
    # An existing profile keeps its summary and the rest of what _upsert writes.
    for col in ("summary", "topics", "sample_posts", "brand_context", "bio"):
        assert col not in update


def test_empty_record_is_not_found(monkeypatch):
    # Xpoz returns a record with every field None for a deleted account.
    _install_client(monkeypatch, user=SimpleNamespace(id=None, username=None))
    db = _DB()
    assert _svc().fetch_identity(db, "reddit", "WatestacyrDisal881") == "not_found"
    sql, _ = db.conn.calls[-1]
    assert "xpoz_not_found_at" in sql


def test_none_is_not_found(monkeypatch):
    _install_client(monkeypatch, user=None)
    assert _svc().fetch_identity(_DB(), "reddit", "gone") == "not_found"


def test_outage_raises_unavailable(monkeypatch):
    _install_client(monkeypatch, exc=RuntimeError("Usage limit exceeded"))
    db = _DB()
    with pytest.raises(sps.ProfileLookupUnavailable):
        _svc().fetch_identity(db, "reddit", "someone")
    assert db.conn.calls == []


def test_malformed_handle_is_rejected(monkeypatch):
    _install_client(monkeypatch, exc=RuntimeError("Validation failed: username"))
    db = _DB()
    assert _svc().fetch_identity(db, "reddit", "bad handle!") == "rejected"
    assert db.conn.calls == []
