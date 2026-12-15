from datetime import date
from typing import Literal

from pydantic import Field

from app.schemas.common import Entity, InputModel

FeeStatus = Literal["paid", "partial", "pending"]
PaymentMode = Literal["UPI", "Net Banking", "Card", "Cash", "Cheque"]


class Fee(Entity):
    fee_id: str
    student_id: str
    academic_year: str
    term: str
    fee_type: str
    amount_due: int
    amount_paid: int = 0
    due_date: date
    paid_date: date | None = None
    status: FeeStatus
    payment_mode: str | None = None
    receipt_no: str | None = None

    @property
    def outstanding(self) -> int:
        return self.amount_due - self.amount_paid

    def is_overdue(self, today: date) -> bool:
        return self.status != "paid" and self.due_date < today


class PaymentCreate(InputModel):
    amount: int = Field(gt=0, description="Amount in rupees")
    payment_mode: PaymentMode
    paid_date: date | None = None
