"""Delete from a chapter what the reasoning check held. Nothing is rewritten. Free.

    prune.py <n> --flag     the rule since 30 Nov 2026, and what run_topic.py uses: nothing is rewritten or deleted. The held
                            sentences are listed for an editor (sources_round_for_editor.json); chapter_edit.py applies
                            the decisions. The commands below are the older route and need run_topic.py --model-repair.
    prune.py <n> --show     what would be deleted or dropped, and whether the chapter keeps its minimums; changes nothing
    prune.py <n>            apply deletion only: writes chapter.json, cards.json, dropped.json, checks.json, gate_final.json
    prune.py <n> --repair   paid: ONE correction per held sentence; code takes it only if the objected words are gone and
                            the item still passes its code checks. Then: gate.py run <n> --confirm
    prune.py <n> --finish   deletes what could not be corrected and what the confirm pass still holds; writes the final files
The normal order is --repair, the confirm pass, --finish. Deleting everything held (no --repair) removed all five cards
of topic 5 on 27 Nov, so it is the fallback, not the default.

Needs out/t<n>/gate_pass1.json and gate_pass2.json for exactly the current text (gate.py run <n> --pass 1 and 2). A
sentence held in either pass is removed. After a first prune, `gate.py run <n> --confirm` checks the items that
changed, and a second `prune.py <n>` removes anything held there. There is no third round: deleting cannot add a
fault, so the text is then final.

What is removed (spec 6.5):
  a held sentence in a scenario description, a rationale, the briefing text or a principle   the sentence
  a scenario left with no forecast sentence, or with a held assumption                        the scenario
  a held recommendation headline, next step, key insight, tension, or any field of a card    the item
  a held briefing headline                                                                    replaced by the topic name
A held scenario TITLE is recorded and not acted on: titles state the scenario without a hedge on purpose, and the
slide labels them as forecasts.
"""
import collections, copy, json, os, re, shutil, sys

import paths  # noqa: E402
HERE = paths.HERE
import chapter as C, gate as G  # noqa: E402
from textutil import replace_sentence, open_flags  # noqa: E402

MINIMUMS = {"scenarios": 6, "per_horizon": 1, "recommendations": 2, "next_steps": 2, "key_insights": 3, "tensions": 2, "principles": 2, "cards": 3}


def join(sents):
    return " ".join(s for s in sents if s.strip())


