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

An article collected for the market's own topic was asked at ingest, and the
door goes by that answer: accepted is admitted, rejected is refused. Until
14 Nov 2026 the rejected ones were written to the market all the same (2,382
of the AI SOC market's 13,550 rows). The page hid them, but the event
extraction read them, which is how one Microsoft 365 outage report scored
0.30 kept an "incident" alive on the page after eleven others were refused.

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
    docs/MARKET_ADMISSION_VENDOR_NEWS_SPEC.md)."""
    return {
        "on_market": {
            "type": "noul",
            "instructions": (f"`article` names `vendor`, a company tracked in {about}. "
                             f"`vendor.about` is the company's own description of what it "
                             f"does. Does `article` belong on a news page about that market?"),
            "criteria": {
                "true": ("The article is about the market's subject as described; or it "
                         "reports company news about `vendor` of one of these kinds: a funding round, an "
                         "acquisition or merger, an executive joining or leaving, layoffs "
                         "or a reported hiring drive, a named customer, a security breach of `vendor` "
                         "itself, a rebrand, or a certification or compliance attestation "
                         "that is not only for a product `vendor.about` does not describe "
                         "as serving this market; or it announces a new feature, capability "
                         "or integration of the product that `vendor.about` says `vendor` "
                         "sells for this market, whether or not the article restates what "
                         "the product does"),
                "false": ("The article is about another line of `vendor`'s business, or a "
                          "product that `vendor.about` does not describe as serving this "
                          "market, or an outage or fault of such a product; or it is a "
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
    out = typesafe_client.system_one(state, vendor_questions(about) if vendor else questions(about),
                                     use_case="services.market_admission:ask")
    if not out:
        return None
    verdict = verdict_from_answers(out.get("answers") or {}, model=out.get("model"))
    if verdict:
        verdict["engine"] = ENGINE
    return verdict


def vendor_profiles(conn, market_id: int) -> Dict[int, Dict[str, str]]:
    """``{brand_id: {"name", "about"}}`` for the market's vendors: the name
    the site shows and the vendor's own description (the one the LinkedIn
    post check reads), or ``NO_ABOUT``."""
    from app.services.market_post_relevance import vendor_about

    abouts = vendor_about(conn, market_id)
    rows = conn.execute(text("""
        SELECT b.id, COALESCE(NULLIF(b.display_name, ''), b.name) AS name
          FROM bw_market_brands mb JOIN bw_brands b ON b.id = mb.brand_id
         WHERE mb.market_id = :m
    """), {"m": int(market_id)}).fetchall()
    return {int(bid): {"name": name or "the company", "about": abouts.get(int(bid)) or NO_ABOUT}
            for bid, name in rows}


INGEST_ENGINE = "ingest_decision"


#: The platform's relevance floor. A collection group can set a lower one,
#: and the AI SOC market's news group sits at 0.25: in the two weeks to
#: 14 Nov 2026, 498 of the 708 articles ingest accepted for that topic scored
#: under 0.4, among them a Binance hack, a bank-fraud opinion piece and the
#: Microsoft 365 outage, each at 0.30. An article accepted under a lowered
#: floor is asked the market's own question.
PLATFORM_FLOOR = 0.4


def needs_question(row: Mapping[str, Any], market_topic: str) -> bool:
    """Whether an article has to be asked before it may join the market."""
    if (row.get("bias_source") or "") == "vendor:linkedin":
        return False
    if market_topic and (row.get("topic") or "") == market_topic:
        score = row.get("alignment")
        return isinstance(score, (int, float)) and float(score) < PLATFORM_FLOOR
    return True


def ingest_refused(row: Mapping[str, Any], market_topic: str) -> bool:
    """Collected for this market and turned away by ingest's relevance check.
    A row that does not carry the decision is not judged."""
    return bool(market_topic and (row.get("topic") or "") == market_topic
                and (row.get("bias_source") or "") != "vendor:linkedin"
                and row.get("decided") is False)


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

    def admits(self, row: Mapping[str, Any], entered_by: str,
               vendor: Optional[int] = None) -> bool:
        """True when the article may be written to the market. ``vendor`` is
        the brand id of the tracked vendor the article names or whose site it
        is on."""
        uri = row["uri"]
        self.last = "in"
        if self.on and ingest_refused(row, self.topic):
            self.last = "refused"
            if uri not in self._refused:
                self.counts["ingest_refused"] = self.counts.get("ingest_refused", 0) + 1
                self._refused.add(uri)
                refuse(self.conn, self.market_id, uri, {"engine": INGEST_ENGINE}, entered_by)
            return False
        if not self.on or not needs_question(row, self.topic) or uri in self._held:
            return True
        if uri in self._refused:
            self.counts["already_refused"] += 1
            self.last = "refused"
            return False
        if self.counts["asked"] >= self.ask_limit:
            self.counts["waiting"] += 1
            self.last = "later"
            return False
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
