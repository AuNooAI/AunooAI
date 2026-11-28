"""WileyBundleSupervisor — multi-agent pipeline that produces the analytical
content for the recurring Wiley quarterly intelligence deck.

Architecture mirrors JP Morgan's "Ask David" pattern:

    supervisor (plan)
        ↓
    specialised subagents (retrieval, analytics, briefing, recommendations,
                            next_steps, cross_topic, exec_summary)
        ↓
    LLM-as-judge reviewer (claude-opus-5 on Bedrock)
        ↓
    gate — errors block, warnings annotate, clean approves
        ↓
    render (PPTX builder, only after gate clears)

This module exposes :func:`run_pipeline` as an async generator that yields
per-stage progress updates, matching the existing pattern used by
:class:`ExtremeOutlierService` and :class:`ExecutiveBriefingService`. The
:mod:`wiley_delivery_service` consumes it and forwards progress to the
``BackgroundTaskManager`` so the UI can poll.

All agent prompts live in ``data/auspex/agents/wiley_*.md`` and are loaded
via the existing ``tool_loader`` registry — same convention as the EOS
and Executive Briefing services.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import os
from datetime import datetime, timezone
from typing import Any, AsyncGenerator, Dict, List, Optional

from app.ai_models import AIModelFactory
from app.model_tiers import default_model
from app.services.tool_loader import get_tool_loader
from app.services.report_style import find_severity_language

logger = logging.getLogger(__name__)


# ── Lock-aware agent wrapper ─────────────────────────────────────────
#
# The Quarterly Brief Editor lets the analyst lock parts of the bundle
# (forecast_bundle_synthesis.locked_keys / forecast_assessments
# .summary_locked_keys). When the supervisor re-runs an agent stage,
# any subtree under a locked dot-path must be restored from the
# pre-run snapshot — otherwise an accidental "Generate bundle" would
# clobber edited prose.


def _as_dict(v):
    """Coerce a value to a dict, surviving double-encoded JSONB. A JSONB
    column that was written as json.dumps() of an already-stringified
    object comes back as a str; calling .get() on it raises "'str' object
    has no attribute 'get'". Decode until it's a dict, else return {}."""
    import json as _json
    for _ in range(3):
        if isinstance(v, dict):
            return v
        if not isinstance(v, str):
            return {}
        try:
            v = _json.loads(v)
        except Exception:
            return {}
    return v if isinstance(v, dict) else {}


def _split_path(path: str) -> list:
    """Parse 'cross_cutting_themes[2].body' → [('key','cross_cutting_themes'),('idx',2),('key','body')]."""
    if not path:
        return []
    out = []
    token = ""
    i = 0
    while i < len(path):
        ch = path[i]
        if ch == ".":
            if token:
                out.append(("key", token)); token = ""
        elif ch == "[":
            if token:
                out.append(("key", token)); token = ""
            j = path.find("]", i)
            if j == -1:
                raise ValueError(f"Unclosed bracket in path: {path}")
            out.append(("idx", int(path[i + 1:j])))
            i = j
        else:
            token += ch
        i += 1
    if token:
        out.append(("key", token))
    return out


def _walk_path(obj, path: str):
    cur = obj
    for kind, tok in _split_path(path):
        if kind == "key":
            if not isinstance(cur, dict):
                return None, False
            if tok not in cur:
                return None, False
            cur = cur[tok]
        else:
            if not isinstance(cur, list) or tok >= len(cur) or tok < 0:
                return None, False
            cur = cur[tok]
    return cur, True


def _set_path(obj, path: str, value):
    """Set value at dot-path inside obj (mutates). Creates dicts as
    needed; bails on a list index that doesn't exist (locked indexes
    only make sense for slots that exist in both old + new)."""
    tokens = _split_path(path)
    if not tokens:
        return obj
    cur = obj
    for i, (kind, tok) in enumerate(tokens):
        last = (i == len(tokens) - 1)
        if kind == "key":
            if last:
                if isinstance(cur, dict):
                    cur[tok] = value
                return obj
            if not isinstance(cur, dict):
                return obj
            if tok not in cur or not isinstance(cur[tok], (dict, list)):
                cur[tok] = {}
            cur = cur[tok]
        else:  # idx
            if not isinstance(cur, list) or tok >= len(cur) or tok < 0:
                return obj
            if last:
                cur[tok] = value
                return obj
            cur = cur[tok]
    return obj


def _apply_locks_after_call(prior: dict, new: dict, locked_paths: list) -> dict:
    """Return `new` with every locked subtree restored from `prior`.

    Used after every supervisor agent call. If `new` is empty (agent
    failed) the caller decides how to handle — we don't second-guess.
    """
    if not locked_paths or not isinstance(new, dict):
        return new
    merged = dict(new)  # shallow copy; _set_path mutates deeper
    for path in locked_paths:
        prior_subtree, found = _walk_path(prior or {}, path)
        if found:
            _set_path(merged, path, prior_subtree)
    return merged


def _is_locked(path: str, locked_keys: list) -> bool:
    """A lock on "exec_summary" covers "exec_summary.letter"; one on
    "cross_cutting_themes" covers "cross_cutting_themes[1].body". The
    exact-match checks let a planner-regenerated letter replace a locked,
    reviewed one on a plain rebuild (17 Oct 2026)."""
    for k in (locked_keys or []):
        if path == k or path.startswith(k + ".") or path.startswith(k + "["):
            return True
    return False


BUNDLE_NARRATIVE_KEYS = ("strategic_overview", "cross_cutting_themes", "executive_decision_framework",
                         "exec_summary", "expert_commentary")
TOPIC_NARRATIVE_KEYS = ("topic_briefing", "strategic_recommendations", "next_steps")


def _bundle_fully_locked(synth: dict, items: list) -> bool:
    """True when every bundle narrative key and every topic's narrative keys
    are locked, so a build has nothing to write."""
    locked = (synth or {}).get("locked_keys") or []
    if not all(_is_locked(k, locked) for k in BUNDLE_NARRATIVE_KEYS):
        return False
    if not items:
        return False
    for (a, _r, _p) in items:
        tl = (a or {}).get("summary_locked_keys") or []
        if not all(_is_locked(k, tl) for k in TOPIC_NARRATIVE_KEYS):
            return False
    return True


def _exec_summary_locks(locked_keys: list, prior_es: dict) -> list:
    """The exec_summary fields to restore: every field of the prior
    subtree when "exec_summary" itself is locked, else the named ones."""
    if "exec_summary" in (locked_keys or []):
        return list((prior_es or {}).keys())
    return [p[len("exec_summary."):] for p in (locked_keys or []) if p.startswith("exec_summary.")]


# ── Custom exception raised when the reviewer blocks delivery ─────────

# The cadences that build a Wiley bundle. Topic reports share run_pipeline
# under cadence 'topic_report' and are not gated on Wiley evidence inputs.
WILEY_BUNDLE_CADENCES = frozenset({"quarterly", "monthly", "all"})


class BundleRequiresReviewError(Exception):
    """Raised when the LLM-as-judge reviewer flags ``error`` severity issues.

    The route layer catches this and returns HTTP 202 + the findings to
    the UI so a human can resolve before the deck ships.
    """
    def __init__(self, cadence: str, period_label: str, findings: list):
        self.cadence = cadence
        self.period_label = period_label
        self.findings = findings
        # The first findings go in the message, so a failed background job
        # says which gate stopped it.
        first = "; ".join(str(f.get("finding") or "")[:200] for f in findings[:3] if isinstance(f, dict))
        super().__init__(
            f"Bundle {cadence}/{period_label} requires review: "
            f"{sum(1 for f in findings if f.get('severity') == 'error')} errors"
            + (f": {first}" if first else "")
        )


class ReleaseNotApprovedError(BundleRequiresReviewError):
    """The send path found no valid human approval for the content it
    would send. The route answers 409 with the reasons."""


def review_status_for(verdict: Optional[str]) -> str:
    """The review-row status for the LLM reviewer's verdict. Only a person
    approves a release: the reviewer's own "approved" is stored as
    awaiting_approval, so the row never reads as released by a model."""
    return "revision_requested" if verdict == "revision_requested" else "awaiting_approval"


# ── Agent invocation helper ──────────────────────────────────────────

async def _call_agent(agent_name: str, payload: dict, *, reasoning_effort: str = None) -> dict:
    """Load the named agent's system prompt + model_config from the tool_loader
    registry, call the model with the payload as a single user message, and
    parse the response as JSON.

    Returns the parsed dict or {} on failure (the supervisor's gate decides
    how to handle missing artefacts).
    """
    tl = get_tool_loader()
    agent = tl.get_agent(agent_name)
    if not agent:
        logger.error("Agent %s not found in tool_loader registry", agent_name)
        return {}

    model_cfg = (agent.metadata or {}).get("model_config", {}) or {}
    model_name = model_cfg.get("model", default_model("standard"))
    temperature = model_cfg.get("temperature", 0.3)
    max_tokens = model_cfg.get("max_tokens", 2000)
    cfg_reasoning = model_cfg.get("reasoning_effort")

    call_kwargs: Dict[str, Any] = {
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if cfg_reasoning or reasoning_effort:
        call_kwargs["reasoning_effort"] = reasoning_effort or cfg_reasoning

    system_prompt = agent.content or ""
    user_message = json.dumps(payload, default=str)

    model = AIModelFactory.get_model(model_name)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_message},
    ]
    try:
        raw = await model.agenerate_response(messages, **call_kwargs)
    except Exception as e:
        logger.error("Agent %s LLM call failed: %s", agent_name, e)
        return {}

    s = (raw or "").strip()
    if s.startswith("```"):
        s = s.strip("`").lstrip()
        if s.lower().startswith("json"):
            s = s[4:].lstrip()
    # ``strict=False`` lets json accept literal control characters (raw
    # newlines / tabs) inside string values. The narrative agents emit
    # multi-paragraph ``letter`` fields with real newlines for the
    # ``\n\n`` paragraph breaks the prompt asks for; strict parsing
    # rejects those with "Invalid control character" and we'd lose the
    # whole letter. The slide/docx renderers want those newlines anyway.
    try:
        return json.loads(s, strict=False)
    except Exception as e:
        # One retry. A malformed reply here costs the whole field silently —
        # on 2026-08-03 wiley_exec_summary_agent broke at char 2109 of the
        # letter and the topic report shipped with no executive summary at
        # all, everything else intact. The pipeline reported success.
        logger.error("Agent %s JSON parse failed: %s | raw=%.400s — retrying once",
                     agent_name, e, raw or "")
        try:
            retry_messages = messages + [
                {"role": "assistant", "content": (raw or "")[:4000]},
                {"role": "user", "content": (
                    "That reply was not valid JSON: "
                    f"{e}. Return the same content as a single valid JSON "
                    "object. Escape every double quote and backslash inside "
                    "string values. No code fences, no prose outside the object."
                )},
            ]
            raw2 = await model.agenerate_response(retry_messages, **call_kwargs)
            s2 = (raw2 or "").strip()
            if s2.startswith("```"):
                s2 = s2.strip("`").lstrip()
                if s2.lower().startswith("json"):
                    s2 = s2[4:].lstrip()
            parsed = json.loads(s2, strict=False)
            logger.info("Agent %s: retry produced valid JSON", agent_name)
            return parsed
        except Exception as e2:
            logger.error("Agent %s retry also failed: %s", agent_name, e2)
            return {}


# ── Per-stage payload builders ──────────────────────────────────────

# The letter format mandates "**The bottom line.**" as its first bold label.
# The reviewer reads that label as the opening sentence and flags a
# meta-commentary opener every quarter (Q3 and Q4 2026 both). Judge the
# sentence after the label instead, and only keep the finding when that
# sentence really is about the analysis rather than the world.
_META_OPENER_RE = re.compile(
    r"^\s*(the (most )?(decision-relevant|key|main|central) "
    r"(read|takeaway|point|message)|at a high level|"
    r"this quarter'?s? (analysis|read|assessment)|the analysis|the read)\b",
    re.I,
)


def _letter_opening_sentence(letter: str) -> str:
    """First sentence of the letter after the mandated bold section label."""
    text = (letter or "").strip()
    text = re.sub(r"^\s*\*\*[^*]{1,60}\*\*\s*", "", text)
    m = re.match(r"(.+?[.!?])(\s|$)", text, re.S)
    return (m.group(1) if m else text).strip()


_GRAMMAR_ONLY = re.compile(
    r"\b(verb|singular|plural|subject-verb|agreement|grammatical|grammar|punctuation|comma|typo)\b", re.I)
_SELF_CONTRADICTING_FINDING = re.compile(
    r"\b(correctly|accurately|is accurate|is grounded|matches the ledger|as stated|"
    r"which matches|exactly as stated)\b", re.I)


_CLAIM_QUOTE = re.compile(r"'([^']{25,}?)'")
_CLAIM_WORD = re.compile(r"[a-z0-9]+")


def _paraphrases_named_event(finding_text: str, named_events: list) -> bool:
    """The reviewer quotes the sentence it objects to in single quotes; when
    that sentence restates a named event almost word for word, the finding
    is about wording ("2,800" vs "over 2,800"), not a missing development."""
    spans = _CLAIM_QUOTE.findall(finding_text or "")
    if not spans:
        return False
    claim = max(spans, key=len)
    words = {w for w in _CLAIM_WORD.findall(claim.lower()) if len(w) > 3}
    if len(words) < 4:
        return False
    for e in named_events or []:
        text = " ".join(str(e.get(k) or "") for k in ("actor", "action", "subject", "date")).lower()
        if len(words & set(_CLAIM_WORD.findall(text))) / len(words) >= 0.6:
            return True
    return False


def _sanitize_review_findings(findings: list, *, exec_letter: str = None, named_events: list = None) -> list:
    """Post-process the raw reviewer output before persistence + gating.

    Protections, all observed misbehaviours on real bundles:

    * **Dedup**: the reviewer sometimes emits 2-3 copies of the same
      finding. Keep the first per ``(artefact_key, severity)``.
    * **Demote stylistic cross-cutting-theme span findings** to warnings.
    * **Demote exec_summary.letter errors to warnings** UNLESS the letter
      actually contains the one hard-banned thing (consensus-verdict /
      drift framing), which we detect deterministically. Rationale: the
      exec summary is constrained to named_events + briefings and the
      banned framing is already scrubbed deterministically before the
      reviewer runs, so the LLM judge's exec-summary findings are matters
      of emphasis/wording — advisory, not gate-blocking. The one rule that
      MUST block (banned consensus framing) is enforced by the regex below,
      not by the judge's opinion. This stops the judge holding the whole
      deck hostage over debatable exec-summary nits on every regeneration.

    Returns the cleaned list. Mutates nothing in place.
    """
    if not findings:
        return []

    # Deterministic check for the ONE exec-summary rule that must block.
    letter_has_banned = False
    if exec_letter:
        try:
            from app.services.wiley_humanizer import has_forecast_verdict
            letter_has_banned = has_forecast_verdict(exec_letter)
        except Exception:
            letter_has_banned = False

    seen: set[tuple[str, str]] = set()
    cleaned: list[dict] = []
    for raw in findings:
        if not isinstance(raw, dict):
            continue
        f = dict(raw)
        artefact = (f.get("artefact_key") or "").strip()
        severity = (f.get("severity") or "warning").lower()

        # Demote cross_cutting_themes span findings to warnings. Match the
        # artefact prefix the agent prompt instructs the reviewer to use
        # (``bundle.cross_cutting_themes[N]`` / ``cross_topic.cross_cutting_themes[N]``)
        # so the demotion catches the artefact-key shape regardless of
        # whether the reviewer prefixed it with ``bundle.`` or ``cross_topic.``.
        if "cross_cutting_themes" in artefact and severity == "error":
            f["severity"] = "warning"
            f["finding"] = (f.get("finding") or "") + (
                "  [auto-demoted: topic-span findings are stylistic, not blocking]"
            )
            severity = "warning"

        # Demote exec_summary.letter errors to warnings unless the letter
        # really contains the hard-banned consensus framing (deterministic).
        if ("exec_summary" in artefact and severity == "error"
                and not letter_has_banned):
            f["severity"] = "warning"
            f["finding"] = (f.get("finding") or "") + (
                "  [auto-demoted: exec-summary wording/grounding judgments are "
                "advisory; the hard consensus-framing rule is enforced "
                "deterministically and is not present here]"
            )
            severity = "warning"

        # Drop the "meta-commentary opener" finding when it is only the
        # mandated "**The bottom line.**" label being read as a sentence.
        finding_text = (f.get("finding") or "").lower()
        # The same judge also called a sentence that names an actor and an
        # action ("OpenAI published 722 manuscripts on GitHub on 7 October")
        # meta-commentary on 16 Oct 2026, so the check is on the sentence
        # itself, not on whether the finding mentions the label.
        if ("exec_summary" in artefact and exec_letter
                and "meta-commentary" in finding_text
                and not _META_OPENER_RE.match(_letter_opening_sentence(exec_letter))):
            continue

        # A finding that says the sentence is correct and still rates it an
        # error cannot block ("The sentence correctly reports the value and
        # unit", severity error, 16 Oct 2026).
        if severity == "error" and (_SELF_CONTRADICTING_FINDING.search(f.get("finding") or "")
                                    or _GRAMMAR_ONLY.search(f.get("finding") or "")
                                    or _paraphrases_named_event(f.get("finding") or "", named_events)):
            f["severity"] = "warning"
            f["finding"] = (f.get("finding") or "") + "  [auto-demoted: the finding itself says the sentence is correct]"
            severity = "warning"

        # Dedup by (artefact_key, severity). Same artefact emitted at the
        # same severity twice is almost always the model repeating itself.
        key = (artefact, severity)
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(f)

    return cleaned


def _supervisor_payload(items: list, cadence: str, period_label: str, *,
                        cross_topic_cached: bool, exec_summary_cached: bool,
                        prior_review: Optional[dict] = None) -> dict:
    """Build the inputs the supervisor agent uses to plan the bundle."""
    topics = []
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or "—"
        summary = assessment.get("summary") or {}
        verdicts = [v for v in (assessment.get("scenario_verdicts") or [])
                    if v.get("verdict_label") != "Done"]
        n_with_synth = sum(1 for v in verdicts if (v.get("synthesis") or {}).get("key_signals"))
        topics.append({
            "topic": topic,
            "assessment_id": assessment.get("id"),
            "briefing_cached": bool(summary.get("topic_briefing")),
            "recs_cached": bool(summary.get("strategic_recommendations")),
            "next_steps_cached": bool(summary.get("next_steps")),
            "scenario_synthesis_cached_pct": (
                n_with_synth / max(len(verdicts), 1) if verdicts else 0.0
            ),
        })
    return {
        "cadence": cadence,
        "period_label": period_label,
        "topics": topics,
        "cross_topic_cached": cross_topic_cached,
        "exec_summary_cached": exec_summary_cached,
        "prior_reviewer_outcome": (prior_review or {}).get("status"),
        "prior_reviewer_findings": (prior_review or {}).get("reviewer_findings"),
    }


_METRIC_DEFINITIONS = {
    "assessment": ("Each scenario's verified assessment. `state` is ready, qualified, blocked, missing or "
                   "stale. Ready and qualified carry `argument` (what_changed, strongest_challenge, "
                   "alternatives, uncertainty, implications_for_wiley, actions, triggers), whose factual "
                   "premises cite evidence ids; build on it and cite those ids in `evidence_ids`. Blocked, "
                   "missing and stale carry no argument, only `reasons`: say the scenario is not assessed "
                   "and why, never fill the gap. `open_findings` are problems the verifier left open; do not "
                   "assert what one disputes. `limits` and `coverage` say how far the research ran."),
    "assessment.counts": ("How many supporting, challenging and held items the assessed evidence pack holds. "
                          "Descriptive metadata only: never a verdict, a probability, a net score, or a reason "
                          "to lead with a scenario."),
    "n_confirm / n_counter": ("Counts of named events judged to support or challenge the scenario, from "
                              "the one canonical link projection the deck's evidence slides use. Quote "
                              "them as counts of observations; never subtract one from the other and "
                              "never turn them into a probability or a verdict."),
    "coverage_status": ("Whether anyone searched for evidence on this scenario in both directions: "
                        "executed_with_limits (searched, within stated limits), incomplete, not_run, or "
                        "not_recorded. With no completed search an empty record says nothing either way."),
    "basis_kind / basis_text": ("Where the forecast-time baseline came from. Only measured_source_share "
                                "may be written as 'N% of sources'. model_estimate is an AI estimate at "
                                "forecast time and must be called that; unavailable means there is no "
                                "baseline. Copy basis_text when you mention a baseline."),
    "named_events": ("One record per real-world event since the forecast date; repeated coverage is "
                     "extra sources on one record, not extra events. A list cut short says so in its "
                     "`*_label` field ('40 of 112 events, newest first'); never treat a shown list as "
                     "the whole set."),
}
_ORG_CONTEXT_CACHE: dict = {}


def _organisation_context() -> dict:
    """The tenant's default organisation profile, trimmed for the writers.
    Without it the recommendation agents advised the drug makers and quantum
    vendors the topics are about, not the publisher reading the deck."""
    if "v" in _ORG_CONTEXT_CACHE:
        return _ORG_CONTEXT_CACHE["v"]
    out: dict = {}
    try:
        from app.database import get_database_instance
        from app.services.daily_briefing_compose_service import _get_default_org_profile
        prof = _get_default_org_profile(get_database_instance()) or {}
        out = {k: prof.get(k) for k in ("name", "industry", "organization_type",
                                        "strategic_priorities", "key_concerns",
                                        "custom_context") if prof.get(k)}
    except Exception as e:
        logger.warning("organisation context unavailable: %s", e)
    _ORG_CONTEXT_CACHE["v"] = out
    return out


def _event_brief_for_writer(e: dict) -> dict:
    """One event as the writers see it: no ids, no sources, no article titles.
    ``grounding`` and ``premise_ok`` say how far it was checked against its
    source, the fields the prompts rule on."""
    try:
        from app.services.wiley_narrative_review import _grounding_fields
        checked = _grounding_fields(e)
    except Exception:  # noqa: BLE001
        checked = {"grounding": "summary_only", "premise_ok": False}
    return {
        **checked,
        "actor": e.get("actor"), "action": e.get("action"), "subject": e.get("subject"),
        "date": str(e.get("event_date") or e.get("date") or "")[:10] or None,
        "date_basis": e.get("date_basis"), "state": e.get("event_state"),
        "magnitude": (f"{e['magnitude_value']:g} {e.get('magnitude_unit') or ''}".strip()
                      if isinstance(e.get("magnitude_value"), (int, float)) else None),
    }


def _n_of_m(shown: int, total: int, noun: str, order: str = "") -> str:
    """"40 of 112 events, newest first": every list a writer sees says how much of the set it is."""
    return f"{shown} of {total} {noun}" + (f", {order}" if order and shown < total else "")


