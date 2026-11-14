"""What counts as being in a market. One rule, read by everything.

The market page, the weekly briefing, the timeline and the connector each
decided this for themselves, and the copies drifted. The page hid a vendor
post the relevance check had turned away; the briefing, reading the same
table without that clause, reported Google's Gemini video model as a move in
the AI SOC market (draft for 2 November 2026). The timeline counted any phrase
match nobody had excluded, so Amazon's Ring drone became five new sources
covering the market (11 November).

A reader of ``bw_market_articles`` builds its WHERE from these and adds only
what is its own (a date range, a vendor). ``tests/test_market_scope.py`` fails
when a new file reads that table without going through here.

All fragments expect the article aliased ``a`` and the match aliased ``ma``.
"""

from __future__ import annotations


def shown_sql() -> str:
    """A matched article may be shown as part of the market.

    Not taken out by an operator; not turned away by the relevance check for
    its own topic; and, for a vendor's post, judged to be about the market
    (company news such as a round or a hire always is).
    """
    from app.services.article_visibility import decision_sql
    from app.services.market_post_relevance import PASSES_SQL
    return (f"(COALESCE(ma.review_verdict, '') <> 'excluded' AND {decision_sql('a')} "
            f"AND {PASSES_SQL})")


def vendor_post_stated_a_fact_sql() -> str:
    """A vendor's own LinkedIn post counts only when the review read it and
    found it states something; unfiltered they are marketing by volume."""
    return "(COALESCE(a.bias_source, '') <> 'vendor:linkedin' OR ma.review_verdict = 'signal')"


def read_and_kept_sql() -> str:
    """The review pass has read the article and called it a development or
    commentary. For uses that state facts about the market on the strength of
    a phrase match alone (a timeline event, a count of new sources), where an
    unread match is not evidence of anything."""
    return "ma.review_verdict IN ('signal', 'commentary')"
