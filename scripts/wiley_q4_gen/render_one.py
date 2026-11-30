"""Render one rewritten topic into the Q3 deck layout and HTML, with the database and all model calls blocked.

Usage: render_one.py <topic number>

Takes the frozen pin of 23 November (work/q4_report/pins/t<n>.pkl) as the frame: its article list, topic names and
dates. Replaces the text with work/q4_gen/out/t<n>/chapter.json. Leaves out the summary cards and the outlier
scenarios, because the old ones belong to the old text and new ones are not written yet. Writes
out/t<n>/render.pptx, render.html and pin.pkl. The frozen pins are never modified.
"""
import copy, json, os, pickle, sys

import paths


def main(argv=None):
    argv = sys.argv if argv is None else argv
    paths.enter_site()
    HERE = paths.HERE
    RC = os.path.join(HERE, "render_copy")      # the copy of the Q3 renderer with the 26 Nov changes
    sys.path.insert(0, RC)
    import app.database as _dbmod
    def _blocked(*a, **k):
        raise RuntimeError("database blocked during render")
    _dbmod.get_database_instance = _blocked
    import litellm
    litellm.completion = _blocked

    import wiley_q3.topic_report_pptx as P
    import wiley_q3.topic_report_html as H
    assert RC in P.__file__ and RC in H.__file__
    from wiley_q3.preview import _clean as CLEAN

    n = int(argv[1])
    out_dir = paths.topic_dir(n)
    # --to <folder>: write the slides and web page there, leaving the topic's own folder untouched
    to_dir = os.path.abspath(argv[argv.index("--to") + 1]) if "--to" in argv else out_dir
    os.makedirs(to_dir, exist_ok=True)
    d = pickle.load(open(os.path.join(paths.FRAMES, f"t{n}.pkl"), "rb"))
    a, r, prior = copy.deepcopy(d["item"])
    chapter = json.load(open(os.path.join(out_dir, "chapter.json"), encoding="utf8"))

    # Nothing that failed a check goes on a slide. checks.json must be the checks of THIS chapter.json (steps.py writes
    # both), with no failed item and no structure problem. `--draft` renders anyway, for looking at a problem.
    import hashlib
    checks = json.load(open(os.path.join(out_dir, "checks.json"), encoding="utf8"))
    if os.path.getmtime(os.path.join(out_dir, "checks.json")) < os.path.getmtime(os.path.join(out_dir, "chapter.json")):
        raise SystemExit("checks.json is older than chapter.json: run `steps.py <n> check` first")
    bad_items = [x for x in checks["items"] if not x["ok"]] + [d for d in checks["developments"] if not d["ok"]]
    if (bad_items or checks["summary"]["structure_problems"]) and "--draft" not in argv:
        raise SystemExit(f"not rendered: {len(bad_items)} items or developments fail their checks, structure problems "
                         f"{checks['summary']['structure_problems']}. Run `steps.py {n} repair`, or pass --draft to look at it.")
    # The reasoning check is a gate too: gate_final.json (prune.py writes it) must describe exactly this text.
    if "--draft" not in argv:
        gf = os.path.join(out_dir, "gate_final.json")
        if not os.path.exists(gf):
            raise SystemExit(f"not rendered: topic {n} has not been through the reasoning check (gate.py run {n} --pass 1 and 2, then prune.py {n}). Pass --draft to look at it.")
        final = json.load(open(gf, encoding="utf8"))
        import gate as _gate
        if {it["id"]: it["sha"] for it in _gate.chapter_items(n)[0]} != final["final"]:
            raise SystemExit("not rendered: the chapter or its cards changed after the reasoning check ran")
        if final.get("changed") or final.get("below_minimum"):
            raise SystemExit(f"not rendered: items still to confirm {final.get('changed')}, below minimum {final.get('below_minimum')}")
        import textutil as _tu
        _open = _tu.open_flags(out_dir)      # 30 Nov 2026: a flagged sentence still in the text needs a decision in editor_decisions.json
        if _open:
            raise SystemExit(f"not rendered: {len(_open)} flagged sentences are still printed with no editor decision "
                             f"({'; '.join(f['where'] for f in _open)[:300]}). Decide them with chapter_edit.py, or pass --draft to look at it.")
    raw = r["raw_output"] if isinstance(r["raw_output"], dict) else json.loads(r["raw_output"])

    FIELDS = ("topic_briefing", "scenarios", "strategic_recommendations", "key_insights", "next_steps",
              "executive_decision_framework")
    for k in FIELDS:
        raw[k] = copy.deepcopy(chapter[k])
    # The renderer prints five of these from a["summary"], a second copy of the same text.
    for k in FIELDS:
        if k != "scenarios" and k in a["summary"]:
            a["summary"][k] = copy.deepcopy(chapter[k])
    r["raw_output"] = raw
    # The chart and its speaker notes read this copy of the scenario list.
    a["scenario_verdicts"] = [{"scenario_idx": i, "scenario_title": s["title"], "horizon_type": s["type"],
                               "timeframe": s["timeframe"], "verdict_label": "Forecast", "top_articles": {}}
                              for i, s in enumerate(chapter["scenarios"])]
    cards_path = os.path.join(out_dir, "cards.json")
    a["_exec_summary_cards"] = json.load(open(cards_path, encoding="utf8")) if os.path.exists(cards_path) else []
    outliers_path = os.path.join(out_dir, "outliers_render.json")
    a["_eos_scenarios"] = json.load(open(outliers_path, encoding="utf8")) if os.path.exists(outliers_path) else []

    # A source list built by corpus.py replaces the 9 November list everywhere the deck prints sources.
    corpus_path = os.path.join(out_dir, "corpus.json")
    if os.path.exists(corpus_path):
        corpus = json.load(open(corpus_path, encoding="utf8"))
        quoted = {int(e["n"]) for dv in chapter["developments"] for e in dv.get("evidence", []) if str(e.get("n")).isdigit()}
        rows = [{"number": x["n"], "uri": x["uri"], "title": x["title"], "source": x.get("source") or "", "date": x.get("date") or "",
                 "summary": ""} for x in corpus]
        # The Q3 renderers resolve [N] as the Nth entry of this list, so it must be the full corpus in number order.
        # Cutting it to the quoted sources (27 Nov) made 47 of 51 citation numbers in topic 5 point at the wrong or no source.
        rows.sort(key=lambda row: row["number"])
        if any(row["number"] != number for number, row in enumerate(rows, 1)):
            raise SystemExit("cannot render: the article corpus must be numbered consecutively from 1")
        a["_articles_corpus"] = rows
        a["_supporting_articles"] = [x for x in sorted(rows, key=lambda x: x["date"], reverse=True) if x["number"] in quoted][:7]
        raw["articles_analyzed"] = raw["total_articles_found"] = len(rows)
        a["evidence_count"] = len(rows)
        md = raw.setdefault("metadata", {})
        md["articles_analyzed"] = len(rows)
        md["source_manifest"] = [{"number": x["number"], "uri": x["uri"], "title": x["title"], "source": x["source"], "date": x["date"],
                                  "summary": ""} for x in rows]
        md["window_start"], md["window_end"] = min(x["date"] for x in rows), max(x["date"] for x in rows)

    # Dates and counts on the front slides describe THIS chapter, not the 9 November run the frame came from.
    import datetime
    made = datetime.datetime.fromtimestamp(os.path.getmtime(os.path.join(out_dir, "chapter.json")))
    raw["generated_at"] = a["run_generated_at"] = made.isoformat(timespec="minutes")
    r["created_at"] = made
    a["summary"]["forecast_generated_at"] = made.isoformat(timespec="minutes")
    raw["model_used"] = r["model_used"] = "claude-opus-5-5"
    if os.path.exists(corpus_path):
        r["total_articles_analyzed"] = len(rows)
        raw["timeframe_days"] = (datetime.date.fromisoformat(md["window_end"]) - datetime.date.fromisoformat(md["window_start"])).days

    pickle.dump({"item": (a, r, prior), "period": d["period"]}, open(os.path.join(to_dir, "pin.pkl"), "wb"))
    item = CLEAN((a, r, prior))
    dates = sorted(str(x.get("publication_date") or x.get("date") or "")[:10] for x in item[0]["_articles_corpus"]
                   if str(x.get("publication_date") or x.get("date") or "")[:4].isdigit())
    window = f"articles published {dates[0]} to {dates[-1]}" + ("  ·  draft, not for delivery" if "--draft" in argv else "")


    # ---------------------------------------------------------------- look back at the previous quarter
    LOOKBACK = os.path.join(out_dir, "lookback.json")
    REL_LABEL = {"supports": "In line with Q3", "challenges": "Against Q3", "both": "Both ways",
                 "early": "Early signal; not yet the outcome Q3 described"}       # set by chapter_lookback.py


    def lookback_summary(lb):
        c = lb["counts"]
        n_for, n_against, n_both = c.get("supports", 0), c.get("challenges", 0), c.get("both", 0)
        s = (f"Of the {lb['items']} Q3 scenarios, recommendations and next steps, {n_for + n_against + n_both} had a development this "
             f"quarter that bears on them directly: {n_for} in line with Q3, {n_against} against, {n_both} both ways. "
             + (f"{c['early']} more had only an early signal, or fall in a period Q3 set that has not begun. " if c.get("early") else ""))
        return s + "The remaining items are listed by name on the next slide. These are observations, not a score of the Q3 report."


    OTHER_GROUPS = (("related", "Related news only", "News in the same area, but not the kind of event the item was about."),
                    ("untested", "Nothing reported", "No development this quarter bears on the item."),
                    ("not_stated", "Not stated", "We could not write this row within our evidence rules."))


    def lookback_others(lb):
        return [(head, note, [x for x in lb.get("all_items", []) if x["status"] == key]) for key, head, note in OTHER_GROUPS]


    def add_lookback_slides(blob):
        from io import BytesIO
        from pptx import Presentation
        from pptx.util import Inches, Pt
        from pptx.dml.color import RGBColor
        lb = json.load(open(LOOKBACK, encoding="utf8"))
        rows = [r for r in lb["rows"] if r["relation"] in REL_LABEL]
        prs = Presentation(BytesIO(blob))
        after = next((i for i, sl in enumerate(prs.slides)
                      if any(sh.has_text_frame and sh.text_frame.text.strip() == "Next Steps" for sh in sl.shapes)), len(prs.slides) - 1)
        per, made = 4, []
        NAVY, INK, MUTED, PINK = RGBColor(0x1A, 0x1F, 0x36), RGBColor(0x1F, 0x29, 0x37), RGBColor(0x6B, 0x72, 0x80), RGBColor(0xE0, 0x3E, 0x7A)
        def text(slide, x, y, w, h, t, size, bold=False, color=INK, italic=False):
            tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)); tf = tb.text_frame; tf.word_wrap = True
            run = tf.paragraphs[0].add_run(); run.text = t; run.font.size = Pt(size); run.font.bold = bold; run.font.italic = italic
            run.font.color.rgb = color
        pages = [rows[i:i + per] for i in range(0, len(rows), per)] or [[]]
        for pi, page in enumerate(pages):
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            text(slide, 0.5, 0.25, 9.0, 0.45, "Since the Q3 report" + (" (continued)" if pi else ""), 22, bold=True, color=NAVY)
            text(slide, 0.5, 0.78, 9.0, 0.3, f"What the report of {lb['q3_date']} expected or advised, and what has been reported since.", 10.5,
                 italic=True, color=MUTED)
            widths = [1.75, 1.95, 3.35, 1.95]
            table = slide.shapes.add_table(len(page) + 1, 4, Inches(0.5), Inches(1.2), Inches(sum(widths)), Inches(0.35 + 0.85 * len(page))).table
            for ci, w in enumerate(widths):
                table.columns[ci].width = Inches(w)
            table.rows[0].height = Inches(0.3)
            for ri in range(1, len(page) + 1):
                table.rows[ri].height = Inches(0.85)
            def cell(ri, ci, t, *, bold=False, color=INK, fill=None, size=8.0):
                c = table.cell(ri, ci); c.text = ""
                tf = c.text_frame; tf.word_wrap = True
                for k, line in enumerate(t if isinstance(t, list) else [t]):
                    para = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
                    run = para.add_run(); run.text = line[0] if isinstance(line, tuple) else line
                    run.font.size = Pt(size); run.font.bold = bold or (isinstance(line, tuple) and line[1]); run.font.color.rgb = (line[2] if isinstance(line, tuple) and len(line) > 2 else color)
                c.margin_left = c.margin_right = Inches(0.06); c.margin_top = c.margin_bottom = Inches(0.04)
                c.fill.solid(); c.fill.fore_color.rgb = fill or RGBColor(0xFF, 0xFF, 0xFF)
            for ci, head in enumerate(["Q3 item", "Q3 expected or advised", "Reported this quarter", "For Wiley now"]):
                cell(0, ci, head, bold=True, color=RGBColor(0xFF, 0xFF, 0xFF), fill=NAVY, size=8.5)
            for ri, r in enumerate(page, 1):
                cell(ri, 0, [(r["title"][:95], True), (r["kind"].capitalize() + " · " + REL_LABEL[r["relation"]], False, PINK)])
                cell(ri, 1, r["expected"]); cell(ri, 2, r["observed"]); cell(ri, 3, r["for_reader"])
            if pi == len(pages) - 1:
                text(slide, 0.5, 5.0, 9.0, 0.5, lookback_summary(lb), 8.5, italic=True, color=MUTED)
            made.append(slide)
        groups = [g for g in lookback_others(lb) if g[2]]
        if groups:
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            text(slide, 0.5, 0.25, 9.0, 0.45, "Q3 items with no direct development this quarter", 22, bold=True, color=NAVY)
            text(slide, 0.5, 0.78, 9.0, 0.3, "Listed so that every item of the Q3 report is accounted for.", 10.5, italic=True, color=MUTED)
            col_w = 9.0 / len(groups)
            for gi, (head, note, rows_) in enumerate(groups):
                x = 0.5 + gi * col_w
                text(slide, x, 1.25, col_w - 0.2, 0.3, f"{head} ({len(rows_)})", 11, bold=True, color=PINK)
                text(slide, x, 1.52, col_w - 0.2, 0.4, note, 8.5, italic=True, color=MUTED)
                tb = slide.shapes.add_textbox(Inches(x), Inches(1.95), Inches(col_w - 0.2), Inches(3.3)); tf = tb.text_frame; tf.word_wrap = True
                for k, it in enumerate(rows_):
                    para = tf.paragraphs[0] if k == 0 else tf.add_paragraph()
                    run = para.add_run(); run.text = "•  " + it["title"] + ("" if it["kind"] == "scenario" else f" ({it['kind']})")
                    run.font.size = Pt(9); run.font.color.rgb = INK; para.space_after = Pt(4)
            made.append(slide)
        ids = prs.slides._sldIdLst
        new = list(ids)[-len(made):]
        for k, el in enumerate(new):
            ids.remove(el); ids.insert(after + 1 + k, el)
        buf = BytesIO(); prs.save(buf)
        return buf.getvalue()


    def add_lookback_html(html):
        import html as _h, re as _re
        lb = json.load(open(LOOKBACK, encoding="utf8"))
        rows = [r for r in lb["rows"] if r["relation"] in REL_LABEL]
        esc = _h.escape
        body = "".join(f"<tr><td><strong>{esc(r['title'])}</strong><br><span style='color:#e03e7a'>{esc(r['kind'].capitalize())} · {esc(REL_LABEL[r['relation']])}</span></td>"
                       f"<td>{esc(r['expected'])}</td><td>{esc(r['observed'])}</td><td>{esc(r['for_reader'])}</td></tr>" for r in rows)
        block = ("<section style='margin:2.5rem 0'><h2>Since the Q3 report</h2>"
                 f"<p><em>What the report of {esc(lb['q3_date'])} expected or advised, and what has been reported since.</em></p>"
                 "<table style='border-collapse:collapse;width:100%;font-size:0.9rem'><thead><tr style='background:#1a1f36;color:#fff;text-align:left'>"
                 "<th style='padding:6px'>Q3 item</th><th style='padding:6px'>Q3 expected or advised</th><th style='padding:6px'>Reported this quarter</th><th style='padding:6px'>For Wiley now</th></tr></thead>"
                 "<tbody>" + body.replace("<td>", "<td style='padding:6px;border-bottom:1px solid #e5e7eb;vertical-align:top'>") + "</tbody></table>"
                 f"<p><em>{esc(lookback_summary(lb))}</em></p>"
                 + "".join(f"<h3>{esc(head)} ({len(rows_)})</h3><p><em>{esc(note)}</em></p><ul>"
                           + "".join(f"<li>{esc(it['title'])}" + ("" if it["kind"] == "scenario" else f" ({esc(it['kind'])})") + "</li>" for it in rows_) + "</ul>"
                           for head, note, rows_ in lookback_others(lb) if rows_)
                 + "</section>")
        i = html.find("Article References")
        j = html.rfind("<section", 0, i) if i > 0 else -1
        return html[:j] + block + html[j:] if j > 0 else html.replace("</body>", block + "</body>")


    for ext, fn in (("pptx", lambda: P.build_topic_report_pptx([item], period_label=d["period"], evidence_window=window)),
                    ("html", lambda: H.build_topic_report_html([item], period_label=d["period"], evidence_window=window))):
        b = fn()
        if os.path.exists(LOOKBACK):
            b = add_lookback_slides(bytes(b)) if ext == "pptx" else add_lookback_html(b if isinstance(b, str) else b.decode("utf8"))
        b = b.encode() if isinstance(b, str) else bytes(b)
        open(os.path.join(to_dir, "render." + ext), "wb").write(b)
        print(ext, len(b), "bytes")


if __name__ == "__main__":
    main()
