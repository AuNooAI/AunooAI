"""The Cyber Futurists design for aisocnews.com (app/services/market_cf.py, 10 Nov 2026)."""
import re

from app.services import market_cf as cf


def test_design_is_per_market_and_off_by_default():
    assert cf.enabled({"config": {"design": "cf"}})
    assert cf.enabled({"config": '{"design": "cf"}'})
    assert not cf.enabled({"config": {}})
    assert not cf.enabled({"config": None})
    assert not cf.enabled({"config": "not json"})


def test_external_links_open_in_a_new_tab_and_site_links_do_not():
    out = cf.new_tab('<a href="https://x.com/a" rel="noopener">x</a><a href="?view=v2">f</a>'
                     '<a href="https://y.com" target="_self">y</a><a href="mailto:a@b.c">m</a>')
    assert '<a target="_blank" rel="noopener noreferrer" href="https://x.com/a">' in out
    assert '<a href="?view=v2">' in out and 'target="_self"' in out and '<a href="mailto:a@b.c">' in out
    # A link to one of our own sites written out in full (the RFP framework) stays in the same tab.
    own = cf.new_tab('<a href="https://aisocnews.com/framework">f</a><a href="https://www.aisocnews.com/">h</a>')
    assert "target=" not in own


def test_scope_css_confines_rules_to_the_content():
    out = cf.scope_css("html{a:b} body .x{c:d} .mm-v2 .y{e:f} .mm-news.mm-v2 .z{g:h} *{i:j}"
                       "@media (max-width:5px){.w{k:l}} @keyframes k{from{opacity:0}}")
    assert ".cf-legacy{a:b}" in out and ".cf-legacy .x{c:d}" in out
    assert ".cf-legacy .y{e:f}" in out and ".cf-legacy .z{g:h}" in out
    assert "i:j" not in out
    assert "@media (max-width:5px){.cf-legacy .w{k:l}}" in out and "@keyframes k{from{opacity:0}}" in out


def test_legacy_css_drops_page_wide_rules():
    css = cf.legacy_css()
    assert 'html[data-theme="dark"]' not in css
    assert not re.search(r"(?m)^html, body \{", css)
    assert ".cf-legacy {" in css   # the v2 tokens now sit on the wrapper


def test_every_story_and_post_says_where_its_words_came_from():
    # scripts/market_quality_daily.py finds items by these classes and reads data-src.
    dev = {"event_type": "partnership", "event_type_label": "Partnership", "headline": "A partners with B",
           "headline_source": "checked", "vendors": [{"vendor": "A"}], "date": "2026-11-09", "rank": 3,
           "source_count": 2, "provenance_label": "Vendor sources only",
           "evidence": [{"uri": "https://a.example/p", "voice": "owned", "source": "a.example"}]}
    s = cf.story(dev, "orange")
    assert re.search(r'<article id="dev-3" class="n-story[^"]*" data-src="checked"', s)
    p = cf.post("@x on X · 9 Nov 2026", "a quote", "https://x.com/p")
    assert re.search(r'<article data-src="quote" class="n-social', p)
    h = cf.hiring_story([{"event_type": "significant_hiring", "vendors": [{"vendor": "A"}],
                          "attributes": {"openings": 12, "by_function": {"sales": 5}}}])
    assert 'data-src="data"' in h and "12 open roles" in h


def test_commercial_links_stay_in_the_bar(monkeypatch):
    monkeypatch.setenv("MARKET_RFP_BUILDER_URLS", "2=https://cyberfuturists.com/rfp")
    monkeypatch.setenv("MARKET_GUIDE_URLS", "2=https://cyberfuturists.com/research/eu|European market map (preview),"
                                            "2=https://aisocnews.com/framework|RFP framework")
    ctx = cf.lite_ctx({"id": 2, "name": "AI in the SOC", "is_public": True}, days=30, link_params={},
                      feed_params={})
    bar = cf.navbar(ctx)
    for label in ("Pricing", "RFP Builder", "European market map (preview)", "RFP framework", "Advisory",
                  "Submit news", "Analyst View", "News river", "Consensus", "Three horizons", "RSS", "AI feed"):
        assert label in bar, label
    assert "/api/market-monitor/markets/2/subscribe" in bar and "/api/market-monitor/markets/2/inquiry" in bar
    card = cf.feed_card(ctx["market"])
    assert "See plans and pricing" in card and "$279 a month" in card
    assert cf.feed_card({"id": 3, "name": "M", "is_public": False}) == ""
    # The card sits in the sidebar, not in the hero (Oliver, 10 Nov 2026).
    assert "$139" not in cf.hero(ctx, eyebrow="e", title="t", sub="s", filters=[])


