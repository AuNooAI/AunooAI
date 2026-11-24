"""The Auspex chat hook end to end against the fake host: citations from an
answer, the check in the background, the verdicts merged into the message's
metadata through the database wrapper's method."""
import asyncio

from app.services import source_check_hook as h
from tests.sourcecheck.conftest import ARTICLE_URL, make_host


class _Db:
    def __init__(self):
        self.updates = []

    def update_auspex_message_metadata(self, message_id, patch):
        self.updates.append((message_id, patch))


def test_check_answer_stores_a_summary_on_the_message(monkeypatch):
    fake = make_host()
    monkeypatch.setattr(h, "host", lambda: fake)
    db = _Db()
    content = ("Oviva raised 60 million euros ([Health Wire](" + ARTICLE_URL + ")). "
               "It also treated 300,000 patients ([Health Wire](" + ARTICLE_URL + ")). "
               "See the [briefing](https://bugfixing.aunoo.ai/x) for more context on this.")
    summ = asyncio.run(h.check_answer(42, content, chat_id=7, db=db))
    assert summ["verdict"] == "pass" and summ["counts"]["citations"] == {"partial": 1, "unsupported": 1}
    assert [s["verdict"] for s in summ["sentences"]] == ["partial", "unsupported"]
    assert db.updates and db.updates[0][0] == 42 and "source_check" in db.updates[0][1]
    stored = db.updates[0][1]["source_check"]
    assert stored["run_id"] == summ["run_id"] and stored["pipeline"]
    # the own-site link was not treated as a source
    assert all("aunoo.ai" not in c["url"] for c in summ["citations"])


def test_check_answer_with_no_links_does_nothing(monkeypatch):
    fake = make_host()
    monkeypatch.setattr(h, "host", lambda: fake)
    assert asyncio.run(h.check_answer(43, "An answer without any links.", db=_Db())) is None


def test_schedule_runs_in_the_background_and_swallows_failures(monkeypatch):
    fake = make_host()
    monkeypatch.setattr(h, "host", lambda: fake)

    class BrokenDb:
        def update_auspex_message_metadata(self, message_id, patch):
            raise RuntimeError("db down")

    async def go():
        t = h.schedule(44, "Oviva raised 60 million euros ([Health Wire](" + ARTICLE_URL + ")).", db=BrokenDb())
        assert t is not None
        await t                                   # the failure is logged, never raised
        return True
    assert asyncio.run(go())


def test_disabled_by_environment(monkeypatch):
    monkeypatch.setenv("SOURCECHECK_CHAT", "0")

    async def go():
        return h.schedule(45, "x ([y](" + ARTICLE_URL + "))")
    assert asyncio.run(go()) is None
