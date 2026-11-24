"""The Wiley publication snapshot (focused repair M3, 19 Oct 2026).

After the writers and the narrative review, the build freezes what it will
publish: each scenario's verified assessment (from payload section
``scenario_assessments``, written by the assessment controller), the events
and counts the deck shows, the coverage, the limits, the writers' prose and the
model and prompt versions. The frozen copy goes into payload section
``publication_snapshot`` with a sha256 over its content.

The deck, HTML, Word, Markdown and the audit export render only from this
snapshot. Nothing here reads the database, counts events, removes duplicates or
reclassifies anything: that all happened before the freeze. The callers (the
supervisor and the delivery service) do the reads and the writes.

Also here:

* the assessment versions that topic prose and the bundle synthesis carry, so
  prose written against an older assessment is found and refreshed;
* the release manifest (publication hash, sha256 of each rendered file and the
  renderer version) that an approval binds to;
* the cross-format check, which reads every scenario's register line and its
  argument lines back out of each rendered file (the deck included) and blocks
  when a line is missing, changed or out of order.
"""
from __future__ import annotations

import hashlib
import html as _html
import io
import json
import re
import zipfile
from typing import Optional

PUBLICATION_KEY = "publication_snapshot"
ASSESSMENTS_KEY = "scenario_assessments"
# Bump when a renderer changes what it prints; a manifest names the version.
RENDERER_VERSION = "wiley-publication-7"
SCHEMA = 3
# The version stamp of prose written when no scenario had an assessment.
LEGACY_VERSION = "none"
TERMINAL_STATES = ("ready", "qualified", "blocked")
FORMATS = ("pptx", "html", "docx", "md", "audit")

# Topic prose keys in the assessment summary and the writer stage that writes each.
TOPIC_STAGES = {"topic_briefing": "briefing", "strategic_recommendations": "recommendations",
                "next_steps": "next_steps"}
# Bundle prose: the stage and the payload keys it writes.
BUNDLE_STAGES = {"cross_topic": ("strategic_overview", "cross_cutting_themes", "executive_decision_framework"),
                 "exec_summary": ("exec_summary",), "expert_commentary": ("expert_commentary",)}
# Payload keys that are not publication content.
_NOT_CONTENT = (PUBLICATION_KEY, "release_approval")

COUNTS_NOTE = ("Descriptive metadata: how many supporting, challenging and held items the assessed "
               "evidence pack holds (an event that both supports and challenges is in both). Never a verdict, "
               "a probability or a reason to lead with a scenario.")

STATE_WORDS = {"ready": "Assessment ready", "qualified": "Assessment qualified",
               "blocked": "Assessment blocked", "missing": "No verified assessment",
               "stale": "Assessment out of date"}
_WORD_STATE = {v: k for k, v in STATE_WORDS.items()}
#: The label of the reasons a scenario is not ready, per state.
WHY_WORDS = {"qualified": "Why qualified", "blocked": "Why blocked", "missing": "Why not assessed",
             "stale": "Why out of date"}
COVERAGE_WORDS = {"not_run": "Search not run", "incomplete": "Search incomplete",
                  "executed_with_limits": "Searched, with limits", "not_recorded": "No coverage record"}
_WORD_COVERAGE = {v: k for k, v in COVERAGE_WORDS.items()}


class PublicationError(Exception):
    """The snapshot cannot be frozen or used. ``problems`` says why."""

    def __init__(self, problems: list):
        self.problems = list(problems or [])
        super().__init__("; ".join(self.problems[:3]) or "publication problem")


# ── Hashing ──────────────────────────────────────────────────────────

def canonical(x) -> str:
    return json.dumps(x, sort_keys=True, default=str, separators=(",", ":"), ensure_ascii=False)


def sha(x) -> str:
    data = x if isinstance(x, (bytes, bytearray)) else canonical(x).encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def _jsonb_order(x):
    """Dict keys in PostgreSQL JSONB order: shorter keys first, then by
    bytes. A JSONB column hands keys back in this order."""
    if isinstance(x, dict):
        return {k: _jsonb_order(x[k]) for k in sorted(x, key=lambda k: (len(k.encode("utf-8")), k.encode("utf-8")))}
    if isinstance(x, list):
        return [_jsonb_order(v) for v in x]
    return x


def roundtrip(x):
    """The value as it comes back from a JSONB column, key order included,
    so a render from the in-memory snapshot and one from the stored copy
    see the same data and give the same bytes."""
    return _jsonb_order(json.loads(json.dumps(x, default=str)))


def _norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _key(s) -> str:
    return _norm(s).lower()


# ── Assessments ──────────────────────────────────────────────────────

def assessment_for(assessments: Optional[dict], topic: str, scenario: str,
                   aliases: tuple = ()) -> Optional[dict]:
    """The controller's record for one scenario of one topic, or None.

    The topic match ignores case and spacing. ``aliases`` are other names of
    the same topic (its source topic for a relabelled one); the supervisor
    re-keys stored records by display name first (``_display_keyed``). There
    is no fallback to another topic: a topic that lacks the scenario has no
    assessment for it, even when another topic has a same-named scenario."""
    if not isinstance(assessments, dict):
        return None
    want = _key(scenario)
    names = [_key(topic)] + [_key(a) for a in aliases or () if a]

    def _in(block):
        # Keyed by scenario name or by the controller's scenario_key, which
        # carries the name in ``scenario_name``.
        if not isinstance(block, dict):
            return None
        for name, rec in block.items():
            if isinstance(rec, dict) and want in (_key(name), _key(rec.get("scenario_name"))):
                return rec
        return None

    for name in names:
        for t, block in assessments.items():
            if _key(t) == name:
                hit = _in(block)
                if hit is not None:
                    return hit
    return None


# The argument sections, under the names writers and renderers use, and
# the names the controller may store them under.
ARGUMENT_SECTIONS = {"what_changed": ("what_changed",), "strongest_challenge": ("strongest_challenge",),
                     "alternatives": ("alternatives", "alternative_explanations"), "uncertainty": ("uncertainty",),
                     "implications_for_wiley": ("implications_for_wiley",), "actions": ("actions",),
                     "triggers": ("triggers", "decision_triggers")}


def normalise_argument(arg) -> Optional[dict]:
    """The argument with every section a list of statements
    ``{text, evidence_ids, ...}``. Accepts the M2 contract (dicts and lists
    with ``evidence_ids``) and the controller's stored shape (statement lists
    with ``evidence``, ``alternative_explanations``, ``decision_triggers``)."""
    if not isinstance(arg, dict):
        return None
    out = {}
    for name, sources in ARGUMENT_SECTIONS.items():
        raw = next((arg.get(k) for k in sources if arg.get(k) not in (None, "", [], {})), None)
        items = raw if isinstance(raw, list) else ([raw] if raw is not None else [])
        stmts = []
        for it in items:
            if isinstance(it, str):
                it = {"text": it}
            if not isinstance(it, dict) or not _norm(it.get("text")):
                continue
            ids = it.get("evidence_ids") if isinstance(it.get("evidence_ids"), list) else it.get("evidence")
            st = {"text": _norm(it.get("text")),
                  "evidence_ids": [str(i) for i in (ids if isinstance(ids, list) else []) if i is not None]}
            for k in ("id", "kind", "observable"):
                if it.get(k):
                    st[k] = it[k]
            stmts.append(st)
        out[name] = stmts
    return out if any(out.values()) else None


