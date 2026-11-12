"""From a fetched page to the text a passage may be found in.

Two extractions per HTML page: trafilatura with ``favor_precision`` gives
the **body**, the only text a quote or figure may ground in; with
``favor_recall`` it gives the **full** text, used to explain a miss ("on
the page, but outside the article"). For markdown (Bright Data's route) the
body is the full text with the marked regions removed.

Regions marked in every capture: the title line, link-only lines (related
stories, image lists), and consent / subscribe / advert blocks by one
merged marker list. :func:`classify` then says what kind of text we hold,
with the classes from ``wiley_source_capture`` plus the page-level junk
reasons from saas ``body_quality`` (consent page, navigation page,
placeholder).

If trafilatura is not importable the extractor says so in the capture
(``error = "trafilatura not installed"``) and the quality is ``unchecked``.
The import error is never swallowed: that is how every monolith tenant
lost its direct-fetch captures (spec, section 2).
"""
from __future__ import annotations

import html as _html
import re
from typing import Any, Dict, List, Optional, Tuple

from app.sourcecheck.textmatch import fold, is_link_only_line, norm_line

EXTRACTOR_VERSION = "1"
MIN_CHARS = 1500
MIN_SHORT_USABLE_CHARS = 500
TRUNCATION_CHARS = 64_500

QUALITIES = ("usable", "short_usable", "possibly_truncated", "short", "title_mismatch", "scrape_error",
             "consent_page", "navigation_page", "placeholder", "missing", "unchecked")
USABLE = frozenset({"usable", "short_usable", "possibly_truncated"})

_SCRAPE_ERROR = re.compile(
    r"^\s*(?:failed to (?:fetch|scrape|retrieve)|error (?:fetching|scraping)|could not (?:fetch|retrieve)|"
    r"firecrawl (?:error|failed)|http error \d{3}|request failed|timed? ?out|access denied|403 forbidden|"
    r"404 not found|page not found|an error occurred)", re.I)

