"""Fixes from the 19 Oct 2026 review of the Wiley evidence records
(extraction, reconcile, links, window, precedence, captures).

The real stage code runs over the in-memory facade of
test_wiley_record_integrity (it subclasses the real facade, so the real
upsert orchestration runs) and the in-memory capture store. Jev and the
agents are fakes; no test reaches the network or the live database.
"""
import asyncio
import copy
import sys
import threading
import time
import types
from datetime import date
from types import SimpleNamespace

import pytest

import app.services.wiley_event_extraction as wee
import app.services.wiley_source_capture as wsc
from tests.test_wiley_record_integrity import (  # noqa: F401  (the guards are autouse fixtures)
    ASSESSMENT, C, NOW, P, T, WIN, FakeFacade, ev, grounded, new_event, no_real_db, no_real_jev, use_db)

PA = "Practical Advantage"


def run(coro):
    return asyncio.run(coro)


# ── Precedence: a finite budget, and a spent allowance is not a failure ──

class _BudgetSpent(RuntimeError):
    retryable = False


def _fake_brightdata(monkeypatch, fail_after):
    calls = []
    bd = types.ModuleType("app.services.brightdata_web")
    bd.configured = lambda: True

    class _Ctx:
        def __init__(self, calls=None):
            bd.run_calls = calls

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    bd.run_budget = _Ctx

    async def web_search(q, max_results=8):
        calls.append(q)
        if len(calls) > fail_after:
            raise _BudgetSpent("daily Bright Data web budget spent (ledger)")
        return {"articles": [{"title": "unrelated", "url": "https://x.example/a", "summary": "nothing"}]}
    bd.web_search = web_search
    monkeypatch.setitem(sys.modules, "app.services.brightdata_web", bd)
    import app.services as services_pkg
    monkeypatch.setattr(services_pkg, "brightdata_web", bd, raising=False)
    return bd, calls


def _real_brightdata(monkeypatch, allowance):
    """The real brightdata_web module; only the MCP call and the host ledger
    are replaced. ``allowance`` is how many calls the day still allows."""
    import json as _json
    from app.services import brightdata_web as bd
    calls = []
    monkeypatch.setattr(bd, "configured", lambda: True)

    def daily():
        if len(calls) >= allowance:
            return "daily Bright Data web budget spent (ledger)"
        return None
    monkeypatch.setattr(bd, "_daily_allowance", daily)

    async def session_call(name, args, timeout):
        calls.append(args.get("query"))
        return _json.dumps({"organic": [{"title": "unrelated", "link": "https://x.example/a",
                                         "description": "nothing"}]})
    monkeypatch.setattr(bd, "_session_call", session_call)
    return bd, calls