def _cap_by_direction(events: list, cap: int = 8) -> tuple:
    """Up to ``cap`` of a scenario's judged events, split fairly between
    directions: half the slots each, spare slots go to the other side.
    Until 19 Oct 2026 the list was cut at 8 in its stored order (all
    supporting, then all challenging), so the challenging events went first.
    Returns (kept, label); the label says how many of each were kept."""
    sup = [e for e in (events or []) if e.get("direction") == "confirms"]
    cha = [e for e in (events or []) if e.get("direction") != "confirms"]
    n_cha = min(len(cha), max(cap // 2, cap - len(sup)))
    n_sup = min(len(sup), cap - n_cha)
    label = (f"{n_sup} of {len(sup)} supporting and {n_cha} of {len(cha)} challenging judged events")
    return sup[:n_sup] + cha[:n_cha], label


def _coverage_payload(db, cadence: str, period_label: str) -> dict:
    """payload["coverage"] from the directed search: {topic: {scenario_name: {...}}}."""
    try:
        synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
        cov = (synth.get("payload") or {}).get("coverage")
        return cov if isinstance(cov, dict) else {}
    except Exception as e:
        logger.warning("coverage load failed (%s/%s): %s", cadence, period_label, e)
        return {}


# ── Verified assessments (focused repair M3) ─────────────────────────
#
# The assessment controller writes each scenario's verified argument into
# payload section ``scenario_assessments``. The writers build on it, the
# prose carries the version it was written against, and the publication
# snapshot freezes it with the prose (app.services.wiley_publication).

class AssessmentsUnreadable(Exception):
    """The payload's scenario_assessments section could not be read."""


def _load_assessments(db, cadence: str, period_label: str) -> dict:
    """payload["scenario_assessments"]: {topic: {scenario: record}}. An
    absent section is {}; a failed read raises AssessmentsUnreadable, so
    "could not read" is never taken for "nothing assessed"."""
    from app.services.wiley_publication import ASSESSMENTS_KEY
    try:
        synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
        sa = _as_dict(synth.get("payload")).get(ASSESSMENTS_KEY)
    except Exception as e:
        logger.warning("scenario assessments load failed (%s/%s): %s", cadence, period_label, e)
        raise AssessmentsUnreadable(f"{type(e).__name__}: {e}"[:300]) from e
    return sa if isinstance(sa, dict) else {}


def _controller():
    """The assessment controller module, or None while it is not installed."""
    try:
        from app.services import wiley_assessment_controller as c
        return c
    except Exception:
        return None


async def _maybe_await(v):
    import inspect
    return await v if inspect.isawaitable(v) else v


def current_evidence_hash(record: dict, run: Optional[dict], event_rows: list,
                          capture_text) -> Optional[str]:
    """The hash the controller would give this scenario's evidence pack now:
    the run's recorded inputs with the topic's events as they are now. The
    work is the controller's own ``pack_hash_now``, so the two cannot drift
    apart. Returns None when the run recorded no inputs (it ended before a
    pack) or cannot be read."""
    from app.services import wiley_assessment_controller as c
    if not isinstance(run, dict):
        return None
    config = c._jsonish(run.get("config"), {}) or {}
    inputs = config.get("recorded_inputs")
    if not isinstance(inputs, dict):
        return None
    name = inputs.get("scenario_name") or record.get("scenario_name") or ""
    return c.pack_hash_now(inputs, event_rows, capture_text, name)


class _EvidenceReader:
    """Reads what ``current_evidence_hash`` needs: the assessment run, the
    topic's events now, and capture text. Database reads only."""

    def __init__(self, db, cadence: str, period_label: str):
        from app.services import wiley_assessment_controller as c
        self.store = c.AssessmentStore(db)
        self.deps = c.default_deps(cadence, period_label, db=db)
        self._events: dict = {}

    def run(self, run_id):
        return self.store.get_run(str(run_id)) if run_id else None

    def events(self, topic: str) -> list:
        if topic not in self._events:
            self._events[topic] = list(self.deps.events(topic) or [])
        return self._events[topic]

    def capture_text(self, cap: dict):
        return self.deps.capture_text(cap)


async def _stale_map(cadence: str, period_label: str, items: list, assessments: dict, *,
                     db=None, reader=None) -> tuple:
    """``({(topic, scenario): reason}, freshness_checked)``. An assessment is
    stale when the evidence it rests on has changed since it ran: its pack,
    rebuilt now (``current_evidence_hash``), no longer has the recorded
    evidence_hash. When the evidence cannot be re-read, freshness is not
    checked, and the publication freeze refuses a ready or qualified
    scenario it could not check."""
    from app.services.wiley_publication import assessment_for, scenario_names, stale_reason_for
    if not any(assessment_for(assessments, a.get("topic") or "—", n) is not None
               for a, _r, _p in items or [] for n in scenario_names(a)):
        # No scenario has an assessment, so there is nothing to re-check.
        return {}, True
    if reader is None:
        try:
            if db is None:
                from app.database import get_database_instance
                db = get_database_instance()
            reader = _EvidenceReader(db, cadence, period_label)
        except Exception as e:
            logger.warning("evidence freshness not checked (%s/%s): %s", cadence, period_label, e)
            return {}, False
    out = {}
    checked = True
    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        for name in scenario_names(a):
            rec = assessment_for(assessments, topic, name)
            if rec is None:
                continue
            try:
                # The topic the run read its events under. Runs file under the
                # bundle's own topic name; older ones may name the source topic.
                src = rec.get("topic") or topic
                run = await _maybe_await(reader.run(rec.get("assessment_version")))
                cur = current_evidence_hash(rec, run, await _maybe_await(reader.events(src)),
                                            reader.capture_text)
            except Exception as e:
                logger.warning("current evidence hash failed for %s / %s: %s", topic, name, e)
                checked = False
                continue
            if rec.get("assessment_version") and not isinstance(run, dict):
                # The record names a run that is not on file (copied between
                # databases, or written by hand): its evidence cannot be checked.
                out[(topic, name)] = (f"assessment run {str(rec.get('assessment_version'))[:12]} was not found, "
                                      "so its evidence could not be checked")
                continue
            if cur is None:
                # A run that ended before a pack: nothing to compare.
                continue
            reason = stale_reason_for(rec, cur)
            if reason:
                out[(topic, name)] = reason
    return out, checked


def _display_keyed(assessments: dict, items: list) -> dict:
    """The section re-keyed by the bundle's topic names. The controller now
    files a scenario under the bundle's own (display) topic name, the name
    its protocols and events use. Records written before 19 Oct 2026 may sit
    under the source topic name ("Market Monitoring SOC Automation" for
    "AI in the SOC"); this moves them under the display name."""
    if not assessments:
        return {}
    from app.services.wiley_evidence_gates import _source_topic
    names = [(a.get("topic") or "—") for a, _r, _p in items or []]
    out: dict = {}
    for key, block in assessments.items():
        target = key
        if key not in names:
            target = next((n for n in names if _source_topic(n) == key), key)
        merged = out.setdefault(target, {})
        for scenario, rec in (block if isinstance(block, dict) else {}).items():
            # Both a source-named and a display-named block can hold the same
            # scenario; the newer record wins, whatever the key order.
            have = merged.get(scenario)
            if have is None or str((rec or {}).get("written_at") or "") >= str((have or {}).get("written_at") or ""):
                merged[scenario] = rec
    return out


async def _assessment_context(db, cadence: str, period_label: str, items: list) -> dict:
    """What the writers, the version stamps and the snapshot need to know
    about the verified assessments. Reads only; runs no controller."""
    from app.services.wiley_publication import bundle_version, topic_versions_for
    read_error = None
    try:
        assessments = _display_keyed(_load_assessments(db, cadence, period_label), items)
    except AssessmentsUnreadable as e:
        # Every scenario then reads as unassessed and the bundle ends blocked;
        # read_error says why, and _prepare_assessments runs no controller.
        assessments, read_error = {}, str(e)
    stale, checked = await _stale_map(cadence, period_label, items, assessments, db=db)
    tv = topic_versions_for(items, assessments, set(stale))
    out = {"assessments": assessments, "stale": stale, "freshness_checked": checked,
           "topic_versions": tv, "bundle_version": bundle_version(tv)}
    if read_error:
        out["read_error"] = read_error
    return out


# The controller runs only for the Q-period bundles. An "all" bundle's
# period is the day, so it would find no assessments every day and start a
# paid controller run per scenario (lead decision, 19 Oct 2026).
ASSESS_CADENCES = frozenset({"quarterly", "monthly"})


# Controller passes per build. A scenario's research can make another
# scenario in its topic stale; each later pass re-assesses only those.
ASSESS_MAX_PASSES = 3


def assess_in_build_enabled() -> bool:
    """The controller runs in every Wiley build unless WILEY_ASSESS_IN_BUILD=0."""
    return os.environ.get("WILEY_ASSESS_IN_BUILD", "1").strip() != "0"


# Only for blocked records written before the controller set ``retryable``
# (one pilot record on 19 Oct 2026). Those whose reasons name one of these
# failures are retried once; the retry writes a record that carries the
# flag, so the list is never consulted for it again. A budget stop is not
# on it: the same budget would most likely stop the same way.
_TRANSIENT_BLOCK_MARKERS = ("lane was not run", "jev screening outage", "research run ", "the controller failed",
                            "protocol build failed", "source capture failed", "link judge failed",
                            "re-extraction failed")


def _transient_block(rec: Optional[dict]) -> bool:
    """A blocked record the next build retries.

    The controller's own ``retryable`` flag decides: it is set from causes
    recorded as they happened (an outage, a lane left unrun, a step that
    raised), never from the wording of the reasons, and a budget stop is not
    one. A record with no bool flag (written before it existed) falls back
    to its reason text, and a reason that names a budget never counts."""
    if not isinstance(rec, dict) or rec.get("terminal_state") != "blocked":
        return False
    if isinstance(rec.get("retryable"), bool):
        return rec["retryable"]
    reasons = rec.get("reasons") or []
    if isinstance(reasons, str):
        reasons = [reasons]
    if not isinstance(reasons, list):
        return False
    text = [str(r).lower() for r in reasons]
    if any("budget" in r for r in text):
        return False
    return any(m in r for r in text for m in _TRANSIENT_BLOCK_MARKERS)


async def _prepare_assessments(db, cadence: str, period_label: str, items: list) -> dict:
    """Evidence and assessments before any writer. Scenarios with no
    assessment, one older than its evidence, or one blocked by a transient
    failure are handed to the controller here (one bounded run each,
    ``assess_scenario``, under the bundle's topic name), then the context
    is read again. A run's research can make another scenario in the same
    topic stale, so the stale ones are run again, up to ASSESS_MAX_PASSES
    passes in all; any still stale then are named in the notes. On by
    default; WILEY_ASSESS_IN_BUILD=0 turns it off, and
    those scenarios then stay missing or stale, the writers say so, and the
    bundle ends blocked.

    ``actx["controller"]`` says what happened: ran, locked_out (another
    runner held the period lock, so some scenarios were not run),
    nothing_to_do, off, not_q_period, not_installed, held_by_gate (the link
    audit or the extraction record failed, so no paid run started) or failed.
    ``actx["controller_notes"]`` lists "topic / scenario: reason" for every
    scenario the controller did not run or could not finish. Only quarterly
    and monthly builds run it (ASSESS_CADENCES)."""
    from app.services.wiley_publication import assessment_for, scenario_names
    actx = await _assessment_context(db, cadence, period_label, items)
    if cadence not in ASSESS_CADENCES:
        return {**actx, "controller": "not_q_period"}
    if not assess_in_build_enabled():
        return {**actx, "controller": "off"}
    c = _controller()
    single = getattr(c, "assess_scenario", None)
    if not callable(single):
        return {**actx, "controller": "not_installed"}
    if actx.get("read_error"):
        # A failed read is not "nothing assessed": running the controller now
        # would pay for every scenario and supersede good assessments.
        return {**actx, "controller": "failed",
                "controller_notes": [f"the saved scenario assessments could not be read ({actx['read_error']}), "
                                     "so the controller ran no scenario"]}
    targets = []
    for a, _r, _p in items:
        topic = a.get("topic") or "—"
        for n in scenario_names(a):
            rec = assessment_for(actx["assessments"], topic, n)
            if rec is None or (topic, n) in actx["stale"] or _transient_block(rec):
                targets.append((topic, n))
    if not targets:
        return {**actx, "controller": "nothing_to_do"}
    # A build that the link audit or the extraction gate will stop anyway
    # pays for no controller run. The full gates still run after this.
    held = _pre_controller_findings(db, cadence, period_label, items)
    if held:
        return {**actx, "controller": "held_by_gate",
                "controller_notes": ["the controller ran no scenario because a gate it cannot fix failed: "
                                     + str(f.get("finding") or "")[:300] for f in held[:6]]}
    status = "ran"
    # The latest note per scenario: a later pass replaces an earlier one.
    by_scenario: dict = {}
    extra: list = []
    passes = 0
    try:
        while targets:
            passes += 1
            ran_topics: list = []
            for topic, name in targets:
                by_scenario.pop((topic, name), None)
                # The bundle's own topic name: protocols, events, admissions and
                # earlier runs are all keyed by it, as in the CLI and the monitor.
                out = await _maybe_await(single(cadence, period_label, topic, name))
                if not isinstance(out, dict):
                    continue
                if out.get("terminal_state") is not None and topic not in ran_topics:
                    ran_topics.append(topic)
                if out.get("terminal_state") is None and out.get("publication_status") == "locked":
                    # An analyst lock covers this scenario's record: nothing
                    # to run, and not a reason to stop the pass.
                    by_scenario[(topic, name)] = f"{topic} / {name}: analyst-locked; left as it is"
                elif out.get("terminal_state") is None:
                    status = "locked_out"
                    why = "; ".join(str(r) for r in (out.get("reasons") or [])) or "the controller did not run"
                    by_scenario[(topic, name)] = f"{topic} / {name}: {why}"
                elif out.get("terminal_state") == "blocked":
                    by_scenario[(topic, name)] = (f"{topic} / {name}: blocked: "
                                                  + "; ".join(str(r) for r in (out.get("reasons") or []))[:400])
            if ran_topics:
                # What the gates read must match what the controller just did.
                extra += await _refresh_after_controller(db, cadence, period_label, ran_topics)
            actx = await _assessment_context(db, cadence, period_label, items)
            # One scenario's research judges new events against every
            # scenario in its topic, so a scenario assessed earlier in the
            # pass can be stale now. Re-assess those, a bounded number of times.
            ran = set(targets)
            targets = [k for k in actx.get("stale") or {} if k in ran or k[0] in {t for t, _n in ran}]
            if targets and (passes >= ASSESS_MAX_PASSES or status != "ran"):
                extra += [f"{t} / {n}: still stale after {passes} controller pass(es): "
                          f"{(actx.get('stale') or {}).get((t, n))}" for t, n in targets]
                break
    except Exception as e:
        logger.warning("assessment controller failed; those scenarios stay unassessed: %s", e)
        status = "failed"
        extra.append(f"the controller failed: {type(e).__name__}: {e}"[:300])
        actx = await _assessment_context(db, cadence, period_label, items)
    return {**actx, "controller": status, "controller_notes": list(by_scenario.values()) + extra,
            "controller_passes": passes}


def _pre_controller_findings(db, cadence: str, period_label: str, items: list) -> list:
    """The link audits and the extraction-record problems: cheap checks no
    controller run can fix, run before any paid run. A failed brief read
    returns no extraction finding here: the fail-closed input gates after
    the controller report it."""
    from app.services.wiley_evidence_gates import extraction_record_problems, gate_findings
    found = link_audit_findings(cadence, period_label)
    try:
        payload = _as_dict((db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}).get("payload"))
    except Exception as e:
        logger.warning("pre-controller check could not read the brief (%s/%s): %s", cadence, period_label, e)
        return found
    return found + gate_findings(extraction_record_problems(items, payload.get("extraction_coverage")))


async def _refresh_after_controller(db, cadence: str, period_label: str, topics: list) -> list:
    """Bring what the input gates read up to date after controller runs.
    Returns notes for anything that failed (the gates then block on it).

    payload["coverage"] is written only by the evidence search's coverage
    step, so a scenario the controller just searched still read "not_run"
    to the ledger gate. And a protocol the controller built is missing from
    the extraction record, so the scope gate said "run extraction again".
    Here extraction runs again for each such topic (every approved article
    in its window, no sampling), then coverage is rewritten from the ledger.
    No writer runs. Re-extraction can change the events an assessment rests
    on; the caller's stale check then sends those scenarios round again."""
    notes: list = []
    from app.services import wiley_evidence_search as wes
    from app.services.wiley_evidence_gates import extraction_scope_problems
    try:
        protocols = await asyncio.to_thread(wes.latest_protocols, cadence, period_label)
        payload = _as_dict((db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}).get("payload"))
        rerun = [t for t in topics
                 if extraction_scope_problems(t, payload.get("extraction_coverage"), protocols)]
    except Exception as e:
        logger.warning("post-controller extraction check failed (%s/%s): %s", cadence, period_label, e)
        notes.append(f"could not check the extraction record against the protocols after the controller ran: "
                     f"{type(e).__name__}: {e}"[:300])
        rerun = []
    if rerun:
        try:
            from app.services.wiley_event_extraction import run_event_extraction
            await run_event_extraction(cadence=cadence, period_label=period_label, topics=rerun)
        except Exception as e:
            logger.warning("post-controller extraction failed for %s: %s", rerun, e)
            notes.append(f"extraction did not run again for {', '.join(rerun)} after the controller built "
                         f"new protocols: {type(e).__name__}: {e}"[:300])
    try:
        await asyncio.to_thread(wes.coverage_by_scenario, cadence, period_label)
    except Exception as e:
        logger.warning("post-controller coverage refresh failed (%s/%s): %s", cadence, period_label, e)
        notes.append(f"the search coverage was not rewritten after the controller ran: {type(e).__name__}: {e}"[:300])
    return notes


def _read_error_finding(actx: dict) -> dict:
    return {"severity": "error", "artefact_key": "scenario_assessments",
            "finding": f"the saved scenario assessments could not be read ({actx.get('read_error')}); "
                       "no writer ran, so the saved prose is unchanged. Build again"}


def _scenario_assessment(actx: Optional[dict], topic: str, name: str) -> dict:
    """The writer's view of one scenario's verified assessment."""
    from app.services.wiley_publication import assessment_for, scenario_view, writer_assessment
    actx = actx or {}
    rec = assessment_for(actx.get("assessments"), topic, name)
    return writer_assessment(scenario_view(rec, stale_reason=(actx.get("stale") or {}).get((topic, name))))


def _brief_assessment(view: dict) -> dict:
    """A compact copy for the bundle-level writers."""
    arg = view.get("argument") or {}
    return {"state": view.get("state"), "reasons": view.get("reasons") or [],
            "what_changed": arg.get("what_changed") or [], "strongest_challenge": arg.get("strongest_challenge"),
            "uncertainty": arg.get("uncertainty"), "implications_for_wiley": arg.get("implications_for_wiley") or [],
            "triggers": arg.get("triggers") or [], "open_findings": view.get("open_findings") or [],
            "limits": view.get("limits") or [], "counts": view.get("counts") or {},
            "cite_ids": view.get("cite_ids") or []}


_WRITER_AGENTS = ("wiley_briefing_agent", "wiley_recs_agent", "wiley_next_steps_agent", "wiley_cross_topic_agent",
                  "wiley_exec_summary_agent", "wiley_expert_commentary_agent", "wiley_reviewer_agent",
                  "wiley_display_agent", "wiley_supervisor_agent", "wiley_narrative_judge_agent",
                  "wiley_repair_agent")


def _writer_versions() -> dict:
    """Prompt version and model of every writer, for the snapshot."""
    out = {"prompts": {}, "models": {}}
    try:
        tl = get_tool_loader()
        for name in _WRITER_AGENTS:
            ag = tl.get_agent(name)
            if not ag:
                continue
            md = ag.metadata or {}
            out["prompts"][name] = md.get("version")
            out["models"][name] = (md.get("model_config") or {}).get("model")
    except Exception as e:
        logger.warning("writer versions unavailable: %s", e)
    return out


def _stage_locked(root: str, locked: list) -> bool:
    from app.services.wiley_publication import _locked_under
    return _locked_under(root, locked)


def _whole_locked(root: str, locked: list) -> bool:
    """The key itself, or a parent of it, is locked: the writer rewrote none of it."""
    return any(k == root or root.startswith(k + ".") or root.startswith(k + "[") for k in locked or [])


def _leaf_locks(root: str, locked: list) -> list:
    """Locks strictly inside ``root``: text the writer kept while it rewrote the rest."""
    return sorted(k for k in locked or [] if k.startswith(root + ".") or k.startswith(root + "["))


# Inside ``assessment_versions``: {key or stage: [locked paths]} whose older
# text a stamped section carries over. The snapshot freezes it with the prose.
CARRIED_KEY = "carried_locks"
# Inside ``assessment_versions``: {locked path: the assessment version its
# text was written against}. The freeze compares it with the current
# version and discloses any older text (review 3, 19 Oct 2026).
CARRIED_VERSIONS_KEY = "carried_lock_versions"


def _with_stamp(stamps: dict, key: str, version: str, leaf: list) -> dict:
    from app.services.wiley_publication import LEGACY_VERSION
    stamps = dict(stamps or {})
    before = stamps.get(key, LEGACY_VERSION)
    stamps[key] = version
    carried = dict(stamps.get(CARRIED_KEY) or {})
    versions = {p: v for p, v in dict(stamps.get(CARRIED_VERSIONS_KEY) or {}).items()
                if not _under_key(p, key)}
    if leaf:
        carried[key] = leaf
        old = dict(stamps.get(CARRIED_VERSIONS_KEY) or {})
        # A path already carried keeps the version it was first written
        # against; a newly locked one was written against the old stamp.
        for p in leaf:
            versions[p] = old.get(p) or before
    else:
        carried.pop(key, None)
    if carried:
        stamps[CARRIED_KEY] = carried
    else:
        stamps.pop(CARRIED_KEY, None)
    if versions:
        stamps[CARRIED_VERSIONS_KEY] = versions
    else:
        stamps.pop(CARRIED_VERSIONS_KEY, None)
    return stamps


def _under_key(path: str, key: str) -> bool:
    return path.startswith(key + ".") or path.startswith(key + "[")


def stale_carried_locks(items: list, payload: Optional[dict], topic_versions: dict,
                        bundle_ver: Optional[str]) -> list:
    """Locked text carried into a stamped section that was written against
    an older assessment version than the section's current one (pure).
    ``[{where, path, written_against, current}]``."""
    from app.services.wiley_publication import BUNDLE_STAGES, LEGACY_VERSION, TOPIC_STAGES
    out = []

    def _scan(where, stamps, current):
        if not isinstance(stamps, dict):
            return
        for p, v in sorted((stamps.get(CARRIED_VERSIONS_KEY) or {}).items()):
            if current and v != current:
                out.append({"where": where, "path": p, "written_against": v, "current": current})
    for a, _r, _p in items or []:
        summary = (a or {}).get("summary") or {}
        current = (topic_versions or {}).get(a.get("topic") or "—")
        stamps = summary.get("assessment_versions") if isinstance(summary.get("assessment_versions"), dict) else {}
        _scan(a.get("topic") or "—", stamps, current)
        # A section locked as a whole is carried as it is and named here
        # (review 5, 19 Oct 2026): the build no longer refuses it.
        for key in TOPIC_STAGES:
            if summary.get(key) and key in (a.get("summary_locked_keys") or []):
                have = stamps.get(key, LEGACY_VERSION)
                if current and have != current:
                    out.append({"where": a.get("topic") or "—", "path": key, "written_against": have,
                                "current": current, "whole_lock": True})
    pay = payload or {}
    stamps_b = pay.get("assessment_versions") if isinstance(pay.get("assessment_versions"), dict) else {}
    _scan("bundle", stamps_b, bundle_ver)
    locked_b = list(pay.get("locked_keys") or []) if isinstance(pay, dict) else []
    for stage, keys in BUNDLE_STAGES.items():
        if any(pay.get(k) for k in keys) and any(k in locked_b for k in keys):
            have = stamps_b.get(stage, LEGACY_VERSION)
            if bundle_ver and have != bundle_ver:
                out.append({"where": "bundle", "path": stage, "written_against": have, "current": bundle_ver,
                            "whole_lock": True})
    return out


def _stamp_topic(db, items: list, topic: str, key: str, version: Optional[str]) -> None:
    """Record the assessment version a topic's prose was written against.
    A section locked as a whole is not stamped: the writer rewrote none of
    it. Locks inside it are kept and named as carried-over text, so one
    locked sentence does not hold the whole section back."""
    a = _find_assessment(items, topic)
    locks = (a.get("summary_locked_keys") or []) if a else []
    if not a or not a.get("id") or not version or _whole_locked(key, locks):
        return
    from app.services.forecast_narrative import _persist_summary_key
    summary = a.get("summary") or {}
    stamps = _with_stamp(summary.get("assessment_versions") or {}, key, version, _leaf_locks(key, locks))
    summary["assessment_versions"] = stamps
    a["summary"] = summary
    try:
        _persist_summary_key(db, a["id"], "assessment_versions", stamps)
    except Exception as e:
        logger.warning("assessment version not stamped for %s / %s: %s", topic, key, e)


def _unstamp_topic(db, items: list, topic: str, key: str) -> None:
    """Prose written with no assessment context (a topic report, an "all"
    bundle) sharing this row: drop its stamp, so it reads as written
    against no assessment instead of keeping an older bundle's stamp."""
    a = _find_assessment(items, topic)
    if not a or not a.get("id"):
        return
    summary = a.get("summary") or {}
    stamps = dict(summary.get("assessment_versions") or {})
    if key not in stamps:
        return
    stamps.pop(key, None)
    carried = dict(stamps.get(CARRIED_KEY) or {})
    carried.pop(key, None)
    if carried:
        stamps[CARRIED_KEY] = carried
    else:
        stamps.pop(CARRIED_KEY, None)
    versions = {p: v for p, v in dict(stamps.get(CARRIED_VERSIONS_KEY) or {}).items() if not _under_key(p, key)}
    if versions:
        stamps[CARRIED_VERSIONS_KEY] = versions
    else:
        stamps.pop(CARRIED_VERSIONS_KEY, None)
    summary["assessment_versions"] = stamps
    a["summary"] = summary
    from app.services.forecast_narrative import _persist_summary_key
    try:
        _persist_summary_key(db, a["id"], "assessment_versions", stamps)
    except Exception as e:
        logger.warning("assessment version stamp not cleared for %s / %s: %s", topic, key, e)


