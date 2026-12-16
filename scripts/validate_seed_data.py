"""Check the CSV datasets for referential integrity and business rules.

Usage: python scripts/validate_seed_data.py [--dir data/csv]
Exits with status 1 if any check fails. Run it after generating data and
after any test that modifies the CSV files.
"""

from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter, defaultdict
from pathlib import Path

PRIMARY_KEYS = {
    "subjects": "subject_id", "teachers": "teacher_id", "classes": "class_id",
    "class_subjects": "class_subject_id", "timetables": "timetable_id", "parents": "parent_id",
    "students": "student_id", "attendance": "attendance_id", "fees": "fee_id",
    "exams": "exam_id", "results": "result_id", "audit_log": "log_id",
    "email_notifications": "notification_id", "users": "user_id",
    "warning_skips": "skip_id", "fee_structures": "structure_id", "payments": "payment_id",
    "feedback": "feedback_id",
}
FOREIGN_KEYS = [  # (table, column, referenced table)
    ("teachers", "subject_id", "subjects"),
    ("classes", "class_teacher_id", "teachers"),
    ("class_subjects", "class_id", "classes"), ("class_subjects", "subject_id", "subjects"),
    ("class_subjects", "teacher_id", "teachers"),
    ("timetables", "class_id", "classes"), ("timetables", "subject_id", "subjects"),
    ("timetables", "teacher_id", "teachers"),
    ("students", "class_id", "classes"), ("students", "parent_id", "parents"),
    ("attendance", "student_id", "students"), ("attendance", "class_id", "classes"),
    ("attendance", "marked_by", "teachers"),
    ("fees", "student_id", "students"),
    ("results", "exam_id", "exams"), ("results", "student_id", "students"),
    ("results", "class_id", "classes"), ("results", "subject_id", "subjects"),
    ("email_notifications", "student_id", "students"), ("email_notifications", "parent_id", "parents"),
    ("warning_skips", "student_id", "students"),
    ("payments", "student_id", "students"), ("payments", "fee_id", "fees"),
]

failures: list[str] = []


def check(ok: bool, message: str) -> None:
    print(f"  [{'PASS' if ok else 'FAIL'}] {message}")
    if not ok:
        failures.append(message)


