"""Tasks and bugs on a project's board."""

from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse
from django.utils import timezone
from ninja import File, Form, Query, Router
from ninja.files import UploadedFile

from accounts.access import Allow
from core.responses import error, success
from staff.files import BadFile, document_type
from staff.models import StaffMember
from tasks.access import Rights, TaskUser, teams_on
from tasks.boards import of_kind, with_done
from tasks.models import Task, TaskComment, TaskFile
from tasks.notices import tell_assignee, tell_comment, tell_file, tell_review, tell_team
from tasks.numbers import take_number
from tasks.schemas import (
    BoardParams,
    BoardResponse,
    CommentIn,
    FileUpdateIn,
    MessageOut,
    PeopleResponse,
    ProjectChoicesResponse,
    TaskIn,
    TaskResponse,
    TaskUpdateIn,
    TeamsResponse,
)

router = Router(tags=["Tasks"], auth=Allow())

NOT_FOUND = "Task not found."
NO_PROJECT = "Project not found."
NO_FILE = "File not found."
NOT_YOUR_FILE = "Only the one who added it, the project manager or a team lead can change this file."
NOT_ON_IT = "Only those on this project can do this."
# these may be cleared by sending null
CLEARABLE = ("assignee_id", "due_date", "team_id")


def _tasks():
    return Task.objects.select_related(
        "project__lead__user", "assignee__job_title", "assignee__user", "created_by", "raised_by",
        "team__lead__user",
    ).annotate(
        comment_count=Count("comments", distinct=True), file_count=Count("files", distinct=True),
    ).order_by(*Task._meta.ordering)


def _mark(task, rights):
    """Say on the task what this person may do with it."""
    task.can_work = rights.works(task.project_id)
    task.can_finish = rights.manages_task(task)
    task.is_mine = bool(task.assignee and task.assignee.user_id == rights.user.pk)
    task.can_edit = rights.edits_task(task)
    task.can_delete = rights.deletes
    return task


def _may_change(rights, task_file):
    project_id = task_file.task.project_id
    return rights.manages_task(task_file.task) or (
        rights.works(project_id) and task_file.uploaded_by_id == rights.user.pk)


def _find(rights, task_id):
    return _tasks().filter(rights.seen(), pk=task_id).first()


def _detail(rights, task_id):
    """The task as its sheet shows it, with its comments and files."""
    task = _tasks().prefetch_related(
        "comments__author", "comments__contact", "files__uploaded_by", "files__contact").get(pk=task_id)
    _mark(task, rights)
    for comment in task.comments.all():
        comment.is_mine = comment.author_id == rights.user.pk
    for task_file in task.files.all():
        task_file.can_delete = _may_change(rights, task_file)
        task_file.is_mine = task_file.uploaded_by_id == rights.user.pk
    return task


def _people(project):
    """Who a task can be given to: those on the project, and its manager."""
    return StaffMember.objects.filter(
        Q(project_memberships__project=project) | Q(pk=project.lead_id), is_active=True,
    ).select_related("job_title").prefetch_related("teams").distinct()


@router.get("", auth=TaskUser(), response={200: BoardResponse})
def board(request, params: Query[BoardParams]):
    rights = Rights(request.auth)
    tasks = _tasks().filter(rights.seen())
    if params.project:
        tasks = tasks.filter(project=params.project)
    else:
        tasks = tasks.filter(project__is_active=True)
    if params.mine:
        tasks = tasks.filter(assignee__user=request.auth)
    tasks = of_kind(tasks, params.tickets)
    if params.kind:
        tasks = tasks.filter(kind=params.kind)
    if params.search:
        match = Q(title__icontains=params.search) | Q(assignee__full_name__icontains=params.search)
        # SUD-12, or just 12
        key, _, number = params.search.rpartition("-")
        if number.isdecimal():
            match |= Q(number=int(number[:9]), **({"project__key__iexact": key} if key else {}))
        tasks = tasks.filter(match)
    rows, counts = with_done(tasks, params)
    return 200, success("Tasks fetched.", {"tasks": [_mark(t, rights) for t in rows], **counts})


# before the /{task_id} routes
@router.get("/projects", auth=TaskUser(), response={200: ProjectChoicesResponse})
def project_choices(request):
    """The projects whose tasks they see, for the filter and the form."""
    rights = Rights(request.auth)
    projects = rights.projects().filter(is_active=True).order_by("name")
    return 200, success("Projects fetched.", [
        {"id": p.pk, "name": p.name, "key": p.key, "can_work": rights.works(p.pk), "reach": rights.reach(p.pk)} for p in projects])


