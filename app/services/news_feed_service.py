import json
import logging
import re
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple
import asyncio
import time
from urllib.parse import urlparse, urlunparse

from app.schemas.news_feed import (
    DailyOverview, SixArticlesReport, TopStory, NewsArticle, 
    RelatedArticle, ArticleSource, BiasRating, FactualityRating,
    NewsFeedRequest, NewsFeedResponse
)
from app.ai_models import resolve_litellm_call_params
from app.database import Database, get_database_instance
from app.services.auspex_service import get_auspex_service
from app.database_query_facade import DatabaseQueryFacade

logger = logging.getLogger(__name__)


class NewsFeedService:
    """
    Service for generating Techmeme-style daily news feeds using AI analysis.
    Leverages the existing Auspex service for AI content generation.
    """
    
    def __init__(self, db: Database):
        self.db = db
        self.facade = DatabaseQueryFacade(db, logger)
        self.auspex = get_auspex_service()
    
    async def generate_daily_feed(self, request: NewsFeedRequest) -> NewsFeedResponse:
        """Generate both overview and six articles report"""
        start_time = time.time()
        
        # Use today if no date specified
        target_date = request.date or datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        
        # Get articles for the date range
        articles_data = await self._get_articles_for_date_range(
            request.date_range or "24h",
            request.max_articles,
            request.topic,
            target_date,
            request.bias_filter
        )
        
        if not articles_data:
            raise ValueError("No articles found for the specified date and criteria")
        
        # Generate article list and six articles report concurrently
        article_list_task = self._generate_article_list(articles_data, target_date, request, page=1, per_page=20)
        six_articles_task = self._generate_six_articles_report_cached(articles_data, target_date, request)
        
        article_list, six_articles = await asyncio.gather(article_list_task, six_articles_task)
        
        processing_time = time.time() - start_time
        
        return NewsFeedResponse(
            overview=article_list,
            six_articles=six_articles,
            processing_time_seconds=processing_time
        )
    
    async def _get_articles_for_date_range(self, date_range: str, max_articles: int, topic: Optional[str] = None, custom_date: Optional[datetime] = None, bias_filter: Optional[str] = None, offset: int = 0, limit: int = None) -> List[Dict]:
        """Get articles for a date range with optional bias filtering using database_query_facade"""
        from starlette.concurrency import run_in_threadpool

        # Calculate date range parameters based on selection
        now = datetime.now()

        if date_range == 'custom' and custom_date:
            # Single custom date
            target_date = custom_date.replace(hour=0, minute=0, second=0, microsecond=0)
            start_date = target_date
            end_date = target_date + timedelta(days=1)
            date_params = [target_date.strftime('%Y-%m-%d')]
        elif date_range == '24h':
            # publication_date is stored as ISO format (e.g., '2026-01-28T14:25:03+00:00')
            # Use end of day for end_date to include all of today's articles
            start_date = now - timedelta(days=1)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '72h':
            start_date = now - timedelta(days=3)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '7d':
            start_date = now - timedelta(days=7)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '30d':
            start_date = now - timedelta(days=30)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '3m':
            start_date = now - timedelta(days=90)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '1y':
            start_date = now - timedelta(days=365)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == 'all':
            date_params = []
            start_date = None
            end_date = now
        else:
            # Default to last 24 hours
            start_date = now - timedelta(days=1)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]

        logger.info(f"Getting articles for date range: {start_date.isoformat() if start_date else 'all time'} to {end_date.isoformat()}")

        try:
            # Use database_query_facade method for PostgreSQL compatibility
            articles_list = await run_in_threadpool(
                self.facade.get_news_feed_articles_for_date_range,
                date_range,
                date_params,
                max_articles,
                topic,
                bias_filter,
                offset,
                limit
            )

            logger.info(f"Found {len(articles_list)} articles for date range: {date_range} (offset={offset}, limit={limit or max_articles})")
            return articles_list
        except Exception as e:
            logger.error(f"Error fetching articles: {e}")
            return []
    
    # Rows read from the selected date range before the briefing pool is sampled.
    BRIEFING_CANDIDATE_LIMIT = 5000

    def _uris_in_earlier_briefings(self, today: datetime, days: int = 30) -> set:
        """URIs and URLs of the stories in briefings saved on earlier days.

        Reads the saved briefings (article_analysis_cache, analysis_type
        'six_articles'). Today's briefings are left out, so a refresh or a
        persona switch on the same day can still pick the same story.
        """
        from sqlalchemy import select
        from app.database_models import t_article_analysis_cache as cache

        day_start = today.replace(hour=0, minute=0, second=0, microsecond=0)
        # generated_at is written with utcnow(); a few hours of slack around
        # midnight only decides whether last night's briefing counts as earlier.
        stmt = select(cache.c.content).where(
            (cache.c.analysis_type == 'six_articles') &
            (cache.c.generated_at < day_start) &
            (cache.c.generated_at >= day_start - timedelta(days=days))
        )
        shown = set()
        conn = self.db._temp_get_connection()
        try:
            rows = conn.execute(stmt).fetchall()
            conn.commit()
        except Exception as e:
            conn.rollback()
            logger.warning(f"Could not read earlier briefings: {e}")
            return shown
        for (content,) in rows:
            try:
                stories = json.loads(content)
            except Exception:
                continue
            if not isinstance(stories, list):
                continue
            for story in stories:
                if isinstance(story, dict):
                    for key in ('uri', 'url'):
                        if story.get(key):
                            shown.add(story[key])
        return shown

    async def get_briefing_pool(self, date_range: str, max_articles: int, topic: Optional[str] = None,
                                custom_date: Optional[datetime] = None,
                                starred_uris: Optional[List[str]] = None) -> List[Dict]:
        """The articles the briefing model picks from.

        The newest `max_articles` rows alone cover only the last few hours on a
        busy site, and they all come from the two or three highest-volume
        topics. So this reads the whole selected date range, drops stories an
        earlier day's briefing already used, and (with no topic chosen) takes a
        topic-balanced sample: every topic gets a share before the rest is
        filled in proportion to volume. Starred articles in the range are
        always kept.
        """
        from starlette.concurrency import run_in_threadpool
        from app.services.sampling.base import SamplingContext
        from app.services.sampling.strategies import TopicBalancedSampling

        candidates = await self._get_articles_for_date_range(
            date_range, self.BRIEFING_CANDIDATE_LIMIT, topic, custom_date
        )
        if not candidates:
            return []

        starred = set(starred_uris or [])
        shown = await run_in_threadpool(self._uris_in_earlier_briefings, datetime.now())
        kept = [a for a in candidates if a.get('uri') in starred]
        rest = [a for a in candidates if a.get('uri') not in starred and a.get('uri') not in shown]
        kept = kept[:max_articles]
        room = max_articles - len(kept)

        if room <= 0:
            sampled = []
        elif topic:
            # One topic: newest first, as before.
            sampled = rest[:room]
        else:
            topic_count = len({a.get('topic') or 'Unknown' for a in rest}) or 1
            sampler = TopicBalancedSampling(min_per_topic=max(1, room // topic_count))
            sampled = sampler.sample(rest, room, SamplingContext(topic=None))

        pool = kept + sampled
        logger.info(
            f"Briefing pool: {len(pool)} of {len(candidates)} articles in range "
            f"({len(candidates) - len(kept) - len(rest)} already in an earlier briefing, "
            f"{len(kept)} starred, {len({a.get('topic') for a in pool})} topics)"
        )
        return pool

    async def _get_articles_for_date(self, date: datetime, max_articles: int, topic: Optional[str] = None) -> List[Dict]:
        """Backward compatibility wrapper for _get_articles_for_date_range"""
        return await self._get_articles_for_date_range("custom", max_articles, topic, date)
    
    async def _get_organizational_profile(self, profile_id: Optional[int]) -> Optional[Dict]:
        """Fetch organizational profile by ID"""
        if not profile_id:
            logger.info("No profile_id provided, using default analysis")
            return None
            
        try:
            logger.info(f"Fetching organizational profile for ID: {profile_id}")
            profile_row = self.facade.get_organizational_profile_for_ui(profile_id)
            if not profile_row:
                logger.warning(f"No organizational profile found for ID: {profile_id}")
                return None
                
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
                'is_default': bool(profile_row['is_default'])
            }
            logger.info(f"Successfully loaded profile: {profile['name']} ({profile['industry']})")
            return profile
        except Exception as e:
            logger.error(f"Error fetching organizational profile {profile_id}: {e}")
            # Don't fail the entire request if profile loading fails
            logger.warning("Continuing with default analysis due to profile loading error")
            return None
    
    async def _get_total_articles_count_for_date_range(self, date_range: str, topic: Optional[str] = None, custom_date: Optional[datetime] = None, bias_filter: Optional[str] = None) -> int:
        """Get the total count of articles for a date range using database_query_facade"""
        from starlette.concurrency import run_in_threadpool

        # Calculate date range parameters (same logic as _get_articles_for_date_range)
        now = datetime.now()

        if date_range == 'custom' and custom_date:
            target_date = custom_date.replace(hour=0, minute=0, second=0, microsecond=0)
            date_params = [target_date.strftime('%Y-%m-%d')]
        elif date_range == '24h':
            # publication_date is stored as ISO format (e.g., '2026-01-28T14:25:03+00:00')
            # Use end of day for end_date to include all of today's articles
            start_date = now - timedelta(days=1)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '72h':
            start_date = now - timedelta(days=3)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '7d':
            start_date = now - timedelta(days=7)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '30d':
            start_date = now - timedelta(days=30)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '3m':
            start_date = now - timedelta(days=90)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == '1y':
            start_date = now - timedelta(days=365)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]
        elif date_range == 'all':
            date_params = []
        else:
            # Default to last 24 hours
            start_date = now - timedelta(days=1)
            end_date = now
            date_params = [start_date.strftime('%Y-%m-%d'), end_date.strftime('%Y-%m-%dT23:59:59')]

        try:
            # Use database_query_facade method for PostgreSQL compatibility
            count = await run_in_threadpool(
                self.facade.get_news_feed_articles_count_for_date_range,
                date_range,
                date_params,
                topic,
                bias_filter
            )
            return count
        except Exception as e:
            logger.error(f"Error getting total articles count for date range: {e}")
            return 0
    
    async def _get_total_articles_count_for_date(self, date: datetime, topic: Optional[str] = None) -> int:
        """Backward compatibility wrapper for single date count"""
        return await self._get_total_articles_count_for_date_range("custom", topic, date)
    
    async def _find_related_articles(self, article_uri: str, top_k: int = 5) -> List[Dict]:
        """Find thematically related articles using enhanced similarity search"""
        if not article_uri:
            logger.warning("No article URI provided for related articles search")
            return []
            
        try:
            logger.info(f"Searching for {top_k} related articles for URI: {article_uri}")
            
            # First, get the original article to understand its themes
            original_article = None
            current_articles = getattr(self, '_current_articles_data', [])
            
            logger.debug(f"Looking for URI {article_uri} in {len(current_articles)} articles")
            
            for article in current_articles:
                if article.get('uri') == article_uri:
                    original_article = article
                    logger.debug(f"Found exact URI match: {article_uri}")
                    break
            
            # If exact match fails, try partial matching
            if not original_article and current_articles:
                for article in current_articles:
                    article_uri_clean = article.get('uri', '').strip()
                    if article_uri_clean and article_uri in article_uri_clean:
                        original_article = article
                        logger.debug(f"Found partial URI match: {article_uri_clean}")
                        break
            
            if not original_article:
                logger.warning(f"Could not find original article for URI: {article_uri}")
                logger.debug(f"Available URIs: {[a.get('uri', 'NO_URI')[:50] for a in current_articles[:3]]}")
                # Use vector search anyway with a fallback approach
                try:
                    from app.vector_store import similar_articles
                    similar_results = similar_articles(article_uri, top_k=top_k)
                    
                    related_articles = []
                    for result in similar_results:
                        if result.get('metadata') and result.get('score', 0) > 0.2:
                            metadata = result['metadata']
                            related_articles.append({
                                'title': metadata.get('title', 'Untitled'),
                                'source': metadata.get('news_source', 'Unknown Source'),
                                'url': metadata.get('uri', ''),
                                'bias': metadata.get('bias'),
                                'summary': metadata.get('summary', 'No summary available'),
                                'similarity_score': result.get('score', 0.0),
                                'factual_reporting': metadata.get('factual_reporting', ''),
                                'category': metadata.get('category', '')
                            })
                    
                    logger.info(f"Fallback vector search found {len(related_articles)} related articles")
                    return related_articles
                    
                except Exception as e:
                    logger.error(f"Fallback vector search failed: {e}")
                    return []
            
            # Extract key entities and themes from the original article
            original_title = original_article.get('title', '').lower()
            original_summary = original_article.get('summary', '').lower()
            original_category = original_article.get('category', '')
            
            # Get vector similarity results
            from app.vector_store import similar_articles
            similar_results = similar_articles(article_uri, top_k=top_k * 3)  # Get more candidates
            logger.info(f"Vector search returned {len(similar_results)} similar articles")
            
            # Enhanced filtering for thematic relevance
            related_articles = []
            similarity_threshold = 0.2  # Increased threshold for better quality
            
            for i, result in enumerate(similar_results):
                if result.get('metadata'):
                    metadata = result['metadata']
                    similarity_score = result.get('score', 0.0)
                    
                    # Skip articles with very low similarity
                    if similarity_score < similarity_threshold:
                        continue
                    
                    # Calculate thematic relevance boost
                    thematic_score = self._calculate_thematic_relevance(
                        original_article, metadata, similarity_score
                    )
                    
                    # Only include if thematically relevant
                    if thematic_score > 0.3:  # Minimum thematic relevance
                        related_article = {
                            'title': metadata.get('title', 'Untitled'),
                            'source': metadata.get('news_source', 'Unknown Source'),
                            'url': metadata.get('uri', ''),
                            'bias': metadata.get('bias'),
                            'summary': metadata.get('summary', 'No summary available'),
                            'similarity_score': thematic_score,  # Use enhanced score
                            'category': metadata.get('category', ''),
                            'factual_reporting': metadata.get('factual_reporting', '')
                        }
                        related_articles.append(related_article)
                        logger.debug(f"Related article {len(related_articles)}: {related_article['title']} (thematic score: {thematic_score:.3f})")
                        
                        # Stop when we have enough high-quality matches
                        if len(related_articles) >= top_k:
                            break
            
            logger.info(f"Successfully processed {len(related_articles)} thematically related articles")
            return related_articles
            
        except ImportError as e:
            logger.error(f"Vector store import failed: {e}")
            return []
        except Exception as e:
            logger.error(f"Error finding related articles for {article_uri}: {e}")
            logger.exception("Full traceback:")
            return []
    
    def _calculate_thematic_relevance(self, original_article: Dict, candidate_metadata: Dict, base_similarity: float) -> float:
        """Calculate enhanced thematic relevance score"""
        
        # Start with base similarity
        score = base_similarity
        
        # Extract key information
        orig_title = original_article.get('title', '').lower()
        orig_summary = original_article.get('summary', '').lower()
        orig_category = original_article.get('category', '')
        
        cand_title = candidate_metadata.get('title', '').lower()
        cand_summary = candidate_metadata.get('summary', '').lower()
        cand_category = candidate_metadata.get('category', '')
        
        # Boost for same category
        if orig_category and cand_category and orig_category == cand_category:
            score += 0.2
            
        # Boost for entity/company name overlap
        # Extract potential entity names (capitalized words, common company indicators)
        import re
        orig_entities = set(re.findall(r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\b', original_article.get('title', '')))
        orig_entities.update(re.findall(r'\b(?:Tesla|Apple|Google|Microsoft|Amazon|Meta|OpenAI|Anthropic|DeepMind)\b', orig_title, re.IGNORECASE))
        
        cand_entities = set(re.findall(r'\b[A-Z][a-z]+(?:\s+[A-Z][a-z]+)*\b', candidate_metadata.get('title', '')))
        cand_entities.update(re.findall(r'\b(?:Tesla|Apple|Google|Microsoft|Amazon|Meta|OpenAI|Anthropic|DeepMind)\b', cand_title, re.IGNORECASE))
        
        # Strong boost for entity overlap
        entity_overlap = len(orig_entities.intersection(cand_entities))
        if entity_overlap > 0:
            score += entity_overlap * 0.3  # Significant boost for entity matches
            
        # Boost for keyword overlap in titles
        orig_keywords = set(word for word in orig_title.split() if len(word) > 3)
        cand_keywords = set(word for word in cand_title.split() if len(word) > 3)
        keyword_overlap = len(orig_keywords.intersection(cand_keywords)) / max(len(orig_keywords), 1)
        score += keyword_overlap * 0.15
        
        # Penalize if articles are too similar (likely duplicates)
        if base_similarity > 0.9:
            score *= 0.5  # Reduce score for likely duplicates
            
        return min(score, 1.0)  # Cap at 1.0
    
    async def _generate_article_list(self, articles_data: List[Dict], date: datetime, request: NewsFeedRequest, page: int = 1, per_page: int = 20) -> Dict:
        """Generate paginated article list similar to topic dashboard"""

        # Get the actual total count from database (not limited by max_articles)
        total_articles = await self._get_total_articles_count_for_date_range(
            request.date_range or "24h",
            request.topic,
            request.date,
            request.bias_filter
        )

        # Articles_data is already paginated from the database query,
        # so we don't need to slice it here
        paginated_articles = articles_data
        
        # Convert articles to the expected format
        article_items = []
        for article in paginated_articles:
            # Convert sqlite3.Row to dict if needed
            if hasattr(article, 'keys'):
                article_dict = dict(article)
            else:
                article_dict = article
                
            article_items.append({
                'uri': article_dict.get('uri', ''),
                'title': article_dict.get('title', 'Untitled'),
                'summary': article_dict.get('summary', 'No summary available'),
                'news_source': article_dict.get('news_source'),  # Let frontend handle None/empty
                'publication_date': article_dict.get('publication_date'),
                'category': article_dict.get('category'),
                'topic': article_dict.get('topic'),  # Add topic field for Auspex context
                'sentiment': article_dict.get('sentiment'),
                'sentiment_explanation': article_dict.get('sentiment_explanation'),
                'time_to_impact': article_dict.get('time_to_impact'),
                'time_to_impact_explanation': article_dict.get('time_to_impact_explanation'),
                'driver_type': article_dict.get('driver_type'),
                'driver_type_explanation': article_dict.get('driver_type_explanation'),
                'tags': article_dict.get('tags', '').split(',') if article_dict.get('tags') else [],
                'url': article_dict.get('url', ''),  # For archive links
                'bias': article_dict.get('bias'),
                'factual_reporting': article_dict.get('factual_reporting'),
                'mbfc_credibility_rating': article_dict.get('mbfc_credibility_rating'),
                'bias_source': article_dict.get('bias_source'),
                'bias_country': article_dict.get('bias_country'),
                'press_freedom': article_dict.get('press_freedom'),
                'media_type': article_dict.get('media_type'),
                'popularity': article_dict.get('popularity'),
                'future_signal': article_dict.get('future_signal'),
                'future_signal_explanation': article_dict.get('future_signal_explanation'),
                'original_title': article_dict.get('original_title'),
                'original_summary': article_dict.get('original_summary'),
            })
        
        return {
            'items': article_items,
            'total_items': total_articles,  # Match the field name expected by frontend
            'total_articles': total_articles,  # Keep for backward compatibility
            'page': page,
            'per_page': per_page,
            'total_pages': (total_articles + per_page - 1) // per_page,
            'date': date.isoformat()
        }
    
    async def _generate_six_articles_report(self, articles_data: List[Dict], date: datetime, request: NewsFeedRequest) -> List[Dict]:
        """Generate detailed six articles report using Auspex service"""

        logger.info(f"Starting six articles generation for {len(articles_data)} articles on {date.date()}")

        # Filter articles if starred articles are provided
        if request.starred_articles and len(request.starred_articles) > 0:
            logger.info(f"Filtering articles to only starred URIs: {len(request.starred_articles)} articles")
            logger.info(f"Starred URIs from request: {request.starred_articles[:3] if len(request.starred_articles) > 3 else request.starred_articles}")
            logger.info(f"Sample article URIs from dataset: {[article.get('uri', 'NO_URI')[:100] for article in articles_data[:3]]}")

            # First try to find starred articles in the current dataset
            starred_articles_data = [
                article for article in articles_data
                if article.get('uri') in request.starred_articles
            ]

            # If we didn't find all starred articles, fetch them directly from DB by URI
            if len(starred_articles_data) < len(request.starred_articles):
                logger.info(f"Only found {len(starred_articles_data)}/{len(request.starred_articles)} starred articles in current dataset")
                logger.info(f"Fetching missing starred articles directly from database by URI")

                from starlette.concurrency import run_in_threadpool

                # Fetch starred articles directly by their URIs (bypassing date filters)
                missing_starred = await run_in_threadpool(
                    self.facade.get_articles_by_uris,
                    request.starred_articles
                )

                if missing_starred:
                    logger.info(f"Found {len(missing_starred)} starred articles from database")
                    # Convert to list of dicts and merge with existing starred articles
                    starred_articles_data = list(starred_articles_data) + list(missing_starred)
                    # Remove duplicates by URI
                    seen_uris = set()
                    unique_starred = []
                    for article in starred_articles_data:
                        uri = article.get('uri')
                        if uri and uri not in seen_uris:
                            seen_uris.add(uri)
                            unique_starred.append(article)
                    starred_articles_data = unique_starred
                    logger.info(f"Total unique starred articles after DB fetch: {len(starred_articles_data)}")

            if starred_articles_data:
                logger.info(f"Using {len(starred_articles_data)} starred articles for analysis")
                articles_data = starred_articles_data
            else:
                logger.warning(f"No starred articles found. Using all {len(articles_data)} articles.")
                logger.warning(f"First starred URI: {request.starred_articles[0] if request.starred_articles else 'None'}")
                logger.warning(f"First dataset URI: {articles_data[0].get('uri', 'None') if articles_data else 'None'}")

        # Get organizational profile if specified
        try:
            org_profile = await self._get_organizational_profile(request.profile_id)
            logger.info(f"Organizational profile loaded: {org_profile['name'] if org_profile else 'None'}")
        except Exception as e:
            logger.error(f"Error loading organizational profile: {e}")
            org_profile = None
        
        # Create AI prompt for six articles analysis with organizational context
        try:
            prompt = self._build_six_articles_analyst_prompt(
                articles_data,
                date,
                org_profile,
                persona=request.persona,
                article_count=request.article_count,
                starred_articles=request.starred_articles,
                topic=request.topic
            )
            logger.info("Successfully built six articles prompt")
        except Exception as e:
            logger.error(f"Error building six articles prompt: {e}")
            raise
        
        # Store current articles data FIRST for URI matching in related articles
        self._current_articles_data = articles_data
        logger.info(f"Stored {len(articles_data)} articles for URI matching")
        
        # Use direct LLM for now (TODO: migrate to Auspex after testing org profiles)
        try:
            import litellm
            
            # Create messages for the AI with explicit CEO Daily format enforcement
            system_message = """You are a CEO-focused news analyst. You MUST return articles in the new CEO Daily format.

CRITICAL: Use ONLY these field names in your JSON response:
- id (string - REQUIRED: the ID line of the article you picked in the Article Corpus, e.g. "a7" - COPY IT EXACTLY. The id alone identifies the article; do NOT return the URI)
- title (string)
- source (string)
- date (string YYYY-MM-DD)
- executive_takeaway (string, max 20 words)
- summary (string)
- strategic_relevance (string)
- time_horizon (string: "Immediate", "Medium", or "Long-term")
- risk_opportunity (string: "risk", "opportunity", or "mixed")
- signal_strength (string: "weak", "moderate", or "strong")
- executive_action (array of strings)
- category (string: "policy", "market", "tech", "workforce", "security", or "society")
- scores (object with relevance, novelty, credibility, representativeness numbers 0-5)

FORBIDDEN: Do NOT use these old field names: why_interesting, devils_advocate, perspectives

EXAMPLE - If the Article Corpus contains:
  Article 8:
  ID: a7
  URI: https://techcrunch.com/2025/11/20/ai-startup-raises-100m
  Title: AI Startup Raises $100M Series B

Then your response MUST include the EXACT ID:
  {
    "id": "a7",
    "title": "AI Startup Raises $100M Series B",
    ...
  }

DO NOT create new IDs. DO NOT modify them. The URI and title in the corpus are there for you to read; identify the article by its id only.

Return ONLY a JSON array starting with [ and ending with ]. No other text."""

            messages = [
                {"role": "system", "content": system_message},
                {"role": "user", "content": prompt}
            ]
            
            # Get AI response using litellm directly with settings optimized for JSON
            response = await litellm.acompletion(
                **resolve_litellm_call_params(request.model),
                messages=messages,
                temperature=0.3,  # Lower temperature for more consistent JSON output
                max_tokens=4000,
                # Don't use JSON mode as it requires object format, we need array format
            )
            
            response_text = response.choices[0].message.content

            # Parse AI response - now returns array directly
            logger.info(f"=== SIX ARTICLES GENERATION DEBUG ===")
            logger.info(f"Model used: {request.model}")
            logger.info(f"Prompt first 500 chars: {prompt[:500]}")
            logger.info(f"System message: {system_message}")
            logger.info(f"Parsing AI response (length: {len(response_text)})")
            logger.info(f"AI response first 500 chars: {response_text[:500]}")
            logger.info(f"AI response last 200 chars: {response_text[-200:]}")
            logger.info(f"Response contains 'executive_takeaway': {'executive_takeaway' in response_text}")
            logger.info(f"Response contains 'why_interesting': {'why_interesting' in response_text}")
            logger.info(f"=== END DEBUG ===")

            articles_data_parsed = self._parse_six_articles_response(response_text)

            # If parsing failed (empty array), use fallback
            if not articles_data_parsed:
                logger.warning("JSON parsing returned empty array, using fallback articles")
                logger.debug(f"Failed response text: {response_text}")
                return await self._create_fallback_six_articles(articles_data, date)

            # Match every selected article back to the corpus
            valid_articles, invalid_articles = self._resolve_selected_articles(articles_data_parsed, articles_data)

            # Ask again if we are short of the article count the user asked for
            if len(valid_articles) < request.article_count and invalid_articles \
                    and not getattr(self, '_six_articles_retry_attempted', False):
                logger.error(
                    f"{len(valid_articles)}/{request.article_count} articles matched the corpus "
                    f"({len(invalid_articles)} unmatched). Asking for replacements."
                )
                self._six_articles_retry_attempted = True

                already_picked = {a.get('uri') for a in valid_articles}
                shortfall = request.article_count - len(valid_articles)
                mismatched = [a for a in invalid_articles
                              if a.get('_unresolved_reason') == self.UNRESOLVED_MISMATCH]
                mismatch_note = (
                    f"; {len(mismatched)} named one article by id and a different one by uri or title "
                    f"(ids: {', '.join(str(a.get('id')) for a in mismatched)})"
                ) if mismatched else ""
                retry_messages = [
                    {"role": "system", "content": system_message},
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": response_text},
                    {"role": "user", "content": f"""ERROR: {len(invalid_articles)} of your picks did not match any article in the Article Corpus{mismatch_note}.

Return {shortfall} replacement article(s) in the same JSON format. Copy the ID line
(e.g. "a7") of each pick exactly as it appears in the Article Corpus and return only
the id field for identity; do not return a uri.

Do NOT pick any of these, they are already in the briefing:
{chr(10).join([f"- {uri}" for uri in already_picked]) or "- (none)"}

Return ONLY a JSON array of {shortfall} article(s)."""}
                ]

                retry_response = await litellm.acompletion(
                    **resolve_litellm_call_params(request.model),
                    messages=retry_messages,
                    temperature=0.1,  # Even lower temperature for retry
                    max_tokens=4000,
                )

                retry_text = retry_response.choices[0].message.content
                logger.info(f"Retry response first 500 chars: {retry_text[:500]}")

                retry_parsed = self._parse_six_articles_response(retry_text)
                if retry_parsed:
                    retry_valid, retry_invalid = self._resolve_selected_articles(retry_parsed, articles_data)
                    # A second mismatch skips the slot; it is counted below.
                    invalid_articles = invalid_articles + retry_invalid
                    for article in retry_valid:
                        if article.get('uri') not in already_picked and len(valid_articles) < request.article_count:
                            valid_articles.append(article)
                            already_picked.add(article.get('uri'))
                    logger.info(f"Retry: now {len(valid_articles)}/{request.article_count} articles")
                else:
                    logger.error("Retry parsing failed, using original valid articles")

                # Reset retry flag
                self._six_articles_retry_attempted = False

            self.last_selection_mismatches = self._count_selection_mismatches(invalid_articles)
            if self.last_selection_mismatches:
                logger.info("selection_mismatch: %d pick(s) rejected in this briefing",
                            self.last_selection_mismatches)

            articles_data_parsed = valid_articles
            if len(articles_data_parsed) < request.article_count:
                logger.warning(
                    f"Returning {len(articles_data_parsed)} articles, {request.article_count} were requested"
                )

            # If no valid articles after validation, use fallback
            if not articles_data_parsed:
                logger.warning("No valid articles after URI validation, using fallback articles")
                return await self._create_fallback_six_articles(articles_data, date)
            
            # Convert to structured data using new format
            articles = []
            for i, article_data in enumerate(articles_data_parsed):
                try:
                    logger.info(f"Processing article {i+1}/{len(articles_data_parsed)}: {article_data.get('title', 'Untitled')}")
                    article = await self._create_six_article_from_analyst_data(article_data)
                    if article:
                        articles.append(article)
                        logger.info(f"Successfully created article {i+1} with {len(article.get('related_articles', []))} related articles")
                    else:
                        logger.warning(f"Failed to create article {i+1}")
                except Exception as e:
                    logger.error(f"Error processing article {i+1}: {e}")
                    continue
            
            # If no valid articles were created, use fallback
            if not articles:
                logger.info("No valid articles created from parsed data, using fallback articles")
                return await self._create_fallback_six_articles(articles_data, date)
            
            # Return just the articles array for the new format
            return articles
            
        except Exception as e:
            logger.error(f"Error generating six articles report: {e}")
            # Fallback to simple report
            return await self._create_fallback_six_articles(articles_data, date)
    
    async def _generate_six_articles_report_cached(self, articles_data: List[Dict], date: datetime, request: NewsFeedRequest, force: bool = False) -> List[Dict]:
        """Generate six articles report with caching and enhanced political analysis.

        force=True skips both cache reads, generates, and overwrites the saved
        briefing, so a refresh is what the next page load shows.
        """

        # Create cache key including persona, article count, user_id, and starred articles to ensure cache invalidation
        # v6: Added starred_articles hash to cache key - fixes bug where unstarring didn't invalidate cache
        # v5: Added user_id to cache key to prevent cross-user cache pollution with custom configs
        # v4: Fixed cache key to include persona and article_count (previous v3 had cache invalidation bug)
        persona = getattr(request, 'persona', 'CEO') or 'CEO'
        article_count = getattr(request, 'article_count', 6) or 6
        user_id = getattr(request, 'user_id', None) or 'default'
        # Include starred articles in cache key so changes invalidate the cache
        starred_hash = ''
        if request.starred_articles and len(request.starred_articles) > 0:
            import hashlib
            starred_str = ','.join(sorted(request.starred_articles))
            starred_hash = hashlib.md5(starred_str.encode()).hexdigest()[:8]
        # v7: the date range is part of the key, so 24h and 7d no longer share one saved briefing
        date_range_key = getattr(request, 'date_range', None) or '24h'
        cache_key = f"six_articles_v7_{date.strftime('%Y-%m-%d')}_{date_range_key}_{request.topic or 'all'}_{persona}_{article_count}_{user_id}_{starred_hash}"
        
        # Check database cache first (more persistent)
        try:
            db = get_database_instance()
            cached_result = None if force else db.get_article_analysis_cache(
                article_uri=f"six_articles_{cache_key}",
                analysis_type="six_articles",
                model_used=request.model
            )
            if cached_result:
                logger.info(f"Using database cached six articles for {cache_key}")
                return json.loads(cached_result["content"])
        except Exception as e:
            logger.debug(f"Database cache check failed: {e}")
        
        # Try to get from in-memory cache as fallback
        if not force and hasattr(self, '_six_articles_cache') and cache_key in self._six_articles_cache:
            cache_entry = self._six_articles_cache[cache_key]
            # Check if cache is less than 1 hour old
            if (datetime.now() - cache_entry['timestamp']).seconds < 3600:
                logger.info(f"Using in-memory cached six articles for {cache_key}")
                return cache_entry['data']
        
        # Generate new analysis with enhanced political analysis
        six_articles = await self._generate_six_articles_with_political_analysis(articles_data, date, request)
        
        # Cache the result in database
        try:
            db = get_database_instance()
            cache_content = json.dumps(six_articles, ensure_ascii=False, indent=2)
            cache_metadata = {
                "date": date.isoformat(),
                "topic": request.topic,
                "persona": persona,
                "requested_article_count": article_count,
                "returned_article_count": len(six_articles),
                "source_article_count": len(articles_data),
                "user_id": user_id,
                "format_version": "ceo_daily_v5",
                # Picks the model mismatched (id against uri or title) and
                # that were skipped after one retry; see
                # _resolve_selected_articles (work package 31).
                "selection_mismatches": getattr(self, 'last_selection_mismatches', 0),
            }
            
            success = db.save_article_analysis_cache(
                article_uri=f"six_articles_{cache_key}",
                analysis_type="six_articles",
                content=cache_content,
                model_used=request.model,
                metadata=cache_metadata
            )
            
            if success:
                logger.info(f"Cached six articles in database for {cache_key}")
            else:
                logger.warning(f"Failed to cache six articles in database for {cache_key}")
                
        except Exception as e:
            logger.error(f"Error caching six articles to database: {e}")
        
        # Keep in-memory cache as fallback
        if not hasattr(self, '_six_articles_cache'):
            self._six_articles_cache = {}
        
        self._six_articles_cache[cache_key] = {
            'data': six_articles,
            'timestamp': datetime.now()
        }
        
        # Keep cache size reasonable (max 10 entries)
        if len(self._six_articles_cache) > 10:
            oldest_key = min(self._six_articles_cache.keys(), 
                           key=lambda k: self._six_articles_cache[k]['timestamp'])
            del self._six_articles_cache[oldest_key]
        
        return six_articles
    
    async def _generate_six_articles_with_political_analysis(self, articles_data: List[Dict], date: datetime, request: NewsFeedRequest) -> List[Dict]:
        """Generate six articles with enhanced political analysis based on related articles"""

        # Track starred articles - only those within the current timeframe (already in articles_data)
        starred_uris_set = set(request.starred_articles) if request.starred_articles else set()
        starred_articles_data = []

        if starred_uris_set:
            logger.info(f"Looking for {len(starred_uris_set)} starred articles within timeframe")

            # Only use starred articles that are in the current dataset (respects date filter)
            starred_articles_data = [
                article for article in articles_data
                if article.get('uri') in starred_uris_set
            ]

            # Cap starred articles at article_count
            if len(starred_articles_data) > request.article_count:
                logger.info(f"Capping starred articles from {len(starred_articles_data)} to {request.article_count}")
                starred_articles_data = starred_articles_data[:request.article_count]

            logger.info(f"Found {len(starred_articles_data)} starred articles within timeframe")

            # Update starred_uris_set to only include articles we actually found
            starred_uris_set = {article.get('uri') for article in starred_articles_data}

            # Combine starred articles with non-starred articles
            # Starred articles go first, then fill with non-starred
            non_starred_articles = [
                article for article in articles_data
                if article.get('uri') not in starred_uris_set
            ]

            # Combine: starred first, then non-starred to fill up the corpus
            combined_articles = starred_articles_data + non_starred_articles
            logger.info(f"Combined corpus: {len(starred_articles_data)} starred + {len(non_starred_articles)} non-starred = {len(combined_articles)} total")
            articles_data = combined_articles

        # Group articles by news source and bias to find related articles with political leanings
        articles_by_source = {}
        articles_with_bias = []

        for article in articles_data:
            source = article.get('news_source', 'Unknown')
            bias = article.get('bias')

            if source not in articles_by_source:
                articles_by_source[source] = []
            articles_by_source[source].append(article)

            if bias and bias.lower() in ['left', 'left-center', 'right', 'right-center', 'mixed']:
                articles_with_bias.append(article)

        # Get organizational profile if specified
        org_profile = await self._get_organizational_profile(request.profile_id)

        # Enhanced prompt that considers related articles and political leanings
        # Pass only the starred articles that were found within the timeframe
        filtered_starred = list(starred_uris_set) if starred_uris_set else None
        prompt = self._build_enhanced_six_articles_analyst_prompt(
            articles_data,
            articles_with_bias,
            articles_by_source,
            date,
            org_profile,
            persona=request.persona,
            article_count=request.article_count,
            starred_articles=filtered_starred,
            user_id=request.user_id,
            topic=request.topic
        )
        
        try:
            # Use direct LLM for now (TODO: migrate to Auspex after testing org profiles)
            import litellm
            
            # Generate AI analysis with explicit system message for new format
            system_message = """You are a CEO-focused news analyst. You MUST return articles in the new CEO Daily format.

CRITICAL: Use ONLY these field names in your JSON response:
- id (string - REQUIRED: the ID line of the article you picked in the Article Corpus, e.g. "a7" - COPY IT EXACTLY. The id alone identifies the article; do NOT return the URI)
- title (string)
- source (string)
- date (string YYYY-MM-DD)
- executive_takeaway (string, max 20 words)
- summary (string)
- strategic_relevance (string)
- time_horizon (string: "Immediate", "Medium", or "Long-term")
- risk_opportunity (string: "risk", "opportunity", or "mixed")
- signal_strength (string: "weak", "moderate", or "strong")
- executive_action (array of strings)
- category (string: "policy", "market", "tech", "workforce", "security", or "society")
- scores (object with relevance, novelty, credibility, representativeness numbers 0-5)

FORBIDDEN: Do NOT use these old field names: why_interesting, devils_advocate, perspectives

EXAMPLE - If the Article Corpus contains:
  Article 8:
  ID: a7
  URI: https://techcrunch.com/2025/11/20/ai-startup-raises-100m
  Title: AI Startup Raises $100M Series B

Then your response MUST include the EXACT ID:
  {
    "id": "a7",
    "title": "AI Startup Raises $100M Series B",
    ...
  }

DO NOT create new IDs. DO NOT modify them. The URI and title in the corpus are there for you to read; identify the article by its id only.

Return ONLY a JSON array starting with [ and ending with ]. No other text."""
            
            response = await litellm.acompletion(
                **resolve_litellm_call_params(request.model),
                messages=[
                    {"role": "system", "content": system_message},
                    {"role": "user", "content": prompt}
                ],
                temperature=0.3,
                # Sonnet 4.5 used up to 3,036; Sonnet 5 needs ~1.65x the tokens of Sonnet 4.5 for the same text (gate, 9 Oct 2026).
                max_tokens=8000
            )
            
            content = response.choices[0].message.content.strip()
            logger.info(f"=== ENHANCED SIX ARTICLES GENERATION DEBUG ===")
            logger.info(f"Model used: {request.model}")
            logger.info(f"Enhanced prompt first 500 chars: {prompt[:500]}")
            logger.info(f"System message: {system_message}")
            logger.info(f"AI response for enhanced six articles (length: {len(content)})")
            logger.info(f"AI response first 500 chars: {content[:500]}")
            logger.info(f"Response contains 'executive_takeaway': {'executive_takeaway' in content}")
            logger.info(f"Response contains 'why_interesting': {'why_interesting' in content}")
            logger.info(f"=== END ENHANCED DEBUG ===")

            # Parse response
            articles = self._parse_six_articles_response(content)

            # If parsing failed (empty array), use fallback
            if not articles:
                logger.info("JSON parsing returned empty array in cached version, using fallback articles")
                return await self._create_fallback_six_articles(articles_data, date)

            # Match every selected article back to the corpus (same logic as non-cached version)
            valid_articles, invalid_articles = self._resolve_selected_articles(articles, articles_data)

            # Ask again if we are short of the article count the user asked for
            if len(valid_articles) < request.article_count and invalid_articles \
                    and not getattr(self, '_six_articles_cached_retry_attempted', False):
                logger.error(
                    f"Enhanced: {len(valid_articles)}/{request.article_count} articles matched the corpus "
                    f"({len(invalid_articles)} unmatched). Asking for replacements."
                )
                self._six_articles_cached_retry_attempted = True

                already_picked = {a.get('uri') for a in valid_articles}
                shortfall = request.article_count - len(valid_articles)
                mismatched = [a for a in invalid_articles
                              if a.get('_unresolved_reason') == self.UNRESOLVED_MISMATCH]
                mismatch_note = (
                    f"; {len(mismatched)} named one article by id and a different one by uri or title "
                    f"(ids: {', '.join(str(a.get('id')) for a in mismatched)})"
                ) if mismatched else ""
                retry_messages = [
                    {"role": "system", "content": system_message},
                    {"role": "user", "content": prompt},
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": f"""ERROR: {len(invalid_articles)} of your picks did not match any article in the Article Corpus{mismatch_note}.

Return {shortfall} replacement article(s) in the same JSON format. Copy the ID line
(e.g. "a7") of each pick exactly as it appears in the Article Corpus and return only
the id field for identity; do not return a uri.

Do NOT pick any of these, they are already in the briefing:
{chr(10).join([f"- {uri}" for uri in already_picked]) or "- (none)"}

Return ONLY a JSON array of {shortfall} article(s)."""}
                ]

                retry_response = await litellm.acompletion(
                    **resolve_litellm_call_params(request.model),
                    messages=retry_messages,
                    temperature=0.1,
                    max_tokens=8000,
                )

                retry_content = retry_response.choices[0].message.content
                logger.info(f"Enhanced retry response first 500 chars: {retry_content[:500]}")

                retry_parsed = self._parse_six_articles_response(retry_content)
                if retry_parsed:
                    retry_valid, retry_invalid = self._resolve_selected_articles(retry_parsed, articles_data)
                    # A second mismatch skips the slot; it is counted below.
                    invalid_articles = invalid_articles + retry_invalid
                    for article in retry_valid:
                        if article.get('uri') not in already_picked and len(valid_articles) < request.article_count:
                            valid_articles.append(article)
                            already_picked.add(article.get('uri'))
                    logger.info(f"Enhanced retry: now {len(valid_articles)}/{request.article_count} articles")
                else:
                    logger.error("Enhanced retry parsing failed")

                self._six_articles_cached_retry_attempted = False

            self.last_selection_mismatches = self._count_selection_mismatches(invalid_articles)
            if self.last_selection_mismatches:
                logger.info("selection_mismatch: %d pick(s) rejected in this briefing",
                            self.last_selection_mismatches)

            articles = valid_articles
            if len(articles) < request.article_count:
                logger.warning(
                    f"Enhanced: returning {len(articles)} articles, {request.article_count} were requested"
                )

            # If no valid articles after validation, use fallback
            if not articles:
                logger.warning("Enhanced: No valid articles after URI validation, using fallback")
                return await self._create_fallback_six_articles(articles_data, date)
            
            # Store current articles data for URI matching in related articles
            self._current_articles_data = articles_data
            
            # Convert to the expected format
            result_articles = []
            for article_data in articles:
                article = await self._create_six_article_from_analyst_data(article_data)
                if article:
                    result_articles.append(article)
            
            # If no valid articles were created, use fallback
            if not result_articles:
                logger.info("No valid articles created from parsed data in cached version, using fallback articles")
                return await self._create_fallback_six_articles(articles_data, date)

            # Enrich articles with deep analysis (fetch full content + detailed reports)
            persona = getattr(request, 'persona', 'CEO') or 'CEO'
            result_articles = await self._enrich_articles_with_deep_analysis(
                result_articles,
                org_profile=org_profile,
                persona=persona
            )

            return result_articles
            
        except Exception as e:
            logger.error(f"Error generating enhanced six articles report: {e}")
            # Fallback to original method
            return await self._generate_six_articles_report(articles_data, date, request)

    async def _fetch_article_content(self, uri: str) -> Optional[str]:
        """
        Fetch full article content using existing scraping infrastructure.
        Reuses the scrape_article_content from AutomatedIngestService.

        Args:
            uri: Article URI to fetch content for

        Returns:
            Full article content or None if fetch failed
        """
        try:
            from app.services.automated_ingest_service import AutomatedIngestService

            # Create ingest service instance with database connection
            ingest_service = AutomatedIngestService(db=self.db)

            # Scrape article content (checks cache first, then fetches if needed)
            content = await ingest_service.scrape_article_content(uri)

            if content:
                logger.debug(f"Fetched {len(content)} chars of content for {uri}")
                return content
            else:
                logger.warning(f"No content fetched for {uri}")
                return None

        except Exception as e:
            logger.error(f"Error fetching article content for {uri}: {e}", exc_info=True)
            return None

    async def _analyze_article_deeply(
        self,
        article: Dict,
        content: str,
        org_profile: Optional[Dict] = None,
        persona: str = "CEO"
    ) -> Dict:
        """
        Generate detailed analysis report for a single article using its full content.

        Args:
            article: Article metadata (title, summary, etc.)
            content: Full article content text
            org_profile: Optional organizational profile for context
            persona: Target persona (e.g., CEO, CTO)

        Returns:
            Detailed analysis report dict with key_facts, notable_quotes, etc.
        """
        try:
            import litellm

            # Build organizational context if available
            org_context = ""
            if org_profile:
                org_context = f"""
Target Audience Context:
- Organization: {org_profile.get('name', 'Unknown')} ({org_profile.get('organization_type', 'General')})
- Industry: {org_profile.get('industry', 'General')}
- Risk Tolerance: {org_profile.get('risk_tolerance', 'medium')}
- Strategic Priorities: {', '.join(org_profile.get('strategic_priorities', []))}
"""

            # Truncate content if too long (max ~15K chars for context)
            max_content_chars = 15000
            truncated_content = content[:max_content_chars] if len(content) > max_content_chars else content
            if len(content) > max_content_chars:
                truncated_content += "\n\n[Content truncated for analysis...]"

            system_prompt = f"""You are a strategic intelligence analyst extracting detailed insights from news articles for a {persona}.

{org_context}

Analyze the article content provided and extract:
1. key_facts: 3-5 specific facts, figures, data points, or statistics mentioned
2. notable_quotes: 1-3 direct quotes from sources with attribution
3. background_context: Historical or industry context that helps understand the significance
4. implications: What this development means for the sector/industry
5. talking_points: 3-5 bullet points suitable for executive discussion

Return ONLY valid JSON in this exact format:
{{
    "key_facts": ["Fact 1 with specific numbers or details", "Fact 2", ...],
    "notable_quotes": ["\\"Quote text\\" - Source Name", ...],
    "background_context": "Paragraph explaining relevant history and context...",
    "implications": "What this means for businesses and the industry...",
    "talking_points": ["Point 1", "Point 2", ...]
}}"""

            user_prompt = f"""Article Title: {article.get('title', 'Untitled')}
Source: {article.get('source', 'Unknown')}

Executive Takeaway: {article.get('executive_takeaway', 'N/A')}
Strategic Relevance: {article.get('strategic_relevance', 'N/A')}

FULL ARTICLE CONTENT:
{truncated_content}

Extract detailed strategic intelligence from this article."""

            response = await litellm.acompletion(
                **resolve_litellm_call_params("bedrock-kimi-k2-5"),  # Use faster model for per-article analysis
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.3,
                max_tokens=1500
            )

            response_text = response.choices[0].message.content.strip()

            # Parse JSON response
            # json is the module-level import. A local `import json` here made the
            # name local to the whole function, so when the model call above
            # raised before this line ran, `except json.JSONDecodeError` hit
            # UnboundLocalError and the real error was never logged (oviva 09-08).
            # Handle markdown code blocks
            if response_text.startswith("```"):
                lines = response_text.split("\n")
                response_text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])

            detailed_report = json.loads(response_text)

            # Add excerpt from full content for reference
            detailed_report['full_content_excerpt'] = content[:2000] if content else ""

            logger.info(f"Generated detailed report for: {article.get('title', 'Untitled')[:50]}")
            return detailed_report

        except json.JSONDecodeError as e:
            logger.error(f"Failed to parse detailed analysis JSON: {e}")
            return {
                "key_facts": [],
                "notable_quotes": [],
                "background_context": "",
                "implications": "",
                "talking_points": [],
                "full_content_excerpt": content[:2000] if content else "",
                "error": "Analysis parsing failed"
            }
        except Exception as e:
            logger.error(f"Error analyzing article deeply: {e}")
            return {
                "key_facts": [],
                "notable_quotes": [],
                "background_context": "",
                "implications": "",
                "talking_points": [],
                "full_content_excerpt": content[:2000] if content else "",
                "error": str(e)
            }

    async def _enrich_articles_with_deep_analysis(
        self,
        articles: List[Dict],
        org_profile: Optional[Dict] = None,
        persona: str = "CEO"
    ) -> List[Dict]:
        """
        Enrich a list of articles with detailed reports by fetching full content
        and performing deep analysis on each.

        Args:
            articles: List of article dicts from six articles generation
            org_profile: Optional organizational profile
            persona: Target persona

        Returns:
            Articles enriched with 'detailed_report' field
        """
        if not articles:
            return articles

        logger.info(f"Enriching {len(articles)} articles with deep analysis")

        # Step 1: Fetch content for all articles in parallel
        content_tasks = []
        for article in articles:
            uri = article.get('uri') or article.get('url', '')
            content_tasks.append(self._fetch_article_content(uri))

        contents = await asyncio.gather(*content_tasks, return_exceptions=True)

        # Step 2: Analyze each article with its content in parallel
        analysis_tasks = []
        articles_with_content = []

        for article, content in zip(articles, contents):
            if isinstance(content, Exception):
                logger.warning(f"Content fetch failed for {article.get('title', 'Unknown')}: {content}")
                content = None

            if content:
                analysis_tasks.append(
                    self._analyze_article_deeply(article, content, org_profile, persona)
                )
                articles_with_content.append(article)
            else:
                # No content available - add empty detailed_report
                article['detailed_report'] = {
                    "key_facts": [],
                    "notable_quotes": [],
                    "background_context": "",
                    "implications": "",
                    "talking_points": [],
                    "full_content_excerpt": "",
                    "error": "Content fetch failed"
                }

        # Execute all analyses in parallel
        if analysis_tasks:
            detailed_reports = await asyncio.gather(*analysis_tasks, return_exceptions=True)

            # Merge results back into articles
            for article, report in zip(articles_with_content, detailed_reports):
                if isinstance(report, Exception):
                    logger.warning(f"Analysis failed for {article.get('title', 'Unknown')}: {report}")
                    article['detailed_report'] = {
                        "key_facts": [],
                        "notable_quotes": [],
                        "background_context": "",
                        "implications": "",
                        "talking_points": [],
                        "full_content_excerpt": "",
                        "error": str(report)
                    }
                else:
                    article['detailed_report'] = report

        logger.info(f"Completed deep analysis enrichment for {len(articles)} articles")
        return articles

    def _build_overview_prompt(self, articles_data: List[Dict], date: datetime) -> str:
        """Build AI prompt for daily overview generation"""
        
        # Prepare article summaries for AI
        articles_summary = self._prepare_articles_for_prompt(articles_data, max_articles=20)
        
        return f"""
Create a Techmeme-style daily news overview for {date.strftime('%B %d, %Y')}.

ARTICLES DATA:
{articles_summary}

REQUIREMENTS:
- Generate 3-5 top stories in Techmeme style (concise, impactful headlines)
- Each story should have a compelling headline and 2-3 sentence summary
- Focus on the most significant, interesting, or trending stories
- Include brief topic descriptions that explain why each story matters
- Maintain journalistic objectivity while highlighting key insights

OUTPUT FORMAT (JSON):
{{
    "title": "Daily News Overview - {date.strftime('%B %d, %Y')}",
    "top_stories": [
        {{
            "headline": "Compelling headline that captures the essence",
            "summary": "2-3 sentence summary of the key points and implications",
            "primary_article_uri": "URI of the main article",
            "topic_description": "Why this story matters and its broader context",
            "related_article_uris": ["URI1", "URI2"]
        }}
    ]
}}

Focus on stories with:
- High impact or significance
- Broad interest or unique insights  
- Clear relevance to current events
- Good source credibility

Return ONLY the JSON response."""
    
    def _build_six_articles_analyst_prompt(self, articles_data: List[Dict], date: datetime, org_profile: Optional[Dict] = None, persona: str = "CEO", article_count: int = 6, starred_articles: Optional[List[str]] = None, user_id: Optional[int] = None, topic: Optional[str] = None) -> str:
        """Build AI prompt for six articles detailed analysis with organizational context and custom config"""

        # Prepare all articles for comprehensive analysis, marking starred ones
        starred_uris_set = set(starred_articles) if starred_articles else None
        articles_summary = self._prepare_articles_for_prompt(articles_data, max_articles=50, starred_uris=starred_uris_set)

        # Load custom configuration if user_id provided
        custom_config = None
        if user_id:
            try:
                custom_config = self.facade.get_six_articles_config(user_id)
                if custom_config:
                    logger.info(f"Loaded custom Six Articles config for user {user_id}")
            except Exception as e:
                logger.warning(f"Failed to load custom config for user {user_id}: {e}")

        # Define default persona-specific contexts
        default_persona_contexts = {
            "CEO": {
                "title": "CEO",
                "description": "executives (CEOs and senior decision-makers)",
                "priorities": "Regulation, enterprise adoption, scaling limits, market dynamics, security/safety, workforce impact, strategic partnerships",
                "risk_appetite": "Moderate (innovation with caution)",
                "focus": "business strategy, market positioning, competitive advantage, and regulatory compliance"
            },
            "CMO": {
                "title": "CMO",
                "description": "Chief Marketing Officers and marketing leaders",
                "priorities": "Market trends, customer behavior, brand impact, advertising innovation, customer experience, competitive positioning",
                "risk_appetite": "Moderate to High (innovation for competitive edge)",
                "focus": "marketing strategies, customer engagement, brand differentiation, and market opportunities"
            },
            "CTO": {
                "title": "CTO",
                "description": "Chief Technology Officers and technical leaders",
                "priorities": "Technical breakthroughs, infrastructure, scalability, development tools, architecture patterns, security vulnerabilities",
                "risk_appetite": "High (technical innovation and early adoption)",
                "focus": "technical architecture, development practices, technology stack decisions, and engineering excellence"
            },
            "CISO": {
                "title": "CISO",
                "description": "Chief Information Security Officers and security leaders",
                "priorities": "Security threats, vulnerabilities, compliance requirements, risk management, data protection, incident response",
                "risk_appetite": "Low to Moderate (security first, cautious adoption)",
                "focus": "security risks, compliance requirements, threat mitigation, and data protection"
            },
            "Custom": {
                "title": "Executive",
                "description": "senior executives and decision-makers",
                "priorities": "Strategic impact, innovation, risk management, competitive dynamics, organizational transformation",
                "risk_appetite": "Moderate (balanced approach to innovation and risk)",
                "focus": "strategic decisions, organizational impact, and business transformation"
            }
        }

        # Merge custom persona definitions with defaults if available
        persona_contexts = default_persona_contexts.copy()
        if custom_config and 'personas' in custom_config:
            for persona_key, custom_persona in custom_config['personas'].items():
                if persona_key in persona_contexts:
                    # Merge custom fields into default persona
                    persona_contexts[persona_key].update({
                        'priorities': custom_persona.get('priorities', persona_contexts[persona_key]['priorities']),
                        'risk_appetite': custom_persona.get('riskAppetite', persona_contexts[persona_key]['risk_appetite']),
                        'focus': custom_persona.get('focus', persona_contexts[persona_key]['focus'])
                    })

        # Get persona context or default to CEO
        persona_info = persona_contexts.get(persona, persona_contexts["CEO"])

        # Build audience profile from organizational data or use persona defaults
        if org_profile:
            audience_profile = self._build_audience_profile_from_org(org_profile, persona_info)
        else:
            audience_profile = f"""## Audience Defaults
- **Risk appetite**: {persona_info['risk_appetite']}
- **Priorities**: {persona_info['priorities']}
- **Time**: Will only read {article_count} items/day — each must add distinct value"""

        # Add starred articles instruction if provided
        starred_instruction = ""
        if starred_articles and len(starred_articles) > 0:
            starred_instruction = f"""

⭐ **STARRED ARTICLES - MANDATORY OUTPUT**:
The user has starred {len(starred_articles)} article(s) marked with ⭐ in the corpus below.
CRITICAL: Your JSON output array MUST include ALL starred articles - they are required.
- First, include all {len(starred_articles)} starred article(s) in your JSON response
- Then add {article_count - len(starred_articles)} more articles to reach exactly {article_count} total
- Return exactly {article_count} articles in your JSON array"""

        # Build dynamic topic label and interests based on topic and org_profile
        # This is computed first so it can be used in both custom and default prompts
        topic_label = "Articles"  # Default generic label
        topic_interests = "strategic business developments, industry trends, and emerging opportunities"  # Default generic

        if topic:
            # Use topic name as the label
            topic_label = f"{topic} Articles"
            # Map common topics to interest descriptions
            topic_interest_map = {
                "AI and Machine Learning": "AI's strategic, technical, and societal impacts",
                "Technology": "technological developments, digital transformation, and innovation",
                "Business": "market dynamics, competitive landscape, and business strategy",
                "Finance": "financial markets, investment trends, and economic indicators",
                "Healthcare": "healthcare innovations, regulatory changes, and industry developments",
                "Energy": "energy markets, sustainability initiatives, and industry transitions",
                "Cybersecurity": "security threats, vulnerabilities, compliance requirements, and risk management",
            }
            topic_interests = topic_interest_map.get(topic, f"{topic.lower()} developments, trends, and strategic implications")

        if org_profile:
            # Override with org-specific focus if available
            org_interests = []
            if org_profile.get('strategic_priorities'):
                org_interests.extend(org_profile.get('strategic_priorities', []))
            if org_profile.get('key_concerns'):
                org_interests.extend(org_profile.get('key_concerns', []))
            if org_interests:
                topic_interests = ', '.join(org_interests[:5])  # Limit to top 5 interests
            # Add industry context if available
            if org_profile.get('industry'):
                topic_label = f"{org_profile.get('industry', 'Industry')} Articles"

        # Use custom prompt template if provided, otherwise use default
        if custom_config and custom_config.get('systemPrompt'):
            # Replace placeholders in custom prompt
            custom_prompt = custom_config['systemPrompt']
            custom_prompt = custom_prompt.replace('{persona}', persona_info['title'])
            custom_prompt = custom_prompt.replace('{article_count}', str(article_count))
            custom_prompt = custom_prompt.replace('{topic_label}', topic_label)
            custom_prompt = custom_prompt.replace('{topic_interests}', topic_interests)
            custom_prompt = custom_prompt.replace('{persona_description}', persona_info['description'])
            custom_prompt = custom_prompt.replace('{persona_focus}', persona_info['focus'])
            custom_prompt = custom_prompt.replace('{starred_instruction}', starred_instruction)
            custom_prompt = custom_prompt.replace('{audience_profile}', audience_profile)
            custom_prompt = custom_prompt.replace('{articles_summary}', articles_summary)
            logger.info(f"Using custom prompt template for user {user_id}")
            return custom_prompt

        # Default prompt template
        return f"""🎯 {persona_info['title']} Daily Top-{article_count} {topic_label} — Analyst Prompt

You are an analyst selecting the {article_count} most important articles published in the last 24 hours for {persona_info['description']} interested in {topic_interests}, with specific focus on {persona_info['focus']}.
{starred_instruction}

{audience_profile}

## Selection Rules
Choose exactly {article_count} articles from the provided corpus (news, filings, research, regulator posts). Each must score high on at least two:
1) Strategic relevance, 2) Novelty, 3) Credibility, 4) Representativeness (captures a bigger debate/trend).

