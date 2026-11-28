"""A LinkedIn staff count that collapses in one reading is set aside (26 Nov 2026)."""

from app.services import market_collect as mc


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def mappings(self):
        return self

    def all(self):
        return self._rows


class _Conn:
    """Returns the stored readings, newest first, as the query would."""

    def __init__(self, rows):
        self.rows = rows

    def execute(self, *_args, **_kwargs):
        return _Rows(self.rows)


def _profile(n, company_id="1063", from_band="false"):
    return {"snapshot_type": "profile", "n": str(n), "rejected": None,
            "from_band": from_band, "company_id": company_id}


def _set_aside(n, company_id="1063"):
    return {"snapshot_type": mc.IMPLAUSIBLE_PROFILE, "n": None, "rejected": str(n),
            "from_band": "false", "company_id": company_id}


def _check(rows, count, company_id="1063"):
    return mc.implausible_headcount(
        _Conn(rows), market_id=1, brand_id=46,
        mapped={"employee_count": count, "company_id": company_id})


def test_cisco_reading_of_31_is_set_aside():
    assert "95312" in _check([_profile(95312), _profile(95313)], 31)


def test_normal_weekly_move_is_kept():
    assert _check([_profile(95312)], 95356) is None
    assert _check([_profile(95312)], 70000) is None      # a big cut, still a count


def test_recovery_after_a_set_aside_reading_compares_with_the_last_good_one():
    assert _check([_set_aside(31), _profile(95312)], 95356) is None


def test_second_bad_reading_in_a_row_is_believed():
    assert _check([_set_aside(31), _profile(95312)], 33) is None
    assert _check([_set_aside(31), _profile(95312)], 900) is not None


def test_small_companies_are_left_alone():
    assert _check([_profile(40)], 3) is None


def test_a_different_linkedin_page_is_not_a_collapse():
    assert _check([_profile(330392, company_id="1441")], 825, company_id="99") is None


def test_first_reading_and_band_guesses_are_kept():
    assert _check([], 31) is None
    assert _check([_profile(30, from_band="true")], 2) is None
    assert mc.implausible_headcount(
        _Conn([_profile(95312)]), market_id=1, brand_id=46,
        mapped={"employee_count": 6, "employee_count_from_band": True}) is None


def test_sentinelone_jump_from_2997_to_4612_is_set_aside():
    assert "2997" in _check([_profile(2997), _profile(2997)], 4612)
    assert _check([_profile(6683)], 3313) is not None    # Rapid7, 14 Oct: the same going down


def test_large_company_move_of_under_30_percent_is_kept():
    assert _check([_profile(2997)], 3800) is None
    assert _check([_profile(2997)], 2200) is None


def test_small_company_can_still_grow_fast():
    assert _check([_profile(85)], 180) is None
    assert _check([_profile(900)], 1400) is None


def test_large_company_jump_needs_a_repeat_within_10_percent():
    assert _check([_set_aside(4612), _profile(2997)], 4700) is None
    assert _check([_set_aside(4612), _profile(2997)], 5400) is not None   # 15% apart
    assert _check([_set_aside(4612), _profile(2997)], 3010) is None       # back to normal
