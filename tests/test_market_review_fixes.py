"""Post review fixes of 23 Nov 2026: the reason field, one-post answers and
the "is this partnership new?" check."""
from app.services import market_post_review as review


def draft():
    return {"uri": "https://example.test/release", "vendor": "Acme",
            "source_text": "Acme launches Atlas today.", "verdict": "signal",
            "kind": "launch", "headline": "Acme launches Atlas", "summary": None,
            "customer": None, "reason": "New Atlas product"}


def checked():
    return {"kind": {"choice": "launch", "p_drafted": .95}, "is_news": .95,
            "headline": {"verdict": "supports", "p_supports": .95}, "actor": .95}

def test_a_confirming_second_read_keeps_the_first_reason():
    v = {**draft(), "reason": "Launch of Org Brain product"}
    review._apply_correction(v, {**draft(), "reason": "Confirmed, matches post"})
    assert v["reason"] == "Launch of Org Brain product"
    assert v["second_reason"] == "Confirmed, matches post"
    assert "first_draft" not in v


def test_a_reworded_headline_keeps_the_first_reason():
    v = {**draft(), "reason": "Launch of Org Brain product"}
    review._apply_correction(v, {**draft(), "headline": "Acme releases a different product",
                                 "reason": "Confirmed; headline tightened"})
    assert v["reason"] == "Launch of Org Brain product"


def test_a_changed_kind_takes_the_correctors_reason():
    v = {**draft(), "reason": "Launch of Org Brain product"}
    review._apply_correction(v, {**draft(), "kind": "partnership",
                                 "reason": "Integration with Okta, not a release"})
    assert v["kind"] == "partnership"
    assert v["reason"] == "Integration with Okta, not a release"


def test_one_object_is_an_answer_for_one_post():
    item = {"verdict": "signal", "kind": "launch", "headline": "Acme releases Org Brain"}
    assert review._as_list(item, "posts") == [{**item, "n": 1}]
    assert review._as_list({"n": 3, "happened": "2026-11-01"}, "articles")[0]["n"] == 3
    assert review._as_list({"posts": [item]}, "posts") == [item]
    assert review._as_list({"note": "nothing here"}, "posts") == []


def test_a_partnership_milestone_is_not_a_new_partnership():
    v = {**draft(), "kind": "partnership", "headline": "HarfangLab and Sekoia reach 200+ shared customers"}
    check = {**checked(), "kind": {"choice": "partnership", "p_drafted": .9}, "new_deal": .2}
    assert any("not present this partnership as new" in x for x in review.objections(v, check))
    v["check"], v["judge"] = check, {"verdict": "right"}
    review._hold_what_is_unconfirmed(v)
    assert v["verdict"] == "commentary" and "partnership as new" in v["check"]["held"]


def test_a_new_partnership_is_not_held():
    v = {**draft(), "kind": "partnership", "headline": "Acme partners with Okta"}
    check = {**checked(), "kind": {"choice": "partnership", "p_drafted": .9}, "new_deal": .38}
    v["check"], v["judge"] = check, {"verdict": "right"}
    review._hold_what_is_unconfirmed(v)
    assert v["verdict"] == "signal"


def test_the_partnership_question_is_asked_of_partnerships_only():
    assert "new_deal" in review._check_questions({"kind": "partnership", "headline": "A partners with B"})
    assert "new_deal" not in review._check_questions({"kind": "launch", "headline": "A launches B"})
