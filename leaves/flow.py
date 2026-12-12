"""Who decides a leave request: those with leave_approvals.approve, for everyone with View all and otherwise for the
teams they lead. One decision settles it."""

from accounts.access import Allow, Forbidden
from accounts.models import User
from teams.leading import leads_a_team

VIEW = "leave_approvals.view"
APPROVE = "leave_approvals.approve"


def team_leads(user):
    """The leads of the active teams this person is in, other than themselves."""
    staff = getattr(user, "staff_member", None)
    if staff is None:
        return User.objects.none()
    return User.objects.filter(
        is_active=True, staff_member__led_teams__members=staff, staff_member__led_teams__is_active=True,
    ).exclude(pk=user.pk).distinct()


def can_decide(user, leave):
    """Takes the approve permission; without View all it reaches only the teams they lead. Nobody decides their own."""
    from leaves.models import LeaveRequest

    if leave.status != LeaveRequest.Status.PENDING or leave.user_id == user.pk:
        return False
    return user.can(APPROVE) and (user.can(VIEW) or team_leads(leave.user).filter(pk=user.pk).exists())


def visible_to(user, leaves):
    """Everyone's for those with leave_approvals.view; a team lead's own team's otherwise."""
    if user.can(VIEW):
        return leaves
    staff = getattr(user, "staff_member", None)
    if staff is None:
        return leaves.none()
    return leaves.filter(user__staff_member__teams__lead=staff, user__staff_member__teams__is_active=True).exclude(
        user=user).distinct()


class LeaveApprover(Allow):
    """leave_approvals.view, or leading a team."""

    def __init__(self):
        super().__init__(VIEW)

    def authenticate(self, request, token):
        user = self.jwt_authenticate(request, token)
        if user.can(VIEW) or leads_a_team(user):
            return user
        raise Forbidden
