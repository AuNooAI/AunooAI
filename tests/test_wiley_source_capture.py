"""M2 Part A: source captures and passage-grounded extraction.

Pure tests: an in-memory capture store, fake fetchers, a fake extractor and
a fake facade. No network, no database, no model calls."""
import asyncio
import importlib.util
import pathlib
from datetime import date
from types import SimpleNamespace

import pytest

import app.services.wiley_source_capture as wsc
import app.services.wiley_event_extraction as wee

ROOT = pathlib.Path(__file__).resolve().parents[1]
T, C, P = "Quantum Advantage", "quarterly", "Q4 2026"
WIN = dict(not_before=date(2026, 9, 21), as_of=date(2026, 10, 17))

TITLE = "IBM unveils Nighthawk quantum processor"
BODY = ("IBM said on Tuesday that it had unveiled Nighthawk, a 120-qubit quantum processor, at its "
        "developer conference in New York.\n\nThe company did not claim quantum advantage for the chip. "
        "Researchers said logical qubits remain years away.\n\n") + ("Background paragraph about the "
                                                                     "industry and its many players. " * 30)


def run(coro):
    return asyncio.run(coro)


@pytest.fixture(autouse=True)
def no_real_jev(monkeypatch):
    """No test reaches the real Jev client (it is configured once the app's
    settings load). The passage check is a word check instead: a passage
    supports the event when it names the actor and the action's stem."""
    from app.services import typesafe_client

    def boom(*a, **k):
        raise AssertionError("real Jev call in a test")
    monkeypatch.setattr(typesafe_client, "system_one", boom)
    monkeypatch.setattr(typesafe_client, "is_configured", lambda: False)

    def word_check(row, sources):
        text = " ".join(s["text"] for s in sources).lower()
        per = [str(row.get("actor") or "").lower() in s["text"].lower()
               and str(row.get("action") or "")[:5].lower() in s["text"].lower() for s in sources]
        return {"relation": "supports" if any(per) else "says_nothing", "p": {}, "per_source": per,
                "_text": text}
    monkeypatch.setattr(wee, "passage_check_probability", word_check)


def article(uri, text=BODY, title=TITLE, summary="IBM shows a new processor.", date_="2026-10-02"):
    return {"uri": uri, "title": title, "summary": summary, "publication_date": date_, "text": text}


# ── Classification ─────────────────────────────────────────────────────

def test_classify_flags_each_bad_kind_of_stored_text():
    assert wsc.classify(None)["quality"] == "missing"
    assert wsc.classify("Error scraping article: Failed to scrape https://x")["quality"] == "scrape_error"
    assert wsc.classify("IBM unveils Nighthawk quantum processor. Short.", title=TITLE)["quality"] == "short"
    other = "A long article about bread baking and sourdough. " * 60
    got = wsc.classify(other, title=TITLE)
    assert got["quality"] == "title_mismatch" and got["details"]["title_words_matched"] < 3
    assert wsc.classify(BODY, title=TITLE)["quality"] == "usable"
    capped = (BODY * 400)[:wsc.TRUNCATION_CHARS + 10]
    got = wsc.classify(capped, title=TITLE)
    assert got["quality"] == "possibly_truncated" and got["truncated"] is True
    # A summary stored as text is not captured text.
    s = "IBM unveils Nighthawk quantum processor. " * 50
    assert wsc.classify(s, title=TITLE, summary=s)["quality"] == "missing"


# ── capture_for ────────────────────────────────────────────────────────

def test_stored_usable_text_needs_no_fetch_and_an_unchanged_capture_is_reused():
    store = wsc.MemoryCaptureStore({"u1": article("u1")})
    called = []

    async def never(url, n):
        called.append(url)
        return {"text": "x"}
    caps = run(wsc.capture_for(["u1"], 5, store=store, fetchers={m: never for m in wsc.FETCH_METHODS}))
    c = caps["u1"]
    assert c["quality"] == "usable" and c["method"] == "stored_raw" and c["text"] == BODY
    assert c["text_hash"] == wsc.text_hash(BODY) and c["publication_date"] == "2026-10-02"
    assert called == [] and len(store.rows) == 1
    again = run(wsc.capture_for(["u1"], 5, store=store))
    assert again["u1"]["id"] == c["id"] and len(store.rows) == 1
    # Changed stored text: a new row, never an edit of the old one.
    store.articles["u1"]["text"] = BODY + "\n\nCorrection appended."
    third = run(wsc.capture_for(["u1"], 0, store=store))
    assert third["u1"]["id"] != c["id"] and len(store.rows) == 2 and store.rows[0]["text"] == BODY


