"""Reading vendor posts once and deciding whether they carry anything.

A market monitor cannot use vendor LinkedIn posts wholesale and cannot throw
them away either. There are 562 of them against 122 news articles, so used
wholesale they bury everything; and most are conference-booth notices. But
vendors announce launches, raises, customer wins and senior hires on LinkedIn
first and often nowhere else, so discarding the channel loses real events.

No keyword rule separates the two. These two posts are the same shape:

    Dropzone AI is a 2025 IA40 winner, two years in a row.
    If you're at the Gartner Summit today, come meet the team at booth 4141.

So each post is read once by a model and given a verdict, and the verdict is
stored on its ``bw_market_articles`` row. Reviewed once, not per query — the
judgement does not change and re-asking would be paying twice for the same
answer.

Three verdicts:

    signal     — a fact about the company or the market. A launch, a raise, a
                 customer, a partnership, an award, a hire, a finding.
    commentary — substantive analysis of the market with no new fact in it.
                 Worth reading, not worth reporting as a change.
    noise      — conference presence, generic recruiting, content-free hype.
"""

import asyncio
import html
import json
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import text

logger = logging.getLogger(__name__)

VERDICTS = ("signal", "commentary", "noise")

CUSTOMER_SPEAKERS = ("customer", "vendor")
CUSTOMER_STAGES = ("in_use", "evaluation", "case_study", "existing", "unclear")


def _customer_of(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The customer object from one verdict, normalised, or None.

    Only for kind "customer". A missing or malformed object is None rather
    than a guess, so the report falls back to its own reading of the text.
    """
    if (str(item.get("kind") or "")).strip().lower() != "customer":
        return None
    raw = item.get("customer")
    if not isinstance(raw, dict):
        return None
    name = raw.get("name")
    name = (str(name).strip()[:120] or None) if name not in (None, "", "null") else None
    speaker = str(raw.get("speaker") or "vendor").strip().lower()
    stage = str(raw.get("stage") or "unclear").strip().lower()
    if speaker not in CUSTOMER_SPEAKERS:
        speaker = "vendor"
    # Nobody unnamed can be quoted: "the customer's own words" needs a
    # customer. A model that marks an anonymous account as the customer
    # speaking is contradicting itself, and the vendor is the one talking.
    if name is None:
        speaker = "vendor"
    return {
        "name": name,
        "speaker": speaker,
        "stage": stage if stage in CUSTOMER_STAGES else "unclear",
    }

# Posts per model call. Small enough that one bad post cannot cost a whole
# batch, large enough that the instructions are not re-sent per post. Reasoning
# models silently truncate long batched JSON, so this stays well short of any
# output ceiling.
DEFAULT_BATCH = 20

# Body text sent per post. A LinkedIn post's point is in its first lines, but
# the review now writes a summary too, and at 600 characters Intezer's list of
# four launches was cut after two and the model supplied the rest.
SUMMARY_CHARS = 1200
#: The post or article itself, when we hold it (raw_articles). The stored
#: summary is the first 1,000 characters of a LinkedIn post, or one sentence
#: the analysis step wrote about a web article: 92% of vendor-website items
#: in the AI SOC market gave this review under 300 characters to read. Tried
#: on 80 such items (17 Nov 2026), drafts written from the summary were
#: disputed against the article 33% of the time; written from the article, 12%.
FULL_TEXT_CHARS = 6000
# A blog article states its news further down, after an opening paragraph
# that sets the scene.
BLOG_SUMMARY_CHARS = 1500

PROMPT = """You are screening posts and blog articles published by vendors in the {market} market.

For each post decide what it is:

- "signal": states a fact about the company or the market. A product launch or
  capability, a funding round, a named customer or design win, a partnership,
  an acquisition, an award, a senior hire, headcount or office news, a research
  finding, a published benchmark, or an incident at the company (a data breach,
  outage, lawsuit, regulator action or product recall).
- "commentary": substantive analysis or argument about the market with no new
  fact about the company in it. Worth reading for context.
- "noise": conference or booth presence, "come see us", generic recruiting,
  reposts with no added content, congratulations, motivational content, or
  hype with nothing specific behind it.

Also give a kind: launch, funding, customer, partnership, acquisition, award, listing,
hiring, research, incident, opinion, event, other.

A post whose author is shown as @handle is by a person we follow — an analyst
or practitioner, not a vendor. For them a substantive argument or observation
about the market is "commentary" and worth keeping; a reply with no substance,
a joke, or a post about something else entirely is "noise".

These are noise, not signal, however senior the people in them:
- a speaking slot, panel appearance, webinar, podcast or conference visit
- an office visit by an official, a customer or an investor
- an employee spotlight, team profile or "meet the team" post
- an executive being quoted in someone else's article
- a company anniversary, culture post or award shortlisting (nominated or
  shortlisted, with no result yet)

Recognition that has been given is signal, kind "award": the company or one of
its people wins an award, is named to a list or ranking (Fortune Cyber 60,
LinkedIn Top Startups), or is named by an analyst firm (a Gartner Hype Cycle or
sample-vendor mention, an IDC MarketScape, a Frost Radar, a Forrester Wave).

The company publishing its own research is signal, kind "research": a study, a
survey, a benchmark, a threat report, a vulnerability analysis or detection
guidance with specific findings. It is signal even though the findings are
about a threat or the market and not about the company. Commenting on someone
else's research, or arguing a point with no findings of its own, is commentary.

If you give kind "event" or "opinion", the verdict cannot be "signal".

Being accepted into another company's programme (a partner programme, an
accelerator, a verification or early-access scheme, a marketplace listing) is
kind "listing", not "partnership" and not "award". An award is recognition: a
prize, a ranking, an analyst mention or a certification by itself.
When a regulatory approval expressly opens access to a named product for a new
market or customer class, classify the availability change as "launch". Do not
infer availability from a certification alone. A partnership is two named companies agreeing
to work together on a product, an integration or a resale. Sponsoring a sports
team, a charity, an event or a community is kind "other", not "partnership",
whatever the post calls it.

A hire is signal only when the post says someone has joined or been appointed.
A customer is signal only when the customer is named or the deal is described.
A launch is signal only when the post announces that a specific, named product
or capability is now available, shipped or released, and kind "launch" is only
for that. An advertising or marketing campaign is kind "other", not "launch". A post that argues a point, explains what the product does in general,
comments on a threat, breach or vulnerability, marks an anniversary, or points
to a webinar, podcast, interview, playbook or newsletter is not a launch: its
kind is "opinion" (or "research" for a finding, "event" for the webinar).
Naming the product is not enough — the post has to say something new has shipped
or is now available. A post that reports on a quarter, a month or a year and
lists the named products or features the company released in it is a signal of
kind "launch", even when it leads with a revenue or growth milestone. Approval
that expressly opens access to a named product for a new market or customer
class counts as availability. A certification by itself does not establish
availability. Financial results, dividends, books, courses and training
programmes are not launches. When in doubt between "launch" and "opinion", choose
"opinion".

For kind "customer" only, also give a "customer" object (the kind stays
"customer"; the values below are not kinds):
- "name": the organisation named as the customer, exactly as written, or null
  when no organisation is named. A description is not a name: "a Fortune 500
  retailer", "one of our customers", "three banks" and "multiple federal
  agencies" are all null. A pronoun is not a name: "they", "the team", "this
  company" are null. A person's name is not an organisation. The vendor itself,
  its own products and platforms, a partner or reseller delivering the deal,
  and a company that co-wrote or published the case study, are not the
  customer.
- "speaker": "customer" when a named person from the customer is quoted or
  presented speaking about it; otherwise "vendor".
- "stage": "case_study" when the source is a published account of a specific
  customer's actual deployment, with concrete workflow or results, or when
  the post names or links to such a published study. Use this stage for the
  study itself even if it reports the product in use. The customer may be
  anonymous. A hypothetical example or general claim about customers does not
  qualify. Otherwise use "in_use" when the customer is running it; "evaluation"
  for a pilot or evaluation; "existing" for a business review or visit with
  a customer already using it; and "unclear" when the stage is unclear.

Judge only what the text actually says. A post that gestures at a big claim
without stating anything specific is noise, however important it sounds. Being
written by a vendor does not by itself make a post noise, and a post being
enthusiastic does not make it signal. When a post is on the line between
signal and commentary or between commentary and noise, choose the lower one.

For every "signal", also write the item as a reader of a market news page
should see it. Use only what the post states. Write in the third person, in
our words, not the vendor's: no "we", "our", "us", "excited", "proud",
"thrilled", no hashtags, no emoji, no claim the post does not make.
- "headline": one line of at most 14 words, "<Company> <did what> <with whom or
  what>", naming the product, customer, partner, investor or amount the post
  names. "Legion Security joins OpenAI's Daybreak Blue programme for approved
  defenders", not "We're proud to share that we have been accepted".
  When one post announces several things, the headline is about the products
  or features it releases and names them as the post lists them; anything else
  it announces (a partner programme, a milestone) goes in the summary.
- "summary": one sentence of at most 30 words adding what the headline leaves
  out and the post states about the same development: a figure, a date, who is
  involved, what it does. Never a different fact from elsewhere in the post
  (an acquisition's summary is about the acquisition, not an analyst report the
  post also mentions). When the post lists items, name them as the post does.
  null when the post says nothing more about the development.
For "commentary" and "noise", headline and summary are null.

Reply with a JSON array, one object per post, in the same order, no prose:
[{{"n": 1, "verdict": "signal", "kind": "launch", "reason": "<12 words or fewer>",
   "headline": "Torq launches Auto Triage, which keeps context across alerts",
   "summary": "The agent carries what it learned from earlier alerts into new investigations."}},
 {{"n": 2, "verdict": "signal", "kind": "customer", "reason": "<12 words or fewer>",
   "headline": "Virgin Money runs Legion Security in its SOC",
   "summary": null,
   "customer": {{"name": "Virgin Money", "speaker": "customer", "stage": "in_use"}}}},
 {{"n": 3, "verdict": "noise", "kind": "event", "reason": "<12 words or fewer>",
   "headline": null, "summary": null}}]

Posts:
{posts}"""


# ---------------------------------------------------------------------------
# Earned coverage — the same question asked of somebody else's reporting
# ---------------------------------------------------------------------------
#
# The vendor review above reads posts we already know the author of: the row
# carries ``bias_source = 'vendor:linkedin'``, so the subject is settled before
# the model is asked anything. Trade press is not like that. An article lands
# in the corpus because it matched a market phrase — "security operations",
# "AI SOC" — and those say nothing about which company it concerns. Of 249
# earned-press articles in the AI-SOC corpus, 30 had a company attached.
#
# So this pass asks two questions where the vendor pass asks one: *who is this
# about*, and *what happened*. The first is the one that kept the ``coverage``
# extractor switched off, because no deterministic rule separates an article
# about a company from an article that mentions it in a list.
#
# A cheap term scan narrows the batch before the model sees it, so we are not
# paying to read articles that name no vendor at all. The scan proposes; it
# never decides.

#: Candidate vendors shown per article. Enough for a roundup that names
#: several, small enough that the prompt stays cheap.
EARNED_MAX_CANDIDATES = 8

EARNED_PROMPT = """Below are news articles from the trade press, each followed by the
companies in the {market} market whose name appears in it.

For each article decide two things.

First, which company the article is *about* — the one whose news it reports.
Give its name exactly as listed under that article, or null. These are null:

- a roundup, listicle or "top N vendors" piece that names several companies
  and reports news about none of them
- an article about something else that cites the company as an example, quotes
  its staff as commentators, or lists it among competitors
- a market-size, forecast or industry-trend piece
- an article about a different company that merely mentions this one

Name a company only when something happened to *that* company and the article
reports it. When two companies share the news — an acquisition, a partnership —
name the one the headline leads with.

