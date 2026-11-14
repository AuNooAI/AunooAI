"""The relevance gate for vendor LinkedIn posts (market_post_relevance)."""

from app.services import market_post_relevance as mprel


def test_the_vendors_own_profile_text_is_preferred_in_order():
    assert mprel.pick_about("  LinkedIn  about ", "Crunchbase", "site") == "LinkedIn about"
    assert mprel.pick_about("", None, "site description") == "site description"
    assert mprel.pick_about(None, "   ", "") is None
    assert len(mprel.pick_about("x" * 5000)) == mprel.ABOUT_CHARS


def test_the_question_names_the_market_and_the_publisher():
    q = mprel.vendor_post_questions("the AI in the SOC market (agentic SOC platforms)")
    assert list(q) == ["on_market"]
    assert q["on_market"]["type"] == "noul"
    assert "the AI in the SOC market" in q["on_market"]["instructions"]
    assert "`publisher.about`" in q["on_market"]["instructions"]
    assert "does not do what the market description says" in q["on_market"]["criteria"]["false"]


def test_a_post_is_accepted_at_the_floor_and_rejected_below_it():
    hit = mprel.verdict_from_answers({"on_market": {"noul": 0.5}}, model="jev")
    assert hit["accepted"] is True and hit["score"] == 0.5
    assert hit["engine"] == "jev_vendor_post" and hit["model"] == "jev"
    miss = mprel.verdict_from_answers({"on_market": {"noul": 0.49}})
    assert miss["accepted"] is False and miss["threshold"] == mprel.POST_ACCEPT_MIN


def test_a_broken_answer_is_no_verdict():
    assert mprel.verdict_from_answers({}) is None
    assert mprel.verdict_from_answers({"on_market": {"noul": "yes"}}) is None
    assert mprel.verdict_from_answers({"on_market": {"noul": 1.7}}) is None
    assert mprel.verdict_from_answers({"on_market": {"noul": -0.1}}) is None


def test_company_news_and_unread_posts_always_show():
    assert mprel.passes(None, "launch") is True
    assert mprel.passes({"relevance": {"accepted": False}}, "funding") is True
    assert mprel.passes({"relevance": {"accepted": False}}, "launch") is False
    assert mprel.passes({"relevance": {"accepted": True}}, "launch") is True
    assert mprel.passes({"other": 1}, "launch") is True


class _Conn:
    def commit(self):
        pass


def test_assess_asks_jev_with_the_publisher_and_falls_back_without_it(monkeypatch):
    posts = [{"uri": "u1", "title": "Exaforce launches ExaGo", "summary": "mobile app",
              "news_source": "linkedin", "brand_id": 7, "vendor": "Exaforce"},
             {"uri": "u2", "title": "Google launches a satellite", "summary": "TPUs in orbit",
              "news_source": "linkedin", "brand_id": 9, "vendor": "Google"}]
    monkeypatch.setattr(mprel, "candidates", lambda conn, m, limit, redo: posts)
    monkeypatch.setattr(mprel, "market_about", lambda conn, m: "the AI in the SOC market")
    monkeypatch.setattr(mprel, "vendor_about", lambda conn, m: {7: "Agentic SOC platform"})
    asked = []

    def fake_jev(title, summary, vendor, about_text, about):
        asked.append((vendor, about_text, about))
        if vendor == "Exaforce":
            return {"accepted": True, "score": 0.93, "threshold": 0.5,
                    "engine": "jev_vendor_post", "scores": {"on_market": 0.93}}
        return None  # Jev did not answer: the generic scorer decides

    monkeypatch.setattr(mprel, "assess_vendor_post", fake_jev)
    monkeypatch.setattr(mprel._GenericScorer, "score",
                        lambda self, post: {"accepted": False, "score": 0.1, "threshold": 0.25,
                                            "engine": "hybrid+llm_fallback", "scores": {}})
    stored = {}
    monkeypatch.setattr(mprel, "store_verdict", lambda conn, m, uri, v: stored.__setitem__(uri, v))

    market = {"id": 2, "config": {"collection": {"topic_name": "Market Monitoring SOC Automation"}}}
    out = mprel.assess(_Conn(), market)

    assert out == {"topic": "Market Monitoring SOC Automation", "candidates": 2,
                   "accepted": 1, "rejected": 1, "unavailable": 0, "fallback": 1}
    assert asked[0] == ("Exaforce", "Agentic SOC platform", "the AI in the SOC market")
    assert asked[1][1] is None  # no profile on record for the second publisher
    assert stored["u1"]["accepted"] is True and stored["u1"]["publisher"] == "Exaforce"
    assert stored["u1"]["policy"] == mprel.POLICY and stored["u1"]["topic"].startswith("Market")
    assert stored["u2"]["engine"] == "hybrid+llm_fallback" and stored["u2"]["accepted"] is False


def test_assess_leaves_a_post_unread_when_no_engine_answers(monkeypatch):
    monkeypatch.setattr(mprel, "candidates", lambda conn, m, limit, redo: [
        {"uri": "u1", "title": "t", "summary": "s", "news_source": "linkedin",
         "brand_id": None, "vendor": None}])
    monkeypatch.setattr(mprel, "market_about", lambda conn, m: "the market")
    monkeypatch.setattr(mprel, "vendor_about", lambda conn, m: {})
    monkeypatch.setattr(mprel, "assess_vendor_post", lambda *a: None)
    monkeypatch.setattr(mprel._GenericScorer, "score", lambda self, post: None)
    monkeypatch.setattr(mprel, "store_verdict", lambda *a: (_ for _ in ()).throw(AssertionError("stored")))
    out = mprel.assess(_Conn(), {"id": 2, "config": {"collection": {"topic_name": "Market Monitoring X"}}})
    assert out["unavailable"] == 1 and out["accepted"] == 0 and out["rejected"] == 0

