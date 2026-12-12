from typing import Annotated, List, Optional

from ninja import Schema
from pydantic import StringConstraints

from core.schemas import ListMeta


class LoginIn(Schema):
    # an email address, or a phone number in any common spelling
    email_or_phone: str
    password: str


class TokenData(Schema):
    access_token: str
    refresh_token: str


class LoginOut(Schema):
    success: bool
    message: str
    data: Optional[TokenData] = None


class RefreshIn(Schema):
    refresh_token: str


class RefreshOut(Schema):
    success: bool
    message: str
    # Both tokens: the refresh token is rotated on every use.
    data: Optional[TokenData] = None


class LogoutIn(Schema):
    refresh_token: str


class MessageOut(Schema):
    success: bool
    message: str
    data: None = None


class MeOut(Schema):
    id: int
    name: str
    email: str
    phone_number: str
    is_active: bool
    is_superuser: bool
    # the role's name
    role: Optional[str] = None
    permissions: List[str]
    # leads a team, so decides its leave requests first
    leads_team: bool = False

    @staticmethod
    def resolve_leads_team(user):
        from teams.leading import leads_a_team
        return leads_a_team(user)

    @staticmethod
    def resolve_email(user):
        return user.email or ''

    @staticmethod
    def resolve_role(user):
        return user.role.name if user.role else None

    @staticmethod
    def resolve_permissions(user):
        return sorted(user.permissions)


class MeResponse(Schema):
    success: bool
    message: str
    data: Optional[MeOut] = None


class ChangeMyPasswordIn(Schema):
    current_password: str
    new_password: str
    confirm_password: str


# Roles

class PermissionOut(Schema):
    code: str
    name: str
    module: str


class PermissionListOut(Schema):
    success: bool
    message: str
    data: Optional[List[PermissionOut]] = None


class RoleOut(Schema):
    id: int
    name: str
    description: str
    # their codes
    permissions: List[str]
    is_active: bool
    user_count: int

    @staticmethod
    def resolve_permissions(role):
        return sorted(role.codes)


class RoleListOut(Schema):
    success: bool
    message: str
    data: Optional[List[RoleOut]] = None
    meta: Optional[ListMeta] = None


class RoleResponse(Schema):
    success: bool
    message: str
    data: Optional[RoleOut] = None


class RoleIn(Schema):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] = ''
    permissions: List[str] = []
    is_active: bool = True
