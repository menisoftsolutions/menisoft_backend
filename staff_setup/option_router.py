"""One API for each simple list under Settings: list, add, edit and delete."""

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from ninja import Query, Router

from accounts.access import Allow
from core.lists import list_response
from core.responses import error, success
from core.schemas import ListParams
from staff_setup.schemas import OptionCreateIn, OptionListOut, OptionResponse, OptionUpdateIn

# list out, single response, create in, update in
PLAIN = (OptionListOut, OptionResponse, OptionCreateIn, OptionUpdateIn)


def option_router(model, noun, *, code, viewers, used_by, tag, schemas=PLAIN):
    """`noun` is what one is called, e.g. "lead status", and `code` its permission prefix, e.g. "lead_statuses";
    `used_by` is what keeps one from being deleted, and `viewers` the permission besides its own view that may read it."""
    ListOut, Response, CreateIn, UpdateIn = schemas
    router = Router(tags=[tag], auth=Allow())
    title = noun.capitalize()
    taken_message = f"A {noun} with this name already exists."
    not_found = f"{title} not found."

    def taken(name, exclude=None):
        return model.objects.filter(name__iexact=name).exclude(pk=exclude).exists()

    @router.get("", auth=Allow(f"{code}.view", viewers), response={200: ListOut})
    def list_options(request, params: Query[ListParams]):
        return 200, list_response(f"{title} list fetched.", model.objects.all(), params, ["name", "description"])

    @router.post("", auth=Allow(f"{code}.add"), response={201: Response, 400: Response})
    def create_option(request, payload: CreateIn):
        if taken(payload.name):
            return 400, error(taken_message)
        try:
            with transaction.atomic():
                created = model.objects.create(**payload.dict())
        except IntegrityError:
            return 400, error(taken_message)
        return 201, success(f"{title} created.", created)

    @router.patch(
        "/{int:option_id}", auth=Allow(f"{code}.edit"),
        response={200: Response, 400: Response, 404: Response},
    )
    def update_option(request, option_id: int, payload: UpdateIn):
        found = model.objects.filter(pk=option_id).first()
        if found is None:
            return 404, error(not_found)
        changes = payload.dict(exclude_unset=True, exclude_none=True)
        if "name" in changes and taken(changes["name"], exclude=found.pk):
            return 400, error(taken_message)
        for field, value in changes.items():
            setattr(found, field, value)
        try:
            with transaction.atomic():
                found.save()
        except IntegrityError:
            return 400, error(taken_message)
        return 200, success(f"{title} updated.", found)

    @router.delete(
        "/{int:option_id}", auth=Allow(f"{code}.delete"),
        response={200: Response, 400: Response, 404: Response},
    )
    def delete_option(request, option_id: int):
        found = model.objects.filter(pk=option_id).first()
        if found is None:
            return 404, error(not_found)
        try:
            found.delete()
        except ProtectedError:
            return 400, error(f"This {noun} is used by {used_by}. Mark it inactive instead.")
        return 200, success(f"{title} deleted.")

    return router
