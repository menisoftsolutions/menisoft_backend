import datetime
import json
from decimal import Decimal
from io import StringIO

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from ninja_jwt.tokens import RefreshToken

from accounts.models import Permission, Role, User
from attendance.models import Attendance
from branches.models import Branch
from holiday_calendar.models import Holiday
from leaves.models import LeaveAllowance, LeaveRequest
from salary import pay, rates
from salary.models import Payslip, SalaryDetail
from staff.models import StaffMember
from staff_setup.models import JobTitle, WorkType

WEEK = [{'day': day, 'start': '09:00', 'end': '17:00'} for day in range(6)]
BANK = {
    'gross_salary': '26000', 'account_name': 'Priya Raman', 'bank_name': 'Indian Bank',
    'account_number': '123456789012', 'ifsc': 'idib000e001',
}


def on(year, month, day, hour=9, minute=0):
    return timezone.make_aware(datetime.datetime(year, month, day, hour, minute))


def last_month():
    day = timezone.localdate().replace(day=1) - datetime.timedelta(days=1)
    return day.year, day.month


class SalaryTests(TestCase):
    """Last month, whenever the tests are run: every working day of it attended unless a test
    says otherwise."""

    def setUp(self):
        call_command('seed_permissions', stdout=StringIO())
        self.user = User.objects.create_superuser('admin@example.com', 'Admin', 'Secret-pass-123')
        self.login = User.objects.create_user('priya@example.com', 'Priya', 'Secret-pass-123')
        self.act_as(self.user)
        self.year, self.month = last_month()
        branch = Branch.objects.create(name='Erode', code='ERD')
        self.staff = StaffMember.objects.create(
            full_name='Priya Raman', employee_id='S-01', phone='9876543210', joining_date='2020-01-01',
            job_title=JobTitle.objects.create(name='Developer'), work_type=WorkType.objects.create(name='Regular'),
            branch=branch, hours=WEEK, user=self.login)
        # added here long ago, so that every day of last month counts
        StaffMember.objects.filter(pk=self.staff.pk).update(created_at=on(self.year - 1, 1, 1))
        self.staff.refresh_from_db()

        first = datetime.date(self.year, self.month, 1)
        dates = (first + datetime.timedelta(days=n) for n in range(31))
        self.days = [d for d in dates if d.month == self.month and d.weekday() != 6]
        for day in self.days:
            Attendance.objects.create(
                staff=self.staff, date=day, mode='face', check_in=on(day.year, day.month, day.day),
                check_out=on(day.year, day.month, day.day, 17))

    def act_as(self, user):
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {RefreshToken.for_user(user).access_token}'}

    def call(self, method, path, body=None):
        send = getattr(self.client, method)
        if body is None:
            return send(f'/api/v1/salary{path}', **self.auth)
        return send(f'/api/v1/salary{path}', data=json.dumps(body), content_type='application/json', **self.auth)

    def body(self, **fields):
        return {**BANK, 'effective_from': f'{self.year}-{self.month:02}-01', **fields}

    def set_salary(self, **fields):
        res = self.call('put', f'/staff/{self.staff.pk}', self.body(**fields))
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['data']['detail']

    def slip(self):
        res = self.call('get', f'/payslips?year={self.year}&month={self.month}')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['data'][0]

    def remade(self):
        res = self.call('post', f'/payslips/{self.slip()["id"]}/recalculate')
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['data']

    def leave(self, kind, first, last=None, **times):
        LeaveRequest.objects.create(
            user=self.login, kind=kind, start_date=first, end_date=last or first, reason='x',
            status='approved', **times)

    def miss(self, *days):
        Attendance.objects.filter(staff=self.staff, date__in=days).delete()

    def test_salary_details(self):
        detail = self.set_salary(gross_salary='16000', ifsc='idib000e001')
        self.assertEqual(
            (detail['ifsc'], detail['basic'], detail['hra'], detail['special_allowance'],
             detail['pf_amount'], detail['esi_amount']),
            ('IDIB000E001', 8000, 2400, 5600, 0, 0))
        detail = self.set_salary(gross_salary='16000', pf_type='basic', pf_number='TN/MAS/123', esi=True)
        self.assertEqual((detail['pf_amount'], detail['esi_amount']), (960, 120))
        # 12% of all but the HRA
        detail = self.set_salary(gross_salary='16000', pf_type='gross_less_hra', pf_number='TN/1')
        self.assertEqual(detail['pf_amount'], 1632)
        detail = self.set_salary(gross_salary='40000', pf_type='basic', pf_number='TN/1', pf_capped=True)
        self.assertEqual(detail['pf_amount'], 1800)
        # without PF its number and limit are dropped
        detail = self.set_salary(pf_number='TN/1', pf_capped=True)
        self.assertEqual((detail['pf_number'], detail['pf_capped']), ('', False))
        bad = [
            {'gross_salary': 0}, {'account_number': '12ab'}, {'ifsc': 'IDIB123'}, {'bank_name': ''},
            {'pf_type': 'basic'}, {'pf_type': 'half'}, {'gross_salary': 21001, 'esi': True},
            {'benefits': [{'name': 'Travel', 'amount': 0}]}, {'effective_from': 'Dec 2026'},
        ]
        for fields in bad:
            with self.subTest(fields=fields):
                res = self.call('put', f'/staff/{self.staff.pk}', self.body(**fields))
                self.assertEqual(res.status_code, 422)
        listed = self.call('get', '/staff').json()['data']
        self.assertEqual(listed[0]['detail']['gross_salary'], 26000)

    def test_the_split_of_the_gross_is_set_for_each_salary(self):
        split = {'basic_percent': '60', 'hra_percent': '10', 'special_percent': '30'}
        detail = self.set_salary(gross_salary='16000', pf_type='basic', pf_number='TN/1', **split)
        self.assertEqual(
            (detail['basic_percent'], detail['hra_percent'], detail['special_percent']), (60, 10, 30))
        self.assertEqual((detail['basic'], detail['hra'], detail['special_allowance']), (9600, 1600, 4800))
        # PF is 12% of that basic
        self.assertEqual(detail['pf_amount'], 1152)
        # or of all but that HRA
        detail = self.set_salary(gross_salary='16000', pf_type='gross_less_hra', pf_number='TN/1', **split)
        self.assertEqual(detail['pf_amount'], 1728)
        # parts of a percent
        detail = self.set_salary(
            gross_salary='16000', basic_percent='42.5', hra_percent='12.5', special_percent='45')
        self.assertEqual((detail['basic'], detail['hra'], detail['special_allowance']), (6800, 2000, 7200))
        # the payslip is made with it, and keeps it until it is recalculated
        self.set_salary(gross_salary='16000', pf_type='basic', pf_number='TN/1', **split)
        slip = self.slip()
        self.assertEqual((slip['basic_percent'], slip['basic'], slip['special_allowance'], slip['pf_amount']),
                         (60, 9600, 4800, 1152))
        self.set_salary(gross_salary='16000', pf_type='basic', pf_number='TN/1',
                        basic_percent='40', hra_percent='15', special_percent='45')
        self.assertEqual(self.slip()['basic'], 9600)
        slip = self.remade()
        self.assertEqual((slip['basic_percent'], slip['basic'], slip['pf_amount']), (40, 6400, 768))
        # all three must make 100, with two decimals at most
        bad = [
            {'basic_percent': 60},
            {'basic_percent': 50, 'hra_percent': 15, 'special_percent': 34},
            {'basic_percent': -10, 'hra_percent': 60, 'special_percent': 50},
            {'basic_percent': 101, 'hra_percent': 0, 'special_percent': -1},
            {'basic_percent': '50.005', 'hra_percent': '14.995', 'special_percent': 35},
        ]
        for fields in bad:
            with self.subTest(fields=fields):
                res = self.call('put', f'/staff/{self.staff.pk}', self.body(**fields))
                self.assertEqual(res.status_code, 422)

    def test_a_full_month(self):
        self.set_salary(
            gross_salary='16000', pf_type='basic', pf_number='TN/1', esi=True,
            benefits=[{'name': 'Travel', 'amount': 500}])
        slip = self.slip()
        self.assertEqual((slip['working_days'], slip['lop_days']), (len(self.days), 0))
        self.assertEqual(
            (slip['basic'], slip['hra'], slip['special_allowance'], slip['benefits'][0]['amount']),
            (8000, 2400, 5600, 500))
        self.assertEqual(
            (slip['pf_amount'], slip['esi_amount'], slip['tds_amount'], slip['net_pay']),
            (960, 120, 0, 15420))
        self.assertEqual(slip['account_number'], '123456789012')

    def test_loss_of_pay_comes_off_before_pf_and_esi(self):
        self.miss(*self.days[:2])
        self.set_salary(gross_salary='16000', pf_type='basic', pf_number='TN/1', esi=True,
                        benefits=[{'name': 'Travel', 'amount': 500}])
        slip = self.slip()
        working = len(self.days)
        earned = Decimal(16000) - rates.money(Decimal(16000) * 2 / working)
        self.assertEqual(Decimal(str(slip['lop_amount'])), rates.money(Decimal(16500) * 2 / working))
        self.assertEqual(Decimal(str(slip['pf_amount'])),
                         rates.money(rates.money(earned / 2) * Decimal('0.12')))
        self.assertEqual(Decimal(str(slip['esi_amount'])), rates.money(earned * Decimal('0.0075')))

    def test_tds_once_the_year_passes_a_lakh(self):
        def slip(**fields):
            made = Payslip(
                gross_salary=Decimal(60000), benefits=[], lop_days=Decimal(0), working_days=26,
                addition=Decimal(0), deduction=Decimal(0), pf_type='none', esi=False)
            for name, value in fields.items():
                setattr(made, name, value)
            return made

        first, second, third, covered = slip(), slip(), slip(), slip(pf_type='basic')
        pay.add_up(first, [])
        pay.add_up(second, [first])
        pay.add_up(third, [first, second])
        pay.add_up(covered, [first, second])
        # nothing, then 1% of the 1,20,000 so far, then 1% of the month
        self.assertEqual([s.tds_amount for s in (first, second, third, covered)], [0, 1200, 600, 0])
        self.assertEqual(second.net_pay, 58800)

    def test_the_salary_starts_with_its_month(self):
        today = timezone.localdate()
        self.set_salary(gross_salary='30000', effective_from=today.isoformat())
        res = self.call('get', f'/payslips?year={self.year}&month={self.month}').json()
        self.assertEqual(res['data'], [])
        # from last month at the old figure: this month's stays as the latest
        self.set_salary(gross_salary='26000')
        self.assertEqual(self.slip()['gross_salary'], 26000)
        detail = self.call('get', '/staff').json()['data'][0]['detail']
        self.assertEqual((detail['gross_salary'], detail['effective_from']),
                         (30000, today.replace(day=1).isoformat()))

    def test_a_day_with_no_times_is_not_paid_and_a_check_in_alone_is_half(self):
        self.miss(self.days[0])
        Attendance.objects.filter(date=self.days[1]).update(check_out=None)
        self.set_salary()
        slip = self.slip()
        self.assertEqual(slip['lop_days'], 1.5)
        self.assertEqual(Decimal(str(slip['lop_amount'])), rates.money(Decimal(26000) * Decimal('1.5') / len(self.days)))

    def test_the_command_works_saved_payslips_out_again(self):
        self.set_salary()
        self.assertEqual(self.slip()['lop_days'], 0)
        # a payslip keeps its figures when the attendance changes afterwards
        Attendance.objects.filter(date=self.days[1]).update(check_out=None)
        self.assertEqual(self.slip()['lop_days'], 0)

        out = StringIO()
        call_command('recalculate_payslips', '--dry-run', stdout=out)
        self.assertIn('days with no pay 0 -> 0.5', out.getvalue())
        self.assertIn('1 payslips looked at, 1 changed. Dry run: nothing was saved.', out.getvalue())
        self.assertEqual(self.slip()['lop_days'], 0)

        # another month's payslips are not touched
        call_command('recalculate_payslips', '--month', str(self.month % 12 + 1), stdout=StringIO())
        self.assertEqual(self.slip()['lop_days'], 0)
        with self.assertRaises(CommandError):
            call_command('recalculate_payslips', '--staff', 'NOBODY', stdout=StringIO())

        out = StringIO()
        call_command('recalculate_payslips', '--year', str(self.year), '--staff', 'S-01', stdout=out)
        self.assertIn('Priya Raman (S-01)', out.getvalue())
        self.assertIn('1 payslips looked at, 1 changed.', out.getvalue())
        self.assertEqual(self.slip()['lop_days'], 0.5)
        # nothing more to change the second time
        out = StringIO()
        call_command('recalculate_payslips', stdout=out)
        self.assertIn('1 payslips looked at, 0 changed.', out.getvalue())

    def test_a_check_in_alone_is_half_on_unpaid_leave_and_half_days_too(self):
        LeaveAllowance.objects.create(kind='casual', count=0, period='month')
        LeaveAllowance.objects.create(kind='half_day', count=0, period='month')
        a, b, c = self.days[:3]
        # unpaid casual leave: nothing at all is a whole day lost, a check-in alone half a day
        self.leave('casual', a, b)
        self.miss(a)
        Attendance.objects.filter(date=b).update(check_out=None)
        # an unpaid half day lost half; the half they came for is paid for a check-in alone
        self.leave('half_day', c, start_time=datetime.time(13), end_time=datetime.time(17))
        Attendance.objects.filter(date=c).update(check_out=None)
        self.set_salary()
        self.assertEqual(self.slip()['lop_days'], 2)

    def test_leave_policy_and_holidays(self):
        LeaveAllowance.objects.create(kind='casual', count=1, period='month')
        a, b, c = self.days[:3]
        # one day of casual leave is paid, the next is not, and a holiday costs nothing
        self.miss(a, b, c)
        self.leave('casual', a, b)
        Holiday.objects.create(date=c, name='Pongal', source='office')
        self.set_salary()
        slip = self.slip()
        self.assertEqual((slip['working_days'], slip['lop_days']), (len(self.days) - 1, 1))

    def test_half_days_and_permissions(self):
        LeaveAllowance.objects.create(kind='half_day', count=1, period='month')
        LeaveAllowance.objects.create(kind='permission', count=0, period='month')
        a, b, c = self.days[:3]
        noon = {'start_time': datetime.time(13), 'end_time': datetime.time(17)}
        # the first half day is paid and the second loses half a day
        self.leave('half_day', a, **noon)
        self.leave('half_day', b, **noon)
        # two hours of an eight hour day, none of them paid
        self.leave('permission', c, start_time=datetime.time(15), end_time=datetime.time(17))
        self.set_salary()
        self.assertEqual(self.slip()['lop_days'], 0.75)

    def test_days_before_joining_are_not_paid(self):
        StaffMember.objects.filter(pk=self.staff.pk).update(joining_date=self.days[3])
        self.miss(*self.days[:3])
        self.set_salary()
        self.assertEqual(self.slip()['lop_days'], 3)

    def test_a_payslip_keeps_its_salary_until_recalculated(self):
        self.set_salary()
        self.assertEqual(self.slip()['net_pay'], 26000)
        # the figure was wrong, and a day is corrected afterwards
        self.set_salary(gross_salary='27000')
        self.miss(self.days[0])
        self.assertEqual((self.slip()['gross_salary'], self.slip()['lop_days']), (26000, 0))
        slip = self.remade()
        self.assertEqual((slip['gross_salary'], slip['lop_days']), (27000, 1))

    def test_a_raise_does_not_reach_a_month_already_over(self):
        self.set_salary()
        # nobody has looked at last month yet
        self.assertFalse(Payslip.objects.exists())
        self.set_salary(gross_salary='30000', effective_from=timezone.localdate().isoformat())
        self.assertEqual(self.slip()['gross_salary'], 26000)
        # nor does recalculating it
        self.assertEqual(self.remade()['gross_salary'], 26000)

    def test_adding_and_deducting(self):
        self.set_salary(pf_type='basic', pf_number='TN/1')
        res = self.call('patch', f'/payslips/{self.slip()["id"]}',
                        {'addition': '500', 'deduction': '200', 'note': 'Bonus, advance'})
        self.assertEqual((res.status_code, res.json()['data']['net_pay']), (200, 24740))
        # kept when recalculated
        self.assertEqual(self.remade()['net_pay'], 24740)

    def test_what_is_added_counts_towards_tds(self):
        self.set_salary()
        res = self.call('patch', f'/payslips/{self.slip()["id"]}', {'addition': '100000'})
        self.assertEqual((res.json()['data']['tds_amount'], res.json()['data']['net_pay']), (1260, 124740))

    def test_a_month_not_worked_pays_nothing(self):
        self.miss(*self.days)
        self.set_salary(gross_salary='16000', pf_type='basic', pf_number='TN/1', esi=True)
        slip = self.slip()
        self.assertEqual(
            (slip['lop_amount'], slip['pf_amount'], slip['esi_amount'], slip['net_pay']), (16000, 0, 0, 0))

    def test_the_running_month_is_not_saved(self):
        self.set_salary()
        today = timezone.localdate()
        res = self.call('get', f'/payslips?year={today.year}&month={today.month}').json()
        self.assertIsNone(res['data'][0]['id'])
        self.assertFalse(res['meta']['finished'])
        self.assertFalse(Payslip.objects.filter(month=today.month, year=today.year).exists())

    def test_staff_payslips(self):
        StaffMember.objects.filter(pk=self.staff.pk).update(created_at=on(self.year, self.month, 1))
        self.set_salary()
        res = self.call('get', f'/staff/{self.staff.pk}/payslips').json()['data']
        self.assertEqual([(s['year'], s['month']) for s in res], [(self.year, self.month)])
        self.assertEqual(self.call('get', f'/payslips/{res[0]["id"]}').json()['data']['staff']['full_name'],
                         'Priya Raman')

    def test_permissions(self):
        self.set_salary()
        role = Role.objects.create(name='Viewer')
        role.permissions.set(Permission.objects.filter(code='salary.view'))
        viewer = User.objects.create_user('v@example.com', 'V', 'Secret-pass-123', role=role)
        slip_id = self.slip()['id']
        self.act_as(viewer)
        self.assertEqual(self.call('get', '/staff').status_code, 200)
        self.assertEqual(self.call('put', f'/staff/{self.staff.pk}', self.body()).status_code, 403)
        self.assertEqual(self.call('patch', f'/payslips/{slip_id}', {}).status_code, 403)
        self.assertEqual(self.call('post', f'/payslips/{slip_id}/recalculate').status_code, 403)
        # a role with nothing of salary in it
        self.login.role, self.login.is_active = Role.objects.create(name='Developer'), True
        self.login.save()
        self.act_as(self.login)
        for path in ('/staff', '/payslips', f'/payslips/{slip_id}', f'/staff/{self.staff.pk}/payslips'):
            self.assertEqual(self.call('get', path).status_code, 403, path)
        self.assertEqual(SalaryDetail.objects.count(), 1)

    def test_the_sample_data_command(self):
        with self.assertRaises(CommandError):
            call_command('seed_salary_sample', stdout=StringIO())
        with override_settings(DEBUG=True):
            out = StringIO()
            call_command('seed_salary_sample', stdout=out)
            # running it again makes them afresh
            call_command('seed_salary_sample', stdout=StringIO())
            self.assertEqual(StaffMember.objects.count(), 6)
            self.assertEqual(Payslip.objects.count(), 5)
            self.assertTrue(all(name in out.getvalue() for name in ('Sample Anitha', 'Sample Ezhil', 'Net pay')))
            call_command('seed_salary_sample', '--remove', stdout=StringIO())
        # only what it made is gone
        self.assertEqual(list(StaffMember.objects.all()), [self.staff])
        self.assertEqual(Attendance.objects.count(), len(self.days))
        self.assertEqual(User.objects.count(), 2)
        self.assertFalse(Branch.objects.filter(code='SAMPLE').exists())
