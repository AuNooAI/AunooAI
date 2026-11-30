"""The chapter in two steps, so one refused or cut-off reply cannot lose the whole topic.

    steps.py <n> extract [--skip 36,39] [--only-unused]   developments with exact passages, from full article text
    steps.py <n> write                                    the chapter, written from the verified developments only
    steps.py <n> check                                    code checks on the assembled chapter (no model)

Why two steps: on 26 Nov the one-call version (chapter.py) was stopped by Bedrock's content filter after 13
developments, at a cost of $0.87, and nothing after that point was written. Here the expensive read of the articles
happens once, complete items from a cut-off reply are kept, and the chapter is written from the short verified list.

Files in out/t<n>/: developments.json (verified items only), chapter.json, checks.json. Spend in out/spend.jsonl.
Writes nothing to the database and changes no site code.
"""
import argparse, datetime, json, os, re, sys, time

import paths  # noqa: E402
HERE = paths.HERE
import chapter as C  # noqa: E402  (sets cwd, loads .env)

import topics as T  # noqa: E402

# Two limits, both checked before every call against the worst case for that call. Nothing is sent if either would
# be passed. TOTAL_CAP is the money approved so far for all topics together: raise it only when Oliver approves more
# (26 Nov: $5.37 spent on topic 5, then $0.50 more allowed for the look-back rerun Oliver asked for). TOPIC_CAP stops one topic running away.
# There is no default total: a paid call stops unless Q4GEN_TOTAL_CAP is set to the amount approved. The per-topic limit
# applies to every topic alike (topic 5 was exempt until 30 Nov 2026; it has spent more than $10, so a further call
# on it needs Q4GEN_TOPIC_CAP raised on purpose).
TOTAL_CAP = float(os.environ["Q4GEN_TOTAL_CAP"]) if os.environ.get("Q4GEN_TOTAL_CAP") else None
TOPIC_CAP = float(os.environ.get("Q4GEN_TOPIC_CAP", "10.00"))


def spent(n=None):
    p = os.path.join(paths.DATA, "spend.jsonl")
    if not os.path.exists(p):
        return 0.0
    rows = [json.loads(l) for l in open(p) if l.strip()]
    return sum(r["cost_usd"] for r in rows if n is None or r.get("topic") == n)


def worst_case(prompt, model, max_output):
    p_in, p_out = C.PRICE[model]
    return max(int(len(prompt) / 2.8), 1) * p_in / 1e6 + max_output * p_out / 1e6   # 2.83 characters per token measured on topic 5


def _ledger(row):
    open(os.path.join(paths.DATA, "spend.jsonl"), "a").write(json.dumps(row) + "\n")


def limit_problem(n, worst):
    """Why a call with this worst-case cost may not be sent, or None. The same two limits for every topic."""
    if TOTAL_CAP is None:
        return (f"Q4GEN_TOTAL_CAP is not set, so nothing was sent. Set it to the total approved for all topics together; "
                f"${spent():.2f} is spent so far and this call could add ${worst:.2f}.")
    if spent() + worst > TOTAL_CAP:
        return f"this call could take the total to ${spent() + worst:.2f}, over the approved ${TOTAL_CAP:.2f}; nothing was sent"
    if spent(n) + worst > TOPIC_CAP:
        return f"this call could take topic {n} to ${spent(n) + worst:.2f}, over the per-topic ${TOPIC_CAP:.2f}; nothing was sent"
    return None


def call(prompt, *, model, step, n, max_output):
    """One model call under the two spend limits. The worst case is written to the ledger BEFORE the call and
    replaced by the real cost after it, so a call that crashes or times out still counts, and two runs at once
    cannot both pass the limit (the check and the reservation happen under a file lock)."""
    if TOTAL_CAP is None:          # before anything is loaded or reserved
        raise SystemExit(limit_problem(n, worst_case(prompt, model, max_output)))
    import fcntl, litellm
    from app.ai_models import resolve_litellm_call_params
    params = resolve_litellm_call_params(model)
    if model.replace("claude-", "") not in str(params.get("model")):
        raise SystemExit(f"'{model}' resolves to '{params.get('model')}' on this site; nothing was sent")
    p_in, p_out = C.PRICE[model]
    worst = worst_case(prompt, model, max_output)
    os.makedirs(paths.DATA, exist_ok=True)
    with open(os.path.join(paths.DATA, "spend.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        print(json.dumps({"step": step, "prompt_chars": len(prompt), "worst_case_usd": round(worst, 2),
                          "spent_all_topics": round(spent(), 2), "total_cap": TOTAL_CAP,
                          "spent_this_topic": round(spent(n), 2), "topic_cap": TOPIC_CAP}))
        stop = limit_problem(n, worst)
        if stop:
            raise SystemExit(stop)
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        _ledger({"at": stamp, "topic": n, "step": step, "reserved": True, "cost_usd": round(worst, 4)})
    t0 = time.time()
    resp = litellm.completion(messages=[{"role": "user", "content": prompt}], max_tokens=max_output, timeout=1500, **params)
    reply = str(resp.choices[0].message.content or "")
    u = resp.usage
    try:
        cost = float(litellm.completion_cost(completion_response=resp) or 0)
    except Exception:
        cost = 0.0
    cost = cost or (u.prompt_tokens * p_in + u.completion_tokens * p_out) / 1e6
    row = {"at": datetime.datetime.now().isoformat(timespec="seconds"), "topic": n, "step": step, "model": params.get("model"),
           "answered": getattr(resp, "model", None), "in": u.prompt_tokens, "out": u.completion_tokens,
           "cost_usd": round(cost, 4), "seconds": round(time.time() - t0, 1), "finish_reason": resp.choices[0].finish_reason}
    _ledger(row)
    _ledger({"at": row["at"], "topic": n, "step": step, "released": stamp, "cost_usd": -round(worst, 4)})
    print(json.dumps(row))
    return reply, row


def salvage_list(reply, key):
    """Every complete object of the list under `key`, even when the reply was cut off mid-list."""
    i = reply.find('"' + key + '"')
    if i < 0:
        return []
    i = reply.find("[", i)
    dec, out, i = json.JSONDecoder(), [], i + 1
    while i < len(reply):
        while i < len(reply) and reply[i] in " \n\r\t,":
            i += 1
        if i >= len(reply) or reply[i] != "{":
            break
        try:
            obj, j = dec.raw_decode(reply[i:])
        except ValueError:
            break
        out.append(obj); i += j
    return out


EVIDENCE_RULES = """Rules:
- Copy each passage word for word from the TEXT of the article that reports it (not its title), between 8 and 40
  words. A program checks that each passage is in that article exactly as copied, and that every figure you state
  is in that article.
- Cite with [1], [2] and so on, one bracket per article: "[4][9]", never "[4, 9]".
- Only state a figure that appears in an article, with its citation in the same sentence. Copy the unit exactly.
  "1.4L" and "1.5 lakh" mean 140,000 and 150,000. When articles disagree on a figure, give both.
- If the articles give no reason for something, say no reason was given. Do not supply one.
- Keep apart things the articles keep apart: legitimate AI-assisted work and fraud, an announcement and a result,
  one journal and a sector, a preprint and a reviewed finding.
- Leave out an article that has nothing to do with the topic. Do not force a development out of it.
- Describe events neutrally and factually. Do not reproduce technical detail of anything hazardous."""


