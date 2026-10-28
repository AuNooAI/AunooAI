"""Amazon product reviews for Brand Watcher (app/services/bw_amazon_reviews.py).

Bright Data and the database are never touched: the scrape is a fake and the
call-log, cap and snapshot helpers are replaced with recorders.
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import pytest

from app.services import bw_amazon_reviews as az
from app.services import bw_app_reviews as ar

T = {"store": "amazon", "app_id": "B00ODRSN0A", "country": "com", "product": "Evolve 65"}


def _rec(rid, rating, day, **kw):
    rec = {"review_id": rid, "rating": rating, "review_header": "Mic stopped working",
           "review_text": "After a firmware update the mic cuts out.", "author_name": "Jane Example",
           "author_id": "AXYZ", "review_posted_date": day, "is_verified": True,
           "helpful_count": 4, "variant_name": "Color: Black", "product_rating": 4.1,
           "product_rating_count": 5600, "product_name": "Jabra Evolve 65 MS"}
    rec.update(kw)
    return rec


def test_targets_validate_asin_and_domain():
    cfg = {"amazon_targets": [
        {"asin": "b00odrsn0a", "domain": "amazon.co.uk", "product": "Evolve 65"},
        {"asin": "SHORT", "domain": "com"},
        {"asin": "B00ODRSN0A", "domain": "example"},
    ]}
    out = az.targets_for(cfg)
    assert out == [{"store": "amazon", "app_id": "B00ODRSN0A", "country": "co.uk", "product": "Evolve 65"}]


def test_review_maps_without_reviewer_name():
    row = az.map_review(_rec("R1ABC", 2, "2026-10-20"), T)
    assert row["url"] == "https://www.amazon.com/gp/customer-reviews/R1ABC"
    assert row["title"] == "Amazon review Evolve 65 (2/5): Mic stopped working"
    assert row["sentiment"] == "Negative"
    assert row["published_at"] == "2026-10-20"
    assert row["social_meta"]["asin"] == "B00ODRSN0A"
    assert row["social_meta"]["verified"] is True
    assert "Jane" not in json.dumps(row) and "AXYZ" not in json.dumps(row)


def test_error_and_idless_records_dropped():
    assert az.map_review({"error": "blocked"}, T) is None
    assert az.map_review(_rec("", 3, "2026-10-20"), T) is None


def test_product_figures_from_first_record():
    f = az.product_figures([_rec("R1", 5, "2026-10-20")])
    assert f["rating"] == 4.1 and f["review_count"] == 5600


NOW = datetime(2026, 10, 27, 12, 0, tzinfo=timezone.utc)
CFG = {"amazon_targets": [{"asin": "B00ODRSN0A", "domain": "com", "product": "Evolve 65"},
                          {"asin": "B086KBXB3G", "domain": "co.uk", "product": "Evolve2 65"}]}


def _patch(monkeypatch, known=None, used=0):
    known = known or {}
    calls, snaps = [], []
    monkeypatch.setattr(az, "known_review_ids", lambda conn, t: list(known.get(t["app_id"], [])))
    monkeypatch.setattr(ar, "records_this_month", lambda conn: used)
    monkeypatch.setattr(ar, "_log_call", lambda conn, b, t, n, ok, e=None: calls.append((t["app_id"], n, ok)))
    monkeypatch.setattr(ar, "save_snapshot", lambda conn, b, t, f, day=None: snaps.append((t["app_id"], f)))
    return calls, snaps


def _run(cfg, pending, **fakes):
    return asyncio.run(az.fetch_amazon_reviews(None, {"id": 2}, cfg, pending, NOW, **fakes))


def test_trigger_sends_one_batch_with_baseline_and_exclusions(monkeypatch):
    sent = []

    async def trigger(payloads):
        sent.extend(payloads)
        return "sd_1"

    _patch(monkeypatch, known={"B086KBXB3G": ["R9"]})
    rows, outcome, pending = _run(CFG, None, trigger=trigger)
    assert rows == [] and outcome == "triggered"
    assert pending == {"snapshot": "sd_1", "triggered_at": NOW.isoformat(),
                       "asins": ["B00ODRSN0A", "B086KBXB3G"]}
    assert sent[0] == {"url": "https://www.amazon.com/dp/B00ODRSN0A",
                       "max_reviews": az.FIRST_CALL_REVIEWS, "variation_specific": False}
    assert sent[1]["max_reviews"] == az.LATER_CALL_REVIEWS
    assert sent[1]["reviews_to_not_include"] == ["R9"]


def test_running_batch_waits_then_lands_by_product(monkeypatch):
    calls, snaps = _patch(monkeypatch, known={"B086KBXB3G": ["R3"]})
    pend = {"snapshot": "sd_1", "triggered_at": NOW.isoformat(), "asins": ["B00ODRSN0A", "B086KBXB3G"]}

    async def running(s):
        return "running"
    assert _run(CFG, pend, status=running) == ([], "waiting", pend)

    async def ready(s):
        return "ready"

    async def download(s):
        return [_rec("R1", 5, "2026-10-20", input={"url": "https://www.amazon.com/dp/B00ODRSN0A"}),
                _rec("R2", 1, "2026-10-21", url="https://www.amazon.co.uk/dp/B086KBXB3G/ref=x"),
                _rec("R3", 2, "2026-10-21", asin="B086KBXB3G"),          # already held
                _rec("R4", 3, "2026-10-21", asin="B0NOTOURS1")]          # no target
    rows, outcome, pending = _run(CFG, pend, status=ready, download=download)
    assert outcome == "landed" and pending is None
    assert sorted(r["url"] for r in rows) == ["https://www.amazon.co.uk/gp/customer-reviews/R2",
                                              "https://www.amazon.com/gp/customer-reviews/R1"]
    assert sorted(calls) == [("B00ODRSN0A", 1, True), ("B086KBXB3G", 2, True)]
    assert {a for a, _ in snaps} == {"B00ODRSN0A", "B086KBXB3G"}


def test_failed_or_stale_batch_is_dropped(monkeypatch):
    calls, _ = _patch(monkeypatch)
    pend = {"snapshot": "sd_1", "triggered_at": NOW.isoformat(), "asins": ["B00ODRSN0A"]}

    async def failed(s):
        return "failed"
    assert _run(CFG, pend, status=failed) == ([], "failed", None)

    old = dict(pend, triggered_at=(NOW - az.PENDING_MAX - timedelta(minutes=1)).isoformat())

    async def running(s):
        return "running"
    assert _run(CFG, old, status=running) == ([], "failed", None)
    assert all(ok is False for _, _, ok in calls)


def test_cap_leaves_nothing_to_trigger(monkeypatch):
    async def trigger(payloads):
        raise AssertionError("must not trigger")

    calls, _ = _patch(monkeypatch, used=ar.monthly_record_cap())
    assert _run(CFG, None, trigger=trigger) == ([], "failed", None)
    assert calls == []


def test_trigger_error_is_logged(monkeypatch):
    async def trigger(payloads):
        raise RuntimeError("HTTP 500")

    calls, _ = _patch(monkeypatch)
    assert _run(CFG, None, trigger=trigger) == ([], "failed", None)
    assert calls == [("B00ODRSN0A", 0, False), ("B086KBXB3G", 0, False)]


class _Conn:
    def __init__(self):
        self.updates = []

    def execute(self, stmt, params=None):
        self.updates.append(params)


def test_only_recent_reviews_go_to_the_risk_screen(monkeypatch):
    import app.services.market_collect as mc
    monkeypatch.setattr(mc, "_translate_landed", lambda *a, **k: None, raising=False)
    today = datetime.now(timezone.utc).date()
    new = az.map_review(_rec("RNEW", 1, today.isoformat()), T)
    old = az.map_review(_rec("ROLD", 1, (today - timedelta(days=400)).isoformat()), T)
    conn = _Conn()
    recent = az.finish_landed(conn, [new["url"], old["url"]], [new, old])
    assert recent == [new["url"]]
    assert len(conn.updates) == 2


@pytest.mark.parametrize("raw,want", [
    ("2 July 2020", "2020-07-02"),
    ("July 2, 2020", "2020-07-02"),
    ("Reviewed in the United Kingdom on 19 September 2026", "2026-09-19"),
    ("2026-10-20", "2026-10-20"),
    ("2026-10-20T08:00:00Z", "2026-10-20"),
    ("", None),
    ("yesterday", None),
])
def test_amazon_dates_parse(raw, want):
    assert az._posted_day(raw) == want


def test_string_flags_from_scraper_become_booleans():
    row = az.map_review(_rec("R1", "5", "2 July 2020", is_verified="True", is_amazon_vine="False"), T)
    assert row["social_meta"]["verified"] is True and row["social_meta"]["vine"] is False
    assert row["social_meta"]["rating"] == 5 and row["published_at"] == "2020-07-02"
