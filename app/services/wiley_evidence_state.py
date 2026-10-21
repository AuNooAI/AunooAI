"""What the evidence for one Wiley scenario is, in words that claim nothing more.

This replaces ``forecast_pptx_export._calibration_read``. That rule turned raw
event counts plus an AI-estimated baseline into verdicts ("consensus holding",
"the crowd may be wrong", "counter-evidence outweighs"). One supporting event
at a 65% estimate read "the evidence is bearing it out", with no record of
whether anyone had searched for evidence the other way.

The state here is descriptive only. It says which directions of evidence were
collected, how many of each, and what the search coverage was. It never
subtracts one count from the other, never says one side outweighs the other,
and never says a forecast is right or wrong.

Every renderer (PPTX, HTML, the headline lists, the supervisor payload and the
narrative review) reads the same rows from :func:`scenario_rows`, so the counts
and coverage states agree across outputs.
"""
from __future__ import annotations

import json
from typing import Optional

# The four states. Keys are stable; the labels are what readers see.
STATE_LABELS = {
    "supporting": "Supporting observations only",
    "challenging": "Challenging observations only",
    "both": "Observations both ways",
    "none": "No observations collected",
}
# Short forms for chips and table cells.
STATE_SHORT = {
    "supporting": "Supporting only",
    "challenging": "Challenging only",
    "both": "Both ways",
    "none": "None collected",
}

# Coverage statuses written by the directed search (payload["coverage"]).
# "not_recorded" means there is no coverage record at all for the scenario.
COVERAGE_TEXT = {
    "not_run": "the directed search for this scenario has not run",
    "incomplete": "the directed search for this scenario is incomplete",
    "executed_with_limits": "the directed search ran in both directions, within its stated limits",
    "not_recorded": "no search coverage is recorded for this scenario",
}
COVERAGE_SHORT = {
    "not_run": "Search not run",
    "incomplete": "Search incomplete",
    "executed_with_limits": "Searched, with limits",
    "not_recorded": "No coverage record",
}

MEASURED = "measured_source_share"
ESTIMATE = "model_estimate"
UNAVAILABLE = "unavailable"


def _plural(n: int, word: str) -> str:
    return f"{n} {word}" + ("" if n == 1 else "s")


def coverage_status(coverage) -> str:
    """Normalise a coverage record (dict, status string or None) to a status."""
    if isinstance(coverage, dict):
        coverage = coverage.get("status")
    s = str(coverage or "").strip().lower()
    return s if s in COVERAGE_TEXT else "not_recorded"


#: Linked events whose source text nobody checked (source_checked False).
UNCHECKED_LABEL = "reported, source text not checked"


def evidence_state(n_support: int, n_challenge: int, coverage=None, *,
                   n_support_unchecked: int = 0, n_challenge_unchecked: int = 0) -> dict:
    """The evidence state for one scenario.

    Returns ``{"state", "label", "short", "text", "coverage_status",
    "n_support", "n_challenge", "n_support_unchecked",
    "n_challenge_unchecked"}``. Descriptive only: no subtraction, no
    "outweighs", no verdict, whatever the counts or the coverage.

    The counts are source-checked events. Linked events whose source text
    was never checked are counted apart and named; the text never says
    "none collected" while there are any.
    """
    ns = max(0, int(n_support or 0))
    nc = max(0, int(n_challenge or 0))
    us = max(0, int(n_support_unchecked or 0))
    uc = max(0, int(n_challenge_unchecked or 0))
    cov = coverage_status(coverage)
    if ns and nc:
        state = "both"
    elif ns:
        state = "supporting"
    elif nc:
        state = "challenging"
    else:
        state = "none"

    unchecked = (f"{us} supporting and {uc} challenging linked "
                 f"{'report' if us + uc == 1 else 'reports'} ({UNCHECKED_LABEL})") if (us or uc) else ""
    label, short = STATE_LABELS[state], STATE_SHORT[state]
    if state == "none" and unchecked:
        label, short = "Only reports whose source text was not checked", "Unchecked reports only"
        text = (f"No source-checked observations collected since the forecast; {unchecked}; "
                f"{COVERAGE_TEXT[cov]}.")
    elif state == "none":
        if cov == "executed_with_limits":
            text = ("No supporting or challenging observations collected since the forecast; "
                    "the directed search ran in both directions, within its stated limits, and found none.")
        else:
            text = (f"No supporting or challenging observations collected since the forecast; "
                    f"{COVERAGE_TEXT[cov]}, so the empty record says nothing either way yet.")
    else:
        text = (f"{_plural(ns, 'supporting observation')} and {_plural(nc, 'challenging observation')} "
                f"collected since the forecast" + (f", plus {unchecked}" if unchecked else "")
                + f"; {COVERAGE_TEXT[cov]}.")
    return {"state": state, "label": label, "short": short,
            "text": text, "coverage_status": cov, "coverage_short": COVERAGE_SHORT[cov],
            "n_support": ns, "n_challenge": nc, "n_support_unchecked": us, "n_challenge_unchecked": uc}


