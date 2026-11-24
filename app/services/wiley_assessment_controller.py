"""The assessment controller: one bounded run per Wiley scenario (M2, Part B).

Before 19 Oct 2026 the bundle turned link counts into a scenario verdict
(``_calibration_read``) and no step read the reasoning against the sources.
This module runs, for one scenario at a time:

1. Freeze the run's config: scope, window, protocol version, budgets and the
   code revision.
2. Make sure an evidence protocol exists, and add a discovery lane: searches
   for developments the scenario did not anticipate.
3. Research the support, challenge and discovery lanes with the existing
   directed retrieval (``wiley_evidence_search``). Every attempt lands in the
   evidence ledger.
4. Capture original text (Part A's ``capture_for``) for the articles behind
   the scenario's events and the admitted hits, and re-extract events that
   have no passage yet.
5. Pin an evidence pack: events with their passages, link decisions, holds,
   coverage and limits, hashed with sha256 and stored in
   ``wiley_assessment_runs``.
6. Ask the assessment agent for an argument. Every factual premise must cite
   evidence ids from the pack; inferences are labelled; counts never decide.
7. Check the argument twice: a code preflight (citations, held or
   summary-only evidence, rejected links, the narrative review's fixed list
   of verdict and probability words) and a fresh verifier call that sees
   every pinned passage and judges meaning. A verifier finding
   whose quotes are not in the argument and the passage is thrown away.
8. Repair at most twice: missing evidence starts a supplemental search (new
   retrieval run id, new pack, new run row); a reasoning finding gets a
   repair of the flagged statements only, then a fresh check.
9. End in ``ready``, ``qualified`` or ``blocked`` with exact reasons. Ready
   needs every step to have succeeded and no link nobody ruled on. Nothing
   asks a person midway.
10. Store every prompt, response, model, prompt version and token estimate,
    so ``replay_run`` can rebuild the pack and the outcome with no network.
11. Write the checked argument to payload section ``scenario_assessments``.

Statements with an open finding are left out of the published argument and
listed under ``withheld_statements``.

Entry points: ``assess_scenario``, ``replay_run``.
CLI: ``scripts/wiley_assess_scenario.py``.
"""
from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
import os
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# Bump on any change to the pack, the checks or the wording rules: replay
# reports both versions, so a hash change after a code change can be told
# apart from a change in the evidence.
CONTROLLER_VERSION = "m2.5"
ASSESSMENT_AGENT = "wiley_scenario_assessment_agent"
VERIFIER_AGENT = "wiley_assessment_verifier_agent"

TERMINAL_STATES = ("ready", "qualified", "blocked")
#: A run row closed because a supplemental search produced a newer pack.
SUPERSEDED = "superseded"

FINDING_TYPES = ("unsupported_premise", "misleading_inference", "overclaim", "citation_mismatch",
                 "missing_counter_evidence", "milestone_as_outcome")
SECTIONS = ("what_changed", "strongest_challenge", "alternative_explanations", "uncertainty",
            "implications_for_wiley", "actions", "decision_triggers")
STATEMENT_KINDS = ("fact", "inference", "action", "trigger")
LANES = ("support", "challenge", "discovery")
#: Part A's grounding marks. No mark counts as summary_only, or as analyst
#: on a manual row (grounding_of).
GROUNDINGS = ("passage", "no_passage", "summary_only", "analyst")

#: llm_usage_log use_case prefix (module:function) of the model work outside
#: the assessment loop: re-extraction and the link judge both live there.
SIDE_USE_CASE = "services.wiley_event_extraction:*"
#: Characters of capture text kept on each side of a pinned passage, so the
#: verifier reads the passage in its context.
CONTEXT_CHARS = 600
MAX_PASSAGES_PER_EVENT = 4

MAX_REPAIR_ROUNDS = 2

# The largest request one call may carry (characters/4). Sonnet 5.5 and Opus 5
# take 200k; the rest is left for the reply and the system prompt.
MODEL_CONTEXT_TOKENS = int(os.getenv("WILEY_ASSESS_CONTEXT_TOKENS", "160000"))

DEFAULT_BUDGET: Dict[str, Any] = {
    # Queries per scenario, per lane, per provider (None = every query).
    "queries_per_lane": {"stored_ann": None, "stored_ilike": None, "newsfirehose": 8, "thenewsapi": 4,
                         "brightdata": 1},
    "supplemental_queries_per_lane": {"stored_ann": None, "stored_ilike": None, "newsfirehose": 4,
                                      "thenewsapi": 2, "brightdata": 0},
    "supplemental_queries": 6,
    "discovery_queries": 3,
    "fetches": 30,
    "extract_articles": 40,
    "model_calls": 10,
    # Model calls outside the assessment loop: link-judge runs and
    # extraction batches (re-extraction here, and inside research). Research
    # cannot be stopped mid-call, so its calls are counted after it returns;
    # the judge and re-extraction are not started once this is spent.
    "side_model_calls": 40,
    "tokens": 600_000,
    "repair_rounds": 2,
    "runtime_s": 3600,
}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt else None


def _jsonish(v, default=None):
    if v is None:
        return default
    if isinstance(v, (dict, list)):
        return v
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return default
    return default


async def _maybe_await(v):
    return await v if inspect.isawaitable(v) else v


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)


def sha256_of(obj) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def tokens_estimate(*texts: str) -> int:
    """About four characters a token; good enough for a budget."""
    return sum(len(t or "") for t in texts) // 4


def _nq(s: str) -> str:
    """Quote form for the verbatim check: curly quotes and dashes made plain,
    spaces collapsed, lower case (the house rule in daily_report_service)."""
    s = (s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("—", "-").replace("–", "-")
    return re.sub(r"\s+", " ", s).strip().lower()


_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def sentences(text: str) -> List[str]:
    return [s.strip() for s in _SENT_SPLIT.split(text or "") if s.strip()]


def _parse_day(v) -> Optional[date]:
    try:
        from app.services.wiley_evidence_window import parse_day
        return parse_day(v)
    except Exception:  # noqa: BLE001
        try:
            return date.fromisoformat(str(v)[:10]) if v else None
        except ValueError:
            return None


# ---------------------------------------------------------------------------
# Wording rules the preflight enforces in code
# ---------------------------------------------------------------------------

# One rule set: the narrative review's short fixed list (banned_wording), so
# an argument cannot carry a sentence the review would later block. Meaning
# beyond that list (votes by count, overclaims, a challenge that ignores
# counter-evidence) is the verifier's job: a regex cannot tell "the scenario
# is validated" from "the lab validated the chip" (review, 19 Oct 2026).
# banned_wording applies the review's own reported-speech guard, so the
# controller keeps no copy of it (a copy drifted once).

def wording_problems(sent: str, scenario_name: str, topic: Optional[str] = None) -> List[str]:
    """Why a sentence breaks the fixed wording list, or []. The topic name
    counts as the forecast's subject too, as it does in the narrative review."""
    from app.services.wiley_narrative_review import banned_wording
    return list(banned_wording(sent, [scenario_name], topics=[topic] if topic else None))


# ---------------------------------------------------------------------------
# Discovery lane and supplemental conditions
# ---------------------------------------------------------------------------

def _terms(text: str, n: int) -> List[str]:
    try:
        from app.services.wiley_evidence_search import ilike_terms
        return ilike_terms(text, max_terms=n)
    except Exception:  # noqa: BLE001
        return [w for w in re.findall(r"[A-Za-z][A-Za-z0-9\-]{4,}", text or "")][:n]


def discovery_conditions(protocol: dict, topic: str, max_queries: int = 3) -> List[dict]:
    """One discovery condition per component: what happened in the claim's
    field that the scenario did not anticipate. Queries are the claim's
    distinctive words without its direction, so the search is not steered
    towards either answer. A protocol that already lists ``discovery``
    conditions keeps them."""
    own = [c for c in protocol.get("discovery") or [] if isinstance(c, dict) and c.get("queries")]
    if own:
        return [{**c, "intent": "discovery", "id": c.get("id") or f"d{i + 1}",
                 "queries": list(c["queries"])[:max_queries]} for i, c in enumerate(own)]
    comps = protocol.get("components") or [{"id": "c1", "claim": protocol.get("claim") or topic}]
    pop = protocol.get("population") or ""
    out = []
    for c in comps:
        claim = c.get("claim") or protocol.get("claim") or ""
        qs = []
        for q in (" ".join(_terms(claim, 3)), " ".join([topic] + _terms(pop, 2)),
                  " ".join(_terms(claim, 2) + ["new"])):
            q = q.strip()
            if q and q.lower() not in [x.lower() for x in qs]:
                qs.append(q)
        out.append({"id": f"{c.get('id') or 'c1'}.d1", "component_id": c.get("id") or "c1", "intent": "discovery",
                    "text": f"Developments in this field that the scenario did not anticipate, bearing on: {claim}",
                    "observable": "any reported development the scenario's conditions do not name",
                    "queries": qs[:max_queries] or [topic]})
    return out


def with_discovery(protocol: dict, topic: str, max_queries: int = 3) -> dict:
    """The protocol with its discovery conditions among ``conditions``, the
    list the search plans from. The separate ``discovery`` list is emptied
    so the search (protocol_conditions) does not plan them twice."""
    p = dict(protocol)
    p["conditions"] = [c for c in protocol.get("conditions") or [] if c.get("intent") != "discovery"] + \
        discovery_conditions(protocol, topic, max_queries)
    p["discovery"] = []
    return p


def supplemental_protocol(protocol: dict, findings: List[dict], max_queries: int, tag: str) -> dict:
    """A protocol copy whose only conditions are the verifier's missing
    counter-evidence requests, searched as challenge conditions."""
    comp = ((protocol.get("components") or [{"id": "c1"}])[0]).get("id") or "c1"
    conds, used = [], 0
    for i, f in enumerate(findings):
        qs = []
        for q in f.get("suggested_queries") or []:
            q = str(q).strip().strip('"')
            if q and used < max_queries and q.lower() not in [x.lower() for x in qs]:
                qs.append(q)
                used += 1
        if qs:
            conds.append({"id": f"{comp}.{tag}x{i + 1}", "component_id": comp, "intent": "challenge",
                          "text": (f.get("explanation") or "Counter-evidence the verifier asked for")[:500],
                          "observable": "a report that contradicts the argument's statement",
                          "queries": qs, "supplemental_for": f.get("id")})
    p = dict(protocol)
    p["conditions"] = conds
    return p


# ---------------------------------------------------------------------------
# The evidence pack
# ---------------------------------------------------------------------------

def locate_quote(text: Optional[str], quote: Optional[str], start=None, end=None) -> Optional[Tuple[int, int]]:
    """Where ``quote`` sits in ``text``, exactly as written, or None."""
    if not text or not quote:
        return None
    if isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text) \
            and text[start:end] == quote:
        return start, end
    i = text.find(quote)
    return (i, i + len(quote)) if i >= 0 else None


def excerpt_for(text: Optional[str], quote: str, start=None, end=None) -> Optional[dict]:
    """The pinned slice of capture text around a passage: offset and text.
    None when the quote is not in the capture exactly as written."""
    at = locate_quote(text, quote, start, end)
    if not at:
        return None
    a, b = max(0, at[0] - CONTEXT_CHARS), min(len(text), at[1] + CONTEXT_CHARS)
    return {"offset": a, "start": at[0], "end": at[1], "text": text[a:b]}


def _hand_prefixes() -> tuple:
    """Who counts as a hand decider: the house list in wiley_event_extraction
    (HAND_PREFIXES, "hand" and "claude") plus "analyst", as its
    _is_hand_rejection and _is_hand_decider use."""
    try:
        from app.services.wiley_event_extraction import HAND_PREFIXES
        return tuple(HAND_PREFIXES) + ("analyst",)
    except Exception:  # noqa: BLE001
        return ("hand", "claude", "analyst")


def _is_hand_link(x: dict) -> bool:
    """A link an analyst or a review round decided: locked, flagged ``hand``,
    or decided or rejected by a hand decider."""
    if x.get("locked") or x.get("hand"):
        return True
    try:
        from app.services.wiley_event_extraction import _is_hand_rejection
        if _is_hand_rejection(x):
            return True
    except Exception:  # noqa: BLE001
        pass
    pre = _hand_prefixes()
    return any(str(x.get(k) or "").strip().lower().startswith(pre) for k in ("decided_by", "rejected_by"))


def _is_judged_link(x: dict) -> bool:
    """An active link someone ruled on: a hand decision, or a judge verdict
    other than the first pass (the house rule in _decided_active)."""
    by = str(x.get("decided_by") or "").strip().lower()
    return _is_hand_link(x) or (bool(by) and by != "first-pass judge")


def _ruled_on(x: dict, text_hash: Optional[str]) -> bool:
    """An active link the house rule counts as settled: a hand decision, or
    a judge ruling made on the event's current wording
    (wiley_event_extraction.links_to_decide, which re-sends the rest)."""
    if _is_hand_link(x):
        return True
    from app.services.wiley_event_extraction import _decided_active, _text_changed
    return _decided_active(x) and not _text_changed(x, text_hash)


def _links_for(raw, scenario_name: str, text_hash: Optional[str] = None) -> dict:
    """One event's links to one scenario. Keys starting with "_" are for
    the merge rules only and never reach the pack. ``unruled`` lists the
    active directions nobody ruled on (or ruled on other wording): the link
    judge still owes a ruling, so a run that relies on them is not ready."""
    target = (scenario_name or "").strip().lower()
    active, rejected, candidates, hand, judged, settled = set(), [], [], set(), set(), set()
    locked = False
    for x in _jsonish(raw, []) or []:
        if isinstance(x, str):
            x = {"scenario": x, "direction": "neutral"}
        if not isinstance(x, dict) or str(x.get("scenario") or "").strip().lower() != target:
            continue
        d = str(x.get("direction") or "neutral").strip().lower()
        locked = locked or bool(x.get("locked"))
        if _is_hand_link(x):
            hand.add(d)
        if x.get("rejected"):
            rejected.append({"direction": d, "by": x.get("decided_by") or x.get("rejected_by"),
                             "reason": (x.get("reason") or x.get("rejected_reason") or "")[:300]})
        elif x.get("candidate") and not x.get("locked"):
            candidates.append(d)
        else:
            active.add(d)
            if _is_judged_link(x):
                judged.add(d)
            # Only confirms/counters links go to the judge; a neutral one
            # weighs nothing either way.
            if d not in ("confirms", "counters") or _ruled_on(x, text_hash):
                settled.add(d)
    out = {"active": sorted(active), "rejected": rejected, "candidates": sorted(set(candidates)),
           "_locked": locked, "_judged": sorted(judged)}
    if hand:
        out["hand"] = sorted(hand)
    if active - settled:
        out["unruled"] = sorted(active - settled)
    return out


def _public_links(lk: dict) -> dict:
    return {k: v for k, v in lk.items() if not k.startswith("_")}


def _direction(links: dict) -> str:
    act = set(links["active"])
    if {"confirms", "counters"} <= act:
        return "mixed"
    if "counters" in act:
        return "counters"
    if "confirms" in act:
        return "confirms"
    if "neutral" in act:
        return "neutral"
    if links["candidates"]:
        return "undecided"
    if links["rejected"]:
        return "rejected"
    return "no_link"


def _statement(e: dict) -> str:
    mag = " ".join(str(x) for x in (e.get("magnitude_value"), e.get("magnitude_unit")) if x not in (None, ""))
    s = " ".join(str(e.get(k) or "").strip() for k in ("actor", "action", "subject")).strip()
    return f"{s} ({mag})" if mag else s


