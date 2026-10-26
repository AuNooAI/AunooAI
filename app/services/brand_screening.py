"""Adverse-media screening for Brand Watcher (Brand Risk v2).

Extracted from brand_watcher_routes.py per docs/BRAND_RISK_BENCHMARK_SPEC.md and
extended: every screened (article, brand) pair now gets a row in
bw_screening_verdicts — including an explicit no_risk_found — so screening coverage
is distinguishable from articles that were never looked at. Typed findings keep
going to bw_article_risks, now with a one-sentence justification for display on
issues.

Screening gate (widened from negative-or-risk-vocabulary): an article is screened
when it is negative, matches risk vocabulary, sits in a risk-relevant category, or
is explicitly forced (attention-spike coverage, backfill).
"""
import json
import logging
import re
from typing import List, Optional

from sqlalchemy import text

logger = logging.getLogger(__name__)

# Bump on any change to RISK_TYPES, the screening prompt, or the fallback rules —
# stored on every verdict so historical evaluations can name their screener.
PROMPT_VERSION = "v2.3"  # v2.1 (14 Oct 2026): adverse_health_effect; v2.2: experienced harm only; v2.3 (26 Oct): product_complaint
SCREENING_MODEL = "bedrock-kimi-k2-5"

RISK_TYPES = ["legal_regulatory", "financial_distress", "fraud_integrity",
              "esg", "executive_misconduct", "data_breach", "workforce_labor",
              "product_safety", "adverse_health_effect", "product_complaint"]

# Categories whose articles get screened even when tone is neutral — hostile
# events often arrive in neutral-toned wire copy.
RISK_RELEVANT_CATEGORIES = {
    "Legal & Regulatory", "Customer & Product Issues",
    "Leadership & Governance", "Brand Sentiment & Perception",
}

# Cheap pre-screen: articles matching this vocabulary get the LLM risk pass even
# when sentiment is neutral, bounding cost to the adverse sliver of the stream.
RISK_TRIGGER_RE = re.compile(
    r"lawsuit|\bsues?\b|\bsued\b|litigat|\bcourt\b|regulator|antitrust|\bprobe\b|investigat|\bfine[sd]?\b|penalty|"
    r"\bfraud|scandal|misconduct|bribe|corrupt|plagiar|retract|falsif|"
    r"\bbreach|\bhack|ransom|\bleak\b|cyberattack|"
    r"bankrupt|insolven|default|downgrade|layoff|restructur|going concern|"
    r"boycott|discriminat|harass|greenwash|child labor|resign|ousted|fired|"
    r"\bstrikes?\b|\bunion\b|redundanc|walkout|tribunal|unfair dismissal|"
    r"toxic (workplace|culture)|pay dispute|wage theft|understaff|"
    r"\brecall(s|ed)?\b|defect|\bunsafe\b|safety (hazard|risk|concern|issue)|injur|"
    # Product complaints (v2.3). A Reddit post on 24 Sep 2026 reported a microphone
    # fault across two Jabra headset lines, support closing it as a feature request,
    # and an FTC complaint filed; only "defect" matched, by luck.
    r"class[- ]action|\bFTC\b|\bBBB\b|consumer (complaint|watchdog|protection)|trading standards|"
    r"(filed|lodged|submitted) (a |formal )?complaints?|known (issue|bug|fault|flaw|problem)|"
    r"design flaw|\bfaulty\b|malfunction|\bbricked\b|stopped working|firmware (bug|update|issue)|"
    r"keeps? (breaking|failing|crashing|disconnecting)|(out of|outside|denied|refused|void(ed)?) (the )?warranty|warranty (claim|dispute|denied|refused)|refunds? (denied|refused)",
    re.IGNORECASE)

NEG_SENT_RE = re.compile(r"negativ|concern|pessimis|critical|alarm", re.IGNORECASE)

