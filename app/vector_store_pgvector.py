"""
PostgreSQL pgvector store for article embeddings.

Embeddings live in the articles table itself (it replaced ChromaDB), so there
is no second store to keep in sync.

Vector column: articles.embedding vector(768), HNSW index
    articles_embedding_hnsw_idx (vector_cosine_ops).
Encoder: the self-hosted DeBERTa encoder service (deberta-encoder.service),
    reached at DEBERTA_ENCODER_URL (default http://localhost:8001), POST
    /encode with {"title", "description", "content"}. It must return exactly
    768 numbers. There is no OpenAI or random fallback: _encode_fields raises
    instead, because a wrong vector silently corrupts every later search.
Encoder input for an article (build_article_encoder_input): the real title,
    and as content "Tags: ..." followed by the page text ("raw") or else the
    summary, cut to 8,000 tokens. The token count uses the tiktoken
    text-embedding-3-small tokenizer locally; no text is sent to OpenAI.
Distance metric: cosine distance (<=> operator). Filtered searches switch to
    an exact scan below PGVECTOR_EXACT_SCAN_MAX matching rows, because HNSW on
    pgvector 0.6.0 applies filters after the index and can return almost
    nothing.
Failure handling: upsert_article and upsert_article_async catch encoder and
    database errors and only log them, so the row keeps a NULL embedding and
    nothing retries it. app/tasks/embedding_backfill.py repairs NULL rows when
    run by hand. (The older OpenAI 1536-dimension setup is historical.)
"""
import os
import logging
import re
from typing import List, Dict, Any, Optional
import asyncio
from datetime import datetime, timezone

from sqlalchemy import text
from app.database import get_database_instance

# Import async database for native async operations
try:
    from app.services.async_db import AsyncDatabase
    _async_db_available = True
except ImportError:
    _async_db_available = False
    logger.warning("AsyncDatabase not available, async operations will use thread pool")

logger = logging.getLogger(__name__)

# Local DeBERTa encoder service (768d). Mirrors saasmvp app/ai/llm.get_embedding.
# articles.embedding is vector(768) — there is NO OpenAI fallback, because a
# 1536d vector (or a random one) silently written here corrupts every cosine
# search and crashes inserts. Fail loud instead.
DEBERTA_ENCODER_URL = os.getenv("DEBERTA_ENCODER_URL", "http://localhost:8001")
EMBEDDING_DIM = 768


def _encode_fields(title: str, content: str) -> List[float]:
    """Encode one title/content pair via the local DeBERTa encoder.

    Raises on an unreachable encoder, a non-2xx response, a malformed payload,
    or any dimension other than 768. There is deliberately no fallback: a wrong
    vector written to articles.embedding corrupts every later search silently,
    whereas a raised error stops the run where it can be seen.
    """
    import httpx

    title = (title or "").strip()
    content = (content or "").strip()
    if not title and not content:
        raise RuntimeError("Refusing to embed empty text")

    try:
        with httpx.Client(timeout=30.0) as client:
            resp = client.post(
                f"{DEBERTA_ENCODER_URL}/encode",
                json={"title": title, "description": "", "content": content},
            )
            resp.raise_for_status()
            payload = resp.json()
    except Exception as e:
        logger.error("DeBERTa encoder unreachable at %s: %s", DEBERTA_ENCODER_URL, e)
        raise RuntimeError(
            f"DeBERTa encoder service unreachable at {DEBERTA_ENCODER_URL}: {e}. "
            "articles.embedding is 768d — no fallback is safe. "
            "Restart the encoder service and retry."
        ) from e

    if not isinstance(payload, dict) or "embedding" not in payload:
        raise RuntimeError(
            f"DeBERTa encoder returned an unexpected payload: {str(payload)[:200]}"
        )
    embedding = payload["embedding"]
    if not isinstance(embedding, list):
        raise RuntimeError("DeBERTa encoder returned a non-list embedding")

    if len(embedding) != EMBEDDING_DIM:
        raise RuntimeError(
            f"DeBERTa encoder returned {len(embedding)}d, expected {EMBEDDING_DIM}d"
        )
    return embedding


def _encode_one(text_value: str) -> List[float]:
    """Encode a single free-text blob (queries, and legacy callers).

    The first line is treated as the title and the rest as content. That split
    is right for a search query and for text that was assembled title-first;
    article indexing uses :func:`build_article_encoder_input` instead, which
    passes the real title through explicitly.
    """
    parts = str(text_value).split("\n", 1)
    return _encode_fields(parts[0], parts[1] if len(parts) > 1 else "")


def build_article_encoder_input(article: Dict[str, Any]) -> tuple:
    """Build the encoder's (title, content) input for an article.

    Title is the article's real title, never the first line of its body. Tags
    lead the content because they carry the collection-time keyword matches —
    for a niche brand, often the only occurrence of the name outside the body —
    and putting them first keeps the 8000-token truncation from dropping them.

    Returns ("", "") when the article has nothing worth embedding.
    """
    title = str(article.get("title") or "").strip()

    body = article.get("raw") or article.get("summary") or ""
    body = str(body).strip()

    tags = article.get("tags")
    if isinstance(tags, (list, tuple)):
        tags = ", ".join(str(t) for t in tags if t)
    tags = str(tags).strip() if tags else ""

    content_parts = []
    if tags:
        content_parts.append(f"Tags: {tags}")
    if body:
        content_parts.append(body)
    content = "\n".join(content_parts)

    if not title and not content:
        return ("", "")

    # Keep the existing token ceiling for the body side of the payload.
    if content:
        content = _truncate_text_for_embedding(content)
    return (title, content)


def embed_query(query_text: str) -> List[float]:
    """Embed a search query. Raises on any encoder problem."""
    cleaned = str(query_text or "").strip()
    if not cleaned:
        raise RuntimeError("Refusing to embed an empty query")
    return _encode_one(_truncate_text_for_embedding(cleaned))


def _with_tags(doc_text: str, article: Dict[str, Any]) -> str:
    """Weave the article's tags into the embedded text, after the title line.

    Tags carry the collection-time keyword matches — for niche brands the only
    occurrence of the brand name outside the article body — so they belong in
    the embedding. They go right after the first line (the encoder's title
    split) rather than at the tail, where the 8000-token truncation could
    silently drop them on long raw texts.
    """
    tags = article.get("tags")
    if isinstance(tags, (list, tuple)):
        tags = ", ".join(str(t) for t in tags if t)
    tags = str(tags).strip() if tags else ""
    if not tags:
        return doc_text
    head, _, rest = doc_text.partition("\n")
    tagged = f"{head}\nTags: {tags}"
    return f"{tagged}\n{rest}" if rest else tagged


