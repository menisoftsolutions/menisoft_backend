"""Where a staff member may check in from, how their day compares with their hours,
and what their day counts as."""

import calendar
import datetime
import secrets
from collections import defaultdict
from math import asin, cos, radians, sin, sqrt

from django.db import transaction
from django.db.models import (
    BooleanField, Case, CharField, Exists, ExpressionWrapper, F, OuterRef, Q, Subquery, Value, When,
)
from django.db.models.functions import Coalesce
from django.utils import timezone

from attendance.models import Attendance, AttendanceOtp
from holiday_calendar.models import Holiday
from holiday_calendar.rules import SUNDAY, is_holiday
from leaves.models import TIMED_KINDS, LeaveRequest
from staff.models import StaffMember

# leave that is the whole day; permission and half day (TIMED_KINDS) are part of one
DAY_LEAVE = {LeaveRequest.Kind.CASUAL, LeaveRequest.Kind.SICK, LeaveRequest.Kind.COMP_OFF}
OTP_LIFETIME = datetime.timedelta(minutes=5)


class NotAllowed(Exception):
    pass


class Outside(NotAllowed):
    """Away from every branch of theirs: only the office's OTP lets them check in or out."""


def metres_between(lat1, lon1, lat2, lon2):
    lat1, lon1, lat2, lon2 = (radians(float(x)) for x in (lat1, lon1, lat2, lon2))
    h = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371000 * asin(sqrt(min(1, h)))


def _far(metres):
    return f'{metres / 1000:.1f} km' if metres >= 1000 else f'{round(metres)} m'


def works_from_home(staff, day):
    """True on a day they were approved to work from home."""
    return LeaveRequest.objects.filter(
        user=staff.user_id, kind=LeaveRequest.Kind.WORK_FROM_HOME, status=LeaveRequest.Status.APPROVED,
        start_date__lte=day, end_date__gte=day,
    ).exists()


def find_branch(staff, latitude, longitude, day):
    """The branch of theirs they are at, or an online one of theirs, which allows anywhere;
    or none on a day they were approved to work from home, which allows anywhere too."""
    branches = [staff.branch, *staff.extra_branches.all()]
    online = next((b for b in branches if b.is_online), None)
    placed = [b for b in branches if not b.is_online and b.latitude is not None]

    distances = []
    if latitude is not None and longitude is not None:
        distances = sorted(
            (metres_between(latitude, longitude, b.latitude, b.longitude), b) for b in placed)
        inside = [b for distance, b in distances if distance <= b.radius_m]
        if inside:
            return inside[0]
    if online:
        return online
    if works_from_home(staff, day):
        return None
    if not placed:
        raise NotAllowed('Your branch has no check-in location yet. Ask the office to set it.')
    if not distances:
        raise NotAllowed('Turn on location to check in at your branch.')
    distance, nearest = distances[0]
    raise Outside(f'You are {_far(distance)} from {nearest.name}, outside its {nearest.radius_m} m radius.')


def live_otp(staff_id, now):
    """Their code that still works, neither used nor run out; a new one ends the one before."""
    return AttendanceOtp.objects.filter(staff=staff_id, used_at=None, expires_at__gt=now).first()


def new_otp(staff, by, now):
    with transaction.atomic():
        # one at a time for each person, so two clicks at once do not leave two codes working
        StaffMember.objects.select_for_update(no_key=True).get(pk=staff.pk)
        AttendanceOtp.objects.filter(staff=staff, used_at=None, expires_at__gt=now).update(expires_at=now)
        return AttendanceOtp.objects.create(
            staff=staff, code=f'{secrets.randbelow(10 ** 6):06d}', expires_at=now + OTP_LIFETIME, created_by=by)


def use_otp(otp, now):
    """True when the code was still unused and now is used: it works once."""
    return AttendanceOtp.objects.filter(pk=otp.pk, used_at=None, expires_at__gt=now).update(used_at=now) == 1


def _minutes(text):
    hour, minute = text.split(':')
    return int(hour) * 60 + int(minute)


def _minutes_of(moment):
    return _minutes(timezone.localtime(moment).strftime('%H:%M'))


def _hours_on(staff, day):
    return next((h for h in staff.hours if h['day'] == day.weekday()), None)


