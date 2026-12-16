"""Client for any OpenAI-compatible chat API (NVIDIA, OpenAI, Groq, OpenRouter, Ollama, ...)."""

import logging
import re
from typing import Any

from openai import APIConnectionError, APIStatusError, APITimeoutError, AsyncOpenAI

from app.ai.llm.base import AIProviderError, LLMClient, LLMResponse, ToolCall

logger = logging.getLogger(__name__)
THINK_BLOCK = re.compile(r"<think>.*?</think>", re.DOTALL)


class OpenAICompatibleClient(LLMClient):
    def __init__(self, provider: str, model: str, api_key: str, base_url: str, temperature: float,
                 max_tokens: int, timeout: int) -> None:
        self.provider = provider
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self._client = AsyncOpenAI(api_key=api_key or "not-needed", base_url=base_url, timeout=timeout, max_retries=2)

    async def chat(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None) -> LLMResponse:
        resp = await self._request(messages, tools, self.max_tokens)
        if not resp.content and not resp.tool_calls:
            # Models that reason first can spend the whole token limit on it and return no answer.
            logger.warning("Empty answer from %s (finish_reason=%s); trying once more", self.model, resp.finish_reason)
            resp = await self._request(messages, tools, self.max_tokens * 3)
        return resp

    async def _request(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None,
                       max_tokens: int) -> LLMResponse:
        kwargs: dict[str, Any] = {"model": self.model, "messages": messages, "temperature": self.temperature,
                                  "max_tokens": max_tokens}
        if tools:
            kwargs.update(tools=tools, tool_choice="auto")
        try:
            resp = await self._client.chat.completions.create(**kwargs)
        except APIStatusError as exc:
            logger.warning("AI provider %s returned %s: %s", self.provider, exc.status_code, exc.response.text[:500])
            hint = {401: "the API key is invalid", 403: "the API key is not authorised for this model "
                    "(check the key, its expiry and account credits)", 404: f"model '{self.model}' was not found",
                    410: f"model '{self.model}' has been retired", 413: "the request is larger than this AI plan allows; start a new conversation",
                    429: "the AI plan's usage limit was reached; wait a minute and try again"}
            raise AIProviderError(f"AI provider error ({exc.status_code}): "
                                  f"{hint.get(exc.status_code, 'request rejected')}") from exc
        except APITimeoutError as exc:
            raise AIProviderError("The AI provider timed out. Please try again.") from exc
        except APIConnectionError as exc:
            raise AIProviderError("Could not reach the AI provider. Check AI_BASE_URL and the network.") from exc

        choice = resp.choices[0]
        msg = choice.message
        content = THINK_BLOCK.sub("", msg.content or "").strip() or None  # drop inline reasoning
        calls = [ToolCall(id=tc.id, name=tc.function.name, arguments=tc.function.arguments or "{}")
                 for tc in (msg.tool_calls or []) if tc.type == "function"]
        usage = resp.usage.model_dump() if resp.usage else None
        return LLMResponse(content=content, tool_calls=calls, finish_reason=choice.finish_reason, usage=usage)
