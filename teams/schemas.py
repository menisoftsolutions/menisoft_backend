from typing import Annotated, List, Optional

from ninja import Schema
from pydantic import StringConstraints

from core.schemas import ListMeta

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)]


class MemberOut(Schema):
    id: int
    full_name: str
    employee_id: str
    job_title: str
    photo: Optional[str] = None

    @staticmethod
    def resolve_job_title(staff):
        return staff.job_title.name

    @staticmethod
    def resolve_photo(staff):
        return staff.photo_name


class TeamOut(Schema):
    id: int
    name: str
    description: str
    lead: Optional[MemberOut] = None
    members: List[MemberOut]
    is_active: bool

    @staticmethod
    def resolve_members(team):
        return list(team.members.all())


class TeamListOut(Schema):
    success: bool
    message: str
    data: Optional[List[TeamOut]] = None
    meta: Optional[ListMeta] = None


class TeamResponse(Schema):
    success: bool
    message: str
    data: Optional[TeamOut] = None


class TeamIn(Schema):
    name: Name
    description: Description = ''
    lead_id: Optional[int] = None
    member_ids: List[int] = []
    is_active: bool = True


class TeamUpdateIn(Schema):
    """Only what is sent changes; lead_id may be sent as null to clear it."""

    name: Optional[Name] = None
    description: Optional[Description] = None
    lead_id: Optional[int] = None
    member_ids: Optional[List[int]] = None
    is_active: Optional[bool] = None