@router.get(
    "/projects/{int:project_id}/people", auth=TaskUser(),
    response={200: PeopleResponse, 404: PeopleResponse},
)
def people(request, project_id: int):
    project = Rights(request.auth).projects().filter(pk=project_id).first()
    if project is None:
        return 404, error(NO_PROJECT)
    return 200, success("People fetched.", list(_people(project)))


@router.get(
    "/projects/{int:project_id}/teams", auth=TaskUser(), response={200: TeamsResponse, 404: TeamsResponse})
def project_teams(request, project_id: int):
    """Those a ticket can be sent to."""
    project = Rights(request.auth).projects().filter(pk=project_id).first()
    if project is None:
        return 404, error(NO_PROJECT)
    return 200, success("Teams fetched.", list(teams_on(project)))


@router.post(
    "", auth=TaskUser(),
    response={201: TaskResponse, 400: TaskResponse, 403: TaskResponse, 404: TaskResponse},
)
def create_task(request, payload: TaskIn):
    rights = Rights(request.auth)
    project = rights.projects().filter(pk=payload.project_id).first()
    if project is None:
        return 404, error(NO_PROJECT)
    if not rights.works(project.pk):
        return 403, error(NOT_ON_IT)
    fields = payload.dict()
    if fields["assignee_id"] and not _people(project).filter(pk=fields["assignee_id"]).exists():
        return 400, error("Choose someone who is on this project.")
    with transaction.atomic():
        task = Task.objects.create(**fields, number=take_number(project), created_by=request.auth)
        tell_assignee(task, request.auth)
    return 201, success(f"{task.key} created.", _detail(rights, task.pk))


@router.get("/{int:task_id}", auth=TaskUser(), response={200: TaskResponse, 404: TaskResponse})
def get_task(request, task_id: int):
    rights = Rights(request.auth)
    if _find(rights, task_id) is None:
        return 404, error(NOT_FOUND)
    return 200, success("Task fetched.", _detail(rights, task_id))


@router.patch(
    "/{int:task_id}", auth=TaskUser(),
    response={200: TaskResponse, 400: TaskResponse, 403: TaskResponse, 404: TaskResponse},
)
def update_task(request, task_id: int, payload: TaskUpdateIn):
    rights = Rights(request.auth)
    task = _find(rights, task_id)
    if task is None:
        return 404, error(NOT_FOUND)
    changes = {
        field: value for field, value in payload.dict(exclude_unset=True).items()
        if (value is not None or field in CLEARABLE) and value != getattr(task, field)
    }
    status = changes.pop("status", None)
    if changes and not rights.edits_task(task):
        return 403, error("Only the one who added it, the project manager or a team lead can change this.")
    if status and not rights.works(task.project_id):
        return 403, error(NOT_ON_IT)
    if status and Task.Status.DONE in (status, task.status) and not rights.manages_task(task):
        return 403, error("Only the project manager or a team lead can finish a task or reopen it.")
    if changes.get("assignee_id") and not _people(task.project).filter(pk=changes["assignee_id"]).exists():
        return 400, error("Choose someone who is on this project.")
    if changes.get("team_id") and not (
            task.is_ticket and teams_on(task.project).filter(pk=changes["team_id"]).exists()):
        return 400, error("Choose a team working on this project.")

    if changes.get("is_internal") and task.is_ticket:
        return 400, error("The client raised this, so it cannot be hidden from them.")

    for field, value in changes.items():
        setattr(task, field, value)
    if status:
        task.status = status
        task.done_at = timezone.now() if status == Task.Status.DONE else None
    team = task.for_team
    if team and task.assignee_id and not team.members.filter(pk=task.assignee_id).exists():
        if changes.get("assignee_id"):
            return 400, error(f"This ticket is for {team.name}. Choose someone in that team.")
        # sent to another team: its lead chooses anew
        task.assignee = None
    with transaction.atomic():
        task.save()
        if team and "team_id" in changes:
            tell_team(task, request.auth)
        if changes.get("assignee_id"):
            tell_assignee(task, request.auth)
        if status == Task.Status.REVIEW:
            tell_review(task, request.auth)
    return 200, success(f"{task.key} saved.", _detail(rights, task.pk))