def _truncate_text_for_embedding(text: str, max_tokens: int = 8000) -> str:
    """Truncate text to fit within OpenAI embedding token limits.

    Args:
        text: Input text to truncate
        max_tokens: Maximum tokens allowed (default 8000 for safety buffer)

    Returns:
        Truncated text that fits within token limit
    """
    try:
        import tiktoken
        encoding = tiktoken.encoding_for_model("text-embedding-3-small")

        tokens = encoding.encode(text)
        if len(tokens) <= max_tokens:
            return text

        truncated_tokens = tokens[:max_tokens]
        truncated_text = encoding.decode(truncated_tokens)

        logger.debug("Truncated text from %d to %d tokens", len(tokens), len(truncated_tokens))
        return truncated_text

    except ImportError:
        # Fallback to character-based estimation
        max_chars = max_tokens * 3
        if len(text) <= max_chars:
            return text

        truncated = text[:max_chars]
        last_space = truncated.rfind(' ')
        if last_space > max_chars * 0.8:
            truncated = truncated[:last_space]

        logger.debug("Truncated text from %d to %d characters (estimated)", len(text), len(truncated))
        return truncated

    except Exception as exc:
        logger.warning("Token truncation failed, using conservative fallback: %s", exc)
        safe_chars = 20000
        return text[:safe_chars] if len(text) > safe_chars else text


def _embed_texts(texts: List[str]) -> List[List[float]]:
    """Embed texts into 768d vectors via the local DeBERTa encoder.

    Args:
        texts: List of texts to embed (callers pass single-element lists)

    Returns:
        List of 768d embedding vectors, one per non-empty input text.

    Raises:
        RuntimeError if the encoder is unreachable or a text is empty after
        cleaning. NEVER returns a random/placeholder vector — a fake embedding
        written to articles.embedding is silently corrupting and unrecoverable.
    """
    cleaned_texts = []
    for text_value in texts:
        if text_value is None:
            continue
        cleaned = str(text_value).strip()
        if cleaned:
            cleaned = _truncate_text_for_embedding(cleaned)
            cleaned_texts.append(cleaned)

    if not cleaned_texts:
        # Callers guard against empty content before calling, so reaching here
        # is a bug. Fail loud rather than fabricate a vector.
        raise RuntimeError("No valid (non-empty) texts to embed")

    embeddings_list = [_encode_one(t) for t in cleaned_texts]

    assert len(embeddings_list) == len(cleaned_texts), (
        f"embedding count {len(embeddings_list)} != input count {len(cleaned_texts)}"
    )
    return embeddings_list


# --------------------------------------------------------------------------------------
# Public API - Compatible with ChromaDB vector_store.py interface
# --------------------------------------------------------------------------------------

EMBEDDING_DIM = 768


def _check_vector(embedding) -> str:
    """The vector as pgvector text, or ValueError when the encoder returned
    something that is not a 768-number vector."""
    if not isinstance(embedding, (list, tuple)) or len(embedding) != EMBEDDING_DIM:
        raise ValueError(f"encoder returned {len(embedding) if hasattr(embedding, '__len__') else type(embedding).__name__}"
                         f" values, expected {EMBEDDING_DIM}")
    return '[' + ','.join(str(float(x)) for x in embedding) + ']'


def record_embedding_failure(uri: str, error: str) -> None:
    """Count a failed encode on the row and set when to try again
    (EMBEDDING_RETRY_BASE_MINUTES, default 10, doubling, at most 12 h).
    The row becomes due now if it had no due time. Best-effort."""
    if not uri:
        return
    conn = None
    try:
        base = float(os.getenv("EMBEDDING_RETRY_BASE_MINUTES", "10"))
    except ValueError:
        base = 10.0
    try:
        conn = get_database_instance()._temp_get_connection()
        conn.execute(text("""
            UPDATE articles
               SET embedding_attempts = COALESCE(embedding_attempts, 0) + 1,
                   embedding_last_error = :err,
                   embedding_due_at = COALESCE(embedding_due_at, NOW()),
                   embedding_next_retry_at = NOW() + make_interval(mins => LEAST(720,
                       :base * power(2, COALESCE(embedding_attempts, 0)))::int)
             WHERE uri = :uri AND embedding IS NULL
        """), {"err": (error or "")[:1000], "base": base, "uri": uri})
        conn.commit()
    except Exception as exc:  # noqa: BLE001
        logger.warning("embedding failure not recorded for %s: %s", uri, exc)
        if conn is not None:
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


_CLEAR_REPAIR_STATE = ("embedding_attempts = NULL, embedding_last_error = NULL, "
                       "embedding_next_retry_at = NULL")


def upsert_article(article: Dict[str, Any]) -> Optional[bool]:
    """Store an article's embedding. True when stored, None when the article
    has no text to embed, False when it failed (the failure is recorded on
    the row for the repair sweep, app/tasks/embedding_repair.py)."""
    conn = None
    try:
        title, content = build_article_encoder_input(article)
        if not title and not content:
            logger.debug("No textual content for article %s – skipping vector index", article.get("uri"))
            return None

        embedding_str = _check_vector(_encode_fields(title, content))

        db = get_database_instance()
        conn = db._temp_get_connection()
        conn.execute(text(f"""
            UPDATE articles
            SET embedding = CAST(:embedding AS vector), {_CLEAR_REPAIR_STATE}
            WHERE uri = :uri
        """), {"embedding": embedding_str, "uri": article["uri"]})
        conn.commit()
        logger.debug("Upserted embedding for article %s", article.get("uri"))
        return True

    except Exception as exc:
        logger.error("Vector upsert failed for article %s: %s", article.get("uri"), exc)
        # CRITICAL FIX: Rollback failed transaction to prevent connection pool contamination
        if conn is not None:
            try:
                conn.rollback()
            except Exception as rollback_error:
                logger.error("Rollback failed for article %s: %s", article.get("uri"), rollback_error)
        record_embedding_failure(article.get("uri"), f"{type(exc).__name__}: {exc}")
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:  # noqa: BLE001
                pass


async def upsert_article_async(article: Dict[str, Any]) -> Optional[bool]:
    """Async ``upsert_article``: True stored, None no text, False failed
    (recorded on the row for the repair sweep)."""
    if not _async_db_available:
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, upsert_article, article)

    try:
        title, content = build_article_encoder_input(article)
        if not title and not content:
            logger.debug("No textual content for article %s – skipping vector index", article.get("uri"))
            return None

        # The encoder call is blocking HTTP; keep it off the event loop.
        embedding = await asyncio.to_thread(_encode_fields, title, content)
        embedding_str = _check_vector(embedding)

        from app.services.async_db import get_async_database_instance
        async_db = get_async_database_instance()
        async with async_db.get_connection() as conn:
            await conn.execute(f"""
                UPDATE articles
                SET embedding = $1::vector, {_CLEAR_REPAIR_STATE}
                WHERE uri = $2
            """, embedding_str, article["uri"])
        logger.debug("Async upserted embedding for article %s", article.get("uri"))
        return True

    except Exception as exc:
        logger.error("Async vector upsert failed for article %s: %s", article.get("uri"), exc)
        await asyncio.to_thread(record_embedding_failure, article.get("uri"), f"{type(exc).__name__}: {exc}")
        return False



