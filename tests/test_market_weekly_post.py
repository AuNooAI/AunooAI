"""The weekly LinkedIn post: parsing the model's bullets, and the lines the
code writes itself."""

from datetime import date

from app.services import market_weekly_post as mwp

_INDEX = {"A1": {"uri": "u1", "title": "Launch", "vendor": "Strike48"},
          "C2": {"uri": "u2", "title": "Partner news", "source": "SecurityWeek"}}


def test_parse_keeps_cited_bullets_and_strips_ids():
    content = """- Strike48 launched an appliance — fully air-gapped. [A1]
- A bullet that cites nothing we gave it. [A9]
- No citation at all.
* Exaforce signed KDDI as a partner. [C2] [A1]
SUMMARY: The specialists shipped for specific settings."""
    bullets, summary = mwp.parse(content, _INDEX)
    assert [b["text"] for b in bullets] == [
        "Strike48 launched an appliance, fully air-gapped.",
        "Exaforce signed KDDI as a partner."]
    assert [s["id"] for s in bullets[1]["sources"]] == ["C2", "A1"]
    assert summary == "The specialists shipped for specific settings."


def _row(rank, vendor, status, last_week, move=None, weeks_at_1=0):
    return {"rank": rank, "vendor": vendor, "status": status,
            "last_week": last_week, "move": move, "weeks_at_1": weeks_at_1}


_MARKET = {"name": "AI in the SOC",
           "config": {"chart": {"title": "Agentic SOC Top {n} Movers"}}}


def test_movers_line_says_what_moved():
    rows = [_row(1, "Exaforce", "up", 2, 1), _row(2, "7AI", "down", 1, -1),
            _row(3, "Small", "up", 5, 2), _row(4, "Mars", "up", 19, 15),
            _row(5, "Qevlar", "up", 16, 11), _row(6, "Mate", "down", 3 - 0, -3),
            _row(7, "Simbian", "new", None)]
    line = mwp.movers_line(_MARKET, {"week_start": date(2026, 9, 28), "rows": rows})
    assert line == ("On the Agentic SOC Top 7 Movers, Exaforce took #1 from 7AI. "
                    "Mars climbed 15 places to #4 and Qevlar 11 to #5. "
                    "Mate fell 3 places to #6. New this week: Simbian.")


def test_hiring_line_trend(monkeypatch):
    from app.services import market_analysis as man
    monkeypatch.setattr(man, "hiring", lambda conn, m: {
        "openings": 184, "by_vendor": [
            {"vendor": "7AI", "openings": 39}, {"vendor": "Kai Security", "openings": 21},
            {"vendor": "Qevlar", "openings": 21}, {"vendor": "Other", "openings": 2}]})
    line, total = mwp.hiring_line(None, 2, 193)
    assert total == 184
    assert line == ("We count 184 open roles across the vendors we track, down from "
                    "193 a week earlier, led by 7AI (39), Kai Security (21) and Qevlar (21).")
    assert "a week earlier" not in mwp.hiring_line(None, 2, None)[0]


def test_clean_removes_dashes():
    assert mwp._clean("A — B – C .") == "A, B, C."


def test_parse_drops_a_sentence_naming_a_vendor_its_source_is_not_about():
    index = {"A2": {"uri": "u", "title": "Exaforce: Exaforce is now on the CrowdStrike Marketplace.",
                    "vendor": "Exaforce"},
             "A3": {"uri": "v", "title": "Anvilogic Federated Search Adds SentinelOne Endpoint Data",
                    "vendor": "Anvilogic"}}
    vendors = {"Exaforce", "Exabeam", "Anvilogic", "SentinelOne", "CrowdStrike"}
    content = ("- Anvilogic added SentinelOne endpoint data to its Federated Search. [A3] "
               "Exabeam is now on the CrowdStrike Marketplace. [A2]")
    bullets, _ = mwp.parse(content, index, vendors)
    assert [b["text"] for b in bullets] == [
        "Anvilogic added SentinelOne endpoint data to its Federated Search."]
    assert [s["id"] for s in bullets[0]["sources"]] == ["A3"]


def test_parse_drops_uncited_leads_and_caps_sentences():
    index = {f"A{i}": {"uri": f"u{i}", "title": f"V{i} news", "vendor": f"V{i}"} for i in range(1, 6)}
    vendors = {f"V{i}" for i in range(1, 6)}
    content = ("- Specialists signed partners. V1 signed X. [A1] V2 signed Y. [A2] "
               "V3 signed Z. [A3] V4 signed W. [A4]\n"
               "- V5 is great. Then V5 shipped. [A5]")
    bullets, _ = mwp.parse(content, index, vendors)
    assert bullets[0]["text"] == "V1 signed X. V2 signed Y. V3 signed Z."
    assert bullets[1]["text"] == "Then V5 shipped."   # uncited sentences go


def test_parse_orders_by_kind_and_checks_summary():
    index = {"A1": {"uri": "u", "title": "V1 named Leader", "vendor": "V1"},
             "A2": {"uri": "v", "title": "V2 launched X", "vendor": "V2"}}
    content = ("- (5) V1 was named a Leader by IDC. [A1]\n"
               "- (1) V2 launched X in Japan. [A2]\n"
               "SUMMARY: The specialists launched products in Japan and the Middle East.")
    bullets, summary = mwp.parse(content, index, {"V1", "V2"})
    assert [b["text"][:2] for b in bullets] == ["V2", "V1"]
    assert summary is None
    _, ok = mwp.parse(content.replace(" and the Middle East", ""), index, {"V1", "V2"})
    assert ok == "The specialists launched products in Japan."


