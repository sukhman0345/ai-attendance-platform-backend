from datetime import date, datetime
from typing import Literal

from pydantic import Field

from app.schemas.common import Entity, InputModel

FeeStatus = Literal["paid", "partial", "pending"]
FeeType = Literal["Tuition", "Transport"]
FeePlan = Literal["full_year", "quarterly", "monthly"]


class FeeStructure(Entity):
    """What one grade pays for one kind of fee. Set by an administrator; never assumed."""

    structure_id: str
    academic_year: str
    grade: int
    fee_type: FeeType
    quarterly_amount: int
    monthly_amount: int | None = None  # None: this fee cannot be paid monthly


class FeeStructureSet(InputModel):
    grade: int = Field(ge=1, le=12)
    fee_type: FeeType
    quarterly_amount: int = Field(gt=0, le=1_000_000, description="Rupees per quarter")
    monthly_amount: int | None = Field(None, gt=0, le=1_000_000, description=(
        "Rupees per month if this fee may be paid monthly; null if monthly payment is not offered"))


class Fee(Entity):
    fee_id: str
    student_id: str
    academic_year: str
    term: str  # Q1-Q4, or the month (Apr-Mar) when paid monthly
    fee_type: str
    amount_due: int
    amount_paid: int = 0
    due_date: date
    paid_date: date | None = None  # latest payment; every payment is in `payments`
    status: FeeStatus
    payment_mode: str | None = None
    receipt_no: str | None = None
    plan: FeePlan = "quarterly"

    @property
    def outstanding(self) -> int:
        return self.amount_due - self.amount_paid

    def is_overdue(self, today: date) -> bool:
        return self.status != "paid" and self.due_date < today


class Payment(Entity):
    """Money received against one instalment. Never edited. A payment that covers several
    instalments is stored as one row per instalment with the same receipt number."""

    payment_id: str
    receipt_no: str
    student_id: str
    fee_id: str
    amount: int
    payment_mode: str
    paid_date: date
    plan: FeePlan = "quarterly"
    recorded_by: str
    source: str  # api | chatbot | mcp | system
    created_at: datetime


class PaymentCreate(InputModel):
    amount: int = Field(gt=0, description="Amount in rupees")
    payment_mode: str = Field(max_length=20, description="One of the school's payment methods")
    paid_date: date | None = None


class FeePlanSet(InputModel):
    plan: FeePlan
