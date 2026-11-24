"""Shadow run of the source check over stored Auspex chat answers.

Auspex cites inline as markdown links: "... stayed hidden for 600+ days
([Huntbase post](https://bsky.app/...))". Today nothing checks those links
after generation (spec, section 3.1, gap 7). This adapter takes every
assistant message that carries a link, makes one citation per (sentence,
link), with the sentence's text (link markup removed) as the claim and the
link text as the printed title. Links back to this site's own pages are
not sources and are skipped.

    .venv/bin/python scripts/sourcecheck_shadow_auspex.py --ids 1482 1490 [--policy open_web_research]
    .venv/bin/python scripts/sourcecheck_shadow_auspex.py --since 2026-10-01 --limit 5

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

_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_STATS_RE = re.compile(r"<!--\s*ARTICLE_STATS:.*?:END_STATS\s*-->", re.S)
_SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'*(\[])")


def sentences(text: str) -> List[str]:
    text = _STATS_RE.sub("", text or "")
    text = re.sub(r"^#+.*$", "", text, flags=re.M)             # headings are not claims
    text = re.sub(r"\*\*|__", "", text)                          # bold marks
    out: List[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = " ".join(para.split())
        if not para:
            continue
        # Keep a trailing "([Title](url))" with the sentence it closes.
        para = re.sub(r"([.!?])\s*(\((?:\[[^\]]+\]\([^)]+\)[,;\s]*)+\))", r" \2\1", para)
        out.extend(s for s in _SENT_RE.split(para) if s.strip())
    return out


def citations_from_answer(content: str, *, own_hosts: List[str], max_citations: int) -> List[Any]:
    from app.sourcecheck.types import Citation
    from app.sourcecheck.urls import host_of
    out: List[Any] = []
    seen = set()
    for sent in sentences(content):
        links = _LINK_RE.findall(sent)
        if not links:
            continue
        claim = re.sub(r"\(\s*(?:\[[^\]\n]+\]\([^)\s]+\)[,;\s]*)+\)", "", sent)   # "(... [Title](url))" is the citation, not text
        claim = _LINK_RE.sub(lambda m: m.group(1), claim)                             # an inline link keeps its words
        claim = re.sub(r"\(\s*\)", "", claim)
        claim = re.sub(r"\s+([.,;])", r"\1", " ".join(claim.split())).strip()
        if len(claim) < 25:
            continue
        for title, url in links:
            if any(host_of(url).endswith(h) for h in own_hosts):
                continue
            key = (url, claim)
            if key in seen:
                continue
            seen.add(key)
            out.append(Citation(ref=f"L{len(out) + 1}", url=url, claim_text=claim, printed_title=title.strip()))
            if len(out) >= max_citations:
                return out
    return out


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ids", type=int, nargs="*")
    p.add_argument("--since", default="2026-01-01")
    p.add_argument("--limit", type=int, default=5)
    p.add_argument("--max-citations", type=int, default=30)
    p.add_argument("--policy", default="open_web_research")
    p.add_argument("--deadline", type=float, default=600)
    p.add_argument("--own-host", action="append", default=["aunoo.ai"])
    p.add_argument("--json")
    args = p.parse_args()

    import sqlalchemy as sa
    from app.sourcecheck.runner import check_document
    from app.sourcecheck.types import Budget, Document
    from app.sourcecheck_host import MonolithHost

    host = MonolithHost()
    async with host._sessions() as s:
        if args.ids:
            rows = (await s.execute(sa.text("SELECT id, chat_id, content, timestamp FROM auspex_messages WHERE id = ANY(:ids) ORDER BY id"),
                                    {"ids": args.ids})).mappings().all()
        else:
            rows = (await s.execute(sa.text("SELECT id, chat_id, content, timestamp FROM auspex_messages WHERE role='assistant' "
                                            "AND content ~ 'https?://' AND timestamp >= :since ORDER BY id DESC LIMIT :n"),
                                    {"since": _dt(args.since or "2026-10-01"), "n": args.limit})).mappings().all()
    results = []
    for row in rows:
        cits = citations_from_answer(row["content"], own_hosts=args.own_host, max_citations=args.max_citations)
        if not cits:
            print(f"message {row['id']}: no citations found")
            continue
        doc = Document(caller="auspex_chat", document_ref=f"auspex_messages:{row['id']}", site=host.site, citations=cits,
                       policy=args.policy,
                       budget=Budget(fetches=2 * len({c.url for c in cits}) + 5, model_calls=len(cits), deadline_s=args.deadline),
                       trigger_kind="shadow", triggered_by="scripts/sourcecheck_shadow_auspex.py", text=row["content"])
        res = await check_document(doc, host=host)
        print(f"\nmessage {row['id']} (chat {row['chat_id']}, {row['timestamp']:%Y-%m-%d}) run {res.run_id}: {res.verdict} "
              f"in {res.budget_used.get('seconds')}s; fetches {res.budget_used.get('fetches')}, model calls {res.budget_used.get('model_calls')}")
        print("  sentences:", res.counts["sentences"], "| citations:", res.counts["verdicts"])
        print("  liveness:", _tally(pg.liveness for pg in res.pages), "| quality:", _tally(pg.quality for pg in res.pages),
              "| identity:", _tally(pg.identity for pg in res.pages))
        print("  outcomes:", {k: v for k, v in res.counts["outcomes"].items() if k in ("title", "datapoints", "support")})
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
    return d.replace(tzinfo=None)


def _tally(values) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


if __name__ == "__main__":
    asyncio.run(main())
