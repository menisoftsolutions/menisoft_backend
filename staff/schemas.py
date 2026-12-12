import datetime
from typing import Annotated, List, Optional

from ninja import Schema
from pydantic import AfterValidator, Field, StringConstraints, model_validator

from branches.schemas import Email, Phone
from core.schemas import ListMeta, ListParams


def _text(min_length=0, max_length=150):
    return Annotated[str, StringConstraints(
        strip_whitespace=True, min_length=min_length, max_length=max_length)]


class Hours(Schema):
    # Monday is 0
    day: Annotated[int, Field(ge=0, le=6)]
    start: Annotated[str, Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')]
    end: Annotated[str, Field(pattern=r'^([01]\d|2[0-3]):[0-5]\d$')]

    @model_validator(mode='after')
    def ends_after_it_starts(self):
        if self.end <= self.start:
            raise ValueError('The end time must be after the start time.')
        return self


def _check_days(hours):
    days = [h.day for h in hours]
    if len(set(days)) < len(days):
        raise ValueError('Each day can be given once.')
    return sorted(hours, key=lambda h: h.day)


def _required(value):
    if not value:
        raise ValueError('This is required.')
    return value


Name = _text(2, 150)
EmployeeId = _text(1, 30)
Mobile = Annotated[Phone, AfterValidator(_required)]
Week = Annotated[List[Hours], AfterValidator(_check_days)]


class NamedOut(Schema):
    id: int
    name: str


class StaffOut(Schema):
    id: int
    full_name: str
    employee_id: str
    # changes with each new photo; null when there is none
    photo: Optional[str] = None
    job_title: NamedOut
    branch: NamedOut
    extra_branches: List[NamedOut]
    work_type: NamedOut
    hours: List[Hours]
    phone: str
    email: str
    joining_date: datetime.date
    # null when they cannot sign in
    role: Optional[NamedOut] = None
    is_active: bool

    @staticmethod
    def resolve_photo(staff):
        return staff.photo_name


class StaffChoiceOut(Schema):
    """Enough to pick someone, for those who may not see staff records."""

    id: int
    full_name: str
    job_title: str

    @staticmethod
    def resolve_job_title(staff):
        return staff.job_title.name


class StaffChoiceListOut(Schema):
    success: bool
    message: str
    data: Optional[List[StaffChoiceOut]] = None


class StaffListParams(ListParams):
    branch: Optional[int] = None


class StaffListOut(Schema):
    success: bool
    message: str
    data: Optional[List[StaffOut]] = None
    meta: Optional[ListMeta] = None


class StaffResponse(Schema):
    success: bool
    message: str
    data: Optional[StaffOut] = None


class NextIdResponse(Schema):
    success: bool
    message: str
    data: Optional[str] = None


class LoginIn(Schema):
    role_id: int
    # blank keeps the one they have
    password: Annotated[str, StringConstraints(max_length=128)] = ''


class StaffCreateIn(Schema):
    full_name: Name
    employee_id: EmployeeId
    job_title_id: int
    branch_id: int
    extra_branch_ids: List[int] = []
    work_type_id: int
    hours: Week = []
    phone: Mobile
    email: Email = ''
    joining_date: datetime.date
    login: Optional[LoginIn] = None
    is_active: bool = True


class StaffUpdateIn(Schema):
    """Every field optional: only what is sent changes."""

    full_name: Optional[Name] = None
    employee_id: Optional[EmployeeId] = None
    job_title_id: Optional[int] = None
    branch_id: Optional[int] = None
    extra_branch_ids: Optional[List[int]] = None
    work_type_id: Optional[int] = None
    hours: Optional[Week] = None
    phone: Optional[Mobile] = None
    email: Optional[Email] = None
    joining_date: Optional[datetime.date] = None
    # null stops them signing in
    login: Optional[LoginIn] = None
    is_active: Optional[bool] = None


# Documents

class DocumentOut(Schema):
    id: int
    kind: str
    name: str
    content_type: str
    size: int
    created_at: datetime.datetime


class DocumentListOut(Schema):
    success: bool
    message: str
    data: Optional[List[DocumentOut]] = None


class DocumentResponse(Schema):
    success: bool
    message: str
    data: Optional[DocumentOut] = None
