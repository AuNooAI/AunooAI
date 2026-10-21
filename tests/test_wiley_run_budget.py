"""A stated budget before a paid run, and a hard cap during it (21 Oct 2026)."""
from datetime import datetime, timezone

from app.services import wiley_run_budget as wrb


def test_the_estimate_prices_each_part_from_the_measured_rates():
    est = wrb.estimate_run(articles=4354, scenarios=29, events=6000, assessments=29, build=True,
                           rates={"read_article": 0.001, "retrieval_scenario": 1.0, "judge_event": 0.01,
                                  "assess_scenario": 5.0, "build": 10.0})
    assert est["parts"] == {"reading": 4.35, "retrieval": 29.0, "judges": 60.0, "assessments": 145.0, "build": 10.0}
    assert est["total"] == 248.35
    text = wrb.format_estimate(est)
    assert "articles to read: 4,354" in text and "expected total $248.35" in text


def test_a_run_starts_only_with_a_confirmed_cap(monkeypatch):
    monkeypatch.delenv("WILEY_RUN_BUDGET_USD", raising=False)
    assert wrb.confirmed_cap(None) is None
    assert wrb.confirmed_cap(60) == 60.0
    monkeypatch.setenv("WILEY_RUN_BUDGET_USD", "120")
    assert wrb.confirmed_cap(None) == 120.0
    monkeypatch.setenv("WILEY_RUN_BUDGET_USD", "lots")
    assert wrb.confirmed_cap(None) is None
    assert wrb.over_cap(60.01, 60) and not wrb.over_cap(60.0, 60) and not wrb.over_cap(5, 0)


def test_the_watch_stops_the_run_once_when_the_ledger_passes_the_cap():
    reads = iter([10.0, 59.9, 60.5, 70.0])
    stopped = []
    w = wrb.BudgetWatch(60, lambda since: next(reads), since=datetime.now(timezone.utc),
                        on_cap=lambda s: stopped.append(s), kill=False)
    assert w.check() is False and w.check() is False and stopped == []
    assert w.check() is True and stopped == [60.5] and w.tripped
    assert w.check() is False and stopped == [60.5]  # tripped once, not again
    assert w.last_spend == 70.0


def test_a_ledger_read_failure_does_not_stop_the_run():
    def boom(since):
        raise RuntimeError("db down")
    w = wrb.BudgetWatch(60, boom, kill=False)
    assert w.check() is False and not w.tripped
