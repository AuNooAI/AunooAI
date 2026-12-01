"""
Hybrid Relevance Service

Combines multiple approaches for robust relevance scoring:
1. Embedding similarity - Works for ANY topic (zero-shot)
2. Fine-tuned classifier - More accurate for known topics
3. LLM fallback - Most accurate, used when confidence is low

Scoring hierarchy:
- High confidence: Use hybrid (classifier + embedding)
- Medium confidence: Use embedding only
- Low confidence: Fall back to LLM

Usage:
    from app.services.hybrid_relevance_service import get_hybrid_relevance_service

    service = get_hybrid_relevance_service()
    result = service.score_relevance(
        topic="Climate Change Policy",
        title="New EPA regulations on carbon emissions",
        summary="The EPA announced new rules..."
    )
    # Returns: {
    #     "relevant": True,
    #     "score": 0.85,
    #     "embedding_score": 0.82,
    #     "classifier_score": 0.88,
    #     "method": "hybrid"
    # }
"""

import logging
import math
import os
import random
import re
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Any
import numpy as np

# How long the loader waits after a failed model load before trying again.
# 30/31 Oct 2026 outage: the loader retried on every article, each retry re-ran
# the torch import chain and kept ~2.4 MiB, and two tenants grew to ~19 GiB
# before the kernel killed them. One failure now switches local scoring off
# for this long (the paid fallback tiers carry on) and logs one CRITICAL line
# the health cron can alert on.
MODEL_LOAD_RETRY_SECONDS = int(os.environ.get("RELEVANCE_MODEL_RETRY_SECONDS", "900"))

logger = logging.getLogger(__name__)

# Configuration
EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"  # Fast, good quality
CLASSIFIER_WEIGHT = 0.6  # Weight for classifier when available
EMBEDDING_WEIGHT = 0.4   # Weight for embedding similarity
NEW_TOPIC_THRESHOLD = 100  # Minimum training samples to trust classifier
DEFAULT_THRESHOLD = 0.5
# The LLM judge reads at most this much of the article text. Ingest passes the
# scraped page as `summary` when it has one (up to ~80k characters). Measured
# on bugfixing's last 5,000 scraped pages (1 Dec 2026): median 3,406
# characters, 42% over 4,000, 6.5% over 12,000. A scraped page often opens
# with menus and banners, so the external judge gets 12,000. The local model's
# whole window is 4k tokens, so it keeps 4,000.
LLM_SUMMARY_CHARS = int(os.environ.get("RELEVANCE_LLM_SUMMARY_CHARS", "12000"))
LOCAL_LLM_SUMMARY_CHARS = int(os.environ.get("RELEVANCE_LOCAL_LLM_SUMMARY_CHARS", "4000"))
# Resolved from this file, not the working directory: scripts and tests run
# from other directories and silently lost the topic description.
CONFIG_JSON_PATH = Path(__file__).resolve().parent.parent / "config" / "config.json"

# Local reject for topics where the classifier's "no" has been measured.
# The hybrid score cannot fall below 0.20 on its own: the embedding half sits
# at 0.48-0.66 for every article, so 0.4 x embedding alone is about 0.21 and a
# classifier reading of 0.0001 still went to the paid judge. On bugfixing over
# 14 days (to 1 Dec 2026) the judge was asked 1,574 times about articles the
# classifier put at 0.01 or lower and accepted 17, all at a judge score of
# 0.4 or below. The rule is per topic because the classifier keeps no list of
# the topics it was trained on: on "European Election Interference" the judge
# accepted 2 of the 4 articles the classifier scored that low.
# Topic names separated by "|"; empty (the default) switches the rule off.
CLASSIFIER_REJECT_MAX = float(os.environ.get("RELEVANCE_CLASSIFIER_REJECT_MAX", "0.01"))
CLASSIFIER_REJECT_TOPICS = frozenset(
    t.strip() for t in os.environ.get("RELEVANCE_CLASSIFIER_REJECT_TOPICS", "").split("|") if t.strip()
)
LLM_FALLBACK_THRESHOLD = 0.3  # Legacy constant, kept for reference

# Cross-encoder as an intermediate tier between classifier+embedding and LLM
# fallback. Gated by its own env flag so we can roll it out independently of
# the retrieval reranker (which shares the underlying model).
# score_pair returns a sigmoid probability, but NOT one spread over [0, 1] for
# this input: the reranker was trained on (search query, passage) pairs and a
# topic label is not a search query. Measured on REAL production documents
# (title + summary, the same string _compute_cross_encoder_score builds) from
# wileytest — against BAAI/bge-reranker-v2-m3, which was the shared model at
# the time. The retrieval reranker moved to BAAI/bge-reranker-base on
# 23 September 2026, so these numbers describe a model this tier no longer
# loads: re-measure before trusting any threshold here. The tier stays off
# by default and the reasons below are unchanged either way.
#
#   THEME topics  AUC 0.885   relevant median 0.0014   other median 0.00003
#   BRAND topics  AUC 0.478   relevant median 0.00043  other median 0.00055
#
# So the tier is theme-only (see the gate in score_relevance) and accept-only.
# Both restrictions are load-bearing:
#
#  1. The previous CE_LOW=0.10 sits above essentially the whole relevant
#     population — every relevant article measured scored below it. Enabling
#     the flag as shipped would have "confidently rejected" ~100% of relevant
#     articles with no LLM review. Only the default-off saved it.
#  2. There is no honest reject threshold at all: relevant and irrelevant both
#     live in 1e-5..1e-2, and the widest cut losing no relevant article is
#     itself the lowest relevant article. That is a coincidence, not a margin.
#
# The asymmetry is what settles it. A wrong "confident accept" costs one
# enrichment call. A wrong "confident reject" drops the article for good,
# because nothing downstream re-examines it — the exact failure mode that made
# news vanish from the observer agents. Only the safe direction is wired up.
#
# Beware measuring this on titles alone: title-only scoring reports a far
# rosier AUC than the production title+summary document, because the summary
# adds text the reranker cannot align to a topic label.
#
# Re-derive CE_HIGH with scripts/evaluate_ce_vs_llm_fallback.py after any
# reranker model change, and when user_relevance_feedback passes ~50 labels.
USE_CE_TIER = os.getenv("RELEVANCE_USE_CE_TIER", "false").lower() in {"1", "true", "yes"}
# On theme topics 0.05 accepts 28/199 relevant (14%) while wrongly accepting
# 2/114 irrelevant (1.8%) — a modest saving of LLM calls at a cost of at worst
# a couple of extra enrichments.
CE_HIGH = float(os.getenv("RELEVANCE_CE_HIGH", "0.05"))  # above → confident accept

