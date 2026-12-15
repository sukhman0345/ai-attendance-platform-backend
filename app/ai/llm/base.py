"""Provider-neutral LLM interface. The agent only depends on this."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from app.core.exceptions import AppError


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text from the model


@dataclass
class LLMResponse:
    content: str | None
    tool_calls: list[ToolCall] = field(default_factory=list)
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None


class LLMClient(ABC):
    provider: str
    model: str

    @abstractmethod
    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        """One completion. `messages`/`tools` use the OpenAI chat format."""


class AIProviderError(AppError):
    status_code = 502
    code = "ai_provider_error"


class AINotConfiguredError(AppError):
    status_code = 503
    code = "ai_not_configured"
