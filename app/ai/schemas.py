from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.schemas.common import InputModel, Page


class ChatRequest(InputModel):
    message: str = Field(min_length=1, max_length=4000)
    conversation_id: str | None = Field(None, description="Omit to start a new conversation")


class ToolTrace(BaseModel):
    name: str
    arguments: dict[str, Any]
    ok: bool
    error: str | None = None


class PendingActionView(BaseModel):
    action_id: str
    tool: str
    summary: str
    preview: dict[str, Any]
    expires_at: datetime


class ChatResponse(BaseModel):
    conversation_id: str
    reply: str
    tools_used: list[ToolTrace]
    pending_actions: list[PendingActionView]


class ConfirmRequest(InputModel):
    conversation_id: str
    action_id: str
    approve: bool


class ConfirmResponse(BaseModel):
    action_id: str
    status: Literal["executed", "rejected", "failed"]
    message: str
    result: Any = None


class ActionView(PendingActionView):
    status: str
    message: str | None = None


class MessageView(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    tools_used: list[ToolTrace] = []
    action_ids: list[str] = []  # the changes proposed with this message, see `actions`


class ConversationSummary(BaseModel):
    conversation_id: str
    title: str
    created_at: datetime
    updated_at: datetime


class ConversationPage(Page[ConversationSummary]):
    pass


class ConversationView(ConversationSummary):
    messages: list[MessageView]
    pending_actions: list[PendingActionView]
    actions: list[ActionView]  # every change proposed in this chat, with its outcome


class ConversationRename(InputModel):
    title: str = Field(min_length=1, max_length=120)
