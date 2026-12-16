"""School business rules in one place (thresholds, fee calendar, grading).

Fee amounts are not here: they are configured per grade in the fee_structures table."""

from collections.abc import Iterable
from datetime import date

from app.core.config import settings

ACADEMIC_YEAR = "2026-27"
LOW_ATTENDANCE_THRESHOLD = 75.0
PASS_PERCENTAGE = 33.0
SCHOOL_DAYS = {0, 1, 2, 3, 4}  # Monday-Friday

FEE_TERMS = [  # quarterly instalments and their due dates
    ("Q1", date(2026, 4, 10)),
    ("Q2", date(2026, 7, 10)),
    ("Q3", date(2026, 10, 10)),
    ("Q4", date(2027, 1, 10)),
]


def today() -> date:
    return settings.reference_date or date.today()


def months_of(quarter: str) -> list[tuple[str, date]]:
    """The three monthly instalments of a quarter, due on the same day of the month as the quarter."""
    due = dict(FEE_TERMS)[quarter]
    months = [due.replace(month=due.month + i) for i in range(3)]
    return [(f"{d:%b}", d) for d in months]


def quarter_of(due_date: date) -> str:
    """The quarter an instalment belongs to, whether it is billed quarterly or monthly."""
    return max((t for t in FEE_TERMS if t[1] <= due_date), key=lambda t: t[1], default=FEE_TERMS[0])[0]


def fee_calendar(plan: str) -> list[tuple[str, date]]:
    """(term, due date) of every instalment of the year. A full-year payment covers the quarterly ones."""
    if plan == "monthly":
        return [month for quarter, _ in FEE_TERMS for month in months_of(quarter)]
    return FEE_TERMS


def payment_modes() -> list[str]:
    return [m.strip() for m in settings.payment_modes.split(",") if m.strip()]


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