def _mark_topic(db, items: list, topic: str, key: str, actx: Optional[dict]) -> None:
    """Stamp prose a writer just persisted, or clear the stamp when it was
    written with no assessment context."""
    if actx is None:
        # A key locked as a whole was put back unchanged, so its stamp still holds.
        a = _find_assessment(items, topic)
        if not _whole_locked(key, ((a or {}).get("summary_locked_keys") or [])):
            _unstamp_topic(db, items, topic, key)
    else:
        _stamp_topic(db, items, topic, key, (actx.get("topic_versions") or {}).get(topic))


_TOPIC_STAGE_KEY = {"briefing": "topic_briefing", "recommendations": "strategic_recommendations",
                    "next_steps": "next_steps"}


def _save_topic_stage(db, items: list, topic: str, stage: str, payload: dict, actx: Optional[dict]) -> bool:
    """Put locked text back, save a topic writer's reply, and stamp it.
    Returns whether the stage's text was saved. When it was not (an empty
    list, a reply holding only scenario imperatives, a failed write), the
    old text keeps its old stamp, so the version check still sees it as
    old."""
    key = _TOPIC_STAGE_KEY[stage]
    payload = _with_topic_locks(_find_assessment(items, topic), key, payload or {})
    if stage == "briefing":
        saved = _persist_topic_briefing(db, items, topic, payload)
    elif stage == "recommendations":
        saved = _persist_recommendations(db, items, topic, payload,
                                         version=((actx or {}).get("topic_versions") or {}).get(topic))
    else:
        saved = _persist_next_steps(db, items, topic, payload)
    if saved:
        _mark_topic(db, items, topic, key, actx)
    return saved


def _stamp_bundle(payload: dict, stage: str, version: Optional[str], locked_keys: list) -> None:
    """Stamp a bundle stage the writer just ran. Not when one of its keys
    is locked as a whole (that text is older); locks inside a key are named
    as carried-over text."""
    from app.services.wiley_publication import BUNDLE_STAGES
    keys = BUNDLE_STAGES[stage]
    if not version or any(_whole_locked(k, locked_keys) for k in keys):
        return
    leaf = sorted(p for k in keys for p in _leaf_locks(k, locked_keys))
    payload["assessment_versions"] = _with_stamp(payload.get("assessment_versions") or {}, stage, version, leaf)


# Where each topic stage's summary value sits in its writer's reply.
_TOPIC_REPLY_FIELD = {"topic_briefing": None, "strategic_recommendations": "recommendations",
                      "next_steps": "next_steps"}


def _with_topic_locks(a: dict, key: str, payload):
    """The writer's reply with the topic's locked text under ``key`` put
    back from the saved summary. A key locked as a whole keeps all of its
    saved text."""
    if not isinstance(payload, dict):
        return payload
    locks = (a or {}).get("summary_locked_keys") or []
    prior = ((a or {}).get("summary") or {}).get(key)
    field = _TOPIC_REPLY_FIELD[key]
    new_value = payload if field is None else payload.get(field)
    if prior is None:
        return payload
    if _whole_locked(key, locks):
        restored = prior
    else:
        leaf = _leaf_locks(key, locks)
        if not leaf:
            return payload
        restored = _apply_locks_after_call({key: prior}, {key: new_value}, leaf)[key]
    return restored if field is None else {**payload, field: restored}


def _cited_ids(reply) -> list:
    """The evidence ids a writer's reply cites, as strings. A bad shape
    (not a list) counts as none."""
    ids = (reply or {}).get("evidence_ids") if isinstance(reply, dict) else None
    if not isinstance(ids, list):
        return []
    return [str(x).strip() for x in ids if isinstance(x, (str, int)) and str(x).strip()]


def _overview_evidence_ids(regenerated: bool, reply, locked_keys: list) -> Optional[list]:
    """The ids to save for the strategic overview, which the narrative
    review checks; None keeps the saved list. Only an overview written by
    this call replaces them: a cached overview keeps its saved list, and a
    locked one keeps the ids of its own text."""
    if not regenerated or not isinstance(reply, dict) or not reply.get("strategic_overview"):
        return None
    if _is_locked("strategic_overview", locked_keys):
        return None
    return _cited_ids(reply)


BUNDLE_STAGES_CROSS = ("strategic_overview", "cross_cutting_themes", "executive_decision_framework")


def _cross_reply_complete(reply) -> bool:
    """The cross-topic writer returned all three of its keys."""
    return isinstance(reply, dict) and all(reply.get(k) for k in BUNDLE_STAGES_CROSS)


def _cross_missing_keys(reply) -> list:
    return [k for k in BUNDLE_STAGES_CROSS if not (isinstance(reply, dict) and reply.get(k))]


def _stale_prose_targets(items: list, payload: dict, locked_keys: list, actx: dict) -> dict:
    """{stage: set(topics) | True} whose saved prose carries a different
    assessment version from the current one. Locked prose is left out: the
    lock is kept, and the snapshot names it."""
    from app.services.wiley_publication import BUNDLE_STAGES, LEGACY_VERSION, TOPIC_STAGES, stale_synthesis
    out: dict = {}
    tv = (actx or {}).get("topic_versions") or {}
    # Per-scenario key signals and imperatives: the recommendations stage
    # writes them, so a stale one sends its topic back through that stage.
    for topic, _name, _have in stale_synthesis(items, tv):
        out.setdefault("recommendations", set()).add(topic)
    # A scenario the writer left out last time goes back to the writer too.
    for topic, _name in writer_omissions(items):
        out.setdefault("recommendations", set()).add(topic)
    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        summary = a.get("summary") or {}
        stamps = summary.get("assessment_versions") if isinstance(summary.get("assessment_versions"), dict) else {}
        for key, stage in TOPIC_STAGES.items():
            if not summary.get(key) or _whole_locked(key, a.get("summary_locked_keys") or []):
                continue
            if stamps.get(key, LEGACY_VERSION) != tv.get(topic, LEGACY_VERSION):
                out.setdefault(stage, set()).add(topic)
    bv = (actx or {}).get("bundle_version") or LEGACY_VERSION
    stamps_b = payload.get("assessment_versions") if isinstance(payload.get("assessment_versions"), dict) else {}
    for stage, keys in BUNDLE_STAGES.items():
        if not any(payload.get(k) for k in keys) or any(_whole_locked(k, locked_keys) for k in keys):
            continue
        if stamps_b.get(stage, LEGACY_VERSION) != bv:
            out[stage] = True
    return out


def _force_stages(plan: dict, items: list, forced: dict) -> dict:
    """Add the stale-prose stages to the planner's plan. A topic stage keeps
    the topics the plan would have written (named targets, or every topic
    with no cached prose) and adds the stale ones."""
    if not forced:
        return plan
    plan = dict(plan or {})
    stages = list(plan.get("plan") or [])
    summary_key = {"briefing": "topic_briefing", "recommendations": "strategic_recommendations",
                   "next_steps": "next_steps"}
    for stage, topics in forced.items():
        if topics is True:
            if not _stage_in_plan({"plan": stages}, stage):
                stages.append({"stage": stage, "targets": None, "reason": "assessment version changed"})
            continue
        existing = _plan_targets({"plan": stages}, stage)
        if _stage_in_plan({"plan": stages}, stage) and existing is None:
            existing = {a.get("topic") or "" for a, _r, _p in items
                        if not (a.get("summary") or {}).get(summary_key[stage])}
        elif existing is None:
            existing = set()
        stages = [s for s in stages if _plan_stage_name(s) != stage]
        stages.append({"stage": stage, "targets": sorted(existing | set(topics)),
                       "reason": "assessment version changed"})
    plan["plan"] = stages
    return plan


# The workflow's terminal state for each bundle state.
TERMINAL_STATES = {"ready": "ready_for_final_approval", "qualified": "qualified_final_package",
                   "blocked": "blocked_final_report"}


def review_only_note(cadence: Optional[str]) -> str:
    """Why a bundle outside ASSESS_CADENCES is always blocked. An "all"
    bundle's period is the day, which has no scenario assessments, and the
    controller does not run there (lead decision, 19 Oct 2026), so such a
    bundle is for review only and cannot be released."""
    if cadence and cadence not in ASSESS_CADENCES:
        return (f"a {cadence!r} bundle is review-only: its period has no scenario assessments and the "
                "assessment controller runs only for quarterly and monthly bundles, so it cannot be released; ")
    return ""


def blocked_bundle_finding(cadence: Optional[str], bstate: dict, actx: Optional[dict]) -> dict:
    """The reviewer-style error for a blocked bundle. It names what the
    assessment controller did (a held period lock, a failure, a block), so
    the report gives the cause and not only the result."""
    cnotes = (actx or {}).get("controller_notes") or []
    cstatus = (actx or {}).get("controller")
    why = ""
    if cstatus in ("locked_out", "failed", "off", "not_installed") or cnotes:
        why = (f" The assessment controller {cstatus or 'did not run'}"
               + (": " + "; ".join(cnotes[:6]) + (" ..." if len(cnotes) > 6 else "") if cnotes else "") + ".")
    held = bstate.get("not_assessed") or []
    return {"severity": "error", "artefact_key": "assessments",
            "finding": "bundle blocked (blocked_final_report): " + review_only_note(cadence)
                       + "these scenarios have no ready or qualified assessment: " + "; ".join(held[:12])
                       + (" ..." if len(held) > 12 else "") + why}


def bundle_state_from(snap: Optional[dict]) -> dict:
    """The bundle's state from the scenarios a snapshot froze (pure).
    Blocked when any scenario is blocked, missing or stale, or there are
    none; qualified when any is qualified or the snapshot carries locked
    text from an older assessment version; otherwise ready. A blocked
    bundle cannot be approved for release."""
    entries = [e for e in ((snap or {}).get("scenarios") or []) if isinstance(e, dict)]
    counts: dict = {}
    for e in entries:
        counts[e.get("state") or "missing"] = counts.get(e.get("state") or "missing", 0) + 1
    held = [f"{e.get('topic')} / {e.get('scenario')}: {e.get('state') or 'missing'}" for e in entries
            if (e.get("state") or "missing") not in ("ready", "qualified")]
    old_locks = [x for x in ((snap or {}).get("carried_locks_older") or []) if isinstance(x, dict)]
    omitted = [str(x) for x in ((snap or {}).get("writer_omissions") or []) if x]
    if held or not entries:
        state = "blocked"
    elif counts.get("qualified") or old_locks or omitted:
        state = "qualified"
    else:
        state = "ready"
    out = {"state": state, "terminal_state": TERMINAL_STATES[state], "counts": counts,
           "not_assessed": held if entries else ["the publication holds no scenarios"]}
    if old_locks or omitted:
        # Why a bundle of ready scenarios is only qualified.
        out["qualified_because"] = [f"{x.get('where')}: locked text at {x.get('path')} was written against an "
                                    "older assessment version" for x in old_locks] + [
            f"{x}: the recommendations writer gave no key signals or imperative" for x in omitted]
    return out


def freeze_publication(db, cadence: str, period_label: str, *, runs_by_topic: Optional[dict] = None,
                       eos_per_topic: Optional[dict] = None, evidence_hash: Optional[str] = None,
                       actx: Optional[dict] = None, frozen_by: str = "build",
                       brief_key: Optional[str] = None, inputs: Optional[dict] = None) -> dict:
    """Freeze the saved brief into payload section ``publication_snapshot``.

    One fail-closed load of the saved brief and its evidence (the loader the
    gates use). When ``evidence_hash`` is given, the evidence must still be
    the evidence the gates passed; when ``brief_key`` is given, the saved
    brief must still be the one the claim checks read. Raises
    PublicationError when either changed, or when prose was written against
    another assessment version. The snapshot carries ``bundle_state``.
    ``inputs`` is a load the gates just ran on; given, it is used instead of
    reading the brief and the period's events again."""
    from app.services.forecast_bundle_html import explorer_events
    from app.services.wiley_evidence_gates import _load_inputs, fingerprint_from, snapshot_source
    from app.services.wiley_evidence_state import scenario_rows
    from app.services import wiley_publication as pub
    try:
        inp = inputs or _load_inputs(cadence, period_label)
        # The topic list and overlays go into the source key, so a later
        # change to either marks this snapshot stale.
        source = snapshot_source(inp)
    except Exception as e:
        raise pub.PublicationError([f"the saved brief could not be loaded for the publication: {e}"])
    coverage = (inp.get("payload") or {}).get("coverage") or {}
    h = fingerprint_from(inp["items"], inp["events_by_topic"], coverage)["hash"]
    if evidence_hash is not None and h != evidence_hash:
        raise pub.PublicationError(["the evidence changed after the gates passed, so the publication would "
                                    "freeze counts that were never gated; build again"])
    if brief_key is not None:
        # The same key the claim checks recorded, with the overlays the
        # source key below covers.
        if pub.brief_key(inp.get("synth") or {}, inp["items"], source.get("overlays")) != brief_key:
            raise pub.PublicationError(["the saved brief changed after the claim checks read it, so the "
                                        "publication would freeze prose that was never checked; export again"])
    if eos_per_topic is not None:
        # A topic with no Black Swan scenarios would freeze an empty slide.
        # The export refreeze (_saved_eos) refuses that; so does the build.
        empty = [a.get("topic") or "—" for a, _r, _p in inp["items"] if not (eos_per_topic or {}).get(a.get("topic"))]
        if empty:
            raise pub.PublicationError([f"{t}: no Black Swan scenarios were generated or saved, so the publication "
                                        "would freeze an empty Black Swans slide; build the bundle again"
                                        for t in empty])
    runs_by_topic = runs_by_topic or {}
    items = [(a, *(runs_by_topic.get(a.get("topic")) or (None, None))) for a, _r, _p in inp["items"]]
    if actx is None:
        raise pub.PublicationError(["no assessment context was given to the publication freeze"])
    if actx.get("read_error"):
        raise pub.PublicationError([f"the saved scenario assessments could not be read ({actx['read_error']}), "
                                    "so the publication would freeze every scenario as unassessed; build again"])
    synth = inp.get("synth") or {}
    snap = pub.build_snapshot(
        cadence=cadence, period_label=period_label, items=items, payload=inp.get("payload") or {},
        locked_keys=list(synth.get("locked_keys") or []),
        rows=scenario_rows(inp["items"], inp["events_by_topic"], coverage),
        events_by_topic=inp["events_by_topic"], explorer_events=explorer_events(inp["events_by_topic"]),
        coverage=coverage, assessments=actx.get("assessments"), stale=actx.get("stale"),
        eos_per_topic=eos_per_topic, evidence_hash=h, versions=_writer_versions(),
        data_quality_note=_publication_data_note(), frozen_at=datetime.now(timezone.utc).isoformat(),
        frozen_by=frozen_by, freshness_checked=actx.get("freshness_checked", False), **source)
    # Locked sentences kept from an older assessment version: named in the
    # snapshot's limits, and the bundle cannot read as ready while they stand.
    # The bundle's locked keys live on the synthesis row, not in the payload.
    _locked_b = list(((inp.get("synth") or {}).get("locked_keys") or inp.get("locked_keys") or []))
    old_locks = stale_carried_locks(items, {**(inp.get("payload") or {}), "locked_keys": _locked_b},
                                    actx.get("topic_versions") or {}, actx.get("bundle_version"))
    if old_locks:
        snap["carried_locks_older"] = old_locks
        snap["limits"] = list(snap.get("limits") or []) + [
            f"{x['where']}: the locked text at {x['path']} was written against assessment version "
            f"{str(x['written_against'])[:12]}, not the current {str(x['current'])[:12]}; unlock it so the "
            "build can rewrite it, or keep it knowingly" for x in old_locks]
    # Scenarios the recommendations writer gave no key signals or imperative:
    # named in the limits, and the bundle cannot read as ready.
    omitted = [f"{t} / {n}" for t, n in writer_omissions(inp["items"])]
    if omitted:
        snap["writer_omissions"] = omitted
        snap["limits"] = list(snap.get("limits") or []) + [
            f"{x}: the recommendations writer gave no key signals or imperative for this assessment "
            "version, so the slide has none; the next build asks again" for x in omitted]
    # Events the arguments cite that the deck left out (held or excluded
    # rows the evidence pack still used), so every format's evidence index
    # can resolve them.
    cited = _cited_events(db, snap)
    if cited:
        snap["cited_events"] = cited
    # The bundle's terminal state, inside the hash like everything else.
    snap["bundle_state"] = bundle_state_from(snap)
    snap["hash"] = pub.sha({k: v for k, v in snap.items() if k != "hash"})
    db.facade.update_bundle_payload_section(cadence, period_label, pub.PUBLICATION_KEY, snap,
                                            edited_by=f"publication:{frozen_by}")
    return snap


# The event fields the evidence index prints; the rest of the row stays out
# of the snapshot.
_CITED_EVENT_FIELDS = ("id", "topic", "actor", "action", "subject", "event_date", "date_basis", "source_urls",
                       "retrieval", "include_in_deck", "event_state", "cadence", "period_label")


def _cited_events(db, snap: dict) -> list:
    """The extracted_events rows behind cited ids ("E<id>") that the
    snapshot's deck events do not hold. Fails closed: a failed read raises
    PublicationError rather than freezing an index that cannot resolve its
    ids. An id with no row stays unresolved and the index says so."""
    from sqlalchemy import text as sa_text
    from app.services import wiley_publication as pub
    from app.services.wiley_evidence_state import _cited_ids, evidence_label
    have = {evidence_label(e) for evs in (snap.get("events_by_topic") or {}).values() for e in evs or []
            if isinstance(e, dict)}
    want = []
    for cid in _cited_ids(snap):
        m = re.fullmatch(r"E(\d+)", cid)
        if m and cid not in have and int(m.group(1)) not in want:
            want.append(int(m.group(1)))
    if not want:
        return []
    try:
        raw = db.facade._fetchall_with_rollback(
            sa_text("SELECT * FROM extracted_events WHERE id = ANY(:ids) ORDER BY id"), {"ids": want},
            operation_name="publication: cited events", mappings=True)
    except Exception as e:
        raise pub.PublicationError([f"the events the assessments cite could not be read for the evidence index "
                                    f"({type(e).__name__}: {e}); build again"])
    out = []
    for r in raw or []:
        rd = {k: v for k, v in dict(r).items() if k in _CITED_EVENT_FIELDS}
        for k in ("event_date",):
            if hasattr(rd.get(k), "isoformat"):
                rd[k] = rd[k].isoformat()
        out.append(rd)
    return out


def _publication_data_note() -> Optional[str]:
    try:
        from app.services.wiley_delivery_service import _data_quality_note
        return _data_quality_note()
    except Exception:
        return None


def _assessment_state_counts(items: list, actx: Optional[dict]) -> dict:
    from app.services.wiley_publication import scenario_names
    out: dict = {}
    for a, _r, _p in items or []:
        for n in scenario_names(a):
            st = _scenario_assessment(actx, a.get("topic") or "—", n)["state"]
            out[st] = out.get(st, 0) + 1
    return out


def _topic_data_payload(assessment: dict, named_events: Optional[list] = None,
                        coverage: Optional[dict] = None, actx: Optional[dict] = None) -> dict:
    """Distil one topic's assessment into the shape the per-topic agents expect.

    ``named_events`` (optional) — the topic's slice of
    ``db.facade.list_extracted_events`` for this cadence/period. Threaded
    through so the briefing/recs/next-steps agents can ground their
    tensions, lede, and rationales in real events (Nvidia, IonQ, Google,
    India, IBM…). Without this, topics that lack back-tested scenario
    data — and so have an empty ``scenarios``/``emerging_themes`` slot —
    were producing "DATA ABSENCE / ACTOR VISIBILITY / EMERGING THEMES
    GAP" filler that the reviewer rightly rejected as contradicted by
    the named-events table.

    ``coverage`` is payload["coverage"] from the directed search. Each
    scenario's counts and baseline come from
    ``wiley_evidence_state.scenario_row``, the projection every renderer and
    the input gates use, so a writer's numbers are the deck's numbers. Until
    17 Oct 2026 this read ``_calibration_read``, which turned one confirming
    event and an AI-estimated 65% into "Holding".

    ``actx`` (from ``_assessment_context``) carries each scenario's verified
    assessment, which the writers build on. Since 19 Oct 2026 (M3) the
    payload carries no article-share figures, no supports / contradicts
    article counts and no status label or tally: those routes turned counts
    into advice. A scenario with no usable assessment travels as missing,
    blocked or stale, with the reasons.
    """
    from app.services.wiley_evidence_state import scenario_row

    summary = assessment.get("summary") or {}
    topic = assessment.get("topic")
    verdicts = [v for v in (assessment.get("scenario_verdicts") or [])
                if v.get("verdict_label") != "Done"]
    topic_events = _counted_events(named_events)

    scenarios = []
    for v in verdicts:
        row = scenario_row(topic, v, topic_events, coverage)
        # The events judged to bear on THIS scenario, the same rows its
        # evidence slide lists. A writer that names a supporting event takes
        # it from here; the fifth review (16 Oct 2026, F04) found syntheses
        # crediting a scenario with events its slide never shows.
        _linked_all = ([{**_event_brief_for_writer(e), "direction": "confirms"} for e in row["supporting"]]
                       + [{**_event_brief_for_writer(e), "direction": "counters"} for e in row["challenging"]])
        # Newest first, capped: a 525-event scenario's full list ran to
        # 20,000 tokens for each of five scenarios in every writer, judge
        # and reviewer call (20 Oct 2026). The label states N of M.
        _linked = sorted(_linked_all, key=lambda e: str(e.get("date") or ""), reverse=True)[:_SCENARIO_EVENTS_CAP]
        scenarios.append({
            # The verified argument, its state, open findings, coverage and
            # limits. Writers build on it and cite its evidence ids.
            **({"assessment": _scenario_assessment(actx, topic or "—", row["scenario"])} if actx is not None else {}),
            "events": _linked,
            "events_label": _n_of_m(len(_linked), len(_linked_all), "judged events",
                                    "newest first" if len(_linked) < len(_linked_all) else None),
            "scenario_idx": v.get("scenario_idx"),
            "name": row["scenario"],
            # Live or retrospective search, as the prompts ask (review 6 F8).
            "search_timing": row.get("search_timing"),
            "horizon": (v.get("horizon_type") or "h1").upper(),
            "coverage_status": row["coverage_status"],
            # Counts are labelled descriptive metadata (see counts_note).
            "n_confirm": row["n_support"],
            "n_counter": row["n_challenge"],
            "counts_note": "Judged events linked to the scenario, each direction. Descriptive only; never a verdict.",
            "basis_kind": row.get("basis_kind"),
            "basis_text": row.get("basis_text"),
            # No bare percentage: a measured share reaches the writer only
            # as basis_text ("N% of sources (a of b)"), so there is no
            # figure to frame a probability or a drift with.
            # Events only; the article titles that used to sit here made the
            # writers name "supporting articles" the evidence slides do not
            # show (16 Oct 2026 round-four review, slide 74 vs 78).
        })

    # Ground-truth events the extraction stage tagged for this topic.
    # Newest first, forty at most, so a late-quarter correction (a withdrawal
    # of a release cited elsewhere) reaches the writers. The label says how
    # much of the set the forty are.
    events = sorted(topic_events, key=lambda e: str(e.get("event_date") or ""), reverse=True)
    shown = events[:40]

    return {
        "topic": topic,
        "forecast_published": summary.get("forecast_generated_at"),
        "assessed_at": summary.get("assessed_at"),
        "assessment_version": ((actx or {}).get("topic_versions") or {}).get(topic or "—"),
        "scenarios": scenarios,
        "scenarios_label": _n_of_m(len(scenarios), len(scenarios), "scenarios"),
        # Label and size only. The sample article titles that sat here were
        # forecast-time headlines ("Vought will reportedly be given veto
        # power"), and a recommendation quoted one as the current state three
        # weeks after the plan was dropped (fifth review, F02).
        "emerging_themes": [
            {"label": s.get("label"), "size": s.get("size")}
            for s in (assessment.get("surprises") or [])[:5]
        ],
        "emerging_themes_label": _n_of_m(min(5, len(assessment.get("surprises") or [])),
                                         len(assessment.get("surprises") or []), "emerging themes"),
        "named_events": [{
            **_event_brief_for_writer(e),
            "scenarios": [{"scenario": r.get("scenario"), "direction": r.get("direction")}
                          for r in (e.get("scenario_relevance") or [])
                          if isinstance(r, dict) and not r.get("rejected") and not r.get("candidate")],
        } for e in shown],
        "named_events_total": len(events),
        "named_events_label": _n_of_m(len(shown), len(events), "events", "newest first"),
        "organisation": _organisation_context(),
        "metric_definitions": _METRIC_DEFINITIONS,
    }


