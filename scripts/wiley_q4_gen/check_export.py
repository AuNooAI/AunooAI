"""Free checks on a brief folder before anyone reviews it. No model is called.

    check_export.py [--final]        reads the folder in Q4GEN_BRIEF_OUT; --final checks brief.pptx, otherwise brief_DRAFT.pptx

What it checks, each PASS or FAIL with the detail:
    sections        page one, ten developments, two or more comparison rows, the look back
    citations       every printed source number has a source with a link; every number printed beside a reported fact
                    belongs to that fact's own evidence; no number is printed that the source list lacks
    quotations      every quoted passage behind a printed development is in the stored text of its source, word for word
    formats         the slides and the web page carry the same judgment sentences
    layout          the slides, converted to PDF, have one page per slide and no text outside the page or under the footer
    rebuild         brief.json is what the inputs, saved replies and decisions produce (no hand edit)

It writes export_checks.json and citation_map.json (printed number -> link -> the passages quoted from it), which a
reviewer needs to check the brief against its sources.
"""
import json, os, re, subprocess, sys, tempfile

import paths  # noqa: E402
HERE = paths.HERE
import brief as B  # noqa: E402
C = B.C
FINAL = "--final" in sys.argv
NAME = "brief" if FINAL else "brief_DRAFT"
FOOTER = re.compile(r"Aunoo AI")


def source_text(topic, article):
    if topic == 0:
        src = next(x["src"] for x in B.background() if x["n"] == article)
        return open(os.path.join(B.IN, "background", src["file"]), encoding="utf8").read()
    return str((B.topic_data(topic)[1].get(article) or {}).get("text") or "")


def pdf_words(pdf):
    """[(page, page_width, page_height, [(xmin, ymin, xmax, ymax, word)])] from pdftotext -bbox."""
    xml = subprocess.run(["pdftotext", "-bbox", pdf, "-"], capture_output=True, text=True).stdout
    pages = []
    for m in re.finditer(r'<page width="([\d.]+)" height="([\d.]+)">(.*?)</page>', xml, re.S):
        words = [(float(a), float(b), float(c), float(d), w) for a, b, c, d, w in
                 re.findall(r'<word xMin="([-\d.]+)" yMin="([-\d.]+)" xMax="([-\d.]+)" yMax="([-\d.]+)">(.*?)</word>', m.group(3))]
        pages.append((len(pages) + 1, float(m.group(1)), float(m.group(2)), words))
    return pages


def layout(pptx):
    """Problems in the slides as a reader's PDF shows them. Text that overflows the bottom of a slide is cut off in the
    PDF, so each page is compared with its slide: letters missing from the page were clipped, and anything beside the
    footer that is not the footer ran into it."""
    from pptx import Presentation
    prs = Presentation(pptx)
    out = tempfile.mkdtemp(prefix="layout_")
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", out, pptx], capture_output=True, timeout=300)
    pdf = os.path.join(out, os.path.splitext(os.path.basename(pptx))[0] + ".pdf")
    if not os.path.exists(pdf):
        return ["the slides could not be converted to PDF"], None
    pages, problems = pdf_words(pdf), []
    slides = list(prs.slides)
    if len(pages) != len(slides):
        problems.append(f"{len(slides)} slides became {len(pages)} PDF pages")
    letters = lambda t: re.sub(r"[^0-9A-Za-z]", "", t)
    for (k, w, h, words), sl in zip(pages, slides):
        texts = [sh.text_frame.text for sh in sl.shapes if sh.has_text_frame]
        foot_text = " ".join(t for t in texts if FOOTER.search(t) and len(t) < 200)
        want, got = letters(" ".join(texts)), letters(" ".join(x[4] for x in words))
        if len(got) < len(want):
            problems.append(f"page {k}: {len(want) - len(got)} of {len(want)} letters on the slide are not on the page (text cut off)")
        outside = [x[4] for x in words if x[0] < -1 or x[1] < -1 or x[2] > w + 1 or x[3] > h + 1]
        if outside:
            problems.append(f"page {k}: text outside the page, starting “{' '.join(outside[:6])}”")
        foot = [x for x in words if FOOTER.search(x[4]) and x[1] > h * 0.85]
        if foot:
            top = min(x[1] for x in foot)
            low = [x[4] for x in words if x[3] > top + 1]
            extra = len(letters(" ".join(low))) - len(letters(foot_text))
            if extra > 0:
                problems.append(f"page {k}: text runs into the footer ({extra} letters beside or below it that are not the footer)")
    return problems, pdf