def evidence_ids(argument) -> list:
    """Every evidence id the argument cites, in order, once each."""
    out: list = []

    def walk(x):
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "evidence_ids" and isinstance(v, list):
                    out.extend(str(i) for i in v if i is not None and str(i) not in out)
                else:
                    walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(argument)
    seen: list = []
    for i in out:
        if i not in seen:
            seen.append(i)
    return seen


def scenario_view(rec: Optional[dict], *, stale_reason: Optional[str] = None) -> dict:
    """One scenario's verified assessment as writers and renderers see it.

    A missing, blocked or stale assessment travels without its argument, with
    the reasons: the writers must say so rather than fill the gap."""
    if not isinstance(rec, dict):
        return {"state": "missing", "assessment_version": None, "evidence_hash": None, "argument": None,
                "open_findings": [], "coverage": {}, "limits": [], "has_pack": False,
                "counts": {"supporting": 0, "challenging": 0, "held": 0},
                "reasons": ["no verified assessment has been run for this scenario"]}
    state = rec.get("terminal_state")
    reasons = [str(r) for r in (rec.get("reasons") or []) if r] if isinstance(rec.get("reasons"), list) else []
    if state not in TERMINAL_STATES:
        reasons = [f"the assessment ended in an unknown state ({state!r})"] + reasons
        state = "blocked"
    if stale_reason:
        state = "stale"
        reasons = [stale_reason] + reasons
    counts = view_counts(rec.get("counts"))
    verification = rec.get("verification") if isinstance(rec.get("verification"), dict) else {}
    usable = state in ("ready", "qualified")
    if state == "blocked" and not reasons:
        reasons = [str(x) for x in (rec.get("limits") or []) if x] or ["the assessment ended blocked"]
    # The controller withholds statements a finding left open; they are the
    # open findings when no verification block is stored.
    open_findings = (verification.get("open_findings") or rec.get("open_findings")
                     or rec.get("withheld_statements") or [])
    return {
        "state": state,
        "assessment_version": rec.get("assessment_version"),
        "evidence_hash": rec.get("evidence_hash"),
        "argument": normalise_argument(rec.get("argument")) if usable else None,
        "open_findings": list(open_findings),
        "coverage": rec.get("coverage") if isinstance(rec.get("coverage"), dict) else {},
        "limits": list(rec.get("limits") or []),
        "counts": counts,
        "has_pack": has_pack(rec),
        "reasons": reasons,
    }


def _int(v) -> int:
    try:
        return int(v or 0)
    except (TypeError, ValueError):
        return 0


def view_counts(counts) -> dict:
    """{supporting, challenging, held} from a stored record. The controller
    writes these keys; an older record holds the evidence pack's own counts
    (confirms, counters, mixed), and a mixed event counts on both sides."""
    c = counts if isinstance(counts, dict) else {}
    if "supporting" in c or "challenging" in c:
        sup, cha = _int(c.get("supporting")), _int(c.get("challenging"))
    else:
        sup = _int(c.get("confirms")) + _int(c.get("mixed"))
        cha = _int(c.get("counters")) + _int(c.get("mixed"))
    return {"supporting": sup, "challenging": cha, "held": _int(c.get("held"))}


def has_pack(rec: Optional[dict]) -> bool:
    """Whether the record rests on an evidence pack the controller built. A
    run blocked before research (no protocol, say) built none, and its
    all-zero counts must not read as a search that found nothing. Records
    from before the ``pack_built`` flag: any count or a coverage status."""
    if not isinstance(rec, dict):
        return False
    if isinstance(rec.get("pack_built"), bool):
        return rec["pack_built"]
    c = rec.get("counts") if isinstance(rec.get("counts"), dict) else {}
    cov = rec.get("coverage") if isinstance(rec.get("coverage"), dict) else {}
    return any(_int(v) for v in c.values()) or bool(cov.get("status"))


def stale_reason_for(rec: Optional[dict], current_hash: Optional[str]) -> Optional[str]:
    """Why an assessment is older than the evidence it rests on, or None.
    ``current_hash`` None means freshness could not be checked."""
    if not isinstance(rec, dict) or not current_hash:
        return None
    if rec.get("evidence_hash") and rec.get("evidence_hash") != current_hash:
        return (f"the assessment rests on evidence {str(rec.get('evidence_hash'))[:12]}, "
                f"and the evidence is now {str(current_hash)[:12]}")
    return None


def writer_assessment(view: dict) -> dict:
    """The writer's copy: the view plus the label on the counts, and the
    limits grouped (20 Oct 2026: a scenario's view carried 2,271 per-event
    limit lines, 110,336 tokens, into every writer, the judge and the
    reviewer; the record keeps the full list)."""
    from app.services.wiley_assessment_controller import writer_limits
    out = dict(view)
    out["counts"] = {**(view.get("counts") or {}), "note": COUNTS_NOTE}
    out["cite_ids"] = evidence_ids(view.get("argument"))
    out["limits"] = writer_limits(list(view.get("limits") or []))
    return out


def scenario_names(assessment: dict) -> list:
    """The active scenario names of one topic, as the deck names them."""
    out = []
    for v in (assessment or {}).get("scenario_verdicts") or []:
        if v.get("verdict_label") == "Done":
            continue
        di = ((v.get("top_articles") or {}).get("deck_info") or {})
        out.append(di.get("deck_scenario_name") or v.get("scenario_title") or "—")
    return out


def topic_version(assessments: Optional[dict], topic: str, names: list,
                  stale: Optional[set] = None) -> str:
    """The assessment version a topic's prose must carry. LEGACY_VERSION when
    no scenario of the topic has an assessment, so prose written before the
    controller existed still matches until one does."""
    parts = {}
    for n in names or []:
        rec = assessment_for(assessments, topic, n)
        if rec is not None:
            v = str(rec.get("assessment_version"))
            parts[n] = v + ("|stale" if stale and (topic, n) in stale else "")
    return sha(parts) if parts else LEGACY_VERSION


def bundle_version(topic_versions: dict) -> str:
    """The version the bundle synthesis must carry: all topics' versions."""
    vals = {t: v for t, v in (topic_versions or {}).items() if v != LEGACY_VERSION}
    return sha(vals) if vals else LEGACY_VERSION


def topic_versions_for(items: list, assessments: Optional[dict], stale: Optional[set] = None) -> dict:
    return {(a.get("topic") or "—"): topic_version(assessments, a.get("topic") or "—", scenario_names(a), stale)
            for a, _r, _p in items or []}


def _locked_under(root: str, locked: list) -> bool:
    for k in locked or []:
        if k == root or k.startswith(root + ".") or k.startswith(root + "[") or root.startswith(k + "."):
            return True
    return False


def _synthesis(v: dict) -> dict:
    syn = (v or {}).get("synthesis")
    if isinstance(syn, str):
        try:
            syn = json.loads(syn)
        except ValueError:
            syn = None
    return syn if isinstance(syn, dict) else {}


