"""Rules of the Reddit seeding detector (docs/SPEC_reddit_seeding_detection.md).

The fixture holds the two known groups from bugfixing market 2 (the Mate
campaign and the August copies), their authors' other posts, and 20 unrelated
posts from the same topic.
"""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.services import market_seeding as ms

FIXTURE = Path(__file__).parent / "fixtures" / "market_seeding" / "ai_soc_reddit.json"


def _load():
    data = json.loads(FIXTURE.read_text())
    posts = [ms.Post(uri=p["uri"], author=p["author"].lower(), author_display=p["author"],
                     subreddit=p["subreddit"].lower(),
                     time=datetime.fromisoformat(p["time"]), title=p["text"],
                     likes=p["likes"]) for p in data["posts"]]
    accounts = {h: {"created_at": d} for h, d in data["accounts"].items()}
    return data, posts, accounts


def _post(uri, author, sub, hours, text, likes=None):
    t = datetime(2026, 10, 21, tzinfo=timezone.utc) + timedelta(hours=hours)
    return ms.Post(uri=uri, author=author, subreddit=sub, time=t, title=text, likes=likes)


LONG = ("security operations teams struggle with alert triage because analysts "
        "spend hours investigating repetitive phishing alerts endpoint detections "
        "identity anomalies cloud misconfigurations and vulnerability scanner noise "
        "before escalating anything meaningful to incident responders")


# ---------------------------------------------------------------------------
# Known groups
# ---------------------------------------------------------------------------

def test_known_groups_grade_probable_and_unrelated_posts_form_none():
    data, posts, accounts = _load()
    det = ms.find_groups(posts, ms.vendor_matchers(data["vendors"]))
    ms.finish(det, accounts)
    found = {frozenset(g.authors): g.grade for g in det.groups}
    assert found == {frozenset(data["groups"]["mate"]): "probable",
                     frozenset(data["groups"]["august"]): "probable"}


def test_mate_vendor_swap_is_torq_to_mate():
    data, posts, accounts = _load()
    det = ms.find_groups(posts, ms.vendor_matchers(data["vendors"]))
    mate = next(g for g in det.groups if "prestigious_cat_6281" in g.authors)
    swaps = mate.post_signals["vendor_swaps"]
    assert [(s["dropped"], s["added"]) for s in swaps] == [(["Torq"], ["Mate Security"])]


def test_august_group_needs_same_author_link():
    data, posts, _ = _load()
    det = ms.find_groups(posts, ms.vendor_matchers(data["vendors"]))
    august = next(g for g in det.groups if "infamoushistorian168" in g.authors)
    # Two copy pairs, joined only through InfamousHistorian168's two posts.
    assert len(august.copies) == 2
    assert len(august.seeds) == 4
    assert august.post_signals["P2+"] is True


# ---------------------------------------------------------------------------
# Short names
# ---------------------------------------------------------------------------

def test_short_names_from_terms():
    assert ms.short_names("Mate Security") == ["Mate"]
    assert ms.short_names("Dropzone AI") == ["Dropzone"]
    assert ms.short_names("Prophet AI SOC Analyst") == ["Prophet Analyst"]
    assert ms.short_names("Torq") == []
    assert ms.short_names("Exaforce.ai") == ["Exaforce"]


def test_short_name_matches_case_sensitively_on_word_boundaries():
    m = ms.vendor_matchers([{"vendor": "Mate Security", "terms": ["Mate Security"]}])
    assert ms.vendors_named("We trialled Mate last month", m) == {"Mate Security"}
    for text in ("automated triage", "my mate said", "Mateo wrote", "Mated pairs", "Mate-ish"):
        assert ms.vendors_named(text, m) == set(), text
    assert ms.vendors_named("we bought mate security", m) == {"Mate Security"}


def test_short_names_override_and_off():
    m = ms.vendor_matchers([{"vendor": "Mate Security", "terms": ["Mate Security"]}],
                           {"Mate Security": []})
    assert ms.vendors_named("We trialled Mate", m) == set()
    m = ms.vendor_matchers([{"vendor": "Mate Security", "terms": ["Mate Security"]}],
                           {"Mate Security": ["MateSec"]})
    assert ms.vendors_named("We trialled MateSec", m) == {"Mate Security"}


def test_excludes_apply_to_short_names():
    m = ms.vendor_matchers([{"vendor": "Mate Security", "terms": ["Mate Security"],
                             "excludes": ["yerba"]}])
    assert ms.vendors_named("Mate and yerba", m) == set()


