"""Apply an editor's wording to a finished chapter and render it again. No model call.

    chapter_edit.py <n>        reads out/t<n>/editor_decisions.json:
        [{"where": "tension1.body", "old": "<sentence as printed>", "new": "<the editor's sentence>", "by": "...", "note": "..."}]
    chapter_edit.py <n> --close             after `gate.py run <n> --confirm`: takes that pass as the recheck of the reworded items
    chapter_edit.py <n> --accept-unchecked  records that the rewording goes out without a recheck (the release step reports it)

A reworded item has not been through the reasoning check as it now reads, so the chapter is not rendered as final
until one of the two commands above has been run. An approval ("decision": "approve") changes no text and needs neither.

A new sentence may cite a primary source from <inputs>/background/sources.json as [b9]. Code adds that source to the
chapter's source list (once, as the next number) and replaces [b9] with the number, so the citation resolves to the
source's own link. The edit is refused if the old sentence is not there or the chapter's code checks then fail.
"""
import copy, json, os, re, subprocess, sys

import paths  # noqa: E402
HERE = paths.HERE
import brief as B, gate as G, prune as P  # noqa: E402
S, C = B.S, B.C
n = OUT = None                      # set by main()
F = lambda f: os.path.join(OUT, f)


def main(argv=None):
    global n, OUT
    argv = sys.argv if argv is None else argv
    n = int(argv[1]); OUT = paths.topic_dir(n)
    paths.enter_site()
    if "--close" in argv:
        return close()
    decs = json.load(open(F("editor_decisions.json"), encoding="utf8"))
    ch = json.load(open(F("chapter.json"), encoding="utf8")); cards = json.load(open(F("cards.json"), encoding="utf8")) if os.path.exists(F("cards.json")) else []
    corpus = json.load(open(F("corpus.json"), encoding="utf8"))
    back = {b["src"]["id"]: b["src"] for b in B.background(chapters=True)}
    done = []
    MODEL_DEV = {k: ("" if isinstance(v, str) else [] if isinstance(v, list) else None) for k, v in ch["developments"][0].items()}
    _, _, arts0 = C.load_inputs(n)
    def failing(ch_, cards_, arts_):
        r = C.check(ch_, arts_, pruned=True)
        return {(x["kind"], x["id"]) for x in r["items"] if not x["ok"]} | {("card", i) for i, c in enumerate(S.check_cards(copy.deepcopy(cards_), ch_)["cards"]) if not c["ok"]} | ({("structure", 0)} if r["summary"]["structure_problems"] else set())
    before = failing(ch, cards, arts0)
    refused, approved = [], []
    for d in decs:                          # each decision stands or falls alone: it is taken only if no code check newly fails
        if d.get("decision") == "approve" or d["new"] == d["old"]:
            approved.append(d["where"]); continue
        t_ch, t_cards, t_corpus, new = copy.deepcopy(ch), copy.deepcopy(cards), copy.deepcopy(corpus), d["new"]
        ident, field = d["where"].split(".", 1)
        added = []
        for bid in re.findall(r"\[(b\d+)\]", new):
            src = back[bid]
            row = next((x for x in t_corpus if x["uri"] == src["uri"] and x.get("background") == bid), None)
            if not row:
                row = {"title": src["title"], "uri": src["uri"], "source": src["source"], "date": src["date"], "background": bid,
                       "text": open(os.path.join(B.IN, "background", src["file"]), encoding="utf8").read(), "part": "primary source added by an editor", "collection": "", "n": max(x["n"] for x in t_corpus) + 1}
                t_corpus.append(row)
            dev_id = "p" + bid
            if not any(x["id"] == dev_id for x in t_ch["developments"]):
                long = [q for q in src["quotes"] if len(q.split()) >= 8]
                t_ch["developments"].append({**MODEL_DEV, "id": dev_id, "what": src["label"] + ": " + " ".join(f'"{q}"' for q in long) + f" [{row['n']}]", "when": src["date"],
                                             "evidence": [{"n": row["n"], "quote": q} for q in long], "reading": "Stated by the organisation itself; added by an editor as the primary source.",
                                             "not_shown": src["not_shown"], "added_by_editor": True})
            added.append(dev_id); new = new.replace(f"[{bid}]", f"[{row['n']}]")
        box, key = P.slot(t_ch, t_cards, ident, field)
        if new in str(box[key]):
            done.append(d["where"]); continue
        if d["old"] not in str(box[key]):
            refused.append((d["where"], "the old sentence is not there")); continue
        swapped = P.replace_sentence(box[key], d["old"], new)
        if swapped is None:
            refused.append((d["where"], "the old sentence is there more than once, or only inside a longer sentence")); continue
        box[key] = swapped
        if isinstance(box, dict) and isinstance(box.get("rests_on"), list):
            box["rests_on"] += [x for x in added if x not in box["rests_on"]]
        arts_ = [{"n": x["n"], "title": x["title"], "uri": x["uri"], "source": x.get("source") or "", "date": x.get("date") or "", "summary": "", "text": x.get("text") or ""} for x in t_corpus]
        worse = failing(t_ch, t_cards, arts_) - before
        if worse:
            refused.append((d["where"], "a code check fails with this wording: " + str(sorted(worse))[:120])); continue
        ch, cards, corpus = t_ch, t_cards, t_corpus; done.append(d["where"])
    json.dump(corpus, open(F("corpus.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    _, _, arts = C.load_inputs(n)
    res, cres = C.check(ch, arts, pruned=True), S.check_cards(copy.deepcopy(cards), ch)
    json.dump(ch, open(F("chapter.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump(cards, open(F("cards.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump(res, open(F("checks.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    gf = json.load(open(F("gate_final.json"), encoding="utf8"))
    now = {it["id"]: it["sha"] for it in G.chapter_items(n)[0]}
    # A reworded item has not been through the reasoning check as it now reads. It waits for the confirm pass
    # (gate.py run <n> --confirm, then --close here), or for an explicit --accept-unchecked, which is recorded.
    waiting = sorted(set(gf.get("changed") or []) | {i for i in now if gf["final"].get(i) != now[i]})
    gf["final"] = now
    gf["editor_revised"] = sorted(set(gf.get("editor_revised") or []) | {d["where"] for d in decs})
    if "--accept-unchecked" in argv:
        gf["unchecked_edits_accepted"] = sorted(set(gf.get("unchecked_edits_accepted") or []) | set(waiting)); waiting = []
    gf["changed"] = waiting
    json.dump(gf, open(F("gate_final.json"), "w", encoding="utf8"), indent=1)
    json.dump({"reworded": done, "approved_as_written": approved, "refused_by_code": refused}, open(F("editor_result.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    print(json.dumps({"topic": n, "reworded": len(done), "approved_as_written": len(approved), "refused_by_code": refused, "waiting_for_recheck": waiting}, ensure_ascii=False))
    render(waiting)


def close():
    """After `gate.py run <n> --confirm`: take the confirm pass as the recheck of the reworded items. A sentence it
    still objects to goes back on the editor's list; nothing is rewritten or deleted here."""
    gf = json.load(open(F("gate_final.json"), encoding="utf8"))
    waiting = gf.get("changed") or []
    if not waiting:
        print("nothing is waiting for a recheck"); return render([])
    if not os.path.exists(F("gate_confirm.json")):
        raise SystemExit(f"run gate.py run {n} --confirm first")
    now = {it["id"]: it["sha"] for it in G.chapter_items(n)[0]}
    conf = {it["id"]: it for it in json.load(open(F("gate_confirm.json"), encoding="utf8"))["items"]}
    stale = [i for i in waiting if i not in conf or conf[i]["sha"] != now.get(i)]
    if stale:
        raise SystemExit(f"the confirm pass on disk does not cover the text as it now reads for {stale}; run gate.py run {n} --confirm")
    todo = json.load(open(F("sources_round_for_editor.json"), encoding="utf8")) if os.path.exists(F("sources_round_for_editor.json")) else []
    listed, added = {t["sentence"] for t in todo}, 0
    for i in waiting:
        text = {x["s"]: x for x in conf[i]["sentences"]}
        for o in conf[i]["counted"]:
            s_ = text[int(o["s"])]
            if o["type"] in G.E.HARD and s_["text"] not in listed and not (i.startswith("scenario") and s_["field"] == "title"):
                todo.append({"where": f"{i}.{s_['field']}", "sentence": s_["text"], "why": f"after an editor's rewording the check objects ({o['type']}): {o['needs']}",
                             "disputed": o["item_phrase"], "evidence": o.get("evidence_phrase") or ""})
                listed.add(s_["text"]); added += 1
    json.dump(todo, open(F("sources_round_for_editor.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    gf["rechecked"] = sorted(set(gf.get("rechecked") or []) | set(waiting)); gf["changed"] = []
    json.dump(gf, open(F("gate_final.json"), "w", encoding="utf8"), indent=1)
    print(json.dumps({"topic": n, "rechecked": waiting, "new_for_an_editor": added}))
    render([])


def render(waiting):
    import textutil
    if waiting:
        print(f"not rendered: {len(waiting)} reworded items have not been rechecked ({', '.join(waiting)[:200]}). Price it with `gate.py run {n} --confirm --dry-run`, "
              f"run it, then `chapter_edit.py {n} --close`. To send the rewording without a recheck, `chapter_edit.py {n} --accept-unchecked` records that choice."); return
    still = textutil.open_flags(OUT)
    if still:
        print(f"not rendered: {len(still)} flagged sentences have no decision yet ({'; '.join(t['where'] for t in still)[:200]})"); return
    p = subprocess.run([sys.executable, os.path.join(HERE, "render_one.py"), str(n)], capture_output=True, text=True, cwd=paths.ROOT, env=paths.child_env())
    print("rendered" if p.returncode == 0 else "RENDER FAILED: " + (p.stdout + p.stderr)[-500:])


if __name__ == "__main__":
    main()