def stale_synthesis(items: list, topic_versions: dict) -> list:
    """[(topic, scenario, version it carries)] for each active scenario whose
    key signals or imperative (verdict ``synthesis``, written by the
    recommendations stage) carry another assessment version than the
    topic's. Synthesis with no stamp counts as LEGACY_VERSION, so text from
    the retired status-mapped prompt cannot pass once the topic has an
    assessment."""
    out = []
    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        want = (topic_versions or {}).get(topic, LEGACY_VERSION)
        for v in a.get("scenario_verdicts") or []:
            if v.get("verdict_label") == "Done":
                continue
            syn = _synthesis(v)
            if not (syn.get("key_signals") or _norm(syn.get("strategic_imperative"))):
                continue
            have = str(syn.get("assessment_version") or LEGACY_VERSION)
            if have != want:
                di = ((v.get("top_articles") or {}).get("deck_info") or {}) if isinstance(v.get("top_articles"), dict) else {}
                out.append((topic, di.get("deck_scenario_name") or v.get("scenario_title") or "—", have))
    return out


def prose_version_problems(items: list, payload: dict, locked_keys: list, topic_versions: dict) -> list:
    """Prose written against a different assessment version than the current
    one. Old prose cannot pass as the new assessment: the snapshot refuses it.
    A locked section is named as locked; the lock is kept and the analyst
    unlocks it to let the build rewrite it."""
    out = []
    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        want = topic_versions.get(topic, LEGACY_VERSION)
        summary = a.get("summary") or {}
        stamps = summary.get("assessment_versions") if isinstance(summary.get("assessment_versions"), dict) else {}
        for key in TOPIC_STAGES:
            if not summary.get(key):
                continue
            if key in (a.get("summary_locked_keys") or []):
                # Locked as a whole by an analyst: carried as it is, and the
                # snapshot names it as written against older evidence
                # (carried locks), never a refusal that needs an unlock.
                continue
            have = stamps.get(key, LEGACY_VERSION)
            if have != want:
                lock = " (locked; unlock it so the build can rewrite it)" if _locked_under(
                    key, a.get("summary_locked_keys") or []) else ""
                out.append(f"{topic}: {key} was written against assessment version {str(have)[:12]}, "
                           f"and the current version is {str(want)[:12]}{lock}")
    for topic, name, have in stale_synthesis(items, topic_versions):
        out.append(f"{topic}: the key signals and imperative of {name} were written against assessment "
                   f"version {str(have)[:12]}, and the current version is "
                   f"{str(topic_versions.get(topic, LEGACY_VERSION))[:12]}; the recommendations stage rewrites them")
    want_b = bundle_version(topic_versions)
    stamps_b = (payload or {}).get("assessment_versions") if isinstance((payload or {}).get("assessment_versions"), dict) else {}
    for stage, keys in BUNDLE_STAGES.items():
        if not any((payload or {}).get(k) for k in keys):
            continue
        if any(k in (locked_keys or []) for k in keys):
            continue  # whole-locked: carried and named, not refused
        have = stamps_b.get(stage, LEGACY_VERSION)
        if have != want_b:
            lock = " (locked; unlock it so the build can rewrite it)" if any(
                _locked_under(k, locked_keys) for k in keys) else ""
            out.append(f"bundle: {stage} was written against assessment version {str(have)[:12]}, "
                       f"and the current version is {str(want_b)[:12]}{lock}")
    return out


# ── The snapshot ─────────────────────────────────────────────────────

def content_payload(payload: Optional[dict]) -> dict:
    return {k: v for k, v in (payload or {}).items() if k not in _NOT_CONTENT} if isinstance(payload, dict) else {}


def _topic_prose(items: list) -> list:
    return sorted(([str(a.get("topic")), str(a.get("id")), a.get("summary"), a.get("summary_locked_keys"),
                    a.get("scenario_verdicts")] for a, _r, _p in items or [] if isinstance(a, dict)),
                  key=lambda t: (t[0], t[1]))


def brief_key(synth: Optional[dict], items: list, overlays: Optional[dict] = None) -> str:
    """The one key for the saved brief: the synthesis prose (without the
    snapshot and the approval), its topic list and locks, each topic's prose,
    locks and scenario verdicts, and each topic's deck overlay. Every check
    that asks "is this still the brief we read?" should use it, so a field
    cannot be covered by one check and missed by another (review finding,
    19 Oct 2026: four keys each covered a different set)."""
    s = synth or {}
    ov = {str(k): (v or {}).get("deck_scenarios") if isinstance(v, dict) else v
          for k, v in sorted((overlays or {}).items(), key=lambda kv: str(kv[0]))}
    return sha({"payload": content_payload(s.get("payload")), "topics": s.get("topics"),
                "locked_keys": list(s.get("locked_keys") or []), "topic_prose": _topic_prose(items),
                "overlays": ov})


def source_key(payload: dict, items: list, locked_keys: list, evidence_hash: Optional[str], *,
               topics: Optional[list] = None, overlays: Optional[dict] = None) -> str:
    """What the snapshot was frozen from: the brief key plus the evidence
    hash the gates passed. A snapshot whose source key differs from the
    saved brief's is out of date."""
    synth = {"payload": payload, "topics": topics, "locked_keys": locked_keys}
    return sha({"brief": brief_key(synth, items, overlays), "evidence_hash": evidence_hash})


def _row_key(topic, scenario) -> tuple:
    return (_key(topic), _key(scenario))


def key_text(view: dict) -> str:
    """The one sentence every format prints for a scenario, in full (a cut
    could drop a qualifier such as "in simulation only"). Argument text for a
    usable assessment; the reason for any other state, or for a usable one
    whose every statement was withheld."""
    st = view.get("state")
    reasons = view.get("reasons") or []
    if st in ("ready", "qualified"):
        arg = view.get("argument") or {}
        first = next((w.get("text") for w in arg.get("what_changed") or [] if w.get("text")), None)
        label = "What changed"
        if not first:
            first = next((w.get("text") for w in arg.get("strongest_challenge") or [] if w.get("text")), None)
            label = "Strongest challenge"
        if first:
            return f"{label}: {_norm(first)}"
        if not any(arg.get(sec) for sec in ARGUMENT_SECTIONS):
            why = _norm(reasons[0]) if reasons else "no reason recorded"
            return f"Reason: every statement was withheld pending open findings; {why}"
        # Only later sections survived: say so rather than "no change".
        return "What changed: no statement survived verification"
    return f"Reason: {_norm(reasons[0]) if reasons else 'not stated'}"