def test_precedence_has_a_finite_default_and_a_spent_allowance_is_not_a_failure(monkeypatch):
    rows = [ev(i, f"Actor{i}", "announced", f"programme number {i} expansion") for i in range(1, 5)]
    f = FakeFacade(rows, assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    monkeypatch.delenv("WILEY_PRECEDENCE_SEARCHES", raising=False)
    bd, calls = _real_brightdata(monkeypatch, allowance=1)
    import app.services.wiley_bundle_supervisor as sup

    async def judge(name, payload):
        return {"events": [{"id": e["id"], "earlier_report": False} for e in payload["events"]]}
    monkeypatch.setattr(sup, "_call_agent", judge)
    budgets = []
    real_run_budget = bd.run_budget

    def spy(calls=None):
        budgets.append(calls)
        return real_run_budget(calls)
    monkeypatch.setattr(bd, "run_budget", spy)
    out = run(wee.judge_event_precedence_for_bundle(C, P, topics=[T]))
    assert out["budget"] == wee.PRECEDENCE_SEARCHES == 60 and budgets == [60]
    # The real web_search returns an empty result naming the budget, it does
    # not raise. One search ran; the other three are "not checked: budget",
    # not searched-and-clean, and the stage is not failed.
    assert len(calls) == 1
    assert out["searched"] == 1 and out["no_results"] == 0 and out["search_failed"] == 0
    assert out["not_checked_budget"] == 3 and out["checked_of"] == "1 of 4"
    assert "budget spent" in out["budget_stop"]
    assert wee._stage_status(out) == "ok"
    # With the day allowance free, max_searches=2 searches two and leaves
    # two as not checked.
    _real_brightdata(monkeypatch, allowance=100)
    out = run(wee.judge_event_precedence_for_bundle(C, P, topics=[T], max_searches=2))
    assert out["searched"] == 2 and out["not_checked_budget"] == 2 and out["checked_of"] == "2 of 4"
    # Past the cap: counted as not checked, not searched.
    out = run(wee.judge_event_precedence_for_bundle(C, P, topics=[T], max_searches=1))
    assert out["candidates"] == 1 and out["not_checked_budget"] == 3 and out["checked_of"] == "1 of 4"


def test_precedence_counts_a_timed_out_search_as_failed_not_clean(monkeypatch):
    rows = [ev(1, "Actor1", "announced", "programme number one expansion")]
    f = FakeFacade(rows, assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    bd, calls = _real_brightdata(monkeypatch, allowance=100)

    async def slow(name, args, timeout):
        calls.append(args.get("query"))
        raise asyncio.TimeoutError()
    monkeypatch.setattr(bd, "_session_call", slow)
    import app.services.wiley_bundle_supervisor as sup

    async def judge(name, payload):
        return {"events": []}
    monkeypatch.setattr(sup, "_call_agent", judge)
    out = run(wee.judge_event_precedence_for_bundle(C, P, topics=[T]))
    # Both attempts timed out: the search never ran, so it is a failure.
    assert len(calls) == 2 and out["searched"] == 0 and out["search_failed"] == 1
    assert wee._stage_status(out) == "failed"


def test_precedence_never_touches_a_protected_row(monkeypatch):
    row = ev(1, "WashU Medicine", "won", "data-sharing prize award", source_urls=["u1"], date_basis="article",
             protected_fields={"date_basis": {"provenance": "legacy_unknown", "value": "article"}})
    f = FakeFacade([row], assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    bd, _calls = _fake_brightdata(monkeypatch, fail_after=5)

    async def web_search(q, max_results=8):
        return {"articles": [{"title": "WashU Medicine won the data-sharing prize award", "url": "https://w.example/2026/09/14/",
                              "summary": "Sep 14, 2026 WashU Medicine won the data-sharing prize award"}]}
    bd.web_search = web_search
    import app.services.wiley_bundle_supervisor as sup

    async def judge(name, payload):
        return {"events": [{"id": 1, "earlier_report": True, "evidence_url": "https://w.example/2026/09/14/",
                            "evidence_date": "2026-09-14", "reason": "announced on 14 September"}]}
    monkeypatch.setattr(sup, "_call_agent", judge)
    before = copy.deepcopy(f.rows)
    out = run(wee.judge_event_precedence_for_bundle(C, P, topics=[T], apply=True))
    assert out["earlier"] == 1 and out["kept_protected"] == 1 and out["applied"] == 0
    assert f.rows == before and out["protected_rows"][0]["kept"].startswith("row unchanged")


# ── Captures on by default, one fetch budget per run ─────────────────────

def test_capture_mode_follows_the_table_and_env_only_turns_it_off(monkeypatch):
    monkeypatch.delenv("WILEY_SOURCE_CAPTURES", raising=False)
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: True)
    assert wee._capture_mode() is True
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", "0")
    assert wee._capture_mode() is False
    monkeypatch.delenv("WILEY_SOURCE_CAPTURES")
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: False)
    assert wee._capture_mode() is False
    # The fake facade has no database: the real check says no, never raises.
    assert wsc.captures_table_exists(SimpleNamespace(facade=FakeFacade())) is False
    # The pipeline's stated default budget: free direct fetches only.
    monkeypatch.delenv("WILEY_CAPTURE_FETCHES", raising=False)
    b = wsc.CaptureBudget.of(wee._pipeline_capture_budget())
    assert b.fetches == 60 and b.methods == ("direct_fetch",) and b.deadline_s == 600 and b.deadline is None


def _thin_article(uri, topic):
    return {"uri": uri, "title": "IBM unveils Nighthawk quantum processor", "summary": "IBM shows a processor.",
            "content": "short", "publication_date": "2026-10-02", "news_source": "x", "topic": topic,
            "ingest_status": "approved", "text": "Error scraping article: blocked"}


def test_run_event_extraction_spends_one_fetch_budget_across_all_topics(monkeypatch):
    t2 = "Hype Correction Topic"
    arts = [_thin_article("a1", "Quantum Computing"), _thin_article("a2", "Quantum Computing"),
            _thin_article("b1", "Hype"), _thin_article("b2", "Hype")]
    f = FakeFacade(assessments={T: ASSESSMENT, t2: {**ASSESSMENT, "topic": t2}}, payload={"window": dict(WIN)},
                   articles=arts, topics=(T, t2))
    use_db(monkeypatch, f)
    import app.services.report_corpus as rc
    import app.services.wiley_bundle_supervisor as sup
    monkeypatch.setattr(rc, "_source_topics_for", lambda db, t: ["Quantum Computing"] if t == T else ["Hype"])
    store = wsc.MemoryCaptureStore({a["uri"]: dict(a) for a in arts})
    fetched = []

    async def direct(url, n):
        fetched.append(url)
        return {"error": "HTTP 403", "status": 403}
    real = wsc.capture_for

    async def capture_for(uris, budget=None, **k):
        return await real(uris, budget, store=store, meta=k.get("meta"), fetchers={"direct_fetch": direct})
    monkeypatch.setattr(wsc, "capture_for", capture_for)

    async def agent(name, payload):
        return {"events": []}
    monkeypatch.setattr(sup, "_call_agent", agent)
    out = run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T, t2], protocols={}, judges=False,
                                       use_captures=True, capture_budget={"fetches": 3, "methods": ["direct_fetch"]}))
    # Three fetches in all, not three per topic.
    assert len(fetched) == 3
    covs = [out["extraction"][t]["capture"] for t in (T, t2)]
    assert covs[-1]["fetch_budget"] == 3 and covs[-1]["fetch_budget_used"] == 3