def shift(staff, day):
    """Their hours that day, {"start": "09:00", "end": "17:00"}, or None. Nobody has any on a
    holiday, so whoever comes in is not late and may leave when they like."""
    return None if is_holiday(day) else _hours_on(staff, day)


def arrives_late(staff, day, moment, branch=None):
    """Minutes after the start of their hours, if they are past the grace time of the branch
    they check in at: their own branch's, on a work-from-home day away from their branches."""
    hours = shift(staff, day)
    if not hours:
        return 0
    minutes = _minutes_of(moment) - _minutes(hours['start'])
    return minutes if minutes > (branch or staff.branch).grace_minutes else 0


def leaves_early(staff, day, moment):
    """Minutes before the end of their hours, if they would be leaving early."""
    hours = shift(staff, day)
    return max(0, _minutes(hours['end']) - _minutes_of(moment)) if hours else 0


def may_check_out(staff, moment):
    """Once their hours are over, or earlier only with approved time off that covers that
    moment: a permission or half day during its hours, or leave for the day."""
    day = timezone.localdate(moment)
    if not leaves_early(staff, day, moment):
        return True
    clock = timezone.localtime(moment).time()
    return LeaveRequest.objects.filter(
        # a timed request covers its own hours; the others have none, and cover the day
        Q(start_time=None) | Q(start_time__lte=clock, end_time__gte=clock),
        user=staff.user_id, status=LeaveRequest.Status.APPROVED, start_date__lte=day, end_date__gte=day,
    ).exclude(kind=LeaveRequest.Kind.WORK_FROM_HOME).exists()


def shift_times(staff, record):
    """Their hours that day, and how late they came and how early they left."""
    hours = shift(staff, record.date)
    if hours is None or record.check_in is None:
        return {}
    times = {
        'shift_start': hours['start'],
        'shift_end': hours['end'],
        'late_minutes': arrives_late(staff, record.date, record.check_in, record.branch),
    }
    if record.check_out:
        times['early_minutes'] = leaves_early(staff, record.date, record.check_out)
    return times


def _due_in(staff, day):
    """Those of these staff who were to come that day: they had joined and been added here by
    then, and it is one of their working days, which every day is for those with none set.
    Nobody was on a holiday."""
    if is_holiday(day):
        return []
    added = staff.filter(joining_date__lte=day, created_at__date__lte=day)
    return [member.pk for member in added.only('hours') if not member.hours or _hours_on(member, day)]


def with_day_status(staff, day):
    """These staff, each with `day_status`: what their day counts as. What the office saved by
    hand stands. Otherwise an approved permission or half day shows as such; then what the face
    check recorded; and, when they have not come, approved leave for the day. With none of these
    the day is not marked (None) until it is over, and then absent for those who were due in.
    That is never saved, so leave approved later still counts.

    Working from home does not change it. `work_from_home` tells apart those who have a check-in
    on a day they were approved for it."""
    due = _due_in(staff, day) if day < timezone.localdate() else []
    records = Attendance.objects.filter(staff=OuterRef('pk'), date=day)
    approved = LeaveRequest.objects.filter(
        user=OuterRef('user'), status=LeaveRequest.Status.APPROVED, start_date__lte=day, end_date__gte=day)
    return staff.annotate(
        recorded=Subquery(records.values('status')[:1]),
        by_office=Exists(records.filter(edited_by__isnull=False)),
        part_leave=Subquery(approved.filter(kind__in=TIMED_KINDS).values('kind')[:1]),
        day_leave=Subquery(approved.filter(kind__in=DAY_LEAVE).values('kind')[:1]),
        no_show=Case(When(pk__in=due, then=Value(Attendance.Status.ABSENT.value)), output_field=CharField()),
        work_from_home=ExpressionWrapper(
            Exists(records.filter(check_in__isnull=False))
            & Exists(approved.filter(kind=LeaveRequest.Kind.WORK_FROM_HOME)),
            output_field=BooleanField()),
    ).annotate(day_status=Case(
        When(by_office=True, then=F('recorded')),
        When(part_leave__isnull=False, then=F('part_leave')),
        default=Coalesce('recorded', 'day_leave', 'no_show'),
        output_field=CharField(),
    ))


