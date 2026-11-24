"""The document runner: policies, dedupe, reuse, deadlines, the audit rows."""
import asyncio
import json

from app.sourcecheck import redact
from app.sourcecheck.docs_gen import render
from app.sourcecheck.runner import check_document, record_event
from app.sourcecheck.types import Budget, Citation, Document
from tests.sourcecheck.conftest import ARTICLE_URL


def run(coro):
    return asyncio.run(coro)


def doc(cits, policy="customer_report_strict", **kw):
    return Document(caller="test", document_ref="doc-1", site="test", citations=cits, policy=policy,
                    trigger_kind="shadow", triggered_by="pytest", **kw)


def test_strict_policy_holds_on_an_unsupported_citation(host):
    res = run(check_document(doc([
        Citation("A1", ARTICLE_URL, "Oviva raised 60 million euros.", quote="it had raised 60 million euros to extend"),
        Citation("A2", ARTICLE_URL, "Oviva raised 90 million euros.", printed_title="Oviva raises funding for GLP-1 programme"),
    ]), host=host))
    assert res.verdict == "hold"
    assert res.counts["verdicts"] == {"verified": 1, "unsupported": 1}
    assert len(res.pages) == 1                      # one page check for two citations of one URL
    assert res.run_id == 1
    store = host.store()
    assert store.runs[0]["verdict"] == "hold" and store.runs[0]["trigger_kind"] == "shadow"
    assert len(store.checks) == 2 and store.checks[0]["versions_hash"]
    assert all(c.run_id == 1 for c in store.captures)


def test_advisory_policy_passes_with_unchecked(host):
    res = run(check_document(doc([
        Citation("A1", "https://down.example/x", "Anything."),
        Citation("A2", ARTICLE_URL, "Oviva raised 60 million euros.", quote="it had raised 60 million euros to extend"),
    ], policy="interactive_advisory"), host=host))
    assert res.counts["verdicts"]["unreachable"] == 1
    assert res.verdict == "pass"                    # unreachable is not held by this policy
    res = run(check_document(doc([Citation("A1", "https://consent.example/story", "Oviva said the market was selective.")],
                                 policy="interactive_advisory", budget=Budget(fetches=0)), host=host))
    assert res.verdict == "pass_with_unchecked"     # no fetch budget and no cached page: unchecked, allowed here


def test_strict_policy_holds_on_unchecked(host):
    res = run(check_document(doc([Citation("A1", ARTICLE_URL, "Oviva said the market was selective.")],
                                 budget=Budget(fetches=0)), host=host))
    assert res.verdict == "hold" and "unchecked" in res.counts["reasons"][0]


def test_a_check_is_reused_for_the_same_claim_and_page(host):
    c = Citation("A1", ARTICLE_URL, "Oviva raised 60 million euros.", quote="it had raised 60 million euros to extend")
    run(check_document(doc([c]), host=host))
    res = run(check_document(doc([c]), host=host))
    assert res.citations[0].why.startswith("Reused")
    assert len(host.store().checks) == 2            # the reuse is still a row of its own run


def test_deadline_marks_citations_unchecked(host):
    res = run(check_document(doc([Citation("A1", ARTICLE_URL, "x.")], budget=Budget(deadline_s=0)), host=host))
    assert res.citations[0].verdict == "unchecked" and res.skipped


def test_events_and_export_bundle(host):
    res = run(check_document(doc([Citation("A1", ARTICLE_URL, "Oviva raised 60 million euros.",
                                           quote="it had raised 60 million euros to extend")]), host=host))
    run(record_event(host, run_id=res.run_id, kind="approved", actor="user-7", actor_kind="person", note="ok"))
    bundle = run(host.store().run_bundle(res.run_id))
    assert bundle["run"]["id"] == res.run_id and bundle["events"][0]["kind"] == "approved"
    assert bundle["captures"] and bundle["checks"]
    json.dumps(bundle, default=str)                 # serialisable
    assert res.to_json()


