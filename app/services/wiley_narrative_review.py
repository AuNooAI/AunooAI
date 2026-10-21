"""Reviewer gate and bounded repair for the Wiley bundle narrative.

The 16 Oct 2026 review found the narrative (ledes, tensions,
recommendations, next steps, themes, overview, letter) describing a state
the refreshed evidence no longer supported: a trend called "dominant" whose
ledger said Stable, a review of options described as a completed
separation, a 0.85-point net rate written as an "85-point jump". No stage
read the text against the ledger it was written from.

This module is the pattern in docs/AI_DESIGN_PATTERNS.md 6.9 applied to the
bundle: a deterministic preflight on dates and figures, a judge a tier above
the writers whose findings must quote the sentence they are about, and a
repair step that may change only the quoted sentences, at most twice.
"""
import json
import os
import logging
import re
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

MAX_ROUNDS = 2
_YEAR = re.compile(r"^(19|20)\d\d$")
# "2 October", "22 September 2026": the shared _DATE_WORDS pattern is
# month-first only, and the writers favour day-first (ninth review).
_DATE_DAY_FIRST = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(January|February|March|April|May|June|July|August|September|October|November|December|"
    r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec)\.?(?:,?\s+(\d{4}))?\b")


def _day_first_dates(sent: str) -> list:
    """(month, day, year|None) tuples for day-first dates in a sentence."""
    from app.services.daily_report_service import _MONTHS
    out = []
    for m in _DATE_DAY_FIRST.finditer(sent):
        mon = _MONTHS.get(m.group(2).lower().rstrip("."))
        if mon:
            out.append(((mon, int(m.group(1)), int(m.group(3)) if m.group(3) else None), m.start(), m.end()))
    return out


# ── Segments: every narrative field, with the path to write it back ────

def _segments(items: list, payload: dict, bundle_locked: Optional[list] = None) -> List[dict]:
    segs: List[dict] = []
    for a, _r, _p in items:
        topic = a.get("topic") or "—"
        aid = a.get("id")
        summ = a.get("summary") or {}
        tb = summ.get("topic_briefing") or {}
        for key in ("lede", "headline", "intelligence_view"):
            if isinstance(tb.get(key), str) and tb[key].strip():
                segs.append({"target": f"{topic}.briefing.{key}", "topic": topic, "kind": "topic",
                             "assessment_id": aid, "path": f"topic_briefing.{key}", "text": tb[key]})
        for i, t in enumerate(tb.get("tensions") or []):
            # The name prints as a bold heading on the briefing slide, so a
            # verdict there ("Credibility Crisis Holding Firm") is checked too.
            if isinstance(t, dict) and isinstance(t.get("name"), str) and t["name"].strip():
                segs.append({"target": f"{topic}.briefing.tensions[{i}].name", "topic": topic, "kind": "topic",
                             "assessment_id": aid, "path": f"topic_briefing.tensions[{i}].name", "text": t["name"]})
            if isinstance(t, dict) and isinstance(t.get("body"), str) and t["body"].strip():
                segs.append({"target": f"{topic}.briefing.tensions[{i}]", "topic": topic, "kind": "topic",
                             "assessment_id": aid, "path": f"topic_briefing.tensions[{i}].body", "text": t["body"]})
            # The short sentence the slide shows in place of a long body
            # (seventh review, 16 Oct 2026, F04): reviewed like the body.
            if isinstance(t, dict) and isinstance(t.get("display"), str) and t["display"].strip():
                segs.append({"target": f"{topic}.briefing.tensions[{i}].display", "topic": topic, "kind": "topic",
                             "assessment_id": aid, "path": f"topic_briefing.tensions[{i}].display", "text": t["display"],
                             "body": t.get("body") or "", "tension_idx": i})
        for i, r in enumerate(summ.get("strategic_recommendations") or []):
            if not isinstance(r, dict):
                continue
            for key in ("headline", "rationale"):
                if isinstance(r.get(key), str) and r[key].strip():
                    segs.append({"target": f"{topic}.recommendations[{i}].{key}", "topic": topic, "kind": "topic",
                                 "assessment_id": aid, "path": f"strategic_recommendations[{i}].{key}", "text": r[key]})
        for i, st in enumerate(summ.get("next_steps") or []):
            if isinstance(st, dict) and isinstance(st.get("action"), str) and st["action"].strip():
                segs.append({"target": f"{topic}.next_steps[{i}]", "topic": topic, "kind": "topic",
                             "assessment_id": aid, "path": f"next_steps[{i}].action", "text": st["action"]})
    for i, th in enumerate(payload.get("cross_cutting_themes") or []):
        if not isinstance(th, dict):
            continue
        for key in ("lead", "body"):
            if isinstance(th.get(key), str) and th[key].strip():
                segs.append({"target": f"cross_topic.cross_cutting_themes[{i}].{key}", "topic": None,
                             "kind": "bundle", "path": f"cross_cutting_themes[{i}].{key}", "text": th[key]})
    for i, dfw in enumerate(payload.get("executive_decision_framework") or []):
        if not isinstance(dfw, dict):
            continue
        for key in ("headline", "body"):
            if isinstance(dfw.get(key), str) and dfw[key].strip():
                segs.append({"target": f"decision_framework[{i}].{key}", "topic": None, "kind": "bundle",
                             "path": f"executive_decision_framework[{i}].{key}", "text": dfw[key]})
    # Per-scenario key signals and strategic imperatives are narrative too;
    # they print on the strategic-domain and scenario slides and had never
    # been reviewed (a market size called a "deal", 16 Oct 2026).
    for a, _r, _p in items:
        topic = a.get("topic") or "—"
        aid = a.get("id")
        for v in (a.get("scenario_verdicts") or []):
            syn = v.get("synthesis")
            if isinstance(syn, str):
                try:
                    syn = json.loads(syn)
                except Exception:
                    syn = None
            if not isinstance(syn, dict) or v.get("scenario_idx") is None:
                continue
            ta = v.get("top_articles") or {}
            if isinstance(ta, str):
                # Some rows hold top_articles as a JSON string.
                try:
                    ta = json.loads(ta)
                except ValueError:
                    ta = {}
            name = ((ta if isinstance(ta, dict) else {}).get("deck_info") or {}).get("deck_scenario_name") \
                or v.get("scenario_title") or "?"
            base = {"topic": topic, "kind": "verdict", "assessment_id": aid, "scenario_idx": v.get("scenario_idx"),
                    "scenario_name": name}
            for j, sig in enumerate(syn.get("key_signals") or []):
                if isinstance(sig, str) and sig.strip():
                    segs.append({**base, "target": f"{topic}.scenario[{name}].key_signals[{j}]",
                                 "path": f"key_signals[{j}]", "text": sig})
            imp = syn.get("strategic_imperative")
            if isinstance(imp, str) and imp.strip():
                segs.append({**base, "target": f"{topic}.scenario[{name}].imperative",
                             "path": "strategic_imperative", "text": imp})
    if isinstance(payload.get("strategic_overview"), str) and payload["strategic_overview"].strip():
        segs.append({"target": "strategic_overview", "topic": None, "kind": "bundle",
                     "path": "strategic_overview", "text": payload["strategic_overview"]})
    # The expert view (slide 4) was never reviewed; it said the administration
    # was "asserting veto authority" three weeks after the scheme was dropped
    # (sixth review, 16 Oct 2026, F02).
    if isinstance(payload.get("expert_commentary"), str) and payload["expert_commentary"].strip():
        segs.append({"target": "expert_commentary", "topic": None, "kind": "bundle",
                     "path": "expert_commentary", "text": payload["expert_commentary"]})
    letter = (payload.get("exec_summary") or {}).get("letter") if isinstance(payload.get("exec_summary"), dict) else None
    if isinstance(letter, str) and letter.strip():
        segs.append({"target": "exec_summary.letter", "topic": None, "kind": "bundle",
                     "path": "exec_summary.letter", "text": letter})
    _mark_locked(segs, items, bundle_locked)
    return segs


def _mark_locked(segs: List[dict], items: list, bundle_locked: Optional[list]) -> None:
    """Set seg["locked"] when a hand lock covers the segment's path. The
    repair never writes a locked segment; an error on one blocks the build
    instead (19 Oct 2026: the repair used to rewrite and unlock it)."""
    from app.services.wiley_bundle_supervisor import _is_locked
    topic_locks = {a.get("id"): list(a.get("summary_locked_keys") or []) for a, _r, _p in items}
    for s in segs:
        if s.get("kind") == "topic":
            s["locked"] = _is_locked(s["path"], topic_locks.get(s.get("assessment_id")) or [])
        elif s.get("kind") == "bundle":
            s["locked"] = _is_locked(s["path"], bundle_locked or [])
        else:
            s["locked"] = False


# ── Ledger: what the narrative may claim ───────────────────────────────

def _historical_events(cadence: Optional[str], period_label: Optional[str]) -> Dict[str, list]:
    """Rows the window audit moved out of the deck (event_state
    'historical'), per topic; the narrative must not present them as this
    period's developments.

    Raises when the query fails. facade.list_extracted_events returns []
    on an error, and an empty list here would let the repair save prose
    that presents out-of-window events as this period's (19 Oct 2026)."""
    if not cadence or not period_label:
        return {}
    from sqlalchemy import text as sa_text
    from app.database import get_database_instance
    rows = get_database_instance().facade._fetchall_with_rollback(sa_text(
        "SELECT * FROM extracted_events WHERE cadence = :c AND period_label = :p "
        "AND event_state = 'historical' ORDER BY event_date DESC NULLS LAST, id DESC"),
        {"c": cadence, "p": period_label}, operation_name="narrative review: historical events", mappings=True)
    out: Dict[str, list] = {}
    for r in rows or []:
        rd = dict(r)
        for k in ("event_date", "created_at", "updated_at"):
            if hasattr(rd.get(k), "isoformat"):
                rd[k] = rd[k].isoformat()
        out.setdefault(rd.get("topic"), []).append(rd)
    return out


def _grounding_fields(e: dict) -> dict:
    """How far an event row was checked against its source, as two fields
    the prompts read together.

    ``grounding`` is the raw mark (wiley_source_capture.grounding_of): an
    unmarked row is "summary_only", what an article summary reports; an
    unmarked row an analyst entered (origin "manual") is "analyst".

    ``premise_ok`` is the one field the judge, the repair and the writers
    rule on: True only when the prose may draw an inference from the event.
    It follows the assessment controller's rule (build_evidence_pack): a
    passage checked against the row's current wording, or an analyst's row,
    and in either case not held (excluded from the deck, held for review,
    or found contradicted or absent by the source check). A "passage" mark
    whose source check failed, or whose passage was stamped against older
    wording, keeps its raw mark and gets premise_ok False, so the prompts
    never read the raw mark as "checked" (19 Oct 2026 review)."""
    from app.services.wiley_event_extraction import event_text_hash
    from app.services.wiley_source_capture import PASSAGE_FAILS, grounding_of, is_citable
    ret = e.get("retrieval")
    if isinstance(ret, str):
        try:
            ret = json.loads(ret)
        except ValueError:
            ret = None
    ret = ret if isinstance(ret, dict) else {}
    g = grounding_of(ret, e.get("origin"))
    # Held as the controller holds a row (build_evidence_pack).
    sc = ret.get("source_check") if isinstance(ret.get("source_check"), dict) else {}
    held = (e.get("include_in_deck") is False or bool(e.get("requires_review"))
            or str(sc.get("verdict") or sc.get("relation") or "").lower() in PASSAGE_FAILS)
    # An analyst's row counts as a checked premise, as in the controller,
    # whether the mark is stored or comes from the row's origin.
    grounded = is_citable(ret, event_text_hash(e)) or g == "analyst"
    return {"grounding": g, "premise_ok": bool(grounded and not held)}


def _event_key(e: dict) -> tuple:
    return (str(e.get("actor") or "").lower(), str(e.get("action") or "").lower(),
            str(e.get("subject") or "").lower(), str(e.get("date") or e.get("event_date") or "")[:10])


def _ledger(items: list, events_by_topic: dict, historical_by_topic: Optional[dict] = None,
            coverage: Optional[dict] = None, actx: Optional[dict] = None) -> Dict[str, dict]:
    """The facts the narrative may rest on, per topic.

    This full ledger feeds the deterministic preflight, which checks prose
    counts against the evidence-state fields. With ``actx`` (the assessment
    context, wiley_bundle_supervisor._assessment_context) each scenario also
    carries its verified assessment. The judge and repair agents get
    ``_agent_ledger`` of it, without the status fields."""
    from app.services.wiley_bundle_supervisor import _scenario_assessment, _topic_data_payload
    from app.services.wiley_evidence_state import scenario_rows
    out: Dict[str, dict] = {}
    # The evidence state, baseline provenance and coverage of each scenario,
    # from the same projection the renderers use, so the review holds the
    # prose to the counts the slides print (17 Oct 2026).
    rows = {(r["topic"], str(r["scenario"]).lower()): r for r in scenario_rows(items, events_by_topic, coverage)}
    for a, _r, _p in items:
        topic = a.get("topic") or "—"
        evs = events_by_topic.get(topic) or []
        data = _topic_data_payload(a, named_events=evs, coverage=coverage)
        # Each scenario lists the events judged to bear on it, the rows its
        # evidence slide shows. A synthesis that credits a scenario with any
        # other event is substituting evidence (fifth review, 16 Oct 2026, F04).
        scen = [{k: s.get(k) for k in ("name", "status", "read", "n_confirm", "n_counter",
                                        "original_consensus_pct", "supports", "contradicts", "events")}
                for s in (data.get("scenarios") or [])]
        for sc in scen:
            r = rows.get((topic, str(sc.get("name") or "").lower()))
            if not r:
                continue
            sc.update({"status": r["label"], "state": r["state"], "read": r["text"],
                       "n_confirm": r["n_support"], "n_counter": r["n_challenge"],
                       "coverage_status": r["coverage_status"], "basis_kind": r["basis_kind"],
                       "basis_pct": r["basis_pct"]})
        if actx is not None:
            for sc in scen:
                sc["assessment"] = _scenario_assessment(actx, topic, str(sc.get("name") or ""))
        events = []
        for e in evs:
            mv, mu = e.get("magnitude_value"), e.get("magnitude_unit")
            events.append({
                "actor": e.get("actor"), "action": e.get("action"), "subject": e.get("subject"),
                "date": str(e.get("event_date") or "")[:10] or None,
                "magnitude": (f"{mv:g} {mu or ''}".strip() if isinstance(mv, (int, float)) else None),
                "state": e.get("event_state"),
                "date_basis": e.get("date_basis"),
                **_grounding_fields(e),
            })
        # The writer brief (_event_brief_for_writer) computes both marks from
        # the event's own row, so they are kept as they are. Only an event
        # with no premise_ok is looked up among the topic's rows. The key
        # ignores row id and magnitude, so when several rows share it the
        # least-checked one wins: a summary-only row is never promoted by a
        # checked twin (19 Oct 2026 review 6).
        by_key: Dict[tuple, list] = {}
        for ev in events:
            by_key.setdefault(_event_key(ev), []).append(ev)
        for sc in scen:
            for ev in (sc.get("events") or []):
                if not isinstance(ev, dict):
                    continue
                if "premise_ok" in ev:
                    ev.setdefault("grounding", "summary_only")
                    ev["premise_ok"] = ev.get("premise_ok") is True
                    continue
                hits = by_key.get(_event_key(ev)) or []
                if hits:
                    weakest = next((h for h in hits if not h["premise_ok"]), hits[0])
                    ev["grounding"] = weakest["grounding"]
                    ev["premise_ok"] = all(bool(h["premise_ok"]) for h in hits)
                else:
                    ev.setdefault("grounding", "summary_only")
                    ev["premise_ok"] = False
        eos = (a.get("summary") or {}).get("extreme_outlier_scenarios") or (a.get("summary") or {}).get("eos") or []
        # Events only: the writers get no article titles.
        out[topic] = {"scenarios": scen, "events": events,
                      "historical": [{"actor": h.get("actor"), "action": h.get("action"), "subject": h.get("subject"),
                                      "date": str(h.get("event_date") or "")[:10] or None, "edited_by": h.get("edited_by")}
                                     for h in (historical_by_topic or {}).get(topic, [])],
                      "tail_risks": [s.get("title") for s in eos if isinstance(s, dict) and s.get("title")]}
    return out


# Scenario fields the judge and repair agents never see: evidence-state
# labels and article tallies. The repair used to count tallies from
# ``status`` and the judge to hold prose to it; both now work from the
# verified assessment (M3 verifier round, 19 Oct 2026).
_AGENT_HIDDEN = ("status", "state", "read", "n_confirm", "n_counter", "supports", "contradicts",
                 "original_consensus_pct", "article_share_delta_pct")


# Events a model is sent beside prose it must check: every event the prose
# can be referring to (an actor name or a figure it shares), then the newest
# others up to the cap, with the number left out stated. 20 Oct 2026: a
# five-assessment topic's ledger ran to 733,000 tokens (3,063 events, five
# full limit lists) and claude-opus-5 refused the judge's and the reviewer's
# calls; the review then "did not run".
LEDGER_EVENTS_CAP = int(os.getenv("WILEY_LEDGER_EVENTS_CAP", "250"))
_FIGURE_RE = re.compile(r"\d[\d,.]{2,}")
_WORD_RE = re.compile(r"[A-Za-z][A-Za-z&.-]{2,}")


