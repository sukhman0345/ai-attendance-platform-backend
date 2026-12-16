from collections import Counter
from datetime import datetime, timedelta, timezone

from app.core.exceptions import NotFoundError
from app.core.security import Actor, Role
from app.repositories import Repositories
from app.schemas.feedback import Feedback, FeedbackCreate, FeedbackPage, FeedbackUpdate
from app.services.audit_service import AuditService, diff

REPEAT_WINDOW = timedelta(minutes=10)


class FeedbackService:
    """Bug reports, feature requests and opinions. Anyone signed in can send them; admins review them."""

    def __init__(self, repos: Repositories, audit: AuditService) -> None:
        self.r = repos
        self.audit = audit

    async def submit(self, data: FeedbackCreate, actor: Actor) -> Feedback:
        now = datetime.now(timezone.utc)
        # The same text again within minutes is a double click or a retry: return what was saved.
        for f in await self.r.feedback.list(submitted_by=actor.user_id, category=data.category, title=data.title):
            if f.description == data.description and now - f.created_at < REPEAT_WINDOW:
                return f
        account = await self.r.users.get(actor.account_id) if actor.account_id else None
        return await self.r.feedback.create({
            **data.model_dump(), "created_at": now, "status": "new", "submitted_by": actor.user_id,
            "submitter_name": account.full_name if account else None, "submitter_role": actor.role.value})

    async def list(self, actor: Actor, category: str | None = None, status: str | None = None, limit: int = 50,
                   offset: int = 0) -> FeedbackPage:
        """Newest first. The counts cover everything, whatever the filters."""
        actor.require(Role.ADMIN, action="review feedback")
        everything = await self.r.feedback.list()
        rows = sorted((f for f in everything if category in (None, f.category) and status in (None, f.status)),
                      key=lambda f: f.feedback_id, reverse=True)
        return FeedbackPage(items=rows[offset:offset + limit], total=len(rows), limit=limit, offset=offset,
                            by_category=Counter(f.category for f in everything),
                            by_status=Counter(f.status for f in everything))

    async def update(self, feedback_id: str, data: FeedbackUpdate, actor: Actor) -> Feedback:
        actor.require(Role.ADMIN, action="review feedback")
        current = await self.r.feedback.get(feedback_id.upper())
        if not current:
            raise NotFoundError(f"Feedback {feedback_id} not found")
        if current.status == data.status:
            return current
        updated = await self.r.feedback.update(current.feedback_id, {
            "status": data.status, "updated_at": datetime.now(timezone.utc), "updated_by": actor.user_id})
        await self.audit.record(actor, "feedback", current.feedback_id, "update", diff(current, updated))
        return updated
