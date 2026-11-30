"""Check one finished chapter against the dated primary sources (<inputs>/background/sources.json) and correct only
what they contradict. The chapter was written from news reports; a filing, a company's results or a signed law may say
something different, or show that a "would" has already happened.

    chapter_sources.py <n> [--dry-run] [--full] [--round <name>] [--only <source id>] [--model-repair]

Steps, all on out/t<n>: the items that name a source's subject get that source as extra evidence; two check passes on
those items only (gate_src{ROUND}_pass1, gate_src{ROUND}_pass2). What the passes hold is listed for an editor in
sources_round_for_editor.json, and the chapter is rendered only when every listed sentence has a decision
(chapter_edit.py). Nothing is rewritten or deleted.

With --model-repair (the route used on 27 Nov 2026): one model correction per held sentence, taken only if the objected
words are gone and the code checks still pass; a confirm pass; what the confirm pass still objects to goes to the
editor. The files as they were are kept in out/t<n>/before_sources_round/.
"""
import collections, json, os, re, shutil, subprocess, sys

import paths  # noqa: E402
HERE = paths.HERE
import brief as B, gate as G, prune as P  # noqa: E402
n = OUT = None                      # set by setup(), which main() calls
DRY = FULL = REPAIR = False
ROUND = ONLY = ""
MODEL = "claude-opus-5-5"


def setup(argv):
    global n, OUT, DRY, ROUND, FULL, ONLY, REPAIR
    n, DRY = int(argv[1]), "--dry-run" in argv
    ROUND = argv[argv.index("--round") + 1] if "--round" in argv else ""          # a later round after a source is added
    FULL = "--full" in argv          # every item of the chapter, for a chapter that never had the reasoning check
    if FULL: ROUND = "full"
    ONLY = argv[argv.index("--only") + 1] if "--only" in argv else ""            # that round checks only the items the new source bears on
    REPAIR = "--model-repair" in argv    # off unless asked: the check lists what it disputes and an editor decides
    OUT = paths.topic_dir(n)


_plain = G.chapter_items


def with_sources(n_, chapter=None, cards=None):
    items, texts = _plain(n_, chapter, cards)
    for b in B.background(chapters=True):
        rx, ref = b["src"].get("chapter_attach") or b["src"]["attach"], "t0:" + b["src"]["id"]
        for it in items:
            if re.search(rx, " ".join(s["text"] for s in it["sentences"])):
                it["evidence"] = it["evidence"] + [ref]
                texts[ref] = B.ev_text(b["dev"])
    return items, texts


def affected():
    items, texts = with_sources(n)
    if FULL:
        return [it for it in items if it["sentences"]], texts
    return [it for it in items if any(e.startswith("t0:") and (not ONLY or e == "t0:" + ONLY) for e in it["evidence"]) and it["sentences"]], texts


def collect(n_):
    now = {it["id"]: it for it in with_sources(n_)[0]}
    per = [collections.defaultdict(list), collections.defaultdict(list)]
    for k in (1, 2):
        for it in json.load(open(os.path.join(OUT, f"gate_src{ROUND}_pass{k}.json"), encoding="utf8"))["items"]:
            if it["sha"] != now[it["id"]]["sha"]:
                raise SystemExit(f"{it['id']} changed after source pass {k}")
            text = {s["s"]: (s["field"], s["text"]) for s in it["sentences"]}
            for o in it["counted"]:
                per[k - 1][(it["id"],) + text[int(o["s"])]].append(o)
    hard = set(G.E.HARD) | set(G.BRIEF_TYPES)
    held = collections.defaultdict(list)
    for key in set(per[0]) | set(per[1]):
        obs = per[0].get(key, []) + per[1].get(key, [])
        if any(o["type"] in hard for o in obs) or (key in per[0] and key in per[1]):
            held[key[0]].append((key[1], key[2], obs))
    return held


