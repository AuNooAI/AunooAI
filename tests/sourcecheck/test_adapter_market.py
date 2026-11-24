"""The market-briefing adapter keeps each marker with the sentence it follows."""
import importlib.util
import os

spec = importlib.util.spec_from_file_location(
    "shadow_market", os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "sourcecheck_shadow_market.py"))
mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mod)


def test_trailing_markers_stay_with_their_sentence():
    text = ("Google released Gemini 4 Argon globally by 16 October 2026. [A47] [A7] Simbian published benchmark "
            "results showing Gemini 4 Argon in the top three. [A26, A43] Google also noted design partners. [A47]")
    sents = mod.sentences_with_markers(text)
    assert len(sents) == 3
    assert sents[0].endswith("[A47] [A7].") and "Simbian" not in sents[0]
    assert "[A26, A43]" in sents[1] and "Simbian" in sents[1]
    row = {"report_content": text, "facts": {"citation_index": {
        "A47": {"uri": "https://x/47", "title": "t47"}, "A7": {"uri": "https://x/7"},
        "A26": {"uri": "https://x/26"}, "A43": {"uri": "https://x/43"}}}}
    cits = mod.citations_from_briefing(row, 40)
    by_url = {}
    for c in cits:
        by_url.setdefault(c.url, []).append(c.claim_text)
    assert any("Google released" in t for t in by_url["https://x/47"])
    assert all("Simbian" in t for t in by_url["https://x/26"] + by_url["https://x/43"])
    assert all("[" not in c.claim_text for c in cits)


def test_desk_adapter_keeps_inline_article_refs_with_their_sentence():
    import importlib.util as iu
    sp = iu.spec_from_file_location("shadow_desk", os.path.join(os.path.dirname(__file__), "..", "..", "scripts",
                                                                 "sourcecheck_shadow_desk.py"))
    desk = iu.module_from_spec(sp); sp.loader.exec_module(desk)
    row = {"articles": [{"uri": "https://x/1"}, {"uri": "https://x/2"}, {"uri": "https://x/3"}, {"uri": "https://x/4"}],
           "themes": [{"description": "OpenAI disclosed six instances of unexpected behavior (Article 4, reported on "
                                      "September 17). A study found agents developed shorthand (Article 2, Article 3). "
                                      "Nothing cites this sentence at all.",
                       "supporting_items": ["Article 2", "Article 3", "Article 4"]}]}
    cits = desk.citations_from_desk(row, 40)
    by_claim = {}
    for c in cits:
        by_claim.setdefault(c.claim_text, []).append(c.url)
    assert by_claim["OpenAI disclosed six instances of unexpected behavior."] == ["https://x/4"]
    assert sorted(by_claim["A study found agents developed shorthand."]) == ["https://x/2", "https://x/3"]
    assert sorted(by_claim["Nothing cites this sentence at all."]) == ["https://x/2", "https://x/3", "https://x/4"]
    assert all("Article" not in c.claim_text for c in cits)


def test_auspex_adapter_takes_inline_links_and_skips_own_site():
    import importlib.util as iu
    sp = iu.spec_from_file_location("shadow_auspex", os.path.join(os.path.dirname(__file__), "..", "..", "scripts",
                                                                   "sourcecheck_shadow_auspex.py"))
    aus = iu.module_from_spec(sp); sp.loader.exec_module(aus)
    content = ("<!-- ARTICLE_STATS:{\"x\": 1}:END_STATS -->\n\n# Heading\n\n"
               "**Huntbase (UK-based)** says TA416 stayed hidden for 600+ days ([Huntbase post](https://bsky.app/profile/h/post/1)). "
               "They market at BSidesLondon ([Huntbase announcement](https://bsky.app/profile/h/post/2)).\n\n"
               "See the [Market briefing](https://bugfixing.aunoo.ai/api/market-monitor/markets/2/briefings/24/report.html) for more context on this.")
    cits = aus.citations_from_answer(content, own_hosts=["aunoo.ai"], max_citations=30)
    assert [c.url for c in cits] == ["https://bsky.app/profile/h/post/1", "https://bsky.app/profile/h/post/2"]
    assert cits[0].claim_text == "Huntbase (UK-based) says TA416 stayed hidden for 600+ days."
    assert cits[0].printed_title == "Huntbase post"
    assert cits[1].claim_text.startswith("They market at BSidesLondon")


def test_chat_hook_adapter_and_schedule_guards():
    import asyncio
    from app.services import source_check_hook as h
    content = ("Huntbase says TA416 stayed hidden for 600+ days ([Huntbase post](https://bsky.app/profile/h/post/1)). "
               "See the [Market briefing](https://bugfixing.aunoo.ai/api/market-monitor/markets/2/briefings/24/report.html) too.")
    cits = h.citations_from_answer(content, own_hosts=["aunoo.ai"])
    assert [c.url for c in cits] == ["https://bsky.app/profile/h/post/1"]
    assert cits[0].claim_text == "Huntbase says TA416 stayed hidden for 600+ days."
    # no links, no message id, or no running loop: nothing scheduled, nothing raised
    assert h.schedule(5, "plain answer with no links") is None
    assert h.schedule(None, content) is None
    assert h.schedule(5, content) is None          # no running event loop here

    async def inside_loop():
        t = h.schedule(5, "an answer with no link markup at all")
        return t
    assert asyncio.run(inside_loop()) is None
