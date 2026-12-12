import datetime
from typing import List, Optional

from ninja import Schema

from attendance.schemas import MonthDayOut, MonthOut
from leaves.models import LeaveRequest
from projects.models import Project
from tasks.models import Task


class OwnDayOut(Schema):
    id: int
    designation: str
    branch: str
    photo: Optional[str] = None
    # their hours today, 24-hour "09:00"; null on a day with none
    shift_start: Optional[str] = None
    shift_end: Optional[str] = None
    late_minutes: int
    today: MonthDayOut
    month: MonthOut


class OwnTaskOut(Schema):
    id: int
    key: str
    title: str
    project: str
    status: Task.Status
    priority: Task.Priority
    kind: Task.Kind
    due_date: Optional[datetime.date] = None
    is_ticket: bool

    @staticmethod
    def resolve_project(task):
        return task.project.name


class OwnWorkOut(Schema):
    open: int
    in_progress: int
    review: int
    overdue: int
    done_this_month: int
    tasks: List[OwnTaskOut]


class NextLeaveOut(Schema):
    kind: LeaveRequest.Kind
    start_date: datetime.date
    end_date: datetime.date


class OwnLeaveOut(Schema):
    pending: int
    next: Optional[NextLeaveOut] = None


class AttendanceDayOut(Schema):
    date: datetime.date
    on_time: int
    late: int
    holiday: Optional[str] = None


class AwayOut(Schema):
    id: int
    full_name: str
    photo: Optional[str] = None
    job_title: str
    on_leave: bool


class PeopleOut(Schema):
    # all the staff, or only the teams they lead
    everyone: bool
    total: int
    came: int
    late: int
    on_leave: int
    days: List[AttendanceDayOut]
    away: List[AwayOut]


class WaitingOut(Schema):
    leaves: int
    tickets: int
    reviews: int


class ProjectRowOut(Schema):
    id: int
    key: str
    name: str
    client: str
    status: Project.Status
    deadline: Optional[datetime.date] = None
    tasks: int
    done: int
    overdue: int
    tickets: int


class ProjectsOut(Schema):
    total: int
    # open on all of them, not only those shown
    tickets: int
    shown: List[ProjectRowOut]


class OverviewOut(Schema):
    # these three are null for a login that is no staff member, as the owner's may be
    day: Optional[OwnDayOut] = None
    work: Optional[OwnWorkOut] = None
    leave: Optional[OwnLeaveOut] = None
    # null for those who look after nobody
    people: Optional[PeopleOut] = None
    waiting: WaitingOut
    # null for those who follow only their own work
    projects: Optional[ProjectsOut] = None


class OverviewResponse(Schema):
    success: bool
    message: str
    data: Optional[OverviewOut] = None