def build_evidence_pack(inputs: dict) -> dict:
    """The pinned evidence for one scenario, from recorded inputs only.

    Pure: the same inputs give the same pack and hash, which is what replay
    checks. Merged rows add their links and passages to their survivor, so a
    counter link on a merged row is not lost. The house rules of
    wiley_event_extraction.inherit_links apply: a merged row's link that
    nobody ruled on arrives as a candidate (undecided), a ruled-on one as
    active, and nothing is inherited onto a scenario where the survivor
    holds a lock or a hand decision. An event can be a factual
    premise only when it is not held and has at least one passage found
    exactly in its capture. Summary-only events stay visible with
    ``premise_ok`` false."""
    name = inputs.get("scenario_name") or ""
    window = inputs.get("window") or {}
    w_start, w_end = _parse_day(window.get("start")), _parse_day(window.get("as_of"))
    events = sorted([e for e in inputs.get("events") or [] if e.get("id") is not None], key=lambda e: int(e["id"]))
    by_id = {int(e["id"]): e for e in events}

    def survivor(e):
        """The end of the merge chain, or (None, why) when the chain ends at
        a row the inputs do not hold, or loops."""
        seen = {int(e["id"])}
        while e.get("merged_into"):
            nxt = int(e["merged_into"])
            if nxt not in by_id:
                return None, f"merged into row {nxt}, which the pack inputs do not hold"
            if nxt in seen:
                return None, f"its merge chain loops at row {nxt}"
            seen.add(nxt)
            e = by_id[nxt]
        return e, None

    # Links and passages of merged rows go to their survivor. A merged row
    # whose chain has no survivor stays as its own item, with a limit line,
    # so its links are not lost.
    extra_links: Dict[int, dict] = {}
    extra_passages: Dict[int, list] = {}
    merged_from: Dict[int, list] = {}
    orphans: Dict[int, str] = {}
    limits_held: List[str] = []
    for e in events:
        if not e.get("merged_into"):
            continue
        s, why = survivor(e)
        if s is None:
            orphans[int(e["id"])] = why
            continue
        sid = int(s["id"])
        lk = _links_for(e.get("scenario_relevance"), name)
        acc = extra_links.setdefault(sid, {"judged": set(), "unjudged": set()})
        acc["judged"] |= set(lk["_judged"])
        acc["unjudged"] |= (set(lk["active"]) - set(lk["_judged"])) | set(lk["candidates"])
        # A merged row the source check held (its article contradicts the
        # event or says nothing of it) gives its links but not its passages,
        # as merge_into_survivor keeps them off the survivor.
        verdict = str(e.get("source_check_verdict") or "").lower()
        if verdict in PASSAGE_FAILS and e.get("passages"):
            extra_passages.setdefault(sid, []).append((e, []))
            limits_held.append(f"E{int(e['id'])}'s passages were not carried to E{sid}: the source check found "
                               f"the event {verdict} by its article")
        else:
            extra_passages.setdefault(sid, []).append((e, list(e.get("passages") or [])))
        merged_from.setdefault(sid, []).append(int(e["id"]))

    evidence, holds = [], []
    limits_extra: List[str] = []
    dropped_total = 0
    counts = {"confirms": 0, "counters": 0, "mixed": 0, "neutral": 0, "undecided": 0, "no_link": 0,
              "rejected": 0, "held": 0, "summary_only": 0, "out_of_window": 0, "premise_ok": 0}
    for e in events:
        if e.get("merged_into") and int(e["id"]) not in orphans:
            continue
        eid = int(e["id"])
        lk = _links_for(e.get("scenario_relevance"), name, e.get("text_hash"))
        manual = str(e.get("origin") or "").strip().lower() == "manual"
        if manual:
            # An analyst set a manual row's links as a whole (the link judge
            # locks them), so none waits for a ruling.
            lk.pop("unruled", None)
        # Part A's source_checked exception: when an analyst edited the
        # row's wording, a passage checked against the earlier wording still
        # grounds it (the editor does not re-run the passage check).
        # Only fields the editor recorded count (a "claude:" or "hand" note on
        # its own is not a text edit), as source_checked reads them.
        try:
            from app.services.wiley_event_extraction import _explicit_hand_fields
            hand_text = bool(_TEXT_FIELDS & set(_explicit_hand_fields(e)))
        except ImportError:
            hand_text = bool(_TEXT_FIELDS & set(e.get("hand_fields") or []))
        if eid in extra_links:
            # One merge rule, the DB merge's (inherit_links): a merged row's
            # link the survivor lacks arrives as a CANDIDATE for the judge to
            # rule on against the survivor's wording, whether or not it was
            # ruled on for the merged row's wording. It is never active here.
            # A lock or a hand decision on the survivor's scenario settles
            # it, and a direction the survivor rejected stays rejected.
            inc = extra_links[eid]
            offered = inc["judged"] | inc["unjudged"]
            stored = set(lk["active"]) | set(lk["candidates"])
            if lk["_locked"] or lk.get("hand"):
                inherit_c, skipped = set(), offered
            else:
                decided = {r["direction"] for r in lk["rejected"]}
                # A neutral link weighs nothing: it is provenance, never a
                # candidate that keeps the run from "ready".
                inherit_c = (offered - decided - {"neutral"}) - stored
                skipped = offered & decided
            lk["candidates"] = sorted(set(lk["candidates"]) | inherit_c)
            if inherit_c:
                lk["inherited_candidates"] = sorted(inherit_c)
            if skipped - set(lk["active"]):
                lk["not_inherited"] = sorted(skipped - set(lk["active"]))
        # Each source row (the survivor, then each merged row) gets a slot
        # before any gets a second, and valid passages go before invalid
        # ones, so a merged row's contrary passage is not crowded out.
        # Every passage, inherited ones too, is checked against the
        # survivor's wording: the item states the survivor's event, so a
        # merged row's passage checked against its own (different) wording
        # does not ground it (Part A's source_checked reads it the same way).
        groups, seen_p = [], set()
        for _src, plist in [(e, e.get("passages") or [])] + extra_passages.get(eid, []):
            g = []
            for p in plist:
                key = (p.get("uri"), p.get("quote"))
                if key in seen_p or not p.get("quote"):
                    continue
                seen_p.add(key)
                ex = p.get("excerpt") if isinstance(p.get("excerpt"), dict) else None
                found = bool(ex) and locate_quote(
                    ex.get("text"), p["quote"],
                    (p.get("start") - ex["offset"]) if isinstance(p.get("start"), int) else None,
                    (p.get("end") - ex["offset"]) if isinstance(p.get("end"), int) else None) is not None
                # Part A's citability rule (is_citable): found exactly in the
                # capture, read by the passage check as stating the event,
                # and checked against the wording its row has now.
                why = _passage_problem(p, None if hand_text else e.get("text_hash"))
                ok = found and why is None
                if found and why:
                    p = {**p, "problem": why}
                g.append((p, ex, ok))
            groups.append(sorted(g, key=lambda t: not t[2]))
        order = [g[i] for i in range(max([len(g) for g in groups] or [0])) for g in groups if i < len(g)]
        order.sort(key=lambda t: not t[2])
        passages_dropped = max(0, len(order) - MAX_PASSAGES_PER_EVENT)
        passages = []
        for p, ex, ok in order[:MAX_PASSAGES_PER_EVENT]:
            passages.append({"pid": f"E{eid}.p{len(passages) + 1}", "uri": p.get("uri"),
                             "capture_id": p.get("capture_id"), "quote": p["quote"], "valid": ok,
                             "context": ex.get("text") if (ex and ok) else None,
                             "problem": None if ok else (p.get("problem") or "quote not found exactly in capture")})
        valid = [p for p in passages if p["valid"]]
        # Part A's mark; none means nobody checked the event against a
        # capture, which counts as summary only, except on a manual row,
        # which an analyst entered (grounding_of).
        grounding = e.get("grounding") if e.get("grounding") in GROUNDINGS else (
            "analyst" if manual else "summary_only")
        if grounding == "passage" and not valid:
            grounding = "no_passage"
        held = None
        if eid in orphans:
            limits_extra.append(f"E{eid} is {orphans[eid]}; it is kept as its own item")
        historical = str(e.get("event_state") or "").strip().lower() == "historical"
        # Every hold comes first; only the deck exclusion is waived for a
        # row kept out by its date rather than by an analyst.
        if e.get("requires_review"):
            held = "held for review" + (f" (source check: {e['source_check_verdict']})"
                                        if e.get("source_check_verdict") else "")
        elif str(e.get("source_check_verdict") or "").lower() in PASSAGE_FAILS:
            held = f"the source check found the event {e['source_check_verdict']} by its article"
        elif grounding == "no_passage":
            held = "no passage found exactly in a capture (machine hold)"
        elif e.get("include_in_deck") is False and historical:
            held = None  # out-of-window context, citable as such
        elif e.get("include_in_deck") is False:
            held = "excluded from the deck"
        day = _parse_day(e.get("event_date"))
        in_window = bool(day and w_start and w_end and w_start <= day <= w_end) if (w_start and w_end) else True
        direction = _direction(lk)
        # Part A's source_checked: a checked passage, or an analyst's row.
        premise_ok = held is None and grounding in ("passage", "analyst")
        item = {"id": f"E{eid}", "event_id": eid, "statement": _statement(e), "event_date": e.get("event_date"),
                "context": "historical: dated before the window; background, not a development of this period"
                if historical else None,
                "date_basis": e.get("date_basis"), "event_state": e.get("event_state"),
                "direction": direction, "links": _public_links(lk), "sources": list(e.get("source_urls") or []),
                "grounding": grounding, "passages": passages, "held": held, "premise_ok": premise_ok,
                "in_window": in_window, "merged_from": sorted(merged_from.get(eid, [])),
                "from_run": e.get("run_id")}
        if passages_dropped:
            item["passages_dropped"] = passages_dropped
            dropped_total += passages_dropped
        evidence.append(item)
        if held:
            counts["held"] += 1
            holds.append({"id": item["id"], "reason": held})
        if grounding == "summary_only":
            counts["summary_only"] += 1
        if not in_window:
            counts["out_of_window"] += 1
        if premise_ok:
            counts["premise_ok"] += 1
        if not held and in_window:
            counts[direction] = counts.get(direction, 0) + 1

    lanes: Dict[str, dict] = {}
    for r in inputs.get("ledger") or []:
        lane = r.get("intent") or "unknown"
        ln = lanes.setdefault(lane, {"queries": 0, "by_state": {}, "admitted": 0, "providers": {}})
        ln["queries"] += 1
        ln["by_state"][r.get("state")] = ln["by_state"].get(r.get("state"), 0) + 1
        ln["admitted"] += int(r.get("admitted_n") or 0)
        pv = ln["providers"].setdefault(r.get("provider") or "?", {})
        pv[r.get("state")] = pv.get(r.get("state"), 0) + 1
    caps: Dict[str, int] = {}
    for c in (inputs.get("captures") or {}).values():
        caps[c.get("quality") or "unknown"] = caps.get(c.get("quality") or "unknown", 0) + 1

    coverage = inputs.get("coverage") or {}
    limits = list(coverage.get("limits") or []) + list(coverage.get("reasons") or [])
    # Reports folded into a row as data (a same-key report with a different
    # figure, or one Jev matched to the row): the assessment lists them, so
    # a contradicting report is never silent.
    try:
        for e in events:
            if e.get("merged_into"):
                continue
            for fr in e.get("folded") or []:
                if fr.get("kind") in ("contradicts", "absorbed"):
                    urls = ", ".join(u for u in (fr.get("source_urls") or []) if u)
                    limits.append(f"E{e['id']}: a report {fr.get('kind')} it was kept as data, not as evidence"
                                  f"{' (' + str(fr.get('why'))[:120] + ')' if fr.get('why') else ''}"
                                  f"{' — ' + urls if urls else ''}")
    except Exception:  # noqa: BLE001
        pass
    if counts["summary_only"]:
        limits.append(f"{counts['summary_only']} events rest on article summaries only (no usable original text); "
                      "they cannot be a factual premise")
    if counts["held"]:
        limits.append(f"{counts['held']} events are held and cannot be a factual premise")
    for q, n in sorted(caps.items()):
        if q != "usable":
            limits.append(f"{n} source captures are '{q}'")
    for lane in LANES:
        if lane not in lanes:
            limits.append(f"the {lane} lane has no recorded search")
    if "discovery" in lanes:
        # The search's admit_reason: a discovery hit on the claim's subject
        # is admitted even when the screen reads it as neutral.
        limits.append("discovery hits on the claim's subject are admitted even when they bear on it neither way")
    if dropped_total:
        limits.append(f"{dropped_total} passages were left out because an event keeps at most "
                      f"{MAX_PASSAGES_PER_EVENT}")
    limits += limits_extra
    limits += limits_held
    limits += list(inputs.get("limits") or [])

    return {
        "controller_version": inputs.get("controller_version") or CONTROLLER_VERSION,
        "topic": inputs.get("topic"), "scenario_key": inputs.get("scenario_key"), "scenario_name": name,
        "protocol": inputs.get("protocol") or {}, "window": window,
        "research_run_ids": list(inputs.get("research_run_ids") or []),
        "evidence": evidence, "holds": holds, "counts": counts, "lanes": lanes,
        "captures": {"by_quality": caps, "n": sum(caps.values())},
        "coverage": {"status": coverage.get("status"), "searched": coverage.get("searched"),
                     "conditions": coverage.get("conditions")},
        "limits": limits, "integrity": list(inputs.get("integrity") or []),
        # Steps that failed or were cut short; each makes the run qualified.
        "step_failures": list(inputs.get("step_failures") or []),
    }


#: Part A's failed passage checks (wiley_source_capture.PASSAGE_FAILS).
PASSAGE_FAILS = ("contradicts", "says_nothing")


def _passage_problem(p: dict, row_hash: Optional[str]) -> Optional[str]:
    """Why a passage found in its capture still cannot ground the event, or
    None. Part A's rules: only a "supports" check grounds (passage_grounds),
    so a passage with no check is not a premise; and the passage must be
    stamped with the row's current event_text_hash (is_citable), or it was
    checked against wording the row no longer has."""
    from app.services.wiley_source_capture import is_citable, passage_grounds
    if not passage_grounds(p):
        check = p.get("check")
        return (f"the passage check did not find the event stated ({check})" if check
                else "the passage was never checked against the event")
    # Part A's own wording rule (is_citable with the row's hash), so the
    # two cannot drift apart.
    if row_hash and not is_citable({"grounding": "passage", "passages": [p]}, row_hash):
        if not p.get("event_text_hash"):
            return "the passage carries no record of the wording it was checked against"
        return "the passage was checked against other wording of the event"
    return None


def evidence_hash(pack: dict) -> str:
    return sha256_of(pack)


def lane_integrity(ledger: List[dict], research_errors: List[str]) -> List[str]:
    """Integrity failures from the research: a lane a provider outage left
    unrun (no query of that lane came back), or a research step that failed."""
    out = list(research_errors)
    for lane in LANES:
        rows = [r for r in ledger if r.get("intent") == lane]
        if not rows:
            continue
        if not any(r.get("state") in ("succeeded", "zero_results") for r in rows):
            states = sorted({str(r.get("state")) for r in rows})
            out.append(f"the {lane} lane was not run: every query ended {', '.join(states)}")
    return out


#: Query states an outage leaves (wiley_evidence_search.RETRYABLE_STATES).
TRANSIENT_QUERY_STATES = ("failed", "timeout", "rate_limited")


def transient_lane_failures(ledger: List[dict]) -> List[str]:
    """Lanes no query of which came back, where at least one query failed,
    timed out or was rate limited: an outage the next build may not meet."""
    out = []
    for lane in LANES:
        rows = [r for r in ledger if r.get("intent") == lane]
        if rows and not any(r.get("state") in ("succeeded", "zero_results") for r in rows) \
                and any(r.get("state") in TRANSIENT_QUERY_STATES for r in rows):
            out.append(f"the {lane} lane was not run (provider failure)")
    return out


# ---------------------------------------------------------------------------
# The argument
# ---------------------------------------------------------------------------

#: The one section where each of these kinds may stand. Anywhere else the
#: writer's label is not trusted and the statement counts as a fact.
_KIND_SECTION = {"action": "actions", "trigger": "decision_triggers"}


def _scalar_id(v) -> Tuple[Optional[str], Optional[str]]:
    """(id as text, why it was refused) for a model-supplied id. A string or
    a number becomes text; a list, a dict or anything else is refused, and
    None or "" is simply absent."""
    if v is None or (isinstance(v, str) and not v.strip()):
        return None, None
    if isinstance(v, bool) or not isinstance(v, (str, int, float)):
        return None, f"is a {type(v).__name__}, not a single id"
    return str(v).strip(), None


def _id_list(v) -> List[str]:
    """Evidence ids from a model-supplied field: one id or a list of ids.
    Entries that are not a single id are left out."""
    if isinstance(v, (str, int, float)) and not isinstance(v, bool):
        v = [v]
    if not isinstance(v, list):
        return []
    return [x for x in (_scalar_id(i)[0] for i in v) if x]


def _text_field(v) -> Tuple[str, Optional[str]]:
    """(text, why it was refused) for a model-supplied quote."""
    if v is None:
        return "", None
    if isinstance(v, str):
        return v, None
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return str(v), None
    return "", f"is a {type(v).__name__}, not text"


def _shape_note(v) -> str:
    """A short, JSON-safe copy of a refused value for the record."""
    try:
        return canonical_json(v)[:300]
    except Exception:  # noqa: BLE001
        return repr(v)[:300]


def normalise_argument(raw: Optional[dict]) -> Optional[dict]:
    """The argument with an id on every statement. A statement with no kind,
    or an action or trigger label outside its own section, counts as a fact,
    so it needs a citation or an explicit inference label."""
    if not isinstance(raw, dict):
        return None
    out: Dict[str, list] = {}
    any_text = False
    for sec in SECTIONS:
        items = raw.get(sec)
        if isinstance(items, (str, dict)):
            items = [items]
        elif not isinstance(items, list):
            # A model-supplied field of the wrong shape: nothing to read.
            items = []
        stmts = []
        for i, it in enumerate(items):
            if isinstance(it, str):
                it = {"text": it}
            # Text must be text: a list or a dict printed as a string is not
            # a statement.
            if not isinstance(it, dict) or not isinstance(it.get("text"), str) or not it["text"].strip():
                continue
            kind = it.get("kind")
            kind = kind.strip().lower() if isinstance(kind, str) else ""
            if kind not in STATEMENT_KINDS:
                kind = "action" if sec == "actions" else "trigger" if sec == "decision_triggers" else "fact"
            elif kind in _KIND_SECTION and _KIND_SECTION[kind] != sec:
                kind = "fact"
            st = {"id": f"{sec}.{len(stmts) + 1}", "text": it["text"].strip(), "kind": kind,
                  "evidence": _id_list(it.get("evidence"))}
            if sec == "decision_triggers" and isinstance(it.get("observable"), str) and it["observable"].strip():
                st["observable"] = it["observable"].strip()
            stmts.append(st)
            any_text = True
        out[sec] = stmts
    return out if any_text else None


def argument_text(argument: dict) -> str:
    return " ".join(s["text"] for sec in SECTIONS for s in (argument or {}).get(sec) or [])


def _stmt_index(argument: dict) -> Dict[str, dict]:
    return {s["id"]: s for sec in SECTIONS for s in (argument or {}).get(sec) or []}


def _finding(ftype: str, **kw) -> dict:
    f = {"type": ftype, "source": kw.pop("source", "preflight"), "statement_id": None, "section": None,
         "argument_quote": "", "passage_quote": "", "evidence_id": None, "explanation": "",
         "suggested_queries": [], "integrity": False, "action": "repair"}
    f.update(kw)
    return f


def _why_not_premise(e: dict) -> str:
    return "summary only" if e["grounding"] == "summary_only" else e["held"] or "no passage"


def preflight(argument: dict, pack: dict) -> List[dict]:
    """The checks code can make without a model: citations exist and are
    usable, facts cite something, wording rules, and a strongest challenge
    that uses the pack's counter-evidence when there is any.

    The writer's own label is not trusted for evidence that cannot be a
    premise (held, summary only, no passage): any statement citing such an
    id is flagged, whatever its kind, unless it is an inference that also
    cites at least one passage-grounded id. Otherwise a factual sentence
    labelled "inference" could carry a summary-only event into print."""
    ev = {e["id"]: e for e in pack.get("evidence") or []}
    name = pack.get("scenario_name") or ""
    out: List[dict] = []
    cited_any = False
    for sec in SECTIONS:
        for s in argument.get(sec) or []:
            for eid in s["evidence"]:
                if eid not in ev:
                    out.append(_finding("citation_mismatch", statement_id=s["id"], section=sec,
                                        argument_quote=s["text"], evidence_id=eid,
                                        explanation=f"cites {eid}, which is not in the evidence pack"))
            usable = [eid for eid in s["evidence"] if eid in ev and ev[eid]["premise_ok"]]
            bad = [eid for eid in s["evidence"] if eid in ev and not ev[eid]["premise_ok"]]
            if s["kind"] == "fact" and usable:
                cited_any = True
            if s["kind"] == "inference" and sec == "what_changed" and not usable and not bad:
                # "What changed" reports developments: an uncited "inference"
                # there can carry a fact no passage backs. (A strongest
                # challenge may reason without a citation when the pack holds
                # no counter-evidence; the check below covers the other case.)
                out.append(_finding("unsupported_premise", statement_id=s["id"], section=sec,
                                    argument_quote=s["text"],
                                    explanation="an inference in 'what changed' must cite at least one "
                                                "passage-grounded evidence id"))
            if s["kind"] == "fact" and not s["evidence"]:
                # Withheld from publication if it stays; not an integrity
                # failure, since it claims no source.
                out.append(_finding("unsupported_premise", statement_id=s["id"], section=sec,
                                    argument_quote=s["text"],
                                    explanation="a factual premise with no evidence id; cite pinned evidence "
                                                "or label it an inference"))
            elif bad and s["kind"] == "inference" and usable:
                # An inference may name weak evidence next to the grounded
                # evidence it reasons from; the publication lists weak ids
                # apart (weak_evidence), never as sources.
                pass
            elif bad and usable:
                # A weak id next to a good one: the repair must drop it or
                # relabel the statement. Not an integrity failure, since the
                # statement has a usable source; it is withheld if it stays.
                for eid in bad:
                    out.append(_finding("unsupported_premise", statement_id=s["id"], section=sec,
                                        argument_quote=s["text"], evidence_id=eid,
                                        explanation=f"cites {eid} as a premise, but {eid} cannot be one "
                                                    f"({_why_not_premise(ev[eid])}); drop the id or label the "
                                                    "statement an inference"))
            elif bad:
                # Only weak evidence. For a fact or an inference that is a
                # material premise with no passage: an integrity failure.
                why = "; ".join(f"{eid}: {_why_not_premise(ev[eid])}" for eid in bad)
                material = s["kind"] in ("fact", "inference")
                what = "a factual premise" if s["kind"] == "fact" else f"a statement labelled {s['kind']}"
                out.append(_finding("unsupported_premise", statement_id=s["id"], section=sec,
                                    argument_quote=s["text"], evidence_id=bad[0], integrity=material,
                                    explanation=f"{what} resting only on evidence that cannot be a premise "
                                                f"({why}); cite passage-grounded evidence or drop the weak id"))
            # A link an analyst or the judge rejected is not evidence for or
            # against this scenario; a fact cannot rest on it.
            if s["kind"] == "fact":
                for eid in s["evidence"]:
                    if eid in ev and ev[eid]["direction"] == "rejected":
                        by = ", ".join(str(r.get("by") or "?") for r in ev[eid]["links"].get("rejected") or [])
                        out.append(_finding("citation_mismatch", statement_id=s["id"], section=sec,
                                            argument_quote=s["text"], evidence_id=eid,
                                            explanation=f"{eid}'s link to this scenario was rejected ({by}); it "
                                                        "is not evidence for or against the scenario"))
            for sent in sentences(s["text"]) or [s["text"]]:
                for prob in wording_problems(sent, name, pack.get("topic")):
                    out.append(_finding("overclaim", statement_id=s["id"], section=sec, argument_quote=sent,
                                        explanation=f"{prob}; describe the evidence, never a verdict, a vote or "
                                                    "a probability"))
    usable_any = any(e["premise_ok"] for e in ev.values())
    if usable_any and not cited_any:
        out.append(_finding("unsupported_premise", section="what_changed", integrity=False,
                            explanation="no factual statement cites usable pinned evidence; the argument must "
                                        "reason from the passages, not from counts"))
    counters = [e["id"] for e in ev.values() if e["direction"] in ("counters", "mixed") and e["premise_ok"]]
    sc = argument.get("strongest_challenge") or []
    if not sc:
        out.append(_finding("missing_counter_evidence", section="strongest_challenge",
                            explanation="the argument states no strongest challenge"
                                        + (f"; the pack holds counter-evidence {', '.join(counters)}"
                                           if counters else "")))
    elif counters and not any(eid in counters for s in sc for eid in s["evidence"]):
        # The whole section is at fault, not its first sentence: while this
        # stays open the section is withheld (published_argument).
        out.append(_finding("missing_counter_evidence", section="strongest_challenge",
                            argument_quote=sc[0]["text"],
                            explanation=f"the strongest challenge cites none of the pack's counter-evidence "
                                        f"({', '.join(counters)})"))
    return out


