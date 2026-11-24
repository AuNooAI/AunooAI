"""Source check on Auspex chat answers, after the answer is saved.

This is the first product hook of the source-check package on this site
(spec docs/SOURCE_CHECK_SPEC.md, phase 4), and it is report-only: it reads
the answer the assistant just gave, checks every link in it against the
page it points to, and stores the verdicts in the message's metadata under
``source_check``. The answer itself is not changed, held or annotated in
the stream; the desk can show the verdicts, and the audit tables hold the
full record (``trigger_kind = "auspex_chat"``).

The adapter is the one the shadow runner used: one citation per (sentence,
inline markdown link), the sentence with the link markup removed as the
claim, the link text as the printed title, links to this site skipped.
Nothing here calls a model; the check is text matching against the fetched
page and the same input gives the same verdicts every time.

The work runs as a background task so the chat stream is not delayed, and
page extraction runs in a worker thread so the event loop is never blocked
(docs: event loop stall diagnosis, 10 Oct 2026).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
_STATS_RE = re.compile(r"<!--\s*ARTICLE_STATS:.*?:END_STATS\s*-->", re.S)
_SENT_RE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'*(\[])")
MAX_CITATIONS = 60
DEADLINE_S = 120.0

_host_instance: Any = None


def enabled() -> bool:
    """On unless SOURCECHECK_CHAT=0."""
    return os.getenv("SOURCECHECK_CHAT", "1").strip() != "0"


def host():
    """One monolith host per process, shared with the MCP tools."""
    global _host_instance
    if _host_instance is None:
        from app.sourcecheck_host import MonolithHost
        _host_instance = MonolithHost()
    return _host_instance


def sentences(text: str) -> List[str]:
    text = _STATS_RE.sub("", text or "")
    text = re.sub(r"^#+.*$", "", text, flags=re.M)
    text = re.sub(r"\*\*|__", "", text)
    out: List[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = " ".join(para.split())
        if not para:
            continue
        para = re.sub(r"([.!?])\s*(\((?:\[[^\]]+\]\([^)]+\)[,;\s]*)+\))", r" \2\1", para)
        out.extend(s for s in _SENT_RE.split(para) if s.strip())
    return out


def citations_from_answer(content: str, *, own_hosts: Optional[List[str]] = None, max_citations: int = MAX_CITATIONS) -> List[Any]:
    from app.sourcecheck.types import Citation
    from app.sourcecheck.urls import host_of
    own = own_hosts if own_hosts is not None else _own_hosts()
    out: List[Any] = []
    seen = set()
    for sent in sentences(content):
        links = _LINK_RE.findall(sent)
        if not links:
            continue
        claim = re.sub(r"\(\s*(?:\[[^\]\n]+\]\([^)\s]+\)[,;\s]*)+\)", "", sent)
        claim = _LINK_RE.sub(lambda m: m.group(1), claim)
        claim = re.sub(r"\(\s*\)", "", claim)
        claim = re.sub(r"\s+([.,;])", r"\1", " ".join(claim.split())).strip()
        if len(claim) < 25:
            continue
        for title, url in links:
            if any(host_of(url).endswith(h) for h in own):
                continue
            key = (url, claim)
            if key in seen:
                continue
            seen.add(key)
            out.append(Citation(ref=f"L{len(out) + 1}", url=url, claim_text=claim, printed_title=title.strip()))
            if len(out) >= max_citations:
                return out
    return out


def _own_hosts() -> List[str]:
    from urllib.parse import urlparse
    hosts = ["aunoo.ai"]
    app_url = os.getenv("APP_URL") or ""
    h = urlparse(app_url).hostname if app_url else None
    if h:
        hosts.append(h)
    return hosts


def summary(result) -> Dict[str, Any]:
    """What goes into the message metadata: small, readable, enough to show."""
    d = result.to_dict()
    return {
        "run_id": d["run_id"], "verdict": d["verdict"], "policy": (d.get("policy") or {}).get("name"),
        "sentences": [{"claim": s["claim_text"][:300], "verdict": s["verdict"], "why": s["why"], "citations": s["citation_verdicts"]}
                      for s in d["sentences"]],
        "citations": [{"ref": c["ref"], "url": c["url"], "verdict": c["verdict"], "why": c["why"]} for c in d["citations"]],
        "counts": {"sentences": d["counts"].get("sentences"), "citations": d["counts"].get("verdicts")},
        "checked_at": d.get("finished_at"),
        "pipeline": (d.get("versions") or {}).get("pipeline"),
    }


async def check_answer(message_id: int, content: str, *, chat_id: Optional[int] = None, username: Optional[str] = None,
                       db=None) -> Optional[Dict[str, Any]]:
    """Check one saved answer and store the verdicts in its metadata. Returns
    the stored summary, or None when the answer cites nothing."""
    from app.sourcecheck.runner import check_document
    from app.sourcecheck.types import Budget, Document
    cits = citations_from_answer(content)
    if not cits:
        return None
    h = host()
    doc = Document(caller="auspex_chat", document_ref=f"auspex_messages:{message_id}", site=h.site, citations=cits,
                   policy="interactive_advisory", budget=Budget(deadline_s=DEADLINE_S), trigger_kind="auspex_chat",
                   triggered_by=username or (f"chat:{chat_id}" if chat_id else "auspex"), text=content)
    res = await check_document(doc, host=h)
    summ = summary(res)
    if db is not None:
        try:
            await asyncio.to_thread(db.update_auspex_message_metadata, message_id, {"source_check": summ})
        except Exception as e:  # noqa: BLE001
            logger.warning("source check: could not store verdicts on message %s: %s", message_id, e)
    logger.info("source check on message %s: %s, %s", message_id, summ["verdict"], summ["counts"])
    return summ


def schedule(message_id: Optional[int], content: str, *, chat_id: Optional[int] = None, username: Optional[str] = None,
             db=None) -> Optional["asyncio.Task"]:
    """Run the check in the background; never raises into the chat path."""
    if not enabled() or not message_id or not content or "](http" not in content:
        return None
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None

    async def _run():
        try:
            await check_answer(message_id, content, chat_id=chat_id, username=username, db=db)
        except Exception as e:  # noqa: BLE001
            logger.warning("source check on message %s failed: %s", message_id, e)

    return loop.create_task(_run())