# TypeSafe Jev shadow tier. When on (and TYPESAFE_API_KEY is set) every scored
# article is also sent to the Jev decision model and its answers are attached to
# the result as jev_on_topic / jev_score / jev_confidence. They are recorded in
# relevance_confidence_readings and NEVER change `score`, `relevant` or `method`.
# Benchmarked 2026-09-19 on 240 bugfixing articles: AUC 0.90 (theme) / 0.86
# (market) against the pipeline's own verdicts, with every hand-checked
# disagreement favouring Jev. Runs a week in shadow before it may decide.
JEV_SHADOW = os.getenv("TYPESAFE_SHADOW_RELEVANCE", "false").lower() in {"1", "true", "yes"}
JEV_SHADOW_RATE = float(os.getenv("TYPESAFE_SHADOW_RATE", "1.0"))  # fraction of articles sent
# Accept-only decision tier (2026-09-20). When the local score is uncertain
# and Jev's on-topic probability clears JEV_ACCEPT_MIN, accept without the
# LLM fallback. Never rejects: a wrong confident reject drops the article for
# good, a wrong accept costs one enrichment call. Off by default.
JEV_ACCEPT = os.getenv("TYPESAFE_DECIDE_RELEVANCE_ACCEPT", "false").lower() in {"1", "true", "yes"}
JEV_ACCEPT_MIN = float(os.getenv("TYPESAFE_DECIDE_RELEVANCE_MIN", "0.8"))

# Both brand-topic naming conventions in use across tenants.
_BRAND_TOPIC_RE = re.compile(r'^Brand Monitoring\s+|\s-\sBrand Watch$', re.I)
# Market-monitoring topics ("Market Monitoring SOC Automation") are vendor-registry
# watches, not themes: relevance means "about this market or one of its vendors".
# The relevance classifier was trained on theme topics only and never saw a market
# label, so on these topics it scores by *newsworthiness* rather than by the topic
# prefix (Iran-war coverage came out at 0.99 for the SOC Automation market). They
# get the same treatment as brand topics: the LLM stays the arbiter.
_MARKET_TOPIC_RE = re.compile(r'^Market Monitoring\s+(.+)$', re.I)
_BRAND_NAME_RE = re.compile(r'^Brand Monitoring\s+(.+?)$|^(.+?)\s-\sBrand Watch$', re.I)


def brand_name_from_topic(topic: Optional[str]) -> Optional[str]:
    """The brand a brand-monitoring topic watches, or None for a theme or a market.

    Both naming conventions are live: "Brand Monitoring Wiley" and
    "Wiley - Brand Watch". Every tier that treats brand topics differently (the
    classifier override, the LLM prompt, the Jev question) resolves through
    here, so a topic cannot be a brand to one tier and a theme to another. The
    LLM prompt used to recognise only the first form, which gave the second
    form theme instructions (found 5 Oct 2026).
    """
    m = _BRAND_NAME_RE.match((topic or '').strip())
    if not m:
        return None
    return (m.group(1) or m.group(2) or '').strip() or None


def is_brand_topic(topic: Optional[str]) -> bool:
    return brand_name_from_topic(topic) is not None


# A number as a model writes it: "0.2", ".2", "1e-3", "Score: 0.85". The old
# pattern (\d+\.?\d*) read "1e-3" as 1 and ".2" as 2, then clamped both to 1.0.
_UNIT_NUMBER_RE = re.compile(r'[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?')


def parse_unit_score(text: Optional[str]) -> Optional[float]:
    """The first number in a model reply when it is a valid 0-1 score, else None.

    Out-of-range and non-finite values are not clamped: a reply we cannot read
    is no verdict, and the caller keeps whatever evidence it already had.
    """
    m = _UNIT_NUMBER_RE.search(text or '')
    if not m:
        return None
    try:
        value = float(m.group(0))
    except ValueError:
        return None
    return value if math.isfinite(value) and 0.0 <= value <= 1.0 else None


