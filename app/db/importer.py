"""Move data between the CSV files and PostgreSQL.

import_csv: CSV -> PostgreSQL (fast bulk COPY, parents before children).
export_csv: PostgreSQL -> CSV files in the same format (backups, validation).

Every row is validated with the same Pydantic entities the app uses, and the
database's own constraints (foreign keys, unique, checks) verify the rest.
"""

from __future__ import annotations

from pathlib import Path

from sqlalchemy import func, select, text

from app.db.models import MODELS
from app.db.session import get_engine


def _engine(url: str):
    return get_engine(url, 0)  # no pool: scripts and tests run their own event loops
from app.repositories import TABLES
from app.repositories.csv.repository import CsvRepository


async def table_counts(database_url: str) -> dict[str, int]:
    async with _engine(database_url).connect() as conn:
        return {name: (await conn.execute(select(func.count()).select_from(model.__table__))).scalar_one()
                for name, model in MODELS.items()}


async def import_csv(database_url: str, csv_dir: Path, reset: bool = False,
                     tables: list[str] | None = None) -> dict[str, int]:
    """Load the CSV files into their tables in one transaction. Returns rows imported per table.

    `tables` limits the import to some tables (e.g. ["users"] to add accounts to a database
    that already has school data); those tables must be empty unless reset is given.
    """
    names = list(MODELS) if tables is None else [n for n in MODELS if n in tables]
    if unknown := set(tables or []) - set(MODELS):
        raise RuntimeError(f"Unknown table(s): {', '.join(sorted(unknown))}. Choose from: {', '.join(MODELS)}")
    existing = await table_counts(database_url)
    if any(existing[n] for n in names) and not reset:
        raise RuntimeError("The database already has data. Use reset=True (--reset) to replace it.")

    loaded = {}
    for name in names:
        stem, entity, pk, prefix, width = TABLES[name]
        loaded[name] = await CsvRepository(csv_dir / f"{stem}.csv", entity, pk, prefix, width).list()

    async with _engine(database_url).begin() as conn:
        if reset:
            await conn.execute(text(f"TRUNCATE {', '.join(MODELS[n].__table__.name for n in names)} CASCADE"))
        raw = (await conn.get_raw_connection()).driver_connection  # asyncpg connection
        for name in names:
            model = MODELS[name]
            columns = [c.name for c in model.__table__.columns]
            records = [tuple(e.model_dump().get(c) for c in columns) for e in loaded[name]]
            if records:
                await raw.copy_records_to_table(model.__table__.name, records=records, columns=columns)
    return {name: len(rows) for name, rows in loaded.items()}


async def export_csv(database_url: str, out_dir: Path) -> dict[str, int]:
    """Write every table to <out_dir>/<file>.csv in exactly the format the CSV backend uses."""
    from app.db.session import session_factory
    from app.repositories.sql.repository import SqlRepository

    sessions = session_factory(database_url, 0)
    written = {}
    for name, model in MODELS.items():
        stem, entity, pk, prefix, width = TABLES[name]
        rows = await SqlRepository(sessions, model, entity, pk, prefix, width).list()
        CsvRepository(out_dir / f"{stem}.csv", entity, pk, prefix, width)._write_file(rows)
        written[name] = len(rows)
    return written
