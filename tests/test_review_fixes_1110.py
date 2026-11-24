"""Fixes from the 10 Nov 2026 code review (the parts that run without a database)."""
import re

from app.services.scrape_errors import SCRAPE_ERROR, is_scrape_error


def test_scrape_error_messages_are_recognised_and_articles_are_not():
    for msg in ("Failed to fetch article content: 403", "  Error scraping article", "failed to scrape x",
                "Article content cannot be fetched", "Error fetching https://x"):
        assert is_scrape_error(msg), msg
    assert not is_scrape_error("The SOC team failed to fetch coffee before the incident.")
    assert not is_scrape_error("") and not is_scrape_error(None)
    from app.services.wiley_source_capture import _SCRAPE_ERROR
    assert _SCRAPE_ERROR is SCRAPE_ERROR


def test_markdown_safe_placeholders_in_grouped_limits():
    from app.services import wiley_publication as pub

    limits = [f"E{i}: capture failed for https://example.com/{i} after E{i}" for i in range(40)]
    out = pub.displayed_limits(limits)
    assert len(out) == 1 and "(source URL)" in out[0] and "(event ID)" in out[0]
    assert "<" not in out[0]


def test_process_spend_reader_leaves_out_the_site_models(monkeypatch):
    from app.services import llm_usage_logger as lul

    monkeypatch.setattr(lul, "_PROCESS_SPEND_USD", 0.0)
    row = lambda alias, cost: ("ingest", alias, alias, "bedrock", 1, 1, 2, cost, 1, "success", None, None)  # noqa: E731
    lul._enqueue(row("amazon.nova-micro-v1:0", 0.5))
    assert lul._PROCESS_SPEND_USD == 0.0
    lul._enqueue(row("claude-sonnet-5-5", 0.25))
    assert lul._PROCESS_SPEND_USD == 0.25
    assert lul._site_model("us.amazon.NOVA-lite", None) and not lul._site_model("haiku", "claude-haiku-5-5")


def test_weekly_post_waits_for_a_frozen_week():
    # The guard reads the stored chart for the exact week it is about to mail.
    import inspect

    from app.tasks import market_monitor as mm

    src = inspect.getsource(mm._refresh_chart)
    assert "mc.week_frozen(own, market[\"id\"], week)" in src
    # The retry gap is set only after the week is known to be frozen.
    assert src.index("week_frozen") < src.index("_POST_RETRY_AFTER[key] = now")


def test_similar_articles_take_a_scan_strategy():
    from app import vector_store_pgvector as vs
    import inspect

    assert vs._pick_strategy(10, True) == "exact" and vs._pick_strategy(10 ** 6, True) == "iterative"
    assert vs._pick_strategy(10 ** 6, False) == "index"
    assert vs._strategy_sql("exact") == "SET LOCAL enable_indexscan = off"
    for fn in (vs.similar_articles, vs.similar_articles_async):
        src = inspect.getsource(fn)
        assert "__import__" not in src and "enable_indexscan = off" in src