# Nearest-neighbour queries and the HNSW index (pgvector 0.6.0, no iterative
# scans). The index returns its ef_search nearest rows (40 by default) and
# every WHERE condition is applied afterwards, so any predicate that admits a
# small share of the 200k-row table starves the result: the readability floor
# alone left 5 of 30, the SOC Automation market (586 readable rows) got 0 of
# 30, Geopolitical Hotspots (27k rows) got 1 of 30. Below
# PGVECTOR_EXACT_SCAN_MAX matching rows an exact scan is cheap (0.07 s on 586
# rows, 1.5 s on 27k) and complete; above it the index runs with ef_search at
# its maximum and an exact scan follows only if it came back short.
# Measured 2026-09-20 on bugfixing.
EXACT_SCAN_MAX = int(os.getenv("PGVECTOR_EXACT_SCAN_MAX", "40000"))
HNSW_EF_SEARCH_WIDE = 1000
# With pgvector >= 0.8 the iterative index scan replaces the widened index for
# large filtered sets (Geopolitical Hotspots, 27k rows: 30 of 30 in 0.04 s
# against 1.2 s exact), but it gives up at its 20,000-tuple budget before a
# tiny set yields top_k (SOC market, 586 rows: 14 of 30 in 2.9 s against 30
# in 0.06 s exact). So small sets stay exact, with a lower cut-off.
EXACT_SCAN_MAX_ITERATIVE = int(os.getenv("PGVECTOR_EXACT_SCAN_MAX_ITERATIVE", "5000"))
# pgvector >= 0.8 can keep walking the index until the WHERE clause is
# satisfied (hnsw.iterative_scan). Probed once per process; on 0.6.0 the SET
# fails ("hnsw" is a reserved prefix) and the count-based strategy above runs.
_ITERATIVE_SCAN: Optional[bool] = None
ITERATIVE_SCAN_SQL = "SET LOCAL hnsw.iterative_scan = relaxed_order"


def _scan_strategy(matching_rows: Optional[int]) -> str:
    """'exact' or 'index' for a nearest-neighbour query with a WHERE clause."""
    if matching_rows is None:
        return "index"
    return "exact" if matching_rows <= EXACT_SCAN_MAX else "index"


VERSION_SQL = "SELECT extversion FROM pg_extension WHERE extname = 'vector'"


def _iterative_from_version(version: Optional[str]) -> bool:
    try:
        parts = [int(x) for x in str(version or "0").split(".")[:2]]
        return (parts + [0])[0] > 0 or (parts + [0, 0])[1] >= 8
    except ValueError:
        return False


def _probe_iterative_scan(conn) -> bool:
    """True when pgvector >= 0.8 is installed in this database. Read from
    pg_extension, not by trying the SET: a fresh backend accepts an unknown
    ``hnsw.`` setting as a placeholder until the library loads, so the SET
    "succeeds" on 0.6.0 and the query then runs with the 40-candidate index."""
    global _ITERATIVE_SCAN
    if _ITERATIVE_SCAN is None:
        try:
            _ITERATIVE_SCAN = _iterative_from_version(conn.execute(text(VERSION_SQL)).scalar())
        except Exception:  # noqa: BLE001
            _ITERATIVE_SCAN = False
        logger.info("pgvector iterative index scans %s", "available" if _ITERATIVE_SCAN else "not available (pre-0.8); exact-scan strategy in use")
    return _ITERATIVE_SCAN

def _pick_strategy(matching: "Optional[int]", iterative: bool) -> str:
    """exact / iterative / index for a filtered nearest-neighbour query admitting ``matching`` rows."""
    if iterative:
        return "exact" if (matching or 0) <= EXACT_SCAN_MAX_ITERATIVE else "iterative"
    return _scan_strategy(matching)


def _strategy_sql(strategy: str) -> str:
    """The SET LOCAL that puts the strategy in force for the current transaction."""
    if strategy == "exact":
        return "SET LOCAL enable_indexscan = off"
    if strategy == "iterative":
        return ITERATIVE_SCAN_SQL
    return f"SET LOCAL hnsw.ef_search = {HNSW_EF_SEARCH_WIDE}"


#: The readable-row count behind similar_articles' strategy choice, kept for a while: the count(*) over the
#: readable predicate (a NOT EXISTS per row) costs ~0.8 s on bugfixing, the nearest-neighbour query itself
#: ~0.02 s, and the answer (119,025 readable rows on 10 Nov 2026, against a 5,000-row threshold) does not
#: change from one lookup to the next.
READABLE_COUNT_TTL_SECONDS = 300
_READABLE_COUNT: Dict[str, Any] = {"at": 0.0, "n": None}
_READABLE_COUNT_SQL = "SELECT count(*) FROM articles WHERE embedding IS NOT NULL AND "


def _readable_count_sync(conn) -> Optional[int]:
    import time as _time

    now = _time.monotonic()
    if _READABLE_COUNT["n"] is None or now - _READABLE_COUNT["at"] > READABLE_COUNT_TTL_SECONDS:
        from app.services.article_visibility import readable_sql
        _READABLE_COUNT.update(n=conn.execute(text(_READABLE_COUNT_SQL + readable_sql())).scalar(), at=now)
    return _READABLE_COUNT["n"]


async def _readable_count_async(conn) -> Optional[int]:
    import time as _time

    now = _time.monotonic()
    if _READABLE_COUNT["n"] is None or now - _READABLE_COUNT["at"] > READABLE_COUNT_TTL_SECONDS:
        from app.services.article_visibility import readable_sql
        _READABLE_COUNT.update(n=await conn.fetchval(_READABLE_COUNT_SQL + readable_sql()), at=now)
    return _READABLE_COUNT["n"]


def _nn_scan_sync(conn) -> str:
    """Pick and apply the scan strategy for ``similar_articles`` on a sync connection. The readable
    predicate drops most of the index's 40 candidates (over half the embedded rows are rejected), which
    starved the query of results (10 Nov 2026: 33 of 150 random articles came back short of 5, 12 with
    nothing). The row count that picks the strategy is the cached readable count (see above)."""
    matching = _readable_count_sync(conn)
    strategy = _pick_strategy(matching, _probe_iterative_scan(conn))
    conn.execute(text(_strategy_sql(strategy)))
    logger.debug("Similar-articles predicate admits %s rows; %s scan", matching, strategy)
    return strategy


