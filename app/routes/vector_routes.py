from typing import Optional, Dict, Any, List
import logging
from datetime import datetime, timedelta
from dateutil.parser import parse as dt_parse  # add top of file
import json
import re
from pathlib import Path
import os
import urllib.parse

from fastapi import APIRouter, Query, Depends, HTTPException, BackgroundTasks
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
import uuid
import threading

from app.ai_models import resolve_litellm_call_params, resolve_model_identity
from app.services.report_style import CLINICAL_STYLE, find_severity_language
from app.security.session import verify_session, verify_session_optional, verify_session_api
from app.vector_store import (
    search_articles,
    upsert_article,
    similar_articles,
)
from app.vector_store_pgvector import (
    get_vectors_by_metadata,
    get_by_ids,
    delete_embeddings,
    count_embeddings,
)
from app.database import Database, get_database_instance
from app.services.article_visibility import agent_evidence_sql, readable_sql

# Heavy numeric/ML dependencies are imported lazily inside the functions that
# need them.  This avoids hard runtime failures when the optional packages are
# not installed and keeps the application lightweight for routes that do not
# rely on them.

router = APIRouter(prefix="/api", tags=["vector-search"])

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Signal run tracking for background tasks
# ---------------------------------------------------------------------------
_signal_runs: Dict[str, Dict[str, Any]] = {}
_signal_runs_lock = threading.Lock()

# ---------------------------------------------------------------------------
# Dependency availability checks (run at module load to warn early)
# ---------------------------------------------------------------------------
_SKLEARN_AVAILABLE = False
_UMAP_AVAILABLE = False

try:
    import sklearn
    _SKLEARN_AVAILABLE = True
except ImportError:
    logger.warning(
        "scikit-learn is not installed. Some vector analysis features "
        "(patterns, anomaly detection, clustering) will be limited. "
        "Install with: pip install scikit-learn"
    )

try:
    import umap
    _UMAP_AVAILABLE = True
except ImportError:
    logger.warning(
        "umap-learn is not installed. UMAP dimensionality reduction will "
        "fall back to PCA. Install with: pip install umap-learn"
    )


@router.get("/vector-dependencies", dependencies=[Depends(verify_session_api)])
def check_vector_dependencies():
    """Check availability of optional dependencies for vector analysis."""
    return {
        "sklearn": {
            "available": _SKLEARN_AVAILABLE,
            "message": None if _SKLEARN_AVAILABLE else "Install with: pip install scikit-learn",
            "affects": ["patterns", "anomaly detection", "clustering"]
        },
        "umap": {
            "available": _UMAP_AVAILABLE,
            "message": None if _UMAP_AVAILABLE else "Install with: pip install umap-learn",
            "affects": ["UMAP dimensionality reduction (will fallback to PCA)"]
        },
        "all_available": _SKLEARN_AVAILABLE and _UMAP_AVAILABLE
    }


@router.get("/vector-search")
def vector_search_endpoint(
    q: str = Query(..., description="Search query"),
    top_k: int = Query(100, ge=1),
    topic: Optional[str] = None,
    category: Optional[str] = None,
    future_signal: Optional[str] = None,
    sentiment: Optional[str] = None,
    news_source: Optional[str] = None,
    cluster: Optional[int] = None,
    session=Depends(verify_session),
):
    """Semantic search endpoint backed by ChromaDB.

    Optional topic, category, future_signal and sentiment parameters map to
    metadata filters to narrow the search space. The query string can include
    KISSQL syntax for advanced filtering and logic operations.
    """
    # Import the KISSQL module
    from app.kissql.parser import parse_full_query, Constraint, MetaControl
    from app.kissql.executor import execute_query
    
    # Parse the query using KISSQL
    query_obj = parse_full_query(q)
    
    # Log the incoming parameters and parsed query for debugging
    logger = logging.getLogger(__name__)
    logger.info(
        "Vector search: q=%s, topic=%s, category=%s, sentiment=%s",
        q, topic, category, sentiment
    )
    logger.info(
        "Also news_source=%s, cluster=%s",
        news_source, cluster
    )
    logger.info(
        "Parsed %d constraints and %d meta controls", 
        len(query_obj.constraints), 
        len(query_obj.meta_controls)
    )
    
    # Check if parameters are already in constraints to avoid double filtering
    existing_fields = {
        constraint.field.lower(): constraint.value 
        for constraint in query_obj.constraints 
        if constraint.operator == '='
    }
    
    # Add any query parameters that were passed explicitly and not already 
    # present
    if topic and 'topic' not in existing_fields:
        query_obj.constraints.append(
            Constraint(field="topic", operator="=", value=topic)
        )
    if category and 'category' not in existing_fields:
        query_obj.constraints.append(
            Constraint(field="category", operator="=", value=category)
        )
    if future_signal and 'future_signal' not in existing_fields:
        query_obj.constraints.append(
            Constraint(
                field="future_signal", 
                operator="=", 
                value=future_signal
            )
        )
    if sentiment and 'sentiment' not in existing_fields:
        query_obj.constraints.append(
            Constraint(field="sentiment", operator="=", value=sentiment)
        )
    if news_source and 'news_source' not in existing_fields:
        query_obj.constraints.append(
            Constraint(field="news_source", operator="=", value=news_source)
        )
    
    # Add the cluster parameter if it was passed explicitly
    if cluster is not None:
        query_obj.meta_controls.append(
            MetaControl(name='cluster', value=str(cluster))
        )

    # Execute the query using the KISSQL executor
    result = execute_query(query_obj, top_k=top_k)
    
    # Ensure we return a JSON response with the expected structure
    return JSONResponse(
        content={
            "results": result.get("results", []),
            "facets": result.get("facets", {}),
            "timeline": result.get("timeline", {}),
            "comparison": result.get("comparison", {}),
            "filtered_facets": result.get("filtered_facets", {})
        }
    )


@router.post("/vector-reindex")
async def vector_reindex(
    db: Database = Depends(get_database_instance),
    session=Depends(verify_session),
):
    """Re-index all articles currently stored in the relational DB.

    Returns the number of articles sent to the vector store.  This can be
    triggered after first enabling Chroma or when the collection has been
    wiped.
    """
    articles = db.get_all_articles()
    indexed = 0
    for article in articles:
        try:
            upsert_article(article)
            indexed += 1
        except Exception as exc:  # pragma: no cover – continue on error
            print(f"Vector upsert failed for {article.get('uri')}: {exc}")
    return {"indexed": indexed, "total": len(articles)}


# ------------------------------------------------------------------
# Similar articles endpoint (nearest neighbours)
# ------------------------------------------------------------------


@router.get("/vector-similar")
def vector_similar_endpoint(
    uri: str = Query(..., description="Article URI"),
    top_k: int = Query(5, ge=1, le=50),
    session=Depends(verify_session),
):
    """Return *top_k* articles most similar to the article with *uri*."""
    return {
        "results": similar_articles(uri, top_k=top_k),
    }


# ------------------------------------------------------------------
# Embedding visualisation helpers & endpoints
# ------------------------------------------------------------------


# Helper to fetch vectors with optional metadata filter.
# Split parameters onto separate lines to satisfy line-length limit.

def _fetch_vectors(
    limit: int | None = None,
    where: Optional[Dict[str, Any]] = None,
):
    """Return `(vectors, metadatas, ids)` truncated to *limit* items.

    Vectors are returned as an ``np.ndarray`` of shape ``(n, dim)`` to
    allow efficient downstream numeric work.  Uses pgvector for storage.
    """
    # Delegate to pgvector implementation
    return get_vectors_by_metadata(limit=limit, where=where)


@router.get("/embedding_projection")
def embedding_projection(
    q: Optional[str] = Query(None, description="Search query"),
    method: str = Query(
        "umap",
        regex="^(umap|tsne|pca)$",
        description="Dimensionality reduction method",
    ),
    dims: int = Query(
        2,
        ge=2,
        le=3,
        description="Output dimensionality (2 or 3)",
    ),
    top_k: int = Query(
        2500,
        ge=10,
        le=10000,
        description="Number of points to project",
    ),
    n_clusters: int = Query(
        30,
        ge=2,
        le=5000,
        description="Desired cluster count (k-means)",
    ),
    topic: Optional[str] = None,
    category: Optional[str] = None,
    future_signal: Optional[str] = None,
    sentiment: Optional[str] = None,
    news_source: Optional[str] = None,
    session=Depends(verify_session),
) -> Dict[str, Any]:
    """Return a 2-D UMAP projection together with a lightweight cluster label.

    The caller receives a JSON list of objects – *one per vector* – each
    containing ``id``, ``x``, ``y``, ``cluster`` and a couple of handy
    metadata fields (currently ``title``).
    """
    # Set up logging outside try block to ensure it's always available
    logger = logging.getLogger(__name__)
    
    try:
        logger.info(f"Embedding projection called with query: {q or 'None'}")

        # Build metadata filter from URL params
        where = None
        if any([topic, category, sentiment, news_source, future_signal]):
            where = {}
            if topic:
                where["topic"] = topic
            if category:
                where["category"] = category
            if sentiment:
                where["sentiment"] = sentiment
            if news_source:
                where["news_source"] = news_source
            if future_signal:
                where["future_signal"] = future_signal

        # Parse KISSQL for all queries to apply filters and limits consistently
        # This ensures the visualization matches the search results
        kissql_limit = None
        if q:
            from app.kissql.parser import parse_full_query
            from app.kissql.executor import execute_query

            logger.info(f"Parsing KISSQL query: {q}")

            # Parse and execute the query with KISSQL
            query_obj = parse_full_query(q)
            result = execute_query(query_obj, top_k=top_k)

            # Extract IDs from the filtered results
            filtered_results = result.get("results", [])
            filtered_ids = [r["id"] for r in filtered_results]

            # Handle case with no results after filtering
            if not filtered_ids:
                logger.warning("No results after KISSQL filtering")
                return {"points": [], "explain": {}, "centroids": {}}

            # Add URI filter to where clause to match exact search results
            if where is None:
                where = {}
            where["uri"] = {"$in": filtered_ids}

            # Respect the KISSQL result count as the limit
            kissql_limit = len(filtered_ids)
            logger.info(f"Applied KISSQL filtering: {kissql_limit} results")

        # Use KISSQL limit if available, otherwise use the top_k parameter
        fetch_limit = kissql_limit if kissql_limit else min(max(top_k * 2, 5000), 10000)

        vecs, metas, ids = _fetch_vectors(limit=fetch_limit, where=where)
        logger.info(f"📦 Fetched {len(vecs) if vecs.size > 0 else 0} vectors from database")
        
        if vecs.size == 0:
            logger.warning("⚠️ No vectors found!")
            return {"points": [], "explain": {}, "centroids": {}}
        
        # Log data characteristics
        logger.info(f"📊 Processing {len(vecs)} vectors with shape {vecs.shape}")
        logger.info(f"💾 Memory usage: {vecs.nbytes / 1024 / 1024:.1f} MB")
        
        # Auto-downsample large datasets for performance
        MAX_UMAP_SIZE = 5000  # UMAP becomes very slow above this
        if len(vecs) > MAX_UMAP_SIZE and method == "umap":
            logger.warning(f"⚡ Dataset too large ({len(vecs)} > {MAX_UMAP_SIZE}), downsampling for performance...")
            
            # Stratified sampling to preserve data distribution
            import numpy as np
            np.random.seed(42)  # Reproducible sampling
            indices = np.random.choice(len(vecs), size=MAX_UMAP_SIZE, replace=False)
            indices = np.sort(indices)  # Keep original order
            
            vecs = vecs[indices]
            metas = [metas[i] for i in indices]
            ids = [ids[i] for i in indices]
            
            logger.info(f"📉 Downsampled to {len(vecs)} vectors for UMAP performance")
        
        # Projection
        from sklearn.cluster import MiniBatchKMeans
        import numpy as np
        
        # Choose reducer based on method
        if method == "tsne":
            from sklearn.manifold import TSNE
            reducer = TSNE(
                n_components=dims,
                metric="cosine",
                random_state=42,
                init="random",
                learning_rate="auto",
            )
        elif method == "pca":
            from sklearn.decomposition import PCA
            reducer = PCA(n_components=dims, random_state=42)
        else:  # default UMAP
            if not _UMAP_AVAILABLE:
                # Fall back to PCA if UMAP not installed
                logger.warning("UMAP not available, falling back to PCA")
                from sklearn.decomposition import PCA
                reducer = PCA(n_components=dims, random_state=42)
            else:
                import umap
                logger.info("🎯 Starting UMAP dimensionality reduction...")

                # Enable numba logging to match working version
                import os
                os.environ['NUMBA_ENABLE_CUDASIM'] = '0'  # Ensure CUDA sim is off

                # Set numba logging to match working version behavior
                numba_logger = logging.getLogger('numba')
                numba_logger.setLevel(logging.DEBUG)

                # Clear numba cache to avoid compilation issues
                try:
                    import numba
                    logger.info("🧹 Clearing numba cache to avoid compilation conflicts...")
                    # Force fresh compilation
                    os.environ['NUMBA_CACHE_DIR'] = ''  # Disable cache temporarily
                except Exception as e:
                    logger.warning(f"Could not configure numba cache: {e}")

                # Use simple UMAP configuration like working version
                reducer = umap.UMAP(
                    n_components=dims,
                    metric="cosine",
                    random_state=42,
                )
                logger.info("⚙️ UMAP initialized, starting fit_transform...")
        
        # Do dimensionality reduction with timeout monitoring
        import time
        import threading
        
        start_time = time.time()
        result_container = [None]
        error_container = [None]
        
        def reduction_task():
            try:
                result_container[0] = reducer.fit_transform(vecs)
            except Exception as e:
                error_container[0] = e
        
        # Start reduction in thread so we can monitor progress
        thread = threading.Thread(target=reduction_task)
        thread.daemon = True
        thread.start()
        
        # Monitor progress with warnings
        while thread.is_alive():
            elapsed = time.time() - start_time
            if elapsed > 10 and elapsed % 10 < 0.1:  # Every 10 seconds
                logger.warning(f"⏰ UMAP still running after {elapsed:.0f} seconds...")
            if elapsed > 120:  # 2 minute timeout
                logger.error("💥 UMAP timeout after 2 minutes - switching to PCA fallback")
                from sklearn.decomposition import PCA
                pca_reducer = PCA(n_components=dims, random_state=42)
                coords = pca_reducer.fit_transform(vecs)
                logger.info(f"✅ PCA fallback completed! Output shape: {coords.shape}")
                break
            time.sleep(0.1)
        else:
            # Thread completed normally
            if error_container[0]:
                raise error_container[0]
            coords = result_container[0]
            logger.info(f"✅ Dimensionality reduction completed! Output shape: {coords.shape}")
        
        # Clustering
        from sklearn.decomposition import PCA
        
        # Dimensionality reduction for clustering
        if vecs.shape[1] > 50:
            max_comps = min(50, vecs.shape[0], vecs.shape[1])
            try:
                pca50 = PCA(n_components=max_comps, random_state=42)
                vec_for_cluster = pca50.fit_transform(vecs)
            except ValueError:
                vec_for_cluster = vecs
        else:
            vec_for_cluster = vecs
        
        # K-means clustering
        n_clusters = max(2, min(n_clusters, len(vec_for_cluster)))
        km = MiniBatchKMeans(n_clusters=n_clusters, random_state=42)
        clusters = km.fit_predict(vec_for_cluster)
        
        # Generate enhanced cluster explanations
        import re
        from collections import Counter, defaultdict
        from sklearn.feature_extraction import text as _sk_text
        from sklearn.feature_extraction.text import TfidfVectorizer
        import numpy as np
        
        STOP_WORDS = set(_sk_text.ENGLISH_STOP_WORDS)
        
        # Enhanced STOP_WORDS with common news terms that don't add meaning
        ENHANCED_STOP_WORDS = STOP_WORDS | {
            'said', 'says', 'according', 'report', 'reports', 'news', 'new', 'latest',
            'today', 'yesterday', 'week', 'month', 'year', 'time', 'years', 'months',
            'company', 'companies', 'people', 'person', 'world', 'country', 'countries',
            'government', 'state', 'states', 'city', 'way', 'ways', 'day', 'days',
            'first', 'second', 'third', 'last', 'next', 'previous', 'current', 'recent',
            'major', 'large', 'small', 'big', 'high', 'low', 'good', 'bad', 'better',
            'best', 'worst', 'long', 'short', 'old', 'young', 'early', 'late', 'local',
            'national', 'international', 'global', 'public', 'private', 'official',
            'officials', 'sources', 'source', 'including', 'include', 'includes',
            'part', 'parts', 'group', 'groups', 'number', 'numbers', 'total', 'many',
            'several', 'various', 'different', 'similar', 'same', 'other', 'others',
            'million', 'billion', 'thousand', 'million', 'percent', 'percentage'
        }
        
        # Collect documents and metadata by cluster
        cluster_documents = defaultdict(list)
        cluster_metadata = defaultdict(list)
        
        for idx, lbl in enumerate(clusters):
            meta = metas[idx] if idx < len(metas) else {}
            title = meta.get('title', '')
            summary = meta.get('summary', '')
            
            # Combine title and summary with title weighted more heavily
            document = f"{title} {title} {summary}"  # Title appears twice for emphasis
            
            cluster_documents[int(lbl)].append(document)
            cluster_metadata[int(lbl)].append(meta)
        
        # Generate enhanced explanations using TF-IDF and contextual analysis
        explain = {}
        
        for lbl, docs in cluster_documents.items():
            if not docs:
                explain[lbl] = ["empty cluster"]
                continue
                
            cluster_metas = cluster_metadata[lbl]
            
            # Method 1: TF-IDF based keyword extraction
            combined_text = " ".join(docs)
            
            # Clean and tokenize
            tokens = [
                t.lower() for t in re.findall(r"\b[a-zA-Z]{3,}\b", combined_text)
                if t.lower() not in ENHANCED_STOP_WORDS and len(t) >= 3
            ]
            
            if not tokens:
                explain[lbl] = ["misc content"]
                continue
            
            # Get top keywords by frequency
            keyword_counts = Counter(tokens)
            top_keywords = [w for w, c in keyword_counts.most_common(15) if c >= 2]
            
            # Method 2: Extract domain-specific patterns
            domain_patterns = []
            
            # Extract named entities and proper nouns (capitalized words)
            named_entities = set()
            for doc in docs:
                entities = re.findall(r"\b[A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)*\b", doc)
                for entity in entities:
                    if len(entity.split()) <= 3 and entity.lower() not in ENHANCED_STOP_WORDS:
                        named_entities.add(entity.lower())
            
            # Extract common phrases (2-3 word combinations)
            phrase_counts = Counter()
            for doc in docs:
                words = re.findall(r"\b[a-zA-Z]{3,}\b", doc.lower())
                clean_words = [w for w in words if w not in ENHANCED_STOP_WORDS]
                
                # Extract bigrams and trigrams
                for i in range(len(clean_words) - 1):
                    bigram = f"{clean_words[i]} {clean_words[i+1]}"
                    phrase_counts[bigram] += 1
                    
                for i in range(len(clean_words) - 2):
                    trigram = f"{clean_words[i]} {clean_words[i+1]} {clean_words[i+2]}"
                    phrase_counts[trigram] += 1
            
            # Get meaningful phrases (appearing at least twice)
            meaningful_phrases = [phrase for phrase, count in phrase_counts.most_common(5) if count >= 2]
            
            # Method 3: Analyze metadata patterns
            categories = [meta.get('category') for meta in cluster_metas if meta.get('category')]
            topics = [meta.get('topic') for meta in cluster_metas if meta.get('topic')]
            sentiments = [meta.get('sentiment') for meta in cluster_metas if meta.get('sentiment')]
            
            category_pattern = Counter(categories).most_common(1)
            topic_pattern = Counter(topics).most_common(1)
            sentiment_pattern = Counter(sentiments).most_common(1)
            
            # Generate human-readable cluster title and description
            cluster_info = {
                "keywords": [],
                "title": "",
                "summary": "",
                "count": len(cluster_metas)
            }
            
            # Analyze dominant themes for title generation
            title_components = []
            summary_components = []
            
            # Priority 1: Category context for title
            if category_pattern and len(category_pattern[0]) > 0:
                cat, cat_count = category_pattern[0]
                if cat_count >= len(cluster_metas) * 0.4:  # At least 40% of articles
                    title_components.append(cat.title())
            
            # Priority 2: Topic context for title
            if topic_pattern and len(topic_pattern[0]) > 0:
                topic, topic_count = topic_pattern[0]
                if topic_count >= len(cluster_metas) * 0.4:
                    title_components.append(topic.title())
            
            # Priority 3: Most meaningful phrases for title
            if meaningful_phrases:
                # Use the most common meaningful phrase as part of title
                best_phrase = meaningful_phrases[0].title()
                if len(best_phrase.split()) <= 3:  # Keep titles concise
                    title_components.append(best_phrase)
            
            # Priority 4: Top keywords for title if nothing else
            if not title_components and top_keywords:
                title_components.append(top_keywords[0].title())
            
            # Generate human-readable title
            if title_components:
                # Create a natural title
                if len(title_components) == 1:
                    cluster_title = f"{title_components[0]} News"
                elif len(title_components) == 2:
                    cluster_title = f"{title_components[0]} & {title_components[1]}"
                else:
                    cluster_title = f"{title_components[0]} Topics"
            else:
                cluster_title = "Mixed Content"
            
            # Generate summary description
            summary_parts = []
            
            # Add article count context
            article_count = len(cluster_metas)
            if article_count > 1:
                summary_parts.append(f"{article_count} articles about")
            
            # Add main themes
            if meaningful_phrases:
                main_themes = [phrase for phrase in meaningful_phrases[:2] if len(phrase.split()) <= 4]
                if main_themes:
                    summary_parts.append(" and ".join(main_themes))
            elif top_keywords:
                main_themes = top_keywords[:3]
                summary_parts.append(", ".join(main_themes))
            
            # Add category/topic context to summary
            context_parts = []
            if category_pattern and len(category_pattern[0]) > 0:
                cat, cat_count = category_pattern[0]
                if cat_count >= len(cluster_metas) * 0.3:
                    context_parts.append(f"in {cat.lower()}")
            
            if topic_pattern and len(topic_pattern[0]) > 0:
                topic, topic_count = topic_pattern[0]
                if topic_count >= len(cluster_metas) * 0.3 and topic.lower() not in " ".join(context_parts).lower():
                    context_parts.append(f"related to {topic.lower()}")
            
            if context_parts:
                summary_parts.extend(context_parts)
            
            # Add sentiment if very dominant
            if sentiment_pattern and len(sentiment_pattern[0]) > 0:
                sent, sent_count = sentiment_pattern[0]
                if sent_count >= len(cluster_metas) * 0.7:  # At least 70% of articles
                    summary_parts.append(f"with {sent.lower()} sentiment")
            
            # Create final summary
            if summary_parts:
                cluster_summary = " ".join(summary_parts).capitalize()
                if not cluster_summary.endswith('.'):
                    cluster_summary += "."
            else:
                cluster_summary = f"Collection of {article_count} related articles."
            
            # Collect keywords for legacy compatibility and detailed view
            description_parts = []
            
            # Add top meaningful phrases
            description_parts.extend(meaningful_phrases[:2])
            
            # Add top keywords
            description_parts.extend(top_keywords[:6])
            
            # Add named entities
            description_parts.extend(list(named_entities)[:2])
            
            # Clean up and deduplicate keywords
            unique_parts = []
            seen = set()
            for part in description_parts:
                if part and part not in seen and len(part.strip()) > 2:
                    unique_parts.append(part.strip())
                    seen.add(part)
            
            final_keywords = unique_parts[:8] if unique_parts else top_keywords[:5]
            if not final_keywords:
                final_keywords = ["misc content"]
            
            # Store enhanced cluster information
            cluster_info["keywords"] = final_keywords
            cluster_info["title"] = cluster_title
            cluster_info["summary"] = cluster_summary
            
            explain[lbl] = cluster_info
        
        # Calculate centroids
        centroids = {}
        if dims == 2:
            for lbl in set(clusters):
                idxs = np.where(clusters == lbl)[0]
                if idxs.size:
                    centroids[int(lbl)] = [
                        float(coords[idxs, 0].mean()),
                        float(coords[idxs, 1].mean()),
                    ]
        
        # Generate final points
        points = []
        for i, _id in enumerate(ids):
            meta = metas[i] if i < len(metas) else {}
            point = {
                "id": _id,
                "x": float(coords[i, 0]),
                "y": float(coords[i, 1]),
                "cluster": int(clusters[i]),
                "title": meta.get("title"),
                "sentiment": meta.get("sentiment"),
                "driver_type": meta.get("driver_type"),
                "category": meta.get("category"),
                "time_to_impact": meta.get("time_to_impact"),
            }
            if dims == 3:
                point["z"] = float(coords[i, 2])
            points.append(point)
        
        logger.info(f"Generated projection with {len(points)} points")
        return {
            "points": points,
            "explain": explain,
            "centroids": centroids,
        }
    except Exception as e:
        logger.exception(f"Error in embedding projection: {e}")
        # Return valid response even on error
        return {"points": [], "explain": {}, "centroids": {}, "error": str(e)}


@router.get("/embedding_neighbours")
def embedding_neighbours(
    id: str = Query(..., description="Vector/Article identifier (uri)"),
    top_k: int = Query(5, ge=1, le=50),
    session=Depends(verify_session),
):
    """Return the *top_k* nearest neighbours for a given vector ``id``.

    The response mirrors the minimal structure needed by the front-end –
    a list of ``{"id": str, "distance": float}`` objects.
    """
    neighbours = [
        {"id": r["id"], "distance": r["score"]}
        for r in similar_articles(id, top_k=top_k)
    ]
    return neighbours


@router.get("/patterns")
def patterns_endpoint(
    q: Optional[str] = Query(
        None,
        description="Optional search query to seed the article set",
    ),
    top_k: int = Query(
        1000,
        ge=10,
        le=10000,
        description="Number of articles to analyse for patterns (max 10000)",
    ),
    topic: Optional[str] = None,
    category: Optional[str] = None,
    future_signal: Optional[str] = None,
    sentiment: Optional[str] = None,
    news_source: Optional[str] = None,
    session=Depends(verify_session),
):
    """Return simple textual pattern stats.

    We compute top unigrams/bigrams and a tiny co-occurrence matrix.
    The pattern extraction logic works only on *title* and *summary*.
    """
    try:
        logger = logging.getLogger(__name__)
        logger.info(f"Patterns endpoint called with query: {q or 'None'}")
        
        # Build metadata filter
        meta_filter = {}
        if topic:
            meta_filter["topic"] = topic
        if category:
            meta_filter["category"] = category
        if future_signal:
            meta_filter["future_signal"] = future_signal
        if sentiment:
            meta_filter["sentiment"] = sentiment
        if news_source:
            meta_filter["news_source"] = news_source
    
        # Get base articles
        query_str = q or "*"
        
        MAX_TOP_K = 10000
        if top_k > MAX_TOP_K:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Requested top_k={top_k} exceeds maximum {MAX_TOP_K}. "
                    "Reduce the value or use paging."
                ),
            )

        # Handle pipe operators through executor if present
        if q and "|" in q:
            from app.kissql.parser import parse_full_query
            from app.kissql.executor import execute_query
            
            logger.info("Query contains pipe operators")
            query_obj = parse_full_query(q)
            result = execute_query(query_obj, top_k=top_k)
            articles = result.get("results", [])
            logger.info(f"Applied pipe filtering: {len(articles)} articles")
        else:
            # Standard search without pipe operators
            articles = search_articles(
                query_str,
                top_k=top_k,
                metadata_filter=meta_filter,
            )
    
        # Process articles to extract patterns
        from collections import Counter, defaultdict
        import re

        # Try to use sklearn stop words, fallback to a basic set if not available
        try:
            from sklearn.feature_extraction import text as _sk_text
            STOP_WORDS = set(_sk_text.ENGLISH_STOP_WORDS)
        except ImportError:
            # Fallback stop words if sklearn is not installed
            STOP_WORDS = {
                "a", "an", "and", "are", "as", "at", "be", "been", "being",
                "but", "by", "can", "could", "do", "does", "doing", "done",
                "for", "from", "had", "has", "have", "having", "he", "her",
                "here", "him", "his", "how", "i", "if", "in", "into", "is",
                "it", "its", "just", "me", "might", "more", "most", "my",
                "no", "not", "now", "of", "on", "or", "our", "out", "own",
                "said", "same", "she", "should", "so", "some", "such", "than",
                "that", "the", "their", "them", "then", "there", "these",
                "they", "this", "those", "through", "to", "too", "under",
                "up", "very", "was", "we", "were", "what", "when", "where",
                "which", "while", "who", "whom", "why", "will", "with",
                "would", "you", "your", "about", "after", "all", "also",
                "any", "because", "before", "between", "both", "each",
                "few", "first", "get", "got", "http", "https", "www", "com",
                "new", "news", "like", "make", "many", "may", "one", "only",
                "other", "over", "say", "says", "see", "since", "still",
                "take", "think", "time", "two", "use", "using", "way", "well"
            }
        unigram_counts = Counter()
        bigram_counts = Counter()
        cooc_mat = defaultdict(Counter)
        tag_counts = Counter()
        tag_sentiment = defaultdict(Counter)
    
        for art in articles:
            meta = art["metadata"]
            text_parts = [
                meta.get("title", ""),
                meta.get("summary", ""),
            ]
            text = " ".join([t for t in text_parts if t])
            tokens = [
                t.lower()
                for t in re.findall(r"\b\w{3,}\b", text)
                if t.lower() not in STOP_WORDS
            ]
            if not tokens:
                continue
    
            # Update counts
            unigram_counts.update(tokens)
            bigram_counts.update(
                " ".join(pair) for pair in zip(tokens, tokens[1:])
            )
    
            # Co-occurrence
            uniq = set(tokens)
            for t1 in uniq:
                for t2 in uniq:
                    if t1 == t2:
                        continue
                    cooc_mat[t1][t2] += 1
    
            # Tags
            tags_raw = meta.get("tags")
            if tags_raw:
                tags = (tags_raw if isinstance(tags_raw, list)
                        else [t.strip() for t in tags_raw.split(",")])
                tag_counts.update(tags)
                for tg in tags:
                    tag_sentiment[tg][meta.get("sentiment", "unknown")] += 1
    
        # Generate final result
        top_unigrams = unigram_counts.most_common(20)
        top_bigrams = bigram_counts.most_common(20)
        ngrams = [
            {"text": w, "count": c} for w, c in (top_unigrams + top_bigrams)
        ]
    
        top_terms = [w for w, _ in unigram_counts.most_common(10)]
        cooccurrence = {}
        for term in top_terms:
            neigh = cooc_mat.get(term, {})
            cooccurrence[term] = dict(neigh.most_common(5))
    
        tag_stats = {
            tg: {
                "total": cnt,
                "sentiment": dict(tag_sentiment[tg]),
            }
            for tg, cnt in tag_counts.most_common(30)
        }
    
        logger.info(f"Generated patterns with {len(ngrams)} ngrams")
        return {
            "ngrams": ngrams,
            "cooccurrence": cooccurrence,
            "tag_stats": tag_stats,
        }
    except Exception as e:
        logger.exception(f"Error in patterns endpoint: {e}")
        return {
            "ngrams": [],
            "cooccurrence": {},
            "tag_stats": {},
            "error": str(e)
        }


@router.get("/statistics")
def statistics_endpoint(
    q: Optional[str] = Query(None),
    top_k: int = Query(500, ge=10, le=1000),
    topic: Optional[str] = None,
    category: Optional[str] = None,
    future_signal: Optional[str] = None,
    sentiment: Optional[str] = None,
    news_source: Optional[str] = None,
    session=Depends(verify_session),
):
    """Return descriptive statistics for the current article subset."""

    try:
        meta_filter: Dict[str, Any] = {}
        if topic:
            meta_filter["topic"] = topic
        if category:
            meta_filter["category"] = category
        if future_signal:
            meta_filter["future_signal"] = future_signal
        if sentiment:
            meta_filter["sentiment"] = sentiment
        if news_source:
            meta_filter["news_source"] = news_source

        query_str = q or "*"
        results = search_articles(
            query_str,
            top_k=top_k,
            metadata_filter=meta_filter,
        )

        from collections import Counter, defaultdict
        from statistics import mean
        from datetime import datetime

        total = len(results)
        if total == 0:
            return {
                "total": 0,
                "by_category": {},
                "by_sentiment": {},
                "avg_score": 0,
                "date_range": [None, None],
            }

        cat_counter: Counter[str] = Counter()
        sent_counter: Counter[str] = Counter()
        scores: list[float] = []
        dates: list[datetime] = []

        for hit in results:
            meta = hit.get("metadata", {})
            cat = meta.get("category")
            if cat:
                cat_counter[str(cat)] += 1
            sent = meta.get("sentiment")
            if sent:
                sent_counter[str(sent)] += 1
            scores.append(float(hit.get("score", 0)))
            pub_date = meta.get("publication_date")
            if pub_date:
                try:
                    # Convert to a date object (skip tz/offset handling)
                    dates.append(dt_parse(str(pub_date)).date())
                except Exception:
                    pass

        date_min = min(dates).isoformat() if dates else None
        date_max = max(dates).isoformat() if dates else None

        # ---------------- Tag aggregation ----------------
        tag_counts: Counter[str] = Counter()
        tag_sentiment: dict[str, Counter[str]] = defaultdict(Counter)

        for hit in results:
            meta = hit.get("metadata", {})
            tags_raw = meta.get("tags")
            if not tags_raw:
                continue
            tags = (
                tags_raw
                if isinstance(tags_raw, list)
                else [t.strip() for t in str(tags_raw).split(",")]
            )
            tag_counts.update(tags)
            for tg in tags:
                tag_sentiment[tg][meta.get("sentiment", "unknown")] += 1

        tag_stats = {
            tg: {
                "total": cnt,
                "sentiment": dict(tag_sentiment[tg]),
            }
            for tg, cnt in tag_counts.most_common(30)
        }

        return {
            "total": total,
            "by_category": dict(cat_counter),
            "by_sentiment": dict(sent_counter),
            "avg_score": mean(scores) if scores else 0,
            "date_range": [date_min, date_max],
            "tag_stats": tag_stats,
        }
    except Exception as exc:  # pragma: no cover
        logging.getLogger(__name__).error("/statistics failed: %s", exc)
        return JSONResponse(status_code=500, content={"error": str(exc)})


# ------------------------------------------------------------------
# Cleaning up completely (optional)
# ------------------------------------------------------------------


