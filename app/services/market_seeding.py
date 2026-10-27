"""Find groups of Reddit posts that look seeded, from the posts alone.

Spec: docs/SPEC_reddit_seeding_detection.md. "Seeding" here means a
coordination pattern: several accounts posting copies of one text, or naming
the same vendor in a short burst across subreddits, from accounts created
close together. It says nothing about who wrote the posts or why.

Everything in this module works on plain data, with no database or network
access, so the store (market_seeding_store) and the measurement scripts run
exactly the same rules. Every threshold below names the measurement in the
spec's section 4 that set it.
"""
from __future__ import annotations

import hashlib
import itertools
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.services.market_corpus import _CLUSTER_STOP, _content_words

# ---------------------------------------------------------------------------
# Thresholds
# ---------------------------------------------------------------------------

#: A copy needs at least this many content words in each post. Link posts with
#: a one-line body fall under it, so two people sharing one news link are not a
#: copy (4.1).
COPY_MIN_WORDS = 15
#: Word-set overlap (Jaccard) at which two posts by different authors are a
#: copy. Of about 103,000 pairs in the AI SOC topic only four scored above 0.31
#: (0.97, 0.94, 0.74, 0.64), so 0.50 sits well clear of ordinary overlap (4.1).
COPY_JACCARD = 0.50
#: A burst: posts naming one vendor within this many hours of the earliest,
#: from at least three authors in at least two subreddits. In 90 days it fired
#: only on 21 October, the Mate campaign (4.2).
BURST_HOURS = 6
BURST_MIN_AUTHORS = 3
BURST_MIN_SUBS = 2
#: The anchor vendor is named in this share of the group's vendor-naming posts.
ANCHOR_SHARE = 0.8
ANCHOR_MIN_POSTS = 3
#: A phrase is rare when fewer than this share of the topic's posts contain it.
PHRASE_RARE = 0.01
#: P4 phrases are runs of this many to four content words. Two-word runs
#: matched everyday English against a vendor's 300 own posts ("don't want",
#: "walking into") on bugfixing, 27 Oct 2026.
PHRASE_MIN_WORDS = 3
#: ...and a seed post needs at least this many of them. Single matches were
#: noise ("they need make", "remote code execution", a city name); posts
#: quoting a vendor share several overlapping runs.
PHRASE_MIN_SHARED = 2
#: Creation wave: at least WAVE_MIN accounts, and at least WAVE_SHARE of the
#: dated ones, created within WAVE_DAYS. It fires for 0.7-9.8% of random author
#: groups, where "young accounts" fires for 36-57% (4.4).
WAVE_DAYS = 21
WAVE_MIN = 3
WAVE_SHARE = 0.5
#: Accounts younger than this at their first seed post count as young (A2).
YOUNG_DAYS = 365
#: A group needs this many different authors.
GROUP_MIN_AUTHORS = 3
#: A short vendor name found as a lowercase word in this share of the topic's
#: posts is a common word, not a name ("Prompt", "Token", "Elastic") (6.3).
SHORT_NAME_COMMON = 0.005
#: ...and in at least this many posts. In a small topic one stray "mate" is
#: already over 0.5%. On the measured topics (487 and 723 posts) 0.5% is
#: more than two posts anyway, so this changes nothing there.
SHORT_NAME_COMMON_MIN_POSTS = 3
#: Above this many posts the all-pairs copy check is skipped (6.12).
MAX_POSTS_FOR_COPIES = 5000

#: Words removed from a vendor term to make its short name (6.3).
GENERIC_WORDS = {"security", "ai", "labs", "inc", "cyber", "soc", "systems",
                 "software", "technologies"}

GRADE_PROBABLE = "probable"
GRADE_POSSIBLE = "possible"


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

@dataclass
class Post:
    uri: str
    author: str                 # canonical handle, lowercase
    subreddit: str              # lowercase
    time: Optional[datetime]    # UTC, or None when it could not be parsed
    title: str = ""
    body: str = ""
    likes: Optional[int] = None
    author_display: str = ""    # the handle as Reddit shows it
    has_market_row: bool = True
    hidden: bool = False        # the relevance decision hides it from readers
    # Filled by prepare()
    words: Set[str] = field(default_factory=set)
    vendors: Set[str] = field(default_factory=set)

    @property
    def text(self) -> str:
        return f"{self.title or ''} {self.body or ''}".strip()