# People describing harm to their own health. Used for app reviews (and other
# first-person channels) on top of RISK_TRIGGER_RE: a patient on a GLP-1
# programme wrote that the staff's suggestions "would make me physically sick"
# (Oviva, Google Play, 7 Oct 2026) and none of the risk vocabulary matched, so
# the review never reached the model. Kept off news screening, where words like
# "hospital" would send most health coverage to the model.
HEALTH_TRIGGER_RE = re.compile(
    r"side[- ]?effects?|adverse (reaction|event|effect)|\breaction\b|allerg|"
    r"nause|vomit|throw(ing)? up|\bsick\b|\bunwell\b|made me (feel )?(ill|ill\b|poorly)|"
    r"dizz|faint|headache|migraine|\brash\b|hives|"
    r"diarrh|constipat|stomach (pain|ache|cramp)|abdominal|bloat|"
    r"pancreat|gall ?bladder|kidney|liver|"
    r"hypo(glyc)?|blood sugar|dehydrat|palpitation|chest pain|heart rate|"
    r"hair (loss|falling)|depress|anxiet|suicid|self[- ]harm|eating disorder|binge|"
    r"hospital|\bA&E\b|\bER\b|ambulance|\bGP\b|doctor|"
    r"overdos|wrong dose|dosage|injection site",
    re.IGNORECASE)


def should_screen(sentiment: str, text_content: str, categories=None, forced: bool = False) -> bool:
    """The screening gate: negative tone, risk vocabulary, risk-relevant category,
    or forced (attention spikes, backfill)."""
    if forced:
        return True
    if NEG_SENT_RE.search(str(sentiment or "")):
        return True
    if RISK_TRIGGER_RE.search(text_content or ""):
        return True
    return bool(RISK_RELEVANT_CATEGORIES.intersection(categories or ()))


def keyword_risk_fallback(text_content: str) -> list:
    """Heuristic risk tagging when the LLM is unavailable."""
    t = (text_content or "").lower()
    found = []
    def add(rt, sev): found.append({"risk_type": rt, "severity": sev, "confidence": 0.4})
    if re.search(r"lawsuit|\bsues?\b|\bsued\b|litigat|regulator|antitrust|\bprobe\b|investigat|\bfine[sd]?\b|penalty|\bcourt\b", t): add("legal_regulatory", "medium")
    if re.search(r"bankrupt|insolven|default|downgrade|going concern|layoff|restructur", t): add("financial_distress", "medium")
    if re.search(r"fraud|scandal|bribe|corrupt|plagiar|retract|falsif", t): add("fraud_integrity", "high")
    if re.search(r"boycott|discriminat|harass|greenwash|child labor|environmental damage", t): add("esg", "medium")
    if re.search(r"misconduct|resign|ousted|fired.*(ceo|cfo|executive|director)|(ceo|cfo|executive|director).*(misconduct|resign|ousted|fired)", t): add("executive_misconduct", "medium")
    if re.search(r"\bbreach|\bhack|ransom|cyberattack|data leak", t): add("data_breach", "high")
    # Bare "union"/"strike" collide with ordinary prose ("union of ideas", "striking
    # design") — the fallback (which tags directly, no LLM adjudication) needs the
    # compound forms only.
    if re.search(r"(trade|labou?r|staff) union|union (members?|dispute|vote|action|strike)|(staff|workers?|employees?) (strike|walkout)|strike (action|ballot)|redundanc|tribunal|unfair dismissal|toxic (workplace|culture)|pay dispute|wage theft|mass layoff", t): add("workforce_labor", "medium")
    # Same collision logic: "recall" alone matches memory/recollection prose.
    if re.search(r"(product|safety|vehicle|device|consumer) recall|recall(s|ed)? (its|their|the|all|products?|units)|safety (hazard|defect)|defective (product|unit|device)|caused injur", t): add("product_safety", "high")
    # Only the unmistakable first-person forms: the fallback tags directly.
    if re.search(r"side[- ]?effects?|adverse reaction|(made|makes?|making) me (feel |physically )?(sick|ill|unwell)|"
                 r"(ended up|was admitted|went) (in|to) (hospital|a&e)|allergic reaction", t):
        add("adverse_health_effect", "medium")
    # Escalated or widespread faults only; one person's broken unit is not a finding.
    if re.search(r"(ftc|bbb|trading standards|consumer (protection|watchdog)) complaints?|"
                 r"complaints? (filed |lodged )?(with|to) (the )?(ftc|bbb|trading standards|consumer)|"
                 r"class[- ]action (lawsuit |suit )?(over|alleg|about)|known (defect|design flaw)|"
                 r"widespread (fault|defect|failure|problem)s?|firmware update (broke|bricked)|"
                 r"bricked (devices|units|headsets|phones)", t):
        add("product_complaint", "medium")
    return found