def test_common_short_names_are_dropped():
    m = ms.vendor_matchers([{"vendor": "Token Security", "terms": ["Token Security"]}])
    texts = ["rotate the token weekly"] * 10 + ["unrelated"] * 90
    dropped = ms.drop_common_short_names(m, texts)
    assert dropped == [("Token Security", "Token", 0.1)]
    assert ms.vendors_named("Token is great", m) == set()


# ---------------------------------------------------------------------------
# Bursts and P3
# ---------------------------------------------------------------------------

def _matchers():
    return ms.vendor_matchers([{"vendor": "Acme", "terms": ["Acme"]},
                               {"vendor": "Other", "terms": ["Othervendor"]}])


def test_burst_window_anchored_at_earliest_post():
    posts = [_post("u1", "a", "s1", 0, "Acme rocks"),
             _post("u2", "b", "s2", 5, "Acme rocks"),
             _post("u3", "c", "s3", 7, "Acme rocks")]
    ms.prepare(posts, _matchers())
    assert ms.bursts(posts) == []
    posts[2].time = posts[0].time + timedelta(hours=6)
    assert len(ms.bursts(posts)) == 1


def test_burst_needs_two_subreddits():
    posts = [_post(f"u{i}", f"a{i}", "same", i, "Acme rocks") for i in range(3)]
    ms.prepare(posts, _matchers())
    assert ms.bursts(posts) == []


def test_p3_false_when_anchor_only_inside_burst():
    posts = [_post(f"u{i}", f"a{i}", f"s{i}", i, "Acme rocks") for i in range(3)]
    det = ms.find_groups(posts, _matchers())
    assert len(det.groups) == 1
    assert det.groups[0].post_signals["P1"] is True
    assert det.groups[0].post_signals["P3"] is False


def test_p3_true_with_anchor_outside_burst():
    posts = [_post(f"u{i}", f"a{i}", f"s{i}", i, "Acme rocks") for i in range(3)]
    # a0 also posts a copy of a1's longer post, outside the burst window.
    posts.append(_post("u9", "a0", "s9", 48, "Acme " + LONG))
    posts.append(_post("u10", "a1", "s1", 60, "Acme " + LONG + " today"))
    det = ms.find_groups(posts, _matchers())
    ps = det.groups[0].post_signals
    assert ps["P1"] and ps["P2"] and ps["P3"]


def test_p4_not_measurable_without_own_content():
    posts = [_post(f"u{i}", f"a{i}", f"s{i}", i, "Acme rocks") for i in range(3)]
    # Enough unrelated posts that a phrase in two of them is rare.
    posts += [_post(f"f{i}", f"f{i}", "s", 100 + i, f"filler post number {i}") for i in range(300)]
    posts.append(_post("u9", "a0", "s9", 48, "Acme " + LONG))
    posts.append(_post("u10", "a1", "s1", 60, "Acme " + LONG + " today"))
    det = ms.find_groups(posts, _matchers())
    assert det.groups[0].post_signals["P4_status"] == "not measurable"
    det = ms.find_groups(posts, _matchers(),
                         vendor_content_text={"Acme": ["teams struggle with alert triage because analysts spend hours"]})
    ps = det.groups[0].post_signals
    assert ps["P4"] is True and ps["P4_evidence"]


# ---------------------------------------------------------------------------
# Account signals
# ---------------------------------------------------------------------------

def _group(authors):
    posts = [_post(f"u{i}", a, "s", 0, "x") for i, a in enumerate(authors)]
    return ms.Group(seeds=set(range(len(posts))), context=set(), authors=set(authors),
                    copies=[], bursts=[]), posts


def test_a1_ignores_undated_authors():
    g, posts = _group(["a", "b", "c", "d", "e"])
    acc = {"a": {"created_at": "2025-10-06"}, "b": {"created_at": "2025-10-22"},
           "c": {"created_at": "2025-10-23"}, "d": {}, "e": {"created_at": None}}
    s = ms.account_signals(g, posts, acc)
    assert s["A1"] is True and s["dated"] == 3


def test_a1_not_measurable_below_three_dated():
    g, posts = _group(["a", "b", "c"])
    acc = {"a": {"created_at": "2025-10-06"}, "b": {"created_at": "2025-10-07"}}
    s = ms.account_signals(g, posts, acc)
    assert s["A1"] is False and s["A1_status"] == "not measurable"
    assert s["not_looked_up"] == ["c"]


