"""Quick, labelled tests of the source check that need no new documents and
no reading: corrupted sentences and reviewer corrections.

    corruptions  Take every citation the store already holds as `verified`,
                 corrupt its sentence in code (a figure off by a third, a date
                 shifted a week, a name swapped, the outcome negated) and
                 check it again against the same page. A corrupted sentence
                 that still comes back `verified` is a false verified, the
                 one error the spec forbids. Recall per corruption kind,
                 and the escapes listed.

    corrections  (saas only) The newsletter corrections store holds the
                 wrong wording, the corrected wording and the article each
                 rests on, confirmed by a reviewer. The wrong text must not
                 verify; the corrected text should.

Every check is stored like any other run, with ``trigger_kind = "eval"``,
so the evidence for each verdict is in the audit tables.

    PYTHONPATH=. python scripts/sourcecheck_eval.py corruptions [--limit 200] [--json out.json]
    DATABASE_URL=<prod> SOURCECHECK_DSN=<staging> PYTHONPATH=. /usr/bin/python3 scripts/sourcecheck_eval.py corrections [--limit 150]
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import sys
from datetime import timedelta
from typing import Any, Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

NOT_VERIFIED = ("unsupported", "contradicted", "partial", "unchecked", "unreachable")


def _host():
    import inspect
    from app import sourcecheck_host
    for _, cls in inspect.getmembers(sourcecheck_host, inspect.isclass):
        if cls.__module__ == sourcecheck_host.__name__ and cls.__name__.endswith("Host"):
            return cls()
    raise SystemExit("no host class")


# ── corruptions ───────────────────────────────────────────────────────────

def corrupt(claim: str, found: List[Dict[str, Any]]) -> List[Tuple[str, str]]:
    """(kind, corrupted sentence) for each corruption that applies."""
    from app.sourcecheck import textmatch as tm
    out: List[Tuple[str, str]] = []
    figs = [f for f in tm.figures_in(claim) if not str(f[2]).startswith("range_")]
    if figs:
        raw, value, kind = figs[0]
        m = re.search(r"\d[\d,]*(?:\.\d+)?", raw)
        if m:
            num = float(m.group(0).replace(",", ""))
            new = num * 1.3 if num >= 10 else num + 3
            new_s = f"{int(round(new)):,}" if "," in m.group(0) or num >= 1000 else (
                str(int(round(new))) if float(num).is_integer() else f"{new:.1f}")
            out.append(("figure", claim.replace(raw, raw.replace(m.group(0), new_s), 1)))
    dates = tm.dates_in(claim)
    if dates:
        raw, parsed, has_day = dates[0]
        if parsed is not None and has_day:
            shifted = parsed + timedelta(days=9)
            new_raw = shifted.strftime("%-d %B %Y") if re.match(r"\d", raw) else shifted.strftime("%B %-d, %Y")
            out.append(("date", claim.replace(raw, new_raw, 1)))
    names = [f["text"] for f in found if f.get("kind") == "name" and not f.get("via")]
    if names:
        name = max(names, key=len)
        out.append(("name", claim.replace(name, "Veltrax Holdings", 1)))
    neg = _negate(claim)
    if neg:
        out.append(("negation", neg))
    return [(k, t) for k, t in out if t != claim]   # a corruption that changed nothing is not a test


# Antonym flips only. "up"/"down" are out: they live inside phrasal verbs ("set up",
# "blown up", "start-up") where a flip makes nonsense, not a false claim.
_FLIPS = [(r"\brose\b", "fell"), (r"\bfell\b", "rose"), (r"\bincreased\b", "decreased"), (r"\bdecreased\b", "increased"),
          (r"\bgained\b", "lost"), (r"\blost\b", "gained"), (r"\bconfirmed\b", "denied"), (r"\bdenied\b", "confirmed"),
          (r"\bapproved\b", "rejected"), (r"\brejected\b", "approved"), (r"\bopened\b", "closed"), (r"\bclosed\b", "opened"),
          (r"\bacquired\b", "sold"), (r"\bhired\b", "dismissed"), (r"\blaunched\b", "withdrew"), (r"\braised\b", "returned"),
          (r"\bwon\b", "lost"), (r"\bexpanded\b", "shrank"), (r"\bpatched\b", "left unpatched"), (r"\bsupports\b", "opposes")]
# Auxiliaries get a "not" when none is there already.
_AUX = re.compile(r"\b(is|are|was|were|has|have|will|can|could|would|did|does)\b(?!\s+(?:not|no|never|n't))")


def _negate(claim: str) -> Optional[str]:
    """One polarity flip outside quotation marks, or None when the sentence
    offers no clean place for one."""
    unquoted = re.sub(r'"[^"]*"|\u201c[^\u201d]*\u201d', lambda m: " " * len(m.group(0)), claim)
    for pat, rep in _FLIPS:
        m = re.search(pat, unquoted)
        if m:
            return claim[:m.start()] + rep + claim[m.end():]
    m = _AUX.search(unquoted)
    if m and " not " not in f" {unquoted} ":
        return claim[:m.end()] + " not" + claim[m.end():]
    return None


async def run_corruptions(args) -> None:
    import sqlalchemy as sa
    from app.sourcecheck.citations import check_citation
    from app.sourcecheck.pages import check_page
    from app.sourcecheck.types import Budget, Citation
    host = _host()
    store = host.store()
    sessions = host._store_sessions if hasattr(host, "_store_sessions") else host._sessions
    async with sessions() as s:
        rows = (await s.execute(sa.text(
            "SELECT DISTINCT ON (sc.claim_hash, sc.canonical_url) sc.id, sc.url, sc.canonical_url, sc.claim_text, sc.printed_title, "
            "sc.quote, sc.findings FROM source_checks sc JOIN source_check_runs r ON r.id = sc.run_id "
            "WHERE sc.verdict = 'verified' AND r.trigger_kind <> 'eval' "   # never corrupt a corrupted sentence
            "ORDER BY sc.claim_hash, sc.canonical_url, sc.id DESC LIMIT :n"),
            {"n": args.limit})).mappings().all()
    run_id = await store.start_run({"site": host.site, "caller": "eval_corruptions", "document_ref": "eval",
                                    "trigger_kind": "eval", "triggered_by": "scripts/sourcecheck_eval.py",
                                    "policy": {}, "budget": {}, "versions": {}, "schema_version": "1"})
    tally: Dict[str, Dict[str, int]] = {}
    escapes: List[Dict[str, Any]] = []
    checked = 0
    for r in rows:
        findings = r["findings"] if isinstance(r["findings"], list) else json.loads(r["findings"] or "[]")
        dp = next((f for f in findings if f.get("check") == "datapoints"), {})
        found = (dp.get("evidence") or {}).get("found") or []
        variants = corrupt(r["claim_text"], found)
        if not variants:
            continue
        rec = await check_page(r["url"], host=host, budget=Budget(fetches=2), run_id=run_id, take_fetch=lambda: True,
                               printed_title=r["printed_title"])
        if not rec.usable():
            continue
        for kind, text in variants:
            cit = Citation(ref=f"{r['id']}:{kind}", url=r["url"], claim_text=text, printed_title=r["printed_title"], quote=None)
            res = await check_citation(cit, rec, allow_open_web=True)
            await store.add_check({"run_id": run_id, "ref": cit.ref, "url": r["url"], "canonical_url": rec.canonical_url,
                                   "article_id": rec.article_id, "claim_hash": cit.claim_hash, "claim_text": text,
                                   "printed_title": r["printed_title"], "quote": None, "capture_id": rec.capture_id,
                                   "verdict": res.verdict, "findings": [f.to_dict() for f in res.findings], "versions_hash": "eval"})
            t = tally.setdefault(kind, {"caught": 0, "escaped": 0})
            if res.verdict == "verified":
                t["escaped"] += 1
                escapes.append({"kind": kind, "original": r["claim_text"][:160], "corrupted": text[:160], "url": r["url"],
                                "why": res.why, "outcomes": {f.check: f.outcome for f in res.findings}})
            else:
                t["caught"] += 1
            checked += 1
    await store.finish_run(run_id, {"counts": {"tally": tally, "checked": checked}, "verdict": "eval", "skipped": []})
    print(f"corruptions: {checked} corrupted sentences from {len(rows)} verified citations, run {run_id}")
    for kind, t in sorted(tally.items()):
        total = t["caught"] + t["escaped"]
        print(f"  {kind:9} caught {t['caught']:3}/{total:3}  ({100 * t['caught'] / max(1, total):.0f}%)")
    print(f"  false verified: {len(escapes)}")
    for e in escapes[:30]:
        print(f"   ESCAPE [{e['kind']}] {e['corrupted']}\n      was: {e['original']}\n      {e['why'][:110]} {e['outcomes']}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"tally": tally, "escapes": escapes, "checked": checked, "run_id": run_id}, fh, indent=1, default=str)


# ── corrections (saas) ────────────────────────────────────────────────────

async def run_corrections(args) -> None:
    import sqlalchemy as sa
    from app.sourcecheck.citations import check_citation
    from app.sourcecheck.pages import check_page
    from app.sourcecheck.types import Budget, Citation
    host = _host()
    store = host.store()
    async with host._sessions() as s:
        rows = (await s.execute(sa.text(
            "SELECT c.id, c.wrong_text, c.correct_text, c.why, a.url, a.title FROM newsletter_fact_corrections c "
            "JOIN articles a ON a.id = c.article_id WHERE c.retired_at IS NULL AND a.url IS NOT NULL "
            "AND length(c.wrong_text) >= 25 AND length(c.correct_text) >= 25 ORDER BY c.id DESC LIMIT :n"),
            {"n": args.limit})).mappings().all()
    run_id = await store.start_run({"site": host.site, "caller": "eval_corrections", "document_ref": "newsletter_fact_corrections",
                                    "trigger_kind": "eval", "triggered_by": "scripts/sourcecheck_eval.py",
                                    "policy": {}, "budget": {}, "versions": {}, "schema_version": "1"})
    tally = {"wrong": {}, "correct": {}}
    misses: List[Dict[str, Any]] = []
    pages_missing = 0
    for r in rows:
        rec = await check_page(r["url"], host=host, budget=Budget(fetches=3), run_id=run_id, take_fetch=lambda: True)
        if not rec.usable():
            pages_missing += 1
            continue
        for side, text in (("wrong", r["wrong_text"]), ("correct", r["correct_text"])):
            cit = Citation(ref=f"{r['id']}:{side}", url=r["url"], claim_text=text, quote=None)
            res = await check_citation(cit, rec, allow_open_web=True)
            await store.add_check({"run_id": run_id, "ref": cit.ref, "url": r["url"], "canonical_url": rec.canonical_url,
                                   "article_id": rec.article_id, "claim_hash": cit.claim_hash, "claim_text": text,
                                   "printed_title": None, "quote": None, "capture_id": rec.capture_id,
                                   "verdict": res.verdict, "findings": [f.to_dict() for f in res.findings], "versions_hash": "eval"})
            tally[side][res.verdict] = tally[side].get(res.verdict, 0) + 1
            if side == "wrong" and res.verdict == "verified":
                misses.append({"id": r["id"], "side": side, "text": text[:160], "correct": r["correct_text"][:160],
                               "reviewer_why": (r["why"] or "")[:120], "why": res.why, "url": r["url"]})
    await store.finish_run(run_id, {"counts": tally, "verdict": "eval", "skipped": []})
    print(f"corrections: {len(rows)} rows, {pages_missing} pages without usable text, run {run_id}")
    print("  wrong text   :", dict(sorted(tally["wrong"].items())))
    print("  correct text :", dict(sorted(tally["correct"].items())))
    print(f"  wrong text that still verified (false verified): {len(misses)}")
    for m in misses[:25]:
        print(f"   MISS #{m['id']} {m['text']}\n      reviewer: {m['reviewer_why']}\n      correct: {m['correct']}\n      {m['why'][:110]}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump({"tally": tally, "misses": misses, "rows": len(rows), "run_id": run_id}, fh, indent=1, default=str)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("mode", choices=["corruptions", "corrections"])
    p.add_argument("--limit", type=int, default=200)
    p.add_argument("--json")
    args = p.parse_args()
    asyncio.run(run_corruptions(args) if args.mode == "corruptions" else run_corrections(args))


if __name__ == "__main__":
    main()
