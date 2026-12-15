from functools import lru_cache
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import settings
from app.core.exceptions import AuthenticationError
from app.core.security import Actor
from app.services.container import Services, build_services


@lru_cache
def get_services() -> Services:
    return build_services(settings)


ServicesDep = Annotated[Services, Depends(get_services)]

bearer = HTTPBearer(auto_error=False, description="Access token from POST /api/v1/auth/login")


async def actor_from_authorization(services: Services, authorization: str | None) -> Actor:
    """Shared by the REST API and the MCP endpoint, so both identify users the same way."""
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise AuthenticationError("Sign in required: send 'Authorization: Bearer <token>'.")
    return await services.auth.actor_for_token(token.strip())


async def get_actor(services: ServicesDep,
                    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> Actor:
    """The signed-in user, from the access token. Every data endpoint requires one."""
    if credentials is None:
        raise AuthenticationError("Sign in required: send 'Authorization: Bearer <token>'.")
    return await services.auth.actor_for_token(credentials.credentials)


ActorDep = Annotated[Actor, Depends(get_actor)]
