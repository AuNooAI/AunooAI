"""What the package needs from the application it runs in, and nothing more.
None of the required methods calls a model. A host MAY offer ``jev(state,
questions, use_case=)``; only the optional ``jev_paraphrase`` method uses it,
and only when a policy enables that method; its reading never enters a verdict.

The package imports no product code. Each application implements this
protocol once (the monolith in ``app/sourcecheck_host.py``, saas in its
own tree) and passes an instance to every call. Tests use :class:`FakeHost`,
which serves fixture pages and keeps rows in memory. A third application
adopts the package by implementing these methods.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, runtime_checkable


@dataclass
class ArticleRef:
    id: Any                           # the application's key (uri on the monolith, int on saas)
    url: str
    title: Optional[str] = None
    summary: Optional[str] = None
    published: Optional[str] = None   # the article's publication date as stored, any shape
    matched_by: str = "uri"           # uri | canonical | alias


@runtime_checkable
class Host(Protocol):
    site: str

    async def lookup_article(self, canonical_url: str, variants: List[str]) -> Optional[ArticleRef]: ...
    async def stored_text(self, article: ArticleRef) -> Optional[str]: ...
    def store(self) -> Any: ...                                   # a sourcecheck.store.Store
    def reserve(self, provider: str) -> Optional[str]: ...         # None when allowed, else the reason
    def fetchers(self) -> List[Any]: ...                           # sourcecheck.fetchers.Fetcher, in order
    def setting(self, key: str, default: Any = None) -> Any: ...


# ── a host for tests and the CLI's dry mode ───────────────────────────────

@dataclass
class FakeHost:
    """Fixture pages by URL and an in-memory store."""
    site: str = "test"
    articles: Dict[str, ArticleRef] = field(default_factory=dict)     # canonical url → ref
    texts: Dict[Any, str] = field(default_factory=dict)              # article id → stored text
    pages: Dict[str, Dict[str, Any]] = field(default_factory=dict)   # url → {status, html|markdown, final_url}
    settings: Dict[str, Any] = field(default_factory=dict)
    denied_providers: Dict[str, str] = field(default_factory=dict)
    jev_answers: List[Optional[Dict[str, Any]]] = field(default_factory=list)   # scripted, for the optional model method
    reputations: Dict[str, Dict[str, Any]] = field(default_factory=dict)     # url → source/owner stations, for the enricher
    tells: Dict[str, Dict[str, Any]] = field(default_factory=dict)           # body prefix → detector result
    _store: Any = None

    async def lookup_article(self, canonical_url: str, variants: List[str]) -> Optional[ArticleRef]:
        ref = self.articles.get(canonical_url)
        if ref:
            return ref
        for v in variants:
            if v in self.articles:
                r = self.articles[v]
                return ArticleRef(r.id, r.url, r.title, r.summary, r.published, matched_by="alias")
        return None

    async def stored_text(self, article: ArticleRef) -> Optional[str]:
        return self.texts.get(article.id)

    def store(self):
        if self._store is None:
            from app.sourcecheck.store import MemoryStore
            self._store = MemoryStore()
        return self._store

    def reserve(self, provider: str) -> Optional[str]:
        return self.denied_providers.get(provider)

    def fetchers(self) -> List[Any]:
        from app.sourcecheck.fetchers import DirectFetcher, StoredFetcher

        async def transport(url: str, timeout: float, max_bytes: int):
            page = self.pages.get(url)
            if page is None:
                raise ConnectionError("no such fixture page")
            if "exception" in page:
                raise page["exception"]
            return (page.get("status", 200), page.get("final_url", url), page.get("html"), page.get("markdown"),
                    page.get("headers", {}))

        return [StoredFetcher(self), DirectFetcher(transport=transport, guard=lambda u: (True, ""))]

    def setting(self, key: str, default: Any = None) -> Any:
        return self.settings.get(key, default)

    def jev(self, state, questions, *, use_case):
        """Optional. Only the ``jev_paraphrase`` method calls it, and only when a policy enables it."""
        return self.jev_answers.pop(0) if self.jev_answers else None

    async def reputation(self, urls):
        """Optional. Scripted Source/Owner stations per URL, for the mbfc_reputation enricher."""
        return self.reputations.get(urls[0]) if urls else None

    async def ai_tells(self, text):
        """Optional. Scripted detector result by the body's first 40 characters, for the ai_tells enricher."""
        return self.tells.get((text or "")[:40])


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
