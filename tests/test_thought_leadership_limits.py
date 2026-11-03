"""Thought leadership can be cut per market: a relevance floor and a cap per
vendor, both off unless the market sets them."""

from app.services.market_report_html import _limit_voices


def _row(vendor, score, published):
    return {"vendors": [{"brand_id": vendor}], "published": published,
            "review_check": {"relevance": {"score": score}}}


ROWS = [_row(1, 0.9, "2026-10-01"), _row(1, 0.7, "2026-10-03"), _row(1, 0.8, "2026-10-02"),
        _row(2, 0.6, "2026-10-04"), {"vendors": [{"brand_id": 3}], "published": "2026-10-05"}]


def test_off_by_default():
    assert _limit_voices(ROWS, None, None) == ROWS


def test_floor_keeps_unread_posts():
    kept = _limit_voices(ROWS, None, 0.65)
    assert ROWS[3] not in kept and ROWS[4] in kept and len(kept) == 4


def test_cap_keeps_most_relevant_in_page_order():
    kept = _limit_voices(ROWS, 2, None)
    assert kept == [ROWS[0], ROWS[2], ROWS[3], ROWS[4]]