def apply(chapter, cards, held, topic):
    """held: {item id: {sentence text, ...}}. Returns (chapter, cards, log)."""
    ch, cards, log = copy.deepcopy(chapter), copy.deepcopy(cards), []
    items, _ = G.chapter_items(0, chapter=ch, cards=cards)
    by_id = {it["id"]: it for it in items}

    def left(ident, field):          # the field's sentences that were not held
        keep = [s["text"] for s in by_id[ident]["sentences"] if s["field"] == field and s["text"] not in held.get(ident, set())]
        gone = [s["text"] for s in by_id[ident]["sentences"] if s["field"] == field and s["text"] in held.get(ident, set())]
        for g in gone:
            log.append({"where": f"{ident}.{field}", "what": "sentence deleted", "text": g})
        return keep, gone
    hit = lambda ident, field: any(s["field"] == field and s["text"] in held.get(ident, set()) for s in by_id[ident]["sentences"])
    drop = lambda ident, why, text: log.append({"where": ident, "what": "item dropped: " + why, "text": text})

    b = ch.get("topic_briefing") or {}
    if "briefing" in by_id:
        if hit("briefing", "headline"):
            log.append({"where": "briefing.headline", "what": "replaced by the topic name", "text": b.get("headline")}); b["headline"] = topic
        for f in ("lede", "intelligence_view"):
            keep, gone = left("briefing", f)
            if gone: b[f] = join(keep)
    keep_t = []
    for i, t in enumerate(b.get("tensions") or []):
        if held.get(f"tension{i}"): drop(f"tension{i}", "held", t.get("body"))
        else: keep_t.append(t)
    b["tensions"] = keep_t
    keep_s, gone_titles = [], set()
    for i, s in enumerate(ch.get("scenarios") or []):
        ident = f"scenario{i}"
        if hit(ident, "title"):
            log.append({"where": ident + ".title", "what": "noted, not acted on (a title states the scenario plainly on purpose)", "text": s.get("title")})
        if hit(ident, "assumption"):
            drop(ident, "its assumption was held", s.get("title")); gone_titles.add(s.get("title")); continue
        keep, gone = left(ident, "description")
        if gone:
            if not any(not C.CITE.search(x) for x in keep):
                drop(ident, "no forecast sentence is left", s.get("title")); gone_titles.add(s.get("title")); continue
            s["description"] = join(keep)
        keep_s.append(s)
    ch["scenarios"] = keep_s
    keep_r = []
    for i, r in enumerate(ch.get("strategic_recommendations") or []):
        ident = f"recommendation{i}"
        if hit(ident, "headline"): drop(ident, "its headline was held", r.get("headline")); continue
        keep, gone = left(ident, "rationale")
        if gone and not keep: drop(ident, "no rationale is left", r.get("headline")); continue
        if gone: r["rationale"] = join(keep)
        keep_r.append(r)
    ch["strategic_recommendations"] = keep_r
    for key, prefix, show in (("next_steps", "next_step", lambda x: x.get("action")), ("key_insights", "insight", lambda x: x)):
        keep = []
        for i, x in enumerate(ch.get(key) or []):
            if held.get(f"{prefix}{i}"): drop(f"{prefix}{i}", "held", show(x))
            else: keep.append(x)
        ch[key] = keep
    edf = ch.get("executive_decision_framework") or {}
    keep_p = []
    for i, p in enumerate(edf.get("principles") or []):
        ident = f"principle{i}"
        if hit(ident, "headline"): drop(ident, "its headline was held", p.get("headline")); continue
        keep, gone = left(ident, "body")
        if gone and not keep: drop(ident, "no body is left", p.get("headline")); continue
        if gone: p["body"] = join(keep)
        keep_p.append(p)
    if edf: edf["principles"] = keep_p
    keep_c = []
    for i, c in enumerate(cards):
        if held.get(f"card{i}"):
            drop(f"card{i}", "held", c.get("topic_title")); continue
        c["source_scenarios"] = [x for x in c.get("source_scenarios") or [] if x.get("title") not in gone_titles]
        if not c["source_scenarios"]:
            drop(f"card{i}", "all its scenarios were dropped", c.get("topic_title")); continue
        keep_c.append(c)
    return ch, keep_c, log


def minimums(ch, cards):
    sc = ch.get("scenarios") or []
    have = {"scenarios": len(sc), "per_horizon": min(sum(1 for s in sc if s.get("type") == h) for h in ("h1", "h2", "h3")),
            "recommendations": len(ch.get("strategic_recommendations") or []), "next_steps": len(ch.get("next_steps") or []),
            "key_insights": len(ch.get("key_insights") or []), "tensions": len((ch.get("topic_briefing") or {}).get("tensions") or []),
            "principles": len((ch.get("executive_decision_framework") or {}).get("principles") or []), "cards": len(cards)}
    short = {k: (have[k], MINIMUMS[k]) for k in MINIMUMS if have[k] < MINIMUMS[k]}
    if not str((ch.get("topic_briefing") or {}).get("lede") or "").strip():
        short["briefing lede"] = (0, 1)
    return have, short


CARD_SLOT = {"topic_title": ("topic_title",), "opening_statement": ("opening_statement",), "minority_view": ("minority_view", "statement"),
             "primary_signal": ("primary_signal",), "condition_a": ("decision_fork", "condition_a", "condition"), "outcome_a": ("decision_fork", "condition_a", "outcome"),
             "condition_b": ("decision_fork", "condition_b", "condition"), "outcome_b": ("decision_fork", "condition_b", "outcome"),
             "action_first": ("action_window", "assessment", "action"), "action_then": ("action_window", "positioning", "action")}