# ── Baseline provenance ────────────────────────────────────────────────

def _basis_fields(deck_info: Optional[dict]) -> dict:
    """basis_kind and friends, flat on deck_info or nested under
    ``basis_provenance``. A missing kind stays None (unknown)."""
    d = deck_info or {}
    prov = d.get("basis_provenance") if isinstance(d.get("basis_provenance"), dict) else {}
    get = lambda k: d.get(k) if d.get(k) is not None else prov.get(k)  # noqa: E731
    return {
        "pct": d.get("consensus_pct"),
        "kind": (str(get("basis_kind")).strip().lower() if get("basis_kind") else None),
        "as_of": get("basis_as_of"),
        "num": get("basis_numerator"),
        "den": get("basis_denominator"),
    }


def basis_kind(deck_info: Optional[dict]) -> Optional[str]:
    """measured_source_share / model_estimate / unavailable, or None if unknown."""
    return _basis_fields(deck_info)["kind"]


def is_measured(deck_info: Optional[dict]) -> bool:
    """True only for a measured source share with a value."""
    f = _basis_fields(deck_info)
    return f["kind"] == MEASURED and isinstance(f["pct"], (int, float))


def basis_text(deck_info: Optional[dict]) -> Optional[str]:
    """The baseline sentence for a scenario, or None when there is none.

    Only a measured source share may say "N% of sources". An AI estimate says
    so. A value with no recorded provenance is never shown as a measured share.
    """
    f = _basis_fields(deck_info)
    pct = f["pct"]
    if f["kind"] == UNAVAILABLE or not isinstance(pct, (int, float)):
        return None
    p = int(round(float(pct)))
    if f["kind"] == MEASURED:
        frac = ""
        if isinstance(f["num"], (int, float)) and isinstance(f["den"], (int, float)) and f["den"]:
            frac = f" ({int(f['num'])} of {int(f['den'])})"
        return f"{p}% of sources{frac} framed this as likely at forecast time"
    if f["kind"] == ESTIMATE:
        return f"AI estimate at forecast time: {p}%"
    return f"{p}% at forecast time (source not recorded; not a measured share of sources)"


def basis_short(deck_info: Optional[dict]) -> Optional[str]:
    """Compact baseline for chips and table cells: "65% of sources",
    "65% (AI estimate)" or "65% (unverified)"."""
    f = _basis_fields(deck_info)
    pct = f["pct"]
    if f["kind"] == UNAVAILABLE or not isinstance(pct, (int, float)):
        return None
    p = int(round(float(pct)))
    if f["kind"] == MEASURED:
        return f"{p}% of sources"
    if f["kind"] == ESTIMATE:
        return f"{p}% (AI estimate)"
    return f"{p}% (unverified)"


# ── Coverage lookup and the one projection every renderer uses ─────────

def coverage_for(coverage_payload: Optional[dict], topic: str, scenario_name: str):
    """The coverage record for one scenario from ``payload["coverage"]``
    (``{topic: {scenario_name: {...}}}``), matched case-insensitively."""
    by_topic = (coverage_payload or {}).get(topic) if isinstance(coverage_payload, dict) else None
    if not isinstance(by_topic, dict):
        return None
    if scenario_name in by_topic:
        return by_topic[scenario_name]
    want = (scenario_name or "").strip().lower()
    for k, v in by_topic.items():
        if str(k).strip().lower() == want:
            return v
    return None


