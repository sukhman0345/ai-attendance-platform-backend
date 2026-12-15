import re
from collections import Counter

from app.core.exceptions import ConflictError, NotFoundError, ValidationFailedError
from app.core.security import Actor, Role
from app.repositories import Repositories
from app.schemas.academics import ClassSubject, ClassUpdate, SchoolClass, Subject
from app.schemas.views import ClassDetail, ClassSubjectView, ClassSummary, TeacherAssignment, TimetableView
from app.services.audit_service import AuditService, diff

CLASS_NAME = re.compile(r"^(?:class|grade|std\.?)?\s*c?\s*(\d{1,2})\s*[- ]?\s*([a-z])$", re.IGNORECASE)


def normalize_class_id(value: str) -> str:
    """'10A', '10-a', 'Class 10 A', 'c10a' -> 'C10A'. Unrecognised input is returned upper-cased."""
    m = CLASS_NAME.match(value.strip())
    return f"C{int(m.group(1)):02d}{m.group(2).upper()}" if m else value.strip().upper()


DAY_ORDER = {d: i for i, d in enumerate(["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"])}


class ClassService:
    def __init__(self, repos: Repositories, audit: AuditService) -> None:
        self.r = repos
        self.audit = audit

    # ------------------------------------------------------------ lookups
    async def get_class(self, class_id: str) -> SchoolClass:
        c = await self.r.classes.get(normalize_class_id(class_id))
        if not c:
            raise NotFoundError(f"Class {class_id} not found. Class IDs look like C10A (grade 10, section A).")
        return c

    async def get_subject(self, subject_id: str) -> Subject:
        s = await self.r.subjects.get(subject_id)
        if not s:
            raise NotFoundError(f"Subject {subject_id} not found")
        return s

    async def list_subjects(self) -> list[Subject]:
        return await self.r.subjects.list()

    async def class_ids_for(self, class_id: str | None = None, grade: int | None = None) -> set[str] | None:
        """Resolve a class/grade scope to class IDs; None means the whole school."""
        if class_id:
            return {(await self.get_class(class_id)).class_id}
        if grade is not None:
            classes = await self.r.classes.list(grade=grade)
            if not classes:
                raise NotFoundError(f"No classes found for grade {grade}")
            return {c.class_id for c in classes}
        return None

    async def _names(self) -> tuple[dict[str, str], dict[str, str]]:
        teachers = {t.teacher_id: t.full_name for t in await self.r.teachers.list()}
        subjects = {s.subject_id: s.name for s in await self.r.subjects.list()}
        return teachers, subjects

    # ------------------------------------------------------------ classes
    async def _summary(self, c: SchoolClass, counts: Counter, teachers: dict[str, str]) -> ClassSummary:
        return ClassSummary(
            class_id=c.class_id, name=c.name, grade=c.grade, section=c.section, stream=c.stream,
            room_no=c.room_no, class_teacher_id=c.class_teacher_id,
            class_teacher_name=teachers.get(c.class_teacher_id or ""),
            student_count=counts[c.class_id], capacity=c.capacity,
        )

    async def list_classes(self, grade: int | None = None) -> list[ClassSummary]:
        teachers, _ = await self._names()
        counts = Counter(s.class_id for s in await self.r.students.list(status="active"))
        classes = await self.r.classes.list(grade=grade)
        return [await self._summary(c, counts, teachers) for c in sorted(classes, key=lambda c: c.class_id)]

    async def class_detail(self, class_id: str) -> ClassDetail:
        c = await self.get_class(class_id)
        teachers, subjects = await self._names()
        counts = Counter(s.class_id for s in await self.r.students.list(status="active", class_id=c.class_id))
        summary = await self._summary(c, counts, teachers)
        cs = await self.r.class_subjects.list(class_id=c.class_id)
        return ClassDetail(**summary.model_dump(), subjects=[
            ClassSubjectView(class_subject_id=x.class_subject_id, subject_id=x.subject_id,
                             subject_name=subjects[x.subject_id], teacher_id=x.teacher_id,
                             teacher_name=teachers.get(x.teacher_id, x.teacher_id),
                             periods_per_week=x.periods_per_week)
            for x in cs
        ])

    async def class_students(self, class_id: str, status: str | None = "active"):
        c = await self.get_class(class_id)
        return sorted(await self.r.students.list(class_id=c.class_id, status=status), key=lambda s: s.roll_no)

    async def teachers_for(self, class_id: str | None = None, grade: int | None = None) -> list[TeacherAssignment]:
        """Class teachers and subject teachers for a class or a whole grade."""
        scope = await self.class_ids_for(class_id, grade)
        if scope is None:
            raise ValidationFailedError("Give a class_id or a grade")
        teachers = {t.teacher_id: t for t in await self.r.teachers.list()}
        subjects = {s.subject_id: s.name for s in await self.r.subjects.list()}
        out = []
        for c in sorted(await self.r.classes.list(class_id=list(scope)), key=lambda c: c.class_id):
            if c.class_teacher_id and (t := teachers.get(c.class_teacher_id)):
                out.append(TeacherAssignment(teacher_id=t.teacher_id, teacher_name=t.full_name, class_id=c.class_id,
                                             role="class teacher", phone=t.phone, email=t.email))
            for cs in await self.r.class_subjects.list(class_id=c.class_id):
                t = teachers[cs.teacher_id]
                out.append(TeacherAssignment(teacher_id=t.teacher_id, teacher_name=t.full_name, class_id=c.class_id,
                                             role="subject teacher", subject_name=subjects[cs.subject_id],
                                             phone=t.phone, email=t.email))
        return out

    async def update_class(self, class_id: str, data: ClassUpdate, actor: Actor) -> SchoolClass:
        actor.require(Role.ADMIN, action="change class settings")
        c = await self.get_class(class_id)
        changes = data.model_dump(exclude_unset=True)
        if "class_teacher_id" in changes and changes["class_teacher_id"]:
            tid = changes["class_teacher_id"]
            teacher = await self.r.teachers.get(tid)
            if not teacher or teacher.status != "active":
                raise NotFoundError(f"Active teacher {tid} not found")
            other = await self.r.classes.first(class_teacher_id=tid)
            if other and other.class_id != c.class_id:
                raise ConflictError(f"{teacher.full_name} is already class teacher of {other.name}")
        if "capacity" in changes:
            n = await self.r.students.count(class_id=c.class_id, status="active")
            if changes["capacity"] < n:
                raise ValidationFailedError(f"{c.name} already has {n} students")
        updated = await self.r.classes.update(c.class_id, changes)
        await self.audit.record(actor, "class", c.class_id, "update", diff(c, updated))
        return updated

    async def reassign_subject_teacher(self, class_subject_id: str, teacher_id: str, actor: Actor) -> ClassSubject:
        """Change who teaches a subject in a class, keeping the timetable consistent."""
        actor.require(Role.ADMIN, action="reassign subject teachers")
        cs = await self.r.class_subjects.get(class_subject_id)
        if not cs:
            raise NotFoundError(f"Class subject {class_subject_id} not found")
        new = await self.r.teachers.get(teacher_id)
        if not new or new.status != "active":
            raise NotFoundError(f"Active teacher {teacher_id} not found")
        if cs.teacher_id == teacher_id:
            return cs
        slots = await self.r.timetables.list(class_id=cs.class_id, subject_id=cs.subject_id)
        busy = {(e.day_of_week, e.period_no) for e in await self.r.timetables.list(teacher_id=teacher_id)}
        clashes = sorted({f"{e.day_of_week} P{e.period_no}" for e in slots if (e.day_of_week, e.period_no) in busy})
        if clashes:
            raise ConflictError(f"{new.full_name} already teaches another class in these periods", clashes)
        old_tid = cs.teacher_id
        updated = await self.r.class_subjects.update(cs.class_subject_id, {"teacher_id": teacher_id})
        await self.r.timetables.update_many({e.timetable_id: {"teacher_id": teacher_id} for e in slots})
        old = await self.r.teachers.get(old_tid)
        await self.r.teachers.update_many({
            old_tid: {"weekly_periods": max(0, old.weekly_periods - cs.periods_per_week)},
            teacher_id: {"weekly_periods": new.weekly_periods + cs.periods_per_week},
        })
        await self.audit.record(actor, "class_subject", cs.class_subject_id, "reassign_teacher",
                                {"teacher_id": [old_tid, teacher_id], "timetable_periods": len(slots)})
        return updated

    # ------------------------------------------------------------ timetable
    async def timetable(self, class_id: str | None = None, teacher_id: str | None = None,
                        day: str | None = None) -> list[TimetableView]:
        if not class_id and not teacher_id:
            raise ValidationFailedError("Give a class_id or a teacher_id")
        if class_id:
            class_id = (await self.get_class(class_id)).class_id
        if teacher_id and not await self.r.teachers.get(teacher_id):
            raise NotFoundError(f"Teacher {teacher_id} not found")
        teachers, subjects = await self._names()
        rows = await self.r.timetables.list(class_id=class_id, teacher_id=teacher_id,
                                             day_of_week=day.capitalize() if day else None)
        rows.sort(key=lambda e: (DAY_ORDER[e.day_of_week], e.period_no, e.class_id))
        return [TimetableView(day_of_week=e.day_of_week, period_no=e.period_no, start_time=e.start_time,
                              end_time=e.end_time, class_id=e.class_id, subject_name=subjects[e.subject_id],
                              teacher_id=e.teacher_id, teacher_name=teachers.get(e.teacher_id, e.teacher_id),
                              room_no=e.room_no) for e in rows]