async def _probe_iterative_scan_async(conn) -> bool:
    global _ITERATIVE_SCAN
    if _ITERATIVE_SCAN is None:
        try:
            _ITERATIVE_SCAN = _iterative_from_version(await conn.fetchval(VERSION_SQL))
        except Exception:  # noqa: BLE001
            _ITERATIVE_SCAN = False
    return _ITERATIVE_SCAN


def search_articles(
    query: str,
    top_k: int = 10,
    metadata_filter: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Semantic search in the pgvector index.

    Args:
        query: Search query text (use "*" for all articles)
        top_k: Number of results to return
        metadata_filter: Optional filters (e.g., {"topic": "AI"})

    Returns:
        List of dicts with id, score, and metadata
    """
    logger.info("Vector search: query='%s', top_k=%d, filters=%s", query, top_k, metadata_filter)

    # Handle wildcard query - return all articles (with filters) without vector similarity
    is_wildcard = query.strip() in ('*', '')

    conn = None
    try:
        query_embedding = None
        if not is_wildcard:
            # Generate query embedding for semantic search
            embeddings = _embed_texts([query])
            query_embedding = embeddings[0]

        # Build SQL query with filters
        db = get_database_instance()
        conn = db._temp_get_connection()

        # Build WHERE clause for filters
        # Semantic search reads the same rows as every other reader: nothing
        # below the relevance floor (app/services/article_visibility.py).
        from app.services.article_visibility import readable_sql
        where_clauses = ["embedding IS NOT NULL", readable_sql()]
        params = {"limit": top_k}

        if metadata_filter:
            # Handle complex $and filters from auspex_service.py
            if "$and" in metadata_filter:
                param_idx = 0
                for condition in metadata_filter["$and"]:
                    for key, value in condition.items():
                        if isinstance(value, dict):
                            # Handle comparison operators like {"$gte": "2025-01-01"}
                            for op, op_value in value.items():
                                param_name = f"param_{param_idx}"
                                if op == "$gte":
                                    where_clauses.append(f"{key} >= :{param_name}")
                                elif op == "$lte":
                                    where_clauses.append(f"{key} <= :{param_name}")
                                elif op == "$gt":
                                    where_clauses.append(f"{key} > :{param_name}")
                                elif op == "$lt":
                                    where_clauses.append(f"{key} < :{param_name}")
                                elif op == "$ne":
                                    # IS DISTINCT FROM, not <>, so rows where the
                                    # column is NULL survive the exclusion.
                                    where_clauses.append(f"{key} IS DISTINCT FROM :{param_name}")
                                else:
                                    where_clauses.append(f"{key} = :{param_name}")
                                params[param_name] = op_value
                                param_idx += 1
                        else:
                            # Simple equality
                            param_name = f"param_{param_idx}"
                            where_clauses.append(f"{key} = :{param_name}")
                            params[param_name] = value
                            param_idx += 1
            else:
                # Handle simple {key: value} or {key: {$gte: value}} filters
                for key, value in metadata_filter.items():
                    if isinstance(value, dict):
                        # Handle comparison operators
                        for op, op_value in value.items():
                            if op == "$gte":
                                where_clauses.append(f"{key} >= :{key}")
                            elif op == "$lte":
                                where_clauses.append(f"{key} <= :{key}")
                            elif op == "$gt":
                                where_clauses.append(f"{key} > :{key}")
                            elif op == "$lt":
                                where_clauses.append(f"{key} < :{key}")
                            elif op == "$ne":
                                # IS DISTINCT FROM, not <>, so rows where the
                                # column is NULL survive the exclusion.
                                where_clauses.append(f"{key} IS DISTINCT FROM :{key}")
                            else:
                                where_clauses.append(f"{key} = :{key}")
                            params[key] = op_value
                    else:
                        where_clauses.append(f"{key} = :{key}")
                        params[key] = value

        where_clause = " AND ".join(where_clauses)

        if is_wildcard:
            # Wildcard query - return all articles matching filters, ordered by date
            stmt = text(f"""
                SELECT
                    uri as id,
                    0.0 as score,
                    title,
                    news_source,
                    category,
                    future_signal,
                    sentiment,
                    time_to_impact,
                    topic,
                    publication_date,
                    tags,
                    summary,
                    user_preference
                FROM articles
                WHERE {where_clause}
                ORDER BY publication_date DESC NULLS LAST
                LIMIT :limit
            """)
        else:
            # Convert embedding to PostgreSQL format
            embedding_str = '[' + ','.join(str(x) for x in query_embedding) + ']'
            params["query_embedding"] = embedding_str

            # Use cosine distance operator (<=>)
            # Lower distance = more similar (0 = identical, 2 = opposite)
            stmt = text(f"""
                SELECT
                    uri as id,
                    (embedding <=> CAST(:query_embedding AS vector)) as score,
                    title,
                    news_source,
                    category,
                    future_signal,
                    sentiment,
                    time_to_impact,
                    topic,
                    publication_date,
                    tags,
                    summary,
                    user_preference
                FROM articles
                WHERE {where_clause}
                ORDER BY embedding <=> CAST(:query_embedding AS vector)
                LIMIT :limit
            """)

        strategy = "index"
        if not is_wildcard:
            iterative = _probe_iterative_scan(conn)
            count_params = {k: v for k, v in params.items() if k not in ("limit", "query_embedding")}
            matching = conn.execute(text(f"SELECT count(*) FROM articles WHERE {where_clause}"), count_params).scalar()
            if iterative:
                strategy = "exact" if (matching or 0) <= EXACT_SCAN_MAX_ITERATIVE else "iterative"
            else:
                strategy = _scan_strategy(matching)
            if strategy == "exact":
                conn.execute(text("SET LOCAL enable_indexscan = off"))
            elif strategy == "iterative":
                conn.execute(text(ITERATIVE_SCAN_SQL))
            else:
                conn.execute(text(f"SET LOCAL hnsw.ef_search = {HNSW_EF_SEARCH_WIDE}"))
            logger.debug("Vector search predicate admits %s rows; %s scan", matching, strategy)

        result = conn.execute(stmt, params)
        if strategy in ("index", "iterative") and not is_wildcard:
            rows_first = list(result.mappings())
            if len(rows_first) < top_k:
                # The widened index still came back short: finish with an exact scan.
                conn.execute(text("SET LOCAL enable_indexscan = off"))
                result = conn.execute(stmt, params)
            else:
                result = rows_first

        docs = []
        for row in (result if isinstance(result, list) else result.mappings()):
            docs.append({
                "id": row["id"],
                "score": float(row["score"]),
                "metadata": {
                    "title": row.get("title"),
                    "news_source": row.get("news_source"),
                    "category": row.get("category"),
                    "future_signal": row.get("future_signal"),
                    "sentiment": row.get("sentiment"),
                    "time_to_impact": row.get("time_to_impact"),
                    "topic": row.get("topic"),
                    "publication_date": row.get("publication_date"),
                    "tags": row.get("tags"),
                    "summary": row.get("summary"),
                    "uri": row["id"],
                    "user_preference": row.get("user_preference"),
                }
            })

        logger.info("Vector search returned %d results", len(docs))
        return docs

    except Exception as exc:
        logger.error("Vector search failed for query '%s': %s", query, exc)
        # CRITICAL FIX: Rollback any failed transaction (read-only shouldn't create one, but safety first)
        if conn is not None:
            try:
                conn.rollback()
                logger.debug("Rolled back failed search transaction for query '%s'", query)
            except Exception as rollback_error:
                logger.error("Rollback failed for search query '%s': %s", query, rollback_error)
        return []


async def search_articles_async(
    query: str,
    top_k: int = 10,
    metadata_filter: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Native async implementation of vector search using asyncpg.

    Args:
        query: Search query text
        top_k: Number of results to return
        metadata_filter: Optional metadata filter dictionary

    Returns:
        List of search results with id, score, and metadata
    """
    logger.info("Async vector search: query='%s', top_k=%d, filters=%s", query, top_k, metadata_filter)

    # Check if native async is available
    if not _async_db_available:
        # Fallback to thread pool
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, search_articles, query, top_k, metadata_filter)

    try:
        # The encoder call is blocking HTTP over the network; run it in a
        # worker thread so a slow encoder cannot stall the event loop.
        query_embedding = await asyncio.to_thread(embed_query, query)

        # Build WHERE clause for filters (asyncpg uses positional params $1, $2, etc.)
        # Semantic search reads the same rows as every other reader: nothing
        # below the relevance floor (app/services/article_visibility.py).
        from app.services.article_visibility import readable_sql
        where_clauses = ["embedding IS NOT NULL", readable_sql()]
        param_values = []  # Will be built as we process filters
        param_idx = 2  # Start at 2 since $1 is the embedding

        if metadata_filter:
            # Handle complex $and filters from auspex_service.py
            if "$and" in metadata_filter:
                for condition in metadata_filter["$and"]:
                    for key, value in condition.items():
                        if isinstance(value, dict):
                            # Handle comparison operators like {"$gte": "2025-01-01"}
                            for op, op_value in value.items():
                                if op == "$gte":
                                    where_clauses.append(f"{key} >= ${param_idx}")
                                elif op == "$lte":
                                    where_clauses.append(f"{key} <= ${param_idx}")
                                elif op == "$gt":
                                    where_clauses.append(f"{key} > ${param_idx}")
                                elif op == "$lt":
                                    where_clauses.append(f"{key} < ${param_idx}")
                                elif op == "$ne":
                                    # IS DISTINCT FROM, not <>, so NULL survives. This
                                    # branch was missing here (present in the sync path),
                                    # so {"$ne": x} became "= x" and the chat's
                                    # "not filtered_relevance" returned only rejected rows.
                                    where_clauses.append(f"{key} IS DISTINCT FROM ${param_idx}")
                                else:
                                    where_clauses.append(f"{key} = ${param_idx}")
                                param_values.append(op_value)
                                param_idx += 1
                        else:
                            # Simple equality
                            where_clauses.append(f"{key} = ${param_idx}")
                            param_values.append(value)
                            param_idx += 1
            else:
                # Handle simple {key: value} or {key: {$gte: value}} filters
                for key, value in metadata_filter.items():
                    if isinstance(value, dict):
                        # Handle comparison operators
                        for op, op_value in value.items():
                            if op == "$gte":
                                where_clauses.append(f"{key} >= ${param_idx}")
                            elif op == "$lte":
                                where_clauses.append(f"{key} <= ${param_idx}")
                            elif op == "$gt":
                                where_clauses.append(f"{key} > ${param_idx}")
                            elif op == "$lt":
                                where_clauses.append(f"{key} < ${param_idx}")
                            elif op == "$ne":
                                where_clauses.append(f"{key} IS DISTINCT FROM ${param_idx}")
                            else:
                                where_clauses.append(f"{key} = ${param_idx}")
                            param_values.append(op_value)
                            param_idx += 1
                    else:
                        where_clauses.append(f"{key} = ${param_idx}")
                        param_values.append(value)
                        param_idx += 1

        where_clause = " AND ".join(where_clauses)
        limit_param_idx = param_idx

        # CRITICAL FIX: Use global singleton AsyncDatabase instance to avoid creating new connection pools
        from app.services.async_db import get_async_database_instance
        async_db = get_async_database_instance()
        async with async_db.get_connection() as conn:
            # Convert embedding to PostgreSQL array format
            embedding_str = '[' + ','.join(str(x) for x in query_embedding) + ']'

            # Execute query with asyncpg
            query_sql = f"""
                SELECT
                    uri as id,
                    (embedding <=> $1::vector) as score,
                    title,
                    news_source,
                    category,
                    future_signal,
                    sentiment,
                    time_to_impact,
                    topic,
                    publication_date,
                    tags,
                    summary
                FROM articles
                WHERE {where_clause}
                ORDER BY embedding <=> $1::vector
                LIMIT ${limit_param_idx}
            """

            # Build final params list: embedding, filter values, limit
            final_params = [embedding_str] + param_values + [top_k]

            # Same strategy as the sync path (see EXACT_SCAN_MAX): count the
            # rows the predicate admits, then exact scan or widened index.
            global _ITERATIVE_SCAN
            if _ITERATIVE_SCAN is None:
                try:
                    _ITERATIVE_SCAN = _iterative_from_version(await conn.fetchval(VERSION_SQL))
                except Exception:  # noqa: BLE001
                    _ITERATIVE_SCAN = False
                logger.info("pgvector iterative index scans %s", "available" if _ITERATIVE_SCAN else "not available (pre-0.8); exact-scan strategy in use")
            count_clause = re.sub(r"\$(\d+)", lambda m: f"${int(m.group(1)) - 1}", where_clause)
            matching = await conn.fetchval(f"SELECT count(*) FROM articles WHERE {count_clause}", *param_values)
            if _ITERATIVE_SCAN:
                strategy = "exact" if (matching or 0) <= EXACT_SCAN_MAX_ITERATIVE else "iterative"
            else:
                strategy = _scan_strategy(matching)
            async with conn.transaction():
                if strategy == "exact":
                    await conn.execute("SET LOCAL enable_indexscan = off")
                elif strategy == "iterative":
                    await conn.execute(ITERATIVE_SCAN_SQL)
                else:
                    await conn.execute(f"SET LOCAL hnsw.ef_search = {HNSW_EF_SEARCH_WIDE}")
                rows = await conn.fetch(query_sql, *final_params)
            if strategy in ("index", "iterative") and len(rows) < top_k:
                async with conn.transaction():
                    await conn.execute("SET LOCAL enable_indexscan = off")
                    rows = await conn.fetch(query_sql, *final_params)
            logger.debug("Vector search (async) predicate admits %s rows; %s scan", matching, strategy)

            docs = []
            for row in rows:
                docs.append({
                    "id": row["id"],
                    "score": float(row["score"]),
                    "metadata": {
                        "title": row.get("title"),
                        "news_source": row.get("news_source"),
                        "category": row.get("category"),
                        "future_signal": row.get("future_signal"),
                        "sentiment": row.get("sentiment"),
                        "time_to_impact": row.get("time_to_impact"),
                        "topic": row.get("topic"),
                        "publication_date": row.get("publication_date"),
                        "tags": row.get("tags"),
                        "summary": row.get("summary"),
                        "uri": row["id"],
                    }
                })

            logger.info("Async vector search returned %d results", len(docs))
            return docs

    except Exception as exc:
        logger.error("Async vector search failed for query '%s': %s", query, exc)
        # Fallback to sync version on error
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, search_articles, query, top_k, metadata_filter)


