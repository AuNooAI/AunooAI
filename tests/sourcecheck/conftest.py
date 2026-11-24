"""Fixture pages and a fake host for the source-check tests. Nothing here
touches the network or a database."""
from __future__ import annotations

import os

import pytest

from app.sourcecheck.host import ArticleRef, FakeHost

PAGES = os.path.join(os.path.dirname(__file__), "pages")


def page(name: str) -> str:
    with open(os.path.join(PAGES, name), encoding="utf-8") as fh:
        return fh.read()


ARTICLE_URL = "https://healthwire.example/oviva-raises-funding?utm_source=newsletter"
ARTICLE_CANON = "https://healthwire.example/oviva-raises-funding"

#: Bright Data style markdown: a related-stories list and an advert line
#: carry figures the article body does not.
MARKDOWN_PAGE = """# Oviva raises funding for GLP-1 programme

By Jane Reporter, 12 March 2026

Oviva, the digital weight-management company, said on Thursday that it had raised 60 million euros to extend its GLP-1 programme to the United Kingdom and Germany. The round was led by Sofina.

The company said the programme had treated 25,000 patients since 2024 and that patients lost 12 percent of their body weight on average after six months. Chief executive Kai Eberhardt said the money would fund 200 new hires.

Oviva works with the National Health Service in England, where it provides digital diabetes programmes. The NHS referred 40,000 people to such programmes last year, according to figures the company cited.

Analysts said the digital health market remained difficult. "Funding has become selective," said one investor who asked not to be named.

### Related stories

- [Noom cuts 300 jobs in restructuring](https://healthwire.example/a/1)
- [WeightWatchers files for bankruptcy protection](https://healthwire.example/a/2)

Advertisement

Sponsored: Lose 20 kilograms in 90 days with SlimFast Pro. 95 percent success rate.

Sign up for our newsletter
"""


def make_host() -> FakeHost:
    """The fake host with every fixture page; shared with the MCP tool tests."""
    h = FakeHost()
    h.articles[ARTICLE_CANON] = ArticleRef(id="art-1", url=ARTICLE_CANON, title="Oviva raises funding for GLP-1 programme",
                                           summary="Oviva raised money.")
    h.pages[ARTICLE_URL] = {"status": 200, "html": page("article_with_sidebar.html"), "final_url": ARTICLE_URL}
    h.pages["https://healthwire.example/gone"] = {"status": 404, "html": page("soft_404.html")}
    h.pages["https://healthwire.example/soft"] = {"status": 200, "html": page("soft_404.html")}
    h.pages["https://ledger.example/exclusive"] = {"status": 200, "html": page("paywall.html")}
    h.pages["https://blocked.example/story"] = {"status": 403, "html": page("bot_wall.html")}
    h.pages["https://consent.example/story"] = {"status": 200, "html": page("consent_wall.html")}
    h.pages["https://hindutimes.example/clinics"] = {"status": 200, "html": page("indian_units.html")}
    h.pages["https://healthwire.example/rewritten"] = {"status": 200, "html": page("rewritten_headline.html")}
    h.pages["https://healthwire.example/old-path"] = {"status": 200, "html": page("rewritten_headline.html"),
                                                      "final_url": "https://healthwire.example/"}
    h.pages["https://healthwire.example/moved"] = {"status": 200, "html": page("rewritten_headline.html"),
                                                   "final_url": "https://healthwire.example/health/oviva-secures-60m"}
    h.pages["https://down.example/x"] = {"exception": ConnectionError("connection refused")}
    h.pages["https://bd.example/md"] = {"status": 200, "markdown": MARKDOWN_PAGE}
    return h


@pytest.fixture
def host() -> FakeHost:
    return make_host()