def _prose_keys(texts: List[str]) -> Tuple[set, str]:
    """(figures, the prose lowercased) for the mention check."""
    joined = " ".join(str(t or "") for t in texts or [])
    figs = {x.replace(",", "") for x in _FIGURE_RE.findall(joined)}
    return figs, " " + re.sub(r"\s+", " ", joined.lower()) + " "


def _event_mentioned(ev: dict, figs: set, prose: str) -> bool:
    """The prose names the event's actor (the whole name, not a word of it:
    "Quantum" alone would match most of a quantum topic's actors) or
    quotes a figure the event carries."""
    actor = re.sub(r"\s+", " ", str(ev.get("actor") or "").strip().lower())
    if len(actor) >= 3 and actor in prose:
        return True
    mag = str(ev.get("magnitude") or "")
    for x in _FIGURE_RE.findall(mag + " " + str(ev.get("subject") or "")):
        if x.replace(",", "") in figs:
            return True
    return False


def events_for_prose(events: List[dict], texts: List[str], cap: Optional[int] = None) -> Tuple[List[dict], int]:
    """``(events, omitted)``: the events the prose may refer to, then the
    newest others up to ``cap``; ``omitted`` says how many were left out."""
    cap = LEDGER_EVENTS_CAP if cap is None else int(cap)
    evs = [e for e in (events or []) if isinstance(e, dict)]
    if len(evs) <= cap:
        return evs, 0
    figs, prose = _prose_keys(texts)
    newest = lambda e: str(e.get("date") or "")  # noqa: E731
    keep = sorted((e for e in evs if _event_mentioned(e, figs, prose)), key=newest, reverse=True)
    seen = {id(e) for e in keep}
    rest = sorted((e for e in evs if id(e) not in seen), key=newest, reverse=True)
    # The cap holds whatever the prose names: a letter that names IBM
    # matches hundreds of rows on a quantum topic (20 Oct 2026, 1,565 of
    # 3,229), so the named ones come first, newest first, and the cap cuts.
    out = (keep + rest)[:cap]
    return out, len(evs) - len(out)


def _bounded_ledger(ledger: Dict[str, dict], texts: List[str]) -> Dict[str, dict]:
    """The agent ledger with each topic's and scenario's event list bounded
    for the prose in ``texts`` (events_for_prose), the count left out stated
    on the list's owner."""
    out: Dict[str, dict] = {}
    for topic, lt in (ledger or {}).items():
        lt2 = dict(lt)
        evs, omitted = events_for_prose(lt.get("events") or [], texts)
        lt2["events"] = evs
        if omitted:
            lt2["events_omitted"] = omitted
            lt2["events_note"] = (f"{omitted} of {len(lt.get('events') or [])} events are not listed: the ones the "
                                  "prose names or quotes a figure from are, then the newest")
        scen = []
        for sc in (lt.get("scenarios") or []):
            sc2 = dict(sc)
            sevs, som = events_for_prose(sc.get("events") or [], texts)
            sc2["events"] = sevs
            if som:
                sc2["events_omitted"] = som
            scen.append(sc2)
        lt2["scenarios"] = scen
        out[topic] = lt2
    return out


def _agent_ledger(ledger: Dict[str, dict]) -> Dict[str, dict]:
    """The ledger as the judge and repair agents get it: each scenario's
    name, events, coverage, forecast basis and verified assessment, with no
    status label or article tally.

    The assessment goes without its ``counts``. Those count the assessed
    pack, which includes events whose source was never checked, so they
    differ from the scenario's own event list; the preflight holds prose to
    that list (19 Oct 2026 review)."""
    out: Dict[str, dict] = {}
    for topic, lt in (ledger or {}).items():
        lt2 = dict(lt)
        scen = []
        for sc in (lt.get("scenarios") or []):
            sc2 = {k: v for k, v in sc.items() if k not in _AGENT_HIDDEN}
            if isinstance(sc2.get("assessment"), dict):
                sc2["assessment"] = {k: v for k, v in sc2["assessment"].items() if k != "counts"}
            scen.append(sc2)
        lt2["scenarios"] = scen
        out[topic] = lt2
    return out


def _argument_texts(sc: dict) -> List[str]:
    """The statements of a scenario's verified argument, and the reasons a
    blocked, missing or stale one gives: facts the prose may rest on."""
    a = sc.get("assessment") or {}
    out: List[str] = []
    for stmts in ((a.get("argument") or {}).values()):
        for st in (stmts or []):
            t = st.get("text") if isinstance(st, dict) else st
            if t:
                out.append(str(t))
    out.extend(str(r) for r in (a.get("reasons") or []) if r)
    return out


def _fmt_num(v) -> List[str]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return []
    # Every spelling a writer may use for the same value: -1.0 is quoted
    # as "1 point", "1.0 points" or "1.00"; 2.18 as "2.18" or "2.2".
    out = set()
    for v in (f, abs(f)):
        out.add(f"{v:g}")
        out.add(f"{v:.1f}")
        out.add(f"{v:.2f}")
        if v.is_integer():
            out.add(str(int(v)))
    return list(out)


def _facts(ledger_topics: List[dict], extra_numbers: List = ()) -> Tuple[set, set, str]:
    from app.services.daily_report_service import _dates_in, _numbers_in
    parts: List[str] = []
    nums: set = set()
    for lt in ledger_topics:
        for e in lt.get("events") or []:
            parts.append(" ".join(str(e.get(k) or "") for k in ("date", "actor", "action", "subject", "magnitude")))
        for s in lt.get("scenarios") or []:
            parts.append(str(s.get("name") or ""))
            # The verified argument is a source too: its statements and the
            # figures and dates in them (M3, 19 Oct 2026).
            parts.extend(_argument_texts(s))
            # basis_pct lets a writer quote a labelled AI estimate ("an AI
            # estimate of 65% at forecast time"); original_consensus_pct is
            # None unless the share was measured.
            for k in ("original_consensus_pct", "basis_pct", "n_confirm", "n_counter", "supports", "contradicts"):
                nums.update(_fmt_num(s.get(k)))
            # Both directions together: "three of the 13 linked events".
            if isinstance(s.get("n_confirm"), int) or isinstance(s.get("n_counter"), int):
                nums.update(_fmt_num((s.get("n_confirm") or 0) + (s.get("n_counter") or 0)))
        parts.extend(str(t) for t in (lt.get("tail_risks") or []))
    for v in extra_numbers:
        nums.update(_fmt_num(v))
    corpus = " ".join(parts)
    nums |= _numbers_in(corpus)
    return _dates_in(corpus), nums, corpus.lower()


# ── Deterministic preflight: dates, figures, and sweeping status claims ──

# The evidence states (wiley_evidence_state) as prose may name them. The old
# verdict words (holding, too early, in doubt...) are no longer statuses; the
# verdict gates below catch them.
_STATE_PHRASE = (r"supporting (?:observations? )?only|challenging (?:observations? )?only|"
                 r"(?:observations? )?(?:in )?both (?:ways|directions)|no observations?(?: collected)?")


def _state_of(phrase: str) -> Optional[str]:
    p = (phrase or "").lower()
    if p.startswith("supporting"):
        return "supporting"
    if p.startswith("challenging"):
        return "challenging"
    if "both" in p:
        return "both"
    if p.startswith("no observation"):
        return "none"
    return None


def _state_key(sc: dict) -> Optional[str]:
    if sc.get("state"):
        return str(sc["state"])
    return _state_of(str(sc.get("status") or ""))


_SWEEP = re.compile(r"\b(all|every|each|none of the|no)\s+(five|four|six|three|two|\d+)?\s*(of the\s+)?scenarios?\b[^.]{0,80}?"
                    r"\b(" + _STATE_PHRASE + r"|no (confirming|countering|supporting|challenging) (?:events|observations))",
                    re.I)


def _sweep_findings(seg: dict, scen: list) -> List[dict]:
    """'All five scenarios remain too early' when two ledgers say Holding
    (16 Oct 2026 round-four review, F02). A sweep over a topic's scenarios
    should match every scenario's status. These are warnings: reading what
    a sweep covers is meaning, which the judge owns (19 Oct 2026)."""
    from app.services.daily_report_service import _sentences
    out = []
    statuses = [_state_key(sc) or "" for sc in scen]
    if not statuses:
        return out
    for sent in _sentences(seg["text"]):
        m = _SWEEP.search(sent)
        if not m:
            continue
        word = m.group(4).lower()
        negated = m.group(1).lower().startswith("no")
        # "All scenarios have no challenging observations" is a claim about
        # one direction's count, not the evidence state "none".
        dm = re.match(r"no (confirming|countering|supporting|challenging)", word)
        if dm:
            key = "n_confirm" if dm.group(1) in ("confirming", "supporting") else "n_counter"
            bad = [sc for sc in scen if ((sc.get(key) or 0) == 0) == negated]
            if bad:
                have = ", ".join(f"{sc.get('name')}: {sc.get(key) or 0}" for sc in bad[:5])
                out.append({"target": seg["target"], "severity": "warning", "check": "contradiction",
                            "finding": f"The sentence sweeps every scenario as having {'some' if negated else 'no'} "
                                       f"{dm.group(1)} observations, but the ledger has {have}.",
                            "claim_text": sent, "source": "preflight",
                            "suggested_fix": "Name the scenarios the statement holds for, from the ledger counts."})
            continue
        claimed = _state_of(word)
        if word.startswith("no ") and not claimed:
            claimed = "none"
        if not claimed:
            continue
        mismatch = [st for st in statuses if (st == claimed) if negated] if negated else [st for st in statuses if st != claimed]
        if mismatch:
            out.append({"target": seg["target"], "severity": "warning", "check": "contradiction",
                        "finding": f"The sentence sweeps every scenario as '{claimed}' but the ledger statuses are {statuses}.",
                        "claim_text": sent, "source": "preflight",
                        "suggested_fix": "State the count that holds for each status, from the ledger."})
    return out


_NUM_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
              "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
              "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19, "twenty": 20, "a single": 1,
              "a dozen": 12, "dozen": 12}
_STATUS_ALT = _STATE_PHRASE
_COUNT = re.compile(r"\b(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|"
                    r"fifteen|sixteen|seventeen|eighteen|nineteen|twenty|a single)\s+"
                    r"(?:of\s+(?:the\s+)?(?:\d+|\w+)\s+)?(?:scenarios?\s+|trends?\s+|forecasts?\s+)?"
                    r"(?:(?:are|is|remain|remains|remaining|now|still|currently|already|rated|read|reading|as|have|has|had|with|show|shows|"
                    r"sit|sits|sitting|stand|stands|standing|that are|which are)\s+)*"
                    r"(" + _STATUS_ALT + r")\b", re.I)
_SILENCE = re.compile(r"\b(?:no|zero|without any|absent any)\s+(?:(named|confirming|countering|counter|judged|"
                      r"supporting|challenging|recorded|observed)\s+)?(?:events?|observations?)\b|\bleft no mark\b|\bevent silence\b|"
                      r"\bno activity\b|\bno (?:event )?record(?:ed)?\b|\bhas not registered\b|"
                      r"\bnot registered (?:a single|any) event", re.I)
_REMAINING = re.compile(r"\b(?:remaining|other|rest of the)\s+(?:\w+\s+)?scenarios\b", re.I)


def _status_counts(scen: list) -> Dict[str, int]:
    """Scenarios per evidence state (supporting / challenging / both / none)."""
    out: Dict[str, int] = {}
    for sc in scen:
        st = _state_key(sc)
        if st:
            out[st] = out.get(st, 0) + 1
    return out


def _count_findings(seg: dict, scen: list, per_topic: Optional[List[list]] = None) -> List[dict]:
    """'Two holding, three too early' must be the ledger's tally. The
    fifth review (16 Oct 2026, F03) found six topic syntheses whose counts
    matched no evidence slide; the judge had let every one through.
    A bundle-level sentence may count one topic's scenarios, so it passes
    when the figure matches the bundle tally or any one topic's."""
    from app.services.daily_report_service import _sentences
    out = []
    counts = _status_counts(scen)
    if not counts:
        return out
    alt = [_status_counts(s) for s in (per_topic or [])]
    for sent in _sentences(seg["text"]):
        for m in _COUNT.finditer(sent):
            raw = m.group(1).lower()
            n = int(raw) if raw.isdigit() else _NUM_WORDS.get(raw)
            st = _state_of(m.group(2))
            if n is None or n > 60 or not st:
                continue
            if any(c.get(st, 0) == n for c in alt):
                continue
            if counts.get(st, 0) != n:
                tally = ", ".join(f"{v} {k}" for k, v in counts.items())
                out.append({"target": seg["target"], "severity": "error", "check": "contradiction",
                            "finding": f"The sentence counts {n} scenario(s) as '{st}'; the ledger has {counts.get(st, 0)} ({tally}).",
                            "claim_text": sent, "source": "preflight",
                            "suggested_fix": f"Use the ledger tally: {tally}."})
                break
    return out


# Numbers as prose writes them, up to ninety-nine ("twenty-one", "35").
_UNIT_W = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
_TENS_W = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
_NUM = (r"(?:\d+|(?:" + "|".join(_TENS_W) + r")(?:[\s-](?:" + "|".join(_UNIT_W) + r"))?|"
        r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|eleven|twelve|ten|"
        + "|".join(_UNIT_W) + r"|zero|no|a single)")


def _num_val(raw: str) -> Optional[int]:
    r = (raw or "").lower().strip()
    if r.isdigit():
        return int(r)
    if r in ("zero", "no"):
        return 0
    parts = re.split(r"[\s-]+", r)
    if parts[0] in _TENS_W:
        return _TENS_W[parts[0]] + (_UNIT_W.index(parts[1]) + 1 if len(parts) > 1 and parts[1] in _UNIT_W else 0)
    return _NUM_WORDS.get(r)


# ── Claim gates (19 Oct 2026 review): exact checks only ────────────────
#
# Three checks block the build, locked prose included: a count of a named
# scenario's evidence in a fixed form that differs from the canonical count,
# a baseline written as a measured share of sources when it is not one, and
# a short fixed list of verdict, probability and retired-label wordings said
# of the forecast. Whether a sentence reads a milestone as the outcome, nets
# one direction against the other or draws a conclusion the evidence does
# not carry is a question of meaning; the judge and the assessment verifier
# answer it, not a phrase list.

_DIR_ADJ = r"(?:confirming|countering|counter|supporting|challenging|contradicting)"
_EV_NOUN = r"(?:events?|developments?|signals?|records?|observations?|data points?|pieces of evidence)"
# "ten confirming events", "3 supporting and 2 challenging observations".
_EVENT_COUNT = re.compile(r"\b(" + _NUM + r")\s+(" + _DIR_ADJ + r")(?:\s+" + _EV_NOUN + r"\b|s\b|-evidence\b|"
                          r"(?=\s+(?:and|or|versus|vs\.?|against|to)\s+" + _NUM + r"\s+" + _DIR_ADJ + r"\s+" + _EV_NOUN + r"\b))",
                          re.I)
# "ten events confirming the Credibility Crisis", "11 developments that support it".
_EVENT_COUNT_B = re.compile(r"\b(" + _NUM + r")[\s-]+(?:(?:named|judged|recorded|linked|distinct|separate|new)\s+)?"
                            + _EV_NOUN + r"\s+(?:(?:sequence|series|string|run|set)\s+)?(?:that\s+|which\s+)?"
                            r"(?:(?:have|has|were|are)\s+)?(?:been\s+)?"
                            r"(confirm(?:s|ing|ed)?|support(?:s|ing|ed)?|back(?:s|ing|ed)?|counter(?:s|ing|ed)?|"
                            r"challeng(?:e|es|ing|ed)|contradict(?:s|ing|ed)?|against)\b", re.I)
# "backed by ten events", "10 confirming, 2 challenging", "ten pieces of supporting evidence".
_EVENT_COUNT_BY = re.compile(r"\b(backed|supported|confirmed|borne out|challenged|countered|contradicted|undercut)\s+by\s+"
                             r"(?:a total of\s+|some\s+|just\s+|only\s+)?(" + _NUM + r")\s+(?:(?:named|judged|recorded|linked|"
                             r"distinct|separate|new|" + _DIR_ADJ[3:-1] + r")\s+)*" + _EV_NOUN + r"\b", re.I)
_EVENT_TALLY = re.compile(r"\b(" + _NUM + r")\s+(" + _DIR_ADJ + r")\s*(?:,|/|and|to|versus|vs\.?|against)\s*(" + _NUM + r")\s+("
                          + _DIR_ADJ + r")\b", re.I)
_EVENT_PIECES = re.compile(r"\b(" + _NUM + r")\s+(?:pieces?|items?|bits?)\s+of\s+(" + _DIR_ADJ + r")\s+evidence\b", re.I)
# "Two of the eleven supporting events": the first number is a part of the
# count, which is evidence-quality reasoning, not a count of its own.
_PARTITIVE_AFTER = re.compile(r"^\s+of\s+(?:the|these|those|its|their|them)\b", re.I)
# "Fifteen of the eleven supporting events", "two of the scenario's
# challenging observations": the part, read as a part below.
_EVENT_PART = re.compile(r"\b(" + _NUM + r")\s+of\s+(?:the|these|those|its|their)\b[^.;:]{0,120}?\b("
                         + _DIR_ADJ + r")\s+" + _EV_NOUN + r"\b", re.I)