def similar_articles(uri: str, top_k: int = 5) -> List[Dict[str, Any]]:
    """Find articles similar to the given URI.

    Args:
        uri: Article URI to find similar articles for
        top_k: Number of similar articles to return

    Returns:
        List of similar articles with id, score, and metadata
    """
    conn = None
    try:
        db = get_database_instance()
        conn = db._temp_get_connection()

        # Get the embedding for the reference article
        stmt = text("""
            SELECT embedding
            FROM articles
            WHERE uri = :uri AND embedding IS NOT NULL
        """)

        result = conn.execute(stmt, {"uri": uri})
        row = result.first()

        if not row or row[0] is None:
            logger.warning("No embedding found for article %s", uri)
            return []

        # Extract the embedding once
        reference_embedding = row[0]

        # Find similar articles using the extracted embedding (avoiding subquery repetition)
        from app.services.article_visibility import readable_sql
        predicate = f"uri != :uri AND embedding IS NOT NULL AND {readable_sql()}"
        stmt = text(f"""
            SELECT
                uri as id,
                (embedding <=> CAST(:ref_embedding AS vector)) as score,
                title,
                news_source,
                category,
                topic
            FROM articles
            WHERE {predicate}
            ORDER BY embedding <=> CAST(:ref_embedding AS vector)
            LIMIT :limit
        """)
        params = {"uri": uri, "ref_embedding": str(reference_embedding), "limit": top_k}
        strategy = _nn_scan_sync(conn)
        rows = list(conn.execute(stmt, params).mappings())
        if strategy != "exact" and len(rows) < top_k:
            # The widened index still came back short: finish with an exact scan.
            conn.execute(text("SET LOCAL enable_indexscan = off"))
            rows = list(conn.execute(stmt, params).mappings())

        docs = []
        for row in rows:
            docs.append({
                "id": row["id"],
                "score": float(row["score"]),
                "metadata": {
                    "title": row.get("title"),
                    "news_source": row.get("news_source"),
                    "category": row.get("category"),
                    "topic": row.get("topic"),
                }
            })

        return docs

    except Exception as exc:
        logger.error("Similar articles search failed for %s: %s", uri, exc)
        # CRITICAL FIX: Rollback any failed transaction
        if conn is not None:
            try:
                conn.rollback()
                logger.debug("Rolled back failed similar_articles transaction for %s", uri)
            except Exception as rollback_error:
                logger.error("Rollback failed for similar_articles %s: %s", uri, rollback_error)
        return []


