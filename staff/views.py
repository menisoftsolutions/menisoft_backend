"""Staff records, logins, photos and documents."""

import logging
import re

from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import FileResponse
from ninja import File, Form, Query, Router
from ninja.files import UploadedFile
from ninja_jwt.token_blacklist.models import BlacklistedToken, OutstandingToken

from accounts.access import Allow, Forbidden
from accounts.models import Role, User
from attendance.faces import ManyFaces, NoFace, NoModels, face_of
from branches.models import Branch
from core.lists import list_response
from core.responses import error, success
from staff.access import StaffViewer, visible_staff
from staff.files import BadFile, document_type, make_photo
from staff.models import StaffDocument, StaffMember, delete_file
from staff.schemas import (
    DocumentListOut, DocumentResponse, NextIdResponse, StaffChoiceListOut, StaffCreateIn, StaffListOut, StaffListParams,
    StaffResponse, StaffUpdateIn,
)
from staff_setup.models import JobTitle, WorkType

router = Router(tags=["Staff"], auth=Allow())
logger = logging.getLogger(__name__)

NOT_FOUND = "Staff member not found."
NO_FILE = "File not found."
# the photo is what face check-in compares with
NO_FACE = "No face found in this photo. Choose a clear photo of their face, looking at the camera."
MANY_FACES = "This photo has more than one face. Choose a photo of only them."
ID_PREFIX = "MENI-"
# what each id in a payload must be, and the message when it is not
CHOICES = {
    "job_title_id": (JobTitle, "Choose a designation from the list."),
    "branch_id": (Branch, "Choose a branch from the list."),
    "work_type_id": (WorkType, "Choose a work type from the list."),
}
UNIQUE = {
    "employee_id": "A staff member with this employee ID already exists.",
    "phone": "A staff member with this mobile number already exists.",
    "email": "A staff member with this email already exists.",
}


def _staff():
    return StaffMember.objects.select_related(
        "job_title", "branch", "work_type", "user__role",
    ).prefetch_related("extra_branches")


def _problem(fields, branch_ids, staff=None):
    """Why these fields cannot be saved, if they can't."""
    for field, (model, message) in CHOICES.items():
        if fields.get(field) is not None and not model.objects.filter(pk=fields[field]).exists():
            return message
    if branch_ids and Branch.objects.filter(pk__in=branch_ids).count() != len(set(branch_ids)):
        return "Choose branches from the list."
    for field, message in UNIQUE.items():
        others = StaffMember.objects.exclude(pk=staff.pk if staff else None)
        if fields.get(field) and others.filter(**{f"{field}__iexact": fields[field]}).exists():
            return message

    # checked when either is sent, so old records can still be edited
    if "work_type_id" in fields or "hours" in fields:
        work_type = WorkType.objects.get(pk=fields.get("work_type_id") or staff.work_type_id)
        hours = fields["hours"] if "hours" in fields else staff.hours
        if work_type.asks_days and not hours:
            return "Choose the working days."
    return None


def _check_rank(actor, staff):
    """Only those with at least their access may touch someone's login."""
    if staff.user and not actor.can_all(staff.user.permissions):
        raise Forbidden("This person has more access than you.")


def _login_problem(actor, staff, login):
    """Why this login cannot be saved, if it can't. `staff` carries the new details."""
    if not actor.can("staff.login"):
        raise Forbidden
    _check_rank(actor, staff)
    if login is None:
        return None

    role = Role.objects.filter(pk=login["role_id"]).first()
    if role is None:
        return "Choose a role from the list."
    if not actor.can_all(role.codes):
        raise Forbidden("You can only give a role with access you have yourself.")
    if not login["password"]:
        return None if staff.role else "Enter a password."
    try:
        validate_password(
            login["password"], User(name=staff.full_name, email=staff.email, phone_number=staff.phone))
    except ValidationError as exc:
        return " ".join(exc.messages)
    return None


def _login_taken(staff):
    """The message if another account signs in with these details."""
    others = User.objects.exclude(pk=staff.user_id)
    if others.filter(phone_number=staff.phone).exists():
        return "Another login already uses this mobile number."
    if staff.email and others.filter(email__iexact=staff.email).exists():
        return "Another login already uses this email."
    return None


def _save_login(staff, login):
    """Set the login on a staff member about to be saved."""
    if login is None:
        staff.user.role = None
    else:
        if staff.user is None:
            staff.user = User()
        user = staff.user
        user.name, user.phone_number, user.email = staff.full_name, staff.phone, staff.email
        user.role_id = login["role_id"]
        if login["password"]:
            user.set_password(login["password"])
    staff.user.save()
    if login is None or login["password"]:
        # sign out wherever they are signed in
        for token in OutstandingToken.objects.filter(user=staff.user, blacklistedtoken=None):
            BlacklistedToken.objects.create(token=token)


