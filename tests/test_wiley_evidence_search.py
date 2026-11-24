"""Directed evidence search for the Wiley bundle (plan Steps 3, 4.5, 5).

Acceptance items covered here:
  2. A successful empty query, a timeout and an exhausted budget stay
     distinct, and none creates an event.
  3. Challenging evidence with low topic-title overlap reaches scenario review.
  4. A counter-query result can be supporting, challenging, neutral or
     irrelevant.
  9. The retrospective search is labelled as such. Later publication is told
     apart from earlier occurrence.

Everything runs against a fake store, fake providers and a fake Jev: no
database writes, no model or provider calls.
"""
import asyncio
import sys
from datetime import date

import pytest

from app.services import wiley_evidence_search as wes

START, AS_OF = date(2026, 9, 21), date(2026, 10, 17)
TOPIC = "Quantum Advantage"
SCEN = "NISQ Limitations Sustain Classical Infrastructure"


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------

class FakeStore:
    def __init__(self, corpus=None, topic_counts=None, assessment=None, source_topics=None):
        self.corpus = corpus or []          # stored articles
        self.counts = topic_counts or {}
        self.ledger, self.admissions, self.cache, self.events = [], {}, {}, []
        self.payload_sections, self.protocol_rows = {}, []
        self._assessment = assessment or {"topic": TOPIC, "id": "a1"}
        self._sources = source_topics or ["Quantum Computing"]
        self.ann_quotas = []

    # payload
    def payload(self, c, p):
        return dict(self.payload_sections)

    def set_payload_section(self, c, p, key, value):
        self.payload_sections[key] = value

    def bundle_topics(self, c, p):
        return [TOPIC]

    # inputs
    def assessment(self, topic):
        return self._assessment

    def source_topics(self, t):
        return self._sources

    def horizons_run(self, rid):
        return None

    def topic_definitions(self):
        return {"Quantum Computing": "quantum", "University Grants & Science Infrastructure Impact": "grants"}

    # protocols
    def insert_protocol(self, row):
        v = 1 + max([r["version"] for r in self.protocol_rows
                     if (r["topic"], r["scenario_key"]) == (row["topic"], row["scenario_key"])] or [0])
        self.protocol_rows.append({**row, "version": v, "id": len(self.protocol_rows) + 1})
        return v

    def protocols(self, c, p):
        best = {}
        for r in self.protocol_rows:
            k = (r["topic"], r["scenario_key"])
            if k not in best or r["version"] > best[k]["version"]:
                best[k] = r
        return list(best.values())

    # articles
    def window_topic_counts(self, start, as_of, embedded=True, readable_only=False):
        return dict(self.counts)

    def ann(self, vector, quotas, start, as_of, readable_only=False, global_k=0):
        self.ann_quotas.append(dict(quotas))
        self.ann_global_k = global_k
        out = []
        for t, n in quotas.items():
            out += [a for a in self.corpus if a["topic"] == t][:n]
        # Corpus order stands in for distance: the first global_k overall.
        out += [a for a in self.corpus[:global_k] if a not in out]
        return [{**a, "dist": 0.3} for a in out]

    def keyword(self, terms, start, as_of, limit):
        return []

    def known_articles(self, urls):
        return {a["uri"]: a for a in self.corpus if a["uri"] in urls}

    def article_text(self, uri):
        for a in self.corpus:
            if a["uri"] == uri:
                return a.get("text", "")
        return ""

    # ledger
    def insert_ledger(self, row):
        row = dict(row)
        row["id"] = len(self.ledger) + 1
        self.ledger.append(row)
        return row["id"]

    def update_ledger(self, rid, fields):
        for r in self.ledger:
            if r["id"] == rid:
                r.update(fields)

    def ledger_rows(self, c, p):
        return [dict(r) for r in self.ledger]

    # admissions
    def admit(self, c, p, topic, uri, *, admitted_by, reason, retrieval):
        k = (topic, uri)
        if k in self.admissions:
            # As the SQL: a longer snapshot replaces the stored one.
            old = self.admissions[k]["retrieval"]
            new_art = retrieval.get("article")
            if new_art and len(new_art.get("content") or "") > len((old.get("article") or {}).get("content") or ""):
                old["article"] = new_art
            return False
        self.admissions[k] = {"reason": reason, "retrieval": retrieval, "admitted_by": admitted_by}
        return True

    def admission_retrieval(self, c, p, topic, uri):
        a = self.admissions.get((topic, uri))
        return a["retrieval"] if a else None

    def admission_snapshot(self, c, p, uri):
        for (t, u), a in self.admissions.items():
            if u == uri and a["retrieval"].get("article"):
                return a["retrieval"]["article"]
        return None

    # Jev cache
    def jev_cache_get(self, key):
        return self.cache.get(key)

    def jev_cache_put(self, key, q, result):
        self.cache[key] = result

    # events
    def events_for_run(self, c, p, run_id):
        return [e for e in self.events if (e.get("retrieval") or {}).get("run_id") == run_id]

    def events_for_period(self, c, p, topics=None):
        return [e for e in self.events if not topics or e.get("topic") in topics]

    def mark_event_source_check(self, eid, sc, hold, release_to=None):
        for e in self.events:
            if e["id"] == eid:
                # As the SQL: COALESCE(retrieval, '{}') before jsonb_set.
                e["retrieval"] = dict(e.get("retrieval") or {})
                e["retrieval"]["source_check"] = sc
                if hold:
                    e["requires_review"] = True
                elif release_to is not None:
                    e["requires_review"] = bool(release_to)


def article(uri, topic, title, *, pub="2026-10-01", status="approved", readable=True, text="", alignment=0.8):
    return {"uri": uri, "topic": topic, "title": title, "summary": title, "publication_date": pub,
            "news_source": uri.split("/")[2], "ingest_status": status, "readable": readable, "text": text,
            "alignment": alignment}


def protocol(conditions, version=1):
    return {"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": version,
            "window": {"start": START.isoformat(), "as_of": AS_OF.isoformat()}, "retrospective": True,
            "claim": "NISQ limits keep enterprises on classical HPC.",
            "components": [{"id": "c1", "claim": "x", "deadline": "2025-2030"}], "conditions": conditions}


SUPPORT = {"id": "c1.s1", "component_id": "c1", "intent": "support", "text": "Enterprise keeps HPC spend",
           "observable": "x", "queries": ["enterprise HPC investment", "classical supercomputer spending",
                                          "quantum pilot paused"]}
CHALLENGE = {"id": "c1.x1", "component_id": "c1", "intent": "challenge",
             "text": "A firm moves production workloads to quantum hardware", "observable": "y",
             "queries": ["quantum production workload", "quantum advantage commercial deployment",
                         "lab grant freeze research cuts"]}


def jev_by_title(labels, source_relation="supports", calls=None):
    """A fake Jev: the screen label is picked by a word in the title."""
    def call(state, questions, use_case):
        if calls is not None:
            calls.append(use_case)
        if "bearing" in questions:
            title = state["article"]["title"]
            for word, label in labels.items():
                if word in title:
                    return {"answers": {"bearing": {"choice": label, "probabilities": {label: 0.9}}}}
            return {"answers": {"bearing": {"choice": "irrelevant", "probabilities": {"irrelevant": 0.9}}}}
        ans = {"relation": {"choice": source_relation, "probabilities": {source_relation: 0.9}},
               "has_specific": {"noul": 0.9}}
        for k in questions:
            if k.startswith("src_"):
                ans[k] = {"noul": 0.8}
        return {"answers": ans}
    return call


def no_rerank(text, cands):
    return cands, "off"


def overlap_rerank(text, cands):
    """A stand-in cross-encoder: word overlap with the condition text."""
    words = set(text.lower().split())
    return sorted(cands, key=lambda c: -len(words & set((c.get("title") or "").lower().split()))), "ok"


def make_ctx(store, providers, jev_call, extract=None, budget=None):
    return wes.RetrievalContext(
        store=store, cadence="quarterly", period_label="Q4 2026", run_id="run1", providers=providers,
        jev=wes.JevCache(store, jev_call), embed=lambda t: [0.0] * 4, rerank=no_rerank, extract=extract,
        budget={**wes.DEFAULT_BUDGET, **(budget or {})}, retry_pause_s=0)


def only(**fns):
    """Providers: the named ones, everything else not configured."""
    async def off(ctx, q, c, limit):
        return wes.ProviderResult("not_run", error="not configured in test")
    return {p: fns.get(p, off) for p in wes.PROVIDERS}


class ExtractSpy:
    def __init__(self, store=None, make_events=False):
        self.calls, self.store, self.make_events = [], store, make_events

    async def __call__(self, topic, assessment, articles, *, cadence, period_label, protocol=None, retrieval=None,
                       **window):
        self.calls.append({"topic": topic, "articles": articles, "protocol": protocol, "retrieval": retrieval,
                           "window": window})
        n = 0
        if self.make_events:
            for a in articles:
                self.store.events.append({"id": 100 + len(self.store.events), "topic": topic, "actor": "IBM",
                                          "action": "paused", "subject": "quantum pilot",
                                          # As the real extractor: the article's own retrieval wins.
                                          "source_urls": [a["uri"]], "retrieval": dict(a.get("retrieval") or retrieval),
                                          "requires_review": False, "origin": "auto",
                                          "scenario_relevance": [{"scenario": SCEN, "direction": "counters",
                                                                  "candidate": True}]})
                n += 1
        return {"batches": [{"index": 0, "n_articles": len(articles), "status": "ok", "events": n}],
                "events_persisted": n, "articles_read": len(articles)}


def run(coro):
    return asyncio.run(coro)


# ---------------------------------------------------------------------------
# Acceptance 2: empty, timeout and budget-exhausted stay distinct; no event
# ---------------------------------------------------------------------------

def test_empty_timeout_and_budget_exhausted_stay_distinct_and_create_no_event():
    store = FakeStore(topic_counts={"Quantum Computing": 10})

    async def empty(ctx, q, c, limit):
        return wes.ProviderResult("zero_results", [], executed_query=q)

    async def times_out(ctx, q, c, limit):
        raise asyncio.TimeoutError()

    async def would_find(ctx, q, c, limit):  # never reached: its budget is zero
        raise AssertionError("budget-exhausted provider was called")

    spy = ExtractSpy()
    ctx = make_ctx(store, only(stored_ann=empty, newsfirehose=times_out, thenewsapi=would_find),
                   jev_by_title({}), extract=spy, budget={"thenewsapi": 0})
    res = run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT, CHALLENGE])}}))

    states = {r["provider"]: set() for r in store.ledger}
    for r in store.ledger:
        states[r["provider"]].add(r["state"])
    assert states["stored_ann"] == {"zero_results"}
    assert states["newsfirehose"] == {"timeout"}
    assert states["thenewsapi"] == {"budget_exhausted"}
    assert states["brightdata"] == {"not_run"}
    # Each failure keeps its own text; a budget cut says it was our budget.
    assert all("budget" in r["error"] for r in store.ledger if r["state"] == "budget_exhausted")
    assert all(r["error"].startswith("timeout") for r in store.ledger if r["state"] == "timeout")
    # Nothing was admitted, nothing went to extraction, no event exists.
    assert spy.calls == [] and store.admissions == {} and store.events == []
    assert all(r["admitted_n"] == 0 and r["events_n"] == 0 for r in store.ledger)
    assert res["by_state"]["zero_results"] and res["by_state"]["timeout"] and res["by_state"]["budget_exhausted"]
    # The timeouts were retried once, in round 2, and the original row was kept.
    retries = [r for r in store.ledger if r["round"] == 2 and r["fallback_of"]]
    assert retries and all(r["provider"] == "newsfirehose" for r in retries)
    assert max(r["round"] for r in store.ledger) == wes.MAX_ROUNDS
    cov = wes.scenario_coverage(protocol([SUPPORT, CHALLENGE]), store.ledger)
    assert cov["status"] == "incomplete" and any("timeout" in x for x in cov["reasons"])
    assert cov["by_state"]["budget_exhausted"] == 6 and cov["by_state"]["zero_results"] >= 6


def test_unconfigured_provider_does_not_spend_budget():
    store = FakeStore(topic_counts={"Quantum Computing": 10})
    ctx = make_ctx(store, only(), jev_by_title({}), budget={"newsfirehose": 1})
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    nf = [r["state"] for r in store.ledger if r["provider"] == "newsfirehose"]
    assert set(nf) == {"not_run"}


# ---------------------------------------------------------------------------
# Acceptance 3: challenging evidence from an unrelated-looking topic reaches review
# ---------------------------------------------------------------------------

def test_challenging_evidence_with_low_title_overlap_reaches_scenario_review():
    grants = "University Grants & Science Infrastructure Impact"
    corpus = [article(f"https://ai.example/{i}", "AI and Machine Learning", f"Chatbot launch {i}") for i in range(30)]
    corpus += [article(f"https://qc.example/{i}", "Quantum Computing", f"Qubit paper {i}") for i in range(10)]
    # No word of the topic title, rejected at ingest, in a small sister topic.
    corpus.append(article("https://grants.example/freeze", grants, "Federal grant freeze shuts university labs",
                          status="filtered_relevance", readable=False, text="Labs shut. " * 60))
    store = FakeStore(corpus=corpus, topic_counts={"AI and Machine Learning": 5000, "Quantum Computing": 2000,
                                                   grants: 3})
    spy = ExtractSpy(store, make_events=True)
    ctx = make_ctx(store, only(stored_ann=wes.provider_stored_ann),
                   jev_by_title({"grant freeze": "challenges"}), extract=spy)
    ctx.rerank = overlap_rerank
    cond = {**CHALLENGE, "text": "University research labs shut after a federal grant freeze",
            "queries": ["research lab closures", "federal grant freeze", "university labs shut"]}
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([cond])}}))

    # The small topic got nearest-neighbour slots on every query.
    assert all(q.get(grants, 0) >= 1 for q in store.ann_quotas)
    adm = store.admissions[(TOPIC, "https://grants.example/freeze")]
    assert adm["reason"] == "directed_search:challenges" and adm["retrieval"]["intent"] == "challenge"
    # Handed to extraction under the Wiley topic, with the protocol, though it is an ingest reject.
    sent = [a["uri"] for c in spy.calls for a in c["articles"]]
    assert sent == ["https://grants.example/freeze"]
    assert spy.calls[0]["topic"] == TOPIC and SCEN in spy.calls[0]["protocol"]
    art_ret = spy.calls[0]["articles"][0]["retrieval"]
    assert art_ret["hits"][0]["screen"] == "challenges" and art_ret["intents"] == ["challenge"]
    assert art_ret["queries"] and art_ret["window"] == {"start": START.isoformat(), "as_of": AS_OF.isoformat()}
    # The event it produced is linked back to the ledger row that found it.
    ev = store.events[0]
    assert ev["retrieval"]["run_id"] == "run1" and ev["retrieval"]["source_check"]["relation"] == "supports"
    rows = [r for r in store.ledger if r["admitted_n"]]
    assert rows and all(r["events_n"] == 1 for r in rows)


def _extraction_read(start=START, as_of=AS_OF, sources=("Quantum Computing",), failed=(),
                     read=("https://qc.example/x",)):
    """The payload record run_event_extraction writes for a topic, in its
    shape (digests of the URIs read). ``read`` None leaves the list out.
    test_job_order_hand_off_trusts_only_what_extraction_recorded checks the
    shape against the real function."""
    from app.services.wiley_event_extraction import uri_digest
    batches = [{"index": 0, "status": "failed", "failed_uris": list(failed)}] if failed else []
    rec = {"window": {"start": start.isoformat(), "as_of": as_of.isoformat()},
           "source_topics": list(sources), "read": 1, "approved_in_window": 1, "batches": batches}
    if read is not None:
        rec["read_uri_digests"] = sorted(uri_digest(u) for u in read)
    return {TOPIC: rec}


def _corpus_hit_run(extraction_coverage):
    corpus = [article("https://qc.example/x", "Quantum Computing", "IBM pauses quantum pilot")]
    store = FakeStore(corpus=corpus, topic_counts={"Quantum Computing": 1})
    if extraction_coverage is not None:
        store.payload_sections["extraction_coverage"] = extraction_coverage
    spy = ExtractSpy()
    ctx = make_ctx(store, only(stored_ann=wes.provider_stored_ann), jev_by_title({"IBM": "supports"}), extract=spy)
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    assert (TOPIC, "https://qc.example/x") in store.admissions
    return [a["uri"] for c in spy.calls for a in c["articles"]]


def test_hits_already_in_the_topic_corpus_are_not_extracted_twice():
    assert _corpus_hit_run(_extraction_read()) == []


def test_a_hit_counts_as_read_only_when_the_extraction_record_says_so():
    # No record of the full extraction stage: the hit is sent.
    assert _corpus_hit_run(None) == ["https://qc.example/x"]
    # A record with no list of the URIs it read: the database now cannot say
    # what extraction read then, so the hit is sent.
    assert _corpus_hit_run(_extraction_read(read=None)) == ["https://qc.example/x"]
    # The article was approved or rescored after the stage ran, so the stage
    # did not read it, although it matches the window predicate today.
    assert _corpus_hit_run(_extraction_read(read=["https://qc.example/other"])) == ["https://qc.example/x"]
    # The hit sat in a batch that failed.
    assert _corpus_hit_run(_extraction_read(failed=["https://qc.example/x"])) == ["https://qc.example/x"]
    # The stage recorded an error for the topic.
    rec = _extraction_read()
    rec[TOPIC]["error"] = "no assessment"
    assert _corpus_hit_run(rec) == ["https://qc.example/x"]


def test_readable_reject_of_the_own_topic_is_still_extracted():
    # The site's readable predicate can pass a filtered_relevance reject, but
    # full extraction leaves it out, so the directed search must send it.
    corpus = [article("https://qc.example/r", "Quantum Computing", "IBM pauses quantum pilot",
                      status="filtered_relevance", readable=True),
              article("https://qc.example/low", "Quantum Computing", "IBM pauses quantum work", alignment=0.2)]
    store = FakeStore(corpus=corpus, topic_counts={"Quantum Computing": 2})
    spy = ExtractSpy()
    ctx = make_ctx(store, only(stored_ann=wes.provider_stored_ann), jev_by_title({"IBM": "supports"}), extract=spy)
    out = run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    sent = {a["uri"] for c in spy.calls for a in c["articles"]}
    assert sent == {"https://qc.example/r", "https://qc.example/low"}
    assert out["handed_to_extraction"][TOPIC]["already_in_corpus"] == 0


# ---------------------------------------------------------------------------
# Acceptance 4: a counter-query hit can carry any of the four labels
# ---------------------------------------------------------------------------

def test_counter_query_result_can_be_supporting_challenging_neutral_or_irrelevant():
    titles = {"https://a.example/1": "IBM keeps HPC budget", "https://a.example/2": "Bank runs quantum in production",
              "https://a.example/3": "Quantum conference held", "https://a.example/4": "Football results"}

    async def four(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [
            {"uri": u, "url": u, "title": t, "summary": t, "publication_date": "2026-10-02", "news_source": "a"}
            for u, t in titles.items()], executed_query=q)

    store = FakeStore()
    spy = ExtractSpy()
    labels = {"HPC budget": "supports", "production": "challenges", "conference": "neutral", "Football": "irrelevant"}
    ctx = make_ctx(store, only(newsfirehose=four), jev_by_title(labels), extract=spy,
                   budget={"newsfirehose": 1})
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([CHALLENGE])}}))

    row = next(r for r in store.ledger if r["provider"] == "newsfirehose" and r["state"] == "succeeded")
    assert row["intent"] == "challenge"
    assert row["details"]["screen"] == {"supports": 1, "challenges": 1, "neutral": 1, "irrelevant": 1}
    assert row["admitted_n"] == 2 and row["rejected_n"] == 2
    assert row["results_n"] == row["admitted_n"] + row["rejected_n"]  # the funnel adds up
    assert row["details"]["rejected_reasons"] == {"screened_neutral": 1, "screened_irrelevant": 1}
    # The intent is provenance only: a hit from a challenge query screened as supporting stays supporting.
    sup = store.admissions[(TOPIC, "https://a.example/1")]["retrieval"]
    assert sup["intent"] == "challenge" and sup["screen"] == "supports"
    # Nothing handed to extraction carries a stance taken from the query.
    for c in spy.calls:
        for a in c["articles"]:
            assert not {"stance", "direction", "intent"} & set(a)


def test_screen_question_judges_relative_to_the_claim_not_the_query():
    crit = wes.screen_questions()["bearing"]["criteria"]
    assert set(crit) == set(wes.SCREEN_LABELS)
    assert "not what the search was looking for" in wes.screen_questions()["bearing"]["instructions"]


# ---------------------------------------------------------------------------
# Acceptance 9: retrospective label; publication date kept apart from search time
# ---------------------------------------------------------------------------

def test_retrospective_label_and_publication_date_kept_apart():
    async def dated(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [
            {"uri": "https://n.example/after", "title": "IBM pauses pilot", "publication_date": "2026-10-20"},
            {"uri": "https://n.example/before", "title": "IBM pauses pilot", "publication_date": "2026-09-01"},
            {"uri": "https://n.example/in", "title": "IBM pauses pilot", "publication_date": "2026-09-30T08:00:00Z"},
            {"uri": "https://n.example/nodate", "title": "IBM pauses pilot", "publication_date": None},
        ], executed_query=q)

    store = FakeStore()
    ctx = make_ctx(store, only(newsfirehose=dated), jev_by_title({"IBM": "supports"}), extract=ExtractSpy(),
                   budget={"newsfirehose": 1})
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))

    row = next(r for r in store.ledger if r["provider"] == "newsfirehose" and r["state"] == "succeeded")
    assert row["details"]["rejected_reasons"] == {"published_after_as_of": 1, "published_before_window": 1,
                                                  "no_publication_date": 1}
    assert list(store.admissions) == [(TOPIC, "https://n.example/in")]
    r = store.admissions[(TOPIC, "https://n.example/in")]["retrieval"]
    assert r["retrospective"] is True and r["kind"] == "directed_search"
    assert r["publication_date"] == "2026-09-30T08:00:00Z"
    assert r["retrieved_at"][:10] != "2026-09-30" and r["window"] == {"start": "2026-09-21", "as_of": "2026-10-17"}
    # An outside hit keeps its own text and date for a later extraction re-run.
    assert r["article"]["publication_date"] == "2026-09-30T08:00:00Z"
    assert all(x["retrospective"] is True for x in store.ledger)
    cov = wes.scenario_coverage(protocol([SUPPORT]), store.ledger)
    assert cov["retrospective"] is True and cov["label"].startswith("Retrospective search")
    assert "2026-09-21" in cov["label"] and "2026-10-17" in cov["label"]


def test_web_page_dates_come_from_the_url_or_a_structured_date_only():
    assert wes.guess_publication_date("https://x.com/2026/10/03/ibm-news", "") == "2026-10-03"
    assert wes.guess_publication_date(
        "https://x.com/news", '<script type="application/ld+json">{"datePublished": "2026-10-05T09:00"}') \
        == "2026-10-05"
    assert wes.guess_publication_date(
        "https://x.com/news", '<meta property="article:published_time" content="2026-10-07T08:00:00Z">') \
        == "2026-10-07"
    assert wes.guess_publication_date("https://x.com/news", "no date here") is None
    # A date in the body text is not the publication date: a 2024 vendor
    # page that names an in-window date must not read as published then.
    assert wes.guess_publication_date("https://vendor.com/product",
                                      "GA by 1 November 2026. Published 3 March 2024") is None
    assert wes.guess_publication_date("https://x.com/news", "Press release. October 5, 2026. IBM") is None


# ---------------------------------------------------------------------------
# Jev: fail open, recorded; cached by content
# ---------------------------------------------------------------------------

def test_an_unscreened_hit_is_never_admitted_and_its_query_is_retried():
    """A single Jev failure, well below the outage rule: the hit is not
    admitted, the row is failed, round 2 retries it, and a later screen
    admits it. Nothing reaches extraction unscreened."""
    async def one(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [{"uri": "https://n.example/1", "title": "IBM pauses pilot",
                                                 "publication_date": "2026-10-01"}], executed_query=q)
    answers = iter([None] + [{"answers": {"bearing": {"choice": "supports", "probabilities": {"supports": 0.9}}}}] * 20)
    store = FakeStore()
    spy = ExtractSpy()
    ctx = make_ctx(store, only(newsfirehose=one), lambda s, q, u: next(answers), extract=spy,
                   budget={"newsfirehose": 1})
    out = run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    first = store.ledger[[r["provider"] for r in store.ledger].index("newsfirehose")]
    assert first["state"] == "failed" and first["admitted_n"] == 0
    assert first["details"]["screen"] == {"unscreened": 1}
    assert first["details"]["rejected_reasons"] == {"unscreened_jev_error": 1}
    assert first["details"]["unscreened_not_admitted_n"] == 1 and first["details"]["jev_errors"]
    retry = next(r for r in store.ledger if r.get("fallback_of") == first["id"])
    assert retry["state"] == "succeeded" and retry["admitted_n"] == 1
    adm = store.admissions[(TOPIC, "https://n.example/1")]
    assert adm["reason"] == "directed_search:supports" and adm["retrieval"]["screen_error"] is None
    assert out["unscreened_open"] == 0


def test_hits_still_unscreened_after_both_rounds_fail_the_retrieval_stage(monkeypatch):
    async def one(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [{"uri": "https://n.example/1", "title": "IBM pauses pilot",
                                                 "publication_date": "2026-10-01"}], executed_query=q)
    store = FakeStore()
    p = protocol([SUPPORT])
    store.protocol_rows = _stored_protocol_rows(p)
    monkeypatch.setattr(wes, "DEFAULT_PROVIDERS", only(newsfirehose=one))
    monkeypatch.setattr(wes, "_jev_system_one", lambda s, q, u: None)
    monkeypatch.setattr(wes, "_default_extract", ExtractSpy())
    monkeypatch.setenv("WILEY_EVIDENCE_RETRY_PAUSE_S", "0")
    with pytest.raises(RuntimeError, match="could not be screened by Jev"):
        run(wes._stage_retrieval("quarterly", "Q4 2026", None, store, run_id="r1",
                                 budget={"newsfirehose": 1}))
    assert store.admissions == {}
    cov = wes.scenario_coverage(p, store.ledger)
    assert cov["status"] == "incomplete" and any("Jev screening failed on them" in x for x in cov["reasons"])


def test_jev_answers_are_cached_so_a_second_query_asks_nothing_new():
    async def same_hit(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [{"uri": "https://n.example/1", "title": "IBM pauses pilot",
                                                 "publication_date": "2026-10-01"}], executed_query=q)
    calls = []
    store = FakeStore()
    ctx = make_ctx(store, only(newsfirehose=same_hit), jev_by_title({"IBM": "supports"}, calls=calls),
                   extract=ExtractSpy(), budget={"newsfirehose": 3})
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    assert calls.count(wes.SCREEN_USE_CASE) == 1
    assert ctx.jev.hits == 2


# ---------------------------------------------------------------------------
# Stop rule and coverage states
# ---------------------------------------------------------------------------

def test_stop_rule_two_rounds_and_original_failure_kept():
    from app.collectors.base_collector import ProviderHTTPError

    async def limited(ctx, q, c, limit):
        raise ProviderHTTPError(429, "too many requests")
    store = FakeStore()
    ctx = make_ctx(store, only(newsfirehose=limited), jev_by_title({}), budget={"newsfirehose": None})
    res = run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    nf = [r for r in store.ledger if r["provider"] == "newsfirehose"]
    assert {r["state"] for r in nf} == {"rate_limited"}
    first = [r for r in nf if r["round"] == 1]
    second = [r for r in nf if r["round"] == 2]
    assert len(first) == len(second) == 3
    assert {r["fallback_of"] for r in second} == {r["id"] for r in first}
    assert res["rounds"] == 2


def test_coverage_states():
    p = protocol([SUPPORT, CHALLENGE])
    assert wes.scenario_coverage(p, [])["status"] == "not_run"

    def row(i, cid, intent, state, prov="stored_ann", fb=None):
        return {"id": i, "condition_id": cid, "intent": intent, "state": state, "provider": prov,
                "submitted_query": f"q{i}", "protocol_version": 1, "fallback_of": fb, "limit_n": 40,
                "admitted_n": 0, "details": {"run_id": "r"}}
    done = [row(1, "c1.s1", "support", "succeeded"), row(2, "c1.x1", "challenge", "zero_results"),
            row(3, "c1.x1", "challenge", "budget_exhausted", "thenewsapi")]
    cov = wes.scenario_coverage(p, done)
    # The only outside challenge query was refused for budget: incomplete, and said so.
    assert cov["status"] == "incomplete" and cov["conditions_searched"] == 2
    assert any("no outside news provider searched any challenge condition" in r for r in cov["reasons"])
    done = done + [row(4, "c1.x1", "challenge", "zero_results", "newsfirehose")]
    # No discovery search at all: the required lane is missing, and said so.
    cov = wes.scenario_coverage(p, done)
    assert cov["status"] == "incomplete"
    assert any("protocol has no discovery searches" in r for r in cov["reasons"])
    done = done + [row(8, "c1.d1", "discovery", "zero_results", "newsfirehose")]
    cov = wes.scenario_coverage(p, done)
    assert cov["status"] == "executed_with_limits" and cov["conditions_searched"] == 2
    assert cov["by_intent"]["challenge"]["conditions"] == 1
    # The challenge side was never searched: only its budget ran out.
    half = [row(1, "c1.s1", "support", "succeeded"), row(3, "c1.x1", "challenge", "budget_exhausted")]
    cov = wes.scenario_coverage(p, half)
    assert cov["status"] == "incomplete" and "c1.x1 never searched" in cov["reasons"]
    # A timeout retried successfully no longer holds the scenario back.
    retried = done + [row(4, "c1.s1", "support", "timeout", "newsfirehose"),
                      row(5, "c1.s1", "support", "succeeded", "newsfirehose", fb=4)]
    assert wes.scenario_coverage(p, retried)["status"] == "executed_with_limits"
    assert wes.scenario_coverage(protocol([SUPPORT]), done[:1])["status"] == "incomplete"


