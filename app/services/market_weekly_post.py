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
# Characters of each vendor post's own text shown under its first line. The
# first line alone is a hook ("Keep the hunt running as new activity appears",
# "Twine Security was mentioned in a recent Gartner report!"), and on 9 Nov
# 2026 the model, told to use only the facts, wrote exactly that: "a named
# feature", "a recent Gartner report". The feature's name (Continuous Hunt
# Watching) and the report's title were in the post body all along.
BODY_CHARS = 600

# The publisher's own post of 2 October 2026, trimmed to the bullets. Given
# to the model for shape and register only; its facts are from another week.
EXAMPLE = """- Strike48 launched an on-premises agentic SOC appliance that can run fully air-gapped, with local inference. AiStrike launched AiStrike for Insider Threat. Spectrum Security launched Detection Health, which checks every detection rule against the live environment, then generates and applies fixes with a human in the loop.
- Nebulock open-sourced its GATES Method, a framework for deciding when a threat hunt should become a detection.
- Exaforce signed KDDI America and KDDI Europe to reach multinational companies across the US and EMEA, with KDDI Corporation adding managed services. At GISEC, Aquila I signed Ampcus Cyber as a global MSSP partner and Virus Rescuers for the Middle East.
- BlinkOps connected its agentic security operations to Microsoft Sentinel Data Lake.
- Tuskira says it is named in Gartner's 2026 Emerging Tech Impact Radar for preemptive cybersecurity, the report that also lists Kai Security and Backline AI as Sample Vendors."""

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


def _bodies(conn, facts: Dict[str, Any]) -> Dict[str, str]:
    """The text of each vendor post shown to the model, by uri, cut to
    BODY_CHARS at a word boundary. The briefing's facts carry titles only."""
    uris = [a["uri"] for a in facts["announcements"][:MAX_FACTS]]
    if not uris:
        return {}
    rows = conn.execute(text(
        "SELECT uri, summary FROM articles WHERE uri = ANY(:u)"), {"u": uris}).all()
    out = {}
    for uri, body in rows:
        body = re.sub(r"\s+", " ", body or "").strip()
        if len(body) > BODY_CHARS:
            body = body[:BODY_CHARS].rsplit(" ", 1)[0] + " ..."
        if body:
            out[uri] = body
    return out


