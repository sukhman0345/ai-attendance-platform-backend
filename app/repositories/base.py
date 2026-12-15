"""Storage-agnostic repository interface.

Services only talk to this interface. The CSV implementation is used for
testing now; a SQLAlchemy implementation will replace it later without any
change to services, API routes or the AI layer.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from typing import Any, Generic, TypeVar

from app.schemas.common import Entity

T = TypeVar("T", bound=Entity)


class Repository(ABC, Generic[T]):
    entity: type[T]
    pk: str

    @abstractmethod
    async def get(self, entity_id: str) -> T | None: ...

    @abstractmethod
    async def list(self, **filters: Any) -> list[T]:
        """Equality filters. A list/set/tuple value means "one of"; None is ignored."""

    async def count(self, **filters: Any) -> int:
        return len(await self.list(**filters))

    async def first(self, **filters: Any) -> T | None:
        rows = await self.list(**filters)
        return rows[0] if rows else None

    @abstractmethod
    async def create(self, data: dict[str, Any]) -> T:
        """Validate and insert. Generates the primary key when it is missing."""

    @abstractmethod
    async def create_many(self, items: Iterable[dict[str, Any]]) -> list[T]: ...

    @abstractmethod
    async def update(self, entity_id: str, changes: dict[str, Any]) -> T: ...

    @abstractmethod
    async def update_many(self, changes_by_id: dict[str, dict[str, Any]]) -> list[T]: ...

    @abstractmethod
    async def delete(self, entity_id: str) -> None: ...

    @abstractmethod
    async def delete_where(self, **filters: Any) -> int: ...
