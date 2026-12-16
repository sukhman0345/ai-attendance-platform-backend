"""PostgreSQL schema (SQLAlchemy 2.x). One table per entity in app/schemas, same
column names and the same human-readable IDs (S0001, C10A, …) as the CSV files,
so data moves between the two storage backends unchanged.

Changing this file? Create a migration:  alembic revision --autogenerate -m "..."
"""

from datetime import date, datetime

from sqlalchemy import (
    Boolean, CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, MetaData, String, Text, UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Stable constraint names, so Alembic migrations are predictable.
NAMING = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING)


def _one_of(column: str, values: tuple[str, ...]) -> CheckConstraint:
    allowed = ", ".join(f"'{v}'" for v in values)
    return CheckConstraint(f"{column} IN ({allowed})", name=f"{column}_valid")


GENDERS = ("Male", "Female", "Other")
ACTIVE = ("active", "inactive")


class Subject(Base):
    __tablename__ = "subjects"
    subject_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    code: Mapped[str] = mapped_column(String(10), unique=True)
    name: Mapped[str] = mapped_column(String(60))
    category: Mapped[str] = mapped_column(String(30))


class Teacher(Base):
    __tablename__ = "teachers"
    __table_args__ = (_one_of("gender", GENDERS), _one_of("designation", ("PRT", "TGT", "PGT")),
                      _one_of("status", ACTIVE))
    teacher_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    first_name: Mapped[str] = mapped_column(String(60))
    last_name: Mapped[str] = mapped_column(String(60))
    gender: Mapped[str] = mapped_column(String(10))
    date_of_birth: Mapped[date] = mapped_column(Date)
    email: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20))
    subject_id: Mapped[str] = mapped_column(ForeignKey("subjects.subject_id"), index=True)
    designation: Mapped[str] = mapped_column(String(5))
    qualification: Mapped[str] = mapped_column(String(80))
    date_of_joining: Mapped[date] = mapped_column(Date)
    weekly_periods: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(10), default="active")


class SchoolClass(Base):
    __tablename__ = "classes"
    __table_args__ = (UniqueConstraint("grade", "section", "academic_year"),
                      CheckConstraint("grade BETWEEN 1 AND 12", name="grade_range"))
    class_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    grade: Mapped[int] = mapped_column(Integer)
    section: Mapped[str] = mapped_column(String(2))
    stream: Mapped[str] = mapped_column(String(20))
    class_teacher_id: Mapped[str | None] = mapped_column(ForeignKey("teachers.teacher_id"), index=True)
    room_no: Mapped[str] = mapped_column(String(20))
    capacity: Mapped[int] = mapped_column(Integer, default=40)
    academic_year: Mapped[str] = mapped_column(String(9))


class ClassSubject(Base):
    __tablename__ = "class_subjects"
    __table_args__ = (UniqueConstraint("class_id", "subject_id"),)
    class_subject_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    class_id: Mapped[str] = mapped_column(ForeignKey("classes.class_id"), index=True)
    subject_id: Mapped[str] = mapped_column(ForeignKey("subjects.subject_id"))
    teacher_id: Mapped[str] = mapped_column(ForeignKey("teachers.teacher_id"), index=True)
    periods_per_week: Mapped[int] = mapped_column(Integer)


class TimetableEntry(Base):
    __tablename__ = "timetables"
    __table_args__ = (UniqueConstraint("class_id", "day_of_week", "period_no"),
                      _one_of("day_of_week", ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")),
                      Index("ix_timetables_teacher_slot", "teacher_id", "day_of_week", "period_no"))
    timetable_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    class_id: Mapped[str] = mapped_column(ForeignKey("classes.class_id"))
    day_of_week: Mapped[str] = mapped_column(String(10))
    period_no: Mapped[int] = mapped_column(Integer)
    start_time: Mapped[str] = mapped_column(String(5))
    end_time: Mapped[str] = mapped_column(String(5))
    subject_id: Mapped[str] = mapped_column(ForeignKey("subjects.subject_id"))
    teacher_id: Mapped[str] = mapped_column(ForeignKey("teachers.teacher_id"))
    room_no: Mapped[str] = mapped_column(String(20))


class Parent(Base):
    __tablename__ = "parents"
    __table_args__ = (_one_of("gender", GENDERS), _one_of("relation", ("Father", "Mother", "Guardian")))
    parent_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    first_name: Mapped[str] = mapped_column(String(60))
    last_name: Mapped[str] = mapped_column(String(60))
    gender: Mapped[str] = mapped_column(String(10))
    relation: Mapped[str] = mapped_column(String(10))
    email: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str] = mapped_column(String(20))
    alternate_phone: Mapped[str | None] = mapped_column(String(20))
    occupation: Mapped[str | None] = mapped_column(String(80))
    address: Mapped[str] = mapped_column(String(200))
    city: Mapped[str] = mapped_column(String(60))
    preferred_language: Mapped[str] = mapped_column(String(30), default="English")


