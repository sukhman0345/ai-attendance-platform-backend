from fastapi import APIRouter

from app.api.deps import ActorDep, ServicesDep
from app.schemas.attendance import AttendanceRecord, AttendanceUpdate, ClassAttendanceMark, MarkAttendanceResult

router = APIRouter(prefix="/attendance", tags=["Attendance"])


@router.post("/mark", response_model=MarkAttendanceResult)
async def mark_attendance(data: ClassAttendanceMark, svc: ServicesDep, actor: ActorDep):
    """Mark (or correct) a class's attendance for one day. Re-marking updates existing records."""
    return await svc.attendance.mark_class(data, actor)


@router.patch("/{attendance_id}", response_model=AttendanceRecord)
async def update_attendance(attendance_id: str, data: AttendanceUpdate, svc: ServicesDep, actor: ActorDep):
    return await svc.attendance.update_record(attendance_id, data, actor)
