"""First start on an empty database. Needs PostgreSQL: TEST_DATA_BACKEND=database."""

import asyncio
import logging
import socket

import asyncpg
import pytest
from sqlalchemy import text

from app.core.config import settings
from app.db.importer import import_csv, table_counts
from app.db.session import get_engine
from app.db.setup import prepare_database
from tests.conftest import BACKEND_UNDER_TEST, DATA_DIR

needs_postgres = pytest.mark.skipif(BACKEND_UNDER_TEST != "database", reason="needs TEST_DATA_BACKEND=database")


@pytest.fixture
def empty_db():
    """A new database without tables, dropped afterwards. Never the real one."""
    base, _, name = settings.database_url.rpartition("/")
    name = f"{name.removesuffix('_test')}_setup_test"

    async def recreate(create: bool) -> None:
        conn = await asyncpg.connect(f"{base}/postgres".replace("+asyncpg", ""))
        await conn.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        if create:
            await conn.execute(f'CREATE DATABASE "{name}"')
        await conn.close()

    asyncio.run(recreate(True))
    yield f"{base}/{name}"
    asyncio.run(recreate(False))


def run_sql(url: str, *statements: str) -> None:
    async def run():
        async with get_engine(url, 0).begin() as conn:
            for statement in statements:
                await conn.execute(text(statement))
    asyncio.run(run())


@needs_postgres
def test_empty_database_gets_tables_and_csv_data_once(empty_db):
    assert asyncio.run(prepare_database(empty_db, DATA_DIR)) is True
    counts = asyncio.run(table_counts(empty_db))
    assert counts["students"] > 900 and counts["users"] > 0 and counts["attendance"] > 0

    # Restart after an edit and a deletion: both survive and nothing is loaded again.
    run_sql(empty_db, "UPDATE students SET first_name = 'Edited' WHERE student_id = 'S0001'",
            "DELETE FROM results WHERE result_id = (SELECT min(result_id) FROM results)")
    assert asyncio.run(prepare_database(empty_db, DATA_DIR)) is False
    assert asyncio.run(table_counts(empty_db)) == {**counts, "results": counts["results"] - 1}
    run_sql(empty_db, "DO $$ BEGIN ASSERT (SELECT first_name FROM students WHERE student_id='S0001') = 'Edited'; END $$")


@needs_postgres
def test_existing_database_is_upgraded_and_keeps_its_records(empty_db):
    """A database from before fee structures and payments: both are filled from its own fees."""
    asyncio.run(prepare_database(empty_db, DATA_DIR))
    counts = asyncio.run(table_counts(empty_db))

    async def downgrade():
        from alembic import command
        from alembic.config import Config

        from app.core.config import BACKEND_ROOT

        def run(conn):
            config = Config(str(BACKEND_ROOT / "alembic.ini"))
            config.attributes["connection"] = conn
            command.downgrade(config, "6a7c6ed2ff46")
        async with get_engine(empty_db, 0).begin() as conn:
            await conn.run_sync(run)
    asyncio.run(downgrade())
    run_sql(empty_db, "UPDATE students SET first_name = 'Edited' WHERE student_id = 'S0001'")
    assert asyncio.run(prepare_database(empty_db, DATA_DIR)) is False
    assert asyncio.run(table_counts(empty_db)) == counts
    run_sql(empty_db, """DO $$ BEGIN
        ASSERT (SELECT first_name FROM students WHERE student_id='S0001') = 'Edited';
        ASSERT (SELECT sum(amount) FROM payments) = (SELECT sum(amount_paid) FROM fees);
        ASSERT (SELECT quarterly_amount FROM fee_structures WHERE grade = 12 AND fee_type = 'Tuition') = 15500;
        ASSERT (SELECT count(*) FROM fee_structures WHERE monthly_amount IS NOT NULL) = 0;
        END $$""")


@needs_postgres
def test_two_servers_starting_together_load_once(empty_db):
    async def both():
        return await asyncio.gather(prepare_database(empty_db, DATA_DIR), prepare_database(empty_db, DATA_DIR))
    assert sorted(asyncio.run(both())) == [False, True]


@needs_postgres
def test_failed_load_is_retried_on_the_next_start(empty_db, monkeypatch):
    async def broken(*_):
        raise RuntimeError("connection lost")
    monkeypatch.setattr("app.db.setup.import_csv", broken)
    with pytest.raises(RuntimeError, match="connection lost"):
        asyncio.run(prepare_database(empty_db, DATA_DIR))
    monkeypatch.setattr("app.db.setup.import_csv", import_csv)
    assert asyncio.run(prepare_database(empty_db, DATA_DIR)) is True


@needs_postgres
def test_app_logging_survives_the_migrations(empty_db):
    level = logging.getLogger().level
    asyncio.run(prepare_database(empty_db, DATA_DIR))
    assert not logging.getLogger("app").disabled and logging.getLogger().level == level


def test_unreachable_database_gives_a_clear_error_without_the_password():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with pytest.raises(RuntimeError, match=f"127.0.0.1:{port}.*Check DATABASE_URL") as error:
        asyncio.run(prepare_database(f"postgresql+asyncpg://u:secret@127.0.0.1:{port}/db", DATA_DIR))
    assert "secret" not in str(error.value)
