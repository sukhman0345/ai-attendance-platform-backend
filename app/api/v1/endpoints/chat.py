from collections.abc import Callable
from functools import lru_cache
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from app.ai.agent import ChatAgent, tool_catalog
from app.ai.llm import LLMClient, build_llm
from app.ai.runtime import registry as _registry
from app.ai.schemas import (
    ChatRequest, ChatResponse, ConfirmRequest, ConfirmResponse, ConversationPage, ConversationRename,
    ConversationSummary, ConversationView,
)
from app.api.deps import ActorDep, ServicesDep
from app.core.config import settings

router = APIRouter(prefix="/chat", tags=["AI Chatbot"])

@lru_cache
def _cached_llm() -> LLMClient:
    return build_llm(settings)


def get_llm_factory() -> Callable[[], LLMClient]:
    """Overridable in tests. Called lazily so history endpoints work without an AI key."""
    return _cached_llm


def get_agent(services: ServicesDep,
              llm_factory: Annotated[Callable[[], LLMClient], Depends(get_llm_factory)]) -> ChatAgent:
    return ChatAgent(llm_factory, services, _registry, settings.ai_max_tool_iterations)


AgentDep = Annotated[ChatAgent, Depends(get_agent)]


@router.post("", response_model=ChatResponse)
async def chat(req: ChatRequest, agent: AgentDep, actor: ActorDep):
    """Ask the assistant. Changes it proposes come back in `pending_actions` and need /chat/confirm."""
    return await agent.chat(req, actor)


@router.post("/confirm", response_model=ConfirmResponse)
async def confirm(req: ConfirmRequest, agent: AgentDep, actor: ActorDep):
    """Approve (execute) or reject a change the assistant proposed."""
    return await agent.confirm(req, actor)


@router.get("/conversations", response_model=ConversationPage)
async def conversations(agent: AgentDep, actor: ActorDep, limit: int = Query(50, ge=1, le=1000),
                        offset: int = Query(0, ge=0)):
    """Chat history: the signed-in user's own chats, the most recently used first."""
    return await agent.history.list(actor, limit, offset)


@router.get("/conversations/{conversation_id}", response_model=ConversationView)
async def conversation(conversation_id: str, agent: AgentDep, actor: ActorDep):
    """One chat with all its messages. Continue it by sending its ID to POST /chat."""
    return await agent.conversation(conversation_id, actor)


@router.patch("/conversations/{conversation_id}", response_model=ConversationSummary)
async def rename_conversation(conversation_id: str, body: ConversationRename, agent: AgentDep, actor: ActorDep):
    return await agent.history.rename(conversation_id, body.title, actor)


@router.delete("/conversations/{conversation_id}", status_code=204)
async def delete_conversation(conversation_id: str, agent: AgentDep, actor: ActorDep):
    """Deletes the chat and its messages for good."""
    await agent.history.delete(conversation_id, actor)
    return Response(status_code=204)


@router.get("/tools")
async def tools(actor: ActorDep) -> list[dict[str, Any]]:
    """The tools the assistant may use for the current user's role."""
    return tool_catalog(_registry, actor)


@router.get("/status")
async def status() -> dict[str, Any]:
    return {"provider": settings.ai_provider, "model": settings.ai_model or None,
            "configured": settings.ai_configured, "tools": len(_registry.all())}
