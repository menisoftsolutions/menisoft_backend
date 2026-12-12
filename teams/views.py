"""Teams of Menisoft staff."""

from django.db import IntegrityError, transaction
from ninja import Query, Router

from accounts.access import Allow
from core.lists import list_response
from core.responses import error, success
from core.schemas import ListParams
from projects.sync import release, sync_team
from staff.access import visible_staff
from staff.models import StaffMember
from teams.leading import LeadOr, led_teams
from teams.models import Team
from teams.schemas import TeamIn, TeamListOut, TeamResponse, TeamUpdateIn

router = Router(tags=["Teams"], auth=Allow())

NOT_FOUND = "Team not found."
NAME_TAKEN = "A team with this name already exists."


def _teams():
    return Team.objects.select_related("lead__job_title").prefetch_related("members__job_title")


def _reach(user):
    """The teams this person may see and, with the permission, change."""
    return Team.objects.all() if user.can("teams.view") else led_teams(user)


def _outsiders(user, team, fields):
    """Whether a team lead is bringing in someone they cannot see: leading them would open their records."""
    if user.can("teams.view"):
        return False
    known = {team.lead_id, *team.members.values_list("pk", flat=True), *visible_staff(user).values_list("pk", flat=True)}
    return not {*fields.get("member_ids", []), fields.get("lead_id", team.lead_id)} - {None} <= known


def _problem(fields, team=None):
    if fields.get("name") and Team.objects.filter(name__iexact=fields["name"]).exclude(
            pk=team.pk if team else None).exists():
        return NAME_TAKEN
    if fields.get("lead_id") is not None and not StaffMember.objects.filter(pk=fields["lead_id"]).exists():
        return "Choose the lead from the staff list."
    ids = fields.get("member_ids")
    if ids and StaffMember.objects.filter(pk__in=ids).count() != len(set(ids)):
        return "Choose members from the staff list."
    return None


def _save(team, fields):
    member_ids = fields.pop("member_ids", None)
    for field, value in fields.items():
        setattr(team, field, value)
    try:
        with transaction.atomic():
            team.save()
            if member_ids is not None:
                # the lead is always one of the team
                team.members.set(set(member_ids) | ({team.lead_id} if team.lead_id else set()))
            elif team.lead_id:
                team.members.add(team.lead_id)
            # projects that keep this team in sync follow it
            sync_team(team)
    except IntegrityError:
        return NAME_TAKEN
    return None


@router.get("", auth=LeadOr("teams.view"), response={200: TeamListOut})
def list_teams(request, params: Query[ListParams]):
    # without teams.view, a team lead sees the teams they lead
    teams = _teams().filter(pk__in=_reach(request.auth))
    return 200, list_response("Teams fetched.", teams, params, ["name", "description", "members__full_name"])


@router.get("/choices", auth=Allow("projects.team"), response={200: TeamListOut})
def team_choices(request):
    """Every active team, to add to a project."""
    return 200, success("Teams fetched.", list(_teams().filter(is_active=True).order_by("name")))


@router.post("", auth=Allow("teams.add"), response={201: TeamResponse, 400: TeamResponse})
def create_team(request, payload: TeamIn):
    fields = payload.dict()
    problem = _problem(fields) or _save(team := Team(), fields)
    if problem:
        return 400, error(problem)
    return 201, success("Team created.", _teams().get(pk=team.pk))


@router.patch(
    "/{int:team_id}", auth=Allow("teams.edit"),
    response={200: TeamResponse, 400: TeamResponse, 404: TeamResponse},
)
def update_team(request, team_id: int, payload: TeamUpdateIn):
    team = _reach(request.auth).filter(pk=team_id).first()
    if team is None:
        return 404, error(NOT_FOUND)
    fields = {k: v for k, v in payload.dict(exclude_unset=True).items() if v is not None or k == "lead_id"}
    if _outsiders(request.auth, team, fields):
        return 400, error("Choose only from the staff in your own teams.")
    problem = _problem(fields, team) or _save(team, fields)
    if problem:
        return 400, error(problem)
    return 200, success("Team updated.", _teams().get(pk=team.pk))


@router.delete("/{int:team_id}", auth=Allow("teams.delete"), response={200: TeamResponse, 404: TeamResponse})
def delete_team(request, team_id: int):
    team = _reach(request.auth).filter(pk=team_id).first()
    if team is None:
        return 404, error(NOT_FOUND)
    # people stay on their projects; only the group goes
    with transaction.atomic():
        for link in team.synced_projects.select_related("project"):
            release(link.project, team)
        team.delete()
    return 200, success("Team deleted.")
