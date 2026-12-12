"""The admin panel's first page: the signed-in person's own day and work, and, for those who look after
others, how their people and projects are doing. Each part follows the rules of the page it sums up."""

import datetime
from typing import Optional

from django.db.models import Count, Q
from django.http import FileResponse
from django.utils import timezone
from ninja import Router
from ninja_jwt.authentication import JWTAuth

from attendance.access import visible_staff
from attendance.models import Attendance
from attendance.rules import month_of, shift_times, with_day_status
from core.responses import error, success
from holiday_calendar.models import Holiday
from leaves.flow import APPROVE, visible_to
from leaves.models import LeaveRequest
from overview.schemas import OverviewResponse
from projects.models import Project
from staff.models import StaffMember
from tasks.access import Rights
from tasks.models import Task
from teams.leading import leads_a_team

# anyone signed in: nothing here is more than they may see on the page it comes from
router = Router(tags=["Overview"], auth=JWTAuth())

# on the attendance chart, today included
DAYS = 7
TASKS_SHOWN = 6
PROJECTS_SHOWN = 6


def _own_day(staff):
    """Their own attendance: today, and the month so far."""
    today = timezone.localdate()
    month = month_of(staff, today.year, today.month)
    day = month["days"][today.day - 1]
    record = Attendance.objects.filter(staff=staff, date=today).select_related("branch").first()
    hours = next((h for h in staff.hours if h["day"] == today.weekday()), None)
    return {
        "id": staff.pk,
        "designation": staff.job_title.name,
        "branch": staff.branch.name,
        "photo": staff.photo_name,
        "shift_start": hours["start"] if hours and not day["holiday"] else None,
        "shift_end": hours["end"] if hours and not day["holiday"] else None,
        "late_minutes": shift_times(staff, record).get("late_minutes", 0) if record else 0,
        "today": day,
        "month": month,
    }


def _own_work(user, staff):
    today = timezone.localdate()
    mine = Task.objects.filter(assignee=staff, project__is_active=True)
    open_ = mine.exclude(status=Task.Status.DONE)
    counts = open_.aggregate(
        open=Count("pk"), in_progress=Count("pk", filter=Q(status=Task.Status.IN_PROGRESS)),
        review=Count("pk", filter=Q(status=Task.Status.REVIEW)), overdue=Count("pk", filter=Q(due_date__lt=today)))
    first = today.replace(day=1)
    return {
        **counts,
        "done_this_month": mine.filter(status=Task.Status.DONE, done_at__date__gte=first).count(),
        "tasks": list(open_.select_related("project").order_by(*Task._meta.ordering)[:TASKS_SHOWN]),
    }


def _own_leave(user):
    today = timezone.localdate()
    requests = LeaveRequest.objects.filter(user=user, end_date__gte=today)
    return {
        "pending": requests.filter(status=LeaveRequest.Status.PENDING).count(),
        "next": requests.filter(status=LeaveRequest.Status.APPROVED).order_by("start_date", "start_time").first(),
    }


def _people(user):
    """Today's attendance and the last few days', of everyone or of the teams they lead."""
    if not (user.can("attendance.view") or leads_a_team(user)):
        return None
    today = timezone.localdate()
    scope = StaffMember.objects.filter(pk__in=visible_staff(user).values("pk"), is_active=True)
    staff = list(with_day_status(scope, today).select_related("job_title").order_by("full_name"))
    came = set(Attendance.objects.filter(
        staff__in=scope, date=today, check_in__isnull=False).values_list("staff_id", flat=True))

    first = today - datetime.timedelta(days=DAYS - 1)
    named = dict(Holiday.objects.filter(date__range=(first, today), is_removed=False).values_list("date", "name"))
    marks = {
        row["date"]: row for row in Attendance.objects.filter(
            staff__in=scope, date__range=(first, today), check_in__isnull=False,
        ).values("date").annotate(late=Count("pk", filter=Q(status=Attendance.Status.LATE)), came=Count("pk"))
    }
    days = []
    for number in range(DAYS):
        day = first + datetime.timedelta(days=number)
        row = marks.get(day, {"came": 0, "late": 0})
        days.append({
            "date": day, "on_time": row["came"] - row["late"], "late": row["late"],
            "holiday": named.get(day) or ("Sunday" if day.weekday() == 6 else None)})

    off = {"casual", "sick", "comp_off"}
    return {
        "everyone": user.can("attendance.view"),
        "total": len(staff),
        "came": len(came),
        "late": sum(1 for s in staff if s.day_status == "late"),
        "on_leave": sum(1 for s in staff if s.day_status in off),
        "days": days,
        # those not in yet or away, the ones on leave first
        "away": sorted(
            ({"id": s.pk, "full_name": s.full_name, "photo": s.photo_name, "job_title": s.job_title.name,
              "on_leave": s.day_status in off} for s in staff if s.pk not in came),
            key=lambda s: not s["on_leave"]),
    }


