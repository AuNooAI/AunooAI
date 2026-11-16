"""The door to a market (app/services/market_admission.py): an article that
was not collected for the market is asked whether it is about it before it is
written, once, and a refused or unanswered article is not written."""
from app.services import market_admission as door

TOPIC = "Market Monitoring SOC Automation"


class _Result:
    rowcount = 1
    def __init__(self, rows=(), scalar=None): self._rows, self._scalar = list(rows), scalar
    def fetchall(self): return self._rows
    def scalar(self): return self._scalar
    def mappings(self): return self
    def all(self): return self._rows


class _Conn:
    def __init__(self, held=(), refused=(), config=None, vendors=()):
        self.held, self.refused, self.config = set(held), set(refused), config or {}
        # (brand_id, name, description[, registry line, owner])
        self.vendors = [tuple(v) + (None, None) * (len(v) == 3) for v in vendors]
        self.writes = []
    def execute(self, stmt, params=None):
        sql = str(stmt)
        if "SELECT config FROM bw_markets" in sql: return _Result(scalar=self.config)
        if "bw_vendor_snapshots" in sql:   # market_post_relevance.vendor_about
            return _Result([{"brand_id": i, "brand_desc": d, "linkedin": None, "crunchbase": None}
                            for i, _, d, _, _ in self.vendors])
        if "FROM bw_market_brands mb JOIN bw_brands b" in sql:
            return _Result([(i, n, line, owner) for i, n, _, line, owner in self.vendors])
        if "bw_vendor_identifiers" in sql or "brand_keywords" in sql: return _Result([])
        if "FROM bw_market_articles" in sql and sql.strip().startswith("SELECT"): return _Result([(u,) for u in self.held])
        if "FROM bw_market_refusals" in sql: return _Result([(u,) for u in self.refused])
        self.writes.append((sql, params)); return _Result()


def _door(conn, answers, **kw):
    asked = []
    def asker(title, summary, about, vendor=None):
        asked.append(title if vendor is None else (title, dict(vendor)))
        p = answers.get(title)
        if p is None:
            return None
        return {"accepted": p >= 0.5, "score": p, "threshold": 0.5, "engine": door.ENGINE}
    d = door.Door(conn, 2, TOPIC, asker=asker, **kw)
    d._about = "the AI in the SOC market"
    return d, asked


def _row(uri, title, topic="AI and Machine Learning", bias=None):
    return {"uri": uri, "title": title, "summary": "", "topic": topic, "bias_source": bias}


def test_an_article_collected_for_the_market_is_asked_like_any_other():
    # Whatever the collection step scored it: a high score does not admit it
    # and a rejection does not refuse it.
    conn = _Conn()
    d, asked = _door(conn, {"Torq ships agents": 0.9, "Massive Microsoft 365 outage": 0.03,
                            "Nebulock Raises $25M Series A": 0.97})
    assert d.admits(dict(_row("u1", "Torq ships agents", topic=TOPIC), decided=True, alignment=0.85), "phrase") is True
    assert d.admits(dict(_row("u2", "Massive Microsoft 365 outage", topic=TOPIC), decided=True, alignment=0.85), "phrase") is False
    assert d.admits(dict(_row("u3", "Nebulock Raises $25M Series A", topic=TOPIC), decided=False, alignment=0.1), "phrase") is True
    assert asked == ["Torq ships agents", "Massive Microsoft 365 outage", "Nebulock Raises $25M Series A"]
    assert not any(p.get("engine") == door.INGEST_ENGINE for sql, p in conn.writes if p)


def test_an_article_tied_to_a_vendor_gets_the_vendor_question_on_any_route(monkeypatch):
    from app.services import market_corpus as mc
    monkeypatch.setattr(mc, "_domain_brands", lambda conn, m: {"nebulock.io": 7})
    monkeypatch.setattr(mc, "vendor_name_terms", lambda conn, m: [
        {"brand_id": 8, "vendor": "BlinkOps", "terms": ["BlinkOps"], "excludes": []}])
    d, asked = _door(_Conn(vendors=[(7, "Nebulock", "Hunt-first security operations."),
                                    (8, "BlinkOps", "Security automation.")]),
                     {"We raised our Series A": 0.9, "BlinkOps closes $50 million Series B": 0.9,
                      "Ring launches a drone": 0.02})
    assert d.admits(_row("https://www.nebulock.io/blog/series-a", "We raised our Series A", topic=TOPIC), "phrase")
    assert d.admits(_row("https://news.example/b", "BlinkOps closes $50 million Series B"), "phrase")
    assert not d.admits(_row("https://news.example/r", "Ring launches a drone"), "phrase")
    assert asked[0][1]["name"] == "Nebulock" and asked[1][1]["name"] == "BlinkOps"   # the vendor question
    assert asked[2] == "Ring launches a drone"                                        # the general one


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


MS = (7, "Microsoft", "Microsoft sells Windows, Microsoft 365, Azure and the Sentinel SIEM.")


def test_naming_a_tracked_vendor_is_not_enough():
    d, asked = _door(_Conn(vendors=[MS]), {"Microsoft apologises for global outage": 0.03})
    assert d.admits(_row("ms", "Microsoft apologises for global outage"), "vendor_name", vendor=7) is False
    # asked with the vendor, and what it says it sells, in view
    assert asked == [("Microsoft apologises for global outage", {"name": "Microsoft", "about": MS[2]})]