- **Diversity**: Cover ≥3 domains (e.g., policy, business/market, tech/R&D, workforce/society).
- **No redundancy**: Don't select multiple pieces on the same event unless they provide non-overlapping value (e.g., a filing + a data-driven analysis).
- **Recency**: Past 24 hours only.

## Article Corpus
{articles_summary}

## EXAMPLE OUTPUT (you must follow this exact structure):
[
  {{
    "title": "EU AI Act enforcement begins with first company fines (Reuters, 2025-09-15, Sarah Johnson)",
    "source": "Reuters",
    "date": "2025-09-15",
    "url": "https://reuters.com/technology/eu-ai-act-enforcement-begins",
    "executive_takeaway": "EU begins AI Act enforcement with €50M fines, affecting global AI deployment timelines.",
    "summary": "European regulators issued first AI Act penalties totaling €50 million to three companies for non-compliance with transparency requirements. The enforcement covers foundation models and high-risk AI systems deployed after August 2025.",
    "strategic_relevance": "Sets precedent for global AI regulation enforcement, requiring immediate compliance review for any EU operations. Could influence similar regulatory approaches in other jurisdictions and affect AI deployment strategies worldwide.",
    "time_horizon": "Immediate",
    "risk_opportunity": "risk",
    "signal_strength": "strong",
    "executive_action": [
      "Review EU AI Act compliance for all AI systems in European markets",
      "Assess potential regulatory risk exposure in other jurisdictions"
    ],
    "category": "policy",
    "scores": {{"relevance": 5, "novelty": 4, "credibility": 5, "representativeness": 5}}
  }}
]

