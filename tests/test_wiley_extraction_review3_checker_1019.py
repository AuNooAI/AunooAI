"""Review 3 checker round (19 Oct 2026), group B-extraction-records:
a grounded twin of a hand-noted row stays its own row, the precedence
stage never moves a row on a snippet, a topic lock goes to the newest
period's bundle, and an unexplained Firecrawl failure is retried once.

The real stage code runs over the in-memory facade of
test_wiley_record_integrity; Jev, the agents and the web are fakes."""
import asyncio
import copy
import logging

import pytest

import app.services.wiley_event_extraction as wee
import app.services.wiley_source_capture as wsc
from app.database_query_facade import DatabaseQueryFacade
from tests.test_wiley_event_review_1019 import _fake_brightdata
from tests.test_wiley_extraction_review3_1019 import _pilot
from tests.test_wiley_record_integrity import (  # noqa: F401  (the guards are autouse fixtures)
    ASSESSMENT, C, P, T, WIN, FakeFacade, ev, grounded, no_real_db, no_real_jev, use_db)


def run(coro):
    return asyncio.run(coro)


def _same(a, b):
    return 0.95


NOTE = "hand (tenth review, 17 Oct 2026): checked the date against the release"


def _legacy_and_twin(**legacy_kw):
    # A hand-noted legacy row with no passage (as the 35 on wiley_pilot) and
    # a passage-grounded re-extraction of the same report, linked to it.
    legacy = ev(1, "IBM", "unveiled", "Nighthawk processor", source_urls=["u1"], edited_by=NOTE, **legacy_kw)
    twin = ev(2, "IBM Research", "introduced", "the Nighthawk processor", source_urls=["u1"],
              retrieval={**grounded("IBM introduced the Nighthawk processor", "u1"),
                         "development": {"related_row": 1}})
    return legacy, twin


# ── A grounded twin of a hand-noted row is never merged away ──────────

def test_grounded_twin_rule_refuses_only_a_merge_that_leaves_the_event_uncitable():
    legacy, twin = _legacy_and_twin()
    assert wee.is_hand_set(legacy) and not wee.source_checked(legacy) and wee.source_checked(twin)
    assert "uncitable" in wee.grounded_twin_apart(legacy, twin)
    assert wee.grounded_twin_apart(twin, legacy)  # either order
    # An unchecked twin, or two unreviewed rows: the rule does not apply.
    plain = ev(3, "IBM", "introduced", "Nighthawk", source_urls=["u1"])
    assert wee.grounded_twin_apart(legacy, plain) is None
    assert wee.grounded_twin_apart(ev(4, "IBM", "unveiled", "Nighthawk", source_urls=["u1"]), twin) is None
    # An analyst's recorded text edit lets the merged passage count, so that
    # merge is allowed (source_checked's editor exception).
    edited = ev(5, "IBM", "unveiled", "Nighthawk processor", source_urls=["u1"], edited_by="hand: editor",
                hand_fields=["subject"])
    assert wee.is_hand_set(edited) and wee.grounded_twin_apart(edited, twin) is None


def test_reconcile_keeps_the_grounded_twin_as_its_own_citable_row(monkeypatch):
    legacy, twin = _legacy_and_twin()
    f = FakeFacade([legacy, twin])
    use_db(monkeypatch, f)
    calls = []

    async def agent(name, payload):
        calls.append(name)
        return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IBM", "action": "unveiled",
                             "subject": "Nighthawk processor", "event_state": "completed",
                             "event_date": "2026-10-01"}], "verdicts": [{"keep_id": 1, "ok": True}]}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent, same_event=_same))
    assert calls == [] and st["kept_apart_grounded_twin"] == 1 and st["grounded_twin_pairs"] == [[1, 2]]
    assert f.rows[2]["merged_into"] is None and wee.source_checked(f.rows[2])
    # The duplicate decider would merge a sure pair with the same figure,
    # state and date; here it keeps both, provisionally, and says why.
    out = run(wee.decide_duplicates_for_bundle(C, P, same_event=lambda a, b: 0.99))
    assert out["merged"] == 0 and out["kept_apart_unmerged"] == 1
    assert "uncitable" in out["kept_apart_pairs"][0]["why"] and f.rows[2]["merged_into"] is None
    (dec,) = f.payload["duplicate_review"].values()
    assert dec["decision"] == "distinct" and dec["provisional"] is True


def test_reconcile_still_merges_when_the_merge_makes_the_reviewed_row_citable(monkeypatch):
    legacy, twin = _legacy_and_twin()
    legacy = {**legacy, "edited_by": "hand: editor", "hand_fields": ["subject"]}
    f = FakeFacade([legacy, twin])
    use_db(monkeypatch, f)

    async def agent(name, payload):
        if name == "wiley_event_reconciler_agent":
            return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IBM", "action": "unveiled",
                                 "subject": "Nighthawk processor", "event_state": "completed",
                                 "event_date": "2026-10-01"}]}
        return {"verdicts": [{"keep_id": 1, "ok": True}]}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent, same_event=_same))
    assert "kept_apart_grounded_twin" not in st and st["merged"] == 1
    assert f.rows[2]["merged_into"] == 1 and wee.source_checked(f.rows[1])


# ── Precedence never moves a row on a search snippet ──────────────────

