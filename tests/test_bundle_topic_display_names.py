"""The bundle brief names each topic by its deck overlay's display_name, but
assessments are filed under the topic itself.

On bugfixing (14 Oct 2026) the quarterly brief saved "AI in the SOC" for the
topic "Market Monitoring SOC Automation". Every reader looked the display name
up directly and found no assessment, so the editor's per-topic tab said "no
assessment yet", and regenerate and the preview deck both failed. These tests
use fakes: no database, no overlay files.
"""

import asyncio

import pytest

import app.services.forecast_assessment_service as fas
import app.services.wiley_delivery_service as wds
from app.services import wiley_bundle_supervisor as wbs

ASSESSMENTS = {"Market Monitoring SOC Automation": {"id": "a1", "topic": "Market Monitoring SOC Automation", "summary": {}}}
OVERLAYS = {"Market Monitoring SOC Automation": {"display_name": "AI in the SOC"}}


class _Facade:
    def get_latest_forecast_assessment_by_topic(self, topic):
        return ASSESSMENTS.get(topic)

    def get_forecast_bundle_synthesis(self, cadence, period_label):
        return {"topics": ["AI in the SOC"]}


class _Db:
    facade = _Facade()


@pytest.fixture(autouse=True)
def _fakes(monkeypatch):
    monkeypatch.setattr(fas, "_load_deck_overlay", lambda topic, scenarios=None: OVERLAYS.get(topic, {}))
    monkeypatch.setattr(wds, "_all_topics_with_assessments", lambda db: list(ASSESSMENTS))
    monkeypatch.setattr("app.database.get_database_instance", lambda: _Db())


def test_display_name_finds_the_topics_assessment():
    assert wbs.latest_assessment_for_bundle_topic(_Db(), "AI in the SOC")["id"] == "a1"


def test_topic_name_still_works_directly():
    assert wbs.latest_assessment_for_bundle_topic(_Db(), "Market Monitoring SOC Automation")["id"] == "a1"


def test_unknown_name_finds_nothing():
    assert wbs.latest_assessment_for_bundle_topic(_Db(), "Nothing Like It") == {}


def test_period_items_carry_the_display_name_like_the_full_build():
    items = asyncio.run(wbs._load_items_for_period("quarterly", "Q4 2026"))
    assert [(a["id"], a["topic"]) for a, _r, _p in items] == [("a1", "AI in the SOC")]
