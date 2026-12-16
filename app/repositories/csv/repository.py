"""CSV-file repository.

- Rows are loaded once into memory (dict keyed by primary key, file order kept).
- Every write rewrites the file atomically (temp file + os.replace), so a crash
  never leaves a half-written CSV.
- An asyncio lock per file serialises writes and ID generation.
"""

from __future__ import annotations

import asyncio
import csv
import os
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.exceptions import ConflictError, NotFoundError, ValidationFailedError
from app.repositories.base import Repository, T


csv.field_size_limit(10_000_000)  # the default (128 KB) is too small for a long chat's proposed changes


def _matches(row: Any, filters: dict[str, Any]) -> bool:
    for field, expected in filters.items():
        value = getattr(row, field)
        if isinstance(expected, (list, set, tuple, frozenset)):
            if value not in expected:
                return False
        elif value != expected:
            return False
    return True


class CsvRepository(Repository[T]):
    def __init__(self, path: Path, entity: type[T], pk: str, id_prefix: str = "", id_width: int = 4):
        self.path = path
        self.entity = entity
        self.pk = pk
        self.id_prefix = id_prefix
        self.id_width = id_width
        self.fields = list(entity.model_fields)
        self._rows: dict[str, T] | None = None
        self._lock = asyncio.Lock()

    # ------------------------------------------------------------ io
    def _read_file(self) -> dict[str, T]:
        if not self.path.exists():
            return {}
        with open(self.path, newline="", encoding="utf-8") as fh:
            rows = [self.entity.model_validate(r) for r in csv.DictReader(fh)]
        return {getattr(r, self.pk): r for r in rows}

    def _write_file(self, rows: list[T]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".csv.tmp")
        with open(tmp, "w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=self.fields)
            writer.writeheader()
            for row in rows:
                writer.writerow({k: ("" if v is None else v) for k, v in row.model_dump(mode="json").items()})
        os.replace(tmp, self.path)

    async def _data(self) -> dict[str, T]:
        if self._rows is None:
            async with self._lock:
                if self._rows is None:
                    self._rows = await asyncio.to_thread(self._read_file)
        return self._rows

    async def _commit(self, rows: dict[str, T]) -> None:
        await asyncio.to_thread(self._write_file, list(rows.values()))
        self._rows = rows

    async def load(self) -> None:
        await self._data()

    # ------------------------------------------------------------ helpers
    def _validate(self, data: dict[str, Any]) -> T:
        try:
            return self.entity.model_validate(data)
        except ValidationError as exc:
            errors = [{"field": ".".join(map(str, e["loc"])), "error": e["msg"]} for e in exc.errors()]
            raise ValidationFailedError(f"Invalid {self.entity.__name__} data", errors) from exc

    def _next_id(self, rows: dict[str, T]) -> str:
        pattern = re.compile(rf"^{re.escape(self.id_prefix)}(\d+)$")
        highest = max((int(m.group(1)) for k in rows if (m := pattern.match(k))), default=0)
        return f"{self.id_prefix}{highest + 1:0{self.id_width}d}"

    def _prepare(self, data: dict[str, Any], rows: dict[str, T]) -> T:
        if not data.get(self.pk):
            data = {**data, self.pk: self._next_id(rows)}
        entity = self._validate(data)
        if getattr(entity, self.pk) in rows:
            raise ConflictError(f"{self.entity.__name__} {getattr(entity, self.pk)} already exists")
        return entity

    # ------------------------------------------------------------ reads
    async def get(self, entity_id: str) -> T | None:
        return (await self._data()).get(entity_id)

    async def list(self, **filters: Any) -> list[T]:
        rows = (await self._data()).values()
        filters = {k: (frozenset(v) if isinstance(v, (list, set, tuple)) else v)
                   for k, v in filters.items() if v is not None}
        if not filters:
            return list(rows)
        return [r for r in rows if _matches(r, filters)]

    # ------------------------------------------------------------ writes
    async def create(self, data: dict[str, Any]) -> T:
        return (await self.create_many([data]))[0]

    async def create_many(self, items: Iterable[dict[str, Any]]) -> list[T]:
        await self._data()
        async with self._lock:
            rows = dict(self._rows)
            created = []
            for data in items:
                entity = self._prepare(data, rows)
                rows[getattr(entity, self.pk)] = entity
                created.append(entity)
            if created:
                await self._commit(rows)
            return created

    async def update(self, entity_id: str, changes: dict[str, Any]) -> T:
        return (await self.update_many({entity_id: changes}))[0]

    async def update_many(self, changes_by_id: dict[str, dict[str, Any]]) -> list[T]:
        await self._data()
        async with self._lock:
            rows = dict(self._rows)
            updated = []
            for entity_id, changes in changes_by_id.items():
                current = rows.get(entity_id)
                if current is None:
                    raise NotFoundError(f"{self.entity.__name__} {entity_id} not found")
                changes = {k: v for k, v in changes.items() if k != self.pk}
                entity = self._validate({**current.model_dump(), **changes})
                rows[entity_id] = entity
                updated.append(entity)
            if updated:
                await self._commit(rows)
            return updated

    async def delete(self, entity_id: str) -> None:
        await self._data()
        async with self._lock:
            if entity_id not in self._rows:
                raise NotFoundError(f"{self.entity.__name__} {entity_id} not found")
            rows = dict(self._rows)
            del rows[entity_id]
            await self._commit(rows)

    async def delete_where(self, **filters: Any) -> int:
        filters = {k: v for k, v in filters.items() if v is not None}
        if not filters:
            raise ValueError("delete_where needs at least one filter")
        await self._data()
        async with self._lock:
            rows = {k: r for k, r in self._rows.items() if not _matches(r, filters)}
            removed = len(self._rows) - len(rows)
            if removed:
                await self._commit(rows)
            return removed
