"""Multi-topic bundle PPTX builder for the recurring Wiley delivery pipeline.

Wraps the single-topic builder in :mod:`app.services.forecast_pptx_export` and
glues together a cover slide + a table of contents + per-topic sections
(divider slide + the per-topic deck) into one deliverable.

Used by:
* the on-demand "Generate monthly/quarterly bundle" buttons in the Forecast
  Tracker UI (via ``GET /api/forecast/deliverables/bundle.pptx``)
* the scheduled monthly/quarterly email push from
  :mod:`app.services.wiley_delivery_service`
"""
from __future__ import annotations

from io import BytesIO
from typing import Optional

from pptx import Presentation
from pptx.util import Inches
from pptx.enum.text import PP_ALIGN

from app.compliance.ai_disclosure import pptx_set_marker as _ai_pptx_marker
from app.services.report_branding import brand_eyebrow
from app.services.wiley_evidence_state import articles_analysed, articles_analysed_text

from app.services.forecast_pptx_export import (
    PINK, PINK_DEEP, WHITE, NAVY, SLATE_DARK, SLATE_MID, SLATE_LIGHT,
    SLATE_BLACK, RULE_GRAY, PALE_PINK_1, GREEN_DEEP, RED_DEEP, AMBER_DEEP,
    PALE_GREEN, PALE_RED, BASELINE_COLORS,
    WILEY_TEAL, WILEY_TEAL_LT, WILEY_NAVY, WILEY_BLUE,
    WILEY_CARD_BG, WILEY_BODY, WILEY_MUTED,
    WILEY_BG_COVER, WILEY_BG_SOFT, WILEY_BG_BOKEH, WILEY_BG_SECTION,
    _rect, _text, _add_brand_mark, _add_brand_footer, _add_bg_image,
    _add_exec_summary_slide, _add_whats_changed_slide,
    _add_scenario_slide, _add_surprises_divider, _add_surprise_cluster_slide,
    _diff_assessments, _headline_finding, _short_date, _truncate,
    _add_gap_analysis_matrix_slide, _add_flip_detail_slide,
    _add_briefing_synthesis_slide, _add_key_insights_slide,
    _add_strategic_recommendations_slide, _add_consensus_outlier_slide,
    _add_strategic_overview_slide, _add_five_domains_summary_slide,
    _add_black_swans_slide, _add_cross_cutting_themes_slide,
    _add_executive_decision_framework_slide, _add_next_steps_slide,
    _add_executive_summary_letter_slide, _add_review_pending_banner_slide,
    _add_whats_changed_section_slide, _add_methodology_appendix_slide,
    _add_expert_commentary_slide, _add_assessment_register_slides,
    _prior_baseline_for, _verdict_chip, _baseline_color, _customer_label,
)

import re as _re


def _looks_like_keyword_salad(label: str) -> bool:
    """True for un-relabelled cluster labels like 'ukraine, drug, generic'
    (comma-separated lowercase tokens) that should not surface on a slide."""
    s = (label or "").strip()
    if not s:
        return True
    return bool(_re.fullmatch(r"[a-z0-9][a-z0-9\-]*(?:,\s*[a-z0-9][a-z0-9\-]*){1,5}", s))


def emerging_fallback(items: list) -> list:
    """The largest readable surprise cluster per topic, for "new on the
    watch" when the analyst entered no emerging themes. Ties break on the
    label so the pick does not depend on list order."""
    out = []
    for a, _r, _p in items or []:
        cands = [s for s in (a.get("surprises") or [])
                 if (s.get("label") or "").strip() and not _looks_like_keyword_salad(s.get("label"))]
        cands.sort(key=lambda s: (-(s.get("size") or 0), (s.get("label") or "").strip()))
        if cands:
            out.append(f"{a.get('topic')}: {cands[0]['label'].strip()}")
    return out


def build_bundle_pptx(items: list, *, publication: Optional[dict] = None, **kw) -> bytes:
    """See ``_build_bundle_pptx``. A render from a snapshot pins the
    horizons chart's axis to the year the snapshot was frozen, so the bytes
    do not change with the calendar."""
    from app.services.wiley_three_horizons_viz import pinned_axis_year, snapshot_axis_year
    year = snapshot_axis_year(publication) if publication is not None else None
    with pinned_axis_year(year):
        return _build_bundle_pptx(items, publication=publication, **kw)


