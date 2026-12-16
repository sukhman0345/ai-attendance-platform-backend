"""Read models returned by services: joined, computed, ready for the API and
for the AI chatbot (which receives exactly these as tool results)."""

from datetime import date

from pydantic import BaseModel

from app.schemas.academics import Exam
from app.schemas.attendance import AttendanceRecord, AttendanceSummary
from app.schemas.fee import Fee, FeePlan, FeeStructure, Payment
from app.schemas.people import Parent, Student, Teacher


class ClassSummary(BaseModel):
    class_id: str
    name: str
    grade: int
    section: str
    stream: str
    room_no: str
    class_teacher_id: str | None
    class_teacher_name: str | None
    student_count: int
    capacity: int


class ClassSubjectView(BaseModel):
    class_subject_id: str
    subject_id: str
    subject_name: str
    teacher_id: str
    teacher_name: str
    periods_per_week: int


class ClassDetail(ClassSummary):
    subjects: list[ClassSubjectView]


class TeacherAssignment(BaseModel):
    teacher_id: str
    teacher_name: str
    class_id: str
    role: str  # "class teacher" | "subject teacher"
    subject_name: str | None = None
    phone: str
    email: str


class TeacherDetail(BaseModel):
    teacher: Teacher
    subject_name: str
    class_teacher_of: str | None
    teaches: list[TeacherAssignment]


class TimetableView(BaseModel):
    day_of_week: str
    period_no: int
    start_time: str
    end_time: str
    class_id: str
    subject_name: str
    teacher_id: str
    teacher_name: str
    room_no: str


class FeeOverview(BaseModel):
    total_due: int
    total_paid: int
    outstanding: int
    overdue_amount: int
    overdue_terms: list[str]


class StudentProfile(BaseModel):
    student: Student
    class_name: str
    class_teacher_name: str | None
    parent: Parent
    siblings: list[str]
    attendance: AttendanceSummary
    fees: FeeOverview
    latest_exam: str | None
    latest_exam_percentage: float | None


class StudentAttendance(BaseModel):
    student_id: str
    student_name: str
    class_id: str
    from_date: date | None
    to_date: date | None
    summary: AttendanceSummary
    records: list[AttendanceRecord]


class DayAttendanceRow(BaseModel):
    student_id: str
    student_name: str
    roll_no: int
    status: str | None
    remarks: str | None


class ClassDayAttendance(BaseModel):
    class_id: str
    date: date
    counts: dict[str, int]
    attendance_pct: float | None
    rows: list[DayAttendanceRow]


class StudentFees(BaseModel):
    student_id: str
    student_name: str
    class_id: str
    overview: FeeOverview
    fees: list[Fee]
    payments: list[Payment]


class FeeInstalment(BaseModel):
    term: str
    due_date: date
    amount: int


class FeePlanOption(BaseModel):
    plan: FeePlan
    label: str
    available: bool
    note: str | None = None
    instalments: list[FeeInstalment] = []
    total: int = 0


class FeeQuote(BaseModel):
    """What a student of this grade pays, from the configured fee structure."""

    grade: int
    academic_year: str
    configured: bool
    missing: list[str]  # fee types without an amount for this grade
    charges: list[FeeStructure]
    annual_total: int  # all four quarters
    billed_from: date  # instalments due before this date are not charged
    plans: list[FeePlanOption]
    payment_methods: list[str]


class PaymentRow(Payment):
    student_name: str
    class_id: str
    term: str
    fee_type: str


class PaymentReceipt(BaseModel):
    receipt_no: str
    amount: int
    payments: list[Payment]
    overview: FeeOverview


class PendingFeeItem(BaseModel):
    student_id: str
    student_name: str
    class_id: str
    parent_name: str
    parent_phone: str
    parent_email: str | None
    outstanding: int
    overdue_amount: int
    overdue_terms: list[str]


class SubjectMark(BaseModel):
    subject_id: str
    subject_name: str
    marks_obtained: int | None
    max_marks: int
    grade: str


class ExamPerformance(BaseModel):
    exam_id: str
    exam_name: str
    total_obtained: int
    total_max: int
    percentage: float
    grade: str
    subjects: list[SubjectMark]


class StudentResults(BaseModel):
    student_id: str
    student_name: str
    class_id: str
    exams: list[ExamPerformance]


class RankedStudent(BaseModel):
    rank: int
    student_id: str
    student_name: str
    class_id: str
    marks_obtained: int
    max_marks: int
    percentage: float
    grade: str


class TopStudents(BaseModel):
    exam: Exam
    scope: str
    subject_name: str | None
    students: list[RankedStudent]


class StudentAttendanceStat(BaseModel):
    student_id: str
    student_name: str
    class_id: str
    parent_name: str
    parent_phone: str
    attendance_pct: float
    days_attended: int
    days_absent: int
    total_days: int


class DecliningAttendance(BaseModel):
    student_id: str
    student_name: str
    class_id: str
    earlier_pct: float
    recent_pct: float
    drop: float


class FrequentAbsentee(BaseModel):
    student_id: str
    student_name: str
    class_id: str
    absences_in_window: int
    window_days: int
    longest_absence_streak: int
    currently_absent_streak: int


class ClassAttendanceStat(BaseModel):
    class_id: str
    class_name: str
    students: int
    attendance_pct: float
    below_threshold: int


class AtRiskStudent(BaseModel):
    student_id: str
    student_name: str
    class_id: str
    attendance_pct: float
    overdue_amount: int
    latest_exam_percentage: float | None
    reasons: list[str]


class SchoolSummary(BaseModel):
    as_of: date
    academic_year: str
    active_students: int
    inactive_students: int
    teachers: int
    classes: int
    parents: int
    overall_attendance_pct: float
    latest_attendance_date: date | None
    latest_day_attendance_pct: float | None
    students_below_attendance_threshold: int
    attendance_threshold: float
    students_with_overdue_fees: int
    total_overdue_amount: int
    upcoming_exams: list[str]


class StudentAdmitted(BaseModel):
    student: Student
    parent: Parent
    fees_created: list[str]


class StudentRemoved(BaseModel):
    student_id: str
    action: str
    removed: dict[str, int | str] | None = None


class DailyAttendance(BaseModel):
    date: date
    present: int
    late: int
    absent: int
    excused: int
    total: int
    attendance_pct: float


class TermCollection(BaseModel):
    term: str
    due_date: date
    total_due: int
    collected: int
    outstanding: int
    overdue: int
    collection_pct: float


class FeeCollection(BaseModel):
    academic_year: str
    total_due: int
    collected: int
    outstanding: int
    overdue: int
    collection_pct: float
    terms: list[TermCollection]


class FeeRow(Fee):
    student_name: str
    class_id: str


class SubjectAverage(BaseModel):
    subject_id: str
    subject_name: str
    average_pct: float
    pass_rate: float


class ExamSummary(BaseModel):
    exam: Exam
    scope: str
    students: int
    absent_papers: int
    average_pct: float
    pass_rate: float
    highest_pct: float
    lowest_pct: float
    grade_distribution: dict[str, int]
    subjects: list[SubjectAverage]
