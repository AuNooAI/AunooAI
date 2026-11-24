"""Shadow run of the source check over Wiley extracted events.

A Wiley event (``extracted_events``) is a claim with an actor, an action, a
subject, a magnitude and a date, and since 19 October 2026 its
``retrieval.passages`` hold the quote the extractor read it from and the
URL. This is the one document type whose output already cites passages, so
it is the first real test of ``verified`` meaning "the quote is in the body".

The events live in a Wiley tenant's database (wiley_pilot, wileytest). This
runner reads them, and that tenant's stored page text, through
``SOURCECHECK_READ_DSN`` while writing its verdicts to this tenant's
source-check tables (``SOURCECHECK_DSN`` or the default database), so the
other tenant is only read.

    SOURCECHECK_READ_DSN=postgresql+asyncpg://user:pw@localhost:5432/wiley_pilot \\
      PYTHONPATH=. .venv/bin/python scripts/sourcecheck_shadow_wiley.py --limit 40 [--with-passages-only]

Writes only to the source-check tables, with ``trigger_kind = "shadow"``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any, Dict, List

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.sourcecheck import textmatch as tm  # noqa: E402


def event_sentence(row: Dict[str, Any]) -> str:
    """The event as one sentence: actor, action, subject, magnitude, date."""
    parts = [str(row.get("actor") or "").strip(), str(row.get("action") or "").strip(), str(row.get("subject") or "").strip()]
    s = " ".join(p for p in parts if p)
    mag = row.get("magnitude_value")
    unit = str(row.get("magnitude_unit") or "").strip().split(",")[0].strip()
    if mag is not None and not tm.figures_in(s):
        # only when the subject carries no figure of its own; "30000000.0 USD" beside
        # "$30 million" is a second, impossible money pattern, not a second datapoint
        num = f"{float(mag):g}" if isinstance(mag, (int, float)) else str(mag)
        s += f" ({num} {unit})".replace("  ", " ").rstrip()
    basis = str(row.get("date_basis") or "").lower()
    if row.get("event_date") and basis == "article":
        s += f", reported on {row['event_date']}"      # the article's own date: its publication date vouches for it
    elif row.get("event_date") and basis == "stated":
        s += f" on {row['event_date']}"                 # the article states the date: it must be in the body
    # an inferred date is the extractor's guess, not the article's claim: not asserted
    return s.strip() + "."


def citations_from_event(row: Dict[str, Any]) -> List[Any]:
    from app.sourcecheck.types import Citation
    retrieval = row.get("retrieval") or {}
    if isinstance(retrieval, str):
        retrieval = json.loads(retrieval)
    claim = event_sentence(row)
    out: List[Any] = []
    seen = set()
    for p in retrieval.get("passages") or []:
        uri, quote = p.get("uri"), p.get("quote")
        if not uri or not quote or (uri, quote) in seen:
            continue
        seen.add((uri, quote))
        out.append(Citation(ref=f"E{row['id']}#p{len(out) + 1}", url=uri, claim_text=claim, quote=quote, article_id=uri))
    for uri in row.get("source_urls") or []:
        if isinstance(uri, str) and uri and not any(c.url == uri for c in out):
            out.append(Citation(ref=f"E{row['id']}#s{len(out) + 1}", url=uri, claim_text=claim, article_id=uri))
    return out


async def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--limit", type=int, default=40, help="events, newest first")
    p.add_argument("--ids", type=int, nargs="*")
    p.add_argument("--with-passages-only", action="store_true")
    p.add_argument("--policy", default="customer_report_strict")
    p.add_argument("--deadline", type=float, default=900)
    p.add_argument("--json")
    args = p.parse_args()

    import sqlalchemy as sa
    from app.sourcecheck.runner import check_document
    from app.sourcecheck.types import Budget, Document
    from app.sourcecheck_host import MonolithHost

    host = MonolithHost()
    where = "WHERE event_state IS DISTINCT FROM 'merged'"
    if args.with_passages_only:
        where += " AND jsonb_array_length(coalesce(retrieval->'passages', '[]'::jsonb)) > 0"
    if args.ids:
        where += " AND id = ANY(:ids)"
    async with host._sessions() as s:
        rows = (await s.execute(sa.text(
            f"SELECT id, topic, actor, action, subject, magnitude_value, magnitude_unit, event_date::text AS event_date, date_basis, "
            f"source_urls, retrieval, assessment_id FROM extracted_events {where} ORDER BY id DESC LIMIT :n"),
            {"n": args.limit, "ids": args.ids or []})).mappings().all()
    cits = []
    for row in rows:
        cits.extend(citations_from_event(dict(row)))
    if not cits:
        print("no citations")
        return
    doc = Document(caller="wiley_events", document_ref=f"{host.read_site}:extracted_events:newest{args.limit}",
                   site=host.site, citations=cits, policy=args.policy,
                   budget=Budget(fetches=2 * len({c.url for c in cits}) + 5, deadline_s=args.deadline),
                   trigger_kind="shadow", triggered_by="scripts/sourcecheck_shadow_wiley.py")
    res = await check_document(doc, host=host)
    print(f"wiley events from {host.read_site}: {len(rows)} events, {len(cits)} citations, run {res.run_id}: {res.verdict} "
          f"in {res.budget_used.get('seconds')}s; fetches {res.budget_used.get('fetches')}")
    print("  sentences:", res.counts["sentences"], "| citations:", res.counts["verdicts"])
    print("  liveness:", _tally(pg.liveness for pg in res.pages), "| quality:", _tally(pg.quality for pg in res.pages),
          "| identity:", _tally(pg.identity for pg in res.pages))
    print("  outcomes:", {k: v for k, v in res.counts["outcomes"].items() if k in ("passage", "datapoints", "title")})
    for c in res.citations:
        if c.verdict in ("unsupported",) or (c.verdict != "verified" and "#p" in c.ref):
            print(f"   {c.verdict:12} {c.ref:12} {c.url[:60]}\n      {c.why[:130]}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(res.to_dict(), fh, default=str, indent=1)


def _tally(values) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for v in values:
        out[v] = out.get(v, 0) + 1
    return dict(sorted(out.items(), key=lambda kv: -kv[1]))


if __name__ == "__main__":
    asyncio.run(main())