@router.post("/clean_collection")
async def clean_collection(session=Depends(verify_session)):
    """Clear all embeddings from the articles table.

    This removes all vector embeddings but does not delete the articles.
    To rebuild embeddings, use /api/vector-reindex afterwards.
    """
    from sqlalchemy import text
    conn = None
    try:
        db = get_database_instance()
        conn = db._temp_get_connection()

        # Clear all embeddings
        result = conn.execute(text("UPDATE articles SET embedding = NULL"))
        conn.commit()
        affected = result.rowcount

        return {
            "success": True,
            "message": f"Cleared embeddings from {affected} articles",
            "next_step": "Use /api/vector-reindex to rebuild embeddings"
        }
    except Exception as e:
        if conn:
            conn.rollback()
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        if conn:
            conn.close()

# Tag metadata ingestion lives in ``app/vector_store._build_metadata``.
# Anomaly-detection helpers should sit in a dedicated module.
# Placeholders removed.

# ------------------------------------------------------------------
# Anomaly detection – Isolation Forest on embeddings
# ------------------------------------------------------------------


@router.get("/embedding_anomalies")
def embedding_anomalies(
    q: Optional[str] = Query(None, description="Optional search query"),
    top_k: int = Query(
        2500,
        ge=1,
        description="Number of anomalies to return (max 5000)",
    ),
    topic: Optional[str] = None,
    category: Optional[str] = None,
    sentiment: Optional[str] = None,
    news_source: Optional[str] = None,
    session=Depends(verify_session),
):
    """Return the *top_k* most isolated articles within the filter scope.

    Isolation Forest runs on the raw vectors (high-dim).  The *score*
    returned is the anomaly score. Higher values mean more anomalous.
    """
    try:
        logger = logging.getLogger(__name__)
        logger.info(f"Anomalies endpoint called with query: {q or 'None'}")
        
        # Build where filter
        where = None
        if any([topic, category, sentiment, news_source]):
            where = {}
            if topic:
                where["topic"] = topic
            if category:
                where["category"] = category
            if sentiment:
                where["sentiment"] = sentiment
            if news_source:
                where["news_source"] = news_source
    
        # Handle pipe operators through executor if present
        if q and "|" in q:
            from app.kissql.parser import parse_full_query
            from app.kissql.executor import execute_query
            
            logger.info("Query contains pipe operators")
            query_obj = parse_full_query(q)
            result = execute_query(query_obj, top_k=5000)
            
            # Extract IDs from the results
            filtered_results = result.get("results", [])
            filtered_ids = [r["id"] for r in filtered_results]
            
            # Add URI filter
            if not filtered_ids:
                logger.warning("No results after pipe filtering")
                return []
                
            # Add URI filter to where clause
            if where is None:
                where = {}
            where["uri"] = {"$in": filtered_ids}
            
            logger.info(f"Applied pipe filtering: {len(filtered_ids)} results")
    
        # Enforce a sensible upper limit to protect the service
        MAX_TOP_K = 5000  # hard ceiling for performance – tweak as needed
        if top_k > MAX_TOP_K:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Requested top_k={top_k} exceeds maximum {MAX_TOP_K}. "
                    "Reduce the value or use paging."
                ),
            )

        # Fetch enough vectors for anomaly detection (cap at MAX_TOP_K)
        fetch_limit = min(max(top_k * 2, 5000), MAX_TOP_K)

        vecs, metas, ids = _fetch_vectors(limit=fetch_limit, where=where)
        if vecs.size == 0:
            return []

        import numpy as np

        # Run anomaly detection - try sklearn first, fallback to distance-based
        try:
            from sklearn.ensemble import IsolationForest
            iso = IsolationForest(contamination=0.02, random_state=42)
            anomaly_score = -iso.fit(vecs).decision_function(vecs)
        except ImportError:
            # Fallback: Use distance from centroid as anomaly score
            # Articles far from the mean embedding are considered anomalies
            logger.info("sklearn not available, using distance-based anomaly detection")
            centroid = np.mean(vecs, axis=0)
            # Euclidean distance from centroid
            anomaly_score = np.linalg.norm(vecs - centroid, axis=1)

        idx_sorted = np.argsort(anomaly_score)[::-1][:top_k]

        anomaly_results = [
            {
                "id": ids[i],
                "score": float(anomaly_score[i]),
                "metadata": metas[i],
            }
            for i in idx_sorted
        ]

        logger.info(f"Generated {len(anomaly_results)} anomaly results")
        return anomaly_results
    except Exception as e:
        logger.exception(f"Error in anomalies endpoint: {e}")
        return [{"error": str(e)}]

# ------------------------------------------------------------------
# Auspex summarisation endpoint – summarise arbitrary article IDs
# ------------------------------------------------------------------


class _SummaryRequest(BaseModel):
    """Payload for /vector-summary."""

    ids: list[str] = Field(..., description="IDs")
    model: str | None = Field(None, description="LLM name (optional)")


@router.post("/vector-summary")
async def vector_summary(
    req: _SummaryRequest,
    session=Depends(verify_session),
):
    """Return a markdown summary of the supplied *ids* using the configured AI.

    The endpoint fetches article metadata (title, summary etc.) from Chroma's
    metadatas and feeds a condensed context to the LLM.  We cap the context
    to 100 articles server-side to avoid prompt explosions.  Use the *ids*
    parameter to control the subset.
    """

    from textwrap import shorten  # noqa: E501

    # --------------------------------------------------------------------------------
    # 1. Fetch metadata for the requested IDs from pgvector
    # --------------------------------------------------------------------------------
    from app.vector_store import get_by_ids
    try:
        # Fetch metadata for the requested IDs (max 100)
        res = get_by_ids(
            ids=req.ids[:100],
            include=["metadatas"],
        )
    except Exception as exc:
        logger = logging.getLogger(__name__)
        logger.error("pgvector get_by_ids failed for summary: %s", exc)
        raise HTTPException(status_code=500, detail="Vector store error")

    metas: list[dict] = res.get("metadatas", [])

    if not metas:
        raise HTTPException(
            status_code=404,
            detail="No metadata found for the given ids",
        )

    # --------------------------------------------------------------------------------
    # 2. Build a concise context – send only fields relevant for summary
    # --------------------------------------------------------------------------------
    lines: list[str] = []
    for idx, m in enumerate(metas, start=1):
        title = m.get("title") or "Untitled"
        summary = m.get("summary") or ""
        summary_short = shorten(summary, width=300, placeholder="…")
        cat = m.get("category") or "?"
        sentiment = m.get("sentiment") or "?"
        sent_expl = m.get("sentiment_explanation") or ""
        source = m.get("news_source") or "Unknown"
        date = m.get("publication_date") or ""
        bias = m.get("bias") or ""
        factual = m.get("factual_reporting") or ""
        cred = m.get("mbfc_credibility_rating") or ""
        driver = m.get("driver_type") or ""
        tti = m.get("time_to_impact") or ""
        signal = m.get("future_signal") or ""
        url = m.get("uri") or ""

        parts: list[str] = [
            f"{idx}. Title: {title}",
            f"Source: {source}",
        ]
        if date:
            parts.append(f"Date: {date}")
        if url:
            parts.append(f"URL: {url}")
        parts.append(f"Category: {cat}")
        line_sent = f"Sentiment: {sentiment}"
        if sent_expl:
            line_sent += f" - {sent_expl}"
        parts.append(line_sent)
        if bias:
            parts.append(f"Bias: {bias}")
        if factual:
            parts.append(f"Factual reporting: {factual}")
        if cred:
            parts.append(f"Credibility: {cred}")
        if driver:
            parts.append(f"Driver type: {driver}")
        if tti:
            parts.append(f"Time to impact: {tti}")
        if signal:
            parts.append(f"Future signal: {signal}")
        parts.append(f"Summary: {summary_short}")

        lines.append("\n".join(parts) + "\n")

    joined = "\n".join(lines)

    # --------------------------------------------------------------------------------
    # 3. Query LLM directly using litellm (same approach as six articles generation)
    # --------------------------------------------------------------------------------
    import litellm
    logger = logging.getLogger(__name__)

    # Use provided model or default to gpt-5.4-mini (lightweight)
    model_name = req.model or "bedrock-kimi-k2-5"
    
    logger.info(f"Vector summary requested with model: {model_name}")

    # Choose prompt based on number of articles to preserve backward compatibility
    is_single_article = len(metas) == 1
    if is_single_article:
        # Article-focused prompt with explicit sections – ignore line-length linting  # noqa: E501
        system_msg = (
            "You are Auspex – an expert news analyst. Analyze the provided article using only the supplied metadata and summary. "
            "Produce a single-article analysis; do not reference clusters or multiple articles. "
            "Respond in markdown with the following exact sections and headings, concise and factual:\n\n"
            "## What is the article about?\n"
            "## Who does it concern?\n"
            "## Key takeaways\n- 3–6 bullet points\n"
            "## Summary\n- 3–5 sentences\n"
            "## Key themes\n- 2–5 bullet points\n\n"
            "Avoid speculation; prefer neutral tone. Omit sections or bullets only if information is unavailable. Limit to ~400 words."
        )
    else:
        # Legacy cluster-style prompt for multi-article inputs
        system_msg = (
            "You are Auspex – an expert analyst. "
            "The user supplied a set of news articles in bullet-point form. "
            "The articles are part of a cluster determined by a cluster analysis."
            "The user wants to know more about the cluster."
            "Provide a concise markdown summary covering key insights, any "
            "recurring themes, trends, or outliers. Start with a "
            "one-sentence summary. Then use bullet points and short sections "
            "(Key Themes, Sentiment, Notable Articles). Limit to about 500 words."
        )

    if is_single_article:
        user_intro = "Here is the article context (metadata + summary):\n\n"
    else:
        user_intro = "Here are the articles (metadata + summaries):\n\n"

    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": f"{user_intro}{joined}"},
    ]

    try:
        # Use litellm directly (same as six articles generation)
        response = await litellm.acompletion(
            **resolve_litellm_call_params(model_name),
            messages=messages,
            temperature=0.3,
            max_tokens=2000
        )
        
        summary = response.choices[0].message.content
        logger.info(f"Vector summary generated successfully with model: {model_name}")
        
    except Exception as exc:
        logger.error(f"LLM summary failed with model {model_name}: {exc}")
        raise HTTPException(status_code=500, detail=f"LLM error with model {model_name}: {str(exc)}")

    return {"response": summary}


# ------------------------------------------------------------------
# Raw-text summarisation endpoint – uses full article documents
# ------------------------------------------------------------------


class _SummaryRawRequest(BaseModel):
    """Payload for /vector-summary-raw."""

    ids: list[str] = Field(..., description="IDs")
    model: str | None = Field(None, description="LLM name (optional)")


@router.post("/vector-summary-raw")
async def vector_summary_raw(
    req: _SummaryRawRequest,
    session=Depends(verify_session),
):
    """Return a detailed markdown analysis using raw article documents.

    Single article → five-section analysis (article-focused).
    Multiple articles → legacy cluster-style analysis.
    """

    import litellm
    from app.vector_store import get_by_ids
    logger = logging.getLogger(__name__)

    # 1) Fetch documents + metadata from pgvector
    try:
        res = get_by_ids(
            ids=req.ids[:20],
            include=["metadatas", "documents"],
        )
    except Exception as exc:
        logger.error("pgvector get_by_ids failed for raw summary: %s", exc)
        raise HTTPException(status_code=500, detail="Vector store error")

    metas: list[dict] = res.get("metadatas", [])
    docs: list[str] = res.get("documents", [])
    if not metas or not docs:
        raise HTTPException(
            status_code=404,
            detail="No documents found for the given ids",
        )

    def _truncate(text: str, max_chars: int = 16000) -> str:
        if not text:
            return ""
        text = str(text)
        return text if len(text) <= max_chars else text[:max_chars]

    blocks: list[str] = []
    for idx, (m, d) in enumerate(zip(metas, docs), start=1):
        title = m.get("title") or "Untitled"
        source = m.get("news_source") or "Unknown"
        date = m.get("publication_date") or ""
        url = m.get("uri") or ""
        category = m.get("category") or ""
        sentiment = m.get("sentiment") or ""
        sent_expl = m.get("sentiment_explanation") or ""
        bias = m.get("bias") or ""
        factual = m.get("factual_reporting") or ""
        cred = m.get("mbfc_credibility_rating") or ""

        header_lines = [
            f"{idx}. Title: {title}",
            f"Source: {source}",
        ]
        if date:
            header_lines.append(f"Date: {date}")
        if url:
            header_lines.append(f"URL: {url}")
        if category:
            header_lines.append(f"Category: {category}")
        if sentiment:
            line = f"Sentiment: {sentiment}"
            if sent_expl:
                line += f" - {sent_expl}"
            header_lines.append(line)
        if bias:
            header_lines.append(f"Bias: {bias}")
        if factual:
            header_lines.append(f"Factual reporting: {factual}")
        if cred:
            header_lines.append(f"Credibility: {cred}")

        full_text = _truncate(d)
        blocks.append("\n".join(header_lines) + f"\nFull text:\n{full_text}\n")

    joined = "\n\n".join(blocks)

    # 2) Prompt selection
    model_name = req.model or "bedrock-kimi-k2-5"
    is_single_article = len(metas) == 1

    if is_single_article:
        system_msg = (
            "You are Auspex – an expert news analyst. Analyze the provided article using only the supplied content. "
            "Produce a concrete single-article analysis; do not reference clusters or multiple articles. "
            "Name specific companies, organizations, tickers, people, products, and any financial figures or dates mentioned. "
            "If a requested detail is not present, explicitly write 'Not stated'. Respond in markdown with these sections:\n\n"
            "## What is the article about?\n"
            "## Who does it concern?\n"
            "## Key takeaways\n- 3–6 bullets, each with concrete nouns/numbers where possible\n"
            "## Summary\n- 3–5 sentences, specific details over generalities\n"
            "## Key themes\n- 2–5 bullets capturing underlying ideas\n\n"
            "Keep neutral tone and avoid speculation. Limit to ~500 words."
        )
        user_intro = "Here is the article (metadata + full text):\n\n"
    else:
        system_msg = (
            "You are Auspex – an expert analyst. The user supplied multiple articles. "
            "Provide a concise markdown cluster summary: one-sentence overview, then Key Themes, Sentiment, Notable Articles."
        )
        user_intro = "Here are the articles (metadata + full text):\n\n"

    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": f"{user_intro}{joined}"},
    ]

    try:
        resp = await litellm.acompletion(
            **resolve_litellm_call_params(model_name),
            messages=messages,
            temperature=0.2,
            max_tokens=2000,
        )
        content = resp.choices[0].message.content
        logger.info("Vector raw summary generated successfully with model: %s", model_name)
        return {"response": content}
    except Exception as exc:
        logger.error("LLM raw summary failed with model %s: %s", model_name, exc)
        raise HTTPException(status_code=500, detail=f"LLM error with model {model_name}: {str(exc)}")

# ------------------------------------------------------------------
# Article insights endpoint – themes, insights, and follow-ups
# ------------------------------------------------------------------


class _ArticleInsightsRequest(BaseModel):
    """Payload for /article-insights."""

    ids: list[str] = Field(..., description="Article IDs (URIs) to analyze")
    model: str | None = Field(None, description="LLM name (optional)")
    structured: bool = Field(False, description="Return structured JSON instead of markdown")


@router.post("/article-insights")
async def article_insights(
    req: _ArticleInsightsRequest,
    session=Depends(verify_session),
):
    """Generate concise themes, insights, and follow-up prompts for given articles.

    - Single article → article-focused insights
    - Multiple articles → cluster-focused insights
    """

    import litellm
    from app.vector_store import get_by_ids
    logger = logging.getLogger(__name__)

    # 1) Fetch metadatas from pgvector
    try:
        res = get_by_ids(
            ids=req.ids[:100],
            include=["metadatas"],
        )
    except Exception as exc:
        logger.error("pgvector get_by_ids failed for article-insights: %s", exc)
        raise HTTPException(status_code=500, detail="Vector store error")

    metas: list[dict] = res.get("metadatas", [])
    if not metas:
        raise HTTPException(status_code=404, detail="No metadata found for the given ids")

    # 2) Build concise context
    from textwrap import shorten
    lines: list[str] = []
    for idx, m in enumerate(metas, start=1):
        title = m.get("title") or "Untitled"
        source = m.get("news_source") or "Unknown"
        date = m.get("publication_date") or ""
        url = m.get("uri") or ""
        category = m.get("category") or ""
        sentiment = m.get("sentiment") or ""
        signal = m.get("future_signal") or ""
        driver = m.get("driver_type") or ""
        tti = m.get("time_to_impact") or ""
        summary = shorten(m.get("summary") or "", width=400, placeholder="…")

        parts: list[str] = [
            f"{idx}. Title: {title}",
            f"Source: {source}",
        ]
        if date:
            parts.append(f"Date: {date}")
        if url:
            parts.append(f"URL: {url}")
        if category:
            parts.append(f"Category: {category}")
        if sentiment:
            parts.append(f"Sentiment: {sentiment}")
        if signal:
            parts.append(f"Future signal: {signal}")
        if driver:
            parts.append(f"Driver type: {driver}")
        if tti:
            parts.append(f"Time to impact: {tti}")
        parts.append(f"Summary: {summary}")

        lines.append("\n".join(parts) + "\n")

    joined = "\n".join(lines)

    # 3) Prompt and LLM call
    model_name = req.model or "bedrock-kimi-k2-5"
    is_single_article = len(metas) == 1

    if is_single_article:
        system_msg = (
            "You are Auspex – an expert news analyst. Based only on the provided article metadata and summary, "
            "identify research themes that warrant deeper investigation. Respond in markdown with EXACT section:\n\n"
            "## Research themes\n- 4–8 bullets: each a specific research topic (2–5 words) suitable for comprehensive Auspex analysis\n\n"
            "Focus ONLY on identifying themes for deep research. Each theme should be broad enough to find multiple related articles."
        )
        user_intro = "Here is the article context (metadata + summary):\n\n"
    else:
        system_msg = (
            "You are Auspex – an expert analyst. The user provided multiple related articles as metadata+summaries. "
            "Identify research themes for deep investigation. Respond in markdown with EXACT section:\n\n"
            "## Research themes\n- 5–10 bullets: each a specific research topic (2–5 words) suitable for Auspex analysis\n\n"
            "Focus ONLY on identifying themes that warrant investigation beyond these articles."
        )
        user_intro = "Here are the articles (metadata + summaries):\n\n"

    messages = [
        {"role": "system", "content": system_msg},
        {"role": "user", "content": f"{user_intro}{joined}"},
    ]

    try:
        from datetime import datetime
        generated_at = datetime.utcnow().isoformat() + "Z"
        
        resp = await litellm.acompletion(
            **resolve_litellm_call_params(model_name),
            messages=messages,
            temperature=0.3,
            max_tokens=2000,
        )
        content = resp.choices[0].message.content
        logger.info("Article insights generated successfully with model: %s", model_name)
        
        # Return structured JSON if requested
        if req.structured:
            try:
                import re
                # Parse markdown sections into structured data
                research_themes = []
                
                # Extract research themes - try multiple header variations
                themes_patterns = [
                    r'## Research themes\n(.*?)(?=\n##|$)',
                    r'## Research Themes\n(.*?)(?=\n##|$)',
                    r'##\s*Research\s*[Tt]hemes\s*\n(.*?)(?=\n##|$)',
                    r'Research themes:?\n(.*?)(?=\n##|$)',
                    r'Research Themes:?\n(.*?)(?=\n##|$)'
                ]
                
                research_themes = []
                for pattern in themes_patterns:
                    themes_match = re.search(pattern, content, re.DOTALL | re.IGNORECASE)
                    if themes_match:
                        matched_content = themes_match.group(1)
                        logger.info(f"Pattern matched: {pattern}")
                        logger.info(f"Matched content: '{matched_content[:200]}...'")
                        
                        # Extract lines that start with - or *
                        lines = matched_content.split('\n')
                        logger.info(f"Processing {len(lines)} lines from matched content")
                        for i, line in enumerate(lines):
                            original_line = line
                            line = line.strip()
                            logger.debug(f"Line {i}: '{original_line}' -> stripped: '{line}'")
                            if line.startswith('-') or line.startswith('*'):
                                # Remove the bullet point more reliably
                                if line.startswith('-'):
                                    theme = line[1:].strip()  # Remove first character and strip
                                elif line.startswith('*'):
                                    theme = line[1:].strip()  # Remove first character and strip
                                else:
                                    theme = line.strip()
                                
                                logger.debug(f"Extracted theme: '{theme}'")
                                if theme and len(theme) > 2:  # Only add non-empty themes
                                    research_themes.append(theme)
                                    logger.info(f"Added theme: '{theme}'")
                        
                        logger.info(f"Successfully extracted {len(research_themes)} themes: {research_themes}")
                        break
                
                if not research_themes:
                    logger.error(f"Failed to extract research themes from LLM response. Content: {content[:500]}...")
                    # Return error with general follow-ups
                    return {
                        "error": "Failed to generate research themes",
                        "message": "The AI response did not contain properly formatted research themes",
                        "research_themes": [],
                        "suggested_followups": [
                            "Try searching for related articles manually",
                            "Review the article summary for key topics"
                        ],
                        "raw_response": content,
                        "generated_at": generated_at
                    }
                
                # Cache the themes analysis
                try:
                    from app.database import get_database_instance
                    db = get_database_instance()
                    
                    # Save themes to cache
                    cache_metadata = {"research_themes": research_themes}
                    db.save_article_analysis_cache(
                        article_uri=req.ids[0] if req.ids else "unknown",
                        analysis_type="themes",
                        content=content,
                        model_used=req.model,
                        metadata=cache_metadata
                    )
                    logger.info(f"Cached themes analysis for article {req.ids[0] if req.ids else 'unknown'} with model {req.model}")
                except Exception as cache_exc:
                    logger.warning(f"Failed to cache themes analysis: {cache_exc}")
                
                return {
                    "generated_at": generated_at,
                    "research_themes": research_themes,
                    "raw_response": content
                }
            except Exception as parse_exc:
                logger.warning("Failed to parse structured insights, falling back to markdown: %s", parse_exc)
                return {"response": content, "generated_at": generated_at}
        
        # Save to database cache
        try:
            from app.database import get_database_instance
            db = get_database_instance()
            
            # Save both structured and raw response
            cache_metadata = {"research_themes": research_themes} if research_themes else {}
            db.save_article_analysis_cache(
                article_uri=req.ids[0],
                analysis_type="themes",
                content=content,
                model_used=model_name,
                metadata=cache_metadata
            )
        except Exception as cache_exc:
            logger.warning(f"Failed to cache themes analysis: {cache_exc}")
        
        return {"response": content, "generated_at": generated_at}
    except HTTPException:
        # Re-raise HTTPExceptions (like 404) without wrapping them
        raise
    except Exception as exc:
        logger.error("LLM article-insights failed with model %s: %s", model_name, exc)
        raise HTTPException(status_code=500, detail=f"LLM error with model {model_name}: {str(exc)}")


# ------------------------------------------------------------------
# Incident tracking endpoint for entity/event grouping
# ------------------------------------------------------------------

class _IncidentTrackingRequest(BaseModel):
    """Request for incident tracking analysis."""
    topic: Optional[str] = Field(None, description="Single topic (DEPRECATED - use topics)")
    topics: Optional[List[str]] = Field(default=None, description="List of topics to analyze for incidents (max 25)")
    days_limit: int = Field(14, ge=1, le=90, description="Days back to analyze")
    start_date: Optional[str] = Field(None, description="Start date YYYY-MM-DD")
    end_date: Optional[str] = Field(None, description="End date YYYY-MM-DD")
    max_articles: int = Field(100, ge=10, le=300, description="Unused since 13 Oct 2026: Generate reads every article in the window")
    model: str = Field("bedrock-kimi-k2-5", description="AI model to use for analysis")
    force_regenerate: bool = Field(False, description="Force regeneration bypassing cache")
    cache_only: bool = Field(False, description="Serve the newest cached analysis (any window) and NEVER run the LLM — page-load path")
    background: bool = Field(False, description="Run Generate as a job; poll /incident-tracking/jobs/{job_id}")
    max_incidents: int = Field(40, ge=5, le=200, description="Incidents kept after merging the window")
    per_topic: int = Field(3, ge=0, le=10, description="Places each topic with findings is guaranteed besides the top max_incidents")
    domain: Optional[str] = Field(
        None,
        description="Ontology domain key. Use 'vanilla' for default; e.g., 'scientific_publisher'"
    )
    profile_id: Optional[int] = Field(None, description="Organizational profile ID for contextualized analysis")
    test_articles: Optional[List[Dict]] = Field(None, description="Optional test articles to analyze instead of database query")
    # Custom configuration fields (optional - if not provided, use defaults)
    system_prompt: Optional[str] = Field(None, description="Custom system prompt template")
    user_prompt: Optional[str] = Field(None, description="Custom user prompt template")
    base_ontology: Optional[str] = Field(None, description="Custom ontology definition")
    analysis_instructions: Optional[str] = Field(None, description="Custom analysis instructions")
    quality_guidelines: Optional[str] = Field(None, description="Custom quality guidelines")

    @field_validator('topic', mode='before')
    @classmethod
    def sanitize_topic(cls, v: Optional[str]) -> Optional[str]:
        """Sanitize topic name - strip whitespace and normalize spaces."""
        if v:
            import re
            return re.sub(r'\s+', ' ', v.strip())
        return v

    @field_validator('topics', mode='before')
    @classmethod
    def sanitize_topics(cls, v: Optional[List[str]]) -> Optional[List[str]]:
        """Sanitize and validate topics list."""
        if v is None:
            return None
        if not isinstance(v, list):
            return None
        import re
        # Sanitize each topic
        sanitized = [re.sub(r'\s+', ' ', topic.strip()) for topic in v if topic and isinstance(topic, str) and topic.strip()]
        # Enforce max limit
        if len(sanitized) > 25:
            raise ValueError("Maximum 25 topics allowed")
        return sanitized if sanitized else None

    def get_topics_list(self) -> List[str]:
        """Get topics as a list, handling backward compatibility."""
        if self.topics:
            return self.topics
        elif self.topic:
            return [self.topic]
        return []


_MONTH_NAMES = ("January|February|March|April|May|June|July|August|September|October|November|December|"
                "Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept|Sep|Oct|Nov|Dec")
_YEAR = re.compile(r"\b(19[5-9]\d|20\d\d)\b")
_MONTH_YEAR = re.compile(r"\b(" + _MONTH_NAMES + r")\.?(\s+\d{1,2}(?:st|nd|rd|th)?,?)?\s+(19[5-9]\d|20\d\d)\b")


_FULL_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONTHS = ["January", "February", "March", "April", "May", "June", "July",
           "August", "September", "October", "November", "December"]


def demote_unstated_event_day(inc: Dict, cited: List[Dict]) -> None:
    """Keep only the month of an event date whose day no cited article states.

    The daily reading pads "in June" to 2026-06-01 and sometimes invents a
    day outright (wileytest, 14 Oct 2026: the OpenAI Medicare and Gemini
    incidents, both reported in September, showed 01.06.2026 and
    01.05.2026). A full date stays when a cited title or summary names that
    day ("June 18", "18 June", the ISO date), or when it falls within a week
    either side of a cited article's publication date, where "on Monday" or
    "next Tuesday" is how articles state it. Otherwise the year-month goes to event_period and the
    card shows when the story was reported.
    """
    ev = inc.get("event_date")
    if not (isinstance(ev, str) and _FULL_DATE.match(ev.strip()[:10])) or not cited:
        return
    ev = ev.strip()[:10]
    try:
        ev_d = datetime.strptime(ev, "%Y-%m-%d").date()
    except ValueError:
        inc["event_date"] = None
        return
    for a in cited:
        try:
            pub = datetime.strptime(str(a.get("publication_date") or "")[:10], "%Y-%m-%d").date()
        except ValueError:
            continue
        if abs(pub - ev_d) <= timedelta(days=7):
            return
    text = " ".join(f"{a.get('title') or ''} {a.get('summary') or ''}" for a in cited)
    month = _MONTHS[ev_d.month - 1]
    names = f"{month}|{month[:3]}" + ("|Sept" if ev_d.month == 9 else "")
    day = rf"0?{ev_d.day}(?:st|nd|rd|th)?"
    if ev in text or re.search(rf"\b(?:{names})\.?\s+{day}\b|\b{day}\s+(?:of\s+)?(?:{names})\b", text, re.I):
        return
    inc["event_period"] = ev[:7]
    inc["event_date"] = None
    if isinstance(inc.get("timeline"), dict):
        inc["timeline"]["event_date"] = None


DATE_CHECK_ARTICLES = 40


def demote_unstated_incident_days(incidents: List[Dict], articles: List) -> None:
    """demote_unstated_event_day over a list of incidents, against the article
    rows they were written from (dicts, or tuples in the order uri, title,
    summary, news_source, publication_date). An incident that loses its day
    shows "reported <published>". Older prompts put the date straight into
    timeline; such a date is checked the same way."""
    by_uri = {}
    for a in articles or []:
        d = a if isinstance(a, dict) else {"uri": a[0], "title": a[1], "summary": a[2], "publication_date": a[4]}
        by_uri[d.get("uri")] = d
    for inc in incidents:
        if not isinstance(inc, dict):
            continue
        tl = inc.get("timeline")
        if not inc.get("event_date") and isinstance(tl, str) and _FULL_DATE.match(tl.strip()):
            inc["event_date"] = tl.strip()
        if not inc.get("event_date"):
            continue
        cited = [by_uri[u] for u in (inc.get("article_uris") or [])[:DATE_CHECK_ARTICLES]
                 if isinstance(u, str) and u in by_uri]
        demote_unstated_event_day(inc, cited)
        if inc.get("event_date"):
            continue
        pubs = sorted(p for p in (str(a.get("publication_date") or "")[:10] for a in cited) if p)
        published = str(inc.get("published") or "")[:10] or (pubs[0] if pubs else "")
        inc["published"] = published or None
        inc["timeline"] = f"reported {published}" if published else ""


def date_incident_timeline(inc: Dict) -> None:
    """Card date: a full date the articles state, else "reported <published>".

    The model answers "2026-06" when an article says "in June", and the
    card's formatter turns that into 01.06.2026, a day nobody stated
    (wileytest, 28 Sep 2026: two OpenAI agent incidents reported on 27 Sep
    showed 01.06.2026). A bare year or year-month stays on the item as
    event_period; the description already says "in June", and the card
    shows when the story was reported. Items in the old shape, with no
    event_date or published field, are left alone.
    """
    if not isinstance(inc, dict) or not ("event_date" in inc or "published" in inc):
        return
    ev = inc.get("event_date")
    ev = ev.strip()[:10] if isinstance(ev, str) else ""
    if ev.lower() in ("null", "none", "unknown"):
        ev = ""
    published = inc.get("published")
    published = published.strip()[:10] if isinstance(published, str) else ""
    if ev and not _FULL_DATE.match(ev):
        inc["event_period"] = ev
        ev = ""
    inc["event_date"] = ev or None
    inc["published"] = published or None
    inc["timeline"] = ev or (f"reported {published}" if published else "")


def strip_unstated_incident_years(incidents: List[Dict], source_text_by_uri: Dict[str, str],
                                  published_by_uri: Dict[str, str]) -> None:
    """Remove event years that no cited article states.

    The article summaries the detector reads are our own model output, and
    they can carry an invented year: Techmeme's "gained unauthorized access
    ... in June" became "in June 2023" in the summary and then the incident's
    event date (wileytest briefing 165, 24 Sep 2026). So a year other than
    the articles' own publication years must appear in a cited article's
    title or raw text. When it does not, the incident loses its event date
    and falls back to "reported <published>", and "June 2023" in the
    description becomes "June". Incidents whose cited articles have no raw
    text are left as they are, because a title alone is too thin to judge.
    """
    for inc in incidents:
        if not isinstance(inc, dict):
            continue
        uris = [u for u in (inc.get("article_uris") or []) if isinstance(u, str)]
        texts = [source_text_by_uri[u] for u in uris if source_text_by_uri.get(u)]
        if not texts:
            continue
        allowed = set()
        for u in uris:
            allowed.update(_YEAR.findall(str(published_by_uri.get(u) or "")))
        for t in texts:
            allowed.update(_YEAR.findall(t))
        unstated = set()
        for field in ("event_date", "timeline", "description"):
            v = inc.get(field)
            if isinstance(v, str) and not v.startswith("reported "):
                unstated.update(y for y in _YEAR.findall(v) if y not in allowed)
        if not unstated:
            continue
        logger.info("Incident '%s': removed year(s) %s that no cited article states",
                    (inc.get("name") or "")[:80], sorted(unstated))
        ev = inc.get("event_date") or (inc.get("timeline") if isinstance(inc.get("timeline"), str) else "")
        if ev and any(y in ev for y in unstated):
            published = inc.get("published") or next(
                (str(published_by_uri[u])[:10] for u in uris if published_by_uri.get(u)), "")
            inc["event_date"] = None
            inc["timeline"] = f"reported {published}" if published else ""
        for field in ("description", "summary", "name", "title"):
            v = inc.get(field)
            if isinstance(v, str):
                inc[field] = _MONTH_YEAR.sub(
                    lambda m: m.group(0) if m.group(3) not in unstated else m.group(1) + (m.group(2) or "").rstrip(","),
                    v)

def _format_incident_articles(articles: List) -> str:
    """The article list as the incident prompts show it, with credibility markers."""
    # Prepare articles for LLM analysis with credibility markers
    def _norm(value):
        return (value or '').strip() if isinstance(value, str) else (value or '')

    articles_text = "\n\n".join([
        (
            lambda a: (
                f"Article {i+1}:\n"
                f"Title: {a['title']}\n"
                f"Source: {a['news_source']}\n"
                f"Published: {a['publication_date']}\n"
                f"Category: {a['category']} | Sentiment: {a['sentiment']}\n"
                f"Credibility: factual_reporting={_norm(a.get('factual_reporting')) or 'unknown'}, "
                f"mbfc={_norm(a.get('mbfc_credibility_rating')) or 'unknown'}, bias={_norm(a.get('bias')) or 'unknown'}\n"
                f"Summary: {a['summary']}\n"
                f"URI: {a['uri']}"
            )
        )(
            a if isinstance(a, dict) else {
                'uri': a[0], 'title': a[1], 'summary': a[2], 'news_source': a[3], 'publication_date': a[4],
                'category': a[5], 'sentiment': a[6], 'bias': a[7] if len(a) > 7 else None,
                'factual_reporting': a[8] if len(a) > 8 else None,
                'mbfc_credibility_rating': a[9] if len(a) > 9 else None,
                'bias_source': a[10] if len(a) > 10 else None,
            }
        )
        for i, a in enumerate(articles)
    ])
    
    return articles_text


