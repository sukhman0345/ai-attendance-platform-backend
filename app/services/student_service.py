from datetime import date

from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.security import Actor, Role
from app.repositories import Repositories
from app.schemas.academics import SchoolClass
from app.schemas.common import Page
from app.schemas.people import (
    STUDENT_CONTACT_FIELDS, Parent, ParentCreate, ParentUpdate, Student, StudentCreate, StudentUpdate,
)
from app.schemas.views import FeePlanOption, StudentProfile
from app.services import rules
from app.services.attendance_service import AttendanceService
from app.services.audit_service import AuditService, diff
from app.services.class_service import ClassService
from app.services.exam_service import ExamService
from app.services.fee_service import FeeService


class ParentService:
    def __init__(self, repos: Repositories, audit: AuditService) -> None:
        self.r = repos
        self.audit = audit

    async def get(self, parent_id: str) -> Parent:
        p = await self.r.parents.get(parent_id.upper())
        if not p:
            raise NotFoundError(f"Parent {parent_id} not found")
        return p

    async def children(self, parent_id: str) -> list[Student]:
        return await self.r.students.list(parent_id=(await self.get(parent_id)).parent_id)

    async def check_email_free(self, email: str | None) -> None:
        if email and (p := await self.r.parents.first(email=email.lower())):
            raise ConflictError(f"A parent with e-mail {email} already exists: {p.first_name} {p.last_name} "
                                f"({p.parent_id})")

    async def create(self, data: ParentCreate, actor: Actor) -> Parent:
        actor.require(Role.ADMIN, action="add parents")
        await self.check_email_free(data.email)
        payload = data.model_dump()
        payload["email"] = data.email.lower() if data.email else None
        parent = await self.r.parents.create(payload)
        await self.audit.record(actor, "parent", parent.parent_id, "create", parent.model_dump(mode="json"))
        return parent

    async def update(self, parent_id: str, data: ParentUpdate, actor: Actor) -> Parent:
        actor.require(Role.ADMIN, Role.TEACHER, action="update parent contact details")
        p = await self.get(parent_id)
        changes = data.model_dump(exclude_unset=True)
        if actor.role == Role.TEACHER and set(changes) - {"email", "phone", "alternate_phone", "address", "city"}:
            raise PermissionDeniedError("Teachers can only update a parent's contact details")
        if changes.get("email"):
            changes["email"] = changes["email"].lower()
            other = await self.r.parents.first(email=changes["email"])
            if other and other.parent_id != p.parent_id:
                raise ConflictError(f"E-mail {changes['email']} is already used by parent {other.parent_id}")
        updated = await self.r.parents.update(p.parent_id, changes)
        await self.audit.record(actor, "parent", p.parent_id, "update", diff(p, updated))
        return updated


