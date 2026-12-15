from datetime import datetime

from app.schemas.common import Entity


class AuditLog(Entity):
    log_id: str
    timestamp: datetime
    actor: str
    actor_role: str
    source: str
    entity: str
    entity_id: str
    action: str
    changes: str | None = None  # JSON text
