from app.services.market_assessment import dedupe


def test_verified_copy_keeps_different_dates_for_the_citation_gate():
    source={"uri":"https://vendor.example/product/article","title":"Vendor announces integration",
            "voice":"owned","source_type":"vendor"}
    base={"headline":"Vendor announces integration","headline_source":"checked",
          "event_type":"product_expansion","seed":True,"evidence":[source],
          "vendors":[{"brand_id":42,"vendor":"Vendor"}]}
    old={**base,"key":"event:1","date":"2026-09-14","seed_rank":0}
    exact={**base,"key":"corpus:article","date":"2026-11-11","seed_rank":3}
    assert {card["date"] for card in dedupe([old,exact],identical_source_only=True)}=={
        "2026-09-14","2026-11-11"
    }
    assert len(dedupe([old,{**exact,"date":old["date"]}],identical_source_only=True))==1