_VENDORS = {"TENEX.AI", "Mave", "7AI", "Mate Security", "Crogl"}


def _prior():
    # Sources the post of 19 Oct 2026 cited, as stored in bw_market_weekly_posts.
    return [
        {"week": date(2026, 10, 19), "uri": "li/tenex-23oct", "vendor": "TENEX.AI",
         "title": "TENEX.AI: TENEXSignal is live!", "bullet": "TENEX.AI announced that TENEXSignal is live."},
        {"week": date(2026, 10, 19), "uri": "techmeme/mave", "vendor": "Mate Security",
         "title": "Mave, which is developing an AI-driven tool to automate security "
                  "investigations, raised a $28M Series A led by Red Dot, bringing its "
                  "total funding to $34M (Meir Orbach/CTech)",
         "bullet": "Mave raised a $28M Series A led by Red Dot, bringing its total funding to $34M."},
        {"week": date(2026, 10, 19), "uri": "li/7ai-idc", "vendor": "7AI",
         "title": "7AI: 7AI has been named a Leader in the IDC MarketScape: Worldwide "
                  "Standalone AI SOC Platforms 2026.",
         "bullet": "7AI says it has been named a Leader in the IDC MarketScape."},
    ]


def test_repeat_of_catches_a_second_post_of_the_same_launch():
    fact = {"uri": "li/tenex-30oct", "vendor": "TENEX.AI", "title": "TENEX.AI: TENEXSignal is Live"}
    assert "same wording" in mwp.repeat_of(fact, _prior(), _VENDORS)


def test_repeat_of_catches_a_social_echo_of_a_funding_round():
    fact = {"uri": "bsky/x", "title": "@lotu.cc: Former Unit 8200 officers raised $34M for Mave, "
                                       "an agentic SecOps startup that triages alerts"}
    assert "same funding figure" in mwp.repeat_of(fact, _prior(), _VENDORS)
    long_form = {"uri": "bsky/y", "title": "Mave raised $34 million in seed and Series A funding"}
    assert "same funding figure" in mwp.repeat_of(long_form, _prior(), _VENDORS)


def test_repeat_of_lets_a_different_report_and_another_vendor_through():
    itmap = {"uri": "li/7ai-itmap", "vendor": "7AI",
             "title": "7AI: 7AI was named a Leader in the ITMAP.AI for Autonomous SOC Platforms, October 2026."}
    assert mwp.repeat_of(itmap, _prior(), _VENDORS) is None
    other = {"uri": "news/crogl", "title": "Crogl raised $34M"}   # same figure, other vendor
    assert mwp.repeat_of(other, _prior(), _VENDORS) is None
    same_uri = {"uri": "li/7ai-idc", "vendor": "7AI", "title": "anything"}
    assert "same source" in mwp.repeat_of(same_uri, _prior(), _VENDORS)


def test_drop_repeats_removes_the_fact_and_its_citation():
    facts = {"announcements": [
                 {"cite_id": "A1", "uri": "li/tenex-30oct", "vendor": "TENEX.AI",
                  "title": "TENEX.AI: TENEXSignal is Live"},
                 {"cite_id": "A2", "uri": "li/tenex-spire", "vendor": "TENEX.AI",
                  "title": "TENEX.AI: TENEX.AI is partnering with Spire Solutions."}],
             "coverage": [{"cite_id": "C1", "uri": "bsky/x",
                           "title": "Mave raised $34 million in seed and Series A funding"}],
             "citation_index": {"A1": {}, "A2": {}, "C1": {}}}
    out = mwp.drop_repeats(facts, _prior(), _VENDORS)
    assert [a["cite_id"] for a in out["announcements"]] == ["A2"]
    assert out["coverage"] == []
    assert set(out["citation_index"]) == {"A2"}
    assert set(facts["citation_index"]) == {"A1", "A2", "C1"}   # the input is untouched


def test_prompt_shows_the_last_two_posts_as_already_published():
    prior = _prior() + [{"week": date(2026, 10, 12), "uri": "u", "vendor": "7AI",
                         "title": "t", "bullet": "7AI held #1."},
                        {"week": date(2026, 10, 5), "uri": "v", "vendor": "7AI",
                         "title": "t", "bullet": "Too old to show."}]
    facts = {"announcements": [], "coverage": [], "citation_index": {}}
    prompt = mwp.build_prompt(_MARKET, "26 October to 1 November", facts, set(), prior)
    assert "ALREADY PUBLISHED" in prompt
    assert prompt.count("TENEX.AI announced that TENEXSignal is live.") == 1
    assert "7AI held #1." in prompt and "Too old to show." not in prompt
    assert "ALREADY PUBLISHED" not in mwp.build_prompt(_MARKET, "span", facts, set())


def test_parse_drops_a_sentence_naming_no_vendor():
    index = {"A60": {"uri": "u", "title": "Crogl, Inc.: The U.S.", "vendor": "Crogl"},
             "A39": {"uri": "v", "title": "TENEX.AI: TENEX.AI is partnering with Spire Solutions.",
                     "vendor": "TENEX.AI"},
             "A5": {"uri": "w", "title": "Qevlar AI raises a round", "vendor": "Qevlar AI"}}
    vendors = {"Crogl", "TENEX.AI", "Qevlar AI"}
    content = ("- (3) TENEX.AI is partnering with Spire Solutions. [A39] "
               "Army via WWT in a named pilot. [A60] Qevlar raised a round. [A5]")
    bullets, _ = mwp.parse(content, index, vendors)
    assert bullets[0]["text"] == "TENEX.AI is partnering with Spire Solutions. Qevlar raised a round."
    assert [s["id"] for s in bullets[0]["sources"]] == ["A39", "A5"]
