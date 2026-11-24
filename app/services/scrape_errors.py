"""The scraper's error messages, which ``research.scrape_article`` returns as if they were content.

Stored as ``raw_markdown`` they later read as the article's text, so every reader of scraped content
checks for them here. One regex, shared by the ingest path and the Wiley source capture (review, 10 Nov
2026; each module carried its own copy before).
"""
import re

SCRAPE_ERROR = re.compile(
    r"^\s*(error scraping article|failed to scrape|failed to fetch article content|"
    r"article content cannot be fetched|error fetching)", re.I)


def is_scrape_error(text_: str) -> bool:
    """Whether ``text_`` is a scraper error message rather than an article."""
    return bool(text_) and SCRAPE_ERROR.match(str(text_)[:500]) is not None
