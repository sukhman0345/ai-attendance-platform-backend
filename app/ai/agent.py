"""The chatbot: an LLM tool-calling loop over the school services.

Flow for one user message:
  1. Send system prompt + history + message + allowed tool schemas to the LLM.
  2. For each tool call: validate arguments, check the role, then
       - read tool  -> run the service, return real data to the model
       - write tool -> build a preview and store a PendingAction; nothing changes
  3. Repeat until the model answers in text (or the iteration cap is hit).
Write actions run only when the user confirms them via `confirm()`.
"""

import logging
from collections.abc import Callable
from dataclasses import replace
from typing import Any

from app.ai.actions import awaiting_confirmation, propose, resolve
from app.ai.history import ChatHistory
from app.ai.llm import AIProviderError, LLMClient, ToolCall
from app.ai.memory import Conversation, PendingAction
from app.ai.memory import _now as utcnow
from app.ai.prompts import (
    chat_system_prompt, earlier_conversation, history_summary_request, tool_limit_reached, write_pending_note,
)
from app.ai.schemas import (
    ActionView, ChatRequest, ChatResponse, ConfirmRequest, ConfirmResponse, ConversationView, MessageView,
    PendingActionView, ToolTrace,
)
from app.ai.tools.registry import ToolOutcome, ToolRegistry, to_model_json
from app.core.security import Actor, Source
from app.services.container import Services

logger = logging.getLogger(__name__)
# Shown to the user (not sent as an instruction) when the AI service fails after preparing a change.
PREPARED_REPLY = ("The preview below is ready. Please check it, then confirm or cancel. The AI service became "
                  "unavailable before I could finish, so if you asked for anything else, please ask again in a minute.")


def _view(a: PendingAction) -> PendingActionView:
    return PendingActionView(action_id=a.action_id, tool=a.tool, summary=a.summary, preview=a.preview,
                             expires_at=a.expires_at)