@router.get("", auth=StaffViewer(), response={200: StaffListOut})
def list_staff(request, params: Query[StaffListParams]):
    filters = {} if params.branch is None else {"branch": params.branch}
    return 200, list_response(
        "Staff fetched.", _staff().filter(pk__in=visible_staff(request.auth)), params,
        ["full_name", "employee_id", "phone", "email", "job_title__name", "branch__name"], **filters)


@router.get("/choices", auth=Allow("projects.team"), response={200: StaffChoiceListOut})
def staff_choices(request):
    """Everyone active, by name and designation only, to add to a project."""
    return 200, success(
        "Staff fetched.", list(StaffMember.objects.filter(is_active=True).select_related("job_title").order_by("full_name")))


@router.get("/next-id", auth=Allow("staff.add"), response={200: NextIdResponse})
def next_employee_id(request):
    """The next unused MENI-001 style ID, to fill the form with."""
    used = StaffMember.objects.filter(employee_id__istartswith=ID_PREFIX)
    numbers = [
        int(match[1]) for employee_id in used.values_list("employee_id", flat=True)
        if (match := re.fullmatch(rf"{ID_PREFIX}(\d+)", employee_id, re.IGNORECASE))
    ]
    return 200, success("Next employee ID.", f"{ID_PREFIX}{max(numbers, default=0) + 1:03}")


@router.post("", auth=Allow("staff.add"), response={201: StaffResponse, 400: StaffResponse})
def create_staff(request, payload: StaffCreateIn):
    fields = payload.dict()
    branch_ids = fields.pop("extra_branch_ids")
    login = fields.pop("login")
    problem = _problem(fields, branch_ids)
    if problem:
        return 400, error(problem)
    staff = StaffMember(**fields)
    if login:
        problem = _login_problem(request.auth, staff, login) or _login_taken(staff)
        if problem:
            return 400, error(problem)
    try:
        with transaction.atomic():
            if login:
                _save_login(staff, login)
            staff.save()
            staff.extra_branches.set(branch_ids)
    except IntegrityError:
        return 400, error("A staff member with these details already exists.")
    return 201, success("Staff member created.", _staff().get(pk=staff.pk))


@router.get("/{int:staff_id}", auth=StaffViewer(), response={200: StaffResponse, 404: StaffResponse})
def get_staff(request, staff_id: int):
    staff = _staff().filter(pk=staff_id, pk__in=visible_staff(request.auth)).first()
    if staff is None:
        return 404, error(NOT_FOUND)
    return 200, success("Staff member fetched.", staff)


@router.patch(
    "/{int:staff_id}", auth=Allow("staff.edit"),
    response={200: StaffResponse, 400: StaffResponse, 404: StaffResponse},
)
def update_staff(request, staff_id: int, payload: StaffUpdateIn):
    staff = visible_staff(request.auth).filter(pk=staff_id).first()
    if staff is None:
        return 404, error(NOT_FOUND)

    changes = {
        field: value for field, value in payload.dict(exclude_unset=True).items()
        if value is not None
    }
    branch_ids = changes.pop("extra_branch_ids", None)
    login = payload.login.dict() if payload.login else None
    changes.pop("login", None)
    problem = _problem(changes, branch_ids, staff)
    if problem:
        return 400, error(problem)

    login_changes = "login" in payload.model_fields_set and (
        staff.role is not None if login is None
        else staff.role is None or staff.role.pk != login["role_id"] or bool(login["password"])
    )
    # these decide whether and how they sign in
    if staff.role and any(
            changes.get(field, getattr(staff, field)) != getattr(staff, field)
            for field in ("phone", "email", "is_active")):
        _check_rank(request.auth, staff)

    for field, value in changes.items():
        setattr(staff, field, value)
    if login_changes:
        problem = _login_problem(request.auth, staff, login)
        if problem:
            return 400, error(problem)
    if staff.user or login:
        problem = _login_taken(staff)
        if problem:
            return 400, error(problem)
    try:
        with transaction.atomic():
            if login_changes:
                _save_login(staff, login)
            staff.save()
            if branch_ids is not None:
                staff.extra_branches.set(branch_ids)
    except IntegrityError:
        return 400, error("A staff member with these details already exists.")
    return 200, success("Staff member updated.", _staff().get(pk=staff.pk))


@router.delete(
    "/{int:staff_id}", auth=Allow("staff.delete"),
    response={200: StaffResponse, 404: StaffResponse},
)
def delete_staff(request, staff_id: int):
    staff = visible_staff(request.auth).filter(pk=staff_id).first()
    if staff is None:
        return 404, error(NOT_FOUND)
    _check_rank(request.auth, staff)
    with transaction.atomic():
        staff.delete()
    return 200, success("Staff member deleted.")


