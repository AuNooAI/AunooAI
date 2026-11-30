"""The executive brief: one answer to one question, ten developments of the quarter, a comparison of publishers' AI
arrangements and a look back at Q3, built from the five topics' checked developments.

    brief.py freeze <dir>       free: copy every input the brief reads into <dir>, with checksums
    brief.py stories <n>        paid: a model groups topic n's developments into stories and tags them
    brief.py pick               free: code scores the stories, picks ten, checks the three gaps Wiley named
    brief.py deals              paid: a model points at products, partnerships, licences and pilots; code keeps what is there word for word
    brief.py write              paid: per story a title, reading, forecast, one dated event, its likelihood with a reason, its impact, a decision
    brief.py page1              paid: one answer to the central question from evidence across the brief, Wiley's own position, a decision
    brief.py lookback           paid: each chosen Q3 item split into its claims; code keeps claims and evidence that are there word for word
    brief.py build              free: assembles brief.json from the inputs, the saved replies and the editor's decisions
    brief.py flags              free: review.html, every sentence the reasoning check flagged, with the evidence and the reason
    brief.py decide <flag|all> approve|revise|drop --by NAME [--text "..."]     the editor's decision on a flag
    brief.py recheck            paid, small: checks items whose text or evidence changed since they were checked
    add --dry-run to a paid command to price it without sending

Folders. Q4GEN_INPUTS is where the topics' files are read from (default out/). Q4GEN_BRIEF_OUT is where this brief
is written (default out/brief). run_brief.py sets both.

What is copied and what is written. The facts on each story page are a development's own summary (`what`), copied
whole by code with its citations, and that development's `not_shown`. The comparison table and the Q3 look-back
print only phrases that code found word for word in a development or in the Q3 report. A model writes the judgment:
page one, and per story a title, reading, forecast, event, reason, impact and decision. Nothing a model writes
carries a citation; code adds source numbers from the development ids the model names.

The reasoning check does not edit anything. It flags sentences; an editor approves or revises the consequential
ones; the final export is refused while one is open or while anything differs from what was checked.

Ids. A development is "t5:d7" (topic 5, development d7). A story is "t5.s3". Article numbers restart at 1 in every
topic, so the brief has its own numbering and its own reference list.
"""
import argparse, collections, datetime, functools, hashlib, json, os, re, sys

import paths  # noqa: E402
HERE = paths.HERE
import steps as S, chapter as C  # noqa: E402
from textutil import sentences, replace_sentence  # noqa: E402

IN = os.environ.get("Q4GEN_INPUTS") or paths.DATA            # the topics' files; a frozen copy for a clean run
OUT = os.environ.get("Q4GEN_BRIEF_OUT") or os.path.join(paths.DATA, "brief")
# What differs between clients and quarters is in one file: <inputs>/client.json, or client_default.json beside this code
# (the Wiley Q4 2026 values; Quantum, topic 4, is out of that report by Oliver's decision of 27 Nov 2026).
CLIENT_FILE = os.path.join(IN, "client.json") if os.path.exists(os.path.join(IN, "client.json")) else os.path.join(HERE, "client_default.json")
CFG = json.load(open(CLIENT_FILE, encoding="utf8"))
CLIENT, KIND = CFG["client"], CFG["client_kind"]
TOPICS = tuple(CFG["topics"])
QUESTION = CFG["question"]
WATCH_BY = CFG["watch_by"]               # a thing to watch must be checkable before the next report
GAPS = CFG["gaps"]                       # the gaps the client's reviewer named; the brief must carry each one for which a story exists
OTHER = CFG["other"]
_names = lambda xs: "|".join(re.escape(x) for x in xs)
WILEY = re.compile(r"\b" + re.escape(CLIENT) + r"\b")                 # the client, whoever it is; the name is from the first client
PEERS = re.compile(r"\b(" + _names(CFG["peers"]) + r")\b")
AI_CO = re.compile(r"\b(" + _names(CFG["ai_companies"]) + r")\b")
OTHER_NAMED = re.compile(r"\b(?:" + _names(CFG["other_named"]) + r")\b")
COMMERCIAL = re.compile(r"(?i)\b(launch\w*|licens\w+|acqui\w+|partnership|revenue|subscription|product|platform|service|pricing|deal|spin[- ]?off|invest\w+)\b")
DETECTION = re.compile(r"(?i)\b(?:AI|LLM|machine)[- ]?(?:generated[- ]?(?:text|content|writing)\s+)?detect\w*|\bdetect\w*\s+(?:of\s+)?(?:AI|LLM)[- ]?(?:generated|written|authored)?\b|"
                       r"\bAI[- ]submission detection\b|\bdetection tools?\b|\bAI detectors?\b")
REJECTED = re.compile(r"(?i)\btwo[- ]tier(?:ed)?\b|\btiered (?:publishing|journals?|brands?)\b|\bpremium human[- ]verified\b|\bdual[- ]track\b")
PAY = re.compile(r"(?i)\b(article processing charges?|APCs?|publication (?:costs?|fees?)|author fees?|subscription|read-and-publish|transformative agreement|"
                 r"indexing|MEDLINE|PubMed Central|Web of Science|delist\w*)\b")
MODAL = re.compile(r"\b(?:could|would|might)\b|\bmay\b")           # "May 2027" does not count
FAMILIES = {"allegation": r"\b(alleged|allegedly|suspected|accused)\b", "proposal": r"\b(proposed|proposal|draft|planned|plans to)\b",
            "estimate": r"\b(estimate|estimated|estimates|approximately|roughly|up to|as much as)\b",
            "unreviewed": r"\b(preprint|not peer-reviewed|not yet peer reviewed)\b"}
LIMITS = {"title": 10, "reading": 40, "forecast": 35, "event": 25, "why": 30, "impact": 30, "action": 22,       # words, per story
          "answer": 70, "point": 30, "wiley": 40, "decision": 30, "first_step": 25}                             # words, page one
REPORTED_CHARS = 950                    # what one page holds beside the limits; fewer developments are shown, never part of one

path = lambda f: os.path.join(OUT, f)
load = lambda f, d=None: json.load(open(path(f), encoding="utf8")) if os.path.exists(path(f)) else d


def save(f, obj):
    os.makedirs(OUT, exist_ok=True)
    json.dump(obj, open(path(f), "w", encoding="utf8"), indent=1, ensure_ascii=False)


@functools.lru_cache(maxsize=None)
def background(chapters=False):
    """Dated primary sources from outside the news collection (a filing, an official letter, an earlier announcement),
    listed in <inputs>/background/sources.json with the passages to quote. A passage is used only if it is in the saved
    text of the source word for word. "relayed" marks a source whose page could not be downloaded here, so the saved
    text is only the passages a fetch tool returned: the brief says so beside it."""
    d = os.path.join(IN, "background")
    if not os.path.exists(os.path.join(d, "sources.json")):
        return ()
    out = []
    for k, s in enumerate(json.load(open(os.path.join(d, "sources.json"), encoding="utf8")), 1):
        if s.get("chapters_only") and not chapters:
            continue                      # added after the brief was signed off: used for the chapters only until the next full run
        text = C.norm(open(os.path.join(d, s["file"]), encoding="utf8").read())
        quotes = [q for q in s["quotes"] if C.norm(q) in text]
        if not quotes:
            continue
        what = f"{s['label']} (dated {s['date']}): " + " ".join(f'"{q}"' for q in quotes) + f" [{k}]"
        out.append({"n": k, "src": s, "dev": {"id": s["id"], "what": what, "when": s["date"], "evidence": [{"n": k, "quote": q} for q in quotes],
                                              "not_shown": s["not_shown"] + (" " + (s.get("relayed_note") or FETCH_NOTE) if s.get("relayed") else "")}})
    return tuple(out)


@functools.lru_cache(maxsize=None)
def topic_data(n):
    if n == 0:                            # topic 0 is the background list
        return ({"developments": [b["dev"] for b in background()]},
                {b["n"]: {"n": b["n"], "title": b["src"]["title"], "source": b["src"]["source"], "date": b["src"]["date"], "uri": b["src"]["uri"]} for b in background()})
    d = os.path.join(IN, f"t{n}")
    ch = json.load(open(os.path.join(d, "chapter.json"), encoding="utf8"))
    corpus = {x["n"]: x for x in json.load(open(os.path.join(d, "corpus.json"), encoding="utf8"))}
    return ch, corpus


def domain(uri):
    m = re.match(r"https?://(?:www\.)?([^/]+)", uri or "")
    return m.group(1) if m else ""


# ------------------------------------------------------------------ stories

def stories_prompt(n, devs):
    tags = "\n".join(f'- "{k}": {v}' for k, v in {**GAPS, **OTHER}.items())
    rows = [{"id": d["id"], "what": d["what"], "when": d.get("when"), "not_shown": d.get("not_shown")} for d in devs]
    return f"""You are sorting the verified developments of one quarter on "{C.topic_name(n)}" for a short executive
brief to a {KIND}. The brief is built around one question: {QUESTION}

Group the developments below into stories. A story is one event or one decision that a publisher's strategy lead
would want on a single page: one to three developments that report the same thing. Do not merge different events
because they share a theme. Leave out developments that are minor, local or only loosely about publishing.

Return the 8 stories that matter most to a {KIND}, fewer if there are fewer. Return ONE JSON object
and nothing else:
{{"stories": [{{"name": "<what happened, at most 8 words, no adjectives>", "developments": ["d7", "d45"],
              "tags": ["<one or more of the tags below>"], "why": "<at most 25 words: why a publisher would act on it>"}}]}}

Tags (use every tag that fits, and only these):
{tags}

Rules:
- Use only development ids from the list. A development belongs to at most one story.
- The tags describe what the developments report. Do not tag a story with something its developments do not say.
- Do not add facts.

DEVELOPMENTS
{json.dumps(rows, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def _reword(text, d, where):
    """An editor's rewording of one sentence. Stops when the sentence is there twice or only inside a longer one."""
    new = replace_sentence(text, d["sentence"], d["text"].strip())
    if new is None:
        raise SystemExit(f"{where}: the sentence an editor reworded is not there exactly once as a whole sentence, so nothing was replaced: {d['sentence'][:100]}")
    return new


def clean_stories(n, raw, devs):
    ids, used, out = {d["id"] for d in devs}, set(), []
    for s in raw:
        if not isinstance(s, dict):
            continue
        ds = [d for d in (s.get("developments") or []) if d in ids and d not in used][:3]
        tags = [t for t in (s.get("tags") or []) if t in GAPS or t in OTHER]
        if not ds or not str(s.get("name") or "").strip():
            continue
        used |= set(ds)
        out.append({"id": f"t{n}.s{len(out) + 1}", "topic": n, "name": str(s["name"]).strip(), "developments": [f"t{n}:{d}" for d in ds],
                    "tags": tags, "why": str(s.get("why") or "").strip()})
    return out


def fake_stories(n, devs):
    """A stand-in for testing the free steps without a model call: one story per development that names a publisher."""
    raw = [{"name": " ".join(d["what"].split()[:7]), "developments": [d["id"]],
            "tags": (["commercial"] if COMMERCIAL.search(d["what"]) else []) + ["integrity"], "why": "stand-in"}
           for d in devs if WILEY.search(d["what"]) or PEERS.search(d["what"])][:8]
    return clean_stories(n, raw or [{"name": " ".join(devs[0]["what"].split()[:7]), "developments": [devs[0]["id"]], "tags": ["rules"], "why": "stand-in"}], devs)


# ------------------------------------------------------------------ pick

def all_devs():
    out = {}
    for n in TOPICS:
        ch, corpus = topic_data(n)
        for d in ch["developments"]:
            arts = sorted(C.evidence_ns(d))
            out[f"t{n}:{d['id']}"] = {"topic": n, "dev": d, "articles": [corpus[a] for a in arts if a in corpus]}
        for d in load(f"recovered_t{n}.json", []):      # facts a second reading recovered from articles already read (brief.py recover)
            out[f"t{n}:{d['id']}"] = {"topic": n, "dev": d, "articles": [corpus[a] for a in sorted(C.evidence_ns(d)) if a in corpus], "recovered": True}
    rows = topic_data(0)[1]
    for b in background():
        out[f"t0:{b['dev']['id']}"] = {"topic": 0, "dev": b["dev"], "articles": [rows[b["n"]]], "background": True, "attach": b["src"]["attach"],
                                       "in_quarter": bool(b["src"].get("in_quarter"))}
    return out


def score(story, devs):
    text = " ".join(devs[r]["dev"]["what"] for r in story["developments"])
    outlets = {domain(a["uri"]) for r in story["developments"] for a in devs[r]["articles"]}
    parts = {f"names {CLIENT}": 3 if WILEY.search(text) else 0, "names a peer publisher": 2 if PEERS.search(text) else 0,
             f"one of the three gaps {CLIENT} named": 2 if any(t in GAPS for t in story["tags"]) else 0,
             "changes the rules or the payment terms publishers work under": 2 if any(t in ("rules", "access") for t in story["tags"]) else 0,
             "is about what publishers are paid (fees, subscriptions, indexing)": 2 if PAY.search(text) else 0,
             "news outlets, up to 3": min(len(outlets), 3)}
    return sum(parts.values()), parts


COMMON = {"The", "This", "That", "These", "Its", "It", "In", "On", "A", "An", "And", "But", "For", "Of", "By", "As", "At", "One", "Two", "Other", "After",
          "AI", "US", "U.S", "LLM", "LLMs", "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November",
          "December", "Wiley", "Elsevier", "Springer", "Nature", "OpenAI", "Google", "Anthropic", "NIH", "NSF", "Science"}


def marks(text):
    """The names and figures that identify an event: capitalised words that are not everyday or sector-wide, and numbers of 3+ digits."""
    text = C.CITE.sub(" ", text)
    names = {w for w in re.findall(r"\b[A-Z][A-Za-z]{2,}\b", text) if w not in COMMON}
    return names | set(re.findall(r"\b\d[\d,.]{2,}\b", text))


