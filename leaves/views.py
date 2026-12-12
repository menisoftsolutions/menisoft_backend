"""Leave requests: what each signed-in user asks for, the approvals page where those allowed
decide on everyone's, and the Leave policy page that says how many are paid."""

from typing import List

from django.contrib.auth import get_user_model
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Case, Count, Q, Value, When
from django.http import FileResponse
from django.utils import timezone
from ninja import File, Form, Query, Router
from ninja.files import UploadedFile
from ninja_jwt.authentication import JWTAuth

from accounts.access import Allow
from core.responses import error, success
from leaves.allowance import mark_unpaid
from leaves.models import LIMITED_KINDS, RANGE_KINDS, TIMED_KINDS, LeaveAllowance, LeaveRequest
from leaves.flow import LeaveApprover, can_decide, visible_to
from leaves.notices import ASKED_FOR, tell_approvers, tell_requester, when
from leaves.schemas import (
    AllowanceIn, LeaveDaysIn, LeaveListOut, LeaveParams, LeavePolicyResponse, LeaveRequestIn, LeaveResponse,
)
from staff.files import BadFile, document_type

# anyone signed in asks for their own
router = Router(tags=["Leave requests"], auth=JWTAuth())
# everyone's, for those allowed to see and decide
approvals_router = Router(tags=["Leave approvals"], auth=Allow())
# how many are paid, under Settings
policy_router = Router(tags=["Leave policy"], auth=Allow())

NOT_FOUND = "Leave request not found."
NO_DOCUMENT = "This request has no document."
SEARCHED = ["user__name", "user__email", "user__phone_number", "reason"]


def _leaves():
    return LeaveRequest.objects.select_related("user", "decided_by")


def _page(message, leaves, params, searched):
    """Search, filter and paginate, with how many there are at each status whatever the filters."""
    # distinct: a team lead reaches someone in two of their teams twice through the join
    counts = dict(leaves.order_by().values_list("status").annotate(n=Count("id", distinct=True)))

    if params.search:
        match = Q()
        for field in searched:
            match |= Q(**{f"{field}__icontains": params.search})
        leaves = leaves.filter(match)
    if params.kind:
        leaves = leaves.filter(kind=params.kind)
    if params.status:
        leaves = leaves.filter(status=params.status)

    if params.page is None:
        rows = list(leaves)
        page, page_size, total_pages, total = 1, max(len(rows), 1), 1, len(rows)
    else:
        paginator = Paginator(leaves, params.page_size)
        # a page past the end gives the last one
        current = paginator.get_page(params.page)
        rows = list(current)
        page, page_size = current.number, params.page_size
        total_pages, total = paginator.num_pages, paginator.count

    mark_unpaid(rows)
    return {
        **success(message, rows),
        "meta": {
            "page": page,
            "page_size": page_size,
            "total_pages": total_pages,
            "total": total,
            "all_count": sum(counts.values()),
            **{f"{status}_count": counts.get(status, 0) for status in LeaveRequest.Status.values},
        },
    }


def _document(leave):
    """Private, so it comes through the API with the sign-in, not by URL."""
    if leave is None or not leave.document:
        return 404, error(NO_DOCUMENT)
    try:
        response = FileResponse(leave.document.open(), content_type=leave.document_type, filename=leave.document_name)
    except FileNotFoundError:
        return 404, error(NO_DOCUMENT)
    response["Cache-Control"] = "private, no-store"
    return response


def _when(payload):
    """The dates and times this kind keeps, or why they can't be used."""
    kind, start, end = payload.kind, payload.start_date, payload.end_date
    if start is None:
        return None, "Choose the start date." if kind in RANGE_KINDS else "Choose the date."
    if kind in RANGE_KINDS:
        if end is None:
            return None, "Choose the end date."
        if end < start:
            return None, "The end date cannot be before the start date."
        return {"start_date": start, "end_date": end}, None
    if kind in TIMED_KINDS:
        if payload.start_time is None:
            return None, "Choose the start time."
        if payload.end_time is None:
            return None, "Choose the end time."
        if payload.end_time <= payload.start_time:
            return None, "The end time must be after the start time."
        return {"start_date": start, "end_date": start,
                "start_time": payload.start_time, "end_time": payload.end_time}, None
    return {"start_date": start, "end_date": start}, None


def _already_asked(user, days):
    """Why these days cannot be asked for again, or None: a request of theirs, waiting or
    approved, covers one of them. Two timed requests clash only where their hours cross.
    A rejected request is out of the way."""
    clashes = LeaveRequest.objects.exclude(status=LeaveRequest.Status.REJECTED).filter(
        user=user, start_date__lte=days["end_date"], end_date__gte=days["start_date"])
    if "start_time" in days:
        clashes = clashes.filter(
            Q(start_time=None) | Q(start_time__lt=days["end_time"], end_time__gt=days["start_time"]))
    leave = clashes.order_by("start_date", "start_time").first()
    if leave is None:
        return None
    state = "has been approved" if leave.status == LeaveRequest.Status.APPROVED else "is waiting for approval"
    return f"You already have a request for {ASKED_FOR[leave.kind]} {when(leave)}. It {state}."