def test_a_scraper_error_is_fetched_and_every_attempt_is_recorded():
    store = wsc.MemoryCaptureStore({"u1": article("u1", text="Error scraping article: Failed to scrape")})

    async def direct(url, n):
        return {"error": "HTTP 403", "status": 403}

    async def firecrawl(url, n):
        return {"text": BODY, "status": 200}
    caps = run(wsc.capture_for(["u1"], 3, store=store,
                               fetchers={"direct_fetch": direct, "firecrawl": firecrawl}))
    c = caps["u1"]
    assert c["method"] == "firecrawl" and c["quality"] == "usable" and c["text"] == BODY
    tried = [(a["method"], a["quality"]) for a in c["details"]["attempts"]]
    assert tried == [("stored_raw", "scrape_error"), ("direct_fetch", "missing"), ("firecrawl", "usable")]
    assert [(r["method"], r["quality"], r["error"]) for r in store.rows] == [
        ("stored_raw", "scrape_error", "Error scraping article: Failed to scrape"),
        ("direct_fetch", "missing", "HTTP 403"), ("firecrawl", "usable", None)]
    # Error text is never kept as a capture body.
    assert store.rows[0]["text"] is None
    s = wsc.capture_summary(caps, 3)
    assert s["usable"] == 1 and s["fetch_attempts"] == 2 and s["fetch_failures"] == 1


def test_budget_exhaustion_is_recorded_and_stops_fetching():
    store = wsc.MemoryCaptureStore({"a": article("a", text="tiny"), "b": article("b", text="tiny")})
    calls = []

    async def fail(url, n):
        calls.append(url)
        raise RuntimeError("connection reset")
    caps = run(wsc.capture_for(["a", "b"], {"fetches": 1, "methods": ["direct_fetch", "brightdata_fetch"]},
                               store=store, fetchers={"direct_fetch": fail, "brightdata_fetch": fail}))
    assert calls == ["a"]
    a_att = caps["a"]["details"]["attempts"]
    assert a_att[1]["error"].startswith("RuntimeError: connection reset")
    assert a_att[2] == {"method": "brightdata_fetch", "error": "fetch budget spent", "budget_spent": True}
    assert caps["b"]["details"]["attempts"][-1]["budget_spent"] and caps["b"]["quality"] == "short"


def test_a_fetch_that_hangs_times_out_and_is_recorded():
    store = wsc.MemoryCaptureStore({"a": article("a", text=None)})

    async def hang(url, n):
        await asyncio.sleep(5)
    caps = run(wsc.capture_for(["a"], {"fetches": 1, "methods": ["direct_fetch"], "timeout": 0.05},
                               store=store, fetchers={"direct_fetch": hang}))
    assert caps["a"]["quality"] == "missing" and "timeout" in store.rows[-1]["error"]


def test_an_earlier_usable_fetch_is_reused_without_fetching_again():
    store = wsc.MemoryCaptureStore({"a": article("a", text="tiny")})

    async def ok(url, n):
        return {"text": BODY}
    first = run(wsc.capture_for(["a"], 1, store=store, fetchers={"direct_fetch": ok}))
    n = len(store.rows)

    async def boom(url, n):
        raise AssertionError("fetched again")
    second = run(wsc.capture_for(["a"], 1, store=store, fetchers={m: boom for m in wsc.FETCH_METHODS}))
    assert second["a"]["id"] == first["a"]["id"] and len(store.rows) == n
    assert second["a"]["details"]["attempts"][-1]["reused"] is True


def test_a_hint_never_supplies_text_and_a_summary_is_never_captured():
    store = wsc.MemoryCaptureStore()
    caps = run(wsc.capture_for(["https://outside/1"], 0, store=store,
                               meta={"https://outside/1": {"title": TITLE, "summary": BODY, "text": BODY}}))
    c = caps["https://outside/1"]
    assert c["quality"] == "missing" and c["text"] is None and not wsc.is_usable(c)


def test_brightdata_text_at_the_fetch_cap_is_marked_possibly_truncated():
    store = wsc.MemoryCaptureStore({"a": article("a", text=None)})

    async def bd(url, n):
        return {"text": (BODY * 50)[:n], "cap": n}
    caps = run(wsc.capture_for(["a"], {"fetches": 1, "methods": ["brightdata_fetch"], "max_chars": 4000},
                               store=store, fetchers={"brightdata_fetch": bd}))
    assert caps["a"]["quality"] == "possibly_truncated" and caps["a"]["truncated"] is True


# ── Exact-text passages ────────────────────────────────────────────────

def _cap():
    store = wsc.MemoryCaptureStore({"u1": article("u1")})
    return run(wsc.capture_for(["u1"], 0, store=store))["u1"]


def test_a_quote_counts_only_when_it_is_in_the_capture():
    cap = _cap()
    q = "it had unveiled Nighthawk, a 120-qubit quantum processor"
    p = wsc.find_passage(cap, q)
    assert p["quote"] == q and cap["text"][p["start"]:p["end"]] == q and p["capture_id"] == cap["id"]
    assert p["match"] == "exact" and wsc.passage_holds(cap, p)
    # A paraphrase, an invented claim and a too-short quote are rejected.
    assert wsc.find_passage(cap, "IBM unveiled a 120-qubit chip called Nighthawk") is None
    assert wsc.find_passage(cap, "IBM's processor shows quantum advantage has arrived") is None
    assert wsc.find_passage(cap, "IBM said") is None
    # A line break where the model wrote a space: the stored quote is the
    # capture's own slice, so it is still exact text.
    p2 = wsc.find_passage(cap, "conference in New York. The company did not claim quantum advantage")
    assert p2["match"] == "whitespace" and "\n\n" in p2["quote"] and cap["text"][p2["start"]:p2["end"]] == p2["quote"]
    # Tampered passage fails the replay check.
    assert not wsc.passage_holds(cap, {**p, "quote": p["quote"] + "!"})


