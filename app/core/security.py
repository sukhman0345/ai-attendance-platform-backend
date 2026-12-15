"""Who is performing an action. Built from the signed-in user account on every
request (see api/deps.py and services/auth_service.py).

For a teacher, `user_id` is their teacher ID (e.g. T009), because services use it
to check which classes they teach. For an admin it is their username."""

from dataclasses import dataclass
from enum import StrEnum

from app.core.exceptions import PermissionDeniedError


class Role(StrEnum):
    ADMIN = "admin"
    TEACHER = "teacher"


class Source(StrEnum):
    API = "api"
    CHATBOT = "chatbot"
    MCP = "mcp"
    SYSTEM = "system"


@dataclass(frozen=True)
class Actor:
    user_id: str
    role: Role
    source: Source = Source.API
    account_id: str | None = None  # the users.user_id of the signed-in account

    @property
    def is_admin(self) -> bool:
        return self.role == Role.ADMIN

    def require(self, *roles: Role, action: str = "perform this action") -> None:
        if self.role not in roles:
            allowed = ", ".join(r.value for r in roles)
            raise PermissionDeniedError(f"Only {allowed} users can {action}.")


SYSTEM_ACTOR = Actor(user_id="system", role=Role.ADMIN, source=Source.SYSTEM)
