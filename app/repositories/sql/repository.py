"""PostgreSQL implementation of the Repository interface (SQLAlchemy 2.x, async).

Behaves exactly like the CSV repository, so services do not notice the switch:
same filters, same validation errors, same generated IDs (S0001, A000123, …).
Rows are always returned as the immutable Pydantic entities from app/schemas.

Each call is its own transaction. New IDs are generated under a PostgreSQL
advisory lock per table, so several API processes cannot hand out the same ID.

Reads are served from an in-memory copy of the table (like the CSV backend, so
analytics over 60,000 attendance rows stay fast). Before each read the copy is
checked against the table's change counter (app/db/change_tracking.py, one tiny
query); if anything changed it is reloaded in a consistent snapshot. Changes
made by other processes or by hand are therefore always seen.

With cached=False (tables that change all the time), reads query the database directly.
"""

from __future__ import annotations

import asyncio
import zlib
from collections.abc import Iterable
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Integer, delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.exceptions import ConflictError, NotFoundError, ValidationFailedError
from app.db.models import Base
from app.repositories.base import Repository, T


def _matches(row: Any, filters: dict[str, Any]) -> bool:
    for name, expected in filters.items():
        value = getattr(row, name)
        if value not in expected if isinstance(expected, frozenset) else value != expected:
            return False
    return True


