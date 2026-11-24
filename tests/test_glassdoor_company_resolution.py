"""Brand Watcher must not measure a different company than the one it tracks.

On 2026-08-19 wbm emailed the customer that Wiley's Glassdoor rating had fallen
3.7 → 3 and its business outlook 44% → 0%. Nothing had changed. That morning's
company lookup had resolved "Wiley" to `Wiley (Australia)` — company 5985392,
three reviews — instead of company 1551, the 2435-review employer every run
since 2026-08-07 had measured. The deterioration rule then compared the two and
read the swap as a collapse.

Two things let it happen. Glassdoor's search does not rank by relevance, and it
returns the Australian entity first; the picker took the first hit whose name
contained "wiley". And the resolved id lived only in a per-process dict, so
every restart re-ran the search and could land somewhere new.

SEARCH_HITS below is the real response from
`realtime-glassdoor-data/company-search?query=Wiley`, captured that day.
"""

import pytest

from app.services.bw_official_sources import (
    MIN_REVIEWS_FOR_AUTO_MATCH,
    _normalize_company_name,
    _pick_glassdoor_company,
)

#: Verbatim ordering from the live API — the real Wiley is second, not first.
SEARCH_HITS = [
    {"company_id": 5985392, "name": "Wiley (Australia)", "review_count": 3, "rating": 3},
    {"company_id": 1551, "name": "Wiley", "review_count": 2435, "rating": 3.7},
    {"company_id": 1967737, "name": "Wiley Educational services", "review_count": 181, "rating": 3.7},
    {"company_id": 25436, "name": "Wiley Rein", "review_count": 96, "rating": 3.9},
    {"company_id": 680079, "name": "Wiley X Sunglasses", "review_count": 31, "rating": 3},
]


class TestCompanyPicking:
    def test_it_picks_the_real_employer_not_the_first_hit(self):
        """The bug, exactly: the first hit is a different company."""
        assert str(_pick_glassdoor_company(SEARCH_HITS, "Wiley")["company_id"]) == "1551"

    def test_a_three_review_satellite_never_beats_the_main_employer(self):
        picked = _pick_glassdoor_company(SEARCH_HITS, "Wiley")
        assert picked["review_count"] == 2435
        assert picked["name"] == "Wiley"

    def test_an_exact_name_match_outranks_a_more_reviewed_lookalike(self):
        """Review count is the tie-break, not the primary rule — otherwise a big
        neighbour with a similar name would win."""
        hits = [
            {"company_id": 9, "name": "Wiley Rein", "review_count": 99999},
            {"company_id": 1551, "name": "Wiley", "review_count": 2435},
        ]
        assert str(_pick_glassdoor_company(hits, "Wiley")["company_id"]) == "1551"

    def test_with_no_exact_match_the_most_reviewed_relative_wins(self):
        """The tracked name does not always match Glassdoor's. wbm calls brand 4
        'Pearsons Education'; Glassdoor calls it 'Pearson' — and 'pearson' is not
        the word 'pearsons', so plain word equality would reject the right one."""
        hits = [
            {"company_id": 111, "name": "Pearson VUE", "review_count": 700},
            {"company_id": 3322, "name": "Pearson", "review_count": 9569},
            {"company_id": 222, "name": "Pearson Education Services", "review_count": 60},
        ]
        assert str(_pick_glassdoor_company(hits, "Pearsons Education")["company_id"]) == "3322"

    def test_a_tiny_exact_match_loses_to_the_real_employer(self):
        """Live 'Springer' results: an 18-review engineering firm is named exactly
        'SPRINGER', while the publisher the customer tracks is 'Springer Nature'
        with 1729. Exact-match-first alone would pick the engineering firm."""
        hits = [
            {"company_id": 1189713, "name": "SPRINGER", "review_count": 18},
            {"company_id": 6709341, "name": "Springer (TX)", "review_count": 3},
            {"company_id": 1145976, "name": "Springer Nature", "review_count": 1729},
            {"company_id": 5843, "name": "Axel Springer", "review_count": 361},
        ]
        assert str(_pick_glassdoor_company(hits, "Springer")["company_id"]) == "1145976"

    def test_a_search_with_only_small_lookalikes_refuses_to_guess(self):
        """The live 'Pearsons Education' results contain no Pearson at all — just
        estate agents, lawyers, a florist and a bakery. Returning None sends the
        operator to config.glassdoor_company_id instead of tracking a florist."""
        hits = [
            {"company_id": 3166802, "name": "Pearsons Estate Agents", "review_count": 4},
            {"company_id": 8566446, "name": "Pearsons Lawyers", "review_count": 2},
            {"company_id": 9045098, "name": "Pearsons Florist", "review_count": 2},
            {"company_id": 725964, "name": "Pearson's Bakery", "review_count": 3},
        ]
        assert _pick_glassdoor_company(hits, "Pearsons Education") is None

    def test_a_legal_suffix_does_not_prevent_an_exact_match(self):
        hits = [
            {"company_id": 1, "name": "Wiley Rein", "review_count": 5000},
            {"company_id": 1551, "name": "John Wiley & Sons, Inc.", "review_count": 2435},
            {"company_id": 2, "name": "Wiley", "review_count": 6000},
        ]
        assert str(_pick_glassdoor_company(hits, "Wiley")["company_id"]) == "2"

    def test_unrelated_results_yield_nothing_rather_than_the_biggest(self):
        """A search that returns junk must return None. Picking the most-reviewed
        piece of junk is how a brand silently starts tracking a stranger."""
        hits = [
            {"company_id": 1, "name": "Amazon", "review_count": 200000},
            {"company_id": 2, "name": "Deloitte", "review_count": 150000},
        ]
        assert _pick_glassdoor_company(hits, "Wiley") is None

    @pytest.mark.parametrize("hits", [
        [], [{}], [{"name": "Wiley"}], [{"company_id": 1}],
        [{"company_id": 1, "name": "Wiley", "review_count": "not a number"}],
        [{"company_id": 1, "name": "Wiley", "review_count": None}],
    ])
    def test_malformed_results_do_not_raise(self, hits):
        _pick_glassdoor_company(hits, "Wiley")  # must not raise

    def test_an_unparseable_review_count_is_treated_as_too_few(self):
        """Unreadable is not the same as large. A company we cannot size does not
        get picked automatically."""
        hits = [{"company_id": 1551, "name": "Wiley", "review_count": "n/a"}]
        assert _pick_glassdoor_company(hits, "Wiley") is None