def test_a_shared_capture_budget_reports_its_spend(monkeypatch):
    store = wsc.MemoryCaptureStore({"a": _thin_article("a", T)})

    async def direct(url, n):
        return {"error": "HTTP 403", "status": 403}
    real = wsc.capture_for

    async def capture_for(uris, budget=None, **k):
        return await real(uris, budget, store=store, meta=k.get("meta"), fetchers={"direct_fetch": direct})
    monkeypatch.setattr(wsc, "capture_for", capture_for)
    b = wsc.CaptureBudget.of({"fetches": 5, "methods": ["direct_fetch"]})

    async def call(batch):
        return {"events": []}
    res = run(wee.extract_events_for_articles(FakeFacade(), T, ASSESSMENT, [_thin_article("a", T)], cadence=C,
                                              period_label=P, not_before=date(2026, 9, 21), as_of=date(2026, 10, 17),
                                              call=call, use_captures=True, capture_budget=b))
    assert res["capture_budget_used"] == b.used == 1


# ── capture_for: a deadline, and no retry of a route that failed ────────

def test_capture_for_skips_a_route_that_failed_this_run_and_stops_at_its_deadline(monkeypatch):
    monkeypatch.delenv("WILEY_CAPTURE_RETRY_AFTER_S", raising=False)
    store = wsc.MemoryCaptureStore({"u": _thin_article("u", T)})
    tried = []

    async def direct(url, n):
        tried.append("direct")
        return {"error": "HTTP 403", "status": 403}

    async def fire(url, n):
        tried.append("firecrawl")
        return {"error": "blocked"}
    fetchers = {"direct_fetch": direct, "firecrawl": fire}
    b = wsc.CaptureBudget.of({"fetches": 10, "methods": ["direct_fetch", "firecrawl"]})
    run(wsc.capture_for(["u"], b, store=store, fetchers=fetchers))
    assert tried == ["direct", "firecrawl"] and b.used == 2
    # A second round in the same run: both routes already failed for "u".
    again = run(wsc.capture_for(["u"], b, store=store, fetchers=fetchers))
    assert tried == ["direct", "firecrawl"] and b.used == 2
    assert [a.get("skipped_failed") for a in again["u"]["details"]["attempts"][1:]] == [True, True]
    assert wsc.capture_summary(again)["fetch_attempts"] == 0
    # A new run (a fresh budget, so a new ``since``) within LASTING_FAILURE_DAYS
    # still skips a lasting failure (a 403 does not change by next week), so
    # the fetch budget goes to pages not yet tried (review 6, 19 Oct 2026).
    again2 = run(wsc.capture_for(["u"], {"fetches": 1, "methods": ["direct_fetch"]}, store=store, fetchers=fetchers))
    assert len(tried) == 2 and again2["u"]["details"]["attempts"][-1].get("skipped_failed") is True
    # Past that window the route is tried again.
    from datetime import datetime as _dt, timedelta as _td, timezone as _tz
    later = (_dt.now(_tz.utc) + _td(days=wsc.LASTING_FAILURE_DAYS + 1)).isoformat()
    run(wsc.capture_for(["u"], {"fetches": 1, "methods": ["direct_fetch"]}, store=store, fetchers=fetchers, now=later))
    assert tried[-1] == "direct" and len(tried) == 3
    # Past the deadline nothing is fetched, and the reason is recorded.
    late = wsc.CaptureBudget(fetches=5, methods=("direct_fetch",), deadline=time.monotonic() - 1)
    got = run(wsc.capture_for(["u"], late, store=wsc.MemoryCaptureStore({"u": _thin_article("u", T)}),
                              fetchers=fetchers))
    assert late.used == 0 and got["u"]["details"]["attempts"][-1]["deadline"] is True


# ── Passages: markdown links, the Jev check, citability ─────────────────

LINKED = ("Background first.\n\n[IBM](https://ibm.com/news) said on Tuesday that it had \\*unveiled\\* "
          "**Nighthawk**, a [120-qubit](https://ibm.com/q) quantum processor, at its developer conference.\n\n"
          + "More background on the industry. " * 60)


def test_a_quote_of_the_words_matches_a_page_with_link_markup():
    cap = {"uri": "u", "id": 7, "text": LINKED, "quality": "usable", "text_hash": wsc.text_hash(LINKED)}
    view = wsc.markdown_view(LINKED)[0]
    assert "IBM said on Tuesday that it had *unveiled* Nighthawk, a 120-qubit quantum processor" in view
    q = "IBM said on Tuesday that it had *unveiled* Nighthawk, a 120-qubit quantum processor"
    p = wsc.find_passage(cap, q)
    assert p["match"] == "markdown" and p["quote"].startswith("[IBM](https://ibm.com/news) said")
    assert p["quote"].endswith("[120-qubit](https://ibm.com/q) quantum processor")
    assert LINKED[p["start"]:p["end"]] == p["quote"] and wsc.passage_holds(cap, p)
    # The model may also drop the emphasis; a changed word still fails.
    assert wsc.find_passage(cap, "IBM said on Tuesday that it had unveiled Nighthawk, a 120-qubit quantum processor")
    assert wsc.find_passage(cap, "IBM said on Tuesday that it had launched Nighthawk, a 120-qubit quantum processor") is None
    # The extractor reads the view, and the read spans point into the page.
    excerpt, spans, sent, view_chars = wsc.capture_view_sections(LINKED, set(), 100000)
    assert excerpt == view and sent == view_chars and spans == [[0, len(LINKED)]]


