from fastapi import APIRouter, Query

from app.api.deps import ActorDep, ServicesDep
from app.schemas.common import Page
from app.schemas.fee import Fee, PaymentCreate
from app.schemas.views import FeeCollection, FeeRow, PendingFeeItem

router = APIRouter(prefix="/fees", tags=["Fees"])


@router.get("", response_model=Page[FeeRow])
async def list_fees(svc: ServicesDep, status: str | None = Query(None, pattern="^(paid|partial|pending)$"),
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


@router.post("/{fee_id}/payments", response_model=Fee)
async def record_payment(fee_id: str, data: PaymentCreate, svc: ServicesDep, actor: ActorDep):
    return await svc.fees.record_payment(fee_id, data, actor)
