"""First start on an empty database: create the tables and load the CSV data.

Runs at every startup with DATA_BACKEND=database, and does nothing as soon as any
school table has a row. So the CSV files are only the starting data; from then on the
database is the one place where records are read, added, changed and deleted.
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


def _create_tables(conn: Connection) -> None:
    """`alembic upgrade head` on this connection."""
    config = Config(str(BACKEND_ROOT / "alembic.ini"))
    config.attributes["connection"] = conn  # see alembic/env.py
    command.upgrade(config, "head")


async def prepare_database(database_url: str, csv_dir: Path) -> bool:
    """Set up an empty database. Returns True if it did, False if there was data already."""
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
            if await conn.run_sync(_has_data):
                return False
            logger.info("The database is empty: creating the tables and loading %s", csv_dir)
            await conn.run_sync(_create_tables)
        counts = await import_csv(database_url, csv_dir)
    finally:
        await lock.close()
    logger.info("Loaded the CSV data into the database: %s", ", ".join(f"{n} {c}" for n, c in counts.items()))
    return True
