"""The shapes the package takes in and gives back.

A :class:`Citation` is one sentence (or claim) in a generated document,
attributed to one URL. A :class:`Document` is a caller's list of them with
the policy and budget to apply. The results (:class:`PageRecord`,
:class:`CitationResult`, :class:`DocumentResult`) serialise to one JSON
schema that the report generators, the MCP tools, the UI, the audit export
and the replay all read. New checks add ``check`` and ``outcome`` values;
they never change an existing field.
"""
from __future__ import annotations

import dataclasses
import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


def sha256(text: Optional[str]) -> Optional[str]:
    if text is None:
        return None
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def _asdict(obj: Any) -> Any:
    if dataclasses.is_dataclass(obj):
        return {k: _asdict(v) for k, v in dataclasses.asdict(obj).items()}
    if isinstance(obj, (list, tuple)):
        return [_asdict(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _asdict(v) for k, v in obj.items()}
    if isinstance(obj, (set, frozenset)):
        return sorted(obj)
    return obj


class _Dict:
    def to_dict(self) -> Dict[str, Any]:
        return _asdict(self)

    def to_json(self, **kw: Any) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, default=str, **kw)


# ── input ─────────────────────────────────────────────────────────────────

@dataclass
class Citation(_Dict):
    ref: str                                  # the caller's id: "A3", "E1412", "[7]"
    url: str                                  # as printed in the output
    claim_text: str                           # the sentence attributed to the url
    printed_title: Optional[str] = None       # the title the output prints, if any
    quote: Optional[str] = None               # a verbatim quote the output attributes to the page
    article_id: Optional[Any] = None          # the caller's article key when it knows one

    @property
    def claim_hash(self) -> str:
        return sha256(" ".join((self.claim_text or "").split()))  # type: ignore[return-value]


@dataclass
class Budget(_Dict):
    fetches: int = 60            # per document, all routes (about 1.5 per distinct URL)
    deadline_s: float = 120.0    # the whole run
    concurrency: int = 6
    fresh: bool = False          # ignore captures younger than the TTL
    fetch_timeout_s: float = 10.0
    max_bytes: int = 1_000_000


@dataclass
class Policy(_Dict):
    """How a document verdict follows from its citations. Policies are data:
    callers pass a name and the runner loads the stored definition (section
    4.5 of the spec)."""
    name: str = "customer_report_strict"
    hold_on: List[str] = field(default_factory=lambda: ["contradicted", "unsupported", "unreachable"])
    unchecked_holds: bool = True            # fail closed by default
    allow_open_web: bool = False            # URLs not in our articles are "unknown", not failures
    min_verified_share: Optional[float] = None
    methods: List[str] = field(default_factory=list)   # finders, validators and enrichers to run; empty = the default set
    patterns: Dict[str, str] = field(default_factory=dict)  # extra named regexes for the regex_patterns validator
    hold_on_reputation: List[str] = field(default_factory=list)  # reputation outcomes that hold the document, e.g. ["fail"]
    hold_on_origin: List[str] = field(default_factory=list)      # origin outcomes that hold the document, e.g. ["rewrite"]
    hold_on_liveness: List[str] = field(default_factory=list)    # link outcomes that hold the document, e.g. ["dead"]


#: A link that no longer exists. A customer report must not cite one (owner, 25 Oct 2026:
#: "if an LLM cites an article with a URI and title these should exist"). Blocked, paywalled
#: and unreachable pages are not here: the article is still there for a reader.
GONE_LINKS = ["dead", "soft_404", "redirect_home"]


DEFAULT_POLICIES: Dict[str, Policy] = {
    "customer_report_strict": Policy(hold_on_liveness=list(GONE_LINKS)),
    "interactive_advisory": Policy(name="interactive_advisory", hold_on=["contradicted"],
                                   unchecked_holds=False),
    "open_web_research": Policy(name="open_web_research", hold_on=["contradicted", "unsupported"],
                                unchecked_holds=False, allow_open_web=True),
}


@dataclass
class Document(_Dict):
    caller: str                              # "desk_briefing", "newsletter", "mcp", ...
    document_ref: str                        # the caller's id for the document
    site: str                                # tenant or workspace
    citations: List[Citation]
    policy: Any = "customer_report_strict"   # a Policy or the name of one
    budget: Budget = field(default_factory=Budget)
    trigger_kind: str = "generation"         # generation | approve_click | shadow | replay | cli | mcp
    triggered_by: str = "unknown"            # user id or service name
    text: Optional[str] = None               # the document text as checked, for document_hash

    @property
    def document_hash(self) -> str:
        base = self.text if self.text is not None else json.dumps(
            [(c.ref, c.url, c.claim_text) for c in self.citations], ensure_ascii=False)
        return sha256(base)  # type: ignore[return-value]