class TestNameNormalization:
    @pytest.mark.parametrize("raw,expected", [
        ("Wiley", "wiley"),
        ("Wiley, Inc.", "wiley"),
        ("John Wiley & Sons, Inc.", "john wiley"),
        ("SAGE Publishing", "sage publishing"),
        ("  Elsevier  ", "elsevier"),
        (None, ""),
        ("", ""),
    ])
    def test_normalization(self, raw, expected):
        assert _normalize_company_name(raw) == expected

    def test_a_geographic_qualifier_is_kept_because_it_distinguishes(self):
        """'Wiley (Australia)' must not normalize onto 'Wiley' — that is the
        whole difference between the two employers."""
        assert _normalize_company_name("Wiley (Australia)") != _normalize_company_name("Wiley")


class TestReviewFloor:
    def test_a_candidate_below_the_floor_is_never_picked_alone(self):
        hits = [{"company_id": 1, "name": "Wiley", "review_count": MIN_REVIEWS_FOR_AUTO_MATCH - 1}]
        assert _pick_glassdoor_company(hits, "Wiley") is None

    def test_a_candidate_on_the_floor_is_eligible(self):
        hits = [{"company_id": 1, "name": "Wiley", "review_count": MIN_REVIEWS_FOR_AUTO_MATCH}]
        assert str(_pick_glassdoor_company(hits, "Wiley")["company_id"]) == "1"


# ---------------------------------------------------------------------------
# Size verification: what the name rules cannot settle
# ---------------------------------------------------------------------------
#
# Every wrong match on the SOC Automation market was a *truncation*, and the
# name rule permits truncation on purpose — wbm tracks "Pearsons Education"
# where Glassdoor says "Pearson", and rejecting that would break a real match.
# So names alone cannot separate the two cases, and these four went through:
#
#   Kenzo Security    -> "Kenzo"   Department, Clothing & Shoe Stores
#   Method Security   -> "Method"  Business Consulting
#   Secure.com        -> "SECURE"  Energy & Utilities
#   Artemis Security  -> "Artemis"
#
# Each disagreed with a headcount we had already measured by one to two orders
# of magnitude. That is the check, and it needs no vocabulary to maintain.

from app.services.bw_official_sources import (  # noqa: E402
    SIZE_DISAGREEMENT_FACTOR,
    _size_band,
    size_contradicts,
)


def test_the_size_bands_this_provider_actually_sends_all_parse():
    assert _size_band("201 to 500 Employees") == (201, 500)
    assert _size_band("1001 to 5000 Employees") == (1001, 5000)
    assert _size_band("1 to 50 Employees") == (1, 50)
    assert _size_band("10000+ Employees") == (10000, None)
    assert _size_band("51 to 200 Employees") == (51, 200)
    # An unfamiliar format means no opinion, never a guess.
    assert _size_band("a few people") is None
    assert _size_band("") is None
    assert _size_band(None) is None


