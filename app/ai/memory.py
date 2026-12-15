"""In-memory conversations and pending (unconfirmed) actions.

Kept in process memory for now: fine for development and a single server.
Phase 6 can move both to the database without changing the agent.
"""

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any

from app.core.exceptions import NotFoundError
from app.core.security import Actor

MAX_MESSAGES = 40  # history sent to the model (system prompt excluded)
MAX_HISTORY_CHARS = 8_000  # older turns beyond this are left out (the latest turn is always sent)
MAX_OLD_RESULT_CHARS = 1_500  # tool results of earlier turns are shortened to this
ACTION_TTL = timedelta(minutes=15)
CONVERSATION_TTL = timedelta(hours=12)


def _now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class PendingAction:
    action_id: str
    conversation_id: str
    tool: str
    args: dict[str, Any]
    summary: str
    preview: dict[str, Any]
    created_at: datetime = field(default_factory=_now)
    status: str = "pending"  # pending | executed | rejected | failed

    @property
    def expires_at(self) -> datetime:
        return self.created_at + ACTION_TTL

    @property
    def expired(self) -> bool:
        return _now() > self.expires_at


def _shorten(message: dict[str, Any]) -> dict[str, Any]:
    content = message.get("content") or ""
    if message["role"] != "tool" or len(content) <= MAX_OLD_RESULT_CHARS:
        return message
    return {**message, "content": content[:MAX_OLD_RESULT_CHARS] + " ...[shortened: call the tool again for the rest]"}


@dataclass
class Conversation:
    conversation_id: str
    user_id: str
    role: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    actions: dict[str, PendingAction] = field(default_factory=dict)
    created_at: datetime = field(default_factory=_now)
    updated_at: datetime = field(default_factory=_now)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock, repr=False)

    def history(self) -> list[dict[str, Any]]:
        """Recent whole turns within the size limits, never starting in the middle of a tool exchange."""
        msgs = [_shorten(m) for m in self.messages[-MAX_MESSAGES:]]
        starts = [i for i, m in enumerate(msgs) if m["role"] == "user"]
        if not starts:
            return []
        start = starts[-1]
        for i in reversed(starts[:-1]):
            if len(json.dumps(msgs[i:], ensure_ascii=False)) > MAX_HISTORY_CHARS:
                break
            start = i
        return msgs[start:]

    def open_actions(self) -> list[PendingAction]:
        return [a for a in self.actions.values() if a.status == "pending" and not a.expired]


class ConversationStore:
    def __init__(self) -> None:
        self._items: dict[str, Conversation] = {}

    def _purge(self) -> None:
        cutoff = _now() - CONVERSATION_TTL
        for cid in [c for c, v in self._items.items() if v.updated_at < cutoff]:
            del self._items[cid]

    def get_or_create(self, conversation_id: str | None, actor: Actor) -> Conversation:
        self._purge()
        if conversation_id:
            return self.get(conversation_id, actor)
        conv = Conversation(conversation_id=uuid.uuid4().hex, user_id=actor.user_id, role=actor.role.value)
        self._items[conv.conversation_id] = conv
        return conv

    def get(self, conversation_id: str, actor: Actor) -> Conversation:
        conv = self._items.get(conversation_id)
        # A conversation is private to the user (and role) that started it.
        if not conv or conv.user_id != actor.user_id or conv.role != actor.role.value:
            raise NotFoundError("Conversation not found or expired. Start a new one.")
        return conv

    def delete(self, conversation_id: str, actor: Actor) -> None:
        self.get(conversation_id, actor)
        del self._items[conversation_id]

    @staticmethod
    def add_action(conv: Conversation, tool: str, args: dict[str, Any], preview: dict[str, Any]) -> PendingAction:
        action = PendingAction(action_id=f"act_{uuid.uuid4().hex[:10]}", conversation_id=conv.conversation_id,
                               tool=tool, args=args, summary=str(preview.get("summary", tool)), preview=preview)
        conv.actions[action.action_id] = action
        return action
