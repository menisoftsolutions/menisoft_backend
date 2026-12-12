"""Which days are holidays, and keeping the government's list."""

from django.db import transaction

from holiday_calendar.government import FetchFailed, NotPublished, india, tamil_nadu
from holiday_calendar.models import Holiday

SUNDAY = 6


def is_holiday(day):
    """Every Sunday, and the days on the list."""
    return day.weekday() == SUNDAY or Holiday.objects.filter(date=day, is_removed=False).exists()


def _of_government(year):
    return Holiday.objects.filter(date__year=year).exclude(source=Holiday.Source.OFFICE)


def is_fetched(year):
    """True once the government's holidays for the year have been stored."""
    return _of_government(year).exists()


def fetch(year):
    """Store the government's holidays for the year: Tamil Nadu's, or India's while Tamil
    Nadu's is not out. Returns whose they are and how many the list has."""
    try:
        source, days = Holiday.Source.TAMIL_NADU, tamil_nadu(year)
    except NotPublished:
        # a Tamil Nadu list already stored is not swapped for the national one
        if _of_government(year).filter(source=Holiday.Source.TAMIL_NADU).exists():
            raise FetchFailed
        source, days = Holiday.Source.INDIA, india(year)
    _store(year, source, days)
    return source, len(days)


def _store(year, source, days):
    """Bring the stored government holidays in line with the list. What the office added,
    renamed or removed stays as they left it."""
    with transaction.atomic():
        untouched = _of_government(year).filter(edited=False, is_removed=False)
        untouched.exclude(date__in=days).delete()
        for date, name in days.items():
            untouched.filter(date=date).update(name=name, source=source)
        # only the days with nothing on them yet
        Holiday.objects.bulk_create(
            [Holiday(date=date, name=name, source=source) for date, name in days.items()],
            ignore_conflicts=True)