def test_a_capture_that_is_not_usable_grounds_nothing():
    bad = {"id": 9, "uri": "u", "quality": "short", "text": BODY}
    assert wsc.find_passage(bad, "it had unveiled Nighthawk, a 120-qubit quantum processor") is None


def test_sections_stay_in_budget_and_reach_a_late_claim_paragraph():
    filler = "\n\n".join(f"Paragraph {i} about markets and general news coverage." for i in range(400))
    late = "Logical qubits were demonstrated below threshold by the team."
    text = filler + "\n\n" + late + "\n\n" + filler
    excerpt, spans = wsc.capture_sections(text, {"logical", "qubits", "threshold"}, 3000)
    assert sum(e - s for s, e in spans) <= 3000 and late in excerpt
    for s, e in spans:
        assert text[s:e] in excerpt
    assert wsc.capture_sections("short", set(), 3000) == ("short", [[0, 5]])


# ── Extraction with captures ───────────────────────────────────────────

class Facade:
    def __init__(self):
        self.rows = []

    def upsert_extracted_event_ex(self, row, same_event=None):
        self.rows.append(row)
        return {"fate": "inserted", "id": len(self.rows)}

    def record_article_admission(self, *a, **k):
        return True


def _arts():
    return [{"uri": "good", "title": TITLE, "summary": "IBM shows a new processor.",
             "publication_date": "2026-10-02", "news_source": "Reuters", "content": BODY[:100]},
            {"uri": "thin", "title": "Startup claims advantage", "summary": "A startup claims quantum advantage.",
             "publication_date": "2026-10-03", "news_source": "Blog"}]


def _captures():
    store = wsc.MemoryCaptureStore({"good": article("good"),
                                    "thin": article("thin", text="Error scraping article: blocked",
                                                    title="Startup claims advantage")})
    return run(wsc.capture_for(["good", "thin"], 0, store=store))


def test_extractor_reads_captured_text_and_events_carry_exact_passages():
    caps = _captures()
    sent = []
    good_q = "it had unveiled Nighthawk, a 120-qubit quantum processor"

    async def call(batch):
        payload = wee._extractor_payload(T, [], batch, caps)
        sent.append(payload)
        return {"events": [
            {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk processor", "source_index": 0,
             "event_date": "2026-10-01", "confidence": 0.9, "quote": good_q,
             "scenario_relevance": [{"scenario": "Logical Qubit Transition Reshapes Roadmaps",
                                     "direction": "counters"}]},
            {"actor": "IBM", "action": "achieved", "subject": "quantum advantage", "source_index": 0,
             "event_date": "2026-10-01", "confidence": 0.9,
             "quote": "IBM's processor shows quantum advantage has arrived"},
            {"actor": "Startup", "action": "claimed", "subject": "quantum advantage", "source_index": 1,
             "event_date": "2026-10-02", "confidence": 0.9, "quote": None}]}
    f = Facade()
    res = run(wee.extract_events_for_articles(SimpleNamespace(facade=f), T, {}, _arts(), cadence=C,
                                              period_label=P, call=call, same_event=lambda a, b: 0.0,
                                              captures=caps, **WIN))
    items = sent[0]["articles"]
    # The extractor gets the capture, not the 100-character content or the summary.
    assert items[0]["text"] == BODY and items[0]["summary"] is None
    assert items[1]["text"] is None and items[1]["grounding"] == "summary_only"
    assert "character for character" in sent[0]["passage_rule"]
    good, invented, thin = f.rows
    (p,) = good["retrieval"]["passages"]
    assert good["retrieval"]["grounding"] == "passage" and not good["requires_review"]
    assert p["uri"] == "good" and p["capture_id"] == caps["good"]["id"] and BODY[p["start"]:p["end"]] == p["quote"]
    assert set(p) >= {"uri", "capture_id", "quote", "start", "end"}
    # The counter link survives extraction as a proposal.
    assert good["scenario_relevance"][0]["direction"] == "counters"
    # An invented quote is rejected and the event is held, and listed.
    assert invented["retrieval"]["grounding"] == "no_passage" and invented["requires_review"] is True
    assert invented["retrieval"]["passages"] == [] and invented["retrieval"]["quotes_rejected"]
    assert res["passage_holds"] == [{"uri": "good", "actor": "IBM", "action": "achieved",
                                     "subject": "quantum advantage", "reason": "quote not found in the captured text"}]
    # No usable capture: kept, marked summary_only, not held.
    assert thin["retrieval"]["grounding"] == "summary_only" and thin["retrieval"]["passages"] == []
    assert thin["retrieval"]["capture"]["quality"] == "scrape_error" and not thin["requires_review"]
    assert res["grounding"] == {"passage": 1, "no_passage": 1, "summary_only": 1}
    assert res["summary_only_articles"] == 1 and res["capture_chars"] == wee._CAPTURE_CHARS


