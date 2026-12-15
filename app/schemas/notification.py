from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.attendance import AttendanceSummary
from app.schemas.common import Entity, InputModel


class EmailNotification(Entity):
    """One email sent (or attempted) to a parent. Kept as a permanent record."""

    notification_id: str
    created_at: datetime
    kind: Literal["attendance_warning", "custom"]
    category: str | None = None  # custom emails: behaviour, academic, fees, ... (see EmailCategory)
    student_id: str
    parent_id: str
    recipient: str
    subject: str
    body: str
    status: Literal["sent", "failed"]
    message_id: str | None = None
    error: str | None = None
    sent_by: str
    source: str  # api | chatbot | mcp


EmailCategory = Literal["behaviour", "academic", "attendance", "fees", "books", "subjects", "achievement",
                        "event", "health", "general"]


class CustomEmailRequest(InputModel):
    """A custom email to a student's parent. The recipient is always the parent's registered address."""

    category: EmailCategory = "general"
    subject: str = Field(min_length=5, max_length=150)
    body: str = Field(min_length=40, max_length=5000, description="Greeting and message, without a signature")


class CustomEmailDraft(BaseModel):
    """Exactly what will be sent, for the administrator to check before confirming."""

    student_id: str
    student_name: str
    class_id: str
    student_status: str
    parent_id: str
    parent_name: str
    parent_relation: str
    to: str
    category: EmailCategory
    subject: str
    body: str


class AttendanceWarningRequest(InputModel):
    note: str | None = Field(None, max_length=600, description="Optional personal note added to the email")


class AttendanceWarningDraft(BaseModel):
    """Exactly what will be sent: shown to the teacher for approval first."""

    student_id: str
    student_name: str
    class_id: str
    parent_id: str
    parent_name: str
    to: str
    subject: str
    body: str
    attendance: AttendanceSummary
    threshold: float
    last_warning_at: datetime | None = None


# --------------------------------------------------------------------------- daily review list
class WarningSkip(Entity):
    """A teacher decided not to warn a student's parent for now (e.g. known medical leave)."""

    skip_id: str
    student_id: str
    created_at: datetime
    skipped_until: date
    reason: str
    skipped_by: str
    source: str


class WarningSkipRequest(InputModel):
    reason: str = Field(min_length=3, max_length=200, description="Why no warning is needed now")
    days: int = Field(7, ge=1, le=60, description="Hide the student from the review list for this many days")


ReviewStatus = Literal["ready", "cooldown", "skipped", "no_email"]


class WarningReviewItem(BaseModel):
    student_id: str
    student_name: str
    class_id: str
    roll_no: int
    parent_name: str
    parent_email: str | None
    attendance_pct: float
    days_attended: int
    total_days: int
    days_absent: int
    recent_absences: int = Field(description="Absences in the last 20 school days")
    newly_below: bool = Field(description="Dropped below the threshold on the latest school day")
    status: ReviewStatus
    last_warning_at: datetime | None = None
    next_allowed_at: datetime | None = None
    skipped_until: date | None = None
    skip_reason: str | None = None


class WarningReviewCounts(BaseModel):
    ready: int
    new_today: int
    cooldown: int
    skipped: int
    no_email: int


class WarningReview(BaseModel):
    """Students below the attendance threshold, and whether a parent warning can go out today."""

    as_of: date | None = Field(description="Latest school day with attendance recorded")
    threshold: float
    counts: WarningReviewCounts
    items: list[WarningReviewItem]


class BulkWarningRequest(InputModel):
    student_ids: list[str] = Field(min_length=1, max_length=50)
    note: str | None = Field(None, max_length=600, description="Optional note added to every email")


class BulkWarningOutcome(BaseModel):
    student_id: str
    status: Literal["sent", "failed", "not_sent"]
    message: str
    notification_id: str | None = None


class BulkWarningResult(BaseModel):
    sent: int
    not_sent: int
    results: list[BulkWarningOutcome]