def test_the_passage_check_holds_a_passage_that_does_not_state_the_event():
    ret = {"grounding": "passage", "passages": [{"uri": "u", "capture_id": 1, "quote": "the company said in a statement",
                                                 "start": 0, "end": 31}]}
    held_ret, held = wee.apply_passage_check(ret, {"relation": "says_nothing", "p": {}, "per_source": [False]})
    assert held and held_ret["grounding"] == "no_passage" and held_ret["passages"] == []
    assert held_ret["passages_unsupported"][0]["check"] == "says_nothing"
    assert "does not state the event" in held_ret["passage_hold"]["reason"]
    # No answer: kept, not held, not citable.
    un, held = wee.apply_passage_check(ret, None)
    assert not held and un["grounding"] == "summary_only" and un["passages"][0]["check"] == "unchecked"
    assert not wsc.is_citable(un)
    ok, held = wee.apply_passage_check(ret, {"relation": "supports", "p": {}, "per_source": [True]})
    assert not held and ok["grounding"] == "passage" and wsc.is_citable(ok)
    # A later checked copy of the same passage replaces the unchecked one.
    merged = wee.merge_retrieval(un, ok)
    assert merged["grounding"] == "passage" and merged["passages"][0]["check"] == "supports"
    # An unchecked passage never lifts a failed check.
    assert wee.merge_retrieval(held_ret, un)["grounding"] == "no_passage"


def test_extraction_runs_the_passage_check_and_holds_what_it_rejects(monkeypatch):
    store = wsc.MemoryCaptureStore({"good": {"uri": "good", "title": "IBM unveils Nighthawk quantum processor",
                                             "summary": "s", "text": LINKED}})
    caps = run(wsc.capture_for(["good"], 0, store=store))
    checked = []

    def check(row, sources):
        checked.append((row["action"], [s["text"] for s in sources]))
        return {"relation": "supports" if row["action"] == "unveiled" else "contradicts", "p": {},
                "per_source": [row["action"] == "unveiled"]}

    async def call(batch):
        q = "IBM said on Tuesday that it had *unveiled* Nighthawk"
        return {"events": [{"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "source_index": 0,
                            "event_date": "2026-10-01", "confidence": 0.9, "quote": q},
                           {"actor": "IBM", "action": "achieved", "subject": "quantum advantage", "source_index": 0,
                            "event_date": "2026-10-01", "confidence": 0.9, "quote": q}]}

    class Fac:
        rows = []

        def upsert_extracted_event_ex(self, row, same_event=None):
            self.rows.append(row)
            return {"id": len(self.rows), "fate": "inserted"}
    fac = Fac()
    art = {"uri": "good", "title": "IBM unveils Nighthawk quantum processor", "summary": "s",
           "publication_date": "2026-10-02"}
    res = run(wee.extract_events_for_articles(SimpleNamespace(facade=fac), T, {}, [art], cadence=C, period_label=P,
                                              not_before=date(2026, 9, 21), as_of=date(2026, 10, 17), call=call,
                                              captures=caps, passage_check=check))
    good, bad = fac.rows
    # Jev read each passage with its surrounding text.
    assert "developer conference" in checked[0][1][0]
    assert good["retrieval"]["grounding"] == "passage" and good["retrieval"]["passages"][0]["check"] == "supports"
    assert good["retrieval"]["passages"][0]["event_text_hash"] == good["text_hash"]
    assert wsc.is_citable(good["retrieval"], good["text_hash"])
    assert not wsc.is_citable(good["retrieval"], "another wording")
    assert bad["retrieval"]["grounding"] == "no_passage" and bad["requires_review"] is True
    assert res["passage_checks"] == {"supports": 1, "contradicts": 1}
    assert [h["action"] for h in res["passage_holds"]] == ["achieved"]


def test_citability_respects_the_source_check_and_manual_rows_are_the_analysts():
    ret = grounded()
    assert wsc.is_citable(ret)
    assert not wsc.is_citable({**ret, "source_check": {"verdict": "contradicts"}})
    assert wsc.grounding_of(None, "manual") == "analyst" and wsc.grounding_of(None) == "summary_only"
    assert wee.source_checked({"origin": "manual", "retrieval": None})
    assert not wee.source_checked({"retrieval": {"grounding": "summary_only"}})


