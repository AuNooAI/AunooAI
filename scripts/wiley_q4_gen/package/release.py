"""Build the folder that goes to the client, or refuse. No model call.

    release.py --brief-dir <folder> --topics-dir <folder> --out-dir <new folder> [--topics 1,2,3,5,6]
               [--accept-unchecked-edits] [--check-only] [--manifest <file>]

It refuses, and builds nothing, unless:
  the brief   export_checks.json is for the final brief and all six checks PASS; review.json has no undecided flag and
              no item the reasoning check has not covered; the slides are newer than brief.json and the checks newer
              than the slides
  a chapter   no failed code check; gate_final.json describes exactly the text on disk, with nothing waiting for a
              confirm pass and nothing below its minimum; no flagged sentence still printed without an editor's
              decision; no item an editor reworded that was never rechecked (unless --accept-unchecked-edits, which
              the manifest records); the slides newer than the text and not marked as a draft

The opening slides of a chapter deck are found by reading the decks (the chapter's own cover repeats the first slide's
label), not by fixed page numbers. The client folder receives only the files named in DELIVERABLES below; it must be
new or empty, and after the build it is listed and compared with that list. Every file is searched for the phrases
in release_rules.json that must not reach a client. The manifest (file names, SHA-256, gate results) is written beside
the client folder, not in it; send_files.py sends nothing without it.
"""
import argparse, datetime, hashlib, json, os, shutil, subprocess, sys, tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import paths  # noqa: E402
import textutil  # noqa: E402
import topics as T  # noqa: E402

RULES = json.load(open(os.path.join(HERE, "release_rules.json"), encoding="utf8"))
BRIEF_CHECKS = ("sections", "rebuild", "citations", "quotations", "formats", "layout")
load = lambda p: json.load(open(p, encoding="utf8"))
mtime = os.path.getmtime


def deliverables(topics, package_name):
    """The only file names that may be in the client folder."""
    names = [package_name, "executive_brief.pdf", "executive_brief.pptx", "executive_brief.html"]
    for n in topics:
        names += [f"chapter_{T.cfg(n)['slug']}.{ext}" for ext in ("pdf", "pptx", "html")]
    return names


def slide_texts(pptx):
    from pptx import Presentation
    return ["\n".join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame and sh.text_frame.text.strip()) for s in Presentation(pptx).slides]


def body_start(texts):
    """Index of the first slide of the chapter itself: the first later slide that opens with the same label as slide 1
    (the chapter's own cover). None when the deck has no such slide."""
    first = lambda t: t.strip().split("\n")[0].strip()
    return next((i for i in range(1, len(texts)) if first(texts[0]) and first(texts[i]) == first(texts[0])), None)


def shared_intro(decks):
    """How many slides after the cover are word for word the same in every deck: the introduction printed once."""
    k = 0
    while all(len(d) > k + 1 for d in decks) and len({d[k + 1] for d in decks}) == 1:
        k += 1
    return k


def _count(x):
    return len(x) if isinstance(x, (list, dict)) else int(x or 0)


def brief_gate(brief_dir):
    P = lambda f: os.path.join(brief_dir, f)
    bad = []
    for f in ("brief.json", "brief.pptx", "brief.html", "export_checks.json", "review.json"):
        if not os.path.exists(P(f)):
            bad.append(f"brief: {f} is missing")
    if bad:
        return bad, {}
    e, r = load(P("export_checks.json")), load(P("review.json"))
    if e.get("file") != "brief":
        bad.append(f"brief: the export checks are for '{e.get('file')}', not the final brief; run check_export.py --final")
    for k in BRIEF_CHECKS:
        res = (e.get("checks") or {}).get(k, {}).get("result")
        if res != "PASS":
            bad.append(f"brief: export check '{k}' is {res or 'missing'}")
    if _count(r.get("undecided")) or _count(r.get("uncovered")):
        bad.append(f"brief: {_count(r.get('undecided'))} flags undecided, {_count(r.get('uncovered'))} items not covered by the reasoning check")
    if mtime(P("brief.pptx")) < mtime(P("brief.json")):
        bad.append("brief: the slides are older than brief.json")
    if mtime(P("export_checks.json")) < mtime(P("brief.pptx")):
        bad.append("brief: the export checks are older than the slides; run check_export.py --final")
    return bad, {"export_checks": {k: (e.get("checks") or {}).get(k, {}).get("result") for k in BRIEF_CHECKS},
                 "flags": _count(r.get("flags")), "undecided": _count(r.get("undecided")), "uncovered": _count(r.get("uncovered"))}


