"""The contents page and the coverage page of the package (build/front.pptx). Page numbers come from the built parts."""
import subprocess, json
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
pages = lambda f: int([l for l in subprocess.run(["pdfinfo", f], capture_output=True, text=True).stdout.splitlines() if l.startswith("Pages")][0].split()[1])
G = "/home/orochford/tenants/wileytest.aunoo.ai/work/q4_gen/out/"
count = lambda n: len([x for x in json.load(open(G + f"t{n}/corpus.json")) if not x.get("background")])
parts = [("Executive brief", "executive_brief.pdf", None), ("Attacks on Expertise and Peer Review", "build/body/chapter_attacks_on_expertise.pdf", 1), ("Open Science Transition", "build/body/chapter_open_science.pdf", 2),
         ("Patent Cliffs", "build/body/chapter_patent_cliffs.pdf", 3), ("Scientific Publishing", "build/body/chapter_scientific_publishing.pdf", 5), ("US Federal R&D Pullback", "build/body/chapter_us_federal_rd.pdf", 6)]
prs = Presentation(); prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
def text(sl, x, y, w, h, t, size, bold=False, color=(0x1A, 0x1F, 0x36)):
    tb = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)); tf = tb.text_frame; tf.word_wrap = True
    r = tf.paragraphs[0].add_run(); r.text = t; r.font.size = Pt(size); r.font.bold = bold; r.font.color.rgb = RGBColor(*color); r.font.name = "Lato"
MUTED, TEAL = (0x6B, 0x72, 0x80), (0x0F, 0x76, 0x6E)
s1 = prs.slides.add_slide(prs.slide_layouts[6]); text(s1, 0.55, 0.35, 9, 0.5, "Contents", 24, True)
text(s1, 0.55, 0.95, 9, 0.3, "Wiley Horizons · Q4 2026 · articles published 4 August to 9 November 2026", 10, False, MUTED)
p, y, toc = 10, 1.5, [("About Aunoo, the team and the method", 3), ("What this report covers", 9)]
for name, f, _ in parts:
    toc.append((name, p)); p += pages(f)
for name, pg in toc:
    text(s1, 0.55, y, 7.6, 0.3, name, 12); text(s1, 8.3, y, 1.2, 0.3, f"page {pg}", 12, False, MUTED); y += 0.4
text(s1, 0.55, 5.15, 9, 0.3, "Each part keeps its own source numbering and source list.", 8.5, False, MUTED)
s2 = prs.slides.add_slide(prs.slide_layouts[6]); text(s2, 0.55, 0.3, 9, 0.3, "COVERAGE", 10, True, TEAL); text(s2, 0.55, 0.6, 9, 0.5, "What this report covers", 24, True)
text(s2, 0.55, 1.2, 9, 0.3, f"Five topics · {sum(count(n) for *_, n in parts if n)} articles read for the five chapters · published 4 August to 9 November 2026", 11, False, MUTED)
y = 1.75
for name, f, n in parts[1:]:
    text(s2, 0.55, y, 7, 0.3, name, 12); text(s2, 8.3, y, 1.2, 0.3, f"{count(n)} articles", 12, False, MUTED); y += 0.4
text(s2, 0.55, y + 0.25, 8.9, 1.0, "Every figure and quoted passage is checked by a program against its source. Judgments in the executive brief and the chapters were checked against their evidence, "
     "and an editor decided the disputed ones in the brief. Primary sources (filings, results, an official letter, a law) are quoted word for word and dated.", 9.5, False, MUTED)
prs.save("build/front.pptx"); json.dump([{"part": a, "first_page": b} for a, b in toc], open("contents.json", "w"), indent=1); print(toc)