def weak_counter_ids(pack: dict) -> List[str]:
    """In-window countering or mixed events that cannot be a premise."""
    return [e["id"] for e in pack.get("evidence") or []
            if e.get("direction") in ("counters", "mixed") and e.get("in_window", True) and not e.get("premise_ok")]


def _passage_texts(pack: dict) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for e in pack.get("evidence") or []:
        for p in e.get("passages") or []:
            # Only passages found exactly in a capture: an invalid passage's
            # quote is text no capture holds.
            if p.get("valid") is True:
                out.setdefault(e["id"], []).extend(t for t in (p.get("quote"), p.get("context")) if t)
    return out


def _plain_forms(text: str) -> List[str]:
    """The forms a quote of ``text`` may match: the text as written, and the
    text with markdown links, escapes and emphasis removed (Part A's
    markdown_view, the same tolerance find_passage gives a passage). Each in
    the verbatim-check form (_nq)."""
    out = [_nq(text)]
    try:
        from app.services.wiley_source_capture import markdown_view
        for keep in (True, False):
            v = _nq(markdown_view(text or "", keep)[0])
            if v not in out:
                out.append(v)
    except Exception:  # noqa: BLE001
        pass
    return out


def passage_quote_found(quote: str, texts: List[str]) -> bool:
    """Whether ``quote`` is in one of ``texts`` word for word. Only markup
    is forgiven: a pinned passage keeps the page's markdown ("[IBM](url)
    unveiled its **Nighthawk**"), and a verifier that quotes the plain words
    ("IBM unveiled its Nighthawk") quotes the same text. Every word must
    still match."""
    qs = [q for q in _plain_forms(quote) if q]
    if not qs:
        return False
    return any(q in form for t in texts or [] for form in _plain_forms(t) for q in qs)


def quote_gate(findings: List[dict], argument: dict, pack: dict) -> Tuple[List[dict], List[dict]]:
    """(kept, discarded) verifier findings. A finding must quote the
    argument verbatim; every type but missing counter-evidence must also
    quote a pinned passage verbatim (markup aside, passage_quote_found).
    Pattern 6.9: a quote that is not there is about text that does not
    exist.

    The verifier's fields are untrusted: a field of the wrong shape (a list
    where one id belongs, a dict for a quote) discards the finding with the
    reason, and never stops the run."""
    stmts = _stmt_index(argument)
    whole = _nq(argument_text(argument))
    texts = _passage_texts(pack)
    all_passages = [t for ts in texts.values() for t in ts]
    ev_ok = {e["id"]: bool(e.get("premise_ok")) for e in pack.get("evidence") or []}
    kept, dropped = [], []
    for raw in findings or []:
        if not isinstance(raw, dict):
            dropped.append(_finding("", source="verifier", dropped=f"a finding that is a {type(raw).__name__}, "
                                                                  "not an object", raw=_shape_note(raw)))
            continue
        bad = {}
        ftype = raw.get("type") if isinstance(raw.get("type"), str) else ""
        sid, why = _scalar_id(raw.get("statement_id"))
        if why:
            bad["statement_id"] = why
        eid, why = _scalar_id(raw.get("evidence_id"))
        if why:
            bad["evidence_id"] = why
        aq_text, why = _text_field(raw.get("argument_quote"))
        if why:
            bad["argument_quote"] = why
        pq_text, why = _text_field(raw.get("passage_quote"))
        if why:
            bad["passage_quote"] = why
        expl = raw.get("explanation")
        expl = expl if isinstance(expl, str) else ("" if expl is None else _shape_note(expl))
        sq = raw.get("suggested_queries")
        sq = [sq] if isinstance(sq, str) else (sq if isinstance(sq, list) else [])
        f = _finding(ftype.strip(), source="verifier", statement_id=sid, argument_quote=aq_text,
                     passage_quote=pq_text, evidence_id=eid, explanation=expl[:1000],
                     suggested_queries=[str(q) for q in sq if isinstance(q, (str, int, float)) and str(q).strip()][:5])
        if bad:
            dropped.append({**f, "dropped": "wrong shape: " + "; ".join(f"{k} {v}" for k, v in sorted(bad.items())),
                            "raw": {k: _shape_note(raw.get(k)) for k in sorted(bad)}})
            continue
        ftype = f["type"]
        if ftype not in FINDING_TYPES:
            dropped.append({**f, "dropped": f"unknown finding type {ftype!r}"})
            continue
        aq = _nq(f["argument_quote"])
        st = stmts.get(f["statement_id"])
        if not aq or aq not in whole:
            dropped.append({**f, "dropped": "argument quote not found verbatim"})
            continue
        if not (st and aq in _nq(st["text"])):
            # The quote must sit inside one statement: re-assign it to the
            # statement that holds it, or drop it (a quote across two
            # statements, or none).
            holders = [s for s in stmts.values() if aq in _nq(s["text"])]
            if not holders:
                dropped.append({**f, "dropped": "argument quote not found verbatim in a single statement"})
                continue
            if f["statement_id"]:
                f["reassigned_from"] = f["statement_id"]
            f["statement_id"] = holders[0]["id"]
        f["section"] = f["statement_id"].split(".")[0]
        st_now = stmts.get(f["statement_id"]) or {}
        own = st_now.get("evidence") or []
        # Weak means the flagged statement itself rests on nothing a passage
        # backs: the named id is one the statement cites and cannot be a
        # premise, or the statement cites no premise_ok id at all. An id the
        # statement does not cite cannot excuse the passage quote.
        weak_target = (f["evidence_id"] in own and f["evidence_id"] in ev_ok and not ev_ok[f["evidence_id"]]) \
            or not any(ev_ok.get(i) for i in own)
        if ftype in ("unsupported_premise", "citation_mismatch") and weak_target:
            # There is no passage to quote; the verified argument quote is
            # enough.
            kept.append(f)
            continue
        if ftype != "missing_counter_evidence" or f["passage_quote"].strip():
            pool = texts.get(f["evidence_id"]) if f["evidence_id"] in texts else all_passages
            if not f["passage_quote"].strip() or not passage_quote_found(f["passage_quote"], pool):
                dropped.append({**f, "dropped": "passage quote not found verbatim in a pinned passage"})
                continue
        if ftype == "missing_counter_evidence":
            f["action"] = "research" if f["suggested_queries"] else "repair"
        kept.append(f)
    return kept, dropped


def apply_repairs(argument: dict, repairs: List[dict], findings: List[dict]) -> Tuple[dict, List[dict]]:
    """Replace or delete only the flagged statements, or any statement of a
    section a finding flagged as a whole; add a statement only to such a
    section. Returns (argument, log)."""
    flagged = {f["statement_id"] for f in findings if f.get("statement_id")}
    open_sections = {f["section"] for f in findings if not f.get("statement_id") and f.get("section")}
    new = {sec: [dict(s) for s in argument.get(sec) or []] for sec in SECTIONS}
    log = []
    for r in repairs or []:
        # The writer's fields are untrusted: a repair of the wrong shape is
        # logged as not applied, with the reason, and the run goes on.
        if not isinstance(r, dict):
            log.append({"applied": False, "why": f"a repair that is a {type(r).__name__}, not an object",
                        "raw": _shape_note(r)})
            continue
        sid, why = _scalar_id(r.get("statement_id"))
        rep = r.get("replacement")
        if why:
            log.append({"applied": False, "why": f"statement_id {why}", "raw": _shape_note(r.get("statement_id"))})
            continue
        if rep is not None and not isinstance(rep, (str, dict)):
            log.append({"statement_id": sid, "applied": False,
                        "why": f"replacement is a {type(rep).__name__}, not a statement", "raw": _shape_note(rep)})
            continue
        if sid:
            if sid not in flagged and sid.split(".")[0] not in open_sections:
                log.append({"statement_id": sid, "applied": False, "why": "statement was not flagged"})
                continue
            sec = sid.split(".")[0]
            # A statement an earlier repair in this list deleted is None.
            idx = next((i for i, s in enumerate(new.get(sec) or []) if s is not None and s["id"] == sid), None)
            if idx is None:
                log.append({"statement_id": sid, "applied": False, "why": "no such statement"})
                continue
            if rep is None:
                new[sec][idx] = None
                log.append({"statement_id": sid, "applied": True, "deleted": True})
                continue
            norm = normalise_argument({sec: [rep]})
            if not norm:
                log.append({"statement_id": sid, "applied": False, "why": "empty replacement"})
                continue
            st = norm[sec][0]
            st["id"] = sid
            new[sec][idx] = st
            log.append({"statement_id": sid, "applied": True})
        else:
            sec = r.get("section") if isinstance(r.get("section"), str) else None
            if sec not in open_sections or not rep:
                log.append({"section": sec, "applied": False, "why": "section was not flagged"})
                continue
            norm = normalise_argument({sec: [rep]})
            if norm:
                st = norm[sec][0]
                # After the next number in use: a deleted statement's id may
                # still be taken by a later one.
                used = [int(x["id"].rsplit(".", 1)[1]) for x in new[sec] if x and x["id"].rsplit(".", 1)[1].isdigit()]
                st["id"] = f"{sec}.{max(used + [0]) + 1}"
                new[sec].append(st)
                log.append({"section": sec, "applied": True, "added": st["id"]})
            else:
                log.append({"section": sec, "applied": False, "why": "empty replacement"})
    out = {sec: [s for s in new[sec] if s] for sec in SECTIONS}
    return out, log


def published_argument(argument: Optional[dict], open_findings: List[dict]) -> Tuple[Optional[dict], List[dict]]:
    """The argument without statements that still carry an open finding."""
    if not argument:
        return None, []
    bad, whole = {}, {}
    for f in open_findings:
        why = f"{f['type']}: {f.get('explanation') or ''}"[:300]
        if f.get("statement_id"):
            bad.setdefault(f["statement_id"], []).append(why)
        elif f.get("type") in SECTION_WITHHOLDING and f.get("section"):
            # The section as a whole is wrong (a strongest challenge that
            # ignores the pack's counter-evidence): none of it is published.
            whole.setdefault(f["section"], []).append(why)
    pub, withheld = {}, []
    for sec in SECTIONS:
        pub[sec] = []
        for s in argument.get(sec) or []:
            if s["id"] in bad or sec in whole:
                withheld.append({"statement_id": s["id"], "text": s["text"],
                                 "findings": bad.get(s["id"], []) + whole.get(sec, [])})
            else:
                pub[sec].append(s)
    return pub, withheld


#: How a stop reason for a controller crash starts (Controller.run).
CRASH_PREFIX = "the controller failed: "

#: Finding types that, raised on a section with no statement id, withhold
#: the whole section.
SECTION_WITHHOLDING = ("missing_counter_evidence",)


def decide_terminal(*, argument: Optional[dict], pack: dict, open_findings: List[dict],
                    stops: List[str], assess_called: bool = True) -> Tuple[str, List[str]]:
    """(terminal state, exact reasons). ``assess_called`` says whether the
    assessment agent was asked at all, so a run that never reached it does
    not blame the agent."""
    reasons: List[str] = []
    blocked = list(pack.get("integrity") or [])
    crashed = any(str(s).startswith(CRASH_PREFIX) for s in stops or [])
    if argument is None:
        if crashed:
            blocked.append("no argument: the controller failed before the argument was checked")
        elif assess_called:
            blocked.append("no argument: the assessment agent returned nothing usable")
        elif not blocked:
            blocked.append("no argument: the run ended before the assessment agent produced one")
    for f in open_findings:
        if f.get("integrity"):
            blocked.append(f"{f['type']} at {f.get('statement_id') or f.get('section')}: {f.get('explanation')}")
    if blocked:
        return "blocked", blocked + [f"stopped: {s}" for s in stops]
    for f in open_findings:
        where = f.get("statement_id") or f.get("section")
        reasons.append(f"open {f['type']} at {where}: {f.get('explanation')}"
                       + (f" (queries not run: {'; '.join(f['suggested_queries'])})"
                          if f.get("suggested_queries") else ""))
    reasons += [f"stopped: {s}" for s in stops]
    # A step that failed or was cut short (link judge, capture,
    # re-extraction, a supplemental search) leaves the pack incomplete.
    reasons += [f"step failed: {s}" for s in pack.get("step_failures") or []]
    # Only links the pack relies on: a held or out-of-window event is not
    # weighed, so its unruled link does not make the run qualified. A
    # candidate and an active link no judge ruled on (``unruled``, the
    # house rule of links_to_decide) both count as undecided.
    undecided = [e["id"] for e in pack.get("evidence") or []
                 if ((e.get("links") or {}).get("candidates") or (e.get("links") or {}).get("unruled"))
                 and not e.get("held") and e.get("in_window", True)]
    if undecided:
        reasons.append(f"{len(undecided)} events carry links nobody ruled on ({', '.join(undecided[:10])}"
                       + (", ..." if len(undecided) > 10 else "") + ")")
    status = (pack.get("coverage") or {}).get("status")
    if not status:
        reasons.append("search coverage was not computed")
    elif status != "executed_with_limits":
        reasons.append(f"search coverage is {status}")
    for eid in weak_counter_ids(pack):
        e = next(x for x in pack.get("evidence") or [] if x["id"] == eid)
        reasons.append(f"countering evidence {eid} cannot be a premise ({_why_not_premise(e)}), so the argument "
                       "could not weigh it")
    if not any(e.get("premise_ok") for e in pack.get("evidence") or []):
        reasons.append("the evidence pack holds no passage-grounded evidence, so no premise is source-backed")
    # A protocol the checker did not pass drove the search: the result can
    # be no better than qualified, with each open issue named in the limits.
    open_issues = [l for l in pack.get("limits") or [] if str(l).startswith("protocol checker: ")]
    if open_issues:
        reasons.append(f"the protocol checker left {len(open_issues)} open issue(s) on the protocol the search "
                       f"ran on (see limits)")
    if reasons:
        return "qualified", reasons
    return "ready", ["no open findings; coverage limits are disclosed"]


# ---------------------------------------------------------------------------
# Budget and recorded calls
# ---------------------------------------------------------------------------

@dataclass
class Budget:
    """Counts against the run's budgets. Each stop check is numbered; a
    runtime stop (a check that found the time spent, or a call cut off by
    its timeout) is recorded with its number, so replay applies the same
    stops at the same checks instead of reading a clock."""
    limits: Dict[str, Any]
    clock: Callable[[], float] = time.monotonic
    model_calls: int = 0
    side_model_calls: int = 0
    tokens: int = 0
    fetches: int = 0
    extracted: int = 0
    started: float = 0.0
    checks: int = 0
    runtime_stops: List[dict] = field(default_factory=list)
    #: Replay only: {check number: recorded runtime stop}. Set, it replaces
    #: the clock and switches off timeouts.
    replay_stops: Optional[Dict[int, str]] = None

    def __post_init__(self):
        self.started = self.clock()

    def stop_reason(self, est_tokens: int = 0) -> Optional[str]:
        self.checks += 1
        if self.model_calls >= int(self.limits["model_calls"]):
            return f"model call budget of {self.limits['model_calls']} spent"
        if self.tokens + est_tokens > int(self.limits["tokens"]):
            return f"token budget of {self.limits['tokens']} would be passed ({self.tokens} used)"
        if self.replay_stops is not None:
            return self.replay_stops.get(self.checks)
        if self.clock() - self.started > float(self.limits["runtime_s"]):
            r = f"runtime budget of {self.limits['runtime_s']} s spent"
            self.runtime_stops.append({"check": self.checks, "reason": r})
            return r
        return None

    def remaining_s(self) -> Optional[float]:
        """Seconds left for one call, or None for no timeout (replay)."""
        if self.replay_stops is not None:
            return None
        return float(self.limits["runtime_s"]) - (self.clock() - self.started)

    def timed_out(self, what: str) -> str:
        r = f"runtime budget of {self.limits['runtime_s']} s spent during {what}"
        self.runtime_stops.append({"check": self.checks, "reason": r, "timeout": what})
        return r

    def snapshot(self) -> dict:
        return {"model_calls": self.model_calls, "side_model_calls": self.side_model_calls,
                "tokens": self.tokens, "fetches": self.fetches, "extracted": self.extracted, "checks": self.checks}

    def side_stop(self) -> Optional[str]:
        """Whether a link-judge run or a re-extraction may start."""
        lim = int(self.limits.get("side_model_calls") or 0)
        if self.side_model_calls >= lim:
            return f"side model call budget of {lim} spent"
        return self.stop_reason()


