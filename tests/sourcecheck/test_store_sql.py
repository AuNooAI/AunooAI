"""The SQL store against a scratch Postgres: the append-only trigger, the
caches, the bundle. Skipped unless SOURCECHECK_SCRATCH_PG_URL names an
asyncpg database the test may create tables in."""
import asyncio
import os

import pytest
import sqlalchemy as sa

URL = os.getenv("SOURCECHECK_SCRATCH_PG_URL")
pytestmark = pytest.mark.skipif(not URL, reason="SOURCECHECK_SCRATCH_PG_URL not set")


def run(coro):
    return asyncio.run(coro)


@pytest.fixture
def sql_store():
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from app.sourcecheck.store import SqlStore, metadata, APPEND_ONLY_TABLES
    engine = create_async_engine(URL)

    async def setup():
        async with engine.begin() as conn:
            await conn.run_sync(metadata.drop_all)
            await conn.run_sync(metadata.create_all)
            await conn.execute(sa.text("""
                CREATE OR REPLACE FUNCTION sourcecheck_refuse_change() RETURNS trigger AS $$
                BEGIN RAISE EXCEPTION 'append-only'; END; $$ LANGUAGE plpgsql"""))
            for t in APPEND_ONLY_TABLES:
                await conn.execute(sa.text(f"CREATE TRIGGER {t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                                           f"FOR EACH ROW EXECUTE FUNCTION sourcecheck_refuse_change()"))
    run(setup())
    run(engine.dispose())            # pooled connections belong to the loop that made them
    yield SqlStore(async_sessionmaker(engine, expire_on_commit=False)), engine
    run(engine.dispose())


def test_rows_cannot_be_changed_or_deleted(sql_store, host):
    from app.sourcecheck.runner import check_document
    from app.sourcecheck.types import Citation, Document
    from tests.sourcecheck.conftest import ARTICLE_URL
    store, engine = sql_store
    host._store = store

    async def body():
        res = await check_document(Document(caller="t", document_ref="d", site="t", trigger_kind="shadow", triggered_by="pytest",
                                            citations=[Citation("A1", ARTICLE_URL, "Oviva raised 60 million euros.",
                                                                quote="it had raised 60 million euros to extend")]), host=host)
        refused = []
        for stmt in (f"UPDATE source_check_runs SET verdict='pass' WHERE id={res.run_id}",
                     f"DELETE FROM source_checks WHERE run_id={res.run_id}",
                     "DELETE FROM page_captures", "UPDATE page_captures SET quality='usable'"):
            try:
                async with engine.begin() as conn:
                    await conn.execute(sa.text(stmt))
            except Exception as e:  # noqa: BLE001
                refused.append("append-only" in str(e))
            else:
                refused.append(False)
        bundle = await store.run_bundle(res.run_id)
        await engine.dispose()
        return res, refused, bundle

    res, refused, bundle = run(body())
    assert refused == [True, True, True, True]
    assert bundle["run"]["verdict"] == "pass" and bundle["checks"][0]["verdict"] == "verified"
    assert bundle["captures"]
