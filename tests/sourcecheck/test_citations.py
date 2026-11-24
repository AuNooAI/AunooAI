"""The citation layer: deterministic verdicts from title, passage and datapoints.
No model is involved; the same sentence against the same page gives the same answer."""
import asyncio

from app.sourcecheck.citations import check_citation
from app.sourcecheck.pages import check_page
from app.sourcecheck.types import Citation
from tests.sourcecheck.conftest import ARTICLE_URL


def run(coro):
    return asyncio.run(coro)


def cite(url=ARTICLE_URL, claim="", quote=None, title="Oviva raises funding for GLP-1 programme"):
    return Citation(ref="A1", url=url, claim_text=claim, printed_title=title, quote=quote)


def outcomes(res):
    return {f.check: f.outcome for f in res.findings}


def test_quote_in_body_is_verified(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    res = run(check_citation(cite(claim="Oviva raised 60 million euros.",
                                  quote="it had raised 60 million euros to extend its GLP-1 programme"), rec))
    assert res.verdict == "verified"
    o = outcomes(res)
    assert o["passage"] == "found" and o["title"] == "match"
    assert set(o) == {"title", "passage", "datapoints", "paraphrase"} and o["paraphrase"] == "not_requested"


def test_datapoints_alone_are_partial_never_verified(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    res = run(check_citation(cite(claim="Oviva raised 60 million euros and has treated 25,000 patients, chief executive Kai Eberhardt said."), rec))
    assert outcomes(res)["datapoints"] == "all_found"
    assert res.verdict == "partial" and "no quote" in res.why
    res = run(check_citation(cite(claim="Oviva denied it had raised 60 million euros for 25,000 patients."), rec))
    assert res.verdict == "partial"                              # a flipped verb is never verified either


def test_invented_figure_is_unsupported(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    res = run(check_citation(cite(claim="Oviva raised 90 million euros and treated 300,000 patients."), rec))
    assert res.verdict == "unsupported" and "90 million" in res.why


def test_an_invented_figure_beside_true_ones_is_unsupported(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    res = run(check_citation(cite(claim="Oviva raised 60 million euros and will hire 900 people."), rec))
    assert outcomes(res)["datapoints"] == "some_found"
    assert res.verdict == "unsupported" and "900" in res.why


def test_a_missing_name_beside_true_figures_is_unsupported(host):
    """A name the page does not carry fails the citation, like a figure or a date
    (owner, 25 Oct 2026; verdict rules version 3)."""
    rec = run(check_page(ARTICLE_URL, host=host))
    res = run(check_citation(cite(claim="Oviva raised 60 million euros in a round led by Sofina and Blackstone."), rec))
    assert outcomes(res)["datapoints"] == "some_found"
    assert res.verdict == "unsupported" and "Blackstone" in res.why


def test_figure_only_in_an_advert_does_not_ground(host):
    rec = run(check_page("https://bd.example/md", host=host))
    res = run(check_citation(Citation(ref="A2", url="https://bd.example/md",
                                      claim_text="The programme has a 95 percent success rate.",
                                      quote="95 percent success rate"), rec, allow_open_web=True))
    assert outcomes(res)["passage"] == "found_in_furniture" and res.verdict == "unsupported"
    res = run(check_citation(Citation(ref="A3", url="https://bd.example/md", claim_text="Noom cut 300 jobs.",
                                      quote="Noom cuts 300 jobs in restructuring"), rec, allow_open_web=True))
    assert outcomes(res)["passage"] == "found_in_links" and res.verdict == "unsupported"


def test_headline_is_not_evidence(host):
    rec = run(check_page("https://bd.example/md", host=host))
    res = run(check_citation(Citation(ref="A4", url="https://bd.example/md", claim_text="Oviva raised funding.",
                                      quote="Oviva raises funding for GLP-1 programme"), rec, allow_open_web=True))
    assert outcomes(res)["passage"] == "found_in_title" and res.verdict == "unsupported"


def test_a_title_that_belongs_to_neither_page_nor_record_fails(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    res = run(check_citation(Citation(ref="A5", url=ARTICLE_URL, claim_text="Oviva raised 60 million euros.",
                                      printed_title="Noom cuts 300 jobs in restructuring",
                                      quote="it had raised 60 million euros to extend"), rec))
    assert outcomes(res)["title"] == "mismatch" and res.verdict == "unsupported"


def test_the_stored_title_counts_when_the_publisher_rewrote_the_headline(host):
    from app.sourcecheck.host import ArticleRef
    url = "https://healthwire.example/rewritten"
    host.articles[url] = ArticleRef(id="art-3", url=url, title="Oviva raises funding for GLP-1 programme")
    rec = run(check_page(url, host=host))
    res = run(check_citation(Citation(ref="A5b", url=url, claim_text="Oviva raised 60 million euros.",
                                      printed_title="Oviva raises funding for GLP-1 programme",
                                      quote="raised 60 million euros in a funding round led by Sofina"), rec))
    assert outcomes(res)["title"] == "match" and res.verdict == "verified"


def test_indian_units_match(host):
    rec = run(check_page("https://hindutimes.example/clinics", host=host))
    res = run(check_citation(Citation(ref="A6", url="https://hindutimes.example/clinics",
                                      claim_text="The state allotted 900,000 rupees for clinics serving 120,000 residents."), rec,
                             allow_open_web=True))
    assert outcomes(res)["datapoints"] == "all_found" and res.verdict == "partial"
    res = run(check_citation(Citation(ref="A6b", url="https://hindutimes.example/clinics",
                                      claim_text="Rs 9 lakh was allotted.", quote="allotted Rs 9 lakh for ten rural clinics"), rec,
                             allow_open_web=True))
    assert res.verdict == "verified"


def test_dead_page_is_unreachable(host):
    rec = run(check_page("https://healthwire.example/gone", host=host))
    res = run(check_citation(cite(url="https://healthwire.example/gone", claim="Anything at all."), rec))
    assert res.verdict == "unreachable"


def test_unknown_url_under_strict_policy_is_unchecked(host):
    rec = run(check_page("https://hindutimes.example/clinics", host=host))
    res = run(check_citation(Citation(ref="A7", url="https://hindutimes.example/clinics",
                                      claim_text="Rs 9 lakh was allotted.", quote="allotted Rs 9 lakh for ten rural clinics"),
                             rec, allow_open_web=False))
    assert res.verdict == "unchecked" and "not one of our articles" in res.why


def test_a_month_not_in_the_article_is_unsupported_even_if_it_is_the_publication_month(host):
    from app.sourcecheck.host import ArticleRef
    url = "https://healthwire.example/rewritten"
    host.articles[url] = ArticleRef(id="art-2", url=url, title="Oviva secures €60m as investors back digital obesity care",
                                    published="2026-03-12 09:00:00")
    rec = run(check_page(url, host=host))
    res = run(check_citation(Citation(ref="A9", url=url, claim_text="Oviva raised 60 million euros in March 2026."), rec))
    assert res.verdict == "unsupported" and "March 2026" in res.why


def test_a_short_link_label_is_not_a_title_mismatch(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    res = run(check_citation(Citation(ref="A10", url=ARTICLE_URL, claim_text="Oviva raised 60 million euros.",
                                      printed_title="Health Wire", quote="it had raised 60 million euros to extend"), rec))
    assert outcomes(res)["title"] == "label" and res.verdict == "verified"


def test_the_outlets_own_name_is_attribution_not_a_missing_datapoint(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    res = run(check_citation(Citation(ref="A11", url=ARTICLE_URL, printed_title="Health Wire",
                                      claim_text="Oviva raised 60 million euros to extend its programme, Health Wire reported."), rec))
    d = next(f for f in res.findings if f.check == "datapoints")
    assert d.outcome == "all_found"
    assert any(x.get("via") == "attribution" for x in d.evidence["found"])


def test_same_input_same_verdict_every_time(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    c = cite(claim="Oviva raised 60 million euros and will hire 900 people.")
    first = run(check_citation(c, rec))
    for _ in range(5):
        again = run(check_citation(c, rec))
        assert again.verdict == first.verdict and [f.outcome for f in again.findings] == [f.outcome for f in first.findings]


def test_quote_in_stored_text_counts_even_when_the_live_extraction_dropped_it(host):
    """The stored markdown holds a table row the live trafilatura body does not. The
    stored text is the content of record, the live fetch answers liveness, and the
    passage finder looks in both (wileytest, 25 Oct 2026: five false unsupported)."""
    from tests.sourcecheck.conftest import MARKDOWN_PAGE
    row = "| • **[CIQC](https://ciqc.berkeley.edu/)** (UC Berkeley) | _Renewed (~$30M)_ |"
    host.texts["art-1"] = MARKDOWN_PAGE.replace("Oviva, the digital weight-management company, said on Thursday that it had raised 60 million euros to extend its GLP-1 programme to the United Kingdom and Germany.", "") + "\n" + row + "\n"
    rec = run(check_page(ARTICLE_URL, host=host))
    assert rec.capture.method == "stored" and rec.liveness == "live"          # record = stored text, liveness from the fetch
    assert [a.method for a in rec.attempts] == ["stored", "direct"]
    a = run(check_citation(Citation("A", ARTICLE_URL, "NSF renewed CIQC with about $30 million.", quote="(UC Berkeley) | _Renewed (~$30M)_"), rec))
    assert a.verdict == "verified"
    pa = {f.check: f for f in a.findings}["passage"]
    assert pa.evidence["text_source"] == "record" and pa.evidence["capture_id"] == rec.capture.id
    # a quote only the live page carries (the stored copy lost that sentence) is still found
    b = run(check_citation(Citation("B", ARTICLE_URL, "Oviva raised 60 million euros.", quote="it had raised 60 million euros to extend"), rec))
    assert b.verdict == "verified"
    assert {f.check: f for f in b.findings}["passage"].evidence["text_source"] == "live:direct"
    # a quote in neither is unsupported, and the record says which captures were searched
    c = run(check_citation(Citation("C", ARTICLE_URL, "Oviva raised 90 million euros.", quote="it had raised 90 million euros to extend"), rec))
    assert c.verdict == "unsupported"
    assert len({f.check: f for f in c.findings}["passage"].evidence["captures_searched"]) == 2


def test_reused_live_capture_does_not_displace_the_stored_record(host):
    """Second run of the same page: the live capture is reused for liveness, the stored
    text is read again as the content of record, and the table-row quote still verifies
    (wileytest run 4, 25 Oct 2026: the cache alone gave five false unsupported)."""
    from tests.sourcecheck.conftest import MARKDOWN_PAGE
    row = "| • **[CIQC](https://ciqc.berkeley.edu/)** (UC Berkeley) | _Renewed (~$30M)_ |"
    host.texts["art-1"] = MARKDOWN_PAGE + "\n" + row + "\n"
    run(check_page(ARTICLE_URL, host=host))
    n_fetch = len([c for c in host.store().captures if c.method == "direct"])
    rec2 = run(check_page(ARTICLE_URL, host=host))
    assert rec2.from_cache and rec2.liveness == "live"
    assert rec2.capture.method == "stored" and [a.method for a in rec2.attempts] == ["stored", "direct"]
    assert len([c for c in host.store().captures if c.method == "direct"]) == n_fetch      # no new fetch
    a = run(check_citation(Citation("A", ARTICLE_URL, "NSF renewed CIQC.", quote="(UC Berkeley) | _Renewed (~$30M)_"), rec2))
    assert a.verdict == "verified" and {f.check: f for f in a.findings}["passage"].evidence["text_source"] == "record"