# Photo

@router.get("/{int:staff_id}/photo", auth=StaffViewer("staff.view", "attendance.view"), response={404: StaffResponse})
def get_photo(request, staff_id: int):
    staff = visible_staff(request.auth, "staff.view", "attendance.view").filter(pk=staff_id).first()
    if staff is None or not staff.photo:
        return 404, error(NO_FILE)
    try:
        response = FileResponse(staff.photo.open(), content_type="image/webp")
    except FileNotFoundError:
        return 404, error(NO_FILE)
    # the address stays the same when the photo is replaced: a kept copy would be the old one
    response["Cache-Control"] = "private, no-store"
    return response


@router.post(
    "/{int:staff_id}/photo", auth=Allow("staff.add", "staff.edit"),
    response={200: StaffResponse, 400: StaffResponse, 404: StaffResponse},
)
def set_photo(request, staff_id: int, file: File[UploadedFile]):
    staff = visible_staff(request.auth).filter(pk=staff_id).first()
    if staff is None:
        return 404, error(NOT_FOUND)
    try:
        photo = make_photo(file)
    except BadFile as bad:
        return 400, error(str(bad))
    try:
        face = face_of(photo.read())
    except NoFace:
        return 400, error(NO_FACE)
    except ManyFaces:
        return 400, error(MANY_FACES)
    except NoModels as missing:
        # their first check-in tries again
        logger.warning("Photo saved without its face: %s", missing)
        face = None
    photo.seek(0)
    with transaction.atomic():
        delete_file(staff.photo)
        staff.photo, staff.face = photo, face
        staff.save(update_fields=["photo", "face", "updated_at"])
    return 200, success("Photo saved.", _staff().get(pk=staff.pk))


@router.delete(
    "/{int:staff_id}/photo", auth=Allow("staff.edit"),
    response={200: StaffResponse, 404: StaffResponse},
)
def remove_photo(request, staff_id: int):
    staff = visible_staff(request.auth).filter(pk=staff_id).first()
    if staff is None:
        return 404, error(NOT_FOUND)
    with transaction.atomic():
        delete_file(staff.photo)
        staff.photo, staff.face = "", None
        staff.save(update_fields=["photo", "face", "updated_at"])
    return 200, success("Photo removed.", _staff().get(pk=staff.pk))


# Documents

@router.get(
    "/{int:staff_id}/documents", auth=Allow("staff.documents"),
    response={200: DocumentListOut, 404: DocumentListOut},
)
def list_documents(request, staff_id: int):
    if not visible_staff(request.auth).filter(pk=staff_id).exists():
        return 404, error(NOT_FOUND)
    return 200, success("Documents fetched.", list(StaffDocument.objects.filter(staff=staff_id)))


@router.post(
    "/{int:staff_id}/documents", auth=Allow("staff.documents"),
    response={201: DocumentResponse, 400: DocumentResponse, 404: DocumentResponse},
)
def add_document(request, staff_id: int, kind: Form[StaffDocument.Kind], file: File[UploadedFile]):
    if not visible_staff(request.auth).filter(pk=staff_id).exists():
        return 404, error(NOT_FOUND)
    try:
        content_type = document_type(file)
    except BadFile as bad:
        return 400, error(str(bad))
    document = StaffDocument.objects.create(
        staff_id=staff_id, kind=kind, name=(file.name or "document")[-150:], file=file,
        content_type=content_type, size=file.size)
    return 201, success("Document uploaded.", document)


@router.get(
    "/{int:staff_id}/documents/{int:document_id}", auth=Allow("staff.documents"),
    response={404: DocumentResponse},
)
def get_document(request, staff_id: int, document_id: int):
    document = StaffDocument.objects.filter(
        pk=document_id, staff=staff_id, staff__in=visible_staff(request.auth)).first()
    if document is None:
        return 404, error(NO_FILE)
    try:
        response = FileResponse(
            document.file.open(), content_type=document.content_type, filename=document.name)
    except FileNotFoundError:
        return 404, error(NO_FILE)
    response["Cache-Control"] = "private, no-store"
    return response


@router.delete(
    "/{int:staff_id}/documents/{int:document_id}", auth=Allow("staff.documents"),
    response={200: DocumentResponse, 404: DocumentResponse},
)
def delete_document(request, staff_id: int, document_id: int):
    document = StaffDocument.objects.filter(
        pk=document_id, staff=staff_id, staff__in=visible_staff(request.auth)).first()
    if document is None:
        return 404, error(NO_FILE)
    with transaction.atomic():
        document.delete()
    return 200, success("Document deleted.")