def _incident_system_prompt(req: "_IncidentTrackingRequest", db) -> str:
    """System prompt for incident write-ups: ontology, organisation profile, and any
    custom prompt, instructions or guidelines saved in the page's configuration."""
    topics_list = req.get_topics_list()
    # Build ontology guidance
    def _build_incident_event_ontology(topic: str, domain: Optional[str]) -> str:
        t = (topic or '').lower()
        d = (domain or '').lower() if domain else ''
        is_scientific_publisher = ('publisher' in t and 'scientific' in t) or d == 'scientific_publisher'

        base = (
            "\nONTOLOGY — Types and Subtypes\n"
            "Valid types: incident | event | entity | expertise | informed_insider | trend_signal | strategic_shift\n\n"
            "Definitions:\n"
            "- incident: Discrete occurrence with material operational/strategic/risk impact that may warrant response, remediation, or escalation.\n"
            "- event: Noteworthy occurrence (signals, milestones, announcements) that informs context or trends but is not itself a disruptive incident.\n"
            "- entity: Organization, person, product, venue, dataset (things we track, not occurrences).\n"
            "- expertise: Expert analysis, predictions, or authoritative insights from recognized industry leaders, analysts, or researchers.\n"
            "- informed_insider: Insider perspectives, leaked information, or privileged insights from people with direct access to relevant information.\n"
            "- trend_signal: Market trends, behavioral shifts, or emerging patterns that indicate future developments.\n"
            "- strategic_shift: Major strategic changes, policy pivots, or directional changes by key organizations or governments.\n\n"
            "Recommended subtypes:\n"
            "- incident: regulatory_action, compliance_breach, data_security, legal_ip, mna, layoffs, funding_cut, rd_spend_change, governance_change, market_disruption\n"
            "- event: product_launch, feature_update, partnership_mou, funding_round, hiring, award, conference_announcement, roadmap_teaser, benchmark_result, pilot_program\n"
            "- entity: company, person, product, dataset, venue, regulator, research_institution, government_agency\n"
            "- expertise: industry_analysis, market_prediction, technical_assessment, strategic_forecast, expert_warning, research_finding\n"
            "- informed_insider: leaked_strategy, internal_memo, insider_trading, confidential_roadmap, private_meeting, executive_communication\n"
            "- trend_signal: adoption_trend, market_shift, behavioral_change, technology_uptake, regulatory_momentum, competitive_dynamic\n"
            "- strategic_shift: policy_pivot, strategic_realignment, market_repositioning, technology_focus_change, regulatory_approach_change\n\n"
            "Assignment rules:\n"
            "- Use 'incident' for events requiring immediate attention or response (layoffs, breaches, regulatory actions, major failures).\n"
            "- Use 'event' for announcements and developments (product launches, funding, partnerships, pilot programs).\n"
            "- Use 'entity' for organizations, people, or products being tracked.\n"
            "- Use 'expertise' when article features expert analysis, predictions, or authoritative insights from recognized leaders.\n"
            "- Use 'informed_insider' when article contains insider information, leaks, or privileged access insights.\n"
            "- Use 'trend_signal' when article identifies emerging patterns, market trends, or behavioral shifts.\n"
            "- Use 'strategic_shift' when article describes major strategic changes, policy pivots, or directional changes.\n"
            "- Always include a 'subtype' from the lists above.\n"
            "- Be inclusive rather than restrictive - classify newsworthy content appropriately.\n"
        )

        # Domain overlays (vanilla = no overlay)
        overlay = ""
        if d and d != 'vanilla' and is_scientific_publisher:
            overlay = (
                "\nDomain overlay — scientific_publisher:\n"
                "- Treat as incident: legal_ip (patent disputes, licensing changes), rd_spend_change (material increases/decreases, major lab closures), regulatory_action affecting IP/open access policy, acquisition of critical editorial/data assets.\n"
                "- Treat as event: competitor product_launch (new journal/platform/analytics offering), feature_update, conference_announcement, partnership_mou.\n"
                "Examples:\n"
                "  - 'Elsevier raises R&D spend by 25% in AI editorial tooling' → type=incident, subtype=rd_spend_change, significance=high.\n"
                "  - 'Wiley launches a new open-access analytics platform' → type=event, subtype=product_launch, significance=medium.\n"
            )

        examples = (
            "\nLabeling examples (JSON objects):\n"
            "{\"name\": \"SoftBank Vision Fund layoffs amid AI strategy shift\", \"type\": \"incident\", \"subtype\": \"layoffs\"}\n"
            "{\"name\": \"Citi launches agentic AI pilot program\", \"type\": \"event\", \"subtype\": \"pilot_program\"}\n"
            "{\"name\": \"Eric Schmidt warns about AI competitiveness\", \"type\": \"expertise\", \"subtype\": \"expert_warning\"}\n"
            "{\"name\": \"Inside Tony Blair Institute AI strategy discussions\", \"type\": \"informed_insider\", \"subtype\": \"private_meeting\"}\n"
            "{\"name\": \"Growing enterprise adoption of agentic AI\", \"type\": \"trend_signal\", \"subtype\": \"adoption_trend\"}\n"
            "{\"name\": \"SoftBank shifts focus from consumer to enterprise AI\", \"type\": \"strategic_shift\", \"subtype\": \"strategic_realignment\"}\n"
            "{\"name\": \"SoftBank Vision Fund\", \"type\": \"entity\", \"subtype\": \"company\"}\n"
        )

        return base + overlay + examples

    ontology_text = _build_incident_event_ontology(req.topic, req.domain)

    # Get organizational profile context if provided
    profile_context = ""
    if req.profile_id:
        try:
            from app.database_query_facade import DatabaseQueryFacade
            profile_row = DatabaseQueryFacade(db, logger).get_organisational_profile(req.profile_id)
            if profile_row:
                import json
                profile = {
                    'name': profile_row['name'],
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
                    'custom_context': profile_row['custom_context']
                }
                
                # Build profile context
                key_concerns = ', '.join(profile['key_concerns']) if profile['key_concerns'] else 'General business concerns'
                strategic_priorities = ', '.join(profile['strategic_priorities']) if profile['strategic_priorities'] else 'Growth and sustainability'
                stakeholder_focus = ', '.join(profile['stakeholder_focus']) if profile['stakeholder_focus'] else 'Customers and employees'
                competitive_landscape = ', '.join(profile['competitive_landscape']) if profile['competitive_landscape'] else 'Industry competitors'
                regulatory_environment = ', '.join(profile['regulatory_environment']) if profile['regulatory_environment'] else 'Standard regulations'
                
                profile_context = f"""
ORGANIZATIONAL CONTEXT:
Organization: {profile['name']} ({profile.get('organization_type', 'Organization')} in {profile.get('industry', 'General')})
Region: {profile.get('region', 'Not specified')}
Risk Tolerance: {profile.get('risk_tolerance', 'Medium')} | Innovation Appetite: {profile.get('innovation_appetite', 'Moderate')}
Decision Making: {profile.get('decision_making_style', 'Collaborative')}

Key Concerns: {key_concerns}
Strategic Priorities: {strategic_priorities}
Key Stakeholders: {stakeholder_focus}
Competitive Landscape: {competitive_landscape}
Regulatory Environment: {regulatory_environment}

Custom Context: {profile.get('custom_context', 'No additional context specified')}

ANALYSIS INSTRUCTIONS:
- Prioritize incidents and events that align with {profile['name']}'s key concerns: {key_concerns}
- Assess significance based on {profile.get('risk_tolerance', 'medium')} risk tolerance and {profile.get('decision_making_style', 'collaborative')} decision-making style
- Consider impact on key stakeholders: {stakeholder_focus}
- Account for competitive positioning relative to: {competitive_landscape}
- Evaluate regulatory implications considering: {regulatory_environment}
- Tailor investigation leads to {profile.get('industry', 'industry')} context and organizational priorities

"""
                logger.info(f"Using organizational profile: {profile['name']} ({profile.get('industry', 'General')})")
        except Exception as e:
            logger.error(f"Error loading organizational profile {req.profile_id}: {str(e)}")

    # Use custom configuration from request if provided, otherwise use defaults
    # Default analysis instructions (AI Guidance)
    default_analysis_instructions = """Focus on extracting actionable intelligence from news articles. Prioritize:

1. Material business impacts and strategic changes (layoffs, restructuring, major funding changes)
2. Regulatory actions and compliance issues (government policies, regulatory warnings)
3. Security incidents and data breaches (cybersecurity events, data leaks)
4. Significant funding, M&A, or operational changes (acquisitions, major investments, closures)
5. Technology launches and competitive developments (new products, platform launches, AI model releases)
6. Leadership changes and strategic pivots (CEO changes, strategic direction shifts)
7. Market warnings and competitive threats (expert warnings, competitive analysis)

Classification Guidelines:
- INCIDENT: Events requiring immediate attention or response (layoffs, breaches, regulatory actions, major failures)
- EVENT: Significant announcements and developments (product launches, funding rounds, partnerships, strategic initiatives)
- ENTITY: Organizations, people, or products being tracked (companies mentioned, key executives, new technologies)
- EXPERTISE: Expert analysis, predictions, or authoritative insights from recognized industry leaders
- INFORMED_INSIDER: Insider perspectives, leaked information, or privileged insights
- TREND_SIGNAL: Market trends, behavioral shifts, or emerging patterns
- STRATEGIC_SHIFT: Major strategic changes, policy pivots, or directional changes

Be inclusive rather than restrictive - if an article discusses something newsworthy, classify it appropriately."""

    # Default quality guidelines (AI Guidance)
    default_quality_guidelines = """Credibility Assessment:
- High credibility: Major news outlets, verified sources, multiple independent confirmations
- Mixed credibility: Single source reporting, unverified claims, industry blogs
- Low credibility: Social media rumors, fringe sources, extraordinary claims without evidence

Extraordinary Claims Protocol:
- Flag claims that seem too good to be true or represent major breakthroughs
- Require independent verification for significant technical achievements
- Down-rank significance for self-reported successes without third-party validation

Financial Results Protocol:
- State whether an earnings figure is GAAP or adjusted (non-GAAP). If the source does not say which, write "reported" and do not call it a beat or a miss.
- A GAAP net loss must appear in the description even when adjusted figures are positive.
- When the input articles disagree (one headline says "beat", another says "miss"), say so in the description, set source_quality to mixed, and add "conflicting_reports" to misinfo_flags. Do not resolve the conflict by picking one side.
- Treat auto-generated earnings wire items ("beats expectations by $0.0X EPS" and similar) as a single low-detail source, not as independent confirmation."""

    # Use custom config if provided, otherwise defaults
    analysis_instructions = req.analysis_instructions if req.analysis_instructions else default_analysis_instructions
    quality_guidelines = req.quality_guidelines if req.quality_guidelines else default_quality_guidelines

    # Build dynamic topic label and focus based on topic and org profile
    # This is computed first so it can be used in both custom and default prompts
    topic_label = "the selected topics"  # Default generic label
    topic_focus = "strategic business developments, industry trends, and emerging opportunities"  # Default generic

    if req.topic:
        # Use topic name as the label
        topic_label = req.topic
        # Map common topics to focus descriptions
        topic_focus_map = {
            "AI and Machine Learning": "AI's strategic, technical, and societal impacts",
            "Technology": "technological developments, digital transformation, and innovation",
            "Business": "market dynamics, competitive landscape, and business strategy",
            "Finance": "financial markets, investment trends, and economic indicators",
            "Healthcare": "healthcare innovations, regulatory changes, and industry developments",
            "Energy": "energy markets, sustainability initiatives, and industry transitions",
            "Cybersecurity": "security threats, vulnerabilities, compliance requirements, and risk management",
        }
        topic_focus = topic_focus_map.get(req.topic, f"{req.topic.lower()} developments, trends, and strategic implications")
    elif topics_list:
        # Multiple topics selected
        topic_label = ', '.join(topics_list[:3]) + ('...' if len(topics_list) > 3 else '')

    # If org profile exists, use its context for more specific focus
    if req.profile_id and profile_context:
        # Extract key concerns and priorities from profile for topic focus
        try:
            from app.database_query_facade import DatabaseQueryFacade
            profile_row = DatabaseQueryFacade(db, logger).get_organisational_profile(req.profile_id)
            if profile_row:
                import json
                key_concerns = json.loads(profile_row['key_concerns']) if profile_row['key_concerns'] else []
                strategic_priorities = json.loads(profile_row['strategic_priorities']) if profile_row['strategic_priorities'] else []
                org_focus = key_concerns + strategic_priorities
                if org_focus:
                    topic_focus = ', '.join(org_focus[:5])  # Limit to top 5
                # Use industry for topic label if no specific topic
                if not req.topic and profile_row.get('industry'):
                    topic_label = f"{profile_row['industry']} news and developments"
        except Exception as e:
            logger.warning(f"Could not extract org profile focus: {e}")

    # Check if custom system prompt provided
    if req.system_prompt:
        # Use custom system prompt with placeholder replacement
        system_prompt = req.system_prompt.replace('{topic}', req.topic or 'the selected topics')
        system_prompt = system_prompt.replace('{topic_label}', topic_label)
        system_prompt = system_prompt.replace('{topic_focus}', topic_focus)
        system_prompt = system_prompt.replace('{profile_context}', profile_context)
        system_prompt = system_prompt.replace('{analysis_instructions}', analysis_instructions)
        system_prompt = system_prompt.replace('{quality_guidelines}', quality_guidelines)
        system_prompt = system_prompt.replace('{ontology_text}', ontology_text)
        logger.info(f"Using custom system prompt for incident tracking on {topic_label}")
    else:
        # Default system prompt
        system_prompt = f"""You are a threat intelligence analyst tracking incidents, entities, and events in {topic_label}, with focus on {topic_focus}.

IMPORTANT: Assess credibility and plausibility. Treat extraordinary, self-reported breakthroughs with skepticism.
Use factual_reporting, MBFC credibility, and bias indicators. Down-rank or flag items from low/mixed credibility or fringe bias sources.

{profile_context}

{analysis_instructions}

{quality_guidelines}

{ontology_text}

Required fields for each item:
- name: concise, factual headline (what happened)
- type: incident | entity | event | expertise | informed_insider | trend_signal | strategic_shift
- subtype: from the allowed list for the chosen type
- description: FACTUAL summary of what happened/is happening - include who, what, when, where. "When" is the event date the articles state; if they state none, write "reported on <Published date>". "Published" is the day the source ran the piece, not the day the event happened; a study, guideline or report is dated by its own release, which may be months or years earlier. Do NOT include organizational implications, calls to action, or mission statements. Keep it objective and news-focused.
- article_uris
- timeline: {{"event_date": "<when it happened as the articles state it, ISO date, or null when they do not say>", "published": "<earliest Published date among the cited articles>"}}
- significance: low | medium | high (reduce if credibility concerns exist)
- investigation_leads
- related_entities: only names that appear in the cited articles; never add the organization this analysis is for, or its competitors, to an item that does not mention them
- plausibility: likely | questionable | implausible
- source_quality: high | mixed | low
- misinfo_flags: [] e.g., "extraordinary_claim", "no_independent_verification", "low_factuality_source", "fringe_bias"
- credibility_summary: 1-2 sentence rationale
- organizational_relevance: 1-2 sentences explaining why this is specifically relevant to the organization's priorities, concerns, or strategic objectives (THIS is where organizational context belongs, NOT in description)

Devil's Advocate Smell Test:
- Add a "devils_advocate" field with brief caution if the claim appears hyperbolic or extraordinary relative to typical evidence.
- Use label "Hyperbolic Claim" when applicable.

Output a pure JSON array only."""

    return system_prompt


async def _call_incident_model(req: "_IncidentTrackingRequest", system_prompt: str,
                               user_prompt: str) -> List[Dict]:
    """One call; returns the parsed incident array. Raises on a model error or an
    answer that cannot be parsed."""
    # Generate analysis
    from app.ai_models import LiteLLMModel
    from fastapi.concurrency import run_in_threadpool
    
    model_name = req.model  # Use model from frontend
    ai_model = LiteLLMModel.get_instance(model_name)
    if not ai_model:
        raise HTTPException(status_code=500, detail=f"Failed to initialize model {model_name}")
    
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt}
    ]
    
    # Without an explicit cap the provider default (about 36k characters on
    # bedrock-kimi-k2-5) cut most 100-article answers mid-array; the repair then
    # kept only the incidents before the cut (bugfixing, 13 Oct 2026).
    response_str = await run_in_threadpool(ai_model.generate_response, messages, max_tokens=16000)

    # Check for error messages from AI model. An answer that holds a JSON array
    # is an answer, even when an incident's text says "unavailable".
    if response_str and "[" not in response_str and (
            "⚠️" in response_str or "unavailable" in response_str.lower()):
        logger.error(f"LLM returned error message for incident tracking: {response_str}")
        raise HTTPException(status_code=500, detail=response_str)

    # Parse response
    incidents = []
    if response_str:
        try:
            import re
            import json as json_module
            json_match = re.search(r'\[.*\]', response_str, re.DOTALL)
            if json_match:
                raw = json_match.group()
                try:
                    incidents = json_module.loads(raw)
                except json_module.JSONDecodeError as je:
                    # A 30k+ character array with one bad delimiter used to
                    # cost the whole highlights panel (bugfixing 2026-09-08,
                    # kimi-k2.5, char 37318 of 37k). Repair before giving up.
                    import json_repair
                    repaired = json_repair.loads(raw)
                    if not isinstance(repaired, list):
                        raise je
                    logger.warning(
                        f"Incident tracking JSON repaired after parse error ({je}); "
                        f"{len(repaired)} incidents recovered")
                    incidents = repaired
        except json_module.JSONDecodeError as je:
            logger.error(f"Failed to parse incident tracking response: {je}")
            raise ValueError(f"Failed to parse LLM response: {je}")

    return incidents


def _postprocess_incidents(incidents: List[Dict], articles: List, db) -> None:
    """Dates, unstated years and credibility, in place, against the cited articles."""
    # The prompt asks for timeline as {"event_date", "published"} so the model
    # dates the event by what the articles say. Every reader of an incident
    # (cards, saved incidents, briefings) expects timeline as a date string,
    # so flatten it here: the event date when the articles state one, else
    # "reported <published>". The two parts stay on the item as fields.
    for inc in incidents:
        if not isinstance(inc, dict):
            continue
        tl = inc.get("timeline")
        if isinstance(tl, dict):
            inc["event_date"] = tl.get("event_date") if isinstance(tl.get("event_date"), str) else None
            inc["published"] = tl.get("published") if isinstance(tl.get("published"), str) else None
            date_incident_timeline(inc)
    demote_unstated_incident_days(incidents, articles)

    try:
        _art_rows = [a if isinstance(a, dict) else {'uri': a[0], 'title': a[1], 'publication_date': a[4]}
                     for a in articles]
        _cited = sorted({u for inc in incidents if isinstance(inc, dict)
                         for u in (inc.get("article_uris") or []) if isinstance(u, str)})
        _raw = {}
        if _cited:
            _ph = ",".join("?" for _ in _cited)
            for r in db.fetch_all(f"SELECT uri, raw_markdown FROM raw_articles WHERE uri IN ({_ph})", _cited):
                _u, _md = (r["uri"], r["raw_markdown"]) if isinstance(r, dict) else (r[0], r[1])
                _raw[_u] = _md or ""
        _text_by_uri = {a['uri']: ((a.get('title') or "") + "\n" + _raw[a['uri']])
                        for a in _art_rows if _raw.get(a.get('uri'))}
        strip_unstated_incident_years(
            incidents, _text_by_uri, {a['uri']: a.get('publication_date') for a in _art_rows})
    except Exception as _yr_err:
        logger.warning(f"Incident year check skipped: {_yr_err}")

    # --- Credibility post-processing and safeguards ---
    # Build URI -> credibility map from fetched articles
    def _norm_str(val):
        return (val or '').strip().lower() if isinstance(val, str) else ''

    def _row_to_dict(row):
        if isinstance(row, dict):
            return row
        return {
            'uri': row[0], 'title': row[1], 'summary': row[2], 'news_source': row[3],
            'publication_date': row[4], 'category': row[5], 'sentiment': row[6],
            'bias': row[7] if len(row) > 7 else None,
            'factual_reporting': row[8] if len(row) > 8 else None,
            'mbfc_credibility_rating': row[9] if len(row) > 9 else None,
            'bias_source': row[10] if len(row) > 10 else None,
        }

    article_dicts = [_row_to_dict(a) for a in articles]
    uri_to_cred = {}
    for a in article_dicts:
        factual = _norm_str(a.get('factual_reporting'))
        cred = _norm_str(a.get('mbfc_credibility_rating'))
        bias = _norm_str(a.get('bias'))
        is_low_factual = factual in {'low', 'mixed', 'questionable'}
        is_low_cred = cred in {'low', 'mixed', 'questionable'}
        is_fringe = any(t in bias for t in ['extreme', 'conspiracy', 'fringe', 'propaganda'])
        source_quality = 'high'
        if is_low_factual or is_low_cred:
            source_quality = 'mixed'
        if is_low_factual and is_low_cred:
            source_quality = 'low'
        flags = []
        if is_low_factual:
            flags.append('low_factuality_source')
        if is_low_cred:
            flags.append('low_credibility_source')
        if is_fringe:
            flags.append('fringe_bias')
        uri_to_cred[a['uri']] = {
            'source_quality': source_quality,
            'factual_reporting': a.get('factual_reporting'),
            'mbfc_credibility_rating': a.get('mbfc_credibility_rating'),
            'bias': a.get('bias'),
            'flags': flags,
            'news_source': a.get('news_source'),
            'title': a.get('title')
        }

    def _is_extraordinary(text: str) -> bool:
        t = (text or '').lower()
        return any(k in t for k in ['sovereign agi', 'artificial general intelligence', 'agi achieved', 'cryptographic proof of agi', 'self-declared agi'])

    # Enrich incidents: add plausibility/source_quality/misinfo_flags, adjust significance
    for inc in incidents or []:
        name = inc.get('name') or ''
        desc = inc.get('description') or ''
        uris = []
        if isinstance(inc.get('article_uris'), list):
            uris.extend([u for u in inc['article_uris'] if u])
        if isinstance(inc.get('articles'), list):
            for a in inc['articles']:
                if isinstance(a, dict) and a.get('uri'):
                    uris.append(a['uri'])
        # Aggregate credibility
        # A story is as well sourced as its best source: one credible outlet
        # carrying it is enough. Taking the worst source instead marked down
        # every widely reported story once the window merge gave it dozens of
        # articles (bugfixing, 13 Oct 2026: 47-article stories rated "mixed").
        qualities = [uri_to_cred[u]['source_quality'] for u in uris if u in uri_to_cred]
        derived_source_quality = 'high'
        if qualities and 'high' not in qualities:
            derived_source_quality = 'mixed' if 'mixed' in qualities else 'low'

        # Merge flags; weak-source flags only matter when no credible source carries it
        flags = set(inc.get('misinfo_flags') or [])
        if derived_source_quality != 'high':
            for u in uris:
                credinfo = uri_to_cred.get(u)
                if credinfo:
                    for f in credinfo['flags']:
                        flags.add(f)

        # Extraordinary claim heuristic
        if _is_extraordinary(name) or _is_extraordinary(desc):
            flags.add('extraordinary_claim')
            if derived_source_quality != 'high':
                flags.add('no_independent_verification')

        # Determine plausibility
        explicit_plaus = (inc.get('plausibility') or '').lower()
        if explicit_plaus in {'likely', 'questionable', 'implausible'}:
            plausibility = explicit_plaus
        else:
            if 'extraordinary_claim' in flags and derived_source_quality != 'high':
                plausibility = 'implausible'
            elif derived_source_quality == 'mixed':
                plausibility = 'questionable'
            elif derived_source_quality == 'low':
                plausibility = 'implausible'
            else:
                plausibility = 'likely'

        # Adjust significance conservatively on low credibility
        sig = (inc.get('significance') or '').lower()
        if sig in {'high', 'medium', 'low'}:
            if plausibility == 'implausible' or derived_source_quality == 'low':
                sig = 'low'
            elif plausibility == 'questionable' or derived_source_quality == 'mixed':
                if sig == 'high':
                    sig = 'medium'
        else:
            sig = 'low' if derived_source_quality != 'high' else 'medium'

        # Credibility summary
        summary_bits = []
        if derived_source_quality != 'high':
            summary_bits.append(f"source_quality={derived_source_quality}")
        if 'extraordinary_claim' in flags:
            summary_bits.append('extraordinary_claim')
        if 'no_independent_verification' in flags:
            summary_bits.append('no_independent_verification')
        credibility_summary = inc.get('credibility_summary') or (
            ('; '.join(summary_bits) or 'sources appear credible')
        )

        # Write back
        inc['source_quality'] = derived_source_quality
        inc['plausibility'] = plausibility
        inc['misinfo_flags'] = sorted(list(flags))
        inc['credibility_summary'] = credibility_summary
        inc['significance'] = sig



@router.post("/incident-tracking")
async def analyze_incidents(
    req: _IncidentTrackingRequest,
    session=Depends(verify_session_optional),
):
    """Track specific incidents, entities, and events for threat hunting."""
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        # Get topics list (backward compatible)
        topics_list = req.get_topics_list()

        # Build cache key from sorted topics for consistent caching
        topics_str = ','.join(sorted(topics_list)) if topics_list else 'all_topics'

        # cache_only = the page-load path. Opening the Highlights view must never
        # block on LLM generation; the anchored cache key moves with every newly
        # collected article, so a plain load used to regenerate almost every time.
        # Serve the newest stored analysis for this topic set, or an empty result
        # the UI reads as "press Generate". No article query, no model call.
        # An analysis older than the window is never served: wileytest showed a
        # 1 July analysis (every incident dated 30 June) on 13 Oct, and one of
        # its incidents went into that day's briefing.
        if req.cache_only:
            from sqlalchemy import text as _sql_text
            row = db.facade._fetchone_with_rollback(_sql_text("""
                SELECT content FROM article_analysis_cache
                WHERE analysis_type = :at AND model_used = 'incident_analysis'
                  AND generated_at >= NOW() - make_interval(days => :days)
                ORDER BY (article_uri = :anchor) DESC, generated_at DESC LIMIT 1
            """), {"at": f"incident_tracking_{topics_str}", "days": req.days_limit,
                   "anchor": f"window|{req.days_limit}"},
                operation_name="incident tracking cache_only lookup")
            if row and row[0]:
                logger.info(f"Cache-only: serving latest stored incident tracking for {topics_str}")
                import json
                cached = json.loads(row[0])
                # Stored rows predate the partial-date rule; apply it on the way out.
                for _inc in (cached.get("incidents") or []) if isinstance(cached, dict) else []:
                    date_incident_timeline(_inc)
                return cached
            return {"incidents": [], "message": "No cached highlights yet. Use Generate to build them."}

        from datetime import datetime, timedelta

        if req.start_date and req.end_date:
            start_d = datetime.strptime(req.start_date, '%Y-%m-%d').date()
            end_d = datetime.strptime(req.end_date, '%Y-%m-%d').date()
        else:
            end_d = datetime.now().date()
            start_d = end_d - timedelta(days=req.days_limit)

        # Generate reads the whole window (app/services/incident_days.py). The
        # page asks for background=true and polls the job; other callers (the
        # daily briefing compose) wait for the result.
        # keyword_monitor builds its own request class without the newer fields.
        if getattr(req, "background", False):
            from app.services import incident_days
            job_id = incident_days.start_job(
                lambda progress: _incident_tracking_window(
                    req, db, topics_list, topics_str, start_d, end_d, progress))
            return {"job_id": job_id, "status": "running"}
        return await _incident_tracking_window(req, db, topics_list, topics_str, start_d, end_d)

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error in incident tracking: %s", exc, exc_info=True)
        error_detail = str(exc)
        if "⚠️" in error_detail:
            raise HTTPException(status_code=500, detail=error_detail)
        raise HTTPException(status_code=500, detail=f"Incident tracking error: {error_detail}")


@router.get("/incident-tracking/jobs/{job_id}")
async def incident_tracking_job(job_id: str, session=Depends(verify_session_optional)):
    """Progress, then the result, of a Generate started with background=true."""
    from app.services import incident_days
    job = incident_days.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Unknown or expired job")
    return job


WRITE_UP_CHUNK = 10
WRITE_UP_ARTICLES = 6


async def _write_up_incidents(req, incidents: List[Dict], db) -> tuple:
    """The full write-up for the incidents that survived the merge: description,
    leads, credibility and organisational relevance, from their own articles and
    the page's prompt settings. An incident whose write-up fails keeps its short
    record from the daily reading. Returns (incidents, number written up)."""
    import asyncio
    from sqlalchemy import text as _t
    if not incidents:
        return incidents, 0
    picked = {i: [u for u in (inc.get('article_uris') or []) if isinstance(u, str)][:WRITE_UP_ARTICLES]
              for i, inc in enumerate(incidents)}
    # Dates are checked against more of the cited articles than the write-up reads.
    checked = {i: [u for u in (inc.get('article_uris') or []) if isinstance(u, str)][:DATE_CHECK_ARTICLES]
               for i, inc in enumerate(incidents)}
    uris = sorted({u for us in checked.values() for u in us})

    def _rows():
        conn = db._temp_get_connection()
        try:
            return {r["uri"]: dict(r) for r in conn.execute(_t("""
                SELECT uri, title, summary, news_source, publication_date, category, sentiment, topic,
                       bias, factual_reporting, mbfc_credibility_rating, bias_source
                FROM articles WHERE uri = ANY(:u)"""), {"u": uris}).mappings()}
        finally:
            conn.close()

    rows = await asyncio.to_thread(_rows)
    for i, inc in enumerate(incidents):
        demote_unstated_event_day(inc, [rows[u] for u in checked[i] if u in rows])
    system_prompt = await asyncio.to_thread(_incident_system_prompt, req, db)
    sem = asyncio.Semaphore(4)
    written = {}

    async def chunk(ids: List[int]):
        parts = []
        for i in ids:
            inc = incidents[i]
            arts = [rows[u] for u in picked[i] if u in rows]
            parts.append(
                f"### Development {i + 1}: {inc.get('name')}\n"
                f"Draft type: {inc.get('type')}/{inc.get('subtype')} | draft significance: "
                f"{inc.get('significance')} | event date: {inc.get('event_date') or 'not stated'}\n"
                f"Draft note: {inc.get('description') or ''}\n"
                f"Source articles:\n{_format_incident_articles(arts)}")
        user_prompt = (
            f"Below are {len(ids)} developments already identified in the collected articles, each "
            "with its source articles. Write one full item per development, in the same order, "
            "using only that development's own articles. Give every item an \"id\" field with the "
            "development's number.\n\n" + "\n\n".join(parts))
        async with sem:
            try:
                out = await _call_incident_model(req, system_prompt, user_prompt)
            except Exception as e:  # noqa: BLE001
                logger.warning(f"incident write-up failed for {len(ids)} incidents: {e}")
                return
        for item in out:
            if not isinstance(item, dict):
                continue
            try:
                n = int(item.get("id")) - 1
            except (TypeError, ValueError):
                continue
            if n in ids and n not in written:
                written[n] = item

    order = list(range(len(incidents)))
    await asyncio.gather(*(chunk(order[k:k + WRITE_UP_CHUNK])
                           for k in range(0, len(order), WRITE_UP_CHUNK)))

    out = []
    for i, base in enumerate(incidents):
        item = written.get(i)
        if item is None:
            # Short record only: give it the timeline shape the cards expect.
            base = dict(base)
            base["timeline"] = {"event_date": base.get("event_date"), "published": base.get("published")}
            out.append(base)
            continue
        item.pop("id", None)
        merged = {**base, **item}
        # The merge decided which articles carry the story; keep all of them.
        merged["article_uris"] = base.get("article_uris") or item.get("article_uris") or []
        if not isinstance(merged.get("timeline"), dict):
            merged["timeline"] = {"event_date": item.get("event_date") or base.get("event_date"),
                                  "published": base.get("published")}
        out.append(merged)
    await asyncio.to_thread(_postprocess_incidents, out, list(rows.values()), db)
    for inc in out:
        # An event date after the newest cited article is a plan, not an event
        # ("for 2027 deployment" came back as 2027-01-01). Keep it as a period.
        pubs = [str(rows[u].get("publication_date") or "")[:10]
                for u in (inc.get("article_uris") or []) if u in rows]
        newest = max(pubs + [str(inc.get("published") or "")[:10]])
        ev = inc.get("event_date")
        if isinstance(ev, str) and newest and ev[:10] > newest:
            inc["event_period"] = ev
            inc["event_date"] = None
        demote_unstated_event_day(inc, [rows[u] for u in (inc.get("article_uris") or [])[:DATE_CHECK_ARTICLES]
                                        if u in rows])
        date_incident_timeline(inc)
    return out, len(written)


async def _incident_tracking_window(req, db, topics_list, topics_str, start_d, end_d, progress=None) -> Dict:
    """Read every article in the window (one topic-day slice at a time, reusing
    slices already read), merge and rank across the window, save the result for
    page loads, and return it."""
    import asyncio
    from sqlalchemy import text as _t
    from app.services import incident_days

    def _all_topics():
        conn = db._temp_get_connection()
        try:
            return [r[0] for r in conn.execute(_t(
                "SELECT DISTINCT topic FROM articles WHERE publication_date >= :s AND topic IS NOT NULL"),
                {"s": start_d.isoformat()}).fetchall()]
        finally:
            conn.close()

    topics = topics_list or await asyncio.to_thread(_all_topics)
    window = await incident_days.read_window(req, db, topics, start_d, end_d, progress)
    stats = window["stats"]
    period = f"{start_d.isoformat()} to {end_d.isoformat()}"
    if stats["articles_total"] == 0:
        topics_display = ', '.join(topics_list) if topics_list else 'all topics'
        return {"incidents": [], "message": f"No articles found for topics '{topics_display}' in date range {period}"}

    incidents, merge_method = await incident_days.merge_and_rank(
        window["candidates"], topics, start_d, end_d, incident_days.DAY_MODEL,
        getattr(req, "max_incidents", incident_days.MERGE_LIMIT_DEFAULT),
        per_topic=getattr(req, "per_topic", incident_days.PER_TOPIC_DEFAULT))
    if progress:
        progress({**stats, "phase": "writing", "incidents": len(incidents)})
    incidents, written = await _write_up_incidents(req, incidents, db)

    # Statuses (seen / deleted) are keyed by incident name under the first topic.
    primary_topic = topics_list[0] if topics_list else None
    incident_statuses = db.get_incident_status(primary_topic) if primary_topic else {}
    kept = []
    for inc in incidents:
        status = incident_statuses.get(inc.get('name', ''), 'active')
        if status != 'deleted':
            inc['status'] = status
            kept.append(inc)

    # Article cards: title, source and credibility for every cited URI.
    cited = sorted({u for inc in kept for u in (inc.get('article_uris') or []) if isinstance(u, str)})

    def _meta():
        if not cited:
            return {}
        conn = db._temp_get_connection()
        try:
            out = {}
            for r in conn.execute(_t("""
                SELECT uri, title, news_source, publication_date, factual_reporting,
                       mbfc_credibility_rating, bias, topic
                FROM articles WHERE uri = ANY(:u)"""), {"u": cited}).mappings():
                out[r["uri"]] = {k: r[k] for k in ("title", "news_source", "publication_date",
                                                   "factual_reporting", "mbfc_credibility_rating",
                                                   "bias", "topic")}
            return out
        finally:
            conn.close()

    meta = await asyncio.to_thread(_meta)
    for inc in kept:
        uris = [u for u in (inc.get('article_uris') or []) if isinstance(u, str)]
        inc['article_metadata'] = [{'uri': u, **meta[u]} if u in meta else {'uri': u} for u in uris]
        found = sorted({meta[u]['topic'] for u in uris if u in meta and meta[u].get('topic')})
        if found:
            inc['topic'] = found[0]
        elif len(topics_list) == 1:
            inc['topic'] = topics_list[0]

    result = {
        "incidents": kept,
        "total_articles": stats["articles_total"],
        "analysis_period": period,
        "analysis_timestamp": datetime.now().isoformat(),
        "coverage": {
            "articles_read": stats["articles_total"],
            "slices": stats["slices_total"],
            "slices_reused": stats["slices_reused"],
            "slices_incomplete": stats.get("slices_incomplete", 0),
            "batches_run": stats["batches_total"],
            "batches_failed": stats["batches_failed"],
            "candidates": stats.get("candidates", 0),
            "merge": merge_method,
            "written_up": written,
        },
    }

    try:
        await asyncio.to_thread(
            db.save_article_analysis_cache,
            article_uri=f"window|{req.days_limit}",
            analysis_type=f"incident_tracking_{topics_str}",
            content=json.dumps(result, ensure_ascii=False, default=str),
            model_used="incident_analysis",
            metadata={"topics": topics_list, "topics_str": topics_str, "start_date": start_d.isoformat(),
                      "end_date": end_d.isoformat(), "days_limit": req.days_limit,
                      "analysis_type": "incident_tracking"})
        logger.info(f"Cache SAVE: incident tracking for {topics_str} ({period}, "
                    f"{stats['articles_total']} articles, {stats['batches_total']} batches run)")
    except Exception as cache_error:
        logger.warning(f"Failed to cache incident tracking: {cache_error}")
    return result


