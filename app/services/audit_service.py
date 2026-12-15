import json
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel

from app.core.security import Actor
from app.repositories import Repositories
from app.schemas.audit import AuditLog


def diff(before: BaseModel, after: BaseModel) -> dict[str, list[Any]]:
    """{field: [old, new]} for every changed field."""
    old, new = before.model_dump(mode="json"), after.model_dump(mode="json")
    return {k: [old[k], new[k]] for k in new if old.get(k) != new[k]}


class AuditService:
    def __init__(self, repos: Repositories) -> None:
        self.repo = repos.audit_logs

    async def record(self, actor: Actor, entity: str, entity_id: str, action: str, changes: Any = None) -> AuditLog:
        return await self.repo.create({
            "timestamp": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "actor": actor.user_id,
            "actor_role": actor.role.value,
            "source": actor.source.value,
            "entity": entity,
            "entity_id": entity_id,
            "action": action,
            "changes": json.dumps(changes, default=str) if changes is not None else None,
        })

    async def list(self, entity: str | None = None, entity_id: str | None = None,
                   source: str | None = None, limit: int = 50) -> list[AuditLog]:
        rows = await self.repo.list(entity=entity, entity_id=entity_id, source=source)
        return sorted(rows, key=lambda r: r.log_id, reverse=True)[:limit]
