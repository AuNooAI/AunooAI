"""Markdown export of the Wiley quarterly intelligence bundle.

Mirrors the structure of :mod:`forecast_bundle_pptx` but renders to plain
markdown. The intent is reviewer-friendly: a human reads the MD to validate
analytical content quickly, then commits to a full PPTX regeneration.

Public surface: :func:`build_bundle_markdown` — same signature shape as
``build_bundle_pptx`` (returns bytes for direct HTTP streaming).
"""

from __future__ import annotations

from typing import Optional


def _topic_of(item):
    a, _r, _p = item
    return a.get("topic") or "—"


def _cell(text) -> str:
    return str(text if text not in (None, "") else "—").replace("|", "\\|").replace("\n", " ")


def _render_exec_summary(exec_summary: dict, period_label: str) -> str:
    """Front-of-deck Executive Summary letter.

    The wiley_exec_summary_agent emits ``{letter, signoff}`` — single flowing
    paragraph + optional signoff. We accept legacy ``body`` for safety.
    """
    letter = (exec_summary or {}).get("letter") or (exec_summary or {}).get("body") or ""
    signoff = (exec_summary or {}).get("signoff") or f"AunooAI Editorial Team · {period_label}"
    if not letter.strip():
        return ""
    return (
        f"## Executive Summary\n\n"
        f"*{period_label}*\n\n"
        f"{letter.strip()}\n\n"
        f"— {signoff}\n"
    )


def _render_expert_commentary(text: str) -> str:
    if not (text or "").strip():
        return ""
    return f"## Expert View — Emerging Themes\n\n{text.strip()}\n"


def _render_strategic_overview(text: str) -> str:
    if not text:
        return ""
    return f"## Strategic Overview\n\n{text.strip()}\n"


def _render_cross_cutting(themes: list) -> str:
    """Cross-Cutting Themes: agent emits ``{lead, body}`` per item."""
    if not themes:
        return ""
    parts = ["## Cross-Cutting Themes\n"]
    for t in themes:
        lead = (t.get("lead") or t.get("name") or t.get("headline") or "—").strip()
        body = (t.get("body") or t.get("description") or "").strip()
        # lead is a 5-8 word lead phrase ending with a period — use it as the
        # bold opener of each paragraph (matches the slide treatment).
        parts.append(f"**{lead}** {body}\n")
    return "\n".join(parts)


def _render_decision_framework(items: list) -> str:
    """Executive Decision Framework: agent emits ``{headline, body}``, 3 items."""
    if not items:
        return ""
    parts = ["## Executive Decision Framework\n"]
    for i, d in enumerate(items, 1):
        headline = (d.get("headline") or d.get("question") or "").strip()
        body = (d.get("body") or d.get("rationale") or "").strip()
        parts.append(f"{i}. **{headline}** — {body}\n")
    return "\n".join(parts)


def _render_briefing(assessment: dict) -> str:
    briefing = ((assessment.get("summary") or {}).get("topic_briefing")) or {}
    if not briefing or not briefing.get("lede"):
        return ""
    headline = briefing.get("headline") or ""
    lede = (briefing.get("lede") or "").strip()
    iv = (briefing.get("intelligence_view") or "").strip()
    tensions = briefing.get("tensions") or []

    parts = ["### Briefing Synthesis\n"]
    if headline:
        parts.append(f"*{headline}*\n")

    if tensions:
        parts.append("#### The Ecosystem at a Crossroads\n")
        for t in tensions[:3]:
            name = (t.get("name") or "").strip()
            body = (t.get("body") or "").strip()
            parts.append(f"- **{name}** — {body}")
        parts.append("")

    parts.append("#### The Aunoo Intelligence View\n")
    if lede:
        parts.append(lede + "\n")
    if iv:
        parts.append(iv + "\n")
    return "\n".join(parts)


def _render_recommendations(assessment: dict) -> str:
    recs = ((assessment.get("summary") or {}).get("strategic_recommendations")) or []
    if not recs:
        return ""
    parts = ["### Strategic Recommendations\n"]
    for i, r in enumerate(recs[:3], 1):
        headline = (r.get("headline") or "").strip()
        rationale = (r.get("rationale") or "").strip()
        horizon = (r.get("horizon") or "6-18 months").strip()
        parts.append(f"{i}. **{headline}**  _({horizon})_\n\n   {rationale}\n")
    return "\n".join(parts)


