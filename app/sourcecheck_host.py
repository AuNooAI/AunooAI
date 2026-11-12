"""The monolith's implementation of :class:`app.sourcecheck.host.Host`.

This file is the only place the source-check package meets the monolith:
article lookup through ``articles`` and ``article_url_aliases``, stored
text from ``raw_articles.raw_markdown``, the shared quota ledger, a model
call through the LiteLLM alias resolver, Jev through ``typesafe_client``,
and the fetch routes (direct, Firecrawl, Bright Data MCP). The saas tree
has its own copy of this file against its own tables; the package itself
is identical in both.

Nothing in the product imports this module yet. The CLI and the shadow
runner do (spec, section 6: standalone first).
"""
from __future__ import annotations

import os
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from app.sourcecheck.fetchers import BlueskyFetcher, CallableFetcher, DirectFetcher, StoredFetcher
from app.sourcecheck.host import ArticleRef
from app.sourcecheck.store import SqlStore


def _dsn() -> str:
    user, pw = os.getenv("DB_USER", ""), os.getenv("DB_PASSWORD", "")
    host, port, name = os.getenv("DB_HOST", "localhost"), os.getenv("DB_PORT", "5432"), os.getenv("DB_NAME", "")
    return f"postgresql+asyncpg://{user}:{pw}@{host}:{port}/{name}"


