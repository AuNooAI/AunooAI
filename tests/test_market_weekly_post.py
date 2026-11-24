"""The weekly LinkedIn post: parsing the model's bullets, and the lines the
code writes itself."""

import asyncio
import json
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


def _assembled(units):
    vendors = {v for _, v, _, _ in units}
    kept = [{"sentence": s, "confidence": c, "kind": k,
             "item": {"vendor": v, "cite_id": f"A{i}", "title": s, "uri": f"u{i}"}}
            for i, (k, v, c, s) in enumerate(units)]
    index = {f"A{i}": {"uri": f"u{i}", "title": u[3], "vendor": u[1]} for i, u in enumerate(units)}
    return mwp.assemble(kept, index, vendors)


def test_a_development_is_one_sentence():
    # 16 Nov 2026: the post ran to 586 words on second sentences like this one.
    bullets, _ = _assembled([("launch", "7AI", 0.9,
        "7AI launched PLAID ELITE: Incident Response, a retainer-based team of human responders. "
        "Any organisation can call it during an incident, whether or not it uses 7AI's platform.")])
    assert bullets[0]["text"] == ("7AI launched PLAID ELITE: Incident Response, a retainer-based "
                                  "team of human responders.")


def test_a_short_and_a_long_account_of_one_fact_are_one_development():
    bullets, dropped = _assembled([
        ("launch", "Bricklayer AI", 0.9, "Bricklayer AI launched custom role-based access control, "
         "so administrators build roles from exact permissions."),
        ("launch", "Bricklayer AI", 0.8, "Bricklayer AI launched custom role-based access control on its AI agent platform."),
        ("funding", "Daylight Security", 0.95, "Daylight Security raised an $80 million Series B led by Goldman Sachs."),
        ("funding", "Daylight Security", 0.9, "Daylight Security, a managed detection startup, raised $80 million."),
        ("funding", "Daylight Security", 0.8, "Daylight Security raised an $80M Series B round."),
        ("partnership", "Binalyze", 0.9, "Binalyze, a forensics vendor, partnered with threat intelligence firm Brandefense."),
        ("partnership", "Binalyze", 0.8, "Binalyze partnered with Brandefense to feed outside signals into its evidence."),
    ])
    text_ = " ".join(b["text"] for b in bullets)
    assert text_.count("Bricklayer") == 1 and text_.count("Daylight") == 1 and text_.count("Brandefense") == 1
    assert len(dropped) == 4 and all("same development" in d["reason"] for d in dropped)


def test_two_integrations_of_one_vendor_stay_two_developments():
    bullets, dropped = _assembled([
        ("partnership", "Wirespeed", 0.9, "Wirespeed integrated Upwind Security, feeding Upwind's cloud detections into its platform."),
        ("partnership", "Wirespeed", 0.85, "Wirespeed added four integrations that watch the admin consoles of OpenAI, Anthropic and Gemini."),
    ])
    assert "Upwind" in bullets[0]["text"] and "OpenAI" in bullets[0]["text"] and not dropped


def test_a_bullet_holds_three_developments_at_most():
    bullets, dropped = _assembled([("analyst", v, c, f"{v} says Frost & Sullivan named it in the Frost Radar {n}.")
                                   for v, c, n in (("Swimlane", 0.9, "one"), ("Sekoia", 0.8, "two"),
                                                   ("Imperum", 0.7, "three"), ("Torq", 0.6, "four"))])
    assert "Imperum" in bullets[0]["text"] and "Torq" not in bullets[0]["text"]
    assert dropped[0]["reason"] == "bullet already has 3 developments"


def _kept(kind, vendor, confidence, sentence, reports=1, independent=0):
    return {"sentence": sentence, "confidence": confidence, "kind": kind,
            "item": {"vendor": vendor, "cite_id": vendor, "title": sentence, "uri": vendor,
                     "reports": reports, "independent": independent}}


def _group(uri, title, vendor=None, others=()):
    return {"lead": _item(uri, title, vendor), "others": [_item(f"{uri}-{n}", t, v) for n, (t, v) in enumerate(others)]}


