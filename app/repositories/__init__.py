"""Repository registry: one object holding a repository per table.

`build_repositories()` is the single place that decides the storage backend
(DATA_BACKEND in .env). Swapping CSV for PostgreSQL happens here only.
"""

from dataclasses import dataclass, fields

from app.core.config import Settings
from app.repositories.base import Repository
from app.schemas.academics import ClassSubject, Exam, Result, SchoolClass, Subject, TimetableEntry
from app.schemas.attendance import AttendanceRecord
from app.schemas.audit import AuditLog
from app.schemas.chat import ChatMessage, ChatSession
from app.schemas.fee import Fee, FeeStructure, Payment
from app.schemas.feedback import Feedback
from app.schemas.notification import EmailNotification, WarningSkip
from app.schemas.user import User
from app.schemas.people import Parent, Student, Teacher


@dataclass
class Repositories:
    students: Repository[Student]
    parents: Repository[Parent]
    teachers: Repository[Teacher]
    classes: Repository[SchoolClass]
    subjects: Repository[Subject]
    class_subjects: Repository[ClassSubject]
    timetables: Repository[TimetableEntry]
    attendance: Repository[AttendanceRecord]
    fees: Repository[Fee]
    exams: Repository[Exam]
    results: Repository[Result]
    audit_logs: Repository[AuditLog]
    notifications: Repository[EmailNotification]
    users: Repository[User]
    warning_skips: Repository[WarningSkip]
    fee_structures: Repository[FeeStructure]
    payments: Repository[Payment]
    feedback: Repository[Feedback]
    chat_sessions: Repository[ChatSession]
    chat_messages: Repository[ChatMessage]

    async def load_all(self) -> None:
        for f in fields(self):
            repo = getattr(self, f.name)
            if hasattr(repo, "load"):
                await repo.load()


# name -> (file stem, entity, primary key, id prefix, id width)
TABLES = {
    "students": ("students", Student, "student_id", "S", 4),
    "parents": ("parents", Parent, "parent_id", "P", 4),
    "teachers": ("teachers", Teacher, "teacher_id", "T", 3),
    "classes": ("classes", SchoolClass, "class_id", "C", 3),
    "subjects": ("subjects", Subject, "subject_id", "SUB", 2),
    "class_subjects": ("class_subjects", ClassSubject, "class_subject_id", "CS", 3),
    "timetables": ("timetables", TimetableEntry, "timetable_id", "TT", 4),
    "attendance": ("attendance", AttendanceRecord, "attendance_id", "A", 6),
    "fees": ("fees", Fee, "fee_id", "F", 5),
    "exams": ("exams", Exam, "exam_id", "EXM", 2),
    "results": ("results", Result, "result_id", "R", 6),
    "audit_logs": ("audit_log", AuditLog, "log_id", "L", 6),
    "notifications": ("email_notifications", EmailNotification, "notification_id", "N", 5),
    "users": ("users", User, "user_id", "U", 3),
    "warning_skips": ("warning_skips", WarningSkip, "skip_id", "K", 5),
    "fee_structures": ("fee_structures", FeeStructure, "structure_id", "FS", 3),
    "payments": ("payments", Payment, "payment_id", "PAY", 6),
    "feedback": ("feedback", Feedback, "feedback_id", "FB", 4),
    "chat_sessions": ("chat_sessions", ChatSession, "session_id", "", 0),  # IDs made by app/ai/history.py
    "chat_messages": ("chat_messages", ChatMessage, "message_id", "", 0),
}
# Read from the database each time instead of from a copy in memory: they change with every message,
# and a request needs only one user's or one chat's rows.
NOT_CACHED = {"chat_sessions", "chat_messages"}


def build_repositories(settings: Settings) -> Repositories:
    if settings.data_backend == "csv":
        from app.repositories.csv.repository import CsvRepository

        directory = settings.csv_data_path
        return Repositories(**{
            name: CsvRepository(directory / f"{stem}.csv", entity, pk, prefix, width)
            for name, (stem, entity, pk, prefix, width) in TABLES.items()
        })
    if settings.data_backend == "database":
        from app.db.models import MODELS
        from app.db.session import session_factory
        from app.repositories.sql.repository import SqlRepository

        sessions = session_factory(settings.database_url, settings.database_pool_size)
        return Repositories(**{
            name: SqlRepository(sessions, MODELS[name], entity, pk, prefix, width, cached=name not in NOT_CACHED)
            for name, (stem, entity, pk, prefix, width) in TABLES.items()
        })
    raise ValueError(f"Unknown DATA_BACKEND {settings.data_backend!r}: use csv or database")
