"""Finding vendors the registry does not have yet.

A market registry goes stale the moment it is imported. The way new entrants
announce themselves in this category is by raising money, so funding coverage is
the discovery channel: read what the market's own collection already gathered,
pull the company being funded out of it, and check whether we know them.

Deliberately deterministic. Funding sentences are formulaic — "X raises $Y in a
Series A led by Z" — and a regex plus Opoint's resolved organizations gets the
company name without an LLM call per article. What comes out is a *candidate*,
filed as a review task with the article behind it, never a vendor added on its
own say-so.

Two things have to be filtered hard or the queue fills with noise:

- **Investors are not vendors.** Every funding story names a lead investor, and
  those names look exactly like company names.
- **Publications are not vendors.** The outlet reporting the round is an
  organization in the entity list too.
"""

import json
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import text

logger = logging.getLogger(__name__)

# An article is worth reading for a candidate only if it talks about money
# changing hands. Cheap gate before any extraction runs.
FUNDING_TRIGGER = re.compile(
    r"\b(raise[sd]?|raising|secure[sd]|land[sed]*|closes?|closed|nets?|"
    r"series\s+[a-f]\b|seed\s+(?:round|funding)|pre-seed|funding\s+round|"
    r"venture\s+round|led\s+by|oversubscribed|valuation)\b",
    re.I,
)

# "Acme raises $12M", "Acme Security secures $4.5 million".
#
# The company name keeps real capitalisation: no whole-pattern re.I, which
# would let any lowercase clause qualify as a subject. Only the verb and unit
# are case-insensitive.
#
# A name word may hold inner dots (Otter.ai, M.M.LaFleur) but never end on
# one, so a name cannot run across a full stop ("...of the Future. Optivolt
# Raises" was read as "Future. Optivolt"). A legal suffix (Ltd., Inc.) may
# follow the name and is left out of it.
#
# The amount must carry a currency sign. Without one, "Amgen raises 2026
# revenue outlook" and "Electra secures 100% of feedstock" read as rounds.
_WORD = r"[A-Z][\w&'\-]*(?:\.[\w&\-]+)*"
_LEGAL_SUFFIX = r"(?:,?\s+(?:Inc|Ltd|LLC|Corp|Co|GmbH|AG|SA|S\.A|plc|Pte|Limited)\.?)?"
_RAISE_RE = re.compile(
    rf"(?<![\w.])({_WORD}(?:\s+{_WORD}){{0,3}}){_LEGAL_SUFFIX}\s+"
    r"(?i:(?:has\s+|have\s+)?(?:just\s+)?"
    r"(?:raise[sd]?|secure[sd]?|land[sed]*|close[sd]?|net[sd]?|nabs?|bag[sg]?e?d?|announces?))\s+"
    r"(?i:(?:an?|over|more\s+than|nearly|approximately|about|additional|another|up\s+to)\s+)*"
    r"(?:US\$|\$|€|£)\s?([\d.,]+)\s*(?i:(mn|m|million|bln|bn|billion|k)?)\b"
    r"([^.]{0,60})",
)
_ROUND_RE = re.compile(
    r"\b(pre-seed|seed|series\s+[a-f]|growth|bridge|strategic)\b", re.I)

# What follows the amount when it is not a funding round: a sale, a loan, a
# court award, a charity drive. "Telos secures $13.5 million contract".
_NOT_EQUITY = re.compile(
    r"\b(?:contracts?|deals?|orders?|loans?|debt|credit|judge?ments?|settlements?|"
    r"agreements?|pledges?|facility|awards?|bonus|guidance|outlook|revenue|sales|"
    r"donations?|charity|foundation|memorial|prize|benefit|relief|campaign|"
    r"fundraiser|gala|fund\s+[IVX\d]+|offering|bookbuild|convertible|bonds?)\b",
    re.I,
)

# A subject that follows "," or "and" is the end of a list: "Startups across
# Africa, the Middle East and Israel raised $59.7 million".
_LIST_TAIL = re.compile(r"(?:,|\band|&)\s*$", re.I)