def test_the_gate_drops_what_is_not_a_development_and_large_incumbents_before_asking():
    groups = [_group("launch", "Kai launched Kai Labs", "Kai"),
              _group("job", "Kai is hiring a detection engineer", "Kai"),
              _group("ms", "Microsoft expanded its triage agent", "Microsoft"),
              _group("down", "Torq shipped a thing", "Torq")]
    asked = []

    def judge(post):
        asked.append(post["title"])
        if "hiring" in post["title"]:
            return {"kind": "launch", "score": 0.1}
        return None if "Torq" in post["title"] else {"kind": "launch", "score": 0.9}
    rows, stats = mwp.candidates(groups, {}, {"Kai", "Microsoft", "Torq"}, {"Microsoft"}, judge=judge)
    assert "Microsoft expanded its triage agent" not in asked            # cheapest rejection first
    assert [(r["uri"], r["category"]) for r in rows] == [("launch", "launch"), ("down", "unknown")]
    assert stats == {"incumbent_only": 1, "not_a_post_kind": 0, "kind_from_review": 0, "asked": 3,
                     "not_a_development": 1, "gate_unanswered": 1, "candidates": 2}


def test_the_reviews_label_decides_the_kind_and_the_gate_is_asked_only_about_the_rest():
    # 16 Nov 2026: the gate and the writer each labelled every development
    # afresh, and a customer win came out as a partnership.
    groups = [_group("win", "Artemis: Quartermaster now runs on Artemis", "Artemis"),
              _group("award", "7AI made The Information 50", "7AI"),
              _group("bench", "Vega published VCI-Bench", "Vega"),
              _group("x", "StrikeReady enters Japan with Sanwa Comtec"),
              _group("disputed", "Torq launched something", "Torq")]
    extras = {"win": {"review_verdict": "signal", "review_kind": "customer", "checked_kind": "customer"},
              "award": {"review_verdict": "signal", "review_kind": "award", "checked_kind": "award"},
              "bench": {"review_verdict": "signal", "review_kind": "research", "checked_kind": "research"},
              "disputed": {"review_verdict": "signal", "review_kind": "launch", "checked_kind": "opinion"}}
    asked = []

    def judge(post):
        asked.append(post["title"])
        return {"kind": "open_source" if "Bench" in post["title"] else "partnership", "score": 0.9}
    rows, stats = mwp.candidates(groups, extras, {"Artemis", "7AI", "Vega", "StrikeReady", "Torq"}, set(), judge=judge)
    kinds = {r["uri"]: r["category"] for r in rows}
    # a customer win is not one of the post's kinds; an award is the analyst kind, unasked;
    # research and unreviewed posts go to the gate; a label the check disputed is not trusted
    assert kinds == {"award": "analyst", "bench": "open_source", "x": "partnership", "disputed": "partnership"}
    assert "7AI made The Information 50" not in asked and "Artemis: Quartermaster now runs on Artemis" not in asked
    assert stats["not_a_post_kind"] == 1 and stats["kind_from_review"] == 1 and stats["asked"] == 3


def test_selection_is_the_sampling_presets_and_takes_the_most_widely_reported():
    # 16 Nov 2026: every kind got its two most confident items, so a weak
    # benchmark was in and the week's launches were out.
    rows = [{"uri": f"l{i}", "category": "launch", "reports": 1, "independent_reports": 0, "judged_score": 0.9}
            for i in range(6)] + [
        {"uri": "vega", "category": "open_source", "reports": 1, "independent_reports": 0, "judged_score": 0.55},
        {"uri": "daylight", "category": "funding", "reports": 12, "independent_reports": 9, "judged_score": 0.99},
        {"uri": "kai", "category": "launch", "reports": 3, "independent_reports": 0, "judged_score": 0.8},
        {"uri": "cognna", "category": "funding", "reports": 6, "independent_reports": 6, "judged_score": 0.8}]
    rows.append({"uri": "lone", "category": "partnership", "reports": 1, "independent_reports": 1, "judged_score": 0.6})
    picked = [r["uri"] for r in mwp.select(rows, limit=5)]
    # more than one report first, others' reports above a vendor repeating itself;
    # one report corroborates nothing, so a lone social post does not outrank a vendor's own launch
    assert picked[:3] == ["daylight", "cognna", "kai"] and "vega" not in picked and "lone" not in picked
    assert sum(u.startswith("l") for u in picked) == 2
    from app.services.sampling import get_registry
    assert get_registry().get_preset("weekly_post")["sampling"] == {"type": "corroboration", "params": {"max_per_category": 3}}


