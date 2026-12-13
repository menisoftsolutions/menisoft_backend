"""Ninja request and response schemas for salary. Responses wear the envelope in
core.responses."""

import datetime
from decimal import Decimal
from typing import Annotated, List, Literal, Optional

from ninja import Schema
from pydantic import Field, StringConstraints, model_validator

from salary import rates


def _text(low, high, pattern=None):
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=low, max_length=high, pattern=pattern)]


Amount = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=5, decimal_places=2)]
Pay = Annotated[Decimal, Field(gt=0, max_digits=10, decimal_places=2)]
PFType = Literal['none', 'basic', 'gross_less_hra']


class NamedOut(Schema):
    id: int
    name: str


class SlipStaffOut(Schema):
    id: int
    full_name: str
    employee_id: str
    # changes with each new photo; null when there is none
    photo: Optional[str] = None
    job_title: NamedOut
    branch: NamedOut
    joining_date: datetime.date

    @staticmethod
    def resolve_photo(staff):
        return staff.photo_name


class BenefitOut(Schema):
    name: str
    amount: float


class BenefitIn(Schema):
    name: _text(2, 60)
    amount: Pay


class PayOut(Schema):
    gross_salary: float
    # the gross, split: in percent, and in rupees
    basic_percent: float
    hra_percent: float
    special_percent: float
    basic: float
    hra: float
    special_allowance: float
    benefits: List[BenefitOut]
    account_name: str
    bank_name: str
    account_number: str
    ifsc: str
    pf_type: str
    pf_capped: bool
    pf_number: str
    esi: bool
    # what is taken; on salary details, from a full month
    pf_amount: float
    esi_amount: float


class DetailOut(PayOut):
    # the first day of the month these start with
    effective_from: datetime.date


class DetailIn(Schema):
    gross_salary: Pay
    effective_from: datetime.date
    # the split of the gross: all three must make 100
    basic_percent: Percent = rates.BASIC_PERCENT
    hra_percent: Percent = rates.HRA_PERCENT
    special_percent: Percent = 100 - rates.BASIC_PERCENT - rates.HRA_PERCENT
    benefits: Annotated[List[BenefitIn], Field(max_length=10)] = []
    account_name: _text(2, 150)
    bank_name: _text(2, 100)
    account_number: _text(9, 18, r'^\d+$')
    # four letters of the bank, a zero, and six for the branch
    ifsc: Annotated[str, StringConstraints(strip_whitespace=True, to_upper=True, pattern=r'^[A-Za-z]{4}0[A-Za-z0-9]{6}$')]
    pf_type: PFType = 'none'
    pf_capped: bool = False
    pf_number: _text(0, 30) = ''
    esi: bool = False

    @model_validator(mode='after')
    def _rules(self):
        # a month starts on its first day
        self.effective_from = self.effective_from.replace(day=1)
        if self.basic_percent + self.hra_percent + self.special_percent != 100:
            raise ValueError('Basic salary, HRA and special allowance must add up to 100%.')
        if self.pf_type == 'none':
            self.pf_number, self.pf_capped = '', False
        elif not self.pf_number:
            raise ValueError('Enter the PF number.')
        if self.esi and self.gross_salary > rates.ESI_UP_TO:
            raise ValueError('ESI is only for a gross salary up to 21,000.')
        return self


class SalaryStaffOut(Schema):
    staff: SlipStaffOut
    # null until their salary is set
    detail: Optional[DetailOut] = None


class PayslipOut(PayOut):
    # null while the month is still running: nothing is saved yet
    id: Optional[int] = None
    staff: SlipStaffOut
    year: int
    month: int
    working_days: int
    lop_days: float
    lop_amount: float
    tds_amount: float
    addition: float
    deduction: float
    note: str
    net_pay: float


class PayslipIn(Schema):
    addition: Amount = Decimal(0)
    deduction: Amount = Decimal(0)
    note: _text(0, 200) = ''


class Params(Schema):
    search: _text(0, 100) = ''
    branch: Optional[int] = None
    page: Annotated[int, Field(ge=1)] = 1
    page_size: Annotated[int, Field(ge=1, le=100)] = 10


class MonthParams(Params):
    year: Annotated[Optional[int], Field(ge=2000, le=2100)] = None
    month: Annotated[Optional[int], Field(ge=1, le=12)] = None


class PageMeta(Schema):
    page: int
    page_size: int
    total_pages: int
    total: int
    # whatever the search
    all_count: int


class MonthMeta(PageMeta):
    year: int
    month: int
    # true once the month is over and its payslips are made
    finished: bool
    # of every payslip the search and branch match
    total_net: float


class StaffPayListOut(Schema):
    success: bool
    message: str
    data: Optional[List[SalaryStaffOut]] = None
    meta: Optional[PageMeta] = None


class StaffPayResponse(Schema):
    success: bool
    message: str
    data: Optional[SalaryStaffOut] = None


class MonthListOut(Schema):
    success: bool
    message: str
    data: Optional[List[PayslipOut]] = None
    meta: Optional[MonthMeta] = None


class PayslipListOut(Schema):
    success: bool
    message: str
    data: Optional[List[PayslipOut]] = None


class PayslipResponse(Schema):
    success: bool
    message: str
    data: Optional[PayslipOut] = None
