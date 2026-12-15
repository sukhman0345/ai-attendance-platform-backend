from typing import Literal

from fastapi import APIRouter, Query

from app.api.deps import ActorDep, ServicesDep
from app.schemas.user import PasswordReset, UserCreate, UserOut, UserUpdate

router = APIRouter(prefix="/users", tags=["User accounts"])


@router.get("", response_model=list[UserOut], summary="List sign-in accounts (admin)")
async def list_users(actor: ActorDep, services: ServicesDep,
                     role: Literal["admin", "teacher"] | None = None,
                     status: Literal["active", "inactive"] | None = None,
                     q: str | None = Query(None, max_length=60)) -> list[UserOut]:
    return [UserOut.of(u) for u in await services.users.list(actor, role, status, q)]


@router.post("", response_model=UserOut, status_code=201, summary="Create an account (admin)")
async def create_user(body: UserCreate, actor: ActorDep, services: ServicesDep) -> UserOut:
    return UserOut.of(await services.users.create(actor, body))


@router.get("/{user_id}", response_model=UserOut, summary="One account (admin)")
async def get_user(user_id: str, actor: ActorDep, services: ServicesDep) -> UserOut:
    return UserOut.of(await services.users.get(actor, user_id))


@router.patch("/{user_id}", response_model=UserOut,
              summary="Edit name, email, role, teacher link or status (admin)")
async def update_user(user_id: str, body: UserUpdate, actor: ActorDep, services: ServicesDep) -> UserOut:
    return UserOut.of(await services.users.update(actor, user_id, body))


@router.post("/{user_id}/reset-password", response_model=UserOut,
             summary="Set a new password for an account; signs it out everywhere (admin)")
async def reset_password(user_id: str, body: PasswordReset, actor: ActorDep, services: ServicesDep) -> UserOut:
    return UserOut.of(await services.users.reset_password(actor, user_id, body))
