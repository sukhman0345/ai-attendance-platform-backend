"""School business rules in one place (thresholds, fee structure, grading)."""

from collections.abc import Iterable
from datetime import date

from app.core.config import settings

ACADEMIC_YEAR = "2026-27"
LOW_ATTENDANCE_THRESHOLD = 75.0
PASS_PERCENTAGE = 33.0
SCHOOL_DAYS = {0, 1, 2, 3, 4}  # Monday-Friday

QUARTER_TUITION = {"primary": 9000, "middle": 11000, "secondary": 13500, "senior": 15500}
QUARTER_TRANSPORT = 4500
FEE_TERMS = [
    ("Q1", date(2026, 4, 10)),
    ("Q2", date(2026, 7, 10)),
    ("Q3", date(2026, 10, 10)),
    ("Q4", date(2027, 1, 10)),
]


def today() -> date:
    return settings.reference_date or date.today()


def fee_band(grade: int) -> str:
    if grade <= 5:
        return "primary"
    if grade <= 8:
        return "middle"
    return "secondary" if grade <= 10 else "senior"


def attendance_pct(present: int, late: int, total: int) -> float:
    """Present and late count as attended; absent and excused do not."""
    return round((present + late) / total * 100, 1) if total else 0.0


def letter_grade(percentage: float) -> str:
    for cutoff, grade in [(91, "A1"), (81, "A2"), (71, "B1"), (61, "B2"), (51, "C1"), (41, "C2"), (33, "D")]:
        if percentage >= cutoff:
            return grade
    return "E"


def grades_in(spec: str) -> set[int]:
    """Parse '1-9,11' style grade lists from exams.applicable_grades."""
    out: set[int] = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            lo, hi = part.split("-")
            out.update(range(int(lo), int(hi) + 1))
        elif part:
            out.add(int(part))
    return out


def ids(items: Iterable, attr: str) -> set[str]:
    return {getattr(i, attr) for i in items}