def test_the_upsert_runs_off_the_event_loop():
    threads = []

    class Fac:
        def upsert_extracted_event_ex(self, row, same_event=None):
            threads.append(threading.current_thread())
            return {"id": 1, "fate": "inserted"}

    async def call(batch):
        return {"events": [{"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "source_index": 0,
                            "event_date": "2026-10-01", "confidence": 0.9}]}
    art = {"uri": "u", "title": "t", "summary": "s", "publication_date": "2026-10-02"}
    run(wee.extract_events_for_articles(SimpleNamespace(facade=Fac()), T, {}, [art], cadence=C, period_label=P,
                                        not_before=date(2026, 9, 21), as_of=date(2026, 10, 17), call=call,
                                        use_captures=False))
    assert threads and threads[0] is not threading.main_thread()


# ── The upsert: a different stage is its own row; a fold keeps the text ──

def test_a_different_stage_or_figure_is_inserted_and_linked_not_folded():
    agreed = ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", source_urls=["u1"],
                retrieval=grounded("IonQ agreed to acquire SkyWater for up to $2bn", "u1"))
    on_track = ev(2, "IBM", "is on track for", "logical-qubit target", magnitude_value=2026, magnitude_unit="year",
                  event_state="reported", source_urls=["u2"])
    f = FakeFacade([agreed, on_track])
    same = lambda a, b: 0.9  # noqa: E731  Jev calls each pair one development
    done = f.upsert_extracted_event_ex(new_event("IonQ", "completed the acquisition of", "SkyWater",
                                                 event_state="completed", source_urls=["u1"]), same_event=same)
    assert done["fate"] == "inserted_stage" and done["related_id"] == 1
    new_row = f.rows[done["id"]]
    assert new_row["event_state"] == "completed" and new_row["include_in_deck"] is True
    assert new_row["retrieval"]["development"] == {"related_row": 1, "why": "state completed vs agreed",
                                                   "related_fate": "live"}
    assert f.rows[1]["event_state"] == "agreed" and f.rows[1]["retrieval"] == agreed["retrieval"]
    delay = f.upsert_extracted_event_ex(new_event("IBM", "delayed", "logical-qubit target", magnitude_value=2028,
                                                  magnitude_unit="year", event_state="reported", source_urls=["u2"]),
                                        same_event=same)
    assert delay["fate"] == "inserted_stage" and f.rows[delay["id"]]["action"] == "delayed"


def test_a_fold_on_jevs_word_keeps_the_new_text_and_never_borrows_its_passage():
    row = ev(1, "IBM", "unveiled", "Nighthawk processor", source_urls=["u1"])
    f = FakeFacade([row])
    new = new_event("IBM Research", "introduced", "the Nighthawk chip", "2026-10-02", source_urls=["u1"],
                    retrieval=grounded("IBM introduced the Nighthawk chip at its conference", "u1"))
    res = f.upsert_extracted_event_ex(new, same_event=lambda a, b: 0.9)
    # Review 3: a passage-grounded report is not folded at all. It keeps its
    # own text and passage on its own row, linked to the match; the matched
    # row borrows nothing.
    assert res["fate"] == "inserted_grounded" and res["related_id"] == 1
    kept = f.rows[1]
    assert (kept["actor"], kept["action"], kept["subject"]) == ("IBM", "unveiled", "Nighthawk processor")
    assert not wsc.is_citable(kept["retrieval"]) and not (kept["retrieval"] or {}).get("passages")
    twin = f.rows[res["id"]]
    assert (twin["actor"], twin["action"], twin["subject"]) == ("IBM Research", "introduced", "the Nighthawk chip")
    assert twin["retrieval"]["passages"][0]["quote"].startswith("IBM introduced")
    # A report with no checked passage still folds on Jev's word: its text is
    # kept in the record and the row's own text and passages are untouched.
    unchecked = new_event("IBM Research", "introduced", "the Nighthawk chip", "2026-10-02", source_urls=["u1"],
                          retrieval={"grounding": "summary_only", "passages": []})
    f2 = FakeFacade([ev(1, "IBM", "unveiled", "Nighthawk processor", source_urls=["u1"])])
    res2 = f2.upsert_extracted_event_ex(unchecked, same_event=lambda a, b: 0.9)
    assert res2 == {"id": 1, "fate": "joined_live"} and f2.locked_reads == 1
    kept2 = f2.rows[1]
    assert (kept2["actor"], kept2["action"], kept2["subject"]) == ("IBM", "unveiled", "Nighthawk processor")
    (ab,) = kept2["retrieval"]["absorbed"]
    assert (ab["actor"], ab["action"], ab["subject"], ab["fate"]) == ("IBM Research", "introduced",
                                                                     "the Nighthawk chip", "joined_live")
    assert "passages" not in kept2["retrieval"] and not wsc.is_citable(kept2["retrieval"])


# ── Reconcile: lifecycle stages, passages, source-check holds ───────────

def test_reconcile_keeps_lifecycle_stages_apart_and_asks_jev_about_the_stage(monkeypatch):
    asked = []
    monkeypatch.setattr(wee, "_jev_cached", lambda uc, state, q: asked.append(q) or None)
    wee.same_event_probability(ev(1, "A", "b", "c"), ev(2, "A", "b", "c"))
    text = asked[0]["same_event"]["instructions"]
    assert "same stage" in text and "different claimed status" not in text
    rows = [ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", source_urls=["a"]),
            ev(2, "IonQ", "completed acquisition of", "SkyWater", "2026-10-03", event_state="completed",
               source_urls=["b"])]
    f = FakeFacade(rows)
    calls = []

    async def agent(name, payload):
        calls.append(name)
        return {}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                            same_event=lambda a, b: 0.95))
    assert calls == [] and st["kept_apart_by_stage"] == 1 and st["multi"] == 0
    assert not f.rows[2]["merged_into"]


