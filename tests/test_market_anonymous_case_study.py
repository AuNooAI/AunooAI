from app.services.market_assessment import _owned_customer_can_seed


def test_anonymous_published_case_study_requires_checked_review():
    article={"review_headline":"Customer uses the vendor product in production",
             "review_customer":{"stage":"case_study","name":None},
             "review_check":{"judge":{"verdict":"right"}, "headline":{"verdict":"supports","p_supports":.98}}}
    assert _owned_customer_can_seed(article)
    assert not _owned_customer_can_seed({**article,"review_check":{}})
    assert not _owned_customer_can_seed({**article,"review_customer":{"stage":"in_use","name":None}})
    assert _owned_customer_can_seed({"review_customer":{"stage":"in_use","name":"Example SA"}})