def chapter_gate(n, d, accept_unchecked=False, fingerprints=None):
    """Problems and status for one chapter folder. `fingerprints(chapter, cards)` returns {item id: sha} for the text on
    disk; the default asks gate.py."""
    P = lambda f: os.path.join(d, f)
    bad = []
    for f in ("chapter.json", "checks.json", "gate_final.json", "render.pptx", "render.html"):
        if not os.path.exists(P(f)):
            bad.append(f"{f} is missing")
    if bad:
        return bad, {}
    ch, cards = load(P("chapter.json")), (load(P("cards.json")) if os.path.exists(P("cards.json")) else [])
    c, gf = load(P("checks.json")), load(P("gate_final.json"))
    if c["summary"]["items_failed"] or c["summary"]["structure_problems"] or any(not x["ok"] for x in c.get("developments", [])):
        bad.append("code checks fail")
    if mtime(P("checks.json")) < mtime(P("chapter.json")):
        bad.append("checks.json is older than the text")
    if os.path.exists(P("cards_checks.json")) and load(P("cards_checks.json"))["summary"].get("failed"):
        bad.append("card checks fail")
    if fingerprints is None:
        import gate
        fingerprints = lambda ch_, cards_: {it["id"]: it["sha"] for it in gate.chapter_items(n, ch_, cards_)[0]}
    if fingerprints(ch, cards) != gf.get("final"):
        bad.append("the text changed after the reasoning check (gate_final.json does not match it)")
    if gf.get("changed"):
        bad.append(f"{len(gf['changed'])} reworded items wait for a recheck")
    if gf.get("below_minimum"):
        bad.append(f"below its minimum: {gf['below_minimum']}")
    flags = textutil.open_flags(d)
    if flags:
        bad.append(f"{len(flags)} flagged sentences have no editor decision")
    reworded = load(P("editor_result.json")).get("reworded", []) if os.path.exists(P("editor_result.json")) else []
    unchecked = sorted({w.split(".")[0] for w in reworded} - set(gf.get("rechecked") or []))
    recorded = set(gf.get("unchecked_edits_accepted") or [])
    if unchecked and not accept_unchecked and not set(unchecked) <= recorded:
        bad.append(f"{len(unchecked)} items an editor reworded were never rechecked ({', '.join(unchecked)[:120]}); recheck them or pass --accept-unchecked-edits")
    if mtime(P("render.pptx")) < max(mtime(P("chapter.json")), mtime(P("cards.json")) if os.path.exists(P("cards.json")) else 0):
        bad.append("the slides are older than the text")
    texts = slide_texts(P("render.pptx"))
    if any("not for delivery" in t.lower() for t in texts):
        bad.append("the slides are marked as a draft")
    start = body_start(texts)
    if start is None:
        bad.append("the deck has no chapter cover after its opening slides, so the chapter's first slide cannot be found")
    return bad, {"code_checks": "pass" if not c["summary"]["items_failed"] else "fail", "flagged_for_editor": len(load(P("sources_round_for_editor.json"))) if os.path.exists(P("sources_round_for_editor.json")) else 0,
                 "reworded_not_rechecked": unchecked, "slides": len(texts), "chapter_starts_at_slide": None if start is None else start + 1}