def slot(ch, cards, ident, field):
    """(container, key) holding the text of one field of one item."""
    m = re.fullmatch(r"([a-z_]+?)(\d+)?", ident); kind, i = m.group(1), int(m.group(2)) if m.group(2) else None
    b = ch["topic_briefing"]
    if kind == "briefing": return b, field
    if kind == "tension": return b["tensions"][i], "body"
    if kind == "scenario": return ch["scenarios"][i], field
    if kind == "recommendation": return ch["strategic_recommendations"][i], field
    if kind == "next_step": return ch["next_steps"][i], "action"
    if kind == "insight": return ch["key_insights"], i
    if kind == "principle": return ch["executive_decision_framework"]["principles"][i], field
    if kind == "card":
        box = cards[i]
        for k in CARD_SLOT[field][:-1]: box = box[k]
        return box, CARD_SLOT[field][-1]
    raise KeyError(ident)


EXTRA_REJECT = None      # chapter_sources.py sets this: a correction may not put a primary source's words under an article's citation number


def collect(n):
    """{item id: [(field, sentence, [objections])]}: a hard objection in either pass, or a soft one on the same sentence in both."""
    out_dir = paths.topic_dir(n)
    now = {it["id"]: it for it in G.chapter_items(n)[0]}
    per = [collections.defaultdict(list), collections.defaultdict(list)]
    for k in (1, 2):
        f = os.path.join(out_dir, f"gate_pass{k}.json")
        if not os.path.exists(f): raise SystemExit(f"gate_pass{k}.json is missing; run gate.py run {n} --pass {k}")
        for it in json.load(open(f, encoding="utf8"))["items"]:
            if it["id"] not in now or it["sha"] != now[it["id"]]["sha"]:
                raise SystemExit(f"{it['id']} changed after pass {k}; run that pass again")
            text = {s["s"]: (s["field"], s["text"]) for s in it["sentences"]}
            for o in it["counted"]: per[k - 1][(it["id"],) + text[int(o["s"])]].append(o)
    held = collections.defaultdict(list)
    for key in set(per[0]) | set(per[1]):
        obs = per[0].get(key, []) + per[1].get(key, [])
        if any(o["type"] in G.E.HARD for o in obs) or (key in per[0] and key in per[1]):
            held[key[0]].append((key[1], key[2], obs))
    return held


def flag_list(held):
    """The held sentences as a list for an editor: where, the sentence, why, the words disputed and the evidence."""
    return [{"where": f"{ident}.{field}", "sentence": sent, "why": "; ".join(sorted({f"{o['type']}: {o['needs']}" for o in obs}))[:400],
             "disputed": obs[0]["item_phrase"], "evidence": obs[0].get("evidence_phrase") or ""}
            for ident, lst in held.items() for field, sent, obs in lst if not (ident.startswith("scenario") and field == "title")]


def close_gate(n, meaning, **more):
    """Write gate_final.json for the text as it now stands: the fingerprint of every item, nothing waiting for a
    confirm pass. What an editor still has to decide is in sources_round_for_editor.json, and render_one.py refuses
    while any of those sentences is printed without a decision."""
    P = lambda f: os.path.join(paths.topic_dir(n), f)
    ch = json.load(open(P("chapter.json"), encoding="utf8")); cards = json.load(open(P("cards.json"), encoding="utf8")) if os.path.exists(P("cards.json")) else []
    old = json.load(open(P("gate_final.json"), encoding="utf8")) if os.path.exists(P("gate_final.json")) else {}
    keep = {k: old[k] for k in ("editor_revised", "rechecked", "unchecked_edits_accepted") if k in old}
    json.dump({"final": {it["id"]: it["sha"] for it in G.chapter_items(n)[0]}, "changed": [], "below_minimum": minimums(ch, cards)[1],
               "meaning": meaning, **keep, **more}, open(P("gate_final.json"), "w", encoding="utf8"), indent=1)