def _build_bundle_pptx(
    items: list,
    *,
    period_label: str,
    cadence: str,
    updates_only: bool = False,
    bundle_synthesis: Optional[dict] = None,
    eos_per_topic: Optional[dict] = None,
    events_by_topic: Optional[dict] = None,
    data_quality_note: Optional[str] = None,
    review_findings: Optional[list] = None,
    review_verdict: Optional[str] = None,
    template_path: Optional[str] = None,
    coverage: Optional[dict] = None,
    publication: Optional[dict] = None,
) -> bytes:
    """Build one PPTX deck spanning multiple topics.

    Front-matter order mirrors the Feb 2026 Wiley Horizons deck:

        Cover → Executive Summary → Strategic Overview → Five Strategic Domains
        → Three Horizons Overview → Black Swans → Cross-Cutting Themes → ToC.

    Per topic: Topic divider → Briefing Synthesis → Key Insights →
    Strategic Recommendations → Next Steps → Consensus & Outlier → Gap
    Analysis matrix → Status-changed detail slides (if any flips) →
    Emerging-theme clusters (if new ones since prior).

    Parameters
    ----------
    items
        List of ``(assessment, forecast_run, prior_assessment_or_None)``.
    bundle_synthesis
        Cross-topic LLM artefacts (``strategic_overview``,
        ``cross_cutting_themes``, ``executive_decision_framework``) produced
        by :func:`forecast_narrative.ensure_bundle_synthesis`. Cached per
        ``(cadence, period_label)``.
    eos_per_topic
        ``{topic: [scenario_dict]}`` from a recent ExtremeOutlierService
        scan per topic, produced by :func:`wiley_delivery_service._ensure_eos_for_bundle`.
    template_path
        Optional path to a PPTX file to use as the base presentation. Its
        existing slides are kept at the head of the deck (intro pack), then
        the cover + exec summary + per-topic sections are appended on top.
        The template's ``slide_layouts[6]`` MUST be a BLANK layout — every
        builder helper assumes index 6 is blank. The intro template at
        ``app/static_assets/topic_report_intro.pptx`` has been reordered to
        match.
    publication
        The frozen publication snapshot (wiley_publication). When given, every
        scenario row, event list and coverage record comes from it, nothing is
        counted or classified here, and each topic ends with its scenario
        assessment register.
    """
    if template_path:
        prs = Presentation(template_path)
    else:
        prs = Presentation()
    prs.slide_width = Inches(10.0)
    prs.slide_height = Inches(5.625)

    topics = [(a.get("topic") or "—") for (a, _r, _p) in items]
    synth = bundle_synthesis or {}
    # Search coverage per scenario, written by the directed search into the
    # payload's "coverage" section. Passed explicitly or read from the payload.
    if coverage is None:
        coverage = (synth.get("payload") or synth).get("coverage") or {}
    from app.services.wiley_evidence_state import scenario_rows
    if publication is not None:
        from app.services.wiley_publication import frozen_rows, frozen_row, register_lines
        all_rows = frozen_rows(publication)
    else:
        all_rows = scenario_rows(items, events_by_topic or {}, coverage)

    # ── Front matter (cross-topic), in Wiley deck order ───────────────────
    _add_bundle_cover(prs, period_label, cadence, topics, updates_only=updates_only)
    # When the LLM-as-judge flagged errors but the user downloaded the
    # draft anyway, prepend a banner slide listing the findings so the
    # reader knows the deck is not yet ready to ship.
    if review_verdict == "revision_requested" and review_findings:
        _add_review_pending_banner_slide(prs, review_findings, period_label)
    # NEW: prose Executive Summary letter (slide 2) — addressed-to-the-reader.
    # The stats-style slide below renders as "Headline Findings" so the two
    # don't compete for the "Executive Summary" name.
    _add_executive_summary_letter_slide(prs, synth.get("exec_summary") or {}, period_label)
    # Expert view on emerging themes (analyst-editable; renders only if present).
    _add_expert_commentary_slide(prs, synth.get("expert_commentary") or "", period_label)
    _add_cross_topic_exec_summary(prs, items, period_label, cadence,
                                  updates_only=updates_only,
                                  events_by_topic=events_by_topic,
                                  coverage=coverage, rows=all_rows, publication=publication)
    _add_strategic_overview_slide(prs, period_label, synth.get("strategic_overview") or "")
    # "What's Changed" — the honest replacement for the Tracker scorecard.
    # Named events + scenario drift + emerging themes + press-attention
    # shifts, drawn from the synthesis payload's whats_changed block (events
    # populated by the extraction stage; the other three analyst-editable).
    from app.services.wiley_bundle_supervisor import _prior_period_label
    wc = dict(synth.get("whats_changed") or {})
    # Auto-fill "new on the watch" from the existing surprise clusters when
    # the analyst hasn't entered emerging themes — the data is already
    # computed per topic, so the slide isn't sparse by default. Analyst
    # edits in the editor take precedence (this only fires when empty).
    if not wc.get("emerging"):
        frozen = ((publication or {}).get("tallies") or {}).get("emerging_fallback")
        wc["emerging"] = (list(frozen) if isinstance(frozen, list) else emerging_fallback(items))[:5]
    _tallies = (publication.get("tallies") or {}) if publication is not None else None
    _add_whats_changed_section_slide(
        prs, wc,
        period_label=period_label,
        prior_period_label=_prior_period_label(period_label),
        events_total=(_tallies.get("whats_changed_events_total") if _tallies is not None else None),
    )
    _add_five_domains_summary_slide(prs, items, publication=publication)
    _add_black_swans_slide(prs, eos_per_topic or {})
    _add_cross_cutting_themes_slide(prs, synth.get("cross_cutting_themes") or [], events_by_topic=events_by_topic,
                                    theme_events=(publication.get("theme_events")
                                                  if publication is not None else None),
                                    theme_events_total=(_tallies.get("theme_events_total")
                                                        if _tallies is not None else None))
    _add_executive_decision_framework_slide(prs, synth.get("executive_decision_framework") or [])
    _add_bundle_toc(prs, items, updates_only=updates_only, publication=publication)
    # Three Horizons Overview sits immediately before the per-topic dive so the
    # framework is in the reader's head when they enter Topic 1 (and so the
    # cross-topic horizon map serves as the bridge from cross-cutting analysis
    # to per-topic detail). Previously sat earlier in the cross-topic stack,
    # which left readers re-orienting when topic 1 arrived several slides later.
    _add_three_horizons_overview(prs, items, updates_only=updates_only)

    # ── Per-topic sections ────────────────────────────────────────────────
    for topic_idx, (assessment, forecast_run, prior) in enumerate(items, 1):
        verdicts = [
            v for v in (assessment.get("scenario_verdicts") or [])
            if v.get("verdict_label") != "Done"  # done scenarios suppressed from bundle
        ]
        summary = assessment.get("summary") or {}
        bc_per = ((summary.get("baseline_correction") or {}).get("per_scenario") or {})

        # Events for this topic this cycle — the evidence that tests each
        # scenario's claim. Split per scenario (confirming/countering) at the
        # call site via events_for_scenario.
        topic_events = (events_by_topic or {}).get(assessment.get("topic")) or []

        def _scenario_name(v):
            return ((v.get("top_articles") or {}).get("deck_info") or {}).get("deck_scenario_name") \
                or v.get("scenario_title") or ""

        def _scenario_ev(v):
            if publication is not None:
                r = frozen_row(publication, assessment.get("topic") or "—", _scenario_name(v)) or {}
                return r.get("supporting") or [], r.get("challenging") or []
            from app.services.wiley_event_extraction import events_for_scenario
            return events_for_scenario(topic_events, _scenario_name(v))

        def _scenario_cov(v):
            if publication is not None:
                r = frozen_row(publication, assessment.get("topic") or "—", _scenario_name(v)) or {}
                return r.get("coverage")
            from app.services.wiley_evidence_state import coverage_for, scenario_name_of
            return coverage_for(coverage, assessment.get("topic") or "—", scenario_name_of(v))

        _entries = {}
        if publication is not None:
            for _e in publication.get("scenarios") or []:
                if str(_e.get("topic")).strip().lower() == str(assessment.get("topic") or "—").strip().lower():
                    _entries[str(_e.get("scenario")).strip().lower()] = _e

        def _entry(v):
            return _entries.get(str(_scenario_name(v)).strip().lower())

        _topic_rows = ([r for r in all_rows if r.get("topic") == assessment.get("topic")]
                       if publication is not None else None)
        # The topic's frozen tally (scenarios, not assessed), from the snapshot.
        _tally = ((((publication.get("tallies") or {}).get("topics") or {}).get(assessment.get("topic") or "—")
                   or {"scenarios": 0, "not_assessed": 0}) if publication is not None else None)

        # The window ends at the protocol's as-of date, not the export date.
        from app.services.wiley_evidence_state import window_as_of_dates
        _as_of = window_as_of_dates([{"coverage": _scenario_cov(v)}
                                     for v in (assessment.get("scenario_verdicts") or [])])
        _add_topic_divider(prs, assessment, forecast_run or {}, topic_idx=topic_idx,
                           window_end=_as_of[-1] if _as_of else None)
        # Open every topic section with its own Three Horizons chart so the
        # reader sees the H1/H2/H3 layout for THIS topic before diving into
        # the briefing + scenario detail. The cross-topic overview earlier in
        # the deck still gives the portfolio view; this is the topic view.
        _add_topic_three_horizons_chart(prs, assessment, forecast_run or {}, topic_idx=topic_idx)

        if updates_only and prior:
            if publication is not None:
                # Worked out before the freeze (wiley_publication).
                diff = {"new_surprise_labels": set(((publication.get("new_surprise_labels") or {})
                                                    .get(assessment.get("topic") or "—")) or [])}
            else:
                diff = _diff_assessments(assessment, prior)

            # The Tracker-era "gap analysis matrix" and per-scenario
            # "status changed" (flip-detail) slides are intentionally NOT
            # rendered — they back-tested the futures-cone scenarios against
            # article framing (rejected). The per-trend evidence ledger
            # (consensus basis + confirming/counter events + READ) is the
            # canonical per-scenario view now, in every mode.
            _add_briefing_synthesis_slide(prs, assessment, topic_idx=topic_idx)

            for v in verdicts:
                key = str(v.get("scenario_idx"))
                _conf, _ctr = _scenario_ev(v)
                _add_scenario_slide(prs, v, bc_per.get(key),
                                    confirming_events=_conf, countering_events=_ctr,
                                    topic=assessment.get("topic"),
                                    coverage=_scenario_cov(v), assessment_entry=_entry(v))

            new_surprises = [
                s for s in (assessment.get("surprises") or [])
                if (s.get("label") or "") in diff["new_surprise_labels"]
            ]
            if new_surprises:
                _add_surprises_divider(prs, new_surprises)
                for sur in sorted(new_surprises, key=lambda s: -(s.get("size") or 0)):
                    _add_surprise_cluster_slide(prs, sur)

            # Narrative interpretation AFTER the data.
            _add_key_insights_slide(prs, assessment, prior, events=topic_events, rows=_topic_rows, tally=_tally)
            _add_strategic_recommendations_slide(prs, assessment)
            _add_next_steps_slide(prs, assessment)
        elif updates_only and not prior:
            # No prior snapshot for this topic — previously emitted a
            # "first assessment captured, nothing to compare against"
            # stub. Users found that worse than useless because the
            # topic still has actual content (current verdicts, surprises,
            # briefing) the deck should surface. Fall through to the
            # full-review branch so a single-assessment topic ships the
            # same slides as the full-mode bundle, just without the
            # gap-analysis matrix (which requires a prior to diff
            # against).
            # The per-topic "Executive Summary" status-distribution slide
            # ("WHAT THE BACK-TEST FOUND" + Strengthening/Cooling chips) is
            # retired — the Briefing Synthesis opens each topic with the
            # qualitative read instead.
            _add_briefing_synthesis_slide(prs, assessment, topic_idx=topic_idx)
            for v in verdicts:
                key = str(v.get("scenario_idx"))
                _conf, _ctr = _scenario_ev(v)
                _add_scenario_slide(prs, v, bc_per.get(key),
                                    confirming_events=_conf, countering_events=_ctr,
                                    topic=assessment.get("topic"),
                                    coverage=_scenario_cov(v), assessment_entry=_entry(v))
            surprises = assessment.get("surprises") or []
            if surprises:
                _add_surprises_divider(prs, surprises)
                for sur in sorted(surprises, key=lambda s: -(s.get("size") or 0)):
                    _add_surprise_cluster_slide(prs, sur)
            _add_key_insights_slide(prs, assessment, None, events=topic_events, rows=_topic_rows, tally=_tally)
            _add_strategic_recommendations_slide(prs, assessment)
            _add_next_steps_slide(prs, assessment)
        else:
            # Retired: per-topic status-distribution exec slide + the
            # consensus-drift "what's changed" slide (both back-test
            # framings). Briefing Synthesis opens the topic.
            _add_briefing_synthesis_slide(prs, assessment, topic_idx=topic_idx)
            for v in verdicts:
                key = str(v.get("scenario_idx"))
                _conf, _ctr = _scenario_ev(v)
                _add_scenario_slide(prs, v, bc_per.get(key),
                                    confirming_events=_conf, countering_events=_ctr,
                                    topic=assessment.get("topic"),
                                    coverage=_scenario_cov(v), assessment_entry=_entry(v))
            surprises = assessment.get("surprises") or []
            if surprises:
                _add_surprises_divider(prs, surprises)
                for sur in sorted(surprises, key=lambda s: -(s.get("size") or 0)):
                    _add_surprise_cluster_slide(prs, sur)

        # Each topic closes with its scenario assessment register.
        if publication is not None:
            _add_assessment_register_slides(prs, register_lines(publication, assessment.get("topic") or "—"),
                                            title=f"Scenario assessments — {assessment.get('topic') or '—'}")

    # ── Back-of-deck methodology appendix (the descriptive evidence approach,
    # the retrospective search and coverage, and any data-quality caveat). Always present so the reader can
    # trust and challenge the brief.
    # Each evidence id the register slides cite, resolved to its event.
    if publication is not None:
        from app.services.wiley_evidence_state import evidence_index_lines
        _add_assessment_register_slides(
            prs, evidence_index_lines(publication), title="Evidence index", per_slide=6,
            subtitle="Each evidence id the assessments cite, with its event, date, source and passage.")
    from app.services.wiley_evidence_state import search_method_text
    _rows = all_rows
    _add_methodology_appendix_slide(
        prs, data_quality_note=data_quality_note, search_text=search_method_text(_rows), rows=_rows)

    _ai_pptx_marker(prs)  # EU AI Act Art. 50 machine-readable marker
    buf = BytesIO()
    prs.save(buf)
    buf.seek(0)
    return buf.read()


