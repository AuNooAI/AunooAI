from fastapi import APIRouter, HTTPException, Query, Depends, Request, status
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from app.ai_models import model_caps
from app.model_tiers import default_model
from app.security.session import verify_session, verify_session_api
from typing import List, Dict, Optional, Callable, Any
import logging
import json
import hashlib
import re
import uuid
import time
from datetime import datetime, timedelta
from collections import Counter, defaultdict
from pydantic import BaseModel
from enum import Enum

from app.database import Database, get_database_instance
from app.database_query_facade import DatabaseQueryFacade
from app.services.auspex_service import get_auspex_service
from app.services.prompt_loader import PromptLoader
from app.analyzers.prompt_manager import PromptManager, PromptManagerError
from app.retrieval.reranker import rerank, is_enabled as rerank_is_enabled


# Consistency mode enum for analysis control
class ConsistencyMode(str, Enum):
    DETERMINISTIC = "deterministic"      # Maximum consistency, temp=0.0
    LOW_VARIANCE = "low_variance"        # High consistency, temp=0.2  
    BALANCED = "balanced"                # Good balance, temp=0.4
    CREATIVE = "creative"                # Current behavior, temp=0.7

router = APIRouter()
logger = logging.getLogger(__name__)

templates = Jinja2Templates(directory="templates")
templates.env.auto_reload = True  # Reload templates on changes

# Pydantic models for organizational profiles
class OrganizationalProfile(BaseModel):
    id: Optional[int] = None
    name: str
    description: Optional[str] = None
    industry: Optional[str] = None
    organization_type: Optional[str] = None
    region: Optional[str] = None
    key_concerns: List[str] = []
    strategic_priorities: List[str] = []
    risk_tolerance: str = "medium"
    innovation_appetite: str = "moderate"
    decision_making_style: str = "collaborative"
    stakeholder_focus: List[str] = []
    competitive_landscape: List[str] = []
    regulatory_environment: List[str] = []
    custom_context: Optional[str] = None
    is_default: bool = False

class ProfileCreateRequest(BaseModel):
    name: str
    description: Optional[str] = None
    industry: Optional[str] = None
    organization_type: Optional[str] = None
    region: Optional[str] = None
    key_concerns: List[str] = []
    strategic_priorities: List[str] = []
    risk_tolerance: str = "medium"
    innovation_appetite: str = "moderate"
    decision_making_style: str = "collaborative"
    stakeholder_focus: List[str] = []
    competitive_landscape: List[str] = []
    regulatory_environment: List[str] = []
    custom_context: Optional[str] = None
    monitored_brands: List[str] = []  # Brand names the daily briefings track

#: "All Time" in the Explore settings sends timeframe_days=0. Read from here.
_ALL_TIME_START = datetime(2000, 1, 1)


