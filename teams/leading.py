"""What leading a team gives someone: their teams, staff, leave and attendance, without a role permission."""

from accounts.access import Allow, Forbidden
from staff.models import StaffMember


def led_teams(user):
    from teams.models import Team

    staff = getattr(user, "staff_member", None)
    return Team.objects.filter(lead=staff, is_active=True) if staff else Team.objects.none()


def leads_a_team(user):
    return led_teams(user).exists()


def led_staff(user):
    """Everyone in the active teams this person leads, other than themselves."""
    staff = getattr(user, "staff_member", None)
    if staff is None:
        return StaffMember.objects.none()
    return StaffMember.objects.filter(teams__lead=staff, teams__is_active=True).exclude(pk=staff.pk).distinct()


class LeadOr(Allow):
    """Any of these codes, or leading a team: the endpoint then shows only the teams' own."""

    def authenticate(self, request, token):
        user = self.jwt_authenticate(request, token)
        if any(user.can(code) for code in self.codes) or leads_a_team(user):
            return user
        raise Forbidden