def _add_cross_topic_exec_summary(prs, items: list, period_label: str, cadence: str, *, updates_only: bool,
                                  events_by_topic: Optional[dict] = None, coverage: Optional[dict] = None,
                                  rows: Optional[list] = None, publication: Optional[dict] = None):
    """One-slide cross-topic headline findings: neutral portfolio facts and
    which scenarios have a verified assessment.

    With ``publication`` the lists come from the snapshot's scenario entries
    (state first, then the key text the register prints), so a blocked,
    missing or out-of-date assessment is listed as not assessed. Link counts
    decide nothing here. Without a publication (the legacy path) the lists
    are the descriptive evidence rows.
    """
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)

    # Full-bleed soft teal background (matches Wiley exec summary)
    _add_bg_image(slide, WILEY_BG_SOFT)

    _text(slide, x=2.0, y=0.5, w=6.0, h=0.5, text="HEADLINE FINDINGS",
          font_size=22, bold=True, color=WILEY_NAVY, align=PP_ALIGN.CENTER)
    sub = f"AunooAI  ·  {period_label} quarterly intelligence briefing"
    _text(slide, x=2.0, y=1.05, w=6.0, h=0.3, text=sub,
          font_size=11, italic=True, color=WILEY_MUTED, align=PP_ALIGN.CENTER)

    # Neutral portfolio facts only. The Tracker-era status-change,
    # off-baseline and biggest-mover figures were removed: they scored the
    # scenarios as a back-test, which the customer rejected.
    # One shared count (frozen tallies when the snapshot has them), so the
    # deck and the Markdown cannot print different figures.
    from app.services.wiley_evidence_state import publication_headline
    figs = publication_headline(publication, items)
    n_topics = int(figs.get("topics") or 0)
    n_scenarios = int(figs.get("scenarios") or 0)
    n_total_articles = int(figs.get("articles") or 0)
    n_window_articles = int(figs.get("articles_in_window") or 0)
    n_total_surprises = int(figs.get("emerging_themes") or 0)

    _rect(slide, x=0.6, y=1.5, w=8.8, h=3.75, fill=WILEY_CARD_BG)
    _rect(slide, x=0.6, y=1.5, w=0.08, h=3.75, fill=WILEY_TEAL)

    y_stats = 1.78
    pairs = [
        ("Topics",          str(n_topics),
         "strategic themes tracked this quarter"),
        ("Scenarios",       str(n_scenarios),
         "future scenarios under watch across all topics"),
        # "N of M" when a run read a sample of its window (plan Step 6).
        ("Articles analysed", f"{n_total_articles:,}",
         "news & research items processed since the last update"
         + (f" (of {n_window_articles:,} in the window)" if n_window_articles > n_total_articles else "")),
        ("Emerging themes", str(n_total_surprises),
         "new patterns that weren't in the original forecast"),
    ]
    inner_w = 8.4
    cell_w = inner_w / len(pairs)
    cx = 0.9
    for label, value, desc in pairs:
        _text(slide, x=cx, y=y_stats, w=cell_w-0.1, h=0.2,
              text=label.upper(), font_size=8, bold=True, color=WILEY_TEAL)
        _text(slide, x=cx, y=y_stats+0.22, w=cell_w-0.1, h=0.42,
              text=value, font_size=22, bold=True, color=WILEY_NAVY)
        _text(slide, x=cx, y=y_stats+0.66, w=cell_w-0.15, h=0.42,
              text=desc, font_size=7.5, color=WILEY_MUTED, line_spacing=1.15)
        cx += cell_w

    _rect(slide, x=0.9, y=3.02, w=inner_w, h=0.012, fill=RULE_GRAY)

    col_y = 3.2
    half = inner_w / 2
    body_y = col_y + 0.66

    def _block(x, head, color, rs, total, line, n_rs=None):
        # ``n_rs``: the frozen count of ``rs`` on the publication path.
        n_rs = len(rs) if n_rs is None else n_rs
        shown = rs[:4]
        cut = f"  (showing {len(shown)} of {n_rs})" if n_rs > len(shown) else ""
        _text(slide, x=x, y=body_y, w=half-0.2, h=0.44,
              text=f"{head} — {n_rs} of {total} scenarios{cut}",
              font_size=9.5, bold=True, color=color, line_spacing=1.05)
        body = [line(r) for r in shown] or ["None this quarter"]
        _text(slide, x=x, y=body_y+0.46, w=half-0.2, h=0.86,
              text="\n".join(f"• {b}" for b in body),
              font_size=9, color=WILEY_BODY, line_spacing=1.3)

    if publication is not None:
        from app.services.wiley_publication import STATE_WORDS
        entries = list(publication.get("scenarios") or [])
        assessed = [e for e in entries if e.get("state") in ("ready", "qualified")]
        # Ready before qualified; then the order the register prints.
        assessed.sort(key=lambda e: 0 if e.get("state") == "ready" else 1)
        not_assessed = [e for e in entries if e.get("state") not in ("ready", "qualified")]
        _text(slide, x=0.9, y=col_y, w=inner_w, h=0.22,
              text="WHAT TO WATCH THIS QUARTER", font_size=10, bold=True, color=WILEY_NAVY)
        _text(slide, x=0.9, y=col_y+0.24, w=inner_w, h=0.34,
              text="Which scenarios have a verified assessment this quarter and which do not. The "
                   "assessment register at the end of each topic gives the state, the evidence counts, "
                   "the coverage and the reason for every scenario.",
              font_size=8.5, italic=True, color=WILEY_MUTED, line_spacing=1.2)

        def _item(e):
            return f"{e.get('topic')} — {e.get('scenario')}: {STATE_WORDS.get(e.get('state'), 'Assessment blocked')}"
        # The figures were frozen with the snapshot (tallies); nothing is counted here.
        tall = (publication.get("tallies") or {}).get("all") or {}
        _block(0.9, "Verified assessments", WILEY_TEAL, assessed, int(tall.get("scenarios") or 0), _item,
               n_rs=int(tall.get("assessed") or 0))
        _block(0.9+half, "Not assessed (blocked, missing or out of date)", AMBER_DEEP, not_assessed,
               int(tall.get("scenarios") or 0), _item, n_rs=int(tall.get("not_assessed") or 0))
        return

    # Legacy path (no publication): the descriptive evidence rows.
    from app.services.wiley_evidence_state import scenario_rows, COVERAGE_SHORT
    if rows is None:
        rows = scenario_rows(items, events_by_topic, coverage)
    challenged = [r for r in rows if r["state"] in ("challenging", "both")]
    empty = [r for r in rows if r["state"] == "none"]
    _text(slide, x=0.9, y=col_y, w=inner_w, h=0.22,
          text="WHAT TO WATCH THIS QUARTER",
          font_size=10, bold=True, color=WILEY_NAVY)
    _text(slide, x=0.9, y=col_y+0.24, w=inner_w, h=0.34,
          text="Where evidence against a scenario has been collected, and where nothing has "
               "been collected yet. Counts describe what was found; they are not verdicts. "
               "Each scenario's evidence slide shows its search coverage.",
          font_size=8.5, italic=True, color=WILEY_MUTED, line_spacing=1.2)
    _block(0.9, "Challenging observations collected", AMBER_DEEP, challenged, len(rows),
           lambda r: f"{r['topic']} — {r['scenario']} ({r['n_challenge']} challenging, {r['n_support']} supporting)")
    _block(0.9+half, "No observations collected yet", SLATE_MID, empty, len(rows),
           lambda r: f"{r['topic']} — {r['scenario']} ({COVERAGE_SHORT[r['coverage_status']].lower()})")


