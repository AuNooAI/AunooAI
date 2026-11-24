"""Name matching fixes from the 25 Oct 2026 measurement of every name gap in the
audit tables. Each case here was a name the page carries that the matcher missed,
or a word the extractor wrongly took for a name."""
import asyncio

from app.sourcecheck import methods as me, textmatch as tm
from app.sourcecheck.citations import check_citation
from app.sourcecheck.pages import check_page
from app.sourcecheck.types import Citation
from tests.sourcecheck.conftest import ARTICLE_URL


def names(sentence, body):
    return {d.text: d.found for d in me.Names().validate(sentence, body, body, context={})}


def test_markdown_italics_fold_to_their_words():
    assert names("The review was published in Nature Photonics.",
                 "The review is published in _Nature Photonics_ (link).") == {"Nature Photonics": True}


def test_a_latin_word_beside_japanese_text_is_a_word_of_its_own():
    assert tm.fold("TypeSafe AIのJev") == "typesafe ai jev"
    assert names("Posts discussed Jev by TypeSafe.", "AI SOCプラットフォーム。TypeSafe AIのJev、OpenAIのDecisions API") == \
        {"Jev": True, "TypeSafe": True}


def test_a_name_written_as_a_hashtag_counts():
    got = names("They were at BSides London and Black Hat Europe.", "Coming soon.\n#BsidesLondon #SecOps #BlackhatEurope")
    assert got == {"BSides": True, "London": True, "Black Hat Europe": True}


def test_the_capitalised_run_as_written_counts():
    # "Two" and "Security" are everyday words, so the name alone is "System"; the run is on the page.
    assert names("System Two Security announced Nightwatch.", "System Two Security announced Nightwatch today.") == \
        {"System": True, "Nightwatch": True}


def test_a_two_word_name_may_appear_by_one_of_its_words():
    got = me.Names().validate("Novo Nordisk plans more capacity.", "Every time Novo urges investors to look ahead.", "", context={})
    assert [(d.text, d.found, d.note) for d in got] == [("Novo Nordisk", True, "by the word 'Novo'")]
    # but never by an everyday word, and never by a short one
    assert names("Kai Eberhardt said so.", "Kai said so.") == {"Kai Eberhardt": False}


def test_plurals_of_everyday_acronyms_and_quoted_title_words_are_not_names():
    assert tm.names_in("Datasets from Cylerian went to SOCs and VCs.") == ["Cylerian"]
    assert tm.names_in('A launch by Huntbase added an "Intelligence area" for detection.') == ["Huntbase"]


def test_a_name_missing_from_the_record_is_found_in_another_usable_text_of_the_page(host):
    """Datapoints look where the passage finder looks: the record first, then the
    page's other usable texts."""
    from tests.sourcecheck.conftest import MARKDOWN_PAGE
    host.texts["art-1"] = MARKDOWN_PAGE.replace("Led by Sofina", "").replace("The round was led by Sofina.", "")
    rec = run(check_page(ARTICLE_URL, host=host))
    assert rec.capture.method == "stored" and len(rec.attempts) == 2
    res = run(check_citation(Citation("A", ARTICLE_URL, "Oviva raised 60 million euros in a round led by Sofina."), rec))
    d = {f.check: f for f in res.findings}["datapoints"]
    sofina = next(x for x in d.evidence["found"] if x["text"] == "Sofina")
    assert sofina["via"] == "live:direct" and res.verdict == "partial"


def run(coro):
    return asyncio.run(coro)
