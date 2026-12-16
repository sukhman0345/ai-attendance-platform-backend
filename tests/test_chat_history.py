"""Saved chats: each one is a separate session that can be listed, reopened and continued."""

import asyncio
from datetime import timedelta

import pytest

from app.ai import memory
from app.ai.llm import AIProviderError
from app.api.deps import get_services
from app.core.config import settings
from app.main import app
from app.services.container import build_services
from tests.conftest import ADMIN, TEACHER, as_teacher, auth, stored_rows
from tests.test_chat import chat

URL = "/api/v1/chat/conversations"
PHONE = [("update_student", {"student_id": "S0001", "phone": "9123456789"})]


def restart(client):
    """What a server restart does: nothing in memory is left, only what was saved."""
    services = build_services(settings, email_sender=client.emails)
    app.dependency_overrides[get_services] = lambda: services


def sent(llm, call=0):
    return [m["content"] for m in llm.calls[call]["messages"]]


def confirm(client, conversation_id, action, approve=True):
    return client.post("/api/v1/chat/confirm", json={
        "conversation_id": conversation_id, "action_id": action["action_id"], "approve": approve})


def test_sessions_are_listed_and_keep_their_own_context(client, fake):
    fake(["Hello Asha", "10A has 30 students", "You are Asha"])
    a = chat(client, "My name is Asha")["conversation_id"]
    b = chat(client, "Tell me about 10A")["conversation_id"]
    assert a != b
    page = client.get(URL).json()
    assert [(c["conversation_id"], c["title"]) for c in page["items"]] == [(b, "Tell me about 10A"), (a, "My name is Asha")]

    restart(client)
    llm = fake(["You are Asha"])
    chat(client, "Who am I?", conversation_id=a)
    assert "My name is Asha" in sent(llm) and "Hello Asha" in sent(llm)
    assert not any("10A has 30" in c or c == "Tell me about 10A" for c in sent(llm)[1:])
    assert not any("meta" in m for m in llm.calls[0]["messages"])
    # The chat used last comes first, and opening the other one shows only its own messages.
    assert [c["conversation_id"] for c in client.get(URL).json()["items"]] == [a, b]
    assert [m["content"] for m in client.get(f"{URL}/{b}").json()["messages"]] == ["Tell me about 10A", "10A has 30 students"]
    assert client.get(URL, params={"limit": 1, "offset": 1}).json()["items"][0]["conversation_id"] == b


def test_reopened_chat_shows_sources_and_cards_and_can_be_confirmed(client, fake):
    fake([[("list_subjects", {})], "Here they are", PHONE, "Please confirm"])
    cid = chat(client, "List the subjects")["conversation_id"]
    [action] = chat(client, "Change the phone", conversation_id=cid)["pending_actions"]

    restart(client)
    view = client.get(f"{URL}/{cid}").json()
    assert [m["role"] for m in view["messages"]] == ["user", "assistant"] * 2
    assert view["messages"][1]["tools_used"][0]["name"] == "list_subjects"
    assert view["messages"][3]["action_ids"] == [action["action_id"]]
    assert view["actions"][0]["status"] == "pending" and view["actions"][0]["preview"] == action["preview"]

    assert confirm(client, cid, action).json()["status"] == "executed"
    restart(client)
    assert confirm(client, cid, action).status_code == 409  # never twice
    view = client.get(f"{URL}/{cid}").json()
    assert view["actions"][0]["status"] == "executed" and len(view["messages"]) == 4 and not view["pending_actions"]
    llm = fake(["Yes, it was saved"])
    chat(client, "Was it saved?", conversation_id=cid)
    assert any("[EXECUTED" in c for c in sent(llm))


def test_old_proposals_expire(client, fake, monkeypatch):
    fake([PHONE, "Please confirm"])
    body = chat(client, "Change the phone")
    monkeypatch.setattr(memory, "ACTION_TTL", timedelta(0))
    view = client.get(f"{URL}/{body['conversation_id']}").json()
    assert view["actions"][0]["status"] == "expired" and view["pending_actions"] == []
    assert confirm(client, body["conversation_id"], body["pending_actions"][0]).status_code == 409


def test_interrupted_change_is_not_run_again(client, fake, monkeypatch):
    fake([PHONE, "Please confirm"])
    body = chat(client, "Change the phone")

    async def crash(*_):
        raise RuntimeError("server stopped")
    with monkeypatch.context() as m:
        m.setattr("app.ai.tools.registry.ToolRegistry.execute", crash)
        with pytest.raises(RuntimeError, match="server stopped"):
            confirm(client, body["conversation_id"], body["pending_actions"][0])
    restart(client)
    r = confirm(client, body["conversation_id"], body["pending_actions"][0])
    assert r.status_code == 409 and "interrupted" in r.json()["error"]["message"]