def test_the_post_keeps_the_order_the_selection_gave():
    kept = [_kept("launch", "Embed", 0.6, "Embed added three features."), _kept("launch", "Mars", 0.95, "Mars launched an IDE.")]
    kept[0]["item"]["rank"], kept[1]["item"]["rank"] = 0, 1
    index = {k["item"]["cite_id"]: {"uri": k["item"]["uri"], "title": k["sentence"], "vendor": k["item"]["vendor"]} for k in kept}
    bullets, _ = mwp.assemble(kept, index, {"Embed", "Mars"})
    assert bullets[0]["text"] == "Embed added three features. Mars launched an IDE."     # not by the writer's confidence


def test_a_handle_names_the_vendor_and_soc_does_not():
    assert mwp._names_in("@DropzoneAI has earned the 2026 Best in SaaS Award #DropzoneAI", "Dropzone AI")
    assert not mwp._named_loosely("a platform for mid-market SOC teams", {"SOC Jedi.ai", "SOCNova"})
    assert mwp._named_loosely("SOC Jedi.ai launched a console", {"SOC Jedi.ai"}) == {"SOC Jedi.ai"}


def _item(uri, title, vendor=None):
    return {"uri": uri, "title": title, "vendor": vendor, "cite_id": uri}


def test_posts_on_one_development_reach_the_writer_as_one():
    items = [_item("li", "Daylight Security: $80M in new funding.", "Daylight Security"),
             _item("news", "Startup Daylight Security raises $80M on 40-fold revenue growth"),
             _item("news", "Startup Daylight Security raises $80M on 40-fold revenue growth", "Daylight Security"),
             _item("x", "Goldman Sachs leads $80 million Series B for Daylight Security"),
             _item("role", "Daylight Security is hiring a detection engineer", "Daylight Security"),
             _item("other", "Torq launches Retrospect", "Torq")]
    extras = {"news": {"summary": "A long account of the round. " * 20}}
    asked = []

    def judge(a, b):
        asked.append((a["title"], b["title"]))
        return 0.1 if "hiring" in a["title"] + b["title"] else 0.9
    groups, stats = mwp.group_developments(items, extras, {"Daylight Security", "Torq"},
                                           event_ids={"li": 7, "news": 7}, judge=judge)
    by_lead = {g["lead"]["uri"]: sorted(o["uri"] for o in g["others"]) for g in groups}
    # The same article listed twice is one post; the pair the event layer
    # already joined is not asked about; the fullest account leads; another
    # development and another vendor stay apart.
    assert by_lead == {"news": ["li", "x"], "role": [], "other": []}
    assert stats["listed_once"] == 5 and not any("Torq" in a + b for a, b in asked)
    assert not any("$80M in new funding" in a + b and "40-fold" in a + b for a, b in asked)


def test_a_recap_post_does_not_chain_two_launches_into_one():
    items = [_item("labs", "Kai: Today we are launching Kai Labs", "Kai Security"),
             _item("easm", "Kai: the platform now reaches the external attack surface", "Kai Security"),
             _item("recap", "Kai: two major launches AND golf", "Kai Security")]

    def judge(a, b):
        return 0.9 if "recap" in (a["text"] + b["text"]) else 0.1
    extras = {"recap": {"summary": "recap of the week"}, "labs": {"summary": "labs"}, "easm": {"summary": "easm"}}
    groups, _ = mwp.group_developments(items, extras, {"Kai Security"}, judge=judge)
    assert sorted(len(g["others"]) for g in groups) == [0, 1]


def test_no_answer_from_the_decision_model_leaves_posts_apart():
    items = [_item("a", "Sekoia launches X", "Sekoia"), _item("b", "Sekoia ships X", "Sekoia")]
    groups, stats = mwp.group_developments(items, {}, {"Sekoia"}, judge=lambda a, b: None)
    assert len(groups) == 2 and stats["unanswered"] == 1


def test_the_writer_is_shown_the_other_posts_on_a_development():
    block = mwp._post_block(1, _item("li", "Daylight Security: $80M in new funding.", "Daylight Security"),
                            {"summary": "We raised."}, set(),
                            [(_item("x", "Goldman Sachs leads $80 million Series B"), {"summary": "Led by Goldman."})])
    assert "also reported by 1 other post(s)" in block
    assert "Goldman Sachs leads $80 million Series B | Led by Goldman." in block


