"""Shadow run of the source check over stored market briefings.

Reads ``bw_market_briefings`` rows that carry a ``facts.citation_index``,
turns every sentence with ``[A3]``-style markers into citations, runs
``check_document`` with ``trigger_kind="shadow"`` and prints a per-briefing
summary. It writes only to the source-check tables; the briefing, its lint
and its status are not touched (spec, section 6, phase 2).

    .venv/bin/python scripts/sourcecheck_shadow_market.py --ids 30 [--max-citations 40] [--policy customer_report_strict]
    .venv/bin/python scripts/sourcecheck_shadow_market.py --since 2026-10-01 --limit 5

The adapter here is the model for the market-briefing adapter the product
will carry later (spec, section 4.8): about fifty lines, in the product,
mapping its own convention to :class:`Citation`.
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

MARK_RE = re.compile(r"\[([A-Z]{1,2}\d{1,4}(?:\s*,\s*[A-Z]{1,2}\d{1,4})*)\]")
SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(\"'])")
# The writer puts its markers after the full stop: "... by 16 October 2026. [A47] [A7] Simbian ...".
# Moved before the stop, the markers stay with the sentence they support. The first shadow run
# (briefing 30, 24 Oct 2026) checked every sentence against the next sentence's sources without this.
_TRAILING_MARKS = re.compile(r"([.!?])((?:\s*\[[A-Z]{1,2}\d{1,4}(?:\s*,\s*[A-Z]{1,2}\d{1,4})*\])+)")


def sentences_with_markers(text: str) -> List[str]:
    text = _TRAILING_MARKS.sub(lambda m: " " + m.group(2).strip() + m.group(1), " ".join((text or "").split()))
    return [s for s in SENT_RE.split(text) if s.strip()]


def citations_from_briefing(row: Dict[str, Any], max_citations: int) -> List[Any]:
    """One Citation per (sentence, marker) pair, in document order."""
    from app.sourcecheck.types import Citation
    index = (row.get("facts") or {}).get("citation_index") or {}
    out: List[Any] = []
    seen = set()
    body = re.sub(r"^#.*$", "", row.get("report_content") or "", flags=re.M)
    for para in re.split(r"\n\s*\n", body):
        for sent in sentences_with_markers(para):
            marks = MARK_RE.findall(sent)
            if not marks:
                continue
            claim = MARK_RE.sub("", sent).strip()
            if len(claim) < 25:
                continue
            for group in marks:
                for cid in [m.strip() for m in group.split(",")]:
                    ref = index.get(cid)
                    if not ref or not ref.get("uri"):
                        continue
                    key = (cid, claim)
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append(Citation(ref=f"{cid}#{len(out) + 1}", url=ref["uri"], claim_text=claim,
                                        printed_title=ref.get("title"), article_id=ref.get("uri")))
                    if len(out) >= max_citations:
                        return out
    return out


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ids", type=int, nargs="*")
    p.add_argument("--since")
    p.add_argument("--limit", type=int, default=3)
    p.add_argument("--max-citations", type=int, default=40)
    p.add_argument("--policy", default="customer_report_strict")
    p.add_argument("--fetches", type=int, default=40)
    p.add_argument("--model-calls", type=int, default=20)
    p.add_argument("--deadline", type=float, default=600)
    p.add_argument("--json", help="write the full results here")
    args = p.parse_args()

    import sqlalchemy as sa
    from app.sourcecheck.runner import check_document
    from app.sourcecheck.types import Budget, Document
    from app.sourcecheck_host import MonolithHost

    host = MonolithHost()
    async with host._sessions() as s:
        if args.ids:
            rows = (await s.execute(sa.text("SELECT id, title, facts, report_content, status, created_at FROM bw_market_briefings "
                                            "WHERE id = ANY(:ids) ORDER BY id"), {"ids": args.ids})).mappings().all()
        else:
            rows = (await s.execute(sa.text("SELECT id, title, facts, report_content, status, created_at FROM bw_market_briefings "
                                            "WHERE facts ? 'citation_index' AND created_at >= :since ORDER BY id DESC LIMIT :n"),
                                    {"since": _dt(args.since or "2026-10-01"), "n": args.limit})).mappings().all()
    results = []
    for row in rows:
        row = dict(row)
        if isinstance(row.get("facts"), str):
            row["facts"] = json.loads(row["facts"])
        cits = citations_from_briefing(row, args.max_citations)
        if not cits:
            print(f"briefing {row['id']}: no citations found")
            continue
        doc = Document(caller="market_briefing", document_ref=f"bw_market_briefings:{row['id']}", site=host.site,
                       citations=cits, policy=args.policy,
                       budget=Budget(fetches=max(args.fetches, 2 * len({c.url for c in cits}) + 5),
                                     model_calls=max(args.model_calls, len(cits)), deadline_s=args.deadline),
                       trigger_kind="shadow", triggered_by="scripts/sourcecheck_shadow_market.py",
                       text=row.get("report_content"))
        res = await check_document(doc, host=host)
        print(f"\nbriefing {row['id']} ({row['status']}, {row['created_at']:%Y-%m-%d}) run {res.run_id}: "
              f"{res.verdict} in {res.budget_used.get('seconds')}s; fetches {res.budget_used.get('fetches')}, "
              f"model calls {res.budget_used.get('model_calls')}")
        print("  sentences:", res.counts["sentences"], "| citations:", res.counts["verdicts"])
        for sres in res.sentences:
            if sres.verdict in ("unsupported", "contradicted"):
                print(f"   SENTENCE {sres.verdict}: {sres.claim_text[:120]}\n      {sres.why[:120]} {sres.citation_verdicts}")
        print("  liveness:", _tally(pg.liveness for pg in res.pages), "| quality:", _tally(pg.quality for pg in res.pages),
              "| identity:", _tally(pg.identity for pg in res.pages))
        print("  outcomes:", {k: v for k, v in res.counts["outcomes"].items() if k in ("passage", "datapoints", "support", "title")})
        for c in res.citations[: args.max_citations]:
            if c.verdict in ("unsupported", "contradicted"):
                print(f"   {c.verdict:12} {c.ref:8} {c.url[:60]}\n      {c.why[:140]}")
        if res.skipped:
            print("  skipped:", res.skipped[:5])
        results.append(res.to_dict())
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(results, fh, default=str, indent=1)
        print("wrote", args.json)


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