def gates(brief_dir, topics_dir, topics, accept_unchecked=False, fingerprints=None):
    bad, status = brief_gate(brief_dir)
    status = {"brief": status, "chapters": {}}
    for n in topics:
        b, st = chapter_gate(n, os.path.join(topics_dir, f"t{n}"), accept_unchecked, fingerprints)
        bad += [f"topic {n}: {x}" for x in b]
        status["chapters"][str(n)] = st
    return bad, status


def banned_in(text):
    low = text.lower()
    return [p for p in RULES["banned_phrases"] if p.lower() in low]


def _pdf(src, out_dir, pages=None):
    """Convert slides to PDF with LibreOffice; `pages` like "9-52" keeps only those slides. Returns the PDF's path."""
    kind = "pdf" if not pages else 'pdf:impress_pdf_Export:{"PageRange":{"type":"string","value":"%s"}}' % pages
    os.makedirs(out_dir, exist_ok=True)
    subprocess.run(["soffice", "--headless", "--convert-to", kind, "--outdir", out_dir, src], capture_output=True, text=True, timeout=900)
    out = os.path.join(out_dir, os.path.splitext(os.path.basename(src))[0] + ".pdf")
    if not os.path.exists(out):
        raise SystemExit(f"could not convert {src} to PDF")
    return out


def pdf_pages(f):
    return int(next(l for l in subprocess.run(["pdfinfo", f], capture_output=True, text=True).stdout.splitlines() if l.startswith("Pages")).split()[1])


def pdf_text(f):
    return subprocess.run(["pdftotext", f, "-"], capture_output=True, text=True).stdout


def _day(iso):
    d = datetime.date.fromisoformat(iso)
    return f"{d.day} {d.strftime('%B')}"


def front_slides(path, client, toc, counts, titles):
    """The contents page and the coverage page."""
    from pptx import Presentation
    from pptx.util import Inches, Pt
    from pptx.dml.color import RGBColor
    prs = Presentation(); prs.slide_width, prs.slide_height = Inches(10), Inches(5.625)
    MUTED, TEAL, INK = (0x6B, 0x72, 0x80), (0x0F, 0x76, 0x6E), (0x1A, 0x1F, 0x36)

    def text(sl, x, y, w, h, t, size, bold=False, color=INK):
        tb = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h)); tf = tb.text_frame; tf.word_wrap = True
        r = tf.paragraphs[0].add_run(); r.text = t; r.font.size = Pt(size); r.font.bold = bold; r.font.color.rgb = RGBColor(*color); r.font.name = "Lato"
    window = f"published {_day(T.QUARTER[0])} to {_day(T.QUARTER[1])} {T.QUARTER[1][:4]}"
    words = {1: "One topic", 2: "Two topics", 3: "Three topics", 4: "Four topics", 5: "Five topics", 6: "Six topics"}
    many = {1: "the chapter", 2: "the two chapters", 3: "the three chapters", 4: "the four chapters", 5: "the five chapters", 6: "the six chapters"}
    s1 = prs.slides.add_slide(prs.slide_layouts[6]); text(s1, 0.55, 0.35, 9, 0.5, "Contents", 24, True)
    text(s1, 0.55, 0.95, 9, 0.3, f"{client} Horizons · {T.PERIOD} · articles {window}", 10, False, MUTED)
    y = 1.5
    for name, pg in toc:
        text(s1, 0.55, y, 7.6, 0.3, name, 12); text(s1, 8.3, y, 1.2, 0.3, f"page {pg}", 12, False, MUTED); y += 0.4
    text(s1, 0.55, 5.15, 9, 0.3, "Each part keeps its own source numbering and source list.", 8.5, False, MUTED)
    s2 = prs.slides.add_slide(prs.slide_layouts[6]); text(s2, 0.55, 0.3, 9, 0.3, "COVERAGE", 10, True, TEAL); text(s2, 0.55, 0.6, 9, 0.5, "What this report covers", 24, True)
    k = len(counts)
    text(s2, 0.55, 1.2, 9, 0.3, f"{words.get(k, str(k) + ' topics')} · {sum(counts.values())} articles read for {many.get(k, 'the chapters')} · {window}", 11, False, MUTED)
    y = 1.75
    for n, c in counts.items():
        text(s2, 0.55, y, 7, 0.3, titles[n], 12); text(s2, 8.3, y, 1.2, 0.3, f"{c} articles", 12, False, MUTED); y += 0.4
    text(s2, 0.55, y + 0.25, 8.9, 1.0, "Every figure and quoted passage is checked by a program against its source. Judgments in the executive brief and the chapters were checked against their evidence, "
         "and an editor decided the disputed ones in the brief. Primary sources (filings, results, an official letter, a law) are quoted word for word and dated.", 9.5, False, MUTED)
    prs.save(path)


