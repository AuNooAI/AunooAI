"""Cutting the published set to a shorter window keeps the open-role counts."""

from app.services import market_publication_store as store


def test_open_role_counts_survive_the_date_cut():
    payload = {
        "cutoff_day": "2026-11-19", "days": 730, "wider": [], "discussion": [],
        "types": [{"event_type": "significant_hiring"}, {"event_type": "funding"},
                  {"event_type": "headcount_change"}],
        "developments": [
            {"event_type": "significant_hiring", "date": None, "headline": "45 open roles"},
            {"event_type": "funding", "date": "2026-11-10"},
            {"event_type": "funding", "date": "2026-09-01"},
            {"event_type": "headcount_change", "date": "2026-10-14"},
        ],
    }
    result = store.restrict_dates(payload, 30)
    kept = [(d["event_type"], d["date"]) for d in result["developments"]]
    assert kept == [("significant_hiring", None), ("funding", "2026-11-10")]
    assert {row["event_type"]: row["n"] for row in result["types"]} == {
        "significant_hiring": 1, "funding": 1, "headcount_change": 0}


def test_event_goes_when_the_market_rejected_the_vendors_own_announcement():
    from app.services.market_assessment import announcement_turned_away

    post = {"uri": "https://linkedin.com/posts/vendor-outage", "voice": "owned"}
    article = {"uri": "https://news.example/outage-hits-defender", "voice": "independent"}
    rejected = {post["uri"]}
    assert announcement_turned_away("vendor", [article, post], rejected)
    # The press reported it first, or the announcement was accepted: it stays.
    assert not announcement_turned_away("press", [article, post], rejected)
    assert not announcement_turned_away("vendor", [article, post], set())
    assert not announcement_turned_away("vendor", [article], rejected)
