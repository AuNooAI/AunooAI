"""The checker misses found in source check runs 36 and 37 (12 Nov 2026), on a
43-citation report about AI and productivity. Each case is the page's own wording."""
import asyncio

import pytest

from app.sourcecheck import extract as ex
from app.sourcecheck import textmatch as tm
from app.sourcecheck.checks import Datapoints
from app.sourcecheck.types import Capture, Citation, PageRecord


def _supported(claim, body):
    pool = tm.values_in(body)
    return [tm.value_supported(v, k, pool) for _, v, k in tm.figures_in(claim)]


def test_compound_number_word_is_one_value():
    body = "Fifty-two mostly junior engineers were asked to learn a programming library."
    assert _supported("52 mostly junior engineers learned an unfamiliar library.", body) == [True]
    assert (52.0, "n") in tm.values_in(body)
    assert (50.0, "n") not in tm.values_in(body) and (2.0, "n") not in tm.values_in(body)


def test_number_word_with_percent_and_plain_words_still_read():
    assert _supported("52% of firms saw gains.", "Fifty two percent of firms saw gains.") == [True]
    assert (5.0, "n") in tm.values_in("five firms") and (90.0, "n") in tm.values_in("ninety firms")
    assert (3.5, "n") in tm.values_in("three and a half years")
    assert _supported("60 engineers took part.", "Fifty-two engineers took part.") == [False]


def test_unitless_range_against_ends_written_with_their_unit():
    body = "with the gains ranging between 0.1 percentage points and 0.8 percentage points depending on AI"
    assert _supported("0.4 percentage points a year, within a range of 0.1 to 0.8.", body + " of 0.4 percentage points") == [True, True]
    # one end is not enough when the unit is borrowed
    assert _supported("within a range of 0.1 to 0.9.", body) == [False]


def _rec(body, full, extractor="trafilatura"):
    cap = Capture(url="https://example.com/a", canonical_url="https://example.com/a", method="direct", fetched_at="now",
                  body_text=body, full_text=full, quality="short_usable", extractor=extractor, id=1)
    rec = PageRecord(url=cap.url, canonical_url=cap.canonical_url)
    rec.capture, rec.capture_id, rec.attempts = cap, 1, [cap]
    return rec


def test_thin_body_falls_back_to_the_wider_text_minus_teasers():
    body = "Artificial intelligence is beginning to reshape hiring patterns for young professionals. " * 6
    full = ("Initially, employment in these occupations fell by around 13%, but the decline has widened to 16% or 17%.\n"
            "MUST READ: Nandan Nilekani says 91% of jobs are safe\n" + "Brynjolfsson said the findings mirror concerns. " * 60)
    rec = _rec(body, full)
    ok = Datapoints().run(Citation(ref="1", url=rec.url, claim_text="Employment fell by around 13%, then 16% or 17%."), rec)
    assert ok.outcome == "all_found" and ok.evidence["body_basis"] == "body+full_text"
    teaser = Datapoints().run(Citation(ref="2", url=rec.url, claim_text="Nilekani says 91% of jobs are safe."), rec)
    assert teaser.outcome != "all_found"


def test_full_body_keeps_outside_body_meaning():
    body = "The central bank held rates. " * 80
    full = body + "\nRelated: inflation hits 41% in a faraway place"
    assert ex.effective_body(body, full, None, "trafilatura") == (body, "body")
    f = Datapoints().run(Citation(ref="1", url="https://example.com/a", claim_text="Inflation hit 41%."), _rec(body, full))
    assert f.outcome == "none_found" and f.evidence["outside_body"]


def test_page_origin_skips_house_typography_and_short_pages():
    pytest.importorskip("humanize_mcp")
    import inspect
    import app.sourcecheck_host as H
    host = next(c for _, c in inspect.getmembers(H, inspect.isclass) if "ai_tells" in vars(c))
    news = ("Margins hit a record 14.9% of GDP — the highest on record — while pay, hiring, and hours fell. "
            "But economists were split. The Fed held rates steady, and markets barely moved on the day. ") * 12
    out = asyncio.run(host.ai_tells(None, news))
    assert out["verdict"] == "clean" and not out["by_type"]
    short = asyncio.run(host.ai_tells(None, "A crucial, transformative, robust journey. Moreover, it is crucial."))
    assert short["verdict"] == "unchecked" and "too short" in short["why"]