def build(brief_dir, topics_dir, topics, out_dir, client):
    """Build everything in a scratch folder, then copy the allowed files to out_dir. Returns the list copied."""
    package_name = RULES["package_name"].format(client=client, period=T.PERIOD.replace(" ", "_"))
    allowed = deliverables(topics, package_name)
    titles = {n: RULES["titles"].get(str(n), T.name(n)) for n in topics}
    with tempfile.TemporaryDirectory(prefix="release_") as B:
        J = lambda *a: os.path.join(B, *a)
        decks = {}
        for n in topics:
            slug = T.cfg(n)["slug"]
            for ext in ("pptx", "html"):
                shutil.copy(os.path.join(topics_dir, f"t{n}", f"render.{ext}"), J(f"chapter_{slug}.{ext}"))
            decks[n] = slide_texts(J(f"chapter_{slug}.pptx"))
        for ext in ("pptx", "html"):
            shutil.copy(os.path.join(brief_dir, f"brief.{ext}"), J(f"executive_brief.{ext}"))
        intro = shared_intro(list(decks.values()))          # slides 2 .. intro+1 are the same in every deck
        _pdf(J("executive_brief.pptx"), B)
        body = {}
        for n in topics:
            slug, start = T.cfg(n)["slug"], body_start(decks[n])
            _pdf(J(f"chapter_{slug}.pptx"), B)
            body[n] = _pdf(J(f"chapter_{slug}.pptx"), J("body"), f"{start + 1}-{len(decks[n])}")
            if pdf_pages(body[n]) != len(decks[n]) - start:
                raise SystemExit(f"topic {n}: the chapter has {len(decks[n]) - start} slides but its PDF has {pdf_pages(body[n])} pages")
        lead = J(f"chapter_{T.cfg(RULES['lead_topic'] if RULES['lead_topic'] in topics else topics[0])['slug']}.pptx")
        cover = _pdf(lead, J("cover"), "1")
        mid = _pdf(lead, J("intro"), f"2-{intro + 1}") if intro else None
        # page numbers: cover, contents, the introduction, coverage, the brief, then each chapter
        p = 1 + 1 + intro + 1 + 1
        toc = [("About Aunoo, the team and the method", 3), ("What this report covers", 2 + intro + 1)] if intro else [("What this report covers", 3)]
        toc.append(("Executive brief", p)); p += pdf_pages(J("executive_brief.pdf"))
        for n in topics:
            toc.append((titles[n], p)); p += pdf_pages(body[n])
        counts = {n: len([x for x in load(os.path.join(topics_dir, f"t{n}", "corpus.json")) if not x.get("background")]) for n in topics}
        front_slides(J("front.pptx"), client, toc, counts, titles)
        f1, f2 = _pdf(J("front.pptx"), J("f1"), "1"), _pdf(J("front.pptx"), J("f2"), "2")
        parts = [cover, f1] + ([mid] if mid else []) + [f2, J("executive_brief.pdf")] + [body[n] for n in topics]
        subprocess.run(["pdfunite", *parts, J(package_name)], check=True)
        if pdf_pages(J(package_name)) != p - 1:
            raise SystemExit(f"the package has {pdf_pages(J(package_name))} pages; the contents page was built for {p - 1}")
        found = {}
        for name in allowed:
            text_ = pdf_text(J(name)) if name.endswith(".pdf") else open(J(name), encoding="utf8", errors="ignore").read() if name.endswith(".html") else "\n".join(slide_texts(J(name)))
            if banned_in(text_):
                found[name] = banned_in(text_)
        if found:
            raise SystemExit("not released: a file contains words that must not reach the client: " + json.dumps(found, ensure_ascii=False))
        os.makedirs(out_dir, exist_ok=True)
        for name in allowed:
            shutil.copy(J(name), os.path.join(out_dir, name))
    extra = sorted(set(os.listdir(out_dir)) - set(allowed))
    if extra or sorted(os.listdir(out_dir)) != sorted(allowed):
        raise SystemExit(f"the client folder does not match the allowed list; unexpected: {extra}")
    return allowed, toc


