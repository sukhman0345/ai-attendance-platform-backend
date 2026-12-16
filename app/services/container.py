"""Wires repositories into services. The API and (later) the AI tools and MCP
server all use this same container, so every path shares the same rules."""

from dataclasses import dataclass

from app.core.config import Settings
from app.integrations.email import EmailSender, McpEmailSender
from app.repositories import Repositories, build_repositories
from app.services.analytics_service import AnalyticsService
from app.services.attendance_service import AttendanceService
from app.services.audit_service import AuditService
from app.services.auth_service import AuthService, UserService
from app.services.class_service import ClassService
from app.services.exam_service import ExamService
from app.services.fee_service import FeeService
from app.services.feedback_service import FeedbackService
from app.services.notification_service import NotificationService
from app.services.student_service import ParentService, StudentService
from app.services.teacher_service import TeacherService


@dataclass
class Services:
    repos: Repositories
    audit: AuditService
    classes: ClassService
    teachers: TeacherService
    parents: ParentService
    attendance: AttendanceService
    fees: FeeService
    exams: ExamService
    students: StudentService
    analytics: AnalyticsService
    notifications: NotificationService
    auth: AuthService
    users: UserService
    feedback: FeedbackService


def build_services(settings: Settings, email_sender: EmailSender | None = None) -> Services:
    repos = build_repositories(settings)
    audit = AuditService(repos)
    classes = ClassService(repos, audit)
    parents = ParentService(repos, audit)
    attendance = AttendanceService(repos, audit, classes)
    fees = FeeService(repos, audit, classes)
    exams = ExamService(repos, audit, classes)
    return Services(
        repos=repos, audit=audit, classes=classes, teachers=TeacherService(repos, audit), parents=parents,
        attendance=attendance, fees=fees, exams=exams,
        students=StudentService(repos, audit, classes, parents, attendance, fees, exams),
        analytics=AnalyticsService(repos, classes, attendance, fees, exams),
        notifications=NotificationService(repos, audit, classes, attendance,
                                          email_sender or McpEmailSender(settings), settings.school_name,
                                          settings.email_allowed_domains),
        auth=AuthService(repos, audit),
        users=UserService(repos, audit),
        feedback=FeedbackService(repos, audit),
    )