def test_long_captures_are_sent_in_sections_and_the_cut_is_recorded():
    long_text = BODY + "\n\n" + "\n\n".join(f"Filler paragraph {i} on unrelated matters." for i in range(2000))
    store = wsc.MemoryCaptureStore({"good": article("good", text=long_text)})
    caps = run(wsc.capture_for(["good"], 0, store=store))

    async def call(batch):
        return {"events": []}
    res = run(wee.extract_events_for_articles(SimpleNamespace(facade=Facade()), T, {}, _arts()[:1], cadence=C,
                                              period_label=P, call=call, same_event=lambda a, b: 0.0,
                                              captures=caps, **WIN))
    (r,) = res["capture_reads"]
    assert r["sent_chars"] <= wee._CAPTURE_CHARS < r["chars"] == len(long_text)
    assert res["texts_cut"] == 1 and "sections" in res["texts_cut_detail"][0]["cut"]


def test_without_captures_the_older_input_and_rows_are_unchanged():
    async def call(batch):
        return {"events": [{"actor": "IBM", "action": "unveiled", "subject": "x", "source_index": 0,
                            "event_date": "2026-10-01", "confidence": 0.9}]}
    f = Facade()
    run(wee.extract_events_for_articles(SimpleNamespace(facade=f), T, {}, _arts()[:1], cadence=C, period_label=P,
                                        call=call, same_event=lambda a, b: 0.0, **WIN))
    assert f.rows[0]["retrieval"] is None
    assert "passage_rule" not in wee._extractor_payload(T, [], _arts())


# ── Merge keeps passages ───────────────────────────────────────────────

def _row(grounding, passages=(), rr=False, links=None):
    ret = {"grounding": grounding, "passages": list(passages)}
    if grounding == "no_passage":
        ret["passage_hold"] = {"by": "passage_check", "reason": "no quote given"}
    return {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk", "source_urls": ["a"],
            "requires_review": rr, "retrieval": ret, "scenario_relevance": links or [], "confidence": 0.9}


# Checked passages: Jev read each as stating the event. A passage with no
# check grounds nothing (passage_grounds fails closed, 19 Oct 2026).
P1 = {"uri": "a", "capture_id": 1, "quote": "q1" * 12, "start": 0, "end": 24, "check": "supports"}
P2 = {"uri": "b", "capture_id": 2, "quote": "q2" * 12, "start": 5, "end": 29, "check": "supports"}


def test_a_merge_keeps_both_sides_passages_and_a_decisive_counter():
    counter = [{"scenario": "Logical Qubit Transition Reshapes Roadmaps", "direction": "counters",
                "origin": "judge", "status": "accepted"}]
    kept = _row("passage", [P1], links=counter)
    got = wee.merge_event_fields(kept, _row("passage", [P2]))
    assert got["retrieval"]["passages"] == [P1, P2] and got["retrieval"]["grounding"] == "passage"
    assert any(x.get("direction") == "counters" for x in got["scenario_relevance"])


def test_a_held_event_is_released_by_a_passage_from_another_source_and_stays_held_without_one():
    got = wee.merge_event_fields(_row("no_passage", rr=True), _row("passage", [P2]))
    assert got["requires_review"] is False and got["retrieval"]["grounding"] == "passage"
    assert "passage_hold" not in got["retrieval"]
    still = wee.merge_event_fields(_row("no_passage", rr=True), _row("no_passage", rr=True))
    assert still["requires_review"] is True and still["retrieval"]["grounding"] == "no_passage"
    assert still["retrieval"]["passage_hold"]["reason"] == "no quote given"
    up = wee.merge_event_fields(_row("summary_only"), _row("passage", [P1]))
    assert up["retrieval"]["grounding"] == "passage" and up["retrieval"]["passages"] == [P1]


def test_an_unchecked_side_keeps_the_merge_summary_only_and_the_failed_check_is_kept():
    # The kept row was read before captures (no mark, not held); the new
    # article was checked and its quote not found. The old source was never
    # checked, so the event is summary_only (not citable), not held, and the
    # new side's reason is kept.
    old = {**_row("passage"), "retrieval": {"run_id": "r0"}}
    got = wee.merge_event_fields(old, _row("no_passage", rr=True))
    assert got["retrieval"]["grounding"] == "summary_only" and got["requires_review"] is False
    assert got["retrieval"]["passage_checks_failed"] == [{"by": "passage_check", "reason": "no quote given"}]
    assert "passage_hold" not in got["retrieval"] and not wee.is_citable(got["retrieval"])
    also = wee.merge_event_fields(_row("summary_only"), _row("no_passage", rr=True))
    assert also["retrieval"]["grounding"] == "summary_only"
    assert also["retrieval"]["passage_checks_failed"][0]["reason"] == "no quote given"


def test_a_merge_with_no_grounding_on_either_side_is_unchanged():
    a = {"retrieval": {"run_id": "r1"}, "source_urls": ["a"]}
    assert wee.merge_retrieval(a["retrieval"], {"run_id": "r2"}) == {"run_id": "r1"}
    assert wee.merge_retrieval(None, {"run_id": "r2"}) == {"run_id": "r2"}


