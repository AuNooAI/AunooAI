"""Product complaints in adverse-media screening (brand_screening v2.3, 26 Oct 2026).

A Reddit post on 24 Sep 2026 reported a microphone fault across two Jabra
headset lines, support closing it as a feature request, and an FTC complaint
filed. No risk type covered a product fault that is widespread or escalated, so
the screener would have read it as routine negative opinion.
"""
import json
import os
import uuid

import pytest

from app.services import brand_screening as bs


def _run(coro):
    """A fresh loop: nest_asyncio (applied by other modules in the suite) makes
    asyncio.run reuse the default loop, which earlier tests close."""
    import asyncio
    loop = asyncio.new_event_loop()
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()

REDDIT_POST = (
    "WARNING: Jabra Engage & Evolve Lines Are UNFIT FOR THE WINDOWS PLATFORM - Hard-Coded 2-3s "
    "Microphone Unmute Bug. Jabra Support has consistently passed the buck. Formal legal complaints "
    "have officially been filed against GN Audio USA Inc. (Jabra) with both the Federal Trade "
    "Commission (FTC) and the Better Business Bureau (BBB).")


@pytest.mark.parametrize("text,hit", [
    (REDDIT_POST, True),
    ("Used Jabra for 15 years, got fed up with them breaking just out of warranty", True),
    ("A class action alleges the earbuds' batteries swell", True),
    ("The firmware update bricked thousands of headsets", True),
    ("Support says it's a known issue with no fix planned", True),
    ("The new Evolve3 ships with a two-year warranty and a charging stand", False),
    ("Jabra launches Evolve3 for hybrid workers", False),
])
def test_complaint_vocabulary_reaches_the_screener(text, hit):
    assert bool(bs.RISK_TRIGGER_RE.search(text)) is hit


def test_type_prompt_and_version():
    assert "product_complaint" in bs.RISK_TYPES
    assert bs.PROMPT_VERSION.startswith("v2.3")


@pytest.mark.parametrize("text,tagged", [
    ("Customers filed an FTC complaint over the microphone lag", True),
    ("Complaints lodged with trading standards over faulty chargers", True),
    ("A class action over the hinge defect was filed in California", True),
    ("Owners report a widespread fault in the left ear cup", True),
    ("My headset stopped working after a week", False),     # one person's unit
    ("Terrible customer service, still waiting for a reply", False),
])
def test_fallback_tags_escalated_or_widespread_faults_only(text, tagged):
    types = [f["risk_type"] for f in bs.keyword_risk_fallback(text)]
    assert ("product_complaint" in types) is tagged


def test_the_prompt_defines_the_type_and_its_limits(monkeypatch):
    seen = {}

    class _Model:
        async def agenerate_response(self, messages, **k):
            seen["prompt"] = messages[0]["content"]
            return '[{"risk_type": "product_complaint", "severity": "high", "confidence": 0.8, "justification": "FTC complaint filed."}]'

    import app.ai_models as am
    monkeypatch.setattr(am.LiteLLMModel, "get_instance", staticmethod(lambda name: _Model()))
    monkeypatch.setattr(am, "extract_content", lambda r: r)
    out = _run(bs.llm_detect_risks("t", REDDIT_POST, "Jabra"))
    assert out == [{"risk_type": "product_complaint", "severity": "high", "confidence": 0.8,
                    "justification": "FTC complaint filed."}]
    p = seen["prompt"]
    assert "product_complaint (a product or service fault that is widespread or escalated" in p
    assert "A single post or review about one faulty unit" in p


# ---- alert rule, against PostgreSQL in a throwaway schema -------------------

@pytest.fixture
def db():
    try:
        from dotenv import load_dotenv
        from sqlalchemy import create_engine, text
        load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
        schema = f"pctest_{uuid.uuid4().hex[:8]}"
        url = (f"postgresql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST', 'localhost')}:"
               f"{os.getenv('DB_PORT', '5432')}/{os.getenv('DB_NAME')}")
        eng = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"})
        conn = eng.connect()
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        for t in ("articles", "bw_article_risks", "bw_alert_events", "bw_finding_reviews"):
            conn.execute(text(f"CREATE TABLE {schema}.{t} (LIKE public.{t} INCLUDING ALL)"))
        conn.commit()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no sandbox: {e}")
    yield conn, text
    conn.rollback()
    conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    conn.commit()
    conn.close()


RULE = {"window_hours": 72, "medium_window_days": 7, "medium_min_sources": 2}


def _finding(conn, text, uri, severity, author=None, source="reddit.com"):
    conn.execute(text("INSERT INTO articles (uri, title, summary, news_source, publication_date, social_meta) "
                      "VALUES (:u, :t, 's', :src, '2026-10-20', CAST(:m AS jsonb))"),
                 {"u": uri, "t": f"post {uri}", "src": source,
                  "m": json.dumps({"author": author} if author else {})})
    conn.execute(text("INSERT INTO bw_article_risks (article_uri, brand_id, risk_type, severity, confidence, method, justification) "
                      "VALUES (:u, 1, 'product_complaint', :s, 0.8, 'llm', 'reading')"), {"u": uri, "s": severity})


def _store(conn, text, ev):
    from app.tasks.brand_watcher_monitor import _insert_alert_event
    return _insert_alert_event(conn, 1, "product_complaint", ev["severity"], "t", ev["body"], ev["payload"], ev["key"])


def test_an_escalated_complaint_alerts_on_its_own(db):
    conn, text = db
    from app.tasks.brand_watcher_monitor import product_complaint_events
    _finding(conn, text, "p1", "high", author="u1")
    evs = product_complaint_events(conn, 1, RULE)
    assert [e["severity"] for e in evs] == ["high"]
    assert "p1" in evs[0]["body"] and "Aunoo has not verified" in evs[0]["body"]
    assert _store(conn, text, evs[0]) and not _store(conn, text, evs[0])   # once only


