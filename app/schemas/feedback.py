from datetime import datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import Entity, InputModel, Page

FeedbackCategory = Literal["bug", "feature", "general"]
FeedbackStatus = Literal["new", "under_review", "in_progress", "resolved", "rejected"]


class Feedback(Entity):
    """A bug report, feature request or opinion sent from inside the app."""

    feedback_id: str
    created_at: datetime
    category: FeedbackCategory
    title: str
    description: str
    page: str | None = None
    status: FeedbackStatus = "new"
    submitted_by: str
    submitter_name: str | None = None
    submitter_role: str
    updated_at: datetime | None = None
    updated_by: str | None = None


class FeedbackCreate(InputModel):
    category: FeedbackCategory
    title: str = Field(min_length=3, max_length=120)
    description: str = Field(min_length=10, max_length=4000)
    page: str | None = Field(None, max_length=200, description="Where in the app the user was")


class FeedbackUpdate(InputModel):
    status: FeedbackStatus


class FeedbackPage(Page[Feedback]):
    by_category: dict[str, int]
    by_status: dict[str, int]
