"""Salary management: what each person is paid, and their payslips."""

from django.core.paginator import Paginator
from django.db.models import Q
from django.utils import timezone
from ninja import Query, Router

from accounts.access import Allow
from core.responses import error, success
from salary import pay
from salary.models import Payslip, SalaryDetail
from salary.schemas import (
    DetailIn, MonthListOut, MonthParams, Params, PayslipIn, PayslipListOut, PayslipResponse,
    StaffPayListOut, StaffPayResponse,
)
from staff.models import StaffMember

router = Router(tags=["Salary"], auth=Allow())

NO_STAFF = "Staff member not found."
NO_PAYSLIP = "Payslip not found."


def _staff():
    return StaffMember.objects.select_related("job_title", "branch")


def _slips():
    return Payslip.objects.select_related("staff", "staff__job_title", "staff__branch")


def _matching(queryset, params, prefix=""):
    """Those whose staff member the search and branch take in."""
    if params.search:
        queryset = queryset.filter(
            Q(**{f"{prefix}full_name__icontains": params.search})
            | Q(**{f"{prefix}employee_id__icontains": params.search}))
    if params.branch:
        queryset = queryset.filter(**{f"{prefix}branch": params.branch})
    return queryset


def _page(rows, params):
    """One page of the rows, and where it is among them."""
    paginator = Paginator(rows, params.page_size)
    # a page past the end gives the last one
    current = paginator.get_page(params.page)
    return list(current), {
        "page": current.number, "page_size": params.page_size,
        "total_pages": paginator.num_pages, "total": paginator.count,
    }


def _latest(details):
    """{staff id: their latest salary details}, from details oldest first."""
    return {detail.staff_id: detail for detail in details.order_by("effective_from")}


@router.get("/staff", auth=Allow("salary.view"), response={200: StaffPayListOut})
def list_staff_salaries(request, params: Query[Params]):
    active = _staff().filter(is_active=True)
    rows, meta = _page(_matching(active, params), params)
    details = _latest(SalaryDetail.objects.filter(staff__in=rows))
    return 200, {
        **success("Salaries fetched.", [{"staff": s, "detail": details.get(s.pk)} for s in rows]),
        "meta": {**meta, "all_count": active.count()},
    }


@router.put(
    "/staff/{int:staff_id}", auth=Allow("salary.edit"),
    response={200: StaffPayResponse, 404: StaffPayResponse},
)
def save_staff_salary(request, staff_id: int, payload: DetailIn):
    staff = _staff().filter(pk=staff_id).first()
    if staff is None:
        return 404, error(NO_STAFF)
    # months already over are paid as things were, not by what is being saved
    pay.make_all(staff)
    fields = payload.dict()
    # the rest of the split, which is not kept
    fields.pop("special_percent")
    # JSON has no decimals
    fields["benefits"] = [{"name": b["name"], "amount": f'{b["amount"]:.2f}'} for b in fields["benefits"]]
    SalaryDetail.objects.update_or_create(
        staff=staff, effective_from=fields.pop("effective_from"), defaults=fields)
    detail = _latest(SalaryDetail.objects.filter(staff=staff))[staff.pk]
    return 200, success("Salary saved.", {"staff": staff, "detail": detail})


@router.get("/payslips", auth=Allow("salary.view"), response={200: MonthListOut})
def list_payslips(request, params: Query[MonthParams]):
    """A month's payslips. A finished month's are made here if they were not; the running
    month's are only worked out, up to yesterday."""
    today = timezone.localdate()
    this_month = (today.year, today.month)
    pay.make_due()
    if params.year and params.month:
        year, month = params.year, params.month
    else:
        # the month just ended, when it has anything to show
        year, month = pay.last_finished_month()
        if not Payslip.objects.filter(year=year, month=month).exists():
            year, month = this_month

    if (year, month) == this_month:
        staff = _staff().filter(is_active=True, salary_details__isnull=False).distinct()
        everyone = []
        for member in _matching(staff, params).order_by("full_name", "id"):
            detail = pay.detail_for(member, year, month)
            # their salary may start later, and so may they
            if detail and pay.first_month(member) <= this_month:
                everyone.append(pay.draft(member, year, month, detail))
        all_count = staff.count()
        rows, meta = _page(everyone, params)
    else:
        slips = _slips().filter(year=year, month=month)
        matched = _matching(slips, params, "staff__")
        everyone, all_count = list(matched), slips.count()
        rows, meta = _page(everyone, params)

    return 200, {
        **success("Payslips fetched.", rows),
        "meta": {
            **meta, "all_count": all_count, "year": year, "month": month,
            "finished": (year, month) < this_month,
            "total_net": sum(s.net_pay for s in everyone),
        },
    }


@router.get(
    "/staff/{int:staff_id}/payslips", auth=Allow("salary.view"),
    response={200: PayslipListOut, 404: PayslipListOut},
)
def list_staff_payslips(request, staff_id: int):
    staff = _staff().filter(pk=staff_id).first()
    if staff is None:
        return 404, error(NO_STAFF)
    pay.make_all(staff)
    return 200, success("Payslips fetched.", list(_slips().filter(staff=staff)))


@router.get(
    "/payslips/{int:payslip_id}", auth=Allow("salary.view"),
    response={200: PayslipResponse, 404: PayslipResponse},
)
def get_payslip(request, payslip_id: int):
    slip = _slips().filter(pk=payslip_id).first()
    if slip is None:
        return 404, error(NO_PAYSLIP)
    return 200, success("Payslip fetched.", slip)


@router.patch(
    "/payslips/{int:payslip_id}", auth=Allow("salary.edit"),
    response={200: PayslipResponse, 404: PayslipResponse},
)
def adjust_payslip(request, payslip_id: int, payload: PayslipIn):
    slip = _slips().filter(pk=payslip_id).first()
    if slip is None:
        return 404, error(NO_PAYSLIP)
    slip.addition, slip.deduction, slip.note = payload.addition, payload.deduction, payload.note
    slip.save()
    pay.reckon_from(slip.staff, slip.year, slip.month)
    return 200, success("Payslip saved.", _slips().get(pk=slip.pk))


@router.post(
    "/payslips/{int:payslip_id}/recalculate", auth=Allow("salary.edit"),
    response={200: PayslipResponse, 400: PayslipResponse, 404: PayslipResponse},
)
def recalculate_payslip(request, payslip_id: int):
    """Take attendance, leave, holidays and the salary details in force that month, as they are
    now."""
    slip = _slips().filter(pk=payslip_id).first()
    if slip is None:
        return 404, error(NO_PAYSLIP)
    if not pay.recalculate(slip):
        return 400, error("Their salary starts after this month.")
    return 200, success("Payslip recalculated.", _slips().get(pk=slip.pk))