class StudentService:
    def __init__(self, repos: Repositories, audit: AuditService, classes: ClassService, parents: ParentService,
                 attendance: AttendanceService, fees: FeeService, exams: ExamService) -> None:
        self.r = repos
        self.audit = audit
        self.classes = classes
        self.parents = parents
        self.attendance = attendance
        self.fees = fees
        self.exams = exams

    async def get(self, student_id: str) -> Student:
        s = await self.r.students.get(student_id.strip().upper())
        if not s:
            raise NotFoundError(f"Student {student_id} not found. Student IDs look like S0001; "
                                "search by name to find the ID.")
        return s

    async def list(self, class_id: str | None = None, grade: int | None = None, status: str | None = "active",
                   search: str | None = None, limit: int = 50, offset: int = 0,
                   sort: str = "class") -> Page[Student]:
        scope = await self.classes.class_ids_for(class_id, grade)
        rows = await self.r.students.list(class_id=list(scope) if scope else None, status=status)
        if search:
            terms = search.lower().split()
            rows = [s for s in rows if all(
                t in f"{s.full_name} {s.student_id} {s.admission_no}".lower() for t in terms)]
        if sort == "recent":
            rows.sort(key=lambda s: (s.admission_date, s.student_id), reverse=True)
        elif sort == "name":
            rows.sort(key=lambda s: (s.first_name, s.last_name))
        else:
            rows.sort(key=lambda s: (s.class_id, s.roll_no))
        return Page(items=rows[offset:offset + limit], total=len(rows), limit=limit, offset=offset)

    async def profile(self, student_id: str) -> StudentProfile:
        s = await self.get(student_id)
        c = await self.classes.get_class(s.class_id)
        teacher = await self.r.teachers.get(c.class_teacher_id or "")
        parent = await self.parents.get(s.parent_id)
        siblings = [f"{x.full_name} ({x.student_id}, {x.class_id})"
                    for x in await self.r.students.list(parent_id=s.parent_id) if x.student_id != s.student_id]
        exam_name, pcts = await self.exams.latest_percentages()
        return StudentProfile(
            student=s, class_name=c.name, class_teacher_name=teacher.full_name if teacher else None,
            parent=parent, siblings=siblings, attendance=await self.attendance.summary_for(s.student_id),
            fees=await self.fees.overview_for(s.student_id),
            latest_exam=exam_name if s.student_id in pcts else None,
            latest_exam_percentage=pcts.get(s.student_id),
        )

    async def _check_seat(self, class_id: str) -> None:
        c = await self.classes.get_class(class_id)
        if await self.r.students.count(class_id=c.class_id, status="active") >= c.capacity:
            raise ConflictError(f"{c.name} is full ({c.capacity} students)")

    async def _next_roll(self, class_id: str) -> int:
        return max((s.roll_no for s in await self.r.students.list(class_id=class_id)), default=0) + 1

    async def check_admission(self, data: StudentCreate, actor: Actor) -> tuple[SchoolClass, date, FeePlanOption]:
        """Everything that can refuse an admission, checked before anything is saved."""
        actor.require(Role.ADMIN, action="admit students")
        c = await self.classes.get_class(data.class_id)
        await self._check_seat(c.class_id)
        admitted = data.admission_date or rules.today()
        if data.date_of_birth >= admitted:
            raise ValidationFailedError("Date of birth must be before the admission date")
        age = (admitted - data.date_of_birth).days // 365
        if not (c.grade + 3 <= age <= c.grade + 8):
            raise ValidationFailedError(f"Age {age} is unusual for grade {c.grade}; check date_of_birth or class")
        if data.parent_id:
            await self.parents.get(data.parent_id)
        else:
            await self.parents.check_email_free(data.parent.email)
        return c, admitted, await self.fees.plan_option(c.grade, data.uses_transport, data.fee_plan, admitted)

    async def create(self, data: StudentCreate, actor: Actor) -> dict:
        """Admit a student: optional new parent, roll number, fee schedule, audit."""
        c, admitted, _ = await self.check_admission(data, actor)
        parent = (await self.parents.get(data.parent_id) if data.parent_id
                  else await self.parents.create(data.parent, actor))
        seq = len(await self.r.students.list()) + 1
        student = await self.r.students.create({
            "admission_no": f"ADM{admitted.year}{seq:04d}",
            "first_name": data.first_name, "last_name": data.last_name, "gender": data.gender,
            "date_of_birth": data.date_of_birth, "class_id": c.class_id, "roll_no": await self._next_roll(c.class_id),
            "parent_id": parent.parent_id, "email": data.email.lower() if data.email else None, "phone": data.phone,
            "address": data.address or parent.address, "admission_date": admitted,
            "uses_transport": data.uses_transport, "status": "active",
        })
        await self.audit.record(actor, "student", student.student_id, "create", student.model_dump(mode="json"))
        fees = await self.fees.create_schedule(student, c.grade, actor, data.fee_plan)
        return {"student": student, "parent": parent, "fees_created": [f.fee_id for f in fees]}

    async def update(self, student_id: str, data: StudentUpdate, actor: Actor) -> Student:
        actor.require(Role.ADMIN, Role.TEACHER, action="update students")
        s = await self.get(student_id)
        changes = data.model_dump(exclude_unset=True)
        if not changes:
            raise ValidationFailedError("Nothing to update")
        if actor.role == Role.TEACHER and set(changes) - STUDENT_CONTACT_FIELDS:
            raise PermissionDeniedError(
                f"Teachers can only update contact details ({', '.join(sorted(STUDENT_CONTACT_FIELDS))})")
        if changes.get("class_id"):
            changes["class_id"] = (await self.classes.get_class(changes["class_id"])).class_id
            if changes["class_id"] != s.class_id:
                await self._check_seat(changes["class_id"])
                changes["roll_no"] = await self._next_roll(changes["class_id"])
        if changes.get("email"):
            changes["email"] = changes["email"].lower()
        updated = await self.r.students.update(s.student_id, changes)
        await self.audit.record(actor, "student", s.student_id, "update", diff(s, updated))
        return updated

    async def delete(self, student_id: str, actor: Actor, hard: bool = False) -> dict:
        """Soft delete (status=inactive) by default; hard delete removes all related records."""
        actor.require(Role.ADMIN, action="remove students")
        s = await self.get(student_id)
        if not hard:
            if s.status == "inactive":
                return {"student_id": s.student_id, "action": "already inactive"}
            await self.r.students.update(s.student_id, {"status": "inactive"})
            await self.audit.record(actor, "student", s.student_id, "deactivate", {"status": ["active", "inactive"]})
            return {"student_id": s.student_id, "action": "deactivated"}
        removed = {
            "results": await self.r.results.delete_where(student_id=s.student_id),
            "payments": await self.r.payments.delete_where(student_id=s.student_id),
            "fees": await self.r.fees.delete_where(student_id=s.student_id),
            "attendance": await self.r.attendance.delete_where(student_id=s.student_id),
        }
        await self.r.students.delete(s.student_id)
        if not await self.r.students.first(parent_id=s.parent_id):
            await self.r.parents.delete(s.parent_id)
            removed["parent"] = s.parent_id
        await self.audit.record(actor, "student", s.student_id, "delete",
                                {"student": s.model_dump(mode="json"), "removed": removed})
        return {"student_id": s.student_id, "action": "deleted", "removed": removed}
