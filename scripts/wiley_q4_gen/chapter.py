"""Write one topic chapter from full article text on a chosen model, then check it with code.

Usage: chapter.py <topic number 1-6> [--model claude-opus-5-5] [--cap-usd 2.50] [--dry-run] [--check-only]

Reads the same articles the 9 November run used (work/q4_report/pins/t<n>.orig.pkl) so the result can be compared
with what was sent. Reads the stored article text from the database. Writes nothing to the database and changes no
site code. Output goes to work/q4_gen/out/t<n>/ : prompt.txt, reply.txt, chapter.json, checks.json, spend.jsonl.

What differs from the 9 November writer (app/services/topic_report_service.py:940):
  1. the writer reads each article's stored text, not its 50-word feed summary;
  2. the model is chosen here (default Opus 5.5 with thinking), not Sonnet 4.5 with thinking off;
  3. the writer first lists what happened, each item with an exact quote, and every scenario, recommendation and
     next step must name the items it rests on;
  4. a forecast is not asked to carry citations for the future; only present-day facts are cited;
  5. code checks the reply (quotes, citations, links, invented numbers, severity words) and marks what fails.
"""
import argparse, datetime, json, os, pickle, re, sys, time

ROOT = "/home/orochford/tenants/wileytest.aunoo.ai"
HERE = os.path.join(ROOT, "work/q4_gen")
if os.path.dirname(os.path.abspath(__file__)) != HERE:      # 30 Nov 2026
    raise SystemExit(f"this copy of the generator is for reading and review. Run the one in {HERE}: other scripts here "
                     "write beside themselves while this one reads that folder, so a run from a copy would mix the two.")
os.chdir(ROOT)
sys.path.insert(0, ROOT)
from dotenv import load_dotenv
load_dotenv(os.path.join(ROOT, ".env"))

PRICE = {  # USD per million tokens on the us. Bedrock profile (litellm.model_cost, checked 26 Nov 2026)
    "claude-opus-5-5": (4.40, 22.00), "claude-sonnet-5-5": (2.20, 11.00), "claude-sonnet-4-5": (3.30, 16.50)}
ARTICLE_CHARS = 10000   # per-article cap; the median stored article is 5,000 to 7,000 characters
MAX_OUTPUT = 32000      # thinking is billed as output, so this is the ceiling for thinking plus the chapter


def topic_name(n):
    d = pickle.load(open(os.path.join(ROOT, "work/q4_report/pins", f"t{n}.orig.pkl"), "rb"))
    return d["item"][0]["topic"]


def load_inputs(n):
    better = os.path.join(HERE, "out", f"t{n}", "corpus.json")
    if os.path.exists(better):   # a source list built by corpus.py replaces the 9 November list
        d = pickle.load(open(os.path.join(ROOT, "work/q4_report/pins", f"t{n}.orig.pkl"), "rb"))
        a, r, _ = d["item"]
        raw = r["raw_output"] if isinstance(r["raw_output"], dict) else json.loads(r["raw_output"])
        arts = [{"n": x["n"], "title": x["title"], "uri": x["uri"], "source": x.get("source") or "", "date": x.get("date") or "",
                 "summary": "", "text": x.get("text") or ""} for x in json.load(open(better, encoding="utf8"))]
        return a["topic"], raw, arts
    d = pickle.load(open(os.path.join(ROOT, "work/q4_report/pins", f"t{n}.orig.pkl"), "rb"))
    a, r, _ = d["item"]
    raw = r["raw_output"] if isinstance(r["raw_output"], dict) else json.loads(r["raw_output"])
    from sqlalchemy import text
    from app.database import get_database_instance
    db = get_database_instance()
    corpus = a["_articles_corpus"]
    uris = [x["uri"] for x in corpus]
    full = {u: m or "" for u, m in db.facade._execute_with_rollback(
        text("select uri, raw_markdown from raw_articles where uri = any(:u)"), {"u": uris}).fetchall()}
    arts = []
    for i, x in enumerate(corpus, 1):
        arts.append({"n": int(x.get("number") or i), "title": x.get("title") or "", "uri": x["uri"],
                     "source": x.get("news_source") or x.get("source") or "",
                     "date": str(x.get("publication_date") or x.get("date") or "")[:10],
                     "summary": x.get("summary") or "", "text": full.get(x["uri"], "")})
    return a["topic"], raw, arts


