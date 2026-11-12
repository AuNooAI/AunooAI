"""The methods a check uses to find and to validate, as plug-ins.

A check (``checks.py``) asks a question: is the quote in the body, are the
datapoints in the body. A *method* is one way of answering part of it, and
checks run the methods a policy enables. Two roles:

* a **Finder** locates a span of the body for a claim or a quote;
* a **Validator** extracts datapoints from the sentence and decides, one by
  one, whether the body carries them.

Every method declares a ``KIND``: ``deterministic`` or ``model``. The verdict
is computed from deterministic methods only (``citations.verdict_for``). A
model method produces its own labelled reading, recorded with its evidence
and cost, shown beside the verdict and never in it. That is the rule that
makes a model method safe to add: it can be wrong without making the record
wrong.

To add a method: subclass :class:`Finder` or :class:`Validator`, give it a
``NAME``, a ``VERSION`` and a ``KIND``, and it registers itself. The docs
regenerate from ``describe()``, the versions hash picks it up, and a policy
names it in ``methods`` to switch it on. ``DEFAULT_METHODS`` is what runs
when a policy says nothing.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from app.sourcecheck import textmatch as tm

FINDERS: Dict[str, type] = {}
VALIDATORS: Dict[str, type] = {}
ENRICHERS: Dict[str, type] = {}   # page-level lookups and scans: what kind of source is this, is the page itself AI-written


@dataclass
class Span:
    start: int
    end: int
    text: str
    match: str                 # exact | whitespace | markdown | typographic | pattern:<name> | chunk


@dataclass
class Datapoint:
    kind: str                  # figure | date | name | pattern
    text: str
    found: Optional[bool]      # True in body, False not, None could not decide
    via: Optional[str] = None  # body | publication_date | attribution | full_text
    note: Optional[str] = None


class Method:
    NAME = ""
    VERSION = "1"
    KIND = "deterministic"     # deterministic | model
    ROLE = ""                  # finder | validator
    DESCRIPTION = ""

    @classmethod
    def version(cls) -> str:
        return f"{cls.NAME}/{cls.VERSION}"

    @classmethod
    def describe(cls) -> Dict[str, Any]:
        return {"name": cls.NAME, "version": cls.version(), "kind": cls.KIND, "role": cls.ROLE,
                "description": " ".join((cls.DESCRIPTION or cls.__doc__ or "").split())}


class Finder(Method):
    ROLE = "finder"

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        if cls.NAME:
            FINDERS[cls.NAME] = cls

    def find(self, quote: str, full_text: str, body_text: str, *, skip=None) -> Optional[Span]:
        raise NotImplementedError


class Enricher(Method):
    """A page-level lookup or scan that says something about the source, not
    about the sentence: the outlet's Media Bias/Fact Check record, whether the
    page reads as AI-written. It never touches the citation verdict; a policy
    may hold a document on its outcome (``hold_on_reputation``,
    ``hold_on_origin``)."""
    ROLE = "enricher"

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        if cls.NAME:
            ENRICHERS[cls.NAME] = cls

    async def enrich(self, host, rec) -> Optional[Dict[str, Any]]:
        raise NotImplementedError


class Validator(Method):
    ROLE = "validator"

    def __init_subclass__(cls, **kw):
        super().__init_subclass__(**kw)
        if cls.NAME:
            VALIDATORS[cls.NAME] = cls

    def validate(self, sentence: str, body: str, full: str, *, context: Dict[str, Any]) -> List[Datapoint]:
        raise NotImplementedError


def method_versions(names: Optional[Iterable[str]] = None) -> Dict[str, str]:
    all_methods = {**FINDERS, **VALIDATORS, **ENRICHERS}
    return {n: all_methods[n].version() for n in sorted(names or all_methods) if n in all_methods}


def methods_hash(names: Optional[Iterable[str]] = None) -> str:
    return hashlib.sha256("|".join(f"{k}={v}" for k, v in method_versions(names).items()).encode()).hexdigest()


# ── deterministic finders ────────────────────────────────────────────────

class ExactPassage(Finder):
    """The quote's words in the body, character for character, case included.
    Forgiven and recorded: a line break for a space, markup around the same
    words, typographic quotes or dashes for straight ones."""
    NAME = "exact_passage"
    VERSION = "1"

    def find(self, quote, full_text, body_text, *, skip=None):
        hit = tm.find_passage(full_text, quote, skip=skip)
        if hit is None:
            return None
        return Span(hit["start"], hit["end"], hit["quote"], hit["match"])


# ── deterministic validators ─────────────────────────────────────────────

class Figures(Validator):
    """Every figure in the sentence must be in the body, after normalising
    separators, k / m / bn / trillion, lakh / crore, percents and ratios.
    Years and small counts are exempt. A number written out counts ("Fifty-two"
    is 52). A range written without a unit ("0.1 to 0.8") matches a page that
    gives both ends with theirs. A figure only in the full page, outside the
    article body, is reported as such."""
    NAME = "figures"
    #: 2: compound number words ("Fifty-two"); a unit-less range against ends written with their unit
    VERSION = "2"

    def validate(self, sentence, body, full, *, context):
        pool_body, pool_full = tm.values_in(body), tm.values_in(full)
        out: List[Datapoint] = []
        for raw, value, kind in tm.figures_in(sentence):
            if tm.value_supported(value, kind, pool_body):
                out.append(Datapoint("figure", raw, True, "body"))
            elif tm.value_supported(value, kind, pool_full):
                out.append(Datapoint("figure", raw, False, "full_text", "on the page but outside the article body"))
            else:
                out.append(Datapoint("figure", raw, False))
        return out


class Names(Validator):
    """Every distinctive name in the sentence must be in the body, by word
    form ("India" for "Indian"). The cited outlet's own name is attribution,
    not a datapoint."""
    NAME = "names"
    #: 2: underscores fold away (markdown italics); hashtags count ("#BsidesLondon"); the
    #:    capitalised run as written counts ("System Two Security"); a two-word name may
    #:    appear by one of its words ("Novo"); plurals of everyday acronyms and single
    #:    title-case words inside a quoted phrase are not names (measured 25 Oct 2026)
    VERSION = "2"

    def validate(self, sentence, body, full, *, context):
        fbody, ffull = tm.fold(body), tm.fold(full)
        tag_words, tags = tm.hashtag_forms(body)
        fbody_x = f"{fbody} {tag_words}" if tag_words else fbody
        printed = context.get("printed_title") or ""
        outlet_words = set(tm.fold(printed).split()) | set(
            w for w in re.split(r"[.\-]", (context.get("host") or "").lower()) if len(w) > 2)
        out: List[Datapoint] = []
        for name, run in tm.name_runs(sentence):
            squashed = tm.fold(name).replace(" ", "")
            short = None
            if tm.name_supported(name, fbody_x) or (run != name and tm.term_in(run, fbody)) or squashed in tags:
                out.append(Datapoint("name", name, True, "body"))
            elif (tm.fold(name) and tm.fold(name) == tm.fold(printed)) or \
                    (len(squashed) >= 4 and any(squashed in w or w in squashed for w in outlet_words if len(w) >= 4)):
                out.append(Datapoint("name", name, True, "attribution"))
            elif (short := tm.short_form_in(name, body)) is not None:
                out.append(Datapoint("name", name, True, "body", f"by the word {short!r}"))
            elif tm.name_supported(name, ffull):
                out.append(Datapoint("name", name, False, "full_text", "on the page but outside the article body"))
            else:
                out.append(Datapoint("name", name, False))
        return out


class Dates(Validator):
    """Every date written out in the sentence must be in the body, by day when
    the sentence gives one. A day framed with a reporting or announcing verb
    ("reported on 17 September") may equal the article's own publication date
    within one day. A bare month matches nothing but the body."""
    NAME = "dates"
    VERSION = "1"

    def validate(self, sentence, body, full, *, context):
        pub = tm.published_date(context.get("published"))
        out: List[Datapoint] = []
        for raw, parsed, has_day in tm.dates_in(sentence):
            if tm.date_supported(parsed, has_day, raw, body):
                out.append(Datapoint("date", raw, True, "body"))
            elif pub is not None and parsed is not None and abs((parsed - pub).days) <= 1 \
                    and tm.is_reporting_date(sentence, raw):
                out.append(Datapoint("date", raw, True, "publication_date", f"the article's own date, {pub.isoformat()}"))
            elif tm.date_supported(parsed, has_day, raw, full):
                out.append(Datapoint("date", raw, False, "full_text", "on the page but outside the article body"))
            else:
                out.append(Datapoint("date", raw, False))
        return out


class RegexPatterns(Validator):
    """Named patterns that must appear in the body exactly as they appear in
    the sentence: CVE ids, software versions, currency amounts with their
    unit, ticker symbols, and any pattern a policy adds under ``patterns``.
    A pattern datapoint that is missing counts like a missing figure."""
    NAME = "regex_patterns"
    VERSION = "1"
    DEFAULT_PATTERNS: Dict[str, str] = {
        "cve": r"\bCVE-\d{4}-\d{4,7}\b",
        "version": r"\bv?\d+\.\d+(?:\.\d+){1,2}\b",
        "money": r"(?<![\w.])(?:[$€£]\s?\d[\d,]*(?:\.\d+)?\s?(?:k|m|mn|bn|million|billion|trillion)?|\d[\d,]*(?:\.\d+)?\s?(?:USD|EUR|GBP|INR|JPY|CHF)\b)",
        "ticker": r"(?<![\w$])\$[A-Z]{2,5}\b",
        "cvss": r"\bCVSS\s*(?:v?\d(?:\.\d)?\s*)?(?:score\s*)?(?:of\s*)?\d{1,2}(?:\.\d)?\b",
    }

    def validate(self, sentence, body, full, *, context):
        patterns = dict(self.DEFAULT_PATTERNS)
        patterns.update({str(k): str(v) for k, v in (context.get("patterns") or {}).items()})
        fb, ff = _squash(body), _squash(full)
        out: List[Datapoint] = []
        seen = set()
        for name, pat in patterns.items():
            try:
                rx = re.compile(pat, re.I)
            except re.error:
                continue
            for m in rx.finditer(sentence or ""):
                text = m.group(0).strip()
                key = (name, _squash(text))
                if not text or key in seen:
                    continue
                seen.add(key)
                sq = _squash(text)
                if sq in fb:
                    out.append(Datapoint("pattern", text, True, "body", name))
                elif sq in ff:
                    out.append(Datapoint("pattern", text, False, "full_text", f"{name}: on the page but outside the article body"))
                else:
                    out.append(Datapoint("pattern", text, False, None, name))
        return out


def _squash(s: str) -> str:
    return re.sub(r"[\s,]", "", (s or "").lower())


# ── model finder: a labelled side reading, never a verdict ───────────────

class JevParaphrase(Finder):
    """Jev reads the body's three most relevant chunks against the claim and
    says whether one of them states it, with probabilities. For sentences
    that paraphrase their source and cite no quote, this is the only method
    that can speak to the wording. It is a model: its reading is recorded with
    the chunk and the probabilities, shown beside the verdict, and never
    changes the verdict. Off unless a policy names it."""
    NAME = "jev_paraphrase"
    VERSION = "1"
    KIND = "model"
    USE_CASE = "sourcecheck:paraphrase"
    CHUNK_CHARS = 2500
    TOP_CHUNKS = 3

    def __init__(self, host=None):
        self.host = host

    def questions(self, n: int) -> Dict[str, Dict[str, Any]]:
        q: Dict[str, Dict[str, Any]] = {
            "relation": {
                "type": "choice",
                "instructions": "How do the `sources` relate to `claim`? Judge only what the sources state; a claim that adds a "
                                "date, figure, name or cause the sources do not contain is not supported. Read the polarity: a "
                                "claim that negates or reverses what a source says contradicts it even when every name and figure matches.",
                "criteria": {
                    "supports": "At least one source states the claim or directly implies it, including its specifics",
                    "contradicts": "A source states the opposite, or gives a different date, figure, actor or outcome for the same thing",
                    "says_nothing": "No source addresses what the claim asserts, or the claim adds a specific the sources do not contain",
                },
            },
        }
        for i in range(n):
            q[f"src_{i}"] = {"type": "noul",
                             "instructions": f"Does `sources[{i}]` on its own state `claim`, including the claim's specifics?",
                             "criteria": {"true": "This passage states or directly implies the claim",
                                          "false": "This passage does not address the claim, only part of it, or contradicts it"}}
        return q

    def read(self, claim: str, body: str) -> Dict[str, Any]:
        """{outcome, probabilities, chunk, chunk_p, latency_ms, response, error}; outcome is
        supports / contradicts / says_nothing / unchecked."""
        jev = getattr(self.host, "jev", None)
        if jev is None:
            return {"outcome": "unchecked", "error": "no Jev on this host"}
        chunks = tm.chunks_of(body, self.CHUNK_CHARS)
        ranked = tm.rank_chunks(claim, chunks, self.TOP_CHUNKS)
        if not ranked:
            return {"outcome": "unchecked", "error": "empty body"}
        sources = [{"ref": f"chunk {i}", "text": c} for i, c in ranked]
        started = time.monotonic()
        try:
            out = jev({"claim": claim, "sources": sources}, self.questions(len(sources)), use_case=self.USE_CASE)
        except Exception as e:  # noqa: BLE001
            return {"outcome": "unchecked", "error": f"{type(e).__name__}: {e}"[:200]}
        latency = int((time.monotonic() - started) * 1000)
        if not out or not isinstance(out, dict) or "answers" not in out:
            return {"outcome": "unchecked", "error": "no answer", "latency_ms": latency, "response": out}
        a = out["answers"]
        rel = a.get("relation") or {}
        probs = {k: float(v) for k, v in (rel.get("probabilities") or {}).items()}
        choice = rel.get("choice")
        best_i, best_p = None, -1.0
        for i in range(len(sources)):
            p = float((a.get(f"src_{i}") or {}).get("noul", 0.0) or 0.0)
            if p > best_p:
                best_i, best_p = i, p
        outcome = choice if choice in ("supports", "contradicts", "says_nothing") else "unchecked"
        return {"outcome": outcome, "probabilities": probs, "chunk": sources[best_i]["ref"] if best_i is not None else None,
                "chunk_text": sources[best_i]["text"][:600] if best_i is not None else None, "chunk_p": round(best_p, 3),
                "latency_ms": latency, "response": out, "model": out.get("model") or "jev",
                "response_hash": hashlib.sha256(json.dumps(out, sort_keys=True, default=str).encode()).hexdigest()}

    def find(self, quote, full_text, body_text, *, skip=None):
        return None   # a model does not locate exact spans; it reads chunks (see read())


# ── enrichers: about the source, never about the verdict ─────────────────

class MbfcReputation(Enricher):
    """The outlet's Media Bias/Fact Check record, through the saas trust
    service (the Source station: factual reporting, bias, credibility; and the
    Owner station). A lookup, not a judgement. Neutral means the outlet is not
    rated, never that it is clean."""
    NAME = "mbfc_reputation"
    VERSION = "1"

    async def enrich(self, host, rec):
        fn = getattr(host, "reputation", None)
        if fn is None:
            return None
        return await fn([rec.url])


class AiTells(Enricher):
    """A heuristic scan of the page body for the marks of AI-written prose
    (the house AI-tells rules: tells per thousand words, by type). Says
    whether the cited page itself reads as AI-written. Rules, not a model."""
    NAME = "ai_tells"
    #: 2: house typography rules are not counted on a published page; short pages are
    #:    unchecked; "rewrite" needs four tells of two kinds (12 Nov 2026)
    VERSION = "2"

    async def enrich(self, host, rec):
        fn = getattr(host, "ai_tells", None)
        if fn is None or rec.capture is None or not (rec.capture.body_text or "").strip():
            return None
        return await fn(rec.capture.body_text)


DEFAULT_METHODS: Tuple[str, ...] = ("exact_passage", "figures", "names", "dates", "regex_patterns", "mbfc_reputation", "ai_tells")


def _cls(n: str):
    return FINDERS.get(n) or VALIDATORS.get(n) or ENRICHERS.get(n)


def enabled(names: Optional[Sequence[str]]) -> List[str]:
    names = list(names) if names else list(DEFAULT_METHODS)
    return [n for n in names if _cls(n) is not None]


def deterministic(names: Sequence[str]) -> List[str]:
    return [n for n in names if _cls(n).KIND == "deterministic"]


def model_methods(names: Sequence[str]) -> List[str]:
    return [n for n in names if _cls(n).KIND == "model"]


def enrichers(names: Sequence[str]) -> List[str]:
    return [n for n in names if n in ENRICHERS]
