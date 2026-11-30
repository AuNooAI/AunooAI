"""The primary-source finder's own decisions, with the web replaced by a stand-in. No network, no model."""
import asyncio, sys, types
import sources


def test_only_the_organisations_own_site_or_a_public_body_is_searched():
    assert sources.own_site("www.springernature.com", "Springer Nature") == "springernature.com"
    assert sources.own_site("nih.gov", "National Institutes of Health") == "nih.gov"
    assert sources.own_site("ec.europa.eu", "European Commission") == "ec.europa.eu"
    assert sources.own_site("reuters.com", "Springer Nature") == ""              # a news site is not the organisation's own
    assert sources.own_site("not a domain", "Wiley") == "" and sources.own_site("", "Wiley") == ""


def test_a_refusal_page_or_a_failed_fetch_is_blocked():
    assert sources.blocked_why({"text": "Just a moment... checking your browser" + "x" * 500}) == "the site refused the page"
    assert sources.blocked_why({"text": "short"}) == "the site refused the page"
    assert sources.blocked_why({"error": "403", "text": ""}) == "403"
    assert sources.blocked_why(None) and sources.blocked_why({"text": "Wiley reported revenue of $14 million from AI licensing. " * 20}) is None


def test_code_keeps_only_passages_and_dates_that_are_on_the_page():
    page = sources.C.norm("Hoboken, 4 September 2026. Wiley reported revenue of $14 million from AI licensing in the first quarter. More text follows here.")
    ok = {"passages": ["Wiley reported revenue of $14 million from AI licensing in the first quarter."], "date": "2026-09-04", "date_words": "4 September 2026"}
    assert sources.verified(ok, page, "2026-11-09") == (ok["passages"], "2026-09-04")
    assert sources.verified({**ok, "passages": ["Wiley reported revenue of $40 million from AI licensing."]}, page, "2026-11-09") is None   # not on the page
    assert sources.verified({**ok, "date_words": "12 October 2026"}, page, "2026-11-09") is None                                           # the date's words are not on the page
    assert sources.verified({**ok, "date": "September 2026"}, page, "2026-11-09") is None                                                  # not a full date
    assert sources.verified(ok, page, "2026-08-31") is None                                                                                # after the cut-off
    assert sources.verified({**ok, "passages": ["$14 million"]}, page, "2026-11-09") is None                                               # under five words


def test_search_stays_on_the_named_site_and_fetches_two_pages_at_most(monkeypatch):
    calls = {"search": [], "fetch": []}
    fake = types.ModuleType("app.services.brightdata_web")

    class _Budget:
        def __init__(self, n): calls["budget"] = n
        def __enter__(self): return self
        def __exit__(self, *a): return False

    async def web_search(q, k):
        calls["search"].append(q)
        return {"articles": [{"url": "https://www.wiley.com/a"}, {"url": "https://newsroom.wiley.com/b"}, {"url": "https://example.org/c"}, {"url": "https://wiley.com/d"}]}

    async def fetch_page(u, max_chars=0):
        calls["fetch"].append(u); return {"text": "page " + u}
    fake.run_budget, fake.web_search, fake.fetch_page = _Budget, web_search, fetch_page
    import app.services
    monkeypatch.setitem(sys.modules, "app.services.brightdata_web", fake); monkeypatch.setattr(app.services, "brightdata_web", fake, raising=False)
    out = asyncio.run(sources.web([{"development": "t5:d1", "query": "AI licensing revenue", "site": "wiley.com"}]))
    assert calls["search"] == ["AI licensing revenue site:wiley.com"] and calls["budget"] == sources.WEB_CALLS
    assert out["searches"]["t5:d1"]["hits"] == ["https://www.wiley.com/a", "https://newsroom.wiley.com/b", "https://wiley.com/d"]   # the other site is dropped
    assert calls["fetch"] == ["https://www.wiley.com/a", "https://newsroom.wiley.com/b"] and len(out["pages"]) == sources.PAGES_EACH
