"""The document runner: every citation of one document, under one budget,
to one verdict the caller's policy defines.

It dedupes URLs, runs the page layer concurrently, then the citation layer,
writes everything to the store, and applies the policy. It never holds or
approves anything itself; the caller's gate does, and records what it did
with :func:`record_event`.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from app.sourcecheck import checks as ck
from app.sourcecheck.citations import check_citation
from app.sourcecheck.pages import check_page
from app.sourcecheck.redact import redact
from app.sourcecheck.types import (DEFAULT_POLICIES, Budget, CitationResult, Document, DocumentResult, PageRecord,
                                   Policy, SentenceResult)
from app.sourcecheck.urls import canonical


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


async def resolve_policy(policy: Any, store) -> Policy:
    if isinstance(policy, Policy):
        return policy
    name = str(policy or "customer_report_strict")
    stored = None
    try:
        stored = await store.policy(name)
    except Exception:  # noqa: BLE001
        stored = None
    if stored:
        d = dict(stored)
        d["name"] = name
        return Policy(**{k: v for k, v in d.items() if k in Policy.__dataclass_fields__})
    if name in DEFAULT_POLICIES:
        return DEFAULT_POLICIES[name]
    raise ValueError(f"unknown policy {name!r}")


def sentence_rollup(doc: Document, results: List[CitationResult]) -> List[SentenceResult]:
    """One verdict per claim across all the pages cited for it, from the code
    checks alone. A sentence citing two pages is supported when each of its
    figures, names and dates is in at least one of them; one that no cited page
    carries fails the sentence."""
    by_claim: Dict[str, List[CitationResult]] = {}
    texts: Dict[str, str] = {}
    for c in doc.citations:
        texts.setdefault(c.claim_hash, c.claim_text)
    for r in results:
        by_claim.setdefault(r.claim_hash or "", []).append(r)
    out: List[SentenceResult] = []
    for ch, rs in by_claim.items():
        verdicts = {r.ref: r.verdict for r in rs}
        vs = set(verdicts.values())
        base = dict(claim_hash=ch, claim_text=texts.get(ch, ""), refs=[r.ref for r in rs], citation_verdicts=verdicts)
        if "verified" in vs:
            out.append(SentenceResult(verdict="verified", why="A cited page carries the quote.", **base))
            continue
        wanted: Dict[str, str] = {}
        covered: set = set()
        usable_seen = False
        for r in rs:
            for f in r.findings:
                if f.check == "datapoints" and f.outcome != "unchecked":
                    usable_seen = True
                    for k in ("found", "missing", "outside_body"):
                        for d in f.evidence.get(k) or []:
                            wanted[d["text"]] = d["kind"]
                    for d in f.evidence.get("found") or []:
                        covered.add(d["text"])
        missing = [t for t in wanted if t not in covered]
        hard_missing = [t for t in missing if wanted[t] in ck.Datapoints.HARD_KINDS]
        if usable_seen and hard_missing:
            out.append(SentenceResult(verdict="unsupported",
                                      why=f"No cited page carries: {', '.join(repr(t) for t in hard_missing[:4])}.", **base))
        elif usable_seen and wanted and not missing:
            out.append(SentenceResult(verdict="partial", why="Every figure, name and date is in the cited pages; no quote verifies the wording.", **base))
        elif usable_seen and missing:
            out.append(SentenceResult(verdict="partial", why=f"Figures and dates are in the cited pages; not found: {', '.join(repr(t) for t in missing[:4])}.", **base))
        elif "unsupported" in vs:
            out.append(SentenceResult(verdict="unsupported", why="No cited page supports the sentence.", **base))
        elif "partial" in vs:
            out.append(SentenceResult(verdict="partial", why="Partly supported across the cited pages.", **base))
        elif vs <= {"unchecked", "unreachable"}:
            out.append(SentenceResult(verdict="unreachable" if vs == {"unreachable"} else "unchecked",
                                      why="No cited page could be checked.", **base))
        else:
            out.append(SentenceResult(verdict="unchecked", why="The checks did not settle the sentence.", **base))
    return out


def document_verdict(results: List[Any], policy: Policy) -> (str, Dict[str, Any]):  # type: ignore[syntax]
    """From sentence results (or citation results, for a single-citation caller)."""
    counts: Dict[str, int] = {}
    for r in results:
        counts[r.verdict] = counts.get(r.verdict, 0) + 1
    held = [r for r in results if r.verdict in policy.hold_on]
    unchecked = [r for r in results if r.verdict == "unchecked"]
    verified = counts.get("verified", 0)
    total = len(results)
    reasons = []
    if held:
        reasons.append(f"{len(held)} citation(s) {', '.join(sorted({r.verdict for r in held}))}")
    if unchecked and policy.unchecked_holds:
        reasons.append(f"{len(unchecked)} citation(s) unchecked")
    if policy.min_verified_share is not None and total and verified / total < policy.min_verified_share:
        reasons.append(f"verified share {verified}/{total} below {policy.min_verified_share:.0%}")
    if reasons:
        return "hold", {"verdicts": counts, "reasons": reasons}
    if unchecked and not policy.unchecked_holds:
        return "pass_with_unchecked", {"verdicts": counts, "reasons": [f"{len(unchecked)} citation(s) unchecked, allowed by policy"]}
    return "pass", {"verdicts": counts, "reasons": []}


def config_hash(doc: Document, policy: Policy) -> str:
    from app.sourcecheck import extract as ex
    parts = {"policy": policy.to_dict(), "budget": doc.budget.to_dict(), "checks": ck.all_versions(),
             "markers": [len(ex.CONSENT_MARKERS), len(ex.PLACEHOLDER_MARKERS), len(ex.PAYWALL_RES), len(ex.BOT_WALL_RES)]}
    return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()


async def check_document(doc: Document, *, host) -> DocumentResult:
    from app.sourcecheck import SCHEMA_VERSION, VERSION
    store = host.store()
    policy = await resolve_policy(doc.policy, store)
    budget = doc.budget or Budget()
    started = _now()
    deadline = time.monotonic() + budget.deadline_s
    run_id = await store.start_run({
        "site": doc.site, "caller": doc.caller, "document_ref": doc.document_ref, "document_hash": doc.document_hash,
        "triggered_by": doc.triggered_by, "trigger_kind": doc.trigger_kind, "started_at": started,
        "policy": policy.to_dict(), "budget": budget.to_dict(), "schema_version": SCHEMA_VERSION,
        "versions": dict(ck.all_versions(policy.methods), pipeline=VERSION), "config_hash": config_hash(doc, policy),
    })
    used = {"fetches": 0}
    skipped: List[Dict[str, Any]] = []

    def take_fetch() -> bool:
        if time.monotonic() > deadline or used["fetches"] >= budget.fetches:
            return False
        used["fetches"] += 1
        return True

    # page layer, one per distinct canonical URL, concurrent
    by_canon: Dict[str, List[int]] = {}
    for i, c in enumerate(doc.citations):
        by_canon.setdefault(canonical(c.url), []).append(i)
    sem = asyncio.Semaphore(max(1, budget.concurrency))
    pages: Dict[str, PageRecord] = {}

    async def one_page(canon: str, idxs: List[int]):
        first = doc.citations[idxs[0]]
        async with sem:
            if time.monotonic() > deadline:
                skipped.append({"url": first.url, "reason": "deadline passed before the page was checked"})
                return
            try:
                pages[canon] = await check_page(first.url, host=host, budget=budget, run_id=run_id,
                                                take_fetch=take_fetch, printed_title=first.printed_title,
                                                methods=policy.methods)
            except Exception as e:  # noqa: BLE001
                reason = f"page check failed: {type(e).__name__}: {redact(str(e))[:200]}"
                skipped.append({"url": first.url, "reason": reason})
                try:   # on the audit trail too, not only in the reply
                    await record_event(host, run_id=run_id, kind="page_check_failed", actor="runner",
                                       note=reason, payload={"url": first.url})
                except Exception:  # noqa: BLE001
                    pass

    await asyncio.gather(*(one_page(c, idxs) for c, idxs in by_canon.items()))

    # citation layer; the reuse key carries the enabled methods and their versions
    vh = ck.versions_hash(methods=policy.methods)
    results: List[CitationResult] = []
    for c in doc.citations:
        rec = pages.get(canonical(c.url))
        if rec is None:
            results.append(CitationResult(ref=c.ref, url=c.url, canonical_url=canonical(c.url), article_id=None,
                                          capture_id=None, verdict="unchecked", findings=[], claim_hash=c.claim_hash,
                                          why="The page was not checked (deadline or failure)."))
            continue
        reuse = None
        if not budget.fresh and rec.capture_id is not None:
            reuse = await store.find_check(c.claim_hash, rec.capture_id, vh)
        if reuse:
            from app.sourcecheck.types import Finding
            results.append(CitationResult(ref=c.ref, url=c.url, canonical_url=rec.canonical_url, article_id=rec.article_id,
                                          capture_id=rec.capture_id, verdict=reuse["verdict"],
                                          findings=[Finding(**f) for f in (reuse.get("findings") or [])],
                                          claim_hash=c.claim_hash, why="Reused from an earlier run with the same claim, page text and check versions."))
            continue
        if time.monotonic() > deadline:
            results.append(CitationResult(ref=c.ref, url=c.url, canonical_url=rec.canonical_url, article_id=rec.article_id,
                                          capture_id=rec.capture_id, verdict="unchecked", findings=[], claim_hash=c.claim_hash,
                                          why="The deadline passed before this citation was checked."))
            skipped.append({"ref": c.ref, "reason": "deadline"})
            continue
        results.append(await check_citation(c, rec, host=host, allow_open_web=policy.allow_open_web,
                                            methods=policy.methods, patterns=policy.patterns))

    for r in results:
        cit = next(c for c in doc.citations if c.ref == r.ref)
        para = next((f for f in r.findings if f.check == "paraphrase" and f.outcome not in ("not_requested",)), None)
        if para is not None:
            await store.add_call({"run_id": run_id, "claim_hash": r.claim_hash, "tier": "jev",
                                  "model_alias": para.evidence.get("model") or para.evidence.get("method"),
                                  "prompt_version": para.evidence.get("method"), "latency_ms": para.evidence.get("latency_ms"),
                                  "response": dict({k: v for k, v in para.evidence.items() if k in ("probabilities", "chunk", "chunk_p", "error")},
                                                   outcome=para.outcome),
                                  "response_hash": para.evidence.get("response_hash"), "quote_in_body": None})
        await store.add_check({"run_id": run_id, "ref": r.ref, "url": r.url, "canonical_url": r.canonical_url,
                               "article_id": r.article_id, "claim_hash": r.claim_hash, "claim_text": cit.claim_text,
                               "printed_title": cit.printed_title, "quote": cit.quote, "capture_id": r.capture_id,
                               "verdict": r.verdict, "findings": [f.to_dict() for f in r.findings], "versions_hash": vh})

    sentences = sentence_rollup(doc, results)
    verdict, counts = document_verdict(sentences, policy)
    counts = {"sentences": counts.pop("verdicts"), "reasons": counts["reasons"]}
    # the source itself: outlet record and AI tells, held on by policy, never part of a citation verdict
    rep: Dict[str, int] = {}
    org: Dict[str, int] = {}
    links: Dict[str, int] = {}
    for pg in pages.values():
        rep[pg.reputation] = rep.get(pg.reputation, 0) + 1
        org[pg.origin] = org.get(pg.origin, 0) + 1
        links[pg.liveness] = links.get(pg.liveness, 0) + 1
    counts["reputation"], counts["origin"], counts["liveness"] = rep, org, links
    bad_rep = [pg.url for pg in pages.values() if pg.reputation in (policy.hold_on_reputation or [])]
    bad_org = [pg.url for pg in pages.values() if pg.origin in (policy.hold_on_origin or [])]
    # the link itself: judged apart from the quote, which is checked against the stored copy
    bad_link = [pg.url for pg in pages.values() if pg.liveness in (policy.hold_on_liveness or [])]
    if bad_link:
        verdict = "hold"
        counts["reasons"].append(f"{len(bad_link)} cited link(s) no longer exist ("
                                 + ", ".join(sorted({p.liveness for p in pages.values() if p.url in bad_link})) + ")")
    if bad_rep or bad_org:
        verdict = "hold"
        if bad_rep:
            counts["reasons"].append(f"{len(bad_rep)} cited page(s) from an outlet the policy does not accept")
        if bad_org:
            counts["reasons"].append(f"{len(bad_org)} cited page(s) read as AI-written")
    counts["verdicts"] = _verdict_counts(results)
    counts["outcomes"] = _outcome_counts(results)
    finished = _now()
    await store.finish_run(run_id, {"finished_at": finished, "counts": counts, "verdict": verdict, "skipped": skipped})
    return DocumentResult(run_id=run_id, schema_version=SCHEMA_VERSION, verdict=verdict, counts=counts,
                          pages=list(pages.values()), citations=results, sentences=sentences, skipped=skipped,
                          versions=dict(ck.all_versions(policy.methods), pipeline=VERSION), policy=policy.to_dict(),
                          budget_used=dict(used, seconds=round((finished - started).total_seconds(), 2)),
                          started_at=_iso(started), finished_at=_iso(finished))


def _verdict_counts(results: List[CitationResult]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for r in results:
        out[r.verdict] = out.get(r.verdict, 0) + 1
    return out


def _outcome_counts(results: List[CitationResult]) -> Dict[str, Dict[str, int]]:
    out: Dict[str, Dict[str, int]] = {}
    for r in results:
        for f in r.findings:
            out.setdefault(f.check, {})
            out[f.check][f.outcome] = out[f.check].get(f.outcome, 0) + 1
    return out


async def record_event(host, *, run_id: int, kind: str, actor: str, actor_kind: str = "service",
                       check_id: Optional[int] = None, note: Optional[str] = None, payload: Optional[Dict[str, Any]] = None) -> int:
    """What the caller did with the verdict: held, approved, stripped, overridden, superseded."""
    return await host.store().add_event({"run_id": run_id, "check_id": check_id, "kind": kind, "actor": actor,
                                         "actor_kind": actor_kind, "at": _now(), "note": note, "payload": payload or {}})