def _entry(topic: str, scenario: str, view: dict, row: Optional[dict]) -> dict:
    # A record with no pack (missing, or blocked before research) shows the
    # linked events instead; its reason says why there is no pack.
    pack = view.get("state") != "missing" and view.get("has_pack", True)
    if pack:
        # This run's coverage, never an older per-row status.
        counts = dict(view.get("counts") or {})
        cov = (view.get("coverage") or {}).get("status") or "not_recorded"
    else:
        counts = {"supporting": int((row or {}).get("n_support") or 0),
                  "challenging": int((row or {}).get("n_challenge") or 0), "held": 0}
        cov = (row or {}).get("coverage_status") or "not_recorded"
    e = {"topic": topic, "scenario": scenario, "state": view.get("state"),
         "assessment_version": view.get("assessment_version"), "evidence_hash": view.get("evidence_hash"),
         "counts": {k: int(counts.get(k) or 0) for k in ("supporting", "challenging", "held")},
         "counts_basis": "evidence_pack" if pack else "linked_events",
         "coverage_status": cov, "key_text": key_text(view),
         "argument": view.get("argument"), "open_findings": view.get("open_findings") or [],
         "coverage": view.get("coverage") or {}, "limits": view.get("limits") or [],
         "reasons": view.get("reasons") or [], "evidence_ids": evidence_ids(view.get("argument"))}
    # Linked events whose source text nobody checked: never in the counts,
    # never silently dropped. The line prints their count and the slide and
    # its notes list them, labelled as reports.
    unc = unchecked_of(row)
    if unc["supporting"] or unc["challenging"]:
        e["unchecked"] = {k: len(v) for k, v in unc.items()}
        e["unchecked_events"] = {k: [_brief_event(x) for x in v] for k, v in unc.items()}
    e["line"] = register_line(e)
    e["argument_lines"] = argument_lines(e)
    return e


# Section labels the argument lines print, in the argument's order.
ARGUMENT_LABELS = (("what_changed", "What changed"), ("strongest_challenge", "Strongest challenge"),
                   ("alternatives", "Alternative explanation"), ("uncertainty", "Uncertainty"),
                   ("implications_for_wiley", "Implication for Wiley"), ("actions", "Action"),
                   ("triggers", "Decision trigger"))


def _finding_text(f) -> str:
    if not isinstance(f, dict):
        return _norm(f)
    if f.get("type"):
        where = f.get("statement_id") or f.get("section") or "the argument"
        return _norm(f"{f['type']} at {where}: {f.get('explanation') or ''}").rstrip(": ")
    # A withheld statement stored without its findings' details.
    return _norm(f"{f.get('statement_id') or ''} withheld: {f.get('text') or ''} "
                 f"({'; '.join(str(x) for x in f.get('findings') or [])})")


def displayed_limits(limits: list) -> list:
    """Group repetitive event checks for readers; retain the full audit data.

    Small lists and all non-event limitations keep their exact wording.
    Counts distinguish checks from unique events because several source
    checks can refer to the same event.
    """
    event_line = re.compile(r"^(E\d+):\s*(.*)$")
    if sum(bool(event_line.match(str(x))) for x in limits or []) <= 24:
        return list(limits or [])
    groups = {}
    order = []
    for value in limits or []:
        text = str(value)
        match = event_line.match(text)
        if match is None:
            order.append((False, value))
            continue
        reason = re.sub(r"\s+[—-]+\s+https?://\S+\s*$", "", match.group(2))
        # Round brackets: "<source URL>" is an unknown tag to a Markdown viewer and disappears.
        reason = re.sub(r"https?://\S+", "(source URL)", reason)
        reason = re.sub(r"\bE\d+\b", "(event ID)", reason)
        if reason not in groups:
            groups[reason] = []
            order.append((True, reason))
        groups[reason].append(match.group(1))
    out = []
    for grouped, value in order:
        if not grouped:
            out.append(value)
            continue
        records = groups[value]
        ids = list(dict.fromkeys(records))
        examples = ", ".join(ids[:6])
        if len(ids) > 6:
            examples += f" and {len(ids) - 6} more"
        out.append(f"{len(records):,} checks across {len(ids):,} events: {value} "
                   f"[{examples}]. Full event IDs and source URLs are in this scenario's audit-export limits.")
    return out


def argument_lines(e: dict) -> list:
    """The verified narrative of one scenario as lines every format prints
    under its register line (the deck on its register slides): every statement with its kind
    and evidence ids, then (for any state but ready) the reasons, then the
    open findings. Each line starts "<topic> — <scenario> · ", so the
    cross-format check can read it back."""
    head = f"{_norm(e.get('topic'))} — {_norm(e.get('scenario'))} · "
    out = []
    arg = e.get("argument") or {}
    for sec, label in ARGUMENT_LABELS:
        for st in arg.get(sec) or []:
            ids = ", ".join(st.get("evidence_ids") or []) or "no evidence id"
            kind = st.get("kind") or "statement"
            obs = f" Observable: {_norm(st['observable'])}" if st.get("observable") else ""
            out.append(f"{head}{label} ({kind}; {ids}): {_norm(st.get('text'))}{obs}")
    if e.get("state") != "ready":
        why = WHY_WORDS.get(e.get("state"), WHY_WORDS["blocked"])
        out += [f"{head}{why}: {_norm(r)}" for r in displayed_limits(e.get("reasons") or []) if _norm(r)]
    # The assessment's own limits (coverage, captures, held events) print
    # in every format, not only the audit export (review 5, 19 Oct 2026).
    out += [f"{head}Limit: {_norm(lim)}" for lim in displayed_limits(e.get("limits") or []) if _norm(lim)]
    out += [f"{head}Open finding: {_finding_text(f)}" for f in e.get("open_findings") or [] if _finding_text(f)]
    return out


#: The label every format prints beside linked events whose source text
#: was never checked (wiley_event_extraction.source_checked is False).
UNCHECKED_WORDS = "Reported, source text not checked"


def unchecked_of(row: Optional[dict]) -> dict:
    """{supporting, challenging}: the row's linked events whose source text
    was never checked (scenario_row's *_unchecked lists)."""
    r = row or {}
    return {"supporting": list(r.get("supporting_unchecked") or []),
            "challenging": list(r.get("challenging_unchecked") or [])}


_BRIEF_KEYS = ("id", "actor", "action", "subject", "magnitude_value", "magnitude_unit", "event_date",
               "date_basis", "event_state", "source_urls")


def _brief_event(x) -> dict:
    """The fields a slide or its notes print for one event."""
    return {k: x.get(k) for k in _BRIEF_KEYS if x.get(k) is not None} if isinstance(x, dict) else {}


def unchecked_text(e: dict) -> str:
    """" Reported, source text not checked: 3 supporting, 1 challenging."
    for an entry with such linked events; empty otherwise."""
    u = e.get("unchecked") if isinstance(e.get("unchecked"), dict) else {}
    ns, nc = int(u.get("supporting") or 0), int(u.get("challenging") or 0)
    if not (ns or nc):
        return ""
    return f" {UNCHECKED_WORDS}: {ns} supporting, {nc} challenging."


def body_line(e: dict) -> str:
    """State, counts and coverage of one scenario, worded as the register
    words them. The per-scenario body rows (deck evidence line) print it, so
    the cross-format check can compare them with the register."""
    c = e.get("counts") or {}
    label = "Evidence pack" if e.get("counts_basis") == "evidence_pack" else "Linked events"
    cov = COVERAGE_WORDS.get(e.get("coverage_status"), _norm(e.get("coverage_status")) or "No coverage record")
    return (f"{STATE_WORDS.get(e.get('state'), 'Assessment blocked')}. "
            f"{label}: {int(c.get('supporting') or 0)} supporting, {int(c.get('challenging') or 0)} challenging, "
            f"{int(c.get('held') or 0)} held.{unchecked_text(e)} Coverage: {cov.replace('.', '')}.")


