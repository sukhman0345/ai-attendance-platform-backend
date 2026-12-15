from datetime import date

from fastapi import APIRouter, Query

from app.api.deps import ActorDep, ServicesDep
from app.schemas.common import Page
from app.schemas.people import Parent, ParentCreate, ParentUpdate, Student, StudentCreate, StudentUpdate
from app.schemas.views import (
    StudentAdmitted, StudentAttendance, StudentFees, StudentProfile, StudentRemoved, StudentResults,
)

router = APIRouter(tags=["Students & Parents"])


@router.get("/students", response_model=Page[Student])
async def list_students(svc: ServicesDep, class_id: str | None = None, grade: int | None = Query(None, ge=1, le=12),
                        status: str | None = Query("active", pattern="^(active|inactive)$"),
                        search: str | None = Query(None, description="Name, student ID or admission no."),
                        limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0),
                        sort: str = Query("class", pattern="^(class|name|recent)$",
                                          description="class (class, roll no), name, or recent (newest admissions)")):
    return await svc.students.list(class_id, grade, status, search, limit, offset, sort)


@router.post("/students", response_model=StudentAdmitted, status_code=201)
async def create_student(data: StudentCreate, svc: ServicesDep, actor: ActorDep):
    return await svc.students.create(data, actor)


@router.get("/students/{student_id}", response_model=StudentProfile)
async def get_student(student_id: str, svc: ServicesDep):
    return await svc.students.profile(student_id)


@router.patch("/students/{student_id}", response_model=Student)
async def update_student(student_id: str, data: StudentUpdate, svc: ServicesDep, actor: ActorDep):
    return await svc.students.update(student_id, data, actor)


@router.delete("/students/{student_id}", response_model=StudentRemoved)
async def delete_student(student_id: str, svc: ServicesDep, actor: ActorDep,
                         hard: bool = Query(False, description="Also delete attendance, fees and results")):
    return await svc.students.delete(student_id, actor, hard=hard)


@router.get("/students/{student_id}/attendance", response_model=StudentAttendance)
async def student_attendance(student_id: str, svc: ServicesDep, from_date: date | None = None,
                             to_date: date | None = None, include_records: bool = True):
    return await svc.attendance.student_attendance(student_id, from_date, to_date, include_records)


@router.get("/students/{student_id}/fees", response_model=StudentFees)
async def student_fees(student_id: str, svc: ServicesDep):
    return await svc.fees.student_fees(student_id)


@router.get("/students/{student_id}/results", response_model=StudentResults)
async def student_results(student_id: str, svc: ServicesDep, exam_id: str | None = None):
    return await svc.exams.student_results(student_id, exam_id)


@router.post("/parents", response_model=Parent, status_code=201)
async def create_parent(data: ParentCreate, svc: ServicesDep, actor: ActorDep):
    return await svc.parents.create(data, actor)


@router.get("/parents/{parent_id}")
async def get_parent(parent_id: str, svc: ServicesDep):
    return {"parent": await svc.parents.get(parent_id), "children": await svc.parents.children(parent_id)}


@router.patch("/parents/{parent_id}", response_model=Parent)
async def update_parent(parent_id: str, data: ParentUpdate, svc: ServicesDep, actor: ActorDep):
    return await svc.parents.update(parent_id, data, actor)