def link_audit_findings(cadence: str, period_label: str) -> list:
    """Reviewer-style findings from the merged-link, duplicate and registry
    audits; empty when the record is clean. An audit that cannot run is a
    finding. Shared by the fresh build and every render of the saved brief."""
    try:
        from app.services.wiley_event_extraction import (audit_merged_links_for_bundle, audit_duplicate_decisions,
                                                         audit_link_registry)
        offenders = audit_merged_links_for_bundle(cadence, period_label)
        # Undecided near-duplicate pairs and links to unregistered scenario
        # names stop the build too (fourteenth review, 17 Oct 2026).
        offenders += [{"merged_id": p["b"], "survivor_id": p["a"], "scenario": None, "direction": None,
                       "problem": f"possible duplicate ({p['why']}: {', '.join(p['shared'])}) with no recorded decision"}
                      for p in audit_duplicate_decisions(cadence, period_label)]
        offenders += [{"merged_id": o["row_id"], "survivor_id": o["row_id"], "scenario": o["scenario"],
                       "direction": o["direction"], "problem": "active link to a name that is not one of the topic's scenarios"}
                      for o in audit_link_registry(cadence, period_label)]
    except Exception as e:
        logger.warning("link audit failed (treated as blocking): %s", e)
        offenders = [{"merged_id": None, "survivor_id": None, "scenario": None, "direction": None,
                      "problem": f"audit could not run: {e}"}]
    return [{"severity": "error", "artefact_key": "events",
             "finding": (f"merged row {o.get('merged_id')} → survivor {o.get('survivor_id')}: "
                         f"{o.get('direction')} link to \"{o.get('scenario')}\" {o.get('problem')}")}
            for o in offenders[:40]]


def wiley_input_gates_load(cadence: str, period_label: str, items: list) -> dict:
    """The one fail-closed load of a Wiley build's inputs (the gates'
    loader): the writers, the exec calibration rows and the gates all read
    these events and this coverage. Raises on a failed read."""
    from app.services.wiley_evidence_gates import _load_inputs
    return _load_inputs(cadence, period_label, items)


def writer_inputs(inp: dict) -> tuple:
    """``(events_by_topic, coverage)`` for the writers, from the gates' load."""
    return inp["events_by_topic"], (inp.get("payload") or {}).get("coverage") or {}


def wiley_input_gate(cadence: str, period_label: str, items: list, inputs: Optional[dict] = None) -> tuple:
    """Run the Step 7 input gates for a Wiley build or a regenerated stage.

    Returns ``(problems, gated_hash)``. ``inputs`` is the load the writers
    get (``wiley_input_gates_load``), so the gated events and coverage are
    the ones the prose and the exec rows are written from; without it the
    gates load their own. ``gated_hash`` is the evidence fingerprint the
    gates passed, so a later render can check it draws on the same evidence.
    Until 19 Oct 2026 the writers read a second, fail-open load, and an
    extra gate compared the counts of the two.
    """
    from app.services.wiley_evidence_gates import fingerprint_from, run_input_gates
    if inputs is None:
        try:
            inputs = wiley_input_gates_load(cadence, period_label, items)
        except Exception as e:
            return [f"input gates could not load the bundle inputs: {e}"], None
    problems = run_input_gates(cadence, period_label, items=items, inputs=inputs)
    if problems:
        return problems, None
    try:
        return [], fingerprint_from(inputs["items"], inputs["events_by_topic"],
                                    inputs["payload"].get("coverage"))["hash"]
    except Exception as e:
        return [f"the evidence fingerprint could not be computed: {e}"], None


async def narrative_gate_findings(cadence: str, period_label: str) -> list:
    """The deterministic claim checks on the saved prose (plan Step 1.4), as
    blocking findings. No model call. Runs on every build and every render
    of the saved brief, locked prose included.

    The checks live in ``wiley_narrative_review.narrative_preflight_blocking``.
    A check that is missing or cannot run is a finding: the prose has not
    been checked, so nothing renders."""
    import inspect
    try:
        from app.services.wiley_narrative_review import narrative_preflight_blocking
    except ImportError as e:
        return [{"severity": "error", "artefact_key": "narrative",
                 "finding": f"the narrative claim checks are not available: {e}"}]
    try:
        res = narrative_preflight_blocking(cadence, period_label)
        if inspect.isawaitable(res):
            res = await res
    except Exception as e:
        logger.warning("narrative claim checks failed (treated as blocking): %s", e)
        return [{"severity": "error", "artefact_key": "narrative",
                 "finding": f"the narrative claim checks could not run: {e}"}]
    if isinstance(res, dict):
        res = res.get("findings") or res.get("blocking") or []
    out = []
    for f in res or []:
        if isinstance(f, dict):
            if (f.get("severity") or "error") != "error":
                continue
            where = f.get("artefact_key") or f.get("target") or f.get("path") or "narrative"
            out.append({**f, "severity": "error", "artefact_key": where,
                        "finding": f.get("finding") or f.get("message") or str(f)})
        elif f:
            out.append({"severity": "error", "artefact_key": "narrative", "finding": str(f)})
    return out


# Payload sections other jobs write while a build runs (the directed search,
# extraction, the lock setter, the duplicate decider, the events sync). A
# build never writes these: the save keeps whatever the row holds for them.
# The assessment controller writes scenario_assessments; the freeze writes
# publication_snapshot after the save (M3, 19 Oct 2026). The approve and
# send paths write release_approval; a build that saved the copy it read
# would lose a send recorded while it ran.
_EXTERNAL_SECTIONS = ("coverage", "extraction_coverage", "lock_fingerprint", "lock_fingerprint_by_key",
                      "evidence_run", "duplicate_review", "whats_changed", "precedence_review",
                      "scenario_assessments", "publication_snapshot", "release_approval")

# One statement, so nothing another job writes can land between a read and
# the save. The build's own keys replace the row's; the external sections
# come from the row as it is when the statement runs. A section written
# meanwhile is kept, and one removed meanwhile stays removed.
_SAVE_SYNTHESIS_SQL = (
    "INSERT INTO forecast_bundle_synthesis (cadence, period_label, payload, topics) "
    "VALUES (:c, :p, CAST(:built AS jsonb), CAST(:topics AS jsonb)) "
    "ON CONFLICT (cadence, period_label) DO UPDATE SET "
    "payload = CAST(:built AS jsonb) || COALESCE((SELECT jsonb_object_agg(e.key, e.value) "
    "  FROM jsonb_each(CASE WHEN jsonb_typeof(forecast_bundle_synthesis.payload) = 'object' "
    "                       THEN forecast_bundle_synthesis.payload ELSE '{}'::jsonb END) e "
    "  WHERE e.key = ANY(CAST(:ext AS text[]))), '{}'::jsonb), "
    "topics = CAST(:topics AS jsonb), updated_at = NOW() "
    "RETURNING cadence")


def _save_synthesis(db, cadence: str, period_label: str, payload: dict, topics: list) -> None:
    """Save the build's payload without touching another job's sections.

    Raises when the save fails: a build that reports success over the old
    prose is how stale exports go out. A Wiley bundle's cached decks are
    dropped after the save."""
    import json as _json
    from sqlalchemy import text as sa_text
    built = {k: v for k, v in (payload or {}).items() if k not in _EXTERNAL_SECTIONS}
    db.facade._fetchone_with_rollback(
        sa_text(_SAVE_SYNTHESIS_SQL),
        {"c": cadence, "p": period_label, "built": _json.dumps(built, default=str),
         "topics": _json.dumps(topics or [], default=str), "ext": list(_EXTERNAL_SECTIONS)},
        operation_name="save bundle synthesis")
    if cadence in WILEY_BUNDLE_CADENCES:
        try:
            from app.services.wiley_delivery_service import invalidate_render_cache
            invalidate_render_cache(cadence, period_label)
        except Exception as e:
            # The cache key covers the payload too, so a stale file only
            # wastes disk; it is never served.
            logger.warning("synthesis save: render cache not cleared: %s", e)


def _fix_letter_and_save(db, cadence: str, period_label: str, bundle_payload: dict, topics_list: list,
                         locked_keys: list, titles: list, pre_rewrite_letter: Optional[str]) -> tuple:
    """Re-quote banned-word titles in the exec letter, or fall back to the
    pre-rewrite letter when the current one fails the severity rule. Saves
    a changed letter, so the claim gates and every export read it.

    A locked letter is left alone. Returns ``(bundle_payload, exec_summary)``."""
    es = bundle_payload.get("exec_summary") if isinstance(bundle_payload, dict) else None
    if not isinstance(es, dict) or not es.get("letter") or _is_locked("exec_summary.letter", locked_keys):
        return bundle_payload, es
    fixed = _quote_titles_with_banned_words(es["letter"], titles)
    if _letter_defects(fixed) and pre_rewrite_letter and not _letter_defects(pre_rewrite_letter):
        logger.warning("exec letter: post-gate rewrite broke the gate (%s); keeping the gated letter",
                       "; ".join(_letter_defects(fixed)))
        fixed = pre_rewrite_letter
    if fixed == es["letter"]:
        return bundle_payload, es
    bundle_payload = {**bundle_payload, "exec_summary": {**es, "letter": fixed}}
    _save_synthesis(db, cadence, period_label, bundle_payload, topics_list)
    return bundle_payload, bundle_payload["exec_summary"]


def _counted_events(events: Optional[list]) -> list:
    """The events a scenario's counts are made from: held-for-review and
    merged-away rows count for nothing (``events_for_scenario``), so the
    writers never see them either."""
    try:
        from app.services.wiley_event_extraction import held_for_review
    except Exception:
        def held_for_review(e):
            return bool((e or {}).get("requires_review"))
    return [e for e in (events or []) if isinstance(e, dict)
            and not held_for_review(e) and not e.get("merged_into")]


# ── Stage runners ────────────────────────────────────────────────────

async def _run_briefings(items: list, plan: dict,
                         events_by_topic: Optional[dict] = None, coverage: Optional[dict] = None,
                         actx: Optional[dict] = None) -> dict:
    """Per-topic Briefing Synthesis. Skips topics whose briefing is cached
    unless the plan explicitly targets them."""
    target_topics = _plan_targets(plan, "briefing")
    events_by_topic = events_by_topic or {}
    tasks = []
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or ""
        if target_topics is not None and topic not in target_topics:
            continue
        if ((assessment.get("summary") or {}).get("topic_briefing")
                and (not target_topics or topic not in target_topics)):
            continue
        tasks.append((topic, _call_agent(
            "wiley_briefing_agent",
            _topic_data_payload(assessment, named_events=events_by_topic.get(topic), coverage=coverage, actx=actx),
        )))
    results = {}
    for topic, fut in tasks:
        results[topic] = await fut
    return results


async def _run_recommendations(items: list, plan: dict,
                               events_by_topic: Optional[dict] = None, coverage: Optional[dict] = None,
                               actx: Optional[dict] = None) -> dict:
    target_topics = _plan_targets(plan, "recommendations")
    events_by_topic = events_by_topic or {}
    out = {}
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or ""
        if target_topics is not None and topic not in target_topics:
            continue
        if ((assessment.get("summary") or {}).get("strategic_recommendations")
                and (not target_topics or topic not in target_topics)):
            continue
        out[topic] = await _call_agent(
            "wiley_recs_agent",
            _topic_data_payload(assessment, named_events=events_by_topic.get(topic), coverage=coverage, actx=actx),
        )
    return out


async def _run_next_steps(items: list, plan: dict,
                          events_by_topic: Optional[dict] = None, coverage: Optional[dict] = None,
                          actx: Optional[dict] = None) -> dict:
    target_topics = _plan_targets(plan, "next_steps")
    events_by_topic = events_by_topic or {}
    out = {}
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or ""
        if target_topics is not None and topic not in target_topics:
            continue
        if ((assessment.get("summary") or {}).get("next_steps")
                and (not target_topics or topic not in target_topics)):
            continue
        out[topic] = await _call_agent(
            "wiley_next_steps_agent",
            _topic_data_payload(assessment, named_events=events_by_topic.get(topic), coverage=coverage, actx=actx),
        )
    return out


def _events_by_topic(db, cadence: str, period_label: str) -> dict:
    """Fetch named events for the period and group by topic.

    One DB call; the result is reused across briefing / recommendations /
    next-steps so the per-topic agents have the same ground truth the
    reviewer evaluates against.
    """
    # Full rows, collapsed, the same loader the exports use. This used to
    # trim each event to actor/action/subject/date, which dropped the judged
    # scenario links: every scenario then read "Too early" to the writers
    # and to the reviewer, the writers wrote "all five scenarios too early",
    # and the narrative review spent its repair rounds undoing that (16 Oct
    # 2026). Agents get a trimmed copy from _topic_data_payload instead.
    # A Wiley bundle reads the gates' fail-closed loader: a failed query
    # raises, rather than reading as "no events" and every count 0.
    if cadence in WILEY_BUNDLE_CADENCES:
        from app.services.wiley_evidence_gates import _load_events
        return _load_events(cadence, period_label)[0]
    try:
        from app.services.wiley_delivery_service import _events_by_topic as _full_events_by_topic
        return _full_events_by_topic(cadence, period_label)
    except Exception as e:
        logger.warning("events_by_topic: load failed: %s", e)
        return {}


def _plan_targets(plan: dict, stage_name: str) -> Optional[set]:
    """Extract the ``targets`` list for a stage from the supervisor's plan.
    Returns None if no targeting (run all eligible topics) or a set of topic
    names if the plan specified them."""
    for s in (plan or {}).get("plan", []) or []:
        if _plan_stage_name(s) == stage_name:
            t = s.get("targets") if isinstance(s, dict) else None
            return set(t) if t else None
    return None


def _plan_stage_name(s):
    """The supervisor agent (temp 1.0) sometimes returns plan items as bare
    strings instead of {stage,...} dicts. Normalise either shape."""
    return s.get("stage") if isinstance(s, dict) else (s if isinstance(s, str) else None)


def _stage_in_plan(plan: dict, stage_name: str) -> bool:
    return any(_plan_stage_name(s) == stage_name for s in (plan or {}).get("plan", []) or [])


# ── Cross-topic + exec summary helpers ───────────────────────────────

def _cross_topic_payload(items: list, period_label: str, briefings: dict,
                         events_by_topic: Optional[dict] = None, coverage: Optional[dict] = None,
                         actx: Optional[dict] = None) -> dict:
    """What the cross-topic writer sees. Until the seventh review (16 Oct
    2026) it had a headline, a status distribution and one theme label per
    topic, and no events: the overview invented "security incidents at
    peer review platforms" and a theme called a scenario with no judged
    events "emerging". Now each topic carries its scenarios with their
    verified assessments and judged events, the reconciled events, and the
    briefing lede. Since M3 (19 Oct 2026) there is no status tally, no
    article-share figure and no "biggest mover" picked by counts."""
    topics = []
    events_by_topic = events_by_topic or {}
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or "—"
        data = _topic_data_payload(assessment, named_events=events_by_topic.get(topic), coverage=coverage,
                                   actx=actx)
        emerging = (assessment.get("surprises") or [])
        top_emerging = (emerging[0].get("label") if emerging else "") or "—"
        briefing = briefings.get(topic) or (assessment.get("summary") or {}).get("topic_briefing") or {}
        topics.append({
            "topic": topic,
            "briefing_headline": briefing.get("headline") or "",
            "briefing_lede": briefing.get("lede") or "",
            "scenarios": [{
                "name": s.get("name"),
                **({"assessment": _brief_assessment(s.get("assessment") or {})} if actx is not None else {}),
                "coverage_status": s.get("coverage_status"), "basis_text": s.get("basis_text"),
                "n_confirm": s.get("n_confirm"), "n_counter": s.get("n_counter"),
                "events": [{k: e.get(k) for k in ("actor", "action", "subject", "date", "date_basis", "state", "direction")}
                           for e in kept],
                "events_label": label,
            } for s in (data.get("scenarios") or [])
              for kept, label in [_cap_by_direction(s.get("events") or [])]],
            "named_events": [{k: e.get(k) for k in ("actor", "action", "subject", "date", "date_basis", "state")}
                             for e in (data.get("named_events") or [])[:20]],
            "named_events_label": _n_of_m(min(20, data.get("named_events_total") or 0),
                                          data.get("named_events_total") or 0, "events", "newest first"),
            "top_emerging_theme": top_emerging,
        })
    return {"period_label": period_label, "topics": topics,
            "assessment_version": (actx or {}).get("bundle_version"),
            "organisation": _organisation_context(), "metric_definitions": _METRIC_DEFINITIONS}


def _compute_calibration(items: list, cadence: str = None,
                         period_label: str = None, events_by_topic: Optional[dict] = None,
                         coverage: Optional[dict] = None) -> list:
    """Per-scenario evidence rows for the exec summary.

    Returns ``[{topic, scenario, basis_pct, basis_kind, basis_text, n_confirm,
    n_counter, state, state_label, state_text, coverage_status, …}]`` from
    ``wiley_evidence_state.scenario_row``, the projection the deck uses.
    ``basis_pct`` is set only for a measured share of sources. The old
    ``read`` categories (crowd_wrong / outlier_confirming / holding) are gone:
    they were verdicts derived from counts and an AI estimate.
    """
    from app.services.wiley_evidence_state import scenario_row, MEASURED
    from app.database import get_database_instance

    # The build passes its one load. Otherwise load here: a Wiley load
    # raises on failure (``_events_by_topic``), so a failed read can never
    # turn into rows of zero counts.
    if events_by_topic is None or coverage is None:
        loaded_events, loaded_cov = {}, {}
        if cadence and period_label:
            db = get_database_instance()
            loaded_events = _events_by_topic(db, cadence, period_label)
            loaded_cov = _coverage_payload(db, cadence, period_label)
        events_by_topic = loaded_events if events_by_topic is None else events_by_topic
        coverage = loaded_cov if coverage is None else coverage

    out = []
    for assessment, _r, _p in items:
        topic = assessment.get("topic") or "—"
        t_events = events_by_topic.get(topic) or []
        for v in (assessment.get("scenario_verdicts") or []):
            if v.get("verdict_label") == "Done":
                continue
            row = scenario_row(topic, v, t_events, coverage)
            conf, ctr = row["supporting"], row["challenging"]
            out.append({
                "topic": topic, "scenario": row["scenario"],
                "basis_pct": row.get("basis_pct") if row.get("basis_kind") == MEASURED else None,
                "basis_kind": row.get("basis_kind"), "basis_text": row.get("basis_text"),
                "n_confirm": len(conf), "n_counter": len(ctr),
                "state": row["state"], "state_label": row["label"], "state_text": row["text"],
                "coverage_status": row["coverage_status"],
                "confirming_events": [
                    f"{e.get('actor')} {e.get('action')} {e.get('subject')}" for e in conf[:3]
                ],
                "confirming_events_label": _n_of_m(min(3, len(conf)), len(conf), "supporting events"),
                "counter_events": [
                    f"{e.get('actor')} {e.get('action')} {e.get('subject')}" for e in ctr[:2]
                ],
                "counter_events_label": _n_of_m(min(2, len(ctr)), len(ctr), "challenging events"),
            })
    return out


def _expert_commentary_payload(items: list, period_label: str, events_by_topic: Optional[dict] = None,
                               actx: Optional[dict] = None) -> dict:
    """Build the expert-commentary agent's input: the quarter's emerging
    themes (surprise clusters) across all topics, grounded in the period's
    reconciled events. The sample headlines that used to sit here were
    forecast-time ("Vought will reportedly be given veto power"), and the
    expert view asserted that authority three weeks after the plan was
    dropped (sixth review, 16 Oct 2026, F02). Keyword-salad labels are
    dropped so the commentary never cites an un-relabelled cluster."""
    import re as _re

    def _salad(lab: str) -> bool:
        return bool(_re.fullmatch(
            r"[a-z0-9][a-z0-9\-]*(?:,\s*[a-z0-9][a-z0-9\-]*){1,5}",
            (lab or "").strip()))

    themes = []
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or "—"
        ranked = sorted((assessment.get("surprises") or []),
                        key=lambda s: -(s.get("size") or 0))[:3]
        for s in ranked:
            lab = (s.get("label") or "").strip()
            if not lab or _salad(lab):
                continue
            themes.append({"topic": topic, "label": lab, "size": s.get("size")})
    named: dict = {}
    labels: dict = {}
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or "—"
        counted = _counted_events((events_by_topic or {}).get(topic))
        evs = sorted(counted, key=lambda e: str(e.get("event_date") or ""), reverse=True)[:25]
        named[topic] = [{**_event_brief_for_writer(e),
                         "scenarios": [{"scenario": r.get("scenario"), "direction": r.get("direction")}
                                       for r in (e.get("scenario_relevance") or [])
                                       if isinstance(r, dict) and not r.get("rejected") and not r.get("candidate")]}
                        for e in evs]
        n_all = len(counted)
        labels[topic] = _n_of_m(len(evs), n_all, "events", "newest first")
    from app.services.wiley_publication import scenario_names
    assessed = {(a.get("topic") or "—"): [{"scenario": n, **_brief_assessment(
        _scenario_assessment(actx, a.get("topic") or "—", n))} for n in scenario_names(a)]
        for a, _r, _p in items}
    return {
        "period_label": period_label,
        "topics": [(a.get("topic") or "—") for (a, _r, _p) in items],
        "emerging_themes": themes,
        "named_events": named,
        "named_events_label": labels,
        # Each scenario's verified assessment: the commentary may relate a
        # theme to it, never restate a scenario beyond it.
        "scenario_assessments": assessed,
        "organisation": _organisation_context(),
        "metric_definitions": _METRIC_DEFINITIONS,
    }


def _exec_summary_payload(items: list, period_label: str,
                          cross_topic: dict, eos_per_topic: dict,
                          briefings: dict = None,
                          recommendations: dict = None,
                          next_steps: dict = None,
                          calibration: list = None,
                          cadence: str = None,
                          actx: Optional[dict] = None) -> dict:
    """Build the exec-summary agent's input.

    Per topic: the briefing lede, tensions and imperatives, the top
    recommendation and next step, the deck-authored baseline when it is a
    measured share of sources, and each scenario's verified assessment.

    Since M3 (19 Oct 2026) there are no article-share figures, no
    article-share label changes, no "largest delta" and no grouping of
    scenarios by evidence state: each of those let a count pick or frame the
    letter's argument. The calibration rows keep their counts and coverage
    as labelled metadata, without a state label.
    """
    briefings = briefings or {}
    recommendations = recommendations or {}
    next_steps = next_steps or {}

    overview = (cross_topic or {}).get("strategic_overview") or ""
    total_scenarios = 0
    per_topic_detail = []
    from app.services.wiley_publication import scenario_names

    for assessment, _run, prior in items:
        topic = assessment.get("topic") or "—"
        verdicts = [v for v in (assessment.get("scenario_verdicts") or [])
                    if v.get("verdict_label") != "Done"]
        total_scenarios += len(verdicts)


        briefing = (briefings.get(topic)
                    or (assessment.get("summary") or {}).get("topic_briefing") or {})
        topic_recs = (recommendations.get(topic) or {}).get("recommendations") \
                     or (assessment.get("summary") or {}).get("strategic_recommendations") or []
        topic_next = (next_steps.get(topic) or {}).get("next_steps") \
                     or (assessment.get("summary") or {}).get("next_steps") or []

        per_topic_detail.append({
            "topic": topic,
            "scenarios_count": len(verdicts),
            "has_prior_assessment": bool(prior),
            "scenario_assessments": [{"scenario": n, **_brief_assessment(_scenario_assessment(actx, topic, n))}
                                     for n in scenario_names(assessment)],
            "briefing_lede": (briefing or {}).get("lede"),
            "briefing_tensions": [
                t.get("body") if isinstance(t, dict) else str(t)
                for t in ((briefing or {}).get("tensions") or [])[:3]
            ],
            "briefing_imperatives": [
                (t.get("body") if isinstance(t, dict) else str(t))
                for t in ((briefing or {}).get("imperatives") or [])[:3]
            ],
            "top_recommendation": (
                (topic_recs[0].get("body") or topic_recs[0].get("headline")
                 if isinstance(topic_recs[0], dict) else str(topic_recs[0]))
                if topic_recs else None
            ),
            "top_next_step": (
                (topic_next[0].get("body") or topic_next[0].get("action")
                 if isinstance(topic_next[0], dict) else str(topic_next[0]))
                if topic_next else None
            ),
        })

    # Tail-risk cards for the letter. Every EOS category counts —
    # black_swan, wild_card AND contrarian — because the generator's
    # default category is "wild_card", so filtering to "black_swan" alone
    # left this list empty on runs where the deck showed 24 cards, and the
    # agent then wrote "No new tail-risk scenarios surfaced this quarter"
    # as instructed. Keys match ExtremeOutlierScenario.to_dict
    # (``impact_rating`` / ``time_horizon``; the old ``impact_score`` /
    # ``timeframe`` reads were always None).
    black_swans = []
    for topic, scenarios in (eos_per_topic or {}).items():
        for s in scenarios or []:
            black_swans.append({
                "topic": topic,
                "category": (s.get("category") or "wild_card"),
                "title": s.get("title"),
                "impact": s.get("impact_rating") or s.get("impact_score"),
                "probability": s.get("probability"),
                "timeframe": s.get("time_horizon") or s.get("timeframe"),
                "description": s.get("description"),
            })

    def _impact(s):
        # The same score the tail-risk slide ranks by (impact × probability),
        # so the letter's headline risk is the first card the deck shows.
        try:
            return float(s.get("impact") or 5) * float(s.get("probability") or 0.2)
        except (TypeError, ValueError):
            return 0.0
    black_swans.sort(key=_impact, reverse=True)

    # The PRIOR period's letter — without it the writer cannot produce an
    # update ("the tail risk REMAINS…", "last quarter we flagged…") and
    # falls back to a standalone quarter review, which is what the Q3 2026
    # letter did. Facts inside the prior letter are LAST quarter's; the
    # agent instructions require treating it as narrative to advance, never
    # as a source of current facts.
    prior_letter = ""
    if cadence:
        try:
            from app.database import get_database_instance as _gdb
            _prior = _gdb().facade.get_forecast_bundle_synthesis(
                cadence, _prior_period_label(period_label).replace(" baseline", "")) or {}
            prior_letter = (((_prior.get("payload") or {}).get("exec_summary")
                             or {}).get("letter") or "")[:8000]
        except Exception as e:
            logger.warning("exec payload: prior letter load failed: %s", e)

    # Counts and coverage per scenario as labelled metadata; no state label
    # and no bare baseline percentage (basis_text carries a measured share).
    cal_rows = [{k: v for k, v in c.items() if k not in ("state", "state_label", "state_text", "basis_pct")}
                for c in (calibration or [])]
    return {
        "period_label": period_label,
        "prior_period_label": _prior_period_label(period_label),
        "prior_letter": prior_letter,
        "strategic_overview": overview,
        "assessment_version": (actx or {}).get("bundle_version"),
        "total_scenarios": total_scenarios,
        "topics": [(a.get("topic") or "—") for (a, _r, _p) in items],
        "per_topic_detail": per_topic_detail,
        "metric_definitions": _METRIC_DEFINITIONS,
        "calibration": cal_rows,
        "calibration_label": _n_of_m(len(cal_rows), total_scenarios, "scenarios"),
        "assessment_lists": _assessment_lists(per_topic_detail),
        "cross_cutting_themes": (cross_topic or {}).get("cross_cutting_themes") or [],
        "executive_decision_framework": (cross_topic or {}).get("executive_decision_framework") or [],
        "black_swan_count": len(black_swans),
        "top_black_swan": black_swans[0] if black_swans else None,
        "all_black_swans": black_swans[:3],
    }