def test_reconcile_holds_the_record_to_its_passages():
    a = ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", magnitude_value=2e9,
           magnitude_unit="USD, up to", source_urls=["a"],
           retrieval=grounded("IonQ agreed to acquire SkyWater for up to $2bn", "a"))
    b = ev(2, "IonQ Inc", "agreed to buy", "SkyWater", event_state="agreed", magnitude_value=3e9,
           magnitude_unit="USD", source_urls=["b"], retrieval={"grounding": "summary_only", "passages": []})
    f = FakeFacade([a, b])
    calls = []

    async def agent(name, payload):
        calls.append((name, payload))
        if name == "wiley_event_reconciler_agent":
            return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IonQ", "action": "agreed to acquire",
                                 "subject": "SkyWater", "event_state": "agreed", "magnitude_value": 3e9,
                                 "magnitude_unit": "USD", "event_date": "2026-10-01"}]}
        return {"verdicts": [{"keep_id": 1, "ok": True}]}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                            same_event=lambda x, y: 0.9))
    group = calls[0][1]["groups"][0]
    assert group[0]["passages"] == ["IonQ agreed to acquire SkyWater for up to $2bn"]
    assert [r["grounding"] for r in group] == ["passage", "summary_only"]
    # The summary-only row's $3bn is carried by no checked passage: rejected
    # before the judge, and nothing is merged.
    assert st["rejected"] == 1 and st["records"] == 0 and not f.rows[2]["merged_into"]
    assert wee._record_ok({"actor": "IonQ", "action": "x", "event_state": "agreed", "magnitude_value": 2e9},
                          [a, b]) is None


def test_reconcile_restamps_passages_after_an_accepted_rewrite():
    a = ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", source_urls=["a"],
           retrieval=grounded("IonQ agreed to acquire SkyWater", "a"))
    b = ev(2, "IonQ Inc", "agreed to buy", "SkyWater", event_state="agreed", source_urls=["b"])
    f = FakeFacade([a, b])

    async def agent(name, payload):
        if name == "wiley_event_reconciler_agent":
            return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IonQ", "action": "agreed to acquire",
                                 "subject": "SkyWater Technology", "event_state": "agreed",
                                 "event_date": "2026-10-01"}]}
        return {"verdicts": [{"keep_id": 1, "ok": True}]}
    claims = []

    def check(row, sources):
        # Jev reads the passage against the record's NEW wording.
        claims.append(wee._event_claim(row))
        return {"relation": "supports", "per_source": [True] * len(sources)}
    st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                            same_event=lambda x, y: 0.9, passage_check=check))
    kept = f.rows[1]
    assert st["records"] == 1 and kept["subject"] == "SkyWater Technology"
    # Review 3: the claim carries the stage and the stated date too.
    # A stated date goes to the passage as a plain date; an inferred one never does.
    assert claims == ["IonQ agreed to acquire SkyWater Technology; stage: agreed; on 2026-10-01"]
    p = kept["retrieval"]["passages"][0]
    assert p["event_text_hash"] == kept["text_hash"] and p["check"] == "supports"
    assert kept["retrieval"]["text_rewritten"]["to"] == kept["text_hash"]
    assert kept["retrieval"]["text_rewritten"]["passage_check"] == "supports"
    assert wsc.is_citable(kept["retrieval"], kept["text_hash"])


def test_a_source_check_hold_survives_a_merge_in_reconcile_and_in_a_duplicate_decision(monkeypatch):
    held_ret = {"source_check": {"verdict": "contradicts", "reason": "source contradicts"}}
    for path in ("reconcile", "decision"):
        a = ev(1, "IonQ", "agreed to acquire", "SkyWater", event_state="agreed", source_urls=["a"],
               retrieval=grounded("IonQ agreed to acquire SkyWater", "a"))
        b = ev(2, "IonQ Inc", "agreed to buy", "SkyWater", event_state="agreed", source_urls=["b"],
               requires_review=True, retrieval=held_ret)
        f = FakeFacade([a, b])
        use_db(monkeypatch, f)
        if path == "reconcile":
            async def agent(name, payload):
                if name == "wiley_event_reconciler_agent":
                    return {"records": [{"keep_id": 1, "merge_ids": [2], "actor": "IonQ",
                                         "action": "agreed to acquire", "subject": "SkyWater",
                                         "event_state": "agreed", "event_date": "2026-10-01"}]}
                return {"verdicts": [{"keep_id": 1, "ok": True}]}
            # The merged wording must be stated by a passage before anything is written.
            def supports(row, sources):
                return {"relation": "supports", "per_source": [True] * len(sources)}
            st = run(wee.reconcile_events_for_topic(f, T, cadence=C, period_label=P, call_agent=agent,
                                                    same_event=lambda x, y: 0.9, passage_check=supports))
            assert st["source_check_holds_kept"] == 1
        else:
            wee.record_duplicate_decision(C, P, 1, 2, "same", "one deal", "hand: analyst")
        kept = f.rows[1]
        assert f.rows[2]["merged_into"] == 1, path
        # The contradicting article lends no URL and no passage; its check is kept.
        assert kept["source_urls"] == ["a"], path
        (sc,) = kept["retrieval"]["source_checks_merged"]
        assert sc["row_id"] == 2 and sc["urls"] == ["b"] and sc["source_check"]["verdict"] == "contradicts"