def build_prompt(topic, arts):
    from app.services.report_style import CLINICAL_STYLE
    today = datetime.date.today()
    y0 = today.year
    blocks = []
    for x in arts:
        body = x["text"].strip() or x["summary"]
        cut = body[:ARTICLE_CHARS]
        blocks.append(f"=== ARTICLE [{x['n']}] ===\nTitle: {x['title']}\nSource: {x['source']} | Published: {x['date']}\n"
                      f"Text:\n{cut}" + ("\n[text cut here]" if len(body) > ARTICLE_CHARS else ""))
    return f"""You are a strategic foresight analyst writing one chapter of a quarterly report on "{topic}" for the
Director of AI Strategy at a scientific publisher. The reader wants to know what happened this quarter, what it means
for a publisher, what could follow, and what to decide. The reader will have the chapter checked against the articles.

TODAY IS {today.isoformat()}. Never name a deadline or decision point that has already passed.

You are given {len(arts)} articles in full below. Read them before writing. Work in this order.

STEP 1. DEVELOPMENTS. List what actually happened, as the articles report it. One entry per distinct development.
Include only as many as the articles support; do not pad. For each, copy one or more short passages word for word from
the article that reports it. A program will check that each passage is in that article exactly as you copied it, so
copy, do not paraphrase, and keep each passage to between 8 and 40 words.

STEP 2. READINGS. For each development say what it means for a scientific publisher, and say plainly what the
articles do NOT establish (for example: no reason was given, a figure covers one journal only, a deal is announced
and not yet in effect, a study is a preprint).

STEP 3. THE CHAPTER. Write the briefing, scenarios, recommendations, insights and next steps from the developments.
Every scenario, recommendation and next step must name the developments it rests on.

Return ONE JSON object and nothing else, in this shape:
{{
  "developments": [
    {{
      "id": "d1",
      "what": "<one or two sentences of fact, with [n] citations>",
      "when": "<YYYY-MM-DD, YYYY-MM, or 'not stated'>",
      "evidence": [{{"n": <article number>, "quote": "<exact passage copied from that article, 8-40 words>"}}],
      "reading": "<one or two sentences: what it means for a scientific publisher>",
      "not_shown": "<one sentence: what the articles do not establish>"
    }}
  ],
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
- developments: as many as the articles support, normally 8 to 16.
- topic_briefing.tensions: 3 or 4.
- scenarios: 10 to 14 in total. H1 is what is declining now, {y0}-{y0 + 7}. H2 is the transition, {y0 + 2}-{y0 + 12}.
  H3 is the possible future state, {y0 + 8}-{y0 + 15}. Write at least 3 of each. Write fewer in total if the
  developments do not support more.
- strategic_recommendations: exactly 3, one per horizon. key_insights: 4 or 5. next_steps: exactly 3. principles: exactly 3.

Rules for evidence:
- Cite with [1], [2] and so on, one bracket per article: "[4][9]", never "[4, 9]".
- Cite an article only for what that article says. Never attach a citation to a sentence about the future.
- Every [n] you write anywhere must be an article you quoted in a development.
- A scenario for {y0 + 8} onwards is a forecast. Say so by how you write it ("could", "would", "by the late 2030s").
  Do not present it as something the articles report.
- If the articles give no reason for something, say no reason was given. Do not supply one.
- Keep apart things the articles keep apart: legitimate AI-assisted work and fraud, an announcement and a result,
  one journal and a sector, a preprint and a reviewed finding.

Rules for actions (recommendations and next steps):
- Each must be something a scientific publisher can do within its own remit: editorial, commissioning, portfolio,
  licensing, research integrity, partnership or communication.
- Say what to decide and what it responds to. Do not name a number of journals, a number of titles, or a deadline,
  unless that number or date is in a passage you quoted. A program checks this.
- Do not recommend a control because it sounds prudent. Recommend it because a development shows the exposure.

Rules for figures:
- Only state a figure that appears in an article, with its citation in the same sentence.
- Copy the unit exactly. "1.4L" and "1.5 lakh" mean 140,000 and 150,000. "crore" is 10 million.
- When articles disagree on a figure, say so and give both.

Writing rules:
- Take a position. Lead with the finding, then explain. Put doubt in "not_shown" and "assumption", not inside titles.
- Use the plain word. No "unprecedented", "at scale", "weaponize", "existential", "seismic", "transformative", "paradigm".
- Do not open a sentence with Critically, Notably, Importantly or Crucially.
- No em dashes. No closing sentence that restates the point in grander words.
- Do not comment on the articles as articles ("the sources suggest"). Write about the world.
{CLINICAL_STYLE}

ARTICLES
{chr(10).join(blocks)}

Return ONLY the JSON object."""