def _add_three_horizons_overview(prs, items: list, *, updates_only: bool):
    """Cross-topic Three Horizons map.

    Three-zone layout on a single slide:
      1. Title + one-line framing.
      2. The canonical curves chart (Bezier paths copied from the web app's
         Future Horizons tab) with this bundle's scenarios plotted as
         numbered dots — numbers run H1 → H2 → H3.
      3. A 3-column legend BELOW the chart pairing each [N] with its
         scenario title and topic, so the slide reads on its own without
         the audience flipping to speaker notes. The full notes are still
         written as a printer-friendly handout.
    """
    from io import BytesIO as _BytesIO
    from pptx.dml.color import RGBColor as _RGB
    from app.services.wiley_three_horizons_viz import (
        collect_scenarios_for_render, render_to_png, build_notes, STROKES,
    )

    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    sw = 10.0

    _add_bg_image(slide, WILEY_BG_BOKEH)

    _text(slide, x=0.5, y=0.18, w=sw-1.0, h=0.40,
          text="Three Horizons Overview", font_size=20, bold=True, color=WILEY_NAVY)
    _text(slide, x=0.5, y=0.58, w=sw-1.0, h=0.22,
          text="H1 fades as H3 emerges; H2 carries the transition. "
               "Numbered markers below match the scenarios listed beneath the chart.",
          font_size=9.5, italic=True, color=WILEY_MUTED)

    # Render the curves + numbered scenario markers in-process. The
    # overview lists 23 scenarios across all topics — too dense for the
    # label-card style, so we keep the numbered-circle marker mode here
    # and pair it with the column legend below. (Per-topic charts use
    # ``mode='cards'`` since their counts are small enough to fit.)
    scenarios = collect_scenarios_for_render(items)
    buf = _BytesIO()
    render_to_png(scenarios, buf, mode="numbered")
    buf.seek(0)
    # Chart height 2.6 in — sized so all 11 H1/H2 scenarios fit the legend
    # below without overflowing into a "+more — see notes" placeholder.
    slide.shapes.add_picture(buf, left=Inches(0.3), top=Inches(0.88),
                             width=Inches(9.4), height=Inches(2.6))

    # ── 3-column legend ───────────────────────────────────────────────
    # Numbers in the legend match the numbered dots on the chart 1:1
    # (same source list, same H1→H2→H3 order).
    HORIZON_LABEL = {
        "h1": "H1 · DECLINING SYSTEM",
        "h2": "H2 · TRANSITION",
        "h3": "H3 · FUTURE VISION",
    }
    rgb_for = {
        k: _RGB(int(v[1:3], 16), int(v[3:5], 16), int(v[5:7], 16))
        for k, v in STROKES.items()
    }
    by_h = {"h1": [], "h2": [], "h3": []}
    for n, s in enumerate(scenarios, 1):
        by_h[s["wave_type"]].append((n, s["title"], s["topic"]))

    # Chart bottom is at 0.88 + 2.6 = 3.48; legend starts just below with a
    # small breathing gap. Sized so 11 + header fits comfortably (max_lines
    # ends up at 12, accommodating up to 11 + an optional "+K more" row).
    legend_top = 3.55
    col_w = 3.1
    col_gap = 0.10
    col_x0 = 0.3
    header_h = 0.22
    body_top = legend_top + header_h + 0.04   # ≈ 3.81
    body_bottom = 5.50
    line_h = 0.135
    max_lines = int((body_bottom - body_top) / line_h)  # = 12

    for i, key in enumerate(("h1", "h2", "h3")):
        col_x = col_x0 + i * (col_w + col_gap)
        # Header: colour swatch + horizon label
        _rect(slide, x=col_x, y=legend_top+0.04, w=0.16, h=0.13, fill=rgb_for[key])
        _text(slide, x=col_x+0.22, y=legend_top, w=col_w-0.22, h=header_h,
              text=HORIZON_LABEL[key], font_size=9, bold=True, color=WILEY_BODY)

        rows = by_h[key]
        if not rows:
            _text(slide, x=col_x, y=body_top, w=col_w, h=line_h,
                  text="(no scenarios in this horizon)",
                  font_size=8, italic=True, color=WILEY_MUTED)
            continue

        # If the column overflows max_lines, last visible row is a "+K more"
        # pointer that still references the speaker notes for the spill.
        visible = rows
        spill = 0
        if len(rows) > max_lines:
            visible = rows[: max_lines - 1]
            spill = len(rows) - len(visible)

        y = body_top
        for (n, title, topic) in visible:
            # Compose the line short enough to fit 3.1" wide at 8pt on ONE
            # line: at this width that's ~46 chars max. Cap the whole string
            # (title + " — " + topic) rather than each part separately, so
            # the budget always lines up with the column width.
            short_topic = (topic or "")
            if len(short_topic) > 14:
                short_topic = short_topic[:13] + "…"
            raw = f"[{n}] {title} — {short_topic}" if short_topic else f"[{n}] {title}"
            # ``_truncate`` multiplies its cap by 4 internally (last-resort
            # safety net for autofit), so it won't actually cut at 46 chars.
            # Do the hard cap inline to fit 3.10" × 8pt on one line.
            MAX = 46
            line = raw if len(raw) <= MAX else raw[: MAX - 1].rstrip() + "…"
            tb = _text(slide, x=col_x, y=y, w=col_w, h=line_h,
                       text=line, font_size=8, color=WILEY_BODY,
                       line_spacing=1.05, shrink_to_fit=False)
            # Disable wrap so anything that still pushes past the column
            # edge gets clipped at the box edge instead of flowing to a
            # second line and overlapping the next entry.
            try:
                tb.text_frame.word_wrap = False
            except Exception:
                pass
            y += line_h
        if spill:
            _text(slide, x=col_x, y=y, w=col_w, h=line_h,
                  text=f"+{spill} more — see speaker notes",
                  font_size=8, italic=True, color=WILEY_MUTED, shrink_to_fit=False)

    # Speaker notes still carry the full, untruncated list as a handout.
    try:
        notes_tf = slide.notes_slide.notes_text_frame
        notes_tf.text = build_notes(scenarios)
    except Exception:
        pass


