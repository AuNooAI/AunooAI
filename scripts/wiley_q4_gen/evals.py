"""Evals that look at reasoning, which the code checks in chapter.py and steps.py cannot.

    evals.py reasoning --cases           the labelled cases in evals/pascal_cases.json (measures the eval itself)
    evals.py reasoning <n>               every scenario, recommendation and next step of topic n
    evals.py replay <n>                  a customer-style AI review of the rewritten topic n
    evals.py replay <n> --delivered      the same review of the topic as delivered to Wiley on 25 Nov (the baseline)
    add --dry-run to any of them to print the prompt size and worst-case cost without calling a model

House rule kept: a model never gives a verdict. In `reasoning` the model may only POINT: it names the phrase in the
item and the phrase in the evidence that do not connect, and picks a type from a fixed list. Code then decides. An
objection counts only if both phrases are really there, word for word, and the evidence it names is evidence the
item rests on. An item with a counted objection of a hard type is marked HOLD. `replay` gates nothing: it counts
what a reviewer like Wiley's raises, so two versions of a deck can be compared.

Paid calls go through steps.call, so both spend limits apply. Results: out/t<n>/reasoning.json, out/t<n>/replay.json
(or replay_delivered.json), evals/cases_result.json.
"""
import argparse, json, os, pickle, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import steps as S, chapter as C  # noqa: E402
sys.argv = _argv

# What the model may point at. HARD types hold an item back; SOFT types are recorded only.
TYPES = {
    "stronger_than_evidence": "the item states as established, general or exact what the evidence gives as a claim, an aim, one case or a range",
    "correlation_as_cause": "the item says one thing causes or explains another; the evidence only shows them together, or gives no reason",
    "single_case_generalised": "the item speaks of a sector, a field or 'publishers'; the evidence is one organisation, journal or study",
    "announcement_as_result": "the item treats a launch, plan, pilot or pledge as an outcome",
    "categories_merged": "the item puts under one label things the evidence keeps apart (for example legitimate AI-assisted work and fraud)",
    "relies_on_not_shown": "the item depends on something the evidence itself says is not established",
    "missing_step": "the conclusion needs a fact that is nowhere in the evidence",
    "action_does_not_follow": "the recommended action is not a response to anything the evidence shows",
}
HARD = {"stronger_than_evidence", "correlation_as_cause", "single_case_generalised", "announcement_as_result",
        "categories_merged", "relies_on_not_shown"}