async def _bounded(v, timeout: Optional[float]):
    """Await ``v`` for at most ``timeout`` seconds (None: no limit). A plain
    value is returned as it is. Raises asyncio.TimeoutError."""
    if not inspect.isawaitable(v):
        return v
    if timeout is None:
        return await v
    return await asyncio.wait_for(v, timeout=max(float(timeout), 0.001))


#: Seconds of the runtime left that capture keeps back: Part A's deadline is
#: set this much earlier than the backstop timeout, so the last fetch and its
#: store write finish before the call would be cancelled.
CAPTURE_MARGIN_S = 15.0


def _accepts(fn, name: str) -> bool:
    """Whether ``fn`` takes the keyword ``name`` (or any keyword)."""
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == name or p.kind == p.VAR_KEYWORD for p in params)


def merge_budget(override: Optional[dict]) -> dict:
    b = json.loads(json.dumps(DEFAULT_BUDGET))
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(b.get(k), dict):
            b[k].update(v)
        else:
            b[k] = v
    # The spec fixes the repair rounds at two; a budget file can lower it only.
    try:
        b["repair_rounds"] = max(0, min(MAX_REPAIR_ROUNDS, int(b.get("repair_rounds"))))
    except (TypeError, ValueError):
        b["repair_rounds"] = MAX_REPAIR_ROUNDS
    return b


class RecordedCaller:
    """Model calls served from a stored run, in order, per agent. Replay
    uses it; it never touches the network."""

    def __init__(self, calls: List[dict]):
        self.queue: Dict[str, List[dict]] = {}
        for c in calls or []:
            self.queue.setdefault(c.get("agent"), []).append(c)

    async def __call__(self, agent: str, payload: dict) -> dict:
        q = self.queue.get(agent) or []
        if not q:
            return {"parsed": None, "raw": None, "error": "replay: no recorded response", "model": None}
        c = q.pop(0)
        return {"parsed": c.get("parsed"), "raw": c.get("response_raw"), "error": c.get("error"),
                "model": c.get("model"), "prompt_version": c.get("prompt_version"),
                "prompt_sha256": c.get("prompt_sha256"), "stop": c.get("stop"),
                # A recorded JSON retry counts as two calls in replay too.
                "retried": c.get("retried"), "first_raw": c.get("first_response_raw"),
                "retry_message": c.get("retry_message")}


# ---------------------------------------------------------------------------
# Dependencies (real ones at the bottom of the module)
# ---------------------------------------------------------------------------

@dataclass
class Deps:
    store: Any
    protocols: Callable[[], dict]
    build_protocol: Callable[..., Any]
    research: Callable[..., Any]
    events: Callable[[str], List[dict]]
    capture: Callable[..., Any]
    capture_text: Callable[[dict], Optional[str]]
    extract: Callable[..., Any]
    judge_links: Callable[..., Any]
    call_model: Callable[[str, dict], Any]
    write_publication: Callable[[str, str, dict], Any]
    usage: Callable[[datetime, datetime], Any]
    revision: Callable[[], dict]
    prompt_info: Callable[[str], dict]
    clock: Callable[[], float] = time.monotonic
    usage_wait_s: float = 0.0
    # The topic assessment's own limits (forecast_assessment_service.
    # latest_assessment_limits): what it left out, judge errors, baseline.
    assessment_limits: Optional[Callable[[str], List[str]]] = None
    # Why an analyst lock covers a scenario's publication record (topic,
    # record key), or None. Read before any paid step, so a locked scenario
    # is not researched and assessed only for the write to be refused.
    locked: Optional[Callable[[str, str], Any]] = None


# ---------------------------------------------------------------------------
# The bounded check-and-repair loop on one pack (shared by run and replay)
# ---------------------------------------------------------------------------

@dataclass
class PackOutcome:
    argument: Optional[dict]
    findings: List[dict]
    discarded: List[dict]
    rounds: List[dict]
    calls: List[dict]
    stops: List[str]
    needs_research: List[dict]
    rounds_used: int


def _model_passage(p: dict) -> dict:
    """A passage as the writer and the verifier see it. An invalid one (not
    found in its capture, or failing the passage check) carries no quote: its
    text may be the extractor's own and must not pass as source text."""
    if p.get("valid"):
        return {"pid": p["pid"], "quote": p["quote"], "context": p["context"], "valid": True}
    return {"pid": p["pid"], "valid": False, "problem": p.get("problem")}


# Characters of passage text (quote plus context) the writer and the
# verifier are sent per scenario. Past it, passages keep their quote and
# lose their context, then are listed by id only; every omission is counted
# in the view's stats and stated to the writer. WILEY_WRITER_PASSAGE_CHARS
# overrides it.
WRITER_PASSAGE_CHARS = int(os.getenv("WILEY_WRITER_PASSAGE_CHARS", "200000"))
_ITEM_KEYS = ("id", "statement", "event_date", "date_basis", "event_state", "direction",
              "grounding", "premise_ok", "held", "in_window", "sources")


# Tokens the writer view may take of the model context. The brief, the
# instructions and the reply need the rest. WILEY_WRITER_VIEW_TOKENS overrides.
WRITER_VIEW_TOKENS = int(os.getenv("WILEY_WRITER_VIEW_TOKENS", str(max(20000, MODEL_CONTEXT_TOKENS - 30000))))


def writer_view(pack: dict, token_budget: Optional[int] = None) -> Tuple[List[dict], dict]:
    """The pack as the writer and the verifier see it, bounded and
    deterministic (20 Oct 2026: the pilot scenario's pack, 855 items with
    every passage, came to 473,559 tokens against a 160,000 cap; 660 of the
    items were reports whose link to the scenario a judge had rejected).

    - A report whose link is rejected is not evidence for the scenario and
      is not sent; the count is stated. The pack keeps it for the audit, and
      the preflight still refuses an argument that cites it.
    - Premise-grade items (passage-grounded, not held, in the window) come
      first, newest first; held and out-of-window items follow with their
      statement only, as context.
    - Passages are sent in that order until WRITER_PASSAGE_CHARS is spent;
      then the quote only; then none, with the number omitted on the item.
    - The view then fits ``token_budget`` (default WRITER_VIEW_TOKENS), in
      this order, each step only as far as needed and every cut counted:
      passage contexts dropped; passages dropped from the oldest premise
      items; the oldest context items dropped; the oldest premise items
      dropped. (20 Oct 2026: a 525-event scenario came to 218,414 tokens
      under the character cap alone and the run stopped instead of
      trimming.)
    Returns (items, stats)."""
    budget = WRITER_VIEW_TOKENS if token_budget is None else int(token_budget)
    items_all = list(pack.get("evidence") or [])
    rejected = [e for e in items_all if e.get("direction") == "rejected"]
    rest = [e for e in items_all if e.get("direction") != "rejected"]
    premise = [e for e in rest if e.get("premise_ok")]
    context = [e for e in rest if not e.get("premise_ok")]
    key = lambda e: (str(e.get("event_date") or ""), str(e.get("id")))  # noqa: E731
    premise.sort(key=key, reverse=True)
    context.sort(key=key, reverse=True)
    spent = 0
    stats = {"items_sent": 0, "rejected_omitted": len(rejected), "premise_items": len(premise),
             "context_items": len(context), "passage_chars_cap": WRITER_PASSAGE_CHARS,
             "token_budget": budget, "trim": []}
    p_out, c_out = [], []
    for e in premise:
        item = {k: e.get(k) for k in _ITEM_KEYS}
        sent, omitted = [], 0
        for p in e.get("passages") or []:
            mp = _model_passage(p)
            if not mp.get("valid"):
                sent.append(mp)
                continue
            full = len(mp.get("quote") or "") + len(mp.get("context") or "")
            if spent + full <= WRITER_PASSAGE_CHARS:
                spent += full
                sent.append(mp)
            elif spent + len(mp.get("quote") or "") <= WRITER_PASSAGE_CHARS:
                spent += len(mp.get("quote") or "")
                sent.append({"pid": mp["pid"], "quote": mp["quote"], "valid": True, "context_omitted": True})
            else:
                omitted += 1
        item["passages"] = sent
        if omitted:
            item["passages_omitted"] = omitted
        p_out.append(item)
    for e in context:
        item = {k: e.get(k) for k in _ITEM_KEYS}
        # An invalid passage keeps its marker (never its quote); valid
        # passages of a context item are listed by count only.
        item["passages"] = [_model_passage(p) for p in e.get("passages") or [] if not p.get("valid")]
        n = len([p for p in e.get("passages") or [] if p.get("valid")])
        if n:
            item["passages_omitted"] = n
        c_out.append(item)

    # Fit the token budget. Per-item estimates summed, so the trim is linear.
    est = {id(it): tokens_estimate(canonical_json(it)) for it in p_out + c_out}
    total = sum(est.values())

    def _refresh(it):
        nonlocal total
        total -= est[id(it)]
        est[id(it)] = tokens_estimate(canonical_json(it))
        total += est[id(it)]

    if total > budget:
        n = 0
        for it in p_out:
            for mp in it["passages"]:
                if mp.get("valid") and mp.get("context"):
                    mp.pop("context", None)
                    mp["context_omitted"] = True
                    n += 1
            _refresh(it)
        stats["trim"].append({"step": "contexts_dropped", "passages": n})
    if total > budget:
        n = 0
        for it in reversed(p_out):
            if total <= budget:
                break
            valid = [mp for mp in it["passages"] if mp.get("valid")]
            if valid:
                it["passages"] = [mp for mp in it["passages"] if not mp.get("valid")]
                it["passages_omitted"] = int(it.get("passages_omitted") or 0) + len(valid)
                n += len(valid)
                _refresh(it)
        stats["trim"].append({"step": "passages_dropped_oldest_first", "passages": n})
    if total > budget:
        n = 0
        while c_out and total > budget:
            it = c_out.pop()
            total -= est[id(it)]
            n += 1
        stats["trim"].append({"step": "context_items_dropped_oldest_first", "items": n})
        stats["context_omitted"] = n
    if total > budget:
        n = 0
        while len(p_out) > 1 and total > budget:
            it = p_out.pop()
            total -= est[id(it)]
            n += 1
        stats["trim"].append({"step": "premise_items_dropped_oldest_first", "items": n})
        stats["premise_omitted"] = n
    out = p_out + c_out
    stats["passages_full"] = sum(1 for it in p_out for mp in it["passages"]
                                 if mp.get("valid") and mp.get("context"))
    stats["passages_quote_only"] = sum(1 for it in p_out for mp in it["passages"]
                                       if mp.get("valid") and mp.get("context_omitted"))
    stats["passages_omitted"] = sum(int(it.get("passages_omitted") or 0) for it in out)
    stats["items_sent"] = len(out)
    stats["passage_chars_sent"] = sum(len(mp.get("quote") or "") + len(mp.get("context") or "")
                                      for it in p_out for mp in it["passages"] if mp.get("valid"))
    stats["tokens_est"] = total
    return out, stats


_PAYLOAD_HEADROOM_TOKENS = 10000


def _view_budget(*parts) -> int:
    """Tokens left for the evidence view once the payload's other parts
    (brief, argument, findings) and a headroom are taken from the cap."""
    used = sum(tokens_estimate(canonical_json(x)) for x in parts if x is not None)
    return max(5000, min(WRITER_VIEW_TOKENS, MODEL_CONTEXT_TOKENS - used - _PAYLOAD_HEADROOM_TOKENS))


def _evidence_for_model(pack: dict, *parts) -> List[dict]:
    """The bounded writer view (writer_view) as a list, fitted to what the
    payload's other ``parts`` leave of the context cap."""
    return writer_view(pack, token_budget=_view_budget(*parts) if parts else None)[0]


_EVENT_LINE = re.compile(r"^(E\d+)(?=[:'])")
_HOLD_IDS_SHOWN = 40


def writer_limits(limits: list) -> list:
    """The pack's limits as the writer sees them: a line about one event
    ("E2729: a report absorbed it was kept as data, not as evidence
    (joined_live)") is grouped with its like under one line with the count
    and the first ids; every other line stays as written. The pack keeps the
    full list for the audit. (20 Oct 2026: a 525-event scenario carried
    1,952 such lines, 100,658 tokens, and the writer call could not run.)"""
    groups: Dict[str, list] = {}
    order: list = []
    out = []
    for line in limits or []:
        text = str(line)
        m = _EVENT_LINE.match(text)
        if not m:
            out.append(line)
            continue
        # The id, other ids and the source URL make each line unique; the
        # wording is what groups them.
        rest = re.sub(r"\s+[—-]+\s+https?://\S+\s*$", "", text[m.end():])
        rest = re.sub(r"https?://\S+", "<url>", rest)
        rest = re.sub(r"\bE\d+\b", "E_", rest)
        if rest not in groups:
            groups[rest] = []
            order.append(rest)
        groups[rest].append(m.group(1))
    for rest in order:
        ids = groups[rest]
        shown = ", ".join(ids[:_HOLD_IDS_SHOWN]) + (f" and {len(ids) - _HOLD_IDS_SHOWN} more" if len(ids) > _HOLD_IDS_SHOWN else "")
        out.append(f"{len(ids)} events{rest} [{shown}]")
    return out


def writer_holds(holds: list) -> list:
    """The pack's holds grouped by reason with the count and the first ids."""
    groups: Dict[str, list] = {}
    order: list = []
    for h in holds or []:
        if not isinstance(h, dict):
            continue
        reason = str(h.get("reason") or "held")
        if reason not in groups:
            groups[reason] = []
            order.append(reason)
        groups[reason].append(str(h.get("id")))
    return [{"reason": r, "events": len(groups[r]),
             "ids": groups[r][:_HOLD_IDS_SHOWN],
             **({"more": len(groups[r]) - _HOLD_IDS_SHOWN} if len(groups[r]) > _HOLD_IDS_SHOWN else {})}
            for r in order]


def _pack_brief(pack: dict) -> dict:
    return {"topic": pack.get("topic"), "scenario_name": pack.get("scenario_name"),
            "claim": (pack.get("protocol") or {}).get("claim"),
            "components": (pack.get("protocol") or {}).get("components"),
            # The protocol writer's alternative explanations, each with what a
            # report would show if it were true: the argument weighs them.
            "alternatives": (pack.get("protocol") or {}).get("alternatives") or [],
            "window": pack.get("window"), "counts": pack.get("counts"),
            "limits": writer_limits(pack.get("limits") or []),
            "lanes": pack.get("lanes"), "coverage": pack.get("coverage"),
            "holds": writer_holds(pack.get("holds") or [])}


async def _call(deps: Deps, budget: Budget, calls: List[dict], agent: str, purpose: str,
                payload: dict) -> Tuple[Optional[dict], Optional[str]]:
    """One recorded model call under the budget. (parsed, stop reason)."""
    user = canonical_json(payload)
    est = tokens_estimate(user)
    if est > MODEL_CONTEXT_TOKENS:
        return None, (f"{agent} {purpose} payload is about {est:,} tokens, over the model context cap of "
                      f"{MODEL_CONTEXT_TOKENS:,}; the scenario needs a smaller pack (fewer passages or events)")
    stop = budget.stop_reason(est)
    if stop:
        return None, stop
    t0, started = time.monotonic(), _now()
    try:
        res = await _bounded(deps.call_model(agent, payload), budget.remaining_s()) or {}
    except asyncio.TimeoutError:
        res = {"parsed": None, "raw": None, "error": "timed out",
               "stop": budget.timed_out(f"the {agent} {purpose} call")}
    except Exception as e:  # noqa: BLE001
        res = {"parsed": None, "raw": None, "error": f"{type(e).__name__}: {e}"[:500]}
    # A reply that was not valid JSON was asked for again: that is a second
    # call, and both replies and the retry prompt go on the record.
    retried = bool(res.get("retried"))
    budget.model_calls += 2 if retried else 1
    tok = tokens_estimate(user, res.get("raw") or "")
    if retried:
        tok += tokens_estimate(user, res.get("first_raw") or "", res.get("retry_message") or "")
    budget.tokens += tok
    rec = {"seq": len(calls) + 1, "agent": agent, "purpose": purpose, "model": res.get("model"),
           "prompt_version": res.get("prompt_version"), "prompt_sha256": res.get("prompt_sha256"),
           "user_message": user, "response_raw": res.get("raw"), "parsed": res.get("parsed"),
           "error": res.get("error"), "stop": res.get("stop"), "started_at": _iso(started),
           "finished_at": _iso(_now()), "latency_ms": int((time.monotonic() - t0) * 1000),
           "tokens_est": tok}
    if retried:
        rec.update({"retried": True, "model_calls": 2, "first_response_raw": res.get("first_raw"),
                    "retry_message": res.get("retry_message")})
    calls.append(rec)
    if res.get("stop"):
        return None, res["stop"]
    if res.get("error"):
        # The provider's error text goes on the record's reasons, not only
        # the call log, so the run says why it stopped and can be retried.
        return None, f"{agent} {purpose} call failed: {str(res['error'])[:300]}"
    parsed = res.get("parsed")
    return (parsed if isinstance(parsed, dict) else None), None


def _verify_payload(argument: dict, pack: dict) -> dict:
    brief = _pack_brief(pack)
    return {"scenario": brief, "argument": argument, "evidence": _evidence_for_model(pack, brief, argument),
            "finding_types": list(FINDING_TYPES)}


async def _check(deps, budget, calls, argument, pack, stops) -> Tuple[List[dict], List[dict], bool]:
    """Preflight plus a fresh verifier call. (findings, discarded, verified)."""
    found = preflight(argument, pack)
    parsed, stop = await _call(deps, budget, calls, VERIFIER_AGENT, "verify", _verify_payload(argument, pack))
    if stop:
        stops.append(f"verifier not run: {stop}")
        return found, [], False
    if parsed is None:
        stops.append("verifier returned nothing usable")
        return found, [], False
    if "findings" not in parsed:
        # No findings key at all: the check did not happen (a reply such as
        # {"note": "looks fine"} must not count as a clean verification).
        stops.append("verifier reply carried no 'findings' key")
        return found, [{"dropped": "the verifier's reply had no findings key", "raw": _shape_note(parsed)}], False
    raw = parsed.get("findings")
    if isinstance(raw, dict):
        raw = [raw]
    if raw is not None and not isinstance(raw, list):
        # Not a list of findings: the check did not happen.
        stops.append(f"verifier returned findings as a {type(raw).__name__}, not a list")
        return found, [{"dropped": "the verifier's findings were not a list", "raw": _shape_note(raw)}], False
    kept, dropped = quote_gate(raw or [], argument, pack)
    return found + kept, dropped, True


def _unverified() -> dict:
    """Stands for a verifier that did not answer. Nothing can repair it, and
    an unchecked argument is never published."""
    return _finding("unsupported_premise", source="controller", section="what_changed", integrity=True,
                    action="none", explanation="the argument was not checked by the verifier")


