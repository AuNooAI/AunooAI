"""Collection -> review -> page failure paths. No provider or database calls."""
import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest

from app.services import market_assessment as page
from app.services import market_post_review as review
from app.tasks import market_monitor as monitor


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    import litellm
    from app.services import typesafe_client

    async def no_model(*args, **kwargs):
        raise AssertionError("unexpected paid model call")

    monkeypatch.setattr(litellm, "acompletion", no_model)
    monkeypatch.setattr(typesafe_client, "system_one", lambda *a, **k: pytest.fail("unexpected checker call"))


def draft():
    return {"uri": "https://example.test/release", "vendor": "Acme",
            "source_text": "Acme launches Atlas today.", "verdict": "signal",
            "kind": "launch", "headline": "Acme launches Atlas", "summary": None,
            "customer": None, "reason": "New Atlas product"}


def checked():
    return {"kind": {"choice": "launch", "p_drafted": .95}, "is_news": .95,
            "new_release": .95, "actor": .95,
            "headline": {"verdict": "supports", "p_supports": .95}}


def pipeline_stubs(monkeypatch, *, checker=None, judge="right"):
    monkeypatch.setattr(review, "check_one", checker or (lambda *a: checked()))

    async def correct(_market, items):
        return {v["uri"]: {k: v.get(k) for k in
                ("verdict", "kind", "headline", "summary", "customer")} for v in items}

    async def judge_one(_v):
        return {"verdict": judge, "why": "fixture", "model": "fixture"}

    monkeypatch.setattr(review, "_correct", correct)
    monkeypatch.setattr(review, "_judge_one", judge_one)


def test_complete_vendor_review_survives_to_the_page(monkeypatch):
    pipeline_stubs(monkeypatch)
    v = draft()
    asyncio.run(review.validate_and_correct("Test market", [v]))
    row = {"uri": v["uri"], "title": v["source_text"], "summary": "",
           "article_class": "social", "vendors": [{"brand_id": 1, "vendor": "Acme"}],
           **{"review_" + k: v.get(k) for k in
              ("verdict", "kind", "headline", "summary", "check")}}
    assert page.classify_record(row) == "product_launch"
    assert page.checked_writing(row)[0] == "Acme launches Atlas"
    assert v["check"]["judge"]["verdict"] == "right"


@pytest.mark.parametrize("failure", ["missing", "exception"])
def test_checker_outage_is_held_and_retryable(monkeypatch, failure):
    def checker(*args):
        if failure == "exception":
            raise TimeoutError("checker timed out")
        return None

    pipeline_stubs(monkeypatch, checker=checker)
    v = draft()
    stats = asyncio.run(review.validate_and_correct("Test market", [v]))
    assert v["verdict"] == "commentary"
    assert v["headline"] is None
    assert v["check"]["retryable"] is True
    assert stats["retryable"] == 1


def test_judge_outage_is_retryable_instead_of_permanent_commentary(monkeypatch):
    pipeline_stubs(monkeypatch, judge="unanswered")
    v = draft()
    asyncio.run(review.validate_and_correct("Test market", [v]))
    assert v["verdict"] == "commentary"
    assert v["check"]["retryable"] is True


def test_revalidation_failure_does_not_reuse_an_older_check(monkeypatch):
    v = {**draft(), "check": checked()}

    def fail(*args):
        raise TimeoutError("checker timed out")

    monkeypatch.setattr(review, "check_one", fail)
    asyncio.run(review._validate([v]))
    assert v.get("check") is None


def test_correction_invalidates_check_and_judge_for_previous_words():
    v = {**draft(), "check": checked(), "judge": {"verdict": "right"}}
    review._apply_correction(v, {**draft(), "headline": "Acme releases a different product"})
    assert v.get("check") is None
    assert v.get("judge") is None


def test_research_gets_the_same_news_objection_as_other_developments():
    v = {**draft(), "kind": "research"}
    check = {**checked(), "kind": {"choice": "other", "p_drafted": .01}, "is_news": .1}
    assert any("new development" in x for x in review.objections(v, check))


@pytest.mark.parametrize("which", ["vendor", "press"])
def test_empty_model_readings_count_as_failed_posts(monkeypatch, which):
    async def empty(*args):
        return []

    monkeypatch.setattr(review, "_judge" if which == "vendor" else "_judge_earned", empty)
    run = review.judge_each if which == "vendor" else review._judge_earned_each
    verdicts, failed = asyncio.run(run("Test market", [draft()], "fixture"))
    assert verdicts == [] and failed == 1


def test_incomplete_checker_response_is_not_a_completed_check(monkeypatch):
    from app.services import typesafe_client
    monkeypatch.setattr(typesafe_client, "is_configured", lambda: True)
    monkeypatch.setattr(typesafe_client, "system_one", lambda *a, **k: {
        "answers": {"kind": {"choice": "launch", "probabilities": {"launch": .99}}}})
    assert review.check_one(draft()["source_text"], draft()) is None


def test_press_checker_outage_is_held_for_retry(monkeypatch):
    monkeypatch.setattr(review, "check_one", lambda *args: None)
    v = draft()
    asyncio.run(review._check_earned([v], {v["uri"]: {"title": "Acme releases Atlas", "summary": "New product"}}))
    assert v["verdict"] == "commentary"
    assert v["check"]["retryable"] is True


def test_press_judge_outage_is_held_for_retry(monkeypatch):
    async def unanswered(*args):
        return {"verdict": "unanswered", "why": "timeout"}

    monkeypatch.setattr(review, "_judge_earned_one", unanswered)
    v = {**draft(), "check": checked()}
    stats = asyncio.run(review.judge_earned_before_posting([v], {v["uri"]: {}}))
    assert v["verdict"] == "commentary" and v["check"]["retryable"] is True
    assert stats["retryable"] == 1


