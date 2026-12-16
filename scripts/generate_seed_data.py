"""Generate realistic, relationally consistent CSV test data for the school.

Usage (from the backend root, venv active):
    python scripts/generate_seed_data.py            # writes to data/csv
    python scripts/generate_seed_data.py --out DIR

The output is deterministic: the same SEED always produces the same files,
so the dataset can be regenerated at any time to undo test modifications.

All e-mail addresses use reserved example domains (RFC 2606) so that no real
person can ever be e-mailed while testing the parent-communication feature.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import random
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

from faker import Faker

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.passwords import hash_password  # noqa: E402

# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------
SEED = 2026
TODAY = date(2026, 12, 14)
ACADEMIC_YEAR = "2026-27"
NUM_STUDENTS = 1000
NUM_SCHOOL_DAYS = 60
LAST_ATTENDANCE_DAY = date(2026, 12, 11)
SCHOOL_CITIES = ["Pune", "Pimpri-Chinchwad"]
MAX_TEACHER_PERIODS = 28  # of 40 weekly periods

# Non-teaching days inside the attendance window (approximate)
HOLIDAYS = {
    date(2026, 10, 2),  # Gandhi Jayanti
    date(2026, 10, 20),  # Dussehra
    date(2026, 11, 9), date(2026, 11, 10), date(2026, 11, 11),  # Diwali break
}

GRADES = range(1, 13)
SECTIONS = ["A", "B", "C"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
PERIOD_TIMES = [
    ("08:00", "08:40"), ("08:40", "09:20"), ("09:20", "10:00"), ("10:00", "10:40"),
    # 10:40-11:00 break
    ("11:00", "11:40"), ("11:40", "12:20"), ("12:20", "13:00"), ("13:00", "13:40"),
]

SUBJECTS = [
    # subject_id, code, name, category
    ("SUB01", "ENG", "English", "Language"),
    ("SUB02", "HIN", "Hindi", "Language"),
    ("SUB03", "SAN", "Sanskrit", "Language"),
    ("SUB04", "MATH", "Mathematics", "Core"),
    ("SUB05", "EVS", "Environmental Studies", "Core"),
    ("SUB06", "SCI", "Science", "Core"),
    ("SUB07", "SST", "Social Science", "Core"),
    ("SUB08", "PHY", "Physics", "Science Stream"),
    ("SUB09", "CHEM", "Chemistry", "Science Stream"),
    ("SUB10", "BIO", "Biology", "Science Stream"),
    ("SUB11", "ACC", "Accountancy", "Commerce Stream"),
    ("SUB12", "BST", "Business Studies", "Commerce Stream"),
    ("SUB13", "ECO", "Economics", "Commerce Stream"),
    ("SUB14", "COMP", "Computer Science", "Skill"),
    ("SUB15", "ART", "Art & Craft", "Co-curricular"),
    ("SUB16", "PE", "Physical Education", "Co-curricular"),
]
SUBJECT_ID = {code: sid for sid, code, _, _ in SUBJECTS}
NOT_EXAMINED = {"PE", "ART"}

# Weekly periods per subject for each curriculum band (each sums to 40)
CURRICULUM = {
    "primary": {"ENG": 7, "HIN": 7, "MATH": 8, "EVS": 6, "COMP": 4, "ART": 4, "PE": 4},
    "middle": {"ENG": 6, "HIN": 5, "MATH": 7, "SCI": 7, "SST": 6, "SAN": 3, "COMP": 3, "PE": 3},
    "secondary": {"ENG": 6, "HIN": 5, "MATH": 8, "SCI": 8, "SST": 7, "COMP": 3, "PE": 3},
    "science": {"ENG": 5, "PHY": 7, "CHEM": 7, "BIO": 6, "MATH": 8, "COMP": 4, "PE": 3},
    "commerce": {"ENG": 6, "ACC": 9, "BST": 8, "ECO": 8, "MATH": 6, "PE": 3},
}

SPECIAL_ROOMS = {"COMP": "Computer Lab", "PE": "Playground", "ART": "Art Room"}

DEGREES = {  # (bachelor, master)
    "ENG": ("B.A.", "M.A."), "HIN": ("B.A.", "M.A."), "SAN": ("B.A.", "M.A."),
    "SST": ("B.A.", "M.A."), "ECO": ("B.A.", "M.A."),
    "MATH": ("B.Sc", "M.Sc"), "EVS": ("B.Sc", "M.Sc"), "SCI": ("B.Sc", "M.Sc"),
    "PHY": ("B.Sc", "M.Sc"), "CHEM": ("B.Sc", "M.Sc"), "BIO": ("B.Sc", "M.Sc"),
    "ACC": ("B.Com", "M.Com"), "BST": ("B.Com", "M.Com"),
    "COMP": ("BCA", "MCA"), "PE": ("B.P.Ed", "M.P.Ed"), "ART": ("BFA", "MFA"),
}

QUARTER_FEE_BY_BAND = {"primary": 9000, "middle": 11000, "secondary": 13500, "senior": 15500}
TRANSPORT_FEE = 4500
FEE_TERMS = [
    ("Q1", date(2026, 4, 10)),
    ("Q2", date(2026, 7, 10)),
    ("Q3", date(2026, 10, 10)),
    ("Q4", date(2027, 1, 10)),
]

EXAMS = [
    # exam_id, name, exam_type, start, end, max_marks, grades, status
    ("EXM01", "Unit Test 1", "unit_test", date(2026, 7, 13), date(2026, 7, 17), 25, "1-12", "completed"),
    ("EXM02", "Half-Yearly Examination", "term", date(2026, 9, 21), date(2026, 10, 1), 100, "1-12", "completed"),
    ("EXM03", "Unit Test 2", "unit_test", date(2026, 11, 16), date(2026, 11, 20), 25, "1-12", "completed"),
    ("EXM04", "Pre-Board Examination", "pre_board", date(2027, 1, 11), date(2027, 1, 22), 100, "10,12", "scheduled"),
    ("EXM05", "Annual Examination", "term", date(2027, 2, 22), date(2027, 3, 10), 100, "1-9,11", "scheduled"),
    ("EXM06", "CBSE Board Examination", "board", date(2027, 2, 15), date(2027, 4, 4), 100, "10,12", "scheduled"),
]

EXCUSE_REASONS = ["Medical leave", "Family function", "Fever", "Out of station", "Doctor appointment"]
OCCUPATIONS = [
    "Software Engineer", "Teacher", "Business Owner", "Doctor", "Accountant", "Bank Officer",
    "Government Employee", "Shopkeeper", "Engineer", "Homemaker", "Lawyer", "Nurse",
    "Sales Manager", "Driver", "Farmer", "Pharmacist", "Contractor", "Architect",
]
PAYMENT_MODES = ["UPI", "UPI", "UPI", "Net Banking", "Card", "Cash", "Cheque"]

rng = random.Random(SEED)
fake = Faker("en_IN")
Faker.seed(SEED)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def band(grade: int, section: str) -> str:
    if grade <= 5:
        return "primary"
    if grade <= 8:
        return "middle"
    if grade <= 10:
        return "secondary"
    return "commerce" if section == "C" else "science"


def fee_band(grade: int) -> str:
    if grade <= 5:
        return "primary"
    if grade <= 8:
        return "middle"
    return "secondary" if grade <= 10 else "senior"


def class_id(grade: int, section: str) -> str:
    return f"C{grade:02d}{section}"


def phone() -> str:
    return f"{rng.choice('6789')}{rng.randint(0, 999_999_999):09d}"


def slug(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalpha())


def random_date(start: date, end: date) -> date:
    return start + timedelta(days=rng.randint(0, (end - start).days))


def letter_grade(pct: float) -> str:
    for cutoff, g in [(91, "A1"), (81, "A2"), (71, "B1"), (61, "B2"), (51, "C1"), (41, "C2"), (33, "D")]:
        if pct >= cutoff:
            return g
    return "E"


def write_csv(out: Path, name: str, rows: list[dict], fields: list[str]) -> None:
    with open(out / f"{name}.csv", "w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    print(f"  {name + '.csv':<20} {len(rows):>6} rows")


# ---------------------------------------------------------------------------
# Generators
# ---------------------------------------------------------------------------
def build_classes() -> list[dict]:
    classes = []
    for g in GRADES:
        for s_idx, s in enumerate(SECTIONS):
            stream = "General" if g <= 10 else ("Commerce" if s == "C" else "Science")
            room = f"{(g - 1) // 4 + 1}{((g - 1) % 4) * 3 + s_idx + 1:02d}"
            classes.append({
                "class_id": class_id(g, s), "grade": g, "section": s, "stream": stream,
                "class_teacher_id": "", "room_no": room, "capacity": 40,
                "academic_year": ACADEMIC_YEAR,
            })
    return classes


def build_class_subjects_and_teachers(classes: list[dict]):
    """Assign subject teachers by weekly period load, then create teacher rows."""
    combos_by_subject: dict[str, list[tuple[dict, int]]] = defaultdict(list)
    for c in classes:
        for code, periods in CURRICULUM[band(c["grade"], c["section"])].items():
            combos_by_subject[code].append((c, periods))

    teachers, class_subjects = [], []
    used_emails: set[str] = set()
    t_seq = cs_seq = 0
    for code in [s[1] for s in SUBJECTS]:
        combos = sorted(combos_by_subject.get(code, []), key=lambda x: x[0]["class_id"])
        if not combos:
            continue
        total = sum(p for _, p in combos)
        # Split the grade-ordered classes into contiguous, balanced blocks, so
        # each teacher covers a narrow range of grades. Add a teacher if any
        # block would exceed the weekly limit.
        n_teachers = math.ceil(total / MAX_TEACHER_PERIODS)
        while True:
            blocks, cum = [], 0
            for _, periods in combos:
                blocks.append(min(n_teachers - 1, int((cum + periods / 2) / total * n_teachers)))
                cum += periods
            loads = Counter()
            for b, (_, periods) in zip(blocks, combos):
                loads[b] += periods
            if max(loads.values()) <= MAX_TEACHER_PERIODS:
                break
            n_teachers += 1
        ids = [f"T{t_seq + i + 1:03d}" for i in range(n_teachers)]
        t_seq += n_teachers
        load = dict.fromkeys(ids, 0)
        grades_taught: dict[str, list[int]] = defaultdict(list)

        for b, (c, periods) in zip(blocks, combos):
            tid = ids[b]
            load[tid] += periods
            grades_taught[tid].append(c["grade"])
            cs_seq += 1
            class_subjects.append({
                "class_subject_id": f"CS{cs_seq:03d}", "class_id": c["class_id"],
                "subject_id": SUBJECT_ID[code], "teacher_id": tid, "periods_per_week": periods,
            })

        for tid in ids:
            top = max(grades_taught[tid])
            designation = "PGT" if top >= 11 else ("TGT" if top >= 6 else "PRT")
            gender = rng.choices(["Female", "Male"], weights=[65, 35])[0]
            first = fake.first_name_female() if gender == "Female" else fake.first_name_male()
            last = fake.last_name()
            email = f"{slug(first)}.{slug(last)}@staff.example.org"
            n = 2
            while email in used_emails:
                email = f"{slug(first)}.{slug(last)}{n}@staff.example.org"
                n += 1
            used_emails.add(email)
            bachelor, master = DEGREES[code]
            qualification = (f"{master}, B.Ed" if designation == "PGT"
                             else f"{bachelor}, B.Ed" if designation == "TGT"
                             else rng.choice([f"{bachelor}, D.El.Ed", f"{bachelor}, B.Ed"]))
            teachers.append({
                "teacher_id": tid, "first_name": first, "last_name": last, "gender": gender,
                "date_of_birth": random_date(date(1970, 1, 1), date(1998, 12, 31)).isoformat(),
                "email": email, "phone": phone(), "subject_id": SUBJECT_ID[code],
                "designation": designation, "qualification": qualification,
                "date_of_joining": random_date(date(2008, 4, 1), date(2025, 7, 1)).isoformat(),
                "weekly_periods": load[tid], "status": "active",
            })

    # Each class gets a unique class teacher who also teaches that class.
    teaches = defaultdict(list)
    for cs in class_subjects:
        teaches[cs["class_id"]].append(cs["teacher_id"])
    assigned: set[str] = set()
    for c in sorted(classes, key=lambda x: -x["grade"]):  # senior classes are most constrained
        options = [t for t in teaches[c["class_id"]] if t not in assigned]
        tid = rng.choice(options or [t["teacher_id"] for t in teachers if t["teacher_id"] not in assigned])
        c["class_teacher_id"] = tid
        assigned.add(tid)
    return teachers, class_subjects


def build_timetable(classes: list[dict], class_subjects: list[dict]) -> list[dict]:
    """Clash-free weekly timetable via bipartite edge colouring.

    Every weekly period is an edge (class -- teacher); each of the 40 slots is a
    colour. Kempe-chain swaps make a proper colouring always possible because no
    class or teacher has more than 40 periods (Konig's theorem). Colour choice
    prefers days on which the class does not already have that subject, so a
    subject is spread across the week.
    """
    n_slots = len(DAYS) * len(PERIOD_TIMES)
    best_rows, best_score = None, None
    for _ in range(25):  # keep the run with the fewest "3+ of a subject in one day"
        edges = []
        for cs in class_subjects:
            edges += [(cs["class_id"], cs["teacher_id"], cs["subject_id"])] * cs["periods_per_week"]
        rng.shuffle(edges)
        at: dict[tuple, list] = defaultdict(lambda: [None] * n_slots)  # vertex -> slot -> edge idx
        colour = [None] * len(edges)
        per_day = defaultdict(int)  # (class, subject, day) -> count

        def flip(vertex, a, b):
            """Swap colours a/b along the alternating path starting at vertex."""
            path, v, want = [], vertex, a
            while (e := at[v][want]) is not None:
                path.append(e)
                cu, tu = ("C", edges[e][0]), ("T", edges[e][1])
                v = cu if v == tu else tu
                want = b if want == a else a
            for e in path:
                for vv in (("C", edges[e][0]), ("T", edges[e][1])):
                    at[vv][colour[e]] = None
            for e in path:
                colour[e] = b if colour[e] == a else a
            for e in path:
                for vv in (("C", edges[e][0]), ("T", edges[e][1])):
                    at[vv][colour[e]] = e

        for i, (cid, tid, sid) in enumerate(edges):
            cv, tv = ("C", cid), ("T", tid)
            free_c = [k for k in range(n_slots) if at[cv][k] is None]
            free_t = {k for k in range(n_slots) if at[tv][k] is None}
            both = [k for k in free_c if k in free_t]
            pool = both or free_c
            a = min(pool, key=lambda k: (per_day[(cid, sid, k // len(PERIOD_TIMES))], rng.random()))
            if a not in free_t:
                b = next(k for k in free_c if k in free_t) if both else rng.choice(sorted(free_t))
                flip(tv, a, b)  # a becomes free at the teacher; path never reaches the class
                per_day.clear()
                for j, c in enumerate(colour):
                    if c is not None:
                        per_day[(edges[j][0], edges[j][2], c // len(PERIOD_TIMES))] += 1
            colour[i] = a
            at[cv][a] = at[tv][a] = i
            per_day[(cid, sid, a // len(PERIOD_TIMES))] += 1

        score = sum(max(0, n - 2) for n in per_day.values())
        if best_score is None or score < best_score:
            best_score, best = score, (edges, colour[:])
        if score == 0:
            break

    # Repair: swap two periods of the same class (teachers stay clash-free)
    edges, colour = best
    npd = len(PERIOD_TIMES)
    for _ in range(50):
        busy = {(edges[i][1], colour[i]) for i in range(len(edges))}
        cnt = defaultdict(int)
        for i, (cid, _, sid) in enumerate(edges):
            cnt[(cid, sid, colour[i] // npd)] += 1
        bad = [i for i, (cid, _, sid) in enumerate(edges) if cnt[(cid, sid, colour[i] // npd)] > 2]
        if not bad:
            break
        for i in bad:
            cid, tid, sid = edges[i]
            if cnt[(cid, sid, colour[i] // npd)] <= 2:
                continue
            for j, (cj, tj, sj) in enumerate(edges):
                if cj != cid or sj == sid:
                    continue
                di, dj = colour[i] // npd, colour[j] // npd
                if (cnt[(cid, sid, dj)] >= 2 or cnt[(cid, sj, di)] >= 2
                        or (tid, colour[j]) in busy or (tj, colour[i]) in busy):
                    continue
                busy -= {(tid, colour[i]), (tj, colour[j])}
                colour[i], colour[j] = colour[j], colour[i]
                busy |= {(tid, colour[i]), (tj, colour[j])}
                cnt[(cid, sid, di)] -= 1; cnt[(cid, sid, dj)] += 1
                cnt[(cid, sj, dj)] -= 1; cnt[(cid, sj, di)] += 1
                break
    cnt = defaultdict(int)
    for i, (cid, _, sid) in enumerate(edges):
        cnt[(cid, sid, colour[i] // npd)] += 1
    print(f"  timetable: {sum(max(0, n - 2) for n in cnt.values())} cases of a subject 3+ times in one day")
    best_rows = [(edges[i][0], colour[i], edges[i][2], edges[i][1]) for i in range(len(edges))]

    code_of = {sid: code for sid, code, _, _ in SUBJECTS}
    room_of = {c["class_id"]: c["room_no"] for c in classes}
    best_rows.sort(key=lambda x: (x[0], x[1]))
    rows = []
    for i, (cid, slot, sid, tid) in enumerate(best_rows, 1):
        day, period = DAYS[slot // len(PERIOD_TIMES)], slot % len(PERIOD_TIMES) + 1
        start, end = PERIOD_TIMES[period - 1]
        rows.append({
            "timetable_id": f"TT{i:04d}", "class_id": cid, "day_of_week": day, "period_no": period,
            "start_time": start, "end_time": end, "subject_id": sid, "teacher_id": tid,
            "room_no": SPECIAL_ROOMS.get(code_of[sid], room_of[cid]),
        })
    return rows


def build_students_and_parents(classes: list[dict]):
    # Seats: spread NUM_STUDENTS across classes (27-28 each)
    seats = {c["class_id"]: NUM_STUDENTS // len(classes) for c in classes}
    for c in rng.sample(classes, NUM_STUDENTS % len(classes)):
        seats[c["class_id"]] += 1
    grade_of = {c["class_id"]: c["grade"] for c in classes}

    # Families: mostly one child, some siblings in different grades
    families: list[list[str]] = []
    left = NUM_STUDENTS
    sizes = []
    while left > 0:
        k = min(left, rng.choices([1, 2, 3], weights=[83, 15, 2])[0])
        sizes.append(k)
        left -= k
    for k in sorted(sizes, reverse=True):  # place siblings first while seats are plentiful
        chosen: list[str] = []
        for _ in range(k):
            open_classes = [cid for cid, n in seats.items() if n > 0
                            and grade_of[cid] not in {grade_of[x] for x in chosen}]
            cid = rng.choice(open_classes)
            seats[cid] -= 1
            chosen.append(cid)
        families.append(chosen)
    rng.shuffle(families)

    parents, students = [], []
    used_emails: set[str] = set()
    s_seq = 0
    for p_idx, kids in enumerate(families, 1):
        pid = f"P{p_idx:04d}"
        surname = fake.last_name()
        relation = rng.choices(["Father", "Mother", "Guardian"], weights=[55, 40, 5])[0]
        p_gender = "Male" if relation == "Father" else "Female" if relation == "Mother" else rng.choice(["Male", "Female"])
        p_first = fake.first_name_male() if p_gender == "Male" else fake.first_name_female()
        email = f"{slug(p_first)}.{slug(surname)}@example.com"
        n = 2
        while email in used_emails:
            email = f"{slug(p_first)}.{slug(surname)}{n}@example.com"
            n += 1
        used_emails.add(email)
        city = rng.choices(SCHOOL_CITIES, weights=[75, 25])[0]
        address = f"{fake.street_address().replace(chr(10), ', ')}, {city} {411000 + rng.randint(1, 62)}"
        parents.append({
            "parent_id": pid, "first_name": p_first, "last_name": surname, "gender": p_gender,
            "relation": relation, "email": email, "phone": phone(),
            "alternate_phone": phone() if rng.random() < 0.6 else "",
            "occupation": "Homemaker" if (p_gender == "Female" and rng.random() < 0.25) else rng.choice(OCCUPATIONS),
            "address": address, "city": city, "preferred_language": rng.choices(["English", "Hindi", "Marathi"], weights=[60, 25, 15])[0],
        })
        for cid in kids:
            s_seq += 1
            g = grade_of[cid]
            gender = rng.choices(["Male", "Female"], weights=[52, 48])[0]
            first = fake.first_name_male() if gender == "Male" else fake.first_name_female()
            birth_year = 2026 - (g + 5) - (1 if rng.random() < 0.7 else 0)
            dob = random_date(date(birth_year, 4, 1), date(birth_year + 1, 3, 31))
            joined_grade = 1 if rng.random() < 0.6 else rng.randint(1, g)
            admitted = random_date(date(2026 - (g - joined_grade), 3, 20), date(2026 - (g - joined_grade), 4, 10))
            students.append({
                "student_id": f"S{s_seq:04d}",
                "admission_no": f"ADM{admitted.year}{s_seq:04d}",
                "first_name": first, "last_name": surname, "gender": gender,
                "date_of_birth": dob.isoformat(), "class_id": cid, "roll_no": 0,
                "parent_id": pid,
                "email": f"{slug(first)}.{s_seq:04d}@students.example.org" if g >= 6 else "",
                "phone": phone() if g >= 9 and rng.random() < 0.7 else "",
                "address": address, "admission_date": admitted.isoformat(),
                "uses_transport": rng.random() < 0.32, "status": "active",
            })

    # Roll numbers alphabetically within each class
    by_class = defaultdict(list)
    for s in students:
        by_class[s["class_id"]].append(s)
    for members in by_class.values():
        for roll, s in enumerate(sorted(members, key=lambda x: (x["first_name"], x["last_name"])), 1):
            s["roll_no"] = roll
    students.sort(key=lambda s: s["student_id"])
    return students, parents


def school_days() -> list[date]:
    days, d = [], LAST_ATTENDANCE_DAY
    while len(days) < NUM_SCHOOL_DAYS:
        if d.weekday() < 5 and d not in HOLIDAYS:
            days.append(d)
        d -= timedelta(days=1)
    return sorted(days)


def assign_profiles(students: list[dict]) -> dict[str, str]:
    """Attendance behaviour per student, so analytics have real patterns to find."""
    profiles = {}
    for s in students:
        profiles[s["student_id"]] = rng.choices(
            ["regular", "moderate", "chronic", "declining"], weights=[80, 10, 6, 4])[0]
    return profiles


def build_attendance(students, classes, profiles) -> list[dict]:
    days = school_days()
    class_teacher = {c["class_id"]: c["class_teacher_id"] for c in classes}
    rows, seq = [], 0
    for s in students:
        profile = profiles[s["student_id"]]
        base = {"regular": rng.uniform(0.88, 0.99), "moderate": rng.uniform(0.77, 0.86),
                "chronic": rng.uniform(0.50, 0.72), "declining": rng.uniform(0.92, 0.98)}[profile]
        for i, d in enumerate(days):
            rate = base
            if profile == "declining" and i >= len(days) // 3:  # drops steadily in the last 2/3
                rate = base - (i - len(days) // 3) / (len(days) * 2 / 3) * rng.uniform(0.45, 0.6)
            remarks = ""
            if rng.random() < rate:
                status = "late" if rng.random() < 0.04 else "present"
                if status == "late":
                    remarks = rng.choice(["Traffic", "Bus delayed", "Overslept", ""])
            else:
                status = "excused" if rng.random() < 0.2 else "absent"
                if status == "excused":
                    remarks = rng.choice(EXCUSE_REASONS)
            seq += 1
            rows.append({
                "attendance_id": f"A{seq:06d}", "student_id": s["student_id"],
                "class_id": s["class_id"], "date": d.isoformat(), "status": status,
                "marked_by": class_teacher[s["class_id"]], "remarks": remarks,
            })
    return rows


def build_fees(students, classes, profiles) -> list[dict]:
    grade_of = {c["class_id"]: c["grade"] for c in classes}
    rows, seq = [], 0
    for s in students:
        risky = profiles[s["student_id"]] in ("chronic", "declining")
        items = [("Tuition", QUARTER_FEE_BY_BAND[fee_band(grade_of[s["class_id"]])])]
        if s["uses_transport"]:
            items.append(("Transport", TRANSPORT_FEE))
        for term, due in FEE_TERMS:
            # Probability the instalment is fully paid by TODAY
            p_paid = {"Q1": 0.98, "Q2": 0.94, "Q3": 0.84, "Q4": 0.18}[term] - (0.2 if risky and term in ("Q2", "Q3") else 0)
            outcome = rng.random()
            for fee_type, amount in items:
                if outcome < p_paid:
                    status, paid = "paid", amount
                elif term != "Q4" and outcome < p_paid + 0.05:
                    status, paid = "partial", rng.choice([amount // 4, amount // 2]) // 100 * 100
                else:
                    status, paid = "pending", 0
                paid_date = ""
                if paid:
                    paid_date = min(random_date(due - timedelta(days=20), due + timedelta(days=12)), TODAY).isoformat()
                seq += 1
                rows.append({
                    "fee_id": f"F{seq:05d}", "student_id": s["student_id"], "academic_year": ACADEMIC_YEAR,
                    "term": term, "fee_type": fee_type, "amount_due": amount, "amount_paid": paid,
                    "due_date": due.isoformat(), "paid_date": paid_date, "status": status,
                    "payment_mode": rng.choice(PAYMENT_MODES) if paid else "",
                    "receipt_no": f"RCPT{seq:06d}" if paid else "",
                })
    return rows


def build_fee_structures() -> list[dict]:
    """The configured amounts. No monthly amount: this school bills quarterly until an admin sets one."""
    rows = []
    for grade in range(1, 13):
        for fee_type, amount in (("Tuition", QUARTER_FEE_BY_BAND[fee_band(grade)]), ("Transport", TRANSPORT_FEE)):
            rows.append({"structure_id": f"FS{len(rows) + 1:03d}", "academic_year": ACADEMIC_YEAR, "grade": grade,
                         "fee_type": fee_type, "quarterly_amount": amount, "monthly_amount": ""})
    return rows


def build_payments(fees: list[dict]) -> list[dict]:
    """One payment per instalment that has money against it, oldest first."""
    paid = sorted((f for f in fees if int(f["amount_paid"])), key=lambda f: (f["paid_date"], f["fee_id"]))
    return [{"payment_id": f"PAY{i:06d}", "receipt_no": f["receipt_no"], "student_id": f["student_id"],
             "fee_id": f["fee_id"], "amount": f["amount_paid"], "payment_mode": f["payment_mode"],
             "paid_date": f["paid_date"], "plan": "quarterly", "recorded_by": "system", "source": "system",
             "created_at": f"{f['paid_date']}T00:00:00+00:00"} for i, f in enumerate(paid, start=1)]


def build_results(students, class_subjects, profiles) -> list[dict]:
    code_of = {sid: code for sid, code, _, _ in SUBJECTS}
    subjects_of = defaultdict(list)
    for cs in class_subjects:
        if code_of[cs["subject_id"]] not in NOT_EXAMINED:
            subjects_of[cs["class_id"]].append(cs["subject_id"])
    rows, seq = [], 0
    for s in students:
        ability = rng.gauss(68, 12) - (7 if profiles[s["student_id"]] == "chronic" else 0)
        strength = {sid: rng.gauss(0, 8) for sid in subjects_of[s["class_id"]]}
        for exam_id, *_rest in [e for e in EXAMS if e[7] == "completed"]:
            max_marks = next(e[5] for e in EXAMS if e[0] == exam_id)
            drift = -6 if (profiles[s["student_id"]] == "declining" and exam_id == "EXM03") else 0
            for sid in subjects_of[s["class_id"]]:
                seq += 1
                row = {"result_id": f"R{seq:06d}", "exam_id": exam_id, "student_id": s["student_id"],
                       "class_id": s["class_id"], "subject_id": sid, "max_marks": max_marks}
                if rng.random() < 0.006:
                    row.update(marks_obtained="", grade="AB", remarks="Absent")
                else:
                    pct = max(12.0, min(100.0, ability + strength[sid] + drift + rng.gauss(0, 6)))
                    marks = round(pct * max_marks / 100)
                    row.update(marks_obtained=marks, grade=letter_grade(marks / max_marks * 100), remarks="")
                rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Demo sign-in password for every seeded account. For development and testing only:
# change it (Settings -> Users, or scripts/manage_users.py) before anyone else can reach the app.
DEMO_PASSWORD = os.environ.get("SEED_DEMO_PASSWORD", "School@2026")


def build_users(teachers: list[dict]) -> list[dict]:
    """Two admin accounts plus one account per active teacher (username = email name).
    Salts come from the seeded RNG, so the hashes are the same on every run."""
    rng = random.Random(SEED + 99)
    created = "2026-06-01T09:00:00+00:00"
    accounts = [("admin", "School Administrator", "admin@school.example.org", "admin", ""),
                ("principal", "Sunita Deshmukh", "principal@school.example.org", "admin", "")]
    accounts += [(t["email"].split("@")[0], f"{t['first_name']} {t['last_name']}", t["email"], "teacher",
                  t["teacher_id"]) for t in teachers if t["status"] == "active"]
    return [{"user_id": f"U{i:03d}", "username": username, "full_name": name, "email": email, "role": role,
             "teacher_id": teacher_id, "password_hash": hash_password(DEMO_PASSWORD, salt=rng.randbytes(16)),
             "status": "active", "created_at": created, "last_login_at": ""}
            for i, (username, name, email, role, teacher_id) in enumerate(accounts, start=1)]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", default=str(Path(__file__).resolve().parent.parent / "data" / "csv"))
    out = Path(parser.parse_args().out)
    out.mkdir(parents=True, exist_ok=True)

    classes = build_classes()
    teachers, class_subjects = build_class_subjects_and_teachers(classes)
    timetable = build_timetable(classes, class_subjects)
    students, parents = build_students_and_parents(classes)
    profiles = assign_profiles(students)
    attendance = build_attendance(students, classes, profiles)
    fees = build_fees(students, classes, profiles)
    results = build_results(students, class_subjects, profiles)

    print(f"Writing CSV files to {out}")
    write_csv(out, "subjects", [dict(zip(["subject_id", "code", "name", "category"], s)) for s in SUBJECTS],
              ["subject_id", "code", "name", "category"])
    write_csv(out, "teachers", teachers, list(teachers[0]))
    write_csv(out, "classes", classes, list(classes[0]))
    write_csv(out, "class_subjects", class_subjects, list(class_subjects[0]))
    write_csv(out, "timetables", timetable, list(timetable[0]))
    write_csv(out, "parents", parents, list(parents[0]))
    write_csv(out, "students", students, list(students[0]))
    write_csv(out, "attendance", attendance, list(attendance[0]))
    write_csv(out, "fees", fees, list(fees[0]))
    write_csv(out, "fee_structures", structures := build_fee_structures(), list(structures[0]))
    write_csv(out, "payments", payments := build_payments(fees), list(payments[0]))
    write_csv(out, "feedback", [], ["feedback_id", "created_at", "category", "title", "description", "page", "status",
                                    "submitted_by", "submitter_name", "submitter_role", "updated_at", "updated_by"])
    exam_fields = ["exam_id", "name", "exam_type", "start_date", "end_date", "max_marks", "applicable_grades", "status"]
    write_csv(out, "exams", [dict(zip(exam_fields, [*e[:3], e[3].isoformat(), e[4].isoformat(), *e[5:]]))
                             | {"academic_year": ACADEMIC_YEAR} for e in EXAMS],
              ["exam_id", "name", "exam_type", "academic_year", *exam_fields[3:]])
    write_csv(out, "results", results, list(results[0]))
    write_csv(out, "audit_log", [], ["log_id", "timestamp", "actor", "actor_role", "source",
                                    "entity", "entity_id", "action", "changes"])
    write_csv(out, "email_notifications", [], ["notification_id", "created_at", "kind", "category", "student_id",
                                              "parent_id", "recipient", "subject", "body", "status", "message_id",
                                              "error", "sent_by", "source"])
    write_csv(out, "warning_skips", [], ["skip_id", "student_id", "created_at", "skipped_until", "reason",
                                         "skipped_by", "source"])
    write_csv(out, "users", build_users(teachers), ["user_id", "username", "full_name", "email", "role", "teacher_id",
                                                    "password_hash", "status", "created_at", "last_login_at"])


if __name__ == "__main__":
    main()
