"""Who sees attendance: everyone's with attendance.view; a team lead their own teams'."""

from accounts.access import Allow, Forbidden
from staff.models import StaffMember
from teams.leading import leads_a_team, led_staff


class AttendanceViewer(Allow):
    """attendance.view, or leading a team."""

    def __init__(self):
        super().__init__("attendance.view")

    def authenticate(self, request, token):
        user = self.jwt_authenticate(request, token)
        if user.can("attendance.view") or leads_a_team(user):
            return user
        raise Forbidden


def visible_staff(user):
    """The staff whose attendance this person may see."""
    return StaffMember.objects.all() if user.can("attendance.view") else led_staff(user)