def reasoning_prompt(items):
    kinds = "\n".join(f'- "{k}": {v}' for k, v in TYPES.items())
    return f"""You are checking the reasoning in a foresight report written for a scientific publisher. For each item below
you get the item and the evidence it rests on. The evidence is everything the writer had. Do not use outside knowledge.

Your job is to point at weak steps, not to give an opinion of the item. For each item, look for a place where the item
says more than its evidence supports. If you find one, return an objection that names:
- "item_phrase": the words in the item that go too far, copied exactly (3 to 25 words)
- "evidence_id": the id of the evidence it should rest on
- "evidence_phrase": the words in that evidence that show the limit, copied exactly (3 to 30 words). For "missing_step"
  and "action_does_not_follow" there may be no such words: then give "" and say in "needs" what fact is missing.
- "type": one of the types below
- "needs": one sentence: what the evidence would have to say for the item to stand

Types:
{kinds}

Rules:
- A program checks that both phrases are in the texts exactly as you copied them. An objection with a wrong phrase is
  thrown away, so copy, do not paraphrase.
- A forecast is allowed to go beyond the evidence when it is written as a forecast ("would", "could") or the item
  states its assumption. Do not object to a forecast for being one. Object when a present-tense fact, a cause, or the
  link from the evidence to the claim is unsupported.
- If an item follows from its evidence, return no objection for it. Most items of a careful report should have none.
- At most 2 objections per item: the weakest steps only.

Return ONE JSON object and nothing else:
{{"objections": [{{"item": "<item id>", "type": "...", "item_phrase": "...", "evidence_id": "...", "evidence_phrase": "...", "needs": "..."}}]}}

ITEMS
{json.dumps(items, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def decide(items, objections):
    """Code decides which objections count. Returns per-item rows."""
    by_id = {x["id"]: x for x in items}
    rows = {x["id"]: {"id": x["id"], "counted": [], "discarded": []} for x in items}
    for o in objections:
        if not isinstance(o, dict) or o.get("item") not in by_id:
            continue
        it = by_id[o["item"]]
        ev = {e["id"]: C.norm(e["text"]) for e in it["evidence"]}
        why = []
        if o.get("type") not in TYPES: why.append("unknown type")
        ip = C.norm(o.get("item_phrase"))
        if len(ip.split()) < 3 or ip not in C.norm(it["item"]): why.append("item phrase is not in the item")
        ep = C.norm(o.get("evidence_phrase"))
        if o.get("type") in HARD:
            if o.get("evidence_id") not in ev: why.append("names evidence the item does not rest on")
            elif len(ep.split()) < 3 or ep not in ev[o["evidence_id"]]: why.append("evidence phrase is not in that evidence")
        elif ep and (o.get("evidence_id") not in ev or ep not in ev[o["evidence_id"]]):
            why.append("evidence phrase is not in that evidence")
        if not str(o.get("needs") or "").strip(): why.append("does not say what is missing")
        (rows[o["item"]]["discarded"] if why else rows[o["item"]]["counted"]).append(dict(o, problems=why) if why else o)
    for r in rows.values():
        r["hold"] = any(o["type"] in HARD for o in r["counted"])
        r["note"] = bool(r["counted"]) and not r["hold"]
    return list(rows.values())


def chapter_items(n):
    out_dir = os.path.join(HERE, "out", f"t{n}")
    ch = json.load(open(os.path.join(out_dir, "chapter.json"), encoding="utf8"))
    dev = {d["id"]: d for d in ch["developments"]}
    ev = lambda ids: [{"id": i, "text": dev[i]["what"] + " Not established: " + dev[i]["not_shown"]} for i in ids if i in dev]
    items = []
    for i, s in enumerate(ch["scenarios"]):
        items.append({"id": f"scenario{i}", "kind": f"forecast scenario ({s.get('timeframe')})",
                      "item": f"{s['title']}. {s['description']} Assumption stated: {s.get('assumption') or ''}", "evidence": ev(s.get("rests_on") or [])})
    for i, r in enumerate(ch["strategic_recommendations"]):
        items.append({"id": f"recommendation{i}", "kind": "recommended action", "item": f"{r['headline']}. {r['rationale']}", "evidence": ev(r.get("rests_on") or [])})
    for i, r in enumerate(ch["next_steps"]):
        items.append({"id": f"next_step{i}", "kind": "next step", "item": r["action"], "evidence": ev(r.get("rests_on") or [])})
    return items


def topic_text(n, delivered):
    """One topic as plain text, the same sections in the same order for the delivered and the rewritten version."""
    if delivered:
        d = pickle.load(open(os.path.join(C.ROOT, "work/q4_report/pins", f"t{n}.pkl"), "rb"))
        a, r, _ = d["item"]
        ch = r["raw_output"] if isinstance(r["raw_output"], dict) else json.loads(r["raw_output"])
        cards, outl, look = a.get("_exec_summary_cards") or [], a.get("_eos_scenarios") or [], None
    else:
        o = os.path.join(HERE, "out", f"t{n}")
        load = lambda f, default: json.load(open(os.path.join(o, f), encoding="utf8")) if os.path.exists(os.path.join(o, f)) else default
        ch, cards, outl, look = load("chapter.json", {}), load("cards.json", []), load("outliers_render.json", []), load("lookback.json", None)
    b = ch.get("topic_briefing") or {}
    L = ["# BRIEFING", str(b.get("headline") or ""), str(b.get("lede") or ""), str(b.get("intelligence_view") or "")]
    L += [f"{t.get('name')}: {t.get('body')}" for t in b.get("tensions") or []]
    L.append("# SCENARIOS")
    for s in ch.get("scenarios") or []:
        L.append(f"[{s.get('type')}, {s.get('timeframe')}] {s.get('title')}. {s.get('description')}" + (f" (Assumes: {s['assumption']})" if s.get("assumption") else ""))
    L.append("# SUMMARY CARDS")
    for c in cards:
        fork, win = c.get("decision_fork") or {}, c.get("action_window") or {}
        L.append(f"{c.get('topic_title')}. {c.get('opening_statement')} Signal: {c.get('primary_signal')} "
                 + " ".join(f"{(fork.get(k) or {}).get('condition')} -> {(fork.get(k) or {}).get('outcome')}." for k in ("condition_a", "condition_b"))
                 + " " + " ".join(f"{(win.get(k) or {}).get('timeframe')}: {(win.get(k) or {}).get('action')}" for k in ("assessment", "positioning")))
    L.append("# RECOMMENDATIONS AND NEXT STEPS")
    L += [f"{r.get('headline')}. {r.get('rationale')}" for r in ch.get("strategic_recommendations") or []]
    L += [f"{r.get('category')}: {r.get('action')}" for r in ch.get("next_steps") or []]
    L += ["# KEY INSIGHTS"] + [str(k) for k in ch.get("key_insights") or []]
    L.append("# OUTLIER SCENARIOS" + ("" if delivered else " (labelled on the slide: speculative, not forecasts)"))
    L += [f"{s.get('title')}. " + re.sub(r"\*\*", "", str(s.get("description") or "")) for s in outl]
    if look:
        L.append("# SINCE THE LAST REPORT")
        L += [f"{r['title']} [{r['relation']}]. Expected: {r['expected']} Reported: {r['observed']} For the reader: {r['for_reader']}" for r in look["rows"]]
    return "\n".join(x for x in L if x.strip())


# The points Wiley's AI reviewer raised on 26 November 2026, as categories. `replay` counts findings per category.
REVIEW = {
    "correlation_as_cause": "a cause or explanation is asserted where only an association or a sequence is given",
    "merges_ai_use_and_fraud": "legitimate AI-assisted work and fraud or misconduct are treated as one thing",
    "overstated_claim": "a claim is stated as established or general that is contested, early, from one case or only an aim (for example 'AI halves drug discovery')",
    "relies_on_ai_detection": "recommends or assumes AI-detection tools work reliably",
    "arbitrary_number_or_deadline": "a count of journals or titles, a date or a deadline in an action with no stated basis",
    "forecast_as_fact": "a forecast, scenario or speculation is presented as fact or is not marked as what it is",
    "implausible_scenario": "a scenario with no visible path from present evidence (for example 'quantum internet enables real-time peer review')",
    "action_not_grounded": "a recommendation that does not follow from anything reported, or is generic advice",
    "self_grading": "the report judges its own earlier forecasts as right",
    "alarmist_wording": "crisis language or severity words beyond what is reported",
}


def replay_prompt(topic, text):
    cats = "\n".join(f'- "{k}": {v}' for k, v in REVIEW.items())
    return f"""You are an AI reviewer working for the Director of AI Strategy at a scientific publisher. A supplier has sent
