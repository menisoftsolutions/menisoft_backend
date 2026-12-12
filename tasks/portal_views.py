"""The client's side: the work on their projects and who does it, and the tickets they raise.

Never here: tasks, comments and files kept for staff, and anything about staff but their name, photo,
designation and team.
"""

import datetime
from typing import List, Optional

from django.db import transaction
from django.db.models import Count, Q
from django.http import FileResponse
from django.utils import timezone
from ninja import File, Query, Router, Schema
from ninja.files import UploadedFile

from clients.portal_auth import ClientAuth
from core.responses import error, success
from projects.models import ProjectMember
from staff.files import BadFile, document_type
from staff.models import StaffMember
from tasks.access import teams_on
from tasks.boards import BoardParams, of_kind, with_done
from tasks.models import Task, TaskComment, TaskFile
from tasks.notices import tell_comment, tell_file, tell_raised
from tasks.numbers import take_number
from tasks.schemas import Comment, Text, Title

router = Router(tags=["Client portal"], auth=ClientAuth())

NO_PROJECT = "Project not found."
NO_TASK = "Task not found."
NO_FILE = "File not found."


class PersonOut(Schema):
    id: int
    name: str
    designation: str
    photo: Optional[str] = None

    @staticmethod
    def resolve_name(staff):
        return staff.full_name

    @staticmethod
    def resolve_designation(staff):
        return staff.job_title.name

    @staticmethod
    def resolve_photo(staff):
        return staff.photo_name


class PortalTaskOut(Schema):
    id: int
    key: str
    title: str
    kind: Task.Kind
    status: Task.Status
    assignee: Optional[PersonOut] = None
    due_date: Optional[datetime.date] = None
    comment_count: int = 0
    file_count: int = 0
    is_ticket: bool
    created_at: datetime.datetime
    # the team their ticket is with
    team: Optional[str] = None
    # who at the client raised it
    raised_by: Optional[str] = None

    @staticmethod
    def resolve_team(task):
        return task.for_team.name if task.for_team else None

    @staticmethod
    def resolve_raised_by(task):
        return task.raised_by.name if task.raised_by else None


class PortalCommentOut(Schema):
    id: int
    author: str
    is_client: bool
    is_mine: bool = False
    text: str
    created_at: datetime.datetime

    @staticmethod
    def resolve_author(comment):
        writer = comment.author or comment.contact
        return writer.name if writer else 'Menisoft'

    @staticmethod
    def resolve_is_client(comment):
        return comment.contact_id is not None


class PortalFileOut(Schema):
    id: int
    name: str
    content_type: str
    size: int
    author: str
    is_client: bool
    is_mine: bool = False
    created_at: datetime.datetime

    @staticmethod
    def resolve_author(task_file):
        sender = task_file.uploaded_by or task_file.contact
        return sender.name if sender else 'Menisoft'

    @staticmethod
    def resolve_is_client(task_file):
        return task_file.contact_id is not None


def _shown(words, reader):
    """What is not kept for staff, marking the reader's own."""
    shown = list(words.filter(is_internal=False))
    for word in shown:
        word.is_mine = word.contact_id == reader.pk
    return shown


class PortalTaskDetailOut(PortalTaskOut):
    description: str
    comments: List[PortalCommentOut]
    files: List[PortalFileOut]

    @staticmethod
    def resolve_comments(task):
        return _shown(task.comments.select_related("author", "contact"), task.reader)

    @staticmethod
    def resolve_files(task):
        return _shown(task.files.select_related("uploaded_by", "contact"), task.reader)


class RaiseIn(Schema):
    title: Title
    description: Text = ''
    kind: Task.Kind = Task.Kind.BUG
    # none when it is for any team
    team_id: Optional[int] = None


class PortalCommentIn(Schema):
    text: Comment


def _tasks(contact):
    """The tasks they may see."""
    return Task.objects.filter(project__in=contact.visible_projects(), is_internal=False).select_related(
        "project", "assignee__job_title", "raised_by", "team",
    ).annotate(
        comment_count=Count("comments", filter=Q(comments__is_internal=False), distinct=True),
        file_count=Count("files", filter=Q(files__is_internal=False), distinct=True),
    ).order_by(*Task._meta.ordering)


def _detail(task, reader):
    task.reader = reader
    return PortalTaskDetailOut.from_orm(task).dict()


@router.get("/projects/{int:project_id}/tasks", response={200: dict, 404: dict})
def board(request, project_id: int, params: Query[BoardParams]):
    if not request.auth.visible_projects().filter(pk=project_id).exists():
        return 404, error(NO_PROJECT)
    tasks = of_kind(_tasks(request.auth).filter(project=project_id), params.tickets)
    rows, counts = with_done(tasks, params)
    return 200, success("Tasks fetched.", {"tasks": [PortalTaskOut.from_orm(task).dict() for task in rows], **counts})


@router.get("/summary", response={200: dict})
def summary(request):
    """What they have raised, and how far the work on each of their projects is, for their profile."""
    work = Q(is_ticket=False) | Q(assignee__isnull=False)
    done = Q(status=Task.Status.DONE)
    seen = Task.objects.filter(project__in=request.auth.visible_projects(), is_internal=False)
    raised = seen.filter(raised_by=request.auth)
    return 200, success("Summary fetched.", {
        "tickets_raised": raised.count(),
        "tickets_open": raised.exclude(done).count(),
        "projects": list(seen.order_by().values("project_id").annotate(
            tasks=Count("pk", filter=work), tasks_done=Count("pk", filter=work & done),
            open_tickets=Count("pk", filter=Q(is_ticket=True) & ~done))),
    })


