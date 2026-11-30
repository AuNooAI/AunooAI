"""The reasoning check as the gate: every model-written sentence of a chapter, its cards, or the brief.

    gate.py items <n>                 free: list what would be checked for topic n (counts, items with no evidence)
    gate.py run <n> --pass 1|2        paid: one full pass over topic n; writes out/t<n>/gate_pass<k>.json
    gate.py run <n> --confirm         paid: one pass over the items prune.py changed; writes gate_confirm.json
    gate.py run brief --pass 1|2      the same for out/brief/brief.json
    gate.py build-cases               free: writes evals/gate_cases.json (labelled lines and controls)
    gate.py cases --pass 1|2          paid: the labelled set; `gate.py cases --score` prints the result against the bar
    add --dry-run to a paid command to print the calls and their worst-case cost without sending anything

House rule kept: the model only POINTS. For a sentence that says more than its evidence it names the words in the
sentence, the words in the evidence that show the limit, and a type from a fixed list. Code checks both are there
word for word and that the evidence belongs to the item, then decides. A sentence with a counted objection of a hard
type is HELD. What happens to a held sentence is decided in prune.py: it is deleted, never rewritten.

What changed from evals.py reasoning (26 Nov): no limit of two objections per item; sentences are numbered by code
and every objection names its sentence; every model-written field is covered (briefing, tensions, scenarios,
recommendations, next steps, key insights, principles, cards), not three of them; calls are made in groups of items
so no reply runs out of room, and a finished group is never paid for twice.
"""
import argparse, hashlib, json, os, re, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
_argv, sys.argv = sys.argv, [sys.argv[0]]
import steps as S, chapter as C, evals as E  # noqa: E402
sys.argv = _argv
from textutil import sentences  # noqa: E402

GROUP = 10            # items per call
MAX_OUTPUT = 20000    # thinking is billed as output
WHOLE = {"title", "headline", "topic_title", "condition_a", "condition_b"}     # fields never split into sentences
# The proof bar (spec 6.4): share of known overstatements that must be held, and sound lines that may be held.
BAR_POSITIVES, BAR_CONTROLS = 0.70, 1


def dev_text(d):
    quotes = " | ".join(str(e.get("quote") or "") for e in d.get("evidence") or [])
    return f"{d.get('what') or ''} Quoted passages: {quotes} Not established: {d.get('not_shown') or ''}"


def sha(sents):
    return hashlib.sha256(json.dumps([s["text"] for s in sents], ensure_ascii=False).encode("utf8")).hexdigest()[:16]


def make_item(ident, kind, fields, evidence):
    sents = []
    for field, text in fields:
        parts = [str(text or "").strip()] if field in WHOLE else sentences(str(text or ""))
        for p in parts:
            if p:
                sents.append({"s": len(sents) + 1, "field": field, "text": p})
    seen, ev = set(), []
    for i in evidence:
        if i not in seen:
            seen.add(i); ev.append(i)
    return {"id": ident, "kind": kind, "sentences": sents, "evidence": ev, "sha": sha(sents)}


def card_fields(c):
    fork, win = c.get("decision_fork") or {}, c.get("action_window") or {}
    return [("topic_title", c.get("topic_title")), ("opening_statement", c.get("opening_statement")),
            ("minority_view", (c.get("minority_view") or {}).get("statement")), ("primary_signal", c.get("primary_signal")),
            ("condition_a", (fork.get("condition_a") or {}).get("condition")), ("outcome_a", (fork.get("condition_a") or {}).get("outcome")),
            ("condition_b", (fork.get("condition_b") or {}).get("condition")), ("outcome_b", (fork.get("condition_b") or {}).get("outcome")),
            ("action_first", (win.get("assessment") or {}).get("action")), ("action_then", (win.get("positioning") or {}).get("action"))]