def extract_prompt(topic, arts, first_id):
    blocks = []
    for x in arts:
        body = x["text"].strip() or x["summary"]
        blocks.append(f"=== ARTICLE [{x['n']}] ===\nTitle: {x['title']}\nSource: {x['source']} | Published: {x['date']}\n"
                      f"Text:\n{body[:C.ARTICLE_CHARS]}" + ("\n[text cut here]" if len(body) > C.ARTICLE_CHARS else ""))
    return f"""You are a research analyst preparing the evidence for a quarterly report on "{topic}" for the Director of
AI Strategy at a scientific publisher.

Below are {len(arts)} articles in full. List what actually happened, as the articles report it: one entry per distinct
development on this topic that a scientific publisher's strategy lead would want to know about. Include only what
the articles support. For each development say
what it means for a publisher and what the articles do NOT establish.

Return ONE JSON object and nothing else:
{{
  "developments": [
    {{
      "id": "d{first_id}",
      "what": "<one or two sentences of fact, with [n] citations>",
      "when": "<YYYY-MM-DD, YYYY-MM, or 'not stated'>",
      "evidence": [{{"n": <article number>, "quote": "<exact passage copied from that article>"}}],
      "reading": "<one or two sentences: what it means for a scientific publisher>",
      "not_shown": "<one sentence: what the articles do not establish>"
    }}
  ]
}}
Number the ids from d{first_id} upward.

{EVIDENCE_RULES}

ARTICLES
{chr(10).join(blocks)}

Return ONLY the JSON object."""


def org_profile():
    """The site's default organisation profile and its short name ("Wiley"), as the 9 November cards stage read it."""
    from app.database import get_database_instance
    from app.services.topic_report_service import _default_profile_text
    text = _default_profile_text(get_database_instance())
    m = re.search(r"Organization:\s*(\S+)", text)
    return text, (m.group(1) if m else "the publisher")


def write_prompt(topic, developments, n=None):
    from app.services.report_style import CLINICAL_STYLE
    prior = ""
    if n is not None:
        items, q3_date = q3_items(n)
        prior = ("\nBACKGROUND, NOT EVIDENCE\nLast quarter's report (" + q3_date + ") already set out these scenarios and actions. Do not present "
                 "as new something that continues one of them: say it continues. Do not cite or quote this list.\n"
                 + "\n".join(f"- {x['kind']}: {x['title']}" for x in items)
                 + "\nSome developments carry \"earlier_mentions\": how many articles in this topic's news named the same organisation or "
                 "programme in the nine months before this quarter, and the first date. A high count means the actor was already in "
                 "the news; it says nothing about what happened then. Use it only to avoid calling something new or sudden when it "
                 "is not. Never state these counts in the chapter.\n")
    today = datetime.date.today()
    y0 = today.year
    profile, org = org_profile()
    return f"""You are a strategic foresight analyst writing one chapter of a quarterly report on "{topic}" for the
Director of AI Strategy at {org}, a scientific publisher. The reader wants to know what happened this quarter, what it
means for {org}, what could follow, and what {org} should decide. The reader will have the chapter checked against its
sources.

THE READER'S ORGANISATION
{profile}

Write for {org} by name. Say what a development means for {org} given the concerns, priorities and competitors above.
The profile is context for framing, not evidence: state nothing about what {org} has done, owns, plans or earns unless
a development below says it. Name a competitor only where a development names it.

TODAY IS {today.isoformat()}. Never name a deadline or decision point that has already passed.
{prior}
Below is the verified evidence for this quarter: a list of developments. Each has an id, the facts with [n] citations
to numbered articles, a reading, and what the articles do not establish. Every passage was checked against its
article by a program. This list is everything you know about the quarter. Do not add facts from memory.

Write the chapter from these developments. Return ONE JSON object and nothing else:
{{
  "topic_briefing": {{
    "headline": "<one sentence framing the topic now, at most 16 words>",
    "lede": "<2-3 sentences setting the stakes for a publisher executive; facts carry [n]>",
    "tensions": [{{"name": "<UPPERCASE, 2-4 words>", "body": "<one sentence; facts carry [n]>"}}],
    "intelligence_view": "<2-3 sentences: what the evidence shows and what it does not; facts carry [n]>"
  }},
  "scenarios": [
    {{
      "type": "h1" | "h2" | "h3",
      "title": "<at most 12 words, states the scenario plainly>",
      "description": "<2-3 sentences. Present-day facts carry [n]. The forecast itself is stated plainly as a forecast and carries no citation.>",
      "timeframe": "<year-year>",
      "sentiment": "Positive" | "Negative" | "Mixed" | "Neutral",
      "rests_on": ["d1", "d4"],
      "assumption": "<one sentence: what has to hold for this to happen>"
    }}
  ],
  "strategic_recommendations": [
    {{"headline": "<imperative, at most 8 words>", "rationale": "<1-3 sentences, facts carry [n]>",
      "horizon": "0-6 months" | "6-18 months" | "18+ months", "rests_on": ["d2"]}}
  ],
  "key_insights": ["<1-2 sentences with [n], at most 220 characters>"],
  "next_steps": [
    {{"category": "<UPPERCASE 1-3 WORD TAG>", "action": "<one sentence: the decision to take and what it responds to>",
      "rests_on": ["d3"]}}
  ],
  "executive_decision_framework": {{
    "principles": [{{"headline": "<at most 6 words>", "body": "<2-3 sentences on how leaders should apply it>"}}]
  }}
}}

Quantities:
- topic_briefing.tensions: 3 or 4.
- scenarios: 10 to 14 in total. H1 is what is declining now, {y0}-{y0 + 7}. H2 is the transition, {y0 + 2}-{y0 + 12}.
  H3 is the possible future state, {y0 + 8}-{y0 + 15}. Write at least 3 of each. Write fewer in total if the
  developments do not support more.
- strategic_recommendations: exactly 3, one per horizon. key_insights: 4 or 5. next_steps: exactly 3. principles: exactly 3.

Rules for evidence:
- Cite with [1], [2] and so on, one bracket per article: "[4][9]", never "[4, 9]". Use only article numbers that
  appear in the developments below.
- Cite an article only for what its development says. Never attach a citation to a sentence about the future.
- A scenario for {y0 + 8} onwards is a forecast. Write it as one ("could", "would", "by the late 2030s"). Do not
  present it as something the articles report.
- Every scenario, recommendation and next step names in "rests_on" the developments it follows from. A scenario that
  follows from nothing below does not belong in the chapter.
- Respect each development's "not_shown". Do not build a claim on what it says is not established.
- Keep the strength of the source's own verb. If a development says someone "says", "claims", "announced", "plans" or
  "is piloting", do not write "found", "showed", "is testing" or "does". One test, one journal or one preprint is one
  case: say so, and do not write the title as if it were the general state of things.

Rules for actions (recommendations and next steps):
- Each must be something {org} can do within its own remit: editorial, commissioning, portfolio, licensing, research
  integrity, partnership or communication.
- Write each action as a plain imperative that starts with its verb ("Audit ...", "Choose ...", "Set ..."). The
  reader knows the report is for {org}: name {org} only where the sentence needs it, for example to set {org} against a
  competitor. Never open two actions the same way. A program rejects a chapter whose actions share an opening.
- Say what to decide and what it responds to. Do not name a number of journals, a number of titles, or a deadline,
  unless that number or date is stated in a development it rests on. A program checks this.
- Recommend a control because a development shows the exposure, not because it sounds prudent.

Writing rules:
- Take a position. Lead with the finding, then explain. Put doubt in "assumption", not inside titles. No questions as titles.
- Use the plain word. No "unprecedented", "at scale", "weaponize", "existential", "seismic", "transformative", "paradigm".
- Do not open a sentence with Critically, Notably, Importantly or Crucially.
- No em dashes. No closing sentence that restates the point in grander words.
- Do not comment on the evidence as evidence ("the sources suggest", "the developments show"). Write about the world.
{CLINICAL_STYLE}

DEVELOPMENTS
{json.dumps(developments, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


# ------------------------------------------------------------------ summary cards and speculative scenarios

CARD_LIMITS = {"topic_title": 90, "opening_statement": 280, "minority": 220, "primary_signal": 240,
               "condition": 68, "outcome": 140, "action": 140}


def cards_prompt(topic, chapter):
    from app.services.report_style import CLINICAL_STYLE
    profile, org = org_profile()
    scen = [{"title": s["title"], "type": s["type"], "timeframe": s["timeframe"], "description": s["description"],
             "assumption": s.get("assumption"), "rests_on": s.get("rests_on")} for s in chapter["scenarios"]]
    wanted = {x for s in chapter["scenarios"] for x in s.get("rests_on") or []}   # only what the scenarios rest on
    devs = [{"id": d["id"], "what": d["what"], "reading": d["reading"], "not_shown": d["not_shown"]}
            for d in chapter["developments"] if d["id"] in wanted]
    return f"""You are writing the executive summary cards for one chapter of a quarterly foresight report on "{topic}" for