def register_line(e: dict) -> str:
    """The register line for one scenario. Every format prints it exactly, so
    the cross-format check can read it back."""
    return f"{_norm(e.get('topic'))} — {_norm(e.get('scenario'))}: {body_line(e)} {_norm(e.get('key_text'))}"


def publication_row(row: dict, e: dict) -> dict:
    """A frozen scenario row that prints the register's values: the state,
    the counts and the coverage words come from the scenario's entry, so a
    table or slide row cannot say something the register does not. The
    linked-event lists stay; ``link_state`` keeps the old placement."""
    out = dict(row or {})
    out.setdefault("topic", e.get("topic"))
    out.setdefault("scenario", e.get("scenario"))
    c = e.get("counts") or {}
    out.update({
        "link_state": (row or {}).get("state"),
        "state": e.get("state"), "assessment_state": e.get("state"),
        "label": STATE_WORDS.get(e.get("state"), "Assessment blocked"),
        "short": STATE_WORDS.get(e.get("state"), "Assessment blocked"),
        "text": e.get("key_text"), "body_line": body_line(e),
        "n_support": int(c.get("supporting") or 0), "n_challenge": int(c.get("challenging") or 0),
        "n_held": int(c.get("held") or 0), "counts_basis": e.get("counts_basis"),
        "n_support_unchecked": int((e.get("unchecked") or {}).get("supporting") or 0),
        "n_challenge_unchecked": int((e.get("unchecked") or {}).get("challenging") or 0),
        # The words every count column, chip and list header prints for
        # these counts; the cross-format check reads them back.
        "counts_label": "Evidence pack" if e.get("counts_basis") == "evidence_pack" else "Linked events",
        "coverage_status": e.get("coverage_status"),
        "coverage_short": COVERAGE_WORDS.get(e.get("coverage_status"), "No coverage record"),
    })
    return out


_LINE_RE = re.compile(
    r"^(?P<topic>.+?) — (?P<scenario>.+?): (?P<state>" + "|".join(re.escape(w) for w in STATE_WORDS.values())
    + r")\. (?P<label>Evidence pack|Linked events): (?P<s>\d+) supporting, (?P<c>\d+) challenging, "
      r"(?P<h>\d+) held\.(?: " + re.escape(UNCHECKED_WORDS) + r": (?P<us>\d+) supporting, (?P<uc>\d+) challenging\.)?"
      r" Coverage: (?P<cov>[^.]+)\. (?P<key>.*)$")


def parse_line(line: str) -> Optional[dict]:
    m = _LINE_RE.match(_norm(line))
    if not m:
        return None
    return {"topic": m["topic"], "scenario": m["scenario"], "state": _WORD_STATE[m["state"]],
            "counts": {"supporting": int(m["s"]), "challenging": int(m["c"]), "held": int(m["h"])},
            "counts_basis": "evidence_pack" if m["label"] == "Evidence pack" else "linked_events",
            "unchecked": {"supporting": int(m["us"] or 0), "challenging": int(m["uc"] or 0)},
            "coverage_status": _WORD_COVERAGE.get(m["cov"], m["cov"]), "key_text": m["key"]}


def citation_problems(items: list, payload: dict, entries: list, locked_keys: Optional[list] = None,
                      carried: Optional[list] = None) -> list:
    """Evidence ids the writers cited that no usable assessment holds (made
    up, or from a blocked or stale scenario whose argument is dropped). The
    freeze refuses them: a citation with nothing behind it is not sent.

    A section an analyst locked as a whole (a topic key in
    summary_locked_keys, a bundle key in ``locked_keys``) is carried as it
    is, the rule prose_version_problems applies: its unknown ids are not a
    refusal. They go to ``carried`` (when given) so the snapshot names them."""
    known = {i for e in entries for i in e.get("evidence_ids") or []}
    cited: list = []
    locked_cited: list = []

    def walk(x, where, into=None):
        into = cited if into is None else into
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "evidence_ids" and isinstance(v, list):
                    into.extend((where, str(i)) for i in v)
                else:
                    walk(v, where, into)
        elif isinstance(x, list):
            for v in x:
                walk(v, where, into)
    for a, _r, _p in items or []:
        s = a.get("summary") or {}
        whole = set(a.get("summary_locked_keys") or [])
        for k in TOPIC_STAGES:
            walk(s.get(k), f"{a.get('topic')}: {k}", locked_cited if k in whole else None)
        # The key signals and imperative the recommendations stage writes.
        for v in a.get("scenario_verdicts") or []:
            if isinstance(v, dict) and v.get("verdict_label") != "Done":
                di = ((v.get("top_articles") or {}).get("deck_info") or {}) if isinstance(v.get("top_articles"), dict) else {}
                walk(_synthesis(v), f"{a.get('topic')}: {di.get('deck_scenario_name') or v.get('scenario_title') or '—'}"
                                    " key signals")
    for keys in BUNDLE_STAGES.values():
        for k in keys:
            walk((payload or {}).get(k), f"bundle: {k}", locked_cited if k in (locked_keys or []) else None)
    if carried is not None:
        carried.extend(f"{where} (locked) cites evidence id {i}, which no scenario assessment in this "
                       "publication holds; carried as the analyst locked it, unlock it so the build can rewrite it"
                       for where, i in locked_cited if i not in known)
    return [f"{where} cites evidence id {i}, which no scenario assessment holds"
            for where, i in cited if i not in known]


def theme_events_for(events_by_topic: Optional[dict]) -> dict:
    """{topic: events the themes slide may cite}: not held for review, not
    merged into another row, with an active supporting or challenging link.
    Each carries ``source_checked`` (wiley_event_extraction.source_checked),
    and checked events come first, newest first within each group, so a
    report whose source text nobody checked is cited only after them and is
    labelled as such. Worked out before the freeze."""
    from app.services.wiley_event_extraction import _normalize_scenario_relevance, held_for_review, source_checked
    out = {}
    for topic, evs in (events_by_topic or {}).items():
        eligible = [{**e, "source_checked": source_checked(e)} for e in (evs or [])
                    if isinstance(e, dict) and not held_for_review(e)
                    and not e.get("merged_into")
                    and any(r["direction"] in ("confirms", "counters")
                            for r in _normalize_scenario_relevance(e.get("scenario_relevance")))]
        eligible.sort(key=lambda x: str(x.get("event_date") or ""), reverse=True)
        out[topic] = sorted(eligible, key=lambda x: not x["source_checked"])  # stable: keeps date order
    return out


def new_surprise_labels_for(items: list) -> dict:
    """{topic: emerging-theme labels new since the prior snapshot}, for the
    updates-only deck. Worked out before the freeze."""
    from app.services.forecast_pptx_export import _diff_assessments
    out = {}
    for a, _r, p in items or []:
        if p:
            out[a.get("topic") or "—"] = sorted(_diff_assessments(a, p).get("new_surprise_labels") or [])
    return out


