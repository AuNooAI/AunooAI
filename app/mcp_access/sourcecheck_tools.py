"""Source checks over MCP: does the page a sentence cites say what the
sentence claims? For an assistant to check its own draft before it answers,
and for a person to check any cited claim.

Two tools, both read-only for the caller and free of model calls:

``check_sources`` takes the citations of a draft (sentence, url, printed
title, quote) and returns one verdict per citation and per sentence, from
text matching against the fetched page: ``verified`` only when the quote is
in the article body as written; ``partial`` when no quote was given but
every figure, name and date is in the body; ``unsupported`` when a figure,
date, name or the quote is not there or the title belongs to another article;
``unreachable`` when the page gives no usable text. Every finding carries a
plain-language ``why`` and the evidence (offsets, the page's own words).

``check_page`` takes one URL and returns what the page layer found: whether
it is one of our articles, whether it is live, and what text we hold.

Both run the same package the shadow runners use (``app/sourcecheck``,
spec ``docs/SOURCE_CHECK_SPEC.md``), write their runs to the append-only
source-check tables with ``trigger_kind = "mcp"``, and never hold or change
anything. The caller decides what to do with the verdicts.
"""
from __future__ import annotations

import asyncio
from typing import Any, Awaitable, Callable

from .errors import ToolError
from .tools import ToolSpec

MAX_CITATIONS = 60
TIMEOUT_SECONDS = 90.0

_CITATION_SCHEMA = {
    "type": "object",
    "properties": {
        "ref": {"type": "string", "description": "Your own id for this citation, echoed back (optional)"},
        "url": {"type": "string", "description": "The URL the sentence cites"},
        "claim": {"type": "string", "description": "The sentence or claim attributed to the url"},
        "title": {"type": "string", "description": "The title you print for this source (optional)"},
        "quote": {"type": "string", "description": "A verbatim quote you attribute to the page (optional; this is what earns 'verified')"},
    },
    "required": ["url", "claim"],
}

SPECS: dict[str, ToolSpec] = {
    "check_sources": ToolSpec(
        name="check_sources",
        site_wide=True,
        description=(
            "Check the citations in a draft against the pages they cite, by text matching, no model. "
            "For each citation: is the URL one of this site's articles and live; does the printed title belong "
            "to it; is the quote in the article body as written; are the sentence's figures, names and dates in "
            "the body. Verdicts: verified (quote found), partial (datapoints found, no quote), unsupported "
            "(a figure, date, name or the quote is not in the page, or the title is another article's), unreachable, "
            "unchecked. Sentences citing several pages are judged across all of them. Pass up to 60 citations. "
            "Use it on your own answer before you return it; cite a passage if you want 'verified'."
        ),
        properties={
            "citations": {"type": "array", "items": _CITATION_SCHEMA, "description": "The draft's citations"},
            "policy": {"type": "string", "enum": ["interactive_advisory", "customer_report_strict", "open_web_research"],
                       "default": "interactive_advisory",
                       "description": "Which verdicts count against the document; open_web_research also checks URLs that are not this site's articles"},
            "document_ref": {"type": "string", "description": "Your id for the draft, for the audit record (optional)"},
            "methods": {"type": "array", "items": {"type": "string"},
                        "description": "Finders, validators and enrichers to run (optional). Default: exact_passage, figures, names, "
                                       "dates, regex_patterns, mbfc_reputation (the outlet's Media Bias/Fact Check record via the saas "
                                       "trust service), ai_tells (does the cited page itself read as AI-written). Add jev_paraphrase "
                                       "for a model's side reading of paraphrased claims; it is reported beside the verdict and never changes it."},
            "patterns": {"type": "object", "additionalProperties": {"type": "string"},
                         "description": "Extra named regexes for regex_patterns (optional), e.g. {\"product\": \"\\\\bPRD-\\\\d{4}\\\\b\"}; "
                                        "a pattern in a sentence that is not in the page fails the citation"},
        },
        required=("citations",),
        timeout=TIMEOUT_SECONDS + 10,
        max_bytes=512 * 1024,
    ),
    "check_page": ToolSpec(
        name="check_page",
        site_wide=True,
        description=(
            "What this site holds and can fetch for one URL: whether it is one of our articles, whether the page is "
            "live (or dead, moved, paywalled, blocked), what text we have (usable, short, consent page ...) and the "
            "page's own headline. No model. Use before citing a page you are unsure about."
        ),
        properties={"url": {"type": "string", "description": "The URL to check"},
                    "fresh": {"type": "boolean", "default": False, "description": "Fetch again even if a recent capture exists"}},
        required=("url",),
        timeout=60.0,
        max_bytes=64 * 1024,
    ),
}

_host_instance: Any = None


def _host():
    """One host per process; its engine pool is small and reused."""
    global _host_instance
    if _host_instance is None:
        from app.sourcecheck_host import MonolithHost
        _host_instance = MonolithHost()
    return _host_instance


def _slim_page(rec: dict[str, Any]) -> dict[str, Any]:
    cap = rec.get("capture") or {}
    return {
        "url": rec["url"], "canonical_url": rec["canonical_url"], "final_url": rec.get("final_url"),
        "article_id": rec.get("article_id"), "identity": rec["identity"], "liveness": rec["liveness"],
        "quality": rec["quality"], "reputation": rec.get("reputation"), "origin": rec.get("origin"),
        "page_title": rec.get("page_title"), "stored_title": rec.get("stored_title"),
        "published": rec.get("published"), "capture_id": rec.get("capture_id"),
        "text_chars": cap.get("chars"), "fetched_via": cap.get("method"),
        "findings": [{"check": f["check"], "outcome": f["outcome"], "why": f["why"],
                      **({"evidence": {k: v for k, v in (f.get("evidence") or {}).items() if k in ("rating", "bias", "reasons", "owner", "tell_count", "words", "tells_per_1000_words")}}
                         if f["check"] in ("reputation", "origin") else {})}
                     for f in rec.get("findings", [])],
    }