Second, what kind of development it reports: launch, funding, customer,
partnership, acquisition, award, listing, hiring, research, incident, opinion,
event, other. "listing" is the company or its product being listed on another
company's marketplace or accepted into another organisation's programme or
ecosystem. "incident" is something adverse that happened to the company: a data
breach or cyberattack, an outage, a lawsuit, a regulator's fine or
investigation, a product recall, or a security flaw disclosed in the company's
own product (a CVE or advisory for it). A flaw the company found in someone
else's product is "research". A "launch" is a product, feature or capability
now available, including a named product that an approval expressly opens to a
new market or customer class; an advertising or marketing campaign is "other" (Adweek on
Noom's "Lose for Keeps" ad is not a launch).

Being named, ranked or recognised by an analyst firm or an awards body (a
quadrant, a radar, a "sample vendor" or "leader" listing, an award won) is kind
"award", and it is a development at the company that was recognised.

Then a verdict:
- "signal": the article reports a specific development at the named company.
- "commentary": substantive analysis of the market, or of the company, with no
  new development in it.
- "noise": a passing mention, a jobs roundup, a press-release rewrite with
  nothing specific in it, or an article about something else entirely.

If "company" is null the verdict cannot be "signal". If you give kind "event"
or "opinion" the verdict cannot be "signal".

"reason" is a short phrase naming what happened, and it must name the thing:
"$33M Series A led by Accel", "acquires Wirespeed", "launches Torq Auto Triage".
Not "funding announced" — the name is what makes it checkable.

Reply with a JSON array, one object per article, in the same order, no prose:
[{{"n": 1, "company": "Torq", "kind": "funding", "verdict": "signal",
  "reason": "$33M Series A led by Accel"}},
 {{"n": 2, "company": null, "kind": "other", "verdict": "noise",
  "reason": "vendor roundup, no news"}}]

Articles:
{posts}"""


def _model() -> str:
    """The model to review with.

    Screening is a cheap, high-volume, low-stakes judgement, so it follows the
    same setting the article analysis step uses rather than reaching for a
    bigger one.
    """
    return (os.getenv("MARKET_POST_REVIEW_MODEL")
            or os.getenv("KEYWORD_MONITOR_DEFAULT_MODEL")
            or "bedrock-kimi-k2-5")


_ARTICLE_HOST_SQL = ("lower(regexp_replace(split_part(split_part(a.uri, '://', 2), '/', 1), "
                     "'^www[.]', ''))")
_PUBLISHER_ORDER_SQL = f"""
    CASE
      WHEN a.bias_source LIKE 'owned:%' AND EXISTS (
          SELECT 1 FROM bw_vendor_identifiers vi
           WHERE vi.brand_id = b.id AND vi.kind = 'domain'
             AND vi.valid_to IS NULL
             AND ({_ARTICLE_HOST_SQL} = vi.normalized_value
                  OR {_ARTICLE_HOST_SQL} LIKE '%.' || vi.normalized_value)
      ) THEN 0
      WHEN a.bias_source LIKE 'owned:%' AND bac.classification_method = 'owned_domain' THEN 1
      ELSE 2
    END,
    b.id
"""


def candidates(conn, market_id: int, *, limit: int = 200,
                days: Optional[int] = None,
                redo: bool = False,
                kinds: Optional[List[str]] = None,
                force: bool = False,
                uris: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Vendor posts for this market's vendors that have not been read yet.

    ``uris`` narrows the read to those articles, for reading one article now
    (an editor's Accept in the review queue) instead of at the nightly pass.

    Selected from ``bw_article_categories`` rather than from the article's
    topic, because a post's topic is its own vendor's Brand Watch lane and
    those are not scoped to a market.

    ``kinds`` narrows a ``redo`` to posts already given one of those kinds,
    for re-reading one kind after its prompt gained a field.
    """
    # A reshare is not the vendor's claim, so classifying it as the vendor's
    # signal or noise is a category error — and it spends a model call to make
    # one.
    from app.services.market_corpus import own_voice_sql

    # The vendor's LinkedIn posts and its own website's articles. Until 25 Sep
    # 2026 only the first: 3 of about 330 blog posts had ever been read, so an
    # announcement made on a vendor's blog never became a development.
    # And its releases on a wire service (GlobeNewswire, BusinessWire…): the
    # vendor's own words, but never read here, so Intezer's UK channel
    # partnership (28 Sep 2026) had no checked headline and stayed off the page.
    from app.services.report_corpus import wire_sources

    host_sql = ("lower(regexp_replace(split_part(split_part(a.uri, '://', 2), '/', 1), "
                "'^www\\.', ''))")
    wire_sql = (f"(a.bias_source IS NULL AND ({host_sql} = ANY(:wires) "
                "OR lower(a.news_source) = ANY(:wires)))")
    where = [f"(a.bias_source = 'vendor:linkedin' OR a.bias_source LIKE 'owned:%' OR {wire_sql})",
             own_voice_sql("a"),
             # A page on the vendor's site or a wire release is read only once
             # the market holds it. The door (market_admission) decides that,
             # and this review used to write a row for any such article linked
             # to a vendor, held or not: the night after the door went in it
             # put back 491 articles the AI SOC market had refused, 400 of
             # them as signal or commentary (999 on ctem, 190 on aisecurity).
             # A LinkedIn post is not the door's: it joins the market here.
             "(a.bias_source = 'vendor:linkedin' OR ma.article_uri IS NOT NULL)",
             # A vendor that is one product of a larger company, registered
             # with the parent's LinkedIn page (the identifier's provenance
             # says ``parent_page``): only the parent's posts that name the
             # product are the vendor's. FortiRecon is registered with
             # Fortinet's page, and Fortinet's earnings and switch launches
             # were read as FortiRecon's (18 Nov 2026).
             """(COALESCE(a.bias_source, '') <> 'vendor:linkedin'
                 OR NOT EXISTS (SELECT 1 FROM bw_vendor_identifiers pi
                                 WHERE pi.brand_id = bac.brand_id
                                   AND pi.kind = 'linkedin_company_url'
                                   AND pi.valid_to IS NULL
                                   AND pi.provenance->>'parent_page' = 'true')
                 OR EXISTS (SELECT 1 FROM bw_entity_query_terms pt
                             WHERE pt.brand_id = bac.brand_id AND pt.enabled
                               AND (a.title ILIKE '%' || pt.term || '%'
                                    OR a.summary ILIKE '%' || pt.term || '%')))"""]
    params: Dict[str, Any] = {"m": market_id, "lim": int(limit),
                              "wires": sorted(wire_sources())}
    if not redo:
        # A wire release the press review already judged still needs this
        # review's checked writing; it has a verdict but no check.
        where.append("(ma.review_verdict IS NULL OR ma.article_uri IS NULL "
                     "OR (ma.review_verdict = 'commentary' "
                     "AND ma.review_check->>'retryable' = 'true') "
                     f"OR ({wire_sql} AND NOT COALESCE(ma.review_check ? 'kind', false)))")
    elif not force:
        # A reading Jev has checked is kept. Each bulk re-read of the 30
        # days turned up new answers on borderline posts, because the
        # models vary between runs; a prompt change is tried on the
        # regression set, and only force=True re-reads checked posts.
        where.append("NOT COALESCE(ma.review_check ? 'kind', false)")
    if kinds:
        where.append("LOWER(ma.review_kind) = ANY(:kinds)")
        params["kinds"] = [k.lower() for k in kinds]
    if uris:
        where.append("a.uri = ANY(:uris)")
        params["uris"] = list(uris)
    if days:
        from datetime import timedelta

        where.append("COALESCE(a.publication_date, a.submission_date) >= :since")
        params["since"] = (datetime.now(timezone.utc)
                           - timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%S")

    rows = conn.execute(text(f"""
        WITH owned_voice AS (
        SELECT DISTINCT ON (a.uri)
               a.uri, a.title, a.summary, b.display_name AS vendor,
               a.bias_source, r.raw_markdown AS full_text,
               COALESCE(a.publication_date, a.submission_date) AS published,
               a.submission_date AS collected
        FROM articles a
        LEFT JOIN raw_articles r ON r.uri = a.uri
        JOIN bw_article_categories bac ON bac.article_uri = a.uri
        JOIN bw_market_brands mb ON mb.brand_id = bac.brand_id
                                 AND mb.market_id = :m
        JOIN bw_brands b ON b.id = bac.brand_id
        LEFT JOIN bw_market_articles ma ON ma.article_uri = a.uri
                                        AND ma.market_id = :m
        WHERE {' AND '.join(where)}
        ORDER BY a.uri, {_PUBLISHER_ORDER_SQL}
        )
        SELECT uri, title, summary, vendor, bias_source, full_text, published
          FROM owned_voice ORDER BY collected DESC NULLS LAST, published DESC NULLS LAST, uri
        LIMIT :lim
    """), params).mappings().all()
    out = [dict(r) for r in rows]
    if not redo and not kinds and not uris:
        out += followed_candidates(conn, market_id, limit=max(0, limit - len(out)), days=days)
    return out


def followed_candidates(conn, market_id: int, *, limit: int = 200,
                        days: Optional[int] = None) -> List[Dict[str, Any]]:
    """Posts by followed accounts that matched no market phrase and wait for
    the judge (``market_follow`` lands them under the market's topic with
    ``social_meta.pending_review``). Shown to the model as ``@handle``."""
    if limit <= 0:
        return []
    topic = conn.execute(text(
        "SELECT config->'collection'->>'topic_name' FROM bw_markets WHERE id = :m"),
        {"m": market_id}).scalar()
    if not topic:
        return []
    where = ["a.topic = :topic", "a.social_meta->>'pending_review' = 'true'",
             "a.social_meta->>'followed' = 'true'",
             "NOT EXISTS (SELECT 1 FROM bw_market_articles ma"
             "             WHERE ma.article_uri = a.uri AND ma.market_id = :m"
             "               AND NOT (ma.review_verdict = 'commentary'"
             "                   AND COALESCE(ma.review_check->>'retryable', 'false') = 'true'))"]
    params: Dict[str, Any] = {"m": market_id, "topic": topic, "lim": int(limit)}
    if days:
        from datetime import timedelta

        where.append("COALESCE(a.publication_date, a.submission_date) >= :since")
        params["since"] = (datetime.now(timezone.utc)
                           - timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%S")
    rows = conn.execute(text(f"""
        SELECT a.uri, a.title, a.summary,
               '@' || (a.social_meta->>'author') AS vendor,
               COALESCE(a.publication_date, a.submission_date) AS published
        FROM articles a
        WHERE {' AND '.join(where)}
        ORDER BY COALESCE(a.publication_date, a.submission_date) DESC
        LIMIT :lim
    """), params).mappings().all()
    return [{**dict(r), "followed": True} for r in rows]


_PAGE_CHROME = re.compile(
    r"cookie|consent|privacy policy|accept all|skip to (main )?content|request a demo|"
    r"schedule a .{0,20}demo|share (on|this|via)|subscribe|sign up|all rights reserved|"
    r"no items found|on this page|min read", re.I)


_SCRAPE_ERROR = re.compile(r"\s*(Error scraping article:|Failed to fetch article content)", re.I)


def _clean_full_text(raw: str, title: str) -> str:
    """A stored page as the article's own prose.

    A stored page carries the site around the article: menus, a cookie
    notice, a demo form with every country in a dropdown. BlinkOps's
    PHP2Shell article began 6,000 characters in, after such a form, and read
    from the top it was judged noise. Kept: paragraphs that read as
    sentences. Dropped: image tags, link addresses, headings-only lines,
    lists of names with no sentence in them, and notice text.
    """
    # The scraper stores its failure where the page would go: 1,270 stored
    # "pages" on the AI SOC site are "Error scraping article: ..." (17 Nov
    # 2026), and the reader took one for the article ("content unavailable").
    if _SCRAPE_ERROR.match(raw or ""):
        return ""
    body = html.unescape(raw or "")
    body = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", body)
    body = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", body)
    kept: List[str] = []
    for para in re.split(r"\n\s*\n|\n(?=#)", body):
        para = re.sub(r"\s+", " ", para).strip()
        words = para.split()
        if not words:
            continue
        heading = para.startswith("#")
        sentence = len(words) >= 8 and bool(re.search(r"[.!?:]( |$)", para))
        # A dropdown or a tag cloud: long, and no sentence ends inside it.
        if len(words) >= 40 and len(re.findall(r"[.!?] ", para)) * 60 < len(words):
            continue
        if not heading and not sentence:
            continue
        if _PAGE_CHROME.search(para) and len(words) < 60:
            continue
        kept.append(para.lstrip("# ").strip() if heading else para)
    text_value = " ".join(kept)
    head = re.sub(r"\s+", " ", html.unescape(title or "")).strip()[:60].lower()
    at = text_value.lower().find(head) if len(head) >= 15 else -1
    return text_value[at:] if at > 0 else text_value


#: Less cleaned text than this is a page we could not read (a cookie wall, a
#: form): the stored summary is used instead.
MIN_FULL_TEXT_CHARS = 400


def source_body(post: Dict[str, Any]) -> str:
    """The text one post is read from, by the writer, the checks and the
    corrector alike: the whole post or article when we hold it, otherwise
    the stored summary."""
    # Feed summaries arrive HTML-escaped ("&#8211;").
    summary = re.sub(r"\s+", " ", html.unescape(post.get("summary") or "")).strip()
    full = _clean_full_text(post.get("full_text") or "", post.get("title") or "")
    usable = len(full) >= MIN_FULL_TEXT_CHARS and len(full) > len(summary)
    return (full if usable else summary)[:FULL_TEXT_CHARS]


def _as_list(parsed: Dict[str, Any], key: str) -> List[Any]:
    """The items in a reply that came back as an object instead of a list.

    Asked about one post, a model often answers with the one object and no
    list around it. Read as "no items", that answer was thrown away: on 23 Nov
    2026 the corrector lost 7 and 11 of 40 one-post answers this way. An
    object that is itself an item (it carries a verdict or a number) is a
    list of one, and its number is 1 when the model left it out.
    """
    items = parsed.get("results") or parsed.get(key)
    if items:
        return items
    if parsed.get("verdict") is not None or parsed.get("n") is not None:
        return [{**parsed, "n": parsed.get("n") or 1}]
    return []


def _render(posts: List[Dict[str, Any]]) -> str:
    lines = []
    for i, post in enumerate(posts, 1):
        blog = (post.get("bias_source") or "").startswith("owned:")
        source = f"{post.get('vendor')}, blog" if blog else post.get("vendor")
        lines.append(f"{i}. [{source}] {post.get('title') or ''}\n"
                     f"   {source_body(post)}")
    return "\n".join(lines)


async def _judge(market_name: str, posts: List[Dict[str, Any]],
                 model: str) -> List[Dict[str, Any]]:
    """One model call over one batch. Returns verdicts aligned to ``posts``."""
    import litellm

    from app.ai_models import extract_json_response, resolve_litellm_call_params

    prompt = PROMPT.format(market=market_name, posts=_render(posts))
    response = await litellm.acompletion(
        **resolve_litellm_call_params(model),
        messages=[{"role": "user", "content": prompt}],
        max_tokens=min(8192, 320 * len(posts) + 400),
        # The same post must get the same reading. Sampled, a borderline post
        # (Intezer's Q2 milestone listing four launches) was signal on one
        # read and commentary on the next.
        temperature=0,
    )
    raw = (response.choices[0].message.content or "").strip()
    parsed = extract_json_response(raw)
    if isinstance(parsed, dict):
        parsed = _as_list(parsed, "posts")
    if not isinstance(parsed, list):
        raise ValueError(f"model returned {type(parsed).__name__}, not a list")

    # Match on the index the model echoes back, not on position. A model that
    # drops one post from a batch would otherwise shift every verdict after it
    # onto the wrong article, which is silent and unrecoverable.
    by_index: Dict[int, Dict[str, Any]] = {}
    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get("n"))
        except (TypeError, ValueError):
            continue
        if 1 <= n <= len(posts):
            by_index[n] = item

    out = []
    for i, post in enumerate(posts, 1):
        item = by_index.get(i)
        if not item:
            continue
        verdict = str(item.get("verdict") or "").strip().lower()
        if verdict not in VERDICTS:
            continue
        kind = (str(item.get("kind") or "other").strip().lower())[:24]
        # The prompt says an event or an opinion cannot be signal. Models
        # agree and then do it anyway, so the rule is enforced here as well —
        # a contradiction between the two fields is resolved against the
        # stronger claim.
        if kind in ("event", "opinion") and verdict == "signal":
            verdict = "commentary" if kind == "opinion" else "noise"
        out.append({
            "uri": post["uri"],
            "verdict": verdict,
            "kind": kind,
            "reason": (str(item.get("reason") or "").strip())[:400],
            "customer": _customer_of({**item, "kind": kind}),
            "headline": _written(item.get("headline"), 200) if verdict == "signal" else None,
            "summary": _written(item.get("summary"), 400) if verdict == "signal" else None,
            "followed": bool(post.get("followed")),
            "source_text": f"{post.get('title') or ''}\n{source_body(post)}",
            "vendor": post.get("vendor"),
        })
    return out


_JUDGE_CONCURRENCY = 4


async def judge_each(market_name: str, posts: List[Dict[str, Any]],
                     model: str) -> Tuple[List[Dict[str, Any]], int]:
    """Read each post in a call of its own. Returns the readings and the
    number of posts whose call failed.

    Twenty posts used to share one call. Tried on 150 stored developments
    with the full text (17 Nov 2026): read twenty at a time the model kept
    110 as developments, read one at a time 127, with the same share of
    drafts disputed. Posts sharing a call crowd each other out.
    """
    gate = asyncio.Semaphore(_JUDGE_CONCURRENCY)

    async def read(post: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        async with gate:
            try:
                return await _judge(market_name, [post], model)
            except Exception as exc:  # noqa: BLE001 — one bad post is not a failed run
                logger.warning("post review failed for %s: %s", post.get("uri"), exc)
                return None

    async def one(post: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        # Two readings, and the one that finds a development wins. The model
        # does not read the same post the same way twice: Intezer's Q2 post
        # came back as a launch, an award and "other" over six reads, and of
        # 89 good stored items a single read dropped 10. A development missed
        # here is lost for good; one wrongly found is still checked by Jev and
        # by the judge before it is posted.
        first, second = await asyncio.gather(read(post), read(post))
        for reading in (first, second):
            if reading and reading[0].get("verdict") == "signal":
                return reading
        return first or second

    parts = await asyncio.gather(*(one(p) for p in posts))
    return ([v for part in parts if part for v in part],
            sum(1 for part in parts if not part))


# ---------------------------------------------------------------------------
# Generate, validate, correct
# ---------------------------------------------------------------------------
#
# The review makes five judgements per post: whether it is news, what kind,
# who the customer is, and a headline and summary. Until 26 Sep 2026 only the
# last two were checked, so a wrong kind or a wrong customer went straight to
# the page ("Help Net Security is named as a customer" of Tuskira, for a
# threat newsletter). Now all five are checked by Jev (TypeSafe's decision
# model: a different model, it cannot generate, about $0.04 per million
# input tokens). A post Jev disagrees with goes to a second, stronger model
# with the post, the draft and each objection. Jev checks the correction. What
# is still unconfirmed is held back: an unconfirmed kind is not published, an
# unconfirmed customer name is dropped, an unconfirmed headline or summary is
# not shown.

#: Characters of the post shown to the checker.
CHECK_SOURCE_CHARS = 6600
#: Least probability of "supports" for a headline or summary to be used.
#: 0.5 let a half-supported headline lead the page (0.64, Help Net Security).
CHECK_MIN_SUPPORT = 0.7
#: A kind the drafter chose, that Jev gives less than this, is an objection.
KIND_MIN_SUPPORT = 0.25
#: Below this, Jev does not read the post as news, or the name as a customer.
NEWS_MIN = 0.4
CUSTOMER_MIN = 0.5
#: The headline's actor and the summary's subject, as Jev reads them.
ROLE_MIN = 0.5
#: A summary is not shown when Jev reads one of its clauses, or its details as
#: a whole, as unsupported below this. Set low on purpose: tried on the 1,083
#: checked summaries of the AI SOC market (17 Nov 2026), the two checks
#: flagged 9, and 6 of those added something the post does not say ("Free",
#: "terms and timeline not disclosed", "for enterprise deployments") or moved
#: a detail to another subject ("within hours"). At 0.5 they flag 19, mostly
#: fair paraphrase.
DETAIL_MIN = 0.3
#: The featured item and the highlights need more than a pass: both the
#: headline and the kind at this probability or better.
PROMINENT_MIN = 0.85
#: A launch whose post Jev reads as describing something the company already
#: had, below this, is not a launch. Set low on purpose: tried on the 385
#: checked launches of the AI SOC market (17 Nov 2026), 4 fell below it and
#: all 4 were look-backs or product promotion ("Since launching Falcon
#: Guardian in September…", "We built Aura … from day one"). Between 0.5 and
#: 0.7 Jev cannot tell a plainly worded release (Huntbase's Intelligence area,
#: 0.59) from promotion of an old product (ServiceNow, 0.51), so those stay
#: on the page and are only kept from leading it (market_assessment.
#: review_confidence).
NEW_RELEASE_MIN = 0.5
#: A partnership whose post Jev reads as new below this is a look back at one
#: that already existed. Set low on purpose: tried on the 80 checked
#: partnerships of the AI SOC market (23 Nov 2026), one fell below it, the
#: HarfangLab and Sekoia shared-customer milestone at 0.20. The next lowest,
#: Arctic Wolf adding Anthropic's Claude to its platform at 0.38, is new.
NEW_DEAL_MIN = 0.3
#: Least probability that a customer or partnership headline gives the deal
#: the standing the post gives it (done, or only planned).
HAPPENED_MIN = 0.4
#: The same launch headline on this many separate days is a recurring post
#: (TENEX.AI's twice-weekly "TENEXSignal is live"), not a launch.
RECURRING_DAYS = 3
_CHECK_CONCURRENCY = 4

#: Kinds that become a development on the page. A wrong one of these is what
#: matters; confusing two kinds that are never shown is harmless.
EVENT_KINDS = ("launch", "funding", "customer", "partnership", "acquisition",
               "hiring", "incident", "research")

_CHECK_CRITERIA = {
    "supports": "The post states it or directly implies it, including every "
                "name, figure, date and outcome it gives",
    "contradicts": "The post states something different: another company, "
                   "product, figure, date or outcome",
    "says_nothing": "The post does not state it, or it adds a name, figure, "
                    "claim or outcome the post does not contain",
}

#: What each kind is, written for a reader that takes definitions literally.
KIND_CRITERIA = {
    "launch": "A specific named product, feature or capability of the company "
              "is now available, shipped or released, including access expressly opened "
              "for a new market or customer class. A post that lists the "
              "named products or features the company released in a recent "
              "period (a quarter, a month, a year) is a launch. Not a preview "
              "of something coming, not a look back at one earlier launch with "
              "nothing new, not a listing on a marketplace, and not an "
              "advertising or marketing campaign.",
    "funding": "The company raised investment: a round, led by or from investors.",
    "customer": "A named organisation buys, deploys or uses the company's "
                "product, awards it a contract (a government contract or "
                "award is a customer), or the post presents a case study about "
                "a customer. "
                "A publication or newsletter writing about the company, a "
                "partner, a co-author and an investor are not customers.",
    "partnership": "Two named companies agree to work together, integrate or "
                   "resell. Joining a programme, ecosystem, protocol, coalition "
                   "or marketplace alongside many others is not a partnership, "
                   "and sponsoring a sports team, a charity, an event or a "
                   "community is not a partnership.",
    "acquisition": "The company buys another company or is bought.",
    "award": "Recognition: an award, a ranking, an analyst mention or a "
             "certification by itself. Approval that expressly opens product access to "
             "a new market or customer class is a launch. Not a marketplace listing or programme membership, "
             "and not a contract or funded award from a government or customer.",
    # Its own type since 17 Nov 2026: filed under "award", a marketplace
    # listing read as a wrong label to anyone checking the page.
    "listing": "The company or its product is listed on another company's "
               "marketplace, or accepted into another organisation's programme, "
               "ecosystem, accelerator or early-access scheme. The company "
               "starting its own programme is not a listing.",
    "hiring": "A named person has joined the company or been appointed to a role.",
    "research": "The company publishes a study, survey, benchmark or threat research.",
    "incident": "Something adverse happened to the company or its product: a data "
                "breach or cyberattack, an outage, a lawsuit, a regulator's fine, "
                "investigation or warning, a product recall or withdrawal, or a "
                "security flaw disclosed in the company's own product. A flaw the "
                "company found in someone else's product is research.",
    "other": "Anything else: a newsletter, event, webinar, opinion, a recap "
             "that names no release, financial results, promotion, an advertising or marketing "
             "campaign, or plans for the future.",
}


def _check_questions(item: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    q: Dict[str, Dict[str, Any]] = {
        "is_news": {
            "type": "noul",
            "instructions": ("Does `post` announce a specific new development at "
                             "the company that has happened: a launch, a deal, a "
                             "customer, a hire, a funding round, published research, "
                             "an award or analyst recognition, "
                             "or an incident such as a breach, outage or lawsuit?"),
            "criteria": {
                "true": "It announces something specific the company has done or "
                        "that has happened to it, including a named customer's "
                        "deployment of its product or the results they got, "
                        "the company being named, ranked or recognised by an "
                        "analyst firm or awards body, and the company publishing "
                        "its own research, survey, benchmark, threat report or "
                        "vulnerability analysis with specific findings",
                "false": "It is commentary, a newsletter, event or webinar "
                         "promotion, a preview of something coming, a recap "
                         "that names nothing the company released, or "
                         "coverage of another company"},
        },
        "kind": {
            "type": "choice",
            "instructions": "Which kind of development does `post` announce?",
            "criteria": KIND_CRITERIA,
        },
    }
    for field in ("headline", "summary"):
        if item.get(field):
            q[field] = {
                "type": "choice",
                "instructions": (f"How does `post` relate to `{field}`? Judge only "
                                 f"what the post states. A `{field}` that names the "
                                 "wrong company as the actor, turns an unnamed "
                                 "customer into a named one, or adds a detail the "
                                 "post lacks is not supported."),
                "criteria": _CHECK_CRITERIA}
    if item.get("headline"):
        # Who did it, not only whether the words are in the post: "SEP2
        # publishes case study on Spectrum Security deployment" passed the
        # support question at 0.92 for Spectrum's own post.
        q["actor"] = {
            "type": "noul",
            "instructions": ("`post` was published by `publisher`. Does `headline` "
                             "name the right company as the one that did what it "
                             "describes?"),
            "criteria": {
                "true": "The company the headline says acted is the one that did "
                        "it according to the post",
                "false": "The headline makes another company the actor: the "
                         "customer, a partner, a co-author or a publication"},
        }
    if item.get("headline") and item.get("summary"):
        # A true fact from elsewhere in the post is still the wrong summary:
        # Coalition's acquisition of Wirespeed was summarised with a Forrester
        # report the post also mentioned.
        q["summary_on_event"] = {
            "type": "noul",
            "instructions": "Is `summary` about the same development as `headline`?",
            "criteria": {
                "true": "It adds detail about the development the headline reports",
                "false": "It reports a different fact, event or topic from the post"},
        }
    if item.get("summary"):
        # The support question reads the summary as a whole and passes one
        # whose facts are all in the post somewhere: "Free AI-augmented
        # investigation layer" passed at 0.92 for a post that never says
        # free (weekly sample W44). Asked about the details alone, 0.22.
        q["summary_details"] = {
            "type": "noul",
            "instructions": ("Does `post` state every detail that `summary` "
                             "gives: each timing, price, quantity and result?"),
            "criteria": {
                "true": "Every timing, price ('free'), quantity and result in "
                        "the summary is stated in the post",
                "false": "The summary gives a timing, a price, a quantity or a "
                         "result that the post does not state"},
        }
    if item.get("kind") == "launch" and item.get("headline"):
        # The kind question asks what the post is about, not whether the
        # thing is new: "We built Aura … from day one" passed as a launch at
        # 1.0 (weekly sample W46), and so did a look back at a September
        # launch.
        q["new_release"] = {
            "type": "noul",
            "instructions": ("`post` was published by `publisher`. `headline` says "
                             "`publisher` released or added something. Does `post` "
                             "present it as new?"),
            "criteria": {
                "true": "The post presents it as new or changed now: it launches, "
                        "introduces ('Meet...', 'Introducing...'), releases a "
                        "version, adds, expands, extends, ships or makes something "
                        "available, says 'now', 'new', 'today' or 'just' about it, or "
                        "lists the named products or features it released in "
                        "the period the post reports on",
                "false": "The post only describes or promotes what an existing "
                         "product does, answers a question about it, looks back on "
                         "an earlier launch ('since launching...', 'built from day "
                         "one'), or links to a walkthrough, with no sign that "
                         "anything is new"},
        }
    if item.get("kind") == "partnership" and item.get("headline"):
        # The launch question asks whether a release is new; nothing asked it
        # of a partnership. "HarfangLab and Sekoia reach 200+ shared
        # customers" was posted as a partnership with the reviewer's own note
        # saying "existing partnership milestone, not new" (23 Nov 2026).
        q["new_deal"] = {
            "type": "noul",
            "instructions": ("`post` was published by `publisher`. `headline` says "
                             "`publisher` and another company work together. Does "
                             "`post` present that as new?"),
            "criteria": {
                "true": "The post announces it as new or changed now: the companies "
                        "have partnered, signed an agreement, released an "
                        "integration between their products, or added a product, "
                        "a market or a region to what they do together",
                "false": "The post looks back on a partnership that already existed "
                         "and announces nothing new in it: an anniversary, a "
                         "milestone such as a count of shared customers, a "
                         "thank-you, a recap, or a joint appearance at an event"},
        }
    if item.get("kind") in ("customer", "partnership") and item.get("headline"):
        # The launch question above asks whether the thing is new; nothing
        # asked whether a deal has happened. "HPE uses ServiceNow Super
        # Intelligence Control Tower" passed every check and the judge for a
        # post saying ServiceNow "will" detect those actions (17 Nov 2026).
        q["happened"] = {
            "type": "noul",
            "instructions": ("Does `headline` give what it reports the same "
                             "standing as `post` does: done where the post says "
                             "done, planned where the post says planned?"),
            "criteria": {
                "true": "The headline reports as done or in use only what the "
                        "post says is done or in use, and as planned what the "
                        "post says will happen",
                "false": "The headline reports as done, deployed or in use "
                         "something the post says will happen, is planned, is "
                         "coming or is being explored"},
        }
    if (item.get("customer") or {}).get("name"):
        q["customer"] = {
            "type": "noul",
            "instructions": ("`post` was published by `publisher`. According to "
                             "`post`, is `customer_name` an organisation that buys, "
                             "deploys or uses `publisher`'s product? A company that "
                             "co-wrote, published or partnered on something with "
                             "`publisher` is not its customer."),
            "criteria": {
                "true": "The post says it buys, runs, deploys, uses or is "
                        "evaluating the product, or is the subject of its "
                        "customer case study",
                "false": "It is a publisher, press outlet, partner, co-author, "
                         "investor, the company itself or its own product, or "
                         "the post does not say it uses the product"},
        }
    return q


_CLAUSE_QUESTION = {"claim": {
    "type": "choice",
    "instructions": ("How does `post` relate to `claim`? Judge only what the post "
                     "states. A `claim` that adds a detail the post lacks, or "
                     "attaches a detail to a different thing from the post, is "
                     "not supported."),
    "criteria": _CHECK_CRITERIA}}


def summary_clauses(summary: str) -> List[str]:
    """A summary cut into the separate things it says.

    Cut at a semicolon, at the end of a sentence (not after an initial:
    "Ellen L. joins"), and at a comma that starts a new verb phrase, when
    both sides are four words or more.
    """
    out: List[str] = []
    for part in re.split(r"(?<=\w\w\w[.!?])\s+(?=[A-Z])|;\s*", summary or ""):
        part = part.strip(" .;")
        if not part:
            continue
        sub = re.split(r",\s+(?=[a-z]+(?:s|ed|ing)\b)", part)
        out.extend(sub if all(len(x.split()) >= 4 for x in sub) else [part])
    return out


def _weakest_clause(post: str, summary: str) -> Optional[Dict[str, Any]]:
    """Jev's reading of each clause of a summary on its own; the one the post
    supports least.

    Read whole, a summary passes when most of it is in the post. "Detection
    released within hours of October 21 PHP emergency fixes; continues
    expanding as situation develops" passed at 0.93 for a post that says the
    attacks began within hours and gives no time for the detection (weekly
    sample W45 and W47). The first clause alone scores 0.14.
    """
    from app.services import typesafe_client

    weakest: Optional[Dict[str, Any]] = None
    for clause in summary_clauses(summary):
        out = typesafe_client.system_one(
            {"post": post, "claim": clause}, _CLAUSE_QUESTION,
            use_case="services.market_post_review:validate_clause")
        a = ((out or {}).get("answers") or {}).get("claim") or {}
        if not a:
            continue
        p = round(float((a.get("probabilities") or {}).get("supports", 0.0)), 3)
        if weakest is None or p < weakest["p_supports"]:
            weakest = {"text": clause, "verdict": a.get("choice"), "p_supports": p}
    return weakest


def check_one(source_text: str, item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Jev's reading of one reviewed post's five judgements, or None when Jev
    is not configured or did not answer."""
    from app.services import typesafe_client

    if not typesafe_client.is_configured():
        return None
    state: Dict[str, Any] = {"post": (source_text or "")[:CHECK_SOURCE_CHARS],
                             "publisher": item.get("vendor") or "the company"}
    for field in ("headline", "summary"):
        if item.get(field):
            state[field] = item[field]
    name = (item.get("customer") or {}).get("name")
    if name:
        state["customer_name"] = name
    questions = _check_questions(item)
    out = typesafe_client.system_one(
        state, questions,
        use_case="services.market_post_review:validate")
    if not out:
        return None
    answers = out.get("answers") or {}
    # A partial response is an outage, not an affirmative answer to the
    # missing questions. Downstream defaults must not turn it into a pass.
    for key, question in questions.items():
        answer = answers.get(key)
        if not isinstance(answer, dict):
            return None
        if question["type"] == "noul":
            if answer.get("noul") is None:
                return None
        elif (answer.get("choice") not in question["criteria"]
              or not isinstance(answer.get("probabilities"), dict)):
            return None
    check: Dict[str, Any] = {"model": out.get("model")}
    for field in ("headline", "summary"):
        if field in answers:
            a = answers[field] or {}
            probs = a.get("probabilities") or {}
            check[field] = {"verdict": a.get("choice"),
                            "p_supports": round(float(probs.get("supports", 0.0)), 3),
                            "confidence": round(float(a.get("confidence") or 0.0), 3)}
    k = answers.get("kind") or {}
    probs = k.get("probabilities") or {}
    check["kind"] = {"choice": k.get("choice"),
                     "p_drafted": round(float(probs.get(item.get("kind"), 0.0)), 3),
                     "confidence": round(float(k.get("confidence") or 0.0), 3)}
    if "is_news" in answers:
        check["is_news"] = round(float((answers["is_news"] or {}).get("noul", 0.0)), 3)
    if "customer" in answers:
        check["customer"] = round(float((answers["customer"] or {}).get("noul", 0.0)), 3)
    for key in ("actor", "summary_on_event", "new_release", "new_deal",
                "summary_details", "happened"):
        if key in answers:
            check[key] = round(float((answers[key] or {}).get("noul", 0.0)), 3)
    if item.get("summary"):
        weakest = _weakest_clause(state["post"], item["summary"])
        if weakest:
            check["summary_clause"] = weakest
    # Figures and names, checked by characters rather than by a model.
    from app.services.review_exact_checks import exact_objections
    exact = exact_objections(item.get("headline"), item.get("summary"),
                             source_text or "", [item.get("vendor") or ""])
    if exact:
        check["exact"] = exact
    return check


def passes(check: Optional[Dict[str, Any]], field: str) -> bool:
    """Whether the stored check lets ``field`` be shown. No check, no text:
    an unchecked headline is exactly what this exists to stop."""
    reading = (check or {}).get(field) or {}
    if any(x.startswith(f"the {field} ") for x in (check or {}).get("exact") or []):
        return False
    if field == "headline" and float((check or {}).get("actor", 1.0)) < ROLE_MIN:
        return False
    if field == "summary" and float((check or {}).get("summary_on_event", 1.0)) < ROLE_MIN:
        return False
    if field == "summary" and _added_detail(check):
        return False
    return (reading.get("verdict") == "supports"
            and float(reading.get("p_supports") or 0.0) >= CHECK_MIN_SUPPORT)


def _added_detail(check: Optional[Dict[str, Any]]) -> List[str]:
    """What the summary says that the post does not, in the words the
    corrector reads. Empty when both readings pass or were never taken."""
    check = check or {}
    out: List[str] = []
    clause = check.get("summary_clause") or {}
    if clause and float(clause.get("p_supports", 1.0)) < DETAIL_MIN:
        out.append(f'the summary says "{clause.get("text")}", which the post does '
                   "not state: it adds a detail or attaches one to the wrong "
                   "thing; say only what the post says about it, or leave it out")
    if float(check.get("summary_details", 1.0)) < DETAIL_MIN:
        out.append("the summary gives a timing, price, quantity or result the post "
                   "does not state; remove every detail that is not in the post")
    return out


def objections(item: Dict[str, Any], check: Optional[Dict[str, Any]]) -> List[str]:
    """What Jev disputes in one signal, in words the corrector can act on."""
    if not check or item.get("verdict") != "signal":
        return []
    out: List[str] = []
    kind = item.get("kind")
    k = check.get("kind") or {}
    if kind in EVENT_KINDS and k.get("choice") != kind \
            and float(k.get("p_drafted") or 0.0) < KIND_MIN_SUPPORT:
        out.append(f'kind "{kind}" is not supported; the checker reads it as '
                   f'"{k.get("choice")}"')
    if kind in EVENT_KINDS and float(check.get("is_news", 1.0)) < NEWS_MIN:
        out.append("the checker does not read the post as announcing a specific "
                   "new development")
    if kind == "launch" and float(check.get("new_release", 1.0)) < NEW_RELEASE_MIN:
        out.append("the post does not present this as newly released; it describes, "
                   "promotes or looks back on something the company already had, "
                   "so it is not a launch")
    if kind == "partnership" and float(check.get("new_deal", 1.0)) < NEW_DEAL_MIN:
        out.append("the post does not present this partnership as new; it marks a "
                   "milestone or looks back on one that already existed, so it is "
                   "not a new partnership")
    if float(check.get("happened", 1.0)) < HAPPENED_MIN:
        out.append("the headline reports as done or in use something the post says "
                   "will happen or is planned; word it as the post does ('will', "
                   "'plans to')")
    if "customer" in check and float(check["customer"]) < CUSTOMER_MIN:
        out.append(f'"{(item.get("customer") or {}).get("name")}" is not shown by '
                   "the post to buy or use the product")
    if item.get("headline") and float(check.get("actor", 1.0)) < ROLE_MIN:
        out.append("the headline makes the wrong company the actor; the post was "
                   f"published by {item.get('vendor') or 'the vendor'}")
    if item.get("summary") and float(check.get("summary_on_event", 1.0)) < ROLE_MIN:
        out.append("the summary is about a different fact from the headline's "
                   "development")
    out.extend(check.get("exact") or [])
    if item.get("summary"):
        out.extend(_added_detail(check))
    for field in ("headline", "summary"):
        reading = check.get(field) or {}
        if item.get(field) and not (reading.get("verdict") == "supports" and
                                    float(reading.get("p_supports") or 0.0) >= CHECK_MIN_SUPPORT):
            out.append(f"the {field} is not supported by the post "
                       f"({reading.get('verdict') or 'no answer'})")
    return out


async def _validate(verdicts: List[Dict[str, Any]]) -> None:
    """Attach Jev's check to every signal, in place."""
    todo = [v for v in verdicts if v.get("verdict") == "signal"]
    gate = asyncio.Semaphore(_CHECK_CONCURRENCY)

    async def one(v: Dict[str, Any]) -> None:
        # Checks describe the current words only. A failed second check must
        # never leave the earlier draft's successful check attached.
        v["check"] = None
        async with gate:
            try:
                v["check"] = await asyncio.to_thread(
                    check_one, v.get("source_text") or "", v)
            except Exception as exc:  # noqa: BLE001 — never fail the review over the check
                logger.warning("validation failed for %s: %s", v.get("uri"), exc)

    await asyncio.gather(*(one(v) for v in todo))


CORRECT_PROMPT = """You are correcting a first reading of vendor posts in the {market} market.
Another model read each post below and a checker disputed parts of its reading.
For each post, read the post itself and return a corrected reading. Keep what the
post supports and fix what the checker disputes, unless the post shows the first
reading was right. If the post does not announce a specific new development at
the company (it is commentary, a newsletter, event promotion, a preview, a recap
that names nothing the company released, or coverage of someone else), set "verdict" to "commentary" or "noise".

Kinds: launch, funding, customer, partnership, acquisition, award, listing, hiring,
research, incident, other.
{kinds}

For "customer": "name" is the organisation that buys or uses the product, exactly
as written, or null. A publisher, newsletter, partner, co-author, investor or the
vendor's own product is not the customer. "stage": in_use, evaluation,
case_study, existing or unclear. A published description of a specific actual
deployment with concrete workflows or outcomes is a case_study, including
when the vendor keeps the customer's name confidential.

"headline": at most 14 words, "<Company> <did what> <with whom or what>", third
person, only what the post states, no "we", no hype. "summary": one sentence of
at most 30 words about the same development, only facts the post states, or null.
For commentary and noise, headline, summary and customer are null.

Reply with a JSON array, one object per post, in the same order, no prose:
[{{"n": 1, "verdict": "signal", "kind": "launch", "headline": "...", "summary": "...",
  "customer": null, "reason": "<12 words or fewer>"}}]

Posts:
{posts}"""


def _corrector_model() -> str:
    """A stronger model than the drafter, so the correction is a second
    opinion and not the same reading again.

    Sonnet 5 since 27 Sep 2026: on 200 recent posts it cleared 73-86% of
    Jev's objections against 48-61% for Sonnet 4.5, at about 20% less, and
    matched it on the regression set (174 vs 176 of 180 over six runs). It
    takes no temperature, so its corrections vary slightly between runs.
    """
    return os.getenv("MARKET_REVIEW_CORRECTOR_MODEL") or "claude-sonnet-5"


async def _correct(market_name: str, flagged: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """One call over the flagged posts. Returns corrected items by URI."""
    import litellm

    from app.ai_models import extract_json_response, resolve_litellm_call_params

    blocks = []
    for i, v in enumerate(flagged, 1):
        draft = {k: v.get(k) for k in ("verdict", "kind", "headline", "summary", "customer")}
        blocks.append(
            f"{i}. PUBLISHED BY: {v.get('vendor') or 'unknown'}\n"
            f"   POST: {(v.get('source_text') or '')[:CHECK_SOURCE_CHARS]}\n"
            f"   FIRST READING: {json.dumps(draft, ensure_ascii=False)}\n"
            f"   CHECKER DISPUTES: {'; '.join(v.get('objections') or []) or 'nothing; confirm or correct'}")
    kinds = "\n".join(f"- {k}: {d}" for k, d in KIND_CRITERIA.items())
    prompt = CORRECT_PROMPT.format(market=market_name, kinds=kinds,
                                   posts="\n\n".join(blocks))
    response = await litellm.acompletion(
        **resolve_litellm_call_params(_corrector_model()),
        messages=[{"role": "user", "content": prompt}],
        max_tokens=min(8192, 350 * len(flagged) + 400),
        temperature=0,
    )
    parsed = extract_json_response((response.choices[0].message.content or "").strip())
    if isinstance(parsed, dict):
        parsed = _as_list(parsed, "posts")
    out: Dict[str, Dict[str, Any]] = {}
    for item in parsed if isinstance(parsed, list) else []:
        try:
            n = int(item.get("n"))
        except (TypeError, ValueError, AttributeError):
            continue
        if 1 <= n <= len(flagged):
            out[flagged[n - 1]["uri"]] = item
    return out


def _apply_correction(v: Dict[str, Any], item: Dict[str, Any]) -> None:
    verdict = str(item.get("verdict") or v["verdict"]).strip().lower()
    if verdict not in VERDICTS:
        verdict = v["verdict"]
    kind = str(item.get("kind") or v["kind"]).strip().lower()[:24]
    before = {k: v.get(k) for k in ("verdict", "kind", "headline", "summary", "customer")}
    v["verdict"], v["kind"] = verdict, kind
    signal = verdict == "signal"
    v["headline"] = _written(item.get("headline"), 200) if signal else None
    v["summary"] = _written(item.get("summary"), 400) if signal else None
    v["customer"] = _customer_of({**item, "kind": kind}) if signal else None
    note = str(item.get("reason") or "").strip()[:400]
    after = {k: v.get(k) for k in ("verdict", "kind", "headline", "summary", "customer")}
    # The reason says why the post got its verdict and kind, so the corrector's
    # note replaces it only when one of those changed. A second read that
    # agrees writes "Confirmed, matches post", which until 23 Nov 2026
    # replaced the reason on 199 launch and partnership rows of the AI SOC
    # market and left them saying nothing about the post. The note is kept
    # beside it.
    if note and (before["verdict"], before["kind"]) != (verdict, kind):
        v["reason"] = note
    elif note:
        v["second_reason"] = note
    # A second read that confirms is not a correction.
    if after != before:
        v.pop("check", None)
        v.pop("judge", None)
        v["first_draft"] = before
        v["material_correction"] = material_change(before, after)


def material_change(before: Dict[str, Any], after: Dict[str, Any]) -> bool:
    """Whether a correction changed what the item claims, not only its words:
    the verdict, the kind, who the customer is or what stage it is at, or a
    headline removed. Sonnet 5 rewords most second reads, and counting every
    rewording as a correction fired the daily drift alert (29 Sep 2026: 5 of
    10 "corrected", 3 of them material)."""
    if before.get("verdict") != after.get("verdict") or before.get("kind") != after.get("kind"):
        return True
    if bool(before.get("headline")) != bool(after.get("headline")):
        return True
    def who(c):
        c = c if isinstance(c, dict) else {}
        return ((c.get("name") or "").strip().lower(), (c.get("stage") or "").lower())
    return who(before.get("customer")) != who(after.get("customer"))


def _judge_model() -> str:
    """The last reader before an item is posted. Opus 5: not the drafter,
    not Jev and not the corrector, so it does not pass its own work. It is
    the model the weekly sample grades the page with, so an item it would
    mark wrong on Monday is stopped before it is posted."""
    return os.getenv("MARKET_REVIEW_JUDGE_MODEL") or "claude-opus-5"


JUDGE_PROMPT = """You are the last check before an item is posted on a market-intelligence
news page. Read the source and decide whether the item is right.

The item says:
  TYPE: {kind}
  COMPANY: {vendor}
  HEADLINE: {headline}
  SUMMARY: {summary}

The source, published by {vendor}:
{source}

The TYPEs this page uses:
{kinds}

The item is WRONG if any of these hold:
- the headline or summary states something the source does not say (a figure,
  a name, a timing, a price, a claim), or attaches a detail to the wrong thing;
- it names the wrong company as the one that acted;
- the TYPE is wrong for what happened, by the definitions above (a milestone
  shown as a launch, an interview, webinar, job advert or
  guide shown as a development);
- the source does not announce a specific development at the company that
  is new at the time of the source.
The source comes from COMPANY's own page or site. When the source calls itself by
another name (a new name after a rebrand, a product, project or research-team
name), that is the same company and does not make the item wrong. The company
is wrong only when the source reports what a different organisation did.
A post that reports on a period (a quarter, a month, a year) and lists the named
products or features the company released in it is a launch, and is right when
the headline names those releases. Wording, tone and what was left out do not
make it wrong.

Answer with JSON only: {{"verdict": "right" | "wrong", "why": "<one sentence if wrong, else empty>",
"part": "<when wrong, the one part that is wrong: summary | headline | type | company | not_a_development; else null>"}}
Give "summary" only when the TYPE, COMPANY and HEADLINE are all right and the
fault is in the SUMMARY alone."""


async def _judge_one(v: Dict[str, Any]) -> Dict[str, Any]:
    """The judge's reading of one drafted, checked item."""
    import litellm

    from app.ai_models import extract_json_response, resolve_litellm_call_params

    model = _judge_model()
    prompt = JUDGE_PROMPT.format(
        kind=v.get("kind"), vendor=v.get("vendor") or "the company",
        kinds="\n".join(f"- {k}: {d}" for k, d in KIND_CRITERIA.items()),
        headline=v.get("headline") or "(none)", summary=v.get("summary") or "(none)",
        source=(v.get("source_text") or "")[:CHECK_SOURCE_CHARS])
    for _ in range(2):
        try:
            response = await litellm.acompletion(
                **resolve_litellm_call_params(model),
                messages=[{"role": "user", "content": prompt}], max_tokens=1200)
            parsed = extract_json_response((response.choices[0].message.content or "").strip())
            if isinstance(parsed, dict) and parsed.get("verdict") in ("right", "wrong"):
                return {"verdict": parsed["verdict"], "model": model,
                        "why": str(parsed.get("why") or "")[:400],
                        "part": (str(parsed.get("part") or "").strip().lower() or None)}
        except Exception as exc:  # noqa: BLE001 — an unanswered item is not posted
            logger.warning("judge failed for %s: %s", v.get("uri"), exc)
    return {"verdict": "unanswered", "model": model, "why": "the judge did not answer"}


_JUDGE_ITEM_CONCURRENCY = 4


async def judge_before_posting(market_name: str, verdicts: List[Dict[str, Any]]) -> Dict[str, int]:
    """Every item Jev has passed is read once more, against the same source,
    before it is posted. One the judge marks wrong goes back to the corrector
    with the judge's reason, is checked by Jev again and judged again. In place.
    """
    gate = asyncio.Semaphore(_JUDGE_ITEM_CONCURRENCY)

    async def read(v: Dict[str, Any]) -> None:
        async with gate:
            v["judge"] = await _judge_one(v)

    def postable(v: Dict[str, Any]) -> bool:
        return v.get("verdict") == "signal" and v.get("check") is not None

    todo = [v for v in verdicts if postable(v)]
    await asyncio.gather(*(read(v) for v in todo))
    wrong = [v for v in todo if v["judge"]["verdict"] == "wrong"]
    stats = {"judged": len(todo), "judge_wrong": len(wrong), "judge_fixed": 0}
    if not wrong:
        return stats
    for v in wrong:
        v["objections"] = (objections(v, v.get("check"))
                           + [f"a second reader says this is wrong: {v['judge']['why']}"])
    try:
        fixes = await _correct(market_name, wrong)
    except Exception as exc:  # noqa: BLE001 — the unfixed item is held by the caller
        logger.warning("correction after the judge failed for %d posts: %s", len(wrong), exc)
        fixes = {}
    redo = []
    for v in wrong:
        if v["uri"] not in fixes:
            continue
        first, first_judge = v.get("first_draft"), v["judge"]
        _apply_correction(v, fixes[v["uri"]])
        if first:  # keep the drafter's reading, not the first correction
            v["first_draft"] = first
        v["judge_first"] = first_judge
        redo.append(v)
    await _validate(redo)
    again = [v for v in redo if postable(v)]
    await asyncio.gather(*(read(v) for v in again))
    stats["judge_fixed"] = sum(1 for v in again if v["judge"]["verdict"] == "right")
    # A wrong summary costs the summary, not the item. Coalition's purchase of
    # Wirespeed was held one run in four with a correct headline, because the
    # summary drifted to a Forrester report and the rewrite did not cure it
    # (17 Nov 2026). The item is judged once more without its summary.
    bare = [v for v in wrong if postable(v) and v.get("summary")
            and v["judge"]["verdict"] == "wrong" and v["judge"].get("part") == "summary"]
    for v in bare:
        v["summary_removed"] = {"summary": v["summary"], "why": v["judge"].get("why")}
        v["summary"] = None
    await asyncio.gather(*(read(v) for v in bare))
    stats["judge_summary_removed"] = sum(1 for v in bare if v["judge"]["verdict"] == "right")
    return stats


def _hold_for_retry(v: Dict[str, Any], reason: str) -> None:
    """Keep the item as an update and retry an unavailable review next pass."""
    check = v.get("check") or {}
    check.update({"held": reason, "retryable": True})
    if v.get("judge"):
        check["judge"] = v["judge"]
    v["check"] = check
    v["verdict"] = "commentary"
    v["headline"] = v["summary"] = v["customer"] = None


def _hold_what_is_unconfirmed(v: Dict[str, Any]) -> None:
    """After correction: publish only what the checker and the judge confirm."""
    check = v.get("check")
    judge = v.get("judge")
    if v.get("verdict") == "signal":
        if not check or not (check.get("kind") or {}).get("choice"):
            _hold_for_retry(v, "the checker did not answer")
            return
        if not judge or judge.get("verdict") not in ("right", "wrong"):
            _hold_for_retry(v, "the judge did not answer")
            return
    if check is not None and judge:
        check["judge"] = judge
        if v.get("summary_removed"):
            check["summary_removed"] = v["summary_removed"]
        if v.get("judge_first"):
            check["judge_first"] = v["judge_first"]
        if v.get("verdict") == "signal" and judge.get("verdict") != "right":
            # Not posted. Recorded, so the held items can be read and counted.
            check["held"] = f"the judge: {judge.get('why') or judge.get('verdict')}"
            v["verdict"] = "commentary"
            v["headline"] = v["summary"] = v["customer"] = None
            return
    remaining = objections(v, check)
    if not check or not remaining:
        return
    k = check.get("kind") or {}
    kind_disputed = (v.get("kind") in EVENT_KINDS and k.get("choice") != v.get("kind")
                     and float(k.get("p_drafted") or 0.0) < KIND_MIN_SUPPORT)
    not_news = v.get("kind") in EVENT_KINDS and float(check.get("is_news", 1.0)) < NEWS_MIN
    not_new = ((v.get("kind") == "launch"
                and float(check.get("new_release", 1.0)) < NEW_RELEASE_MIN)
               or (v.get("kind") == "partnership"
                   and float(check.get("new_deal", 1.0)) < NEW_DEAL_MIN))
    if kind_disputed or not_news or not_new:
        # Not published. Recorded, so the held items can be read and counted.
        check["held"] = "; ".join(remaining)
        v["verdict"] = "commentary"
        v["headline"] = v["summary"] = v["customer"] = None
        return
    if "customer" in check and float(check["customer"]) < CUSTOMER_MIN and v.get("customer"):
        v["customer"] = {**v["customer"], "name": None, "speaker": "vendor"}
        check["customer_dropped"] = True


def missed_development(source_text: str, vendor: Optional[str]) -> Optional[Dict[str, Any]]:
    """Jev's reading of a post the writer did not call a development: does it
    announce one, and of which kind. None when Jev did not answer."""
    from app.services import typesafe_client

    if not typesafe_client.is_configured() or not (source_text or "").strip():
        return None
    questions = {k: q for k, q in _check_questions({}).items() if k in ("is_news", "kind")}
    out = typesafe_client.system_one(
        {"post": source_text[:CHECK_SOURCE_CHARS], "publisher": vendor or "the company"},
        questions, use_case="services.market_post_review:missed_development")
    answers = (out or {}).get("answers") or {}
    news = answers.get("is_news") or {}
    if "noul" not in news:
        return None
    return {"is_news": round(float(news["noul"]), 3),
            "kind": (answers.get("kind") or {}).get("choice")}


async def _find_missed(verdicts: List[Dict[str, Any]]) -> int:
    """Give every post the writer did not call a development a second look.

    The writer's "noise" was final: nothing downstream read the post again,
    so "Arctic Wolf was named a Visionary Leader in the Frost Radar" went off
    the page as "award shortlisting, not a win" (17 Nov 2026). Jev reads each
    such post; one it reads as a development goes to the corrector with that
    objection, and then through the same checks and judge as any other item.
    """
    todo = [v for v in verdicts if v.get("verdict") != "signal" and v.get("source_text")]
    gate = asyncio.Semaphore(_CHECK_CONCURRENCY)
    found = 0

    async def one(v: Dict[str, Any]) -> None:
        nonlocal found
        async with gate:
            try:
                got = await asyncio.to_thread(
                    missed_development, v["source_text"], v.get("vendor"))
            except Exception as exc:  # noqa: BLE001 — the first reading stands
                logger.warning("missed-development check failed for %s: %s", v.get("uri"), exc)
                return
        if not got or got["is_news"] < CHECK_MIN_SUPPORT or got["kind"] in (None, "other"):
            return
        v["missed"] = got
        found += 1

    await asyncio.gather(*(one(v) for v in todo))
    return found


async def validate_and_correct(market_name: str, verdicts: List[Dict[str, Any]]) -> Dict[str, int]:
    """Validate every signal with Jev, correct what it disputes with a second
    model, validate again, and hold back what is still unconfirmed. In place."""
    await _validate(verdicts)
    missed = await _find_missed(verdicts)
    flagged = []
    for v in verdicts:
        v["objections"] = objections(v, v.get("check"))
        if v.get("missed"):
            v["objections"] = [
                f"the first reading called this {v.get('verdict')}, but the post reads "
                f"as announcing a development of kind '{v['missed']['kind']}'; if the "
                "post states one, write it as a signal"]
        # Every item that can reach the page gets a second reading, disputed
        # or not: the featured item on 26 Sep was a newsletter every check
        # had passed.
        if v["objections"] or (v.get("verdict") == "signal"
                               and v.get("kind") in EVENT_KINDS):
            flagged.append(v)
    corrected = 0
    if flagged:
        try:
            fixes = await _correct(market_name, flagged)
        except Exception as exc:  # noqa: BLE001 — the uncorrected reading is still held below
            logger.warning("correction failed for %d posts: %s", len(flagged), exc)
            fixes = {}
        for v in flagged:
            if v["uri"] in fixes:
                _apply_correction(v, fixes[v["uri"]])
                corrected += int(bool(v.get("first_draft")))
        await _validate([v for v in flagged if v["uri"] in fixes])
    judged = await judge_before_posting(market_name, verdicts)
    held = 0
    for v in verdicts:
        if v.get("first_draft") and v.get("check") is not None:
            v["check"]["corrected"] = True
            v["check"]["material_correction"] = bool(v.get("material_correction"))
            v["check"]["first_draft"] = v["first_draft"]
            v["check"]["objections"] = v.get("objections")
        if v.get("missed") and v.get("check") is not None:
            v["check"]["missed"] = v["missed"]
        if v.get("second_reason") and v.get("check") is not None:
            v["check"]["second_reason"] = v["second_reason"]
        if v.get("check") is not None and v.get("verdict") == "signal":
            v["check"]["second_read"] = bool(v.get("first_draft")) or bool(
                v.get("kind") in EVENT_KINDS)
        before = v["verdict"]
        _hold_what_is_unconfirmed(v)
        held += int(before == "signal" and v["verdict"] != "signal")
    return {"flagged": len(flagged), "corrected": corrected, "held": held,
            "retryable": sum(bool((v.get("check") or {}).get("retryable")) for v in verdicts),
            "missed_found": missed, **judged}


def mark_recurring_launches(conn, market_id: int) -> int:
    """Take off the page a "launch" a vendor announces again and again.

    One post cannot show that it is one of a series: "TENEXSignal is live"
    reads as a launch each time, and five of them were stored as five
    launches. The series shows only across posts, so this is counted, not
    asked: the same checked headline on RECURRING_DAYS separate days. A real
    launch gets follow-up posts too, but the review words those differently;
    of 393 launches on the AI SOC market only that series matched.

    The rows keep their kind and headline (later posts are matched against
    them) and become commentary, with the reason in ``review_check.held``.
    """
    done = conn.execute(text("""
        WITH l AS (
            SELECT ma.article_uri, ma.review_verdict,
                   lower(regexp_replace(ma.review_headline, '[^a-zA-Z0-9]+', ' ', 'g')) AS h,
                   left(COALESCE(a.publication_date, a.submission_date), 10) AS d
              FROM bw_market_articles ma
              JOIN articles a ON a.uri = ma.article_uri
             WHERE ma.market_id = :m AND lower(ma.review_kind) = 'launch'
               AND COALESCE(ma.review_headline, '') <> ''
               AND (ma.review_verdict = 'signal'
                    OR COALESCE((ma.review_check->>'recurring')::boolean, false))),
        r AS (SELECT h, count(DISTINCT d) AS days FROM l GROUP BY h
              HAVING count(DISTINCT d) >= :n)
        UPDATE bw_market_articles ma
           SET review_verdict = 'commentary',
               review_check = COALESCE(ma.review_check, '{}'::jsonb)
                   || jsonb_build_object(
                          'recurring', true,
                          'held', 'the same launch headline on ' || r.days
                                  || ' separate days: a recurring post, not a launch')
          FROM l JOIN r ON r.h = l.h
         WHERE ma.market_id = :m AND ma.article_uri = l.article_uri
           AND l.review_verdict = 'signal'
    """), {"m": market_id, "n": RECURRING_DAYS}).rowcount
    return int(done or 0)


# Kept for callers that only want the writing checked.
async def check_writing(verdicts: List[Dict[str, Any]]) -> None:
    await _validate(verdicts)


#: Check questions a stored row may predate, with the kinds each is asked of.
#: A row with no answer passes that check by default (``check.get(key, 1.0)``).
BACKFILL_QUESTIONS = {
    "is_news": EVENT_KINDS,
    "actor": EVENT_KINDS,
    "new_release": ("launch",),
    "new_deal": ("partnership",),
    "happened": ("customer", "partnership"),
}


def recheck_stored(conn, market_id: int, *, days: int = 90, limit: int = 600,
                   dry_run: bool = False) -> Dict[str, Any]:
    """Ask Jev the check questions that stored items were never asked.

    A question added to the check applies to posts reviewed from then on.
    Items already on the page keep passing it by default: on 23 Nov 2026, 75
    customer and partnership items of the AI SOC market had never been asked
    whether the deal had happened, and 8 launches whether the release was new.

    This reads the stored headline, summary and kind against the post again
    and adds the missing answers. Nothing is redrafted, so the words on the
    page do not change. An item that fails a question the review holds items
    on (not news, not a new release, not a new partnership) is held the same
    way, with the reason in ``review_check.held``. One that fails a question
    the review answers by rewording (the actor, or done against planned) is
    returned in ``reread`` for a full review, and left as it is.
    """
    rows = conn.execute(text("""
        SELECT ma.article_uri, lower(ma.review_kind), ma.review_headline,
               ma.review_summary, ma.review_customer, ma.review_check
          FROM bw_market_articles ma JOIN articles a ON a.uri = ma.article_uri
         WHERE ma.market_id = :m AND ma.review_verdict = 'signal'
           AND ma.review_headline IS NOT NULL AND ma.review_check IS NOT NULL
           AND NOT ma.review_check ? 'press' AND NOT ma.review_check ? 'held'
           AND lower(ma.review_kind) = ANY(:kinds)
           AND COALESCE(a.publication_date, a.submission_date)
               >= (NOW() - (:d || ' days')::interval)::text
    """), {"m": market_id, "d": days, "kinds": list(EVENT_KINDS)}).fetchall()
    todo = {}
    for uri, kind, headline, summary, customer, check in rows:
        check = check if isinstance(check, dict) else {}
        missing = [q for q, kinds in BACKFILL_QUESTIONS.items()
                   if kind in kinds and q not in check]
        if missing:
            todo[uri] = {"uri": uri, "kind": kind, "verdict": "signal",
                         "headline": headline, "summary": summary,
                         "customer": customer if isinstance(customer, dict) else None,
                         "stored_check": check, "missing": missing}
    posts = candidates(conn, market_id, limit=max(limit, len(todo)), redo=True,
                       force=True, uris=list(todo)) if todo else []
    conn.rollback()
    out: Dict[str, Any] = {"candidates": len(todo), "read": 0, "unanswered": 0,
                           "held": [], "reread": [], "dry_run": dry_run}
    for post in posts[:limit]:
        v = todo[post["uri"]]
        v["vendor"] = post.get("vendor")
        fresh = check_one(f"{post.get('title') or ''}\n{source_body(post)}", v)
        if not fresh:
            out["unanswered"] += 1
            continue
        out["read"] += 1
        added = {k: fresh[k] for k in v["missing"] if k in fresh}
        merged = {**v["stored_check"], **added, "backfilled": sorted(added)}
        kind = v["kind"]
        reasons = []
        if "is_news" in added and float(added["is_news"]) < NEWS_MIN:
            reasons.append("the checker does not read the post as announcing a "
                           "specific new development")
        if kind == "launch" and float(added.get("new_release", 1.0)) < NEW_RELEASE_MIN:
            reasons.append("the post does not present this as newly released")
        if kind == "partnership" and float(added.get("new_deal", 1.0)) < NEW_DEAL_MIN:
            reasons.append("the post does not present this partnership as new")
        reword = (("actor" in added and float(added["actor"]) < ROLE_MIN)
                  or ("happened" in added and float(added["happened"]) < HAPPENED_MIN))
        note = {"uri": v["uri"], "vendor": v.get("vendor"), "kind": kind,
                "headline": v["headline"], "answers": added}
        if reasons:
            merged["held"] = "; ".join(reasons)
            out["held"].append({**note, "why": merged["held"]})
        elif reword:
            out["reread"].append(note)
        if dry_run:
            continue
        if reasons:
            conn.execute(text("""
                UPDATE bw_market_articles
                   SET review_verdict = 'commentary', review_headline = NULL,
                       review_summary = NULL, review_customer = NULL,
                       review_check = CAST(:check AS JSONB)
                 WHERE market_id = :m AND article_uri = :uri
            """), {"m": market_id, "uri": v["uri"], "check": json.dumps(merged)})
        else:
            conn.execute(text("""
                UPDATE bw_market_articles SET review_check = CAST(:check AS JSONB)
                 WHERE market_id = :m AND article_uri = :uri
            """), {"m": market_id, "uri": v["uri"], "check": json.dumps(merged)})
        conn.commit()
    return out


def _written(value: Any, limit: int) -> Optional[str]:
    """A headline or summary the model wrote, or None for anything empty."""
    text_value = re.sub(r"\s+", " ", str(value or "")).strip().strip('"')
    if not text_value or text_value.lower() in ("null", "none", "n/a"):
        return None
    return text_value[:limit]


def store(conn, market_id: int, verdicts: List[Dict[str, Any]],
          model: str) -> int:
    """Write verdicts, creating the row when a post matched no phrase.

    ``score`` is left NULL rather than set to 0 for a post that arrived through
    review: it was never phrase-scored, and a zero would read as "scored, and
    scored nothing".
    """
    written = 0
    for v in verdicts:
        customer = v.get("customer")
        if v.get("followed"):
            # A followed account's post: the judge decides whether it joins
            # the market at all. Noise stays off the market, marked so it is
            # not read again; signal or commentary attaches it.
            if not (v.get("check") or {}).get("retryable"):
                conn.execute(text("""
                    UPDATE articles
                       SET social_meta = COALESCE(social_meta, '{}'::jsonb) - 'pending_review'
                                         || jsonb_build_object('follow_verdict', CAST(:verdict AS TEXT))
                     WHERE uri = :uri
                """), {"uri": v["uri"], "verdict": v["verdict"]})
            if v["verdict"] == "noise":
                written += 1
                continue
            method, origin = "watchlist", "follow"
        else:
            method, origin = "post_review", "corpus"
        conn.execute(text("""
            INSERT INTO bw_market_articles
                (market_id, article_uri, method, origin,
                 review_verdict, review_kind, review_reason, review_customer,
                 review_headline, review_summary, review_check,
                 review_model, reviewed_at)
            VALUES (:m, :uri, :method, :origin,
                    :verdict, :kind, :reason, CAST(:customer AS JSONB),
                    :headline, :summary, CAST(:check AS JSONB),
                    :model, NOW())
            ON CONFLICT (market_id, article_uri) DO UPDATE SET
                review_verdict  = EXCLUDED.review_verdict,
                review_kind     = EXCLUDED.review_kind,
                review_reason   = EXCLUDED.review_reason,
                review_customer = EXCLUDED.review_customer,
                review_headline = EXCLUDED.review_headline,
                review_summary  = EXCLUDED.review_summary,
                -- The door's answer ("relevance") is not this review's to
                -- drop: it was overwritten on 306 AI SOC rows by 15 Nov 2026.
                review_check    = CASE
                    WHEN bw_market_articles.review_check ? 'relevance'
                    THEN COALESCE(EXCLUDED.review_check, '{}'::jsonb)
                         || jsonb_build_object('relevance',
                                               bw_market_articles.review_check->'relevance')
                    ELSE EXCLUDED.review_check END,
                review_model    = EXCLUDED.review_model,
                reviewed_at     = NOW()
        """), {"m": market_id, "uri": v["uri"], "verdict": v["verdict"],
               "kind": v["kind"], "reason": v["reason"], "model": model,
               "method": method, "origin": origin,
               "customer": json.dumps(customer) if customer else None,
               "headline": v.get("headline"), "summary": v.get("summary"),
               "check": json.dumps(v["check"]) if v.get("check") else None})
        written += 1
    return written


CUSTOMER_PROMPT = """Each post below was published by a vendor in the {market} market and
announces a customer. For each one, say what it tells a reader about that
customer.

- "name": the organisation named as the customer, exactly as written, or null
  when no organisation is named. A description is not a name: "a Fortune 500
  retailer", "one of our customers", "three banks" and "multiple federal
  agencies" are all null. A pronoun is not a name: "they", "the team", "this
  company" are null. A person's name is not an organisation. The vendor itself,
  its own products and platforms, a partner or reseller delivering the deal,
  and a company that co-wrote or published the case study, are not the
  customer.
- "speaker": "customer" when a named person from the customer is quoted or
  presented speaking about it; otherwise "vendor".
- "stage": "case_study" when the source is a published account of a specific
  customer's actual deployment, with concrete workflow or results, or when
  the post names or links to such a published study. Use this stage for the
  study itself even if it reports the product in use. The customer may be
  anonymous. A hypothetical example or general claim about customers does not
  qualify. Otherwise use "in_use" when the customer is running it; "evaluation"
  for a pilot or evaluation; "existing" for a business review or visit with
  a customer already using it; and "unclear" when the stage is unclear.

Judge only what the text actually says. Reply with a JSON array, one object per
post, in the same order, no prose:
[{{"n": 1, "name": "Virgin Money", "speaker": "customer", "stage": "in_use"}},
 {{"n": 2, "name": null, "speaker": "vendor", "stage": "case_study"}}]

Posts:
{posts}"""


def customer_candidates(conn, market_id: int, *, limit: int = 200,
                        redo: bool = False) -> List[Dict[str, Any]]:
    """Posts already judged "customer" that have no customer reading yet."""
    where = ["ma.market_id = :m", "ma.review_kind = 'customer'"]
    if not redo:
        where.append("ma.review_customer IS NULL")
    rows = conn.execute(text(f"""
        SELECT DISTINCT ON (a.uri)
               a.uri, a.title, a.summary, b.display_name AS vendor
        FROM bw_market_articles ma
        JOIN articles a ON a.uri = ma.article_uri
        JOIN bw_article_categories bac ON bac.article_uri = a.uri
        JOIN bw_market_brands mb ON mb.brand_id = bac.brand_id
                                 AND mb.market_id = ma.market_id
        JOIN bw_brands b ON b.id = bac.brand_id
        WHERE {' AND '.join(where)}
        ORDER BY a.uri, {_PUBLISHER_ORDER_SQL}
        LIMIT :lim
    """), {"m": market_id, "lim": int(limit)}).mappings().all()
    return [dict(r) for r in rows]


async def _read_customers(market_name: str, posts: List[Dict[str, Any]],
                          model: str) -> Dict[str, Dict[str, Any]]:
    """One model call over one batch of customer posts. uri -> reading."""
    import litellm

    from app.ai_models import extract_json_response, resolve_litellm_call_params

    prompt = CUSTOMER_PROMPT.format(market=market_name, posts=_render(posts))
    response = await litellm.acompletion(
        **resolve_litellm_call_params(model),
        messages=[{"role": "user", "content": prompt}],
        max_tokens=min(4096, 120 * len(posts) + 300),
    )
    parsed = extract_json_response((response.choices[0].message.content or "").strip())
    if isinstance(parsed, dict):
        parsed = _as_list(parsed, "posts")
    if not isinstance(parsed, list):
        raise ValueError(f"model returned {type(parsed).__name__}, not a list")
    out: Dict[str, Dict[str, Any]] = {}
    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get("n"))
        except (TypeError, ValueError):
            continue
        if not 1 <= n <= len(posts):
            continue
        reading = _customer_of({"kind": "customer", "customer": item})
        if reading:
            out[posts[n - 1]["uri"]] = reading
    return out


async def read_customers(conn, market_id: int, market_name: str, *,
                         limit: int = 200, batch: int = DEFAULT_BATCH,
                         redo: bool = False) -> Dict[str, Any]:
    """Fill in the customer reading for posts judged "customer" without one.

    Separate from ``review`` on purpose. Re-running the review prompt over
    posts it has already judged re-rolls the verdict — a redo over 29 customer
    posts moved 11 of them to noise or another kind — and the verdict is meant
    to be given once. This pass takes the verdict as given and asks only the
    three customer questions.
    """
    model = _model()
    posts = customer_candidates(conn, market_id, limit=limit, redo=redo)
    result: Dict[str, Any] = {"model": model, "candidates": len(posts),
                              "read": 0, "batches": 0, "failed_batches": 0}
    for start in range(0, len(posts), batch):
        chunk = posts[start:start + batch]
        result["batches"] += 1
        try:
            readings = await _read_customers(market_name, chunk, model)
        except Exception as exc:  # noqa: BLE001
            result["failed_batches"] += 1
            logger.warning("customer reading batch failed (%d posts): %s",
                           len(chunk), exc)
            continue
        for uri, reading in readings.items():
            conn.execute(text("""
                UPDATE bw_market_articles
                   SET review_customer = CAST(:customer AS JSONB)
                 WHERE market_id = :m AND article_uri = :uri
            """), {"m": market_id, "uri": uri, "customer": json.dumps(reading)})
            result["read"] += 1
        conn.commit()
    return result


async def review(conn, market_id: int, market_name: str, *,
                 limit: int = 200, batch: int = DEFAULT_BATCH,
                 days: Optional[int] = None, redo: bool = False,
                 kinds: Optional[List[str]] = None,
                 dry_run: bool = False, force: bool = False,
                 uris: Optional[List[str]] = None) -> Dict[str, Any]:
    """Read unreviewed vendor posts and record what each one is."""
    model = _model()
    posts = candidates(conn, market_id, limit=limit, days=days, redo=redo,
                       kinds=kinds, force=force, uris=uris)
    # End the read's transaction before the model calls. Postgres closes a
    # connection left idle inside a transaction for 60 seconds, and a chunk
    # with the judge takes longer than that (17 Nov 2026: the store failed
    # with "SSL connection has been closed unexpectedly").
    conn.rollback()
    result: Dict[str, Any] = {
        "model": model, "candidates": len(posts), "reviewed": 0,
        "batches": 0, "failed_batches": 0, "dry_run": dry_run,
        "counts": {v: 0 for v in VERDICTS}, "samples": [],
    }
    if not posts or dry_run:
        result["samples"] = [
            {"vendor": p["vendor"], "title": p["title"]} for p in posts[:10]]
        return result

    for start in range(0, len(posts), batch):
        chunk = posts[start:start + batch]
        result["batches"] += 1
        verdicts, failed = await judge_each(market_name, chunk, model)
        result["failed_posts"] = result.get("failed_posts", 0) + failed
        if not verdicts:
            result["failed_batches"] += 1
            continue
        loop_stats = await validate_and_correct(market_name, verdicts)
        for key, n in loop_stats.items():
            result.setdefault("validation", {}).setdefault(key, 0)
            result["validation"][key] += n
        by_uri = {p["uri"]: p for p in chunk}
        for v in verdicts:
            result["counts"][v["verdict"]] += 1
            if v["verdict"] == "signal" and len(result["samples"]) < 15:
                post = by_uri.get(v["uri"], {})
                result["samples"].append({
                    "vendor": post.get("vendor"), "title": post.get("title"),
                    "kind": v["kind"], "reason": v["reason"],
                })
        result["reviewed"] += store(conn, market_id, verdicts, model)
        conn.commit()

    try:
        result["recurring_launches"] = mark_recurring_launches(conn, market_id)
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        conn.rollback()
        logger.warning("recurring-launch pass failed: %s", exc)

    # Customer posts judged before the reading existed, or whose reading the
    # model left out, get it here without their verdict being re-asked. Not on
    # a read of named articles: this pass is market-wide and the nightly run's.
    if uris:
        return result
    try:
        result["customers"] = await read_customers(conn, market_id, market_name,
                                                   limit=limit, batch=batch)
    except Exception as exc:  # noqa: BLE001
        logger.warning("customer reading pass failed: %s", exc)
    return result


# ---------------------------------------------------------------------------
# Earned coverage — candidates, judgement, storage
# ---------------------------------------------------------------------------

#: Registry terms shorter than this are not scanned for on their own. "Arc",
#: "Hunt" and "Radiant" are company names and also ordinary words, and the
#: registry already marks those ``qualification_required``; this is a floor
#: under the ones it has not marked.
EARNED_MIN_TERM = 4


def _earned_press_sql(alias: str = "a") -> str:
    """Trade press: not a social post, not the company's own publishing.

    ``social_sources.earned_news_sql`` is the house predicate and would be the
    obvious thing to call, but it also requires ``analyzed = true``. That gate
    exists for Brand Watcher's metric queries, where an unenriched row would
    skew a count. Nothing here reads an enrichment field — the model is given
    the title and summary, which every row has — and the gate would discard 93
    of 249 earned articles in the AI-SOC corpus. Dropping a third of the
    scarcest input to satisfy a gate written for a different purpose would
    defeat the feature, so the two source tests are used without it.
    """
    from app.services.social_sources import owned_src_sql, social_src_sql

    return (f"NOT {social_src_sql(alias + '.news_source')}"
            f" AND NOT {owned_src_sql(alias + '.bias_source')}")


def earned_candidates(conn, market_id: int, *, limit: int = 100,
                      days: Optional[int] = None,
                      redo: bool = False,
                      uris: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Trade-press articles naming at least one of the market's vendors.

    The term scan is a prefilter, not an attribution. It answers "is it worth
    paying a model to read this", and the model decides who the article is
    actually about. A term that appears only in the body still qualifies the
    article for reading, because a funding story often names the company once
    in the lede and the scan cannot tell the lede from the tail.

    Terms come from ``bw_entity_query_terms``, which the registry already
    maintains, so a vendor whose display name differs from how the press
    writes it is found through its aliases.
    """
    where = ["ma.market_id = :m", _earned_press_sql("a")]
    params: Dict[str, Any] = {"m": market_id, "lim": int(limit),
                              "minlen": EARNED_MIN_TERM}
    if not redo:
        where.append("(ma.review_verdict IS NULL OR (ma.review_verdict = 'commentary' "
                     "AND ma.review_check->'press'->>'retryable' = 'true'))")
    if uris:
        where.append("a.uri = ANY(:uris)")
        params["uris"] = list(uris)
    if days:
        from datetime import timedelta

        where.append("COALESCE(a.publication_date, a.submission_date) >= :since")
        params["since"] = (datetime.now(timezone.utc)
                           - timedelta(days=int(days))).strftime("%Y-%m-%dT%H:%M:%S")

    rows = conn.execute(text(f"""
        SELECT a.uri, a.title, a.summary, a.news_source, a.url, a.topic,
               (SELECT r.raw_markdown FROM raw_articles r WHERE r.uri = a.uri) AS full_text,
               COALESCE(a.publication_date, a.submission_date) AS published,
               ARRAY(
                   SELECT DISTINCT b.display_name
                     FROM bw_entity_query_terms t
                     JOIN bw_brands b ON b.id = t.brand_id
                     JOIN bw_market_brands mb ON mb.brand_id = t.brand_id
                                             AND mb.market_id = ma.market_id
                    WHERE t.enabled
                      AND mb.role <> 'excluded'
                      AND LENGTH(t.normalized_term) >= :minlen
                      AND (a.title ILIKE '%' || t.term || '%'
                           OR a.summary ILIKE '%' || t.term || '%')
                    LIMIT {EARNED_MAX_CANDIDATES}
               ) AS vendors
          FROM bw_market_articles ma
          JOIN articles a ON a.uri = ma.article_uri
         WHERE {' AND '.join(where)}
           -- Naming a vendor is a condition of selection, not a filter applied
           -- afterwards. Left to Python, ``limit`` would bound the *scan*: a
           -- limit of 10 returned the ten newest earned articles and then kept
           -- the one that named a vendor. The caller is budgeting model calls,
           -- so the limit has to count articles that will actually be read.
           AND EXISTS (
               SELECT 1
                 FROM bw_entity_query_terms t
                 JOIN bw_market_brands mb ON mb.brand_id = t.brand_id
                                          AND mb.market_id = ma.market_id
                WHERE t.enabled
                  AND mb.role <> 'excluded'
                  AND LENGTH(t.normalized_term) >= :minlen
                  AND (a.title ILIKE '%' || t.term || '%'
                       OR a.summary ILIKE '%' || t.term || '%'))
         ORDER BY COALESCE(a.publication_date, a.submission_date) DESC
         LIMIT :lim
    """), params).mappings().all()

    return [dict(r) for r in rows if r["vendors"]]


def _render_earned(posts: List[Dict[str, Any]]) -> str:
    lines = []
    for i, post in enumerate(posts, 1):
        body = source_body(post).replace("\n", " ")
        named = ", ".join(post.get("vendors") or [])
        lines.append(f"{i}. {post.get('title') or ''}\n"
                     f"   {body}\n"
                     f"   companies named: {named}")
    return "\n".join(lines)


async def _judge_earned(market_name: str, posts: List[Dict[str, Any]],
                        model: str) -> List[Dict[str, Any]]:
    """One model call over one batch of trade-press articles."""
    import litellm

    from app.ai_models import extract_json_response, resolve_litellm_call_params

    prompt = EARNED_PROMPT.format(market=market_name,
                                  posts=_render_earned(posts))
    response = await litellm.acompletion(
        **resolve_litellm_call_params(model),
        messages=[{"role": "user", "content": prompt}],
        max_tokens=min(4096, 220 * len(posts) + 400),
    )
    raw = (response.choices[0].message.content or "").strip()
    parsed = extract_json_response(raw)
    if isinstance(parsed, dict):
        parsed = _as_list(parsed, "articles")
    if not isinstance(parsed, list):
        raise ValueError(f"model returned {type(parsed).__name__}, not a list")

    by_index: Dict[int, Dict[str, Any]] = {}
    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get("n"))
        except (TypeError, ValueError):
            continue
        if 1 <= n <= len(posts):
            by_index[n] = item

    out = []
    for i, post in enumerate(posts, 1):
        item = by_index.get(i)
        if not item:
            continue
        verdict = str(item.get("verdict") or "").strip().lower()
        if verdict not in VERDICTS:
            continue
        kind = (str(item.get("kind") or "other").strip().lower())[:24]
        company = (str(item.get("company") or "").strip() or None)

        # The prompt states both rules; models agree and then do it anyway, so
        # each is enforced here too. An article about nobody cannot be signal,
        # whatever the model called it.
        if company is None and verdict == "signal":
            verdict = "commentary" if kind not in ("event", "other") else "noise"
        if kind in ("event", "opinion") and verdict == "signal":
            verdict = "commentary" if kind == "opinion" else "noise"

        # The model must pick from the list it was shown. A name it invented,
        # or one belonging to a company we did not offer, is dropped rather
        # than matched loosely — attributing an event to the wrong vendor is
        # worse than attributing it to none.
        offered = {v.lower(): v for v in (post.get("vendors") or [])}
        matched = offered.get((company or "").lower())
        if company and not matched:
            company, verdict = None, ("noise" if verdict == "signal" else verdict)

        out.append({
            "uri": post["uri"],
            "verdict": verdict,
            "kind": kind,
            "reason": (str(item.get("reason") or "").strip())[:400],
            "vendor": matched,
        })
    return out


def store_earned(conn, market_id: int, verdicts: List[Dict[str, Any]],
                 model: str) -> int:
    """Write the verdict, and link the article to the company it is about.

    The link is what the ``coverage`` extractor reads. It is written on the
    ``earned_news`` channel, which is what makes the evidence independent when
    the extractor keys it: a publisher's domain is one voice, and it is not
    the vendor's.
    """
    from app.services import entity_content

    written = 0
    for v in verdicts:
        # Jev's check goes under its own key, "press". The vendor review
        # re-reads a wire release that has no "kind" check to write its
        # headline, and must keep doing so.
        conn.execute(text("""
            UPDATE bw_market_articles
               SET review_verdict = :verdict,
                   review_kind    = :kind,
                   review_reason  = :reason,
                   review_model   = :model,
                   review_check   = CASE WHEN CAST(:check AS JSONB) IS NULL
                                         THEN review_check - 'press'
                                         ELSE COALESCE(review_check, '{}'::jsonb)
                                              || jsonb_build_object('press', CAST(:check AS JSONB))
                                    END,
                   reviewed_at    = NOW()
             WHERE market_id = :m AND article_uri = :uri
        """), {"m": market_id, "uri": v["uri"], "verdict": v["verdict"],
               "kind": v["kind"], "reason": v["reason"], "model": model,
               "check": json.dumps(v["check"]) if v.get("check") else None})

        if v.get("vendor"):
            brand_id = conn.execute(text("""
                SELECT b.id FROM bw_brands b
                 JOIN bw_market_brands mb ON mb.brand_id = b.id
                                         AND mb.market_id = :m
                WHERE b.display_name = :name
                LIMIT 1
            """), {"m": market_id, "name": v["vendor"]}).scalar()
            if brand_id:
                entity_content.link_content(
                    conn, brand_id=int(brand_id), article_uri=v["uri"],
                    relationship="about", channel="earned_news",
                    attribution_method="classifier",
                    metadata={"model": model, "kind": v["kind"]})
        written += 1
    return written


async def _check_earned(verdicts: List[Dict[str, Any]],
                        by_uri: Dict[str, Dict[str, Any]]) -> None:
    """Jev's second reading of each press signal's kind, in place.

    Vendor posts always had it; press had none, so a reading went to the page
    as the first model gave it. Adweek's piece on Noom's "Lose for Keeps" ad
    was filed as a product launch and led Oviva's front page (7 Oct 2026).
    The same questions as a vendor post, minus the headline ones: a press
    item shows the publisher's own title, which is not ours to check.

    Not news: the item becomes commentary. A kind Jev does not support: it
    takes Jev's kind when that is one shown on the page, and is commentary
    otherwise. Jev unreachable: keep an update and retry the review next pass.
    """
    todo = [v for v in verdicts
            if v.get("verdict") == "signal" and v.get("kind") in EVENT_KINDS]
    if not todo:
        return
    gate = asyncio.Semaphore(_CHECK_CONCURRENCY)

    async def one(v: Dict[str, Any]) -> None:
        post = by_uri.get(v["uri"]) or {}
        body = f"{post.get('title') or ''}\n\n{source_body(post)}"
        v["check"] = None
        async with gate:
            try:
                v["check"] = await asyncio.to_thread(
                    check_one, body, {"kind": v["kind"], "vendor": v.get("vendor")})
            except Exception as exc:  # noqa: BLE001 — never fail the review over the check
                logger.warning("press check failed for %s: %s", v.get("uri"), exc)

    await asyncio.gather(*(one(v) for v in todo))
    for v in todo:
        check = v.get("check")
        if not check:
            _hold_for_retry(v, "the checker did not answer")
            continue
        k = check.get("kind") or {}
        choice = (k.get("choice") or "").lower()
        if float(check.get("is_news", 1.0)) < NEWS_MIN:
            check["outcome"] = "not news"
            v["verdict"] = "commentary"
        elif choice != v["kind"] and float(k.get("p_drafted") or 0.0) < KIND_MIN_SUPPORT:
            check["drafted_kind"] = v["kind"]
            if choice in EVENT_KINDS:
                check["outcome"] = f"re-kinded {v['kind']} -> {choice}"
                v["kind"] = choice
                # Scored on Jev's own kind from here on.
                k["p_drafted"] = float(k.get("confidence") or 0.0)
            else:
                check["outcome"] = f"kind {v['kind']} not supported ({choice})"
                v["verdict"] = "commentary"
        else:
            check["outcome"] = "confirmed"


def _has_full_text(post: Dict[str, Any]) -> bool:
    full = _clean_full_text(post.get("full_text") or "", post.get("title") or "")
    return len(full) >= MIN_FULL_TEXT_CHARS


async def fetch_press_text(conn, posts: List[Dict[str, Any]]) -> int:
    """Fetch the article for each press item we hold only a summary of, and
    keep it in ``raw_articles``. Returns how many were fetched.

    The press reader, like the vendor one, was reading the stored summary:
    under 300 characters for 74% of press items, with the article held for
    10% (17 Nov 2026). A plain page request only; a site that refuses it
    leaves the item on its summary.
    """
    from app.services.market_collect import keep_full_text
    from app.sourcecheck import extract as ex
    from app.sourcecheck.fetchers import DirectFetcher

    todo = [p for p in posts if not _has_full_text(p)
            and str(p.get("url") or p.get("uri") or "").startswith("http")]
    if not todo:
        return 0
    gate = asyncio.Semaphore(_JUDGE_CONCURRENCY)
    fetcher = DirectFetcher()

    async def one(post: Dict[str, Any]) -> None:
        async with gate:
            try:
                cap = await fetcher.fetch(post.get("url") or post["uri"], timeout=20,
                                          max_bytes=2_000_000,
                                          title_hint=post.get("title"),
                                          summary=post.get("summary"))
            except Exception as exc:  # noqa: BLE001 — the summary is still read
                logger.warning("press fetch failed for %s: %s", post.get("uri"), exc)
                return
        body = (cap.body_text or "").strip()
        if cap.quality in ex.USABLE and len(body) >= MIN_FULL_TEXT_CHARS:
            post["full_text"], post["fetched"] = body, True

    await asyncio.gather(*(one(p) for p in todo))
    got = [p for p in todo if p.get("fetched")]
    for post in got:
        keep_full_text(conn, post["uri"], post["full_text"], post.get("topic") or "")
    conn.commit()
    return len(got)


async def _judge_earned_each(market_name: str, posts: List[Dict[str, Any]],
                             model: str) -> Tuple[List[Dict[str, Any]], int]:
    """Read each press article in a call of its own, twice, as ``judge_each``
    does for vendor posts. Returns the readings and the number that failed."""
    gate = asyncio.Semaphore(_JUDGE_CONCURRENCY)

    async def read(post: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        async with gate:
            try:
                return await _judge_earned(market_name, [post], model)
            except Exception as exc:  # noqa: BLE001 — one bad article is not a failed run
                logger.warning("press review failed for %s: %s", post.get("uri"), exc)
                return None

    async def one(post: Dict[str, Any]) -> Optional[List[Dict[str, Any]]]:
        first, second = await asyncio.gather(read(post), read(post))
        for reading in (first, second):
            if reading and reading[0].get("verdict") == "signal":
                return reading
        return first or second

    parts = await asyncio.gather(*(one(p) for p in posts))
    return ([v for part in parts if part for v in part],
            sum(1 for part in parts if not part))


async def _find_missed_earned(market_name: str, verdicts: List[Dict[str, Any]],
                              by_uri: Dict[str, Dict[str, Any]]) -> int:
    """A second look at each press article the writer did not call a
    development, as ``_find_missed`` gives vendor posts. Jev reads it; one
    Jev reads as a development is read again by the corrector model, and
    that reading then goes through the same check and judge. Three analyst
    rankings (Exaforce twice, Swimlane) went off the page as "not a news
    event" in the 17 Nov 2026 trial."""
    todo = [v for v in verdicts if v.get("verdict") != "signal" and by_uri.get(v["uri"])]
    gate = asyncio.Semaphore(_CHECK_CONCURRENCY)
    found = 0

    async def one(v: Dict[str, Any]) -> None:
        nonlocal found
        post = by_uri[v["uri"]]
        async with gate:
            try:
                got = await asyncio.to_thread(
                    missed_development, f"{post.get('title') or ''}\n\n{source_body(post)}",
                    None)
            except Exception as exc:  # noqa: BLE001 — the first reading stands
                logger.warning("missed-development check failed for %s: %s", v.get("uri"), exc)
                return
            if not got or got["is_news"] < CHECK_MIN_SUPPORT or got["kind"] in (None, "other"):
                return
            try:
                again = await _judge_earned(market_name, [post], _corrector_model())
            except Exception as exc:  # noqa: BLE001
                logger.warning("press second read failed for %s: %s", v.get("uri"), exc)
                return
        if again and again[0].get("verdict") == "signal":
            v.update(again[0])
            v["missed"] = got
            found += 1

    await asyncio.gather(*(one(v) for v in todo))
    return found


EARNED_JUDGE_PROMPT = """You are the last check before a press article is posted on a
market-intelligence news page as a development at a company.

The item says:
  TYPE: {kind}
  COMPANY: {vendor}
  WHAT HAPPENED: {reason}

The article, titled "{title}":
{source}

The TYPEs this page uses:
{kinds}

The item is WRONG if any of these hold:
- the article does not report a specific development at COMPANY: it only
  mentions COMPANY, quotes its staff, lists it among others, or is about
  another company;
- WHAT HAPPENED states something the article does not say;
- the TYPE is wrong for what happened, by the definitions above;
- the article is a roundup, opinion piece, market forecast or guide.
Wording and what was left out do not make it wrong.

Answer with JSON only: {{"verdict": "right" | "wrong", "why": "<one sentence if wrong, else empty>",
"type": "<the right TYPE when the TYPE is wrong and the rest holds, else null>",
"what_happened": "<when the article does report a development at COMPANY but WHAT
HAPPENED misstates it: a short phrase stating it as the article does, else null>"}}"""


async def _judge_earned_one(v: Dict[str, Any], post: Dict[str, Any]) -> Dict[str, Any]:
    import litellm

    from app.ai_models import extract_json_response, resolve_litellm_call_params

    model = _judge_model()
    prompt = EARNED_JUDGE_PROMPT.format(
        kind=v.get("kind"), vendor=v.get("vendor"), reason=v.get("reason") or "(none)",
        title=post.get("title") or "",
        kinds="\n".join(f"- {k}: {d}" for k, d in KIND_CRITERIA.items()),
        source=source_body(post)[:CHECK_SOURCE_CHARS])
    for _ in range(2):
        try:
            response = await litellm.acompletion(
                **resolve_litellm_call_params(model),
                messages=[{"role": "user", "content": prompt}], max_tokens=1200)
            parsed = extract_json_response((response.choices[0].message.content or "").strip())
            if isinstance(parsed, dict) and parsed.get("verdict") in ("right", "wrong"):
                return {"verdict": parsed["verdict"], "model": model,
                        "why": str(parsed.get("why") or "")[:400],
                        "type": (str(parsed.get("type") or "").strip().lower() or None),
                        "what_happened": (str(parsed.get("what_happened") or "").strip()[:400]
                                          or None)}
        except Exception as exc:  # noqa: BLE001 — an unanswered item is not posted
            logger.warning("press judge failed for %s: %s", v.get("uri"), exc)
    return {"verdict": "unanswered", "model": model, "why": "the judge did not answer"}


async def judge_earned_before_posting(verdicts: List[Dict[str, Any]],
                                      by_uri: Dict[str, Dict[str, Any]]) -> Dict[str, int]:
    """The judge reads every press signal before it is posted, in place.

    Wrong only in its type, and the judge names a type the page shows: the
    item takes that type, Jev checks it, and the judge reads it again. Still
    not right: the item stays in the vendor's coverage as commentary, with
    the reason under ``held``.
    """
    gate = asyncio.Semaphore(_JUDGE_ITEM_CONCURRENCY)

    async def read(v: Dict[str, Any]) -> None:
        async with gate:
            v["judge"] = await _judge_earned_one(v, by_uri.get(v["uri"]) or {})

    todo = [v for v in verdicts if v.get("verdict") == "signal"]
    await asyncio.gather(*(read(v) for v in todo))
    stats = {"judged": len(todo), "judge_wrong": 0, "judge_fixed": 0, "held": 0}
    retry = []
    for v in todo:
        judge = v["judge"]
        if judge["verdict"] != "wrong":
            continue
        stats["judge_wrong"] += 1
        fix, note = judge.get("type"), judge.get("what_happened")
        if note in ("null", "none"):
            note = None
        if fix in EVENT_KINDS and fix != v.get("kind"):
            v["judge_first"], v["kind_before_judge"], v["kind"] = judge, v["kind"], fix
            if note:
                v["reason"] = note
            retry.append(v)
        elif note and fix in (None, "null", v.get("kind")):
            # The development is real and our note of it was wrong: Mave's
            # "$34M Series A" for a $28M Series A plus a $6M seed.
            v["judge_first"], v["reason"] = judge, note
            retry.append(v)
    if retry:
        await _check_earned([v for v in retry if v.get("kind_before_judge")], by_uri)
        again = [v for v in retry if v.get("verdict") == "signal"]
        await asyncio.gather(*(read(v) for v in again))
        stats["judge_fixed"] = sum(1 for v in again if v["judge"]["verdict"] == "right")
    for v in todo:
        check = v.get("check") or {}
        check["judge"] = v["judge"]
        if v.get("missed"):
            check["missed"] = v["missed"]
        if v.get("judge_first"):
            check["judge_first"] = v["judge_first"]
            if v.get("kind_before_judge"):
                check["drafted_kind"] = check.get("drafted_kind") or v["kind_before_judge"]
        if v.get("verdict") == "signal" and v["judge"]["verdict"] != "right":
            check["held"] = f"the judge: {v['judge'].get('why') or v['judge']['verdict']}"
            v["verdict"] = "commentary"
            stats["held"] += 1
            if v["judge"]["verdict"] != "wrong":
                check["retryable"] = True
        v["check"] = check
    stats["retryable"] = sum(bool((v.get("check") or {}).get("retryable")) for v in verdicts)
    return stats


async def review_earned(conn, market_id: int, market_name: str, *,
                        limit: int = 100, batch: int = DEFAULT_BATCH,
                        days: Optional[int] = None, redo: bool = False,
                        dry_run: bool = False,
                        uris: Optional[List[str]] = None) -> Dict[str, Any]:
    """Read unreviewed trade-press articles and record who and what."""
    model = _model()
    posts = earned_candidates(conn, market_id, limit=limit, days=days,
                              redo=redo, uris=uris)
    result: Dict[str, Any] = {
        "model": model, "candidates": len(posts), "reviewed": 0,
        "batches": 0, "failed_batches": 0, "dry_run": dry_run,
        "attributed": 0, "counts": {v: 0 for v in VERDICTS}, "samples": [],
    }
    if not posts or dry_run:
        result["samples"] = [{"title": p["title"], "vendors": p["vendors"]}
                             for p in posts[:10]]
        if not dry_run:
            result["happened"] = await _read_happened_safely(conn, market_id)
        return result

    # End the read's transaction before the fetches and model calls: Postgres
    # closes a connection left idle inside a transaction for 60 seconds.
    conn.rollback()
    try:
        result["fetched"] = await fetch_press_text(conn, posts)
    except Exception as exc:  # noqa: BLE001 — the summaries are still read
        conn.rollback()
        logger.warning("press full-text fetch failed: %s", exc)

    for start in range(0, len(posts), batch):
        chunk = posts[start:start + batch]
        result["batches"] += 1
        verdicts, failed = await _judge_earned_each(market_name, chunk, model)
        result["failed_posts"] = result.get("failed_posts", 0) + failed
        if not verdicts:
            result["failed_batches"] += 1
            continue
        by_uri = {p["uri"]: p for p in chunk}
        missed = await _find_missed_earned(market_name, verdicts, by_uri)
        result.setdefault("validation", {}).setdefault("missed_found", 0)
        result["validation"]["missed_found"] += missed
        await _check_earned(verdicts, by_uri)
        judged = await judge_earned_before_posting(verdicts, by_uri)
        for key, n in judged.items():
            result.setdefault("validation", {}).setdefault(key, 0)
            result["validation"][key] += n
        for v in verdicts:
            result["counts"][v["verdict"]] += 1
            if v.get("vendor"):
                result["attributed"] += 1
            if v["verdict"] == "signal" and len(result["samples"]) < 15:
                result["samples"].append({
                    "vendor": v.get("vendor"),
                    "title": by_uri.get(v["uri"], {}).get("title"),
                    "kind": v["kind"], "reason": v["reason"],
                })
        result["reviewed"] += store_earned(conn, market_id, verdicts, model)
        conn.commit()
    result["happened"] = await _read_happened_safely(conn, market_id)
    return result


# ---------------------------------------------------------------------------
# When a reported development happened, as against when it was reported
# ---------------------------------------------------------------------------
#
# The coverage extractor dated every press event by the article's publication
# date. A piece published on 8 Oct 2026 that recalled Cisco closing its Astrix
# purchase on 29 June put a June deal at the top of October's market moves.
# This pass reads, for each press signal, the date the article gives for the
# development itself, and the extractor uses it when there is one.
#
# The reading is stored in ``bw_market_articles.review_check`` under the key
# ``happened``: {"date": "YYYY-MM-DD" or null, "precision": "day" | "month" |
# null, "model", "read_at"}. A null date means the article gave none, or
# described the development as current; the publication date stands.

#: Press signals read per run. Most runs see a handful; the first run on a
#: site works through the backlog a few hundred at a time.
HAPPENED_LIMIT = int(os.getenv("MARKET_HAPPENED_LIMIT", "300") or 300)
HAPPENED_BATCH = 15
#: A stated date further back than this is a misreading (a founding year, a
#: product's first release), not the date of the development reported.
HAPPENED_MAX_YEARS = 5

HAPPENED_PROMPT = """Each item below is a news article reporting a development at a company,
with the date the article was published.

For each one, give the date on which the development itself happened, as the
article states it. A deal closing, a round being announced, a product
launching, a breach being disclosed: the date of that, not of the article.

- "YYYY-MM-DD" when the article gives the day. Work out relative dates
  ("on Tuesday", "last week") from the publication date.
- "YYYY-MM" when it gives only the month.
- null when the article gives no date for the development, or describes it as
  happening now ("today", "this week", "has announced"). The publication date
  is used then, so null is the right answer for ordinary same-day news.

Never give the date of something else in the article: a founding year, an
earlier funding round, a past product release, a date in the future.

Reply with a JSON array, one object per article, in the same order, no prose:
[{{"n": 1, "happened": "2026-06-29"}}, {{"n": 2, "happened": null}}]

Articles:
{articles}"""


def _published_day(value: Any) -> Optional[datetime]:
    raw = str(value or "")[:10]
    try:
        return datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def happened_reading(value: Any, published: Optional[datetime]) -> Tuple[Optional[str], Optional[str]]:
    """The model's answer as (date, precision), or (None, None) when it is
    not a usable date for this article."""
    raw = str(value or "").strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        fmt, precision = "%Y-%m-%d", "day"
    elif re.fullmatch(r"\d{4}-\d{2}", raw):
        fmt, precision = "%Y-%m", "month"
    else:
        return None, None
    try:
        day = datetime.strptime(raw, fmt).replace(tzinfo=timezone.utc)
    except ValueError:
        return None, None
    if published is not None:
        # After publication cannot be what the article reports as done; a
        # month reading of the publication month itself is just "now".
        if day > published + timedelta(days=1):
            return None, None
        if precision == "month" and (day.year, day.month) == (published.year, published.month):
            return None, None
        if day < published - timedelta(days=365 * HAPPENED_MAX_YEARS):
            return None, None
    return day.strftime("%Y-%m-%d"), precision


def happened_candidates(conn, market_id: int, *, limit: int = HAPPENED_LIMIT) -> List[Dict[str, Any]]:
    """Press signals whose event date nobody has read yet, newest first."""
    rows = conn.execute(text(f"""
        SELECT a.uri, a.title, a.summary, ma.review_reason,
               COALESCE(a.publication_date, a.submission_date) AS published
          FROM bw_market_articles ma
          JOIN articles a ON a.uri = ma.article_uri
         WHERE ma.market_id = :m
           AND ma.review_verdict = 'signal'
           AND {_earned_press_sql("a")}
           AND NOT (COALESCE(ma.review_check, '{{}}'::jsonb) ? 'happened')
         ORDER BY COALESCE(a.publication_date, a.submission_date) DESC
         LIMIT :lim
    """), {"m": market_id, "lim": int(limit)}).mappings().all()
    return [dict(r) for r in rows]


async def _judge_happened(articles: List[Dict[str, Any]], model: str) -> Dict[str, Any]:
    import litellm

    from app.ai_models import extract_json_response, resolve_litellm_call_params

    lines = []
    for i, art in enumerate(articles, 1):
        body = (art.get("summary") or "").strip().replace("\n", " ")
        lines.append(f"{i}. {art.get('title') or ''}\n"
                     f"   published: {str(art.get('published') or '')[:10] or 'unknown'}\n"
                     f"   development: {art.get('review_reason') or ''}\n"
                     f"   {body[:SUMMARY_CHARS]}")
    response = await litellm.acompletion(
        **resolve_litellm_call_params(model),
        messages=[{"role": "user",
                   "content": HAPPENED_PROMPT.format(articles="\n".join(lines))}],
        max_tokens=min(2048, 40 * len(articles) + 300),
        timeout=180,
    )
    parsed = extract_json_response((response.choices[0].message.content or "").strip())
    if isinstance(parsed, dict):
        parsed = _as_list(parsed, "articles")
    if not isinstance(parsed, list):
        raise ValueError(f"model returned {type(parsed).__name__}, not a list")
    out: Dict[str, Any] = {}
    for item in parsed:
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get("n"))
        except (TypeError, ValueError):
            continue
        if 1 <= n <= len(articles):
            out[articles[n - 1]["uri"]] = item.get("happened")
    return out


async def read_happened(conn, market_id: int, *, limit: int = HAPPENED_LIMIT,
                        batch: int = HAPPENED_BATCH) -> Dict[str, Any]:
    """Read the event date of each press signal that has none yet."""
    model = _model()
    todo = happened_candidates(conn, market_id, limit=limit)
    result = {"candidates": len(todo), "dated": 0, "undated": 0, "failed_batches": 0}
    for start in range(0, len(todo), batch):
        chunk = todo[start:start + batch]
        try:
            answers = await _judge_happened(chunk, model)
        except Exception as exc:  # noqa: BLE001 — the next run reads it again
            result["failed_batches"] += 1
            logger.warning("event-date batch failed (%d articles): %s", len(chunk), exc)
            continue
        now = datetime.now(timezone.utc).isoformat()
        for art in chunk:
            # An item the model skipped stays unread, for the next run.
            if art["uri"] not in answers:
                continue
            day, precision = happened_reading(answers[art["uri"]],
                                              _published_day(art.get("published")))
            result["dated" if day else "undated"] += 1
            conn.execute(text("""
                UPDATE bw_market_articles
                   SET review_check = COALESCE(review_check, '{}'::jsonb)
                                      || jsonb_build_object('happened', CAST(:h AS JSONB))
                 WHERE market_id = :m AND article_uri = :uri
            """), {"m": market_id, "uri": art["uri"],
                   "h": json.dumps({"date": day, "precision": precision,
                                    "model": model, "read_at": now})})
        conn.commit()
    return result


async def _read_happened_safely(conn, market_id: int) -> Dict[str, Any]:
    try:
        return await read_happened(conn, market_id)
    except Exception as exc:  # noqa: BLE001 — never fail the review over the dates
        conn.rollback()
        logger.warning("market %s event-date pass failed: %s", market_id, exc)
        return {"error": str(exc)[:200]}


# ---------------------------------------------------------------------------
# Practitioner posts: is it about this market, and does it say anything?
# ---------------------------------------------------------------------------
#
# The Social panel was filtered by phrases alone, so a political joke reply
# ("@PnL63962200 Hamas in response: We have AI SOC") matched "AI SOC" and was
# shown. Each practitioner post is now read once by Jev, and the verdict is
# stored under review_check.social. The page shows a post only when both
# answers pass. An unchecked post (Jev unreachable, or not read yet) is
# shown on the phrase filters, and read on the next pass.

#: Least probability for a practitioner post to be shown.
SOCIAL_MIN = 0.5
#: On topic needs more than the other answers: at 0.5 to 0.6 sat stock-price
#: lists, an email-triage post and a coding-agents thread (27 Sep 2026).
SOCIAL_ON_TOPIC_MIN = 0.6
#: At or above this, a practitioner post is a company advertising itself
#: (@splunk on its own launch, @lumutech on its patent).
SELF_PROMO_MAX = 0.6
#: Accounts that are programs, not practitioners: @grok answers questions,
#: news bots repost headlines.
_BOT_AUTHOR = re.compile(r"^(grok|perplexity|chatgpt|gemini|copilot)$|bot$|_bot|bot_", re.I)


def _author(row: Dict[str, Any]) -> str:
    if row.get("author"):
        return str(row["author"])
    meta = row.get("social_meta")
    if isinstance(meta, str):
        try:
            meta = json.loads(meta)
        except ValueError:
            meta = None
    return str((meta or {}).get("author") or "") if isinstance(meta, dict) else ""


def _market_about(market_name: str, terms: List[str],
                  vendors: Optional[List[str]] = None) -> str:
    """The market described for a question: its name, phrases and vendors.

    The market's name alone is not enough: a customer's market is named after
    the customer ("Oviva"), so the question read "Is this post about Oviva?"
    and every post about another tracked vendor failed it, HelloBetter's data
    breach included. Naming the vendors makes the question the market's.
    """
    about = f"the {market_name} market" + (f" ({', '.join(terms[:8])})" if terms else "")
    if vendors:
        about += f", whose companies include {', '.join(vendors[:12])}"
    return about


def _market_context(conn, market_id: int) -> Tuple[str, List[str], List[str]]:
    """The market's name, collection phrases and vendor names."""
    from app.services.market_collect import market_terms

    name = conn.execute(text("SELECT name FROM bw_markets WHERE id = :m"),
                        {"m": market_id}).scalar() or ""
    terms = market_terms(conn, market_id)
    if not terms:
        # A market with no collection phrases of its own still has the
        # phrases it reads the corpus with.
        from app.services.market_corpus import context_terms
        terms = context_terms(conn, market_id)
    vendors = [r[0] for r in conn.execute(text("""
        SELECT b.display_name FROM bw_market_brands mb
          JOIN bw_brands b ON b.id = mb.brand_id
         WHERE mb.market_id = :m AND mb.role = 'vendor'
         ORDER BY mb.sort_order NULLS LAST, b.display_name
    """), {"m": market_id}).fetchall()]
    return name, terms, vendors


def _social_questions(market_name: str, terms: List[str],
                      vendors: Optional[List[str]] = None) -> Dict[str, Dict[str, Any]]:
    about = _market_about(market_name, terms, vendors)
    return {
        "on_topic": {
            "type": "noul",
            "instructions": f"Is `post` about {about}?",
            "criteria": {
                "true": "It discusses this market, its products, its vendors, or how "
                        "the people who buy or use them judge them",
                "false": "It is about something else and only uses the words in "
                         "passing, as a joke, or about another field"},
        },
        "self_promotion": {
            "type": "noul",
            "instructions": ("Is `post` a company promoting its own product, event, "
                             "patent or achievement?"),
            "criteria": {
                "true": "The author is the company, or speaks for it, and the post "
                        "advertises what that company does or has won",
                "false": "Someone else's view, news about another company, or an "
                         "independent practitioner's own experience"},
        },
        "substance": {
            "type": "noul",
            "instructions": ("Does `post` say something a practitioner in this market "
                             "would find informative: a view with a reason, an "
                             "experience, news, or analysis?"),
            "criteria": {
                "true": "It makes a point, reports something, or shares experience",
                "false": "It is a joke, a bare reply or reaction, a promotion, a job "
                         "or training post, or chatter with no point"},
        },
    }


def check_social_one(text_value: str, market_name: str,
                     terms: List[str],
                     vendors: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
    from app.services import typesafe_client

    if not typesafe_client.is_configured() or not (text_value or "").strip():
        return None
    out = typesafe_client.system_one(
        {"post": text_value[:CHECK_SOURCE_CHARS]},
        _social_questions(market_name, terms, vendors),
        use_case="services.market_post_review:check_social")
    if not out:
        return None
    a = out.get("answers") or {}
    return {"on_topic": round(float((a.get("on_topic") or {}).get("noul", 0.0)), 3),
            "substance": round(float((a.get("substance") or {}).get("noul", 0.0)), 3),
            "self_promotion": round(float((a.get("self_promotion") or {}).get("noul", 0.0)), 3),
            "model": out.get("model")}


def social_passes(row: Dict[str, Any]) -> bool:
    """Whether a practitioner post may be shown: hidden only when Jev read it
    and turned it away. An unchecked post falls back to the phrase filters,
    because "unchecked" includes "Jev could not be reached" — the TypeSafe
    credits ran out on 26 Sep 2026, and hiding unchecked posts would have
    emptied the panel."""
    if _BOT_AUTHOR.search(_author(row)):
        return False
    check = (row.get("review_check") or {}).get("social")
    if not isinstance(check, dict):
        return True
    return (float(check.get("on_topic") or 0.0) >= SOCIAL_ON_TOPIC_MIN
            and float(check.get("substance") or 0.0) >= SOCIAL_MIN
            and float(check.get("self_promotion") or 0.0) < SELF_PROMO_MAX)


def check_social_posts(market_id: int, *, days: int = 31, limit: int = 600,
                       redo: bool = False) -> Dict[str, int]:
    """Check every unchecked practitioner post in the window. Synchronous and
    on its own connection, so a caller can run it in a worker thread."""
    import concurrent.futures

    from app.database import get_database_instance

    conn = get_database_instance()._temp_get_connection()
    try:
        name, terms, vendors = _market_context(conn, market_id)
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
        rows = conn.execute(text("""
            SELECT ma.article_uri, a.title, a.summary
              FROM bw_market_articles ma
              JOIN articles a ON a.uri = ma.article_uri
             WHERE ma.market_id = :m
               AND a.social_meta IS NOT NULL
               AND a.social_meta->>'author' IS NOT NULL
               AND COALESCE(a.bias_source, '') <> 'vendor:linkedin'
               AND COALESCE(a.publication_date, a.submission_date) >= :since
               AND (:redo OR ma.review_check IS NULL OR NOT (ma.review_check ? 'social'))
             ORDER BY COALESCE(a.publication_date, a.submission_date) DESC
             LIMIT :lim
        """), {"m": market_id, "since": since, "lim": int(limit),
               "redo": bool(redo)}).fetchall()
        conn.rollback()

        def one(r):
            body = f"{r[1] or ''}\n{r[2] or ''}".strip()
            return r[0], check_social_one(body, name, terms, vendors)

        with concurrent.futures.ThreadPoolExecutor(max_workers=_CHECK_CONCURRENCY) as pool:
            results = list(pool.map(one, rows))
        stored = shown = 0
        for uri, check in results:
            if not check:
                continue
            conn.execute(text("""
                UPDATE bw_market_articles
                   SET review_check = COALESCE(review_check, '{}'::jsonb)
                                      || jsonb_build_object('social', CAST(:c AS JSONB))
                 WHERE market_id = :m AND article_uri = :u
            """), {"c": json.dumps(check), "m": market_id, "u": uri})
            stored += 1
            shown += int(social_passes({"review_check": {"social": check}}))
        conn.commit()
        return {"candidates": len(rows), "checked": stored, "shown": shown}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Customer posts: is the deal in this market, and is the vendor the supplier?
# ---------------------------------------------------------------------------
#
# The customer check above asks only whether the named organisation uses the
# publisher's product. For a large vendor that is often true and beside the
# point: "Bundesliga uses ServiceNow CRM for fan support" and "AT&T data
# scientist uses GitHub Copilot for HR chatbot" passed at 0.97 and 0.89 and
# led the AI-in-the-SOC customer highlight (9 Oct 2026). It also passed a deal
# the wrong way round: Kai Security's post about Anthropic's case study on Kai
# recorded Anthropic as Kai's customer, at 0.82. Each customer post is now read
# once more and the answers stored under review_check.customer_fit.

#: Least probability for a customer post to count as a customer win.
CUSTOMER_FIT_MIN = 0.5


def _customer_fit_questions(about: str) -> Dict[str, Dict[str, Any]]:
    return {
        # "Is it a product of the AI-in-the-SOC market" turned away Cortex
        # XSOAR (0.12) and CrowdStrike Falcon (0.11): the market is named for
        # its newest products, and a customer win in the same field counts.
        "in_market": {
            "type": "noul",
            "instructions": (f"`post` was published by `publisher`. Does "
                             f"`customer_name` buy, deploy or use `publisher`'s "
                             f"product for the line of work served by {about}? "
                             "An established product in that same field counts, "
                             "not only the market's newest kind."),
            "criteria": {
                "true": "The customer uses the product for the work this market's "
                        "products do",
                "false": "It is another line of the publisher's business, such as "
                         "CRM, HR, developer tools, search or general IT, or the "
                         "post does not say what the customer uses it for"},
        },
        # A yes/no "is the publisher the supplier" passed Kai's post about
        # Anthropic's case study on Kai at 0.74; asked as a choice between the
        # two directions, the post's "Kai uses Claude" has to decide it.
        "direction": {
            "type": "choice",
            "instructions": ("`post` was published by `publisher`. According to "
                             "`post`, who uses whose product?"),
            "criteria": {
                "customer_uses_publisher": "`customer_name` buys, deploys or uses "
                                           "`publisher`'s product or service",
                "publisher_uses_customer": "`publisher` buys, deploys or uses "
                                           "`customer_name`'s product or service, "
                                           "or the post shares `customer_name`'s "
                                           "case study about `publisher`",
                "neither": "Neither uses the other's product, or the post does "
                           "not say"},
        },
    }


def _fit_about(conn, market_id: int) -> str:
    """The market as the customer-fit question names it: its own scope text
    where it has one, otherwise its name, phrases and vendors."""
    row = conn.execute(text("""
        SELECT market_scope_description, inclusion_criteria
          FROM bw_markets WHERE id = :m
    """), {"m": market_id}).fetchone()
    scope = " ".join(x.strip() for x in (row or ()) if x and x.strip())
    name, terms, vendors = _market_context(conn, market_id)
    return f"the {name} market ({scope})" if scope else _market_about(name, terms, vendors)


def check_customer_fit_one(text_value: str, publisher: str, customer_name: str,
                           about: str) -> Optional[Dict[str, Any]]:
    from app.services import typesafe_client

    if not typesafe_client.is_configured() or not (text_value or "").strip():
        return None
    out = typesafe_client.system_one(
        {"post": text_value[:CHECK_SOURCE_CHARS], "publisher": publisher,
         "customer_name": customer_name},
        _customer_fit_questions(about),
        use_case="services.market_post_review:check_customer_fit")
    if not out:
        return None
    a = out.get("answers") or {}
    probs = (a.get("direction") or {}).get("probabilities") or {}
    return {"in_market": round(float((a.get("in_market") or {}).get("noul", 0.0)), 3),
            "supplier": round(float(probs.get("customer_uses_publisher", 0.0)), 3),
            "model": out.get("model")}


def customer_fit_passes(check: Optional[Dict[str, Any]]) -> bool:
    """Whether a customer post may count as a customer win. An unchecked post
    counts, as with the social check: "unchecked" includes "Jev could not be
    reached", and that must not empty the customer list."""
    fit = (check or {}).get("customer_fit") if isinstance(check, dict) else None
    if not isinstance(fit, dict):
        return True
    return (float(fit.get("in_market") or 0.0) >= CUSTOMER_FIT_MIN
            and float(fit.get("supplier") or 0.0) >= CUSTOMER_FIT_MIN)


def check_customer_posts(market_id: int, *, days: int = 31, limit: int = 300,
                         redo: bool = False) -> Dict[str, int]:
    """Check every unchecked customer post in the window that names its
    customer. Without a name the direction question has nothing to hold on
    to: "Mid-tier bank cuts alert volume using Securaa SOAR" scored 0.35.
    Synchronous and on its own connection, so a caller can run it
    in a worker thread."""
    import concurrent.futures

    from app.database import get_database_instance

    conn = get_database_instance()._temp_get_connection()
    try:
        about = _fit_about(conn, market_id)
        since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
        # The publisher is the vendor the post is filed under, found as the
        # review's own candidates find it.
        rows = conn.execute(text(f"""
            SELECT DISTINCT ON (a.uri)
                   ma.article_uri, a.title, a.summary, b.display_name,
                   ma.review_customer->>'name'
              FROM bw_market_articles ma
              JOIN articles a ON a.uri = ma.article_uri
              JOIN bw_article_categories bac ON bac.article_uri = a.uri
              JOIN bw_market_brands mb ON mb.brand_id = bac.brand_id
                                       AND mb.market_id = ma.market_id
              JOIN bw_brands b ON b.id = bac.brand_id
             WHERE ma.market_id = :m
               AND ma.review_verdict = 'signal'
               AND ma.review_kind = 'customer'
               AND COALESCE(ma.review_customer->>'name', '') <> ''
               AND COALESCE(a.publication_date, a.submission_date) >= :since
               AND (:redo OR ma.review_check IS NULL
                    OR NOT (ma.review_check ? 'customer_fit'))
             ORDER BY a.uri, {_PUBLISHER_ORDER_SQL}
             LIMIT :lim
        """), {"m": market_id, "since": since, "lim": int(limit),
               "redo": bool(redo)}).fetchall()
        conn.rollback()

        def one(r):
            body = f"{r[1] or ''}\n{r[2] or ''}".strip()
            return r[0], check_customer_fit_one(body, r[3] or "the company", r[4], about)

        with concurrent.futures.ThreadPoolExecutor(max_workers=_CHECK_CONCURRENCY) as pool:
            results = list(pool.map(one, rows))
        stored = kept = 0
        for uri, fit in results:
            if not fit:
                continue
            conn.execute(text("""
                UPDATE bw_market_articles
                   SET review_check = COALESCE(review_check, '{}'::jsonb)
                                      || jsonb_build_object('customer_fit', CAST(:c AS JSONB))
                 WHERE market_id = :m AND article_uri = :u
            """), {"c": json.dumps(fit), "m": market_id, "u": uri})
            stored += 1
            kept += int(customer_fit_passes({"customer_fit": fit}))
        conn.commit()
        return {"candidates": len(rows), "checked": stored, "kept": kept}
    finally:
        conn.close()