# One merged list: reference_check paywall and bot markers, fulltext consent
# markers, summary_normalize placeholders, page_compare block markers.
CONSENT_MARKERS = (
    "before you continue to youtube", "before you continue to google", "we use cookies and data",
    "reject all", "accept all", "accept all cookies", "we use cookies", "uses cookies to",
    "cookies to improve your experience", "consent to the use of cookies", "bevor sie zu youtube weitergehen",
    "bevor sie zu google weitergehen", "wir verwenden cookies und daten", "alle ablehnen", "alle akzeptieren",
    "manage your cookie", "cookie settings", "privacy preference center",
)
PLACEHOLDER_MARKERS = (
    "enable javascript", "javascript is disabled", "javascript and cookies", "subscribe to continue reading",
    "sign in to continue", "log in to continue", "create a free account to", "please enable js",
    "your browser is not supported",
)
PAYWALL_RES = [
    re.compile(r'"isAccessibleForFree"\s*:\s*(?:"?false"?)', re.I),
    re.compile(r"\b(?:subscribe|sign in|log in|register)\s+to\s+(?:read|continue|keep reading|view)\b", re.I),
    re.compile(r"\bthis (?:article|content|story) is (?:for|available to|reserved for) (?:our )?(?:subscribers|members)\b", re.I),
    re.compile(r"\balready a subscriber\b", re.I),
    re.compile(r"\bunlock (?:this|full) (?:article|story|access)\b", re.I),
    re.compile(r"\bcontinue reading (?:with|by)\b.{0,40}\bsubscri", re.I | re.S),
]
BOT_WALL_RES = [
    re.compile(r"\bjust a moment\b", re.I),
    re.compile(r"\bchecking your browser\b", re.I),
    re.compile(r"\bverify(?:ing)? (?:that )?you are (?:a )?human\b", re.I),
    re.compile(r"\benable javascript and cookies to continue\b", re.I),
    re.compile(r"\baccess denied\b.{0,200}\bpermission\b", re.I | re.S),
    re.compile(r"px-captcha|_Incapsula_|distil_r_captcha|datadome|cf-chl|challenge-platform", re.I),
    re.compile(r"\bare you a robot\b", re.I),
]
NOT_FOUND_RES = [
    re.compile(r"\bpage (?:not found|doesn.t exist|does not exist|could not be found|cannot be found)\b", re.I),
    re.compile(r"\b404\b.{0,40}\b(?:not found|error)\b", re.I | re.S),
    re.compile(r"\bthe page you(?:'re| are) looking for\b", re.I),
    re.compile(r"\bthis (?:article|story|content) (?:is no longer available|has been removed|has expired)\b", re.I),
    re.compile(r"\bsorry, we can.t find that page\b", re.I),
]
PAYWALL_DOMAINS = frozenset({
    "wsj.com", "ft.com", "bloomberg.com", "economist.com", "theinformation.com", "sciencedirect.com",
    "nature.com", "link.springer.com", "onlinelibrary.wiley.com", "tandfonline.com", "ieee.org", "dl.acm.org",
})
_FURNITURE_LINE_RES = [
    re.compile(r"^\s*(?:advertisement|advertisements|sponsored(?: content)?|promoted|related(?: (?:articles|stories|news|posts|content))?|"
               r"read more|more from [\w ]+|you may also like|recommended(?: for you)?|most (?:read|popular)|trending(?: now)?|"
               r"share this(?: article)?|follow us|sign up(?: for our newsletter)?|subscribe(?: now| to our newsletter)?|"
               r"newsletter|comments?|tags?:?|topics?:?|copyright.*|all rights reserved.*)\s*[:.!]?\s*$", re.I),
    re.compile(r"^\s*(?:sponsored|advertisement|advertorial|promoted|paid (?:content|post|partnership)|partner content|"
               r"in partnership with|brought to you by)\b.*$", re.I),
    # Login and consent walls that Bright Data's markdown keeps around a social post.
    re.compile(r"^\s*(?:agree & join|join (?:linkedin|now)|sign in to (?:view|see|continue)|by clicking continue|"
               r"new to linkedin\?|already on linkedin\?|skip to main content|to view or add a comment|"
               r"explore topics|see who you know|log in to see|create your free account|welcome back)\b.*$", re.I),
    # Membership and newsletter walls publishers print above the article (The Independent, 25 Oct 2026).
    re.compile(r"^\s*(?:become an? [\w ]{2,30} member|want to bookmark|start your [\w ]{2,30} membership|join today|"
               r"already a member\??|already a subscriber\??|already have an account\??|log in\s*$|sign in\s*$|"
               r"subscribe (?:now|today)|get the [\w ]{2,30} newsletter|sign up (?:to|for) [\w ]{2,40} newsletter|"
               r"read more:|more about:|most popular|most read|recommended|watch more|listen to this article)\b.*$", re.I),
    # Teasers for other stories set between an article's paragraphs ("MUST READ: ...", Business Today,
    # 12 Nov 2026). The colon is part of the pattern here: "read more:" in the line above ends in \b,
    # which a colon followed by a space never satisfies.
    re.compile(r"^\s*(?:must read|also read|also see|see also|read also|read more|more about)\s*[:|–—-]\s.*$", re.I),
]

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def visible(text: Optional[str]) -> str:
    if not text:
        return ""
    return _WS_RE.sub(" ", _html.unescape(_TAG_RE.sub(" ", text))).strip()


def _trafilatura():
    try:
        import trafilatura  # type: ignore
    except ImportError as e:  # the import error is an outcome, never swallowed
        raise RuntimeError("trafilatura not installed") from e
    return trafilatura


def extract_html(html: str) -> Dict[str, Any]:
    """{title, body, full, extractor} from an HTML page, or {error}. Runs
    synchronously; callers wrap it in a thread."""
    try:
        tf = _trafilatura()
    except RuntimeError as e:
        return {"error": str(e)}
    out: Dict[str, Any] = {"extractor": "trafilatura", "extractor_version": _tf_version(tf)}
    try:
        body = tf.extract(html, include_comments=False, include_tables=True, favor_precision=True,
                          include_links=False, include_images=False)
    except Exception as e:  # noqa: BLE001
        body = None
        out["body_error"] = f"{type(e).__name__}: {e}"[:200]
    try:
        full = tf.extract(html, include_comments=False, include_tables=True, favor_recall=True,
                          include_links=False, include_images=False)
    except Exception:  # noqa: BLE001
        full = None
    title = None
    try:
        meta = tf.extract_metadata(html)
        title = getattr(meta, "title", None) if meta is not None else None
    except Exception:  # noqa: BLE001
        pass
    if not title:
        m = re.search(r"<title[^>]*>(.*?)</title>", html or "", re.I | re.S)
        title = visible(m.group(1)) if m else None
    out.update({"title": (title or "").strip() or None,
                "body": (body or "").replace("\x00", "").strip() or None,
                "full": (full or body or "").replace("\x00", "").strip() or None})
    return out


