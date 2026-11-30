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
