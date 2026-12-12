import datetime
from typing import Annotated, List, Literal, Optional

from ninja import Schema
from pydantic import Field, StringConstraints

from leaves.models import LeaveAllowance, LeaveRequest

Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=1000)]


def _clock(time):
    return time.strftime('%H:%M') if time else None


class LeaveDaysIn(Schema):
    """The days and hours asked for. Which of them it needs depends on the kind;
    the rest are ignored."""

    kind: LeaveRequest.Kind
    # the date, for the kinds that take one day
    start_date: Optional[datetime.date] = None
    end_date: Optional[datetime.date] = None
    start_time: Optional[datetime.time] = None
    end_time: Optional[datetime.time] = None


class LeaveRequestIn(LeaveDaysIn):
    """Sent as a form, with the document beside it."""

    reason: Reason


class LeavePersonOut(Schema):
    id: int
    name: str


class LeaveRequestOut(Schema):
    id: int
    # who asked
    user: LeavePersonOut
    kind: str
    start_date: datetime.date
    end_date: datetime.date
    # 24-hour "14:30"; permission and half day only
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    reason: str
    # "" when there is none; the file itself comes from .../document
    document_name: str
    document_type: str
    status: str
    # whether the one asking decides it now
    can_decide: bool = False
    # days (casual, sick) or times (permission, half day) past the paid number
    unpaid: int = 0
    decided_by: Optional[LeavePersonOut] = None
    decided_at: Optional[datetime.datetime] = None
    created_at: datetime.datetime

    @staticmethod
    def resolve_start_time(leave):
        return _clock(leave.start_time)

    @staticmethod
    def resolve_end_time(leave):
        return _clock(leave.end_time)


class LeaveMeta(Schema):
    page: int
    page_size: int
    total_pages: int
    # requests that match the search and filters
    total: int
    # all of them, whatever the search and filters, and how many are at each status
    all_count: int
    pending_count: int
    approved_count: int
    rejected_count: int


class LeaveListOut(Schema):
    success: bool
    message: str
    data: Optional[List[LeaveRequestOut]] = None
    meta: Optional[LeaveMeta] = None


class LeaveResponse(Schema):
    success: bool
    message: str
    data: Optional[LeaveRequestOut] = None


class AllowanceIn(Schema):
    kind: Literal['casual', 'sick', 'permission', 'half_day']
    # blank for no limit
    count: Annotated[Optional[int], Field(ge=0, le=366)] = None
    period: LeaveAllowance.Period


class AllowanceOut(Schema):
    kind: str
    count: Optional[int] = None
    period: str


class LeavePolicyResponse(Schema):
    success: bool
    message: str
    data: Optional[List[AllowanceOut]] = None


class LeaveParams(Schema):
    """Without `page` it returns every match."""

    search: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''
    status: Optional[LeaveRequest.Status] = None
    kind: Optional[LeaveRequest.Kind] = None
    page: Annotated[Optional[int], Field(ge=1)] = None
    page_size: Annotated[int, Field(ge=1, le=100)] = 10