def test_coverage_by_scenario_writes_payload_section_from_newest_run():
    store = FakeStore()
    # Stamped by the current prompts; an unstamped protocol reads stale.
    store.protocol_rows.append({"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 1, "id": 1,
                                "protocol": {**protocol([SUPPORT, CHALLENGE]), "prompts": wes.prompt_stamp()},
                                "check_result": None})
    base = {"topic": TOPIC, "scenario_key": "nisq", "condition_id": "c1.s1", "intent": "support",
            "provider": "stored_ann", "submitted_query": "q", "protocol_version": 1, "fallback_of": None,
            "limit_n": 40, "admitted_n": 0}
    # The challenge side searched an outside provider (stored-only reads incomplete).
    ch = {**base, "condition_id": "c1.x1", "intent": "challenge", "provider": "newsfirehose"}
    store.ledger = [{**base, "id": 1, "state": "timeout", "details": {"run_id": "old"}},
                    {**ch, "id": 2, "state": "timeout", "details": {"run_id": "old"}},
                    {**base, "id": 3, "state": "succeeded", "details": {"run_id": "new"}},
                    {**ch, "id": 4, "state": "zero_results", "details": {"run_id": "new"}},
                    {**ch, "id": 5, "condition_id": "c1.d1", "intent": "discovery", "state": "zero_results",
                     "details": {"run_id": "new"}}]
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)
    assert cov[TOPIC][SCEN]["status"] == "executed_with_limits"
    assert store.payload_sections["coverage"] == cov


# ---------------------------------------------------------------------------
# Protocols
# ---------------------------------------------------------------------------

RAW = {"claim": "NISQ limits keep enterprises on classical HPC.", "population": "large enterprises",
       "components": [{"claim": "Enterprises keep HPC spend", "deadline": "2025-2030"}, {"claim": "Quantum stays R&D"}],
       "conditions": [
           {"component": 0, "intent": "support", "text": "HPC budget kept", "observable": "o",
            "queries": ["a b", "c d", "e f", "g h", "i j", "k l"]},
           {"component": 0, "intent": "challenge", "text": "HPC cut for quantum", "observable": "o",
            "queries": ["x", "y", "z"]},
           {"component": 1, "intent": "support", "text": "Quantum team stays small", "observable": "o",
            "queries": ["p", "q", "r"]}],
       "outcome_vs_milestone": {"outcome": ["a"], "enabling_milestone": ["b"]},
       "source_topics": [{"topic": "University Grants & Science Infrastructure Impact", "reason": "lab funding"}]}


def test_protocol_ids_and_structural_problems():
    p = wes.normalise_protocol(RAW, topic=TOPIC, scenario_key="nisq", scenario_name=SCEN,
                               window={"start": "2026-09-21", "as_of": "2026-10-17"})
    assert [c["id"] for c in p["components"]] == ["c1", "c2"]
    assert [c["id"] for c in p["conditions"]] == ["c1.s1", "c1.x1", "c2.s1"]
    assert len(p["conditions"][0]["queries"]) == 5
    assert p["retrospective"] is True
    problems = wes.protocol_problems(p)
    assert "component c2 has no challenge condition" in problems
    no_window = wes.normalise_protocol(RAW, topic=TOPIC, scenario_key="n", scenario_name=SCEN, window={})
    assert any("window not frozen" in x for x in wes.protocol_problems(no_window))


def test_build_protocols_writes_checks_retries_and_freezes_window(monkeypatch):
    store = FakeStore(corpus=[article("https://g.example/1", "University Grants & Science Infrastructure Impact",
                                      "grant cut")],
                      topic_counts={"University Grants & Science Infrastructure Impact": 5})
    store._assessment = {
        "topic": TOPIC, "id": "a1", "run_id": None, "summary": {"forecast_generated_at": "2026-09-21T22:32:31"},
        "scenario_verdicts": [{"verdict_label": "Inconclusive", "scenario_title": "NISQ", "horizon_type": "h1",
                               "top_articles": {"deck_info": {"deck_key": "nisq", "deck_scenario_name": SCEN,
                                                              "minority_view": "hybrid workflows pay off",
                                                              "decision_fork": {"adverse": "errors stay high"}}}}]}
    calls = []

    async def agent(name, payload):
        calls.append((name, payload))
        if name == "wiley_evidence_protocol_agent":
            fixed = dict(RAW)
            if "checker_issues" in payload:
                fixed["conditions"] = RAW["conditions"] + [
                    {"component": 1, "intent": "challenge", "text": "Firm scales quantum team", "observable": "o",
                     "queries": ["u", "v", "w"]}]
            return fixed
        assert payload["proposed_source_topics"][0]["measured_overlap"] == 1
        verdict = "pass" if len([c for c in calls if c[0] == name]) > 1 else "revise"
        return {"verdict": verdict, "issues": [] if verdict == "pass" else [{"where": "c2", "problem": "x"}],
                "source_topics": [{"topic": "University Grants & Science Infrastructure Impact", "include": True,
                                   "reason": "covers lab funding"}]}

    out = run(wes.build_protocols("quarterly", "Q4 2026", as_of=date(2026, 10, 17), store=store,
                                  call_agent=agent, embed=lambda t: [0.0]))
    assert out == [{"topic": TOPIC, "scenario_name": SCEN, "status": "written", "version": 1, "check": "pass",
                    "open_issues": 0}]
    row = store.protocol_rows[0]
    assert row["check_result"]["attempts"] == 2
    assert wes.window_bounds(row["protocol"]) == (START, AS_OF)
    review = row["protocol"]["source_topics_review"]
    assert review["current"] == ["Quantum Computing"] and review["proposed"][0]["include"] is True
    # The contract shape: a list of the included sister topics, which builder 2's
    # extraction reads as extra source topics.
    assert row["protocol"]["source_topics"] == [
        {"topic": "University Grants & Science Infrastructure Impact", "reason": "covers lab funding"}]
    from app.services.wiley_event_extraction import _protocol_source_topics
    assert _protocol_source_topics({SCEN: row["protocol"]}) == ["University Grants & Science Infrastructure Impact"]
    # The writer saw the overlay's minority view and adverse branch.
    first = calls[0][1]
    assert first["overlay"]["minority_view"] and first["overlay"]["decision_fork"]["adverse"]
    # A second build keeps the frozen protocol.
    again = run(wes.build_protocols("quarterly", "Q4 2026", store=store, call_agent=agent, embed=lambda t: [0.0]))
    assert again[0]["status"] == "kept" and len(store.protocol_rows) == 1
    lp = wes.latest_protocols("quarterly", "Q4 2026", store=store)
    assert lp[TOPIC][SCEN]["version"] == 1


# ---------------------------------------------------------------------------
# Step 4.5: source check
# ---------------------------------------------------------------------------

def test_source_check_holds_contradicted_events_but_not_hand_set_flags():
    long_text = "IBM said it would continue its quantum pilot and expand it next year. " * 10
    store = FakeStore(corpus=[article("https://s.example/1", "Quantum Computing", "IBM", text=long_text),
                              article("https://s.example/2", "Quantum Computing", "IBM", text="short")])
    base = {"actor": "IBM", "action": "paused", "subject": "quantum pilot", "requires_review": False,
            "origin": "auto", "retrieval": {"run_id": "run1"}}
    store.events = [{**base, "id": 1, "source_urls": ["https://s.example/1"], "retrieval": {"run_id": "run1"}},
                    {**base, "id": 2, "source_urls": ["https://s.example/1"], "edited_by": "hand: oliver",
                     "hand_fields": ["requires_review"], "retrieval": {"run_id": "run1"}},
                    {**base, "id": 3, "source_urls": ["https://s.example/2"], "retrieval": {"run_id": "run1"}},
                    # Only the editor's own stamp, which it puts on every edit:
                    # it does not make the review flag hand-set.
                    {**base, "id": 4, "source_urls": ["https://s.example/1"], "edited_by": "hand: editor",
                     "retrieval": {"run_id": "run1"}},
                    {**base, "id": 5, "source_urls": ["https://s.example/1"], "origin": "manual",
                     "retrieval": {"run_id": "run1"}},
                    # A review-round note: Builder 2's hand_field_set covers
                    # requires_review, so the check leaves the flag alone.
                    {**base, "id": 6, "source_urls": ["https://s.example/1"],
                     "edited_by": "hand (eleventh review, 17 Oct 2026): reworded from the release",
                     "retrieval": {"run_id": "run1"}}]
    ctx = make_ctx(store, only(), jev_by_title({}, source_relation="contradicts"))
    res = run(wes.source_check_new_events(ctx))
    e1, e2, e3, e4, e5, e6 = store.events
    assert e1["requires_review"] is True and e1["retrieval"]["source_check"]["relation"] == "contradicts"
    assert e2["requires_review"] is False and "hand-set" in e2["retrieval"]["source_check"]["note"]
    # Too little source text is recorded, not held (plan 4.5 holds on two relations only).
    assert e3["requires_review"] is False and e3["retrieval"]["source_check"]["reason"] == "source_text_too_short"
    assert e4["requires_review"] is True and "note" not in e4["retrieval"]["source_check"]
    assert e5["requires_review"] is False and "hand-set" in e5["retrieval"]["source_check"]["note"]
    assert e6["requires_review"] is False and "hand-set" in e6["retrieval"]["source_check"]["note"]
    assert res["checked"] == 6 and res["held"] == 2 and res["hand_set_noted"] == 3
    # A second pass over unchanged text asks Jev nothing, and the hold
    # re-apply path leaves the review-noted row alone too.
    # Checks with a relation are not repeated; the too-short one is looked at again.
    again = run(wes.source_check_new_events(ctx))
    assert again["checked"] == 1 and again["skipped_unchanged"] == 5 and again["hold_reapplied"] == 0
    assert e6["requires_review"] is False


def test_event_claim_text():
    assert wes.event_claim({"actor": "IBM", "action": "raised", "subject": "funding", "magnitude_value": 2.5,
                            "magnitude_unit": "USD bn"}) == "IBM raised funding (2.5 USD bn)"
    assert wes.event_claim({"actor": "NIH", "action": "cut", "subject": "grants"}) == "NIH cut grants"


# ---------------------------------------------------------------------------
# Job runner
# ---------------------------------------------------------------------------

def test_job_runner_checkpoints_stops_on_failure_and_resumes():
    store = FakeStore()
    ran = []
    flaky = {"fail": True}

    def stage(name):
        def fn(cadence, period, topics, store, **kw):
            ran.append((name, kw["run_id"]))
            if name == "extraction" and flaky["fail"]:
                raise RuntimeError("encoder down")
            return {"ok": name}
        return fn

    fns = {s: stage(s) for s in wes.STAGES}
    st = run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert [n for n, _ in ran] == ["protocols", "embed_rejects", "extraction"]
    assert st["stages"]["extraction"]["status"] == "failed" and "encoder down" in st["stages"]["extraction"]["error"]
    assert "retrieval" not in st["stages"]
    # None: each search is labelled by when it ran (is_retrospective).
    assert store.payload_sections["evidence_run"]["retrospective"] is None
    run_id = st["run_id"]

    flaky["fail"] = False
    ran.clear()
    st = run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert [n for n, _ in ran] == ["extraction", "retrieval", "judges", "coverage"]
    assert {r for _, r in ran} == {run_id} and st["run_id"] == run_id
    assert all(s["status"] == "done" for s in st["stages"].values())
    assert st["stages"]["extraction"]["attempts"] == 2

    ran.clear()
    run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert ran == []
    run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns, stages=["coverage"], force=True))
    assert [n for n, _ in ran] == ["coverage"]
    with pytest.raises(ValueError):
        run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns, stages=["nope"]))


def test_judges_stage_runs_every_judge_and_fails_if_any_failed(monkeypatch):
    from app.services import wiley_event_extraction as wee
    seen = []

    async def ok(cadence, period, topics=None, **kw):
        seen.append("ok")
        return {"n": 1}

    async def boom(cadence, period, topics=None, **kw):
        seen.append("boom")
        raise RuntimeError("Jev unavailable")
    monkeypatch.setattr(wee, "reconcile_events_for_bundle", boom)
    monkeypatch.setattr(wee, "judge_event_links_for_bundle", ok)
    monkeypatch.setattr(wee, "judge_event_window_for_bundle", ok)
    monkeypatch.setattr(wee, "judge_event_precedence_for_bundle", ok)
    monkeypatch.setattr(wee, "decide_duplicates_for_bundle", ok)
    monkeypatch.setenv("WILEY_PRECEDENCE_APPLY", "1")
    with pytest.raises(RuntimeError, match="reconcile"):
        run(wes._stage_judges("quarterly", "Q4 2026", None, FakeStore()))
    # The duplicate decider runs between reconcile and links.
    assert seen == ["boom", "ok", "ok", "ok", "ok"]


def test_judge_that_returns_its_error_fails_the_stage(monkeypatch):
    from app.services import wiley_event_extraction as wee

    async def ok(cadence, period, topics=None, **kw):
        return {"Quantum Advantage": {"merged": 0}}

    async def soft(cadence, period, topics=None, **kw):
        # Builder 2's judges catch per topic and return the error.
        return {"Quantum Advantage": {"error": "Jev unavailable: timeout"}}
    for name in ("judge_event_links_for_bundle", "judge_event_window_for_bundle",
                 "judge_event_precedence_for_bundle", "decide_duplicates_for_bundle"):
        monkeypatch.setattr(wee, name, ok)
    monkeypatch.setattr(wee, "reconcile_events_for_bundle", soft)
    with pytest.raises(RuntimeError, match="reconcile"):
        run(wes._stage_judges("quarterly", "Q4 2026", None, FakeStore()))


def test_extraction_stage_fails_on_errors_returned_as_data(monkeypatch):
    from app.services import wiley_event_extraction as wee
    good_cov = {"approved_in_window": 10, "admitted": 2, "read": 12, "batches_total": 1, "batches_failed": 0}
    results = {
        # Two admitted outside hits that never reached the extractor.
        "dropped": {"extraction": {TOPIC: {**good_cov, "read": 10}}, "stages": {}},
        "batch": {"extraction": {TOPIC: {**good_cov, "batches_failed": 1}}, "stages": {}},
        "error": {"extraction": {TOPIC: {"error": "evidence window not frozen", "read": 0}}, "stages": {}},
        "short": {"extraction": {TOPIC: {**good_cov, "read": 7}}, "stages": {}},
        "judge": {"extraction": {TOPIC: good_cov}, "stages": {"links": {"status": "failed", "error": "x"}}},
    }
    for kind, res in results.items():
        async def fake(*, cadence, period_label, topics=None, protocols=None, _res=res, **kw):
            return _res
        monkeypatch.setattr(wee, "run_event_extraction", fake)
        with pytest.raises(RuntimeError, match="extraction incomplete"):
            run(wes._stage_extraction("quarterly", "Q4 2026", None, FakeStore()))

    async def fine(*, cadence, period_label, topics=None, protocols=None, **kw):
        return {"extraction": {TOPIC: good_cov}, "stages": {"links": {"status": "ok"}}}
    monkeypatch.setattr(wee, "run_event_extraction", fine)
    assert run(wes._stage_extraction("quarterly", "Q4 2026", None, FakeStore()))["extraction"][TOPIC]["read"] == 12


# ---------------------------------------------------------------------------
# Providers and pure helpers
# ---------------------------------------------------------------------------

def test_provider_errors_map_to_distinct_states():
    from app.collectors.base_collector import ProviderHTTPError
    assert wes.state_for_error(asyncio.TimeoutError())[0] == "timeout"
    assert wes.state_for_error(ProviderHTTPError(429, "slow down"))[0] == "rate_limited"
    assert wes.state_for_error(ProviderHTTPError(500, "oops"))[0] == "failed"
    assert wes.state_for_brightdata_error("Bright Data search returned no results") == "zero_results"
    assert wes.state_for_brightdata_error("this research run's Bright Data budget is spent") == "budget_exhausted"
    assert wes.state_for_brightdata_error("daily Bright Data web budget spent") == "rate_limited"
    assert wes.state_for_brightdata_error("search_engine timed out after 45s") == "timeout"


def test_thenewsapi_plan_tier_is_recorded(monkeypatch):
    from app.collectors import thenewsapi_collector as tna
    from app.collectors.contracts import CollectionResult

    class Fake:
        def __init__(self):
            pass

        async def collect(self, query, topic, **kw):
            items = [{"url": f"https://t.example/{i}", "title": "t", "published_date": "2026-10-01"} for i in range(3)]
            return CollectionResult.ok(items, diagnostics={"total_results": 57})
    monkeypatch.setattr(tna, "TheNewsAPICollector", Fake)
    monkeypatch.delenv("THENEWSAPI_PLAN_TIER", raising=False)
    ctx = make_ctx(FakeStore(), {}, jev_by_title({}))
    ctx.start, ctx.as_of, ctx.current_topic = START, AS_OF, TOPIC
    res = run(wes.provider_thenewsapi(ctx, "quantum pilot", CHALLENGE, 10))
    assert res.state == "succeeded" and len(res.items) == 3
    assert res.details["plan_tier"] == "serves 3 per request" and res.details["total_results"] == 57


def test_thenewsapi_failure_states(monkeypatch):
    from app.collectors import thenewsapi_collector as tna
    from app.collectors.contracts import CollectionResult

    class Fake:
        async def collect(self, query, topic, **kw):
            return CollectionResult.failure("quota_exhausted", "HTTP 429", retryable=True)
    monkeypatch.setattr(tna, "TheNewsAPICollector", Fake)
    ctx = make_ctx(FakeStore(), {}, jev_by_title({}))
    ctx.start, ctx.as_of = START, AS_OF
    assert run(wes.provider_thenewsapi(ctx, "q", CHALLENGE, 10)).state == "rate_limited"


def test_quota_gives_every_topic_a_minimum_then_splits_by_size():
    q = wes.allocate_quota({"big": 9000, "mid": 900, "tiny": 3}, 40)
    assert q["tiny"] >= 1 and q["big"] > q["mid"] >= 1 and sum(q.values()) <= 40
    assert wes.allocate_quota({"a": 2}, 40) == {"a": 2}
    assert wes.allocate_quota({}, 40) == {}


def test_ilike_terms_keep_acronyms_and_drop_common_words():
    # The acronym is the actor: it is kept ahead of longer common words.
    assert wes.ilike_terms("NIH cuts university grants") == ["NIH", "university", "grants"]
    assert wes.ilike_terms("IBM logical qubit roadmap")[0] == "IBM"
    assert "NIH" in wes.ilike_terms("NIH grant freeze")
    assert wes.ilike_terms("the and for") == []
    assert wes.matches_terms("NIH freezes grants", ["NIH", "grants"]) and not wes.matches_terms("nihilism", ["NIH"])


def test_matches_terms_allows_inflected_endings():
    # A plural or past tense is the same word; the SQL fetch already matched it.
    assert wes.matches_terms("IBM unveils logical qubits on new roadmap", ["logical", "qubit"])
    assert wes.matches_terms("Agency mandated open access", ["mandate"])
    assert wes.matches_terms("Funders are freezing grants", ["freeze"])
    assert wes.matches_terms("New mandates announced", ["mandate"])
    assert not wes.matches_terms("qubitization explained", ["qubit"])
    assert not wes.matches_terms("IBMS", ["IBM"])


def test_query_plan_round_robin_spreads_budget_over_conditions():
    other = {**CHALLENGE, "id": "c1.x2", "queries": ["m", "n"]}
    plan = wes._query_plan(protocol([CHALLENGE, other, SUPPORT]), "challenge")
    assert [(c["id"], q) for c, q in plan][:2] == [("c1.x1", CHALLENGE["queries"][0]), ("c1.x2", "m")]


class _Facade:
    def __init__(self):
        self.sql = []

    def _fetchall_with_rollback(self, stmt, params=None, mappings=False):
        self.sql.append((str(stmt), params))
        return []

    def _fetchone_with_rollback(self, stmt, params=None, mappings=False):
        self.sql.append((str(stmt), params))
        return None


def test_stored_search_sql_uses_the_shared_window_and_includes_rejects():
    from app.services.wiley_evidence_window import window_clause

    class Db:
        facade = _Facade()
    s = wes.DbStore(Db())
    s._readable = "(a.ingest_status IN ('approved', 'manual'))"
    s.ann([0.1, 0.2], {"Quantum Computing": 3}, START, AS_OF)
    sql, params = Db.facade.sql[-1]
    assert window_clause("a.publication_date") in sql
    where = sql.split("WHERE", 1)[1].split(") SELECT")[0]
    assert "ingest_status" not in where  # rejects are searched
    assert params["win_start"] == START and params["win_end"] == AS_OF
    # The index-friendly text range runs alongside the shared clause, never instead of it.
    assert params["win_lo_txt"] == "2026-09-21" and params["win_hi_txt"] == "2026-10-18"
    s.keyword(["NIH", "grants"], START, AS_OF, 10)
    sql, params = Db.facade.sql[-1]
    assert window_clause("a.publication_date") in sql and "ILIKE" in sql
    assert "ingest_status IN" not in sql.split("WHERE", 1)[1]


# ---------------------------------------------------------------------------
# Added 18 Oct 2026: checks against the real collectors and the other builders
# ---------------------------------------------------------------------------

def test_brightdata_unreadable_answer_is_a_failure_not_an_empty_search():
    # brightdata_web says "returned no readable results" for an answer it could not parse.
    assert wes.state_for_brightdata_error("Bright Data search returned no readable results") == "failed"
    assert wes.state_for_brightdata_error("Bright Data search returned no results") == "zero_results"
    assert wes.state_for_brightdata_error("this research run's Bright Data budget is spent") == "budget_exhausted"
    assert wes.state_for_brightdata_error("daily Bright Data web budget spent (budget)") == "rate_limited"
    assert wes.state_for_brightdata_error("search_engine timed out after 60s") == "timeout"


def test_quota_hands_out_every_slot():
    # 20 topics of mixed sizes, as on wileytest: rounding down used to lose slots.
    counts = {f"t{i}": n for i, n in enumerate([9000, 4000, 2500, 900, 700, 400, 300, 250, 120, 90,
                                                 60, 40, 30, 20, 12, 9, 7, 5, 3, 2])}
    q = wes.allocate_quota(counts, 40)
    assert sum(q.values()) == 40 and all(v >= 1 for v in q.values())
    assert all(q[t] <= n for t, n in counts.items())


def test_period_source_check_covers_corpus_events_and_skips_unchanged():
    store = FakeStore(corpus=[article("https://qc.example/1", "Quantum Computing", "IBM pauses pilot",
                                      text="IBM paused its quantum pilot. " * 30)])
    store.events = [
        {"id": 1, "topic": TOPIC, "actor": "IBM", "action": "paused", "subject": "quantum pilot",
         "source_urls": ["https://qc.example/1"], "retrieval": None, "requires_review": False, "origin": "auto"},
        {"id": 2, "topic": TOPIC, "actor": "Acme", "action": "cut", "subject": "budget",
         "source_urls": ["https://gone.example/x"], "retrieval": None, "requires_review": False,
         "origin": "manual"},
    ]
    calls = []
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                      jev_call=jev_by_title({}, source_relation="says_nothing", calls=calls)))
    assert out["checked"] == 2
    # A corpus event (no retrieval before) is checked and held when the source says nothing.
    assert store.events[0]["requires_review"] is True
    assert store.events[0]["retrieval"]["source_check"]["relation"] == "says_nothing"
    # A row with no source text is recorded as a failed capture, not held.
    assert store.events[1]["requires_review"] is False
    assert store.events[1]["retrieval"]["source_check"]["verdict"] == "no_source_text"
    # Same text again: nothing is asked twice.
    n = len(calls)
    again = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                        jev_call=jev_by_title({}, calls=calls)))
    # Event 1 had a relation, so it is skipped. Event 2's text was too short to
    # check, so it is looked at again, which costs no Jev call.
    assert again["skipped_unchanged"] == 1 and again["checked"] == 1 and len(calls) == n


def test_embed_stage_writes_embeddings_not_just_counts(monkeypatch, tmp_path):
    store = FakeStore(topic_counts={"Quantum Computing": 5, "AI and Machine Learning": 9})
    store.protocol_rows.append({"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 1,
                                "id": 1, "protocol": protocol([SUPPORT])})
    seen = {}

    class P:
        returncode, stdout, stderr = 0, "ok", ""

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        path = cmd[cmd.index("--json") + 1]
        with open(path, "w") as fh:
            fh.write('{"embedded_now": {"Quantum Computing": 4}, "failed_now": {}, "stopped_early": null}')
        return P()

    monkeypatch.setattr(wes.subprocess, "run", fake_run)
    monkeypatch.setattr(wes.os.path, "exists", lambda p: True)
    res = wes._stage_embed_rejects("quarterly", "Q4 2026", None, store)
    cmd = seen["cmd"]
    assert "--apply" in cmd and cmd[cmd.index("--start") + 1] == START.isoformat()
    assert cmd[cmd.index("--as-of") + 1] == AS_OF.isoformat()
    # Every topic in the window, not only the Wiley ones.
    assert set(cmd[cmd.index("--topics") + 1:]) == {"Quantum Computing", "AI and Machine Learning"}
    assert res["windows"][0]["embedded_now"] == 4


def test_retrieval_stage_fails_without_protocols_and_checks_the_period(monkeypatch):
    store = FakeStore()
    with pytest.raises(RuntimeError):
        run(wes._stage_retrieval("quarterly", "Q4 2026", None, store, run_id="r"))

    async def fake_retrieval(*a, **k):
        return {"run_id": "r", "by_state": {}}

    async def fake_period(c, p, topics, store=None):
        return {"checked": 3}

    monkeypatch.setattr(wes, "run_directed_retrieval", fake_retrieval)
    monkeypatch.setattr(wes, "source_check_period", fake_period)
    res = run(wes._stage_retrieval("quarterly", "Q4 2026", None, store, run_id="r"))
    assert res["source_check_period"] == {"checked": 3}


def test_thenewsapi_quota_pause_is_rate_limited_and_says_why(monkeypatch):
    from app.collectors.contracts import CollectionResult

    class C:
        def __init__(self):
            pass

        async def collect(self, *a, **k):
            res = CollectionResult.quota_exhausted("thenewsapi", None, message="thenewsapi: period budget spent")
            res.diagnostics["quota_reason"] = "budget"
            return res

    import app.collectors.thenewsapi_collector as tn
    monkeypatch.setattr(tn, "TheNewsAPICollector", C)
    ctx = make_ctx(FakeStore(), only(), jev_by_title({}))
    ctx.start, ctx.as_of = START, AS_OF
    res = run(wes.provider_thenewsapi(ctx, "quantum pilot", SUPPORT, 10))
    assert res.state == "rate_limited" and res.items == []
    assert res.details["quota_reason"] == "budget"


def test_old_dict_shaped_source_topics_are_read_as_the_list():
    old = {"source_topics": {"current": ["Quantum Computing"], "overlap_measured": {},
                             "proposed": [{"topic": "Grants", "reason": "r", "include": True},
                                          {"topic": "Sport", "reason": "r", "include": False}]}}
    p = wes.upgrade_source_topics(dict(old))
    assert p["source_topics"] == [{"topic": "Grants", "reason": "r"}]
    from app.services.wiley_event_extraction import _protocol_source_topics
    assert _protocol_source_topics({"s": p}) == ["Grants"]


def test_source_check_hold_survives_a_merge_and_is_put_back():
    from app.services import wiley_event_extraction as wee
    store = FakeStore(corpus=[article("https://qc.example/1", "Quantum Computing", "IBM pauses pilot",
                                      text="IBM paused its quantum pilot. " * 30)])
    store.events = [{"id": 1, "topic": TOPIC, "actor": "IBM", "action": "expanded", "subject": "quantum pilot",
                     "source_urls": ["https://qc.example/1"], "retrieval": None, "requires_review": False,
                     "origin": "auto", "hand_fields": []}]
    calls = []
    run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                jev_call=jev_by_title({}, source_relation="contradicts", calls=calls)))
    held = store.events[0]
    assert held["requires_review"] is True and held["retrieval"]["source_check"]["verdict"] == "contradicts"
    # Builder 2's merge reads the verdict, so a re-extraction keeps the hold.
    merged = wee.merge_event_fields(held, {"source_urls": ["https://qc.example/2"], "requires_review": False})
    assert merged["requires_review"] is True
    # If some other path clears the flag, the next check puts it back without asking Jev.
    held["requires_review"] = False
    n = len(calls)
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                      jev_call=jev_by_title({}, calls=calls)))
    assert out["hold_reapplied"] == 1 and held["requires_review"] is True and len(calls) == n


def test_failed_source_check_is_tried_again():
    store = FakeStore(corpus=[article("https://qc.example/1", "Quantum Computing", "IBM pauses pilot",
                                      text="IBM paused its quantum pilot. " * 30)])
    store.events = [{"id": 1, "topic": TOPIC, "actor": "IBM", "action": "paused", "subject": "quantum pilot",
                     "source_urls": ["https://qc.example/1"], "retrieval": None, "requires_review": False,
                     "origin": "auto", "hand_fields": []}]
    run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store, jev_call=lambda *a: None))
    sc = store.events[0]["retrieval"]["source_check"]
    assert sc["reason"] == "check_failed" and store.events[0]["requires_review"] is True
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                      jev_call=jev_by_title({}, source_relation="supports")))
    assert out["checked"] == 1
    assert store.events[0]["retrieval"]["source_check"]["relation"] == "supports"


# ---------------------------------------------------------------------------
# 18 Oct verifier fixes: budget, coverage reasons, chunks, Jev outage
# ---------------------------------------------------------------------------

def _six_conditions():
    out = []
    for i in range(3):
        for intent, tag in (("support", "s"), ("challenge", "x")):
            out.append({"id": f"c1.{tag}{i + 1}", "component_id": "c1", "intent": intent, "text": f"{intent} {i}",
                        "observable": "o", "queries": [f"{intent} q{i} a", f"{intent} q{i} b", f"{intent} q{i} c"]})
    return out


