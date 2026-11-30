"""Render the executive brief (brief.json in Q4GEN_BRIEF_OUT, default out/brief) to a slide file and an HTML page.
No model, no database.

    render_brief.py            the final brief. Refused unless every check below holds.
    render_brief.py --draft    renders anything, marked DRAFT on every page

The final brief is refused when:
- brief.json is not what `brief.py build` makes from the inputs, the saved replies and the editor's decisions
  (so a hand edit to a fact, a link, a date or a sentence is caught);
- a model-written item has no reasoning-check result for exactly its text and exactly its evidence;
- a consequential flag has no editor's approval;
- a code check failed, there are not ten developments, or one of the four content sections is missing.

Every block on a page carries the label of its type. Internal files (candidates, flags, check results) are never
written into the output: only brief.pptx and brief.html.
"""
import html, json, os, sys

import paths  # noqa: E402
HERE = paths.HERE
import brief as B  # noqa: E402
OUT = B.OUT
TOPIC = {n: B.C.T.name(n) for n in B.C.T.TOPICS}


def main(argv=None):
    argv = sys.argv if argv is None else argv
    paths.enter_site()
    DRAFT = "--draft" in argv
    b = json.load(open(os.path.join(OUT, "brief.json"), encoding="utf8"))
    def refusals():
        """Why this brief may not be exported as final. Empty when it may."""
        why = []
        canon = lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False)
        if canon(B.build(save_it=False)) != canon(b):
            why.append("brief.json is not what the inputs, the saved replies and the editor's decisions produce: something was edited by hand, or an input changed. Run brief.py build, then the checks.")
            return why
        st = B.status()
        if st["uncovered"]:
            why.append("no reasoning-check result covers the current text and evidence of: " + ", ".join(st["uncovered"]) + " (gate.py run brief --pass 1 and 2, or brief.py recheck)")
        if st["undecided"]:
            why.append(f"{len(st['undecided'])} consequential flag(s) have no editor's approval; see review.html")
        if b.get("failed_code_checks"):
            why.append("code checks failed: " + json.dumps(b["failed_code_checks"], ensure_ascii=False))
        if len(b["stories"]) != 10:
            why.append(f"the brief has {len(b['stories'])} developments, not ten")
        missing = [name for name, ok in (("page one", bool(b.get("page_one"))), ("the publisher comparison (two or more rows)", len(b["deals"]) >= 2),
                                         ("the look back at Q3", bool(b["lookback"]))) if not ok]
        if missing:
            why.append("missing: " + ", ".join(missing))
        return why


    if not DRAFT:
        problems = refusals()
        if problems:
            raise SystemExit("not rendered: " + " | ".join(problems))

    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor

    NAVY, INK, MUTED, TEAL, PINK, RULE = (RGBColor(0x1A, 0x1F, 0x36), RGBColor(0x1F, 0x29, 0x37), RGBColor(0x6B, 0x72, 0x80),
                                          RGBColor(0x0F, 0x76, 0x6E), RGBColor(0xE0, 0x3E, 0x7A), RGBColor(0xD1, 0xD5, 0xDB))
    prs = Presentation()
    prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)


    def box(slide, x, y, w, h, paras):
        """paras: list of (text, size, bold, color, italic). Returns the text box."""
        tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)); tf = tb.text_frame; tf.word_wrap = True
        for k, (t, size, bold, color, italic) in enumerate(paras):
            p = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
            r = p.add_run(); r.text = t; r.font.size = Pt(size); r.font.bold = bold; r.font.italic = italic; r.font.color.rgb = color
            p.space_after = Pt(2)
        return tb


    def page(title, sub=None):
        s = prs.slides.add_slide(prs.slide_layouts[6])
        box(s, 0.45, 0.2, 9.1, 0.5, [(title, 18, True, NAVY, False)])
        if sub:
            box(s, 0.45, 0.66, 9.1, 0.3, [(sub, 9, False, MUTED, True)])
        foot = "Aunoo AI  ·  Q4 2026 executive brief" + ("  ·  DRAFT, NOT FOR DELIVERY" if DRAFT else "")
        box(s, 0.45, 5.32, 9.1, 0.25, [(foot, 7.5, False, MUTED, False)])
        return s


    L = lambda t: (t.upper(), 7.5, True, TEAL, False)       # a type label
    T = lambda t, size=9: (t, size, False, INK, False)
    M = lambda t, size=8: (t, size, False, MUTED, True)     # muted, italic
    GAP = ("", 3, False, INK, False)
    c = b["counts"]
    p1 = b.get("page_one")

    # 1. the question and our answer
    s = page("The question this quarter", "Executive brief  ·  five topics  ·  %d sources, the latest dated %s  ·  %d developments checked against their sources" % (c["sources_read"], b["cutoff"], c["developments"]))
    paras = [(b["question"], 13.5, True, NAVY, False), GAP]
    if p1:
        paras += [L("Our answer (a judgment)"), T(p1["answer"], 10.5), GAP, L("What it rests on (reported; source numbers in the list at the end)")]
        paras += [T("•  " + x["text"] + " " + x["cites"], 9.5) for x in p1["points"]]
        paras += [GAP, L(f"Where {B.CLIENT} stands"), T(p1["wiley"]["text"] + " " + p1["wiley"]["cites"], 9.5), GAP, L(f"The decision for {B.CLIENT}"),
                  T(p1["decision"]["text"], 10), T("First step: " + p1["decision"]["first_step"], 9.5)]
    box(s, 0.45, 1.0, 9.1, 4.25, paras)

    # 2. one development per page
    for k, st in enumerate(b["stories"], 1):
        s = page(st["title"] or st["name"], f"Development {k} of {len(b['stories'])}  ·  {TOPIC[st['topic']]}")
        left = [L("Reported this quarter")]
        for x in st["reported"]:
            left.append(T(x["text"], 8.8))
            for w in x["source_wording"]:
                left.append(M("Source wording: “" + w["passage"] + "”"))
        left.append(GAP); left.append(L("What the sources do not establish"))
        left += [(x["limit"], 8.3, False, INK, True) for x in st["reported"] if x["limit"]]
        if st.get("related_shown"):
            left.append(GAP); left.append(L("Also bears on this (other checked sources)"))
            # The slide holds about 1,700 characters in this column. Related sources are added while they fit; the HTML edition lists all.
            room = 1700 - sum(len(x["text"]) + len(x["limit"]) + sum(len(w["passage"]) for w in x["source_wording"]) for x in st["reported"])
            shown = 0
            for x in sorted(st["related_shown"], key=lambda x: x["kind"] == "Also reported"):      # official and background sources first
                line = f"{x['kind']}: {x['text']}"
                if shown and len(line) > room:
                    break
                left.append((line, 7.6, False, INK, False)); room -= len(line) + 60; shown += 1
            if shown < len(st["related_shown"]):
                left.append(M(f"{len(st['related_shown']) - shown} more checked source{'s' if len(st['related_shown']) - shown != 1 else ''} on this {'are' if len(st['related_shown']) - shown != 1 else 'is'} listed in the HTML edition.", 7.4))
        box(s, 0.45, 1.0, 4.55, 4.3, left)
        right = [L(f"Our reading for {B.CLIENT}"), T(st["reading"], 8.8), GAP, L("What could follow (forecast)"), T(st["forecast"], 8.8), GAP,
                 L(f"Event to check by {st['by']}"), T(st["event"], 8.8),
                 T(f"Likelihood: {st['likelihood']}. {st['why']}", 8.8)]
        if st["basis"]["phrase"]:
            right.append(M(f"Rests on: “{st['basis']['phrase']}” {st['basis']['cites']}", 7.8))
        right += [GAP, L(f"If it happens, for {B.CLIENT}"), T(st["impact"], 8.8), GAP, L(f"Decision for {B.CLIENT}"), T(st["action"], 8.8)]
        box(s, 5.25, 1.0, 4.3, 4.3, right)
        ln = s.shapes.add_connector(1, Inches(5.12), Inches(1.05), Inches(5.12), Inches(5.2)); ln.line.color.rgb = RULE

    # 3. the comparison
    PER = 4
    deal_line = lambda d: d["party"] + (" with " + d["counterparty"] if d["counterparty"] else "") + "  ·  " + d["type"] + (f"  ·  dated {d['when']}" + (", before this quarter" if d.get("earlier") else "") if d.get("when") else "")
    for i in range(0, len(b["deals"]), PER):
        s = page("AI products, partnerships, licences and pilots: who runs the reader's tool" + (" (continued)" if i else ""),
                 "Each row is copied word for word from a checked development. “Not disclosed” means the report did not say; it is not a finding that no term exists.")
        paras = []
        for d in b["deals"][i:i + PER]:
            paras += [(deal_line(d), 10, True, NAVY, False), T(f"Reported: “{d['arrangement']}” {d['cites']}", 8.6),
                      T(f"Reader interface run by: {d['operator'] or 'not stated'}  ·  Status: {B.STATUS_TEXT[d.get('status') or '']}" + (f" (“{d['status_phrase']}”)" if d.get("status") else ""), 8.6),
                      T("Content covered: " + (f"“{d['content']}”" if d["content"] else "not disclosed"), 8.6),
                      T("Attribution or link-back terms: " + (f"“{d['terms']}”" if d["terms"] else "not disclosed"), 8.6), GAP]
        box(s, 0.45, 1.0, 9.1, 4.3, paras)

    # 4. since Q3
    claim_line = lambda x: (("Early signal, not the thing itself" if x["state"] == "early signal" else "Reported since") + f": “{x['phrase']}” {x['cites']}" + ("  This shows it is available. It does not show routine use: no usage figures were reported." if x["state"] == "availability only" else "")
                            if x["phrase"] else "Still open: nothing reported this quarter bears on it.")
    for i in range(0, len(b["lookback"]), 2):
        s = page("Since the Q3 report" + (" (continued)" if i else ""), "What Q3 said, in its own words, set against what has been reported since. Not a score of Q3.")
        paras = []
        for r in b["lookback"][i:i + 2]:
            paras += [(f"{r['title']}  ·  Q3 {r['kind']}  ·  {r['label']}", 9.5, True, NAVY, False), M(r["horizon"], 8.3)]
            for x in r["claims"]:
                paras += [T(f"Q3 said: “{x['part']}”", 8.6), T("     " + claim_line(x), 8.6)]
            paras.append(GAP)
        box(s, 0.45, 1.0, 9.1, 4.3, paras)

    # 5. speculative
    if b["speculative"]:
        s = page("Speculative scenarios", "Unlikely by design. These are not forecasts: each starts from something reported this quarter and asks what would follow if it grew.")
        w = 9.1 / len(b["speculative"])
        for i, sc in enumerate(b["speculative"]):
            box(s, 0.45 + i * w, 1.0, w - 0.15, 4.3, [(sc["title"], 9.5, True, NAVY, False), (TOPIC[sc["topic"]] + "  ·  " + sc["time_horizon"], 7.5, False, MUTED, True),
                                                   L("Starts from (reported)"), T(sc["starts_from"], 8), L("If it grew (speculation)"), T(sc["mechanism"] + " " + sc["endpoint"], 8),
                                                   L("Watch for"), T(sc["watch_for"], 8)])

    # 6. method
    if DRAFT:
        flagged = "The reasoning check has run or will run on this draft; flagged sentences have not yet been decided by an editor."
    else:
        _st = B.status()
        _by = sorted({f["by"] for f in _st["flags"] if f["decision"] == "approve" and f["by"]})
        flagged = (f"A second check read every judgment sentence against the reported facts it rests on, twice. It changes nothing: it flagged {len(_st['flags'])} sentences. "
                   + (f"An editor ({', '.join(_by)}) read the {len(_st['approved'])} flags that mattered and kept those sentences as they stand." if _st["approved"] else "None of the flags needed an editor's decision."))
    s = page("How this brief was made", None)
    box(s, 0.45, 0.9, 9.1, 4.35, [
        L("What is copied and what is judgment"),
        T("“Reported this quarter” and “What the sources do not establish” are copied by a program from summaries of the news that a model wrote from the full article text. "
          "A program checked every figure in those summaries against the articles, and that every quoted passage is in its article word for word.", 9.2),
        T("The comparison table and the look back at Q3 print only phrases a program found word for word in a checked development or in the Q3 report. "
          f"{c.get('background_sources', 0)} primary sources from outside the news collection (filings, an official letter, earlier announcements) are quoted word for word and dated" + ("; where a page could not be downloaded, the note beside it says so." if B.CFG.get("print_how_sources_were_obtained") else "."), 9.2),
        T("The first page, “Our reading”, “What could follow”, the event, its likelihood, its impact and the decisions are our judgment. "
          "Source numbers beside them were added by a program from the developments the writer named.", 9.2),
        T(flagged, 9.2),
        GAP, L("Likelihood and impact"),
        T("Each forecast names one event and a date. The likelihood is a word, not a number, with its reason and the reported fact it rests on. “Unclear” means the reports "
          f"give no basis either way. Impact is stated separately: what the event would mean for {B.CLIENT} if it happens. These judgments have no track record yet; "
          "the next report will say which events happened.", 9.2),
        GAP, L("Numbers"),
        T(f"{c['topics']} topics. {c['sources_read']} sources read, the latest dated {b['cutoff']}: the first reading took up to the first {c.get('first_reading_chars', 10000):,} characters of each article, "
          f"and a second reading went back to {c.get('articles_read_again', 0)} of them for passages on AI deals and revenue, which added {c.get('recovered', 0)} facts. "
          f"{c['developments']} developments kept after checking. {len(b['stories'])} on this brief. "
          f"{len(b['references'])} sources cited here; the list follows.", 9.2)])

    # 7. references
    refs = b["references"]
    for i in range(0, len(refs), 22):
        s = page("Sources cited in this brief" + (" (continued)" if i else ""))
        half = refs[i:i + 22]
        for col, part in enumerate((half[:11], half[11:])):
            box(s, 0.45 + col * 4.6, 0.85, 4.45, 4.4, [(f"[{r['n']}] {str(r['title'] or '')[:95]}. {r['source'] or ''}, {r['date'] or ''}", 7.5, False, INK, False) for r in part])

    name = "brief_DRAFT" if DRAFT else "brief"
    prs.save(os.path.join(OUT, name + ".pptx"))

    # ---------------------------------------------------------------- HTML
    e = html.escape
    H = ["<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width, initial-scale=1'><title>Q4 2026 executive brief</title>",
         "<style>body{font:16px/1.5 Georgia,serif;color:#1f2937;max-width:52rem;margin:2rem auto;padding:0 1rem}h1,h2,h3{font-family:Helvetica,Arial,sans-serif;color:#1a1f36}"
         "h2{margin-top:2.5rem;border-top:1px solid #d1d5db;padding-top:1.2rem}.l{font:700 .72rem Helvetica,Arial,sans-serif;letter-spacing:.06em;text-transform:uppercase;color:#0f766e;margin:1rem 0 .2rem}"
         ".m{color:#6b7280;font-size:.88rem}.lim{font-style:italic}.d{background:#fde68a;padding:.3rem .6rem;font:700 .8rem Helvetica,Arial,sans-serif}</style></head><body>"]
    if DRAFT:
        H.append("<p class='d'>DRAFT, NOT FOR DELIVERY</p>")
    H.append(f"<h1>Q4 2026 executive brief</h1><p class='m'>{c['topics']} topics · {c['sources_read']} sources, the latest dated {e(b['cutoff'])} · {c['developments']} developments checked against their sources</p>")
    H.append(f"<h2>The question this quarter</h2><p><strong>{e(b['question'])}</strong></p>")
    if p1:
        H.append(f"<div class='l'>Our answer (a judgment)</div><p>{e(p1['answer'])}</p><div class='l'>What it rests on</div><ul>" + "".join(f"<li>{e(x['text'])} {e(x['cites'])}</li>" for x in p1["points"]) + "</ul>")
        H.append(f"<div class='l'>Where {B.CLIENT} stands</div><p>{e(p1['wiley']['text'])} {e(p1['wiley']['cites'])}</p><div class='l'>The decision for {B.CLIENT}</div><p>{e(p1['decision']['text'])}<br>First step: {e(p1['decision']['first_step'])}</p>")
    for k, st in enumerate(b["stories"], 1):
        H.append(f"<h2>{k}. {e(st['title'] or st['name'])}</h2><p class='m'>{e(TOPIC[st['topic']])}</p><div class='l'>Reported this quarter</div>")
        for x in st["reported"]:
            H.append(f"<p>{e(x['text'])}</p>" + "".join(f"<p class='m'>Source wording: “{e(w['passage'])}”</p>" for w in x["source_wording"]))
        H.append("<div class='l'>What the sources do not establish</div>" + "".join(f"<p class='lim'>{e(x['limit'])}</p>" for x in st["reported"] if x["limit"]))
        if st.get("related_shown"):
            H.append("<div class='l'>Also bears on this (other checked sources)</div>" + "".join(f"<p class='m'>{e(x['kind'])}: {e(x['text'])}</p>" for x in st["related_shown"]))
        H.append(f"<div class='l'>Our reading for {B.CLIENT}</div><p>{e(st['reading'])}</p><div class='l'>What could follow (forecast)</div><p>{e(st['forecast'])}</p>")
        H.append(f"<div class='l'>Event to check by {e(st['by'])}</div><p>{e(st['event'])}<br>Likelihood: {e(st['likelihood'])}. {e(st['why'])}</p>"
                 + (f"<p class='m'>Rests on: “{e(st['basis']['phrase'])}” {e(st['basis']['cites'])}</p>" if st["basis"]["phrase"] else ""))
        H.append(f"<div class='l'>If it happens, for {B.CLIENT}</div><p>{e(st['impact'])}</p><div class='l'>Decision for {B.CLIENT}</div><p>{e(st['action'])}</p>")
    H.append("<h2>AI products, partnerships, licences and pilots: who runs the reader's tool</h2><p class='m'>Each row is copied word for word from a checked development. “Not disclosed” means the report did not say.</p>")
    for d in b["deals"]:
        H.append(f"<p><strong>{e(deal_line(d))}</strong><br>Reported: “{e(d['arrangement'])}” {e(d['cites'])}<br>Reader interface run by: {e(d['operator'] or 'not stated')}<br>Status: {e(B.STATUS_TEXT[d.get('status') or ''] + ((' (“' + d['status_phrase'] + '”)') if d.get('status') else ''))}<br>"
                 f"Content covered: {('“' + e(d['content']) + '”') if d['content'] else 'not disclosed'}<br>Attribution or link-back terms: {('“' + e(d['terms']) + '”') if d['terms'] else 'not disclosed'}</p>")
    H.append("<h2>Since the Q3 report</h2><p class='m'>What Q3 said, in its own words, set against what has been reported since. Not a score of Q3.</p>")
    for r in b["lookback"]:
        H.append(f"<p><strong>{e(r['title'])}</strong> · Q3 {e(r['kind'])} · {e(r['label'])}<br><span class='m'>{e(r['horizon'])}</span></p><ul>"
                 + "".join(f"<li>Q3 said: “{e(x['part'])}”<br>{e(claim_line(x))}</li>" for x in r["claims"]) + "</ul>")
    if b["speculative"]:
        H.append("<h2>Speculative scenarios</h2><p class='m'>Unlikely by design. These are not forecasts.</p>" + "".join(
            f"<p><strong>{e(sc['title'])}</strong> <span class='m'>{e(TOPIC[sc['topic']])} · {e(sc['time_horizon'])}</span><br>Starts from: {e(sc['starts_from'])}<br>If it grew: {e(sc['mechanism'])} {e(sc['endpoint'])}<br>Watch for: {e(sc['watch_for'])}</p>" for sc in b["speculative"]))
    H.append("<h2>Sources cited in this brief</h2><ol>" + "".join(
        f"<li value='{r['n']}'><a href='{e(str(r['uri'] or ''))}'>{e(str(r['title'] or ''))}</a>. {e(str(r['source'] or ''))}, {e(str(r['date'] or ''))}</li>" for r in refs) + "</ol></body></html>")
    open(os.path.join(OUT, name + ".html"), "w", encoding="utf8").write("\n".join(H))
    print(json.dumps({"written": [name + ".pptx", name + ".html"], "slides": len(prs.slides), "draft": DRAFT,
                      "sections": {"page_one": bool(p1), "developments": len(b["stories"]), "comparison_rows": len(b["deals"]), "q3_rows": len(b["lookback"]), "speculative": len(b["speculative"])}}))


if __name__ == "__main__":
    main()