def _deck_info(v: dict) -> dict:
    """deck_info from a verdict's top_articles, which a raw row may hold as
    a JSON string (the facade parses it; a direct read does not)."""
    ta = v.get("top_articles") or {}
    if isinstance(ta, str):
        try:
            ta = json.loads(ta)
        except ValueError:
            ta = {}
    di = ta.get("deck_info") if isinstance(ta, dict) else None
    return di if isinstance(di, dict) else {}


def scenario_name_of(v: dict) -> str:
    deck_info = _deck_info(v)
    return deck_info.get("deck_scenario_name") or v.get("scenario_title") or "—"


def scenario_row(topic: str, v: dict, topic_events: list, coverage_payload: Optional[dict] = None) -> dict:
    """One scenario's canonical evidence row. ``supporting`` and
    ``challenging`` are source-checked linked events; the linked events whose
    source text nobody checked are kept apart in ``supporting_unchecked`` and
    ``challenging_unchecked`` and labelled as reports, never dropped."""
    from app.services.wiley_event_extraction import events_for_scenario, unchecked_events_for_scenario
    deck_info = _deck_info(v)
    name = scenario_name_of(v)
    evs = [e for e in (topic_events or []) if isinstance(e, dict)]
    sup, cha = events_for_scenario(evs, name)
    usup, ucha = unchecked_events_for_scenario(evs, name)
    cov = coverage_for(coverage_payload, topic, name)
    st = evidence_state(len(sup), len(cha), cov, n_support_unchecked=len(usup), n_challenge_unchecked=len(ucha))
    return {
        "topic": topic, "scenario": name, "scenario_idx": v.get("scenario_idx"),
        "horizon": (v.get("horizon_type") or "").upper(),
        "deck_info": deck_info,
        "basis_pct": (round(float(deck_info["consensus_pct"]), 1)
                      if isinstance(deck_info.get("consensus_pct"), (int, float)) else None),
        "basis_kind": basis_kind(deck_info),
        "basis_text": basis_text(deck_info),
        "basis_short": basis_short(deck_info),
        "supporting": sup, "challenging": cha,
        "supporting_unchecked": usup, "challenging_unchecked": ucha,
        "coverage": cov if isinstance(cov, dict) else None,
        # Live or retrospective, from the record (plan Step 9.2), and the
        # limits the search ran under, for the notes and the HTML drawer.
        "search_timing": search_timing(cov),
        "coverage_label": coverage_label(cov),
        "coverage_limits": coverage_limits(cov),
        **st,
    }


def scenario_rows(items: list, events_by_topic: Optional[dict], coverage_payload: Optional[dict] = None) -> list:
    """Every non-Done scenario across the bundle, in deck order."""
    out = []
    for assessment, _r, _p in items or []:
        topic = assessment.get("topic") or "—"
        evs = (events_by_topic or {}).get(topic) or []
        for v in (assessment.get("scenario_verdicts") or []):
            if v.get("verdict_label") == "Done":
                continue
            out.append(scenario_row(topic, v, evs, coverage_payload))
    return out


def n_of_m(shown: int, total: int, noun: str = "") -> str:
    """"showing 4 of 11" for a capped list; empty when nothing was cut."""
    if total <= shown:
        return ""
    return f"showing {shown} of {total}" + (f" {noun}" if noun else "")


def articles_analysed(assessment: Optional[dict]) -> tuple:
    """(analysed, in window or pool) for an assessment. A full-window run
    (plan Step 6) records ``articles_in_window``; an older sampled run
    records ``evidence_pool_before_sampling``. The second number is None
    when neither is known."""
    a = assessment or {}
    summ = a.get("summary") or {}
    n = int(a.get("evidence_count") or summ.get("articles_analysed") or 0)
    m = summ.get("articles_in_window") if summ.get("full_window") else summ.get("evidence_pool_before_sampling")
    try:
        m = int(m) if m is not None else None
    except (TypeError, ValueError):
        m = None
    return n, m


