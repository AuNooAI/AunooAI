"""URLs, the in-memory store's rules, redaction and the runner's policy maths."""
import asyncio
from datetime import timedelta

import pytest

from app.sourcecheck import redact, urls
from app.sourcecheck.store import MemoryStore
from app.sourcecheck.types import Capture, Policy
from app.sourcecheck.runner import document_verdict, resolve_policy
from app.sourcecheck.types import CitationResult


def run(coro):
    return asyncio.run(coro)


# ── urls ──────────────────────────────────────────────────────────────────

def test_canonical_strips_tracking_and_normalises_host_but_keeps_meaningful_query():
    a = urls.canonical("HTTPS://WWW.Example.com:443/a/b/?utm_source=x&id=7&fbclid=y#frag")
    assert a == "https://www.example.com/a/b/?id=7"
    assert urls.canonical("http://example.com") == "http://example.com/"
    assert urls.canonical("not a url at all") == "not a url at all"
    assert urls.same_page("https://x.com/p?utm_medium=a", "https://x.com/p")


def test_registered_domain_handles_second_level_suffixes():
    assert urls.registered_domain("www.bbc.co.uk") == "bbc.co.uk"
    assert urls.registered_domain("www.wsj.com") == "wsj.com"
    assert urls.registered_domain("news.example.com.au") == "example.com.au"


def test_google_wrappers_are_recognised_and_opened_offline():
    assert urls.is_wrapper("https://news.google.com/rss/articles/CBMi")
    assert urls.is_wrapper("https://www.google.com/url?q=https://example.com/x&sa=D")
    assert urls.unwrap("https://www.google.com/url?q=https://example.com/x&sa=D") == "https://example.com/x"
    assert urls.unwrap("https://example.com/plain") is None
    assert not urls.is_wrapper("https://example.com/plain")


def test_fetch_guard_refuses_private_and_odd_targets_without_resolving():
    assert urls.fetch_allowed("http://127.0.0.1/x", resolve=False)[0] is False
    assert urls.fetch_allowed("http://10.0.0.5/x", resolve=False)[0] is False
    assert urls.fetch_allowed("http://localhost/x", resolve=False)[0] is False
    assert urls.fetch_allowed("ftp://example.com/x", resolve=False)[0] is False
    assert urls.fetch_allowed("file:///etc/passwd", resolve=False)[0] is False
    assert urls.fetch_allowed("https://example.com/x", resolve=False) == (True, "")


def test_path_changed_tells_home_from_other_from_same():
    assert urls.path_changed("https://x.com/news/story-1", "https://x.com/") == "home"
    assert urls.path_changed("https://x.com/news/story-1", "https://x.com/news/story-2") == "other"
    assert urls.path_changed("https://x.com/news/story-1", "https://x.com/news/story-1?utm_source=a") == ""
    assert urls.path_changed("https://x.com/news/story-1", "") == ""


# ── store ─────────────────────────────────────────────────────────────────

def _cap(canon, method="direct", quality="usable", fetched="2026-10-25T10:00:00Z", status=200, error=None, retryable=False):
    return Capture(url=canon, canonical_url=canon, method=method, fetched_at=fetched, quality=quality, status=status,
                   error=error, retryable=retryable)


def test_memory_store_latest_capture_respects_usability_and_age():
    st = MemoryStore()
    run(st.add_capture(_cap("https://x/1", quality="missing")))
    assert run(st.latest_capture("https://x/1", max_age=timedelta(days=30), usable_only=True)) is None
    run(st.add_capture(_cap("https://x/1", quality="usable", fetched="2020-01-01T00:00:00Z")))
    assert run(st.latest_capture("https://x/1", max_age=timedelta(days=30), usable_only=True)) is None   # too old
    cap = _cap("https://x/1", quality="usable")
    from datetime import datetime, timezone
    cap.fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    run(st.add_capture(cap))
    assert run(st.latest_capture("https://x/1", max_age=timedelta(days=30), usable_only=True)).id == cap.id


