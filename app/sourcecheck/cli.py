"""The command line: one layer at a time, the whole document, the docs,
an export and a replay.

    python -m app.sourcecheck check-page <url> [--fresh]
    python -m app.sourcecheck check-citation <url> --claim "..." [--quote "..."] [--title "..."]
    python -m app.sourcecheck check-document <citations.json> [--policy NAME] [--caller NAME]
    python -m app.sourcecheck docs            # writes docs/SOURCE_CHECKS.md
    python -m app.sourcecheck export --run ID  # one JSON bundle: run, checks, captures, calls, events
    python -m app.sourcecheck replay --run ID  # re-run the code checks over the stored captures

``--host app`` (the default) uses the host class this tree ships in
``app/sourcecheck_host.py``; ``--host fake`` is a dry run with no network and
no database. Every run from the
CLI is recorded with ``trigger_kind = "cli"``.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from typing import Any, Dict, List


def _quiet_stdout_logging() -> None:
    """Application modules attach log handlers to stdout at import; the CLI's
    stdout is JSON, so move every such handler to stderr."""
    import logging
    for lg in [logging.getLogger()] + [logging.getLogger(n) for n in list(logging.root.manager.loggerDict)]:
        for h in list(getattr(lg, "handlers", [])):
            if getattr(h, "stream", None) is sys.stdout:
                h.setStream(sys.stderr)


def _host(name: str):
    if name == "fake":
        from app.sourcecheck.host import FakeHost
        return FakeHost()
    if name in ("app", "monolith", "saas"):
        # Each application ships one host class in app/sourcecheck_host.py
        # (MonolithHost or SaasHost); the package itself names neither.
        import inspect
        from app import sourcecheck_host
        for _, cls in inspect.getmembers(sourcecheck_host, inspect.isclass):
            if cls.__module__ == sourcecheck_host.__name__ and cls.__name__.endswith("Host"):
                h = cls()
                _quiet_stdout_logging()
                return h
        raise SystemExit("app/sourcecheck_host.py defines no *Host class")
    raise SystemExit(f"unknown host {name!r}")


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, ensure_ascii=False, default=str))


async def _check_page(args) -> None:
    from app.sourcecheck.pages import check_page
    from app.sourcecheck.types import Budget
    host = _host(args.host)
    rec = await check_page(args.url, host=host, budget=Budget(fresh=args.fresh), fresh=args.fresh)
    out = rec.to_dict()
    if out.get("capture"):
        for k in ("body_text", "full_text"):
            v = out["capture"].get(k)
            if v and not args.full_text:
                out["capture"][k] = v[:400] + f"... [{len(v)} chars]"
    for a in out.get("attempts", []):
        for k in ("body_text", "full_text"):
            if a.get(k) and not args.full_text:
                a[k] = f"[{len(a[k])} chars]"
    _print(out)


async def _check_citation(args) -> None:
    from app.sourcecheck.citations import check_citation
    from app.sourcecheck.pages import check_page
    from app.sourcecheck.types import Budget, Citation
    host = _host(args.host)
    rec = await check_page(args.url, host=host, budget=Budget(fresh=args.fresh), fresh=args.fresh,
                           printed_title=args.title)
    cit = Citation(ref="cli", url=args.url, claim_text=args.claim, printed_title=args.title, quote=args.quote)
    res = await check_citation(cit, rec, allow_open_web=True)
    out = res.to_dict()
    out["page"] = {k: v for k, v in rec.to_dict().items() if k in ("liveness", "quality", "identity", "page_title", "capture_id", "final_url")}
    _print(out)


async def _check_document(args) -> None:
    from app.sourcecheck.runner import check_document
    from app.sourcecheck.types import Budget, Citation, Document
    host = _host(args.host)
    with open(args.path, encoding="utf-8") as fh:
        data = json.load(fh)
    cits = [Citation(**{k: v for k, v in c.items() if k in Citation.__dataclass_fields__}) for c in data["citations"]]
    doc = Document(caller=args.caller, document_ref=data.get("document_ref") or os.path.basename(args.path),
                   site=getattr(host, "site", "cli"), citations=cits, policy=args.policy,
                   budget=Budget(fresh=args.fresh), trigger_kind="cli", triggered_by=os.getenv("USER", "cli"),
                   text=data.get("text"))
    res = await check_document(doc, host=host)
    out = res.to_dict()
    for p in out.get("pages", []):
        p.pop("attempts", None)
        if p.get("capture"):
            p["capture"] = {k: v for k, v in p["capture"].items() if k not in ("body_text", "full_text", "regions")}
    _print(out)


async def _export(args) -> None:
    host = _host(args.host)
    bundle = await host.store().run_bundle(args.run)
    _print(bundle)


async def _replay(args) -> None:
    """Re-run the code checks (title, passage, datapoints) over the stored
    captures of a run and report every citation whose verdict changed."""
    from app.sourcecheck.checks import Datapoints, Passage, Title
    from app.sourcecheck.citations import verdict_for
    from app.sourcecheck.store import _capture_from_row
    from app.sourcecheck.types import Citation, PageRecord
    host = _host(args.host)
    bundle = await host.store().run_bundle(args.run)
    caps = {}
    for c in bundle["captures"]:
        cap = c if not isinstance(c, dict) else _capture_from_row(c) if "fetched_at" in c else None
        if cap is not None:
            caps[cap.id] = cap
    changed, same = [], 0
    articles: Dict[str, Any] = {}
    for row in bundle["checks"]:
        cap = caps.get(row.get("capture_id"))
        canon = row.get("canonical_url") or row["url"]
        if canon not in articles:
            # The article's own title and publication date are not on the check row; they are
            # stable properties of the article, so the replay reads them from the host again.
            articles[canon] = await host.lookup_article(canon, [row["url"], canon])
        art = articles[canon]
        rec = PageRecord(url=row["url"], canonical_url=canon, capture=cap,
                         capture_id=row.get("capture_id"), page_title=cap.page_title if cap else None,
                         stored_title=getattr(art, "title", None), published=getattr(art, "published", None),
                         liveness="stored_only", quality=cap.quality if cap else "missing",
                         identity="known" if row.get("article_id") else "unknown")
        cit = Citation(ref=row["ref"], url=row["url"], claim_text=row.get("claim_text") or "",
                       printed_title=row.get("printed_title"), quote=row.get("quote"))
        findings = [Title().run(cit, rec), Passage().run(cit, rec), Datapoints().run(cit, rec)]
        verdict, why = verdict_for(findings, rec, allow_open_web=True)
        if verdict != row["verdict"]:
            changed.append({"ref": row["ref"], "was": row["verdict"], "now": verdict, "why": why})
        else:
            same += 1
    _print({"run": args.run, "unchanged": same, "changed": changed})


def _docs(args) -> None:
    from app.sourcecheck.docs_gen import render
    path = args.out
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(render())
    print(f"wrote {path}")


def main(argv: List[str] = None) -> None:
    import logging
    # Results go to stdout as JSON; everything the libraries log goes to stderr.
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING, force=True)
    p = argparse.ArgumentParser(prog="python -m app.sourcecheck", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default=os.getenv("SOURCECHECK_HOST", "app"), help="app (this tree's host) | fake")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("check-page"); a.add_argument("url"); a.add_argument("--fresh", action="store_true")
    a.add_argument("--full-text", action="store_true")
    b = sub.add_parser("check-citation"); b.add_argument("url"); b.add_argument("--claim", required=True)
    b.add_argument("--quote"); b.add_argument("--title"); b.add_argument("--fresh", action="store_true")
    c = sub.add_parser("check-document"); c.add_argument("path"); c.add_argument("--policy", default="customer_report_strict")
    c.add_argument("--caller", default="cli"); c.add_argument("--fresh", action="store_true")
    d = sub.add_parser("docs"); d.add_argument("--out", default="docs/SOURCE_CHECKS.md")
    e = sub.add_parser("export"); e.add_argument("--run", type=int, required=True)
    f = sub.add_parser("replay"); f.add_argument("--run", type=int, required=True)
    args = p.parse_args(argv)
    if args.cmd == "docs":
        return _docs(args)
    fn = {"check-page": _check_page, "check-citation": _check_citation, "check-document": _check_document,
          "export": _export, "replay": _replay}[args.cmd]
    asyncio.run(fn(args))


if __name__ == "__main__":  # pragma: no cover
    main(sys.argv[1:])