def _post(units):
    return [mwp._bullet(1, [{"text": t, "vendor": v, "confidence": c, "body": t,
                             "sources": [{"id": "A1", "title": t, "uri": "u"}], "uri": "u"} for v, c, t in units])]


def _review(bullets, replies):
    calls = []

    async def call(system, user, label):
        calls.append(label)
        return replies.pop(0) if replies else '{"findings": []}'
    return asyncio.run(mwp.review_and_repair(bullets, {"7AI", "Torq"}, call)) + (calls,)


def test_review_removes_a_repeat_the_reviewer_quotes_and_ignores_one_it_misquotes():
    a, b = "7AI launched PLAID ELITE, a team of human responders.", "7AI now offers incident response on retainer."
    bullets, record, removed, _ = _review(
        _post([("7AI", 0.9, a), ("7AI", 0.7, b), ("Torq", 0.8, "Torq launched Retrospect.")]),
        [json.dumps({"findings": [
            {"check": "repeat", "claim_text": b, "other_text": a, "finding": "same launch"},
            {"check": "repeat", "claim_text": "A sentence the post never had.", "other_text": a, "finding": "invented"}]})])
    assert bullets[0]["text"] == a + " Torq launched Retrospect."
    assert [r["sentence"] for r in removed] == [b] and record["status"] == "clean" and record["rounds"] == 1


def test_review_rewrites_only_the_quoted_sentence_and_refuses_a_bad_rewrite():
    pad = "7AI launched PLAID ELITE, a responder team any organisation can call whether or not it uses 7AI."
    keep = "Torq launched Retrospect."
    finding = json.dumps({"findings": [{"check": "padding", "claim_text": pad, "finding": "who may call it"}]})
    good = json.dumps({"replacements": [{"n": 1, "sentence": "7AI launched PLAID ELITE, a team of human responders."}]})
    bullets, record, _, calls = _review(_post([("7AI", 0.9, pad), ("Torq", 0.8, keep)]), [finding, good])
    assert bullets[0]["text"] == "7AI launched PLAID ELITE, a team of human responders. " + keep
    assert calls == ["review 1", "repair 1", "review 2"] and record["status"] == "clean"
    # A rewrite that does not start with the vendor is not used. The
    # reviewer's reading of style gets one rewrite; after that the finding
    # goes to the editors.
    bad = json.dumps({"replacements": [{"n": 1, "sentence": "A $9 million team of responders launched."}]})
    bullets, record, _, calls = _review(_post([("7AI", 0.9, pad), ("Torq", 0.8, keep)]),
                                        [finding, bad, finding, finding])
    assert bullets[0]["text"] == pad + " " + keep
    assert record["status"] == "findings left for the editors"
    assert calls == ["review 1", "repair 1", "review 2", "review 3"]


def test_a_rewrite_may_not_grow_the_sentence_or_drop_the_vendors_says():
    unit = {"text": "Swimlane says Frost & Sullivan named it a Visionary Leader.", "vendor": "Swimlane",
            "sources": [{"title": "Frost & Sullivan names Swimlane"}], "body": "scored 4.45 on innovation"}
    ok = mwp._replacement_ok
    assert ok("Swimlane says Frost & Sullivan named it a Leader.", unit, {"Swimlane"}) is None
    assert ok("Swimlane scored 4.45 on innovation in a radar.", unit, {"Swimlane"}) == "drops 'says' from the vendor's own claim"
    assert ok("Swimlane says Frost & Sullivan named it a Visionary Leader in the 2026 radar for AI SOC.",
              unit, {"Swimlane"}) == "longer than the sentence it replaces"


def test_a_sentence_still_over_the_limit_after_review_is_taken_out():
    long_one = "Torq launched Retrospect, " + " ".join(["which moves old case records"] * 7) + "."
    bullets, record, removed, _ = _review(_post([("Torq", 0.8, long_one), ("7AI", 0.9, "7AI launched PLAID ELITE.")]),
                                          ['{"findings": []}'] * 3)
    assert bullets[0]["text"] == "7AI launched PLAID ELITE." and "still over" in removed[0]["reason"]
    assert record["status"] == "clean"