# ── Links: passages, the screen record, missed counters, historical rows ──

def test_link_judge_reads_passages_and_records_every_screened_pair(monkeypatch):
    row = ev(1, "IBM", "demonstrated", "logical qubits", source_urls=["u"],
             retrieval=grounded("IBM reported a processor milestone, not logical qubits", "u"))
    hist = ev(2, "NIST", "cancelled", "a grant programme", "2026-06-01", include_in_deck=False,
              event_state="historical", source_urls=["h"], retrieval=grounded("NIST cancelled it in June", "h"))
    excluded = ev(3, "D-Wave", "claimed", "supremacy", include_in_deck=False, source_urls=["x"])
    f = FakeFacade([row, hist, excluded], assessments={T: ASSESSMENT})
    states = []

    def jev_cached(use_case, state, questions):
        states.append(state)
        return {"answers": {"supports": {"probabilities": {"yes": 0.1}},
                            "challenges": {"probabilities": {"yes": 0.45 if state["scenario"]["name"] == PA else 0.05}}}}
    monkeypatch.setattr(wee, "_jev_cached", jev_cached)
    sent = []

    async def judge(name, payload):
        sent.extend(payload["links"])
        return {"links": [{**{k: x[k] for k in ("event_id", "scenario", "direction")}, "keep": False,
                           "actual_direction": "neither", "rationale": "the passage reports a milestone"}
                          for x in payload["links"]]}
    st = run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=judge, protocols={}))
    # Jev's screen read the passage too.
    assert any(s["event"].get("passages") == ["IBM reported a processor milestone, not logical qubits"] for s in states)
    # The historical row is judged as context; the analyst-excluded row is not.
    assert {s["event_id"] for s in sent} == {1, 2} and st["events"] == 2
    # A challenge Jev put between 0.3 and 0.6 went to the judge as a missed-counter check.
    assert st["missed_counter_checks"] == 2 and all(s["direction"] == "counters" for s in sent)
    assert all("missed challenge" in s["source"] for s in sent)
    (one,) = [s for s in sent if s["event_id"] == 1]
    assert one["event"]["passages"] and one["event"]["grounding"] == "passage"
    # Every screened pair is on the row, with the bar it was measured against.
    ls = f.rows[1]["retrieval"]["link_screen"]
    assert ls["threshold"] == 0.6 and ls["scenarios"][PA] == {"confirms": 0.1, "counters": 0.45}
    assert {x["rejected_reason"] for x in f.rows[1]["scenario_relevance"]} == {"the passage reports a milestone"}
    # A second run asks the judge nothing new.
    sent.clear()
    st2 = run(wee.judge_event_links_for_topic(f, T, cadence=C, period_label=P, call_agent=judge, protocols={}))
    assert sent == [] and st2["rows_written"] == 0


# ── Window judge: rules from passages, applies only a readable date ─────

def test_window_judge_rules_from_the_passage_and_applies_only_a_date_it_can_read(monkeypatch):
    stated = ev(1, "Acme", "reported", "Q2 revenue of $5m", source_urls=["u1"],
                retrieval=grounded("Acme reported Q2 revenue of $5m in July 2026, the filing shows.", "u1"))
    summary_only = ev(2, "NSF", "cancelled", "contracts", source_urls=["u2"])
    vague = ev(3, "Lab", "closed", "a facility", source_urls=["u3"],
               retrieval=grounded("The lab closed the facility, staff said.", "u3"))
    f = FakeFacade([stated, summary_only, vague], assessments={T: ASSESSMENT}, payload={"window": dict(WIN)})
    use_db(monkeypatch, f)
    monkeypatch.setattr(wee, "_article_for_url", lambda db, url: {"title": "t", "published": "2026-10-01",
                                                                  "summary": "earlier cuts"})
    import app.services.wiley_bundle_supervisor as sup
    payloads = []

    async def judge(name, payload):
        payloads.append(payload)
        return {"events": [{"id": e["id"], "membership": "historical", "occurrence_date": "2026-07",
                            "reason": "earlier"} for e in payload["events"]]}
    monkeypatch.setattr(sup, "_call_agent", judge)
    out = run(wee.judge_event_window_for_bundle(C, P, topics=[T]))
    by = {e["id"]: e for e in payloads[0]["events"]}
    assert by[1]["passages"] and "article" not in by[1] and by[2]["article"]["summary"] == "earlier cuts"
    # "reported" no longer flips a historical ruling back into the window.
    assert f.rows[1]["event_state"] == "historical" and f.rows[1]["event_date"] == "2026-07-01"
    assert out["applied"] == 1 and out["proposed_only"] == 2
    why = {r["id"]: r["not_applied"] for r in out["proposed_rows"]}
    assert why == {2: "ruled from the article summary, not a checked passage",
                   3: "the occurrence date cannot be read in the event's passage"}
    assert f.rows[2]["include_in_deck"] and f.rows[3]["include_in_deck"]
    assert not hasattr(wee, "_STATEMENT_ACT")