@router.post("/incident-status/{incident_name}")
async def update_incident_status(
    incident_name: str,
    status: str = Query(..., description="New status: seen, deleted, active, or saved"),
    topic: str = Query(..., description="Topic the incident belongs to"),
    session=Depends(verify_session),
):
    """Update incident status (seen/deleted/active/saved)."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        if status not in ['seen', 'deleted', 'active', 'saved']:
            raise HTTPException(status_code=400, detail="Invalid status. Must be 'seen', 'deleted', 'active', or 'saved'")

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)
        success = facade.update_incident_status(incident_name, topic, status)

        if success:
            return {"success": True, "message": f"Incident status updated to {status}"}
        else:
            raise HTTPException(status_code=500, detail="Failed to update incident status")

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error updating incident status: %s", exc)
        raise HTTPException(status_code=500, detail="Incident status update error")


@router.get("/incidents/saved")
async def get_saved_incidents(
    topic: str = Query(..., description="Topic to get saved incidents for"),
    session=Depends(verify_session),
):
    """Get list of saved incident names for a topic."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)
        statuses = facade.get_incident_statuses(topic)
        saved_incidents = [name for name, status in statuses.items() if status == 'saved']

        return {"saved_incidents": saved_incidents}

    except Exception as exc:
        logger.error("Error getting saved incidents: %s", exc)
        raise HTTPException(status_code=500, detail="Error retrieving saved incidents")


class _IncidentPreferenceRequest(BaseModel):
    """Request model for recording incident preferences."""
    incident_name: str
    preference: str  # 'more' or 'less'
    incident_data: dict = {}  # Extended data for fine-tuning


class _ClearIncidentPreferenceRequest(BaseModel):
    """Request model for clearing an incident preference."""
    incident_name: str


@router.post("/incident-preference")
async def record_incident_preference(
    request: _IncidentPreferenceRequest,
    session=Depends(verify_session),
):
    """Record more/less like this preference for an incident."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        if request.preference not in ['more', 'less']:
            raise HTTPException(status_code=400, detail="Invalid preference. Must be 'more' or 'less'")

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)

        # Get current preferences
        username = session.get('user', {}).get('username')
        if not username:
            raise HTTPException(status_code=401, detail="User not authenticated")
        current_prefs = facade.get_user_preference(username, 'incident_preferences') or {}

        # Ensure we have proper list structure (handle legacy data)
        if not isinstance(current_prefs.get('more_like'), list):
            current_prefs['more_like'] = []
        if not isinstance(current_prefs.get('less_like'), list):
            current_prefs['less_like'] = []

        # Remove any existing preference for this incident (allows toggling)
        # Handle both dict entries and legacy non-dict entries
        current_prefs['more_like'] = [
            p for p in current_prefs['more_like']
            if isinstance(p, dict) and p.get('incident_name') != request.incident_name
        ]
        current_prefs['less_like'] = [
            p for p in current_prefs['less_like']
            if isinstance(p, dict) and p.get('incident_name') != request.incident_name
        ]

        # Build preference entry from incident data - extended for fine-tuning
        pref_entry = {
            'incident_name': request.incident_name,
            'timestamp': datetime.now().isoformat()
        }
        # Basic fields
        if request.incident_data.get('type'):
            pref_entry['type'] = request.incident_data['type']
        if request.incident_data.get('topic'):
            pref_entry['topic'] = request.incident_data['topic']
        if request.incident_data.get('entities'):
            pref_entry['entities'] = request.incident_data['entities'][:10]  # Expanded from 3 to 10

        # Enhanced fields for fine-tuning
        if request.incident_data.get('summary'):
            pref_entry['summary'] = request.incident_data['summary'][:2000]  # Limit length
        if request.incident_data.get('article_urls'):
            pref_entry['article_urls'] = request.incident_data['article_urls'][:10]
        if request.incident_data.get('article_titles'):
            pref_entry['article_titles'] = request.incident_data['article_titles'][:10]
        if request.incident_data.get('significance'):
            pref_entry['significance'] = request.incident_data['significance']
        if request.incident_data.get('velocity'):
            pref_entry['velocity'] = request.incident_data['velocity']
        if request.incident_data.get('browsing_topic'):
            pref_entry['browsing_topic'] = request.incident_data['browsing_topic']

        # Add to appropriate list
        target_list = 'more_like' if request.preference == 'more' else 'less_like'
        current_prefs[target_list].append(pref_entry)

        # Keep only last 500 preferences per category (increased from 50 for fine-tuning)
        current_prefs['more_like'] = current_prefs['more_like'][-500:]
        current_prefs['less_like'] = current_prefs['less_like'][-500:]

        # Save updated preferences
        try:
            success = facade.set_user_preference(username, 'incident_preferences', current_prefs)
        except Exception as db_err:
            import traceback
            logger.error(f"Database error saving preference: {db_err}\n{traceback.format_exc()}")
            raise HTTPException(status_code=500, detail=f"Database error: {str(db_err)}")

        if success:
            return {"success": True, "message": f"Preference '{request.preference}' recorded"}
        else:
            raise HTTPException(status_code=500, detail="Failed to save preference (returned False)")

    except HTTPException:
        raise
    except Exception as exc:
        import traceback
        logger.error("Error recording incident preference: %s\n%s", exc, traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"Error recording preference: {str(exc)}")


@router.delete("/incident-preference")
async def clear_incident_preference(
    request: _ClearIncidentPreferenceRequest,
    session=Depends(verify_session),
):
    """Clear a preference for an incident (toggle off)."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)

        # Get current preferences
        username = session.get('user', {}).get('username')
        if not username:
            raise HTTPException(status_code=401, detail="User not authenticated")
        current_prefs = facade.get_user_preference(username, 'incident_preferences') or {}

        # Ensure we have proper list structure (handle legacy data)
        if not isinstance(current_prefs.get('more_like'), list):
            current_prefs['more_like'] = []
        if not isinstance(current_prefs.get('less_like'), list):
            current_prefs['less_like'] = []

        # Remove the incident from both lists
        original_more_count = len(current_prefs['more_like'])
        original_less_count = len(current_prefs['less_like'])

        current_prefs['more_like'] = [
            p for p in current_prefs['more_like']
            if isinstance(p, dict) and p.get('incident_name') != request.incident_name
        ]
        current_prefs['less_like'] = [
            p for p in current_prefs['less_like']
            if isinstance(p, dict) and p.get('incident_name') != request.incident_name
        ]

        removed = (
            original_more_count != len(current_prefs['more_like']) or
            original_less_count != len(current_prefs['less_like'])
        )

        # Save updated preferences
        try:
            success = facade.set_user_preference(username, 'incident_preferences', current_prefs)
        except Exception as db_err:
            import traceback
            logger.error(f"Database error clearing preference: {db_err}\n{traceback.format_exc()}")
            raise HTTPException(status_code=500, detail=f"Database error: {str(db_err)}")

        if success:
            if removed:
                return {"success": True, "message": "Preference cleared"}
            else:
                return {"success": True, "message": "No preference found to clear"}
        else:
            raise HTTPException(status_code=500, detail="Failed to clear preference (returned False)")

    except HTTPException:
        raise
    except Exception as exc:
        import traceback
        logger.error("Error clearing incident preference: %s\n%s", exc, traceback.format_exc())
        raise HTTPException(status_code=500, detail=f"Error clearing preference: {str(exc)}")


@router.get("/incident-preferences")
async def get_incident_preferences(
    session=Depends(verify_session),
):
    """Get user's incident preferences for AI ranking."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)
        username = session.get('user', {}).get('username')
        if not username:
            raise HTTPException(status_code=401, detail="User not authenticated")
        prefs = facade.get_user_preference(username, 'incident_preferences') or {}

        # Ensure we return proper structure with only valid dict entries
        result = {
            'more_like': [
                p for p in (prefs.get('more_like') or [])
                if isinstance(p, dict) and p.get('incident_name')
            ],
            'less_like': [
                p for p in (prefs.get('less_like') or [])
                if isinstance(p, dict) and p.get('incident_name')
            ]
        }

        return result

    except Exception as exc:
        logger.error("Error getting incident preferences: %s", exc)
        raise HTTPException(status_code=500, detail="Error retrieving preferences")


# ------------------------------------------------------------------
# Briefing preference endpoints (more/less like this)
# ------------------------------------------------------------------

class _BriefingPreferenceData(BaseModel):
    """Extended data for briefing preferences (for fine-tuning)."""
    summary: Optional[str] = None
    category: Optional[str] = None
    executive_takeaway: Optional[str] = None
    strategic_relevance: Optional[str] = None
    signal_strength: Optional[str] = None
    risk_opportunity: Optional[str] = None
    time_horizon: Optional[str] = None
    source: Optional[str] = None
    url: Optional[str] = None


class _BriefingPreferenceRequest(BaseModel):
    """Request model for recording briefing preferences."""
    headline: str
    preference: str  # 'more' or 'less'
    briefing_data: Optional[_BriefingPreferenceData] = None


class _ClearBriefingPreferenceRequest(BaseModel):
    """Request model for clearing a briefing preference."""
    headline: str


class _HideBriefingRequest(BaseModel):
    """Request model for hiding a briefing story."""
    headline: str


@router.post("/briefing-preference")
async def record_briefing_preference(
    request: _BriefingPreferenceRequest,
    session=Depends(verify_session),
):
    """Record more/less like this preference for a briefing story."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        if request.preference not in ['more', 'less']:
            raise HTTPException(status_code=400, detail="Invalid preference. Must be 'more' or 'less'")

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)

        # Get current preferences
        username = session.get('user', {}).get('username')
        if not username:
            raise HTTPException(status_code=401, detail="User not authenticated")
        current_prefs = facade.get_user_preference(username, 'briefing_preferences') or {}

        # Ensure we have proper list structure
        if not isinstance(current_prefs.get('more_like'), list):
            current_prefs['more_like'] = []
        if not isinstance(current_prefs.get('less_like'), list):
            current_prefs['less_like'] = []

        # Remove any existing preference for this briefing (allows toggling)
        current_prefs['more_like'] = [
            p for p in current_prefs['more_like']
            if isinstance(p, dict) and p.get('headline') != request.headline
        ]
        current_prefs['less_like'] = [
            p for p in current_prefs['less_like']
            if isinstance(p, dict) and p.get('headline') != request.headline
        ]

        # Build new preference entry with enriched data
        new_entry = {
            'headline': request.headline,
            'timestamp': datetime.now().isoformat(),
        }
        if request.briefing_data:
            data = request.briefing_data
            if data.summary:
                new_entry['summary'] = data.summary
            if data.category:
                new_entry['category'] = data.category
            if data.executive_takeaway:
                new_entry['executive_takeaway'] = data.executive_takeaway
            if data.strategic_relevance:
                new_entry['strategic_relevance'] = data.strategic_relevance
            if data.signal_strength:
                new_entry['signal_strength'] = data.signal_strength
            if data.risk_opportunity:
                new_entry['risk_opportunity'] = data.risk_opportunity
            if data.time_horizon:
                new_entry['time_horizon'] = data.time_horizon
            if data.source:
                new_entry['source'] = data.source
            if data.url:
                new_entry['url'] = data.url

        # Add to appropriate list
        if request.preference == 'more':
            current_prefs['more_like'].append(new_entry)
        else:
            current_prefs['less_like'].append(new_entry)

        # Save updated preferences
        facade.set_user_preference(username, 'briefing_preferences', current_prefs)

        return {"success": True, "message": f"Briefing preference '{request.preference}' recorded"}

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error recording briefing preference: %s", exc)
        raise HTTPException(status_code=500, detail="Error recording preference")


@router.delete("/briefing-preference")
async def clear_briefing_preference(
    request: _ClearBriefingPreferenceRequest,
    session=Depends(verify_session),
):
    """Clear a preference for a briefing story (toggle off)."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)

        # Get current preferences
        username = session.get('user', {}).get('username')
        if not username:
            raise HTTPException(status_code=401, detail="User not authenticated")
        current_prefs = facade.get_user_preference(username, 'briefing_preferences') or {}

        # Ensure we have proper list structure
        if not isinstance(current_prefs.get('more_like'), list):
            current_prefs['more_like'] = []
        if not isinstance(current_prefs.get('less_like'), list):
            current_prefs['less_like'] = []

        # Remove the briefing from both lists
        original_more_count = len(current_prefs['more_like'])
        original_less_count = len(current_prefs['less_like'])

        current_prefs['more_like'] = [
            p for p in current_prefs['more_like']
            if isinstance(p, dict) and p.get('headline') != request.headline
        ]
        current_prefs['less_like'] = [
            p for p in current_prefs['less_like']
            if isinstance(p, dict) and p.get('headline') != request.headline
        ]

        removed = (original_more_count - len(current_prefs['more_like'])) + \
                  (original_less_count - len(current_prefs['less_like']))

        if removed > 0:
            facade.set_user_preference(username, 'briefing_preferences', current_prefs)
            return {"success": True, "message": "Briefing preference cleared"}
        else:
            return {"success": True, "message": "No preference found to clear"}

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error clearing briefing preference: %s", exc)
        raise HTTPException(status_code=500, detail="Error clearing preference")


@router.get("/briefing-preferences")
async def get_briefing_preferences(
    session=Depends(verify_session),
):
    """Get user's briefing preferences for AI ranking."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)
        username = session.get('user', {}).get('username')
        if not username:
            raise HTTPException(status_code=401, detail="User not authenticated")
        prefs = facade.get_user_preference(username, 'briefing_preferences') or {}

        # Ensure we return proper structure with only valid dict entries
        result = {
            'more_like': [
                p for p in (prefs.get('more_like') or [])
                if isinstance(p, dict) and p.get('headline')
            ],
            'less_like': [
                p for p in (prefs.get('less_like') or [])
                if isinstance(p, dict) and p.get('headline')
            ]
        }

        return result

    except Exception as exc:
        logger.error("Error getting briefing preferences: %s", exc)
        raise HTTPException(status_code=500, detail="Error retrieving preferences")


# ------------------------------------------------------------------
# Briefing hide endpoint
# ------------------------------------------------------------------

@router.post("/briefing-hide")
async def hide_briefing(
    request: _HideBriefingRequest,
    session=Depends(verify_session),
):
    """Hide a briefing story from future display."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)

        username = session.get('user', {}).get('username')
        if not username:
            raise HTTPException(status_code=401, detail="User not authenticated")

        # Get current hidden briefings
        hidden = facade.get_user_preference(username, 'hidden_briefings') or []
        if not isinstance(hidden, list):
            hidden = []

        # Add if not already hidden
        if request.headline not in hidden:
            hidden.append(request.headline)
            facade.set_user_preference(username, 'hidden_briefings', hidden)
            return {"success": True, "message": "Briefing hidden"}
        else:
            return {"success": True, "message": "Briefing already hidden"}

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error hiding briefing: %s", exc)
        raise HTTPException(status_code=500, detail="Error hiding briefing")


@router.delete("/briefing-hide")
async def unhide_briefing(
    request: _HideBriefingRequest,
    session=Depends(verify_session),
):
    """Unhide a briefing story."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)

        username = session.get('user', {}).get('username')
        if not username:
            raise HTTPException(status_code=401, detail="User not authenticated")

        # Get current hidden briefings
        hidden = facade.get_user_preference(username, 'hidden_briefings') or []
        if not isinstance(hidden, list):
            hidden = []

        # Remove if present
        if request.headline in hidden:
            hidden.remove(request.headline)
            facade.set_user_preference(username, 'hidden_briefings', hidden)
            return {"success": True, "message": "Briefing unhidden"}
        else:
            return {"success": True, "message": "Briefing was not hidden"}

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error unhiding briefing: %s", exc)
        raise HTTPException(status_code=500, detail="Error unhiding briefing")


@router.get("/hidden-briefings")
async def get_hidden_briefings(
    session=Depends(verify_session),
):
    """Get list of hidden briefing headlines."""
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)
        username = session.get('user', {}).get('username')
        if not username:
            raise HTTPException(status_code=401, detail="User not authenticated")

        hidden = facade.get_user_preference(username, 'hidden_briefings') or []
        if not isinstance(hidden, list):
            hidden = []

        return {"hidden_briefings": hidden}

    except Exception as exc:
        logger.error("Error getting hidden briefings: %s", exc)
        raise HTTPException(status_code=500, detail="Error retrieving hidden briefings")


# ------------------------------------------------------------------
# Article preference endpoints (more/less like this)
# ------------------------------------------------------------------

class _ArticlePreferenceRequest(BaseModel):
    """Request model for recording article preferences."""
    uri: str
    preference: str  # 'more', 'less', or 'clear'


@router.post("/article-preference")
async def record_article_preference(
    request: _ArticlePreferenceRequest,
    session=Depends(verify_session),
):
    """Record more/less like this preference for an article.

    Also stores in user_relevance_feedback table for relevance model training.
    """
    conn = None
    try:
        from app.database import get_database_instance
        from sqlalchemy import text
        import json

        if request.preference not in ['more', 'less', 'clear']:
            raise HTTPException(status_code=400, detail="Invalid preference. Must be 'more', 'less', or 'clear'")

        db = get_database_instance()
        conn = db._temp_get_connection()

        if request.preference == 'clear':
            # Clear the preference from articles table
            conn.execute(text(
                "UPDATE articles SET user_preference = NULL, preference_date = NULL WHERE uri = :uri"
            ), {"uri": request.uri})

            # Also remove from training feedback table
            conn.execute(text(
                "DELETE FROM user_relevance_feedback WHERE article_uri = :uri"
            ), {"uri": request.uri})
            conn.commit()
        else:
            # Set the preference on articles table
            conn.execute(text(
                "UPDATE articles SET user_preference = :pref, preference_date = :date WHERE uri = :uri"
            ), {"pref": request.preference, "date": datetime.now(), "uri": request.uri})
            conn.commit()

            # Also store in user_relevance_feedback for training
            # First get article context
            result = conn.execute(text(
                """SELECT topic, title, category, news_source, keyword_relevance_score
                   FROM articles WHERE uri = :uri"""
            ), {"uri": request.uri})
            article = result.fetchone()

            if article:
                topic = article[0] or "unknown"
                feedback_type = "more_like_this" if request.preference == "more" else "less_like_this"
                metadata = json.dumps({
                    "title": article[1],
                    "category": article[2],
                    "source": article[3],
                })

                # One row per (article, topic, user): update, else insert.
                # user_id used to be NULL, which a unique key never matches,
                # so each click added a row. Works before and after act_004.
                fb_params = {
                    "uri": request.uri,
                    "topic": topic,
                    "user_id": "anonymous",
                    "feedback_type": feedback_type,
                    "relevance_score": article[4],
                    "metadata": metadata,
                }
                updated = conn.execute(text("""
                    UPDATE user_relevance_feedback
                       SET user_id = :user_id,
                           feedback_type = :feedback_type,
                           relevance_score = :relevance_score,
                           article_metadata = CAST(:metadata AS jsonb),
                           created_at = NOW()
                     WHERE id = (SELECT id FROM user_relevance_feedback
                                  WHERE article_uri = :uri AND topic = :topic
                                    AND COALESCE(user_id, 'anonymous') = :user_id
                                  ORDER BY created_at DESC, id DESC LIMIT 1)
                """), fb_params)
                if not updated.rowcount:
                    conn.execute(text("""
                        INSERT INTO user_relevance_feedback
                            (article_uri, topic, user_id, feedback_type, relevance_score, article_metadata)
                        VALUES (:uri, :topic, :user_id, :feedback_type, :relevance_score, CAST(:metadata AS jsonb))
                    """), fb_params)
                conn.commit()

        return {"success": True, "message": f"Article preference '{request.preference}' recorded"}

    except HTTPException:
        raise
    except Exception as exc:
        if conn:
            conn.rollback()
        logger.error("Error recording article preference: %s", exc)
        raise HTTPException(status_code=500, detail="Error recording article preference")
    finally:
        if conn:
            conn.close()


@router.get("/article-preferences")
async def get_article_preferences(
    limit: int = Query(100, description="Max number of articles to return"),
    preference: Optional[str] = Query(None, description="Filter by preference type: 'more' or 'less'"),
    session=Depends(verify_session),
):
    """Get articles with user preferences set."""
    try:
        from app.database import get_database_instance

        db = get_database_instance()

        if preference:
            if preference not in ['more', 'less']:
                raise HTTPException(status_code=400, detail="Invalid preference filter. Must be 'more' or 'less'")
            results = db.execute(
                "SELECT uri, title, news_source, topic, user_preference, preference_date FROM articles WHERE user_preference = %s ORDER BY preference_date DESC LIMIT %s",
                (preference, limit)
            ).fetchall()
        else:
            results = db.execute(
                "SELECT uri, title, news_source, topic, user_preference, preference_date FROM articles WHERE user_preference IS NOT NULL ORDER BY preference_date DESC LIMIT %s",
                (limit,)
            ).fetchall()

        articles = []
        for row in results:
            articles.append({
                "uri": row[0],
                "title": row[1],
                "news_source": row[2],
                "topic": row[3],
                "preference": row[4],
                "preference_date": row[5].isoformat() if row[5] else None
            })

        return {"articles": articles, "count": len(articles)}

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error getting article preferences: %s", exc)
        raise HTTPException(status_code=500, detail="Error retrieving article preferences")


# ------------------------------------------------------------------
# Signal instructions endpoints for threat hunting
# ------------------------------------------------------------------

class _SignalInstructionRequest(BaseModel):
    """Request for saving signal instructions."""
    name: str = Field(..., description="Name of the signal instruction")
    description: str = Field("", description="Description of what this signal watches for")
    instruction: str = Field(..., description="LLM instruction for detecting this signal")
    topic: Optional[str] = Field(None, description="Topic to apply this signal to")
    is_active: bool = Field(True, description="Whether this signal is active")
    generate_report: bool = Field(False, description="Whether to generate reports when matches are found")
    report_prompt: Optional[str] = Field(None, description="Custom prompt for report generation")
    config: Optional[dict] = Field(None, description="Additional config (e.g., model selection)")
    # Scheduling fields
    schedule_enabled: bool = Field(False, description="Whether scheduling is enabled")
    schedule_type: Optional[str] = Field('interval', description="Schedule type: 'interval' or 'daily'")
    schedule_interval: Optional[int] = Field(None, description="Interval value")
    schedule_unit: Optional[str] = Field('hours', description="Interval unit: 'minutes', 'hours', 'days'")
    schedule_time: Optional[str] = Field(None, description="Time for daily schedules (HH:MM)")

    @field_validator('topic')
    @classmethod
    def sanitize_topic(cls, v: str) -> str:
        """Sanitize topic name - strip whitespace and normalize spaces."""
        if v:
            import re
            return re.sub(r'\s+', ' ', v.strip())
        return v


class _UpdateSignalInstructionRequest(BaseModel):
    """Request for updating signal instructions."""
    name: Optional[str] = Field(None, description="Name of the signal instruction")
    description: Optional[str] = Field(None, description="Description of what this signal watches for")
    instruction: Optional[str] = Field(None, description="LLM instruction for detecting this signal")
    topic: Optional[str] = Field(None, description="Topic to apply this signal to")
    is_active: Optional[bool] = Field(None, description="Whether this signal is active")
    generate_report: Optional[bool] = Field(None, description="Whether to generate reports")
    report_prompt: Optional[str] = Field(None, description="Custom prompt for report generation")
    config: Optional[dict] = Field(None, description="Additional config (e.g., model selection)")
    # Scheduling fields
    schedule_enabled: Optional[bool] = Field(None, description="Whether scheduling is enabled")
    schedule_type: Optional[str] = Field(None, description="Schedule type: 'interval' or 'daily'")
    schedule_interval: Optional[int] = Field(None, description="Interval value")
    schedule_unit: Optional[str] = Field(None, description="Interval unit: 'minutes', 'hours', 'days'")
    schedule_time: Optional[str] = Field(None, description="Time for daily schedules (HH:MM)")

    @field_validator('topic')
    @classmethod
    def sanitize_topic(cls, v: str) -> str:
        """Sanitize topic name - strip whitespace and normalize spaces."""
        if v:
            import re
            return re.sub(r'\s+', ' ', v.strip())
        return v

# ─── Signed no-auth report downloads ────────────────────────────────────────
# Report emails carry a download link that must work without a session. The
# link is signed (HMAC over report id + expiry with the app secret) so it
# grants access to exactly one report for a bounded time.

_REPORT_LINK_TTL_SECONDS = 30 * 24 * 3600  # 30 days


def _report_link_secret() -> bytes:
    return (os.environ.get("FLASK_SECRET_KEY") or "aunoo-report-link").encode()


def _report_token(report_id: int, exp: int) -> str:
    import hashlib
    import hmac as _hmac
    return _hmac.new(_report_link_secret(),
                     f"signal-report:{report_id}:{exp}".encode(),
                     hashlib.sha256).hexdigest()


def build_report_download_url(report_id: int, fmt: str = "html") -> str:
    import time as _time
    exp = int(_time.time()) + _REPORT_LINK_TTL_SECONDS
    token = _report_token(report_id, exp)
    domain = os.getenv("DOMAIN", "localhost:10015")
    protocol = "https" if "localhost" not in domain else "http"
    return (f"{protocol}://{domain}/api/signal-reports/{report_id}/download"
            f"?exp={exp}&token={token}&fmt={fmt}")


# Recommendations are opt-in per agent (config.include_recommendations) — by
# default reports state findings, themes and significance without advice.
_RECOMMENDATIONS_ON = (
    "\n\nInclude a short 'Recommendations & guidance' section with actionable "
    "recommendations scoped strictly to the report reader's own organization and "
    "remit. Never address recommendations to governments, regulators, industries "
    "or other outside actors."
)
_RECOMMENDATIONS_OFF = (
    "\n\nDo NOT include recommendations, guidance, suggested actions or advice of "
    "any kind — even if instructed above. Report findings, themes and significance "
    "only; the reader decides what to do."
)


# Client-facing reports must not carry raw source/post links — not in the emailed
# body and not in the saved (loadable) report. We instruct the model to omit them
# and strip any that leak (see _strip_source_links).
_NO_SOURCE_LINKS = (
    "\n\nDo NOT include any URLs, hyperlinks, bare web addresses or source/post "
    "links anywhere in the report — even if instructed above. Refer to accounts by "
    "their short @handle only (e.g. @name), WITHOUT the platform domain suffix "
    "(never @name.bsky.social or a full profile address)."
)


def _report_date_directive():
    """The model is never told what day it is, so it dates reports from what it
    can infer and falls back to its training prior — which is how a report
    generated in August 2026 came out headed "August 2025". Computed per call:
    a module constant would freeze the date at import."""
    _n = datetime.now()
    return (
        "\n\nTODAY'S DATE IS " + _n.strftime("%d %B %Y") + ". The current month is "
        + _n.strftime("%B %Y") + ". Use it for the report date, the analysis period, "
        "and any relative timing ('recent', 'last month', 'this year'). Do NOT infer "
        "the date from the articles or from your training data — articles can be "
        "older than today, and your training cut-off is not the present."
    )


def _apply_recommendations_pref(prompt: str, instr_config) -> str:
    """Append report output-policy directives (recommendations + no source links)."""
    prompt = prompt or ""
    if (instr_config or {}).get("include_recommendations"):
        prompt += _RECOMMENDATIONS_ON
    else:
        prompt += _RECOMMENDATIONS_OFF
    return prompt + _NO_SOURCE_LINKS + _report_date_directive()


def _strip_source_links(md: str) -> str:
    """Remove source/post URLs and hyperlinks from generated report content so
    client-facing reports (emailed and saved/loadable) never carry raw links.
    report_content holds no links we need to keep — the 'view full report' link is
    added during email assembly, not stored in the content."""
    if not md:
        return md
    import re
    # [text](url) -> text  (drop the link, keep the visible label)
    md = re.sub(r'\[([^\]]+)\]\((?:https?://|www\.|/)[^)]*\)', r'\1', md)
    # bare URLs and <autolinks> -> removed
    md = re.sub(r'(?:<)?(?:https?://|www\.)[^\s>)\]]+>?', '', md, flags=re.IGNORECASE)
    # drop label-only lines left empty by URL removal (e.g. "- URI:", "**URI:**")
    kept = []
    for line in md.split('\n'):
        # normalise: drop leading bullets/emphasis and trailing emphasis/space so a
        # now-empty "- **URI:**" style label line is recognised and dropped.
        core = re.sub(r'^[\s>*_\-•]+|[\s*_]+$', '', line).strip()
        if re.match(r'(?i)^(uri|url|link|source)\s*:?\s*$', core):
            continue
        kept.append(line)
    md = '\n'.join(kept)
    # Shorten social account handles to a bare @handle so email clients don't
    # autolink the platform-domain suffix (e.g. @x.bsky.social rendered as a
    # broken link while a plain @x did not — inconsistent). Targets the common
    # ATProto PDS / bridge suffixes seen in social reports.
    md = re.sub(
        r'(?i)@?\b([a-z0-9][a-z0-9_-]*)\.(?:[a-z0-9.-]+\.)?(?:bsky\.social|eurosky\.social|brid\.gy)\b',
        r'@\1', md)
    return re.sub(r'\n{3,}', '\n\n', md)  # collapse blank runs left behind


def _report_email_extras(report_id, report_title, report_content, instr_config) -> dict:
    """kwargs for send_signal_alert_email: signed no-auth download link, plus a
    PDF attachment when the agent's config asks for it (attach_pdf_report)."""
    log = logging.getLogger(__name__)
    extras = {}
    if report_id:
        extras["report_download_url"] = build_report_download_url(report_id)
    if (instr_config or {}).get("attach_pdf_report") and report_content:
        try:
            from app.services.report_pdf import markdown_report_to_pdf
            pdf = markdown_report_to_pdf(report_title or "Signal report", report_content)
            safe = "".join(c if c.isalnum() or c in " -_" else "_"
                           for c in (report_title or "report"))[:60].strip() or "report"
            extras["attachments"] = [{"filename": f"{safe}.pdf", "content": pdf,
                                      "mime_type": "application/pdf"}]
        except Exception as e:
            log.warning(f"PDF attachment generation failed (sending without): {e}")
    return extras


@router.get("/signal-reports/{report_id}/download")
async def download_signal_report(report_id: int, exp: int, token: str,
                                 fmt: str = "html"):
    """Tokenized report download — NO session required (links land in email).
    The expiring HMAC token below is the access control; adding a session
    dependency here 401s every recipient who clicks from their inbox."""
    import hmac as _hmac
    import time as _time
    from fastapi.responses import HTMLResponse, Response
    if _time.time() > exp:
        raise HTTPException(status_code=410, detail="Download link has expired")
    if not _hmac.compare_digest(token, _report_token(report_id, exp)):
        raise HTTPException(status_code=403, detail="Invalid download token")

    from app.database import get_database_instance
    db = get_database_instance()
    rows = db.fetch_all(
        "SELECT name, instruction_name, report_content, created_at, alerts_data "
        "FROM saved_signal_reports WHERE id = ?", [report_id])
    if not rows:
        raise HTTPException(status_code=404, detail="Report not found")
    r = rows[0]
    title = r.get("name") or r.get("instruction_name") or f"Signal report {report_id}"
    content = r.get("report_content") or ""
    alerts = r.get("alerts_data")
    if isinstance(alerts, str):
        try:
            import json as _json
            alerts = _json.loads(alerts)
        except Exception:
            alerts = None

    if fmt == "pdf":
        from app.services.report_pdf import markdown_report_to_pdf
        pdf = markdown_report_to_pdf(title, content)
        safe = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:60].strip() or "report"
        return Response(content=pdf, media_type="application/pdf",
                        headers={"Content-Disposition": f'attachment; filename="{safe}.pdf"'})

    from app.services.email_service import (markdown_to_html, linkify_handles_md,
                                            render_matched_sources_html)
    # Inline @handle→profile links in the narrative, and append the full linked
    # source-post list so the online report is as complete as the alert email.
    body = markdown_to_html(linkify_handles_md(content, alerts))
    sources = render_matched_sources_html(alerts)
    sources_block = (f'<hr style="margin:24px 0;border:none;border-top:1px solid #e5e7eb;">'
                     f'<h2 style="font-size:18px;color:#333;margin:18px 0 12px 0;">Sources '
                     f'<span style="font-size:13px;color:#888;font-weight:normal;">'
                     f'({len(alerts)} matched)</span></h2>{sources}') if sources else ""
    page = f"""<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title></head>
<body style="margin:0;background:#f3f4f6;font-family:-apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;">
<div style="max-width:820px;margin:24px auto;background:#fff;border-radius:8px;padding:32px;box-shadow:0 1px 3px rgba(0,0,0,.1);">
<h1 style="font-size:22px;color:#333;margin:0 0 4px 0;">{title}</h1>
<p style="color:#888;font-size:12px;margin:0 0 20px 0;">Generated {str(r.get('created_at') or '')[:16]} · AuNoo Observer Agent report ·
<a href="{build_report_download_url(report_id, 'pdf')}" style="color:#4055c6;">download PDF</a></p>
{body}
{sources_block}
</div></body></html>"""
    return HTMLResponse(content=page)