async def check_sources(ctx=None, citations: list[dict[str, Any]] | None = None,
                        policy: str = "interactive_advisory", document_ref: str | None = None,
                        methods: list[str] | None = None, patterns: dict[str, str] | None = None) -> dict[str, Any]:
    from app.sourcecheck import methods as me
    from app.sourcecheck.runner import check_document, resolve_policy
    from app.sourcecheck.types import Budget, Citation, Document
    if not isinstance(citations, list) or not citations:
        raise ToolError("citations is required: a list of {url, claim, title?, quote?}")
    if len(citations) > MAX_CITATIONS:
        raise ToolError(f"at most {MAX_CITATIONS} citations per call, got {len(citations)}")
    cits: list[Citation] = []
    for i, c in enumerate(citations, 1):
        if not isinstance(c, dict) or not str(c.get("url") or "").startswith("http") or not str(c.get("claim") or "").strip():
            raise ToolError(f"citation {i}: url (http(s)) and claim are required")
        cits.append(Citation(ref=str(c.get("ref") or f"C{i}"), url=str(c["url"]).strip(), claim_text=str(c["claim"]).strip(),
                             printed_title=(str(c["title"]).strip() if c.get("title") else None),
                             quote=(str(c["quote"]).strip() if c.get("quote") else None)))
    if policy not in ("interactive_advisory", "customer_report_strict", "open_web_research"):
        raise ToolError("policy must be interactive_advisory, customer_report_strict or open_web_research")
    host = _host()
    pol = await resolve_policy(policy, host.store())
    if methods is not None or patterns is not None:
        import dataclasses
        wanted = [str(m) for m in (methods or pol.methods or [])]
        known = {**me.FINDERS, **me.VALIDATORS, **me.ENRICHERS}
        unknown = [m for m in wanted if m not in known]
        if unknown:
            raise ToolError(f"unknown methods: {', '.join(unknown)}; known: {', '.join(sorted(known))}")
        pol = dataclasses.replace(pol, name=f"{pol.name}+custom", methods=wanted,
                                  patterns={**(pol.patterns or {}), **{str(k): str(v) for k, v in (patterns or {}).items()}})
    doc = Document(caller="mcp", document_ref=document_ref or "mcp", site=host.site, citations=cits, policy=pol,
                   budget=Budget(deadline_s=TIMEOUT_SECONDS), trigger_kind="mcp",
                   triggered_by=str(getattr(ctx, "key_label", None) or getattr(ctx, "user", None) or "mcp"))
    try:
        res = await asyncio.wait_for(check_document(doc, host=host), timeout=TIMEOUT_SECONDS + 5)
    except asyncio.TimeoutError:
        raise ToolError("the check did not finish in time; pass fewer citations")
    out = res.to_dict()
    return {
        "run_id": out["run_id"], "verdict": out["verdict"], "policy": policy, "counts": out["counts"],
        "sentences": [{"claim": s["claim_text"], "verdict": s["verdict"], "why": s["why"], "citations": s["citation_verdicts"]}
                      for s in out["sentences"]],
        "citations": [{"ref": c["ref"], "url": c["url"], "verdict": c["verdict"], "why": c["why"],
                       "findings": [{"check": f["check"], "outcome": f["outcome"], "why": f["why"],
                                     "evidence": {k: v for k, v in (f.get("evidence") or {}).items()
                                                  if k in ("quote", "start", "end", "match", "found", "missing", "outside_body",
                                                           "printed", "page_title", "stored_title", "status", "final_url",
                                                           "probabilities", "chunk_text", "method", "kind", "finder", "validators")}}
                                    for f in c["findings"] if not (f["check"] == "paraphrase" and f["outcome"] == "not_requested")]}
                      for c in out["citations"]],
        "methods": out["versions"],
        "source_quality": {"reputation": out["counts"].get("reputation"), "origin": out["counts"].get("origin"),
                           "links": out["counts"].get("liveness"),
                           "note": "about the cited outlets and pages, not about the sentences; never part of a citation verdict"},
        "pages": [_slim_page(p) for p in out["pages"]],
        "skipped": out["skipped"],
        "verdict_key": {
            "verified": "the quoted passage is in the article body as written",
            "partial": "no quote given; every figure, name and date is in the body",
            "link": "pages[].liveness says whether the link still opens; the quote is judged against our stored copy either way",
            "unsupported": "a figure, date, name or the quote is not in the page, or the title belongs to another article",
            "unreachable": "no usable page text from any route",
            "unchecked": "a check could not run; never a pass",
        },
    }


async def check_page(ctx=None, url: str | None = None, fresh: bool = False) -> dict[str, Any]:
    from app.sourcecheck.pages import check_page as _check_page
    from app.sourcecheck.types import Budget
    if not isinstance(url, str) or not url.strip().startswith("http"):
        raise ToolError("url is required (http(s))")
    host = _host()
    try:
        rec = await asyncio.wait_for(_check_page(url.strip(), host=host, budget=Budget(fetches=4, fresh=bool(fresh)),
                                                 fresh=bool(fresh)), timeout=55.0)
    except asyncio.TimeoutError:
        raise ToolError("the page did not answer in time")
    return _slim_page(rec.to_dict())


HANDLERS: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    "check_sources": check_sources,
    "check_page": check_page,
}
