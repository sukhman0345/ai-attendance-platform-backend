"""Tool registry: the ONLY way the AI can touch school data.

Each tool wraps a service call with a Pydantic argument model. The model's
arguments are validated before anything runs; there is no raw-query tool.
Write tools are never executed directly by the agent: they produce a preview
and wait for the user's confirmation (see app/ai/pending.py).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError
from pydantic_core import to_jsonable_python

from app.core.exceptions import AppError
from app.core.security import Actor, Role
from app.services.container import Services

Handler = Callable[[Services, Actor, Any], Awaitable[Any]]
MAX_RESULT_CHARS = 8_000
SCHEMA_NOISE = {"title", "minLength", "maxLength", "pattern", "additionalProperties"}
logger = logging.getLogger(__name__)
INTERNAL_ERROR = {"code": "internal_error", "message": "The tool failed unexpectedly; tell the user to try again later"}


@dataclass
class Tool:
    name: str
    description: str
    params: type[BaseModel]
    handler: Handler
    write: bool = False
    roles: tuple[Role, ...] = (Role.ADMIN, Role.TEACHER)
    # Write tools: validate and describe the change without making it.
    # Must return a dict with a human-readable "summary" key. Optional keys: "details" (label -> text,
    # shown on the confirmation card) and "replaces" (see ConversationStore.add_action).
    preview: Handler | None = None

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": clean_schema(self.params)}}


@dataclass
class ToolOutcome:
    ok: bool
    data: Any = None
    error: dict[str, Any] | None = None
    args: dict[str, Any] = field(default_factory=dict)

    def for_model(self) -> str:
        payload = self.data if self.ok else {"error": self.error}
        return to_model_json(payload)


def clean_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Compact JSON schema for the model: $refs inlined, nullable fields as ["string", "null"], and
    validation details (lengths, patterns, null defaults) left out. Every request carries all tool
    schemas, so size matters; parse() still validates arguments with the full Pydantic model."""
    schema = model.model_json_schema()
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(deepcopy(defs[node["$ref"].split("/")[-1]]))
            if isinstance(node.get("properties"), dict):  # property names are data, not schema keywords
                props = {name: walk(v) for name, v in node["properties"].items()}
                return {**walk({k: v for k, v in node.items() if k != "properties"}), "properties": props}
            out = {k: walk(v) for k, v in node.items()
                   if k not in SCHEMA_NOISE and not (k == "default" and v is None)}
            return _merge_nullable(out)
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


def _merge_nullable(node: dict[str, Any]) -> dict[str, Any]:
    """{"anyOf": [X, {"type": "null"}]} -> X that also accepts null."""
    options = node.get("anyOf")
    if not options or len(options) != 2 or {"type": "null"} not in options:
        return node
    inner = next((o for o in options if o != {"type": "null"}), None)
    if inner is None or not isinstance(inner.get("type"), str):
        return node
    merged = {**inner, "type": [inner["type"], "null"]}
    if "enum" in merged:
        merged["enum"] = [*merged["enum"], None]
    return {**merged, **{k: v for k, v in node.items() if k != "anyOf"}}


def to_model_json(payload: Any) -> str:
    """Serialise a result for the model, shrinking long lists so the context stays small."""
    data = to_jsonable_python(payload)
    text = json.dumps(data, ensure_ascii=False, default=str)
    while len(text) > MAX_RESULT_CHARS:
        target = _largest_list(data)
        if target is None or len(target[1]) <= 1:
            return text[:MAX_RESULT_CHARS] + ' ..."[truncated]"'
        holder, items = target
        keep = max(1, len(items) // 2)
        dropped = len(items) - keep
        del items[keep:]
        if isinstance(holder, dict):
            holder["_note"] = f"{dropped} more item(s) not shown; use filters or a smaller limit"
        text = json.dumps(data, ensure_ascii=False, default=str)
    return text


def _largest_list(node: Any, parent: Any = None) -> tuple[Any, list] | None:
    best: tuple[Any, list] | None = None
    if isinstance(node, list):
        best = (parent, node)
        children = node
    elif isinstance(node, dict):
        children = node.values()
    else:
        return None
    for child in children:
        cand = _largest_list(child, node)
        if cand and (best is None or len(json.dumps(cand[1], default=str)) > len(json.dumps(best[1], default=str))):
            best = cand
    return best


class ToolRegistry:
    def __init__(self, tools: list[Tool]) -> None:
        self._tools = {t.name: t for t in tools}

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def all(self) -> list[Tool]:
        return list(self._tools.values())

    def schemas_for(self, actor: Actor) -> list[dict[str, Any]]:
        """Only offer tools the user's role may use."""
        return [t.schema() for t in self._tools.values() if actor.role in t.roles]

    def parse(self, name: str, raw_args: str | dict, actor: Actor) -> tuple[Tool, BaseModel] | ToolOutcome:
        tool = self._tools.get(name)
        if not tool:
            return ToolOutcome(False, error={"code": "unknown_tool", "message": f"No tool named '{name}'"})
        try:
            args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
            args = args or {}
        except json.JSONDecodeError:
            return ToolOutcome(False, error={"code": "invalid_arguments", "message": "Arguments were not valid JSON"})
        if actor.role not in tool.roles:
            return ToolOutcome(False, args=args, error={
                "code": "permission_denied",
                "message": f"A {actor.role.value} is not allowed to use {name}. Tell the user they lack permission."})
        try:
            return tool, tool.params.model_validate(args)
        except ValidationError as exc:
            return ToolOutcome(False, args=args, error={
                "code": "invalid_arguments",
                "message": "Fix these arguments and call the tool again. Never make up a value: if one has to come "
                           "from the user, ask for one of them now and for the others in later messages",
                "details": [{"field": ".".join(map(str, e["loc"])), "error": e["msg"]} for e in exc.errors()]})

    async def execute(self, tool: Tool, args: BaseModel, services: Services, actor: Actor) -> ToolOutcome:
        raw = args.model_dump(mode="json", exclude_none=True)
        try:
            return ToolOutcome(True, data=await tool.handler(services, actor, args), args=raw)
        except AppError as exc:
            return ToolOutcome(False, args=raw, error={"code": exc.code, "message": exc.message,
                                                       "details": to_jsonable_python(exc.details)})
        except Exception:
            logger.exception("Tool %s failed", tool.name)
            return ToolOutcome(False, args=raw, error=INTERNAL_ERROR)

    async def preview(self, tool: Tool, args: BaseModel, services: Services, actor: Actor) -> ToolOutcome:
        raw = args.model_dump(mode="json", exclude_none=True)
        try:
            data = await tool.preview(services, actor, args) if tool.preview else raw
            return ToolOutcome(True, data=data, args=raw)
        except AppError as exc:
            return ToolOutcome(False, args=raw, error={"code": exc.code, "message": exc.message,
                                                       "details": to_jsonable_python(exc.details)})
        except Exception:
            logger.exception("Preview of %s failed", tool.name)
            return ToolOutcome(False, args=raw, error=INTERNAL_ERROR)