def _render_next_steps(assessment: dict) -> str:
    steps = ((assessment.get("summary") or {}).get("next_steps")) or []
    if not steps:
        return ""
    parts = ["### Next Steps\n"]
    for i, step in enumerate(steps[:3], 1):
        cat = (step.get("category") or "").strip()
        action = (step.get("action") or "").strip()
        parts.append(f"{i}. **{cat}** — {action}")
    parts.append("")
    return "\n".join(parts)


def _render_scenario_table(rows: list) -> str:
    """One line per scenario from the shared evidence rows
    (wiley_evidence_state.scenario_rows), so the counts, the state and the
    coverage match the deck and the HTML. No verdict, no net rate and no
    consensus drift: the baselines are AI estimates unless measured."""
    if not rows:
        return ""
    parts = ["### Scenario Evidence\n"]
    # "Counted from" says whether the counts are the evidence pack or the
    # linked events; the cross-format check reads it back.
    parts.append("| Scenario | Horizon | Evidence | Supporting | Challenging | Counted from | Search coverage "
                 "| Baseline |")
    parts.append("|---|---|---|---|---|---|---|---|")
    for r in rows:
        parts.append(f"| {_cell(r['scenario'])} | {_cell(r.get('horizon'))} | {_cell(r['label'])} | "
                     f"{r['n_support']} | {r['n_challenge']} | {_cell(r.get('counts_label') or 'Linked events')} | "
                     f"{_cell(r['coverage_short'])} | {_cell(r.get('basis_short'))} |")
    parts.append("")
    for r in rows:
        line = f"- **{r['scenario']}.** {r['text']}"
        if r.get("basis_text"):
            line += f" Baseline: {r['basis_text']}."
        parts.append(line)
    parts.append("")
    return "\n".join(parts)


def _render_register(publication: dict) -> str:
    """The scenario assessment register: one line per scenario, exactly as
    the snapshot words it, so the cross-format check can read it back."""
    from app.services.wiley_publication import register_lines
    lines = register_lines(publication)
    if not lines:
        return ""
    return "\n".join(["## Scenario assessments\n",
                      "_The verified assessment of each scenario. Counts describe the evidence; "
                      "they are not verdicts._\n"] + [f"- {ln}" for ln in lines] + [""])


def _render_evidence_index(publication: dict) -> str:
    """Each evidence id the register cites, resolved to its event, date,
    source and passage, from the snapshot's frozen events."""
    from app.services.wiley_evidence_state import evidence_index_lines
    lines = evidence_index_lines(publication)
    if not lines:
        return ""
    return "\n".join(["## Evidence index\n",
                      "_Each evidence id the assessments cite, with its event, date, source and passage._\n"]
                     + [f"- {ln}" for ln in lines] + [""])


def _render_black_swans(eos: list) -> str:
    if not eos:
        return ""
    parts = ["### Black Swans & Wild Cards\n"]
    for s in eos[:6]:
        cat = (s.get("category") or "wild_card").replace("_", " ").title()
        title = (s.get("title") or "(untitled)").strip()
        desc = (s.get("description") or s.get("subtitle") or "").strip()
        impact = s.get("impact_rating")
        prob = s.get("probability")
        horizon = s.get("time_horizon") or ""
        meta = []
        if impact is not None:
            try:
                meta.append(f"Impact {int(round(float(impact)))}/10")
            except Exception:
                pass
        if prob is not None:
            try:
                meta.append(f"Probability {int(round(float(prob) * 100))}%")
            except Exception:
                pass
        if horizon:
            meta.append(horizon)
        meta_s = "  ·  ".join(meta)
        parts.append(f"- **[{cat}] {title}**  _{meta_s}_  \n  {desc}")
    parts.append("")
    return "\n".join(parts)


def _render_review_block(verdict: Optional[str], findings: Optional[list]) -> str:
    if not findings:
        return ""
    errors = [f for f in findings if f.get("severity") == "error"]
    warns = [f for f in findings if f.get("severity") == "warning"]
    if verdict == "approved" and not errors and not warns:
        return ""
    parts = ["## Reviewer Findings\n"]
    parts.append(f"**Verdict:** `{verdict or 'unknown'}`  ·  errors={len(errors)} warnings={len(warns)}\n")
    if errors:
        parts.append("### Errors (blocking)\n")
        for f in errors:
            stage = f.get("stage") or ""
            artefact = f.get("artefact_key") or ""
            finding = (f.get("finding") or "").strip()
            fix = (f.get("suggested_fix") or "").strip()
            parts.append(f"- **{stage} · {artefact}** — {finding}")
            if fix:
                parts.append(f"  - Suggested fix: {fix}")
        parts.append("")
    if warns:
        parts.append("### Warnings\n")
        for f in warns:
            stage = f.get("stage") or ""
            artefact = f.get("artefact_key") or ""
            finding = (f.get("finding") or "").strip()
            parts.append(f"- **{stage} · {artefact}** — {finding}")
        parts.append("")
    return "\n".join(parts)