def test_secrets_never_reach_stored_errors(host, monkeypatch):
    monkeypatch.setenv("BRIGHTDATA_MCP_TOKEN", "sekrit-token-value-123")
    host.pages["https://down.example/x"] = {"exception": RuntimeError("failed https://mcp?token=sekrit-token-value-123 x")}
    res = run(check_document(doc([Citation("A1", "https://down.example/x", "x.")]), host=host))
    dumped = json.dumps(run(host.store().run_bundle(res.run_id)), default=str) + res.to_json()
    assert "sekrit-token-value-123" not in dumped
    assert redact.redact("a sekrit-token-value-123 b") == "a <redacted> b"


def test_docs_cover_every_check():
    text = render()
    for name in ("identity", "liveness", "quality", "title", "passage", "datapoints", "paraphrase"):
        assert f"### `{name}`" in text


def test_a_sentence_with_two_citations_is_judged_across_both_pages(host):
    # The figure 60 million is only in the article; the clinics figure only in the other page.
    claim = "Oviva raised 60 million euros while the state allotted 900,000 rupees for clinics."
    res = run(check_document(doc([
        Citation("A1", ARTICLE_URL, claim, printed_title="Oviva raises funding for GLP-1 programme"),
        Citation("A2", "https://hindutimes.example/clinics", claim),
    ], policy="open_web_research"), host=host))
    assert {c.verdict for c in res.citations} == {"unsupported"}       # each page alone misses a figure
    assert len(res.sentences) == 1 and res.sentences[0].verdict == "partial"   # all datapoints covered, no quote
    assert res.verdict == "pass"


def test_social_post_titles_are_not_compared(host):
    host.pages["https://www.linkedin.com/posts/oviva_funding"] = {"status": 200, "html": host.pages[ARTICLE_URL]["html"]}
    res = run(check_document(doc([Citation("A1", "https://www.linkedin.com/posts/oviva_funding",
                                           "Oviva raised 60 million euros.", printed_title="Oviva: we raised money",
                                           quote="it had raised 60 million euros to extend")], policy="open_web_research"), host=host))
    assert res.counts["outcomes"]["title"] == {"not_applicable": 1}
    assert res.citations[0].verdict == "verified"


def test_replay_reproduces_a_stored_run(host):
    from app.sourcecheck.checks import Datapoints, Passage, Title
    from app.sourcecheck.citations import verdict_for
    from app.sourcecheck.types import PageRecord
    res = run(check_document(doc([
        Citation("A1", ARTICLE_URL, "Oviva raised 60 million euros.", quote="it had raised 60 million euros to extend"),
        Citation("A2", ARTICLE_URL, "Oviva raised 90 million euros.", printed_title="Oviva raises funding for GLP-1 programme"),
        Citation("A3", ARTICLE_URL, "Oviva works with the National Health Service in England."),
    ]), host=host))
    bundle = run(host.store().run_bundle(res.run_id))
    caps = {c["id"]: next(x for x in host.store().captures if x.id == c["id"]) for c in bundle["captures"]}
    for row in bundle["checks"]:
        cap = caps[row["capture_id"]]
        rec = PageRecord(url=row["url"], canonical_url=row["canonical_url"], capture=cap, capture_id=cap.id,
                         page_title=cap.page_title, stored_title="Oviva raises funding for GLP-1 programme",
                         liveness="live", quality=cap.quality, identity="known")
        cit = Citation(ref=row["ref"], url=row["url"], claim_text=row["claim_text"], printed_title=row["printed_title"],
                       quote=row["quote"])
        findings = [Title().run(cit, rec), Passage().run(cit, rec), Datapoints().run(cit, rec)]
        verdict, _ = verdict_for(findings, rec, allow_open_web=False)
        assert verdict == row["verdict"], row["ref"]
        stored = [f["outcome"] for f in row["findings"] if f["check"] != "paraphrase"]
        assert [f.outcome for f in findings] == stored, row["ref"]
