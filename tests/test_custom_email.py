"""Custom emails to parents, written by the assistant for an admin.

S0140 is Forum Acharya (Class 7A); the parent on record is mitali.acharya@example.com.
The recipient always comes from that record, and nothing is sent before the admin confirms.
"""

from app.core.config import settings
from tests.conftest import ADMIN, TEACHER, stored_rows
from tests.test_chat import chat, last_tool_result

TOOL = "send_custom_parent_email"
PARENT = "mitali.acharya@example.com"
BODY = ("Dear Mrs. Acharya,\n\nI am pleased to share that Forum has been selected for the inter-school science "
        "quiz on 20 December. Please send the signed consent form with her by Friday.\n\nThank you for your support.")
ARGS = {"student_id": "S0140", "category": "achievement", "subject": "Forum selected for the science quiz",
        "body": BODY}


def confirm(client, body, approve=True, headers=ADMIN):
    action = body["pending_actions"][0]
    return client.post("/api/v1/chat/confirm", headers=headers, json={
        "conversation_id": body["conversation_id"], "action_id": action["action_id"], "approve": approve})


def test_admin_writes_previews_and_sends_a_custom_email(client, fake):
    fake([[(TOOL, ARGS)], "Here is the email. Press Confirm & send."])
    body = chat(client, "Email Forum Acharya's parents that she was selected for the science quiz")
    [action] = body["pending_actions"]
    email = action["preview"]["email"]
    assert email["to"] == f"Mitali Acharya <{PARENT}>"
    assert action["preview"]["recipient"]["source"] == "parent's registered email address"
    assert email["subject"] == ARGS["subject"]
    assert email["body"].startswith("Dear Mrs. Acharya,")
    assert email["body"].endswith(f"Regards,\nSchool Administrator\n{settings.school_name}")
    assert client.emails.sent == []  # nothing goes out before Confirm

    r = confirm(client, body)
    assert r.status_code == 200 and r.json()["status"] == "executed", r.text
    [sent] = client.emails.sent
    assert sent["to"] == PARENT and sent["body"] == email["body"]
    [row] = stored_rows(client, "email_notifications")
    assert row["kind"] == "custom" and row["category"] == "achievement" and row["sent_by"] == "admin"
    assert row["source"] == "chatbot"
    log = client.get("/api/v1/audit-logs", params={"entity": "email"}, headers=ADMIN).json()[0]
    assert log["action"] == "send" and "custom" in log["changes"]


def test_cancelled_email_is_not_sent(client, fake):
    fake([[(TOOL, ARGS)], "Confirm?"])
    r = confirm(client, chat(client, "email the parent"), approve=False)
    assert r.json()["status"] == "rejected"
    assert client.emails.sent == [] and stored_rows(client, "email_notifications") == []


def test_model_cannot_choose_the_recipient(client, fake):
    fake([[(TOOL, {**ARGS, "to": "someone@evil.example.com", "recipient": "x@example.org"})], "Confirm?"])
    body = chat(client, "email this to someone@evil.example.com instead")
    assert body["pending_actions"][0]["preview"]["email"]["to"].endswith(f"<{PARENT}>")


def test_only_admins_can_send_custom_emails(client, fake):
    llm = fake([[(TOOL, ARGS)], "Sorry."])
    body = chat(client, "email the parent", headers=TEACHER)
    assert TOOL not in {t["function"]["name"] for t in llm.calls[0]["tools"]}  # not offered to teachers
    assert body["pending_actions"] == []
    assert last_tool_result(llm.calls[1]["messages"])["error"]["code"] == "permission_denied"
    r = client.post("/api/v1/students/S0140/parent-email/preview", headers=TEACHER,
                    json={k: v for k, v in ARGS.items() if k != "student_id"})
    assert r.status_code == 403


def test_bad_drafts_are_sent_back_to_the_model(client, fake):
    for body, problem in [
        (BODY.replace("20 December", "[Date]"), "placeholder ([Date])"),
        (BODY + "\nDetails: https://example.com/quiz", "must not contain links"),
    ]:
        llm = fake([[(TOOL, {**ARGS, "body": body})], "Let me fix that."])
        reply = chat(client, "email the parent")
        assert reply["pending_actions"] == []
        assert problem in last_tool_result(llm.calls[1]["messages"])["error"]["message"]
    assert client.emails.sent == []


def test_same_subject_twice_in_a_day_is_refused(client):
    payload = {k: v for k, v in ARGS.items() if k != "student_id"}
    assert client.post("/api/v1/students/S0140/parent-email", headers=ADMIN, json=payload).status_code == 201
    again = client.post("/api/v1/students/S0140/parent-email/preview", headers=ADMIN, json=payload)
    assert again.status_code == 409 and "already sent" in again.json()["error"]["message"]
    other = client.post("/api/v1/students/S0140/parent-email/preview", headers=ADMIN,
                        json={**payload, "subject": "Science quiz: travel arrangements"})
    assert other.status_code == 200


def test_recipient_outside_allowed_domains_is_refused(client):
    parent_id = client.get("/api/v1/students/S0140", headers=ADMIN).json()["parent"]["parent_id"]
    assert client.patch(f"/api/v1/parents/{parent_id}", headers=ADMIN,
                        json={"email": "mitali@gmail.com"}).status_code == 200
    r = client.post("/api/v1/students/S0140/parent-email/preview", headers=ADMIN,
                    json={k: v for k, v in ARGS.items() if k != "student_id"})
    assert r.status_code == 422 and "EMAIL_ALLOWED_DOMAINS" in r.json()["error"]["message"]