def unit_value(x: Any, upper: float = 1.0) -> Optional[float]:
    """``x`` as a float in [0, upper]; None for a bool, a non-number, NaN, inf or
    an out-of-range value. ``max(0, min(1, nan))`` returns 1.0, which is why the
    old clamps let NaN through as a perfect score."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    value = float(x)
    return value if math.isfinite(value) and 0.0 <= value <= upper else None


def relevance_route_signature() -> str:
    """The settings that decide a relevance verdict, as one string. The
    rejected-candidate ledger keys on it, so a changed model or tier
    re-evaluates saved rejections and an unchanged one reuses them."""
    g = globals()  # older site copies of this module lack the Jev tier constants
    return "|".join([
        g.get("EMBEDDING_MODEL", ""), f"cw={g.get('CLASSIFIER_WEIGHT', '')}",
        f"llm={os.getenv('HYBRID_RELEVANCE_LLM_MODEL', 'nova-lite')}",
        f"ce={int(bool(g.get('USE_CE_TIER', False)))}:{g.get('CE_HIGH', '')}",
        f"jev={int(bool(g.get('JEV_ACCEPT', False)))}:{g.get('JEV_ACCEPT_MIN', '')}",
    ])


class RelevanceUnavailableError(RuntimeError):
    """No evaluator produced a usable verdict. Callers must not treat this as
    a low score: the article is neither accepted nor rejected, and it must not
    enter the rejected-candidate ledger."""


class HybridRelevanceService:
    """
    Hybrid relevance scoring combining embeddings and classification.
    """

    _instance = None
    _initialized = False
    _load_lock = threading.Lock()
    _cache_lock = threading.Lock()  # guards the two per-topic caches
    _load_failed_at: Dict[str, float] = {}

    def _load_blocked(self, which: str) -> bool:
        """True while a recent failed load of `which` is inside its cooldown."""
        failed = self._load_failed_at.get(which)
        return failed is not None and (time.monotonic() - failed) < MODEL_LOAD_RETRY_SECONDS

    def _record_load_failure(self, which: str, reason: str, critical: bool = True) -> None:
        self._load_failed_at[which] = time.monotonic()
        msg = (f"RELEVANCE MODEL LOAD FAILED ({which}): {reason} -- local {which} scoring off "
               f"for {MODEL_LOAD_RETRY_SECONDS}s, fallback tiers carry on")
        (logger.critical if critical else logger.warning)(msg)

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __init__(self):
        if HybridRelevanceService._initialized:
            return

        self.embedding_model = None
        self.classifier = None
        self.classifier_tokenizer = None
        self.device = "cpu"

        self._embedding_loaded = False
        self._classifier_loaded = False
        self._topic_cache = {}  # Cache topic embeddings
        self._topic_description_cache = {}
        self._classifier_max_length = 256
        self._known_topics = set()  # Topics seen in training

        HybridRelevanceService._initialized = True

    def _load_embedding_model(self) -> bool:
        """Load the sentence embedding model."""
        if self._embedding_loaded:
            return True
        if self._load_blocked("embedding"):
            return False

        with self._load_lock:
            if self._embedding_loaded:
                return True
            if self._load_blocked("embedding"):
                return False
            try:
                from sentence_transformers import SentenceTransformer

                logger.info(f"Loading embedding model: {EMBEDDING_MODEL} (CPU mode)")
                self.embedding_model = SentenceTransformer(EMBEDDING_MODEL, device='cpu')
                self._embedding_loaded = True
                logger.info("Embedding model loaded successfully on CPU")
                return True

            except ImportError as e:
                self._record_load_failure("embedding", f"sentence-transformers not importable: {e}")
                return False
            except Exception as e:
                logger.error(f"Failed to load embedding model: {e}")
                self._record_load_failure("embedding", str(e))
                return False

    def _load_classifier(self) -> bool:
        """Load the fine-tuned relevance classifier."""
        if self._classifier_loaded:
            return True
        if self._load_blocked("classifier"):
            return False

        with self._load_lock:
            if self._classifier_loaded:
                return True
            if self._load_blocked("classifier"):
                return False
            return self._load_classifier_locked()

    def _load_classifier_locked(self) -> bool:
        try:
            from transformers import AutoTokenizer, AutoModelForSequenceClassification
            import torch
            import json

            model_path = Path(__file__).parent.parent.parent / "models" / "relevance_classifier" / "final"

            if not model_path.exists():
                self._record_load_failure("classifier", f"not found at {model_path}", critical=False)
                return False

            logger.info(f"Loading classifier from {model_path}")
            self.classifier_tokenizer = AutoTokenizer.from_pretrained(str(model_path))
            self.classifier = AutoModelForSequenceClassification.from_pretrained(str(model_path))
            self.classifier.eval()

            # Load known topics from training data
            config_path = model_path / "model_config.json"
            if config_path.exists():
                with open(config_path) as f:
                    config = json.load(f)
                # Truncate at the length the model was trained with.
                max_length = config.get("max_length")
                if isinstance(max_length, int) and not isinstance(max_length, bool) and max_length > 0:
                    self._classifier_max_length = max_length

            self._classifier_loaded = True
            logger.info("Classifier loaded successfully")
            return True

        except Exception as e:
            logger.error(f"Failed to load classifier: {e}")
            self._record_load_failure("classifier", str(e))
            return False

    def load_models(self) -> Dict[str, bool]:
        """Load all models."""
        return {
            "embedding": self._load_embedding_model(),
            "classifier": self._load_classifier(),
        }

    def is_available(self) -> bool:
        """Check if at least embedding model is available."""
        if not self._embedding_loaded:
            self._load_embedding_model()
        return self._embedding_loaded

    def _drop_topic_caches_if_config_changed(self) -> None:
        """Forget cached topic text when config.json has been edited.

        Both caches were filled once and kept until restart, so a changed
        description or keyword list had no effect on scoring until then.
        """
        try:
            mtime = CONFIG_JSON_PATH.stat().st_mtime
        except OSError:
            return
        with self._cache_lock:
            if getattr(self, "_topic_config_mtime", None) != mtime:
                self._topic_config_mtime = mtime
                self._topic_cache = {}
                self._topic_description_cache = {}

    def _get_topic_description(self, topic: str) -> Optional[str]:
        """The topic's description from config.json (cached per topic).

        The description is where a tenant scopes a generic label: "M&A
        Updates ... in scientific publishing, research and academia". The
        embedding tier already used it; the LLM auditor judged against the
        bare label and three keywords and approved every merger on Earth.
        """
        self._drop_topic_caches_if_config_changed()
        with self._cache_lock:
            cache = getattr(self, "_topic_description_cache", None)
            if cache is None:
                cache = self._topic_description_cache = {}
            if topic in cache:
                return cache[topic]
        desc = None
        try:
            import json
            with open(CONFIG_JSON_PATH, "r") as f:
                config = json.load(f)
            for t in config.get('topics', []):
                if t.get('name') == topic:
                    desc = (t.get('description') or '').strip() or None
                    break
        except Exception as e:
            logger.debug(f"Could not read topic description for '{topic}': {e}")
        with self._cache_lock:
            cache[topic] = desc
        return desc

    def _get_topic_embedding(self, topic: str) -> np.ndarray:
        """Get or compute topic embedding (cached).

        Enriches topic name with description and keywords for better semantic matching.
        """
        self._drop_topic_caches_if_config_changed()
        with self._cache_lock:
            cached = self._topic_cache.get(topic)
        if cached is None:
            # Try to get topic description and keywords from config
            topic_text = topic
            try:
                import json
                with open(CONFIG_JSON_PATH, 'r') as f:
                    config = json.load(f)

                for t in config.get('topics', []):
                    if t.get('name') == topic:
                        # Enrich topic text with description and keywords
                        parts = [topic]
                        if t.get('description'):
                            parts.append(t['description'])
                        if t.get('keywords'):
                            # Filter out exclusion keywords (starting with -)
                            keywords = [k for k in t['keywords'] if not k.startswith('-') and not k.startswith('company:') and not k.startswith('person:')]
                            if keywords:
                                parts.append(', '.join(keywords[:10]))  # Limit to 10 keywords
                        topic_text = '. '.join(parts)
                        logger.debug(f"Enriched topic embedding for '{topic}': {topic_text[:100]}...")
                        break
            except Exception as e:
                logger.debug(f"Could not enrich topic embedding: {e}")

            # Encode outside the lock (it is slow); two threads racing on a
            # new topic both encode, and the first result stored is kept.
            encoded = self.embedding_model.encode(topic_text, convert_to_numpy=True)
            with self._cache_lock:
                cached = self._topic_cache.setdefault(topic, encoded)
        return cached

    def _compute_embedding_similarity(
        self,
        topic: str,
        title: str,
        summary: str,
        full_text: Optional[str] = None
    ) -> float:
        """
        Compute cosine similarity between topic and article.

        Uses full_text (truncated) when summary is short (<100 chars).
        """
        if not self._embedding_loaded:
            return 0.0

        # Get topic embedding (cached)
        topic_emb = self._get_topic_embedding(topic)

        # Compute article embedding
        # Use full_text fallback when summary is too short
        if full_text and len(summary or '') < 100:
            # Truncate full_text to ~1000 chars to stay within embedding limits
            truncated_text = full_text[:1000] if len(full_text) > 1000 else full_text
            article_text = f"{title}. {truncated_text}"
            logger.debug(f"Using truncated full_text for short summary ({len(summary or '')} chars)")
        else:
            article_text = f"{title}. {summary}"
        article_emb = self.embedding_model.encode(article_text, convert_to_numpy=True)

        # Cosine similarity
        similarity = np.dot(topic_emb, article_emb) / (
            np.linalg.norm(topic_emb) * np.linalg.norm(article_emb)
        )

        # Convert from [-1, 1] to [0, 1]
        score = (similarity + 1) / 2

        return float(score)

    def _compute_classifier_score(
        self,
        topic: str,
        title: str,
        summary: str
    ) -> Optional[float]:
        """
        Get relevance probability from fine-tuned classifier.
        """
        if not self._classifier_loaded:
            return None

        try:
            import torch

            # Format input like training data
            text = f"{topic} [SEP] {title}. {summary}"

            inputs = self.classifier_tokenizer(
                text,
                truncation=True,
                max_length=getattr(self, "_classifier_max_length", 256),
                return_tensors="pt"
            )

            with torch.no_grad():
                outputs = self.classifier(**inputs)
                probs = torch.softmax(outputs.logits, dim=1)
                # Return probability of "relevant" class (index 1)
                score = probs[0, 1].item()

            return score

        except Exception as e:
            logger.error(f"Classifier inference failed: {e}")
            return None

    def _compute_cross_encoder_score(
        self,
        topic: str,
        title: str,
        summary: str,
    ) -> Optional[float]:
        """Score (topic, title+summary) with the shared cross-encoder.

        Reuses the singleton loaded by ``app.retrieval.reranker`` — no
        duplicate model in memory. Returns ``None`` if the CE is unavailable
        so the caller degrades to the existing LLM fallback path.
        """
        try:
            from app.retrieval.reranker import score_pair
        except ImportError:
            logger.debug("Reranker module unavailable — skipping CE tier")
            return None
        document = f"{title}. {summary}".strip(". ")
        return score_pair(topic, document)

    def _compute_llm_score(
        self,
        topic: str,
        title: str,
        summary: str,
        use_local: bool = False,
        keywords: Optional[List[str]] = None,
        description: Optional[str] = None,
    ) -> Optional[float]:
        """
        Get relevance score from LLM (most accurate, but slow/expensive).
        Used as fallback when other methods have low confidence.

        Args:
            topic: Topic to check relevance against
            title: Article title
            summary: Article summary
            use_local: If True, use local Qwen model instead of external GPT
            keywords: The monitor's actual keywords/entities. REQUIRED context for
                internal topic labels like "Brand Monitoring Wiley" — an article about
                John Wiley & Sons is not literally "about" the phrase 'Brand Monitoring
                Wiley', so judging against the bare label mis-scores real coverage.
        """
        # Internal monitor labels ("Brand Monitoring <X>") describe an entity watch,
        # not a subject — judge relevance against the entity + its keywords instead.
        summary = (summary or "")[:LOCAL_LLM_SUMMARY_CHARS if use_local else LLM_SUMMARY_CHARS]
        entity = brand_name_from_topic(topic)
        market_match = _MARKET_TOPIC_RE.match(topic or '')
        market = market_match.group(1).strip() if market_match else None
        kw_line = f"\nKey entities / search terms for this topic: {', '.join(keywords[:20])}" if keywords else ""
        if market:
            # Market-monitoring topics: the label names a product market and the
            # keywords carry its vendor registry. Relevant = about that market, one of
            # its vendors, their products, funding, deals or competitors. General news
            # that merely contains a word from a vendor name (e.g. "security") is not.
            prompt = f"""You are a relevance auditor for a market monitor.
