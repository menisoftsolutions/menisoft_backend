"""Who sees staff records: everyone's with staff.view; a team lead their own teams'.
What they may do to those they see still takes staff.edit, staff.delete and the rest."""

from staff.models import StaffMember
from teams.leading import LeadOr, led_staff


class StaffViewer(LeadOr):
    def __init__(self, *codes):
        super().__init__(*(codes or ("staff.view",)))


def visible_staff(user, *codes):
    """The staff this person may see: all with any of these codes, else the teams they lead."""
    return StaffMember.objects.all() if any(user.can(c) for c in codes or ("staff.view",)) else led_staff(user)
