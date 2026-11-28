"""One headcount row per vendor on the hiring section (27 Nov 2026)."""
from app.services.market_assessment import one_headcount_per_vendor


def _head(brand, date, key, prev=12, latest=10):
    return {"key": key, "event_type": "headcount_change", "date": date,
            "vendors": [{"brand_id": brand, "vendor": f"v{brand}"}],
            "attributes": {"previous": prev, "latest": latest}}


def test_mover_and_stored_event_for_one_reading_become_one_row():
    stored = _head(7, "2026-11-24", "event:53867")
    mover = _head(7, "2026-11-24", "headcount:7")
    assert one_headcount_per_vendor([mover, stored]) == [stored]
    assert one_headcount_per_vendor([stored, mover]) == [stored]


def test_older_reading_for_the_same_vendor_is_dropped():
    old = _head(7, "2026-11-17", "event:21581", 14, 12)
    new = _head(7, "2026-11-24", "event:53867")
    assert one_headcount_per_vendor([old, new]) == [new]


def test_mover_stays_when_no_stored_event_exists():
    mover = _head(9, "2026-11-24", "headcount:9", 85, 98)
    other = _head(7, "2026-11-24", "event:53867")
    assert one_headcount_per_vendor([mover, other]) == [mover, other]


def test_other_developments_and_their_order_are_untouched():
    funding = {"key": "event:1", "event_type": "funding", "date": "2026-11-24",
               "vendors": [{"brand_id": 7, "vendor": "v7"}]}
    hiring = {"key": "hiring:7", "event_type": "significant_hiring",
              "vendors": [{"brand_id": 7, "vendor": "v7"}]}
    mover = _head(7, "2026-11-24", "headcount:7")
    stored = _head(7, "2026-11-24", "event:53867")
    assert one_headcount_per_vendor([funding, mover, hiring, stored]) == [funding, hiring, stored]
