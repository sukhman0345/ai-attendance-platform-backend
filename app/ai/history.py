"""Saved chats: every conversation is a session with its own ID, messages, summary and proposed changes.

Each request loads the session from storage and saves it again, so a chat can be continued
after a restart, from another device, or days later. Chats are private to their user.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from weakref import WeakValueDictionary

from pydantic import TypeAdapter

from app.ai.memory import Conversation, PendingAction
from app.ai.schemas import ConversationPage, ConversationSummary
from app.core.exceptions import NotFoundError
from app.core.security import Actor
from app.repositories import Repositories
from app.schemas.chat import ChatSession

TITLE_LENGTH = 60
_ACTIONS = TypeAdapter(dict[str, PendingAction])
# One request at a time per chat. Shared by all ChatHistory objects (the API makes one per request).
_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def _title(message: str) -> str:
    text = " ".join("".join(c if c.isprintable() else " " for c in message).split())
    return (text if len(text) <= TITLE_LENGTH else text[:TITLE_LENGTH].rstrip() + "…") or "New chat"


def _summary(s: ChatSession) -> ConversationSummary:
    return ConversationSummary(conversation_id=s.session_id, title=s.title, created_at=s.created_at,
                               updated_at=s.updated_at)


class ChatHistory:
    def __init__(self, repos: Repositories) -> None:
        self.r = repos

    @asynccontextmanager
    async def open(self, session_id: str | None, actor: Actor) -> AsyncIterator[Conversation]:
        """The saved chat, locked while it is in use, or a new one. Call save() to keep changes."""
        if session_id is None:
            yield Conversation(conversation_id=uuid.uuid4().hex, user_id=actor.user_id, role=actor.role.value)
            return
        async with _locks.setdefault(session_id, asyncio.Lock()):
            yield await self._load(await self._session(session_id, actor))

    async def list(self, actor: Actor, limit: int = 50, offset: int = 0) -> ConversationPage:
        """The user's own chats, the most recently used first."""
        rows = sorted(await self.r.chat_sessions.list(user_id=actor.user_id, role=actor.role.value),
                      key=lambda s: s.updated_at, reverse=True)
        return ConversationPage(items=[_summary(s) for s in rows[offset:offset + limit]], total=len(rows),
                                limit=limit, offset=offset)

    async def rename(self, session_id: str, title: str, actor: Actor) -> ConversationSummary:
        await self._session(session_id, actor)
        return _summary(await self.r.chat_sessions.update(session_id, {"title": _title(title)}))

    async def delete(self, session_id: str, actor: Actor) -> None:
        async with _locks.setdefault(session_id, asyncio.Lock()):
            await self._session(session_id, actor)
            await self.r.chat_messages.delete_where(session_id=session_id)
            await self.r.chat_sessions.delete(session_id)

    async def save(self, conv: Conversation) -> None:
        state = {"updated_at": conv.updated_at, "summary": conv.summary, "summarized": conv.summarized,
                 "actions": _ACTIONS.dump_json(conv.actions).decode()}
        if not conv.stored:
            conv.title = _title(conv.messages[0]["content"])
            await self.r.chat_sessions.create({
                **state, "session_id": conv.conversation_id, "user_id": conv.user_id, "role": conv.role,
                "title": conv.title, "created_at": conv.created_at})
        await self.r.chat_messages.create_many([
            {"message_id": f"{conv.conversation_id}-{i:06d}", "session_id": conv.conversation_id, "position": i,
             "created_at": conv.updated_at, "content": json.dumps(m)}
            for i, m in enumerate(conv.messages[conv.saved_messages:], start=conv.saved_messages)])
        if conv.stored:
            await self.r.chat_sessions.update(conv.conversation_id, state)
        conv.stored, conv.saved_messages = True, len(conv.messages)

    # ------------------------------------------------------------------ helpers
    async def _session(self, session_id: str, actor: Actor) -> ChatSession:
        session = await self.r.chat_sessions.get(session_id)
        # A chat is private to the user (and role) that started it.
        if not session or session.user_id != actor.user_id or session.role != actor.role.value:
            raise NotFoundError("Chat not found. It may have been deleted.")
        return session

    async def _load(self, s: ChatSession) -> Conversation:
        rows = sorted(await self.r.chat_messages.list(session_id=s.session_id), key=lambda m: m.position)
        return Conversation(
            conversation_id=s.session_id, user_id=s.user_id, role=s.role, title=s.title, summary=s.summary,
            summarized=s.summarized, messages=[json.loads(m.content) for m in rows],
            actions=_ACTIONS.validate_json(s.actions), created_at=s.created_at, updated_at=s.updated_at,
            stored=True, saved_messages=len(rows))