def load(directory: Path) -> dict[str, list[dict]]:
    data = {}
    for name in PRIMARY_KEYS:
        with open(directory / f"{name}.csv", newline="", encoding="utf-8") as fh:
            data[name] = list(csv.DictReader(fh))
    return data


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default=str(Path(__file__).resolve().parent.parent / "data" / "csv"))
    data = load(Path(parser.parse_args().dir))

    print("Primary keys")
    for table, pk in PRIMARY_KEYS.items():
        ids = [r[pk] for r in data[table]]
        check(len(ids) == len(set(ids)) and all(ids), f"{table}.{pk} unique and non-empty ({len(ids)} rows)")

    print("Foreign keys")
    for table, col, ref in FOREIGN_KEYS:
        valid = {r[PRIMARY_KEYS[ref]] for r in data[ref]}
        bad = [r[col] for r in data[table] if r[col] not in valid]
        check(not bad, f"{table}.{col} -> {ref} ({len(bad)} broken)")

    print("User accounts")
    users = data["users"]
    teacher_ids = {t["teacher_id"] for t in data["teachers"]}
    check(all((u["role"] == "teacher") == bool(u["teacher_id"]) for u in users),
          "teacher accounts are linked to a teacher, admin accounts are not")
    check(all(u["teacher_id"] in teacher_ids for u in users if u["teacher_id"]), "users.teacher_id -> teachers")
    linked = [u["teacher_id"] for u in users if u["teacher_id"]]
    check(len(linked) == len(set(linked)), "at most one account per teacher")
    for field in ("username", "email"):
        values = [u[field].lower() for u in users]
        check(len(values) == len(set(values)), f"users.{field} unique")
    check(all(u["password_hash"].startswith("scrypt$") for u in users), "passwords stored only as scrypt hashes")
    check(any(u["role"] == "admin" and u["status"] == "active" for u in users), "at least one active admin")

    print("Business rules")
    students = {s["student_id"]: s for s in data["students"]}
    pairs = {(cs["class_id"], cs["subject_id"]): cs["teacher_id"] for cs in data["class_subjects"]}
    check(len(pairs) == len(data["class_subjects"]), "one teacher per class+subject")
    check(len({c["class_teacher_id"] for c in data["classes"]}) == len(data["classes"]),
          "each class has a different class teacher")
    check(all(pairs.get((t["class_id"], t["subject_id"])) == t["teacher_id"] for t in data["timetables"]),
          "timetable matches class_subjects assignments")
    teacher_slots = Counter((t["teacher_id"], t["day_of_week"], t["period_no"]) for t in data["timetables"])
    check(max(teacher_slots.values()) == 1, "no teacher is in two classes at the same time")
    class_slots = Counter((t["class_id"], t["day_of_week"], t["period_no"]) for t in data["timetables"])
    check(max(class_slots.values()) == 1 and len(class_slots) == len(data["classes"]) * 40,
          "every class has exactly one subject in each of 40 weekly slots")
    weekly = Counter((t["class_id"], t["subject_id"]) for t in data["timetables"])
    check(all(weekly[(cs["class_id"], cs["subject_id"])] == int(cs["periods_per_week"])
              for cs in data["class_subjects"]), "timetable periods match periods_per_week")

    check(all(a["class_id"] == students[a["student_id"]]["class_id"] for a in data["attendance"]),
          "attendance.class_id matches the student's class")
    check(max(Counter((a["student_id"], a["date"]) for a in data["attendance"]).values()) == 1,
          "at most one attendance record per student per day")
    check({a["status"] for a in data["attendance"]} <= {"present", "absent", "late", "excused"},
          "attendance status values are valid")
    check(all(r["class_id"] == students[r["student_id"]]["class_id"] for r in data["results"]),
          "results.class_id matches the student's class")
    check(all((r["class_id"], r["subject_id"]) in pairs for r in data["results"]),
          "results only for subjects taught in that class")
    check(all(r["marks_obtained"] == "" or 0 <= int(r["marks_obtained"]) <= int(r["max_marks"])
              for r in data["results"]), "marks within 0..max_marks")
    check(all(0 <= int(f["amount_paid"]) <= int(f["amount_due"]) for f in data["fees"]),
          "fees: 0 <= amount_paid <= amount_due")
    check(all((f["status"] == "paid") == (f["amount_paid"] == f["amount_due"]) for f in data["fees"]),
          "fees: status 'paid' exactly when fully paid")
    received = Counter()
    for p in data["payments"]:
        received[p["fee_id"]] += int(p["amount"])
    check(all(received[f["fee_id"]] == int(f["amount_paid"]) for f in data["fees"]),
          "payments add up to the amount paid on every instalment")
    check({p["parent_id"] for p in data["parents"]} == {s["parent_id"] for s in data["students"]},
          "every parent has at least one student")
    for table, col in [("students", "email"), ("parents", "email"), ("teachers", "email")]:
        emails = [r[col] for r in data[table] if r[col]]
        check(len(emails) == len(set(emails)), f"{table}.{col} unique")
    check(all(r[c].endswith(("example.com", "example.org"))
              for t, c in [("students", "email"), ("parents", "email"), ("teachers", "email")]
              for r in data[t] if r[c]), "all e-mails use reserved example domains")

    print("\nData profile (what the chatbot should be able to find)")
    att = defaultdict(lambda: [0, 0])
    for a in data["attendance"]:
        att[a["student_id"]][1] += 1
        att[a["student_id"]][0] += a["status"] in ("present", "late")
    pct = {sid: p / t * 100 for sid, (p, t) in att.items()}
    print(f"  students: {len(students)} | below 75% attendance: {sum(v < 75 for v in pct.values())}")
    unpaid = {f["student_id"] for f in data["fees"] if f["status"] != "paid" and f["due_date"] < "2026-12-14"}
    print(f"  students with overdue fees: {len(unpaid)}")
    c10 = {c["class_id"] for c in data["classes"] if c["grade"] == "10"}
    print(f"  teachers assigned to Class 10: {len({cs['teacher_id'] for cs in data['class_subjects'] if cs['class_id'] in c10})}")

    print(f"\n{'ALL CHECKS PASSED' if not failures else f'{len(failures)} CHECK(S) FAILED'}")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