def test_precedence_with_apply_records_a_proposal_and_writes_nothing(monkeypatch):
    row = ev(1, "WashU Medicine", "won", "data-sharing prize award", source_urls=["u1"])
    f = FakeFacade([row], assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    bd, _calls = _fake_brightdata(monkeypatch, fail_after=5)

    async def web_search(q, max_results=8):
        return {"articles": [{"title": "WashU Medicine won the data-sharing prize award",
                              "url": "https://w.example/2026/09/14/",
                              "summary": "Sep 14, 2026 WashU Medicine won the data-sharing prize award"}]}
    bd.web_search = web_search
    import app.services.wiley_bundle_supervisor as sup

    async def judge(name, payload):
        return {"events": [{"id": 1, "earlier_report": True, "evidence_url": "https://w.example/2026/09/14/",
                            "evidence_date": "2026-09-14", "reason": "announced on 14 September"}]}
    monkeypatch.setattr(sup, "_call_agent", judge)
    before = copy.deepcopy(f.rows)
    out = run(wee.judge_event_precedence_for_bundle(C, P, topics=[T], apply=True))
    assert out["earlier"] == 1 and out["applied"] == 0 and f.rows == before
    (prop,) = out["proposed_rows"]
    assert prop["id"] == 1 and prop["occurrence_date"] and prop["kept"].startswith("row unchanged")
    assert out["writes"] == wee.PRECEDENCE_NO_WRITE and wee._stage_status(out) == "ok"
    # The record the editor shows carries the proposal.
    assert f.payload["precedence_review"]["proposed_rows"][0]["id"] == 1


# ── A topic lock goes to the newest period, not the last-edited bundle ─

def test_a_topic_lock_goes_to_the_newest_period_even_when_an_old_bundle_was_edited_last():
    written, sql = [], []

    class F(DatabaseQueryFacade):
        def __init__(self):
            self.logger = logging.getLogger("t")

        def _fetchone_with_rollback(self, stmt, params=None, **kw):
            return (T,)

        def _fetchall_with_rollback(self, stmt, params=None, **kw):
            sql.append(str(stmt))
            # Q3 comes first, as an edit-ordered query would put it.
            return [("quarterly", "Q3 2026", [{"topic": T}], False),
                    ("quarterly", "Q4 2026", [{"topic": T}], False),
                    ("all", "All topics · 2026-05-28", [T], False),
                    ("all", "All topics · 2026-10-15", [T], False)]

        def _record_lock_fingerprint(self, cadence, period_label, path, *, key=None):
            written.append((cadence, period_label))
    out = F()._record_topic_lock_fingerprint("a1", "scenario_assessments.x")
    assert sorted(out) == [("all", "All topics · 2026-10-15"), ("quarterly", "Q4 2026")]
    assert "ORDER BY created_at" in sql[0] and "updated_at" not in sql[0]


@pytest.mark.parametrize("label,key", [("Q4 2026", (2026, 12, 31)), ("Q3_2026__2cec74a7", (2026, 9, 31)),
                                       ("All topics · 2026-10-15", (2026, 10, 15)), ("2026-10", (2026, 10, 31)),
                                       ("2026-W42", (2026, 10, 18)), ("custom", None), (None, None)])
def test_period_label_key(label, key):
    assert DatabaseQueryFacade._period_label_key(label) == key


def test_the_lock_choice_on_the_pilot_copy():
    """Read-only SELECT on wiley_pilot: each cadence's newest period."""
    got = _pilot("SELECT cadence, period_label FROM forecast_bundle_synthesis ORDER BY created_at DESC")
    if not got:
        pytest.skip("wiley_pilot not reachable")
    best = {}
    for line in got.splitlines():
        cad, label = line.split("|", 1)
        k = DatabaseQueryFacade._period_label_key(label)
        assert k is not None, label  # every pilot label is readable
        if cad not in best or k > best[cad][0]:
            best[cad] = (k, label)
    assert best["quarterly"][1] == "Q4 2026" and best["all"][1] == "All topics · 2026-10-15"


# ── An unexplained Firecrawl failure is tried once more, then skipped ──

def test_an_unexplained_firecrawl_failure_is_retried_once_per_run(monkeypatch):
    from app.services import firecrawl_fetch
    monkeypatch.setattr(firecrawl_fetch, "available", lambda: True)
    monkeypatch.delattr(firecrawl_fetch, "fetch_raw_detailed", raising=False)
    tried = []

    async def none(url):
        tried.append(url)
        return None  # what fetch_raw returns for a 403 and a 429 alike
    monkeypatch.setattr(firecrawl_fetch, "fetch_raw", none)
    store = wsc.MemoryCaptureStore({"u": {"uri": "u", "title": "t", "summary": "s",
                                          "publication_date": "2026-10-02", "text": "Error scraping"}})
    b = wsc.CaptureBudget.of({"fetches": 10, "methods": ["firecrawl"]})
    for _ in range(4):
        got = run(wsc.capture_for(["u"], b, store=store))
    assert len(tried) == 2 and b.used == 2
    assert got["u"]["details"]["attempts"][-1]["skipped_failed"] is True
    rows = [r for r in store.rows if r["method"] == "firecrawl"]
    assert [r["details"].get("unexplained") for r in rows] == [True, True]
    # A timeout or a 5xx is still retried without that cap.
    assert wsc.is_retryable("timeout after 15s") and wsc.is_retryable("x", 503)
