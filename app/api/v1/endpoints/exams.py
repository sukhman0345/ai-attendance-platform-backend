from fastapi import APIRouter, Query

from app.api.deps import ActorDep, ServicesDep
from app.schemas.academics import Exam, Result, ResultCreate, ResultUpdate
from app.schemas.views import ExamSummary, TopStudents

router = APIRouter(tags=["Exams & Results"])


@router.get("/exams", response_model=list[Exam])
async def list_exams(svc: ServicesDep, status: str | None = Query(None, pattern="^(completed|scheduled)$")):
    return await svc.exams.list_exams(status)


@router.get("/exams/top-students", response_model=TopStudents)
async def top_students(svc: ServicesDep, exam_id: str | None = Query(None, description="Default: latest completed"),
                       class_id: str | None = None, grade: int | None = Query(None, ge=1, le=12),
                       subject_id: str | None = None, limit: int = Query(10, ge=1, le=100)):
    return await svc.exams.top_students(exam_id, class_id, grade, subject_id, limit)


@router.get("/exams/summary", response_model=ExamSummary)
async def exam_summary(svc: ServicesDep, exam_id: str | None = Query(None, description="Default: latest completed"),
                       class_id: str | None = None, grade: int | None = Query(None, ge=1, le=12)):
    """Average, pass rate, grade distribution and subject averages for an exam."""
    return await svc.exams.exam_summary(exam_id, class_id, grade)


@router.post("/results", response_model=Result, status_code=201)
async def create_result(data: ResultCreate, svc: ServicesDep, actor: ActorDep):
    return await svc.exams.create_result(data, actor)


@router.patch("/results/{result_id}", response_model=Result)
async def update_result(result_id: str, data: ResultUpdate, svc: ServicesDep, actor: ActorDep):
    return await svc.exams.update_result(result_id, data, actor)
