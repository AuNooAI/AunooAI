"""Full quarterly Word report from the same reader data as the HTML and deck."""
from __future__ import annotations

from collections import Counter
from io import BytesIO
import re
from urllib.parse import urlsplit

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from docx.text.paragraph import Paragraph


def _link(paragraph, label, url):
    relationship = paragraph.part.relate_to(
        url, "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        is_external=True,
    )
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), relationship)
    run = OxmlElement("w:r")
    props = OxmlElement("w:rPr")
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "164A73")
    props.append(color)
    run.append(props)
    text = OxmlElement("w:t")
    text.text = label
    run.append(text)
    link.append(run)
    paragraph._p.append(link)


def _paragraph(document, text, *, style=None):
    paragraph = document.add_paragraph(style=style)
    for index, part in enumerate(re.split(r"(\*\*.*?\*\*)", text or "")):
        if part.startswith("**") and part.endswith("**"):
            paragraph.add_run(part[2:-2]).bold = True
        elif part:
            paragraph.add_run(part)
    return paragraph


def _table(document, headers, rows, widths):
    table = document.add_table(rows=1, cols=len(headers))
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False
    for column, width in zip(table.columns, widths):
        column.width = Cm(width)
    props = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        node = OxmlElement(f"w:{edge}")
        for key, value in (("val", "single"), ("sz", "4"), ("color", "D9D9D9")):
            node.set(qn(f"w:{key}"), value)
        borders.append(node)
    props.append(borders)
    repeat = OxmlElement("w:tblHeader")
    table.rows[0]._tr.get_or_add_trPr().append(repeat)
    for cell, value in zip(table.rows[0].cells, headers):
        cell.text = value
        fill = OxmlElement("w:shd")
        fill.set(qn("w:fill"), "16324F")
        cell._tc.get_or_add_tcPr().append(fill)
        for run in cell.paragraphs[0].runs:
            run.font.bold = True
            run.font.color.rgb = RGBColor(255, 255, 255)
    for number, values in enumerate(rows):
        cells = table.add_row().cells
        for cell, value in zip(cells, values):
            cell.text = str(value)
            if number % 2:
                fill = OxmlElement("w:shd")
                fill.set(qn("w:fill"), "F3F6F8")
                cell._tc.get_or_add_tcPr().append(fill)
    for row in table.rows:
        for cell, width in zip(row.cells, widths):
            cell.width = Cm(width)
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            margins = OxmlElement("w:tcMar")
            for edge in ("top", "left", "bottom", "right"):
                node = OxmlElement(f"w:{edge}")
                node.set(qn("w:w"), "90")
                node.set(qn("w:type"), "dxa")
                margins.append(node)
            cell._tc.get_or_add_tcPr().append(margins)
            for paragraph in cell.paragraphs:
                paragraph.paragraph_format.space_after = Pt(3)
                paragraph.paragraph_format.space_before = Pt(3)
                for run in paragraph.runs:
                    run.font.size = Pt(9)
    spacer = document.add_paragraph().paragraph_format
    spacer.line_spacing = Pt(4)
    spacer.space_after = Pt(0)
    return table


