"""An article a group approved is not sent through the pipeline again in the same run.

One article often matches several keywords of a group. Each keyword used to
run the whole ingest pipeline over it: on bugfixing, 2,248 of about 9,800
passes in 24 hours (1 Dec 2026) were repeats of an article already approved.

The database and the pipeline are fakes. What is checked is the monitor's own
decision about which articles go to the pipeline for each keyword.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone

from app.collectors.contracts import CollectionResult
from app.services.collection_runs import Checkpoint
from app.tasks import keyword_monitor as km

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)
SHARED = "https://x.test/shared"


class Facade:
    def __init__(self, keywords, aliases=None):
        self.keywords = keywords
        self.aliases = aliases or {}

    def get_monitored_keywords_by_group_id(self, gid):
        return [k for k in self.keywords if k["group_id"] == gid]

    def get_monitored_keywords(self):
        return list(self.keywords)

    def get_monitored_keywords_for_topic(self, args):
        return [k["keyword"] for k in self.keywords]

    def article_exists(self, args):
        return False

    def create_article(self, exists, url, article, topic, kid):
        article["_stored_uri"] = self.aliases.get(url, url)
        return True, False, True

    def __getattr__(self, name):
        return lambda *a, **k: None


class Db:
    def __init__(self, facade):
        self.facade = facade


class Collector:
    """Returns the URLs listed for each keyword."""
    requests_today = 0

    def __init__(self, by_keyword):
        self.by_keyword = by_keyword

    async def collect(self, query, topic, **kw):
        return CollectionResult.ok([{"url": u, "title": "t", "source": "x.test", "summary": "s"}
                                    for u in self.by_keyword.get(query.strip('"'), [])])


def _keyword(kid, text, group=1):
    return {"id": kid, "keyword": text, "last_checked": None, "topic": f"T{group}",
            "group_id": group, "group_name": f"g{group}"}


def _monitor(monkeypatch, keywords, by_keyword, approve=lambda uri: True, aliases=None):
    """A monitor whose pipeline records each batch it is given and 'approves'
    the stored URIs that ``approve`` accepts."""
    monkeypatch.setattr(km, "claim_interval",
                        lambda db, provider, scope, *, lookback, **kw:
                        Checkpoint(provider, scope, NOW - lookback, NOW, None, None, 1))
    monkeypatch.setattr(km, "commit_interval", lambda *a, **k: True)
    monkeypatch.setattr(km, "record_run", lambda *a, **k: None)
    monkeypatch.setenv("COLLECTION_FOLLOWUP_ROUNDS", "0")
    m = object.__new__(km.KeywordMonitor)
    m.db = Db(Facade(keywords, aliases))
    m.collector = Collector(by_keyword)
    m.collectors = {"newsfirehose": m.collector}
    m.country = None
    m.language = "en"
    m.search_date_range = 7
    m.page_size = 10
    m.search_fields = None
    m.sort_by = "publishedAt"
    m._group_relevance_threshold = None
    m._group_context_applied = True
    m.passes, m.tagged = [], []

    async def pipeline(articles, topic, keywords, **kw):
        m.passes.append((kw["group_id"], kw["collection_query"], [km.stored_uri(a) for a in articles]))
        return {"success": True, "processed": len(articles), "saved": 0, "errors": []}

    def approved_since(group_id, articles, since):
        return [u for u in (km.stored_uri(a) for a in articles) if approve(u)]

    def tag_repeats(articles):
        m.tagged.extend((km.stored_uri(a), tuple(a.get("_matched_keywords") or [])) for a in articles)

    monkeypatch.setattr(m, "auto_ingest_pipeline", pipeline, raising=False)
    monkeypatch.setattr(m, "_approved_since", approved_since, raising=False)
    monkeypatch.setattr(m, "_tag_repeat_articles", tag_repeats, raising=False)
    monkeypatch.setattr(m, "should_auto_ingest", lambda *a: True, raising=False)
    monkeypatch.setattr(m, "_filter_by_source_country", lambda arts, kw: arts, raising=False)
    return m


def run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


def test_second_keyword_skips_an_article_the_first_one_got_approved(monkeypatch):
    m = _monitor(monkeypatch, [_keyword(1, "alpha"), _keyword(2, "beta")],
                 {"alpha": [SHARED], "beta": [SHARED, "https://x.test/new"]})
    run(m.check_keywords(group_id=1))
    assert m.passes == [(1, "alpha", [SHARED]), (1, "beta", ["https://x.test/new"])]


def test_skipped_article_still_gets_the_later_search_term_as_a_tag(monkeypatch):
    m = _monitor(monkeypatch, [_keyword(1, "alpha"), _keyword(2, "beta")],
                 {"alpha": [SHARED], "beta": [SHARED]})
    run(m.check_keywords(group_id=1))
    assert m.passes == [(1, "alpha", [SHARED])]
    assert m.tagged == [(SHARED, ("beta",))]


def test_article_that_was_not_approved_is_tried_again(monkeypatch):
    """A failed relevance check or analysis leaves no approval, so the next
    keyword that finds the article sends it through again."""
    m = _monitor(monkeypatch, [_keyword(1, "alpha"), _keyword(2, "beta")],
                 {"alpha": [SHARED], "beta": [SHARED]}, approve=lambda uri: False)
    run(m.check_keywords(group_id=1))
    assert m.passes == [(1, "alpha", [SHARED]), (1, "beta", [SHARED])]
    assert m.tagged == []


def test_a_second_group_still_scores_the_article_itself(monkeypatch):
    """An all-groups run: group 2 has its own topic and its own verdict."""
    m = _monitor(monkeypatch, [_keyword(1, "alpha", group=1), _keyword(2, "beta", group=2)],
                 {"alpha": [SHARED], "beta": [SHARED]})
    run(m.check_keywords())
    assert m.passes == [(1, "alpha", [SHARED]), (2, "beta", [SHARED])]


def test_a_tracking_variant_of_the_same_article_is_a_repeat(monkeypatch):
    variant = SHARED + "?utm_source=feed"
    m = _monitor(monkeypatch, [_keyword(1, "alpha"), _keyword(2, "beta")],
                 {"alpha": [SHARED], "beta": [variant]}, aliases={variant: SHARED})
    run(m.check_keywords(group_id=1))
    assert m.passes == [(1, "alpha", [SHARED])]
    assert m.tagged == [(SHARED, ("beta",))]


class _Conn:
    def __init__(self, tags):
        self.tags = dict(tags)
        self.committed = False

    def execute(self, statement, params):
        sql = str(statement)
        if sql.lstrip().startswith("SELECT"):
            class R:
                def first(_self, uri=params["u"]):
                    return (self.tags[uri],) if uri in self.tags else None
            return R()
        self.tags[params["u"]] = params["t"]

    def commit(self):
        self.committed = True

    def close(self):
        pass


def test_tagging_adds_the_term_once_and_leaves_unapproved_rows_alone():
    conn = _Conn({"u1": "ai,soc", "u2": "Beta,ai", "u3": None})
    m = object.__new__(km.KeywordMonitor)
    m.db = type("D", (), {"_temp_get_connection": lambda self: conn})()
    changed = m._tag_repeat_articles([
        {"url": "u1", "_matched_keywords": ["beta"]},
        {"url": "u2", "_matched_keywords": ["beta"]},        # already tagged, other case
        {"url": "u3", "_matched_keywords": ["beta"]},        # approved, no tags yet
        {"url": "missing", "_matched_keywords": ["beta"]},   # no approved row
        {"url": "u1", "_matched_keywords": []},
    ])
    assert changed == 2 and conn.committed
    assert conn.tags == {"u1": "ai,soc,beta", "u2": "Beta,ai", "u3": "beta"}
