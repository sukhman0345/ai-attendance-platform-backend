"""Builds the LLM client from settings. Add new provider types here only."""

from app.ai.llm.base import AINotConfiguredError, AIProviderError, LLMClient, LLMResponse, ToolCall
from app.core.config import Settings

# Providers that speak the OpenAI chat-completions protocol, with default base URLs.
OPENAI_COMPATIBLE = {
    "nvidia": "https://integrate.api.nvidia.com/v1",
    "openai": "https://api.openai.com/v1",
    "groq": "https://api.groq.com/openai/v1",
    "openrouter": "https://openrouter.ai/api/v1",
    "together": "https://api.together.xyz/v1",
    "ollama": "http://localhost:11434/v1",
}
NO_KEY_NEEDED = {"ollama"}


def build_llm(settings: Settings) -> LLMClient:
    provider = settings.ai_provider.lower()
    key = settings.ai_api_key.get_secret_value()
    if provider not in OPENAI_COMPATIBLE:
        raise AINotConfiguredError(f"Unsupported AI_PROVIDER '{provider}'. Supported: {', '.join(OPENAI_COMPATIBLE)}")
    if not settings.ai_model or (not key and provider not in NO_KEY_NEEDED):
        raise AINotConfiguredError("The chatbot is not configured: set AI_MODEL and AI_API_KEY in .env")

    from app.ai.llm.openai_compatible import OpenAICompatibleClient

    return OpenAICompatibleClient(
        provider=provider, model=settings.ai_model, api_key=key,
        base_url=settings.ai_base_url or OPENAI_COMPATIBLE[provider],
        temperature=settings.ai_temperature, max_tokens=settings.ai_max_tokens, timeout=settings.ai_timeout_seconds,
    )


__all__ = ["AINotConfiguredError", "AIProviderError", "LLMClient", "LLMResponse", "ToolCall", "build_llm"]