def _enforce_dedicated_bw_topic(topic):
    """Dedicated Brand Watcher tenants: observer agents may only report on brand data."""
    from app.core.modules import is_dedicated_bw
    if is_dedicated_bw() and not (topic or "").startswith("Brand Monitoring"):
        raise HTTPException(
            status_code=400,
            detail="This tenant restricts observer agents to brand data — "
                   "choose a 'Brand Monitoring …' topic",
        )


_BRAND_TOPIC_PREFIX = "Brand Monitoring "
_BRAND_TOPIC_SUFFIX = " - Brand Watch"


def _dedicated_bw_topic_filter(topic, watches_other_brands: bool):
    """SQL for the articles an observer agent may read on a dedicated Brand
    Watcher tenant. A brand's coverage lives under two topics: press and social
    under "Brand Monitoring X", and app-store reviews, LinkedIn posts and
    official sources under "X - Brand Watch". Reading only the first one hid a
    one-star Google Play review from Oviva's adverse-media agent for a week.
    An agent that names entities to monitor (a competitor watcher) reads every
    brand's pair, because its own brand's topic never holds competitor news.
    No title/summary LIKE here: that would leak non-brand articles that merely
    mention the topic string."""
    if topic and topic.startswith(_BRAND_TOPIC_PREFIX) and not watches_other_brands:
        brand = topic[len(_BRAND_TOPIC_PREFIX):].strip()
        return " AND topic IN (?, ?)", [topic, f"{brand}{_BRAND_TOPIC_SUFFIX}"]
    return (f" AND (topic LIKE '{_BRAND_TOPIC_PREFIX}%'"
            f" OR topic LIKE '%{_BRAND_TOPIC_SUFFIX}')", [])


def _any_entities_to_monitor(instructions) -> bool:
    """True when any instruction in a run names entities to monitor."""
    return any((inst.get('config') or {}).get('entities_to_monitor')
               for inst in instructions)


@router.post("/signal-instructions")
async def save_signal_instruction(
    req: _SignalInstructionRequest,
    session=Depends(verify_session),
):
    """Save a custom signal instruction for threat hunting."""
    logger = logging.getLogger(__name__)
    _enforce_dedicated_bw_topic(req.topic)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        success = db.facade.save_signal_instruction(
            name=req.name,
            description=req.description,
            instruction=req.instruction,
            topic=req.topic,
            is_active=req.is_active,
            generate_report=req.generate_report,
            report_prompt=req.report_prompt,
            config=req.config,
            schedule_enabled=req.schedule_enabled,
            schedule_type=req.schedule_type,
            schedule_interval=req.schedule_interval,
            schedule_unit=req.schedule_unit,
            schedule_time=req.schedule_time
        )

        if success:
            return {"success": True, "message": f"Signal instruction '{req.name}' saved successfully"}
        else:
            raise HTTPException(status_code=500, detail="Failed to save signal instruction")

    except Exception as exc:
        logger.error("Error saving signal instruction: %s", exc)
        raise HTTPException(status_code=500, detail="Signal instruction save error")


@router.put("/signal-instructions/{instruction_id}")
async def update_signal_instruction(
    instruction_id: int,
    req: _UpdateSignalInstructionRequest,
    session=Depends(verify_session),
):
    """Update a signal instruction by ID."""
    logger = logging.getLogger(__name__)
    _enforce_dedicated_bw_topic(req.topic)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        success = db.facade.update_signal_instruction(
            instruction_id=instruction_id,
            name=req.name,
            description=req.description,
            instruction=req.instruction,
            topic=req.topic,
            is_active=req.is_active,
            generate_report=req.generate_report,
            report_prompt=req.report_prompt,
            config=req.config,
            schedule_enabled=req.schedule_enabled,
            schedule_type=req.schedule_type,
            schedule_interval=req.schedule_interval,
            schedule_unit=req.schedule_unit,
            schedule_time=req.schedule_time
        )

        if success:
            return {"success": True, "message": "Signal instruction updated successfully"}
        else:
            raise HTTPException(status_code=404, detail="Signal instruction not found")

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error updating signal instruction: %s", exc)
        raise HTTPException(status_code=500, detail="Signal instruction update error")

@router.get("/signal-instructions")
async def get_signal_instructions(
    topic: Optional[str] = Query(None, description="Filter by topic"),
    active_only: bool = Query(True, description="Only return active instructions"),
    session=Depends(verify_session_optional),
):
    """Get signal instructions for threat hunting."""
    logger = logging.getLogger(__name__)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        instructions = db.facade.get_signal_instructions(topic=topic, active_only=active_only)
        
        return {
            "success": True,
            "instructions": instructions,
            "count": len(instructions)
        }
        
    except Exception as exc:
        logger.error("Error getting signal instructions: %s", exc)
        raise HTTPException(status_code=500, detail="Signal instruction retrieval error")

@router.delete("/signal-instructions/{instruction_id}")
async def delete_signal_instruction(
    instruction_id: int,
    session=Depends(verify_session),
):
    """Delete a signal instruction."""
    logger = logging.getLogger(__name__)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        success = db.facade.delete_signal_instruction(instruction_id)
        
        if success:
            return {"success": True, "message": "Signal instruction deleted successfully"}
        else:
            raise HTTPException(status_code=404, detail="Signal instruction not found")
            
    except HTTPException:
        # Re-raise HTTPExceptions (like 404) without wrapping them
        raise
    except Exception as exc:
        logger.error("Error deleting signal instruction: %s", exc)
        raise HTTPException(status_code=500, detail="Signal instruction deletion error")

class _RealTimeSignalsRequest(BaseModel):
    """Request for real-time signals analysis."""
    topic: str = Field(..., description="Topic to analyze")
    days_limit: int = Field(7, ge=1, le=30, description="Days back to analyze")
    start_date: Optional[str] = Field(None, description="Start date YYYY-MM-DD")
    end_date: Optional[str] = Field(None, description="End date YYYY-MM-DD")
    max_articles: int = Field(50, ge=10, le=200, description="Maximum articles to analyze")
    instruction_ids: Optional[List[int]] = Field(None, description="Specific signal instruction IDs to use")
    model: str = Field("bedrock-kimi-k2-5", description="AI model to use for analysis")
    force_regenerate: bool = Field(False, description="Force regeneration bypassing cache")

    @field_validator('topic')
    @classmethod
    def sanitize_topic(cls, v: str) -> str:
        """Sanitize topic name - strip whitespace and normalize spaces."""
        if v:
            import re
            return re.sub(r'\s+', ' ', v.strip())
        return v

@router.post("/real-time-signals")
async def analyze_real_time_signals(
    req: _RealTimeSignalsRequest,
    session=Depends(verify_session_optional),
):
    """Analyze articles for real-time signals using custom instructions."""
    logger = logging.getLogger(__name__)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        # Get signal instructions first to include in cache key
        if req.instruction_ids:
            # Get specific instructions
            all_instructions = db.facade.get_signal_instructions(topic=req.topic, active_only=False)
            instructions = [inst for inst in all_instructions if inst['id'] in req.instruction_ids and inst['is_active']]
        else:
            # Get all active instructions for this topic
            instructions = db.facade.get_signal_instructions(topic=req.topic, active_only=True)
        
        # Include instruction IDs in cache key so cache invalidates when instructions change
        instruction_ids_str = ','.join(str(inst['id']) for inst in instructions)
        cache_key = f"realtime_signals_{req.topic}_{req.start_date or 'no_start'}_{req.end_date or 'no_end'}_{req.days_limit}_{instruction_ids_str}"
        
        logger.info(f"Real-time signals analysis - Topic: {req.topic}")
        logger.info(f"Instructions found: {len(instructions)} - IDs: {[inst['id'] for inst in instructions]}")
        logger.info(f"Instruction names: {[inst['name'] for inst in instructions]}")
        
        # Check if quantum computing instruction is in the list
        quantum_instructions = [inst for inst in instructions if 'quantum' in inst['name'].lower()]
        logger.info(f"Quantum instructions found: {len(quantum_instructions)}")
        if quantum_instructions:
            for qi in quantum_instructions:
                logger.info(f"Quantum instruction: '{qi['name']}' - Active: {qi['is_active']} - Topic: {qi.get('topic')}")
        else:
            logger.warning("No quantum computing instructions found in active set!")
        logger.info(f"Cache key: {cache_key}")
        logger.info(f"Force regenerate: {req.force_regenerate}")
        
        # Get articles for analysis
        from datetime import datetime, timedelta
        
        if req.start_date and req.end_date:
            start_date_dt = datetime.strptime(req.start_date, '%Y-%m-%d')
            end_date_dt = datetime.strptime(req.end_date, '%Y-%m-%d')
        else:
            end_date_dt = datetime.now()
            start_date_dt = end_date_dt - timedelta(days=req.days_limit)

        # Query recent articles - use same approach as working news feed service
        # NOTE: publication_date is TEXT, use strftime() to match database format
        query = """
        SELECT uri, title, summary, news_source, publication_date, category, sentiment
        FROM articles
        WHERE publication_date >= ? AND publication_date <= ?
        AND NULLIF(TRIM(sentiment), '') IS NOT NULL
        """ + "AND " + agent_evidence_sql() + " AND " + readable_sql() + "\n"

        # Format dates to match database TEXT format (space separator, not 'T')
        params = [start_date_dt.strftime('%Y-%m-%d'), end_date_dt.strftime('%Y-%m-%d %H:%M:%S')]
        
        if req.topic:
            query += " AND (topic = ? OR title LIKE ? OR summary LIKE ?)"
            topic_pattern = f"%{req.topic}%"
            params.extend([req.topic, topic_pattern, topic_pattern])
        
        query += " ORDER BY publication_date DESC NULLS LAST LIMIT ?"
        params.append(req.max_articles)
        
        articles = db.fetch_all(query, params)
        
        if not articles:
            return {"signals": [], "message": f"No articles found for topic '{req.topic}' in date range {start_date_dt.strftime('%Y-%m-%d')} to {end_date_dt.strftime('%Y-%m-%d')}"}
        
        # Instructions already loaded above for cache key
        if not instructions:
            return {"signals": [], "message": "No active signal instructions found"}
        
        # Define cache_uri for later use
        cache_uri = articles[0]['uri'] if hasattr(articles[0], '__getitem__') else articles[0].uri
        
        # Check cache using first article as anchor (unless force regenerate)
        if not req.force_regenerate:
            cached = db.get_article_analysis_cache(
                article_uri=cache_uri,
                analysis_type=f"realtime_signals_{req.topic}",
                model_used="signal_analysis"
            )
            
            if cached and cached.get("metadata", {}).get("cache_key") == cache_key:
                logger.info(f"Cache HIT: real-time signals for {req.topic}")
                import json
                return json.loads(cached["content"])
        
        if req.force_regenerate:
            logger.info(f"Force regenerating real-time signals for {req.topic} (bypassing cache)")
        
        # Analyze articles with each signal instruction
        from app.ai_models import LiteLLMModel
        
        model_name = req.model  # Use model from frontend
        ai_model = LiteLLMModel.get_instance(model_name)
        if not ai_model:
            raise HTTPException(status_code=500, detail=f"Failed to initialize model {model_name}")
        
        detected_signals = []
        
        logger.info(f"Processing {len(instructions)} signal instructions:")
        logger.info(f"Articles being analyzed: {len(articles)} articles from {start_date_dt.strftime('%Y-%m-%d')} to {end_date_dt.strftime('%Y-%m-%d')}")
        
        # Debug: Log sample article titles to see what's being analyzed
        sample_titles = [article.get('title') if hasattr(article, 'get') else article['title'] for article in articles[:10]]
        logger.info(f"Sample article titles: {sample_titles}")
        
        # Special debug for quantum computing
        quantum_articles = [article for article in articles if 'quantum' in (article.get('title') if hasattr(article, 'get') else article['title']).lower()]
        logger.info(f"Quantum articles found in dataset: {len(quantum_articles)}")
        if quantum_articles:
            for qa in quantum_articles:
                title = qa.get('title') if hasattr(qa, 'get') else qa['title']
                date = qa.get('publication_date') if hasattr(qa, 'get') else qa['publication_date']
                logger.info(f"Quantum article: '{title}' - Date: {date}")
        
        for i, instruction in enumerate(instructions):
            logger.info(f"Processing instruction {i+1}/{len(instructions)}: '{instruction['name']}' (ID: {instruction['id']})")
            logger.info(f"Instruction text: {instruction['instruction'][:100]}...")
            
            # Prepare articles text for analysis
            articles_text = "\n\n".join([
                f"Article {i+1}:\nTitle: {article.get('title') if hasattr(article, 'get') else article['title']}\n"
                f"Source: {article.get('news_source') if hasattr(article, 'get') else article['news_source']}\n"
                f"Date: {article.get('publication_date') if hasattr(article, 'get') else article['publication_date']}\n"
                f"Summary: {article.get('summary') if hasattr(article, 'get') else article['summary']}\n"
                f"URI: {article.get('uri') if hasattr(article, 'get') else article['uri']}"
                for i, article in enumerate(articles[:20])  # Limit to 20 articles per instruction
            ])
            
            # Create analysis prompt
            system_prompt = f"""
            You are a news-monitoring analyst. Analyze the provided articles using this specific signal instruction:

            SIGNAL: {instruction['name']}
            DESCRIPTION: {instruction['description']}
            INSTRUCTION: {instruction['instruction']}

            Return a JSON response with:
            {{
                "signal_detected": true/false,
                "confidence": 0.0-1.0,
                "matching_articles": ["uri1", "uri2", ...],
                "summary": "Brief explanation of what was detected",
                "threat_level": "low"|"medium"|"high" (how much this match warrants reader attention),
                "recommended_action": "What should analysts do next"
            }}
            """
            
            user_prompt = f"Analyze these articles for the signal '{instruction['name']}':\n\n{articles_text}"
            
            messages = [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt}
            ]
            
            try:
                from fastapi.concurrency import run_in_threadpool
                response_str = await run_in_threadpool(ai_model.generate_response, messages)
                
                # Parse response
                logger.info(f"LLM response for '{instruction['name']}': {response_str[:500]}...")
                
                # Special debug for quantum computing
                if 'quantum' in instruction['name'].lower():
                    logger.info(f"QUANTUM DEBUG - Full response: {response_str}")
                if response_str and not ("⚠️" in response_str or "unavailable" in response_str.lower()):
                    try:
                        import re
                        import json as json_module
                        json_match = re.search(r'\{.*\}', response_str, re.DOTALL)
                        if json_match:
                            signal_result = json_module.loads(json_match.group())
                            signal_result['instruction_name'] = instruction['name']
                            signal_result['instruction_id'] = instruction['id']
                            detected_signals.append(signal_result)
                            logger.info(f"Signal processed: {instruction['name']} - Detected: {signal_result.get('signal_detected', False)}")
                        else:
                            logger.warning(f"No JSON found in response for {instruction['name']}")
                    except json_module.JSONDecodeError as je:
                        logger.warning(f"Failed to parse signal response for {instruction['name']}: {je}")
                else:
                    logger.warning(f"LLM returned error/empty response for {instruction['name']}: {response_str[:100]}...")
                        
            except Exception as signal_error:
                logger.error(f"Error analyzing signal {instruction['name']}: {signal_error}")
        
        result = {
            "signals": detected_signals,
            "total_articles": len(articles),
            "instructions_used": len(instructions),
            "signals_detected": len([s for s in detected_signals if s.get('signal_detected')]),
            "analysis_timestamp": datetime.now().isoformat()
        }
        
        # Cache the results
        try:
            import json as json_module
            cache_content = json_module.dumps(result, ensure_ascii=False, default=str)
            cache_metadata = {
                "cache_key": cache_key,
                "topic": req.topic,
                "start_date": req.start_date,
                "end_date": req.end_date,
                "days_limit": req.days_limit,
                "instructions_count": len(instructions)
            }
            
            success = db.save_article_analysis_cache(
                article_uri=cache_uri,
                analysis_type=f"realtime_signals_{req.topic}",
                content=cache_content,
                model_used="signal_analysis",
                metadata=cache_metadata
            )
            
            if success:
                logger.info(f"Cache SAVE: real-time signals for {req.topic}")
        except Exception as cache_error:
            logger.warning(f"Failed to cache real-time signals: {cache_error}")
        
        return result
        
    except Exception as exc:
        logger.error("Error in real-time signals analysis: %s", exc)
        raise HTTPException(status_code=500, detail="Real-time signals analysis error")

# ------------------------------------------------------------------
# Debug endpoint for checking available data
# ------------------------------------------------------------------

@router.get("/debug-articles")
async def debug_articles(
    topic: Optional[str] = Query(None, description="Topic to check"),
    session=Depends(verify_session_optional),
):
    """Debug endpoint to check what articles and topics are available."""
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        # Also check signal alerts using fetch_one (PostgreSQL-compatible)
        alerts_query = "SELECT COUNT(*) as count FROM signal_alerts"
        try:
            result = db.fetch_one(alerts_query)
            alerts_count = result['count'] if result else 0
        except Exception as e:
            logger.error(f"Error querying signal_alerts: {e}")
            alerts_count = 0

        logger.info(f"Debug: Found {alerts_count} total signal alerts in database")
    except Exception as e:
        logger.error(f"Error checking alerts count: {e}")
        alerts_count = "unknown"
    try:
        from app.database import get_database_instance
        db = get_database_instance()
        
        # Get all distinct topics
        topics_query = "SELECT DISTINCT topic, COUNT(*) as count FROM articles GROUP BY topic ORDER BY count DESC LIMIT 10"
        topics = db.fetch_all(topics_query)
        
        # Get recent articles for the specified topic
        recent_articles = []
        if topic:
            articles_query = """
            SELECT uri, title, publication_date, topic, category, sentiment
            FROM articles 
            WHERE (topic = ? OR topic LIKE ? OR title LIKE ? OR summary LIKE ?)
            AND category IS NOT NULL AND sentiment IS NOT NULL
            ORDER BY publication_date DESC NULLS LAST
            LIMIT 10
            """
            topic_pattern = f"%{topic}%"
            recent_articles = db.fetch_all(articles_query, (topic, topic_pattern, topic_pattern, topic_pattern))
        
        # Get date range info - PostgreSQL compatible using CAST instead of DATE()
        date_range_query = """
        SELECT
            MIN(CAST(publication_date AS DATE)) as earliest_date,
            MAX(CAST(publication_date AS DATE)) as latest_date,
            COUNT(*) as total_articles
        FROM articles
        WHERE category IS NOT NULL AND sentiment IS NOT NULL
        """
        date_info = db.fetch_one(date_range_query)

        # Also get recent signal alerts for debugging (PostgreSQL-compatible)
        alerts_debug_query = "SELECT id, article_uri, instruction_name, detected_at, is_acknowledged FROM signal_alerts ORDER BY detected_at DESC LIMIT 10"
        recent_alerts = []
        try:
            alerts_results = db.fetch_all(alerts_debug_query)
            # fetch_all already returns dictionaries, no need to convert
            recent_alerts = alerts_results if alerts_results else []
        except Exception as e:
            logger.error(f"Error getting recent alerts: {e}")

        return {
            # fetch_all already returns dictionaries, no need to convert
            "available_topics": topics,
            "recent_articles": recent_articles if recent_articles else [],
            "date_range_info": date_info if date_info else {},
            "query_topic": topic,
            "signal_alerts_count": alerts_count,
            "recent_alerts": recent_alerts
        }
        
    except Exception as exc:
        logger.error("Error in debug articles: %s", exc)
        return {"error": str(exc)}

# ------------------------------------------------------------------
# Independent signal runner for real-time monitoring
# ------------------------------------------------------------------

# Base system prompt for signal-report generation. The reader-scoping constraint
# (no directives to governments/third parties) is baked in here; the org persona
# for the specific reader is appended per-run via _org_persona_report_prefix().
_SIGNAL_REPORT_SYSTEM_BASE = (
    "You are an intelligence analyst creating comprehensive reports from signal detection data. "
    "Always format reports as readable markdown with headers, bullet points, and paragraphs. "
    "Never return raw JSON in reports. Any recommendations must be actions the report's READER can take "
    "within their own remit (decisions, directives to their own organization, monitoring, or hedging moves). "
    "Do NOT issue directives to governments, regulators, health authorities, emergency agencies, or other "
    "third parties the reader does not control; if a matched signal concerns a crisis the reader cannot act "
    "on directly, frame recommendations as how the reader should respond within their own sphere, not how the "
    "crisis itself should be managed."
    + CLINICAL_STYLE
)


def _org_persona_report_prefix(db, profile_id=None) -> str:
    """Persona framing for report generation, from a reader org profile.

    Returns a system-prompt suffix that names the reader organization so recommendations
    are scoped to that org's remit (e.g. a scientific publisher's editorial/portfolio moves).
    ``profile_id`` names a specific profile — a market stores its choice in
    ``config.foresight.profile_id`` — and it wins over the tenant default. Without it,
    fall back to the tenant's default profile. Empty string if no profile is configured
    or on any error (report still generates, just with the generic reader-scoping
    constraint from _SIGNAL_REPORT_SYSTEM_BASE).
    """
    try:
        from app.database_query_facade import DatabaseQueryFacade
        import json as _json
        profiles = DatabaseQueryFacade(db, logger).get_organisational_profiles() or []
        by_id = sorted(profiles, key=lambda p: p.get('id') or 1_000_000)
        prof = None
        # An explicit choice wins over the default flag. On a cloned tenant the
        # is_default profile is often a leftover from the source tenant (here,
        # "Wiley Scientific Publisher"), which is how a cybersecurity market
        # briefing ended up framed for an academic publisher.
        if profile_id is not None:
            prof = next((p for p in by_id if p.get('id') == profile_id), None)
        if prof is None:
            defaults = [p for p in by_id if p.get('is_default')]
            prof = (defaults or by_id or [None])[0]
        if not prof:
            return ""

        def _fmt(v):
            if isinstance(v, str):
                try:
                    v = _json.loads(v)
                except Exception:
                    return v
            if isinstance(v, (list, tuple)):
                return ", ".join(str(x) for x in v)
            return v

        name = prof.get('name') or "the reader organization"
        lines = [f"Organization: {name} ({prof.get('organization_type') or ''} in {prof.get('industry') or 'General'})"]
        for label, key in (("Key concerns", "key_concerns"),
                           ("Strategic priorities", "strategic_priorities"),
                           ("Regulatory environment", "regulatory_environment")):
            val = _fmt(prof.get(key))
            if val:
                lines.append(f"{label}: {str(val)[:400]}")
        if prof.get('custom_context'):
            lines.append(f"Context: {str(prof['custom_context'])[:400]}")
        profile_text = "\n".join(lines)
        return (
            f"\n\nThis report is written specifically for the organization below. Frame the analysis, and "
            f"especially the recommendations, for THIS reader — every recommended action must be one that "
            f"{name} can take within its own remit.\n{profile_text}"
        )
    except Exception as e:
        logger.warning(f"Signal-report org persona prefix failed: {e}")
        return ""


def _is_empty_report(content) -> bool:
    """A report call counts as failed if it returned nothing usable — an empty
    string (Bedrock intermittently returns empty completions) or one of the
    provider-unavailable placeholder strings."""
    if not content or not str(content).strip():
        return True
    lowered = str(content).lower()
    return "⚠️" in content or "unavailable" in lowered


async def _generate_report_with_retry(ai_model, messages, *, label="report",
                                      attempts=3, base_delay=1.5):
    """Generate a signal report, retrying on empty/placeholder output or
    banned severity language.

    The batch report is a single extra LLM call on top of per-article scoring,
    and Bedrock (Haiku 4.5 in particular) intermittently returns an empty
    completion — roughly 1 run in 8 on high-volume tenants. Because the report
    is customer-facing, retry a few times before giving up. Returns the report
    text, or None if every attempt came back empty.

    CLINICAL_STYLE bans "crisis"/"severe"/etc in the writer's own voice, but
    tested against adversarial input the rule alone doesn't hold at 100% (see
    report_style.py) — roughly 1 generation in 3 still used one. Rather than
    resample blindly, tell the retry exactly which word(s) leaked so it can
    fix the sentence instead of gambling on a different draft."""
    import asyncio
    from fastapi.concurrency import run_in_threadpool
    call_messages = list(messages)
    for attempt in range(1, attempts + 1):
        try:
            content = await run_in_threadpool(ai_model.generate_response, call_messages)
        except Exception as e:
            logger.warning(f"Report generation attempt {attempt}/{attempts} for "
                           f"'{label}' raised: {e}")
            content = None
        if not _is_empty_report(content):
            hits = find_severity_language(content)
            if not hits:
                if attempt > 1:
                    logger.info(f"Report generation for '{label}' succeeded on "
                                f"attempt {attempt}/{attempts}")
                return _strip_source_links(content)
            logger.warning(f"Report generation attempt {attempt}/{attempts} for "
                           f"'{label}' used banned severity language: {hits}")
            if attempt < attempts:
                call_messages = list(messages) + [
                    {"role": "assistant", "content": content},
                    {"role": "user", "content": (
                        "Your draft used " + ", ".join(f'\"{w}\"' for w in hits)
                        + " in your own voice, which the tone rules ban. Rewrite the "
                          "same report, replacing that language with the facts and "
                          "counts it was standing in for — no severity words anywhere "
                          "outside a direct quote.")},
                ]
                await asyncio.sleep(base_delay * attempt)
                continue
            # Out of retries. A non-empty report with one leftover word beats
            # the fallback's bare match list with no analysis — ship it.
            logger.warning(f"Report for '{label}' still has severity language "
                           f"after {attempts} attempts — shipping it anyway "
                           f"rather than falling back to a bare match list.")
            return _strip_source_links(content)
        logger.warning(f"Report generation attempt {attempt}/{attempts} for "
                       f"'{label}' returned empty/placeholder")
        if attempt < attempts:
            call_messages = list(messages)
            await asyncio.sleep(base_delay * attempt)
    return None


def _build_fallback_report(instruction_name: str, alerts: list) -> str:
    """Deterministic markdown roll-up of matched alerts.

    Guard for when the LLM report call keeps returning empty after retries:
    the customer alert still gets an analysis section (priority breakdown + the
    matched articles) instead of silently shipping as a bare list of links.
    Labelled as automated so it is not mistaken for the AI analyst report."""
    from collections import Counter
    alerts = alerts or []
    priority_counts = Counter((str(a.get('threat_level') or 'UNKNOWN')).upper()
                              for a in alerts)
    order = ['CRITICAL', 'HIGH', 'MEDIUM', 'LOW', 'UNKNOWN']
    priority_line = ", ".join(f"{priority_counts[t]} {t.title()}"
                              for t in order if priority_counts.get(t))
    lines = [
        f"# Signal Summary: {instruction_name}",
        "",
        f"_Automated summary — the AI analyst report was unavailable for this "
        f"run, so this is a direct roll-up of the {len(alerts)} matched "
        f"article(s)._",
        "",
    ]
    if priority_line:
        lines += [f"**Priorities:** {priority_line}", ""]
    lines.append("## Matched Articles")
    for i, a in enumerate(alerts[:10], 1):
        level = str(a.get('threat_level') or 'N/A').upper()
        summary = (a.get('summary') or '').strip() or '(no summary)'
        lines.append(f"{i}. **[{level}]** {summary}")
    if len(alerts) > 10:
        lines.append(f"\n_…and {len(alerts) - 10} more matched article(s)._")
    return "\n".join(lines)


class _RunSignalRequest(BaseModel):
    """Request for running specific signal instructions."""
    instruction_ids: List[int] = Field(..., description="Signal instruction IDs to run")
    topic: Optional[str] = Field(None, description="Topic filter for articles")
    days_back: int = Field(7, ge=1, le=30, description="Days back to analyze")
    max_articles: int = Field(100, ge=10, le=500, description="Maximum articles to analyze")
    model: str = Field("bedrock-kimi-k2-5", description="AI model to use")
    tag_flagged_articles: bool = Field(True, description="Tag articles that match signals")
    generate_report: bool = Field(False, description="Generate a report from matches")
    report_prompt: Optional[str] = Field(None, description="Custom prompt for report generation")
    report_name: Optional[str] = Field(None, description="Name for the generated report")

    @field_validator('topic')
    @classmethod
    def sanitize_topic(cls, v: str) -> str:
        """Sanitize topic name - strip whitespace and normalize spaces."""
        if v:
            import re
            return re.sub(r'\s+', ' ', v.strip())
        return v

# Safety ceiling for the scheduled runner's candidate fetch. Candidates are
# bounded by the days_back window minus already-alerted URIs, not by
# max_articles — a 1000-row cap was silently hiding most of the window on
# high-volume tenants.
_SIGNAL_CANDIDATE_CEILING = 20000


def _market_corpus_topic(db, topic: str) -> bool:
    """Whether this topic belongs to a market that has a matched corpus.

    Two questions in one, both of which have to be answered before the market
    clause can be added to an observer's query. The table does not exist on a
    deployment that has never had a market monitor, and most topics are not a
    market's. Returning False on any error keeps a broken market monitor from
    taking every observer agent down with it.
    """
    if not topic:
        return False
    try:
        rows = db.fetch_all(
            "SELECT 1 FROM bw_markets m WHERE COALESCE("
            "m.config->'collection'->>'topic_name',"
            " 'Market Monitoring ' || m.name) = ? LIMIT 1", [topic])
        if not rows:
            return False
        # fetch_all returns a row either way here, so read the value rather
        # than testing whether a row came back. Rows come back as dicts, and
        # the column name for a bare expression is not stable, so take the one
        # value the row holds.
        present = db.fetch_all(
            "SELECT to_regclass('bw_market_articles') IS NOT NULL AS ok", [])
        if not present:
            return False
        row = present[0]
        value = row.get("ok") if isinstance(row, dict) else row[0]
        return bool(value)
    except Exception as exc:  # noqa: BLE001
        logger.debug("market corpus check failed for %r: %s", topic, exc)
        return False


def _normalize_uri(uri: str) -> str:
    """Matching key for LLM-echoed article URIs — models drop trailing
    slashes or add/remove 'www.' when copying URIs into match JSON, which
    saved alerts under URIs no article has (and broke repeat suppression)."""
    u = (uri or '').strip().lower().rstrip('/')
    for prefix in ('https://', 'http://'):
        if u.startswith(prefix):
            u = u[len(prefix):]
            break
    if u.startswith('www.'):
        u = u[4:]
    return u


def _previously_alerted_uris(db, instruction_id: int) -> set:
    """URIs this instruction has already alerted on. signal_alerts upserts on
    (article_uri, instruction_id), so one row = already reported once; these
    are excluded from re-analysis so alert emails only ever contain new
    articles."""
    try:
        rows = db.fetch_all(
            "SELECT article_uri FROM signal_alerts WHERE instruction_id = ?",
            [instruction_id])
        return {(r.get('article_uri') if hasattr(r, 'get') else r[0])
                for r in rows}
    except Exception as e:
        logging.getLogger(__name__).warning(
            f"Could not load previously-alerted URIs for instruction {instruction_id}: {e}")
        return set()