def _waiting(user, rights):
    """What only they can move on."""
    leaves = 0
    if user.can(APPROVE):
        leaves = visible_to(user, LeaveRequest.objects.filter(
            status=LeaveRequest.Status.PENDING)).exclude(user=user).distinct().count()
    seen = Task.objects.filter(rights.seen(), project__is_active=True).select_related("project", "team")
    tickets = [t for t in seen.filter(is_ticket=True, assignee=None).exclude(status=Task.Status.DONE)]
    reviews = [t for t in seen.filter(status=Task.Status.REVIEW)]
    return {
        "leaves": leaves,
        "tickets": sum(1 for t in tickets if rights.manages_task(t)),
        "reviews": sum(1 for t in reviews if rights.manages_task(t)),
    }


def _projects(rights):
    """The projects whose work they follow, the busiest first."""
    followed = [p.pk for p in rights.projects().filter(is_active=True) if rights.reach(p.pk) != "own"]
    if not followed:
        return None
    work = Q(is_ticket=False) | Q(assignee__isnull=False)
    done = Q(status=Task.Status.DONE)
    counts = {
        row["project_id"]: row for row in Task.objects.filter(
            rights.seen(), project__in=followed).order_by().values("project_id").annotate(
            tasks=Count("pk", filter=work), done=Count("pk", filter=work & done),
            overdue=Count("pk", filter=~done & Q(due_date__lt=timezone.localdate())),
            tickets=Count("pk", filter=Q(is_ticket=True) & ~done))
    }
    rows = [
        {"id": p.pk, "key": p.key, "name": p.name, "client": p.client.name, "status": p.status, "deadline": p.deadline,
         **{name: counts.get(p.pk, {}).get(name, 0) for name in ("tasks", "done", "overdue", "tickets")}}
        for p in Project.objects.filter(pk__in=followed).select_related("client")
    ]
    rows.sort(key=lambda row: (row["tasks"] - row["done"] + row["tickets"], row["tasks"]), reverse=True)
    return {"total": len(rows), "tickets": sum(row["tickets"] for row in rows), "shown": rows[:PROJECTS_SHOWN]}


@router.get("", response={200: OverviewResponse})
def get_overview(request):
    user = request.auth
    staff: Optional[StaffMember] = StaffMember.objects.select_related(
        "job_title", "branch").filter(user=user, is_active=True).first()
    rights = Rights(user)
    return 200, success("Overview fetched.", {
        "day": _own_day(staff) if staff else None,
        "work": _own_work(user, staff) if staff else None,
        "leave": _own_leave(user) if staff else None,
        "people": _people(user),
        "waiting": _waiting(user, rights),
        "projects": _projects(rights),
    })


@router.get("/photo", response={404: dict})
def my_photo(request):
    """One's own, which takes no permission."""
    staff = StaffMember.objects.filter(user=request.auth).first()
    if staff is None or not staff.photo:
        return 404, error("No photo.")
    try:
        response = FileResponse(staff.photo.open(), content_type="image/webp")
    except FileNotFoundError:
        return 404, error("No photo.")
    response["Cache-Control"] = "private, no-store"
    return response