def headline_figures(items: list) -> dict:
    """The portfolio figures the Headline Findings slide and the Markdown
    topic lines print, worked out in one place from the (frozen) items:
    scenarios not marked Done, articles analysed (and in the window), and
    emerging themes, in total and per topic."""
    by_topic: dict = {}
    for a, _r, _p in items or []:
        a = a or {}
        n, m = articles_analysed(a)
        by_topic[a.get("topic") or "—"] = {
            "scenarios": sum(1 for v in (a.get("scenario_verdicts") or [])
                             if isinstance(v, dict) and v.get("verdict_label") != "Done"),
            "articles": n, "articles_in_window": m,
            "emerging_themes": len(a.get("surprises") or [])}
    t = by_topic.values()
    return {"topics": len(by_topic),
            "scenarios": sum(x["scenarios"] for x in t),
            "articles": sum(x["articles"] for x in t),
            "articles_in_window": sum(x["articles_in_window"] if (x["articles_in_window"] or 0) > x["articles"]
                                      else x["articles"] for x in t),
            "emerging_themes": sum(x["emerging_themes"] for x in t),
            "by_topic": by_topic}


def publication_headline(publication: Optional[dict], items: list) -> dict:
    """Headline figures for a render. A snapshot that froze them
    (``tallies.headline``) is read as is; otherwise they come from the
    items, which on the publication path are the snapshot's frozen items.
    The scenario count is the register's when the snapshot has one."""
    tall = ((publication or {}).get("tallies") or {}) if isinstance(publication, dict) else {}
    figs = tall.get("headline") if isinstance(tall.get("headline"), dict) else headline_figures(items)
    figs = dict(figs)
    reg = tall.get("all") or {}
    if "scenarios" in reg:
        figs["scenarios"] = int(reg.get("scenarios") or 0)
    # Per-topic scenario counts come from the register too, so the topic
    # list and the headline agree.
    reg_topics = tall.get("topics") if isinstance(tall.get("topics"), dict) else {}
    if reg_topics:
        by_topic = {t: dict(v) for t, v in (figs.get("by_topic") or {}).items()}
        for t, v in reg_topics.items():
            if isinstance(v, dict) and "scenarios" in v:
                by_topic.setdefault(t, {"articles": 0, "articles_in_window": None, "emerging_themes": 0})
                by_topic[t]["scenarios"] = int(v.get("scenarios") or 0)
        figs["by_topic"] = by_topic
    return figs


def articles_analysed_text(n: int, m: Optional[int]) -> str:
    """"300 of 2,098 articles analysed" when the run read a sample; plain
    "146 articles analysed" when it read them all or the total is unknown."""
    if m and m > n:
        return f"{n:,} of {m:,} articles analysed"
    return f"{n:,} articles analysed"


def search_timing(coverage) -> Optional[str]:
    """"retrospective" when the record's searches ran after the window
    closed, "live" when they ran while it was open, None with no record.
    A record without the flag is an older look-back run, so retrospective
    (the same default wiley_evidence_search.scenario_coverage uses)."""
    if not isinstance(coverage, dict):
        return None
    flag = coverage.get("retrospective")
    return "live" if flag is False else "retrospective"


def coverage_label(coverage) -> str:
    """The record's own label ("Retrospective search: run after the window
    closed over articles published ..."), or one built from its flag."""
    if not isinstance(coverage, dict):
        return ""
    lab = str(coverage.get("label") or "").strip()
    if lab:
        return lab
    return ("Live search: run while the window was open" if search_timing(coverage) == "live"
            else "Retrospective search: run after the window closed")


def coverage_limits(coverage) -> list:
    """The limits the search ran under, as the record lists them."""
    lim = coverage.get("limits") if isinstance(coverage, dict) else None
    return [str(x) for x in lim if str(x).strip()] if isinstance(lim, list) else []


def coverage_notes(coverage) -> list:
    """Lines for slide notes: the search's timing label and each limit."""
    out = []
    lab = coverage_label(coverage)
    if lab:
        out.append(f"{lab}.")
    lim = coverage_limits(coverage)
    if lim:
        out.append("Search limits:")
        out += [f"- {x}" for x in lim]
    return out


def _timing_of_row(r: dict) -> Optional[str]:
    if r.get("search_timing") in ("live", "retrospective"):
        return r["search_timing"]
    if isinstance(r.get("coverage"), dict):
        return search_timing(r["coverage"])
    if r.get("coverage_status") not in (None, "not_recorded"):
        return "retrospective"
    return None