def _tf_version(tf) -> str:
    return str(getattr(tf, "__version__", "?"))


def mark_regions(text: Optional[str], title: Optional[str] = None) -> Dict[str, List[Tuple[int, int]]]:
    """Offsets of the title line, link-only lines and furniture lines of a text."""
    text = text or ""
    regions: Dict[str, List[Tuple[int, int]]] = {"title": [], "links": [], "furniture": []}
    nt = norm_line(title)
    pos = 0
    for line in text.split("\n"):
        s, e = pos, pos + len(line)
        stripped = line.strip()
        if stripped:
            if nt and norm_line(line) == nt:
                regions["title"].append((s, e))
            elif "](" in line and is_link_only_line(line):
                regions["links"].append((s, e))
            elif ((len(stripped) <= 80 and _FURNITURE_LINE_RES[0].match(stripped))
                  or any(r.match(stripped) for r in _FURNITURE_LINE_RES[1:])):
                regions["furniture"].append((s, e))
        pos = e + 1
    return regions


def body_from_markdown(text: Optional[str], title: Optional[str] = None) -> Tuple[str, Dict[str, List[Tuple[int, int]]]]:
    """For a markdown capture: the text with marked regions blanked (offsets
    preserved, so passage spans still index the stored full text)."""
    text = text or ""
    regions = mark_regions(text, title)
    chars = list(text)
    for kind in ("title", "links", "furniture"):
        for s, e in regions[kind]:
            for i in range(s, min(e, len(chars))):
                if not chars[i].isspace():
                    chars[i] = " "
    return "".join(chars), regions


def consent_or_placeholder(text: str) -> Optional[str]:
    t = visible(text)
    if len(t) < 40:
        return "missing"
    low = t.lower()
    lead = low if len(t) <= 600 else low[:300]
    if any(m in lead for m in CONSENT_MARKERS) and len(t) <= 4000:
        return "consent_page"
    if any(m in lead for m in PLACEHOLDER_MARKERS):
        return "placeholder"
    return None


_STOP_RE = re.compile(r"[.!?。！？।](?:\s|$)")


def is_headline_list(text: str) -> bool:
    """Almost no sentence ends: navigation pages run ~200 words per full
    stop, articles ~25 (saas measurement, 19 Oct 2026)."""
    t = visible(text)
    if len(t) < 400:
        return False
    words = len(t.split())
    stops = len(_STOP_RE.findall(t))
    return words / max(1, stops) >= 150


def title_words_matched(title: Optional[str], text: Optional[str]) -> Tuple[int, int]:
    stop = {"the", "and", "for", "with", "that", "this", "from", "into", "over", "after", "about", "says", "said"}
    words = [w for w in fold(title).split() if len(w) > 2 and w not in stop]
    if not words:
        return 0, 0
    ft = f" {fold(text)} "
    return sum(1 for w in set(words) if f" {w} " in ft), len(set(words))


def classify(text: Optional[str], *, title: Optional[str] = None, summary: Optional[str] = None,
             cap: Optional[int] = None) -> str:
    """One of QUALITIES for a stored or fetched text."""
    t = (text or "").strip()
    if not t:
        return "missing"
    if _SCRAPE_ERROR.match(t[:200]):
        return "scrape_error"
    if summary and " ".join(t.split()) == " ".join((summary or "").split()):
        return "missing"
    junk = consent_or_placeholder(t)
    if junk:
        return junk
    if is_headline_list(t):
        return "navigation_page"
    n = len(t)
    if n < MIN_SHORT_USABLE_CHARS:
        return "short"
    matched, total = title_words_matched(title, t)
    if title and total >= 2 and matched < min(3, total):
        return "title_mismatch"
    if n < MIN_CHARS:
        return "short_usable"
    if n >= TRUNCATION_CHARS or (cap and n >= cap):
        return "possibly_truncated"
    return "usable"