def test_round_one_timeouts_do_not_spend_the_budget_or_read_as_complete():
    calls = {"n": 0}

    async def slow(ctx, q, c, limit):
        calls["n"] += 1
        raise asyncio.TimeoutError()

    store = FakeStore()
    p = protocol(_six_conditions())
    ctx = make_ctx(store, only(newsfirehose=slow), jev_by_title({}), extract=ExtractSpy(), budget={"newsfirehose": 8})
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: p}}))
    nf = [r for r in store.ledger if r["provider"] == "newsfirehose"]
    # The budget is 8 per intent, but a timeout is refunded, so all 9 queries per
    # intent go out in round 1, and round 2 retries every one of them.
    r1 = [r for r in nf if r["round"] == 1]
    assert sum(1 for r in r1 if r["state"] == "timeout") == 18
    retries = [r for r in nf if r["round"] == 2 and r["fallback_of"]]
    assert len(retries) == 18 and all(r["state"] == "timeout" for r in retries)
    cov = wes.scenario_coverage(p, store.ledger)
    assert cov["status"] == "incomplete" and any("timeout" in x for x in cov["reasons"])


def test_coverage_rows_keep_supplemental_rows_when_the_base_run_resumes_after_them():
    """A supplemental run written between two parts of the base run stays in coverage."""
    p = protocol([SUPPORT, CHALLENGE])

    def row(i, run, cond):
        return {"id": i, "condition_id": cond, "intent": "support", "provider": "stored_ann",
                "submitted_query": "q", "state": "succeeded", "round": 1, "fallback_of": None,
                "protocol_version": 1, "details": {"run_id": run}}
    rows = [row(1, "old", "c1.s1"), row(2, "base", "c1.s1"), row(3, "supp", "supp.1"),
            row(4, "base", "c1.x1"), row(5, "supp2", "supp.2")]
    assert [r["id"] for r in wes.coverage_rows(p, rows)] == [2, 3, 4, 5]


def test_unchecked_protocol_and_component_without_challenge_read_incomplete():
    rows = [{"id": 1, "condition_id": "c1.s1", "intent": "support", "provider": "stored_ann", "submitted_query": "q",
             "state": "succeeded", "round": 1, "fallback_of": None, "protocol_version": 1},
            {"id": 2, "condition_id": "c1.x1", "intent": "challenge", "provider": "newsfirehose",
             "submitted_query": "q", "state": "succeeded", "round": 1, "fallback_of": None, "protocol_version": 1},
            {"id": 3, "condition_id": "c1.d1", "intent": "discovery", "provider": "newsfirehose",
             "submitted_query": "d", "state": "zero_results", "round": 1, "fallback_of": None,
             "protocol_version": 1}]
    p = protocol([SUPPORT, CHALLENGE])
    assert wes.scenario_coverage(p, rows)["status"] == "executed_with_limits"
    revised = {**p, "check_result": {"verdict": "revise", "structural_issues": []}}
    cov = wes.scenario_coverage(revised, rows)
    assert cov["status"] == "incomplete" and "protocol checker verdict: revise" in cov["reasons"]
    # A second component with only a support condition.
    two = {**p, "components": p["components"] + [{"id": "c2", "claim": "y"}],
           "conditions": [SUPPORT, CHALLENGE, {**SUPPORT, "id": "c2.s1", "component_id": "c2"}]}
    rows2 = rows + [{**rows[0], "id": 3, "condition_id": "c2.s1"}]
    cov2 = wes.scenario_coverage(two, rows2)
    assert cov2["status"] == "incomplete" and "component c2 has no challenge condition" in cov2["reasons"]


def test_newsfirehose_partial_chunk_failure_is_recorded_as_failed(monkeypatch):
    import types
    sent = []

    class FakeNF:
        api_key = "k"

        @staticmethod
        def _normalize_query(q):
            return q

        @staticmethod
        def _split_query_terms(q, max_terms=8):
            terms = q.split(" OR ")
            return [" OR ".join(terms[i:i + 8]) for i in range(0, len(terms), 8)] if len(terms) > 8 else [q]

        async def search_articles(self, q, **kw):
            sent.append(q)
            if len(sent) == 2:
                raise RuntimeError("HTTP 500")
            return [{"url": f"https://n.example/{len(sent)}", "title": "t", "published_date": "2026-10-02"}]

    mod = types.SimpleNamespace(NewsFirehoseCollector=FakeNF)
    monkeypatch.setitem(sys.modules, "app.collectors.newsfirehose_collector", mod)
    ctx = make_ctx(FakeStore(), only(), jev_by_title({}))
    ctx.start, ctx.as_of = START, AS_OF
    q = " OR ".join(f"term{i}" for i in range(12))
    res = run(wes.provider_newsfirehose(ctx, q, SUPPORT, 20))
    assert len(sent) == 2
    assert res.state == "failed" and res.details["chunks_failed"] == 1 and res.details["chunks"] == 2
    assert len(res.items) == 1 and "1 of 2" in res.error


def test_jev_outage_stops_admitting_unscreened_hits(monkeypatch):
    monkeypatch.setattr(wes, "JEV_OUTAGE_MIN_FAILS", 3)

    async def many(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [
            {"uri": f"https://o.example/{q}/{i}", "url": f"https://o.example/{q}/{i}", "title": "t", "summary": "s",
             "publication_date": "2026-10-02", "news_source": "o"} for i in range(2)], executed_query=q)

    store = FakeStore()
    p = protocol([SUPPORT])
    ctx = make_ctx(store, only(newsfirehose=many), lambda *a: None, extract=ExtractSpy())
    out = run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: p}}))
    nf = sorted([r for r in store.ledger if r["provider"] == "newsfirehose"], key=lambda r: r["id"])
    # Nothing is admitted unscreened, before the outage or after it. The
    # first query's failures are below the rule; after three Jev counts as
    # down and no new query is sent.
    assert all(r["admitted_n"] == 0 and r["state"] == "failed" for r in nf)
    assert nf[0]["details"]["rejected_reasons"] == {"unscreened_jev_error": 2}
    assert all(r["details"]["jev_outage"] for r in nf[1:])
    assert out["jev_outage"] is True and store.admissions == {}
    cov = wes.scenario_coverage(p, store.ledger)
    assert cov["status"] == "incomplete" and any("Jev screening was down" in x for x in cov["reasons"])


def test_ledger_counts_events_that_merged_into_older_rows():
    store = FakeStore()
    store.events = [{"id": 7, "topic": TOPIC, "source_urls": ["https://old.example/1", "https://hit.example/1"],
                     "retrieval": {"kind": "corpus"}},
                    {"id": 8, "topic": "Other Topic", "source_urls": ["https://hit.example/1"], "retrieval": None}]
    store.ledger = [{"id": 1, "topic": TOPIC, "details": {"admitted_uris": ["https://hit.example/1"]}, "events_n": 0}]
    ctx = make_ctx(store, only(), jev_by_title({}))
    wes._attach_events_to_ledger(ctx, store.ledger)
    assert store.ledger[0]["events_n"] == 1 and store.ledger[0]["details"]["event_ids"] == [7]


# ---------------------------------------------------------------------------
# 19 Oct verifier fixes
# ---------------------------------------------------------------------------

def _checkable_events(n, *, requires_review=False):
    corpus = [article(f"https://qc.example/{i}", "Quantum Computing", "IBM pauses pilot",
                      text="IBM paused its quantum pilot. " * 30) for i in range(n)]
    events = [{"id": i + 1, "topic": TOPIC, "actor": "IBM", "action": "paused", "subject": f"quantum pilot {i}",
               "source_urls": [f"https://qc.example/{i}"], "retrieval": None, "requires_review": requires_review,
               "origin": "auto", "hand_fields": []} for i in range(n)]
    return corpus, events


def test_jev_outage_stops_the_source_check_and_a_passing_recheck_releases_the_hold(monkeypatch):
    monkeypatch.setattr(wes, "JEV_OUTAGE_MIN_FAILS", 3)
    corpus, events = _checkable_events(6)
    events[5]["requires_review"] = True  # flagged before, for another reason
    store = FakeStore(corpus=corpus)
    store.events = events
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store, jev_call=lambda *a: None))
    # The third failure counts as an outage and stops the check. The two
    # failures before it hold nothing: an outage leaves every row as it was.
    assert out["jev_outage"]["fails"] == 3 and out["jev_outage"]["not_checked"] == 6
    assert out["jev_outage"]["failed_checks_not_applied"] == 2
    assert [e["requires_review"] for e in events] == [False, False, False, False, False, True]
    assert all(e["retrieval"] is None for e in events)

    # Failures below the rule do hold their rows; a passing re-check releases them.
    monkeypatch.setattr(wes, "JEV_OUTAGE_MIN_FAILS", 20)
    flaky = _flaky_after(4, jev_by_title({}, source_relation="supports"))
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store, jev_call=flaky))
    assert "jev_outage" not in out and out["by_relation"] == {"supports": 4, "check_failed": 2}
    assert [e["requires_review"] for e in events] == [False, False, False, False, True, True]
    assert events[4]["retrieval"]["source_check"]["hold_set"] is True
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                      jev_call=jev_by_title({}, source_relation="supports")))
    assert "jev_outage" not in out and out["released"] == 1
    assert [e["requires_review"] for e in events] == [False, False, False, False, False, True]
    assert events[4]["retrieval"]["source_check"]["released"]["from"] == "check_failed"


def test_source_check_does_not_release_a_flag_it_did_not_set():
    corpus, events = _checkable_events(1, requires_review=True)
    store = FakeStore(corpus=corpus)
    store.events = events
    run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store, jev_call=lambda *a: None))
    assert events[0]["retrieval"]["source_check"]["hold_set"] is False
    run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                jev_call=jev_by_title({}, source_relation="supports")))
    assert events[0]["requires_review"] is True


def test_hand_set_row_keeps_its_flag_when_a_recheck_passes():
    corpus, events = _checkable_events(1)
    store = FakeStore(corpus=corpus)
    store.events = events
    run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store, jev_call=lambda *a: None))
    assert events[0]["requires_review"] is True
    # An editor then reviews the row and leaves the flag on.
    events[0]["hand_fields"] = ["requires_review"]
    run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                jev_call=jev_by_title({}, source_relation="supports")))
    assert events[0]["requires_review"] is True


def test_retrieval_stage_fails_on_a_source_check_outage(monkeypatch):
    async def fake_retrieval(*a, **k):
        return {"run_id": "r", "by_state": {}, "source_check": {"checked": 0}}

    async def fake_period(c, p, topics, store=None):
        return {"checked": 2, "jev_outage": {"tries": 20, "fails": 20, "not_checked": 200, "error": "HTTP 401"}}
    monkeypatch.setattr(wes, "run_directed_retrieval", fake_retrieval)
    monkeypatch.setattr(wes, "source_check_period", fake_period)
    with pytest.raises(RuntimeError, match="Jev outage.*200 events not checked"):
        run(wes._stage_retrieval("quarterly", "Q4 2026", None, FakeStore(), run_id="r"))


def test_store_finds_the_assessment_of_a_display_name_topic(monkeypatch):
    import app.services.forecast_assessment_service as fas
    import app.services.wiley_delivery_service as wds

    class Facade:
        def get_latest_forecast_assessment_by_topic(self, t):
            return {"topic": t, "id": 9} if t == "Scientific Publishers - General Monitoring" else None

    class Db:
        facade = Facade()
    monkeypatch.setattr(wds, "_all_topics_with_assessments",
                        lambda db: ["Quantum Computing", "Scientific Publishers - General Monitoring"])
    monkeypatch.setattr(fas, "_load_deck_overlay", lambda t: {"display_name": "Scientific Publishing"}
                        if t == "Scientific Publishers - General Monitoring" else {})
    a = wes.DbStore(Db()).assessment("Scientific Publishing")
    assert a == {"topic": "Scientific Publishers - General Monitoring", "id": 9}


def test_protocols_stage_fails_when_a_bundle_topic_has_no_scenarios():
    store = FakeStore()  # the assessment has no scenario verdicts
    with pytest.raises(RuntimeError, match="no_scenarios"):
        run(wes._stage_protocols("quarterly", "Q4 2026", None, store))


def test_resumed_run_counts_the_budget_as_an_unbroken_run():
    store = FakeStore()
    p = protocol([SUPPORT])
    store.protocol_rows.append({"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 1,
                                "id": 1, "protocol": p})
    for i, st in enumerate(["timeout", "rate_limited", "failed", "not_run", "budget_exhausted", "succeeded"]):
        store.ledger.append({"id": i + 1, "topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN,
                             "intent": "support", "provider": "newsfirehose", "condition_id": "c1.s1",
                             "submitted_query": f"q{i}", "state": st, "round": 1, "fallback_of": None,
                             "details": {"run_id": "r1"}})
    seen = {}

    async def spy(ctx, protocols, prior_rows=None):
        seen.update(ctx.spent)
        return {}
    orig = wes.retrieve_for_protocols
    wes.retrieve_for_protocols = spy
    try:
        run(wes.run_directed_retrieval("quarterly", "Q4 2026", run_id="r1", store=store, providers=only(),
                                       jev_call=lambda *a: None, embed=lambda t: [0.0], rerank=no_rerank,
                                       extract=ExtractSpy(), retry_pause_s=0))
    finally:
        wes.retrieve_for_protocols = orig
    # Only the call that came back spent budget, as within a run.
    assert seen == {(TOPIC, "nisq", "support", "newsfirehose"): 1}


def test_ledger_and_coverage_state_how_much_the_stored_searches_cut():
    corpus = [article(f"https://qc.example/{i}", "Quantum Computing", "IBM pauses pilot") for i in range(30)]
    store = FakeStore(corpus=corpus, topic_counts={"Quantum Computing": 30})
    ctx = make_ctx(store, only(stored_ann=wes.provider_stored_ann), jev_by_title({"IBM": "neutral"}),
                   extract=ExtractSpy())
    ctx.rerank = lambda text, cands: (cands, "unavailable")
    p = protocol([SUPPORT])
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: p}}))
    assert store.ann_global_k == wes.PROVIDER_LIMIT["stored_ann"]
    row = next(r for r in store.ledger if r["provider"] == "stored_ann")
    assert row["details"]["candidates_n"] == 30 and row["details"]["screened_n"] == wes.SCREEN_K
    assert row["results_n"] == wes.SCREEN_K
    cov = wes.scenario_coverage(p, store.ledger)
    # Three queries, plus the broadened one round 2 sends when nothing was admitted.
    assert any(f"only the top {wes.SCREEN_K}" in x and "48 of 120 candidates" in x for x in cov["limits"])
    assert any("reranker unavailable on 4 of 4" in x for x in cov["limits"])


def test_ilike_search_reranks_every_match_and_spreads_a_long_list_over_the_window():
    seen = {}

    class Facade(_Facade):
        def _fetchall_with_rollback(self, stmt, params=None, mappings=False):
            seen["sql"], seen["params"] = str(stmt), params
            # 900 matches; the SQL keeps every third by date (cap 300).
            return [{"uri": f"u{i}", "title": "NIH grants cut", "summary": "", "rn": i + 1, "total": 900,
                     "publication_date": f"2026-{9 + i // 450:02d}-{1 + i % 28:02d}"} for i in range(0, 900, 3)]

    class Db:
        facade = Facade()
    s = wes.DbStore(Db())
    s._readable = "true"
    got = s.keyword_search(["NIH", "grants"], START, AS_OF, 10)
    # Not cut to the limit, not the newest only: the rerank picks.
    assert len(got["rows"]) == 300 and got["truncated"] is True and got["total"] == 900
    assert "rn" not in got["rows"][0] and "total" not in got["rows"][0]
    assert seen["params"]["cap"] == wes.ILIKE_MAX_MATCHES
    assert "LIMIT" not in seen["sql"] and "% CEIL(total::numeric / :cap)" in seen["sql"]
    rows = [{"id": 1, "provider": "stored_ilike", "state": "succeeded", "condition_id": "c1.s1",
             "intent": "support", "submitted_query": "q", "details": {"truncated": True, "screen_k": 12,
                                                                     "candidates_n": 300, "screened_n": 12}}]
    cov = wes.scenario_coverage(protocol([SUPPORT]), rows)
    assert any("an even spread across the window was reranked" in x for x in cov["limits"])


def test_embed_failures_reach_the_coverage_limits():
    store = FakeStore()
    store.protocol_rows.append({"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 1,
                                "id": 1, "protocol": protocol([SUPPORT])})
    store.payload_sections["evidence_run"] = {"stages": {"embed_rejects": {"result": {"windows": [
        {"failed_now": {"Quantum Computing": 7, "AI and Machine Learning": 2}}]}}}}
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)
    assert any(x.startswith("9 window rejects failed to embed") for x in cov[TOPIC][SCEN]["limits"])


def test_handoff_carries_the_page_date_basis_and_drops_events_from_before_the_window():
    """Acceptance 9: an article published inside the window that reports an
    event from before the forecast is not window evidence."""
    from app.services import wiley_event_extraction as wee

    async def web(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [
            {"uri": "https://w.example/2026/10/02/ibm", "title": "IBM pauses pilot", "publication_date": "2026-10-02",
             "date_basis": "guessed_from_page", "content": "IBM paused its pilot in August. " * 20}],
            executed_query=q)

    upserts, admissions = [], []

    class Facade:
        def record_article_admission(self, *a, **k):
            admissions.append(a)

        def upsert_extracted_event_ex(self, row, same_event=None):
            upserts.append(row)
            return {"id": len(upserts), "fate": "inserted"}

    class Db:
        facade = Facade()

    async def call(batch):
        return {"events": [
            {"actor": "IBM", "action": "paused", "subject": "quantum pilot", "event_date": "2026-08-15",
             "date_basis": "stated", "source_index": 0, "confidence": 0.9},
            {"actor": "IBM", "action": "confirmed", "subject": "pilot pause", "event_date": None,
             "source_index": 0, "confidence": 0.9}]}
    results = []

    async def extract(topic, assessment, articles, **kw):
        res = await wee.extract_events_for_articles(Db(), topic, assessment, articles, call=call, **kw)
        results.append((kw, res))
        return res

    store = FakeStore()
    ctx = make_ctx(store, only(brightdata=web), jev_by_title({"IBM": "supports"}), extract=extract,
                   budget={"brightdata": 1})
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    kw, res = results[0]
    assert kw["not_before"] == START and kw["as_of"] == AS_OF
    # The August event is out of the quarter (counted as dropped from it) but
    # kept as a historical row, out of the deck; the in-window report is live.
    assert res["dropped"] == {"before_window": 1} and res["before_window_kept"] == 1
    live = [u for u in upserts if u.get("include_in_deck") is not False]
    hist = [u for u in upserts if u.get("event_state") == "historical"]
    assert len(live) == 1 and live[0]["event_date"] == "2026-10-02"
    assert len(hist) == 1 and hist[0]["include_in_deck"] is False and hist[0]["event_date"] == "2026-08-15"
    # The event records where its article date came from.
    assert live[0]["retrieval"]["article_date_basis"] == "guessed_from_page"


def test_extraction_stage_runs_without_judges_and_with_captures_when_the_table_exists(monkeypatch):
    from app.services import wiley_event_extraction as wee
    seen = []

    async def fake(*, cadence, period_label, topics=None, protocols=None, judges=True, use_captures=None,
                   capture_budget=None, run_id=None):
        seen.append({"judges": judges, "use_captures": use_captures})
        return {"extraction": {TOPIC: {"approved_in_window": 1, "admitted": 0, "read": 1}}, "stages": {}}
    monkeypatch.setattr(wee, "run_event_extraction", fake)
    monkeypatch.delenv("WILEY_SOURCE_CAPTURES", raising=False)
    store = FakeStore()
    store.has_table = lambda name: name == "wiley_source_captures"
    run(wes._stage_extraction("quarterly", "Q4 2026", None, store))
    # The env may only turn captures off; a site without the table runs without them.
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", "0")
    run(wes._stage_extraction("quarterly", "Q4 2026", None, store))
    monkeypatch.delenv("WILEY_SOURCE_CAPTURES")
    store.has_table = lambda name: False
    run(wes._stage_extraction("quarterly", "Q4 2026", None, store))
    assert seen == [{"judges": False, "use_captures": True}, {"judges": False, "use_captures": False},
                    {"judges": False, "use_captures": False}]


def test_judges_stage_always_runs_every_judge(monkeypatch):
    from app.services import wiley_event_extraction as wee
    calls = []

    async def ok(cadence, period, topics=None, **kw):
        calls.append(1)
        return {"n": 1}
    for name in ("reconcile_events_for_bundle", "decide_duplicates_for_bundle", "judge_event_links_for_bundle",
                 "judge_event_window_for_bundle", "judge_event_precedence_for_bundle"):
        monkeypatch.setattr(wee, name, ok)
    monkeypatch.setenv("WILEY_PRECEDENCE_APPLY", "1")
    store = FakeStore()
    synced = []
    store.sync_events = lambda c, p: synced.append((c, p))
    res = run(wes._stage_judges("quarterly", "Q4 2026", None, store))
    assert len(calls) == 5 and res["sync"] == {"status": "ok"} and synced == [("quarterly", "Q4 2026")]
    assert not hasattr(wes, "_second_judge_run_needed")


def test_precedence_runs_only_where_its_proposals_are_applied(monkeypatch):
    """Review 2, finding 20: without apply the precedence judge spent shared
    web searches on proposals nobody applied; a skipped judge is incomplete."""
    from app.services import wiley_event_extraction as wee
    calls = []

    async def ok(cadence, period, topics=None, **kw):
        return {"n": 1}

    async def precedence(cadence, period, topics=None, **kw):
        calls.append(kw)
        return {"skipped": "web search not configured"}
    for name in ("reconcile_events_for_bundle", "decide_duplicates_for_bundle", "judge_event_links_for_bundle",
                 "judge_event_window_for_bundle"):
        monkeypatch.setattr(wee, name, ok)
    monkeypatch.setattr(wee, "judge_event_precedence_for_bundle", precedence)
    monkeypatch.delenv("WILEY_PRECEDENCE_APPLY", raising=False)
    res = run(wes._stage_judges("quarterly", "Q4 2026", None, FakeStore()))
    assert calls == [] and res["precedence"]["status"] == "not_run"
    monkeypatch.setenv("WILEY_PRECEDENCE_APPLY", "1")
    # Asked to run and skipped: the stage fails, so the run cannot end ready.
    with pytest.raises(RuntimeError, match=r"precedence \(skipped: web search not configured\)") as e:
        run(wes._stage_judges("quarterly", "Q4 2026", None, FakeStore()))
    assert calls == [{"apply": True}] and '"status": "incomplete"' in str(e.value)


# ---------------------------------------------------------------------------
# 19 Oct review round 2: outages fail the stage, holds follow the sources
# ---------------------------------------------------------------------------

def _stored_protocol_rows(p):
    return [{"topic": TOPIC, "scenario_key": p["scenario_key"], "scenario_name": p["scenario_name"],
             "version": p["version"], "id": 1, "protocol": {**p, "prompts": wes.prompt_stamp()},
             "check_result": {"verdict": "pass"}}]


def test_screening_outage_fails_the_retrieval_stage_and_a_resume_screens_the_hits(monkeypatch):
    monkeypatch.setattr(wes, "JEV_OUTAGE_MIN_FAILS", 3)
    monkeypatch.setenv("WILEY_EVIDENCE_RETRY_PAUSE_S", "0")
    sent = []

    async def nf(ctx, q, c, limit):
        sent.append(q)
        return wes.ProviderResult("succeeded", [
            {"uri": f"https://nf.example/{q}/{i}", "url": f"https://nf.example/{q}/{i}", "title": "t pilot",
             "summary": "s", "publication_date": "2026-10-02", "news_source": "nf"} for i in range(2)],
            executed_query=q)
    jev = {"call": lambda *a: None}
    monkeypatch.setattr(wes, "DEFAULT_PROVIDERS", only(newsfirehose=nf))
    monkeypatch.setattr(wes, "_jev_system_one", lambda *a: jev["call"](*a))
    monkeypatch.setattr(wes, "_default_embed", lambda t: [0.0] * 4)
    monkeypatch.setattr(wes, "_default_rerank", no_rerank)
    monkeypatch.setattr(wes, "_default_extract", ExtractSpy())
    p = protocol([SUPPORT, CHALLENGE])
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(p)

    with pytest.raises(RuntimeError, match="Jev outage during screening"):
        run(wes._stage_retrieval("quarterly", "Q4 2026", None, store, run_id="r1"))
    first = [dict(r) for r in store.ledger if r["provider"] == "newsfirehose"]
    # The query whose hits went unscreened is failed (retryable), not succeeded,
    # and no further outside query was sent while Jev was down.
    outage_rows = [r for r in first if (r["details"] or {}).get("jev_outage")]
    assert outage_rows and all(r["state"] == "failed" for r in outage_rows)
    assert len(sent) == 2
    assert wes.scenario_coverage(p, store.ledger)["status"] == "incomplete"

    # Jev is back: the same run id resumes, retries the failed query and
    # sends the queries that were held back.
    jev["call"] = jev_by_title({"pilot": "supports"})
    res = run(wes._stage_retrieval("quarterly", "Q4 2026", None, store, run_id="r1"))
    assert res["jev_outage"] is False
    retries = [r for r in store.ledger if r.get("fallback_of") == outage_rows[0]["id"]]
    assert retries and retries[0]["state"] == "succeeded" and retries[0]["admitted_n"] == 2
    assert len(set(sent)) == 6
    cov = wes.scenario_coverage(p, store.ledger)
    assert not any("Jev screening was down" in x for x in cov["reasons"])
    assert not any("ended failed" in x for x in cov["reasons"])


def test_retrieval_stage_fails_when_a_handoff_batch_failed(monkeypatch):
    async def fake_retrieval(*a, **k):
        return {"run_id": "r", "by_state": {}, "source_check": {"checked": 0}, "jev_outage": False,
                "handed_to_extraction": {TOPIC: {"batches": [{"status": "ok"},
                                                             {"status": "failed", "error": "HTTP 500"}]}}}

    async def fake_period(c, p, topics, store=None):
        return {"checked": 0, "by_relation": {}}
    monkeypatch.setattr(wes, "run_directed_retrieval", fake_retrieval)
    monkeypatch.setattr(wes, "source_check_period", fake_period)
    with pytest.raises(RuntimeError, match="1 of 2 hand-off batches failed"):
        run(wes._stage_retrieval("quarterly", "Q4 2026", None, FakeStore(), run_id="r"))


def test_a_newly_merged_source_that_states_the_claim_releases_the_hold():
    store = FakeStore(corpus=[
        article("https://qc.example/1", "Quantum Computing", "IBM pilot", text="IBM talked about lunch. " * 30),
        article("https://qc.example/2", "Quantum Computing", "IBM pauses pilot",
                text="IBM paused its quantum pilot. " * 30)])
    store.events = [{"id": 1, "topic": TOPIC, "actor": "IBM", "action": "paused", "subject": "quantum pilot",
                     "source_urls": ["https://qc.example/1"], "retrieval": None, "requires_review": False,
                     "origin": "auto", "hand_fields": []}]
    run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                jev_call=jev_by_title({}, source_relation="says_nothing")))
    e = store.events[0]
    assert e["requires_review"] is True and e["retrieval"]["source_check"]["hold_set"] is True
    # Reconcile sends source 2 to this row: the claim is the same, the sources are not.
    e["source_urls"] = ["https://qc.example/1", "https://qc.example/2"]
    calls = []
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                      jev_call=jev_by_title({}, source_relation="supports", calls=calls)))
    assert len(calls) == 1 and out["checked"] == 1 and out["skipped_unchanged"] == 0
    assert out["released"] == 1 and e["requires_review"] is False
    # Unchanged claim and sources: skipped, nothing asked.
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                      jev_call=jev_by_title({}, calls=calls)))
    assert out["skipped_unchanged"] == 1 and len(calls) == 1


def test_hand_edited_text_is_still_held_when_its_source_contradicts_it():
    corpus, events = _checkable_events(2)
    events[0]["hand_fields"] = ["actor"]                # text edited by hand
    events[1]["hand_fields"] = ["requires_review"]      # review flag set by hand
    store = FakeStore(corpus=corpus)
    store.events = events
    run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                jev_call=jev_by_title({}, source_relation="contradicts")))
    assert events[0]["requires_review"] is True
    assert events[1]["requires_review"] is False and "note" in events[1]["retrieval"]["source_check"]


def test_coverage_stage_rechecks_failed_source_checks_and_fails_while_any_remain(monkeypatch):
    corpus, events = _checkable_events(1)
    store = FakeStore(corpus=corpus)
    store.events = events
    jev = {"call": lambda *a: None}
    monkeypatch.setattr(wes, "_jev_system_one", lambda *a: jev["call"](*a))
    with pytest.raises(RuntimeError, match="source check failed on 1 events"):
        run(wes._stage_coverage("quarterly", "Q4 2026", None, store))
    assert events[0]["requires_review"] is True
    jev["call"] = jev_by_title({}, source_relation="supports")
    res = run(wes._stage_coverage("quarterly", "Q4 2026", None, store))
    assert res["source_check"]["released"] == 1 and events[0]["requires_review"] is False


