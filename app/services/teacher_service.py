from app.core.exceptions import ConflictError, NotFoundError
from app.core.security import Actor, Role
from app.repositories import Repositories
from app.schemas.academics import Subject
from app.schemas.common import Page
from app.schemas.people import Teacher, TeacherCreate, TeacherUpdate
from app.schemas.views import TeacherAssignment, TeacherDetail
from app.services import rules
from app.services.audit_service import AuditService, diff


class TeacherService:
    def __init__(self, repos: Repositories, audit: AuditService) -> None:
        self.r = repos
        self.audit = audit

    async def get(self, teacher_id: str) -> Teacher:
        t = await self.r.teachers.get(teacher_id.upper())
        if not t:
            raise NotFoundError(f"Teacher {teacher_id} not found")
        return t

    async def list(self, subject_id: str | None = None, status: str | None = "active",
                   search: str | None = None, limit: int = 50, offset: int = 0) -> Page[Teacher]:
        rows = await self.r.teachers.list(subject_id=subject_id, status=status)
        if search:
            q = search.lower()
            rows = [t for t in rows if q in t.full_name.lower() or q in t.teacher_id.lower() or q in t.email.lower()]
        return Page(items=rows[offset:offset + limit], total=len(rows), limit=limit, offset=offset)

    async def detail(self, teacher_id: str) -> TeacherDetail:
        t = await self.get(teacher_id)
        subjects = {s.subject_id: s.name for s in await self.r.subjects.list()}
        own = await self.r.classes.first(class_teacher_id=t.teacher_id)
        teaches = [
            TeacherAssignment(teacher_id=t.teacher_id, teacher_name=t.full_name, class_id=cs.class_id,
                              role="subject teacher", subject_name=subjects[cs.subject_id], phone=t.phone, email=t.email)
            for cs in sorted(await self.r.class_subjects.list(teacher_id=t.teacher_id), key=lambda x: x.class_id)
        ]
        return TeacherDetail(teacher=t, subject_name=subjects.get(t.subject_id, t.subject_id),
                             class_teacher_of=own.class_id if own else None, teaches=teaches)

    async def _check_unique_email(self, email: str, exclude: str | None = None) -> None:
        other = await self.r.teachers.first(email=email.lower())
        if other and other.teacher_id != exclude:
            raise ConflictError(f"E-mail {email} is already used by teacher {other.teacher_id}")

    async def check_new(self, data: TeacherCreate, actor: Actor) -> Subject:
        """Everything that can refuse a new teacher, checked before anything is saved."""
        actor.require(Role.ADMIN, action="add teachers")
        subject = await self.r.subjects.get(data.subject_id)
        if not subject:
            raise NotFoundError(f"Subject {data.subject_id} not found")
        await self._check_unique_email(data.email)
        return subject

    async def create(self, data: TeacherCreate, actor: Actor) -> Teacher:
        await self.check_new(data, actor)
        payload = data.model_dump()
        payload.update(email=data.email.lower(), date_of_joining=data.date_of_joining or rules.today(),
                       weekly_periods=0, status="active")
        teacher = await self.r.teachers.create(payload)
        await self.audit.record(actor, "teacher", teacher.teacher_id, "create", teacher.model_dump(mode="json"))
        return teacher

    async def update(self, teacher_id: str, data: TeacherUpdate, actor: Actor) -> Teacher:
        actor.require(Role.ADMIN, action="edit teacher records")
        t = await self.get(teacher_id)
        changes = data.model_dump(exclude_unset=True)
        if changes.get("email"):
            changes["email"] = changes["email"].lower()
            await self._check_unique_email(changes["email"], exclude=t.teacher_id)
        if changes.get("subject_id") and not await self.r.subjects.get(changes["subject_id"]):
            raise NotFoundError(f"Subject {changes['subject_id']} not found")
        if changes.get("status") == "inactive":
            await self._ensure_unassigned(t, "deactivate")
        updated = await self.r.teachers.update(t.teacher_id, changes)
        await self.audit.record(actor, "teacher", t.teacher_id, "update", diff(t, updated))
        return updated

    async def _ensure_unassigned(self, t: Teacher, verb: str) -> None:
        own = await self.r.classes.first(class_teacher_id=t.teacher_id)
        classes = await self.r.class_subjects.list(teacher_id=t.teacher_id)
        if own or classes:
            raise ConflictError(
                f"Cannot {verb} {t.full_name}: still assigned. Reassign first.",
                {"class_teacher_of": own.class_id if own else None,
                 "teaches": sorted({c.class_subject_id for c in classes})},
            )

    async def delete(self, teacher_id: str, actor: Actor) -> None:
        actor.require(Role.ADMIN, action="delete teachers")
        t = await self.get(teacher_id)
        await self._ensure_unassigned(t, "delete")
        if await self.r.attendance.first(marked_by=t.teacher_id):
            raise ConflictError(f"{t.full_name} has marked attendance records; set status to 'inactive' instead.")
        if account := await self.r.users.first(teacher_id=t.teacher_id):
            await self.r.users.delete(account.user_id)  # a sign-in account cannot outlive its teacher
            await self.audit.record(actor, "user", account.user_id, "delete", {"username": account.username})
        await self.r.teachers.delete(t.teacher_id)
        await self.audit.record(actor, "teacher", t.teacher_id, "delete", t.model_dump(mode="json"))
