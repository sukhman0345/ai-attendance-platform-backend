"""Sign-in and user accounts.

AuthService turns a username and password into an access token, and an access
token back into an Actor on every request. UserService is the admin screen for
accounts. Passwords are only ever stored as scrypt hashes, and neither the API,
the audit log nor the AI tools ever see a hash.
"""

import asyncio
import logging
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone

from app.core.config import settings
from app.core.exceptions import (AuthenticationError, ConflictError, NotFoundError, TooManyRequestsError,
                                 ValidationFailedError)
from app.core.passwords import DUMMY_HASH, fingerprint, hash_password, password_problem, verify_password
from app.core.security import Actor, Role
from app.core.tokens import create_access_token, decode_access_token
from app.repositories import Repositories
from app.schemas.user import PasswordChange, PasswordReset, Token, User, UserCreate, UserOut, UserUpdate
from app.services.audit_service import AuditService, diff

logger = logging.getLogger(__name__)
SIGN_IN_FAILED = "Incorrect username or password."


def actor_for(user: User) -> Actor:
    if user.role == "teacher":
        return Actor(user_id=user.teacher_id, role=Role.TEACHER, account_id=user.user_id)
    return Actor(user_id=user.username, role=Role.ADMIN, account_id=user.user_id)


class LoginThrottle:
    """Locks a username for a while after repeated failed sign-ins (in memory, per process)."""

    def __init__(self) -> None:
        self._failures: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        window = settings.login_lockout_minutes * 60
        q = self._failures[key]
        while q and time.monotonic() - q[0] > window:
            q.popleft()
        return q

    def check(self, key: str) -> None:
        q = self._recent(key)
        if len(q) >= settings.login_max_failures:
            wait = settings.login_lockout_minutes * 60 - (time.monotonic() - q[0])
            minutes = max(1, round(wait / 60))
            raise TooManyRequestsError(
                f"Too many failed sign-in attempts. Try again in {minutes} minute{'s' if minutes > 1 else ''}.")

    def fail(self, key: str) -> None:
        self._recent(key).append(time.monotonic())

    def clear(self, key: str) -> None:
        self._failures.pop(key, None)


class AuthService:
    def __init__(self, repos: Repositories, audit: AuditService) -> None:
        self.r = repos
        self.audit = audit
        self.throttle = LoginThrottle()

    async def _find(self, login: str) -> User | None:
        login = login.strip().lower()
        field = "email" if "@" in login else "username"
        return await self.r.users.first(**{field: login})

    async def _inactive_reason(self, user: User) -> str | None:
        if user.status != "active":
            return "This account has been deactivated. Contact the school administrator."
        if user.role == "teacher":
            teacher = await self.r.teachers.get(user.teacher_id)
            if not teacher or teacher.status != "active":
                return "The teacher record for this account is inactive. Contact the school administrator."
        return None

    def issue(self, user: User, expires_in: timedelta | None = None) -> Token:
        token, expires = create_access_token(user.user_id, fingerprint(user.password_hash), expires_in)
        return Token(access_token=token, expires_at=expires, user=UserOut.of(user))

    async def login(self, login: str, password: str) -> Token:
        key = login.strip().lower()
        self.throttle.check(key)
        user = await self._find(key)
        # Always run the hash check, so an unknown username is as slow as a wrong password.
        ok = await asyncio.to_thread(verify_password, password, user.password_hash if user else DUMMY_HASH)
        if not user or not ok:
            self.throttle.fail(key)
            logger.warning("Failed sign-in for %r", key[:60])
            raise AuthenticationError(SIGN_IN_FAILED)
        if reason := await self._inactive_reason(user):
            raise AuthenticationError(reason)
        self.throttle.clear(key)
        user = await self.r.users.update(user.user_id, {"last_login_at": datetime.now(timezone.utc)})
        return self.issue(user)

    async def user_for_token(self, token: str) -> User:
        claims = decode_access_token(token)
        user = await self.r.users.get(str(claims["sub"]))
        if not user or claims["pwv"] != fingerprint(user.password_hash):
            raise AuthenticationError("Your session is no longer valid. Please sign in again.")
        if reason := await self._inactive_reason(user):
            raise AuthenticationError(reason)
        return user

    async def actor_for_token(self, token: str) -> Actor:
        return actor_for(await self.user_for_token(token))

    async def me(self, actor: Actor) -> User:
        user = await self.r.users.get(actor.account_id or "")
        if not user:
            raise AuthenticationError("Please sign in again.")
        return user

    async def change_password(self, actor: Actor, data: PasswordChange) -> Token:
        user = await self.me(actor)
        if not await asyncio.to_thread(verify_password, data.current_password, user.password_hash):
            raise ValidationFailedError("Current password is incorrect.",
                                        [{"field": "current_password", "error": "Current password is incorrect."}])
        if data.new_password == data.current_password:
            raise ValidationFailedError("Choose a password different from the current one.",
                                        [{"field": "new_password", "error": "Must differ from the current password."}])
        _check_password(data.new_password, user.username, "new_password")
        new_hash = await asyncio.to_thread(hash_password, data.new_password)
        user = await self.r.users.update(user.user_id, {"password_hash": new_hash})
        await self.audit.record(actor, "user", user.user_id, "change_password", {"password": "changed"})
        return self.issue(user)  # old tokens stop working: the password fingerprint changed


