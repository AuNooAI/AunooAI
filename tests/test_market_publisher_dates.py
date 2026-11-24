from datetime import date
from lxml import html

from app.services import market_publisher_channels as pub


def test_visible_original_date_wins_over_update_date():
    doc=html.fromstring("<article><header><h1>Release notes</h1><p>Updated on Nov 18, 2026</p>"
                       "<p>Published on Nov 17, 2026</p></header></article>")
    assert pub.publication_day(doc)==date(2026,11,17)


def test_update_only_does_not_turn_an_old_article_into_new_news():
    doc=html.fromstring("<article><header><h1>Former release</h1>"
                       "<p>Updated on November 18, 2026</p></header></article>")
    assert pub.publication_day(doc) is None


def test_stated_case_study_date_beside_the_headline():
    doc=html.fromstring("<main><header><h1>A customer deployment</h1>"
                       "<p>Case studies</p><p>October 28, 2025</p></header></main>")
    assert pub.publication_day(doc)==date(2025,10,28)

def test_date_mentioned_in_story_body_does_not_date_the_story():
    doc=html.fromstring("<article><h1>Analysis</h1>"
                       "<p>We discussed a past incident on November 18, 2026.</p></article>")
    assert pub.publication_day(doc) is None
