"""The retry sweep re-analyses failed articles. The analysis replaces the tags
column, so the sweep must pass the row's existing tags through or the
collector's tags are lost (PERI TED notice 729556-2026, 21 Oct 2026)."""
from app.services.automated_ingest_service import _merge_matched_keyword_tags
from app.tasks.enrichment_retry_sweep import _article_dict


def test_existing_tags_survive_reanalysis():
    row = {"uri": "u", "topic": "t", "tags": "src:procurement, src:ted,ted:award"}
    merged = _merge_matched_keyword_tags(_article_dict(row), ["tram", "Gdansk"]).split(",")
    assert merged[:2] == ["tram", "Gdansk"]
    assert {"src:procurement", "src:ted", "ted:award"} <= set(merged)


def test_no_tags_on_row():
    assert _article_dict({"uri": "u", "tags": None})["_matched_keywords"] == []
    assert _merge_matched_keyword_tags(_article_dict({"uri": "u"}), ["a"]) == "a"
