import datetime
from typing import Annotated, List, Optional

from ninja import Schema
from pydantic import AfterValidator, Field, StringConstraints

from core.schemas import ListMeta, ListParams
from projects.models import Project

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=150)]
# two to ten letters or digits, starting with a letter: KAV, CRM2
Key = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r'^[A-Za-z][A-Za-z0-9]{1,9}$')]
Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
# one or more, each once, in the order chosen
Kinds = Annotated[List[Project.Kind], Field(min_length=1), AfterValidator(lambda kinds: list(dict.fromkeys(kinds)))]


class NamedOut(Schema):
    id: int
    name: str


class ClientRefOut(Schema):
    id: int
    name: str
    code: str


class ContactRefOut(Schema):
    id: int
    name: str
    is_owner: bool


class ProjectRefOut(Schema):
    id: int
    name: str
    key: str
    status: Project.Status
    client: ClientRefOut


class ProjectOut(Schema):
    id: int
    name: str
    key: str
    client: ClientRefOut
    kinds: List[Project.Kind]
    status: Project.Status
    description: str
    start_date: Optional[datetime.date] = None
    deadline: Optional[datetime.date] = None
    lead: Optional[NamedOut] = None
    member_count: int = 0
    # the client's people who can see it in the portal: owners, and those given it
    contacts: List[ContactRefOut]
    is_active: bool

    @staticmethod
    def resolve_lead(project):
        return {'id': project.lead.id, 'name': project.lead.full_name} if project.lead else None

    @staticmethod
    def resolve_contacts(project):
        given = {contact.pk for contact in project.contacts.all()}
        return [c for c in project.client.contacts.all() if c.can_login and (c.is_owner or c.pk in given)]


class ProjectListParams(ListParams):
    client: Optional[int] = None
    status: Optional[Project.Status] = None


class ProjectListOut(Schema):
    success: bool
    message: str
    data: Optional[List[ProjectOut]] = None
    meta: Optional[ListMeta] = None


class ProjectResponse(Schema):
    success: bool
    message: str
    data: Optional[ProjectOut] = None


class ProjectCreateIn(Schema):
    client_id: int
    name: Name
    key: Key
    kinds: Kinds = [Project.Kind.WEBSITE]
    status: Project.Status = Project.Status.PLANNING
    description: Text = ''
    start_date: Optional[datetime.date] = None
    deadline: Optional[datetime.date] = None
    lead_id: Optional[int] = None
    is_active: bool = True


class ProjectUpdateIn(Schema):
    """Only what is sent changes; the dates and lead_id may be sent as null to clear them."""

    client_id: Optional[int] = None
    name: Optional[Name] = None
    key: Optional[Key] = None
    kinds: Optional[Kinds] = None
    status: Optional[Project.Status] = None
    description: Optional[Text] = None
    start_date: Optional[datetime.date] = None
    deadline: Optional[datetime.date] = None
    lead_id: Optional[int] = None
    is_active: Optional[bool] = None


class StaffRefOut(Schema):
    id: int
    full_name: str
    employee_id: str
    job_title: str
    photo: Optional[str] = None

    @staticmethod
    def resolve_job_title(staff):
        return staff.job_title.name

    @staticmethod
    def resolve_photo(staff):
        return staff.photo_name


class MemberOut(Schema):
    id: int
    staff: StaffRefOut
    team: Optional[NamedOut] = None
    # here through a team kept in sync
    via_sync: bool


class MemberListOut(Schema):
    success: bool
    message: str
    data: Optional[List[MemberOut]] = None


class MemberResponse(Schema):
    success: bool
    message: str
    data: Optional[MemberOut] = None


class MembersIn(Schema):
    """Everyone in a team, or the people chosen; those already on it stay as they are."""

    team_id: Optional[int] = None
    staff_ids: List[int] = []
    # with a team: who joins or leaves it later joins or leaves the project too
    keep_in_sync: bool = False


class StaffProjectOut(Schema):
    """A project someone works on, for their profile."""

    id: int
    project: ProjectRefOut

    @staticmethod
    def resolve_project(member):
        return member.project


class StaffProjectListOut(Schema):
    success: bool
    message: str
    data: Optional[List[StaffProjectOut]] = None


class SyncedTeamOut(Schema):
    team: NamedOut


class SyncedTeamListOut(Schema):
    success: bool
    message: str
    data: Optional[List[SyncedTeamOut]] = None
