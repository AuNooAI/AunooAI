"""The weekly LinkedIn post: what the market's vendors did last week.

The post says what happened, not why. Its shape is the one the publisher
publishes: a line naming the market and the week, a handful of bullets that
group the week's developments by kind (launches, open-source releases,
partnerships, integrations, analyst mentions), the chart's movers, the
open-role count and the vendor count. No lead-in sentences, no closing
summary and no link: the publisher cut all three from every post by hand
(27 Oct 2026).

The model writes only the development bullets, from
the same stored facts the market briefing uses (``market_briefing.
build_facts``), and it must cite a fact for every bullet. A bullet without a
valid citation is dropped. Everything with a number in it that the code can
state itself (open roles, the chart, vendor count) is written
by the code, so no figure in the post is the model's.

Nothing posts to LinkedIn. The post is stored and mailed to the editors,
with each bullet's sources under it, to check, tag the vendors and paste.
"""

import json
import logging
import os
import re
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

logger = logging.getLogger(__name__)

# The standard tier, not the cheap one the briefing uses: one call a week,
# and on 9 Oct 2026 the cheap model put Exaforce's CrowdStrike Marketplace
# listing under Exabeam's name in a post that goes out under a person's name.
POST_MODEL = os.getenv("MARKET_WEEKLY_POST_MODEL", "")  # empty: the standard tier
MAX_BULLETS = 5
# Cited sentences per bullet, after an optional lead. The example's longest
# bullet has three.
MAX_SENTENCES = 3
# Facts shown to the model per section. A week has about a hundred vendor
# posts; the noise among them (job ads for one person, event photos) is the
# model's to skip, but the list has to stay readable.
MAX_FACTS = 80
# The Observer agents' shape (app/routes/vector_routes.py,
# run_signal_instructions): every post goes to the model in full, in batches,
# and the model returns one JSON object per post it keeps, carrying the post's
# URI. Code maps the URI back to the batch, checks the sentence names its
# vendor, and assembles the bullets. Until 9 Nov 2026 one call got a first
# line per post and wrote five bullets from them: "launched a named feature
# that keeps the hunt running" was the result. The Observers, fed title plus
# full text, never wrote like that.
BATCH_SIZE = 15
BODY_CHARS = 1500
MIN_CONFIDENCE = 0.6
PER_KIND = 3          # developments per bullet
MAX_WORDS = 45        # per development, one or two sentences
BULLET_WORDS = 120    # a bullet stops taking developments past this: three two-sentence units
DUPLICATE_SIMILARITY = 0.3  # two units of one vendor and kind sharing this much wording are one development
KIND_NUM = {"launch": 1, "open_source": 2, "partnership": 3, "funding": 4, "analyst": 5}
_BANNED = re.compile(r"\b(leverag\w*|seamless\w*|empower\w*|robust|comprehensive|end-to-end|"
                     r"cutting-edge|next-generation|holistic|defined limits|named feature|"
                     r"recent report|a new way to)\b", re.I)

_CITE = re.compile(r"\[([AC]\d+)\]")

# A development already in an earlier week's post is not news again, but
# the facts keep coming: a vendor posts its launch twice (TENEX.AI said
# TENEXSignal was live on 23 and again on 30 Oct 2026), and a funding round
# echoes on social media for a week after the press (Mave's $34M, reported
# 22 Oct, came back as three Bluesky posts in the 26 Oct week). The model
# wrote both into the next post. So a fact that matches one cited by a post
# of the last REPEAT_WEEKS weeks, by uri, by funding figure, or by wording,
# is held back from the model, and the previous posts are shown to it as
# already published.
REPEAT_WEEKS = 8
# Two titles that share this much of their wording (Jaccard on the words
# left after the stop list) report one development. "TENEXSignal is Live"
# against "TENEXSignal is live!" is 1.0; 7AI's IDC MarketScape against its
# ITMAP.AI leader placing, two different reports, is 0.5.
REPEAT_SIMILARITY = 0.6
_STOP = {"a", "an", "the", "and", "or", "of", "to", "in", "for", "on", "with",
         "is", "it", "its", "has", "have", "had", "was", "were", "be", "been",
         "by", "at", "as", "that", "this", "from", "we", "our", "new", "now",
         "says", "said", "announced", "announces", "inc"}
_MONEY = re.compile(r"\$\s?(\d+(?:\.\d+)?)\s*(million|billion|mn|bn|m|b|k)?\b", re.I)


def _words(text_: str) -> set:
    return {w for w in re.findall(r"[a-z0-9]+", (text_ or "").lower())
            if w not in _STOP and len(w) > 1}


