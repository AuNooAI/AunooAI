"""Word-document renderer for the Wiley quarterly bundle.

Produces a focused executive briefing (not a slide-by-slide dump) modelled
on the human-authored reference ``docs/Wiley_Horizons_Executive_Summary_May2026.docx``:

* Title + period subtitle
* The 5-section exec-summary letter from ``wiley_exec_summary_agent``
  (bolded section headers + body)
* Cross-cutting strategic themes (1 paragraph each)
* Executive Decision Framework (3 leadership priorities)
* Scenario evidence appendix — per topic, each scenario's evidence state,
  supporting and challenging counts, search coverage and baseline, from
  the same rows the deck and the HTML use (wiley_evidence_state)

The PPTX is still the primary artefact for in-meeting presentation. This
docx exists so the same content ships as an emailable briefing without
the slide-design overhead.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime
from io import BytesIO
from typing import Optional

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.oxml import OxmlElement
from docx.shared import Inches, Pt, RGBColor

from app.compliance.ai_disclosure import (
    disclosure_text as _ai_text,
    docx_set_marker as _ai_docx_marker,
)

logger = logging.getLogger(__name__)


# Aunoo / Wiley brand colours mirroring the PPTX palette so the docx
# header rule and section accents read as the same brand.
WILEY_NAVY = RGBColor(0x14, 0x1F, 0x33)
WILEY_TEAL = RGBColor(0xE0, 0x29, 0x6C)  # Aunoo pink — used as accent
WILEY_BODY = RGBColor(0x2A, 0x2D, 0x33)
WILEY_MUTED = RGBColor(0x6B, 0x70, 0x78)


def build_bundle_docx(
    items: list,
    *,
    period_label: str,
    cadence: str,
    updates_only: bool,
    bundle_synthesis: Optional[dict] = None,
    eos_per_topic: Optional[dict] = None,
    review_findings: Optional[list] = None,
    review_verdict: Optional[str] = None,
    events_by_topic: Optional[dict] = None,
    publication: Optional[dict] = None,
) -> bytes:
    """Render the bundle as a Word document — a genuine 3-page executive
    summary, narrative only.

    Per client feedback (Hetzscholdt, Jun 2026): the previous layered
    structure (expert view + cross-cutting themes + decision framework +
    per-topic appendix) reads as cluttered for C-level. The docx is now
    just the executive summary letter as flowing prose — no section
    headers, no chips, no bracketed citations, no inline hyperlinks. The
    deck and the two HTMLs carry the structured detail; this file is the
    narrative briefing.

    After the letter comes a short scenario evidence appendix built from
    ``wiley_evidence_state.scenario_rows`` with ``events_by_topic`` (the
    gated events the deck renders) and the payload's ``coverage``, so the
    counts and coverage match every other output. Without
    ``events_by_topic`` the appendix is left out rather than printing zero
    counts. ``cadence`` and ``eos_per_topic`` are unused.

    ``publication`` is the frozen publication snapshot (wiley_publication).
    When given, the appendix rows come from it rather than from counting
    events here, and the scenario assessment register is printed.
    """
    synth = bundle_synthesis or {}
    # A caller may pass the saved synthesis row or its payload; read the
    # payload either way, as the deck and the HTML do.
    synth = synth.get("payload") or synth
    exec_summary = synth.get("exec_summary") or {}
    strategic_overview = (synth.get("strategic_overview") or "").strip()

    doc = Document()
    _set_default_styles(doc)

    # Cover header: title + period.
    _h1(doc, "Wiley Horizons — Executive Summary")
    sub_period = period_label
    if updates_only:
        sub_period = f"{period_label} update"
    _subtitle(doc, sub_period)
    _hrule(doc)

    # Review-pending notice when applicable — leads the docx so the reader
    # knows the same blocking findings the deck shows.
    if review_verdict == "revision_requested" and review_findings:
        _review_pending_block(doc, review_findings)
        _hrule(doc)

    # Executive summary letter as plain narrative.
    letter = (exec_summary or {}).get("letter") or ""
    body = _strip_artefacts(letter)
    if not body.strip() and strategic_overview:
        body = _strip_artefacts(strategic_overview)
    if body.strip():
        _render_plain_paragraphs(doc, _cap_to_three_pages(body))

    # Signoff footer.
    _hrule(doc)
    signoff = (exec_summary or {}).get("signoff") \
              or f"AunooAI Editorial Team · {period_label}"
    # The agent echoes whatever period string its payload carried, which for a
    # topic report is the internal cache key ("Q3_2026__2cec74a7"). Swap any
    # such token for the human period the header already uses.
    signoff = re.sub(r"\S*__[0-9a-f]{6,}\S*", period_label, signoff)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = p.add_run(f"— {signoff}")
    run.italic = True
    run.font.size = Pt(10)
    run.font.color.rgb = WILEY_TEAL

    if publication is not None:
        from app.services.wiley_publication import frozen_rows, register_lines
        _render_register(doc, register_lines(publication))
        _render_evidence_index(doc, publication)
        _render_scenario_appendix(doc, frozen_rows(publication))
    elif events_by_topic is not None:
        from app.services.wiley_evidence_state import scenario_rows
        _render_scenario_appendix(doc, scenario_rows(items, events_by_topic, synth.get("coverage") or {}))

    # EU AI Act Art. 50 visible disclosure
    dp = doc.add_paragraph()
    drun = dp.add_run(_ai_text())
    drun.italic = True
    drun.font.size = Pt(9)
    drun.font.color.rgb = WILEY_MUTED

    _ai_docx_marker(doc)  # EU AI Act Art. 50 machine-readable marker
    buf = BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.read()


# ── Narrative cleanup ───────────────────────────────────────────────


# Bracketed citations like ``[1]`` / ``[12, 17]`` / ``[3]( http://… )``.
_CITE_RE = re.compile(r"\s*\[(?:\d{1,3})(?:\s*,\s*\d{1,3})*\](?:\([^\)]*\))?")
# Inline markdown link ``[text](url)`` — keep the visible text, drop the URL.
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((?:https?://|www\.)[^\)]+\)")
# Bare URLs anywhere in prose.
_URL_RE = re.compile(r"https?://\S+|www\.\S+", re.IGNORECASE)
# Markdown bold markers we want gone (Pascal: no header artefacts in the doc).
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*", re.DOTALL)
# Markdown list bullets at start of line ("- ", "* ", "1. ") — flatten to prose.
_BULLET_RE = re.compile(r"^\s*(?:[-*•]|\d+\.)\s+", re.MULTILINE)
# Generic section-header lines a model might still emit (e.g. "## Bottom line")
# or trailing-colon labels at start of a paragraph ("Bottom line:").
_MD_HEADING_RE = re.compile(r"^\s*#{1,6}\s+.*$", re.MULTILINE)


def _strip_artefacts(text: str) -> str:
    """Strip citations, links, and Markdown artefacts from the letter so
    the docx reads as plain executive prose.

    Removes: ``[N]`` citation markers, ``[text](url)`` links (keeps the
    visible text), bare URLs, ``**bold**`` markers, ``## headings``, and
    leading bullet markers. Multiple resulting blank lines are collapsed.
    """
    if not text:
        return ""
    out = text
    out = _MD_LINK_RE.sub(r"\1", out)         # [text](url) → text
    out = _CITE_RE.sub("", out)                # drop [1], [3,7] …
    out = _URL_RE.sub("", out)                 # drop bare URLs
    out = _MD_HEADING_RE.sub("", out)          # drop ## Heading lines
    out = _BOLD_RE.sub(r"\1", out)             # **x** → x
    out = _BULLET_RE.sub("", out)              # leading "- " / "* " stripped
    # Collapse 3+ newlines to a paragraph break, trim trailing spaces.
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


# Roughly the count that fills three Letter pages at 11pt Calibri with the
# default 1.0"/0.8" margins set in ``_set_default_styles``. The exec-summary
# letter sits well under this today (~400 words); the cap is a safety net
# in case the agent drifts longer.
_MAX_WORDS_THREE_PAGES = 1500


def _cap_to_three_pages(text: str) -> str:
    """Truncate the letter to roughly three pages of prose if the agent
    over-runs. Cuts on a paragraph boundary so the last paragraph isn't
    cut mid-sentence; falls back to a word-count cut when paragraphs are
    huge.
    """
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    out: list[str] = []
    used = 0
    for para in paragraphs:
        wc = len(para.split())
        if used + wc > _MAX_WORDS_THREE_PAGES and out:
            break
        out.append(para)
        used += wc
    return "\n\n".join(out) if out else text


def _render_plain_paragraphs(doc: Document, body: str) -> None:
    """Render ``body`` as plain prose — one Word paragraph per ``\\n\\n``
    block, single body font, no bold, no inline hyperlinks. Replaces the
    earlier renderer that translated ``**section**`` into bold runs."""
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body or "") if p.strip()]
    for para_text in paragraphs:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(8)
        # Single newlines inside a paragraph become spaces (the docx
        # renderer doesn't need a soft break — paragraph flow handles it).
        clean = re.sub(r"\s+", " ", para_text).strip()
        r = p.add_run(clean)
        r.font.size = Pt(11)
        r.font.color.rgb = WILEY_BODY


# ── Document-level helpers ──────────────────────────────────────────


def _set_default_styles(doc: Document) -> None:
    """Set a clean default body font + margins. Word's defaults give a
    weird Calibri 11 + huge top margin; this aligns to the docx reference."""
    section = doc.sections[0]
    section.top_margin = Inches(0.8)
    section.bottom_margin = Inches(0.8)
    section.left_margin = Inches(1.0)
    section.right_margin = Inches(1.0)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(11)
    normal.font.color.rgb = WILEY_BODY


def _h1(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(22)
    run.font.color.rgb = WILEY_NAVY


def _h2(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(8)
    p.paragraph_format.space_after = Pt(4)
    run = p.add_run(text)
    run.bold = True
    run.font.size = Pt(14)
    run.font.color.rgb = WILEY_NAVY


def _subtitle(doc: Document, text: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run(text)
    run.italic = True
    run.font.size = Pt(11)
    run.font.color.rgb = WILEY_MUTED


def _para(doc: Document, text: str, *, italic: bool = False) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(8)
    run = p.add_run(text)
    run.italic = italic
    run.font.size = Pt(11)
    run.font.color.rgb = WILEY_BODY


def _hrule(doc: Document) -> None:
    """Insert a thin horizontal rule below the previous paragraph by
    setting its bottom border. python-docx doesn't expose horizontal
    rules natively, so we drop in the OOXML."""
    p = doc.add_paragraph()
    pPr = p._p.get_or_add_pPr()
    pBdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), "6")
    bottom.set(qn("w:color"), "E0296C")
    pBdr.append(bottom)
    pPr.append(pBdr)


# ── Body renderers ──────────────────────────────────────────────────


_BOLD_MARKER = re.compile(r"\*\*(.+?)\*\*")


def _render_markdown_paragraphs(doc: Document, body: str) -> None:
    """Render text with **inline bold** and \\n\\n paragraph breaks.

    Mirrors the slide-side renderer so the exec-summary letter from the
    LLM agent renders identically in both formats.
    """
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", body or "") if p.strip()]
    for para_text in paragraphs:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(8)
        cursor = 0
        for m in _BOLD_MARKER.finditer(para_text):
            if m.start() > cursor:
                _append_run(p, para_text[cursor:m.start()], bold=False)
            _append_run(p, m.group(1), bold=True)
            cursor = m.end()
        if cursor < len(para_text):
            _append_run(p, para_text[cursor:], bold=False)


def _append_run(paragraph, text: str, *, bold: bool = False,
                italic: bool = False, color: RGBColor = WILEY_BODY,
                size_pt: float = 11) -> None:
    r = paragraph.add_run(text)
    r.bold = bold
    r.italic = italic
    r.font.size = Pt(size_pt)
    r.font.color.rgb = color


def _render_scenario_appendix(doc: Document, rows: list) -> None:
    """Per topic, one table row per scenario: evidence state, supporting and
    challenging counts, search coverage and baseline. No verdict and no
    tally of "strengthening" or "cooling" scenarios."""
    if not rows:
        return
    _h2(doc, "Scenario evidence")
    if any("assessment_state" in r for r in rows):
        # Publication rows print the register's values.
        _para(doc, "Each row gives the scenario's assessment state, the supporting and challenging items in "
                   "its evidence pack (or its linked events when no assessment ran) and the search coverage, "
                   "as the assessment register states them. Counts describe what was found; they do not say "
                   "whether a forecast is right.", italic=True)
    else:
        _para(doc, "Counts are the observations collected since the forecast in each direction. They describe "
                   "what was found and how far the search ran; they do not say whether a forecast is right.",
              italic=True)
    by_topic: dict = {}
    for r in rows:
        by_topic.setdefault(r["topic"], []).append(r)
    # "Counted from" names what the counts count (evidence pack or linked
    # events); the cross-format check reads it back.
    head = ("Scenario", "Evidence", "Supporting", "Challenging", "Counted from", "Search coverage", "Baseline")
    for topic, trs in by_topic.items():
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(6)
        p.paragraph_format.space_after = Pt(2)
        run = p.add_run(topic)
        run.bold = True
        run.font.size = Pt(12)
        run.font.color.rgb = WILEY_NAVY
        table = doc.add_table(rows=1, cols=len(head))
        table.style = "Table Grid"
        for i, h in enumerate(head):
            cell = table.rows[0].cells[i]
            cell.text = ""
            _append_run(cell.paragraphs[0], h, bold=True, size_pt=9, color=WILEY_NAVY)
        for r in trs:
            vals = (r["scenario"], r["short"], str(r["n_support"]), str(r["n_challenge"]),
                    r.get("counts_label") or "Linked events", r["coverage_short"], r.get("basis_short") or "—")
            cells = table.add_row().cells
            for i, v in enumerate(vals):
                cells[i].text = ""
                _append_run(cells[i].paragraphs[0], v, size_pt=9)


def _render_register(doc: Document, lines: list) -> None:
    """One paragraph per scenario, worded exactly as the publication
    snapshot words it, so the cross-format check can read it back."""
    if not lines:
        return
    _h2(doc, "Scenario assessments")
    _para(doc, "The verified assessment of each scenario. Counts describe the evidence; they are not verdicts.",
          italic=True)
    for ln in lines:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(4)
        _append_run(p, ln, size_pt=9.5)


def _render_evidence_index(doc: Document, publication: dict) -> None:
    """Each evidence id the register cites, resolved to its event, date,
    source and passage, from the snapshot's frozen events."""
    from app.services.wiley_evidence_state import evidence_index_lines
    lines = evidence_index_lines(publication)
    if not lines:
        return
    _h2(doc, "Evidence index")
    _para(doc, "Each evidence id the assessments cite, with its event, date, source and passage.", italic=True)
    for ln in lines:
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(3)
        _append_run(p, ln, size_pt=9)