@router.post("/run-signals")
async def run_signal_instructions(
    req: _RunSignalRequest,
    background_tasks: BackgroundTasks,
    session=Depends(verify_session),
    run_in_background: bool = Query(default=True, description="Run in background and return immediately"),
):
    """Run specific signal instructions against recent articles independently.

    When run_in_background=True (default), returns immediately with a run_id
    that can be used to poll for status via GET /api/signal-run-status/{run_id}
    """
    logger = logging.getLogger(__name__)

    # Generate run ID for tracking
    run_id = str(uuid.uuid4())[:8]

    try:
        from app.database import get_database_instance
        from datetime import datetime, timedelta

        db = get_database_instance()

        # Get the specific signal instructions
        all_instructions = db.facade.get_signal_instructions(topic=req.topic, active_only=False)
        instructions = [inst for inst in all_instructions if inst['id'] in req.instruction_ids and inst['is_active']]

        if not instructions:
            return {"success": False, "message": "No active signal instructions found with provided IDs"}

        # If running in background, queue the task and return immediately
        if run_in_background:
            instruction_names = [inst['name'] for inst in instructions]
            with _signal_runs_lock:
                _signal_runs[run_id] = {
                    "status": "running",
                    "started_at": datetime.now().isoformat(),
                    "instruction_ids": req.instruction_ids,
                    "instruction_names": instruction_names,
                    "progress": 0,
                    "total_instructions": len(instructions),
                    "result": None,
                    "error": None
                }

            # Queue background task
            background_tasks.add_task(
                _run_signals_background,
                run_id,
                req,
                session
            )

            return {
                "success": True,
                "status": "running",
                "run_id": run_id,
                "message": f"Started processing {len(instructions)} observer agent(s) in background",
                "instruction_names": instruction_names
            }
        
        # Get articles for the specified time range
        end_date_dt = datetime.now()
        start_date_dt = end_date_dt - timedelta(days=req.days_back)

        # Query articles using same approach as working code
        # NOTE: publication_date is stored as TEXT in format 'YYYY-MM-DD HH:MM:SS' or 'YYYY-MM-DD'
        # We use strftime() to match the database format for TEXT comparison
        query = """
        SELECT uri, title, summary, news_source, publication_date, category, sentiment,
               tags, extracted_article_topics, extracted_article_keywords
        FROM articles
        WHERE publication_date >= ? AND publication_date <= ?
        AND NULLIF(TRIM(sentiment), '') IS NOT NULL
        AND (category IS NOT NULL OR (social_meta IS NOT NULL AND social_meta::text <> 'null'
             AND topic_alignment_score >= 0.4
             AND NOT EXISTS (SELECT 1 FROM bw_finding_reviews _fpr
                             WHERE _fpr.article_uri = articles.uri AND _fpr.status = 'false_positive')))
        """ + "AND " + readable_sql() + "\n"

        # Format dates to match database TEXT format (space separator, not 'T')
        params = [start_date_dt.strftime('%Y-%m-%d'), end_date_dt.strftime('%Y-%m-%d %H:%M:%S')]
        
        from app.core.modules import is_dedicated_bw
        if is_dedicated_bw():
            clause, clause_params = _dedicated_bw_topic_filter(
                req.topic, _any_entities_to_monitor(instructions))
            query += clause
            params.extend(clause_params)
        elif req.topic:
            query += " AND (topic = ? OR title LIKE ? OR summary LIKE ?)"
            topic_pattern = f"%{req.topic}%"
            params.extend([req.topic, topic_pattern, topic_pattern])
        
        query += " ORDER BY publication_date DESC NULLS LAST LIMIT ?"
        params.append(req.max_articles)
        
        articles = db.fetch_all(query, params)
        
        if not articles:
            return {
                "success": False, 
                "message": f"No articles found for analysis in the last {req.days_back} days",
                "alerts": [],
                "instructions_run": 0
            }
        
        # Initialize LLM
        from app.ai_models import LiteLLMModel
        from fastapi.concurrency import run_in_threadpool
        
        ai_model = LiteLLMModel.get_instance(req.model)
        if not ai_model:
            raise HTTPException(status_code=500, detail=f"Failed to initialize model {req.model}")
        
        # Helper function to format articles for LLM
        def get_field(article, field, default=''):
            val = article.get(field) if hasattr(article, 'get') else article.get(field, default)
            return val if val else default

        def format_articles_for_llm(article_batch):
            return "\n\n".join([
                f"Article {i+1}:\n"
                f"Title: {get_field(article, 'title')}\n"
                f"Source: {get_field(article, 'news_source')}\n"
                f"Date: {get_field(article, 'publication_date')}\n"
                f"Category: {get_field(article, 'category', 'Unknown')}\n"
                f"Sentiment: {get_field(article, 'sentiment', 'Unknown')}\n"
                f"Tags: {get_field(article, 'tags', 'None')}\n"
                f"Topics: {get_field(article, 'extracted_article_topics', 'None')}\n"
                f"Keywords: {get_field(article, 'extracted_article_keywords', 'None')}\n"
                f"Summary: {get_field(article, 'summary')}\n"
                f"URI: {get_field(article, 'uri')}"
                for i, article in enumerate(article_batch)
            ])

        # Run each signal instruction
        alerts_created = []
        total_matches = 0

        for instruction in instructions:
            logger.info(f"Running signal instruction: {instruction['name']} (ID: {instruction['id']})")

            # Get search strategy from instruction config
            config = instruction.get('config') or {}
            search_strategy = config.get('search_strategy', 'recent')
            max_articles_config = config.get('max_articles', 100)

            # Select articles based on search strategy
            if search_strategy == 'semantic':
                # Use vector search to find relevant articles
                try:
                    from app.vector_store import search_articles as vector_search_articles

                    # Build search query from instruction + entities
                    search_query = f"{instruction['name']} {instruction['instruction']}"
                    entities = config.get('entities_to_monitor', [])
                    if entities:
                        search_query += " " + " ".join(entities[:5])
                    search_query = search_query[:500]  # Limit query length

                    metadata_filter = {"topic": req.topic} if req.topic else None

                    # Get more articles from vector search
                    vector_results = vector_search_articles(
                        query=search_query,
                        top_k=min(max_articles_config, 200),
                        metadata_filter=metadata_filter
                    )

                    # Convert vector results to article format
                    articles_to_analyze = []
                    for result in vector_results or []:
                        metadata = result.get('metadata', {})
                        articles_to_analyze.append({
                            'uri': metadata.get('uri'),
                            'title': metadata.get('title', ''),
                            'summary': metadata.get('summary', ''),
                            'news_source': metadata.get('news_source', ''),
                            'publication_date': metadata.get('publication_date', ''),
                            'category': metadata.get('category', ''),
                            'sentiment': metadata.get('sentiment', ''),
                            'tags': metadata.get('tags', ''),
                            'extracted_article_topics': metadata.get('extracted_article_topics', ''),
                            'extracted_article_keywords': metadata.get('extracted_article_keywords', ''),
                        })

                    logger.info(f"Semantic search found {len(articles_to_analyze)} relevant articles for {instruction['name']}")
                except Exception as vs_error:
                    logger.error(f"Vector search failed, falling back to recent: {vs_error}")
                    articles_to_analyze = articles[:min(50, max_articles_config)]
            else:
                # Use fetched articles (recent or chunked will process them differently)
                articles_to_analyze = articles[:max_articles_config]

            # Suppress repeats: drop articles this instruction has already
            # alerted on, so notifications only ever carry new articles.
            alerted_uris = _previously_alerted_uris(db, instruction['id'])
            if alerted_uris:
                before_suppress = len(articles_to_analyze)
                articles_to_analyze = [a for a in articles_to_analyze
                                       if get_field(a, 'uri') not in alerted_uris]
                if before_suppress != len(articles_to_analyze):
                    logger.info(
                        f"{instruction['name']}: suppressed "
                        f"{before_suppress - len(articles_to_analyze)} previously-alerted "
                        f"article(s), {len(articles_to_analyze)} left to analyze")
            if not articles_to_analyze:
                logger.info(f"{instruction['name']}: no new articles to analyze, skipping")
                continue

            norm_uri_lookup = {_normalize_uri(get_field(a, 'uri')): get_field(a, 'uri')
                               for a in articles_to_analyze}

            # Determine batch processing based on strategy
            BATCH_SIZE = 50
            if search_strategy == 'chunked' and len(articles_to_analyze) > BATCH_SIZE:
                # Process in chunks
                article_batches = [articles_to_analyze[i:i+BATCH_SIZE] for i in range(0, len(articles_to_analyze), BATCH_SIZE)]
                logger.info(f"Chunked processing: {len(article_batches)} batches of {BATCH_SIZE} articles for {instruction['name']}")
            else:
                # Single batch (recent or semantic with <= BATCH_SIZE)
                article_batches = [articles_to_analyze[:BATCH_SIZE]]

            instruction_matches = []

            # Build entities section once per instruction (outside batch loop)
            entities = config.get('entities_to_monitor', [])
            entities_section = ""
            if entities:
                entities_text = ", ".join(entities)
                entities_section = f"""

            ENTITIES TO MONITOR:
            {entities_text}

            IMPORTANT: Prioritize articles that mention any of these specific entities. If an entity appears in an article, flag it with higher confidence and explicitly mention which entity was found in your reasoning.
            """

            # Build system prompt once per instruction
            system_prompt = f"""
            You are a news-monitoring analyst. Analyze the provided articles using this signal instruction:

            SIGNAL: {instruction['name']}
            DESCRIPTION: {instruction['description']}
            INSTRUCTION: {instruction['instruction']}
            {entities_section}
            Each article includes: Title, Source, Date, Category, Sentiment, Tags, Topics, Keywords, and Summary.
            Use ALL of these fields when evaluating matches - Tags, Topics, and Keywords are especially useful for entity matching.

            For EACH article that matches the signal, return a separate JSON object:
            {{
                "article_uri": "exact_uri_from_input",
                "signal_detected": true,
                "confidence": 0.0-1.0,
                "summary": "Brief summary of what was detected",
                "reasoning": "Detailed explanation of why this article is relevant and matches the signal criteria",
                "threat_level": "low"|"medium"|"high" (how much this match warrants reader attention),
                "recommended_action": "What analysts should do"
            }}

            IMPORTANT: The "reasoning" field should explain WHY this article is relevant - what specific content,
            entities, tags, keywords, or patterns in the article triggered the match. Reference the specific Tags/Keywords that matched.

            {_ONE_ALERT_PER_EVENT}

            Return a JSON array of all matching articles: [{{}}, {{}}, ...]
            If no articles match, return an empty array: []
            """

            # Process each batch of articles
            for batch_idx, article_batch in enumerate(article_batches):
                if not article_batch:
                    continue

                logger.info(f"Processing batch {batch_idx + 1}/{len(article_batches)} ({len(article_batch)} articles)")

                articles_text = format_articles_for_llm(article_batch)
                user_prompt = f"Analyze these articles for the signal '{instruction['name']}':\n\n{articles_text}"

                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ]

                try:
                    response_str = await run_in_threadpool(ai_model.generate_response, messages)

                    if response_str and not ("⚠️" in response_str or "unavailable" in response_str.lower()):
                        try:
                            import re
                            import json as json_module

                            # Look for JSON array
                            json_match = re.search(r'\[.*\]', response_str, re.DOTALL)
                            if json_match:
                                matches = json_module.loads(json_match.group())
                                # Shadow referee (TypeSafe Jev): judges every article in this batch
                                # against the signal, flagged or not, beside the matcher's verdict. Own thread.
                                try:
                                    from app.services import signal_referee_shadow
                                    signal_referee_shadow.schedule(instruction, article_batch, matches, "inline")
                                except Exception as shadow_err:  # noqa: BLE001
                                    logger.debug(f"referee shadow not scheduled: {shadow_err}")

                                # Process each match
                                for match in matches:
                                    if isinstance(match, dict) and match.get('signal_detected'):
                                        article_uri = norm_uri_lookup.get(
                                            _normalize_uri(match.get('article_uri')))
                                        if not article_uri:
                                            logger.warning(
                                                f"{instruction['name']}: match URI not in candidate set, "
                                                f"skipping: {match.get('article_uri')}")
                                            continue
                                        confidence = match.get('confidence', 0.5)
                                        threat_level = match.get('threat_level', 'medium')
                                        summary = match.get('summary', 'Signal detected')
                                        reasoning = match.get('reasoning', '')

                                        # Referee decision (TYPESAFE_DECIDE_REFEREE): an alert
                                        # whose article Jev scores under the match threshold is
                                        # saved as held: listed for review, not emailed or tagged.
                                        _held = False
                                        try:
                                            from app.services import signal_referee_shadow as _srs
                                            if _srs.decide_enabled():
                                                _art = next((a for a in article_batch
                                                             if (a.get('uri') if hasattr(a, 'get') else getattr(a, 'uri', None)) == article_uri), None)
                                                _held = await run_in_threadpool(_srs.hold, instruction, _art, match)
                                        except Exception as hold_err:  # noqa: BLE001
                                            logger.warning(f"referee hold failed, alert goes out: {hold_err}")
                                            _held = False

                                        # Save alert to database
                                        alert_saved = db.facade.save_signal_alert(
                                            article_uri=article_uri,
                                            instruction_id=instruction['id'],
                                            instruction_name=instruction['name'],
                                            confidence=confidence,
                                            threat_level=threat_level,
                                            summary=summary,
                                            reasoning=reasoning,
                                            review_status='held' if _held else None,
                                        )

                                        if alert_saved and not _held:
                                            alert_data = {
                                                'article_uri': article_uri,
                                                'instruction_name': instruction['name'],
                                                'instruction_id': instruction['id'],
                                                'confidence': confidence,
                                                'threat_level': threat_level,
                                                'summary': summary,
                                                'reasoning': reasoning
                                            }
                                            alerts_created.append(alert_data)
                                            instruction_matches.append(alert_data)
                                            total_matches += 1

                                            # Tag the article if requested
                                            if req.tag_flagged_articles:
                                                tag_name = f"SIGNAL_{instruction['name'].replace(' ', '_').upper()}"
                                                db.add_article_tag(article_uri, tag_name, "signal")

                                            # Star the article if enabled in agent config (adds STARRED tag)
                                            if config.get('star_flagged_articles'):
                                                db.add_article_tag(article_uri, "STARRED", "signal")

                                logger.info(f"Batch {batch_idx + 1}: Signal '{instruction['name']}' found {len(matches)} matches")
                            else:
                                logger.warning(f"No JSON array found in response for {instruction['name']} batch {batch_idx + 1}")

                        except json_module.JSONDecodeError as je:
                            logger.error(f"Failed to parse signal response for {instruction['name']} batch {batch_idx + 1}: {je}")
                    else:
                        logger.warning(f"LLM returned error for signal {instruction['name']} batch {batch_idx + 1}")

                except Exception as signal_error:
                    logger.error(f"Error running signal {instruction['name']} batch {batch_idx + 1}: {signal_error}")

            # Log total matches for this instruction
            logger.info(f"Signal '{instruction['name']}' completed: {len(instruction_matches)} total matches across {len(article_batches)} batch(es)")
            _record_manual_run(instruction['id'], 'success')
        
        # Generate report if requested (from request or from agent settings) and matches found
        report_data = None

        # Check if any of the run instructions have generate_report=true
        instructions_with_report = [inst for inst in instructions if inst.get('generate_report', False)]
        should_generate_report = req.generate_report or len(instructions_with_report) > 0

        if should_generate_report and alerts_created:
            try:
                logger.info(f"Generating signal report for {len(alerts_created)} matches")

                # Get instruction details for report
                instruction_names = list(set(a['instruction_name'] for a in alerts_created))
                instruction_ids = list(set(a['instruction_id'] for a in alerts_created))

                # Build default report prompt if not provided
                default_prompt = """
Analyze the following signal matches and create a comprehensive intelligence report.

## Your Task
1. Summarize the key findings across all matched articles
2. Identify common themes and patterns
3. State what happened and what changed, with counts; distinguish new developments from ongoing ones
4. Note any gaps or areas requiring further investigation

Format your response as a structured markdown report with clear sections.
"""
                # Use report_prompt from request, or from first instruction with report enabled, or default
                report_prompt = req.report_prompt
                if not report_prompt and instructions_with_report:
                    report_prompt = instructions_with_report[0].get('report_prompt')
                if not report_prompt:
                    report_prompt = default_prompt
                report_prompt = _apply_recommendations_pref(
                    report_prompt,
                    instructions_with_report[0].get('config') if instructions_with_report else None)

                # Build article summaries for report
                alerts_summary = "\n\n".join([
                    f"### Match {i+1}: {a['instruction_name']}\n"
                    f"**Article URI:** {a['article_uri']}\n"
                    f"**Priority:** {a['threat_level']}\n"
                    f"**Confidence:** {a['confidence']}\n"
                    f"**Summary:** {a['summary']}\n"
                    f"**Reasoning:** {a['reasoning']}"
                    for i, a in enumerate(alerts_created)
                ])

                # Situational timeline for the topic: lets the report say what
                # is genuinely NEW versus ongoing instead of re-reporting the
                # same developments every run.
                timeline_block = ""
                if req.topic:
                    try:
                        from app.services.timeline_rollup import (
                            build_timeline_context, resolve_scope_for_topic)
                        _tconn = db._temp_get_connection()
                        try:
                            _st, _sid = resolve_scope_for_topic(_tconn, req.topic)
                            timeline_block = build_timeline_context(_tconn, _st, _sid)
                        finally:
                            _tconn.close()
                    except Exception as _te:
                        logger.debug(f"timeline context for report skipped: {_te}")

                timeline_section = ""
                if timeline_block:
                    timeline_section = f"""
## Situational timeline (background — already known)
{timeline_block}

Use the timeline only to distinguish new developments from ongoing ones; do not restate it as findings.
"""

                full_prompt = f"""
{report_prompt}
{timeline_section}
## Signal Instructions Analyzed
{', '.join(instruction_names)}

## Matched Articles ({len(alerts_created)} matches)
{alerts_summary}
"""

                report_system_prompt = _SIGNAL_REPORT_SYSTEM_BASE + _org_persona_report_prefix(db)
                report_messages = [
                    {"role": "system", "content": report_system_prompt},
                    {"role": "user", "content": full_prompt}
                ]

                report_content = await _generate_report_with_retry(
                    ai_model, report_messages,
                    label=', '.join(instruction_names) or 'signal report')

                if report_content:
                    # Generate report name if not provided
                    from datetime import datetime
                    report_name = req.report_name or f"Signal Report - {instruction_names[0]} - {datetime.now().strftime('%Y-%m-%d %H:%M')}"

                    # Save the report
                    report_id = db.facade.create_saved_signal_report(
                        instruction_id=instruction_ids[0] if len(instruction_ids) == 1 else None,
                        instruction_name=', '.join(instruction_names),
                        name=report_name,
                        topic=req.topic,
                        description=f"Auto-generated report from {len(alerts_created)} signal matches",
                        report_prompt=report_prompt,
                        report_content=report_content,
                        alerts_data=alerts_created,
                        article_uris=[a['article_uri'] for a in alerts_created],
                        articles_used=len(alerts_created),
                        config={'days_back': req.days_back, 'max_articles': req.max_articles, 'model_requested': req.model},
                        # Record the model that actually ran, not the alias asked for:
                        # most names resolve to a different vendor entirely, and a
                        # provenance record naming a model that never ran is false.
                        model_used=resolve_model_identity(req.model)
                    )

                    report_data = {
                        'id': report_id,
                        'name': report_name,
                        'content': report_content,
                        'articles_used': len(alerts_created)
                    }
                    logger.info(f"Generated signal report ID: {report_id}")
                else:
                    # Guard: report empty after retries. Provide a deterministic
                    # fallback so a single-instruction run's email still carries
                    # an analysis section (not saved as a report — id=None).
                    logger.warning("Report generation returned empty after retries; using deterministic fallback summary")
                    report_data = {
                        'id': None,
                        'name': f"Signal Summary - {instruction_names[0]}" if instruction_names else "Signal Summary",
                        'content': _build_fallback_report(', '.join(instruction_names), alerts_created),
                        'articles_used': len(alerts_created)
                    }

            except Exception as report_error:
                logger.error(f"Error generating signal report: {report_error}")
                # Don't fail the whole operation if report generation fails

        # Process additional actions from instruction config (deep_research, send_email, podcast)
        deep_research_results = []
        podcast_summaries = []
        email_sent = False

        # If unified report was requested for multi-agent run, we'll send ONE email after the loop
        # instead of individual emails for each agent
        # Note: Don't require report_data here - skip individual emails if user requested unified report
        unified_report_requested = req.generate_report and len(instructions) > 1
        unified_email_recipients = set()  # Collect unique recipients for unified email

        logger.info(f"Run signals: generate_report={req.generate_report}, instructions={len(instructions)}, unified_report_requested={unified_report_requested}")

        for instruction in instructions:
            config = instruction.get('config') or {}
            instruction_alerts = [a for a in alerts_created if a.get('instruction_id') == instruction['id']]

            if not instruction_alerts:
                continue  # No matches for this instruction, skip actions

            # Check alert threshold for notifications
            alert_threshold = config.get('alert_threshold', 1)
            meets_threshold = len(instruction_alerts) >= alert_threshold

            # Deep Research Action
            if config.get('deep_research') and instruction_alerts:
                try:
                    from app.vector_store import search_articles as vector_search_articles

                    logger.info(f"Running deep research for instruction: {instruction['name']}")

                    # Build search query from matched articles
                    search_terms = []
                    for alert in instruction_alerts[:5]:  # Use top 5 matches
                        if alert.get('summary'):
                            search_terms.append(alert['summary'])

                    if search_terms:
                        search_query = " ".join(search_terms[:3])[:500]  # Limit query length
                        metadata_filter = {"topic": req.topic} if req.topic else None

                        # Search for related articles
                        related_articles = vector_search_articles(
                            query=search_query,
                            top_k=20,
                            metadata_filter=metadata_filter
                        )

                        # Filter out articles already matched
                        matched_uris = {a.get('article_uri') for a in instruction_alerts}
                        new_related = []
                        for result in related_articles or []:
                            metadata = result.get('metadata', {})
                            uri = metadata.get('uri')
                            if uri and uri not in matched_uris:
                                new_related.append({
                                    'uri': uri,
                                    'title': metadata.get('title', 'Unknown'),
                                    'summary': metadata.get('summary', ''),
                                    'news_source': metadata.get('news_source', 'Unknown'),
                                    'similarity_score': result.get('score', 0)
                                })

                        if new_related:
                            deep_research_results.append({
                                'instruction_id': instruction['id'],
                                'instruction_name': instruction['name'],
                                'related_articles': new_related[:10],
                                'total_found': len(new_related)
                            })
                            logger.info(f"Deep research found {len(new_related)} related articles for {instruction['name']}")

                except Exception as dr_error:
                    logger.error(f"Error in deep research for {instruction['name']}: {dr_error}")

            # Generate Podcast Summary Action
            if config.get('generate_podcast') and instruction_alerts:
                try:
                    logger.info(f"Generating podcast summary for instruction: {instruction['name']}")

                    # Build podcast-friendly summary of matches
                    alerts_summary = "\n\n".join([
                        f"Story {i+1}: {a['summary']}\n"
                        f"Threat Level: {a['threat_level']}\n"
                        f"Key Details: {a['reasoning'][:300]}..."
                        for i, a in enumerate(instruction_alerts[:10])  # Limit to top 10 for podcast
                    ])

                    # Use custom podcast prompt if configured, otherwise use default
                    custom_podcast_prompt = config.get('podcast_prompt')
                    if custom_podcast_prompt:
                        podcast_prompt = f"""{custom_podcast_prompt}

SIGNAL: {instruction['name']}
TOPIC: {req.topic or 'General Intelligence'}
MATCHES FOUND: {len(instruction_alerts)}

KEY FINDINGS:
{alerts_summary}

Write the complete podcast script:
"""
                    else:
                        podcast_prompt = f"""
Create a podcast-style audio script summarizing these intelligence findings. Write it as if you're a host delivering a briefing to listeners.

SIGNAL: {instruction['name']}
TOPIC: {req.topic or 'General Intelligence'}
MATCHES FOUND: {len(instruction_alerts)}

KEY FINDINGS:
{alerts_summary}

REQUIREMENTS:
1. Start with a brief, engaging intro (e.g., "Welcome to today's intelligence briefing...")
2. Summarize the most important findings in conversational, easy-to-follow language
3. Highlight threat levels and urgency where relevant
4. Connect related stories if patterns emerge
5. End with key takeaways and recommended actions
6. Keep the tone professional but accessible
7. Target length: 2-3 minutes when read aloud (approximately 400-500 words)

Write the complete podcast script:
"""

                    podcast_messages = [
                        {"role": "system", "content": "You are a professional intelligence briefing host creating engaging podcast content from signal detection data."},
                        {"role": "user", "content": podcast_prompt}
                    ]

                    podcast_content = await run_in_threadpool(ai_model.generate_response, podcast_messages)

                    if podcast_content and not ("⚠️" in podcast_content or "unavailable" in podcast_content.lower()):
                        # Generate audio from script using configured voice
                        audio_url = None
                        voice_id = config.get('podcast_voice_id')

                        if voice_id:
                            try:
                                import re
                                from datetime import datetime
                                from elevenlabs import ElevenLabs
                                from app.utils.audio import AUDIO_DIR, ensure_audio_directory

                                ELEVENLABS_API_KEY = os.getenv('PROVIDER_ELEVENLABS_API_KEY') or os.getenv('ELEVENLABS_API_KEY')

                                if ELEVENLABS_API_KEY:
                                    logger.info(f"Generating podcast audio for {instruction['name']} with voice {voice_id}")

                                    # Clean the script for TTS
                                    def clean_text_for_tts(raw: str) -> str:
                                        text = raw
                                        text = re.sub(r"\[(?:[^\]]*(music|sound|sfx|fade)[^\]]*)\]", "", text, flags=re.IGNORECASE)
                                        text = re.sub(r"\((?:[^)]*(music|sound|sfx|fade)[^)]*)\)", "", text, flags=re.IGNORECASE)
                                        text = re.sub(r"^\s*\[[^\]]+\]\s*", "", text, flags=re.MULTILINE)
                                        text = re.sub(r"^\*\*[\w\s\-]+:\*\*\s*", "", text, flags=re.MULTILINE)
                                        text = re.sub(r"^\*\*[\w\s\-]+\*\*:\s*", "", text, flags=re.MULTILINE)
                                        cleaned_lines = []
                                        for ln in text.splitlines():
                                            lowered = ln.lower()
                                            if any(kw in lowered for kw in ["intro music", "music fades", "sound effect", "sfx", "fade in", "fade out"]):
                                                continue
                                            if "podcast script" in lowered or ln.strip().startswith("#"):
                                                continue
                                            if ln.strip():
                                                cleaned_lines.append(ln.strip())
                                        return " ".join(cleaned_lines)

                                    cleaned_script = clean_text_for_tts(podcast_content)

                                    if cleaned_script:
                                        client = ElevenLabs(api_key=ELEVENLABS_API_KEY)

                                        # Generate audio
                                        audio_generator = client.text_to_speech.convert(
                                            voice_id=voice_id,
                                            text=cleaned_script,
                                            model_id="eleven_multilingual_v2",
                                            output_format="mp3_44100_128"
                                        )

                                        audio_bytes = b"".join(b if isinstance(b, bytes) else b.encode() for b in audio_generator)

                                        if audio_bytes:
                                            if not ensure_audio_directory():
                                                raise RuntimeError("Could not create audio directory")

                                            podcast_id = str(uuid.uuid4())[:8]
                                            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
                                            output_filename = f"signal_podcast_{podcast_id}_{timestamp}.mp3"
                                            output_path = AUDIO_DIR / output_filename

                                            with open(output_path, 'wb') as f:
                                                f.write(audio_bytes)

                                            audio_url = f"/static/audio/{output_filename}"
                                            logger.info(f"Generated podcast audio: {audio_url} ({len(audio_bytes)} bytes)")
                                else:
                                    logger.warning("ElevenLabs API key not configured - skipping audio generation")

                            except Exception as tts_error:
                                logger.error(f"Error generating podcast audio: {tts_error}")

                        podcast_summaries.append({
                            'instruction_id': instruction['id'],
                            'instruction_name': instruction['name'],
                            'content': podcast_content,
                            'matches_count': len(instruction_alerts),
                            'topic': req.topic,
                            'voice_id': voice_id,
                            'audio_url': audio_url  # Include audio URL if generated
                        })
                        logger.info(f"Generated podcast summary for {instruction['name']} ({len(podcast_content)} chars)")

                        # Update saved report to include podcast link if report exists and audio was generated
                        if report_data and audio_url and instruction.get('generate_report'):
                            try:
                                domain = os.getenv("DOMAIN", "localhost:10015")
                                protocol = "https" if "localhost" not in domain else "http"
                                base_url = f"{protocol}://{domain}"
                                full_podcast_url = f"{base_url}{audio_url}" if audio_url.startswith('/') else audio_url

                                # Append podcast section to report content
                                updated_content = report_data.get('content', '')
                                updated_content += f"\n\n---\n\n## 🎙️ Audio Briefing\n\nListen to an AI-generated podcast summary of this report:\n\n**[▶️ Play Audio Briefing]({full_podcast_url})**"

                                # Update the saved report in the database
                                db.facade.update_saved_signal_report_content(
                                    report_id=report_data['id'],
                                    report_content=updated_content
                                )

                                # Also update report_data so email gets the updated content
                                report_data['content'] = updated_content
                                logger.info(f"Updated report {report_data['id']} with podcast link")
                            except Exception as update_error:
                                logger.error(f"Error updating report with podcast link: {update_error}")
                    else:
                        logger.warning(f"Podcast generation returned empty response for {instruction['name']}")

                except Exception as podcast_error:
                    logger.error(f"Error generating podcast for {instruction['name']}: {podcast_error}")

            # Send Email Action (only if threshold is met)
            if config.get('send_email') and instruction_alerts and meets_threshold:
                # Get recipient from config or use default
                recipient = config.get('email_recipient')
                if not recipient:
                    # Try to get user's email from session if available
                    user_info = session.get('user', {}) if isinstance(session, dict) else {}
                    recipient = user_info.get('email')

                if recipient:
                    # If unified report requested, collect recipients and skip individual emails
                    if unified_report_requested:
                        unified_email_recipients.add(recipient)
                        logger.info(f"Unified report requested - skipping individual email for {instruction['name']}, will send combined email")
                    else:
                        # Send individual email for this instruction
                        try:
                            from app.services.email_service import get_email_service

                            email_service = get_email_service()
                            if email_service.is_available():
                                # Check if this instruction has a podcast with audio
                                podcast_audio_url = None
                                for ps in podcast_summaries:
                                    if ps.get('instruction_id') == instruction['id'] and ps.get('audio_url'):
                                        podcast_audio_url = ps['audio_url']
                                        break

                                # Include report content if this instruction has generate_report enabled
                                # IMPORTANT: For multi-agent runs, generate per-instruction reports
                                # to avoid sending combined report in all emails
                                email_report_content = None
                                email_report_id = None
                                if instruction.get('generate_report') and instruction_alerts:
                                    # If running multiple instructions, generate per-instruction report
                                    if len(instructions) > 1:
                                        try:
                                            # Generate a quick report for this instruction only
                                            instruction_report_prompt = instruction.get('report_prompt') or """
Analyze the following signal matches and create a brief intelligence summary.
State what happened and what changed, with counts; distinguish new developments from ongoing ones.
Format as a concise markdown report.
"""
                                            instruction_report_prompt = _apply_recommendations_pref(
                                                instruction_report_prompt, instruction.get('config'))
                                            alerts_summary = "\n\n".join([
                                                f"**Article:** {a['article_uri']}\n"
                                                f"**Priority:** {a['threat_level']}\n"
                                                f"**Summary:** {a['summary']}\n"
                                                f"**Reasoning:** {a['reasoning']}"
                                                for a in instruction_alerts[:10]  # Limit to 10 for email
                                            ])
                                            per_inst_prompt = f"""
{instruction_report_prompt}

## Signal: {instruction['name']}
{instruction.get('instruction', '')}

## Matched Articles ({len(instruction_alerts)} matches)
{alerts_summary}
"""
                                            per_inst_messages = [
                                                {"role": "system", "content": "You are an intelligence analyst creating brief signal reports. Any recommendations must be actions the READER can take within their own remit — never directives to governments, regulators, or other third parties the reader does not control." + CLINICAL_STYLE},
                                                {"role": "user", "content": per_inst_prompt}
                                            ]
                                            per_inst_report = await _generate_report_with_retry(
                                                ai_model, per_inst_messages, label=instruction['name'])
                                            if per_inst_report:
                                                email_report_content = per_inst_report
                                                logger.info(f"Generated per-instruction report for email: {instruction['name']}")
                                            else:
                                                # Guard: don't email a bare match list with no analysis.
                                                email_report_content = _build_fallback_report(
                                                    instruction['name'], instruction_alerts)
                                                logger.warning(f"Per-instruction report empty after retries for "
                                                               f"{instruction['name']}; using fallback summary")
                                        except Exception as per_inst_error:
                                            logger.error(f"Error generating per-instruction report for {instruction['name']}: {per_inst_error}")
                                            email_report_content = _build_fallback_report(
                                                instruction['name'], instruction_alerts)
                                    elif report_data:
                                        # Single instruction run - use the shared report
                                        email_report_content = report_data.get('content')
                                        email_report_id = report_data.get('id')

                                success = email_service.send_signal_alert_email(
                                    to_address=recipient,
                                    instruction_name=instruction['name'],
                                    matches=instruction_alerts,
                                    topic=req.topic,
                                    report_content=email_report_content,
                                    podcast_url=None,  # No longer sent separately - now embedded in report
                                    report_id=email_report_id,
                                    **_report_email_extras(email_report_id, instruction['name'],
                                                           email_report_content, config)
                                )
                                if success:
                                    email_sent = True
                                    logger.info(f"Email notification sent to {recipient} for {instruction['name']} ({len(instruction_alerts)} matches >= threshold {alert_threshold})")
                            else:
                                logger.warning("Email service not configured - skipping email notification")

                        except Exception as email_error:
                            logger.error(f"Error sending email for {instruction['name']}: {email_error}")
                else:
                    logger.warning(f"No email recipient configured for {instruction['name']}")
            elif config.get('send_email') and instruction_alerts and not meets_threshold:
                logger.info(f"Email notification skipped for {instruction['name']}: {len(instruction_alerts)} matches < threshold {alert_threshold}")

            # Bluesky DM Action (only if threshold is met)
            if config.get('bluesky_dm') and instruction_alerts and meets_threshold:
                try:
                    from app.services.bluesky_notification_service import get_bluesky_notification_service

                    bluesky_service = get_bluesky_notification_service()
                    if bluesky_service.is_available():
                        recipient = config.get('bluesky_recipient')
                        if recipient:
                            success = bluesky_service.send_signal_alert_dm(
                                recipient_handle=recipient,
                                instruction_name=instruction['name'],
                                matches=instruction_alerts,
                                topic=req.topic
                            )
                            if success:
                                logger.info(f"Bluesky DM sent to {recipient} for {instruction['name']} ({len(instruction_alerts)} matches >= threshold {alert_threshold})")
                        else:
                            logger.warning(f"No Bluesky recipient configured for {instruction['name']}")
                    else:
                        logger.warning("Bluesky notification service not configured - skipping DM")

                except Exception as bluesky_error:
                    logger.error(f"Error sending Bluesky DM for {instruction['name']}: {bluesky_error}")
            elif config.get('bluesky_dm') and instruction_alerts and not meets_threshold:
                logger.info(f"Bluesky DM skipped for {instruction['name']}: {len(instruction_alerts)} matches < threshold {alert_threshold}")

        # Send unified email if requested (after processing all instructions)
        if unified_report_requested and unified_email_recipients and alerts_created:
            try:
                from app.services.email_service import get_email_service

                email_service = get_email_service()
                if email_service.is_available():
                    # Build list of instruction names that had matches
                    instruction_names_with_matches = list(set(a['instruction_name'] for a in alerts_created))
                    unified_instruction_name = f"Unified Report: {', '.join(instruction_names_with_matches[:3])}"
                    if len(instruction_names_with_matches) > 3:
                        unified_instruction_name += f" (+{len(instruction_names_with_matches) - 3} more)"

                    # Get report content if available
                    report_content = report_data.get('content') if report_data else None
                    report_id = report_data.get('id') if report_data else None

                    for recipient in unified_email_recipients:
                        success = email_service.send_signal_alert_email(
                            to_address=recipient,
                            instruction_name=unified_instruction_name,
                            matches=alerts_created,  # All alerts from all agents
                            topic=req.topic,
                            report_content=report_content,
                            podcast_url=None,
                            report_id=report_id,
                            **_report_email_extras(report_id, unified_instruction_name,
                                                   report_content, None)
                        )
                        if success:
                            email_sent = True
                            logger.info(f"Unified report email sent to {recipient} with {len(alerts_created)} total matches from {len(instruction_names_with_matches)} agents")

            except Exception as unified_email_error:
                logger.error(f"Error sending unified report email: {unified_email_error}")

        return {
            "success": True,
            "message": f"Analyzed {len(articles)} articles with {len(instructions)} signal instructions",
            "alerts_created": alerts_created,
            "total_matches": total_matches,
            "instructions_run": len(instructions),
            "articles_analyzed": len(articles),
            "analysis_period": f"{start_date_dt.strftime('%Y-%m-%d')} to {end_date_dt.strftime('%Y-%m-%d')}",
            "report": report_data,
            "podcast_summaries": podcast_summaries if podcast_summaries else None,
            "deep_research": deep_research_results if deep_research_results else None,
            "email_sent": email_sent
        }

    except Exception as exc:
        logger.error("Error in run signal instructions: %s", exc)
        raise HTTPException(status_code=500, detail="Signal runner error")