def test_code_finds_one_vendors_development_under_two_kinds():
    bullets = [mwp._bullet(1, [{"text": "7AI is partnering with Glow to investigate its incidents.", "vendor": "7AI",
                                "confidence": 0.9, "sources": []}]),
               mwp._bullet(3, [{"text": "7AI partnered with Glow, which blocks unsafe agent actions.", "vendor": "7AI",
                                "confidence": 0.8, "sources": []}])]
    assert [f["check"] for f in mwp.preflight(bullets)] == ["repeat"]


def test_a_reviewer_that_does_not_answer_is_recorded():
    bullets, record, _, _ = _review(_post([("Torq", 0.8, "Torq launched Retrospect.")]), [None])
    assert record["status"] == "not reviewed by the model" and bullets[0]["text"] == "Torq launched Retrospect."


def test_two_sentences_joined_by_a_semicolon_are_cut_to_the_first():
    assert mwp._one_sentence("Singulr AI says CRN named it to the 2026 Stellar Startups list; Singulr tracks "
                             "AI agent permissions.") == "Singulr AI says CRN named it to the 2026 Stellar Startups list."
    assert mwp._one_sentence("Torq launched Retrospect. It moves old cases.") == "Torq launched Retrospect."
    assert mwp._one_sentence("Torq launched Retrospect.") == "Torq launched Retrospect."


def test_coverage_is_not_listed_twice_and_is_ordered_in_sql(monkeypatch):
    # 16 Nov 2026: the coverage list came back in order of URL and was then
    # cut to 80, and an article with a signal verdict was in both lists.
    from app.services import market_briefing as mb, market_publish, market_scope

    class _R:
        def __init__(self, rows): self._rows = rows
        def mappings(self): return self
        def all(self): return self._rows
        def fetchall(self): return []

    seen, params_seen = [], []

    class _C:
        def execute(self, stmt, params=None):
            sql = " ".join(str(stmt).split())
            seen.append(sql)
            if "is_social" in sql:
                params_seen.append(params)
            if "review_verdict = 'signal'" in sql:
                return _R([{"uri": "news", "title": "Daylight raises $80M", "publication_date": "2026-11-10",
                            "vendor": "Daylight Security", "kind": "funding", "reason": ""}])
            if "is_social" in sql:
                return _R([{"uri": "news", "title": "Daylight raises $80M", "news_source": "siliconangle.com",
                            "publication_date": "2026-11-10", "matched_terms": [], "is_social": False},
                           {"uri": "x", "title": "Goldman leads round", "news_source": "xpoz:twitter",
                            "publication_date": "2026-11-11", "matched_terms": [], "is_social": True}])
            return _R([])
        def rollback(self): pass

    from app.services import market_analysis
    monkeypatch.setattr(market_analysis, "hiring", lambda *a, **k: {"by_vendor": [{"vendor": "7AI", "openings": 46, "sales": 3}]})
    monkeypatch.setattr(market_publish, "build_brief", lambda *a, **k: {})
    monkeypatch.setattr(market_scope, "shown_sql", lambda: "TRUE")
    monkeypatch.setattr(mb, "_seeding_excluded", lambda *a, **k: 0)
    facts = mb.build_facts(_C(), {"id": 2, "name": "AI in the SOC"}, date(2026, 11, 9), date(2026, 11, 15), cap=None,
                           unread_social=True)
    assert [c["uri"] for c in facts["coverage"]] == ["x"] and facts["coverage_total"] == 1
    # open roles are the count the market page and the weekly post give
    assert facts["hiring"] == [{"vendor": "7AI", "openings": 46}]
    coverage_sql = next(s for s in seen if "is_social" in s)
    assert "ORDER BY x.is_social, x.publication_date DESC NULLS LAST" in coverage_sql
    assert "COALESCE(ma.review_verdict, '') <> 'noise'" in coverage_sql
    # a social post the review has not judged a fact is not briefing coverage
    assert "WHERE (:unread_social OR NOT x.is_social OR x.verdict = 'signal')" in coverage_sql
    assert params_seen[-1]["unread_social"] is True


def test_a_post_that_names_no_tracked_vendor_is_not_sent_to_the_writer():
    vendors = {"COGNNA", "Torq"}
    assert mwp.names_a_vendor(_item("a", "We launched", "Torq"), {}, vendors)
    assert mwp.names_a_vendor(_item("x", "Saudi company gets investment"), {"summary": "COGNNA received an investment"}, vendors)
    assert not mwp.names_a_vendor(_item("y", "Bay raised $37 million to watch AI agents"), {"summary": "An Israeli startup"}, vendors)