def tallies_for(entries: list, payload: dict, theme_events: dict, items: Optional[list] = None) -> dict:
    """The small figures the deck prints (how many scenarios are not
    assessed, how many named events and theme events there are, the
    headline figures and the "new on the watch" fallback), worked out at the
    freeze so no exporter counts anything."""
    by_topic: dict = {}
    for e in entries or []:
        t = by_topic.setdefault(e.get("topic") or "—", {"scenarios": 0, "assessed": 0, "not_assessed": 0})
        t["scenarios"] += 1
        t["assessed" if e.get("state") in ("ready", "qualified") else "not_assessed"] += 1
    wc = (payload or {}).get("whats_changed") if isinstance((payload or {}).get("whats_changed"), dict) else {}
    listed = [x for x in (wc.get("events") or []) if str(x).strip()]
    try:
        wc_total = int(wc.get("events_total") or 0)
    except (TypeError, ValueError):
        wc_total = 0
    out = {"topics": by_topic,
           "all": {k: sum(t[k] for t in by_topic.values()) for k in ("scenarios", "assessed", "not_assessed")},
           "whats_changed_events_total": max(wc_total, len(listed)),
           "theme_events_total": {t: len(evs or []) for t, evs in (theme_events or {}).items()}}
    if items is not None:
        # The two figures the renderers read as tallies.headline and
        # tallies.emerging_fallback; before 19 Oct 2026 nothing wrote them.
        from app.services.wiley_evidence_state import headline_figures
        from app.services.forecast_bundle_pptx import emerging_fallback
        out["headline"] = headline_figures(items)
        out["emerging_fallback"] = emerging_fallback(items)
    return out


def publication_limits(entries: list, data_quality_note: Optional[str] = None) -> list:
    """The publication's limits, for the audit export: the data quality
    note, each scenario's reasons when it is not ready, and each scenario's
    own evidence-pack limits."""
    out = [_norm(data_quality_note)] if _norm(data_quality_note) else []
    for e in entries or []:
        head = f"{_norm(e.get('topic'))} — {_norm(e.get('scenario'))}"
        if e.get("state") != "ready":
            out += [f"{head} ({e.get('state')}): {_norm(r)}" for r in e.get("reasons") or [] if _norm(r)]
        out += [f"{head}: {_norm(x)}" for x in e.get("limits") or [] if _norm(x)]
    return list(dict.fromkeys(out))


def build_snapshot(*, cadence: str, period_label: str, items: list, payload: dict, locked_keys: list,
                   rows: list, events_by_topic: dict, explorer_events: list, coverage: dict,
                   assessments: Optional[dict], stale: Optional[dict] = None,
                   eos_per_topic: Optional[dict] = None, evidence_hash: Optional[str] = None,
                   versions: Optional[dict] = None, data_quality_note: Optional[str] = None,
                   frozen_at: Optional[str] = None, frozen_by: str = "build",
                   freshness_checked: bool = True, synth_topics: Optional[list] = None,
                   overlays: Optional[dict] = None) -> dict:
    """Freeze the publication (pure). Raises PublicationError when prose was
    written against a different assessment version than the current one,
    when prose cites an evidence id no usable assessment holds, or when
    ``freshness_checked`` is False and a scenario is ready or qualified.

    ``rows`` are the scenario rows the gates passed (``scenario_rows``), and
    ``explorer_events`` the event list the HTML explorer shows; both computed
    by the caller before the freeze. ``stale`` maps (topic, scenario) to the
    reason its assessment is older than its evidence."""
    stale = stale or {}
    tv = topic_versions_for(items, assessments, set(stale))
    problems = prose_version_problems(items, payload, locked_keys, tv)
    if problems:
        raise PublicationError(problems)
    by_row = {_row_key(r.get("topic"), r.get("scenario")): r for r in rows or []}
    entries = []
    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        for name in scenario_names(a):
            rec = assessment_for(assessments, topic, name)
            view = scenario_view(rec, stale_reason=stale.get((topic, name)))
            entries.append(_entry(topic, name, view, by_row.get(_row_key(topic, name))))
    # Every body row prints the register's values (publication_row).
    by_entry = {_row_key(e["topic"], e["scenario"]): e for e in entries}
    rows = [publication_row(r, by_entry[_row_key(r.get("topic"), r.get("scenario"))])
            if _row_key(r.get("topic"), r.get("scenario")) in by_entry else r for r in rows or []]
    # An assessment whose evidence could not be re-read might be older than
    # that evidence, and the formats would still print "Assessment ready".
    # A limit in the audit export alone does not reach a reader, so the
    # freeze stops instead.
    if not freshness_checked:
        unchecked = [f"{e['topic']} / {e['scenario']}" for e in entries if e.get("state") in ("ready", "qualified")]
        if unchecked:
            raise PublicationError([
                "the evidence behind the scenario assessments could not be re-read, so an assessment older "
                "than its evidence would not be caught (" + ", ".join(unchecked[:6])
                + (", ..." if len(unchecked) > 6 else "") + "); build again when the evidence can be read"])
    carried_cites: list = []
    cites = citation_problems(items, payload, entries, locked_keys, carried_cites)
    if cites:
        raise PublicationError(cites)
    limits = list(dict.fromkeys(publication_limits(entries, data_quality_note) + carried_cites))
    theme_events = theme_events_for(events_by_topic)
    snap = {
        "schema": SCHEMA, "renderer_version": RENDERER_VERSION,
        "cadence": cadence, "period_label": period_label,
        "frozen_at": frozen_at, "frozen_by": frozen_by,
        "evidence_hash": evidence_hash,
        "source_key": source_key(payload, items, locked_keys, evidence_hash, topics=synth_topics,
                                 overlays=overlays),
        "assessment_version": bundle_version(tv), "topic_assessment_versions": tv,
        "scenarios": entries,
        "scenario_rows": rows or [],
        "events_by_topic": events_by_topic or {},
        "theme_events": theme_events,
        "tallies": tallies_for(entries, payload, theme_events, items),
        "new_surprise_labels": new_surprise_labels_for(items),
        "explorer_events": explorer_events or [],
        "coverage": coverage or {},
        "items": [{"assessment": a, "run": r, "prior": p} for a, r, p in items or []],
        "bundle": content_payload(payload),
        "eos_per_topic": eos_per_topic or {},
        "data_quality_note": data_quality_note,
        "versions": versions or {},
        "limits": limits,
    }
    snap = roundtrip(snap)
    snap["hash"] = sha({k: v for k, v in snap.items() if k != "hash"})
    # The stored copy's key order, "hash" included.
    return _jsonb_order(snap)


def snapshot_problems(snap) -> list:
    """Why a stored snapshot cannot be rendered from (pure)."""
    if not isinstance(snap, dict) or not snap:
        return ["there is no publication snapshot; build the bundle first"]
    if snap.get("schema") != SCHEMA:
        return [f"the publication snapshot has schema {snap.get('schema')!r}, not {SCHEMA}; build again"]
    if sha({k: v for k, v in snap.items() if k != "hash"}) != snap.get("hash"):
        return ["the publication snapshot does not match its own hash; build again"]
    return []


def is_current(snap: dict, payload: dict, items: list, locked_keys: list, evidence_hash: Optional[str], *,
               synth_topics: Optional[list] = None, overlays: Optional[dict] = None) -> bool:
    """Pass the same ``synth_topics`` and ``overlays`` the freeze was given."""
    return bool(snap) and snap.get("source_key") == source_key(payload, items, locked_keys, evidence_hash,
                                                               topics=synth_topics, overlays=overlays)


