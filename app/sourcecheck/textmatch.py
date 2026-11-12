"""Matching text against a page, all of it deterministic.

Four jobs live here, each ported from the one place it was already right:

* **Passages.** :func:`find_passage` is ``wiley_source_capture.find_passage``:
  a quote counts only as an exact substring of the body, with three recorded
  tolerances that do not change the words (whitespace, markdown marks such
  as links and emphasis, typographic quotes and dashes), case preserved,
  and a minimum of 20 characters. The returned span is always the page's
  own slice.
* **Datapoints.** :func:`figures_in` and :func:`values_in` are the number
  rules from saas ``foresight/grounding.py``: separators dropped, k / m /
  bn / trillion / lakh / crore expanded, percents and multipliers typed,
  years and small counts exempt, "four in five" read as 80%. Names use the
  fold-and-stem rule from ``deep_dive_facts`` ("India" for "Indian").
  Dates are parsed with dateparser; relative times ("earlier today") are
  flagged rather than matched.
* **Titles.** :func:`title_similarity` folds both titles, strips the site
  suffix publishers append after " | " or " - ", and scores them.
* **Regions.** :func:`is_title_line` and :func:`is_link_only_line` tell a
  headline and a link list (related stories, image lists) from body text.

Nothing here calls a model.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from datetime import date
from typing import Any, Dict, Iterator, List, Optional, Sequence, Set, Tuple

MIN_QUOTE_CHARS = 20


# ── folding ───────────────────────────────────────────────────────────────

def fold(s: Optional[str]) -> str:
    """Lower-case ASCII word tokens: accents stripped, punctuation gone. The underscore
    counts as punctuation, so markdown italics (``_Nature Photonics_``) fold to their words.
    Any other non-ASCII character becomes a space, so a Latin word next to Japanese or
    Chinese text stays a word of its own ("AIのJev" is "ai jev", not "aijev")."""
    decomposed = unicodedata.normalize("NFKD", s or "")
    plain = "".join(" " if ord(ch) > 127 else ch for ch in decomposed if not unicodedata.combining(ch)).lower()
    return " ".join(re.findall(r"[^\W_]+", plain))


def norm_quotes(s: Optional[str]) -> str:
    s = (s or "").replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    s = s.replace("—", "-").replace("–", "-").replace(" ", " ")
    return s


def term_in(term: str, folded: str) -> bool:
    t = fold(term)
    return bool(t) and f" {t} " in f" {folded} "


def term_in_or_stem(word: str, folded: str) -> bool:
    """term_in, or a word form of it: "India" for "Indian". Five letters at
    least, so "France" is still not "French"."""
    w = fold(word)
    if not w:
        return False
    if term_in(w, folded):
        return True
    if " " in w:
        return all(term_in_or_stem(part, folded) for part in w.split())
    return len(w) >= 5 and any(len(x) >= 5 and (x.startswith(w) or w.startswith(x)) and abs(len(x) - len(w)) <= 2
                               for x in folded.split())


# ── passages (from wiley_source_capture) ──────────────────────────────────

def _ws_map(text: str) -> Tuple[str, List[int]]:
    out, idx, prev_space = [], [], False
    for i, ch in enumerate(text):
        if ch.isspace():
            if prev_space:
                continue
            out.append(" ")
            prev_space = True
        else:
            out.append(ch)
            prev_space = False
        idx.append(i)
    return "".join(out), idx


_MD_LINK = re.compile(r"!?\[([^\]\n]*)\]\((?:[^()\s]|\([^()\s]*\))*(?:\s+\"[^\"\n]*\")?\)")
_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!>~|])")
_MD_EMPHASIS = re.compile(r"\*{1,3}|(?<![A-Za-z0-9])_{1,3}|_{1,3}(?![A-Za-z0-9])")


def markdown_view(text: str, keep_escaped_marks: bool = True) -> Tuple[str, List[int]]:
    text = text or ""
    out: List[str] = []
    idx: List[int] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "[!":
            m = _MD_LINK.match(text, i)
            if m:
                s = m.start(1)
                out.extend(m.group(1))
                idx.extend(range(s, s + len(m.group(1))))
                i = m.end()
                continue
        if ch == "\\":
            m = _MD_ESCAPE.match(text, i)
            if m:
                if keep_escaped_marks or m.group(1) not in "*_":
                    out.append(m.group(1))
                    idx.append(i + 1)
                i = m.end()
                continue
        if ch in "*_":
            m = _MD_EMPHASIS.match(text, i)
            if m and m.end() > i:
                i = m.end()
                continue
        out.append(ch)
        idx.append(i)
        i += 1
    return "".join(out), idx


_MD_LINK_TAIL = re.compile(r"\]\((?:[^()\s]|\([^()\s]*\))*(?:\s+\"[^\"\n]*\")?\)")


def _cover_markup(text: str, start: int, end: int) -> Tuple[int, int]:
    while start > 0 and text[start - 1] in "[*_":
        start -= 1
    if start > 0 and text[start - 1] == "!" and text[start:start + 1] == "[":
        start -= 1
    while True:
        m = _MD_LINK_TAIL.match(text, end)
        if m:
            end = m.end()
            continue
        if end < len(text) and text[end] in "*_" and (end + 1 >= len(text) or not text[end + 1].isalnum()):
            end += 1
            continue
        return start, end


def _occurrences(text: str, q: str) -> Iterator[Tuple[int, int, str]]:
    """(start, end, how) tier by tier: exact, whitespace, markdown, folded."""
    found = False
    pos = text.find(q)
    while pos >= 0:
        found = True
        yield pos, pos + len(q), "exact"
        pos = text.find(q, pos + 1)
    if found:
        return
    flat, idx = _ws_map(text)
    fq = re.sub(r"\s+", " ", q)
    pos = flat.find(fq)
    while pos >= 0:
        found = True
        yield idx[pos], idx[pos + len(fq) - 1] + 1, "whitespace"
        pos = flat.find(fq, pos + 1)
    if found:
        return
    for keep, cand in ((True, fq.strip()), (False, re.sub(r"\s+", " ", markdown_view(q, False)[0]).strip())):
        if len(cand) < MIN_QUOTE_CHARS:
            continue
        view, vidx = markdown_view(text, keep)
        vflat, widx = _ws_map(view)
        pos = vflat.find(cand)
        if pos < 0:
            continue
        while pos >= 0:
            yield (*_cover_markup(text, vidx[widx[pos]], vidx[widx[pos + len(cand) - 1]] + 1), "markdown")
            pos = vflat.find(cand, pos + 1)
        return
    # Typographic: curly quotes, dashes or a non-breaking space differ; every character
    # of every word is the same, case included. A quote is right or wrong; the only
    # differences forgiven anywhere in this function are ones that do not change the words.
    nflat, nq = norm_quotes(flat), norm_quotes(fq).strip()
    if len(nq) >= MIN_QUOTE_CHARS and len(nflat) == len(flat):
        pos = nflat.find(nq)
        while pos >= 0:
            yield idx[pos], idx[pos + len(nq) - 1] + 1, "typographic"
            pos = nflat.find(nq, pos + 1)


def find_passage(text: Optional[str], quote: Optional[str], skip=None) -> Optional[Dict[str, Any]]:
    """{quote, start, end, match} when the quote is in ``text``; else None.
    ``skip(passage)`` rejects an occurrence (a title line, a link list); the
    first occurrence it does not reject wins, else the first found."""
    q = (quote or "").strip()
    text = text or ""
    if len(q) < MIN_QUOTE_CHARS or not text:
        return None
    first = None
    for start, end, how in _occurrences(text, q):
        p = {"quote": text[start:end], "start": start, "end": end, "match": how}
        if skip is None:
            return p
        first = first or p
        try:
            if not skip(p):
                return p
        except Exception:  # noqa: BLE001
            return p
    return first


# ── regions: title lines and link-only lines ──────────────────────────────

def norm_line(s: Optional[str]) -> str:
    s = re.sub(r"[#*_`>\[\]()\"'“”‘’:;,.!?\-–—|]", " ", (s or "").lower())
    return " ".join(s.split())


def line_bounds(text: str, pos: int) -> Tuple[int, int]:
    ls = text.rfind("\n", 0, pos) + 1
    le = text.find("\n", pos)
    return ls, (len(text) if le < 0 else le)


def is_title_line(text: str, start: int, end: int, title: Optional[str], quote: Optional[str] = None) -> bool:
    nt = norm_line(title)
    if not nt:
        return False
    if quote and norm_line(quote) and norm_line(quote) in nt:
        return True
    ls, le = line_bounds(text, start)
    return end <= le and norm_line(text[ls:le]) == nt


_LIST_MARK = re.compile(r"^\s*(?:(?:[-*+•>]|\d{1,3}[.)])\s+)*")
_LINK_TEXT = r"(?:\\.|!\[[^\]\n]*\]\([^()\s]*\)|[^\]\n\\])*"
_ANY_LINK = r"!?\[" + _LINK_TEXT + r"\]\((?:[^()\s]|\([^()\s]*\))*(?:\s+\"(?:\\.|[^\"\n\\])*\")?\)"
_LINK_ONLY = re.compile(r"^(?:[*_]*" + _ANY_LINK + r"[*_]*[\s,;|/·•\-]*)+$")
_HEADING_MARK = re.compile(r"^#{1,6}\s+")
_TRAILING_BREAK = re.compile(r"[\s\\]+$")


def is_link_only_line(line: Optional[str]) -> bool:
    rest = _LIST_MARK.sub("", line or "", count=1).strip()
    rest = _HEADING_MARK.sub("", rest, count=1)
    rest = _LIST_MARK.sub("", rest, count=1)
    rest = _TRAILING_BREAK.sub("", rest).strip()
    return bool(rest) and bool(_LINK_ONLY.match(rest))


def link_only_ranges(text: str) -> List[Tuple[int, int]]:
    out, pos = [], 0
    for line in (text or "").split("\n"):
        if "](" in line and is_link_only_line(line):
            out.append((pos, pos + len(line)))
        pos += len(line) + 1
    return out


def overlaps(start: int, end: int, ranges: Sequence[Tuple[int, int]]) -> bool:
    return any(start < le and end > ls for ls, le in ranges)


# ── dates (regexes; the checks are below) ─────────────────────────────────

_RELATIVE_RE = re.compile(
    r"\b(?:earlier today|today|yesterday|tomorrow|this (?:week|month|year|morning|afternoon|evening)|"
    r"last (?:week|month|year|night)|next (?:week|month|year)|recently|hours? ago|days? ago|weeks? ago)\b",
    re.IGNORECASE)
_MONTH = (r"(?:January|February|March|April|May|June|July|August|September|October|November|December|"
          r"Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)")
_DATE_RE = re.compile(
    r"\b(?:"
    r"\d{1,2}(?:st|nd|rd|th)?\s+" + _MONTH + r"\.?(?:,?\s+\d{4})?"            # 17 September, 17 September 2026
    r"|" + _MONTH + r"\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?(?!\d)"      # September 17, September 17, 2026
    r"|" + _MONTH + r"\.?\s+\d{4}"                                              # September 2026
    r"|\d{4}-\d{2}-\d{2}"
    r"|\d{1,2}/\d{1,2}/\d{2,4}"
    r")\b")



# ── figures (from saas foresight/grounding) ───────────────────────────────

_YEAR_MIN, _YEAR_MAX = 1900, 2100
_NUMBER_RE = re.compile(
    r"(?<![\w.])(?:[$€£]\s?)?(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*"
    r"(%|percent|per cent|k\b|thousand|lakhs?|crores?|m\b|mn\b|million|b\b|bn\b|billion|tn\b|trillion|x\b)?",
    re.IGNORECASE,
)
_UNIT = {
    "k": 1_000, "thousand": 1_000, "lakh": 100_000, "lakhs": 100_000,
    "m": 1_000_000, "mn": 1_000_000, "million": 1_000_000,
    "crore": 10_000_000, "crores": 10_000_000,
    "b": 1_000_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000,   # "$189B" (wileytest, 9 Nov 2026)
    "tn": 1_000_000_000_000, "trillion": 1_000_000_000_000,
}
_RANGE_RE = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*(\d+(?:\.\d+)?)\s*(%|percent|per cent)?", re.IGNORECASE)
_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
             "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40,
             "fifty": 50, "hundred": 100}
_RATIO_RE = re.compile(
    r"\b(one|two|three|four|five|six|seven|eight|nine|ten|\d{1,3})\s+(?:in|out of)\s+"
    r"(two|three|four|five|six|seven|eight|nine|ten|\d{1,4})\b", re.IGNORECASE)
_WORD_NUM.update({"thirteen": 13, "fourteen": 14, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
                  "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90})
_WORD_TENS = ("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety")
_WORD_UNITS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
# A number written out, with its compound form read as one value: "Fifty-two" is 52, not 50
# and 2 (source check run 36, 12 Nov 2026). The compound alternative comes first so it wins.
_WORD_NUM_RE = re.compile(
    r"\b(?:(" + "|".join(_WORD_TENS) + r")[\s-](" + "|".join(_WORD_UNITS) + r")|(" + "|".join(_WORD_NUM) + r"))"
    r"(\s+and\s+a\s+half)?\b(\s*(?:%|percent|per cent))?", re.IGNORECASE)
_SINCE_YEAR_RE = re.compile(r"\bsince (?:the )?((?:19|20)\d)(\d)(s)?\b", re.IGNORECASE)
_HORIZON_RE = re.compile(
    r"\b(?:within|in|over|for|by)\s+(?:the\s+)?(?:next\s+|coming\s+)?\d{1,3}(?:\s*[-–]\s*\d{1,3})?\s+"
    r"(?:months?|years?|weeks?|quarters?)\b", re.IGNORECASE)
_CITATION_MARK_RE = re.compile(r"\[(?:[A-Z]{1,2}\d{1,4}(?:\s*,\s*[A-Z]{1,2}\d{1,4})*|\d{1,3}|E\d+)\]")


def canonical_numbers(text: str) -> List[Tuple[str, float, str]]:
    out = []
    for m in _NUMBER_RE.finditer(text or ""):
        raw_num, unit = m.group(1), (m.group(2) or "").lower()
        core = raw_num.replace(",", "")
        try:
            value = float(core)
        except ValueError:
            continue
        if unit in ("%", "percent", "per cent"):
            kind = "pct"
        elif unit == "x":
            kind = "x"
        else:
            kind = "n"
            value *= _UNIT.get(unit, 1)
        if kind == "n" and unit == "" and _YEAR_MIN <= value <= _YEAR_MAX and "." not in core and "," not in raw_num:
            continue
        if kind == "n" and unit == "" and value < 10 and "." not in core:
            continue
        out.append((m.group(0).strip(), value, kind))
    return out


def values_in(text: str) -> Set[Tuple[float, str]]:
    """Every value a source text can support, typed pct / x / n."""
    vals = {(round(v, 6), k) for _, v, k in canonical_numbers(text)}
    for m in _RATIO_RE.finditer(text or ""):
        a, b = m.group(1).lower(), m.group(2).lower()
        num = _WORD_NUM.get(a) if not a.isdigit() else int(a)
        den = _WORD_NUM.get(b) if not b.isdigit() else int(b)
        if num and den and num <= den:
            vals.add((round(100.0 * num / den, 6), "pct"))
    if re.search(r"\b(?:half|a half)\b", text or "", re.IGNORECASE):
        vals.add((50.0, "pct"))
    for m in _WORD_NUM_RE.finditer(text or ""):
        if m.group(1):
            v = float(_WORD_NUM[m.group(1).lower()] + _WORD_NUM[m.group(2).lower()])
        else:
            v = float(_WORD_NUM[m.group(3).lower()])
        v += 0.5 if m.group(4) else 0.0
        vals.add((v, "n"))
        if m.group(5):
            vals.add((v, "pct"))                       # "Fifty-two percent"
    now = date.today().year
    for m in _SINCE_YEAR_RE.finditer(text or ""):
        span = now - int(m.group(1) + m.group(2))
        if span > 0:
            vals.add((float(span), "n"))
            if m.group(3):
                vals.add((float(span // 10 * 10), "n"))
    for m in _RANGE_RE.finditer(text or ""):
        kind = "pct" if m.group(3) else "n"
        vals.add((float(m.group(1)), kind))
        vals.add((float(m.group(2)), kind))
    return vals


def figures_in(sentence: str) -> List[Tuple[str, Any, str]]:
    """Figures a generated sentence asserts: (raw, value, kind). A range is
    one figure whose value is the pair of its ends."""
    body = _CITATION_MARK_RE.sub(" ", sentence or "")
    body = _HORIZON_RE.sub(" ", body)
    # Dates are checked by dates_in; the day in "14 October 2026" is not a figure.
    body = _DATE_RE.sub(" ", body)
    out: List[Tuple[str, Any, str]] = []
    for m in _RANGE_RE.finditer(body):
        a, b = float(m.group(1)), float(m.group(2))
        if b <= a or (_YEAR_MIN <= a <= _YEAR_MAX and _YEAR_MIN <= b <= _YEAR_MAX):
            continue
        out.append((m.group(0).strip(), (a, b), "range_" + ("pct" if m.group(3) else "n")))
    body = _RANGE_RE.sub(lambda m: " " if float(m.group(2)) > float(m.group(1)) else m.group(0), body)
    return out + canonical_numbers(body)


def value_supported(value: Any, kind: str, pool: Set[Tuple[float, str]]) -> bool:
    if kind.startswith("range_"):
        base = kind[len("range_"):]
        a, b = value
        if base == "n" and a < 10 and b < 10 and float(a).is_integer() and float(b).is_integer():
            return True
        if value_supported(a, base, pool) or value_supported(b, base, pool):
            return True
        # A range written without its unit ("a range of 0.1 to 0.8") takes the unit from the
        # words before it, and the page writes both ends with theirs ("between 0.1 percentage
        # points and 0.8 percentage points"). Both ends must be there: one would be too loose.
        # Exactly, because the one-point tolerance on percentages would pass "0.1 to 0.9".
        return base == "n" and (round(float(a), 6), "pct") in pool and (round(float(b), 6), "pct") in pool
    for v, k in pool:
        if k != kind:
            continue
        if v == value:
            return True
        if value and abs(v - value) / max(abs(value), 1e-9) <= 0.02:
            return True
        if kind == "pct" and abs(v - value) <= 1.0:
            return True
    return False


# ── names ─────────────────────────────────────────────────────────────────

_ACRONYM_RE = re.compile(r"\b[A-Z][A-Za-z]*[A-Z]\d*[A-Za-z]*\b")
_PROPER_RE = re.compile(r"\b[A-Z][a-z]{2,}(?:\s+(?:of\s+|the\s+|&\s+)?[A-Z][a-z]{2,})*\b")
_COMMON_ACRONYMS = frozenset({
    "SaaS", "PaaS", "IaaS", "API", "APIs", "CVE", "CVEs", "CEO", "CEOs", "CTO", "CFO", "CISO", "CISOs", "IoT", "LLM",
    "LLMs", "SME", "SMEs", "MFA", "SOC", "GPU", "GPUs", "CPU", "VPN", "VPNs", "DDoS", "NGO", "NGOs", "GDP", "ESG",
    "B2B", "OEM", "KPI", "ROI", "SDK", "URL", "OT", "ICS", "EDR", "XDR", "AI", "US", "UK", "EU", "UN", "IT", "PR",
    "HR", "RSS", "PDF", "USD", "EUR", "GBP", "Q1", "Q2", "Q3", "Q4", "H1", "H2", "FY", "YoY", "QoQ", "GLP",
    "VC",
})
_CALENDAR = frozenset({"January", "February", "March", "April", "May", "June", "July", "August", "September",
                       "October", "November", "December", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday",
                       "Saturday", "Sunday"})
_COMMON_CAPS = frozenset({
    "The", "This", "These", "Those", "That", "With", "While", "When", "After", "Before", "Current", "Future",
    "Transition", "Horizon", "Security", "Data", "Cloud", "Enterprise", "Government", "Global", "National",
    "Federal", "State", "Industry", "Market", "Digital", "Public", "Private", "New", "North", "South", "East",
    "West", "American", "European", "Asian", "Chinese", "Indian", "Russian", "British", "However", "Meanwhile",
    "According", "Although", "Despite", "Since", "Because", "There", "Here", "They", "Their", "What", "Which",
    "Who", "Where", "Why", "How", "Its", "His", "Her", "Our", "Your", "Both", "Many", "Most", "Some", "Several",
    "Other", "Another", "Such", "Each", "Every", "First", "Second", "Third", "Last", "Next", "Also", "Yet", "But",
    "And", "For", "Not", "One", "Two", "Three", "Four", "Five", "Ten", "Company", "Report", "Study", "Research",
    "Analysis", "Group", "Team", "Agency", "Department", "Ministry", "University", "Institute", "Centre", "Center",
    "Earlier", "Later", "Today", "Yesterday", "Tomorrow", "Week", "Month", "Year",
    # titles and roles that precede a name
    "Chief", "Executive", "President", "Minister", "Director", "Officer", "Spokesperson", "Spokesman", "Spokeswoman",
    "Professor", "Doctor", "Senator", "Governor", "Prime", "General", "Secretary", "Chairman", "Chairwoman", "Chair",
    "Founder", "Analyst", "Analysts", "Officials", "Sources", "Researchers", "Police", "Court", "Judge",
})


def names_in(sentence: str) -> List[str]:
    """Distinctive names in a generated sentence: acronyms and capitalised
    runs, minus calendar words, everyday acronyms and sentence openers."""
    return [n for n, _ in name_runs(sentence)]


def name_runs(sentence: str) -> List[Tuple[str, str]]:
    """Each distinctive name with the capitalised run it came from, as written
    ("System Two Security" gives the name "System" and that run). The run is a
    second form to look for: dropping everyday words can cut a name apart."""
    body = _CITATION_MARK_RE.sub(" ", sentence or "")
    body = norm_quotes(body)
    quoted = [(m.start(), m.end()) for m in re.finditer(r'"[^"]{1,300}"', body)]
    terms: List[str] = []
    runs: Dict[str, str] = {}
    for m in _ACRONYM_RE.finditer(body):
        t = m.group(0)
        if t.endswith("s") and t[:-1] in _COMMON_ACRONYMS:
            continue                                   # "SOCs", "VCs": a plural of an everyday acronym
        if len(t) >= 3 and t not in _COMMON_ACRONYMS and t not in terms:
            terms.append(t)
            runs[t] = t
    for m in _PROPER_RE.finditer(body):
        t = m.group(0)
        words = [w for w in t.split() if w[:1].isupper()]
        if m.start() == 0 and len(words) == 1 and not words[0].isupper():
            # A lone capitalised word opening the sentence is usually just the
            # sentence start ("Shares fell"), not a name.
            if words[0] not in _ACRONYM_RE.findall(words[0]):
                continue
        words = [w for w in words if w not in _COMMON_CAPS and w not in _CALENDAR]
        if not words:
            continue
        if len(words) == 1 and not words[0].isupper() and any(a <= m.start() and m.end() <= b for a, b in quoted):
            # One title-case word inside a quoted phrase ("Intelligence area", the "Observe"
            # banner) is the phrase's capitalisation, not a name.
            continue
        # A sentence-opening common word followed by a name keeps the name only.
        t2 = " ".join(words)
        if t2 and t2 not in terms and t2 not in _COMMON_ACRONYMS:
            terms.append(t2)
            runs[t2] = t
    return [(t, runs.get(t, t)) for t in terms]


_HASHTAG_RE = re.compile(r"#([A-Za-z][A-Za-z0-9]{2,})")


def hashtag_forms(text: str) -> Tuple[str, set]:
    """Hashtags split into words, folded ("#BsidesLondon" gives "bsides london"), and
    each tag squashed ("bsideslondon"), so a name written as a hashtag is found."""
    words, squashed = [], set()
    for m in _HASHTAG_RE.finditer(text or ""):
        tag = m.group(1)
        words.append(fold(" ".join(re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|\d+", tag))))
        squashed.add(tag.lower())
    return " ".join(words), squashed


def short_form_in(name: str, text: str) -> Optional[str]:
    """A two-word name may appear by one of its words, as written with its capital
    ("Novo" for "Novo Nordisk", "Eberhardt" for "Kai Eberhardt"). Four letters at least,
    and never an everyday word."""
    words = name.split()
    if len(words) != 2:
        return None
    for w in words:
        if len(w) >= 4 and w not in _COMMON_CAPS and w not in _CALENDAR and re.search(rf"(?<![\w-]){re.escape(w)}(?![\w-])", text or ""):
            return w
    return None


def name_supported(name: str, folded_body: str) -> bool:
    if term_in_or_stem(name, folded_body):
        return True
    # An acronym may be spelled out, or a multi-word name may appear by its
    # distinctive word ("Danfoss" for "Danfoss Group").
    words = [w for w in fold(name).split() if len(w) >= 4]
    return bool(words) and all(term_in_or_stem(w, folded_body) for w in words) if len(words) > 1 else False


# ── lower-case specifics ──────────────────────────────────────────────────

_TERM_STOP = frozenset("""about above across after against although always among another anyone anything around because
become before behind being below between beyond cannot certain company companies could despite during either enough
every everything following further having however including instead itself little longer making mostly nothing other
others people perhaps rather really recent recently report reported reports saying several should something sometimes
still system systems their there these things those though through toward towards under unless until various whether
which while within without working would years according announced analysis article organisation organization
business businesses customer customers service services security attack attacks data information government officials
statement spokesperson company""".split())


def content_terms_missing(sentence: str, folded_body: str) -> List[str]:
    """Distinctive lower-case words of six letters or more in the sentence
    that the body does not carry, by word form. Evidence, not a rule."""
    body_words = set(folded_body.split())
    out: List[str] = []
    for w in re.findall(r"\b[a-z][a-z\-]{5,}\b", sentence or ""):
        fw = fold(w)
        if not fw or fw in _TERM_STOP or fw in out:
            continue
        if fw in body_words or term_in_or_stem(fw, folded_body):
            continue
        out.append(fw)
    return out[:8]


# ── dates ─────────────────────────────────────────────────────────────────

def relative_times(sentence: str) -> List[str]:
    return [m.group(0) for m in _RELATIVE_RE.finditer(sentence or "")]


def _parse_date(s: str) -> Optional[date]:
    try:
        import dateparser  # type: ignore
    except ImportError:  # pragma: no cover
        return None
    try:
        d = dateparser.parse(s, settings={"PREFER_DAY_OF_MONTH": "first", "RETURN_AS_TIMEZONE_AWARE": False})
    except Exception:  # noqa: BLE001
        return None
    return d.date() if d else None


def dates_in(sentence: str) -> List[Tuple[str, Optional[date], bool]]:
    """(raw, parsed date or None, has_day) for each date written out in a sentence."""
    out = []
    for m in _DATE_RE.finditer(sentence or ""):
        raw = m.group(0).strip().rstrip(",")
        if len(raw) < 5 or not re.search(r"[A-Za-z]|-|/", raw):
            continue
        has_day = bool(re.search(r"\b\d{1,2}(?:st|nd|rd|th)?\b", re.sub(r"\d{4}", "", raw)))
        out.append((raw, _parse_date(raw), has_day))
    return out


def published_date(value: Optional[str]) -> Optional[date]:
    """The stored publication date, whatever shape the column holds."""
    if not value:
        return None
    v = str(value).strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", v)
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return _parse_date(v[:40])


# The verbs whose date an article's own publication date can vouch for: the
# post or release is the event ("announced Morpheus 2 on 17 September" in a
# post dated 17 September). "The attack happened on 17 September" is not one.
_REPORTING_RE = re.compile(
    r"\b(?:reported|published|disclosed|announced|said|stated|wrote|posted|released|introduced|launched|shipped|"
    r"unveiled|described|noted|noting|claimed|cited|revealed|confirmed|shared|highlighted|warned|told|issued)\b"
    r"[^;]{0,110}?\b(?:on|dated)\b\s*$", re.I)


def is_reporting_date(sentence: str, raw: str) -> bool:
    """Whether the date is framed as the day of reporting ("reported on 17
    September", "in a statement reported on September 17"), which the
    article's own publication date can vouch for."""
    i = (sentence or "").find(raw)
    if i < 0:
        return False
    before = sentence[max(0, i - 140):i]
    return bool(_REPORTING_RE.search(before))


def date_supported(parsed: Optional[date], has_day: bool, raw: str, body: str) -> bool:
    if raw.lower() in (body or "").lower():
        return True
    if parsed is None:
        return False
    for raw2, parsed2, has_day2 in dates_in(body):
        if parsed2 is None:
            continue
        if has_day and has_day2:
            if parsed2 == parsed:
                return True
        elif parsed2.year == parsed.year and parsed2.month == parsed.month:
            return True
    return False


# ── titles ────────────────────────────────────────────────────────────────

_SUFFIX_SPLIT = re.compile(r"\s+[|–—-]\s+|\s+·\s+|\s+::\s+")


def strip_site_suffix(title: Optional[str]) -> str:
    """'Headline | Site Name' → 'Headline'; the longest piece wins when the
    site name comes first."""
    t = norm_quotes(title).strip()
    if not t:
        return ""
    parts = [p.strip() for p in _SUFFIX_SPLIT.split(t) if p.strip()]
    if len(parts) <= 1:
        return t
    return max(parts, key=len)


def title_similarity(printed: Optional[str], page: Optional[str]) -> Dict[str, Any]:
    a, b = fold(strip_site_suffix(printed)), fold(strip_site_suffix(page))
    if not a or not b:
        return {"ratio": 0.0, "jaccard": 0.0}
    ratio = difflib.SequenceMatcher(None, a, b).ratio()
    ta, tb = set(a.split()), set(b.split())
    jacc = len(ta & tb) / max(1, len(ta | tb))
    contained = a in b or b in a
    return {"ratio": round(ratio, 3), "jaccard": round(jacc, 3), "contained": contained}


def title_outcome(sim: Dict[str, Any]) -> str:
    if sim.get("contained") or sim["ratio"] >= 0.80 or sim["jaccard"] >= 0.70:
        return "match"
    if sim["ratio"] >= 0.50 or sim["jaccard"] >= 0.40:
        return "partial"
    return "mismatch"


# ── chunks for the model ──────────────────────────────────────────────────

def chunks_of(text: str, size: int = 2500) -> List[str]:
    text = text or ""
    if len(text) <= size:
        return [text] if text.strip() else []
    paras = re.split(r"\n\s*\n", text)
    out, cur = [], ""
    for p in paras:
        if len(cur) + len(p) + 2 > size and cur:
            out.append(cur)
            cur = ""
        while len(p) > size:
            out.append(p[:size])
            p = p[size:]
        cur = (cur + "\n\n" + p) if cur else p
    if cur.strip():
        out.append(cur)
    return out


def rank_chunks(claim: str, chunks: List[str], top: int = 3) -> List[Tuple[int, str]]:
    toks = {t for t in re.findall(r"[a-z][a-z\-]{3,}|\d[\d.,]*", (claim or "").lower())}
    scored = sorted(enumerate(chunks),
                    key=lambda c: -len(toks & set(re.findall(r"[a-z][a-z\-]{3,}|\d[\d.,]*", c[1].lower()))))
    return scored[:top]
