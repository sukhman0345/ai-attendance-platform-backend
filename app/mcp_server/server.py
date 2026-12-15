"""Attendance MCP server: the school's tools over the Model Context Protocol.

Any MCP client (Claude Desktop, Claude Code, Cursor, another agent…) can use the
same 32 tools as the web chatbot, with the same rules:

* Arguments are validated by the tools' Pydantic models; there is no raw query tool.
* Each user only sees and can call the tools their role allows.
* Write tools never change data directly. They return a preview and an action_id;
  the change happens only when `confirm_action` is called after the person approves.
  `confirm_action` is marked destructive so MCP clients ask the user before calling it.
* Every executed change is written to the audit log with source "mcp".

The server runs inside the API process (see app/main.py), so it shares the live
data, cache and pending actions with the REST API and the chatbot.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import mcp_types as types
from mcp.server.lowlevel import Server
from pydantic import Field, ValidationError

from app.ai.actions import awaiting_confirmation, propose, resolve
from app.ai.memory import Conversation, ConversationStore
from app.ai.tools.registry import Tool, ToolOutcome, ToolRegistry, clean_schema, to_model_json
from app.core.exceptions import AppError, NotFoundError
from app.core.prompts import load_prompt
from app.core.security import Actor, Source
from app.schemas.common import InputModel
from app.services.container import Services

logger = logging.getLogger(__name__)

SERVER_NAME = "school-attendance"
CONFIRM, CANCEL, PENDING = "confirm_action", "cancel_action", "list_pending_actions"

class ActionArgs(InputModel):
    action_id: str = Field(pattern=r"^act_[0-9a-f]{10}$", description="The action_id returned by a write tool")


class NoArgs(InputModel):
    pass


ACTION_TOOLS = [
    types.Tool(name=PENDING, description="List changes proposed in this session that still await the user's decision.",
               input_schema=clean_schema(NoArgs),
               annotations=types.ToolAnnotations(title="List pending changes", read_only_hint=True)),
    types.Tool(name=CONFIRM, description="Carry out a change the user has explicitly approved. Call this only after "
                                         "showing the user the preview and receiving their approval.",
               input_schema=clean_schema(ActionArgs),
               annotations=types.ToolAnnotations(title="Confirm a proposed change", read_only_hint=False,
                                                 destructive_hint=True, idempotent_hint=False)),
    types.Tool(name=CANCEL, description="Discard a proposed change the user declined. Nothing is changed.",
               input_schema=clean_schema(ActionArgs),
               annotations=types.ToolAnnotations(title="Cancel a proposed change", read_only_hint=False,
                                                 destructive_hint=False, idempotent_hint=True)),
]


def _result(payload: Any, ok: bool = True) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=to_model_json(payload))], is_error=not ok)


def _error(code: str, message: str, details: Any = None) -> types.CallToolResult:
    return _result({"error": {"code": code, "message": message, "details": details}}, ok=False)


class SchoolMCP:
    """Builds the low-level MCP server around the shared tool registry."""

    def __init__(self, get_services: Callable[[], Services], registry: ToolRegistry, store: ConversationStore,
                 identify: Callable[[Any], Actor]) -> None:
        self._get_services = get_services
        self.registry = registry
        self.store = store
        self._identify = identify  # request context -> Actor
        self._sessions: dict[tuple[str, str], str] = {}  # (user, role) -> conversation holding their actions
        self.server = Server(SERVER_NAME, version="0.1.0", title="School Attendance Platform",
                             instructions=load_prompt("mcp_server_instructions"), on_list_tools=self._list_tools,
                             on_call_tool=self._call_tool)

    # ------------------------------------------------------------------ helpers
    def _actor(self, ctx: Any) -> Actor:
        return replace(self._identify(ctx), source=Source.MCP)

    def _conversation(self, actor: Actor) -> Conversation:
        """Pending actions are kept per user, so they survive reconnects and stateless HTTP requests."""
        key = (actor.user_id, actor.role.value)
        if cid := self._sessions.get(key):
            try:
                return self.store.get(cid, actor)
            except NotFoundError:
                pass
        conv = self.store.get_or_create(None, actor)
        self._sessions[key] = conv.conversation_id
        return conv

    @staticmethod
    def _describe(tool: Tool) -> types.Tool:
        return types.Tool(
            name=tool.name,
            description=tool.description + (" " + load_prompt("mcp_write_tool_note") if tool.write else ""),
            input_schema=clean_schema(tool.params),
            annotations=types.ToolAnnotations(read_only_hint=not tool.write, destructive_hint=False,
                                              idempotent_hint=not tool.write, open_world_hint=False),
        )

    # ------------------------------------------------------------------ handlers
    async def _list_tools(self, ctx: Any, params: Any) -> types.ListToolsResult:
        actor = self._actor(ctx)
        tools = [self._describe(t) for t in self.registry.all() if actor.role in t.roles]
        return types.ListToolsResult(tools=tools + ACTION_TOOLS)

    async def _call_tool(self, ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
        try:
            actor = self._actor(ctx)
        except AppError as exc:
            return _error(exc.code, exc.message)
        name, args = params.name, dict(params.arguments or {})
        services = self._get_services()
        logger.info("MCP tool %s called by %s (%s)", name, actor.user_id, actor.role)

        if name in (PENDING, CONFIRM, CANCEL):
            return await self._action_tool(name, args, services, actor)

        parsed = self.registry.parse(name, args, actor)
        if isinstance(parsed, ToolOutcome):
            return _result({"error": parsed.error}, ok=False)
        tool, model_args = parsed
        if tool.write:
            conv = self._conversation(actor)
            outcome, action = await propose(self.registry, self.store, conv, tool, model_args, services, actor)
            if not action:
                return _result({"error": outcome.error}, ok=False)
            return _result(awaiting_confirmation(action, load_prompt("mcp_write_pending_note")))
        outcome = await self.registry.execute(tool, model_args, services, actor)
        return _result(outcome.data if outcome.ok else {"error": outcome.error}, ok=outcome.ok)

    async def _action_tool(self, name: str, args: dict[str, Any], services: Services,
                           actor: Actor) -> types.CallToolResult:
        conv = self._conversation(actor)
        if name == PENDING:
            return _result([{"action_id": a.action_id, "tool": a.tool, "summary": a.summary,
                             "expires_at": a.expires_at.isoformat()} for a in conv.open_actions()])
        try:
            action_id = ActionArgs.model_validate(args).action_id
        except ValidationError:
            return _error("invalid_arguments", "Give the action_id returned by the write tool, e.g. act_1a2b3c4d5e")
        try:
            res = await resolve(self.registry, conv, action_id, name == CONFIRM, services, actor)
        except AppError as exc:
            return _error(exc.code, exc.message)
        return _result(res.model_dump(mode="json"), ok=res.status in ("executed", "rejected"))
