"""Finders and validators as plug-ins: the regex method, a custom method, the
optional model method as a side reading, and the policy switch."""
import asyncio

from app.sourcecheck import methods as me
from app.sourcecheck.citations import check_citation
from app.sourcecheck.docs_gen import render
from app.sourcecheck.pages import check_page
from app.sourcecheck.runner import check_document
from app.sourcecheck.types import Citation, Document, Policy
from tests.sourcecheck.conftest import ARTICLE_URL, page


def run(coro):
    return asyncio.run(coro)


def outcomes(res):
    return {f.check: f.outcome for f in res.findings}


CVE_HTML = page("article_with_sidebar.html").replace(
    "<p>Analysts said", "<p>The flaw is tracked as CVE-2026-85889, a CVSS 10.0 issue fixed in version 3.0.123 for $40 million.</p><p>Analysts said")


def test_regex_patterns_are_hard_datapoints(host):
    host.pages["https://healthwire.example/cve"] = {"status": 200, "html": CVE_HTML}
    rec = run(check_page("https://healthwire.example/cve", host=host))
    ok = run(check_citation(Citation("A1", "https://healthwire.example/cve", "The flaw CVE-2026-85889 was fixed in version 3.0.123."),
                            rec, allow_open_web=True))
    d = next(f for f in ok.findings if f.check == "datapoints")
    kinds = {(x["kind"], x["text"]) for x in d.evidence["found"]}
    assert ("pattern", "CVE-2026-85889") in kinds and ("pattern", "3.0.123") in kinds
    assert ok.verdict == "partial"                                  # all found, no quote
    bad = run(check_citation(Citation("A2", "https://healthwire.example/cve", "The flaw CVE-2026-85890 was fixed in version 3.0.124."),
                             rec, allow_open_web=True))
    assert bad.verdict == "unsupported" and "CVE-2026-85890" in bad.why


def test_policy_can_add_a_pattern_and_disable_a_method(host):
    host.pages["https://healthwire.example/cve"] = {"status": 200, "html": CVE_HTML}
    rec = run(check_page("https://healthwire.example/cve", host=host))
    # a caller-specific pattern: product codes like PRD-1234
    res = run(check_citation(Citation("A3", "https://healthwire.example/cve", "Product PRD-9999 was recalled."), rec,
                             allow_open_web=True, patterns={"product": r"\bPRD-\d{4}\b"}))
    d = next(f for f in res.findings if f.check == "datapoints")
    assert any(x["kind"] == "pattern" and x["text"] == "PRD-9999" for x in d.evidence["missing"])
    # the regex method switched off: the CVE is no longer a datapoint at all
    res = run(check_citation(Citation("A4", "https://healthwire.example/cve", "The flaw CVE-2026-85890 was fixed."), rec,
                             allow_open_web=True, methods=["exact_passage", "figures", "names", "dates"]))
    d = next(f for f in res.findings if f.check == "datapoints")
    assert not any(x["kind"] == "pattern" for x in d.evidence["found"] + d.evidence["missing"])
    assert d.evidence["validators"] == ["figures", "names", "dates"]


def test_model_method_is_a_side_reading_that_never_changes_the_verdict(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    cit = Citation("A5", ARTICLE_URL, "Oviva said the market was selective.")
    plain = run(check_citation(cit, rec))
    assert outcomes(plain)["paraphrase"] == "not_requested" and not host.jev_answers
    host.jev_answers.append({"model": "jev-test", "answers": {"relation": {"choice": "supports",
                            "probabilities": {"supports": 0.92, "contradicts": 0.02, "says_nothing": 0.06}}, "src_0": {"noul": 0.9}}})
    with_model = run(check_citation(cit, rec, host=host, methods=list(me.DEFAULT_METHODS) + ["jev_paraphrase"]))
    o = outcomes(with_model)
    assert o["paraphrase"] == "supports"
    assert with_model.verdict == plain.verdict == "partial"          # the reading is beside the verdict, not in it
    para = next(f for f in with_model.findings if f.check == "paraphrase")
    assert para.evidence["kind"] == "model" and para.evidence["chunk_text"] and para.evidence["probabilities"]["supports"] == 0.92
    # and when Jev does not answer, the side reading says so and the verdict is still the same
    host.jev_answers.append(None)
    silent = run(check_citation(cit, rec, host=host, methods=list(me.DEFAULT_METHODS) + ["jev_paraphrase"]))
    assert outcomes(silent)["paraphrase"] == "unchecked" and silent.verdict == "partial"


def test_a_policy_enables_methods_and_the_run_records_them(host):
    host.jev_answers.append({"model": "jev-test", "answers": {"relation": {"choice": "says_nothing",
                            "probabilities": {"says_nothing": 0.8}}, "src_0": {"noul": 0.1}}})
    pol = Policy(name="with_model", hold_on=["contradicted"], unchecked_holds=False,
                 methods=list(me.DEFAULT_METHODS) + ["jev_paraphrase"])
    res = run(check_document(Document(caller="t", document_ref="d", site="t", trigger_kind="shadow", triggered_by="pytest",
                                      citations=[Citation("A1", ARTICLE_URL, "Oviva said the market was selective.")], policy=pol), host=host))
    assert res.versions["method:jev_paraphrase"] == "jev_paraphrase/1"
    assert res.citations[0].verdict == "partial"
    calls = host.store().calls
    assert len(calls) == 1 and calls[0]["tier"] == "jev" and calls[0]["response"]["outcome"] == "says_nothing"


def test_a_new_method_registers_itself_and_appears_in_docs_and_versions():
    class Hashtags(me.Validator):
        """Every #hashtag in the sentence must be in the body."""
        NAME = "hashtags"
        VERSION = "1"

        def validate(self, sentence, body, full, *, context):
            import re
            return [me.Datapoint("pattern", t, t.lower() in body.lower()) for t in re.findall(r"#\w+", sentence)]
    try:
        assert "hashtags" in me.VALIDATORS
        assert "`hashtags` (hashtags/1)" in render()
        assert me.method_versions(["hashtags"]) == {"hashtags": "hashtags/1"}
        assert me.methods_hash(["figures"]) != me.methods_hash(["figures", "hashtags"])
    finally:
        me.VALIDATORS.pop("hashtags", None)


def test_default_methods_are_the_deterministic_set():
    assert me.enabled(None) == list(me.DEFAULT_METHODS)
    assert me.model_methods(me.enabled(None)) == []
    assert all(me.VALIDATORS[n].KIND == "deterministic" for n in me.DEFAULT_METHODS if n in me.VALIDATORS)