def analysis_window(timeframe_days: int, start_date: Optional[str] = None,
                    end_date: Optional[str] = None) -> tuple:
    """The period an Explore analysis reads articles from.

    Returns (start, end, label). With start_date or end_date (YYYY-MM-DD,
    both inclusive) the period is that range and label is "YYYY-MM-DD to
    YYYY-MM-DD"; a missing end means today, a missing start means
    timeframe_days before the end. Without either, it is timeframe_days back
    from now and label is None. timeframe_days 0 means all time (it used to
    mean "since midnight today").
    """
    now = datetime.now()
    if not start_date and not end_date:
        start = _ALL_TIME_START if timeframe_days <= 0 else now - timedelta(days=timeframe_days)
        return start, now, None
    try:
        end = (datetime.strptime(end_date, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
               if end_date else now)
        if start_date:
            start = datetime.strptime(start_date, "%Y-%m-%d")
        else:
            start = _ALL_TIME_START if timeframe_days <= 0 else end - timedelta(days=timeframe_days)
    except ValueError:
        raise HTTPException(status_code=400, detail="start_date and end_date must be dates as YYYY-MM-DD")
    if start > end:
        raise HTTPException(status_code=400, detail="start_date is after end_date")
    return start, end, f"{start.date().isoformat()} to {end.date().isoformat()}"


def calculate_optimal_sample_size(model: str, sample_size_mode: str = 'auto', custom_limit: int = None) -> int:
    """Calculate optimal sample size based on model capabilities and mode"""
    
    if sample_size_mode == 'custom' and custom_limit:
        return custom_limit
    
    # Calculate based on mode and model capabilities
    context_limit = model_caps(model).context
    is_mega_context = context_limit >= 1000000
    
    if sample_size_mode == 'focused':
        base_sample_size = 50 if is_mega_context else 25
    elif sample_size_mode == 'balanced':
        base_sample_size = 100 if is_mega_context else 50
    elif sample_size_mode == 'comprehensive':
        base_sample_size = 200 if is_mega_context else 100
    else:  # auto or default
        # Auto-size based on context window
        base_size = 150 if is_mega_context else 75
        
        # For trend convergence analysis, we need good coverage for pattern identification
        base_size = int(base_size * 1.2)  # Increase for better pattern coverage
        base_sample_size = base_size
    
    # Ensure reasonable limits
    max_limit = 1000 if is_mega_context else 400
    min_limit = 20  # Minimum for good pattern diversity
    
    return max(min_limit, min(base_sample_size, max_limit))

def filter_articles_by_source_quality(articles: List, source_quality: str) -> List:
    """
    Filter articles based on source quality setting.

    Args:
        articles: List of article dictionaries
        source_quality: 'all' or 'high_quality'

    Returns:
        Filtered list of articles
    """
    if source_quality == 'all':
        return articles

    # High quality filter: factual_reporting in ['High', 'Very High'] AND mbfc_credibility_rating in ['High', 'Very High']
    high_quality_articles = []
    for article in articles:
        factual = (article.get('factual_reporting') or '').strip()
        credibility = (article.get('mbfc_credibility_rating') or '').strip()

        # Accept if both factuality and credibility are High or Very High
        if (factual in ['High', 'Very High', 'high', 'very high']) and \
           (credibility in ['High', 'Very High', 'high', 'very high']):
            high_quality_articles.append(article)

    return high_quality_articles

def weight_articles_for_dashboard(articles: List, dashboard_type: str) -> List:
    """
    Weight/prioritize articles based on dashboard-specific criteria.
    Returns articles sorted by relevance for that dashboard type.

    Args:
        articles: List of article dictionaries
        dashboard_type: 'consensus', 'strategic', 'signals', 'timeline', 'horizons'

    Returns:
        Articles sorted by dashboard-specific relevance
    """
    from datetime import datetime, timedelta
    import copy

    scored_articles = []
    now = datetime.now()

    for article in articles:
        score = 0.0
        # Convert RowMapping to dict if needed
        if hasattr(article, '_mapping'):
            article_dict = dict(article._mapping)
        elif hasattr(article, '__dict__'):
            article_dict = dict(article.__dict__)
        else:
            article_dict = dict(article)

        # Parse publication date
        pub_date_str = article_dict.get('publication_date', '')
        try:
            if pub_date_str:
                pub_date = datetime.fromisoformat(pub_date_str.replace('Z', '+00:00'))
                # Remove timezone info to make it naive for comparison
                if pub_date.tzinfo is not None:
                    pub_date = pub_date.replace(tzinfo=None)
            else:
                pub_date = now
        except:
            pub_date = now

        days_old = (now - pub_date).days

        if dashboard_type == 'consensus':
            # Prioritize articles with high agreement signals
            # Boost articles with quality indicators
            quality_score = article_dict.get('quality_score', 0) or 0
            score += float(quality_score) * 2

            # Boost articles from high-credibility sources
            if (article_dict.get('mbfc_credibility_rating') or '').lower() in ['high', 'very high']:
                score += 5

            # Slight preference for recent but not too recent (30-180 days old)
            if 30 <= days_old <= 180:
                score += 3

        elif dashboard_type == 'strategic':
            # Prioritize authoritative sources and long-form analysis
            # High factuality and credibility
            if (article_dict.get('factual_reporting') or '').lower() in ['high', 'very high']:
                score += 5
            if (article_dict.get('mbfc_credibility_rating') or '').lower() in ['high', 'very high']:
                score += 5

            # Quality score boost
            quality_score = article_dict.get('quality_score', 0) or 0
            score += float(quality_score) * 3

            # Moderate recency preference (within 1 year)
            if days_old <= 365:
                score += 2

        elif dashboard_type == 'signals':
            # Prioritize recent articles (last 90 days) and emerging trends
            if days_old <= 30:
                score += 10  # Very recent
            elif days_old <= 90:
                score += 7   # Recent
            elif days_old <= 180:
                score += 3   # Moderately recent

            # Boost articles marked with future signals
            if article_dict.get('future_signal'):
                score += 5

            # Time to impact indicators
            if (article_dict.get('time_to_impact') or '').lower() in ['immediate', 'short-term']:
                score += 4

        elif dashboard_type == 'timeline':
            # Prioritize articles with temporal mentions
            # Boost articles with time_to_impact data
            if article_dict.get('time_to_impact'):
                score += 7

            # Distribute across time periods - prefer variety
            if days_old <= 60:
                score += 4
            elif days_old <= 180:
                score += 5  # Sweet spot for timeline analysis
            elif days_old <= 365:
                score += 3

            # Quality matters for timeline accuracy
            quality_score = article_dict.get('quality_score', 0) or 0
            score += float(quality_score) * 2

        elif dashboard_type == 'horizons':
            # Prioritize speculative/forward-looking content
            # Future signals are key
            if article_dict.get('future_signal'):
                score += 8

            # Longer time to impact = more relevant for futures
            time_impact = (article_dict.get('time_to_impact') or '').lower()
            if 'long' in time_impact or 'mid' in time_impact:
                score += 6

            # Some recency but not critical
            if days_old <= 180:
                score += 2

        else:  # Default/unknown dashboard type
            # Basic quality scoring
            quality_score = article_dict.get('quality_score', 0) or 0
            score += float(quality_score)

        article_dict['dashboard_score'] = score
        scored_articles.append((score, article_dict))

    # Sort by score (highest first) and return articles
    scored_articles.sort(key=lambda x: x[0], reverse=True)
    return [article for (score, article) in scored_articles]

def _extract_from_code_block(text: str) -> str:
    """Extract JSON from code blocks if present"""
    import re
    code_block_pattern = r'```(?:json)?\s*\n(.*?)\n```'
    match = re.search(code_block_pattern, text, re.DOTALL)
    if match:
        return match.group(1).strip()
    return text

def _extract_complete_json(text: str) -> str:
    """Extract the first complete JSON object from text"""
    import re
    # Find the first { and last } to extract complete JSON
    start = text.find('{')
    if start == -1:
        return text
    
    brace_count = 0
    end = start
    
    for i, char in enumerate(text[start:], start):
        if char == '{':
            brace_count += 1
        elif char == '}':
            brace_count -= 1
            if brace_count == 0:
                end = i + 1
                break
    
    if brace_count == 0:
        return text[start:end]
    return text

def _clean_and_parse_json(text: str) -> str:
    """Clean and parse JSON response"""
    # Remove any leading/trailing whitespace and non-JSON content
    text = text.strip()
    
    # Extract from code blocks if present
    text = _extract_from_code_block(text)
    
    # Extract complete JSON
    text = _extract_complete_json(text)
    
    # Fix common JSON issues
    text = _fix_common_json_issues(text)
    
    return text

def _fix_common_json_issues(text: str) -> str:
    """Fix common JSON formatting issues"""
    import re
    
    # Remove any text before the first {
    text = re.sub(r'^[^{]*', '', text)
    
    # Remove any text after the last }
    text = re.sub(r'}[^}]*$', '}', text)
    
    # Fix trailing commas
    text = re.sub(r',(\s*[}\]])', r'\1', text)
    
    return text

def _fix_json_strings(text: str) -> str:
    """Fix unterminated strings and other JSON string issues"""
    import re
    
    # First, try to find the complete JSON object
    start_brace = text.find('{')
    if start_brace == -1:
        return text
    
    # Count braces to find the end
    brace_count = 0
    end_pos = start_brace
    
    for i, char in enumerate(text[start_brace:], start_brace):
        if char == '{':
            brace_count += 1
        elif char == '}':
            brace_count -= 1
            if brace_count == 0:
                end_pos = i + 1
                break
    
    # Extract the complete JSON object
    if brace_count == 0:
        text = text[start_brace:end_pos]
    
    # Fix unterminated strings more carefully
    def fix_string(match):
        string_content = match.group(1)
        # If string doesn't end with quote, add one
        if not string_content.endswith('"'):
            string_content += '"'
        return f'"{string_content}'
    
    # Fix unterminated strings in key-value pairs
    text = re.sub(r'"([^"]*?)(?=,|\s*:|\s*[}\]])', fix_string, text)
    
    # Fix unterminated strings at the end of arrays/objects
    text = re.sub(r'"([^"]*?)(?=\s*[}\]])', fix_string, text)
    
    # Fix any remaining unterminated strings
    text = re.sub(r'"([^"]*?)(?=\s*[}\]])', fix_string, text)
    
    return text

def _complete_json_manually(text: str) -> str:
    """Manually complete truncated JSON by adding missing closing braces and brackets"""
    import re
    
    # Find the start of the JSON object
    start_brace = text.find('{')
    if start_brace == -1:
        return text
    
    # Count all braces and brackets
    brace_count = 0
    bracket_count = 0
    in_string = False
    escape_next = False
    
    for i, char in enumerate(text[start_brace:], start_brace):
        if escape_next:
            escape_next = False
            continue
        
        if char == '\\':
            escape_next = True
            continue
        
        if char == '"' and not escape_next:
            in_string = not in_string
            continue
        
        if not in_string:
            if char == '{':
                brace_count += 1
            elif char == '}':
                brace_count -= 1
            elif char == '[':
                bracket_count += 1
            elif char == ']':
                bracket_count -= 1
    
    # Add missing closing braces and brackets
    result = text[start_brace:]
    result += ']' * bracket_count
    result += '}' * brace_count
    
    return result

async def _save_analysis_version(topic: str, analysis_data: Dict, db: Database):
    """Save analysis version for potential reload"""
    try:
        # Save the version
        (DatabaseQueryFacade(db, logger)).save_analysis_version((
            topic,
            json.dumps(analysis_data),
            analysis_data.get('model_used', 'unknown'),
            analysis_data.get('analysis_depth', 'standard')
        ))
            
        logger.info(f"Saved analysis version for topic: {topic}")
    except Exception as e:
        logger.error(f"Failed to save analysis version: {str(e)}")

async def _load_latest_analysis_version(topic: str, db: Database) -> Optional[Dict]:
    """Load the latest analysis version for a topic"""
    try:
        result = (DatabaseQueryFacade(db, logger)).get_latest_analysis_version(topic)

        if result:
            analysis_data = json.loads(result[0])
            logger.info(f"Loaded previous analysis version for topic: {topic}")
            return analysis_data
        else:
            logger.info(f"No previous analysis version found for topic: {topic}")
            return None
    except Exception as e:
        logger.error(f"Failed to load analysis version: {str(e)}")
        return None

def _attempt_json_completion(text: str) -> str:
    """Attempt to complete incomplete JSON"""
    import re
    
    # Count braces to see if JSON is incomplete
    open_braces = text.count('{')
    close_braces = text.count('}')
    
    if open_braces > close_braces:
        # Add missing closing braces
        missing_braces = open_braces - close_braces
        text += '}' * missing_braces
    
    # Fix common incomplete structures
    if not text.strip().endswith('}'):
        # Try to find the last complete object and close it
        last_brace = text.rfind('}')
        if last_brace != -1:
            text = text[:last_brace + 1]
    
    return text

def _preprocess_response(response: str) -> str:
    """Preprocess AI response to extract valid JSON"""
    
    # Clean the response
    cleaned = _clean_and_parse_json(response)
    
    # Try to parse as JSON
    try:
        json.loads(cleaned)
        return cleaned
    except json.JSONDecodeError:
        # Try to fix common issues
        fixed = _attempt_json_completion(cleaned)
        try:
            json.loads(fixed)
            return fixed
        except json.JSONDecodeError:
            # If still invalid, return the original cleaned text
            return cleaned

@router.get("/api/trend-convergence/models", dependencies=[Depends(verify_session_api)])
async def get_trend_convergence_models():
    """Available AI models for foresight analysis.

    These tenants route every request through Bedrock; the litellm_config
    exposes ~two dozen aliases (gpt-*, gemini-*, mixtral-*, claude-*-latest)
    that all collapse onto just a few real Bedrock models. Surfacing those
    aliases mislabels Claude as GPT/Gemini and shows duplicates, so we expose
    only the DISTINCT underlying models with honest labels. Ordered
    flagship-first so the UI hook's ``modelsData[0]`` default picks Sonnet.

    Every model-picker in the UI reads this route. ``/api/available_models``
    now hides tagged legacy aliases, but this route stays the picker source
    because it adds display labels and context limits.
    """
    # (id, label, context_limit) — the distinct models actually available.
    # IDs must be the CANONICAL model names from the litellm yaml, never the
    # legacy alias names (bedrock-claude-*): get_available_models() filters
    # tagged aliases out, so an alias id here silently vanishes from every
    # picker via the intersection below. Entries a tenant's yaml doesn't
    # carry are hidden by the same intersection, so this list can safely
    # name models only some tenants have.
    SUPPORTED = [
        ('claude-sonnet-4-5', 'Claude Sonnet 4.5'),
        ('claude-sonnet-5-5', 'Claude Sonnet 5.5'),
        ('claude-sonnet-5',   'Claude Sonnet 5'),
        ('claude-opus-5',     'Claude Opus 5'),
        ('claude-haiku-4-5',  'Claude Haiku 4.5'),
        ('nova-pro',          'Nova Pro'),
        ('nova-lite',         'Nova Lite'),
        ('bedrock-kimi-k2-5', 'Kimi K2.5'),
    ]
    # Limits come from the model the id runs on (ai_models.model_caps), so the
    # UI and the backend size prompts from the same numbers.
    _all = []
    for mid, label in SUPPORTED:
        caps = model_caps(mid)
        _all.append({'id': mid, 'name': label, 'context_limit': caps.context,
                     'max_output': caps.max_output, 'reasoning': caps.reasoning,
                     'provider': 'bedrock'})
    try:
        from app.ai_models import get_available_models
        # Name -> provider, so the dropdowns can label a model with the
        # provider the config actually routes it through rather than a
        # hardcoded guess.
        scanned = {m['name']: m for m in (get_available_models() or [])
                   if isinstance(m, dict) and m.get('name')}
        # Keep only models the config actually exposes; fall back to the full
        # set if the availability scan returns nothing (avoids an empty menu).
        formatted = [{**m, 'provider': scanned[m['id']].get('provider') or m['provider']}
                     for m in _all if m['id'] in scanned] if scanned else _all
        return formatted or _all
    except Exception as e:
        logger.error(f"Error fetching models: {str(e)}")
        return _all

# Label table lives in app.compliance.ai_disclosure so the EOS and focus-group
# run metadata, the exports and this route all spell a model the same way.
from app.compliance.ai_disclosure import model_label as _disclosure_label

@router.get("/api/ai-disclosure/models", dependencies=[Depends(verify_session_api)])
async def get_ai_disclosure_models(days: int = Query(30, ge=1, le=365)):
    """Models that actually ran on this deployment, for the EU AI Act
    Art. 50 disclosure footer.

    The picker route above lists what a user MAY choose, ordered
    flagship-first, so a footer that copied its first entries named Claude
    Sonnet and Opus on sites whose enrichment runs on Kimi and Nova. This
    route reads the usage ledger instead: distinct models with at least one
    successful call in the window, most-used first. Falls back to the
    configured picker list only when the ledger is missing or empty.
    """
    import asyncio

    def _read_ledger():
        db = get_database_instance()
        return db.fetch_all(
            """
            SELECT COALESCE(NULLIF(resolved_model, ''), model) AS model_id,
                   COUNT(*) AS calls
            FROM llm_usage_log
            WHERE created_at > NOW() - make_interval(days => ?)
              AND COALESCE(status, 'success') = 'success'
            GROUP BY 1
            ORDER BY 2 DESC
            """,
            (int(days),),
        )

    rows = []
    try:
        rows = await asyncio.to_thread(_read_ledger)
    except Exception as e:
        logger.warning(f"ai-disclosure: usage ledger unavailable, using picker list: {e}")

    if rows:
        seen: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            label = _disclosure_label(str(r.get('model_id') or ''))
            if not label:
                continue
            entry = seen.setdefault(label, {'id': r.get('model_id'), 'name': label, 'calls': 0})
            entry['calls'] += int(r.get('calls') or 0)
        models = sorted(seen.values(), key=lambda m: -m['calls'])
        return {'source': 'usage_ledger', 'days': days, 'models': models}

    picker = await get_trend_convergence_models()
    return {'source': 'configured', 'days': days,
            'models': [{'id': m['id'], 'name': m['name'], 'calls': None} for m in picker]}

@router.get("/api/trend-convergence/{topic}")
async def generate_trend_convergence(
    topic: str,
    timeframe_days: int = Query(365),
    start_date: Optional[str] = Query(None, description="First day to read (YYYY-MM-DD). With end_date, replaces timeframe_days."),
    end_date: Optional[str] = Query(None, description="Last day to read (YYYY-MM-DD), inclusive. Defaults to today."),
    model: str = Query(...),
    source_quality: str = Query("all", description="Source quality filter: all, high_quality"),
    sample_size_mode: str = Query("auto"),
    custom_limit: int = Query(None),
    persona: str = Query("executive", description="Analysis persona: executive, analyst, strategist"),
    customer_type: str = Query("general", description="Customer type: general, enterprise, startup"),
    consistency_mode: ConsistencyMode = Query(ConsistencyMode.BALANCED, description="AI consistency: deterministic, low_variance, balanced, creative"),
    enable_caching: bool = Query(True, description="Enable result caching"),
    cache_duration_hours: int = Query(24, description="Cache validity period"),
    profile_id: int = Query(None, description="Organizational profile ID for context"),
    tab: str = Query(None, description="Specific tab to generate: consensus, strategic, signals, timeline, horizons, or None for all"),
    cache_only: bool = Query(False, description="Return cached data only, never generate new analysis"),
    db: Database = Depends(get_database_instance),
    session: dict = Depends(verify_session)
):
    """Generate trend convergence analysis with improved consistency and tab-specific generation"""

    try:
        logger.info(f"Generating trend convergence analysis for topic: {topic}, model: {model}, consistency: {consistency_mode.value}")

        # Generate unique run ID for this analysis
        import uuid
        run_id = str(uuid.uuid4())

        # No profile given: use the tenant's default profile, resolved here so
        # the cache key and the run log record the profile the prompt used.
        if not profile_id:
            try:
                default_profile = (DatabaseQueryFacade(db, logger)).get_default_organisational_profile()
                if default_profile:
                    profile_id = default_profile['id']
                    logger.info(f"No profile_id given; using default organisational profile {profile_id} ({default_profile['name']})")
            except Exception as e:
                logger.error(f"Default organisational profile lookup failed: {e}")

        window_start, window_end, window = analysis_window(timeframe_days, start_date, end_date)
        if window:
            timeframe_days = (window_end.date() - window_start.date()).days + 1

        # Generate comprehensive cache key for all parameters including tab
        cache_key = generate_comprehensive_cache_key(
            topic, timeframe_days, model, source_quality, sample_size_mode,
            custom_limit, profile_id, consistency_mode, persona, customer_type, tab,
            window=window,
        )

        # cache_only mode: return any cached result regardless of age, never generate
        if cache_only:
            facade = DatabaseQueryFacade(db, logger)
            # Try exact cache key first, then fall back to the newest analysis for
            # this topic that carries the requested tab's content. Falling back to
            # "newest of any tab" handed the Horizons tab a Consensus run, whose
            # analysis_id then 404'd on /horizons/{id}/download.html (sunstar, 2026-09-03).
            result = facade.get_cached_trend_analysis(cache_key)
            if not result:
                result = facade.get_latest_cached_trend_analysis_for_topic(
                    topic, content_key=_TAB_CONTENT_KEYS.get(tab or "")
                )
            if result:
                analysis_data = json.loads(result['version_data'])
                raw_created = result['created_at']
                created_at = raw_created if isinstance(raw_created, datetime) else datetime.fromisoformat(raw_created)
                age_hours = (datetime.now() - created_at).total_seconds() / 3600
                analysis_data['_cache_info'] = {
                    'cached': True,
                    'age_hours': round(age_hours, 2),
                    'cache_key': cache_key,
                    'created_at': created_at.isoformat(),
                    'last_updated': created_at.strftime('%d.%m.%Y')
                }
                return analysis_data
            raise HTTPException(status_code=404, detail="No cached analysis available")

        # Try to get cached result first if caching is enabled
        if enable_caching:
            cached_result = await get_cached_analysis(cache_key, db, cache_duration_hours)
            if cached_result:
                logger.info(f"Returning cached analysis for {topic} (consistency: {consistency_mode.value})")

                # Log cache hit
                facade = DatabaseQueryFacade(db, logger)
                facade.create_analysis_run_log(
                    run_id=run_id,
                    analysis_type='trend_convergence',
                    topic=topic,
                    model_used=model,
                    sample_size=optimal_sample_size if 'optimal_sample_size' in locals() else None,
                    timeframe_days=timeframe_days,
                    consistency_mode=consistency_mode.value,
                    profile_id=profile_id,
                    persona=persona,
                    customer_type=customer_type,
                    cache_key=cache_key,
                    cache_hit=True,
                    metadata={'source_quality': source_quality}
                )
                facade.complete_analysis_run_log(run_id, status='completed')

                return cached_result
        
        # Calculate optimal sample size based on model and mode
        # For GPT-4.1 (1M context): base_size=150 * 1.2 = 180 articles
        # For smaller models: base_size=75 * 1.2 = 90 articles
        optimal_sample_size = calculate_optimal_sample_size(model, sample_size_mode, custom_limit)
        logger.info(f"Using sample size: {optimal_sample_size} articles for model: {model}")
        
        articles = (DatabaseQueryFacade(db, logger)).get_articles_with_dynamic_limit(
            consistency_mode,
            topic,
            window_start,
            window_end,
            optimal_sample_size
        )

        if not articles:
            raise HTTPException(
                status_code=404,
                detail=f"No articles found for topic '{topic}' in the specified timeframe"
            )

        logger.info(f"Found {len(articles)} articles for analysis")

        # The same rule as the topic-report decks: blocked publishers,
        # aggregators, press-release wires and repeated headlines never
        # become numbered evidence in a report that goes to a customer.
        from app.services.report_corpus import filter_report_corpus
        # The rows are RowMappings; the filter skips anything not a dict.
        articles = filter_report_corpus([dict(a) for a in articles], topic=topic)

        # Filter by source quality if specified
        filtered_articles = filter_articles_by_source_quality(articles, source_quality)
        logger.info(f"After source quality filter ({source_quality}): {len(filtered_articles)} articles")

        # Rerank the filtered pool against the trend-convergence framing so the
        # heuristic weighting + deterministic selection below pick from the most
        # semantically relevant slice. No-op when RERANK_ENABLED is false.
        if rerank_is_enabled() and len(filtered_articles) > optimal_sample_size:
            rerank_query = f"{topic} emerging trends convergence strategic signals"
            filtered_articles = await rerank(
                query=rerank_query,
                candidates=filtered_articles,
                text_fn=lambda a: f"{a.get('title', '')}. {a.get('summary', '')}",
                top_k=min(len(filtered_articles), optimal_sample_size * 2),
            )
            logger.info(
                f"Reranked pool to top {len(filtered_articles)} for trend-convergence framing"
            )

        if not filtered_articles:
            if source_quality == 'high_quality':
                # Inform user that no high-quality articles exist, suggest alternative
                total_count = len(articles)
                raise HTTPException(
                    status_code=422,
                    detail=f"No high-quality articles found for topic '{topic}'. Found {total_count} total articles. Please change 'Source Quality' filter to 'All Sources' in the configuration panel."
                )
            else:
                raise HTTPException(
                    status_code=404,
                    detail=f"No articles found for topic '{topic}'. Please check the topic name or add more articles to the database."
                )

        # Weight/prioritize articles for the specific dashboard type (if tab is specified)
        if tab:
            weighted_articles = weight_articles_for_dashboard(filtered_articles, tab)
            logger.info(f"Articles weighted for dashboard type: {tab}")
        else:
            # No specific tab, use default weighting (balanced)
            weighted_articles = filtered_articles

        # Use deterministic article selection for consistency
        diverse_articles = select_articles_deterministic(weighted_articles, min(len(weighted_articles), optimal_sample_size), consistency_mode)
        logger.info(f"Selected {len(diverse_articles)} diverse articles using {consistency_mode.value} mode")

        # Create analysis run log
        facade = DatabaseQueryFacade(db, logger)
        facade.create_analysis_run_log(
            run_id=run_id,
            analysis_type='trend_convergence',
            topic=topic,
            model_used=model,
            sample_size=optimal_sample_size,
            timeframe_days=timeframe_days,
            consistency_mode=consistency_mode.value,
            profile_id=profile_id,
            persona=persona,
            customer_type=customer_type,
            cache_key=cache_key,
            cache_hit=False,
            metadata={
                'source_quality': source_quality,
                'sample_size_mode': sample_size_mode,
                'custom_limit': custom_limit
            }
        )

        # Log all articles being reviewed
        facade.log_articles_for_analysis_run(run_id, diverse_articles)

        # Prepare analysis summary using diverse articles
        analysis_summary = prepare_analysis_summary(diverse_articles, topic)
        
        # Get organizational profile if specified; otherwise the tenant's
        # default profile, so a request without the picker is still analysed
        # from the tenant's own perspective rather than a generic one.
        organizational_profile = None
        if True:
            try:
                facade_for_profile = DatabaseQueryFacade(db, logger)
                if profile_id:
                    profile_row = facade_for_profile.get_organisational_profile(profile_id)
                else:
                    profile_row = facade_for_profile.get_default_organisational_profile()
                    if profile_row:
                        profile_id = profile_row['id']
                        logger.info(f"No profile_id given; using default organisational profile {profile_id} ({profile_row['name']})")
                if profile_row:
                    # get_organisational_profile returns a SQLAlchemy mapping
                    # (keyed by column name), so access by name — positional
                    # indexing raised "Could not locate column in row for
                    # column '0'" and the profile silently never loaded.
                    def _pj(v):
                        # key_concerns etc. may be stored as JSON text or already
                        # decoded (JSONB); tolerate both.
                        if not v:
                            return []
                        if isinstance(v, (list, dict)):
                            return v
                        try:
                            return json.loads(v)
                        except (ValueError, TypeError):
                            return []
                    organizational_profile = {
                        'id': profile_row['id'],
                        'name': profile_row['name'],
                        'description': profile_row['description'],
                        'industry': profile_row['industry'],
                        'organization_type': profile_row['organization_type'],
                        'region': profile_row['region'],
                        'key_concerns': _pj(profile_row['key_concerns']),
                        'strategic_priorities': _pj(profile_row['strategic_priorities']),
                        'risk_tolerance': profile_row['risk_tolerance'],
                        'innovation_appetite': profile_row['innovation_appetite'],
                        'decision_making_style': profile_row['decision_making_style'],
                        'stakeholder_focus': _pj(profile_row['stakeholder_focus']),
                        'competitive_landscape': _pj(profile_row['competitive_landscape']),
                        'regulatory_environment': _pj(profile_row['regulatory_environment']),
                        'custom_context': profile_row['custom_context']
                    }
                else:
                    logger.warning(f"Organizational profile {profile_id} not found and no default profile set, using generic template")
            except Exception as e:
                logger.error(f"Error loading organizational profile: {str(e)}")
                
        # Get configurable prompt template based on persona, customer type, and profile
        prompt_template = get_enhanced_prompt_template(persona, customer_type, organizational_profile)
        
        # Create the AI prompt for trend convergence analysis
        org_context = ""
        if organizational_profile:
            org_context = f"""

ORGANIZATIONAL CONTEXT:
- Organization: {organizational_profile['name']}
- Industry: {organizational_profile['industry']}
- Type: {organizational_profile['organization_type']}
- Description: {organizational_profile['description']}
- Key Concerns: {', '.join(organizational_profile['key_concerns'])}
- Strategic Priorities: {', '.join(organizational_profile['strategic_priorities'])}
- Risk Tolerance: {organizational_profile['risk_tolerance']}
- Innovation Appetite: {organizational_profile['innovation_appetite']}
- Decision Making Style: {organizational_profile['decision_making_style']}
- Key Stakeholders: {', '.join(organizational_profile['stakeholder_focus'])}
- Competitive Landscape: {', '.join(organizational_profile['competitive_landscape'])}
- Regulatory Environment: {', '.join(organizational_profile['regulatory_environment'])}
- Additional Context: {organizational_profile['custom_context']}
"""


        # Determine which prompt to use based on tab parameter
        if tab == "consensus":
            # Use specialized consensus analysis prompt
            logger.info("Generating Consensus Analysis tab only")
            formatted_prompt = generate_consensus_analysis_prompt(
                topic, diverse_articles, org_context, prompt_template, organizational_profile
            )
        elif tab == "strategic":
            # Use specialized strategic recommendations prompt
            logger.info("Generating Strategic Recommendations tab only")
            formatted_prompt = generate_strategic_recommendations_prompt(
                topic, diverse_articles, org_context, prompt_template, organizational_profile
            )
        elif tab == "signals":
            # Use specialized market signals prompt
            logger.info("Generating Market Signals tab only")
            formatted_prompt = generate_market_signals_prompt(
                topic, diverse_articles, org_context, organizational_profile
            )
        elif tab == "timeline":
            # Use specialized impact timeline prompt
            logger.info("Generating Impact Timeline tab only")
            formatted_prompt = generate_impact_timeline_prompt(
                topic, diverse_articles, org_context, organizational_profile
            )
        elif tab == "horizons":
            # Use specialized future horizons prompt
            logger.info("Generating Future Horizons tab only")
            formatted_prompt = generate_future_horizons_prompt(
                topic, diverse_articles, org_context, organizational_profile
            )
            logger.info(f"Future Horizons prompt (first 500 chars): {formatted_prompt[:500]}")
            logger.info(f"Checking if prompt contains 'Three Horizons': {'Three Horizons' in formatted_prompt}")
            logger.info(f"Checking if prompt contains 'h1|h2|h3': {'h1|h2|h3' in formatted_prompt}")
        else:
            # Generate all tabs with unified prompt (legacy mode)
            logger.info("Generating all tabs with unified prompt")
            formatted_prompt = f"""Analyze {len(articles)} articles about "{topic}" and create a comprehensive strategic planning document.{org_context}

STRATEGIC FOCUS: {prompt_template['focus']}
EXECUTIVE FRAMEWORK: {prompt_template['framework_emphasis']}
NEXT STEPS APPROACH: {prompt_template['next_steps_style']}

REQUIRED OUTPUT FORMAT - Use EXACTLY this JSON structure:

{{
  "topic": "{topic}",
  "strategic_recommendations": {{
    "near_term": {{
      "timeframe": "2025-2027",
      "trends": [
        {{
          "name": "Trend Name",
          "description": "Brief description of the trend",
          "strength": "High|Medium|Low",
          "momentum": "Increasing|Steady|Decreasing",
          "key_indicators": ["indicator1", "indicator2", "indicator3"],
          "strategic_actions": ["action1", "action2", "action3"]
        }}
      ]
    }},
    "mid_term": {{
      "timeframe": "2027-2032",
      "trends": [
        {{
          "name": "Trend Name",
          "description": "Brief description of the trend",
          "strength": "High|Medium|Low",
          "momentum": "Increasing|Steady|Decreasing",
          "key_indicators": ["indicator1", "indicator2", "indicator3"],
          "strategic_actions": ["action1", "action2", "action3"]
        }}
      ]
    }},
    "long_term": {{
      "timeframe": "2032+",
      "trends": [
        {{
          "name": "Trend Name",
          "description": "Brief description of the trend",
          "strength": "High|Medium|Low",
          "momentum": "Increasing|Steady|Decreasing",
          "key_indicators": ["indicator1", "indicator2", "indicator3"],
          "strategic_actions": ["action1", "action2", "action3"]
        }}
      ]
    }}
  }},
  "convergences": [
    {{
      "name": "Convergence Name",
      "description": "Description of how trends converge",
      "consensus_percentage": 80,
      "consensus_type": "Positive Growth|Mixed Consensus|Regulatory Response|Safety/Security|Societal Impact",
      "probability": "High|Medium|Low",
      "impact": "Transformative|Significant|Moderate",
      "timeframe": "2025-2028",
      "timeline_start_year": 2024,
      "timeline_end_year": 2050,
      "timeline_consensus": "Short-term (2025-2027)|Mid-term (2027-2030)|Long-term (2030-2035+)",
      "sentiment_distribution": {{
        "positive": 60,
        "neutral": 25,
        "critical": 15
      }},
      "articles_analyzed": 45,
      "converging_trends": ["Trend Name 1", "Trend Name 2"],
      "key_indicators": ["indicator1", "indicator2"],
      "optimistic_outlier": {{
        "year": 2024,
        "description": "Optimistic scenario description",
        "source_percentage": 25
      }},
      "pessimistic_outlier": {{
        "year": 2040,
        "description": "Pessimistic scenario description",
        "source_percentage": 35
      }},
      "strategic_implication": "Strategic implication or action recommendation",
      "key_articles": [
        {{
          "title": "Article title from source data",
          "url": "https://example.com/article",
          "summary": "Brief summary of why this article supports this convergence",
          "sentiment": "positive|neutral|critical"
        }}
      ]
    }}
  ],
  "executive_decision_framework": {{
    "principles": [
      {{
        "name": "Principle Name",
        "description": "Brief description of the decision principle",
        "rationale": "Why this principle is important",
        "implementation": "How to apply this principle"
      }}
    ]
  }},
  "next_steps": [
    {{
      "priority": "High|Medium|Low",
      "action": "Specific actionable step",
      "timeline": "When to complete this",
      "stakeholders": ["stakeholder1", "stakeholder2"],
      "success_metrics": ["metric1", "metric2"]
    }}
  ],
  "future_signals": [
    {{
      "name": "Signal name describing the future indicator",
      "description": "Brief description of the signal",
      "frequency": "Badge|Emerging|Established|Dominant",
      "time_to_impact": "Immediate/Short-term|Mid-term|Long-term"
    }}
  ],
  "disruption_scenarios": [
    {{
      "title": "Scenario title",
      "description": "Description of the potential disruption or risk",
      "probability": "High|Medium|Low",
      "severity": "Critical|Significant|Moderate"
    }}
  ],
  "opportunities": [
    {{
      "title": "Opportunity title",
      "description": "Description of the strategic opportunity",
      "feasibility": "High|Medium|Low",
      "potential_impact": "Transformative|Significant|Moderate"
    }}
  ],
  "key_insights": [
    {{
      "quote": "Key insight or quote from analysis",
      "source": "Source attribution (e.g., 'Industry Analysis', 'Market Research')",
      "relevance": "How this insight relates to the topic"
    }}
  ],
  "impact_timeline": [
    {{
      "title": "Impact area title",
      "description": "Brief description of the impact",
      "timeline_start": 2024,
      "timeline_end": 2030,
      "tooltip_positions": [
        {{"year": 2025, "label": "Tooltip"}},
        {{"year": 2028, "label": "Tooltip"}}
      ]
    }}
  ],
  "scenarios": [
    {{
      "title": "Scenario title",
      "description": "Description of the scenario",
      "probability": "Plausible|Probable|Possible|Preferable|Wildcard",
      "timeframe": "2025-2027",
      "icon": "📝"
    }}
  ]
}}

ARTICLE DATA:
{analysis_summary}

ANALYSIS INSTRUCTIONS:
- Identify 2 major trends for each time horizon (near-term, mid-term, long-term)
- Find 3-4 convergence points where trends intersect across timeframes
- For each convergence, calculate consensus percentage (typically 70-90% for strong consensus)
- For each convergence, identify BOTH optimistic and pessimistic outliers with specific years, descriptions, and source percentages
- For each convergence, determine the consensus_type (Positive Growth, Mixed Consensus, Regulatory Response, Safety/Security, or Societal Impact)
- For each convergence, analyze sentiment distribution across articles (positive, neutral, critical percentages that sum to 100)
- For each convergence, specify timeline_consensus (Short-term 2025-2027, Mid-term 2027-2030, or Long-term 2030-2035+)
- For each convergence, set articles_analyzed to the number of relevant articles supporting this convergence
- For each convergence, include 2-3 key supporting articles from the article data with real URLs and summaries
- For each convergence, provide a strategic_implication that explains the business/organizational impact
- Create 4 impact timeline items showing key impact areas
- Create 4-6 scenarios across probability categories (Plausible: 2-3, Probable: 2-3)
- Create 3-4 executive decision principles for strategic planning
- Provide 3-4 specific, actionable next steps with priorities
- Identify 3-4 future signals with their frequency and time to impact
- Identify 2 disruption scenarios or strategic risks
- Identify 2 strategic opportunities
- Extract 4-6 key insights from evidence synthesis - these should be compelling quotes or observations from the analysis with clear source attribution and relevance explanation
- Focus on cross-cutting patterns and concise, actionable content
- Keep all descriptions brief and to the point

STRATEGIC FOCUS:
- Near-term (2025-2027): Immediate strategic actions and market positioning
- Mid-term (2027-2032): Medium-term planning and competitive advantage
- Long-term (2032+): Future vision and transformation opportunities

EXECUTIVE FRAMEWORK:
- Decision principles should guide strategic choices
- Focus on risk management and opportunity capture
- Consider stakeholder impact and resource allocation

NEXT STEPS:
- Prioritize by impact and feasibility
- Include clear timelines and ownership
- Define measurable success metrics

RESPONSE FORMAT:
- Return ONLY the JSON object above, no additional text
- Keep all descriptions concise (under 80 words each)
- Ensure proper JSON formatting with all brackets and commas
- Do not include any explanatory text outside the JSON

ARTICLES FOR ANALYSIS:
Below are the {len(articles)} articles to analyze. When citing articles in key_articles, use the actual title and uri from these articles:

"""

        # Add article details to the prompt
        for i, article in enumerate(articles[:100], 1):  # Limit to first 100 to avoid token limits
            formatted_prompt += f"""
Article {i}:
- Title: {article.get('title', 'Untitled')}
- URI: {article.get('uri', 'No URI')}
- Summary: {article.get('summary', 'No summary')[:200]}
- Publication Date: {article.get('publication_date', 'Unknown')}
- Sentiment: {article.get('sentiment', 'Unknown')}
- Category: {article.get('category', 'Unknown')}
"""

        formatted_prompt += "\nNow analyze these articles and provide the JSON response."
        
        # Use Auspex service for reliable AI response handling (like consensus analysis)
        auspex = get_auspex_service()
        
        try:
            # Create a temporary chat session for the analysis
            # Note: user_id must be None if user doesn't exist in users table due to foreign key constraint
            user_from_session = session.get('user')
            user_id = None  # Default to None for foreign key safety

            if user_from_session and not isinstance(user_from_session, dict):
                # Only use user_id if it's a string (username) from the users table
                # OAuth users are stored as dicts and should use user_id=None
                user_id = user_from_session

            chat_id = await auspex.create_chat_session(
                topic=topic,
                user_id=user_id,
                title=f"Trend Convergence Analysis: {topic}"
            )
            
            # Get the AI response using consistency-aware wrapper
            response_text = await generate_analysis_with_consistency(
                auspex, chat_id, formatted_prompt, model, consistency_mode
            )
            
            # Clean up the temporary chat session
            auspex.delete_chat_session(chat_id)
            
            logger.info(f"AI response received for topic: {topic}")
            logger.info(f"Raw AI response (first 200 chars): {response_text[:200]}...")

            # Check for common API errors in the response text
            if "Error generating response:" in response_text:
                error_message = response_text

                # Check for specific error types
                if "RateLimitError" in error_message or "exceeded your current quota" in error_message:
                    logger.error(f"API quota/rate limit error: {error_message}")
                    raise HTTPException(
                        status_code=429,
                        detail=f"API quota exceeded for model '{model}'. Please switch to a different model or add credits to your API account."
                    )
                elif "AuthenticationError" in error_message or "Invalid API key" in error_message:
                    logger.error(f"API authentication error: {error_message}")
                    raise HTTPException(
                        status_code=401,
                        detail=f"API authentication failed for model '{model}'. Please check your API key configuration."
                    )
                elif "ServiceUnavailableError" in error_message or "overloaded" in error_message:
                    logger.error(f"API service unavailable: {error_message}")
                    raise HTTPException(
                        status_code=503,
                        detail=f"AI service temporarily unavailable for model '{model}'. Please try again in a few moments."
                    )
                else:
                    logger.error(f"AI service error: {error_message}")
                    raise HTTPException(
                        status_code=500,
                        detail=f"AI model error: {error_message[:200]}..."
                    )

            # Extract JSON robustly: prefer a fenced ```json block, run the
            # shared preprocessor (strips fences, balances/completes braces),
            # then decode with raw_decode so trailing prose after the object is
            # tolerated. Only 500 when nothing parseable remains. The prior
            # naive extraction (non-greedy {.*?}, first-{ to last-}) 500'd on
            # nested objects and trailing content.
            import re

            _fence = re.search(r'```(?:json)?\s*(\{.*\})\s*```', response_text, re.DOTALL)
            _raw = _fence.group(1) if _fence else response_text
            _cleaned = _preprocess_response(_raw)
            _start = _cleaned.find('{')
            trend_convergence_data = None
            if _start >= 0:
                _candidate = _cleaned[_start:]
                try:
                    trend_convergence_data, _ = json.JSONDecoder().raw_decode(_candidate)
                except json.JSONDecodeError as e:
                    # Some models (notably the Nova tier) emit structurally
                    # invalid JSON for this large schema (missing commas). Fall
                    # back to json_repair, which fixes common LLM JSON errors.
                    logger.warning(f"Strict JSON parse failed ({e}); trying json_repair fallback")
                    try:
                        import json_repair
                        repaired = json_repair.loads(_candidate)
                        if isinstance(repaired, dict) and repaired:
                            trend_convergence_data = repaired
                            logger.info("json_repair salvaged the AI response")
                    except Exception as _rep_err:
                        logger.warning(f"json_repair fallback failed: {_rep_err}")
                    if trend_convergence_data is None:
                        logger.info(f"Cleaned response: {_candidate[:500]}...")
            if trend_convergence_data is None:
                logger.info(f"Raw response: {response_text[:500]}...")
                raise HTTPException(status_code=500, detail="Failed to parse AI response as valid JSON")

        except HTTPException:
            raise
        except Exception as e:
            logger.error(f"AI model error: {str(e)}")
            raise HTTPException(status_code=500, detail=f"AI model error: {str(e)}")
        
        # Validate and enhance the response
        if not isinstance(trend_convergence_data, dict):
            raise HTTPException(status_code=500, detail="AI response is not a valid dictionary")

        # Handle tab-specific responses differently than unified responses
        if tab:
            # For tab-specific requests, the response contains only that tab's data
            # We need to ensure the proper structure is returned
            logger.info(f"Processing tab-specific response for tab: {tab}")

            # Create a base structure
            full_response = {
                'topic': topic,
                'strategic_recommendations': {},
                'convergences': [],
                'executive_decision_framework': {"principles": []},
                'next_steps': [],
                'future_signals': [],
                'disruption_scenarios': [],
                'opportunities': [],
                'key_insights': [],
                'impact_timeline': [],
                'scenarios': []
            }

            # Merge the tab-specific data into the full structure
            full_response.update(trend_convergence_data)
            trend_convergence_data = full_response
        else:
            # For unified responses, ensure all required fields exist
            if 'strategic_recommendations' not in trend_convergence_data:
                trend_convergence_data['strategic_recommendations'] = {}
            if 'convergences' not in trend_convergence_data:
                trend_convergence_data['convergences'] = []
            if 'executive_decision_framework' not in trend_convergence_data:
                trend_convergence_data['executive_decision_framework'] = {"principles": []}
            if 'next_steps' not in trend_convergence_data:
                trend_convergence_data['next_steps'] = []
            if 'future_signals' not in trend_convergence_data:
                trend_convergence_data['future_signals'] = []
            if 'disruption_scenarios' not in trend_convergence_data:
                trend_convergence_data['disruption_scenarios'] = []
            if 'opportunities' not in trend_convergence_data:
                trend_convergence_data['opportunities'] = []
            if 'key_insights' not in trend_convergence_data:
                trend_convergence_data['key_insights'] = []
            if 'impact_timeline' not in trend_convergence_data:
                trend_convergence_data['impact_timeline'] = []
            if 'scenarios' not in trend_convergence_data:
                trend_convergence_data['scenarios'] = []
        
        # Validate that the response is valid JSON
        try:
            # Test that we can serialize and deserialize the data
            json.dumps(trend_convergence_data)
        except (TypeError, ValueError) as e:
            logger.error(f"Invalid JSON structure in response: {e}")
            raise HTTPException(status_code=500, detail="AI response contains invalid JSON structure")

        # Validate Three Horizons scenarios
        if 'scenarios' in trend_convergence_data and isinstance(trend_convergence_data['scenarios'], list):
            for i, scenario in enumerate(trend_convergence_data['scenarios']):
                if not isinstance(scenario, dict):
                    logger.error(f"Scenario {i} is not a dict: {scenario}")
                    continue

                # Log actual type value for debugging
                actual_type = scenario.get('type', 'MISSING')
                logger.info(f"Scenario {i} '{scenario.get('title', 'NO TITLE')}' has type: '{actual_type}'")

                # Validate type is one of h1, h2, h3
                if actual_type not in ['h1', 'h2', 'h3']:
                    logger.error(f"INVALID TYPE: Scenario {i} has type '{actual_type}' instead of h1/h2/h3")
                    logger.error(f"Full scenario: {scenario}")

        # Drop categories a truncated response left half-written. json_repair
        # closes the JSON where the model stopped, so the last category can be
        # missing its confidence block (and everything after it); the React
        # card reads `3_confidence_level.majority_agreement` and the whole tab
        # crashed on one such category (wileytest, Patent Cliffs, 2026-09-03).
        if isinstance(trend_convergence_data.get('categories'), list):
            complete, dropped = [], []
            for category in trend_convergence_data['categories']:
                if (isinstance(category, dict)
                        and isinstance(category.get('1_consensus_type'), dict)
                        and isinstance(category.get('3_confidence_level'), dict)):
                    complete.append(category)
                else:
                    dropped.append((category or {}).get('category_name', '?') if isinstance(category, dict) else '?')
            if dropped:
                logger.warning(
                    f"Dropping {len(dropped)} incomplete consensus categor{'y' if len(dropped) == 1 else 'ies'} "
                    f"(missing 1_consensus_type or 3_confidence_level, usually a truncated response): {dropped}"
                )
                trend_convergence_data['categories'] = complete

        # Normalize sentiment distributions in categories (fix data quality issues)
        if 'categories' in trend_convergence_data:
            for category in trend_convergence_data['categories']:
                if '1_consensus_type' in category and 'distribution' in category['1_consensus_type']:
                    dist = category['1_consensus_type']['distribution']
                    if all(key in dist for key in ['positive', 'neutral', 'critical']):
                        total = dist['positive'] + dist['neutral'] + dist['critical']

                        # If sum is around 1.0, they're fractions - convert to percentages
                        if 0.9 < total <= 1.1:
                            dist['positive'] *= 100
                            dist['neutral'] *= 100
                            dist['critical'] *= 100
                        # If sum is < 10, they're raw counts - scale to percentages
                        elif total < 10 and total > 0:
                            factor = 100.0 / total
                            dist['positive'] *= factor
                            dist['neutral'] *= factor
                            dist['critical'] *= factor

        # Transform Market Signals quotes from new format to legacy format
        if tab == 'signals' or 'future_signals' in trend_convergence_data:
            quotes = []
            article_lookup = {idx + 1: article for idx, article in enumerate(diverse_articles)}

            # Extract quotes from future_signals
            if 'future_signals' in trend_convergence_data:
                for signal in trend_convergence_data.get('future_signals', []):
                    if 'quote' in signal and 'quote_source' in signal:
                        source_article = article_lookup.get(signal['quote_source'])
                        if source_article:
                            quotes.append({
                                'text': signal['quote'],
                                'source': source_article.get('title', 'Unknown Source'),
                                'url': source_article.get('uri', ''),
                                'context': signal.get('signal', 'Future Signal'),
                                'quote_type': signal.get('quote_type', 'summary'),
                                'relevance': f"Future Signal: {signal.get('timeline', 'Unknown timeline')}"
                            })

            # Extract quotes from risk_cards
            if 'risk_cards' in trend_convergence_data:
                for disruption in trend_convergence_data.get('risk_cards', []):
                    if 'quote' in disruption and 'quote_source' in disruption:
                        source_article = article_lookup.get(disruption['quote_source'])
                        if source_article:
                            quotes.append({
                                'text': disruption['quote'],
                                'source': source_article.get('title', 'Unknown Source'),
                                'url': source_article.get('uri', ''),
                                'context': disruption.get('title', 'Risk Card'),
                                'quote_type': disruption.get('quote_type', 'summary'),
                                'relevance': f"Risk: {disruption.get('severity', 'Unknown')} severity"
                            })

            # Extract quotes from opportunity_cards
            if 'opportunity_cards' in trend_convergence_data:
                for opp in trend_convergence_data.get('opportunity_cards', []):
                    if 'quote' in opp and 'quote_source' in opp:
                        source_article = article_lookup.get(opp['quote_source'])
                        if source_article:
                            quotes.append({
                                'text': opp['quote'],
                                'source': source_article.get('title', 'Unknown Source'),
                                'url': source_article.get('uri', ''),
                                'context': opp.get('title', 'Opportunity'),
                                'quote_type': opp.get('quote_type', 'summary'),
                                'relevance': f"Opportunity: {opp.get('impact', 'Unknown')} impact"
                            })

            # Add quotes to response
            if quotes:
                trend_convergence_data['quotes'] = quotes
                logger.info(f"Transformed {len(quotes)} quotes for Market Signals (direct_quotes: {sum(1 for q in quotes if q.get('quote_type') == 'direct_quote')}, summaries: {sum(1 for q in quotes if q.get('quote_type') == 'summary')})")

        # Add metadata
        trend_convergence_data.update({
            'generated_at': datetime.now().isoformat(),
            'articles_analyzed': len(diverse_articles),
            'total_articles_found': len(articles),
            'timeframe_days': timeframe_days,
            # The dates the articles were read from, so a reader (the MCP
            # get_consensus tool, the Consensus tab) can say which period a
            # run covers rather than only how many days back from its run.
            'window_start': window_start.date().isoformat(),
            'window_end': window_end.date().isoformat(),
            'model_used': model,
            'source_quality': source_quality,
            'persona': persona,
            'customer_type': customer_type,
            'consistency_mode': consistency_mode.value,
            'caching_enabled': enable_caching,
            'organizational_profile': organizational_profile,
            'version': 3  # Increment version for consistency features
        })

        # Save tab-specific analyses to dedicated tables
        if tab and tab in ['consensus', 'timeline', 'strategic', 'horizons', 'signals']:
            analysis_id = str(uuid.uuid4())
            trend_convergence_data['analysis_id'] = analysis_id

            # Calculate analysis duration (approximate - from run creation)
            analysis_duration = (datetime.now() - datetime.fromisoformat(trend_convergence_data['generated_at'])).total_seconds()

            user_id = session.get('user_id')

            if tab == 'consensus':
                # Prepare article list for storage
                article_list = []
                for idx, article in enumerate(diverse_articles, 1):
                    article_list.append({
                        'id': idx,
                        'title': article.get('title', 'Untitled'),
                        'source': article.get('source', 'Unknown Source'),
                        'url': article.get('uri', article.get('url', '')),
                        'publication_date': str(article.get('publication_date', ''))[:10] if article.get('publication_date') else 'Unknown'
                    })

                # Add article_list to response data for frontend
                trend_convergence_data['article_list'] = article_list

                facade.save_consensus_analysis(
                    analysis_id=analysis_id,
                    user_id=user_id,
                    topic=topic,
                    timeframe=window or f"{timeframe_days} days",
                    selected_categories=[],
                    raw_output=trend_convergence_data,
                    article_list=article_list,
                    total_articles_analyzed=len(diverse_articles),
                    analysis_duration_seconds=analysis_duration
                )
                logger.info(f"Saved consensus analysis {analysis_id} to database")

                # Store reference articles for consensus analysis
                article_uris = [a.get('uri') for a in diverse_articles if a.get('uri')]
                facade.save_consensus_reference_articles(
                    consensus_id=analysis_id,
                    article_uris=article_uris,
                    topic=topic
                )
                logger.info(f"Stored {len(article_uris)} reference articles for consensus analysis {analysis_id}")

            elif tab == 'timeline':
                facade.save_impact_timeline_analysis(
                    analysis_id=analysis_id,
                    user_id=user_id,
                    topic=topic,
                    model_used=model,
                    raw_output=trend_convergence_data,
                    total_articles_analyzed=len(diverse_articles),
                    analysis_duration_seconds=analysis_duration
                )
                logger.info(f"Saved impact timeline analysis {analysis_id} to database")

                # Store reference articles for impact timeline
                article_uris = [a.get('uri') for a in diverse_articles if a.get('uri')]
                facade.save_impact_timeline_articles(
                    timeline_id=analysis_id,
                    article_uris=article_uris,
                    topic=topic
                )
                logger.info(f"Stored {len(article_uris)} reference articles for timeline analysis {analysis_id}")

            elif tab == 'strategic':
                facade.save_strategic_recommendations_analysis(
                    analysis_id=analysis_id,
                    user_id=user_id,
                    topic=topic,
                    model_used=model,
                    raw_output=trend_convergence_data,
                    total_articles_analyzed=len(diverse_articles),
                    analysis_duration_seconds=analysis_duration
                )
                logger.info(f"Saved strategic recommendations analysis {analysis_id} to database")

                # Store reference articles for strategic recommendations
                article_uris = [a.get('uri') for a in diverse_articles if a.get('uri')]
                facade.save_strategic_recommendation_articles(
                    recommendation_id=analysis_id,
                    article_uris=article_uris,
                    topic=topic
                )
                logger.info(f"Stored {len(article_uris)} reference articles for strategic recommendations {analysis_id}")

            elif tab == 'horizons':
                facade.save_future_horizons_analysis(
                    analysis_id=analysis_id,
                    user_id=user_id,
                    topic=topic,
                    model_used=model,
                    raw_output=trend_convergence_data,
                    total_articles_analyzed=len(diverse_articles),
                    analysis_duration_seconds=analysis_duration
                )
                logger.info(f"Saved future horizons analysis {analysis_id} to database")

                # Store reference articles for future horizons
                article_uris = [a.get('uri') for a in diverse_articles if a.get('uri')]
                facade.save_future_horizon_articles(
                    horizon_id=analysis_id,
                    article_uris=article_uris,
                    topic=topic
                )
                logger.info(f"Stored {len(article_uris)} reference articles for future horizons {analysis_id}")

            elif tab == 'signals':
                # Save market signals analysis (if not already being saved elsewhere)
                facade.save_market_signals_analysis(
                    analysis_id=analysis_id,
                    user_id=user_id,
                    topic=topic,
                    model_used=model,
                    raw_output=trend_convergence_data,
                    total_articles_analyzed=len(diverse_articles),
                    analysis_duration_seconds=analysis_duration
                )
                logger.info(f"Saved market signals analysis {analysis_id} to database")

                # Store reference articles for market signals
                article_uris = [a.get('uri') for a in diverse_articles if a.get('uri')]
                facade.save_market_signal_articles(
                    signal_id=analysis_id,
                    article_uris=article_uris,
                    topic=topic
                )
                logger.info(f"Stored {len(article_uris)} reference articles for market signals {analysis_id}")

        # Save this version for potential reload (legacy system)
        await _save_analysis_version(topic, trend_convergence_data, db)
        
        # Save with enhanced caching system if caching is enabled
        if enable_caching:
            await save_analysis_with_cache(cache_key, topic, trend_convergence_data, db)
        
        # Count trends across all timeframes
        total_trends = 0
        if 'strategic_recommendations' in trend_convergence_data:
            for timeframe in ['near_term', 'mid_term', 'long_term']:
                if timeframe in trend_convergence_data['strategic_recommendations']:
                    total_trends += len(trend_convergence_data['strategic_recommendations'][timeframe].get('trends', []))
        
        logger.info(f"Successfully generated strategic analysis with {total_trends} trends across timeframes")

        # Complete the analysis run log
        facade.complete_analysis_run_log(
            run_id=run_id,
            articles_analyzed=len(diverse_articles),
            status='completed'
        )

        # Add cache metadata for freshly generated data
        now = datetime.now()
        trend_convergence_data['_cache_info'] = {
            'cached': False,
            'age_hours': 0,
            'cache_key': cache_key,
            'created_at': now.isoformat(),
            'last_updated': now.strftime('%d.%m.%Y'),
            'run_id': run_id  # Include run_id for reference
        }

        # Data is now used directly by the frontend - no transformation needed

        return trend_convergence_data
        
    except HTTPException:
        # Log failed analysis if run_id exists
        if 'run_id' in locals() and 'facade' in locals():
            try:
                facade.complete_analysis_run_log(
                    run_id=run_id,
                    status='failed',
                    error_message='HTTP exception occurred'
                )
            except:
                pass
        raise
    except Exception as e:
        logger.error(f"Error generating trend convergence analysis: {str(e)}")

        # Log failed analysis if run_id exists
        if 'run_id' in locals() and 'facade' in locals():
            try:
                facade.complete_analysis_run_log(
                    run_id=run_id,
                    status='failed',
                    error_message=str(e)
                )
            except:
                pass

        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")

def select_diverse_articles(articles: List, limit: int) -> List:
    """Select diverse articles based on category, sentiment, and recency."""
    if len(articles) <= limit:
        return articles

    # Convert to dictionary format for easier processing
    article_dicts = []
    for i, article in enumerate(articles):
        article_dict = {
            'id': i,
            'title': article['title'],
            'summary': article['summary'],
            'uri': article['uri'],
            'publication_date': article['publication_date'],
            'sentiment': article['sentiment'],
            'category': article['category'],
            'future_signal': article['future_signal'],
            'driver_type': article['driver_type'],
            'time_to_impact': article['time_to_impact'],
            'similarity_score': 1.0 - (i / len(articles))  # Higher score for newer articles
        }
        article_dicts.append(article_dict)
    
    # Group articles by different dimensions
    by_category = defaultdict(list)
    by_sentiment = defaultdict(list)
    by_time_impact = defaultdict(list)
    
    for article in article_dicts:
        by_category[article.get("category", "Other")].append(article)
        by_sentiment[article.get("sentiment", "Neutral")].append(article)
        by_time_impact[article.get("time_to_impact", "Unknown")].append(article)
    
    selected = []
    
    # Strategy 1: Ensure category diversity (60% of selections)
    category_quota = int(limit * 0.6)
    categories = list(by_category.keys())
    per_category = max(1, category_quota // len(categories))
    
    for category in categories:
        cat_articles = by_category[category]
        # Sort by similarity score (newer articles first)
        cat_articles.sort(key=lambda x: x.get("similarity_score", 0), reverse=True)
        selected.extend(cat_articles[:per_category])
        if len(selected) >= category_quota:
            break
    
    # Strategy 2: Ensure sentiment diversity (25% of selections)
    sentiment_quota = int(limit * 0.25)
    remaining_articles = [a for a in article_dicts if a not in selected]
    
    sentiments = ["Positive", "Negative", "Neutral", "Critical"]
    for sentiment in sentiments:
        sent_articles = [a for a in remaining_articles if a.get("sentiment", "").startswith(sentiment)]
        if sent_articles and len(selected) < limit:
            sent_articles.sort(key=lambda x: x.get("similarity_score", 0), reverse=True)
            selected.extend(sent_articles[:max(1, sentiment_quota // len(sentiments))])
    
    # Strategy 3: Fill remaining with highest-scoring articles
    remaining_articles = [a for a in article_dicts if a not in selected]
    remaining_articles.sort(key=lambda x: x.get("similarity_score", 0), reverse=True)
    
    while len(selected) < limit and remaining_articles:
        selected.append(remaining_articles.pop(0))
    
    # Convert back to original format
    selected_original = []
    for article_dict in selected:
        # Find the original article by matching key fields
        for original_article in articles:
            if (original_article['title'] == article_dict['title'] and
                original_article['publication_date'] == article_dict['publication_date']):
                selected_original.append(original_article)
                break

    return selected_original[:limit]

def select_articles_deterministic(articles: List, limit: int, 
                                consistency_mode: ConsistencyMode) -> List:
    """
    Select articles with deterministic, reproducible results.
    
    Key improvements:
    1. Stable sorting using multiple criteria
    2. Hash-based selection for consistency
    3. Deterministic category distribution
    4. Predictable tie-breaking
    """
    
    if len(articles) <= limit:
        return articles
    
    # Create stable article representation
    article_data = []
    for i, article in enumerate(articles):
        # Create deterministic hash from stable content
        stable_content = f"{article['title']}|{article['publication_date']}|{article['category'] or 'Unknown'}"  # title|date|category
        article_hash = hashlib.md5(stable_content.encode()).hexdigest()[:8]

        article_data.append({
            'original_index': i,
            'original_article': article,
            'title': article['title'],
            'publication_date': article['publication_date'],
            'category': article['category'] or 'Unknown',
            'sentiment': article['sentiment'] or 'Neutral',
            'hash': article_hash,
            'recency_score': 1.0 - (i / len(articles))
        })
    
    # Deterministic sorting: category, then date, then hash
    if consistency_mode in [ConsistencyMode.DETERMINISTIC, ConsistencyMode.LOW_VARIANCE]:
        article_data.sort(key=lambda x: (x['category'], x['publication_date'], x['hash']))
    else:
        # Still stable but prioritizes recency
        article_data.sort(key=lambda x: (x['recency_score'], x['hash']), reverse=True)
    
    # Deterministic category-based selection
    selected = []
    by_category = defaultdict(list)
    
    for article in article_data:
        by_category[article['category']].append(article)
    
    # Sort categories by name for consistency
    sorted_categories = sorted(by_category.keys())
    category_quota = int(limit * 0.6)
    articles_per_category = max(1, category_quota // len(sorted_categories))
    
    # Select from each category deterministically
    for category in sorted_categories:
        cat_articles = by_category[category]
        if consistency_mode == ConsistencyMode.DETERMINISTIC:
            # Pure deterministic: sort by hash after recency
            cat_articles.sort(key=lambda x: (x['recency_score'], x['hash']), reverse=True)
        else:
            # Weighted by recency but stable
            cat_articles.sort(key=lambda x: x['recency_score'], reverse=True)
        
        selected.extend(cat_articles[:articles_per_category])
        if len(selected) >= category_quota:
            break
    
    # Fill remaining slots deterministically
    remaining_articles = [a for a in article_data if a not in selected]
    remaining_articles.sort(key=lambda x: (x['recency_score'], x['hash']), reverse=True)
    
    while len(selected) < limit and remaining_articles:
        selected.append(remaining_articles.pop(0))
    
    # Return original article format
    return [item['original_article'] for item in selected[:limit]]

def prepare_analysis_summary(articles: List, topic: str) -> str:
    """Prepare a structured summary of article data for the AI prompt"""
    
    # Analyze patterns in the data
    sentiments = []
    categories = []
    drivers = []
    signals = []
    time_impacts = []

    for article in articles:  # Process all articles
        if article['sentiment']:
            sentiments.append(article['sentiment'])
        if article['category']:
            categories.append(article['category'])
        if article['driver_type']:
            drivers.append(article['driver_type'])
        if article['future_signal']:
            signals.append(article['future_signal'])
        if article['time_to_impact']:
            time_impacts.append(article['time_to_impact'])
    
    # Count frequencies
    sentiment_counts = Counter(sentiments)
    category_counts = Counter(categories)
    driver_counts = Counter(drivers)
    signal_counts = Counter(signals)
    time_impact_counts = Counter(time_impacts)
    
    # Build analysis summary
    summary = f"""**Topic Analysis for: {topic}**

**Data Overview:**
- Total articles analyzed: {len(articles)}
- Date range: {str(articles[-1]['publication_date'])[:10] if articles and articles[-1]['publication_date'] else 'Unknown'} to {str(articles[0]['publication_date'])[:10] if articles and articles[0]['publication_date'] else 'Unknown'}

**Sentiment Distribution:**
{chr(10).join([f"- {sent}: {count} articles" for sent, count in sentiment_counts.most_common(5)])}

**Category Distribution:**
{chr(10).join([f"- {cat}: {count} articles" for cat, count in category_counts.most_common(5)])}

**Most Common Drivers:**
{chr(10).join([f"- {driver}: {count} mentions" for driver, count in driver_counts.most_common(5)])}

**Future Signals Identified:**
{chr(10).join([f"- {signal}: {count} mentions" for signal, count in signal_counts.most_common(5)])}

**Time to Impact Distribution:**
{chr(10).join([f"- {impact}: {count} articles" for impact, count in time_impact_counts.most_common(5)])}
"""
    
    return summary

def get_enhanced_prompt_template(persona: str = "executive", customer_type: str = "general", organizational_profile: Dict = None) -> Dict[str, str]:
    """Get enhanced configurable prompt template based on persona, customer type, and organizational profile"""
    
    # Base templates
    templates = {
        "executive": {
            "general": {
                "focus": "Strategic decision-making and competitive positioning",
                "framework_emphasis": "Risk management and opportunity capture",
                "next_steps_style": "High-level strategic initiatives with clear ownership"
            },
            "enterprise": {
                "focus": "Enterprise transformation and digital strategy",
                "framework_emphasis": "Change management and stakeholder alignment",
                "next_steps_style": "Cross-functional initiatives with governance"
            },
            "startup": {
                "focus": "Market positioning and growth strategy",
                "framework_emphasis": "Agile decision-making and resource optimization",
                "next_steps_style": "Rapid execution with measurable milestones"
            }
        },
        "analyst": {
            "general": {
                "focus": "Data-driven insights and trend analysis",
                "framework_emphasis": "Evidence-based decision making",
                "next_steps_style": "Analytical approach with clear metrics"
            },
            "enterprise": {
                "focus": "Comprehensive market analysis and competitive intelligence",
                "framework_emphasis": "Systematic evaluation and benchmarking",
                "next_steps_style": "Detailed research and reporting cycles"
            },
            "startup": {
                "focus": "Market validation and product-market fit",
                "framework_emphasis": "Lean methodology and rapid iteration",
                "next_steps_style": "MVP testing and customer feedback loops"
            }
        },
        "strategist": {
            "general": {
                "focus": "Long-term vision and strategic planning",
                "framework_emphasis": "Scenario planning and strategic foresight",
                "next_steps_style": "Strategic roadmap with key milestones"
            },
            "enterprise": {
                "focus": "Corporate strategy and portfolio management",
                "framework_emphasis": "Strategic alignment and value creation",
                "next_steps_style": "Strategic initiatives with clear value drivers"
            },
            "startup": {
                "focus": "Strategic positioning and competitive advantage",
                "framework_emphasis": "Innovation strategy and market disruption",
                "next_steps_style": "Strategic pivots and market expansion"
            }
        }
    }
    
    # Get base template
    base_template = templates.get(persona, templates["executive"]).get(customer_type, templates["executive"]["general"])
    
    # Enhance with organizational profile if provided
    if organizational_profile:
        enhanced_template = base_template.copy()
        
        # Customize focus based on organization type and industry
        org_type = organizational_profile.get('organization_type', '').lower()
        industry = organizational_profile.get('industry', '').lower()
        
        # Organization-type specific customizations
        if 'publisher' in org_type or 'academic' in industry or 'scientific' in industry:
            enhanced_template['focus'] += f" with specific attention to {organizational_profile.get('industry', 'publishing')} industry dynamics"
            enhanced_template['framework_emphasis'] += ", intellectual property considerations, and content ecosystem sustainability"
            enhanced_template['next_steps_style'] += " while balancing traditional publishing values with digital innovation"

        elif 'ngo' in org_type or 'nonprofit' in org_type or 'activist' in org_type or 'advocacy' in org_type:
            enhanced_template['focus'] += f" with emphasis on advocacy, public awareness, and social impact in {organizational_profile.get('industry', 'civil society')}"
            enhanced_template['framework_emphasis'] += ", grassroots mobilization, coalition-building strategies, and stakeholder pressure tactics"
            enhanced_template['next_steps_style'] += " prioritizing influence campaigns, public education, advocacy initiatives, and alliance-building rather than direct implementation"

        elif 'government' in org_type or 'public sector' in org_type or 'public' in org_type or 'agency' in org_type:
            enhanced_template['focus'] += f" with focus on policy-making, regulation, and public service delivery in {organizational_profile.get('industry', 'public sector')}"
            enhanced_template['framework_emphasis'] += ", regulatory frameworks, stakeholder governance, and public accountability"
            enhanced_template['next_steps_style'] += " emphasizing policy development, regulatory enforcement mechanisms, public resource allocation, and inter-agency coordination"

        elif 'think tank' in org_type or 'research institution' in org_type or 'research' in org_type or 'institute' in org_type:
            enhanced_template['focus'] += f" with emphasis on research, analysis, and evidence-based policy recommendations in {organizational_profile.get('industry', 'research and policy')}"
            enhanced_template['framework_emphasis'] += ", rigorous analysis, policy brief development, and expert convening"
            enhanced_template['next_steps_style'] += " prioritizing research initiatives, policy papers, stakeholder briefings, and thought leadership rather than direct policy implementation"

        elif 'manufacturer' in org_type or 'manufacturing' in org_type or 'industrial' in org_type:
            enhanced_template['focus'] += f" with focus on operational excellence, supply chain resilience, and production efficiency in {organizational_profile.get('industry', 'manufacturing')}"
            enhanced_template['framework_emphasis'] += ", quality control, cost optimization, and sustainable manufacturing practices"
            enhanced_template['next_steps_style'] += " emphasizing process improvements, technology adoption, supplier relationships, and workforce development"

        elif 'bank' in org_type or 'financial' in org_type or 'finance' in org_type or 'insurer' in org_type or 'insurance' in org_type:
            enhanced_template['focus'] += f" with focus on risk management, regulatory compliance, and customer trust in {organizational_profile.get('industry', 'financial services')}"
            enhanced_template['framework_emphasis'] += ", financial stability, regulatory adherence, and fiduciary responsibility"
            enhanced_template['next_steps_style'] += " emphasizing risk mitigation, compliance frameworks, customer protection, and conservative innovation approaches"

        elif 'security' in org_type or 'cybersecurity' in org_type or 'security_team' in org_type:
            enhanced_template['focus'] += f" with focus on threat prevention, incident response, and security architecture in {organizational_profile.get('industry', 'cybersecurity')}"
            enhanced_template['framework_emphasis'] += ", threat intelligence, vulnerability management, and zero-trust principles"
            enhanced_template['next_steps_style'] += " emphasizing proactive defense, rapid detection and response, security awareness, and continuous monitoring"
        
        # Add key concerns to framework emphasis
        key_concerns = organizational_profile.get('key_concerns', [])
        if key_concerns:
            concerns_str = ', '.join(key_concerns[:3])  # Limit to top 3 concerns
            enhanced_template['framework_emphasis'] += f", with particular focus on {concerns_str}"
        
        # Adjust decision making style
        decision_style = organizational_profile.get('decision_making_style', 'collaborative')
        if decision_style == 'collaborative':
            enhanced_template['next_steps_style'] += " emphasizing stakeholder consensus and collaborative implementation"
        elif decision_style == 'data-driven':
            enhanced_template['next_steps_style'] += " with strong emphasis on metrics, KPIs, and evidence-based validation"
        elif decision_style == 'agile':
            enhanced_template['next_steps_style'] += " prioritizing rapid iteration, flexibility, and adaptive execution"
        
        # Add risk tolerance consideration
        risk_tolerance = organizational_profile.get('risk_tolerance', 'medium')
        if risk_tolerance == 'low':
            enhanced_template['framework_emphasis'] += ", prioritizing risk mitigation and conservative approaches"
        elif risk_tolerance == 'high':
            enhanced_template['framework_emphasis'] += ", embracing calculated risks and innovative approaches"
        
        return enhanced_template
    
    return base_template

# ============================================================================
# TAB-SPECIFIC PROMPT GENERATION FUNCTIONS
# ============================================================================

def _year_vars() -> Dict[str, Any]:
    """Today and the year offsets the consensus and horizons prompts use.

    Their examples used to be fixed years (2025, 2025-2040), and the model
    copied them: an October 2026 run gave "2025" milestones, which were
    already past. The prompts now carry {today} and {year_plus_N}."""
    now = datetime.now()
    out: Dict[str, Any] = {"today": now.date().isoformat(), "current_year": now.year}
    for n in (1, 2, 5, 7, 8, 10, 12, 15):
        out[f"year_plus_{n}"] = now.year + n
    return out


def generate_consensus_analysis_prompt(
    topic: str,
    articles: List,
    org_context: str,
    prompt_template: Dict[str, str],
    organizational_profile: Dict = None
) -> str:
    """
    Generate specialized prompt for Consensus Analysis tab using Auspex numbered field structure.
    Focus on evidence synthesis, convergence identification, and key insights.
    Matches skunkworkx consensus_analysis.html data structure.
    """

    # Load prompt from JSON file
    prompt_data = PromptLoader.load_prompt("consensus_analysis", "current")

    analysis_summary = prepare_analysis_summary(articles, topic)

    # Get organization-specific context
    org_type = organizational_profile.get('organization_type', 'executive') if organizational_profile else 'executive'
    org_name = organizational_profile.get('name', 'your organization') if organizational_profile else 'your organization'
    action_vocabulary = get_action_vocabulary(org_type)

    # Create numbered article reference list for citations
    article_references = "\n".join([
        f"[{i+1}] {article.get('title', 'Untitled')}\n    Source: {article.get('source', 'Unknown Source')} | Date: {str(article.get('publication_date', ''))[:10] if article.get('publication_date') else 'Unknown'}\n    URL: {article.get('uri', article.get('url', ''))}"
        for i, article in enumerate(articles)
    ])

    # Fill prompt template variables
    system_prompt, user_prompt = PromptLoader.get_prompt_template(
        prompt_data,
        {
            "topic": topic,
            "article_count": len(articles),
            "articles": analysis_summary,
            "article_references": article_references,
            "org_context": f"CRITICAL ORGANIZATIONAL CONTEXT: You are advising {org_name}, a {org_type} organization. ALL analysis and recommendations must be appropriate for their organizational type, capabilities, and sphere of influence.{org_context}\n\nIMPORTANT: Your outputs must align with what a {org_type} organization can realistically do. Do NOT recommend actions that require governmental authority, corporate resources, or capabilities beyond this organization's scope.",
            "action_vocabulary": action_vocabulary,
            "org_name": org_name,
            "org_type": org_type,
            "prompt_focus": prompt_template.get('focus', 'Strategic decision-making and competitive positioning'),
            **_year_vars(),
        }
    )

    # Combine system and user prompts
    return f"{system_prompt}\n\n{user_prompt}"



def get_framework_section_name(org_type: str) -> str:
    """Get appropriate framework section name based on organization type."""
    org_type_lower = org_type.lower()

    if 'ngo' in org_type_lower or 'nonprofit' in org_type_lower or 'activist' in org_type_lower or 'advocacy' in org_type_lower:
        return "advocacy_and_influence_framework"
    elif 'government' in org_type_lower or 'public sector' in org_type_lower or 'public' in org_type_lower or 'agency' in org_type_lower:
        return "policy_and_governance_framework"
    elif 'publisher' in org_type_lower or 'academic' in org_type_lower or 'scientific' in org_type_lower:
        return "content_strategy_framework"
    elif 'think tank' in org_type_lower or 'research institution' in org_type_lower or 'research' in org_type_lower or 'institute' in org_type_lower:
        return "research_and_policy_framework"
    else:
        return "executive_decision_framework"


def get_action_vocabulary(org_type: str) -> str:
    """Get appropriate action vocabulary based on organization type."""
    org_type_lower = org_type.lower()

    if 'ngo' in org_type_lower or 'nonprofit' in org_type_lower or 'activist' in org_type_lower or 'advocacy' in org_type_lower:
        return """APPROPRIATE ACTIONS FOR YOUR ORGANIZATION TYPE (NGO/Activist):
- Advocate for policy changes through lobbying and stakeholder engagement
- Launch public awareness and education campaigns
- Build coalitions with aligned organizations and communities
- Mobilize grassroots support and public pressure
- Publish reports, briefings, and position papers to influence opinion
- Engage media to amplify messages and shape narratives
- Organize events, protests, or demonstrations (when appropriate)
- Monitor and report on relevant developments
- Provide testimony to government bodies or international forums"""

    elif 'government' in org_type_lower or 'public sector' in org_type_lower or 'public' in org_type_lower or 'agency' in org_type_lower:
        return """APPROPRIATE ACTIONS FOR YOUR ORGANIZATION TYPE (Government/Public Sector):
- Develop and implement policies and regulations
- Enforce compliance through regulatory mechanisms
- Allocate public resources and funding
- Coordinate inter-agency initiatives
- Conduct public consultations and stakeholder engagement
- Commission research and expert analysis
- Provide public services and infrastructure
- Establish standards and certification programs"""

    elif 'publisher' in org_type_lower or 'academic' in org_type_lower or 'scientific' in org_type_lower:
        return """APPROPRIATE ACTIONS FOR YOUR ORGANIZATION TYPE (Publisher/Academic):
- Publish content, research, and educational materials
- Convene expert panels and editorial boards
- Commission research and thought leadership pieces
- Curate and disseminate knowledge
- Educate audiences through various channels
- Foster researcher and author communities
- Develop digital platforms and tools
- Protect and manage intellectual property"""

    elif 'think tank' in org_type_lower or 'research institution' in org_type_lower or 'research' in org_type_lower or 'institute' in org_type_lower:
        return """APPROPRIATE ACTIONS FOR YOUR ORGANIZATION TYPE (Think Tank/Research Institution):
- Conduct rigorous research and analysis
- Publish policy briefs, white papers, and reports
- Brief policymakers and stakeholders
- Convene expert roundtables and conferences
- Provide expert testimony and consultation
- Build evidence bases for policy recommendations
- Foster networks of researchers and practitioners
- Engage in public education and thought leadership"""

    elif 'manufacturer' in org_type_lower or 'manufacturing' in org_type_lower or 'industrial' in org_type_lower:
        return """APPROPRIATE ACTIONS FOR YOUR ORGANIZATION TYPE (Manufacturing):
- Optimize production processes and efficiency
- Adopt new technologies and automation
- Strengthen supplier relationships and supply chain resilience
- Invest in workforce development and training
- Implement quality control and assurance systems
- Pursue sustainability and environmental initiatives
- Expand into new markets or product lines
- Form strategic partnerships or joint ventures"""

    elif 'bank' in org_type_lower or 'financial' in org_type_lower or 'finance' in org_type_lower or 'insurer' in org_type_lower or 'insurance' in org_type_lower:
        return """APPROPRIATE ACTIONS FOR YOUR ORGANIZATION TYPE (Financial Services):
- Enhance risk management frameworks
- Ensure regulatory compliance
- Develop new financial products or services
- Strengthen customer protection measures
- Invest in digital transformation and fintech
- Conduct stress testing and scenario planning
- Build capital reserves and liquidity buffers
- Improve customer experience and trust"""

    else:
        return """APPROPRIATE ACTIONS FOR YOUR ORGANIZATION TYPE (General Business/Enterprise):
- Develop and launch new products or services
- Enter new markets or expand existing presence
- Invest in technology and digital transformation
- Form strategic partnerships or acquisitions
- Optimize operations and cost structures
- Invest in workforce capabilities
- Enhance customer experience and engagement
- Build competitive advantages and market position"""


def generate_strategic_recommendations_prompt(
    topic: str,
    articles: List,
    org_context: str,
    prompt_template: Dict[str, str],
    organizational_profile: Dict = None
) -> str:
    """
    Generate specialized prompt for Strategic Recommendations tab.
    Focus on near/mid/long-term trends and actionable recommendations.
    """

    # Load prompt from JSON file
    prompt_data = PromptLoader.load_prompt("strategic_recommendations", "current")

    analysis_summary = prepare_analysis_summary(articles, topic)

    # Get organization-specific section names and vocabulary
    org_type = organizational_profile.get('organization_type', 'executive') if organizational_profile else 'executive'
    org_name = organizational_profile.get('name', 'your organization') if organizational_profile else 'your organization'
    framework_section = get_framework_section_name(org_type)
    action_vocabulary = get_action_vocabulary(org_type)

    # Create numbered article reference list
    article_references = "\n".join([
        f"[{i+1}] {article.get('title', 'Untitled')}\n    Source: {article.get('source', 'Unknown Source')} | Date: {str(article.get('publication_date', ''))[:10] if article.get('publication_date') else 'Unknown'}\n    URL: {article.get('uri', article.get('url', ''))}"
        for i, article in enumerate(articles)
    ])

    # Fill prompt template variables
    system_prompt, user_prompt = PromptLoader.get_prompt_template(
        prompt_data,
        {
            "topic": topic,
            "article_count": len(articles),
            "articles": analysis_summary,
            "article_references": article_references,
            "org_context": f"CRITICAL ORGANIZATIONAL CONTEXT: You are advising {org_name}, a {org_type} organization. ALL recommendations must be appropriate for their organizational type, capabilities, and sphere of influence.{org_context}\n\nIMPORTANT: Your recommendations must align with what a {org_type} organization can realistically do. Do NOT recommend actions that require governmental authority, corporate resources, or capabilities beyond this organization's scope.",
            "action_vocabulary": action_vocabulary,
            "org_name": org_name,
            "org_type": org_type,
            "framework_section": framework_section,
            "prompt_focus": prompt_template.get('focus', 'Strategic decision-making and competitive positioning'),
            "next_steps_style": prompt_template.get('next_steps_style', 'High-level strategic initiatives with clear ownership')
        }
    )

    # Combine system and user prompts
    return f"{system_prompt}\n\n{user_prompt}"



def generate_market_signals_prompt(
    topic: str,
    articles: List,
    org_context: str,
    organizational_profile: Dict = None
) -> str:
    """
    Generate specialized prompt for Market Signals tab.
    Focus on identifying signals, risks, and opportunities.
    """

    # Load prompt from JSON file
    prompt_data = PromptLoader.load_prompt("market_signals", "current")

    # Get organization-specific context
    org_type = organizational_profile.get('organization_type', 'executive') if organizational_profile else 'executive'
    org_name = organizational_profile.get('name', 'your organization') if organizational_profile else 'your organization'
    action_vocabulary = get_action_vocabulary(org_type)

    # Prepare article content with raw_markdown when available
    article_content = "\n\n".join([
        f"**Article {i+1}: {article.get('title', 'Untitled')}**\n{article.get('raw_markdown', article.get('summary', 'No content'))}"
        for i, article in enumerate(articles[:30])  # Limit to 30 for market signals
    ])

    # Calculate date range
    from datetime import datetime, timedelta
    end_date = datetime.now()
    start_date = end_date - timedelta(days=30)
    date_range = f"{start_date.strftime('%Y-%m-%d')} to {end_date.strftime('%Y-%m-%d')}"

    # Fill prompt template variables
    system_prompt, user_prompt = PromptLoader.get_prompt_template(
        prompt_data,
        {
            "topic": topic,
            "article_count": len(articles),
            "articles": article_content,
            "date_range": date_range,
            "org_context": f"CRITICAL ORGANIZATIONAL CONTEXT: You are advising {org_name}, a {org_type} organization.{org_context}",
            "action_vocabulary": action_vocabulary,
            "org_name": org_name,
            "org_type": org_type
        }
    )

    # Combine system and user prompts
    return f"{system_prompt}\n\n{user_prompt}"



def generate_impact_timeline_prompt(
    topic: str,
    articles: List,
    org_context: str,
    organizational_profile: Dict = None
) -> str:
    """
    Generate specialized prompt for Impact Timeline tab.
    Focus on timeline visualization of key impact areas.
    Uses PromptLoader to load prompt from data/prompts/impact_timeline/current.json
    """

    # Get organization-specific context
    org_type = organizational_profile.get('organization_type', 'executive') if organizational_profile else 'executive'
    org_name = organizational_profile.get('name', 'your organization') if organizational_profile else 'your organization'
    action_vocabulary = get_action_vocabulary(org_type)

    # Load prompt from JSON file
    prompt_data = PromptLoader.load_prompt("impact_timeline", "current")
    logger.info(f"Loaded Impact Timeline prompt version: {prompt_data.get('version')}")

    # Prepare analysis summary from articles
    analysis_summary = prepare_analysis_summary(articles, topic)

    # Add organizational framing before the template
    org_framing = f"""CRITICAL ORGANIZATIONAL CONTEXT: You are advising {org_name}, a {org_type} organization. ALL timeline analysis and strategic planning recommendations must be appropriate for their organizational type, capabilities, and sphere of influence.{org_context}

{action_vocabulary}

IMPORTANT: Your outputs must align with what a {org_type} organization can realistically do. Frame all strategic planning and preparation activities from the perspective of a {org_type} organization.

"""

    # Prepare variables for prompt template
    variables = {
        "topic": topic,
        "article_count": len(articles),
        "articles": analysis_summary,
        "org_context": org_framing
    }

    # Fill prompt template
    system_prompt, user_prompt = PromptLoader.get_prompt_template(
        prompt_data,
        variables
    )

    # Combine system and user prompts for the existing chat_with_tools interface
    full_prompt = f"{system_prompt}\n\n{user_prompt}"

    return full_prompt


def generate_future_horizons_prompt(
    topic: str,
    articles: List,
    org_context: str,
    organizational_profile: Dict = None
) -> str:
    """
    Generate specialized prompt for Future Horizons tab.
    Focus on Three Horizons framework showing transition from current state to future vision.
    """

    # Load prompt from JSON file
    prompt_data = PromptLoader.load_prompt("future_horizons", "current")

    analysis_summary = prepare_analysis_summary(articles, topic)

    # Get organization-specific context
    org_type = organizational_profile.get('organization_type', 'executive') if organizational_profile else 'executive'
    org_name = organizational_profile.get('name', 'your organization') if organizational_profile else 'your organization'
    action_vocabulary = get_action_vocabulary(org_type)

    # Create numbered article reference list for citations
    article_references = "\n".join([
        f"[{i+1}] {article.get('title', 'Untitled')} - {article.get('source', article.get('source_name', 'Unknown'))} - {str(article.get('publication_date', ''))[:10]}"
        for i, article in enumerate(articles[:50])  # Limit to first 50 articles
    ])

    # Fill prompt template variables
    system_prompt, user_prompt = PromptLoader.get_prompt_template(
        prompt_data,
        {
            "topic": topic,
            "article_count": len(articles),
            "articles": analysis_summary,
            "article_references": article_references,
            "org_context": f"CRITICAL ORGANIZATIONAL CONTEXT: You are advising {org_name}, a {org_type} organization. ALL scenario analysis must be framed from the perspective of a {org_type} organization and their sphere of influence.{org_context}\n\nIMPORTANT: Frame all scenarios from the perspective of a {org_type} organization. Consider how these trends affect and are shaped by {org_type} organizations.",
            "action_vocabulary": action_vocabulary,
            "org_name": org_name,
            "org_type": org_type,
            **_year_vars(),
        }
    )

    # Combine system and user prompts
    return f"{system_prompt}\n\n{user_prompt}"


def generate_intelligence_brief_prompt(
    topic: str,
    org_context: str,
    organizational_profile: Dict = None
) -> str:
    """
    Generate specialized prompt for Strategic Intelligence Oracle (SIO) tab.
    Focus on comprehensive 24-hour news scan with BBC/Wiley quality standards.
    """

    # Get organization-specific context
    org_type = organizational_profile.get('organization_type', 'executive') if organizational_profile else 'executive'
    org_name = organizational_profile.get('name', 'your organization') if organizational_profile else 'your organization'

    system_prompt = """You are a senior intelligence editor producing strategic intelligence briefs for decision-makers. Your role is to synthesize multiple event analyses into a coherent, actionable intelligence product that meets BBC/Wiley editorial standards.

## Quality Standards

- **Verification**: All factual claims must be cross-referenced against multiple credible sources
- **Attribution**: Every claim must cite its source with credibility assessment
- **Balance**: Present multiple perspectives where they exist
- **Transparency**: Clearly distinguish between confirmed facts, analysis, and speculation
- **Confidence Levels**: Assign explicit confidence ratings to all assessments"""

    user_prompt = f"""## Intelligence Brief Request

**Topic Focus:** {topic}

{org_context}

**Organization:** {org_name} ({org_type})

## Your Task

Generate a comprehensive 24-hour Strategic Intelligence Brief that:

1. **Prioritizes and Ranks Events**
   - Order events by strategic importance to {org_name}
   - Identify the 5 most critical items for executive summary
   - Group related events where connections exist
   - Separate confirmed intelligence from emerging signals

2. **Synthesizes Across Events**
   - Identify patterns across multiple events
   - Note cross-event connections and implications
   - Highlight emerging trends relevant to {org_type} organizations
   - Flag potential cascade effects

3. **Applies Quality Gates**
   - Ensure all claims are properly sourced
   - Verify confidence levels are appropriate
   - Check for balanced perspectives
   - Document any limitations

## Output Structure

### 1. Executive Summary
- Top 5 critical items in bullet form
- Overall assessment of the intelligence landscape
- Key uncertainties and watch items (2-3 paragraphs max)

### 2. Critical Events
For each critical/high importance event:
- **Headline** (clear, specific)
- **Summary** (2-3 sentences)
- **Key Facts** (bulleted, with confidence indicators)
- **Implications** (strategic significance for {org_name})
- **Sources** (with credibility notes)
- **Confidence Level** (with explanation)

### 3. Emerging Signals
- Weak signals worth monitoring
- Developing stories not yet confirmed
- Potential future developments
- Each with confidence assessment

### 4. Confidence Assessment
- Overall confidence in the brief
- Per-event confidence breakdown
- Factors affecting confidence

### 5. Methodology & Audit Trail
- Time window covered
- Articles analyzed
- AI models used
- Human review requirements

## Confidence Indicators
- 🟢 **HIGH CONFIDENCE** (0.85+): Verified by multiple credible sources
- 🟡 **MEDIUM CONFIDENCE** (0.70-0.84): Partially verified, some uncertainty
- 🔴 **LOW CONFIDENCE** (<0.70): Unverified or conflicting reports

## Importance Markers
- 🔴 **CRITICAL**: Immediate strategic impact
- 🟠 **HIGH**: Significant development
- 🟡 **MEDIUM**: Noteworthy
- ⚪ **MONITORING**: Emerging signal"""

    return f"{system_prompt}\n\n{user_prompt}"


# ============================================================================
# END TAB-SPECIFIC PROMPT FUNCTIONS
# ============================================================================

# Consistency-aware AI interface functions
async def generate_analysis_with_consistency(
    auspex_service, chat_id: int, prompt: str, model: str, 
    consistency_mode: ConsistencyMode
) -> str:
    """
    Generate AI analysis with consistency controls without modifying auspex service.
    
    This function wraps the auspex service to add consistency features while
    maintaining full backwards compatibility.
    """
    
    # Enhance prompt based on consistency mode
    enhanced_prompt = enhance_prompt_for_consistency(prompt, consistency_mode)
    
    # Collect response
    response_chunks = []
    async for chunk in auspex_service.chat_with_tools(
        chat_id=chat_id,
        message=enhanced_prompt,
        model=model,
        limit=10,
        tools_config={"search_articles": False, "get_sentiment_analysis": False}
    ):
        response_chunks.append(chunk)
    
    full_response = "".join(response_chunks)
    
    # Apply post-processing for consistency
    if consistency_mode in [ConsistencyMode.DETERMINISTIC, ConsistencyMode.LOW_VARIANCE]:
        full_response = apply_consistency_post_processing(full_response, consistency_mode)
    
    return full_response

def enhance_prompt_for_consistency(prompt: str, mode: ConsistencyMode) -> str:
    """Add consistency instructions to prompt based on mode."""
    
    consistency_instructions = {
        ConsistencyMode.DETERMINISTIC: """
CONSISTENCY REQUIREMENTS (DETERMINISTIC MODE):
- Use consistent terminology throughout analysis
- Sort trend names alphabetically when priority is equal
- Base strategic recommendations on most frequently mentioned themes
- Use standardized strength/momentum terminology (High/Medium/Low, Increasing/Steady/Decreasing)
- Generate recommendations in consistent order: most critical first
- Apply deterministic categorization patterns

""",
        ConsistencyMode.LOW_VARIANCE: """
CONSISTENCY GUIDELINES (LOW VARIANCE MODE):
- Prioritize consistent terminology and framework
- Focus on trends supported by multiple articles
- Use evidence-based trend identification
- Maintain consistent analysis structure

""",
        ConsistencyMode.BALANCED: """
ANALYSIS APPROACH (BALANCED MODE):
- Balance consistency with fresh insights
- Use structured approach while allowing creative connections
- Focus on well-supported trends with room for interpretation

""",
        ConsistencyMode.CREATIVE: ""  # No additional instructions
    }
    
    instruction = consistency_instructions.get(mode, "")
    return instruction + prompt

def apply_consistency_post_processing(response: str, mode: ConsistencyMode) -> str:
    """Apply post-processing to normalize response for consistency."""
    
    if mode not in [ConsistencyMode.DETERMINISTIC, ConsistencyMode.LOW_VARIANCE]:
        return response
    
    # Normalize common terminology
    normalizations = {
        # Trend strength variations
        r'\b(very high|extremely high)\b': 'High',
        r'\b(moderate|medium)\b': 'Medium',  
        r'\b(limited|small|minor)\b': 'Low',
        
        # Momentum variations
        r'\b(growing|rising|expanding)\b': 'Increasing',
        r'\b(stable|consistent|maintained)\b': 'Steady',
        r'\b(declining|reducing|slowing)\b': 'Decreasing',
        
        # Technology terminology
        r'\bAI/ML\b': 'AI and ML',
        r'\bmachine learning\b': 'ML',
        r'\bartificial intelligence\b': 'AI',
    }
    
    processed = response
    for pattern, replacement in normalizations.items():
        processed = re.sub(pattern, replacement, processed, flags=re.IGNORECASE)
    
    return processed

# Enhanced caching system functions
def generate_comprehensive_cache_key(
    topic: str,
    timeframe_days: int,
    model: str,
    source_quality: str,
    sample_size_mode: str,
    custom_limit: Optional[int],
    profile_id: Optional[int],
    consistency_mode: ConsistencyMode,
    persona: str,
    customer_type: str,
    tab: Optional[str] = None,
    window: Optional[str] = None,
) -> str:
    """
    Generate comprehensive cache key including ALL parameters that affect results.

    This ensures cache hits only occur when analysis parameters are truly identical.
    """

    # Include all parameters that could affect the result
    cache_params = {
        'topic': topic,
        'timeframe_days': timeframe_days,
        'model': model,
        'source_quality': source_quality,
        'sample_size_mode': sample_size_mode,
        'custom_limit': custom_limit,
        'profile_id': profile_id,
        'consistency_mode': consistency_mode.value,
        'persona': persona,
        'customer_type': customer_type,
        'tab': tab,  # Add tab parameter for separate caching per tab
        'algorithm_version': '4.0',  # Increment for tab-specific prompts
        'article_selection_method': 'deterministic_v2'
    }
    
    # A fixed date range gets its own key. Left out otherwise, so keys for
    # "N days back" runs stay what they were.
    if window:
        cache_params['window'] = window

    # Create hash from stable parameter representation
    params_string = json.dumps(cache_params, sort_keys=True, default=str)
    cache_hash = hashlib.sha256(params_string.encode()).hexdigest()[:16]
    
    return f"trend_convergence_{cache_hash}"

async def get_cached_analysis(
    cache_key: str,
    db: Database,
    max_age_hours: int = 24
) -> Optional[Dict[str, Any]]:
    """Get cached analysis if valid and recent enough."""

    try:
        # Use database facade for PostgreSQL compatibility
        result = (DatabaseQueryFacade(db, logger)).get_cached_trend_analysis(cache_key)

        if result:
            # Use column name access for dictionary-like objects
            analysis_data = json.loads(result['version_data'])
            created_at = datetime.fromisoformat(result['created_at'])
            age_hours = (datetime.now() - created_at).total_seconds() / 3600

            if age_hours <= max_age_hours:
                # Add cache metadata
                analysis_data['_cache_info'] = {
                    'cached': True,
                    'age_hours': round(age_hours, 2),
                    'cache_key': cache_key,
                    'created_at': created_at.isoformat(),
                    'last_updated': created_at.strftime('%d.%m.%Y')
                }

                logger.info(f"Cache hit: {cache_key} (age: {age_hours:.1f}h)")
                return analysis_data
            else:
                logger.info(f"Cache expired: {cache_key} (age: {age_hours:.1f}h)")

    except Exception as e:
        logger.error(f"Error retrieving cached analysis: {e}")

    return None

async def save_analysis_with_cache(
    cache_key: str,
    topic: str,
    analysis_data: Dict[str, Any],
    db: Database
):
    """Save analysis with comprehensive cache information."""

    try:
        # Ensure enhanced cache table exists
        await ensure_cache_table_v2(db)

        cache_metadata = {
            'article_count': analysis_data.get('articles_analyzed', 0),
            'total_trends': sum(
                len(timeframe.get('trends', []))
                for timeframe in analysis_data.get('strategic_recommendations', {}).values()
                if isinstance(timeframe, dict)
            ),
            'model_used': analysis_data.get('model_used'),
            'consistency_mode': analysis_data.get('consistency_mode'),
            'generation_time': analysis_data.get('generated_at')
        }

        # Use database facade for PostgreSQL compatibility
        (DatabaseQueryFacade(db, logger)).save_cached_trend_analysis(
            cache_key,
            topic,
            json.dumps(analysis_data),
            json.dumps(cache_metadata),
            datetime.now().isoformat()
        )

        logger.info(f"Cached analysis: {cache_key}")

    except Exception as e:
        logger.error(f"Failed to cache analysis: {e}")

async def ensure_cache_table_v2(db: Database):
    """Ensure the enhanced cache table exists."""

    try:
        # Use database facade for PostgreSQL compatibility
        (DatabaseQueryFacade(db, logger)).ensure_analysis_cache_table()
    except Exception as e:
        logger.error(f"Failed to ensure cache table: {e}")

#: tab → the payload key that must hold content for a saved version to count
#: as a sample of that tab (each generation run saves only the tab it produced).
_TAB_CONTENT_KEYS = {
    "consensus": "categories",
    "horizons": "scenarios",
    "strategic": "strategic_recommendations",
    "signals": "future_signals",
    "timeline": "impact_timeline",
}


@router.get("/api/trend-convergence/{topic}/previous", dependencies=[Depends(verify_session_api)])
async def load_previous_analysis(
    topic: str,
    tab: Optional[str] = Query(None, description="Return the newest saved version that has content for this tab"),
    db: Database = Depends(get_database_instance)
):
    """Load the latest previous analysis version for a topic.

    Without ``tab``: the newest saved version of any kind. With ``tab``: the
    newest version that actually carries that tab's content, so a later run of
    a different tab does not bury it."""
    try:
        content_key = _TAB_CONTENT_KEYS.get(tab or "")
        if content_key:
            rows = (DatabaseQueryFacade(db, logger)).get_recent_analysis_versions(topic)
            for row in rows or []:
                try:
                    candidate = json.loads(row[0])
                except Exception:
                    continue
                content = candidate.get(content_key)
                if content and (not isinstance(content, (list, dict)) or len(content) > 0):
                    return candidate
            raise HTTPException(status_code=404, detail=f"No previous {tab} analysis found for this topic")

        previous_analysis = await _load_latest_analysis_version(topic, db)
        if previous_analysis:
            return previous_analysis
        else:
            raise HTTPException(status_code=404, detail="No previous analysis found for this topic")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error loading previous analysis: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Internal server error: {str(e)}")

@router.get("/trend-convergence", response_class=HTMLResponse)
async def trend_convergence_page(request: Request, session: dict = Depends(verify_session)):
    """Render the React-based trend convergence analysis page with Auspex modal"""
    from fastapi.templating import Jinja2Templates

    templates = Jinja2Templates(directory="templates")
    return templates.TemplateResponse(
        "trend_convergence_react.html",
        {"request": request, "session": session}
    )

@router.get("/anticipate", response_class=HTMLResponse)
@router.get("/anticipate/{tab}", response_class=HTMLResponse)
async def anticipate_next_page(request: Request, tab: str = "", session: dict = Depends(verify_session)):
    """Anticipate rebuilt on the aunoo design system (ui-next/), for side-by-side testing.

    The page reads the tab from the path itself, so every tab id serves the same template.
    """
    return templates.TemplateResponse("anticipate_next.html", {"request": request, "session": session})

# Organizational Profile Management Endpoints

def _brand_list(raw) -> List[str]:
    """monitored_brands as a list. It is TEXT holding a JSON array, but rows
    written by hand may hold a comma-separated string."""
    if not raw:
        return []
    try:
        val = json.loads(raw)
    except (TypeError, ValueError):
        val = str(raw).split(",")
    if isinstance(val, str):
        val = val.split(",")
    return [str(b).strip() for b in val if str(b).strip()] if isinstance(val, list) else []


@router.get("/api/organizational-profiles", dependencies=[Depends(verify_session_api)])
async def get_organizational_profiles(db: Database = Depends(get_database_instance)):
    """Get all organizational profiles"""
    try:
        profiles_data = (DatabaseQueryFacade(db, logger)).get_organisational_profiles()
        profiles = []

        for profile_row in profiles_data:
            profile = {
                'id': profile_row['id'],
                'name': profile_row['name'],
                'description': profile_row['description'],
                'industry': profile_row['industry'],
                'organization_type': profile_row['organization_type'],
                'region': profile_row['region'],
                'key_concerns': json.loads(profile_row['key_concerns']) if profile_row['key_concerns'] else [],
                'strategic_priorities': json.loads(profile_row['strategic_priorities']) if profile_row['strategic_priorities'] else [],
                'risk_tolerance': profile_row['risk_tolerance'],
                'innovation_appetite': profile_row['innovation_appetite'],
                'decision_making_style': profile_row['decision_making_style'],
                'stakeholder_focus': json.loads(profile_row['stakeholder_focus']) if profile_row['stakeholder_focus'] else [],
                'competitive_landscape': json.loads(profile_row['competitive_landscape']) if profile_row['competitive_landscape'] else [],
                'regulatory_environment': json.loads(profile_row['regulatory_environment']) if profile_row['regulatory_environment'] else [],
                'custom_context': profile_row['custom_context'],
                # Read so an editor can show and keep them; the PUT writes the
                # whole profile, so a missing list would clear the brands
                'monitored_brands': _brand_list(profile_row.get('monitored_brands')),
                'is_default': bool(profile_row['is_default']),
                'created_at': profile_row['created_at'],
                'updated_at': profile_row['updated_at']
            }
            profiles.append(profile)

        return {"success": True, "profiles": profiles}

    except Exception as e:
        logger.error(f"Error fetching organizational profiles: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch profiles: {str(e)}")

@router.post("/api/organizational-profiles", dependencies=[Depends(verify_session_api)])
async def create_organizational_profile(
    profile_data: ProfileCreateRequest,
    db: Database = Depends(get_database_instance)
):
    """Create a new organizational profile"""
    try:
        # Check if profile name already exists
        existing = (DatabaseQueryFacade(db, logger)).get_organisational_profile_by_name(profile_data.name)
        
        if existing:
            raise HTTPException(status_code=409, detail="Profile with this name already exists")
        
        # Insert new profile
        profile_id = (DatabaseQueryFacade(db, logger)).create_organisational_profile((
            profile_data.name,
            profile_data.description,
            profile_data.industry,
            profile_data.organization_type,
            profile_data.region,
            json.dumps(profile_data.key_concerns),
            json.dumps(profile_data.strategic_priorities),
            profile_data.risk_tolerance,
            profile_data.innovation_appetite,
            profile_data.decision_making_style,
            json.dumps(profile_data.stakeholder_focus),
            json.dumps(profile_data.competitive_landscape),
            json.dumps(profile_data.regulatory_environment),
            profile_data.custom_context,
            json.dumps(profile_data.monitored_brands) if profile_data.monitored_brands else None
        ))
        
        return {"success": True, "profile_id": profile_id, "message": "Profile created successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error creating organizational profile: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to create profile: {str(e)}")

@router.put("/api/organizational-profiles/{profile_id}", dependencies=[Depends(verify_session_api)])
async def update_organizational_profile(
    profile_id: int,
    profile_data: ProfileCreateRequest,
    db: Database = Depends(get_database_instance)
):
    """Update an existing organizational profile"""
    try:
        # Check if profile exists
        existing = (DatabaseQueryFacade(db, logger)).get_organisational_profile_by_id(profile_id)
        
        if not existing:
            raise HTTPException(status_code=404, detail="Profile not found")
        
        # Check if new name conflicts with existing profiles (excluding current)
        name_conflict = (DatabaseQueryFacade(db, logger)).check_organisational_profile_name_conflict(profile_data.name, profile_id)
        
        if name_conflict:
            raise HTTPException(status_code=409, detail="Profile with this name already exists")
        
        # Update profile
        (DatabaseQueryFacade(db, logger)).update_organisational_profile((
            profile_data.name,
            profile_data.description,
            profile_data.industry,
            profile_data.organization_type,
            profile_data.region,
            json.dumps(profile_data.key_concerns),
            json.dumps(profile_data.strategic_priorities),
            profile_data.risk_tolerance,
            profile_data.innovation_appetite,
            profile_data.decision_making_style,
            json.dumps(profile_data.stakeholder_focus),
            json.dumps(profile_data.competitive_landscape),
            json.dumps(profile_data.regulatory_environment),
            profile_data.custom_context,
            json.dumps(profile_data.monitored_brands) if profile_data.monitored_brands else None,
            profile_id
        ))
        
        return {"success": True, "message": "Profile updated successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error updating organizational profile: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to update profile: {str(e)}")

@router.delete("/api/organizational-profiles/{profile_id}", dependencies=[Depends(verify_session_api)])
async def delete_organizational_profile(
    profile_id: int,
    db: Database = Depends(get_database_instance)
):
    """Delete an organizational profile"""
    try:
        # Check if profile exists and is not default
        profile = (DatabaseQueryFacade(db, logger)).check_if_profile_exists_and_is_not_default(profile_id)
        
        if not profile:
            raise HTTPException(status_code=404, detail="Profile not found")
            
        if profile[0]:  # is_default
            raise HTTPException(status_code=400, detail="Cannot delete default profiles")
        
        # Delete profile
        (DatabaseQueryFacade(db, logger)).delete_organisational_profile(profile_id)
        
        return {"success": True, "message": "Profile deleted successfully"}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error deleting organizational profile: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to delete profile: {str(e)}")

@router.get("/api/organizational-profiles/{profile_id}", dependencies=[Depends(verify_session_api)])
async def get_organizational_profile(
    profile_id: int,
    db: Database = Depends(get_database_instance)
):
    """Get a specific organizational profile"""
    try:
        profile_row = (DatabaseQueryFacade(db, logger)).get_organizational_profile_for_ui(profile_id)
        
        if not profile_row:
            raise HTTPException(status_code=404, detail="Profile not found")
        
        profile = {
            'id': profile_row[0],
            'name': profile_row[1],
            'description': profile_row[2],
            'industry': profile_row[3],
            'organization_type': profile_row[4],
            'region': profile_row[5],
            'key_concerns': json.loads(profile_row[6]) if profile_row[6] else [],
            'strategic_priorities': json.loads(profile_row[7]) if profile_row[7] else [],
            'risk_tolerance': profile_row[8],
            'innovation_appetite': profile_row[9],
            'decision_making_style': profile_row[10],
            'stakeholder_focus': json.loads(profile_row[11]) if profile_row[11] else [],
            'competitive_landscape': json.loads(profile_row[12]) if profile_row[12] else [],
            'regulatory_environment': json.loads(profile_row[13]) if profile_row[13] else [],
            'custom_context': profile_row[14],
            'is_default': bool(profile_row[15]),
            'created_at': profile_row[16],
            'updated_at': profile_row[17]
        }
        
        return {"success": True, "profile": profile}
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error fetching organizational profile: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to fetch profile: {str(e)}")


@router.get("/api/trend-convergence/consensus/{analysis_id}/raw")
async def get_consensus_analysis_raw(
    analysis_id: str,
    session=Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """Retrieve a stored consensus analysis by ID with article list."""
    try:
        facade = DatabaseQueryFacade(db, logger)
        analysis_data = facade.get_consensus_analysis(analysis_id)

        if not analysis_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Analysis not found: {analysis_id}"
            )

        return {
            "success": True,
            "analysis_id": analysis_id,
            "topic": analysis_data.get('topic'),
            "created_at": analysis_data.get('created_at').isoformat() if analysis_data.get('created_at') else None,
            "total_articles_analyzed": analysis_data.get('total_articles_analyzed'),
            "analysis_duration_seconds": analysis_data.get('analysis_duration_seconds'),
            "raw_output": analysis_data.get('raw_output'),
            "article_list": analysis_data.get('article_list')
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving consensus analysis {analysis_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve analysis: {str(e)}"
        )


@router.get("/api/trend-convergence/timeline/{analysis_id}/raw")
async def get_impact_timeline_raw(
    analysis_id: str,
    session=Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """Retrieve a stored impact timeline analysis by ID."""
    try:
        facade = DatabaseQueryFacade(db, logger)
        analysis_data = facade.get_impact_timeline_analysis(analysis_id)

        if not analysis_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Analysis not found: {analysis_id}"
            )

        return {
            "success": True,
            "analysis_id": analysis_id,
            "topic": analysis_data.get('topic'),
            "model_used": analysis_data.get('model_used'),
            "created_at": analysis_data.get('created_at').isoformat() if analysis_data.get('created_at') else None,
            "total_articles_analyzed": analysis_data.get('total_articles_analyzed'),
            "analysis_duration_seconds": analysis_data.get('analysis_duration_seconds'),
            "raw_output": analysis_data.get('raw_output')
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving impact timeline analysis {analysis_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve analysis: {str(e)}"
        )


@router.get("/api/trend-convergence/strategic/{analysis_id}/raw")
async def get_strategic_recommendations_raw(
    analysis_id: str,
    session=Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """Retrieve a stored strategic recommendations analysis by ID."""
    try:
        facade = DatabaseQueryFacade(db, logger)
        analysis_data = facade.get_strategic_recommendations_analysis(analysis_id)

        if not analysis_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Analysis not found: {analysis_id}"
            )

        return {
            "success": True,
            "analysis_id": analysis_id,
            "topic": analysis_data.get('topic'),
            "model_used": analysis_data.get('model_used'),
            "created_at": analysis_data.get('created_at').isoformat() if analysis_data.get('created_at') else None,
            "total_articles_analyzed": analysis_data.get('total_articles_analyzed'),
            "analysis_duration_seconds": analysis_data.get('analysis_duration_seconds'),
            "raw_output": analysis_data.get('raw_output')
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving strategic recommendations analysis {analysis_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve analysis: {str(e)}"
        )


@router.get("/api/trend-convergence/horizons/{analysis_id}/raw")
async def get_future_horizons_raw(
    analysis_id: str,
    session=Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """Retrieve a stored future horizons analysis by ID."""
    try:
        facade = DatabaseQueryFacade(db, logger)
        analysis_data = facade.get_future_horizons_analysis(analysis_id)

        if not analysis_data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Analysis not found: {analysis_id}"
            )

        return {
            "success": True,
            "analysis_id": analysis_id,
            "topic": analysis_data.get('topic'),
            "model_used": analysis_data.get('model_used'),
            "created_at": analysis_data.get('created_at').isoformat() if analysis_data.get('created_at') else None,
            "total_articles_analyzed": analysis_data.get('total_articles_analyzed'),
            "analysis_duration_seconds": analysis_data.get('analysis_duration_seconds'),
            "raw_output": analysis_data.get('raw_output')
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error retrieving future horizons analysis {analysis_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve analysis: {str(e)}"
        )


# ============================================================================
# Reference Article Retrieval Endpoints
# ============================================================================

@router.get("/api/trend-convergence/consensus/{analysis_id}/articles")
async def get_consensus_articles(
    analysis_id: str,
    topic: str = Query(..., description="Topic name for filtering"),
    session: dict = Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """Retrieve reference articles for a consensus analysis run"""
    try:
        facade = DatabaseQueryFacade(db, logger)
        articles = facade.get_consensus_reference_articles(analysis_id, topic)
        return {"articles": articles, "count": len(articles)}
    except Exception as e:
        logger.error(f"Error retrieving consensus reference articles for {analysis_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve articles: {str(e)}"
        )


@router.get("/api/trend-convergence/strategic/{analysis_id}/articles")
async def get_strategic_articles(
    analysis_id: str,
    topic: str = Query(..., description="Topic name for filtering"),
    session: dict = Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """Retrieve reference articles for a strategic recommendations run"""
    try:
        facade = DatabaseQueryFacade(db, logger)
        articles = facade.get_strategic_recommendation_articles(analysis_id, topic)
        logger.info(f"Retrieved {len(articles)} articles for strategic {analysis_id}, topic={topic}")
        if articles:
            logger.info(f"First article sample: {articles[0]}")
        return {"articles": articles, "count": len(articles)}
    except Exception as e:
        logger.error(f"Error retrieving strategic recommendation articles for {analysis_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve articles: {str(e)}"
        )


@router.get("/api/trend-convergence/market-signals/{analysis_id}/articles")
async def get_market_signal_articles(
    analysis_id: str,
    topic: str = Query(..., description="Topic name for filtering"),
    session: dict = Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """Retrieve reference articles for a market signals analysis run"""
    try:
        facade = DatabaseQueryFacade(db, logger)
        articles = facade.get_market_signal_articles(analysis_id, topic)
        logger.info(f"Retrieved {len(articles)} articles for market signals {analysis_id}, topic={topic}")
        if articles:
            logger.info(f"First article sample: {articles[0]}")
        return {"articles": articles, "count": len(articles)}
    except Exception as e:
        logger.error(f"Error retrieving market signal articles for {analysis_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve articles: {str(e)}"
        )


@router.get("/api/trend-convergence/timeline/{analysis_id}/articles")
async def get_timeline_articles(
    analysis_id: str,
    topic: str = Query(..., description="Topic name for filtering"),
    session: dict = Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """Retrieve reference articles for an impact timeline analysis run"""
    try:
        facade = DatabaseQueryFacade(db, logger)
        articles = facade.get_impact_timeline_articles(analysis_id, topic)
        return {"articles": articles, "count": len(articles)}
    except Exception as e:
        logger.error(f"Error retrieving impact timeline articles for {analysis_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve articles: {str(e)}"
        )


@router.get("/api/trend-convergence/horizons/{analysis_id}/articles")
async def get_horizon_articles(
    analysis_id: str,
    topic: str = Query(..., description="Topic name for filtering"),
    session: dict = Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """Retrieve reference articles for a future horizons analysis run"""
    try:
        facade = DatabaseQueryFacade(db, logger)
        articles = facade.get_future_horizon_articles(analysis_id, topic)
        return {"articles": articles, "count": len(articles)}
    except Exception as e:
        logger.error(f"Error retrieving future horizon articles for {analysis_id}: {e}")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to retrieve articles: {str(e)}"
        )

@router.get("/api/trend-convergence/prompt-preview/{tab_name}")
async def get_prompt_preview(
    tab_name: str,
    topic: str = Query(..., description="Topic for analysis"),
    profile_id: Optional[int] = Query(None, description="Organizational profile ID"),
    session=Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """
    Get a preview of the prompt that will be sent to the LLM for a specific tab.
    This shows the prompt structure without actual article data.
    """
    try:
        # Get organizational profile if provided
        organizational_profile = None
        if profile_id:
            facade = DatabaseQueryFacade(db, logger)
            profile_row = facade.get_organizational_profile_for_ui(profile_id)

            if profile_row:
                # Helper function to safely parse JSON fields
                def safe_json_parse(field_value):
                    if not field_value:
                        return []
                    if isinstance(field_value, str):
                        try:
                            return json.loads(field_value)
                        except json.JSONDecodeError:
                            logger.error(f"Failed to parse JSON: {field_value}")
                            return []
                    return field_value

                organizational_profile = {
                    'id': profile_row['id'],
                    'name': profile_row['name'],
                    'description': profile_row['description'],
                    'industry': profile_row['industry'],
                    'organization_type': profile_row['organization_type'],
                    'region': profile_row['region'],
                    'key_concerns': safe_json_parse(profile_row['key_concerns']),
                    'strategic_priorities': safe_json_parse(profile_row['strategic_priorities']),
                    'risk_tolerance': profile_row['risk_tolerance'],
                    'innovation_appetite': profile_row['innovation_appetite'],
                    'decision_making_style': profile_row['decision_making_style'],
                    'stakeholder_focus': safe_json_parse(profile_row['stakeholder_focus']),
                    'competitive_landscape': safe_json_parse(profile_row['competitive_landscape']),
                    'regulatory_environment': safe_json_parse(profile_row['regulatory_environment']),
                    'custom_context': profile_row['custom_context']
                }

        # Build org context string
        org_context = ""
        if organizational_profile:
            org_context = f"""
ORGANIZATIONAL CONTEXT:
- Organization: {organizational_profile['name']}
- Type: {organizational_profile['organization_type']}
- Industry: {organizational_profile['industry']}
- Region: {organizational_profile['region']}
- Key Concerns: {', '.join(organizational_profile['key_concerns'])}
- Strategic Priorities: {', '.join(organizational_profile['strategic_priorities'])}
- Risk Tolerance: {organizational_profile['risk_tolerance']}
- Innovation Appetite: {organizational_profile['innovation_appetite']}
- Decision Making Style: {organizational_profile['decision_making_style']}
- Key Stakeholders: {', '.join(organizational_profile['stakeholder_focus'])}
- Competitive Landscape: {', '.join(organizational_profile['competitive_landscape'])}
- Regulatory Environment: {', '.join(organizational_profile['regulatory_environment'])}
- Additional Context: {organizational_profile['custom_context']}
"""

        # Get enhanced prompt template config (for metadata)
        prompt_template_config = get_enhanced_prompt_template(organizational_profile=organizational_profile)

        # Load the actual prompt template JSON (with system_prompt and user_prompt)
        prompt_template = None
        try:
            # Map tab name to prompt type
            prompt_type_mapping = {
                "consensus": "consensus_analysis",
                "consensus-analysis": "consensus_analysis",
                "strategic": "strategic_recommendations",
                "strategic-recommendations": "strategic_recommendations",
                "signals": "market_signals",
                "market-signals": "market_signals",
                "timeline": "impact_timeline",
                "impact-timeline": "impact_timeline",
                "horizons": "future_horizons",
                "future-horizons": "future_horizons",
                "intelligence-brief": "intelligence_brief"
            }
            prompt_type = prompt_type_mapping.get(tab_name, "strategic_recommendations")
            prompt_template = prompt_manager.get_version(prompt_type, "current")
        except Exception as e:
            logger.warning(f"Could not load prompt template for {tab_name}: {str(e)}")

        # Create placeholder articles with COMPLETE structure matching database schema
        placeholder_articles = [{
            # Core fields
            'title': '[Article titles will be inserted here]',
            'summary': '[Article summaries will be inserted here]',
            'uri': 'https://example.com/placeholder',
            'publication_date': '2024-01-01',
            'raw_markdown': '[Full article content when available]',

            # Analysis fields
            'sentiment': 'Neutral',
            'category': 'Technology',
            'future_signal': 'emerging',
            'driver_type': 'technological',
            'time_to_impact': 'medium-term',

            # Source fields (multiple aliases for compatibility)
            'news_source': 'Example News',
            'source': 'Example News',
            'source_name': 'Example News',

            # Quality fields (may be None in real data)
            'factual_reporting': 'High',
            'mbfc_credibility_rating': 'High',
            'quality_score': 0.8,

            # Compatibility aliases
            'url': 'https://example.com/placeholder',
            'content': '[Article content]'
        }]

        # Map frontend tab names to backend function names
        tab_mapping = {
            "consensus": "consensus-analysis",
            "consensus-analysis": "consensus-analysis",
            "strategic": "strategic-recommendations",
            "strategic-recommendations": "strategic-recommendations",
            "signals": "market-signals",
            "market-signals": "market-signals",
            "timeline": "impact-timeline",
            "impact-timeline": "impact-timeline",
            "horizons": "future-horizons",
            "future-horizons": "future-horizons",
            "intelligence-brief": "intelligence-brief"
        }

        normalized_tab = tab_mapping.get(tab_name, tab_name)

        # Generate the appropriate prompt based on tab name
        if normalized_tab == "consensus-analysis":
            prompt = generate_consensus_analysis_prompt(
                topic=topic,
                articles=placeholder_articles,
                org_context=org_context,
                prompt_template=prompt_template_config,
                organizational_profile=organizational_profile
            )
        elif normalized_tab == "strategic-recommendations":
            prompt = generate_strategic_recommendations_prompt(
                topic=topic,
                articles=placeholder_articles,
                org_context=org_context,
                prompt_template=prompt_template_config,
                organizational_profile=organizational_profile
            )
        elif normalized_tab == "market-signals":
            prompt = generate_market_signals_prompt(
                topic=topic,
                articles=placeholder_articles,
                org_context=org_context,
                organizational_profile=organizational_profile
            )
        elif normalized_tab == "impact-timeline":
            prompt = generate_impact_timeline_prompt(
                topic=topic,
                articles=placeholder_articles,
                org_context=org_context,
                organizational_profile=organizational_profile
            )
        elif normalized_tab == "future-horizons":
            prompt = generate_future_horizons_prompt(
                topic=topic,
                articles=placeholder_articles,
                org_context=org_context,
                organizational_profile=organizational_profile
            )
        elif normalized_tab == "intelligence-brief":
            prompt = generate_intelligence_brief_prompt(
                topic=topic,
                org_context=org_context,
                organizational_profile=organizational_profile
            )
        else:
            raise HTTPException(status_code=400, detail=f"Unknown tab name: {tab_name} (normalized: {normalized_tab})")

        # Also return the template (user_prompt from JSON)
        template_user_prompt = ""
        template_system_prompt = ""
        template_output_format = ""
        expected_output_schema = None
        variables = {}
        if prompt_template:
            template_system_prompt = prompt_template.get('system_prompt', '')
            full_user_prompt = prompt_template.get('user_prompt', '')

            # Split user_prompt into editable instructions and fixed output format
            # Look for "REQUIRED OUTPUT FORMAT:" marker
            if "REQUIRED OUTPUT FORMAT:" in full_user_prompt:
                parts = full_user_prompt.split("REQUIRED OUTPUT FORMAT:", 1)
                template_user_prompt = parts[0].rstrip()  # Editable instructions
                template_output_format = "REQUIRED OUTPUT FORMAT:" + parts[1]  # Fixed output format
            else:
                template_user_prompt = full_user_prompt
                template_output_format = ""

            expected_output_schema = prompt_template.get('expected_output_schema')
            variables = prompt_template.get('variables', {})
        elif normalized_tab == "intelligence-brief":
            # For intelligence-brief, extract template from the hardcoded prompt
            # The prompt is formatted as "system_prompt\n\nuser_prompt"
            if "\n\n" in prompt:
                parts = prompt.split("\n\n", 1)
                # Find where the system prompt ends (after "## Quality Standards" section)
                system_end_marker = "- **Confidence Levels**: Assign explicit confidence ratings to all assessments"
                if system_end_marker in prompt:
                    system_end_idx = prompt.index(system_end_marker) + len(system_end_marker)
                    template_system_prompt = prompt[:system_end_idx].strip()
                    template_user_prompt = prompt[system_end_idx:].strip()
                else:
                    template_system_prompt = parts[0]
                    template_user_prompt = parts[1] if len(parts) > 1 else ""
            else:
                template_user_prompt = prompt

            # Extract output format section
            if "## Output Structure" in template_user_prompt:
                instruction_end = template_user_prompt.index("## Output Structure")
                template_output_format = template_user_prompt[instruction_end:]
                template_user_prompt = template_user_prompt[:instruction_end].strip()

            variables = {
                "topic": topic,
                "org_name": organizational_profile.get('name', 'your organization') if organizational_profile else 'your organization',
                "org_type": organizational_profile.get('organization_type', 'executive') if organizational_profile else 'executive'
            }

        return {
            "success": True,
            "prompt": prompt,  # Fully rendered prompt (for preview)
            "template": {
                "system_prompt": template_system_prompt,
                "user_prompt": template_user_prompt,  # Instructions only (without output format)
                "output_format": template_output_format,  # Fixed output format section
                "expected_output_schema": expected_output_schema,
                "variables": variables
            },
            "info": {
                "tab": tab_name,
                "topic": topic,
                "organizational_profile": organizational_profile['name'] if organizational_profile else "Generic Enterprise"
            }
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error generating prompt preview: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to generate prompt preview: {str(e)}")


# Initialize prompt manager for Tune feature
prompt_manager = PromptManager()


class TunePromptData(BaseModel):
    system_prompt: str
    user_prompt: str


@router.post("/api/trend-convergence/prompts/{tab_name}")
async def save_tune_prompt(
    tab_name: str,
    prompt_data: TunePromptData,
    session=Depends(verify_session)
):
    """
    Save a custom prompt from the Tune modal.
    Creates a versioned copy + updates current.json.
    """
    try:
        # Map frontend tab names to backend feature names
        tab_mapping = {
            "consensus": "consensus_analysis",
            "strategic": "strategic_recommendations",
            "signals": "market_signals",
            "timeline": "impact_timeline",
            "horizons": "future_horizons"
        }

        feature_name = tab_mapping.get(tab_name)
        if not feature_name:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown tab name: {tab_name}. Valid options: {list(tab_mapping.keys())}"
            )

        logger.info(f"Saving custom prompt for {feature_name} (tab: {tab_name})")

        # Load existing template to get the output format section
        try:
            existing_template = prompt_manager.get_version(feature_name, "current")
            existing_full_prompt = existing_template.get('user_prompt', '')

            # Extract the output format section (everything from "REQUIRED OUTPUT FORMAT:" onwards)
            output_format_section = ""
            if "REQUIRED OUTPUT FORMAT:" in existing_full_prompt:
                parts = existing_full_prompt.split("REQUIRED OUTPUT FORMAT:", 1)
                output_format_section = "\n\nREQUIRED OUTPUT FORMAT:" + parts[1]
        except Exception as e:
            logger.warning(f"Could not load existing output format: {str(e)}")
            output_format_section = ""

        # Reconstruct the full user_prompt: user's editable instructions + fixed output format
        full_user_prompt = prompt_data.user_prompt
        if output_format_section:
            full_user_prompt = prompt_data.user_prompt.rstrip() + output_format_section

        # Use PromptManager to save version + update current.json
        version_info = prompt_manager.save_version(
            feature_name,
            prompt_data.system_prompt,
            full_user_prompt  # Save with output format appended
        )

        return {
            "success": True,
            "message": f"Prompt saved successfully as version {version_info['version']}",
            "version": version_info
        }

    except PromptManagerError as e:
        logger.error(f"Failed to save prompt: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error saving prompt: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to save prompt: {str(e)}")


@router.post("/api/trend-convergence/prompts/{tab_name}/restore-default")
async def restore_default_tune_prompt(
    tab_name: str,
    session=Depends(verify_session)
):
    """
    Restore prompt to bundled default.
    Reloads from the checked-in current.json template.
    """
    try:
        # Map frontend tab names to backend feature names
        tab_mapping = {
            "consensus": "consensus_analysis",
            "strategic": "strategic_recommendations",
            "signals": "market_signals",
            "timeline": "impact_timeline",
            "horizons": "future_horizons"
        }

        feature_name = tab_mapping.get(tab_name)
        if not feature_name:
            raise HTTPException(
                status_code=400,
                detail=f"Unknown tab name: {tab_name}. Valid options: {list(tab_mapping.keys())}"
            )

        logger.info(f"Restoring default prompt for {feature_name} (tab: {tab_name})")

        # Use PromptManager to restore to bundled default
        version_info = prompt_manager.restore_to_default(feature_name)

        return {
            "success": True,
            "message": f"Prompt restored to default (version {version_info['version']})",
            "version": version_info
        }

    except PromptManagerError as e:
        logger.error(f"Failed to restore prompt: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))
    except Exception as e:
        logger.error(f"Unexpected error restoring prompt: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to restore prompt: {str(e)}")


# ============================================================================
# Future Horizons Executive Summary Endpoints
# ============================================================================

class HorizonsExecutiveSummaryRequest(BaseModel):
    """Request model for generating executive summary from horizons scenarios"""
    scenarios: List[Dict[str, Any]]
    topic: str
    model: str = default_model("standard")
    profile_id: Optional[int] = None


@router.post("/api/trend-convergence/horizons/{analysis_id}/executive-summary")
async def generate_horizons_executive_summary(
    analysis_id: str,
    request: HorizonsExecutiveSummaryRequest,
    session: dict = Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """
    Generate horizon-anchored executive summary from Future Horizons scenarios.

    Each summary is explicitly tied to a horizon position (H1/H2/H3),
    with counter-signals from other horizons and decision forks framed
    as horizon transitions.
    """
    try:
        logger.info(f"Generating executive summary for horizons analysis {analysis_id}, topic: {request.topic}")

        # Validate scenarios
        if not request.scenarios:
            raise HTTPException(
                status_code=400,
                detail="No scenarios provided. Please generate Future Horizons analysis first."
            )

        # Load the executive summary prompt
        prompt_data = PromptLoader.load_prompt("future_horizons", "executive_summary")

        # Prepare scenarios JSON
        scenarios_json = json.dumps(request.scenarios, indent=2)

        # Get organizational profile if profile_id provided, else the tenant's default
        organizational_profile = "No specific organizational context provided."
        if True:
            facade = DatabaseQueryFacade(db, logger)
            if request.profile_id:
                profile = facade.get_organisational_profile(request.profile_id)
            else:
                profile = facade.get_default_organisational_profile()
                if profile:
                    logger.info(f"Executive summary: no profile_id given; using default profile {profile['id']} ({profile['name']})")
            if profile:
                profile_parts = []
                if profile.get('name'):
                    profile_parts.append(f"Organization: {profile['name']}")
                if profile.get('industry'):
                    profile_parts.append(f"Industry: {profile['industry']}")
                if profile.get('organization_type'):
                    profile_parts.append(f"Organization Type: {profile['organization_type']}")
                if profile.get('region'):
                    profile_parts.append(f"Region: {profile['region']}")
                if profile.get('key_concerns'):
                    profile_parts.append(f"Key Concerns: {profile['key_concerns']}")
                if profile.get('strategic_priorities'):
                    profile_parts.append(f"Strategic Priorities: {profile['strategic_priorities']}")
                if profile.get('competitive_landscape'):
                    profile_parts.append(f"Competitive Landscape: {profile['competitive_landscape']}")
                if profile.get('regulatory_environment'):
                    profile_parts.append(f"Regulatory Environment: {profile['regulatory_environment']}")
                if profile.get('custom_context'):
                    profile_parts.append(f"Additional Context: {profile['custom_context']}")
                organizational_profile = "\n".join(profile_parts)

        # Fill prompt template variables
        system_prompt, user_prompt = PromptLoader.get_prompt_template(
            prompt_data,
            {
                "topic": request.topic,
                "scenarios_json": scenarios_json,
                # Anchors decision forks / action windows to today, so the
                # model can't name a deadline that already passed.
                "today": datetime.now().date().isoformat(),
                "organizational_profile": organizational_profile
            }
        )

        full_prompt = f"{system_prompt}\n\n{user_prompt}"

        # Get Auspex service for AI generation
        auspex = get_auspex_service()

        # Create a temporary chat session
        user_from_session = session.get('user')
        user_id = None
        if user_from_session and not isinstance(user_from_session, dict):
            user_id = user_from_session

        chat_id = await auspex.create_chat_session(
            topic=request.topic,
            user_id=user_id,
            title=f"Executive Summary: {request.topic}"
        )

        try:
            # Generate the executive summary
            response_chunks = []
            async for chunk in auspex.chat_with_tools(
                chat_id=chat_id,
                message=full_prompt,
                model=request.model,
                limit=10,
                tools_config={"search_articles": False, "get_sentiment_analysis": False}
            ):
                response_chunks.append(chunk)

            full_response = "".join(response_chunks)

            # Parse JSON from response
            json_match = re.search(r'```json\s*(\{.*?\})\s*```', full_response, re.DOTALL)
            if json_match:
                summary_data = json.loads(json_match.group(1))
            else:
                # Try to find JSON without code blocks
                json_start = full_response.find('{')
                json_end = full_response.rfind('}') + 1
                if json_start >= 0 and json_end > json_start:
                    summary_data = json.loads(full_response[json_start:json_end])
                else:
                    raise HTTPException(
                        status_code=500,
                        detail="No valid JSON found in AI response"
                    )

            # Add metadata
            summary_data['generated_at'] = datetime.now().isoformat()
            summary_data['topic'] = request.topic
            summary_data['analysis_id'] = analysis_id

            # Cache the executive summary in the database
            facade = DatabaseQueryFacade(db, logger)
            facade.save_horizons_executive_summary(
                analysis_id=analysis_id,
                topic=request.topic,
                summary_data=summary_data
            )

            return {
                "success": True,
                "analysis_id": analysis_id,
                "executive_summary": summary_data
            }

        finally:
            # Clean up the temporary chat session
            auspex.delete_chat_session(chat_id)

    except HTTPException:
        raise
    except json.JSONDecodeError as e:
        logger.error(f"JSON decode error: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to parse AI response as JSON: {str(e)}"
        )
    except Exception as e:
        logger.error(f"Error generating executive summary: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to generate executive summary: {str(e)}"
        )


@router.get("/api/trend-convergence/horizons/{analysis_id}/executive-summary")
async def get_horizons_executive_summary(
    analysis_id: str,
    session: dict = Depends(verify_session),
    db: Database = Depends(get_database_instance)
):
    """
    Retrieve a cached executive summary for a Future Horizons analysis.
    Returns null if no summary has been generated yet.
    """
    try:
        facade = DatabaseQueryFacade(db, logger)
        summary_data = facade.get_horizons_executive_summary(analysis_id)

        if not summary_data:
            return {
                "success": True,
                "analysis_id": analysis_id,
                "executive_summary": None,
                "message": "No executive summary found. Generate one first."
            }

        return {
            "success": True,
            "analysis_id": analysis_id,
            "executive_summary": summary_data
        }

    except Exception as e:
        logger.error(f"Error retrieving executive summary for {analysis_id}: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail=f"Failed to retrieve executive summary: {str(e)}"
        )


# ── Interactive HTML downloads for the Future Horizons + Consensus tabs ─

@router.get("/api/trend-convergence/horizons/{analysis_id}/download.html", dependencies=[Depends(verify_session_api)])
async def download_horizons_html(
    analysis_id: str,
    db: Database = Depends(get_database_instance),
):
    """Render a Future Horizons analysis as a standalone interactive HTML
    document — scenarios + Executive Summary cards (the React tab's
    `ExecutiveSummaryCard` content).

    Reads from ``future_horizons_runs`` (scenarios) + the cached
    executive-summary row keyed ``horizons_exec_summary_{analysis_id}``.
    The cards are rendered if present; otherwise the section is omitted.
    """
    from fastapi.responses import Response
    from app.services.horizons_html import build_horizons_html

    facade = DatabaseQueryFacade(db, logger)
    run = facade.get_future_horizons_analysis(analysis_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Forecast run {analysis_id} not found")

    raw = run.get("raw_output") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    if isinstance(raw, str):  # double-encoded edge case
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    scenarios = (raw or {}).get("scenarios") or []
    topic = (run.get("topic") or raw.get("topic") or "—")

    summary_payload = facade.get_horizons_executive_summary(analysis_id) or {}
    summaries = summary_payload.get("summaries") or []

    generated_at = run.get("created_at") or raw.get("generated_at")
    if hasattr(generated_at, "isoformat"):
        generated_at = generated_at.isoformat()
    model_used = run.get("model_used") or raw.get("model_used")

    # Numbered article references — resolve the corpus the LLM was given
    # so the [1], [2] citation markers in scenario descriptions actually
    # link to a real source.
    articles: list = []
    try:
        from sqlalchemy import text as sa_text
        sql = sa_text("""
            SELECT a.uri, a.title, a.news_source, a.publication_date
            FROM future_horizon_articles fha
            JOIN articles a ON a.uri = fha.article_uri
            WHERE fha.horizon_id = :run_id
            ORDER BY fha.id ASC
        """)
        rows = facade._execute_with_rollback(sql, {"run_id": analysis_id}).fetchall()
        for r in rows:
            d = dict(r._mapping) if hasattr(r, "_mapping") else dict(r)
            if (d.get("title") or "").strip():
                articles.append({
                    "title":  d.get("title"),
                    "url":    d.get("uri"),
                    "source": d.get("news_source"),
                    "date":   (d.get("publication_date") or "")[:10],
                })
    except Exception as e:
        logger.warning("horizons HTML: article refs lookup failed for %s: %s",
                       analysis_id, e)

    # Fallback: older runs (and Topic-Reports reruns made before the fha
    # write was added) carry no future_horizon_articles rows. Reconstruct
    # the same numbered list the prompt builder used so [N] still resolves
    # — same SELECT / ORDER BY as ``_rerun_future_horizons_for_topic`` and
    # the canonical Future Horizons prompt builder. Best-effort: if the
    # article corpus has shifted since the run, the numbering may drift.
    if not articles:
        try:
            from app.routes.trend_convergence_routes import calculate_optimal_sample_size
            sample_size = calculate_optimal_sample_size(
                model_used or default_model("standard"), sample_size_mode="auto"
            )
            from sqlalchemy import text as sa_text
            sql = sa_text(f"""
                SELECT uri, title, news_source, publication_date
                FROM articles
                WHERE topic = :topic
                  AND analyzed = TRUE
                  AND topic_alignment_score IS NOT NULL
                  AND topic_alignment_score > 0.7
                ORDER BY topic_alignment_score DESC, publication_date DESC NULLS LAST
                LIMIT {int(sample_size)}
            """)
            rows = facade._execute_with_rollback(sql, {"topic": topic}).fetchall()
            for r in rows:
                d = dict(r._mapping) if hasattr(r, "_mapping") else dict(r)
                if (d.get("title") or "").strip():
                    articles.append({
                        "title":  d.get("title"),
                        "url":    d.get("uri"),
                        "source": d.get("news_source"),
                        "date":   (d.get("publication_date") or "")[:10],
                    })
            if articles:
                logger.info("horizons HTML: rebuilt %d-article ref list for %s from "
                            "on-topic SELECT (no fha rows persisted)",
                            len(articles), analysis_id)
        except Exception as e:
            logger.warning("horizons HTML: fallback ref rebuild failed for %s: %s",
                           analysis_id, e)

    # Resolve any Google News redirect URIs to the publisher's real URL
    # so the references list's hover/click targets are short and clear.
    try:
        from app.services.html_report_common import resolve_google_news_uris
        resolve_google_news_uris(articles)
    except Exception as e:
        logger.warning("horizons HTML: redirect resolution failed: %s", e)

    blob = build_horizons_html(
        topic, scenarios, summaries,
        generated_at=generated_at, model_used=model_used,
        articles=articles,
    )
    filename = f"future-horizons-{topic.lower().replace(' ', '-')[:60]}.html"
    return Response(
        content=blob,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store, no-cache, must-revalidate",
        },
    )


@router.get("/api/trend-convergence/consensus/{analysis_id}/download.html", dependencies=[Depends(verify_session_api)])
async def download_consensus_html(
    analysis_id: str,
    db: Database = Depends(get_database_instance),
):
    """Render a Consensus Analysis run as a standalone interactive HTML
    document — categories with consensus summaries, sentiment distribution
    bars, outliers, strategic implications, plus cross-category key
    insight quotes.
    """
    from fastapi.responses import Response
    from app.services.consensus_html import build_consensus_html

    facade = DatabaseQueryFacade(db, logger)
    run = facade.get_consensus_analysis(analysis_id)
    if not run:
        raise HTTPException(status_code=404, detail=f"Consensus run {analysis_id} not found")

    raw = run.get("raw_output") or {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except Exception:
            raw = {}
    topic = (run.get("topic") or raw.get("topic") or "—")
    generated_at = run.get("created_at") or raw.get("generated_at")
    if hasattr(generated_at, "isoformat"):
        generated_at = generated_at.isoformat()
    model_used = run.get("model_used") or raw.get("model_used")

    blob = build_consensus_html(
        topic, raw or {},
        generated_at=generated_at, model_used=model_used,
    )
    filename = f"consensus-analysis-{topic.lower().replace(' ', '-')[:60]}.html"
    return Response(
        content=blob,
        media_type="text/html; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store, no-cache, must-revalidate",
        },
    )
