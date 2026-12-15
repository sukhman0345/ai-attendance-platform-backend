from datetime import date
from typing import Literal

from pydantic import Field

from app.schemas.common import Entity, InputModel

AttendanceStatus = Literal["present", "absent", "late", "excused"]


class AttendanceRecord(Entity):
    attendance_id: str
    student_id: str
    class_id: str
    date: date
    status: AttendanceStatus
    marked_by: str
    remarks: str | None = None


class AttendanceMark(InputModel):
    student_id: str
    status: AttendanceStatus
    remarks: str | None = None


class ClassAttendanceMark(InputModel):
    class_id: str
    date: date
    records: list[AttendanceMark] = Field(default_factory=list)
    default_status: AttendanceStatus | None = Field(
        default=None,
        description="Status for every active student in the class not listed in `records`, "
        "e.g. 'present' to mark everyone else present.",
    )


class AttendanceUpdate(InputModel):
    status: AttendanceStatus
    remarks: str | None = None


class AttendanceSummary(Entity):
    total_days: int
    present: int
    late: int
    absent: int
    excused: int
    attendance_pct: float


class MarkAttendanceResult(Entity):
    class_id: str
    date: date
    created: int
    updated: int
    summary: dict[str, int]
