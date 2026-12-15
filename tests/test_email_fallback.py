"""SMTP first, Brevo only as the fallback: the real Email MCP server against fake mail servers."""

import asyncio
import socket
import socketserver
import threading

import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.email import McpEmailSender
from email_mcp import server as email_server


class FakeSmtp(socketserver.ThreadingTCPServer):
    """A tiny mail server. mode: ok | refuse_login | reject | drop_in_data | drop_at_quit"""

    allow_reuse_address = daemon_threads = True

    def __init__(self, mode: str = "ok") -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.mode, self.messages, self.connections = mode, [], 0
        threading.Thread(target=self.serve_forever, daemon=True).start()

    @property
    def port(self) -> int:
        return self.server_address[1]


class _Handler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        srv: FakeSmtp = self.server
        srv.connections += 1
        self.reply("220 fake")
        while line := self.rfile.readline().decode():
            command = line.split()[0].upper()
            if command == "EHLO":
                self.reply("250-fake\r\n250 AUTH PLAIN")
            elif command == "AUTH":
                self.reply("535 bad login" if srv.mode == "refuse_login" else "235 ok")
            elif command == "RCPT" and srv.mode == "reject":
                self.reply("550 rejected")
            elif command == "DATA":
                self.reply("354 go")
                lines = []
                while (part := self.rfile.readline()) not in (b".\r\n", b""):
                    lines.append(part)
                srv.messages.append(b"".join(lines).decode())
                if srv.mode == "drop_in_data":
                    return
                self.reply("250 accepted")
            elif command == "QUIT":
                self.reply("421 busy" if srv.mode == "drop_at_quit" else "221 bye")
                return
            else:
                self.reply("250 ok")

    def reply(self, text: str) -> None:
        self.wfile.write(f"{text}\r\n".encode())


@pytest.fixture
def mail_server():
    started: list[FakeSmtp] = []

    def start(mode: str = "ok") -> FakeSmtp:
        started.append(FakeSmtp(mode))
        return started[-1]

    yield start
    for srv in started:
        srv.shutdown()
        srv.server_close()


def closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def send(primary_port: int, brevo_port: int | None, environment: str = "development") -> dict:
    """Send one email the way the app does: backend -> Email MCP server -> SMTP."""
    settings = Settings(
        _env_file=None, environment=environment, email_allowed_domains="example.com",
        email_from="Office <office@school.example.com>",
        smtp_host="127.0.0.1", smtp_port=primary_port, smtp_username="main-user",
        smtp_password=SecretStr("main-secret"), smtp_security="none",
        brevo_smtp_host="127.0.0.1" if brevo_port else "", brevo_smtp_port=brevo_port or 2525,
        brevo_smtp_username="brevo-user", brevo_smtp_password=SecretStr("brevo-secret"),
        brevo_smtp_security="none")
    return asyncio.run(McpEmailSender(settings).send("parent@example.com", "Fees", "Dear parent"))


def use_env(monkeypatch, primary_port: int, brevo_port: int) -> None:
    """Settings for calling the Email MCP server's tool directly, in this process."""
    for name, value in {
        "SMTP_HOST": "127.0.0.1", "SMTP_PORT": primary_port, "SMTP_SECURITY": "none",
        "BREVO_SMTP_HOST": "127.0.0.1", "BREVO_SMTP_PORT": brevo_port, "BREVO_SMTP_SECURITY": "none",
        "BREVO_SMTP_USERNAME": "brevo-user", "BREVO_SMTP_PASSWORD": "brevo-secret",
        "EMAIL_ALLOWED_DOMAINS": "example.com",
    }.items():
        monkeypatch.setenv(name, str(value))


both_environments = pytest.mark.parametrize("environment", ["development", "production"])


@both_environments
def test_primary_works_brevo_is_not_contacted(mail_server, environment):
    primary, brevo = mail_server(), mail_server()
    result = send(primary.port, brevo.port, environment)
    assert result["sent"] and result["provider"] == "SMTP"
    assert len(primary.messages) == 1 and brevo.connections == 0


@both_environments
def test_primary_unreachable_brevo_sends_the_same_email(mail_server, environment):
    brevo = mail_server()
    result = send(closed_port(), brevo.port, environment)
    assert result["sent"] and result["provider"] == "Brevo"
    (message,) = brevo.messages
    assert "To: parent@example.com" in message and "Subject: Fees" in message and "Dear parent" in message
    assert result["message_id"] in message


@pytest.mark.parametrize("mode", ["refuse_login", "reject"])
def test_primary_refuses_brevo_sends(mail_server, mode):
    primary, brevo = mail_server(mode), mail_server()
    assert send(primary.port, brevo.port)["provider"] == "Brevo"
    assert primary.messages == [] and len(brevo.messages) == 1


@both_environments
def test_both_fail_reports_both(mail_server, environment):
    result = send(closed_port(), mail_server("refuse_login").port, environment)
    assert result["sent"] is False
    assert "SMTP error: ConnectionRefusedError" in result["error"]
    assert "Brevo error: SMTPAuthenticationError" in result["error"]
    assert "main-secret" not in result["error"] and "brevo-secret" not in result["error"]


def test_both_fail_is_logged_without_secrets(mail_server, monkeypatch, caplog):
    use_env(monkeypatch, primary_port=closed_port(), brevo_port=mail_server("refuse_login").port)
    result = asyncio.run(email_server.send_email("parent@example.com", "Fees", "Dear parent"))
    assert result["sent"] is False
    assert "Email not sent" in caplog.text and "ConnectionRefusedError" in caplog.text
    assert "SMTPAuthenticationError" in caplog.text and "brevo-secret" not in caplog.text


def test_brevo_not_configured_keeps_the_old_behaviour():
    result = send(closed_port(), None)
    assert result["sent"] is False and "SMTP error" in result["error"] and "Brevo" not in result["error"]


def test_no_duplicate_when_primary_accepted_but_goodbye_failed(mail_server):
    primary, brevo = mail_server("drop_at_quit"), mail_server()
    assert send(primary.port, brevo.port)["provider"] == "SMTP"
    assert brevo.connections == 0


def test_no_duplicate_when_connection_drops_during_delivery(mail_server):
    primary, brevo = mail_server("drop_in_data"), mail_server()
    result = send(primary.port, brevo.port)
    assert result["sent"] is False and "may have been delivered" in result["error"]
    assert brevo.connections == 0


def test_primary_timeout_uses_brevo(mail_server, monkeypatch):
    brevo = mail_server()
    with socket.socket() as silent:  # accepts the connection but never answers
        silent.bind(("127.0.0.1", 0))
        silent.listen()
        use_env(monkeypatch, primary_port=silent.getsockname()[1], brevo_port=brevo.port)
        monkeypatch.setattr(email_server, "SMTP_TIMEOUT_SECONDS", 0.5)
        result = asyncio.run(email_server.send_email("parent@example.com", "Fees", "Dear parent"))
    assert result["sent"] and result["provider"] == "Brevo"
