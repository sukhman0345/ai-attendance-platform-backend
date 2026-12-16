from datetime import date

from pydantic import Field, model_validator

from app.schemas.fee import FeePlan
from app.schemas.common import Email, Entity, Gender, InputModel, Name, Phone, Status
from typing import Literal

Relation = Literal["Father", "Mother", "Guardian"]
Designation = Literal["PRT", "TGT", "PGT"]


# ----------------------------------------------------------------- parents
class Parent(Entity):
    parent_id: str
    first_name: str
    last_name: str
    gender: Gender
    relation: Relation
    email: str | None = None
    phone: str
    alternate_phone: str | None = None
    occupation: str | None = None
    address: str
    city: str
    preferred_language: str = "English"


class ParentCreate(InputModel):
    first_name: Name
    last_name: Name
    gender: Gender
    relation: Relation
    email: Email | None = None
    phone: Phone
    alternate_phone: Phone | None = None
    occupation: str | None = None
    address: str = Field(min_length=5, max_length=200)
    city: Name
    preferred_language: str = "English"


class ParentUpdate(InputModel):
    first_name: Name | None = None
    last_name: Name | None = None
    email: Email | None = None
    phone: Phone | None = None
    alternate_phone: Phone | None = None
    occupation: str | None = None
    address: str | None = Field(default=None, min_length=5, max_length=200)
    city: Name | None = None
    preferred_language: str | None = None


# ---------------------------------------------------------------- students
class Student(Entity):
    student_id: str
    admission_no: str
    first_name: str
    last_name: str
    gender: Gender
    date_of_birth: date
    class_id: str
    roll_no: int
    parent_id: str
    email: str | None = None
    phone: str | None = None
    address: str
    admission_date: date
    uses_transport: bool = False
    status: Status = "active"

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class StudentCreate(InputModel):
    first_name: Name
    last_name: Name
    gender: Gender
    date_of_birth: date
    class_id: str
    parent_id: str | None = Field(default=None, description="Existing parent. Give this or `parent`.")
    parent: ParentCreate | None = Field(default=None, description="New parent to create with the student.")
    email: Email | None = None
    phone: Phone | None = None
    address: str | None = Field(default=None, description="Defaults to the parent's address.")
    admission_date: date | None = None
    uses_transport: bool = False
    fee_plan: FeePlan = Field(default="quarterly", description="How the fees will be paid")

    @model_validator(mode="after")
    def _one_parent(self):
        if bool(self.parent_id) == bool(self.parent):
            raise ValueError("Provide exactly one of parent_id or parent")
        return self


# Fields a teacher may change; everything else needs an admin.
STUDENT_CONTACT_FIELDS = {"email", "phone", "address"}


class StudentUpdate(InputModel):
    first_name: Name | None = None
    last_name: Name | None = None
    gender: Gender | None = None
    date_of_birth: date | None = None
    class_id: str | None = None
    email: Email | None = None
    phone: Phone | None = None
    address: str | None = Field(default=None, min_length=5, max_length=200)
    uses_transport: bool | None = None
    status: Status | None = None


# ---------------------------------------------------------------- teachers
class Teacher(Entity):
    teacher_id: str
    first_name: str
    last_name: str
    gender: Gender
    date_of_birth: date
    email: str
    phone: str
    subject_id: str
    designation: Designation
    qualification: str
    date_of_joining: date
    weekly_periods: int = 0
    status: Status = "active"

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


class TeacherCreate(InputModel):
    first_name: Name
    last_name: Name
    gender: Gender
    date_of_birth: date
    email: Email
    phone: Phone
    subject_id: str
    designation: Designation
    qualification: str = Field(min_length=2, max_length=100)
    date_of_joining: date | None = None


class TeacherUpdate(InputModel):
    first_name: Name | None = None
    last_name: Name | None = None
    email: Email | None = None
    phone: Phone | None = None
    subject_id: str | None = None
    designation: Designation | None = None
    qualification: str | None = None
    status: Status | None = None
