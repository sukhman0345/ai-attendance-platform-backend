"""Signed access tokens (JWT, HS256).

A token only says *which account* signed in and which password it was issued
for. Role, teacher link and active status are read from the user record on
every request, so changes made by an admin apply immediately.
"""

import logging
import secrets
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import jwt

from app.core.config import settings
from app.core.exceptions import AuthenticationError

ALGORITHM = "HS256"
ISSUER = "school-attendance"
logger = logging.getLogger(__name__)


@lru_cache
def _random_dev_key() -> str:
    logger.warning("AUTH_SECRET_KEY is not set: using a random key. Everyone is signed out when the server restarts.")
    return secrets.token_urlsafe(48)


def signing_key() -> str:
    key = settings.auth_secret_key.get_secret_value()
    if key:
        if len(key) < 32:
            raise RuntimeError("AUTH_SECRET_KEY must be at least 32 characters long")
        return key
    if settings.environment == "development":
        return _random_dev_key()
    raise RuntimeError("AUTH_SECRET_KEY must be set outside development")


def create_access_token(user_id: str, password_fingerprint: str,
                        expires_in: timedelta | None = None) -> tuple[str, datetime]:
    now = datetime.now(timezone.utc)
    expires = now + (expires_in or timedelta(minutes=settings.access_token_expire_minutes))
    claims = {"sub": user_id, "pwv": password_fingerprint, "iss": ISSUER, "typ": "access",
              "iat": int(now.timestamp()), "exp": int(expires.timestamp())}
    return jwt.encode(claims, signing_key(), algorithm=ALGORITHM), expires


def decode_access_token(token: str) -> dict:
    try:
        claims = jwt.decode(token, signing_key(), algorithms=[ALGORITHM], issuer=ISSUER,
                            options={"require": ["sub", "pwv", "exp", "iat"]})
    except jwt.ExpiredSignatureError:
        raise AuthenticationError("Your session has expired. Please sign in again.") from None
    except jwt.InvalidTokenError:
        raise AuthenticationError("Invalid sign-in token. Please sign in again.") from None
    if claims.get("typ") != "access":
        raise AuthenticationError("Invalid sign-in token. Please sign in again.")
    return claims