async def assess_pack(deps: Deps, budget: Budget, pack: dict, *, rounds_used: int,
                      allow_research: bool, calls: Optional[List[dict]] = None,
                      stops: Optional[List[str]] = None) -> PackOutcome:
    """Argument, check, and at most ``repair_rounds`` rounds of repair. Stops
    early to hand back research requests when a supplemental search is
    allowed. Never waits on a person.

    ``calls`` and ``stops``, when given, are the caller's lists and are
    filled as the loop goes, so a crash midway still leaves every model call
    made on the record."""
    calls = calls if calls is not None else []
    stops = stops if stops is not None else []
    rounds: List[dict] = []
    brief = _pack_brief(pack)
    view_items, view_stats = writer_view(pack, token_budget=_view_budget(brief))
    parsed, stop = await _call(deps, budget, calls, ASSESSMENT_AGENT, "assess", {
        "mode": "assess", "scenario": brief, "evidence": view_items, "evidence_view": view_stats})
    if stop:
        stops.append(f"assessment not run: {stop}")
    argument = normalise_argument(parsed)
    if argument is None:
        return PackOutcome(None, [], [], rounds, calls, stops, [], rounds_used)
    findings, discarded, verified = await _check(deps, budget, calls, argument, pack, stops)
    rounds.append({"round": rounds_used, "step": "assess", "findings": findings, "discarded": discarded,
                   "verified": verified})
    if not verified:
        findings = findings + [_unverified()]
    limit = int(budget.limits["repair_rounds"])
    while findings and rounds_used < limit:
        research = [f for f in findings if f.get("action") == "research"]
        if research and allow_research:
            return PackOutcome(argument, findings, discarded, rounds, calls, stops, research, rounds_used)
        fixable = [f for f in findings if f.get("action") == "repair"]
        if not fixable:
            break
        brief = _pack_brief(pack)
        fix_list = [{k: f.get(k) for k in ("type", "statement_id", "section", "argument_quote",
                                            "passage_quote", "evidence_id", "explanation")}
                    for f in fixable]
        payload = {
            "mode": "repair", "scenario": brief, "argument": argument, "findings": fix_list,
            "evidence": _evidence_for_model(pack, brief, argument, fix_list)}
        # A repair is worth starting only when its re-check can run too: an
        # unchecked repair is never published, so it would turn a qualified
        # run into a blocked one. Room for both calls and both prompts, or
        # stop on the last verified argument.
        stop = budget.stop_reason(tokens_estimate(canonical_json(payload))
                                  + tokens_estimate(canonical_json(_verify_payload(argument, pack))))
        limit_calls = int(budget.limits["model_calls"])
        if not stop and budget.model_calls + 2 > limit_calls:
            stop = (f"no room for a repair and its re-check ({budget.model_calls} of {limit_calls} model calls "
                    "used)")
        if stop:
            stops.append(f"repair not run: {stop}")
            break
        rounds_used += 1
        parsed, stop = await _call(deps, budget, calls, ASSESSMENT_AGENT, "repair", payload)
        if stop or parsed is None:
            stops.append(f"repair round {rounds_used}: " + (stop or "the assessment agent returned nothing"))
            break
        reps = parsed.get("repairs")
        if isinstance(reps, dict):
            reps = [reps]
        if reps is not None and not isinstance(reps, list):
            # Nothing to apply: the argument is the one last verified.
            stops.append(f"repair round {rounds_used}: the repairs came as a {type(reps).__name__}, not a list")
            rounds.append({"round": rounds_used, "step": "repair", "repairs": [
                {"applied": False, "why": "repairs were not a list", "raw": _shape_note(reps)}],
                "findings": findings, "discarded": discarded, "verified": verified})
            break
        argument, log = apply_repairs(argument, reps or [], fixable)
        findings, discarded, verified = await _check(deps, budget, calls, argument, pack, stops)
        if not verified:
            findings = findings + [_unverified()]
        rounds.append({"round": rounds_used, "step": "repair", "repairs": log, "findings": findings,
                       "discarded": discarded, "verified": verified})
    if findings and rounds_used >= limit:
        stops.append(f"repair rounds used up ({limit})")
    return PackOutcome(argument, findings, discarded, rounds, calls, stops, [], rounds_used)


# ---------------------------------------------------------------------------
# The controller
# ---------------------------------------------------------------------------

def _find_protocol(protocols: dict, topic: str, scenario: str) -> Optional[dict]:
    scen = (protocols or {}).get(topic) or {}
    low = (scenario or "").strip().lower()
    for name, p in scen.items():
        if name.strip().lower() == low or str(p.get("scenario_key") or "").lower() == low:
            return {**p, "scenario_name": p.get("scenario_name") or name}
    return None


def _protocol_brief(p: dict) -> dict:
    return {"version": p.get("version"), "protocol_id": p.get("protocol_id"), "claim": p.get("claim"),
            "population": p.get("population"), "components": p.get("components"),
            "conditions": [{k: c.get(k) for k in ("id", "intent", "text", "queries")}
                           for c in p.get("conditions") or []],
            "discovery": [{k: c.get(k) for k in ("id", "text", "queries")}
                          for c in p.get("discovery") or [] if isinstance(c, dict)],
            "alternatives": [{k: a.get(k) for k in ("explanation", "would_show")}
                             for a in p.get("alternatives") or [] if isinstance(a, dict)],
            "outcome_vs_milestone": p.get("outcome_vs_milestone")}


def _event_input(e: dict, captures: Dict[str, dict], capture_text: Callable[[dict], Optional[str]],
                 text_cache: Dict[Any, Optional[str]]) -> dict:
    """One event as a recorded pack input, with each passage's pinned excerpt
    cut from its capture (None when the quote is not there exactly).

    Captures are append-only, so the URI's newest capture may hold newer
    text than the one a passage was cut from. A passage is read against the
    capture it names (capture_id), and when it records the text's hash
    (capture_hash) the text read must have that hash. A passage that names
    neither cannot be tied to any text and is not valid."""
    ret = _jsonish(e.get("retrieval"), {}) or {}
    sc = ret.get("source_check") if isinstance(ret.get("source_check"), dict) else {}
    passages = []
    # Every passage is read: build_evidence_pack keeps at most
    # MAX_PASSAGES_PER_EVENT, valid ones first, and counts what it drops.
    for p in ret.get("passages") or []:
        if not isinstance(p, dict) or not p.get("quote"):
            continue
        cid, phash = p.get("capture_id"), p.get("capture_hash")
        base = {"uri": p.get("uri"), "capture_id": cid, "quote": p["quote"]}
        # Part A's passage check and the event wording it was checked against.
        for k in ("check", "event_text_hash"):
            if k in p:
                base[k] = p[k]
        if cid is None and not phash:
            passages.append({**base, "start": p.get("start"), "end": p.get("end"), "excerpt": None,
                             "problem": "passage names no capture (no capture_id or capture_hash)"})
            continue
        cap = captures.get(p.get("uri")) or {}
        if cid is not None and str(cap.get("id")) != str(cid):
            cap = {"id": cid, "uri": p.get("uri")}
        key = (p.get("uri"), str(cap.get("id")))
        if key not in text_cache:
            try:
                text_cache[key] = capture_text(cap) if cap else None
            except Exception as ex:  # noqa: BLE001
                logger.warning("assessment: capture text not read for %s: %s", p.get("uri"), ex)
                text_cache[key] = None
        text = text_cache[key]
        problem = None
        if text and phash and hashlib.sha256(text.encode("utf-8")).hexdigest() != phash:
            text, problem = None, "the capture text read is not the text the passage was cut from (hash differs)"
        ex = excerpt_for(text, p["quote"], p.get("start"), p.get("end"))
        passages.append({**base,
                         "start": ex["start"] if ex else p.get("start"), "end": ex["end"] if ex else p.get("end"),
                         "excerpt": ex,
                         "problem": None if ex else (problem or ("no capture text" if not text else
                                                                 "quote not found exactly in capture"))})
    return {"id": e.get("id"), "actor": e.get("actor"), "action": e.get("action"), "subject": e.get("subject"),
            "magnitude_value": e.get("magnitude_value"), "magnitude_unit": e.get("magnitude_unit"),
            "event_date": str(e.get("event_date")) if e.get("event_date") else None,
            "date_basis": e.get("date_basis"), "event_state": e.get("event_state"),
            "source_urls": list(_jsonish(e.get("source_urls"), []) or []),
            "scenario_relevance": _jsonish(e.get("scenario_relevance"), []) or [],
            "requires_review": bool(e.get("requires_review")), "merged_into": e.get("merged_into"),
            "include_in_deck": e.get("include_in_deck"), "grounding": ret.get("grounding"),
            "origin": e.get("origin"), "hand_fields": _explicit_hand_fields_of(e),
            "folded": _folded_of(e),
            "source_check_verdict": (sc or {}).get("verdict") or (sc or {}).get("relation"),
            "run_id": ret.get("run_id"), "text_hash": _row_text_hash(e), "passages": passages}


#: Fields that make up an event's wording (wiley_event_extraction._TEXT_FIELDS).
_TEXT_FIELDS = frozenset({"actor", "action", "subject", "magnitude_value", "magnitude_unit", "event_date",
                          "event_state"})


def _folded_of(e: dict) -> List[dict]:
    """Reports folded into the row as data (a same-key report with another
    figure, or one Jev matched to it), recorded on the pack input so the
    pack, the writer and the verifier see them (review 5, 19 Oct 2026)."""
    try:
        from app.services.wiley_event_extraction import folded_reports
        return [{k: fr.get(k) for k in ("kind", "why", "source_urls", "fate", "text")}
                for fr in (folded_reports(e) or []) if isinstance(fr, dict)]
    except Exception:  # noqa: BLE001
        return []


def _explicit_hand_fields_of(e: dict) -> List[str]:
    """Only the fields the editor recorded as hand-set. A review note alone
    ("claude: …", "hand …") is not a text edit, so it must not switch off
    the wording-hash check on the row's passages (review 4, 19 Oct 2026)."""
    try:
        from app.services.wiley_event_extraction import _explicit_hand_fields
        return sorted(str(x) for x in _explicit_hand_fields(e) or [])
    except Exception:  # noqa: BLE001
        return []


def _row_text_hash(e: dict) -> Optional[str]:
    """The row's current event_text_hash, which a passage's check must match."""
    try:
        from app.services.wiley_event_extraction import event_text_hash
        return event_text_hash(e)
    except Exception:  # noqa: BLE001
        return None


def select_events(rows: List[dict], scenario_name: str, run_ids) -> List[dict]:
    """The event rows a scenario's pack reads: rows with any link to the
    scenario or written by one of the run's research runs, plus the
    survivors of those that were merged, to the end of each merge chain.
    Shared by the run and the
    freshness check, so both read the same rows."""
    run_ids = set(run_ids or [])

    def relevant(e):
        ret = _jsonish(e.get("retrieval"), {}) or {}
        lk = _links_for(e.get("scenario_relevance"), scenario_name)
        return bool(lk["active"] or lk["rejected"] or lk["candidates"]) or ret.get("run_id") in run_ids

    by_id = {int(e["id"]): e for e in rows or [] if e.get("id") is not None}
    keep = {i for i, e in by_id.items() if relevant(e)}
    # Follow each merge chain to its end (A -> B -> C keeps C too).
    todo = list(keep)
    while todo:
        e = by_id.get(todo.pop())
        nxt = int(e["merged_into"]) if e and e.get("merged_into") else None
        if nxt is not None and nxt not in keep:
            keep.add(nxt)
            todo.append(nxt)
    return [by_id[i] for i in sorted(keep) if i in by_id]


