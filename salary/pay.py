"""A month's pay: the gross salary and benefits, less the days with no pay, PF, ESI and TDS.

A working day is one they were to come on: not a Sunday or a listed holiday, and one of the
days in their hours (every day when they have none set). It is paid once they have both
checked in and out; checking in and not out is paid as half a day; or it is casual or sick
leave within the Leave policy's number, or comp-off.
Days before they joined are not paid. Days before they were added here are, as there was
nowhere to check in."""

import datetime
from collections import defaultdict
from decimal import Decimal

from django.utils import timezone

from attendance.models import Attendance
from attendance.rules import DAY_LEAVE, months_of
from leaves.allowance import mark_unpaid
from leaves.models import TIMED_KINDS, LeaveRequest
from salary import rates
from salary.models import Payslip, SalaryDetail
from staff.models import StaffMember

# how long a day is for someone with no hours set, in minutes
DAY_MINUTES = 8 * 60
# what a payslip takes over from the staff member's salary details
COPIED = [
    'gross_salary', 'basic_percent', 'hra_percent', 'benefits', 'account_name', 'bank_name', 'account_number', 'ifsc',
    'pf_type', 'pf_capped', 'pf_number', 'esi',
]


# Which days have no pay

def _minutes(moment):
    return moment.hour * 60 + moment.minute


def _day_minutes(hours):
    if not hours:
        return DAY_MINUTES
    start, end = (datetime.time.fromisoformat(hours[key]) for key in ('start', 'end'))
    return _minutes(end) - _minutes(start)


def _lost(day, asked, hours):
    """How much of one working day, already over, has no pay: 0 to 1. `day` is as months_of()
    has it, `asked` the approved requests that take it in."""
    status = day['status']
    attended = bool(day['check_in'] and day['check_out'])
    # how much of the day they earned by coming: a check-in with no check-out is half
    earned = Decimal(1) if attended else Decimal('0.5') if day['check_in'] else Decimal(0)
    if status == Attendance.Status.ABSENT:
        return Decimal(1)
    leave = next((r for r in asked if r.kind in DAY_LEAVE), None)
    if leave:
        return 1 - earned if day['date'] in leave.unpaid_dates else Decimal(0)
    # marked as leave by the office, with no request behind it
    if status in DAY_LEAVE:
        return Decimal(0)

    # a status the office set stands over a permission or half day
    timed = [r for r in asked if r.kind in TIMED_KINDS] if status in TIMED_KINDS else []
    lost, to_attend = Decimal(0), Decimal(1)
    half = next((r for r in timed if r.kind == LeaveRequest.Kind.HALF_DAY), None)
    if half or status == Attendance.Status.HALF_DAY:
        to_attend = Decimal('0.5')
        if half is None or half.unpaid:
            lost += Decimal('0.5')
    if not attended:
        return lost + to_attend - min(earned, to_attend)
    for request in timed:
        if request.kind == LeaveRequest.Kind.PERMISSION and request.unpaid:
            lost += Decimal(_minutes(request.end_time) - _minutes(request.start_time)) / _day_minutes(hours)
    return min(lost, Decimal(1))


def count_days(members, year, month):
    """{staff id: (working days, days with no pay)} for the month, up to yesterday."""
    today = timezone.localdate()
    months = months_of(members, year, month)
    dates = [d['date'] for d in next(iter(months.values()), [])]
    requests = []
    if dates:
        requests = list(LeaveRequest.objects.filter(
            user__in=[m.user_id for m in members if m.user_id], status=LeaveRequest.Status.APPROVED,
            start_date__lte=dates[-1], end_date__gte=dates[0]))
        mark_unpaid(requests)
    approved = defaultdict(list)
    for request in requests:
        approved[request.user_id].append(request)

    counted = {}
    for staff in members:
        added = timezone.localdate(staff.created_at)
        working, lost = 0, Decimal(0)
        for day in months[staff.pk]:
            date = day['date']
            hours = next((h for h in staff.hours if h['day'] == date.weekday()), None)
            if day['holiday'] or (staff.hours and not hours):
                continue
            working += 1
            if date < staff.joining_date:
                lost += 1
            # before they were added here, only what was recorded for the day is looked at
            elif date < today and (date >= added or day['status']):
                asked = [r for r in approved.get(staff.user_id, ()) if r.start_date <= date <= r.end_date]
                lost += _lost(day, asked, hours)
        counted[staff.pk] = (working, rates.money(lost))
    return counted


# What a payslip comes to