def test_one_medium_post_is_quiet_two_sources_alert_once(db):
    conn, text = db
    from app.tasks.brand_watcher_monitor import product_complaint_events
    _finding(conn, text, "m1", "medium", author="alice")
    assert product_complaint_events(conn, 1, RULE) == []
    _finding(conn, text, "m2", "medium", author="alice")          # same author again
    assert product_complaint_events(conn, 1, RULE) == []
    _finding(conn, text, "m3", "medium", author="bob")
    evs = product_complaint_events(conn, 1, RULE)
    assert len(evs) == 1 and evs[0]["severity"] == "medium"
    assert "from 2 different authors or outlets" in evs[0]["body"]
    assert _store(conn, text, evs[0])
    assert product_complaint_events(conn, 1, RULE) == []          # nothing new since
    _finding(conn, text, "m4", "medium", author="carol")
    assert len(product_complaint_events(conn, 1, RULE)) == 1      # a new report re-alerts


def test_a_flagged_false_positive_does_not_count(db):
    conn, text = db
    from app.tasks.brand_watcher_monitor import product_complaint_events
    _finding(conn, text, "f1", "high")
    conn.execute(text("INSERT INTO bw_finding_reviews (article_uri, brand_id, status) VALUES ('f1', 1, 'false_positive')"))
    assert product_complaint_events(conn, 1, RULE) == []


# ---- social posts get screened (brand classification leaves them out) -------

@pytest.fixture
def sdb():
    try:
        from dotenv import load_dotenv
        from sqlalchemy import create_engine, text
        load_dotenv(os.path.join(os.path.dirname(__file__), "..", ".env"))
        schema = f"pcsoc_{uuid.uuid4().hex[:8]}"
        url = (f"postgresql://{os.getenv('DB_USER')}:{os.getenv('DB_PASSWORD')}@{os.getenv('DB_HOST', 'localhost')}:"
               f"{os.getenv('DB_PORT', '5432')}/{os.getenv('DB_NAME')}")
        eng = create_engine(url, connect_args={"options": f"-csearch_path={schema},public"})
        conn = eng.connect()
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        for t in ("articles", "bw_brands", "bw_article_risks", "bw_screening_verdicts"):
            conn.execute(text(f"CREATE TABLE {schema}.{t} (LIKE public.{t} INCLUDING ALL)"))
        conn.execute(text("INSERT INTO bw_brands (id, name, display_name, enabled, brand_keywords) VALUES "
                          "(1, 'jabra', 'Jabra', true, '[]'), (2, 'off', 'Off', false, '[]')"))
        conn.commit()
    except Exception as e:  # noqa: BLE001
        pytest.skip(f"no sandbox: {e}")
    yield conn, text
    conn.rollback()
    conn.execute(text(f"DROP SCHEMA {schema} CASCADE"))
    conn.commit()
    conn.close()


def _post(conn, text, uri, body, sentiment="Negative", topic="Brand Monitoring Jabra",
          source="reddit.com", align=0.9):
    conn.execute(text("INSERT INTO articles (uri, title, summary, news_source, topic, sentiment, "
                      "topic_alignment_score, publication_date, submission_date) "
                      "VALUES (:u, :t, :s, :src, :tp, :se, :al, to_char(NOW(), 'YYYY-MM-DD\"T\"HH24:MI:SS'), NOW()::text)"),
                 {"u": uri, "t": body[:40], "s": body, "src": source, "tp": topic, "se": sentiment, "al": align})


def test_social_posts_are_screened_once_and_only_on_brand(sdb, monkeypatch):
    conn, text = sdb
    calls = []

    async def fake_llm(title, summary, brand):
        calls.append(summary)
        return ([{"risk_type": "product_complaint", "severity": "high", "confidence": 0.8,
                  "justification": "FTC complaint filed."}] if "FTC" in summary else [])
    monkeypatch.setattr(bs, "llm_detect_risks", fake_llm)
    _post(conn, text, "s1", REDDIT_POST)                                   # screened, finding
    _post(conn, text, "s2", "My Evolve2 stopped working, very annoyed")    # screened, no finding
    _post(conn, text, "s3", "Love my new headset", sentiment="Positive")   # filter turns it away
    _post(conn, text, "s4", REDDIT_POST, align=0.1)                        # off-brand
    _post(conn, text, "s5", REDDIT_POST, source="Reuters")                 # news: classifier's job
    _post(conn, text, "s6", REDDIT_POST, topic="Brand Monitoring Off")     # brand switched off
    conn.commit()
    out = _run(bs.screen_social_posts(conn))
    assert out["screened"] == 2 and out["risk_found"] == 1
    assert len(calls) == 2
    risks = conn.execute(text("SELECT article_uri, risk_type FROM bw_article_risks")).fetchall()
    assert risks == [("s1", "product_complaint")]
    assert _run(bs.screen_social_posts(conn))["screened"] == 0      # verdicts stop repeats
    assert len(calls) == 2


def test_social_screening_respects_the_call_cap(sdb, monkeypatch):
    conn, text = sdb

    async def fake_llm(title, summary, brand):
        return []
    monkeypatch.setattr(bs, "llm_detect_risks", fake_llm)
    for i in range(5):
        _post(conn, text, f"c{i}", "headset stopped working again")
    conn.commit()
    assert _run(bs.screen_social_posts(conn, max_llm_calls=3))["screened"] == 3
    assert _run(bs.screen_social_posts(conn, max_llm_calls=3))["screened"] == 2
