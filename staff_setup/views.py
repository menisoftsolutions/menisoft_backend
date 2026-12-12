"""Designations (job titles) and work types: the lists the staff form chooses from."""

from django.db import IntegrityError, transaction
from django.db.models import ProtectedError
from ninja import Query, Router

from accounts.access import Allow
from core.lists import list_response
from core.responses import error, success
from core.schemas import ListParams
from staff_setup.models import JobTitle, WorkType
from staff_setup.schemas import (
    OptionCreateIn, OptionListOut, OptionResponse, OptionUpdateIn, WorkTypeCreateIn, WorkTypeListOut,
    WorkTypeResponse, WorkTypeUpdateIn,
)

router = Router(tags=["Staff setup"], auth=Allow())

JOB_TITLE_TAKEN = "A designation with this name already exists."
WORK_TYPE_TAKEN = "A work type with this name already exists."


def _job_title_taken(name, exclude=None):
    return JobTitle.objects.filter(name__iexact=name).exclude(pk=exclude).exists()


def _work_type_taken(name, exclude=None):
    return WorkType.objects.filter(name__iexact=name).exclude(pk=exclude).exists()


# Job titles

@router.get("/job-titles", auth=Allow("designations.view", "staff.view", "staff.edit"), response={200: OptionListOut})
def list_job_titles(request, params: Query[ListParams]):
    return 200, list_response(
        "Designations fetched.", JobTitle.objects.all(), params, ["name", "description"])


@router.post("/job-titles", auth=Allow("designations.add"), response={201: OptionResponse, 400: OptionResponse})
def create_job_title(request, payload: OptionCreateIn):
    if _job_title_taken(payload.name):
        return 400, error(JOB_TITLE_TAKEN)
    try:
        with transaction.atomic():
            job_title = JobTitle.objects.create(**payload.dict())
    except IntegrityError:
        return 400, error(JOB_TITLE_TAKEN)
    return 201, success("Designation created.", job_title)


@router.patch(
    "/job-titles/{job_title_id}", auth=Allow("designations.edit"),
    response={200: OptionResponse, 400: OptionResponse, 404: OptionResponse},
)
def update_job_title(request, job_title_id: int, payload: OptionUpdateIn):
    job_title = JobTitle.objects.filter(pk=job_title_id).first()
    if job_title is None:
        return 404, error("Designation not found.")

    changes = payload.dict(exclude_unset=True, exclude_none=True)
    if "name" in changes and _job_title_taken(changes["name"], exclude=job_title.pk):
        return 400, error(JOB_TITLE_TAKEN)

    for field, value in changes.items():
        setattr(job_title, field, value)
    try:
        with transaction.atomic():
            job_title.save()
    except IntegrityError:
        return 400, error(JOB_TITLE_TAKEN)
    return 200, success("Designation updated.", job_title)


@router.delete(
    "/job-titles/{job_title_id}", auth=Allow("designations.delete"),
    response={200: OptionResponse, 400: OptionResponse, 404: OptionResponse},
)
def delete_job_title(request, job_title_id: int):
    job_title = JobTitle.objects.filter(pk=job_title_id).first()
    if job_title is None:
        return 404, error("Designation not found.")
    try:
        job_title.delete()
    except ProtectedError:
        return 400, error("This designation is used by staff. Mark it inactive instead.")
    return 200, success("Designation deleted.")


# Work types

@router.get("/work-types", auth=Allow("work_types.view", "staff.view", "staff.edit"), response={200: WorkTypeListOut})
def list_work_types(request, params: Query[ListParams]):
    return 200, list_response(
        "Work types fetched.", WorkType.objects.all(), params, ["name", "description"])


@router.post(
    "/work-types", auth=Allow("work_types.add"),
    response={201: WorkTypeResponse, 400: WorkTypeResponse},
)
def create_work_type(request, payload: WorkTypeCreateIn):
    if _work_type_taken(payload.name):
        return 400, error(WORK_TYPE_TAKEN)
    try:
        with transaction.atomic():
            work_type = WorkType.objects.create(**payload.dict())
    except IntegrityError:
        return 400, error(WORK_TYPE_TAKEN)
    return 201, success("Work type created.", work_type)


@router.patch(
    "/work-types/{work_type_id}", auth=Allow("work_types.edit"),
    response={200: WorkTypeResponse, 400: WorkTypeResponse, 404: WorkTypeResponse},
)
def update_work_type(request, work_type_id: int, payload: WorkTypeUpdateIn):
    work_type = WorkType.objects.filter(pk=work_type_id).first()
    if work_type is None:
        return 404, error("Work type not found.")

    changes = payload.dict(exclude_unset=True, exclude_none=True)
    if "name" in changes and _work_type_taken(changes["name"], exclude=work_type.pk):
        return 400, error(WORK_TYPE_TAKEN)

    for field, value in changes.items():
        setattr(work_type, field, value)
    try:
        with transaction.atomic():
            work_type.save()
    except IntegrityError:
        return 400, error(WORK_TYPE_TAKEN)
    return 200, success("Work type updated.", work_type)


@router.delete(
    "/work-types/{work_type_id}", auth=Allow("work_types.delete"),
    response={200: WorkTypeResponse, 400: WorkTypeResponse, 404: WorkTypeResponse},
)
def delete_work_type(request, work_type_id: int):
    work_type = WorkType.objects.filter(pk=work_type_id).first()
    if work_type is None:
        return 404, error("Work type not found.")
    try:
        work_type.delete()
    except ProtectedError:
        return 400, error("This work type is used by staff. Mark it inactive instead.")
    return 200, success("Work type deleted.")
