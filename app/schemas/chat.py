from datetime import datetime

from app.schemas.common import Entity


class ChatSession(Entity):
    """One chat with the assistant. Private to the user who started it."""

    session_id: str
    user_id: str  # Actor.user_id: teacher ID, or username for admins
    role: str
    title: str
    created_at: datetime
    updated_at: datetime
    summary: str | None = None  # of the first `summarized` messages, once a chat is too long to send whole
    summarized: int = 0
    actions: str  # JSON: the changes proposed in this chat and what became of them


class ChatMessage(Entity):
    """One message of a chat, in order. `content` is JSON in the format the AI model uses."""

    message_id: str
    session_id: str
    position: int
    created_at: datetime
    content: str