def flag(n):
    """The rule the brief uses, for a chapter: after two full passes nothing is rewritten or deleted by a model or by
    code. The held sentences are listed for an editor (sources_round_for_editor.json). No model call."""
    P = lambda f: os.path.join(paths.topic_dir(n), f)
    todo = flag_list(collect(n))
    json.dump(todo, open(P("sources_round_for_editor.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    close_gate(n, "two full passes; nothing rewritten or deleted; the disputed sentences are in sources_round_for_editor.json")
    print(json.dumps({"for_an_editor": len(todo), "still_open": len(open_flags(paths.topic_dir(n)))}))
    for t in todo:
        print("   EDITOR:", t["where"], "|", t["sentence"][:150], "|", t["why"][:160])


def repair(n, dry_run=False, model="claude-opus-5-5"):
    """One correction per held sentence, written from the checked evidence phrase. Code takes it only if the words
    objected to are gone and the item still passes every code check. What is not taken is listed for deletion."""
    import steps as S
    out_dir = paths.topic_dir(n); P = lambda f: os.path.join(out_dir, f)
    ch = json.load(open(P("chapter.json"), encoding="utf8")); cards = json.load(open(P("cards.json"), encoding="utf8")) if os.path.exists(P("cards.json")) else []
    items, texts = G.chapter_items(n); by = {it["id"]: it for it in items}
    held = collect(n)
    rows = []
    for ident, lst in held.items():
        for field, sent, obs in lst:
            if ident.startswith("scenario") and field == "title": continue      # titles are stated plainly on purpose
            rows.append({"id": ident, "field": field, "sentence": sent,
                         "problems": [f"\"{o['item_phrase']}\" goes further than the evidence" + (f", which says \"{o['evidence_phrase']}\"" if o.get("evidence_phrase") else "") + f". {o['needs']}" for o in obs],
                         "evidence": [texts[e] for e in by[ident]["evidence"] if e in {o.get("evidence_id") for o in obs}] or [texts[e] for e in by[ident]["evidence"][:3]]})
    prompt = f"""A program checked sentences of one chapter of a foresight report against their evidence and found that each
sentence below says more than its evidence. Correct each one. Change as little as possible: keep the point, the
citation markers [n] and the length, and narrow the words named in "problems" until the sentence says no more than the
evidence does. Put back a missing limit ("possibly", "said", "according to", "proposed", "one journal", "one deal").
Do not give a cause the evidence does not give. Where a problem says a needed fact is nowhere in the evidence, take
that fact out. Do not add any fact, figure or citation. Never make a sentence longer than it was by more than ten
characters. If a sentence cannot be corrected, return "" for it.

Return ONE JSON object and nothing else:
{{"sentences": [{{"id": "<id>", "field": "<field>", "old": "<the sentence, copied exactly>", "new": "<the corrected sentence>"}}]}}

SENTENCES
{json.dumps(rows, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""
    if dry_run:
        print(json.dumps({"sentences_to_correct": len(rows), "worst_case_usd": round(S.worst_case(prompt, model, 12000), 2)})); return
    if os.path.exists(P("gate_repair_reply.txt")):
        reply = open(P("gate_repair_reply.txt"), encoding="utf8").read()
    else:
        reply, row = S.call(prompt, model=model, step="gate repair", n=n, max_output=12000)
        if row["finish_reason"] != "stop": raise SystemExit("the reply was cut off; nothing was changed")
        open(P("gate_repair_reply.txt"), "w", encoding="utf8").write(reply)
    fixes = {(x.get("id"), x.get("field"), x.get("old")): str(x.get("new") or "").strip() for x in S.salvage_list(reply, "sentences") if isinstance(x, dict)}
    _, _, arts = C.load_inputs(n)
    ok_before = {(x["kind"], x["id"]): x["ok"] for x in C.check(ch, arts)["items"]}
    cards_before = [v["ok"] for v in S.check_cards(copy.deepcopy(cards), ch)["cards"]]
    kind_of = lambda ident: re.fullmatch(r"([a-z_]+?)(\d+)?", ident).groups()
    log, still, changed = [], collections.defaultdict(list), []
    for ident, lst in held.items():
        for field, sent, obs in lst:
            if ident.startswith("scenario") and field == "title":
                log.append({"where": f"{ident}.title", "what": "noted, not changed (a title states the scenario plainly on purpose)", "old": sent}); continue
            new = fixes.get((ident, field, sent), "")
            gone = new and not any(C.norm(o["item_phrase"]) in C.norm(new) for o in obs)
            if gone and EXTRA_REJECT and EXTRA_REJECT(ident, sent, new): gone = False
            t_ch, t_cards = copy.deepcopy(ch), copy.deepcopy(cards)
            box, key = slot(t_ch, t_cards, ident, field)
            swapped = replace_sentence(box[key], sent, new) if gone else None
            fits = swapped is not None
            if fits:
                box[key] = swapped
                kind, i = kind_of(ident)
                if kind == "card":
                    fits = S.check_cards(copy.deepcopy(t_cards), t_ch)["cards"][int(i)]["ok"] or not cards_before[int(i)]
                else:
                    after = {(x["kind"], x["id"]): x["ok"] for x in C.check(t_ch, arts)["items"]}
                    key2 = ("briefing", "headline+lede+view") if kind == "briefing" else (kind, int(i))
                    fits = after.get(key2, True) or not ok_before.get(key2, True)
            if fits:
                ch, cards = t_ch, t_cards
                log.append({"where": f"{ident}.{field}", "what": "corrected", "old": sent, "new": new})
                if ident not in changed: changed.append(ident)
            else:
                still[ident].append(sent)
                log.append({"where": f"{ident}.{field}", "what": "no acceptable correction; listed for deletion", "old": sent, "new": new})
    json.dump(json.load(open(P("chapter.json"), encoding="utf8")), open(P("chapter_before_gate_repair.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    if os.path.exists(P("cards.json")): shutil.copy(P("cards.json"), P("cards_before_gate_repair.json"))
    json.dump(ch, open(P("chapter.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump(cards, open(P("cards.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump({"log": log, "still_held": still}, open(P("gate_repair.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    after = G.chapter_items(n)[0]
    json.dump({"final": {it["id"]: it["sha"] for it in after}, "changed": changed, "meaning": "awaiting the confirm pass on corrected items"},
              open(P("gate_final.json"), "w", encoding="utf8"), indent=1)
    print(json.dumps({"corrected": sum(x["what"] == "corrected" for x in log), "listed_for_deletion": sum(len(v) for v in still.values()), "to_confirm": changed}))
    for x in log:
        print("  ", x["where"], "|", x["what"]); print("      OLD:", str(x.get("old"))[:160]); print("      NEW:", str(x.get("new", ""))[:160])


def finish(n, show=False):
    """After repair and the confirm pass: delete what could not be corrected and what the confirm pass still holds."""
    out_dir = paths.topic_dir(n); P = lambda f: os.path.join(out_dir, f)
    ch = json.load(open(P("chapter.json"), encoding="utf8")); cards = json.load(open(P("cards.json"), encoding="utf8")) if os.path.exists(P("cards.json")) else []
    rep = json.load(open(P("gate_repair.json"), encoding="utf8"))
    held = collections.defaultdict(set)
    for ident, lst in rep["still_held"].items(): held[ident] |= set(lst)
    final = json.load(open(P("gate_final.json"), encoding="utf8"))
    if final.get("changed"):
        if not os.path.exists(P("gate_confirm.json")): raise SystemExit(f"run gate.py run {n} --confirm first")
        for it in json.load(open(P("gate_confirm.json"), encoding="utf8"))["items"]:
            text = {s["s"]: s for s in it["sentences"]}
            for o in it["counted"]:
                s = text[int(o["s"])]
                if o["type"] in G.E.HARD and not (it["id"].startswith("scenario") and s["field"] == "title"): held[it["id"]].add(s["text"])
    new_ch, new_cards, log = apply(ch, cards, held, C.topic_name(n))
    have, short = minimums(new_ch, new_cards)
    print(json.dumps({"deleted_or_dropped_after_correction": sum(1 for x in log if not x["what"].startswith("noted")), "left": have, "below_minimum": short}, indent=1))
    for x in log: print("  ", x["where"], "|", x["what"], "|", str(x["text"])[:120])
    if show: return
    import steps as S
    json.dump(new_ch, open(P("chapter.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump(new_cards, open(P("cards.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump(rep["log"] + log, open(P("dropped.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    _, _, arts = C.load_inputs(n)
    res = C.check(new_ch, arts, pruned=True)
    json.dump(res, open(P("checks.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    cres = S.check_cards(copy.deepcopy(new_cards), new_ch)
    json.dump(cres, open(P("cards_checks.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    after = G.chapter_items(n)[0]
    json.dump({"final": {it["id"]: it["sha"] for it in after}, "changed": [], "below_minimum": short,
               "meaning": "every item is as it stood in two full passes, or was corrected once and passed the confirm pass, or is such an item with held text deleted by code"},
              open(P("gate_final.json"), "w", encoding="utf8"), indent=1)
    print(json.dumps({"written": True, "code_checks_failed": res["summary"]["items_failed"], "structure_problems": res["summary"]["structure_problems"], "cards_failed": cres["summary"]["failed"]}))


def main():
    paths.enter_site()
    n = int(sys.argv[1]); show = "--show" in sys.argv
    if "--flag" in sys.argv:
        return flag(n)
    if "--repair" in sys.argv:
        return repair(n, dry_run="--dry-run" in sys.argv)
    if "--finish" in sys.argv:
        return finish(n, show)
    out_dir = paths.topic_dir(n)
    P = lambda f: os.path.join(out_dir, f)
    ch = json.load(open(P("chapter.json"), encoding="utf8"))
    cards = json.load(open(P("cards.json"), encoding="utf8")) if os.path.exists(P("cards.json")) else []
    now = {it["id"]: it for it in G.chapter_items(n)[0]}
    held, per_pass = collections.defaultdict(set), []
    names = ["gate_pass1.json", "gate_pass2.json"] + (["gate_confirm.json"] if os.path.exists(P("gate_confirm.json")) else [])
    for name in names:
        if not os.path.exists(P(name)):
            raise SystemExit(f"{name} is missing; run gate.py run {n} --pass 1 and --pass 2 first")
        this = set()
        for it in json.load(open(P(name), encoding="utf8"))["items"]:
            if it["id"] not in now or it["sha"] != now[it["id"]]["sha"]:
                if name == "gate_confirm.json": continue
                raise SystemExit(f"{it['id']} changed after {name} was made; run that pass again")
            for sn in it["held"]:
                text = next(s["text"] for s in it["sentences"] if s["s"] == sn)
                held[it["id"]].add(text); this.add((it["id"], text))
        per_pass.append(this)
    both = len(per_pass[0] & per_pass[1]); either = len(per_pass[0] | per_pass[1])
    new_ch, new_cards, log = apply(ch, cards, held, C.topic_name(n))
    have, short = minimums(new_ch, new_cards)
    total = sum(len(it["sentences"]) for it in now.values())
    summary = {"sentences": total, "held_in_either_pass": either, "held_in_both_passes": both,
               "share_of_sentences_held": round(either / max(total, 1), 2),
               "the_two_passes_agree_on": f"{both} of {either}" if either else "nothing held",
               "deleted_or_dropped": sum(1 for x in log if not x["what"].startswith("noted")), "left": have, "below_minimum": short}
    print(json.dumps(summary, indent=1))
    for x in log:
        print("  ", x["where"], "|", x["what"], "|", str(x["text"])[:120])
    if show:
        return
    json.dump(ch, open(P("chapter_before_prune.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump(new_ch, open(P("chapter.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    json.dump(new_cards, open(P("cards.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    old = json.load(open(P("dropped.json"), encoding="utf8")) if os.path.exists(P("dropped.json")) else []
    json.dump(old + log, open(P("dropped.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    _, _, arts = C.load_inputs(n)
    res = C.check(new_ch, arts, pruned=True)
    json.dump(res, open(P("checks.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    after = {it["id"]: it for it in G.chapter_items(n)[0]}
    changed = [i for i, it in after.items() if i not in now or it["sha"] != now[i]["sha"]]
    confirmed = "gate_confirm.json" in names
    json.dump({"final": {i: it["sha"] for i, it in after.items()}, "changed": [] if confirmed else changed, "below_minimum": short,
               "meaning": "every item is as it stood in two full passes, or is such an item with held text deleted by code"},
              open(P("gate_final.json"), "w", encoding="utf8"), indent=1)
    print(json.dumps({"written": True, "items_to_confirm": [] if confirmed else changed, "code_checks_failed": res["summary"]["items_failed"],
                      "structure_problems": res["summary"]["structure_problems"]}))


if __name__ == "__main__":
    main()
