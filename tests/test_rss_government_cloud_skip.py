"""Microsoft 365 roadmap items listed only for US government clouds are skipped."""
from app.collectors.rss_collector import government_cloud_only


def _entry(*terms):
    return {"tags": [{"term": t} for t in terms]}


def test_government_only_item_is_skipped():
    assert government_cloud_only(_entry("In development", "GCC", "GCC High", "Teams"))
    assert government_cloud_only(_entry("DoD"))


def test_item_that_also_ships_worldwide_is_kept():
    assert not government_cloud_only(
        _entry("GCC", "DoD", "Worldwide (Standard Multi-Tenant)", "Teams"))


def test_other_feeds_are_untouched():
    assert not government_cloud_only({"title": "x"})
    assert not government_cloud_only(_entry("Technology", "AI"))
    assert not government_cloud_only({"tags": None})
