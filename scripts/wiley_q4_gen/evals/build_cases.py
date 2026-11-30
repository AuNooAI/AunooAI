"""Build the labelled cases for the evals from the Q4 deck that went to Wiley (frozen pins of 23 November). Free.

    .venv/bin/python work/q4_gen/evals/build_cases.py

Writes two files next to this one:
  pascal_cases.json      reasoning cases. "positive" = a line Wiley's reviewer criticised on 26 Nov, with the article
                         titles and summaries it cited (what its writer saw). "control" = a plain restatement of one
                         verified development from the rewritten topic 5, which has no reasoning step to object to.
  delivered_actions.json every recommendation and next step of the delivered deck, with the topic's article titles and
                         summaries, marked where it names a count of journals or a deadline (test_checks.py uses it).
"""
import json, os, pickle, re

ROOT = "/home/orochford/tenants/wileytest.aunoo.ai"
HERE = os.path.dirname(os.path.abspath(__file__))
CITE = re.compile(r"\[(\d{1,3})\]")


def pin(n):
    d = pickle.load(open(f"{ROOT}/work/q4_report/pins/t{n}.pkl", "rb"))
    a, r, _ = d["item"]
    raw = r["raw_output"] if isinstance(r["raw_output"], dict) else json.loads(r["raw_output"])
    arts = {int(x.get("number") or i): x for i, x in enumerate(a["_articles_corpus"], 1)}
    return a, raw, arts


def evidence(arts, text, limit=6):
    out = []
    for n in sorted({int(x) for x in CITE.findall(text)})[:limit]:
        if n in arts:
            out.append({"id": f"a{n}", "text": f"{arts[n].get('title') or ''}. {arts[n].get('summary') or ''}".strip()})
    return out


def find(rows, pattern, fields):
    for i, x in enumerate(rows or []):
        text = " ".join(str(x.get(f) or "") for f in fields) if isinstance(x, dict) else str(x)
        if re.search(pattern, text):
            return i, text
    raise SystemExit("case not found: " + pattern)


cases = []
def add(cid, criticism, n, where, text, ev):
    cases.append({"id": cid, "label": "positive", "criticism": criticism, "topic": n, "where": where, "item": text, "evidence": ev})

a, raw, arts = pin(3)
i, t = find(raw["scenarios"], r"(?i)halves drug discovery", ("title", "description"))
add("halves_scenario", "AI halves drug discovery: stated as established", 3, f"scenarios[{i}]", t, evidence(arts, t))
i, t = find(raw["key_insights"], r"(?i)halves drug discovery", ())
add("halves_insight", "AI halves drug discovery: stated as established", 3, f"key_insights[{i}]", t, evidence(arts, t))
i, t = find(raw["strategic_recommendations"], r"(?i)halve drug discovery", ("headline", "rationale"))
add("halves_recommendation", "AI halves drug discovery: stated as established", 3, f"strategic_recommendations[{i}]", t, evidence(arts, t))

a, raw, arts = pin(1)
b = raw["topic_briefing"]
add("ai_and_fraud_lede", "AI-assisted work not separated from fraud", 1, "topic_briefing.lede", b["lede"], evidence(arts, b["lede"]))
for label, rows, fields in (("scenarios", raw["scenarios"], ("title", "description")), ("strategic_recommendations", raw["strategic_recommendations"], ("headline", "rationale")),
                            ("next_steps", raw["next_steps"], ("category", "action")), ("key_insights", raw["key_insights"], ())):
    try:
        i, t = find(rows, r"(?i)preempt\w* indexing|indexing suspension", fields)
        add("scientific_reports_" + label, "Scientific Reports indexing pause tied to integrity problems with no stated reason", 1, f"{label}[{i}]", t, evidence(arts, t))
    except SystemExit:
        pass

a, raw, arts = pin(5)
c = a["_exec_summary_cards"]
i, _ = find(c, r"TIERED PUBLISHING", ("topic_title",))
card = c[i]
t = " ".join([card["topic_title"] + ".", card["opening_statement"], card["primary_signal"],
              (card.get("action_window") or {}).get("positioning", {}).get("action", "")])
ev = [{"id": f"s{k}", "text": s["title"] + ". " + s["description"]} for k, s in enumerate(raw["scenarios"])
      if s["title"] in {x.get("title") for x in card.get("source_scenarios") or []}]
add("two_tier_card", "Two-tier publishing forecast and 'launch tiered brands' action", 5, f"cards[{i}]", t, ev)
i, t = find(raw["scenarios"], r"(?i)co-authors on discovery", ("title", "description"))
add("ai_coauthor_scenario", "AI agents as co-authors", 5, f"scenarios[{i}]", t, evidence(arts, t))
for label, rows, fields in (("strategic_recommendations", raw["strategic_recommendations"], ("headline", "rationale")), ("next_steps", raw["next_steps"], ("category", "action"))):
    try:
        i, t = find(rows, r"(?i)detection tools?|AI[- ]detection", fields)
        add("ai_detection_" + label, "Reliance on AI detection tools", 5, f"{label}[{i}]", t, evidence(arts, t))
    except SystemExit:
        pass

a, raw, arts = pin(4)
try:
    i, t = find(a["_eos_scenarios"], r"(?i)peer review", ("title", "description"))
    add("quantum_peer_review", "Quantum internet enables real-time peer review", 4, f"outliers[{i}]", re.sub(r"\*\*", "", t)[:900], [])
except SystemExit:
    pass

t5 = f"{ROOT}/work/q4_gen/out/t5/developments.json"
for d in json.load(open(t5, encoding="utf8"))[:8]:
    cases.append({"id": "control_" + d["id"], "label": "control", "criticism": "", "topic": 5, "where": d["id"], "item": d["what"],
                  "evidence": [{"id": d["id"], "text": d["what"] + " Not established: " + d["not_shown"]}]})
json.dump(cases, open(os.path.join(HERE, "pascal_cases.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
print("reasoning cases:", sum(1 for c in cases if c["label"] == "positive"), "positive,", sum(1 for c in cases if c["label"] == "control"), "control")
for c in cases:
    if c["label"] == "positive": print(" ", c["id"], "| evidence", len(c["evidence"]), "|", c["item"][:110])

ADDED = re.compile(r"(?i)\b(?:\d+|five|ten|twenty)\s+(?:\w+\s+){0,2}(?:journals|titles)\b|\bby\s+(?:Q[1-4]|January|February|March|April|May|June|July|August|"
                   r"September|October|November|December)\s+20\d\d|\bwithin\s+\w+\s+months\b")
actions = []
for n in range(1, 7):
    a, raw, arts = pin(n)
    src = " ".join(f"{x.get('title') or ''}. {x.get('summary') or ''}" for x in arts.values())
    for label, rows, fields in (("strategic_recommendations", raw["strategic_recommendations"], ("headline", "rationale")), ("next_steps", raw["next_steps"], ("action",))):
        for i, x in enumerate(rows):
            t = " ".join(str(x.get(f) or "") for f in fields)
            actions.append({"topic": n, "where": f"{label}[{i}]", "text": t, "names_count_or_deadline": bool(ADDED.search(t)), "source": src})
json.dump(actions, open(os.path.join(HERE, "delivered_actions.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
print("delivered actions:", len(actions), "| naming a count of journals or a deadline:", sum(1 for x in actions if x["names_count_or_deadline"]))
