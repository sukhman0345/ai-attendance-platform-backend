from collections import defaultdict
from datetime import date

from app.core.exceptions import NotFoundError, ValidationFailedError
from app.core.security import Actor, Role
from app.repositories import Repositories
from app.schemas.common import Page
from app.schemas.fee import Fee, PaymentCreate
from app.schemas.people import Student
from app.schemas.views import FeeOverview, FeeRow, PendingFeeItem, StudentFees
from app.services import rules
from app.services.audit_service import AuditService, diff
from app.services.class_service import ClassService


def overview(fees: list[Fee], today: date) -> FeeOverview:
    overdue = [f for f in fees if f.is_overdue(today)]
    return FeeOverview(
        total_due=sum(f.amount_due for f in fees), total_paid=sum(f.amount_paid for f in fees),
        outstanding=sum(f.outstanding for f in fees), overdue_amount=sum(f.outstanding for f in overdue),
        overdue_terms=sorted({f"{f.term} {f.fee_type}" for f in overdue}),
    )


class FeeService:
    def __init__(self, repos: Repositories, audit: AuditService, classes: ClassService) -> None:
        self.r = repos
        self.audit = audit
        self.classes = classes

    async def overview_for(self, student_id: str) -> FeeOverview:
        return overview(await self.r.fees.list(student_id=student_id), rules.today())

    async def student_fees(self, student_id: str) -> StudentFees:
        s = await self.r.students.get(student_id.upper())
        if not s:
            raise NotFoundError(f"Student {student_id} not found")
        fees = sorted(await self.r.fees.list(student_id=s.student_id), key=lambda f: (f.due_date, f.fee_type))
        return StudentFees(student_id=s.student_id, student_name=s.full_name, class_id=s.class_id,
                           overview=overview(fees, rules.today()), fees=fees)

    async def pending(self, overdue_only: bool = True, class_id: str | None = None, grade: int | None = None,
                      min_amount: int = 0, limit: int = 50, offset: int = 0) -> Page[PendingFeeItem]:
        """Students who owe money, largest overdue amount first."""
        today = rules.today()
        scope = await self.classes.class_ids_for(class_id, grade)
        students = {s.student_id: s for s in await self.r.students.list(
            class_id=list(scope) if scope else None, status="active")}
        parents = {p.parent_id: p for p in await self.r.parents.list()}
        unpaid: dict[str, list[Fee]] = defaultdict(list)
        for f in await self.r.fees.list(status=["pending", "partial"]):
            if f.student_id in students and (f.is_overdue(today) or not overdue_only):
                unpaid[f.student_id].append(f)
        items = []
        for sid, fees in unpaid.items():
            ov = overview(fees, today)
            if ov.outstanding < max(min_amount, 1):
                continue
            s, p = students[sid], parents[students[sid].parent_id]
            items.append(PendingFeeItem(student_id=sid, student_name=s.full_name, class_id=s.class_id,
                                        parent_name=f"{p.first_name} {p.last_name}", parent_phone=p.phone,
                                        parent_email=p.email, outstanding=ov.outstanding,
                                        overdue_amount=ov.overdue_amount, overdue_terms=ov.overdue_terms))
        items.sort(key=lambda i: (-i.overdue_amount, -i.outstanding, i.student_id))
        return Page(items=items[offset:offset + limit], total=len(items), limit=limit, offset=offset)

    async def record_payment(self, fee_id: str, data: PaymentCreate, actor: Actor) -> Fee:
        actor.require(Role.ADMIN, action="record fee payments")
        fee = await self.r.fees.get(fee_id.upper())
        if not fee:
            raise NotFoundError(f"Fee {fee_id} not found")
        if data.amount > fee.outstanding:
            raise ValidationFailedError(f"Payment of ₹{data.amount} exceeds the outstanding ₹{fee.outstanding}")
        paid_date = data.paid_date or rules.today()
        if paid_date > rules.today():
            raise ValidationFailedError("Payment date cannot be in the future")
        paid = fee.amount_paid + data.amount
        updated = await self.r.fees.update(fee.fee_id, {
            "amount_paid": paid, "status": "paid" if paid == fee.amount_due else "partial",
            "paid_date": paid_date, "payment_mode": data.payment_mode,
            "receipt_no": fee.receipt_no or f"RCPT{fee.fee_id[1:].zfill(6)}",
        })
        await self.audit.record(actor, "fee", fee.fee_id, "payment", {"amount": data.amount, **diff(fee, updated)})
        return updated

    async def create_schedule(self, student: Student, grade: int, actor: Actor) -> list[Fee]:
        """Fee rows for a newly admitted student: every term not yet due on the admission date."""
        tuition = rules.QUARTER_TUITION[rules.fee_band(grade)]
        items = [("Tuition", tuition)] + ([("Transport", rules.QUARTER_TRANSPORT)] if student.uses_transport else [])
        rows = [{"student_id": student.student_id, "academic_year": rules.ACADEMIC_YEAR, "term": term,
                 "fee_type": fee_type, "amount_due": amount, "amount_paid": 0, "due_date": due, "status": "pending"}
                for term, due in rules.FEE_TERMS if due >= student.admission_date
                for fee_type, amount in items]
        created = await self.r.fees.create_many(rows)
        if created:
            await self.audit.record(actor, "fee", student.student_id, "create_schedule",
                                    {"fee_ids": [f.fee_id for f in created]})
        return created

    async def list_fees(self, status: str | None = None, term: str | None = None, fee_type: str | None = None,
                        class_id: str | None = None, grade: int | None = None, overdue_only: bool = False,
                        sort: str = "due", limit: int = 50, offset: int = 0) -> Page[FeeRow]:
        """Fee records with student names. sort: 'due' (due date) or 'recent_payment'."""
        today = rules.today()
        scope = await self.classes.class_ids_for(class_id, grade)
        students = {s.student_id: s for s in await self.r.students.list(class_id=list(scope) if scope else None)}
        rows = [f for f in await self.r.fees.list(status=status, term=term, fee_type=fee_type)
                if f.student_id in students and (not overdue_only or f.is_overdue(today))]
        if sort == "recent_payment":
            rows = sorted((f for f in rows if f.paid_date), key=lambda f: (f.paid_date, f.fee_id), reverse=True)
        else:
            rows.sort(key=lambda f: (f.due_date, f.student_id, f.fee_type))
        items = [FeeRow(**f.model_dump(), student_name=students[f.student_id].full_name,
                        class_id=students[f.student_id].class_id) for f in rows[offset:offset + limit]]
        return Page(items=items, total=len(rows), limit=limit, offset=offset)