class MonolithHost:
    site: str

    def __init__(self, *, dsn: Optional[str] = None, store_dsn: Optional[str] = None):
        """``dsn`` is where articles and stored text are read; ``store_dsn`` is where
        the source-check tables live. They differ only for a shadow run over another
        tenant's data (read wiley_pilot, write bugfixing); by default both are this
        tenant's database."""
        from dotenv import find_dotenv, load_dotenv  # the services load .env the same way
        load_dotenv(find_dotenv(usecwd=True))
        from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
        read = dsn or os.getenv("SOURCECHECK_READ_DSN") or _dsn()
        store = store_dsn or os.getenv("SOURCECHECK_DSN") or _dsn()
        self.site = store.rsplit("/", 1)[-1].split("?")[0] or os.getenv("DB_NAME", "monolith")
        self.read_site = read.rsplit("/", 1)[-1].split("?")[0]
        self._engine = create_async_engine(read, pool_size=4, max_overflow=4)
        self._sessions = async_sessionmaker(self._engine, expire_on_commit=False)
        if store == read:
            self._store_sessions = self._sessions
        else:
            self._store_engine = create_async_engine(store, pool_size=4, max_overflow=4)
            self._store_sessions = async_sessionmaker(self._store_engine, expire_on_commit=False)
        self._store = SqlStore(self._store_sessions)
        self._schema_cache = None

    # ── articles ──
    async def _schema(self) -> Dict[str, bool]:
        """Which optional tables and columns this tenant has. Tenants sit at different
        schema versions: the canonical-URL column and the alias table arrived with the
        ingest branch, and only the Wiley tenants hold ``wiley_source_captures``."""
        if self._schema_cache is None:
            import sqlalchemy as sa
            async with self._sessions() as s:
                col = (await s.execute(sa.text(
                    "SELECT 1 FROM information_schema.columns WHERE table_name = 'articles' AND column_name = 'canonical_url'"))).scalar()
                tabs = {r[0] for r in (await s.execute(sa.text(
                    "SELECT table_name FROM information_schema.tables WHERE table_name IN ('article_url_aliases', 'wiley_source_captures')"))).all()}
            self._schema_cache = {"canonical_url": col is not None, "aliases": "article_url_aliases" in tabs,
                                  "wiley_captures": "wiley_source_captures" in tabs}
        return self._schema_cache

    async def lookup_article(self, canonical_url: str, variants: List[str]) -> Optional[ArticleRef]:
        import sqlalchemy as sa
        sch = await self._schema()
        params: Dict[str, Any] = {"v": variants}
        where = "uri = ANY(:v)"
        if sch["canonical_url"]:
            where += " OR canonical_url = :c"
            params["c"] = canonical_url
        q = f"SELECT uri, title, summary, publication_date, 'uri' AS how FROM articles WHERE {where}"
        if sch["aliases"]:
            params["c"] = canonical_url
            q += (" UNION ALL SELECT a.uri, a.title, a.summary, a.publication_date, 'alias' FROM article_url_aliases al "
                  "JOIN articles a ON a.uri = al.article_uri WHERE al.url = ANY(:v) OR al.canonical_url = :c")
        q += " LIMIT 1"
        async with self._sessions() as s:
            row = (await s.execute(sa.text(q), params)).mappings().first()
        if not row:
            return None
        how = "uri" if row["how"] == "uri" and row["uri"] in variants else ("canonical" if row["how"] == "uri" else "alias")
        return ArticleRef(id=row["uri"], url=row["uri"], title=row["title"], summary=row["summary"],
                          published=str(row["publication_date"]) if row["publication_date"] else None, matched_by=how)

    async def stored_text(self, article: ArticleRef) -> Optional[str]:
        """The page text we already hold: ``raw_articles.raw_markdown``, else on a Wiley
        tenant the newest clean row of ``wiley_source_captures`` for the same URL."""
        import sqlalchemy as sa
        sch = await self._schema()
        async with self._sessions() as s:
            txt = (await s.execute(sa.text("SELECT raw_markdown FROM raw_articles WHERE uri = :u"),
                                   {"u": article.id})).scalar()
            if not (txt or "").strip() and sch["wiley_captures"]:
                txt = (await s.execute(sa.text(
                    "SELECT text FROM wiley_source_captures WHERE uri = :u AND error IS NULL AND text IS NOT NULL "
                    "AND chars > 500 ORDER BY captured_at DESC LIMIT 1"), {"u": article.id})).scalar()
        return txt

    # ── storage, quota ──
    def store(self):
        return self._store

    def reserve(self, provider: str) -> Optional[str]:
        try:
            from app.services.shared_ledger import get_ledger
            res = get_ledger().reserve(provider, os.getenv("BRIGHTDATA_MCP_TOKEN") if provider == "brightdata_web"
                                       else os.getenv("FIRECRAWL_API_KEY") if provider == "firecrawl"
                                       else "sourcecheck", tenant=self.site)
        except Exception as e:  # noqa: BLE001
            return f"ledger unavailable: {type(e).__name__}"   # unmeasured is never clean
        return None if res.ok else f"{provider} budget spent ({res.reason})"

    # ── fetch routes ──
    def fetchers(self) -> List[Any]:
        routes: List[Any] = [StoredFetcher(self), BlueskyFetcher(), DirectFetcher()]

        async def firecrawl(url: str) -> Dict[str, Any]:
            from app.services import firecrawl_fetch
            if not firecrawl_fetch.available():
                return {"skipped": True, "error": "firecrawl not configured"}
            got = await firecrawl_fetch.fetch_raw(url, counted=True)
            if got is None:
                return {"error": "firecrawl returned no page", "retryable": True}
            status, raw = got
            return {"status": status, "html": raw}

        async def brightdata(url: str) -> Dict[str, Any]:
            from app.services import brightdata_web
            if not brightdata_web.configured():
                return {"skipped": True, "error": "bright data not configured"}
            got = await brightdata_web.fetch_page(url, max_chars=65_000)
            if got.get("error"):
                return {"error": got["error"], "retryable": "timed out" in str(got["error"])}
            return {"markdown": got.get("text") or "", "cap": 65_000}

        routes.append(CallableFetcher("firecrawl", firecrawl,
                                      is_available=lambda: bool(os.getenv("FIRECRAWL_API_KEY")), host=self))
        routes.append(CallableFetcher("brightdata", brightdata,
                                      is_available=lambda: bool(os.getenv("BRIGHTDATA_MCP_TOKEN")), host=self))
        return routes

    def setting(self, key: str, default: Any = None) -> Any:
        return os.getenv(key, default)

    async def reputation(self, urls: List[str]) -> Optional[Dict[str, Any]]:
        """The outlet's Source and Owner stations from the saas trust service, for one URL.
        None when the saas Skills link is not configured (the enricher says unchecked)."""
        try:
            from app.mcp_access import config as mcp_config, trust_tools
            configured = mcp_config.saas_skills_configured()
        except (ImportError, AttributeError):   # a tenant without the saas trust bridge
            return None
        if not configured or not urls:
            return None
        try:
            payload = await trust_tools._post("get_trust_signals_for_urls", {"urls": urls[:1], "window_hours": 72})
        except Exception as e:  # noqa: BLE001
            return {"error": f"{type(e).__name__}: {str(e)[:120]}"}
        for entry in (payload.get("data") or {}).get("articles") or []:
            stations = {s.get("key"): s for s in entry.get("signals") or []}
            return {"source": stations.get("source"), "owner": stations.get("owner"), "in_corpus": entry.get("in_corpus"),
                    "rated_by": mcp_config.saas_skills_url().split("//")[-1]}
        return {"error": "no entry for the url"}

    async def ai_tells(self, text: str) -> Optional[Dict[str, Any]]:
        """The house AI-tells detector over the page body. None when not installed."""
        try:
            from humanize_mcp.detection import compute_readability, detect_ai_tells
        except ImportError:
            return None
        import asyncio as _asyncio
        from app.sourcecheck.extract import (MARKUP_TELLS, ORIGIN_MIN_KINDS, ORIGIN_MIN_TELLS, ORIGIN_MIN_WORDS,
                                             PAGE_STYLE_TELLS, prose_for_tells)
        body = prose_for_tells((text or "")[:60_000])
        skipped = MARKUP_TELLS | PAGE_STYLE_TELLS

        def _scan():
            tells = [t for t in detect_ai_tells(body) if (t.get("tell_type") or "") not in skipped]
            readability = compute_readability(body)
            words = int(readability.get("word_count") or 0)
            density = round(len(tells) * 1000.0 / words, 2) if words else 0.0
            by_type: Dict[str, int] = {}
            for t in tells:
                k = t.get("tell_type") or "unknown"
                by_type[k] = by_type.get(k, 0) + 1
            out = {"tell_count": len(tells), "words": words, "tells_per_1000_words": density, "by_type": by_type}
            if words < ORIGIN_MIN_WORDS:
                return {**out, "verdict": "unchecked",
                        "why": f"Only {words} words of body text: too short to judge."}
            if not tells or density <= 1.0:
                verdict = "clean"
            elif density > 3.0 and len(tells) >= ORIGIN_MIN_TELLS and len(by_type) >= ORIGIN_MIN_KINDS:
                verdict = "rewrite"
            else:
                verdict = "acceptable"
            return {**out, "verdict": verdict}
        return await _asyncio.to_thread(_scan)

    def jev(self, state: Any, questions: Dict[str, Any], *, use_case: str) -> Optional[Dict[str, Any]]:
        """Optional: used only by the ``jev_paraphrase`` method when a policy enables it (a side reading)."""
        from app.services import typesafe_client
        if not typesafe_client.is_configured():
            return None
        return typesafe_client.system_one(state, questions, use_case=use_case)
