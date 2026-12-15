from fastapi import APIRouter, Query

from app.api.deps import ActorDep, ServicesDep
from app.core.security import Role
from app.schemas.audit import AuditLog
from app.schemas.views import (
    AtRiskStudent, ClassAttendanceStat, DailyAttendance, DecliningAttendance, FrequentAbsentee, SchoolSummary, StudentAttendanceStat,
)

router = APIRouter(tags=["Analytics"])
Grade = Query(None, ge=1, le=12)


@router.get("/analytics/summary", response_model=SchoolSummary)
async def school_summary(svc: ServicesDep):
    return await svc.analytics.school_summary()


@router.get("/analytics/attendance-trend", response_model=list[DailyAttendance])
async def attendance_trend(svc: ServicesDep, days: int = Query(30, ge=1, le=120), class_id: str | None = None,
                           grade: int | None = Grade):
    return await svc.analytics.daily_trend(days, class_id, grade)


@router.get("/analytics/low-attendance", response_model=list[StudentAttendanceStat])
async def low_attendance(svc: ServicesDep, threshold: float = Query(75, ge=0, le=100), class_id: str | None = None,
                         grade: int | None = Grade, limit: int = Query(100, ge=1, le=1000)):
    return await svc.analytics.low_attendance(threshold, class_id, grade, limit)


@router.get("/analytics/declining-attendance", response_model=list[DecliningAttendance])
async def declining(svc: ServicesDep, recent_days: int = Query(20, ge=5, le=60),
                    min_drop: float = Query(15, ge=1, le=100), class_id: str | None = None,
                    grade: int | None = Grade, limit: int = Query(100, ge=1, le=1000)):
    return await svc.analytics.declining(recent_days, min_drop, class_id, grade, limit)


@router.get("/analytics/frequent-absentees", response_model=list[FrequentAbsentee])
async def frequent_absentees(svc: ServicesDep, window_days: int = Query(20, ge=5, le=60),
                             min_absences: int = Query(5, ge=1), class_id: str | None = None,
                             grade: int | None = Grade, limit: int = Query(100, ge=1, le=1000)):
    return await svc.analytics.frequent_absentees(window_days, min_absences, class_id, grade, limit)


@router.get("/analytics/class-attendance", response_model=list[ClassAttendanceStat])
async def class_attendance(svc: ServicesDep, grade: int | None = Grade):
    return await svc.analytics.class_overview(grade)


@router.get("/analytics/at-risk", response_model=list[AtRiskStudent])
async def at_risk(svc: ServicesDep, attendance_threshold: float = Query(75, ge=0, le=100),
                  exam_threshold: float = Query(40, ge=0, le=100), class_id: str | None = None,
                  grade: int | None = Grade, limit: int = Query(100, ge=1, le=1000)):
    return await svc.analytics.at_risk(attendance_threshold, exam_threshold, class_id, grade, limit)


@router.get("/audit-logs", response_model=list[AuditLog], tags=["Audit"])
async def audit_logs(svc: ServicesDep, actor: ActorDep, entity: str | None = None, entity_id: str | None = None,
                     source: str | None = Query(None, pattern="^(api|chatbot|mcp|system)$"),
                     limit: int = Query(50, ge=1, le=500)):
    actor.require(Role.ADMIN, action="view the audit log")
    return await svc.audit.list(entity, entity_id, source, limit)