def test_coverage_limits_name_the_budget_cut_and_the_text_cuts():
    p = protocol([SUPPORT, CHALLENGE])
    base = {"protocol_version": 1, "intent": "support", "condition_id": "c1.s1", "fallback_of": None,
            "limit_n": 20, "submitted_query": "q"}
    rows = [
        {**base, "id": 1, "provider": "newsfirehose", "state": "succeeded", "submitted_query": "a",
         "details": {"jev_screened_n": 10, "screen_text_cut_n": 4, "snapshot_cut_n": 1}},
        {**base, "id": 2, "provider": "newsfirehose", "state": "budget_exhausted", "submitted_query": "b",
         "details": {"budget_cap": 1}},
        {**base, "id": 3, "provider": "newsfirehose", "state": "budget_exhausted", "submitted_query": "c",
         "details": {"budget_cap": 1}},
        {**base, "id": 4, "provider": "stored_ann", "state": "zero_results", "condition_id": "c1.x1",
         "intent": "challenge", "details": {}},
    ]
    limits = wes.scenario_coverage(p, rows)["limits"]
    assert "newsfirehose: 2 of 3 queries not sent (declared budget 1 per intent)" in limits
    assert any("first 2,500 characters" in x and "4 of 10" in x for x in limits)
    assert any("1 admitted pages kept only their first 20,000" in x for x in limits)


def test_too_short_sources_show_as_a_coverage_limit():
    p = protocol([SUPPORT, CHALLENGE])
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(p)
    store.events = [{"id": 1, "topic": TOPIC, "source_urls": [], "scenario_relevance": [],
                     "retrieval": {"source_check": {"verdict": "source_text_too_short"}}}]
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)
    assert any("1 events of this topic were not checked" in x for x in cov[TOPIC][SCEN]["limits"])


def test_real_run_event_extraction_skips_judges_and_reads_outside_admissions(monkeypatch):
    """The real function, not a stand-in: the evidence job's switch exists,
    no judge runs with judges=False, and an outside hit that is not in
    ``articles`` is read from its admission."""
    # Captures off by the operator's choice; a missing table would be an error.
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", "0")
    import app.database as adb
    from app.services import wiley_event_extraction as wee
    assert "judges" in __import__("inspect").signature(wee.run_event_extraction).parameters

    class Facade:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"topics": [TOPIC], "payload": {}}

        def list_window_articles(self, *a, **k):
            return [{"uri": "https://corpus.example/1", "title": "c", "summary": "c"}]

        def count_window_articles_skipped(self, *a, **k):
            return {}

        def list_article_admissions(self, *a, **k):
            return [{"article_uri": "https://nf.example/1", "retrieval": {
                "kind": "directed_search", "article": {"title": "Outside hit", "summary": "s",
                                                       "content": "text", "publication_date": "2026-10-02",
                                                       "news_source": "nf"}}}]

        def get_window_articles_by_uris(self, uris):
            return []

        def get_articles_by_uris(self, uris, **k):
            return []

        def set_bundle_payload_path(self, *a, **k):
            pass

    class Db:
        facade = Facade()

    read, judged = [], []

    async def fake_extract(db, topic, assessment, arts, **k):
        read.extend(a["uri"] for a in arts)
        return {"batches": [{"status": "ok"}], "articles_read": len(arts), "events_persisted": 0}

    def judge(name):
        async def fn(*a, **k):
            judged.append(name)
            return {}
        return fn
    monkeypatch.setattr(adb, "get_database_instance", lambda: Db())
    monkeypatch.setattr(wee, "_assessment_for", lambda db, t: {"topic": TOPIC, "id": 1})
    monkeypatch.setattr(wee, "extract_events_for_articles", fake_extract)
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda *a, **k: None)
    for name in ("reconcile_events_for_bundle", "decide_duplicates_for_bundle", "judge_event_links_for_bundle",
                 "judge_event_window_for_bundle", "judge_event_precedence_for_bundle"):
        monkeypatch.setattr(wee, name, judge(name))
    res = run(wee.run_event_extraction(cadence="quarterly", period_label="Q4 2026", topics=[TOPIC],
                                       protocols={TOPIC: {SCEN: protocol([SUPPORT, CHALLENGE])}}, judges=False))
    assert judged == []
    assert "https://nf.example/1" in read
    assert wes.extraction_failures(res) == []


# ---------------------------------------------------------------------------
# 19 Oct round 2: late outages, held rows, resumes, topic scope, live label
# ---------------------------------------------------------------------------

def _flaky_after(n_good, good):
    """Jev answers the first n_good calls, then nothing (a rotated key)."""
    n = {"i": 0}

    def call(state, q, uc):
        n["i"] += 1
        return good(state, q, uc) if n["i"] <= n_good else None
    return call


def test_late_jev_outage_in_the_source_check_trips_the_rule_and_fails_the_stage(monkeypatch):
    corpus, events = _checkable_events(100)
    store = FakeStore(corpus=corpus)
    store.events = events
    flaky = _flaky_after(60, jev_by_title({}, source_relation="supports"))
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store, jev_call=flaky))
    # 20 failures in a row count as down, though 60 of 80 calls succeeded.
    # With the default rule, the 19 failures before it hold no row.
    assert out["jev_outage"]["consecutive_fails"] == wes.JEV_OUTAGE_MIN_FAILS
    assert out["by_relation"] == {"supports": 60}
    assert out["jev_outage"]["failed_checks_not_applied"] == 19
    assert sum(e["requires_review"] for e in events) == 0

    async def fake_retrieval(*a, **k):
        return {"run_id": "r", "by_state": {}, "source_check": {"checked": 0}, "jev_outage": False,
                "handed_to_extraction": {}}
    monkeypatch.setattr(wes, "run_directed_retrieval", fake_retrieval)
    monkeypatch.setattr(wes, "_jev_system_one", _flaky_after(0, None))
    with pytest.raises(RuntimeError, match="Jev outage"):
        run(wes._stage_retrieval("quarterly", "Q4 2026", None, store, run_id="r"))


def test_failures_below_the_outage_rule_still_fail_the_stage_and_mark_coverage(monkeypatch):
    corpus, events = _checkable_events(30)
    # Each event links to the scenario, so a hold shows on its coverage.
    for e in events:
        e["scenario_relevance"] = [{"scenario": SCEN, "direction": "counters"}]
    store = FakeStore(corpus=corpus)
    store.events = events
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    base = {"topic": TOPIC, "scenario_key": "nisq", "provider": "stored_ann", "protocol_version": 1,
            "fallback_of": None, "limit_n": 40, "admitted_n": 0, "details": {"run_id": "r"}}
    store.ledger = [{**base, "id": 1, "condition_id": "c1.s1", "intent": "support", "state": "succeeded",
                     "submitted_query": "a"},
                    {**base, "id": 2, "condition_id": "c1.x1", "intent": "challenge", "state": "zero_results",
                     "submitted_query": "b", "provider": "newsfirehose"},
                    {**base, "id": 3, "condition_id": "c1.d1", "intent": "discovery", "state": "zero_results",
                     "submitted_query": "d", "provider": "newsfirehose"}]
    # Before any source check the 30 live events are unchecked.
    first = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    assert first["status"] == "incomplete" and first["unchecked_events"] == 30
    good = jev_by_title({}, source_relation="supports")
    n = {"i": 0}

    def every_sixth_fails(state, q, uc):
        n["i"] += 1
        return None if n["i"] % 6 == 0 else good(state, q, uc)
    monkeypatch.setattr(wes, "_jev_system_one", every_sixth_fails)

    async def fake_retrieval(*a, **k):
        return {"run_id": "r", "by_state": {}, "source_check": {"checked": 0}, "jev_outage": False,
                "handed_to_extraction": {}}
    monkeypatch.setattr(wes, "run_directed_retrieval", fake_retrieval)
    with pytest.raises(RuntimeError, match="source check failed on 5 events"):
        run(wes._stage_retrieval("quarterly", "Q4 2026", None, store, run_id="r"))
    assert sum(e["requires_review"] for e in events) == 5

    # The coverage stage re-checks; while rows stay held it fails, and the
    # coverage it writes says the scenario is incomplete and why.
    n["i"] = 0
    store.payload_sections.pop("coverage", None)

    def all_fail(state, q, uc):
        return None
    monkeypatch.setattr(wes, "_jev_system_one", all_fail)
    with pytest.raises(RuntimeError, match="source check failed on 5 events"):
        run(wes._stage_coverage("quarterly", "Q4 2026", None, store))
    cov = store.payload_sections["coverage"][TOPIC][SCEN]
    # Review 2, finding 21: one line per kind on the linked scenario, not a
    # second topic-wide line for the same rows.
    assert cov["status"] == "incomplete"
    assert "5 counter events held out of the assessment: source check failed" in cov["reasons"]
    assert not any("held by a failed source check" in r for r in cov["reasons"])

    # Jev is back: the holds come off and coverage is clean again.
    monkeypatch.setattr(wes, "_jev_system_one", good)
    run(wes._stage_coverage("quarterly", "Q4 2026", None, store))
    assert sum(e["requires_review"] for e in events) == 0
    assert store.payload_sections["coverage"][TOPIC][SCEN]["status"] == "executed_with_limits"


def test_screening_outage_counts_a_run_of_failures_and_ignores_cached_answers(monkeypatch):
    ctx = make_ctx(FakeStore(), only(), lambda *a: None)
    # 200 good calls, then 20 failures in a row: the share is under half,
    # but the run of failures says Jev is down.
    ctx.screen_tries, ctx.screen_fails, ctx.screen_consecutive_fails = 220, 20, 20
    assert wes.jev_outage(ctx)
    ctx.screen_consecutive_fails = 19
    assert not wes.jev_outage(ctx)

    async def hits(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [
            {"uri": f"https://o.example/{i}", "title": f"IBM pilot {i}", "summary": "s",
             "publication_date": "2026-10-02", "news_source": "o"} for i in range(3)], executed_query=q)
    store = FakeStore()
    ctx = make_ctx(store, only(newsfirehose=hits), jev_by_title({"IBM": "supports"}), extract=ExtractSpy(),
                   budget={"newsfirehose": 3})
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    # Three hits screened once; the two repeat queries were answered from the cache.
    assert ctx.screen_tries == ctx.jev.calls == 3 and ctx.jev.hits == 6


def test_coverage_names_hits_left_out_unscreened():
    async def one(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [{"uri": "https://n.example/1", "title": "IBM pauses pilot",
                                                 "publication_date": "2026-10-01"}], executed_query=q)
    store = FakeStore()
    p = protocol([SUPPORT])
    ctx = make_ctx(store, only(newsfirehose=one), lambda s, q, u: None, extract=ExtractSpy(),
                   budget={"newsfirehose": 1})
    out = run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: p}}))
    cov = wes.scenario_coverage(p, store.ledger)
    # The first try and its retry both failed: one hit open, named as such.
    assert out["unscreened_open"] == 1 and store.admissions == {}
    assert cov["status"] == "incomplete"
    assert any("1 hits not admitted: Jev screening failed on them" in x for x in cov["reasons"])


def test_resume_does_not_send_extracted_hits_to_the_extractor_again():
    async def two(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [
            {"uri": f"https://n.example/{i}", "title": "IBM pauses pilot", "summary": "s",
             "publication_date": "2026-10-01", "news_source": "n"} for i in range(2)], executed_query=q)
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT]))
    spy = ExtractSpy()
    kw = dict(run_id="r1", store=store, providers=only(newsfirehose=two), jev_call=jev_by_title({"IBM": "supports"}),
              embed=lambda t: [0.0], rerank=no_rerank, extract=spy, retry_pause_s=0,
              budget={"newsfirehose": 1})
    run(wes.run_directed_retrieval("quarterly", "Q4 2026", **kw))
    sent_first = [a["uri"] for c in spy.calls for a in c["articles"]]
    assert sorted(sent_first) == ["https://n.example/0", "https://n.example/1"]
    row = next(r for r in store.ledger if r["admitted_n"])
    assert row["details"]["extracted_uris"] == sent_first and len(sent_first) == 2
    # A resume (or --force) under the same run id sends nothing again.
    spy.calls.clear()
    run(wes.run_directed_retrieval("quarterly", "Q4 2026", **kw))
    assert spy.calls == []


def test_resume_resends_hits_whose_extraction_failed():
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT]))
    store.ledger = [{"id": 1, "topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "intent": "support",
                     "provider": "newsfirehose", "condition_id": "c1.s1", "submitted_query": "q", "round": 1,
                     "state": "succeeded", "fallback_of": None, "admitted_n": 2,
                     "details": {"run_id": "r1", "admitted_uris": ["https://n.example/0", "https://n.example/1"],
                                 "extracted_uris": ["https://n.example/0"]}}]
    store.admissions = {(TOPIC, u): {"retrieval": {"article": {"title": "t", "content": "c"}}}
                        for u in ("https://n.example/0", "https://n.example/1")}
    ctx = make_ctx(store, only(), jev_by_title({}))
    wes._rebuild_handoff(ctx, store.ledger)
    assert list(ctx.handoff[TOPIC]) == ["https://n.example/1"]


def test_job_refuses_to_skip_stages_for_topics_the_run_did_not_cover():
    """A run's topics are fixed when it starts. A call naming any other
    list is refused before any stage runs, with or without --force; a call
    with no topics resumes the run on its own list."""
    store = FakeStore()
    ran = []

    def stage(name):
        def fn(cadence, period, topics, store, **kw):
            ran.append((name, topics))
            return {"ok": name}
        return fn
    fns = {s: stage(s) for s in wes.STAGES}
    run(wes.run_evidence_job("quarterly", "Q4 2026", topics=[TOPIC], store=store, stage_fns=fns))
    assert len(ran) == len(wes.STAGES)
    ran.clear()
    # Widening the pilot to another topic is refused, forced or not.
    for force in (False, True):
        with pytest.raises(ValueError, match="covers Quantum Advantage.*--new-run"):
            run(wes.run_evidence_job("quarterly", "Q4 2026", topics=[TOPIC, "Open Science"], store=store,
                                     stage_fns=fns, force=force))
        with pytest.raises(ValueError, match="--new-run"):
            run(wes.run_evidence_job("quarterly", "Q4 2026", topics=[TOPIC, "Open Science"], store=store,
                                     stage_fns=fns, stages=["retrieval"], force=force))
    assert ran == [] and store.payload_sections["evidence_run"]["topics"] == [TOPIC]
    # The same topics, or none, resume quietly on the run's own topic.
    run(wes.run_evidence_job("quarterly", "Q4 2026", topics=[TOPIC], store=store, stage_fns=fns))
    run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert ran == []
    run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns, force=True))
    assert ran == [(s, [TOPIC]) for s in wes.STAGES]
    assert store.payload_sections["evidence_run"]["topics"] == [TOPIC]
    ran.clear()
    # A forced later stage alone stays on the pilot topic, and the next
    # plain resume runs the stages it reset, on the same topic.
    run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns, stages=["retrieval"],
                             force=True))
    assert ran == [("retrieval", [TOPIC])]
    ran.clear()
    run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert ran == [("judges", [TOPIC]), ("coverage", [TOPIC])]
    ran.clear()
    st = run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns, new_run=True))
    assert len(ran) == len(wes.STAGES) and st["topics"] is None


def test_a_search_inside_the_window_is_labelled_live(monkeypatch):
    async def one(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [{"uri": "https://n.example/1", "title": "IBM pauses pilot",
                                                 "publication_date": "2026-10-01"}], executed_query=q)
    p = protocol([SUPPORT])
    for today, expect in ((date(2026, 10, 10), False), (date(2026, 10, 19), True)):
        monkeypatch.setattr(wes, "_now", lambda d=today: wes.datetime(d.year, d.month, d.day, 12,
                                                                    tzinfo=wes.timezone.utc))
        store = FakeStore()
        spy = ExtractSpy()
        ctx = make_ctx(store, only(newsfirehose=one), jev_by_title({"IBM": "supports"}), extract=spy,
                       budget={"newsfirehose": 1})
        run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: p}}))
        assert {r["retrospective"] for r in store.ledger} == {expect}
        assert spy.calls[0]["articles"][0]["retrieval"]["retrospective"] is expect
        cov = wes.scenario_coverage(p, store.ledger)
        assert cov["retrospective"] is expect
        assert cov["label"].startswith("Retrospective search" if expect else "Live search")
    # An explicit value wins over the clock.
    ctx = make_ctx(FakeStore(), only(), jev_by_title({}))
    ctx.retrospective = True
    assert wes.is_retrospective(ctx, date(2030, 1, 1)) is True


# ---------------------------------------------------------------------------
# M1 focused repair (19 Oct): window moves forward, run topics, long sources,
# and the starvation proof
# ---------------------------------------------------------------------------

def test_a_later_manual_run_moves_the_window_forward_without_a_model_call(monkeypatch):
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    store._assessment = {
        "topic": TOPIC, "id": "a1", "run_id": None, "summary": {"forecast_generated_at": "2026-09-21T22:32:31"},
        "scenario_verdicts": [{"verdict_label": "Inconclusive", "scenario_title": "NISQ", "horizon_type": "h1",
                               "top_articles": {"deck_info": {"deck_key": "nisq", "deck_scenario_name": SCEN}}}]}

    async def agent(name, payload):
        raise AssertionError("no model call when only the window moves")
    later = date(2026, 10, 24)
    out = run(wes.build_protocols("quarterly", "Q4 2026", as_of=later, store=store, call_agent=agent,
                                  embed=lambda t: [0.0]))
    assert out[0]["status"] == "window_advanced" and out[0]["version"] == 2
    lp = wes.latest_protocols("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    assert wes.window_bounds(lp) == (START, later)
    assert lp["window_history"] == [{"version": 1, "as_of": AS_OF.isoformat()}]
    assert [c["id"] for c in lp["conditions"]] == ["c1.s1", "c1.x1"]
    # The same date again, or no date, keeps it.
    assert run(wes.build_protocols("quarterly", "Q4 2026", as_of=later, store=store, call_agent=agent,
                                   embed=lambda t: [0.0]))[0]["status"] == "kept"
    assert run(wes.build_protocols("quarterly", "Q4 2026", store=store, call_agent=agent,
                                   embed=lambda t: [0.0]))[0]["status"] == "kept"

    # A search run on the new as_of day reads the new window and is live.
    async def one(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [{"uri": "https://n.example/9", "title": "IBM pauses pilot",
                                                 "publication_date": "2026-10-22"}], executed_query=q)
    monkeypatch.setattr(wes, "_now", lambda: wes.datetime(2026, 10, 24, 9, tzinfo=wes.timezone.utc))
    spy = ExtractSpy()
    ctx = make_ctx(store, only(newsfirehose=one), jev_by_title({"IBM": "supports"}), extract=spy,
                   budget={"newsfirehose": 1})
    run(wes.retrieve_for_protocols(ctx, wes.latest_protocols("quarterly", "Q4 2026", store=store)))
    assert {r["retrospective"] for r in store.ledger} == {False}
    # The 22 Oct article is inside the moved window, so it was admitted and sent.
    assert [a["uri"] for c in spy.calls for a in c["articles"]] == ["https://n.example/9"]


def test_a_resume_with_no_topics_runs_the_stages_on_the_runs_own_topics():
    store = FakeStore()
    seen = []
    fail = {"on": True}

    def stage(name):
        def fn(cadence, period, topics, store, **kw):
            seen.append((name, topics))
            if fail["on"]:
                raise RuntimeError("down")
            return {}
        return fn
    fns = {s: stage(s) for s in wes.STAGES}
    run(wes.run_evidence_job("quarterly", "Q4 2026", topics=[TOPIC], store=store, stage_fns=fns))
    assert seen == [("protocols", [TOPIC])]
    fail["on"] = False
    seen.clear()
    st = run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert st["topics"] == [TOPIC] and len(seen) == len(wes.STAGES)
    assert all(t == [TOPIC] for _n, t in seen)


def test_long_source_is_read_in_batches_and_the_unread_part_is_recorded():
    claim_text = "Confirmed: the pilot stopped after the error-rate review. "
    # Every chunk shares the claim's words, so the overlap ranking cannot
    # find the one that states it; it sits in the third batch.
    filler = "IBM quantum pilot paused? Market commentary about cloud prices. "
    long_src = filler * 800 + claim_text * 5

    def jev(state, questions, use_case):
        found = any("error-rate review" in s["text"] for s in state["sources"])
        rel = "supports" if found else "says_nothing"
        ans = {"relation": {"choice": rel, "probabilities": {rel: 0.9}}, "has_specific": {"noul": 0.9}}
        return {"answers": ans}
    ev = {"actor": "IBM", "action": "paused", "subject": "quantum pilot"}
    sc = wes.check_event_source(wes.JevCache(None, jev), ev, [{"label": "source 1", "title": "u", "text": long_src}])
    assert sc["relation"] == "supports" and sc["hold"] is False
    assert sc["chunks_total"] > 8 and 8 < sc["chunks_sent"] <= sc["chunks_total"]

    # A source longer than the batches allow: what stays unread is recorded,
    # and coverage names it as a limit.
    huge = filler * 3000
    sc = wes.check_event_source(wes.JevCache(None, jev), ev, [{"label": "source 1", "title": "u", "text": huge}])
    assert sc["relation"] == "says_nothing" and sc["chunks_sent"] == wes.SOURCE_CHECK_MAX_BATCHES * 8
    assert sc["chunks_total"] > sc["chunks_sent"]
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    store.events = [{"id": 1, "topic": TOPIC, "source_urls": [], "scenario_relevance": [],
                     "retrieval": {"source_check": sc}}]
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)
    assert any("checked against part of their source" in x for x in cov[TOPIC][SCEN]["limits"])


ASSESSMENT = {"topic": TOPIC, "id": 7, "summary": {},
              "scenario_verdicts": [{"scenario_idx": 0, "verdict_label": "Inconclusive", "scenario_title": "NISQ",
                                     "horizon_type": "h1",
                                     "top_articles": {"deck_info": {"deck_key": "nisq",
                                                                    "deck_scenario_name": SCEN}}}]}


def test_admitted_hits_reach_extraction_and_the_assessment_input_whatever_their_rank(monkeypatch):
    """Starvation proof. Two decisive challenging hits, a stored article with
    a topic alignment of 0.05 (under extraction's 0.3 floor) and an outside
    NewsFirehose page, are admitted by the directed search. Both must reach
    (1) the hand-off extraction, (2) the full extraction stage, which reads
    250 approved window articles (more than the old 200 cap) sorted so the
    hits come last, and (3) the per-topic payload the writers and the
    assessment read, behind 60 newer events (more than its newest-40 list).
    The real extraction code runs; only the model, Jev and the database are
    faked."""
    # Captures off by the operator's choice; a missing table would be an error.
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", "0")
    import app.database as adb
    from app.services import wiley_bundle_supervisor as sup
    from app.services import wiley_event_extraction as wee

    passage = "IBM withdrew its claim that a client ran quantum workloads in production. " * 30
    low = article("https://qc.example/low", "Quantum Computing", "IBM withdraws quantum production claim",
                  pub="2026-09-24", alignment=0.05, text=passage)
    window_corpus = [article(f"https://qc.example/n{i}", "Quantum Computing", f"Quantum note {i}",
                             pub=f"2026-10-{1 + i % 16:02d}", alignment=0.95, text="note " * 50)
                     for i in range(250)]
    store = FakeStore(corpus=[low], topic_counts={"Quantum Computing": 251}, assessment=ASSESSMENT)
    # The full extraction stage ran before the search, as in the job.
    store.payload_sections["extraction_coverage"] = _extraction_read()
    outside_text = "A bank withdrew its quantum workload from production after errors. " * 30

    async def nf(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [{
            "uri": "https://nf.example/decisive", "title": "Bank withdraws quantum workload from production",
            "summary": "short", "publication_date": "2026-09-23", "content": outside_text,
            "news_source": "nf.example"}], executed_query=q)

    def text_of(uri):
        if uri == low["uri"]:
            return passage
        return next((a["text"] for a in window_corpus if a["uri"] == uri), "")
    store.article_text = text_of

    extractor_inputs = []

    async def agent(name, payload):
        assert name == "wiley_event_extractor_agent"
        extractor_inputs.append(payload)
        evs = []
        for a in payload["articles"]:
            if "withdraws" in a["title"]:
                evs.append({"actor": a["title"].split()[0], "action": "withdrew",
                            "subject": "quantum production claim", "event_date": a["date"], "date_basis": "stated",
                            "source_index": a["index"], "confidence": 0.9,
                            "scenario_relevance": [{"scenario": SCEN, "direction": "counters"}]})
        return {"events": evs}
    monkeypatch.setattr(sup, "_call_agent", agent)

    class Facade:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"topics": [TOPIC], "payload": {}}

        def list_window_articles(self, topics, start, as_of, min_alignment=0.3, **k):
            # The real predicate: the low-alignment article is not in it.
            pool = window_corpus + [low]
            return [{**a, "content": a["text"]} for a in pool if a["alignment"] > min_alignment]

        def count_window_articles_skipped(self, *a, **k):
            return {"low_alignment": 1}

        def list_article_admissions(self, c, p, wiley_topic=None):
            return [{"article_uri": u, "retrieval": adm["retrieval"]}
                    for (t, u), adm in store.admissions.items() if t == wiley_topic]

        def get_window_articles_by_uris(self, uris, **k):
            return [{**a, "content": a["text"]} for a in [low] + window_corpus if a["uri"] in uris]

        def set_bundle_payload_path(self, c, p, section, key, value):
            store.payload_sections.setdefault(section, {})[key] = value

        def record_article_admission(self, *a, **k):
            return True

        def upsert_extracted_event_ex(self, row, same_event=None):
            key = (row["topic"], row["actor_normalized"], row["action"], row["subject_normalized"],
                   row["event_date"])
            for e in store.events:
                if (e["topic"], e["actor_normalized"], e["action"], e["subject_normalized"],
                        e["event_date"]) == key:
                    return {"id": e["id"], "fate": "merged"}
            store.events.append({**row, "id": len(store.events) + 1})
            return {"id": len(store.events), "fate": "inserted"}

    class Db:
        facade = Facade()

    async def hand_off_extract(topic, assessment, articles, **kw):
        return await wee.extract_events_for_articles(Db(), topic, assessment, articles, **kw)

    # (1) Admission and the hand-off.
    ctx = make_ctx(store, only(stored_ann=wes.provider_stored_ann, newsfirehose=nf),
                   jev_by_title({"withdraws": "challenges"}, source_relation="supports"),
                   extract=hand_off_extract, budget={"newsfirehose": 1})
    out = run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([CHALLENGE])}}))
    decisive = {low["uri"], "https://nf.example/decisive"}
    assert {u for (_t, u) in store.admissions} == decisive
    assert out["handed_to_extraction"][TOPIC]["already_in_corpus"] == 0
    sent = {a["title"] for p in extractor_inputs for a in p["articles"]}
    assert sent == {low["title"], "Bank withdraws quantum workload from production"}
    # The extractor reads the original passage, not the summary.
    assert all(a["text"] and "withdrew" in a["text"] for p in extractor_inputs for a in p["articles"])
    assert len(store.events) == 2 and not any(e["requires_review"] for e in store.events)

    # (2) The full extraction stage a week later reads them again from their
    # admissions, after 250 approved window articles.
    extractor_inputs.clear()
    monkeypatch.setattr(adb, "get_database_instance", lambda: Db())
    monkeypatch.setattr(wee, "_assessment_for", lambda db, t: ASSESSMENT)
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda *a, **k: None)
    res = run(wee.run_event_extraction(cadence="quarterly", period_label="Q4 2026", topics=[TOPIC],
                                       protocols={TOPIC: {SCEN: protocol([CHALLENGE])}}, judges=False))
    read_titles = [a["title"] for p in extractor_inputs for a in p["articles"]]
    assert len(read_titles) == 252
    assert low["title"] in read_titles and "Bank withdraws quantum workload from production" in read_titles
    cov = res["extraction"][TOPIC]
    assert cov["approved_in_window"] == 250 and cov["admitted"] == 2 and cov["read"] == 252
    assert wes.extraction_failures(res) == []
    assert len(store.events) == 2  # the re-read merged into the same rows

    # (3) The link judge keeps the extractor's counter links (its pure
    # resolution step, with a "keep" verdict standing in for the model).
    # The evidence lists count only source-checked rows; these stand in for
    # rows whose passages were checked.
    for e in store.events:
        e["retrieval"] = {**(e.get("retrieval") or {}), "grounding": "passage", "passages": [
            {"uri": "u", "capture_id": 1, "quote": "x" * 20, "start": 0, "end": 20, "check": "supports",
             "event_text_hash": wee.event_text_hash(e)}]}
    now = "2026-10-19T10:00:00+00:00"
    for e in store.events:
        todo = wee.links_to_decide(e["scenario_relevance"], [], text_hash=e["text_hash"])
        verdicts = {(x["scenario"].strip().lower(), x["direction"]): {"keep": True, "rationale": "states it"}
                    for x in todo}
        e["scenario_relevance"], _st = wee.resolve_links(e["scenario_relevance"], todo, verdicts, now=now,
                                                          decided_by="link judge", text_hash=e["text_hash"])
    newer = [{"id": 1000 + i, "topic": TOPIC, "actor": f"Vendor {i}", "action": "announced",
              "subject": "a roadmap", "event_date": f"2026-10-{1 + i % 16:02d}", "requires_review": False,
              "scenario_relevance": []} for i in range(60)]
    payload = sup._topic_data_payload(ASSESSMENT, named_events=newer + store.events, coverage=None)
    scen = next(s for s in payload["scenarios"] if s["name"] == SCEN)
    assert scen["n_counter"] == 2
    assert {e["actor"] for e in scen["events"] if e["direction"] == "counters"} == {"IBM", "Bank"}


# ---------------------------------------------------------------------------
# M1 verifier round (19 Oct): source-check holds show in coverage, a resume
# with a later as_of moves the window or refuses
# ---------------------------------------------------------------------------

