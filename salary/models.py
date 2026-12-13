"""How each staff member is paid, and their payslip for each month."""

from decimal import Decimal

from django.db import models

from salary import rates


class PayTo(models.Model):
    """Their pay, bank account, PF and ESI: set on the staff member, and kept on each payslip
    as they were when it was made."""

    class PF(models.TextChoices):
        NONE = 'none', 'No PF'
        BASIC = 'basic', '12% of basic'
        GROSS_LESS_HRA = 'gross_less_hra', '12% of gross excluding HRA'

    gross_salary = models.DecimalField(max_digits=10, decimal_places=2)
    # how the gross splits, in percent; the special allowance is the rest
    basic_percent = models.DecimalField(max_digits=5, decimal_places=2, default=rates.BASIC_PERCENT)
    hra_percent = models.DecimalField(max_digits=5, decimal_places=2, default=rates.HRA_PERCENT)
    # paid every month on top of the gross: [{"name": "Travel", "amount": "500.00"}]
    benefits = models.JSONField(default=list, blank=True)
    account_name = models.CharField(max_length=150)
    bank_name = models.CharField(max_length=100)
    account_number = models.CharField(max_length=18)
    ifsc = models.CharField(max_length=11)
    pf_type = models.CharField(max_length=20, choices=PF.choices, default=PF.NONE)
    # PF takes no more than rates.PF_LIMIT
    pf_capped = models.BooleanField(default=False)
    pf_number = models.CharField(max_length=30, blank=True)
    esi = models.BooleanField(default=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True

    @property
    def special_percent(self):
        return 100 - self.basic_percent - self.hra_percent

    def _split(self):
        return rates.split(self.gross_salary, self.basic_percent, self.hra_percent)

    @property
    def basic(self):
        return self._split()[0]

    @property
    def hra(self):
        return self._split()[1]

    @property
    def special_allowance(self):
        return self._split()[2]

    @property
    def benefits_total(self):
        return sum((Decimal(b['amount']) for b in self.benefits), Decimal(0))


class SalaryDetail(PayTo):
    """Their pay from a month on. A raise is a new one; the earlier months keep the old."""

    staff = models.ForeignKey('staff.StaffMember', on_delete=models.CASCADE, related_name='salary_details')
    # the first day of the month these start with
    effective_from = models.DateField()

    class Meta:
        ordering = ['effective_from']
        constraints = [
            models.UniqueConstraint(fields=['staff', 'effective_from'], name='salary_one_detail_a_month'),
        ]

    # what a full month takes, as the salary list shows it

    @property
    def pf_amount(self):
        return rates.provident_fund(
            self.pf_type, self.pf_capped, self.gross_salary, self.basic_percent, self.hra_percent)

    @property
    def esi_amount(self):
        return rates.state_insurance(self.esi, self.gross_salary, self.gross_salary)


class Payslip(PayTo):
    staff = models.ForeignKey('staff.StaffMember', on_delete=models.CASCADE, related_name='payslips')
    year = models.PositiveSmallIntegerField()
    month = models.PositiveSmallIntegerField()
    working_days = models.PositiveSmallIntegerField()
    # days of those with no pay, in parts of a day too
    lop_days = models.DecimalField(max_digits=5, decimal_places=2)
    lop_amount = models.DecimalField(max_digits=10, decimal_places=2)
    # what was taken
    pf_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    esi_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    tds_amount = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    # what the office puts on this one payslip
    addition = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    deduction = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    note = models.CharField(max_length=200, blank=True)
    net_pay = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-year', '-month', 'staff__full_name', 'id']
        constraints = [
            models.UniqueConstraint(fields=['staff', 'year', 'month'], name='salary_one_payslip_a_month'),
        ]

    def __str__(self):
        return f'{self.staff}: {self.month}/{self.year}'

    @property
    def payout(self):
        """What the month's pay came to before anything but its loss of pay is taken."""
        return self.gross_salary + self.benefits_total + self.addition - self.lop_amount