# Social posts arrive as "@handle: headline", often with the link pasted on.
_HANDLE_PREFIX = re.compile(r"^\s*@[\w.\-]+:\s*")
_URL = re.compile(r"(?:https?://|www\.)\S+|\b[\w-]+\.(?:co|ly|gl)/\S+")

# Investors and their kind. A funding story names one in almost every sentence,
# and the name is shaped exactly like a vendor's.
_INVESTOR_MARKERS = (
    "capital", "ventures", "venture", "partners", "equity", "fund", "funds",
    "holdings", "investment", "investments", "asset management", "advisors",
    "accelerator", "incubator", "y combinator", "andreessen", "sequoia",
    "greylock", "kleiner", "benchmark", "accel", "index", "lightspeed",
    "insight", "battery", "bessemer", "general catalyst", "khosla", "menlo",
    "redpoint", "crosslink", "team8", "cyberstarts", "glilot", "ten eleven",
    "evolution", "sorenson", "b capital", "gv", "m12", "in-q-tel",
)

# The outlet reporting the round.
_PUBLICATION_MARKERS = (
    "techcrunch", "reuters", "bloomberg", "forbes", "axios", "wired",
    "the register", "venturebeat", "sifted", "business insider", "cnbc",
    "wall street journal", "financial times", "silicon angle", "siliconangle",
    "dark reading", "the record", "cybersecurity dive", "scmagazine", "sc media",
    "help net security", "infosecurity", "the hacker news", "bleepingcomputer",
    "calcalist", "globes", "crunchbase", "pitchbook", "prnewswire",
    "businesswire", "globenewswire",
)

# Places that raise money in the news: states win grants, countries attract
# investment. None of them is a vendor.
_PLACES = {
    "africa", "asia", "europe", "america", "latin america", "middle east",
    "the middle east", "mena", "apac", "emea", "nordics", "gulf",
    "israel", "india", "china", "japan", "korea", "south korea", "singapore",
    "taiwan", "vietnam", "indonesia", "malaysia", "thailand", "philippines",
    "australia", "new zealand", "canada", "mexico", "brazil", "argentina",
    "chile", "colombia", "nigeria", "kenya", "egypt", "south africa", "uae",
    "saudi arabia", "qatar", "turkey", "uk", "britain", "england", "scotland",
    "wales", "ireland", "france", "germany", "spain", "italy", "portugal",
    "netherlands", "belgium", "switzerland", "austria", "sweden", "norway",
    "denmark", "finland", "poland", "ukraine", "estonia", "romania", "greece",
    "london", "paris", "berlin", "tel aviv", "new york", "san francisco",
    "boston", "texas", "california", "florida", "ohio", "iowa", "utah",
    "alabama", "alaska", "arizona", "arkansas", "colorado", "connecticut",
    "delaware", "georgia", "hawaii", "idaho", "illinois", "indiana", "kansas",
    "kentucky", "louisiana", "maine", "maryland", "massachusetts", "michigan",
    "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "north carolina",
    "north dakota", "oklahoma", "oregon", "pennsylvania", "rhode island",
    "south carolina", "south dakota", "tennessee", "vermont", "virginia",
    "washington", "west virginia", "wisconsin", "wyoming", "christchurch",
}

# Words that are never a company on their own.
_STOPWORDS = {
    "the", "a", "an", "this", "that", "it", "they", "we", "our", "its",
    "startup", "startups", "company", "companies", "firm", "vendor", "platform",
    "security", "cybersecurity", "ai", "soc", "series", "seed", "round",
    "funding", "investors", "investor", "today", "new", "israeli", "us",
    "exclusive", "report", "breaking", "network", "technologies", "banking",
    "labs", "systems", "group", "billion", "million", "just",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december",
}

# Title-case headlines capitalise the small words too: "Startup FYDY In Talks
# To Raise", "Greater Than Us' Campaign To Raise". The name is what follows
# the last of them; when nothing does, the subject is not a company.
_FUNCTION_WORDS = {"to", "in", "of", "for", "with", "as", "by", "on", "at",
                   "from", "after", "than", "talks", "and", "or"}

