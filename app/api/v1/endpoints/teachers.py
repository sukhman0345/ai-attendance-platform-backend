from fastapi import APIRouter, Query, Response

from app.api.deps import ActorDep, ServicesDep
from app.schemas.common import Page
from app.schemas.people import Teacher, TeacherCreate, TeacherUpdate
from app.schemas.views import TeacherDetail, TimetableView

router = APIRouter(prefix="/teachers", tags=["Teachers"])


@router.get("", response_model=Page[Teacher])
async def list_teachers(svc: ServicesDep, subject_id: str | None = None,
                        status: str | None = Query("active", pattern="^(active|inactive)$"), search: str | None = None,
                        limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
    return await svc.teachers.list(subject_id, status, search, limit, offset)


@router.post("", response_model=Teacher, status_code=201)
async def create_teacher(data: TeacherCreate, svc: ServicesDep, actor: ActorDep):
    return await svc.teachers.create(data, actor)


@router.get("/{teacher_id}", response_model=TeacherDetail)
async def get_teacher(teacher_id: str, svc: ServicesDep):
    return await svc.teachers.detail(teacher_id)


@router.patch("/{teacher_id}", response_model=Teacher)
async def update_teacher(teacher_id: str, data: TeacherUpdate, svc: ServicesDep, actor: ActorDep):
    return await svc.teachers.update(teacher_id, data, actor)


@router.delete("/{teacher_id}", status_code=204)
async def delete_teacher(teacher_id: str, svc: ServicesDep, actor: ActorDep):
    await svc.teachers.delete(teacher_id, actor)
    return Response(status_code=204)


@router.get("/{teacher_id}/timetable", response_model=list[TimetableView])
async def teacher_timetable(teacher_id: str, svc: ServicesDep, day: str | None = None):
    return await svc.classes.timetable(teacher_id=teacher_id.upper(), day=day)