# ── Migration ──────────────────────────────────────────────────────────

def _load_ev005():
    spec = importlib.util.spec_from_file_location("ev_005", ROOT / "alembic" / "versions" / "ev_005_source_captures.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_migration_follows_ev_004_and_matches_the_module():
    path = ROOT / "alembic" / "versions" / "ev_005_source_captures.py"
    spec = importlib.util.spec_from_file_location("ev_005", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.revision == "ev_005_source_captures" and mod.down_revision == "ev_004_condition_keywords"
    # ev_005 holds the original lists; ev_007 and ev_009 replaced the quality
    # and method constraints with the module's current lists.
    assert tuple(mod.QUALITIES) == wsc.QUALITIES  # ev_007 already lifted this list
    assert tuple(mod.METHODS) == ("stored_raw", "direct_fetch", "firecrawl", "brightdata_fetch")
    p9 = ROOT / "alembic" / "versions" / "ev_009_capture_methods.py"
    spec9 = importlib.util.spec_from_file_location("ev_009", p9)
    m9 = importlib.util.module_from_spec(spec9)
    spec9.loader.exec_module(m9)
    assert tuple(m9.METHODS) == wsc.METHODS and m9.down_revision == "ev_008_merge_heads"
    src = path.read_text()
    assert "BEFORE UPDATE OR DELETE" in src  # append-only
    # Nothing else revises ev_004.
    others = [p.name for p in (ROOT / "alembic" / "versions").glob("*.py")
              if p.name != path.name and 'down_revision = "ev_004_condition_keywords"' in p.read_text()]
    assert others == []


def test_budget_shapes():
    assert wsc.CaptureBudget.of(None).fetches == 0
    assert wsc.CaptureBudget.of(3).fetches == 3
    b = wsc.CaptureBudget.of({"fetches": 2, "methods": ["firecrawl", "bogus"]})
    assert b.methods == ("firecrawl",)
    # An explicit empty list is no routes; a missing key is every route.
    assert wsc.CaptureBudget.of({"fetches": 5, "methods": []}).methods == ()
    assert wsc.CaptureBudget.of({"fetches": 5}).methods == wsc.FETCH_METHODS
    with pytest.raises(TypeError):
        wsc.CaptureBudget.of("lots")


# ── Verifier round 1 (19 Oct): prompt, failures, directed hits, title ──

def test_the_extractor_prompt_asks_for_a_verbatim_quote():
    import yaml
    src = (ROOT / "data" / "auspex" / "agents" / "wiley_event_extractor_agent.md").read_text()
    fm = yaml.safe_load(src.split("---")[1])
    props = fm["output_schema"]["properties"]["events"]["items"]["properties"]
    assert props["quote"]["type"] == ["string", "null"]
    assert fm["version"] != "3.0.0"
    body = src.split("---", 2)[2]
    assert "character for character" in body and '"quote":' in body and "summary_only" in body
    assert "short abstract" not in body  # the old summary-first input text is gone


def _fake_capture_for(store):
    real = wsc.capture_for

    async def capture_for(uris, budget=None, **k):
        return await real(uris, budget, store=store, meta=k.get("meta"))
    return capture_for


def _quoting_call(sent):
    async def call(batch):
        sent.append(batch)
        return {"events": [
            {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk processor", "source_index": 0,
             "event_date": "2026-10-01", "confidence": 0.9,
             "quote": "it had unveiled Nighthawk, a 120-qubit quantum processor"}]}
    return call


def test_a_capture_failure_marks_every_event_summary_only(monkeypatch):
    async def broken(*a, **k):
        raise RuntimeError("relation wiley_source_captures does not exist")
    monkeypatch.setattr(wsc, "capture_for", broken)
    f = Facade()
    res = run(wee.extract_events_for_articles(SimpleNamespace(facade=f), T, {}, _arts()[:1], cadence=C,
                                              period_label=P, call=_quoting_call([]),
                                              same_event=lambda a, b: 0.0, use_captures=True, **WIN))
    (row,) = f.rows
    assert row["retrieval"]["grounding"] == "summary_only" and row["retrieval"]["passages"] == []
    assert "does not exist" in res["capture_error"] and res["grounding"] == {"summary_only": 1}
    assert wee.grounding_of(row["retrieval"]) == "summary_only" and not wee.is_citable(row["retrieval"])


def test_run_event_extraction_with_a_capture_failure_writes_marked_events(monkeypatch):
    """The real stage: capture_for raises (no ev_005 table), the run goes on
    and every event is marked summary_only; coverage carries the error."""
    import app.database as adb
    import app.services.wiley_bundle_supervisor as sup

    class Fac(Facade):
        cov = {}

        def get_forecast_bundle_synthesis(self, c, p):
            return {"topics": [T], "payload": {}}

        def list_window_articles(self, *a, **k):
            return _arts()[:1]

        def count_window_articles_skipped(self, *a, **k):
            return {}

        def list_article_admissions(self, *a, **k):
            return []

        def set_bundle_payload_path(self, c, p, section, topic, value):
            self.cov[topic] = value

    f = Fac()

    async def broken(*a, **k):
        raise RuntimeError("relation wiley_source_captures does not exist")

    async def agent(name, payload):
        assert payload["articles"][0]["grounding"] == "summary_only"
        return await _quoting_call([])(None)
    monkeypatch.setattr(adb, "get_database_instance", lambda: SimpleNamespace(facade=f))
    monkeypatch.setattr(wsc, "capture_for", broken)
    monkeypatch.setattr(sup, "_call_agent", agent)
    monkeypatch.setattr(wee, "_assessment_for", lambda db, t: {"topic": T, "id": 1})
    monkeypatch.setattr(wee, "_protocol_window", lambda p: (WIN["not_before"], WIN["as_of"]))
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda *a, **k: None)
    run(wee.run_event_extraction(cadence=C, period_label=P, topics=[T], protocols={T: {}}, judges=False,
                                 use_captures=True))
    (row,) = f.rows
    assert row["retrieval"]["grounding"] == "summary_only"
    cov = f.cov[T]
    assert "does not exist" in cov["capture"]["error"] and cov["capture"]["grounding"] == {"summary_only": 1}
    assert f"{wee._CAPTURE_CHARS}" in cov["texts_cut"]
    # The failure is the record's error, which every reader stops on: the
    # extraction gate and the evidence job's extraction_failures.
    assert cov["error"].startswith("source capture failed") and "does not exist" in cov["error"]
    from app.services.wiley_evidence_search import extraction_failures
    assert any("source capture failed" in x for x in extraction_failures({"extraction": {T: cov}}))


def test_a_directed_hit_is_extracted_from_its_capture_and_carries_grounding(monkeypatch):
    """The directed search calls extraction with no captures; with capture
    mode on, extraction captures the hits itself."""
    import app.database as adb
    import app.services.wiley_bundle_supervisor as sup
    import app.services.wiley_evidence_search as wes
    store = wsc.MemoryCaptureStore({"good": article("good")})
    f = Facade()
    sent = []

    async def agent(name, payload):
        sent.append(payload)
        return await _quoting_call([])(None)
    # Captures run where the table exists; the env can only turn them off.
    monkeypatch.delenv("WILEY_SOURCE_CAPTURES", raising=False)
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: True)
    # The search turns captures on when the table exists; the fake has none.
    if hasattr(wes, "captures_on"):
        monkeypatch.setattr(wes, "captures_on", lambda *a, **k: True)
    monkeypatch.setattr(wsc, "capture_for", _fake_capture_for(store))
    monkeypatch.setattr(sup, "_call_agent", agent)
    monkeypatch.setattr(adb, "get_database_instance", lambda: SimpleNamespace(facade=f))
    hit = {**_arts()[0], "retrieval": {"kind": "directed_search", "run_id": "r1", "intents": ["challenge"]}}
    res = run(wes._default_extract(T, {}, [hit], cadence=C, period_label=P,
                                   retrieval={"kind": "directed_search", "run_id": "r1"}, **WIN))
    assert sent[0]["articles"][0]["text"] == BODY and "passage_rule" in sent[0]
    (row,) = f.rows
    ret = row["retrieval"]
    assert ret["run_id"] == "r1" and ret["grounding"] == "passage" and wee.is_citable(ret)
    assert ret["passages"][0]["capture_id"] == store.rows[0]["id"]
    assert res["grounding"] == {"passage": 1}