# ------------------------------------------------------------------ checks (code only)

def norm(t):
    t = (t or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    t = t.replace("–", "-").replace("—", "-").replace(" ", " ")
    return re.sub(r"\s+", " ", t).strip().lower()


CITE = re.compile(r"\[(\d{1,3})\]")
SPELLED = r"(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|thirty|forty|fifty|sixty|hundred|hundreds|dozen|dozens)"
MONTH = r"(?:January|February|March|April|May|June|July|August|September|October|November|December)"
# Every figure the text states: money, percentages, quarters, years, plain numbers and multiples ("2.7x").
NUMBER = re.compile(r"(?:[$€£]\s?\d+(?:[.,]\d+)*(?:\s?(?:million|billion|trillion|mil|bil|bn|mn|[mbk])\b)?)|(?:\b\d+(?:\.\d+)?\s?%)|"
                    r"(?:\bQ[1-4]\s+20\d\d\b)|(?:\bFY\s?20\d\d\b)|(?:\b20\d\d-\d\d(?:-\d\d)?\b)|(?:\b20\d\d\b)|(?:\b\d{1,3}(?:[ \u202f\u00a0]\d{3})+\b)|(?:\b\d+(?:[.,]\d+)*x?\b)", re.I)
# A count written as a word ("three journals"). Checked in actions only: elsewhere it is usually the writer counting
# things the article lists by name. Not matched in compounds ("two-tier").
SPELLED_COUNT = re.compile(r"\b" + SPELLED + r"\b(?=\s+\w)", re.I)
WORDS = dict(zip("two three four five six seven eight nine ten eleven twelve fifteen twenty thirty forty fifty sixty".split(),
                 "2 3 4 5 6 7 8 9 10 11 12 15 20 30 40 50 60".split()))
DIGITS = {v: k for k, v in WORDS.items()}
COUNTED = (r"(?:journals?|titles?|papers?|articles?|books?|imprints?|portfolios?|editors?|reviewers?|staff|people|jobs|roles|"
           r"offices|sites|deals?|contracts?|agreements?|licen[cs]es?|grants?|drugs?|patents?|products?|pilots?|days|weeks|months|quarters|years)")
# A deadline written without a year or a digit: "by year-end", "within six months", "next quarter", "by March".
DEADLINE = re.compile(r"(?i)\b(?:by|before|within|until)\s+(?:the\s+)?(?:year[- ]end|(?:the\s+)?end of (?:the |this |next )?(?:year|quarter|month)|"
                      r"next (?:quarter|year|month)|(?:early|mid|late)[- ]20\d\d(?!s)|Q[1-4]\b|" + MONTH + r"\b|"
                      r"(?:\w+|\d+)\s+(?:days|weeks|months|quarters|years))|\bnext (?:quarter|year)\b")
HEDGE_IN_TITLE = re.compile(r"(?i)\b(hypothesis|to test|remains to be seen|may or may not|it is unclear)\b|\?")
# Technical terms that contain a word the severity list bans. Removed before the severity check, nowhere else.
TECHNICAL_TERMS = re.compile(r"(?i)\bsevere (?:asthma|disease|illness|infection|covid\S*|acute \w+|\w+ (?:disease|syndrome|disorder))\b|"
                             r"\bwave[- ]?function collapse\b|\bcollapse of the wave[- ]?function\b")
SCENARIO_TYPES = ("h1", "h2", "h3")
SENTIMENTS = ("Positive", "Negative", "Mixed", "Neutral")
REPORTED = (r"(?i)\b(said|says|reported|announced|found|according|published|launched|signed|retracted|worked|tested|"
            r"test whether|released|acquired|agreed|is funding|funded|estimated|recommended|rejected|converted|"
            r"described|offers|is offering|requires|plans?|planned|proposed|proposes|scheduled|is due|are due|set to|"
            r"expects?|expected to|ruled|removed|approved|filed|projected|forecasts?|claims?|claimed|warned|warns|urged|urges|"
            r"argued|argues|alleged|alleges)\b")


def severity(text):
    """The site's severity-word list, with curly quotes straightened (its quote exemption knows only straight double
    quotes) and a few technical terms removed first."""
    from app.services.report_style import find_severity_language
    t = (text or "").replace("“", '"').replace("”", '"')
    t = re.sub(r"[‘’']([^‘’']{3,60})[‘’'](?!\w)", r'"\1"', t)
    return find_severity_language(TECHNICAL_TERMS.sub(" ", t))


def has_token(tok, source):
    """True if the figure stands in the source as its own token: "18" is not found in "[18]", "118" or "1.18"."""
    t = norm(tok)
    if not t:
        return False
    forms = [t] + [x for x in (WORDS.get(t), DIGITS.get(t)) if x]        # "2" is also found as "two", and the reverse
    m = re.fullmatch(r"fy\s?(20\d\d)", t)                               # "FY2026" is also "fiscal year 2026" and "fiscal 2026"
    if m:
        forms += [f"fiscal year {m.group(1)}", f"fiscal {m.group(1)}", f"fy {m.group(1)}", f"fy{m.group(1)}", f"fy{m.group(1)[2:]}"]
    # A money figure may follow a country prefix ("US$806mil"); a bare number may not follow a letter or digit.
    behind = r"(?<![\d$€£.,])" if t[:1] in "$€£" else r"(?<![\w$€£.,])"
    return any(re.search(behind + re.escape(f) + r"(?![\w%]|[.,]\d)", source) for f in forms)


def figures_missing(text, source, *, future_years_ok=False, deadlines=False):
    """Figures (and, for actions, deadlines) stated in `text` that are not in `source`. `source` must be normalised
    with norm() and have its citation markers removed. "$100m" and "$100 million" count as the same figure, by the
    site's own normalisation (app/services/wiley_humanizer._figure_key)."""
    from app.services.wiley_humanizer import _FIGURE_RE, _figure_key
    have = {_figure_key(m.group(0)) for m in _FIGURE_RE.finditer(source or "")}
    this_year = datetime.date.today().year
    body = CITE.sub(" ", text or "")
    bad = []
    for tok in NUMBER.findall(body) + (SPELLED_COUNT.findall(body) if deadlines else []):
        t = tok.strip()
        if has_token(t, source):
            continue
        m = _FIGURE_RE.search(t)
        if m and _figure_key(m.group(0)) in have:
            continue
        if future_years_ok and re.fullmatch(r"20\d\d", t) and int(t) >= this_year:
            continue
        bad.append(t)
    if deadlines:
        bad += [m.group(0) for m in DEADLINE.finditer(body) if norm(m.group(0)) not in source]
        # In an action, a count of things ("12 journals") or a dated deadline ("by 2027") must stand in the source as
        # that phrase. The number alone turning up somewhere in the articles proves nothing.
        for m in re.finditer(r"(?i)(?<!\bin )(?<!\bof )\b(\d[\d,.]*|" + SPELLED + r")\s+(?:of\s+(?:the|its|their)\s+)?(" + COUNTED + r")\b", body):   # "1 in 435 papers" is a rate, checked as a figure
            num, noun = norm(m.group(1)), norm(m.group(2))
            forms = [num] + [x for x in (WORDS.get(num), DIGITS.get(num)) if x]
            if not any(re.search(r"(?<![\w.,])" + re.escape(f) + r"\s+(?:\w+\s+){0,2}" + re.escape(noun), source) for f in forms):
                bad.append(m.group(0))
        for m in re.finditer(r"(?i)\b(?:by|before|until|within)\s+(?:the end of\s+)?(?:Q[1-4]\s+)?(?:" + MONTH + r"\s+)?20\d\d\b", body):
            if norm(m.group(0)) not in source:
                bad.append(m.group(0))
    return sorted(set(bad))


def source_text(arts_by_n, ns):
    return CITE.sub(" ", " ".join(arts_by_n.get(n, "") for n in sorted(ns)))


def evidence_ns(d):
    """Article numbers of a development's evidence rows, skipping malformed rows."""
    out = set()
    for e in d.get("evidence") or []:
        try:
            out.add(int(e.get("n")))
        except (TypeError, ValueError):
            pass
    return out


def forecast_with_citation(text, source=""):
    """Sentences that look ahead and carry a citation. A citation after the full stop belongs to that sentence.
    Left alone: a sentence that reports a statement, a plan or a scheduled event, and a sentence whose look-ahead is
    the cited article's own wording ("may downgrade" stands in the article)."""
    out = []
    for x in re.split(r"(?<=[.!?])\s+(?!\[\d)", (text or "").strip()):
        if not CITE.search(x):
            continue
        looks_ahead = re.search(r"\b(?:will|would|could|might|Will|Would|Could|Might)\b|\bmay\b|(?i:\bby (?:the )?(?:late |early |mid-)?20[3-4]\d)", x)
        if not looks_ahead or re.search(REPORTED, x):
            continue
        if re.search(r"(?i)\b(?:from|in|on|by|until)\s+" + MONTH + r"\s+20\d\d", x):   # an announced date
            continue
        own = re.findall(r"(?i)\b(?:will|would|could|might|may)\s+(?:not\s+)?\w+", x)
        if own and all(norm(o) in source for o in own):
            continue
        out.append(x)
    return out


def check(chapter, arts, pruned=False):
    """`pruned`: the chapter has had held sentences deleted by prune.py, so the counts may be below the writer's
    quota. The minimums in prune.MINIMUMS apply instead, and prune.py reports them."""
    body_by_n = {x["n"]: norm(x["text"]) for x in arts}
    full_by_n = {x["n"]: norm(x["title"] + "\n" + x["text"]) for x in arts}
    out = {"developments": [], "items": [], "summary": {}}
    passed_dev, quoted_ns, seen_ids = {}, set(), set()
    for d in chapter.get("developments") or []:
        rows, ok_ns = [], set()
        for e in d.get("evidence") or []:
            try:
                n = int(e.get("n"))
            except (TypeError, ValueError, AttributeError):
                rows.append({"n": None, "ok": False, "why": "no article number"}); continue
            q = norm(e.get("quote"))
            words = len(q.split())
            if n not in body_by_n:
                rows.append({"n": n, "ok": False, "why": "no such article"})
            elif not q or q not in body_by_n[n]:      # the article's text, not its headline
                rows.append({"n": n, "ok": False, "why": "passage is not in the article's text as copied", "quote": (e.get("quote") or "")[:160]})
            elif words < 8:
                rows.append({"n": n, "ok": False, "why": f"passage too short to prove anything ({words} words, at least 8)"})
            else:
                rows.append({"n": n, "ok": True}); ok_ns.add(n)
        problems = []
        cited = {int(x) for k in ("what", "reading", "not_shown") for x in CITE.findall(str(d.get(k) or ""))}
        if d.get("id") in seen_ids:
            problems.append("an earlier development has the same id")
        seen_ids.add(d.get("id"))
        if not ok_ns:
            problems.append("no passage verified")
        if cited - ok_ns:
            problems.append("cites articles with no verified passage: " + ", ".join(map(str, sorted(cited - ok_ns))))
        for k in ("what", "reading", "not_shown"):
            if not str(d.get(k) or "").strip():
                problems.append("empty " + k)
        bad = figures_missing(str(d.get("what") or "") + " " + str(d.get("reading") or ""), source_text(full_by_n, ok_ns))
        if bad:
            problems.append("figures not in its articles: " + ", ".join(bad))
        ok = not problems
        if ok:
            passed_dev[d.get("id")] = ok_ns
            quoted_ns |= ok_ns
        out["developments"].append({"id": d.get("id"), "ok": ok, "problems": problems, "evidence": rows})

    def item(kind, ident, fields, rests_on=None, action=False, title=None, forecast=False):
        problems = []
        body = " ".join(str(v or "") for v in fields)
        cites = {int(x) for x in CITE.findall(body)}
        if rests_on is not None:
            missing = [x for x in rests_on if x not in passed_dev]
            if not rests_on:
                problems.append("names no development")
            if missing:
                problems.append("rests on a development that is missing or failed: " + ", ".join(map(str, missing)))
            allowed = set().union(*[passed_dev.get(x, set()) for x in rests_on]) if rests_on else set()
            if cites - allowed:
                problems.append("cites articles outside the developments it rests on: " + ", ".join(map(str, sorted(cites - allowed))))
            ns = allowed
        else:
            if cites - quoted_ns:
                problems.append("cites articles never quoted in a development: " + ", ".join(map(str, sorted(cites - quoted_ns))))
            ns = cites & quoted_ns
        if re.search(r"\[\d+\s*,\s*\d+", body):
            problems.append("grouped citation")
        sev = severity(body + " " + (title or ""))
        if sev:
            problems.append("severity words: " + ", ".join(sev))
        if title and HEDGE_IN_TITLE.search(title):
            problems.append("hedge or question in the title")
        bad = figures_missing(body + " " + (title or ""), source_text(full_by_n, ns), future_years_ok=forecast, deadlines=action)
        if bad:
            problems.append(("figures or deadlines" if action else "figures") + " not in the articles behind this item: " + ", ".join(bad))
        if forecast:
            fut = [x for f in fields for x in forecast_with_citation(str(f or ""), source_text(full_by_n, {int(c) for c in CITE.findall(str(f or ""))}))]
            if fut:
                problems.append("a forecast sentence carries a citation: " + fut[0][:140])
        out["items"].append({"kind": kind, "id": ident, "ok": not problems, "problems": problems})

    b = chapter.get("topic_briefing") or {}
    item("briefing", "headline+lede+view", [b.get("headline"), b.get("lede"), b.get("intelligence_view")])
    for i, t in enumerate(b.get("tensions") or []):
        item("tension", i, [t.get("name"), t.get("body")])
    for i, s in enumerate(chapter.get("scenarios") or []):
        item("scenario", i, [s.get("description"), s.get("assumption")], rests_on=s.get("rests_on") or [], title=s.get("title"), forecast=True)
        extra = []
        if s.get("type") not in SCENARIO_TYPES: extra.append("unknown horizon type")
        if not re.fullmatch(r"20\d\d\s?[-–]\s?20\d\d", str(s.get("timeframe") or "")): extra.append("timeframe is not year-year")
        if s.get("sentiment") not in SENTIMENTS: extra.append("unknown sentiment")
        if extra:
            out["items"][-1]["problems"] += extra; out["items"][-1]["ok"] = False
    for i, r in enumerate(chapter.get("strategic_recommendations") or []):
        item("recommendation", i, [r.get("headline"), r.get("rationale")], rests_on=r.get("rests_on") or [], action=True)
        if r.get("horizon") not in ("0-6 months", "6-18 months", "18+ months"):
            out["items"][-1]["problems"].append("unknown horizon"); out["items"][-1]["ok"] = False
    for i, k in enumerate(chapter.get("key_insights") or []):
        item("insight", i, [k])
        if len(str(k)) > 228:
            out["items"][-1]["problems"].append(f"{len(str(k))} characters, slide limit 228"); out["items"][-1]["ok"] = False
    for i, s in enumerate(chapter.get("next_steps") or []):
        item("next_step", i, [s.get("action")], rests_on=s.get("rests_on") or [], action=True)
        cat = str(s.get("category") or "")
        if not re.fullmatch(r"[A-Z&][A-Z& -]{1,30}", cat) or len(cat.split()) > 3:
            out["items"][-1]["problems"].append("category is not a 1-3 word capitals tag"); out["items"][-1]["ok"] = False
    for i, p in enumerate((chapter.get("executive_decision_framework") or {}).get("principles") or []):
        item("principle", i, [p.get("headline"), p.get("body")], action=True)

    # Formula openings: the 26 Nov rewrite began all six actions "Wiley should decide", because the prompt said to.
    openings = {}
    for kind, rows, key in (("recommendation", chapter.get("strategic_recommendations") or [], "rationale"),
                            ("next_step", chapter.get("next_steps") or [], "action")):
        for i, row in enumerate(rows):
            first = " ".join(re.sub(r"[^\w\s']", "", str(row.get(key) or "")).lower().split()[:3])
            openings.setdefault(first, []).append((kind, i))
    for first, where in openings.items():
        if first and len(where) > 1:
            for kind, i in where:
                for x in out["items"]:
                    if x["kind"] == kind and x["id"] == i:
                        x["ok"] = False
                        x["problems"].append(f"{len(where)} actions open with the same words: '{first}'")

    sc = chapter.get("scenarios") or []
    counts = {"developments": len(chapter.get("developments") or []), "developments_passed": len(passed_dev),
              "passages": sum(len(d["evidence"]) for d in out["developments"]),
              "passages_verified": sum(1 for d in out["developments"] for e in d["evidence"] if e["ok"]),
              "articles_quoted": len(quoted_ns), "scenarios": len(sc),
              "h1": sum(1 for s in sc if s.get("type") == "h1"), "h2": sum(1 for s in sc if s.get("type") == "h2"),
              "h3": sum(1 for s in sc if s.get("type") == "h3"),
              "recommendations": len(chapter.get("strategic_recommendations") or []),
              "next_steps": len(chapter.get("next_steps") or []), "key_insights": len(chapter.get("key_insights") or []),
              "items": len(out["items"]), "items_failed": sum(1 for x in out["items"] if not x["ok"])}
    structure = []
    for k in ("topic_briefing", "scenarios", "strategic_recommendations", "key_insights", "next_steps", "executive_decision_framework"):
        if not chapter.get(k): structure.append("missing " + k)
    if pruned:
        if not 2 <= counts["recommendations"] <= 3: structure.append("fewer than 2 recommendations are left")
        if not 2 <= counts["next_steps"] <= 3: structure.append("fewer than 2 next steps are left")
        if min(counts["h1"], counts["h2"], counts["h3"]) < 1 or counts["scenarios"] < 6: structure.append("fewer than 6 scenarios, or a horizon with none")
    else:
        if counts["recommendations"] != 3: structure.append("recommendations is not 3")
        if counts["next_steps"] != 3: structure.append("next_steps is not 3")
        if min(counts["h1"], counts["h2"], counts["h3"]) < 3: structure.append("a horizon has fewer than 3 scenarios")
    if counts["developments_passed"] < 6: structure.append("fewer than 6 developments passed")
    out["summary"] = {**counts, "structure_problems": structure}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("n", type=int)
    ap.add_argument("--model", default="claude-opus-5-5")
    ap.add_argument("--cap-usd", type=float, default=2.50)
    ap.add_argument("--dry-run", action="store_true", help="build the prompt and price it; no model call")
    ap.add_argument("--check-only", action="store_true", help="re-run the checks on the saved chapter; no model call")
    a = ap.parse_args()
    out_dir = os.path.join(HERE, "out", f"t{a.n}")
    os.makedirs(out_dir, exist_ok=True)
    topic, old_raw, arts = load_inputs(a.n)

    if not a.check_only:
        prompt = build_prompt(topic, arts)
        open(os.path.join(out_dir, "prompt.txt"), "w", encoding="utf8").write(prompt)
        import litellm
        from app.ai_models import resolve_litellm_call_params
        params = resolve_litellm_call_params(a.model)
        try:
            tokens_in = litellm.token_counter(model=params.get("model"), text=prompt)
        except Exception:
            tokens_in = len(prompt) // 3
        tokens_in_high = max(tokens_in, len(prompt) // 3)
        p_in, p_out = PRICE[a.model]
        worst = tokens_in_high * p_in / 1e6 + MAX_OUTPUT * p_out / 1e6
        print(json.dumps({"topic": topic, "articles": len(arts), "with_text": sum(1 for x in arts if x["text"].strip()),
                          "prompt_chars": len(prompt), "input_tokens_counted": tokens_in, "input_tokens_high": tokens_in_high,
                          "model": a.model, "resolved": params.get("model"), "worst_case_usd": round(worst, 2),
                          "cap_usd": a.cap_usd}))
        if worst > a.cap_usd:
            raise SystemExit(f"worst case ${worst:.2f} is over the cap ${a.cap_usd:.2f}; nothing was sent")
        if a.dry_run:
            return
        raise SystemExit("the one-call writer is superseded by steps.py (two steps, shared spend limits); nothing was sent")
        t0 = time.time()
        resp = litellm.completion(messages=[{"role": "user", "content": prompt}], max_tokens=MAX_OUTPUT,
                                  timeout=1500, **params)
        reply = str(resp.choices[0].message.content or "")
        open(os.path.join(out_dir, "reply.txt"), "w", encoding="utf8").write(reply)
        u = resp.usage
        cost = float(litellm.completion_cost(completion_response=resp) or 0) or (u.prompt_tokens * p_in + u.completion_tokens * p_out) / 1e6
        row = {"at": datetime.datetime.now().isoformat(timespec="seconds"), "topic": a.n, "step": "chapter", "model": params.get("model"),
               "answered": getattr(resp, "model", None), "in": u.prompt_tokens, "out": u.completion_tokens,
               "cost_usd": round(cost, 4), "seconds": round(time.time() - t0, 1),
               "finish_reason": resp.choices[0].finish_reason}
        open(os.path.join(HERE, "out", "spend.jsonl"), "a").write(json.dumps(row) + "\n")
        print(json.dumps(row))
        from app.services.topic_report_service import _parse_horizons_reply
        chapter = _parse_horizons_reply(reply)
        json.dump(chapter, open(os.path.join(out_dir, "chapter.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    else:
        chapter = json.load(open(os.path.join(out_dir, "chapter.json"), encoding="utf8"))

    result = check(chapter, arts)
    json.dump(result, open(os.path.join(out_dir, "checks.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
    print(json.dumps(result["summary"], indent=1))
    for d in result["developments"]:
        if not d["ok"]:
            print("DEVELOPMENT FAILED", d["id"], d["problems"], [e for e in d["evidence"] if not e["ok"]])
    for x in result["items"]:
        if not x["ok"]:
            print("ITEM FAILED", x["kind"], x["id"], x["problems"])


if __name__ == "__main__":
    main()