class Student(Base):
    __tablename__ = "students"
    __table_args__ = (_one_of("gender", GENDERS), _one_of("status", ACTIVE))
    student_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    admission_no: Mapped[str] = mapped_column(String(20), unique=True)
    first_name: Mapped[str] = mapped_column(String(60))
    last_name: Mapped[str] = mapped_column(String(60))
    gender: Mapped[str] = mapped_column(String(10))
    date_of_birth: Mapped[date] = mapped_column(Date)
    class_id: Mapped[str] = mapped_column(ForeignKey("classes.class_id"), index=True)
    roll_no: Mapped[int] = mapped_column(Integer)
    parent_id: Mapped[str] = mapped_column(ForeignKey("parents.parent_id"), index=True)
    email: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20))
    address: Mapped[str] = mapped_column(String(200))
    admission_date: Mapped[date] = mapped_column(Date)
    uses_transport: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10), default="active", index=True)


class AttendanceRecord(Base):
    __tablename__ = "attendance"
    __table_args__ = (UniqueConstraint("student_id", "date"), Index("ix_attendance_class_date", "class_id", "date"),
                      _one_of("status", ("present", "absent", "late", "excused")))
    attendance_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    student_id: Mapped[str] = mapped_column(ForeignKey("students.student_id"))
    class_id: Mapped[str] = mapped_column(ForeignKey("classes.class_id"))
    date: Mapped[date] = mapped_column(Date, index=True)
    status: Mapped[str] = mapped_column(String(10))
    marked_by: Mapped[str] = mapped_column(ForeignKey("teachers.teacher_id"))
    remarks: Mapped[str | None] = mapped_column(String(200))


class Fee(Base):
    __tablename__ = "fees"
    __table_args__ = (_one_of("status", ("paid", "partial", "pending")),
                      CheckConstraint("amount_paid >= 0 AND amount_paid <= amount_due", name="amount_paid_range"))
    fee_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    student_id: Mapped[str] = mapped_column(ForeignKey("students.student_id"), index=True)
    academic_year: Mapped[str] = mapped_column(String(9))
    term: Mapped[str] = mapped_column(String(4))
    fee_type: Mapped[str] = mapped_column(String(20))
    amount_due: Mapped[int] = mapped_column(Integer)
    amount_paid: Mapped[int] = mapped_column(Integer, default=0)
    due_date: Mapped[date] = mapped_column(Date)
    paid_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(10), index=True)
    payment_mode: Mapped[str | None] = mapped_column(String(20))
    receipt_no: Mapped[str | None] = mapped_column(String(30))
    plan: Mapped[str] = mapped_column(String(10), server_default="quarterly")


class FeeStructure(Base):
    __tablename__ = "fee_structures"
    __table_args__ = (UniqueConstraint("academic_year", "grade", "fee_type"), _one_of("fee_type", ("Tuition", "Transport")),
                      CheckConstraint("grade BETWEEN 1 AND 12", name="grade_range"),
                      CheckConstraint("quarterly_amount > 0 AND (monthly_amount IS NULL OR monthly_amount > 0)",
                                      name="amounts_positive"))
    structure_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    academic_year: Mapped[str] = mapped_column(String(9))
    grade: Mapped[int] = mapped_column(Integer)
    fee_type: Mapped[str] = mapped_column(String(20))
    quarterly_amount: Mapped[int] = mapped_column(Integer)
    monthly_amount: Mapped[int | None] = mapped_column(Integer)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (CheckConstraint("amount > 0", name="amount_positive"),)
    payment_id: Mapped[str] = mapped_column(String(12), primary_key=True)
    receipt_no: Mapped[str] = mapped_column(String(30), index=True)
    student_id: Mapped[str] = mapped_column(ForeignKey("students.student_id"), index=True)
    fee_id: Mapped[str] = mapped_column(ForeignKey("fees.fee_id"), index=True)
    amount: Mapped[int] = mapped_column(Integer)
    payment_mode: Mapped[str] = mapped_column(String(20))
    paid_date: Mapped[date] = mapped_column(Date)
    plan: Mapped[str] = mapped_column(String(10))
    recorded_by: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Feedback(Base):
    __tablename__ = "feedback"
    __table_args__ = (_one_of("category", ("bug", "feature", "general")),
                      _one_of("status", ("new", "under_review", "in_progress", "resolved", "rejected")))
    feedback_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    category: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(120))
    description: Mapped[str] = mapped_column(Text)
    page: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(15), index=True)
    submitted_by: Mapped[str] = mapped_column(String(40))
    submitter_name: Mapped[str | None] = mapped_column(String(120))
    submitter_role: Mapped[str] = mapped_column(String(10))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[str | None] = mapped_column(String(40))


class Exam(Base):
    __tablename__ = "exams"
    __table_args__ = (_one_of("status", ("completed", "scheduled")),)
    exam_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    exam_type: Mapped[str] = mapped_column(String(20))
    academic_year: Mapped[str] = mapped_column(String(9))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    max_marks: Mapped[int] = mapped_column(Integer)
    applicable_grades: Mapped[str] = mapped_column(String(40))
    status: Mapped[str] = mapped_column(String(10))