# ── What's Changed: the report's own window ─────────────────────────────

def test_coverage_shifts_compare_the_frozen_window_with_the_one_before():
    seen = []

    class Fac:
        def count_relevant_articles_for_topic_window(self, topic, *, start, end):
            seen.append((start, end))
            return 20 if start == "2026-09-21" else 10
    lines = wee._compute_coverage_shifts(SimpleNamespace(facade=Fac()), [T], window=("2026-09-21", "2026-10-17"))
    # 21 Sep to 17 Oct is 27 days; the window before it is the 27 days to 20 Sep.
    assert seen == [("2026-09-21", "2026-10-18"), ("2026-08-25", "2026-09-21")]
    assert lines == [f"{T}: press coverage more than doubled (20 vs 10 on-topic articles)"]


def test_the_sync_lists_unchecked_rows_apart(monkeypatch):
    rows = [ev(1, "Elsevier", "launched", "an AI screen", retrieval=grounded()),
            ev(2, "Wiley", "retracted", "papers", "2026-10-03")]
    f = FakeFacade(rows, payload={"whats_changed": {"emerging": ["kept"], "coverage_shifts": ["kept"]},
                                  "window": dict(WIN)})
    wee._sync_events_into_payload(f, C, P)
    wc = f.payload["whats_changed"]
    assert wc["event_ids"] == [1] and wc["events_total"] == 1
    assert wc["unchecked_total"] == 1 and wc["unchecked_event_ids"] == [2]
    # The deck gets the labelled text too, so it can list them as reports.
    assert wc["unchecked_events"] == ["Wiley retracted papers — 2026-10-03 (reported, source text not checked)"]
    assert wc["events"][0].startswith("Elsevier launched an AI screen")


def test_a_passage_checked_against_other_wording_does_not_count():
    row = ev(1, "IBM", "unveiled", "Nighthawk processor", retrieval=grounded())
    stamp = wee.event_text_hash(row)
    row["retrieval"]["passages"][0]["event_text_hash"] = stamp
    link = [{"scenario": PA, "direction": "confirms", "relevance": "high"}]
    row["scenario_relevance"] = link
    assert wee.source_checked(row) and wee.passage_quotes(row)
    assert wee.events_for_scenario([row], PA)[0] == [row]
    # A reconcile or hand edit changed the wording after the check: the
    # passage was cut for other text, so the row is a report again and its
    # quote is not sent to the link judge.
    edited = {**copy.deepcopy(row), "action": "demonstrated", "subject": "logical qubits"}
    assert not wee.source_checked(edited) and wee.passage_quotes(edited) == []
    assert wee.events_for_scenario([edited], PA)[0] == []
    assert wee.unchecked_events_for_scenario([edited], PA)[0] == [edited]
    # A row the source check found contradicted is not citable either.
    bad = copy.deepcopy(row)
    bad["retrieval"]["source_check"] = {"verdict": "contradicts"}
    assert not wee.source_checked(bad)
    # An analyst's own row stays citable with no passage.
    assert wee.source_checked(ev(2, "Teva", "partnered", "biosimilars", origin="manual"))


# ── Housekeeping ────────────────────────────────────────────────────────

def test_dead_code_is_gone():
    for name in ("_collapse_near_dupes", "_scenario_names", "_LINK_MAX_UNRELATED", "_jev_same_event"):
        assert not hasattr(wee, name), name


def test_legacy_protection_covers_only_values_someone_set():
    assert wee.legacy_protection({"requires_review": False, "date_basis": None}) == {}
    pf = wee.legacy_protection({"requires_review": True, "date_basis": "stated"})
    assert pf["requires_review"]["value"] is True and pf["date_basis"]["value"] == "stated"
    assert set(wee.legacy_protection({"requires_review": False, "date_basis": "article"})) == {"date_basis"}


def test_the_judges_run_on_bedrock_models_and_the_prompts_carry_the_rules():
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[1] / "data" / "auspex" / "agents"
    link = (root / "wiley_link_judge_agent.md").read_text()
    judge = (root / "wiley_event_judge_agent.md").read_text()
    writer = (root / "wiley_event_reconciler_agent.md").read_text()
    assert "model: claude-opus-5" in link and "model: claude-opus-5" in judge
    assert "model: claude-sonnet-5-5" in writer
    for text in (link, judge, writer):
        assert "gpt-" not in text and "openai-" not in text.lower()
    # Mixed evidence keeps both directions; a single instance is not dropped for being one.
    assert "keep both and" in link and "keep the one that holds" not in link
    assert "ledger has only one instance" not in link and "unverified (summary only)" in link
    assert "two lifecycle stages" in judge and "two events, never one record" in judge