# The whole after "of the": "eleven" in "two of the eleven supporting events".
_PARTITIVE_WHOLE = re.compile(r"^\s+(" + _NUM + r")\b", re.I)
# "two confirming events from IBM", "Two confirming events for the X come
# from IBM": a count of one source's share, not the scenario's total. It is
# evidence-quality reasoning and goes to the judge (review 6 recheck).
_SUBSET_AFTER = re.compile(
    r"^[^.;:,]{0,80}?\b(?:(?:come|comes|came|coming)\s+from\b|(?:from|by)\s+(?:the\s+|an?\s+)?"
    r"(?!(?:January|February|March|April|May|June|July|August|September|October|November|December|Q[1-4])\b)"
    r"[A-Z])")


class _Hit:
    """A count found by one of the patterns above, shaped like a match
    (group(1) is the number) so the checks below treat every form alike."""
    def __init__(self, num: str, start: int, end: int):
        self._num, self._start, self._end = num, start, end

    def group(self, i=0):
        return self._num

    def start(self):
        return self._start

    def end(self):
        return self._end


def _name_positions(low: str, sc: dict) -> List[int]:
    """Where a scenario is named in a lower-cased sentence (full name, or
    its first three or two words, as _names_scenario strict reads it)."""
    name = str(sc.get("name") or "").lower()
    keys = [name] if len(name) > 3 else []
    keys += [k for k in (" ".join(name.split()[:n]) for n in (3, 2)) if len(k) > 10]
    for k in keys:
        pos = [m.start() for m in re.finditer(re.escape(k), low)]
        if pos:
            return pos
    return []


_CLAUSE_BREAK = re.compile(r"[,;:]|\b(?:while|whereas|but|and)\b", re.I)


def _nearest_in_clause(low: str, at: int, end: int, named: list) -> list:
    """The scenario named nearest to a count, within the count's clause.
    "Quantum Advantage drew 11 confirming events, while the Credibility
    Crisis drew 3" holds the 11 to Quantum Advantage only."""
    starts = [0] + [m.end() for m in _CLAUSE_BREAK.finditer(low) if m.end() <= at]
    ends = [m.start() for m in _CLAUSE_BREAK.finditer(low) if m.start() >= end] + [len(low)]
    lo, hi = max(starts), min(ends)
    best = None
    for sc in named:
        for p in _name_positions(low, sc):
            if lo <= p < hi:
                d = abs(p - at)
                if best is None or d < best[0]:
                    best = (d, sc)
    return [best[1]] if best else named


def _dir_key(word: str) -> str:
    w = (word or "").lower()
    return "n_confirm" if w.startswith(("confirm", "support", "back", "borne", "favo", "point", "lin", "align")) else "n_counter"


def _own(scen: list, own_scenario: Optional[str]) -> Optional[dict]:
    name = str(own_scenario or "").lower()
    return next((sc for sc in scen if name and str(sc.get("name") or "").lower() == name), None)


def _pack_count(sc: dict, word: str) -> Optional[int]:
    """The verified assessment's pack count ("supporting" / "challenging"),
    or None when the scenario has none."""
    c = (sc.get("assessment") or {}).get("counts") if isinstance(sc.get("assessment"), dict) else None
    v = c.get(word) if isinstance(c, dict) else None
    return v if isinstance(v, int) and not isinstance(v, bool) else None


def _event_count_findings(seg: dict, scen: list, totals=(), own_scenario: Optional[str] = None) -> List[dict]:
    """A count of a named scenario's supporting or challenging evidence, in
    one of the fixed forms above, must be that scenario's canonical count
    ("drew 9 confirming events" when the ledger has eight, ninth review,
    16 Oct 2026). Only a sentence that names the scenario is held, or one
    in the scenario's own key signals and imperative (``own_scenario``).

    Not held: the part in "two of the eleven supporting events", and any
    other number in a sentence that also gives the canonical count, since
    those numbers are parts of it (evidence-quality reasoning). ``totals``
    is kept for callers; a topic total is not a directional count."""
    from app.services.daily_report_service import _sentences
    out = []
    if not scen:
        return out
    own = _own(scen, own_scenario)
    for sent in _sentences(seg["text"]):
        low = sent.lower()
        named = [sc for sc in scen if _names_scenario(low, sc, strict=True)]
        if not named and own:
            named = [own]
        if not named:
            continue
        hits = []
        for m in _EVENT_COUNT.finditer(sent):
            hits.append((m, _dir_key(m.group(2)), _nearest_in_clause(low, m.start(), m.end(), named)))
        for m in _EVENT_COUNT_B.finditer(sent):
            tail = low[m.end():m.end() + 160]
            after = [sc for sc in named if _names_scenario(tail, sc, strict=True)]
            # The scenario named first after the verb is the object of the count.
            if len(after) > 1:
                after = sorted(after, key=lambda sc: min(_name_positions(tail, sc) or [len(tail)]))[:1]
            hits.append((m, _dir_key(m.group(2)), after or named))
        for m in _EVENT_COUNT_BY.finditer(sent):
            hits.append((_Hit(m.group(2), m.start(2), m.end()), _dir_key(m.group(1)),
                         _nearest_in_clause(low, m.start(), m.end(), named)))
        for m in _EVENT_TALLY.finditer(sent):
            pool_n = _nearest_in_clause(low, m.start(), m.end(), named)
            hits.append((_Hit(m.group(1), m.start(1), m.end(2)), _dir_key(m.group(2)), pool_n))
            hits.append((_Hit(m.group(3), m.start(3), m.end(4)), _dir_key(m.group(4)), pool_n))
        for m in _EVENT_PIECES.finditer(sent):
            hits.append((_Hit(m.group(1), m.start(), m.end()), _dir_key(m.group(2)),
                         _nearest_in_clause(low, m.start(), m.end(), named)))
        for m in _EVENT_PART.finditer(sent):
            hits.append((_Hit(m.group(1), m.start(1), m.end(1)), _dir_key(m.group(2)),
                         _nearest_in_clause(low, m.start(), m.end(), named)))
        # The canonical counts this sentence states, per scenario and
        # direction: another number for the same scenario and direction is a
        # part of it. A wrong count for a different scenario is not.
        stated = {(sc.get("name"), key) for m, key, pool in hits for sc in pool
                  if (sc.get(key) or 0) == _num_val(m.group(1))}
        for m, key, pool in hits:
            n = _num_val(m.group(1))
            if n is None or n > 500:
                continue
            if any((sc.get(key) or 0) == n for sc in pool):
                continue
            num_end = m.start() + len(m.group(1)) if isinstance(m, _Hit) else m.end(1)
            part = _PARTITIVE_AFTER.match(sent[num_end:])
            if part:
                # "two of the eleven supporting events": a part, held only
                # to be no larger than the count, and any stated whole M to
                # be the count.
                whole = _PARTITIVE_WHOLE.match(sent[num_end + part.end():])
                m_val = _num_val(whole.group(1)) if whole else None
                if any(n <= (sc.get(key) or 0) and (m_val is None or m_val == (sc.get(key) or 0))
                       for sc in pool):
                    continue
            elif any((sc.get("name"), key) in stated for sc in pool):
                continue
            elif _SUBSET_AFTER.match(sent[m.end():]) and any(n <= (sc.get(key) or 0) for sc in pool):
                # One source's share of the count, no larger than it.
                continue
            word = "supporting" if key == "n_confirm" else "challenging"
            have = ", ".join(f"{sc.get('name')}: {sc.get(key) or 0}" for sc in pool[:5])
            # The assessed pack's own count (assessment.counts) is a second,
            # verified definition: it also holds events whose source was never
            # checked. Quoting it is not an invented number, so it warns.
            if any(_pack_count(sc, word) == n for sc in pool):
                out.append({"target": seg["target"], "severity": "warning", "check": "contradiction",
                            "finding": f"The sentence counts {n} {word} events, the assessed pack's count; the "
                                       f"scenario's event list has {have}.",
                            "claim_text": sent, "source": "preflight",
                            "suggested_fix": "Use the scenario's count from the ledger (n_confirm / n_counter)."})
                break
            out.append({"target": seg["target"], "severity": "error", "check": "contradiction",
                        "finding": f"The sentence counts {n} {word} events; the ledger has {have}.",
                        "claim_text": sent, "source": "preflight",
                        "suggested_fix": "Use the scenario's count from the ledger. A part of it is written "
                                         "'N of the M ...' with M the scenario's count."})
            break
    return out


# ── Measured share: a baseline written as a share of sources ─────────────

# "65% of sources expected...", "a 65% baseline consensus", "sources put
# the Credibility Crisis at 65%": wording that presents the baseline as a
# measured share of sources. A figure an event reports ("2% of articles
# contained fabricated citations") is left alone: only a share framed as
# expectation or consensus, or one equal to a named scenario's baseline,
# is held to the ledger (verifier probe, 18 Oct 2026).
_PCT_NUM = (r"(?:\d{1,3}(?:\.\d+)?|(?:" + "|".join(_TENS_W) + r")(?:[\s-](?:" + "|".join(_UNIT_W) + r"))?|"
            r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|eleven|twelve|ten|"
            + "|".join(_UNIT_W) + r")")
_PCT = r"(" + _PCT_NUM + r")\s*(?:%|per ?cent\b)"
_SHARE_OF = re.compile(
    r"\b" + _PCT + r"\s+of\s+(?:the\s+)?(?:\w+\s+){0,2}?"
    r"(?:sources|outlets|coverage|articles|commentators|experts|analysts|observers|reporting|press|media|respondents)\b", re.I)
# Always a consensus claim, whatever the sentence says around it.
_SHARE_CONSENSUS = re.compile(
    r"\b" + _PCT + r"\s+(?:(?:\w+[\s-]){0,2}?)(?:source[\s-]share|consensus)\b|"
    r"\b" + _PCT + r"\s+of\s+(?:the\s+)?consensus\b|"
    r"\bconsensus\s+(?:of|at|was|stood at|ran at|sat at|of around|around)\s+" + _PCT + r"|"
    r"\bconsensus\s*(?::|=|–|—|-|\bis\b|\bnow\b)\s*(?:about\s+|around\s+|roughly\s+|at\s+)?" + _PCT + r"|"
    r"\b(?:sources|outlets|commentators|experts|analysts|observers|the press|coverage|the media)\s+"
    r"(?:put|puts|placed|places|pegged|pegs|rated|rates|gave|give|saw|see|set|sets)\b[^.;]{0,80}?\bat\s+" + _PCT + r"|"
    r"\b" + _PCT + r"\s+(?:expected|anticipated|predicted|foresaw|believed|thought|saw|backed|favou?red)\b|"
    r"\b" + _PCT + r"\s+(?:of\s+)?(?:source|sources|media|press|analyst|expert|outlet)\s+"
    r"(?:support|backing|agreement|share|consensus)\b|"
    r"\b" + _PCT + r"\s+share\s+of\s+(?:the\s+)?(?:coverage|sources|articles|media|reporting|outlets|press)\b|"
    r"\b(?:sources|outlets|commentators|experts|analysts|observers|the press|coverage|the media|media)\s+"
    r"(?:were|was|are|is|stood|sat|ran)\s+(?:about\s+|around\s+|roughly\s+)?" + _PCT +
    r"\s+(?:behind|in favou?r|for|backing|supportive)\b|"
    r"\bconsensus\s+(?:put|puts|placed|places|pegged|pegs|set|sets|had|has|gave|gives|rated|rates)\b[^.;]{0,80}?"
    r"\bat\s+" + _PCT, re.I)
# "Two-thirds of sources expected X": a share in words, with no figure to
# compare. Held when the sentence names a scenario or frames itself as the
# forecast-time view.
_SHARE_WORDS = re.compile(
    r"\b(?:(?:two|three)[\s-]thirds|three[\s-]quarters|(?:a|one)[\s-](?:third|quarter)|half|"
    r"(?:a\s+)?(?:clear\s+|large\s+|slim\s+|narrow\s+|big\s+)?majority|most|the bulk|nearly all|almost all)\s+"
    r"(?:of\s+)?(?:the\s+)?(?:\w+\s+)?(?:sources|outlets|commentators|experts|analysts|observers|respondents|"
    r"coverage|articles)\b[^.;]{0,40}?\b(?:expect\w*|anticipat\w*|predict\w*|foresaw|believ\w*|backed|favou?red|"
    r"framed|saw)\b", re.I)
_SHARE_WORDS_FRAME = re.compile(r"\b(?:at forecast time|at the (?:start|outset)|baseline|consensus)\b", re.I)
# "Most sources (65%) expected X": a bracketed share, checked when the
# sentence frames it as expectation or consensus.
_SHARE_PAREN = re.compile(r"\(\s*(?:about\s+|around\s+|some\s+)?" + _PCT + r"\s*\)", re.I)
_SHARE_FRAMING = re.compile(
    r"\b(?:expect\w*|framed|framing|at forecast time|at the (?:start|outset)|consensus|baseline|"
    r"anticipat\w*|predict\w*|believ\w*|thought|saw (?:this|it) as|as likely|forecast(?:ing)? (?:it|that|this))\b", re.I)


def _pct_val(raw: str) -> Optional[float]:
    try:
        return float(raw)
    except (TypeError, ValueError):
        v = _num_val(raw)
        return float(v) if v is not None else None


# A clause ends at punctuation or a joining word. "2% of articles contained
# fabricated citations, more than expected": "expected" is in the next
# clause and does not frame the 2% (19 Oct 2026 review 6).
_SHARE_CLAUSE = re.compile(r"[,;:()—–]|\b(?:which|while|whereas|but|although|though|because)\b", re.I)
_FRAME_WORDS = 6


_ASIDE_WORDS = 6


def _clause_span(sent: str, start: int, end: int) -> Tuple[int, int]:
    """The share's clause. A short aside set off by a comma pair ("65% of
    sources, according to the baseline, anticipated X") belongs to it, so
    the span runs on past the aside (review 6 recheck)."""
    breaks = list(_SHARE_CLAUSE.finditer(sent))
    lo, hi = 0, len(sent)
    for m in breaks:
        if m.end() <= start:
            lo = m.end()
    after = [m for m in breaks if m.start() >= end]
    i = 0
    while i < len(after):
        m = after[i]
        nxt = after[i + 1] if i + 1 < len(after) else None
        if (m.group(0) == "," and nxt is not None and nxt.group(0) == ","
                and len(re.findall(r"\S+", sent[m.end():nxt.start()])) <= _ASIDE_WORDS
                and sent[nxt.end():].strip(" .")):
            i += 2
            continue
        hi = m.start()
        break
    return lo, hi


def _framed_near(sent: str, start: int, end: int, rx) -> bool:
    """A framing word in the same clause as the share, at most six words
    from it."""
    lo, hi = _clause_span(sent, start, end)
    for f in rx.finditer(sent, lo, hi):
        gap = sent[end:f.start()] if f.start() >= end else sent[f.end():start]
        if len(re.findall(r"\S+", gap)) <= _FRAME_WORDS:
            return True
    return False


def _measured_share_findings(seg: dict, scen: list) -> List[dict]:
    """A baseline is a measured share of sources only when the ledger says
    so (basis_kind measured_source_share). All 29 Q4 baselines were AI
    estimates printed as "N% of sources framed this as likely".

    A share is checked when a consensus or expectation word frames it in
    its own clause, or when it equals the baseline of a scenario named in
    that clause. A figure an event reports passes, even with "expected"
    elsewhere in the sentence (19 Oct 2026 review 6)."""
    from app.services.daily_report_service import _sentences
    out = []
    for sent in _sentences(seg["text"]):
        # A figure labelled as an estimate is the honest wording, not a share claim.
        if re.search(r"\b(?:AI|model|analyst)[- ]estimate", sent, re.I):
            continue
        low = sent.lower()
        named = [sc for sc in scen if _names_scenario(low, sc, strict=True)]
        pool = named or scen

        def named_in(lo: int, hi: int) -> list:
            # Full name in any case, or a title prefix as written in title
            # case: "logical qubits" is a source's subject, not our scenario.
            return [sc for sc in named if _names_forecast(sent[lo:hi], [sc.get("name")], None)]
        hits = list(_SHARE_CONSENSUS.finditer(sent))
        hits += [m for m in _SHARE_PAREN.finditer(sent) if _framed_near(sent, m.start(), m.end(), _SHARE_FRAMING)]
        for m in _SHARE_OF.finditer(sent):
            n = _pct_val(m.group(1))
            here = named_in(*_clause_span(sent, m.start(), m.end()))
            same_as_baseline = n is not None and any(
                isinstance(sc.get("basis_pct"), (int, float)) and abs(float(sc["basis_pct"]) - n) < 0.6 for sc in here)
            if _framed_near(sent, m.start(), m.end(), _SHARE_FRAMING) or same_as_baseline:
                hits.append(m)
        wm = _SHARE_WORDS.search(sent)
        # "Most analysts expected the Logical Qubit Transition": the share
        # words are about our scenario only when its name, or a baseline
        # word, is in their own clause. "Most analysts expect IBM to ship
        # ..., which bears on <scenario>" is a reported expectation.
        wspan = _clause_span(sent, wm.start(), wm.end()) if wm else (0, 0)
        if wm and (named_in(*wspan) or _SHARE_WORDS_FRAME.search(sent, *wspan)) and not any(
                sc.get("basis_kind") == "measured_source_share" for sc in pool):
            out.append({"target": seg["target"], "severity": "error", "check": "measured share",
                        "finding": f"The sentence presents '{wm.group(0)}' as a share of sources at forecast time; "
                                   "the ledger has no measured source share for it (the baselines are AI estimates).",
                        "claim_text": sent, "source": "preflight",
                        "suggested_fix": "Write the baseline as the scenario's basis_text gives it (an AI estimate at "
                                         "forecast time), not as a share of sources."})
            continue
        for m in hits:
            raw = next(g for g in m.groups() if g)
            n = _pct_val(raw)
            if n is None:
                continue
            ok = any(sc.get("basis_kind") == "measured_source_share" and isinstance(sc.get("basis_pct"), (int, float))
                     and abs(float(sc["basis_pct"]) - n) < 0.6 for sc in pool)
            if ok:
                continue
            out.append({"target": seg["target"], "severity": "error", "check": "measured share",
                        "finding": f"The sentence presents {raw}% as a measured share of sources or a consensus; "
                                   "the ledger has no measured source share with that value (the baselines are AI estimates).",
                        "claim_text": sent, "source": "preflight",
                        "suggested_fix": "Write the baseline as the scenario's basis_text gives it (an AI estimate at "
                                         "forecast time), not as a share of sources or a consensus. Leave figures "
                                         "that events report as they are."})
            break
    return out