# on the overview's chart
WEEKS = 8


@router.get("/projects/{int:project_id}/weeks", response={200: dict, 404: dict})
def weeks(request, project_id: int):
    """How much work came in and was finished in each of the last weeks, this one included."""
    if not request.auth.visible_projects().filter(pk=project_id).exists():
        return 404, error(NO_PROJECT)
    today = timezone.localdate()
    this_week = today - datetime.timedelta(days=today.weekday())
    first = this_week - datetime.timedelta(weeks=WEEKS - 1)
    rows = [{"start": first + datetime.timedelta(weeks=i), "added": 0, "finished": 0} for i in range(WEEKS)]
    work = of_kind(_tasks(request.auth).filter(project=project_id), False).order_by()
    for field, name in (("created_at", "added"), ("done_at", "finished")):
        for moment in work.filter(**{f"{field}__date__gte": first}).values_list(field, flat=True):
            rows[(timezone.localdate(moment) - first).days // 7][name] += 1
    return 200, success("Weeks fetched.", rows)


@router.get("/projects/{int:project_id}/teams", response={200: dict, 404: dict})
def teams(request, project_id: int):
    """Those a ticket can be sent to, and what each does."""
    project = request.auth.visible_projects().filter(pk=project_id).first()
    if project is None:
        return 404, error(NO_PROJECT)
    return 200, success("Teams fetched.", [
        {"id": team.pk, "name": team.name, "description": team.description} for team in teams_on(project)])


@router.post("/projects/{int:project_id}/tasks", response={201: dict, 400: dict, 404: dict})
def raise_ticket(request, project_id: int, payload: RaiseIn):
    """A bug or a request from them, for a lead at Menisoft to give to someone."""
    project = request.auth.visible_projects().filter(pk=project_id).first()
    if project is None:
        return 404, error(NO_PROJECT)
    if payload.team_id and not teams_on(project).filter(pk=payload.team_id).exists():
        return 400, error("Choose a team working on this project.")
    with transaction.atomic():
        task = Task.objects.create(
            **payload.dict(), project=project, number=take_number(project), raised_by=request.auth,
            is_ticket=True)
        tell_raised(task)
    return 201, success(f"{task.key} raised.", _detail(_tasks(request.auth).get(pk=task.pk), request.auth))


@router.get("/tasks/{int:task_id}", response={200: dict, 404: dict})
def get_task(request, task_id: int):
    task = _tasks(request.auth).filter(pk=task_id).first()
    if task is None:
        return 404, error(NO_TASK)
    return 200, success("Task fetched.", _detail(task, request.auth))


@router.post("/tasks/{int:task_id}/comments", response={201: dict, 404: dict})
def add_comment(request, task_id: int, payload: PortalCommentIn):
    task = _tasks(request.auth).filter(pk=task_id).first()
    if task is None:
        return 404, error(NO_TASK)
    with transaction.atomic():
        tell_comment(TaskComment.objects.create(
            task=task, contact=request.auth, text=payload.text, is_internal=False))
    return 201, success("Comment added.", _detail(_tasks(request.auth).get(pk=task_id), request.auth))


@router.post("/tasks/{int:task_id}/files", response={201: dict, 400: dict, 404: dict})
def add_file(request, task_id: int, file: File[UploadedFile]):
    task = _tasks(request.auth).filter(pk=task_id).first()
    if task is None:
        return 404, error(NO_TASK)
    try:
        content_type = document_type(file)
    except BadFile as bad:
        return 400, error(str(bad))
    with transaction.atomic():
        tell_file(TaskFile.objects.create(
            task=task, name=(file.name or "file")[-150:], file=file, content_type=content_type, size=file.size,
            contact=request.auth, is_internal=False))
    return 201, success("File added.", _detail(_tasks(request.auth).get(pk=task_id), request.auth))


def _send(field_file, content_type, name=None):
    """Private, so it comes through the API with the sign-in, not by URL."""
    try:
        response = FileResponse(field_file.open(), content_type=content_type, filename=name or "")
    except FileNotFoundError:
        return 404, error(NO_FILE)
    response["Cache-Control"] = "private, no-store"
    return response


@router.get("/tasks/{int:task_id}/files/{int:file_id}", response={404: dict})
def get_file(request, task_id: int, file_id: int):
    task_file = TaskFile.objects.filter(
        pk=file_id, task=task_id, is_internal=False, task__in=_tasks(request.auth).values("pk")).first()
    return _send(task_file.file, task_file.content_type, task_file.name) if task_file else (404, error(NO_FILE))


@router.get("/staff/{int:staff_id}/photo", response={404: dict})
def get_photo(request, staff_id: int):
    """Of someone who runs or works on one of their projects, or has one of its tasks."""
    projects = request.auth.visible_projects()
    staff = StaffMember.objects.filter(
        Q(pk__in=ProjectMember.objects.filter(project__in=projects).values("staff"))
        | Q(pk__in=projects.values("lead"))
        | Q(pk__in=_tasks(request.auth).order_by().values("assignee")), pk=staff_id).first()
    return _send(staff.photo, "image/webp") if staff and staff.photo else (404, error(NO_FILE))