def test_a_vendor_with_no_description_is_asked_with_nothing_on_record():
    d, asked = _door(_Conn(vendors=[(8, "Torq", None)]), {"Torq is ISO 27001 certified": 0.9})
    assert d.admits(_row("t", "Torq is ISO 27001 certified"), "owned_page", vendor=8) is True
    assert asked[0][1] == {"name": "Torq", "about": door.NO_ABOUT}
    assert d.vendor(999) == {"name": "the company", "about": door.NO_ABOUT}   # not one of the market's


def test_the_vendor_question_counts_company_news():
    q = door.vendor_questions("the AI in the SOC market")["on_market"]["criteria"]
    assert "funding round" in q["true"] and "outage" in q["false"]


def test_ask_sends_the_vendor_and_its_description(monkeypatch):
    from app.services import typesafe_client
    sent = {}
    monkeypatch.setattr(typesafe_client, "is_configured", lambda: True)
    def system_one(state, questions, **kw):
        sent.update(state=state, questions=questions)
        return {"answers": {"on_market": {"noul": 0.9}}, "model": "stub"}
    monkeypatch.setattr(typesafe_client, "system_one", system_one)
    v = door.ask("Sekoia is ENS Alta certified", "", "the AI in the SOC market",
                 {"name": "Sekoia", "about": "x" * 5000})
    assert v["accepted"] and v["engine"] == door.ENGINE
    assert sent["state"]["vendor"]["name"] == "Sekoia" and len(sent["state"]["vendor"]["about"]) == 1200
    assert sent["questions"] == door.vendor_questions("the AI in the SOC market")
    door.ask("Ring launches a drone", "", "the AI in the SOC market")
    assert "vendor" not in sent["state"] and sent["questions"] == door.questions("the AI in the SOC market")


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


def test_a_bought_vendor_is_asked_with_its_registry_line_and_owner():
    """Runecast is tracked with dynatrace.com as its site. Its own description
    cannot say which Dynatrace pages are its product; the registry can."""
    conn = _Conn(vendors=[(46, "Runecast", "Runecast is a CNAPP for VMware.",
                           "Cyber Asset Attack Surface Management", "Dynatrace (US)"),
                          (9, "Tenable", "The exposure management company.",
                           "Exposure Assessment Platform / RBVM", None)])
    d, _ = _door(conn, {})
    assert d.vendor(46) == {"name": "Runecast", "about": "Runecast is a CNAPP for VMware.",
                            "owner": "Dynatrace (US)", "line": "Cyber Asset Attack Surface Management"}
    # A vendor that was not bought gets neither: the line alone made the
    # model refuse company news it had admitted (16 Nov 2026).
    assert d.vendor(9) == {"name": "Tenable", "about": "The exposure management company."}


def test_line_and_owner_reach_the_model(monkeypatch):
    from app.services import typesafe_client
    seen = {}
    monkeypatch.setattr(typesafe_client, "is_configured", lambda: True)
    def system_one(state, questions, **kw):
        seen.update(state=state, questions=questions)
        return {"answers": {"on_market": {"probability": 0.9}}, "model": "jev"}
    monkeypatch.setattr(typesafe_client, "system_one", system_one)
    door.ask("Vulnerability risk exposure", "", "the Exposure Management market",
             {"name": "Runecast", "about": "x", "line": "CAASM", "owner": "Dynatrace"})
    assert seen["state"]["vendor"] == {"name": "Runecast", "about": "x", "line": "CAASM", "owner": "Dynatrace"}
    assert "vendor.owner" in seen["questions"]["on_market"]["instructions"]


def _tasks(conn):
    return [p for sql, p in conn.writes if "INSERT INTO bw_review_tasks" in sql]


def test_a_vendor_article_refused_just_under_the_pass_mark_goes_to_the_review_queue():
    conn = _Conn(vendors=[(46, "Runecast", "CNAPP.", "CAASM", "Dynatrace")])
    d, _ = _door(conn, {"Surface vulnerabilities in your AI services": 0.46})
    row = {"uri": "https://x/1", "title": "Surface vulnerabilities in your AI services", "summary": ""}
    assert not d.admits(row, "owned_page", vendor=46)
    (task,) = _tasks(conn)
    assert task["k"] == door.NEAR_MISS_KIND and task["b"] == 46 and task["m"] == 2
    assert "Runecast" in task["msg"] and "https://x/1" in task["msg"]
    assert "0.46" not in task["msg"]          # the score would defeat the queue's own duplicate check


def test_a_firm_refusal_and_a_refusal_with_no_vendor_are_not_queued():
    conn = _Conn(vendors=[(46, "Runecast", "CNAPP.", "CAASM", "Dynatrace")])
    d, _ = _door(conn, {"OneAgent release notes": 0.05, "A post that names nobody": 0.47})
    assert not d.admits({"uri": "https://x/2", "title": "OneAgent release notes", "summary": ""},
                        "owned_page", vendor=46)
    assert not d.admits({"uri": "https://y/3", "title": "A post that names nobody", "summary": ""}, "phrase")
    assert _tasks(conn) == []


def test_near_miss_band():
    assert door.is_near_miss(0.40) and door.is_near_miss(0.499)
    assert not door.is_near_miss(0.39) and not door.is_near_miss(0.5) and not door.is_near_miss(None)