def build_bundle_markdown(
    items: list,
    *,
    period_label: str,
    cadence: str,
    updates_only: bool = False,
    bundle_synthesis: Optional[dict] = None,
    eos_per_topic: Optional[dict] = None,
    review_findings: Optional[list] = None,
    review_verdict: Optional[str] = None,
    events_by_topic: Optional[dict] = None,
    publication: Optional[dict] = None,
) -> bytes:
    """Render the bundle to markdown bytes (UTF-8).

    Same arguments as :func:`forecast_bundle_pptx.build_bundle_pptx` — the
    delivery service passes both through identical assessment / synth data.

    ``events_by_topic`` is the gated event set the deck renders. The
    scenario evidence table needs it; without it the table is left out
    rather than printing counts of zero.

    ``publication`` is the frozen publication snapshot (wiley_publication).
    When given, the scenario rows come from it, not from counting events
    here, and the scenario assessment register is printed.
    """
    from app.services.wiley_evidence_state import scenario_rows
    synth = bundle_synthesis or {}
    # A caller may pass the saved synthesis row or its payload; read the
    # payload either way, as the deck and the HTML do.
    synth = synth.get("payload") or synth
    rows_by_topic: dict = {}
    if publication is not None:
        from app.services.wiley_publication import frozen_rows
        for r in frozen_rows(publication):
            rows_by_topic.setdefault(r["topic"], []).append(r)
    elif events_by_topic is not None:
        for r in scenario_rows(items, events_by_topic, synth.get("coverage") or {}):
            rows_by_topic.setdefault(r["topic"], []).append(r)
    eos_per_topic = eos_per_topic or {}
    topics = [_topic_of(it) for it in items]

    blocks: list[str] = []

    # ── Cover ──
    blocks.append(
        f"# AunooAI · Wiley Horizons Tracker\n\n"
        f"**Period:** {period_label}  ·  **Cadence:** {cadence}"
        f"{'  ·  Updates only' if updates_only else ''}  \n"
        f"**Topics:** {len(topics)}  —  {', '.join(topics)}\n"
    )

    # ── Reviewer summary at top so the reviewer reads it first ──
    review_md = _render_review_block(review_verdict, review_findings)
    if review_md:
        blocks.append(review_md)

    # ── Front matter ──
    blocks.append(_render_exec_summary(synth.get("exec_summary") or {}, period_label))
    blocks.append(_render_expert_commentary(synth.get("expert_commentary") or ""))
    blocks.append(_render_strategic_overview(synth.get("strategic_overview") or ""))
    blocks.append(_render_cross_cutting(synth.get("cross_cutting_themes") or []))
    blocks.append(_render_decision_framework(synth.get("executive_decision_framework") or []))
    if publication is not None:
        blocks.append(_render_register(publication))
        blocks.append(_render_evidence_index(publication))

    # ── Per-topic ──
    # The same per-topic figures the deck's headline slide reads.
    from app.services.wiley_evidence_state import publication_headline, articles_analysed_text
    _by_topic = publication_headline(publication, items).get("by_topic") or {}
    for assessment, _run, _prior in items:
        topic = assessment.get("topic") or "—"
        summary = assessment.get("summary") or {}
        assessed_at = summary.get("assessed_at") or assessment.get("assessed_at") or ""
        _f = _by_topic.get(topic) or {}
        analysed = articles_analysed_text(int(_f.get("articles") or 0), _f.get("articles_in_window"))

        blocks.append(
            f"\n---\n\n## {topic}\n\n"
            f"_Assessed {assessed_at}  ·  {analysed}_\n"
        )
        blocks.append(_render_briefing(assessment))
        blocks.append(_render_scenario_table(rows_by_topic.get(topic) or []))
        blocks.append(_render_recommendations(assessment))
        blocks.append(_render_next_steps(assessment))

        # Black Swans per-topic
        topic_eos = eos_per_topic.get(topic) or []
        blocks.append(_render_black_swans(topic_eos))

    full = "\n".join([b for b in blocks if b])
    return full.encode("utf-8")
