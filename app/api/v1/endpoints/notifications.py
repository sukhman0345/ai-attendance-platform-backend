from fastapi import APIRouter, Query

from app.api.deps import ActorDep, ServicesDep
from app.schemas.notification import (
    AttendanceWarningDraft, AttendanceWarningRequest, CustomEmailDraft, CustomEmailRequest, BulkWarningRequest, BulkWarningResult, EmailNotification,
    WarningReview, WarningSkip, WarningSkipRequest,
)

router = APIRouter(tags=["Parent emails"])


@router.get("/notifications", response_model=list[EmailNotification])
async def list_notifications(services: ServicesDep, actor: ActorDep, student_id: str | None = None,
                             limit: int = Query(50, ge=1, le=200)):
    """Emails sent to parents, newest first."""
    return await services.notifications.history(student_id, limit)


@router.post("/students/{student_id}/attendance-warning/preview", response_model=AttendanceWarningDraft)
async def preview_attendance_warning(student_id: str, body: AttendanceWarningRequest, services: ServicesDep,
                                     actor: ActorDep):
    """The exact email that would be sent, built from the student's attendance records. Sends nothing."""
    return await services.notifications.preview_attendance_warning(student_id, actor, body.note)


@router.post("/students/{student_id}/attendance-warning", response_model=EmailNotification, status_code=201)
async def send_attendance_warning(student_id: str, body: AttendanceWarningRequest, services: ServicesDep,
                                  actor: ActorDep):
    """Send the attendance warning to the parent (after the user has reviewed the preview)."""
    return await services.notifications.send_attendance_warning(student_id, actor, body.note)


@router.post("/students/{student_id}/parent-email/preview", response_model=CustomEmailDraft)
async def preview_custom_email(student_id: str, body: CustomEmailRequest, services: ServicesDep, actor: ActorDep):
    """Admins: the exact custom email and its recipient (the parent's registered address). Sends nothing."""
    return await services.notifications.draft_custom_email(student_id, body, actor)


@router.post("/students/{student_id}/parent-email", response_model=EmailNotification, status_code=201)
async def send_custom_email(student_id: str, body: CustomEmailRequest, services: ServicesDep, actor: ActorDep):
    """Admins: send a custom email about any school matter to the student's parent."""
    return await services.notifications.send_custom_email(student_id, body, actor)


# --------------------------------------------------------------------------- daily review list
@router.get("/attendance-warnings/review", response_model=WarningReview)
async def review_attendance_warnings(services: ServicesDep, actor: ActorDep, class_id: str | None = None):
    """Today's list: students below the attendance threshold and whether their parent can be warned.
    Teachers see their own classes. Nothing is sent from here."""
    return await services.notifications.review(actor, class_id)


@router.post("/attendance-warnings/send", response_model=BulkWarningResult)
async def send_approved_warnings(body: BulkWarningRequest, services: ServicesDep, actor: ActorDep):
    """Send the warnings the user approved in the review list. Each is checked like a single send."""
    return await services.notifications.send_many(actor, body.student_ids, body.note)


@router.post("/students/{student_id}/attendance-warning/skip", response_model=WarningSkip, status_code=201)
async def skip_attendance_warning(student_id: str, body: WarningSkipRequest, services: ServicesDep,
                                  actor: ActorDep):
    """Leave a student off the review list for a while, with a reason (e.g. known medical leave)."""
    return await services.notifications.skip_warning(actor, student_id, body)


@router.delete("/students/{student_id}/attendance-warning/skip", status_code=204)
async def unskip_attendance_warning(student_id: str, services: ServicesDep, actor: ActorDep) -> None:
    """Put a skipped student back on the review list."""
    await services.notifications.unskip_warning(actor, student_id)