## What to Output per Article

**title** — Full headline with source and date: "Headline (Source, YYYY-MM-DD, Author)"
**source** — Publisher name (e.g., "Reuters")
**date** — YYYY-MM-DD
**url** — Plain canonical URL (no markdown, no tracking params)
**executive_takeaway** — 1 sentence: the critical gist for a CEO in ~15 words
**summary** — 2–3 sentences of core facts/developments
**strategic_relevance** — 1 short paragraph on why this matters (policy, competition, tech, workforce, risk posture)
**time_horizon** — Immediate (0–6m) | Medium (6–18m) | Long-term (18m+)
**risk_opportunity** — "risk" | "opportunity" | "mixed" + brief rationale
**signal_strength** — "weak" | "moderate" | "strong" with a short justification
**executive_action** — Array of 1–2 bullets: what the reader should watch, decide, or delegate now, within their own remit. Never a directive to governments, regulators, or third parties the reader does not control.
**category** — "policy" | "market" | "tech" | "workforce" | "security" | "society"
**scores** — Optional scoring object: {{"relevance": 0-5, "novelty": 0-5, "credibility": 0-5, "representativeness": 0-5}}

## REQUIRED JSON OUTPUT FORMAT
You MUST return exactly this JSON structure with these exact field names:

[
  {{
    "id": "The ID line of the article you picked, copied exactly from the corpus (e.g. a7)",
    "uri": "The URI of that same article, copied character for character from the corpus",
    "title": "Full headline (Source, YYYY-MM-DD, Author if available)",
    "source": "Publisher name only",
    "date": "YYYY-MM-DD",
    "executive_takeaway": "One sentence under 20 words with critical CEO insight",
    "summary": "2-3 sentences of core facts and developments",
    "strategic_relevance": "One paragraph on why this matters for executive decisions",
    "time_horizon": "Immediate",
    "risk_opportunity": "risk",
    "signal_strength": "strong",
    "executive_action": [
      "First actionable item for executives",
      "Second actionable item if relevant"
    ],
    "category": "policy",
    "scores": {{"relevance": 5, "novelty": 4, "credibility": 5, "representativeness": 4}}
  }}
]