def _add_topic_three_horizons_chart(prs, assessment: dict, forecast_run: dict, *, topic_idx: Optional[int] = None):
    """Per-topic Three Horizons chart — opens each topic section.

    Mirror of the web app's Future Horizons tab: the same Bezier curves
    with this topic's scenarios placed as small colour-coded title cards
    ON the curves (NOT numbered circles + legend). The chart is the slide.
    """
    from io import BytesIO as _BytesIO
    from app.services.wiley_three_horizons_viz import (
        collect_scenarios_for_render, render_to_png, build_notes,
    )

    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    sw = 10.0
    _add_bg_image(slide, WILEY_BG_BOKEH)

    topic = assessment.get("topic") or "—"
    eyebrow = f"TOPIC {topic_idx} · FUTURE HORIZONS" if topic_idx is not None else "FUTURE HORIZONS"
    _text(slide, x=0.5, y=0.18, w=sw-1.0, h=0.28,
          text=eyebrow, font_size=10, bold=True, color=WILEY_TEAL)
    _text(slide, x=0.5, y=0.42, w=sw-1.0, h=0.42,
          text=topic, font_size=20, bold=True, color=WILEY_NAVY)
    _text(slide, x=0.5, y=0.84, w=sw-1.0, h=0.22,
          text="H1 fades as H3 emerges; H2 carries the transition. "
               "Scenario titles are placed on the curves at their expected timeframe.",
          font_size=9.5, italic=True, color=WILEY_MUTED)

    scenarios = collect_scenarios_for_render([(assessment, forecast_run, None)])
    buf = _BytesIO()
    render_to_png(scenarios, buf)
    buf.seek(0)
    # Chart fills the remaining slide height — no legend below.
    slide.shapes.add_picture(buf, left=Inches(0.2), top=Inches(1.12),
                             width=Inches(9.6), height=Inches(4.30))

    # Speaker notes still carry the scenario list as a printer-friendly handout.
    try:
        slide.notes_slide.notes_text_frame.text = build_notes(scenarios)
    except Exception:
        pass


