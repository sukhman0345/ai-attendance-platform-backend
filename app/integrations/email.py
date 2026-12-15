"""Sends email through the Email MCP server (email_mcp/), acting as an MCP client.

The backend never talks SMTP itself: it starts the Email MCP server over stdio
for each send and calls its `send_email` tool. SMTP settings come from .env and
are handed to that process as environment variables.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any, Protocol

from mcp.client.client import Client, StdioServerParameters

from app.core.config import BACKEND_ROOT, Settings

logger = logging.getLogger(__name__)


class EmailSender(Protocol):
    async def send(self, to: str, subject: str, body: str, reply_to: str | None = None) -> dict[str, Any]:
        """Returns {"sent": True, "message_id": ...} or {"sent": False, "error": ...}. Never raises."""
        ...


class McpEmailSender:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _server(self) -> StdioServerParameters:
        s = self.settings
        env = {**os.environ, "SMTP_HOST": s.smtp_host, "SMTP_PORT": str(s.smtp_port),
               "SMTP_USERNAME": s.smtp_username, "SMTP_PASSWORD": s.smtp_password.get_secret_value(),
               "SMTP_SECURITY": s.smtp_security, "EMAIL_FROM": s.email_from,
               "EMAIL_ALLOWED_DOMAINS": s.email_allowed_domains}
        return StdioServerParameters(command=sys.executable, args=["-m", "email_mcp"], env=env, cwd=str(BACKEND_ROOT))

    async def send(self, to: str, subject: str, body: str, reply_to: str | None = None) -> dict[str, Any]:
        args = {"to": to, "subject": subject, "body": body}
        if reply_to:
            args["reply_to"] = reply_to
        try:
            async with Client(self._server(), read_timeout_seconds=45) as client:
                result = await client.call_tool("send_email", args)
        except Exception as exc:  # the email server could not be started or reached
            logger.exception("Email MCP server failed")
            return {"sent": False, "error": f"Email service unavailable: {type(exc).__name__}"}
        text = result.content[0].text if result.content else ""
        if result.is_error:
            return {"sent": False, "error": text or "Email server reported an error"}
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"sent": False, "error": f"Unexpected reply from email server: {text[:200]}"}
