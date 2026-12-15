"""Email MCP server: sends email over SMTP as an MCP tool.

A standalone MCP server (it does not import the school app), so any MCP client can
use it. The school backend connects to it as an MCP client to send parent emails
that a teacher has approved.

Configuration (environment variables):
  SMTP_HOST, SMTP_PORT          mail server (default localhost:1025 = Mailpit test inbox)
  SMTP_USERNAME, SMTP_PASSWORD  optional login
  SMTP_SECURITY                 none | starttls | ssl   (default none)
  EMAIL_FROM                    sender, e.g. "School Office <office@school.example.com>"
  EMAIL_ALLOWED_DOMAINS         comma-separated recipient domains that may be emailed;
                                "*" allows any. Default: example.com,example.org
                                (a safety net so development never emails real people)

Run:  python -m email_mcp            (stdio transport)
"""

from __future__ import annotations

import asyncio
import os
import re
import smtplib
import ssl
from dataclasses import dataclass
from pathlib import Path
from email.headerregistry import Address
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr

from mcp.server.mcpserver import MCPServer
from mcp_types import ToolAnnotations

MAX_BODY_CHARS = 20_000


@dataclass(frozen=True)
class SmtpConfig:
    host: str
    port: int
    username: str
    password: str
    security: str
    sender: str
    allowed_domains: frozenset[str]

    @classmethod
    def from_env(cls) -> SmtpConfig:
        allowed = os.environ.get("EMAIL_ALLOWED_DOMAINS", "example.com,example.org")
        return cls(
            host=os.environ.get("SMTP_HOST", "localhost"),
            port=int(os.environ.get("SMTP_PORT", "1025")),
            username=os.environ.get("SMTP_USERNAME", ""),
            password=os.environ.get("SMTP_PASSWORD", ""),
            security=os.environ.get("SMTP_SECURITY", "none").lower(),
            sender=os.environ.get("EMAIL_FROM", "School Office <office@school.example.com>"),
            allowed_domains=frozenset(d.strip().lower() for d in allowed.split(",") if d.strip()),
        )

    def allows(self, address: str) -> bool:
        if "*" in self.allowed_domains:
            return True
        domain = address.rsplit("@", 1)[-1].lower()
        return any(domain == d or domain.endswith("." + d) for d in self.allowed_domains)


def _valid_address(value: str) -> str | None:
    name, addr = parseaddr(value)
    if not addr or "@" not in addr or any(c in value for c in "\r\n"):
        return None
    try:
        Address(addr_spec=addr)
    except (ValueError, IndexError):
        return None
    return addr


def _send_blocking(cfg: SmtpConfig, msg: EmailMessage) -> None:
    if cfg.security == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(cfg.host, cfg.port, timeout=20, context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(cfg.host, cfg.port, timeout=20)
    with server:
        if cfg.security == "starttls":
            server.starttls(context=ssl.create_default_context())
        if cfg.username:
            server.login(cfg.username, cfg.password)
        server.send_message(msg)


PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"


def _prompt(name: str) -> str:
    """A prompt file from the backend's prompts/ folder, without its description header.
    (This server runs on its own, so it does not import the backend's loader.)"""
    text = (PROMPTS_DIR / f"{name}.md").read_text(encoding="utf-8")
    return re.sub(r"\A\s*<!--.*?-->\s*", "", text, count=1, flags=re.DOTALL).strip()


mcp = MCPServer(
    "school-email",
    title="Email",
    version="0.1.0",
    instructions=_prompt("email_mcp_server_instructions"),
)


@mcp.tool(
    title="Send an email",
    annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                open_world_hint=True),
)
async def send_email(to: str, subject: str, body: str, reply_to: str | None = None) -> dict:
    """Send a plain-text email to one recipient. Returns the message id on success."""
    cfg = SmtpConfig.from_env()
    address = _valid_address(to)
    if not address:
        return {"sent": False, "error": f"Invalid recipient address: {to!r}"}
    if not cfg.allows(address):
        return {"sent": False, "error": f"Recipient domain not allowed by EMAIL_ALLOWED_DOMAINS: {address}"}
    if not subject.strip() or any(c in subject for c in "\r\n"):
        return {"sent": False, "error": "Subject must be one non-empty line"}
    if not body.strip() or len(body) > MAX_BODY_CHARS:
        return {"sent": False, "error": f"Body must be non-empty and at most {MAX_BODY_CHARS} characters"}

    msg = EmailMessage()
    msg["From"] = cfg.sender
    msg["To"] = address
    msg["Subject"] = subject.strip()
    if reply_to and _valid_address(reply_to):
        msg["Reply-To"] = reply_to
    msg["Message-ID"] = make_msgid(domain=parseaddr(cfg.sender)[1].rsplit("@", 1)[-1] or "localhost")
    msg.set_content(body)
    try:
        await asyncio.to_thread(_send_blocking, cfg, msg)
    except (OSError, smtplib.SMTPException) as exc:
        return {"sent": False, "error": f"SMTP error: {type(exc).__name__}: {exc}"}
    return {"sent": True, "message_id": msg["Message-ID"], "to": address}


@mcp.tool(title="Email server status", annotations=ToolAnnotations(read_only_hint=True))
async def email_status() -> dict:
    """Which mail server is configured and which recipient domains are allowed (no secrets)."""
    cfg = SmtpConfig.from_env()
    return {"smtp": f"{cfg.host}:{cfg.port}", "security": cfg.security, "from": cfg.sender,
            "login": bool(cfg.username), "allowed_domains": sorted(cfg.allowed_domains)}


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
