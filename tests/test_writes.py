"""Insert / update / delete through the API, with data consistency checks."""

import subprocess
import sys
from pathlib import Path

from tests.conftest import ADMIN, TEACHER, as_teacher, persisted_dir, stored_rows

VALIDATOR = Path(__file__).resolve().parents[1] / "scripts" / "validate_seed_data.py"
NEW_STUDENT = {
    "first_name": "Aarav", "last_name": "Mehta", "gender": "Male", "date_of_birth": "2011-06-15",
    "class_id": "C10A", "uses_transport": True,
    "parent": {"first_name": "Rohit", "last_name": "Mehta", "gender": "Male", "relation": "Father",
               "email": "rohit.mehta@example.com", "phone": "9876543210",
               "address": "12 MG Road, Kothrud", "city": "Pune"},
}


def assert_consistent(client):
    result = subprocess.run([sys.executable, str(VALIDATOR), "--dir", str(persisted_dir(client))],
                            capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_add_new_student(client):
    r = client.post("/api/v1/students", json=NEW_STUDENT, headers=ADMIN)
    assert r.status_code == 201, r.text
    body = r.json()
    sid = body["student"]["student_id"]
    assert sid == "S1001" and body["student"]["class_id"] == "C10A"
    assert len(body["fees_created"]) == 2  # Q4 tuition + transport (Q1-Q3 already due)
    assert client.get(f"/api/v1/students/{sid}").json()["parent"]["first_name"] == "Rohit"
    log = client.get("/api/v1/audit-logs", params={"entity": "student"}, headers=ADMIN).json()
    assert log[0]["entity_id"] == sid and log[0]["action"] == "create"
    assert_consistent(client)


def test_update_contact_info_as_teacher(client):
    r = client.patch("/api/v1/students/S0001", json={"phone": "9123456789"}, headers=TEACHER)
    assert r.status_code == 200 and r.json()["phone"] == "9123456789"
    # persisted to storage (the CSV file or the database)
    assert "9123456789" in (persisted_dir(client) / "students.csv").read_text()


def test_teacher_cannot_change_class(client):
    r = client.patch("/api/v1/students/S0001", json={"class_id": "C09A"}, headers=TEACHER)
    assert r.status_code == 403


def test_validation_errors(client):
    bad_phone = client.patch("/api/v1/students/S0001", json={"phone": "12345"}, headers=ADMIN)
    assert bad_phone.status_code == 422
    unknown_field = client.patch("/api/v1/students/S0001", json={"salary": 1}, headers=ADMIN)
    assert unknown_field.status_code == 422
    full = client.patch("/api/v1/classes/C10A", json={"capacity": 5}, headers=ADMIN)
    assert full.status_code == 422


def test_mark_attendance_for_class(client):
    c = client.get("/api/v1/classes/C01A").json()
    teacher = as_teacher(c["class_teacher_id"])
    students = client.get("/api/v1/classes/C01A/students").json()
    first = students[0]["student_id"]
    payload = {"class_id": "C01A", "date": "2026-12-14", "default_status": "present",
               "records": [{"student_id": first, "status": "absent", "remarks": "Fever"}]}
    r = client.post("/api/v1/attendance/mark", json=payload, headers=teacher)
    assert r.status_code == 200, r.text
    assert r.json()["created"] == len(students) and r.json()["summary"]["absent"] == 1
    # re-marking the same day updates instead of duplicating
    payload["records"][0]["status"] = "present"
    r2 = client.post("/api/v1/attendance/mark", json=payload, headers=teacher).json()
    assert r2["created"] == 0 and r2["updated"] == 1
    assert_consistent(client)


def test_attendance_rules(client):
    future = client.post("/api/v1/attendance/mark", headers=ADMIN,
                         json={"class_id": "C01A", "date": "2026-12-30", "default_status": "present"})
    assert future.status_code == 422
    sunday = client.post("/api/v1/attendance/mark", headers=ADMIN,
                         json={"class_id": "C01A", "date": "2026-12-13", "default_status": "present"})
    assert sunday.status_code == 422
    not_my_class = client.post("/api/v1/attendance/mark", headers=as_teacher("T060"),
                               json={"class_id": "C01A", "date": "2026-12-14", "default_status": "present"})
    assert not_my_class.status_code == 403


def test_fee_payment(client):
    item = client.get("/api/v1/fees/pending", params={"limit": 1}).json()["items"][0]
    fees = client.get(f"/api/v1/students/{item['student_id']}/fees").json()["fees"]
    fee = next(f for f in fees if f["status"] != "paid" and f["due_date"] < "2026-12-14")
    outstanding = fee["amount_due"] - fee["amount_paid"]
    too_much = client.post(f"/api/v1/fees/{fee['fee_id']}/payments", headers=ADMIN,
                           json={"amount": outstanding + 1, "payment_mode": "UPI"})
    assert too_much.status_code == 422
    paid = client.post(f"/api/v1/fees/{fee['fee_id']}/payments", headers=ADMIN,
                       json={"amount": outstanding, "payment_mode": "UPI"}).json()
    assert paid["status"] == "paid" and paid["receipt_no"]
    assert client.post(f"/api/v1/fees/{fee['fee_id']}/payments", headers=TEACHER,
                       json={"amount": 1, "payment_mode": "UPI"}).status_code == 403


def test_soft_and_hard_delete_student(client):
    soft = client.delete("/api/v1/students/S0002", headers=ADMIN).json()
    assert soft["action"] == "deactivated"
    assert client.get("/api/v1/analytics/summary").json()["active_students"] == 999
    hard = client.delete("/api/v1/students/S0002", params={"hard": True}, headers=ADMIN).json()
    assert hard["action"] == "deleted" and hard["removed"]["attendance"] == 60
    assert client.get("/api/v1/students/S0002").status_code == 404
    assert client.delete("/api/v1/students/S0003", headers=TEACHER).status_code == 403
    assert_consistent(client)


def test_teacher_delete_guard_and_reassignment(client):
    assert client.delete("/api/v1/teachers/T001", headers=ADMIN).status_code == 409
    eng = next(s for s in client.get("/api/v1/classes/C10A").json()["subjects"] if s["subject_name"] == "English")

    # A busy colleague is refused, with the clashing periods listed
    busy = next(t for t in client.get("/api/v1/teachers", params={"subject_id": eng["subject_id"]}).json()["items"]
                if t["teacher_id"] != eng["teacher_id"])
    clash = client.patch(f"/api/v1/class-subjects/{eng['class_subject_id']}",
                         json={"teacher_id": busy["teacher_id"]}, headers=ADMIN)
    assert clash.status_code == 409 and clash.json()["error"]["details"]

    # A newly hired teacher has a free timetable and can take over
    new = client.post("/api/v1/teachers", headers=ADMIN, json={
        "first_name": "Neha", "last_name": "Kulkarni", "gender": "Female", "date_of_birth": "1990-02-01",
        "email": "neha.kulkarni@staff.example.org", "phone": "9822001122", "subject_id": eng["subject_id"],
        "designation": "TGT", "qualification": "M.A., B.Ed"}).json()
    r = client.patch(f"/api/v1/class-subjects/{eng['class_subject_id']}",
                     json={"teacher_id": new["teacher_id"]}, headers=ADMIN)
    assert r.status_code == 200, r.text
    tt = client.get("/api/v1/classes/C10A/timetable").json()
    assert all(e["teacher_id"] == new["teacher_id"] for e in tt if e["subject_name"] == "English")
    assert client.get(f"/api/v1/teachers/{new['teacher_id']}").json()["teacher"]["weekly_periods"] == eng["periods_per_week"]
    assert_consistent(client)


def test_enter_and_correct_marks(client):
    r = client.post("/api/v1/results", headers=ADMIN, json={
        "exam_id": "EXM04", "student_id": "S0001", "subject_id": "SUB01", "marks_obtained": 70})
    assert r.status_code == 422  # Pre-Board is only for grades 10 and 12; S0001 is not
    results = client.get("/api/v1/students/S0001/results", params={"exam_id": "EXM03"}).json()
    subj = results["exams"][0]["subjects"][0]
    rid = next(row["result_id"] for row in stored_rows(client, "results")
               if row["student_id"] == "S0001" and row["exam_id"] == "EXM03" and row["subject_id"] == subj["subject_id"])
    upd = client.patch(f"/api/v1/results/{rid}", json={"marks_obtained": 25}, headers=ADMIN).json()
    assert upd["marks_obtained"] == 25 and upd["grade"] == "A1"
    assert client.patch(f"/api/v1/results/{rid}", json={"marks_obtained": 26}, headers=ADMIN).status_code == 422
