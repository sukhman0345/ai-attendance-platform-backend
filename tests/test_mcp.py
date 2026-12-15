"""Attendance MCP server: same tools, roles and confirm-before-change rule as the chatbot."""

import asyncio
import json

import pytest
from mcp.client.client import Client

from app.ai.memory import ConversationStore
from app.ai.runtime import registry
from app.api.deps import get_services
from app.core.security import Actor, Role
from app.main import app
from app.mcp_server import SchoolMCP
from tests.conftest import TEACHER as TEACHER_AUTH, stored_rows

ADMIN = Actor("admin", Role.ADMIN)
TEACHER = Actor("T001", Role.TEACHER)


@pytest.fixture
def mcp(client):
    """An MCP server over the test's private data copy; `mcp.as_(actor)` switches the user."""
    services = app.dependency_overrides[get_services]()
    who = {"actor": ADMIN}
    server = SchoolMCP(lambda: services, registry, ConversationStore(), lambda ctx: who["actor"])
    server.as_ = lambda actor: who.update(actor=actor)
    server.client = client
    return server


def run(server, *calls):
    """Run tool calls in one MCP session; returns [(is_error, payload), ...]."""
    async def go():
        out = []
        async with Client(server.server) as c:
            for name, args in calls:
                r = await c.call_tool(name, args)
                out.append((r.is_error, json.loads(r.content[0].text)))
        return out
    return asyncio.run(go())


def tool_names(server):
    async def go():
        async with Client(server.server) as c:
            return [t.name for t in (await c.list_tools()).tools]
    return asyncio.run(go())


def student_phone(server, student_id):
    return next(r["phone"] for r in stored_rows(server.client, "students") if r["student_id"] == student_id)


def test_tools_are_filtered_by_role(mcp):
    admin_tools = tool_names(mcp)
    assert {"get_school_summary", "deactivate_student", "confirm_action", "cancel_action"} <= set(admin_tools)
    mcp.as_(TEACHER)
    teacher_tools = tool_names(mcp)
    assert "deactivate_student" not in teacher_tools and "mark_class_attendance" in teacher_tools
    assert len(teacher_tools) < len(admin_tools)


def test_read_tools_return_real_data(mcp):
    [(err, summary), (err2, profile)] = run(mcp, ("get_school_summary", {}),
                                            ("get_student_profile", {"student_id": "S0001"}))
    assert not err and summary["active_students"] == 1000 and summary["teachers"] == 62
    assert not err2 and profile["student"]["first_name"] == "Maanav"


def test_write_needs_confirmation_and_is_audited(mcp):
    [(err, proposed)] = run(mcp, ("update_student", {"student_id": "S0001", "phone": "9876543210"}))
    assert not err and proposed["status"] == "awaiting_user_confirmation"
    assert student_phone(mcp, "S0001") == ""  # nothing changed yet

    [(err, done), (err2, again)] = run(mcp, ("confirm_action", {"action_id": proposed["action_id"]}),
                                       ("confirm_action", {"action_id": proposed["action_id"]}))
    assert not err and done["status"] == "executed"
    assert student_phone(mcp, "S0001") == "9876543210"
    assert err2 and "already executed" in again["error"]["message"]

    last = stored_rows(mcp.client, "audit_log")[-1]
    assert (last["source"], last["entity_id"], last["actor"]) == ("mcp", "S0001", "admin")


def test_cancel_changes_nothing(mcp):
    [(_, proposed)] = run(mcp, ("update_student", {"student_id": "S0001", "phone": "9876543210"}))
    [(err, res), (_, pending)] = run(mcp, ("cancel_action", {"action_id": proposed["action_id"]}),
                                     ("list_pending_actions", {}))
    assert not err and res["status"] == "rejected" and pending == []
    assert student_phone(mcp, "S0001") == ""


def test_pending_actions_are_private_to_the_user(mcp):
    [(_, proposed)] = run(mcp, ("update_student", {"student_id": "S0001", "phone": "9876543210"}))
    mcp.as_(TEACHER)
    [(err, res)] = run(mcp, ("confirm_action", {"action_id": proposed["action_id"]}))
    assert err and res["error"]["code"] == "not_found"
    assert student_phone(mcp, "S0001") == ""


def test_errors_are_reported_not_raised(mcp):
    mcp.as_(TEACHER)
    results = run(mcp, ("deactivate_student", {"student_id": "S0001"}),  # admin-only
                  ("get_student_profile", {"student_id": "S9999"}),  # unknown
                  ("get_student_profile", {"student_id": 12}),  # wrong type
                  ("no_such_tool", {}),
                  ("confirm_action", {"action_id": "nope"}))
    codes = [payload["error"]["code"] for err, payload in results if err]
    assert codes == ["permission_denied", "not_found", "invalid_arguments", "unknown_tool", "invalid_arguments"]


def test_invalid_write_is_rejected_at_preview(mcp):
    [(err, res)] = run(mcp, ("update_student", {"student_id": "S0001", "class_id": "C99Z"}))
    assert err and "error" in res
    [(_, pending)] = run(mcp, ("list_pending_actions", {}))
    assert pending == []


def test_mcp_route_is_served_over_http(client):
    """The /mcp route answers MCP JSON-RPC for a signed-in user, with the same tokens as the REST API."""
    anonymous = client.post("/mcp", headers={"Authorization": "", "Host": "127.0.0.1:8000"},
                            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert anonymous.status_code == 401 and anonymous.headers["www-authenticate"].startswith("Bearer")
    headers = {**TEACHER_AUTH, "Host": "127.0.0.1:8000",
               "Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18"}
    init = client.post("/mcp", headers=headers, json={
        "jsonrpc": "2.0", "id": 1, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                   "clientInfo": {"name": "pytest", "version": "1"}}})
    assert init.status_code == 200, init.text
    assert init.json()["result"]["serverInfo"]["name"] == "school-attendance"
    listed = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    assert listed.status_code == 200, listed.text
    names = [t["name"] for t in listed.json()["result"]["tools"]]
    assert "mark_class_attendance" in names and "deactivate_student" not in names