def test_grounding_of_treats_a_missing_mark_as_summary_only():
    assert wsc.grounding_of(None) == "summary_only"
    assert wsc.grounding_of({"run_id": "r1"}) == "summary_only"
    assert wsc.grounding_of({"grounding": "made_up"}) == "summary_only"
    assert wsc.grounding_of({"grounding": "no_passage"}) == "no_passage"
    assert wsc.is_citable({"grounding": "passage", "passages": [P1]})
    assert not wsc.is_citable({"grounding": "passage", "passages": []})
    # A passage nobody checked does not ground, however it was written.
    unchecked = {k: v for k, v in P1.items() if k != "check"}
    assert not wsc.passage_grounds(unchecked)
    assert not wsc.is_citable({"grounding": "passage", "passages": [unchecked]})


def test_the_headline_never_grounds_an_event():
    cap = run(wsc.capture_for(["u1"], 0, store=wsc.MemoryCaptureStore(
        {"u1": article("u1", text="# " + TITLE + "\n\n" + BODY)})))["u1"]
    p = wsc.find_passage(cap, TITLE)
    assert p is not None and wsc.is_title_passage(cap, p, TITLE)  # found, but it is the title line
    body = wsc.find_passage(cap, "it had unveiled Nighthawk, a 120-qubit quantum processor")
    assert not wsc.is_title_passage(cap, body, TITLE)
    ret, held = wee.ground_event({}, {"quote": TITLE}, "u1", cap, TITLE)
    assert held and ret["grounding"] == "no_passage" and ret["quotes_rejected"] == [TITLE]
    assert ret["passage_hold"]["reason"] == "only the headline was quoted"
    ret, held = wee.ground_event({}, {"quotes": [TITLE, "it had unveiled Nighthawk, a 120-qubit quantum processor"]},
                                 "u1", cap, TITLE)
    assert not held and len(ret["passages"]) == 1 and ret["quotes_rejected"] == [TITLE]


