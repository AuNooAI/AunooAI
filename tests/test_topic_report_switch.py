"""The off switch for report generation: reads pass, everything else is refused while it is off."""
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.security.session import verify_session_api


@pytest.fixture
def client():
    from app.routes.topic_report_routes import router
    app = FastAPI()
    app.include_router(router)
    app.dependency_overrides[verify_session_api] = lambda: {"user": "test"}
    return TestClient(app)


def test_default_is_on(monkeypatch):
    from app.services.topic_report_switch import generation_enabled
    monkeypatch.delenv("TOPIC_REPORT_GENERATION_ENABLED", raising=False)
    assert generation_enabled()


def test_off_refuses_start_and_regenerate_before_any_work(client, monkeypatch):
    monkeypatch.setenv("TOPIC_REPORT_GENERATION_ENABLED", "0")
    for path, body in (("/api/topic-reports/start", {"topics": ["x"], "rerun_forecast": True}),
                       ("/api/topic-reports/anything/regenerate", None)):
        r = client.post(path, json=body)
        assert r.status_code == 403, path
        assert "switched off" in r.json()["detail"]


def test_off_still_lists_stored_reports(client, monkeypatch):
    monkeypatch.setenv("TOPIC_REPORT_GENERATION_ENABLED", "0")
    r = client.get("/api/topic-reports/recent")
    assert r.status_code == 200 and "reports" in r.json()


def test_every_route_that_is_not_a_read_is_behind_the_switch():
    from app.routes.topic_report_routes import router
    from app.services.topic_report_switch import generation_switch
    writes = [r for r in router.routes if getattr(r, "methods", None) and r.methods - {"GET", "HEAD", "OPTIONS"}]
    assert writes
    for r in writes:
        assert generation_switch in [d.call for d in r.dependant.dependencies], r.path
