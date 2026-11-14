"""The door to a market (app/services/market_admission.py): an article that
was not collected for the market is asked whether it is about it before it is
written, once, and a refused or unanswered article is not written."""
from app.services import market_admission as door

TOPIC = "Market Monitoring SOC Automation"


class _Result:
    def __init__(self, rows=(), scalar=None): self._rows, self._scalar = list(rows), scalar
    def fetchall(self): return self._rows
    def scalar(self): return self._scalar


class _Conn:
    def __init__(self, held=(), refused=(), config=None):
        self.held, self.refused, self.config = set(held), set(refused), config or {}
        self.writes = []
    def execute(self, stmt, params=None):
        sql = str(stmt)
        if "SELECT config FROM bw_markets" in sql: return _Result(scalar=self.config)
        if "FROM bw_market_articles" in sql and sql.strip().startswith("SELECT"): return _Result([(u,) for u in self.held])
        if "FROM bw_market_refusals" in sql: return _Result([(u,) for u in self.refused])
        self.writes.append((sql, params)); return _Result()


def _door(conn, answers, **kw):
    asked = []
    def asker(title, summary, about, vendor=None):
        asked.append(title if vendor is None else (title, vendor))
        p = answers.get(title)
        if p is None:
            return None
        return {"accepted": p >= 0.5, "score": p, "threshold": 0.5, "engine": door.ENGINE}
    d = door.Door(conn, 2, TOPIC, asker=asker, **kw)
    d._about = "the AI in the SOC market"
    return d, asked


def _row(uri, title, topic="AI and Machine Learning", bias=None):
    return {"uri": uri, "title": title, "summary": "", "topic": topic, "bias_source": bias}


def test_an_article_collected_for_the_market_is_not_asked():
    d, asked = _door(_Conn(), {})
    assert d.admits(_row("u1", "Torq ships agents", topic=TOPIC), "phrase") is True
    assert asked == []


def test_an_article_ingest_rejected_for_the_markets_own_topic_is_refused_unasked():
    conn = _Conn()
    d, asked = _door(conn, {})
    row = dict(_row("u1", "Massive Microsoft 365 outage", topic=TOPIC), decided=False)
    assert d.admits(row, "phrase") is False and d.last == "refused"
    assert asked == []
    assert any("INSERT INTO bw_market_refusals" in sql and p["engine"] == door.INGEST_ENGINE for sql, p in conn.writes)
    assert d.admits(dict(_row("u2", "Torq ships agents", topic=TOPIC), decided=True), "phrase") is True


def test_an_article_accepted_under_a_lowered_floor_is_asked():
    d, asked = _door(_Conn(), {"Binance hit by cyberattack": 0.04, "SOAR vs AI agents in your SOC": 0.9})
    low = lambda u, t: dict(_row(u, t, topic=TOPIC), decided=True, alignment=0.30)
    assert d.admits(low("b", "Binance hit by cyberattack"), "phrase") is False
    assert d.admits(low("s", "SOAR vs AI agents in your SOC"), "phrase") is True
    assert d.admits(dict(_row("h", "Scored well", topic=TOPIC), decided=True, alignment=0.85), "phrase") is True
    assert asked == ["Binance hit by cyberattack", "SOAR vs AI agents in your SOC"]


def test_a_vendors_own_linkedin_post_is_not_asked_here():
    d, asked = _door(_Conn(), {})
    assert d.admits(_row("u1", "We launched", topic="Torq - Brand Watch", bias="vendor:linkedin"), "phrase") is True
    assert asked == []


def test_an_outside_article_is_asked_and_a_no_keeps_it_out():
    conn = _Conn()
    d, asked = _door(conn, {"Amazon's Ring launches flying camera, autonomous security robot": 0.02,
                            "Clone Systems adds private AI to its managed SOC": 0.97})
    assert d.admits(_row("ring", "Amazon's Ring launches flying camera, autonomous security robot"), "phrase") is False
    assert d.admits(_row("clone", "Clone Systems adds private AI to its managed SOC"), "phrase") is True
    assert d.counts["refused"] == 1 and d.counts["admitted"] == 1
    assert any("INSERT INTO bw_market_refusals" in sql and p["uri"] == "ring" for sql, p in conn.writes)
    assert "clone" in d.verdicts and "ring" not in d.verdicts
    d.stamp("clone")
    assert any("UPDATE bw_market_articles" in sql and p["uri"] == "clone" for sql, p in conn.writes)


def test_naming_a_tracked_vendor_is_not_enough():
    d, asked = _door(_Conn(), {"Microsoft apologises for global outage": 0.03})
    assert d.admits(_row("ms", "Microsoft apologises for global outage"), "vendor_name", vendor="Microsoft") is False
    assert asked == [("Microsoft apologises for global outage", "Microsoft")]   # asked with the vendor in view


def test_the_vendor_question_counts_company_news():
    q = door.vendor_questions("the AI in the SOC market")["on_market"]["criteria"]
    assert "funding round" in q["true"] and "outage" in q["false"]


def test_an_article_is_asked_once_in_its_life():
    d, asked = _door(_Conn(held={"in"}, refused={"out"}), {})
    assert d.admits(_row("in", "Already admitted"), "phrase") is True
    assert d.admits(_row("out", "Already refused"), "phrase") is False
    assert asked == [] and d.counts["already_refused"] == 1


def test_no_answer_means_not_admitted_and_asked_again_next_time():
    conn = _Conn()
    d, _ = _door(conn, {})
    assert d.admits(_row("u1", "The model is down"), "phrase") is False
    assert d.counts["unanswered"] == 1 and d.last == "later"
    assert not any("bw_market_refusals" in sql for sql, _ in conn.writes)


def test_the_ask_limit_leaves_the_rest_for_the_next_scan():
    d, asked = _door(_Conn(), {"a": 0.9, "b": 0.9}, ask_limit=1)
    assert d.admits(_row("a", "a"), "phrase") is True
    assert d.admits(_row("b", "b"), "phrase") is False
    assert asked == ["a"] and d.counts["waiting"] == 1 and d.last == "later"


def test_a_market_can_switch_the_door_off():
    d, asked = _door(_Conn(config={"post_relevance": False}), {})
    assert d.admits(_row("u1", "Anything"), "phrase") is True
    assert asked == []
