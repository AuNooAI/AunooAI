"""One evidence window for every Wiley stage.

Before 17 Oct 2026 three stages used three windows: extraction read
``publication_date >= now - days``, the assessment read
``submission_date > forecast``, and recovered articles carried today's
``submission_date``. Every stage now asks this module instead.

The window is the article's publication date, from the forecast date to a
frozen as-of date, both inclusive. ``publication_date`` is text in four
shapes on the Wiley sites (ISO with zone, date only, "YYYY-MM-DD HH:MM:SS",
the same with microseconds). All four start with the calendar date, so the
first ten characters compare as a date; the date-only rows no longer sort
before "T00:00:00" on the boundary day.
"""
from __future__ import annotations

from datetime import date
from typing import Optional

#: A real calendar date at the start of the text: month 01-12, the day in
#: range for its month, 29 February only in leap years. One impossible date
#: such as "2026-02-30" used to pass a shape-only check, and the CAST then
#: aborted every window query. Years 1000-9999.
VALID_DATE_RE = (
    "^([1-9][0-9]{3}-(0[1-9]|1[0-2])-(0[1-9]|1[0-9]|2[0-8])"
    "|[1-9][0-9]{3}-(0[13-9]|1[0-2])-(29|30)"
    "|[1-9][0-9]{3}-(0[13578]|1[02])-31"
    "|([1-9][0-9](0[48]|[2468][048]|[13579][26])|([2468][048]|[13579][26])00)-02-29)")

# CASE, not AND: Postgres does not promise to test the pattern before the cast.
PUB_DATE_SQL = ("(CASE WHEN {col} ~ '" + VALID_DATE_RE.replace("{", "{{").replace("}", "}}")
                + "' THEN CAST(LEFT({col}, 10) AS date) END)")


def pub_date_sql(col: str = "publication_date") -> str:
    """SQL expression for an article's publication day, safe on every shape."""
    return PUB_DATE_SQL.format(col=col)


def window_clause(col: str = "publication_date") -> str:
    """WHERE fragment with :win_start and :win_end parameters."""
    expr = pub_date_sql(col)
    return f"({expr} >= :win_start AND {expr} <= :win_end)"


def parse_day(value) -> Optional[date]:
    """Calendar day from any stored publication_date shape, else None."""
    if value is None:
        return None
    if isinstance(value, date):
        return value if not hasattr(value, "date") else value.date()
    s = str(value).strip()[:10]
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def window_bounds(protocol_or_payload: dict) -> tuple[date, date]:
    """(start, as_of) from a stored evidence protocol or bundle payload.

    The protocol stores ``window: {start: 'YYYY-MM-DD', as_of: 'YYYY-MM-DD'}``.
    Raises when either is missing: a stage must not invent its own window.
    """
    w = (protocol_or_payload or {}).get("window") or {}
    start, as_of = parse_day(w.get("start")), parse_day(w.get("as_of"))
    if not start or not as_of:
        raise ValueError("evidence window not frozen: protocol has no window.start / window.as_of")
    if as_of < start:
        raise ValueError(f"evidence window inverted: {start} > {as_of}")
    return start, as_of


def in_window(value, start: date, as_of: date) -> bool:
    d = parse_day(value)
    return bool(d and start <= d <= as_of)