async def similar_articles_async(uri: str, top_k: int = 5) -> List[Dict[str, Any]]:
    """Native async implementation for finding similar articles.

    Args:
        uri: Article URI to find similar articles for
        top_k: Number of similar articles to return

    Returns:
        List of similar articles with id, score, and metadata
    """
    # Check if native async is available
    if not _async_db_available:
        # Fallback to thread pool
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, similar_articles, uri, top_k)

    try:
        # CRITICAL FIX: Use global singleton AsyncDatabase instance to avoid creating new connection pools
        from app.services.async_db import get_async_database_instance
        async_db = get_async_database_instance()
        async with async_db.get_connection() as conn:
            # Get the embedding for the reference article
            ref_row = await conn.fetchrow("""
                SELECT embedding
                FROM articles
                WHERE uri = $1 AND embedding IS NOT NULL
            """, uri)

            if not ref_row or ref_row["embedding"] is None:
                logger.warning("No embedding found for article %s", uri)
                return []

            # Extract embedding
            reference_embedding = str(ref_row["embedding"])

            # Find similar articles using native async query, with the same scan strategy as the
            # sync path (see _nn_scan_sync): SET LOCAL needs the transaction the fetch runs in.
            from app.services.article_visibility import readable_sql
            predicate = "uri != {u} AND embedding IS NOT NULL AND " + readable_sql()
            query_sql = f"""
                SELECT
                    uri as id,
                    (embedding <=> $1::vector) as score,
                    title,
                    news_source,
                    category,
                    topic
                FROM articles
                WHERE {predicate.replace("{u}", "$2")}
                ORDER BY embedding <=> $1::vector
                LIMIT $3
            """
            matching = await _readable_count_async(conn)
            strategy = _pick_strategy(matching, await _probe_iterative_scan_async(conn))
            async with conn.transaction():
                await conn.execute(_strategy_sql(strategy))
                rows = await conn.fetch(query_sql, reference_embedding, uri, top_k)
            if strategy != "exact" and len(rows) < top_k:
                async with conn.transaction():
                    await conn.execute("SET LOCAL enable_indexscan = off")
                    rows = await conn.fetch(query_sql, reference_embedding, uri, top_k)
            logger.debug("Similar-articles (async) predicate admits %s rows; %s scan", matching, strategy)

            docs = []
            for row in rows:
                docs.append({
                    "id": row["id"],
                    "score": float(row["score"]),
                    "metadata": {
                        "title": row.get("title"),
                        "news_source": row.get("news_source"),
                        "category": row.get("category"),
                        "topic": row.get("topic"),
                    }
                })

            return docs

    except Exception as exc:
        logger.error("Async similar articles search failed for %s: %s", uri, exc)
        # Fallback to sync version
        loop = asyncio.get_event_loop()
        return await loop.run_in_executor(None, similar_articles, uri, top_k)


