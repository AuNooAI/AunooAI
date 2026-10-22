"""Scheduled observer runs read what was collected since the last run."""
from datetime import datetime, timedelta, timezone

from app.routes.vector_routes import (
    _ONE_ALERT_PER_EVENT,
    _OBSERVER_MAX_AGE_DAYS,
    _observer_window,
)

NOW = datetime(2026, 10, 23, 7, 0, 0)


def test_first_run_reads_days_back():
    collected, published = _observer_window(None, NOW, days_back=7)
    assert collected == NOW - timedelta(days=7)
    assert published == NOW - timedelta(days=_OBSERVER_MAX_AGE_DAYS)


def test_later_run_reads_since_last_run_with_one_day_overlap():
    last = datetime(2026, 10, 22, 7, 0, 30)
    collected, _ = _observer_window(last, NOW, days_back=7)
    assert collected == datetime(2026, 10, 21, 7, 0, 30)


def test_aware_last_run_becomes_naive_local_time():
    last = datetime(2026, 10, 22, 5, 0, tzinfo=timezone.utc)
    collected, _ = _observer_window(last, NOW, days_back=7)
    assert collected.tzinfo is None
    assert collected == (last.astimezone().replace(tzinfo=None) - timedelta(days=1))


def test_days_back_does_not_limit_a_later_run():
    # An agent paused for a week still reads everything collected since it
    # last ran; max_age_days, not days_back, keeps out old stories.
    last = NOW - timedelta(days=8)
    collected, published = _observer_window(last, NOW, days_back=1, max_age_days=10)
    assert collected == NOW - timedelta(days=9)
    assert published == NOW - timedelta(days=10)


def test_window_dates_compare_as_text_like_the_articles_columns():
    collected, _ = _observer_window(None, NOW, days_back=1)
    stamp = collected.strftime('%Y-%m-%d %H:%M:%S')
    assert "2026-10-22 07:00:00.123+02" >= stamp
    assert "2026-10-22 06:59:59+02" < stamp


def test_prompt_rule_asks_for_one_match_per_event():
    assert "ONE match" in _ONE_ALERT_PER_EVENT
