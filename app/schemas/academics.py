from datetime import date
from typing import Literal

from pydantic import Field

from app.schemas.common import Entity, InputModel

Day = Literal["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"]


class SchoolClass(Entity):
    class_id: str
    grade: int
    section: str
    stream: str
    class_teacher_id: str | None = None
    room_no: str
    capacity: int = 40
    academic_year: str

    @property
    def name(self) -> str:
        return f"Class {self.grade}{self.section}"


class ClassUpdate(InputModel):
    class_teacher_id: str | None = None
    room_no: str | None = None
    capacity: int | None = Field(default=None, ge=1, le=60)


class Subject(Entity):
    subject_id: str
    code: str
    name: str
    category: str


class ClassSubject(Entity):
    class_subject_id: str
    class_id: str
    subject_id: str
    teacher_id: str
    periods_per_week: int


class TimetableEntry(Entity):
    timetable_id: str
    class_id: str
    day_of_week: Day
    period_no: int
    start_time: str
    end_time: str
    subject_id: str
    teacher_id: str
    room_no: str


class Exam(Entity):
    exam_id: str
    name: str
    exam_type: str
    academic_year: str
    start_date: date
    end_date: date
    max_marks: int
    applicable_grades: str
    status: Literal["completed", "scheduled"]


class Result(Entity):
    result_id: str
    exam_id: str
    student_id: str
    class_id: str
    subject_id: str
    max_marks: int
    marks_obtained: int | None = None
    grade: str
    remarks: str | None = None


class ResultCreate(InputModel):
    exam_id: str
    student_id: str
    subject_id: str
    marks_obtained: int | None = Field(default=None, ge=0, description="Leave empty if the student was absent.")
    remarks: str | None = None


class ResultUpdate(InputModel):
    marks_obtained: int | None = Field(default=None, ge=0)
    absent: bool = Field(default=False, description="Mark the student absent for this paper.")
    remarks: str | None = None