def quotation_problems(refs, devs, back, source_text, norm, cmap=None):
    """Every quoted passage behind a printed development must be in the stored text of its source, word for word.
    A passage from a source with no printed number is checked too (until 30 Nov 2026 it was skipped). `back` maps
    (topic, article) to the printed number; `cmap`, when given, collects the passages per printed number."""
    bad = []
    for ref in refs:
        d, t = devs[ref]["dev"], devs[ref]["topic"]
        for e in d.get("evidence") or []:
            k, q = back.get((t, e.get("n"))), str(e.get("quote") or "")
            if not q:
                continue
            ok = norm(q) in norm(source_text(t, e["n"]))
            if k is not None and cmap is not None:
                cmap[k]["passages"].append({"development": ref, "passage": q, "in_stored_text": ok})
            if not ok:
                bad.append(f"[{k if k is not None else 'no printed number'}] {ref}: the quoted passage is not in the stored text: “{q[:80]}”")
    return bad


def main():
    paths.enter_site()
    b = B.load("brief.json")
    res, norm = {}, C.norm
    refs = {r["n"]: r for r in b["references"]}
    devs = B.all_devs()

    res["sections"] = [x for x, ok in (("page one", bool(b.get("page_one"))), ("ten developments", len(b["stories"]) == 10),
                                        ("two or more comparison rows", len(b["deals"]) >= 2), ("the look back", bool(b["lookback"]))) if not ok]

    canon = lambda x: json.dumps(x, sort_keys=True, ensure_ascii=False)
    res["rebuild"] = [] if canon(B.build(save_it=False)) == canon(b) else ["brief.json differs from what the inputs, replies and decisions produce"]

    # citations
    bad = []
    printed = {int(k) for k in C.CITE.findall(b["printed_text"])}
    bad += [f"[{k}] is printed but is not in the source list" for k in sorted(printed - set(refs))]
    bad += [f"[{k}] is in the source list but is never printed" for k in sorted(set(refs) - printed)]
    bad += [f"[{k}] has no link" for k, r in refs.items() if not re.match(r"https?://", str(r.get("uri") or ""))]
    back = {(r["topic"], r["article"]): k for k, r in refs.items()}
    for s in b["stories"]:
        for x in s["reported"]:
            own = {back.get((devs[x["ref"]]["topic"], a)) for a in C.evidence_ns(devs[x["ref"]]["dev"])} | \
                  {back.get((devs[x["ref"]]["topic"], int(a))) for a in C.CITE.findall(devs[x["ref"]]["dev"]["what"])}
            for k in C.CITE.findall(x["text"]):
                if int(k) not in own:
                    bad.append(f"{s['id']}: [{k}] is printed beside {x['ref']} but is not one of its sources")
    res["citations"] = bad

    # quotations, and the map a reviewer needs
    bad, cmap = [], {k: {"n": k, "link": r["uri"], "title": r["title"], "date": r["date"], "stored_text_chars": len(source_text(r["topic"], r["article"])),
                      "relayed": bool(r["topic"] == 0 and next(x["src"] for x in B.background() if x["n"] == r["article"]).get("relayed")), "passages": []} for k, r in refs.items()}
    bad = quotation_problems(b["developments"], devs, back, source_text, norm, cmap)
    res["quotations"] = bad
    B.save("citation_map.json", list(cmap.values()))

    # formats
    bad = []
    try:
        from pptx import Presentation
        prs = Presentation(B.path(NAME + ".pptx"))
        deck = norm(" ".join(sh.text_frame.text for sl in prs.slides for sh in sl.shapes if sh.has_text_frame))
        import html as _h
        page = norm(_h.unescape(re.sub(r"<[^>]+>", " ", open(B.path(NAME + ".html"), encoding="utf8").read())))
        must = [("page one answer", b["page_one"]["answer"])] if b.get("page_one") else []
        for s in b["stories"]:
            must += [(f"{s['id']} {f}", s[f]) for f in ("title", "reading", "forecast", "event", "why", "impact", "action")]
        for label, text in must:
            for where, body in (("slides", deck), ("web page", page)):
                if text and norm(text) not in body:
                    bad.append(f"{label} is not in the {where} as written")
    except FileNotFoundError as e:
        bad.append(f"not rendered yet: {e.filename}")
    res["formats"] = bad

    res["layout"], pdf = layout(B.path(NAME + ".pptx")) if os.path.exists(B.path(NAME + ".pptx")) else (["no slides to check"], None)
    B.save("export_checks.json", {"file": NAME, "checks": {k: {"result": "FAIL" if v else "PASS", "problems": v} for k, v in res.items()},
                                  "sources_mapped": len(cmap), "passages_checked": sum(len(x["passages"]) for x in cmap.values())})
    for k, v in res.items():
        print(("FAIL " if v else "PASS ") + k + ("" if not v else "\n   " + "\n   ".join(v[:12])))
    print(json.dumps({"sources_mapped": len(cmap), "passages_checked": sum(len(x["passages"]) for x in cmap.values()), "pdf": pdf}))
    if any(res.values()):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