def _covered(requests, moment):
    """The first of these approved requests that takes in that moment of its day, to the minute."""
    clock = timezone.localtime(moment).time().replace(second=0, microsecond=0)
    return next((r for r in requests if r.start_time and r.start_time <= clock <= r.end_time), None)


def _check_in_mark(staff, hours, record, timed):
    """How their check-in compares with their hours: "late" when the day was marked so and no
    permission or half day takes in the time they came, "grace" when they came after the start
    within their branch's grace time, else "on_time". `hours` is None on a day with none."""
    if record.status == Attendance.Status.LATE and not _covered(timed, record.check_in):
        return 'late'
    if hours:
        minutes = _minutes_of(record.check_in) - _minutes(hours['start'])
        if 0 < minutes <= (record.branch or staff.branch).grace_minutes:
            return 'grace'
    return 'on_time'


def months_of(members, year, month):
    """A month of each of these staff: {their id: a dict for each day}. A day counts as
    with_day_status has it, read here in three queries for all of them rather than a day at a time.
    """
    first = datetime.date(year, month, 1)
    last = first.replace(day=calendar.monthrange(year, month)[1])
    today = timezone.localdate()

    records = {(r.staff_id, r.date): r for r in Attendance.objects.filter(
        staff__in=members, date__range=(first, last)).select_related('branch')}
    approved = defaultdict(list)
    for request in LeaveRequest.objects.filter(
            user__in=[m.user_id for m in members if m.user_id], status=LeaveRequest.Status.APPROVED,
            start_date__lte=last, end_date__gte=first):
        approved[request.user_id].append(request)
    listed = dict(Holiday.objects.filter(
        date__range=(first, last), is_removed=False).values_list('date', 'name'))
    dates = [first.replace(day=number) for number in range(1, last.day + 1)]

    months = {}
    for staff in members:
        added = timezone.localdate(staff.created_at)
        days = months[staff.pk] = []
        for day in dates:
            holiday = listed.get(day) or ('Sunday' if day.weekday() == SUNDAY else None)
            record = records.get((staff.pk, day))
            asked = [r for r in approved.get(staff.user_id, ()) if r.start_date <= day <= r.end_date]
            timed = [r for r in asked if r.kind in TIMED_KINDS]
            leave = next((r for r in asked if r.kind in DAY_LEAVE), None)

            if record and record.edited_by_id:
                status = record.status
            elif timed:
                status = timed[0].kind
            elif record:
                status = record.status
            elif leave:
                status = leave.kind
            elif (day < today and not holiday and staff.joining_date <= day and added <= day
                    and (not staff.hours or _hours_on(staff, day))):
                status = Attendance.Status.ABSENT.value
            else:
                status = None

            check_in = record.check_in if record else None
            # as in shift(): nobody has hours on a holiday
            hours = None if holiday else _hours_on(staff, day)
            days.append({
                'date': day,
                'holiday': holiday,
                'status': status,
                'work_from_home': bool(check_in)
                    and any(r.kind == LeaveRequest.Kind.WORK_FROM_HOME for r in asked),
                'check_in': check_in,
                'check_in_mark': _check_in_mark(staff, hours, record, timed) if check_in else None,
                'check_out': record.check_out if record else None,
            })
    return months


def _payable(day, today):
    """How much of the day is payable: 0 to 1."""
    if day['check_in'] and day['check_out']:
        return 0.5 if day['status'] == Attendance.Status.HALF_DAY else 1
    # today they may still check out
    return 0.5 if day['check_in'] and day['date'] < today else 0


def month_of(staff, year, month):
    """Their calendar for a month, a dict for each day, and what it adds up to.

    Working days are the days that are not holidays. A day is payable once they have both
    checked in and out on it, holiday or not, and a half day pays half. A check-in with no
    check-out pays half a day, once the day is over."""
    days = months_of([staff], year, month)[staff.pk]
    holidays = sum(1 for d in days if d['holiday'])
    today = timezone.localdate()
    return {
        'days': days,
        'working_days': len(days) - holidays,
        'payable_days': sum(_payable(d, today) for d in days),
        # the red check-ins, and days the office marked late without a time
        'late_count': sum(
            1 for d in days if d['check_in_mark'] == 'late'
            or (not d['check_in'] and d['status'] == Attendance.Status.LATE)),
        'holiday_count': holidays,
    }