def test_a_sentence_without_a_confidence_is_kept_and_a_stated_low_one_is_not():
    batch = [_item("a", "Daylight raises $80M", "Daylight Security"), _item("b", "Torq ships", "Torq")]
    reply = json.dumps([{"post": 1, "kind": "funding", "sentence": "Daylight Security raised $80M."},
                        {"post": 2, "kind": "launch", "confidence": 0.2, "sentence": "Torq shipped a thing."}])
    kept = mwp._matches(reply, batch)
    assert [(k["item"]["uri"], k["confidence"]) for k in kept] == [("a", mwp.DEFAULT_CONFIDENCE)]


def test_a_sentence_is_not_cut_at_a_title_or_an_initial():
    s = "Horizon3.ai opened a lab under Purdue's Dr. Jane Smith to study AI attackers. It opens in May."
    assert mwp._one_sentence(s) == "Horizon3.ai opened a lab under Purdue's Dr. Jane Smith to study AI attackers."
    assert mwp._one_sentence("Daylight raised $80M from Okta Ventures Inc. It will hire.") == \
        "Daylight raised $80M from Okta Ventures Inc. It will hire."   # "Inc." may be mid-sentence; kept whole, the word limit decides
    assert len(mwp._sentences("Torq launched Retrospect. It moves old cases.")) == 2


def test_the_gate_is_told_what_the_vendor_does():
    seen = []
    mwp.candidates([_group("g", "Guardrails for your AI agents: a real support inbox")], {}, {"Guardrails AI"}, set(),
                   judge=lambda post: seen.append(post) or {"kind": "launch", "score": 0.1},
                   abouts={"Guardrails AI": "Guardrails AI builds validators for LLM output"})
    assert seen[0]["vendor"] == "Guardrails AI" and seen[0]["own_post"] is False
    assert seen[0]["vendor_about"] == "Guardrails AI builds validators for LLM output"


# --- The post as a note on the site ----------------------------------------

def _note_post():
    unit = lambda text_, cid, uri: {"text": text_, "sources": [{"id": cid, "uri": uri, "title": "T " + cid,
                                                               "vendor": "V"}]}
    return {"bullets": [{"units": [unit("Strike48 launched an appliance.", "A1", "u1"),
                                   unit("Exaforce signed KDDI as a partner.", "C2", "u2")]},
                        {"units": [unit("Qevlar says it won a showcase.", "A3", "u3")]}],
            "data_lines": ["On the chart, Artemis held #1.", "We count 295 open roles."],
            "tracking": "Tracking 122 vendors based on scale and momentum."}


def test_note_text_puts_each_citation_before_the_full_stop():
    content, index, left_out = mwp.note_text(_note_post())
    assert content.split("\n\n") == [
        "Strike48 launched an appliance [A1]. Exaforce signed KDDI as a partner [C2].",
        "Qevlar says it won a showcase [A3].",
        "On the chart, Artemis held #1.", "We count 295 open roles.",
        "Tracking 122 vendors based on scale and momentum."]
    assert index["C2"] == {"uri": "u2", "title": "T C2", "vendor": "V"}
    assert left_out == []


def test_note_text_leaves_out_a_sentence_whose_source_was_refused():
    content, index, left_out = mwp.note_text(_note_post(), skip=frozenset({"A3", "A1"}))
    assert content.split("\n\n")[0] == "Exaforce signed KDDI as a partner [C2]."
    assert "Qevlar" not in content and set(index) == {"C2"}
    assert left_out == ["Strike48 launched an appliance.", "Qevlar says it won a showcase."]


def test_note_text_is_empty_when_no_written_sentence_is_left():
    post = dict(_note_post(), bullets=[])
    assert mwp.note_text(post) == ("", {}, [])


def test_note_citations_are_read_by_the_citation_check():
    from app.services import piece_citations as pc
    content, _, _ = mwp.note_text(_note_post())
    assert sorted(set(pc._MARKER_RE.findall(content))) == ["A1", "A3", "C2"]
    assert pc.SOURCE_CHARS >= 4000
