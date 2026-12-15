"""The daily review list of parent attendance warnings.

Seed data: 80 active students are below 75% (latest school day 11 Dec 2026). S0140 (Class 7A,
35%) is taught by T006, who teaches 6B, 6C, 7A and 7B. S0019 has 100% attendance. Nothing on
the list is ever sent without someone approving it.
"""

from tests.conftest import ADMIN, as_teacher, stored_rows
from tests.test_chat import chat, last_tool_result

REVIEW = "/api/v1/attendance-warnings/review"
T006 = as_teacher("T006")


def review(client, headers=ADMIN, **params):
    r = client.get(REVIEW, headers=headers, params=params)
    assert r.status_code == 200, r.text
    return r.json()


def item(body, student_id):
    return next(i for i in body["items"] if i["student_id"] == student_id)


def test_review_lists_students_below_threshold(ro_client):
    body = review(ro_client)
    assert body["as_of"] == "2026-12-11" and body["threshold"] == 75
    assert body["counts"] == {"ready": 80, "new_today": 0, "cooldown": 0, "skipped": 0, "no_email": 0}
    assert all(i["attendance_pct"] < 75 for i in body["items"])
    assert [i["attendance_pct"] for i in body["items"]] == sorted(i["attendance_pct"] for i in body["items"])
    s = item(body, "S0140")
    assert s == s | {"class_id": "C07A", "attendance_pct": 35.0, "status": "ready", "recent_absences": 10}
    assert s["parent_email"].endswith("@example.com")
    assert ro_client.emails.sent == []  # reviewing never sends anything


def test_teachers_see_only_their_classes(ro_client):
    body = review(ro_client, T006)
    assert {i["class_id"] for i in body["items"]} <= {"C06B", "C06C", "C07A", "C07B"}
    assert body["counts"]["ready"] == 15 and item(body, "S0140")
    assert review(ro_client, T006, class_id="7A")["items"][0]["class_id"] == "C07A"  # "7A" works too
    other = ro_client.get(REVIEW, headers=as_teacher("T001"), params={"class_id": "C07A"})
    assert other.status_code == 403


def test_bulk_send_checks_every_student(client):
    r = client.post("/api/v1/attendance-warnings/send", headers=T006,
                    json={"student_ids": ["S0140", "s0140", "S0019", "S9999"], "note": "Please meet me on Friday."})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["sent"] == 1 and body["not_sent"] == 2  # the duplicate is sent once
    outcome = {o["student_id"]: o for o in body["results"]}
    assert outcome["S0140"]["status"] == "sent" and outcome["S0140"]["notification_id"]
    assert "not below 75%" in outcome["S0019"]["message"]
    assert "not found" in outcome["S9999"]["message"]
    [email] = client.emails.sent
    assert "Please meet me on Friday." in email["body"] and "Regards,\nAadhya Buch" in email["body"]

    # just warned: still on the list, but waiting for the 3-day cooldown
    s = item(review(client), "S0140")
    assert s["status"] == "cooldown" and s["last_warning_at"] and s["next_allowed_at"]
    again = client.post("/api/v1/attendance-warnings/send", headers=ADMIN, json={"student_ids": ["S0140"]}).json()
    assert again["sent"] == 0 and "Only one warning can be sent every 3 days" in again["results"][0]["message"]

    # a teacher cannot send for classes they do not teach
    other = client.post("/api/v1/attendance-warnings/send", headers=as_teacher("T001"),
                        json={"student_ids": ["S0848"]}).json()
    assert other["sent"] == 0 and "only email parents of students in classes you teach" in other["results"][0]["message"]


def test_failed_delivery_is_reported_and_stored(client):
    client.emails.fail_with = "SMTP error: connection refused"
    body = client.post("/api/v1/attendance-warnings/send", headers=ADMIN, json={"student_ids": ["S0140"]}).json()
    assert body["results"][0]["status"] == "failed" and "connection refused" in body["results"][0]["message"]
    [row] = stored_rows(client, "email_notifications")
    assert row["status"] == "failed" and row["student_id"] == "S0140"
    assert item(review(client), "S0140")["status"] == "ready"  # a failed attempt does not start the cooldown


def test_skip_and_restore(client):
    url = "/api/v1/students/S0140/attendance-warning/skip"
    assert client.post(url, headers=T006, json={"reason": "x"}).status_code == 422
    assert client.post(url, headers=T006, json={"reason": "On medical leave", "days": 90}).status_code == 422
    r = client.post(url, headers=T006, json={"reason": "On medical leave until next week", "days": 10})
    assert r.status_code == 201, r.text
    assert r.json()["skipped_until"] == "2026-12-24"

    s = item(review(client), "S0140")
    assert s["status"] == "skipped" and s["skip_reason"] == "On medical leave until next week"
    assert review(client)["counts"]["ready"] == 79
    assert client.post(url, headers=as_teacher("T001"), json={"reason": "Not my class"}).status_code == 403

    assert client.delete(url, headers=T006).status_code == 204
    assert item(review(client), "S0140")["status"] == "ready"
    assert client.delete(url, headers=T006).status_code == 404
    log = client.get("/api/v1/audit-logs", params={"entity": "warning_skip"}, headers=ADMIN).json()
    assert [e["action"] for e in log] == ["cancel", "create"]


def test_newly_below_after_todays_attendance(client):
    """A student who drops below 75% on the latest school day is flagged as new."""
    att = client.get("/api/v1/students/S0019/attendance", headers=ADMIN).json()
    records = [r for r in att["records"] if r["status"] in ("present", "late")]
    total = att["summary"]["total_days"]
    keep = (3 * (total + 1)) // 4  # attended days that are >= 75% now and < 75% after one more absence
    for r in records[: len(records) - keep]:
        assert client.patch(f"/api/v1/attendance/{r['attendance_id']}", headers=ADMIN,
                            json={"status": "absent"}).status_code == 200
    assert "S0019" not in {i["student_id"] for i in review(client)["items"]}

    class_id = att["class_id"]
    marked = client.post("/api/v1/attendance/mark", headers=ADMIN, json={
        "class_id": class_id, "date": "2026-12-14", "default_status": "present",
        "records": [{"student_id": "S0019", "status": "absent"}]})
    assert marked.status_code == 200, marked.text
    body = review(client)
    assert body["as_of"] == "2026-12-14" and body["counts"]["new_today"] == 1
    assert body["items"][0]["student_id"] == "S0019" and body["items"][0]["newly_below"]  # new ones first


def test_chatbot_reads_the_review_list(client, fake):
    llm = fake([[("list_attendance_warnings_to_review", {"class_id": "7A"})], "15 parents can be warned."])
    body = chat(client, "Whose parents need an attendance warning today in 7A?", headers=T006)
    result = last_tool_result(llm.calls[1]["messages"])
    assert result["counts"]["ready"] >= 1 and result["students"][0]["student_id"] == "S0140"
    assert "parent_email" not in result["students"][0]
    assert body["pending_actions"] == [] and client.emails.sent == []  # reading the list sends nothing