def _add_no_prior_stub_slide(prs, assessment: dict):
    """Placeholder when no prior snapshot exists yet for a topic.
    Wiley-styled — soft bg, navy band hosting the message."""
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    sw = 10.0
    _add_bg_image(slide, WILEY_BG_SOFT)

    topic = assessment.get("topic") or "—"
    _text(slide, x=0.5, y=0.4, w=sw-1.0, h=0.35,
          text="FIRST SNAPSHOT",
          font_size=11, bold=True, color=WILEY_TEAL)
    _text(slide, x=0.5, y=0.8, w=sw-1.0, h=0.6, text=topic,
          font_size=24, bold=True, color=WILEY_NAVY)

    # Card with the message
    _rect(slide, x=0.5, y=1.7, w=sw-1.0, h=2.4, fill=WILEY_CARD_BG)
    _rect(slide, x=0.5, y=1.7, w=0.08, h=2.4, fill=WILEY_TEAL)

    msg = (
        "This topic's first assessment is captured but there's nothing to "
        "compare it against yet.\n\n"
        "The next bundle that follows another assessment for this topic "
        "will include its full gap analysis with confirmation deltas, status "
        "changes, and emerging-theme tracking."
    )
    _text(slide, x=0.8, y=1.85, w=sw-1.6, h=2.1, text=msg,
          font_size=11, color=WILEY_BODY, line_spacing=1.5)

    summary = assessment.get("summary") or {}
    line = (
        f"Forecast generated {_short_date(summary.get('forecast_generated_at') or '')}    ·    "
        f"Assessed {_short_date(summary.get('assessed_at') or assessment.get('assessed_at'))}    ·    "
        f"{articles_analysed_text(*articles_analysed(assessment))}"
    )
    _text(slide, x=0.5, y=4.4, w=sw-1.0, h=0.3, text=line,
          font_size=9.5, italic=True, color=WILEY_MUTED, align=PP_ALIGN.CENTER)


