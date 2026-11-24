"""The quote and the link are separate questions (owner, 25 Oct 2026).

The quote is judged against our stored copy of the page, which is the text of
record, whatever the link does today. Whether the link still opens is the page's
liveness. The strict report policy holds a document that cites a link which no
longer exists; a blocked or paywalled link does not hold, because the article is
still there for a reader."""
import asyncio

from app.sourcecheck.host import ArticleRef
from app.sourcecheck.pages import check_page
from app.sourcecheck.runner import check_document
from app.sourcecheck.types import Citation, Document
from tests.sourcecheck.conftest import MARKDOWN_PAGE

GONE = "https://healthwire.example/gone"
BLOCKED = "https://blocked.example/story"
QUOTE = "it had raised 60 million euros to extend"


def run(coro):
    return asyncio.run(coro)


def _held(host, url, art_id):
    host.articles[url] = ArticleRef(id=art_id, url=url, title="Oviva raises funding for GLP-1 programme", summary="Oviva raised money.")
    host.texts[art_id] = MARKDOWN_PAGE


def _doc(url, policy, quote=QUOTE):
    return Document(caller="t", document_ref="d", site="t", trigger_kind="shadow", triggered_by="pytest", policy=policy,
                    citations=[Citation("A1", url, "Oviva raised 60 million euros.", quote=quote)])


def test_quote_in_the_stored_copy_of_a_dead_link_is_verified_and_the_strict_policy_holds_on_the_link(host):
    _held(host, GONE, "art-gone")
    res = run(check_document(_doc(GONE, "customer_report_strict"), host=host))
    assert res.pages[0].liveness == "dead"
    assert res.citations[0].verdict == "verified"                 # the quote is right: it is in the article as we stored it
    assert res.verdict == "hold" and any("no longer exist" in r for r in res.counts["reasons"])
    assert res.counts["liveness"] == {"dead": 1}
    # the advisory policy reports the dead link but does not hold on it
    res = run(check_document(_doc(GONE, "interactive_advisory"), host=host))
    assert res.citations[0].verdict == "verified" and res.verdict == "pass" and res.counts["liveness"] == {"dead": 1}


def test_a_wrong_quote_on_a_dead_link_is_still_unsupported(host):
    _held(host, GONE, "art-gone")
    res = run(check_document(_doc(GONE, "interactive_advisory", quote="it had raised 90 million euros to extend"), host=host))
    assert res.citations[0].verdict == "unsupported"


def test_a_blocked_link_does_not_hold_a_strict_report(host):
    _held(host, BLOCKED, "art-blocked")
    res = run(check_document(_doc(BLOCKED, "customer_report_strict"), host=host))
    assert res.pages[0].liveness == "blocked"
    assert res.citations[0].verdict == "verified" and res.verdict == "pass"


def test_a_recent_404_keeps_the_link_dead_without_fetching_again(host):
    _held(host, GONE, "art-gone")
    first = run(check_page(GONE, host=host))
    assert first.liveness == "dead"
    fetched = len(host.fetch_log) if hasattr(host, "fetch_log") else None
    second = run(check_page(GONE, host=host))
    assert second.liveness == "dead"
    live = {f.check: f for f in second.findings}["liveness"]
    assert live.evidence.get("recorded") is True and live.evidence["status"] == 404
    assert [a.method for a in second.attempts if a.method != "stored"] == []     # no second fetch
    if fetched is not None:
        assert len(host.fetch_log) == fetched
