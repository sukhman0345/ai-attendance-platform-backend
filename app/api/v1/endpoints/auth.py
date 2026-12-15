from fastapi import APIRouter

from app.api.deps import ActorDep, ServicesDep
from app.schemas.user import LoginRequest, PasswordChange, Token, UserOut

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/login", response_model=Token,
             summary="Sign in with username (or email) and password; returns an access token")
async def login(body: LoginRequest, services: ServicesDep) -> Token:
    return await services.auth.login(body.username, body.password)


@router.get("/me", response_model=UserOut, summary="The signed-in account")
async def me(actor: ActorDep, services: ServicesDep) -> UserOut:
    return UserOut.of(await services.auth.me(actor))


@router.post("/change-password", response_model=Token,
             summary="Change your own password. Signs out other sessions and returns a new token")
async def change_password(body: PasswordChange, actor: ActorDep, services: ServicesDep) -> Token:
    return await services.auth.change_password(actor, body)
