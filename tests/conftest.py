"""Every test works on a temporary copy of freshly generated seed data.

The data is regenerated (deterministically, ~2 s) instead of copying data/csv,
so the tests never touch the real files and do not depend on changes made
while using the app.

Run the same suite against PostgreSQL (a separate `<db>_test` database next to
DATABASE_URL, recreated from the seed data for every test):

    TEST_DATA_BACKEND=database python -m pytest -q
"""

import asyncio
import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.ai.llm import LLMClient, LLMResponse, ToolCall
from app.api.deps import get_services
from app.api.v1.endpoints.chat import get_llm_factory
from pydantic import SecretStr

from app.core.config import settings
from app.core.passwords import fingerprint
from app.core.tokens import create_access_token
from app.main import app
from app.services.container import build_services

BACKEND = Path(__file__).resolve().parents[1]


def _pristine_seed_data() -> Path:
    out = Path(tempfile.mkdtemp(prefix="school_seed_"))
    atexit.register(shutil.rmtree, out, ignore_errors=True)
    subprocess.run([sys.executable, str(BACKEND / "scripts" / "generate_seed_data.py"), "--out", str(out)],
                   check=True, capture_output=True)
    return out


DATA_DIR = _pristine_seed_data()
settings.auth_secret_key = SecretStr("test-signing-key-" + "x" * 32)  # fixed, so tokens below stay valid
DEMO_PASSWORD = "School@2026"  # every seeded account (see scripts/generate_seed_data.py)
BACKEND_UNDER_TEST = os.environ.get("TEST_DATA_BACKEND", "csv")


def _test_database_url() -> str:
    base, _, name = settings.database_url.rpartition("/")
    return f"{base}/{name}_test"


def _prepare_test_database() -> str:
    """Create <db>_test (if needed) with the current schema. Never touches the real database."""
    import asyncpg
    from sqlalchemy import text as sql

    from app.db.change_tracking import install_statements
    from app.db.models import Base
    from app.db.session import get_engine

    url = _test_database_url()
    admin_dsn = settings.database_url.replace("postgresql+asyncpg://", "postgresql://")
    test_name = url.rpartition("/")[2]

    async def run():
        conn = await asyncpg.connect(admin_dsn)
        try:
            if not await conn.fetchval("SELECT 1 FROM pg_database WHERE datname = $1", test_name):
                await conn.execute(f'CREATE DATABASE "{test_name}"')
        finally:
            await conn.close()
        async with get_engine(url, 0).begin() as c:
            await c.execute(sql("DROP SCHEMA public CASCADE"))
            await c.execute(sql("CREATE SCHEMA public"))
            await c.run_sync(Base.metadata.create_all)
            for statement in install_statements():
                await c.execute(sql(statement))

    asyncio.run(run())
    return url


TEST_DATABASE_URL = _prepare_test_database() if BACKEND_UNDER_TEST == "database" else None
def _seed_users() -> dict[str, dict[str, str]]:
    import csv

    with open(DATA_DIR / "users.csv", newline="", encoding="utf-8") as fh:
        return {u["username"]: u for u in csv.DictReader(fh)}


SEED_USERS = _seed_users()


def auth(username: str) -> dict[str, str]:
    """Authorization header for a seeded account, made without a (slow) sign-in request."""
    user = SEED_USERS[username]
    token, _ = create_access_token(user["user_id"], fingerprint(user["password_hash"]))
    return {"Authorization": f"Bearer {token}"}


def as_teacher(teacher_id: str) -> dict[str, str]:
    """Authorization header for the account of teacher T0xx."""
    return auth(next(u for u, row in SEED_USERS.items() if row["teacher_id"] == teacher_id))


ADMIN = auth("admin")
TEACHER = as_teacher("T001")


def persisted_dir(client) -> Path:
    """A folder of CSV files holding what is actually stored right now.

    CSV mode: the test's data folder. Database mode: a fresh export of the test
    database. Lets tests (and the data validator) check persisted state either way.
    """
    if not TEST_DATABASE_URL:
        return client.data_dir
    from app.db.importer import export_csv

    out = Path(tempfile.mkdtemp(prefix="school_export_"))
    atexit.register(shutil.rmtree, out, ignore_errors=True)
    asyncio.run(export_csv(TEST_DATABASE_URL, out))
    return out