def test_footer_carries_the_ai_notice_and_the_contact_form():
    from app.compliance.ai_disclosure import AI_DISCLOSURE_LONG

    ctx = cf.lite_ctx({"id": 2, "name": "AI in the SOC", "is_public": True}, days=7, link_params={},
                      feed_params={}, period_txt="3–10 Nov 2026")
    f = cf.footer(ctx)
    assert AI_DISCLOSURE_LONG in f and 'id="mm-tip"' in f and 'id="mm-data"' in f
    assert 'data-base="/api/market-monitor/markets/2/"' in f and 'name="nickname"' in f
    assert 'id="mm-trial"' not in f
    assert 'id="mm-trial"' in cf.footer(dict(ctx, teaser=True))
    doc = cf.document("t", "d", "<main></main>")
    assert '<meta name="ai-generated" content="true">' in doc


def test_tabs_mark_the_current_page():
    t = cf.tab_links([("7 days", "?days=7", False), ("30 days", "?days=30", True)], "Reporting period")
    assert '<a href="?days=30" aria-current="page"' in t and '<a href="?days=7" class=' in t


def test_classes_used_in_python_are_in_the_compiled_css():
    # Tailwind scans market_cf.py; a class missing from site.css means the CSS was not rebuilt.
    css = cf.site_css()
    for cls in ("bg-surface-card", "text-heading-m-strong", "lg\\:grid-cols-\\[minmax\\(0\\,1fr\\)_--spacing\\(96\\)\\]",
                "bg-chip-orange", "aria-\\[current\\=page\\]\\:bg-surface-page", "cf-spark-line"):
        assert cls in css, cls


def test_cf_design_switch_is_per_market_and_survives_a_missing_module(monkeypatch):
    import builtins
    import sys

    from app.services import market_report_html as html

    assert html.cf_design({"config": {"design": "cf"}}) is cf
    assert html.cf_design({"config": {}}) is None
    # A tree copied without market_cf.py keeps the v2 design instead of failing every page.
    real_import = builtins.__import__

    def no_cf(name, *a, **k):
        if name == "app.services.market_cf" or (name == "app.services" and "market_cf" in (a[2] or ())):
            raise ImportError("gone")
        return real_import(name, *a, **k)
    monkeypatch.delitem(sys.modules, "app.services.market_cf", raising=False)
    monkeypatch.setattr(builtins, "__import__", no_cf)
    monkeypatch.setattr(html, "_CF_MISSING", False)
    assert html.cf_design({"config": {"design": "cf"}}) is None


def test_front_page_link_is_first_in_the_bar_off_the_front_page():
    ctx = cf.lite_ctx({"id": 2, "name": "AI in the SOC", "is_public": True}, days=30, link_params={}, feed_params={})
    off = cf.navbar(ctx, active="pricing")
    on = cf.navbar(ctx, active="front")
    assert off.index(">Front page<") < off.index("Views") and off.count(">Front page<") == 2  # bar + phone menu
    assert ">Front page<" not in on


def test_inner_pages_point_their_bar_links_at_the_front_page_path():
    # Pricing and Advisory are served under /api/market-monitor/markets/N/…, where "?days=30&view=v2"
    # would reload the same page (Oliver, 10 Nov 2026: "front page link doesnt work").
    market = {"id": 2, "name": "AI in the SOC", "is_public": True}
    ctx = cf.ctx_from_front(market, "/?days=7&view=v2")
    assert ctx["base"] == "/" and ctx["days"] == 7
    page = cf.legacy_page(ctx, "<p>x</p>", title="Pricing", active="pricing")
    assert 'href="/?days=7&amp;view=v2"' in page or 'href="/?days=7&view=v2"' in page
    assert 'href="?' not in page
    assert 'href="/feed.xml?' in page
    app_ctx = cf.ctx_from_front(market, "/api/market-monitor/markets/2/report.html?view=v2")
    out = cf.rebase_links('<a href="?days=30&view=v2">f</a><a href="feed.json?days=30">j</a>', app_ctx["base"])
    assert 'href="/api/market-monitor/markets/2/report.html?days=30&view=v2"' in out
    assert 'href="/api/market-monitor/markets/2/feed.json?days=30"' in out
    assert cf.rebase_links('<a href="?x=1">', "") == '<a href="?x=1">'


