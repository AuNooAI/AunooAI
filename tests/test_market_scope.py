"""One rule for what is in a market (app/services/market_scope.py).

The page, the briefing, the timeline and the developments list each used to
carry their own copy of it, and the copies drifted (13 Nov 2026). These tests
keep the readers on the shared rule and stop a new reader appearing without it.
"""
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]

#: Readers that must build their filter from market_scope.
ON_THE_RULE = (
    "app/services/market_corpus.py",       # the public market page
    "app/services/market_briefing.py",     # the weekly and monthly briefing
    "app/services/timeline_events.py",     # timeline events and its detectors
    "app/services/market_assessment.py",   # the developments list (page and connector)
)

#: Files that read bw_market_articles with a filter of their own and have not
#: been moved yet. Moving one means deleting it from this list. Do not add to it.
NOT_YET = {
    "app/services/market_analysis.py", "app/services/market_publish.py",
    "app/services/market_weekly_post.py", "app/services/market_lists.py",
    "app/services/market_horizon.py", "app/services/market_benchmark.py",
    "app/services/market_findings.py", "app/services/market_seeding_store.py",
    "app/routes/market_monitor_routes.py", "app/routes/vector_routes.py",
}

#: Files that write the table or review its rows; they are not readers of
#: "what is in the market" and need no scope rule.
WRITERS_AND_REVIEW = {
    "app/services/entity_event_extractors/coverage.py",
    "app/services/entity_event_extractors/owned_post.py",
    "app/services/entity_events.py", "app/services/entity_ingest.py",
    "app/services/market_actor_review.py", "app/services/market_follow.py",
    "app/services/market_post_relevance.py", "app/services/market_post_review.py",
    "app/services/market_report_html.py", "app/services/market_wider_review.py",
    "app/services/market_scope.py", "app/tasks/market_monitor.py",
    "app/services/market_admission.py",
}


def _touching():
    out = set()
    for path in (ROOT / "app").rglob("*.py"):
        if "bw_market_articles" in path.read_text(encoding="utf-8", errors="ignore"):
            out.add(str(path.relative_to(ROOT)))
    return out


def test_readers_use_the_shared_rule():
    for rel in ON_THE_RULE:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "market_scope.shown_sql()" in src, f"{rel} no longer uses market_scope.shown_sql()"


def test_readers_do_not_carry_their_own_copy():
    for rel in ON_THE_RULE:
        src = (ROOT / rel).read_text(encoding="utf-8")
        assert "PASSES_SQL" not in src, (
            f"{rel} builds the market filter from PASSES_SQL again; use market_scope")


def test_no_new_reader_without_the_rule():
    known = set(ON_THE_RULE) | NOT_YET | WRITERS_AND_REVIEW
    new = _touching() - known
    assert not new, (
        f"{sorted(new)} read bw_market_articles. Build the filter from "
        "app/services/market_scope.py and add the file to ON_THE_RULE.")


def test_the_rule_names_all_three_conditions():
    from app.services import market_scope
    sql = market_scope.shown_sql()
    assert "'excluded'" in sql                      # an operator took it out
    assert "relevance" in sql                       # the relevance check turned it away
    assert re.search(r"review_check->'relevance'", sql)   # a vendor post not about the market
    assert "ma.review_verdict IN ('signal', 'commentary')" in market_scope.read_and_kept_sql()