def add_up(slip, earlier):
    """The loss of pay, PF, ESI, TDS and net pay of a payslip, from its days and amounts.
    `earlier` are the payslips of the same financial year before it, for the TDS."""
    gross = slip.gross_salary
    share = slip.lop_days / slip.working_days if slip.working_days else Decimal(0)
    slip.lop_amount = rates.money((gross + slip.benefits_total) * share)
    earned = gross - rates.money(gross * share)
    slip.pf_amount = rates.provident_fund(
        slip.pf_type, slip.pf_capped, earned, slip.basic_percent, slip.hra_percent)
    slip.esi_amount = rates.state_insurance(slip.esi, gross, earned)

    slip.tds_amount = Decimal(0)
    if slip.pf_type == Payslip.PF.NONE and not slip.esi:
        year_pay = sum((s.payout for s in earlier), slip.payout)
        if year_pay > rates.TDS_OVER:
            # the month it crosses pays on the whole year so far, each one after on its own
            taken = sum((s.tds_amount for s in earlier), Decimal(0))
            slip.tds_amount = max(Decimal(0), rates.money(year_pay * rates.TDS_RATE) - taken)

    taken = slip.pf_amount + slip.esi_amount + slip.tds_amount + slip.deduction
    slip.net_pay = max(Decimal(0), slip.payout - taken)


def year_so_far(staff, year, month):
    """Their payslips of the financial year of (year, month), before that month."""
    start = rates.financial_year(year, month)
    return [
        s for s in Payslip.objects.filter(staff=staff, year__in=(start, start + 1))
        if rates.financial_year(s.year, s.month) == start and (s.year, s.month) < (year, month)
    ]


def work_out(slip, detail, days):
    """Fill a payslip in from their salary details and the month's days, as they are now.
    What the office added or deducted stays."""
    for field in COPIED:
        setattr(slip, field, getattr(detail, field))
    slip.working_days, slip.lop_days = days
    add_up(slip, year_so_far(slip.staff, slip.year, slip.month))


def recalculate(slip):
    """Work a saved payslip out again, from attendance, leave, holidays and the salary details in
    force that month as they are now, and the later ones of its financial year after it. False,
    with nothing changed, when their salary starts after the month."""
    detail = detail_for(slip.staff, slip.year, slip.month)
    if detail is None:
        return False
    work_out(slip, detail, count_days([slip.staff], slip.year, slip.month)[slip.staff_id])
    slip.save()
    reckon_from(slip.staff, slip.year, slip.month)
    return True


def reckon_from(staff, year, month):
    """Add up again that month's payslip and the later ones of its financial year, as a change
    to one moves the TDS of those after it."""
    start = rates.financial_year(year, month)
    slips = Payslip.objects.filter(staff=staff, year__in=(start, start + 1)).order_by('year', 'month')
    for slip in slips:
        if rates.financial_year(slip.year, slip.month) == start and (slip.year, slip.month) >= (year, month):
            add_up(slip, year_so_far(staff, slip.year, slip.month))
            slip.save()


# Which payslips there are to make

def detail_for(staff, year, month):
    """The salary details in force in that month, or None before their first."""
    return SalaryDetail.objects.filter(
        staff=staff, effective_from__lte=datetime.date(year, month, 1)).order_by('-effective_from').first()


def first_month(staff):
    """(year, month) their payslips can start: when they joined, or were added here if later."""
    first = max(staff.joining_date, timezone.localdate(staff.created_at))
    return first.year, first.month


def last_finished_month():
    day = timezone.localdate().replace(day=1) - datetime.timedelta(days=1)
    return day.year, day.month


def draft(staff, year, month, detail):
    """One payslip, worked out and not saved."""
    slip = Payslip(staff=staff, year=year, month=month, addition=Decimal(0), deduction=Decimal(0))
    work_out(slip, detail, count_days([staff], year, month)[staff.pk])
    return slip


def make_all(staff):
    """Make every payslip of theirs that is due, oldest first, as TDS goes by those before."""
    if not staff.is_active:
        return
    first = SalaryDetail.objects.filter(staff=staff).order_by('effective_from').first()
    if first is None:
        return
    made = set(staff.payslips.values_list('year', 'month'))
    year, month = max(first_month(staff), (first.effective_from.year, first.effective_from.month))
    while (year, month) <= last_finished_month():
        if (year, month) not in made:
            slip = draft(staff, year, month, detail_for(staff, year, month))
            # another request may have made it meanwhile
            Payslip.objects.bulk_create([slip], ignore_conflicts=True)
        year, month = (year, month + 1) if month < 12 else (year + 1, 1)


def make_due():
    """Make everyone's payslips that are due and not made yet."""
    for staff in StaffMember.objects.filter(is_active=True, salary_details__isnull=False).distinct():
        make_all(staff)