class Controller:
    def __init__(self, cadence: str, period_label: str, topic: str, scenario: str, *, deps: Deps,
                 budget: Optional[dict] = None):
        self.cadence, self.period_label, self.topic, self.scenario = cadence, period_label, topic, scenario
        self.deps = deps
        self.budget = Budget(merge_budget(budget), clock=deps.clock)
        self.research_runs: List[dict] = []
        # Model work outside the assessment loop: re-extraction and the link
        # judge. Recorded per call; replay does not need them, because the
        # pack is rebuilt from the recorded inputs they produced.
        self.side_calls: List[dict] = []
        self.rounds_used = 0
        self.started_at = _now()
        self.frozen: Optional[dict] = None
        # The run row not yet closed (row id, pack, hash), and the protocol
        # found, so a crash still ends in a closed, blocked row.
        self._open: Optional[tuple] = None
        # The open row's last assessed outcome, already stored by
        # record_progress before a supplemental search. A crash before the
        # next row is written finishes the open row with it, not with nothing.
        self._open_outcome: Optional[PackOutcome] = None
        self._protocol_seen: Optional[dict] = None
        # Why a blocked result may be retried by the next build on its own:
        # outages, failed research, crashes, failed model calls. Never a
        # budget stop or an integrity finding (those need a change first).
        self.retry_causes: List[str] = []
        # Articles already re-extracted in this run: a second pass would
        # read the same capture text again.
        self._reextracted: set = set()
        # Rows already sent to the link judge in this run (side_calls
        # records each call's row ids).
        self._ruled_asked: set = set()
        # Steps that failed or were cut short. Each becomes a qualified
        # reason through the pack (decide_terminal).
        self.step_failures: List[str] = []
        # The current pack's model calls and stops, filled as they happen,
        # so a crash still stores the calls already paid for.
        self._live_calls: List[dict] = []
        self._live_stops: List[str] = []
        # One capture budget for every capture call of this run, and the
        # run's start for Part A's "this route already failed" rule.
        self._since = self.started_at.isoformat()
        self._cap_budget = None

    # -- steps
    async def _protocol(self) -> Tuple[Optional[dict], List[str]]:
        notes: List[str] = []
        p = _find_protocol(await _maybe_await(self.deps.protocols()), self.topic, self.scenario)
        if p is None:
            notes.append("no protocol on record; the protocol writer and checker were run")
            try:
                await _maybe_await(self.deps.build_protocol(self.topic))
            except Exception as e:  # noqa: BLE001
                notes.append(f"protocol build failed: {e}"[:300])
                self.retry_causes.append(f"protocol build failed: {type(e).__name__}"[:200])
            p = _find_protocol(await _maybe_await(self.deps.protocols()), self.topic, self.scenario)
        if p is not None and (p.get("stale_prompt") or
                              (((p.get("check_result") or {}) if isinstance(p.get("check_result"), dict) else {})
                               .get("verdict") == "failed")):
            # The protocol was written by an older prompt, or its checker
            # failed it: rewrite and recheck before researching on it.
            why = "written by an older prompt" if p.get("stale_prompt") else "failed its check"
            notes.append(f"protocol {why}; the protocol writer and checker were run again")
            try:
                await _maybe_await(self.deps.build_protocol(self.topic))
                p = _find_protocol(await _maybe_await(self.deps.protocols()), self.topic, self.scenario) or p
            except Exception as e:  # noqa: BLE001
                notes.append(f"protocol rebuild failed: {e}"[:300])
                self.retry_causes.append(f"protocol rebuild failed: {type(e).__name__}"[:200])
        if p is not None:
            try:
                from app.services.wiley_evidence_search import protocol_problems
                for s in protocol_problems(p):
                    notes.append(f"protocol: {s}")
            except Exception:  # noqa: BLE001
                pass
            verdict = ((p.get("check_result") or {}) if isinstance(p.get("check_result"), dict) else {}).get("verdict")
            if verdict and verdict != "pass":
                # Each open issue is a limit on the run (the pack's limits
                # make the result qualified, never ready), named in full.
                notes.append(f"protocol checker verdict: {verdict}")
                try:
                    from app.services.wiley_evidence_search import checker_issues
                    notes.extend(checker_issues(p))
                except Exception:  # noqa: BLE001
                    pass
        return p, notes

    async def _research(self, protocol: dict, lane_budget: dict, kind: str) -> dict:
        run_id = uuid.uuid4().hex
        # The controller owns the research call's fetch budget, so its spend
        # is still read after a timeout or an exception.
        holder = None
        if isinstance(lane_budget, dict) and "_capture_fetches" in lane_budget:
            try:
                from app.services.wiley_source_capture import CaptureBudget
                holder = CaptureBudget(fetches=max(0, int(lane_budget.get("_capture_fetches") or 0)),
                                       since=self._since)
                lane_budget = {**lane_budget, "_capture_budget": holder}
            except Exception:  # noqa: BLE001
                holder = None
        try:
            res = await _bounded(self.deps.research(self.topic, protocol, lane_budget, run_id),
                                 self.budget.remaining_s()) or {}
        except asyncio.TimeoutError:
            # A lane cut off by the clock is a lane not run: the pack's
            # integrity list carries it (lane_integrity).
            res = {"error": self.budget.timed_out(f"the {kind} research")}
        except Exception as e:  # noqa: BLE001
            logger.exception("assessment: research failed")
            res = {"error": f"{type(e).__name__}: {e}"[:500]}
        res = {**res, "run_id": res.get("run_id") or run_id, "kind": kind}
        rid = res["run_id"]
        if kind != "main":
            # Only the main run's failures are integrity failures: a failed
            # supplemental search leaves the pack as it was, with a reason.
            if res.get("error"):
                self.step_failures.append(f"supplemental search {rid} failed: {res['error']}"[:400])
            if res.get("jev_outage"):
                self.step_failures.append(f"supplemental search {rid}: Jev screening outage")
        summary = res.get("summary") if isinstance(res.get("summary"), dict) else {}
        lj = summary.get("link_judge") if isinstance(summary.get("link_judge"), dict) else {}
        if lj.get("error"):
            self.step_failures.append(f"research run {rid}: link judge failed on its new events: {lj['error']}"[:400])
        handed = summary.get("handed_to_extraction") if isinstance(summary.get("handed_to_extraction"), dict) else {}
        batches = [b for t in handed.values() if isinstance(t, dict) for b in t.get("batches") or []
                   if isinstance(b, dict)]
        failed = [b for b in batches if b.get("status") == "failed"]
        if failed:
            self.step_failures.append(f"research run {rid}: {len(failed)} of {len(batches)} extraction batches "
                                      f"failed ({failed[0].get('error') or 'no error text'})"[:400])
        # Model work research did inside the call: extraction batches and
        # link-judge runs.
        self.budget.side_model_calls += len(batches) + _judge_calls(lj)
        # Pages fetched while research read its hits count against the
        # run's fetch budget, as _capture's do.
        try:
            # The shared budget's spend, or what the call reported if it
            # used its own; the larger, so nothing is counted twice or lost.
            used = max(int(getattr(holder, "used", 0) or 0), int(res.get("fetches_used") or 0))
            self.budget.fetches += max(0, int(used or 0))
            res["fetches_used"] = max(0, int(used or 0))
        except (TypeError, ValueError):
            pass
        self.research_runs.append(res)
        return res

    async def _pack_inputs(self, protocol: dict, notes: List[str]) -> dict:
        """Gather, capture, re-extract where a passage is missing, and record
        the inputs the pack is projected from."""
        name = protocol["scenario_name"]
        run_ids = {r["run_id"] for r in self.research_runs}
        rows = [r for r in await _maybe_await(self.deps.events(self.topic)) or []]
        chosen = select_events(rows, name, run_ids)
        uris = sorted({u for e in chosen for u in (_jsonish(e.get("source_urls"), []) or [])}
                      | {u for r in self.research_runs for u in r.get("admitted_uris") or []})
        captures = await self._capture(uris, notes)

        # Re-extract articles whose linked events have no passage, while the
        # budget lasts and the article has a usable capture.
        def lacks_passage(e):
            ret = _jsonish(e.get("retrieval"), {}) or {}
            return ret.get("grounding") != "passage" and not e.get("merged_into")
        # Part A's own rule (short_usable included), never a local copy.
        from app.services.wiley_source_capture import is_usable
        todo = sorted({u for e in chosen if lacks_passage(e) for u in (_jsonish(e.get("source_urls"), []) or [])
                       if is_usable(captures.get(u)) and u not in self._reextracted})
        room = int(self.budget.limits["extract_articles"]) - self.budget.extracted
        stop = self.budget.side_stop() if todo else None
        if stop:
            notes.append(f"{len(todo)} articles without a passage were not re-extracted: {stop}")
            self._fail(f"{len(todo)} articles without a passage were not re-extracted: {stop}")
        elif todo and room > 0:
            batch = todo[:room]
            self.budget.extracted += len(batch)
            self._reextracted |= set(batch)
            started = _now()
            rec = {"seq": len(self.side_calls) + 1, "agent": "event_extraction", "purpose": "re-extract",
                   "use_case": SIDE_USE_CASE, "uris": list(batch), "started_at": _iso(started)}
            self.side_calls.append(rec)
            try:
                res = await _bounded(self.deps.extract(
                    self.topic, batch, protocol, self.research_runs[0]["run_id"] if self.research_runs else None,
                    {u: captures[u] for u in batch}), self.budget.remaining_s()) or {}
                # New rows and rows the upsert merged the new reading into:
                # both may carry links the judge has not ruled on.
                new_ids = res.get("event_ids") or []
                rbatches = [b for b in res.get("batches") or [] if isinstance(b, dict)]
                self.budget.side_model_calls += max(1, len(rbatches))
                rec.update({"events_persisted": res.get("events_persisted"), "event_ids": list(new_ids),
                            "finished_at": _iso(_now())})
                notes.append(f"re-extracted {len(batch)} articles with captured text "
                             f"({res.get('events_persisted', '?')} events written)")
                bad = [b for b in rbatches if b.get("status") == "failed"]
                if bad:
                    self._fail(f"re-extraction: {len(bad)} of {len(rbatches)} batches failed "
                               f"({bad[0].get('error') or 'no error text'})")
                # Only rows this step changed; no ids means nothing to judge
                # (an empty list would make the judge re-read the topic).
                if new_ids:
                    self._ruled_asked |= {int(i) for i in new_ids}
                    await self._judge(new_ids, notes)
            except asyncio.TimeoutError:
                why = self.budget.timed_out("re-extraction")
                rec.update({"error": why, "finished_at": _iso(_now())})
                notes.append(f"re-extraction stopped: {why}")
                self._fail(f"re-extraction stopped: {why}")
            except Exception as e:  # noqa: BLE001
                rec.update({"error": f"{type(e).__name__}: {e}"[:500], "finished_at": _iso(_now())})
                notes.append(f"re-extraction failed: {e}"[:300])
                self._fail(f"re-extraction failed: {e}")
            if len(todo) > room:
                notes.append(f"{len(todo) - room} articles without a passage were not re-extracted: "
                             f"extraction budget of {self.budget.limits['extract_articles']} spent")
                self._fail(f"{len(todo) - room} articles without a passage were not re-extracted: "
                           f"extraction budget of {self.budget.limits['extract_articles']} spent")
            rows = [r for r in await _maybe_await(self.deps.events(self.topic)) or []]
            # The same selection the freshness check makes (pack_hash_now).
            chosen = select_events(rows, name, run_ids)
        elif todo:
            notes.append(f"{len(todo)} articles without a passage were not re-extracted: extraction budget spent")
            self._fail(f"{len(todo)} articles without a passage were not re-extracted: extraction budget spent")

        # Links the pack would rely on that no judge ruled on: ask the link
        # judge once per row in this run, inside side_model_calls, so the
        # run can be ready. What it leaves undecided makes the run qualified.
        owed = self._links_owed(chosen, name)
        if owed:
            self._ruled_asked |= set(owed)
            await self._judge(owed, notes, "events the pack relies on")
            rows = [r for r in await _maybe_await(self.deps.events(self.topic)) or []]
            chosen = select_events(rows, name, run_ids)

        text_cache: Dict[Any, Optional[str]] = {}
        events_in = [_event_input(e, captures, self.deps.capture_text, text_cache) for e in chosen]
        ledger = [{k: r.get(k) for k in ("id", "intent", "provider", "state", "submitted_query", "condition_id",
                                         "round", "results_n", "admitted_n", "error")}
                  | {"run_id": (r.get("details") or {}).get("run_id") if isinstance(r.get("details"), dict)
                     else r.get("run_id")}
                  for rr in self.research_runs for r in rr.get("ledger_rows") or []]
        main = [r for r in ledger if self.research_runs and r["run_id"] == self.research_runs[0]["run_id"]]
        coverage = {}
        try:
            from app.services.wiley_evidence_search import scenario_coverage
            base = {**protocol, "conditions": [c for c in protocol.get("conditions") or []
                                               if c.get("intent") in ("support", "challenge")]}
            coverage = scenario_coverage(base, [r for rr in self.research_runs[:1] for r in rr.get("ledger_rows") or []])
        except Exception as e:  # noqa: BLE001
            notes.append(f"coverage not computed: {e}"[:300])
        if self.deps.assessment_limits is not None:
            try:
                lim = await _maybe_await(self.deps.assessment_limits(self.topic))
                if lim is None:
                    notes.append("topic assessment: no full-window assessment record for this window, so its "
                                 "limits are unknown")
                for line in lim or []:
                    notes.append(f"topic assessment: {line}")
            except Exception as e:  # noqa: BLE001
                notes.append(f"topic assessment limits not read: {e}"[:300])
                self._fail(f"topic assessment limits not read: {e}")
        # Integrity failures come from the main research run only; a
        # supplemental run's failure is a step failure (_research).
        first = self.research_runs[:1]
        errors = [f"research run {r['run_id']} failed: {r['error']}" for r in first if r.get("error")]
        errors += [f"research run {r['run_id']}: Jev screening outage" for r in first if r.get("jev_outage")]
        integrity = lane_integrity(main, errors)
        # A failed research run, a Jev outage, or a lane whose queries
        # failed, timed out or were rate limited may clear on its own. A lane
        # cut by the budget or never configured (not_run) will not.
        self.retry_causes += [f"research: {x}"[:200] for x in errors + transient_lane_failures(main)]
        return {
            "controller_version": CONTROLLER_VERSION, "topic": self.topic,
            "scenario_key": protocol.get("scenario_key"), "scenario_name": name,
            "protocol": _protocol_brief(protocol), "window": protocol.get("window") or {},
            "research_run_ids": [r["run_id"] for r in self.research_runs],
            "events": events_in, "ledger": ledger, "main_ledger_n": len(main),
            "captures": {u: {k: c.get(k) for k in ("id", "quality", "method", "chars", "truncated", "text_hash")}
                         for u, c in sorted(captures.items())},
            "coverage": {"status": coverage.get("status"),
                         # scenario_coverage names the count conditions_searched.
                         "searched": coverage.get("conditions_searched", coverage.get("searched")),
                         **{k: coverage.get(k) for k in ("conditions", "limits", "reasons")}},
            "limits": list(notes), "integrity": integrity,
            "step_failures": list(dict.fromkeys(self.step_failures)),
            "raw_inputs_hash": raw_inputs_hash(chosen, captures),
        }

    def _links_owed(self, chosen: List[dict], name: str) -> List[int]:
        """Rows (not merged, not out of the deck, not held for review) with a
        candidate or unruled link to this scenario that this run has not yet
        sent to the link judge."""
        out = set()
        by_id = {int(e["id"]): e for e in chosen if e.get("id") is not None}
        for e in chosen:
            if e.get("id") is None or e.get("include_in_deck") is False \
                    or e.get("requires_review") or int(e["id"]) in self._ruled_asked:
                continue
            if str(e.get("origin") or "").strip().lower() == "manual":
                continue
            lk = _links_for(e.get("scenario_relevance"), name, _row_text_hash(e))
            if e.get("merged_into"):
                # A merged row's non-neutral link its survivor lacks: the
                # judge rules on the survivor (the pack shows the link as
                # a candidate there), or the run stays qualified for good.
                surv = by_id.get(int(e["merged_into"]))
                hops = 0
                while surv is not None and surv.get("merged_into") and hops < 10:
                    surv = by_id.get(int(surv["merged_into"])); hops += 1
                if surv is None or surv.get("requires_review") or int(surv["id"]) in self._ruled_asked:
                    continue
                offered = (set(lk["active"]) | set(lk["candidates"])) - {"neutral"}
                slk = _links_for(surv.get("scenario_relevance"), name, _row_text_hash(surv))
                stored = set(slk["active"]) | set(slk["candidates"]) | {r["direction"] for r in slk["rejected"]}
                if offered - stored and not (slk["_locked"] or slk.get("hand")):
                    out.add(int(surv["id"]))
                continue
            if lk["candidates"] or lk.get("unruled"):
                out.add(int(e["id"]))
        return sorted(out)

    def _fetch_room(self) -> int:
        return max(0, int(self.budget.limits["fetches"]) - self.budget.fetches)

    def _capture_budget(self):
        """The run's one CaptureBudget, its allowance topped up to the fetch
        room left (research spends from the same run budget)."""
        if self._cap_budget is None:
            from app.services.wiley_source_capture import CaptureBudget
            self._cap_budget = CaptureBudget(fetches=0, since=self._since)
        self._cap_budget.fetches = self._cap_budget.used + self._fetch_room()
        return self._cap_budget

    async def _capture(self, uris: List[str], notes: List[str]) -> Dict[str, dict]:
        if not uris:
            return {}
        try:
            cb = self._capture_budget()
        except Exception:  # noqa: BLE001  (Part A not installed)
            cb = self._fetch_room()
        before = int(getattr(cb, "used", 0) or 0)
        left = self.budget.remaining_s()
        # Part A's own deadline stops new fetches and returns what it has, so
        # pages already captured reach the pack. The wait_for is a backstop,
        # with a margin for the last fetch and its store write.
        kw = {}
        if left is not None and _accepts(self.deps.capture, "deadline"):
            kw["deadline"] = max(0.0, left - CAPTURE_MARGIN_S)
        try:
            caps = await _bounded(self.deps.capture(uris, cb, **kw), left) or {}
        except asyncio.TimeoutError:
            why = f"source capture stopped: {self.budget.timed_out('source capture')}"
            notes.append(why)
            self._fail(why)
            self.budget.fetches += max(0, int(getattr(cb, "used", 0) or 0) - before)
            return {}
        except Exception as e:  # noqa: BLE001
            notes.append(f"source capture failed: {e}"[:300])
            self._fail(f"source capture failed: {e}")
            self.budget.fetches += max(0, int(getattr(cb, "used", 0) or 0) - before)
            return {}
        caps = {u: c for u, c in caps.items() if isinstance(c, dict)}
        # The shared budget's spend; for a capture that kept its own count,
        # Part A's capture_summary of the attempts (skipped, reused,
        # deadline and already-failed routes are not fetches).
        spent = max(0, int(getattr(cb, "used", 0) or 0) - before)
        try:
            from app.services.wiley_source_capture import capture_summary
            spent = max(spent, int(capture_summary(caps).get("fetch_attempts") or 0))
        except Exception:  # noqa: BLE001
            pass
        self.budget.fetches += spent
        cut = sum(1 for c in caps.values() for a in ((c.get("details") or {}).get("attempts") or [])
                  if isinstance(a, dict) and a.get("deadline"))
        if cut:
            why = f"source capture stopped at the runtime deadline: {cut} fetches not started"
            notes.append(why)
            self._fail(why)
        missing = [u for u in uris if u not in caps]
        if missing:
            notes.append(f"{len(missing)} sources have no capture record")
        return caps

    def _fail(self, why: str) -> None:
        self.step_failures.append(str(why)[:400])

    async def _judge(self, row_ids: List[int], notes: List[str], what: str = "new events") -> None:
        stop = self.budget.side_stop()
        if stop:
            notes.append(f"link judge not run on {what}: {stop}")
            self._fail(f"link judge not run on {len(row_ids)} {what}: {stop}")
            return
        rec = {"seq": len(self.side_calls) + 1, "agent": "link_judge", "purpose": f"judge links on {what}",
               "use_case": SIDE_USE_CASE, "row_ids": list(row_ids or []), "started_at": _iso(_now())}
        self.side_calls.append(rec)
        try:
            res = await _bounded(self.deps.judge_links(self.topic, row_ids), self.budget.remaining_s()) or {}
            rec.update({k: res.get(k) for k in ("judged", "answered", "links_kept", "links_unresolved", "calls")
                        if k in res})
            rec["finished_at"] = _iso(_now())
            # Its tokens are in llm_usage_log, not the token budget.
            self.budget.side_model_calls += max(1, _judge_calls(res))
            notes.append(f"link judge on {what}: {res.get('judged', '?')} judged, "
                         f"{res.get('links_kept', '?')} links kept, {res.get('links_unresolved', 0)} unresolved")
        except asyncio.TimeoutError:
            why = self.budget.timed_out("the link judge")
            rec.update({"error": why, "finished_at": _iso(_now())})
            notes.append(f"link judge stopped: {why}")
            self._fail(f"link judge stopped: {why}")
        except Exception as e:  # noqa: BLE001
            rec.update({"error": f"{type(e).__name__}: {e}"[:500], "finished_at": _iso(_now())})
            notes.append(f"link judge failed: {e}"[:300])
            self._fail(f"link judge failed: {e}")

    def _freeze(self) -> dict:
        """Spec step 1: the run's fixed settings, read once before any
        research: scope, budgets, prompt versions and the code revision.
        Every run row of this controller run carries this same record."""
        try:
            rev = self.deps.revision() or {}
        except Exception as e:  # noqa: BLE001
            rev = {"revision": None, "error": str(e)[:200]}
        prompts = {}
        for a in (ASSESSMENT_AGENT, VERIFIER_AGENT):
            try:
                prompts[a] = self.deps.prompt_info(a) or {}
            except Exception as e:  # noqa: BLE001
                prompts[a] = {"error": str(e)[:200]}
        return {"controller_version": CONTROLLER_VERSION, "cadence": self.cadence, "period_label": self.period_label,
                "topic": self.topic, "scenario": self.scenario, "budget": self.budget.limits,
                "budget_notes": ["re-extraction is bounded by extract_articles (articles), not by the token "
                                 "budget; its tokens are in llm_usage_log under " + SIDE_USE_CASE,
                                 "link-judge runs and extraction batches count against side_model_calls (a "
                                 "judge run counts the judge calls it reports, at least one); their tokens are in "
                                 "llm_usage_log",
                                 "research (directed retrieval and its own extraction and link judge) is bounded "
                                 "by the per-lane query budgets and the fetch budget",
                                 "research, capture, extraction, the link judge and model calls each get at most "
                                 "the runtime left (runtime_s)"],
                "code": rev, "code_files": code_file_hashes(), "prompts": prompts, "frozen_at": _iso(_now())}

    def _config(self, protocol: Optional[dict], supersedes: Optional[str], inputs: Optional[dict]) -> dict:
        frozen = self.frozen or self._freeze()
        return {**frozen,
                "scenario_name": (protocol or {}).get("scenario_name"),
                "window": (protocol or {}).get("window"), "protocol_id": (protocol or {}).get("protocol_id"),
                "protocol_version": (protocol or {}).get("version"), "supersedes": supersedes,
                "rounds_before": self.rounds_used, "budget_before": self.budget.snapshot(),
                "research_runs": [{k: r.get(k) for k in ("run_id", "kind", "error", "by_state", "admitted_n",
                                                          "queries")} for r in self.research_runs],
                "recorded_inputs": inputs}

    async def run(self) -> dict:
        self.frozen = self._freeze()
        # The freeze point is logged before research, so a run that dies
        # before its first row still leaves its settings in the log.
        logger.info("assessment config frozen: %s", canonical_json(
            {**self.frozen, "prompts": {a: {k: v for k, v in (p or {}).items() if k != "text"}
                                         for a, p in self.frozen["prompts"].items()}}))
        try:
            return await self._run()
        except Exception as e:  # noqa: BLE001
            logger.exception("assessment: controller failed")
            reason = f"{CRASH_PREFIX}{type(e).__name__}: {e}"[:500]
            self.retry_causes.append(f"controller crash: {type(e).__name__}")
            if self._open is not None:
                row_id, pack, h = self._open
                base = self._open_outcome
                if base is not None:
                    # The row's progress was stored before a supplemental
                    # search; finish it with that argument and those findings.
                    return await self._finish(row_id, pack, h, PackOutcome(
                        base.argument, list(base.findings), list(base.discarded), list(base.rounds),
                        list(base.calls), list(base.stops) + [reason], [], self.rounds_used))
                return await self._finish(row_id, pack, h, PackOutcome(
                    None, [], [], [], list(self._live_calls), list(self._live_stops) + [reason], [],
                    self.rounds_used))
            return await self._finish_without_pack([reason], self._protocol_seen)

    async def _lock_reason(self, key: str) -> Optional[str]:
        if self.deps.locked is None or not key:
            return None
        why = await _maybe_await(self.deps.locked(self.topic, key))
        if not why:
            return None
        return why if isinstance(why, str) else f"{publication_path(self.topic, key)} is locked"

    def _locked_result(self, why: str) -> dict:
        """No run: an analyst lock covers the record, so nothing is spent
        on research or models whose result could not be written."""
        logger.info("assessment not run: %s", why)
        return {"run_id": None, "terminal_state": None, "reasons": [f"not run: {why}"],
                "publication": None, "publication_status": "locked",
                "publication_note": f"publication content not written: {why}"[:300]}

    async def _run(self) -> dict:
        why = await self._lock_reason(self.scenario)
        if why:
            return self._locked_result(why)
        protocol, notes = await self._protocol()
        self._protocol_seen = protocol
        if protocol is None:
            return await self._finish_without_pack(["no evidence protocol for this scenario"] + notes)
        name = protocol["scenario_name"]
        if name != self.scenario:
            # The record is keyed by the protocol's scenario name.
            why = await self._lock_reason(name)
            if why:
                return self._locked_result(why)
        lanes_protocol = with_discovery(protocol, self.topic, int(self.budget.limits["discovery_queries"]))
        stop = self.budget.stop_reason()
        if stop:
            return await self._finish_without_pack([f"research not run: {stop}"] + notes, protocol)
        await self._research(lanes_protocol, {**self.budget.limits["queries_per_lane"],
                                              "_capture_fetches": self._fetch_room()}, "main")
        prior_id: Optional[str] = None
        sup_n = 0
        while True:
            inputs = await self._pack_inputs(protocol, list(notes))
            pack = build_evidence_pack(inputs)
            h = evidence_hash(pack)
            # The pack's hash beside the hash of the raw rows it came from,
            # so freshness (pack_hash_now) can tell new evidence from new code.
            inputs = {**inputs, "pinned_evidence_hash": h}
            config = self._config(protocol, prior_id, inputs)
            row_id = await _maybe_await(self.deps.store.insert_run({
                "cadence": self.cadence, "period_label": self.period_label, "topic": self.topic,
                "scenario_key": protocol.get("scenario_key") or name, "config": config, "evidence_pack": pack,
                "evidence_hash": h}))
            self._open = (row_id, pack, h)
            self._open_outcome = None
            if prior_id:
                await _maybe_await(self.deps.store.finish_run(prior_id, {
                    "terminal_state": SUPERSEDED,
                    "reasons": [f"supplemental research run {self.research_runs[-1]['run_id']} produced a new "
                                f"evidence pack ({h[:12]}); superseded by run {row_id}"]}))
            self._live_calls, self._live_stops = [], []
            outcome = await assess_pack(self.deps, self.budget, pack, rounds_used=self.rounds_used,
                                        allow_research=True, calls=self._live_calls, stops=self._live_stops)
            self.rounds_used = outcome.rounds_used
            if outcome.needs_research and self.rounds_used < int(self.budget.limits["repair_rounds"]):
                self.rounds_used += 1
                sup_n += 1
                sup = supplemental_protocol(protocol, outcome.needs_research,
                                            int(self.budget.limits["supplemental_queries"]), f"s{sup_n}")
                await _maybe_await(self.deps.store.record_progress(row_id, {
                    "argument": outcome.argument, "verification": self._verification(outcome),
                    "rounds": outcome.rounds, "calls": outcome.calls,
                    "runtime_stops": list(self.budget.runtime_stops)}))
                self._open_outcome = outcome
                # A supplemental search is worth starting only when the new
                # pack can be assessed AND verified afterwards: otherwise a
                # verified, qualified result is superseded by a blocked one.
                stop = self.budget.stop_reason(2 * tokens_estimate(canonical_json(_evidence_for_model(pack))))
                limit_calls = int(self.budget.limits["model_calls"])
                if not stop and self.budget.model_calls + 2 > limit_calls:
                    stop = (f"no room for a new assessment and its check ({self.budget.model_calls} of "
                            f"{limit_calls} model calls spent)")
                if stop:
                    outcome.stops.append(f"supplemental search not run: {stop}")
                elif sup["conditions"]:
                    await self._research(sup, {**self.budget.limits["supplemental_queries_per_lane"],
                                               "_capture_fetches": self._fetch_room()}, "supplemental")
                    prior_id = row_id
                    continue
                else:
                    outcome.stops.append("supplemental search had no queries")
            return await self._finish(row_id, pack, h, outcome)

    def _verification(self, outcome: PackOutcome) -> dict:
        return {"findings": outcome.findings, "discarded": outcome.discarded,
                "open_by_type": _by_type(outcome.findings), "discarded_n": len(outcome.discarded)}

    async def _costs(self, calls: List[dict]) -> dict:
        usage = None
        try:
            if self.deps.usage_wait_s:
                await asyncio.sleep(self.deps.usage_wait_s)
            usage = await _maybe_await(self.deps.usage(self.started_at, _now()))
        except Exception as e:  # noqa: BLE001
            usage = {"error": str(e)[:200]}
        return {"budget_used": self.budget.snapshot(), "calls_n": len(calls),
                "side_calls_n": len(self.side_calls),
                "side_calls": [{k: c.get(k) for k in ("agent", "use_case", "started_at", "finished_at", "error")}
                               for c in self.side_calls],
                "tokens_est": sum(int(c.get("tokens_est") or 0) for c in calls),
                "llm_usage_log": usage,
                "note": "tokens_est is characters/4; llm_usage_log rows are matched by time window and "
                        "use case, so a parallel Wiley job in the same window is included"}

    async def _finish(self, row_id: str, pack: dict, h: str, outcome: PackOutcome,
                      pack_built: bool = True) -> dict:
        self._open = None
        self._open_outcome = None
        state, reasons = decide_terminal(argument=outcome.argument, pack=pack, open_findings=outcome.findings,
                                         stops=outcome.stops, assess_called=_assess_called(outcome.calls))
        pub_arg, withheld = published_argument(outcome.argument, outcome.findings)
        if state == "blocked":
            pub_arg = None
        pub_arg, weak = split_weak_evidence(pub_arg, pack)
        costs = await self._costs(outcome.calls)
        await _maybe_await(self.deps.store.finish_run(row_id, {
            "argument": outcome.argument, "verification": self._verification(outcome),
            "rounds": {"rounds": outcome.rounds, "calls": outcome.calls, "rounds_used": outcome.rounds_used,
                       "stops": outcome.stops, "side_calls": self.side_calls,
                       "runtime_stops": list(self.budget.runtime_stops)},
            "terminal_state": state, "reasons": reasons, "costs": costs}))
        # A blocked run the next build may retry on its own, from causes
        # recorded as they happened (retry_causes_for), never from the
        # wording of the reasons. A budget stop is not one.
        causes = retry_causes_for(self.retry_causes, outcome.calls)
        retryable = state == "blocked" and bool(causes)
        content = {"assessment_version": row_id, "terminal_state": state, "reasons": reasons,
                   "retryable": retryable, "retry_causes": causes if state == "blocked" else [],
                   "evidence_hash": h, "topic": self.topic, "scenario_key": pack.get("scenario_key"),
                   "scenario_name": pack.get("scenario_name"), "cadence": self.cadence,
                   "period_label": self.period_label, "argument": pub_arg, "withheld_statements": withheld,
                   # The M3 contract: supporting, challenging, held. A mixed
                   # event both confirms and counters, so it is in both.
                   "counts": publication_counts(pack.get("counts")), "pack_counts": pack.get("counts"),
                   "pack_built": pack_built, "coverage": pack.get("coverage") or {},
                   "verification": {"open_findings": [_public_finding(f) for f in outcome.findings]},
                   "limits": pack.get("limits"),
                   # Sources: passage-grounded ids only. Weak ids (held,
                   # summary only) that an inference names beside them are
                   # listed apart and are never sources.
                   "evidence_ids_cited": sorted({eid for s in _stmt_index(pub_arg or {}).values()
                                                 for eid in s["evidence"]}),
                   "weak_evidence_ids": weak,
                   "written_at": _iso(_now())}
        pub_note, pub_status = None, "written"
        try:
            # Keyed by scenario name, the key wiley_publication.assessment_for
            # reads; the protocol's scenario_key stays inside the record.
            res = await _maybe_await(self.deps.write_publication(self.topic, publication_key(pack, self.scenario),
                                                                 content))
            if isinstance(res, dict) and res.get("skipped"):
                pub_status = "locked"
                pub_note = f"publication content not written: {res['skipped']}"[:300]
        except Exception as e:  # noqa: BLE001
            pub_status = "failed"
            pub_note = f"publication content not written: {e}"[:300]
        if pub_note:
            logger.warning("assessment: %s", pub_note)
        return {"run_id": row_id, "terminal_state": state, "reasons": reasons, "evidence_hash": h,
                "counts": pack.get("counts"), "open_findings": _by_type(outcome.findings),
                "discarded_findings": len(outcome.discarded), "rounds_used": outcome.rounds_used,
                "research_run_ids": [r["run_id"] for r in self.research_runs], "costs": costs,
                "publication": content, "publication_status": pub_status, "publication_note": pub_note}

    async def _finish_without_pack(self, reasons: List[str], protocol: Optional[dict] = None) -> dict:
        pack = build_evidence_pack({"topic": self.topic,
                                    "scenario_key": (protocol or {}).get("scenario_key") or self.scenario,
                                    "scenario_name": (protocol or {}).get("scenario_name") or self.scenario,
                                    "integrity": reasons})
        h = evidence_hash(pack)
        row_id = await _maybe_await(self.deps.store.insert_run({
            "cadence": self.cadence, "period_label": self.period_label, "topic": self.topic,
            "scenario_key": pack["scenario_key"], "config": self._config(protocol, None, None), "evidence_pack": pack,
            "evidence_hash": h}))
        outcome = PackOutcome(None, [], [], [], [], [], [], self.rounds_used)
        return await self._finish(row_id, pack, h, outcome, pack_built=False)


