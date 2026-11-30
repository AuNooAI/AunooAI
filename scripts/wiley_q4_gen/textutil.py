"""Sentence splitting shared by the brief, the reasoning check and the pruning step. No model, no database."""
import re

# A full stop after one of these is not the end of a sentence.
ABBREV = {"u.s", "u.k", "e.u", "dr", "mr", "mrs", "ms", "prof", "inc", "ltd", "co", "corp", "vs", "etc", "e.g", "i.e", "no",
          "st", "jr", "sr", "jan", "feb", "aug", "sept", "sep", "oct", "nov", "dec", "approx", "fig", "gov", "rep", "sen", "ph.d"}
_END = re.compile(r"[.!?][\"”’']?((?:\s*\[\d{1,3}\])*)\s+(?=[A-Z\"“‘(])")


def sentences(text):
    """Split into sentences. Citations that directly follow a full stop stay with the sentence before them.
    "U.S. Federal" and initials ("J. Smith") do not split."""
    text = (text or "").strip()
    out, start = [], 0
    for m in _END.finditer(text):
        before = text[start:m.start() + 1]
        last = re.split(r"\s", before.rstrip(".!?"))[-1].lower().strip("(\"“‘")
        if text[m.start()] == "." and (last in ABBREV or re.fullmatch(r"[a-z]", last)):
            continue
        out.append(text[start:m.end()].strip())
        start = m.end()
    if text[start:].strip():
        out.append(text[start:].strip())
    return out


def replace_sentence(text, old, new):
    """`text` with the one sentence `old` replaced by `new`. Returns None when `old` is not there exactly once as a
    whole sentence, a run of whole sentences, or the whole text: a few words from inside a sentence, a sentence inside
    a quotation, or a sentence that occurs twice is not replaced by guesswork."""
    text, old = str(text), str(old)
    if not old or text.count(old) != 1:
        return None
    i = text.index(old); j = i + len(old)
    if text.strip() != old.strip():
        starts, ends, at = set(), set(), 0
        for s_ in sentences(text):
            k = text.find(s_, at)
            if k < 0:
                return None
            starts.add(k); ends.add(k + len(s_)); at = k + len(s_)
        if i not in starts or j not in ends:
            return None
    return text[:i] + new + text[j:]


def open_flags(out_dir):
    """Sentences the reasoning check listed for an editor (sources_round_for_editor.json) that are still printed in the
    chapter or its cards and have no recorded decision in editor_decisions.json. A chapter with any of these is not final."""
    import json, os
    P = lambda f: os.path.join(out_dir, f)
    load = lambda f: json.load(open(P(f), encoding="utf8")) if os.path.exists(P(f)) else []
    decs = load("editor_decisions.json")
    decs = decs.get("decisions", []) if isinstance(decs, dict) else decs
    decided = {str(d.get(k) or "") for d in decs for k in ("old", "new")}
    printed = []

    def walk(x):
        if isinstance(x, str): printed.append(x)
        elif isinstance(x, dict): [walk(v) for v in x.values()]
        elif isinstance(x, list): [walk(v) for v in x]
    walk(load("chapter.json")); walk(load("cards.json"))
    return [f for f in load("sources_round_for_editor.json")
            if f["sentence"] not in decided and any(f["sentence"] in p for p in printed)]