# A noun that says what kind of company follows: "drug research startup
# Plazza", "Sequoia spinout Empirik". The name is what comes after it; when
# nothing does ("Indian Semiconductor Startups raise..."), there is no name.
_ROLE_NOUNS = {
    "startup", "startups", "start-up", "start-ups", "company", "companies",
    "firm", "firms", "maker", "makers", "developer", "developers", "provider",
    "providers", "spinout", "spin-out", "unicorn", "scaleup", "scale-up",
    "outfit", "vendor", "vendors", "specialist", "exec", "executive", "ceo",
    "founder", "founders", "cofounder", "co-founder", "researchers",
    "engineers", "veterans", "alumni", "readers", "students",
}

# Words a headline puts in front of the company. "Israeli startup Radiant
# Security" is Radiant Security; carrying the descriptor into the registry
# would make the name unmatchable against every other source.
_LEADING_DESCRIPTORS = {
    "exclusive", "breaking", "report", "reports", "israeli", "american",
    "british", "french", "german", "indian", "european", "us", "uk",
    "startup", "startups", "cybersecurity", "security", "ai", "vendor",
    "company", "firm", "scaleup", "unicorn", "stealth", "former", "defense",
    "defence", "tech", "fintech", "healthtech", "insurtech", "legaltech",
    "medtech", "biotech", "cyber", "chinese", "ukrainian", "japanese",
    "korean", "canadian", "australian", "swiss", "swedish", "dutch",
    "spanish", "italian", "nordic", "singaporean", "emirati", "saudi",
}

_EVENT_WORDS = {"annual", "tournament", "festival", "gala", "drive", "marathon",
                "walk", "telethon", "auction", "concert"}

_LEGAL_TRAILERS = {"inc", "ltd", "llc", "corp", "co", "gmbh", "ag", "sa",
                   "s.a", "plc", "pte", "limited"}

MIN_NAME_LENGTH = 3


def _clean_name(name: str) -> str:
    """The company name alone, without the words a headline wraps it in."""
    words = [w.strip(" ,:;\"'()") for w in (name or "").split()]
    words = [w for w in words if w]
    # "Seattle-based Augmeta", "Sam Altman-backed Meanwhile": the name is after.
    for i in range(len(words) - 1, -1, -1):
        if re.search(r"-(?:based|backed|born|founded|headquartered)$", words[i], re.I):
            words = words[i + 1:]
            break
    # "AI Pharmacy Startup Plazza": the name is after the last role noun.
    for i in range(len(words) - 1, -1, -1):
        if words[i].lower() in _ROLE_NOUNS:
            words = words[i + 1:]
            break
    # "San Francisco's Voltus", "Dallas' Colossal": the owner is not the name.
    for i in range(len(words) - 1, -1, -1):
        if re.search(r"(?:['’]s|s['’])$", words[i], re.I):
            words = words[i + 1:]
            break
    for i in range(len(words) - 1, -1, -1):
        if words[i].lower() in _FUNCTION_WORDS:
            words = words[i + 1:]
            break
    # "CHINA'S DEEPSEEK" leaves a stray "S".
    while words and len(words[0]) == 1:
        words.pop(0)
    while len(words) > 1 and words[-1].lower() in ("just",):
        words.pop()
    while len(words) > 1 and words[0].lower().strip(".,") in _LEADING_DESCRIPTORS:
        words.pop(0)
    while len(words) > 1 and words[-1].lower().strip(".,") in _LEGAL_TRAILERS:
        words.pop()
    return " ".join(words)


def _looks_like_investor(name: str) -> bool:
    low = name.lower()
    return any(m in low for m in _INVESTOR_MARKERS)


def _looks_like_publication(name: str) -> bool:
    low = name.lower()
    return any(m in low for m in _PUBLICATION_MARKERS)