def sha256(f):
    h = hashlib.sha256()
    for chunk in iter(lambda fh=open(f, "rb"): fh.read(1 << 20), b""):
        h.update(chunk)
    return h.hexdigest()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--brief-dir", required=True); ap.add_argument("--topics-dir", required=True); ap.add_argument("--out-dir")
    ap.add_argument("--topics"); ap.add_argument("--manifest")
    ap.add_argument("--accept-unchecked-edits", action="store_true"); ap.add_argument("--check-only", action="store_true")
    a = ap.parse_args(argv)
    brief_dir, topics_dir = os.path.abspath(a.brief_dir), os.path.abspath(a.topics_dir)
    cfile = os.path.join(os.environ.get("Q4GEN_INPUTS") or paths.DATA, "client.json")
    client_cfg = load(cfile if os.path.exists(cfile) else os.path.join(paths.HERE, "client_default.json"))
    topics = [int(x) for x in a.topics.split(",")] if a.topics else list(client_cfg["topics"])
    bad, status = gates(brief_dir, topics_dir, topics, a.accept_unchecked_edits)
    if bad:
        print("NOT RELEASED\n  " + "\n  ".join(bad)); return 1
    if a.check_only:
        print("ready: every gate passes"); return 0
    if not a.out_dir:
        raise SystemExit("say --out-dir, a new or empty folder for the client's files")
    out_dir = os.path.abspath(a.out_dir)
    if os.path.exists(out_dir) and os.listdir(out_dir):
        raise SystemExit(f"{out_dir} is not empty; the client folder must start empty so nothing else can be in it")
    files, toc = build(brief_dir, topics_dir, topics, out_dir, client_cfg["client"])
    manifest = {"made": datetime.datetime.now().isoformat(timespec="seconds"), "client": client_cfg["client"], "period": T.PERIOD, "client_folder": out_dir,
                "brief_dir": brief_dir, "topics_dir": topics_dir, "topics": topics, "unchecked_edits_accepted_at_release": bool(a.accept_unchecked_edits),
                "gates": status, "contents": [{"part": n, "first_page": pg} for n, pg in toc],
                "files": [{"name": f, "sha256": sha256(os.path.join(out_dir, f)), "bytes": os.path.getsize(os.path.join(out_dir, f))} for f in files]}
    mpath = os.path.abspath(a.manifest) if a.manifest else out_dir.rstrip("/") + "_manifest.json"
    json.dump(manifest, open(mpath, "w", encoding="utf8"), indent=1, ensure_ascii=False)
    print(json.dumps({"released": len(files), "client_folder": out_dir, "manifest": mpath, "package_pages": pdf_pages(os.path.join(out_dir, files[0]))}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
