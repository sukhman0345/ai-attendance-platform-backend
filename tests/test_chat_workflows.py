"""Admissions, teachers and fees through the chatbot (scripted fake LLM)."""

from tests.conftest import ADMIN, TEACHER, stored_rows
from tests.test_chat import chat, last_tool_result
from tests.test_writes import NEW_STUDENT

STUDENT = {**NEW_STUDENT, "fee_plan": "quarterly"}
TEACHER_ARGS = {"first_name": "Neha", "last_name": "Rao", "gender": "Female", "date_of_birth": "1990-02-01",
                "email": "neha.rao@example.com", "phone": "9822001122", "subject": "Mathematics",
                "designation": "TGT", "qualification": "M.Sc., B.Ed"}


def confirm(client, body, action=None):
    return client.post("/api/v1/chat/confirm", headers=ADMIN, json={
        "conversation_id": body["conversation_id"], "approve": True,
        "action_id": (action or body["pending_actions"][-1])["action_id"]})


def test_admission_matches_the_form(client, fake):
    fake([[("create_student", STUDENT)], "Please check the card."])
    body = chat(client, "admit")
    details = body["pending_actions"][0]["preview"]["details"]
    assert details["Payment plan"].startswith("Quarterly") and "₹13,500" not in details["Student"]
    quote = client.get("/api/v1/fees/quote", params={"class_id": "C10A", "uses_transport": True}).json()
    due = quote["plans"][1]["instalments"][0]["amount"]
    assert f"Q4 ₹{due:,}" in details["Instalments"]
    assert confirm(client, body).json()["status"] == "executed"
    fees = client.get("/api/v1/students/S1001/fees").json()
    assert fees["overview"]["total_due"] == due and fees["payments"] == []  # admitting is not paying


def test_plan_and_transport_have_to_be_asked(client, fake):
    llm = fake([[("create_student", NEW_STUDENT | {"uses_transport": None})], "How will the fees be paid?"])
    body = chat(client, "admit")
    error = last_tool_result(llm.calls[1]["messages"])["error"]
    assert {"uses_transport", "fee_plan"} <= {d["field"] for d in error["details"]} and "ask for one" in error["message"]
    assert body["pending_actions"] == []


def test_correction_replaces_the_earlier_card(client, fake):
    fake([[("create_student", STUDENT)], "Check it.",
          [("create_student", {**STUDENT, "first_name": "Arav"})], "Corrected."])
    first = chat(client, "admit Aarav")
    second = chat(client, "it is spelled Arav", conversation_id=first["conversation_id"])
    old = confirm(client, first)
    assert old.status_code == 409 and "replaced" in old.json()["error"]["message"]
    assert confirm(client, second).json()["status"] == "executed"
    assert sum(s["last_name"] == "Mehta" and s["first_name"] in ("Arav", "Aarav") and s["student_id"] == "S1001"
               for s in stored_rows(client, "students")) == 1


def test_create_teacher(client, fake):
    fake([[("create_teacher", TEACHER_ARGS)], "Check it."])
    body = chat(client, "add a teacher")
    assert body["pending_actions"][0]["preview"]["details"]["Subject"] == "Mathematics"
    assert confirm(client, body).json()["result"]["first_name"] == "Neha"
    fake([[("create_teacher", TEACHER_ARGS)], "Already used."])
    again = chat(client, "again")
    assert not again["pending_actions"] and not again["tools_used"][0]["ok"]  # duplicate e-mail
    fake([[("create_teacher", TEACHER_ARGS)], "Not allowed."])
    assert chat(client, "add", headers=TEACHER)["tools_used"][0]["error"]


def test_payment_needs_money_received(client, fake):
    sid = client.get("/api/v1/fees/pending", params={"limit": 1}).json()["items"][0]["student_id"]
    before = client.get(f"/api/v1/students/{sid}/fees").json()
    args = {"student_id": sid, "amount": 1000, "payment_mode": "Cash"}
    for bad in ({}, {"payment_received": False}, {"payment_received": True, "payment_mode": "Crypto"},
                {"payment_received": True, "amount": 10**7}):
        fake([[("record_fee_payment", {**args, **bad})], "No."])
        body = chat(client, "pay")
        assert not body["pending_actions"] and not body["tools_used"][0]["ok"], bad
    fake([[("get_student_fees", {"student_id": sid}), ("record_fee_payment", {**args, "payment_received": True})], "Ok"])
    body = chat(client, "received 1000 in cash")
    assert client.get(f"/api/v1/students/{sid}/fees").json() == before  # not before the confirmation
    details = body["pending_actions"][0]["preview"]["details"]
    assert details["Method"] == "Cash" and details["Amount received"] == "₹1,000"
    assert confirm(client, body).json()["status"] == "executed"
    after = client.get(f"/api/v1/students/{sid}/fees").json()
    assert after["overview"]["outstanding"] == before["overview"]["outstanding"] - 1000
    assert after["payments"][0]["source"] == "chatbot"


def test_configure_fee_then_monthly_plan(client, fake):
    sid = next(f["student_id"] for f in client.get("/api/v1/fees", params={
        "grade": 1, "term": "Q4", "status": "pending", "fee_type": "Transport"}).json()["items"])
    llm = fake([[("get_fee_structure", {"class_id": "1A", "uses_transport": True}),
                 ("set_fee_plan", {"student_id": sid, "plan": "monthly"})], "What is the monthly amount?"])
    chat(client, "monthly please")
    assert "configured" in last_tool_result(llm.calls[1]["messages"])["error"]["message"]
    fake([[("set_fee_structure", {"grade": 1, "fee_type": "Tuition", "monthly_amount": 3100}),
           ("set_fee_structure", {"grade": 1, "fee_type": "Transport", "monthly_amount": 1600})], "Confirm both"])
    body = chat(client, "3100 and 1600")
    assert body["pending_actions"][0]["preview"]["changes"] == {"monthly_amount": [None, 3100]}
    for action in body["pending_actions"]:  # two proposals of one message do not replace each other
        assert confirm(client, body, action).json()["status"] == "executed"
    fake([[("set_fee_plan", {"student_id": sid, "plan": "monthly"})], "Confirm"])
    assert confirm(client, chat(client, "now monthly")).json()["status"] == "executed"
    months = [f for f in client.get(f"/api/v1/students/{sid}/fees").json()["fees"] if f["plan"] == "monthly"]
    assert {f["amount_due"] for f in months if f["fee_type"] == "Tuition"} == {3100}
    assert {f["term"] for f in months} == {"Jan", "Feb", "Mar"}


def test_empty_answer_is_retried_once_with_more_room():
    import asyncio

    from app.ai.llm.base import LLMResponse
    from app.ai.llm.openai_compatible import OpenAICompatibleClient

    client = OpenAICompatibleClient.__new__(OpenAICompatibleClient)
    client.model, client.max_tokens = "m", 100
    limits, answers = [], [LLMResponse(None, finish_reason="length"), LLMResponse("Which city?")]

    async def request(messages, tools, max_tokens):
        limits.append(max_tokens)
        return answers.pop(0)
    client._request = request
    assert asyncio.run(client.chat([])).content == "Which city?" and limits == [100, 300]