def _plausible_company(name: str) -> bool:
    n = (name or "").strip(" .,:;\"'")
    if len(n) < MIN_NAME_LENGTH:
        return False
    low = n.lower()
    if low in _STOPWORDS or low in _PLACES:
        return False
    words = [w for w in n.split() if w]
    if not words:
        return False
    # Every word a stopword means we caught a sentence fragment, not a name.
    if all(w.lower().strip(".,") in _STOPWORDS for w in words):
        return False
    if _looks_like_investor(n) or _looks_like_publication(n):
        return False
    # A charity drive or an event raising money: "Eighth Annual Golf Tournament".
    if any(w.lower() in _EVENT_WORDS for w in words):
        return False
    return True


def _normalize_amount(value: str, unit: Optional[str]) -> Optional[float]:
    """Return the amount in millions, or None when it cannot be read."""
    try:
        amount = float((value or "").replace(",", ""))
    except ValueError:
        return None
    u = (unit or "").lower()
    if u in ("bn", "bln", "billion"):
        return amount * 1000
    if u == "k":
        return amount / 1000
    if not u and amount >= 1000:
        return amount / 1_000_000  # "$750,000" written out in full
    return amount  # bare numbers in funding copy are millions


def _plain(text_value: str) -> str:
    """Text with the social handle and pasted links taken off."""
    return _URL.sub(" ", _HANDLE_PREFIX.sub("", text_value or "")).strip()


def extract_candidates(title: str, summary: str,
                       opoint_entities: Any = None) -> List[Dict[str, Any]]:
    """Companies a funding story appears to be about.

    Reads the headline first: funding headlines name the company being funded
    in subject position, which is exactly what the pattern above anchors on.
    Opoint's resolved organizations are added when present, but only as extra
    candidates: the entity list includes the investor and the outlet too.

    There is no "$12M for Acme" pattern. On real headlines it mostly caught
    the purpose clause after a raise ("raises $100M to Embed Security Tools")
    and lost to the raise pattern on the rest.
    """
    blob = f"{_plain(title)}. {_plain(summary)}"
    if not FUNDING_TRIGGER.search(blob):
        return []

    round_match = _ROUND_RE.search(blob)
    round_label = round_match.group(1).title() if round_match else None

    found: Dict[str, Dict[str, Any]] = {}

    def add(name: str, amount: Optional[float], source: str) -> None:
        clean = _clean_name(name)
        if not _plausible_company(clean):
            return
        key = clean.lower()
        if key in found:
            if amount is not None and found[key].get("amount_musd") is None:
                found[key]["amount_musd"] = amount
            return
        found[key] = {"name": clean, "amount_musd": amount,
                      "round": round_label, "matched_by": source}

    for m in _RAISE_RE.finditer(blob):
        if _LIST_TAIL.search(blob[max(0, m.start() - 6):m.start()]):
            continue
        if _NOT_EQUITY.search(m.group(4) or ""):
            continue
        add(m.group(1), _normalize_amount(m.group(2), m.group(3)), "raise-pattern")

    # Opoint organizations, when the collector supplied them.
    if opoint_entities:
        payload = opoint_entities
        if isinstance(payload, str):
            try:
                payload = json.loads(payload)
            except (ValueError, TypeError):
                payload = None
        try:
            orgs = (payload or {}).get("entities", {}).get("entities", {}).get(
                "organization", []) or []
        except AttributeError:
            orgs = []
        for org in orgs:
            if not isinstance(org, dict):
                continue
            if (org.get("relevance_score") or 0) < 0.3:
                continue
            add(org.get("entity") or "", None, "opoint")

    return list(found.values())


def _known_names(conn, market_id: int) -> Set[str]:
    """Everything the registry already answers to — names and aliases."""
    known: Set[str] = set()
    for (name,) in conn.execute(text("""
        SELECT b.display_name FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m
    """), {"m": market_id}).fetchall():
        n = (name or "").split("(")[0].strip().lower()
        if n:
            known.add(n)
    for (value,) in conn.execute(text("""
        SELECT i.normalized_value FROM bw_vendor_identifiers i
        JOIN bw_market_brands mb ON mb.brand_id = i.brand_id
                                 AND mb.market_id = :m
        WHERE i.kind IN ('alias', 'former_name') AND i.valid_to IS NULL
    """), {"m": market_id}).fetchall():
        if value:
            known.add(value.strip().lower())
    return known