def _money(text_: str) -> set:
    """The amounts in a text, in millions, so "$34M" and "$34 million" meet."""
    out = set()
    for num, unit in _MONEY.findall(text_ or ""):
        n = float(num)
        unit = (unit or "").lower()
        if unit in ("billion", "bn", "b"):
            n *= 1000
        elif unit in ("k",):
            n /= 1000
        elif not unit:
            n /= 1_000_000
        out.add(round(n, 1))
    return out


def _named(text_: str, vendors: set) -> set:
    low = (text_ or "").lower()
    return {v for v in vendors if v and re.search(
        r"(?<![\w])" + re.escape(v.lower()) + r"(?![\w])", low)}


def published_before(conn, market_id: int, week_start: date) -> List[Dict[str, Any]]:
    """Every source cited by this market's posts of the last REPEAT_WEEKS
    weeks, and the posts' own development bullets."""
    rows = conn.execute(text("""
        SELECT week_start, sources FROM bw_market_weekly_posts
        WHERE market_id = :m AND week_start < :w AND week_start >= :since
        ORDER BY week_start
    """), {"m": market_id, "w": week_start,
           "since": week_start - timedelta(days=7 * REPEAT_WEEKS)}).fetchall()
    out = []
    for week, bullets in rows:
        for b in (bullets or []):
            for src in (b.get("sources") or []):
                out.append({"week": week, "uri": src.get("uri"),
                            "title": src.get("title"), "vendor": src.get("vendor"),
                            "bullet": b.get("text")})
    return out


def repeat_of(fact: Dict[str, Any], prior: List[Dict[str, Any]],
              vendors: set) -> Optional[str]:
    """Why a fact is a repeat of something already published, or None.

    The same uri; or, about the same vendor, the same funding figure or
    nearly the same wording. "About the same vendor" means a tracked
    vendor's name is in both texts, so a trade-press piece and a social post
    on one round meet even though the post carries no vendor field."""
    uri = fact.get("uri")
    text_ = f"{fact.get('vendor') or ''} {fact.get('title') or ''}"
    words, money, names = _words(text_), _money(text_), _named(text_, vendors)
    for p in prior:
        if uri and uri == p.get("uri"):
            return f"same source as the post of {p['week']}"
        ptext = f"{p.get('vendor') or ''} {p.get('title') or ''}"
        if not names & _named(ptext, vendors):
            continue
        if money and money & _money(ptext):
            return f"same funding figure as the post of {p['week']}"
        pwords = _words(ptext)
        if words and pwords:
            shared = len(words & pwords) / len(words | pwords)
            if shared >= REPEAT_SIMILARITY:
                return f"same wording as a source of the post of {p['week']}"
    return None


def drop_repeats(facts: Dict[str, Any], prior: List[Dict[str, Any]],
                 vendors: set) -> Dict[str, Any]:
    """The facts without those already published, their citations gone too,
    so a sentence the model still writes about one has nothing to cite and
    is dropped by parse()."""
    if not prior:
        return facts
    out = dict(facts, citation_index=dict(facts.get("citation_index") or {}))
    for section in ("announcements", "coverage"):
        kept = []
        for fact in facts.get(section) or []:
            why = repeat_of(fact, prior, vendors)
            if why:
                logger.info("weekly post: left out a fact already published (%s): %s",
                            why, (fact.get("title") or "")[:100])
                out["citation_index"].pop(fact.get("cite_id"), None)
            else:
                kept.append(fact)
        out[section] = kept
    return out


def _incumbents(conn, market_id: int) -> set:
    return {r[0] for r in conn.execute(text("""
        SELECT b.display_name FROM bw_market_vendor_controls vc
        JOIN bw_brands b ON b.id = vc.brand_id
        WHERE vc.market_id = :m AND vc.status = 'incumbent'
    """), {"m": market_id}).fetchall()}


def _vendor_names(conn, market_id: int) -> set:
    """Every tracked vendor's display name, for the name check."""
    return {r[0] for r in conn.execute(text("""
        SELECT b.display_name FROM bw_market_brands mb
        JOIN bw_brands b ON b.id = mb.brand_id
        WHERE mb.market_id = :m AND mb.role <> 'excluded'
    """), {"m": market_id}).fetchall() if r[0]}