class ChatAgent:
    def __init__(self, llm_factory: Callable[[], LLMClient], services: Services, registry: ToolRegistry,
                 max_iterations: int = 6) -> None:
        self._llm_factory = llm_factory
        self.services = services
        self.registry = registry
        self.history = ChatHistory(services.repos)
        self.max_iterations = max_iterations

    # ------------------------------------------------------------------ chat
    async def chat(self, req: ChatRequest, actor: Actor) -> ChatResponse:
        actor = replace(actor, source=Source.CHATBOT)
        llm = self._llm_factory()  # fails fast if AI is not configured
        async with self.history.open(req.conversation_id, actor) as conv:
            await self._summarise_older(llm, conv)
            known_actions = set(conv.actions)
            turn: list[dict[str, Any]] = [{"role": "user", "content": req.message}]
            traces: list[ToolTrace] = []
            tools = self.registry.schemas_for(actor)
            reply: str | None = None

            proposed = 0
            for _ in range(self.max_iterations):
                try:
                    resp = await llm.chat(self._messages(actor, conv, turn), tools)
                except AIProviderError as exc:
                    if not proposed:
                        raise
                    # A change is already prepared: show its preview instead of losing it.
                    logger.warning("Provider failed after %d proposal(s): %s", proposed, exc.message)
                    reply = PREPARED_REPLY
                    break
                if not resp.tool_calls:
                    reply = resp.content
                    break
                turn.append({"role": "assistant", "content": resp.content or "", "tool_calls": [
                    {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                    for c in resp.tool_calls]})
                for call in resp.tool_calls:
                    known = len(conv.actions)
                    content, trace = await self._run_call(call, conv, actor)
                    proposed += len(conv.actions) - known
                    traces.append(trace)
                    turn.append({"role": "tool", "tool_call_id": call.id, "content": content})
            else:
                logger.warning("Tool-call limit reached in conversation %s", conv.conversation_id)
                resp = await llm.chat(self._messages(actor, conv, turn) + [{
                    "role": "user", "content": tool_limit_reached()}], None)
                reply = resp.content

            reply = reply or "Sorry, I could not produce an answer. Please rephrase your question."
            # "meta" is what the app shows around the reply when the chat is opened again.
            turn.append({"role": "assistant", "content": reply, "meta": {
                "tools": [t.model_dump(mode="json") for t in traces],
                "action_ids": [a for a in conv.actions if a not in known_actions]}})
            conv.messages.extend(turn)
            conv.updated_at = utcnow()
            await self.history.save(conv)
            return ChatResponse(conversation_id=conv.conversation_id, reply=reply, tools_used=traces,
                                pending_actions=[_view(a) for a in conv.open_actions()])

    def _messages(self, actor: Actor, conv: Conversation, turn: list[dict[str, Any]]) -> list[dict[str, Any]]:
        system = chat_system_prompt(actor)
        if conv.summary:
            system += "\n\n" + earlier_conversation(conv.summary)
        return [{"role": "system", "content": system}, *conv.history(), *turn]

    @staticmethod
    async def _summarise_older(llm: LLMClient, conv: Conversation) -> None:
        """In a long chat, turns that no longer fit are kept as a summary instead of being forgotten."""
        end = conv.summary_due()
        if end is None:
            return
        try:
            resp = await llm.chat([
                {"role": "system", "content": history_summary_request()},
                {"role": "user", "content": conv.transcript(end)}], None)
        except AIProviderError as exc:
            logger.warning("Could not summarise conversation %s: %s", conv.conversation_id, exc.message)
            return  # the recent turns are still sent; tried again with the next message
        if resp.content:
            # Added to the earlier notes, not merged with them by the model: it tends to drop the oldest facts.
            conv.summary = "\n\n".join(filter(None, [conv.summary, resp.content.strip()]))
            conv.summarized = end

    async def _run_call(self, call: ToolCall, conv: Conversation, actor: Actor) -> tuple[str, ToolTrace]:
        parsed = self.registry.parse(call.name, call.arguments, actor)
        if isinstance(parsed, ToolOutcome):
            outcome = parsed
        else:
            tool, args = parsed
            if tool.write:
                outcome, action = await propose(self.registry, conv, tool, args, self.services, actor)
                if action:
                    payload = awaiting_confirmation(action, write_pending_note())
                    return to_model_json(payload), ToolTrace(name=call.name, arguments=outcome.args, ok=True)
            else:
                outcome = await self.registry.execute(tool, args, self.services, actor)
        trace = ToolTrace(name=call.name, arguments=outcome.args, ok=outcome.ok,
                          error=outcome.error["message"] if outcome.error else None)
        return outcome.for_model(), trace

    # ------------------------------------------------------------------ confirm
    async def confirm(self, req: ConfirmRequest, actor: Actor) -> ConfirmResponse:
        actor = replace(actor, source=Source.CHATBOT)
        async with self.history.open(req.conversation_id, actor) as conv:
            result = await resolve(self.registry, conv, req.action_id, req.approve, self.services, actor,
                                   before_execute=lambda: self.history.save(conv))
            conv.updated_at = utcnow()
            await self.history.save(conv)
            return result

    # ------------------------------------------------------------------ history
    async def conversation(self, conversation_id: str, actor: Actor) -> ConversationView:
        """Everything the app needs to show the chat again as the user left it."""
        async with self.history.open(conversation_id, actor) as conv:
            messages = []
            for m in conv.messages:
                meta = m.get("meta", {})
                # Not shown: tool results, the steps leading to a reply, and notes for the model only.
                if m["role"] in ("user", "assistant") and m["content"] and not m.get("tool_calls") \
                        and not meta.get("hidden"):
                    messages.append(MessageView(role=m["role"], content=m["content"],
                                                tools_used=meta.get("tools", []),
                                                action_ids=meta.get("action_ids", [])))
            return ConversationView(
                conversation_id=conv.conversation_id, title=conv.title, created_at=conv.created_at,
                updated_at=conv.updated_at, messages=messages,
                pending_actions=[_view(a) for a in conv.open_actions()],
                actions=[ActionView(**_view(a).model_dump(), message=a.message,
                                    status="expired" if a.status == "pending" and a.expired else a.status)
                         for a in conv.actions.values()])


def tool_catalog(registry: ToolRegistry, actor: Actor) -> list[dict[str, Any]]:
    return [{"name": t.name, "description": t.description, "write": t.write,
             "roles": [r.value for r in t.roles]} for t in registry.all() if actor.role in t.roles]