# ── output ────────────────────────────────────────────────────────────────

@dataclass
class Finding(_Dict):
    check: str          # identity | liveness | quality | title | passage | datapoints
    version: str        # "liveness/1"
    outcome: str        # per check
    why: str            # one plain sentence
    evidence: Dict[str, Any] = field(default_factory=dict)
    cost: Dict[str, Any] = field(default_factory=dict)


@dataclass
class Capture(_Dict):
    """One attempt to get a page's text, as stored in ``page_captures``."""
    url: str
    canonical_url: str
    method: str                              # stored | direct | firecrawl | brightdata
    fetched_at: str
    status: Optional[int] = None
    final_url: Optional[str] = None
    page_title: Optional[str] = None
    body_text: Optional[str] = None          # main body (trafilatura precision / regions removed)
    full_text: Optional[str] = None          # whole page text
    body_hash: Optional[str] = None
    html_hash: Optional[str] = None
    chars: int = 0
    quality: str = "missing"
    extractor: Optional[str] = None          # trafilatura | markdown | stored
    extractor_version: Optional[str] = None
    error: Optional[str] = None
    retryable: bool = False
    cost_ms: int = 0
    regions: Dict[str, Any] = field(default_factory=dict)   # offsets of title / link / furniture lines
    id: Optional[int] = None
    run_id: Optional[int] = None
    from_cache: bool = False


@dataclass
class PageRecord(_Dict):
    url: str
    canonical_url: str
    final_url: Optional[str] = None
    article_id: Optional[Any] = None
    capture_id: Optional[int] = None
    page_title: Optional[str] = None
    stored_title: Optional[str] = None       # the title we hold for the article, what the writer was given
    published: Optional[str] = None          # the stored article's publication date, when known
    liveness: str = "unchecked"
    quality: str = "unchecked"
    identity: str = "unchecked"
    reputation: str = "not_requested"        # Reputation check outcome (pass/warn/fail/neutral/unchecked)
    origin: str = "not_requested"            # Origin check outcome (clean/acceptable/rewrite/unchecked)
    findings: List[Finding] = field(default_factory=list)
    attempts: List[Capture] = field(default_factory=list)
    checked_at: Optional[str] = None
    from_cache: bool = False
    capture: Optional[Capture] = None        # the usable capture, when there is one (text included)

    def usable(self) -> bool:
        return self.capture is not None and self.capture.quality in USABLE_QUALITIES


USABLE_QUALITIES = frozenset({"usable", "short_usable", "possibly_truncated"})


@dataclass
class CitationResult(_Dict):
    ref: str
    url: str
    canonical_url: Optional[str]
    article_id: Optional[Any]
    capture_id: Optional[int]
    verdict: str                              # verified | partial | unsupported | contradicted | unreachable | unchecked
    findings: List[Finding] = field(default_factory=list)
    claim_hash: Optional[str] = None
    why: str = ""


@dataclass
class SentenceResult(_Dict):
    """One claim across every page cited for it. A sentence that cites two
    pages is supported when each of its datapoints is in at least one of
    them; a figure absent from one page but present in the other is not a
    miss. The policy is applied to these, not to the per-citation rows."""
    claim_hash: str
    claim_text: str
    refs: List[str]
    verdict: str
    why: str
    citation_verdicts: Dict[str, str] = field(default_factory=dict)


@dataclass
class DocumentResult(_Dict):
    run_id: Optional[int]
    schema_version: str
    verdict: str                              # pass | hold | pass_with_unchecked
    counts: Dict[str, Any]
    pages: List[PageRecord]
    citations: List[CitationResult]
    sentences: List["SentenceResult"] = field(default_factory=list)
    skipped: List[Dict[str, Any]] = field(default_factory=list)
    versions: Dict[str, str] = field(default_factory=dict)
    policy: Dict[str, Any] = field(default_factory=dict)
    budget_used: Dict[str, Any] = field(default_factory=dict)
    started_at: Optional[str] = None
    finished_at: Optional[str] = None
