"""Email MCP server: sends email over SMTP as an MCP tool.

A standalone MCP server (it does not import the school app), so any MCP client can
use it. The school backend connects to it as an MCP client to send parent emails
that a teacher has approved.

Configuration (environment variables):
  SMTP_HOST, SMTP_PORT          mail server (default localhost:1025 = Mailpit test inbox)
  SMTP_USERNAME, SMTP_PASSWORD  optional login
  SMTP_SECURITY                 none | starttls | ssl   (default none)
  BREVO_SMTP_HOST, BREVO_SMTP_PORT, BREVO_SMTP_USERNAME, BREVO_SMTP_PASSWORD,
  BREVO_SMTP_SECURITY           optional second mail server, tried only when the first one
                                fails. Off unless host, username and password are all set.
  EMAIL_FROM                    sender, e.g. "School Office <office@school.example.com>"
  EMAIL_ALLOWED_DOMAINS         comma-separated recipient domains that may be emailed;
                                "*" allows any. Default: example.com,example.org
                                (a safety net so development never emails real people)

Run:  python -m email_mcp            (stdio transport)
"""

from __future__ import annotations

import asyncio
import logging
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
SMTP_TIMEOUT_SECONDS = 20

logger = logging.getLogger("email_mcp")


@dataclass(frozen=True)
class SmtpServer:
    """One mail server an email can be sent through."""

    name: str
    host: str
    port: int
    username: str
    password: str
    security: str


def _brevo_from_env() -> SmtpServer | None:
    """The fallback mail server, or None when it is not (completely) configured."""
    required = {name: os.environ.get(name, "").strip()
                for name in ("BREVO_SMTP_HOST", "BREVO_SMTP_USERNAME", "BREVO_SMTP_PASSWORD")}
    missing = [name for name, value in required.items() if not value]
    if missing:
        if required["BREVO_SMTP_USERNAME"] or required["BREVO_SMTP_PASSWORD"]:
            logger.warning("Brevo fallback is off: %s not set", ", ".join(missing))
        return None
    return SmtpServer(
        name="Brevo",
        host=required["BREVO_SMTP_HOST"],
        port=int(os.environ.get("BREVO_SMTP_PORT") or "2525"),
        username=required["BREVO_SMTP_USERNAME"],
        password=required["BREVO_SMTP_PASSWORD"],
        security=(os.environ.get("BREVO_SMTP_SECURITY") or "starttls").lower(),
    )


@dataclass(frozen=True)
class EmailConfig:
    primary: SmtpServer
    fallback: SmtpServer | None
    sender: str
    allowed_domains: frozenset[str]

    @classmethod
    def from_env(cls) -> EmailConfig:
        allowed = os.environ.get("EMAIL_ALLOWED_DOMAINS", "example.com,example.org")
        return cls(
            primary=SmtpServer(
                name="SMTP",
                host=os.environ.get("SMTP_HOST", "localhost"),
                port=int(os.environ.get("SMTP_PORT", "1025")),
                username=os.environ.get("SMTP_USERNAME", ""),
                password=os.environ.get("SMTP_PASSWORD", ""),
                security=os.environ.get("SMTP_SECURITY", "none").lower(),
            ),
            fallback=_brevo_from_env(),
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


class DeliveryUnknown(Exception):
    """The connection was lost while the email was being handed over: it may or may not
    have been accepted, so sending it again could deliver it twice."""


class _DeliveryCheck:
    """Tells a connection lost during the message itself from one lost before it."""

    def data(self, msg):
        try:
            return super().data(msg)
        except (OSError, smtplib.SMTPServerDisconnected) as exc:
            raise DeliveryUnknown(f"{type(exc).__name__}: {exc}") from exc


class _Smtp(_DeliveryCheck, smtplib.SMTP):
    pass


class _SmtpSsl(_DeliveryCheck, smtplib.SMTP_SSL):
    pass


def _send_blocking(cfg: SmtpServer, msg: EmailMessage) -> None:
    if cfg.security == "ssl":
        server: smtplib.SMTP = _SmtpSsl(cfg.host, cfg.port, timeout=SMTP_TIMEOUT_SECONDS,
                                        context=ssl.create_default_context())
    else:
        server = _Smtp(cfg.host, cfg.port, timeout=SMTP_TIMEOUT_SECONDS)
    try:
        if cfg.security == "starttls":
            server.starttls(context=ssl.create_default_context())
        if cfg.username:
            server.login(cfg.username, cfg.password)
        server.send_message(msg)
        # Accepted. A problem while saying goodbye must not turn this into a failure,
        # or the same email would be sent again through the fallback.
        try:
            server.quit()
        except (OSError, smtplib.SMTPException):
            pass
    finally:
        server.close()


async def _deliver(cfg: EmailConfig, msg: EmailMessage) -> dict:
    """Try the primary mail server, then the fallback. Never both once one may have accepted it."""
    errors: list[str] = []
    for server in filter(None, (cfg.primary, cfg.fallback)):
        try:
            await asyncio.to_thread(_send_blocking, server, msg)
        except DeliveryUnknown as exc:
            logger.error("%s (%s:%s): connection lost during delivery, not retrying: %s",
                         server.name, server.host, server.port, exc)
            errors.append(f"{server.name} error: the connection was lost while sending, so the email may "
                          "have been delivered. Check with the recipient or the Sent folder before sending it again")
            break
        except (OSError, smtplib.SMTPException, UnicodeError) as exc:
            logger.warning("%s (%s:%s) failed: %s: %s", server.name, server.host, server.port,
                           type(exc).__name__, exc)
            errors.append(f"{server.name} error: {type(exc).__name__}: {exc}")
        else:
            logger.info("Email sent through %s", server.name)
            return {"sent": True, "provider": server.name}
    logger.error("Email not sent: %s", "; ".join(errors))
    return {"sent": False, "error": "; ".join(errors)}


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
    cfg = EmailConfig.from_env()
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
    result = await _deliver(cfg, msg)
    if not result["sent"]:
        return result
    return {**result, "message_id": msg["Message-ID"], "to": address}


@mcp.tool(title="Email server status", annotations=ToolAnnotations(read_only_hint=True))
async def email_status() -> dict:
    """Which mail server is configured and which recipient domains are allowed (no secrets)."""
    cfg = EmailConfig.from_env()
    primary, fallback = cfg.primary, cfg.fallback
    return {"smtp": f"{primary.host}:{primary.port}", "security": primary.security, "from": cfg.sender,
            "login": bool(primary.username),
            "fallback": f"{fallback.name} {fallback.host}:{fallback.port}" if fallback else None,
            "allowed_domains": sorted(cfg.allowed_domains)}


def main() -> None:
    mcp.run("stdio")


if __name__ == "__main__":
    main()