def _timing_phrase(rows: list) -> str:
    """How the recorded searches ran relative to the window."""
    t = [_timing_of_row(r) for r in rows]
    retro, live = t.count("retrospective"), t.count("live")
    if live and not retro:
        return "while the window was open (a live search)"
    if retro and not live:
        return "after the window closed (a retrospective search)"
    return (f"after the window closed for {retro} of {retro + live} (a retrospective search) and while it was "
            f"open for the other {live} (a live search)")


# A search counts as run only with one of these statuses. "not_run" is a
# real record (a provider not configured, Google CSE dead on wileytest), and
# methodology text must not read it as a search (19 Oct 2026 verifier).
RAN_STATUSES = ("executed_with_limits", "incomplete")


def _row_status(r: dict) -> Optional[str]:
    st = r.get("coverage_status")
    if st is None and isinstance(r.get("coverage"), dict):
        st = r["coverage"].get("status")
    return st


def _search_ran(r: dict) -> bool:
    return _row_status(r) in RAN_STATUSES


def search_method_text(rows: list) -> str:
    """The methodology sentence about the directed search, true to the
    coverage records. "For each scenario we wrote down what would support it
    and what would challenge it, then searched for both" holds only when the
    search ran for every scenario; otherwise the text says how many ran, how
    many are recorded as not run, and that the rest rest on the topic's own
    collected articles. Live or retrospective comes from the records of
    searches that ran, not a constant."""
    rows = rows or []
    total = len(rows)
    ran_rows = [r for r in rows if _search_ran(r)]
    ran = len(ran_rows)
    not_run = sum(1 for r in rows if _row_status(r) == "not_run")
    not_run_text = (f" The search is recorded as not run for {not_run} of {total} scenarios." if not_run else "")
    if total and ran == total:
        return ("For each scenario we wrote down what would support it and what would challenge it, then "
                f"searched for both {_timing_phrase(ran_rows)} within a stated query budget, "
                "recording every query. Each scenario shows its coverage, incomplete or run with limits, "
                f"and lists those limits. The search ran for all {total} scenarios.")
    if not ran:
        return ("No directed search in both directions has run for this brief." + not_run_text +
                " The observations come from the articles collected for each topic, so an empty record "
                "says nothing either way.")
    return (f"A directed search in both directions, run {_timing_phrase(ran_rows)}, ran for "
            f"{ran} of {total} scenarios, and each shows its coverage." + not_run_text +
            f" The other {total - ran} rest on the articles collected for their topic only, so an empty "
            "record there says nothing either way.")


def any_search_ran(rows: list) -> bool:
    """True when the directed search ran for at least one scenario.
    Methodology text that says "how thoroughly we searched" needs one; a
    record that says "not run" is not a search."""
    return any(_search_ran(r) for r in rows or [])


# Older name, kept for callers; it now means a search ran.
any_search_recorded = any_search_ran


def window_as_of_dates(rows: list) -> list:
    """The distinct as-of dates fixed in the search protocols behind the
    coverage records whose search ran (or whose status is not given),
    sorted. Empty when no such record carries a window."""
    out = set()
    for r in rows or []:
        # A protocol whose search did not run did not fix the window.
        if _row_status(r) in ("not_run", "not_recorded"):
            continue
        cov = r.get("coverage") if isinstance(r.get("coverage"), dict) else None
        w = (cov or {}).get("window")
        # HTML trend rows carry the date flat as window_as_of.
        d = (w.get("as_of") if isinstance(w, dict) else None) or r.get("window_as_of")
        if d:
            out.add(str(d)[:10])
    return sorted(out)


def evidence_window_text(rows: list) -> str:
    """The sentence about where the event window ends. It ends at the as-of
    date frozen in the search protocol (plan Step 4.1), not at the export
    date. With no protocol window recorded, it says so instead of naming a
    date."""
    dates = window_as_of_dates(rows)
    if len(dates) == 1:
        return f"The event window runs from the forecast date to {dates[0]}, the as-of date in the search protocol."
    if dates:
        return (f"The event window runs from the forecast date to each search protocol's as-of date "
                f"({dates[0]} to {dates[-1]}).")
    return "No search protocol fixed the window's end date; the events are those collected since the forecast date."


