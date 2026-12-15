"""Process-wide AI singletons, shared by the chatbot endpoint and the MCP server.

Sharing them matters: a change proposed through one entry point is stored in
the same place and validated by the same tools as any other.
"""

from app.ai.memory import ConversationStore
from app.ai.tools.definitions import build_registry

registry = build_registry()
store = ConversationStore()