the Director of AI Strategy at {org}. Each card covers one theme and is read on a single slide.

THE READER'S ORGANISATION
{profile}

Below are this chapter's scenarios and the verified developments they rest on. This is everything you know. Do not add
facts from memory. The profile is context for framing, not evidence.

Group the scenarios into 4 to 6 themes and write one card per theme. Return ONE JSON object and nothing else:
{{
  "summaries": [
    {{
      "topic_title": "<THEME IN CAPITALS, at most {CARD_LIMITS['topic_title']} characters>",
      "primary_horizon": "h1" | "h2" | "h3",
      "horizon_label": "Declining System" | "Transition/Innovation" | "Future Vision",
      "opening_statement": "<what is happening in this theme and where it is heading, at most {CARD_LIMITS['opening_statement']} characters>",
      "minority_view": {{"statement": "<the strongest reason this reading could be wrong, taken from what the developments do not establish or from a scenario's assumption, at most {CARD_LIMITS['minority']} characters>"}},
      "primary_signal": "<the one development this quarter that matters most for this theme, stated as fact, at most {CARD_LIMITS['primary_signal']} characters>",
      "decision_fork": {{
        "condition_a": {{"condition": "<If {org} ..., at most {CARD_LIMITS['condition']} characters>", "outcome": "<what would follow, as a forecast, at most {CARD_LIMITS['outcome']} characters>"}},
        "condition_b": {{"condition": "<If {org} ..., at most {CARD_LIMITS['condition']} characters>", "outcome": "<what would follow, as a forecast, at most {CARD_LIMITS['outcome']} characters>"}}
      }},
      "action_window": {{
        "assessment": {{"timeframe": "First", "action": "<what to find out or decide first, at most {CARD_LIMITS['action']} characters>"}},
        "positioning": {{"timeframe": "Then", "action": "<what to do once that is known, at most {CARD_LIMITS['action']} characters>"}}
      }},
      "source_scenarios": [{{"title": "<exact scenario title from the list>", "horizon": "h1" | "h2" | "h3"}}]
    }}
  ]
}}

Rules:
- Every scenario belongs to exactly one card. Copy scenario titles exactly.
- Do not write "most scenarios expect" or any phrase that sounds like a count of opinions. The scenarios are ours.
  State the reading in your own voice and put the doubt in the minority view.
- The primary signal is a fact from a development. The opening statement may look ahead; write the forward part as a
  forecast ("would", "could"). Fork outcomes are forecasts.
- Use only figures that appear in the developments. Do not name a number of journals, a number of titles or a deadline.
- No citation markers in the cards.
- Name a company only if a development names it.
- Plain words. No "unprecedented", "at scale", "transformative", "paradigm". No em dashes.
{CLINICAL_STYLE}

SCENARIOS
{json.dumps(scen, indent=1, ensure_ascii=False)}

