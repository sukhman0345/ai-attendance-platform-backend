"""The chatbot's tools. Every tool calls an existing service, so the AI is held
to exactly the same validation, permissions and audit trail as the REST API."""

import datetime as dt
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.ai.tools.registry import Tool, ToolRegistry
from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.security import Actor, Role
from app.schemas.academics import ResultCreate, ResultUpdate
from app.schemas.attendance import AttendanceMark, AttendanceStatus, ClassAttendanceMark
from app.schemas.fee import Fee, FeePlan, FeeStructureSet, FeeType, PaymentCreate
from app.schemas.notification import CustomEmailRequest, EmailCategory
from app.schemas.common import Email, Gender, Name, Phone
from app.schemas.people import (
    STUDENT_CONTACT_FIELDS, Designation, ParentUpdate, StudentCreate, StudentUpdate, TeacherCreate,
)
from app.services import rules
from app.services.audit_service import diff
from app.services.container import Services
from app.services.fee_service import PLAN_LABELS

ADMIN_ONLY = (Role.ADMIN,)


# --------------------------------------------------------------------------- args
class Args(BaseModel):
    model_config = ConfigDict(extra="ignore", str_strip_whitespace=True)


ClassId = Field(None, description="Class like C10A (grade 10, section A). '10A' also works.")
GradeF = Field(None, ge=1, le=12, description="Whole grade, e.g. 10 for all Class 10 sections")
Limit = Field(25, ge=1, le=100)


class NoArgs(Args):
    pass


class StudentIdArgs(Args):
    student_id: str = Field(description="Student ID like S0001. Use search_students to find it from a name.")


class SearchStudentsArgs(Args):
    query: str | None = Field(None, description="Name (or part), student ID or admission number")
    class_id: str | None = ClassId
    grade: int | None = GradeF
    status: Literal["active", "inactive"] = "active"
    limit: int = Field(20, ge=1, le=100)


class StudentAttendanceArgs(StudentIdArgs):
    from_date: dt.date | None = None
    to_date: dt.date | None = None
    include_daily_records: bool = Field(False, description="True only if the user wants day-by-day detail")


class ClassDayArgs(Args):
    class_id: str = Field(description="Class like C10A")
    date: dt.date | None = Field(None, description="Defaults to the latest day with attendance")


class LowAttendanceArgs(Args):
    threshold: float = Field(rules.LOW_ATTENDANCE_THRESHOLD, ge=0, le=100)
    class_id: str | None = ClassId
    grade: int | None = GradeF
    limit: int = Limit


class DecliningArgs(Args):
    recent_days: int = Field(20, ge=5, le=60, description="Recent school days compared with the days before")
    min_drop: float = Field(15, ge=1, le=100, description="Minimum drop in percentage points")
    class_id: str | None = ClassId
    grade: int | None = GradeF
    limit: int = Limit


class AbsenteeArgs(Args):
    window_days: int = Field(20, ge=5, le=60)
    min_absences: int = Field(5, ge=1)
    class_id: str | None = ClassId
    grade: int | None = GradeF
    limit: int = Limit


class GradeArgs(Args):
    grade: int | None = GradeF


class AtRiskArgs(Args):
    attendance_threshold: float = Field(rules.LOW_ATTENDANCE_THRESHOLD, ge=0, le=100)
    exam_threshold: float = Field(40, ge=0, le=100)
    class_id: str | None = ClassId
    grade: int | None = GradeF
    limit: int = Limit


class PendingFeesArgs(Args):
    overdue_only: bool = Field(True, description="False also includes instalments not yet due")
    class_id: str | None = ClassId
    grade: int | None = GradeF
    min_amount: int = Field(0, ge=0)
    limit: int = Limit


class StudentResultsArgs(StudentIdArgs):
    exam_id: str | None = Field(None, description="e.g. EXM03; omit for all exams")


class TopStudentsArgs(Args):
    exam_id: str | None = Field(None, description="Omit for the latest completed exam")
    class_id: str | None = ClassId
    grade: int | None = GradeF
    subject: str | None = Field(None, description="Subject name, code or ID, e.g. Mathematics, MATH or SUB04")
    limit: int = Field(10, ge=1, le=50)


class ExamListArgs(Args):
    status: Literal["completed", "scheduled"] | None = None


class ClassIdArgs(Args):
    class_id: str = Field(description="Class like C10A")


class ClassOrGradeArgs(Args):
    class_id: str | None = ClassId
    grade: int | None = GradeF


class SearchTeachersArgs(Args):
    query: str | None = Field(None, description="Name, teacher ID or e-mail")
    subject: str | None = Field(None, description="Subject name, code or ID")
    limit: int = Field(25, ge=1, le=100)


class TeacherIdArgs(Args):
    teacher_id: str = Field(description="Teacher ID like T009")


class TimetableArgs(Args):
    class_id: str | None = ClassId
    teacher_id: str | None = None
    day: Literal["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"] | None = None


