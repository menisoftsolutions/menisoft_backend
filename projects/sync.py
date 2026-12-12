"""Keeping a project's people in step with the teams it syncs."""

from projects.models import ProjectMember, ProjectTeam


def _wanted(project):
    """Everyone a synced team has, with the first synced team that has them."""
    wanted = {}
    for link in ProjectTeam.objects.filter(project=project).select_related('team'):
        if not link.team.is_active:
            continue
        for staff_id in link.team.members.filter(is_active=True).values_list('pk', flat=True):
            wanted.setdefault(staff_id, link.team)
    return wanted


def sync_project(project):
    """Bring in everyone in a synced team; let go those the sync brought who are in none of them now.
    People added by hand are never touched."""
    wanted = _wanted(project)
    project.members.filter(via_sync=True).exclude(staff_id__in=wanted).delete()
    present = {}
    for member in project.members.all():
        present[member.staff_id] = member
        # still here through a synced team, but no longer the one recorded
        if member.via_sync and member.team_id != wanted[member.staff_id].pk:
            member.team = wanted[member.staff_id]
            member.save(update_fields=['team'])
    ProjectMember.objects.bulk_create([
        ProjectMember(project=project, staff_id=staff_id, team=team, via_sync=True)
        for staff_id, team in wanted.items() if staff_id not in present
    ])


def sync_team(team):
    """After a team changes: every project that syncs it."""
    for link in ProjectTeam.objects.filter(team=team).select_related('project'):
        sync_project(link.project)


def release(project, team):
    """Stop syncing a team: whoever no synced team has any more stays on as an ordinary member."""
    ProjectTeam.objects.filter(project=project, team=team).delete()
    wanted = _wanted(project)
    project.members.filter(via_sync=True).exclude(staff_id__in=wanted).update(via_sync=False)
    sync_project(project)