def _judge_calls(res: Optional[dict]) -> int:
    """Model calls one link-judge run reports: its own "calls" when given,
    else one per judging round it ran (judged, then reversals)."""
    r = res if isinstance(res, dict) else {}
    try:
        if r.get("calls") is not None:
            return int(r["calls"])
    except (TypeError, ValueError):
        pass
    return int(bool(r.get("judged"))) + int(bool(r.get("reversals_judged")))


def retry_causes_for(causes: List[str], calls: List[dict]) -> List[str]:
    """The run's transient causes plus each model call that failed (an
    error or a timeout). A call refused by the budget is never recorded as
    a call, so a budget stop adds nothing here."""
    out = list(causes or [])
    for c in calls or []:
        if isinstance(c, dict) and c.get("error"):
            out.append(f"model call {c.get('agent')} {c.get('purpose')}: {str(c['error'])[:120]}")
    return list(dict.fromkeys(out))


def _assess_called(calls: List[dict]) -> bool:
    return any(c.get("agent") == ASSESSMENT_AGENT and c.get("purpose") == "assess" for c in calls or [])


def publication_counts(counts: Optional[dict]) -> dict:
    """The pack's counts in the publication's terms. Supporting is confirms
    plus mixed and challenging is counters plus mixed, because a mixed event
    holds both; mixed is also given on its own."""
    c = counts if isinstance(counts, dict) else {}

    def n(k):
        try:
            return int(c.get(k) or 0)
        except (TypeError, ValueError):
            return 0
    return {"supporting": n("confirms") + n("mixed"), "challenging": n("counters") + n("mixed"),
            "mixed": n("mixed"), "held": n("held")}


def _public_finding(f: dict) -> dict:
    return {k: f.get(k) for k in ("type", "statement_id", "section", "evidence_id", "explanation", "integrity")}


def split_weak_evidence(argument: Optional[dict], pack: dict) -> Tuple[Optional[dict], List[str]]:
    """(argument, weak ids). Each statement keeps in ``evidence`` only the
    ids that can be a premise; any others move to ``weak_evidence``, which
    the bundle readers do not treat as sources. Preflight lets a weak id
    stand only in an inference that also cites a grounded one."""
    if not argument:
        return argument, []
    ok = {e["id"] for e in pack.get("evidence") or [] if e.get("premise_ok")}
    weak: set = set()
    out: Dict[str, list] = {}
    for sec in SECTIONS:
        out[sec] = []
        for s in argument.get(sec) or []:
            st = dict(s)
            bad = [i for i in s.get("evidence") or [] if i not in ok]
            if bad:
                st["evidence"] = [i for i in s["evidence"] if i in ok]
                st["weak_evidence"] = bad
                weak |= set(bad)
            out[sec].append(st)
    return out, sorted(weak)


def publication_path(topic: str, key: str) -> str:
    """The record's path in the bundle payload, as locked_keys name paths."""
    return f"scenario_assessments.{topic}.{key}"


def publication_locked(topic: str, key: str, locked_keys) -> bool:
    """Whether an analyst lock covers the record (the house rule,
    wiley_publication._locked_under: a lock on a path covers its children)."""
    path = publication_path(topic, key)
    try:
        from app.services.wiley_publication import _locked_under
        return bool(_locked_under(path, list(locked_keys or [])))
    except Exception:  # noqa: BLE001
        return any(k == path or path.startswith(str(k) + ".") or str(k).startswith(path + ".")
                   for k in locked_keys or [])


def publication_key(pack: dict, scenario: str) -> str:
    """The key of a scenario's record in payload scenario_assessments[topic]."""
    return str(pack.get("scenario_name") or scenario or pack.get("scenario_key") or "")


def _by_type(findings: List[dict]) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for f in findings or []:
        out[f["type"]] = out.get(f["type"], 0) + 1
    return out


async def assess_scenario(cadence: str, period_label: str, topic: str, scenario: str, *,
                          budget: Optional[dict] = None, deps: Optional[Deps] = None) -> dict:
    """One bounded assessment run for one scenario. Returns the final run's
    id, terminal state, reasons, evidence hash and counts."""
    if deps is not None:
        # Injected services (tests, replay harnesses): no shared database lock.
        return await Controller(cadence, period_label, topic, scenario, deps=deps, budget=budget).run()
    # A real run searches and extracts on the period, as the weekly monitor
    # does: hold the same period lock so the two never overlap.
    from app.tasks.wiley_evidence_monitor import period_lock
    # Scoped to the topic (20 Oct 2026): a scenario's research and writes
    # touch its own topic's rows, so topics run side by side; a period-wide
    # runner (the build, the weekly job) still excludes them all.
    with period_lock(cadence, period_label, topic) as held:
        if not held:
            return {"terminal_state": None, "run_id": None,
                    "reasons": [f"not run: another runner holds the {cadence} {period_label} lock for {topic}"]}
        return await Controller(cadence, period_label, topic, scenario,
                                deps=default_deps(cadence, period_label), budget=budget).run()


# ---------------------------------------------------------------------------
# Replay
# ---------------------------------------------------------------------------

async def replay_run(run_id: str, *, store=None) -> dict:
    """Rebuild a stored run's pack from its recorded inputs and re-run the
    check-and-repair loop on its recorded model responses. No network: the
    only model caller is the recording. Returns what matched."""
    store = store or AssessmentStore()
    row = await _maybe_await(store.get_run(run_id))
    if not row:
        return {"run_id": run_id, "error": "no such run"}
    config = _jsonish(row.get("config"), {}) or {}
    inputs = config.get("recorded_inputs")
    rounds = _jsonish(row.get("rounds"), {}) or {}
    calls = rounds.get("calls") if isinstance(rounds, dict) else None
    if inputs is None:
        pack = _jsonish(row.get("evidence_pack"), {}) or {}
    else:
        pack = build_evidence_pack(inputs)
    h = evidence_hash(pack)
    stored_pack = _jsonish(row.get("evidence_pack"), {}) or {}
    budget = Budget(merge_budget(config.get("budget")), clock=lambda: 0.0)
    before = config.get("budget_before") or {}
    budget.model_calls = int(before.get("model_calls") or 0)
    budget.tokens = int(before.get("tokens") or 0)
    # The runtime stops the live run met, applied at the same numbered
    # checks: replay never reads a clock.
    budget.checks = int(before.get("checks") or 0)
    budget.replay_stops = {int(x["check"]): str(x["reason"]) for x in
                           ((rounds.get("runtime_stops") if isinstance(rounds, dict) else None) or [])
                           if isinstance(x, dict) and x.get("check") is not None and not x.get("timeout")}
    deps = Deps(store=None, protocols=lambda: {}, build_protocol=_no_network, research=_no_network,
                events=_no_network, capture=_no_network, capture_text=_no_network, extract=_no_network,
                judge_links=_no_network, call_model=RecordedCaller(calls or []), write_publication=_no_network,
                usage=_no_network, revision=lambda: {}, prompt_info=lambda a: {}, clock=lambda: 0.0)
    out = {"run_id": run_id, "evidence_hash": h, "stored_evidence_hash": row.get("evidence_hash"),
           "hash_matches": h == row.get("evidence_hash"),
           "counts": pack.get("counts"), "stored_counts": stored_pack.get("counts"),
           "counts_match": pack.get("counts") == stored_pack.get("counts"),
           "stored_terminal_state": row.get("terminal_state"),
           "controller_version": CONTROLLER_VERSION,
           "stored_controller_version": config.get("controller_version")}
    if not out["hash_matches"] and config.get("controller_version") != CONTROLLER_VERSION:
        out["version_note"] = (f"the run was recorded by controller {config.get('controller_version')!r} and "
                               f"this is {CONTROLLER_VERSION!r}; the hash difference may come from the code, "
                               "not the evidence")
    if inputs is None:
        out["note"] = "run has no recorded inputs (blocked before a pack); the stored pack was re-hashed"
    if not calls:
        return out
    outcome = await assess_pack(deps, budget, pack, rounds_used=int(config.get("rounds_before") or 0),
                                allow_research=True)
    state = None
    if outcome.needs_research and outcome.rounds_used < int(budget.limits["repair_rounds"]):
        # Mirror the live run: the same budget check and the same "no
        # queries" check decide whether a supplemental search was sent.
        proto = config.get("protocol") or pack.get("protocol") or {}
        sup = supplemental_protocol(proto, outcome.needs_research,
                                    int(budget.limits["supplemental_queries"]), "s1")
        stop = budget.stop_reason()
        if stop:
            outcome.stops.append(f"supplemental search not run: {stop}")
        elif sup["conditions"]:
            state = SUPERSEDED
        else:
            outcome.stops.append("supplemental search had no queries")
    if state is None:
        state, _ = decide_terminal(argument=outcome.argument, pack=pack, open_findings=outcome.findings,
                                   stops=outcome.stops, assess_called=_assess_called(outcome.calls))
    stored_ver = _jsonish(row.get("verification"), {}) or {}
    out.update({"terminal_state": state, "terminal_matches": state == row.get("terminal_state"),
                "open_findings": _by_type(outcome.findings), "stored_open_findings": stored_ver.get("open_by_type"),
                "findings_match": _by_type(outcome.findings) == (stored_ver.get("open_by_type") or {}),
                "argument_matches": outcome.argument == _jsonish(row.get("argument"), None)})
    return out


def replay_ok(out: dict) -> bool:
    """Whether a replay reproduced the run: hash, counts and, when the run
    recorded model calls, the terminal state, the argument and the open
    findings too."""
    if not (out.get("hash_matches") and out.get("counts_match")):
        return False
    if "terminal_state" in out:
        return bool(out.get("terminal_matches") and out.get("argument_matches") and out.get("findings_match"))
    return True


def _no_network(*a, **k):
    raise RuntimeError("replay runs without network or database writes")


# ---------------------------------------------------------------------------
# Freshness
# ---------------------------------------------------------------------------

def raw_inputs_hash(rows: List[dict], captures: Dict[str, dict]) -> str:
    """sha256 of the raw evidence a pack is built from: the selected event
    rows as read from the database and the captures they were read against
    (id, quality, text hash). No pack code runs, so a change to the pack
    rules does not move it; only a change to the evidence does."""
    caps = {u: {k: (c or {}).get(k) for k in ("id", "quality", "text_hash")}
            for u, c in sorted((captures or {}).items())}
    return sha256_of({"rows": [dict(r) for r in rows or []], "captures": caps})


def pack_hash_now(inputs: dict, event_rows: List[dict], capture_text: Callable[[dict], Optional[str]],
                  scenario: str = "") -> str:
    """The hash a run's pack would have with the topic's events as they are
    now: the run's recorded inputs (research, captures, coverage, limits)
    with fresh event rows, picked by ``select_events``. Pure apart from
    ``capture_text``. The bundle supervisor's freshness check calls this, so
    the two cannot drift apart.

    When the raw rows are what the run read (``raw_inputs_hash``), the
    evidence has not changed, and the run's own pack hash comes back, even
    if the pack code changed since: a deploy alone does not make every
    assessment stale. Runs recorded before m2.5 carry no raw hash and are
    rebuilt with the current code."""
    rows = [e for e in event_rows or [] if isinstance(e, dict) and e.get("id") is not None]
    chosen = select_events(rows, inputs.get("scenario_name") or scenario, inputs.get("research_run_ids") or [])
    caps = inputs.get("captures") or {}
    pinned, raw = inputs.get("pinned_evidence_hash"), inputs.get("raw_inputs_hash")
    if pinned and raw and raw_inputs_hash(chosen, caps) == raw:
        return pinned
    cache: Dict[Any, Optional[str]] = {}
    events_in = [_event_input(e, caps, capture_text, cache) for e in chosen]
    return evidence_hash(build_evidence_pack({**inputs, "events": events_in}))