def test_a_held_directed_search_counter_event_stays_on_its_scenarios_coverage():
    """Two challenging hits are admitted and extracted as counter events;
    the source check then says their source says nothing. The rows leave the
    counts, so coverage must name them, read incomplete and list them for
    the final-approval package."""
    texts = {"https://n.example/1": "Bank withdraws quantum workload. " * 40,
             "https://n.example/2": "Lab drops quantum production claim. " * 40}

    async def nf(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [
            {"uri": u, "title": f"IBM withdraws {i}", "summary": "s", "publication_date": "2026-10-02",
             "content": t, "news_source": "n.example"} for i, (u, t) in enumerate(texts.items())],
            executed_query=q)
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    spy = ExtractSpy(store, make_events=True)
    ctx = make_ctx(store, only(newsfirehose=nf), jev_by_title({"withdraws": "challenges"},
                                                             source_relation="says_nothing"),
                   extract=spy, budget={"newsfirehose": 1})
    out = run(wes.retrieve_for_protocols(ctx, wes.latest_protocols("quarterly", "Q4 2026", store=store)))
    assert out["handed_to_extraction"][TOPIC]["sent"] == 2 and len(store.events) == 2
    # The retrieval run's own source check held both rows.
    assert out["source_check"]["held"] == 2
    # A hand-set row with the same result keeps the editor's flag (the check
    # only notes it), so it is not counted as a hold.
    store.events.append({"id": 900, "topic": TOPIC, "actor": "IBM", "action": "paused", "subject": "pilot",
                         "source_urls": ["https://n.example/1"], "requires_review": True, "origin": "manual",
                         "retrieval": {"source_check": {"relation": "says_nothing", "hold": True,
                                                        "note": "hand-set row: review flag left as the editor set it"}},
                         "scenario_relevance": [{"scenario": SCEN, "direction": "counters"}]})
    held = [e for e in store.events if e["requires_review"] and e["id"] != 900]
    assert len(held) == 2
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    assert "2 counter events held out of the assessment: source says nothing" in cov["reasons"]
    assert cov["status"] == "incomplete"
    # The analyst's hold (900) is listed too, labelled as such.
    assert {h["event_id"] for h in cov["held_events"]} == {e["id"] for e in held} | {900}
    assert [h["relation"] for h in cov["held_events"] if h["event_id"] == 900] == ["analyst"]
    checked = [h for h in cov["held_events"] if h["event_id"] != 900]
    assert all(h["direction"] == "counters" and h["relation"] == "says_nothing"
               and h["found_by"] == "directed_search" and h["source_urls"] for h in checked)
    # A rejected link does not put the row on that scenario.
    for e in held:
        e["scenario_relevance"] = [{"scenario": SCEN, "direction": "counters", "rejected": True}]
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    assert [h["event_id"] for h in cov.get("held_events", [])] == [900]
    assert not any("source says nothing" in r for r in cov["reasons"])


def _done_through(store, *names):
    store.payload_sections["evidence_run"] = {
        "run_id": "r1", "topics": [TOPIC], "as_of": AS_OF.isoformat(),
        "stages": {n: {"status": "done"} for n in names}}


def _noop_stages(seen):
    def stage(name):
        def fn(cadence, period, topics, store, **kw):
            seen.append(name)
            return {}
        return fn
    return {s: stage(s) for s in wes.STAGES}


def test_a_resume_with_a_later_as_of_moves_the_stored_window_before_the_stages_run():
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    _done_through(store, "protocols")
    seen = []
    later = date(2026, 10, 24)
    st = run(wes.run_evidence_job("quarterly", "Q4 2026", topics=[TOPIC], as_of=later, store=store,
                                  stage_fns=_noop_stages(seen)))
    assert seen == [s for s in wes.STAGES if s != "protocols"]
    lp = wes.latest_protocols("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    assert wes.window_bounds(lp) == (START, later)
    assert st["as_of"] == later.isoformat() and st["window_advanced"][0]["as_of"] == [AS_OF.isoformat(),
                                                                                       later.isoformat()]


def test_a_resume_with_a_later_as_of_is_refused_when_done_stages_read_the_old_window():
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    _done_through(store, "protocols", "embed_rejects", "extraction")
    seen = []
    with pytest.raises(ValueError, match="--new-run"):
        run(wes.run_evidence_job("quarterly", "Q4 2026", topics=[TOPIC], as_of=date(2026, 10, 24), store=store,
                                 stage_fns=_noop_stages(seen)))
    assert seen == [] and store.payload_sections["evidence_run"]["as_of"] == AS_OF.isoformat()
    assert len(store.protocol_rows) == 1
    # A new run starts at the protocols stage, which moves the window itself.
    st = run(wes.run_evidence_job("quarterly", "Q4 2026", topics=[TOPIC], as_of=date(2026, 10, 24), store=store,
                                  stage_fns=_noop_stages(seen), new_run=True))
    assert seen[0] == "protocols" and st["as_of"] == "2026-10-24"


def test_a_resume_with_an_earlier_as_of_records_the_window_the_stages_use():
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    _done_through(store, "protocols")
    st = run(wes.run_evidence_job("quarterly", "Q4 2026", topics=[TOPIC], as_of=date(2026, 10, 1), store=store,
                                  stage_fns=_noop_stages([])))
    assert st["as_of"] == AS_OF.isoformat() and len(store.protocol_rows) == 1


# ---------------------------------------------------------------------------
# M1 verifier round 2 (19 Oct): the real extraction record, extractor drops,
# coverage after an outage
# ---------------------------------------------------------------------------

def test_job_order_hand_off_trusts_only_what_extraction_recorded(monkeypatch):
    """Starvation proof in job order, with the record run_event_extraction
    really writes (no hand-made read list).

    1. The full extraction stage reads 250 approved window articles (more
       than the old 200 cap) plus one well-aligned challenging article. A
       0.05-alignment challenging article is under its floor and not read.
    2. Directed search admits the low-alignment article, the well-aligned
       one, a decisive outside page and an outside page whose only event is
       dated before the window. The hand-off skips only the well-aligned
       article, which the record says was read, and sends the rest whatever
       their alignment or rank.
    3. The before-window drop is recorded on the ledger and in coverage.
    4. The per-topic payload the writers and the assessment read carries all
       three in-window counter events behind 60 newer events."""
    # Captures off by the operator's choice; a missing table would be an error.
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", "0")
    import app.database as adb
    from app.services import wiley_bundle_supervisor as sup
    from app.services import wiley_event_extraction as wee

    passage = "IBM withdrew its claim that a client ran quantum workloads in production. " * 30
    low = article("https://qc.example/low", "Quantum Computing", "IBM withdraws quantum production claim",
                  pub="2026-09-24", alignment=0.05, text=passage)
    well = article("https://qc.example/well", "Quantum Computing", "Lab withdraws quantum speed-up claim",
                   pub="2026-10-03", alignment=0.9, text="The lab withdrew its quantum speed-up claim. " * 30)
    window_corpus = [article(f"https://qc.example/n{i}", "Quantum Computing", f"Quantum note {i}",
                             pub=f"2026-10-{1 + i % 16:02d}", alignment=0.95, text="note " * 50)
                     for i in range(250)] + [well]
    store = FakeStore(corpus=[low, well], topic_counts={"Quantum Computing": 252}, assessment=ASSESSMENT)
    store.protocol_rows = _stored_protocol_rows(protocol([CHALLENGE]))
    pages = {"https://nf.example/decisive": ("Bank withdraws quantum workload from production", "2026-09-23",
                                             "A bank withdrew its quantum workload from production. " * 30),
             "https://nf.example/early": ("Firm withdraws old quantum pilot", "2026-09-25",
                                          "In August a firm withdrew its quantum pilot. " * 30)}

    async def nf(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [
            {"uri": u, "title": t, "summary": "short", "publication_date": d, "content": x,
             "news_source": "nf.example"} for u, (t, d, x) in pages.items()], executed_query=q)

    texts = {a["uri"]: a["text"] for a in window_corpus + [low]}
    store.article_text = lambda uri: texts.get(uri, "")

    extractor_inputs = []

    async def agent(name, payload):
        assert name == "wiley_event_extractor_agent"
        extractor_inputs.append(payload)
        evs = []
        for a in payload["articles"]:
            if "withdraws" in a["title"]:
                # The early page's only event happened before the window.
                day = "2026-08-01" if "old" in a["title"] else a["date"]
                evs.append({"actor": a["title"].split()[0], "action": "withdrew",
                            "subject": "quantum claim", "event_date": day, "date_basis": "stated",
                            "source_index": a["index"], "confidence": 0.9,
                            "scenario_relevance": [{"scenario": SCEN, "direction": "counters"}]})
        return {"events": evs}
    monkeypatch.setattr(sup, "_call_agent", agent)

    class Facade:
        def get_forecast_bundle_synthesis(self, c, p):
            return {"topics": [TOPIC], "payload": dict(store.payload_sections)}

        def list_window_articles(self, topics, start, as_of, min_alignment=0.3, **k):
            return [{**a, "content": a["text"]} for a in window_corpus + [low] if a["alignment"] > min_alignment]

        def count_window_articles_skipped(self, *a, **k):
            return {"low_alignment": 1}

        def list_article_admissions(self, c, p, wiley_topic=None):
            return [{"article_uri": u, "retrieval": adm["retrieval"]}
                    for (t, u), adm in store.admissions.items() if t == wiley_topic]

        def get_window_articles_by_uris(self, uris, **k):
            return [{**a, "content": a["text"]} for a in window_corpus + [low] if a["uri"] in uris]

        def set_bundle_payload_path(self, c, p, section, key, value):
            store.payload_sections.setdefault(section, {})[key] = value

        def record_article_admission(self, *a, **k):
            return True

        def upsert_extracted_event_ex(self, row, same_event=None):
            key = (row["topic"], row["actor_normalized"], row["action"], row["subject_normalized"],
                   row["event_date"])
            for e in store.events:
                if (e["topic"], e["actor_normalized"], e["action"], e["subject_normalized"],
                        e["event_date"]) == key:
                    return {"id": e["id"], "fate": "merged"}
            store.events.append({**row, "id": len(store.events) + 1})
            return {"id": len(store.events), "fate": "inserted"}

    class Db:
        facade = Facade()

    monkeypatch.setattr(adb, "get_database_instance", lambda: Db())
    monkeypatch.setattr(wee, "_assessment_for", lambda db, t: ASSESSMENT)
    monkeypatch.setattr(wee, "_sync_events_into_payload", lambda *a, **k: None)

    # (1) Full extraction first, as in the job.
    res = run(wee.run_event_extraction(cadence="quarterly", period_label="Q4 2026", topics=[TOPIC],
                                       protocols={TOPIC: {SCEN: protocol([CHALLENGE])}}, judges=False))
    rec = store.payload_sections["extraction_coverage"][TOPIC]
    assert res["extraction"][TOPIC]["read"] == 251 and wes.extraction_failures(res) == []
    assert len(rec["read_uri_digests"]) == 251
    assert wee.uri_digest(well["uri"]) in rec["read_uri_digests"]
    assert wee.uri_digest(low["uri"]) not in rec["read_uri_digests"]
    assert [e["actor"] for e in store.events] == ["Lab"]

    # (2) Directed search and the hand-off, reading that record.
    extractor_inputs.clear()

    async def hand_off_extract(topic, assessment, articles, **kw):
        return await wee.extract_events_for_articles(Db(), topic, assessment, articles, **kw)
    ctx = make_ctx(store, only(stored_ann=wes.provider_stored_ann, newsfirehose=nf),
                   jev_by_title({"withdraws": "challenges"}, source_relation="supports"),
                   extract=hand_off_extract, budget={"newsfirehose": 1})
    out = run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([CHALLENGE])}}))
    assert {u for (_t, u) in store.admissions} == {low["uri"], well["uri"], *pages}
    h = out["handed_to_extraction"][TOPIC]
    assert h["read_record"] == "recorded" and h["already_in_corpus"] == 1 and h["sent"] == 3
    sent = {a["title"] for p in extractor_inputs for a in p["articles"]}
    assert sent == {low["title"], *(t for t, _d, _x in pages.values())}
    assert all("withdr" in a["text"] for p in extractor_inputs for a in p["articles"])

    # (3) The before-window drop is kept, on the hand-off, the ledger and coverage.
    assert h["dropped"] == {"before_window": 1}
    assert h["outcomes"]["https://nf.example/early"] == {"events": 0, "dropped": {"before_window": 1}}
    nf_row = next(r for r in store.ledger if r["provider"] == "newsfirehose")
    assert nf_row["details"]["extraction_outcomes"]["https://nf.example/early"]["dropped"] == {"before_window": 1}
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    # The before-window event is kept as historical context (review 6), not left out.
    assert "extraction: 1 admitted hit gave only events dated before the window (1 event kept as historical " \
           "context, outside this period's counts)" in cov["limits"]

    # (4) The assessment input: every in-window counter event, behind 60 newer ones.
    # The before-window report is kept as a historical row, out of the deck.
    assert sorted(e["actor"] for e in store.events if e.get("include_in_deck") is not False) == ["Bank", "IBM", "Lab"]
    assert [e["event_state"] for e in store.events if e["actor"] == "Firm"] == ["historical"]
    # The evidence lists count only source-checked rows; these stand in for
    # rows whose passages were checked.
    for e in store.events:
        e["retrieval"] = {**(e.get("retrieval") or {}), "grounding": "passage", "passages": [
            {"uri": "u", "capture_id": 1, "quote": "x" * 20, "start": 0, "end": 20, "check": "supports",
             "event_text_hash": wee.event_text_hash(e)}]}
    now = "2026-10-19T10:00:00+00:00"
    for e in store.events:
        todo = wee.links_to_decide(e["scenario_relevance"], [], text_hash=e["text_hash"])
        verdicts = {(x["scenario"].strip().lower(), x["direction"]): {"keep": True, "rationale": "states it"}
                    for x in todo}
        e["scenario_relevance"], _st = wee.resolve_links(e["scenario_relevance"], todo, verdicts, now=now,
                                                          decided_by="link judge", text_hash=e["text_hash"])
    newer = [{"id": 1000 + i, "topic": TOPIC, "actor": f"Vendor {i}", "action": "announced",
              "subject": "a roadmap", "event_date": f"2026-10-{1 + i % 16:02d}", "requires_review": False,
              "scenario_relevance": []} for i in range(60)]
    payload = sup._topic_data_payload(ASSESSMENT, named_events=newer + store.events, coverage=None)
    scen = next(s for s in payload["scenarios"] if s["name"] == SCEN)
    assert scen["n_counter"] == 3
    assert {e["actor"] for e in scen["events"] if e["direction"] == "counters"} == {"IBM", "Bank", "Lab"}


def test_a_coverage_stage_outage_holds_no_row_and_blocks_the_build():
    """Jev goes down during the coverage stage's source check (default
    outage rule). No row is held, coverage names the unchecked events, the
    stage fails, and the build gate refuses until it is re-run."""
    from app.services import wiley_evidence_gates as gates
    corpus, events = _checkable_events(30)
    store = FakeStore(corpus=corpus)
    store.events = events
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    base = {"topic": TOPIC, "scenario_key": "nisq", "provider": "stored_ann", "protocol_version": 1,
            "fallback_of": None, "limit_n": 40, "admitted_n": 0, "details": {"run_id": "r"}}
    store.ledger = [{**base, "id": 1, "condition_id": "c1.s1", "intent": "support", "state": "succeeded",
                     "submitted_query": "a"},
                    {**base, "id": 2, "condition_id": "c1.x1", "intent": "challenge", "state": "zero_results",
                     "submitted_query": "b", "provider": "newsfirehose"},
                    {**base, "id": 3, "condition_id": "c1.d1", "intent": "discovery", "state": "zero_results",
                     "submitted_query": "d", "provider": "newsfirehose"}]
    store.payload_sections["evidence_run"] = {"run_id": "r", "stages": {
        s: {"status": "done"} for s in wes.STAGES if s != "coverage"}}
    import app.services.wiley_evidence_search as mod
    orig = mod._jev_system_one
    mod._jev_system_one = lambda *a: None
    try:
        st = run(wes.run_evidence_job("quarterly", "Q4 2026", stages=["coverage"], store=store))
    finally:
        mod._jev_system_one = orig
    assert st["stages"]["coverage"]["status"] == "failed" and "Jev outage" in st["stages"]["coverage"]["error"]
    assert sum(e["requires_review"] for e in events) == 0
    cov = store.payload_sections["coverage"][TOPIC][SCEN]
    assert cov["status"] == "incomplete" and cov["unchecked_events"] == 30
    assert any("30 live events of this topic have no current check" in r for r in cov["reasons"])
    msgs = gates._coverage_stage_gate(store.payload_sections["evidence_run"])
    assert len(msgs) == 1 and "coverage stage is failed" in msgs[0] and "Jev outage" in msgs[0]
    # Jev back: the stage finishes, every event has a current check, the gate passes.
    mod._jev_system_one = jev_by_title({}, source_relation="supports")
    try:
        st = run(wes.run_evidence_job("quarterly", "Q4 2026", stages=["coverage"], store=store))
    finally:
        mod._jev_system_one = orig
    assert st["stages"]["coverage"]["status"] == "done"
    assert store.payload_sections["coverage"][TOPIC][SCEN]["status"] == "executed_with_limits"
    assert gates._coverage_stage_gate(store.payload_sections["evidence_run"]) == []


def test_a_changed_event_reads_as_unchecked_until_checked_again():
    corpus, events = _checkable_events(2)
    store = FakeStore(corpus=corpus)
    store.events = events
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                jev_call=jev_by_title({}, source_relation="supports")))
    assert "unchecked_events" not in wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    events[0]["source_urls"] = events[0]["source_urls"] + ["https://qc.example/1"]  # a merge added a source
    events[1]["subject"] = "quantum pilot, rewritten"
    assert wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]["unchecked_events"] == 2


# ── 19 Oct (lead): holds of any origin and providers that never ran ──────────
def _cov_protocol():
    return {"version": 1, "window": {"start": "2026-09-21", "as_of": "2026-10-19"},
            "components": [{"id": "k1"}],
            "conditions": [{"id": "s1", "intent": "support", "component_id": "k1"},
                           {"id": "c1", "intent": "challenge", "component_id": "k1"}]}


def _cov_row(i, cond, intent, provider, state, error=None):
    return {"id": i, "protocol_version": 1, "condition_id": cond, "intent": intent, "provider": provider,
            "state": state, "submitted_query": f"q{i}", "limit_n": 10, "error": error, "details": {}}


def test_providers_that_never_ran_are_named_and_outside_silence_is_incomplete():
    from app.services.wiley_evidence_search import scenario_coverage
    rows = [_cov_row(1, "s1", "support", "stored_ann", "zero_results"),
            _cov_row(2, "c1", "challenge", "stored_ann", "zero_results"),
            _cov_row(3, "c1", "challenge", "newsfirehose", "not_run", "NewsFirehose key not configured"),
            _cov_row(4, "c1", "challenge", "thenewsapi", "not_run", "TheNewsAPI unavailable: x"),
            _cov_row(5, "s1", "support", "brightdata", "not_run", "Bright Data web access not configured on this site")]
    cov = scenario_coverage(_cov_protocol(), rows)
    assert cov["status"] == "incomplete"
    assert any("no outside news provider searched any challenge condition" in r for r in cov["reasons"])
    assert any(l.startswith("newsfirehose: not run on 1 of 1 queries (NewsFirehose key not configured)")
               for l in cov["limits"])
    assert any(l.startswith("brightdata: not run on 1 of 1") for l in cov["limits"])


def test_outside_challenge_search_that_ran_keeps_status():
    from app.services.wiley_evidence_search import scenario_coverage
    rows = [_cov_row(1, "s1", "support", "stored_ann", "zero_results"),
            _cov_row(2, "c1", "challenge", "newsfirehose", "zero_results"),
            _cov_row(3, "d1", "discovery", "newsfirehose", "zero_results")]
    cov = scenario_coverage(_cov_protocol(), rows)
    assert cov["status"] == "executed_with_limits"


def _held_out():
    return {"Quantum Advantage": {"S": {"status": "executed_with_limits", "reasons": [], "limits": []}}}


def test_extractor_hold_on_counter_is_listed_and_makes_incomplete():
    from app.services.wiley_evidence_search import _add_source_check_holds
    out = _held_out()
    ev = {"id": 9, "topic": "Quantum Advantage", "requires_review": True, "confidence": 0.55,
          "actor": "A", "action": "delayed", "subject": "roadmap", "source_urls": ["u"],
          "scenario_relevance": [{"scenario": "S", "direction": "counters", "candidate": True}],
          "retrieval": {"kind": "directed_search"}}
    _add_source_check_holds(out, [ev])
    cov = out["Quantum Advantage"]["S"]
    assert cov["status"] == "incomplete"
    assert cov["held_events"][0]["relation"] == "extractor"
    assert cov["held_events"][0]["direction"] == "counters"
    assert any("counter event held out of the assessment" in r for r in cov["reasons"])


def test_analyst_hold_is_listed_without_changing_status():
    from app.services.wiley_evidence_search import _add_source_check_holds
    out = _held_out()
    ev = {"id": 10, "topic": "Quantum Advantage", "requires_review": True, "origin": "manual",
          "actor": "A", "action": "b", "subject": "c",
          "scenario_relevance": [{"scenario": "S", "direction": "confirms"}]}
    _add_source_check_holds(out, [ev])
    cov = out["Quantum Advantage"]["S"]
    assert cov["status"] == "executed_with_limits"
    assert cov["held_events"][0]["relation"] == "analyst"


# ---------------------------------------------------------------------------
# 19 Oct review, group C (search and monitoring)
# ---------------------------------------------------------------------------

def _assessment_with_one_scenario():
    return {"topic": TOPIC, "id": "a1", "run_id": None, "summary": {"forecast_generated_at": "2026-09-21"},
            "scenario_verdicts": [{"verdict_label": "Inconclusive", "scenario_title": "NISQ", "horizon_type": "h1",
                                   "top_articles": {"deck_info": {"deck_key": "nisq", "deck_scenario_name": SCEN}}}]}


def test_topic_overlap_follows_nearness_not_topic_size():
    """Finding 0: the three nearest articles belong to the small topic; the
    large topic's articles are all further away. A size-based quota would
    hand the large topic most of the slots."""
    near = [article(f"https://qc.example/{i}", "Quantum Computing", "near") for i in range(3)]
    far = [article(f"https://geo.example/{i}", "Geopolitical Hotspots", "far") for i in range(60)]
    store = FakeStore(corpus=near + far, topic_counts={"Geopolitical Hotspots": 5194, "Quantum Computing": 40})
    p = protocol([SUPPORT, CHALLENGE])
    got = wes.measure_topic_overlap(store, lambda t: [0.0], p, START, AS_OF, per_condition=3)
    assert got == {"Quantum Computing": 3}
    assert store.ann_quotas == [{}, {}] and store.ann_global_k == 3


def test_checker_sees_each_sister_topic_definition_and_a_checker_failure_rechecks_the_same_protocol():
    """Findings 1 and 10."""
    store = FakeStore(topic_counts={"University Grants & Science Infrastructure Impact": 5})
    store._assessment = _assessment_with_one_scenario()
    calls = []
    checks = iter([{}, {"verdict": "pass", "issues": [], "source_topics": [
        {"topic": "University Grants & Science Infrastructure Impact", "include": True, "reason": "covers c1.x1"}]}])

    async def agent(name, payload):
        calls.append((name, payload))
        if name == "wiley_evidence_protocol_agent":
            return dict(RAW, conditions=RAW["conditions"] + [
                {"component": 1, "intent": "challenge", "text": "Firm scales quantum team", "observable": "o",
                 "queries": ["u v", "w x", "y z"]}])
        return next(checks)
    out = run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], as_of=AS_OF, store=store, call_agent=agent,
                                  embed=lambda t: [0.0]))
    names = [n for n, _ in calls]
    # The checker failed once: it ran again on the same protocol, the writer did not.
    assert names == ["wiley_evidence_protocol_agent", "wiley_evidence_protocol_checker_agent",
                     "wiley_evidence_protocol_checker_agent"]
    sister = calls[1][1]["proposed_source_topics"][0]
    assert sister["definition"] == "grants" and sister["measured_overlap"] == 0
    assert "discovery" in calls[1][1]["protocol"] and "alternatives" in calls[1][1]["protocol"]
    assert out[0]["status"] == "written" and out[0]["check"] == "pass"
    stored = store.protocol_rows[-1]["protocol"]
    assert stored["source_topics"] == [{"topic": "University Grants & Science Infrastructure Impact",
                                        "reason": "covers c1.x1"}]


def test_writer_failure_on_the_retry_keeps_the_checker_issues():
    store = FakeStore()
    store._assessment = _assessment_with_one_scenario()
    writes = iter([RAW, {}])

    async def agent(name, payload):
        if name == "wiley_evidence_protocol_agent":
            return next(writes)
        return {"verdict": "revise", "issues": [{"where": "claim", "problem": "a", "fix": "b"}] * 3,
                "source_topics": []}
    out = run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], as_of=AS_OF, store=store, call_agent=agent,
                                  embed=lambda t: [0.0]))
    check = store.protocol_rows[-1]["check_result"]
    assert check["verdict"] == "revise" and len(check["issues"]) == 3
    assert "writer returned nothing on attempt 2" in check["writer_error"]
    # Three checker issues plus the structural one (component c2 has no challenge).
    assert out[0]["open_issues"] == 4


def test_a_missing_model_alias_stops_the_protocols_stage_before_any_call(monkeypatch):
    """Finding 4: the error names the agent and the alias, and no paid call
    is made."""
    store = FakeStore()
    store._assessment = _assessment_with_one_scenario()
    monkeypatch.setattr(wes, "missing_agent_models",
                        lambda agents=wes.PROTOCOL_AGENTS: ["wiley_evidence_protocol_agent: claude-sonnet-5-5"])
    called = []

    async def paid(name, payload):
        called.append(name)
        return {}
    monkeypatch.setattr(wes, "_default_call_agent", paid)
    with pytest.raises(RuntimeError, match="claude-sonnet-5-5"):
        run(wes._stage_protocols("quarterly", "Q4 2026", [TOPIC], store))
    assert called == []


def test_protocol_agents_name_bedrock_models_this_site_has():
    """The writer is Sonnet 5.5 and the checker Opus 5, both in this tree's
    litellm config; no OpenAI alias."""
    from app.services.tool_loader import get_tool_loader
    models = {n: get_tool_loader().get_agent(n).metadata["model_config"]["model"] for n in wes.PROTOCOL_AGENTS}
    assert models == {"wiley_evidence_protocol_agent": "claude-sonnet-5-5",
                      "wiley_evidence_protocol_checker_agent": "claude-opus-5"}
    assert wes.missing_agent_models() == []


def test_a_condition_on_a_missing_component_is_dropped_and_sent_back():
    """Finding 11: a writer that numbers components from 1."""
    raw = {"claim": "c", "components": [{"claim": "a"}, {"claim": "b"}],
           "conditions": [{"component": 1, "intent": "support", "text": "on b", "queries": ["x y", "z w", "q r"]},
                          {"component": 2, "intent": "challenge", "text": "off the end",
                           "queries": ["x y", "z w", "q r"]}]}
    p = wes.normalise_protocol(raw, topic=TOPIC, scenario_key="k", scenario_name=SCEN,
                               window={"start": "2026-09-21", "as_of": "2026-10-17"})
    assert [(c["id"], c["text"]) for c in p["conditions"]] == [("c2.s1", "on b")]
    problems = wes.protocol_problems(p)
    # Named by its text: the retry's previous_protocol no longer holds it,
    # so a raw position would point at another condition.
    assert any("'off the end' refers to component 2, which does not exist" in x for x in problems)
    assert not any("conditions[" in x for x in problems)


def test_discovery_and_alternatives_are_kept_and_reach_the_controller_lane():
    """Finding 13: the controller's discovery lane reads the writer's own
    discovery searches when the protocol has them."""
    from app.services.wiley_assessment_controller import discovery_conditions
    raw = dict(RAW, discovery=[{"component": None, "text": "A new modality overtakes superconducting qubits",
                                "observable": "o", "queries": ["neutral atom milestone", "photonic qubit record"]}],
               alternatives=[{"explanation": "Pilots are marketing", "would_show": "no production use"}, "x"])
    p = wes.normalise_protocol(raw, topic=TOPIC, scenario_key="k", scenario_name=SCEN,
                               window={"start": "2026-09-21", "as_of": "2026-10-17"})
    assert p["discovery"] == [{"id": "d1", "intent": "discovery", "component_id": "c1",
                               "text": "A new modality overtakes superconducting qubits", "observable": "o",
                               "queries": ["neutral atom milestone", "photonic qubit record"]}]
    assert p["alternatives"][0] == {"explanation": "Pilots are marketing", "would_show": "no production use"}
    lane = discovery_conditions(p, TOPIC)
    assert [c["queries"] for c in lane] == [["neutral atom milestone", "photonic qubit record"]]


def test_newsfirehose_window_longer_than_90_days_goes_as_slices(monkeypatch):
    """Finding 2: the server would silently search only the last 90 days."""
    import types
    sent = []

    class Collector:
        api_key = "k"

        @staticmethod
        def _normalize_query(q):
            return q

        @staticmethod
        def _split_query_terms(q, max_terms=8):
            return [q]

        async def search_articles(self, q, topic=None, max_results=20, start_date=None, end_date=None, **k):
            sent.append((start_date.date(), end_date.date()))
            return []
    monkeypatch.setitem(sys.modules, "app.collectors.newsfirehose_collector",
                        types.SimpleNamespace(NewsFirehoseCollector=Collector))
    ctx = make_ctx(FakeStore(), {}, lambda *a: None)
    ctx.start, ctx.as_of = date(2026, 9, 21), date(2027, 1, 10)   # 112 days
    res = run(wes.provider_newsfirehose(ctx, "quantum", SUPPORT, 20))
    assert sent == [(date(2026, 9, 21), date(2026, 12, 16)), (date(2026, 12, 17), date(2027, 1, 10))]
    assert all((b - a).days + 1 <= wes.NEWSFIREHOSE_SLICE_DAYS for a, b in sent)
    assert res.state == "zero_results" and len(res.details["window_slices"]) == 2


class _TextFacade:
    """A facade that answers the raw-text query from a dict."""
    def __init__(self, texts):
        self.texts, self.sql = texts, []

    def _fetchone_with_rollback(self, stmt, params=None, mappings=False):
        self.sql.append(str(stmt))
        t = self.texts.get(params["u"])
        return None if t is None else {"raw_markdown": t}


