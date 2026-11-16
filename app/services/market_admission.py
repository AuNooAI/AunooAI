"""The door to a market: is this article about it?

Collection is wide on purpose. An article reaches a market in one of three
ways: it was collected for the market's own topic, it contains one of the
market's phrases, or it names a vendor the market tracks. Only the first was
ever asked whether it is about the market (ingest scores it against the
market's topic). The other two went straight into ``bw_market_articles`` and
every later step treated them as the market's coverage: the review wrote them
up, the event extraction made events of them, the page and the feed showed
them. An article from another topic even carried a passing relevance score,
which was the other topic's.

Measured on 14 Nov 2026: of the 500 such articles in the AI SOC market, 313
were not about it (Amazon's Ring drone, an iPhone review, the Microsoft 365
outage). For EV Battery Cells, 384 of 606.

So the question is asked here, at the match, before the row is written
(``market_corpus.scan`` and ``attribute_vendors`` call ``Door.admits``). An
accepted article goes into ``bw_market_articles`` with the verdict on its
row. A refused one is recorded in ``bw_market_refusals`` and goes nowhere
else. One that could not be asked (the decision model did not answer) is not
admitted, and the next scan asks again.

One question decides for every article, whatever route it came by: collected
for the market's own topic, a phrase match, a vendor's name, a page on a
vendor's site. The relevance score the collection step gives an article for
its topic plays no part. From 14 to 15 Nov 2026 it did: an own-topic article
was admitted unasked on a score of 0.4 and refused unasked when the collection
step had rejected it, which kept 349 real vendor stories out of the AI SOC
market (see ``Door.admits``).

Not asked: a vendor's own LinkedIn post (``market_post_relevance`` asks those after
the review, with the vendor's profile in view).

A market can switch the door off with ``config.post_relevance = false``, the
same switch as the vendor-post check, for a market whose topic has no scope
text to judge against.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, Mapping, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

ENGINE = "jev_market_door"

#: A refusal this close to the pass mark, of an article tied to a tracked
#: vendor, is put in the market's review queue (Market Monitor > Needs review)
#: for a person to overrule. The model's score moves by a few hundredths
#: between runs, so an answer of 0.47 is not a firm no: Dynatrace's "Surface
#: vulnerabilities in your AI services" scored 0.44 to 0.48 on 16 Nov 2026.
#: Only vendor news is queued, because that is what the market sells; on the
#: same day 1,082 of 15,577 answers on the AI security market sat within 0.05
#: of the pass mark and nearly all were social posts naming no vendor.
NEAR_MISS_MIN = 0.40
NEAR_MISS_KIND = "market_near_miss"

#: The engine on a verdict a person gave from the review queue. Nothing asks
#: such an article again.
OPERATOR_ENGINE = "operator"

#: Articles asked per scan. A first scan over an old corpus works through its
#: backlog over a few runs; a normal day has a few dozen new matches.
ASK_LIMIT = 400


def questions(about: str) -> Dict[str, Dict[str, Any]]:
    return {
        "on_market": {
            "type": "noul",
            "instructions": (f"`article` is a news report or post that matched a search phrase "
                             f"or a company name of {about}. Does `article` belong on a news "
                             f"page about that market?"),
            "criteria": {
                "true": ("The article is about the market's subject as described: the "
                         "products, companies, buyers, practices, research or events of "
                         "that market"),
                "false": ("The article is about another subject that only shares a word, "
                          "phrase or company name with the market: a consumer or "
                          "physical-security product, another industry, another line of a "
                          "named company's business, general technology or business news, "
                          "politics, or a how-to on an unrelated tool"),
            },
        },
    }


def vendor_questions(about: str) -> Dict[str, Dict[str, Any]]:
    """For an article that reached the market by naming a tracked vendor or
    by sitting on its site. News about the company itself belongs whatever
    its subject; the first version of the door asked only about the market's
    subject and turned away "Method Security Banks $26 Million Seed and
    Series A Funding", a round at a tracked vendor (14 Nov 2026).

    The model is given ``vendor.about``, the vendor's own description, so it
    can tell a release of the product the vendor sells in this market from a
    release of another line. Without it the door refused Sekoia's ENS Alta
    certification, Sekoia's rebrand, Bricklayer AI's access-control release
    and Rapid7's SCIM release for its Command Platform, and could not have
    told the last two from "Elastic Stack 9.5.6 released" (15 Nov 2026,
    docs/MARKET_ADMISSION_VENDOR_NEWS_SPEC.md).

    ``vendor.line`` and ``vendor.owner`` come from the market's own registry:
    the product line the vendor is listed under, and the company that bought
    it. The vendor's own description cannot carry either. Runecast is tracked
    in the exposure management market with dynatrace.com as its site, since
    Dynatrace bought it; every Dynatrace page was put to the model as a page
    of "Runecast", described by Runecast's old LinkedIn text, and it refused
    Dynatrace's "Vulnerability risk exposure" release with the observability
    release notes (16 Nov 2026).

    Both are given only for a vendor marked acquired. Giving the line for
    every vendor was tried the same day and made the model stricter about
    company news: it refused the ISO 42001 certifications of Rapid7 and
    Elastic, which it had admitted."""
    return {
        "on_market": {
            "type": "noul",
            "instructions": (f"`article` names `vendor`, a company tracked in {about}. "
                             f"`vendor.about` is the company's own description of what it "
                             f"does. `vendor.line`, when given, is the product line the "
                             f"market lists `vendor` under. `vendor.owner`, when given, is "
                             f"the company that bought `vendor`; `article` may then be the "
                             f"owner's own page or news. Does `article` belong on a news "
                             f"page about that market?"),
            "criteria": {
                "true": ("The article is about the market's subject as described; or it "
                         "reports company news about `vendor` of one of these kinds: a funding round, an "
                         "acquisition or merger, its quarterly or annual financial results, an "
                         "executive or board member joining or leaving, layoffs "
                         "or a reported hiring drive, a named customer, a security breach of `vendor` "
                         "itself, a rebrand, an industry award or analyst recognition it has "
                         "won, or a certification or compliance attestation "
                         "that is not only for a product `vendor.about` does not describe "
                         "as serving this market; or it announces "
                         "a new feature, capability or integration of the product that "
                         "`vendor.about` or `vendor.line` says `vendor` sells for this "
                         "market, including one `vendor.owner` now ships under its own "
                         "name, whether or not the article restates what the product does; or it reports findings of `vendor`'s own "
                         "research into the problem this market's products exist to "
                         "measure or reduce"),
                "false": ("The article is about another line of `vendor`'s or "
                          "`vendor.owner`'s business, or a product that neither "
                          "`vendor.about` nor `vendor.line` describes as serving this "
                          "market, or an outage or fault of such a product; or it is "
                          "company news of `vendor.owner` that does not concern `vendor` "
                          "or its product line; or it is a "
                          "routine version, patch or maintenance release note that names "
                          "no new feature; or it is a job advertisement, job alert or list of "
                          "vacancies; or it is threat or malware research, an account "
                          "of an attack campaign or of `vendor`'s own work against one, or "
                          "a how-to guide, that is not about the market's products or the "
                          "work they automate; or it only mentions `vendor` in passing, "
                          "thanks it as a sponsor, or is about an unrelated subject"),
            },
        },
    }


#: What the model is told about a vendor the market has no description for.
NO_ABOUT = "not on record"


def ask(title: str, summary: str, about: str,
        vendor: Optional[Mapping[str, Any]] = None) -> Optional[Dict[str, Any]]:
    """The decision model's answer, or None when it is not configured or did
    not answer. With ``vendor`` (``{"name", "about"}``), the question for an
    article that names a tracked vendor or sits on its site."""
    from app.services import typesafe_client
    from app.services.market_post_relevance import ABOUT_CHARS, POST_CHARS, verdict_from_answers

    if not typesafe_client.is_configured():
        return None
    body = " ".join(((title or "") + "\n" + (summary or "")).split())
    if not body.strip():
        return None
    state: Dict[str, Any] = {"article": body[:POST_CHARS]}
    if vendor:
        state["vendor"] = {"name": vendor.get("name") or "the company",
                           "about": (vendor.get("about") or NO_ABOUT)[:ABOUT_CHARS]}
        for key in ("line", "owner"):
            if vendor.get(key):
                state["vendor"][key] = vendor[key]
    out = typesafe_client.system_one(state, vendor_questions(about) if vendor else questions(about),
                                     use_case="services.market_admission:ask")
    if not out:
        return None
    verdict = verdict_from_answers(out.get("answers") or {}, model=out.get("model"))
    if verdict:
        verdict["engine"] = ENGINE
    return verdict


def vendor_profiles(conn, market_id: int) -> Dict[int, Dict[str, str]]:
    """``{brand_id: {"name", "about"[, "line"][, "owner"]}}`` for the
    market's vendors: the name the site shows, the vendor's own description
    (the one the LinkedIn post check reads) or ``NO_ABOUT``, and from the
    market's registry the product line it is listed under and, for a vendor
    marked acquired, who bought it. Line and owner go together: a vendor that
    was not bought gets neither (see ``vendor_questions``)."""
    from app.services.market_post_relevance import vendor_about

    abouts = vendor_about(conn, market_id)
    rows = conn.execute(text("""
        SELECT b.id, COALESCE(NULLIF(b.display_name, ''), b.name) AS name,
               NULLIF(BTRIM(mb.sub_category), '') AS line,
               CASE WHEN vc.status = 'acquired' THEN NULLIF(BTRIM(vc.acquired_by), '') END AS owner
          FROM bw_market_brands mb JOIN bw_brands b ON b.id = mb.brand_id
          LEFT JOIN bw_market_vendor_controls vc
                 ON vc.market_id = mb.market_id AND vc.brand_id = mb.brand_id
         WHERE mb.market_id = :m
    """), {"m": int(market_id)}).fetchall()
    out: Dict[int, Dict[str, str]] = {}
    for bid, name, line, owner in rows:
        profile = {"name": name or "the company", "about": abouts.get(int(bid)) or NO_ABOUT}
        if owner:
            profile["owner"] = owner
            if line:
                profile["line"] = line
        out[int(bid)] = profile
    return out


#: The engine name on refusals written before 15 Nov 2026, when an article
#: the collection step had rejected was refused here without being asked.
INGEST_ENGINE = "ingest_decision"


def is_vendor_linkedin_post(row: Mapping[str, Any]) -> bool:
    """A vendor's own LinkedIn post is asked by ``market_post_relevance``,
    after the vendor-content review, not here."""
    return (row.get("bias_source") or "") == "vendor:linkedin"


class Door:
    """One scan's admissions for one market.

    Loads what the market already holds and what it has refused, so an article
    is asked once in its life, however many scans match it.
    """

    def __init__(self, conn, market_id: int, market_topic: str, *,
                 ask_limit: int = ASK_LIMIT, asker=ask):
        self.conn = conn
        self.market_id = int(market_id)
        self.topic = market_topic or ""
        self.ask_limit = int(ask_limit)
        self._ask = asker
        self._about: Optional[str] = None
        self._vendors: Optional[Dict[int, Dict[str, str]]] = None
        self._name_terms: Optional[list] = None
        self._domains: Optional[Dict[str, int]] = None
        self.counts = {"asked": 0, "admitted": 0, "refused": 0, "unanswered": 0,
                       "waiting": 0, "already_refused": 0}
        cfg = conn.execute(text("SELECT config FROM bw_markets WHERE id = :m"),
                           {"m": self.market_id}).scalar() or {}
        if isinstance(cfg, str):
            try:
                cfg = json.loads(cfg)
            except ValueError:
                cfg = {}
        self.on = cfg.get("post_relevance") is not False and bool(self.topic)
        self._held: set = set()
        self._refused: set = set()
        if self.on:
            self._held = {r[0] for r in conn.execute(text(
                "SELECT article_uri FROM bw_market_articles WHERE market_id = :m"),
                {"m": self.market_id}).fetchall()}
            self._refused = {r[0] for r in conn.execute(text(
                "SELECT article_uri FROM bw_market_refusals WHERE market_id = :m"),
                {"m": self.market_id}).fetchall()}
        # Verdicts for rows this scan is about to insert, by uri.
        self.verdicts: Dict[str, Dict[str, Any]] = {}
        #: Outcome of the last ``admits`` call: "in", "refused", or "later"
        #: (not asked yet, or no answer). A caller that marks an article as
        #: handled must not do so on "later", or it is never asked again.
        self.last = "in"

    def vendor(self, brand_id: Any) -> Dict[str, str]:
        """Name and description of a tracked vendor, for the question. A
        brand the market does not list is asked about with nothing on record."""
        if self._vendors is None:
            self._vendors = vendor_profiles(self.conn, self.market_id)
        try:
            found = self._vendors.get(int(brand_id))
        except (TypeError, ValueError):
            found = None
        return found or {"name": "the company", "about": NO_ABOUT}

    def about(self) -> str:
        if self._about is None:
            from app.services.market_post_relevance import market_about
            self._about = market_about(self.conn, self.market_id)
        return self._about

    def tied_vendor(self, row: Mapping[str, Any]) -> Optional[int]:
        """The tracked vendor an article is tied to, found the way the scan
        finds it: the page is on the vendor's site, or the title or summary
        names the vendor. ``None`` when it is tied to none."""
        from app.services import market_corpus as mc

        if self._domains is None:
            self._domains = mc._domain_brands(self.conn, self.market_id)
            self._name_terms = mc.vendor_name_terms(self.conn, self.market_id)
        host = mc._host(row.get("uri") or "")
        for domain in sorted(self._domains, key=len, reverse=True):
            if host and (host == domain or host.endswith("." + domain)):
                return int(self._domains[domain])
        hits = mc._vendor_hits(
            mc._matchable(f"{row.get('title') or ''} {row.get('summary') or ''}"), self._name_terms)
        return int(hits[0][0]["brand_id"]) if hits else None

    def admits(self, row: Mapping[str, Any], entered_by: str,
               vendor: Optional[int] = None) -> bool:
        """True when the article may be written to the market. ``vendor`` is
        the brand id of the tracked vendor the caller matched, if any.

        One question decides, whatever route the article came by and whatever
        relevance score the collection step gave it. Until 15 Nov 2026 an
        article collected for the market's own topic was not asked: it was
        admitted on a collection score of 0.4 or more and refused, unasked,
        when the collection step had rejected it. That score knows nothing
        about vendors ("Anvilogic & Databricks Launch AI Detection
        Partnership" scored 0.1), its "rejected" also covered rows whose
        analysis had failed or whose pass mark was never recorded, and it
        refused 823 vendor-tied articles on the AI SOC market, 349 of which
        this question admits (Nebulock's and BlinkOps's funding rounds,
        SentinelOne acquiring Prompt Security).

        The question asked is the vendor one whenever the article is tied to
        a tracked vendor, whether or not the caller's route noticed: a phrase
        match on a vendor's funding round used to get the general question."""
        uri = row["uri"]
        self.last = "in"
        if not self.on or is_vendor_linkedin_post(row) or uri in self._held:
            return True
        if uri in self._refused:
            self.counts["already_refused"] += 1
            self.last = "refused"
            return False
        if self.counts["asked"] >= self.ask_limit:
            self.counts["waiting"] += 1
            self.last = "later"
            return False
        if vendor is None:
            vendor = self.tied_vendor(row)
        self.counts["asked"] += 1
        verdict = (self._ask(row.get("title") or "", row.get("summary") or "", self.about(),
                             self.vendor(vendor))
                   if vendor is not None else
                   self._ask(row.get("title") or "", row.get("summary") or "", self.about()))
        if verdict is None:
            self.counts["unanswered"] += 1
            self.last = "later"
            return False
        verdict.update({"topic": self.topic, "entered_by": entered_by,
                        "read_at": datetime.now(timezone.utc).isoformat()})
        if verdict.get("accepted"):
            self.counts["admitted"] += 1
            self._held.add(uri)
            self.verdicts[uri] = verdict
            return True
        self.counts["refused"] += 1
        self.last = "refused"
        self._refused.add(uri)
        refuse(self.conn, self.market_id, uri, verdict, entered_by)
        if vendor is not None:
            flag_near_miss(self.conn, self.market_id, uri, row.get("title") or "",
                           vendor, self.vendor(vendor)["name"], verdict.get("score"))
        return False

    def stamp(self, uri: str) -> None:
        """Write the verdict onto the row just inserted for ``uri``."""
        verdict = self.verdicts.pop(uri, None)
        if verdict is None:
            return
        self.conn.execute(text("""
            UPDATE bw_market_articles
               SET review_check = COALESCE(review_check, '{}'::jsonb)
                                  || jsonb_build_object('relevance', CAST(:v AS JSONB))
             WHERE market_id = :m AND article_uri = :uri
        """), {"m": self.market_id, "uri": uri, "v": json.dumps(verdict, default=str)})


def refuse(conn, market_id: int, uri: str, verdict: Mapping[str, Any], entered_by: str) -> None:
    conn.execute(text("""
        INSERT INTO bw_market_refusals (market_id, article_uri, score, threshold, engine, model, entered_by)
        VALUES (:m, :uri, :score, :thr, :engine, :model, :by)
        ON CONFLICT (market_id, article_uri) DO NOTHING
    """), {"m": market_id, "uri": uri, "score": verdict.get("score"),
           "thr": verdict.get("threshold"), "engine": verdict.get("engine") or ENGINE,
           "model": verdict.get("model"), "by": entered_by})


def is_near_miss(score: Any) -> bool:
    try:
        return NEAR_MISS_MIN <= float(score) < 0.5
    except (TypeError, ValueError):
        return False


def flag_near_miss(conn, market_id: int, uri: str, title: str, brand_id: Optional[int],
                   vendor_name: str, score: Any) -> bool:
    """Queue a narrowly refused vendor article for a person. True when a task
    was written. The task's text does not carry the score, so asking the same
    article again does not queue it twice, and a task a person has dismissed
    is not reopened."""
    if brand_id is None or not is_near_miss(score):
        return False
    message = (f'Refused just under the pass mark, tied to {vendor_name}: "{" ".join(title.split())[:160]}" '
               f'{uri} · Accept puts it in the market; Dismiss keeps it out.')
    done = conn.execute(text("""
        INSERT INTO bw_review_tasks (market_id, brand_id, kind, severity, message, source_ref)
        VALUES (:m, :b, :k, 'low', :msg, CAST(:ref AS JSONB))
        ON CONFLICT DO NOTHING
    """), {"m": int(market_id), "b": int(brand_id), "k": NEAR_MISS_KIND, "msg": message,
           "ref": json.dumps({"article_uri": uri, "score": round(float(score), 3)})}).rowcount
    return bool(done)


def flag_refused_near_misses(conn, market_id: int, topic: str, *, days: int = 30) -> Dict[str, int]:
    """Queue the near misses among the refusals the market already has, for
    articles published in the last ``days`` days. Without the date limit the
    first run on 16 Nov 2026 would have queued 509 tasks across four markets,
    most of them vendor blog posts years old that no news page shows."""
    gate = Door(conn, market_id, topic)
    rows = conn.execute(text("""
        SELECT a.uri, a.title, a.summary, rf.score
          FROM bw_market_refusals rf JOIN articles a ON a.uri = rf.article_uri
         WHERE rf.market_id = :m AND rf.engine = :e AND rf.score >= :lo AND rf.score < 0.5
           AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
           AND LEFT(a.publication_date::text, 10) >= TO_CHAR(NOW() - make_interval(days => :days), 'YYYY-MM-DD')
    """), {"m": int(market_id), "e": ENGINE, "lo": NEAR_MISS_MIN, "days": int(days)}).mappings().all()
    counts = {"near the pass mark": len(rows), "tied to a vendor": 0, "queued": 0}
    for r in rows:
        brand_id = gate.tied_vendor(dict(r))
        if brand_id is None:
            continue
        counts["tied to a vendor"] += 1
        counts["queued"] += flag_near_miss(conn, market_id, r["uri"], r["title"] or "", brand_id,
                                           gate.vendor(brand_id)["name"], r["score"])
    conn.commit()
    return counts


def admit_by_operator(conn, market_id: int, uri: str) -> bool:
    """A person overruled a refusal from the review queue: the article joins
    the market's list with their verdict on its row and the refusal goes.
    False when the market has no such refusal (already admitted, say)."""
    from app.services import market_corpus as mc

    old = conn.execute(text("""
        SELECT rf.score, rf.entered_by, a.title, a.summary, a.topic
          FROM bw_market_refusals rf JOIN articles a ON a.uri = rf.article_uri
         WHERE rf.market_id = :m AND rf.article_uri = :u"""),
        {"m": int(market_id), "u": uri}).mappings().first()
    if old is None:
        return False
    topic = conn.execute(text("""SELECT COALESCE(config->'collection'->>'topic_name', 'Market Monitoring ' || name)
                                   FROM bw_markets WHERE id = :m"""), {"m": int(market_id)}).scalar() or ""
    by_name = old["entered_by"] == "vendor_name"
    verdict = {"accepted": True, "score": old["score"], "threshold": 0.5, "engine": OPERATOR_ENGINE,
               "topic": topic, "entered_by": old["entered_by"],
               "read_at": datetime.now(timezone.utc).isoformat()}
    conn.execute(text("""
        INSERT INTO bw_market_articles
            (market_id, article_uri, matched_terms, title_terms, body_terms, score, method, origin)
        VALUES (:m, :uri, '{}', 1, 0, :score, :method, :origin)
        ON CONFLICT (market_id, article_uri) DO NOTHING"""),
        {"m": int(market_id), "uri": uri, "score": mc.TITLE_WEIGHT,
         "method": mc.NAME_MATCH_CORPUS_METHOD if by_name else
                   (mc.OWNED_DOMAIN_METHOD if old["entered_by"] in ("owned_page", "owned_domain") else "term_match"),
         "origin": "collected" if (topic and old["topic"] == topic) else "corpus"})
    conn.execute(text("""UPDATE bw_market_articles
                            SET review_check = COALESCE(review_check, '{}'::jsonb)
                                || jsonb_build_object('relevance', CAST(:v AS JSONB))
                          WHERE market_id = :m AND article_uri = :uri"""),
                 {"m": int(market_id), "uri": uri, "v": json.dumps(verdict, default=str)})
    conn.execute(text("DELETE FROM bw_market_refusals WHERE market_id = :m AND article_uri = :uri"),
                 {"m": int(market_id), "uri": uri})
    return True