def chapter_items(n, chapter=None, cards=None):
    """Every model-written item of topic n's chapter and cards, with numbered sentences and the developments it may
    be judged against. Returns (items, {development id: text})."""
    out_dir = os.path.join(HERE, "out", f"t{n}")
    if chapter is None:
        chapter = json.load(open(os.path.join(out_dir, "chapter.json"), encoding="utf8"))
    if cards is None:
        p = os.path.join(out_dir, "cards.json")
        cards = json.load(open(p, encoding="utf8")) if os.path.exists(p) else []
    dev = {d["id"]: d for d in chapter["developments"]}
    by_article = {}
    for d in chapter["developments"]:
        for a in C.evidence_ns(d):
            by_article.setdefault(a, []).append(d["id"])
    cited = lambda text: [i for c in C.CITE.findall(str(text or "")) for i in by_article.get(int(c), [])]
    b = chapter.get("topic_briefing") or {}
    brief_ev = cited(" ".join([str(b.get("lede") or ""), str(b.get("intelligence_view") or "")] + [str(t.get("body") or "") for t in b.get("tensions") or []]))
    items = [make_item("briefing", "chapter briefing", [("headline", b.get("headline")), ("lede", b.get("lede")),
                                                         ("intelligence_view", b.get("intelligence_view"))], brief_ev)]
    for i, t in enumerate(b.get("tensions") or []):
        items.append(make_item(f"tension{i}", "tension", [("body", t.get("body"))], cited(t.get("body")) or brief_ev))
    for i, s in enumerate(chapter.get("scenarios") or []):
        items.append(make_item(f"scenario{i}", f"forecast scenario ({s.get('timeframe')})",
                               [("title", s.get("title")), ("description", s.get("description")), ("assumption", s.get("assumption"))], s.get("rests_on") or []))
    recs = chapter.get("strategic_recommendations") or []
    for i, r in enumerate(recs):
        items.append(make_item(f"recommendation{i}", "recommended action", [("headline", r.get("headline")), ("rationale", r.get("rationale"))], r.get("rests_on") or []))
    for i, r in enumerate(chapter.get("next_steps") or []):
        items.append(make_item(f"next_step{i}", "next step (an instruction)", [("action", r.get("action"))], r.get("rests_on") or []))
    for i, k in enumerate(chapter.get("key_insights") or []):
        items.append(make_item(f"insight{i}", "key insight", [("text", k)], cited(k)))
    rec_ev = [d for r in recs for d in r.get("rests_on") or []]
    for i, p in enumerate((chapter.get("executive_decision_framework") or {}).get("principles") or []):
        items.append(make_item(f"principle{i}", "principle for leaders (advice)", [("headline", p.get("headline")), ("body", p.get("body"))], rec_ev))
    by_title = {s.get("title"): s for s in chapter.get("scenarios") or []}
    for i, c in enumerate(cards):
        ev = [d for x in c.get("source_scenarios") or [] for d in (by_title.get(x.get("title")) or {}).get("rests_on") or []]
        items.append(make_item(f"card{i}", "summary card", card_fields(c), ev))
    for it in items:
        it["evidence"] = [i for i in it["evidence"] if i in dev]
    return items, {k: dev_text(v) for k, v in dev.items()}


BRIEF_OUT = os.environ.get("Q4GEN_BRIEF_OUT") or os.path.join(HERE, "out", "brief")
# One more objection type, for the brief only (the chapters' prompts stay as they were, so their saved replies still match).
BRIEF_TYPES = {"already_happened": "the item presents as still to come an event that the evidence reports has already happened"}