DEVELOPMENTS
{json.dumps(devs, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def outliers_prompt(topic, chapter):
    from app.services.report_style import CLINICAL_STYLE
    profile, org = org_profile()
    today = datetime.date.today()
    devs = [{"id": d["id"], "what": d["what"], "reading": d["reading"], "not_shown": d["not_shown"]} for d in chapter["developments"]]
    titles = [s["title"] for s in chapter["scenarios"]]
    return f"""You are writing the speculative scenarios page for one chapter of a quarterly foresight report on "{topic}"
for the Director of AI Strategy at {org}. These are deliberately unlikely outcomes, shown so the reader can decide what
to watch for. The reader must be able to see what each one starts from.

TODAY IS {today.isoformat()}.

THE READER'S ORGANISATION
{profile}

Below are the chapter's verified developments and the titles of its main scenarios. This is everything you know. Do
not add facts from memory.

Write exactly 4 speculative scenarios. Each starts from a weak signal in the developments: something reported once,
something a development says is not yet established, or something the main scenarios assume will not happen. Each
must differ from every main scenario. Return ONE JSON object and nothing else:
{{
  "scenarios": [
    {{
      "id": "s1",
      "category": "black_swan" | "contrarian" | "wild_card",
      "title": "<plain description of the outcome, at most 12 words>",
      "subtitle": "<the assumption this challenges, one sentence>",
      "rests_on": ["d3"],
      "trajectory": "<what was reported this quarter that this starts from, with [n] citations. 1-2 sentences.>",
      "mechanism": "<if that signal grows, what follows and why. 2 sentences, written as a forecast.>",
      "endpoint": "<where it would leave {org} and its market. 1-2 sentences, written as a forecast.>",
      "time_horizon": "<year-year, starting no earlier than {today.year}>",
      "early_warning": "<one observable event that would show this is starting>"
    }}
  ]
}}

Rules:
- trajectory, mechanism and endpoint together: at most 130 words.
- black_swan: an outcome nobody in the developments is planning for. contrarian: the opposite of what the main
  scenarios expect. wild_card: unlikely but would change the market if it happened.
- Cite [n] only in the trajectory, only for what a development reports. Use article numbers that appear in the
  developments.
- Do not invent any company, product, person, figure or date. Do not give a probability or an impact score.
- Say "would" and "could". These are not predictions.
- Titles describe the outcome plainly. Anywhere in your own sentences, including when you report what a company
  said, do not use: crisis, collapse, severe, aggressive, alarming, catastrophic, compromised. Use the plain fact
  ("no research content was accessed"). A program rejects a scenario that contains one outside quotation marks.
{CLINICAL_STYLE}

MAIN SCENARIO TITLES
{json.dumps(titles, indent=1, ensure_ascii=False)}

DEVELOPMENTS
{json.dumps(devs, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def _dev_source(chapter, ids):
    """What the listed developments say, normalised, without citation markers: the source for figure checks."""
    return C.CITE.sub(" ", " ".join(C.norm(str(d.get("what") or "") + " " + str(d.get("reading") or "") + " " + str(d.get("not_shown") or ""))
                                    for d in chapter["developments"] if d["id"] in set(ids)))


HORIZON_LABEL = {"h1": "Declining System", "h2": "Transition/Innovation", "h3": "Future Vision"}


def check_cards(cards, chapter):
    titles = {s["title"]: s for s in chapter["scenarios"]}
    out, used = [], []
    for i, c in enumerate(cards):
        problems = []
        # Fields the slide prints that the model has no say in: set by code.
        if c.get("primary_horizon") not in HORIZON_LABEL: problems.append("unknown primary_horizon")
        c["horizon_label"] = HORIZON_LABEL.get(c.get("primary_horizon"), "")
        win = c.get("action_window") or {}
        for k, label in (("assessment", "First"), ("positioning", "Then")):
            if isinstance(win.get(k), dict): win[k]["timeframe"] = label
        srcs = [x.get("title") for x in c.get("source_scenarios") or []]
        missing = [t for t in srcs if t not in titles]
        if not srcs: problems.append("names no scenario")
        if missing: problems.append("names scenarios that do not exist: " + "; ".join(missing))
        used += [t for t in srcs if t in titles]
        fork = c.get("decision_fork") or {}
        fields = {"topic_title": c.get("topic_title"), "opening_statement": c.get("opening_statement"),
                  "minority": (c.get("minority_view") or {}).get("statement"), "primary_signal": c.get("primary_signal")}
        for k in ("condition_a", "condition_b"):
            fields[f"condition:{k}"] = (fork.get(k) or {}).get("condition")
            fields[f"outcome:{k}"] = (fork.get(k) or {}).get("outcome")
        for k in ("assessment", "positioning"):
            fields[f"action:{k}"] = (win.get(k) or {}).get("action")
        for name, val in fields.items():
            val = str(val or "")
            if not val.strip():
                problems.append("empty " + name); continue
            limit = CARD_LIMITS[name.split(":")[0]]
            if len(val) > limit * 1.03: problems.append(f"{name} is {len(val)} characters, limit {limit}")   # 3% slack: one character over is not a layout fault
        body = " ".join(str(v or "") for v in fields.values())
        if C.CITE.search(body): problems.append("citation marker in a card")
        if re.search(r"(?i)\bmost scenarios\b|\bscenarios expect", body): problems.append("counts scenarios as if they were opinions")
        sev = C.severity(body)
        if sev: problems.append("severity words: " + ", ".join(sev))
        rests = [d for t in srcs if t in titles for d in titles[t].get("rests_on") or []]
        src = _dev_source(chapter, rests)
        acts = " ".join(str(v or "") for k, v in fields.items() if k.startswith(("action:", "condition:")))
        bad = C.figures_missing(body, src, future_years_ok=True) + C.figures_missing(acts, src, deadlines=True)   # forecasts may name a future year; actions may not name a deadline
        if bad: problems.append("figures or deadlines not in the developments behind this card: " + ", ".join(sorted(set(bad))))
        out.append({"card": i, "title": c.get("topic_title"), "ok": not problems, "problems": problems})
    unplaced = [t for t in titles if t not in used]
    return {"cards": out, "scenarios_not_on_any_card": unplaced,
            "summary": {"cards": len(cards), "failed": sum(1 for x in out if not x["ok"]), "unplaced_scenarios": len(unplaced)}}


OUTLIER_CATEGORIES = ("black_swan", "contrarian", "wild_card")


def check_outliers(scen, chapter, arts):
    dev_ns = {d["id"]: C.evidence_ns(d) for d in chapter["developments"]}
    main = {C.norm(s["title"]) for s in chapter["scenarios"]}
    this_year = datetime.date.today().year
    out, seen = [], set()
    for s in scen:
        problems = []
        if s.get("id") in seen: problems.append("an earlier scenario has the same id")
        seen.add(s.get("id"))
        rests = s.get("rests_on") or []
        if not rests: problems.append("names no development")
        if [d for d in rests if d not in dev_ns]: problems.append("rests on a development that does not exist")
        allowed = set().union(*[dev_ns.get(d, set()) for d in rests]) if rests else set()
        cited = {int(x) for x in C.CITE.findall(s.get("trajectory") or "")}
        if not cited: problems.append("trajectory cites nothing")
        if cited - allowed: problems.append("trajectory cites articles outside its developments: " + ", ".join(map(str, sorted(cited - allowed))))
        if C.CITE.search(" ".join(str(s.get(k) or "") for k in ("mechanism", "endpoint", "title", "subtitle", "early_warning"))):
            problems.append("citation outside the trajectory")
        if C.forecast_with_citation(s.get("trajectory") or "", C.source_text({n: C.norm(x["title"] + " " + x["text"]) for n, x in ((a["n"], a) for a in arts) if n in cited}, cited)):
            problems.append("the trajectory states a forecast with a citation")
        words = len(" ".join(str(s.get(k) or "") for k in ("trajectory", "mechanism", "endpoint")).split())
        if words > 150: problems.append(f"{words} words, card limit 150")
        if s.get("category") not in OUTLIER_CATEGORIES: problems.append("unknown category")
        m = re.fullmatch(r"(20\d\d)\s?[-–]\s?(20\d\d)", str(s.get("time_horizon") or ""))
        if not m or int(m.group(1)) < this_year or int(m.group(2)) < int(m.group(1)): problems.append("time_horizon is not a year range starting this year or later")
        body = " ".join(str(s.get(k) or "") for k in ("title", "subtitle", "trajectory", "mechanism", "endpoint", "early_warning"))
        sev = C.severity(body)
        if sev: problems.append("severity words: " + ", ".join(sev))
        if "impact_rating" in s or "probability" in s or re.search(r"(?i)\bprobabilit|\blikelihood\b|\bimpact (?:score|rating)|\d\s?/\s?10\b", body):
            problems.append("carries a score or a probability")
        if C.norm(s.get("title")) in main: problems.append("repeats a main scenario")
        src = _dev_source(chapter, rests)
        cited_text = C.source_text({x["n"]: C.norm(x["title"] + " " + x["text"]) for x in arts if x["n"] in cited & allowed}, cited & allowed)
        bad = C.figures_missing(str(s.get("trajectory") or ""), src + " " + cited_text)      # the reported part: every figure must be in its developments or their articles
        bad += C.figures_missing(" ".join(str(s.get(k) or "") for k in ("title", "subtitle", "mechanism", "endpoint", "early_warning")),
                                 src, deadlines=True)                                        # the speculative part: no figure, no date
        if bad: problems.append("figures or dates not in its developments: " + ", ".join(sorted(set(bad))))
        out.append({"id": s.get("id"), "title": s.get("title"), "ok": not problems, "problems": problems})
    return {"scenarios": out, "summary": {"scenarios": len(scen), "failed": sum(1 for x in out if not x["ok"])}}


def outliers_for_renderer(scen):
    """The shape the deck's outlier slide reads. No impact score and no probability are set."""
    out = []
    for s in scen:
        out.append({"id": s.get("id"), "title": s.get("title"), "category": s.get("category") or "wild_card",
                    "subtitle": s.get("subtitle") or "",
                    "description": f"**TRAJECTORY**: {s.get('trajectory', '')}\n\n**MECHANISM**: {s.get('mechanism', '')}\n\n**ENDPOINT**: {s.get('endpoint', '')}",
                    "time_horizon": s.get("time_horizon") or "", "weak_signals": [], "trigger_events": [],
                    "amplification_path": "", "early_warning": s.get("early_warning") or "", "early_warning_signs": [s.get("early_warning") or ""], "preparation_actions": [],
                    "strategic_implications": "", "speculative": True, "rests_on": s.get("rests_on") or []})
    return out


# ------------------------------------------------------------------ look back at the previous quarter

LOOKBACK_FIELDS = ("scenarios", "strategic_recommendations", "next_steps")
RELATIONS = ("supports", "challenges", "both", "related", "untested")
# A row grades last quarter when one sentence holds both what is graded and a grade. Either alone is ordinary
# language on these topics ("cryogenic cooling", "the right to publish", "more accurate qubit benchmarks").
GRADED = r"(?:q3|last quarter|the scenario|this scenario|the forecast|the expectation|the prediction|the recommendation|the call|the view|the item|our)"
GRADE = (r"(?:right|wrong|correct|incorrect|accurate|inaccurate|prescient|vindicat\w+|validat\w+|borne out|bears? (?:it |this )?out|"
         r"came true|come true|confirm\w*|proved|proves|proven|on track|off track|holding up|held up|strengthen\w*|weaken\w*|materiali[sz]\w*|"
         r"as predicted|as expected|as forecast)")


def grades_last_quarter(text):
    for sentence in re.split(r"(?<=[.!?])\s+", text or ""):
        if re.search(r"(?i)\b" + GRADED + r"\b", sentence) and re.search(r"(?i)\b" + GRADE + r"\b", sentence):
            m = re.search(r"(?i)\b" + GRADE + r"\b", sentence)
            return m.group(0)
    return None


def q3_items(n):
    return T.q3_items(n)


LOOKBACK_CHUNK = 10        # Q3 items per call
LOOKBACK_OUTPUT = 16000    # per call. Thinking is billed as output: on 26 Nov a 20-item call used all of 12,000
                           # tokens and returned 10 rows, and a 4,000-token retry returned 1 row. $0.49 lost.


def lookback_prompt(topic, chapter, n, retry=None, only=None):
    """`only` limits the call to some item ids. `retry` is {item id: [problems]} for a second attempt at rows the
    checks rejected or the reply left out."""
    from app.services.report_style import CLINICAL_STYLE
    profile, org = org_profile()
    items, q3_date = q3_items(n)
    if only:
        items = [x for x in items if x["id"] in only]
    again = ""
    if retry:
        items = [x for x in items if x["id"] in retry]
        again = ("\nA program rejected your first rows for the items below, for these reasons. Write them again and "
                 "avoid each problem. If a row cannot be written within the rules, use \"related\" or \"untested\".\n"
                 + json.dumps(retry, indent=1, ensure_ascii=False) + "\n")
    devs = [{"id": d["id"], "what": d["what"], "when": d.get("when"), "not_shown": d["not_shown"]} for d in chapter["developments"]]
    return f"""You are writing the "since last quarter" page of a quarterly foresight report on "{topic}" for the Director of
AI Strategy at {org}. Last quarter's report, delivered on {q3_date}, set out scenarios, recommendations and next steps.
The reader wants to see, item by item, what last quarter expected and what has been reported since.

Below are last quarter's items and this quarter's verified developments. The developments are everything you know
about this quarter. Do not add facts from memory.

For EVERY item, decide how this quarter's developments bear on it and return ONE JSON object and nothing else:
{{
  "rows": [
    {{
      "id": "<the item's id, copied exactly>",
      "relation": "supports" | "challenges" | "both" | "related" | "untested",
      "rests_on": ["d4", "d17"],
      "direct": ["d4"],
      "against": "<id of the development that most goes against this item, or null if none does>",
      "expected": "<what last quarter expected or advised, in one plain clause, at most 110 characters>",
      "observed": "<what was reported this quarter that bears on it, with [n] citations, at most 230 characters. A program rejects a longer one.>",
      "for_reader": "<what that means for {org}'s decision now, at most 140 characters>"
    }}
  ]
}}

Rules:
- Look for evidence against each item before you look for support. For every item ask: did the expected thing fail
  to happen where it was tested, did the opposite happen, or did a development make the advice less apt? Put the
  strongest such development in "against". If "against" is a direct development, the relation is "challenges" or
  "both", never "supports". A report with no "challenges" row is believable only if you looked.
- A development is DIRECT evidence for an item only if it is an instance of the very thing the item expected or
  advised: the same kind of event, happening or failing to happen. A development in the same subject area but of a
  different kind is RELATED, not direct. Example from another topic: an item expecting errors in publishers' metadata feeds is not
  directly tested by a journal being delisted for fabricated papers; that is related. List in "direct" only the
  developments that are direct evidence. "direct" is a subset of "rests_on".
- "supports": at least one direct development goes the way the item expected or advised, and none goes against.
  "challenges": at least one direct development goes against it. "both": direct developments in each direction.
  "related": developments in the same area, none direct. "untested": nothing reported bears on it.
- Do not promote related developments to support. Several items being "related" or "untested" is the expected answer.
- A development whose "when" is before {q3_date} happened before last quarter's report was written. It is not
  evidence "since" the report and cannot be direct, even if an article this quarter mentions it.
- For "untested", leave rests_on empty and write "observed" as "Nothing reported this quarter bears on this."
  Do not stretch a loosely related development to fill the row. Most items being untested is an acceptable answer.
- For the other four, name in rests_on the developments you rely on, and cite only their article numbers.
- Describe. Do not grade. Never say last quarter's item was right, wrong, confirmed, accurate, on track, holding,
  strengthened or weakened, and never say how likely anything is. Say what was expected and what was reported.
- An announcement is not a result. Respect each development's "not_shown".
- Use only figures that appear in the developments.
- Plain words. No em dashes.
{CLINICAL_STYLE}

{again}
LAST QUARTER'S ITEMS
{json.dumps(items, indent=1, ensure_ascii=False)}

THIS QUARTER'S DEVELOPMENTS
{json.dumps(devs, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def check_lookback(rows, chapter, n):
    items, q3_date = q3_items(n)
    by_id = {x["id"]: x for x in items}
    want = list(by_id)
    dev_ns = {d["id"]: C.evidence_ns(d) for d in chapter["developments"]}
    dev_when = {d["id"]: str(d.get("when") or "") for d in chapter["developments"]}
    out, seen = [], []
    for r in rows:
        problems = []
        rid = r.get("id")
        if rid in seen: problems.append("an earlier row has the same id")
        seen.append(rid)
        if rid not in by_id: problems.append("not one of last quarter's items")
        rel = r.get("relation")
        rests = [d for d in (r.get("rests_on") or []) if isinstance(d, str)]
        direct = [d for d in (r.get("direct") or []) if isinstance(d, str)]
        against = r.get("against")
        against = against[0] if isinstance(against, list) and against else against
        against = against if isinstance(against, str) and against.lower() not in ("null", "none", "") else None
        if rel not in RELATIONS: problems.append("unknown relation " + str(rel))
        if rel == "untested" and rests: problems.append("untested but names developments")
        if [d for d in direct if d not in rests]: problems.append("'direct' names a development outside rests_on")
        if rel in ("supports", "challenges", "both") and not direct: problems.append(str(rel) + " without any direct development")
        if rel == "both" and len(direct) < 2: problems.append("'both' needs direct developments in each direction")
        if rel == "related" and direct: problems.append("'related' but lists direct developments")
        if against and against not in dev_ns: problems.append("'against' names a development that does not exist")
        if against and against in direct and rel == "supports": problems.append("names a direct development against the item but says 'supports'")
        if rel in ("challenges", "both") and (not against or against not in direct): problems.append(str(rel) + " but names no direct development against the item")
        # A development dated before last quarter's report was not "reported since".
        early = [d for d in direct if re.match(r"20\d\d-\d\d", dev_when.get(d, "")) and dev_when[d][:10] < q3_date[:len(dev_when[d][:10])]]
        if early: problems.append("direct developments dated before last quarter's report: " + ", ".join(early))
        src = _dev_source(chapter, rests)
        if rel in ("supports", "challenges", "both", "related"):
            if not rests: problems.append("names no development")
            if [d for d in rests if d not in dev_ns]: problems.append("rests on a development that does not exist")
            allowed = set().union(*[dev_ns.get(d, set()) for d in rests]) if rests else set()
            cited = {int(x) for x in C.CITE.findall(r.get("observed") or "")}
            if not cited: problems.append("observed cites nothing")
            if cited - allowed: problems.append("cites articles outside its developments: " + ", ".join(map(str, sorted(cited - allowed))))
        bad = C.figures_missing(r.get("observed") or "", src)
        if bad: problems.append("figures in 'observed' not in its developments: " + ", ".join(bad))
        q3_text = C.norm((by_id.get(rid) or {}).get("title", "") + " " + (by_id.get(rid) or {}).get("text", "") + " " + (by_id.get(rid) or {}).get("timeframe", ""))
        bad = C.figures_missing(r.get("expected") or "", q3_text)
        if bad: problems.append("figures in 'expected' not in last quarter's item: " + ", ".join(bad))
        bad = C.figures_missing(r.get("for_reader") or "", src + " " + q3_text, deadlines=True)
        if bad: problems.append("figures or deadlines in 'for_reader' not in its developments: " + ", ".join(bad))
        if C.CITE.search(str(r.get("expected") or "") + str(r.get("for_reader") or "")) and not (r.get("rests_on") or []):
            problems.append("citation on a row with no development")
        # Hard limits are what the look-back table cell holds at its font size (measured on the rendered slide, 26 Nov).
        for k, limit in (("expected", 125), ("observed", 270), ("for_reader", 155)):
            v = str(r.get(k) or "")
            if not v.strip(): problems.append("empty " + k)
            if len(v) > limit: problems.append(f"{k} is {len(v)} characters, the table cell holds {limit}")
        body = " ".join(str(r.get(k) or "") for k in ("expected", "observed", "for_reader"))
        g = grades_last_quarter(body)
        if g: problems.append("grades last quarter: '" + g + "'")
        sev = C.severity(body)
        if sev: problems.append("severity words: " + ", ".join(sev))
        out.append({"id": rid, "relation": rel, "ok": not problems, "problems": problems})
    missing = [x for x in want if x not in seen]
    dup = sorted({x for x in seen if seen.count(x) > 1})
    return {"rows": out, "missing_items": missing, "answered_twice": dup,
            "summary": {"items": len(want), "rows": len(rows), "failed": sum(1 for x in out if not x["ok"]), "missing": len(missing),
                        "by_relation": {k: sum(1 for x in out if x["relation"] == k) for k in RELATIONS}}}


REQUIRED = ("topic_briefing", "scenarios", "strategic_recommendations", "key_insights", "next_steps", "executive_decision_framework")


def repair_prompt(topic, chapter, failed):
    """A second attempt at the chapter items the checks rejected: only those items, their reasons, and the
    developments. Everything else in the chapter stays as it is."""
    base = write_prompt(topic, chapter["developments"])
    rules = base[base.index("Rules for evidence:"):base.index("DEVELOPMENTS")]
    return f"""You wrote a chapter of a quarterly foresight report on "{topic}". A program checked every item against the
evidence and rejected the items below. Rewrite ONLY those items so that each problem is gone. Keep each item's place,
kind and meaning where the evidence allows; where it does not, write what the evidence does support.

Return ONE JSON object and nothing else:
{{"items": [{{"kind": "<as given>", "id": <as given>, "value": <the rewritten item, same JSON shape as the original>}}]}}

REJECTED ITEMS
{json.dumps(failed, indent=1, ensure_ascii=False)}

{rules}
DEVELOPMENTS
{json.dumps(chapter["developments"], indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def _item_slot(chapter, kind, ident):
    """(container, key) of a chapter item named by the checks."""
    b = chapter.get("topic_briefing") or {}
    return {"scenario": (chapter.get("scenarios"), ident), "recommendation": (chapter.get("strategic_recommendations"), ident),
            "insight": (chapter.get("key_insights"), ident), "next_step": (chapter.get("next_steps"), ident),
            "tension": (b.get("tensions"), ident),
            "principle": ((chapter.get("executive_decision_framework") or {}).get("principles"), ident)}.get(kind, (None, None))


def _stop_if_cut(row, what):
    if row["finish_reason"] != "stop":
        raise SystemExit(f"{what}: the reply ended with '{row['finish_reason']}', not a complete answer. The raw reply is saved; "
                         "no output file was written, so the next run does this step again.")


def main():
    paths.enter_site()
    ap = argparse.ArgumentParser()
    ap.add_argument("n", type=int)
    ap.add_argument("step", choices=["extract", "write", "repair", "check", "cards", "outliers", "lookback"])
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--skip", default="", help="extract: article numbers to leave out, comma-separated")
    ap.add_argument("--recheck", action="store_true", help="write, cards, outliers, lookback: parse and check the saved reply again, no model call")
    ap.add_argument("--articles", default="", help="extract: only this range of article numbers, for example 1-40 (reads them even if read before)")
    ap.add_argument("--batch", type=int, default=30,
                    help="extract: articles per call. 40 articles returned up to 22,456 of the 24,000 output tokens allowed on topic 6 (26 Nov), so 30")
    ap.add_argument("--extract-model", default="claude-opus-5-5",
                    help="extract: the model that reads the articles. On 26 Nov Sonnet 5.5 lost 11 of 42 items to wrong passages, Opus 5.5 lost 2 of 27")
    a = ap.parse_args()
    out_dir = paths.topic_dir(a.n)
    os.makedirs(out_dir, exist_ok=True)
    path = lambda f: os.path.join(out_dir, f)
    save = lambda f, obj: json.dump(obj, open(path(f), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    topic, _old, arts = C.load_inputs(a.n)
    devs = json.load(open(path("developments.json"), encoding="utf8")) if os.path.exists(path("developments.json")) else []

    if a.step == "extract":
        # extract_progress.json lists the articles a completed reply has covered. A rerun reads only the rest, and
        # run_topic.py goes on to the chapter only when every article is covered or listed as skipped.
        prog_path = path("extract_progress.json")
        if os.path.exists(prog_path):
            prog = json.load(open(prog_path))
        else:   # topic 5 was read before this file existed: its developments cover the whole list
            prog = {"read": sorted(x["n"] for x in arts) if devs else [], "skipped": []}
        skip = {int(x) for x in a.skip.split(",") if x.strip()}
        prog["skipped"] = sorted(set(prog["skipped"]) | skip)
        lo, hi = (int(v) for v in a.articles.split("-")) if a.articles else (0, 10 ** 9)
        done = set() if a.articles else set(prog["read"])
        chosen = [x for x in arts if x["n"] not in skip and lo <= x["n"] <= hi and x["n"] not in done]
        size = a.batch or len(chosen)
        for b0 in range(0, len(chosen), size):
            batch = chosen[b0:b0 + size]
            first = 1 + max([int(re.sub(r"\D", "", d["id"]) or 0) for d in devs] or [0])
            reply, row = call(extract_prompt(topic, batch, first), model=a.extract_model, step=f"extract {b0 // size + 1}", n=a.n, max_output=24000)
            open(path(f"extract_reply_{first}.txt"), "w", encoding="utf8").write(reply)
            new, have = [], {d["id"] for d in devs}
            for k, d in enumerate(salvage_list(reply, "developments")):
                if not isinstance(d, dict): continue
                if not d.get("id") or d["id"] in have:          # ids must be unique across batches
                    d["id"] = f"d{first + k}" if f"d{first + k}" not in have else f"d{first + 1000 + k}"
                have.add(d["id"]); new.append(d)
            res = C.check({"developments": devs + new}, arts)
            verdict = {d["id"]: d for d in res["developments"]}
            kept = []
            for d in new:
                v = verdict[d["id"]]
                if not v["ok"]: continue
                # Keep only the passages that were found in their article: the writer is told every passage was checked.
                d["evidence"] = [e for e, r in zip(d.get("evidence") or [], v["evidence"]) if r["ok"]]
                kept.append(d)
            order = [x["n"] for x in batch]
            quoted = {n for d in new for n in C.evidence_ns(d)} & set(order)
            if row["finish_reason"] == "stop":
                covered = order
            else:   # refused or cut off: the reply never reached the articles after the last one it quoted
                last = max((order.index(n) for n in quoted), default=-1)
                covered = order[:last + 1]
                print(json.dumps({"CUT_OFF": row["finish_reason"], "articles_not_reached": order[last + 1:]}))
            print(json.dumps({"batch": b0 // size + 1, "articles": len(batch), "returned": len(new), "verified_and_kept": len(kept),
                              "finish_reason": row["finish_reason"], "articles_quoted": len(quoted),
                              "dropped": [(d["id"], verdict[d["id"]]["problems"]) for d in new if not verdict[d["id"]]["ok"]]}))
            devs = devs + kept
            save("developments.json", devs)
            prog["read"] = sorted(set(prog["read"]) | set(covered))
            json.dump(prog, open(prog_path, "w"))
        left = [x["n"] for x in arts if x["n"] not in set(prog["read"]) | set(prog["skipped"])]
        json.dump(prog, open(prog_path, "w"))
        print(json.dumps({"articles": len(arts), "read": len(prog["read"]), "skipped": prog["skipped"], "not_read_yet": left,
                          "developments": len(devs)}))
        return

    if a.step == "lookback":
        chapter = json.load(open(path("chapter.json"), encoding="utf8"))
        saved = path("lookback_reply.txt")
        items, q3_date = q3_items(a.n)
        by_id = {x["id"]: x for x in items}
        if a.recheck:
            rows = salvage_list(open(saved, encoding="utf8").read(), "rows")      # checks only, no model call
        else:
            rows, cut = [], []
            ids = [x["id"] for x in items]
            for c0 in range(0, len(ids), LOOKBACK_CHUNK):
                part = ids[c0:c0 + LOOKBACK_CHUNK]
                reply, row = call(lookback_prompt(topic, chapter, a.n, only=part), model=a.model,
                                  step=f"lookback {c0 // LOOKBACK_CHUNK + 1}", n=a.n, max_output=LOOKBACK_OUTPUT)
                open(path(f"lookback_reply_part{c0 // LOOKBACK_CHUNK + 1}.txt"), "w", encoding="utf8").write(reply)
                rows += [r for r in salvage_list(reply, "rows") if isinstance(r, dict) and r.get("id") in part]
                save("lookback_reply.txt", {"rows": rows})                        # after every paid call, so a crash loses nothing
                if row["finish_reason"] != "stop": cut.append(row["finish_reason"])
            res = check_lookback(rows, chapter, a.n)
            retry = {x["id"]: x["problems"] for x in res["rows"] if not x["ok"] and x["id"] in by_id}
            retry.update({i: ["no row was returned"] for i in res["missing_items"]})
            if cut:
                print(json.dumps({"CUT_OFF": cut, "note": "a look-back call ran out of output; rows may be missing"}))
            if retry and len(retry) <= LOOKBACK_CHUNK:
                # One second attempt at the rejected rows only, with the reasons. Code checks the result again.
                reply2, _ = call(lookback_prompt(topic, chapter, a.n, retry=retry), model=a.model, step="lookback retry", n=a.n, max_output=LOOKBACK_OUTPUT)
                open(path("lookback_reply_retry.txt"), "w", encoding="utf8").write(reply2)
                new = {r.get("id"): r for r in salvage_list(reply2, "rows") if isinstance(r, dict) and r.get("id") in retry}
                print(json.dumps({"retried": sorted(retry), "returned": len(new)}))
                rows = [new.pop(r.get("id"), r) for r in rows] + list(new.values())
            elif retry:
                print(json.dumps({"NOT_RETRIED": len(retry), "note": "more rows failed than one retry call holds; fix the cause and rerun"}))
            save("lookback_reply.txt", {"rows": rows})   # what --recheck reads
        res = check_lookback(rows, chapter, a.n)
        kept, taken = [], set()
        for r, v in zip(rows, res["rows"]):      # the first passing row per item
            if v["ok"] and r["id"] in by_id and r["id"] not in taken:
                taken.add(r["id"]); kept.append(dict(r, title=by_id[r["id"]]["title"], kind=by_id[r["id"]]["kind"]))
        counts = {k: sum(1 for r in kept if r["relation"] == k) for k in RELATIONS}
        counts["not_stated"] = len(items) - len(kept)   # rows that failed a check twice, or items the reply skipped
        status = {r["id"]: r["relation"] for r in kept}
        every = [{"id": x["id"], "kind": x["kind"], "title": x["title"], "status": status.get(x["id"], "not_stated")} for x in items]
        save("lookback.json", {"q3_date": q3_date, "items": len(items), "counts": counts, "rows": kept, "all_items": every})
        save("lookback_checks.json", res)
        print(json.dumps(res["summary"]))
        for x in res["rows"]:
            if not x["ok"]:
                print("ROW FAILED", x["id"], x["problems"])
        if res["missing_items"]:
            print("ITEMS WITH NO ROW", res["missing_items"])
        return

    if a.step in ("cards", "outliers"):
        chapter = json.load(open(path("chapter.json"), encoding="utf8"))
        saved = path(f"{a.step}_reply.txt")
        if a.recheck:
            reply = open(saved, encoding="utf8").read()
        else:
            prompt = cards_prompt(topic, chapter) if a.step == "cards" else outliers_prompt(topic, chapter)
            reply, row = call(prompt, model=a.model, step=a.step, n=a.n, max_output=16000)
            open(saved, "w", encoding="utf8").write(reply)
            _stop_if_cut(row, a.step)
        if a.step == "cards":
            cards = [c for c in salvage_list(reply, "summaries") if isinstance(c, dict)]
            res = check_cards(cards, chapter)        # also sets the fields the model has no say in
            save("cards_all.json", cards)
            save("cards.json", [c for c, v in zip(cards, res["cards"]) if v["ok"]])      # the deck gets the passing cards only
            save("cards_checks.json", res)
        else:
            scen = [x for x in salvage_list(reply, "scenarios") if isinstance(x, dict)]
            res = check_outliers(scen, chapter, arts)
            save("outliers.json", scen)
            save("outliers_render.json", outliers_for_renderer([x for x, v in zip(scen, res["scenarios"]) if v["ok"]]))
            save("outliers_checks.json", res)
        print(json.dumps(res["summary"]))
        for x in res.get("cards", []) + res.get("scenarios", []):
            if not x["ok"]:
                print("FAILED", x.get("title"), x["problems"])
        if res.get("scenarios_not_on_any_card"):
            print("SCENARIOS ON NO CARD", res["scenarios_not_on_any_card"])
        return

    from app.services.topic_report_service import _parse_horizons_reply
    if a.step == "write":
        if not devs:
            raise SystemExit("no verified developments yet; run extract first")
        if a.recheck:
            reply = open(path("write_reply.txt"), encoding="utf8").read()
        else:
            reply, row = call(write_prompt(topic, devs, a.n), model=a.model, step="write", n=a.n, max_output=24000)
            open(path("write_reply.txt"), "w", encoding="utf8").write(reply)
            _stop_if_cut(row, "write")
        body = _parse_horizons_reply(reply)
        gone = [k for k in REQUIRED if not body.get(k)]
        if gone:
            raise SystemExit("write: the reply has no " + ", ".join(gone) + "; chapter.json was not written")
        save("chapter.json", {"developments": devs, **body})

    if a.step == "repair":
        chapter = json.load(open(path("chapter.json"), encoding="utf8"))
        result = C.check(chapter, arts)
        failed = []
        for x in result["items"]:
            if x["ok"]: continue
            box, key = _item_slot(chapter, x["kind"], x["id"])
            if box is None or not isinstance(key, int) or key >= len(box):
                continue      # the briefing text: rewritten by a fresh `write`, not here
            failed.append({"kind": x["kind"], "id": x["id"], "problems": x["problems"], "original": box[key]})
        # Items the reasoning eval holds (evals.py reasoning <n>): the phrase that goes too far and the evidence phrase
        # that shows the limit were both verified by code. Only a result newer than the chapter is used.
        gone_phrases = {}
        rp = path("reasoning.json")
        if os.path.exists(rp) and os.path.getmtime(rp) >= os.path.getmtime(path("chapter.json")):
            for row in json.load(open(rp, encoding="utf8"))["rows"]:
                m = re.fullmatch(r"(scenario|recommendation|next_step)(\d+)", row["id"])
                if not row.get("hold") or not m: continue
                kind, ident = m.group(1), int(m.group(2))
                box, key = _item_slot(chapter, kind, ident)
                probs = [f"overstates ({o['type']}): the item says \"{o['item_phrase']}\" but its evidence says \"{o.get('evidence_phrase')}\". "
                         f"What would be needed: {o.get('needs')}" for o in row["counted"]]
                gone_phrases[(kind, ident)] = [C.norm(o["item_phrase"]) for o in row["counted"] if o["type"] in ("stronger_than_evidence", "correlation_as_cause", "single_case_generalised", "announcement_as_result", "categories_merged", "relies_on_not_shown")]
                hit = next((f for f in failed if (f["kind"], f["id"]) == (kind, ident)), None)
                if hit: hit["problems"] += probs
                else: failed.append({"kind": kind, "id": ident, "problems": probs, "original": box[key]})
        if not failed:
            print("nothing to repair"); return
        if a.recheck:
            reply = open(path("repair_reply.txt"), encoding="utf8").read()
        else:
            reply, row = call(repair_prompt(topic, chapter, failed), model=a.model, step="repair", n=a.n, max_output=10000)
            open(path("repair_reply.txt"), "w", encoding="utf8").write(reply)
            _stop_if_cut(row, "repair")
        wanted = {(f["kind"], f["id"]) for f in failed}
        trial = json.loads(json.dumps(chapter))
        for it in salvage_list(reply, "items"):
            if isinstance(it, dict) and (it.get("kind"), it.get("id")) in wanted and it.get("value"):
                box, key = _item_slot(trial, it["kind"], it["id"])
                box[key] = it["value"]
        after = {(x["kind"], x["id"]): x["ok"] for x in C.check(trial, arts)["items"]}
        took = 0
        for kind, ident in wanted:      # take a rewrite only if it now passes
            tbox, key = _item_slot(trial, kind, ident)
            still = [ph for ph in gone_phrases.get((kind, ident), []) if ph in C.norm(json.dumps(tbox[key], ensure_ascii=False))]
            if after.get((kind, ident)) and not still:      # passes the code checks and no longer holds the objected words
                box, key = _item_slot(chapter, kind, ident)
                box[key] = tbox[key]; took += 1
        save("chapter_before_repair_" + datetime.datetime.now().strftime("%H%M%S") + ".json", json.load(open(path("chapter.json"), encoding="utf8")))
        save("chapter.json", chapter)
        print(json.dumps({"rejected_items": len(failed), "rewrites_that_pass": took}))

    chapter = json.load(open(path("chapter.json"), encoding="utf8"))
    result = C.check(chapter, arts)
    save("checks.json", result)
    print(json.dumps(result["summary"], indent=1))
    for d in result["developments"]:
        if not d["ok"]:
            print("DEVELOPMENT FAILED", d["id"], d["problems"])
    for x in result["items"]:
        if not x["ok"]:
            print("ITEM FAILED", x["kind"], x["id"], x["problems"])


if __name__ == "__main__":
    main()
