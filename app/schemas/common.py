from typing import Annotated, Any, Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field, model_validator

T = TypeVar("T")

Name = Annotated[str, Field(min_length=1, max_length=60)]
Phone = Annotated[str, Field(pattern=r"^[6-9]\d{9}$", description="10-digit Indian mobile number")]
Email = Annotated[str, Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=254)]
Gender = Literal["Male", "Female", "Other"]
Status = Literal["active", "inactive"]


class Entity(BaseModel):
    """A stored record. Immutable: change it through a repository update."""

    model_config = ConfigDict(frozen=True, str_strip_whitespace=True, extra="ignore")

    @model_validator(mode="before")
    @classmethod
    def _blank_to_none(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {k: (None if v == "" else v) for k, v in data.items()}
        return data


class InputModel(BaseModel):
    """Request bodies: unknown fields are rejected, strings are trimmed."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")


class Page(BaseModel, Generic[T]):
    items: list[T]
    total: int
    limit: int
    offset: int


class Message(BaseModel):
    message: str