def _add_bundle_cover(prs, period_label: str, cadence: str, topics: list, *, updates_only: bool):
    """Bundle cover — clean Aunoo black-and-pink layout.

    Full-bleed dark slate (near-black), big pink brand eyebrow from
    REPORT_BRAND_EYEBROW (default "WILEY HORIZONS", so the Wiley tenants
    are unchanged), large white period label, white subtitle, Aunoo brandmark
    top-right. No atmospheric image — relies on the brand contrast.
    """
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    sw = 10.0

    # Full-bleed Aunoo black
    _rect(slide, x=0, y=0, w=sw, h=5.625, fill=WILEY_NAVY)
    # Pink top rule + pink bottom rule for brand framing
    _rect(slide, x=0, y=0, w=sw, h=0.08, fill=WILEY_TEAL)
    _rect(slide, x=0, y=5.55, w=sw, h=0.08, fill=WILEY_TEAL)

    suffix = " · WHAT'S CHANGED" if updates_only else ""
    cadence_label = {
        "monthly":   "Monthly foresight update",
        "quarterly": "Quarterly foresight update",
        "all":       "Strategic foresight update",
    }.get(cadence, "Foresight update")

    _text(slide, x=0.6, y=2.0, w=sw-1.2, h=0.4,
          text=f"{brand_eyebrow()} · FORESIGHT{suffix}",
          font_size=12, bold=True, color=WILEY_TEAL)
    _text(slide, x=0.6, y=2.45, w=sw-1.2, h=1.0, text=period_label,
          font_size=44, bold=True, color=WHITE)
    _text(slide, x=0.6, y=3.45, w=sw-1.2, h=0.4,
          text=cadence_label,
          font_size=15, italic=True, color=WILEY_TEAL_LT)

    # Topic count + Aunoo producer credit
    _text(slide, x=0.6, y=4.4, w=sw-1.2, h=0.3,
          text=f"{len(topics)} {'topic' if len(topics) == 1 else 'topics'}    ·    "
               f"Produced by AunooAI · Contains AI-generated content",
          font_size=11, bold=True, color=WILEY_TEAL_LT, align=PP_ALIGN.CENTER)

    # Aunoo brandmark top-right corner
    _add_brand_mark(slide, x=8.9, y=0.3, w=0.7, h=0.6)


