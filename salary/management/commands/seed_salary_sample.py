"""Sample staff to see salary management with: their salaries, attendance and leave for last
month and this one, and last month's payslips, printed.

    python manage.py seed_salary_sample             make them (again) and print last month's pay
    python manage.py seed_salary_sample --remove    take them all out

Everything made is named "Sample", and only that is ever removed. The salary permissions are added
too, if they are missing. For a development database."""

import datetime
from decimal import Decimal
from io import StringIO

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import ProtectedError
from django.utils import timezone

from accounts.models import User
from attendance.models import Attendance
from branches.models import Branch
from holiday_calendar.rules import is_holiday
from leaves.models import LeaveAllowance, LeaveRequest
from salary import pay
from salary.models import Payslip, SalaryDetail
from staff.models import StaffMember
from staff_setup.models import JobTitle, WorkType

ID = 'SAMPLE-'
# no mail can reach it, and none of these accounts has a password
EMAIL = '@sample.invalid'
NAME = 'Sample'
HOURS = [{'day': day, 'start': '09:00', 'end': '17:00'} for day in range(6)]

# name, salary, what their month shows
SAMPLES = [
    ('Anitha', {'gross_salary': 16000, 'pf_type': 'basic', 'esi': True,
                'benefits': [{'name': 'Travel', 'amount': '500.00'}]},
     'PF 12% of basic and ESI; missed one day and once did not check out'),
    ('Bala', {'gross_salary': 40000, 'pf_type': 'gross_less_hra', 'pf_capped': True},
     'PF on gross without HRA, limited to 1,800; casual leave, paid as far as the Leave policy goes'),
    ('Chitra', {'gross_salary': 18000, 'esi': True},
     'ESI only; a half day and a permission'),
    ('Deepak', {'gross_salary': 120000},
     'no PF or ESI and over 1,00,000, so TDS'),
    ('Ezhil', {'gross_salary': 15000},
     'joined in the middle of the month'),
]

# heading, width, the payslip's figure
COLUMNS = [
    ('Earnings', 12, lambda s: s.gross_salary + s.benefits_total + s.addition),
    ('Days', 5, lambda s: s.working_days),
    ('LOP days', 9, lambda s: s.lop_days),
    ('LOP', 10, lambda s: s.lop_amount),
    ('PF', 9, lambda s: s.pf_amount),
    ('ESI', 8, lambda s: s.esi_amount),
    ('TDS', 9, lambda s: s.tds_amount),
    ('Net pay', 12, lambda s: s.net_pay),
]


def _at(day, hour):
    return timezone.make_aware(datetime.datetime.combine(day, datetime.time(hour)))


def _working_days(first, before):
    """The days from `first` up to but not `before` that are not holidays."""
    days = (first + datetime.timedelta(days=n) for n in range((before - first).days))
    return [day for day in days if not is_holiday(day)]


def _came(staff, day, out=17):
    Attendance.objects.create(
        staff=staff, date=day, mode=Attendance.Mode.MANUAL, branch=staff.branch,
        check_in=_at(day, 9), check_out=_at(day, out) if out else None)


def _asked(staff, kind, day, **times):
    LeaveRequest.objects.create(
        user=staff.user, kind=kind, start_date=day, end_date=day, reason='Sample',
        status=LeaveRequest.Status.APPROVED, **times)