# ── Rendering, from the snapshot only ────────────────────────────────

def render_inputs(snap: dict) -> dict:
    """Everything a renderer needs, from the snapshot alone."""
    return {"items": [(i.get("assessment") or {}, i.get("run") or {}, i.get("prior"))
                      for i in snap.get("items") or []],
            "bundle_synthesis": snap.get("bundle") or {},
            "events_by_topic": snap.get("events_by_topic") or {},
            "eos_per_topic": snap.get("eos_per_topic") or {},
            "coverage": snap.get("coverage") or {},
            "data_quality_note": snap.get("data_quality_note"),
            "period_label": snap.get("period_label"), "cadence": snap.get("cadence")}


def frozen_rows(snap: dict) -> list:
    return list((snap or {}).get("scenario_rows") or [])


def frozen_row_map(snap: dict) -> dict:
    return {_row_key(r.get("topic"), r.get("scenario")): r for r in frozen_rows(snap)}


def frozen_row(snap: dict, topic, scenario) -> Optional[dict]:
    return frozen_row_map(snap).get(_row_key(topic, scenario))


def register_lines(snap: dict, topic: Optional[str] = None, *, with_argument: bool = True) -> list:
    """The register lines, one per scenario, each followed by its argument
    lines (``argument_lines``) unless ``with_argument`` is False. The deck's
    per-topic register slides print the argument too: the deck is the file
    the delivery emails, and speaker notes are not something a reader sees
    (review 3, 19 Oct 2026)."""
    out = []
    for e in (snap or {}).get("scenarios") or []:
        if topic is None or _key(e.get("topic")) == _key(topic):
            out.append(e["line"])
            if with_argument:
                out += list(e.get("argument_lines") or [])
    return out


def _audit_evidence_index(snap: dict) -> list:
    try:
        from app.services.wiley_evidence_state import evidence_index_lines
        return list(evidence_index_lines(snap))
    except Exception as e:  # noqa: BLE001
        return [f"evidence index not built: {e}"[:200]]


def render_audit_export(snap: dict) -> bytes:
    """The audit export: the snapshot's scenario record, versions and limits,
    as JSON. No reads, no counting."""
    body = {"cadence": snap.get("cadence"), "period_label": snap.get("period_label"),
            "publication_hash": snap.get("hash"), "renderer_version": RENDERER_VERSION,
            "assessment_version": snap.get("assessment_version"), "evidence_hash": snap.get("evidence_hash"),
            "frozen_at": snap.get("frozen_at"), "versions": snap.get("versions") or {},
            "limits": snap.get("limits") or [],
            # Which event and sources each cited id refers to.
            "evidence_index": _audit_evidence_index(snap),
            "scenarios": [{k: e.get(k) for k in ("topic", "scenario", "state", "assessment_version",
                                                   "evidence_hash", "counts", "counts_basis", "coverage_status",
                                                   "key_text", "line", "argument_lines", "argument",
                                                   "open_findings", "limits", "reasons", "evidence_ids")}
                          for e in snap.get("scenarios") or []]}
    return json.dumps(body, sort_keys=True, indent=1, default=str, ensure_ascii=False).encode("utf-8")


def normalize_zip(blob: bytes) -> bytes:
    """The same OOXML package with fixed member timestamps, so rendering the
    same snapshot twice gives the same bytes."""
    try:
        src = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        return blob
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as dst:
        for info in src.infolist():
            ni = zipfile.ZipInfo(info.filename, date_time=(1980, 1, 1, 0, 0, 0))
            ni.compress_type = info.compress_type
            ni.external_attr = info.external_attr
            dst.writestr(ni, src.read(info.filename))
    return out.getvalue()


def render_format(snap: dict, fmt: str, *, updates_only: bool = False) -> bytes:
    """One format rendered from the snapshot, byte for byte what
    ``render_all`` gives for it. Downloads, approval and send all use this,
    so the files a reviewer opens are the files the manifest hashes. No
    review verdict is printed: it changes at approval, and the bytes must
    not."""
    problems = snapshot_problems(snap)
    if problems:
        raise PublicationError(problems)
    if fmt == "audit":
        return render_audit_export(snap)
    ri = render_inputs(snap)
    common = dict(period_label=ri["period_label"], cadence=ri["cadence"], updates_only=updates_only,
                  bundle_synthesis=ri["bundle_synthesis"], eos_per_topic=ri["eos_per_topic"],
                  events_by_topic=ri["events_by_topic"], review_findings=None, review_verdict=None,
                  publication=snap)
    if fmt == "pptx":
        from app.services.forecast_bundle_pptx import build_bundle_pptx
        return normalize_zip(build_bundle_pptx(ri["items"], data_quality_note=ri["data_quality_note"],
                                               coverage=ri["coverage"], **common))
    if fmt == "html":
        from app.services.forecast_bundle_html import build_bundle_html
        return build_bundle_html(ri["items"], data_quality_note=ri["data_quality_note"],
                                 coverage=ri["coverage"], **common)
    if fmt == "docx":
        from app.services.forecast_bundle_docx import build_bundle_docx
        return normalize_zip(build_bundle_docx(ri["items"], **common))
    if fmt == "md":
        from app.services.forecast_bundle_markdown import build_bundle_markdown
        return build_bundle_markdown(ri["items"], **common)
    raise ValueError(f"unknown format {fmt}")


def render_all(snap: dict, *, updates_only: bool = False) -> dict:
    """Render every format from the snapshot. Raises PublicationError for a
    snapshot that fails its own checks."""
    return {fmt: render_format(snap, fmt, updates_only=updates_only) for fmt in FORMATS}


# ── Kept releases ────────────────────────────────────────────────────
#
# The approval record (payload key ``release_approval``) carries the full
# snapshot it approved, the manifests, every send, and the earlier
# approvals. A refreeze overwrites ``publication_snapshot`` only; what was
# approved or sent stays in the record.

def history_entry(record: Optional[dict]) -> Optional[dict]:
    """An earlier approval as it is kept when a new approval replaces it.
    A record that was sent keeps its full snapshot; one never sent keeps
    its hashes, manifests and approver."""
    if not isinstance(record, dict) or not record.get("publication_hash"):
        return None
    keep = {k: record.get(k) for k in ("publication_hash", "release_hash", "render_hash", "manifests",
                                        "approved_by", "approved_at", "reviewed_hash", "sends")}
    if record.get("sends"):
        keep["snapshot"] = record.get("snapshot")
    return keep


def carried_history(previous: Optional[dict]) -> list:
    """The history a new approval record carries: the previous record's own
    history plus the previous record itself."""
    prev = previous if isinstance(previous, dict) else {}
    out = [h for h in (prev.get("history") or []) if isinstance(h, dict)]
    h = history_entry(prev)
    if h:
        out.append(h)
    return out


def send_entry(manifest: dict, *, sent_at: str, recipients: list, flag: str) -> dict:
    return {"sent_at": sent_at, "flag": flag, "recipients": sorted(recipients or []),
            "publication_hash": (manifest or {}).get("publication_hash"),
            "manifest_hash": (manifest or {}).get("manifest_hash"), "manifest": manifest}


# ── Manifest and approval binding ────────────────────────────────────

