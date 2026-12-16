from fastapi import APIRouter, Query

from app.api.deps import ActorDep, ServicesDep
from app.schemas.common import Page
from app.schemas.fee import Fee, FeePlanSet, FeeStructure, FeeStructureSet, PaymentCreate
from app.schemas.views import (
    FeeCollection, FeeQuote, FeeRow, PaymentReceipt, PaymentRow, PendingFeeItem, StudentFees,
)
from app.services import rules

router = APIRouter(prefix="/fees", tags=["Fees"])


@router.get("", response_model=Page[FeeRow])
async def list_fees(svc: ServicesDep, status: str | None = Query(None, pattern="^(paid|partial|pending|unpaid)$"),
                    term: str | None = Query(None, pattern="^Q[1-4]$"), fee_type: str | None = None,
                    class_id: str | None = None, grade: int | None = Query(None, ge=1, le=12),
                    overdue_only: bool = False,
                    sort: str = Query("due", pattern="^(due|recent_payment)$"),
                    limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0)):
    """All fee instalments; sort=recent_payment gives the payment history."""
    return await svc.fees.list_fees(status, term, fee_type, class_id, grade, overdue_only, sort, limit, offset)


@router.get("/collection", response_model=FeeCollection)
async def fee_collection(svc: ServicesDep):
    """Collected vs outstanding per term for the academic year."""
    return await svc.analytics.fee_collection()


@router.get("/pending", response_model=Page[PendingFeeItem])
async def pending_fees(svc: ServicesDep, overdue_only: bool = True, class_id: str | None = None,
                       grade: int | None = Query(None, ge=1, le=12), min_amount: int = Query(0, ge=0),
                       limit: int = Query(50, ge=1, le=1000), offset: int = Query(0, ge=0)):
    return await svc.fees.pending(overdue_only, class_id, grade, min_amount, limit, offset)


@router.get("/payments", response_model=Page[PaymentRow])
async def payment_history(svc: ServicesDep, class_id: str | None = None,
                          grade: int | None = Query(None, ge=1, le=12), limit: int = Query(50, ge=1, le=500),
                          offset: int = Query(0, ge=0)):
    """Every payment received, newest first."""
    return await svc.fees.list_payments(class_id, grade, limit, offset)


@router.get("/payment-methods", response_model=list[str])
async def payment_methods():
    return rules.payment_modes()


@router.get("/structure", response_model=list[FeeStructure])
async def fee_structure(svc: ServicesDep, grade: int | None = Query(None, ge=1, le=12)):
    """Configured fee amounts per grade."""
    return await svc.fees.structures(grade)


@router.put("/structure", response_model=FeeStructure)
async def set_fee_structure(data: FeeStructureSet, svc: ServicesDep, actor: ActorDep):
    """Admins: set a grade's amount. Instalments already billed do not change."""
    return await svc.fees.set_structure(data, actor)


@router.get("/quote", response_model=FeeQuote)
async def fee_quote(svc: ServicesDep, class_id: str, uses_transport: bool = False):
    """What a student admitted to this class today pays, and the payment plans available."""
    return await svc.fees.quote((await svc.classes.get_class(class_id)).grade, uses_transport)


@router.post("/students/{student_id}/payments", response_model=PaymentReceipt, status_code=201)
async def record_student_payment(student_id: str, data: PaymentCreate, svc: ServicesDep, actor: ActorDep):
    """Admins: record a payment of any size; it settles the oldest dues first."""
    return await svc.fees.record_student_payment(student_id, data, actor)


@router.put("/students/{student_id}/plan", response_model=StudentFees)
async def set_payment_plan(student_id: str, data: FeePlanSet, svc: ServicesDep, actor: ActorDep):
    """Admins: pay the upcoming unpaid instalments monthly, quarterly or for the full year."""
    return await svc.fees.set_plan(student_id, data.plan, actor)


@router.post("/{fee_id}/payments", response_model=Fee)
async def record_payment(fee_id: str, data: PaymentCreate, svc: ServicesDep, actor: ActorDep):
    return await svc.fees.record_payment(fee_id, data, actor)
