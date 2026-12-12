"""Which of the days asked for are paid, by the numbers on the Leave policy page."""

import datetime
from collections import Counter

from holiday_calendar.models import Holiday
from holiday_calendar.rules import SUNDAY
from leaves.models import LeaveAllowance, LeaveRequest


def mark_unpaid(leaves):
    """Gives each request `.unpaid`: how many of its days (casual, sick) or its one time
    (permission, half day) are past the paid number, and `.unpaid_dates`: which days. What was asked for first is paid first,
    waiting or approved; a rejected request uses nothing, and a holiday is never counted.
    Worked out on each read, so it follows the policy and a rejection frees what it held.
    """
    leaves = list(leaves)
    for leave in leaves:
        leave.unpaid, leave.unpaid_dates = 0, set()
    limits = {allowance.kind: allowance for allowance in LeaveAllowance.objects.all()}
    wanted = {
        leave.pk: leave for leave in leaves
        if leave.kind in limits and leave.status != LeaveRequest.Status.REJECTED
    }
    if not wanted:
        return

    # whole years, as a number may be for the year
    first = datetime.date(min(leave.start_date for leave in wanted.values()).year, 1, 1)
    last = datetime.date(max(leave.end_date for leave in wanted.values()).year, 12, 31)
    holidays = set(Holiday.objects.filter(
        date__range=(first, last), is_removed=False).values_list('date', flat=True))
    asked = LeaveRequest.objects.exclude(status=LeaveRequest.Status.REJECTED).filter(
        user__in={leave.user_id for leave in wanted.values()}, kind__in=limits,
        start_date__lte=last, end_date__gte=first,
    ).order_by('created_at', 'id')

    used = Counter()
    for leave in asked:
        limit = limits[leave.kind]
        monthly = limit.period == LeaveAllowance.Period.MONTH
        for number in range((leave.end_date - leave.start_date).days + 1):
            day = leave.start_date + datetime.timedelta(days=number)
            if day.weekday() == SUNDAY or day in holidays:
                continue
            slot = (leave.user_id, leave.kind, day.year, day.month if monthly else None)
            used[slot] += 1
            if used[slot] > limit.count and leave.pk in wanted:
                wanted[leave.pk].unpaid += 1
                wanted[leave.pk].unpaid_dates.add(day)