@router.delete(
    "/{int:task_id}", auth=TaskUser(),
    response={200: MessageOut, 403: MessageOut, 404: MessageOut},
)
def delete_task(request, task_id: int):
    rights = Rights(request.auth)
    task = _find(rights, task_id)
    if task is None:
        return 404, error(NOT_FOUND)
    if not rights.deletes:
        return 403, error("You cannot delete tasks.")
    key = task.key
    with transaction.atomic():
        task.delete()
    return 200, success(f"{key} deleted.")


@router.post(
    "/{int:task_id}/comments", auth=TaskUser(),
    response={201: TaskResponse, 403: TaskResponse, 404: TaskResponse},
)
def add_comment(request, task_id: int, payload: CommentIn):
    rights = Rights(request.auth)
    task = _find(rights, task_id)
    if task is None:
        return 404, error(NOT_FOUND)
    if not rights.works(task.project_id):
        return 403, error(NOT_ON_IT)
    with transaction.atomic():
        tell_comment(TaskComment.objects.create(task=task, author=request.auth, **payload.dict()))
    return 201, success("Comment added.", _detail(rights, task.pk))


@router.delete(
    "/{int:task_id}/comments/{int:comment_id}", auth=TaskUser(),
    response={200: TaskResponse, 404: TaskResponse},
)
def delete_comment(request, task_id: int, comment_id: int):
    """Take back one's own."""
    rights = Rights(request.auth)
    comment = TaskComment.objects.filter(pk=comment_id, task=task_id, author=request.auth).first()
    if comment is None or _find(rights, task_id) is None:
        return 404, error("Comment not found.")
    comment.delete()
    return 200, success("Comment deleted.", _detail(rights, task_id))


@router.post(
    "/{int:task_id}/files", auth=TaskUser(),
    response={201: TaskResponse, 400: TaskResponse, 403: TaskResponse, 404: TaskResponse},
)
def add_file(request, task_id: int, file: File[UploadedFile], is_internal: Form[bool] = True):
    rights = Rights(request.auth)
    task = _find(rights, task_id)
    if task is None:
        return 404, error(NOT_FOUND)
    if not rights.works(task.project_id):
        return 403, error(NOT_ON_IT)
    try:
        content_type = document_type(file)
    except BadFile as bad:
        return 400, error(str(bad))
    with transaction.atomic():
        tell_file(TaskFile.objects.create(
            task=task, name=(file.name or "file")[-150:], file=file, content_type=content_type, size=file.size,
            uploaded_by=request.auth, is_internal=is_internal))
    return 201, success("File added.", _detail(rights, task.pk))


def _file(rights, task_id, file_id):
    if _find(rights, task_id) is None:
        return None
    return TaskFile.objects.filter(pk=file_id, task=task_id).select_related("task").first()


@router.get("/{int:task_id}/files/{int:file_id}", auth=TaskUser(), response={404: MessageOut})
def get_file(request, task_id: int, file_id: int):
    task_file = _file(Rights(request.auth), task_id, file_id)
    if task_file is None:
        return 404, error(NO_FILE)
    try:
        response = FileResponse(task_file.file.open(), content_type=task_file.content_type, filename=task_file.name)
    except FileNotFoundError:
        return 404, error(NO_FILE)
    response["Cache-Control"] = "private, no-store"
    return response


@router.patch(
    "/{int:task_id}/files/{int:file_id}", auth=TaskUser(),
    response={200: TaskResponse, 403: TaskResponse, 404: TaskResponse},
)
def update_file(request, task_id: int, file_id: int, payload: FileUpdateIn):
    """Show it to the client, or keep it from them again."""
    rights = Rights(request.auth)
    task_file = _file(rights, task_id, file_id)
    if task_file is None:
        return 404, error(NO_FILE)
    if not _may_change(rights, task_file) or task_file.contact_id:
        return 403, error(NOT_YOUR_FILE)
    task_file.is_internal = payload.is_internal
    task_file.save(update_fields=["is_internal"])
    return 200, success("File saved.", _detail(rights, task_id))


@router.delete(
    "/{int:task_id}/files/{int:file_id}", auth=TaskUser(),
    response={200: TaskResponse, 403: TaskResponse, 404: TaskResponse},
)
def delete_task_file(request, task_id: int, file_id: int):
    rights = Rights(request.auth)
    task_file = _file(rights, task_id, file_id)
    if task_file is None:
        return 404, error(NO_FILE)
    if not _may_change(rights, task_file):
        return 403, error(NOT_YOUR_FILE)
    with transaction.atomic():
        task_file.delete()
    return 200, success("File deleted.", _detail(rights, task_id))