def test_stored_text_is_raw_page_text_only_never_a_summary_or_a_scraper_error():
    """Findings 3 and 17, on the real DbStore query."""
    class Db:
        facade = _TextFacade({"https://a/1": "Real page text. " * 40,
                              "https://a/2": "Error scraping article: Unauthorized: Failed to scrape. Unauthorized",
                              "https://a/3": ""})
    s = wes.DbStore(Db())
    assert s.article_text("https://a/1").startswith("Real page text.")
    assert s.article_text("https://a/2") == "" and s.article_text("https://a/3") == ""
    assert s.article_text("https://a/none") == ""
    assert all("summary" not in q for q in Db.facade.sql)


def test_handoff_marks_a_stored_hit_with_no_page_text_and_never_sends_its_summary():
    hit = article("https://qc.example/1", "Quantum Computing", "IBM pauses pilot", text="")
    store = FakeStore(corpus=[hit], topic_counts={"Quantum Computing": 1})
    spy = ExtractSpy()
    ctx = make_ctx(store, only(stored_ann=wes.provider_stored_ann), jev_by_title({"IBM": "supports"}), extract=spy)
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    art = spy.calls[0]["articles"][0]
    assert art["content"] == "" and art["summary"] == "IBM pauses pilot"
    assert art["content_basis"] == "no_original_text"


def test_source_check_does_not_use_a_snapshot_summary_and_reports_a_failed_capture():
    store = FakeStore()
    store.admissions[(TOPIC, "https://o.example/1")] = {"reason": "r", "admitted_by": "x", "retrieval": {
        "article": {"title": "t", "summary": "IBM paused its quantum pilot. " * 30, "content": ""}}}
    store.admissions[(TOPIC, "https://o.example/2")] = {"reason": "r", "admitted_by": "x", "retrieval": {
        "article": {"title": "t", "summary": "s", "content": "Error scraping article: Payment Required"}}}
    store.events = [{"id": i, "topic": TOPIC, "actor": "IBM", "action": "paused", "subject": "pilot",
                     "source_urls": [u], "retrieval": {"run_id": "run1"}, "requires_review": False, "origin": "auto"}
                    for i, u in ((1, "https://o.example/1"), (2, "https://o.example/2"))]
    calls = []
    run(wes.source_check_new_events(make_ctx(store, only(), jev_by_title({}, calls=calls))))
    assert calls == []   # nothing to check against, so Jev is not asked
    assert {e["retrieval"]["source_check"]["verdict"] for e in store.events} == {"no_source_text"}
    assert not any(e["requires_review"] for e in store.events)
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)
    assert any("2 events of this topic were not checked against their source: no original text" in x
               for x in cov[TOPIC][SCEN]["limits"])


def test_rerunning_a_stage_sends_the_later_stages_back_to_pending():
    """Finding 5: a forced retrieval re-run, then a plain resume, runs the
    judges and coverage again."""
    store = FakeStore()
    ran = []

    def stage(name):
        def fn(cadence, period, topics, store, **kw):
            ran.append(name)
            return {"ok": name}
        return fn
    fns = {n: stage(n) for n in wes.STAGES}
    run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert ran == list(wes.STAGES)
    ran.clear()
    state = run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns,
                                     stages=["retrieval"], force=True))
    assert ran == ["retrieval"]
    assert state["stages"]["judges"]["status"] == "pending"
    assert state["stages"]["coverage"]["superseded"]["result"] == {"ok": "coverage"}
    assert state["stages"]["extraction"]["status"] == "done"
    ran.clear()
    run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert ran == ["judges", "coverage"]


def test_supplemental_search_rows_add_to_the_main_run_instead_of_replacing_it():
    """Finding 14: the controller's supplemental run has its own run id and
    only the verifier's extra conditions."""
    store = FakeStore()
    p = protocol([SUPPORT, CHALLENGE])
    store.protocol_rows = _stored_protocol_rows(p)
    base = {"topic": TOPIC, "scenario_key": "nisq", "protocol_version": 1, "fallback_of": None, "limit_n": 20,
            "admitted_n": 0, "submitted_query": "q"}
    store.ledger = [
        {**base, "id": 1, "condition_id": "c1.s1", "intent": "support", "provider": "stored_ann",
         "state": "succeeded", "details": {"run_id": "MAIN"}},
        {**base, "id": 2, "condition_id": "c1.x1", "intent": "challenge", "provider": "newsfirehose",
         "state": "zero_results", "details": {"run_id": "MAIN"}},
        {**base, "id": 5, "condition_id": "c1.d1", "intent": "discovery", "provider": "newsfirehose",
         "state": "zero_results", "details": {"run_id": "MAIN"}},
        {**base, "id": 3, "condition_id": "c1.s1x1", "intent": "challenge", "provider": "newsfirehose",
         "state": "succeeded", "admitted_n": 1, "details": {"run_id": "SUPP"}}]
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)[TOPIC][SCEN]
    assert cov["status"] == "executed_with_limits" and cov["run_ids"] == ["MAIN", "SUPP"]
    assert not any("never searched" in x for x in cov["reasons"]) and cov["admitted"] == 1
    # A later full run replaces the main one.
    store.ledger.append({**base, "id": 4, "condition_id": "c1.s1", "intent": "support", "provider": "stored_ann",
                         "state": "timeout", "details": {"run_id": "NEXT"}})
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)[TOPIC][SCEN]
    assert cov["run_ids"] == ["NEXT"] and cov["status"] == "incomplete"


def test_a_new_protocol_version_under_the_same_run_searches_again():
    """Finding 15."""
    async def one(ctx, q, c, limit):
        return wes.ProviderResult("zero_results", [], executed_query=q)
    store = FakeStore()
    ctx = make_ctx(store, only(stored_ilike=one), jev_by_title({}), extract=ExtractSpy())
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT], version=1)}}))
    sent_v1 = len([r for r in store.ledger if r["provider"] == "stored_ilike"])
    prior = list(store.ledger)
    ctx2 = make_ctx(store, only(stored_ilike=one), jev_by_title({}), extract=ExtractSpy())
    run(wes.retrieve_for_protocols(ctx2, {TOPIC: {SCEN: protocol([SUPPORT], version=2)}}, prior_rows=prior))
    v2 = [r for r in store.ledger if r["provider"] == "stored_ilike" and r["protocol_version"] == 2]
    assert sent_v1 == 3 and len(v2) == 3
    assert wes.scenario_coverage(protocol([SUPPORT], version=2), store.ledger)["conditions_searched"] == 1


def test_resume_for_one_topic_does_not_rebuild_another_topics_hits():
    """Finding 16."""
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT]))
    store.ledger = [{"id": 1, "topic": "Other Topic", "scenario_key": "o", "scenario_name": "O",
                     "condition_id": "c1.s1", "intent": "support", "provider": "newsfirehose", "round": 1,
                     "submitted_query": "q", "protocol_version": 1, "fallback_of": None, "state": "succeeded",
                     "admitted_n": 1, "details": {"run_id": "r1", "admitted_uris": ["https://b.example/1"]}}]
    spy = ExtractSpy()
    out = run(wes.run_directed_retrieval("quarterly", "Q4 2026", [TOPIC], run_id="r1", store=store,
                                         providers=only(), jev_call=jev_by_title({}), embed=lambda t: [0.0],
                                         rerank=no_rerank, extract=spy, retry_pause_s=0))
    assert "Other Topic" not in out["handed_to_extraction"]
    assert wes.failed_handoff_batches(out) == []


def test_coverage_clears_event_ids_the_duplicate_decider_merged_away():
    """Finding 18."""
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT]))
    store.ledger = [{"id": 1, "topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "condition_id": "c1.s1",
                     "intent": "support", "provider": "stored_ann", "submitted_query": "q", "protocol_version": 1,
                     "fallback_of": None, "state": "succeeded", "admitted_n": 1, "events_n": 1,
                     "link_outcomes": {"counters": 1},
                     "details": {"run_id": "r1", "admitted_uris": ["https://a/1"], "event_ids": [7]}}]
    # Event 7 merged into event 3, which now carries the source.
    store.events = [{"id": 3, "topic": TOPIC, "source_urls": ["https://a/1", "https://a/0"],
                     "scenario_relevance": [{"scenario": SCEN, "direction": "counters"}],
                     "retrieval": {}, "requires_review": False}]
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)[TOPIC][SCEN]
    assert store.ledger[0]["details"]["event_ids"] == [3] and cov["events"] == 1
    assert cov["link_outcomes"] == {"counters": 1}
    store.events = []
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)[TOPIC][SCEN]
    assert "event_ids" not in store.ledger[0]["details"] and store.ledger[0]["events_n"] == 0
    assert cov["events"] == 0 and store.ledger[0]["link_outcomes"] == {}


def test_a_passage_hold_is_named_as_such_on_coverage():
    """Finding 19."""
    e = {"id": 1, "topic": TOPIC, "requires_review": True, "origin": "auto",
         "retrieval": {"passage_hold": {"by": "passage_check", "reason": "quote not in capture"}}}
    assert wes._hold_cause(e) == ("no_passage", True)
    assert "word for word" in wes._HOLD_WORDS["no_passage"]


def test_hand_off_extraction_turns_captures_on_when_the_table_exists(monkeypatch):
    """Finding 27: the job's own hand-off grounds events in passages."""
    import app.database as adb
    from app.services import wiley_event_extraction as wee
    seen = {}

    async def fake(db, topic, assessment, articles, **kw):
        seen.update(kw)
        return {"batches": []}

    from app.services import wiley_source_capture as wsc

    class Facade:
        # wiley_source_capture's own table check: one positional row.
        def _fetchone_with_rollback(self, stmt, params=None, mappings=False):
            return ("wiley_source_captures" in str(stmt),)

    class Db:
        facade = Facade()
    monkeypatch.setattr(wee, "extract_events_for_articles", fake)
    monkeypatch.setattr(adb, "get_database_instance", lambda: Db())
    monkeypatch.setattr(wsc, "_TABLE_SEEN", False)
    monkeypatch.delenv("WILEY_SOURCE_CAPTURES", raising=False)
    run(wes._default_extract(TOPIC, {}, [], cadence="quarterly", period_label="Q4 2026"))
    assert seen["use_captures"] is True
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", "off")
    run(wes._default_extract(TOPIC, {}, [], cadence="quarterly", period_label="Q4 2026"))
    assert seen["use_captures"] is False


def test_coverage_base_is_the_evidence_job_not_the_controller():
    """The controller's main research searches the same conditions under its
    own run id after the weekly job. Coverage keeps the job's rows, with its
    failure, and adds the controller's rows on top."""
    store = FakeStore()
    p = protocol([SUPPORT, CHALLENGE])
    store.protocol_rows.append({"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 1,
                                "id": 1, "protocol": p, "check_result": None})
    base = {"topic": TOPIC, "scenario_key": "nisq", "condition_id": "c1.s1", "intent": "support",
            "provider": "newsfirehose", "submitted_query": "q", "protocol_version": 1, "fallback_of": None,
            "limit_n": 40, "admitted_n": 0, "round": 1}
    ch = {**base, "condition_id": "c1.x1", "intent": "challenge"}
    store.ledger = [{**base, "id": 1, "state": "succeeded", "details": {"run_id": "job"}},
                    {**ch, "id": 2, "state": "provider_error", "details": {"run_id": "job"}},
                    {**base, "id": 3, "state": "succeeded", "details": {"run_id": "ctl"}},
                    {**ch, "id": 4, "state": "succeeded", "details": {"run_id": "ctl"}}]
    store.payload_sections["evidence_run"] = {"run_id": "job", "stages": {}}
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    assert cov["run_ids"] == ["ctl", "job"]
    assert cov["status"] == "incomplete"
    # The history list counts as well, and an older job run stays out.
    rows = [{**base, "id": 1, "state": "timeout", "details": {"run_id": "job0"}}] + \
        [{**r, "id": r["id"] + 1} for r in store.ledger]
    jobs = wes.job_run_ids({"evidence_runs": [{"run_id": "job0"}, {"run_id": "job"}]})
    assert [r["id"] for r in wes.coverage_rows(p, rows, jobs)] == [2, 3, 4, 5]
    # Without the job's run ids the newest run searching the conditions wins.
    assert [r["id"] for r in wes.coverage_rows(p, rows)] == [4, 5]


# ---------------------------------------------------------------------------
# 19 Oct review 2, group C: search and monitoring fixes
# ---------------------------------------------------------------------------

def test_writer_retry_gets_the_protocol_the_checker_issues_describe():
    """Finding 0: the checker names parts by id and position; the writer's
    retry now receives that same normalised protocol."""
    store = FakeStore()
    store._assessment = _assessment_with_one_scenario()
    calls = []
    checks = iter([{"verdict": "revise", "issues": [{"where": "conditions[1] (c1.x1)", "problem": "x"}],
                    "source_topics": []},
                   {"verdict": "pass", "issues": [], "source_topics": []}])

    async def agent(name, payload):
        calls.append((name, dict(payload)))
        if name == "wiley_evidence_protocol_agent":
            return dict(RAW)
        return next(checks)
    run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], as_of=AS_OF, store=store, call_agent=agent,
                            embed=lambda t: [0.0]))
    writes = [p for n, p in calls if n == "wiley_evidence_protocol_agent"]
    checked = [p for n, p in calls if n == "wiley_evidence_protocol_checker_agent"]
    assert "previous_protocol" not in writes[0]
    assert writes[1]["checker_issues"][0]["where"] == "conditions[1] (c1.x1)"
    # Exactly what the checker read, ids included.
    assert writes[1]["previous_protocol"] == checked[0]["protocol"]
    assert writes[1]["previous_protocol"]["conditions"][1]["id"] == "c1.x1"


def test_writer_prompt_explains_previous_protocol():
    import pathlib
    text = pathlib.Path("data/auspex/agents/wiley_evidence_protocol_agent.md").read_text()
    assert "previous_protocol" in text and "conditions[9]" in text


def test_a_dropped_condition_goes_back_to_the_writer():
    """Finding 10: a bad intent or an empty text is an issue, not a silent drop."""
    raw = dict(RAW, conditions=RAW["conditions"] + [
        {"component": 1, "intent": "challenging", "text": "Firm scales team", "queries": ["a", "b", "c"]},
        {"component": 1, "intent": "challenge", "text": "  "}],
        discovery=[{"text": ""}])
    p = wes.normalise_protocol(raw, topic=TOPIC, scenario_key="n", scenario_name=SCEN,
                               window={"start": "2026-09-21", "as_of": "2026-10-17"})
    problems = wes.protocol_problems(p)
    assert any("'Firm scales team'" in x and "'challenging'" in x for x in problems)
    assert any("a condition with no text was dropped" in x for x in problems)
    assert any("a discovery search with no text was dropped" in x for x in problems)


def _one_hit_provider(title, *, pub="2026-10-01", url="https://n.example/a", content=""):
    async def prov(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [{"uri": url, "url": url, "title": title, "summary": title,
                                                 "content": content, "publication_date": pub, "stored": False,
                                                 "provider": "newsfirehose", "news_source": "n.example"}],
                                  executed_query=q)
    return prov


def _jev_probs(probs):
    """A fake Jev whose screening answer is a fixed probability table."""
    def call(state, questions, use_case):
        top = max(probs, key=probs.get)
        return {"answers": {"bearing": {"choice": top, "probabilities": dict(probs)}}}
    return call


def test_screened_out_and_undated_hits_keep_their_uri_and_a_likely_counter_is_admitted():
    """Finding 1: what screening or the date rule drops is listed, not only
    counted, and p(challenges) at the floor admits a hit whose top label is
    neutral."""
    store = FakeStore()
    one = only(newsfirehose=_one_hit_provider("firm cuts quantum programme"))
    ctx = make_ctx(store, one, _jev_probs({"neutral": 0.45, "challenges": 0.40, "supports": 0.15}))
    ctx.start, ctx.as_of = START, AS_OF
    row = run(wes._run_query(ctx, TOPIC, protocol([SUPPORT, CHALLENGE]), CHALLENGE, "newsfirehose", "q", 1))
    assert row["admitted_n"] == 1
    adm = store.admissions[(TOPIC, "https://n.example/a")]
    assert adm["reason"] == "directed_search:neutral:challenge_floor"
    assert adm["retrieval"]["admitted_on"] == "challenge_floor" and adm["retrieval"]["screen"] == "neutral"

    store = FakeStore()
    ctx = make_ctx(store, one, _jev_probs({"neutral": 0.8, "challenges": 0.1, "supports": 0.1}))
    ctx.start, ctx.as_of = START, AS_OF
    row = run(wes._run_query(ctx, TOPIC, protocol([SUPPORT, CHALLENGE]), CHALLENGE, "newsfirehose", "q", 1))
    assert row["admitted_n"] == 0
    assert row["details"]["screened_out"] == [{"uri": "https://n.example/a", "label": "neutral",
                                               "p": {"neutral": 0.8, "challenges": 0.1, "supports": 0.1}}]

    undated = only(newsfirehose=_one_hit_provider("x", pub=None))
    ctx = make_ctx(FakeStore(), undated, _jev_probs({"supports": 0.9}))
    ctx.start, ctx.as_of = START, AS_OF
    row = run(wes._run_query(ctx, TOPIC, protocol([SUPPORT, CHALLENGE]), CHALLENGE, "newsfirehose", "q", 1))
    assert row["details"]["date_rejected"] == [{"uri": "https://n.example/a", "why": "no_publication_date",
                                               "publication_date": None}]


def test_discovery_admits_an_on_subject_development_that_bears_neither_way():
    """Finding 18: the discovery lane keeps a neutral, on-subject hit; the
    support and challenge lanes do not."""
    disc = {"id": "d1", "component_id": "c1", "intent": "discovery", "text": "new entrant", "observable": "",
            "queries": ["new logical qubit service"]}
    for cond, admitted in ((disc, 1), (SUPPORT, 0)):
        store = FakeStore()
        ctx = make_ctx(store, only(newsfirehose=_one_hit_provider("new entrant launches service")),
                       _jev_probs({"neutral": 0.9, "irrelevant": 0.1}))
        ctx.start, ctx.as_of = START, AS_OF
        row = run(wes._run_query(ctx, TOPIC, protocol([SUPPORT, CHALLENGE]), cond, "newsfirehose", "q", 1))
        assert row["admitted_n"] == admitted
        if admitted:
            ret = store.admissions[(TOPIC, "https://n.example/a")]["retrieval"]
            assert ret["screen"] == "neutral" and ret["admitted_on"] == "discovery_on_subject"


def test_discovery_queries_run_and_newsfirehose_covers_every_condition():
    """Findings 5 and 4: discovery searches run in round 1, and the
    NewsFirehose per-intent budget is never below the number of conditions."""
    sent = []

    async def firehose(ctx, q, c, limit):
        sent.append((c["id"], q))
        return wes.ProviderResult("zero_results", [], executed_query=q)
    challenges = [{"id": f"c1.x{i}", "component_id": "c1", "intent": "challenge", "text": f"t{i}",
                   "observable": "", "queries": [f"q{i}a", f"q{i}b", f"q{i}c"]} for i in range(1, 11)]
    p = protocol([SUPPORT] + challenges)
    p["discovery"] = [{"id": f"d{i}", "component_id": "c1", "intent": "discovery", "text": f"d{i}",
                       "observable": "", "queries": [f"d{i}a", f"d{i}b", f"d{i}c", f"d{i}d"]} for i in (1, 2, 3)]
    store = FakeStore()
    ctx = make_ctx(store, only(newsfirehose=firehose), jev_by_title({}), budget={"newsfirehose": 8})
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: p}}))
    firsts = {cid for cid, q in sent if q.endswith("a")}
    # All ten challenge conditions got their first query, over the cap of 8.
    assert {f"c1.x{i}" for i in range(1, 11)} <= firsts
    assert sum(1 for cid, _ in sent if cid.startswith("c1.x")) == 10
    # Discovery ran too, round-robin, so d3 is not starved by d1 and d2.
    assert {"d1", "d2", "d3"} <= firsts
    disc_rows = [r for r in store.ledger if r["intent"] == "discovery" and r["provider"] == "newsfirehose"]
    assert any(r["state"] == "budget_exhausted" and r["details"]["budget_cap"] == 8 for r in disc_rows)
    cov = wes.scenario_coverage(p, store.ledger)
    assert cov["by_intent"]["discovery"]["conditions"] == 3


def test_handoff_shares_one_capture_budget_across_batches(monkeypatch):
    """Finding 3: outside hits get the window extraction's fetch allowance,
    one budget for the whole hand-off, not 0 fetches."""
    from app.services.wiley_source_capture import CaptureBudget
    seen = []

    async def extract(topic, assessment, articles, *, cadence, period_label, protocol=None, retrieval=None,
                      not_before=None, as_of=None, capture_budget=None):
        seen.append(capture_budget)
        return {"batches": [{"status": "ok"}]}
    monkeypatch.delenv("WILEY_CAPTURE_FETCHES", raising=False)
    store = FakeStore()
    ctx = make_ctx(store, only(), jev_by_title({}), extract=extract)
    for i in range(wes.EXTRACT_BATCH + 1):
        u = f"https://o.example/{i}"
        ctx.handoff.setdefault(TOPIC, {})[u] = {"article": {"uri": u}, "stored": False, "hits": []}
    run(wes._hand_off(ctx, {TOPIC: {SCEN: protocol([SUPPORT, CHALLENGE])}}))
    assert len(seen) == 2 and seen[0] is seen[1] and isinstance(seen[0], CaptureBudget)
    assert seen[0].fetches == 60


def test_default_extract_passes_the_capture_budget_through(monkeypatch):
    import app.database as adb
    from app.services import wiley_event_extraction as wee
    seen = {}

    async def fake(db, topic, assessment, articles, **kw):
        seen.update(kw)
        return {"batches": []}

    class Db:
        facade = None
    monkeypatch.setattr(wee, "extract_events_for_articles", fake)
    monkeypatch.setattr(adb, "get_database_instance", lambda: Db())
    monkeypatch.setenv("WILEY_SOURCE_CAPTURES", "0")
    marker = object()
    run(wes._default_extract(TOPIC, {}, [], cadence="quarterly", period_label="Q4 2026", capture_budget=marker))
    assert seen["capture_budget"] is marker


def test_captures_on_uses_the_source_capture_modules_rule(monkeypatch):
    """Finding 15: one env rule and one table check, wiley_source_capture's."""
    from app.services import wiley_source_capture as wsc
    asked = []
    monkeypatch.setattr(wsc, "captures_table_exists", lambda db=None: asked.append(db) or True)

    class Store:
        db = "the-db"
    monkeypatch.delenv("WILEY_SOURCE_CAPTURES", raising=False)
    assert wes.captures_on(Store()) is True and asked == ["the-db"]
    monkeypatch.setattr(wsc, "captures_disabled_by_env", lambda: True)
    assert wes.captures_on(Store()) is False and asked == ["the-db"]


def test_brightdata_dates_hits_before_fetching_and_skips_undated_ones(monkeypatch):
    """Finding 6: an undated page would be rejected unscreened, so it is not
    fetched; a dated one is."""
    import contextlib
    from app.services import brightdata_web
    fetched = []

    async def web_search(q, max_results=10, **kw):
        return {"articles": [{"title": "arXiv", "url": "https://arxiv.org/abs/2510.01234"},
                             {"title": "news", "url": "https://n.example/2026/10/05/logical-qubits"},
                             {"title": "feed", "url": "https://f.example/x", "published_date": "2026-10-06"}]}

    async def fetch_page(url, **kw):
        fetched.append(url)
        return {"text": "page text " * 50}
    monkeypatch.setattr(brightdata_web, "configured", lambda: True)
    monkeypatch.setattr(brightdata_web, "use_budget", lambda b: contextlib.nullcontext())
    monkeypatch.setattr(brightdata_web, "web_search", web_search)
    monkeypatch.setattr(brightdata_web, "fetch_page", fetch_page)
    ctx = make_ctx(FakeStore(), only(), jev_by_title({}))
    res = run(wes.provider_brightdata(ctx, "q", CHALLENGE, 5))
    assert fetched == ["https://n.example/2026/10/05/logical-qubits", "https://f.example/x"]
    by_url = {i["url"]: i for i in res.items}
    assert by_url["https://arxiv.org/abs/2510.01234"]["publication_date"] is None
    assert by_url["https://n.example/2026/10/05/logical-qubits"]["publication_date"] == "2026-10-05"
    assert by_url["https://f.example/x"]["date_basis"] == "provider"
    assert res.details["undated_not_fetched"] == 1


def test_keyword_search_without_the_reranker_is_failed_not_the_newest_twelve():
    """Finding 7: with the reranker down the keyword matches arrive newest
    first; screening the head would read only the last few days."""
    rows = [{"uri": f"https://s.example/{i}", "title": "quantum pilot paused", "summary": "s",
             "publication_date": f"2026-10-{i + 1:02d}", "topic": "Quantum Computing", "readable": True}
            for i in range(wes.SCREEN_K + 5)]
    store = FakeStore()
    store.keyword_search = lambda terms, s, a, limit: {"rows": rows, "truncated": False, "total": len(rows)}
    ctx = make_ctx(store, only(), jev_by_title({}))
    ctx.rerank = lambda text, cands: (cands, "unavailable")
    ctx.start, ctx.as_of = START, AS_OF

    def encoder_down(text):
        raise RuntimeError("encoder down")
    # With the encoder down as well there is no honest order: failed.
    ctx.embed = encoder_down
    res = run(wes.provider_stored_ilike(ctx, "quantum pilot paused", SUPPORT, 30))
    assert res.state == "failed" and res.items == [] and "rerank unavailable" in res.error
    # A short list fits the screening limit whole, so it still runs.
    store.keyword_search = lambda terms, s, a, limit: {"rows": rows[:3], "truncated": False, "total": 3}
    assert run(wes.provider_stored_ilike(ctx, "quantum pilot paused", SUPPORT, 30)).state == "succeeded"


def test_a_malformed_jev_answer_is_not_cached_and_a_cached_one_is_asked_again():
    """Findings 8 and 19."""
    store = FakeStore()
    replies = iter([{"answers": {"bearing": {"choice": "maybe"}}},
                    {"answers": {"bearing": {"choice": "supports", "probabilities": {"supports": 0.9}}}}])
    jev = wes.JevCache(store, lambda s, q, u: next(replies))
    hit = {"title": "t", "summary": "s", "content": ""}
    p = protocol([SUPPORT, CHALLENGE])
    first = wes.screen_hit(jev, p, SUPPORT, hit)
    assert first["label"] == "unscreened" and store.cache == {} and jev.failures == 1
    second = wes.screen_hit(jev, p, SUPPORT, hit)
    assert second["label"] == "supports" and len(store.cache) == 1
    # A bad answer cached before validation existed is asked again, not reused.
    key = next(iter(store.cache))
    store.cache[key] = {"bearing": {"choice": "maybe"}}
    jev2 = wes.JevCache(store, lambda s, q, u: {"answers": {"bearing": {"choice": "challenges"}}})
    assert wes.screen_hit(jev2, p, SUPPORT, hit)["label"] == "challenges"
    assert jev2.calls == 1 and jev2.hits == 0


def test_text_of_a_known_outside_hit_is_labelled_by_where_it_came_from():
    """Finding 9: a stored page wins and says so; with no stored page the
    provider's text is kept and labelled provider_text."""
    url = "https://k.example/a"
    for stored_text, want_basis, want_text in (("stored page body " * 40, "stored_page_text", "stored page"),
                                               ("", "provider_text", "provider body")):
        store = FakeStore(corpus=[article(url, "Quantum Computing", "IBM pauses", text=stored_text)])
        ctx = make_ctx(store, only(newsfirehose=_one_hit_provider("IBM pauses", url=url,
                                                                  content="provider body " * 40)),
                       jev_by_title({"IBM": "challenges"}))
        ctx.start, ctx.as_of = START, AS_OF
        run(wes._run_query(ctx, TOPIC, protocol([SUPPORT, CHALLENGE]), CHALLENGE, "newsfirehose", "q", 1))
        art = ctx.handoff[TOPIC][url]["article"]
        assert art["content_basis"] == want_basis and art["content"].startswith(want_text)


def test_a_row_the_passage_check_ruled_on_is_not_checked_again_on_other_text():
    """Finding 11: one check per row. A passage-checked row gets a record
    that defers to it (no Jev call, no second hold) and loses a hold an
    earlier source check set; a row with passages but no answer is checked
    on its capture text, not the stored page."""
    corpus, events = _checkable_events(2)
    calls = []
    store = FakeStore(corpus=corpus)
    store.events = events
    events[0]["requires_review"] = True
    events[0]["retrieval"] = {"passage_check": {"relation": "supports"},
                              "passages": [{"uri": events[0]["source_urls"][0], "capture_id": 7}],
                              "source_check": {"hold": True, "hold_set": True, "prior_requires_review": False,
                                               "relation": "says_nothing", "claim": "old"}}
    events[1]["retrieval"] = {"passage_check": {"relation": None, "error": "Jev did not answer"},
                              "passages": [{"uri": events[1]["source_urls"][0], "capture_id": 8}]}
    store.capture_text = lambda cid: ("Captured: IBM paused its quantum pilot 1. " * 30) if cid == 8 else ""
    seen_text = []
    good = jev_by_title({}, source_relation="supports")

    def jev(state, q, uc):
        calls.append(uc)
        seen_text.extend(s["text"] for s in state.get("sources") or [])
        return good(state, q, uc)
    out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", events))
    sc0 = events[0]["retrieval"]["source_check"]
    # Checker, 19 Oct: the earlier says_nothing hold was set by a full read,
    # so a passage answer alone no longer lifts it. Row 0 is read in full
    # once (its stored page; capture 7 is empty) and released on the pass.
    assert sc0["verdict"] == "supports" and sc0["passage_relation"] == "supports" and not sc0["hold"]
    assert sc0["full_text_urls"] == events[0]["source_urls"]
    assert events[0]["requires_review"] is False and out["released"] == 1
    assert calls == [wes.SOURCE_CHECK_USE_CASE, wes.SOURCE_CHECK_USE_CASE]
    assert sum(t.startswith("Captured:") for t in seen_text) == 1, "row 1 is checked on its capture text"
    assert sum(t.startswith("IBM paused") for t in seen_text) == 1
    # Unchanged on the next pass: nothing is asked again.
    run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", events))
    assert len(calls) == 2


