"""Extraction, quality classes, regions and wall markers on the fixture pages."""
from app.sourcecheck import extract as ex
from tests.sourcecheck.conftest import MARKDOWN_PAGE, page


def test_article_extracts_body_and_title():
    got = ex.extract_html(page("article_with_sidebar.html"))
    assert got["title"].startswith("Oviva raises funding")
    assert "60 million euros" in got["body"]
    assert "SlimFast" not in got["body"]            # sidebar advert dropped by the extractor
    assert ex.classify(got["body"], title=got["title"]) in ("short_usable", "usable")


def test_junk_pages_are_classified():
    assert ex.classify(ex.extract_html(page("consent_wall.html"))["full"]) == "consent_page"
    assert ex.classify(ex.extract_html(page("bot_wall.html"))["full"]) == "placeholder"
    assert ex.classify("Failed to fetch article content: HTTP 403") == "scrape_error"
    assert ex.classify("A summary.", summary="A summary.") == "missing"
    assert ex.classify("x" * 300) == "short"
    assert ex.classify(("Headline one\nHeadline two\nHeadline three\n" * 60)) == "navigation_page"


def test_title_mismatch_class():
    text = "This long page talks about shipping containers and port logistics in detail. " * 20
    assert ex.classify(text, title="Oviva raises funding for GLP-1 programme") == "title_mismatch"


def test_markers():
    m = ex.body_markers(ex.extract_html(page("paywall.html"))["full"])
    assert m["paywall"]
    m = ex.body_markers(ex.extract_html(page("bot_wall.html"))["full"])
    assert m["bot_wall"]
    m = ex.body_markers(ex.extract_html(page("soft_404.html"))["full"])
    assert m["not_found"]


def test_markdown_regions_blank_links_title_and_furniture():
    body, regions = ex.body_from_markdown(MARKDOWN_PAGE, "Oviva raises funding for GLP-1 programme")
    assert regions["title"] and regions["links"] and regions["furniture"]
    assert "Noom cuts 300 jobs" not in body and "Noom cuts 300 jobs" in MARKDOWN_PAGE
    assert "Advertisement" not in body
    assert "60 million euros" in body
    assert len(body) == len(MARKDOWN_PAGE)           # offsets preserved


def test_import_error_is_an_outcome(monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "trafilatura":
            raise ImportError("no trafilatura")
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    got = ex.extract_html("<html><body><p>x</p></body></html>")
    assert got["error"] == "trafilatura not installed"