class ParentIdArgs(Args):
    parent_id: str = Field(description="Parent ID like P0001 (see a student's profile)")


class FeeStructureArgs(Args):
    class_id: str | None = ClassId
    grade: int | None = GradeF
    uses_transport: bool = Field(False, description="True to include the transport fee in the quote")


# write-tool args (unknown fields rejected)
class CreateStudentArgs(StudentCreate):
    """The form has defaults for these two; in a chat the user has to say them."""

    uses_transport: bool = Field(description="Does the student use school transport? Ask the user.")
    fee_plan: FeePlan = Field(description="How the fees will be paid; ask, offering the plans of get_fee_structure")


class CreateTeacherArgs(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    first_name: Name
    last_name: Name
    gender: Gender
    date_of_birth: dt.date
    email: Email
    phone: Phone
    subject: str = Field(description="Subject name, code or ID")
    designation: Designation = Field(description="PRT (primary), TGT (grades 6-10) or PGT (grades 11-12)")
    qualification: str = Field(min_length=2, max_length=100, description="e.g. M.Sc. B.Ed.")
    date_of_joining: dt.date | None = Field(None, description="Defaults to today")


class SetFeeStructureArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    grade: int = Field(ge=1, le=12)
    fee_type: FeeType
    quarterly_amount: int | None = Field(None, gt=0, description="Rupees per quarter; omit to keep the current one")
    monthly_amount: int | None = Field(None, gt=0, description=(
        "Rupees per month, as stated by the user (never calculated); omit to keep the current one"))


class SetFeePlanArgs(StudentIdArgs):
    plan: FeePlan


class UpdateStudentArgs(StudentUpdate):
    student_id: str = Field(description="Student ID like S0001")


class DeactivateStudentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: str
    reason: str | None = Field(None, description="Why, e.g. 'transferred to another school'")


class UpdateParentArgs(ParentUpdate):
    parent_id: str


class SetAttendanceArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: str
    date: dt.date
    status: AttendanceStatus
    remarks: str | None = None


class FeePaymentArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: str | None = Field(None, description="Pays this student's oldest unpaid instalments first. "
                                                     "Give this or fee_id.")
    fee_id: str | None = Field(None, description="Fee ID like F00123, to pay one particular instalment")
    amount: int = Field(gt=0, description="Rupees actually received, as stated by the user")
    payment_mode: str = Field(description="One of payment_methods from get_student_fees, chosen by the user")
    payment_received: bool = Field(description="True only if the user said the money has been received. False if it "
                                               "is promised, pending or failed, or if they have not said.")
    paid_date: dt.date | None = Field(None, description="Defaults to today")


class SetMarksArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")
    student_id: str
    exam_id: str
    subject: str = Field(description="Subject name, code or ID")
    marks_obtained: int | None = Field(None, ge=0, description="Omit / null if the student was absent")
    remarks: str | None = None


# --------------------------------------------------------------------------- helpers
async def resolve_subject(svc: Services, value: str | None) -> str | None:
    if not value:
        return None
    v = value.strip().lower()
    for s in await svc.classes.list_subjects():
        if v in (s.subject_id.lower(), s.code.lower(), s.name.lower()):
            return s.subject_id
    raise NotFoundError(f"Unknown subject '{value}'. Use list_subjects to see valid subjects.")


def _rs(amount: int) -> str:
    """Rupees with Indian digit grouping: 1234567 -> ₹12,34,567."""
    head, tail = divmod(amount, 1000)
    if not head:
        return f"₹{tail}"
    groups = []
    while head > 99:
        head, last = divmod(head, 100)
        groups.insert(0, f"{last:02d}")
    return "₹" + ",".join([str(head), *groups, f"{tail:03d}"])


# --------------------------------------------------------------------------- read handlers
async def h_search_students(svc, actor, a: SearchStudentsArgs):
    page = await svc.students.list(a.class_id, a.grade, a.status, a.query, a.limit, 0)
    return {"total": page.total, "showing": len(page.items), "students": [
        {"student_id": s.student_id, "name": s.full_name, "class_id": s.class_id, "roll_no": s.roll_no,
         "parent_id": s.parent_id, "status": s.status} for s in page.items]}


async def h_class_students(svc, actor, a: ClassIdArgs):
    rows = await svc.classes.class_students(a.class_id)
    return {"count": len(rows), "students": [
        {"student_id": s.student_id, "roll_no": s.roll_no, "name": s.full_name, "gender": s.gender} for s in rows]}


async def h_search_teachers(svc, actor, a: SearchTeachersArgs):
    page = await svc.teachers.list(await resolve_subject(svc, a.subject), "active", a.query, a.limit, 0)
    subjects = {s.subject_id: s.name for s in await svc.classes.list_subjects()}
    return {"total": page.total, "teachers": [
        {"teacher_id": t.teacher_id, "name": t.full_name, "subject": subjects.get(t.subject_id),
         "designation": t.designation, "phone": t.phone, "email": t.email} for t in page.items]}


async def h_top_students(svc, actor, a: TopStudentsArgs):
    return await svc.exams.top_students(a.exam_id, a.class_id, a.grade, await resolve_subject(svc, a.subject), a.limit)


async def h_parent(svc, actor, a: ParentIdArgs):
    children = await svc.parents.children(a.parent_id)
    return {"parent": await svc.parents.get(a.parent_id),
            "children": [{"student_id": s.student_id, "name": s.full_name, "class_id": s.class_id} for s in children]}


async def h_student_fees(svc, actor, a: StudentIdArgs):
    fees = await svc.fees.student_fees(a.student_id)
    return {**fees.model_dump(), "payment_methods": rules.payment_modes()}


async def h_fee_structure(svc, actor, a: FeeStructureArgs):
    grade = (await svc.classes.get_class(a.class_id)).grade if a.class_id else a.grade
    if grade:
        return await svc.fees.quote(grade, a.uses_transport)
    return {"academic_year": rules.ACADEMIC_YEAR, "payment_methods": rules.payment_modes(),
            "fees": [s.model_dump(include={"grade", "fee_type", "quarterly_amount", "monthly_amount"})
                     for s in await svc.fees.structures()]}


# --------------------------------------------------------------------------- write: students
async def p_create_student(svc: Services, actor: Actor, a: StudentCreate):
    c, admitted, plan = await svc.students.check_admission(a, actor)
    n = await svc.repos.students.count(class_id=c.class_id, status="active")
    parent = (f"existing parent {a.parent_id}: {(p := await svc.parents.get(a.parent_id)).first_name} {p.last_name}"
              if a.parent_id else f"new parent {a.parent.first_name} {a.parent.last_name} ({a.parent.relation})")
    return {"summary": f"Admit {a.first_name} {a.last_name} to {c.name} (seat {n + 1}/{c.capacity}), linked to {parent}. "
                       + (f"{len(plan.instalments)} fee instalment(s), {_rs(plan.total)} in total, will be created."
                          if plan.instalments else "No fee instalments are left to bill this year."),
            "replaces": "admission",
            "details": {
                "Student": f"{a.first_name} {a.last_name} ({a.gender})", "Date of birth": f"{a.date_of_birth:%d %b %Y}",
                "Class": c.name, "Admission date": f"{admitted:%d %b %Y}", "Parent": parent,
                **({"Parent phone": a.parent.phone, "Parent e-mail": a.parent.email or "not given",
                    "Address": a.address or f"{a.parent.address}, {a.parent.city}"} if a.parent else {}),
                "School transport": "Yes" if a.uses_transport else "No", "Payment plan": plan.label,
                "Instalments": ", ".join(f"{i.term} {_rs(i.amount)} (due {i.due_date:%d %b %Y})"
                                         for i in plan.instalments) or "none"}}


async def x_create_student(svc: Services, actor: Actor, a: StudentCreate):
    return await svc.students.create(a, actor)


async def _teacher(svc: Services, a: CreateTeacherArgs) -> TeacherCreate:
    return TeacherCreate(**a.model_dump(exclude={"subject"}), subject_id=await resolve_subject(svc, a.subject))


async def p_create_teacher(svc: Services, actor: Actor, a: CreateTeacherArgs):
    data = await _teacher(svc, a)
    subject = await svc.teachers.check_new(data, actor)
    return {"summary": f"Add {a.first_name} {a.last_name} as {a.designation} {subject.name} teacher",
            "replaces": "new teacher",
            "details": {"Name": f"{a.first_name} {a.last_name} ({a.gender})",
                        "Date of birth": f"{a.date_of_birth:%d %b %Y}", "E-mail": a.email, "Phone": a.phone,
                        "Subject": subject.name, "Designation": a.designation, "Qualification": a.qualification,
                        "Joining date": f"{a.date_of_joining or rules.today():%d %b %Y}"}}


async def x_create_teacher(svc: Services, actor: Actor, a: CreateTeacherArgs):
    return await svc.teachers.create(await _teacher(svc, a), actor)


async def p_update_student(svc: Services, actor: Actor, a: UpdateStudentArgs):
    s = await svc.students.get(a.student_id)
    changes = a.model_dump(exclude_unset=True, exclude={"student_id"})
    if not changes:
        raise ValidationFailedError("No changes given")
    if actor.role == Role.TEACHER and set(changes) - STUDENT_CONTACT_FIELDS:
        raise PermissionDeniedError(f"Teachers can only change {', '.join(sorted(STUDENT_CONTACT_FIELDS))}")
    if "class_id" in changes:
        changes["class_id"] = (await svc.classes.get_class(changes["class_id"])).class_id
    proposed = s.model_copy(update=changes)
    return {"summary": f"Update {s.full_name} ({s.student_id})", "changes": diff(s, proposed)}


async def x_update_student(svc: Services, actor: Actor, a: UpdateStudentArgs):
    data = StudentUpdate(**a.model_dump(exclude_unset=True, exclude={"student_id"}))
    return await svc.students.update(a.student_id, data, actor)


async def p_deactivate(svc: Services, actor: Actor, a: DeactivateStudentArgs):
    actor.require(Role.ADMIN, action="remove students")
    s = await svc.students.get(a.student_id)
    if s.status == "inactive":
        raise ConflictError(f"{s.full_name} is already inactive")
    return {"summary": f"Mark {s.full_name} ({s.student_id}, {s.class_id}) as inactive"
                       + (f" — {a.reason}" if a.reason else "") + ". History is kept.",
            "changes": {"status": ["active", "inactive"]}}


async def x_deactivate(svc: Services, actor: Actor, a: DeactivateStudentArgs):
    return await svc.students.delete(a.student_id, actor, hard=False)


async def p_update_parent(svc: Services, actor: Actor, a: UpdateParentArgs):
    p = await svc.parents.get(a.parent_id)
    changes = a.model_dump(exclude_unset=True, exclude={"parent_id"})
    if not changes:
        raise ValidationFailedError("No changes given")
    if actor.role == Role.TEACHER and set(changes) - {"email", "phone", "alternate_phone", "address", "city"}:
        raise PermissionDeniedError("Teachers can only update a parent's contact details")
    return {"summary": f"Update parent {p.first_name} {p.last_name} ({p.parent_id})",
            "changes": diff(p, p.model_copy(update=changes))}


async def x_update_parent(svc: Services, actor: Actor, a: UpdateParentArgs):
    return await svc.parents.update(a.parent_id, ParentUpdate(**a.model_dump(exclude_unset=True,
                                                                              exclude={"parent_id"})), actor)


# --------------------------------------------------------------------------- write: attendance
async def p_mark_class(svc: Services, actor: Actor, a: ClassAttendanceMark):
    c = await svc.classes.get_class(a.class_id)
    await svc.attendance.can_mark(actor, c.class_id)
    svc.attendance.check_markable(a.date)
    students = {s.student_id: s for s in await svc.classes.class_students(c.class_id)}
    final: dict[str, str] = {}
    for m in a.records:
        sid = m.student_id.upper()
        if sid not in students:
            raise ValidationFailedError(f"{m.student_id} is not an active student of {c.name}")
        final[sid] = m.status
    if a.default_status:
        for sid in students:
            final.setdefault(sid, a.default_status)
    if not final:
        raise ValidationFailedError("No students to mark: give records and/or default_status")
    existing = await svc.repos.attendance.count(class_id=c.class_id, date=a.date)
    counts: dict[str, int] = {}
    for st in final.values():
        counts[st] = counts.get(st, 0) + 1
    return {"summary": f"Mark attendance for {c.name} on {a.date:%A %d %b %Y}: "
                       + ", ".join(f"{v} {k}" for k, v in counts.items())
                       + (f" ({existing} existing records will be overwritten)" if existing else ""),
            "exceptions": [{"student_id": sid, "name": students[sid].full_name, "status": st}
                           for sid, st in final.items() if st != a.default_status],
            "unmarked_students": len(students) - len(final)}


async def x_mark_class(svc: Services, actor: Actor, a: ClassAttendanceMark):
    return await svc.attendance.mark_class(a, actor)


async def p_set_attendance(svc: Services, actor: Actor, a: SetAttendanceArgs):
    s = await svc.students.get(a.student_id)
    await svc.attendance.can_mark(actor, s.class_id)
    svc.attendance.check_markable(a.date)
    current = await svc.repos.attendance.first(student_id=s.student_id, date=a.date)
    return {"summary": f"Set {s.full_name} ({s.student_id}, {s.class_id}) to '{a.status}' on {a.date:%d %b %Y}"
                       + (f" (currently '{current.status}')" if current else " (not marked yet)"),
            "changes": {"status": [current.status if current else None, a.status]}}


async def x_set_attendance(svc: Services, actor: Actor, a: SetAttendanceArgs):
    s = await svc.students.get(a.student_id)
    return await svc.attendance.mark_class(ClassAttendanceMark(
        class_id=s.class_id, date=a.date,
        records=[AttendanceMark(student_id=s.student_id, status=a.status, remarks=a.remarks)]), actor)


# --------------------------------------------------------------------------- write: fees & marks
def _payment(a: FeePaymentArgs) -> PaymentCreate:
    if bool(a.fee_id) == bool(a.student_id):
        raise ValidationFailedError("Give either student_id or fee_id")
    if not a.payment_received:
        raise ValidationFailedError("Only money that has been received can be recorded. Ask the user whether it has "
                                    "been; a pending or failed payment is not recorded.")
    return PaymentCreate(amount=a.amount, payment_mode=a.payment_mode, paid_date=a.paid_date)


async def p_payment(svc: Services, actor: Actor, a: FeePaymentArgs):
    actor.require(Role.ADMIN, action="record fee payments")
    data = _payment(a)
    svc.fees.check_payment(data)
    s = await svc.students.get(a.student_id) if a.student_id else None
    parts: list[tuple[Fee, int]] = await svc.fees.allocate(a.amount, a.fee_id, s.student_id if s else None)
    s = s or await svc.students.get(parts[0][0].student_id)
    before = (await svc.fees.overview_for(s.student_id)).outstanding
    plans = dict.fromkeys(PLAN_LABELS[f.plan] for f, _ in parts)
    return {"summary": f"Record {_rs(a.amount)} ({a.payment_mode}) received for {s.full_name} ({s.student_id}). "
                       f"Outstanding goes from {_rs(before)} to {_rs(before - a.amount)}.",
            "replaces": s.student_id,
            "details": {"Student": f"{s.full_name} ({s.student_id}, {s.class_id})", "Amount received": _rs(a.amount),
                        "Method": a.payment_mode, "Date": f"{a.paid_date or rules.today():%d %b %Y}",
                        "Payment plan": ", ".join(plans),
                        "Used for": ", ".join(f"{f.term} {f.fee_type} {_rs(part)}"
                                              + ("" if part == f.outstanding else f" of {_rs(f.outstanding)}")
                                              for f, part in parts),
                        "Still outstanding": _rs(before - a.amount)}}


async def x_payment(svc: Services, actor: Actor, a: FeePaymentArgs):
    if a.student_id:
        return await svc.fees.record_student_payment(a.student_id, _payment(a), actor)
    return await svc.fees.record_payment(a.fee_id, _payment(a), actor)


async def _structure(svc: Services, a: SetFeeStructureArgs) -> tuple[FeeStructureSet, dict]:
    """The full new amounts, and the current ones; a missing amount keeps its current value."""
    current = next((s for s in await svc.fees.structures(a.grade) if s.fee_type == a.fee_type), None)
    old = {"quarterly_amount": current.quarterly_amount if current else None,
           "monthly_amount": current.monthly_amount if current else None}
    new = {k: getattr(a, k) or old[k] for k in old}
    if new["quarterly_amount"] is None:
        raise ValidationFailedError(f"No quarterly {a.fee_type.lower()} fee is set for grade {a.grade} yet; ask the "
                                    "user for the quarterly amount")
    if new == old:
        raise ValidationFailedError("These amounts are already set")
    return FeeStructureSet(grade=a.grade, fee_type=a.fee_type, **new), old


async def p_set_fee_structure(svc: Services, actor: Actor, a: SetFeeStructureArgs):
    actor.require(Role.ADMIN, action="change the fee structure")
    new, old = await _structure(svc, a)
    return {"summary": f"Set the grade {a.grade} {a.fee_type.lower()} fee. Used for admissions and plan changes from "
                       "now on; instalments already billed do not change.",
            "replaces": f"{a.grade} {a.fee_type}",
            "changes": {k: [v, getattr(new, k)] for k, v in old.items() if v != getattr(new, k)}}


async def x_set_fee_structure(svc: Services, actor: Actor, a: SetFeeStructureArgs):
    return await svc.fees.set_structure((await _structure(svc, a))[0], actor)


async def p_set_fee_plan(svc: Services, actor: Actor, a: SetFeePlanArgs):
    actor.require(Role.ADMIN, action="change a payment plan")
    change = await svc.fees.plan_change(a.student_id, a.plan)
    s = change.student
    return {"summary": f"Change {s.full_name} ({s.student_id}) to: {PLAN_LABELS[a.plan].lower()}. Only upcoming unpaid "
                       "instalments change.",
            "replaces": s.student_id,
            "details": {"Student": f"{s.full_name} ({s.student_id}, {s.class_id})", "New plan": PLAN_LABELS[a.plan],
                        **({"Instalments removed": ", ".join(f"{f.term} {f.fee_type} {_rs(f.amount_due)}"
                                                             for f in change.remove),
                            "Instalments added": ", ".join(f"{f['term']} {f['fee_type']} {_rs(f['amount_due'])}"
                                                           for f in change.add)} if change.add else {})}}


async def x_set_fee_plan(svc: Services, actor: Actor, a: SetFeePlanArgs):
    return await svc.fees.set_plan(a.student_id, a.plan, actor)


async def _existing_result(svc: Services, a: SetMarksArgs):
    s = await svc.students.get(a.student_id)
    exam = await svc.exams.get_exam(a.exam_id)
    subject_id = await resolve_subject(svc, a.subject)
    current = await svc.repos.results.first(exam_id=exam.exam_id, student_id=s.student_id, subject_id=subject_id)
    return s, exam, subject_id, current


async def p_set_marks(svc: Services, actor: Actor, a: SetMarksArgs):
    s, exam, subject_id, current = await _existing_result(svc, a)
    if actor.role == Role.TEACHER and not await svc.repos.class_subjects.first(
            class_id=s.class_id, subject_id=subject_id, teacher_id=actor.user_id):
        raise PermissionDeniedError("You can only enter marks for subjects you teach in that class")
    if a.marks_obtained is not None and a.marks_obtained > exam.max_marks:
        raise ValidationFailedError(f"Marks cannot exceed {exam.max_marks} for {exam.name}")
    new = "absent" if a.marks_obtained is None else f"{a.marks_obtained}/{exam.max_marks}"
    old = (("absent" if current.marks_obtained is None else f"{current.marks_obtained}/{current.max_marks}")
           if current else None)
    return {"summary": f"{'Change' if current else 'Enter'} {s.full_name}'s {a.subject} marks in {exam.name}"
                       + (f" from {old}" if old else "") + f" to {new}",
            "changes": {"marks": [old, new]}}


async def x_set_marks(svc: Services, actor: Actor, a: SetMarksArgs):
    s, exam, subject_id, current = await _existing_result(svc, a)
    if current:
        return await svc.exams.update_result(current.result_id, ResultUpdate(
            marks_obtained=a.marks_obtained, absent=a.marks_obtained is None, remarks=a.remarks), actor)
    return await svc.exams.create_result(ResultCreate(exam_id=exam.exam_id, student_id=s.student_id,
                                                      subject_id=subject_id, marks_obtained=a.marks_obtained,
                                                      remarks=a.remarks), actor)


# --------------------------------------------------------------------------- registry
class ParentEmailArgs(Args):
    student_id: str = Field(description="Student ID like S0001")
    note: str | None = Field(None, max_length=600, description=(
        "Optional short personal sentence or two from the teacher, e.g. asking for a meeting. Do not repeat "
        "attendance figures (the email already contains the real ones) and do not include links."))


class EmailHistoryArgs(Args):
    student_id: str | None = Field(None, description="Only emails about this student")
    limit: int = Field(20, ge=1, le=100)


class WarningReviewArgs(Args):
    class_id: str | None = ClassId
    include_all: bool = Field(False, description="Also list students who cannot be emailed today "
                                                 "(recently warned, skipped, or no parent email)")


async def h_warning_review(svc: Services, actor: Actor, a: WarningReviewArgs):
    review = await svc.notifications.review(actor, a.class_id)
    items = review.items if a.include_all else [i for i in review.items if i.status == "ready"]
    return {"as_of": review.as_of, "threshold": review.threshold, "counts": review.counts.model_dump(),
            "students": [i.model_dump(exclude={"parent_email", "days_attended"}) for i in items[:50]],
            "shown": min(len(items), 50), "note": "Nothing has been sent. Each warning needs the user's approval: "
            "use send_parent_attendance_email for one student at a time."}


class CustomParentEmailArgs(Args):
    student_id: str = Field(description="Student ID like S0001. The email goes to this student's parent at the "
                                        "parent's registered address.")
    category: EmailCategory = Field("general", description="What the email is about")
    subject: str = Field(min_length=5, max_length=150, description="Clear, specific subject line")
    body: str = Field(min_length=40, max_length=5000, description=(
        "Plain-text email starting with a greeting to the parent by name, using only facts from tool results. "
        "No signature (the system adds the sender's name and the school), no links, no placeholders."))


def _custom_request(a: CustomParentEmailArgs) -> CustomEmailRequest:
    return CustomEmailRequest(category=a.category, subject=a.subject, body=a.body)


async def p_custom_email(svc: Services, actor: Actor, a: CustomParentEmailArgs):
    d = await svc.notifications.draft_custom_email(a.student_id, _custom_request(a), actor)
    inactive = "" if d.student_status == "active" else f" (student is {d.student_status})"
    return {"summary": f"Email {d.parent_name}, {d.parent_relation.lower()} of {d.student_name} "
                       f"({d.class_id}{inactive}), about: {d.subject}",
            "recipient": {"parent_id": d.parent_id, "name": d.parent_name, "relation": d.parent_relation,
                          "email": d.to, "source": "parent's registered email address"},
            "email": {"to": f"{d.parent_name} <{d.to}>", "subject": d.subject, "body": d.body}}


async def x_custom_email(svc: Services, actor: Actor, a: CustomParentEmailArgs):
    n = await svc.notifications.send_custom_email(a.student_id, _custom_request(a), actor)
    return {"notification_id": n.notification_id, "sent_to": n.recipient, "subject": n.subject}


async def p_parent_email(svc: Services, actor: Actor, a: ParentEmailArgs):
    d = await svc.notifications.preview_attendance_warning(a.student_id, actor, a.note)
    return {"summary": f"Email {d.parent_name} ({d.to}) about {d.student_name}'s attendance "
                       f"({d.attendance.attendance_pct}%)",
            "email": {"to": d.to, "subject": d.subject, "body": d.body}}


async def x_parent_email(svc: Services, actor: Actor, a: ParentEmailArgs):
    n = await svc.notifications.send_attendance_warning(a.student_id, actor, a.note)
    return {"notification_id": n.notification_id, "status": n.status, "to": n.recipient, "subject": n.subject}


async def h_email_history(svc: Services, actor: Actor, a: EmailHistoryArgs):
    rows = await svc.notifications.history(a.student_id, a.limit)
    return [n.model_dump(exclude={"body"}) for n in rows]


def build_registry() -> ToolRegistry:
    return ToolRegistry([
        # ---- overview & students
        Tool("get_school_summary", "Headline numbers: enrolled students, teachers, classes, overall attendance, "
             "students below the attendance threshold, overdue fees, upcoming exams.", NoArgs,
             lambda svc, actor, a: svc.analytics.school_summary()),
        Tool("search_students", "Find students by name, ID or admission number, and/or list students in a class "
             "or grade. Use this first whenever the user names a student.", SearchStudentsArgs, h_search_students),
        Tool("get_student_profile", "Full profile of one student: details, class, class teacher, parent contact, "
             "siblings, attendance summary, fee summary, latest exam %.", StudentIdArgs,
             lambda svc, actor, a: svc.students.profile(a.student_id)),
        Tool("get_parent_details", "A parent's contact details and their children.", ParentIdArgs, h_parent),
        # ---- attendance
        Tool("get_student_attendance", "Attendance summary (and optionally daily records) for one student, "
             "optionally between two dates.", StudentAttendanceArgs,
             lambda svc, actor, a: svc.attendance.student_attendance(a.student_id, a.from_date, a.to_date,
                                                                     a.include_daily_records)),
        Tool("get_class_attendance_on_date", "Who was present/absent in a class on one day.", ClassDayArgs,
             lambda svc, actor, a: svc.attendance.class_day(a.class_id, a.date)),
        Tool("get_low_attendance_students", "Students whose attendance % is below a threshold (default 75%), "
             "lowest first, with parent phone.", LowAttendanceArgs,
             lambda svc, actor, a: svc.analytics.low_attendance(a.threshold, a.class_id, a.grade, a.limit)),
        Tool("get_declining_attendance", "Students whose recent attendance dropped compared with earlier in the term.",
             DecliningArgs, lambda svc, actor, a: svc.analytics.declining(a.recent_days, a.min_drop, a.class_id,
                                                                          a.grade, a.limit)),
        Tool("get_frequent_absentees", "Students with many absences in the last N school days, with absence streaks.",
             AbsenteeArgs, lambda svc, actor, a: svc.analytics.frequent_absentees(
                 a.window_days, a.min_absences, a.class_id, a.grade, a.limit)),
        Tool("get_class_attendance_overview", "Attendance % per class (optionally for one grade).", GradeArgs,
             lambda svc, actor, a: svc.analytics.class_overview(a.grade)),
        Tool("get_at_risk_students", "Students flagged for low attendance, overdue fees and/or a weak latest exam.",
             AtRiskArgs, lambda svc, actor, a: svc.analytics.at_risk(a.attendance_threshold, a.exam_threshold,
                                                                     a.class_id, a.grade, a.limit)),
        # ---- fees
        Tool("get_pending_fees", "Students with unpaid fees (overdue by default), largest amount first, with parent "
             "contact.", PendingFeesArgs, lambda svc, actor, a: svc.fees.pending(
                 a.overdue_only, a.class_id, a.grade, a.min_amount, a.limit, 0)),
        Tool("get_student_fees", "One student's fee instalments with fee IDs, paid and outstanding amounts, payment "
             "plan, every payment received, and the school's payment methods.", StudentIdArgs, h_student_fees),
        Tool("get_fee_structure", "Configured fees. With a class or grade: its charges, the yearly total, what a "
             "student joining today pays on each payment plan (full year, quarterly, monthly), which plans are "
             "available, and the payment methods. Without: the amounts of every grade.", FeeStructureArgs,
             h_fee_structure),
        # ---- exams
        Tool("list_exams", "Exams of the year with dates, max marks and status.", ExamListArgs,
             lambda svc, actor, a: svc.exams.list_exams(a.status)),
        Tool("get_student_results", "A student's marks per exam and subject, with totals and grades.",
             StudentResultsArgs, lambda svc, actor, a: svc.exams.student_results(a.student_id, a.exam_id)),
        Tool("get_top_students", "Highest-scoring students in an exam for a class, grade or the school, overall or "
             "in one subject.", TopStudentsArgs, h_top_students),
        # ---- classes, teachers, timetable
        Tool("list_classes", "All classes (optionally one grade) with class teacher and student count.", GradeArgs,
             lambda svc, actor, a: svc.classes.list_classes(a.grade)),
        Tool("get_class_details", "One class: class teacher, room, and every subject with its teacher.", ClassIdArgs,
             lambda svc, actor, a: svc.classes.class_detail(a.class_id)),
        Tool("get_class_students", "Roster of a class (roll numbers and names).", ClassIdArgs, h_class_students),
        Tool("get_class_teachers", "Class teachers and subject teachers for one class or a whole grade.",
             ClassOrGradeArgs, lambda svc, actor, a: svc.classes.teachers_for(a.class_id, a.grade)),
        Tool("search_teachers", "Find teachers by name or subject.", SearchTeachersArgs, h_search_teachers),
        Tool("get_teacher_details", "One teacher: subject, designation, class-teacher role and classes taught.",
             TeacherIdArgs, lambda svc, actor, a: svc.teachers.detail(a.teacher_id)),
        Tool("get_timetable", "Weekly timetable of a class or a teacher, optionally for one day.", TimetableArgs,
             lambda svc, actor, a: svc.classes.timetable(a.class_id, a.teacher_id.upper() if a.teacher_id else None,
                                                         a.day)),
        Tool("list_subjects", "All subjects with IDs and codes.", NoArgs,
             lambda svc, actor, a: svc.classes.list_subjects()),
        # ---- writes (require user confirmation)
        Tool("create_student", "Admit a new student. Give parent_id for an existing parent, or a new `parent` "
             "object. Requires confirmation.", CreateStudentArgs, x_create_student, write=True, roles=ADMIN_ONLY,
             preview=p_create_student),
        Tool("create_teacher", "Add a new teacher. Requires confirmation.", CreateTeacherArgs, x_create_teacher,
             write=True, roles=ADMIN_ONLY, preview=p_create_teacher),
        Tool("update_student", "Change a student's details (only the fields to change). Teachers may change only "
             "email, phone and address. Requires confirmation.", UpdateStudentArgs, x_update_student, write=True,
             preview=p_update_student),
        Tool("deactivate_student", "Mark a student inactive (left/transferred); history is kept. Requires "
             "confirmation.", DeactivateStudentArgs, x_deactivate, write=True, roles=ADMIN_ONLY,
             preview=p_deactivate),
        Tool("update_parent_contact", "Change a parent's contact details. Requires confirmation.", UpdateParentArgs,
             x_update_parent, write=True, preview=p_update_parent),
        Tool("mark_class_attendance", "Mark a class's attendance for a day. Use default_status (e.g. 'present') for "
             "everyone not listed in records. Requires confirmation.", ClassAttendanceMark, x_mark_class,
             write=True, preview=p_mark_class),
        Tool("set_student_attendance", "Set or correct one student's attendance on one day. Requires confirmation.",
             SetAttendanceArgs, x_set_attendance, write=True, preview=p_set_attendance),
        Tool("record_fee_payment", "Record money the school has received for a student's fees, in full or in "
             "part. Look the student up with get_student_fees first. Requires confirmation.", FeePaymentArgs, x_payment, write=True, roles=ADMIN_ONLY, preview=p_payment),
        Tool("set_fee_plan", "Change how a student pays the upcoming unpaid fees: full year, quarterly or monthly. "
             "Records no payment. Requires confirmation.", SetFeePlanArgs, x_set_fee_plan, write=True,
             roles=ADMIN_ONLY, preview=p_set_fee_plan),
        Tool("set_fee_structure", "Configure a grade's tuition or transport fee with the amounts the user states. "
             "Requires confirmation.", SetFeeStructureArgs, x_set_fee_structure, write=True, roles=ADMIN_ONLY,
             preview=p_set_fee_structure),
        Tool("set_exam_marks", "Enter or correct a student's marks for one subject in one exam. Requires "
             "confirmation.", SetMarksArgs, x_set_marks, write=True, preview=p_set_marks),
        # ---- parent communication (Email MCP)
        Tool("send_parent_attendance_email", "Email a student's parent an attendance warning (only for students "
             "below the attendance threshold). The email is generated from the real attendance records; you may "
             "add a short personal note. Shows the full email for approval; it is sent only after the user "
             "confirms.", ParentEmailArgs, x_parent_email, write=True, preview=p_parent_email),
        Tool("get_parent_email_history", "Emails already sent to parents (newest first), optionally for one "
             "student. Check this before proposing a new warning.", EmailHistoryArgs, h_email_history),
        Tool("send_custom_parent_email", "Write and send a custom email to a student's parent about any school "
             "matter (behaviour, academic performance, books, subjects, attendance, fees, achievements, events, "
             "health...). You write the subject and body from facts you looked up; the recipient is the parent's "
             "registered address. Shows the admin the exact email and recipient; it is sent only after they "
             "confirm. Admins only.", CustomParentEmailArgs, x_custom_email, write=True, roles=ADMIN_ONLY,
             preview=p_custom_email),
        Tool("list_attendance_warnings_to_review", "Today's review list of parent attendance warnings: students "
             "below the attendance threshold whose parent can be emailed now ('ready'), with who dropped below "
             "on the latest school day ('newly_below'). Teachers see only their classes. Sends nothing.",
             WarningReviewArgs, h_warning_review),
    ])
