from fastapi import APIRouter, Query

from app.api.deps import ActorDep, ServicesDep
from app.schemas.feedback import (
    Feedback, FeedbackCategory, FeedbackCreate, FeedbackPage, FeedbackStatus, FeedbackUpdate,
)

router = APIRouter(prefix="/feedback", tags=["Feedback"])


@router.post("", response_model=Feedback, status_code=201)
async def submit_feedback(body: FeedbackCreate, svc: ServicesDep, actor: ActorDep):
    """Any signed-in user: report a bug, request a feature or share an opinion."""
    return await svc.feedback.submit(body, actor)


@router.get("", response_model=FeedbackPage)
async def list_feedback(svc: ServicesDep, actor: ActorDep, category: FeedbackCategory | None = None,
                        status: FeedbackStatus | None = None, limit: int = Query(50, ge=1, le=200),
                        offset: int = Query(0, ge=0)):
    """Admins: all submissions, newest first."""
    return await svc.feedback.list(actor, category, status, limit, offset)


@router.patch("/{feedback_id}", response_model=Feedback)
async def update_feedback(feedback_id: str, body: FeedbackUpdate, svc: ServicesDep, actor: ActorDep):
    """Admins: change the status."""
    return await svc.feedback.update(feedback_id, body, actor)