def test_a1_needs_half_of_dated():
    g, posts = _group(list("abcdefg"))
    acc = {k: {"created_at": d} for k, d in zip(
        "abcdefg", ["2025-01-01", "2025-01-05", "2025-01-10",
                    "2023-01-01", "2022-06-01", "2021-03-01", "2020-01-01"])}
    s = ms.account_signals(g, posts, acc)
    assert s["A1"] is False   # 3 of 7 is under half


def test_a3_and_a4():
    g, posts = _group(["Prestigious_Cat_6281", "xkcdbcfg", "fine"])
    for p in posts:
        p.author_display = p.author
    acc = {"fine": {"not_found": True}}
    s = ms.account_signals(g, posts, acc)
    assert s["A3"] is True
    assert set(s["default_or_garbled"]) == {"Prestigious_Cat_6281", "xkcdbcfg"}


# ---------------------------------------------------------------------------
# Grade boundaries (6.7)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("ps,a1,expected", [
    ({"P2+": True}, True, "probable"),
    ({"P1": True, "P2": True}, True, "probable"),
    ({"P1": True}, True, "possible"),
    ({"P2+": True}, False, "possible"),
    ({"P1": True, "P3": True}, False, "possible"),
    ({"P1": True}, False, None),
    ({"P2": True}, False, None),
    ({"P4": True, "P1": True}, True, "probable"),
    ({"P4": "not measurable", "P1": True}, True, "possible"),
    ({}, True, None),
])
def test_grade_boundaries(ps, a1, expected):
    assert ms.grade(ps, {"A1": a1}) == expected


# ---------------------------------------------------------------------------
# Themes
# ---------------------------------------------------------------------------

def test_theme_filter():
    m = ms.vendor_matchers([{"vendor": "Mate Security", "terms": ["Mate Security"]}])
    subs = ["r/cybersecurity", "AI_Agents"]
    phr = ["prompt injection", "MCP security"]
    p = _post("u", "a", "cybersecurity", 0, "How do you stop prompt injection?")
    assert ms.theme_filter(p, subs, phr, m)
    p = _post("u", "a", "cybersecurity", 0, "We trialled Mate last month")
    assert ms.theme_filter(p, subs, phr, m)
    p = _post("u", "a", "cybersecurity", 0, "Best laptop for college?")
    assert not ms.theme_filter(p, subs, phr, m)
    p = _post("u", "a", "sysadmin", 0, "prompt injection everywhere")
    assert not ms.theme_filter(p, subs, phr, m)
    # AI subreddits need a security word as well as the phrase.
    p = _post("u", "a", "ai_agents", 0, "My MCP security setup")
    assert ms.theme_filter(p, subs, phr, m)
    p = _post("u", "a", "ai_agents", 0, "We trialled Mate for our agents")
    assert not ms.theme_filter(p, subs, phr, m)


# ---------------------------------------------------------------------------
# Theme collection in the Xpoz collector
# ---------------------------------------------------------------------------

def test_theme_collection_returns_each_post_once(monkeypatch):
    import asyncio
    from app.collectors import xpoz_collector as xc

    monkeypatch.setenv("XPOZ_API_KEY", "test")
    col = xc.XpozCollector(platforms=["reddit"], theme={
        "subreddits": ["AskNetsec"], "phrases": ["AI SOC", "alert triage"], "market_id": None})

    def row(i, text):
        return {"url": f"https://reddit.com/{i}", "title": text, "summary": text,
                "social_meta": {"subreddit": "AskNetsec"}}

    col._theme_rows = [row(1, "Is an AI SOC worth it?"),
                       row(2, "alert triage at scale"),
                       row(3, "We trialled Mate for triage")]  # kept by the theme filter for a vendor
    col._theme_diag = {"discarded": 7}
    a = asyncio.run(col.collect("AI SOC", "Reddit Watch: AI SOC"))
    b = asyncio.run(col.collect("alert triage", "Reddit Watch: AI SOC"))
    c = asyncio.run(col.collect("AI SOC", "Reddit Watch: AI SOC"))
    assert sorted(r["url"][-1] for r in a.items) == ["1", "3"]
    assert [r["url"][-1] for r in b.items] == ["2"]
    assert c.items == []
    assert a.items[0]["topic"] == "Reddit Watch: AI SOC"