def _bodies(conn, market_id: int, facts: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Per uri: the post's text and the review pass's headline and summary
    (market_post_review), for every item shown to the model."""
    uris = ([a["uri"] for a in facts["announcements"][:MAX_FACTS]]
            + [c["uri"] for c in facts["coverage"][:MAX_FACTS]])
    if not uris:
        return {}
    rows = conn.execute(text("""
        SELECT a.uri, a.summary, ma.review_headline, ma.review_summary
        FROM articles a
        LEFT JOIN bw_market_articles ma ON ma.article_uri = a.uri AND ma.market_id = :m
        WHERE a.uri = ANY(:u)
    """), {"u": uris, "m": market_id}).mappings().all()
    return {r["uri"]: dict(r) for r in rows}


def _post_block(n: int, item: Dict[str, Any], extra: Dict[str, Any], incumbents: set) -> str:
    """One post as the Observer agents format an article: every field we
    hold, the text last."""
    from app.services.market_briefing import source_label

    body = re.sub(r"\s+", " ", extra.get("summary") or "").strip()
    if len(body) > BODY_CHARS:
        body = body[:BODY_CHARS].rsplit(" ", 1)[0] + " ..."
    lines = [f"Post {n}:", f"URI: {item['uri']}",
             f"Date: {(item.get('publication_date') or '')[:10]}"]
    if item.get("vendor"):
        tag = " (large incumbent)" if item["vendor"] in incumbents else ""
        lines.append(f"Vendor: {item['vendor']}{tag}")
    else:
        lines.append(f"Source: {source_label(item.get('news_source')) or 'unknown'}")
    if item.get("kind"):
        lines.append(f"Kind (from review): {item['kind']}")
    if extra.get("review_headline"):
        lines.append(f"Review headline: {extra['review_headline']}")
    if extra.get("review_summary"):
        lines.append(f"Review summary: {extra['review_summary']}")
    lines.append(f"Title: {item['title']}")
    if body:
        lines.append(f"Text: {body}")
    return "\n".join(lines)


def _published_block(prior: List[Dict[str, Any]]) -> str:
    """The development bullets of the last two posts, newest first, for the
    prompt: what is already out, so the model does not write it again."""
    by_week: Dict[Any, List[str]] = {}
    for p in prior:
        if p.get("bullet") and p["bullet"] not in by_week.setdefault(p["week"], []):
            by_week[p["week"]].append(p["bullet"])
    weeks = sorted(by_week, reverse=True)[:2]
    if not weeks:
        return ""
    lines = ["ALREADY PUBLISHED in the last posts. A development here is not news",
             "again: leave it out even if a fact below reports it again.", ""]
    for w in weeks:
        lines.append(f"Post for the week of {w}:")
        lines += [f"- {b}" for b in by_week[w]]
        lines.append("")
    return "\n".join(lines)


def build_prompt(market: Dict[str, Any], span: str, facts: Dict[str, Any],
                 incumbents: set, prior: Optional[List[Dict[str, Any]]] = None) -> str:
    """The system prompt: the Observer agents' instruction shape, with the
    post's readers and kinds. The posts themselves go in the user message,
    one batch at a time (_post_block)."""
    published = _published_block(prior or [])
    return f"""You are a news-monitoring analyst writing the weekly LinkedIn post about {market['name']}, covering {span}. The readers are CISOs and senior security decision makers: buyers who do not follow these vendors and have never heard of their products.

Each post below is a vendor's own LinkedIn post or a trade-press article, with its URI, date, vendor or source, the review pass's headline and summary where it wrote one, the title, and the text. Use ALL of these fields. The Text is what the vendor actually said; the Title is only its opening line.

For EACH post that reports a development of one of these kinds, return a separate JSON object:
{{
    "post": the post's number from the input, as an integer,
    "kind": "launch" | "open_source" | "partnership" | "funding" | "analyst",
    "confidence": 0.0-1.0,
    "sentence": "one or two sentences, {MAX_WORDS} words at most",
    "reasoning": "what in the text supports the sentence"
}}

Kinds: launch = a named product or feature now available or shipped; open_source = code, a framework or a method released openly; partnership = a partnership, channel deal, marketplace listing or integration between named companies; funding = a funding round; analyst = an analyst report or award that names the vendor.

"sentence": written for a CISO who has never heard of the vendor and must understand it on first reading. Start with the vendor's name as the input gives it; a second sentence may start with "It". Name the product, partner or report and say in plain words what it does for a security team. Short words, concrete verbs, one subject and one main verb per sentence, no comma lists that mix things with "who", "what" or "which" clauses. Do not reuse the vendor's own abstractions. An analyst mention is the vendor's claim: "X says it is named in <report title>". Funding gives the amount and the investor when the text has them. Never comment on the post itself ("the post names no amount"): state what it says and nothing else. The standard:
- "Spectrum Security launched Detection Health, which checks every detection rule against the live environment, then generates and applies fixes with a human in the loop."
- "Bricklayer AI launched Agentic Approvals, which lets an AI agent sign off routine actions that other agents ask for, so they do not queue for a human."
Not this: "launched a named feature that keeps the hunt running", "was mentioned in a recent Gartner report", "where separate approver agents evaluate a sensitive action against stated requirements and evidence before it runs, within defined limits".

"confidence": how sure you are that this is a concrete development a buyer should hear about: 1.0 for a shipped product with a name and a description in the text, low when the text is vague.

Return nothing for: job adverts, event appearances, webinars, podcasts, interviews, customer quotes and testimonials, threat research and vulnerability disclosures, general AI model releases, product teasers, marketing slogans, sales offers such as assessments, diagnostics, checklists, guides and free trials, hiring, acquisitions and rankings (those have their own lines in the post), large incumbents unless a specialist vendor is part of the development, and anything you cannot state as a concrete, named development.

When several posts report the same development, return ONE object for it, using the post with the fullest account, and name the other post numbers in its reasoning. Do not return separate objects for the same development.

{published}Return a JSON array of all kept posts: [{{}}, {{}}, ...]
If none qualify, return an empty array: []"""


def _matches(content: Optional[str], batch: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """The model's kept posts for one batch, each mapped back to the input
    item by its number in the batch (the Observer agents' candidate-set gate:
    a post we did not send is dropped). The review pass keys on the number
    too; the report helper strips URLs from replies, so a URI key came back
    blank on 9 Nov 2026."""
    m = re.search(r"\[[\s\S]*\]", content or "")
    if not m:
        return []
    try:
        arr = json.loads(m.group())
    except json.JSONDecodeError:
        logger.warning("weekly post: batch reply was not JSON")
        return []
    out = []
    for obj in arr:
        if not isinstance(obj, dict):
            continue
        try:
            n = int(obj.get("post"))
        except (TypeError, ValueError):
            n = 0
        if not 1 <= n <= len(batch):
            logger.warning("weekly post: post number not in batch, skipping: %r", obj.get("post"))
            continue
        item = batch[n - 1]
        kind = str(obj.get("kind") or "").strip()
        if kind not in KIND_NUM:
            continue
        try:
            confidence = float(obj.get("confidence", 0))
        except (TypeError, ValueError):
            confidence = 0.0
        sentence = _clean(str(obj.get("sentence") or ""))
        if confidence < MIN_CONFIDENCE or not sentence:
            continue
        out.append({"item": item, "kind": kind, "confidence": confidence, "sentence": sentence})
    return out


def _alias_patterns(vendor: str) -> List[re.Pattern]:
    """How a sentence may name a vendor: the display name and the name
    without a parenthetical ("Detections AI (was System Two Security)"),
    case-insensitive; its first word when that is a name ("Arthur" for
    Arthur AI), case-sensitive, so "detections" in "endpoint detections"
    is not Detections AI; and the dotted form a vendor uses for itself
    ("detections.ai")."""
    v = vendor.strip()
    bare = re.sub(r"\s*\(.*?\)\s*", " ", v).strip()
    pats = [re.compile(r"(?<![\w.])" + re.escape(x) + r"(?![\w])", re.I) for x in {v, bare} if x]
    first = bare.split()[0] if bare.split() else ""
    if len(first) >= 3 and first[0].isupper() and first.lower() not in _COMMON:
        pats.append(re.compile(r"(?<![\w.])" + re.escape(first) + r"(?![\w])"))
        if bare.lower().endswith(" ai"):
            pats.append(re.compile(r"(?<![\w.])" + re.escape(first) + r"\.ai(?![\w])", re.I))
    return pats


def _alias_pos(unit: str, vendor: str) -> int:
    hits = [m.start() for pat in _alias_patterns(vendor) for m in [pat.search(unit)] if m]
    return min(hits) if hits else len(unit)


def _named_loosely(unit: str, vendors: set) -> set:
    return {v for v in vendors if any(pat.search(unit) for pat in _alias_patterns(v))}


def _names_in(text_: str, vendor: str) -> bool:
    return any(pat.search(text_) for pat in _alias_patterns(vendor))


def _vendor_check(unit: str, item: Dict[str, Any], cited: Dict[str, Any], vendors: set,
                  incumbents: set) -> Tuple[Optional[str], Optional[str]]:
    """The tracked vendor a development is about, or None and the reason. Checked on the whole unit (one or two sentences), not sentence
    by sentence: the second sentence may start with "It". The unit must
    start with a tracked vendor's name, every tracked vendor it names must
    be one its source names, and at least one of them is not a large
    incumbent."""
    named = sorted(_named_loosely(unit, vendors), key=lambda v: _alias_pos(unit, v))
    if not named:
        return None, "names no tracked vendor"
    seen = f"{item.get('vendor') or ''} {cited.get('title') or ''} {item.get('body') or ''}"
    stray = [v for v in named if not _names_in(seen, v)]
    if stray:
        return None, f"names a vendor its source does not: {', '.join(stray)}"
    if not any(pat.match(unit) for v in named for pat in _alias_patterns(v)):
        return None, "does not start with the vendor"
    if all(v in incumbents for v in named):
        return None, "large incumbent only"
    return named[0], None


def assemble(kept: List[Dict[str, Any]], citation_index: Dict[str, Any],
             vendors: set, incumbents: set = frozenset()
             ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """The bullets from the kept developments, and the developments the
    checks left out, each with its reason, for the editors' mail. Code
    checks each unit (length, banned words, citation, _vendor_check), keeps
    one development per vendor and kind (the most confident, so a launch
    two posts announced appears once), takes the PER_KIND most confident
    per kind within BULLET_WORDS, and joins them in kind order. What the
    model wrote and the checks refused is a paste away from the post if the
    editors disagree with the check."""
    best: Dict[Tuple[int, str], List[Dict[str, Any]]] = {}
    dropped: List[Dict[str, Any]] = []

    def drop(k: Dict[str, Any], reason: str) -> None:
        logger.info("weekly post: dropped, %s: %s", reason, k["sentence"][:100])
        dropped.append({"vendor": k["item"].get("vendor") or "", "kind": k["kind"],
                        "reason": reason, "sentence": k["sentence"],
                        "title": k["item"].get("title"), "uri": k["item"].get("uri")})

    for k in kept:
        unit = k["sentence"]
        if len(unit.split()) > MAX_WORDS:
            drop(k, f"over {MAX_WORDS} words")
            continue
        if _BANNED.search(unit):
            drop(k, "banned word")
            continue
        cite_id = k["item"].get("cite_id")
        cited = citation_index.get(cite_id)
        if not cited:
            drop(k, "no citation")
            continue
        vendor, reason = _vendor_check(unit, k["item"], cited, vendors, incumbents)
        if not vendor:
            drop(k, reason or "vendor check")
            continue
        entry = {"text": unit, "confidence": k["confidence"], "kind": KIND_NUM[k["kind"]],
                 "vendor": vendor, "sources": [dict(cited, id=cite_id)], "kept": k}
        # One development once: a second unit for the same vendor and kind is
        # a duplicate only when it shares the wording (Wirespeed's Upwind
        # integration and its OpenAI/Anthropic integrations are two items;
        # two posts about Nebulock's Alert Triage are one).
        twin = None
        for other in best.setdefault((entry["kind"], vendor), []):
            a, b = _words(unit), _words(other["text"])
            if a and b and len(a & b) / len(a | b) >= DUPLICATE_SIMILARITY:
                twin = other
                break
        if twin is None:
            best[(entry["kind"], vendor)].append(entry)
        elif entry["confidence"] > twin["confidence"]:
            drop(twin["kept"], f"same development as another {k['kind']} item for {vendor}")
            best[(entry["kind"], vendor)].remove(twin)
            best[(entry["kind"], vendor)].append(entry)
        else:
            drop(k, f"same development as another {k['kind']} item for {vendor}")
    by_kind: Dict[int, List[Dict[str, Any]]] = {}
    for entries in best.values():
        for b in entries:
            by_kind.setdefault(b["kind"], []).append(b)
    out = []
    for kind in sorted(by_kind):
        picked, words = [], 0
        for b in sorted(by_kind[kind], key=lambda x: -x["confidence"]):
            n = len(b["text"].split())
            if len(picked) >= PER_KIND:
                drop(b["kept"], f"bullet already has {PER_KIND} developments")
                continue
            if picked and words + n > BULLET_WORDS:
                drop(b["kept"], f"bullet would pass {BULLET_WORDS} words")
                continue
            picked.append(b)
            words += n
        out.append({"text": " ".join(b["text"] for b in picked),
                    "sources": [s for b in picked for s in b["sources"]], "kind": kind})
    for extra in out[MAX_BULLETS:]:
        for b in by_kind[extra["kind"]]:
            drop(b["kept"], f"more than {MAX_BULLETS} bullets")
    return out[:MAX_BULLETS], dropped


def _sentences(text_: str) -> List[str]:
    # A sentence ends at its full stop, or after the citations that follow it.
    return [p for p in re.split(r"(?<=[.!?\]])\s+(?=[A-Z0-9@])", text_.strip()) if p]


def parse(content: str, citation_index: Dict[str, Any],
          vendors: Optional[set] = None
          ) -> Tuple[List[Dict[str, Any]], Optional[str]]:
    """The model's bullets with their cited sources, and the summary line.

    Checked sentence by sentence. A sentence that cites nothing we gave it
    is dropped, and so is one that names a tracked vendor none of its cited
    facts is about or mentions in its title: that is the model attaching one
    vendor's news to another's name. When the tracked vendors are given, a
    sentence naming none of them goes too ("Army via WWT in a named pilot.",
    2 Nov 2026, written from a title cut short at "The U.S."): the post's
    sentences each state what one vendor did. A bullet left with no
    sentence goes.
    """
    vendors = vendors or set()
    bullets, summary = [], None
    for raw in (content or "").splitlines():
        line = raw.strip()
        if line.upper().startswith("SUMMARY:"):
            summary = _clean(_CITE.sub("", line.split(":", 1)[1]))
            continue
        if not line.startswith(("-", "*", "•")):
            continue
        line = line.lstrip("-*• ")
        kind_m = re.match(r"\((\d)\)\s*", line)
        kind = int(kind_m.group(1)) if kind_m else 9
        line = line[kind_m.end():] if kind_m else line
        kept, sources = [], {}
        for sentence in _sentences(line):
            ids = [i for i in _CITE.findall(sentence) if i in citation_index]
            if not ids:
                continue
            if len(kept) >= MAX_SENTENCES:
                break
            body = _clean(_CITE.sub("", sentence))
            cited = [citation_index[i] for i in ids]
            seen = " ".join(f"{c.get('vendor') or ''} {c.get('title') or ''}"
                            for c in cited).lower()
            named = [v for v in vendors if re.search(
                r"(?<![\w])" + re.escape(v.lower()) + r"(?![\w])", body.lower())]
            if any(v.lower() not in seen for v in named):
                logger.info("weekly post: dropped a sentence naming a vendor its "
                            "sources do not: %s", body[:120])
                continue
            if vendors and not named and not _first_words(vendors) & set(
                    re.findall(r"[A-Z][\w.]+", body)):
                logger.info("weekly post: dropped a sentence naming no vendor: %s",
                            body[:120])
                continue
            kept.append(body)
            for i in ids:
                sources[i] = dict(citation_index[i], id=i)
        if kept:
            bullets.append({"text": " ".join(kept),
                            "sources": list(sources.values()), "kind": kind})
    bullets.sort(key=lambda b: b["kind"])   # stable: the model's order within a kind
    bullets = bullets[:MAX_BULLETS]
    return bullets, _checked_summary(summary, bullets)


def _first_words(vendors: set) -> set:
    """A vendor's first word stands for it ("Qevlar" for Qevlar AI, "Kai"
    for Kai Security) when it is a name and not a common word."""
    out = set()
    for v in vendors:
        first = v.split()[0] if v.split() else ""
        if len(first) >= 3 and first[0].isupper() and first.lower() not in _COMMON:
            out.add(first)
    return out


_COMMON = {"secure", "security", "the", "cyber", "cloud", "data", "ai", "next",
           "simple", "alpha", "red", "blue", "vector", "signal", "prime"}


def _checked_summary(summary: Optional[str], bullets: List[Dict[str, Any]]
                     ) -> Optional[str]:
    """The summary cites nothing, so it may only name what the bullets name.
    Every capitalised word after its first must appear in a bullet; one that
    does not (a region, a company, a report) is the model adding a fact, and
    the sentence goes."""
    if not summary or not bullets:
        return None
    said = " ".join(b["text"] for b in bullets).lower()
    words = re.findall(r"[A-Za-z][\w&'.-]*", summary)[1:]
    for w in words:
        if w[0].isupper() and w.strip(".").lower() not in said:
            logger.info("weekly post: dropped the summary, %r is not in the bullets", w)
            return None
    return summary


def _clean(s: str) -> str:
    s = re.sub(r"\s*[—–]\s*", ", ", s)   # dashes read as machine-written
    s = re.sub(r"\s+([.,;:])", r"\1", s)
    return re.sub(r"\s{2,}", " ", s).strip()


def movers_line(market: Dict[str, Any], data: Dict[str, Any]) -> Optional[str]:
    """The chart's week in one bullet: who is #1, who climbed and fell
    furthest, who is new. What moved, not why."""
    from app.services import market_chart as mc

    rows = data.get("rows") or []
    if not rows:
        return None
    name = mc.title(market, len(rows))
    top = rows[0]
    if all(r["status"] == "new" for r in rows):
        # The chart's first frozen week: nobody moved and everyone is new,
        # so "New this week" would list the whole chart (exposure
        # management, 9 Nov 2026: forty names). Say who leads instead.
        runners = [r["vendor"] for r in rows[1:3]]
        return (f"On the {name}, its first week, {top['vendor']} is #1"
                + (f", ahead of {mc._names(runners)}" if runners else "") + ".")
    if top["status"] in ("new", "reentry") or (top["last_week"] or 0) > 1:
        was = next((r for r in rows if r["last_week"] == 1), None)
        lead = f"{top['vendor']} took #1" + (f" from {was['vendor']}" if was else "")
    elif top["weeks_at_1"] > 1:
        lead = f"{top['vendor']} held #1 for a {mc._ordinal(top['weeks_at_1'])} week"
    else:
        lead = f"{top['vendor']} is #1"
    parts = [f"On the {name}, {lead}."]
    up = sorted((r for r in rows[1:] if r["status"] == "up"
                 and r["move"] >= mc.POST_MIN_MOVE),
                key=lambda r: (-r["move"], r["rank"]))[:3]
    if up:
        first = up[0]
        s = f"{first['vendor']} climbed {first['move']} places to #{first['rank']}"
        rest = [f"{r['vendor']} {r['move']} to #{r['rank']}" for r in up[1:]]
        parts.append(mc._names([s] + rest) + ".")
    down = sorted((r for r in rows if r["status"] == "down"
                   and -r["move"] >= mc.POST_MIN_MOVE),
                  key=lambda r: (r["move"], r["rank"]))[:1]
    if down:
        r = down[0]
        parts.append(f"{r['vendor']} fell {-r['move']} places to #{r['rank']}.")
    new = [r["vendor"] for r in rows if r["status"] == "new"]
    if new:
        parts.append(f"New this week: {mc._names(new)}.")
    return " ".join(parts)


def hiring_line(conn, market_id: int, previous: Optional[int]
                ) -> Tuple[Optional[str], Optional[int]]:
    """Open roles now, the three vendors with the most, and the change from
    the count the last post recorded."""
    from app.services import market_analysis as man

    h = man.hiring(conn, market_id)
    total = int(h.get("openings") or 0)
    if not total:
        return None, None
    top = [f"{v['vendor']} ({v['openings']})" for v in (h.get("by_vendor") or [])[:3]]
    from app.services.market_chart import _names
    trend = ""
    if previous:
        if total < previous:
            trend = f", down from {previous} a week earlier"
        elif total > previous:
            trend = f", up from {previous} a week earlier"
        else:
            trend = ", the same as a week earlier"
    line = (f"We count {total} open roles across the vendors we track{trend}"
            + (f", led by {_names(top)}." if top else "."))
    return line, total


async def compose(conn, market: Dict[str, Any], week_start: date) -> Dict[str, Any]:
    """The week's post and its sources. Raises nothing for a quiet week; the
    development bullets are then simply absent."""
    from app.ai_models import LiteLLMModel
    from app.routes.vector_routes import _generate_report_with_retry
    from app.services import market_briefing as mb
    from app.services import market_chart as mc

    end = week_start + timedelta(days=6)
    span = mc._span(week_start)
    facts = mb.build_facts(conn, market, week_start, end)
    incumbents = _incumbents(conn, market["id"])
    vendors = _vendor_names(conn, market["id"])
    prior = published_before(conn, market["id"], week_start)
    facts = drop_repeats(facts, prior, vendors)
    previous = conn.execute(text("""
        SELECT open_roles FROM bw_market_weekly_posts
        WHERE market_id = :m AND week_start < :w AND open_roles IS NOT NULL
        ORDER BY week_start DESC LIMIT 1
    """), {"m": market["id"], "w": week_start}).scalar()
    hiring, open_roles = hiring_line(conn, market["id"], previous)
    movers = movers_line(market, mc.chart(conn, market["id"]))
    registry = (facts.get("registry") or {}).get("watching")
    extras = _bodies(conn, market["id"], facts)
    conn.commit()  # the model calls below can outlast an idle transaction

    from app.model_tiers import default_model
    model = POST_MODEL or default_model("standard")
    items = facts["announcements"][:MAX_FACTS] + facts["coverage"][:MAX_FACTS]
    bullets: List[Dict[str, Any]] = []
    dropped: List[Dict[str, Any]] = []
    summary = None
    if items:
        system = build_prompt(market, span, facts, incumbents, prior)
        ai = LiteLLMModel.get_instance(model)
        kept: List[Dict[str, Any]] = []
        for i in range(0, len(items), BATCH_SIZE):
            batch = items[i:i + BATCH_SIZE]
            user = "Posts:\n\n" + "\n\n".join(
                _post_block(n + 1, it, extras.get(it["uri"], {}), incumbents)
                for n, it in enumerate(batch))
            content = await _generate_report_with_retry(
                ai, [{"role": "system", "content": system}, {"role": "user", "content": user}],
                label=f"weekly post {market['name']} {week_start} batch {i // BATCH_SIZE + 1}")
            for k in _matches(content, batch):
                k["item"] = dict(k["item"], body=(extras.get(k["item"]["uri"]) or {}).get("summary"))
                kept.append(k)
        logger.info("weekly post: %d items in %d batches, %d kept by the model",
                    len(items), (len(items) + BATCH_SIZE - 1) // BATCH_SIZE, len(kept))
        bullets, dropped = assemble(kept, facts["citation_index"], vendors, incumbents)

    lines = [f"{market['name']}, last week:"]
    lines += [f"  - {b['text']}" for b in bullets]
    if movers:
        lines.append(f"  - {movers}")
    if hiring:
        lines.append(f"  - {hiring}")
    if registry:
        lines.append("")
        lines.append(f"Tracking {registry} vendors based on scale and momentum.")
    return {"content": "\n".join(lines), "bullets": bullets, "summary": summary,
            "dropped": dropped, "open_roles": open_roles, "model": model, "span": span,
            "week_start": week_start}


def store(conn, market_id: int, post: Dict[str, Any]) -> int:
    row = conn.execute(text("""
        INSERT INTO bw_market_weekly_posts
            (market_id, week_start, content, sources, open_roles, model_used)
        VALUES (:m, :w, :c, CAST(:s AS JSONB), :o, :model)
        ON CONFLICT (market_id, week_start) DO UPDATE SET
            content = EXCLUDED.content, sources = EXCLUDED.sources,
            open_roles = EXCLUDED.open_roles, model_used = EXCLUDED.model_used,
            created_at = NOW()
        RETURNING id
    """), {"m": market_id, "w": post["week_start"], "c": post["content"],
           "s": json.dumps(post["bullets"], default=str),
           "o": post["open_roles"], "model": post["model"]}).scalar()
    conn.commit()
    return row


def _editors() -> List[str]:
    return [a.strip() for a in (os.getenv("MARKET_TRIAL_NOTIFY_EMAIL") or "").split(",")
            if a.strip()]


def _esc(s: str) -> str:
    return (s or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def mail(market: Dict[str, Any], post: Dict[str, Any]) -> bool:
    from app.services.email_service import EmailService

    to = _editors()
    svc = EmailService()
    if not to or not svc.is_available():
        logger.warning("market %s: weekly post not mailed (no editors or no mail)",
                       market["id"])
        return False
    src_lines, src_html = [], []
    for i, b in enumerate(post["bullets"], 1):
        src_lines.append(f"{i}. {b['text']}")
        src_html.append(f"<p><strong>{i}.</strong> {_esc(b['text'])}</p><ul>")
        for s in b["sources"]:
            label = s.get("vendor") or s.get("source") or ""
            src_lines.append(f"   [{s['id']}] {label}: {s.get('title')}\n   {s.get('uri')}")
            src_html.append(f'<li>{_esc(label)}: <a href="{_esc(s.get("uri"))}">'
                            f'{_esc(s.get("title"))}</a></li>')
        src_html.append("</ul>")
    note = ("This week's LinkedIn post, ready to paste. Tag the vendors by hand. "
            "The movers, open roles and vendor count lines are written from the "
            "data; the other bullets were written by an AI model from the facts "
            "listed under the post.")
    drop_lines, drop_html = [], []
    for d in post.get("dropped") or []:
        who = d.get("vendor") or (d.get("title") or "")[:60]
        drop_lines.append(f"- {who} ({d['kind']}; left out: {d['reason']})\n  {d['sentence']}\n  {d.get('uri')}")
        drop_html.append(f"<li><strong>{_esc(who)}</strong> ({_esc(d['kind'])}; left out: {_esc(d['reason'])})"
                         f"<br>{_esc(d['sentence'])}<br><a href=\"{_esc(d.get('uri'))}\">{_esc(d.get('uri'))}</a></li>")
    drop_note = ("Written by the model, left out by the checks. Paste one in if the check is wrong."
                 if drop_lines else "")
    text_body = (note + "\n\n---\n\n" + post["content"] + "\n\n---\nSources, for checking. Not part of the post.\n\n"
                 + "\n".join(src_lines)
                 + (f"\n\n---\n{drop_note}\n\n" + "\n".join(drop_lines) if drop_lines else ""))
    html_body = (f"<p>{_esc(note)}</p><hr><pre style=\"white-space:pre-wrap;"
                 f"font-family:inherit\">{_esc(post['content'])}</pre><hr>"
                 "<h3>Sources, for checking. Not part of the post.</h3>" + "".join(src_html)
                 + (f"<hr><h3>{_esc(drop_note)}</h3><ul>" + "".join(drop_html) + "</ul>" if drop_html else ""))
    subject = f"LinkedIn post: {market['name']}, week of {post['span']}"
    return svc.send_email(to, subject, html_body, text_body, ai_generated=True)


async def send(conn, market: Dict[str, Any], week_start: date) -> bool:
    """Compose, store and mail the week's post once. A week already mailed
    is left alone."""
    sent = conn.execute(text("""
        SELECT sent_at FROM bw_market_weekly_posts
        WHERE market_id = :m AND week_start = :w
    """), {"m": market["id"], "w": week_start}).scalar()
    conn.commit()
    if sent is not None:
        return False
    post = await compose(conn, market, week_start)
    row = store(conn, market["id"], post)
    if not mail(market, post):
        return False
    conn.execute(text("UPDATE bw_market_weekly_posts SET sent_at = NOW() WHERE id = :i"),
                 {"i": row})
    conn.commit()
    return True
