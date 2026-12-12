"""Clients and their people, for the dashboard. The portal they sign in to is in portal_views."""

import re

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError, transaction
from django.db.models import Count, ProtectedError, Q
from ninja import Query, Router

from accounts.access import Allow
from clients.models import Client, ClientContact
from clients.schemas import (
    ClientCreateIn,
    ClientListOut,
    ClientListParams,
    ClientResponse,
    ClientUpdateIn,
    ContactIn,
    ContactListOut,
    ContactResponse,
    ContactUpdateIn,
    TextResponse,
)
from core.lists import list_response
from core.responses import error, success
from staff.models import StaffMember

router = Router(tags=["Clients"], auth=Allow())

NOT_FOUND = "Client not found."
NO_CONTACT = "Login not found."
CODE_TAKEN = "A client with this code already exists."
CODE_PREFIX = "CL-"


def _clients():
    return Client.objects.select_related("account_manager").annotate(
        project_count=Count("projects", filter=Q(projects__is_active=True), distinct=True),
        login_count=Count("contacts", filter=Q(contacts__can_login=True), distinct=True),
    )


def _client_problem(fields, client=None):
    if fields.get("code") and Client.objects.filter(code__iexact=fields["code"]).exclude(
            pk=client.pk if client else None).exists():
        return CODE_TAKEN
    manager = fields.get("account_manager_id")
    if manager is not None and not StaffMember.objects.filter(pk=manager).exists():
        return "Choose an account manager from the staff list."
    return None


@router.get("", auth=Allow("clients.view", "projects.view"), response={200: ClientListOut})
def list_clients(request, params: Query[ClientListParams]):
    return 200, list_response(
        "Clients fetched.", _clients(), params, ["name", "code", "email", "phone", "city", "industry"])


@router.get("/next-code", auth=Allow("clients.add"), response={200: TextResponse})
def next_code(request):
    """The next unused CL-001 style code, to fill the form with."""
    numbers = [
        int(match[1]) for code in Client.objects.values_list("code", flat=True)
        if (match := re.fullmatch(rf"{CODE_PREFIX}(\d+)", code, re.IGNORECASE))
    ]
    return 200, success("Next client code.", f"{CODE_PREFIX}{max(numbers, default=0) + 1:03}")


@router.post("", auth=Allow("clients.add"), response={201: ClientResponse, 400: ClientResponse})
def create_client(request, payload: ClientCreateIn):
    fields = payload.dict()
    problem = _client_problem(fields)
    if problem:
        return 400, error(problem)
    try:
        with transaction.atomic():
            client = Client.objects.create(**fields)
    except IntegrityError:
        return 400, error(CODE_TAKEN)
    return 201, success("Client created.", _clients().get(pk=client.pk))


@router.get("/{int:client_id}", auth=Allow("clients.view"), response={200: ClientResponse, 404: ClientResponse})
def get_client(request, client_id: int):
    client = _clients().filter(pk=client_id).first()
    if client is None:
        return 404, error(NOT_FOUND)
    return 200, success("Client fetched.", client)


@router.patch(
    "/{int:client_id}", auth=Allow("clients.edit"),
    response={200: ClientResponse, 400: ClientResponse, 404: ClientResponse},
)
def update_client(request, client_id: int, payload: ClientUpdateIn):
    client = Client.objects.filter(pk=client_id).first()
    if client is None:
        return 404, error(NOT_FOUND)
    sent = payload.dict(exclude_unset=True)
    changes = {field: value for field, value in sent.items() if value is not None or field == "account_manager_id"}
    problem = _client_problem(changes, client)
    if problem:
        return 400, error(problem)
    for field, value in changes.items():
        setattr(client, field, value)
    try:
        with transaction.atomic():
            client.save()
    except IntegrityError:
        return 400, error(CODE_TAKEN)
    return 200, success("Client updated.", _clients().get(pk=client.pk))


@router.delete(
    "/{int:client_id}", auth=Allow("clients.delete"),
    response={200: ClientResponse, 400: ClientResponse, 404: ClientResponse},
)
def delete_client(request, client_id: int):
    client = Client.objects.filter(pk=client_id).first()
    if client is None:
        return 404, error(NOT_FOUND)
    try:
        client.delete()
    except ProtectedError:
        return 400, error("This client has projects. Delete or move them first, or mark the client inactive.")
    return 200, success("Client deleted.")