@dataclass
class VendorMatcher:
    vendor: str
    terms: List[str]
    short: List[str]
    excludes: List[str] = field(default_factory=list)
    _term_re: List[re.Pattern] = field(default_factory=list, repr=False)
    _short_re: List[re.Pattern] = field(default_factory=list, repr=False)
    _excl_re: List[re.Pattern] = field(default_factory=list, repr=False)

    def compile(self) -> "VendorMatcher":
        self._term_re = [_phrase_re(t, re.I) for t in self.terms if t.strip()]
        self._short_re = [_phrase_re(s, 0) for s in self.short if s.strip()]
        self._excl_re = [_phrase_re(x, re.I) for x in self.excludes if x.strip()]
        return self

    def named_in(self, text: str) -> bool:
        if any(r.search(text) for r in self._excl_re):
            return False
        return (any(r.search(text) for r in self._term_re)
                or any(r.search(text) for r in self._short_re))


@dataclass
class Burst:
    vendor: str
    members: Set[int]           # indexes into the post list
    start: datetime


@dataclass
class Group:
    seeds: Set[int]
    context: Set[int]
    authors: Set[str]
    copies: List[Tuple[int, int, float]]
    bursts: List[Burst]
    post_signals: Dict[str, Any] = field(default_factory=dict)
    account_signals: Dict[str, Any] = field(default_factory=dict)
    grade: Optional[str] = None

    def key(self, posts: Sequence[Post]) -> str:
        return group_key([posts[i].uri for i in self.seeds])

    def post_points(self) -> int:
        return post_points(self.post_signals)