# Articles below this are in the topic by keyword accident, not by subject. A
# fibre-optics raise that mentions data centres scored 0.1 and produced a
# candidate; without a floor, every off-topic funding story in the corpus
# becomes a vendor proposal.
MIN_ALIGNMENT = 0.4


def discover_funding_candidates(conn, market_id: int, *, days: int = 14,
                                limit: int = 400,
                                min_alignment: float = MIN_ALIGNMENT,
                                dry_run: bool = False) -> Dict[str, Any]:
    """Read the market's recent funding coverage and propose new vendors.

    Files one review task per unknown company, carrying the article that named
    it. Nothing is added to the registry automatically — a funding headline is
    a lead, and a lead that turns itself into a tracked vendor is how a registry
    fills up with investors and press agencies.
    """
    topic = conn.execute(text(
        "SELECT config->'collection'->>'topic_name' FROM bw_markets WHERE id = :m"),
        {"m": market_id}).scalar()
    if not topic:
        return {"error": "This market has no collection topic yet.",
                "scanned": 0, "candidates": 0}

    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    rows = conn.execute(text("""
        SELECT uri, title, summary, publication_date, news_source, opoint_entities,
               topic_alignment_score
        FROM articles
        WHERE topic = :t AND COALESCE(publication_date, submission_date) >= :cut
          AND COALESCE(topic_alignment_score, 0) >= :floor
        ORDER BY COALESCE(publication_date, submission_date) DESC
        LIMIT :lim
    """), {"t": topic, "cut": cutoff, "lim": limit,
           "floor": min_alignment}).fetchall()

    # How much the floor is holding back, so a silent zero is legible.
    below = conn.execute(text("""
        SELECT count(*) FROM articles
        WHERE topic = :t AND COALESCE(publication_date, submission_date) >= :cut
          AND COALESCE(topic_alignment_score, 0) < :floor
    """), {"t": topic, "cut": cutoff, "floor": min_alignment}).scalar() or 0

    known = _known_names(conn, market_id)
    proposals: Dict[str, Dict[str, Any]] = {}
    scanned = 0

    for uri, title, summary, pub_date, source, entities, alignment in rows:
        scanned += 1
        for cand in extract_candidates(title or "", summary or "", entities):
            key = cand["name"].lower()
            if key in known:
                continue
            existing = proposals.get(key)
            if existing:
                existing["mentions"] += 1
                continue
            proposals[key] = {
                **cand,
                "mentions": 1,
                "article_uri": uri,
                "article_title": title,
                "news_source": source,
                "published": str(pub_date) if pub_date else None,
                "alignment": float(alignment) if alignment is not None else None,
            }

    written = 0
    if not dry_run:
        for cand in proposals.values():
            amount = cand.get("amount_musd")
            detail = ", ".join(part for part in (
                cand.get("round"),
                f"${amount}M" if amount is not None else None,
                cand.get("news_source"),
            ) if part)
            message = (
                f"{cand['name']} appears in this market's funding coverage but is "
                f"not in the registry{f' ({detail})' if detail else ''}. "
                f"Source: {cand['article_title'] or cand['article_uri']}"
            )
            conn.execute(text("""
                INSERT INTO bw_review_tasks
                    (market_id, kind, severity, field, message, source_ref)
                VALUES (:m, 'candidate_vendor', 'medium', 'registry', :msg,
                        CAST(:ref AS JSONB))
                ON CONFLICT (market_id, kind, COALESCE(brand_id, 0),
                             COALESCE(field, ''), md5(message))
                             WHERE market_id IS NOT NULL
                    DO UPDATE SET source_ref = EXCLUDED.source_ref,
                                  updated_at = NOW()
            """), {"m": market_id, "msg": message,
                   "ref": json.dumps(cand, default=str)})
            written += 1

    return {
        "scanned": scanned,
        "below_alignment_floor": below,
        "min_alignment": min_alignment,
        "candidates": len(proposals),
        "written": written,
        "days": days,
        "topic": topic,
        "proposals": sorted(proposals.values(),
                            key=lambda c: (-(c.get("amount_musd") or 0), c["name"])),
    }