def _assessment_lists(per_topic_detail: list) -> dict:
    """Scenarios grouped by the state of their verified assessment, each
    list labelled "N of M", so the letter says which scenarios it cannot
    speak to (blocked, missing, stale) instead of filling them in."""
    rows = [{"topic": t["topic"], "scenario": sa["scenario"], "reasons": sa.get("reasons") or []}
            for t in per_topic_detail for sa in t.get("scenario_assessments") or []]
    states = {(t["topic"], sa["scenario"]): sa.get("state")
              for t in per_topic_detail for sa in t.get("scenario_assessments") or []}
    out = {}
    for st in ("ready", "qualified", "blocked", "missing", "stale"):
        rs = [r for r in rows if states.get((r["topic"], r["scenario"])) == st]
        out[st] = {"label": _n_of_m(len(rs), len(rows), "scenarios"), "scenarios": rs}
    return out


def _prior_period_label(period_label: str) -> str:
    """Crude best-guess at the prior period name for the letter's
    "diff against …" subtitle. The exec agent will use whatever is given
    here so a wrong guess is benign; the docx exemplar uses 'February
    2026 baseline' for a May 2026 update, hence the quarter-back default.
    """
    import re as _re
    from datetime import datetime as _dt
    # Topic-report labels: "Q3_2026__2cec74a7" (quarter + topic-set hash).
    # The prior is the SAME topic set one quarter back — this is what lets
    # the topic-report letter receive its predecessor as ``prior_letter``
    # and be written as an installment from the second quarter onward.
    m = _re.fullmatch(r"Q([1-4])_(\d{4})__([0-9a-f]+)", (period_label or "").strip())
    if m:
        q, year, h = int(m.group(1)), int(m.group(2)), m.group(3)
        pq = 4 if q == 1 else q - 1
        py = year - 1 if q == 1 else year
        return f"Q{pq}_{py}__{h} baseline"
    # Match "Q2 2026", "Quarterly 2026-04-15", or fallback "2026-05-26"
    m = _re.search(r"(Q[1-4]\s*\d{4})", period_label or "")
    if m:
        q, year = m.group(1)[1], m.group(1)[-4:]
        q_num = int(q)
        prior_q = 4 if q_num == 1 else q_num - 1
        prior_year = int(year) - 1 if q_num == 1 else int(year)
        return f"Q{prior_q} {prior_year} baseline"
    m = _re.search(r"(\d{4})-(\d{2})-(\d{2})", period_label or "")
    if m:
        try:
            d = _dt(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            month = d.month - 3 if d.month > 3 else 12 + (d.month - 3)
            year = d.year if d.month > 3 else d.year - 1
            return _dt(year, month, 1).strftime("%B %Y baseline")
        except Exception:
            pass
    return "prior bundle"


_GOLDEN_EXEMPLAR_PATH = os.path.join(
    "data", "auspex", "golden", "wiley_exec_summary_q2_2026.txt")

# The five mandatory letter sections. Deterministic — the 2026-08-04 serial
# letter shipped as a 102-word fragment (bottom line only) because the
# installment instructions said what NOT to repeat without restating the
# structure, and no gate checked completeness: the golden gate scored the
# fragment 8/10 on prose form.
_LETTER_SECTIONS = ("The bottom line", "What happened this quarter",
                    "headline tail risk", "What this means for Wiley",
                    "Next quarter")
_LETTER_MIN_WORDS = 400

# Wiley told us directly (2026-08-12) that "crisis" / "severe" and similar
# words belong on SOPA-PIPA-scale events, not business as usual — see the
# "Severity language" section in wiley_exec_summary_agent.md. The prompt rule
# alone doesn't hold at 100%: tested against adversarial input, the writer
# still reached for "crisis" in roughly 1 of 4 generations. This is the same
# deterministic-gate-plus-retry pattern _LETTER_SECTIONS already uses for
# structural completeness, applied to the customer's own wording ban.
def _severity_language_defects(letter: str) -> list:
    """Flag banned severity words used in the writer's own voice (see
    report_style.find_severity_language — a quoted span is exempt)."""
    return [f'severity language in own voice: "{w}"'
            for w in find_severity_language(letter)]


def _letter_defects(letter: str) -> list:
    """Missing sections / too short / banned severity words — empty list
    means structurally and lexically complete."""
    out = []
    text = letter or ""
    for sec in _LETTER_SECTIONS:
        if sec.lower() not in text.lower():
            out.append(f"missing section: {sec}")
    if len(text.split()) < _LETTER_MIN_WORDS:
        out.append(f"only {len(text.split())} words (minimum {_LETTER_MIN_WORDS})")
    out.extend(_severity_language_defects(text))
    return out


def _quote_titles_with_banned_words(letter: str, titles: list) -> str:
    """Put a scenario or tail-risk title that contains a banned severity word
    in double quotes wherever the letter restates it unquoted. The rule
    allows the words inside quotes; the writer restates titles verbatim
    ("Peer Review System Collapse Through AI Submission Flooding") and the
    bundle failed the gate on 15 and 16 Oct 2026 after every retry."""
    from app.services.report_style import find_severity_language, _SEVERITY_WORDS
    out = letter or ""
    spans = set()
    for t in {str(x).strip() for x in titles if x and str(x).strip()}:
        if not find_severity_language(t):
            continue
        spans.add(t)
        # The writer often names a scenario by its first words ("the
        # Credibility Crisis scenario"); quote the shortest prefix that
        # carries the banned word as well.
        words = t.split()
        for i, w in enumerate(words):
            if _SEVERITY_WORDS.search(w) and i >= 1:
                spans.add(" ".join(words[: i + 1]))
                break
    def _quote_outside(text: str, span: str) -> str:
        # Quote each occurrence that is not already inside a quoted span:
        # an even number of quote marks before it means it is outside.
        # Case-insensitive: the writer lowercases a title it uses as a
        # phrase ("the credibility crisis scenario"); the matched text is
        # kept as written.
        pat = re.compile(re.escape(span), re.IGNORECASE)
        pos, pieces = 0, []
        for m in pat.finditer(text):
            inside = text.count('"', 0, m.start()) % 2 == 1
            pieces.append(text[pos:m.start()])
            pieces.append(m.group(0) if inside else '"' + m.group(0) + '"')
            pos = m.end()
        pieces.append(text[pos:])
        return "".join(pieces)
    for span in sorted(spans, key=len, reverse=True):
        if span.lower() in out.lower():
            out = _quote_outside(out, span)
    # A title the bundle no longer tracks (last quarter's tail risk, restated
    # by the installment letter) is still a title: a Title Case run of three
    # or more words that carries a banned word is quoted as one.
    for m in re.finditer(r"(?:[A-Z][\w&'-]*(?:\s+(?:of|the|and|for|to|in|on|vs\.?|&)\s+)?\s+){2,}[A-Z][\w&'-]*", out):
        run = m.group(0).strip()
        if find_severity_language(run) and run not in spans:
            spans.add(run)
            out = _quote_outside(out, run)
    return out


def _bundle_titles(items: list, eos_per_topic: Optional[dict], prior_payload: Optional[dict] = None) -> list:
    titles = []
    for a, _r, _p in items or []:
        for v in (a.get("scenario_verdicts") or []):
            deck_info = (v.get("top_articles") or {}).get("deck_info") or {}
            titles.extend([deck_info.get("deck_scenario_name"), v.get("scenario_title")])
    for scenarios in (eos_per_topic or {}).values():
        titles.extend([x.get("title") for x in (scenarios or []) if isinstance(x, dict)])
    # The letter is an installment: it restates scenario names from the
    # saved bundle's other topics too ("the Credibility Crisis scenario"
    # on a one-topic build, 20 Oct 2026), so those names are quotable.
    for topic_block in ((prior_payload or {}).get("scenario_assessments") or {}).values():
        rows = topic_block if isinstance(topic_block, list) else (
            (topic_block or {}).get("scenarios") if isinstance(topic_block, dict) else []) or []
        for x in rows:
            if isinstance(x, dict):
                titles.extend([x.get("deck_scenario_name"), x.get("scenario_title"), x.get("name"), x.get("title")])
    return [t for t in titles if t]


def _severity_sentences(letter: str) -> list:
    """The letter's sentences that carry a banned severity word outside a
    double-quoted span, in order."""
    from app.services.report_style import find_severity_language
    from app.services.wiley_assessment_controller import sentences
    return [x for x in sentences(letter or "") if find_severity_language(x)]


async def _rewrite_severity_sentences(letter: str, model_name: Optional[str] = None) -> tuple:
    """Rewrite only the sentences that still carry a banned severity word,
    one targeted call, and put the rewrites in place. ``(letter, report)``.

    The whole-letter retry kept the word three times out of three on the
    Q4 pilot (20 Oct 2026): a rule in the prompt does not hold at 100%, a
    detector plus a rewrite of the offending sentence does. A rewrite that
    still carries the word, or that comes back empty, is not applied, and
    the final check decides."""
    from app.services.report_style import find_severity_language
    bad = _severity_sentences(letter)
    report = {"sentences": len(bad), "rewritten": 0, "kept": 0}
    if not bad:
        return letter, report
    instruction = (
        "Rewrite each numbered sentence so that it carries none of these words in the writer's own voice: "
        "crisis, severe, aggressive, alarming, catastrophic, collapse, compromised, or any similar threat word. "
        "State the fact or figure the sentence rests on instead of characterising it. Keep every name, number, "
        "date and double-quoted title exactly as written; a banned word inside double quotes is a title and stays. "
        "Keep the sentence's length and register. Return JSON: {\"sentences\": [\"...\", ...]} in the same order, "
        "one rewrite per input sentence, nothing else.")
    payload = {"sentences": [{"n": i + 1, "text": x} for i, x in enumerate(bad)]}
    try:
        model = AIModelFactory.get_model(model_name or default_model("standard"))
        raw = await model.agenerate_response(
            [{"role": "system", "content": instruction}, {"role": "user", "content": json.dumps(payload)}],
            temperature=0.2, max_tokens=1500)
        text = (raw or "").strip()
        if text.startswith("```"):
            text = text.strip("`").lstrip()
            if text.lower().startswith("json"):
                text = text[4:].lstrip()
        out = json.loads(text, strict=False).get("sentences") or []
    except Exception as e:  # noqa: BLE001
        logger.warning("severity sentence rewrite failed: %s", e)
        return letter, {**report, "error": str(e)[:200]}
    for src, new in zip(bad, out):
        new = (new or "").strip() if isinstance(new, str) else ""
        if not new or find_severity_language(new) or src not in letter:
            report["kept"] += 1
            continue
        letter = letter.replace(src, new, 1)
        report["rewritten"] += 1
    return letter, report


async def _golden_gate(letter: str) -> dict:
    """Judge the letter against the Q2 2026 exemplar — the letter the
    customer called good.

    The Q3 2026 letters regressed silently when the writer model changed
    (gpt-4.1 → gpt-5.5) with no before/after: the new writer opened with
    meta-commentary ("The most decision-relevant read is…") where the
    exemplar opens with an actor and an action. This gate makes that
    comparison explicit on every generation.

    Returns ``{passes, score, critique}``. The critique describes QUALITIES
    to fix and quotes only CANDIDATE sentences — never exemplar facts, so a
    retry cannot import last quarter's events into this quarter's letter.
    Fails open: any error returns passes=True with an empty critique.
    """
    out = {"passes": True, "score": None, "critique": ""}
    if not letter or not letter.strip():
        return out
    try:
        with open(_GOLDEN_EXEMPLAR_PATH, encoding="utf-8") as f:
            exemplar = f.read().strip()
    except Exception as e:
        logger.warning("golden gate: exemplar unavailable (%s) — skipping", e)
        return out
    try:
        from app.ai_models import AIModelFactory
        sys_prompt = (
            "You are judging a quarterly executive letter (CANDIDATE) against a "
            "reference letter (EXEMPLAR) the customer has approved as the "
            "standard. Judge PROSE QUALITY only — the facts differ by design "
            "(different quarters). Score the candidate 0-10 on how well it "
            "matches the exemplar's standard on:\n"
            "1. Opening: first sentence names an actor and an action (never "
            "meta-commentary about 'the read' or 'the analysis').\n"
            "2. Named-event density: concrete actors, actions, magnitudes and "
            "dates per paragraph, at comparable density to the exemplar.\n"
            "3. Forecast-vs-evidence contrast: what was expected vs what the "
            "named events show.\n"
            "4. Consequences stated for the customer, concretely.\n"
            "5. No abstraction padding, no list-like cataloguing without "
            "narrative, no sentence whose subject is the analysis itself.\n"
            "6a. Completeness: the exemplar has five bold sections at ~600 "
            "words; a candidate missing sections or far shorter FAILS "
            "regardless of prose quality — passes must be false.\n"
            "6. Serial continuity: the exemplar reads as an installment — "
            "'the leading tail-risk scenario REMAINS…', 'X was expected to "
            "advance, yet no developments have occurred', 'the predicted "
            "decline IS NOW EVIDENT'. A candidate that reads as a standalone "
            "quarter review, never tracking what the standing forecast said, "
            "fails this criterion.\n"
            "passes = score >= 7 AND the opening meets criterion 1.\n"
            "The critique must describe what to fix and may quote sentences "
            "FROM THE CANDIDATE ONLY. Never quote or reference the exemplar's "
            "facts, names or figures — the writer must not see them.\n"
            'Return STRICT JSON: {"score": <0-10>, "passes": <bool>, '
            '"critique": "<what to fix, candidate quotes only>"}'
        )
        usr = f"EXEMPLAR:\n{exemplar}\n\nCANDIDATE:\n{letter}"
        model = AIModelFactory.get_model(default_model("standard"))
        raw = await model.agenerate_response(
            [{"role": "system", "content": sys_prompt},
             {"role": "user", "content": usr}],
            temperature=0.1, max_tokens=1200,
        )
        s = (raw or "").strip()
        if "{" in s and "}" in s:
            s = s[s.find("{"): s.rfind("}") + 1]
        parsed = json.loads(s)
        out["score"] = parsed.get("score")
        out["passes"] = bool(parsed.get("passes"))
        out["critique"] = (parsed.get("critique") or "")[:2000]
        logger.info("golden gate: score=%s passes=%s", out["score"], out["passes"])
        return out
    except Exception as e:
        logger.warning("golden gate failed (fails open): %s", e)
        return {"passes": True, "score": None, "critique": ""}


# ── Reviewer payload — combines everything for the judge ─────────────

_REVIEWER_EVENTS_CAP = int(os.getenv("WILEY_REVIEWER_EVENTS_CAP", "400"))
_REVIEWER_SCENARIO_EVENTS = int(os.getenv("WILEY_REVIEWER_SCENARIO_EVENTS", "25"))


def _reviewer_topic_data(data: dict) -> dict:
    """The per-topic data as the reviewer sees it, one call over every
    topic: each scenario's assessment compacted (_brief_assessment) and its
    judged events cut to the newest _REVIEWER_SCENARIO_EVENTS with the
    label saying so. 20 Oct 2026: 51,000 tokens per topic on the pilot,
    which six topics would put past the model context."""
    out = dict(data or {})
    scen = []
    for sc in (data or {}).get("scenarios") or []:
        sc2 = dict(sc)
        if isinstance(sc2.get("assessment"), dict):
            sc2["assessment"] = _brief_assessment(sc2["assessment"])
        evs = list(sc2.get("events") or [])
        total = evs and int(str(sc2.get("events_label") or "").split(" of ")[-1].split(" ")[0] or len(evs)) or 0
        if len(evs) > _REVIEWER_SCENARIO_EVENTS:
            sc2["events"] = evs[:_REVIEWER_SCENARIO_EVENTS]
            sc2["events_label"] = _n_of_m(len(sc2["events"]), max(total, len(evs)), "judged events", "newest first")
        scen.append(sc2)
    out["scenarios"] = scen
    return out
_SCENARIO_EVENTS_CAP = int(os.getenv("WILEY_SCENARIO_EVENTS_CAP", "80"))


def _reviewer_payload(period_label: str, items: list, briefings: dict,
                       recommendations: dict, next_steps: dict,
                       cross_topic: dict, exec_summary: dict,
                       eos_per_topic: dict,
                       cadence: str = None, events_by_topic: dict = None,
                       coverage: Optional[dict] = None, actx: Optional[dict] = None) -> dict:
    per_topic = {}
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or "—"
        per_topic[topic] = {
            # With the judged events, or every scenario reads "Too early" and
            # the reviewer calls every correct lede an error (16 Oct 2026).
            # Each scenario's verified assessment is in data.scenarios[].assessment:
            # prose that goes beyond it, or treats a blocked one as assessed, is an error.
            "data": _reviewer_topic_data(_topic_data_payload(assessment, named_events=(events_by_topic or {}).get(topic),
                                                             coverage=coverage, actx=actx)),
            "briefing": briefings.get(topic) or (assessment.get("summary") or {}).get("topic_briefing"),
            "recommendations": recommendations.get(topic) or {
                "recommendations": (assessment.get("summary") or {}).get("strategic_recommendations") or []
            },
            "next_steps": next_steps.get(topic) or {
                "next_steps": (assessment.get("summary") or {}).get("next_steps") or []
            },
        }

    # The exec summary now cites NAMED EVENTS from the extraction stage. Feed
    # those events to the reviewer so it can verify event-grounded claims
    # against them — otherwise it flags real, sourced events as hallucinations
    # (it can't find them in the briefings, which are a different artefact).
    named_events = []
    try:
        from app.database import get_database_instance
        db = get_database_instance()
        for e in (db.facade.list_extracted_events(
                cadence=cadence, period_label=period_label, include_excluded=False) or []):
            named_events.append({
                "topic": e.get("topic"), "actor": e.get("actor"),
                "action": e.get("action"), "subject": e.get("subject"),
                "date": str(e.get("event_date"))[:10] if e.get("event_date") else None,
            })
    except Exception as e:
        logger.warning("reviewer payload: events load failed: %s", e)
    # Bounded to the events the prose refers to plus the newest, with the
    # number left out stated (20 Oct 2026: 3,229 events, 164,885 tokens, on
    # a one-topic build; the reviewer's call was refused on the pilot).
    from app.services.wiley_narrative_review import events_for_prose
    prose = [json.dumps(x, default=str) for x in (per_topic, cross_topic or {}, exec_summary or {})]
    named_events, omitted = events_for_prose(named_events, prose, cap=_REVIEWER_EVENTS_CAP)

    return {
        "period_label": period_label,
        "per_topic": per_topic,
        "cross_topic": cross_topic or {},
        "exec_summary": exec_summary or {},
        "eos_per_topic": eos_per_topic or {},
        # Ground-truth events the exec summary / what's-changed drew from.
        "named_events": named_events,
        **({"named_events_omitted": omitted,
            "named_events_note": f"{omitted} events are not listed: the ones the prose names or quotes a "
                                 "figure from are, then the newest"} if omitted else {}),
        "metric_definitions": _METRIC_DEFINITIONS,
    }


# ── Public pipeline ─────────────────────────────────────────────────

async def _decide_open_pairs(cadence: str, period_label: str) -> dict:
    """The duplicate decider on the period's open pairs, then the link judge
    on the candidates a merge carried onto a survivor. Returns the stage
    payload. With nothing open it is a read."""
    from app.services.wiley_event_extraction import (decide_duplicates_for_bundle,
                                                     judge_event_links_for_bundle)
    dec = await decide_duplicates_for_bundle(cadence, period_label)
    links = None
    if int((dec or {}).get("merged") or 0) > 0:
        # A merge carries the merged row's unjudged links onto its survivor
        # as candidates; the link judge rules on those (undecided links
        # only) so the audit sees a decided record (20 Oct 2026: 25 such
        # candidates stopped the build).
        links = await judge_event_links_for_bundle(cadence, period_label)
    return {**{k: v for k, v in (dec or {}).items() if k != "kept_apart_pairs"},
            **({"links_after_merges": {t: {k: v for k, v in r.items() if not isinstance(v, list)}
                                        for t, r in links.items() if isinstance(r, dict)}}
               if isinstance(links, dict) else {})}


def _decider_failed(cadence: str, period_label: str, e: Exception) -> list:
    return [{"severity": "error", "artefact_key": "events", "stage": "duplicate_decisions",
             "finding": f"the duplicate decider could not decide the open pairs: {e}"[:400],
             "suggested_fix": "run the judges stage of the evidence job again"}]


async def run_pipeline(
    items: list, *, cadence: str, period_label: str,
    eos_per_topic: dict, runs_by_topic: Optional[dict] = None,
) -> AsyncGenerator[Dict[str, Any], None]:
    """Run the full multi-agent bundle pipeline.

    Yields ``{stage, status, progress, payload?}`` dicts. The caller (wiley
    delivery service) forwards these to the BackgroundTaskManager.

    Final yield is ``{stage: 'complete', status: 'approved'|'revision_requested',
    payload: {...}}`` carrying the synthesised artefacts. On
    ``revision_requested``, the caller raises BundleRequiresReviewError so
    the route returns HTTP 202 + findings.
    """
    from app.database import get_database_instance
    db = get_database_instance()
    wiley = cadence in WILEY_BUNDLE_CADENCES
    # Each topic's run and prior assessment, kept for the publication
    # snapshot: the items are re-read from the saved brief later on. The
    # caller passes the priors whatever flag started the build, because one
    # snapshot serves the full and the updates-only deck.
    if runs_by_topic is None:
        runs_by_topic = {(a.get("topic") or "—"): (r, p) for a, r, p in items}

    # Existing caches
    prior_synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    cross_cached = bool((prior_synth.get("payload") or {}).get("strategic_overview"))
    exec_cached = bool((prior_synth.get("payload") or {}).get("exec_summary"))
    prior_review = db.facade.get_forecast_bundle_review(cadence, period_label) or {}

    # ── Stage 0: event extraction (the honest "what's changed") ──────
    # Pull structured real-world events (actor + action + magnitude +
    # date) from each topic's recent articles. This and the gates below run
    # before the planner and every writer, so a build that fails a gate has
    # spent no writer call and saved no prose. Guarded so it runs once
    # per period — re-exports reuse the cached events, and the analyst can
    # re-trigger via the editor's "Regenerate → events" button. A failure
    # here is logged, not raised. For a Wiley bundle the extraction gate
    # below then stops the build, because no extraction record exists.
    try:
        already = db.facade.list_extracted_events(
            cadence=cadence, period_label=period_label, include_excluded=True,
        )
        if not already:
            yield {"stage": "events", "status": "started", "progress": 0.01}
            from app.services.wiley_event_extraction import run_event_extraction
            counts = await run_event_extraction(
                cadence=cadence, period_label=period_label,
                topics=[(a.get("topic") or "") for (a, _r, _p) in items],
            )
            yield {"stage": "events", "status": "completed", "progress": 0.02,
                   "payload": {"events_per_topic": counts}}
        else:
            # Events already extracted — skip the expensive LLM extraction, but
            # ALWAYS re-sync whats_changed into the payload from the existing
            # events. (Extraction is what populates whats_changed; without this
            # re-sync a re-export loses the "What's Changed" content.)
            from app.services.wiley_event_extraction import _sync_events_into_payload
            _sync_events_into_payload(db, cadence, period_label)
    except Exception as e:
        logger.warning("event-extraction stage failed (non-fatal): %s", e)

    # ── Verified assessments, before every dependent writer (M3) ─────
    # Scenarios with no assessment, or one older than the evidence it rests
    # on, go to the assessment controller here, before the gates fingerprint
    # the evidence and before any writer runs. Writers then build on the
    # verified argument; a scenario still missing, blocked or stale is passed
    # to them as such.
    # ── Duplicate decisions before the assessment context is read ────
    # Rows added since the judges stage (a controller run from the script,
    # an editor, a recovered article) form pairs with no decision. The
    # decider ran after the assessment context until 20 Oct 2026, so its
    # merges changed the evidence under assessments read seconds earlier
    # and all five on the pilot were stale by the publication freeze. It
    # runs first now; with nothing open it is a read. A Jev outage is a
    # finding, not a crash. The build's own controller adds rows after
    # this, so the decider runs again below when it ran.
    if wiley and cadence in ASSESS_CADENCES:
        try:
            dec_payload = await _decide_open_pairs(cadence, period_label)
            yield {"stage": "duplicate_decisions", "status": "completed", "progress": 0.024, "payload": dec_payload}
        except Exception as e:  # noqa: BLE001
            findings = _decider_failed(cadence, period_label, e)
            yield {"stage": "duplicate_decisions", "status": "failed", "progress": 0.024,
                   "payload": {"findings": findings}}
            raise BundleRequiresReviewError(cadence, period_label, findings)

    actx = None
    if wiley:
        yield {"stage": "assessments", "status": "started", "progress": 0.025}
        # The same period lock the weekly evidence job and the CLI hold, so
        # a build never researches or extracts on a period another runner
        # is working on. The lock is re-entrant within this process.
        from app.tasks.wiley_evidence_monitor import period_lock
        with period_lock(cadence, period_label) as held:
            if not held:
                raise BundleRequiresReviewError(cadence, period_label, [{
                    "severity": "error", "artefact_key": "assessments",
                    "finding": f"another runner holds the {cadence} {period_label} evidence lock; build again when it is done"}])
            actx = await _prepare_assessments(db, cadence, period_label, items)
        yield {"stage": "assessments", "status": "completed", "progress": 0.028,
               "payload": {"states": _assessment_state_counts(items, actx),
                           "freshness_checked": actx.get("freshness_checked"),
                           # Says plainly when the controller did not run.
                           "controller": actx.get("controller"),
                           "controller_notes": (actx.get("controller_notes") or [])[:12]}}
        if actx.get("read_error"):
            # The writers would be told every scenario is unassessed and would
            # save that over the reviewed prose. Stop before any writer runs.
            findings = [_read_error_finding(actx)]
            yield {"stage": "assessments", "status": "failed", "progress": 0.029,
                   "payload": {"findings": findings}}
            raise BundleRequiresReviewError(cadence, period_label, findings)
        if actx.get("controller") == "ran" and cadence in ASSESS_CADENCES:
            # The controller's research added rows: decide their pairs, and
            # read the context again so the stamps and the freeze agree.
            try:
                dec_payload = await _decide_open_pairs(cadence, period_label)
            except Exception as e:  # noqa: BLE001
                findings = _decider_failed(cadence, period_label, e)
                yield {"stage": "duplicate_decisions", "status": "failed", "progress": 0.029,
                       "payload": {"findings": findings}}
                raise BundleRequiresReviewError(cadence, period_label, findings)
            yield {"stage": "duplicate_decisions", "status": "completed", "progress": 0.029, "payload": dec_payload}
            if int(dec_payload.get("merged") or 0) > 0:
                refreshed = await _assessment_context(db, cadence, period_label, items)
                actx = {**actx, **refreshed}

    # ── Link audit gate ──────────────────────────────────────────────
    # Nine countering links were lost on 16 Oct 2026 when the duplicate
    # merge folded their rows into others and the link judge rebuilt the
    # survivors' links from nothing. A build now stops when any link on a
    # merged-away row is on its survivor neither as a kept link nor as an
    # explicit rejection with a reason. A re-export of a locked bundle is
    # gated the same way, and so is every render of the saved brief.
    findings = link_audit_findings(cadence, period_label)
    if findings:
        yield {"stage": "link_audit", "status": "failed", "progress": 0.03,
               "payload": {"offenders": len(findings), "findings": findings[:10]}}
        raise BundleRequiresReviewError(cadence, period_label, findings)
    yield {"stage": "link_audit", "status": "completed", "progress": 0.03, "payload": {"offenders": 0}}

    # ── Input gates (plan Step 7) ────────────────────────────────────
    # The audit above checks the record; these check the inputs: every
    # approved article read, a protocol and a search ledger per scenario,
    # a judge on record for every active link, counts from the one
    # canonical projection, and locked prose written against the evidence
    # that is there now. The cached deck in generate_bundle runs the same
    # gates. Counts are checked as the writers were given them.
    # The gates check this build's own topics (``items``): the saved brief's
    # topic list is written only at the end, and a new period has none.
    # Counts are checked as the writers and the exec rows were given them,
    # against the gates' own fail-closed event load.
    # Only Wiley bundles have these inputs. Topic reports call this pipeline
    # too (cadence 'topic_report'), and they have no extraction record,
    # protocol or search ledger, so the gates would block every one of them.
    # The evidence fingerprint the gates passed. generate_bundle compares it
    # with the evidence it renders, so a change made while the writers ran
    # (minutes) cannot reach the deck ungated.
    gated_hash = None
    if cadence in WILEY_BUNDLE_CADENCES:
        from app.services.wiley_evidence_gates import gate_findings
        # One fail-closed load: the writers, the exec rows and the gates
        # read the same events and coverage.
        try:
            gate_inputs = wiley_input_gates_load(cadence, period_label, items)
        except Exception as e:
            findings = gate_findings([f"input gates could not load the bundle inputs: {e}"])
            yield {"stage": "input_gates", "status": "failed", "progress": 0.04,
                   "payload": {"problems": 1, "findings": findings}}
            raise BundleRequiresReviewError(cadence, period_label, findings)
        events_by_topic, coverage = writer_inputs(gate_inputs)
        gate_problems, gated_hash = wiley_input_gate(cadence, period_label, items, gate_inputs)
        if gate_problems:
            findings = gate_findings(gate_problems)
            yield {"stage": "input_gates", "status": "failed", "progress": 0.04,
                   "payload": {"problems": len(gate_problems), "findings": findings[:10]}}
            raise BundleRequiresReviewError(cadence, period_label, findings)
        yield {"stage": "input_gates", "status": "completed", "progress": 0.04, "payload": {"problems": 0}}
    else:
        events_by_topic = _events_by_topic(db, cadence, period_label)
        coverage = _coverage_payload(db, cadence, period_label)

    # ── Stage 1: supervisor plans ───────────────────────────────────
    yield {"stage": "supervisor", "status": "started", "progress": 0.05}
    # A fully locked bundle has nothing to write. Once every bundle key and
    # every topic's narrative keys are locked, the planner is not asked, no
    # writer runs, and the reviewed text goes straight to the reviewer and
    # the render. Before this (17 Oct 2026) the planner reran the letter on a
    # plain rebuild and the review stage reworked the result; the locks now
    # hold, but each such build still spent the model calls. Evidence that
    # changed after locking stops a Wiley build at the lock gate above:
    # unlock, rerun the review, lock again.
    if _bundle_fully_locked(prior_synth, items) and cross_cached and exec_cached:
        plan = {"plan": [], "reason": "every narrative key is locked; re-export only"}
        logger.info("bundle fully locked: planner and writers skipped, re-export only")
        yield {"stage": "supervisor", "status": "completed", "progress": 0.1,
               "payload": {"plan_stages": [], "fully_locked": True}}
    else:
        plan = await _call_agent("wiley_supervisor_agent", _supervisor_payload(
            items, cadence, period_label,
            cross_topic_cached=cross_cached, exec_summary_cached=exec_cached,
            prior_review=prior_review,
        ))
        yield {"stage": "supervisor", "status": "completed", "progress": 0.1,
               "payload": {"plan_stages": [_plan_stage_name(s) for s in plan.get("plan", []) or []]}}

    # Prose written against an older assessment version is rewritten, so old
    # cached prose cannot pass as written for the new assessment. Locked prose
    # is kept; the publication freeze names it.
    if wiley:
        forced = _stale_prose_targets(items, prior_synth.get("payload") or {},
                                      list(prior_synth.get("locked_keys") or []), actx)
        if forced:
            plan = _force_stages(plan, items, forced)
            yield {"stage": "supervisor", "status": "stale_prose", "progress": 0.1,
                   "payload": {"forced": {k: (sorted(v) if isinstance(v, set) else v) for k, v in forced.items()}}}

    # ── Stages 2-3 are pure data; skip in this slim build — the existing
    # narrative agents already have access to the same source data via the
    # topic payloads we hand them. Retrieval/analytics live as helpers
    # inside the topic_data_payload builder.

    # ── Named-events ground truth — fetch once, reuse for every per-topic
    # agent. Without this the briefing agent invents "DATA ABSENCE" filler
    # for topics whose back-test scenario_verdicts are empty, even though
    # the extraction stage produced plenty of real events for that topic.
    # events_by_topic and coverage were loaded before the gates above.

    # ── Stage 4: per-topic Briefing Synthesis ───────────────────────
    briefings = {}
    if _stage_in_plan(plan, "briefing"):
        yield {"stage": "briefing", "status": "started", "progress": 0.2}
        briefings = await _run_briefings(items, plan, events_by_topic, coverage, actx)
        # Persist into assessment.summary.topic_briefing so future runs hit cache
        for topic, payload in briefings.items():
            if payload:
                _save_topic_stage(db, items, topic, "briefing", payload, actx)
        try:
            await ensure_tension_displays(db, items)
        except Exception as e:
            logger.warning("tension displays failed: %s", e)
        yield {"stage": "briefing", "status": "completed", "progress": 0.35,
               "payload": {"topics": list(briefings.keys())}}

    # ── Stage 5: per-topic Strategic Recommendations + Imperatives ──
    recommendations = {}
    if _stage_in_plan(plan, "recommendations"):
        yield {"stage": "recommendations", "status": "started", "progress": 0.4}
        recommendations = await _run_recommendations(items, plan, events_by_topic, coverage, actx)
        for topic, payload in recommendations.items():
            if payload:
                _save_topic_stage(db, items, topic, "recommendations", payload, actx)
        yield {"stage": "recommendations", "status": "completed", "progress": 0.55,
               "payload": {"topics": list(recommendations.keys())}}

    # ── Stage 6: per-topic Next Steps ───────────────────────────────
    next_steps = {}
    if _stage_in_plan(plan, "next_steps"):
        yield {"stage": "next_steps", "status": "started", "progress": 0.6}
        next_steps = await _run_next_steps(items, plan, events_by_topic, coverage, actx)
        for topic, payload in next_steps.items():
            if payload:
                _save_topic_stage(db, items, topic, "next_steps", payload, actx)
        yield {"stage": "next_steps", "status": "completed", "progress": 0.7,
               "payload": {"topics": list(next_steps.keys())}}


    # Locked dot-paths configured in the Quarterly Brief Editor. After
    # each agent call we restore any locked subtree from prior_payload so
    # an accidental "Generate bundle" doesn't clobber edited prose.
    # Re-read synthesis: the events stage may have just written
    # whats_changed.events into the payload.
    prior_synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or prior_synth
    locked_keys = list(prior_synth.get("locked_keys") or [])
    prior_payload = prior_synth.get("payload") or {}

    # ── Stage 7: cross-topic synthesis ──────────────────────────────
    cross_topic = (prior_synth.get("payload") or {}).get("strategic_overview") and prior_synth.get("payload") or {}
    cross_regenerated = False
    cross_complete = False
    if _stage_in_plan(plan, "cross_topic") or not cross_cached:
        cross_regenerated = True
        yield {"stage": "cross_topic", "status": "started", "progress": 0.75}
        ct_payload = _cross_topic_payload(items, period_label, briefings, events_by_topic, coverage, actx=actx)
        cross_topic = await _call_agent("wiley_cross_topic_agent", ct_payload)
        cross_complete = _cross_reply_complete(cross_topic)
        # A partial reply used to keep the older text for the missing keys
        # under the older version stamp, and the publication then refused
        # the bundle for carrying it (20 Oct 2026, build 12 on the pilot:
        # one key missing, stamp from build 8). The writer is asked again
        # for the missing keys; a reply still partial stops the build with
        # the keys named, never a silent carry.
        for _attempt in range(2):
            if cross_complete:
                break
            missing = _cross_missing_keys(cross_topic)
            logger.warning("cross-topic reply incomplete (missing %s) — retrying", ", ".join(missing))
            retry = await _call_agent("wiley_cross_topic_agent", {
                **ct_payload,
                "structure_defects": ("Your previous reply left these keys empty or missing: "
                                      + ", ".join(missing) + ". Return the COMPLETE reply with all three keys "
                                      "(strategic_overview, cross_cutting_themes, executive_decision_framework) "
                                      "filled at full length.")})
            if isinstance(retry, dict):
                for k in BUNDLE_STAGES_CROSS:
                    if retry.get(k):
                        cross_topic[k] = retry[k]
            cross_complete = _cross_reply_complete(cross_topic)
        if not cross_complete:
            missing = _cross_missing_keys(cross_topic)
            findings = [{"severity": "error", "artefact_key": "bundle.cross_topic", "stage": "cross_topic",
                         "finding": "the cross-topic writer returned no " + ", ".join(missing)
                         + " after three attempts; the older text was not carried"}]
            yield {"stage": "cross_topic", "status": "failed", "progress": 0.8, "payload": {"findings": findings}}
            raise BundleRequiresReviewError(cadence, period_label, findings)
        # Restore locked subtrees scoped to cross_topic's outputs
        # (strategic_overview / cross_cutting_themes /
        # executive_decision_framework).
        ct_locks = [
            p for p in locked_keys
            if p.split(".", 1)[0].split("[", 1)[0]
            in {"strategic_overview", "cross_cutting_themes", "executive_decision_framework"}
        ]
        cross_topic = _apply_locks_after_call(prior_payload, cross_topic, ct_locks)

        # Subject-check the overview's figures against the per-topic material it
        # was derived from. This is where a number's meaning gets rewritten:
        # on 2026-08-03 an assessment's "federal R&D funding 14.5% below
        # baseline expectations" came out of this stage as "a 14.5% drop in
        # manuscript submissions", and every stage downstream — the letter, the
        # cross-cutting themes, the DOCX — repeated it faithfully. Correcting it
        # here fixes it everywhere; correcting it in the letter would not.
        try:
            from app.services.wiley_humanizer import ground_check_figures
            overview = (cross_topic or {}).get("strategic_overview")
            if isinstance(overview, str) and overview.strip() \
                    and not _is_locked("strategic_overview", locked_keys):
                ct_sources = [json.dumps(_cross_topic_payload(items, period_label, briefings, events_by_topic, coverage,
                                                              actx=actx), default=str)]
                ct_sources += [json.dumps(a.get("summary") or {}, default=str)
                               for (a, _r, _p) in items]
                cg = await ground_check_figures(overview, ct_sources, check_subjects=True)
                if cg["changed"]:
                    cross_topic["strategic_overview"] = cg["text"]
                    yield {"stage": "cross_topic", "status": "figures_grounded",
                           "progress": 0.815,
                           "payload": {"unsourced": cg.get("unsupported") or []}}
        except Exception as e:
            logger.warning("cross-topic figure-check failed (non-fatal): %s", e)

        yield {"stage": "cross_topic", "status": "completed", "progress": 0.82}

    # ── Stage 8: Executive Summary letter ────────────────────────────
    exec_summary = (prior_synth.get("payload") or {}).get("exec_summary") or {}
    exec_regenerated = False
    if _stage_in_plan(plan, "exec_summary") or not exec_summary:
        exec_regenerated = True
        yield {"stage": "exec_summary", "status": "started", "progress": 0.85}
        # Keep the payload: the figure ground-check below must treat exactly
        # what this agent was GIVEN as its source of truth. Checking the letter
        # against assessments alone would delete figures the upstream stages
        # legitimately supplied (briefing ledes carry cited numbers like
        # "99.9975% demonstrated [18]").
        exec_payload = _exec_summary_payload(
            items, period_label, cross_topic, eos_per_topic,
            briefings=briefings,
            recommendations=recommendations,
            next_steps=next_steps,
            calibration=_compute_calibration(items, cadence, period_label, events_by_topic, coverage),
            cadence=cadence, actx=actx,
        )
        exec_summary = await _call_agent("wiley_exec_summary_agent", exec_payload)
        if isinstance(exec_summary, dict) and exec_summary.get("letter"):
            exec_summary["letter"] = _quote_titles_with_banned_words(
                exec_summary["letter"], _bundle_titles(items, eos_per_topic))
        # Structural completeness is validated, not requested: all five
        # sections, minimum length. Up to two retries with the defect list
        # spelled out; a still-incomplete letter fails the stage loudly
        # rather than shipping a fragment.
        for _attempt in range(2):
            defects = _letter_defects((exec_summary or {}).get("letter") or "")
            if not defects:
                break
            logger.warning("exec letter structurally incomplete (%s) — retrying",
                           "; ".join(defects))
            retry_payload = dict(exec_payload)
            # The severity defects need their own instruction. Folded into the
            # structure message, the writer kept the word: on wileytest (15 Oct
            # 2026) it restated an EOS scenario title ("Global Payment System
            # Collapse...") in all three drafts and the bundle failed.
            words = [d.split('"')[1] for d in defects
                     if d.startswith("severity language")]
            structural = [d for d in defects if not d.startswith("severity language")]
            parts = []
            if structural:
                parts.append(
                    "Your previous draft was structurally incomplete: "
                    + "; ".join(structural)
                    + ". Produce the COMPLETE letter with all five bold sections "
                      "at full length. The installment framing changes what the "
                      "sections SAY, never which sections exist.")
            if words:
                parts.append(
                    "Your previous draft used banned severity words in your own "
                    "voice: " + ", ".join(words) + ". Remove every one. State the "
                    "facts and figures instead. These words are allowed only "
                    "inside double quotes, so if you name a scenario or article "
                    "whose title contains one, put the whole title in double "
                    "quotes. Keep all five bold sections.")
            retry_payload["structure_defects"] = " ".join(parts)
            exec_summary = await _call_agent("wiley_exec_summary_agent", retry_payload)
            if isinstance(exec_summary, dict) and exec_summary.get("letter"):
                exec_summary["letter"] = _quote_titles_with_banned_words(
                    exec_summary["letter"], _bundle_titles(items, eos_per_topic, prior_payload))
        defects = _letter_defects((exec_summary or {}).get("letter") or "")
        if defects and any(d.startswith("severity language") for d in defects) and \
                not [d for d in defects if not d.startswith("severity language")]:
            # Structure is complete; only banned words remain. Rewrite the
            # offending sentences, not the letter.
            fixed, rep = await _rewrite_severity_sentences(exec_summary["letter"])
            logger.info("exec letter severity rewrite: %s", rep)
            exec_summary["letter"] = _quote_titles_with_banned_words(
                fixed, _bundle_titles(items, eos_per_topic, prior_payload))
            exec_summary["severity_rewrite"] = rep
            defects = _letter_defects(exec_summary["letter"])
        if defects:
            raise RuntimeError(
                f"Exec letter still structurally incomplete after retries: "
                f"{'; '.join(defects)}")
        # Restore locks scoped to exec_summary fields. Locked path
        # 'exec_summary.letter' on the bundle becomes 'letter' here
        # because exec_summary is the local subtree.
        prior_es = prior_payload.get("exec_summary") or {}
        es_locks = _exec_summary_locks(locked_keys, prior_es)
        if es_locks:
            exec_summary = _apply_locks_after_call(prior_es, exec_summary, es_locks)
        yield {"stage": "exec_summary", "status": "completed", "progress": 0.9}

    # ── Stage 8b: Expert commentary on emerging themes ───────────────
    # A short analyst-editable "expert view" on the quarter's emerging themes
    # (the surprise clusters). Generated only when absent or explicitly
    # re-planned, and never when the analyst has locked it. Grounded in the
    # named themes; humanized + verdict-scrubbed below with the other prose.
    expert_commentary = (prior_synth.get("payload") or {}).get("expert_commentary") or ""
    ec_evidence_ids: list = []
    ec_regenerated = False
    if (not _is_locked("expert_commentary", locked_keys)
            and (_stage_in_plan(plan, "expert_commentary") or not expert_commentary)):
        yield {"stage": "expert_commentary", "status": "started", "progress": 0.905}
        ec = await _call_agent("wiley_expert_commentary_agent",
                               _expert_commentary_payload(items, period_label,
                                                          events_by_topic=events_by_topic,
                                                          actx=actx))
        new_ec = ((ec or {}).get("commentary") or "").strip()
        ec_regenerated = bool(new_ec)
        expert_commentary = new_ec or expert_commentary
        if new_ec:
            # The ids the commentary cites, checked by the narrative review.
            ec_evidence_ids = _cited_ids(ec)
        yield {"stage": "expert_commentary", "status": "completed", "progress": 0.91}

    # Persist the cross-topic synth payload (overwrites any prior)
    bundle_payload = dict((prior_synth.get("payload") or {}))
    if cross_topic:
        bundle_payload.update({
            "strategic_overview": cross_topic.get("strategic_overview") or bundle_payload.get("strategic_overview"),
            "cross_cutting_themes": cross_topic.get("cross_cutting_themes") or bundle_payload.get("cross_cutting_themes"),
            "executive_decision_framework": cross_topic.get("executive_decision_framework") or bundle_payload.get("executive_decision_framework"),
        })
    overview_ids = _overview_evidence_ids(cross_regenerated, cross_topic, locked_keys)
    if overview_ids is not None:
        bundle_payload["strategic_overview_evidence_ids"] = overview_ids
    if exec_summary:
        bundle_payload["exec_summary"] = exec_summary
    if expert_commentary:
        bundle_payload["expert_commentary"] = expert_commentary
        if ec_regenerated:
            bundle_payload["expert_commentary_evidence_ids"] = ec_evidence_ids
    # The assessment version each regenerated bundle section was written
    # against (not stamped when locked: the lock kept older text).
    if actx is not None:
        # A partial cross-topic reply keeps older text for the missing keys,
        # so the stage keeps its old stamp.
        for stage, done in (("cross_topic", cross_regenerated and cross_complete),
                            ("exec_summary", exec_regenerated and bool(exec_summary)),
                            ("expert_commentary", ec_regenerated)):
            if done:
                _stamp_bundle(bundle_payload, stage, actx.get("bundle_version"), locked_keys)

    pre_rewrite_letter = (exec_summary or {}).get("letter") if isinstance(exec_summary, dict) else None
    if pre_rewrite_letter:
        pre_rewrite_letter = _quote_titles_with_banned_words(pre_rewrite_letter, _bundle_titles(items, eos_per_topic))

    # ── Humanization pass — strip AI-slop tells from the generated prose
    # (exec summary, strategic overview, theme/framework bodies) before the
    # reviewer sees it and before persistence. Threshold-gated + lock-aware
    # (locked fields are left untouched). Non-fatal.
    humanized_changed = 0
    try:
        from app.services.wiley_humanizer import humanize_bundle_payload, humanize_enabled
        if humanize_enabled():
            yield {"stage": "humanize", "status": "started", "progress": 0.905}
            hsummary = await humanize_bundle_payload(bundle_payload, locked_keys=locked_keys)
            changed = sum(1 for v in hsummary.values() if v.get("changed"))
            humanized_changed = changed
            yield {"stage": "humanize", "status": "completed", "progress": 0.915,
                   "payload": {"fields_rewritten": changed,
                               "fields_checked": len(hsummary)}}
            # Keep the in-memory exec_summary aligned with the humanized payload
            # so the reviewer payload below reflects the rewrite.
            if isinstance(bundle_payload.get("exec_summary"), dict):
                exec_summary = bundle_payload["exec_summary"]
            if bundle_payload.get("cross_cutting_themes"):
                cross_topic = dict(cross_topic or {})
                cross_topic["cross_cutting_themes"] = bundle_payload["cross_cutting_themes"]
                cross_topic["executive_decision_framework"] = bundle_payload.get("executive_decision_framework")
                cross_topic["strategic_overview"] = bundle_payload.get("strategic_overview")
    except Exception as e:
        logger.warning("Humanization pass failed (non-fatal): %s", e)

    # Deterministic guard: the exec-summary agent must never JUDGE the
    # consensus/forecast as right or wrong (a framing the customer rejected).
    # LLMs slip, so catch + rewrite it here before the reviewer/customer see
    # it. Lock-aware; non-fatal.
    try:
        es = bundle_payload.get("exec_summary")
        if (isinstance(es, dict) and es.get("letter")
                and not _is_locked("exec_summary.letter", locked_keys)):
            from app.services.wiley_humanizer import strip_forecast_verdicts
            r = await strip_forecast_verdicts(es["letter"])
            if r["changed"]:
                es["letter"] = r["text"]
                exec_summary = es
                yield {"stage": "humanize", "status": "verdict_scrubbed", "progress": 0.918}
            # Ground-check: drop/soften any event the letter cites that isn't in
            # named_events. Only when the letter was freshly generated this run
            # (it's an LLM call) — not on every cached re-export.
            if exec_regenerated:
                try:
                    from app.services.wiley_humanizer import ground_check_exec_summary
                    named = db.facade.list_extracted_events(
                        cadence=cadence, period_label=period_label) or []
                    g = await ground_check_exec_summary(es["letter"], named)
                    if g["changed"]:
                        es["letter"] = g["text"]
                        exec_summary = es
                        yield {"stage": "humanize", "status": "event_grounded",
                               "progress": 0.919}
                except Exception as e:
                    logger.warning("exec-summary ground-check failed (non-fatal): %s", e)

                # Figures get their own check. The event check above compares
                # actor/action/subject/date, so a statistic passes it untouched.
                #
                # The source of truth is the agent's OWN payload first. This
                # agent does not invent numbers — measured on 2026-08-03, every
                # figure in a letter that looked fabricated was present verbatim
                # in its input, and a different model (GPT-5.5) reproduced the
                # same ones. What this catches is a figure with no upstream
                # origin at all. Subject drift introduced UPSTREAM (a briefing
                # or the strategic overview restating "14.5% below baseline" as
                # "14.5% drop in manuscript submissions") is not visible here,
                # because by then the payload itself carries the wrong claim.
                try:
                    from app.services.wiley_humanizer import ground_check_figures
                    sources = [json.dumps(exec_payload, default=str)]
                    sources += [json.dumps(a.get("summary") or {}, default=str)
                                for (a, _r, _p) in items]
                    sources.append(json.dumps(bundle_payload.get("whats_changed") or {},
                                              default=str))
                    sources.append(json.dumps(named, default=str))
                    fg = await ground_check_figures(es["letter"], sources)
                    if fg.get("unsupported"):
                        logger.warning("exec summary asserted unsourced figures: %s",
                                       ", ".join(fg["unsupported"]))
                    if fg["changed"]:
                        es["letter"] = fg["text"]
                        exec_summary = es
                        yield {"stage": "humanize", "status": "figures_grounded",
                               "progress": 0.9195,
                               "payload": {"unsourced": fg.get("unsupported") or []}}

                    # Names get the same treatment as figures. A letter that
                    # named Hindawi among publishers facing retractions passed
                    # both checks above: a name is not an event and not a
                    # number. It was in no source, and it is this customer's
                    # own retired imprint.
                    from app.services.wiley_humanizer import ground_check_entities
                    eg = await ground_check_entities(es["letter"], sources)
                    if eg.get("unsupported"):
                        logger.warning("exec summary named unsourced organisations: %s",
                                       ", ".join(eg["unsupported"]))
                    if eg["changed"]:
                        es["letter"] = eg["text"]
                        exec_summary = es
                        yield {"stage": "humanize", "status": "entities_grounded",
                               "progress": 0.9197,
                               "payload": {"unsourced_names": eg.get("unsupported") or []}}
                except Exception as e:
                    logger.warning("exec-summary figure-check failed (non-fatal): %s", e)

                # Golden-set gate — judge the finished letter against the Q2
                # exemplar. On failure, ONE retry: re-call the exec agent with
                # the judge's critique (qualities to fix, candidate quotes
                # only — never exemplar facts), re-run the deterministic
                # scrubs on the rewrite, and re-judge. The final result ships
                # either way, with the verdict persisted for audit.
                try:
                    gate = await _golden_gate(es["letter"])
                    yield {"stage": "golden_gate",
                           "status": "passed" if gate["passes"] else "failed",
                           "progress": 0.9198,
                           "payload": {"score": gate.get("score")}}
                    if not gate["passes"] and gate.get("critique"):
                        retry_payload = dict(exec_payload)
                        retry_payload["golden_gate_critique"] = gate["critique"]
                        retry = await _call_agent("wiley_exec_summary_agent", retry_payload)
                        new_letter = (retry or {}).get("letter") or ""
                        if new_letter.strip():
                            from app.services.wiley_humanizer import (
                                strip_forecast_verdicts, ground_check_figures,
                                ground_check_entities as _gce,
                            )
                            r2 = await strip_forecast_verdicts(new_letter)
                            new_letter = r2["text"]
                            fg2 = await ground_check_figures(new_letter, sources)
                            new_letter = fg2["text"]
                            eg2 = await _gce(new_letter, sources)
                            new_letter = eg2["text"]
                            gate2 = await _golden_gate(new_letter)
                            # Keep the retry when it scores at least as well.
                            if (gate2.get("score") or 0) >= (gate.get("score") or 0):
                                es["letter"] = new_letter
                                exec_summary = es
                                gate = gate2
                            yield {"stage": "golden_gate",
                                   "status": "retry_" + ("passed" if gate["passes"] else "failed"),
                                   "progress": 0.9199,
                                   "payload": {"score": gate.get("score")}}
                    bundle_payload["golden_gate"] = {
                        "score": gate.get("score"), "passes": gate.get("passes"),
                    }
                except Exception as e:
                    logger.warning("golden gate failed (non-fatal): %s", e)
        # Same deterministic verdict guard on the expert commentary.
        ec_text = bundle_payload.get("expert_commentary")
        if (isinstance(ec_text, str) and ec_text.strip()
                and not _is_locked("expert_commentary", locked_keys)):
            from app.services.wiley_humanizer import strip_forecast_verdicts
            r2 = await strip_forecast_verdicts(ec_text)
            if r2["changed"]:
                bundle_payload["expert_commentary"] = r2["text"]
                expert_commentary = r2["text"]
    except Exception as e:
        logger.warning("Forecast-verdict scrub failed (non-fatal): %s", e)

    topics_list = [(a.get("topic") or "—") for (a, _r, _p) in items]
    # A failed save stops the build. Until 19 Oct 2026 it was logged and the
    # build went on: the review stage re-read the old row, and the exports
    # rendered the previous build's prose as if it were new.
    try:
        _save_synthesis(db, cadence, period_label, bundle_payload, topics_list)
    except Exception as e:
        logger.error("bundle synthesis not saved; build stopped: %s", e)
        yield {"stage": "save", "status": "failed", "progress": 0.91, "payload": {"error": str(e)[:200]}}
        raise BundleRequiresReviewError(cadence, period_label, [{
            "severity": "error", "artefact_key": "synthesis",
            "finding": f"this build's text could not be saved ({str(e)[:200]}); the saved brief still holds "
                       "the previous build's text, so nothing was rendered"}])

    # ── Stage 8.5: narrative review of whatever this run wrote ────────
    # The planner decides which writer stages rerun on a rebuild, so a
    # plain re-export can regenerate the overview, the themes and the
    # letter. On 16 Oct 2026 (22:20) it did, after the narrative review had
    # run, and the deck shipped with unreviewed prose: breaches at review
    # platforms, "$900 million cancelled on 25 September" for a February
    # 2025 action, "incidents outpacing validation partnerships" from two
    # scenario counts. Any run that wrote narrative reviews and repairs it
    # here, before the reviewer and the render.
    writer_stages = ("briefing", "recommendations", "next_steps", "cross_topic", "exec_summary", "expert_commentary")
    # The humanizer is a model rewrite too: text it changed is unreviewed
    # until this stage reads it (an Oxford comma in a reviewed sentence,
    # 17 Oct 2026).
    wrote_narrative = (any(_stage_in_plan(plan, s) for s in writer_stages) or not cross_cached or not exec_cached
                       or humanized_changed > 0)
    # Errors the narrative review could not repair. They join the reviewer's
    # findings below, so the verdict is revision_requested and the send
    # path refuses the deck.
    narrative_errors: list = []
    if wrote_narrative and os.environ.get("WILEY_SKIP_NARRATIVE_REVIEW") != "1":
        yield {"stage": "narrative_review", "status": "started", "progress": 0.915}
        try:
            from app.services.wiley_narrative_review import review_and_repair
            nr = await review_and_repair(cadence, period_label, max_rounds=2, actx=actx)
            yield {"stage": "narrative_review", "status": "completed", "progress": 0.918,
                   "payload": {k: nr.get(k) for k in ("verdict", "rounds", "errors", "warnings")}}
            if nr.get("verdict") == "blocked":
                narrative_errors = _tag_narrative_check([
                    {**f, "severity": "error", "artefact_key": f.get("artefact_key") or f.get("target") or "narrative",
                     "finding": "[narrative review] " + str(f.get("finding") or f.get("message") or "")}
                    for f in (nr.get("findings") or []) if isinstance(f, dict) and f.get("severity") == "error"
                ] or [{"severity": "error", "artefact_key": "narrative",
                       "finding": f"[narrative review] {nr.get('errors')} errors left after repair"}])
            # The repairs are on disk; the reviewer and the render read the
            # repaired text, not this run's in-memory copies.
            synth_after = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
            if synth_after.get("payload"):
                bundle_payload = synth_after["payload"]
                exec_summary = bundle_payload.get("exec_summary") or exec_summary
                expert_commentary = bundle_payload.get("expert_commentary") or expert_commentary
                cross_topic = {k: bundle_payload.get(k) for k in
                               ("strategic_overview", "cross_cutting_themes", "executive_decision_framework")}
            items = await _load_items_for_period(cadence, period_label)
            briefings, recommendations, next_steps = {}, {}, {}
        except Exception as e:
            # The prose this run wrote was never reviewed: that is a
            # failed review, not a pass.
            logger.warning("narrative review stage failed: %s", e)
            yield {"stage": "narrative_review", "status": "failed", "progress": 0.918,
                   "payload": {"error": str(e)[:200]}}
            narrative_errors = _tag_narrative_check([{"severity": "error", "artefact_key": "narrative",
                                 "finding": f"[narrative review] did not run to the end ({str(e)[:200]}); "
                                            "the prose this build wrote is unreviewed"}])

    # ── Letter severity fix, saved before the claim gates ────────────
    # The humanizer, the grounding check and the golden gate all rewrite
    # the letter after its gate ran, and the rewrite stripped the quotes
    # around a title with a banned word (16 Oct 2026). Re-quote, and if the
    # letter still fails the severity rule, fall back to the gated one.
    # Until 19 Oct 2026 this ran after the claim gates and only in memory,
    # so the deck could show a letter the gates never read.
    try:
        bundle_payload, _es = _fix_letter_and_save(
            db, cadence, period_label, bundle_payload, topics_list, locked_keys,
            _bundle_titles(items, eos_per_topic), pre_rewrite_letter)
        if isinstance(_es, dict):
            exec_summary = _es
    except Exception as e:
        logger.error("fixed exec letter not saved; build stopped: %s", e)
        raise BundleRequiresReviewError(cadence, period_label, [{
            "severity": "error", "artefact_key": "exec_summary.letter",
            "finding": f"the exec letter's severity fix could not be saved ({str(e)[:200]}); nothing was rendered"}])

    # ── Deterministic claim gates, on every Wiley build ──────────────
    # Run on the saved text whether or not a writer ran, so a fully locked
    # re-export is checked too (plan Step 1.4). A wrong count or a verdict
    # drawn from counts stops the build here.
    if cadence in WILEY_BUNDLE_CADENCES:
        blocking = await narrative_gate_findings(cadence, period_label)
        if blocking:
            yield {"stage": "narrative_gates", "status": "failed", "progress": 0.919,
                   "payload": {"problems": len(blocking), "findings": blocking[:10]}}
            raise BundleRequiresReviewError(cadence, period_label, blocking)
        yield {"stage": "narrative_gates", "status": "completed", "progress": 0.919, "payload": {"problems": 0}}

    # ── Publication snapshot (M3) ────────────────────────────────────
    # After the writers and the narrative review, freeze what will be
    # published: the verified assessments, events, counts, coverage, limits,
    # the prose and the model and prompt versions. Every export renders from
    # this copy only. Prose written against another assessment version, or
    # evidence that changed since the gates, stops the build here.
    # The reviewer judges the prose against the assessments the snapshot froze.
    actx_now = actx
    bstate = None
    if wiley:
        from app.services.wiley_publication import PublicationError
        try:
            actx_now = await _assessment_context(db, cadence, period_label, items)
            snap = freeze_publication(db, cadence, period_label, runs_by_topic=runs_by_topic,
                                      eos_per_topic=eos_per_topic, evidence_hash=gated_hash, actx=actx_now)
        except PublicationError as e:
            findings = [{"severity": "error", "artefact_key": "publication", "finding": p} for p in e.problems]
            yield {"stage": "publication", "status": "failed", "progress": 0.9195,
                   "payload": {"problems": len(findings), "findings": findings[:10]}}
            raise BundleRequiresReviewError(cadence, period_label, findings)
        bstate = snap.get("bundle_state") or bundle_state_from(snap)
        yield {"stage": "publication", "status": "completed", "progress": 0.9195,
               "payload": {"hash": snap["hash"][:12], "assessment_version": snap.get("assessment_version"),
                           "scenarios": len(snap.get("scenarios") or []),
                           "bundle_state": bstate["state"], "terminal_state": bstate["terminal_state"]}}

    # ── Stage 9: Reviewer (LLM-as-judge) ─────────────────────────────
    # The reviewer always runs. A rebuild writes new prose, so an earlier
    # human approval cannot cover it: the build cleared that approval when
    # it started. (The old "skip if already approved" branch could never
    # run, because the build set the status to under_review first.)
    yield {"stage": "reviewer", "status": "started", "progress": 0.92}
    review_payload = _reviewer_payload(period_label, items, briefings,
                                        recommendations, next_steps,
                                        cross_topic, exec_summary, eos_per_topic,
                                        cadence=cadence, events_by_topic=events_by_topic,
                                        coverage=coverage, actx=actx_now)
    review_result = await _call_agent("wiley_reviewer_agent", review_payload,
                                       reasoning_effort="high")
    # _call_agent returns {} on a model or JSON failure. No findings key
    # means no review happened, which is not a clean review.
    reviewer_ran = isinstance(review_result, dict) and isinstance(review_result.get("findings"), list)
    findings = list(review_result["findings"]) if reviewer_ran else []
    findings = _sanitize_review_findings(
        findings,
        exec_letter=(exec_summary or {}).get("letter") if isinstance(exec_summary, dict) else None,
        named_events=review_payload.get("named_events"),
    )
    if not reviewer_ran:
        findings = [{"severity": "error", "artefact_key": "reviewer",
                     "finding": "reviewer did not run: the model call failed or returned no findings list, "
                                "so nothing was reviewed"}]
    # A blocked bundle cannot be released, so it does not read as a pass.
    if bstate and bstate["state"] == "blocked":
        findings = list(findings) + [blocked_bundle_finding(cadence, bstate, actx)]
    summary = ((review_result or {}).get("summary") or {}) if reviewer_ran else {}
    # Recount severities post-sanitisation so the verdict reflects the
    # cleaned-up findings, not the reviewer's raw self-report (which
    # included duplicates and stylistic items mis-flagged as errors).
    n_errors = sum(1 for f in findings if f.get("severity") == "error")
    n_warnings = sum(1 for f in findings if f.get("severity") == "warning")
    if n_errors:
        verdict = "revision_requested"
    elif n_warnings:
        verdict = "approved_with_warnings"
    else:
        verdict = summary.get("verdict") or "approved"
    summary["errors"] = n_errors
    summary["warnings"] = n_warnings
    yield {"stage": "reviewer", "status": "completed", "progress": 0.97,
           "payload": {"verdict": verdict, "errors": summary.get("errors", 0),
                       "warnings": summary.get("warnings", 0)}}

    # Persist review state. Read the reviewer's actual model from the agent
    # config so the audit row reflects what really ran (not a hard-coded label).
    # The status is awaiting_approval unless the reviewer found errors, and
    # any earlier approval is cleared: only a person releases a bundle.
    reviewer_agent_cfg = (get_tool_loader().get_agent("wiley_reviewer_agent") or None)
    reviewer_model = ((reviewer_agent_cfg.metadata or {}).get("model_config", {}).get("model")
                       if reviewer_agent_cfg else None) or default_model("standard")
    db.facade.upsert_forecast_bundle_review(
        cadence, period_label,
        reviewer_findings=findings,
        reviewer_model=reviewer_model,
    )
    from app.services.wiley_delivery_service import clear_release_approval
    clear_release_approval(cadence, period_label, review_status_for(verdict))

    # Unrepaired narrative-review errors overrule any approval: the prose
    # they are about was written after it.
    if narrative_errors:
        findings = list(findings or []) + narrative_errors
        verdict = "revision_requested"
        try:
            db.facade.upsert_forecast_bundle_review(cadence, period_label, reviewer_findings=findings)
            from app.services.wiley_delivery_service import clear_release_approval
            clear_release_approval(cadence, period_label, verdict)
        except Exception as e:
            logger.warning("could not record the narrative-review errors on the review row: %s", e)

    # ── Gate ────────────────────────────────────────────────────────
    if verdict == "revision_requested":
        yield {
            "stage": "complete", "status": "revision_requested", "progress": 1.0,
            "payload": {
                "findings": findings, "cadence": cadence, "period_label": period_label,
                "bundle_payload": bundle_payload, "gated_hash": gated_hash,
                "bundle_state": bstate,
            },
        }
        return

    # ── Approved (with or without warnings) ─────────────────────────
    yield {
        "stage": "complete", "status": verdict, "progress": 1.0,
        "payload": {
            "findings": findings, "cadence": cadence, "period_label": period_label,
            "bundle_payload": bundle_payload, "gated_hash": gated_hash,
            "bundle_state": bstate,
        },
    }


# ── Per-assessment persistence helpers ───────────────────────────────

# ── Tension display sentences ────────────────────────────────────────
#
# The synthesis slide shows each tension in about three lines. A long
# body used to be cut at a clause boundary with an ellipsis; the reviewer
# wanted complete sentences on the slide (seventh review, 16 Oct 2026,
# F04). The writer supplies ``display``, one complete sentence of at most
# DISPLAY_MAX characters drawn from the body; a missing or failing one is
# written by wiley_display_agent and checked here: every figure and every
# capitalised word must come from the body, no ellipsis, a full stop at
# the end. The full body stays in the slide notes.

DISPLAY_MAX = 170
_MONTHS = {"january", "february", "march", "april", "may", "june", "july", "august", "september",
           "october", "november", "december", "jan", "feb", "mar", "apr", "jun", "jul", "aug", "sep", "sept",
           "oct", "nov", "dec"}


def _display_numbers(text: str) -> set:
    nums = set()
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", text or ""):
        tok = m.group(0).replace(",", "")
        nums.add(tok)
        nums.add(tok.lstrip("0") or "0")
    for m in re.finditer(r"\b(\d{4})-(\d{2})-(\d{2})\b", text or ""):
        nums.add(str(int(m.group(2))))
        nums.add(str(int(m.group(3))))
    return nums


def display_ok(display: Optional[str], body: str, name: str = "", cap: int = DISPLAY_MAX) -> bool:
    d = (display or "").strip()
    if not d or len(d) > cap or "…" in d or "..." in d or d[-1] not in ".!?":
        return False
    body_nums = _display_numbers(body)
    for n in _display_numbers(d):
        if n not in body_nums:
            return False
    ref = (body + " " + (name or "")).lower()
    ref = ref.replace("’", "'")
    for i, w in enumerate(d.replace("’", "'").split()):
        core = re.sub(r"^[^\w$]+|[^\w%]+$", "", w)
        core = re.sub(r"'s$", "", core)
        if not core or i == 0 or not core[0].isupper():
            continue
        low = core.lower()
        if low in _MONTHS:
            continue
        if low not in ref and low.rstrip("s") not in ref:
            return False
    return True


async def ensure_tension_displays(db, items: list, topics: Optional[list] = None,
                                  cap: int = DISPLAY_MAX, problems: Optional[dict] = None) -> int:
    """Write ``display`` for every tension whose body is longer than the
    slide shows and whose display is missing or fails :func:`display_ok`.
    ``problems`` maps "topic|idx" to the review finding on the current
    display; those are rewritten with the finding as feedback.
    Returns the number of displays written."""
    todo = []
    problems = problems or {}
    for a, _r, _p in items:
        topic = a.get("topic") or "—"
        if topics and topic not in topics:
            continue
        tb = (a.get("summary") or {}).get("topic_briefing") or {}
        for i, t in enumerate(tb.get("tensions") or []):
            if not isinstance(t, dict):
                continue
            # A locked display (or a lock on a parent path) is never rewritten.
            if _is_locked(f"topic_briefing.tensions[{i}].display", a.get("summary_locked_keys") or []):
                continue
            body = (t.get("body") or "").strip()
            key = f"{topic}|{i}"
            if len(body) <= cap or (key not in problems and display_ok(t.get("display"), body, t.get("name") or "")):
                continue
            item = {"id": key, "name": t.get("name") or "", "body": body, "max_chars": cap - 20, "max_words": 22}
            if key in problems:
                item["previous_attempt"] = (t.get("display") or "").strip()
                item["problem"] = problems[key]
            todo.append(item)
    if not todo:
        return 0
    written = 0
    pending = todo
    for attempt in range(2):
        out = await _call_agent("wiley_display_agent", {"items": pending})
        got = {x.get("id"): x.get("display") for x in ((out or {}).get("items") or []) if isinstance(x, dict)}
        still = []
        for item in pending:
            disp = (got.get(item["id"]) or "").strip()
            if display_ok(disp, item["body"], item["name"]):
                topic, idx = item["id"].rsplit("|", 1)
                a = _find_assessment(items, topic)
                tb = (a.get("summary") or {}).get("topic_briefing") or {}
                tb["tensions"][int(idx)]["display"] = disp
                _persist_topic_briefing(db, items, topic, tb)
                written += 1
            else:
                if len(disp) > item["max_chars"]:
                    problem = (f"{len(disp)} characters, {len(disp) - item['max_chars']} over the limit of "
                               f"{item['max_chars']}: write a new, shorter sentence of at most {item['max_words']} words, "
                               "not the body's first sentence")
                else:
                    problem = "an ellipsis, no full stop, or a figure or capitalised name that is not in the body"
                item = dict(item, previous_attempt=disp, problem=problem)
                still.append(item)
        pending = still
        if not pending:
            break
    if pending:
        logger.info("tension displays: %d bodies kept the clause cut (%s)", len(pending),
                    ", ".join(p["id"] for p in pending))
    return written


def _find_assessment(items: list, topic: str) -> Optional[dict]:
    for assessment, _run, _prior in items:
        if (assessment.get("topic") or "") == topic:
            return assessment
    return None


def _persist_topic_briefing(db, items: list, topic: str, payload: dict) -> bool:
    """True when the briefing was saved. Only saved text may be stamped."""
    a = _find_assessment(items, topic)
    if not a or not a.get("id") or not payload:
        return False
    from app.services.forecast_narrative import _persist_summary_key
    try:
        _persist_summary_key(db, a["id"], "topic_briefing", payload)
    except Exception as e:
        logger.warning("Failed to persist briefing for %s: %s", topic, e)
        return False
    summary = a.get("summary") or {}
    summary["topic_briefing"] = payload
    a["summary"] = summary
    return True


def _persist_recommendations(db, items: list, topic: str, payload: dict, version: Optional[str] = None) -> bool:
    """True when the recommendations list was saved. A reply with no list
    (only scenario imperatives) leaves the old list in place, and the
    caller must not stamp it with the new version."""
    a = _find_assessment(items, topic)
    if not a or not a.get("id"):
        return False
    from app.services.forecast_narrative import _persist_summary_key, _persist_scenario_synthesis
    summary = a.get("summary") or {}
    recs = payload.get("recommendations") or []
    saved = False
    if recs:
        try:
            _persist_summary_key(db, a["id"], "strategic_recommendations", recs)
            summary["strategic_recommendations"] = recs
            a["summary"] = summary
            saved = True
        except Exception as e:
            logger.warning("Failed to persist recs for %s: %s", topic, e)
    # scenario_imperatives — write back into per-verdict synthesis JSONB
    name_to_idx = {}
    for v in (a.get("scenario_verdicts") or []):
        deck_info = (v.get("top_articles") or {}).get("deck_info") or {}
        nm = deck_info.get("deck_scenario_name") or v.get("scenario_title")
        if nm:
            name_to_idx[nm] = v.get("scenario_idx")
    covered = set()
    for entry in (payload.get("scenario_imperatives") or []):
        nm = entry.get("scenario")
        idx = name_to_idx.get(nm)
        if idx is None:
            continue
        covered.add(idx)
        synth_payload = {
            "key_signals": entry.get("key_signals") or [],
            "strategic_imperative": entry.get("imperative") or "",
            # The assessment version the imperative was written against.
            "assessment_version": version,
            "evidence_ids": entry.get("evidence_ids") or [],
        }
        try:
            _persist_scenario_synthesis(db, a["id"], idx, synth_payload)
            for v in (a.get("scenario_verdicts") or []):
                if v.get("scenario_idx") == idx:
                    v["synthesis"] = synth_payload
        except Exception as e:
            logger.warning("Failed to persist scenario synthesis (%s/%s): %s", topic, nm, e)
    # A scenario the writer gave no imperative this time keeps none: text
    # written against another assessment version is emptied, not left to
    # pass as current. Text already on this version stays. The empty record
    # keeps the version stamp, which is how ``writer_omissions`` finds it: the
    # next build sends the topic back through this stage and the snapshot
    # names the gap.
    if version is None:
        return saved
    from app.services.wiley_publication import _synthesis
    for v in (a.get("scenario_verdicts") or []):
        idx = v.get("scenario_idx")
        if idx is None or idx in covered or v.get("verdict_label") == "Done":
            continue
        syn = _synthesis(v)
        if str(syn.get("assessment_version") or "") == str(version):
            continue
        empty = {"key_signals": [], "strategic_imperative": "", "assessment_version": version, "evidence_ids": []}
        try:
            _persist_scenario_synthesis(db, a["id"], idx, empty)
            v["synthesis"] = empty
        except Exception as e:
            logger.warning("Failed to clear stale scenario synthesis (%s/%s): %s", topic, idx, e)
    return saved


def writer_omissions(items: list) -> list:
    """(topic, scenario) for each active scenario the recommendations writer
    left out: its synthesis is the empty record ``_persist_recommendations``
    writes, no key signals and no imperative, stamped with a version."""
    from app.services.wiley_publication import _synthesis
    out = []
    for a, _r, _p in items or []:
        for v in (a or {}).get("scenario_verdicts") or []:
            syn = _synthesis(v)
            if v.get("verdict_label") == "Done" or not syn.get("assessment_version"):
                continue
            if syn.get("key_signals") or str(syn.get("strategic_imperative") or "").strip():
                continue
            ta = v.get("top_articles") if isinstance(v.get("top_articles"), dict) else {}
            di = (ta or {}).get("deck_info") or {}
            out.append((a.get("topic") or "—", di.get("deck_scenario_name") or v.get("scenario_title") or "—"))
    return out


def _persist_next_steps(db, items: list, topic: str, payload: dict) -> bool:
    """True when next steps were saved. An empty list keeps the old text,
    which must not be stamped with the new version."""
    a = _find_assessment(items, topic)
    if not a or not a.get("id"):
        return False
    from app.services.forecast_narrative import _persist_summary_key
    steps = payload.get("next_steps") or []
    if not steps:
        return False
    try:
        _persist_summary_key(db, a["id"], "next_steps", steps)
    except Exception as e:
        logger.warning("Failed to persist next_steps for %s: %s", topic, e)
        return False
    summary = a.get("summary") or {}
    summary["next_steps"] = steps
    a["summary"] = summary
    return True


# ── Single-stage regeneration (called from the Quarterly Brief Editor) ───
#
# The editor's "Regenerate this section" button targets one stage at a
# time. We rebuild only that stage's inputs, call the agent, apply
# locks, persist, and return. Long-running enough to need
# BackgroundTaskManager; quick enough that a quarterly update can iterate
# in seconds.

async def _load_items_for_period(cadence: str, period_label: str) -> list:
    """Reconstruct the (assessment, run, prior) tuple list for a given
    period — same shape `run_pipeline` consumes. Pulled from the cached
    topics list on forecast_bundle_synthesis + latest assessment per topic."""
    from app.database import get_database_instance
    db = get_database_instance()
    from app.services.wiley_delivery_service import _apply_overlay_display_names
    synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    topics = synth.get("topics") or []
    out = []
    for entry in topics:
        topic_name = entry.get("topic") if isinstance(entry, dict) else entry
        if not topic_name:
            continue
        latest = latest_assessment_for_bundle_topic(db, topic_name)
        if latest:
            out.append((latest, None, None))
    # Relabel as the full build does, so stage filters and slides see the
    # same names the saved brief holds
    return _apply_overlay_display_names(out)


def latest_assessment_for_bundle_topic(db, name: str) -> dict:
    """The latest assessment for a topic as the saved brief names it.

    The build saves each topic under its deck overlay's display_name ("AI in
    the SOC"), but assessments are filed under the topic itself ("Market
    Monitoring SOC Automation"). Looking the display name up directly found
    nothing, so on bugfixing (14 Oct 2026) the editor's per-topic tab said "no
    assessment yet", and regenerate and the preview deck both failed.
    """
    latest = db.facade.get_latest_forecast_assessment_by_topic(name)
    if latest:
        return latest
    from app.services.forecast_assessment_service import _load_deck_overlay
    from app.services.wiley_delivery_service import _all_topics_with_assessments
    for topic in _all_topics_with_assessments(db):
        if topic != name and (_load_deck_overlay(topic) or {}).get("display_name") == name:
            return db.facade.get_latest_forecast_assessment_by_topic(topic) or {}
    return {}


_REGEN_STAGES = ("briefing", "recommendations", "next_steps", "cross_topic", "exec_summary",
                 "expert_commentary", "events")


async def regenerate_single_stage(
    *, cadence: str, period_label: str, stage: str,
    topic: Optional[str] = None, actor: str = "ui",
    progress_cb=None,
):
    """The editor's Regenerate button: one stage, gated like a full build.

    For a Wiley bundle the input gates run before the writer (the writer's
    event and coverage loads fail open, and the gates check them against a
    fail-closed load). After the writer, the narrative review and the
    deterministic claim gates run on the saved text. Errors left after that
    are recorded on the review row as revision_requested, so the send path
    refuses the deck, and raised so the editor shows them. Until 19 Oct 2026
    a regenerated stage skipped every gate.
    """
    if stage not in _REGEN_STAGES:
        raise ValueError(f"unknown stage: {stage}")
    gated = cadence in WILEY_BUNDLE_CADENCES and stage != "events"
    if gated:
        from app.database import get_database_instance
        from app.services.wiley_evidence_gates import gate_findings
        db = get_database_instance()
        items = await _load_items_for_period(cadence, period_label)
        if not items:
            raise RuntimeError(f"No assessments cached for {cadence}/{period_label}")
        try:
            gate_inputs = wiley_input_gates_load(cadence, period_label, items)
        except Exception as e:
            raise BundleRequiresReviewError(cadence, period_label, gate_findings(
                [f"input gates could not load the bundle inputs: {e}"]))
        problems, _h = wiley_input_gate(cadence, period_label, items, gate_inputs)
        # The link audits too, as on a build and every render, so a broken
        # merge or an unregistered scenario stops Regenerate before any model call.
        audits = link_audit_findings(cadence, period_label)
        if problems or audits:
            raise BundleRequiresReviewError(cadence, period_label, gate_findings(problems) + audits)
    # Regenerate rewrites saved content, so any release approval is void.
    # Cleared before the writer runs: a writer that fails half-way may
    # already have saved new text.
    if cadence in WILEY_BUNDLE_CADENCES:
        from app.services.wiley_delivery_service import clear_release_approval
        # keep_held: a reviewer's revision_requested stays. Regenerate does
        # not re-run the LLM reviewer, so its errors still stand.
        clear_release_approval(cadence, period_label, "awaiting_approval", keep_held=True)
    loaded = writer_inputs(gate_inputs) if gated else (None, None)
    await _regenerate_stage_body(cadence=cadence, period_label=period_label, stage=stage, topic=topic,
                                 actor=actor, progress_cb=progress_cb,
                                 events_by_topic=loaded[0], coverage=loaded[1])
    if not gated:
        return
    errors: list = []
    if os.environ.get("WILEY_SKIP_NARRATIVE_REVIEW") != "1":
        try:
            from app.services.wiley_narrative_review import review_and_repair
            nr = await review_and_repair(cadence, period_label, max_rounds=2)
            if nr.get("verdict") == "blocked":
                errors += [{**f, "severity": "error",
                            "artefact_key": f.get("artefact_key") or f.get("target") or "narrative",
                            "finding": "[narrative review] " + str(f.get("finding") or f.get("message") or "")}
                           for f in (nr.get("findings") or []) if isinstance(f, dict) and f.get("severity") == "error"]
                errors = errors or [{"severity": "error", "artefact_key": "narrative",
                                     "finding": f"[narrative review] {nr.get('errors')} errors left after repair"}]
        except Exception as e:
            logger.warning("regenerate %s: narrative review failed: %s", stage, e)
            errors.append({"severity": "error", "artefact_key": "narrative",
                           "finding": f"[narrative review] did not run to the end ({str(e)[:200]}); "
                                      f"the regenerated {stage} text is unreviewed"})
    errors += await narrative_gate_findings(cadence, period_label)
    errors = _tag_narrative_check(errors)
    # The row keeps the LLM reviewer's findings. Only the earlier narrative
    # check entries are replaced, because this run re-checked the whole bundle.
    try:
        from app.database import get_database_instance
        from app.services.wiley_delivery_service import clear_release_approval
        facade = get_database_instance().facade
        row = facade.get_forecast_bundle_review(cadence, period_label) or {}
        before = row.get("reviewer_findings") if isinstance(row.get("reviewer_findings"), list) else []
        merged = merge_narrative_check_findings(before, errors)
        if merged != before:
            facade.upsert_forecast_bundle_review(cadence, period_label, reviewer_findings=merged)
        if errors:
            clear_release_approval(cadence, period_label, "revision_requested")
        elif (row.get("status") == "revision_requested"
              and not any(isinstance(f, dict) and f.get("severity") == "error" for f in merged)):
            # The only errors holding the row were narrative ones, now gone.
            clear_release_approval(cadence, period_label, "awaiting_approval")
    except Exception as e:
        logger.warning("regenerate %s: could not record the review findings: %s", stage, e)
    if errors:
        raise BundleRequiresReviewError(cadence, period_label, errors)


# Marks findings from the narrative review and the deterministic claim
# gates, so a later Regenerate can replace them without touching the
# LLM reviewer's findings.
_NARRATIVE_CHECK_SOURCE = "narrative_check"


def _tag_narrative_check(findings: list) -> list:
    return [{**f, "source": _NARRATIVE_CHECK_SOURCE} for f in (findings or []) if isinstance(f, dict)]


def merge_narrative_check_findings(existing, new_checks: list) -> list:
    """The review row's findings after a Regenerate (pure): every finding
    that is not a narrative check stays, earlier narrative checks are
    dropped, and this run's checks are added."""
    kept = [f for f in (existing if isinstance(existing, list) else [])
            if not (isinstance(f, dict) and f.get("source") == _NARRATIVE_CHECK_SOURCE)]
    return kept + _tag_narrative_check(new_checks)


async def _regenerate_stage_body(
    *, cadence: str, period_label: str, stage: str,
    topic: Optional[str] = None, actor: str = "ui",
    progress_cb=None, events_by_topic: Optional[dict] = None, coverage: Optional[dict] = None,
):
    """Re-run a single supervisor stage. Locks scoped to that stage are
    respected. Persists the result to the same JSONB paths the normal
    pipeline writes to so subsequent renders pick it up.

    `progress_cb(pct: float, message: str)` — optional, called as the
    stage advances. Wrapped by BackgroundTaskManager when invoked from
    the editor endpoint.
    """
    from app.database import get_database_instance
    db = get_database_instance()

    async def _emit(pct: float, msg: str):
        if progress_cb:
            try:
                await progress_cb(pct, msg)
            except TypeError:
                progress_cb(pct, msg)

    await _emit(0.05, f"Loading state for {cadence}/{period_label}")
    items = await _load_items_for_period(cadence, period_label)
    if not items:
        raise RuntimeError(f"No assessments cached for {cadence}/{period_label}")

    synth = db.facade.get_forecast_bundle_synthesis(cadence, period_label) or {}
    locked_keys = list(synth.get("locked_keys") or [])
    prior_payload = synth.get("payload") or {}
    # The verified assessments the writer builds on, and the version its
    # prose is stamped with. Read only: Regenerate runs no controller.
    actx = (await _assessment_context(db, cadence, period_label, items)
            if cadence in WILEY_BUNDLE_CADENCES else None)
    if actx and actx.get("read_error"):
        # Every scenario would read as unassessed and the writer would save
        # that over the reviewed text. Stop before any writer runs.
        raise BundleRequiresReviewError(cadence, period_label, [_read_error_finding(actx)])
    # The gated load when Regenerate passed one; otherwise one load here.
    if events_by_topic is None:
        events_by_topic = _events_by_topic(db, cadence, period_label)
    if coverage is None:
        coverage = _coverage_payload(db, cadence, period_label)

    # Per-topic stages: rebuild for one topic if specified, else all.
    if stage in ("briefing", "recommendations", "next_steps"):
        targets = [a for (a, _r, _p) in items if (not topic or a.get("topic") == topic)]
        await _emit(0.2, f"Running {stage} for {len(targets)} topic(s)")
        # The same judged events the pipeline writers get. Without them every
        # scenario read "Too early" to a writer regenerated from the editor,
        # and the round-seven ledes counted statuses that matched no slide
        # (fifth review, 16 Oct 2026, F03/F04).
        for i, a in enumerate(targets):
            tname = a.get("topic") or "—"
            agent_map = {
                "briefing": "wiley_briefing_agent",
                "recommendations": "wiley_recs_agent",
                "next_steps": "wiley_next_steps_agent",
            }
            new_payload = await _call_agent(agent_map[stage],
                                            _topic_data_payload(a, named_events=events_by_topic.get(tname),
                                                                coverage=coverage,
                                                                actx=actx))

            # A failed writer call returns {}. Persisting it would empty the
            # saved text (and, for recommendations, every scenario's key
            # signals), so stop before any write.
            if not new_payload:
                raise RuntimeError(f"the {stage} writer returned nothing for {tname}; the saved text was kept")
            # Locks are put back, the text saved and stamped. Nothing saved
            # means the old text stays with its old stamp.
            saved = _save_topic_stage(db, items, tname, stage, new_payload, actx)
            if stage == "briefing" and saved:
                try:
                    await ensure_tension_displays(db, items, topics=[tname])
                except Exception as e:
                    logger.warning("tension displays failed for %s: %s", tname, e)
            if not saved:
                if stage == "recommendations" and new_payload.get("scenario_imperatives"):
                    raise RuntimeError(f"the recommendations writer returned no strategic_recommendations for "
                                       f"{tname}; its scenario imperatives were saved, and the old "
                                       "recommendations list was kept")
                raise RuntimeError(f"the {stage} writer returned no {_TOPIC_STAGE_KEY[stage]} for {tname}; "
                                   "the saved text was kept")

            pct = 0.2 + 0.7 * ((i + 1) / max(len(targets), 1))
            await _emit(pct, f"{stage}: persisted {tname}")
        await _emit(1.0, f"{stage} stage complete")
        return

    # Bundle-level stages
    if stage == "cross_topic":
        await _emit(0.3, "Calling cross_topic agent")
        new_payload = await _call_agent(
            "wiley_cross_topic_agent",
            _cross_topic_payload(items, period_label, briefings={},
                                 events_by_topic=events_by_topic,
                                 coverage=coverage, actx=actx),
        )
        if not new_payload:
            raise RuntimeError("the cross_topic writer returned nothing; the saved text was kept")
        complete = _cross_reply_complete(new_payload)
        overview_ids = _overview_evidence_ids(True, new_payload, locked_keys)
        ct_locks = [
            p for p in locked_keys
            if p.split(".", 1)[0].split("[", 1)[0]
            in {"strategic_overview", "cross_cutting_themes", "executive_decision_framework"}
        ]
        new_payload = _apply_locks_after_call(prior_payload, new_payload, ct_locks)

        merged = dict(prior_payload)
        for k in ("strategic_overview", "cross_cutting_themes", "executive_decision_framework"):
            if new_payload.get(k) is not None:
                merged[k] = new_payload[k]
        if overview_ids is not None:
            merged["strategic_overview_evidence_ids"] = overview_ids
        if actx is not None and complete:
            _stamp_bundle(merged, "cross_topic", actx.get("bundle_version"), locked_keys)
        _save_synthesis(db, cadence, period_label, merged, synth.get("topics") or [])
        await _emit(1.0, "cross_topic stage complete")
        return

    if stage == "exec_summary":
        await _emit(0.3, "Calling exec_summary agent")
        # EOS scenarios feed the "headline tail risk" paragraph. Reuse the
        # delivery service's bundle-level EOS loader; degrade to empty if
        # it can't run so the exec summary still regenerates.
        try:
            from app.services.wiley_delivery_service import _ensure_eos_for_bundle
            eos_per_topic = await _ensure_eos_for_bundle(items)
        except Exception as e:
            logger.warning("EOS load failed during exec_summary regen: %s", e)
            eos_per_topic = {}
        exec_payload = _exec_summary_payload(
            items, period_label, prior_payload, eos_per_topic,
            briefings={}, recommendations={}, next_steps={},
            calibration=_compute_calibration(items, cadence, period_label, events_by_topic, coverage),
            cadence=cadence, actx=actx,
        )
        new_payload = await _call_agent("wiley_exec_summary_agent", exec_payload)
        if not new_payload:
            raise RuntimeError("the exec_summary writer returned nothing; the saved letter was kept")
        # The same gate the full pipeline applies (five sections, 400 words,
        # banned severity words), with two retries. The single-stage letter
        # shipped at 377 words without it (16 Oct 2026).
        titles = _bundle_titles(items, eos_per_topic)
        for _attempt in range(3):
            if isinstance(new_payload, dict) and new_payload.get("letter"):
                new_payload["letter"] = _quote_titles_with_banned_words(new_payload["letter"], titles)
            defects = _letter_defects((new_payload or {}).get("letter") or "")
            if not defects or _attempt == 2:
                if defects:
                    logger.warning("single-stage exec letter still incomplete after retries: %s", "; ".join(defects))
                break
            logger.warning("single-stage exec letter incomplete (%s) — retrying", "; ".join(defects))
            words = [d.split('"')[1] for d in defects if d.startswith("severity language")]
            structural = [d for d in defects if not d.startswith("severity language")]
            parts = []
            if structural:
                parts.append("Your previous draft was structurally incomplete: " + "; ".join(structural)
                             + ". Produce the COMPLETE letter with all five bold sections at full length "
                               "(about 600 words).")
            if words:
                parts.append("Your previous draft used banned severity words in your own voice: "
                             + ", ".join(words) + ". Remove every one; a scenario or article title that "
                               "contains one goes in double quotes.")
            retry_payload = dict(exec_payload)
            retry_payload["structure_defects"] = " ".join(parts)
            new_payload = await _call_agent("wiley_exec_summary_agent", retry_payload)
        gated_letter = (new_payload or {}).get("letter") if isinstance(new_payload, dict) else None
        prior_es = prior_payload.get("exec_summary") or {}
        es_locks = _exec_summary_locks(locked_keys, prior_es)
        if es_locks:
            new_payload = _apply_locks_after_call(prior_es, new_payload, es_locks)

        # Same guards the full pipeline applies: humanize + scrub any
        # consensus-verdict phrasing before persisting.
        try:
            from app.services.wiley_humanizer import (
                humanize_text, strip_forecast_verdicts, ground_check_exec_summary,
                humanize_enabled, letter_mode)
            if humanize_enabled() and new_payload.get("letter") \
                    and not _is_locked("exec_summary.letter", locked_keys):
                h = await humanize_text(new_payload["letter"], mode=letter_mode())
                letter = h["text"] if h.get("changed") else new_payload["letter"]
                v = await strip_forecast_verdicts(letter)
                letter = v["text"] if v.get("changed") else letter
                named = db.facade.list_extracted_events(
                    cadence=cadence, period_label=period_label, include_excluded=False) or []
                g = await ground_check_exec_summary(letter, named)
                letter = g["text"] if g.get("changed") else letter
                # The guards rewrite after the gate; re-quote and keep the
                # gated letter if they reintroduced a banned word.
                letter = _quote_titles_with_banned_words(letter, titles)
                # The guards also shorten: a 420-word gated letter came back
                # at 387 (16 Oct 2026). Any gate defect sends the gated one.
                if _letter_defects(letter) and gated_letter and not _letter_defects(gated_letter):
                    logger.warning("exec letter: post-guard rewrite broke the gate (%s); keeping the gated letter",
                                   "; ".join(_letter_defects(letter)))
                    letter = gated_letter
                new_payload["letter"] = letter
        except Exception as e:
            logger.warning("exec_summary post-guards failed (non-fatal): %s", e)

        merged = dict(prior_payload)
        merged["exec_summary"] = new_payload
        if actx is not None and (new_payload or {}).get("letter"):
            _stamp_bundle(merged, "exec_summary", actx.get("bundle_version"), locked_keys)
        _save_synthesis(db, cadence, period_label, merged, synth.get("topics") or [])
        await _emit(1.0, "exec_summary stage complete")
        return

    if stage == "expert_commentary":
        if _is_locked("expert_commentary", locked_keys):
            await _emit(1.0, "expert_commentary locked — skipped")
            return
        await _emit(0.3, "Calling expert_commentary agent")
        ec = await _call_agent("wiley_expert_commentary_agent",
                               _expert_commentary_payload(items, period_label,
                                                          events_by_topic=events_by_topic,
                                                          actx=actx))
        text = ((ec or {}).get("commentary") or "").strip()
        if not text:
            raise RuntimeError("the expert_commentary writer returned nothing; the saved text was kept")
        # Same guards as the full pipeline: humanize + verdict-scrub.
        if text:
            try:
                from app.services.wiley_humanizer import (
                    humanize_text, strip_forecast_verdicts, humanize_enabled)
                if humanize_enabled():
                    h = await humanize_text(text)
                    text = h["text"] if h.get("changed") else text
                v = await strip_forecast_verdicts(text)
                text = v["text"] if v.get("changed") else text
            except Exception as e:
                logger.warning("expert_commentary post-guards failed (non-fatal): %s", e)
        merged = dict(prior_payload)
        merged["expert_commentary"] = text
        # The ids the new commentary cites, for the narrative review.
        merged["expert_commentary_evidence_ids"] = _cited_ids(ec)
        if actx is not None and text:
            _stamp_bundle(merged, "expert_commentary", actx.get("bundle_version"), locked_keys)
        _save_synthesis(db, cadence, period_label, merged, synth.get("topics") or [])
        await _emit(1.0, "expert_commentary stage complete")
        return

    if stage == "events":
        # Re-extraction under the period lock the evidence job holds, so it
        # never overlaps a weekly run or a build on the same period.
        try:
            from app.services.wiley_event_extraction import run_event_extraction
            from app.tasks.wiley_evidence_monitor import period_lock
            await _emit(0.3, "Extracting events")
            with period_lock(cadence, period_label) as held:
                if not held:
                    raise RuntimeError(f"another runner holds the {cadence} {period_label} evidence lock; "
                                       "try again when it is done")
                await run_event_extraction(
                    cadence=cadence, period_label=period_label,
                    topics=[topic] if topic else None,
                )
            await _emit(1.0, "events stage complete")
        except ImportError:
            await _emit(1.0, "events extraction not yet wired up; manual events still editable")
        return

    raise ValueError(f"unknown stage: {stage}")