def cluster_articles_by_similarity(
    article_uris: List[str],
    similarity_threshold: float = 0.3,
    max_cluster_size: int = 4
) -> List[Dict[str, Any]]:
    """Cluster articles by semantic similarity using pgvector.

    Groups related articles together based on embedding similarity.
    Returns clusters where the first article is the "primary" and others are related.

    Args:
        article_uris: List of article URIs to cluster
        similarity_threshold: Maximum cosine distance to consider articles related (lower = more similar)
        max_cluster_size: Maximum articles per cluster (including primary)

    Returns:
        List of clusters, each containing:
        - primary: The main article dict
        - related: List of related article dicts with similarity scores
    """
    if not article_uris:
        return []

    conn = None
    try:
        db = get_database_instance()
        conn = db._temp_get_connection()

        # Fetch all articles with their embeddings
        placeholders = ", ".join([f":uri_{i}" for i in range(len(article_uris))])
        params = {f"uri_{i}": uri for i, uri in enumerate(article_uris)}

        stmt = text(f"""
            SELECT
                uri, title, summary, news_source, publication_date,
                category, topic, sentiment, time_to_impact, tags,
                bias, factual_reporting, mbfc_credibility_rating,
                embedding
            FROM articles
            WHERE uri IN ({placeholders})
            AND embedding IS NOT NULL
            ORDER BY publication_date DESC NULLS LAST
        """)

        result = conn.execute(stmt, params)
        articles = []
        for row in result.mappings():
            articles.append(dict(row))

        if not articles:
            return []

        # Track which articles have been assigned to clusters
        assigned = set()
        clusters = []

        # Process articles in order (newest first)
        for article in articles:
            if article['uri'] in assigned:
                continue

            # Start a new cluster with this article as primary
            cluster = {
                'primary': {k: v for k, v in article.items() if k != 'embedding'},
                'related': []
            }
            assigned.add(article['uri'])

            if article['embedding'] is None:
                clusters.append(cluster)
                continue

            # Find similar articles from remaining unassigned articles
            ref_embedding = str(article['embedding'])

            for candidate in articles:
                if candidate['uri'] in assigned:
                    continue
                if candidate['embedding'] is None:
                    continue
                if len(cluster['related']) >= max_cluster_size - 1:
                    break

                # Calculate similarity using pgvector
                sim_stmt = text("""
                    SELECT (CAST(:emb1 AS vector) <=> CAST(:emb2 AS vector)) as distance
                """)
                sim_result = conn.execute(sim_stmt, {
                    'emb1': ref_embedding,
                    'emb2': str(candidate['embedding'])
                })
                distance = sim_result.scalar()

                # Lower distance = more similar
                if distance is not None and distance < similarity_threshold:
                    related_article = {k: v for k, v in candidate.items() if k != 'embedding'}
                    related_article['similarity_score'] = 1.0 - float(distance)  # Convert to similarity
                    cluster['related'].append(related_article)
                    assigned.add(candidate['uri'])

            # Sort related by similarity
            cluster['related'].sort(key=lambda x: x.get('similarity_score', 0), reverse=True)
            clusters.append(cluster)

        # Add any remaining unassigned articles as single-article clusters
        for article in articles:
            if article['uri'] not in assigned:
                clusters.append({
                    'primary': {k: v for k, v in article.items() if k != 'embedding'},
                    'related': []
                })

        logger.info(f"Clustered {len(article_uris)} articles into {len(clusters)} clusters")
        return clusters

    except Exception as exc:
        logger.error(f"Error clustering articles: {exc}")
        # Fallback: return each article as its own cluster
        return []
    finally:
        if conn:
            conn.close()


def get_vectors_by_metadata(
    limit: Optional[int] = None,
    where: Optional[Dict[str, Any]] = None
):
    """Fetch vectors and metadata based on a filter.

    Args:
        limit: Maximum number of results to fetch
        where: Metadata filter dictionary (e.g., {"topic": "AI"})

    Returns:
        Tuple of (vectors_array, metadatas_list, ids_list)
    """
    import numpy as np

    conn = None
    try:
        db = get_database_instance()
        conn = db._temp_get_connection()

        # Build WHERE clause. Rejected articles carry vectors too (the Wiley
        # evidence search embeds them); every reader keeps them out of view.
        from app.services.article_visibility import readable_sql
        where_clauses = ["embedding IS NOT NULL", readable_sql()]
        params = {}
        param_counter = 0

        if where:
            for key, value in where.items():
                if isinstance(value, dict) and "$in" in value:
                    # Handle $in operator (ChromaDB-style filter)
                    in_values = value["$in"]
                    if in_values:
                        placeholders = []
                        for i, v in enumerate(in_values):
                            param_name = f"in_{param_counter}_{i}"
                            placeholders.append(f":{param_name}")
                            params[param_name] = v
                        where_clauses.append(f"{key} IN ({', '.join(placeholders)})")
                    param_counter += 1
                else:
                    # Simple equality filter
                    where_clauses.append(f"{key} = :{key}")
                    params[key] = value

        if limit:
            params["limit"] = limit

        where_clause = " AND ".join(where_clauses)
        limit_clause = "LIMIT :limit" if limit else ""

        stmt = text(f"""
            SELECT
                uri,
                embedding,
                title,
                topic,
                category,
                news_source
            FROM articles
            WHERE {where_clause}
            {limit_clause}
        """)

        result = conn.execute(stmt, params)

        vectors = []
        metadatas = []
        ids = []

        for row in result.mappings():
            # Parse embedding from database format
            embedding = row["embedding"]
            if embedding:
                # pgvector returns embeddings as strings like '[0.1,0.2,...]'
                if isinstance(embedding, str):
                    embedding = [float(x) for x in embedding.strip('[]').split(',')]
                vectors.append(embedding)
                metadatas.append({
                    "title": row.get("title"),
                    "topic": row.get("topic"),
                    "category": row.get("category"),
                    "news_source": row.get("news_source"),
                })
                ids.append(row["uri"])

        vectors_array = np.array(vectors, dtype=np.float32) if vectors else np.empty((0, 0), dtype=np.float32)
        return vectors_array, metadatas, ids

    except Exception as exc:
        logger.error("get_vectors_by_metadata failed: %s", exc)
        # CRITICAL FIX: Rollback any failed transaction
        if conn is not None:
            try:
                conn.rollback()
                logger.debug("Rolled back failed get_vectors_by_metadata transaction")
            except Exception as rollback_error:
                logger.error("Rollback failed for get_vectors_by_metadata: %s", rollback_error)
        return np.empty((0, 0), dtype=np.float32), [], []


