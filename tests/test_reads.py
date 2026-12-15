"""The example questions from the requirements, answered from real CSV data."""

import csv
from collections import Counter

from tests.conftest import DATA_DIR


def rows(name):
    with open(DATA_DIR / f"{name}.csv", newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def test_health(ro_client):
    assert ro_client.get("/health").json() == {"status": "healthy"}


def test_how_many_students_enrolled(ro_client):
    summary = ro_client.get("/api/v1/analytics/summary").json()
    assert summary["active_students"] == len(rows("students"))
    assert summary["classes"] == 36


def test_attendance_of_a_student(ro_client):
    expected = Counter(r["status"] for r in rows("attendance") if r["student_id"] == "S0001")
    body = ro_client.get("/api/v1/students/S0001/attendance").json()
    s = body["summary"]
    assert (s["present"], s["late"], s["absent"], s["excused"]) == (
        expected["present"], expected["late"], expected["absent"], expected["excused"])
    assert s["attendance_pct"] == round((expected["present"] + expected["late"]) / sum(expected.values()) * 100, 1)


def test_pending_fees(ro_client):
    owing = {r["student_id"] for r in rows("fees") if r["status"] != "paid" and r["due_date"] < "2026-12-14"}
    body = ro_client.get("/api/v1/fees/pending", params={"limit": 1000}).json()
    assert body["total"] == len(owing)
    assert {i["student_id"] for i in body["items"]} == owing
    assert body["items"][0]["overdue_amount"] >= body["items"][-1]["overdue_amount"]


def test_highest_scoring_students_in_a_class(ro_client):
    body = ro_client.get("/api/v1/exams/top-students", params={"class_id": "C10A", "limit": 3}).json()
    assert body["exam"]["exam_id"] == "EXM03"  # latest completed exam
    pcts = [s["percentage"] for s in body["students"]]
    assert pcts == sorted(pcts, reverse=True) and len(pcts) == 3
    assert all(s["class_id"] == "C10A" for s in body["students"])


def test_teachers_assigned_to_class_10(ro_client):
    body = ro_client.get("/api/v1/classes/teachers", params={"grade": 10}).json()
    c10 = {c["class_id"] for c in rows("classes") if c["grade"] == "10"}
    expected = {r["teacher_id"] for r in rows("class_subjects") if r["class_id"] in c10}
    expected |= {c["class_teacher_id"] for c in rows("classes") if c["class_id"] in c10}
    assert {t["teacher_id"] for t in body} == expected


def test_students_below_75_percent(ro_client):
    body = ro_client.get("/api/v1/analytics/low-attendance").json()
    assert len(body) == 80
    assert all(s["attendance_pct"] < 75 for s in body)


def test_student_search_and_profile(ro_client):
    s = rows("students")[0]
    found = ro_client.get("/api/v1/students", params={"search": f"{s['first_name']} {s['last_name']}"}).json()
    assert s["student_id"] in {x["student_id"] for x in found["items"]}
    profile = ro_client.get(f"/api/v1/students/{s['student_id']}").json()
    assert profile["parent"]["parent_id"] == s["parent_id"]


def test_class_timetable_and_analytics(ro_client):
    assert len(ro_client.get("/api/v1/classes/C10A/timetable").json()) == 40
    assert len(ro_client.get("/api/v1/analytics/class-attendance", params={"grade": 10}).json()) == 3
    declining = ro_client.get("/api/v1/analytics/declining-attendance").json()
    assert declining and all(d["drop"] >= 15 for d in declining)


def test_not_found_is_a_clean_error(ro_client):
    r = ro_client.get("/api/v1/students/S9999")
    assert r.status_code == 404
    assert r.json()["error"]["code"] == "not_found"


def test_dashboard_endpoints(ro_client):
    trend = ro_client.get("/api/v1/analytics/attendance-trend", params={"days": 10}).json()
    assert len(trend) == 10 and trend[-1]["date"] == "2026-12-11" and trend[-1]["total"] == 1000
    coll = ro_client.get("/api/v1/fees/collection").json()
    fees = rows("fees")
    assert coll["total_due"] == sum(int(f["amount_due"]) for f in fees)
    assert coll["collected"] == sum(int(f["amount_paid"]) for f in fees)
    assert [t["term"] for t in coll["terms"]] == ["Q1", "Q2", "Q3", "Q4"] and coll["terms"][3]["overdue"] == 0
    recent = ro_client.get("/api/v1/students", params={"sort": "recent", "limit": 5}).json()["items"]
    dates = [s["admission_date"] for s in recent]
    assert dates == sorted(dates, reverse=True) and dates[0] == max(s["admission_date"] for s in rows("students"))


def test_fee_list_and_payment_history(ro_client):
    page = ro_client.get("/api/v1/fees", params={"status": "partial", "limit": 5}).json()
    assert page["total"] == sum(f["status"] == "partial" for f in rows("fees"))
    assert all(f["status"] == "partial" and f["student_name"] for f in page["items"])
    hist = ro_client.get("/api/v1/fees", params={"sort": "recent_payment", "limit": 20}).json()["items"]
    paid = [f["paid_date"] for f in hist]
    assert all(paid) and paid == sorted(paid, reverse=True)


def test_exam_summary(ro_client):
    body = ro_client.get("/api/v1/exams/summary", params={"class_id": "C10A"}).json()
    assert body["exam"]["exam_id"] == "EXM03" and body["scope"] == "class C10A"
    assert body["students"] == sum(body["grade_distribution"].values()) > 0
    assert 0 < body["average_pct"] <= 100 and body["subjects"]
