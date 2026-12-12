"""Projects, each for one client."""

from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from ninja import Query, Router

from ninja_jwt.authentication import JWTAuth

from accounts.access import Allow
from clients.models import Client
from core.lists import list_response
from core.responses import error, success
from projects.access import ProjectViewer
from projects.models import Project, ProjectMember, ProjectTeam
from projects.schemas import (
    MemberListOut,
    MemberResponse,
    MembersIn,
    ProjectCreateIn,
    ProjectListOut,
    ProjectListParams,
    ProjectResponse,
    ProjectUpdateIn,
    StaffProjectListOut,
    SyncedTeamListOut,
)
from projects.sync import release, sync_project
from staff.access import StaffViewer, visible_staff
from staff.models import StaffMember
from teams.models import Team

router = Router(tags=["Projects"], auth=Allow())

NOT_FOUND = "Project not found."
KEY_TAKEN = "Another project already uses this key."
# these may be cleared by sending null
CLEARABLE = ("start_date", "deadline", "lead_id")


def _projects():
    return Project.objects.select_related("client", "lead").prefetch_related("contacts", "client__contacts").annotate(
        member_count=Count("members", distinct=True))


def _problem(fields, project=None):
    if fields.get("key") and Project.objects.filter(key__iexact=fields["key"]).exclude(
            pk=project.pk if project else None).exists():
        return KEY_TAKEN
    if fields.get("client_id") is not None and not Client.objects.filter(pk=fields["client_id"]).exists():
        return "Choose a client from the list."
    if fields.get("lead_id") is not None and not StaffMember.objects.filter(pk=fields["lead_id"]).exists():
        return "Choose a project manager from the staff list."
    start = fields.get("start_date", project.start_date if project else None)
    deadline = fields.get("deadline", project.deadline if project else None)
    if start and deadline and deadline < start:
        return "The deadline cannot be before the start date."
    return None


@router.get("", auth=Allow("projects.view", "clients.view"), response={200: ProjectListOut})
def list_projects(request, params: Query[ProjectListParams]):
    filters = {}
    if params.client:
        filters["client_id"] = params.client
    if params.status:
        filters["status"] = params.status
    return 200, list_response(
        "Projects fetched.", _projects(), params, ["name", "key", "client__name", "client__code"], **filters)


# before the /{project_id} routes; anyone signed in, as it only lists their own
@router.get("/mine", auth=JWTAuth(), response={200: ProjectListOut})
def my_projects(request):
    """The active projects the signed-in person runs or works on."""
    staff = getattr(request.auth, "staff_member", None)
    if staff is None:
        return 200, success("Your projects fetched.", [])
    theirs = Project.objects.filter(Q(members__staff=staff) | Q(lead=staff))
    projects = _projects().filter(pk__in=theirs, is_active=True)
    return 200, success("Your projects fetched.", list(projects))


@router.post("", auth=Allow("projects.add"), response={201: ProjectResponse, 400: ProjectResponse})
def create_project(request, payload: ProjectCreateIn):
    fields = payload.dict()
    problem = _problem(fields)
    if problem:
        return 400, error(problem)
    try:
        with transaction.atomic():
            project = Project.objects.create(**fields)
    except IntegrityError:
        return 400, error(KEY_TAKEN)
    return 201, success("Project created.", _projects().get(pk=project.pk))


@router.get("/{int:project_id}", auth=ProjectViewer(), response={200: ProjectResponse, 404: ProjectResponse})
def get_project(request, project_id: int):
    project = _projects().filter(pk=project_id).first()
    if project is None:
        return 404, error(NOT_FOUND)
    return 200, success("Project fetched.", project)


@router.patch(
    "/{int:project_id}", auth=Allow("projects.edit"),
    response={200: ProjectResponse, 400: ProjectResponse, 404: ProjectResponse},
)
def update_project(request, project_id: int, payload: ProjectUpdateIn):
    project = Project.objects.filter(pk=project_id).first()
    if project is None:
        return 404, error(NOT_FOUND)
    changes = {
        field: value for field, value in payload.dict(exclude_unset=True).items()
        if value is not None or field in CLEARABLE
    }
    problem = _problem(changes, project)
    if problem:
        return 400, error(problem)
    moved = "client_id" in changes and changes["client_id"] != project.client_id
    for field, value in changes.items():
        setattr(project, field, value)
    try:
        with transaction.atomic():
            project.save()
            # the old client's people no longer see it
            if moved:
                project.contacts.clear()
    except IntegrityError:
        return 400, error(KEY_TAKEN)
    return 200, success("Project updated.", _projects().get(pk=project.pk))


