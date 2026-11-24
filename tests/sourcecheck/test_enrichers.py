"""Enrichers: the outlet's MBFC record via the saas trust service and the AI-tells
scan of the page. About the source, never about the citation verdict."""
import asyncio

from app.sourcecheck.pages import check_page
from app.sourcecheck.runner import check_document
from app.sourcecheck.types import Citation, Document, Policy
from tests.sourcecheck.conftest import ARTICLE_URL


def run(coro):
    return asyncio.run(coro)


SOURCE_WARN = {"source": {"key": "source", "rating": "Mixed", "tone": "warn", "detail": "healthwire.example", "tag": "LEFT-CENTER",
                          "reasons": ["Factual reporting: Mixed", "Bias: Left-Center", "Credibility: Low Credibility"]},
               "owner": {"key": "owner", "rating": "Known", "tone": "pass", "detail": "HW Media"}, "in_corpus": True, "rated_by": "saas.example"}


def test_reputation_and_origin_land_on_the_page_and_not_on_the_verdict(host):
    host.reputations[ARTICLE_URL] = SOURCE_WARN
    rec = run(check_page(ARTICLE_URL, host=host))
    assert rec.reputation == "warn" and rec.origin in ("clean", "acceptable", "rewrite", "unchecked")
    f = {x.check: x for x in rec.findings}
    assert f["reputation"].evidence["bias"] == "LEFT-CENTER" and f["reputation"].evidence["owner"]["detail"] == "HW Media"
    res = run(check_document(Document(caller="t", document_ref="d", site="t", trigger_kind="shadow", triggered_by="pytest",
                                      citations=[Citation("A1", ARTICLE_URL, "Oviva raised 60 million euros.",
                                                          quote="it had raised 60 million euros to extend")],
                                      policy="interactive_advisory"), host=host))
    assert res.citations[0].verdict == "verified"                 # the outlet's record does not touch the citation
    assert res.counts["reputation"] == {"warn": 1} and res.verdict == "pass"


def test_policy_can_hold_on_the_outlet_record_and_on_ai_written_pages(host):
    host.reputations[ARTICLE_URL] = dict(SOURCE_WARN, source=dict(SOURCE_WARN["source"], tone="fail", rating="Low"))
    pol = Policy(name="strict_sources", hold_on=["contradicted"], unchecked_holds=False, hold_on_reputation=["fail"])
    res = run(check_document(Document(caller="t", document_ref="d", site="t", trigger_kind="shadow", triggered_by="pytest",
                                      citations=[Citation("A1", ARTICLE_URL, "Oviva raised 60 million euros.",
                                                          quote="it had raised 60 million euros to extend")], policy=pol), host=host))
    assert res.citations[0].verdict == "verified" and res.verdict == "hold"
    assert any("outlet" in r for r in res.counts["reasons"])
    body_prefix = "Oviva raises funding for GLP-1 programme"[:40]
    host.tells[body_prefix] = {"verdict": "rewrite", "tell_count": 12, "words": 300, "tells_per_1000_words": 40.0, "by_type": {"em_dash": 12}}
    pol2 = Policy(name="no_ai_sources", hold_on=["contradicted"], unchecked_holds=False, hold_on_origin=["rewrite"])
    res = run(check_document(Document(caller="t", document_ref="d", site="t", trigger_kind="shadow", triggered_by="pytest",
                                      citations=[Citation("A1", ARTICLE_URL, "Oviva raised 60 million euros.",
                                                          quote="it had raised 60 million euros to extend")], policy=pol2), host=host))
    assert res.pages[0].origin == "rewrite" and res.verdict == "hold"


def test_enrichers_say_unchecked_when_the_host_has_nothing(host):
    rec = run(check_page("https://hindutimes.example/clinics", host=host))
    f = {x.check: x for x in rec.findings}
    assert f["reputation"].outcome == "unchecked"     # no scripted stations → the fake returns None
    assert rec.origin == "unchecked"                   # no scripted detector result
    rec2 = run(check_page("https://hindutimes.example/clinics", host=host, methods=["exact_passage", "figures"]))
    assert "reputation" not in {x.check for x in rec2.findings} and rec2.reputation == "not_requested"


def test_tells_scan_reads_prose_not_markup():
    """Stored page text is markdown: link lists, bold table cells, bullets, headings.
    The scan sees the words only, and markup-only tell types are skipped
    (wileytest, 25 Oct 2026: 122 of 143 pages read as AI-written before this)."""
    from app.sourcecheck.extract import MARKUP_TELLS, prose_for_tells
    md = ("# **Big** headline\n\n| • **[CIQC](https://ciqc.berkeley.edu/)** (UC Berkeley) | _Renewed (~$30M)_ |\n|---|---|\n"
          "- [Related story](https://x.example/a)\n> The lab said it would open in 2027. See https://x.example/b for details.\n"
          "![logo](https://x.example/l.png)\n")
    prose = prose_for_tells(md)
    assert "https://" not in prose and "|" not in prose and "**" not in prose and "![" not in prose
    assert "CIQC (UC Berkeley) Renewed (~$30M)" in prose and "Related story" in prose
    assert "The lab said it would open in 2027." in prose
    assert {"markdown_formatting", "excessive_bold", "curly_quotes", "foreign_script_artefact"} <= MARKUP_TELLS