def build_quarterly_report_docx(data: dict) -> bytes:
    """Include all six topics and every scenario, with sources and Q3 mapping."""
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.top_margin = section.bottom_margin = Cm(1.8)
    section.left_margin = section.right_margin = Cm(1.9)
    normal = doc.styles["Normal"]
    normal.font.name = "Calibri"
    normal.font.size = Pt(10.5)
    normal.paragraph_format.space_after = Pt(7)
    normal.paragraph_format.line_spacing = 1.12
    for name, size in (("Title", 25), ("Subtitle", 12), ("Heading 1", 18),
                       ("Heading 2", 13), ("Heading 3", 11)):
        style = doc.styles[name]
        style.font.name = "Calibri"
        style.font.size = Pt(size)
        style.font.color.rgb = RGBColor(0, 0, 0)
        if name.startswith("Heading"):
            style.paragraph_format.keep_with_next = True
            style.paragraph_format.space_before = Pt(12)
            style.paragraph_format.space_after = Pt(6)
    doc.core_properties.title = f"Wiley Horizons Quarterly Report {data['period_label']}"
    doc.core_properties.author = "AunooAI"
    doc.core_properties.subject = "Quarterly evidence briefing and scenario review"
    header = section.header.paragraphs[0]
    header.add_run("WILEY HORIZONS").font.size = Pt(8)
    footer = section.footer.paragraphs[0]
    footer.add_run(f"{data['period_label']}  |  Provisional assessment  |  ")
    page = OxmlElement("w:fldSimple")
    page.set(qn("w:instr"), "PAGE")
    footer._p.append(page)
    for run in footer.runs:
        run.font.size = Pt(8)

    review = data.get("quarter_review") or {}
    _paragraph(doc, f"Wiley Horizons Quarterly Report {data['period_label']}", style="Title")
    _paragraph(doc, f"Evidence window {review.get('window', '')}", style="Subtitle")
    progress = review.get("full_source_review_status", "in_progress")
    if review.get("editorial_revision"):
        _paragraph(doc, f"Editorial edition {review['editorial_revision']}. All scenario assessments are provisional. "
                   "Contains AI-generated content produced by AunooAI.")
    elif progress != "complete":
        _paragraph(doc, "**Working draft. Original-source verification is in progress. "
                       "This document is not approved for circulation.**")
    _paragraph(doc, f"This report covers {len(data['per_topic'])} topics and {len(data['trends'])} scenario assessments. "
                   "The evidence register links each observation to its sources.")

    sources = []
    source_ids = {}

    def cite(paragraph, urls):
        for url in dict.fromkeys(urls):
            if url not in source_ids:
                source_ids[url] = len(sources) + 1
                sources.append(url)
            paragraph.add_run(" ")
            _link(paragraph, f"[{source_ids[url]}]", url)

    def prose(text):
        for part in re.split(r"\n\s*\n", text or ""):
            if part.strip():
                p = _paragraph(doc, part.strip())
                cite(p, references(part))

    def references(text):
        text = text.casefold()
        for term, marker in (
            ("tri-agency", "canadian tri-agency"), ("canada finalized", "canadian tri-agency"),
            ("omb", "u.s. statute"), ("omb", "omb proposal"), ("collins", "sen. collins"),
            ("6.5–16.9%", "2024 conference"), ("147,000", "may 2026 citation"),
            ("underlying stm", "relx trading"), ("logical memory fidelity", "quantinuum logical"),
            ("438", "ibm operation"), ("prolia", "amgen q3"), ("entresto", "novartis q3"),
            ("syndrome-extraction cycle", "quantinuum logical"), ("eliquis generics", "bristol myers squibb sec"),
            ("hiv networks", "nih hiv network"), ("four hiv", "nih hiv network"),
            ("2025 executive order", "federal grant oversight"), ("veterans affairs", "veterans affairs grant review"),
            ("teva", "teva–samsung"), ("$420 million", "teva sec filing"),
            ("circuit packing", "circuit packing"), ("model power grid", "circuit packing"),
            ("packed run", "circuit packing"), ("quantum memory", "quantinuum logical"),
            ("disclosure survey", "oxford university press survey"), ("preprint on ai images", "yang preprint"),
            ("oase+", "oase+ and elsevier"),
            ("oxford piloted", "oxford university press retrieval"), ("oxford university press", "oxford university press retrieval"),
            ("scholar gateway", "wiley scholar gateway"),
            ("initial 700", "cambridge university library"),
            ("november eu expiry", "bristol myers squibb sec"), ("generic entry in poland", "bristol myers squibb sec"),
            ("generic eliquis", "bristol myers squibb sec"), ("elsevier’s stm", "relx trading"),
            ("reviewer-assistant", "springer nature"), ("prototype", "springer nature"),
            ("springer nature", "springer nature"),
            ("arxiv imposed", "arxiv submitter"), ("arxiv capped", "arxiv submitter"), ("eliquis", "bristol myers squibb q3"),
            ("analytical lab", "wiley analytical"), ("pnas", "pnas citation"),
            ("zolgensma", "fda safety"), ("sectigo", "sectigo survey"),
            ("qnu", "indian ministry"), ("cascade", "cascade licensable"),
        ):
            if term in text:
                yield from (url for title, url in review.get("sources", []) if title.casefold().startswith(marker))
        event_terms = {
            "editorial-epa-settlement": ("epa settlement", "epa grants", "terminated university of california research grants"),
            "editorial-ahrq-finding": ("ahrq",),
            "editorial-doe-open-call": ("$400 million",),
            "26674": ("sb 895",),
            "15583": ("alice & bob",),
            "30125": ("leapspace",),
            "12651": ("kamada",),
            "12747": ("pebrilzo",),
        }
        for event in data.get("events", []):
            if any(term in text for term in event_terms.get(event["event_key"], ())):
                yield event["sources"][0]

    doc.add_heading("Executive summary", 1)
    prose(data.get("exec_summary") or "")

    doc.add_heading("Developments in the evidence window", 1)
    for event in (data.get("whats_changed") or {}).get("events", []):
        cite(_paragraph(doc, event, style="List Bullet"), references(event))
    for title, finding, url in review.get("source_updates", []):
        p = _paragraph(doc, f"**{title}.** {finding}")
        cite(p, [url])
    doc.add_heading("Themes to watch", 2)
    for theme in (data.get("whats_changed") or {}).get("emerging", []):
        _paragraph(doc, theme, style="List Bullet")
    doc.add_heading("Six Q3 forecasts and the evidence so far", 1)
    for topic, previous, current, watch in review.get("topics", []):
        doc.add_heading(topic, 2)
        _paragraph(doc, f"**Q3 forecast.** {previous}")
        url = review.get("comparison_sources", {}).get(topic)
        cite(_paragraph(doc, f"**Evidence through 9 November.** {current}"), [url] if url else references(current))
        _paragraph(doc, f"**Evidence needed to test it.** {watch}")
    if review.get("risk_rows"):
        _table(doc, ("Report", "Wildcard", "Impact / 10"),
               review["risk_rows"], (3.5, 11.2, 2.5))
        _paragraph(doc, "Wildcard impact ratings describe hypothetical severity. They do not measure "
                       "the probability that a wildcard will occur.")

    doc.add_heading("Strategic overview", 1)
    prose(data.get("strategic_overview") or "")
    doc.add_heading("Expert commentary", 1)
    prose(data.get("expert_commentary") or "")
    doc.add_heading("Cross cutting themes", 1)
    for theme in data.get("cross_cutting_themes", []):
        doc.add_heading(theme.get("lead") or "Theme", 2)
        prose(theme.get("body") or "")
    doc.add_heading("Executive decision framework", 1)
    for item in data.get("decision_framework", []):
        doc.add_heading(item.get("headline") or "Decision", 2)
        prose(item.get("body") or "")

    for topic_number, topic in enumerate(data.get("per_topic", []), 1):
        name = topic["topic"]
        doc.add_heading(f"Topic {topic_number}  {name}", 1).paragraph_format.page_break_before = topic_number == 1
        doc.add_heading(topic.get("headline") or name, 2)
        prose(topic.get("lede") or "")
        for tension in topic.get("tensions") or []:
            prose(f"**{tension['name']}.** {tension.get('body') or tension.get('display', '')}")
        prose(topic.get("intelligence_view") or "")
        for recommendation in topic.get("recommendations") or []:
            prose(f"**{recommendation.get('headline', 'Recommendation')}.** " + recommendation.get("rationale", ""))
        for trend in (t for t in data["trends"] if t["topic"] == name):
            heading = doc.add_heading(trend["scenario"], 2)
            horizon = _paragraph(doc, f"{trend.get('horizon', '')}  |  Assessment provisional")
            horizon.paragraph_format.keep_with_next = True
            _table(doc, ("For a specific premise", "Against a specific premise", "Context only"),
                   [(trend["n_confirm"], trend["n_counter"], trend["n_context"])],
                   (5.7, 5.7, 5.8))
            _paragraph(doc, "**Evidence reading.** " + trend["read"])
            for label, key, total in (("Evidence for a specific premise", "confirming", trend["n_confirm"]),
                                      ("Evidence against a specific premise", "countering", trend["n_counter"])):
                if not total:
                    continue  # The table above already shows zero for this category.
                rows = trend.get(key, [])[:2]
                _paragraph(doc, f"**{label}.** {len(rows)} of {total} shown.")
                for event in rows:
                    fact = " ".join(str(event.get(k) or "").strip()
                                    for k in ("actor", "action", "subject")).strip()
                    paragraph = _paragraph(doc, f"{fact} — {event.get('display_date') or 'date unverified'}.")
                    cite(paragraph, event.get("sources", [])[:2])
                    _paragraph(doc, event.get("rationale") or "")
            if trend["n_context"]:
                _paragraph(doc, f"{trend['n_context']} context observations are excluded from directional "
                               "totals. Their records and reasons are available in the HTML evidence ledger.")
            related = _paragraph(doc, "**Related Q3 forecast.** "
                                 + (trend.get("q3_forecast") or "No direct Q3 counterpart identified."))
            related.paragraph_format.keep_with_next = True
            trigger = _paragraph(doc, "**What would change the assessment.** "
                       + (trend.get("reassessment_signal") or "Further source-backed evidence is required."))
            if not trend["n_confirm"] and not trend["n_counter"]:
                block = heading._p
                while block is not trigger._p:
                    for element in block.xpath('descendant-or-self::w:p'):
                        Paragraph(element, doc).paragraph_format.keep_with_next = True
                    block = block.getnext()

    doc.add_heading("Evidence coverage and methodology", 1).paragraph_format.page_break_before = True
    prose(review.get("coverage") or "")
    prose(review.get("background_ledger_note") or "")
    prose(data.get("data_quality_note") or "")
    counts = Counter(link["direction"] for event in data["events"] for link in event["links"])
    _table(doc, ("For a specific premise", "Against a specific premise", "Context associations"),
           [(counts["confirms"], counts["counters"], counts["context"])], (5.7, 5.7, 5.8))
    _paragraph(doc, "A single observation can bear on more than one scenario. These totals count "
                   "scenario associations. They are not totals of independent experiments or unique articles.")
    paragraph = doc.add_paragraph()
    if review.get("evidence_url"):
        _link(paragraph, "Complete interactive evidence ledger on Wileytest", review["evidence_url"])
        paragraph.add_run(" (sign-in required).")
    doc.add_heading("Evidence register", 1)
    _paragraph(doc, "Each entry lists the scenario it bears on and the reason for its classification. Numbered links open the original sources.")
    labels = {"confirms": "For a specific premise", "counters": "Against a specific premise", "context": "Context"}
    for topic in data["per_topic"]:
        doc.add_heading(topic["topic"], 2)
        for event in (e for e in data["events"] if e["topic"] == topic["topic"]):
            fact = " ".join(str(event.get(k) or "").strip() for k in ("actor", "action", "subject")).strip()
            paragraph = _paragraph(doc, f"**{event.get('display_date') or 'Undated'}**  {fact}")
            cite(paragraph, event["sources"])
            paragraph.paragraph_format.keep_with_next = True
            for link in event["links"]:
                reason = link["rationale"]
                prefix = f"Source observation: {fact}. Classified as {link['direction']}. "
                _paragraph(doc, f"**{labels[link['direction']]} · {link['scenario']}.** {reason.removeprefix(prefix)}")
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()