MANDATORY FIELD REQUIREMENTS:
- id and uri: Copy both from the corpus entry you picked, exactly as written. Never invent, shorten or edit them. Several corpus URIs differ by only one or two characters, so check every character.
- title: Must include source and date in parentheses
- executive_takeaway: Must be under 20 words, one sentence
- time_horizon: Must be exactly "Immediate", "Medium", or "Long-term"
- risk_opportunity: Must be exactly "risk", "opportunity", or "mixed"
- signal_strength: Must be exactly "weak", "moderate", or "strong"
- category: Must be exactly one of "policy", "market", "tech", "workforce", "security", "society"
- executive_action: Must be array of 1-2 short action items

## Style & Constraints
- Be concise but analytical; each field <100 words (takeaway ≤ 20 words).
- Prefer primary reporting and regulator/court/filing documents over PR or opinion.
- No duplicates, no filler, no hype words.
- Never edit the uri field, not even to strip tracking parameters - it must match the corpus exactly.
- If multiple sources cover the same development, pick the most authoritative or the one with new data.

CRITICAL OUTPUT REQUIREMENTS:
- Your response MUST start with [ and end with ]
- Return ONLY a valid JSON array - NO other text
- No markdown formatting (no ```json blocks)
- No explanatory text, comments, or notes
- Ensure all strings are properly escaped with \\"
- Do not include any text like "Here are the six articles" or similar
- Your entire response should be parseable by JSON.parse()

DO NOT USE THESE OLD FIELD NAMES:
- why_interesting (use strategic_relevance instead)
- devils_advocate (remove this entirely)
- perspectives (remove this entirely)

ONLY USE THE NEW FIELD NAMES SPECIFIED ABOVE:
executive_takeaway, strategic_relevance, time_horizon, risk_opportunity, signal_strength, executive_action, category, scores

START YOUR RESPONSE WITH [ AND END WITH ] - NOTHING ELSE."""

    def _build_audience_profile_from_org(self, org_profile: Dict, persona_info: Optional[Dict] = None) -> str:
        """Build audience profile section from organizational profile data, optionally enhanced with persona context"""

        # Map risk tolerance
        risk_mapping = {
            'low': 'Conservative (prioritizes stability and proven solutions)',
            'medium': 'Moderate (balanced between innovation and caution)',
            'high': 'Aggressive (embraces high-risk, high-reward opportunities)'
        }

        # Map innovation appetite
        innovation_mapping = {
            'conservative': 'Conservative (adopts proven technologies)',
            'moderate': 'Moderate (selective early adoption)',
            'aggressive': 'Aggressive (cutting-edge technology adoption)'
        }

        # Build strategic interests from key concerns and priorities
        strategic_interests = []
        strategic_interests.extend(org_profile.get('key_concerns', []))
        strategic_interests.extend(org_profile.get('strategic_priorities', []))

        # Add persona-specific priorities if available
        if persona_info and 'priorities' in persona_info:
            persona_priorities = [p.strip() for p in persona_info['priorities'].split(',')]
            strategic_interests.extend(persona_priorities)

        # Add default AI interests if none specified
        if not strategic_interests:
            strategic_interests = ['AI regulation', 'enterprise adoption', 'market shifts', 'workforce impact', 'security & safety']

        # Remove duplicates while preserving order
        seen = set()
        unique_interests = []
        for interest in strategic_interests:
            if interest.lower() not in seen:
                seen.add(interest.lower())
                unique_interests.append(interest)

        profile_text = f"""## Audience Profile ({org_profile.get('name', 'Organization')})
- **Organization**: {org_profile.get('name', 'Unknown')} ({org_profile.get('organization_type', 'General')})
- **Industry**: {org_profile.get('industry', 'General')}
- **Region**: {org_profile.get('region', 'Global')}
- **Risk Appetite**: {risk_mapping.get(org_profile.get('risk_tolerance', 'medium'), 'Moderate')}
- **Innovation Appetite**: {innovation_mapping.get(org_profile.get('innovation_appetite', 'moderate'), 'Moderate')}
- **Strategic Interests**: {', '.join(unique_interests)}
- **Key Stakeholders**: {', '.join(org_profile.get('stakeholder_focus', ['General stakeholders']))}
- **Decision Making**: {org_profile.get('decision_making_style', 'Collaborative')} approach"""

        # Add persona focus if available
        if persona_info and 'focus' in persona_info:
            profile_text += f"\n- **Persona Focus**: {persona_info['focus']}"

        # Add custom context if available
        if org_profile.get('custom_context'):
            profile_text += f"\n- **Additional Context**: {org_profile.get('custom_context')}"

        # Add competitive and regulatory context
        if org_profile.get('competitive_landscape'):
            profile_text += f"\n- **Competitive Focus**: {', '.join(org_profile.get('competitive_landscape'))}"

        if org_profile.get('regulatory_environment'):
            profile_text += f"\n- **Regulatory Concerns**: {', '.join(org_profile.get('regulatory_environment'))}"

        return profile_text

    def _build_enhanced_six_articles_analyst_prompt(self, articles_data: List[Dict], articles_with_bias: List[Dict], articles_by_source: Dict, date: datetime, org_profile: Optional[Dict] = None, persona: str = "CEO", article_count: int = 6, starred_articles: Optional[List[str]] = None, user_id: Optional[int] = None, topic: Optional[str] = None) -> str:
        """Build enhanced AI prompt that considers related articles and political leanings with custom config"""

        # Prepare all articles for analysis, marking starred ones
        starred_uris_set = set(starred_articles) if starred_articles else None
        articles_summary = self._prepare_articles_for_prompt(articles_data, max_articles=50, starred_uris=starred_uris_set)

        # Prepare bias analysis context
        bias_context = ""
        if articles_with_bias:
            bias_breakdown = {}
            for article in articles_with_bias:
                bias = article.get('bias', 'Unknown')
                if bias not in bias_breakdown:
                    bias_breakdown[bias] = []
                bias_breakdown[bias].append(f"- {article.get('title', 'Untitled')} ({article.get('news_source', 'Unknown')})")

            bias_context = "\n## Political Bias Context Available\n"
            for bias, articles_list in bias_breakdown.items():
                bias_context += f"\n**{bias} Sources:**\n" + "\n".join(articles_list[:3]) + "\n"

        # Prepare source grouping context
        source_context = ""
        if len(articles_by_source) > 1:
            source_context = "\n## Source Distribution\n"
            for source, source_articles in articles_by_source.items():
                if len(source_articles) > 1:
                    source_context += f"- {source}: {len(source_articles)} articles\n"

        # Load custom configuration if user_id provided (same logic as simple prompt builder)
        custom_config = None
        if user_id:
            try:
                custom_config = self.facade.get_six_articles_config(user_id)
                if custom_config:
                    logger.info(f"Loaded custom Six Articles config for user {user_id} (enhanced prompt)")
            except Exception as e:
                logger.warning(f"Failed to load custom config for user {user_id}: {e}")

        # Define default persona-specific contexts
        default_persona_contexts = {
            "CEO": {
                "title": "CEO",
                "description": "executives (CEOs and senior decision-makers)",
                "priorities": "Regulation, enterprise adoption, scaling limits, market dynamics, security/safety, workforce impact, strategic partnerships",
                "risk_appetite": "Moderate (innovation with caution)",
                "focus": "business strategy, market positioning, competitive advantage, and regulatory compliance"
            },
            "CMO": {
                "title": "CMO",
                "description": "Chief Marketing Officers and marketing leaders",
                "priorities": "Market trends, customer behavior, brand impact, advertising innovation, customer experience, competitive positioning",
                "risk_appetite": "Moderate to High (innovation for competitive edge)",
                "focus": "marketing strategies, customer engagement, brand differentiation, and market opportunities"
            },
            "CTO": {
                "title": "CTO",
                "description": "Chief Technology Officers and technical leaders",
                "priorities": "Technical breakthroughs, infrastructure, scalability, development tools, architecture patterns, security vulnerabilities",
                "risk_appetite": "High (technical innovation and early adoption)",
                "focus": "technical architecture, development practices, technology stack decisions, and engineering excellence"
            },
            "CISO": {
                "title": "CISO",
                "description": "Chief Information Security Officers and security leaders",
                "priorities": "Security threats, vulnerabilities, compliance requirements, risk management, data protection, incident response",
                "risk_appetite": "Low to Moderate (security first, cautious adoption)",
                "focus": "security risks, compliance requirements, threat mitigation, and data protection"
            },
            "Custom": {
                "title": "Executive",
                "description": "senior executives and decision-makers",
                "priorities": "Strategic impact, innovation, risk management, competitive dynamics, organizational transformation",
                "risk_appetite": "Moderate (balanced approach to innovation and risk)",
                "focus": "strategic decisions, organizational impact, and business transformation"
            }
        }

        # Merge custom persona definitions with defaults if available
        persona_contexts = default_persona_contexts.copy()
        if custom_config and 'personas' in custom_config:
            for persona_key, custom_persona in custom_config['personas'].items():
                if persona_key in persona_contexts:
                    # Merge custom fields into default persona
                    persona_contexts[persona_key].update({
                        'priorities': custom_persona.get('priorities', persona_contexts[persona_key]['priorities']),
                        'risk_appetite': custom_persona.get('riskAppetite', persona_contexts[persona_key]['risk_appetite']),
                        'focus': custom_persona.get('focus', persona_contexts[persona_key]['focus'])
                    })

        # Get persona context or default to CEO
        persona_info = persona_contexts.get(persona, persona_contexts["CEO"])

        # Build audience profile from organizational data or use persona defaults
        if org_profile:
            audience_profile = self._build_audience_profile_from_org(org_profile, persona_info)
        else:
            audience_profile = f"""## Audience Defaults
- **Risk appetite**: {persona_info['risk_appetite']}
- **Priorities**: {persona_info['priorities']}
- **Time**: Will only read {article_count} items/day — each must add distinct value"""

        # Add starred articles instruction if provided
        starred_instruction = ""
        if starred_articles and len(starred_articles) > 0:
            starred_instruction = f"""

⭐ **STARRED ARTICLES - MANDATORY OUTPUT**:
The user has starred {len(starred_articles)} article(s) marked with ⭐ in the corpus below.
CRITICAL: Your JSON output array MUST include ALL starred articles - they are required.
- First, include all {len(starred_articles)} starred article(s) in your JSON response
- Then add {article_count - len(starred_articles)} more articles to reach exactly {article_count} total
- Return exactly {article_count} articles in your JSON array"""

        # Build dynamic topic label and interests based on topic and org_profile
        # This is computed first so it can be used in both custom and default prompts
        topic_label = "Articles"  # Default generic label
        topic_interests = "strategic business developments, industry trends, and emerging opportunities"  # Default generic

        if topic:
            # Use topic name as the label
            topic_label = f"{topic} Articles"
            # Map common topics to interest descriptions
            topic_interest_map = {
                "AI and Machine Learning": "AI's strategic, technical, and societal impacts",
                "Technology": "technological developments, digital transformation, and innovation",
                "Business": "market dynamics, competitive landscape, and business strategy",
                "Finance": "financial markets, investment trends, and economic indicators",
                "Healthcare": "healthcare innovations, regulatory changes, and industry developments",
                "Energy": "energy markets, sustainability initiatives, and industry transitions",
                "Cybersecurity": "security threats, vulnerabilities, compliance requirements, and risk management",
            }
            topic_interests = topic_interest_map.get(topic, f"{topic.lower()} developments, trends, and strategic implications")

        if org_profile:
            # Override with org-specific focus if available
            org_interests = []
            if org_profile.get('strategic_priorities'):
                org_interests.extend(org_profile.get('strategic_priorities', []))
            if org_profile.get('key_concerns'):
                org_interests.extend(org_profile.get('key_concerns', []))
            if org_interests:
                topic_interests = ', '.join(org_interests[:5])  # Limit to top 5 interests
            # Add industry context if available
            if org_profile.get('industry'):
                topic_label = f"{org_profile.get('industry', 'Industry')} Articles"

        # Use custom prompt template if provided, otherwise use default
        if custom_config and custom_config.get('systemPrompt'):
            # Replace placeholders in custom prompt (including enhanced-specific context)
            custom_prompt = custom_config['systemPrompt']
            custom_prompt = custom_prompt.replace('{persona}', persona_info['title'])
            custom_prompt = custom_prompt.replace('{article_count}', str(article_count))
            custom_prompt = custom_prompt.replace('{topic_label}', topic_label)
            custom_prompt = custom_prompt.replace('{topic_interests}', topic_interests)
            custom_prompt = custom_prompt.replace('{persona_description}', persona_info['description'])
            custom_prompt = custom_prompt.replace('{persona_focus}', persona_info['focus'])
            custom_prompt = custom_prompt.replace('{starred_instruction}', starred_instruction)
            custom_prompt = custom_prompt.replace('{audience_profile}', audience_profile)
            custom_prompt = custom_prompt.replace('{articles_summary}', articles_summary)
            custom_prompt = custom_prompt.replace('{bias_context}', bias_context)
            custom_prompt = custom_prompt.replace('{source_context}', source_context)
            logger.info(f"Using custom prompt template for user {user_id} (enhanced with bias/source context)")
            return custom_prompt

        # Default enhanced prompt template
        return f"""🎯 {persona_info['title']} Daily Top-{article_count} {topic_label} — Analyst Prompt

You are an analyst selecting the {article_count} most important articles published in the last 24 hours for {persona_info['description']} interested in {topic_interests}, with specific focus on {persona_info['focus']}.
{starred_instruction}

{audience_profile}

## Selection Rules
Choose exactly {article_count} articles from the provided corpus (news, filings, research, regulator posts). Each must score high on at least two:
1) Strategic relevance, 2) Novelty, 3) Credibility, 4) Representativeness (captures a bigger debate/trend).

- **Diversity**: Cover ≥3 domains (e.g., policy, business/market, tech/R&D, workforce/society).
- **No redundancy**: Don't select multiple pieces on the same event unless they provide non-overlapping value (e.g., a filing + a data-driven analysis).
- **Recency**: Past 24 hours only.

## Article Corpus
{articles_summary}

## EXAMPLE OUTPUT (you must follow this exact structure):
[
  {{
    "title": "EU AI Act enforcement begins with first company fines (Reuters, 2025-09-15, Sarah Johnson)",
    "source": "Reuters",
    "date": "2025-09-15",
    "url": "https://reuters.com/technology/eu-ai-act-enforcement-begins",
    "executive_takeaway": "EU begins AI Act enforcement with €50M fines, affecting global AI deployment timelines.",
    "summary": "European regulators issued first AI Act penalties totaling €50 million to three companies for non-compliance with transparency requirements. The enforcement covers foundation models and high-risk AI systems deployed after August 2025.",
    "strategic_relevance": "Sets precedent for global AI regulation enforcement, requiring immediate compliance review for any EU operations. Could influence similar regulatory approaches in other jurisdictions and affect AI deployment strategies worldwide.",
    "time_horizon": "Immediate",
    "risk_opportunity": "risk",
    "signal_strength": "strong",
    "executive_action": [
      "Review EU AI Act compliance for all AI systems in European markets",
      "Assess potential regulatory risk exposure in other jurisdictions"
    ],
    "category": "policy",
    "scores": {{"relevance": 5, "novelty": 4, "credibility": 5, "representativeness": 5}}
  }}
]

## What to Output per Article

**title** — Full headline with source and date: "Headline (Source, YYYY-MM-DD, Author)"
**source** — Publisher name (e.g., "Reuters")
**date** — YYYY-MM-DD
**url** — Plain canonical URL (no markdown, no tracking params)
**executive_takeaway** — 1 sentence: the critical gist for a CEO in ~15 words
**summary** — 2–3 sentences of core facts/developments
**strategic_relevance** — 1 short paragraph on why this matters (policy, competition, tech, workforce, risk posture)
**time_horizon** — Immediate (0–6m) | Medium (6–18m) | Long-term (18m+)
**risk_opportunity** — "risk" | "opportunity" | "mixed" + brief rationale
**signal_strength** — "weak" | "moderate" | "strong" with a short justification
**executive_action** — Array of 1–2 bullets: what the reader should watch, decide, or delegate now, within their own remit. Never a directive to governments, regulators, or third parties the reader does not control.
**category** — "policy" | "market" | "tech" | "workforce" | "security" | "society"
**scores** — Optional scoring object: {{"relevance": 0-5, "novelty": 0-5, "credibility": 0-5, "representativeness": 0-5}}

## REQUIRED JSON OUTPUT FORMAT
You MUST return exactly this JSON structure with these exact field names:

[
  {{
    "id": "The ID line of the article you picked, copied exactly from the corpus (e.g. a7)",
    "uri": "The URI of that same article, copied character for character from the corpus",
    "title": "Full headline (Source, YYYY-MM-DD, Author if available)",
    "source": "Publisher name only",
    "date": "YYYY-MM-DD",
    "executive_takeaway": "One sentence under 20 words with critical CEO insight",
    "summary": "2-3 sentences of core facts and developments",
    "strategic_relevance": "One paragraph on why this matters for executive decisions",
    "time_horizon": "Immediate",
    "risk_opportunity": "risk",
    "signal_strength": "strong",
    "executive_action": [
      "First actionable item for executives",
      "Second actionable item if relevant"
    ],
    "category": "policy",
    "scores": {{"relevance": 5, "novelty": 4, "credibility": 5, "representativeness": 4}}
  }}
]

MANDATORY FIELD REQUIREMENTS:
- id and uri: Copy both from the corpus entry you picked, exactly as written. Never invent, shorten or edit them. Several corpus URIs differ by only one or two characters, so check every character.
- title: Must include source and date in parentheses
- executive_takeaway: Must be under 20 words, one sentence
- time_horizon: Must be exactly "Immediate", "Medium", or "Long-term"
- risk_opportunity: Must be exactly "risk", "opportunity", or "mixed"
- signal_strength: Must be exactly "weak", "moderate", or "strong"
- category: Must be exactly one of "policy", "market", "tech", "workforce", "security", "society"
- executive_action: Must be array of 1-2 short action items

## Style & Constraints
- Be concise but analytical; each field <100 words (takeaway ≤ 20 words).
- Prefer primary reporting and regulator/court/filing documents over PR or opinion.
- No duplicates, no filler, no hype words.
- Never edit the uri field, not even to strip tracking parameters - it must match the corpus exactly.
- If multiple sources cover the same development, pick the most authoritative or the one with new data.

CRITICAL OUTPUT REQUIREMENTS:
- Your response MUST start with [ and end with ]
- Return ONLY a valid JSON array - NO other text
- No markdown formatting (no ```json blocks)
- No explanatory text, comments, or notes
- Ensure all strings are properly escaped with \\"
- Do not include any text like "Here are the six articles" or similar
- Your entire response should be parseable by JSON.parse()