def test_unscreened_hits_of_an_older_protocol_version_do_not_block_retrieval():
    """Finding 12."""
    store = FakeStore()
    old = {"id": 1, "topic": TOPIC, "scenario_key": "nisq", "condition_id": "c1.s1", "intent": "support",
           "provider": "newsfirehose", "submitted_query": "q", "protocol_version": 1, "round": 1,
           "fallback_of": None, "state": "failed", "admitted_n": 0,
           "details": {"run_id": "run1", "unscreened_not_admitted_n": 3}}
    store.ledger = [old]

    async def empty(ctx, q, c, limit):
        return wes.ProviderResult("zero_results", [], executed_query=q)
    ctx = make_ctx(store, only(stored_ann=empty), jev_by_title({}))
    res = run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT, CHALLENGE], version=2)}},
                                         prior_rows=[dict(old)]))
    assert res["unscreened_open"] == 0
    # The old row was not retried: round 2 reads only the current version.
    assert not any(r.get("fallback_of") == 1 for r in store.ledger)


def test_coverage_says_how_many_hits_went_unscreened_for_want_of_a_date():
    """Finding 13."""
    p = protocol([SUPPORT, CHALLENGE])
    rows = [{"id": 1, "condition_id": "c1.x1", "intent": "challenge", "provider": "brightdata", "state": "succeeded",
             "submitted_query": "q", "protocol_version": 1, "limit_n": 5, "fallback_of": None, "admitted_n": 0,
             "details": {"rejected_reasons": {"no_publication_date": 4}}}]
    cov = wes.scenario_coverage(p, rows)
    assert "4 hits were not screened: no publication date (the provider gave none and the URL has none)" \
        in cov["limits"]


def test_a_later_stage_never_runs_on_top_of_an_unfinished_one():
    """Finding 2: --stages coverage after the judges failed is refused, and
    so is a stage whose earlier stage a forced re-run sent back to pending."""
    store = FakeStore()
    ran = []
    fns = {n: (lambda n: (lambda *a, **k: ran.append(n) or {}))(n) for n in wes.STAGES}
    store.payload_sections["evidence_run"] = {
        "run_id": "r", "created_at": "2026-10-19T00:00:00+00:00", "topics": None,
        "stages": {**{n: {"status": "done"} for n in wes.STAGES[:4]}, "judges": {"status": "failed"}}}
    state = run(wes.run_evidence_job("quarterly", "Q4 2026", stages=["coverage"], store=store, stage_fns=fns))
    assert ran == [] and state["stages"]["coverage"]["status"] == "failed"
    assert state["stages"]["coverage"]["error"].startswith("earlier stage judges is failed")
    # Running judges and coverage together is fine.
    state = run(wes.run_evidence_job("quarterly", "Q4 2026", stages=["judges", "coverage"], store=store,
                                     stage_fns=fns))
    assert ran == ["judges", "coverage"] and state["stages"]["coverage"]["status"] == "done"


def test_a_resume_for_part_of_the_runs_topics_never_shrinks_the_run():
    """Finding 14, and review 6 finding 10: a subset call, forced or not,
    is refused, so no stage is marked done for topics it never ran on."""
    store = FakeStore()
    ran = []

    def stage(n):
        def fn(cadence, period, topics, store, **k):
            ran.append((n, topics))
            return {}
        return fn
    fns = {n: stage(n) for n in wes.STAGES}
    store.payload_sections["evidence_run"] = {
        "run_id": "r", "created_at": "2026-10-19T00:00:00+00:00", "topics": ["A", "B"],
        "stages": {**{n: {"status": "done"} for n in wes.STAGES[:2]}, "extraction": {"status": "failed"}}}
    for kw in ({}, {"force": True, "stages": ["extraction"]}):
        with pytest.raises(ValueError, match="covers A, B.*--new-run"):
            run(wes.run_evidence_job("quarterly", "Q4 2026", topics=["A"], store=store, stage_fns=fns, **kw))
    assert ran == []
    assert store.payload_sections["evidence_run"]["stages"]["extraction"]["status"] == "failed"
    # A resume with no topics runs on A and B; so does the same list.
    state = run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert ran == [(n, ["A", "B"]) for n in wes.STAGES[2:]] and state["topics"] == ["A", "B"]
    ran.clear()
    run(wes.run_evidence_job("quarterly", "Q4 2026", topics=["B", "A"], store=store, stage_fns=fns,
                             stages=["coverage"], force=True))
    assert ran == [("coverage", ["A", "B"])]


def test_a_skipped_judge_fails_the_judges_stage_in_the_job(monkeypatch):
    """Checker, 19 Oct: a judge marked incomplete left the judges stage done."""
    from app.services import wiley_event_extraction as wee

    async def ok(cadence, period, topics=None, **kw):
        return {"n": 1}

    async def skipped(cadence, period, topics=None, **kw):
        return {"skipped": "web search not configured"}
    for name in ("reconcile_events_for_bundle", "decide_duplicates_for_bundle", "judge_event_links_for_bundle",
                 "judge_event_window_for_bundle"):
        monkeypatch.setattr(wee, name, ok)
    monkeypatch.setattr(wee, "judge_event_precedence_for_bundle", skipped)
    monkeypatch.setenv("WILEY_PRECEDENCE_APPLY", "1")
    store = FakeStore()
    store.payload_sections["evidence_run"] = {
        "run_id": "r", "created_at": "2026-10-19T00:00:00+00:00", "topics": None,
        "stages": {n: {"status": "done"} for n in wes.STAGES[:4]}}
    state = run(wes.run_evidence_job("quarterly", "Q4 2026", store=store))
    assert state["stages"]["judges"]["status"] == "failed"
    assert "precedence (skipped" in state["stages"]["judges"]["error"]
    assert (state["stages"].get("coverage") or {}).get("status") != "done"


def test_a_resume_for_one_topic_of_an_all_topics_run_is_refused():
    """Checker, 19 Oct: a run recorded with topics None (all topics) was not
    protected, so a one-topic resume marked every stage done."""
    store = FakeStore()
    ran = []

    def stage(n):
        def fn(cadence, period, topics, store, **k):
            ran.append((n, topics))
            return {}
        return fn
    fns = {n: stage(n) for n in wes.STAGES}
    store.payload_sections["evidence_run"] = {
        "run_id": "r", "created_at": "2026-10-19T00:00:00+00:00", "topics": None,
        "stages": {**{n: {"status": "done"} for n in wes.STAGES[:3]}, "retrieval": {"status": "failed"}}}
    with pytest.raises(ValueError, match="covers all topics.*--new-run"):
        run(wes.run_evidence_job("quarterly", "Q4 2026", topics=["A"], store=store, stage_fns=fns))
    assert ran == []
    # A resume with no topics runs on the whole run, which stays all topics.
    state = run(wes.run_evidence_job("quarterly", "Q4 2026", store=store, stage_fns=fns))
    assert ran == [("retrieval", None), ("judges", None), ("coverage", None)] and state["topics"] is None


def test_serp_date_reads_the_result_dates_google_shows():
    today = date(2026, 10, 19)
    assert wes.serp_date("Mar 4, 2026", today) == "2026-03-04"
    assert wes.serp_date("4 Mar 2026", today) == "2026-03-04"
    assert wes.serp_date("September 30, 2026", today) == "2026-09-30"
    assert wes.serp_date("2026-10-01T08:00:00Z", today) == "2026-10-01"
    assert wes.serp_date("3 days ago", today) == "2026-10-16"
    assert wes.serp_date("2 weeks ago", today) == "2026-10-05"
    assert wes.serp_date("5 hours ago", today) == "2026-10-19"
    for vague in ("2 months ago", "last year", "Feb 30, 2026", "", None):
        assert wes.serp_date(vague, today) is None


def test_brightdata_uses_the_result_date_when_web_search_passes_it(monkeypatch):
    """Finding 6, our side: an arXiv page with no date in its URL is dated
    from the organic result's own date, then fetched and kept."""
    import contextlib
    from app.services import brightdata_web
    fetched = []

    async def web_search(q, max_results=10, **kw):
        return {"articles": [{"title": "arXiv", "url": "https://arxiv.org/abs/2510.01234", "date": "Oct 2, 2026"},
                             {"title": "co", "url": "https://co.example/news/roadmap", "date": "2 months ago"}]}

    async def fetch_page(url, **kw):
        fetched.append(url)
        return {"text": "page text " * 50}
    monkeypatch.setattr(brightdata_web, "configured", lambda: True)
    monkeypatch.setattr(brightdata_web, "use_budget", lambda b: contextlib.nullcontext())
    monkeypatch.setattr(brightdata_web, "web_search", web_search)
    monkeypatch.setattr(brightdata_web, "fetch_page", fetch_page)
    ctx = make_ctx(FakeStore(), only(), jev_by_title({}))
    res = run(wes.provider_brightdata(ctx, "q", CHALLENGE, 5))
    by_url = {i["url"]: i for i in res.items}
    assert by_url["https://arxiv.org/abs/2510.01234"]["publication_date"] == "2026-10-02"
    assert by_url["https://arxiv.org/abs/2510.01234"]["date_basis"] == "search_result_date"
    assert by_url["https://co.example/news/roadmap"]["publication_date"] is None
    assert fetched == ["https://arxiv.org/abs/2510.01234"] and res.details["undated_not_fetched"] == 1


# ---------------------------------------------------------------------------
# Review 3, group C (search and monitoring)
# ---------------------------------------------------------------------------

def test_keyword_search_records_uris_the_whole_word_filter_cut():
    """Finding 0: an ILIKE match inside a longer word is cut, but its URI is kept."""
    class Db(wes.DbStore):
        def __init__(self):
            pass

        def readable_expr(self):
            return "true"

        def _all(self, sql, params=None):
            return [{"uri": "u1", "title": "IBM unveils logical qubits", "summary": "", "rn": 1, "total": 2},
                    {"uri": "u2", "title": "Qubitization explained", "summary": "", "rn": 2, "total": 2}]
    got = Db().keyword_search(["qubit"], START, AS_OF, 30)
    assert [r["uri"] for r in got["rows"]] == ["u1"] and got["part_word_uris"] == ["u2"]


def test_stored_searches_rerank_off_the_event_loop_and_name_unscreened_candidates():
    """Findings 3 and 8: the cross-encoder runs in a worker thread, and the
    candidates cut after the rerank keep their URI and score."""
    import threading
    corpus = [article(f"https://qc.example/{i}", "Quantum Computing", "IBM pauses pilot") for i in range(20)]
    loop_thread = []

    def rerank(text, cands):
        loop_thread.append(threading.get_ident())
        return [{**c, "rerank_score": float(-i)} for i, c in enumerate(cands)], "ok"
    store = FakeStore(corpus=corpus, topic_counts={"Quantum Computing": 20})
    ctx = make_ctx(store, only(), jev_by_title({}))
    ctx.rerank = rerank
    ctx.start, ctx.as_of = START, AS_OF

    async def go():
        here = threading.get_ident()
        res = await wes.provider_stored_ann(ctx, "q", SUPPORT, 20)
        return here, res
    here, res = run(go())
    assert loop_thread and loop_thread[0] != here
    cut = res.details["not_screened"]
    assert len(cut) == 20 - wes.SCREEN_K and cut[0] == {"uri": "https://qc.example/12", "rerank_score": -12.0}


def test_default_rerank_does_not_load_the_model_when_the_site_has_it_off(monkeypatch):
    from app.retrieval import reranker

    def boom():
        raise AssertionError("model must not load with RERANK_ENABLED off")
    monkeypatch.setattr(reranker, "RERANK_ENABLED", False)
    monkeypatch.setattr(reranker, "_get_model", boom)
    cands = [{"title": "a"}, {"title": "b"}]
    assert wes._default_rerank("x", cands) == (cands, "unavailable")


def _stale_store():
    store = FakeStore()
    store._assessment = _assessment_with_one_scenario()
    p = protocol([SUPPORT, CHALLENGE])
    store.protocol_rows = [{"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 1, "id": 1,
                            "protocol": dict(p), "check_result": {"verdict": "pass"}}]
    return store


def test_a_protocol_from_an_older_prompt_is_rewritten_and_stamped():
    """Finding 1: a stored protocol with no stamp (or another prompt's) is
    not kept; the new version records the prompt hashes and models."""
    store = _stale_store()
    calls = []

    async def agent(name, payload):
        calls.append(name)
        if name == "wiley_evidence_protocol_agent":
            return RAW
        return {"verdict": "pass", "issues": [], "source_topics": []}
    out = run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], as_of=AS_OF, store=store, call_agent=agent,
                                  embed=lambda t: [0.0]))
    assert out[0]["status"] == "written" and out[0]["version"] == 2
    stored = store.protocol_rows[-1]["protocol"]
    stamp = wes.prompt_stamp()
    assert stored["prompts"] == stamp and stored["replaces_stale_prompt_version"] == 1
    assert all(v["sha256"] and v["model"] for v in stamp.values())
    assert stamp["wiley_evidence_protocol_checker_agent"]["model"] == "claude-opus-5"
    # Written by the current prompts: the next run keeps it with no call.
    calls.clear()
    again = run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], store=store, call_agent=agent,
                                    embed=lambda t: [0.0]))
    assert again[0]["status"] == "kept" and calls == []


def test_a_protocol_whose_checker_never_answered_is_checked_again_not_rewritten():
    """Finding 6: verdict 'failed' gets only a checker call, a new version
    with its decisions, and the same window."""
    store = _stale_store()
    row = store.protocol_rows[0]
    row["protocol"] = {**row["protocol"], "prompts": wes.prompt_stamp(),
                       "source_topics_review": {"current": ["Quantum Computing"], "proposed": [
                           {"topic": "University Grants & Science Infrastructure Impact", "reason": "labs"}]}}
    row["check_result"] = {"verdict": "failed", "error": "checker returned nothing", "attempts": 2}
    calls = []

    async def agent(name, payload):
        calls.append((name, payload))
        assert name == "wiley_evidence_protocol_checker_agent", "no rewrite"
        return {"verdict": "pass", "issues": [], "source_topics": [
            {"topic": "University Grants & Science Infrastructure Impact", "include": True, "reason": "ok"}]}
    out = run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], store=store, call_agent=agent,
                                  embed=lambda t: [0.0]))
    assert [n for n, _ in calls] == ["wiley_evidence_protocol_checker_agent"]
    assert calls[0][1]["proposed_source_topics"][0]["definition"] == "grants"
    assert out[0]["status"] == "rechecked" and out[0]["check"] == "pass"
    new = store.protocol_rows[-1]
    assert new["version"] == 2 and new["check_result"]["rechecked_from_version"] == 1
    assert new["protocol"]["window"] == row["protocol"]["window"]
    assert new["protocol"]["source_topics"] == [{"topic": "University Grants & Science Infrastructure Impact",
                                                 "reason": "ok"}]
    # A checker that is still down leaves the row as it was.
    row2 = dict(row, check_result={"verdict": "failed"})
    store.protocol_rows = [row2]

    async def down(name, payload):
        return None
    out = run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], store=store, call_agent=down,
                                  embed=lambda t: [0.0]))
    assert out[0]["status"] == "recheck_failed" and len(store.protocol_rows) == 1


def test_a_checker_answer_of_the_wrong_shape_is_a_failed_check_not_a_crash():
    store = FakeStore()
    store._assessment = _assessment_with_one_scenario()
    answers = iter(["not json", {"verdict": "pass", "issues": [], "source_topics": []}])

    async def agent(name, payload):
        if name == "wiley_evidence_protocol_agent":
            return RAW
        return next(answers)
    out = run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], as_of=AS_OF, store=store, call_agent=agent,
                                  embed=lambda t: [0.0]))
    assert out[0]["status"] == "written" and out[0]["check"] == "pass"


def test_a_supplemental_protocol_does_not_resend_the_writers_discovery_searches():
    """Finding 4: the verifier's counter-search searches only its own conditions."""
    p = dict(protocol([SUPPORT, CHALLENGE]), discovery=[{"id": "d1", "text": "new", "queries": ["x y"]}])
    assert [c["id"] for c in wes.protocol_conditions(p)] == ["c1.s1", "c1.x1", "d1"]
    supp = dict(p, conditions=[{**CHALLENGE, "id": "c1.s1x1", "supplemental_for": "f1"}])
    assert [c["id"] for c in wes.protocol_conditions(supp)] == ["c1.s1x1"]


def test_brightdata_records_failed_fetches_and_marks_cut_pages(monkeypatch):
    """Findings 5 and 16: a failed page fetch is named, and a page cut at the
    fetch limit says so."""
    import contextlib
    from app.services import brightdata_web

    async def web_search(q, max_results=10, **kw):
        return {"articles": [{"title": "a", "url": "https://n.example/2026/10/05/a"},
                             {"title": "b", "url": "https://n.example/2026/10/06/b"}]}

    async def fetch_page(url, **kw):
        if url.endswith("/a"):
            return {"url": url, "error": "HTTP 403"}
        return {"url": url, "text": "x" * brightdata_web.DEFAULT_MAX_CHARS}
    monkeypatch.setattr(brightdata_web, "configured", lambda: True)
    monkeypatch.setattr(brightdata_web, "use_budget", lambda b: contextlib.nullcontext())
    monkeypatch.setattr(brightdata_web, "web_search", web_search)
    monkeypatch.setattr(brightdata_web, "fetch_page", fetch_page)
    ctx = make_ctx(FakeStore(), only(), jev_by_title({}))
    res = run(wes.provider_brightdata(ctx, "q", CHALLENGE, 5))
    assert res.details["fetch_failed"] == [{"url": "https://n.example/2026/10/05/a", "error": "HTTP 403"}]
    assert res.details["fetch_failed_n"] == 1 and res.details["dated_by"]["url_or_page_metadata"] == 2
    b = next(i for i in res.items if i["url"].endswith("/b"))
    assert b["content_truncated"] is True and b["content_kind"] == "page_text"


def test_a_longer_text_for_the_same_url_replaces_a_snippet():
    """Finding 16: a snippet admitted first is replaced by the full text a
    later query brings, in the hand-off and the stored snapshot."""
    snippet = {"uri": "https://n.example/a", "url": "https://n.example/a", "title": "IBM pauses pilot",
               "summary": "s", "content": "short snippet", "content_kind": "excerpt", "content_truncated": True,
               "publication_date": "2026-10-01", "news_source": "n.example"}
    full = dict(snippet, content="full text " * 100, content_kind=None, content_truncated=None)
    assert wes._external_item(snippet, "thenewsapi")["content_kind"] == "excerpt"

    async def tna(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [dict(snippet)], executed_query=q)

    async def nf(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [dict(full)], executed_query=q)
    store = FakeStore()
    ctx = make_ctx(store, only(thenewsapi=tna, newsfirehose=nf), jev_by_title({"IBM": "supports"}))
    ctx.start, ctx.as_of = START, AS_OF
    p = protocol([SUPPORT])
    run(wes._run_query(ctx, TOPIC, p, SUPPORT, "thenewsapi", "q1", 1))
    run(wes._run_query(ctx, TOPIC, p, SUPPORT, "newsfirehose", "q2", 1))
    h = ctx.handoff[TOPIC]["https://n.example/a"]
    assert h["article"]["content"].startswith("full text") and len(h["hits"]) == 2
    assert store.admission_snapshot("q", "p", "https://n.example/a")["content"].startswith("full text")


def test_a_broadened_query_is_sent_after_round_one_spent_the_cap():
    """Finding 7: round 1 fills the NewsFirehose cap; the round-2 broadened
    query for an empty condition still goes out, and the row says so."""
    sent = []

    async def nf(ctx, q, c, limit):
        sent.append(q)
        return wes.ProviderResult("zero_results", [], executed_query=q)
    store = FakeStore()
    ctx = make_ctx(store, only(newsfirehose=nf), jev_by_title({}), budget={"newsfirehose": 1})
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    broad = [r for r in store.ledger if (r["details"] or {}).get("broadened_from")
             and r["provider"] == "newsfirehose"]
    assert broad and broad[0]["state"] == "zero_results" and broad[0]["details"]["over_cap_broadened"] == 1
    assert broad[0]["submitted_query"] in sent


def test_two_topics_with_the_same_scenario_key_have_their_own_budgets():
    """Finding 17: the second topic's scenario is not run on the first one's spent budget."""
    async def nf(ctx, q, c, limit):
        return wes.ProviderResult("zero_results", [], executed_query=q)
    store = FakeStore()
    ctx = make_ctx(store, only(newsfirehose=nf), jev_by_title({}), budget={"newsfirehose": 3})
    p1 = protocol([CHALLENGE])
    p2 = dict(protocol([CHALLENGE]), topic="Scientific Publishing")
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: p1}, "Scientific Publishing": {SCEN: p2}}))
    for t in (TOPIC, "Scientific Publishing"):
        rows = [r for r in store.ledger if r["topic"] == t and r["provider"] == "newsfirehose" and r["round"] == 1]
        assert {r["state"] for r in rows} == {"zero_results"}, t
        assert len(rows) == 3


def test_retrieval_stage_stops_before_the_period_check_when_jev_was_down(monkeypatch):
    """Finding 12."""
    called = []

    async def retrieval(*a, **k):
        return {"run_id": "r", "jev_outage": False, "unscreened_open": 0, "handed_to_extraction": {},
                "source_check": {"jev_outage": {"tries": 30, "fails": 30, "not_checked": 12, "error": "down"}}}

    async def period(*a, **k):
        called.append(1)
        return {}
    monkeypatch.setattr(wes, "run_directed_retrieval", retrieval)
    monkeypatch.setattr(wes, "source_check_period", period)
    with pytest.raises(RuntimeError, match="Jev outage during the source check: 30 of 30"):
        run(wes._stage_retrieval("quarterly", "Q4 2026", [TOPIC], FakeStore(), run_id="r"))
    assert called == []


def test_coverage_says_when_the_precedence_judge_did_not_run(monkeypatch):
    """Finding 11."""
    monkeypatch.delenv("WILEY_PRECEDENCE_APPLY", raising=False)
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    store.payload_sections["evidence_run"] = {"run_id": "r", "stages": {"judges": {"status": "done", "result": {
        "precedence": {"status": "not_run", "reason": "WILEY_PRECEDENCE_APPLY is not 1"}}}}}
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)[TOPIC][SCEN]
    assert any("earlier first announcement" in x for x in cov["limits"])
    monkeypatch.setenv("WILEY_PRECEDENCE_APPLY", "1")
    store.payload_sections["evidence_run"]["stages"]["judges"]["result"]["precedence"] = {"status": "ok"}
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)[TOPIC][SCEN]
    assert not any("earlier first announcement" in x for x in cov["limits"])


def test_coverage_counts_condition_keyword_rows_without_reading_them_as_searches():
    """Finding 18: the sweep's ledger rows are counted on the scenario, and
    do not make a never-searched condition look searched."""
    store = FakeStore()
    store.protocol_rows = _stored_protocol_rows(protocol([SUPPORT, CHALLENGE]))
    store.ledger = [{"id": 1, "topic": TOPIC, "scenario_key": "nisq", "condition_id": "c1.x1", "intent": "challenge",
                     "provider": "condition_keyword", "state": "succeeded", "results_n": 3, "admitted_n": 1,
                     "rejected_n": 2, "protocol_version": 1, "fallback_of": None, "submitted_query": "k",
                     "details": {"run_id": "condition_sweep:2026-10-19"}}]
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)[TOPIC][SCEN]
    assert cov["condition_keyword"] == {"sweep_rows": 1, "sweeps": 1, "hits": 3, "admitted": 1, "rejected": 2,
                                        "held_rows": 0}
    assert cov["status"] == "not_run"


def test_a_resumed_hand_off_keeps_the_hit_window_and_screen():
    """Finding 13: after a restart the rebuilt hit carries the protocol
    window and, from the stored admission, the screen label and rule."""
    async def nf(ctx, q, c, limit):
        return wes.ProviderResult("succeeded", [{"uri": "https://n.example/a", "url": "https://n.example/a",
                                                 "title": "IBM pauses pilot", "summary": "s", "content": "t" * 500,
                                                 "publication_date": "2026-10-01"}], executed_query=q)
    store = FakeStore()
    ctx = make_ctx(store, only(newsfirehose=nf), jev_by_title({"IBM": "supports"}))
    ctx.start, ctx.as_of = START, AS_OF
    p = protocol([SUPPORT])
    first = run(wes._run_query(ctx, TOPIC, p, SUPPORT, "newsfirehose", SUPPORT["queries"][0], 1))
    want = ctx.handoff[TOPIC]["https://n.example/a"]["hits"][0]
    ctx2 = make_ctx(store, only(), jev_by_title({}))
    wes._rebuild_handoff(ctx2, [dict(first)], {TOPIC: {SCEN: p}})
    hit = ctx2.handoff[TOPIC]["https://n.example/a"]["hits"][0]
    assert hit["window"] == want["window"] == {"start": START.isoformat(), "as_of": AS_OF.isoformat()}
    assert hit["screen"] == "supports" and hit["admitted_on"] == want["admitted_on"]
    assert hit["screen_p"] == want["screen_p"]


# ---------------------------------------------------------------------------
# Review 3 checker round: stale prompts, over-cap queries, ledger audit lists
# ---------------------------------------------------------------------------

def test_prompt_stamp_hashes_the_loaded_prompt_not_the_file_on_disk(monkeypatch):
    """A prompt edited in memory (what _call_agent sends) changes the stamp;
    the file on disk is not read."""
    from app.services.tool_loader import get_tool_loader
    before = wes.prompt_stamp()
    agent = get_tool_loader().get_agent("wiley_evidence_protocol_agent")
    monkeypatch.setattr(agent, "file_path", None)
    assert wes.prompt_stamp() == before
    monkeypatch.setattr(agent, "content", agent.content + "\nOne more rule.")
    after = wes.prompt_stamp()
    assert after["wiley_evidence_protocol_agent"]["sha256"] != before["wiley_evidence_protocol_agent"]["sha256"]
    assert after["wiley_evidence_protocol_checker_agent"] == before["wiley_evidence_protocol_checker_agent"]


