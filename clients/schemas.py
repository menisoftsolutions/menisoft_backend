import datetime
from typing import Annotated, List, Optional

from ninja import Schema
from pydantic import StringConstraints

from branches.schemas import Address, Email, Name, Phone
from core.schemas import ListMeta, ListParams

Code = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)]
Gst = Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, max_length=20)]
Notes = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Password = Annotated[str, StringConstraints(max_length=128)]


class NamedOut(Schema):
    id: int
    name: str


class ProjectRefOut(Schema):
    id: int
    name: str
    key: str


class ClientOut(Schema):
    id: int
    name: str
    code: str
    industry: str
    gst_number: str
    phone: str
    email: str
    address: str
    city: str
    account_manager: Optional[NamedOut] = None
    notes: str
    is_active: bool
    project_count: int = 0
    login_count: int = 0
    created_at: datetime.datetime

    @staticmethod
    def resolve_account_manager(client):
        manager = client.account_manager
        return {'id': manager.id, 'name': manager.full_name} if manager else None


class ClientListParams(ListParams):
    pass


class ClientListOut(Schema):
    success: bool
    message: str
    data: Optional[List[ClientOut]] = None
    meta: Optional[ListMeta] = None


class ClientResponse(Schema):
    success: bool
    message: str
    data: Optional[ClientOut] = None


class TextResponse(Schema):
    success: bool
    message: str
    data: Optional[str] = None


class ClientCreateIn(Schema):
    name: Name
    code: Code
    industry: Short = ''
    gst_number: Gst = ''
    phone: Phone = ''
    email: Email = ''
    address: Address = ''
    city: Short = ''
    account_manager_id: Optional[int] = None
    notes: Notes = ''
    is_active: bool = True


class ClientUpdateIn(Schema):
    """Only what is sent changes; account_manager_id may be sent as null to clear it."""

    name: Optional[Name] = None
    code: Optional[Code] = None
    industry: Optional[Short] = None
    gst_number: Optional[Gst] = None
    phone: Optional[Phone] = None
    email: Optional[Email] = None
    address: Optional[Address] = None
    city: Optional[Short] = None
    account_manager_id: Optional[int] = None
    notes: Optional[Notes] = None
    is_active: Optional[bool] = None


class ContactOut(Schema):
    id: int
    name: str
    designation: str
    email: str
    phone: str
    is_owner: bool
    can_login: bool
    has_password: bool
    projects: List[ProjectRefOut]
    last_login: Optional[datetime.datetime] = None

    @staticmethod
    def resolve_has_password(contact):
        return bool(contact.password)

    @staticmethod
    def resolve_projects(contact):
        return list(contact.projects.all())


class ContactListOut(Schema):
    success: bool
    message: str
    data: Optional[List[ContactOut]] = None


class ContactResponse(Schema):
    success: bool
    message: str
    data: Optional[ContactOut] = None


class ContactIn(Schema):
    name: Name
    designation: Short = ''
    email: Email = ''
    phone: Phone = ''
    is_owner: bool = False
    project_ids: List[int] = []
    can_login: bool = False
    # blank keeps the one they have
    password: Password = ''


class ContactUpdateIn(Schema):
    name: Optional[Name] = None
    designation: Optional[Short] = None
    email: Optional[Email] = None
    phone: Optional[Phone] = None
    is_owner: Optional[bool] = None
    project_ids: Optional[List[int]] = None
    can_login: Optional[bool] = None
    password: Optional[Password] = None
