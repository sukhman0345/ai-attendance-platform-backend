"""Parent attendance emails: built from real records, approved before sending, recorded and audited.

S0140 (Forum Acharya, Class 7A, class teacher T006) has 35% attendance in the seed data.
S0019 has 100%. T001 does not teach Class 7A. The email server is replaced by a fake sender.
"""

from app.core.config import settings
from tests.conftest import ADMIN, TEACHER, as_teacher, stored_rows
from tests.test_chat import chat

LOW = "S0140"
CLASS_TEACHER = as_teacher("T006")


def preview(client, student_id=LOW, headers=ADMIN, note=None):
    return client.post(f"/api/v1/students/{student_id}/attendance-warning/preview", headers=headers,
                       json={"note": note})


def send(client, student_id=LOW, headers=ADMIN, note=None):
    return client.post(f"/api/v1/students/{student_id}/attendance-warning", headers=headers, json={"note": note})


def rows(client, name):
    return stored_rows(client, name)


def test_preview_uses_real_attendance_and_sends_nothing(client):
    r = preview(client)
    assert r.status_code == 200, r.text
    d = r.json()
    profile = client.get(f"/api/v1/students/{LOW}/attendance", headers=ADMIN).json()["summary"]
    assert d["to"] == "mitali.acharya@example.com" and d["parent_name"] == "Mitali Acharya"
    assert d["attendance"]["attendance_pct"] == profile["attendance_pct"] == 35.0
    assert f"Attendance this term: {profile['attendance_pct']}%" in d["body"]
    assert f"Days absent: {profile['absent']}" in d["body"]
    assert "Forum Acharya (Class 7A" in d["body"] and d["subject"].startswith("Attendance concern: Forum Acharya")
    assert client.emails.sent == [] and rows(client, "email_notifications") == []


def test_send_records_audits_and_enforces_cooldown(client):
    r = send(client, headers=CLASS_TEACHER, note="Could we meet on Friday?")
    assert r.status_code == 201, r.text
    n = r.json()
    assert n["status"] == "sent" and n["sent_by"] == "T006" and n["source"] == "api"
    [email] = client.emails.sent
    assert email["to"] == "mitali.acharya@example.com" and "Could we meet on Friday?" in email["body"]
    assert email["body"].endswith("Regards,\nAadhya Buch\n" + settings.school_name)  # signed by the teacher

    [stored] = rows(client, "email_notifications")
    assert stored["notification_id"] == n["notification_id"] and stored["body"] == email["body"]  # multi-line body
    log = client.get("/api/v1/audit-logs", params={"entity": "email"}, headers=ADMIN).json()[0]
    assert log["action"] == "send" and log["entity_id"] == n["notification_id"]

    history = client.get("/api/v1/notifications", params={"student_id": LOW}, headers=ADMIN).json()
    assert [h["notification_id"] for h in history] == [n["notification_id"]]

    again = send(client)
    assert again.status_code == 409 and "already sent" in again.json()["error"]["message"]
    assert len(client.emails.sent) == 1


def test_only_low_attendance_and_own_classes(client):
    high = preview(client, "S0019")
    assert high.status_code == 422 and "not below 75%" in high.json()["error"]["message"]
    assert preview(client, headers=TEACHER).status_code == 403  # T001 does not teach 7A
    assert preview(client, headers=CLASS_TEACHER).status_code == 200


def test_note_rules(client):
    assert preview(client, note="See https://example.com").status_code == 422
    assert preview(client, note="x" * 601).status_code == 422


def test_failed_send_is_recorded(client):
    client.emails.fail_with = "SMTP error: connection refused"
    r = send(client)
    assert r.status_code == 422 and "connection refused" in r.json()["error"]["message"]
    [stored] = rows(client, "email_notifications")
    assert stored["status"] == "failed" and "connection refused" in stored["error"]
    client.emails.fail_with = None
    assert send(client).status_code == 201  # a failed attempt does not block a retry


def test_chatbot_proposes_email_and_sends_only_after_confirm(client, fake):
    fake([[("send_parent_attendance_email", {"student_id": LOW, "note": "Please call the office."})],
          "Here is the email. Press Confirm to send it."])
    body = chat(client, "Warn Forum Acharya's parents about attendance")
    [action] = body["pending_actions"]
    assert action["tool"] == "send_parent_attendance_email"
    email = action["preview"]["email"]
    assert email["to"] == "mitali.acharya@example.com" and "35.0%" in email["body"]
    assert "Please call the office." in email["body"]
    assert client.emails.sent == []  # nothing sent before approval

    r = client.post("/api/v1/chat/confirm", headers=ADMIN, json={
        "conversation_id": body["conversation_id"], "action_id": action["action_id"], "approve": True}).json()
    assert r["status"] == "executed", r
    assert [e["to"] for e in client.emails.sent] == ["mitali.acharya@example.com"]
    assert rows(client, "email_notifications")[0]["source"] == "chatbot"


def test_teacher_chatbot_cannot_email_other_classes(client, fake):
    fake([[("send_parent_attendance_email", {"student_id": LOW})], "Sorry."])
    body = chat(client, "Email Forum's parents", headers=TEACHER)
    assert body["pending_actions"] == [] and client.emails.sent == []
