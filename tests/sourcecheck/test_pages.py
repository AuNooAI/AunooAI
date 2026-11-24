"""The page layer on the fake host: identity, liveness, quality, caching, budget."""
import asyncio

import pytest

from app.sourcecheck.fetchers import DirectFetcher
from app.sourcecheck.pages import check_page
from app.sourcecheck.types import Budget
from tests.sourcecheck.conftest import ARTICLE_CANON, ARTICLE_URL


def run(coro):
    return asyncio.run(coro)


def test_live_article_is_known_live_and_usable(host):
    rec = run(check_page(ARTICLE_URL, host=host))
    assert rec.canonical_url == ARTICLE_CANON
    assert rec.identity == "known" and rec.article_id == "art-1"
    assert rec.liveness == "live"
    assert rec.quality in ("usable", "short_usable")
    assert rec.page_title.startswith("Oviva raises funding")
    assert rec.capture_id is not None
    # every attempt was stored, in order
    assert [c.method for c in host.store().captures] == ["stored", "direct"]


def test_stored_text_is_used_when_usable(host):
    host.texts["art-1"] = ("Oviva raises funding for GLP-1 programme\n\n" + "Oviva said it had raised 60 million euros. " * 60)
    rec = run(check_page(ARTICLE_URL, host=host))
    stored = next(a for a in rec.attempts if a.method == "stored")
    assert stored.quality == "usable"                # the stored text answered the content question
    assert rec.liveness == "live"                    # and the free direct route still ran for liveness
    assert rec.capture.method in ("stored", "direct")
    assert [a.method for a in rec.attempts] == ["stored", "direct"]   # no paid route when text is held


def test_404_is_dead(host):
    rec = run(check_page("https://healthwire.example/gone", host=host))
    assert rec.liveness == "dead" and rec.identity == "unknown"
    assert not rec.usable()


def test_soft_404(host):
    rec = run(check_page("https://healthwire.example/soft", host=host))
    assert rec.liveness == "soft_404"


def test_paywall_bot_wall_consent(host):
    assert run(check_page("https://ledger.example/exclusive", host=host)).liveness == "paywall"
    assert run(check_page("https://blocked.example/story", host=host)).liveness == "blocked"
    rec = run(check_page("https://consent.example/story", host=host))
    assert rec.quality == "consent_page" and not rec.usable()


def test_redirects(host):
    assert run(check_page("https://healthwire.example/old-path", host=host)).liveness == "redirect_home"
    rec = run(check_page("https://healthwire.example/moved", host=host))
    assert rec.liveness == "moved" and rec.final_url.endswith("/health/oviva-secures-60m")


def test_connection_failure_is_unreachable_not_dead(host):
    rec = run(check_page("https://down.example/x", host=host))
    assert rec.liveness == "unreachable"
    assert "connection refused" in rec.attempts[-1].error


def test_ssrf_guard_refuses_without_a_request():
    f = DirectFetcher(transport=None)  # a request would fail loudly
    cap = run(f.fetch("http://127.0.0.1:8001/x", timeout=1, max_bytes=100))
    assert cap.error.startswith("not fetched") and cap.status is None
    cap = run(f.fetch("file:///etc/passwd", timeout=1, max_bytes=100))
    assert "scheme" in cap.error


def test_capture_is_reused_within_ttl(host):
    rec1 = run(check_page(ARTICLE_URL, host=host))
    n = len(host.store().captures)
    rec2 = run(check_page(ARTICLE_URL, host=host))
    assert rec2.from_cache and rec2.capture_id == rec1.capture_id
    assert len(host.store().captures) == n          # no new fetch
    rec3 = run(check_page(ARTICLE_URL, host=host, fresh=True))
    assert not rec3.from_cache and len(host.store().captures) > n


def test_fetch_budget_spent_is_unchecked(host):
    rec = run(check_page("https://healthwire.example/soft", host=host, take_fetch=lambda: False))
    assert rec.liveness == "unchecked"
    assert any(a.error.startswith("budget") for a in rec.attempts)


def test_markdown_route_marks_regions(host):
    rec = run(check_page("https://bd.example/md", host=host))
    assert rec.capture.extractor == "markdown"
    assert rec.capture.regions["links"] and rec.capture.regions["furniture"]
    assert rec.quality in ("usable", "short_usable")


def test_bluesky_route_reads_the_post_text_and_applies_only_to_bsky(host):
    from app.sourcecheck.fetchers import BlueskyFetcher, StoredFetcher
    url = "https://bsky.app/profile/huntbase.bsky.social/post/3mivn5ah5n32e"

    async def fake(u, timeout):
        return {"status": 200, "thread": {"post": {"author": {"handle": "huntbase.bsky.social", "displayName": "Huntbase"},
                "record": {"text": "Nation state group TA416 changed attack approaches multiple times per campaign and stayed hidden for 600+ days."},
                "embed": {"external": {"title": "Huntbase blog", "description": "Persistent threat hunting."}}}}}
    bsky = BlueskyFetcher(transport=fake)
    assert bsky.applies(url) and not bsky.applies("https://example.com/x")
    host.fetchers = lambda: [StoredFetcher(host), bsky]
    rec = run(check_page(url, host=host))
    assert rec.capture.method == "bluesky" and rec.quality == "short_usable"
    assert "TA416" in rec.capture.body_text and "Huntbase blog" in rec.capture.full_text
    assert rec.page_title.startswith("Huntbase:")