GENERIC = {"University", "Press", "Group", "Department", "Human", "Scientific", "Research", "National", "Institute", "Journal", "Advisory", "Energy"}


def same_event(a, b):
    """Measured on the 33 real stories of 27 Nov: the three tellings of OpenAI's mathematics release share a figure (722,
    372, 377) or four names; unrelated stories share only everyday words or a year. Two stories from one article with no
    name or figure in common are different events."""
    shared = set(a["marks"]) & set(b["marks"])
    figures = {m for m in shared if m[0].isdigit() and not re.fullmatch(r"(19|20)\d\d", m)}
    names = {m for m in shared if not m[0].isdigit() and m not in GENERIC}
    return bool(figures and len(figures) + len(names) >= 2) or len(names) >= 4 or bool(set(a["uris"]) & set(b["uris"]) and (figures or names))


def pick():
    devs = all_devs()
    cands = []
    for n in TOPICS:
        cands += load(f"stories_t{n}.json", [])
    if not cands:
        raise SystemExit("no stories yet; run `brief.py stories <n>` for each topic")
    for s in cands:
        s["score"], s["score_parts"] = score(s, devs)
        s["when"] = max((str(devs[r]["dev"].get("when") or "") for r in s["developments"]), default="")
        s["uris"] = sorted({a["uri"] for r in s["developments"] for a in devs[r]["articles"]})
    cands.sort(key=lambda s: (-s["score"], s["when"]), reverse=False)
    cands.sort(key=lambda s: (s["score"], s["when"] if re.match(r"20\d\d", s["when"]) else ""), reverse=True)
    kept, seen = [], set()
    for s in cands:
        s["marks"] = marks(" ".join(devs[r]["dev"]["what"] for r in s["developments"]))
    for s in cands:                       # the same event told twice is one story: the higher score stays. Same event = a shared
        s["duplicate_of"] = next((k["id"] for k in kept if same_event(k, s)), None)
        if not s["duplicate_of"]:
            kept.append(s)
    chosen, per = [], collections.Counter()
    for s in kept:
        if len(chosen) < 10 and per[s["topic"]] < 4:
            chosen.append(s); per[s["topic"]] += 1

    def swap_in(s):                       # replace the weakest pick that is not the only one of its topic or of a gap
        for w in sorted(chosen, key=lambda x: x["score"]):
            only_topic = per[w["topic"]] == 1 and w["topic"] != s["topic"]
            only_gap = any(t in GAPS and sum(1 for c in chosen if t in c["tags"]) == 1 for t in w["tags"])
            if not only_topic and not only_gap and w is not s:
                chosen.remove(w); per[w["topic"]] -= 1
                chosen.append(s); per[s["topic"]] += 1
                return True
        return False
    for n in TOPICS:                      # every topic of the report is on at least one page
        if not per[n]:
            best = next((s for s in kept if s["topic"] == n), None)
            if best: swap_in(best) if len(chosen) >= 10 else (chosen.append(best), per.update([n]))
    coverage = {}
    for g in GAPS:                        # the three gaps Wiley named
        have = [s for s in kept if g in s["tags"]]
        if have and not any(g in s["tags"] for s in chosen):
            swap_in(have[0]) if len(chosen) >= 10 else chosen.append(have[0])
        coverage[g] = {"stories_found": len(have), "on_the_brief": [s["id"] for s in chosen if g in s["tags"]]}
    chosen.sort(key=lambda s: (s["score"], s["when"]), reverse=True)
    for s in cands:
        s["marks"] = sorted(s["marks"])
    save("candidates.json", [{k: s[k] for k in ("id", "topic", "name", "tags", "why", "score", "score_parts", "when", "developments", "duplicate_of")} for s in cands])
    manual = load("pick.json") or {}
    if manual.get("by") == "oliver":
        ids = manual["stories"]
        chosen = [s for i in ids for s in cands if s["id"] == i]
    else:
        save("pick.json", {"by": "code", "stories": [s["id"] for s in chosen],
                           "note": "to choose by hand: set by to oliver and list ten story ids from candidates.json"})
    save("picked.json", {"stories": chosen, "coverage": coverage})
    print(json.dumps({"candidates": len(cands), "duplicates_across_topics": sum(1 for s in cands if s["duplicate_of"]), "picked": len(chosen),
                      "per_topic": dict(collections.Counter(s["topic"] for s in chosen)), "gaps": coverage}, indent=1))
    for s in chosen:
        print(f"  {s['score']:>2}  {s['id']:<8} {s['name']}  {s['tags']}")
    for g, c in coverage.items():
        if c["stories_found"] and not c["on_the_brief"]:
            raise SystemExit(f"coverage check failed: stories exist for '{g}' and none is on the brief")


def missed():
    """Free. Articles of the quarter we hold but did not read, whose headline has a commercial-role word and names a
    publisher. If this list is long, thin coverage of commercial roles comes from what we read, not from the news."""
    total, rows = 0, []
    for n in TOPICS:
        p = os.path.join(IN, f"t{n}", "corpus_left_out.json")
        for x in json.load(open(p, encoding="utf8")) if os.path.exists(p) else []:
            t = x.get("title") or ""
            if COMMERCIAL.search(t) and (WILEY.search(t) or PEERS.search(t) or re.search(r"(?i)\bpublisher", t)):
                total += 1; rows.append({"topic": n, "date": x.get("date"), "title": t[:140], "why_not_read": x.get("why")})
    rows.sort(key=lambda r: str(r["date"]), reverse=True)
    save("missed_commercial.json", rows)
    print(json.dumps({"unread_headlines_on_a_publishers_commercial_move": total, "by_topic": dict(collections.Counter(r["topic"] for r in rows))}))
    for r in rows[:25]:
        print("  ", r["topic"], r["date"], "|", r["title"], "|", r["why_not_read"])


# ------------------------------------------------------------------ frozen inputs

def ev_text(d):
    """A development as evidence: its summary, quoted passages and limits, and its date. The writer is shown the date,
    so the reasoning check must see it too (without it the check flagged every "began in October" as unsupported)."""
    when = str(d.get("when") or "").strip()
    return __import__("gate").dev_text(d) + (f" Dated: {when}." if when else "")


def q3(n):
    """Last quarter's items and the date of that report: from the frozen copy when there is one."""
    p = os.path.join(IN, f"t{n}", "q3_items.json")
    if os.path.exists(p):
        d = json.load(open(p, encoding="utf8"))
        return d["items"], d["date"]
    return S.q3_items(n)


def freeze(dest):
    """Copy everything the brief reads into `dest`, with a checksum of each file. A run with Q4GEN_INPUTS=<dest> then
    reads nothing else: not the working folders, not the database."""
    import shutil
    files = ("chapter.json", "corpus.json", "lookback.json", "outliers.json", "outliers_checks.json", "corpus_left_out.json")
    manifest = {}
    for n in TOPICS:
        os.makedirs(os.path.join(dest, f"t{n}"), exist_ok=True)
        for f in files:
            src = os.path.join(paths.DATA, f"t{n}", f)
            if os.path.exists(src):
                shutil.copy(src, os.path.join(dest, f"t{n}", f))
        items, date = S.q3_items(n)
        json.dump({"items": items, "date": date}, open(os.path.join(dest, f"t{n}", "q3_items.json"), "w", encoding="utf8"), indent=1, ensure_ascii=False)
        for f in sorted(os.listdir(os.path.join(dest, f"t{n}"))):
            manifest[f"t{n}/{f}"] = hashlib.sha256(open(os.path.join(dest, f"t{n}", f), "rb").read()).hexdigest()
    json.dump({"frozen": datetime.datetime.now().isoformat(timespec="seconds"), "files": manifest}, open(os.path.join(dest, "manifest.json"), "w"), indent=1)
    print(json.dumps({"frozen_to": dest, "files": len(manifest)}))


def cutoff():
    """The reporting cutoff: the date of the latest article read for any topic."""
    return max(str(x.get("date") or "")[:10] for n in TOPICS for x in topic_data(n)[1].values() if re.match(r"20\d\d-\d\d-\d\d", str(x.get("date") or "")))


def two_calls(first_prompt, check, retry_prompt, name, step, model, max_output, dry_run):
    """One model call, a code check, and at most one second call that is given the code's reasons. Replies are saved as
    <name>_reply.txt and <name>_retry_reply.txt and never called for again. Returns the problems left."""
    if dry_run:
        w = S.worst_case(first_prompt, model, max_output)
        print(json.dumps({"step": step, "prompt_chars": len(first_prompt), "worst_case_usd": round(w, 2), "with_one_retry_usd": round(2 * w, 2)})); return None
    if not os.path.exists(path(name + "_reply.txt")):
        reply, row = S.call(first_prompt, model=model, step=step, n=0, max_output=max_output)
        if row["finish_reason"] != "stop":
            raise SystemExit(f"{step}: the reply was cut off; nothing was saved")
        os.makedirs(OUT, exist_ok=True)
        open(path(name + "_reply.txt"), "w", encoding="utf8").write(reply)
    problems = check()
    if problems and not os.path.exists(path(name + "_retry_reply.txt")):
        reply, row = S.call(retry_prompt(problems), model=model, step=step + " retry", n=0, max_output=max_output)
        if row["finish_reason"] != "stop":
            raise SystemExit(f"{step} retry: the reply was cut off; nothing was saved")
        open(path(name + "_retry_reply.txt"), "w", encoding="utf8").write(reply)
        problems = check()
    return problems


def generations(name):
    """Reply files for a step, oldest first: <name>_reply.txt, <name>_retry_reply.txt, then <name>_g2_reply.txt and so
    on. A step starts a new generation when what it was shown has changed (see fresh())."""
    if not os.path.isdir(OUT):
        return []
    rx = re.compile(re.escape(name) + r"(?:_g(\d+))?(_retry)?_reply\.txt")
    found = [(int(m.group(1) or 1), bool(m.group(2)), f) for f in os.listdir(OUT) for m in [rx.fullmatch(f)] if m]
    return sorted(found)


def replies(name, all_generations=False):
    """The saved replies that count: the latest generation and its retry, or every generation for a step that
    rewrites only part of its output (the stories)."""
    g = generations(name)
    if g and not all_generations:
        g = [x for x in g if x[0] == g[-1][0]]
    return [open(path(f), encoding="utf8").read() for _, _, f in g]


def fresh(name, fingerprint):
    """The reply name to use for a step. If the step's inputs (their fingerprint) are what its last reply was made
    for, that reply stands. If they changed, a new generation is started and the old replies are kept, unused."""
    meta = load(name + "_meta.json") or {}
    g = generations(name)
    gen = g[-1][0] if g else 1
    pend = meta.get("pending") or {}
    if g and pend.get("generation") == gen:          # the reply asked for last time is now on disk: its fingerprint is the current one
        meta = {"fingerprint": pend["fingerprint"], "generation": gen}
    if g and meta.get("fingerprint") != fingerprint:
        gen += 1
    # The new fingerprint is only "pending" until its reply exists. A call that is refused or fails must not leave the
    # old reply looking as if it had been made for the new inputs.
    meta["pending"] = {"generation": gen, "fingerprint": fingerprint}
    if not g:
        meta = {"pending": meta["pending"]}
    save(name + "_meta.json", meta)
    return name if gen == 1 else f"{name}_g{gen}"


def fp(obj):
    return hashlib.sha256(json.dumps(obj, sort_keys=True, ensure_ascii=False).encode("utf8")).hexdigest()[:16]


# ------------------------------------------------------------------ a second reading of articles already read

AI_WORD = re.compile(r"\b(AI|LLM)\b|(?i:artificial intelligence|generative)")
DEAL_WORD = re.compile(r"(?i)licens|agreement|partner|integrat|pilot|revenue|launch")
RECOVER_CHARS = 4000        # per article: the sentences that name a publisher, AI and a deal word, each with its neighbours


def material_passages(text):
    """The parts of an article that name a publisher together with AI and a deal word, each with the sentence before
    and after. The first reading cut every article at 10,000 characters and wrote one development per article, so a
    long earnings call lost everything past the cut and a results release gave up one fact of several."""
    sents = sentences(re.sub(r"\s+", " ", text or ""))
    money = re.compile(r"\$\s?\d")
    first, then = set(), set()
    for i, x in enumerate(sents):
        named = WILEY.search(x) or PEERS.search(x)
        if (named and AI_WORD.search(x) and DEAL_WORD.search(x)) or (AI_CO.search(x) and DEAL_WORD.search(x) and money.search(x)) \
                or (AI_WORD.search(x) and re.search(r"(?i)revenue|licens", x) and money.search(x)):
            # "the OpenEvidence agreement is worth $15 million over five years" names an AI company and money, but no publisher
            (first if money.search(x) else then).add(i)
    out, used = set(), 0
    hits = sorted(first) + sorted(then)   # when an article is long: money sentences first, then the other hits, then their neighbours
    for k in hits + [j for i in hits for j in (i - 1, i + 1)]:
        if 0 <= k < len(sents) and k not in out and used + len(sents[k]) <= RECOVER_CHARS:
            out.add(k); used += len(sents[k])
    return [sents[i] for i in sorted(out)]


def recover_candidates(n):
    """[(article, passages, developments that already cite it)] for topic n."""
    ch, corpus = topic_data(n)
    out = []
    for k, x in sorted(corpus.items()):
        ps = material_passages(x.get("text") or "")
        if ps:
            out.append((x, ps, [d["what"] for d in ch["developments"] if k in C.evidence_ns(d)]))
    return out