Market monitored: "{market}"{kw_line}

Article Title: {title}
Article Summary: {summary}

Score 0.0-1.0 how relevant this article is to monitoring the "{market}" market:
- 0.7-1.0: the article's subject IS {market} — its technology, products, vendors, buyers, adoption, pricing, funding, acquisitions, partnerships, leadership, analyst coverage or practitioner debate about it. A listed vendor does NOT have to be named; a piece about how this kind of product is built, bought, evaluated or trusted counts.
- 0.3-0.6: {market} or one of its vendors is a secondary element of a story that is mainly about something else (a general cybersecurity, AI or business story that touches it).
- 0.0-0.2: unrelated subject that only shares a word with a vendor name or search term (a war, an election, a sports result, generic business news).

Respond with ONLY a number between 0.0 and 1.0.

Score:"""
        elif entity:
            # Brand-monitoring topics: BROAD relevance. The brand, its products, its named
            # competitors, and the industry/sector/policy it operates in all count as
            # relevant even when the brand is not named — this recovers sector coverage
            # (e.g. "academic publishing" news for a publisher watch) that a strict
            # "must be mainly about the entity" prompt wrongly drops. `keywords` carry the
            # brand / product / competitor context.
            prompt = f"""You are a relevance auditor for a brand monitor.

Brand/organization monitored: "{entity}"{kw_line}