def group_key(uris: Iterable[str]) -> str:
    """SHA-1 of the sorted seed post URIs. It labels a group within one run."""
    return hashlib.sha1("\n".join(sorted(uris)).encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Vendor names (6.3)
# ---------------------------------------------------------------------------

def _phrase_re(phrase: str, flags: int) -> re.Pattern:
    words = [re.escape(w) for w in phrase.split() if w]
    return re.compile(r"(?<![\w-])" + r"\s+".join(words) + r"(?![\w-])", flags)


def short_names(term: str) -> List[str]:
    """"Mate Security" -> ["Mate"]; "Dropzone AI" -> ["Dropzone"]. A term with
    nothing generic to remove gives none."""
    t = (term or "").strip()
    stripped = re.sub(r"\.(ai|io)$", "", t, flags=re.I)
    core = [w for w in stripped.split() if w.lower() not in GENERIC_WORDS]
    rest = " ".join(core)
    if core and rest != t and len(rest) >= 3:
        return [rest]
    return []


def vendor_matchers(vendor_terms: Sequence[Dict[str, Any]],
                    short_name_overrides: Optional[Dict[str, Optional[List[str]]]] = None
                    ) -> List[VendorMatcher]:
    """Matchers from ``market_corpus.vendor_name_terms()`` rows.

    ``short_name_overrides`` maps a vendor name to its
    ``bw_brands.config.short_names``: a list replaces the generated short
    names, and ``[]`` turns them off.
    """
    overrides = short_name_overrides or {}
    out: List[VendorMatcher] = []
    for v in vendor_terms:
        name = v.get("vendor") or ""
        terms = [t for t in (v.get("terms") or []) if str(t).strip()]
        if name in overrides and overrides[name] is not None:
            shorts = [s for s in overrides[name] if str(s).strip()]
        else:
            shorts = []
            lowered_terms = {t.lower() for t in terms}
            for t in terms:
                for s in short_names(t):
                    if s.lower() not in lowered_terms and s.lower() not in {x.lower() for x in shorts}:
                        shorts.append(s)
        out.append(VendorMatcher(name, terms, shorts,
                                 list(v.get("excludes") or [])).compile())
    return out


def drop_common_short_names(matchers: Sequence[VendorMatcher],
                            texts: Sequence[str],
                            overridden: Iterable[str] = ()) -> List[Tuple[str, str, float]]:
    """Remove short names that are common lowercase words in the topic.

    Returns ``[(vendor, short name, share)]`` for what was dropped. Vendors in
    ``overridden`` keep their short names: an operator chose them.
    """
    keep_as_set = set(overridden)
    dropped: List[Tuple[str, str, float]] = []
    n = len(texts) or 1
    for m in matchers:
        if m.vendor in keep_as_set:
            continue
        kept = []
        for s in m.short:
            low = _phrase_re(s.lower(), 0)
            hits = sum(1 for t in texts if low.search(t))
            share = hits / n
            if share >= SHORT_NAME_COMMON and hits >= SHORT_NAME_COMMON_MIN_POSTS:
                dropped.append((m.vendor, s, round(share, 4)))
            else:
                kept.append(s)
        if len(kept) != len(m.short):
            m.short = kept
            m.compile()
    return dropped


def vendors_named(text: str, matchers: Sequence[VendorMatcher]) -> Set[str]:
    return {m.vendor for m in matchers if m.named_in(text)}


def vendor_words(matchers: Sequence[VendorMatcher]) -> Set[str]:
    """Every lowercase word of every vendor term and short name. The copy check
    removes them, so a copy with the vendor swapped still scores as a copy."""
    out: Set[str] = set()
    for m in matchers:
        for t in list(m.terms) + list(m.short):
            out.update(w for w in re.split(r"[\s.]+", t.lower()) if w)
    return out


def prepare(posts: Sequence[Post], matchers: Sequence[VendorMatcher]) -> None:
    """Fill each post's content words and the vendors it names."""
    vw = vendor_words(matchers)
    for p in posts:
        p.words = _content_words(p.title, p.body, vw)
        p.vendors = vendors_named(p.text, matchers)


# ---------------------------------------------------------------------------
# Forming groups (6.4)
# ---------------------------------------------------------------------------

def jaccard(a: Set[str], b: Set[str]) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def copy_edges(posts: Sequence[Post]) -> List[Tuple[int, int, float]]:
    """Pairs of posts by different authors whose word sets mostly overlap."""
    cand = [(i, p) for i, p in enumerate(posts) if len(p.words) >= COPY_MIN_WORDS]
    cand.sort(key=lambda x: len(x[1].words))
    out: List[Tuple[int, int, float]] = []
    for ai in range(len(cand)):
        i, a = cand[ai]
        la = len(a.words)
        for bi in range(ai + 1, len(cand)):
            j, b = cand[bi]
            # Sorted by size: once b is more than twice a's size the overlap
            # cannot reach 0.5 for this or any later b.
            if la < COPY_JACCARD * len(b.words):
                break
            if a.author == b.author:
                continue
            s = jaccard(a.words, b.words)
            if s >= COPY_JACCARD:
                out.append((min(i, j), max(i, j), round(s, 3)))
    return out


def bursts(posts: Sequence[Post]) -> List[Burst]:
    """Posts naming one vendor within BURST_HOURS of the earliest of them,
    from enough authors and subreddits. Bursts for one vendor that share a post
    are merged."""
    by_vendor: Dict[str, List[int]] = defaultdict(list)
    for i, p in enumerate(posts):
        if p.time is None:
            continue
        for v in p.vendors:
            by_vendor[v].append(i)
    out: List[Burst] = []
    window = timedelta(hours=BURST_HOURS)
    for vendor, ids in by_vendor.items():
        ids.sort(key=lambda i: posts[i].time)
        sets: List[Set[int]] = []
        for k, i in enumerate(ids):
            t0 = posts[i].time
            win = [j for j in ids[k:] if posts[j].time - t0 <= window]
            if (len({posts[j].author for j in win}) >= BURST_MIN_AUTHORS
                    and len({posts[j].subreddit for j in win}) >= BURST_MIN_SUBS):
                sets.append(set(win))
        merged: List[Set[int]] = []
        for s in sets:
            s = set(s)
            overlapping = [m for m in merged if m & s]
            for m in overlapping:
                s |= m
                merged.remove(m)
            merged.append(s)
        for m in merged:
            out.append(Burst(vendor, m, min(posts[j].time for j in m)))
    return out


def build_groups(posts: Sequence[Post], copies: Sequence[Tuple[int, int, float]],
                 burst_list: Sequence[Burst]) -> List[Group]:
    edges: Dict[int, Set[int]] = defaultdict(set)
    for i, j, _ in copies:
        edges[i].add(j)
        edges[j].add(i)
    for b in burst_list:
        for i, j in itertools.combinations(b.members, 2):
            edges[i].add(j)
            edges[j].add(i)
    seeds = set(edges)
    # Seed posts by one author are linked: one account's two posts each copied
    # by a different account is one group of three, not two pairs (3.1).
    by_author: Dict[str, List[int]] = defaultdict(list)
    for i in seeds:
        by_author[posts[i].author].append(i)
    for ids in by_author.values():
        for i, j in itertools.combinations(ids, 2):
            edges[i].add(j)
            edges[j].add(i)

    groups: List[Group] = []
    seen: Set[int] = set()
    for start in sorted(seeds):
        if start in seen:
            continue
        comp: Set[int] = set()
        stack = [start]
        while stack:
            x = stack.pop()
            if x in comp:
                continue
            comp.add(x)
            stack.extend(edges[x] - comp)
        seen |= comp
        authors = {posts[i].author for i in comp}
        if len(authors) < GROUP_MIN_AUTHORS:
            continue
        context = {i for i, p in enumerate(posts)
                   if p.author in authors and i not in comp}
        groups.append(Group(
            seeds=comp, context=context, authors=authors,
            copies=[c for c in copies if c[0] in comp],
            bursts=[b for b in burst_list if b.members & comp]))
    return groups


# ---------------------------------------------------------------------------
# Phrases (for P4)
# ---------------------------------------------------------------------------

_WORD = re.compile(r"[a-z][a-z0-9'\-]{3,}")


def _tokens(text: str, vw: Set[str]) -> List[str]:
    t = re.sub(r"https?://\S+", " ", (text or "").lower())
    return [w for w in _WORD.findall(t) if w not in _CLUSTER_STOP and w not in vw]


def phrases(text: str, vw: Set[str]) -> Set[Tuple[str, ...]]:
    """Every run of PHRASE_MIN_WORDS to four consecutive content words."""
    toks = _tokens(text, vw)
    out: Set[Tuple[str, ...]] = set()
    for n in range(PHRASE_MIN_WORDS, 5):
        for k in range(len(toks) - n + 1):
            out.add(tuple(toks[k:k + n]))
    return out


def phrase_counts(posts: Sequence[Post], vw: Set[str]) -> Counter:
    """How many of the topic's posts contain each phrase."""
    c: Counter = Counter()
    for p in posts:
        c.update(phrases(p.text, vw))
    return c


# ---------------------------------------------------------------------------
# Post signals (6.5)
# ---------------------------------------------------------------------------

def vendor_swaps(posts: Sequence[Post], copies: Sequence[Tuple[int, int, float]]
                 ) -> List[Dict[str, Any]]:
    """In a copy pair, the vendor the later post dropped and the one it added
    ("Torq -> Mate"). Evidence only: it shows which vendor a copy was edited
    towards."""
    out = []
    for i, j, s in copies:
        a, b = posts[i], posts[j]
        if a.time and b.time and b.time < a.time:
            a, b = b, a
        dropped = sorted(a.vendors - b.vendors)
        added = sorted(b.vendors - a.vendors)
        if dropped and added:
            out.append({"earlier": a.uri, "later": b.uri, "later_author": b.author,
                        "dropped": dropped, "added": added, "score": s})
    return out


def subreddit_medians(posts: Sequence[Post]) -> Dict[str, float]:
    by_sub: Dict[str, List[int]] = defaultdict(list)
    for p in posts:
        if p.likes is not None:
            by_sub[p.subreddit].append(p.likes)
    return {s: statistics.median(v) for s, v in by_sub.items() if v}


def post_signals(group: Group, posts: Sequence[Post], *,
                 topic_phrases: Optional[Counter] = None,
                 vendor_content: Optional[Dict[str, Set[Tuple[str, ...]]]] = None,
                 vw: Optional[Set[str]] = None,
                 medians: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    seeds = sorted(group.seeds)
    in_burst: Set[int] = set()
    for b in group.bursts:
        in_burst |= b.members

    p1 = bool(group.bursts)
    copy_authors = {posts[i].author for c in group.copies for i in c[:2]}
    p2 = bool(group.copies)
    p2plus = len(group.copies) >= 2 and len(copy_authors) >= 3

    # P3: an anchor vendor, named in most vendor-naming seed posts and also
    # outside the burst. Without the second condition P3 restates P1.
    naming = [i for i in seeds if posts[i].vendors]
    counts = Counter(v for i in naming for v in posts[i].vendors)
    anchors = sorted(v for v, c in counts.items()
                     if c >= ANCHOR_MIN_POSTS and c >= ANCHOR_SHARE * len(naming))
    anchors_outside = [v for v in anchors
                       if any(v in posts[i].vendors and i not in in_burst for i in seeds)]
    p3 = bool(anchors_outside)

    # P4: a seed post shares a rare phrase with an anchor vendor's own content.
    p4: Any = False
    p4_evidence: List[Dict[str, Any]] = []
    if p3:
        own = {v: (vendor_content or {}).get(v) for v in anchors_outside}
        if not any(own.values()):
            p4 = "not measurable"
        else:
            n = sum(1 for _ in posts) or 1
            limit = max(2.0, PHRASE_RARE * n)
            for i in seeds:
                ph = phrases(posts[i].text, vw or set())
                for v, vp in own.items():
                    if not vp:
                        continue
                    shared = [x for x in ph & vp
                              if (topic_phrases or Counter()).get(x, 1) < limit]
                    if len(shared) >= PHRASE_MIN_SHARED:
                        p4 = True
                        p4_evidence.append({"uri": posts[i].uri, "vendor": v,
                                            "phrases": [" ".join(x) for x in sorted(shared)[:5]]})

    # P5: low engagement, evidence only.
    likes = [posts[i].likes for i in seeds if posts[i].likes is not None]
    p5: Any
    if len(likes) * 2 < len(seeds) or not medians:
        p5 = "not measurable"
    else:
        subs = {posts[i].subreddit for i in seeds}
        topic = [medians[s] for s in subs if s in medians]
        p5 = bool(topic) and statistics.median(likes) < statistics.median(topic)

    return {
        "P1": p1,
        "P2": p2 and not p2plus,
        "P2+": p2plus,
        "P3": p3,
        "P4": p4 is True,
        "P4_status": p4,
        "P5": p5,
        "anchors": anchors,
        "anchors_outside_burst": anchors_outside,
        "vendor_counts": dict(counts.most_common()),
        "vendor_swaps": vendor_swaps(posts, group.copies),
        "copies": [{"a": posts[i].uri, "b": posts[j].uri, "score": s,
                    "authors": [posts[i].author, posts[j].author]}
                   for i, j, s in group.copies],
        "bursts": [{"vendor": b.vendor, "start": b.start.isoformat(),
                    "posts": sorted(posts[i].uri for i in b.members),
                    "authors": sorted({posts[i].author for i in b.members}),
                    "subreddits": sorted({posts[i].subreddit for i in b.members})}
                   for b in group.bursts],
        "P4_evidence": p4_evidence,
    }


def post_points(ps: Dict[str, Any]) -> int:
    return (int(bool(ps.get("P1"))) + (2 if ps.get("P2+") else int(bool(ps.get("P2"))))
            + int(bool(ps.get("P3"))) + int(ps.get("P4") is True))


# ---------------------------------------------------------------------------
# Account signals (6.6)
# ---------------------------------------------------------------------------

_DEFAULT_HANDLE = re.compile(r"^[A-Z][a-z]+[_-]?[A-Z][a-z]+[_-]?\d{1,4}$")
_NO_VOWEL_RUN = re.compile(r"[b-df-hj-np-tv-z]{5,}", re.I)


def _parse_date(value: Any) -> Optional[datetime]:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        d = value
    else:
        s = str(value).strip().replace("Z", "+00:00")
        try:
            d = datetime.fromisoformat(s if "T" in s or " " in s else s[:10])
        except ValueError:
            return None
    if d.tzinfo is not None:
        d = d.replace(tzinfo=None) - (d.utcoffset() or timedelta(0))
    return d


def creation_wave(dates: Sequence[datetime]) -> Tuple[bool, Any, List[datetime]]:
    """(A1, status, dates in the widest wave). A1 needs at least WAVE_MIN
    accounts, and at least WAVE_SHARE of the dated ones, created within one
    WAVE_DAYS span. Fewer than WAVE_MIN dated authors: not measurable."""
    if len(dates) < WAVE_MIN:
        return False, "not measurable", []
    ds = sorted(dates)
    best: List[datetime] = []
    for k, d in enumerate(ds):
        win = [x for x in ds[k:] if x - d <= timedelta(days=WAVE_DAYS)]
        if len(win) > len(best):
            best = win
    ok = len(best) >= WAVE_MIN and len(best) >= WAVE_SHARE * len(ds)
    return ok, ok, best


def account_signals(group: Group, posts: Sequence[Post],
                    accounts: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """``accounts`` maps a canonical handle to ``{created_at, not_found,
    looked_up}``. Authors missing from it are "not looked up"."""
    dated: Dict[str, datetime] = {}
    missing, not_looked_up = [], []
    for a in sorted(group.authors):
        info = accounts.get(a) or {}
        d = _parse_date(info.get("created_at"))
        if d is not None:
            dated[a] = d
        elif info.get("not_found"):
            missing.append(a)
        elif not info:
            not_looked_up.append(a)
    a1, a1_status, wave = creation_wave(list(dated.values()))

    first_seed: Dict[str, datetime] = {}
    for i in group.seeds:
        p = posts[i]
        if p.time is not None:
            t = p.time.replace(tzinfo=None) - (p.time.utcoffset() or timedelta(0))
            if p.author not in first_seed or t < first_seed[p.author]:
                first_seed[p.author] = t
    young = [a for a, d in dated.items()
             if a in first_seed and (first_seed[a] - d).days < YOUNG_DAYS]
    a2 = bool(dated) and len(young) * 2 >= len(dated)

    displays = {posts[i].author: (posts[i].author_display or posts[i].author)
                for i in group.seeds | group.context}
    odd = [a for a in sorted(group.authors)
           if _DEFAULT_HANDLE.match(displays.get(a, a))
           or _NO_VOWEL_RUN.search(displays.get(a, a))]

    return {
        "A1": a1,
        "A1_status": a1_status,
        "A2": a2,
        "A3": bool(missing),
        "A4": bool(odd),
        "created": {a: d.date().isoformat() for a, d in sorted(dated.items())},
        "wave": [d.date().isoformat() for d in wave],
        "dated": len(dated),
        "young": sorted(young),
        "missing_accounts": missing,
        "default_or_garbled": odd,
        "not_looked_up": not_looked_up,
    }


# ---------------------------------------------------------------------------
# Grading (6.7)
# ---------------------------------------------------------------------------

def grade(ps: Dict[str, Any], acc: Dict[str, Any]) -> Optional[str]:
    """Probable needs A1 and two post points. Possible is A1 and one point, or
    two points without A1. P2+ counts as two."""
    points = post_points(ps)
    a1 = bool(acc.get("A1"))
    if a1 and points >= 2:
        return GRADE_PROBABLE
    if (a1 and points >= 1) or points >= 2:
        return GRADE_POSSIBLE
    return None


# ---------------------------------------------------------------------------
# One pass, start to finish
# ---------------------------------------------------------------------------

@dataclass
class Detection:
    posts: List[Post]
    groups: List[Group]
    copies_skipped: bool
    dropped_short_names: List[Tuple[str, str, float]]
    vw: Set[str]


def find_groups(posts: List[Post], matchers: List[VendorMatcher], *,
                vendor_content_text: Any = None,
                overridden: Iterable[str] = ()) -> Detection:
    """Groups with their post signals. Account signals and grades come after
    the caller has looked up missing creation dates (:func:`finish`)."""
    dropped = drop_common_short_names(matchers, [p.text for p in posts], overridden)
    prepare(posts, matchers)
    vw = vendor_words(matchers)
    skipped = len(posts) > MAX_POSTS_FOR_COPIES
    copies = [] if skipped else copy_edges(posts)
    groups = build_groups(posts, copies, bursts(posts))
    topic_phrases = phrase_counts(posts, vw) if groups else Counter()
    medians = subreddit_medians(posts)
    for g in groups:
        g.post_signals = post_signals(g, posts, topic_phrases=topic_phrases,
                                      vw=vw, medians=medians)
    # P4 needs the anchor vendors' own content. Load it only for those, and
    # only when a group has one: a callable is asked with the vendor names.
    wanted = sorted({v for g in groups for v in g.post_signals["anchors_outside_burst"]})
    source = vendor_content_text
    if wanted and source is not None:
        texts_by_vendor = source(wanted) if callable(source) else source
        vendor_content: Dict[str, Set[Tuple[str, ...]]] = {}
        for v in wanted:
            ph: Set[Tuple[str, ...]] = set()
            for t in (texts_by_vendor or {}).get(v) or []:
                ph |= phrases(t, vw)
            vendor_content[v] = ph
        for g in groups:
            if g.post_signals["anchors_outside_burst"]:
                g.post_signals = post_signals(g, posts, topic_phrases=topic_phrases,
                                              vendor_content=vendor_content, vw=vw,
                                              medians=medians)
    groups.sort(key=lambda g: -g.post_points())
    return Detection(posts, groups, skipped, dropped, vw)


def finish(det: Detection, accounts: Dict[str, Dict[str, Any]]) -> None:
    for g in det.groups:
        g.account_signals = account_signals(g, det.posts, accounts)
        g.grade = grade(g.post_signals, g.account_signals)


def group_summary(g: Group, posts: Sequence[Post]) -> Dict[str, Any]:
    """A group as stored in ``market_seeding_runs.groups`` (6.9)."""
    times = [posts[i].time for i in g.seeds if posts[i].time]
    return {
        "group_key": g.key(posts),
        "grade": g.grade,
        "post_points": g.post_points(),
        "first_post": min(times).isoformat() if times else None,
        "last_post": max(times).isoformat() if times else None,
        "authors": sorted(g.authors),
        "subreddits": sorted({posts[i].subreddit for i in g.seeds}),
        "seed_posts": [_post_brief(posts[i]) for i in sorted(g.seeds, key=lambda i: posts[i].uri)],
        "context_posts": [_post_brief(posts[i]) for i in sorted(g.context, key=lambda i: posts[i].uri)],
        "post_signals": g.post_signals,
        "account_signals": g.account_signals,
    }


def _post_brief(p: Post) -> Dict[str, Any]:
    return {"uri": p.uri, "author": p.author, "subreddit": p.subreddit,
            "time": p.time.isoformat() if p.time else None,
            "title": (p.title or "")[:200], "vendors": sorted(p.vendors),
            "likes": p.likes, "has_market_row": p.has_market_row, "hidden": p.hidden}


# ---------------------------------------------------------------------------
# Themes (6.13)
# ---------------------------------------------------------------------------

AI_SUBREDDITS = {"ai_agents", "mcp", "localllama"}
SECURITY_WORDS = ("security", "attack", "vulnerability", "exploit", "injection",
                  "breach", "malicious")
_SECURITY_RE = re.compile(r"(?<![\w-])(" + "|".join(SECURITY_WORDS) + r")(?![\w-])", re.I)


def theme_filter(post: Post, subreddits: Iterable[str], phrases_: Iterable[str],
                 matchers: Sequence[VendorMatcher]) -> bool:
    """Whether a post belongs to a theme: in one of its subreddits, and naming
    one of its phrases or a vendor of the mapped market. In the AI subreddits a
    post also needs a security word, because nearly every post there is about
    AI agents."""
    subs = {s.lower().removeprefix("r/") for s in subreddits}
    sub = (post.subreddit or "").lower()
    if sub not in subs:
        return False
    text = post.text
    hit = (any(_phrase_re(ph, re.I).search(text) for ph in phrases_ if ph.strip())
           or bool(vendors_named(text, matchers)))
    if not hit:
        return False
    if sub in AI_SUBREDDITS and not _SECURITY_RE.search(text):
        return False
    return True
