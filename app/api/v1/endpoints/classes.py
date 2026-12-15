from datetime import date

from fastapi import APIRouter, Query
from pydantic import BaseModel

from app.api.deps import ActorDep, ServicesDep
from app.schemas.academics import ClassSubject, ClassUpdate, SchoolClass, Subject
from app.schemas.people import Student
from app.schemas.views import ClassDayAttendance, ClassDetail, ClassSummary, TeacherAssignment, TimetableView

router = APIRouter(tags=["Classes & Subjects"])


class TeacherReassign(BaseModel):
    teacher_id: str


@router.get("/classes", response_model=list[ClassSummary])
async def list_classes(svc: ServicesDep, grade: int | None = Query(None, ge=1, le=12)):
    return await svc.classes.list_classes(grade)


@router.get("/classes/teachers", response_model=list[TeacherAssignment])
async def teachers_for(svc: ServicesDep, grade: int | None = Query(None, ge=1, le=12), class_id: str | None = None):
    """Class teachers and subject teachers for a grade (e.g. 10) or one class."""
    return await svc.classes.teachers_for(class_id, grade)


@router.get("/classes/{class_id}", response_model=ClassDetail)
async def get_class(class_id: str, svc: ServicesDep):
    return await svc.classes.class_detail(class_id)


@router.patch("/classes/{class_id}", response_model=SchoolClass)
async def update_class(class_id: str, data: ClassUpdate, svc: ServicesDep, actor: ActorDep):
    return await svc.classes.update_class(class_id, data, actor)


@router.get("/classes/{class_id}/students", response_model=list[Student])
async def class_students(class_id: str, svc: ServicesDep):
    return await svc.classes.class_students(class_id)


@router.get("/classes/{class_id}/timetable", response_model=list[TimetableView])
async def class_timetable(class_id: str, svc: ServicesDep, day: str | None = None):
    return await svc.classes.timetable(class_id=class_id, day=day)


@router.get("/classes/{class_id}/attendance", response_model=ClassDayAttendance)
async def class_attendance(class_id: str, svc: ServicesDep,
                           on: date | None = Query(None, alias="date", description="Defaults to the latest marked day")):
    return await svc.attendance.class_day(class_id, on)


@router.get("/subjects", response_model=list[Subject])
async def list_subjects(svc: ServicesDep):
    return await svc.classes.list_subjects()


@router.patch("/class-subjects/{class_subject_id}", response_model=ClassSubject)
async def reassign_teacher(class_subject_id: str, data: TeacherReassign, svc: ServicesDep, actor: ActorDep):
    """Change the subject teacher; the timetable is updated and checked for clashes."""
    return await svc.classes.reassign_subject_teacher(class_subject_id, data.teacher_id.upper(), actor)