def test_an_unconfigured_route_spends_no_budget_and_is_recorded_once():
    store = wsc.MemoryCaptureStore({u: article(u, text=None) for u in ("u1", "u2", "u3")})
    calls = {"firecrawl": 0, "direct_fetch": []}

    async def firecrawl(url, n):
        calls["firecrawl"] += 1
        return {"error": "firecrawl not configured", "skipped": True}

    async def direct(url, n):
        calls["direct_fetch"].append(url)
        return {"text": BODY, "status": 200}
    caps = run(wsc.capture_for(["u1", "u2", "u3"], {"fetches": 3, "methods": ["firecrawl", "direct_fetch"]},
                               store=store, fetchers={"firecrawl": firecrawl, "direct_fetch": direct}))
    assert calls["firecrawl"] == 1 and calls["direct_fetch"] == ["u1", "u2", "u3"]
    assert all(c["quality"] == "usable" and c["method"] == "direct_fetch" for c in caps.values())
    assert not any(r["method"] == "firecrawl" for r in store.rows)  # a skip writes no row
    s = wsc.capture_summary(caps, 3)
    assert s["routes_skipped"] == {"firecrawl": "firecrawl not configured"} and s["fetch_attempts"] == 3


def test_the_migration_blocks_truncate_too():
    src = (ROOT / "alembic" / "versions" / "ev_005_source_captures.py").read_text()
    assert "BEFORE TRUNCATE ON wiley_source_captures" in src and "FOR EACH STATEMENT" in src


# ── Verifier round 2 (19 Oct): NUL text, store failures, whitespace matches ──

def test_brightdata_text_has_nul_characters_stripped(monkeypatch):
    import sys
    import types

    async def fetch_page(url, max_chars=0):
        return {"text": "ab\x00cd"}
    fake = types.SimpleNamespace(configured=lambda: True, fetch_page=fetch_page)
    monkeypatch.setitem(sys.modules, "app.services.brightdata_web", fake)
    import app.services as pkg
    monkeypatch.setattr(pkg, "brightdata_web", fake, raising=False)
    got = run(wsc._brightdata_fetch("https://x", 100))
    assert got["text"] == "abcd"


class _FailingStore(wsc.MemoryCaptureStore):
    """Refuses rows whose text holds a marker, as Postgres refuses NUL."""

    def append(self, row):
        if "BADROW" in (row.get("text") or ""):
            raise ValueError("A string literal cannot contain NUL (0x00) characters.")
        return super().append(row)


def test_one_capture_that_cannot_be_stored_does_not_fail_the_others():
    store = _FailingStore({"a": article("a", text=None), "b": article("b", text=None),
                           "c": article("c", text=BODY + "BADROW")})

    async def direct(url, n):
        return {"text": BODY + ("BADROW" if url == "a" else "")}

    async def firecrawl(url, n):
        return {"text": BODY}
    caps = run(wsc.capture_for(["a", "b", "c"], {"fetches": 10, "methods": ["direct_fetch", "firecrawl"]},
                               store=store, fetchers={"direct_fetch": direct, "firecrawl": firecrawl}))
    # a: the direct fetch could not be stored, recorded, then Firecrawl won.
    att = caps["a"]["details"]["attempts"]
    assert att[1]["method"] == "direct_fetch" and "capture store failed" in att[1]["error"]
    assert caps["a"]["method"] == "firecrawl" and wsc.is_usable(caps["a"]) and caps["a"]["id"] is not None
    # b is untouched by a's failure.
    assert caps["b"]["method"] == "direct_fetch" and wsc.is_usable(caps["b"])
    # c: its stored text could not be saved, so it is not usable as stored
    # (no capture id to cite) and goes on to fetch.
    assert caps["c"]["details"]["attempts"][0]["error"].startswith("capture store failed")
    assert caps["c"]["method"] == "direct_fetch" and caps["c"]["id"] is not None
    summ = wsc.capture_summary(caps)
    assert summ["fetch_attempts"] == 4 and summ["fetch_failures"] == 1


def test_whitespace_matches_are_counted_in_extraction_coverage():
    caps = _captures()
    # The capture has a paragraph break here; the model wrote a space.
    ws_q = "developer conference in New York. The company did not claim quantum advantage"
    assert "York.\n\nThe company" in BODY

    async def call(batch):
        return {"events": [
            {"actor": "IBM", "action": "unveiled", "subject": "Nighthawk processor", "source_index": 0,
             "event_date": "2026-10-01", "confidence": 0.9,
             "quote": "it had unveiled Nighthawk, a 120-qubit quantum processor"},
            {"actor": "Researchers", "action": "said", "subject": "logical qubits", "source_index": 0,
             "event_date": "2026-10-01", "confidence": 0.9, "quote": ws_q}]}
    f = Facade()
    res = run(wee.extract_events_for_articles(SimpleNamespace(facade=f), T, {}, _arts(), cadence=C,
                                              period_label=P, call=call, same_event=lambda a, b: 0.0,
                                              captures=caps, **WIN))
    assert res["passage_matches"] == {"exact": 1, "whitespace": 1}
    assert f.rows[1]["retrieval"]["passages"][0]["quote"] in BODY


