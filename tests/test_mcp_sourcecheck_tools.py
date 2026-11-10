"""check_sources and check_page on the monolith MCP server: listed without any
vendor key, validate their input, and return the package's verdicts. The host
is the package's fake host, so nothing is fetched."""
import asyncio

import pytest

from tests.sourcecheck.conftest import ARTICLE_URL, make_host


@pytest.fixture
def mcp(monkeypatch):
    monkeypatch.setenv("NORN_SECRET_KEY", "x")
    monkeypatch.setenv("APP_URL", "https://example.test")
    from app.mcp_access import sourcecheck_tools
    fake = make_host()
    monkeypatch.setattr(sourcecheck_tools, "_host", lambda: fake)
    return sourcecheck_tools


def test_listed_without_configuration(monkeypatch):
    monkeypatch.setenv("NORN_SECRET_KEY", "x")
    from app.mcp_access import tools
    names = [t.name for t in tools.available_tools()]
    assert "check_sources" in names and "check_page" in names


def test_check_sources_returns_verdicts_and_sentences(mcp):
    out = asyncio.run(mcp.check_sources(citations=[
        {"ref": "a", "url": ARTICLE_URL, "claim": "Oviva raised 60 million euros.",
         "title": "Oviva raises funding for GLP-1 programme", "quote": "it had raised 60 million euros to extend"},
        {"ref": "b", "url": ARTICLE_URL, "claim": "Oviva raised 90 million euros."},
        {"ref": "c", "url": ARTICLE_URL, "claim": "Oviva treated 25,000 patients, Kai Eberhardt said."},
    ]))
    by = {c["ref"]: c["verdict"] for c in out["citations"]}
    assert by == {"a": "verified", "b": "unsupported", "c": "partial"}
    assert out["verdict"] == "pass"                      # interactive_advisory holds only on contradicted
    assert len(out["sentences"]) == 3 and out["run_id"]
    assert all("why" in f for c in out["citations"] for f in c["findings"])
    assert "verdict_key" in out and out["pages"][0]["liveness"] == "live"
    strict = asyncio.run(mcp.check_sources(policy="customer_report_strict", citations=[
        {"url": ARTICLE_URL, "claim": "Oviva raised 90 million euros."}]))
    assert strict["verdict"] == "hold"


def test_check_sources_validates_input(mcp):
    from app.mcp_access.errors import ToolError
    with pytest.raises(ToolError):
        asyncio.run(mcp.check_sources(citations=[]))
    with pytest.raises(ToolError):
        asyncio.run(mcp.check_sources(citations=[{"url": "ftp://x", "claim": "y"}]))
    with pytest.raises(ToolError):
        asyncio.run(mcp.check_sources(citations=[{"url": ARTICLE_URL, "claim": "y"}], policy="whatever"))


def test_check_page(mcp):
    out = asyncio.run(mcp.check_page(url=ARTICLE_URL))
    assert out["identity"] == "known" and out["liveness"] == "live" and out["quality"] in ("usable", "short_usable")
    assert out["page_title"].startswith("Oviva raises funding")
    from app.mcp_access.errors import ToolError
    with pytest.raises(ToolError):
        asyncio.run(mcp.check_page(url="not a url"))


def test_check_sources_methods_and_patterns_per_call(mcp):
    from app.mcp_access.errors import ToolError
    page_html = open(__import__("os").path.join(__import__("os").path.dirname(__file__), "sourcecheck", "pages", "article_with_sidebar.html")).read()
    fake = mcp._host()
    fake.pages["https://healthwire.example/prd"] = {"status": 200, "html": page_html.replace("<p>Analysts said", "<p>Product PRD-1234 was recalled.</p><p>Analysts said")}
    out = asyncio.run(mcp.check_sources(policy="open_web_research", patterns={"product": r"\bPRD-\d{4}\b"}, citations=[
        {"ref": "a", "url": "https://healthwire.example/prd", "claim": "Product PRD-1234 was recalled by Oviva."},
        {"ref": "b", "url": "https://healthwire.example/prd", "claim": "Product PRD-9999 was recalled by Oviva."},
    ]))
    by = {c["ref"]: c["verdict"] for c in out["citations"]}
    assert by == {"a": "partial", "b": "unsupported"}
    assert out["methods"]["method:regex_patterns"] == "regex_patterns/1"
    # a model side reading, enabled per call, reported beside the verdict
    fake.jev_answers.append({"model": "jev-test", "answers": {"relation": {"choice": "supports", "probabilities": {"supports": 0.9}}, "src_0": {"noul": 0.9}}})
    out = asyncio.run(mcp.check_sources(policy="open_web_research", methods=["exact_passage", "figures", "names", "dates", "jev_paraphrase"],
                                        citations=[{"ref": "c", "url": "https://healthwire.example/prd", "claim": "Oviva said the market was selective."}]))
    c = out["citations"][0]
    assert c["verdict"] == "partial"
    para = next(f for f in c["findings"] if f["check"] == "paraphrase")
    assert para["outcome"] == "supports" and para["evidence"]["kind"] == "model"
    with pytest.raises(ToolError):
        asyncio.run(mcp.check_sources(methods=["no_such_method"], citations=[{"url": "https://healthwire.example/prd", "claim": "x y z w v u"}]))


def test_check_sources_accepts_enricher_names(mcp):
    out = asyncio.run(mcp.check_sources(methods=["exact_passage", "figures", "mbfc_reputation", "ai_tells"], citations=[
        {"ref": "a", "url": ARTICLE_URL, "claim": "Oviva raised 60 million euros.", "quote": "it had raised 60 million euros to extend"}]))
    assert out["citations"][0]["verdict"] == "verified"
    assert "links" in out["source_quality"] and out["pages"][0]["liveness"] == "live"
