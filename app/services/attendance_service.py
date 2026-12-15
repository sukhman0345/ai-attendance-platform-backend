from collections import Counter, defaultdict
from collections.abc import Iterable
from datetime import date

from app.core.exceptions import NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.security import Actor, Role
from app.repositories import Repositories
from app.schemas.attendance import (
    AttendanceRecord, AttendanceSummary, AttendanceUpdate, ClassAttendanceMark, MarkAttendanceResult,
)
from app.schemas.views import ClassDayAttendance, DayAttendanceRow, StudentAttendance
from app.services import rules
from app.services.audit_service import AuditService, diff
from app.services.class_service import ClassService


def summarize(records: Iterable[AttendanceRecord]) -> AttendanceSummary:
    c = Counter(r.status for r in records)
    total = sum(c.values())
    return AttendanceSummary(total_days=total, present=c["present"], late=c["late"], absent=c["absent"],
                             excused=c["excused"], attendance_pct=rules.attendance_pct(c["present"], c["late"], total))


class AttendanceService:
    def __init__(self, repos: Repositories, audit: AuditService, classes: ClassService) -> None:
        self.r = repos
        self.audit = audit
        self.classes = classes

    async def by_student(self, student_ids: set[str] | None = None) -> dict[str, list[AttendanceRecord]]:
        """All records grouped by student, sorted by date (used by analytics)."""
        rows = await self.r.attendance.list(student_id=list(student_ids) if student_ids is not None else None)
        grouped: dict[str, list[AttendanceRecord]] = defaultdict(list)
        for r in rows:
            grouped[r.student_id].append(r)
        for recs in grouped.values():
            recs.sort(key=lambda r: r.date)
        return grouped

    async def summary_for(self, student_id: str) -> AttendanceSummary:
        return summarize(await self.r.attendance.list(student_id=student_id))

    async def student_attendance(self, student_id: str, from_date: date | None = None,
                                 to_date: date | None = None, include_records: bool = True) -> StudentAttendance:
        s = await self.r.students.get(student_id.upper())
        if not s:
            raise NotFoundError(f"Student {student_id} not found")
        recs = [r for r in await self.r.attendance.list(student_id=s.student_id)
                if (not from_date or r.date >= from_date) and (not to_date or r.date <= to_date)]
        recs.sort(key=lambda r: r.date)
        return StudentAttendance(student_id=s.student_id, student_name=s.full_name, class_id=s.class_id,
                                 from_date=from_date, to_date=to_date, summary=summarize(recs),
                                 records=recs if include_records else [])

    async def latest_date(self) -> date | None:
        rows = await self.r.attendance.list()
        return max((r.date for r in rows), default=None)

    async def class_day(self, class_id: str, on: date | None = None) -> ClassDayAttendance:
        c = await self.classes.get_class(class_id)
        on = on or await self.latest_date() or rules.today()
        students = sorted(await self.r.students.list(class_id=c.class_id, status="active"), key=lambda s: s.roll_no)
        recs = {r.student_id: r for r in await self.r.attendance.list(class_id=c.class_id, date=on)}
        rows = [DayAttendanceRow(student_id=s.student_id, student_name=s.full_name, roll_no=s.roll_no,
                                 status=recs[s.student_id].status if s.student_id in recs else None,
                                 remarks=recs[s.student_id].remarks if s.student_id in recs else None)
                for s in students]
        counts = Counter(r.status or "not_marked" for r in rows)
        marked = sum(v for k, v in counts.items() if k != "not_marked")
        pct = rules.attendance_pct(counts["present"], counts["late"], marked) if marked else None
        return ClassDayAttendance(class_id=c.class_id, date=on, counts=dict(counts), attendance_pct=pct, rows=rows)

    @staticmethod
    def check_markable(day: date) -> None:
        if day > rules.today():
            raise ValidationFailedError("Attendance cannot be marked for a future date")
        if day.weekday() not in rules.SCHOOL_DAYS:
            raise ValidationFailedError(f"{day:%A %d %b %Y} is not a school day")

    async def can_mark(self, actor: Actor, class_id: str) -> None:
        actor.require(Role.ADMIN, Role.TEACHER, action="mark attendance")
        if actor.role == Role.TEACHER and not await self._teaches(actor.user_id, class_id):
            raise PermissionDeniedError(f"You do not teach class {class_id}")

    async def _marked_by(self, actor: Actor, class_teacher_id: str | None) -> str:
        if await self.r.teachers.get(actor.user_id):
            return actor.user_id
        if class_teacher_id:
            return class_teacher_id
        raise ValidationFailedError("Could not determine the teacher marking attendance")

    async def mark_class(self, data: ClassAttendanceMark, actor: Actor) -> MarkAttendanceResult:
        c = await self.classes.get_class(data.class_id)
        await self.can_mark(actor, c.class_id)
        self.check_markable(data.date)
        students = {s.student_id: s for s in await self.r.students.list(class_id=c.class_id, status="active")}
        wanted: dict[str, tuple[str, str | None]] = {}
        for m in data.records:
            sid = m.student_id.upper()
            if sid not in students:
                raise ValidationFailedError(f"Student {m.student_id} is not an active student of {c.name}")
            wanted[sid] = (m.status, m.remarks)
        if data.default_status:
            for sid in students:
                wanted.setdefault(sid, (data.default_status, None))
        if not wanted:
            raise ValidationFailedError("No students to mark: give records and/or default_status")

        marked_by = await self._marked_by(actor, c.class_teacher_id)
        existing = {r.student_id: r for r in await self.r.attendance.list(class_id=c.class_id, date=data.date)}
        to_update = {existing[sid].attendance_id: {"status": st, "remarks": rm, "marked_by": marked_by}
                     for sid, (st, rm) in wanted.items()
                     if sid in existing and (existing[sid].status, existing[sid].remarks) != (st, rm)}
        to_create = [{"student_id": sid, "class_id": c.class_id, "date": data.date, "status": st,
                      "remarks": rm, "marked_by": marked_by}
                     for sid, (st, rm) in wanted.items() if sid not in existing]
        created = await self.r.attendance.create_many(to_create)
        await self.r.attendance.update_many(to_update)
        summary = dict(Counter(st for st, _ in wanted.values()))
        await self.audit.record(actor, "attendance", f"{c.class_id}:{data.date}", "mark",
                                {"created": len(created), "updated": len(to_update), "summary": summary})
        return MarkAttendanceResult(class_id=c.class_id, date=data.date, created=len(created),
                                    updated=len(to_update), summary=summary)

    async def update_record(self, attendance_id: str, data: AttendanceUpdate, actor: Actor) -> AttendanceRecord:
        actor.require(Role.ADMIN, Role.TEACHER, action="edit attendance")
        rec = await self.r.attendance.get(attendance_id)
        if not rec:
            raise NotFoundError(f"Attendance record {attendance_id} not found")
        if actor.role == Role.TEACHER and not await self._teaches(actor.user_id, rec.class_id):
            raise PermissionDeniedError("You do not teach this class")
        updated = await self.r.attendance.update(rec.attendance_id, data.model_dump(exclude_unset=True))
        await self.audit.record(actor, "attendance", rec.attendance_id, "update", diff(rec, updated))
        return updated

    async def _teaches(self, teacher_id: str, class_id: str) -> bool:
        c = await self.r.classes.get(class_id)
        if c and c.class_teacher_id == teacher_id:
            return True
        return bool(await self.r.class_subjects.first(class_id=class_id, teacher_id=teacher_id))
