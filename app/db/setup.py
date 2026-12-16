"""Gets the database ready at startup (DATA_BACKEND=database).

1. Applies the migrations it does not have yet, in one transaction.
2. If it has no school data at all, loads the CSV files once.

The CSV files are only the starting data; from then on the database is the one place where
records are read, added, changed and deleted.
"""

from __future__ import annotations

import logging
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, inspect, text
from sqlalchemy.engine import make_url

from app.core.config import BACKEND_ROOT
from app.db.importer import import_csv
from app.db.models import MODELS
from app.db.session import get_engine

logger = logging.getLogger("app.db.setup")

SETUP_LOCK = 7_264_001  # advisory lock id: only one server process sets the database up


def _has_data(conn: Connection) -> bool:
    existing = set(inspect(conn).get_table_names())
    return any(conn.execute(text(f"SELECT EXISTS (SELECT 1 FROM {table})")).scalar_one()
               for table in (m.__table__.name for m in MODELS.values()) if table in existing)


def _managed_elsewhere(conn: Connection) -> bool:
    """Tables that were not made by the migrations (the test suite's database): leave them alone."""
    tables = set(inspect(conn).get_table_names())
    return "alembic_version" not in tables and any(m.__table__.name in tables for m in MODELS.values())


def _migrate(conn: Connection) -> None:
    """`alembic upgrade head` on this connection. Does nothing when it is up to date."""
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.attributes["connection"] = conn  # see alembic/env.py
    command.upgrade(config, "head")


async def prepare_database(database_url: str, csv_dir: Path) -> bool:
    """Bring the tables up to date; fill an empty database. Returns True if it loaded the CSV data."""
    engine = get_engine(database_url, 0)
    try:
        lock = await engine.connect()
    except OSError as exc:
        url = make_url(database_url)
        raise RuntimeError(f"Cannot connect to the database at {url.host}:{url.port or 5432} "
                           f"({type(exc).__name__}). Check DATABASE_URL.") from exc
    try:
        # Held until the connection closes. A second process waits here, then finds the data.
        await lock.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": SETUP_LOCK})
        async with engine.begin() as conn:
            if await conn.run_sync(_managed_elsewhere):
                return False
            empty = not await conn.run_sync(_has_data)
            await conn.run_sync(_migrate)
        if not empty:
            return False
        logger.info("The database is empty: loading %s", csv_dir)
        counts = await import_csv(database_url, csv_dir)
    finally:
        await lock.close()
    logger.info("Loaded the CSV data into the database: %s", ", ".join(f"{n} {c}" for n, c in counts.items()))
    return True
