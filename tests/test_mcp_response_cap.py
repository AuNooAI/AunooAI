"""A tool result over the byte cap must stay a parseable object. Before 13 Nov
2026 it was cut at the cap and returned as a string of unfinished JSON."""
import json

from app.mcp_access.dispatcher import cap_payload, compact_article_rows


def _vendors(n):
    return [{"brand_id": i, "vendor": f"Vendor {i}", "note": "x" * 300} for i in range(n)]


def test_under_the_cap_is_untouched():
    payload = {"vendors": _vendors(3)}
    out = cap_payload(payload, max_bytes=32 * 1024)
    assert out == {"truncated": False, "data": payload}


def test_over_the_cap_loses_rows_and_stays_an_object():
    payload = {"market_id": 2, "vendors": _vendors(400), "note": "keep me"}
    out = cap_payload(payload, max_bytes=32 * 1024)
    assert out["truncated"] is True
    assert isinstance(out["data"], dict)
    assert out["data"]["note"] == "keep me"
    kept = out["data"]["vendors"]
    assert 0 < len(kept) < 400
    assert kept == payload["vendors"][:len(kept)]          # rows drop from the end
    assert out["omitted"]["vendors"] == {"returned": len(kept), "total": 400}
    assert len(json.dumps(out, default=str).encode()) <= 32 * 1024


def test_the_longest_nested_list_is_the_one_shortened():
    payload = {"analyses": {"funding": {"momentum": _vendors(300)},
                            "hiring": {"by_role": [{"role": "SOC analyst", "openings": 4}] * 3}}}
    out = cap_payload(payload, max_bytes=32 * 1024)
    assert isinstance(out["data"], dict)
    assert len(out["data"]["analyses"]["hiring"]["by_role"]) == 3
    assert "analyses.funding.momentum" in out["omitted"]


def test_text_with_no_list_still_gets_the_old_cut():
    out = cap_payload({"report": "y" * 100_000}, max_bytes=32 * 1024)
    assert out["truncated"] is True and isinstance(out["data"], str)


def test_article_rows_lose_empty_and_internal_columns():
    row = {"uri": "https://e.x/a", "title": "T", "summary": "", "bias": None, "tags": [],
           "relevance_attempts": 2, "url_key": "e.x/a", "canonical_url": "https://e.x/a",
           "topic_alignment_score": 0.8}
    out = compact_article_rows({"articles": [row], "total_articles": 1})
    assert out["articles"] == [{"uri": "https://e.x/a", "title": "T", "topic_alignment_score": 0.8}]
    assert out["total_articles"] == 1


def test_a_market_name_stands_for_its_topic(monkeypatch):
    from app.mcp_access import grants
    monkeypatch.setattr(grants, "_alias_cache", (
        {"ai in the soc": "Market Monitoring SOC Automation",
         "ai-in-the-soc": "Market Monitoring SOC Automation"},
        {"Market Monitoring SOC Automation": "AI in the SOC"}, 10**12))
    assert grants.canonical_topic("AI in the SOC") == "Market Monitoring SOC Automation"
    assert grants.canonical_topic(" ai-in-the-soc ") == "Market Monitoring SOC Automation"
    assert grants.canonical_topic("Geopolitical Hotspots") == "Geopolitical Hotspots"
    assert grants.market_name_for_topic("Market Monitoring SOC Automation") == "AI in the SOC"


def test_briefing_lint_flags_a_name_the_facts_never_mention():
    from app.services.market_briefing import unknown_names
    facts = {"announcements": [{"vendor": "SentinelOne", "title": "SentinelOne: Los Angeles serves four million"},
                               {"vendor": "CrowdStrike", "title": "CrowdStrike adds agents"}]}
    text = 'CrowdStrike shipped agents. The SentinelLos Angeles "nine-FTE equivalent" is one case. SentinelOne agrees.'
    assert [l["detail"].split("'")[1] for l in unknown_names(text, facts)] == ["SentinelLos"]


def test_the_untranslated_copy_is_dropped_when_it_is_the_same_text():
    from app.mcp_access.dispatcher import compact_article_rows
    out = compact_article_rows({"articles": [
        {"uri": "u1", "title": "Torq ships agents", "original_title": "Torq ships agents",
         "summary": "s", "original_summary": "s"},
        {"uri": "u2", "title": "Sekoia is certified", "original_title": "Sekoia est certifié",
         "summary": "s", "original_summary": "résumé"}]})["articles"]
    assert "original_title" not in out[0] and "original_summary" not in out[0]
    assert out[1]["original_title"] == "Sekoia est certifié" and out[1]["original_summary"] == "résumé"