def recover_prompt(n, cands):
    blocks = []
    for x, ps, have in cands:
        blocks.append(f"=== ARTICLE [{x['n']}] ===\nTitle: {x['title']}\nSource: {x['source']} | Published: {x['date']}\nPassages from the text:\n" + "\n".join("- " + p for p in ps)
                      + "\nALREADY RECORDED from this article:\n" + ("\n".join("- " + w for w in have) if have else "- nothing"))
    return f"""You are a research analyst checking the evidence for a quarterly report on "{C.topic_name(n)}" for the
Director of AI Strategy at a {KIND}. Each article below was read before. Under each are passages from
its text and what was already recorded from it.

List the material commercial facts in the passages that are NOT already recorded: AI licensing revenue and its
figures; a named AI content agreement, licence, partnership, product or pilot, with whatever the passage gives of
its value, length, the content covered, who runs the tool readers use, and attribution or link-back terms. One entry
per distinct fact. An article may give several entries, or none.

Return ONE JSON object and nothing else:
{{"developments": [{{"id": "r1", "what": "<one or two sentences of fact, with [n] citations>", "when": "<YYYY-MM-DD, YYYY-MM, or 'not stated'>",
   "evidence": [{{"n": <article number>, "quote": "<exact passage copied from that article>"}}],
   "reading": "<one sentence: what it means for a {KIND}>", "not_shown": "<one sentence: what the article does not establish>"}}],
 "nothing_new": [<numbers of the articles that add no such fact>]}}
Number the ids from r1 upward.

{S.EVIDENCE_RULES}
- Do not repeat a fact that is already recorded. Do not record general commentary, opinion or market colour.

ARTICLES
{chr(10).join(blocks)}

Return ONLY the JSON object."""


def recover_verify(n):
    """The recovered developments that pass the same code checks as every other development: each quoted passage is in
    its article word for word and each figure is in that article."""
    ch, corpus = topic_data(n)
    arts = list(corpus.values())
    new, nothing = [], set()
    for r in replies(f"recover_t{n}"):
        for k, d in enumerate(S.salvage_list(r, "developments"), 1):
            if isinstance(d, dict):
                d["id"] = f"r{k}"; new.append(d)
        m = re.search(r'"nothing_new"\s*:\s*\[([\d,\s]*)\]', r)
        nothing |= {int(x) for x in re.findall(r"\d+", m.group(1))} if m else set()
    if not new:
        return [], nothing
    verdict = {d["id"]: d for d in C.check({"developments": new}, arts)["developments"]}
    kept = []
    for d in new:
        v = verdict[d["id"]]
        if not v["ok"]:
            continue
        d["evidence"] = [e for e, r in zip(d.get("evidence") or [], v["evidence"]) if r["ok"]]
        kept.append(d)
    return kept, nothing


def recover(n, model, dry_run):
    cands = recover_candidates(n)
    if not cands:
        print(json.dumps({"topic": n, "articles_to_read_again": 0})); save(f"recovered_t{n}.json", []); return
    prompt = recover_prompt(n, cands)
    if dry_run:
        print(json.dumps({"topic": n, "articles_to_read_again": len(cands), "of_which_gave_no_development_before": sum(1 for c in cands if not c[2]),
                          "worst_case_usd": round(S.worst_case(prompt, model, 14000), 2)})); return
    name = fresh(f"recover_t{n}", fp([[x["n"], ps] for x, ps, _ in cands]))
    if not os.path.exists(path(name + "_reply.txt")):
        reply, row = S.call(prompt, model=model, step=f"brief recover t{n}", n=0, max_output=14000)
        if row["finish_reason"] != "stop":
            raise SystemExit("the reply was cut off; nothing was saved")
        open(path(name + "_reply.txt"), "w", encoding="utf8").write(reply)
    kept, nothing = recover_verify(n)
    save(f"recovered_t{n}.json", kept)
    covered = {a for d in kept for a in C.evidence_ns(d)} | nothing | {x["n"] for x, _, have in cands if have}
    silent = [x["n"] for x, _, _ in cands if x["n"] not in covered]
    print(json.dumps({"topic": n, "articles_read_again": len(cands), "facts_recovered": len(kept),
                      "from_articles_that_gave_nothing_before": sorted({a for d in kept for a in C.evidence_ns(d)} & {x["n"] for x, _, have in cands if not have}),
                      "articles_still_with_no_development_and_no_stated_reason": silent}))
    for d in kept:
        print("  ", d["id"], "|", d["what"][:170])


# ------------------------------------------------------------------ evidence a story shares with other reports

def org_names(text):
    return {m.group(1) for m in PEERS.finditer(text)} | {m.group(1) for m in AI_CO.finditer(text)} | ({CLIENT} if WILEY.search(text) else set()) | set(OTHER_NAMED.findall(text))


def related(story_refs, devs, deals):
    """Other evidence a story's judgment may rest on, chosen by code: background sources whose attach pattern matches
    the story, and developments from the comparison, from Wiley's own position or from the second reading that name
    the same AI company, or two of the same organisations. At most three of each, the closest first. Without this the writer of the
    Springer Nature page could not be shown Wiley's own OpenEvidence deal, and the check could not see it either."""
    text = " ".join(devs[r]["dev"]["what"] for r in story_refs)
    names, ai = org_names(text), {m.group(1) for m in AI_CO.finditer(text)}
    own = wiley_own(devs, deals)
    about_wiley = bool(set(story_refs) & set(own))
    back = [r for r, x in devs.items() if x.get("background") and re.search(x["attach"], text)]
    back.sort(key=lambda r: not (org_names(devs[r]["dev"]["what"]) & names))      # a source about an organisation the story names comes first
    pool = [d["ref"] for d in deals] + own + [r for r, x in devs.items() if x.get("recovered")]
    # A shared AI company links two reports only when that company is a party to a recorded arrangement (OpenEvidence,
    # not every mention of OpenAI): on the first rebuild a grant programme was attached to two pages because it named OpenAI.
    platforms = {m.group(1) for d in deals for m in AI_CO.finditer(" ".join((d["party"], d["counterparty"], d["operator"])))}
    near = []
    for r in dict.fromkeys(pool):
        if r in story_refs or devs[r].get("background"):
            continue
        other = devs[r]["dev"]["what"]
        shared = len(org_names(other) & names)
        if ({m.group(1) for m in AI_CO.finditer(other)} & ai & platforms) or shared >= 2 or (about_wiley and r in own):
            near.append((about_wiley and r in own, shared, bool(AI_WORD.search(other)), str(devs[r]["dev"].get("when") or ""), r))
    near.sort(reverse=True)
    return back[:4] + [x[-1] for x in near[:3]]


# ------------------------------------------------------------------ publisher comparison: verified records

DEAL_TYPES = {"product": "an AI product or tool that a named organisation has launched or runs, through which readers or researchers reach research content",
              "partnership": "two named organisations have agreed to work together on AI and research content",
              "licence": "a publisher has licensed or sold access to its content to an AI company or an AI tool",
              "pilot": "a named test or trial of an AI tool with research content"}
TERMS = re.compile(r"(?i)attribut|link|credit|\bcit(?:e|es|ed|ation|ations|ing)\b|sourc")       # a "terms" cell must be about attribution or links back
NOT_A_DEAL = re.compile(r"(?i)\b(survey\w*|poll(?:ed|s)?|pledg\w+|complimentary|donat\w+|respondents?|white paper)\b")
DEAL_ROWS = 12
AVAILABLE_IN = re.compile(r"(?i)\bavailable (?:in|inside|through|via|within|on)\b")


def deal_candidates(devs):
    # "agreement", "pilot" and "integrat" count too: "Elsevier signed a strategic content agreement with the JAMA Network" has none of the older words
    # so does content "made available in" a named tool: Wiley's societies announcement of 28 October 2026 uses no other deal word
    return [r for r, x in devs.items() if (COMMERCIAL.search(x["dev"]["what"]) or DEAL_WORD.search(x["dev"]["what"]) or AVAILABLE_IN.search(x["dev"]["what"])) and
            (WILEY.search(x["dev"]["what"]) or PEERS.search(x["dev"]["what"]) or AI_CO.search(x["dev"]["what"]))]


def deals_replies():
    """The deal replies that count. The step asks only about developments it has not asked about before, so the replies
    from its last full call onward (deals_meta.json "base") are read together. Without that record, the latest generation."""
    base = (load("deals_meta.json") or {}).get("base")
    if not base:
        return replies("deals")
    return [open(path(f), encoding="utf8").read() for g, _, f in generations("deals") if g >= base]


def deals_prompt(devs, only=None):
    rows = [{"id": r, "what": devs[r]["dev"]["what"], "when": devs[r]["dev"].get("when"), "not_shown": devs[r]["dev"].get("not_shown")} for r in (only or deal_candidates(devs))]
    kinds = "\n".join(f'- "{k}": {v}' for k, v in DEAL_TYPES.items())
    return f"""Below are verified developments of one quarter in scientific publishing. Find every concrete arrangement in
which an AI product or AI company sits between research content and the people who read it. Only these four kinds:
{kinds}

A program builds a comparison table from your records. It checks every phrase against the development and throws away
a record whose phrase is not there word for word. So COPY, do not paraphrase. Return ONE JSON object and nothing else:
{{"records": [{{
   "development": "<id, copied>",
   "type": "product" | "partnership" | "licence" | "pilot",
   "party": "<the publisher or organisation whose content or product this is, named as the development names it>",
   "counterparty": "<the other named organisation, or several copied as the development lists them, or \\"\\">",
   "arrangement": "<5 to 30 words copied exactly from the development's 'what': the words that state the arrangement>",
   "interface_operator": "<the name, as written in the development, of the organisation whose tool or platform readers use to reach the content; \\"\\" if the development does not say>",
   "content": "<3 to 30 words copied exactly: what content is covered; \\"\\" if not stated>",
   "terms": "<3 to 30 words copied exactly: any attribution, citation or link-back terms; \\"\\" if none are disclosed>"}}]}}

Rules:
- Do NOT record surveys, pledges, donations, free licences given away, statements of intent, research findings, court
  cases, journal launches, or one company buying another.
- One development may give several records, one per arrangement. Most developments give none.
- Leave a field "" rather than guess. A blank is printed as "not disclosed", which is information.

DEVELOPMENTS
{json.dumps(rows, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def deals_verify(devs):
    """Code decides which records stand. Returns (records, rejected)."""
    gate = __import__("gate")
    cands, out, rejected, seen, per = set(deal_candidates(devs)), [], [], set(), collections.Counter()
    raw = [x for r in deals_replies() for x in S.salvage_list(r, "records")]
    for x in raw:
        if not isinstance(x, dict):
            continue
        ref, why = x.get("development"), []
        if ref not in cands:
            rejected.append({**x, "why": ["not one of the developments offered"]}); continue
        what, full = C.norm(devs[ref]["dev"]["what"]), C.norm(ev_text(devs[ref]["dev"]))
        arr = C.norm(x.get("arrangement"))
        if x.get("type") not in DEAL_TYPES: why.append("unknown type")
        if len(arr.split()) < 5 or arr not in what: why.append("the arrangement is not in the development word for word")
        if NOT_A_DEAL.search(str(x.get("arrangement") or "")): why.append("a survey, pledge or gift, not an arrangement")
        party, other = str(x.get("party") or "").strip(), str(x.get("counterparty") or "").strip()
        if not party or C.norm(party) not in full: why.append("the party is not named in the development")
        if other and C.norm(other) not in full: other = ""
        key = (ref, x.get("type"), C.norm(party), C.norm(other))
        if key in seen: why.append("duplicate")
        if per[ref] >= 3: why.append("more than three records from one development")
        if why:
            rejected.append({**x, "why": why}); continue
        seen.add(key); per[ref] += 1
        op = str(x.get("interface_operator") or "").strip()
        phrase = lambda v: str(v).strip() if len(C.norm(v).split()) >= 3 and C.norm(v) in full else ""
        out.append({"ref": ref, "topic": devs[ref]["topic"], "when": str(devs[ref]["dev"].get("when") or ""), "earlier": bool(devs[ref].get("background") and not devs[ref].get("in_quarter")), "type": x["type"], "party": party, "counterparty": other,
                    "arrangement": str(x["arrangement"]).strip(), "operator": op if op and C.norm(op) in full else "",
                    "content": phrase(x.get("content") or ""), "terms": phrase(x.get("terms") or "") if TERMS.search(str(x.get("terms") or "")) else ""})
    merged = []                           # one arrangement that names several parties is one row, not one row per party
    for d in out:
        same = next((m for m in merged if (m["ref"], m["type"], C.norm(m["arrangement"]), m["counterparty"]) == (d["ref"], d["type"], C.norm(d["arrangement"]), d["counterparty"])), None)
        if same:
            same["party"] += ", " + d["party"]
            for k in ("operator", "content", "terms"):
                same[k] = same[k] or d[k]
        else:
            merged.append(d)
    out = merged
    # The rows that say most come first (who runs the tool, what content, what terms), then Wiley's own, then the newest.
    # On the second clean run the cap cut Springer Nature's OpenEvidence deal while a bare list of Wiley's partners led the table.
    rank = lambda d: (0 if WILEY.search(d["party"] + " " + d["counterparty"]) else 1 if PEERS.search(d["party"] + " " + d["counterparty"]) else 2)
    out.sort(key=lambda d: d["when"], reverse=True)
    out.sort(key=rank)
    out.sort(key=lambda d: -sum(1 for k in ("operator", "content", "terms") if d[k]))
    known = deal_status(devs)
    for d in out:
        d["status"], d["status_phrase"] = known.get((d["ref"], C.norm(d["arrangement"])), ("", ""))
    return out[:DEAL_ROWS], rejected


# Announced or in use? A model copies the words that show it; code reads the words. Words about the future make it
# "announced" whatever else is there, so a deal is never called live on the strength of its announcement.
NOT_YET = re.compile(r"(?i)\b(will|plans? to|planned|set to|aims? to|intends? to|is to|are to|to be|expected to|later this year|next year|upcoming)\b")
IN_USE = re.compile(r"(?i)\b(launched|rolled out|rolling out|went live|is live|in use|now (?:available|draws|includes|offers|gives)|(?:is|are|made|have made|has made) [^.]{0,60}available|released|expanded|gives?|giving|lets?|letting|connect(?:s|ing))\b")
SIGNED = re.compile(r"(?i)\b(signed|agreed|announced|agreement|partnership|licens\w+|deal)\b")
STATUS_TEXT = {"live": "reported as launched or available", "announced": "announced or signed; this report does not show it in use", "": "not stated"}


def status_of(phrase):
    return "announced" if NOT_YET.search(phrase) else "live" if IN_USE.search(phrase) else "announced" if SIGNED.search(phrase) else ""


def deal_status(devs):
    """{(development, arrangement): (status, phrase)} from the saved dealstatus replies. A phrase counts only if it is
    in the development word for word."""
    out = {}
    for _, _, f in generations("dealstatus"):
        for x in S.salvage_list(open(path(f), encoding="utf8").read(), "status"):
            if not isinstance(x, dict) or x.get("development") not in devs:
                continue
            ph = str(x.get("phrase") or "").strip()
            ok = len(C.norm(ph).split()) >= 2 and C.norm(ph) in C.norm(ev_text(devs[x["development"]]["dev"]))
            out[(x["development"], C.norm(x.get("arrangement")))] = (status_of(ph), ph) if ok else ("", "")
    return out


def dealstatus_prompt(devs, rows):
    return f"""Each record below is an arrangement between a publisher and an AI product or company, with the verified
