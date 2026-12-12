import datetime
from typing import Annotated, List, Literal, Optional

from ninja import Schema
from pydantic import Field, StringConstraints, model_validator

from attendance.models import Attendance
from branches.schemas import Latitude, Longitude
from core.schemas import ListMeta, ListParams
from staff.schemas import Mobile, NamedOut


# what a visit would do: check in or out, or nothing, as they had already gone
Step = Literal['in', 'out', 'done']


class LookupIn(Schema):
    """Who is at the attendance page, and where."""

    phone: Mobile
    # none when the device cannot tell; fine for those with an online branch or working from home
    latitude: Optional[Latitude] = None
    longitude: Optional[Longitude] = None

    @model_validator(mode='after')
    def both_or_neither(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError('Send both the latitude and the longitude.')
        return self


class LookupOut(Schema):
    """Whose number it is, for the page to ask them before it takes their picture."""

    state: Step
    name: str
    job_title: str
    branch: str
    # outside their branches: why, and that they need an OTP from the office
    outside: Optional[str] = None


class LookupResponse(Schema):
    success: bool
    message: str
    data: Optional[LookupOut] = None


class FaceIn(LookupIn):
    """Sent as a form, with the camera's picture as `photo`."""

    # the office's, when outside their branches
    otp: Optional[Annotated[str, StringConstraints(pattern=r'^[0-9]{6}$')]] = None


class FaceOut(Schema):
    state: Step
    name: str
    employee_id: str
    job_title: str
    branch: Optional[str] = None
    # where the device was
    address: str = ''
    check_in: Optional[datetime.datetime] = None
    check_out: Optional[datetime.datetime] = None
    # their hours today, "09:00"; null when none are set, and then so are these minutes
    shift_start: Optional[str] = None
    shift_end: Optional[str] = None
    late_minutes: Optional[int] = None
    early_minutes: Optional[int] = None


class FaceResponse(Schema):
    success: bool
    message: str
    data: Optional[FaceOut] = None


class AttendanceOut(Schema):
    date: datetime.date
    # a plain string: days saved as "leave", before the kinds of leave, are still read
    status: str
    mode: str
    branch: Optional[NamedOut] = None
    check_in: Optional[datetime.datetime] = None
    # a name that changes with the picture, for caching; the picture itself comes from its own URL
    in_photo: Optional[str] = None
    in_address: str
    in_latitude: Optional[float] = None
    in_longitude: Optional[float] = None
    check_out: Optional[datetime.datetime] = None
    out_photo: Optional[str] = None
    out_address: str
    out_latitude: Optional[float] = None
    out_longitude: Optional[float] = None
    edited: bool

    @staticmethod
    def resolve_in_photo(record):
        return record.in_photo.name.rsplit('/', 1)[-1] if record.in_photo else None

    @staticmethod
    def resolve_out_photo(record):
        return record.out_photo.name.rsplit('/', 1)[-1] if record.out_photo else None

    @staticmethod
    def resolve_edited(record):
        return record.edited_by_id is not None


class AttendanceResponse(Schema):
    success: bool
    message: str
    data: Optional[AttendanceOut] = None


# The day's list

class DayParams(ListParams):
    date: Optional[datetime.date] = None
    branch: Optional[int] = None
    # only the members of this team
    team: Optional[int] = None
    state: Optional[Literal[
        'present', 'late', 'absent', 'casual', 'sick', 'comp_off', 'permission', 'half_day', 'not_marked',
        'work_from_home',
    ]] = None
    # the monthly view, asked for by both: each person with that whole month
    year: Optional[int] = Field(None, ge=2000, le=2100)
    month: Optional[int] = Field(None, ge=1, le=12)


class BoardDayOut(Schema):
    date: datetime.date
    # "Sunday" or the holiday's name; null on a working day
    holiday: Optional[str] = None
    status: Optional[str] = None
    work_from_home: bool
    check_in: Optional[datetime.datetime] = None
    check_out: Optional[datetime.datetime] = None


class DayOut(Schema):
    """A staff member, what their day counts as, and their record if there is one."""

    id: int
    full_name: str
    employee_id: str
    photo: Optional[str] = None
    branch: NamedOut
    # an Attendance.Status: from the record or approved leave, or absent once a day they were
    # due in is over; null when the day is not marked
    status: Optional[str] = None
    # checked in on a day they were approved to work from home
    work_from_home: bool
    record: Optional[AttendanceOut] = None
    # for the board only
    days: Optional[List[BoardDayOut]] = None

    @staticmethod
    def resolve_days(staff):
        return getattr(staff, "month", None)

    @staticmethod
    def resolve_photo(staff):
        return staff.photo_name

    @staticmethod
    def resolve_status(staff):
        return staff.day_status

    @staticmethod
    def resolve_record(staff):
        return staff.day[0] if staff.day else None


class DayMeta(ListMeta):
    # of everyone that day, whatever the search
    staff_count: int
    present_count: int
    late_count: int
    absent_count: int
    not_marked_count: int


class DayListOut(Schema):
    success: bool
    message: str
    data: Optional[List[DayOut]] = None
    meta: Optional[DayMeta] = None


# One staff member's month

class MonthParams(Schema):
    year: int = Field(ge=2000, le=2100)
    month: int = Field(ge=1, le=12)


class MonthDayOut(Schema):
    date: datetime.date
    # "Sunday" or the holiday's name; null on a working day
    holiday: Optional[str] = None
    # what the day counts as, as on the day's list
    status: Optional[str] = None
    work_from_home: bool
    check_in: Optional[datetime.datetime] = None
    # against their hours; null without a check-in
    check_in_mark: Optional[Literal['on_time', 'grace', 'late']] = None
    check_out: Optional[datetime.datetime] = None


class MonthOut(Schema):
    days: List[MonthDayOut]
    working_days: int
    # half days count as half
    payable_days: float
    late_count: int
    holiday_count: int


class MonthResponse(Schema):
    success: bool
    message: str
    data: Optional[MonthOut] = None


class DayIn(Schema):
    status: Attendance.Status
    check_in: Optional[datetime.time] = None
    check_out: Optional[datetime.time] = None

    @model_validator(mode='after')
    def out_after_in(self):
        away = (Attendance.Status.ABSENT, Attendance.Status.CASUAL, Attendance.Status.SICK,
                Attendance.Status.COMP_OFF)
        if self.status in away and self.check_in:
            raise ValueError('Leave the times empty for a day away.')
        if self.check_out and not self.check_in:
            raise ValueError('Enter the check-in time too.')
        # the same minute is fine: someone can check out as soon as they have checked in
        if self.check_out and self.check_out < self.check_in:
            raise ValueError('Check-out cannot be before check-in.')
        return self


class OtpOut(Schema):
    code: str
    # seconds it still works for
    expires_in: int


class OtpResponse(Schema):
    success: bool
    message: str
    data: Optional[OtpOut] = None


class MessageOut(Schema):
    success: bool
    message: str
    data: None = None