def body_markers(text: str) -> Dict[str, Optional[str]]:
    """Which wall a page text shows, if any: paywall, bot_wall, not_found."""
    t = text or ""
    out: Dict[str, Optional[str]] = {"paywall": None, "bot_wall": None, "not_found": None}
    for rx in BOT_WALL_RES:
        m = rx.search(t)
        if m:
            out["bot_wall"] = m.group(0)[:60]
            break
    for rx in PAYWALL_RES:
        m = rx.search(t)
        if m:
            out["paywall"] = m.group(0)[:60]
            break
    head = t[:3000]
    for rx in NOT_FOUND_RES:
        m = rx.search(head)
        if m:
            out["not_found"] = m.group(0)[:60]
            break
    return out


# Tell types that describe markup or ordinary published-article typography, not
# the prose: a stored page is markdown with bold cells, link lists, typographic
# quotes and non-Latin names, and the house detector was built for plain drafts
# the assistant wrote. The AI-tells scan of a page skips them.
MARKUP_TELLS = frozenset({"markdown_formatting", "excessive_bold", "title_case_heading", "staccato_list",
                          "curly_quotes", "foreign_script_artefact"})

# Tell types that are ordinary in edited journalism: the em dash is house typography at
# Reuters and Fortune, a list of three is how a reporter names three things, and a sentence
# opening with "But" is normal news prose. Counting them marked 25 of 40 cited pages as
# AI-written, Reuters among them (source check run 36, 12 Nov 2026). The scan of a page skips them.
PAGE_STYLE_TELLS = frozenset({"em_dash_overuse", "rule_of_three", "initial_conjunction"})
#: below this many words a page is too short to say anything about
ORIGIN_MIN_WORDS = 200
#: "rewrite" needs this many tells of at least this many kinds, as well as the density
ORIGIN_MIN_TELLS = 4
ORIGIN_MIN_KINDS = 2


def effective_body(body: Optional[str], full: Optional[str], title: Optional[str] = None,
                   extractor: Optional[str] = None) -> Tuple[str, str]:
    """(text, basis): the text a figure or quote may ground in. Normally the precise
    extraction. When that pass kept under MIN_CHARS characters, or under half of what the
    wider pass kept, it has dropped article paragraphs (Business Today: 610 of 3,478
    characters, 12 Nov 2026), so the wider text counts too, with its title, link-only and
    furniture lines blanked. ``basis`` is "body" or "body+full_text"."""
    body, full = body or "", full or ""
    if extractor != "trafilatura" or not full or full == body:
        return body or full, "body"
    if len(body) >= MIN_CHARS and len(body) * 2 >= len(full):
        return body, "body"
    wider, _ = body_from_markdown(full, title)
    return (body + "\n\n" + wider) if body else wider, "body+full_text"


_MD_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_MD_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_MD_MARK = re.compile(r"(\*\*|__|\*|_|`+|^#{1,6}\s*|^>\s?)", re.M)
_MD_TABLE_LINE = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$", re.M)
_MD_PIPE = re.compile(r"\s*\|\s*")
_MD_BULLET = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+", re.M)
_BARE_URL = re.compile(r"https?://\S+")


def prose_for_tells(text: Optional[str]) -> str:
    """The page text as plain prose for the AI-tells scan: links keep their label,
    images, table rules, pipes, bullets, emphasis markers, headings and bare URLs go."""
    t = text or ""
    t = _MD_IMAGE.sub("", t)
    t = _MD_LINK.sub(r"\1", t)
    t = _MD_TABLE_LINE.sub("", t)
    t = _MD_PIPE.sub(" ", t)
    t = _MD_BULLET.sub("", t)
    t = _MD_MARK.sub("", t)
    t = _BARE_URL.sub("", t)
    return re.sub(r"[ \t]+", " ", t).strip()