class SqlRepository(Repository[T]):
    def __init__(self, sessions: async_sessionmaker[AsyncSession], model: type[Base], entity: type[T], pk: str,
                 id_prefix: str, id_width: int, cached: bool = True) -> None:
        self.sessions = sessions
        self.model = model
        self.table = model.__table__
        self.entity = entity
        self.pk = pk
        self.id_prefix = id_prefix
        self.id_width = id_width
        self.cached = cached
        self._pk_col = self.table.c[pk]
        self._columns = [c.name for c in self.table.columns]
        self._lock_key = zlib.crc32(self.table.name.encode())  # advisory lock id for this table
        self._cache: tuple[int, dict[str, T]] | None = None  # (table version, rows by id)
        self._reload_lock = asyncio.Lock()

    # ------------------------------------------------------------ helpers
    def _to_entity(self, row: Any) -> T:
        return self.entity.model_validate(dict(row))

    def _validate(self, data: dict[str, Any]) -> T:
        try:
            return self.entity.model_validate(data)
        except ValidationError as exc:
            errors = [{"field": ".".join(map(str, e["loc"])), "error": e["msg"]} for e in exc.errors()]
            raise ValidationFailedError(f"Invalid {self.entity.__name__} data", errors) from exc

    def _values(self, entity: T) -> dict[str, Any]:
        data = entity.model_dump()
        return {c: data.get(c) for c in self._columns}

    def _where(self, filters: dict[str, Any]) -> list[Any]:
        clauses = []
        for name, value in filters.items():
            if value is None:
                continue
            col = self.table.c[name]
            clauses.append(col.in_(list(value)) if isinstance(value, (list, set, tuple, frozenset)) else col == value)
        return clauses

    async def _next_number(self, session: AsyncSession) -> int:
        start = len(self.id_prefix) + 1
        number = func.substring(self._pk_col, start).cast(Integer)
        pattern = f"^{self.id_prefix}[0-9]+$"
        stmt = select(func.coalesce(func.max(number), 0)).where(self._pk_col.op("~")(pattern))
        return (await session.execute(stmt)).scalar_one()

    @staticmethod
    def _integrity_error(exc: IntegrityError, what: str) -> Exception:
        reason = str(exc.orig).split("\n")[0] if exc.orig else str(exc)
        if "foreign key" in reason.lower():
            return ValidationFailedError(f"{what} refers to a record that does not exist", [{"error": reason}])
        return ConflictError(f"{what} conflicts with an existing record", [{"error": reason}])

    async def load(self) -> None:
        """Fail fast at startup if the database is unreachable, and warm the cache."""
        if self.cached:
            await self._rows()
        else:
            await self._select(self._pk_col.is_(None))  # no rows, but fails if the table is missing

    _VERSION = text("SELECT version FROM table_versions WHERE table_name = :t")

    async def _rows(self) -> dict[str, T]:
        """The whole table by id, current as of this call."""
        async with self.sessions() as session:
            version = (await session.execute(self._VERSION, {"t": self.table.name})).scalar_one_or_none()
        if version is None:
            raise RuntimeError("Table change tracking is missing: run `alembic upgrade head`")
        if self._cache and self._cache[0] == version:
            return self._cache[1]
        async with self._reload_lock:
            if self._cache and self._cache[0] == version:
                return self._cache[1]
            async with self.sessions() as session:
                # One snapshot for the counter and the rows, so they always match.
                await session.connection(execution_options={"isolation_level": "REPEATABLE READ"})
                current = (await session.execute(self._VERSION, {"t": self.table.name})).scalar_one()
                rows = (await session.execute(select(self.table).order_by(self._pk_col))).mappings().all()
            data = {r[self.pk]: self._to_entity(r) for r in rows}
            self._cache = (current, data)
            return data

    async def _select(self, *clauses: Any) -> list[T]:
        async with self.sessions() as session:
            rows = await session.execute(select(self.table).where(*clauses).order_by(self._pk_col))
            return [self._to_entity(r) for r in rows.mappings()]

    # ------------------------------------------------------------ reads
    async def get(self, entity_id: str) -> T | None:
        if not self.cached:
            return next(iter(await self._select(self._pk_col == entity_id)), None)
        return (await self._rows()).get(entity_id)

    async def list(self, **filters: Any) -> list[T]:
        if not self.cached:
            return await self._select(*self._where(filters))
        rows = (await self._rows()).values()
        filters = {k: (frozenset(v) if isinstance(v, (list, set, tuple, frozenset)) else v)
                   for k, v in filters.items() if v is not None}
        if not filters:
            return list(rows)
        return [r for r in rows if _matches(r, filters)]

    # ------------------------------------------------------------ writes
    async def create(self, data: dict[str, Any]) -> T:
        return (await self.create_many([data]))[0]

    async def create_many(self, items: Iterable[dict[str, Any]]) -> list[T]:
        items = list(items)
        if not items:
            return []
        async with self.sessions() as session, session.begin():
            await session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": self._lock_key})
            needs_id = any(not data.get(self.pk) for data in items)
            next_no = await self._next_number(session) + 1 if needs_id else 0
            created: list[T] = []
            for data in items:
                if not data.get(self.pk):
                    data = {**data, self.pk: f"{self.id_prefix}{next_no:0{self.id_width}d}"}
                    next_no += 1
                created.append(self._validate(data))
            ids = [getattr(e, self.pk) for e in created]
            existing = (await session.execute(select(self._pk_col).where(self._pk_col.in_(ids)))).scalars().first()
            if existing or len(set(ids)) != len(ids):
                raise ConflictError(f"{self.entity.__name__} {existing or 'id'} already exists")
            try:
                await session.execute(self.table.insert(), [self._values(e) for e in created])
                await session.flush()
            except IntegrityError as exc:
                raise self._integrity_error(exc, self.entity.__name__) from None
        return created

    async def update(self, entity_id: str, changes: dict[str, Any]) -> T:
        return (await self.update_many({entity_id: changes}))[0]

    async def update_many(self, changes_by_id: dict[str, dict[str, Any]]) -> list[T]:
        if not changes_by_id:
            return []
        async with self.sessions() as session, session.begin():
            stmt = select(self.table).where(self._pk_col.in_(list(changes_by_id))).with_for_update()
            current = {r[self.pk]: r for r in (await session.execute(stmt)).mappings().all()}
            updated: list[T] = []
            for entity_id, changes in changes_by_id.items():
                if entity_id not in current:
                    raise NotFoundError(f"{self.entity.__name__} {entity_id} not found")
                changes = {k: v for k, v in changes.items() if k != self.pk}
                entity = self._validate({**dict(current[entity_id]), **changes})
                values = self._values(entity)
                values.pop(self.pk)
                try:
                    await session.execute(self.table.update().where(self._pk_col == entity_id).values(**values))
                except IntegrityError as exc:
                    raise self._integrity_error(exc, self.entity.__name__) from None
                updated.append(entity)
        return updated

    async def delete(self, entity_id: str) -> None:
        async with self.sessions() as session, session.begin():
            try:
                result = await session.execute(delete(self.table).where(self._pk_col == entity_id))
            except IntegrityError as exc:
                raise ConflictError(f"{self.entity.__name__} {entity_id} is still referenced by other records",
                                    [{"error": str(exc.orig).split(chr(10))[0]}]) from None
            if result.rowcount == 0:
                raise NotFoundError(f"{self.entity.__name__} {entity_id} not found")

    async def delete_where(self, **filters: Any) -> int:
        clauses = self._where(filters)
        if not clauses:
            raise ValueError("delete_where needs at least one filter")
        async with self.sessions() as session, session.begin():
            try:
                result = await session.execute(delete(self.table).where(*clauses))
            except IntegrityError as exc:
                raise ConflictError(f"Some {self.entity.__name__} records are still referenced by other records",
                                    [{"error": str(exc.orig).split(chr(10))[0]}]) from None
            return result.rowcount
