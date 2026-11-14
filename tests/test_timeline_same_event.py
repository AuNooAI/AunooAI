"""The rule that decides a timeline event is one already held, told again,
and the rule that dates an event by the articles it cites. Every case here is
a pair that was on bugfixing's timelines on 13 Nov 2026."""
from datetime import date

from app.services.timeline_events import evidence_date
from app.services.timeline_same_event import event_class, find_earlier, same_event


def test_reworded_acquisition_is_the_same_event():
    assert same_event(
        "Palo Alto Networks negotiates to acquire Clutch Security for approximately $500 million",
        "Palo Alto Networks in talks to acquire Clutch Security for $500 million",
        date(2026, 11, 7), date(2026, 11, 12))


def test_funding_round_reported_again_with_another_figure():
    # $34M in total, of which a $28M Series A: one round, two headlines.
    assert same_event("Mave raises $34M and launches AI security incident analysis platform",
                      "Mave raises $28M Series A led by Red Dot Capital Partners",
                      date(2026, 10, 25), date(2026, 11, 12))


def test_same_round_label_matches_at_any_distance():
    assert same_event("Daylight Security completes Series A funding round",
                      "Daylight Security raises $33 million Series A led by Craft Ventures",
                      date(2026, 3, 18), date(2026, 10, 1))


def test_a_later_round_is_a_new_event():
    assert not same_event("Daylight Security raises $33 million Series A led by Craft Ventures",
                          "Daylight Security raises $80M Series B at $400M valuation led by Goldman Sachs",
                          date(2026, 10, 1), date(2026, 11, 11))


def test_unlabelled_funding_far_apart_is_a_new_event():
    assert not same_event("Mave raises $34 million funding round", "Mave raises $60 million funding round",
                          date(2026, 1, 5), date(2026, 11, 12))


def test_same_wording_about_another_company_is_another_event():
    assert not same_event("Torq named to Fortune Cyber 60 for third consecutive year",
                          "BlinkOps named to Fortune Cyber 60 for third consecutive year")
    assert not same_event("Conifers.ai named Leader in IDC MarketScape for AI SOC Platforms 2026",
                          "Torq named Leader in IDC MarketScape Worldwide Standalone AI SOC Platforms 2026")


def test_a_response_to_an_event_is_not_the_event():
    assert not same_event("Iran proposes 7-day plan to reopen Strait of Hormuz and start nuclear talks",
                          "Trump rejects Iran's 7-day plan to reopen Strait of Hormuz and start nuclear talks")


def test_raise_without_an_amount_is_not_funding():
    assert event_class("ASML Raises 2026 Sales Forecast and Pledges Capacity Boost") != "funding"
    assert event_class("Trump restricts Anthropic AI tools, raising sovereignty concerns") != "funding"
    assert event_class("Mave raises $28M Series A led by Red Dot Capital Partners") == "funding"
    assert not same_event("ASML Raises 2026 Sales Forecast and Pledges Capacity Boost",
                          "ASML Valuation Approaches $700 Billion Milestone",
                          date(2026, 7, 17), date(2026, 7, 20))


def test_different_events_for_one_company_stay_apart():
    assert not same_event("Mave raises $34 million funding round",
                          "Mave launches AI agent platform for security operations",
                          date(2026, 10, 23), date(2026, 10, 23))


def test_find_earlier_ignores_events_outside_the_lookback():
    held = [{"title": "Tuskira launches Kairo AI-driven breach modeling capability",
             "event_date": date(2025, 9, 6)}]
    assert find_earlier("Tuskira launches Kairo breach modeling capability", date(2026, 10, 1), held) is None
    held[0]["event_date"] = date(2026, 9, 6)
    hit = find_earlier("Tuskira launches Kairo breach modeling capability", date(2026, 10, 1), held)
    assert hit and hit[0] is held[0]


def test_event_is_dated_by_the_newest_article_it_cites():
    target = date(2026, 10, 1)
    # Three posts from November 2025, collected on 1 October 2026.
    old = [{"published": date(2025, 11, 4)}, {"published": date(2025, 11, 5)}]
    assert evidence_date(old, target) == date(2025, 11, 5)
    # One old background piece does not drag a new event into the past.
    assert evidence_date(old + [{"published": target}], target) == target
    # No readable date, or a date after the run day, says nothing.
    assert evidence_date([{"published": None}], target) == target
    assert evidence_date([{"published": date(2026, 10, 9)}], target) == target
    assert evidence_date([], target) == target