DO NOT USE THESE OLD FIELD NAMES:
- why_interesting (use strategic_relevance instead)
- devils_advocate (remove this entirely)
- perspectives (remove this entirely)

ONLY USE THE NEW FIELD NAMES SPECIFIED ABOVE:
executive_takeaway, strategic_relevance, time_horizon, risk_opportunity, signal_strength, executive_action, category, scores

START YOUR RESPONSE WITH [ AND END WITH ] - NOTHING ELSE."""

    def _prepare_articles_for_prompt(self, articles_data: List[Dict], max_articles: int = 50, starred_uris: Optional[set] = None) -> str:
        """Prepare articles data for AI prompt, optionally marking starred articles"""

        articles_text = []
        for i, article in enumerate(articles_data[:max_articles]):
            bias_info = f"Bias: {article.get('bias', 'Unknown')}" if article.get('bias') else ""
            factuality_info = f"Factuality: {article.get('factual_reporting', 'Unknown')}" if article.get('factual_reporting') else ""

            # Mark starred articles with ⭐
            article_uri = article.get('uri', '')
            starred_marker = "⭐ STARRED - " if starred_uris and article_uri in starred_uris else ""

            article_text = f"""
{starred_marker}Article {i+1}:
ID: a{i}
URI: {article_uri}
Title: {article.get('title', '')}
Source: {article.get('news_source', '')} {bias_info} {factuality_info}
Published: {article.get('publication_date', '')}
Category: {article.get('category', '')}
Summary: {article.get('summary', '')[:300]}...
Sentiment: {article.get('sentiment', '')}
Time to Impact: {article.get('time_to_impact', '')}
Tags: {article.get('tags', '')}
"""
            articles_text.append(article_text.strip())

        return "\n\n".join(articles_text)

    # Shortest normalised title prefix trusted to identify one corpus article
    TITLE_MATCH_MIN_CHARS = 40

    @staticmethod
    def _normalize_title_for_match(title: str) -> str:
        """Strip case, punctuation and spacing so an echoed title can be matched to the corpus."""
        return re.sub(r'[^a-z0-9]+', '', (title or '').lower())

    def _match_title_to_corpus(self, title: str, title_map: Dict[str, str]) -> Optional[str]:
        """Find the one corpus article a selected title names, or None.

        Used only to check a pick against its id: a title that names a
        different corpus article than the id makes the pick a mismatch. It
        never resolves a pick by itself. The echoed title is usually the
        corpus title plus a "(Source, date, author)" suffix, so the whole
        title is tried first, then the shared prefix; an ambiguous title
        names nothing.
        """
        title_key = self._normalize_title_for_match(title)
        if not title_key:
            return None
        if title_key in title_map:
            return title_map[title_key]
        if len(title_key) < self.TITLE_MATCH_MIN_CHARS:
            return None
        candidates = {
            uri for corpus_key, uri in title_map.items()
            if len(corpus_key) >= self.TITLE_MATCH_MIN_CHARS
            and (corpus_key.startswith(title_key[:self.TITLE_MATCH_MIN_CHARS])
                 or title_key.startswith(corpus_key[:self.TITLE_MATCH_MIN_CHARS]))
        }
        return candidates.pop() if len(candidates) == 1 else None

    #: Why a pick was not resolved. Stored on the pick under ``_unresolved_reason``.
    UNRESOLVED_MISMATCH = "selection_mismatch"
    UNRESOLVED_NO_MATCH = "no_match"
    UNRESOLVED_DUPLICATE = "duplicate_pick"

    def _resolve_selected_articles(self, selected: List[Dict], articles_data: List[Dict],
                                   max_articles: int = 50) -> Tuple[List[Dict], List[Dict]]:
        """Map each pick the model returned to one corpus article, by its id.

        The corpus is presented with one stable identifier per article
        (``a0``, ``a1``, ...) and the model is asked to return only that. A
        valid id is the pick. If the model also echoed a uri or a title and
        that names a different corpus article, the pick is rejected as a
        ``selection_mismatch`` rather than settled by guessing; the caller
        asks once more and then skips the slot. With no valid id, only an
        exact uri (with or without its query string) resolves. A title never
        resolves a pick on its own: syndicated copy shares headlines, and a
        title match once attached a write-up to the wrong outlet.

        Sets ``uri`` on every resolved pick. Returns ``(resolved,
        unresolved)``; each unresolved pick carries ``_unresolved_reason``.
        """
        corpus = articles_data[:max_articles]

        id_map = {}
        uri_map = {}
        base_uri_map = {}
        title_map = {}
        ambiguous_titles = set()
        for i, article in enumerate(corpus):
            uri = article.get('uri')
            if not uri:
                continue
            id_map[f"a{i}"] = uri
            uri_map[uri] = uri
            base_uri_map[uri.split('?')[0]] = uri
            title_key = self._normalize_title_for_match(article.get('title', ''))
            if title_key:
                if title_key in title_map and title_map[title_key] != uri:
                    ambiguous_titles.add(title_key)
                title_map.setdefault(title_key, uri)
        for key in ambiguous_titles:
            title_map.pop(key, None)

        resolved = []
        unresolved = []
        claimed_uris = set()

        for article in selected:
            # The model sometimes returns 'url' instead of 'uri' - accept both
            if not article.get('uri') and article.get('url'):
                article['uri'] = article.get('url')
            article_uri = str(article.get('uri', '') or '')
            article_id = str(article.get('id', '') or '').strip().lower()
            article.pop('_unresolved_reason', None)

            matched_uri = None
            how = None
            uri_says = uri_map.get(article_uri) or base_uri_map.get(article_uri.split('?')[0])

            if article_id and article_id in id_map:
                matched_uri = id_map[article_id]
                how = f"id {article_id}"
                title_says = self._match_title_to_corpus(article.get('title', ''), title_map)
                if uri_says and uri_says != matched_uri:
                    logger.info("Selection rejected: id %s names %s but uri names %s",
                                article_id, matched_uri, uri_says)
                    article['_unresolved_reason'] = self.UNRESOLVED_MISMATCH
                    matched_uri = None
                elif title_says and title_says != matched_uri:
                    logger.info("Selection rejected: id %s names %s but title names %s",
                                article_id, matched_uri, title_says)
                    article['_unresolved_reason'] = self.UNRESOLVED_MISMATCH
                    matched_uri = None
            elif uri_says:
                matched_uri = uri_says
                if matched_uri != article_uri:
                    how = "URI without query params"
                if article_id:
                    logger.info("Selected article id %s is not in the corpus; resolved by uri %s",
                                article_id, matched_uri)

            if matched_uri and matched_uri in claimed_uris:
                # Two picks landing on one corpus article would put the same
                # story in the briefing twice under two different write-ups.
                logger.warning(
                    "Two selected articles resolved to %s; dropping the later one "
                    "(title: %s)", matched_uri, article.get('title', 'Unknown'),
                )
                article['_unresolved_reason'] = self.UNRESOLVED_DUPLICATE
                matched_uri = None

            if matched_uri:
                if how and matched_uri != article_uri:
                    logger.info(f"Resolved selected article by {how}: {article_uri or '(no uri)'} -> {matched_uri}")
                article['uri'] = matched_uri
                claimed_uris.add(matched_uri)
                resolved.append(article)
            else:
                article.setdefault('_unresolved_reason', self.UNRESOLVED_NO_MATCH)
                unresolved.append(article)
                if article['_unresolved_reason'] == self.UNRESOLVED_NO_MATCH:
                    logger.warning(
                        f"Could not match selected article to the corpus: id={article_id or 'none'} "
                        f"uri={article_uri or 'none'} (title: {article.get('title', 'Unknown')})"
                    )

        return resolved, unresolved

    @staticmethod
    def _count_selection_mismatches(*unresolved_lists: List[Dict]) -> int:
        """How many picks were rejected because their id and echoed uri or
        title disagreed. Recorded on the service as
        ``last_selection_mismatches`` for the report metadata."""
        n = 0
        for lst in unresolved_lists:
            n += sum(1 for a in (lst or []) if a.get('_unresolved_reason') == NewsFeedService.UNRESOLVED_MISMATCH)
        return n

    def _parse_overview_response(self, response_text: str) -> Dict[str, Any]:
        """Parse AI response for overview"""
        try:
            # Extract JSON from response
            json_start = response_text.find('{')
            json_end = response_text.rfind('}') + 1
            if json_start >= 0 and json_end > json_start:
                json_str = response_text[json_start:json_end]
                return json.loads(json_str)
        except json.JSONDecodeError as e:
            logger.error(f"Error parsing overview JSON: {e}")
        
        # Fallback structure
        return {
            "title": f"Daily News Overview",
            "top_stories": []
        }
    
    def _parse_six_articles_response(self, response_text: str) -> List[Dict[str, Any]]:
        """Parse AI response for six articles report with robust error handling"""
        try:
            # Clean the response text
            response_text = response_text.strip()
            logger.debug(f"Parsing response text of length: {len(response_text)}")
            
            # Try multiple parsing strategies
            import re
            
            # Strategy 0: Check if response starts with explanatory text and remove it
            if not response_text.startswith('[') and not response_text.startswith('{'):
                # Look for the start of JSON after any explanatory text
                json_start_patterns = [
                    r'(?:Here is|Here are|Below is|Below are).*?(\[.*\])',
                    r'(?:The six articles|Six articles|Articles).*?(\[.*\])',
                    r'^.*?(\[.*\])(?:\s*$|$)',  # Any text followed by JSON array
                ]
                
                for pattern in json_start_patterns:
                    match = re.search(pattern, response_text, re.DOTALL | re.IGNORECASE)
                    if match:
                        potential_json = match.group(1)
                        logger.debug(f"Found potential JSON after explanatory text: {potential_json[:100]}...")
                        try:
                            result = json.loads(potential_json)
                            if isinstance(result, list):
                                logger.info(f"Successfully parsed JSON after removing explanatory text: {len(result)} articles")
                                return result
                        except json.JSONDecodeError:
                            continue
            
            # Strategy 1: Look for JSON array in code blocks
            json_match = re.search(r'```json\s*(\[.*?\])\s*```', response_text, re.DOTALL)
            if json_match:
                json_str = json_match.group(1)
                logger.debug("Found JSON in code block, attempting to parse")
                try:
                    result = json.loads(json_str)
                    logger.info(f"Successfully parsed JSON from code block: {len(result)} articles")
                    return result
                except json.JSONDecodeError as e:
                    logger.debug(f"Code block JSON parse failed: {e}")
            
            # Strategy 2: Look for JSON object with articles array
            json_match = re.search(r'(\{.*?"articles"\s*:\s*\[.*?\].*?\})', response_text, re.DOTALL)
            if json_match:
                json_str = json_match.group(1)
                logger.debug("Found JSON object with articles array, attempting to parse")
                try:
                    result = json.loads(json_str)
                    if 'articles' in result and isinstance(result['articles'], list):
                        logger.info(f"Successfully parsed JSON object with articles array: {len(result['articles'])} articles")
                        return result['articles']
                except json.JSONDecodeError as e:
                    logger.debug(f"JSON object parse failed: {e}")
            
            # Strategy 3: Look for plain JSON array
            json_match = re.search(r'(\[.*?\])', response_text, re.DOTALL)
            if json_match:
                json_str = json_match.group(1)
                logger.debug("Found JSON array, attempting to parse")
                try:
                    result = json.loads(json_str)
                    logger.info(f"Successfully parsed plain JSON array: {len(result)} articles")
                    return result
                except json.JSONDecodeError as e:
                    logger.debug(f"Plain JSON parse failed: {e}")
            
            # Strategy 4: Extract JSON array from response (original method with better cleaning)
            json_start = response_text.find('[')
            json_end = response_text.rfind(']') + 1
            if json_start >= 0 and json_end > json_start:
                json_str = response_text[json_start:json_end]
                logger.debug("Found JSON boundaries, cleaning and parsing")
                logger.debug(f"Raw JSON string first 100 chars: {json_str[:100]}")
                
                # More aggressive cleaning
                json_str = json_str.replace('\n', ' ').replace('\t', ' ').replace('\r', ' ')
                # Remove trailing commas before closing brackets/braces
                json_str = re.sub(r',(\s*[}\]])', r'\1', json_str)
                # Fix common quote issues
                json_str = re.sub(r'(["\'])\s*\n\s*(["\'])', r'\1 \2', json_str)
                # Remove any non-printable characters
                json_str = re.sub(r'[\x00-\x1f\x7f-\x9f]', ' ', json_str)
                # Fix multiple spaces
                json_str = re.sub(r'\s+', ' ', json_str)
                
                logger.debug(f"Cleaned JSON string first 100 chars: {json_str[:100]}")
                
                try:
                    result = json.loads(json_str)
                    logger.info(f"Successfully parsed cleaned JSON: {len(result)} articles")
                    return result
                except json.JSONDecodeError as e:
                    logger.warning(f"Cleaned JSON parse failed at position {e.pos}: {e}")
                    logger.warning(f"Failed JSON around error position: {json_str[max(0, e.pos-50):e.pos+50]}")
                    logger.debug(f"Full failed JSON string: {json_str}")
            
            # Strategy 5: Try to extract individual article objects
            logger.debug("Attempting to extract individual article objects")
            article_pattern = r'\{\s*"title"[^}]*\}'
            article_matches = re.findall(article_pattern, response_text, re.DOTALL)
            if article_matches:
                logger.debug(f"Found {len(article_matches)} potential article objects")
                articles = []
                for match in article_matches:
                    try:
                        article = json.loads(match)
                        articles.append(article)
                    except:
                        continue
                if articles:
                    logger.info(f"Successfully extracted {len(articles)} articles from individual objects")
                    return articles
                
        except Exception as e:
            logger.warning(f"Error parsing six articles JSON, using fallback: {e}")
            logger.debug(f"Response text (first 1000 chars): {response_text[:1000]}")
        
        # Fallback structure - return empty array
        logger.info("Using empty array fallback for six articles parsing")
        return []
    
    async def _create_six_article_from_analyst_data(self, article_data: Dict[str, Any]) -> Optional[Dict]:
        """Create article object from new analyst format with related articles"""
        try:
            # Find the original article URI to get related articles
            article_uri = article_data.get('uri', '')
            if not article_uri:
                # Try to match by title if no URI provided
                title = article_data.get('title', '')
                source = article_data.get('source', '')
                logger.debug(f"No URI in AI response, trying to match by title: {title}")
                
                for article in getattr(self, '_current_articles_data', []):
                    # Try exact title match first
                    if article.get('title') == title:
                        article_uri = article.get('uri', '')
                        logger.debug(f"Found exact title match: {article_uri}")
                        break
                    # Try partial title match if exact fails
                    elif title and article.get('title') and title.lower() in article.get('title', '').lower():
                        article_uri = article.get('uri', '')
                        logger.debug(f"Found partial title match: {article_uri}")
                        break
                    # Try source + partial title match
                    elif (source and article.get('news_source') == source and 
                          title and article.get('title') and 
                          any(word in article.get('title', '').lower() for word in title.lower().split() if len(word) > 3)):
                        article_uri = article.get('uri', '')
                        logger.debug(f"Found source + keyword match: {article_uri}")
                        break
                
                if not article_uri:
                    logger.warning(f"Could not find URI for article: {title} from {source}")
                    # Use the first available article as fallback
                    if getattr(self, '_current_articles_data', []):
                        article_uri = self._current_articles_data[0].get('uri', '')
                        logger.debug(f"Using fallback URI: {article_uri}")
            
            # Find related articles if we have a URI
            related_articles = []
            if article_uri:
                try:
                    logger.info(f"Attempting to find related articles for: {article_uri}")
                    related_articles = await self._find_related_articles(article_uri, top_k=3)
                    logger.info(f"Found {len(related_articles)} related articles")
                except Exception as e:
                    logger.error(f"Failed to find related articles: {e}")
                    related_articles = []  # Continue without related articles
            
            # Find the original article data to get bias/factuality info
            original_metadata = None
            if article_uri:
                for article in getattr(self, '_current_articles_data', []):
                    if article.get('uri') == article_uri:
                        original_metadata = article
                        break
            
            return {
                # Core CEO Daily fields
                'title': article_data.get('title', 'Untitled'),
                'source': article_data.get('source', 'Unknown Source'),
                'date': article_data.get('date', ''),
                'url': (lambda raw: (lambda parsed: urlunparse((parsed.scheme, parsed.netloc, parsed.path, '', '', '')))(urlparse(raw)) if raw else '')(article_data.get('url') or article_uri or ''),
                'executive_takeaway': article_data.get('executive_takeaway', ''),
                'summary': article_data.get('summary', ''),
                'strategic_relevance': article_data.get('strategic_relevance', ''),
                'time_horizon': article_data.get('time_horizon', ''),
                'risk_opportunity': article_data.get('risk_opportunity', ''),
                'signal_strength': article_data.get('signal_strength', ''),
                'executive_action': (article_data.get('executive_action') if isinstance(article_data.get('executive_action'), list) else ([article_data.get('executive_action')] if isinstance(article_data.get('executive_action'), str) and article_data.get('executive_action') else [])),
                'category': article_data.get('category', ''),
                'scores': article_data.get('scores'),

                # Related articles and metadata
                'related_articles': related_articles,
                # Add bias and factuality from original article metadata
                'bias': original_metadata.get('bias') if original_metadata else None,
                'factual_reporting': original_metadata.get('factual_reporting') if original_metadata else None,
                'uri': article_uri,  # Include URI for reference

                # Legacy fields (kept for compatibility; UI now ignores them)
                'why_interesting': article_data.get('why_interesting', ''),
                'devils_advocate': article_data.get('devils_advocate', ''),
                'perspectives': article_data.get('perspectives', {}) or {}
            }
        except Exception as e:
            logger.error(f"Error creating article from analyst data: {e}")
            return None
    
    async def _create_top_story(self, story_data: Dict[str, Any], articles_data: List[Dict]) -> Optional[TopStory]:
        """Create TopStory object from AI-generated data and article database"""
        
        primary_uri = story_data.get('primary_article_uri', '')
        if not primary_uri:
            return None
        
        # Find primary article in data
        primary_article_data = None
        for article in articles_data:
            if article.get('uri') == primary_uri:
                primary_article_data = article
                break
        
        if not primary_article_data:
            logger.warning(f"Primary article not found: {primary_uri}")
            return None
        
        # Create primary article object
        primary_article = self._create_news_article(primary_article_data)
        
        # Find related articles
        related_articles = []
        related_uris = story_data.get('related_article_uris', [])
        for uri in related_uris:
            for article in articles_data:
                if article.get('uri') == uri:
                    related_article = RelatedArticle(
                        title=article.get('title', ''),
                        source=article.get('news_source', ''),
                        url=article.get('uri'),
                        bias=self._map_bias(article.get('bias')),
                        summary=article.get('summary', '')[:200] + "..." if len(article.get('summary', '')) > 200 else article.get('summary', '')
                    )
                    related_articles.append(related_article)
                    break
        
        # Extract bias analysis from story data
        bias_analysis = story_data.get('bias_analysis', {})
        perspective_breakdown = story_data.get('perspective_breakdown', {})
        
        return TopStory(
            headline=story_data.get('headline', ''),
            summary=story_data.get('summary', ''),
            primary_article=primary_article,
            related_articles=related_articles,
            topic_description=story_data.get('topic_description', ''),
            bias_analysis=bias_analysis,
            factuality_assessment=bias_analysis.get('factuality_assessment', ''),
            perspective_breakdown=perspective_breakdown
        )
    
    def _create_news_article(self, article_data: Dict) -> NewsArticle:
        """Create NewsArticle object from database data"""
        
        source = ArticleSource(
            name=article_data.get('news_source', ''),
            bias=self._map_bias(article_data.get('bias')),
            factuality=self._map_factuality(article_data.get('factual_reporting')),
            credibility_rating=article_data.get('mbfc_credibility_rating'),
            country=article_data.get('bias_country')
        )
        
        # Parse publication date
        pub_date = None
        if article_data.get('publication_date'):
            try:
                pub_date = datetime.fromisoformat(article_data['publication_date'].replace('Z', '+00:00'))
            except (ValueError, AttributeError):
                pass
        
        # Parse tags
        tags = []
        if article_data.get('tags'):
            tags = [tag.strip() for tag in article_data['tags'].split(',') if tag.strip()]
        
        return NewsArticle(
            uri=article_data.get('uri', ''),
            title=article_data.get('title', ''),
            summary=article_data.get('summary', ''),
            url=article_data.get('uri'),
            publication_date=pub_date,
            source=source,
            sentiment=article_data.get('sentiment'),
            category=article_data.get('category'),
            time_to_impact=article_data.get('time_to_impact'),
            tags=tags
        )
    
    def _map_bias(self, bias_str: Optional[str]) -> Optional[BiasRating]:
        """Map bias string to BiasRating enum"""
        if not bias_str:
            return None
        
        bias_mapping = {
            'left': BiasRating.LEFT,
            'left-center': BiasRating.LEFT_CENTER,
            'center': BiasRating.CENTER,
            'right-center': BiasRating.RIGHT_CENTER,
            'right': BiasRating.RIGHT,
            'mixed': BiasRating.MIXED
        }
        
        return bias_mapping.get(bias_str.lower())
    
    def _map_factuality(self, factuality_str: Optional[str]) -> Optional[FactualityRating]:
        """Map factuality string to FactualityRating enum"""
        if not factuality_str:
            return None
        
        factuality_mapping = {
            'very high': FactualityRating.VERY_HIGH,
            'high': FactualityRating.HIGH,
            'mostly factual': FactualityRating.MOSTLY_FACTUAL,
            'mixed': FactualityRating.MIXED,
            'low': FactualityRating.LOW,
            'very low': FactualityRating.VERY_LOW
        }
        
        return factuality_mapping.get(factuality_str.lower())
    
    def _calculate_bias_distribution(self, articles_data: List[Dict]) -> Dict[str, int]:
        """Calculate bias distribution from articles"""
        bias_counts = {}
        for article in articles_data:
            bias = article.get('bias') or 'unknown'  # Handle None values
            bias_counts[bias] = bias_counts.get(bias, 0) + 1
        return bias_counts
    
    def _calculate_factuality_distribution(self, articles_data: List[Dict]) -> Dict[str, int]:
        """Calculate factuality distribution from articles"""
        factuality_counts = {}
        for article in articles_data:
            factuality = article.get('factual_reporting') or 'unknown'  # Handle None values
            factuality_counts[factuality] = factuality_counts.get(factuality, 0) + 1
        return factuality_counts


    def _create_fallback_overview(self, articles_data: List[Dict], date: datetime) -> DailyOverview:
        """Create a simple fallback overview when AI generation fails"""
        
        # Create simple top stories from the most recent articles
        top_stories = []
        for i, article in enumerate(articles_data[:5]):  # Take top 5 articles
            try:
                # Create basic story structure
                primary_article = NewsArticle(
                    uri=article.get('uri', ''),
                    title=article.get('title', 'Unknown Title'),
                    summary=article.get('summary', 'No summary available'),
                    url=article.get('uri', ''),
                    # A row whose publication date is unknown is stored NULL
                    # now; the fallback view dates it by discovery instead.
                    publication_date=datetime.fromisoformat(
                        article.get('publication_date') or article.get('first_seen_at')
                        or article.get('submission_date') or datetime.now().isoformat()),
                    source=ArticleSource(
                        name=article.get('news_source', 'Unknown Source'),
                        bias=self._map_bias(article.get('bias')),
                        factuality=self._map_factuality(article.get('factual_reporting'))
                    ),
                    sentiment=article.get('sentiment'),
                    category=article.get('category'),
                    time_to_impact=article.get('time_to_impact')
                )
                
                top_story = TopStory(
                    headline=article.get('title', 'Unknown Title'),
                    summary=article.get('summary', 'No summary available')[:200] + "..." if len(article.get('summary', '')) > 200 else article.get('summary', ''),
                    primary_article=primary_article,
                    related_articles=[],
                    topic_description=f"Story #{i+1} from {article.get('news_source', 'Unknown Source')}",
                    factuality_assessment=f"Factuality: {article.get('factual_reporting', 'Unknown')}"
                )
                
                top_stories.append(top_story)
                
            except Exception as e:
                logger.warning(f"Error creating fallback story for article {i}: {e}")
                continue
        
        return DailyOverview(
            title=f"Daily News Overview - {date.strftime('%B %d, %Y')}",
            date=date,
            generated_at=datetime.now(),
            top_stories=top_stories,
            total_articles_analyzed=len(articles_data),
            summary="Fallback overview generated due to AI processing error."
        )
    
    async def _create_fallback_six_articles(self, articles_data: List[Dict], date: datetime) -> List[Dict]:
        """Create a simple fallback six articles report when AI generation fails"""
        
        # Create simple articles in the new format
        articles = []
        for i, article_data in enumerate(articles_data[:6]):  # Take top 6 articles
            try:
                # Find related articles for this article
                related_articles = []
                article_uri = article_data.get('uri', '')
                
                # Debug the URI matching issue
                logger.info(f"Fallback article {i+1} URI: {article_uri}")
                logger.info(f"Available articles in _current_articles_data: {len(getattr(self, '_current_articles_data', []))}")
                
                # Ensure we have the current articles data set
                if not hasattr(self, '_current_articles_data'):
                    self._current_articles_data = articles_data
                    logger.info("Set _current_articles_data for fallback processing")
                
                if article_uri:
                    try:
                        related_articles = await self._find_related_articles(article_uri, top_k=3)
                        logger.info(f"Fallback article {i+1}: found {len(related_articles)} related articles")
                    except Exception as e:
                        logger.error(f"Error finding related articles for fallback article {i+1}: {e}")
                        related_articles = []
                else:
                    logger.warning(f"No URI available for fallback article {i+1}: {article_data.get('title', 'Unknown')}")
                
                article = {
                    'title': article_data.get('title', 'Unknown Title'),
                    'source': article_data.get('news_source'),  # Let frontend handle None/empty
                    'date': article_data.get('publication_date', ''),
                    'summary': article_data.get('summary', 'No summary available'),
                    'why_interesting': f"Article #{i+1} - Selected from available articles for analysis",
                    'devils_advocate': "This article may not represent the most strategic information available",
                    'perspectives': {
                        'left': 'Analysis not available in fallback mode',
                        'center': 'Analysis not available in fallback mode', 
                        'right': 'Analysis not available in fallback mode'
                    },
                    'related_articles': related_articles,
                    'bias': article_data.get('bias'),
                    'factual_reporting': article_data.get('factual_reporting'),
                    'uri': article_data.get('uri', '')
                }
                
                articles.append(article)
                
            except Exception as e:
                logger.warning(f"Error creating fallback article {i}: {e}")
                continue
        
        return articles


# Singleton instance
_news_feed_service = None

def get_news_feed_service(db: Database) -> NewsFeedService:
    """Get or create news feed service instance"""
    global _news_feed_service
    if _news_feed_service is None:
        _news_feed_service = NewsFeedService(db)

    return _news_feed_service
