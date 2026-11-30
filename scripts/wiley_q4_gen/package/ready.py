"""Refuses to build the package unless the brief and every chapter are final. No model call, nothing is written.

    ready.py      exit 0 and "ready", or exit 1 with each reason

For each chapter: no failed code check, the reasoning check closed, no flagged sentence still printed without an
editor's decision, the slides made after the last change to the text and not marked as a draft, and the eight opening
slides where build_package.sh expects them (it takes slides 9 onward as the chapter). For the brief: every export check
PASS, every flag decided, and the slides made after brief.json.
"""
import json, os, sys

G = "/home/orochford/tenants/wileytest.aunoo.ai/work/q4_gen"
BRIEF = os.path.join(G, "out", "brief_rebuild_20261127b")
TOPICS = (1, 2, 3, 5, 6)
sys.path.insert(0, G)
import textutil  # noqa: E402  (sentence helpers only: no model, no database)
from pptx import Presentation  # noqa: E402

load = lambda p: json.load(open(p, encoding="utf8"))
mtime = os.path.getmtime
bad = []
for n in TOPICS:
    d, why = os.path.join(G, "out", f"t{n}"), []
    P = lambda f: os.path.join(d, f)
    c = load(P("checks.json"))
    if c["summary"]["items_failed"] or c["summary"]["structure_problems"] or any(not x["ok"] for x in c["developments"]):
        why.append("code checks fail")
    for f in ("cards_checks.json",):
        if os.path.exists(P(f)) and load(P(f))["summary"].get("failed"):
            why.append("card checks fail")
    gf = load(P("gate_final.json")) if os.path.exists(P("gate_final.json")) else None
    if gf is None or gf.get("changed") or gf.get("below_minimum"):
        why.append("the reasoning check is not closed")
    flags = textutil.open_flags(d)
    if flags:
        why.append(f"{len(flags)} flagged sentences have no editor decision")
    if mtime(P("render.pptx")) < max(mtime(P("chapter.json")), mtime(P("cards.json"))):
        why.append("the slides are older than the text")
    slides = [" ".join(sh.text_frame.text for sh in s.shapes if sh.has_text_frame) for s in Presentation(P("render.pptx")).slides]
    if any("draft, not for delivery" in t for t in slides):
        why.append("the slides are marked as a draft")
    first = lambda i: slides[i].strip()[:14]
    if not (len(slides) <= 200 and first(0) == "WILEY HORIZONS" and first(8) == "WILEY HORIZONS" and all(first(i).startswith("AUNOO") for i in range(1, 8))):
        why.append("the opening slides are not the eight build_package.sh expects")
    bad += [f"topic {n}: {w}" for w in why]

e, r = load(os.path.join(BRIEF, "export_checks.json")), load(os.path.join(BRIEF, "review.json"))
bad += [f"brief: export check {k} is {v['result']}" for k, v in e["checks"].items() if v["result"] != "PASS"]
if r["undecided"] or r["uncovered"]:
    bad.append(f"brief: {r['undecided']} flags undecided, {r['uncovered']} items not covered by the reasoning check")
if mtime(os.path.join(BRIEF, "brief.pptx")) < mtime(os.path.join(BRIEF, "brief.json")):
    bad.append("brief: the slides are older than brief.json")
if mtime(os.path.join(BRIEF, "export_checks.json")) < mtime(os.path.join(BRIEF, "brief.pptx")):
    bad.append("brief: the export checks are older than the slides; run check_export.py --final")
print("ready" if not bad else "NOT READY\n  " + "\n  ".join(bad))
sys.exit(1 if bad else 0)