def brief_items():
    """The model-written parts of the brief (brief.py build writes brief.json). Each item carries `sha`, a fingerprint
    of its sentences, and `ev`, a fingerprint of the evidence texts it rests on: a check result counts only for an
    item whose text AND evidence are exactly what was checked."""
    b = json.load(open(os.path.join(BRIEF_OUT, "brief.json"), encoding="utf8"))
    texts, items = dict(b["developments"]), []
    p = b.get("page_one")
    if p:
        items.append(make_item("page1.answer", "the brief's one answer to its central question, drawn from several developments together", [("answer", p["answer"])], p["developments"]))
        for k, pt in enumerate(p["points"], 1):
            items.append(make_item(f"page1.point{k}", "a point the first page's answer rests on", [("point", pt["text"])], pt["developments"]))
        items.append(make_item("page1.wiley", "the first page's line on where the reader's own organisation stands", [("wiley", p["wiley"]["text"])], p["wiley"]["developments"]))
        items.append(make_item("page1.decision", "the decision and first step the first page puts to the reader, to be judged against all the first page's evidence",
                               [("decision", p["decision"]["text"]), ("first_step", p["decision"]["first_step"])], p["developments"]))
    for s in b["stories"]:
        items.append(make_item(s["id"], "one development in an executive brief: a title, our reading, a forecast, one dated event to check, the reason for its stated likelihood, its impact, a decision",
                               [("title", s.get("title")), ("reading", s.get("reading")), ("forecast", s.get("forecast")), ("event", s.get("event")),
                                ("why", s.get("why")), ("impact", s.get("impact")), ("action", s.get("action"))], s["developments"] + (s.get("related") or [])))
        # The headline and the dated event get a second, narrower look: on the first clean run the full-page check passed a
        # headline that said "after" where the reports only gave the same day, and an event that background shows had a precedent.
        items.append(make_item(s["id"] + ".headline", "a page headline and the one dated event the page forecasts. Check the headline for a cause, a sequence "
                               "('after', 'following', 'because') or a scale the evidence does not state. Check the event against ALL the evidence, including any "
                               "dated background: if it, or the same thing in substance, has already happened, that is 'already_happened'",
                               [("title", s.get("title")), ("event", s.get("event"))], s["developments"] + (s.get("related") or [])))
    for x in b.get("reused") or []:      # speculative scenarios printed in the brief
        items.append(make_item(x["id"], x["kind"], [(f, t) for f, t in x["fields"]], x["developments"]))
    for it in items:
        it["evidence"] = [i for i in it["evidence"] if i in texts]
        it["ev"] = hashlib.sha256(json.dumps([texts[i] for i in it["evidence"]], ensure_ascii=False).encode("utf8")).hexdigest()[:16]
    return items, texts