# ── Banned wording: a short fixed list, said of the forecast ───────────
#
# The verdict words. A word here blocks only when the forecast is its
# subject ("the Credibility Crisis is holding", "the forecast is on track").
#
# This is the one list. The assessment controller's wording_problems calls
# banned_wording, so an argument and the prose are held to the same words,
# and the reported-speech exemption lives here too (reported_speech). The
# forms beyond the core were in locked Q4 2026 prose ("the trajectory is
# materialising", "the scenario holds with five confirming events", "the
# evidence is bearing it out"). A bare "holds" is not a verdict ("it holds
# eleven supporting observations"), so only "holds with / firm / true" count.
_VERDICT_CORE = r"holding|holds up|borne out|bears? out|vindicated|on track|playing out|in doubt|well[- ]supported"
_VERDICT_WORDS = (_VERDICT_CORE + r"|holds (?:with|firm|true)|bearing (?:it )?out|"
                  r"(?:has|have|had) (?:not )?materiali[sz]ed|(?:is|are|not) materiali[sz]ing")
# "Quantum Advantage was rated 70% likely": a probability, said of anything.
_PCT_LIKELY = re.compile(
    r"\b\d{1,3}\s*(?:%|per ?cent)\s+(?:likely|likelihood|probab\w*|chance|odds)\b|"
    r"\b(?:likelihood|probability|chance|odds) of\s+\d{1,3}\s*(?:%|per ?cent)", re.I)
# The retired status labels, used as a status: "two scenarios remain too
# early", "a holding status", "2 too early, 1 holding". Never "holding
# companies" or "cooling towers". A label word after a scenario name or the
# word "scenario" ("The Quantum Advantage scenario remains contested among
# vendors") is not here: that is often reasoning, and the judge's verdict
# check reads it (19 Oct 2026). A count of scenarios ("two scenarios remain
# ...") is held only for the words that have no plain-English reading.
_RETIRED = r"(?:holding|too early|unconfirmed|leaning|contested|in doubt|outlier[- ]confirming|strengthening|cooling)"
_RETIRED_STRICT = r"(?:holding|too early|in doubt|outlier[- ]confirming)"
_RETIRED_NOT = (r"(?![\s-]+(?:compan\w+|patterns?|periods?|tanks?|areas?|cells?|structures?|groups?|towers?|"
                r"systems?|elections?|claims?|ground|pens?|facilit\w+|costs?))")
_RETIRED_LABEL = re.compile(
    # A counted subject, with an optional aside between dashes or brackets:
    # "The two scenarios (A and B) remain too early".
    r"\b(?:" + _NUM + r")\s+(?:of\s+(?:the\s+)?(?:\w+\s+)?)?scenarios?\b"
    r"(?:\s*[—–(]\s*[^—–()]{1,160}?\s*[—–)])?\s*"
    r"(?:(?:are|is|remain|remains|remained|still|now|as|were|was|rated|read)\s+)*" + _RETIRED_STRICT + r"\b"
    + _RETIRED_NOT + r"|"
    r"\b" + _RETIRED + r"\s+(?:status|state|label|reading|rating|verdict)\b|"
    r"\b(?:status|state|label|reading|rating|verdict)\s+(?:of\s+|is\s+|was\s+|as\s+)*" + _RETIRED + r"\b", re.I)
# "2 too early, 1 holding": a tally of labels, two or more in one sentence.
_RETIRED_TALLY = re.compile(r"\b(?:" + _NUM + r")\s+" + _RETIRED + r"\b" + _RETIRED_NOT, re.I)

# Who the verdict is about: a masked scenario name or "the forecast".
_SUBJECT = r"(?:s{4,}|\b(?:the|this|that|its|our)\s+(?:forecast|scenario|prediction|outlook|thesis|trajector(?:y|ies))s?\b)"
_OWN_SUBJECT = r"(?:" + _SUBJECT + r"|\bit\b)"
# Only these words may stand between the subject and the verdict word.
# Modals count: "the scenario should be on track by Q2" is a verdict said
# ahead of time (19 Oct 2026 review 6).
_LINK = (r"(?:'s)?(?:\s+(?:scenario|forecast|trajectory|trend|is|are|was|were|remains?|remained|looks?|looked|appears?|seems?|has|have|"
         r"had|been|being|be|will|would|should|could|may|might|must|now|still|so|far|increasingly|clearly|largely|"
         r"broadly|not|already|firmly|well|currently|steadily)){0,5}\s+")
# "likely to need a second look" is about work, not whether the forecast is
# right: "likely to <verb>" counts only for outcome verbs.
_PROB_OUTCOME = (r"(?:happen|occur|materiali[sz]e|come (?:true|to pass)|be (?:right|correct|borne out|realised|realized)|"
                 r"prove (?:right|correct|true)|play out|succeed|hold|pan out)")
_PROB_WORD = (r"(?:(?:more|less|increasingly|highly)\s+)?(?:likely|unlikely|probable|improbable)\b"
              r"(?!\s+to\s+(?!" + _PROB_OUTCOME + r"\b)[a-z])")
# A trigger or a question, not a verdict: "once a vendor demonstrates X",
# "whether the scenario is on track", "Prepare a call when it is borne out".
# Any of these words earlier in the sentence lets the verdict word pass.
# "after" and "before" are plain time words, not triggers, so "After IBM's
# launch the scenario is on track" blocks (19 Oct 2026 review 3). "should"
# is a modal, not a trigger: "The scenario should be on track by Q2" blocks
# (review 6). "when" stays a trigger, so a past-tense verdict after it
# ("When IBM shipped X, the scenario was on track") is left to the judge.
# That is recorded as a 19 Oct 2026 lead decision in
# tests/test_wiley_narrative_gates.py (test_time_clause_is_left_to_the_judge);
# changing it needs the lead to reverse that decision.
_CONDITION = re.compile(r"\b(?:if|whether|once|until|unless|when)\b", re.I)
_REFUSAL = re.compile(r"(?:\b(?:neither|nor)\s+(?:[\w-]+\s+)?|\b(?:cannot|can't|could not|can not) be (?:\w+ or )?)$", re.I)


def _banned_patterns(subj: str) -> list:
    return [(re.compile(subj + _LINK + r"(" + _VERDICT_WORDS + r")\b", re.I), "verdict"),
            (re.compile(subj + _LINK + r"(" + _PROB_WORD + r")", re.I), "probability"),
            (_PCT_LIKELY, "probability")]


_BANNED = _banned_patterns(_SUBJECT)
_BANNED_OWN = _banned_patterns(_OWN_SUBJECT)


def _mask_names(sent: str, names: list, topics: Optional[list] = None) -> str:
    """Each scenario name (or its first three or two words) as S's, so a
    title ("Hybrid Models Gain Traction") is never read as wording and the
    patterns can name "a scenario" in one token. A topic name ("the patent
    cliff" for Patent Cliffs) is the forecast too."""
    out = sent
    keys = []
    for nm in names or []:
        nm = str(nm or "")
        if len(nm) > 3:
            keys.append(nm)
        keys += [k for k in (" ".join(nm.split()[:n]) for n in (3, 2)) if len(k) > 10]
    for t in topics or []:
        t = str(t or "")
        if len(t) > 3:
            keys += [t, re.sub(r"s$", "", t)]
    for k in sorted(set(keys), key=len, reverse=True):
        out = re.sub(re.escape(k), lambda m: "S" * len(m.group(0)), out, flags=re.I)
    return out


def _conditional(masked: str, at: int) -> bool:
    """The word sits in a condition, a trigger or a question (a condition
    word comes before it in the sentence), or the sentence refuses to judge
    ("neither borne out nor ...")."""
    before = masked[:at]
    return bool(_CONDITION.search(before) or _REFUSAL.search(before))


# A reporting verb marks a source's own statement ("Analysts said the
# roadmap is on track"). Such a sentence is checked only when it names our
# forecast: "the scenario", "this forecast", or a scenario or topic by its
# name ("Quantum Advantage is on track, analysts said" is a verdict on our
# forecast in a source's mouth; 19 Oct 2026 review). The exemption covers
# the verdict and probability phrases only: a probability in per cent and a
# retired status label are ours whoever is quoted. The controller's
# wording_problems calls banned_wording, so both callers give one answer.
# Verbs only: "at forecast time" and "the United States" are not speech.
_REPORTED = re.compile(r"\b(?:said|says|say|reported|reports|announced|announces|stated|(?<!united )states|told|wrote|"
                       r"writes|claimed|according to|predicted|predicts|expects|expected|estimated|estimates|"
                       r"noted|notes|argued|argues|forecasts|forecast that)\b", re.I)
_OURS = re.compile(r"\b(?:the|this|our) (?:[\w-]+ )?(?:forecast|scenario)s?\b", re.I)


def _names_forecast(sent: str, names: Optional[list], topics: Optional[list]) -> bool:
    """The sentence names one of our scenarios or topics: the full name or
    topic name in any case, or a title prefix ("Logical Qubit") only as
    written in title case. A lower-case "logical qubits" is a source's
    subject, not our forecast; the prefix masking for the plain check stays
    as it is."""
    for nm in names or []:
        nm = str(nm or "")
        if len(nm) > 3 and re.search(re.escape(nm), sent, re.I):
            return True
        for k in (" ".join(nm.split()[:n]) for n in (3, 2)):
            if len(k) > 10 and all(w[:1].isupper() for w in k.split()) and \
                    re.search(r"\b" + re.escape(k) + r"\b", sent):
                return True
    for t in topics or []:
        t = str(t or "")
        if len(t) > 3 and any(re.search(re.escape(x), sent, re.I) for x in {t, re.sub(r"s$", "", t)}):
            return True
    return False


# "Gartner put a 30% chance on ...": a source giving a figure.
_SOURCE_GAVE = re.compile(r"\b(?:put|puts|gave|gives|assigned|assigns|placed|places|pegged|pegs)\b", re.I)


# Subjects that are our own work, not an outside source: "The assessment
# puts a 70% chance", "This quarter's evidence gives a 60% chance".
_OUR_WORK_SUBJECT = re.compile(
    r"\b(?:we|our|us|assessments?|evidence|analys[ie]s|data|brief(?:ing)?s?|quarters?|ledger|models?|"
    r"scenarios?|forecasts?|pack|review|signals?|it|this|these)\b", re.I)
_SOURCE_NOUN = re.compile(
    r"\b(?:analysts?|experts?|sources?|surveys?|polls?|researchers?|economists?|investors?|markets?|"
    r"forecasters?|commentators?|observers?|bettors?|respondents?)\b", re.I)
_DETERMINERS = {"the", "this", "that", "these", "those", "a", "an", "its", "it", "their", "there", "some", "one"}


def _outside_source(subj: str) -> bool:
    """A subject that names an outside source: a capitalised name
    ("Gartner's model"), or else a source noun with none of our own words."""
    words = re.findall(r"[A-Za-z][\w&-]*", subj or "")
    if any(w[:1].isupper() and w.lower() not in _DETERMINERS and not _OUR_WORK_SUBJECT.fullmatch(w) for w in words):
        return True
    if _OUR_WORK_SUBJECT.search(subj or ""):
        return False
    return bool(_SOURCE_NOUN.search(subj or ""))


def _attributed(sent: str) -> bool:
    """A per-cent chance an outside source gave: the subject of the verb
    ("Gartner put", "analysts said") or the name after "according to" is a
    source. "The assessment puts a 70% chance" and "The evidence gives a
    60% chance" are ours (review 6 recheck)."""
    sent = sent or ""
    # "We put a 70% chance on it" is ours, not a source's.
    if re.search(r"\b(?:we|our|us)\b", sent, re.I):
        return False
    for rx in (_REPORTED, _SOURCE_GAVE):
        for m in rx.finditer(sent):
            if m.group(0).lower() == "according to":
                subj = " ".join(re.findall(r"\S+", sent[m.end():].split(",")[0])[:5])
            else:
                head = re.split(r"[,;:()]", sent[:m.start()])[-1]
                subj = " ".join(re.findall(r"\S+", head)[-5:])
            if _outside_source(subj):
                return True
    return False


def reported_speech(sent: str, scenario_names: Optional[list] = None, topics: Optional[list] = None) -> bool:
    """True for a source's reported statement that does not name our
    forecast, outright or by a scenario or topic name."""
    if not _REPORTED.search(sent or "") or _OURS.search(sent or ""):
        return False
    return not _names_forecast(sent, scenario_names, topics)


def banned_wording(sent: str, scenario_names: list, own: bool = False, topics: Optional[list] = None) -> List[str]:
    """Why a sentence breaks the fixed wording list, or []: a verdict word
    or a probability said of the forecast, a probability in per cent, or a
    retired status label. ``own`` is set for a scenario's own key signals
    and imperative, where "it" is the scenario. The assessment controller
    calls this too, so the two places agree."""
    if not sent:
        return []
    masked = _mask_names(sent, scenario_names, topics)
    reported = reported_speech(sent, scenario_names, topics)
    names_ours = bool(_OURS.search(sent)) or _names_forecast(sent, scenario_names, topics)
    out: List[str] = []
    for rx, kind in _BANNED_OWN if own else _BANNED:
        # A source's own verdict on something other than our forecast is
        # reported, not ours. A per-cent probability (_PCT_LIKELY) is never
        # exempt.
        if reported and rx is not _PCT_LIKELY:
            continue
        # A per-cent chance a named source gave ("Gartner put a 30% chance
        # on a quantum winter") is that source's figure, unless the sentence
        # names our forecast (review 6). Unattributed, it is ours.
        if rx is _PCT_LIKELY and _attributed(sent) and not names_ours:
            continue
        m = next((m for m in rx.finditer(masked) if not _conditional(masked, m.start())), None)
        if m:
            out.append(f"{kind} ('{sent[m.start():m.end()]}')")
    m = _RETIRED_LABEL.search(masked)
    if m:
        out.append(f"retired status label ('{sent[m.start():m.end()]}')")
    elif len(_RETIRED_TALLY.findall(masked)) >= 2:
        out.append(f"retired status label ('{_RETIRED_TALLY.search(masked).group(0)}')")
    return out


def _banned_word_findings(seg: dict, scen: list, own_scenario: Optional[str] = None,
                          topics: Optional[list] = None) -> List[dict]:
    """The fixed wording list (banned_wording) over every sentence of a
    segment. A count is not a verdict and the baselines are AI estimates, so
    the brief says neither that a forecast is right nor how likely it is."""
    from app.services.daily_report_service import _sentences
    names = [sc.get("name") for sc in scen if sc.get("name")]
    if topics is None:
        topics = [seg.get("topic")] if seg.get("topic") else []
    out = []
    for sent in _sentences(seg["text"]):
        why = banned_wording(sent, names, own=bool(own_scenario), topics=topics)
        if why:
            out.append({"target": seg["target"], "severity": "error", "check": "count verdict",
                        "finding": "The sentence uses banned wording about the forecast: " + "; ".join(why) + ".",
                        "claim_text": sent, "source": "preflight",
                        "suggested_fix": "Say what was observed in each direction and how far the search ran; "
                                         "do not say whether the forecast is right or how likely it is."})
    return out