# What's Changed ranking lives in wiley_event_extraction.whats_changed_rank
# (active links only, no letter-actor boost), so there is one copy of the rule.


# ── Evidence ids and the evidence index ─────────────────────────────
#
# The assessment's argument cites events as "E<event id>" (the controller's
# evidence pack). Every format prints those ids, so every format also prints
# which event, date, source and passage each cited id is (review 3, 19 Oct 2026).

def evidence_label(e: dict) -> Optional[str]:
    """``E<id>`` for an event row, the id the argument cites; None without an id."""
    eid = (e or {}).get("id") if isinstance(e, dict) else None
    return f"E{eid}" if eid not in (None, "") else None


def _cited_ids(snap: Optional[dict]) -> list:
    out: list = []
    for s in (snap or {}).get("scenarios") or []:
        for i in (s or {}).get("evidence_ids") or []:
            i = str(i).strip()
            if i and i not in out:
                out.append(i)
    return out


QUOTE_MAX = 300


def _first_quote(e: dict) -> Optional[str]:
    ret = e.get("retrieval")
    if isinstance(ret, str):
        try:
            ret = json.loads(ret)
        except Exception:
            ret = None
    for p in ((ret or {}).get("passages") or []) if isinstance(ret, dict) else []:
        q = (p or {}).get("quote") if isinstance(p, dict) else None
        if q and str(q).strip():
            q = " ".join(str(q).split())
            # A cut quote says it was cut; the audit export holds the whole passage.
            return q if len(q) <= QUOTE_MAX else q[:QUOTE_MAX].rstrip() + "…"
    return None


def evidence_index(snap: Optional[dict]) -> list:
    """One entry per evidence id the snapshot's arguments cite, in citation
    order: the event's statement, date, sources and first passage quote,
    from the events the snapshot froze. An id not among them is listed as
    such, never dropped. Pure; reads the snapshot only.

    Deck events come first. A cited event outside the deck resolves from
    ``cited_events`` (a list of event rows, each with its topic) when the
    snapshot froze one; snapshots frozen before that key existed list such
    an id as not found."""
    by_id: dict = {}
    for topic, evs in ((snap or {}).get("events_by_topic") or {}).items():
        for e in evs or []:
            lab = evidence_label(e) if isinstance(e, dict) else None
            if lab and lab not in by_id:
                by_id[lab] = (topic, e)
    for e in (snap or {}).get("cited_events") or []:
        lab = evidence_label(e) if isinstance(e, dict) else None
        if lab and lab not in by_id:
            by_id[lab] = (e.get("topic") or "—", e)
    out = []
    for cid in _cited_ids(snap):
        if cid not in by_id:
            out.append({"id": cid, "found": False})
            continue
        topic, e = by_id[cid]
        urls = e.get("source_urls") or []
        if isinstance(urls, str):
            urls = [urls]
        statement = " ".join(str(e.get(k) or "").strip() for k in ("actor", "action", "subject")).strip()
        out.append({"id": cid, "found": True, "topic": topic, "statement": " ".join(statement.split()),
                    "date": str(e.get("event_date") or "")[:10] or None, "date_basis": e.get("date_basis"),
                    "sources": [str(u) for u in urls if u], "quote": _first_quote(e)})
    return out


def evidence_index_lines(snap: Optional[dict]) -> list:
    """The evidence index as plain lines, one per cited id, worded the same
    in every format."""
    out = []
    for x in evidence_index(snap):
        if not x.get("found"):
            out.append(f"{x['id']}: not among the events this publication froze; the audit export holds the "
                       "assessment that cites it")
            continue
        # The same words as the HTML explorer: "stated" is the source's own
        # date, and a row with no basis says so.
        basis = {"article": "reported", "inferred": "inferred", "stated": "dated"}.get(
            x.get("date_basis"), "date basis unknown,")
        when = f" ({basis} {x['date']})" if x.get("date") else ""
        src = f" Source: {', '.join(x['sources'][:3])}." if x.get("sources") else " No source URL recorded."
        quote = f" Passage: “{x['quote']}”" if x.get("quote") else ""
        out.append(f"{x['id']}: {x.get('statement') or '(no statement)'}{when} · {x.get('topic')}.{src}{quote}")
    return out