# ── 19 Oct (lead): passage holds survive unchecked runs; passages survive merges ──
def test_failed_passage_check_stays_held_after_an_unchecked_run():
    from app.services.wiley_event_extraction import merge_event_fields
    held = {"requires_review": True, "source_urls": ["u"],
            "retrieval": {"grounding": "no_passage", "passages": [],
                          "passage_hold": {"reason": "quote not found in the captured text"}}}
    for new_ret in (None, {"run_id": "r2", "admitted_by": "x"}, {"grounding": "summary_only", "passages": []}):
        out = merge_event_fields(held, {"requires_review": False, "source_urls": ["u"], "retrieval": new_ret})
        assert out["requires_review"] is True
        assert out["retrieval"]["grounding"] == "no_passage"
        assert out["retrieval"]["passage_hold"]["reason"] == "quote not found in the captured text"


def test_a_valid_passage_lifts_a_failed_check():
    from app.services.wiley_event_extraction import merge_event_fields
    held = {"requires_review": True, "retrieval": {"grounding": "no_passage", "passages": [],
                                                   "passage_hold": {"reason": "x"}}}
    p = {"uri": "u", "capture_id": 1, "quote": "IBM delayed its logical-qubit target", "start": 0, "end": 36,
         "check": "supports"}
    out = merge_event_fields(held, {"requires_review": False,
                                    "retrieval": {"grounding": "passage", "passages": [p]}})
    assert out["retrieval"]["grounding"] == "passage"


def test_merge_retrieval_carries_a_counter_passage_into_an_unmarked_legacy_survivor():
    from app.services.wiley_event_extraction import merge_retrieval
    p = {"uri": "u2", "capture_id": 7, "quote": "the lab withdrew its claim", "start": 3, "end": 29,
         "check": "supports"}
    out = merge_retrieval(None, {"grounding": "passage", "passages": [p]})
    assert out["grounding"] == "passage" and out["passages"] == [p]


def test_capture_store_sql_on_a_scratch_postgres_database(monkeypatch):
    """DbCaptureStore against real Postgres: stored text, append, read back,
    and the append-only trigger. Needs WILEY_SCRATCH_PG_URL (scratch* only)."""
    import logging
    monkeypatch.setattr(wsc, "_TABLE_SEEN", False)  # the process-wide "yes" is undone after the test
    import os
    url = os.environ.get("WILEY_SCRATCH_PG_URL")
    if not url:
        pytest.skip("set WILEY_SCRATCH_PG_URL to a scratch database to run the real SQL")
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from app.database_query_facade import DatabaseQueryFacade
    assert make_url(url).database.startswith("scratch"), "only a database named scratch* may be used"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("DROP TABLE IF EXISTS wiley_source_captures, articles, raw_articles CASCADE"))
        conn.execute(text("DROP FUNCTION IF EXISTS wiley_source_captures_append_only() CASCADE"))
        conn.execute(text("CREATE TABLE articles (uri text PRIMARY KEY, title text, summary text, "
                          "publication_date text)"))
        conn.execute(text("CREATE TABLE raw_articles (uri text PRIMARY KEY, raw_markdown text)"))
        conn.execute(text("INSERT INTO articles VALUES ('good', :t, 'IBM shows a new processor.', '2026-10-02')"),
                     {"t": TITLE})
        conn.execute(text("INSERT INTO raw_articles VALUES ('good', :b)"), {"b": BODY})
        mod = _load_ev005()
        with Operations.context(MigrationContext.configure(conn)):
            mod.upgrade()

    class DB:
        def _temp_get_connection(self):
            return engine.connect()
    store = wsc.DbCaptureStore(SimpleNamespace(facade=DatabaseQueryFacade(DB(), logging.getLogger("scratch"))))
    assert store.stored_articles(["good", "nope"])["good"]["text"] == BODY
    caps = run(wsc.capture_for(["good"], 0, store=store))
    c = caps["good"]
    assert c["quality"] == "usable" and isinstance(c["id"], int)
    rows = store.captures_for(["good"])["good"]
    assert [r["id"] for r in rows] == [c["id"]] and rows[0]["text"] == BODY
    # Unchanged text reuses the row.
    assert run(wsc.capture_for(["good"], 0, store=store))["good"]["id"] == c["id"]
    assert wsc.find_passage(rows[0], "it had unveiled Nighthawk, a 120-qubit quantum processor")
    with pytest.raises(Exception):
        with engine.begin() as conn:
            conn.execute(text("UPDATE wiley_source_captures SET text = 'x'"))
    assert wsc.captures_table_exists(SimpleNamespace(facade=store.facade))
