"""The client portal: their people sign in and see the projects open to them."""

import datetime
from typing import List, Optional

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.utils import timezone
from ninja import Router, Schema
from ninja.throttling import AnonRateThrottle

from accounts.models import normalize_phone
from clients.models import ClientContact
from clients.portal_auth import ClientAuth, end, rotate, tokens_for
from core.responses import error, success
from projects.models import Project

router = Router(tags=["Client portal"], auth=ClientAuth())

INVALID = "Invalid email/mobile number or password."
EXPIRED = "Your session has ended. Please sign in again."


class LoginIn(Schema):
    email_or_phone: str
    password: str


class RefreshIn(Schema):
    refresh_token: str


class PasswordIn(Schema):
    current_password: str
    new_password: str
    confirm_password: str


def _person(staff):
    return {
        'id': staff.pk, 'name': staff.full_name, 'designation': staff.job_title.name, 'photo': staff.photo_name,
        'teams': [team.name for team in staff.teams.all() if team.is_active],
    }


class PortalProjectOut(Schema):
    id: int
    name: str
    key: str
    kinds: List[Project.Kind]
    kind_labels: List[str]
    status: Project.Status
    status_label: str
    description: str
    start_date: Optional[datetime.date] = None
    deadline: Optional[datetime.date] = None
    # who at Menisoft runs it, the one person whose phone and email they get
    manager: Optional[dict] = None
    # the Menisoft people on it, with nothing more than this about them
    team: List[dict] = []
    # those same people by team, each led by one of them; someone may be in more than one
    teams: List[dict] = []

    @staticmethod
    def resolve_kind_labels(project):
        return project.kind_labels

    @staticmethod
    def resolve_status_label(project):
        return project.get_status_display()

    @staticmethod
    def resolve_manager(project):
        lead = project.lead
        return {**_person(lead), 'phone': lead.phone, 'email': lead.email} if lead and lead.is_active else None

    @staticmethod
    def resolve_teams(project):
        from tasks.access import teams_on

        on_it = set(project.members.filter(staff__is_active=True).values_list('staff_id', flat=True))
        return [
            {'id': team.pk, 'name': team.name, 'description': team.description, 'lead_id': team.lead_id,
             'member_ids': [staff.pk for staff in team.members.all() if staff.pk in on_it]}
            for team in teams_on(project).prefetch_related('members')
        ]

    @staticmethod
    def resolve_team(project):
        return [
            _person(m.staff) for m in project.members.select_related(
                'staff__job_title').prefetch_related('staff__teams').filter(staff__is_active=True)
        ]


class PortalMeOut(Schema):
    id: int
    name: str
    designation: str
    email: str
    phone: str
    is_owner: bool
    client: dict
    projects: List[PortalProjectOut]

    @staticmethod
    def resolve_client(contact):
        return {'id': contact.client.id, 'name': contact.client.name, 'code': contact.client.code}

    @staticmethod
    def resolve_projects(contact):
        return list(contact.visible_projects().select_related('lead__job_title'))


def _find(value):
    """An email address has an @; anything else is read as a mobile number."""
    value = value.strip()
    if "@" in value:
        return ClientContact.objects.select_related("client").filter(email__iexact=value).first()
    phone = normalize_phone(value)
    return ClientContact.objects.select_related("client").filter(phone=phone).first() if phone else None


@router.post("/auth/login", auth=None, response={200: dict, 401: dict}, throttle=[AnonRateThrottle("10/m")])
def login(request, payload: LoginIn):
    contact = _find(payload.email_or_phone)
    if contact is None:
        # hash anyway, so an unknown login is not measurably faster than a wrong password
        ClientContact().set_password(payload.password)
        return 401, error(INVALID)
    if not contact.check_password(payload.password) or not contact.may_sign_in:
        return 401, error(INVALID)
    contact.last_login = timezone.now()
    contact.save(update_fields=["last_login"])
    return 200, success("Signed in.", tokens_for(contact))


@router.post("/auth/refresh", auth=None, response={200: dict, 401: dict}, throttle=[AnonRateThrottle("30/m")])
def refresh(request, payload: RefreshIn):
    tokens = rotate(payload.refresh_token)
    if tokens is None:
        return 401, error(EXPIRED)
    return 200, success("Token refreshed.", tokens)


@router.post("/auth/logout", auth=None, response={200: dict})
def logout(request, payload: RefreshIn):
    end(payload.refresh_token)
    return 200, success("Signed out.")


@router.get("/me", response={200: dict})
def me(request):
    return 200, success("Profile fetched.", PortalMeOut.from_orm(request.auth).dict())


@router.get("/projects/{int:project_id}", response={200: dict, 404: dict})
def project(request, project_id: int):
    found = request.auth.visible_projects().select_related("lead__job_title").filter(pk=project_id).first()
    if found is None:
        return 404, error("Project not found.")
    return 200, success("Project fetched.", PortalProjectOut.from_orm(found).dict())


@router.post("/change-password", response={200: dict, 400: dict})
def change_password(request, payload: PasswordIn):
    contact = request.auth
    if not contact.check_password(payload.current_password):
        return 400, error("Your current password is incorrect.")
    if payload.new_password != payload.confirm_password:
        return 400, error("Passwords do not match.")
    if payload.new_password == payload.current_password:
        return 400, error("The new password must be different.")
    try:
        validate_password(payload.new_password)
    except DjangoValidationError as exc:
        return 400, error(" ".join(exc.messages))
    contact.set_password(payload.new_password)
    contact.save(update_fields=["password", "updated_at"])
    return 200, success("Password updated.")