def press_row(verdict=None, kind=None, judge=None):
    return {"uri": "https://example.test/story", "article_class": "news",
            "title": "Acme launches Atlas", "summary": "Acme raises funding and adds tools.",
            "vendors": [{"brand_id": 1, "vendor": "Acme"}],
            "review_verdict": verdict, "review_kind": kind,
            "review_check": {"press": {"judge": {"verdict": judge}}}}


@pytest.mark.parametrize("verdict", [None, "noise", "commentary", "excluded"])
def test_press_cannot_bypass_the_review_using_title_patterns(verdict):
    assert page.classify_record(press_row(verdict, "launch")) is None


def test_press_uses_the_reviewed_type_instead_of_retyping_the_title():
    assert page.classify_record(press_row("signal", "partnership", "right")) == "partnership"


@pytest.mark.parametrize("judge", [None, "wrong", "unanswered"])
def test_press_signal_needs_a_completed_final_judge(judge):
    assert page.classify_record(press_row("signal", "launch", judge)) is None


class Connection:
    def __init__(self):
        self.statements = []

    def execute(self, sql, params=None):
        self.statements.append((str(sql), params))
        return self

    def mappings(self):
        return self

    def all(self):
        return []

    def scalar(self):
        return "Test topic"

    def commit(self):
        pass

    def rollback(self):
        pass


def test_transient_vendor_and_press_failures_are_selected_for_retry(monkeypatch):
    conn = Connection()
    monkeypatch.setattr(review, "followed_candidates", lambda *a, **k: [])
    review.candidates(conn, 2)
    assert "retryable" in conn.statements[0][0]
    conn = Connection()
    review.earned_candidates(conn, 2)
    assert "retryable" in conn.statements[0][0]


def test_followed_post_retains_pending_review_on_transient_failure():
    v = {**draft(), "followed": True, "verdict": "commentary",
         "check": {"retryable": True, "held": "checker unavailable"}}
    conn = Connection()
    review.store(conn, 2, [v], "fixture")
    assert not any("UPDATE articles" in sql for sql, _ in conn.statements)
    review.followed_candidates(conn, 2)
    assert "retryable" in conn.statements[-1][0]


def result(*, candidates=1, reviewed=1, failed=0, retryable=0):
    return {"candidates": candidates, "reviewed": reviewed, "batches": 1,
            "failed_batches": 0, "failed_posts": failed,
            "validation": {"retryable": retryable},
            "counts": {"signal": reviewed - retryable, "commentary": retryable, "noise": 0}}


@pytest.mark.parametrize("owned,earned,expected", [
    (result(candidates=2, failed=1), result(candidates=0, reviewed=0), "partial"),
    (result(candidates=0, reviewed=0), result(reviewed=0, failed=1), "failed"),
    (result(), result(reviewed=0, failed=1), "partial"),
    (result(candidates=0, reviewed=0), RuntimeError("press stage failed"), "failed"),
    (result(retryable=1), result(candidates=0, reviewed=0), "failed"),
    (result(), result(candidates=0, reviewed=0), "succeeded"),
])
def test_run_status_includes_post_and_press_failures(monkeypatch, owned, earned, expected):
    closed = []
    monkeypatch.setattr(monitor, "_is_due", lambda *a: True)
    monkeypatch.setattr(monitor, "_post_review_retry_ready", lambda *a: True, raising=False)
    monkeypatch.setattr(monitor.mc, "open_run", lambda *a, **k: 1)
    monkeypatch.setattr(monitor.mc, "close_run", lambda *a, **k: closed.append(k))

    async def vendor(*args, **kwargs):
        return deepcopy(owned)

    async def press(*args, **kwargs):
        if isinstance(earned, Exception):
            raise earned
        return deepcopy(earned)

    monkeypatch.setattr(review, "review", vendor)
    monkeypatch.setattr(review, "review_earned", press)
    monkeypatch.setattr(review, "check_customer_posts", lambda *a, **k: {})
    from app.services import market_post_relevance
    monkeypatch.setattr(monitor, "get_database_instance", lambda: type("DB", (), {
        "_temp_get_connection": lambda self: Connection()})())
    monkeypatch.setattr(Connection, "close", lambda self: None, raising=False)
    monkeypatch.setattr(market_post_relevance, "assess", lambda *a: {})
    asyncio.run(monitor._review_posts(Connection(), {"id": 2, "name": "Test market"}, None))
    assert closed[-1]["status"] == expected
    if expected != "succeeded":
        assert closed[-1]["error"]


@pytest.mark.parametrize("minutes,expected", [(10, 0), (59, 0), (61, 1)])
def test_failed_review_has_a_cooldown_before_models_can_run(monkeypatch, minutes, expected):
    now = datetime(2026, 11, 18, 8, tzinfo=timezone.utc)
    conn = Connection()
    conn.scalar = lambda: now - timedelta(minutes=minutes)
    monkeypatch.setattr(monitor, "_is_due", lambda *a: True)
    monkeypatch.setattr(monitor.mc, "open_run", lambda *a, **k: 1)
    monkeypatch.setattr(monitor.mc, "close_run", lambda *a, **k: None)
    calls = []

    async def stop_after_open(*args, **kwargs):
        calls.append(True)
        raise RuntimeError("fixture stops before models")

    monkeypatch.setattr(review, "review", stop_after_open)
    assert asyncio.run(monitor._review_posts(conn, {"id": 2, "name": "Test market"}, now)) == expected
    assert len(calls) == expected
