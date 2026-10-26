"""A page marked owned is owned by the company whose domain it is on (26 Oct 2026).

On dalet, 21 Frame.io blog posts about Avid were filed as Avid's own web: the
article carried bias_source "owned:frame.io", classify_source turned that into
owned_web, and _channel_for took the article's channel for every company the
page named.
"""
from app.services import entity_ingest

DOMAINS = {12: ["frame.io"], 11: ["avid.com"]}


class _Rows:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows


class _Conn:
    def execute(self, sql, params):
        q = str(sql)
        b = params["b"]
        if "brand_id <> :b" in q:
            return _Rows([(d,) for bid, ds in DOMAINS.items() if bid != b for d in ds])
        return _Rows([(d,) for d in DOMAINS.get(b, [])])


def test_another_companys_owned_page_is_coverage_of_this_one():
    assert entity_ingest._channel_for(_Conn(), 11, "blog.frame.io", "owned_web") == ("earned_news", False)


def test_the_owner_still_reads_its_own_page_as_owned():
    assert entity_ingest._channel_for(_Conn(), 12, "blog.frame.io", "owned_web") == ("owned_web", True)


def test_an_owned_page_on_no_known_domain_keeps_its_channel():
    assert entity_ingest._channel_for(_Conn(), 11, "example.org", "owned_web") == ("owned_web", True)