development it was taken from. For each, copy the words in the development that show whether the arrangement is IN USE
now (launched, available to users, already drawing on the content) or only AGREED or ANNOUNCED (signed, will, plans to).
A program reads your phrase and decides; it throws the phrase away if it is not in the development word for word.

Return ONE JSON object and nothing else:
{{"status": [{{"development": "<id, copied>", "arrangement": "<the record's arrangement, copied>", "phrase": "<2 to 20 words copied exactly from the development; \"\" if it does not say>"}}]}}

Prefer words about the future ("will integrate", "plans to") when the development has them: they are what a reader most needs to know.

RECORDS
{json.dumps(rows, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


# ------------------------------------------------------------------ the ten stories: judgment, forecast, likelihood, impact

LIKELIHOOD = ("very unlikely", "unlikely", "roughly even chance", "likely", "very likely", "unclear")
STORY_FIELDS = ("title", "reading", "forecast", "event", "why", "impact", "action")
NUMBERS_AS_ODDS = re.compile(r"(?i)\d\s?%|\bper ?cent\b|\bprobabilit\w+|\bodds\b|\b\d+ in \d+\b")


WRITE_RULES = 2        # raise when the writer's rules change, so every story is written again


def write_prompt(stories, devs, retry=None, rel=None):
    from app.services.report_style import CLINICAL_STYLE
    profile, org = S.org_profile()
    today, cut = datetime.date.today().isoformat(), cutoff()
    shown = []
    for s in stories:
        shown.append({"id": s["id"], "name": s["name"], "developments": [
            {"id": r, "what": devs[r]["dev"]["what"], "when": devs[r]["dev"].get("when"), "not_shown": devs[r]["dev"].get("not_shown")} for r in s["developments"]],
            "related_evidence": [{"id": r, "what": devs[r]["dev"]["what"], "when": devs[r]["dev"].get("when"), "not_shown": devs[r]["dev"].get("not_shown"),
                                  "kind": "background, dated before this quarter" if devs[r].get("background") and not devs[r].get("in_quarter") else "official source" if devs[r].get("background") else "another report this quarter"}
                                 for r in (rel or {}).get(s["id"], [])]})
    again = ""
    if retry:
        again = ("\nA program rejected your first version of these stories for the reasons below. Write them again and avoid each problem.\n"
                 + json.dumps(retry, indent=1, ensure_ascii=False) + "\n")
    return f"""You are writing an executive brief on the quarter for the Director of AI Strategy at {org}, a {KIND}.
The brief is built around one question: {QUESTION}

THE READER'S ORGANISATION
{profile}

The profile is context for framing, not evidence. TODAY IS {today}. The news was read up to {cut}.

Each story below has one to three verified developments. A program prints those developments on the page word for
word, with their sources and with what they do not establish. You do NOT restate the facts. You write only the
judgment that goes beside them. Return ONE JSON object and nothing else:
{{"stories": [{{
    "id": "<story id, copied>",
    "title": "<at most {LIMITS['title']} words: what happened, stated plainly, no figure>",
    "reading": "<at most {LIMITS['reading']} words: what this means for {org}, as our judgment>",
    "forecast": "<at most {LIMITS['forecast']} words: what could follow, written with could, would or may>",
    "event": "<at most {LIMITS['event']} words: ONE specific event, naming who does what, that the news can settle as yes or no by the date in 'by', and that would show the forecast is on course. Example shape: 'The National Library of Medicine resumes indexing the journal.'>",
    "by": "<YYYY-MM-DD, after today and no later than {WATCH_BY}>",
    "status_at_cutoff": "<'reported' if any development says this event has ALREADY happened; otherwise 'not_reported'>",
    "likelihood": "<one of: {', '.join(LIKELIHOOD)}>",
    "why": "<at most {LIMITS['why']} words: the reason for that likelihood, resting on what is reported. For 'unclear', say what is missing>",
    "basis": {{"development": "<id of one of this story's developments>", "phrase": "<4 to 25 words copied exactly from that development: the reported fact the likelihood rests on>"}},
    "impact": "<at most {LIMITS['impact']} words: what it would mean for {org} if the event happens. This is separate from how likely it is. Written with would>",
    "action": "<at most {LIMITS['action']} words: one decision for {org}, starting with a verb>"}}]}}
{again}
Related evidence. Some stories come with "related_evidence": other checked reports that bear on the same
organisations, and background dated before this quarter. It is listed beside your text with its source. You may
rest on it, and you must take it into account:
- Background tells you what had ALREADY happened before this quarter. An event that background reports, or one that
  is only a repeat of it, is not a forecast. Say what would be new.
- Where a primary source (a filing, an official letter) and a news report differ, follow the primary source and say
  the news report is secondhand.
- Where related evidence shows {org} is already in the same arrangement, say so and frame the decision around it.

Rules for the event and its likelihood:
- The event must not have happened already. If a development or related evidence reports it, choose a different event.
- The likelihood is a word, never a number, a percentage or odds. It is our judgment and "why" must give its reason
  from the reported facts: who has said they will do what, by when, and what stands in the way.
- Use "unclear" when the developments give no fact that bears on whether the event happens by the date. One
  announcement with nothing reported about follow-through is thin: say "unclear" and say what is missing.
- Events that need an institution to act by a date usually run late. Do not lean towards yes.
- "basis" is checked by a program against the development, so copy the phrase. For "unclear" give "" for both.

Rules for everything you write:
- No citation markers and no figures. The facts and figures are printed beside your text.
- Go no further than the developments. Respect each "not_shown": do not build on what it says is not established.
  If a development reports that someone said, claimed, proposed, planned or estimated something, your reading
  treats it as that, not as an established fact.
- One event is one event. Do not write as if it were the state of the whole sector.
- Do not give a cause the developments do not give. Two things reported on the same day are not cause and effect:
  do not write "after", "following" or "because" in a title or sentence unless a development says so.
- The impact is conditional. More content in a tool is not more readers; one deal or one result shows that case, not
  where a field is going. Say what would have to be true (uptake, usage, repetition) for the impact to follow.
- A view quoted from one person is that person's view. Attribute it; do not adopt it as a finding.
- Do not state what {org}'s own journals, authors or partners think, do or are exposed to unless a development says it.
- The forecast is ours and must read as a forecast. Do not state it as something reported.
- The action must be something {org} can do within its own remit, and must respond to this story. Do not name a
  number of journals, a number of titles or a deadline. Do not recommend AI-detection tools, and do not recommend
  two-tier or tiered journals.
- Titles take a position and carry no hedge.
- Plain words. No "unprecedented", "at scale", "transformative", "paradigm". No em dashes.
{CLINICAL_STYLE}

STORIES
{json.dumps(shown, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def check_story(st, src, texts):
    """Code checks on what the model wrote for one story. `src` is the normalised text of its developments."""
    problems = []
    for k in STORY_FIELDS:
        v = str(st.get(k) or "").strip()
        if not v:
            problems.append("empty " + k); continue
        if len(v.split()) > LIMITS[k] * 1.1:
            problems.append(f"{k} is {len(v.split())} words, limit {LIMITS[k]}")
        if C.CITE.search(v):
            problems.append("citation marker in " + k)
        bad = C.figures_missing(v, src, future_years_ok=(k in ("forecast", "event", "why", "impact")), deadlines=(k == "action"))
        if bad:
            problems.append(f"figures or dates in {k} that are not in its developments: " + ", ".join(bad))
        if C.severity(v):
            problems.append(f"severity words in {k}: " + ", ".join(C.severity(v)))
        if NUMBERS_AS_ODDS.search(v) and k in ("forecast", "event", "why", "impact"):
            problems.append(f"{k} states a likelihood as a number, a percentage or odds")
    if not MODAL.search(str(st.get("forecast") or "")):
        problems.append("the forecast does not say could, would or may")
    by = str(st.get("by") or "")
    if not re.fullmatch(r"20\d\d-\d\d-\d\d", by) or not (cutoff() < by <= WATCH_BY):
        problems.append(f"'by' is not a date after the reporting cutoff ({cutoff()}) and up to {WATCH_BY}")
    if st.get("status_at_cutoff") == "reported":
        problems.append("the event had already been reported as having happened; choose an event that is still to come")
    if st.get("likelihood") not in LIKELIHOOD:
        problems.append("likelihood is not one of: " + ", ".join(LIKELIHOOD))
    elif st["likelihood"] != "unclear":
        b = st.get("basis") or {}
        ph = C.norm(b.get("phrase"))
        if b.get("development") not in st["developments"] + st.get("related", []) or len(ph.split()) < 4 or ph not in C.norm(texts.get(b.get("development"), "")):
            problems.append("the basis phrase for the likelihood is not in one of this story's developments word for word")
    act = str(st.get("action") or "")
    if DETECTION.search(act):
        problems.append("the action recommends AI detection")
    if REJECTED.search(act + " " + str(st.get("forecast") or "") + " " + str(st.get("reading") or "")):
        problems.append(f"recommends or forecasts tiered journals, which {CLIENT}'s review rejected")
    if act and not re.match(r"[A-Z][a-z]+\b", act) or re.match(r"(?i)(" + re.escape(CLIENT) + r"|the|we|it|this|a|an)\b", act):
        problems.append("the action does not start with a verb")
    return problems


def guard(what, quotes):
    """Where the summary may have lost a qualifier its source carries: returns [(reason, the source's passage)]."""
    from app.services.topic_report_plan_evidence import qualifier_conflicts
    out = []
    low = what.lower()
    for q in quotes:
        why = list(qualifier_conflicts(what, q))
        for fam, rx in FAMILIES.items():
            if re.search(rx, q, re.I) and not re.search(rx, low, re.I):
                why.append("source says " + re.search(rx, q, re.I).group(0).lower())
        if why:
            out.append((", ".join(why), q))
    return out


def stories_raw(devs, picked, revise, deals):
    """The ten stories from the saved replies, before source numbers are assigned. Returns (stories, failed, texts)."""
    gate = __import__("gate")
    wrote = {}
    for r in replies("write", all_generations=True):
        wrote.update({s.get("id"): s for s in S.salvage_list(r, "stories") if isinstance(s, dict)})
    texts, stories, failed = {}, [], {}
    for s in picked["stories"]:
        w = wrote.get(s["id"]) or {}
        # An official source dated in the quarter (the organisation's own results, an agency's own letter) leads the page,
        # ahead of news reports of the same thing. A development that does not fit is still evidence the writer was shown.
        rel0 = [r for r in related(s["developments"], devs, deals) if r not in s["developments"]]
        official = [r for r in rel0 if devs[r].get("background") and devs[r].get("in_quarter")]
        unlisted = {d["ref"] for d in decisions().values() if d.get("decision") == "unlist" and d.get("item") == s["id"]}
        reported, used = [], 0
        for r in official + s["developments"]:
            d = devs[r]["dev"]
            if r in unlisted:
                continue                   # an editor took this report off the page; it stays in the evidence
            if reported and used + len(d["what"]) > REPORTED_CHARS:
                continue                   # a development is shown whole or not at all
            what = d["what"] if C.CITE.search(d["what"]) else d["what"].rstrip() + " " + "".join(f"[{a}]" for a in sorted(C.evidence_ns(d)))
            flags = guard(d["what"], [str(e.get("quote") or "") for e in d.get("evidence") or []]) if not devs[r].get("background") else []
            reported.append({"ref": r, "topic": devs[r]["topic"], "text": what, "limit": for_print(r, d.get("not_shown") or ""),
                             "source_wording": [{"why": why, "passage": q} for why, q in flags[:1]]})
            used += len(d["what"])
            texts[r] = ev_text(d)
        shown = [x["ref"] for x in reported]
        rel = [r for r in official + s["developments"] if r not in shown] + [r for r in rel0 if r not in official]
        for r in rel:
            texts[r] = ev_text(devs[r]["dev"])
        st = {**{k: s[k] for k in ("id", "topic", "name", "tags", "score")}, "developments": [x["ref"] for x in reported], "related": rel, "reported": reported,
              **{k: str(w.get(k) or "").strip() for k in STORY_FIELDS + ("by", "likelihood", "status_at_cutoff")},
              "basis": {k: str((w.get("basis") or {}).get(k) or "").strip() for k in ("development", "phrase")} if isinstance(w.get("basis"), dict) else {"development": "", "phrase": ""}}
        for d in revise.get(st["id"], []) + revise.get(st["id"] + ".headline", []):
            if d["field"] in STORY_FIELDS and d["sentence"] in st[d["field"]]:
                st[d["field"]] = _reword(st[d["field"]], d, st["id"])
        problems = check_story(st, C.CITE.sub(" ", C.norm(" ".join(texts[r] for r in st["developments"] + rel))), texts)
        if problems:
            failed[s["id"]] = problems
        if st["likelihood"] == "unclear":
            st["basis"] = {"development": "", "phrase": ""}
        stories.append(st)
    return stories, failed, texts


# ------------------------------------------------------------------ page one: one answer, from evidence across the brief

FETCH_NOTE = "The page could not be downloaded for this run; the passages were relayed by a fetch tool."


def for_print(ref, limit):
    """What the client's copy says under "not established" for a source. How we obtained a page (it refused the server,
    someone copied the passage by hand) is our record, kept in the evidence and in citation_map.json; the client's copy
    does not narrate it unless the client settings say "print_how_sources_were_obtained": true."""
    if CFG.get("print_how_sources_were_obtained") or not ref.startswith("t0:"):
        return limit
    src = next((b["src"] for b in background(chapters=True) if b["src"]["id"] == ref[3:]), {})
    for note in (src.get("relayed_note") or "", FETCH_NOTE):
        if note:
            limit = limit.replace(note, "")
    return limit.replace("The relayed passages do", "The passages quoted do").strip()


def wiley_own(devs, deals):
    """Developments that report Wiley's own commercial position: Wiley is the subject of the summary and it reports a
    commercial move, or a verified comparison record names Wiley. A development that only lists Wiley among others
    (a paper mill's target list) does not count."""
    out = [r for r, x in devs.items() if x["dev"]["what"].lstrip().startswith(CLIENT) and COMMERCIAL.search(x["dev"]["what"])]
    return out + [d["ref"] for d in deals if WILEY.search(d["party"] + " " + d["counterparty"]) and d["ref"] not in out]


def offered(devs, stories, deals):
    """What the page-one writer may rest on: the ten stories' developments, every verified deal record's development,
    and every development that reports Wiley's own commercial position, whether or not it made the top ten."""
    out = [r for s in stories for r in s["developments"]]
    out += [d["ref"] for d in deals]
    out += wiley_own(devs, deals)
    out += [r for r, x in devs.items() if x.get("background") or x.get("recovered")]
    seen = set()
    return [r for r in out if not (r in seen or seen.add(r))]


P1_RULES = 3            # raise when the page-one rules change, so the page is written again


def p1_last_quarter(devs, on):
    """What last quarter's report expected and what this quarter's look back found, for the page-one writer."""
    return [{"q3_expected": r["title"], "q3_words": r["q3_text"][:320], "timing": r["horizon"], "found_this_quarter": r["label"]}
            for r in lookback_verify(devs, lookback_rows(devs, on))]


P1_TABLE = ("ref", "type", "party", "counterparty", "arrangement", "operator", "content", "terms")       # the columns the page-one writer sees


def page1_prompt(devs, stories, deals, retry=None):
    profile, org = S.org_profile()
    on = {r for s in stories for r in s["developments"]}
    refs = offered(devs, stories, deals)
    rows = [{"id": r, "on_the_brief_as": next((s["title"] or s["name"] for s in stories if r in s["developments"]), None),
             **({"kind": "background, dated before this quarter"} if devs[r].get("background") and not devs[r].get("in_quarter") else {}),
             "what": devs[r]["dev"]["what"], "when": devs[r]["dev"].get("when"), "not_shown": devs[r]["dev"].get("not_shown")} for r in refs]
    table = [{k: d[k] for k in P1_TABLE} for d in deals]
    last = p1_last_quarter(devs, on)
    again = ""
    if retry:
        again = ("\nA program rejected your first version for the reasons below. Write the page again and avoid each problem.\n"
                 + json.dumps(retry, indent=1, ensure_ascii=False) + "\n")
    return f"""You are writing the first page of an executive brief for the Director of AI Strategy at {org}, a {KIND}.
The whole brief answers one question: {QUESTION}

THE READER'S ORGANISATION
{profile}

The profile is context for framing, not evidence.

Below are DEVELOPMENTS (verified; ten of them are printed in the brief, the others are further evidence, including
what is reported about {org}'s own position) and a COMPARISON TABLE of the AI products, partnerships, licences and
pilots those developments report (an empty cell means the development did not disclose it).

Write ONE answer to the question, with what it rests on. Not a list of separate observations. Return ONE JSON object
and nothing else:
{{"answer": "<at most {LIMITS['answer']} words: our answer this quarter. Who is gaining control of how readers reach research through AI, and by what means. Stated as our judgment.>",
 "points": [{{"text": "<at most {LIMITS['point']} words: one thing the developments show that the answer rests on>", "developments": ["<id>", "<id>"]}}],
 "wiley": {{"text": "<at most {LIMITS['wiley']} words: where {org} itself stands, from what is reported about {org}'s own deals, products or position>", "developments": ["<id>"]}},
 "decision": {{"text": "<at most {LIMITS['decision']} words: the decision this puts in front of {org}, starting with a verb>",
              "first_step": "<at most {LIMITS['first_step']} words: one concrete first step {org} can take within its own remit, starting with a verb>",
              "developments": ["<id>"]}}}}
{again}
Rules:
- Write 3 or 4 points. Together with the {org} line they must name at least four different developments about at
  least three different organisations. The answer must follow from them.
- The {org} line must rest on a development that reports {org}'s own commercial position. Say only what it reports
  and keep its limits ("is reported to", "said"). {org} has its own deals: do not describe it as a bystander.
- Do not join two reported facts with a cause, a total or a breakdown that no development gives. A reported revenue
  figure is not tied to particular deals unless the development says so.
- Where {org}'s own filing or results and a news report give different pictures of {org}'s position, use {org}'s own.
  Frame the decision around what {org} already has in place, not as if it were starting.
- Rows marked background are dated before this quarter: they say what was already true, not what changed.
- Start the answer with what changed. Where a LAST QUARTER row bears on the question, say what last quarter's report
  expected, what was reported since, and what is still open. Keep that row's own finding: an early signal or a launch
  is not a confirmation, and an expectation whose period has not begun cannot be judged yet.
- An agreement that was announced or signed is "agreed" or "announced". Do not write that content is "now in" or
  "carried by" a tool unless a development reports it live.
- Say who runs the tool readers use and whose content it draws on: those are reported. Do not say what the operator
  does with that position (selects, ranks, shapes, decides, controls what readers see) unless a development reports it.
- Do not rank causes or levers ("mainly", "chiefly", "the main", "strongest") unless a development does. Say what
  publishers have negotiated and what was not disclosed, not how much influence it gives them.
- A filing that says what a year's revenue includes does not say what caused it to grow. Report composition as
  composition.
- An empty cell in the table is a finding: you may say a term was not disclosed. Do not fill it in.
- A launch, plan, pledge or pilot is not a result. A count ("three publishers", "two routes") must match the
  developments you name.
- No figures and no citation markers. A program adds the source numbers from the ids you give.
- The decision must respond to the answer and be within {org}'s remit. No deadline, no number of journals. Do not
  recommend AI-detection tools or tiered journals.
- Plain words. No "unprecedented", "at scale", "transformative", "paradigm". No em dashes.

DEVELOPMENTS
{json.dumps(rows, indent=1, ensure_ascii=False)}

COMPARISON TABLE
{json.dumps(table, indent=1, ensure_ascii=False)}

LAST QUARTER (what the previous report expected, and what a program found reported since)
{json.dumps(last, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def page1_raw(devs, stories, deals, revise):
    """Page one from the saved replies, before source numbers. Returns (page or None, problems)."""
    gate = __import__("gate")
    rs = replies("page1")
    if not rs:
        return None, ["page one has not been written"]
    m = re.search(r"\{.*\}", rs[-1], re.S)       # the last reply is the one that counts: a retry rewrites the whole page
    try:
        w = json.loads(m.group(0)) if m else {}
    except Exception:
        w = {}
    if not isinstance(w, dict):
        w = {}
    ok = set(offered(devs, stories, deals))
    refs = lambda x: [r for r in ((x or {}).get("developments") or []) if r in ok]
    txt = lambda v: str(v or "").strip()
    p = {"answer": txt(w.get("answer")),
         "points": [{"text": txt(x.get("text")), "developments": refs(x)} for x in (w.get("points") or [])[:4] if isinstance(x, dict)],
         "wiley": {"text": txt((w.get("wiley") or {}).get("text")), "developments": refs(w.get("wiley"))},
         "decision": {"text": txt((w.get("decision") or {}).get("text")), "first_step": txt((w.get("decision") or {}).get("first_step")), "developments": refs(w.get("decision"))}}
    where = {"page1.answer": [(p, "answer", "answer")], "page1.wiley": [(p["wiley"], "text", "wiley")],
             "page1.decision": [(p["decision"], "text", "decision"), (p["decision"], "first_step", "first_step")]}
    for k, pt in enumerate(p["points"], 1):
        where[f"page1.point{k}"] = [(pt, "text", "point")]
    for ident, places in where.items():
        for d in revise.get(ident, []):
            for obj, key, field in places:
                if d["field"] == field and d["sentence"] in obj[key]:
                    obj[key] = _reword(obj[key], d, ident)
    used = [r for pt in p["points"] for r in pt["developments"]] + p["wiley"]["developments"]
    p["developments"] = sorted(set(used + p["decision"]["developments"]), key=(used + p["decision"]["developments"]).index)
    problems = []
    src = C.CITE.sub(" ", C.norm(" ".join(ev_text(devs[r]["dev"]) for r in ok)))
    parts = [("answer", p["answer"], "answer")] + [(f"point {k}", pt["text"], "point") for k, pt in enumerate(p["points"], 1)] + \
            [(f"the {CLIENT} line", p["wiley"]["text"], "wiley"), ("decision", p["decision"]["text"], "decision"), ("first step", p["decision"]["first_step"], "first_step")]
    for label, v, lim in parts:
        if not v:
            problems.append(f"{label} is empty"); continue
        if len(v.split()) > LIMITS[lim] * 1.1: problems.append(f"{label} is {len(v.split())} words, limit {LIMITS[lim]}")
        if C.CITE.search(v): problems.append(f"citation marker in {label}")
        bad = C.figures_missing(v, src)
        if bad: problems.append(f"figures in {label} that are not in the developments: " + ", ".join(bad))
        if C.severity(v): problems.append(f"severity words in {label}: " + ", ".join(C.severity(v)))
    if not 3 <= len(p["points"]) <= 4: problems.append("there must be 3 or 4 points")
    if any(not pt["developments"] for pt in p["points"]): problems.append("a point names no development from the list")
    if len(set(used)) < 4: problems.append(f"the points and the {CLIENT} line name {len(set(used))} different developments; at least four are needed")
    orgs = set()
    for r in set(used):
        what = devs[r]["dev"]["what"]
        orgs |= {m.group(1) for m in PEERS.finditer(what)} | {m.group(1) for m in AI_CO.finditer(what)} | ({CLIENT} if WILEY.search(what) else set())
    if len(orgs) < 3: problems.append("the developments named cover fewer than three organisations")
    if not set(p["wiley"]["developments"]) & set(wiley_own(devs, deals)):
        problems.append(f"the {CLIENT} line does not rest on a development that reports {CLIENT}'s own commercial position")
    for label, v in (("decision", p["decision"]["text"]), ("first step", p["decision"]["first_step"])):
        if v and (not re.match(r"[A-Z][a-z]+\b", v) or re.match(r"(?i)(" + re.escape(CLIENT) + r"|the|we|it|this|a|an)\b", v)): problems.append(f"the {label} does not start with a verb")
        if DETECTION.search(v): problems.append(f"the {label} recommends AI detection")
        if REJECTED.search(v): problems.append(f"the {label} recommends tiered journals")
    return p, problems


# ------------------------------------------------------------------ since Q3: the original forecast, its horizon, what has evidence

LOOK_ROWS = 6
SHOWS = {"availability": "something was launched, announced, signed or piloted", "usage": "figures or reports of people actually using it, or of it being routine",
         "event": "a specific event the forecast named took place"}
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def add_months(date, k):
    y, m = int(date[:4]), int(date[5:7]) + k
    y, m = y + (m - 1) // 12, (m - 1) % 12 + 1
    return f"{y:04d}-{m:02d}"


def horizon(timeframe, q3_date, cut):
    """In words: the period Q3 gave the item, and whether that period has begun or ended at the reporting cutoff."""
    tf = str(timeframe or "").strip()
    nice = lambda ym: f"{MONTHS[int(ym[5:7]) - 1]} {ym[:4]}"
    m = re.fullmatch(r"(20\d\d)\s*[-–]\s*(20\d\d)", tf)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a > int(cut[:4]): return f"Q3 placed this in {a} to {b}. That period has not begun, so it cannot be judged yet. What follows is early evidence only."
        return f"Q3 placed this in {a} to {b}. That period is under way and far from over, so nothing here settles it."
    m = re.fullmatch(r"(\d+)\s*[-–]\s*(\d+)\s*months", tf)
    if m:
        a, b = add_months(q3_date, int(m.group(1))), add_months(q3_date, int(m.group(2)))
        state = "has not opened yet" if cut[:7] < a else "is open" if cut[:7] <= b else "has closed"
        return f"Q3 advised this for {m.group(1)} to {m.group(2)} months after its date ({nice(a)} to {nice(b)}). That window {state}."
    m = re.fullmatch(r"(\d+)\+\s*months", tf)
    if m:
        a = add_months(q3_date, int(m.group(1)))
        return f"Q3 advised this for {m.group(1)} months or more after its date (from {nice(a)}). That point has {'not come yet' if cut[:7] < a else 'passed'}."
    return f"Q3 gave this the time frame \"{tf}\"." if tf else "Q3 gave this no time frame."


def lookback_rows(devs, on_brief):
    """Code chooses the Q3 items to assess: those the topic's look-back tied to a development of this quarter, first
    those that touch a development on the brief. Returns rows with the Q3 item word for word."""
    rows = []
    for n in TOPICS:
        p = os.path.join(IN, f"t{n}", "lookback.json")
        if not os.path.exists(p):
            continue
        items, q3_date = q3(n)
        by_id = {x["id"]: x for x in items}
        for r in json.load(open(p, encoding="utf8"))["rows"]:
            direct = [f"t{n}:{x}" for x in r.get("direct") or [] if f"t{n}:{x}" in devs]
            item = by_id.get(r["id"])
            if not item or not direct or r.get("relation") not in ("supports", "both", "challenges"):
                continue
            ds = direct + [f"t{n}:{x}" for x in r.get("rests_on") or [] if f"t{n}:{x}" in devs and f"t{n}:{x}" not in direct]
            rows.append({"id": f"t{n}.{r['id']}", "topic": n, "kind": item["kind"], "title": item["title"], "q3_text": item["text"], "timeframe": item.get("timeframe") or "",
                         "q3_date": q3_date, "developments": ds[:5], "touches_brief": bool(set(direct) & on_brief), "n_direct": len(direct)})
    rows.sort(key=lambda r: (not r["touches_brief"], -r["n_direct"], r["id"]))
    per, out = collections.Counter(), []
    for r in rows:                         # no more than two per topic, so one topic does not fill the page
        if per[r["topic"]] < 2 and len(out) < LOOK_ROWS:
            out.append(r); per[r["topic"]] += 1
    return out


def lookback_prompt(devs, rows):
    kinds = "\n".join(f'- "{k}": {v}' for k, v in SHOWS.items())
    shown = [{"id": r["id"], "kind": r["kind"], "title": r["title"], "text": r["q3_text"], "time_frame": r["timeframe"],
              "developments": [{"id": d, "what": devs[d]["dev"]["what"], "when": devs[d]["dev"].get("when"), "not_shown": devs[d]["dev"].get("not_shown")} for d in r["developments"]]}
             for r in rows]
    return f"""Last quarter's report (Q3) made the forecasts and recommendations below. Each comes with developments
reported this quarter. Your job is to set each Q3 item against what has been reported, part by part. You do not
grade Q3 and you do not rewrite it.

For each item, split what Q3 actually said into its 2 or 3 main claims, each COPIED EXACTLY from the Q3 title or text.
For each claim say what kind of evidence would show it, and whether a development this quarter gives that evidence.
Return ONE JSON object and nothing else:
{{"items": [{{"id": "<item id, copied>", "claims": [{{
    "part": "<4 to 25 words copied exactly from the Q3 title or text>",
    "needs": "availability" | "usage" | "event",
    "status": "evidence" | "open",
    "development": "<id of the development that bears on it, or \\"\\">",
    "phrase": "<4 to 30 words copied exactly from that development, or \\"\\">",
    "shows": "availability" | "usage" | "event" | ""}}]}}]}}

The three kinds:
{kinds}

Rules:
- A program checks every "part" against the Q3 text and every "phrase" against the development. Copy, do not paraphrase.
- A claim that something becomes standard, routine, widespread or adopted NEEDS "usage". A product launch, a pilot or
  an announcement SHOWS "availability" only. Say so honestly: needs "usage", shows "availability".
- "open" means nothing reported this quarter bears on that claim. Most claims of a long-range forecast are open.
- Use only the developments listed with the item.

Q3 ITEMS
{json.dumps(shown, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


MATCH = {"direct": "the reported fact is itself an instance of what the Q3 claim says",
         "early_signal": "the reported fact is a precursor or a related sign: it would be expected if the claim were coming true, but it is not the thing the claim describes",
         "unrelated": "the reported fact does not bear on this claim"}


def q3match_prompt(pairs):
    kinds = "\n".join(f'- "{k}": {v}' for k, v in MATCH.items())
    return f"""Each row below sets one claim from last quarter's report (Q3) beside one fact reported this quarter that
was offered as evidence on it. Say how the fact relates to the claim. Be strict. Examples: one trial is not "a wave
of trials"; a grant application, or accepting a grant abroad, is a sign of intent to move, not a relocation;
restored funding says nothing about researchers' confidence; a launch is not adoption.

{kinds}

Return ONE JSON object and nothing else: {{"matches": [{{"id": "<row id>", "relation": "direct" | "early_signal" | "unrelated"}}]}}

ROWS
{json.dumps(pairs, indent=1, ensure_ascii=False)}

Return ONLY the JSON object."""


def q3_pairs(devs, rows):
    out = []
    for r in lookback_verify(devs, rows, match=False):
        for c in r["claims"]:
            if c["phrase"]:
                out.append({"id": r["id"] + "|" + C.norm(c["part"])[:60], "q3_claim": c["part"], "q3_item": r["title"], "reported": c["phrase"], "from": devs[c["ref"]]["dev"]["what"]})
    return out


def lookback_verify(devs, rows, match=True):
    """Code decides what stands. A claim is printed only if it is in the Q3 item word for word. Evidence is printed only
    if its phrase is in the development word for word and the development is not older than the Q3 report. Evidence of
    availability for a claim that needs usage is printed as that, and the claim stays open."""
    gate = __import__("gate")
    raw = {}
    for r in replies("lookback"):
        raw.update({x.get("id"): x for x in S.salvage_list(r, "items") if isinstance(x, dict)})
    rel = {}
    if match:
        for rp in replies("q3match"):
            rel.update({x.get("id"): x.get("relation") for x in S.salvage_list(rp, "matches") if isinstance(x, dict)})
    cut, out = cutoff(), []
    for r in rows:
        q3n = C.norm(r["title"] + " " + r["q3_text"])
        claims = []
        for c in (raw.get(r["id"]) or {}).get("claims") or []:
            if not isinstance(c, dict):
                continue
            part = C.norm(c.get("part"))
            if len(part.split()) < 4 or part not in q3n or any(C.norm(x["part"]) == part for x in claims):
                continue
            needs = c.get("needs") if c.get("needs") in SHOWS else "event"
            ref, ph = c.get("development"), C.norm(c.get("phrase"))
            ev = c.get("status") == "evidence" and ref in r["developments"] and len(ph.split()) >= 4 and ph in C.norm(ev_text(devs[ref]["dev"]))
            when = str(devs[ref]["dev"].get("when") or "") if ev else ""
            if ev and re.match(r"20\d\d-\d\d", when) and when[:7] < r["q3_date"][:7]:
                ev = False                 # it happened before Q3 was written
            shows = c.get("shows") if c.get("shows") in SHOWS else "availability"
            state = "open" if not ev else "availability only" if needs == "usage" and shows != "usage" else "evidence"
            if ev and match:               # a second look decides whether the fact is the thing itself; no answer counts as a signal only
                key = "lookback." + r["id"] + "|" + part[:60]
                how = next((d["relation"] for d in decisions().values() if d.get("decision") == "q3" and d.get("key") == key), rel.get(key))
                if how == "unrelated":
                    ev, state = False, "open"
                elif how != "direct" and state == "evidence":
                    state = "early signal"
            claims.append({"part": str(c["part"]).strip(), "needs": needs, "state": state, "ref": ref if ev else "", "phrase": str(c.get("phrase") or "").strip() if ev else ""})
        if not claims:
            continue
        claims = claims[:3]
        n_ev = sum(1 for c in claims if c["state"] == "evidence")
        n_av = sum(1 for c in claims if c["state"] == "availability only")
        n_sig = sum(1 for c in claims if c["state"] == "early signal")
        label = (f"direct evidence on {n_ev} of {len(claims)} parts" if n_ev else "no direct evidence on any part") + (f"; {n_sig} early signal{'s' if n_sig != 1 else ''}" if n_sig else "") \
            + (f"; {n_av} shown as available, not as in use" if n_av else "")
        out.append({"id": "lookback." + r["id"], "topic": r["topic"], "kind": r["kind"], "title": r["title"], "q3_text": r["q3_text"], "timeframe": r["timeframe"],
                    "horizon": horizon(r["timeframe"], r["q3_date"], cut), "label": label, "claims": claims[:3]})
    return out


# ------------------------------------------------------------------ speculative scenarios the chapters already hold

def speculative_rows(devs, on_brief, dropped):
    spec = []
    for n in TOPICS:
        d = os.path.join(IN, f"t{n}")
        op, oc = os.path.join(d, "outliers.json"), os.path.join(d, "outliers_checks.json")
        if os.path.exists(op) and os.path.exists(oc):
            ok = {x["id"] for x in json.load(open(oc, encoding="utf8"))["scenarios"] if x["ok"]}
            for s in json.load(open(op, encoding="utf8")):
                if s.get("id") in ok and f"speculative.t{n}.{s['id']}" not in dropped:
                    rests = [f"t{n}:{x}" for x in s.get("rests_on") or [] if f"t{n}:{x}" in devs]
                    spec.append({"id": f"speculative.t{n}.{s['id']}", "topic": n, "title": s["title"], "starts_from": s.get("trajectory") or "",
                                 "mechanism": s.get("mechanism") or "", "endpoint": s.get("endpoint") or "", "watch_for": s.get("early_warning") or "",
                                 "time_horizon": s.get("time_horizon") or "", "developments": rests, "touches_brief": bool(set(rests) & on_brief)})
    chosen, seen = [], set()
    for s in sorted(spec, key=lambda s: not s["touches_brief"]):
        if s["topic"] not in seen and len(chosen) < 3:
            chosen.append(s); seen.add(s["topic"])
    return chosen


# ------------------------------------------------------------------ build: a pure function of the inputs, the saved replies and the editor's decisions

def decisions():
    return (load("decisions.json") or {}).get("decisions") or {}


def build(save_it=True):
    """Assemble brief.json. Nothing here calls a model, and nothing depends on the date, so the same inputs, replies and
    decisions always give the same brief. render_brief.py rebuilds and compares, which is how a hand edit to brief.json
    is caught."""
    gate = __import__("gate")
    devs, picked = all_devs(), load("picked.json")
    if not picked or not replies("write"):
        raise SystemExit("run pick and write first")
    revise, dropped = collections.defaultdict(list), set()
    for d in decisions().values():
        if d.get("decision") == "revise" and str(d.get("text") or "").strip():
            revise[d["item"]].append(d)
        if d.get("decision") == "drop":
            dropped.add(d["item"])
    deals, rejected = deals_verify(devs)
    stories, failed, texts = stories_raw(devs, picked, revise, deals)
    on_brief = {r for s in stories for r in s["developments"]}
    p1, p1_problems = page1_raw(devs, stories, deals, revise)
    if p1_problems:
        failed["page_one"] = p1_problems
    look = lookback_verify(devs, lookback_rows(devs, on_brief))
    spec = speculative_rows(devs, on_brief, dropped)

    numbering = {}
    def renumber(n, text):                # this brief's own source numbers, in page order
        def sub(m):
            key = (n, int(m.group(1)))
            if key not in numbering:
                numbering[key] = len(numbering) + 1
            return f"[{numbering[key]}]"
        return C.CITE.sub(sub, str(text or ""))
    def cite(ref):
        return renumber(devs[ref]["topic"], "".join(f"[{a}]" for a in sorted(C.evidence_ns(devs[ref]["dev"]))[:2]))
    def use(ref):
        texts[ref] = ev_text(devs[ref]["dev"])

    if p1:
        for pt in p1["points"] + [p1["wiley"]]:
            pt["cites"] = "".join(f"[{k}]" for k in dict.fromkeys(C.CITE.findall("".join(cite(r) for r in pt["developments"]))))      # each source number once
        for r in p1["developments"]: use(r)
    for s in stories:
        for x in s["reported"]:
            n = x.pop("topic")
            x["text"], x["limit"] = renumber(n, x["text"]), renumber(n, x["limit"])
        b = s["basis"]
        b["cites"] = cite(b["development"]) if b["development"] in devs and b["phrase"] else ""
        def short(r):                     # the related report, cut at a sentence end, with its source numbers in this brief's numbering
            full = renumber(devs[r]["topic"], devs[r]["dev"]["what"]) if C.CITE.search(devs[r]["dev"]["what"]) else devs[r]["dev"]["what"].rstrip() + " " + cite(r)
            out = ""
            for x in sentences(full):
                if out and len(out) + len(x) > 330:
                    break
                out = (out + " " + x).strip()
            return out
        s["related_shown"] = [{"ref": r, "cites": "", "when": str(devs[r]["dev"].get("when") or ""),
                               "kind": "Background" if devs[r].get("background") and not devs[r].get("in_quarter") else "Official source" if devs[r].get("background") else "Also reported",
                               "text": short(r)} for r in s["related"]]
    for d in deals:
        d["cites"] = cite(d["ref"]); use(d["ref"])
    for r in look:
        for c in r["claims"]:
            c["cites"] = cite(c["ref"]) if c["ref"] else ""
            if c["ref"]: use(c["ref"])
    reused = []
    for s in spec:
        s["starts_from"] = renumber(s["topic"], s["starts_from"])
        reused.append({"id": s["id"], "kind": "speculative scenario, labelled as not a forecast", "fields": [["starts_from", C.CITE.sub("", s["starts_from"])]], "developments": s["developments"]})
        for r in s["developments"]: use(r)
    refs = []
    for (n, a), k in sorted(numbering.items(), key=lambda x: x[1]):
        row = topic_data(n)[1].get(a) or {}
        refs.append({"n": k, "title": row.get("title"), "source": row.get("source") or domain(row.get("uri")), "date": row.get("date"), "uri": row.get("uri"),
                     "topic": n, "article": a})          # which stored article this printed number is: check_export.py reads its text
    brief = {"question": QUESTION, "cutoff": cutoff(), "page_one": p1, "stories": stories, "deals": deals, "lookback": look, "speculative": spec, "reused": reused,
             "references": refs, "developments": texts, "coverage": picked["coverage"], "failed_code_checks": failed,
             "deal_records_rejected": len(rejected),
             "counts": {"topics": len(TOPICS), "sources_read": sum(len(topic_data(n)[1]) for n in TOPICS), "developments": sum(1 for x in devs.values() if not x.get("background")),
                        "recovered": sum(1 for x in devs.values() if x.get("recovered")), "background_sources": len(background()),
                        "articles_read_again": sum(len(recover_candidates(n)) for n in TOPICS), "first_reading_chars": C.ARTICLE_CHARS}}
    brief["printed_text"] = printed(brief)
    if save_it:
        save("brief.json", brief)
        save("deals_rejected.json", rejected)
        print(json.dumps({"stories": len(stories), "failed_code_checks": failed, "page_one": bool(p1) and not p1_problems,
                          "page_one_developments": len(p1["developments"]) if p1 else 0, "deal_rows": len(deals), "deal_records_rejected": len(rejected),
                          "lookback_rows": len(look), "speculative": len(spec), "references": len(refs),
                          "likelihoods": dict(collections.Counter(s["likelihood"] for s in stories))}, indent=1))
    return brief


def printed(b):
    """The brief as plain text, in page order: what the reviewer replay reads."""
    L = ["# THE QUESTION", b["question"]]
    p = b.get("page_one")
    if p:
        L += ["Our answer: " + p["answer"]] + ["Rests on: " + x["text"] + " " + x["cites"] for x in p["points"]]
        L += [f"Where {CLIENT} stands: " + p["wiley"]["text"] + " " + p["wiley"]["cites"], f"Decision for {CLIENT}: " + p["decision"]["text"], "First step: " + p["decision"]["first_step"]]
    for s in b["stories"]:
        L += ["# " + s["title"], "Reported this quarter: " + " ".join(x["text"] for x in s["reported"]),
              "What the sources do not establish: " + " ".join(x["limit"] for x in s["reported"]),
              *[f"{x['kind']}: {x['text']}" for x in s.get("related_shown", [])],
              f"Our reading for {CLIENT}: " + s["reading"], "What could follow: " + s["forecast"], f"Event to check by {s['by']}: {s['event']}",
              f"Likelihood: {s['likelihood']}. {s['why']}" + (f" Rests on: \"{s['basis']['phrase']}\" {s['basis']['cites']}" if s["basis"]["phrase"] else ""),
              f"If it happens, for {CLIENT}: " + s["impact"], f"Decision for {CLIENT}: " + s["action"]]
    L.append("# AI PRODUCTS, PARTNERSHIPS, LICENCES AND PILOTS REPORTED THIS QUARTER")
    L += [f"{d['party']}{' with ' + d['counterparty'] if d['counterparty'] else ''} ({d['type']}{(', dated ' + d['when'] + (', before this quarter' if d.get('earlier') else '')) if d.get('when') else ''}): \"{d['arrangement']}\" {d['cites']} Reader interface run by: {d['operator'] or 'not stated'}. Status: {STATUS_TEXT[d.get('status') or '']}{(' (“' + d['status_phrase'] + '”)') if d.get('status') else ''}. "
          f"Content: {d['content'] or 'not disclosed'}. Attribution or link-back terms: {d['terms'] or 'not disclosed'}." for d in b["deals"]]
    L.append("# SINCE THE Q3 REPORT")
    for r in b["lookback"]:
        L.append(f"{r['title']} ({r['kind']}; {r['label']}). {r['horizon']}")
        for c in r["claims"]:
            L.append(f"Q3 said: \"{c['part']}\". " + (("Early signal, not the thing itself" if c["state"] == "early signal" else "Reported since") + f": \"{c['phrase']}\" {c['cites']}" + (" This shows availability, not routine use." if c["state"] == "availability only" else "")
                                                      if c["phrase"] else "Still open: nothing reported this quarter bears on it."))
    L.append("# SPECULATIVE SCENARIOS (unlikely by design, not forecasts)")
    L += [f"{s['title']}. Starts from: {s['starts_from']} {s['mechanism']} {s['endpoint']} Watch for: {s['watch_for']}" for s in b["speculative"]]
    return "\n".join(x for x in L if x and x.strip())


# ------------------------------------------------------------------ the reasoning check as flags for an editor

def status():
    """Where every model-written item stands. An item is covered when a check result on disk was made for exactly its
    text AND exactly its evidence (two full passes, or a later recheck). A flag is one sentence the check objected to.
    It is consequential when the objection is of a hard type, or when both passes raised it. A consequential flag
    blocks the final export until an editor approves the sentence as it stands; a revised sentence is a new sentence
    and is checked again."""
    gate = __import__("gate")
    items, texts = gate.brief_items()
    hardset = set(gate.E.HARD) | set(gate.BRIEF_TYPES)
    kinds = {**gate.E.TYPES, **gate.BRIEF_TYPES}
    p = {k: {it["id"]: it for it in (load(f"gate_pass{k}.json") or {"items": []})["items"]} for k in (1, 2)}
    names = sorted((f for f in os.listdir(OUT) if re.fullmatch(r"gate_recheck\d+\.json", f)), key=lambda f: int(re.search(r"\d+", f).group(0)))
    rechecks = [{it["id"]: it for it in load(f)["items"]} for f in names]
    dec, flags, uncovered = decisions(), [], []
    for it in items:
        same = lambda x: bool(x) and x["sha"] == it["sha"] and x.get("ev") == it["ev"]
        if same(p[1].get(it["id"])) and same(p[2].get(it["id"])):
            src = [("pass 1", p[1][it["id"]]), ("pass 2", p[2][it["id"]])]
        else:
            r = next((r[it["id"]] for r in reversed(rechecks) if same(r.get(it["id"]))), None)
            src = [("recheck", r)] if r else None
        if not it["sentences"]:
            continue
        if src is None:
            uncovered.append(it["id"]); continue
        # Each sentence is judged once for a given evidence: by the first result that saw it in this wording. A later
        # recheck of the item (an editor revised another sentence) does not reopen it. Before this rule one recheck could
        # raise a new objection to a sentence nobody had changed, so the editor's work never ended.
        first, order = {}, []
        if p[1].get(it["id"], {}).get("ev") == it["ev"] and p[2].get(it["id"], {}).get("ev") == it["ev"]:
            order.append([("pass 1", p[1][it["id"]]), ("pass 2", p[2][it["id"]])])
        order += [[("recheck", r[it["id"]])] for r in rechecks if r.get(it["id"], {}).get("ev") == it["ev"]]
        for group in order:
            seen = {}
            for name, res in group:
                sents = {x["s"]: x for x in res["sentences"]}
                for x in sents.values():
                    seen.setdefault((x["field"], x["text"]), [])
                for o in res["counted"]:
                    x = sents[int(o["s"])]
                    seen[(x["field"], x["text"])].append({**o, "pass": name})
            if len(group) == 2:               # a sentence must be in both passes to be settled by them
                both = [{(x["field"], x["text"]) for x in res["sentences"]} for _, res in group]
                seen = {k: v for k, v in seen.items() if k in both[0] and k in both[1]}
            for k, v in seen.items():
                first.setdefault(k, v)
        by_sent = collections.defaultdict(list)
        for x in it["sentences"]:
            for o in first.get((x["field"], x["text"]), []):
                by_sent[(x["field"], x["text"])].append(o)
        for (field, text), obs in by_sent.items():
            fid = hashlib.sha256(f"{it['id']}|{field}|{text}|{it['ev']}".encode("utf8")).hexdigest()[:10]
            d = dec.get(fid) or {}
            hard = any(o["type"] in hardset for o in obs)
            flags.append({"flag": fid, "item": it["id"], "field": field, "sentence": text, "consequential": hard or len({o["pass"] for o in obs}) == 2,
                          "raised_in": sorted({o["pass"] for o in obs}), "decision": d.get("decision") or "", "by": d.get("by") or "", "note": d.get("note") or "",
                          "objections": [{"disputed": o["item_phrase"], "type": o["type"], "meaning": kinds[o["type"]], "needs": o["needs"], "evidence_id": o.get("evidence_id") or "",
                                          "evidence_phrase": o.get("evidence_phrase") or "", "pass": o["pass"]} for o in obs]})
    undecided = [f["flag"] for f in flags if f["consequential"] and f["decision"] != "approve"]
    return {"items": len(items), "uncovered": uncovered, "flags": flags, "undecided": undecided,
            "approved": [f["flag"] for f in flags if f["decision"] == "approve"], "texts": texts}


def flags():
    """Free. Writes review.json and review.html: every flag with the disputed wording, the evidence and the reason."""
    import html as H
    st = status()
    b = load("brief.json")
    title = {s["id"]: s["title"] or s["name"] for s in b["stories"]}
    title.update({s["id"] + ".headline": (s["title"] or s["name"]) + " (headline and event)" for s in b["stories"]})
    e = H.escape
    def mark(text, phrases):
        out = e(text)
        for ph in sorted({p for p in phrases if p}, key=len, reverse=True):
            i = out.lower().find(e(ph).lower())
            if i >= 0:
                out = out[:i] + "<mark>" + out[i:i + len(e(ph))] + "</mark>" + out[i + len(e(ph)):]
        return out
    rows = sorted(st["flags"], key=lambda f: (not f["consequential"], f["item"]))
    P = ["<!doctype html><html lang='en'><head><meta charset='utf-8'><title>Executive brief: flags for the editor</title>",
         "<style>body{font:15px/1.5 Georgia,serif;max-width:54rem;margin:2rem auto;padding:0 1rem;color:#1f2937}h1,h2,h3{font-family:Helvetica,Arial,sans-serif;color:#1a1f36}"
         ".f{border:1px solid #d1d5db;border-left:6px solid #e03e7a;padding:.6rem 1rem;margin:1.2rem 0}.n{border-left-color:#9ca3af}.ok{border-left-color:#0f766e}"
         ".l{font:700 .72rem Helvetica,Arial,sans-serif;letter-spacing:.06em;text-transform:uppercase;color:#0f766e;margin:.7rem 0 .1rem}mark{background:#fde68a}"
         "code{background:#f3f4f6;padding:.1rem .3rem;font-size:.85rem}.m{color:#6b7280;font-size:.88rem}</style></head><body>",
         "<h1>Executive brief: flags for the editor</h1>",
         f"<p>The reasoning check read every judgment sentence against the evidence it rests on, twice. It does not change the brief. It raised "
         f"<strong>{len(rows)}</strong> flags; <strong>{sum(f['consequential'] for f in rows)}</strong> need a decision before the brief can be exported as final, "
         f"and <strong>{len(st['undecided'])}</strong> of those are still open. A flag is a pointer, not a verdict: the check is a model and the two passes do not always agree.</p>",
         "<p class='m'>To keep a sentence as it stands: <code>brief.py decide &lt;flag&gt; approve --by &lt;your name&gt;</code>. To change it: "
         "<code>brief.py decide &lt;flag&gt; revise --text \"...\" --by &lt;your name&gt;</code>, then <code>run_brief.py</code>, which rebuilds the brief and checks the new sentence.</p>"]
    if st["uncovered"]:
        P.append("<p><strong>Not yet checked in their current wording:</strong> " + e(", ".join(st["uncovered"])) + "</p>")
    for f in rows:
        cls = "f ok" if f["decision"] == "approve" else "f" if f["consequential"] else "f n"
        where = title.get(f["item"], f["item"])
        P.append(f"<div class='{cls}'><h3>{e(where)} · {e(f['field'])}</h3><p class='m'>flag <code>{f['flag']}</code> · raised in {e(', '.join(f['raised_in']))} · "
                 + ("needs a decision" if f["consequential"] and f["decision"] != "approve" else f"approved by {e(f['by'])}" if f["decision"] == "approve" else "a note; no decision needed") + "</p>")
        P.append("<div class='l'>The sentence, disputed wording marked</div><p>" + mark(f["sentence"], [o["disputed"] for o in f["objections"]]) + "</p>")
        for o in f["objections"]:
            P.append(f"<div class='l'>Why it was flagged ({e(o['pass'])})</div><p>{e(o['meaning'][0].upper() + o['meaning'][1:])}. {e(o['needs'])}</p>")
            if o["evidence_id"] in st["texts"]:
                P.append(f"<div class='l'>The evidence ({e(o['evidence_id'])})</div><p class='m'>" + mark(st["texts"][o["evidence_id"]], [o["evidence_phrase"]]) + "</p>")
        P.append("</div>")
    P.append("</body></html>")
    open(path("review.html"), "w", encoding="utf8").write("\n".join(P))
    save("review.json", {k: st[k] for k in ("items", "uncovered", "flags", "undecided", "approved")})
    print(json.dumps({"items_checked": st["items"] - len(st["uncovered"]), "items_not_checked_in_current_wording": st["uncovered"], "flags": len(rows),
                      "need_a_decision": sum(f["consequential"] for f in rows), "still_open": len(st["undecided"]), "approved": len(st["approved"]),
                      "review_page": path("review.html")}, indent=1))
    for f in rows:
        if f["consequential"]:
            print("  ", f["flag"], f["item"], f["field"], "|", f["decision"] or "OPEN", "|", f["sentence"][:110])


def decide(flag, decision, text, by, note):
    """Record an editor's decision on a flag. Nothing is changed here: build() applies revisions."""
    if not by:
        raise SystemExit("say who decides: --by <name>")
    st = status()
    d = load("decisions.json") or {"decisions": {}}
    todo = [f for f in st["flags"] if f["consequential"] and f["decision"] != "approve"] if flag == "all" else [f for f in st["flags"] if f["flag"] == flag]
    if not todo:
        raise SystemExit("no such open flag; see review.html")
    if decision == "revise" and (flag == "all" or not str(text or "").strip()):
        raise SystemExit("revise takes one flag and --text with the new sentence")
    if decision == "drop" and any(not f["item"].startswith("speculative.") for f in todo):
        raise SystemExit("only a speculative scenario can be dropped; revise or approve a sentence")
    for f in todo:
        d["decisions"][f["flag"]] = {"decision": decision, "text": str(text or "").strip(), "by": by, "note": note or "", "item": f["item"], "field": f["field"],
                                     "sentence": f["sentence"], "at": datetime.datetime.now().isoformat(timespec="seconds")}
    save("decisions.json", d)
    print(json.dumps({"recorded": len(todo), "decision": decision, "by": by, "next": "run_brief.py" if decision != "approve" else "run_brief.py (renders the final brief when no flag is open)"}))


def editor(kind, by, note, **f):
    """An editor's decision that is not an answer to a flag. Recorded in decisions.json like the others; build() applies it.
      edit    replace one sentence of a judgment field (the item is then checked again)
      unlist  take a news report off a story page when an official source on the page says the same thing more exactly
      q3      overrule how a reported fact relates to a Q3 claim: direct, early_signal or unrelated"""
    if not by:
        raise SystemExit("say who decides: --by <name>")
    d = load("decisions.json") or {"decisions": {}}
    rec = {"by": by, "note": note or "", "at": datetime.datetime.now().isoformat(timespec="seconds"), **f}
    if kind == "edit":
        b = load("brief.json")
        st = next((s for s in b["stories"] if s["id"] == f["item"]), None)
        if not st or f["field"] not in STORY_FIELDS or f["sentence"] not in st[f["field"]]:
            raise SystemExit("that sentence is not in that field of that story as it now reads")
        rec["decision"] = "revise"
    elif kind == "unlist":
        rec["decision"] = "unlist"
    else:
        if f["relation"] not in MATCH:
            raise SystemExit("relation must be direct, early_signal or unrelated")
        rec["decision"] = "q3"
    d["decisions"][kind + ":" + fp(f)[:10]] = rec
    save("decisions.json", d)
    print(json.dumps({"recorded": kind, "by": by}))


def recheck(model, dry_run):
    """Paid, small: one check of the items whose text or evidence no result on disk covers (an editor revised them, or
    an input changed)."""
    gate = __import__("gate")
    st = status()
    items, texts = gate.brief_items()
    todo = [it for it in items if it["id"] in set(st["uncovered"])]
    if not todo:
        print("every item is covered by a check of its current text and evidence"); return
    k = 1 + len([f for f in os.listdir(OUT) if re.fullmatch(r"gate_recheck\d+\.json", f)])
    if len(todo) <= gate.GROUP:           # one small group needs less room for the reply, so less money is set aside for it
        gate.MAX_OUTPUT = 14000 if len(todo) > 5 else 10000
    gate.run_pass(todo, texts, OUT, f"gate_recheck{k}", 0, model, dry_run, extra=gate.BRIEF_TYPES)


def main():
    paths.enter_site()
    ap = argparse.ArgumentParser()
    ap.add_argument("what", choices=["freeze", "recover", "stories", "missed", "pick", "deals", "dealstatus", "write", "page1", "lookback", "q3match", "build", "flags", "decide", "recheck", "status"])
    ap.add_argument("n", nargs="?")
    ap.add_argument("decision", nargs="?", choices=["approve", "revise", "drop"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--fake", action="store_true")
    ap.add_argument("--text"); ap.add_argument("--by"); ap.add_argument("--note")
    ap.add_argument("--model", default="claude-opus-5-5")
    a = ap.parse_args()
    if a.what == "freeze":
        freeze(a.n)
    elif a.what == "recover":
        recover(int(a.n), a.model, a.dry_run)
    elif a.what == "q3match":
        devs, picked = all_devs(), load("picked.json")
        deals = deals_verify(devs)[0]
        rows = lookback_rows(devs, {r for s in stories_raw(devs, picked, {}, deals)[0] for r in s["developments"]})
        pairs = q3_pairs(devs, rows)
        prompt = q3match_prompt(pairs)
        if a.dry_run:
            print(json.dumps({"matches_to_judge": len(pairs), "worst_case_usd": round(S.worst_case(prompt, a.model, 8000), 2)})); return
        name = fresh("q3match", fp([pairs, "rules 2"]))
        if pairs and not os.path.exists(path(name + "_reply.txt")):
            reply, row = S.call(prompt, model=a.model, step="brief q3 match", n=0, max_output=8000)
            if row["finish_reason"] != "stop":
                raise SystemExit("the reply was cut off; nothing was saved")
            open(path(name + "_reply.txt"), "w", encoding="utf8").write(reply)
        out = lookback_verify(devs, rows)
        print(json.dumps({"matches_judged": len(pairs), "labels": [r["label"] for r in out]}, indent=1))
    elif a.what == "stories":
        n = int(a.n)
        devs = topic_data(n)[0]["developments"] + load(f"recovered_t{n}.json", [])
        if a.fake:
            save(f"stories_t{n}.json", fake_stories(n, devs)); print("stand-in stories written for topic", n); return
        prompt = stories_prompt(n, devs)
        if a.dry_run:
            print(json.dumps({"topic": n, "developments": len(devs), "prompt_chars": len(prompt), "worst_case_usd": round(S.worst_case(prompt, a.model, 12000), 2)})); return
        reply, row = S.call(prompt, model=a.model, step="brief stories", n=n, max_output=12000)
        os.makedirs(OUT, exist_ok=True)
        open(path(f"stories_t{n}_reply.txt"), "w", encoding="utf8").write(reply)
        if row["finish_reason"] != "stop":
            raise SystemExit("the reply was cut off; no stories file was written")
        st = clean_stories(n, S.salvage_list(reply, "stories"), devs)
        save(f"stories_t{n}.json", st)
        print(json.dumps({"topic": n, "stories": len(st), "tags": dict(collections.Counter(t for s in st for t in s["tags"]))}))
    elif a.what == "missed":
        missed()
    elif a.what == "pick":
        pick()
    elif a.what == "deals":
        devs = all_devs()
        # Only developments not asked about before are sent (a new source costs cents, not the whole table again). More
        # than half new, or no record of what was asked, means one full call, and the replies before it stop counting.
        meta = load("deals_meta.json") or {}
        cands = deal_candidates(devs)
        covered = meta.get("covered") or {}
        new = [r for r in cands if covered.get(r) != fp(devs[r]["dev"]["what"])]
        full = not covered or len(new) > len(cands) / 2
        ask = cands if full else new
        room = 12000 if full else min(12000, 2000 + 700 * len(ask))
        if a.dry_run:
            print(json.dumps({"candidate_developments": len(cands), "to_ask_about": len(ask) if ask and (full or new) else 0,
                              "worst_case_usd": round(S.worst_case(deals_prompt(devs, ask), a.model, room), 2) if new else 0})); return
        if new:
            g = generations("deals")
            gen = g[-1][0] + 1 if g else 1
            name = "deals" if gen == 1 else f"deals_g{gen}"
            reply, row = S.call(deals_prompt(devs, ask), model=a.model, step="brief deals", n=0, max_output=room)
            if row["finish_reason"] != "stop":
                raise SystemExit("the reply was cut off; nothing was saved")
            os.makedirs(OUT, exist_ok=True)
            open(path(name + "_reply.txt"), "w", encoding="utf8").write(reply)
            save("deals_meta.json", {"base": gen if full else meta.get("base") or gen, "generation": gen,
                                     "covered": {**({} if full else covered), **{r: fp(devs[r]["dev"]["what"]) for r in ask}}})
        recs, rej = deals_verify(devs)
        print(json.dumps({"candidate_developments": len(deal_candidates(devs)), "records_kept": len(recs), "records_rejected": len(rej),
                          "wiley_rows": sum(1 for d in recs if WILEY.search(d["party"] + " " + d["counterparty"]))}))
        for d in recs:
            print("  ", d["type"], "|", d["party"], "|", d["counterparty"], "|", d["arrangement"][:90])
        if len(recs) < 2:
            raise SystemExit("fewer than two verified records: the comparison cannot be made")
    elif a.what == "dealstatus":
        devs = all_devs()
        recs, known = deals_verify(devs)[0], deal_status(devs)
        todo = [{"development": d["ref"], "arrangement": d["arrangement"], "development_text": devs[d["ref"]]["dev"]["what"], "dated": d["when"]}
                for d in recs if (d["ref"], C.norm(d["arrangement"])) not in known]
        if a.dry_run or not todo:
            print(json.dumps({"records_without_a_status": len(todo), "worst_case_usd": round(S.worst_case(dealstatus_prompt(devs, todo), a.model, 3000), 2) if todo else 0})); return
        g = generations("dealstatus")
        name = "dealstatus" if not g else f"dealstatus_g{g[-1][0] + 1}"
        reply, row = S.call(dealstatus_prompt(devs, todo), model=a.model, step="brief dealstatus", n=0, max_output=3000)
        if row["finish_reason"] != "stop":
            raise SystemExit("the reply was cut off; nothing was saved")
        open(path(name + "_reply.txt"), "w", encoding="utf8").write(reply)
        for d in deals_verify(devs)[0]:
            print("  ", d["status"] or "not stated", "|", d["party"], "|", d["counterparty"], "|", d["status_phrase"])
    elif a.what == "write":
        devs, picked = all_devs(), load("picked.json")
        deals = deals_verify(devs)[0]
        built = stories_raw(devs, picked, {}, deals)[0]
        rel = {s["id"]: s["related"] for s in built}
        # A story is written again when its evidence (what the page shows and what else bears on it) or the writer's rules changed.
        now = {s["id"]: fp([s["developments"], s["related"], WRITE_RULES]) for s in built}
        meta = load("write_stories_meta.json") or {}
        todo = [s for s in built if meta.get(s["id"]) != now[s["id"]]]
        if not todo:
            print(json.dumps({"stories_to_write": 0})); return
        g = generations("write")
        name = "write" if not g else f"write_g{g[-1][0] + 1}" if a.dry_run or not load("write_pending.json") else load("write_pending.json")["name"]
        ids = {s["id"] for s in todo}
        check = lambda: {k: v for k, v in stories_raw(devs, picked, {}, deals)[1].items() if k in ids}
        retry = lambda failed: write_prompt([s for s in todo if s["id"] in failed], devs, retry=failed, rel=rel)
        if not a.dry_run:
            save("write_pending.json", {"name": name})
        left = two_calls(write_prompt(todo, devs, rel=rel), check, retry, name, "brief write", a.model, 20000, a.dry_run)
        if left is None:
            print(json.dumps({"stories_to_write": len(todo)})); return
        if left:
            print(json.dumps(left, indent=1, ensure_ascii=False)); raise SystemExit("a story still fails its code checks after one retry")
        save("write_stories_meta.json", {**meta, **{i: now[i] for i in ids}})
        os.remove(path("write_pending.json"))
        print(json.dumps({"stories_written": len(todo), "with_related_evidence": sum(1 for s in todo if rel.get(s["id"])), "failed": 0}))
    elif a.what == "page1":
        devs, picked = all_devs(), load("picked.json")
        deals = deals_verify(devs)[0]
        stories = stories_raw(devs, picked, {}, deals)[0]
        name = "page1" if a.dry_run else fresh("page1", fp([offered(devs, stories, deals), [{k: d[k] for k in P1_TABLE} for d in deals], p1_last_quarter(devs, {r for s in stories for r in s["developments"]}), P1_RULES]))
        check = lambda: page1_raw(devs, stories, deals, {})[1]
        left = two_calls(page1_prompt(devs, stories, deals), check, lambda probs: page1_prompt(devs, stories, deals, retry=probs), name, "brief page one", a.model, 12000, a.dry_run)
        if left:
            print(json.dumps(left, indent=1, ensure_ascii=False)); raise SystemExit("page one still fails its code checks after one retry")
        if left is not None: print(json.dumps({"page_one": "written", "evidence_offered": len(offered(devs, stories, deals)), "of_which_not_in_the_top_ten": len(set(offered(devs, stories, deals)) - {r for s in stories for r in s["developments"]})}))
    elif a.what == "lookback":
        devs, picked = all_devs(), load("picked.json")
        rows = lookback_rows(devs, {r for s in stories_raw(devs, picked, {}, deals_verify(devs)[0])[0] for r in s["developments"]})
        prompt = lookback_prompt(devs, rows)
        if a.dry_run:
            print(json.dumps({"q3_items": len(rows), "worst_case_usd": round(S.worst_case(prompt, a.model, 12000), 2)})); return
        if not replies("lookback"):
            reply, row = S.call(prompt, model=a.model, step="brief lookback", n=0, max_output=12000)
            if row["finish_reason"] != "stop":
                raise SystemExit("the reply was cut off; nothing was saved")
            open(path("lookback_reply.txt"), "w", encoding="utf8").write(reply)
        out = lookback_verify(devs, rows)
        print(json.dumps({"q3_items_offered": len(rows), "rows_kept": len(out), "labels": [r["label"] for r in out]}, indent=1))
    elif a.what == "build":
        build()
    elif a.what == "flags":
        flags()
    elif a.what == "decide":
        decide(a.n, a.decision, a.text, a.by, a.note)
    elif a.what == "recheck":
        recheck(a.model, a.dry_run)
    elif a.what == "status":
        st = status()
        print(json.dumps({k: st[k] for k in ("items", "uncovered", "undecided", "approved")}, indent=1))


if __name__ == "__main__":
    main()