def _check_password(password: str, username: str, field: str = "password") -> None:
    if problem := password_problem(password, username):
        raise ValidationFailedError(problem, [{"field": field, "error": problem}])


class UserService:
    """Account management. Admins only."""

    def __init__(self, repos: Repositories, audit: AuditService) -> None:
        self.r = repos
        self.audit = audit

    async def list(self, actor: Actor, role: str | None = None, status: str | None = None,
                   q: str | None = None) -> list[User]:
        actor.require(Role.ADMIN, action="manage user accounts")
        filters = {k: v for k, v in {"role": role, "status": status}.items() if v}
        users = await self.r.users.list(**filters)
        if q:
            needle = q.strip().lower()
            users = [u for u in users if needle in f"{u.username} {u.full_name} {u.email} {u.teacher_id or ''}".lower()]
        return sorted(users, key=lambda u: (u.role != "admin", u.full_name))

    async def get(self, actor: Actor, user_id: str) -> User:
        actor.require(Role.ADMIN, action="manage user accounts")
        user = await self.r.users.get(user_id.strip().upper())
        if not user:
            raise NotFoundError(f"User {user_id} not found")
        return user

    async def _check_unique(self, username: str | None, email: str | None, exclude: str | None = None) -> None:
        for field, value in (("username", username), ("email", email)):
            if value:
                other = await self.r.users.first(**{field: value})
                if other and other.user_id != exclude:
                    raise ConflictError(f"Another account already uses the {field} '{value}'.")

    async def _check_teacher(self, teacher_id: str, exclude: str | None = None) -> str:
        teacher = await self.r.teachers.get(teacher_id.strip().upper())
        if not teacher:
            raise NotFoundError(f"Teacher {teacher_id} not found")
        if teacher.status != "active":
            raise ConflictError(f"{teacher.full_name} is inactive.")
        other = await self.r.users.first(teacher_id=teacher.teacher_id)
        if other and other.user_id != exclude:
            raise ConflictError(f"{teacher.full_name} already has an account ({other.username}).")
        return teacher.teacher_id

    async def _active_admins(self) -> int:
        return await self.r.users.count(role="admin", status="active")

    async def create(self, actor: Actor, data: UserCreate) -> User:
        actor.require(Role.ADMIN, action="manage user accounts")
        await self._check_unique(data.username, data.email)
        teacher_id = None
        if data.role == "teacher":
            if not data.teacher_id:
                raise ValidationFailedError("Teacher accounts must be linked to a teacher.",
                                            [{"field": "teacher_id", "error": "Choose a teacher"}])
            teacher_id = await self._check_teacher(data.teacher_id)
        _check_password(data.password, data.username)
        payload = data.model_dump(exclude={"password", "teacher_id"})
        payload.update(teacher_id=teacher_id, status="active", created_at=datetime.now(timezone.utc),
                       password_hash=await asyncio.to_thread(hash_password, data.password))
        user = await self.r.users.create(payload)
        await self.audit.record(actor, "user", user.user_id, "create",
                                UserOut.of(user).model_dump(mode="json", exclude={"last_login_at"}))
        return user

    async def update(self, actor: Actor, user_id: str, data: UserUpdate) -> User:
        user = await self.get(actor, user_id)
        changes = data.model_dump(exclude_unset=True)
        if "email" in changes:
            await self._check_unique(None, changes["email"], exclude=user.user_id)
        role = changes.get("role", user.role)
        if role == "admin":
            changes["teacher_id"] = None
        elif changes.get("teacher_id") or user.role != "teacher":
            if not changes.get("teacher_id"):
                raise ValidationFailedError("Teacher accounts must be linked to a teacher.",
                                            [{"field": "teacher_id", "error": "Choose a teacher"}])
            changes["teacher_id"] = await self._check_teacher(changes["teacher_id"], exclude=user.user_id)
        else:
            changes.pop("teacher_id", None)  # stays linked to the same teacher
        losing_admin = user.role == "admin" and user.status == "active" and (
            role != "admin" or changes.get("status") == "inactive")
        if losing_admin and user.user_id == actor.account_id:
            raise ConflictError("You cannot remove your own admin access or deactivate your own account.")
        if losing_admin and await self._active_admins() <= 1:
            raise ConflictError("At least one active admin account is required.")
        updated = await self.r.users.update(user.user_id, changes)
        await self.audit.record(actor, "user", user.user_id, "update",
                                diff(UserOut.of(user), UserOut.of(updated)))
        return updated

    async def reset_password(self, actor: Actor, user_id: str, data: PasswordReset) -> User:
        user = await self.get(actor, user_id)
        _check_password(data.new_password, user.username, "new_password")
        updated = await self.r.users.update(
            user.user_id, {"password_hash": await asyncio.to_thread(hash_password, data.new_password)})
        await self.audit.record(actor, "user", user.user_id, "reset_password", {"password": "reset"})
        return updated