Article Title: {title}
Article Summary: {summary}

Score 0.0-1.0 how relevant this article is to monitoring "{entity}":
- 0.7-1.0: primarily about {entity}, its products/services, its named competitors, or the industry/sector/policy it operates in.
- 0.3-0.6: {entity} or its sector is a notable part of a broader story.
- 0.0-0.2: only a coincidental name/keyword match about an unrelated subject (a different person, place or product of the same name), or unrelated local trivia.

Respond with ONLY a number between 0.0 and 1.0.

Score:"""
        else:
            # Theme topics keep the strict "must be primarily about the topic" auditor —
            # it works well for them and their trained classifier is reliable.
            if description is None:
                description = self._get_topic_description(topic)
            definition_line = f"\nTopic definition: {description}" if description else ""
            scope_rule = ("""
- SCOPE: the topic means what its definition says. Where the definition names a focus
  (a sector, a field, a region, a kind of organisation), an article outside that focus
  scores 0.1-0.3 even when its subject matches the topic's words — a merger in mining is
  not "M&A" for a topic defined around scientific publishing.""" if description else "")
            materiality_rules = """
- MATERIALITY: the topic concerns developments of broad/strategic significance, NOT
  local administrative trivia. Purely LOCAL or single-institution items with no wider
  significance — e.g. one local college's admissions, exam results, fee notices, campus
  events, or municipal data — score LOW (0.1-0.3) even if on-topic. This is about the
  scope/materiality of the item, NOT the country it is reported from.
- Items of genuine global or strategic significance score normally regardless of where
  they occur or are reported — e.g. national R&D/science-funding policy, patent-cliff or
  generic-drug dynamics, major institutions, or developments affecting the field broadly."""
            prompt = f"""You are a strict relevance auditor. Rate the relevance of this article to the given topic.

Topic: {topic}{definition_line}{kw_line}

Article Title: {title}
Article Summary: {summary}

Rules:
- The article must be DIRECTLY about the topic, not just tangentially related
- Sharing a keyword is NOT enough — the article's main subject must match the topic
- Generic news that mentions a related term in passing scores 0.1-0.2
- Only score above 0.7 if the article is primarily about the topic{scope_rule}{materiality_rules}

Respond with ONLY a number between 0.0 and 1.0.

