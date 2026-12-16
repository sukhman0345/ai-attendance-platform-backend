"""Attendance intelligence. All numbers are computed here from real records,
never by the language model."""

from collections import Counter, defaultdict

from app.repositories import Repositories
from app.schemas.views import (
    AtRiskStudent, ClassAttendanceStat, DailyAttendance, DecliningAttendance, FeeCollection, FrequentAbsentee,
    SchoolSummary, StudentAttendanceStat, TermCollection,
)
from app.services import rules
from app.services.attendance_service import AttendanceService, summarize
from app.services.class_service import ClassService
from app.services.exam_service import ExamService
from app.services.fee_service import FeeService

ATTENDED = {"present", "late"}


class AnalyticsService:
    def __init__(self, repos: Repositories, classes: ClassService, attendance: AttendanceService,
                 fees: FeeService, exams: ExamService) -> None:
        self.r = repos
        self.classes = classes
        self.attendance = attendance
        self.fees = fees
        self.exams = exams

    async def _students(self, class_id: str | None, grade: int | None):
        scope = await self.classes.class_ids_for(class_id, grade)
        return {s.student_id: s for s in await self.r.students.list(
            class_id=list(scope) if scope else None, status="active")}

    async def low_attendance(self, threshold: float = rules.LOW_ATTENDANCE_THRESHOLD, class_id: str | None = None,
                             grade: int | None = None, limit: int = 100) -> list[StudentAttendanceStat]:
        students = await self._students(class_id, grade)
        parents = {p.parent_id: p for p in await self.r.parents.list()}
        out = []
        for sid, recs in (await self.attendance.by_student(set(students))).items():
            summ = summarize(recs)
            if summ.attendance_pct < threshold:
                s, p = students[sid], parents[students[sid].parent_id]
                out.append(StudentAttendanceStat(
                    student_id=sid, student_name=s.full_name, class_id=s.class_id,
                    parent_name=f"{p.first_name} {p.last_name}", parent_phone=p.phone,
                    attendance_pct=summ.attendance_pct, days_attended=summ.present + summ.late,
                    days_absent=summ.absent + summ.excused, total_days=summ.total_days))
        return sorted(out, key=lambda x: (x.attendance_pct, x.student_id))[:limit]

    async def declining(self, recent_days: int = 20, min_drop: float = 15.0, class_id: str | None = None,
                        grade: int | None = None, limit: int = 100) -> list[DecliningAttendance]:
        """Compare the last `recent_days` school days with the days before them."""
        students = await self._students(class_id, grade)
        out = []
        for sid, recs in (await self.attendance.by_student(set(students))).items():
            earlier, recent = recs[:-recent_days], recs[-recent_days:]
            if len(earlier) < 5 or not recent:
                continue
            e = summarize(earlier).attendance_pct
            r = summarize(recent).attendance_pct
            if e - r >= min_drop:
                s = students[sid]
                out.append(DecliningAttendance(student_id=sid, student_name=s.full_name, class_id=s.class_id,
                                               earlier_pct=e, recent_pct=r, drop=round(e - r, 1)))
        return sorted(out, key=lambda x: -x.drop)[:limit]

    async def frequent_absentees(self, window_days: int = 20, min_absences: int = 5, class_id: str | None = None,
                                 grade: int | None = None, limit: int = 100) -> list[FrequentAbsentee]:
        students = await self._students(class_id, grade)
        out = []
        for sid, recs in (await self.attendance.by_student(set(students))).items():
            window = recs[-window_days:]
            absences = sum(r.status not in ATTENDED for r in window)
            longest = run = 0
            for r in recs:
                run = run + 1 if r.status not in ATTENDED else 0
                longest = max(longest, run)
            if absences >= min_absences:
                s = students[sid]
                out.append(FrequentAbsentee(student_id=sid, student_name=s.full_name, class_id=s.class_id,
                                            absences_in_window=absences, window_days=len(window),
                                            longest_absence_streak=longest, currently_absent_streak=run))
        return sorted(out, key=lambda x: (-x.absences_in_window, -x.currently_absent_streak))[:limit]

    async def class_overview(self, grade: int | None = None,
                             threshold: float = rules.LOW_ATTENDANCE_THRESHOLD) -> list[ClassAttendanceStat]:
        classes = await self.r.classes.list(grade=grade)
        students = await self._students(None, grade)
        by_student = await self.attendance.by_student(set(students))
        out = []
        for c in sorted(classes, key=lambda c: c.class_id):
            members = [sid for sid, s in students.items() if s.class_id == c.class_id]
            recs = [r for sid in members for r in by_student.get(sid, [])]
            below = sum(summarize(by_student.get(sid, [])).attendance_pct < threshold for sid in members)
            out.append(ClassAttendanceStat(class_id=c.class_id, class_name=c.name, students=len(members),
                                           attendance_pct=summarize(recs).attendance_pct, below_threshold=below))
        return out

    async def at_risk(self, attendance_threshold: float = rules.LOW_ATTENDANCE_THRESHOLD,
                      exam_threshold: float = 40.0, class_id: str | None = None, grade: int | None = None,
                      limit: int = 100) -> list[AtRiskStudent]:
        """Students flagged for low attendance, overdue fees and/or weak latest exam."""
        students = await self._students(class_id, grade)
        by_student = await self.attendance.by_student(set(students))
        overdue = {i.student_id: i.overdue_amount for i in
                   (await self.fees.pending(overdue_only=True, class_id=class_id, grade=grade, limit=10_000)).items}
        exam_name, pcts = await self.exams.latest_percentages()
        out = []
        for sid, s in students.items():
            att = summarize(by_student.get(sid, [])).attendance_pct
            reasons = []
            if att < attendance_threshold:
                reasons.append(f"attendance {att}%")
            if overdue.get(sid):
                reasons.append(f"overdue fees ₹{overdue[sid]}")
            if sid in pcts and pcts[sid] < exam_threshold:
                reasons.append(f"{pcts[sid]}% in {exam_name}")
            if reasons:
                out.append(AtRiskStudent(student_id=sid, student_name=s.full_name, class_id=s.class_id,
                                         attendance_pct=att, overdue_amount=overdue.get(sid, 0),
                                         latest_exam_percentage=pcts.get(sid), reasons=reasons))
        return sorted(out, key=lambda x: (-len(x.reasons), x.attendance_pct))[:limit]

    async def school_summary(self) -> SchoolSummary:
        today = rules.today()
        all_students = await self.r.students.list()
        active = {s.student_id for s in all_students if s.status == "active"}
        records = [r for r in await self.r.attendance.list() if r.student_id in active]
        latest = max((r.date for r in records), default=None)
        latest_recs = [r for r in records if r.date == latest]
        by_student = await self.attendance.by_student(active)
        below = sum(summarize(v).attendance_pct < rules.LOW_ATTENDANCE_THRESHOLD for v in by_student.values())
        pending = await self.fees.pending(overdue_only=True, limit=10_000)
        upcoming = [f"{e.name} ({e.start_date:%d %b %Y}, grades {e.applicable_grades})"
                    for e in await self.exams.list_exams(status="scheduled") if e.start_date >= today]
        statuses = Counter(s.status for s in all_students)
        return SchoolSummary(
            as_of=today, academic_year=rules.ACADEMIC_YEAR, active_students=statuses["active"],
            inactive_students=statuses["inactive"], teachers=await self.r.teachers.count(status="active"),
            classes=await self.r.classes.count(), parents=await self.r.parents.count(),
            overall_attendance_pct=summarize(records).attendance_pct, latest_attendance_date=latest,
            latest_day_attendance_pct=summarize(latest_recs).attendance_pct if latest_recs else None,
            students_below_attendance_threshold=below, attendance_threshold=rules.LOW_ATTENDANCE_THRESHOLD,
            students_with_overdue_fees=pending.total,
            total_overdue_amount=sum(i.overdue_amount for i in pending.items), upcoming_exams=upcoming,
        )

    async def daily_trend(self, days: int = 30, class_id: str | None = None,
                          grade: int | None = None) -> list[DailyAttendance]:
        """School (or class/grade) attendance per day for the last `days` school days."""
        students = await self._students(class_id, grade)
        by_day: dict = defaultdict(Counter)
        for r in await self.r.attendance.list(student_id=list(students)):
            by_day[r.date][r.status] += 1
        out = []
        for day in sorted(by_day)[-days:]:
            c = by_day[day]
            total = sum(c.values())
            out.append(DailyAttendance(date=day, present=c["present"], late=c["late"], absent=c["absent"],
                                       excused=c["excused"], total=total,
                                       attendance_pct=rules.attendance_pct(c["present"], c["late"], total)))
        return out

    async def fee_collection(self) -> FeeCollection:
        today = rules.today()
        active = {s.student_id for s in await self.r.students.list(status="active")}
        fees = [f for f in await self.r.fees.list(academic_year=rules.ACADEMIC_YEAR) if f.student_id in active]
        terms = []
        for term, due in rules.FEE_TERMS:
            rows = [f for f in fees if rules.quarter_of(f.due_date) == term]
            total, paid = sum(f.amount_due for f in rows), sum(f.amount_paid for f in rows)
            terms.append(TermCollection(
                term=term, due_date=due, total_due=total, collected=paid, outstanding=total - paid,
                overdue=sum(f.outstanding for f in rows if f.is_overdue(today)),
                collection_pct=round(paid / total * 100, 1) if total else 0.0))
        total, paid = sum(t.total_due for t in terms), sum(t.collected for t in terms)
        return FeeCollection(academic_year=rules.ACADEMIC_YEAR, total_due=total, collected=paid,
                             outstanding=total - paid, overdue=sum(t.overdue for t in terms),
                             collection_pct=round(paid / total * 100, 1) if total else 0.0, terms=terms)