def _add_bundle_toc(prs, items: list, *, updates_only: bool, publication: Optional[dict] = None):
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    sw = 10.0
    _add_bg_image(slide, WILEY_BG_SOFT)

    _text(slide, x=0.5, y=0.22, w=sw-1.0, h=0.45,
          text="Topics in this bundle", font_size=22, bold=True, color=WILEY_NAVY)
    _text(slide, x=0.5, y=0.74, w=sw-1.0, h=0.26,
          text="Each topic carries a Briefing Synthesis, per-trend evidence "
               "ledgers, emerging themes, Key Insights, Recommendations and Next Steps.",
          font_size=9.5, italic=True, color=WILEY_MUTED)

    # Counts come from the frozen register when there is one, as on the
    # Headline Findings slide; nothing is counted here.
    from app.services.wiley_evidence_state import publication_headline
    by_topic = publication_headline(publication, items).get("by_topic") or {}
    y = 1.18
    row_h = 0.58  # six rows must clear the Horizons legend at y=5.28 (16 Oct 2026 review, F05)
    for i, (assessment, _run, _prior) in enumerate(items, 1):
        topic = assessment.get("topic") or "—"
        figs = by_topic.get(topic) or {}
        n_scenarios = int(figs.get("scenarios") or 0)
        n_surprises = int(figs.get("emerging_themes") or 0)
        _n, _m = int(figs.get("articles") or 0), figs.get("articles_in_window")
        evidence = f"{_n:,} of {_m:,}" if _m and _m > _n else f"{_n:,}"
        # Plain-English one-liner so a cold reader grasps the topic's scope —
        # the briefing headline is the writer's own summary of the topic.
        desc = (((assessment.get("summary") or {}).get("topic_briefing") or {})
                .get("headline") or "").strip()

        # Each row in a white card with teal number badge
        _rect(slide, x=0.5, y=y, w=sw-1.0, h=row_h, fill=WILEY_CARD_BG)
        _rect(slide, x=0.5, y=y, w=0.7, h=row_h, fill=WILEY_TEAL)
        _text(slide, x=0.5, y=y+0.12, w=0.7, h=0.36,
              text=str(i), font_size=20, bold=True, color=WHITE,
              align=PP_ALIGN.CENTER)
        _text(slide, x=1.35, y=y+0.03, w=sw-1.95, h=0.25,
              text=_truncate(topic, 80), font_size=12, bold=True, color=WILEY_BODY)
        if desc:
            _text(slide, x=1.35, y=y+0.25, w=sw-1.95, h=0.19,
                  text=_truncate(desc, 105), font_size=8.5, color=WILEY_BODY)
        meta = (
            f"{n_scenarios} scenarios  ·  {n_surprises} emerging themes  ·  "
            f"{evidence} articles"
        )
        _text(slide, x=1.35, y=y+0.41, w=sw-1.95, h=0.15, text=meta,
              font_size=7.5, color=WILEY_MUTED)
        y += row_h + 0.03
        if y > 5.0:
            break

    # Three Horizons legend — the H1/H2/H3 codes on the per-trend ledger slides
    # are unfamiliar to new readers, so explain them once up front.
    _text(slide, x=0.5, y=5.28, w=sw-1.0, h=0.26,
          text="Horizons:  H1 — today's declining system (near-term)   ·   "
               "H2 — transition & innovation   ·   H3 — long-term future vision",
          font_size=8.5, italic=True, color=WILEY_MUTED, align=PP_ALIGN.CENTER)


def _days_between(earlier, later) -> Optional[int]:
    """Whole days from ``earlier`` to ``later``, or None if either is unusable.

    Both sides arrive as ISO strings or datetimes, and one side is often
    timezone-aware while the other is not, so compare on the date alone.
    """
    from datetime import datetime as _dt, date as _date

    def _as_date(v):
        if v is None:
            return None
        if isinstance(v, _dt):
            return v.date()
        if isinstance(v, _date):
            return v
        try:
            return _dt.fromisoformat(str(v).replace("Z", "+00:00")).date()
        except Exception:
            return None

    a, b = _as_date(earlier), _as_date(later)
    if a is None or b is None:
        return None
    return (b - a).days


def _add_topic_divider(prs, assessment: dict, forecast_run: dict, *, topic_idx: Optional[int] = None,
                       window_end: Optional[str] = None):
    """Per-topic section divider — mirrors Wiley deck slide 19. Full-bleed
    soft-teal background with the topic name large and centred, framed by a
    navy band so it reads as a chapter break."""
    blank = prs.slide_layouts[6]
    slide = prs.slides.add_slide(blank)
    sw = 10.0
    _add_bg_image(slide, WILEY_BG_SOFT)

    topic = assessment.get("topic") or "—"

    # Navy band hosting the topic name (Wiley slide 19 style)
    _rect(slide, x=0, y=2.1, w=sw, h=1.5, fill=WILEY_NAVY)
    _rect(slide, x=0, y=2.1, w=sw, h=0.06, fill=WILEY_TEAL)
    # "TOPIC N" eyebrow ties this section back to the numbered ToC.
    if topic_idx is not None:
        _text(slide, x=0.6, y=1.72, w=sw-1.2, h=0.3, text=f"TOPIC {topic_idx}",
              font_size=13, bold=True, color=WILEY_TEAL, align=PP_ALIGN.CENTER)
    _text(slide, x=0.6, y=2.3, w=sw-1.2, h=1.1, text=topic,
          font_size=32, bold=True, color=WHITE, align=PP_ALIGN.CENTER)

    summary = assessment.get("summary") or {}
    forecast_at = summary.get("forecast_generated_at") or forecast_run.get("created_at")
    assessed_at = summary.get("assessed_at") or assessment.get("assessed_at")
    # The run this deck actually visualises. Without it the divider showed
    # only the original forecast and the last assessment — February and May
    # dates on a deck generated in August, with nothing saying the horizons
    # analysis had just been re-run.
    analysed_at = forecast_run.get("created_at")

    parts = []
    if analysed_at:
        parts.append(f"This analysis {_short_date(analysed_at)}")
    if forecast_at and _short_date(forecast_at) != _short_date(analysed_at):
        parts.append(f"Original forecast {_short_date(forecast_at)}")
    # Assessments are re-run on their own cadence, so the tracking layer can
    # be months behind the analysis. Say how far behind rather than leaving
    # the reader to subtract two dates.
    # The tracker assessment scores article shares on its own date; the event
    # ledger runs to the export date. Name it so the two dates do not look
    # like a contradiction (16 Oct 2026 round-four review, F07).
    assessed_label = f"Article-share assessment {_short_date(assessed_at)}"
    age_days = _days_between(assessed_at, analysed_at)
    if age_days is not None and age_days >= 30:
        assessed_label += f" ({age_days}d earlier)"
    parts.append(assessed_label)
    # Evidence window: from the forecast date to the as-of date in the search
    # protocol. With no protocol there is no fixed end, so none is printed.
    if forecast_at:
        if window_end:
            parts.append(f"Evidence window {_short_date(forecast_at)} to {_short_date(window_end)}")
        else:
            parts.append(f"Evidence since {_short_date(forecast_at)}")
    line = "    ·    ".join(parts)
    _text(slide, x=0.5, y=3.85, w=sw-1.0, h=0.3, text=line,
          font_size=12, italic=True, color=WILEY_MUTED, align=PP_ALIGN.CENTER)