def test_memory_store_recent_failures_only_count_lasting_refusals():
    st = MemoryStore()
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    run(st.add_capture(_cap("https://x/2", status=403, quality="missing", error="HTTP 403", fetched=now)))
    run(st.add_capture(_cap("https://x/2", method="firecrawl", status=None, quality="missing", error="timeout", retryable=True, fetched=now)))
    run(st.add_capture(_cap("https://x/2", method="stored", status=None, quality="missing", error="no stored text", fetched=now)))
    fails = run(st.recent_failures("https://x/2", days=7))
    assert fails == {"direct": "HTTP 403"}          # a timeout and the stored route never count as lasting


def test_memory_store_runs_are_written_once():
    st = MemoryStore()
    rid = run(st.start_run({"site": "t", "caller": "t", "document_ref": "d", "trigger_kind": "cli"}))
    run(st.finish_run(rid, {"verdict": "pass"}))
    with pytest.raises(RuntimeError):
        run(st.finish_run(rid, {"verdict": "hold"}))


def test_memory_store_find_check_matches_claim_capture_and_versions():
    st = MemoryStore()
    run(st.add_check({"run_id": 1, "ref": "a", "url": "u", "claim_hash": "h", "capture_id": 5, "versions_hash": "v1", "verdict": "verified", "findings": []}))
    assert run(st.find_check("h", 5, "v1"))["verdict"] == "verified"
    assert run(st.find_check("h", 5, "v2")) is None
    assert run(st.find_check("h", 6, "v1")) is None


# ── redaction ─────────────────────────────────────────────────────────────

def test_redact_hides_env_secrets_and_query_tokens(monkeypatch):
    monkeypatch.setenv("SOME_API_KEY", "abcdefghijklmnop")
    monkeypatch.setenv("OTHER_TOKEN", "zzzzzzzzzzzz")
    out = redact.redact("call to https://h/mcp?token=abc123xyz failed with abcdefghijklmnop and zzzzzzzzzzzz")
    assert "abcdefghijklmnop" not in out and "zzzzzzzzzzzz" not in out and "abc123xyz" not in out
    assert out.count("<redacted>") == 3


# ── policy maths ──────────────────────────────────────────────────────────

def _res(verdict):
    return CitationResult(ref="r", url="u", canonical_url="u", article_id=None, capture_id=None, verdict=verdict)


def test_document_verdict_follows_the_policy():
    strict = Policy()
    assert document_verdict([_res("verified"), _res("partial")], strict)[0] == "pass"
    assert document_verdict([_res("verified"), _res("unsupported")], strict)[0] == "hold"
    assert document_verdict([_res("unchecked")], strict)[0] == "hold"
    advisory = Policy(name="a", hold_on=["contradicted"], unchecked_holds=False)
    assert document_verdict([_res("unsupported"), _res("unchecked")], advisory)[0] == "pass_with_unchecked"
    share = Policy(name="s", hold_on=[], unchecked_holds=False, min_verified_share=0.5)
    v, counts = document_verdict([_res("verified"), _res("partial"), _res("partial")], share)
    assert v == "hold" and any("verified share" in r for r in counts["reasons"])


def test_resolve_policy_prefers_the_store_then_the_defaults_then_fails():
    st = MemoryStore()
    st.policies["tenant_strict"] = {"hold_on": ["unsupported"], "unchecked_holds": False, "methods": ["exact_passage", "figures"]}
    pol = run(resolve_policy("tenant_strict", st))
    assert pol.name == "tenant_strict" and pol.methods == ["exact_passage", "figures"] and pol.unchecked_holds is False
    assert run(resolve_policy("interactive_advisory", st)).hold_on == ["contradicted"]
    assert run(resolve_policy(Policy(name="inline"), st)).name == "inline"
    with pytest.raises(ValueError):
        run(resolve_policy("no_such_policy", st))