def _record_manual_run(instruction_id: int, status: str, error: Optional[str] = None) -> None:
    """Record a run started by hand (Run / Run all) on the agent: last run time, status, error and
    run count, as the scheduler does for scheduled runs (app/tasks/observer_agent_monitor.py). The
    next scheduled time is left alone. Never raises: a bookkeeping failure must not fail the run."""
    try:
        from sqlalchemy import text as _text
        from app.database import get_database_instance
        conn = get_database_instance()._temp_get_connection()
        try:
            conn.execute(_text("""
                UPDATE signal_instructions
                SET last_run_at = NOW(),
                    last_run_status = :status,
                    last_run_error = :error,
                    run_count = COALESCE(run_count, 0) + CASE WHEN :status = 'success' THEN 1 ELSE 0 END,
                    updated_at = NOW()
                WHERE id = :id
            """), {"id": instruction_id, "status": status, "error": (error or None) and str(error)[:1000]})
            conn.commit()
        finally:
            conn.close()
    except Exception as exc:
        logging.getLogger(__name__).warning(f"Could not record the manual run of agent {instruction_id}: {exc}")


async def _run_signals_background(
    run_id: str,
    req: _RunSignalRequest,
    session: dict
):
    """Background task to run signal instructions.

    Updates _signal_runs with progress and results.
    """
    logger = logging.getLogger(__name__)
    logger.info(f"[{run_id}] Starting background signal run for {len(req.instruction_ids)} instruction(s)")

    try:
        from app.database import get_database_instance
        from datetime import datetime, timedelta

        db = get_database_instance()

        # Get the specific signal instructions
        all_instructions = db.facade.get_signal_instructions(topic=req.topic, active_only=False)
        instructions = [inst for inst in all_instructions if inst['id'] in req.instruction_ids and inst['is_active']]

        if not instructions:
            with _signal_runs_lock:
                _signal_runs[run_id]["status"] = "completed"
                _signal_runs[run_id]["result"] = {"success": False, "message": "No active instructions found"}
            return

        # Get articles for the specified time range
        end_date_dt = datetime.now()
        start_date_dt = end_date_dt - timedelta(days=req.days_back)

        query = """
        SELECT uri, title, summary, news_source, publication_date, category, sentiment,
               tags, extracted_article_topics, extracted_article_keywords
        FROM articles
        WHERE publication_date >= ? AND publication_date <= ?
        AND NULLIF(TRIM(sentiment), '') IS NOT NULL
        AND (category IS NOT NULL OR (social_meta IS NOT NULL AND social_meta::text <> 'null'
             AND topic_alignment_score >= 0.4
             AND NOT EXISTS (SELECT 1 FROM bw_finding_reviews _fpr
                             WHERE _fpr.article_uri = articles.uri AND _fpr.status = 'false_positive')))
        """ + "AND " + readable_sql() + "\n"
        params = [start_date_dt.strftime('%Y-%m-%d'), end_date_dt.strftime('%Y-%m-%d %H:%M:%S')]

        from app.core.modules import is_dedicated_bw
        if is_dedicated_bw():
            clause, clause_params = _dedicated_bw_topic_filter(
                req.topic, _any_entities_to_monitor(instructions))
            query += clause
            params.extend(clause_params)
        elif req.topic:
            query += " AND (topic = ? OR title LIKE ? OR summary LIKE ?)"
            topic_pattern = f"%{req.topic}%"
            params.extend([req.topic, topic_pattern, topic_pattern])

        query += " ORDER BY publication_date DESC NULLS LAST LIMIT ?"
        params.append(req.max_articles)

        articles = db.fetch_all(query, params)

        if not articles:
            with _signal_runs_lock:
                _signal_runs[run_id]["status"] = "completed"
                _signal_runs[run_id]["result"] = {
                    "success": False,
                    "message": f"No articles found for analysis in the last {req.days_back} days"
                }
            return

        # Initialize LLM
        from app.ai_models import LiteLLMModel

        ai_model = LiteLLMModel.get_instance(req.model)
        if not ai_model:
            with _signal_runs_lock:
                _signal_runs[run_id]["status"] = "failed"
                _signal_runs[run_id]["error"] = f"Failed to initialize model {req.model}"
            return

        # Process each instruction
        alerts_created = []
        total_matches = 0
        processed_count = 0

        for instruction in instructions:
            try:
                # Run using internal function
                result = await _run_signal_instruction_internal(
                    instruction_id=instruction['id'],
                    days_back=req.days_back,
                    tag_articles=req.tag_flagged_articles,
                    model=req.model
                )
                if result.get('success'):
                    total_matches += result.get('alerts_created', 0)
                _record_manual_run(instruction['id'], 'success' if result.get('success') else 'error',
                                   None if result.get('success') else result.get('error'))

                processed_count += 1
                with _signal_runs_lock:
                    _signal_runs[run_id]["progress"] = processed_count
                    _signal_runs[run_id]["current_instruction"] = instruction['name']

            except Exception as inst_error:
                logger.error(f"[{run_id}] Error processing instruction {instruction['name']}: {inst_error}")
                _record_manual_run(instruction['id'], 'error', str(inst_error))

        # Mark as completed
        with _signal_runs_lock:
            _signal_runs[run_id]["status"] = "completed"
            _signal_runs[run_id]["completed_at"] = datetime.now().isoformat()
            _signal_runs[run_id]["result"] = {
                "success": True,
                "total_matches": total_matches,
                "instructions_run": len(instructions),
                "articles_analyzed": len(articles)
            }

        logger.info(f"[{run_id}] Background signal run completed: {total_matches} matches from {len(instructions)} instructions")

    except Exception as exc:
        logger.error(f"[{run_id}] Error in background signal run: {exc}", exc_info=True)
        with _signal_runs_lock:
            _signal_runs[run_id]["status"] = "failed"
            _signal_runs[run_id]["error"] = str(exc)


@router.get("/signal-run-status/{run_id}")
async def get_signal_run_status(
    run_id: str,
    session=Depends(verify_session_optional),
):
    """Get status of a background signal run."""
    with _signal_runs_lock:
        if run_id not in _signal_runs:
            raise HTTPException(status_code=404, detail=f"Run {run_id} not found")
        return _signal_runs[run_id]


# Scheduled observer runs pick articles by when AuNoo collected them, not by
# when they were published. A publication-date window missed most of what
# arrives late (on Jabra and PERI, two-thirds of new articles were published
# more than a week before collection) and re-read the same days on every run.
# The overlap covers articles collected before the last run but analysed
# after it; already-alerted articles are excluded, so it causes no repeats.
# Observers are for detection and alerting: one alert per event. Without
# this, three outlets reporting the same funding round gave three alerts.
_ONE_ALERT_PER_EVENT = (
    "When several articles report the same event, return ONE match for it, "
    "using the article with the most complete and authoritative account, and "
    "mention the other sources in its reasoning. Do not return separate "
    "matches for the same event."
)
_OBSERVER_OVERLAP = timedelta(days=1)
_OBSERVER_MAX_AGE_DAYS = 14


def _observer_window(last_run_at, now: datetime, days_back: int,
                     max_age_days: int = _OBSERVER_MAX_AGE_DAYS):
    """Return (collected_since, published_since) for a scheduled run.

    collected_since is the previous run minus the overlap, or ``days_back``
    days ago on a first run. published_since drops old stories that a search
    collected late: an observer alerts on news, not on back-catalogue.
    Both are naive local times, matching the text dates in ``articles``.
    """
    if last_run_at is not None:
        if isinstance(last_run_at, str):
            # The facade hands the row's timestamps over as ISO text
            # (get_signal_instructions), so every run after the first used to
            # fail here with "unsupported operand type(s) for -: 'str' and
            # 'datetime.timedelta'" and be logged as a success with no alerts.
            last_run_at = datetime.fromisoformat(last_run_at)
        if getattr(last_run_at, "tzinfo", None) is not None:
            last_run_at = last_run_at.astimezone().replace(tzinfo=None)
        collected_since = last_run_at - _OBSERVER_OVERLAP
    else:
        collected_since = now - timedelta(days=days_back)
    return collected_since, now - timedelta(days=max_age_days)


async def _run_signal_instruction_internal(
    instruction_id: int,
    days_back: int = 7,
    tag_articles: bool = True,
    model: Optional[str] = None
) -> Dict[str, Any]:
    """
    Internal function to run a single signal instruction.
    Used by the observer agent scheduler.

    Args:
        instruction_id: The ID of the signal instruction to run
        days_back: Number of days to look back for articles
        tag_articles: Whether to tag matching articles
        model: LLM model to use

    Returns:
        Dict with success status and alerts_created count
    """
    logger = logging.getLogger(__name__)

    try:
        from app.database import get_database_instance
        from datetime import datetime, timedelta

        db = get_database_instance()

        # Get the specific instruction
        all_instructions = db.facade.get_signal_instructions(topic=None, active_only=False)
        instruction = next((inst for inst in all_instructions if inst['id'] == instruction_id), None)

        if not instruction:
            return {"success": False, "alerts_created": 0, "error": f"Instruction {instruction_id} not found"}

        if not instruction.get('is_active'):
            return {"success": False, "alerts_created": 0, "error": f"Instruction {instruction_id} is not active"}

        # Get instruction topic
        topic = instruction.get('topic')

        config = instruction.get('config') or {}

        # Articles collected since the last run, published in the last
        # max_age_days. See _observer_window.
        end_date_dt = datetime.now()
        collected_since_dt, start_date_dt = _observer_window(
            instruction.get('last_run_at'), end_date_dt, days_back,
            int(config.get('max_age_days') or _OBSERVER_MAX_AGE_DAYS))
        collected_since = collected_since_dt.strftime('%Y-%m-%d %H:%M:%S')
        max_articles = config.get('max_articles', 100)
        search_strategy = config.get('search_strategy', 'recent')
        # Honor the instruction's configured model (e.g. bedrock-kimi-k2-5);
        # the `model` arg only overrides when a caller passes one explicitly.
        model = model or config.get('model') or "bedrock-kimi-k2-5"

        # Initialize LLM
        from app.ai_models import LiteLLMModel
        from fastapi.concurrency import run_in_threadpool

        ai_model = LiteLLMModel.get_instance(model)
        if not ai_model:
            return {"success": False, "alerts_created": 0, "error": f"Failed to initialize model {model}"}

        # Helper function to format articles
        def get_field(article, field, default=''):
            val = article.get(field) if hasattr(article, 'get') else article.get(field, default)
            return val if val else default

        def format_articles_for_llm(article_batch):
            return "\n\n".join([
                f"Article {i+1}:\n"
                f"Title: {get_field(article, 'title')}\n"
                f"Source: {get_field(article, 'news_source')}\n"
                f"Date: {get_field(article, 'publication_date')}\n"
                f"Category: {get_field(article, 'category', 'Unknown')}\n"
                f"Sentiment: {get_field(article, 'sentiment', 'Unknown')}\n"
                f"Tags: {get_field(article, 'tags', 'None')}\n"
                f"Topics: {get_field(article, 'extracted_article_topics', 'None')}\n"
                f"Keywords: {get_field(article, 'extracted_article_keywords', 'None')}\n"
                f"Summary: {get_field(article, 'summary')}\n"
                f"URI: {get_field(article, 'uri')}"
                for i, article in enumerate(article_batch)
            ])

        # Select articles based on search strategy (matching inline runner logic)
        if search_strategy == 'semantic':
            # Use vector search to find relevant articles
            try:
                from app.vector_store import search_articles as vector_search_articles

                search_query = f"{instruction['name']} {instruction['instruction']}"
                entities = config.get('entities_to_monitor', [])
                if entities:
                    search_query += " " + " ".join(entities[:5])
                search_query = search_query[:500]

                metadata_filter = {"topic": topic} if topic else None

                vector_results = vector_search_articles(
                    query=search_query,
                    top_k=min(max_articles, 200),
                    metadata_filter=metadata_filter
                )

                articles = []
                for result in vector_results or []:
                    metadata = result.get('metadata', {})
                    articles.append({
                        'uri': metadata.get('uri'),
                        'title': metadata.get('title', ''),
                        'summary': metadata.get('summary', ''),
                        'news_source': metadata.get('news_source', ''),
                        'publication_date': metadata.get('publication_date', ''),
                        'category': metadata.get('category', ''),
                        'sentiment': metadata.get('sentiment', ''),
                        'tags': metadata.get('tags', ''),
                        'extracted_article_topics': metadata.get('extracted_article_topics', ''),
                        'extracted_article_keywords': metadata.get('extracted_article_keywords', ''),
                    })

                logger.info(f"Semantic search found {len(articles)} relevant articles for {instruction['name']}")

                # Also do text search for entities to catch articles not in vector store
                entities = config.get('entities_to_monitor', [])
                if entities:
                    seen_uris = {a['uri'] for a in articles}
                    entity_conditions = " OR ".join(["title ILIKE ? OR summary ILIKE ?" for _ in entities])
                    entity_params = []
                    for entity in entities:
                        pattern = f"%{entity}%"
                        entity_params.extend([pattern, pattern])

                    entity_query = f"""
                    SELECT uri, title, summary, news_source, publication_date, category, sentiment,
                           tags, extracted_article_topics, extracted_article_keywords
                    FROM articles
                    WHERE ({entity_conditions})
                    AND submission_date >= ?
                    AND publication_date >= ? AND publication_date <= ?
                    AND NULLIF(TRIM(sentiment), '') IS NOT NULL
                    AND (category IS NOT NULL OR (social_meta IS NOT NULL AND social_meta::text <> 'null'
             AND topic_alignment_score >= 0.4
             AND NOT EXISTS (SELECT 1 FROM bw_finding_reviews _fpr
                             WHERE _fpr.article_uri = articles.uri AND _fpr.status = 'false_positive')))
                    AND {readable_sql()}
                    ORDER BY publication_date DESC NULLS LAST LIMIT ?
                    """
                    entity_params.extend([collected_since, start_date_dt.strftime('%Y-%m-%d'),
                                          end_date_dt.strftime('%Y-%m-%d %H:%M:%S'), max_articles])
                    entity_articles = db.fetch_all(entity_query, entity_params)

                    added = 0
                    for ea in entity_articles:
                        uri = ea.get('uri') if hasattr(ea, 'get') else ea['uri']
                        if uri and uri not in seen_uris:
                            articles.append(dict(ea))
                            seen_uris.add(uri)
                            added += 1
                    if added:
                        logger.info(f"Entity text search added {added} more articles for {instruction['name']}")

            except Exception as vs_error:
                logger.error(f"Vector search failed, falling back to recent: {vs_error}")
                search_strategy = 'recent'  # Fall through to date query below

        if search_strategy != 'semantic':
            # Articles collected since the last run (see _observer_window).
            # Already-alerted URIs are excluded in SQL so the whole remaining
            # window is fetched — max_articles does not cap this path.
            query = """
            SELECT uri, title, summary, news_source, publication_date, category, sentiment,
                   tags, extracted_article_topics, extracted_article_keywords
            FROM articles
            WHERE submission_date >= ?
            AND publication_date >= ? AND publication_date <= ?
            AND NULLIF(TRIM(sentiment), '') IS NOT NULL
            AND (category IS NOT NULL OR (social_meta IS NOT NULL AND social_meta::text <> 'null'
             AND topic_alignment_score >= 0.4
             AND NOT EXISTS (SELECT 1 FROM bw_finding_reviews _fpr
                             WHERE _fpr.article_uri = articles.uri AND _fpr.status = 'false_positive')))
            AND uri NOT IN (SELECT article_uri FROM signal_alerts
                            WHERE instruction_id = ? AND article_uri IS NOT NULL)
            """ + "AND " + readable_sql() + "\n"
            params = [collected_since, start_date_dt.strftime('%Y-%m-%d'),
                      end_date_dt.strftime('%Y-%m-%d %H:%M:%S'), instruction_id]

            from app.core.modules import is_dedicated_bw
            if is_dedicated_bw():
                clause, clause_params = _dedicated_bw_topic_filter(
                    topic, bool(config.get('entities_to_monitor')))
                query += clause
                params.extend(clause_params)
            elif topic:
                # A market monitor's topic also owns the articles its own
                # phrases matched out of the corpus. Those were collected under
                # other topics, so `topic = ?` misses them — 282 of 606 on the
                # SOC Automation market. Vendor LinkedIn posts stay out: they
                # outnumber the news 152 to 122 and would make an observer
                # report the vendors' marketing back as market movement.
                market_clause = ""
                market_params = []
                if _market_corpus_topic(db, topic):
                    market_clause = (
                        " OR EXISTS (SELECT 1 FROM bw_market_articles ma"
                        " JOIN bw_markets m ON m.id = ma.market_id"
                        " WHERE ma.article_uri = articles.uri"
                        " AND (ma.score >= 12 OR ma.review_verdict = 'signal')"
                        " AND (COALESCE(articles.bias_source, '') <> 'vendor:linkedin'"
                        "      OR ma.review_verdict = 'signal')"
                        " AND COALESCE(m.config->'collection'->>'topic_name',"
                        " 'Market Monitoring ' || m.name) = ?)")
                    market_params = [topic]
                query += (" AND (topic = ? OR title LIKE ? OR summary LIKE ?"
                          f"{market_clause})")
                topic_pattern = f"%{topic}%"
                params.extend([topic, topic_pattern, topic_pattern])
                params.extend(market_params)

            query += " ORDER BY publication_date DESC NULLS LAST LIMIT ?"
            params.append(_SIGNAL_CANDIDATE_CEILING)

            articles = db.fetch_all(query, params)
            if len(articles) >= _SIGNAL_CANDIDATE_CEILING:
                logger.warning(
                    f"{instruction['name']}: candidate fetch hit the "
                    f"{_SIGNAL_CANDIDATE_CEILING}-row safety ceiling — oldest window "
                    f"articles are being dropped; consider a lower max_age_days")

        if not articles:
            logger.info(f"No articles found for instruction {instruction['name']} "
                        f"collected since {collected_since}")
            return {"success": True, "alerts_created": 0, "message": "No articles found"}

        # Suppress repeats: drop articles this instruction has already alerted
        # on, so daily emails only ever carry new articles (the lookback
        # window re-scans the same days every run).
        alerted_uris = _previously_alerted_uris(db, instruction_id)
        if alerted_uris:
            before_suppress = len(articles)
            articles = [a for a in articles if get_field(a, 'uri') not in alerted_uris]
            suppressed = before_suppress - len(articles)
            if suppressed:
                logger.info(
                    f"{instruction['name']}: suppressed {suppressed} previously-alerted "
                    f"article(s), {len(articles)} left to analyze")
            if not articles:
                return {"success": True, "alerts_created": 0,
                        "message": f"All {before_suppress} candidate articles previously alerted"}

        # Build entities section (matching inline runner)
        entities = config.get('entities_to_monitor', [])
        entities_section = ""
        if entities:
            entities_text = ", ".join(entities)
            entities_section = f"""
ENTITIES TO MONITOR:
{entities_text}

IMPORTANT: Prioritize articles that mention any of these specific entities. If an entity appears in an article, flag it with higher confidence and explicitly mention which entity was found in your reasoning.
"""

        # Process in batches
        BATCH_SIZE = 50
        if search_strategy == 'chunked' and len(articles) > BATCH_SIZE:
            article_batches = [articles[i:i+BATCH_SIZE] for i in range(0, len(articles), BATCH_SIZE)]
        else:
            article_batches = [articles[:BATCH_SIZE]] if search_strategy != 'semantic' else [articles[i:i+BATCH_SIZE] for i in range(0, len(articles), BATCH_SIZE)]

        alerts_created = 0
        created_alert_details = []

        # Build article lookup by URI for later
        article_lookup = {get_field(a, 'uri'): a for a in articles}
        norm_uri_lookup = {_normalize_uri(u): u for u in article_lookup if u}

        for batch_articles in article_batches:
            if not batch_articles:
                continue
            articles_text = format_articles_for_llm(batch_articles)

            system_prompt = f"""You are a news-monitoring analyst. Analyze the provided articles using this signal instruction:

SIGNAL: {instruction['name']}
DESCRIPTION: {instruction.get('description', 'No description')}
INSTRUCTION: {instruction['instruction']}
{entities_section}
Each article includes: Title, Source, Date, Category, Sentiment, Tags, Topics, Keywords, and Summary.
Use ALL of these fields when evaluating matches - Tags, Topics, and Keywords are especially useful for entity matching.

For EACH article that matches the signal, return a separate JSON object:
{{
    "article_uri": "exact_uri_from_input",
    "signal_detected": true,
    "confidence": 0.0-1.0,
    "summary": "Brief summary of what was detected",
    "reasoning": "Detailed explanation of why this article is relevant and matches the signal criteria",
    "threat_level": "low"|"medium"|"high" (how much this match warrants reader attention),
    "recommended_action": "What analysts should do"
}}

IMPORTANT: The "reasoning" field should explain WHY this article is relevant - what specific content,
entities, tags, keywords, or patterns in the article triggered the match. Reference the specific Tags/Keywords that matched.

{_ONE_ALERT_PER_EVENT}

Return a JSON array of all matching articles: [{{}}, {{}}, ...]
If no articles match, return an empty array: []"""

            user_prompt = f"Analyze these articles for the signal '{instruction['name']}':\n\n{articles_text}"

            try:
                # Use generate_response which returns content directly (not a dict)
                content = await run_in_threadpool(
                    ai_model.generate_response,
                    messages=[
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt}
                    ]
                )

                if content:
                    # Parse JSON response
                    import json
                    import re

                    json_match = re.search(r'\[[\s\S]*\]', content)
                    if json_match:
                        matches = json.loads(json_match.group())
                        try:
                            from app.services import signal_referee_shadow
                            signal_referee_shadow.schedule(instruction, batch_articles, matches, "scheduled")
                        except Exception as shadow_err:  # noqa: BLE001
                            logger.debug(f"referee shadow not scheduled: {shadow_err}")
                        for match in matches:
                            if isinstance(match, dict) and match.get('signal_detected'):
                                article_uri = norm_uri_lookup.get(
                                    _normalize_uri(match.get('article_uri')))
                                if not article_uri:
                                    logger.warning(
                                        f"{instruction['name']}: match URI not in candidate set, "
                                        f"skipping: {match.get('article_uri')}")
                                    continue
                                # Create alert in database
                                try:
                                    confidence = match.get('confidence', 0.5)
                                    threat_level = match.get('threat_level', 'medium')
                                    summary = match.get('summary', '')
                                    reasoning = match.get('reasoning', '')

                                    article = article_lookup.get(article_uri, {})
                                    # Referee decision (TYPESAFE_DECIDE_REFEREE): held alerts are
                                    # saved for the review list and left out of the email and
                                    # the alert count that decides whether an email goes at all.
                                    _held = False
                                    try:
                                        from app.services import signal_referee_shadow as _srs
                                        if _srs.decide_enabled():
                                            _held = await run_in_threadpool(_srs.hold, instruction, article, match)
                                    except Exception as hold_err:  # noqa: BLE001
                                        logger.warning(f"referee hold failed, alert goes out: {hold_err}")
                                        _held = False

                                    db.facade.save_signal_alert(
                                        article_uri=article_uri,
                                        instruction_id=instruction_id,
                                        instruction_name=instruction['name'],
                                        confidence=confidence,
                                        threat_level=threat_level,
                                        summary=summary,
                                        reasoning=reasoning,
                                        review_status='held' if _held else None,
                                    )
                                    if _held:
                                        continue
                                    alerts_created += 1

                                    # Track alert details for THIS instruction's notifications
                                    created_alert_details.append({
                                        'article_uri': article_uri,
                                        'instruction_id': instruction_id,
                                        'instruction_name': instruction['name'],
                                        'confidence': confidence,
                                        'summary': summary,
                                        'threat_level': threat_level,
                                        'reasoning': reasoning,
                                        'article_title': get_field(article, 'title', 'Unknown'),
                                        'article_source': get_field(article, 'news_source', 'Unknown'),
                                        'article_publication_date': get_field(article, 'publication_date', ''),
                                    })
                                except Exception as alert_error:
                                    logger.warning(f"Failed to create alert: {alert_error}")

            except Exception as batch_error:
                logger.error(f"Error processing batch for {instruction['name']}: {batch_error}")

        logger.info(f"Instruction {instruction['name']} completed: {alerts_created} alerts created from {len(articles)} articles")

        # Send notifications if configured and alerts were created
        email_sent = False
        bluesky_sent = False

        if alerts_created > 0:
            # Check alert threshold
            alert_threshold = config.get('alert_threshold', 1)
            meets_threshold = alerts_created >= alert_threshold

            # Use the alerts we tracked during processing (not from DB query)
            instruction_alerts = created_alert_details

            # Generate report if instruction has generate_report enabled
            report_content = None
            report_id = None
            if instruction.get('generate_report') and instruction_alerts:
                try:
                    report_prompt = instruction.get('report_prompt') or """
Analyze the following signal matches and create a brief intelligence summary.
State what happened and what changed, with counts; distinguish new developments from ongoing ones.
Format as a concise markdown report.
"""
                    report_prompt = _apply_recommendations_pref(report_prompt, config)
                    alerts_summary = "\n\n".join([
                        f"**Article:** {a['article_uri']}\n"
                        f"**Priority:** {a['threat_level']}\n"
                        f"**Confidence:** {a.get('confidence', 0.5)}\n"
                        f"**Summary:** {a['summary']}\n"
                        f"**Reasoning:** {a.get('reasoning', '')}"
                        for a in instruction_alerts[:10]
                    ])
                    full_prompt = f"""
{report_prompt}

## Signal: {instruction['name']}
{instruction.get('instruction', '')}

## Matched Articles ({len(instruction_alerts)} matches)
{alerts_summary}
"""
                    report_system_prompt = _SIGNAL_REPORT_SYSTEM_BASE + _org_persona_report_prefix(db)
                    report_messages = [
                        {"role": "system", "content": report_system_prompt},
                        {"role": "user", "content": full_prompt}
                    ]
                    report_content = await _generate_report_with_retry(
                        ai_model, report_messages, label=instruction['name'])

                    if report_content:
                        from datetime import datetime as dt_now
                        report_name = f"Signal Report - {instruction['name']} - {dt_now.now().strftime('%Y-%m-%d %H:%M')}"
                        report_id = db.facade.create_saved_signal_report(
                            instruction_id=instruction_id,
                            instruction_name=instruction['name'],
                            name=report_name,
                            topic=topic,
                            description=f"Auto-generated report from {len(instruction_alerts)} signal matches",
                            report_prompt=report_prompt,
                            report_content=report_content,
                            alerts_data=instruction_alerts,
                            article_uris=[a['article_uri'] for a in instruction_alerts],
                            articles_used=len(instruction_alerts),
                            config={'days_back': days_back, 'model_requested': model},
                            # Record the model that actually ran, not the alias asked for:
                            # most names resolve to a different vendor entirely, and a
                            # provenance record naming a model that never ran is false.
                            model_used=resolve_model_identity(model)
                        )
                        logger.info(f"Generated signal report ID: {report_id} for {instruction['name']}")
                    else:
                        # Guard: the LLM report came back empty on every attempt.
                        # Never ship a customer alert with no analysis — fall back
                        # to a deterministic roll-up (not saved as a report, so it
                        # is not mistaken for the AI analyst output).
                        report_content = _build_fallback_report(instruction['name'], instruction_alerts)
                        logger.warning(f"Report generation returned empty after retries for "
                                       f"{instruction['name']}; using deterministic fallback summary")
                except Exception as report_error:
                    logger.error(f"Error generating report for {instruction['name']}: {report_error}")
                    # Even on an unexpected error, still give the email an analysis section.
                    report_content = _build_fallback_report(instruction['name'], instruction_alerts)

            # Send Email if configured
            if config.get('send_email') and instruction_alerts and meets_threshold:
                try:
                    from app.services.email_service import get_email_service

                    email_service = get_email_service()
                    if email_service.is_available():
                        recipient = config.get('email_recipient')
                        # Fallback to default observer email from env if not configured
                        if not recipient:
                            recipient = os.environ.get('DEFAULT_OBSERVER_EMAIL')
                            if recipient:
                                logger.info(f"Using DEFAULT_OBSERVER_EMAIL fallback for {instruction['name']}")
                        if recipient:
                            success = email_service.send_signal_alert_email(
                                to_address=recipient,
                                instruction_name=instruction['name'],
                                matches=instruction_alerts,
                                topic=topic,
                                report_content=report_content,
                                podcast_url=None,
                                report_id=report_id,
                                **_report_email_extras(report_id, instruction['name'],
                                                       report_content, config)
                            )
                            if success:
                                email_sent = True
                                logger.info(f"Email sent to {recipient} for {instruction['name']} ({alerts_created} alerts)")
                        else:
                            logger.warning(f"No email recipient configured for {instruction['name']} (set email_recipient in config or DEFAULT_OBSERVER_EMAIL env var)")
                except Exception as email_error:
                    logger.error(f"Error sending email for {instruction['name']}: {email_error}")

            # Send Bluesky DM if configured
            if config.get('bluesky_dm') and instruction_alerts and meets_threshold:
                try:
                    from app.services.bluesky_notification_service import get_bluesky_notification_service

                    bluesky_service = get_bluesky_notification_service()
                    if bluesky_service.is_available():
                        recipient = config.get('bluesky_recipient')
                        if recipient:
                            success = bluesky_service.send_signal_alert_dm(
                                recipient_handle=recipient,
                                instruction_name=instruction['name'],
                                matches=instruction_alerts,
                                topic=topic
                            )
                            if success:
                                bluesky_sent = True
                                logger.info(f"Bluesky DM sent to {recipient} for {instruction['name']}")
                except Exception as bluesky_error:
                    logger.error(f"Error sending Bluesky DM for {instruction['name']}: {bluesky_error}")

        return {
            "success": True,
            "alerts_created": alerts_created,
            "articles_analyzed": len(articles),
            "email_sent": email_sent,
            "bluesky_sent": bluesky_sent
        }

    except Exception as e:
        logger.error(f"Error in _run_signal_instruction_internal: {e}", exc_info=True)
        return {"success": False, "alerts_created": 0, "error": str(e)}


@router.get("/signal-alerts")
async def get_signal_alerts(
    topic: Optional[str] = Query(None, description="Filter by topic"),
    instruction_id: Optional[int] = Query(None, description="Filter by instruction ID"),
    acknowledged: Optional[str] = Query(None, description="Filter by acknowledgment status (true/false/null)"),
    limit: int = Query(100, ge=1, le=10000, description="Maximum alerts to return"),
    review_status: Optional[str] = Query(None, description="'held' = alerts the referee kept out of the email; 'sent' = the rest; omit for all"),
    session=Depends(verify_session_optional),
):
    """Get signal alerts for the dashboard."""
    logger = logging.getLogger(__name__)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        logger.info(f"Signal alerts request - topic: {topic}, instruction_id: {instruction_id}, acknowledged: {acknowledged}, limit: {limit}")
        
        # Convert string boolean to actual boolean
        acknowledged_bool = None
        if acknowledged is not None:
            if acknowledged.lower() == 'true':
                acknowledged_bool = True
            elif acknowledged.lower() == 'false':
                acknowledged_bool = False
            else:
                logger.warning(f"Invalid acknowledged value: {acknowledged}")
        
        logger.info(f"Converted acknowledged_bool: {acknowledged_bool}")

        alerts = db.facade.get_signal_alerts(
            topic=topic,
            instruction_id=instruction_id,
            acknowledged=acknowledged_bool,
            limit=limit,
            review_status=review_status if review_status in ('held', 'sent') else None,
        )
        
        return {
            "success": True,
            "alerts": alerts,
            "total": len(alerts)
        }
        
    except Exception as exc:
        logger.error("Error getting signal alerts: %s", exc)
        raise HTTPException(status_code=500, detail="Signal alerts retrieval error")

@router.post("/acknowledge-alert/{alert_id}")
async def acknowledge_alert(
    alert_id: int,
    session=Depends(verify_session),
):
    """Acknowledge a signal alert."""
    logger = logging.getLogger(__name__)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        success = db.facade.acknowledge_signal_alert(alert_id)
        
        if success:
            return {"success": True, "message": "Alert acknowledged successfully"}
        else:
            raise HTTPException(status_code=404, detail="Alert not found")
            
    except HTTPException:
        # Re-raise HTTPExceptions (like 404) without wrapping them
        raise
    except Exception as exc:
        logger.error("Error acknowledging alert: %s", exc)
        raise HTTPException(status_code=500, detail="Alert acknowledgment error")

# ------------------------------------------------------------------
# Signal Reports endpoints
# ------------------------------------------------------------------

@router.get("/signal-reports")
async def get_signal_reports(
    topic: Optional[str] = Query(None, description="Filter by topic"),
    instruction_id: Optional[int] = Query(None, description="Filter by instruction ID"),
    limit: int = Query(100, ge=1, le=500, description="Maximum reports to return"),
    session=Depends(verify_session_optional),
):
    """Get saved signal reports."""
    logger = logging.getLogger(__name__)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        reports = db.facade.get_saved_signal_reports(
            topic=topic,
            instruction_id=instruction_id,
            limit=limit
        )

        return {
            "success": True,
            "reports": reports,
            "total": len(reports)
        }

    except Exception as exc:
        logger.error("Error getting signal reports: %s", exc)
        raise HTTPException(status_code=500, detail="Signal reports retrieval error")


@router.get("/signal-reports/{report_id}")
async def get_signal_report_by_id(
    report_id: int,
    session=Depends(verify_session_optional),
):
    """Get a specific signal report by ID."""
    logger = logging.getLogger(__name__)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        report = db.facade.get_saved_signal_report_by_id(report_id)

        if report:
            return {"success": True, "report": report}
        else:
            raise HTTPException(status_code=404, detail="Report not found")

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error getting signal report: %s", exc)
        raise HTTPException(status_code=500, detail="Signal report retrieval error")


@router.delete("/signal-reports/{report_id}")
async def delete_signal_report(
    report_id: int,
    session=Depends(verify_session),
):
    """Delete a signal report."""
    logger = logging.getLogger(__name__)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        success = db.facade.delete_saved_signal_report(report_id)

        if success:
            return {"success": True, "message": "Report deleted successfully"}
        else:
            raise HTTPException(status_code=404, detail="Report not found")

    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Error deleting signal report: %s", exc)
        raise HTTPException(status_code=500, detail="Signal report deletion error")


@router.get("/signal-reports-count")
async def get_signal_reports_count(
    topic: Optional[str] = Query(None, description="Filter by topic"),
    session=Depends(verify_session_optional),
):
    """Get count of signal reports."""
    logger = logging.getLogger(__name__)
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        count = db.facade.get_signal_report_count(topic=topic)

        return {"success": True, "count": count}

    except Exception as exc:
        logger.error("Error getting signal report count: %s", exc)
        raise HTTPException(status_code=500, detail="Signal report count error")


# ------------------------------------------------------------------
# Analysis cache endpoints
# ------------------------------------------------------------------


