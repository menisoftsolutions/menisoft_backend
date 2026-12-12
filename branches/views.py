"""Branch management."""

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from ninja import Query, Router

from accounts.access import Allow
from branches.geocoding import LookupFailed, find_address
from branches.models import Branch
from branches.schemas import (
    AddressResponse,
    BranchChoiceListOut,
    BranchCreateIn,
    BranchListOut,
    BranchResponse,
    BranchUpdateIn,
    PointIn,
)
from core.lists import list_response
from core.responses import error, success
from core.schemas import ListParams

router = Router(tags=["Branches"], auth=Allow())

HALF_LOCATION = "Enter both the latitude and the longitude."
CODE_TAKEN = "A branch with this code already exists."


def _code_taken(code, exclude=None):
    return Branch.objects.filter(code__iexact=code).exclude(pk=exclude).exists()


@router.get("", auth=Allow("branches.view"), response={200: BranchListOut})
def list_branches(request, params: Query[ListParams]):
    return 200, list_response(
        "Branches fetched.", Branch.objects.all(), params, ["name", "code", "phone", "email"])


@router.get(
    "/choices", auth=Allow("branches.view", "staff.view", "staff.edit", "attendance.view"),
    response={200: BranchChoiceListOut},
)
def branch_choices(request):
    """Every branch by name only, for the filters and the staff form."""
    return 200, success("Branches fetched.", list(Branch.objects.all()))


@router.post("", auth=Allow("branches.add"), response={201: BranchResponse, 400: BranchResponse})
def create_branch(request, payload: BranchCreateIn):
    if (payload.latitude is None) != (payload.longitude is None):
        return 400, error(HALF_LOCATION)
    if _code_taken(payload.code):
        return 400, error(CODE_TAKEN)
    try:
        with transaction.atomic():
            branch = Branch.objects.create(**payload.dict())
    except IntegrityError:
        return 400, error(CODE_TAKEN)
    return 201, success("Branch created.", branch)


# before the /{branch_id} routes, so "address" is not read as an id
@router.get(
    "/address", auth=Allow("branches.add", "branches.edit"),
    response={200: AddressResponse, 404: AddressResponse, 502: AddressResponse},
)
def get_address(request, point: Query[PointIn]):
    try:
        address = find_address(point.latitude, point.longitude)
    except LookupFailed:
        return 502, error("Could not look up the address right now. Type it in.")
    if not address:
        return 404, error("No address found at this location. Type it in.")
    return 200, success("Address found.", {"address": address})


@router.patch(
    "/{branch_id}", auth=Allow("branches.edit"),
    response={200: BranchResponse, 400: BranchResponse, 404: BranchResponse},
)
def update_branch(request, branch_id: int, payload: BranchUpdateIn):
    branch = Branch.objects.filter(pk=branch_id).first()
    if branch is None:
        return 404, error("Branch not found.")

    changes = {
        field: value for field, value in payload.dict(exclude_unset=True).items()
        if value is not None or field in ("latitude", "longitude")
    }
    if "code" in changes and _code_taken(changes["code"], exclude=branch.pk):
        return 400, error(CODE_TAKEN)

    for field, value in changes.items():
        setattr(branch, field, value)
    if (branch.latitude is None) != (branch.longitude is None):
        return 400, error(HALF_LOCATION)
    try:
        with transaction.atomic():
            branch.save()
    except IntegrityError:
        return 400, error(CODE_TAKEN)
    return 200, success("Branch updated.", branch)


@router.delete(
    "/{branch_id}", auth=Allow("branches.delete"),
    response={200: BranchResponse, 400: BranchResponse, 404: BranchResponse},
)
def delete_branch(request, branch_id: int):
    branch = Branch.objects.filter(pk=branch_id).first()
    if branch is None:
        return 404, error("Branch not found.")
    try:
        branch.delete()
    except ProtectedError:
        return 400, error("This branch is still in use. Move what uses it first, or mark it inactive.")
    return 200, success("Branch deleted.")
