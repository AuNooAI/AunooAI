import json, os, time


def chapter():
    """A chapter small enough to read: two developments, one scenario per horizon, one of everything else."""
    devs = [{"id": "d1", "what": "Publisher A signed a licence with an AI company [1].", "when": "2026-09-01", "evidence": [{"n": 1, "quote": "signed a licence with an AI company on 1 September"}], "not_shown": "the price"},
            {"id": "d2", "what": "A funder proposed a rule on open access [2].", "when": "2026-10-01", "evidence": [{"n": 2, "quote": "proposed a rule on open access for funded papers"}], "not_shown": "whether it will pass"}]
    sc = [{"title": f"Scenario {h}", "type": h, "timeframe": "0-6 months", "description": "Licences may spread. More publishers could sign.", "assumption": "Deals continue.", "rests_on": ["d1"]} for h in ("h1", "h2", "h3")]
    return {"developments": devs, "topic_briefing": {"headline": "Licences spread", "lede": "One publisher signed a licence [1].", "intelligence_view": "This is early.", "tensions": [{"body": "Open access rules pull the other way [2]."}]},
            "scenarios": sc, "strategic_recommendations": [{"headline": "Review licence terms", "rationale": "One licence was signed [1]. Terms are not public.", "horizon": "0-6 months", "rests_on": ["d1"]}],
            "next_steps": [{"action": "List current licences.", "rests_on": ["d1"]}], "key_insights": ["A licence was signed [1]."],
            "executive_decision_framework": {"principles": [{"headline": "Know your terms", "body": "Read each licence. Compare them."}]}}


def deck(path, cover="WILEY HORIZONS · FORESIGHT", intro=7, body=("TOPIC 1", "Scenario", "Sources"), marker=None):
    """A slide deck shaped like a chapter deck: a cover, `intro` opening slides, the chapter's own cover, the body."""
    from pptx import Presentation
    from pptx.util import Inches
    prs = Presentation()
    for t in [cover] + [f"AUNOO\nintro {i}" for i in range(1, intro + 1)] + [cover + "\nchapter"] + list(body):
        s = prs.slides.add_slide(prs.slide_layouts[6])
        s.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1)).text_frame.text = t + (("\n" + marker) if marker else "")
    prs.save(path)


def topic_folder(d, gate_module, **over):
    """A chapter folder that passes every gate. Keyword arguments replace or add files (a value of None removes one)."""
    os.makedirs(d, exist_ok=True)
    ch = chapter()
    files = {"chapter.json": ch, "cards.json": [], "corpus.json": [{"n": 1, "title": "a", "uri": "https://a.example/1", "text": "x"}, {"n": 2, "title": "b", "uri": "https://b.example/2", "text": "y"}],
             "checks.json": {"summary": {"items_failed": 0, "structure_problems": []}, "developments": [{"ok": True}], "items": []}}
    for name, val in files.items():
        json.dump(val, open(os.path.join(d, name), "w"))
    shas = {it["id"]: it["sha"] for it in gate_module.chapter_items(1, ch, [])[0]}
    json.dump({"final": shas, "changed": [], "below_minimum": {}}, open(os.path.join(d, "gate_final.json"), "w"))
    deck(os.path.join(d, "render.pptx")); open(os.path.join(d, "render.html"), "w").write("<html>chapter</html>")
    for name, val in over.items():
        p = os.path.join(d, name.replace("__", "."))
        if val is None:
            os.remove(p)
        else:
            json.dump(val, open(p, "w"))
    now = time.time()
    for name in ("chapter.json", "cards.json", "checks.json"):
        if os.path.exists(os.path.join(d, name)):
            os.utime(os.path.join(d, name), (now - 60, now - 60))
    return d


def brief_folder(d, **checks):
    os.makedirs(d, exist_ok=True)
    res = {k: {"result": checks.get(k, "PASS"), "problems": []} for k in ("sections", "rebuild", "citations", "quotations", "formats", "layout")}
    json.dump({}, open(os.path.join(d, "brief.json"), "w"))
    open(os.path.join(d, "brief.html"), "w").write("<html>brief</html>"); deck(os.path.join(d, "brief.pptx"), intro=1)
    json.dump({"file": checks.get("file", "brief"), "checks": res}, open(os.path.join(d, "export_checks.json"), "w"))
    json.dump({"items": 3, "uncovered": checks.get("uncovered", 0), "flags": 1, "undecided": checks.get("undecided", 0)}, open(os.path.join(d, "review.json"), "w"))
    now = time.time()
    os.utime(os.path.join(d, "brief.json"), (now - 120, now - 120)); os.utime(os.path.join(d, "brief.pptx"), (now - 60, now - 60))
    return d