def build_manifest(snap: dict, files: dict) -> dict:
    files_sha = {fmt: sha(bytes(files[fmt])) for fmt in sorted(files)}
    body = {"publication_hash": (snap or {}).get("hash"), "renderer_version": RENDERER_VERSION,
            "files": files_sha}
    return {**body, "manifest_hash": sha(body)}


def manifest_problems(approved: Optional[dict], current: Optional[dict]) -> list:
    """Why an approval does not cover the files about to be sent (pure)."""
    if not isinstance(approved, dict) or not approved.get("manifest_hash"):
        return ["the approval names no release manifest; approve the bundle again"]
    if not isinstance(current, dict) or not current.get("manifest_hash"):
        return ["the release files could not be rendered for checking; nothing was sent"]
    out = []
    if approved.get("publication_hash") != current.get("publication_hash"):
        out.append("the publication changed after the approval; review it and approve it again")
    if approved.get("renderer_version") != current.get("renderer_version"):
        out.append("the renderer changed after the approval; review the files and approve them again")
    for fmt in sorted(set(approved.get("files") or {}) | set(current.get("files") or {})):
        if (approved.get("files") or {}).get(fmt) != (current.get("files") or {}).get(fmt):
            out.append(f"the {fmt} file differs from the approved one; review it and approve it again")
    if not out and approved.get("manifest_hash") != current.get("manifest_hash"):
        out.append("the release manifest differs from the approved one; approve the bundle again")
    return out


# ── Cross-format check, from the rendered bytes ──────────────────────

def _text_lines(fmt: str, blob: bytes) -> list:
    if fmt == "md":
        return [re.sub(r"^\s*[-*]\s+", "", ln) for ln in blob.decode("utf-8").splitlines()]
    if fmt == "html":
        return [_html.unescape(re.sub(r"<[^>]+>", "", m))
                for m in re.findall(r'<p class="register">(.*?)</p>', blob.decode("utf-8"), re.S)]
    if fmt == "docx":
        from docx import Document
        return [p.text for p in Document(io.BytesIO(blob)).paragraphs]
    if fmt == "pptx":
        from pptx import Presentation
        out = []
        for slide in Presentation(io.BytesIO(blob)).slides:
            for shape in slide.shapes:
                if getattr(shape, "has_text_frame", False) and shape.has_text_frame:
                    out.extend("".join(r.text for r in p.runs) for p in shape.text_frame.paragraphs)
        return out
    if fmt == "audit":
        return [s.get("line") or "" for s in json.loads(blob.decode("utf-8")).get("scenarios") or []]
    raise ValueError(f"unknown format {fmt}")


def extract_register(fmt: str, blob: bytes) -> dict:
    """{(topic, scenario): parsed line} read back from one rendered file.
    A reading aid for tests and tools; the cross-format check itself
    compares whole lines (cross_format_problems)."""
    out = {}
    for ln in _text_lines(fmt, blob):
        p = parse_line(ln)
        if p:
            out[_row_key(p["topic"], p["scenario"])] = p
    return out


#: A line that reads as a register line (state, then the counts label). Used
#: only to find register lines the publication does not hold; no field is
#: read from it.
_REGISTER_LIKE = re.compile(r" — .+: (?:" + "|".join(re.escape(w) for w in STATE_WORDS.values())
                            + r")\. (?:Evidence pack|Linked events): \d+ supporting")

# The formats that print each scenario's argument under its register line:
# all of them but the audit export, which holds the lines as data.
ARGUMENT_FORMATS = ("pptx", "html", "docx", "md")


def argument_heads(snap: dict) -> tuple:
    """The line heads ("<topic> — <scenario> · ") of the snapshot's own
    scenarios, as argument_lines writes them."""
    return tuple(sorted({f"{_norm(e.get('topic'))} — {_norm(e.get('scenario'))} · "
                         for e in (snap or {}).get("scenarios") or []}))


def read_argument_lines(fmt: str, blob: bytes, heads: tuple) -> list:
    """The argument lines read back from one rendered file: only lines that
    start with one of the snapshot's heads (argument_heads). A looser
    pattern also caught other lines with " — " and " · " in them, such as
    a black-swan card whose title holds a dash."""
    if not heads:
        return []
    return [n for n in (_norm(ln) for ln in _text_lines(fmt, blob)) if n.startswith(heads)]


def argument_problems(snap: dict, fmt: str, blob: bytes) -> list:
    """Argument lines the file leaves out, adds or changes. Every line must
    be there exactly, in the snapshot's order."""
    want = [_norm(ln) for e in (snap or {}).get("scenarios") or [] for ln in e.get("argument_lines") or []]
    got = read_argument_lines(fmt, blob, argument_heads(snap))
    if got == want:
        return []
    out = [f"{fmt}: the argument line {ln[:160]!r} is not printed" for ln in want if ln not in got]
    out += [f"{fmt}: the argument line {ln[:160]!r} is not in the publication" for ln in got if ln not in want]
    return out or [f"{fmt}: the argument lines are out of order"]


def register_problems(snap: dict, fmt: str, blob: bytes) -> list:
    """Register lines the file leaves out, changes or adds. Every format
    prints each scenario's ``line`` string as it is, so the check is that
    the exact line is there (spacing aside); a line for a scenario that
    differs, or a register line for a scenario the publication does not
    hold, is a problem."""
    lines = [_norm(ln) for ln in _text_lines(fmt, blob)]
    have = set(lines)
    want = {}
    for e in (snap or {}).get("scenarios") or []:
        want[_norm(e.get("line"))] = e
    out = []
    for line, e in want.items():
        if line in have:
            continue
        k = _row_key(e.get("topic"), e.get("scenario"))
        head = f"{_norm(e.get('topic'))} — {_norm(e.get('scenario'))}: "
        other = next((ln for ln in lines if ln.startswith(head)), None)
        if other is None:
            out.append(f"{fmt}: {k[0]} / {k[1]} is missing")
        else:
            out.append(f"{fmt}: {k[0]} / {k[1]} reads {other[:200]!r}; the publication says {line[:200]!r}")
    heads = tuple(f"{_norm(e.get('topic'))} — {_norm(e.get('scenario'))}: " for e in want.values())
    for ln in lines:
        if ln not in want and _REGISTER_LIKE.search(ln) and not ln.startswith(heads):
            out.append(f"{fmt}: the register line {ln[:200]!r} is not in the publication")
    return out


def cross_format_problems(snap: dict, files: dict) -> list:
    """Every scenario's register line, read back from each rendered file and
    compared with the snapshot as a whole line, and the argument lines of
    every format that prints them (ARGUMENT_FORMATS), in order. Any
    difference is a problem; the caller blocks on it. Tables and slides
    print the same values from publication_row, which tests check."""
    out = []
    for fmt in FORMATS:
        if fmt not in (files or {}):
            out.append(f"{fmt}: not rendered")
            continue
        try:
            out += register_problems(snap, fmt, files[fmt])
        except Exception as ex:
            out.append(f"{fmt}: could not be read back ({ex})")
            continue
        if fmt in ARGUMENT_FORMATS:
            try:
                out += argument_problems(snap, fmt, files[fmt])
            except Exception as ex:
                out.append(f"{fmt}: argument lines could not be read back ({ex})")
    return out