async def get_vectors_by_metadata_async(
    limit: Optional[int] = None,
    where: Optional[Dict[str, Any]] = None
):
    """Async wrapper for get_vectors_by_metadata.

    Args:
        limit: Maximum number of vectors to fetch
        where: Metadata filter dictionary

    Returns:
        Tuple of (vectors_array, metadatas_list, ids_list)
    """
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, get_vectors_by_metadata, limit, where)


def get_by_ids(
    ids: List[str],
    include: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Fetch articles by their URIs - ChromaDB-compatible interface.

    This function provides a ChromaDB-compatible interface for fetching articles
    by their IDs (URIs) from pgvector. It's used by legacy routes that still use
    the old ChromaDB API.

    Args:
        ids: List of article URIs to fetch
        include: List of fields to include ("metadatas", "documents", "embeddings")

    Returns:
        Dictionary with requested fields (ids, metadatas, documents, embeddings)
    """
    if not ids:
        return {"ids": [], "metadatas": [], "documents": [], "embeddings": []}

    include = include or ["metadatas"]

    conn = None
    try:
        db = get_database_instance()
        conn = db._temp_get_connection()

        # Build parameter placeholders
        placeholders = ", ".join(f":id{i}" for i in range(len(ids)))
        params = {f"id{i}": uri for i, uri in enumerate(ids)}

        # Select fields based on include parameter
        select_fields = ["uri"]
        if "embeddings" in include:
            select_fields.append("embedding")

        # Always fetch all metadata fields
        metadata_fields = [
            "title", "summary", "news_source", "publication_date",
            "category", "sentiment", "sentiment_explanation",
            "future_signal", "driver_type", "time_to_impact",
            "topic", "bias", "factual_reporting", "mbfc_credibility_rating",
            "tags", "topic_alignment_score", "keyword_relevance_score",
            "confidence_score", "overall_match_explanation",
            "extracted_article_topics", "extracted_article_keywords"
        ]
        select_fields.extend(metadata_fields)

        select_clause = ", ".join(select_fields)

        stmt = text(f"""
            SELECT {select_clause}
            FROM articles
            WHERE uri IN ({placeholders})
        """)

        result = conn.execute(stmt, params)

        response = {
            "ids": [],
            "metadatas": [],
            "documents": [],
            "embeddings": []
        }

        for row in result.mappings():
            response["ids"].append(row["uri"])

            if "metadatas" in include:
                metadata = {}
                for field in metadata_fields:
                    value = row.get(field)
                    if value is not None:
                        metadata[field] = value
                response["metadatas"].append(metadata)

            if "documents" in include:
                # Use summary as document text
                response["documents"].append(row.get("summary") or "")

            if "embeddings" in include:
                embedding = row.get("embedding")
                if embedding:
                    # Parse pgvector format '[0.1,0.2,...]' to list
                    if isinstance(embedding, str):
                        embedding = [float(x) for x in embedding.strip('[]').split(',')]
                    response["embeddings"].append(embedding)
                else:
                    response["embeddings"].append(None)

        logger.debug("get_by_ids: Fetched %d articles out of %d requested", len(response["ids"]), len(ids))
        return response

    except Exception as exc:
        logger.error("get_by_ids failed: %s", exc)
        # CRITICAL FIX: Rollback any failed transaction
        if conn is not None:
            try:
                conn.rollback()
                logger.debug("Rolled back failed get_by_ids transaction")
            except Exception as rollback_error:
                logger.error("Rollback failed for get_by_ids: %s", rollback_error)
        return {"ids": [], "metadatas": [], "documents": [], "embeddings": []}


async def get_by_ids_async(
    ids: List[str],
    include: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Async wrapper for get_by_ids.

    Args:
        ids: List of article URIs to fetch
        include: List of fields to include

    Returns:
        Dictionary with ids, metadatas, documents, embeddings
    """
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, get_by_ids, ids, include)


def delete_embeddings(ids: List[str]) -> int:
    """Delete embeddings for articles by their URIs.

    This sets the embedding column to NULL rather than deleting the article,
    matching the original ChromaDB behavior where deleting from the vector
    store didn't affect the relational database.

    Args:
        ids: List of article URIs to delete embeddings for

    Returns:
        Number of articles affected
    """
    if not ids:
        return 0

    conn = None
    try:
        db = get_database_instance()
        conn = db._temp_get_connection()

        placeholders = ", ".join(f":id{i}" for i in range(len(ids)))
        params = {f"id{i}": uri for i, uri in enumerate(ids)}

        stmt = text(f"""
            UPDATE articles
            SET embedding = NULL
            WHERE uri IN ({placeholders})
        """)

        result = conn.execute(stmt, params)
        conn.commit()

        affected = result.rowcount
        logger.info("Deleted embeddings for %d articles", affected)
        return affected

    except Exception as exc:
        logger.error("delete_embeddings failed: %s", exc)
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        return 0
    finally:
        if conn:
            conn.close()


def count_embeddings() -> int:
    """Count the number of articles with embeddings.

    Returns:
        Number of articles with non-null embeddings
    """
    conn = None
    try:
        db = get_database_instance()
        conn = db._temp_get_connection()

        result = conn.execute(text(
            "SELECT COUNT(*) FROM articles WHERE embedding IS NOT NULL"
        ))
        count = result.scalar() or 0
        return count

    except Exception as exc:
        logger.error("count_embeddings failed: %s", exc)
        return 0
    finally:
        if conn:
            conn.close()


def check_pgvector_health() -> Dict[str, Any]:
    """Check pgvector health and return status information.

    Returns:
        Dictionary with health status
    """
    health_status = {
        "healthy": False,
        "extension_installed": False,
        "articles_with_embeddings": 0,
        "total_articles": 0,
        "error": None
    }

    conn = None
    try:
        db = get_database_instance()
        conn = db._temp_get_connection()

        # Check if pgvector extension is installed
        result = conn.execute(text("SELECT * FROM pg_extension WHERE extname = 'vector'"))
        if result.first():
            health_status["extension_installed"] = True

        # Count articles with embeddings
        result = conn.execute(text("""
            SELECT
                COUNT(*) FILTER (WHERE embedding IS NOT NULL) as with_embeddings,
                COUNT(*) as total
            FROM articles
        """))
        row = result.first()
        if row:
            health_status["articles_with_embeddings"] = row[0]
            health_status["total_articles"] = row[1]

        health_status["healthy"] = True
        logger.info("pgvector health check passed")

    except Exception as exc:
        health_status["error"] = str(exc)
        logger.error(f"pgvector health check failed: {exc}")
        # CRITICAL FIX: Rollback any failed transaction
        if conn is not None:
            try:
                conn.rollback()
                logger.debug("Rolled back failed pgvector health check transaction")
            except Exception as rollback_error:
                logger.error("Rollback failed for pgvector health check: %s", rollback_error)

    return health_status