def test_the_four_wrong_matches_are_all_rejected_on_size():
    """The exact figures observed, so a regression is recognisable."""
    cases = [
        (3, "201 to 500 Employees", "Kenzo Security"),
        (26, "201 to 500 Employees", "Method Security"),
        (34, "1001 to 5000 Employees", "Secure.com"),
        (55, "501 to 1000 Employees", "Artemis Security"),
    ]
    for staff, band, vendor in cases:
        reason = size_contradicts(staff, band)
        assert reason, f"{vendor} should be rejected on size"
        assert str(staff) in reason and band in reason, reason


def test_a_real_match_is_not_rejected():
    """The check must not cost us the matches that are right."""
    assert size_contradicts(55, "51 to 200 Employees") is None
    assert size_contradicts(2435, "1001 to 5000 Employees") is None
    assert size_contradicts(120, "51 to 200 Employees") is None
    # A company that has grown since Glassdoor's band was set.
    assert size_contradicts(400, "201 to 500 Employees") is None


def test_absence_is_not_disagreement():
    """No headcount, or no band, means this check has no opinion.

    It must stay silent rather than negative: other tenants track companies we
    have never read a LinkedIn headcount for, and a check that rejected on
    missing data would switch Glassdoor off for them entirely.
    """
    assert size_contradicts(None, "201 to 500 Employees") is None
    assert size_contradicts(0, "201 to 500 Employees") is None
    assert size_contradicts(50, None) is None
    assert size_contradicts(50, "") is None
    assert size_contradicts(None, None) is None


def test_the_tolerance_is_generous_in_both_directions():
    """A band is self-reported and often stale, so the bar is deliberately low.

    Tight enough to catch two orders of magnitude, loose enough that ordinary
    growth or a years-old band does not trip it.
    """
    # The boundary against a 201-500 band is 201 / 4, so 50 disagrees and 51
    # does not. Stated as the arithmetic rather than a round number, because a
    # change to the factor should move this and be seen to.
    floor = 201 / SIZE_DISAGREEMENT_FACTOR
    assert size_contradicts(int(floor), "201 to 500 Employees") is not None
    assert size_contradicts(int(floor) + 1, "201 to 500 Employees") is None
    # And the other way: a large company against a tiny band.
    assert size_contradicts(5000, "1 to 50 Employees") is not None
    assert size_contradicts(200, "1 to 50 Employees") is None


def test_the_picker_rejects_a_size_mismatch_even_with_a_perfect_name():
    """Size outranks the name, including an exact name match.

    This is the ordering that matters: a same-named company of the wrong size is
    a different company, and an exact name match is exactly how the wrong ones
    won before.
    """
    hits = [{"company_id": 999, "name": "Kenzo Security", "review_count": 800,
             "company_size": "1001 to 5000 Employees"}]
    # With no headcount known, the name carries it and the match stands.
    assert _pick_glassdoor_company(hits, "Kenzo Security") is not None
    # Knowing the company has three people, it cannot be this one.
    assert _pick_glassdoor_company(hits, "Kenzo Security", 3) is None


def test_the_picker_still_finds_the_right_company_when_size_agrees():
    hits = [
        {"company_id": 1, "name": "Kenzo", "review_count": 900,
         "company_size": "201 to 500 Employees"},
        {"company_id": 2, "name": "Kenzo Security", "review_count": 60,
         "company_size": "1 to 50 Employees"},
    ]
    picked = _pick_glassdoor_company(hits, "Kenzo Security", 3)
    assert picked is not None
    assert picked["company_id"] == 2, 'the small same-named company is the one'


def test_a_missing_snapshots_table_does_not_poison_the_transaction():
    """The check must be silent where it cannot run, not destructive.

    bw_vendor_snapshots exists on none of wiley, wileytest or wbm. On PostgreSQL
    a failed statement aborts the entire transaction, so swallowing the
    exception is not enough — the caller's next write dies with "current
    transaction is aborted". A plain try/except here would have broken the
    Glassdoor poll on every tenant this was copied to, which is worse than the
    wrong-company bug it exists to prevent.
    """
    import inspect

    from app.services.bw_official_sources import measured_headcount

    source = inspect.getsource(measured_headcount)
    assert 'begin_nested' in source, (
        'the query must run inside a savepoint so a missing table cannot abort '
        'the caller transaction')
    assert 'rollback' in source
