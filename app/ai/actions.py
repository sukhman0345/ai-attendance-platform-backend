"""Propose-then-confirm: the only way the AI changes school data.

Used by the web chatbot and the MCP server alike:
  propose() validates a write and stores a PendingAction with a preview; nothing changes.
  resolve() runs (or cancels) that action after a person approves it, re-checking
  the role and arguments at that moment.
"""

import logging
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel
from pydantic_core import to_jsonable_python

from app.ai.memory import Conversation, PendingAction
from app.ai.schemas import ConfirmResponse
from app.ai.tools.registry import Tool, ToolOutcome, ToolRegistry
from app.core.exceptions import ConflictError, NotFoundError
from app.core.security import Actor
from app.services.container import Services

logger = logging.getLogger(__name__)


async def propose(registry: ToolRegistry, conv: Conversation, tool: Tool, args: BaseModel,
                  services: Services, actor: Actor) -> tuple[ToolOutcome, PendingAction | None]:
    outcome = await registry.preview(tool, args, services, actor)
    if not outcome.ok:
        return outcome, None
    action = conv.add_action(tool.name, args.model_dump(mode="json", exclude_unset=True),
                             to_jsonable_python(outcome.data))
    logger.info("Pending action %s (%s) by %s via %s", action.action_id, tool.name, actor.user_id, actor.source)
    return outcome, action


def awaiting_confirmation(action: PendingAction, note: str) -> dict[str, Any]:
    return {"status": "awaiting_user_confirmation", "action_id": action.action_id,
            "summary": action.summary, "preview": action.preview, "expires_at": action.expires_at.isoformat(),
            "note": note}


async def resolve(registry: ToolRegistry, conv: Conversation, action_id: str, approve: bool,
                  services: Services, actor: Actor,
                  before_execute: Callable[[], Awaitable[None]] | None = None) -> ConfirmResponse:
    """`before_execute` can save that the change was started, so it cannot run twice after a crash."""
    async with conv.lock:
        action = conv.actions.get(action_id)
        if not action:
            raise NotFoundError(f"Action {action_id} not found in this conversation")
        if action.status == "replaced":
            raise ConflictError("This was replaced by a newer version below. Confirm that one instead.")
        if action.status == "started":
            raise ConflictError("This change was interrupted while it was being saved. Check the record before "
                                "asking for it again.")
        if action.status != "pending":
            raise ConflictError(f"This action was already {action.status}")
        if action.expired:
            action.status = "expired"
            raise ConflictError("This action has expired. Ask the assistant again.")

        if not approve:
            action.status = "rejected"
            return _finish(conv, action, "rejected", f"Cancelled: {action.summary}")

        parsed = registry.parse(action.tool, action.args, actor)  # re-checks role & arguments
        if isinstance(parsed, ToolOutcome):
            outcome = parsed
        else:
            action.status = "started"
            if before_execute:
                await before_execute()
            outcome = await registry.execute(*parsed, services, actor)
        if outcome.ok:
            action.status = "executed"
            logger.info("Action %s (%s) executed by %s via %s", action.action_id, action.tool, actor.user_id,
                        actor.source)
            return _finish(conv, action, "executed", f"Done: {action.summary}", to_jsonable_python(outcome.data))
        action.status = "failed"
        return _finish(conv, action, "failed",
                       f"Could not complete: {action.summary}. Reason: {outcome.error['message']}")


def _finish(conv: Conversation, action: PendingAction, status: str, message: str,
            result: Any = None) -> ConfirmResponse:
    # Recorded in history so the model knows the outcome on the next turn.
    # Hidden in the app, where the confirmation card shows it.
    action.message = message
    conv.messages.append({"role": "assistant", "content": f"[{status.upper()} {action.action_id}] {message}",
                          "meta": {"hidden": True}})
    return ConfirmResponse(action_id=action.action_id, status=status, message=message, result=result)