# ---------------------------------------------------------------------------
# Database store
# ---------------------------------------------------------------------------

_RUN_JSON = ("config", "evidence_pack", "argument", "verification", "rounds", "reasons", "costs")


class AssessmentStore:
    """Rows of ``wiley_assessment_runs`` (migration ev_006). A row is written
    once at the start and closed once; the table refuses edits after that."""

    def __init__(self, db=None):
        if db is None:
            from app.database import get_database_instance
            db = get_database_instance()
        self.db = db

    def _one(self, sql: str, params: dict) -> Optional[dict]:
        from sqlalchemy import text
        r = self.db.facade._fetchone_with_rollback(text(sql), params, mappings=True)
        return dict(r) if r else None

    def _exec(self, sql: str, params: dict):
        from sqlalchemy import text
        return self.db.facade._execute_with_rollback(text(sql), params)

    def insert_run(self, row: dict) -> str:
        rid = uuid.uuid4().hex
        self._one(
            "INSERT INTO wiley_assessment_runs (id, cadence, period_label, topic, scenario_key, version, config, "
            "evidence_pack, evidence_hash) VALUES (:id, :c, :p, :t, :k, COALESCE((SELECT max(version) FROM "
            "wiley_assessment_runs WHERE cadence = :c AND period_label = :p AND topic = :t AND scenario_key = :k), "
            "0) + 1, CAST(:config AS jsonb), CAST(:pack AS jsonb), :h) RETURNING id",
            {"id": rid, "c": row["cadence"], "p": row["period_label"], "t": row["topic"], "k": row["scenario_key"],
             "config": json.dumps(row.get("config"), default=str),
             "pack": json.dumps(row.get("evidence_pack"), default=str), "h": row.get("evidence_hash")})
        return rid

    def record_progress(self, run_id: str, fields: dict) -> None:
        """Argument, findings and calls of a row about to be superseded."""
        self._exec("UPDATE wiley_assessment_runs SET argument = CAST(:a AS jsonb), verification = CAST(:v AS jsonb), "
                   "rounds = CAST(:r AS jsonb) WHERE id = :id AND finished_at IS NULL",
                   {"id": run_id, "a": json.dumps(fields.get("argument"), default=str),
                    "v": json.dumps(fields.get("verification"), default=str),
                    "r": json.dumps({"rounds": fields.get("rounds"), "calls": fields.get("calls"),
                                     "runtime_stops": fields.get("runtime_stops") or []}, default=str)})

    def finish_run(self, run_id: str, fields: dict) -> None:
        sets, params = ["finished_at = now()"], {"id": run_id}
        for k, v in fields.items():
            if k in _RUN_JSON:
                sets.append(f"{k} = CAST(:{k} AS jsonb)")
                params[k] = json.dumps(v, default=str)
            elif k == "terminal_state":
                sets.append("terminal_state = :terminal_state")
                params[k] = v
        self._exec(f"UPDATE wiley_assessment_runs SET {', '.join(sets)} WHERE id = :id AND finished_at IS NULL",
                   params)

    def get_run(self, run_id: str) -> Optional[dict]:
        r = self._one("SELECT * FROM wiley_assessment_runs WHERE id = :id", {"id": run_id})
        if r:
            for k in _RUN_JSON:
                r[k] = _jsonish(r.get(k), r.get(k))
        return r


# ---------------------------------------------------------------------------
# Real dependencies
# ---------------------------------------------------------------------------

#: The modules whose logic decides a pack and its outcome. Their source
#: hashes go in the frozen config: the git revision alone cannot name an
#: uncommitted or untracked file.
CODE_FILES = ("wiley_assessment_controller.py", "wiley_source_capture.py", "wiley_event_extraction.py",
              "wiley_evidence_search.py")


def code_file_hashes() -> Dict[str, Optional[str]]:
    here = os.path.dirname(os.path.abspath(__file__))
    out: Dict[str, Optional[str]] = {}
    for name in CODE_FILES:
        try:
            with open(os.path.join(here, name), "rb") as fh:
                out[name] = hashlib.sha256(fh.read()).hexdigest()
        except OSError:
            out[name] = None
    return out


def _git_revision() -> dict:
    tree = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    try:
        head = subprocess.run(["git", "-C", tree, "rev-parse", "HEAD"], capture_output=True, text=True,
                              timeout=20).stdout.strip()
        dirty = bool(subprocess.run(["git", "-C", tree, "status", "--porcelain", "--untracked-files=no"],
                                    capture_output=True, text=True, timeout=60).stdout.strip())
        return {"revision": head or None, "dirty": dirty}
    except Exception as e:  # noqa: BLE001
        return {"revision": None, "dirty": None, "error": str(e)[:200]}


def _prompt_info(agent_name: str) -> dict:
    from app.services.tool_loader import get_tool_loader
    agent = get_tool_loader().get_agent(agent_name)
    if not agent:
        return {"error": "agent not found"}
    content = agent.content or ""
    return {"version": getattr(agent, "version", None),
            "model": ((agent.metadata or {}).get("model_config") or {}).get("model"),
            "sha256": hashlib.sha256(content.encode("utf-8")).hexdigest(), "text": content}


def _parse_json_reply(raw: str):
    s = (raw or "").strip()
    if s.startswith("```"):
        s = s.strip("`").lstrip()
        if s.lower().startswith("json"):
            s = s[4:].lstrip()
    return json.loads(s, strict=False)


async def _model_call(agent_name: str, payload: dict) -> dict:
    """The supervisor's single-call pattern (_call_agent), keeping the raw
    reply, model and prompt version for the record."""
    from app.ai_models import AIModelFactory
    from app.services.tool_loader import get_tool_loader
    agent = get_tool_loader().get_agent(agent_name)
    if not agent:
        return {"parsed": None, "raw": None, "error": f"agent {agent_name} not found"}
    cfg = (agent.metadata or {}).get("model_config", {}) or {}
    model_name = cfg.get("model")
    if not model_name:
        from app.services.wiley_bundle_supervisor import default_model
        model_name = default_model("standard")
    kw: Dict[str, Any] = {"temperature": cfg.get("temperature", 0), "max_tokens": cfg.get("max_tokens", 8000)}
    if cfg.get("reasoning_effort"):
        kw["reasoning_effort"] = cfg["reasoning_effort"]
    system = agent.content or ""
    info = {"model": model_name, "prompt_version": getattr(agent, "version", None),
            "prompt_sha256": hashlib.sha256(system.encode("utf-8")).hexdigest()}
    messages = [{"role": "system", "content": system}, {"role": "user", "content": canonical_json(payload)}]
    model = AIModelFactory.get_model(model_name)
    try:
        raw = await model.agenerate_response(messages, **kw)
    except Exception as e:  # noqa: BLE001
        return {**info, "parsed": None, "raw": None, "error": f"{type(e).__name__}: {e}"[:500]}
    try:
        return {**info, "parsed": _parse_json_reply(raw), "raw": raw, "error": None}
    except Exception as e:  # noqa: BLE001
        ask = (f"That reply was not valid JSON: {e}. Return the same content as one valid JSON object, "
               "no code fences.")
        retry = messages + [{"role": "assistant", "content": (raw or "")[:4000]}, {"role": "user", "content": ask}]
        more = {"first_raw": raw, "retried": True, "retry_message": ask}
        try:
            raw2 = await model.agenerate_response(retry, **kw)
        except Exception as e2:  # noqa: BLE001
            return {**info, **more, "parsed": None, "raw": None, "error": f"JSON retry failed: {e2}"[:500]}
        try:
            return {**info, **more, "parsed": _parse_json_reply(raw2), "raw": raw2, "error": None}
        except Exception as e2:  # noqa: BLE001
            return {**info, **more, "parsed": None, "raw": raw2, "error": f"JSON parse failed twice: {e2}"[:500]}


def default_deps(cadence: str, period_label: str, db=None) -> Deps:
    """The real services: directed retrieval, Part A captures, extraction,
    the link judge, the model, the bundle payload and llm_usage_log."""
    from app.services import wiley_evidence_search as wes
    if db is None:
        from app.database import get_database_instance
        db = get_database_instance()
    ws = wes.DbStore(db)
    store = AssessmentStore(db)

    def protocols():
        return wes.latest_protocols(cadence, period_label, store=ws)

    async def build_protocol(topic):
        return await wes.build_protocols(cadence, period_label, [topic], store=ws)

    async def research(topic: str, protocol: dict, lane_budget: dict, run_id: str) -> dict:
        bd = None
        try:
            from app.services import brightdata_web
            bd = brightdata_web.new_run_budget(int(os.getenv("WILEY_EVIDENCE_BRIGHTDATA_CALLS", "60")))
        except Exception:  # noqa: BLE001
            pass
        fetch_room = int(lane_budget.get("_capture_fetches") or 0) if isinstance(lane_budget, dict) else 0
        # One fetch budget for the whole research call, shared by every
        # extraction chunk, so the chunks cannot each spend fetch_room. The
        # controller passes its own (_capture_budget) so it can read the
        # spend even when this call is cut off.
        cap_budget = lane_budget.get("_capture_budget") if isinstance(lane_budget, dict) else None
        if cap_budget is None:
            try:
                from app.services.wiley_source_capture import CaptureBudget
                cap_budget = CaptureBudget(fetches=max(0, fetch_room))
            except Exception:  # noqa: BLE001
                cap_budget = 0

        async def extract_hits(topic_, assessment, articles, *, cadence, period_label, protocol=None,
                               retrieval=None, not_before=None, as_of=None):
            # Admitted hits are read with captures on, whatever the env says.
            from app.services.wiley_event_extraction import extract_events_for_articles
            return await _maybe_await(extract_events_for_articles(
                db, topic_, assessment, articles, cadence=cadence, period_label=period_label, protocol=protocol,
                retrieval=retrieval, not_before=not_before, as_of=as_of, use_captures=True,
                capture_budget=cap_budget))

        lane_budget = {k: v for k, v in (lane_budget or {}).items() if not k.startswith("_")}
        ctx = wes.RetrievalContext(
            store=ws, cadence=cadence, period_label=period_label, run_id=run_id,
            providers=wes.DEFAULT_PROVIDERS, jev=wes.JevCache(ws, wes._jev_system_one), embed=wes._default_embed,
            rerank=wes._default_rerank, extract=extract_hits,
            budget={**wes.DEFAULT_BUDGET, **(lane_budget or {})}, brightdata_budget=bd,
            retry_pause_s=float(os.getenv("WILEY_EVIDENCE_RETRY_PAUSE_S", "20")))
        name = protocol["scenario_name"]
        # retrieve_for_protocols plans every lane, discovery included
        # (SEARCH_INTENTS, protocol_conditions), in one round-robin plan.
        summary = await wes.retrieve_for_protocols(ctx, {topic: {name: protocol}})
        rows = [r for r in ws.ledger_rows(cadence, period_label) if (r.get("details") or {}).get("run_id") == run_id]
        admitted = sorted({u for r in rows for u in (r.get("details") or {}).get("admitted_uris") or []})
        new_events = [int(e["id"]) for e in ws.events_for_run(cadence, period_label, run_id)]
        if new_events:
            try:
                from app.services.wiley_event_extraction import judge_event_links_for_topic
                summary["link_judge"] = await judge_event_links_for_topic(
                    db, topic, cadence=cadence, period_label=period_label, row_ids=new_events)
            except Exception as e:  # noqa: BLE001
                summary["link_judge"] = {"error": str(e)[:300]}
        return {"run_id": run_id, "ledger_rows": rows, "admitted_uris": admitted, "event_ids": new_events,
                "by_state": summary.get("by_state"), "jev_outage": summary.get("jev_outage"),
                "queries": len(rows), "admitted_n": len(admitted), "summary": summary,
                "fetches_used": int(getattr(cap_budget, "used", 0) or 0)}

    def events(topic: str) -> List[dict]:
        rows = ws._all("SELECT id, topic, actor, action, subject, magnitude_value, magnitude_unit, event_date, "
                       "date_basis, event_state, source_urls, scenario_relevance, retrieval, requires_review, "
                       "merged_into, include_in_deck, origin, hand_fields, edited_by FROM extracted_events WHERE cadence = :c AND period_label = :p "
                       "AND topic = :t ORDER BY id", {"c": cadence, "p": period_label, "t": topic})
        return rows

    async def capture(uris: List[str], budget, deadline: Optional[float] = None) -> Dict[str, dict]:
        # ``budget`` is the controller's one CaptureBudget for the run;
        # ``deadline`` is seconds from now after which no fetch starts.
        try:
            from app.services.wiley_source_capture import capture_for
        except Exception as e:  # noqa: BLE001  (Part A not deployed yet)
            raise RuntimeError(f"wiley_source_capture.capture_for not available: {e}")
        return await _maybe_await(capture_for(uris, budget=budget, deadline=deadline))

    def capture_text(cap: dict) -> Optional[str]:
        if cap.get("text"):
            return cap["text"]
        if cap.get("id") is not None:
            try:
                r = ws._one("SELECT * FROM wiley_source_captures WHERE id = :i", {"i": cap["id"]})
            except Exception:  # noqa: BLE001
                r = None
            if r and r.get("text"):
                return r["text"]
            if r and (r.get("method") == "stored_raw" or not r.get("text")):
                txt = (ws._one("SELECT raw_markdown FROM raw_articles WHERE uri = :u", {"u": r.get("uri")}) or {}
                       ).get("raw_markdown")
                # The stored page may have changed since the capture: only the
                # same text (by hash) counts.
                if txt and r.get("text_hash") in (hashlib.sha256(txt.encode("utf-8")).hexdigest(), None):
                    return txt
        return None

    async def extract(topic: str, uris: List[str], protocol: dict, run_id: Optional[str],
                      captures: Optional[dict] = None) -> dict:
        from app.services.wiley_event_extraction import extract_events_for_articles
        known = ws.known_articles(uris)
        arts = [{"uri": u, "title": (known.get(u) or {}).get("title") or "",
                 "summary": (known.get(u) or {}).get("summary") or "",
                 "publication_date": (known.get(u) or {}).get("publication_date"),
                 "news_source": (known.get(u) or {}).get("news_source")} for u in uris]
        start, as_of = wes.window_bounds(protocol)
        # Row state before, so rows the upsert merged a new reading into
        # count as touched, not only new rows.
        before = {int(e["id"]): canonical_json(e) for e in events(topic)}
        # Passing the captures switches on passage grounding (Part A).
        res = await _maybe_await(extract_events_for_articles(
            db, topic, ws.assessment(topic), arts, cadence=cadence, period_label=period_label,
            protocol={protocol["scenario_name"]: protocol},
            retrieval={"kind": "assessment_capture", "run_id": run_id}, not_before=start, as_of=as_of,
            captures=captures or None, use_captures=True, capture_budget=0)) or {}
        after = {int(e["id"]): canonical_json(e) for e in events(topic)}
        res["new_event_ids"] = sorted(set(after) - set(before))
        res["updated_event_ids"] = sorted(i for i in after if i in before and after[i] != before[i])
        res["event_ids"] = sorted(set(res["new_event_ids"]) | set(res["updated_event_ids"]))
        return res

    async def judge_links(topic: str, row_ids: List[int]) -> dict:
        from app.services.wiley_event_extraction import judge_event_links_for_topic
        return await judge_event_links_for_topic(db, topic, cadence=cadence, period_label=period_label,
                                                 row_ids=row_ids or None)

    def lock_reason(topic: str, scenario_key: str) -> Optional[str]:
        synth = ws._one("SELECT locked_keys FROM forecast_bundle_synthesis WHERE cadence = :c AND period_label = :p",
                        {"c": cadence, "p": period_label})
        if not synth:
            return None
        locked = _jsonish(synth.get("locked_keys"), []) or []
        if publication_locked(topic, scenario_key, locked):
            return f"{publication_path(topic, scenario_key)} is locked (forecast_bundle_synthesis.locked_keys)"
        return None

    def write_publication(topic: str, scenario_key: str, content: dict) -> Optional[dict]:
        synth = ws._one("SELECT locked_keys FROM forecast_bundle_synthesis WHERE cadence = :c AND period_label = :p",
                        {"c": cadence, "p": period_label})
        if not synth:
            raise RuntimeError(f"no forecast_bundle_synthesis row for {cadence} {period_label}")
        why = lock_reason(topic, scenario_key)
        if why:
            # An analyst lock covers this record: leave it as it is.
            return {"skipped": why}
        r = ws._one(
            "UPDATE forecast_bundle_synthesis SET payload = jsonb_set(jsonb_set(COALESCE(payload, '{}'::jsonb), "
            "'{scenario_assessments}', COALESCE(payload -> 'scenario_assessments', '{}'::jsonb) || "
            "jsonb_build_object(CAST(:t AS text), COALESCE(payload -> 'scenario_assessments' -> CAST(:t AS text), "
            "'{}'::jsonb)), true), ARRAY['scenario_assessments', CAST(:t AS text), CAST(:k AS text)], "
            "CAST(:v AS jsonb), true), updated_at = now() WHERE cadence = :c AND period_label = :p RETURNING 1 AS ok",
            {"t": topic, "k": scenario_key, "v": json.dumps(content, default=str), "c": cadence, "p": period_label})
        if not r:
            raise RuntimeError(f"no forecast_bundle_synthesis row for {cadence} {period_label}")
        return None

    def usage(start: datetime, end: datetime) -> dict:
        rows = ws._all("SELECT use_case, model, count(*) AS calls, sum(prompt_tokens) AS prompt_tokens, "
                       "sum(completion_tokens) AS completion_tokens, sum(cost_usd) AS cost_usd FROM llm_usage_log "
                       "WHERE created_at BETWEEN :a AND :b AND (use_case LIKE 'services.wiley_%' OR use_case LIKE "
                       "'app.services.wiley_%') GROUP BY 1, 2 ORDER BY 1",
                       {"a": start, "b": end})
        return {"rows": [{k: (float(v) if k == "cost_usd" and v is not None else v) for k, v in r.items()}
                         for r in rows],
                "cost_usd": round(sum(float(r.get("cost_usd") or 0) for r in rows), 4)}

    def assessment_limits(topic: str) -> List[str]:
        from app.services.forecast_assessment_service import latest_assessment_limits
        a = ws.assessment(topic) or {}
        return latest_assessment_limits(db, a.get("topic") or topic)

    return Deps(store=store, protocols=protocols, build_protocol=build_protocol, research=research, events=events,
                capture=capture, capture_text=capture_text, extract=extract, judge_links=judge_links,
                call_model=_model_call, write_publication=write_publication, usage=usage, revision=_git_revision,
                prompt_info=_prompt_info, usage_wait_s=6.0, assessment_limits=assessment_limits,
                locked=lock_reason)