one chapter of a quarterly foresight report on "{topic}". Review it critically, as you would before your director
relies on it. Judge the text as given; citations like [12] point to a source list you cannot see.

Report every place where the chapter has one of these weaknesses:
{cats}

For each, return the category, the words in the chapter that show it, copied exactly (5 to 40 words), and one sentence
saying why. A program checks that the words are in the chapter as copied. Do not report a weakness you cannot quote.
Do not pad: if a category has no instance, report none for it.

Return ONE JSON object and nothing else:
{{"findings": [{{"category": "...", "quote": "...", "why": "..."}}], "missing_topics": ["<a subject the chapter should cover and does not>"]}}

CHAPTER
{text}

Return ONLY the JSON object."""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["reasoning", "replay"])
    ap.add_argument("n", nargs="?", type=int)
    ap.add_argument("--cases", action="store_true")
    ap.add_argument("--delivered", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--recheck", action="store_true", help="decide again from the saved reply, no model call")
    ap.add_argument("--model", default="claude-opus-5-5")
    a = ap.parse_args()
    out_dir = os.path.join(HERE, "evals") if a.cases else os.path.join(HERE, "out", f"t{a.n}")
    n = 0 if a.cases else a.n

    if a.what == "reasoning":
        if a.cases:
            cases = json.load(open(os.path.join(HERE, "evals/pascal_cases.json"), encoding="utf8"))
            items = [{"id": c["id"], "kind": "report item", "item": c["item"], "evidence": c["evidence"]} for c in cases]
        else:
            items = chapter_items(a.n)
        prompt, name, max_out = reasoning_prompt(items), ("cases" if a.cases else "reasoning"), 16000
    else:
        text = topic_text(a.n, a.delivered)
        prompt, name, max_out = replay_prompt(C.topic_name(a.n), text), ("replay_delivered" if a.delivered else "replay"), 12000
    saved = os.path.join(out_dir, name + "_reply.txt")
    if a.dry_run:
        print(json.dumps({"eval": name, "prompt_chars": len(prompt), "worst_case_usd": round(S.worst_case(prompt, a.model, max_out), 2)})); return
    if a.recheck:
        reply = open(saved, encoding="utf8").read()
    else:
        reply, row = S.call(prompt, model=a.model, step="eval " + name, n=n, max_output=max_out)
        open(saved, "w", encoding="utf8").write(reply)
        if row["finish_reason"] != "stop":
            raise SystemExit("the reply was cut off (" + row["finish_reason"] + "); nothing was scored")

    if a.what == "reasoning":
        rows = decide(items, S.salvage_list(reply, "objections"))
        res = {"items": len(rows), "hold": sum(r["hold"] for r in rows), "note_only": sum(r["note"] for r in rows),
               "objections_counted": sum(len(r["counted"]) for r in rows), "objections_discarded": sum(len(r["discarded"]) for r in rows)}
        if a.cases:
            label = {c["id"]: c["label"] for c in cases}
            pos = [r for r in rows if label[r["id"]] == "positive"]; con = [r for r in rows if label[r["id"]] == "control"]
            res.update({"criticised_lines": len(pos), "criticised_lines_held": sum(r["hold"] for r in pos),
                        "criticised_lines_noted_only": sum(r["note"] for r in pos),
                        "controls": len(con), "controls_wrongly_held": sum(r["hold"] for r in con)})
        json.dump({"summary": res, "rows": rows}, open(os.path.join(out_dir, "cases_result.json" if a.cases else "reasoning.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
        print(json.dumps(res))
        for r in rows:
            for o in r["counted"]:
                print(("HOLD " if o["type"] in HARD else "note "), r["id"], "|", o["type"], "|", o["item_phrase"][:70], "<>", str(o.get("evidence_phrase"))[:70])
            if not r["counted"] and a.cases and label[r["id"]] == "positive":
                print("MISSED", r["id"], "| discarded:", [o["problems"] for o in r["discarded"]])
    else:
        body = C.norm(text)
        found = [f for f in S.salvage_list(reply, "findings") if isinstance(f, dict)]
        kept = [f for f in found if f.get("category") in REVIEW and len(C.norm(f.get("quote")).split()) >= 5 and C.norm(f.get("quote")) in body]
        m = re.search(r'"missing_topics"\s*:\s*(\[.*?\])', reply, re.S)
        try:
            missing = json.loads(m.group(1)) if m else []
        except ValueError:
            missing = []
        res = {"version": "delivered 25 Nov" if a.delivered else "rewritten", "words": len(text.split()), "findings_returned": len(found),
               "findings_with_a_real_quote": len(kept), "per_1000_words": round(1000 * len(kept) / max(len(text.split()), 1), 1),
               "by_category": {k: sum(1 for f in kept if f["category"] == k) for k in REVIEW}, "missing_topics": missing}
        json.dump({"summary": res, "findings": kept, "discarded": [f for f in found if f not in kept]}, open(os.path.join(out_dir, name + ".json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
        print(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