def _silence_findings(seg: dict, scen: list) -> List[dict]:
    """'No events' about a scenario whose ledger lists them, a headline
    saying the topic has no events when three ledgers carry one each, or
    'the remaining scenarios left no mark' when only one is Too early
    (fifth review, F03, slides 74 and 87).

    Only the exact form blocks: a named scenario said to have "no" or
    "zero" confirming or countering events or observations when its
    canonical count in that direction is not zero. The rest ("no record of
    an independent demonstration", a headline, "the remaining scenarios")
    is often evidence-quality reasoning, so it is a warning and the judge
    reads it (19 Oct 2026)."""
    from app.services.daily_report_service import _sentences
    out = []
    if not scen:
        return out
    with_events = [sc for sc in scen if (sc.get("n_confirm") or 0) + (sc.get("n_counter") or 0) > 0]
    without = [sc for sc in scen if sc not in with_events]
    is_headline = seg["target"].endswith(".headline")
    for sent in _sentences(seg["text"]):
        m = _SILENCE.search(sent)
        if not m:
            continue
        # "no countering events" is about one direction: wrong only when the
        # scenario has countering events; "no confirming events" likewise.
        qual = (m.group(1) or "").lower()
        if qual in ("countering", "counter", "challenging"):
            def _has(sc): return (sc.get("n_counter") or 0) > 0
        elif qual in ("confirming", "supporting"):
            def _has(sc): return (sc.get("n_confirm") or 0) > 0
        else:
            def _has(sc): return sc in with_events
        low = sent.lower()
        named = [sc for sc in scen if len(str(sc.get("name") or "")) > 3 and str(sc.get("name")).lower() in low]
        bad = [sc for sc in named if _has(sc)]
        if qual and not named:
            continue
        why = None
        if bad:
            why = "; ".join(f"'{sc.get('name')}' has {sc.get('n_confirm')} confirming and {sc.get('n_counter')} countering events" for sc in bad)
        elif not named and is_headline and with_events:
            why = f"{len(with_events)} of {len(scen)} scenarios have judged events"
        elif not named and _REMAINING.search(sent) and len(without) < 2:
            why = f"only {len(without)} scenario is without events ({', '.join(sc.get('name') or '?' for sc in without) or 'none'})"
        exact = bool(bad) and qual in ("countering", "counter", "challenging", "confirming", "supporting") \
            and m.group(0).lower().split()[0] in ("no", "zero")
        if why:
            out.append({"target": seg["target"], "severity": "error" if exact else "warning", "check": "contradiction",
                        "finding": f"The sentence says there are no events, but {why}.",
                        "claim_text": sent, "source": "preflight",
                        "suggested_fix": "Name the scenarios with no observations collected, and only those."})
            if exact:
                _claim(out[-1:])
    return out


_SIGNAL_STOP = {"with", "from", "that", "this", "into", "over", "under", "after", "before", "their", "will",
                "have", "been", "more", "than", "when", "where", "which", "what", "about", "across", "through",
                "launch", "launches", "launched", "announce", "announces", "announced", "report", "reports",
                "reported", "new", "major", "first", "signal", "signals", "watch", "quantum", "research",
                "funding", "federal", "open", "science", "publishing", "model", "models", "data", "policy"}


def _trigger_texts(sc: Optional[dict]) -> List[str]:
    """The text and the observable of each trigger in a scenario's verified
    argument (absent for a blocked, missing or stale assessment)."""
    arg = ((sc or {}).get("assessment") or {}).get("argument") or {}
    out = []
    for t in arg.get("triggers") or []:
        if isinstance(t, dict):
            out += [str(t[k]) for k in ("text", "observable") if t.get(k)]
        elif t:
            out.append(str(t))
    return out


