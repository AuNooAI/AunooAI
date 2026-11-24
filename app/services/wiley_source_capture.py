"""Source captures for the Wiley evidence path (M2 Part A).

An event is only as good as the text it was read from. Until 19 Oct 2026
extraction read article summaries while the stored page text
(``raw_articles.raw_markdown``) sat unused. This module decides, per article,
which original text the evidence path reads, records how good that text is,
and checks that a quoted passage really is in it.

``capture_for(uris, budget)`` first classifies the stored page text. Only
when that text is not usable does it fetch, within the budget, through the
routes the application already has: a direct fetch read with trafilatura,
Firecrawl, then Bright Data's page fetch. Every attempt, failed ones
included, is a row in ``wiley_source_captures`` (migration ev_005), which is
append-only: a changed capture is a new row.

A summary is never captured text. An article with no usable capture is
reported as such and its events are marked ``grounding: summary_only``.

``find_passage(capture, quote)`` is the exact-text check: a quote counts
only when it is a substring of the capture, and the stored quote is always
the capture's own slice. One tolerance, on purpose: a quote that differs
from the capture only in whitespace (the model wrote a space where the page
has a line break) is accepted, and the passage is marked
``match: "whitespace"`` so a reader can count or refuse those. Every word
and character other than whitespace must match.

``grounding_of(retrieval)`` is how any reader should ask whether an event
may be cited as fact: only "passage" may. An event with no grounding mark
(read before captures existed, read by a path without captures, or read
after capturing failed) counts as "summary_only".
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

QUALITIES = ("usable", "short_usable", "scrape_error", "short", "possibly_truncated", "title_mismatch", "missing")
METHODS = ("stored_raw", "direct_fetch", "firecrawl", "brightdata_fetch", "provider_text")
# Text that can ground a passage. Possibly-truncated text is real article
# text; only its end may be missing, and that is recorded. Short-usable
# text is a real original under 1,500 characters (a lede or wire item)
# that matches the title: it can ground a narrow claim, and coverage
# counts it (review 3, 19 Oct 2026: 197 of 3,797 Q4 window articles on
# wiley_pilot had 500 to 1,499 characters of stored text).
USABLE_QUALITIES = frozenset({"usable", "possibly_truncated", "short_usable"})
FETCH_METHODS = ("direct_fetch", "firecrawl", "brightdata_fetch")

MIN_CHARS = 1500
# Shortest original text that may still ground a passage (short_usable).
MIN_SHORT_USABLE_CHARS = 500
MIN_TITLE_WORDS = 3
# raw_markdown rows cluster just under 65,000 characters (18 rows on
# wileytest, 19 Oct 2026): a storage cap, so the end may be missing.
TRUNCATION_CHARS = 64500
FETCH_MAX_CHARS = 65000
MIN_QUOTE_CHARS = 20

from app.services.scrape_errors import SCRAPE_ERROR as _SCRAPE_ERROR  # shared with the ingest path
_WORD = re.compile(r"[a-z0-9][a-z0-9'\-]*")
_STOP = {"the", "and", "for", "with", "from", "that", "this", "into", "over", "under", "their", "about",
         "after", "before", "says", "said", "will", "has", "have", "are", "was", "were", "its", "new", "how",
         "why", "what", "who", "when", "not", "but", "you", "your", "our", "than", "more", "can", "may"}


def text_hash(text: Optional[str]) -> Optional[str]:
    return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None


def _words(s: Optional[str]) -> List[str]:
    return [w for w in _WORD.findall((s or "").lower()) if len(w) >= 3 and w not in _STOP]


def title_words_matched(title: Optional[str], text: Optional[str]) -> tuple:
    """(matched, wanted): distinct title words found in the text, and how
    many are needed (3, or every word of a shorter title)."""
    tw = list(dict.fromkeys(_words(title)))
    if not tw:
        return 0, 0
    body = set(_words(text))
    return sum(1 for w in tw if w in body), min(MIN_TITLE_WORDS, len(tw))


def classify(text: Optional[str], *, title: Optional[str] = None, summary: Optional[str] = None,
             cap: Optional[int] = None) -> dict:
    """{"quality", "truncated", "error", "details"} for one text.

    Order: missing, scraper error text, the summary stored as text, under
    1,500 characters, under three title words matched, at the cap. Text
    under 1,500 characters is "short_usable" when it has at least 500 and
    matches the title (a title is needed to check that), else "short"."""
    t = text or ""
    details: Dict[str, Any] = {"chars": len(t)}
    if not t.strip():
        return {"quality": "missing", "truncated": False, "error": "no text", "details": details}
    if _SCRAPE_ERROR.search(t[:500]):
        return {"quality": "scrape_error", "truncated": False, "error": t.strip()[:200], "details": details}
    if summary and t.strip() == summary.strip():
        # A summary is never captured text.
        return {"quality": "missing", "truncated": False, "error": "stored text is the article summary",
                "details": details}
    if len(t) < MIN_CHARS:
        matched, wanted = title_words_matched(title, t)
        details.update({"title_words_matched": matched, "title_words_wanted": wanted})
        ok = len(t) >= MIN_SHORT_USABLE_CHARS and wanted and matched >= wanted
        return {"quality": "short_usable" if ok else "short", "truncated": False, "error": None,
                "details": details}
    matched, wanted = title_words_matched(title, t)
    details.update({"title_words_matched": matched, "title_words_wanted": wanted})
    if wanted and matched < wanted:
        return {"quality": "title_mismatch", "truncated": False, "error": None, "details": details}
    truncated = len(t) >= TRUNCATION_CHARS or (cap is not None and len(t) >= cap)
    return {"quality": "possibly_truncated" if truncated else "usable", "truncated": truncated,
            "error": None, "details": details}


def is_usable(capture: Optional[dict]) -> bool:
    return bool(capture) and capture.get("quality") in USABLE_QUALITIES and bool(capture.get("text"))


def is_full(capture: Optional[dict]) -> bool:
    """Usable and not short: capture_for still tries a fetch for a
    short-usable text while the budget lasts."""
    return is_usable(capture) and capture.get("quality") != "short_usable"


# ── Exact-text passage check ─────────────────────────────────────────────

def _ws_map(text: str) -> tuple:
    """Text with each whitespace run collapsed to one space, and for each
    character of it the offset in ``text``."""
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


# Markdown that changes the characters but not the words: links and images
# ([text](url) reads as "text"), backslash escapes and emphasis marks. On
# 400 Quantum window articles on wiley_pilot (19 Oct 2026) 37% of body
# sentences carried a link and 7% an escape, so a quote of the words alone
# failed the exact check.
_MD_LINK = re.compile(r"!?\[([^\]\n]*)\]\((?:[^()\s]|\([^()\s]*\))*(?:\s+\"[^\"\n]*\")?\)")
_MD_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!>~|])")
_MD_EMPHASIS = re.compile(r"\*{1,3}|(?<![A-Za-z0-9])_{1,3}|_{1,3}(?![A-Za-z0-9])")


def markdown_view(text: str, keep_escaped_marks: bool = True) -> tuple:
    """(view, idx): ``text`` with link markup, escapes and emphasis marks
    removed, and for each character of the view its offset in ``text``.
    An escaped "\\*" or "\\_" is a literal mark and stays, unless
    ``keep_escaped_marks`` is False (for a quote that left it out)."""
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


def _cover_markup(text: str, start: int, end: int) -> tuple:
    """Widen a slice so it does not cut a link or an emphasis mark in half:
    "[View PDF](url)" rather than "View PDF](url)"."""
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


def find_passage(capture: Optional[dict], quote: Optional[str], skip=None) -> Optional[dict]:
    """{uri, capture_id, quote, start, end, capture_hash, match} when the
    quote is in the capture's text, else None.

    The quote must appear as written. Two tolerances, each recorded in
    ``match``: whitespace (a line break where the model wrote a space) and
    markdown (the page has "[IBM](https://…) said" where the model wrote
    "IBM said"; links, escapes and emphasis marks only). Every word must
    match. The stored quote is always the capture's own slice, markup
    included, so a stored passage is exact text.

    ``skip(passage)`` (optional) rejects an occurrence, such as one on a
    link-only or title line; the first occurrence it does not reject is
    returned, else the first occurrence found (review 6, 19 Oct 2026: a
    sentence listed in a top-stories block and repeated in the body was
    held because only the first occurrence was looked at)."""
    if not is_usable(capture):
        return None
    q = (quote or "").strip()
    text = capture.get("text") or ""
    if len(q) < MIN_QUOTE_CHARS:
        return None
    first = None
    for start, end, how in _occurrences(text, q):
        p = {"uri": capture.get("uri"), "capture_id": capture.get("id"), "quote": text[start:end],
             "start": start, "end": end, "capture_hash": capture.get("text_hash"), "match": how}
        if skip is None:
            return p
        first = first or p
        try:
            if not skip(p):
                return p
        except Exception:  # noqa: BLE001  a bad predicate rejects nothing
            return p
    return first


def _occurrences(text: str, q: str):
    """(start, end, how) for each place the quote occurs, tier by tier:
    exact, then whitespace, then markdown (a later tier only when the
    earlier found nothing)."""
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
    # The model quotes what it was sent (the view), so the quote is
    # tried as written first; an escaped "\_" in the page is a literal
    # "_" in the view. Then with every mark removed on both sides.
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


def _norm_line(s: Optional[str]) -> str:
    """Lower case, markdown heading marks and punctuation dropped,
    whitespace collapsed: for comparing a passage with a headline."""
    s = re.sub(r"[#*_`>\[\]()\"'“”‘’:;,.!?\-–—|]", " ", (s or "").lower())
    return " ".join(s.split())


def is_title_passage(capture: Optional[dict], passage: Optional[dict], title: Optional[str]) -> bool:
    """True when a passage is the article's headline rather than its body:
    the quote is the title or part of it, or the passage lies on a line of
    the capture that is the title. A headline can claim more than the body
    reports, so it never grounds an event."""
    nt = _norm_line(title)
    if not (passage and nt):
        return False
    nq = _norm_line(passage.get("quote"))
    if nq and nq in nt:
        return True
    text = (capture or {}).get("text") or ""
    s, e = passage.get("start"), passage.get("end")
    if not isinstance(s, int) or not isinstance(e, int):
        return False
    ls = text.rfind("\n", 0, s) + 1
    le = text.find("\n", s)
    le = len(text) if le < 0 else le
    return e <= le and _norm_line(text[ls:le]) == nt


# A line that is only links (a related-stories list, a sidebar, an image):
# list markers, emphasis and separators aside, nothing but [text](url) or
# ![alt](src). Its words are other articles' headlines, not this body.
_LIST_MARK = re.compile(r"^\s*(?:(?:[-*+\u2022>]|\d{1,3}[.)])\s+)*")
# Link text may hold escaped brackets ("\\[Video\\]") or an image ([![logo](src)](url));
# a link title ("...") may hold escaped quotes.
_LINK_TEXT = r"(?:\\.|!\[[^\]\n]*\]\([^()\s]*\)|[^\]\n\\])*"
_ANY_LINK = r"!?\[" + _LINK_TEXT + r"\]\((?:[^()\s]|\([^()\s]*\))*(?:\s+\"(?:\\.|[^\"\n\\])*\")?\)"
_LINK_ONLY = re.compile(r"^(?:[*_]*" + _ANY_LINK + r"[*_]*[\s,;|/\u00b7\u2022\-]*)+$")


# Heading marks ("### [x](u)", "- ##### [x](u)") and trailing markdown line
# breaks ("[x](u)\\") wrap the same link lists (wiley_pilot, 19 Oct 2026:
# 28,320 such lines in 3,620 long Quantum texts).
_HEADING_MARK = re.compile(r"^#{1,6}\s+")
_TRAILING_BREAK = re.compile(r"[\s\\]+$")


def is_link_only_line(line: Optional[str]) -> bool:
    rest = _LIST_MARK.sub("", line or "", count=1).strip()
    rest = _HEADING_MARK.sub("", rest, count=1)
    rest = _LIST_MARK.sub("", rest, count=1)
    rest = _TRAILING_BREAK.sub("", rest).strip()
    return bool(rest) and bool(_LINK_ONLY.match(rest))


def _link_only_ranges(text: str) -> List[tuple]:
    """[start, end) offsets of the link-only lines of ``text``."""
    out, pos = [], 0
    for line in (text or "").split("\n"):
        if "](" in line and is_link_only_line(line):
            out.append((pos, pos + len(line)))
        pos += len(line) + 1
    return out


def is_link_passage(capture: Optional[dict], passage: Optional[dict]) -> bool:
    """True when any part of a passage lies on a link-only line of the
    capture: a headline in a list of other stories never grounds an event
    (19 Oct 2026: 2,335 of 16,248 long Quantum texts on wiley_pilot carry
    such lists)."""
    text = (capture or {}).get("text") or ""
    s, e = (passage or {}).get("start"), (passage or {}).get("end")
    if not text or not isinstance(s, int) or not isinstance(e, int):
        return False
    return any(s < le and e > ls for ls, le in _link_only_ranges(text))


# "analyst": an event an analyst entered by hand. It rests on the analyst's
# reading, not on a passage the code checked, so it is reported as its own
# kind and is not citable as a checked passage.
GROUNDINGS = ("passage", "no_passage", "summary_only", "analyst")
# A passage's ``check``: whether Jev read the quote (with its context) as
# stating the event. Only "supports" grounds; "unchecked" (Jev did not
# answer) grounds nothing and holds nothing. A passage with no ``check``
# key grounds nothing either: no passages predate the check (wiley_pilot,
# 19 Oct 2026), so a writer that skips check_passages must not get
# grounding for free.
PASSAGE_FAILS = ("contradicts", "says_nothing")


def passage_grounds(p) -> bool:
    return isinstance(p, dict) and p.get("check") == "supports"


def grounding_of(retrieval, origin: Optional[str] = None) -> str:
    """The grounding of an event's retrieval: "passage", "no_passage",
    "summary_only" or "analyst". A missing or unknown mark is
    "summary_only", so an event nobody checked against a capture can never
    be cited as fact; with ``origin`` "manual" an unmarked row is "analyst"."""
    g = retrieval.get("grounding") if isinstance(retrieval, dict) else None
    if g in GROUNDINGS:
        return g
    return "analyst" if str(origin or "").strip().lower() == "manual" else "summary_only"


def is_citable(retrieval, text_hash: Optional[str] = None) -> bool:
    """True only for an event grounded in a checked passage of a usable
    capture, whose source check (if any) did not find it contradicted or
    absent. With ``text_hash`` (the row's event_text_hash) the passage must
    have been checked against that text: a passage stamped with another
    hash was checked against wording the row no longer has."""
    if grounding_of(retrieval) != "passage":
        return False
    sc = (retrieval or {}).get("source_check")
    if isinstance(sc, dict) and str(sc.get("verdict") or sc.get("relation") or "").lower() in PASSAGE_FAILS:
        return False
    good = [p for p in (retrieval or {}).get("passages") or [] if passage_grounds(p)]
    if text_hash:
        # An unstamped passage matches no wording: ground_event always
        # stamps one, and a writer that skips the stamp gets no citation.
        good = [p for p in good if p.get("event_text_hash") == text_hash]
    return bool(good)


def passage_holds(capture: Optional[dict], passage: Optional[dict]) -> bool:
    """True when a stored passage still matches its capture exactly (the
    replay check)."""
    if not (capture and passage) or not capture.get("text"):
        return False
    s, e = passage.get("start"), passage.get("end")
    if not isinstance(s, int) or not isinstance(e, int):
        return False
    return capture["text"][s:e] == passage.get("quote") and (
        passage.get("capture_id") in (None, capture.get("id")))


# ── Sections sent to the extractor ───────────────────────────────────────

_PARA = re.compile(r"\n\s*\n")
SECTION_GAP = "\n\n[…]\n\n"


def capture_sections(text: str, terms, budget: int) -> tuple:
    """(excerpt, spans): up to ``budget`` characters of ``text`` in original
    order. Short text goes whole. Longer text sends its opening (a third of
    the budget) and then the paragraphs that mention the most claim terms.
    ``spans`` are [start, end] offsets into ``text``, so what was read is
    recorded."""
    text = text or ""
    if len(text) <= budget:
        return text, [[0, len(text)]]
    paras, pos = [], 0
    for m in _PARA.finditer(text):
        if m.start() > pos:
            paras.append((pos, m.start()))
        pos = m.end()
    if pos < len(text):
        paras.append((pos, len(text)))
    term_set = {t for t in (terms or ()) if t}
    opening = budget // 3
    chosen: List[tuple] = [(0, opening)]
    left = budget - opening
    rest = [(max(s, opening), e) for s, e in paras if e > opening]

    def hits(span):
        return len(set(_words(text[span[0]:span[1]])) & term_set)
    # Paragraphs naming claim terms first (most terms first), then the
    # rest in reading order, until the budget is spent.
    ordered = sorted((p for p in rest if hits(p)), key=lambda p: (-hits(p), p[0])) + \
        [p for p in rest if not hits(p)]
    for s, e in ordered:
        if left <= len(SECTION_GAP):
            break
        take = min(e - s, left - len(SECTION_GAP))
        chosen.append((s, s + take))
        left -= take + len(SECTION_GAP)
    chosen.sort()
    merged: List[list] = []
    for s, e in chosen:
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return SECTION_GAP.join(text[s:e] for s, e in merged), merged


def capture_view_sections(text: str, terms, budget: int) -> tuple:
    """(excerpt, spans, sent_chars, view_chars) for the extractor: sections
    of the markdown view (link markup and escapes removed, so the model
    quotes words, not URLs), with ``spans`` mapped back to offsets in
    ``text``. The text was cut when sent_chars < view_chars. Link-only
    lines (related stories, image lists) are left out of the view, so the
    extractor never reads other articles' headlines as this body."""
    view, idx = markdown_view(text or "")
    drop = _link_only_ranges(text or "")
    if drop:
        mask = bytearray(len(text))
        for ls, le in drop:
            mask[ls:le] = b"\x01" * (le - ls)
        keep = [k for k, i in enumerate(idx) if not mask[i]]
        view, idx = "".join(view[k] for k in keep), [idx[k] for k in keep]
    excerpt, vspans = capture_sections(view, terms, budget)
    spans = [[idx[s], idx[e - 1] + 1] for s, e in vspans if e > s]
    return excerpt, spans, sum(e - s for s, e in vspans), len(view)


# ── Budget ────────────────────────────────────────────────────────────────

@dataclass
class CaptureBudget:
    """Fetch attempts allowed for one run, which routes, and the longest
    text kept. ``fetches`` counts attempts, failed ones included.

    Make one per run and pass the same object to every call: an int or a
    dict makes a new budget each time, so N calls could spend N times the
    allowance (19 Oct 2026). ``used`` is the run's spend so far, kept even
    when a call is cancelled. ``deadline`` is a time.monotonic() value
    after which no fetch starts. ``deadline_s`` is a time limit that starts
    afresh with each capture_for call, so a run that captures topic by
    topic gives every topic the same time (a single run-wide deadline left
    later topics none). ``since`` is when the run began: a route that
    already failed for a URI since then, for a reason that will not change
    (a refusal, not a timeout or a spent budget), is not tried again."""
    fetches: int = 0
    methods: tuple = FETCH_METHODS
    max_chars: int = FETCH_MAX_CHARS
    used: int = 0
    timeout: float = 30.0
    deadline: Optional[float] = None
    deadline_s: Optional[float] = None
    since: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    @classmethod
    def of(cls, budget) -> "CaptureBudget":
        if isinstance(budget, CaptureBudget):
            return budget
        if budget is None:
            return cls()
        if isinstance(budget, bool):
            raise TypeError("budget must be an int, a dict or a CaptureBudget, not bool")
        if isinstance(budget, int):
            return cls(fetches=max(0, budget))
        if isinstance(budget, dict):
            # An explicit empty list means no routes; only a missing key means all.
            asked = budget.get("methods")
            methods = tuple(m for m in (FETCH_METHODS if asked is None else asked) if m in FETCH_METHODS)
            secs = budget.get("deadline_s")
            return cls(fetches=max(0, int(budget.get("fetches") or 0)), methods=methods,
                       max_chars=int(budget.get("max_chars") or FETCH_MAX_CHARS),
                       timeout=float(budget.get("timeout") or 30.0),
                       deadline_s=float(secs) if secs else None)
        raise TypeError(f"budget must be an int, a dict or a CaptureBudget, not {type(budget).__name__}")

    def past_deadline(self, end: Optional[float] = None) -> bool:
        end = self.deadline if end is None else end
        return end is not None and time.monotonic() >= end

    def call_deadline(self, extra_s: Optional[float] = None) -> Optional[float]:
        """The monotonic time after which this call starts no fetch: the
        earliest of ``deadline``, ``deadline_s`` from now and ``extra_s``
        from now."""
        now = time.monotonic()
        ends = [x for x in (self.deadline,
                            now + float(self.deadline_s) if self.deadline_s else None,
                            now + float(extra_s) if extra_s is not None else None) if x is not None]
        return min(ends) if ends else None

    def take(self) -> bool:
        if self.used >= self.fetches:
            return False
        self.used += 1
        return True


# ── Stores ────────────────────────────────────────────────────────────────

def _row_dict(r) -> dict:
    d = dict(r)
    if isinstance(d.get("details"), str):
        try:
            d["details"] = json.loads(d["details"])
        except ValueError:
            pass
    if isinstance(d.get("captured_at"), datetime):
        d["captured_at"] = d["captured_at"].isoformat()
    return d


class MemoryCaptureStore:
    """In-memory store with the same three methods as the database store.
    Tests and replays use it."""

    def __init__(self, articles: Optional[dict] = None):
        self.articles = dict(articles or {})
        self.rows: List[dict] = []

    def stored_articles(self, uris: list) -> dict:
        return {u: dict(self.articles[u]) for u in uris if u in self.articles}

    def captures_for(self, uris: list) -> dict:
        out: Dict[str, list] = {}
        for r in reversed(self.rows):
            if r["uri"] in uris:
                out.setdefault(r["uri"], []).append(dict(r))
        return out

    def append(self, row: dict) -> int:
        rid = len(self.rows) + 1
        self.rows.append({**row, "id": rid})
        return rid


class DbCaptureStore:
    """``wiley_source_captures`` and the stored article text, through the
    query facade."""

    def __init__(self, db=None):
        if db is None:
            from app.database import get_database_instance
            db = get_database_instance()
        self.facade = db.facade

    def stored_articles(self, uris: list) -> dict:
        from sqlalchemy import text as sa_text
        uris = [u for u in dict.fromkeys(uris or []) if u]
        if not uris:
            return {}
        rows = self.facade._fetchall_with_rollback(sa_text(
            "SELECT a.uri, a.title, a.summary, a.publication_date, r.raw_markdown AS text "
            "FROM articles a LEFT JOIN raw_articles r ON r.uri = a.uri WHERE a.uri = ANY(:uris)"),
            {"uris": uris}, mappings=True)
        out = {r["uri"]: dict(r) for r in rows}
        missing = [u for u in uris if u not in out]
        if missing:
            for r in self.facade._fetchall_with_rollback(sa_text(
                    "SELECT uri, raw_markdown AS text FROM raw_articles WHERE uri = ANY(:uris)"),
                    {"uris": missing}, mappings=True):
                out[r["uri"]] = {"uri": r["uri"], "text": r["text"]}
        return out

    def captures_for(self, uris: list) -> dict:
        """{uri: [rows, newest first]}."""
        from sqlalchemy import text as sa_text
        uris = [u for u in dict.fromkeys(uris or []) if u]
        if not uris:
            return {}
        rows = self.facade._fetchall_with_rollback(sa_text(
            "SELECT id, uri, text_hash, text, chars, quality, method, captured_at, publication_date, "
            "truncated, error, details FROM wiley_source_captures WHERE uri = ANY(:uris) "
            "ORDER BY uri, captured_at DESC, id DESC"), {"uris": uris}, mappings=True)
        out: Dict[str, list] = {}
        for r in rows:
            out.setdefault(r["uri"], []).append(_row_dict(r))
        return out

    def append(self, row: dict) -> int:
        from sqlalchemy import text as sa_text
        r = self.facade._fetchone_with_rollback(sa_text(
            "INSERT INTO wiley_source_captures (uri, text_hash, text, chars, quality, method, captured_at, "
            "publication_date, truncated, error, details) VALUES (:uri, :text_hash, :text, :chars, :quality, "
            ":method, :captured_at, :publication_date, :truncated, :error, CAST(:details AS jsonb)) RETURNING id"),
            {**{k: row.get(k) for k in ("uri", "text_hash", "text", "chars", "quality", "method", "captured_at",
                                         "truncated", "error")},
             "publication_date": None if row.get("publication_date") is None else str(row["publication_date"]),
             "details": json.dumps(row.get("details") or {}, default=str)})
        return int(r[0])


# ── Fetch routes (existing application code) ─────────────────────────────

Fetcher = Callable[[str, int], Awaitable[dict]]


class ExtractorMissing(RuntimeError):
    """The page reader library is not importable in this interpreter."""


def _article_text(html: str):
    """(title, article text) from a page, by trafilatura only. The vendor
    reader's tag-strip fallback keeps the <title> and every menu, so a
    paywall or consent page passed the title check as 'usable' (review 5,
    19 Oct 2026); here no article text means no text."""
    try:
        import trafilatura
    except ImportError as e:
        # Never a silent (None, None): with the library missing every direct and
        # Firecrawl capture read "extractor found no article text" on wiley_pilot
        # (205 captures, found 24 Oct 2026). The routes report it and refund the
        # budget instead.
        raise ExtractorMissing("trafilatura not installed") from e
    try:
        text = trafilatura.extract(html, include_comments=False, include_tables=True, favor_recall=True)
    except Exception:  # noqa: BLE001
        text = None
    title = None
    try:
        meta = trafilatura.extract_metadata(html)
        title = getattr(meta, "title", None) if meta is not None else None
    except Exception:  # noqa: BLE001
        pass
    return title, (text or "").strip() or None


async def _direct_fetch(url: str, max_chars: int) -> dict:
    """Plain HTTP GET read with trafilatura (the vendor page reader). No
    fallback inside, so the method recorded is the route that ran."""
    import httpx
    from app.collectors.vendor_web_collector import _client, extract_text
    try:
        async with _client() as client:
            resp = await client.get(url)
    except httpx.HTTPError as e:
        return {"error": f"{type(e).__name__}: {e}"[:300]}
    if resp.status_code >= 400:
        return {"error": f"HTTP {resp.status_code}", "status": resp.status_code}
    kind = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    if kind and not (kind.startswith("text/") or "html" in kind or kind.endswith("+xml")):
        return {"error": f"not a web page ({kind})", "status": resp.status_code}
    # trafilatura is synchronous and slow on a large page; wait_for cannot
    # interrupt it, so it runs in a thread off the event loop.
    try:
        title, text = await asyncio.to_thread(_article_text, resp.text)
    except ExtractorMissing as e:
        return {"error": str(e), "skipped": True}
    if not text:
        return {"error": "extractor found no article text (navigation, paywall or consent page)",
                "status": resp.status_code}
    return {"text": text.replace("\x00", ""), "title": title, "status": resp.status_code}


async def _firecrawl_fetch(url: str, max_chars: int) -> dict:
    from app.services import firecrawl_fetch
    from app.collectors.vendor_web_collector import extract_text
    if not firecrawl_fetch.available():
        return {"error": "firecrawl not configured", "skipped": True}
    details = getattr(firecrawl_fetch, "fetch_raw_detailed", None)
    if details is not None:
        got = await details(url)
        if got.get("error") or got.get("raw") is None:
            # The status lets is_retryable tell a 429 or 5xx from a refusal.
            return {"error": str(got.get("error") or "firecrawl returned no page")[:300],
                    "status": got.get("status")}
        status, raw = got.get("status"), got["raw"]
    else:
        got = await firecrawl_fetch.fetch_raw(url)
        if got is None:
            # No reason given: not known to be lasting, so the route is tried
            # again later in the run rather than skipped as a refusal.
            return {"error": "firecrawl returned no page (no reason given; may be temporary)", "unexplained": True}
        status, raw = got
    try:
        title, text = await asyncio.to_thread(_article_text, raw)
    except ExtractorMissing as e:
        return {"error": str(e), "skipped": True}
    if not text:
        return {"error": "extractor found no article text (navigation, paywall or consent page)"}
    return {"text": (text or "").replace("\x00", ""), "title": title, "status": status}


async def _brightdata_fetch(url: str, max_chars: int) -> dict:
    from app.services import brightdata_web
    if not brightdata_web.configured():
        return {"error": "bright data not configured", "skipped": True}
    got = await brightdata_web.fetch_page(url, max_chars=max_chars)
    if got.get("error"):
        return {"error": str(got["error"])[:300]}
    return {"text": (got.get("text") or "").replace("\x00", ""), "cap": max_chars}


DEFAULT_FETCHERS: Dict[str, Fetcher] = {"direct_fetch": _direct_fetch, "firecrawl": _firecrawl_fetch,
                                        "brightdata_fetch": _brightdata_fetch}


# ── capture_for ───────────────────────────────────────────────────────────

def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_row(uri: str, method: str, text: Optional[str], cls: dict, *, meta: dict, extra: Optional[dict] = None,
             now: str) -> dict:
    # Only usable or short/unmatched page text is kept; error text and
    # missing text store no body.
    keep = text if cls["quality"] not in ("missing", "scrape_error") else None
    return {"uri": uri, "text_hash": text_hash(keep), "text": keep, "chars": len(text or ""),
            "quality": cls["quality"], "method": method, "captured_at": now,
            "publication_date": meta.get("publication_date"), "truncated": bool(cls.get("truncated")),
            "error": cls.get("error"), "details": {**(cls.get("details") or {}), **(extra or {})}}


def _stored_row(store, uri: str, meta: dict, prior: list, now: str) -> dict:
    """The stored page text as a capture: an identical earlier row is reused,
    otherwise a new row is appended."""
    text = meta.get("text")
    cls = classify(text, title=meta.get("title"), summary=meta.get("summary"))
    row = _new_row(uri, "stored_raw", text, cls, meta=meta, now=now)
    for p in prior:
        if (p.get("method") == "stored_raw" and p.get("text_hash") == row["text_hash"]
                and p.get("quality") == row["quality"] and p.get("chars") == row["chars"]):
            return dict(p)
    try:
        row["id"] = store.append(row)
    except Exception as e:  # one bad row must not fail the whole call
        logger.warning("source-capture: could not store the capture for %s: %s", uri, e)
        # Unsaved text cannot back a passage (no capture id), so the row
        # counts as missing and the URI goes on to the fetch routes.
        row.update({"id": None, "text": None, "quality": "missing",
                    "error": f"capture store failed: {type(e).__name__}: {e}"[:300]})
    return row


def _after(stamp, since: Optional[str]) -> bool:
    """True when ISO time ``stamp`` is at or after ``since``."""
    if not since or not stamp:
        return False
    try:
        a = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
        b = datetime.fromisoformat(str(since).replace("Z", "+00:00"))
        if (a.tzinfo is None) != (b.tzinfo is None):
            a, b = a.replace(tzinfo=None), b.replace(tzinfo=None)
        return a >= b
    except ValueError:
        return False


_RETRYABLE_ERROR = re.compile(r"timeout|timed out|budget|rate limit|too many requests|temporar|may be temporary|"
                              r"unavailable|connect(?:ion)?error|reset by peer", re.I)


def is_retryable(error: Optional[str], status=None) -> bool:
    """True for a failure that may not repeat: a timeout, a spent budget, a
    rate limit (429), a server error (5xx) or a dropped connection. A
    refusal (403, 404), a non-page or bad text will happen again."""
    try:
        code = int(status) if status is not None else None
    except (TypeError, ValueError):
        code = None
    if code is not None and (code == 429 or code >= 500):
        return True
    return bool(error) and bool(_RETRYABLE_ERROR.search(str(error)))


def _failed_routes(prior: list, since: Optional[str], lasting_since: Optional[str] = None) -> Dict[str, Optional[int]]:
    """{method: capture id} for fetch routes that already failed for a URI
    for a reason that will not change: in this run (rows captured at or
    after ``since``), or in any run since ``lasting_since`` (a 404, a paywall
    or a refused page stays that way for days, and re-fetching the same
    failing pages every weekly run would spend the fetch budget before any
    new page is tried). A timeout, a spent budget, a 429 or a 5xx
    (``details.retryable``) is tried again. A failure with no reason given
    (``details.unexplained``: Firecrawl's fetch_raw returns None for a 403
    and a 429 alike) is tried once more in a run, then counts as lasting
    for that run, so a refused URI is not fetched on every call while the
    budget lasts."""
    out: Dict[str, Optional[int]] = {}
    unexplained: Dict[str, int] = {}
    for p in prior:
        if p.get("method") not in FETCH_METHODS or is_full(p):
            continue
        in_run = _after(p.get("captured_at"), since)
        d = p.get("details") or {}
        if not in_run:
            if lasting_since and not d.get("unexplained") and not d.get("retryable") \
                    and _after(p.get("captured_at"), lasting_since):
                out.setdefault(p["method"], p.get("id"))
            continue
        if d.get("unexplained"):
            unexplained[p["method"]] = unexplained.get(p["method"], 0) + 1
            if unexplained[p["method"]] >= UNEXPLAINED_TRIES:
                out.setdefault(p["method"], p.get("id"))
            continue
        if not d.get("retryable"):
            out.setdefault(p["method"], p.get("id"))
    return out


# Tries per run for a route whose failure gives no reason.
UNEXPLAINED_TRIES = 2
# A lasting fetch failure (not retryable) is not retried for this many days,
# whatever run recorded it.
LASTING_FAILURE_DAYS = 7


async def capture_for(uris, budget=None, *, store=None, meta: Optional[dict] = None,
                      fetchers: Optional[Dict[str, Fetcher]] = None, now: Optional[str] = None,
                      deadline: Optional[float] = None, texts: Optional[dict] = None) -> dict:
    """{uri: capture} for each URI. Async: ``await capture_for(...)``.

    A capture is a ``wiley_source_captures`` row as a dict: id, uri,
    text_hash, text, chars, quality, method, captured_at, publication_date,
    truncated, error, details. ``details["attempts"]`` lists what this call
    tried for the URI (fetch failures included).

    Order per URI: the stored page text; if that is not usable, an earlier
    usable fetched capture; then fetches, in ``budget.methods`` order, while
    the budget lasts. The first usable text wins. With no usable text the
    stored row (or the last failed attempt) comes back, so the caller sees
    the quality and the reason.

    ``budget``: an int (fetch attempts), a dict {fetches, methods,
    max_chars, timeout, deadline_s} or a CaptureBudget; None means no
    fetching. Pass one CaptureBudget for a whole run (see CaptureBudget).
    ``deadline``: seconds from now after which no fetch starts (as is
    ``budget.deadline_s``, counted from the start of this call). The call
    then returns what it has, and each URI it did not fetch records a
    "deadline" attempt, so a caller never needs to cancel it (a cancelled
    call returns nothing). The deadline is this call's own: it never
    changes the shared budget. A route that already failed for a URI in
    this run (since ``budget.since``) for a lasting reason is not tried
    again; a timeout, a spent budget, a 429 or a 5xx is.
    ``meta``: {uri: {title, summary, publication_date}} for an outside hit
    with no articles row. ``texts``: {uri: {text, method, truncated}} page
    text a provider already fetched (Bright Data's fetch_page, a full-text
    news hit): classified and stored like a fetched capture under that
    method, before any further fetch, so paid text is not thrown away
    (review 4, 19 Oct 2026). ``store``: defaults to the database."""
    b = CaptureBudget.of(budget)
    skip_since = b.since
    end = b.call_deadline(deadline)
    store = store if store is not None else DbCaptureStore()
    fetchers = {**DEFAULT_FETCHERS, **(fetchers or {})}
    now = now or _now()
    try:
        lasting_since = (datetime.fromisoformat(str(now).replace("Z", "+00:00"))
                         - timedelta(days=LASTING_FAILURE_DAYS)).isoformat()
    except Exception:  # noqa: BLE001
        lasting_since = None
    uris = [u for u in dict.fromkeys(uris or []) if u]
    stored = await asyncio.to_thread(store.stored_articles, uris) if uris else {}
    prior_all = await asyncio.to_thread(store.captures_for, uris) if uris else {}
    out: Dict[str, dict] = {}
    # A route that says it is not configured is dropped for the rest of the
    # call, its attempt refunded and the skip recorded once (on the first
    # URI that met it), so it neither spends the budget nor writes rows.
    skipped: Dict[str, str] = {}
    state: Dict[str, tuple] = {}
    # Pass 1, no fetching: the stored text, an earlier fetched capture, and
    # provider text.
    for uri in uris:
        m = {**(stored.get(uri) or {})}
        for k, v in ((meta or {}).get(uri) or {}).items():
            if m.get(k) in (None, "") and k != "text":  # a hint never supplies article text
                m[k] = v
        prior = prior_all.get(uri) or []
        attempts: List[dict] = []
        cap = await asyncio.to_thread(_stored_row, store, uri, m, prior, now)
        attempts.append({"method": "stored_raw", "capture_id": cap.get("id"), "quality": cap["quality"],
                         "chars": cap["chars"], "error": cap.get("error")})
        if not is_full(cap):
            earlier = next((p for p in prior if p.get("method") != "stored_raw" and is_full(p)), None)
            if earlier:
                cap = dict(earlier)
                attempts.append({"method": earlier["method"], "capture_id": earlier.get("id"), "reused": True,
                                 "quality": earlier["quality"], "chars": earlier.get("chars")})
        if not is_full(cap) and (texts or {}).get(uri) and ((texts or {}).get(uri) or {}).get("text"):
            cap = await _provider_text_capture(store, uri, (texts or {})[uri], m, prior, cap, attempts, b.max_chars)
        state[uri] = (m, prior, attempts, cap)
    # Pass 2, fetches while the budget lasts: first the articles with no
    # usable text, then those with short usable text (review 6, 19 Oct
    # 2026: 7 of 62 fetches went to short-usable pages while missing ones
    # later in the list got none). Input order within each pass.
    order = [u for u in uris if not is_usable(state[u][3])] + \
        [u for u in uris if is_usable(state[u][3]) and not is_full(state[u][3])]
    for uri in order:
        m, prior, attempts, cap = state[uri]
        state[uri] = (m, prior, attempts, await _fetch_routes(
            uri, m, prior, attempts, cap, b, end, store, fetchers, skipped, skip_since, lasting_since))
    for uri in uris:
        m, prior, attempts, cap = state[uri]
        cap = dict(cap)
        cap["details"] = {**(cap.get("details") or {}), "attempts": attempts}
        out[uri] = cap
    return out


async def _provider_text_capture(store, uri: str, pt: dict, m: dict, prior: list, cap: dict, attempts: list,
                                 max_chars: int) -> dict:
    """Text the provider already fetched for this hit, as a capture. An
    identical earlier row (same method and text) is reused, not appended
    again. Text the provider marked as cut is "possibly_truncated", never
    "usable", so it neither counts as complete nor stops a full fetch."""
    ptext = str(pt.get("text") or "").replace("\x00", "")[:max_chars]
    cls = classify(ptext, title=m.get("title"), summary=m.get("summary"), cap=max_chars)
    if pt.get("truncated"):
        cls = {**cls, "truncated": True,
               "quality": "possibly_truncated" if cls["quality"] == "usable" else cls["quality"]}
    method = str(pt.get("method") or "provider_text")
    if method not in METHODS:
        method = "provider_text"
    row = _new_row(uri, method, ptext, cls, meta=m, now=_now(),
                   extra={"provider_text": True, "provider_method": str(pt.get("method") or "")})
    same = next((p for p in prior if p.get("method") == method and p.get("text_hash") == row["text_hash"]
                 and p.get("quality") == row["quality"] and p.get("chars") == row["chars"]), None)
    if same is not None:
        row = dict(same)
        attempts.append({"method": row["method"], "capture_id": row.get("id"), "quality": row["quality"],
                         "chars": row.get("chars"), "provider_text": True, "reused": True})
    else:
        try:
            row["id"] = await asyncio.to_thread(store.append, row)
            attempts.append({"method": row["method"], "capture_id": row["id"], "quality": row["quality"],
                             "chars": row["chars"], "error": row.get("error"), "provider_text": True})
        except Exception as e:  # recorded; the fetch routes still run
            attempts.append({"method": row["method"], "quality": row["quality"], "chars": row["chars"],
                             "error": f"capture store failed: {type(e).__name__}: {e}"[:300]})
            return cap
    if is_full(row) or (is_usable(row) and not is_usable(cap)):
        return row
    return cap


async def _fetch_routes(uri: str, m: dict, prior: list, attempts: list, cap: dict, b, end, store, fetchers,
                        skipped: dict, skip_since, lasting_since) -> dict:
    """The fetch routes for one URI, in ``b.methods`` order, while the
    budget and the deadline last. Returns the capture to use."""
    if is_full(cap):
        return cap
    # A short-usable stored text still tries a fetch for the full
    # page while the budget lasts; it stays the capture if none comes.
    failed_before = _failed_routes(prior, skip_since, lasting_since)
    for method in b.methods:
        if method in skipped:
            continue
        if method in failed_before:
            attempts.append({"method": method, "skipped_failed": True, "capture_id": failed_before[method],
                             "error": "this route already failed for this article for a reason that "
                                      f"does not change (within {LASTING_FAILURE_DAYS} days)"})
            continue
        if b.past_deadline(end):
            attempts.append({"method": method, "error": "deadline reached before this fetch",
                             "deadline": True})
            break
        if not b.take():
            attempts.append({"method": method, "error": "fetch budget spent", "budget_spent": True})
            break
        t0 = time.monotonic()
        limit = b.timeout if end is None else max(0.1, min(b.timeout, end - t0))
        try:
            got = await asyncio.wait_for(fetchers[method](uri, b.max_chars), timeout=limit)
        except asyncio.TimeoutError:
            got = {"error": f"timeout after {limit:g}s"}
        except Exception as e:  # a route failure is recorded, never raised
            got = {"error": f"{type(e).__name__}: {e}"[:300]}
        ms = int((time.monotonic() - t0) * 1000)
        if got.get("skipped"):
            b.used -= 1
            skipped[method] = str(got.get("error") or "not configured")[:200]
            attempts.append({"method": method, "skipped": True, "error": skipped[method]})
            continue
        # Postgres refuses NUL in text, whatever route the page came by.
        text = (got.get("text") or "").replace("\x00", "")[:b.max_chars]
        if got.get("error"):
            cls = {"quality": "missing", "truncated": False, "error": str(got["error"])[:300],
                   "details": {"chars": 0}}
        else:
            cls = classify(text, title=m.get("title"), summary=m.get("summary"),
                           cap=got.get("cap") or b.max_chars)
        extra = {"latency_ms": ms, "status": got.get("status")}
        if got.get("error"):
            extra["retryable"] = is_retryable(got.get("error"), got.get("status"))
            if got.get("unexplained"):
                extra["unexplained"] = True
        row = _new_row(uri, method, text, cls, meta=m, now=_now(), extra=extra)
        try:
            row["id"] = await asyncio.to_thread(store.append, row)
        except Exception as e:  # recorded on this URI; the call goes on
            logger.warning("source-capture: could not store the %s capture for %s: %s", method, uri, e)
            attempts.append({"method": method, "quality": row["quality"], "chars": row["chars"],
                             "error": f"capture store failed: {type(e).__name__}: {e}"[:300],
                             "latency_ms": ms})
            continue
        attempts.append({"method": method, "capture_id": row["id"], "quality": row["quality"],
                         "chars": row["chars"], "error": row.get("error"), "latency_ms": ms})
        if is_full(row):
            return row
        if is_usable(row) and not is_usable(cap):
            cap = row
    return cap


def capture_summary(captures: dict, budget=None) -> dict:
    """Counts for a coverage record: by quality, by method, usable, fetch
    attempts and failures."""
    by_q: Dict[str, int] = {}
    by_m: Dict[str, int] = {}
    fetches = failures = 0
    skipped: Dict[str, str] = {}
    for c in (captures or {}).values():
        by_q[c.get("quality")] = by_q.get(c.get("quality"), 0) + 1
        by_m[c.get("method")] = by_m.get(c.get("method"), 0) + 1
        for a in (c.get("details") or {}).get("attempts") or []:
            if a.get("skipped"):
                skipped[a.get("method")] = a.get("error")
                continue
            if a.get("skipped_failed") or a.get("deadline"):
                continue
            if a.get("method") in FETCH_METHODS and not a.get("reused") and not a.get("budget_spent"):
                fetches += 1
                failures += 0 if a.get("quality") in USABLE_QUALITIES and not a.get("error") else 1
    b = CaptureBudget.of(budget) if budget is not None else None
    short = by_q.get("short_usable", 0)
    return {"articles": len(captures or {}), "usable": sum(1 for c in (captures or {}).values() if is_usable(c)),
            "by_quality": by_q, "by_method": by_m, "fetch_attempts": fetches, "fetch_failures": failures,
            "routes_skipped": skipped,
            # The limit stated with the count, so a reader sees it.
            **({"short_usable": short,
                "short_usable_limit": (f"{short} articles were read from original text of {MIN_SHORT_USABLE_CHARS} "
                                       f"to {MIN_CHARS - 1} characters that matches the title (a lede or wire "
                                       "item): an event from them rests on that short text only")}
               if short else {}),
            **({"fetch_budget": b.fetches, "fetch_budget_used": b.used} if b else {})}


_TABLE_SEEN = False


def captures_disabled_by_env() -> bool:
    """WILEY_SOURCE_CAPTURES can only turn captures off (0, false, no, off).
    The same rule as wiley_evidence_search.captures_on."""
    return (os.getenv("WILEY_SOURCE_CAPTURES", "") or "").strip().lower() in ("0", "false", "no", "off")


def captures_table_exists(db=None) -> bool:
    """True when migration ev_005's wiley_source_captures table exists. A
    yes is remembered for the process; a no is asked again next time, so a
    site that runs the migration later turns captures on without a
    restart. Any error counts as no."""
    global _TABLE_SEEN
    if _TABLE_SEEN:
        return True
    try:
        from sqlalchemy import text as sa_text
        if db is None:
            from app.database import get_database_instance
            db = get_database_instance()
        row = db.facade._fetchone_with_rollback(sa_text(
            "SELECT to_regclass('public.wiley_source_captures') IS NOT NULL"))
        _TABLE_SEEN = bool(row and row[0])
    except Exception as e:  # no database, no table: captures stay off
        logger.debug("source-capture: table check failed: %s", e)
        return False
    return _TABLE_SEEN
