"""Process-wide AI singletons: the tool registry shared by the chatbot and the MCP server,
and the MCP server's pending actions (the chatbot's are saved with the chat: see history.py)."""

from app.ai.memory import ConversationStore
from app.ai.tools.definitions import build_registry

registry = build_registry()
store = ConversationStore()
