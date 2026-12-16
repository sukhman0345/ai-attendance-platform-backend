import asyncio
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from app.core.exceptions import ConflictError, NotFoundError, ValidationFailedError
from app.core.security import Actor, Role
from app.repositories import Repositories
from app.schemas.common import Page
from app.schemas.fee import Fee, FeePlan, FeeStructure, FeeStructureSet, Payment, PaymentCreate
from app.schemas.people import Student
from app.schemas.views import (
    FeeInstalment, FeeOverview, FeePlanOption, FeeQuote, FeeRow, PaymentReceipt, PaymentRow, PendingFeeItem,
    StudentFees,
)
from app.services import rules
from app.services.audit_service import AuditService, diff
from app.services.class_service import ClassService


PLAN_LABELS: dict[str, str] = {"full_year": "Full year, paid at once", "quarterly": "Quarterly instalments",
                               "monthly": "Monthly instalments"}


@dataclass
class PlanChange:
    """What switching a student to another payment plan does to their unpaid, upcoming instalments."""

    student: Student
    plan: FeePlan
    relabel: list[Fee] = field(default_factory=list)
    remove: list[Fee] = field(default_factory=list)
    add: list[dict[str, Any]] = field(default_factory=list)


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
        self._payment_lock = asyncio.Lock()  # two payments at once must not both see the same balance

    # ------------------------------------------------------------------ fee structure
    async def structures(self, grade: int | None = None) -> list[FeeStructure]:
        rows = await self.r.fee_structures.list(academic_year=rules.ACADEMIC_YEAR, grade=grade)
        return sorted(rows, key=lambda s: (s.grade, s.fee_type != "Tuition"))

    async def set_structure(self, data: FeeStructureSet, actor: Actor) -> FeeStructure:
        """Configure a fee. Applies to admissions and plan changes from now on; instalments already billed stay."""
        actor.require(Role.ADMIN, action="change the fee structure")
        key = {"academic_year": rules.ACADEMIC_YEAR, "grade": data.grade, "fee_type": data.fee_type}
        amounts = {"quarterly_amount": data.quarterly_amount, "monthly_amount": data.monthly_amount}
        current = await self.r.fee_structures.first(**key)
        if current:
            saved = await self.r.fee_structures.update(current.structure_id, amounts)
            await self.audit.record(actor, "fee_structure", saved.structure_id, "update", diff(current, saved))
        else:
            saved = await self.r.fee_structures.create({**key, **amounts})
            await self.audit.record(actor, "fee_structure", saved.structure_id, "create", saved.model_dump(mode="json"))
        return saved

    async def quote(self, grade: int, uses_transport: bool, billed_from: date | None = None) -> FeeQuote:
        """The configured fees of a grade and the ways they can be paid from a given date on."""
        start = billed_from or rules.today()
        wanted = ["Tuition"] + (["Transport"] if uses_transport else [])
        charges = [s for s in await self.structures(grade) if s.fee_type in wanted]
        missing = [t for t in wanted if t not in {c.fee_type for c in charges}]
        plans = []
        for plan, label in PLAN_LABELS.items():
            no_monthly = [c.fee_type for c in charges if plan == "monthly" and c.monthly_amount is None]
            if missing or no_monthly:
                note = (f"No {' or '.join(missing).lower()} fee is configured for grade {grade}" if missing else
                        f"No monthly {' or '.join(no_monthly).lower()} amount is configured for grade {grade}")
                plans.append(FeePlanOption(plan=plan, label=label, available=False, note=note))
                continue
            amount = sum(c.monthly_amount if plan == "monthly" else c.quarterly_amount for c in charges)
            instalments = [FeeInstalment(term=term, due_date=due, amount=amount)
                           for term, due in rules.fee_calendar(plan) if due >= start]
            plans.append(FeePlanOption(plan=plan, label=label, available=True, instalments=instalments,
                                       total=sum(i.amount for i in instalments)))
        return FeeQuote(grade=grade, academic_year=rules.ACADEMIC_YEAR, configured=not missing, missing=missing,
                        charges=charges, annual_total=sum(c.quarterly_amount for c in charges) * len(rules.FEE_TERMS),
                        billed_from=start, plans=plans, payment_methods=rules.payment_modes())

    async def plan_option(self, grade: int, uses_transport: bool, plan: FeePlan, start: date) -> FeePlanOption:
        """The chosen plan, or an error saying what an administrator has to configure first."""
        option = next(p for p in (await self.quote(grade, uses_transport, start)).plans if p.plan == plan)
        if not option.available:
            raise ValidationFailedError(f"{option.note}. An administrator must set the amount in "
                                        "Fees & Payments > Fee structure (or tell the assistant the amount) first.")
        return option

    async def overview_for(self, student_id: str) -> FeeOverview:
        return overview(await self.r.fees.list(student_id=student_id), rules.today())

    async def student_fees(self, student_id: str) -> StudentFees:
        s = await self._student(student_id)
        fees = sorted(await self.r.fees.list(student_id=s.student_id), key=lambda f: (f.due_date, f.fee_type))
        return StudentFees(student_id=s.student_id, student_name=s.full_name, class_id=s.class_id,
                           overview=overview(fees, rules.today()), fees=fees,
                           payments=sorted(await self.r.payments.list(student_id=s.student_id),
                                           key=lambda p: (p.paid_date, p.payment_id), reverse=True))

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

    # ------------------------------------------------------------------ payments
    @staticmethod
    def check_payment(data: PaymentCreate) -> None:
        if data.payment_mode not in rules.payment_modes():
            raise ValidationFailedError(f"Unknown payment method '{data.payment_mode}'. "
                                        f"Available: {', '.join(rules.payment_modes())}")
        if data.paid_date and data.paid_date > rules.today():
            raise ValidationFailedError("Payment date cannot be in the future")

    async def allocate(self, amount: int, fee_id: str | None = None,
                       student_id: str | None = None) -> list[tuple[Fee, int]]:
        """Which instalments a payment covers: the given one, or the student's unpaid ones, oldest first."""
        if fee_id:
            fee = await self.r.fees.get(fee_id.upper())
            if not fee:
                raise NotFoundError(f"Fee {fee_id} not found")
            unpaid = [fee]
        else:
            unpaid = sorted(await self.r.fees.list(student_id=student_id, status=["pending", "partial"]),
                            key=lambda f: (f.due_date, f.fee_id))
        outstanding = sum(f.outstanding for f in unpaid)
        if amount > outstanding:
            raise ValidationFailedError(f"Payment of ₹{amount} exceeds the outstanding ₹{outstanding}")
        parts, left = [], amount
        for f in unpaid:
            part = min(left, f.outstanding)
            if part:
                parts.append((f, part))
                left -= part
        return parts

    async def _receive(self, data: PaymentCreate, actor: Actor, **target: str) -> list[Payment]:
        actor.require(Role.ADMIN, action="record fee payments")
        self.check_payment(data)
        paid_date = data.paid_date or rules.today()
        async with self._payment_lock:
            parts = await self.allocate(data.amount, **target)
            first = parts[0][0]
            earlier = await self.r.payments.count(fee_id=first.fee_id)
            receipt = f"RCPT{first.fee_id[1:].zfill(6)}" + (f"-{earlier + 1}" if earlier else "")
            updated = await self.r.fees.update_many({f.fee_id: {
                "amount_paid": f.amount_paid + part, "status": "paid" if part == f.outstanding else "partial",
                "paid_date": paid_date, "payment_mode": data.payment_mode, "receipt_no": receipt} for f, part in parts})
            try:
                payments = await self.r.payments.create_many([{
                    "receipt_no": receipt, "student_id": f.student_id, "fee_id": f.fee_id, "amount": part,
                    "payment_mode": data.payment_mode, "paid_date": paid_date, "plan": f.plan,
                    "recorded_by": actor.user_id, "source": actor.source.value,
                    "created_at": datetime.now(timezone.utc)} for f, part in parts])
            except Exception:  # never leave an instalment marked paid without its payment record
                await self.r.fees.update_many({f.fee_id: f.model_dump(exclude={"fee_id"}) for f, _ in parts})
                raise
        for (before, part), after in zip(parts, updated):
            await self.audit.record(actor, "fee", before.fee_id, "payment", {"amount": part, **diff(before, after)})
        return payments

    async def record_payment(self, fee_id: str, data: PaymentCreate, actor: Actor) -> Fee:
        """A payment for one instalment."""
        payments = await self._receive(data, actor, fee_id=fee_id)
        return await self.r.fees.get(payments[0].fee_id)

    async def record_student_payment(self, student_id: str, data: PaymentCreate, actor: Actor) -> PaymentReceipt:
        """A payment of any size (one month, part of it, the full year), used for the oldest dues first."""
        s = await self._student(student_id)
        payments = await self._receive(data, actor, student_id=s.student_id)
        return PaymentReceipt(receipt_no=payments[0].receipt_no, amount=data.amount, payments=payments,
                              overview=await self.overview_for(s.student_id))

    async def list_payments(self, class_id: str | None = None, grade: int | None = None, limit: int = 50,
                            offset: int = 0) -> Page[PaymentRow]:
        """Every payment received, newest first."""
        scope = await self.classes.class_ids_for(class_id, grade)
        students = {s.student_id: s for s in await self.r.students.list(class_id=list(scope) if scope else None)}
        fees = {f.fee_id: f for f in await self.r.fees.list()}
        rows = sorted((p for p in await self.r.payments.list() if p.student_id in students),
                      key=lambda p: (p.paid_date, p.payment_id), reverse=True)
        items = [PaymentRow(**p.model_dump(), student_name=students[p.student_id].full_name,
                            class_id=students[p.student_id].class_id, term=fees[p.fee_id].term,
                            fee_type=fees[p.fee_id].fee_type) for p in rows[offset:offset + limit]]
        return Page(items=items, total=len(rows), limit=limit, offset=offset)

    # ------------------------------------------------------------------ billing
    async def _student(self, student_id: str) -> Student:
        s = await self.r.students.get(student_id.strip().upper())
        if not s:
            raise NotFoundError(f"Student {student_id} not found")
        return s

    @staticmethod
    def _row(student: Student, charge: FeeStructure, plan: FeePlan, term: str, due: date) -> dict[str, Any]:
        amount = charge.monthly_amount if plan == "monthly" else charge.quarterly_amount
        return {"student_id": student.student_id, "academic_year": charge.academic_year, "term": term,
                "fee_type": charge.fee_type, "amount_due": amount, "amount_paid": 0, "due_date": due,
                "status": "pending", "plan": plan}

    async def create_schedule(self, student: Student, grade: int, actor: Actor,
                              plan: FeePlan = "quarterly") -> list[Fee]:
        """Fee rows for a newly admitted student: every instalment not yet due on the admission date."""
        await self.plan_option(grade, student.uses_transport, plan, student.admission_date)  # configured?
        charges = (await self.quote(grade, student.uses_transport, student.admission_date)).charges
        created = await self.r.fees.create_many([
            self._row(student, charge, plan, term, due) for term, due in rules.fee_calendar(plan)
            if due >= student.admission_date for charge in charges])
        if created:
            await self.audit.record(actor, "fee", student.student_id, "create_schedule",
                                    {"plan": plan, "fee_ids": [f.fee_id for f in created]})
        return created

    async def plan_change(self, student_id: str, plan: FeePlan) -> PlanChange:
        """Work out a plan change without making it. Paid, part-paid and past-due instalments never change."""
        s = await self._student(student_id)
        upcoming = [f for f in await self.r.fees.list(student_id=s.student_id, status="pending")
                    if f.due_date >= rules.today()]
        if not upcoming:
            raise ConflictError(f"{s.full_name} has no upcoming unpaid instalments to change")
        if all(f.plan == plan for f in upcoming):
            raise ConflictError(f"{s.full_name} already pays by this plan ({PLAN_LABELS[plan].lower()})")
        change = PlanChange(s, plan)
        structures = {c.fee_type: c for c in await self.structures((await self.classes.get_class(s.class_id)).grade)}
        for fee_type in dict.fromkeys(f.fee_type for f in upcoming):
            rows = [f for f in upcoming if f.fee_type == fee_type]
            same = [f for f in rows if (f.plan == "monthly") == (plan == "monthly")]
            other = [f for f in rows if f not in same]
            change.relabel += [f for f in same if f.plan != plan]
            if not other:
                continue
            charge = structures.get(fee_type)
            if not charge or (plan == "monthly" and charge.monthly_amount is None):
                raise ValidationFailedError(
                    f"No {'monthly ' if plan == 'monthly' else ''}{fee_type.lower()} amount is configured for this "
                    "class. An administrator must set it in Fees & Payments > Fee structure (or tell the assistant "
                    "the amount) first.")
            change.remove += other
            if plan == "monthly":
                terms = [m for f in other for m in rules.months_of(f.term)]
            else:
                months, quarters = {f.term for f in other}, sorted({rules.quarter_of(f.due_date) for f in other})
                if any({m for m, _ in rules.months_of(q)} - months for q in quarters):
                    raise ConflictError("Part of a quarter is already paid or due monthly, so it cannot go back to "
                                        "quarterly instalments. Change the plan after that quarter is settled.")
                terms = [(q, dict(rules.FEE_TERMS)[q]) for q in quarters]
            change.add += [self._row(s, charge, plan, term, due) for term, due in terms]
        return change

    async def set_plan(self, student_id: str, plan: FeePlan, actor: Actor) -> StudentFees:
        actor.require(Role.ADMIN, action="change a payment plan")
        async with self._payment_lock:
            change = await self.plan_change(student_id, plan)
            if change.add:
                await self.r.fees.create_many(change.add)
            if change.remove:
                await self.r.fees.delete_where(fee_id=[f.fee_id for f in change.remove])
            if change.relabel:
                await self.r.fees.update_many({f.fee_id: {"plan": plan} for f in change.relabel})
        sid = change.student.student_id
        await self.audit.record(actor, "fee", sid, "change_plan", {
            "plan": plan, "removed": [f.model_dump(mode="json") for f in change.remove], "added": len(change.add)})
        return await self.student_fees(sid)

    async def list_fees(self, status: str | None = None, term: str | None = None, fee_type: str | None = None,
                        class_id: str | None = None, grade: int | None = None, overdue_only: bool = False,
                        sort: str = "due", limit: int = 50, offset: int = 0) -> Page[FeeRow]:
        """Fee records with student names. sort: 'due' (due date) or 'recent_payment'."""
        today = rules.today()
        scope = await self.classes.class_ids_for(class_id, grade)
        students = {s.student_id: s for s in await self.r.students.list(class_id=list(scope) if scope else None)}
        statuses = ["pending", "partial"] if status == "unpaid" else status
        rows = [f for f in await self.r.fees.list(status=statuses, fee_type=fee_type)
                if f.student_id in students and (not overdue_only or f.is_overdue(today))
                and (not term or rules.quarter_of(f.due_date) == term)]
        if sort == "recent_payment":
            rows = sorted((f for f in rows if f.paid_date), key=lambda f: (f.paid_date, f.fee_id), reverse=True)
        else:
            rows.sort(key=lambda f: (f.due_date, f.student_id, f.fee_type))
        items = [FeeRow(**f.model_dump(), student_name=students[f.student_id].full_name,
                        class_id=students[f.student_id].class_id) for f in rows[offset:offset + limit]]
        return Page(items=items, total=len(rows), limit=limit, offset=offset)
