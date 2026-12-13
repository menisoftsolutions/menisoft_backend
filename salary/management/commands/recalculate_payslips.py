"""Work the saved payslips out again, as the Recalculate button on a payslip does.

    python manage.py recalculate_payslips                         every payslip
    python manage.py recalculate_payslips --year 2026 --month 11  one month's
    python manage.py recalculate_payslips --staff S-01            one staff member's
    python manage.py recalculate_payslips --dry-run               list what would change, save nothing

A payslip is kept as it was made until it is recalculated, so run this after a rule about
attendance, leave or pay changes. It takes attendance, leave, holidays and the salary details in
force that month as they are now; what the office added or deducted on a payslip stays."""

import calendar

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from salary import pay
from salary.models import Payslip
from staff.models import StaffMember


class Command(BaseCommand):
    help = 'Work the saved payslips out again from attendance, leave, holidays and salary details.'

    def add_arguments(self, parser):
        parser.add_argument('--year', type=int, help='only payslips of this year')
        parser.add_argument('--month', type=int, choices=range(1, 13), help='only payslips of this month')
        parser.add_argument('--staff', help="only this staff member's, by employee ID")
        parser.add_argument('--dry-run', action='store_true', help='list what would change and save nothing')

    def handle(self, *args, year=None, month=None, staff=None, dry_run=False, **options):
        slips = Payslip.objects.order_by('staff_id', 'year', 'month')
        if year:
            slips = slips.filter(year=year)
        if month:
            slips = slips.filter(month=month)
        if staff:
            if not StaffMember.objects.filter(employee_id=staff).exists():
                raise CommandError(f'No staff member has the employee ID {staff}.')
            slips = slips.filter(staff__employee_id=staff)

        looked, changed = 0, 0
        # all or nothing, so that a failure half way leaves no mix of old and new
        with transaction.atomic():
            # oldest first, each fetched as it is reached: working one out moves the TDS of the later ones
            for pk in list(slips.values_list('pk', flat=True)):
                slip = Payslip.objects.select_related('staff').get(pk=pk)
                before = slip.lop_days, slip.net_pay
                looked += 1
                if not pay.recalculate(slip):
                    self.stdout.write(f'{self._name(slip)}: their salary starts after this month, left as it is.')
                    continue
                if before != (slip.lop_days, slip.net_pay):
                    changed += 1
                    self.stdout.write(
                        f'{self._name(slip)}: days with no pay {before[0].normalize():f} -> '
                        f'{slip.lop_days.normalize():f}, '
                        f'net pay {before[1]} -> {slip.net_pay}')
            if dry_run:
                transaction.set_rollback(True)

        self.stdout.write(
            f'{looked} payslips looked at, {changed} changed' + ('. Dry run: nothing was saved.' if dry_run else '.'))

    @staticmethod
    def _name(slip):
        return f'{slip.staff.full_name} ({slip.staff.employee_id}), {calendar.month_abbr[slip.month]} {slip.year}'