def stored_rows(client, file_stem: str) -> list[dict[str, str]]:
    """Rows of one stored table as CSV-style strings (e.g. stored_rows(client, "students"))."""
    import csv

    with open(persisted_dir(client) / f"{file_stem}.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


class FakeEmailSender:
    """Records emails instead of starting the Email MCP server."""

    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.fail_with: str | None = None

    async def send(self, to, subject, body, reply_to=None):
        if self.fail_with:
            return {"sent": False, "error": self.fail_with}
        self.sent.append({"to": to, "subject": subject, "body": body})
        return {"sent": True, "message_id": f"<test-{len(self.sent)}@example.com>", "to": to}


def _client(tmp: Path, monkeypatch) -> TestClient:
    shutil.copytree(DATA_DIR, tmp, dirs_exist_ok=True)
    monkeypatch.setattr(settings, "csv_data_dir", str(tmp))
    # Never the real data: CSV mode uses the copy above whatever DATA_BACKEND .env sets.
    monkeypatch.setattr(settings, "data_backend", "csv")
    if TEST_DATABASE_URL:
        from app.db.importer import import_csv

        monkeypatch.setattr(settings, "data_backend", "database")
        monkeypatch.setattr(settings, "database_url", TEST_DATABASE_URL)
        monkeypatch.setattr(settings, "database_pool_size", 0)
        asyncio.run(import_csv(TEST_DATABASE_URL, tmp, reset=True))
    monkeypatch.setattr(settings, "reference_date", date(2026, 12, 14))
    # Tests must not depend on the email settings in .env (which may be set up for real sending).
    monkeypatch.setattr(settings, "email_allowed_domains", "example.com,example.org")
    emails = FakeEmailSender()
    services = build_services(settings, email_sender=emails)
    app.dependency_overrides[get_services] = lambda: services
    client = TestClient(app, headers=ADMIN)  # signed in as admin unless a test sends other headers
    client.emails = emails
    return client


@pytest.fixture(scope="module")
def ro_client(tmp_path_factory):
    """Shared client for read-only tests (faster)."""
    mp = pytest.MonkeyPatch()
    with _client(tmp_path_factory.mktemp("csv_ro"), mp) as c:
        yield c
    app.dependency_overrides.clear()
    mp.undo()


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Fresh data copy for tests that modify records."""
    with _client(tmp_path / "csv", monkeypatch) as c:
        c.data_dir = tmp_path / "csv"
        yield c
    app.dependency_overrides.clear()


# --------------------------------------------------------------------------- fake LLM
Step = list[tuple[str, dict]] | str | Callable[[list[dict]], str]


class FakeLLM(LLMClient):
    """Plays back a script. A step is a list of (tool, args) calls, a text reply,
    or a function that builds the reply from the messages it receives."""

    provider, model = "fake", "fake-1"

    def __init__(self, script: list[Step]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    async def chat(self, messages, tools=None) -> LLMResponse:
        self.calls.append({"messages": messages, "tools": tools})
        step = self.script.pop(0) if self.script else "(no more script)"
        if callable(step):
            return LLMResponse(content=step(messages))
        if isinstance(step, str):
            return LLMResponse(content=step)
        n = len(self.calls)
        return LLMResponse(content=None, tool_calls=[
            ToolCall(id=f"call_{n}_{i}", name=name, arguments=json.dumps(args)) for i, (name, args) in enumerate(step)])


@pytest.fixture
def fake(client):
    """Replace the AI model with a script: fake([[(tool, args)], 'reply text', ...])."""
    holder: dict[str, FakeLLM] = {}

    def use(script: list[Step]) -> FakeLLM:
        holder["llm"] = FakeLLM(script)
        return holder["llm"]

    app.dependency_overrides[get_llm_factory] = lambda: (lambda: holder["llm"])
    yield use
