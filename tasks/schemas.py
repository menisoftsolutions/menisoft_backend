import datetime
from typing import Annotated, List, Optional

from ninja import Schema
from pydantic import StringConstraints

from projects.schemas import StaffRefOut
from tasks.boards import BoardParams as SharedParams
from tasks.models import Task

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=200)]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=5000)]
Comment = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=5000)]


def _name(user, contact):
    return user.name if user else contact.name if contact else 'Someone who left'


class TaskProjectOut(Schema):
    id: int
    name: str
    key: str


class TeamRefOut(Schema):
    id: int
    name: str


class TaskOut(Schema):
    id: int
    key: str
    project: TaskProjectOut
    title: str
    kind: Task.Kind
    status: Task.Status
    priority: Task.Priority
    assignee: Optional[StaffRefOut] = None
    due_date: Optional[datetime.date] = None
    is_internal: bool
    comment_count: int = 0
    file_count: int = 0
    # may move it, and may finish it or take it back from done
    can_work: bool = False
    can_finish: bool = False
    # given to the one asking
    is_mine: bool = False
    # raised by the client, so it cannot be hidden from them
    is_ticket: bool
    raised_by: Optional[str] = None
    # the team a ticket is for
    team: Optional[TeamRefOut] = None
    created_at: datetime.datetime

    @staticmethod
    def resolve_raised_by(task):
        return task.raised_by.name if task.raised_by else None


class TaskBoardOut(Schema):
    tasks: List[TaskOut]
    # how many are done in the days asked for, and in all; only the latest come with the board
    done_found: int
    done_count: int


class BoardResponse(Schema):
    success: bool
    message: str
    data: Optional[TaskBoardOut] = None


class BoardParams(SharedParams):
    project: Optional[int] = None
    # only those given to the signed-in person
    mine: bool = False
    kind: Optional[Task.Kind] = None
    search: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] = ''


class CommentOut(Schema):
    id: int
    author: str
    text: str
    is_internal: bool
    created_at: datetime.datetime
    # written by the one asking, who may take it back
    is_mine: bool = False
    # from someone at the client
    is_client: bool = False

    @staticmethod
    def resolve_is_client(comment):
        return comment.contact_id is not None

    @staticmethod
    def resolve_author(comment):
        return _name(comment.author, comment.contact)


class FileOut(Schema):
    id: int
    name: str
    content_type: str
    size: int
    uploaded_by: str
    is_internal: bool
    created_at: datetime.datetime
    can_delete: bool = False
    # sent by the one asking
    is_mine: bool = False
    from_client: bool = False

    @staticmethod
    def resolve_from_client(task_file):
        return task_file.contact_id is not None

    @staticmethod
    def resolve_uploaded_by(task_file):
        return _name(task_file.uploaded_by, task_file.contact)


class TaskDetailOut(TaskOut):
    description: str
    created_by: str
    comments: List[CommentOut]
    files: List[FileOut]
    can_edit: bool = False
    can_delete: bool = False

    @staticmethod
    def resolve_created_by(task):
        return _name(task.created_by, task.raised_by)


class TaskResponse(Schema):
    success: bool
    message: str
    data: Optional[TaskDetailOut] = None


class TaskIn(Schema):
    project_id: int
    title: Title
    description: Text = ''
    kind: Task.Kind = Task.Kind.TASK
    priority: Task.Priority = Task.Priority.MEDIUM
    assignee_id: Optional[int] = None
    due_date: Optional[datetime.date] = None
    is_internal: bool = False


class TaskUpdateIn(Schema):
    """Only what is sent changes; assignee_id, team_id and due_date may be sent as null to clear them."""

    title: Optional[Title] = None
    description: Optional[Text] = None
    kind: Optional[Task.Kind] = None
    status: Optional[Task.Status] = None
    priority: Optional[Task.Priority] = None
    assignee_id: Optional[int] = None
    # a ticket's only
    team_id: Optional[int] = None
    due_date: Optional[datetime.date] = None
    is_internal: Optional[bool] = None


class CommentIn(Schema):
    text: Comment
    is_internal: bool = True


class FileUpdateIn(Schema):
    is_internal: bool


class TaskProjectChoiceOut(TaskProjectOut):
    # may add tasks to it
    can_work: bool
    # whose tasks they see on it: all, team (those of the teams they lead) or own
    reach: str


class ProjectChoicesResponse(Schema):
    success: bool
    message: str
    data: Optional[List[TaskProjectChoiceOut]] = None


class PersonOut(StaffRefOut):
    team_ids: List[int]

    @staticmethod
    def resolve_team_ids(staff):
        return [team.pk for team in staff.teams.all()]


class PeopleResponse(Schema):
    success: bool
    message: str
    data: Optional[List[PersonOut]] = None


class TeamsResponse(Schema):
    success: bool
    message: str
    data: Optional[List[TeamRefOut]] = None


class MessageOut(Schema):
    success: bool
    message: str