class Command(BaseCommand):
    help = 'Make sample staff with salaries, attendance and payslips, and print the payslips.'

    def add_arguments(self, parser):
        parser.add_argument('--remove', action='store_true', help='Only take the sample data out.')

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError('Sample data is for a development database: DEBUG is off here.')
        with transaction.atomic():
            removed = self._remove()
            if options['remove']:
                self.stdout.write(f'{removed} sample staff removed.')
                return
            # without these, the Salary menu shows for nobody, superusers included
            call_command('seed_permissions', stdout=StringIO())
            staff, month = self._make()
        self._show(staff, month)

    def _remove(self):
        staff = StaffMember.objects.filter(employee_id__startswith=ID)
        count = staff.count()
        # their attendance, salaries and payslips go with them, and their leave with the login
        staff.delete()
        User.objects.filter(email__endswith=EMAIL).delete()
        for items in (Branch.objects.filter(code=NAME.upper()), JobTitle.objects.filter(name=NAME),
                      WorkType.objects.filter(name=NAME)):
            for item in items:
                try:
                    item.delete()
                except ProtectedError:
                    self.stdout.write(f'Kept the "{item}" {item._meta.verbose_name}: something else uses it.')
        return count

    def _make(self):
        phones = [f'20000000{number:02}' for number in range(1, len(SAMPLES) + 1)]
        if (StaffMember.objects.filter(phone__in=phones).exists()
                or User.objects.filter(phone_number__in=phones).exists()):
            raise CommandError(f'The sample mobile numbers ({phones[0]} to {phones[-1]}) are in use.')

        today = timezone.localdate()
        this_month = today.replace(day=1)
        last_month = (this_month - datetime.timedelta(days=1)).replace(day=1)
        worked = _working_days(last_month, this_month)
        # one day more than a monthly number pays, to show loss of pay; else two days
        limit = LeaveAllowance.objects.filter(kind=LeaveRequest.Kind.CASUAL).first()
        casual = min(limit.count + 1, 8) if limit and limit.period == LeaveAllowance.Period.MONTH else 2

        branch = Branch.objects.get_or_create(code=NAME.upper(), defaults={'name': f'{NAME} branch'})[0]
        title = JobTitle.objects.get_or_create(name=NAME)[0]
        work_type = WorkType.objects.get_or_create(name=NAME)[0]

        everyone = []
        for number, ((name, salary, _), phone) in enumerate(zip(SAMPLES, phones), start=1):
            full_name = f'{NAME} {name}'
            joined = worked[len(worked) // 2] if name == 'Ezhil' else last_month.replace(year=last_month.year - 1)
            staff = StaffMember.objects.create(
                user=User.objects.create_user(f'staff{number}{EMAIL}', full_name, None, phone_number=phone),
                full_name=full_name, employee_id=f'{ID}{number:02}', phone=phone, joining_date=joined,
                job_title=title, branch=branch, work_type=work_type, hours=HOURS)
            # as if they had been here since last month began, so all of it counts
            StaffMember.objects.filter(pk=staff.pk).update(created_at=_at(last_month, 9))
            staff.refresh_from_db()
            pf = salary.get('pf_type', 'none') != 'none'
            SalaryDetail.objects.create(
                staff=staff, effective_from=last_month, account_name=full_name, bank_name='Sample Bank',
                account_number=f'{100000000000 + number}', ifsc='SAMP0000001',
                pf_number=f'TN/SAMPLE/{number:03}' if pf else '',
                **{**salary, 'gross_salary': Decimal(salary['gross_salary'])})
            self._month(name, staff, [day for day in worked if day >= joined], casual)
            for day in _working_days(this_month, today):
                _came(staff, day)
            pay.make_all(staff)
            everyone.append(staff)
        return everyone, last_month

    def _month(self, name, staff, days, casual):
        """Their attendance and leave for last month: all of it worked but for what they show."""
        kinds = LeaveRequest.Kind
        for index, day in enumerate(days):
            if name == 'Anitha' and index == 2:
                continue
            if name == 'Bala' and 4 <= index < 4 + casual:
                _asked(staff, kinds.CASUAL, day)
                continue
            out = 17
            if name == 'Anitha' and index == 3:
                out = None
            elif name == 'Chitra' and index == 5:
                _asked(staff, kinds.HALF_DAY, day, start_time=datetime.time(13), end_time=datetime.time(17))
                out = 13
            elif name == 'Chitra' and index == 8:
                _asked(staff, kinds.PERMISSION, day, start_time=datetime.time(15), end_time=datetime.time(17))
                out = 15
            _came(staff, day, out)

    def _show(self, everyone, month):
        write = self.stdout.write
        write(f'\nSample payslips for {month:%B %Y}\n')
        heading = f'{"Staff":<16}' + ''.join(f'{name:>{width}}' for name, width, _ in COLUMNS)
        write(heading)
        write('-' * len(heading))
        slips = {s.staff_id: s for s in Payslip.objects.filter(staff__in=everyone, year=month.year, month=month.month)}
        for staff in everyone:
            slip = slips[staff.pk]
            cells = ''
            for _, width, figure in COLUMNS:
                value = figure(slip)
                cells += f'{value:>{width},.2f}' if isinstance(value, Decimal) else f'{value:>{width}}'
            write(f'{staff.full_name:<16}{cells}')

        write('\nWhat each one shows:')
        for staff, (_, _, shows) in zip(everyone, SAMPLES):
            write(f'  {staff.full_name:<16}{shows}')

        limits = {a.kind: f'{a.count} a {a.period}' for a in LeaveAllowance.objects.all()}
        paid = ', '.join(
            f'{label}: {limits.get(kind, "no limit")}'
            for kind, label in (('casual', 'casual leave'), ('half_day', 'half days'), ('permission', 'permissions')))
        write(f'\nPaid by your Leave policy now: {paid}. Leave past these numbers is loss of pay.')
        write('In the admin: HR management > Salary, and each Sample staff member\'s Payslip tab.')
        write('To take the sample data out: python manage.py seed_salary_sample --remove')