async def llm_detect_risks(title: str, summary: str, brand_name: str) -> Optional[list]:
    """LLM risk classification. Returns a list of
    {risk_type, severity, confidence, justification} or None on failure."""
    from app.ai_models import LiteLLMModel, extract_content
    prompt = f"""You are an adverse-media screening analyst. Does this article describe an ADVERSE event involving the company "{brand_name}"?

Article Title: {title}
Article Summary: {(summary or "")[:1500]}

Risk types (use ONLY these keys): legal_regulatory (lawsuits, regulatory action, fines, probes), financial_distress (bankruptcy risk, downgrades, defaults), fraud_integrity (fraud, corruption, research/publication integrity, retractions), esg (environmental/social harms, consumer discrimination, boycotts), executive_misconduct (leadership scandals, forced departures), data_breach (hacks, breaches, ransomware), workforce_labor (strikes, union disputes, mass layoffs/redundancies, employment tribunals, unfair-dismissal or workplace-discrimination claims, toxic-culture allegations, pay disputes), product_safety (product recalls, safety defects, hazards, harm to users), adverse_health_effect (a person reports a side effect, symptom, illness, injury or other harm to their own or a dependant's health that they link to the company's product, medication, programme, service or advice), product_complaint (a product or service fault that is widespread or escalated: a defect or design flaw reported by many users or called a known issue, a fault the company confirms or declines to fix, a complaint filed with a regulator or consumer body such as the FTC, the BBB or trading standards, a class action over a fault, a warranty or refund dispute affecting many buyers, or an update that broke devices).

Rules:
- Only flag risks where {brand_name} is the SUBJECT of the adverse event (not merely mentioned, not the plaintiff suing someone else unless it exposes them to counter-risk).
- Routine negative sentiment (bad quarter, critical review) is NOT a risk finding unless it fits a type above.
- A user or patient describing harm to their health that they link to {brand_name}'s product, medication, programme or advice IS adverse_health_effect, even in a single review and even when the rest is a complaint about service. It must be harm the person (or someone they care for) actually experienced; a warning that the product could harm other people, an opinion that it is unhealthy, or a complaint about the app, the price or the support is not.
- For adverse_health_effect, severity high = hospital or emergency treatment, a serious or lasting reaction, or harm to a child or pregnancy; medium = any other reported symptom or side effect.
- product_complaint needs more than one customer's bad experience: the text must show the fault is widespread (many users, a known issue, a repeated pattern), escalated (a regulator, consumer body, lawyers or the press), or confirmed or refused by {brand_name}. A single post or review about one faulty unit, poor service or the price is not a finding. Hazards and harm to users are product_safety or adverse_health_effect, not product_complaint.
- For product_complaint, severity high = a complaint to a regulator or consumer body, a class action, or a widespread fault {brand_name} confirms; medium = any other widespread or escalated fault.
- severity: high = material/ongoing threat; medium = notable; low = minor/speculative.
- justification: one factual sentence naming the event, no adjectives beyond the facts.

Respond with ONLY a JSON array (empty [] if none): [{{"risk_type": "...", "severity": "high|medium|low", "confidence": 0.0-1.0, "justification": "..."}}]"""
    try:
        model = LiteLLMModel.get_instance(SCREENING_MODEL)
        response = await model.agenerate_response(
            [{"role": "user", "content": prompt}], max_tokens=300, temperature=0.0)
        raw = extract_content(response).strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(json)?|```$", "", raw, flags=re.MULTILINE).strip()
        # The model sometimes appends prose after the array — parse the FIRST JSON
        # value and ignore trailing text.
        start = raw.find("[")
        if start < 0:
            return []
        data, _ = json.JSONDecoder().raw_decode(raw[start:])
        out = []
        for item in (data if isinstance(data, list) else []):
            rt = (item.get("risk_type") or "").strip()
            if rt in RISK_TYPES:
                sev = item.get("severity") if item.get("severity") in ("high", "medium", "low") else "medium"
                out.append({"risk_type": rt, "severity": sev,
                            "confidence": max(0.0, min(1.0, float(item.get("confidence") or 0.5))),
                            "justification": (item.get("justification") or "")[:500] or None})
        return out
    except Exception as e:
        logger.debug(f"LLM risk detection failed: {e}")
        return None


def store_article_risks(conn, uri: str, brand_id: int, risks: list, method: str) -> None:
    for r in risks:
        try:
            conn.execute(text("""
                INSERT INTO bw_article_risks (article_uri, brand_id, risk_type, severity, confidence, method, justification)
                VALUES (:u, :b, :rt, :sev, :c, :m, :j)
                ON CONFLICT (article_uri, brand_id, risk_type)
                DO UPDATE SET severity = :sev, confidence = :c, method = :m,
                              justification = COALESCE(:j, bw_article_risks.justification),
                              detected_at = NOW()
            """), {"u": uri, "b": brand_id, "rt": r["risk_type"], "sev": r["severity"],
                   "c": r.get("confidence"), "m": method, "j": r.get("justification")})
        except Exception as e:
            logger.warning(f"risk store failed for {uri}: {e}")


def record_verdict(conn, uri: str, brand_id: int, outcome: str, method: str) -> None:
    try:
        conn.execute(text("""
            INSERT INTO bw_screening_verdicts (article_uri, brand_id, outcome, method, model, prompt_version)
            VALUES (:u, :b, :o, :m, :mo, :pv)
            ON CONFLICT (article_uri, brand_id)
            DO UPDATE SET outcome = :o, method = :m, model = :mo, prompt_version = :pv,
                          screened_at = NOW()
        """), {"u": uri, "b": brand_id, "o": outcome, "m": method,
               "mo": SCREENING_MODEL if method == "llm" else None, "pv": PROMPT_VERSION})
    except Exception as e:
        logger.warning(f"verdict store failed for {uri}: {e}")


async def screen_social_posts(conn, days: int = 7, max_llm_calls: int = 20,
                              min_alignment: float = 0.4) -> dict:
    """Screen on-brand social posts (Reddit, Bluesky, X and the rest) for each
    enabled brand.

    Brand classification leaves social posts out on purpose, so no social post
    was ever screened, and product complaints show up on Reddit and forums
    before the press (26 Oct 2026). Posts go through the same filter as news;
    those it passes get a verdict, so they are not looked at again. Posts the
    filter turns away get no verdict and are re-checked by regex each pass,
    which costs nothing. The caller owns nothing: this commits per post.
    """
    from app.services.social_eval_service import SOCIAL_SOURCES
    soc = " OR ".join(f"LOWER(a.news_source) LIKE :_soc_{i}" for i in range(len(SOCIAL_SOURCES)))
    params = {f"_soc_{i}": f"%{k}%" for i, k in enumerate(SOCIAL_SOURCES)}
    params.update({"d": days, "minal": min_alignment})
    rows = conn.execute(text(f"""
        SELECT a.uri, b.id, b.display_name, a.title,
               COALESCE(NULLIF(a.summary, ''), a.original_summary, ''), COALESCE(a.sentiment, '')
          FROM bw_brands b
          JOIN articles a ON a.topic = 'Brand Monitoring ' || b.display_name
         WHERE b.enabled AND ({soc})
           AND COALESCE(a.topic_alignment_score, 0) >= :minal
           AND COALESCE(a.submission_date, a.publication_date::text) >= (NOW() - make_interval(days => :d))::text
           AND NOT EXISTS (SELECT 1 FROM bw_screening_verdicts v
                            WHERE v.article_uri = a.uri AND v.brand_id = b.id)
         ORDER BY a.publication_date DESC
    """), params).fetchall()
    calls = found = 0
    for uri, bid, bname, title, body, sentiment in rows:
        if calls >= max_llm_calls:
            break
        if not should_screen(sentiment, f"{title or ''} {body or ''}"):
            continue
        calls += 1
        out = await screen_article(conn, uri, bid, bname, title, body, sentiment)
        conn.commit()
        found += out == "risk_found"
    if calls:
        logger.info(f"Social screening: {calls} posts screened, {found} with a risk finding")
    return {"candidates": len(rows), "screened": calls, "risk_found": found}


async def screen_article(conn, uri: str, brand_id: int, brand_display_name: str,
                         title: str, summary: str, sentiment: str = "",
                         categories=None, forced: bool = False) -> Optional[str]:
    """Screen one (article, brand) pair. Returns the verdict outcome
    ('risk_found' | 'no_risk_found'), or None when the gate said skip.
    The caller owns the transaction (commit)."""
    text_input = f"{title or ''} {summary or ''}"
    if not should_screen(sentiment, text_input, categories, forced):
        return None
    risks = await llm_detect_risks(title or "", summary or "", brand_display_name)
    method = "llm"
    if risks is None:
        risks = keyword_risk_fallback(text_input)
        method = "keyword"
    if risks:
        store_article_risks(conn, uri, brand_id, risks, method)
    outcome = "risk_found" if risks else "no_risk_found"
    record_verdict(conn, uri, brand_id, outcome, method)
    return outcome