def prompt_for(items, texts, extra=None):
    kinds = "\n".join(f'- "{k}": {v}' for k, v in {**E.TYPES, **(extra or {})}.items())
    need = sorted({i for it in items for i in it["evidence"]}, key=lambda x: (len(x), x))
    shown = [{"id": it["id"], "kind": it["kind"], "evidence": it["evidence"],
              "sentences": [{"s": s["s"], "field": s["field"], "text": s["text"]} for s in it["sentences"]]} for it in items]
    return f"""You are checking the reasoning in a foresight report written for a scientific publisher. Each item below is
split into numbered sentences. Each item lists the ids of the evidence it rests on; the evidence texts follow. The
evidence is everything the writer had. Do not use outside knowledge.

Your job is to point at weak steps, not to give an opinion. Go through EVERY sentence of every item. Where a sentence
says more than the item's evidence supports, return an objection that names:
- "item": the item id, and "s": the number of the sentence
- "item_phrase": the words in that sentence that go too far, copied exactly (3 to 25 words)
- "evidence_id": the id of the evidence it should rest on (one of the item's evidence ids)
- "evidence_phrase": the words in that evidence that show the limit, copied exactly (3 to 30 words). For "missing_step"
  and "action_does_not_follow" there may be no such words: then give "" and say in "needs" what fact is missing.
- "type": one of the types below
- "needs": one sentence: what the evidence would have to say for the sentence to stand

Types:
{kinds}

Rules:
- A program checks that both phrases are in the texts exactly as you copied them. An objection with a wrong phrase is
  thrown away, so copy, do not paraphrase.
- A forecast is allowed to go beyond the evidence when it is written as a forecast ("would", "could") or the item
  states its assumption. Do not object to a forecast for being one. Object when a present-tense fact, a cause, or the
  link from the evidence to the claim is unsupported, or when a qualifier in the evidence ("said", "proposed",
  "estimated", "alleged", "one study") is missing from the sentence.
- A sentence that restates its evidence at the same strength gets no objection. Most sentences of a careful report
  have none.
- There is no limit on the number of objections. Return every one you can support with both phrases, and none that
  you cannot.

Return ONE JSON object and nothing else:
{{"objections": [{{"item": "<item id>", "s": <sentence number>, "type": "...", "item_phrase": "...", "evidence_id": "...", "evidence_phrase": "...", "needs": "..."}}]}}

ITEMS
{json.dumps(shown, indent=1, ensure_ascii=False)}

EVIDENCE
{json.dumps({i: texts[i] for i in need}, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def decide(items, texts, objections, extra=None):
    """Code decides which objections count. Adds counted, discarded and held (sentence numbers) to each item."""
    by_id = {it["id"]: it for it in items}
    types, hard = {**E.TYPES, **(extra or {})}, set(E.HARD) | set(extra or {})
    for it in items:
        it["counted"], it["discarded"] = [], []
    for o in objections:
        if not isinstance(o, dict) or o.get("item") not in by_id:
            continue
        it, why = by_id[o["item"]], []
        try:
            sent = next(s for s in it["sentences"] if s["s"] == int(o.get("s")))
        except (StopIteration, TypeError, ValueError):
            sent, why = None, ["no such sentence"]
        if o.get("type") not in types:
            why.append("unknown type")
        ip = C.norm(o.get("item_phrase"))
        if sent is not None and (len(ip.split()) < 3 or ip not in C.norm(sent["text"])):
            why.append("item phrase is not in that sentence")
        ep = C.norm(o.get("evidence_phrase"))
        ev_ok = o.get("evidence_id") in it["evidence"]
        if o.get("type") in hard:
            if not ev_ok:
                why.append("names evidence the item does not rest on")
            elif len(ep.split()) < 3 or ep not in C.norm(texts[o["evidence_id"]]):
                why.append("evidence phrase is not in that evidence")
        elif ep and (not ev_ok or ep not in C.norm(texts[o["evidence_id"]])):
            why.append("evidence phrase is not in that evidence")
        if not str(o.get("needs") or "").strip():
            why.append("does not say what is missing")
        (it["discarded"] if why else it["counted"]).append(dict(o, problems=why) if why else o)
    for it in items:
        it["held"] = sorted({int(o["s"]) for o in it["counted"] if o["type"] in hard})
    return items


def run_pass(items, texts, out_dir, name, n, model, dry_run, extra=None):
    """Call the model group by group. A group whose complete reply is on disk is not called again."""
    os.makedirs(out_dir, exist_ok=True)
    todo = [it for it in items if it["sentences"]]
    groups = [todo[i:i + GROUP] for i in range(0, len(todo), GROUP)]
    objections, worst = [], 0.0
    for g, group in enumerate(groups, 1):
        prompt = prompt_for(group, texts, extra)
        key = hashlib.sha256(prompt.encode("utf8")).hexdigest()[:12]
        saved = os.path.join(out_dir, f"{name}_group{g}_{key}.txt")
        if dry_run:
            w = S.worst_case(prompt, model, MAX_OUTPUT); worst += w
            print(json.dumps({"group": g, "items": len(group), "prompt_chars": len(prompt), "worst_case_usd": round(w, 2), "on_disk": os.path.exists(saved)}))
            continue
        if os.path.exists(saved):
            reply = open(saved, encoding="utf8").read()
        else:
            reply, row = S.call(prompt, model=model, step=f"gate {name} {g}", n=n, max_output=MAX_OUTPUT)
            if row["finish_reason"] != "stop":
                open(saved + ".cut", "w", encoding="utf8").write(reply)
                raise SystemExit(f"group {g}: the reply ended with '{row['finish_reason']}'; nothing was scored. Lower GROUP and run again.")
            open(saved, "w", encoding="utf8").write(reply)
        objections += S.salvage_list(reply, "objections")
    if dry_run:
        print(json.dumps({"calls": len(groups), "worst_case_total_usd": round(worst, 2)})); return None
    decide(items, texts, objections, extra)
    res = {"items": len(items), "sentences": sum(len(it["sentences"]) for it in items),
           "sentences_held": sum(len(it["held"]) for it in items), "items_with_a_hold": sum(1 for it in items if it["held"]),
           "objections_counted": sum(len(it["counted"]) for it in items), "objections_discarded": sum(len(it["discarded"]) for it in items),
           "items_with_no_evidence": [it["id"] for it in items if not it["evidence"]]}
    json.dump({"summary": res, "items": items}, open(os.path.join(out_dir, name + ".json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    print(json.dumps(res))
    for it in items:
        for o in it["counted"]:
            print("FLAG" if o["type"] in set(E.HARD) | set(extra or {}) else "note", it["id"], f"s{o['s']}", "|", o["type"], "|", str(o["item_phrase"])[:70], "<>", str(o.get("evidence_phrase"))[:70])
    return res


# ------------------------------------------------------------------ the labelled set

def build_cases():
    """evals/gate_cases.json. Positives: the 9 lines Wiley's reviewer criticised, and the reviewer-replay findings on
    topic 5 that sit in a chapter item with evidence. Controls: the 8 sound lines of pascal_cases.json, and 20 sentences
    copied word for word from developments of topics 1, 2, 3 and 6 (a check that holds a copy of its evidence is wrong)."""
    cases = []
    for c in json.load(open(os.path.join(HERE, "evals", "pascal_cases.json"), encoding="utf8")):
        cases.append({"id": c["id"], "label": c["label"], "source": "wiley review" if c["label"] == "positive" else "sound line",
                      "text": c["item"], "evidence": c["evidence"]})
    rp = os.path.join(HERE, "out", "t5", "replay.json")
    if os.path.exists(rp):
        items, texts = chapter_items(5)
        skip = {"forecast_as_fact", "self_grading", "arbitrary_number_or_deadline"}      # format points, not reasoning
        for k, f in enumerate(json.load(open(rp, encoding="utf8"))["findings"]):
            if f.get("category") in skip:
                continue
            q = C.norm(f.get("quote"))
            hit = next((it for it in items if it["evidence"] and q in C.norm(" ".join(s["text"] for s in it["sentences"]))), None)
            if hit:
                cases.append({"id": f"replay{k}", "label": "positive", "source": "replay finding, topic 5: " + str(f.get("category")),
                              "text": " ".join(s["text"] for s in hit["sentences"]), "criticism": f.get("why"),
                              "evidence": [{"id": i, "text": texts[i]} for i in hit["evidence"]]})
    for n in (1, 2, 3, 6):
        ch = json.load(open(os.path.join(HERE, "out", f"t{n}", "chapter.json"), encoding="utf8"))
        took = 0
        for d in ch["developments"]:
            ss = sentences(d["what"])
            if took < 5 and ss and 60 <= len(ss[0]) <= 320:
                cases.append({"id": f"copy_t{n}_{d['id']}", "label": "control", "source": "copied from its own evidence",
                              "text": ss[0], "evidence": [{"id": d["id"], "text": dev_text(d)}]})
                took += 1
    json.dump(cases, open(os.path.join(HERE, "evals", "gate_cases.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    print(json.dumps({"cases": len(cases), "positives": sum(c["label"] == "positive" for c in cases),
                      "controls": sum(c["label"] == "control" for c in cases),
                      "by_source": {s: sum(1 for c in cases if c["source"].split(":")[0] == s) for s in sorted({c["source"].split(":")[0] for c in cases})}}))


def case_items():
    cases = json.load(open(os.path.join(HERE, "evals", "gate_cases.json"), encoding="utf8"))
    items, texts = [], {}
    for k, c in enumerate(cases):
        ids = []
        for e in c["evidence"]:
            key = f"c{k}.{e['id']}"
            texts[key] = e["text"]; ids.append(key)
        items.append(make_item(c["id"], "report item", [("text", c["text"])], ids))
    return items, texts, {c["id"]: c for c in cases}


def score_cases():
    """Union of the passes on disk, against the bar."""
    cdir = os.path.join(HERE, "evals")
    passes = [json.load(open(os.path.join(cdir, f), encoding="utf8")) for f in sorted(os.listdir(cdir)) if re.fullmatch(r"gate_cases_pass\d\.json", f)]
    if not passes:
        raise SystemExit("no pass on disk; run `gate.py cases --pass 1` first")
    label = {c["id"]: c for c in json.load(open(os.path.join(cdir, "gate_cases.json"), encoding="utf8"))}
    held = {i for p in passes for it in p["items"] if it["held"] for i in [it["id"]]}
    noted = {it["id"] for p in passes for it in p["items"] if it["counted"]} - held
    pos = [i for i, c in label.items() if c["label"] == "positive"]; con = [i for i, c in label.items() if c["label"] == "control"]
    wiley = [i for i in pos if label[i]["source"] == "wiley review"]
    res = {"passes": len(passes), "positives": len(pos), "positives_held": sum(i in held for i in pos),
           "positives_noted_only": sum(i in noted for i in pos), "wiley_lines": len(wiley), "wiley_lines_held": sum(i in held for i in wiley),
           "controls": len(con), "controls_held": sum(i in held for i in con),
           "bar": f"at least {BAR_POSITIVES:.0%} of positives held and at most {BAR_CONTROLS} control held"}
    res["met"] = res["positives_held"] >= BAR_POSITIVES * len(pos) and res["controls_held"] <= BAR_CONTROLS
    json.dump({"summary": res, "held": sorted(held), "missed": [i for i in pos if i not in held], "controls_wrongly_held": [i for i in con if i in held]},
              open(os.path.join(cdir, "gate_cases_score.json"), "w", encoding="utf8"), indent=1)
    print(json.dumps(res, indent=1))
    print("MISSED:", [i for i in pos if i not in held]); print("CONTROLS HELD:", [i for i in con if i in held])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["items", "run", "build-cases", "cases"])
    ap.add_argument("target", nargs="?")
    ap.add_argument("--pass", dest="k", type=int, choices=[1, 2])
    ap.add_argument("--confirm", action="store_true")
    ap.add_argument("--score", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--model", default="claude-opus-5-5")
    a = ap.parse_args()
    if a.what == "build-cases":
        build_cases(); return
    if a.what == "cases":
        if a.score:
            score_cases(); return
        items, texts, _ = case_items()
        run_pass(items, texts, os.path.join(HERE, "evals"), f"gate_cases_pass{a.k or 1}", 0, a.model, a.dry_run); return
    brief = a.target == "brief"
    n = 0 if brief else int(a.target)
    out_dir = BRIEF_OUT if brief else os.path.join(HERE, "out", f"t{n}")
    items, texts = brief_items() if brief else chapter_items(n)
    if a.what == "items":
        print(json.dumps({"items": len(items), "sentences": sum(len(it["sentences"]) for it in items),
                          "by_kind": {k: sum(1 for it in items if it["id"].rstrip("0123456789") == k) for k in sorted({it["id"].rstrip("0123456789") for it in items})},
                          "items_with_no_evidence": [it["id"] for it in items if not it["evidence"]],
                          "evidence_per_item_max": max(len(it["evidence"]) for it in items)}))
        return
    if a.confirm and brief:
        raise SystemExit("the brief has no confirm pass: `brief.py recheck` checks items whose text or evidence changed")
    if a.confirm:      # only the items prune.py changed, judged as they now read
        final = json.load(open(os.path.join(out_dir, "gate_final.json"), encoding="utf8"))
        items = [it for it in items if it["id"] in set(final["changed"])]
        name = "gate_confirm"
    else:
        if not a.k:
            raise SystemExit("say --pass 1, --pass 2 or --confirm")
        name = f"gate_pass{a.k}"
    if not items:
        print("nothing to check"); return
    run_pass(items, texts, out_dir, name, n, a.model, a.dry_run, extra=BRIEF_TYPES if brief else None)


if __name__ == "__main__":
    main()