def main(argv=None):
    setup(sys.argv if argv is None else argv)
    paths.enter_site()
    items, texts = affected()
    print(json.dumps({"items_given_a_primary_source": [it["id"] for it in items]}))
    if not items:
        return
    for k in ("1", "2"):
        old = os.path.join(OUT, f"gate_pass{k}.json")       # a full pass made earlier counts if the text has not changed since
        if FULL and not DRY and os.path.exists(old) and not os.path.exists(os.path.join(OUT, f"gate_src{ROUND}_pass{k}.json")):
            now = {it["id"]: it["sha"] for it in items}
            was = {it["id"]: it["sha"] for it in json.load(open(old, encoding="utf8"))["items"]}
            if all(was.get(i) == h for i, h in now.items()):
                shutil.copy(old, os.path.join(OUT, f"gate_src{ROUND}_pass{k}.json"))
        if DRY or not os.path.exists(os.path.join(OUT, f"gate_src{ROUND}_pass{k}.json")):
            G.run_pass(items, texts, OUT, f"gate_src{ROUND}_pass{k}", n, MODEL, DRY, extra=G.BRIEF_TYPES)
            items, texts = affected()
    if DRY:
        return
    held = collect(n)
    print(json.dumps({"sentences_held": sum(len(v) for v in held.values())}))
    if not held:
        return
    if not REPAIR:        # the rule since 30 Nov 2026: the check stands as a list for the editor; nothing is rewritten (no model call)
        import copy
        import steps as S
        todo = [{"where": f"{ident}.{field}", "sentence": sent, "why": "; ".join(sorted({f"{o['type']}: {o['needs']}" for o in obs}))[:400],
                 "disputed": obs[0]["item_phrase"], "evidence": obs[0].get("evidence_phrase") or ""} for ident, lst in held.items() for field, sent, obs in lst]
        json.dump(todo, open(os.path.join(OUT, "sources_round_for_editor.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
        ch = json.load(open(os.path.join(OUT, "chapter.json"), encoding="utf8")); cards = json.load(open(os.path.join(OUT, "cards.json"), encoding="utf8"))
        _, _, arts = B.C.load_inputs(n)
        json.dump(B.C.check(ch, arts, pruned=True), open(os.path.join(OUT, "checks.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
        P.close_gate(n, "two full passes; nothing rewritten; the disputed sentences are in sources_round_for_editor.json")
        print(json.dumps({"corrected": 0, "for_an_editor": len(todo)}))
        return render()
    keep = os.path.join(OUT, "before_sources_round" + ROUND); os.makedirs(keep, exist_ok=True)
    for f in ("chapter.json", "cards.json", "checks.json", "cards_checks.json", "dropped.json", "render.pptx", "render.html"):
        if os.path.exists(os.path.join(OUT, f)) and not os.path.exists(os.path.join(keep, f)):
            shutil.copy(os.path.join(OUT, f), os.path.join(keep, f))
    for f in ("gate_repair_reply.txt", "gate_repair.json", "gate_confirm.json", "gate_final.json"):      # the first round's files; this round writes its own
        if os.path.exists(os.path.join(OUT, f)) and not os.path.exists(os.path.join(keep, f)):
            shutil.move(os.path.join(OUT, f), os.path.join(keep, f))
    G.chapter_items, P.collect = with_sources, collect
    G.E.HARD = tuple(G.E.HARD) + tuple(G.BRIEF_TYPES)
    import steps as S, copy
    plain_cards = S.check_cards

    def check_cards(cards, ch):
        """A date or figure a correction takes from an attached primary source is not "missing from the developments"."""
        res = plain_cards(cards, ch)
        its, tx = with_sources(n, ch, cards)
        for i, c in enumerate(res["cards"]):
            src = " ".join(tx[e] for it in its if it["id"] == f"card{i}" for e in it["evidence"] if e.startswith("t0:"))
            left = []
            for pr in c["problems"]:
                m = re.match(r"figures or deadlines not in the developments behind this card: (.*)", pr)
                if not (m and src and all(re.search(r"(?<!\d)" + re.escape(f.strip()) + r"(?!\d)", src) for f in m.group(1).split(","))):
                    left.append(pr)
            c["problems"], c["ok"] = left, not left
        res["summary"]["failed"] = sum(1 for c in res["cards"] if not c["ok"])
        return res
    S.check_cards = check_cards

    def borrowed(ident, old, new):
        """True when a corrected sentence keeps a citation number [n] but takes two or more new words from an attached
        primary source: the number points at a news article that does not say them."""
        if not B.C.CITE.search(new):
            return False
        its, tx = with_sources(n)
        src = " ".join(tx[e] for it in its if it["id"] == ident for e in it["evidence"] if e.startswith("t0:")).lower()
        words = lambda t: set(re.findall(r"[a-z]{5,}", t.lower()))
        return len([w for w in words(new) - words(old) if w in src]) >= 2
    P.EXTRA_REJECT = borrowed
    if not os.path.exists(os.path.join(OUT, "gate_repair.json")):
        P.repair(n)
    final = json.load(open(os.path.join(OUT, "gate_final.json"), encoding="utf8"))
    P_ = lambda f: os.path.join(OUT, f)
    its, tx = with_sources(n)
    if final.get("changed") and not os.path.exists(P_("gate_confirm.json")):
        G.run_pass([it for it in its if it["id"] in set(final["changed"])], tx, OUT, "gate_confirm", n, MODEL, False, extra=G.BRIEF_TYPES)
    # Nothing is deleted. A correction that was taken stays; what the confirm pass still objects to, and what could not
    # be corrected, is listed for an editor (the rule the brief has used since 27 Nov 2026).
    rep = json.load(open(P_("gate_repair.json"), encoding="utf8"))
    todo = [{"where": ident, "sentence": s_, "why": "no acceptable correction was found", "proposed": next((x.get("new") for x in rep["log"] if x.get("old") == s_), "")}
            for ident, lst in rep["still_held"].items() for s_ in lst]
    if os.path.exists(P_("gate_confirm.json")):
        for it in json.load(open(P_("gate_confirm.json"), encoding="utf8"))["items"]:
            text = {x["s"]: x for x in it["sentences"]}
            for o in it["counted"]:
                if o["type"] in G.E.HARD:
                    todo.append({"where": f"{it['id']}.{text[int(o['s'])]['field']}", "sentence": text[int(o["s"])]["text"], "why": f"after correction the check still objects ({o['type']}): {o['needs']}",
                                 "disputed": o["item_phrase"], "evidence": o.get("evidence_phrase") or ""})
    json.dump(todo, open(P_("sources_round_for_editor.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    ch = json.load(open(P_("chapter.json"), encoding="utf8")); cards = json.load(open(P_("cards.json"), encoding="utf8")) if os.path.exists(P_("cards.json")) else []
    _, _, arts = B.C.load_inputs(n)
    res, cres = B.C.check(ch, arts, pruned=True), check_cards(copy.deepcopy(cards), ch)
    json.dump(res, open(P_("checks.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump(cres, open(P_("cards_checks.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    P.close_gate(n, "as it stood after the first round, with the corrections of the primary-source round; sentences still disputed are in sources_round_for_editor.json")
    print(json.dumps({"corrected": sum(1 for x in rep["log"] if x["what"] == "corrected"), "for_an_editor": len(todo), "code_checks_failed": res["summary"]["items_failed"], "cards_failed": cres["summary"]["failed"], "cards": len(cards)}))
    for t in todo:
        print("   EDITOR:", t["where"], "|", t["sentence"][:150], "|", t["why"][:160])
    render()


def render():
    """Render the chapter if nothing is open. render_one.py refuses while a listed sentence has no editor's decision."""
    import textutil
    still = textutil.open_flags(OUT)
    if still:
        print(f"not rendered: {len(still)} sentences wait for an editor. Write {os.path.join(OUT, 'editor_decisions.json')} and run chapter_edit.py {n}."); return
    p = subprocess.run([sys.executable, os.path.join(HERE, "render_one.py"), str(n)], capture_output=True, text=True, cwd=paths.ROOT, env=paths.child_env())
    print("rendered" if p.returncode == 0 else "RENDER FAILED: " + (p.stdout + p.stderr)[-400:])


if __name__ == "__main__":
    main()