# Their people, and the logins they sign in to the portal with
# Adding, changing or removing one opens or closes the portal to them, so it all takes clients.login

def _contacts(client):
    return client.contacts.prefetch_related("projects")


def _contact_problem(client, fields, contact=None):
    """Why these details cannot be saved, if they can't."""
    others = ClientContact.objects.exclude(pk=contact.pk if contact else None)
    email = fields.get("email")
    if email and others.filter(email__iexact=email).exists():
        return "Someone already signs in with this email."
    phone = fields.get("phone")
    if phone and others.filter(phone=phone).exists():
        return "Someone already signs in with this mobile number."
    project_ids = fields.get("project_ids")
    if project_ids and client.projects.filter(pk__in=project_ids).count() != len(set(project_ids)):
        return "Choose projects of this client."
    return None


def _login_problem(contact, password):
    """With the changes applied: what stops them signing in, if they are to."""
    if not contact.can_login:
        return None
    if not (contact.email or contact.phone):
        return "Add an email or a mobile number for them to sign in with."
    if not password and not contact.password:
        return "Set a password for their login."
    if password:
        try:
            validate_password(password)
        except DjangoValidationError as exc:
            return " ".join(exc.messages)
    return None


def _save_contact(client, contact, changes):
    project_ids = changes.pop("project_ids", None)
    password = changes.pop("password", None)
    for field, value in changes.items():
        setattr(contact, field, value)
    problem = _login_problem(contact, password)
    if problem:
        return problem
    if password:
        contact.set_password(password)
    try:
        with transaction.atomic():
            contact.save()
            if project_ids is not None:
                contact.projects.set(project_ids)
    except IntegrityError:
        return "Someone already signs in with this email or mobile number."
    return None


@router.get(
    "/{int:client_id}/contacts", auth=Allow("clients.view"),
    response={200: ContactListOut, 404: ContactListOut},
)
def list_contacts(request, client_id: int):
    client = Client.objects.filter(pk=client_id).first()
    if client is None:
        return 404, error(NOT_FOUND)
    return 200, success("Logins fetched.", list(_contacts(client)))


@router.post(
    "/{int:client_id}/contacts", auth=Allow("clients.login"),
    response={201: ContactResponse, 400: ContactResponse, 404: ContactResponse},
)
def create_contact(request, client_id: int, payload: ContactIn):
    client = Client.objects.filter(pk=client_id).first()
    if client is None:
        return 404, error(NOT_FOUND)
    changes = payload.dict()
    problem = _contact_problem(client, changes)
    if problem:
        return 400, error(problem)
    contact = ClientContact(client=client)
    problem = _save_contact(client, contact, changes)
    if problem:
        return 400, error(problem)
    return 201, success("Login saved.", _contacts(client).get(pk=contact.pk))


@router.patch(
    "/{int:client_id}/contacts/{int:contact_id}", auth=Allow("clients.login"),
    response={200: ContactResponse, 400: ContactResponse, 404: ContactResponse},
)
def update_contact(request, client_id: int, contact_id: int, payload: ContactUpdateIn):
    contact = ClientContact.objects.select_related("client").filter(pk=contact_id, client_id=client_id).first()
    if contact is None:
        return 404, error(NO_CONTACT)
    changes = {field: value for field, value in payload.dict(exclude_unset=True).items() if value is not None}
    problem = _contact_problem(contact.client, changes, contact)
    if problem:
        return 400, error(problem)
    problem = _save_contact(contact.client, contact, changes)
    if problem:
        return 400, error(problem)
    return 200, success("Login saved.", _contacts(contact.client).get(pk=contact.pk))


@router.delete(
    "/{int:client_id}/contacts/{int:contact_id}", auth=Allow("clients.login"),
    response={200: ContactResponse, 404: ContactResponse},
)
def delete_contact(request, client_id: int, contact_id: int):
    contact = ClientContact.objects.filter(pk=contact_id, client_id=client_id).first()
    if contact is None:
        return 404, error(NO_CONTACT)
    contact.delete()
    return 200, success("Login removed.")