def _facts_block(facts: Dict[str, Any], incumbents: set,
                 bodies: Optional[Dict[str, str]] = None) -> str:
    from app.services.market_briefing import source_label

    bodies = bodies or {}
    lines = ["VENDOR POSTS (each is the vendor's own claim about itself; the",
             "first line, then the post's text):"]
    for a in facts["announcements"][:MAX_FACTS]:
        tag = " (large incumbent)" if a["vendor"] in incumbents else ""
        lines.append(f"[{a['cite_id']}] {(a.get('publication_date') or '')[:10]} "
                     f"{a['vendor']}{tag} ({a.get('kind')}): {a['title']}"
                     + (f" | {a['reason']}" if a.get("reason") else ""))
        if bodies.get(a["uri"]):
            lines.append(f"      Post text: {bodies[a['uri']]}")
    lines.append("\nTHIRD-PARTY COVERAGE:")
    for c in facts["coverage"][:MAX_FACTS]:
        lines.append(f"[{c['cite_id']}] {(c.get('publication_date') or '')[:10]} "
                     f"{source_label(c.get('news_source')) or 'unknown'}: {c['title']}")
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
                 incumbents: set, prior: Optional[List[Dict[str, Any]]] = None,
                 bodies: Optional[Dict[str, str]] = None) -> str:
    published = _published_block(prior or [])
    return f"""Write the bullets for this week's LinkedIn post about {market['name']}, covering {span}.

The post says WHAT the vendors did. It does not explain why, rank them,
predict anything or give advice.

Here is last week's post, for shape and tone only. Its facts are from another
week and must not appear in yours:

{EXAMPLE}

{published}Rules:
- Use only the facts below. No company, product, figure, partner or date that
  is not in them.
- Write 3 to {MAX_BULLETS} bullets, each starting "- " and then the kind's
  number in brackets, such as "- (3) ". One bullet per kind, and only for
  the kinds the week has:
    1. product launches and new features
    2. open-source releases
    3. partnerships, channel deals, marketplace listings and integrations
    4. funding
    5. analyst reports and awards that name a vendor
  Every sentence in a bullet is that bullet's kind. Never mix kinds.
- No lead-in or framing sentence: every sentence starts with a vendor's
  name and states one development. At most three sentences per bullet.
- When two facts report the same development (a LinkedIn post and a blog
  post about one award), write one sentence and cite both.
- Each bullet names the vendor and the concrete thing: the product, the
  partner, the report. One to three short sentences. Pick the most
  significant developments; the post is short, so leave the minor ones out.
- The readers are CISOs and senior security decision makers: buyers, not
  vendor staff. They do not follow these vendors and have never heard of
  their products. Every sentence must make sense to that reader on its
  own, in plain words: name the thing and say what it does for a security
  team or what customers now get, as the example does ("Detection Health,
  which checks every detection rule against the live environment"). A
  product name, partner name, report title or acronym on its own is not a
  development; if you use one, the same sentence says what it is. A feed
  name, a certification code or a vendor's own vocabulary that the text
  does not explain is left out. The name and the detail are in the post
  text under each first line; the first line is only the hook. A
  development you cannot name and explain from the text is left out;
  never write "a named feature", "a new way to" or "a recent report".
- Write the way a person tells a colleague what a vendor shipped: short
  words, concrete verbs, what happens for the security team. Do not reuse
  the vendor's own abstractions; translate them. Bad: "launched Agentic
  Approvals, where separate approver agents evaluate a sensitive action
  against stated requirements and evidence before it runs, within defined
  limits." Good: "launched Agentic Approvals, which lets an AI agent sign
  off routine actions that other agents ask for, so they do not queue for
  a human; anything outside the rules still waits for one." Words like
  "leverage", "seamless", "empower", "robust", "comprehensive", "enable",
  "ensure", "end-to-end" and "defined limits" never appear.
- Every sentence parses on first reading: one subject, one main verb, and
  lists of like items only. Never put question clauses ("who owns each
  one", "what it can reach") inside a comma list of nouns, and every "it"
  or "they" has exactly one thing it can refer to. Bad: "launched a 7 day
  AI use inventory that lists the AI apps, agents and tools running in a
  company's estate, who owns each one, what it can reach and which
  actions run without an approval step." Good: "now offers a seven-day
  inventory of the AI tools and agents running in a company. For each one
  it names the business owner, the systems it can reach and the actions
  it takes with no human approval." Two short sentences beat one long
  one; the three-sentence limit counts them, so choose fewer developments
  rather than cram.
- For a partnership or integration, say what the partner is if the text
  says (a data platform, a cloud security vendor) and what the two now do
  together. For funding, give the amount and the investor when the text
  has them. For an analyst report, give its title.
- Write about the specialist vendors. Leave out the large incumbents (marked
  below) unless a specialist is part of the development, such as a
  specialist joining an incumbent's marketplace.
- Leave out: job adverts, event appearances, webinars, customer quotes and
  testimonials, threat research and vulnerability disclosures, general AI
  model releases, product teasers, marketing slogans and anything you
  cannot state as a concrete development.
- Name the vendor exactly as the fact you cite names it. Each sentence cites
  the facts it rests on; a sentence naming a vendor must cite that vendor's
  fact.
- A vendor's claim about outside recognition is written as a claim: "X says
  it is named in ...".
- After each sentence, put the IDs of the facts it rests on, such as [A3] [C7].
  Every sentence needs at least one. Copy IDs exactly.
- Do not mention hiring, job counts, acquisitions or rankings: those lines are
  added separately.
- No dashes of any kind as punctuation. Plain words, no hype.
- Output only the bullets.

FACTS:
{_facts_block(facts, incumbents, bodies)}
"""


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
    bodies = _bodies(conn, facts)
    conn.commit()  # the model call below can outlast an idle transaction

    from app.model_tiers import default_model
    model = POST_MODEL or default_model("standard")
    bullets: List[Dict[str, Any]] = []
    summary = None
    if facts["announcements"] or facts["coverage"]:
        messages = [
            {"role": "system",
             "content": "You write short factual LinkedIn posts for CISOs and "
                        "senior security buyers from supplied evidence, in plain "
                        "words a reader outside the vendor's company understands. "
                        "You never add a fact that is not in the evidence."},
            {"role": "user", "content": build_prompt(market, span, facts, incumbents, prior, bodies)},
        ]
        content = await _generate_report_with_retry(
            LiteLLMModel.get_instance(model), messages,
            label=f"weekly post {market['name']} {week_start}")
        bullets, summary = parse(content, facts["citation_index"], vendors)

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
            "open_roles": open_roles, "model": model, "span": span,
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
    text_body = (note + "\n\n---\n\n" + post["content"] + "\n\n---\nSources, for checking. Not part of the post.\n\n"
                 + "\n".join(src_lines))
    html_body = (f"<p>{_esc(note)}</p><hr><pre style=\"white-space:pre-wrap;"
                 f"font-family:inherit\">{_esc(post['content'])}</pre><hr>"
                 "<h3>Sources, for checking. Not part of the post.</h3>" + "".join(src_html))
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
