"""Who does what with tasks.

Seeing them follows the rest of the admin: everyone's with tasks.view, or for the project manager; a team
lead their own teams', and what nobody has yet; anyone else their own and those they added. Adding takes
being on the project. Finishing one, and changing anyone's, is for those in charge of it: the project
manager, the lead of the team of whoever has it, and those with tasks.edit. A ticket for one team is that
team's lead's alone to give out, beside the manager.
"""

from django.db.models import F, Q

from accounts.access import Allow
from projects.models import Project, ProjectMember
from staff.models import StaffMember
from teams.leading import led_teams
from teams.models import Team


class TaskUser(Allow):
    """Anyone signed in; what they reach is worked out by Rights."""

    def __init__(self):
        super().__init__("tasks.view")

    def authenticate(self, request, token):
        return self.jwt_authenticate(request, token)


class Rights:
    """What one person may do, worked out once for a request."""

    def __init__(self, user):
        self.user = user
        self.sees_all = user.can("tasks.view")
        self.edits = user.can("tasks.edit")
        self.deletes = user.can("tasks.delete")
        self.staff = getattr(user, "staff_member", None)
        # projects they are on, those they run, and those where a team of theirs works with them
        self.on, self.runs, self.leads = set(), set(), set()
        # the teams they lead, and everyone in them
        self.led_teams, self.led_staff = set(), set()
        if self.staff:
            self.runs = set(Project.objects.filter(lead=self.staff).values_list("pk", flat=True))
            member = set(ProjectMember.objects.filter(staff=self.staff).values_list("project_id", flat=True))
            self.led_teams = set(led_teams(user).values_list("pk", flat=True))
            self.led_staff = set(StaffMember.objects.filter(teams__in=self.led_teams).values_list("pk", flat=True))
            led = set(ProjectMember.objects.filter(staff__in=self.led_staff).exclude(staff=self.staff)
                      .values_list("project_id", flat=True))
            self.on = self.runs | member
            self.leads = self.runs | (member & led)

    def projects(self):
        return Project.objects.all() if self.sees_all else Project.objects.filter(pk__in=self.on)

    def reach(self, project_id):
        """Whose tasks they see on a project: all, their team's or their own."""
        if self.sees_all or project_id in self.runs:
            return "all"
        return "team" if project_id in self.leads else "own"

    def seen(self):
        """A filter for the tasks they see."""
        if self.sees_all:
            return Q()
        theirs = Q(assignee=self.staff) | Q(created_by=self.user)
        # with nobody yet: for one of their teams, or for any
        loose = Q(assignee=None) & (Q(team=None) | Q(team__in=self.led_teams))
        return Q(project__in=self.runs) | Q(project__in=self.on) & theirs | Q(project__in=self.leads) & (
            Q(assignee__in=self.led_staff) | loose)

    def works(self, project_id):
        return project_id in self.on or (self.edits and self.sees_all)

    def manages_task(self, task):
        """Of a task they see."""
        if self.edits or task.project_id in self.runs:
            return True
        if task.project_id not in self.on:
            return False
        if task.for_team:
            return task.for_team.pk in self.led_teams
        return task.project_id in self.leads and (task.assignee_id is None or task.assignee_id in self.led_staff)

    def edits_task(self, task):
        return self.manages_task(task) or (
            self.works(task.project_id) and task.created_by_id == self.user.pk)


def teams_on(project):
    """The teams a client can send a ticket to: those at work on the project whose lead is on it too. The lead
    alone does not count: they may be there for another team of theirs."""
    on_it = project.members.values("staff")
    at_work = Team.members.through.objects.filter(staffmember__in=on_it).exclude(
        staffmember=F("team__lead")).values("team")
    return Team.objects.filter(
        Q(lead__in=on_it) | Q(lead=project.lead_id), is_active=True, pk__in=at_work).order_by("name")


def in_charge(task):
    """The logins of those who give it out and finish it: the lead of the team it is for; or else the project
    manager, with the lead of whoever has it, or every lead on the project while nobody does."""
    from accounts.models import User

    project, team = task.project, task.for_team
    if team and team.lead.user and team.lead.user.is_active and project.pk in Rights(team.lead.user).on:
        return [team.lead.user]
    people = [task.assignee_id] if task.assignee_id else project.members.values("staff")
    leads = User.objects.filter(
        is_active=True, staff_member__led_teams__is_active=True, staff_member__led_teams__members__in=people).distinct()
    charge = [user for user in leads if project.pk in Rights(user).leads]
    manager = project.lead.user if project.lead else None
    if manager and manager.is_active and manager not in charge:
        charge.append(manager)
    return charge