# Word-overlap and speech-verb heuristics: warnings for the judge, never a
# block on their own (lead decision 19 Oct: only exact checks block).
def _signal_findings(seg: dict, scen: list, topic_events: list) -> List[dict]:
    """A key signal names an event from the scenario's ledger, or is marked
    'Watch:' as something to look for. An unnamed 'regional biosimilar
    manufacturing hub' presented as a signal is a claim with no event behind
    it (fifth review, F07)."""
    text = (seg.get("text") or "").strip()
    if text.lower().startswith("watch"):
        return []
    words = {w for w in _WORD.findall(text.lower()) if len(w) > 3 and w not in _SIGNAL_STOP}
    nums = set(re.findall(r"\d[\d.,]*", text))
    if not words:
        return []
    name = str(seg.get("scenario_name") or "").lower()
    own = next((sc for sc in scen if str(sc.get("name") or "").lower() == name), None)
    # The recs prompt makes a ready scenario's key signals its argument's
    # triggers; a signal that restates one is grounded in the verified
    # argument (19 Oct 2026 review). Stems, so "vendors" matches "vendor".
    stems = {_stem(w) for w in words}
    for t in _trigger_texts(own):
        tstems = {_stem(w) for w in _WORD.findall(t.lower()) if len(w) > 3 and w not in _SIGNAL_STOP}
        if tstems and len(stems & tstems) >= max(2, -(-3 * min(len(stems), len(tstems)) // 5)):
            return []
    pools = [("scenario", (own or {}).get("events") or []), ("topic", topic_events or [])]
    for label, evs in pools:
        for e in evs:
            etext = " ".join(str(e.get(k) or "") for k in ("actor", "action", "subject", "magnitude")).lower()
            etoks = set(_WORD.findall(etext))
            if len(words & etoks) >= 2 or (nums and nums & set(re.findall(r"\d[\d.,]*", etext)) and words & etoks):
                return []
    return [{"target": seg["target"], "severity": "warning", "check": "unsupported",
             "finding": "The key signal names no event in this scenario's ledger (or the topic's), restates none of its "
                        "argument's triggers, and is not marked as a watch item.",
             "claim_text": text, "source": "preflight",
             "suggested_fix": "Restate one of the scenario's argument triggers, name an event from this scenario's "
                              "`events` (actor and what it did), or start the phrase with 'Watch:' so it reads as "
                              "something to look for rather than something observed."}]


_SPEECH = re.compile(r"\b(report(?:ed|s|ing)?|disclos(?:ed|es|ure)|apologi[sz]ed|apology|announc(?:ed|es|ement)|"
                     r"warn(?:ed|s|ing)|confirm(?:ed|s)|publish(?:ed|es)|said|stated|according to|coverage|described|"
                     r"found|issued|wrote|revealed|admitted|backtracked|clarified)\b", re.I)
_SPEECH_ACT = re.compile(r"^\s*(apologi[sz]ed|disclosed|reported|announced|warned|confirmed|published|said|found|"
                         r"issued|stated|revealed|admitted|backtracked|clarified)\b", re.I)


def _date_basis_findings(seg: dict, events: list) -> List[dict]:
    """A date the ledger holds as an article date, or as the date of a
    statement (an apology, a disclosure), is written as the date the
    development happened: "agents accessed Medicare on 29 September" for an
    apology that day about a June hack; "NIH terminated grants on 28
    September" for a report of that date (sixth review, 16 Oct 2026, F01)."""
    from app.services.daily_report_service import _sentences, _dates_in, _date_matches
    by_date: Dict[tuple, list] = {}
    for e in events or []:
        d = str(e.get("date") or "")[:10]
        if len(d) == 10 and d[4] == "-":
            try:
                by_date.setdefault((int(d[5:7]), int(d[8:10]), int(d[:4])), []).append(e)
            except ValueError:
                continue
    from app.services.daily_report_service import _DATE_WORDS, _DATE_ISO, _MONTHS
    out = []
    for sent in _sentences(seg["text"]):
        # The speech verb must sit in the clause that carries the date, not
        # anywhere in the sentence: "agents accessed Medicare on 29 September
        # ..., prompting the company to apologise" passed on "apologise".
        located = []
        for m in _DATE_WORDS.finditer(sent):
            mon = _MONTHS.get(m.group(1).lower().rstrip("."))
            if mon:
                located.append(((mon, int(m.group(2)), int(m.group(3)) if m.group(3) else None), m.start(), m.end()))
        for m in _DATE_ISO.finditer(sent):
            located.append(((int(m.group(2)), int(m.group(3)), int(m.group(1))), m.start(), m.end()))
        located.extend(_day_first_dates(sent))
        for d, s0, s1 in located:
            # The clause that carries the date, from its last boundary (a
            # comma, a semicolon, "and", "while") to 25 characters after
            # the date: "the White House announced plans on 26 September …,
            # and NIH terminated grants on 28 September" must not pass on
            # the earlier clause's "announced" (eighth review, 16 Oct 2026).
            before = sent[:s0]
            cut = max(before.rfind(", "), before.rfind("; "), before.rfind(" and "), before.rfind(" while "),
                      before.rfind(": "))
            window = sent[max(0, cut + 1 if cut >= 0 else 0):min(len(sent), s1 + 25)]
            if _SPEECH.search(window):
                continue
            matches = [e for key, evs in by_date.items() if _date_matches(d, [key]) for e in evs]
            if not matches:
                continue
            # Several events can share a date; keep the ones the sentence is
            # about (actor or subject words in the sentence), or an unrelated
            # launch on the same day lets "agents accessed Medicare on 29
            # September" through (round nine, 16 Oct 2026).
            if len(matches) > 1:
                swords = set(_WORD.findall(sent.lower()))
                # The event the sentence is about: first by actor (initials
                # count), then by subject words. Subject words alone let
                # Newsom's "California Foundation for Science and Health
                # Research" stand in for NSF's withholding on the same day
                # (ninth review, 16 Oct 2026).
                # Actors are matched in the date's own clause: a sentence
                # that names NIH in its second clause must not let an NIH
                # event stand in for NSF's in the first (17 Oct 2026).
                clause = _clause_of(sent, s0)
                sent_toks = ({_norm_tok(w) for w in _WORD.findall(clause.lower())}
                             | {_norm_tok(w) for w in re.findall(r"[A-Za-z][A-Za-z'’&-]+", clause)})
                def _by_actor(e):
                    return bool(_actor_tokens(e) & sent_toks)
                def _by_subject(e):
                    s_ = {w for w in _WORD.findall(str(e.get("subject") or "").lower()) if len(w) > 3}
                    return len(s_ & swords) >= 2
                narrowed = [e for e in matches if _by_actor(e)] or [e for e in matches if _by_subject(e)]
                if narrowed:
                    matches = narrowed
            label = f"{d[1]} {['','January','February','March','April','May','June','July','August','September','October','November','December'][d[0]]}"
            if all(str(e.get("date_basis") or "") == "article" for e in matches):
                out.append({"target": seg["target"], "severity": "warning", "check": "date",
                            "finding": f"{label} is the article date of every ledger event carrying it (reported, not occurred); the sentence dates the development itself.",
                            "claim_text": sent, "source": "preflight",
                            "suggested_fix": f"Write 'reported on {label}' or attach the date to the reporting, not to the development."})
                break
            if all(_SPEECH_ACT.search(str(e.get("action") or "")) for e in matches):
                acts = sorted({str(e.get("action")).split()[0].lower() for e in matches})
                out.append({"target": seg["target"], "severity": "warning", "check": "date",
                            "finding": f"On {label} the ledger's event is a statement ({', '.join(acts)}), not the development it describes; the sentence dates the development.",
                            "claim_text": sent, "source": "preflight",
                            "suggested_fix": f"Date the statement: '<actor> {acts[0]} on {label} that …', and leave the underlying development undated unless the ledger dates it."})
                break
    return out


_NAME_GENERIC = {"models", "model", "systems", "system", "networks", "network", "research", "traditional",
                 "practical", "applications", "transition", "transformation", "markets", "market", "drives",
                 "emerges", "emerging", "persists", "mandates", "replace", "challenge", "unlocks", "disrupt",
                 "disrupting", "reshapes", "reaching", "limits", "fragmenting", "control", "authority",
                 "leadership", "innovation", "bodies", "clusters", "fill", "void", "governance"}


def _name_tokens(name: str) -> list:
    """The first two distinctive words of a scenario name, spelling
    normalised (decentralised = decentralized)."""
    toks = [_norm_tok(w) for w in re.findall(r"[A-Za-z][A-Za-z-]+", str(name or ""))]
    toks = [t for t in toks if len(t) >= 5 and t not in _NAME_GENERIC]
    return toks[:2]


def _norm_tok(w: str) -> str:
    w = w.lower().replace("’", "'")
    w = re.sub(r"'s$", "", w)
    w = w.replace("isation", "ization").replace("ised", "ized").replace("ise", "ize").replace("ising", "izing")
    return w


def _names_scenario(sent_low: str, sc: dict, strict: bool = False) -> bool:
    """``strict`` takes the full name or its first two or three words only;
    the two-token match ("biosimilar … partnership") read "Samsung expanded
    its partnership for six biosimilar candidates" as naming Biosimilar
    Partnership Models and held a nine-event count to it (16 Oct 2026)."""
    name = str(sc.get("name") or "").lower()
    if len(name) > 3 and name in sent_low:
        return True
    shorts = [" ".join(name.split()[:k]) for k in (3, 2)]
    if any(len(s) > 10 and s in sent_low for s in shorts):
        return True
    if strict:
        return False
    toks = _name_tokens(sc.get("name"))
    if len(toks) == 2:
        norm = " ".join(_norm_tok(w) for w in re.findall(r"[A-Za-z][A-Za-z'’-]+", sent_low))
        p1, p2 = norm.find(toks[0]), norm.find(toks[1])
        if p1 >= 0 and p2 >= 0 and abs(p1 - p2) <= 50:
            return True
    return False


# ── Seventh review (16 Oct 2026): who did it, where, and what kind ─────

_TOK_STOP = {"the", "and", "for", "with", "its", "from", "that", "this", "into", "their", "through", "than",
             "model", "models", "agent", "agents", "system", "systems", "government", "website", "websites",
             "online", "data", "research", "report", "reported", "disclosed", "announced", "said", "about",
             "after", "over", "under", "while", "which", "where", "when", "have", "been", "were", "will",
             "also", "more", "most", "other", "such", "these", "those", "between", "across", "against",
             "including", "within", "quarter", "period", "event", "events", "company", "companies", "platform",
             "platforms", "service", "services", "national", "federal", "state", "public", "global", "new",
             "first", "united", "states", "university", "institute", "group", "based", "using", "used", "use",
             "would", "could", "should", "scenario", "scenarios", "topic", "activity", "development",
             "developments", "signals", "signal", "million", "billion", "fund", "funding", "funds", "funded",
             "percent", "total", "programme", "program", "initiative", "project", "projects"}
_GENERIC_ACTOR = {"administration", "government", "researchers", "university", "foundation", "agencies",
                  "agency", "office", "house", "white", "department", "national", "medicine", "group", "company",
                  "consortium", "publishers", "publisher", "unnamed", "coalition", "officials", "ministry",
                  "council", "institute", "committee", "authority", "court", "state", "federal", "trump"}


def _stem(w: str) -> str:
    w = _norm_tok(w)
    for suf in ("ing", "ed", "es", "s"):
        if len(w) > 4 and w.endswith(suf):
            w = w[: -len(suf)]
            break
    if len(w) > 3 and w[-1] == w[-2]:
        w = w[:-1]
    return w


def _content_tokens(text: str) -> set:
    return {_stem(w) for w in re.findall(r"[A-Za-z][A-Za-z'’-]+", str(text or ""))
            if len(w) >= 4 and w.lower() not in _TOK_STOP}


def _event_text(e: dict) -> str:
    return " ".join(str(e.get(k) or "") for k in ("actor", "action", "subject", "magnitude"))


def _actor_tokens(e: dict) -> set:
    """Words that name the actor: four letters or more, or an acronym of
    three ("NIH"), minus generic words."""
    actor = str(e.get("actor") or "")
    toks = {_norm_tok(w) for w in re.findall(r"[A-Za-z][A-Za-z'’&-]+", actor)
            if (len(w) >= 4 or (len(w) == 3 and w.isupper())) and w.lower() not in _GENERIC_ACTOR}
    # Initials of the capitalised words ("National Science Foundation" is
    # written NSF in the narrative).
    caps = [w for w in re.findall(r"[A-Za-z][A-Za-z'’&-]+", actor.split("(")[0]) if w[0].isupper()]
    if len(caps) >= 3:
        toks.add("".join(w[0].lower() for w in caps))
    return toks


_CLAUSE_SPLIT = re.compile(r"[,;:]\s+|\s+(?:yet|while|but|whereas|and)\s+")


def _clause_of(sent: str, pos: int, splitter=None) -> str:
    """The clause of ``sent`` that contains character ``pos``."""
    start = 0
    for m in (splitter or _CLAUSE_SPLIT).finditer(sent):
        if m.start() > pos:
            return sent[start:m.start()]
        start = m.end()
    return sent[start:]


_LENGTH_CAPS = {"cross_cutting_themes": (3, 380), "strategic_overview": (7, 1150), "executive_decision_framework": (5, 720)}


def _length_findings(seg: dict) -> List[dict]:
    """A theme body that runs to five long sentences is shrunk to tiny type
    and cut mid-sentence on the slide (eighth review, F4). The slide shows
    at most three complete sentences per theme."""
    from app.services.daily_report_service import _sentences
    path = seg.get("path") or ""
    key = next((k for k in _LENGTH_CAPS if path.startswith(k) and (path.endswith(".body") or path == k)), None)
    if not key:
        return []
    max_sent, max_chars = _LENGTH_CAPS[key]
    sents = [s for s in _sentences(seg["text"]) if s.strip()]
    n_chars = len(seg["text"].strip())
    if len(sents) <= max_sent and n_chars <= max_chars:
        return []
    return [{"target": seg["target"], "severity": "error", "check": "length",
             "finding": (f"The text runs to {len(sents)} sentences and {n_chars} characters; the slide shows at most "
                         f"{max_sent} complete sentences (about {max_chars} characters) and cannot cut mid-sentence."),
             "claim_text": seg["text"].strip(), "source": "preflight",
             "suggested_fix": f"Rewrite as at most {max_sent} complete sentences carrying the throughline and its two or "
                              "three named developments; the notes carry the evidence."}]


# ── Tenth review (17 Oct 2026): geography ─────────────────────────────

_GEO_FRAME = re.compile(r"\b(Internationally|international(?:ly)?\b[^.]{0,40}\b(?:examples|developments|signals|evidence)|"
                        r"non-U\.?S\.?|outside the (?:U\.?S\.?|United States)|overseas|abroad|"
                        r"(?:in|across) (?:Europe|Asia|China|the EU|the UK))", re.I)
_GEO_CACHE: Dict[str, dict] = {}


async def geography_findings(segments: List[dict], ledger: Dict[str, dict]) -> List[dict]:
    """"Internationally, IonQ's Cambridge centre, CERN's OpenSearch
    deployment, Google's access provision to 200 European researchers, and
    WashU Medicine researchers' prize-winning tool reinforce the need to
    track non-U.S. research infrastructure" (tenth review, 17 Oct 2026):
    WashU Medicine is in St. Louis. A sentence framed as international is
    checked development by development: the events it names go to the
    geography judge, which says where each development takes place (an IonQ
    centre in Cambridge is outside the U.S. although IonQ is not), and a
    U.S. development in the list is an error."""
    from app.services.daily_report_service import _sentences
    from app.services.wiley_bundle_supervisor import _call_agent
    events_all = [e for lt in ledger.values() for e in (lt.get("events") or [])]
    hits = []  # (seg, sentence, [events named])
    for seg in segments:
        for sent in _sentences(seg["text"]):
            if not _GEO_FRAME.search(sent):
                continue
            words = {_norm_tok(w) for w in re.findall(r"[A-Za-z][A-Za-z'’&-]+", sent)}
            stems = {_stem(w) for w in re.findall(r"[A-Za-z][A-Za-z'’&-]+", sent)}
            named, seen = [], set()
            for e in events_all:
                toks = _actor_tokens(e)
                key = _event_text(e)
                # The actor's event the sentence names: its own words
                # ("Cambridge centre", "prize-winning tool") are in the
                # sentence too, or every IonQ event would count.
                own = _content_tokens(f"{e.get('action') or ''} {e.get('subject') or ''}") - {_stem(t) for t in toks}
                if toks and toks & words and own & stems and key not in seen:
                    seen.add(key)
                    named.append(e)
            if named:
                hits.append((seg, sent, named))
    if not hits:
        return []
    todo = {}
    for _seg, _sent, named in hits:
        for e in named:
            key = _event_text(e)
            if key not in _GEO_CACHE:
                todo[key] = e
    if todo:
        payload = {"developments": [{"id": i, "actor": e.get("actor"), "action": e.get("action"),
                                     "subject": e.get("subject")} for i, e in enumerate(todo.values())]}
        try:
            res = await _call_agent("wiley_geography_agent", payload)
        except Exception as e:
            logger.warning("geography judge failed: %s", e)
            res = {}
        keys = list(todo)
        # The reply is model output: a reply that is not a dict, a list that
        # is not a list, or an item that is not a dict is skipped, so one bad
        # item never throws away the good placements. A skipped item stays
        # unplaced and blocks below.
        devs = res.get("developments") if isinstance(res, dict) else None
        if res and not isinstance(res, dict):
            logger.warning("geography judge reply is not an object (%s); ignored", type(res).__name__)
        for v in (devs if isinstance(devs, list) else []):
            if not isinstance(v, dict):
                logger.warning("geography judge item is not an object (%s); skipped", type(v).__name__)
                continue
            try:
                idx = int(v.get("id"))
            except (TypeError, ValueError):
                idx = -1
            # Only 0..len-1 names a development; a negative id would index
            # from the end and place the wrong one.
            if not 0 <= idx < len(keys):
                logger.warning("geography judge item has id %r outside 0..%d; skipped", v.get("id"), len(keys) - 1)
                continue
            _GEO_CACHE[keys[idx]] = v
    out = []
    # A development the judge did not place is unchecked, not fine: a
    # failed or empty call must not read as "nothing was U.S." (19 Oct
    # 2026). The error blocks like a judge that did not answer.
    unplaced = [k for k in todo if k not in _GEO_CACHE]
    if unplaced:
        out.append(_review_failed(f"The geography judge did not place {len(unplaced)} of {len(todo)} developments "
                                  "named in international sentences, so those sentences were not checked."))
    for seg, sent, named in hits:
        us = []
        for e in named:
            v = _GEO_CACHE.get(_event_text(e)) or {}
            loc = v.get("location")
            # Only a string location is read; anything else is not "us".
            if isinstance(loc, str) and loc.strip().lower() == "us":
                us.append((e, v))
        if not us:
            continue
        what = "; ".join(f"{e.get('actor')} ({v.get('reason') or 'United States'})" for e, v in us)
        out.append({"target": seg["target"], "severity": "error", "check": "geography",
                    "finding": f"The sentence groups a U.S. development as international: {what}.",
                    "claim_text": sent, "source": "preflight",
                    "suggested_fix": "Drop the U.S. development from the international list; if it belongs in the "
                                     "letter, it goes in a U.S. sentence."})
    return out


def _review_failed(why: str, source: str = "preflight") -> dict:
    """A check that could not run is a failure, not a pass: one claim-gate
    error naming no segment, which blocks the build like a judge that did
    not answer."""
    return {"target": "*", "severity": "error", "check": "review_failed", "source": source, "gate": "claim",
            "finding": why, "claim_text": "", "suggested_fix": "Run the review again."}


_REPEAT_STOP = {"the", "and", "of", "to", "in", "a", "for", "on", "with", "that", "as", "by", "at", "from", "or", "its"}


def _repetition_findings(seg: dict) -> List[dict]:
    """A run of three words repeated within one sentence ("previously
    requiring tasks previously requiring the most powerful") is likely a
    garbled repair. A warning: repetition can be deliberate."""
    from app.services.daily_report_service import _sentences
    out = []
    for sent in _sentences(seg["text"]):
        words = [w.lower() for w in re.findall(r"[A-Za-z][A-Za-z'’-]+", sent)]
        seen = {}
        for i in range(len(words) - 1):
            pair = tuple(words[i:i + 2])
            if any(w in _REPEAT_STOP for w in pair):
                continue
            if pair in seen and i - seen[pair] <= 4:
                out.append({"target": seg["target"], "severity": "warning", "check": "garble",
                            "finding": f"The sentence repeats '{' '.join(pair)}' within four words; the text is garbled.",
                            "claim_text": sent, "source": "preflight",
                            "suggested_fix": "Rewrite the sentence once, plainly, with the phrase appearing a single time."})
                break
            seen.setdefault(pair, i)
    return out


# The claim gates of plan Step 1.4. Their errors block the build, locked
# prose included (narrative_preflight_blocking); the other preflight checks
# go to the repair loop and the reviewer as before.
def _claim(fs: List[dict]) -> List[dict]:
    for f in fs:
        f["gate"] = "claim"
    return fs


# The older phrase checks that judged meaning (actor, transfer, causal,
# deal type, baseline, rate, bridge, progress, type count, historical
# overlap) were removed on 19 Oct 2026. The judge and the assessment
# verifier own meaning.


def preflight(segments: List[dict], ledger: Dict[str, dict], extra_numbers: List = ()) -> List[dict]:
    from app.services.daily_report_service import (_dates_in, _numbers_in, _sentences,
                                                   _date_matches, _DATE_WORDS, _DATE_ISO)
    all_topics = list(ledger.values())
    facts_all = _facts(all_topics, extra_numbers)
    facts_by_topic = {t: _facts([lt], extra_numbers) for t, lt in ledger.items()}
    findings: List[dict] = []
    scen_all = [sc for lt in all_topics for sc in (lt.get("scenarios") or [])]
    events_all = [e for lt in all_topics for e in (lt.get("events") or [])]
    for seg in segments:
        if seg.get("kind") == "topic" and seg.get("topic") in ledger:
            scen = ledger[seg["topic"]].get("scenarios") or []
            evs = ledger[seg["topic"]].get("events") or []
            findings.extend(_sweep_findings(seg, scen))
            findings.extend(_claim(_count_findings(seg, scen)))
            findings.extend(_claim(_event_count_findings(seg, scen)))
            findings.extend(_claim(_measured_share_findings(seg, scen)))
            findings.extend(_claim(_banned_word_findings(seg, scen)))
            findings.extend(_silence_findings(seg, scen))
            findings.extend(_date_basis_findings(seg, evs))
            findings.extend(_repetition_findings(seg))
        elif seg.get("kind") == "verdict" and seg.get("topic") in ledger:
            scen = ledger[seg["topic"]].get("scenarios") or []
            # Key signals and the imperative belong to one scenario: "it" is
            # that scenario, and a bare count is its count (19 Oct 2026).
            own = seg.get("scenario_name")
            findings.extend(_claim(_event_count_findings(seg, scen, own_scenario=own)))
            findings.extend(_claim(_measured_share_findings(seg, scen)))
            findings.extend(_claim(_banned_word_findings(seg, scen, own_scenario=own)))
            findings.extend(_date_basis_findings(seg, ledger[seg["topic"]].get("events") or []))
            if "key_signals[" in seg.get("path", ""):
                findings.extend(_signal_findings(seg, scen, ledger[seg["topic"]].get("events") or []))
        else:
            findings.extend(_claim(_count_findings(seg, scen_all, per_topic=[lt.get("scenarios") or [] for lt in all_topics])))
            findings.extend(_claim(_event_count_findings(seg, scen_all)))
            findings.extend(_claim(_measured_share_findings(seg, scen_all)))
            findings.extend(_claim(_banned_word_findings(seg, scen_all, topics=list(ledger))))
            findings.extend(_date_basis_findings(seg, events_all))
            findings.extend(_length_findings(seg))
            findings.extend(_repetition_findings(seg))
        dates, nums, corpus = facts_by_topic.get(seg.get("topic")) if seg.get("kind") == "topic" else facts_all
        if seg.get("kind") == "topic" and seg.get("topic") not in facts_by_topic:
            dates, nums, corpus = facts_all
        for sent in _sentences(seg["text"]):
            for d in list(_dates_in(sent)) + [t for t, _a, _b in _day_first_dates(sent)]:
                if not _date_matches(d, dates):
                    label = f"{d[0]:02d}-{d[1]:02d}" + (f"-{d[2]}" if len(d) > 2 and d[2] else "")
                    findings.append({"target": seg["target"], "severity": "error", "check": "date",
                                     "finding": f"The date {label} appears in no event in the ledger.",
                                     "claim_text": sent, "source": "preflight",
                                     "suggested_fix": "Use the event's date from the ledger or drop the date."})
            stripped = _DATE_DAY_FIRST.sub(" ", _DATE_WORDS.sub(" ", _DATE_ISO.sub(" ", sent)))
            for n in _numbers_in(stripped):
                if n in nums or _YEAR.match(n) or n.lower() in corpus:
                    continue
                findings.append({"target": seg["target"], "severity": "error", "check": "figure",
                                 "finding": f"The figure {n} appears in no event or scenario number in the ledger.",
                                 "claim_text": sent, "source": "preflight",
                                 "suggested_fix": "Quote a figure the ledger carries, with its qualifier, or drop it."})
    return findings


# ── Judge, quote-gated ─────────────────────────────────────────────────

def _quote_gate(findings: List[dict], segments: List[dict]) -> List[dict]:
    from app.services.daily_report_service import _norm_quote
    by_target = {s["target"]: _norm_quote(s["text"]) for s in segments}
    whole = " ".join(by_target.values())
    out = []
    for f in findings:
        if not isinstance(f, dict):
            logger.warning("narrative review: dropped judge finding that is not an object (%s)", type(f).__name__)
            continue
        # Judge fields are model output. A finding whose target, quote or
        # severity is not a string (or empty) is dropped with a log line, so
        # one bad shape never aborts the review (19 Oct 2026).
        bad = [k for k in ("target", "claim_text", "severity")
               if f.get(k) is not None and not isinstance(f.get(k), str)]
        if bad:
            logger.warning("narrative review: dropped judge finding with non-text %s: %.120s",
                           ", ".join(bad), str(f.get("finding")))
            continue
        f = dict(f)
        if not isinstance(f.get("finding"), str):
            f["finding"] = "" if f.get("finding") is None else str(f.get("finding"))
        f.setdefault("source", "judge")
        sev = (f.get("severity") or "warning").lower()
        f["severity"] = "error" if sev == "error" else "warning"
        # The verdict is computed here, not taken from the judge: only a
        # claim the ledger contradicts (false) or lacks (absent) can block.
        # The judge has rated correct sentences "error" for wording.
        status = str(f.get("claim_status") or "").lower()
        if f["severity"] == "error" and status not in ("false", "absent", "audience"):
            f["severity"] = "warning"
            f["finding"] = (f.get("finding") or "") + f" [claim_status={status or 'unset'}; not blocking]"
        q = _norm_quote(f.get("claim_text") or "")
        if not q:
            if f["severity"] == "error":
                f["severity"] = "warning"
                f["finding"] = (f.get("finding") or "") + " [no verbatim quote; not blocking]"
            out.append(f)
            continue
        t = f.get("target")
        in_named = t in by_target and (q in by_target[t] or (len(q) > 40 and q[:40] in by_target[t]))
        if in_named or q in whole or (len(q) > 40 and q[:40] in whole):
            # The finding belongs to the segment that holds the sentence,
            # whichever target the judge named: the repair is sent that
            # segment, and a lock is reported on that path (19 Oct 2026).
            if not in_named:
                f["target"] = next((k for k, v in by_target.items() if q in v or (len(q) > 40 and q[:40] in v)), t)
            out.append(f)
        else:
            logger.info("narrative review: dropped judge finding whose quote is not in the text: %.120s", f.get("finding"))
    return out


# Judge calls in flight at once. One call per topic keeps each reply well
# inside the judge's output cap; 163 segments in one call ran past it.
JUDGE_CONCURRENCY = 3


def _judge_groups(segments: List[dict], ledger: Dict[str, dict]) -> List[Tuple[str, List[dict], Dict[str, dict]]]:
    """(label, segments, ledger) per judge call: one per topic with that
    topic's ledger, then one for the bundle segments with every topic's.
    A topic segment whose topic is not in the ledger goes with the bundle
    call, which sees the whole ledger."""
    by_topic: Dict[str, List[dict]] = {}
    rest: List[dict] = []
    for s in segments:
        t = s.get("topic")
        if t and t in (ledger or {}):
            by_topic.setdefault(t, []).append(s)
        else:
            rest.append(s)
    groups = [(t, segs, {t: ledger[t]}) for t, segs in by_topic.items()]
    if rest:
        groups.append(("bundle", rest, ledger or {}))
    return groups


async def _judge_one(label: str, segments: List[dict], ledger: Dict[str, dict], organisation: dict) -> List[dict]:
    from app.services.wiley_bundle_supervisor import _call_agent
    texts = [str(s.get("text") or "") + " " + str(s.get("body") or "") for s in segments]
    payload = {"organisation": organisation or {}, "ledger": _bounded_ledger(_agent_ledger(ledger), texts),
               "segments": [({"target": s["target"], "topic": s.get("topic"), "text": s["text"], "body": s["body"]}
                             if s.get("body") else {"target": s["target"], "topic": s.get("topic"), "text": s["text"]})
                            for s in segments]}
    where = f" for {label}" if label else ""
    try:
        out = await _call_agent("wiley_narrative_judge_agent", payload)
    except Exception as e:
        # A judge call that raised has not run; it blocks, and the review
        # result is still saved by the caller (19 Oct 2026).
        logger.warning("narrative judge failed%s: %s", where, e)
        return [_review_failed(f"The narrative judge failed{where} ({str(e)[:200]}), so no sentence was checked "
                               "for meaning.", source="judge")]
    # The judge is the only check of meaning, so a review without it has not
    # run. An empty reply, or one with no list under "findings" (an error
    # object, a renamed key), blocks as a reviewer that did not run does.
    if not isinstance(out, dict) or not isinstance(out.get("findings"), list):
        what = "did not answer" if not out else "answered without a findings list"
        return [_review_failed(f"The narrative judge {what}{where}, so no sentence was checked for meaning.",
                               source="judge")]
    return _quote_gate(out["findings"], segments)


async def judge(segments: List[dict], ledger: Dict[str, dict], organisation: dict) -> List[dict]:
    """The judge, called once per topic and once for the bundle segments,
    with the findings merged. A call that fails blocks for its own group
    and the others' findings stand (19 Oct 2026 review 6: one call over the
    whole bundle could overrun the output cap and lose every finding)."""
    import asyncio
    groups = _judge_groups(segments, ledger)
    if not groups:
        return []
    sem = asyncio.Semaphore(JUDGE_CONCURRENCY)

    async def run(g):
        async with sem:
            return await _judge_one(g[0] if len(groups) > 1 else "", g[1], g[2], organisation)
    results = await asyncio.gather(*(run(g) for g in groups))
    return [f for r in results for f in r]


# Dates and bare figures belong to the preflight, whose checks of them are
# exact; a judge error of these kinds on a sentence the preflight passed is
# advisory. Every other kind (date type and geography included) is the
# judge's, and its quote-gated "false"/"absent" errors stand.
_PREFLIGHT_OWNED = {"date", "figure"}
_WORD = re.compile(r"[a-z0-9]+")


def _merge(preflight_f: List[dict], judge_f: List[dict], events: Optional[list] = None,
           scen_all: Optional[list] = None) -> List[dict]:
    """Preflight and judge findings, one per (target, sentence, check).

    One demotion is left: a judge error on a date or figure the preflight
    passed is advisory, because the preflight owns dates and figures. The
    other phrase rules (imperative, hypothesis word, status word, overlap
    with an event, words like "verb" in the finding) were removed on 19 Oct
    2026. They turned the judge's real errors into warnings, and the judge
    is now the only check of meaning. ``_quote_gate`` already keeps only
    errors whose claim_status is false, absent or audience.
    ``events`` and ``scen_all`` are kept for callers."""
    pre_keys = {(f.get("target"), (f.get("claim_text") or "")[:80]) for f in preflight_f}
    adjusted = []
    for f in judge_f:
        f = dict(f)
        if f.get("severity") == "error":
            key = (f.get("target"), (f.get("claim_text") or "")[:80])
            if f.get("check") in _PREFLIGHT_OWNED and key not in pre_keys:
                f["severity"] = "warning"
                f["finding"] = (f.get("finding") or "") + " [advisory: preflight passed this sentence]"
        adjusted.append(f)
    seen = set()
    out = []
    for f in preflight_f + adjusted:
        key = (f.get("target"), (f.get("claim_text") or "")[:80], f.get("check"))
        if key in seen:
            continue
        seen.add(key)
        out.append(f)
    return out


def _write_verdict_field(db, assessment_id, scenario_idx, path: str, value: str) -> None:
    """Write one field of a scenario's synthesis (key_signals[j] or
    strategic_imperative) on forecast_scenario_verdicts."""
    from sqlalchemy import text as sa_text
    m = re.match(r"^(key_signals)\[(\d+)\]$", path)
    jpath = "{%s,%s}" % (m.group(1), m.group(2)) if m else "{%s}" % path
    db.facade._execute_with_rollback(sa_text(
        "UPDATE forecast_scenario_verdicts SET synthesis = jsonb_set("
        "CASE WHEN jsonb_typeof(synthesis)='string' THEN (synthesis #>> '{}')::jsonb ELSE synthesis END, "
        ":p, to_jsonb(CAST(:v AS text)), true) WHERE assessment_id=:a AND scenario_idx=:i"),
        {"p": jpath, "v": value, "a": assessment_id, "i": scenario_idx})


# ── Blocking gate ──────────────────────────────────────────────────────

def _citation_findings(items: list, payload: dict, assessments: Optional[dict]) -> List[dict]:
    """Evidence ids a writer cited that the verified arguments do not hold.
    A scenario imperative's ids must be in that scenario's cite_ids, a topic
    stage's in one of the topic's, and a bundle stage's in any topic's. An
    invented id passes for provenance it does not have, so it blocks."""
    from app.services.wiley_publication import (BUNDLE_STAGES, TOPIC_STAGES, assessment_for, evidence_ids,
                                                scenario_names, scenario_view)

    def ids_in(x) -> List[str]:
        found: List[str] = []
        if isinstance(x, dict):
            for k, v in x.items():
                if k == "evidence_ids" and isinstance(v, list):
                    found += [str(i) for i in v if i is not None]
                else:
                    found += ids_in(v)
        elif isinstance(x, list):
            for v in x:
                found += ids_in(v)
        return found

    def cites(topic: str, name: str) -> set:
        return set(evidence_ids(scenario_view(assessment_for(assessments, topic, name)).get("argument")))

    out: List[dict] = []
    every: set = set()

    def bad(target: str, cited: List[str], known: set, where: str) -> None:
        wrong = [i for i in dict.fromkeys(cited) if i not in known]
        if wrong:
            out.append({"target": target, "severity": "error", "check": "invented evidence id", "gate": "claim",
                        "finding": f"{where} cites evidence id(s) {', '.join(wrong[:6])}, which no verified "
                                   "argument it rests on holds.",
                        "claim_text": "", "source": "preflight",
                        "suggested_fix": "Cite only ids from the scenario's assessment cite_ids, or none."})

    topic_known: Dict[str, set] = {}
    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        known: set = set()
        for n in scenario_names(a):
            known |= cites(topic, n)
        topic_known[topic] = known
        every |= known
    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        summ = a.get("summary") or {}
        for k in TOPIC_STAGES:
            bad(f"{topic}.{k}", ids_in(summ.get(k)), topic_known.get(topic, set()), f"{topic}: {k}")
        for v in a.get("scenario_verdicts") or []:
            syn = v.get("synthesis")
            if isinstance(syn, str):
                try:
                    syn = json.loads(syn)
                except ValueError:
                    syn = None
            if not isinstance(syn, dict) or not syn.get("evidence_ids"):
                continue
            ta = v.get("top_articles") or {}
            if isinstance(ta, str):
                try:
                    ta = json.loads(ta)
                except ValueError:
                    ta = {}
            name = ((ta if isinstance(ta, dict) else {}).get("deck_info") or {}).get("deck_scenario_name") \
                or v.get("scenario_title") or "?"
            cited = [str(i) for i in syn["evidence_ids"] if i is not None] if isinstance(syn["evidence_ids"], list) else []
            bad(f"{topic}.scenario[{name}].imperative", cited, cites(topic, name), f"{topic}: the imperative of {name}")
    for keys in BUNDLE_STAGES.values():
        for k in keys:
            # The overview and the expert view are plain strings; their ids
            # sit beside them under "<key>_evidence_ids".
            cited = ids_in((payload or {}).get(k)) + ids_in({"evidence_ids": (payload or {}).get(f"{k}_evidence_ids")})
            bad(f"bundle.{k}", cited, every, f"bundle: {k}")
    return out


def _id_lists(x, path: str) -> List[Tuple[str, list]]:
    """(path, list) for every evidence_ids list inside ``x``, with the
    dot-and-index path the patch functions take."""
    out: List[Tuple[str, list]] = []
    if isinstance(x, dict):
        for k, v in x.items():
            sub = f"{path}.{k}" if path else str(k)
            if k == "evidence_ids" and isinstance(v, list):
                out.append((sub, v))
            else:
                out += _id_lists(v, sub)
    elif isinstance(x, list):
        for i, v in enumerate(x):
            out += _id_lists(v, f"{path}[{i}]")
    return out


def _write_verdict_ids(db, assessment_id, scenario_idx, ids: list) -> None:
    """Write synthesis.evidence_ids of one scenario verdict."""
    from sqlalchemy import text as sa_text
    db.facade._execute_with_rollback(sa_text(
        "UPDATE forecast_scenario_verdicts SET synthesis = jsonb_set("
        "CASE WHEN jsonb_typeof(synthesis)='string' THEN (synthesis #>> '{}')::jsonb ELSE synthesis END, "
        "'{evidence_ids}', CAST(:v AS jsonb), true) WHERE assessment_id=:a AND scenario_idx=:i"),
        {"v": json.dumps([str(i) for i in ids]), "a": assessment_id, "i": scenario_idx})


def _strip_invented_ids(db, cadence: str, period_label: str, items: list, payload: dict,
                        assessments: Optional[dict], bundle_locked: Optional[list]) -> List[dict]:
    """Remove evidence ids no verified argument holds from unlocked prose.

    The repair rewrites sentences and cannot reach the ids, so an invented
    id used to block the build until a person ran Regenerate. The ids are
    metadata: dropping one leaves the prose as it was and claims less
    provenance. A locked stage is left alone and its error still blocks.
    Returns one warning per stage changed; same known-id rules as
    _citation_findings."""
    from app.services.wiley_bundle_supervisor import _is_locked
    from app.services.wiley_publication import (BUNDLE_STAGES, TOPIC_STAGES, assessment_for, evidence_ids,
                                                scenario_names, scenario_view)

    def cites(topic: str, name: str) -> set:
        return set(evidence_ids(scenario_view(assessment_for(assessments, topic, name)).get("argument")))

    topic_known: Dict[str, set] = {}
    every: set = set()
    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        known: set = set()
        for n in scenario_names(a):
            known |= cites(topic, n)
        topic_known[topic] = known
        every |= known
    out: List[dict] = []

    def note(target: str, removed: list, where: str) -> None:
        out.append({"target": target, "severity": "warning", "check": "invented evidence id", "source": "preflight",
                    "finding": f"{where}: removed evidence id(s) {', '.join(removed[:6])}, which no verified "
                               "argument it rests on holds. The text is unchanged.",
                    "claim_text": "", "suggested_fix": ""})

    def cleaned(lst: list, known: set) -> Tuple[list, list]:
        keep = [i for i in lst if i is not None and str(i) in known]
        gone = [str(i) for i in lst if i is not None and str(i) not in known]
        return keep, gone

    for a, _r, _p in items or []:
        topic = a.get("topic") or "—"
        summ = a.get("summary") or {}
        locks = list(a.get("summary_locked_keys") or [])
        for k in TOPIC_STAGES:
            removed: list = []
            for path, lst in _id_lists(summ.get(k), k):
                keep, gone = cleaned(lst, topic_known.get(topic, set()))
                if not gone or _is_locked(path, locks):
                    continue
                db.facade.patch_topic_summary_field(topic=topic, assessment_id=a.get("id"), path=path, value=keep,
                                                    edited_by="narrative-id-strip", lock=None)
                removed += gone
            if removed:
                note(f"{topic}.{k}", removed, f"{topic}: {k}")
        for v in a.get("scenario_verdicts") or []:
            syn = v.get("synthesis")
            if isinstance(syn, str):
                try:
                    syn = json.loads(syn)
                except ValueError:
                    syn = None
            if not isinstance(syn, dict) or not isinstance(syn.get("evidence_ids"), list):
                continue
            ta = v.get("top_articles") or {}
            if isinstance(ta, str):
                try:
                    ta = json.loads(ta)
                except ValueError:
                    ta = {}
            name = ((ta if isinstance(ta, dict) else {}).get("deck_info") or {}).get("deck_scenario_name") \
                or v.get("scenario_title") or "?"
            keep, gone = cleaned(syn["evidence_ids"], cites(topic, name))
            if gone:
                _write_verdict_ids(db, a.get("id"), v.get("scenario_idx"), keep)
                note(f"{topic}.scenario[{name}].imperative", gone, f"{topic}: the imperative of {name}")
    for keys in BUNDLE_STAGES.values():
        for k in keys:
            removed = []
            lists = _id_lists((payload or {}).get(k), k)
            if isinstance((payload or {}).get(f"{k}_evidence_ids"), list):
                lists.append((f"{k}_evidence_ids", payload[f"{k}_evidence_ids"]))
            for path, lst in lists:
                keep, gone = cleaned(lst, every)
                if not gone or _is_locked(path, bundle_locked or []) or _is_locked(k, bundle_locked or []):
                    continue
                db.facade.patch_brief_field(cadence, period_label, path=path, value=keep,
                                            edited_by="narrative-id-strip", lock=None)
                removed += gone
            if removed:
                note(f"bundle.{k}", removed, f"bundle: {k}")
    return out


def _blocking_messages(errors: List[dict], locked_targets: Dict[str, str]) -> List[str]:
    """One line per error that must stop the build: every claim-gate error,
    and any error on a locked segment (the repair may not touch it, so only
    a person can clear it). Each line names the target and its path."""
    out: List[str] = []
    seen = set()
    for f in errors:
        t = f.get("target")
        is_locked = t in locked_targets
        if f.get("gate") != "claim" and not is_locked:
            continue
        line = (f"{'locked ' if is_locked else ''}{t}"
                f"{' (' + locked_targets[t] + ')' if is_locked else ''}: [{f.get('check')}] "
                f"{f.get('finding')} | \"{str(f.get('claim_text') or '')[:200]}\"")
        if line not in seen:
            seen.add(line)
            out.append(line)
    return out


def _read_synthesis(db, cadence: str, period_label: str) -> Optional[dict]:
    """The saved brief row, or None when the period has none. Raises when
    the read fails. facade.get_forecast_bundle_synthesis returns {} on any
    error, which reads as a brief with no prose and no assessments, so the
    gate passed and the repair wrote over good prose (19 Oct 2026 review)."""
    from sqlalchemy import text as sa_text
    row = db.facade._fetchone_with_rollback(sa_text(
        "SELECT * FROM forecast_bundle_synthesis WHERE cadence = :c AND period_label = :p"),
        {"c": cadence, "p": period_label}, operation_name="narrative review: bundle synthesis", mappings=True)
    if not row:
        return None
    rd = dict(row)
    for k in ("payload", "topics", "locked_keys"):
        if isinstance(rd.get(k), str):
            rd[k] = json.loads(rd[k])
    return rd


def _items_for(db, synth: dict) -> Tuple[list, list]:
    """(items, topics with no loadable assessment) for the saved brief."""
    from app.services.wiley_bundle_supervisor import latest_assessment_for_bundle_topic
    from app.services.wiley_delivery_service import _apply_overlay_display_names
    items, missing = [], []
    for entry in (synth or {}).get("topics") or []:
        name = entry.get("topic") if isinstance(entry, dict) else entry
        if name:
            a = latest_assessment_for_bundle_topic(db, name)
            if a:
                items.append((a, None, None))
            else:
                missing.append(name)
    return _apply_overlay_display_names(items), missing


def narrative_preflight_blocking(cadence: str, period_label: str) -> List[str]:
    """The deterministic claim gates over every narrative segment of the
    period, locked prose included. No model calls and no writes, so the
    supervisor runs it on every build: a fully locked re-export and the
    cached-render path too. Returns one line per blocking finding; an empty
    list means the prose passes. Errors loading the data raise: a check
    that could not run is a failure, not a pass.

    Blocks on exact checks only: a prose count of a named scenario's
    evidence that differs from the canonical count, a measured-share wording
    without a measured share, a word from the short banned list (verdict,
    probability, retired label) said of the forecast, and an evidence id no
    verified argument holds."""
    from app.database import get_database_instance
    from app.services.wiley_bundle_supervisor import _display_keyed
    from app.services.wiley_publication import ASSESSMENTS_KEY

    db = get_database_instance()
    synth = _read_synthesis(db, cadence, period_label)
    if not synth or not (synth.get("topics") or []):
        return [f"the saved brief for {cadence} {period_label} could not be read or lists no topics, "
                "so no prose was checked"]
    payload = synth.get("payload") if isinstance(synth.get("payload"), dict) else {}
    items, missing = _items_for(db, synth)
    # A saved topic with no loadable assessment would drop out of the
    # ledger and its prose would go unchecked, so it blocks.
    head = [f"{t}: saved in the brief, but no assessment could be loaded for it, so its prose was not checked"
            for t in missing]
    segments = _segments(items, payload, synth.get("locked_keys") or [])
    if not segments:
        return head
    # Fail closed: _events_by_topic and facade.list_extracted_events both
    # return empty on a failed query, which would make every silence look
    # right. The gates' loader re-raises instead.
    from app.services.wiley_evidence_gates import _load_events
    events_by_topic = _load_events(cadence, period_label)[0]
    sa = payload.get(ASSESSMENTS_KEY)
    shown = _display_keyed(sa if isinstance(sa, dict) else {}, items)
    # The saved assessments go into the ledger as in review_and_repair, so
    # both paths treat a quoted pack count the same way.
    ledger = _ledger(items, events_by_topic, None, coverage=payload.get("coverage") or {},
                     actx={"assessments": shown})
    for seg in segments:
        seg["_period"] = period_label
    found = [f for f in preflight(segments, ledger) if f.get("severity") == "error" and f.get("gate") == "claim"]
    found += _citation_findings(items, payload, shown)
    return head + _blocking_messages(found, {s["target"]: s["path"] for s in segments if s.get("locked")})


# ── Orchestration ──────────────────────────────────────────────────────

def _stored_findings(findings: List[dict], cap: int = 80) -> List[dict]:
    """The findings kept on the review result: every error first, then
    warnings up to ``cap``. The supervisor rebuilds its reviewer errors from
    this list, so an error is never cut (19 Oct 2026 review)."""
    errors = [f for f in findings if f.get("severity") == "error"]
    warnings = [f for f in findings if f.get("severity") != "error"]
    return errors + warnings[:max(0, cap - len(errors))]


async def review_and_repair(cadence: str, period_label: str, *, max_rounds: int = MAX_ROUNDS,
                            do_repair: bool = True, actx: Optional[dict] = None) -> dict:
    """Preflight + judge; repair the quoted sentences and re-review, at most
    ``max_rounds`` times. The verdict is computed from counts in code.

    ``actx`` is the assessment context the writers used; without it the
    review reads it (no controller runs). The judge and the repair see each
    scenario's verified assessment, so prose built on the argument is
    judged against the argument.

    There is no accepted-text exemption: an ``accepted`` parameter used to
    downgrade judge errors on text a reviewer had accepted, but no caller
    ever passed it, and text accepted against an older assessment must be
    judged again (19 Oct 2026 review)."""
    from app.database import get_database_instance
    from app.services.wiley_bundle_supervisor import _assessment_context, _organisation_context
    from app.services.wiley_evidence_gates import _load_events
    from app.services.wiley_publication import ASSESSMENTS_KEY

    db = get_database_instance()
    organisation = _organisation_context()
    history = []
    findings: List[dict] = []
    prev_findings: List[dict] = []
    pending_revert = None
    rounds_run = 0
    for rnd in range(max_rounds + 1):
        # Fail closed on the brief itself: an unreadable row would make
        # every segment and every assessment disappear.
        synth = _read_synthesis(db, cadence, period_label)
        if not synth or not (synth.get("topics") or []):
            raise RuntimeError(f"narrative review stopped: the saved brief for {cadence} {period_label} could not "
                               "be read or lists no topics, so no prose was checked or repaired")
        payload = synth.get("payload") if isinstance(synth.get("payload"), dict) else {}
        items, _missing = _items_for(db, synth)
        segments = _segments(items, payload, synth.get("locked_keys") or [])
        for s in segments:
            s["_period"] = period_label
        # Fail closed: _events_by_topic returns {} on a failed query, and the
        # repair would then rewrite every true count toward zero and save it.
        # The historical rows load the same way: without them the gate
        # would pass prose that presents out-of-window events as new.
        try:
            events_by_topic = _load_events(cadence, period_label)[0]
            historical = _historical_events(cadence, period_label)
        except Exception as e:
            raise RuntimeError(f"narrative review stopped: the events for {cadence} {period_label} could not be "
                               f"loaded ({str(e)[:200]}), so no prose was checked or repaired") from e
        if actx is None:
            # Fail closed: without the assessments the judge would hold
            # argument-based prose to nothing and the repair would cut it.
            # _assessment_context reads through a loader that returns {} on
            # an error, so its result is checked against the row read above:
            # records on file but none loaded is a failed read, not "missing".
            try:
                actx = await _assessment_context(db, cadence, period_label, items)
            except Exception as e:
                raise RuntimeError(f"narrative review stopped: the scenario assessments for {cadence} "
                                   f"{period_label} could not be read ({str(e)[:200]}), so no prose was "
                                   "checked or repaired") from e
            on_file = payload.get(ASSESSMENTS_KEY)
            if isinstance(on_file, dict) and any(on_file.values()) and not (actx or {}).get("assessments"):
                raise RuntimeError(f"narrative review stopped: the scenario assessments for {cadence} "
                                   f"{period_label} are on file but none could be loaded, so no prose was "
                                   "checked or repaired")
        ledger = _ledger(items, events_by_topic, historical, coverage=payload.get("coverage") or {}, actx=actx)
        # Tail-risk titles live in the EOS store, not on the assessment
        # summary; the letter names them and the gate needs them quoted.
        try:
            from app.services.wiley_delivery_service import _ensure_eos_for_bundle
            for t, sc in ((await _ensure_eos_for_bundle(items)) or {}).items():
                if t in ledger:
                    ledger[t]["tail_risks"] = [x.get("title") for x in (sc or []) if isinstance(x, dict) and x.get("title")]
        except Exception as e:
            logger.warning("narrative review: tail-risk titles unavailable: %s", e)
        n_scen = sum(len(v.get("scenarios") or []) for v in ledger.values())
        n_tail = sum(len(v.get("tail_risks") or []) for v in ledger.values())
        pre = preflight(segments, ledger, extra_numbers=[n_scen, n_tail, len(ledger)])
        try:
            pre += await geography_findings(segments, ledger)
        except Exception as e:
            # A check that could not run blocks; it does not pass (19 Oct 2026).
            logger.warning("narrative review: geography check failed: %s", e)
            pre.append(_review_failed(f"The geography check failed ({str(e)[:200]}), so international "
                                      "sentences were not checked."))
        jud = await judge(segments, ledger, organisation)
        findings = _merge(pre, jud, [e for lt in ledger.values() for e in (lt.get("events") or [])],
                          scen_all=[sc for lt in ledger.values() for sc in (lt.get("scenarios") or [])])
        cit = _citation_findings(items, payload, (actx or {}).get("assessments"))
        if cit and do_repair:
            # Drop invented ids from unlocked prose, then check again: what
            # is left is on locked prose and blocks.
            stripped = _strip_invented_ids(db, cadence, period_label, items, payload,
                                           (actx or {}).get("assessments"), synth.get("locked_keys") or [])
            if stripped:
                synth = _read_synthesis(db, cadence, period_label) or synth
                payload = synth.get("payload") if isinstance(synth.get("payload"), dict) else payload
                items, _missing = _items_for(db, synth)
                cit = _citation_findings(items, payload, (actx or {}).get("assessments")) + stripped
        findings += cit
        # A repair that made a segment worse is undone: the previous text
        # comes back and its old findings stand (round 1 of the 16 Oct run
        # went from 13 errors to 24 before this guard).
        if pending_revert:
            before, errs_before, changed = pending_revert
            pending_revert = None
            reverted = 0
            for t, seg in before.items():
                if seg.get("locked") or t not in changed:
                    continue
                now_err = sum(1 for f in findings if f.get("target") == t and f.get("severity") == "error")
                if now_err > errs_before.get(t, 0):
                    try:
                        if seg["kind"] == "topic":
                            db.facade.patch_topic_summary_field(topic=seg["topic"], assessment_id=seg["assessment_id"],
                                                                path=seg["path"], value=seg["text"], edited_by="narrative-repair-revert", lock=None)
                        elif seg["kind"] == "verdict":
                            _write_verdict_field(db, seg["assessment_id"], seg["scenario_idx"], seg["path"], seg["text"])
                        else:
                            db.facade.patch_brief_field(cadence, period_label, path=seg["path"], value=seg["text"],
                                                        edited_by="narrative-repair-revert", lock=None)
                        reverted += 1
                        findings = [f for f in findings if f.get("target") != t] + [
                            f for f in prev_findings if f.get("target") == t]
                        # The in-memory segment follows the database: the
                        # next repair and the next `before` snapshot are
                        # built from the restored text, not from the
                        # version just judged worse (19 Oct 2026 review).
                        for s in segments:
                            if s["target"] == t:
                                s["text"] = seg["text"]
                    except Exception as e:
                        logger.warning("narrative review: revert failed for %s: %s", t, e)
            if reverted:
                logger.info("narrative review: reverted %d segments the repair made worse", reverted)
        prev_findings = findings
        errors = [f for f in findings if f.get("severity") == "error"]
        history.append({"round": rnd, "errors": len(errors), "warnings": len(findings) - len(errors)})
        logger.info("narrative review round %d: %d errors, %d warnings", rnd, len(errors), len(findings) - len(errors))
        if not errors or not do_repair or rnd == max_rounds:
            break
        for s in segments:
            s["_cadence"] = cadence
        before = {s["target"]: s for s in segments}
        errs_before = {t: sum(1 for f in findings if f.get("target") == t and f.get("severity") == "error") for t in before}
        changed: set = set()
        n = await _repair_with_cadence(db, cadence, period_label, segments, findings, ledger, organisation,
                                       changed=changed)
        rounds_run += 1
        if n == 0:
            break
        pending_revert = (before, errs_before, changed)
        continue
    try:
        findings += await finish_displays(db, cadence, period_label, payload, ledger, organisation,
                                          extra_numbers=[n_scen, n_tail, len(ledger)])
    except Exception as e:
        # finish_displays writes display sentences before it judges them; an
        # exception between the write and the judge would send unreviewed
        # slide sentences to render. It blocks, it does not pass (19 Oct 2026).
        logger.warning("narrative review: display sentences failed: %s", e)
        findings.append(_review_failed(f"The display-sentence check failed ({str(e)[:200]}), so display "
                                       "sentences written in this run were not reviewed."))
    errors = [f for f in findings if f.get("severity") == "error"]
    locked_targets = {s["target"]: s["path"] for s in segments if s.get("locked")}
    blocking = _blocking_messages(errors, locked_targets)
    result = {"verdict": "blocked" if errors else "clear", "rounds": rounds_run,
              "errors": len(errors), "warnings": len(findings) - len(errors),
              "blocking": blocking,
              "history": history, "findings": _stored_findings(findings),
              "at": datetime.now(timezone.utc).isoformat()}
    try:
        db.facade.patch_brief_field(cadence, period_label, path="narrative_review", value=result,
                                    edited_by="narrative-review", lock=None)
    except Exception as e:
        logger.warning("narrative review: could not persist result: %s", e)
    return result


async def finish_displays(db, cadence: str, period_label: str, payload: dict, ledger: Dict[str, dict],
                          organisation: dict, *, extra_numbers: List = (), passes: int = 3) -> List[dict]:
    """Write the display sentence of every long tension body, then check
    each one against the ledger (preflight) and against its own body (the
    judge, which sees the body and flags only what the display adds). A
    display with an error is rewritten with the finding as feedback; after
    ``passes`` it is dropped and the slide cuts the body at a clause
    boundary. Returns the dropped displays' findings as warnings.

    A locked display is never rewritten or dropped. Its errors come back as
    errors, so they block the build like any other locked segment (19 Oct
    2026: the rewrite loop used to save over locked displays)."""
    from app.services.wiley_bundle_supervisor import _load_items_for_period, ensure_tension_displays
    problems: Dict[str, str] = {}
    advisory: List[dict] = []
    locked_errors: List[dict] = []
    bad_segs: List[dict] = []
    for rnd in range(passes):
        items = await _load_items_for_period(cadence, period_label)
        n = await ensure_tension_displays(db, items, problems=problems)
        items = await _load_items_for_period(cadence, period_label)
        # Strict read: the facade getter returns {} on a failed query, which
        # would make every hand-locked display look unlocked and rewritable.
        synth = _read_synthesis(db, cadence, period_label)
        if synth is None:
            raise RuntimeError(f"no saved brief for {cadence} {period_label}; cannot tell which displays are locked")
        segs = [s for s in _segments(items, payload, synth.get("locked_keys") or [])
                if s["path"].endswith(".display")]
        if not segs:
            return advisory
        for s in segs:
            s["_period"] = period_label
        pre = preflight(segs, ledger, extra_numbers=extra_numbers)
        jud = await judge(segs, ledger, organisation)
        f = _merge(pre, jud, [e for lt in ledger.values() for e in (lt.get("events") or [])],
                   scen_all=[sc for lt in ledger.values() for sc in (lt.get("scenarios") or [])])
        errors = [x for x in f if x.get("severity") == "error"]
        locked = {s["target"] for s in segs if s.get("locked")}
        # A judge that did not answer names no segment; it still blocks.
        locked_errors = [x for x in errors if x.get("target") in locked or x.get("target") == "*"]
        bad_segs = [s for s in segs if not s.get("locked") and any(x.get("target") == s["target"] for x in errors)]
        logger.info("narrative review: displays pass %d: %d written, %d with errors, %d locked with errors",
                    rnd, n, len(bad_segs), len({x.get("target") for x in locked_errors}))
        if not bad_segs:
            return advisory + locked_errors
        problems = {}
        for s in bad_segs:
            msgs = [x.get("finding") or "" for x in errors if x.get("target") == s["target"]]
            problems[f"{s['topic']}|{s['tension_idx']}"] = " ".join(msgs)[:600]
        advisory = [dict(x, severity="warning", finding=(x.get("finding") or "") + " [display]")
                    for x in errors if x.get("target") not in locked]
    for s in bad_segs:
        db.facade.patch_topic_summary_field(topic=s["topic"], assessment_id=s["assessment_id"],
                                            path=s["path"], value="", edited_by="narrative-review", lock=None)
    logger.info("narrative review: %d display sentences dropped after %d passes", len(bad_segs), passes)
    return [dict(x, finding=x.get("finding", "") + " [dropped]") for x in advisory] + locked_errors


async def _shorten_segments(db, cadence, period_label, segments, findings) -> int:
    """Length findings go to the display agent: a shorter text of at most
    the cap, every name and figure from the original (display_ok), written
    back as the segment. The repair agent was asked twice and came back
    over the cap both times (eighth review, 16 Oct 2026)."""
    from app.services.wiley_bundle_supervisor import _call_agent, display_ok
    todo = {}
    for f in findings:
        if f.get("severity") != "error" or f.get("check") != "length":
            continue
        seg = next((s for s in segments if s["target"] == f.get("target")), None)
        if not seg or seg.get("locked"):
            continue
        key = next((k for k in _LENGTH_CAPS if seg["path"].startswith(k)), None)
        if not key:
            continue
        max_sent, max_chars = _LENGTH_CAPS[key]
        todo[seg["target"]] = (seg, max_sent, max_chars)
    if not todo:
        return 0
    items = [{"id": t, "name": "", "body": seg["text"], "max_chars": max_chars - 20, "max_words": max(12, (max_chars - 20) // 7),
              "max_sentences": max_sent} for t, (seg, max_sent, max_chars) in todo.items()]
    n = 0
    for attempt in range(2):
        out = await _call_agent("wiley_display_agent", {"items": items})
        got = {x.get("id"): (x.get("display") or "").strip() for x in ((out or {}).get("items") or []) if isinstance(x, dict)}
        still = []
        for it in items:
            seg, max_sent, max_chars = todo[it["id"]]
            new = got.get(it["id"], "")
            if display_ok(new, seg["text"], cap=max_chars) and len(_length_findings(dict(seg, text=new))) == 0:
                try:
                    if seg["kind"] == "topic":
                        db.facade.patch_topic_summary_field(topic=seg["topic"], assessment_id=seg["assessment_id"],
                                                            path=seg["path"], value=new, edited_by="narrative-shorten", lock=None)
                    else:
                        db.facade.patch_brief_field(cadence, period_label, path=seg["path"], value=new,
                                                    edited_by="narrative-shorten", lock=None)
                    n += 1
                except Exception as e:
                    logger.warning("narrative shorten: write failed for %s: %s", seg["target"], e)
            else:
                still.append(dict(it, previous_attempt=new,
                                  problem=f"{len(new)} characters; at most {it['max_chars']} characters and "
                                          f"{it['max_sentences']} sentences, every name and figure from the body"))
        items = still
        if not items:
            break
    logger.info("narrative shorten: %d of %d over-length segments rewritten", n, len(todo))
    return n


async def _repair_with_cadence(db, cadence, period_label, segments, findings, ledger, organisation,
                               changed: Optional[set] = None) -> int:
    """Rewrite the flagged sentences of unlocked segments. A locked segment
    is never sent for repair and never written, so its lock stands; its
    errors stay and block the build (plan: no hand decision is lost)."""
    from app.services.wiley_bundle_supervisor import _call_agent
    changed = changed if changed is not None else set()
    n_short = await _shorten_segments(db, cadence, period_label, segments, findings)
    shortened = {f.get("target") for f in findings if f.get("check") == "length" and f.get("severity") == "error"} if n_short else set()
    changed |= shortened
    findings = [f for f in findings if not (f.get("target") in shortened and f.get("check") == "length")]
    locked = {s["target"] for s in segments if s.get("locked")}
    flagged_targets = {f.get("target") for f in findings if f.get("severity") == "error"} - locked
    flagged = [s for s in segments if s["target"] in flagged_targets]
    if not flagged:
        return n_short
    payload = {"organisation": organisation or {}, "ledger": _agent_ledger(ledger),
               "segments": [{"target": s["target"], "text": s["text"]} for s in flagged],
               "findings": [{k: f.get(k) for k in ("target", "finding", "claim_text", "suggested_fix", "check")}
                            for f in findings if f.get("target") in flagged_targets and f.get("severity") == "error"]}
    out = await _call_agent("wiley_repair_agent", payload)
    # Repair output is model output: an entry whose target or text is not a
    # string is skipped with a log line instead of breaking the dict build.
    segs_out = out.get("segments") if isinstance(out, dict) else None
    repaired = {}
    for s in (segs_out if isinstance(segs_out, list) else []):
        if not isinstance(s, dict) or not isinstance(s.get("target"), str) or not isinstance(s.get("text"), str):
            logger.warning("narrative repair: skipped a repair entry with a bad shape: %.120s", str(s))
            continue
        repaired[s["target"]] = s["text"]
    n = 0
    for seg in flagged:
        new = repaired.get(seg["target"])
        if not isinstance(new, str) or not new.strip() or new.strip() == seg["text"].strip():
            continue
        if len(new) > 1.5 * len(seg["text"]) + 200:
            logger.info("narrative repair: %s grew too much; skipped", seg["target"])
            continue
        if seg["path"] == "exec_summary.letter":
            # The letter has its own gate (five sections, length, banned
            # severity words); a repair must not hand the bundle a letter
            # that gate will reject.
            from app.services.wiley_bundle_supervisor import _letter_defects, _quote_titles_with_banned_words
            titles = [sc.get("name") for lt in ledger.values() for sc in (lt.get("scenarios") or [])]
            titles += [t for lt in ledger.values() for t in (lt.get("tail_risks") or [])]
            new = _quote_titles_with_banned_words(new, titles)
            defects = _letter_defects(new)
            if defects:
                logger.info("narrative repair: letter repair rejected by the letter gate (%s)", "; ".join(defects))
                continue
        try:
            if seg["kind"] == "topic":
                db.facade.patch_topic_summary_field(topic=seg["topic"], assessment_id=seg["assessment_id"],
                                                    path=seg["path"], value=new, edited_by="narrative-repair", lock=None)
                disp = seg["path"][:-4] + "display"
                if (re.match(r"^topic_briefing\.tensions\[\d+\]\.body$", seg["path"])
                        and not any(x.get("locked") for x in segments
                                    if x.get("assessment_id") == seg["assessment_id"] and x["path"] == disp)):
                    db.facade.patch_topic_summary_field(topic=seg["topic"], assessment_id=seg["assessment_id"],
                                                        path=seg["path"][:-4] + "display", value="",
                                                        edited_by="narrative-repair", lock=None)
            elif seg["kind"] == "verdict":
                _write_verdict_field(db, seg["assessment_id"], seg["scenario_idx"], seg["path"], new)
            else:
                db.facade.patch_brief_field(cadence, period_label, path=seg["path"], value=new,
                                            edited_by="narrative-repair", lock=None)
            changed.add(seg["target"])
            n += 1
        except Exception as e:
            logger.warning("narrative repair: write failed for %s: %s", seg["target"], e)
    logger.info("narrative repair: rewrote %d of %d flagged segments", n, len(flagged))
    return n + n_short
