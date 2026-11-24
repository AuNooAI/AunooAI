"""The deterministic matchers: passages, figures, names, dates, titles, regions."""
from app.sourcecheck import textmatch as tm


def test_find_passage_tiers():
    text = "Oviva said it had raised\n60 million euros to extend its [GLP-1](https://x) programme.\n"
    assert tm.find_passage(text, "it had raised\n60 million euros")["match"] == "exact"
    assert tm.find_passage(text, "it had raised 60 million euros")["match"] == "whitespace"
    hit = tm.find_passage(text, "extend its GLP-1 programme")
    assert hit["match"] == "markdown" and hit["quote"] == "extend its [GLP-1](https://x) programme"
    assert tm.find_passage(text, "Oviva said it had RAISED 60 million") is None          # case is part of the quote
    assert tm.find_passage("Oviva said \u201cit had raised 60 million euros\u201d today.",
                           'Oviva said "it had raised 60 million euros"')["match"] == "typographic"
    assert tm.find_passage(text, "raised 70 million euros to extend") is None
    assert tm.find_passage(text, "too short") is None


def test_find_passage_skip_prefers_a_later_occurrence():
    text = "Headline about Oviva funding round\n\nBody: the headline about Oviva funding round was repeated here.\n"
    first = tm.find_passage(text, "headline about Oviva funding round".title().lower()) or {}
    hit = tm.find_passage(text, "headline about Oviva funding round", skip=lambda p: p["start"] == 0)
    assert hit["start"] > 0


def test_figures_and_values():
    figs = tm.figures_in("Oviva raised 60 million euros, treated 25,000 patients and 12 percent lost weight, up 30-40% [A3].")
    kinds = {raw: kind for raw, _, kind in figs}
    assert "60 million" in kinds and kinds["60 million"] == "n"
    assert "25,000" in kinds and "12 percent" in kinds and kinds["12 percent"] == "pct"
    assert any(k.startswith("range_") for k in kinds.values())
    pool = tm.values_in("The company raised €60m and treated 25,000 patients; four in five lost 12% of weight, 30% to 40% more.")
    assert tm.value_supported(60_000_000, "n", pool)
    assert tm.value_supported(25_000, "n", pool)
    assert tm.value_supported(80.0, "pct", pool)
    assert tm.value_supported((30.0, 40.0), "range_pct", pool)
    assert not tm.value_supported(90_000_000, "n", pool)


def test_indian_units_and_years_exempt():
    pool = tm.values_in("Rs 9 lakh for ten clinics serving 1.2 lakh residents, finishing by March 2027.")
    assert tm.value_supported(900_000, "n", pool)
    assert tm.value_supported(120_000, "n", pool)
    assert tm.figures_in("Construction finishes in 2027.") == []
    assert tm.figures_in("Three clinics opened.") == []


def test_names():
    names = tm.names_in("Chief executive Kai Eberhardt said Oviva and the NHS would hire 200 people in March.")
    assert "Kai Eberhardt" in names and "Oviva" in names and "NHS" in names
    assert "Chief" not in names and "March" not in names
    body = tm.fold("Oviva's chief executive Kai Eberhardt told the NHS conference about Indian expansion.")
    assert tm.name_supported("Kai Eberhardt", body)
    assert tm.name_supported("India", body)          # word form
    assert not tm.name_supported("Sofina", body)


def test_dates_and_relative_times():
    ds = tm.dates_in("The study was published on 10 September 2024 and updated in March 2026.")
    raws = [d[0] for d in ds]
    assert any("September" in r for r in raws) and any("March 2026" in r for r in raws)
    body = "Published September 10, 2024. A March 2026 update followed."
    sep = next(d for d in ds if "September" in d[0])
    mar = next(d for d in ds if "March" in d[0])
    assert tm.date_supported(sep[1], sep[2], sep[0], body)
    assert tm.date_supported(mar[1], mar[2], mar[0], body)
    assert not tm.date_supported(sep[1], sep[2], sep[0], "Published 12 September 2024.")
    assert tm.relative_times("Earlier today the company said this week was busy.") == ["Earlier today", "this week"]


def test_titles():
    sim = tm.title_similarity("Oviva raises funding for GLP-1 programme",
                              "Oviva raises funding for GLP-1 programme | Health Wire")
    assert tm.title_outcome(sim) == "match"
    sim = tm.title_similarity("Oviva raises funding for GLP-1 programme",
                              "Oviva secures €60m as investors back digital obesity care · Health Wire")
    assert tm.title_outcome(sim) in ("partial", "mismatch")
    sim = tm.title_similarity("Noom cuts 300 jobs", "Oviva raises funding for GLP-1 programme")
    assert tm.title_outcome(sim) == "mismatch"


def test_link_only_lines():
    assert tm.is_link_only_line("- [Noom cuts 300 jobs](https://x/a/1)")
    assert tm.is_link_only_line("### [Story](https://x) | [Other](https://y)")
    assert not tm.is_link_only_line("Oviva said [in a statement](https://x) that it raised money.")
    ranges = tm.link_only_ranges("text\n- [a](https://x)\nmore text")
    assert ranges == [(5, 21)]


def test_chunks_and_ranking():
    text = "\n\n".join(f"Paragraph {i} about " + ("funding " if i == 7 else "weather ") * 50 for i in range(12))
    chunks = tm.chunks_of(text, 600)
    assert all(len(c) <= 600 for c in chunks) and len(chunks) > 3
    ranked = tm.rank_chunks("Oviva funding round", chunks, top=2)
    assert "funding" in ranked[0][1]


def test_reporting_dates_and_publication_date():
    from datetime import date
    assert tm.published_date("2026-09-17 10:00:00+00") == date(2026, 9, 17)
    assert tm.published_date("Wed, 17 Sep 2026 10:00:00 GMT") == date(2026, 9, 17)
    s = "Microsoft's AI chief warned of risks, in a statement reported on September 17 that referenced Anthropic."
    assert tm.is_reporting_date(s, "September 17")
    assert not tm.is_reporting_date("The attack happened on September 17.", "September 17")


def test_dates_before_punctuation_and_without_a_year():
    raws = [d[0] for d in tm.dates_in("D3 Security announced Morpheus 2 on 17 September. Torq shipped on 14 September, positioning it well; "
                                        "a study from September 2024 and one dated Sep. 3, 2026 followed.")]
    assert "17 September" in raws and "14 September" in raws and "September 2024" in raws and "Sep. 3, 2026" in raws
    assert [r for r, _, _ in tm.figures_in("D3 Security announced Morpheus 2 on 17 September.")] == []
    assert tm.is_reporting_date("D3 Security announced Morpheus 2 on 17 September.", "17 September")
    assert tm.is_reporting_date("Torq shipped Auto Triage on 14 September, positioning it well.", "14 September")


def test_reporting_verb_window_allows_dots_and_long_objects():
    assert tm.is_reporting_date("Kai Security announced Thomas N. joined as VP Product Marketing on 18 September.", "18 September")
    assert tm.is_reporting_date("Vigilbase announced Daniel Kabucho joined as Head of Sales for Africa on 14 September.", "14 September")
    assert tm.is_reporting_date("System Two announced Nightwatch for detections.ai Enterprise on 15 September.", "15 September")


def test_content_terms_missing_lists_substituted_specifics():
    body = tm.fold("The flaw matters for aerospace, automotive and non-profits, officials said, calling it a matter of national development.")
    missing = tm.content_terms_missing("The flaw matters for aerospace, automotive and transportation, a matter of national security.", body)
    assert "transportation" in missing and "aerospace" not in missing   # "security" is a domain stopword