@router.get("/analysis-cache/{article_uri:path}")
async def get_analysis_cache(
    article_uri: str,
    analysis_type: str = Query(..., description="Type of analysis (summary, themes, etc.)"),
    model: str = Query(None, description="Specific model used"),
    session=Depends(verify_session_optional),
):
    """Get cached analysis for an article."""
    try:
        from app.database import get_database_instance
        db = get_database_instance()
        
        cached = db.get_article_analysis_cache(
            article_uri=urllib.parse.unquote(article_uri),
            analysis_type=analysis_type,
            model_used=model
        )
        
        if cached:
            return {
                "cached": True,
                "content": cached["content"],
                "model_used": cached["model_used"],
                "generated_at": cached["generated_at"],
                "metadata": cached.get("metadata", {})
            }
        else:
            return {"cached": False}
            
    except Exception as exc:
        logger.error("Error getting analysis cache: %s", exc)
        raise HTTPException(status_code=500, detail="Cache retrieval error")


# Alternate endpoint using query parameter for article_uri to avoid any URL path matching issues
@router.get("/analysis-cache")
async def get_analysis_cache_qp(
    article_uri: str = Query(..., description="Full article URI"),
    analysis_type: str = Query(..., description="Type of analysis (summary, themes, etc.)"),
    model: str = Query(None, description="Specific model used"),
    session=Depends(verify_session_optional),
):
    """Get cached analysis for an article (article_uri as query param)."""
    try:
        from app.database import get_database_instance
        db = get_database_instance()

        # Decode the URI to match what's stored in the database
        decoded_uri = urllib.parse.unquote(article_uri)
        
        # Debug logging to help troubleshoot cache issues
        logger.info(f"Cache lookup - Original URI: {article_uri}")
        logger.info(f"Cache lookup - Decoded URI: {decoded_uri}")
        logger.info(f"Cache lookup - Analysis type: {analysis_type}, Model: {model}")

        cached = db.get_article_analysis_cache(
            article_uri=decoded_uri,  # Use decoded URI to match database storage
            analysis_type=analysis_type,
            model_used=model,
        )
        
        if cached:
            logger.info(f"Cache HIT for {decoded_uri}")
            return {
                "cached": True,
                "content": cached["content"],
                "model_used": cached["model_used"],
                "generated_at": cached["generated_at"],
                "metadata": cached.get("metadata", {}),
            }
        else:
            logger.info(f"Cache MISS for {decoded_uri}")
            
        return {"cached": False}
    except Exception as exc:
        logger.error("Error getting analysis cache (qp): %s", exc)
        raise HTTPException(status_code=500, detail="Cache retrieval error")


class _SaveAnalysisCacheRequest(BaseModel):
    """Payload for saving analysis cache."""
    
    article_uri: str = Field(..., description="Article URI")
    analysis_type: str = Field(..., description="Type of analysis")
    content: str = Field(..., description="Analysis content")
    model_name: str = Field(..., description="Model used for analysis")
    metadata: dict = Field(default_factory=dict, description="Additional metadata")


@router.post("/save-analysis-cache")
async def save_analysis_cache(
    req: _SaveAnalysisCacheRequest,
    session=Depends(verify_session_optional),
):
    """Save analysis result to database cache."""
    try:
        from app.database import get_database_instance
        db = get_database_instance()
        
        # Debug logging to help troubleshoot cache saves
        logger.info(f"Cache save - URI: {req.article_uri}")
        logger.info(f"Cache save - Analysis type: {req.analysis_type}, Model: {req.model_name}")
        logger.info(f"Cache save - Content length: {len(req.content)} chars")
        
        success = db.save_article_analysis_cache(
            article_uri=req.article_uri,
            analysis_type=req.analysis_type,
            content=req.content,
            model_used=req.model_name,
            metadata=req.metadata
        )
        
        if success:
            logger.info(f"Cache SAVE SUCCESS for {req.article_uri}")
            return {"success": True, "message": "Analysis cached successfully"}
        else:
            logger.warning(f"Cache SAVE FAILED for {req.article_uri}")
            raise HTTPException(status_code=500, detail="Failed to cache analysis")
            
    except Exception as exc:
        logger.error("Error saving analysis cache: %s", exc)
        raise HTTPException(status_code=500, detail="Cache save error")

# ------------------------------------------------------------------
# Article deep-dive endpoint – uses deepdiveprompt.md template
# ------------------------------------------------------------------


class _ArticleDeepDiveRequest(BaseModel):
    """Payload for /article-deep-dive."""

    ids: list[str] = Field(..., description="Single article ID (URI)")
    model: str | None = Field(None, description="LLM name (optional)")


@router.post("/article-deep-dive")
async def article_deep_dive(
    req: _ArticleDeepDiveRequest,
    session=Depends(verify_session),
):
    """Produce a deep-dive analysis for a single article using the template in deepdiveprompt.md."""

    import litellm
    logger = logging.getLogger(__name__)

    if len(req.ids) != 1:
        raise HTTPException(status_code=400, detail="Provide exactly one id for deep-dive analysis")

    # Load template content
    try:
        template_path = (Path(__file__).parent.parent.parent / "data" / "prompts" / "deepdiveprompt.md").resolve()
        with open(template_path, "r", encoding="utf-8") as f:
            template_text = f.read()
    except Exception as exc:
        logger.warning("Failed to load deepdiveprompt.md, using fallback instructions: %s", exc)
        template_text = (
            "Use the provided structure to produce a comprehensive deep-dive with sections for definition/context,"
            " multi-dimensional analysis (4-5 dimensions), strategic summary, consensus vs narrative comparison,"
            " strategic/sentiment breakdown, notable examples, conclusion, and final thoughts. Limit 900–1200 words."
        )

    # Fetch document + metadata for the article using pgvector
    try:
        res = get_by_ids(ids=req.ids[:1], include=["metadatas", "documents"])
    except Exception as exc:
        logger.error("pgvector get failed for article-deep-dive: %s", exc)
        raise HTTPException(status_code=500, detail="Vector store error")

    metas: list[dict] = res.get("metadatas", [])
    docs: list[str] = res.get("documents", [])
    if not metas or not docs:
        raise HTTPException(status_code=404, detail="No document found for the given id")

    meta = metas[0]
    doc = docs[0] or ""

    # Construct context
    title = meta.get("title") or "Untitled"
    source = meta.get("news_source") or "Unknown"
    date = meta.get("publication_date") or ""
    url = meta.get("uri") or ""
    category = meta.get("category") or ""
    sentiment = meta.get("sentiment") or ""
    context_header = [
        f"Title: {title}",
        f"Source: {source}",
    ]
    if date:
        context_header.append(f"Date: {date}")
    if url:
        context_header.append(f"URL: {url}")
    if category:
        context_header.append(f"Category: {category}")
    if sentiment:
        context_header.append(f"Sentiment: {sentiment}")

    # Truncate long documents conservatively
    def _truncate(text: str, max_chars: int = 20000) -> str:
        text = str(text or "")
        return text if len(text) <= max_chars else text[:max_chars]

    article_block = "\n".join(context_header) + "\n\n" + _truncate(doc)

    model_name = req.model or "bedrock-kimi-k2-5"
    system_msg = (
        "You are Auspex – an expert strategic analyst. Follow the provided template strictly;"
        " ground every point in the article content. Do not invent data."
    )
    user_msg = (
        "Deep-Dive Template Follows (use its structure and headings), then the Article Content:\n\n"
        "=== TEMPLATE START ===\n" + template_text + "\n=== TEMPLATE END ===\n\n"
        "=== ARTICLE START ===\n" + article_block + "\n=== ARTICLE END ===\n\n"
        "Write a 900–1200 word deep-dive tailored to this single article."
    )

    try:
        from datetime import datetime
        generated_at = datetime.utcnow().isoformat() + "Z"
        
        resp = await litellm.acompletion(
            **resolve_litellm_call_params(model_name),
            messages=[
                {"role": "system", "content": system_msg},
                {"role": "user", "content": user_msg},
            ],
            temperature=0.2,
            max_tokens=2500,
        )
        content = resp.choices[0].message.content
        logger.info("Article deep-dive generated successfully with model: %s", model_name)
        return {"response": content, "generated_at": generated_at}
    except HTTPException:
        # Re-raise HTTPExceptions (like 404) without wrapping them
        raise
    except Exception as exc:
        logger.error("LLM article-deep-dive failed with model %s: %s", model_name, exc)
        raise HTTPException(status_code=500, detail=f"LLM error with model {model_name}: {str(exc)}")

# ------------------------------------------------------------------
# Endpoint for retrieving fun news facts
# ------------------------------------------------------------------

# Determine the absolute path to the config directory
_CONFIG_DIR = Path(__file__).parent.parent / "config"
_NEWS_FACTS_FILE = _CONFIG_DIR / "news_facts.json"


@router.get("/news-facts")
async def get_news_facts(session=Depends(verify_session)):
    """Return a list of interesting facts about news and journalism."""
    logger = logging.getLogger(__name__)
    try:
        logger.info(f"Attempting to read news facts from: {_NEWS_FACTS_FILE}")
        if not _NEWS_FACTS_FILE.is_file():
            logger.error(
                f"News facts file not found at path: {_NEWS_FACTS_FILE}"
            )
            raise FileNotFoundError(
                f"Facts file not found at {_NEWS_FACTS_FILE}"
            )
        with open(_NEWS_FACTS_FILE, "r", encoding="utf-8") as f:
            logger.info("News facts file opened successfully.")
            data = json.load(f)
            logger.info("News facts JSON parsed successfully.")
        if "facts" not in data or not isinstance(data["facts"], list):
            logger.error(
                "Invalid format in news_facts.json: "
                "'facts' key missing or not a list."
            )
            raise ValueError(
                "Invalid format: 'facts' key missing or not a list."
            )
        return data  # Return the whole structure {"facts": [...]}
    except FileNotFoundError as exc:
        logger.error("News facts file error: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="News facts configuration file not found."
        )
    except json.JSONDecodeError as exc:
        logger.error("News facts JSON decode error: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="Error reading news facts configuration."
        )
    except ValueError as exc:
        logger.error("News facts file format error: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="Invalid format in news facts file."
        )
    except Exception as exc:
        logger.error("Failed to get news facts: %s", exc)
        raise HTTPException(
            status_code=500,
            detail="An unexpected error occurred retrieving news facts."
        )

@router.get("/api/news-facts")
async def get_news_facts_endpoint(session=Depends(verify_session)):
    """Return facts about news data from the facts JSON file."""
    try:
        facts_path = os.path.join("app", "config", "news_facts.json")
        if not os.path.exists(facts_path):
            return {"facts": ["News facts file not found."]}
        
        with open(facts_path, "r") as f:
            facts_data = json.load(f)
        
        return {"facts": facts_data.get("facts", [])}
    except Exception as e:
        logging.getLogger(__name__).error(
            "Error loading news facts: %s", str(e)
        )
        return {
            "facts": ["Did you know? There was an error loading news facts."]
        }

@router.delete("/vector-delete/{article_id}")
async def delete_article_from_vector(
    article_id: str,
    session=Depends(verify_session),
):
    """Delete an article's embedding from the vector database.

    This removes the embedding from the article but does not delete the article
    itself from the database. Use this when you want to remove articles from
    vector search results while keeping them in the main database.
    """
    logger = logging.getLogger(__name__)

    # Decode the article_id in case it's URL encoded
    try:
        decoded_id = urllib.parse.unquote(article_id)
        logger.info(f"Delete request - Original: {article_id}")
        logger.info(f"Delete request - Decoded: {decoded_id}")
    except Exception as e:
        logger.warning(f"Could not decode article_id: {e}")
        decoded_id = article_id

    try:
        # Try both the original and decoded versions
        article_ids_to_try = [decoded_id, article_id] if article_id != decoded_id else [article_id]
        found_id = None

        # Try direct ID lookup first using pgvector
        for try_id in article_ids_to_try:
            try:
                logger.info(f"Checking if article exists with ID: {try_id}")
                result = get_by_ids(ids=[try_id], include=["metadatas"])
                if result.get("ids") and try_id in result["ids"]:
                    found_id = try_id
                    logger.info(f"Found article with direct ID lookup: {found_id}")
                    break
                else:
                    logger.info(f"Article not found with ID: {try_id}")
            except Exception as e:
                logger.warning(f"Error checking article with ID '{try_id}': {e}")
                continue

        # If direct lookup failed, try searching by metadata
        if not found_id:
            logger.info("Direct ID lookup failed, trying metadata search")
            try:
                if "://" in decoded_id:
                    # Get articles with embeddings to search through
                    vectors, metadatas, ids = get_vectors_by_metadata(limit=1000)

                    logger.info(f"Searching through {len(ids)} articles for match")

                    for stored_id, metadata in zip(ids, metadatas):
                        # Check if the stored ID matches our target
                        if stored_id == decoded_id or stored_id == article_id:
                            found_id = stored_id
                            logger.info(f"Found exact match: {found_id}")
                            break

                        # Check for partial URL matches
                        if (decoded_id in stored_id or stored_id in decoded_id):
                            found_id = stored_id
                            logger.info(f"Found by partial match: {found_id}")
                            break

            except Exception as search_e:
                logger.warning(f"Error during metadata search: {search_e}")

        if not found_id:
            total_count = count_embeddings()
            logger.info(f"Total articles with embeddings: {total_count}")

            raise HTTPException(
                status_code=404,
                detail=(
                    f"Article not found in vector database. "
                    f"Searched for: {article_ids_to_try}. "
                    f"Try running a vector reindex to sync the databases."
                )
            )

        # Delete the embedding from the article
        try:
            affected = delete_embeddings([found_id])
            if affected > 0:
                logger.info(f"Successfully deleted embedding for article '{found_id}'")
                return {
                    "success": True,
                    "message": "Article embedding deleted from vector database",
                    "deleted_id": found_id,
                    "original_id": article_id,
                    "search_method": "direct" if found_id in article_ids_to_try else "metadata_search"
                }
            else:
                raise HTTPException(
                    status_code=500,
                    detail="Delete operation returned 0 affected rows"
                )

        except HTTPException:
            raise
        except Exception as e:
            logger.error("Error deleting embedding: %s", e)
            raise HTTPException(
                status_code=500,
                detail=f"Failed to delete embedding: {str(e)}"
            )

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Unexpected error in delete_article_from_vector: %s", e)
        raise HTTPException(
            status_code=500,
            detail="Internal server error while deleting article"
        )


@router.get("/vector-debug")
async def vector_debug_info(
    session=Depends(verify_session),
):
    """Debug endpoint to check what articles exist in the vector database."""
    logger = logging.getLogger(__name__)

    try:
        # Get articles with embeddings using pgvector
        vectors, metadatas, ids = get_vectors_by_metadata(limit=100)

        # Count total articles with embeddings
        total_count = count_embeddings()

        # Group by domain
        domain_counts = {}
        for article_id in ids:
            if "://" in article_id:
                domain = article_id.split("://")[1].split("/")[0]
                domain_counts[domain] = domain_counts.get(domain, 0) + 1

        return {
            "total_articles": total_count,
            "sample_articles": [
                {
                    "id": ids[i] if i < len(ids) else None,
                    "title": metadatas[i].get("title") if i < len(metadatas) else None,
                    "domain": ids[i].split("://")[1].split("/")[0] if i < len(ids) and "://" in ids[i] else "unknown"
                }
                for i in range(min(10, len(ids)))
            ],
            "domain_counts": domain_counts,
            "message": f"Showing first 10 of {len(ids)} articles retrieved (total: {total_count})"
        }

    except Exception as e:
        logger.error("Error in vector debug: %s", e)
        return {
            "error": str(e),
            "message": "Could not retrieve vector database information"
        }


# ===== Incident Configuration Management =====

class IncidentConfigRequest(BaseModel):
    """Request model for incident tracking configuration."""
    systemPrompt: str = Field(..., description="System prompt template")
    userPrompt: str = Field(..., description="User prompt template")
    baseOntology: str = Field(..., description="Base ontology definition")
    domainKey: Optional[str] = Field("", description="Domain key for specialized overlays")
    domainOverlay: Optional[str] = Field("", description="Domain-specific overlay rules")
    ontologyExamples: str = Field(..., description="Classification examples")
    analysisInstructions: str = Field(..., description="Analysis guidance")
    qualityGuidelines: str = Field(..., description="Quality control guidelines")
    outputFormat: str = Field(..., description="Output format requirements")
    profileContextTemplate: str = Field(..., description="Organizational profile context template")
    enableProfileIntegration: bool = Field(True, description="Enable organizational profile integration")


@router.get("/incident-config")
async def get_incident_configuration(session=Depends(verify_session_optional)):
    """Get current incident tracking configuration."""
    try:
        from app.database import get_database_instance
        db = get_database_instance()
        
        # Try to get user-specific configuration from database
        # For now, we'll return a default structure that matches the frontend expectations
        # In a full implementation, this would query a configurations table
        
        return {
            "success": True,
            "config": {
                # Return empty config to let frontend use localStorage/defaults
            }
        }
        
    except Exception as e:
        logger.error(f"Error retrieving incident configuration: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to retrieve configuration: {str(e)}")


@router.post("/incident-config")
async def save_incident_configuration(
    config: IncidentConfigRequest,
    session=Depends(verify_session_optional)
):
    """Save incident tracking configuration."""
    try:
        from app.database import get_database_instance
        db = get_database_instance()
        
        # For now, we'll just validate the configuration and return success
        # In a full implementation, this would save to a configurations table
        
        # Validate required fields
        if not config.systemPrompt or not config.userPrompt:
            raise HTTPException(status_code=400, detail="System prompt and user prompt are required")
        
        if not config.baseOntology:
            raise HTTPException(status_code=400, detail="Base ontology is required")
        
        # Validate placeholders in system prompt
        required_placeholders = ['{topic}', '{ontology_text}']
        if config.enableProfileIntegration:
            required_placeholders.append('{profile_context}')
        
        missing_placeholders = []
        for placeholder in required_placeholders:
            if placeholder not in config.systemPrompt:
                missing_placeholders.append(placeholder)
        
        if missing_placeholders:
            raise HTTPException(
                status_code=400, 
                detail=f"System prompt missing required placeholders: {', '.join(missing_placeholders)}"
            )
        
        # Validate user prompt placeholders
        user_required = ['{topic}', '{articles_text}']
        missing_user = []
        for placeholder in user_required:
            if placeholder not in config.userPrompt:
                missing_user.append(placeholder)
        
        if missing_user:
            raise HTTPException(
                status_code=400,
                detail=f"User prompt missing required placeholders: {', '.join(missing_user)}"
            )
        
        # TODO: Save to database
        # For now, we rely on localStorage in the frontend
        
        return {
            "success": True,
            "message": "Incident configuration saved successfully"
        }
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error saving incident configuration: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to save configuration: {str(e)}")


@router.post("/incident-config/validate")
async def validate_incident_configuration(
    config: IncidentConfigRequest,
    session=Depends(verify_session_optional)
):
    """Validate incident tracking configuration."""
    try:
        validation_issues = []
        
        # Check system prompt
        if not config.systemPrompt:
            validation_issues.append("System prompt is required")
        else:
            required_system_placeholders = ['{topic}', '{ontology_text}']
            if config.enableProfileIntegration:
                required_system_placeholders.append('{profile_context}')
            
            for placeholder in required_system_placeholders:
                if placeholder not in config.systemPrompt:
                    validation_issues.append(f"System prompt missing {placeholder} placeholder")
            
            if 'json' not in config.systemPrompt.lower():
                validation_issues.append("System prompt should specify JSON output format")
        
        # Check user prompt
        if not config.userPrompt:
            validation_issues.append("User prompt is required")
        else:
            required_user_placeholders = ['{topic}', '{articles_text}']
            for placeholder in required_user_placeholders:
                if placeholder not in config.userPrompt:
                    validation_issues.append(f"User prompt missing {placeholder} placeholder")
        
        # Check base ontology
        if not config.baseOntology:
            validation_issues.append("Base ontology is required")
        else:
            required_types = ['incident', 'event', 'entity']
            for type_name in required_types:
                if type_name.lower() not in config.baseOntology.lower():
                    validation_issues.append(f"Base ontology missing '{type_name}' type definition")
        
        # Check ontology examples format
        if config.ontologyExamples:
            try:
                lines = config.ontologyExamples.split('\n')
                for line in lines:
                    line = line.strip()
                    if line.startswith('{') and line.endswith('}'):
                        json.loads(line)
            except json.JSONDecodeError:
                validation_issues.append("Invalid JSON format in ontology examples")
        
        # Check profile context template if enabled
        if config.enableProfileIntegration and config.profileContextTemplate:
            profile_placeholders = [
                '{profile_name}', '{industry}', '{organization_type}', 
                '{key_concerns}', '{strategic_priorities}'
            ]
            missing_profile = []
            for placeholder in profile_placeholders:
                if placeholder not in config.profileContextTemplate:
                    missing_profile.append(placeholder)
            
            if missing_profile:
                validation_issues.append(f"Profile context template missing recommended placeholders: {', '.join(missing_profile[:3])}...")
        
        return {
            "valid": len(validation_issues) == 0,
            "issues": validation_issues,
            "message": "Configuration is valid" if len(validation_issues) == 0 else f"Found {len(validation_issues)} validation issues"
        }
        
    except Exception as e:
        logger.error(f"Error validating incident configuration: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Failed to validate configuration: {str(e)}")


@router.get("/incident-config/defaults")
async def get_incident_configuration_defaults(session=Depends(verify_session_optional)):
    """Get default incident tracking configuration templates."""
    
    default_system_prompt = """You are a threat intelligence analyst tracking incidents, entities, and events in {topic}.

IMPORTANT: Assess credibility and plausibility. Treat extraordinary, self-reported breakthroughs with skepticism.
Use factual_reporting, MBFC credibility, and bias indicators. Down-rank or flag items from low/mixed credibility or fringe bias sources.

{profile_context}

{ontology_text}

Required fields for each item:
- name
- type: incident | entity | event
- subtype: from the allowed list for the chosen type
- description
- article_uris
- timeline: {"event_date": "<when it happened as the articles state it, ISO date, or null when they do not say>", "published": "<earliest Published date among the cited articles>"}
- significance: low | medium | high (reduce if credibility concerns exist)
- investigation_leads
- related_entities: only names that appear in the cited articles; never add the organization this analysis is for, or its competitors, to an item that does not mention them
- plausibility: likely | questionable | implausible
- source_quality: high | mixed | low
- misinfo_flags: [] e.g., "extraordinary_claim", "no_independent_verification", "low_factuality_source", "fringe_bias"
- credibility_summary: 1-2 sentence rationale

Devil's Advocate Smell Test:
- Add a "devils_advocate" field with brief caution if the claim appears hyperbolic or extraordinary relative to typical evidence.
- Use label "Hyperbolic Claim" when applicable.

Output a pure JSON array only."""

    default_user_prompt = """Analyze these {topic} articles for threat hunting incidents, entities, and events:

{articles_text}"""

    default_base_ontology = """ONTOLOGY — Types and Subtypes
Valid types: incident | event | entity

Definitions:
- incident: Discrete occurrence with material operational/strategic/risk impact that may warrant response, remediation, or escalation.
- event: Noteworthy occurrence (signals, milestones, announcements) that informs context or trends but is not itself a disruptive incident.
- entity: Organization, person, product, venue, dataset (things we track, not occurrences).

Recommended subtypes:
- incident: regulatory_action, compliance_breach, data_security, legal_ip, mna, layoffs, funding_cut, rd_spend_change, governance_change
- event: product_launch, feature_update, partnership_mou, funding_round, hiring, award, conference_announcement, roadmap_teaser, benchmark_result
- entity: company, person, product, dataset, venue, regulator

Assignment rules:
- Prefer 'incident' only when direct impact or required action is likely within the analysis window.
- Prefer 'event' for announcements and market signals absent direct disruptions or obligations.
- Always include a 'subtype' from the lists above."""

    default_profile_context_template = """ORGANIZATIONAL CONTEXT:
Organization: {profile_name} ({organization_type} in {industry})
Region: {region}
Risk Tolerance: {risk_tolerance} | Innovation Appetite: {innovation_appetite}
Decision Making: {decision_making_style}

Key Concerns: {key_concerns}
Strategic Priorities: {strategic_priorities}
Key Stakeholders: {stakeholder_focus}
Competitive Landscape: {competitive_landscape}
Regulatory Environment: {regulatory_environment}

Custom Context: {custom_context}

ANALYSIS INSTRUCTIONS:
- Prioritize incidents and events that align with the organization's key concerns and strategic priorities
- Assess significance based on the organization's risk tolerance and decision-making style  
- Consider impact on key stakeholders and competitive positioning
- Account for relevant regulatory and compliance implications
- Tailor investigation leads to organizational context and priorities"""

    return {
        "success": True,
        "defaults": {
            "systemPrompt": default_system_prompt,
            "userPrompt": default_user_prompt,
            "baseOntology": default_base_ontology,
            "domainKey": "",
            "domainOverlay": "",
            "ontologyExamples": """Labeling examples (JSON objects):
{"name": "Patent infringement suit filed against AlphaBio", "type": "incident", "subtype": "legal_ip"}
{"name": "Competitor releases LLM-based summarizer", "type": "event", "subtype": "product_launch"}
{"name": "AlphaBio", "type": "entity", "subtype": "company"}""",
            "analysisInstructions": """Focus on extracting actionable intelligence from news articles. Prioritize:

1. Material business impacts and strategic changes
2. Regulatory actions and compliance issues
3. Security incidents and data breaches
4. Significant funding, M&A, or operational changes
5. Technology launches and competitive developments

Avoid over-classifying routine announcements as incidents unless they have clear material impact.""",
            "qualityGuidelines": """Credibility Assessment:
- High credibility: Major news outlets, verified sources, multiple independent confirmations
- Mixed credibility: Single source reporting, unverified claims, industry blogs
- Low credibility: Social media rumors, fringe sources, extraordinary claims without evidence

Extraordinary Claims Protocol:
- Flag claims that seem too good to be true or represent major breakthroughs
- Require independent verification for significant technical achievements
- Down-rank significance for self-reported successes without third-party validation""",
            "outputFormat": """Output must be a valid JSON array with each incident object containing all required fields.
Ensure proper JSON escaping of quotes and special characters.
Do not include any explanatory text outside the JSON array.""",
            "profileContextTemplate": default_profile_context_template,
            "enableProfileIntegration": True
        }
        }


# ---------------------------------------------------------------------------
# Analyze Article for Incident - Single article analysis for incident promotion
# ---------------------------------------------------------------------------

class _AnalyzeArticleForIncidentRequest(BaseModel):
    """Request model for analyzing a single article for incident creation."""
    article_uri: str = Field(..., description="URI of the article to analyze")
    topic: Optional[str] = Field(None, description="Topic context for analysis")
    profile_id: Optional[int] = Field(None, description="Organizational profile ID for context")
    model: Optional[str] = Field(None, description="Model to use for analysis (uses first available if not specified)")


@router.post("/analyze-article-for-incident")
async def analyze_article_for_incident(
    req: _AnalyzeArticleForIncidentRequest,
    session=Depends(verify_session),
):
    """Analyze a single article to suggest incident classification for promotion.

    Returns AI-suggested incident data that can be edited before saving.
    """
    try:
        from app.database import get_database_instance
        from app.database_query_facade import DatabaseQueryFacade

        db = get_database_instance()
        facade = DatabaseQueryFacade(db, logger)

        # Fetch the article by URI
        article = facade.get_article_by_uri(req.article_uri)

        if not article:
            raise HTTPException(status_code=404, detail="Article not found")

        # Convert to dict for easier handling
        article_dict = dict(article)

        # Build article metadata for response
        article_metadata = {
            "uri": article_dict.get("uri"),
            "title": article_dict.get("title"),
            "summary": article_dict.get("summary"),
            "source": article_dict.get("news_source"),
            "publication_date": str(article_dict.get("publication_date")) if article_dict.get("publication_date") else None,
            "category": article_dict.get("category"),
            "sentiment": article_dict.get("sentiment"),
            "topic": article_dict.get("topic") or req.topic,
            "bias": article_dict.get("bias"),
            "factual_reporting": article_dict.get("factual_reporting"),
            "mbfc_credibility_rating": article_dict.get("mbfc_credibility_rating"),
        }

        # Prepare article text for LLM analysis
        def _norm(value):
            return (value or '').strip() if isinstance(value, str) else (value or '')

        article_text = (
            f"Article:\n"
            f"Title: {article_dict.get('title')}\n"
            f"Source: {article_dict.get('news_source')}\n"
            f"Date: {article_dict.get('publication_date')}\n"
            f"Category: {article_dict.get('category')} | Sentiment: {article_dict.get('sentiment')}\n"
            f"Credibility: factual_reporting={_norm(article_dict.get('factual_reporting')) or 'unknown'}, "
            f"mbfc={_norm(article_dict.get('mbfc_credibility_rating')) or 'unknown'}, bias={_norm(article_dict.get('bias')) or 'unknown'}\n"
            f"Summary: {article_dict.get('summary')}\n"
            f"URI: {article_dict.get('uri')}"
        )

        # Get organizational profile context if provided
        profile_context = ""
        if req.profile_id:
            try:
                profile_row = facade.get_organisational_profile(req.profile_id)
                if profile_row:
                    profile = {
                        'name': profile_row['name'],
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
                        'custom_context': profile_row['custom_context']
                    }

                    key_concerns = ', '.join(profile['key_concerns']) if profile['key_concerns'] else 'General business concerns'
                    strategic_priorities = ', '.join(profile['strategic_priorities']) if profile['strategic_priorities'] else 'Growth and sustainability'
                    stakeholder_focus = ', '.join(profile['stakeholder_focus']) if profile['stakeholder_focus'] else 'Customers and employees'
                    competitive_landscape = ', '.join(profile['competitive_landscape']) if profile['competitive_landscape'] else 'Industry competitors'
                    regulatory_environment = ', '.join(profile['regulatory_environment']) if profile['regulatory_environment'] else 'Standard regulations'

                    profile_context = f"""
ORGANIZATIONAL CONTEXT:
Organization: {profile['name']} ({profile.get('organization_type', 'Organization')} in {profile.get('industry', 'General')})
Region: {profile.get('region', 'Not specified')}
Risk Tolerance: {profile.get('risk_tolerance', 'Medium')} | Innovation Appetite: {profile.get('innovation_appetite', 'Moderate')}
Decision Making: {profile.get('decision_making_style', 'Collaborative')}

Key Concerns: {key_concerns}
Strategic Priorities: {strategic_priorities}
Key Stakeholders: {stakeholder_focus}
Competitive Landscape: {competitive_landscape}
Regulatory Environment: {regulatory_environment}

Custom Context: {profile.get('custom_context', 'No additional context specified')}
"""
                    logger.info(f"Using organizational profile: {profile['name']} ({profile.get('industry', 'General')})")
            except Exception as e:
                logger.error(f"Error loading organizational profile {req.profile_id}: {str(e)}")

        # Build the LLM prompt
        topic_label = req.topic or article_dict.get('topic') or 'general news'

        system_prompt = f"""You are a strategic intelligence analyst classifying a news article as a potential incident for tracking.

{profile_context}

Analyze the article and suggest appropriate classification. Return a single JSON object (not an array) with these fields:
- name: concise, factual headline (what happened)
- type: incident | event | entity | expertise | informed_insider | trend_signal | strategic_shift
- subtype: from the allowed list for the chosen type
  - incident: regulatory_action, compliance_breach, data_security, legal_ip, mna, layoffs, funding_cut, rd_spend_change, governance_change, market_disruption
  - event: product_launch, feature_update, partnership_mou, funding_round, hiring, award, conference_announcement, roadmap_teaser, benchmark_result, pilot_program
  - entity: company, person, product, dataset, venue, regulator, research_institution, government_agency
  - expertise: industry_analysis, market_prediction, technical_assessment, strategic_forecast, expert_warning, research_finding
  - informed_insider: leaked_strategy, internal_memo, insider_trading, confidential_roadmap, private_meeting, executive_communication
  - trend_signal: adoption_trend, market_shift, behavioral_change, technology_uptake, regulatory_momentum, competitive_dynamic
  - strategic_shift: policy_pivot, strategic_realignment, market_repositioning, technology_focus_change, regulatory_approach_change
- significance: low | medium | high
- description: FACTUAL summary of what happened/is happening - include who, what, when, where
- entities: array of named entities mentioned (companies, people, products)
- timeline: when this happened as the article states it; if the article gives no event date, write "reported <publication date>" — the publication date is not the event date
- plausibility: likely | questionable | implausible
- source_quality: high | mixed | low (based on credibility indicators)
- investigation_leads: array of suggested follow-up questions or areas to investigate
- organizational_relevance: 1-2 sentences explaining why this is relevant to the organization (if profile provided)

Output a single JSON object only, no explanation text."""

        user_prompt = f"Classify this article for incident tracking in the context of {topic_label}:\n\n{article_text}"

        # Generate analysis
        from app.ai_models import LiteLLMModel, get_available_models
        from fastapi.concurrency import run_in_threadpool

        # Get model name - use specified or first available
        model_name = req.model
        if not model_name:
            available_models = get_available_models()
            if not available_models:
                raise HTTPException(status_code=500, detail="No AI models configured")
            model_name = available_models[0]['name']

        ai_model = LiteLLMModel.get_instance(model_name)
        if not ai_model:
            raise HTTPException(status_code=500, detail=f"Failed to initialize model {model_name}")

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt}
        ]

        response_str = await run_in_threadpool(ai_model.generate_response, messages)

        # Check for error messages from AI model
        if response_str and ("⚠️" in response_str or "unavailable" in response_str.lower()):
            logger.error(f"LLM returned error message for article analysis: {response_str}")
            raise HTTPException(status_code=500, detail=response_str)

        # Parse response
        suggested_incident = {}
        if response_str:
            try:
                import re
                # Try to extract JSON object
                json_match = re.search(r'\{.*\}', response_str, re.DOTALL)
                if json_match:
                    suggested_incident = json.loads(json_match.group())
            except json.JSONDecodeError as je:
                logger.error(f"Failed to parse article analysis response: {je}")
                # Provide default structure
                suggested_incident = {
                    "name": article_dict.get('title', ''),
                    "type": "event",
                    "subtype": "general",
                    "significance": "medium",
                    "description": article_dict.get('summary', ''),
                    "entities": [],
                    "timeline": str(article_dict.get('publication_date', '')),
                    "plausibility": "likely",
                    "source_quality": "mixed",
                    "investigation_leads": [],
                    "organizational_relevance": ""
                }

        # Add article URIs to the suggested incident
        suggested_incident["article_uris"] = [req.article_uri]
        suggested_incident["article_metadata"] = [article_metadata]

        # Ensure topic is set
        if not suggested_incident.get("topic"):
            suggested_incident["topic"] = req.topic or article_dict.get('topic', '')

        return {
            "success": True,
            "suggested_incident": suggested_incident,
            "article_metadata": article_metadata
        }

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Error analyzing article for incident: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e)) 