class Result(Base):
    __tablename__ = "results"
    __table_args__ = (UniqueConstraint("exam_id", "student_id", "subject_id"),
                      Index("ix_results_exam_class", "exam_id", "class_id"),
                      CheckConstraint("marks_obtained IS NULL OR (marks_obtained >= 0 AND marks_obtained <= max_marks)",
                                      name="marks_range"))
    result_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    exam_id: Mapped[str] = mapped_column(ForeignKey("exams.exam_id"))
    student_id: Mapped[str] = mapped_column(ForeignKey("students.student_id"), index=True)
    class_id: Mapped[str] = mapped_column(ForeignKey("classes.class_id"))
    subject_id: Mapped[str] = mapped_column(ForeignKey("subjects.subject_id"))
    max_marks: Mapped[int] = mapped_column(Integer)
    marks_obtained: Mapped[int | None] = mapped_column(Integer)
    grade: Mapped[str] = mapped_column(String(4))
    remarks: Mapped[str | None] = mapped_column(String(200))


class AuditLog(Base):
    __tablename__ = "audit_log"
    __table_args__ = (Index("ix_audit_log_entity", "entity", "entity_id"),)
    log_id: Mapped[str] = mapped_column(String(10), primary_key=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    actor: Mapped[str] = mapped_column(String(40))
    actor_role: Mapped[str] = mapped_column(String(10))
    source: Mapped[str] = mapped_column(String(10), index=True)
    entity: Mapped[str] = mapped_column(String(30))
    entity_id: Mapped[str] = mapped_column(String(60))
    action: Mapped[str] = mapped_column(String(30))
    changes: Mapped[str | None] = mapped_column(Text)


class EmailNotification(Base):
    __tablename__ = "email_notifications"
    __table_args__ = (_one_of("status", ("sent", "failed")), _one_of("kind", ("attendance_warning", "custom")))
    notification_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[str] = mapped_column(String(30))
    category: Mapped[str | None] = mapped_column(String(20))
    student_id: Mapped[str] = mapped_column(ForeignKey("students.student_id"), index=True)
    parent_id: Mapped[str] = mapped_column(ForeignKey("parents.parent_id"))
    recipient: Mapped[str] = mapped_column(String(120))
    subject: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(10))
    message_id: Mapped[str | None] = mapped_column(String(200))
    error: Mapped[str | None] = mapped_column(String(500))
    sent_by: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(10))


class User(Base):
    __tablename__ = "users"
    __table_args__ = (_one_of("role", ("admin", "teacher")), _one_of("status", ("active", "inactive")),
                      CheckConstraint("(role = 'teacher') = (teacher_id IS NOT NULL)", name="teacher_link"))
    user_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    username: Mapped[str] = mapped_column(String(40), unique=True)
    full_name: Mapped[str] = mapped_column(String(120))
    email: Mapped[str] = mapped_column(String(254), unique=True)
    role: Mapped[str] = mapped_column(String(10))
    teacher_id: Mapped[str | None] = mapped_column(ForeignKey("teachers.teacher_id"), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WarningSkip(Base):
    __tablename__ = "warning_skips"
    skip_id: Mapped[str] = mapped_column(String(8), primary_key=True)
    student_id: Mapped[str] = mapped_column(ForeignKey("students.student_id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    skipped_until: Mapped[date] = mapped_column(Date)
    reason: Mapped[str] = mapped_column(String(200))
    skipped_by: Mapped[str] = mapped_column(String(40))
    source: Mapped[str] = mapped_column(String(10))


class ChatSession(Base):
    __tablename__ = "chat_sessions"
    __table_args__ = (Index("ix_chat_sessions_user", "user_id", "role"),)
    session_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[str] = mapped_column(String(40))
    role: Mapped[str] = mapped_column(String(10))
    title: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    summary: Mapped[str | None] = mapped_column(Text)
    summarized: Mapped[int] = mapped_column(Integer)
    actions: Mapped[str] = mapped_column(Text)


class ChatMessage(Base):
    __tablename__ = "chat_messages"
    message_id: Mapped[str] = mapped_column(String(40), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.session_id"), index=True)
    position: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    content: Mapped[str] = mapped_column(Text)


# Repository name (see app/repositories/TABLES) -> table. Also the order for imports (parents before children).
MODELS = {
    "subjects": Subject, "teachers": Teacher, "classes": SchoolClass, "class_subjects": ClassSubject,
    "timetables": TimetableEntry, "parents": Parent, "students": Student, "attendance": AttendanceRecord,
    "fees": Fee, "exams": Exam, "results": Result, "audit_logs": AuditLog, "notifications": EmailNotification,
    "users": User,
    "warning_skips": WarningSkip,
    "fee_structures": FeeStructure, "payments": Payment, "feedback": Feedback,
    "chat_sessions": ChatSession, "chat_messages": ChatMessage,
}
