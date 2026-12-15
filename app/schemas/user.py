from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import Email, Entity, InputModel, Name, Status

Username = Annotated[str, Field(min_length=3, max_length=40, pattern=r"^[a-z0-9][a-z0-9._-]*$",
                                description="Lowercase letters, numbers, dots, dashes and underscores")]
UserRole = Literal["admin", "teacher"]


def _lower(v: object) -> object:
    return v.strip().lower() if isinstance(v, str) else v


class User(Entity):
    """A sign-in account. `password_hash` never leaves the backend (see UserOut)."""

    user_id: str
    username: str
    full_name: str
    email: str
    role: UserRole
    teacher_id: str | None = None
    password_hash: str
    status: Status
    created_at: datetime
    last_login_at: datetime | None = None

    @model_validator(mode="after")
    def _teacher_link(self) -> "User":
        if (self.role == "teacher") != bool(self.teacher_id):
            raise ValueError("teacher accounts need a teacher_id, admin accounts must not have one")
        return self


class UserOut(BaseModel):
    user_id: str
    username: str
    full_name: str
    email: str
    role: UserRole
    teacher_id: str | None
    status: Status
    created_at: datetime
    last_login_at: datetime | None

    @classmethod
    def of(cls, user: User) -> "UserOut":
        return cls.model_validate(user.model_dump(exclude={"password_hash"}))


class UserCreate(InputModel):
    username: Username
    full_name: Name
    email: Email
    role: UserRole
    teacher_id: str | None = Field(None, description="Required for teacher accounts, e.g. T009")
    password: str = Field(min_length=1, max_length=128)

    _norm = field_validator("username", "email", mode="before")(_lower)


class UserUpdate(InputModel):
    full_name: Name | None = None
    email: Email | None = None
    role: UserRole | None = None
    teacher_id: str | None = None
    status: Status | None = None

    _norm = field_validator("email", mode="before")(_lower)


class LoginRequest(InputModel):
    username: str = Field(min_length=1, max_length=254, description="Username or email")
    password: str = Field(min_length=1, max_length=128)


class PasswordChange(InputModel):
    current_password: str = Field(min_length=1, max_length=128)
    new_password: str = Field(min_length=1, max_length=128)


class PasswordReset(InputModel):
    new_password: str = Field(min_length=1, max_length=128)


class Token(BaseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_at: datetime
    user: UserOut
