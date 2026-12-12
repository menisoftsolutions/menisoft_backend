"""The holiday calendar. Sundays are holidays without being listed."""

from django.db import IntegrityError, transaction
from ninja import Query, Router

from accounts.access import Allow
from core.responses import error, success
from holiday_calendar.government import FetchFailed, NotPublished
from holiday_calendar.models import Holiday
from holiday_calendar.rules import fetch, is_fetched
from holiday_calendar.schemas import (
    HolidayIn, HolidayNameIn, HolidayResponse, MessageOut, YearIn, YearResponse,
)

router = Router(tags=["Holidays"])

NOT_FOUND = "Holiday not found."
TAKEN = "This day is already a holiday."


def _listed(holiday_id):
    return Holiday.objects.filter(pk=holiday_id, is_removed=False).first()


@router.get("", auth=Allow("holidays.view"), response={200: YearResponse})
def list_holidays(request, params: Query[YearIn]):
    holidays = Holiday.objects.filter(date__year=params.year, is_removed=False)
    return 200, success("Holidays fetched.", {"holidays": list(holidays), "fetched": is_fetched(params.year)})


@router.post("", auth=Allow("holidays.add"), response={201: HolidayResponse, 400: HolidayResponse})
def create_holiday(request, payload: HolidayIn):
    holiday = Holiday.objects.filter(date=payload.date).first() or Holiday(date=payload.date)
    if holiday.pk and not holiday.is_removed:
        return 400, error(TAKEN)
    # a removed government holiday comes back under the office's name for it
    holiday.name, holiday.is_removed = payload.name, False
    holiday.edited = holiday.source != Holiday.Source.OFFICE
    try:
        with transaction.atomic():
            holiday.save()
    except IntegrityError:
        return 400, error(TAKEN)
    return 201, success("Holiday saved.", holiday)


@router.patch(
    "/{int:holiday_id}", auth=Allow("holidays.edit"),
    response={200: HolidayResponse, 404: HolidayResponse},
)
def update_holiday(request, holiday_id: int, payload: HolidayNameIn):
    holiday = _listed(holiday_id)
    if holiday is None:
        return 404, error(NOT_FOUND)
    # saved unchanged, a government one stays the government's to update
    if payload.name != holiday.name:
        holiday.name = payload.name
        holiday.edited = holiday.source != Holiday.Source.OFFICE
        holiday.save()
    return 200, success("Holiday saved.", holiday)


@router.delete(
    "/{int:holiday_id}", auth=Allow("holidays.delete"),
    response={200: MessageOut, 404: MessageOut},
)
def delete_holiday(request, holiday_id: int):
    holiday = _listed(holiday_id)
    if holiday is None:
        return 404, error(NOT_FOUND)
    if holiday.source == Holiday.Source.OFFICE:
        holiday.delete()
    else:
        holiday.is_removed = True
        holiday.save()
    return 200, success("Holiday removed.")


@router.post(
    "/government", auth=Allow("holidays.add"),
    response={200: MessageOut, 404: MessageOut, 502: MessageOut},
)
def fetch_government_holidays(request, payload: YearIn):
    """Fetch the year's government holidays and store them. Safe to run again."""
    try:
        source, count = fetch(payload.year)
    except NotPublished:
        return 404, error(f"No government holidays are published for {payload.year} yet.")
    except FetchFailed:
        return 502, error("Government holidays could not be fetched. Try again in a minute.")
    if source == Holiday.Source.INDIA:
        return 200, success(
            f"Tamil Nadu's {payload.year} list is not out yet. "
            f"{count} holidays fetched from the national list.")
    return 200, success(f"{count} Tamil Nadu government holidays fetched for {payload.year}.")