def test_hrefs_are_escaped_exactly_once_and_section_survives():
    # "&section=" must not become "§ion=" (html.unescape reads the legacy entity &sect), and a link that
    # arrives escaped from market_report_html must not be escaped twice.
    assert cf._attr("?days=30&amp;view=v2&amp;section=moves") == "?days=30&amp;view=v2&amp;section=moves"
    assert cf._attr("?days=30&view=v2&section=moves") == "?days=30&amp;view=v2&amp;section=moves"
    assert cf._attr("https://x.com/?a=1&copy=2&reg=3") == "https://x.com/?a=1&amp;copy=2&amp;reg=3"
    q = cf._q({"token": "t"}, days=30, view="v2", section="moves")
    assert q == "?token=t&days=30&view=v2&section=moves" and "§" not in q
    assert "amp;amp;" not in cf._attr(q) and "&amp;section=moves" in cf._attr(q)


# --- Mariam's 23-24 Nov 2026 changes ---------------------------------------------------------------------

def test_switch_is_one_button_and_period_tabs_read_as_words():
    sw = cf.switch("movers", cf.incumbents_label(11))
    assert 'role="switch"' in sw and 'aria-checked="false"' in sw and 'data-switch="movers"' in sw
    assert "Include incumbents (11)" in sw and cf.incumbents_label(None) == "Include incumbents"
    assert [cf.period_label(d) for d in (7, 30, 90)] == ["This week", "This month", "This quarter"]
    assert cf.period_label(14) == "14 days"


def test_analyst_view_overline_says_each_date_once():
    from datetime import datetime
    last = datetime(2026, 11, 28, 10, 3)
    assert cf.overline("Cyberfuturists", "21 November–28 November 2026", last) == "Cyberfuturists · 21–28 November 2026"
    assert cf.overline("Cyberfuturists", "30 October–28 November 2026", last) == "Cyberfuturists · 30 October–28 November 2026"
    assert cf.overline("Cyberfuturists", "21 November–28 November 2026", datetime(2026, 11, 29)).endswith(
        "· Generated 29 November 2026")


def test_hero_illustration_carries_the_page_date_not_the_drawn_one():
    from datetime import datetime
    art = cf._hero_art(datetime(2027, 2, 4))
    assert ">4</text>" in art and ">February</text>" in art and ">2027</text>" in art
    assert art.count("<text") == 3 and "M87.7146 165.56" not in art
    # Without a date the artwork is used as drawn.
    assert "<text" not in cf._hero_art(None) and "M87.7146 165.56" in cf._hero_art(None)


def test_front_page_hero_has_no_filter_titles_and_marks_the_european_option():
    ctx = {"market": {"id": 2, "name": "AI in the SOC", "config": {}}, "generated": None}
    tabs = cf.tab_links([("All vendors", "?a=1", True), ("European vendors", "?region=europe", False, cf._eu_badge())],
                        "Vendors shown")
    html = cf.hero(ctx, eyebrow="Generated 28 November 2026", title="AI in the SOC", sub="Market News",
                   filters=[("Vendors shown", tabs)], swap=("Vendors shown",), art=True)
    assert 'aria-label="Vendors shown"' in html and ">Vendors shown</p>" not in html
    assert 'data-view-filter="Vendors shown"' in html and "bg-eu-blue" in html
    assert 'class="sr-only" data-view-text="generated"' in html and "pt-40" in html and "data-clock" not in html
    # A filter named in ``titled`` keeps its visible label (Runs, Feeds).
    runs = cf.hero(ctx, eyebrow="x", title="Consensus", sub="", filters=[("Runs", tabs)], titled=("Runs",))
    assert ">Runs</p>" in runs


def test_section_row_has_a_cell_per_card_and_added_cells_stay_dark():
    row = cf.section_nav([("movers", "Top movers"), "analysis", "moves", ("briefing", "Weekly briefing")])
    assert re.findall(r'href="#([a-z-]+)" data-section-link', row) == ["movers", "analysis", "moves", "briefing"]
    cells = row.split("<li ")
    assert "--mk:var(--color-primary)" in cells[2] and "--mk:var(--color-primary)" in cells[3]   # movers, analysis
    assert "--mk:#cc4e00" in cells[4]                                                              # moves keeps its colour


def test_contact_choice_is_a_radio_group():
    html = cf.contact({"id": 2, "name": "AI in the SOC", "is_public": True}, trial=False)
    assert html.count('type="radio" name="kind"') == 3 and html.count(" checked") == 1
    assert "<fieldset" in html and 'data-switch="kind"' not in html and 'type="hidden" name="kind"' not in html