Score:"""

        if use_local:
            return self._compute_local_llm_score(prompt)
        else:
            return self._compute_external_llm_score(prompt)

    def _compute_local_llm_score(self, prompt: str) -> Optional[float]:
        """Use the local Qwen model (vLLM) for relevance scoring.

        VLLM_QWEN_URL points at the Qwen server when it does not share
        VLLM_BASE_URL. On this server vllm-qwen.service and vllm-phi3.service
        both bind port 8765, so only one of them runs at a time.
        """
        try:
            from litellm import completion

            VLLM_BASE_URL = os.getenv("VLLM_QWEN_URL") or os.getenv("VLLM_BASE_URL", "http://localhost:8765/v1")
            VLLM_MODEL = "Qwen/Qwen2.5-3B-Instruct"

            response = completion(
                model=f"openai/{VLLM_MODEL}",
                api_base=VLLM_BASE_URL,
                messages=[
                    {"role": "system", "content": "You are a relevance scorer. Output only a number between 0.0 and 1.0."},
                    {"role": "user", "content": prompt}
                ],
                max_tokens=10,
                temperature=0.0,
            )

            response_text = response.choices[0].message.content.strip()
            score = parse_unit_score(response_text)
            if score is not None:
                logger.info(f"🏠 Local Qwen relevance score: {score:.3f}")
                return score
            logger.warning(f"Could not parse local LLM score: {response_text!r}")
            return None

        except Exception as e:
            logger.error(f"Local LLM (Qwen) relevance scoring failed: {e}")
            return None

    def _compute_external_llm_score(self, prompt: str) -> Optional[float]:
        """Use external GPT model for relevance scoring."""
        try:
            from app.ai_models import AIModelFactory, extract_content

            # Highest-volume LLM path on the box (50k+ calls/day on wileytest).
            # Output is a single number, the exact task shape saas runs on
            # Nova Lite at scale — 13x cheaper than Haiku (cost directive
            # 2026-07-16: avoid Haiku unless necessary). Env knob for instant
            # revert: HYBRID_RELEVANCE_LLM_MODEL=gpt-5.4-mini. (Not
            # RELEVANCE_FALLBACK_MODEL — that's services/relevance_scorer.py's
            # outage-fallback knob and is pinned to bedrock-claude-haiku in
            # the tenant .envs.)
            ai = AIModelFactory.get_model(
                os.getenv("HYBRID_RELEVANCE_LLM_MODEL", "nova-lite")
            )
            response = ai.generate_sync(prompt, max_tokens=10, temperature=0.0)

            response_text = extract_content(response)
            # Extract the first number rather than strict float(): Bedrock
            # models often prefix text ("Score: 0.2"), and a parse failure
            # here becomes score None upstream — silently dropping the LLM
            # verdict. Mirrors _compute_local_llm_score.
            score = parse_unit_score(response_text)
            if score is None:
                logger.warning(f"Could not parse external LLM score: {response_text!r}")
                return None
            logger.info(f"☁️ External GPT relevance score: {score:.3f}")
            return score

        except ValueError as e:
            logger.warning(f"Could not parse external LLM score: {e}")
            return None
        except Exception as e:
            logger.error(f"External LLM relevance scoring failed: {e}")
            return None

    def _compute_jev_shadow(
        self,
        topic: str,
        title: str,
        summary: str,
        keywords: Optional[List[str]] = None,
        description: Optional[str] = None,
    ) -> Optional[Dict[str, float]]:
        """Ask the TypeSafe Jev decision model the same question the LLM judge
        gets, as typed questions. Returns ``{jev_on_topic, jev_score,
        jev_confidence}`` or ``None``. Never raises; never influences the verdict.

        The definition of "relevant" is deliberately the one from the matching
        LLM prompt in ``_compute_llm_score`` (market / brand / theme), because
        Jev reads instructions literally: in the benchmark, feeding it the
        config.json meta-description of a market topic dropped the on-topic
        median for approved articles from 0.75 to 0.45.
        """
        from app.services import typesafe_client

        if not typesafe_client.is_configured():
            return None
        brand_name = brand_name_from_topic(topic)
        market_match = _MARKET_TOPIC_RE.match(topic or '')
        kw = [k for k in (keywords or []) if k][:20]
        if market_match:
            name = market_match.group(1).strip()
            definition = (
                f"The {name} market: its technology, products, vendors, buyers, adoption, pricing, "
                f"funding, acquisitions, partnerships, leadership, analyst coverage, and practitioner "
                f"debate about how this kind of product is built, bought, evaluated or trusted. "
                f"A listed vendor does not have to be named."
            )
            secondary = f"{name} or one of its vendors is a secondary element of a story mainly about something else"
            unrelated = "an unrelated subject that only shares a word with a vendor name or search term"
        elif brand_name:
            name = brand_name
            definition = (
                f'The organisation "{name}": its products and services, its named competitors, '
                f"and the industry, sector or policy it operates in, even when {name} is not named."
            )
            secondary = f"{name} or its sector is a notable part of a broader story"
            unrelated = (f"only a coincidental name or keyword match about an unrelated subject "
                         f"(a different person, place or product with the same name), or unrelated local trivia")
        else:
            name = topic
            if description is None:
                description = self._get_topic_description(topic)
            definition = description or topic
            secondary = "the topic is mentioned in passing or is one of several subjects; or the item is purely local, single-institution administrative trivia"
            unrelated = "the article is about something else and only shares a keyword"
        state = {
            "article": {"title": title or "", "summary": (summary or "")[:4000]},
            "monitoring_topic": {"name": name, "definition": definition, "search_terms": kw},
        }
        questions = {
            "on_topic": {
                "type": "noul",
                "instructions": "Is `article` primarily about `monitoring_topic`, as `monitoring_topic.definition` describes it?",
                "criteria": {
                    "true": "The article's main subject matches the definition; an analyst tracking this topic would want to read it",
                    "false": "The topic is absent, mentioned only in passing, or matched by a coincidental word",
                },
            },
            "alignment": {
                "type": "score",
                "instructions": "How closely does `article`'s main subject align with `monitoring_topic` as defined in `monitoring_topic.definition`?",
                "criteria": [
                    f"Unrelated: {unrelated}",
                    f"Secondary: {secondary}",
                    f"Primarily about the topic: the article's subject is {name} as defined",
                ],
            },
        }
        out = typesafe_client.system_one(
            state, questions, use_case="services.hybrid_relevance_service:_compute_jev_shadow",
        )
        if not out:
            return None
        try:
            answers = out["answers"]
            on_topic = unit_value(answers["on_topic"]["noul"])
            align = answers["alignment"]
            levels = max(1, len(questions["alignment"]["criteria"]) - 1)
            raw_score = unit_value(align["score"], upper=float(levels))
            confidence = unit_value(align.get("confidence", 0.0))
        except (KeyError, TypeError, ValueError) as e:
            logger.warning(f"Jev shadow: could not read answers ({e}): {str(out)[:200]}")
            return None
        # A Noul is a probability and an ordinal Score lies on its rubric. A
        # value outside that range, a NaN, an infinity or a boolean is a broken
        # reply, not evidence: it must never clear JEV_ACCEPT_MIN.
        if on_topic is None or raw_score is None or confidence is None:
            logger.warning(f"Jev shadow: answer out of range, ignored: {str(answers)[:200]}")
            return None
        score = raw_score / levels
        return {"jev_on_topic": on_topic, "jev_score": score, "jev_confidence": confidence}

    def score_relevance(
        self,
        topic: str,
        title: str,
        summary: str,
        threshold: float = DEFAULT_THRESHOLD,
        use_llm_fallback: bool = True,
        force_llm: bool = False,
        use_local_llm: bool = False,
        full_text: Optional[str] = None,
        keywords: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Score article relevance using hybrid approach.

        Args:
            topic: The topic to check relevance against
            title: Article title
            summary: Article summary
            threshold: Score threshold for binary relevance
            use_llm_fallback: Whether to use LLM for uncertain scores
            force_llm: Force LLM usage (for comparison/testing)
            use_local_llm: If True, use local Qwen instead of external GPT for fallback
            full_text: Optional full article text (used when summary is short)

        Returns:
            Dict with relevance decision and component scores
        """
        # Force LLM mode
        if force_llm:
            llm_score = self._compute_llm_score(topic, title, summary, use_local=use_local_llm, keywords=keywords)
            # A failed call is no verdict. It used to come back as
            # relevant=False at score 0, which ingest in 'external' mode read
            # as a confident reject and wrote to the rejected-candidate ledger.
            answered = llm_score is not None
            return {
                "topic": topic,
                "relevant": (llm_score >= threshold) if answered else None,
                "score": llm_score if answered else 0.0,
                "embedding_score": None,
                "classifier_score": None,
                "ce_score": None,
                "llm_score": llm_score,
                "method": "llm_only",
                "confidence": "high" if answered else "failed",
                "status": "ok" if answered else "unavailable",
                "threshold": threshold,
            }

        # Ensure models are loaded
        if not self._embedding_loaded:
            self._load_embedding_model()
        if not self._classifier_loaded:
            self._load_classifier()

        result = {
            "accepted_by": None,
            "topic": topic,
            "relevant": False,
            "score": 0.0,
            "embedding_score": None,
            "classifier_score": None,
            "ce_score": None,
            "llm_score": None,
            "method": "none",
            "confidence": "low",
        }

        # Compute embedding similarity (always available if loaded)
        if self._embedding_loaded:
            embedding_score = self._compute_embedding_similarity(topic, title, summary, full_text)
            result["embedding_score"] = embedding_score
        else:
            embedding_score = None

        # Compute classifier score (if available).
        # The classifier was trained on "topic [SEP] title. summary" and collapses
        # to ~0 for EVERY article when the summary is missing: measured on ibaset's
        # 72-article brand corpus, title+summary scores 0.0001-0.9469 (AUC 0.981)
        # while title-only scores 0.0001-0.0034 (AUC 0.677) -- every article under
        # 0.005. Collection-time scoring often has no summary yet, so feed the
        # classifier the same text the embedding tier gets, and treat "no text to
        # judge" as unavailable rather than as a confident zero. Blending a
        # meaningless 0.0 at CLASSIFIER_WEIGHT dragged every score down by 60%.
        classifier_text = summary if (summary or "").strip() else (full_text or "")
        if self._classifier_loaded and classifier_text.strip():
            classifier_score = self._compute_classifier_score(topic, title, classifier_text)
            result["classifier_score"] = classifier_score
        else:
            classifier_score = None

        # Combine scores based on availability
        if classifier_score is not None and embedding_score is not None:
            # Both available - weighted combination
            combined_score = (
                CLASSIFIER_WEIGHT * classifier_score +
                EMBEDDING_WEIGHT * embedding_score
            )
            result["score"] = combined_score
            result["method"] = "hybrid"

        elif embedding_score is not None:
            # Only embedding available (new topic or classifier not loaded)
            result["score"] = embedding_score
            result["method"] = "embedding_only"

        elif classifier_score is not None:
            # Only classifier available
            result["score"] = classifier_score
            result["method"] = "classifier_only"

        # Set confidence based on score position
        # Only treat very low (<0.20) or very high (>0.85) as confident — everything
        # else gets LLM verification. The previous 0.35/0.65 window was too narrow;
        # the bimodal classifier (0.04 or 0.94) produced hybrid scores of ~0.24 or
        # ~0.82 that always landed outside the "uncertain" range, making LLM fallback
        # dead code.
        if result["score"] < 0.20 or result["score"] > 0.85:
            result["confidence"] = "high"
        else:
            result["confidence"] = "medium"

        # Don't let the cheap LLM override a CONFIDENT relevance classifier on trained
        # THEME topics: a 0.98-confident classifier being flipped down to 0.2 by the LLM
        # was dropping genuinely-relevant articles (e.g. Geopolitical coverage). When the
        # classifier is strongly positive we trust it and skip the LLM. Brand-monitoring
        # topics are EXEMPT — their classifier is unreliable on entity relevance (it
        # scores real brand coverage ~0.03), so the LLM remains the arbiter there.
        # Market-monitoring topics are exempt for the same reason: the classifier
        # never trained on a market label and rates general news as relevant.
        topic_is_brand = is_brand_topic(topic)
        is_market_topic = bool(_MARKET_TOPIC_RE.match(topic or ''))
        if (not topic_is_brand and not is_market_topic
                and classifier_score is not None and classifier_score >= 0.90):
            result["confidence"] = "high"

        # The mirror of the rule above, for the topics listed in
        # CLASSIFIER_REJECT_TOPICS (see the note at the top of this module).
        # Only when the measured score is already under the threshold, so the
        # stored score and the decision agree and no number is invented.
        if (topic in CLASSIFIER_REJECT_TOPICS
                and not topic_is_brand and not is_market_topic
                and classifier_score is not None and classifier_score <= CLASSIFIER_REJECT_MAX
                and result["method"] == "hybrid" and result["score"] < threshold):
            result["confidence"] = "high"
            result["method"] = "hybrid+classifier_reject"

        # No engine produced a score: the 0.0 above is an absence, not a
        # verdict. The score-position rule just called it "high" confidence,
        # which skipped every fallback and rejected the article at any positive
        # threshold. Mark it uncertain so the fallbacks get their turn.
        if result["method"] == "none":
            result["confidence"] = "medium"

        # Cross-encoder tier: for borderline cases, try the CE before paying
        # for an LLM call. Populates ce_score either way when enabled so we
        # can audit CE vs LLM agreement over time.
        # Theme topics only. Measured on real production documents
        # (title + summary, as scored below):
        #
        #   THEME topics  AUC 0.885  (199 relevant / 114 not)
        #   BRAND topics  AUC 0.478  (9 relevant / 86 not, hand-labelled)
        #
        # Brand relevance is entity disambiguation — SAGE Publishing vs Sage
        # Group plc vs sage the herb vs sage-agent-sdk on PyPI. That is a
        # named-entity problem, and a semantic reranker rates all of those as
        # similar, so on brand topics it performs at chance. Same underlying
        # reason the classifier-confidence guard above exempts brand topics.
        # is_brand_topic covers both namings ("Brand Monitoring X" and
        # "X - Brand Watch"), so one predicate serves this gate and the
        # classifier-confidence guard above.
        is_brand_like = topic_is_brand or is_market_topic
        result["ce_score"] = None
        if USE_CE_TIER and result["confidence"] == "medium" and not is_brand_like:
            ce_score = self._compute_cross_encoder_score(topic, title, summary)
            if ce_score is not None:
                result["ce_score"] = ce_score
                # Accept-only: a CE below the bar means "no opinion", not
                # "reject", and falls through to the LLM. See the CE_HIGH note
                # at the top of this module for why the reject side is gone.
                if ce_score > CE_HIGH:
                    # Keep the hybrid score as measured. The CE's scale is not
                    # the embedding/classifier scale, and raising the score to
                    # the threshold stored an invented number (WP4); the
                    # acceptance is recorded as a decision instead.
                    result["accepted_by"] = "ce_accept"
                    result["method"] = f"{result['method']}+ce"
                    result["confidence"] = "high"
                    logger.info(
                        f"🎯 CE confirmed borderline case: ce={ce_score:.4f} "
                        f"(> {CE_HIGH}), skipping LLM"
                    )

        # Jev accept-only tier: ask before paying for the LLM fallback. The
        # answer is reused as the shadow reading below, so this costs no
        # extra call. See JEV_ACCEPT at the top of this module.
        jev_pre = None
        if JEV_ACCEPT and use_llm_fallback and result["confidence"] != "high":
            try:
                jev_pre = self._compute_jev_shadow(topic, title, summary, keywords=keywords)
                if jev_pre and jev_pre["jev_on_topic"] >= JEV_ACCEPT_MIN:
                    # Accept on Jev's own criterion; the score stays as
                    # measured and the acceptance is recorded (WP4).
                    result["accepted_by"] = "jev_accept"
                    result["method"] = f"{result['method']}+jev_accept"
                    result["confidence"] = "high"
                    logger.info(f"🎯 Jev accepted borderline case: on_topic={jev_pre['jev_on_topic']:.2f} "
                                f">= {JEV_ACCEPT_MIN}, skipping LLM")
            except Exception as e:  # noqa: BLE001 — the tier must never break scoring
                logger.warning(f"Jev accept tier failed, falling through to the LLM: {e}")
                jev_pre = None

        # LLM fallback for uncertain/borderline scores
        if use_llm_fallback and result["confidence"] != "high":
            fallback_type = "🏠 Local Qwen" if use_local_llm else "☁️ GPT"
            logger.info(f"🤖 {fallback_type} fallback triggered for borderline score {result['score']:.3f}")
            llm_score = self._compute_llm_score(topic, title, summary, use_local=use_local_llm, keywords=keywords)
            if llm_score is not None:
                result["llm_score"] = llm_score
                result["score"] = llm_score  # LLM overrides when uncertain
                result["method"] = f"{result['method']}+{'local_llm' if use_local_llm else 'llm'}_fallback"
                result["confidence"] = "high"

        # Make binary decision. With no engine and no fallback there is no
        # evidence either way; say so instead of rejecting at score 0.0.
        if result["method"] == "none":
            result["status"] = "unavailable"
            result["relevant"] = None
            logger.warning(f"Relevance unavailable for '{(title or '')[:60]}': no local engine and no fallback answered")
        else:
            result["status"] = "ok"
            result["relevant"] = bool(result.get("accepted_by")) or result["score"] >= threshold
        result["threshold"] = threshold

        # Shadow tier: record what Jev would have said. Runs AFTER the decision
        # and touches none of score / relevant / method / confidence.
        result["jev_on_topic"] = None
        result["jev_score"] = None
        result["jev_confidence"] = None
        if jev_pre:
            result.update(jev_pre)
        elif JEV_SHADOW and (JEV_SHADOW_RATE >= 1.0 or random.random() < JEV_SHADOW_RATE):
            try:
                shadow = self._compute_jev_shadow(topic, title, summary, keywords=keywords)
                if shadow:
                    result.update(shadow)
                    logger.info(
                        f"🪞 Jev shadow: on_topic={shadow['jev_on_topic']:.2f} "
                        f"score={shadow['jev_score']:.2f} conf={shadow['jev_confidence']:.2f} "
                        f"vs pipeline score={result['score']:.2f} relevant={result['relevant']}"
                    )
            except Exception as e:  # noqa: BLE001 — the shadow must never break scoring
                logger.warning(f"Jev shadow failed: {e}")

        return result

    def score_batch(
        self,
        articles: List[Dict],
        threshold: float = DEFAULT_THRESHOLD,
    ) -> List[Dict[str, Any]]:
        """
        Score multiple articles efficiently.

        Args:
            articles: List of dicts with 'topic', 'title', 'summary'
            threshold: Score threshold

        Returns:
            List of result dicts
        """
        results = []

        # TODO: Batch embedding computation for efficiency
        for article in articles:
            result = self.score_relevance(
                topic=article.get("topic", ""),
                title=article.get("title", ""),
                summary=article.get("summary", ""),
                threshold=threshold,
            )
            results.append(result)

        return results

    def get_status(self) -> Dict[str, Any]:
        """Get service status."""
        return {
            "embedding_loaded": self._embedding_loaded,
            "classifier_loaded": self._classifier_loaded,
            "embedding_model": EMBEDDING_MODEL if self._embedding_loaded else None,
            "cached_topics": list(self._topic_cache.keys()),
            "classifier_weight": CLASSIFIER_WEIGHT,
            "embedding_weight": EMBEDDING_WEIGHT,
        }


# Singleton accessor
_service_instance = None


def get_hybrid_relevance_service() -> HybridRelevanceService:
    """Get the singleton hybrid relevance service."""
    global _service_instance
    if _service_instance is None:
        _service_instance = HybridRelevanceService()
    return _service_instance
