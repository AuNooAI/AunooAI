from app.services.market_publication_review import possible_repeat


def test_product_recap_can_be_reviewed_after_the_first_week():
    first={"headline":"Wirespeed adds OpenAI, Anthropic, Gemini and Cursor Enterprise integrations",
           "date":"2026-11-04","date_established":True,"event_type":"product_launch",
           "vendors":[{"vendor":"Wirespeed","brand_id":49060}]}
    later={"headline":"Coalition adds AI security links to Wirespeed platform",
           "date":"2026-11-16","date_established":True,"event_type":"product_launch",
           "vendors":[{"vendor":"Wirespeed","brand_id":49060}]}
    assert possible_repeat(first,later)
    assert not possible_repeat(first,{**later,"vendors":[{"vendor":"Unrelated"}]})
    assert not possible_repeat(first,{**later,"date":"2026-11-22"})

def test_later_unversioned_feature_does_not_replace_the_versioned_release():
    original={"headline":"Palo Alto Networks announces Cortex XSIAM 4.0",
              "date":"2026-11-02","date_established":True,"event_type":"product_launch",
              "vendors":[{"vendor":"Palo Alto Networks","brand_id":66866}]}
    feature={**original,"headline":"Palo Alto Networks extends Cortex XSIAM with Agentic Endpoint Security, Prisma AIRS integration",
             "date":"2026-11-10","event_type":"product_expansion"}
    assert not possible_repeat(original,feature)

def test_same_company_funding_amount_queues_a_recap_for_review():
    first={"headline":"Mave exits stealth with $34M funding from Red Dot, Dell, Emerge, Lumir",
           "date":"2026-10-22","date_established":True,"event_type":"funding",
           "vendors":[{"vendor":"Mave","brand_id":138}]}
    later={**first,
           "headline":"Cyber startup Mave steps out of the shadows with $34 million fundraising",
           "date":"2026-10-25"}
    assert possible_repeat(first,later)
    assert not possible_repeat(first,{**later,"headline":later["headline"].replace("$34","$83")})