def _review_pending_block(doc: Document, findings: list) -> None:
    """Render the reviewer's blocking errors as a leading callout."""
    errors = [f for f in findings if f.get("severity") == "error"]
    if not errors:
        return
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(4)
    r = p.add_run("REVIEW PENDING — DO NOT SHIP")
    r.bold = True
    r.font.size = Pt(13)
    r.font.color.rgb = RGBColor(0xC0, 0x1F, 0x1F)
    sub = doc.add_paragraph()
    sub.paragraph_format.space_after = Pt(6)
    sr = sub.add_run(
        f"AunooAI's LLM-as-judge reviewer flagged {len(errors)} blocking "
        f"finding{'' if len(errors) == 1 else 's'} on this bundle."
    )
    sr.italic = True
    sr.font.size = Pt(10)
    sr.font.color.rgb = WILEY_MUTED
    for f in errors[:5]:
        artefact = (f.get("artefact_key") or "").strip()
        finding = (f.get("finding") or "").strip()
        p = doc.add_paragraph()
        p.paragraph_format.space_after = Pt(3)
        head = p.add_run(f"  • {artefact}: ")
        head.bold = True
        head.font.size = Pt(10)
        head.font.color.rgb = RGBColor(0xC0, 0x1F, 0x1F)
        body = p.add_run(finding)
        body.font.size = Pt(10)
        body.font.color.rgb = WILEY_BODY