@router.delete(
    "/{int:project_id}", auth=Allow("projects.delete"),
    response={200: ProjectResponse, 404: ProjectResponse},
)
def delete_project(request, project_id: int):
    project = Project.objects.filter(pk=project_id).first()
    if project is None:
        return 404, error(NOT_FOUND)
    project.delete()
    return 200, success("Project deleted.")


# The Menisoft people working on it

def _members(project):
    return project.members.select_related("staff__job_title", "team")


@router.get(
    "/of-staff/{int:staff_id}", auth=StaffViewer("staff.view", "projects.view"),
    response={200: StaffProjectListOut, 404: StaffProjectListOut},
)
def staff_projects(request, staff_id: int):
    if not visible_staff(request.auth, "staff.view", "projects.view").filter(pk=staff_id).exists():
        return 404, error("Staff member not found.")
    memberships = ProjectMember.objects.select_related("project__client").filter(
        staff_id=staff_id, project__is_active=True).order_by("project__client__name", "project__name")
    return 200, success("Projects fetched.", list(memberships))


@router.get(
    "/{int:project_id}/members", auth=ProjectViewer(),
    response={200: MemberListOut, 404: MemberListOut},
)
def list_members(request, project_id: int):
    project = Project.objects.filter(pk=project_id).first()
    if project is None:
        return 404, error(NOT_FOUND)
    return 200, success("Team fetched.", list(_members(project)))


@router.post(
    "/{int:project_id}/members", auth=Allow("projects.team"),
    response={200: MemberListOut, 400: MemberListOut, 404: MemberListOut},
)
def add_members(request, project_id: int, payload: MembersIn):
    project = Project.objects.filter(pk=project_id).first()
    if project is None:
        return 404, error(NOT_FOUND)
    team = None
    staff_ids = set(payload.staff_ids)
    if payload.team_id is not None:
        team = Team.objects.filter(pk=payload.team_id).first()
        if team is None:
            return 400, error("Choose a team from the list.")
        staff_ids |= set(team.members.filter(is_active=True).values_list("pk", flat=True))
    if payload.keep_in_sync and team is None:
        return 400, error("Only a team can be kept in sync.")
    if not staff_ids and not payload.keep_in_sync:
        return 400, error("Choose a team or at least one person.")
    if StaffMember.objects.filter(pk__in=staff_ids).count() != len(staff_ids):
        return 400, error("Choose people from the staff list.")
    already = set(project.members.values_list("staff_id", flat=True))
    with transaction.atomic():
        if payload.keep_in_sync:
            ProjectTeam.objects.get_or_create(project=project, team=team)
            sync_project(project)
        else:
            ProjectMember.objects.bulk_create([
                ProjectMember(project=project, staff_id=staff_id, team=team)
                for staff_id in staff_ids - already
            ])
    return 200, success("Team updated.", list(_members(project)))


@router.delete(
    "/{int:project_id}/members/{int:member_id}", auth=Allow("projects.team"),
    response={200: MemberResponse, 400: MemberResponse, 404: MemberResponse},
)
def remove_member(request, project_id: int, member_id: int):
    member = ProjectMember.objects.filter(pk=member_id, project_id=project_id).first()
    if member is None:
        return 404, error("Not on this project.")
    if member.via_sync:
        return 400, error(
            f"{member.staff.full_name} is here through {member.team.name}, which is kept in sync. "
            "Take them out of the team, or stop syncing it.")
    member.delete()
    return 200, success("Removed from the project.")


@router.get(
    "/{int:project_id}/teams", auth=ProjectViewer(),
    response={200: SyncedTeamListOut, 404: SyncedTeamListOut},
)
def synced_teams(request, project_id: int):
    project = Project.objects.filter(pk=project_id).first()
    if project is None:
        return 404, error(NOT_FOUND)
    return 200, success("Synced teams fetched.", list(project.synced_teams.select_related("team")))


@router.delete(
    "/{int:project_id}/teams/{int:team_id}", auth=Allow("projects.team"),
    response={200: MemberListOut, 404: MemberListOut},
)
def stop_syncing(request, project_id: int, team_id: int):
    project = Project.objects.filter(pk=project_id).first()
    if project is None or not project.synced_teams.filter(team_id=team_id).exists():
        return 404, error("This team is not kept in sync here.")
    with transaction.atomic():
        release(project, Team.objects.get(pk=team_id))
    return 200, success("Stopped syncing. Everyone stays on the project.", list(_members(project)))
