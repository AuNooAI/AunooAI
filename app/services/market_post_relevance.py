"""The relevance assessment for vendor LinkedIn posts, against the market.

News and the vendors' own web pages reach a market through ingest, which
scores each one against the market's topic and records the verdict. Vendor
LinkedIn posts do not: ``market_collect.land_article`` files them under the
vendor's own Brand Watch topic with ``topic_alignment_score = 1.0``, so no
post was ever asked whether it is about the market. LiteLLM is in the AI
Security market for its gateway's security controls, and its posts on
self-hosted model routing, decision-model support and an agent-log reader all
went to aisecwire.com as product launches (12 Oct 2026).

The question is asked of the post with the vendor in view. The first version
ran ingest's generic topic scorer ("how relevant is this article to the SOC
Automation market?") and that scorer, reading a post with no idea who wrote
it, turned away Exaforce's mobile app for its agentic SOC platform, Cognna's
marketplace inside its Nexus platform and Cotool's SOC integrations at 0.1
to 0.2, while accepting them would have been obvious to anyone who knew what
those companies sell (20 Oct 2026: 32 of 160 launch posts on aisocnews.com
hidden that way over 90 days). So the assessment now gives the Jev decision
model the publisher's own profile text (its LinkedIn "about", else its
Crunchbase description) and the market as the customer-fit check describes
it, and asks whether the post is about the market or about the publisher's
business in it. A post about another line of the publisher's business (Google
on Gemini, Elastic on Elasticsearch indexing, ServiceNow on its service desk)
is still turned away, which is the whole point of the gate. When Jev cannot
be reached the generic scorer answers instead, as before.

The verdict is stored on the post's market row, under
``bw_market_articles.review_check.relevance``. The article row is left alone,
because the post is the vendor's own coverage in Brand Watch whatever the
market thinks of it. The market corpus reader hides a post whose verdict is a
reject; an unread post shows, so an assessment outage cannot empty the page.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

#: Posts assessed per run. The first run on a market works through its
#: backlog a few hundred at a time; after that a run sees the day's posts.
LIMIT = 300

#: Review kinds that are news about the company itself, not about a topic.
#: "Kevin Gandhi has joined Artemis as a security analyst" is not about AI in
#: the SOC and the assessment says so, but a hire, a round, a purchase or a
#: breach at a tracked vendor belongs on its market's page whatever the post
#: is about, and feeds the map. These are neither assessed nor hidden.
COMPANY_KINDS = ("funding", "acquisition", "hiring", "customer")
# "incident" was in this list until 14 Nov 2026. Microsoft's two posts on its
# Microsoft 365 outage were filed as incidents and led the AI SOC page. An
# incident post is now asked like any other; a breach of the vendor itself
# passes (see the question's criteria).
# Customer posts are in the list for a different reason: the customer-fit
# check already asks whether the deal is in the market, and the topic score
# turned away Nova Intelligence's ZEISS and Fresenius customers on panaya.

#: A vendor post is shown when Jev puts it in the market at this probability
#: or above. The same floor as the customer-fit check.
POST_ACCEPT_MIN = 0.5

#: Written into each verdict, so a reading from before the vendor-aware
#: question can be told apart from one after it.
POLICY = "post-2026-10-20"

#: Characters of post text and of profile text sent with the question.
POST_CHARS = 4000
ABOUT_CHARS = 1200


def market_topic(market: Dict[str, Any]) -> Optional[str]:
    cfg = market.get("config") or {}
    if isinstance(cfg, str):
        try:
            cfg = json.loads(cfg)
        except ValueError:
            cfg = {}
    return ((cfg.get("collection") or {}).get("topic_name")) or None


def candidates(conn, market_id: int, *, limit: int = LIMIT,
               redo: bool = False) -> List[Dict[str, Any]]:
    """Reviewed vendor posts the page could show that have no verdict yet,
    each with the vendor that published it."""
    rows = conn.execute(text("""
        SELECT DISTINCT ON (a.uri)
               a.uri, a.title, a.summary, a.news_source,
               b.id AS brand_id, b.display_name AS vendor
          FROM bw_market_articles ma
          JOIN articles a ON a.uri = ma.article_uri
          LEFT JOIN bw_article_categories bac ON bac.article_uri = a.uri
          LEFT JOIN bw_market_brands mb ON mb.brand_id = bac.brand_id
                                       AND mb.market_id = ma.market_id
          LEFT JOIN bw_brands b ON b.id = mb.brand_id
         WHERE ma.market_id = :m
           AND a.bias_source = 'vendor:linkedin'
           AND ma.review_verdict IN ('signal', 'commentary')
           AND LOWER(COALESCE(ma.review_kind, '')) <> ALL(:company)
           AND (:redo OR NOT (COALESCE(ma.review_check, '{}'::jsonb) ? 'relevance'))
         ORDER BY a.uri, b.id NULLS LAST
    """), {"m": market_id, "redo": bool(redo),
           "company": list(COMPANY_KINDS)}).mappings().all()
    out = [dict(r) for r in rows]
    out.sort(key=lambda r: r["uri"])
    if limit and len(out) > int(limit):
        # Newest first, as the page reads them.
        stamps = dict(conn.execute(text("""
            SELECT a.uri, COALESCE(a.publication_date, a.submission_date)
              FROM articles a WHERE a.uri = ANY(:uris)
        """), {"uris": [r["uri"] for r in out]}).fetchall())
        out.sort(key=lambda r: str(stamps.get(r["uri"]) or ""), reverse=True)
        out = out[:int(limit)]
    return out


def vendor_about(conn, market_id: int) -> Dict[int, str]:
    """What each vendor in the market does, in its own words: the newest
    LinkedIn page description, else the Crunchbase description, else the
    brand's description on the site. Keyed by brand id; a vendor with none
    of them is absent."""
    rows = conn.execute(text("""
        SELECT mb.brand_id, b.description AS brand_desc,
               (SELECT s.data->>'description' FROM bw_vendor_snapshots s
                 WHERE s.brand_id = mb.brand_id
                   AND s.source = 'linkedin_company_profile'
                   AND COALESCE(s.data->>'description', '') <> ''
                 ORDER BY s.observed_at DESC LIMIT 1) AS linkedin,
               (SELECT s.data->>'about' FROM bw_vendor_snapshots s
                 WHERE s.brand_id = mb.brand_id
                   AND s.source = 'crunchbase_company'
                   AND COALESCE(s.data->>'about', '') <> ''
                 ORDER BY s.observed_at DESC LIMIT 1) AS crunchbase
          FROM bw_market_brands mb
          JOIN bw_brands b ON b.id = mb.brand_id
         WHERE mb.market_id = :m
    """), {"m": market_id}).mappings().all()
    out: Dict[int, str] = {}
    for r in rows:
        about = pick_about(r["linkedin"], r["crunchbase"], r["brand_desc"])
        if about:
            out[int(r["brand_id"])] = about
    return out


def pick_about(*texts: Optional[str], limit: int = ABOUT_CHARS) -> Optional[str]:
    """The first non-empty description, trimmed to ``limit`` characters."""
    for t in texts:
        s = " ".join((t or "").split())
        if s:
            return s[:limit]
    return None


def market_about(conn, market_id: int) -> str:
    """The market as the customer-fit question names it: its scope text where
    it has one, else its name, phrases and vendors. A site without the
    customer-fit check (abm) gets the name, phrases and vendors."""
    from app.services import market_post_review as mpr

    if hasattr(mpr, "_fit_about"):
        return mpr._fit_about(conn, market_id)
    if hasattr(mpr, "_market_context") and hasattr(mpr, "_market_about"):
        return mpr._market_about(*mpr._market_context(conn, market_id))
    name = conn.execute(text("SELECT name FROM bw_markets WHERE id = :m"),
                        {"m": market_id}).scalar() or "this"
    return f"the {name} market"


def vendor_post_questions(about: str) -> Dict[str, Dict[str, Any]]:
    return {
        "on_market": {
            "type": "noul",
            "instructions": (f"`post` was published by `publisher`, a company tracked in "
                             f"{about}. `publisher.about` is the company's own description "
                             f"of what it does. Does `post` belong on a news page about "
                             f"that market?"),
            "criteria": {
                "true": ("The post is about the market's subject as described, or about "
                         "a product, service, release, feature, integration, partnership, "
                         "event, award or finding of `publisher`'s that does what the "
                         "market description says the market's products do, or about a "
                         "security breach of `publisher` itself"),
                "false": ("The post is about a product, feature or line of `publisher`'s "
                          "business that does not do what the market description says, "
                          "even if the same product has other features that do: a new "
                          "model, provider, platform or integration supported, a cost, "
                          "speed or convenience improvement, or a general capability, "
                          "counts only when the post itself says what it does for the "
                          "market's purpose. Also a general-interest or seasonal message, "
                          "a sponsorship, or an unrelated subject that only shares a word "
                          "with the market"),
            },
        },
    }


def assess_vendor_post(title: str, summary: str, vendor: Optional[str],
                       vendor_about_text: Optional[str], about: str) -> Optional[Dict[str, Any]]:
    """Ask Jev whether the post belongs on the market's page, with the
    publisher's own profile in view. Returns the verdict or ``None`` when
    Jev is not configured or did not answer."""
    from app.services import typesafe_client

    if not typesafe_client.is_configured():
        return None
    body = " ".join(((title or "") + "\n" + (summary or "")).split())
    if not body.strip():
        return None
    state = {
        "post": body[:POST_CHARS],
        "publisher": {"name": vendor or "the company",
                      "about": (vendor_about_text or "not on record")[:ABOUT_CHARS]},
    }
    out = typesafe_client.system_one(
        state, vendor_post_questions(about),
        use_case="services.market_post_relevance:assess_vendor_post")
    if not out:
        return None
    return verdict_from_answers(out.get("answers") or {}, model=out.get("model"))


def verdict_from_answers(answers: Dict[str, Any], *, model: Optional[str] = None,
                         floor: float = POST_ACCEPT_MIN) -> Optional[Dict[str, Any]]:
    """The stored verdict from Jev's answers, or ``None`` when the answer
    that decides is missing or out of range."""
    try:
        on_market = float((answers.get("on_market") or {})["noul"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (0.0 <= on_market <= 1.0):
        return None
    return {
        "accepted": on_market >= floor,
        "score": round(on_market, 3),
        "threshold": floor,
        "engine": "jev_vendor_post",
        "scores": {"on_market": round(on_market, 3)},
        "model": model,
    }


def assess(conn, market: Dict[str, Any], *, limit: int = LIMIT,
           redo: bool = False) -> Dict[str, Any]:
    """Assess each unread post and store the verdict. Synchronous (the
    scorers are), so the scheduler runs it in a thread."""
    topic = market_topic(market)
    if not topic:
        return {"skipped": "market has no collection topic"}
    cfg = market.get("config") or {}
    if isinstance(cfg, str):
        cfg = json.loads(cfg or "{}")
    # A market can opt out (config.post_relevance = false). Oviva's market
    # topic is the brand name with no scope text, so the score turned away
    # Oviva's own posts and Weight Watchers on GLP-1 cover (12 Oct 2026).
    if cfg.get("post_relevance") is False:
        return {"skipped": "post_relevance off for this market"}
    posts = candidates(conn, market["id"], limit=limit, redo=redo)
    conn.commit()
    result = {"topic": topic, "candidates": len(posts), "accepted": 0,
              "rejected": 0, "unavailable": 0, "fallback": 0}
    if not posts:
        return result

    about = market_about(conn, market["id"])
    abouts = vendor_about(conn, market["id"])
    generic = _GenericScorer(topic, cfg)
    for post in posts:
        verdict = assess_vendor_post(post["title"] or "", post["summary"] or "",
                                     post.get("vendor"),
                                     abouts.get(int(post["brand_id"])) if post.get("brand_id") else None,
                                     about)
        if verdict is None:
            verdict = generic.score(post)
            if verdict is None:
                # Left unread: the next run asks again.
                result["unavailable"] += 1
                continue
            result["fallback"] += 1
        verdict.update({"policy": POLICY, "topic": topic,
                        "publisher": post.get("vendor"),
                        "read_at": datetime.now(timezone.utc).isoformat()})
        result["accepted" if verdict["accepted"] else "rejected"] += 1
        store_verdict(conn, market["id"], post["uri"], verdict)
        conn.commit()
    return result


def store_verdict(conn, market_id: int, uri: str, verdict: Dict[str, Any]) -> None:
    conn.execute(text("""
        UPDATE bw_market_articles
           SET review_check = COALESCE(review_check, '{}'::jsonb)
                              || jsonb_build_object('relevance', CAST(:v AS JSONB))
         WHERE market_id = :m AND article_uri = :uri
    """), {"m": market_id, "uri": uri, "v": json.dumps(verdict, default=str)})


class _GenericScorer:
    """Ingest's topic scorer, the answer of last resort when Jev is not
    there. Built on first use, because loading the relevance models is not
    free and most runs never need it."""

    def __init__(self, topic: str, cfg: Dict[str, Any]):
        self.topic = topic
        self.keywords = list(cfg.get("collection_terms") or [])
        self._svc = None
        self._threshold = None
        self._takes_threshold = False

    def _load(self):
        import inspect

        from app.database import get_database_instance
        from app.services import automated_ingest_service as ais

        self._ais = ais
        self._svc = ais.AutomatedIngestService(get_database_instance())
        self._threshold = self._svc.get_relevance_threshold(self.topic)
        # Sites from before the ingest fix score without a threshold and
        # record no decision; there the decision is the one the site's
        # readers apply.
        self._takes_threshold = ("threshold" in
                                 inspect.signature(self._svc.score_article_relevance).parameters)

    def score(self, post: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        try:
            from app.services.hybrid_relevance_service import RelevanceUnavailableError
        except ImportError:  # a site from before the ingest fix (oviva, panaya, sunstar)
            class RelevanceUnavailableError(Exception):
                pass
        try:
            if self._svc is None:
                self._load()
            article = {"uri": post["uri"], "title": post["title"] or "",
                       "summary": post["summary"] or "", "news_source": post["news_source"]}
            scored = (self._svc.score_article_relevance(article, self.topic, self.keywords,
                                                        threshold=self._threshold)
                      if self._takes_threshold else
                      self._svc.score_article_relevance(article, self.topic, self.keywords))
        except RelevanceUnavailableError as exc:
            logger.warning("post relevance unavailable for %s: %s", post["uri"], exc)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("post relevance scorer failed for %s: %s", post["uri"], exc)
            return None
        evidence = _evidence(self._ais, scored, self._threshold)
        return {
            "accepted": bool(evidence["relevance_accepted_applied"]),
            "score": scored.get("topic_alignment_score"),
            "threshold": evidence["relevance_threshold_applied"],
            "engine": evidence["relevance_decision_engine"],
            "scores": evidence["relevance_engine_scores"],
        }


def _evidence(ais, scored: Dict[str, Any], threshold: float) -> Dict[str, Any]:
    """The decision as ingest records it, or the same fields worked out the
    way ``relevance_evidence`` does on a site that predates it."""
    if hasattr(ais, "relevance_evidence"):
        return ais.relevance_evidence(scored, threshold)
    try:
        from app.services.article_visibility import RELEVANCE_FLOOR
    except ImportError:
        RELEVANCE_FLOOR = 0.4
    floor = max(float(threshold or 0.0), float(RELEVANCE_FLOOR))
    score = float(scored.get("relevance_score") or scored.get("topic_alignment_score") or 0.0)
    accepted_by = scored.get("_accepted_by")
    return {
        "relevance_threshold_applied": floor,
        "relevance_accepted_applied": bool(accepted_by) or score >= floor,
        "relevance_decision_engine": str(accepted_by or scored.get("_hybrid_method") or "unknown")[:48],
        "relevance_engine_scores": scored.get("_engine_scores") or {},
        "relevance_policy_version": "pre-ingest-fix",
    }


def passes(check: Optional[Dict[str, Any]], kind: Optional[str] = None) -> bool:
    """Whether the post may be shown: company news, unread, or accepted."""
    if (kind or "").lower() in COMPANY_KINDS:
        return True
    reading = (check or {}).get("relevance") if isinstance(check, dict) else None
    if not isinstance(reading, dict):
        return True
    return bool(reading.get("accepted"))


#: The same rule as SQL, for ``bw_market_articles`` aliased ``ma``.
PASSES_SQL = ("(LOWER(COALESCE(ma.review_kind, '')) IN ("
              + ", ".join(f"'{k}'" for k in COMPANY_KINDS) + ")"
              " OR COALESCE(ma.review_check->'relevance'->>'accepted', 'true') <> 'false')")