def test_chats_are_private_to_their_user(client, fake):
    fake(["Hi", "Hi"])
    cid = chat(client, "Admin question")["conversation_id"]
    chat(client, "Teacher question", headers=TEACHER)
    assert [c["title"] for c in client.get(URL, headers=TEACHER).json()["items"]] == ["Teacher question"]
    for other in (auth("principal"), TEACHER, as_teacher("T002")):
        assert client.get(f"{URL}/{cid}", headers=other).status_code == 404
        assert client.patch(f"{URL}/{cid}", json={"title": "Mine"}, headers=other).status_code == 404
        assert client.delete(f"{URL}/{cid}", headers=other).status_code == 404
        r = client.post("/api/v1/chat", json={"message": "hi", "conversation_id": cid}, headers=other)
        assert r.status_code == 404
    assert client.get(f"{URL}/{cid}").json()["title"] == "Admin question"


def test_rename_and_delete(client, fake):
    fake(["One", "Two"])
    a = chat(client, "First " + "long " * 40)["conversation_id"]
    b = chat(client, "Second")["conversation_id"]
    assert len(client.get(f"{URL}/{a}").json()["title"]) <= 61
    assert client.patch(f"{URL}/{a}", json={"title": " Fees  for 10A "}).json()["title"] == "Fees for 10A"
    assert client.patch(f"{URL}/{a}", json={"title": "  "}).status_code == 422
    assert client.delete(f"{URL}/{b}").status_code == 204
    assert client.get(f"{URL}/{b}").status_code == 404
    assert [c["title"] for c in client.get(URL).json()["items"]] == ["Fees for 10A"]
    assert {m["session_id"] for m in stored_rows(client, "chat_messages")} == {a}


def test_failed_first_message_leaves_no_empty_chat(client, fake):
    def down(_):
        raise AIProviderError("AI provider error (500)")
    fake([down])
    assert client.post("/api/v1/chat", json={"message": "hi"}).status_code == 502
    assert client.get(URL).json()["total"] == 0


def test_long_chat_is_summarised_instead_of_forgotten(client, fake, monkeypatch):
    monkeypatch.setattr(memory, "MAX_HISTORY_CHARS", 1500)
    fake(["Noted"])
    cid = chat(client, "My favourite class is 7B")["conversation_id"]
    requests = []
    for i in range(12):
        llm = fake([lambda m: ("SUMMARY: favourite class 7B" if "7B" in m[1]["content"] else "SUMMARY: more")
                    if "keep the memory" in m[0]["content"] else "ok " + "x" * 150,
                    "ok " + "x" * 150])
        chat(client, f"question {i} " + "y" * 100, conversation_id=cid)
        requests.append(llm.calls)
    summaries = [c for c in requests if len(c) == 2]
    assert 1 <= len(summaries) < 6  # now and then, not with every message
    assert "My favourite class is 7B" in summaries[0][0]["messages"][1]["content"]

    restart(client)
    llm = fake(["7B"])
    chat(client, "Which is my favourite class?", conversation_id=cid)
    # Every earlier message is either in the summary or still sent.
    system = llm.calls[-1]["messages"][0]["content"]
    assert "SUMMARY: favourite class 7B" in system and "SUMMARY: more" in system  # later notes never replace earlier ones
    assert any("question 11 " in c for c in sent(llm, -1))
    assert len(client.get(f"{URL}/{cid}").json()["messages"]) == 28  # the user still sees all of it


def test_failed_summary_does_not_stop_the_chat(client, fake, monkeypatch):
    monkeypatch.setattr(memory, "MAX_HISTORY_CHARS", 300)
    fake(["a" * 200, "b" * 200])
    cid = chat(client, "one")["conversation_id"]
    chat(client, "two", conversation_id=cid)

    def down(_):
        raise AIProviderError("AI provider error (429)")
    fake([down, "still here"])
    assert chat(client, "three", conversation_id=cid)["reply"] == "still here"


def test_two_messages_at_once_are_both_kept(client, fake):
    """Same chat open in two tabs."""
    from app.ai.agent import ChatAgent
    from app.ai.runtime import registry
    from app.ai.schemas import ChatRequest
    from app.core.security import Actor, Role
    from tests.conftest import FakeLLM

    class Slow(FakeLLM):
        async def chat(self, messages, tools=None):
            await asyncio.sleep(0.05)
            return await super().chat(messages, tools)

    fake(["Hi"])
    cid = chat(client, "start")["conversation_id"]
    actor = Actor("admin", Role.ADMIN)

    async def both():
        services = build_services(settings, email_sender=client.emails)
        agents = [ChatAgent(lambda: Slow(["reply"]), services, registry) for _ in range(2)]
        await asyncio.gather(*(a.chat(ChatRequest(message=f"tab {i}", conversation_id=cid), actor)
                               for i, a in enumerate(agents)))
    asyncio.run(both())
    restart(client)
    assert len(client.get(f"{URL}/{cid}").json()["messages"]) == 6
