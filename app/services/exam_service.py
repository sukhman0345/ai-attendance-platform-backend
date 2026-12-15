from collections import defaultdict

from app.core.exceptions import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.security import Actor, Role
from app.repositories import Repositories
from app.schemas.academics import Exam, Result, ResultCreate, ResultUpdate
from app.schemas.views import (
    ExamPerformance, ExamSummary, RankedStudent, StudentResults, SubjectAverage, SubjectMark, TopStudents,
)
from app.services import rules
from app.services.audit_service import AuditService, diff
from app.services.class_service import ClassService


def _pct(obtained: int, maximum: int) -> float:
    return round(obtained / maximum * 100, 1) if maximum else 0.0


class ExamService:
    def __init__(self, repos: Repositories, audit: AuditService, classes: ClassService) -> None:
        self.r = repos
        self.audit = audit
        self.classes = classes

    async def list_exams(self, status: str | None = None) -> list[Exam]:
        return sorted(await self.r.exams.list(status=status), key=lambda e: e.start_date)

    async def get_exam(self, exam_id: str | None) -> Exam:
        if not exam_id:  # default: most recent completed exam
            done = await self.list_exams(status="completed")
            if not done:
                raise NotFoundError("No completed exams yet")
            return done[-1]
        e = await self.r.exams.get(exam_id.upper())
        if not e:
            raise NotFoundError(f"Exam {exam_id} not found")
        return e

    async def student_results(self, student_id: str, exam_id: str | None = None) -> StudentResults:
        s = await self.r.students.get(student_id.upper())
        if not s:
            raise NotFoundError(f"Student {student_id} not found")
        subjects = {x.subject_id: x.name for x in await self.r.subjects.list()}
        exams = {e.exam_id: e for e in await self.r.exams.list()}
        by_exam: dict[str, list[Result]] = defaultdict(list)
        for r in await self.r.results.list(student_id=s.student_id, exam_id=exam_id.upper() if exam_id else None):
            by_exam[r.exam_id].append(r)
        out = []
        for eid in sorted(by_exam, key=lambda e: exams[e].start_date):
            rs = by_exam[eid]
            got, mx = sum(r.marks_obtained or 0 for r in rs), sum(r.max_marks for r in rs)
            out.append(ExamPerformance(
                exam_id=eid, exam_name=exams[eid].name, total_obtained=got, total_max=mx,
                percentage=_pct(got, mx), grade=rules.letter_grade(_pct(got, mx)),
                subjects=[SubjectMark(subject_id=r.subject_id, subject_name=subjects[r.subject_id],
                                      marks_obtained=r.marks_obtained, max_marks=r.max_marks, grade=r.grade)
                          for r in rs]))
        return StudentResults(student_id=s.student_id, student_name=s.full_name, class_id=s.class_id, exams=out)

    async def latest_percentages(self) -> tuple[str | None, dict[str, float]]:
        """Each student's overall % in the most recent completed exam."""
        try:
            exam = await self.get_exam(None)
        except NotFoundError:
            return None, {}
        totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for r in await self.r.results.list(exam_id=exam.exam_id):
            totals[r.student_id][0] += r.marks_obtained or 0
            totals[r.student_id][1] += r.max_marks
        return exam.name, {sid: _pct(g, m) for sid, (g, m) in totals.items()}

    async def top_students(self, exam_id: str | None = None, class_id: str | None = None, grade: int | None = None,
                           subject_id: str | None = None, limit: int = 10) -> TopStudents:
        exam = await self.get_exam(exam_id)
        scope = await self.classes.class_ids_for(class_id, grade)
        subject = await self.classes.get_subject(subject_id) if subject_id else None
        students = {s.student_id: s for s in await self.r.students.list(status="active")}
        totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for r in await self.r.results.list(exam_id=exam.exam_id, subject_id=subject_id,
                                           class_id=list(scope) if scope else None):
            if r.student_id in students:
                totals[r.student_id][0] += r.marks_obtained or 0
                totals[r.student_id][1] += r.max_marks
        ranked = sorted(totals.items(), key=lambda kv: (-_pct(*kv[1]), kv[0]))[:limit]
        scope_name = f"class {next(iter(scope))}" if class_id else f"grade {grade}" if grade is not None else "whole school"
        return TopStudents(exam=exam, scope=scope_name, subject_name=subject.name if subject else None, students=[
            RankedStudent(rank=i, student_id=sid, student_name=students[sid].full_name,
                          class_id=students[sid].class_id, marks_obtained=g, max_marks=m,
                          percentage=_pct(g, m), grade=rules.letter_grade(_pct(g, m)))
            for i, (sid, (g, m)) in enumerate(ranked, 1)])

    async def _check_teacher(self, actor: Actor, class_id: str, subject_id: str) -> None:
        actor.require(Role.ADMIN, Role.TEACHER, action="enter marks")
        if actor.role == Role.TEACHER and not await self.r.class_subjects.first(
                class_id=class_id, subject_id=subject_id, teacher_id=actor.user_id):
            raise PermissionDeniedError("You can only enter marks for subjects you teach in that class")

    async def create_result(self, data: ResultCreate, actor: Actor) -> Result:
        exam = await self.get_exam(data.exam_id)
        s = await self.r.students.get(data.student_id.upper())
        if not s or s.status != "active":
            raise NotFoundError(f"Active student {data.student_id} not found")
        await self._check_teacher(actor, s.class_id, data.subject_id)
        grade = (await self.r.classes.get(s.class_id)).grade
        if grade not in rules.grades_in(exam.applicable_grades):
            raise ValidationFailedError(f"{exam.name} is not held for grade {grade}")
        if not await self.r.class_subjects.first(class_id=s.class_id, subject_id=data.subject_id):
            raise ValidationFailedError(f"Subject {data.subject_id} is not taught in {s.class_id}")
        if await self.r.results.first(exam_id=exam.exam_id, student_id=s.student_id, subject_id=data.subject_id):
            raise ConflictError("A result already exists for this exam, student and subject; update it instead")
        if data.marks_obtained is not None and data.marks_obtained > exam.max_marks:
            raise ValidationFailedError(f"Marks cannot exceed {exam.max_marks}")
        absent = data.marks_obtained is None
        result = await self.r.results.create({
            "exam_id": exam.exam_id, "student_id": s.student_id, "class_id": s.class_id,
            "subject_id": data.subject_id, "max_marks": exam.max_marks, "marks_obtained": data.marks_obtained,
            "grade": "AB" if absent else rules.letter_grade(_pct(data.marks_obtained, exam.max_marks)),
            "remarks": data.remarks or ("Absent" if absent else None),
        })
        await self.audit.record(actor, "result", result.result_id, "create", result.model_dump(mode="json"))
        return result

    async def update_result(self, result_id: str, data: ResultUpdate, actor: Actor) -> Result:
        r = await self.r.results.get(result_id.upper())
        if not r:
            raise NotFoundError(f"Result {result_id} not found")
        await self._check_teacher(actor, r.class_id, r.subject_id)
        if data.absent:
            changes = {"marks_obtained": None, "grade": "AB", "remarks": data.remarks or "Absent"}
        elif data.marks_obtained is not None:
            if data.marks_obtained > r.max_marks:
                raise ValidationFailedError(f"Marks cannot exceed {r.max_marks}")
            changes = {"marks_obtained": data.marks_obtained,
                       "grade": rules.letter_grade(_pct(data.marks_obtained, r.max_marks)),
                       "remarks": data.remarks}
        elif data.remarks is not None:
            changes = {"remarks": data.remarks}
        else:
            raise ValidationFailedError("Nothing to update")
        updated = await self.r.results.update(r.result_id, changes)
        await self.audit.record(actor, "result", r.result_id, "update", diff(r, updated))
        return updated

    async def exam_summary(self, exam_id: str | None = None, class_id: str | None = None,
                           grade: int | None = None) -> ExamSummary:
        exam = await self.get_exam(exam_id)
        scope = await self.classes.class_ids_for(class_id, grade)
        subjects = {x.subject_id: x.name for x in await self.r.subjects.list()}
        active = {s.student_id for s in await self.r.students.list(status="active")}
        rows = [r for r in await self.r.results.list(exam_id=exam.exam_id, class_id=list(scope) if scope else None)
                if r.student_id in active]
        totals: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        by_subject: dict[str, list[float]] = defaultdict(list)
        for r in rows:
            totals[r.student_id][0] += r.marks_obtained or 0
            totals[r.student_id][1] += r.max_marks
            if r.marks_obtained is not None:
                by_subject[r.subject_id].append(_pct(r.marks_obtained, r.max_marks))
        pcts = [_pct(g, m) for g, m in totals.values()]
        dist = {g: 0 for g in ["A1", "A2", "B1", "B2", "C1", "C2", "D", "E"]}
        for p in pcts:
            dist[rules.letter_grade(p)] += 1
        scope_name = (f"class {next(iter(scope))}" if class_id else f"grade {grade}" if grade is not None
                      else "whole school")
        return ExamSummary(
            exam=exam, scope=scope_name, students=len(pcts), absent_papers=sum(r.marks_obtained is None for r in rows),
            average_pct=round(sum(pcts) / len(pcts), 1) if pcts else 0.0,
            pass_rate=round(sum(p >= rules.PASS_PERCENTAGE for p in pcts) / len(pcts) * 100, 1) if pcts else 0.0,
            highest_pct=max(pcts, default=0.0), lowest_pct=min(pcts, default=0.0), grade_distribution=dist,
            subjects=sorted((SubjectAverage(subject_id=sid, subject_name=subjects[sid],
                                            average_pct=round(sum(v) / len(v), 1),
                                            pass_rate=round(sum(x >= rules.PASS_PERCENTAGE for x in v) / len(v) * 100, 1))
                             for sid, v in by_subject.items()), key=lambda x: x.subject_name))