def _decide(request, leave_id, status):
    """Approve or reject: the first one to decide settles it."""
    leave = _leaves().filter(pk=leave_id).first()
    if leave is None or not visible_to(request.auth, LeaveRequest.objects.filter(pk=leave_id)).exists():
        return 404, error(NOT_FOUND)
    if leave.status != LeaveRequest.Status.PENDING:
        return 400, error(f"This request has already been {leave.status}.")
    if not can_decide(request.auth, leave):
        return 403, error("You cannot decide this request.")
    with transaction.atomic():
        # one decision only, even when two approvers answer at once
        now = timezone.now()
        decided = LeaveRequest.objects.filter(pk=leave_id, status=LeaveRequest.Status.PENDING).update(
            status=status, decided_by=request.auth, decided_at=now, updated_at=now)
        leave = _leaves().get(pk=leave_id)
        if not decided:
            return 400, error(f"This request has already been {leave.status}.")
        tell_requester(leave)
    mark_unpaid([leave])
    return 200, success(f"Leave request {leave.status}.", leave)


# Their own

@router.get("", response={200: LeaveListOut})
def list_my_requests(request, params: Query[LeaveParams]):
    mine = _leaves().filter(user=request.auth)
    return 200, _page("Leave requests fetched.", mine, params, ["reason"])


@router.get("/check", response={200: LeaveResponse, 400: LeaveResponse})
def check_my_days(request, params: Query[LeaveDaysIn]):
    """Whether these days and hours can be asked for, so the form can say so as they are chosen."""
    days, problem = _when(params)
    problem = problem or _already_asked(request.auth, days)
    if problem:
        return 400, error(problem)
    return 200, success("These days are free.")


@router.post("", response={201: LeaveResponse, 400: LeaveResponse})
def raise_request(request, payload: Form[LeaveRequestIn], document: File[UploadedFile] = None):
    """Sent as a form, so the document comes with it."""
    fields, problem = _when(payload)
    if problem:
        return 400, error(problem)
    leave = LeaveRequest(user=request.auth, kind=payload.kind, reason=payload.reason, **fields)
    if document is not None:
        try:
            leave.document_type = document_type(document)
        except BadFile as bad:
            return 400, error(str(bad))
        leave.document = document
        leave.document_name = (document.name or "document")[-150:]
    with transaction.atomic():
        # one at a time for each person, or two sent together would both find the days free
        get_user_model().objects.select_for_update(no_key=True).get(pk=request.auth.pk)
        problem = _already_asked(request.auth, fields)
        if problem:
            return 400, error(problem)
        leave.save()
        tell_approvers(leave)
    mark_unpaid([leave])
    return 201, success("Leave request raised.", leave)


@router.get("/{int:leave_id}/document", response={404: LeaveResponse})
def get_my_document(request, leave_id: int):
    return _document(LeaveRequest.objects.filter(pk=leave_id, user=request.auth).first())


# Everyone's, on the Leave approvals page

@approvals_router.get("", auth=LeaveApprover(), response={200: LeaveListOut})
def list_requests(request, params: Query[LeaveParams]):
    # the ones still waiting first
    leaves = visible_to(request.auth, _leaves()).order_by(
        Case(When(status=LeaveRequest.Status.PENDING, then=Value(0)), default=Value(1)), "-created_at", "-id")
    page = _page("Leave requests fetched.", leaves, params, SEARCHED)
    for leave in page["data"]:
        leave.can_decide = can_decide(request.auth, leave)
    return 200, page


@approvals_router.get(
    "/{int:leave_id}/document", auth=LeaveApprover(), response={404: LeaveResponse},
)
def get_document(request, leave_id: int):
    return _document(visible_to(request.auth, LeaveRequest.objects.filter(pk=leave_id)).first())


@approvals_router.post(
    "/{int:leave_id}/approve", auth=LeaveApprover(),
    response={200: LeaveResponse, 400: LeaveResponse, 403: LeaveResponse, 404: LeaveResponse},
)
def approve_request(request, leave_id: int):
    return _decide(request, leave_id, LeaveRequest.Status.APPROVED)


@approvals_router.post(
    "/{int:leave_id}/reject", auth=LeaveApprover(),
    response={200: LeaveResponse, 400: LeaveResponse, 403: LeaveResponse, 404: LeaveResponse},
)
def reject_request(request, leave_id: int):
    return _decide(request, leave_id, LeaveRequest.Status.REJECTED)


# The policy, under Settings

def _policy():
    """Each limited kind, with no count where none is set."""
    saved = {allowance.kind: allowance for allowance in LeaveAllowance.objects.all()}
    # leave is usually counted over a year, permissions and half days over a month
    usual = {LeaveRequest.Kind.CASUAL: "year", LeaveRequest.Kind.SICK: "year"}
    return [
        {"kind": kind, "count": saved[kind].count, "period": saved[kind].period} if kind in saved
        else {"kind": kind, "count": None, "period": usual.get(kind, "month")}
        for kind in LIMITED_KINDS
    ]


@policy_router.get("", auth=Allow("leave_policy.view"), response={200: LeavePolicyResponse})
def get_leave_policy(request):
    return 200, success("Leave policy fetched.", _policy())


@policy_router.put("", auth=Allow("leave_policy.edit"), response={200: LeavePolicyResponse})
def save_leave_policy(request, payload: List[AllowanceIn]):
    """The rows sent are saved; one with no count takes its limit off."""
    with transaction.atomic():
        for row in payload:
            if row.count is None:
                LeaveAllowance.objects.filter(kind=row.kind).delete()
            else:
                LeaveAllowance.objects.update_or_create(
                    kind=row.kind, defaults={"count": row.count, "period": row.period})
    return 200, success("Leave policy saved.", _policy())
