"""Shadow run of the source check over stored desk briefings.

A desk briefing (``desk_briefings``) keeps its articles as an ordered JSON
list of ``{uri}``; its themes cite them inline as "(Article 4, reported on
September 17)" or "(Article 2, Article 3)", and each theme lists
``supporting_items``. This adapter turns every theme sentence into
citations: the sentence's own markers when it has them, else the theme's
supporting items. The synthesis paragraph carries no markers and is left
out here (it would need the whole article set as its sources).

    .venv/bin/python scripts/sourcecheck_shadow_desk.py --ids 6 14 15
    .venv/bin/python scripts/sourcecheck_shadow_desk.py --since 2026-09-01 --limit 5

Writes only to the source-check tables, with ``trigger_kind = "shadow"``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

#: "(Article 4, reported on September 17)", "(Article 2, Article 3)", "(Articles 2 and 3)"
_PAREN_RE = re.compile(r"\(([^()]*\bArticles?\s+\d+[^()]*)\)")
_NUM_RE = re.compile(r"\bArticles?\s+(\d+(?:\s*(?:,|and|&)\s*\d+)*)")
_SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'])")


def article_numbers(text: str) -> List[int]:
    out: List[int] = []
    for m in _NUM_RE.finditer(text or ""):
        for n in re.findall(r"\d+", m.group(1)):
            out.append(int(n))
    return out


def sentences_with_refs(text: str) -> List[str]:
    """Split on sentence ends, but keep a trailing "(Article N ...)" with the
    sentence it closes."""
    text = " ".join((text or "").split())
    text = re.sub(r"([.!?])\s*(\([^()]*\bArticles?\s+\d+[^()]*\))", r" \2\1", text)
    return [s for s in _SENT_RE.split(text) if s.strip()]


def citations_from_desk(row: Dict[str, Any], max_citations: int) -> List[Any]:
    from app.sourcecheck.types import Citation
    arts = row.get("articles") or []
    uris = [a.get("uri") for a in arts if isinstance(a, dict)]
    out: List[Any] = []
    seen = set()
    for theme in row.get("themes") or []:
        if not isinstance(theme, dict):
            continue
        fallback = article_numbers(" ".join(theme.get("supporting_items") or []))
        for sent in sentences_with_refs(theme.get("description") or ""):
            nums = article_numbers(sent) or fallback
            claim = _PAREN_RE.sub("", sent)
            claim = re.sub(r"\((?:Incidents?|Articles?)\s+\d+[^()]*\)", "", claim)   # "(Incident 7)": not a page
            claim = re.sub(r"\s+([.,;])", r"\1", " ".join(claim.split())).strip()
            if len(claim) < 25:
                continue
            for n in nums:
                if not (1 <= n <= len(uris)) or not uris[n - 1]:
                    continue
                key = (n, claim)
                if key in seen:
                    continue
                seen.add(key)
                out.append(Citation(ref=f"Article {n}#{len(out) + 1}", url=uris[n - 1], claim_text=claim,
                                    article_id=uris[n - 1]))
                if len(out) >= max_citations:
                    return out
    return out


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ids", type=int, nargs="*")
    p.add_argument("--since", default="2026-01-01")
    p.add_argument("--limit", type=int, default=3)
    p.add_argument("--max-citations", type=int, default=40)
    p.add_argument("--policy", default="customer_report_strict")
    p.add_argument("--deadline", type=float, default=600)
    p.add_argument("--json")
    args = p.parse_args()

    import sqlalchemy as sa
    from app.sourcecheck.runner import check_document
    from app.sourcecheck.types import Budget, Document
    from app.sourcecheck_host import MonolithHost

    host = MonolithHost()
    async with host._sessions() as s:
        if args.ids:
            rows = (await s.execute(sa.text("SELECT id, name, articles, themes, synthesis, status, created_at FROM desk_briefings "
                                            "WHERE id = ANY(:ids) ORDER BY id"), {"ids": args.ids})).mappings().all()
        else:
            rows = (await s.execute(sa.text("SELECT id, name, articles, themes, synthesis, status, created_at FROM desk_briefings "
                                            "WHERE created_at >= :since ORDER BY id DESC LIMIT :n"),
                                    {"since": _dt(args.since or "2026-10-01"), "n": args.limit})).mappings().all()
    results = []
    for row in rows:
        row = dict(row)
        for k in ("articles", "themes"):
            if isinstance(row.get(k), str):
                row[k] = json.loads(row[k])
        cits = citations_from_desk(row, args.max_citations)
        if not cits:
            print(f"desk briefing {row['id']}: no citations found")
            continue
        doc = Document(caller="desk_briefing", document_ref=f"desk_briefings:{row['id']}", site=host.site, citations=cits,
                       policy=args.policy,
                       budget=Budget(fetches=2 * len({c.url for c in cits}) + 5, model_calls=len(cits), deadline_s=args.deadline),
                       trigger_kind="shadow", triggered_by="scripts/sourcecheck_shadow_desk.py",
                       text=json.dumps(row.get("themes"), default=str))
        res = await check_document(doc, host=host)
        print(f"\ndesk briefing {row['id']} ({row['status']}, {row['created_at']:%Y-%m-%d}) run {res.run_id}: {res.verdict} "
              f"in {res.budget_used.get('seconds')}s; fetches {res.budget_used.get('fetches')}, model calls {res.budget_used.get('model_calls')}")
        print("  sentences:", res.counts["sentences"], "| citations:", res.counts["verdicts"])
        print("  liveness:", _tally(pg.liveness for pg in res.pages), "| quality:", _tally(pg.quality for pg in res.pages))
        print("  outcomes:", {k: v for k, v in res.counts["outcomes"].items() if k in ("datapoints", "support")})
        for sres in res.sentences:
            if sres.verdict in ("unsupported", "contradicted", "partial"):
                print(f"   SENTENCE {sres.verdict}: {sres.claim_text[:130]}\n      {sres.why[:120]} {sres.citation_verdicts}")
        results.append(res.to_dict())
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(results, fh, default=str, indent=1)


def _dt(value: str):
    """asyncpg wants a datetime for a timestamp parameter, not a string."""
    from datetime import datetime, timezone
    d = datetime.fromisoformat(value)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def _tally(values) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


if __name__ == "__main__":
    asyncio.run(main())
