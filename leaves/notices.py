"""What the bell says about leave requests, and to whom."""

from django.db.models import Q

from accounts.models import Role, User
from leaves.flow import APPROVE, VIEW, team_leads
from leaves.models import LeaveRequest
from notifications.send import notify

# how each kind reads in a sentence: "Priya requested <casual leave> on ..."
ASKED_FOR = {
    LeaveRequest.Kind.CASUAL: "casual leave",
    LeaveRequest.Kind.SICK: "sick leave",
    LeaveRequest.Kind.WORK_FROM_HOME: "work from home",
    LeaveRequest.Kind.PERMISSION: "permission",
    LeaveRequest.Kind.HALF_DAY: "a half day",
    LeaveRequest.Kind.COMP_OFF: "a comp-off",
}


def _day(day):
    return f"{day.day} {day:%b %Y}"


def _clock(time):
    return f"{time.hour % 12 or 12}:{time:%M} {'AM' if time.hour < 12 else 'PM'}"


def when(leave):
    """'from 10 Dec 2026 to 12 Dec 2026', or the one day, with its hours if it has them."""
    if leave.start_time:
        return f"on {_day(leave.start_date)}, {_clock(leave.start_time)} to {_clock(leave.end_time)}"
    if leave.end_date != leave.start_date:
        return f"from {_day(leave.start_date)} to {_day(leave.end_date)}"
    return f"on {_day(leave.start_date)}"


def approvers():
    """Everyone who approves leave, whoever asked: they see all of it too."""
    roles = Role.objects.filter(permissions__code=VIEW).filter(permissions__code=APPROVE)
    return User.objects.filter(Q(is_superuser=True) | Q(role__in=roles), is_active=True).distinct()


def tell_approvers(leave):
    """A new request, for everyone who may decide it: their team lead and those who approve everyone's."""
    leads = [lead.pk for lead in team_leads(leave.user) if lead.can(APPROVE)]
    deciders = User.objects.filter(Q(pk__in=leads) | Q(pk__in=approvers())).exclude(pk=leave.user_id).distinct()
    notify(
        deciders,
        kind="leave_raised",
        title="New leave request",
        body=f"{leave.user.name} requested {ASKED_FOR[leave.kind]} {when(leave)}.",
        url="/leave-approvals",
    )


def tell_requester(leave):
    """The decision, for the one who raised the request, unless they made it themselves."""
    if leave.decided_by_id == leave.user_id or not leave.user.is_active:
        return
    decision = "approved" if leave.status == LeaveRequest.Status.APPROVED else "rejected"
    notify(
        [leave.user],
        kind=f"leave_{decision}",
        title=f"Leave request {decision}",
        body=f"Your request for {ASKED_FOR[leave.kind]} {when(leave)} was {decision} by {leave.decided_by.name}.",
        url="/leave-requests",
    )