def test_latest_protocols_flags_a_stale_prompt_and_coverage_names_it():
    """Finding 1 (checker): every reader of latest_protocols sees the flag,
    and coverage says which older prompt wrote the protocol."""
    store = FakeStore()
    old = {**protocol([SUPPORT, CHALLENGE]), "prompts": {"wiley_evidence_protocol_agent": {
        "sha256": "abc123def4567890", "model": "claude-sonnet-5-5"}}}
    store.protocol_rows = [{"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 3, "id": 1,
                            "protocol": old, "check_result": {"verdict": "pass"}}]
    p = wes.latest_protocols("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    assert p["stale_prompt"] is True
    cov = wes.scenario_coverage(p, [])
    line = [r for r in cov["reasons"] if "older protocol prompt" in r]
    assert line and "protocol v3" in line[0] and "abc123def456" in line[0]
    # No stamp at all reads stale too, and says so.
    store.protocol_rows[0]["protocol"] = protocol([SUPPORT, CHALLENGE])
    p = wes.latest_protocols("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    assert p["stale_prompt"] and "no prompt stamp" in wes.stale_prompt_reason(p)
    # Stamped by the current prompts: no flag, no reason.
    store.protocol_rows[0]["protocol"] = {**protocol([SUPPORT, CHALLENGE]), "prompts": wes.prompt_stamp()}
    p = wes.latest_protocols("quarterly", "Q4 2026", store=store)[TOPIC][SCEN]
    assert p["stale_prompt"] is False
    assert not any("older protocol prompt" in r for r in wes.scenario_coverage(p, [])["reasons"])


def test_coverage_counts_broadened_queries_sent_past_the_cap():
    """New problem 2: the over-cap broadened query is a limit line, not just a ledger detail."""
    async def nf(ctx, q, c, limit):
        return wes.ProviderResult("zero_results", [], executed_query=q)
    store = FakeStore()
    ctx = make_ctx(store, only(newsfirehose=nf), jev_by_title({}), budget={"newsfirehose": 1})
    p = protocol([SUPPORT])
    run(wes.retrieve_for_protocols(ctx, {TOPIC: {SCEN: p}}))
    assert any((r["details"] or {}).get("over_cap_broadened") for r in store.ledger)
    cov = wes.scenario_coverage(p, store.ledger)
    assert any(x.startswith("newsfirehose: 1 broadened query was sent past the declared cap of 1")
               for x in cov["limits"])


class _SqlFacade:
    def __init__(self):
        self.sql = []

    def _fetchall_with_rollback(self, stmt, params, mappings=True):
        self.sql.append(str(stmt))
        return [{"id": 1, "details": {"a": 1}, "link_outcomes": None}]

    def _execute_with_rollback(self, stmt, params):
        self.sql.append(str(stmt))


def test_ledger_rows_leaves_the_audit_lists_in_the_table_and_updates_keep_them():
    """New problem 3: the period-wide read does not carry not_screened or
    part_word_uris, and a details write-back from those rows keeps the
    stored lists (checked against wiley_pilot with PREPARE, read only)."""
    class Db:
        facade = _SqlFacade()
    s = wes.DbStore(Db())
    s.ledger_rows("quarterly", "2026-Q4")
    q = Db.facade.sql[-1]
    assert "SELECT *" not in q and "details - 'not_screened' - 'part_word_uris' - 'decisions' AS details" in q
    assert all(c in q for c in wes.DbStore._LEDGER_COLS)
    s.ledger_rows("quarterly", "2026-Q4", full=True)
    assert Db.facade.sql[-1].startswith("SELECT * FROM wiley_evidence_ledger")
    s.update_ledger(7, {"events_n": 1, "details": {"event_ids": [3]}})
    u = Db.facade.sql[-1]
    assert "details = CAST(:details AS jsonb) || jsonb_strip_nulls(jsonb_build_object(" in u
    assert "'not_screened', details -> 'not_screened'" in u and "events_n = :events_n" in u


def test_keyword_matches_are_ordered_by_embedding_similarity_when_the_cross_encoder_is_off():
    """Checker new problem 1: wiley.aunoo.ai has the reranker off. A query
    with more matches than Jev screens is ordered by embedding similarity to
    the condition (stored embeddings where there are some, embedded here
    otherwise), not failed and not the newest twelve; coverage says so."""
    n = wes.SCREEN_K + 6
    rows = [{"uri": f"https://s.example/{i}", "title": f"quantum pilot paused {i}", "summary": "s",
             "publication_date": f"2026-10-{i + 1:02d}", "topic": "Quantum Computing", "readable": True}
            for i in range(n)]
    store = FakeStore()
    store.keyword_search = lambda terms, s, a, limit: {"rows": rows, "truncated": False, "total": n}
    # The older half has stored embeddings (distance grows with recency);
    # the newer half has none and is embedded from its title.
    stored = {f"https://s.example/{i}": 0.01 * i for i in range(n // 2)}
    asked = []

    def distances(vec, uris):
        asked.append(list(uris))
        return {u: d for u, d in stored.items() if u in uris}
    store.embedding_distances = distances
    ctx = make_ctx(store, only(), jev_by_title({}))
    ctx.rerank = lambda text, cands: (cands, "unavailable")
    ctx.start, ctx.as_of = START, AS_OF
    # The condition points along x; unembedded titles point away from it.
    ctx.embed = lambda t: [1.0, 0.0] if "pilot paused" not in t else [0.0, 1.0]
    res = run(wes.provider_stored_ilike(ctx, "quantum pilot paused", SUPPORT, 30))
    assert res.state == "succeeded" and len(res.items) == wes.SCREEN_K
    assert asked and len(asked[0]) == n
    # Nearest first: the stored, near ones lead, oldest (nearest) first.
    assert [it["uri"] for it in res.items[:3]] == [f"https://s.example/{i}" for i in range(3)]
    d = res.details
    assert d["rerank"] == "embedding_similarity" and d["rerank_unavailable"] == "unavailable"
    assert d["stored_embeddings_n"] == n // 2 and d["embedded_now_n"] == n - n // 2
    assert len(d["not_screened"]) == n - wes.SCREEN_K
    assert all("similarity_distance" in x for x in d["not_screened"])
    row = {**_cov_row(1, SUPPORT["id"], "support", "stored_ilike", "succeeded"),
           "results_n": len(res.items), "details": d}
    cov = wes.scenario_coverage(protocol([SUPPORT]), [row])
    assert any("ordered by embedding similarity to the condition" in x for x in cov["limits"])


def test_url_dates_in_a_slug_are_read():
    """Checker minor 2: a Reuters-style URL ends in -YYYY-MM-DD/."""
    assert wes.guess_publication_date("https://www.reuters.com/tech/ibm-qubits-2026-10-19/", "") == "2026-10-19"
    assert wes.guess_publication_date("https://x.example/news/2026-10-19.html", "") == "2026-10-19"
    assert wes.guess_publication_date("https://x.example/a-2026-13-40/", "") is None


# ---------------------------------------------------------------------------
# Review 6, group C (19 Oct): source check, protocols, Bright Data, hand-off
# ---------------------------------------------------------------------------

import json  # noqa: E402

_SA, _SB = "https://qc.example/a", "https://qc.example/b"


def _two_source_event(*, prel="supports", passages=None, prev=None, requires_review=False):
    ret = {"passage_check": {"relation": prel},
           "passages": passages if passages is not None else [{"uri": _SA, "capture_id": 7, "check": "supports"}]}
    if prev:
        ret["source_check"] = prev
    return {"id": 1, "topic": TOPIC, "actor": "IBM", "action": "paused", "subject": "quantum pilot",
            "source_urls": [_SA, _SB], "retrieval": ret, "requires_review": requires_review,
            "origin": "auto", "hand_fields": []}


def _two_source_store(event):
    store = FakeStore(corpus=[article(_SA, "Quantum Computing", "a", text="A text: IBM paused its pilot. " * 30),
                              article(_SB, "Quantum Computing", "b", text="B text: IBM paused its pilot. " * 30)])
    store.events = [event]
    return store


def _reading_jev(relation):
    seen = []
    base = jev_by_title({}, source_relation=relation)

    def call(state, q, uc):
        seen.append([s["text"][:6] for s in state.get("sources") or []])
        return base(state, q, uc)
    return call, seen


_CONTRA_HOLD = {"hold": True, "hold_set": True, "prior_requires_review": False, "relation": "contradicts",
                "verdict": "contradicts", "reason": "source contradicts", "claim": "old wording"}


def test_a_source_with_no_passage_is_read_in_full_and_only_a_pass_releases_the_hold():
    """Major: a merged-in source B has no pinned passage. On a row with no
    hold, the check reads B only (A's passage was read as stating the
    event). On a row this check held after a full read, every source is read
    in full (checker, 19 Oct), and the hold comes off only when that passes."""
    for relation, want_review in (("supports", False), ("contradicts", True)):
        e = _two_source_event()
        store = _two_source_store(e)
        jev, seen = _reading_jev(relation)
        run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
        sc = e["retrieval"]["source_check"]
        assert seen and all(t == ["B text"] for t in seen), "only B is read"
        assert sc["full_text_urls"] == [_SB] and sc["passage_checked_urls"] == [_SA]
        assert sc["passage_relation"] == "supports" and sc["verdict"] == relation
        assert e["requires_review"] is want_review
    for relation, want_review in (("supports", False), ("contradicts", True)):
        e = _two_source_event(prev=dict(_CONTRA_HOLD), requires_review=True)
        store = _two_source_store(e)
        jev, seen = _reading_jev(relation)
        out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
        sc = e["retrieval"]["source_check"]
        assert seen and set(seen[0]) == {"A text", "B text"}, "a held row is read in full on every source"
        assert sc["full_text_urls"] == [_SA, _SB] and sc["passage_checked_urls"] == [_SA]
        assert sc["passage_relation"] == "supports" and sc["verdict"] == relation
        assert e["requires_review"] is want_review
        assert out["released"] == (1 if relation == "supports" else 0)
        if relation == "contradicts":
            assert sc["hold"] and sc["hold_set"] is True and sc["prior_requires_review"] is False


def test_sources_that_only_say_nothing_do_not_hold_a_passage_grounded_event():
    """18 Nov 2026 (wileytest event 20078): source A has a pinned passage the
    passage check read as stating the event; merged-in source B, read in
    full, says nothing about it. B is a source that does not report this
    event, not evidence against it: the row is passage_checked, not held, and
    B is named in silent_sources. A source that contradicts still holds."""
    e = _two_source_event()
    store = _two_source_store(e)
    jev, seen = _reading_jev("says_nothing")
    out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
    sc = e["retrieval"]["source_check"]
    assert seen and all(t == ["B text"] for t in seen), "only B is read in full"
    assert sc["relation"] == "passage_checked" and sc["verdict"] == "passage_checked" and not sc["hold"]
    assert sc["silent_sources"] == [_SB] and sc["passage_grounded_urls"] == [_SA]
    assert sc["full_read"]["relation"] == "says_nothing"
    assert e["requires_review"] is False and out["held"] == 0
    from app.services.wiley_event_extraction import _held_by_source_check
    assert not _held_by_source_check(e), "a re-extraction merge must not read it as held"


def test_a_says_nothing_hold_on_a_passage_grounded_event_is_rechecked_and_released():
    """A row the old rule held (says_nothing, hold_set) with its passage
    unchanged is not skipped as unchanged: it is read again and released."""
    prev = {"hold": True, "hold_set": True, "prior_requires_review": False, "relation": "says_nothing",
            "verdict": "says_nothing", "reason": "source says_nothing"}
    e = _two_source_event(prev=dict(prev), requires_review=True)
    prev.update(claim=wes.event_claim(e), sources_hash=wes.sources_hash(e), passage_relation="supports")
    e["retrieval"]["source_check"] = dict(prev)
    store = _two_source_store(e)
    jev, seen = _reading_jev("says_nothing")
    out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
    sc = e["retrieval"]["source_check"]
    assert out["skipped_unchanged"] == 0 and seen, "checked again, not skipped"
    assert sc["relation"] == "passage_checked" and not sc["hold"]
    assert out["released"] == 1 and e["requires_review"] is False
    # Run again: now unchanged under the new rule, so skipped.
    jev2, seen2 = _reading_jev("says_nothing")
    out2 = run(wes._source_check_events(store, wes.JevCache(store, jev2), "quarterly", "Q4 2026", [e]))
    assert out2["skipped_unchanged"] == 1 and not seen2


def test_says_nothing_still_holds_an_event_with_no_supporting_passage():
    e = _two_source_event(passages=[])
    store = _two_source_store(e)
    jev, _seen = _reading_jev("says_nothing")
    run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
    sc = e["retrieval"]["source_check"]
    assert sc["relation"] == "says_nothing" and sc["hold"] and e["requires_review"] is True
    assert "silent_sources" not in sc


def test_reconcile_restamped_passages_do_not_release_a_full_text_hold():
    """Checker, 19 Oct: reconcile re-checks the passage against the new
    wording and stamps it current, so every source counts as supported. The
    old full-text hold must still need a full read before it comes off."""
    from app.services.wiley_event_extraction import event_text_hash
    for relation, want_review, want_released in (("contradicts", True, 0), ("supports", False, 1)):
        e = _two_source_event(prev=dict(_CONTRA_HOLD), requires_review=True)
        e["source_urls"] = [_SA]
        th = event_text_hash(e)
        e["text_hash"] = th
        e["retrieval"]["passages"][0]["event_text_hash"] = th
        store = _two_source_store(e)
        jev, seen = _reading_jev(relation)
        out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
        sc = e["retrieval"]["source_check"]
        assert seen and seen[0] == ["A text"], "A is read in full, not passage-checked"
        assert "passage_checked" not in out["by_relation"]
        assert out["released"] == want_released and e["requires_review"] is want_review
        assert sc["full_text_urls"] == [_SA]


def test_owned_full_text_hold_test_reads_only_holds_this_check_set():
    assert wes._owned_full_text_hold(dict(_CONTRA_HOLD))
    assert wes._owned_full_text_hold({"hold": True, "hold_set": True, "reason": "check_failed"})
    assert wes._owned_full_text_hold({"hold": True, "hold_set": True, "verdict": "says_nothing"})
    assert not wes._owned_full_text_hold({**_CONTRA_HOLD, "hold_set": False})
    assert not wes._owned_full_text_hold({**_CONTRA_HOLD, "hold": False})
    assert not wes._owned_full_text_hold({"hold": True, "hold_set": True, "verdict": "supports"})
    assert not wes._owned_full_text_hold(None)


def test_summary_only_hits_of_a_failed_attempt_still_reach_coverage():
    """Checker, 19 Oct: a failed attempt stores no stage result, and the
    resume does not resend its finished chunks. The per-hit flag on the
    ledger rows keeps their summary-only hits on coverage."""
    u1, u2, u3 = "https://o.example/1", "https://o.example/2", "https://o.example/3"
    attempt = {"n": 0}

    async def extract(topic, assessment, articles, **kw):
        attempt["n"] += 1
        uris = [a["uri"] for a in articles]
        return {"batches": [{"status": "ok"}], "events_persisted": 0,
                "summary_only_articles": sum(1 for u in uris if u != u3),
                "by_uri": {u: {"events": 0, "dropped": {}} for u in uris},
                "capture_reads": [{"uri": u, "sent_chars": 0 if u != u3 else 900} for u in uris]}
    store = FakeStore()
    store.insert_ledger({"topic": TOPIC, "scenario_key": "nisq", "provider": "brightdata", "state": "done",
                         "details": {"run_id": "run1", "admitted_uris": [u1, u2, u3]}})
    ctx = make_ctx(store, only(), jev_by_title({}), extract=extract)
    # Attempt 1 extracts u1 and u2 (both summary-only); its stage result is lost.
    ctx.handoff[TOPIC] = {u: {"article": {"uri": u}, "stored": False, "hits": []} for u in (u1, u2)}
    handed = run(wes._hand_off(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    wes._mark_extracted(ctx, store.ledger_rows("quarterly", "Q4 2026"), handed)
    # The resume sends u3 only (captured); its result counts no summary-only hit.
    ctx.handoff[TOPIC] = {u3: {"article": {"uri": u3}, "stored": False, "hits": []}}
    handed2 = run(wes._hand_off(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))
    wes._mark_extracted(ctx, store.ledger_rows("quarterly", "Q4 2026"), handed2)
    assert handed2[TOPIC]["summary_only_articles"] == 0
    oc = store.ledger[0]["details"]["extraction_outcomes"]
    assert oc[u1]["summary_only"] and oc[u2]["summary_only"] and oc[u3]["summary_only"] is False
    store.protocol_rows.append({"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 1,
                                "id": 1, "protocol": protocol([SUPPORT])})
    store.payload_sections["evidence_run"] = {"run_id": "run1", "stages": {"retrieval": {"result": {
        "handed_to_extraction": json.loads(json.dumps(handed2, default=str))}}}}
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)
    assert "2 admitted search hits of this topic had no usable capture; their events are summary-only" \
        in cov[TOPIC][SCEN]["limits"]
    # Another run's rows do not count.
    assert wes.handoff_summary_only({"evidence_run": {"run_id": "other"}}, store.ledger_rows("q", "p")) == {}


def test_a_held_historical_row_is_labelled_as_context_and_leaves_the_status_alone():
    """Checker, 19 Oct: historical rows are never counted, so a machine
    hold on one is listed under its own line and does not make the
    scenario incomplete; unchecked ones are a limit, not a reason."""
    hist = {"id": 9, "topic": TOPIC, "requires_review": True, "origin": "auto", "include_in_deck": False,
            "event_state": "historical", "actor": "IBM", "action": "paused", "subject": "pilot",
            "source_urls": ["https://qc.example/h"],
            "scenario_relevance": [{"scenario": SCEN, "direction": "counters"}],
            "retrieval": {"passage_hold": {"by": "passage_check", "reason": "quote not in capture"}}}
    assert wes._is_historical_context(hist)
    assert wes._is_historical_context({"include_in_deck": False, "retrieval": {"window": {"before_window": True}}})
    assert not wes._is_historical_context({"include_in_deck": True, "event_state": "historical"})
    cov = {"status": "executed_with_limits", "reasons": [], "limits": []}
    wes._add_source_check_holds({TOPIC: {SCEN: cov}}, [hist])
    assert cov["status"] == "executed_with_limits"
    assert cov["held_events"][0]["historical_context"] is True
    assert cov["reasons"] == ["1 counter historical context row (dated before the window, not counted) held: "
                              "no quote found word for word in the captured source text"]
    live = {**hist, "id": 10, "include_in_deck": True, "event_state": "completed"}
    cov2 = {"status": "executed_with_limits", "reasons": [], "limits": []}
    wes._add_source_check_holds({TOPIC: {SCEN: cov2}}, [live])
    assert cov2["status"] == "incomplete" and "held out of the assessment" in cov2["reasons"][0]


def test_every_source_with_a_supporting_passage_is_passage_checked_without_a_read():
    e = _two_source_event(passages=[{"uri": _SA, "capture_id": 7, "check": "supports"},
                                    {"uri": _SB, "capture_id": 8, "check": "supports"}])
    store = _two_source_store(e)
    jev, seen = _reading_jev("supports")
    out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
    assert seen == [] and out["by_relation"] == {"passage_checked": 1}
    assert e["retrieval"]["source_check"]["passage_checked_urls"] == [_SA, _SB]


def test_a_passage_answer_against_the_event_keeps_an_earlier_source_hold():
    """The release also looks at the passage answer: a passage check that
    read the passage as contradicting the event never lifts a hold."""
    e = _two_source_event(prel="contradicts", passages=[{"uri": _SA, "capture_id": 7, "check": "contradicts"}],
                          prev=dict(_CONTRA_HOLD), requires_review=True)
    store = _two_source_store(e)
    jev, seen = _reading_jev("supports")
    out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
    sc = e["retrieval"]["source_check"]
    assert seen and set(seen[0]) == {"A text", "B text"}, "no source has a supporting passage"
    assert e["requires_review"] is True and out["released"] == 0 and out["hold_kept"] == 1
    assert sc["hold"] and sc["hold_set"] and "contradicts" in sc["hold_kept"]["why"]


def test_unreadable_source_text_keeps_a_contradiction_hold_until_a_real_read_passes():
    corpus, events = _checkable_events(1, requires_review=True)
    e = events[0]
    e["retrieval"] = {"source_check": dict(_CONTRA_HOLD)}
    corpus[0]["text"] = "short"
    store = FakeStore(corpus=corpus)
    store.events = events
    good = jev_by_title({}, source_relation="supports")
    out = run(wes._source_check_events(store, wes.JevCache(store, good), "quarterly", "Q4 2026", events))
    sc = e["retrieval"]["source_check"]
    # The held verdict stays on the record (extraction's merge reads it);
    # this check's own result is kept beside it.
    assert sc["verdict"] == "contradicts" and sc["this_read"]["verdict"] == "source_text_too_short"
    assert out["released"] == 0 and out["hold_kept"] == 1 and out["by_relation"] == {"source_text_too_short": 1}
    from app.services.wiley_event_extraction import _held_by_source_check
    assert _held_by_source_check(e)
    assert e["requires_review"] is True and sc["hold_set"] is True and sc["reason"] == "source contradicts"
    assert "could not be read" in sc["hold_kept"]["why"]
    # The page is read properly next time and states the claim: the hold comes off.
    corpus[0]["text"] = "IBM paused its quantum pilot. " * 30
    out = run(wes._source_check_events(store, wes.JevCache(store, good), "quarterly", "Q4 2026", events))
    assert out["released"] == 1 and e["requires_review"] is False


def test_period_source_check_and_coverage_include_historical_rows():
    """Before-window rows are out of the deck but in the controller's pack,
    so the source check and the unchecked count read them."""
    corpus, events = _checkable_events(2)
    events[1].update({"include_in_deck": False,
                      "retrieval": {"window": {"before_window": True, "window_start": "2026-09-21"}}})

    class Store(FakeStore):
        def events_for_period(self, c, p, topics=None):
            return [e for e in super().events_for_period(c, p, topics) if e.get("include_in_deck") is not False]

        def checkable_events_for_period(self, c, p, topics=None):
            return super().events_for_period(c, p, topics)
    store = Store(corpus=corpus)
    store.events = events
    store.protocol_rows.append({"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 1,
                                "id": 1, "protocol": protocol([SUPPORT])})
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)
    assert cov[TOPIC][SCEN]["unchecked_events"] == 2
    # The historical row is named as such (checker, 19 Oct).
    assert cov[TOPIC][SCEN]["unchecked_historical_rows"] == 1
    assert any(r.startswith("1 live events") for r in cov[TOPIC][SCEN]["reasons"])
    assert any(x.startswith("1 historical context rows") for x in cov[TOPIC][SCEN]["limits"])
    out = run(wes.source_check_period("quarterly", "Q4 2026", [TOPIC], store=store,
                                      jev_call=jev_by_title({}, source_relation="supports")))
    assert out["checked"] == 2 and events[1]["retrieval"]["source_check"]["verdict"] == "supports"
    assert events[1]["retrieval"]["window"]["before_window"] is True


def test_checkable_rows_sql_keeps_historical_rows_and_drops_editor_exclusions():
    sql = wes.DbStore._CHECKABLE
    assert "merged_into IS NULL" in sql and "include_in_deck IS NOT FALSE" in sql
    assert "before_window" in sql and "include_in_deck" in sql.split("hand_fields")[1]


def test_enabling_milestone_given_as_a_string_is_one_item_not_letters():
    base = dict(topic=TOPIC, scenario_key="nisq", scenario_name=SCEN,
                window={"start": START.isoformat(), "as_of": AS_OF.isoformat()})
    p = wes.normalise_protocol({**RAW, "outcome_vs_milestone": {"enabling_milestone": "lab result",
                                                                "outcome": ["x"]}}, **base)
    assert p["outcome_vs_milestone"]["enabling_milestone"] == ["lab result"]
    bad = wes.normalise_protocol({**RAW, "outcome_vs_milestone": {"enabling_milestone": 5}}, **base)
    assert bad["outcome_vs_milestone"]["enabling_milestone"] == []
    assert any("outcome_vs_milestone.enabling_milestone" in x for x in bad["normalise_problems"])


def test_a_stale_prompt_rewrite_keeps_the_stored_window_end_without_an_as_of():
    async def agent(name, payload):
        if name == "wiley_evidence_protocol_agent":
            return RAW
        return {"verdict": "pass", "issues": [], "source_topics": []}
    store = _stale_store()
    run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], store=store, call_agent=agent, embed=lambda t: [0.0]))
    assert store.protocol_rows[-1]["protocol"]["window"] == {"start": START.isoformat(), "as_of": AS_OF.isoformat()}
    # An explicit as_of still moves it.
    store = _stale_store()
    later = date(2026, 10, 24)
    run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], as_of=later, store=store, call_agent=agent,
                            embed=lambda t: [0.0]))
    assert store.protocol_rows[-1]["protocol"]["window"]["as_of"] == later.isoformat()


def test_a_recheck_summary_does_not_carry_the_stored_protocol():
    store = _stale_store()
    row = store.protocol_rows[0]
    row["protocol"] = {**row["protocol"], "prompts": wes.prompt_stamp(),
                       "source_topics_review": {"current": ["Quantum Computing"], "proposed": []}}
    row["check_result"] = {"verdict": "failed", "error": "checker returned nothing"}

    async def agent(name, payload):
        return {"verdict": "pass", "issues": [], "source_topics": []}
    out = run(wes.build_protocols("quarterly", "Q4 2026", [TOPIC], store=store, call_agent=agent,
                                  embed=lambda t: [0.0]))
    assert out[0]["status"] == "rechecked" and "_row" not in out[0]
    # No stored protocol text in the summary the job writes to the payload.
    assert RAW["claim"] not in json.dumps(out, default=str)


def test_brightdata_spends_page_fetches_only_on_hits_inside_the_window(monkeypatch):
    import contextlib
    from app.services import brightdata_web
    fetched = []

    async def web_search(q, max_results=10, **kw):
        return {"articles": [{"title": "old 1", "url": "https://n.example/2024/03/01/a"},
                             {"title": "old 2", "url": "https://n.example/2024/04/01/b"},
                             {"title": "new", "url": "https://n.example/2026/10/05/c"}]}

    async def fetch_page(url, **kw):
        fetched.append(url)
        return {"text": "page text " * 50}
    monkeypatch.setattr(brightdata_web, "configured", lambda: True)
    monkeypatch.setattr(brightdata_web, "use_budget", lambda b: contextlib.nullcontext())
    monkeypatch.setattr(brightdata_web, "web_search", web_search)
    monkeypatch.setattr(brightdata_web, "fetch_page", fetch_page)
    ctx = make_ctx(FakeStore(), only(), jev_by_title({}))
    ctx.start, ctx.as_of = START, AS_OF
    res = run(wes.provider_brightdata(ctx, "q", CHALLENGE, 5))
    assert fetched == ["https://n.example/2026/10/05/c"]
    assert res.details["out_of_window_not_fetched"] == 2 and res.details["pages_fetched"] == 1
    assert len(res.items) == 3  # still listed; _run_query rejects them by date


def test_a_good_chunk_after_a_failed_one_is_recorded_and_capture_gaps_reach_coverage():
    calls = []

    async def extract(topic, assessment, articles, *, cadence, period_label, protocol=None, retrieval=None,
                      not_before=None, as_of=None):
        calls.append(len(articles))
        if len(calls) == 1:
            return {"batches": [{"status": "failed", "error": "model down"}]}
        return {"batches": [{"status": "ok"}], "events_persisted": 2, "summary_only_articles": 2,
                "grounding": {"summary_only": 2, "passage": 1}, "texts_cut": 1}
    store = FakeStore()
    ctx = make_ctx(store, only(), jev_by_title({}), extract=extract)
    uris = [f"https://o.example/{i}" for i in range(wes.EXTRACT_BATCH + 3)]
    for u in uris:
        ctx.handoff.setdefault(TOPIC, {})[u] = {"article": {"uri": u}, "stored": False, "hits": []}
    res = run(wes._hand_off(ctx, {TOPIC: {SCEN: protocol([SUPPORT, CHALLENGE])}}))[TOPIC]
    assert calls == [wes.EXTRACT_BATCH, 3]
    assert res["extracted_uris"] == uris[wes.EXTRACT_BATCH:]
    assert res["summary_only_articles"] == 2 and res["grounding"] == {"summary_only": 2, "passage": 1}
    assert res["texts_cut"] == 1
    # Coverage reads it from the retrieval stage result.
    store.protocol_rows.append({"topic": TOPIC, "scenario_key": "nisq", "scenario_name": SCEN, "version": 1,
                                "id": 1, "protocol": protocol([SUPPORT])})
    store.payload_sections["evidence_run"] = {"stages": {"retrieval": {"result": {
        "handed_to_extraction": json.loads(json.dumps({TOPIC: res}))}}}}
    cov = wes.coverage_by_scenario("quarterly", "Q4 2026", store=store, write=False)
    assert "2 admitted search hits of this topic had no usable capture; their events are summary-only" \
        in cov[TOPIC][SCEN]["limits"]


def test_hand_off_survives_bad_count_shapes_from_the_extractor():
    async def extract(topic, assessment, articles, **kw):
        return {"batches": [{"status": "ok"}], "grounding": "summary_only", "summary_only_articles": "lots",
                "dropped": {"before_window": "x"}}
    ctx = make_ctx(FakeStore(), only(), jev_by_title({}), extract=extract)
    ctx.handoff[TOPIC] = {"https://o.example/1": {"article": {"uri": "https://o.example/1"}, "stored": False,
                                                  "hits": []}}
    res = run(wes._hand_off(ctx, {TOPIC: {SCEN: protocol([SUPPORT])}}))[TOPIC]
    assert res["extracted_uris"] == ["https://o.example/1"] and res["grounding"] == {}
    assert res["summary_only_articles"] == 0 and res["dropped"] == {}


def test_a_passage_checked_against_old_wording_does_not_release_a_hold():
    """Review 6, finding 1 (checker): an editor changed the action, so the
    passage on A was checked against other wording. The source check reads
    A in full, and a contradiction found there keeps the row held."""
    from app.services.wiley_event_extraction import event_text_hash
    old = {"actor": "IBM", "action": "paused", "subject": "quantum pilot"}
    prev = {**_CONTRA_HOLD, "claim": wes.event_claim(old)}
    e = _two_source_event(passages=[{"uri": _SA, "capture_id": 7, "check": "supports",
                                     "event_text_hash": event_text_hash(old)}],
                          prev=prev, requires_review=True)
    e.update({"source_urls": [_SA], "action": "cancelled", "text_hash": event_text_hash(e)})
    store = _two_source_store(e)
    jev, seen = _reading_jev("contradicts")
    out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
    sc = e["retrieval"]["source_check"]
    assert seen and seen[0] == ["A text"], "A is read in full"
    assert out["by_relation"] == {"contradicts": 1} and out["released"] == 0
    assert e["requires_review"] is True and sc["hold"] and "passage_relation" not in sc


def test_a_passage_stamped_with_the_current_wording_still_skips_the_read():
    from app.services.wiley_event_extraction import event_text_hash
    e = _two_source_event()
    e["source_urls"] = [_SA]
    th = event_text_hash(e)
    e["text_hash"] = th
    e["retrieval"]["passages"][0]["event_text_hash"] = th
    store = _two_source_store(e)
    jev, seen = _reading_jev("supports")
    out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
    assert seen == [] and out["by_relation"] == {"passage_checked": 1}


def test_an_unstamped_passage_counts_only_on_a_legacy_row():
    """ground_event stamps every passage, so an unstamped one on a row that
    has a text_hash cannot say which wording it was checked against."""
    from app.services.wiley_event_extraction import event_text_hash
    for text_hash, want_reads in ((None, 0), ("set", 1)):
        e = _two_source_event()
        e["source_urls"] = [_SA]
        if text_hash:
            e["text_hash"] = event_text_hash(e)
        store = _two_source_store(e)
        jev, seen = _reading_jev("supports")
        run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
        assert len(seen) == want_reads


def test_a_kept_hold_survives_a_re_extraction_merge():
    """Review 6 (checker minor): a kept hold keeps the held verdict, so
    extraction's merge reads the row as held by the source check."""
    from app.services.wiley_event_extraction import _held_by_source_check
    e = _two_source_event(prel="contradicts", passages=[{"uri": _SA, "capture_id": 7, "check": "contradicts"}],
                          prev=dict(_CONTRA_HOLD), requires_review=True)
    store = _two_source_store(e)
    jev, _seen = _reading_jev("supports")
    out = run(wes._source_check_events(store, wes.JevCache(store, jev), "quarterly", "Q4 2026", [e]))
    sc = e["retrieval"]["source_check"]
    assert out["hold_kept"] == 1 and out["by_relation"] == {"supports": 1}
    assert sc["verdict"] == "contradicts" and sc["this_read"]["verdict"] == "supports"
    assert _held_by_source_check(e)


def test_checkable_rows_include_rows_marked_historical_by_state():
    """The window judge and editors mark rows event_state 'historical'
    without the before_window flag (all 5 such rows on wiley_pilot)."""
    sql = wes.DbStore._CHECKABLE
    assert "event_state = 'historical'" in sql
    hist = sql.split("include_in_deck IS NOT FALSE OR", 1)[1]
    assert "before_window" in hist and "event_state = 'historical'" in hist and "hand_fields" in hist
