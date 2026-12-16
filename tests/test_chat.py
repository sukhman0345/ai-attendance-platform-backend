"""Chatbot behaviour, tested with a scripted fake LLM (no network, deterministic)."""

import json
from typing import Any

from app.ai.llm import AINotConfiguredError, AIProviderError
from app.ai.memory import Conversation
from app.ai.runtime import registry
from app.ai.tools.registry import clean_schema
from app.api.v1.endpoints.chat import get_llm_factory
from app.core.security import Role
from app.main import app
from tests.conftest import ADMIN, TEACHER, as_teacher, auth, stored_rows

def last_tool_result(messages: list[dict]) -> Any:
    return json.loads(next(m for m in reversed(messages) if m["role"] == "tool")["content"])


def chat(client, message, headers=ADMIN, conversation_id=None):
    r = client.post("/api/v1/chat", json={"message": message, "conversation_id": conversation_id}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def csv_row(client, name, key, value):
    return next(r for r in stored_rows(client, name) if r[key] == value)


# --------------------------------------------------------------------------- reads
def test_answers_come_from_real_tool_results(client, fake):
    def answer(messages):
        rows = last_tool_result(messages)
        return "Lowest attendance: " + ", ".join(f"{r['student_name']} ({r['attendance_pct']}%)" for r in rows)

    llm = fake([[("get_low_attendance_students", {"threshold": 75, "limit": 3})], answer])
    body = chat(client, "Show students with attendance below 75%")

    expected = client.get("/api/v1/analytics/low-attendance", params={"limit": 3}).json()
    assert all(s["student_name"] in body["reply"] for s in expected)
    assert body["tools_used"] == [{"name": "get_low_attendance_students", "ok": True, "error": None,
                                   "arguments": {"threshold": 75.0, "limit": 3}}]
    first = llm.calls[0]
    assert first["messages"][0]["role"] == "system" and "Never guess" in first["messages"][0]["content"]
    assert len(first["tools"]) == len(registry.all())  # admin sees every tool


def test_school_summary_and_class_name_normalisation(client, fake):
    fake([[("get_school_summary", {}), ("get_class_teachers", {"class_id": "10A"})],
          lambda m: "ok"])
    body = chat(client, "How many students, and who teaches 10A?")
    assert [t["ok"] for t in body["tools_used"]] == [True, True]


def test_unknown_student_is_reported_not_invented(client, fake):
    llm = fake([[("get_student_profile", {"student_id": "S9999"})], "I could not find that student."])
    body = chat(client, "Profile of S9999")
    assert body["tools_used"][0]["ok"] is False
    assert last_tool_result(llm.calls[1]["messages"])["error"]["code"] == "not_found"


def test_invalid_arguments_go_back_to_the_model(client, fake):
    llm = fake([[("get_student_profile", {})], [("no_such_tool", {})], "Sorry."])
    chat(client, "profile")
    assert last_tool_result(llm.calls[1]["messages"])["error"]["code"] == "invalid_arguments"
    assert last_tool_result(llm.calls[2]["messages"])["error"]["code"] == "unknown_tool"


def test_tool_call_limit(client, fake, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "ai_max_tool_iterations", 6)
    llm = fake([[("list_subjects", {})]] * 6 + ["Final answer"])
    body = chat(client, "loop forever")
    assert body["reply"] == "Final answer"
    assert llm.calls[-1]["tools"] is None  # forced answer without tools
    assert len(body["tools_used"]) == 6


def test_history_is_kept_between_messages(client, fake):
    fake(["Hello!"])
    first = chat(client, "Hi, I am the principal")
    llm = fake(["Yes"])
    chat(client, "Do you remember me?", conversation_id=first["conversation_id"])
    contents = [m.get("content") for m in llm.calls[0]["messages"]]
    assert "Hi, I am the principal" in contents and "Hello!" in contents


# --------------------------------------------------------------------------- writes
def test_update_requires_confirmation(client, fake):
    fake([[("update_student", {"student_id": "S0001", "phone": "9123456789"})], "Please confirm the change."])
    body = chat(client, "Change S0001's phone to 9123456789")
    action = body["pending_actions"][0]
    assert action["tool"] == "update_student" and action["preview"]["changes"]["phone"][1] == "9123456789"
    assert csv_row(client, "students", "student_id", "S0001")["phone"] != "9123456789"  # nothing changed yet

    r = client.post("/api/v1/chat/confirm", headers=ADMIN, json={
        "conversation_id": body["conversation_id"], "action_id": action["action_id"], "approve": True}).json()
    assert r["status"] == "executed"
    assert csv_row(client, "students", "student_id", "S0001")["phone"] == "9123456789"
    log = client.get("/api/v1/audit-logs", params={"entity": "student"}, headers=ADMIN).json()[0]
    assert log["source"] == "chatbot" and log["entity_id"] == "S0001"

    again = client.post("/api/v1/chat/confirm", headers=ADMIN, json={
        "conversation_id": body["conversation_id"], "action_id": action["action_id"], "approve": True})
    assert again.status_code == 409  # cannot run twice


def test_rejected_action_changes_nothing(client, fake):
    fake([[("deactivate_student", {"student_id": "S0005", "reason": "moved city"})], "Confirm?"])
    body = chat(client, "S0005 has left the school")
    action_id = body["pending_actions"][0]["action_id"]
    r = client.post("/api/v1/chat/confirm", headers=ADMIN, json={
        "conversation_id": body["conversation_id"], "action_id": action_id, "approve": False}).json()
    assert r["status"] == "rejected"
    assert csv_row(client, "students", "student_id", "S0005")["status"] == "active"


def test_invalid_write_is_caught_at_preview(client, fake):
    llm = fake([[("set_student_attendance", {"student_id": "S0001", "date": "2026-12-13", "status": "absent"})],
                "That is a Sunday."])
    body = chat(client, "Mark S0001 absent on 13 Dec")
    assert body["pending_actions"] == []
    assert "not a school day" in last_tool_result(llm.calls[1]["messages"])["error"]["message"]


def test_mark_class_attendance_via_chat(client, fake):
    c = client.get("/api/v1/classes/C02B").json()
    teacher = as_teacher(c["class_teacher_id"])
    first = client.get("/api/v1/classes/C02B/students").json()[0]["student_id"]
    fake([[("mark_class_attendance", {"class_id": "2B", "date": "2026-12-14", "default_status": "present",
                                      "records": [{"student_id": first, "status": "absent"}]})], "Confirm?"])
    body = chat(client, f"Everyone in 2B is present today except {first}", headers=teacher)
    action = body["pending_actions"][0]
    assert "1 absent" in action["summary"]
    r = client.post("/api/v1/chat/confirm", headers=teacher, json={
        "conversation_id": body["conversation_id"], "action_id": action["action_id"], "approve": True}).json()
    assert r["status"] == "executed" and r["result"]["created"] == c["student_count"]


# --------------------------------------------------------------------------- permissions & safety
def test_teacher_cannot_use_admin_tools(client, fake):
    llm = fake([[("deactivate_student", {"student_id": "S0001"})], "You are not allowed."])
    body = chat(client, "Remove S0001", headers=TEACHER)
    offered = {t["function"]["name"] for t in llm.calls[0]["tools"]}
    assert offered == {t.name for t in registry.all() if Role.TEACHER in t.roles}
    assert "deactivate_student" not in offered  # admin-only tools are not even offered
    assert body["pending_actions"] == []
    assert last_tool_result(llm.calls[1]["messages"])["error"]["code"] == "permission_denied"


def test_teacher_cannot_change_class_via_chat(client, fake):
    llm = fake([[("update_student", {"student_id": "S0001", "class_id": "C09A"})], "Not allowed."])
    body = chat(client, "Move S0001 to 9A", headers=TEACHER)
    assert body["pending_actions"] == []
    assert last_tool_result(llm.calls[1]["messages"])["error"]["code"] == "permission_denied"


def test_conversations_are_private(client, fake):
    fake([[("update_student", {"student_id": "S0001", "phone": "9000000001"})], "Confirm?"])
    body = chat(client, "change phone")
    other = auth("principal")  # another admin
    assert client.get(f"/api/v1/chat/conversations/{body['conversation_id']}", headers=other).status_code == 404
    r = client.post("/api/v1/chat/confirm", headers=other, json={
        "conversation_id": body["conversation_id"], "action_id": body["pending_actions"][0]["action_id"],
        "approve": True})
    assert r.status_code == 404
    history = client.get(f"/api/v1/chat/conversations/{body['conversation_id']}", headers=ADMIN).json()
    assert [m["role"] for m in history["messages"]] == ["user", "assistant"]


def test_ai_not_configured(client):
    def not_configured():
        raise AINotConfiguredError("The chatbot is not configured: set AI_MODEL and AI_API_KEY in .env")

    app.dependency_overrides[get_llm_factory] = lambda: not_configured
    r = client.post("/api/v1/chat", json={"message": "hi"}, headers=ADMIN)
    assert r.status_code == 503 and r.json()["error"]["code"] == "ai_not_configured"


def test_prepared_change_survives_a_provider_failure(client, fake):
    """Rate limit right after the proposal: the user still gets the preview to confirm."""
    def rate_limited(messages):
        raise AIProviderError("AI provider error (429)")

    fake([[("update_student", {"student_id": "S0100", "phone": "9876501234"})], rate_limited])
    body = chat(client, "Change the phone of S0100 to 9876501234")
    assert [a["tool"] for a in body["pending_actions"]] == ["update_student"]
    assert "preview" in body["reply"]


def test_tool_schemas_are_compact_but_still_accept_null():
    schema = clean_schema(registry.get("update_student").params)
    assert schema["properties"]["first_name"] == {"type": ["string", "null"]}
    assert None in schema["properties"]["gender"]["enum"]
    assert schema["required"] == ["student_id"]


def test_history_sent_to_the_model_is_limited():
    conv = Conversation("c", "admin", "admin")
    for i in range(60):
        conv.messages += [{"role": "user", "content": f"question {i}"},
                          {"role": "assistant", "content": "", "tool_calls": []},
                          {"role": "tool", "tool_call_id": "x", "content": "r" * 5000},
                          {"role": "assistant", "content": f"answer {i}"}]
    sent = conv.history()
    assert sent[0]["role"] == "user" and sent[-1]["content"] == "answer 59"
    assert "answer 50" in [m["content"] for m in sent]  # early answers outlive old tool results
    assert sum(len(m["content"]) for m in sent) <= 12_000
    assert len(conv.messages[2]["content"]) == 5000  # the stored conversation is untouched
