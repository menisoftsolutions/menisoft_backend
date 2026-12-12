import datetime

from django.utils import timezone

from attendance.models import Attendance
from leaves.models import LeaveRequest
from tasks.models import Task
from tasks.tests import TaskTestCase

URL = '/api/v1/overview'


class OverviewTests(TaskTestCase):
    """The people of TaskTestCase: Manoj runs Sudar, Toki leads Priya, Arun is in no team of his."""

    def see(self, staff, path=''):
        from accounts.models import User
        from ninja_jwt.tokens import RefreshToken
        token = RefreshToken.for_user(User.objects.get(pk=staff.user_id)).access_token
        return self.client.get(f'{URL}{path}', HTTP_AUTHORIZATION=f'Bearer {token}')

    def data(self, staff):
        res = self.see(staff)
        self.assertEqual(res.status_code, 200, res.content)
        return res.json()['data']

    def test_needs_sign_in(self):
        self.assertEqual(self.client.get(URL).status_code, 401)
        self.assertEqual(self.client.get(f'{URL}/photo').status_code, 401)

    def test_an_employee_sees_their_own_day_and_work_only(self):
        today = timezone.localdate()
        self.add(self.manoj, title='Late one', assignee_id=self.priya.pk, due_date=str(today - datetime.timedelta(days=2)))
        self.add(self.manoj, title='For Arun', assignee_id=self.arun.pk)
        seen = self.data(self.priya)
        self.assertIsNone(seen['day']['today']['check_in'])
        self.assertEqual((seen['day']['designation'], seen['day']['branch']), ('Software Developer', 'Chennai'))
        self.assertEqual([t['title'] for t in seen['work']['tasks']], ['Late one'])
        self.assertEqual((seen['work']['open'], seen['work']['overdue']), (1, 1))
        self.assertEqual((seen['people'], seen['projects'], seen['waiting']), (None, None, {'leaves': 0, 'tickets': 0, 'reviews': 0}))

        Attendance.objects.create(staff=self.priya, date=today, mode='face', check_in=timezone.now())
        self.assertIsNotNone(self.data(self.priya)['day']['today']['check_in'])

    def test_a_lead_sees_their_team(self):
        today = timezone.localdate()
        Attendance.objects.create(staff=self.priya, date=today, mode='face', status='late', check_in=timezone.now())
        Attendance.objects.create(staff=self.arun, date=today, mode='face', check_in=timezone.now())
        self.add(self.manoj, title='Check this', assignee_id=self.priya.pk)
        Task.objects.update(status='review')
        seen = self.data(self.toki)
        self.assertEqual({k: seen['people'][k] for k in ('everyone', 'total', 'came', 'late', 'away')},
                         {'everyone': False, 'total': 1, 'came': 1, 'late': 1, 'away': []})
        last = seen['people']['days'][-1]
        self.assertEqual((last['date'], last['on_time'], last['late']), (str(today), 0, 1))
        self.assertEqual(seen['waiting']['reviews'], 1)
        self.assertEqual([p['key'] for p in seen['projects']['shown']], ['SUD'])

    def test_view_all_sees_everyone_and_who_is_away(self):
        today = timezone.localdate()
        self.give(self.meena, 'attendance.view', 'tasks.view')
        LeaveRequest.objects.create(
            user=self.priya.user, kind='casual', start_date=today, end_date=today, reason='Trip', status='approved')
        seen = self.data(self.meena)
        self.assertEqual((seen['people']['everyone'], seen['people']['total'], seen['people']['on_leave']), (True, 5, 1))
        self.assertEqual((seen['people']['away'][0]['full_name'], seen['people']['away'][0]['on_leave']), ('Priya', True))
        self.assertEqual(seen['projects']['total'], 2)

    def test_leaves_waiting_are_those_they_decide(self):
        today = timezone.localdate()
        for staff in (self.priya, self.arun, self.toki):
            LeaveRequest.objects.create(
                user=staff.user, kind='casual', start_date=today, end_date=today, reason='Trip')
        self.assertEqual(self.data(self.toki)['waiting']['leaves'], 0)
        self.give(self.toki, 'leave_approvals.approve')
        self.assertEqual(self.data(self.toki)['waiting']['leaves'], 1)
        self.give(self.meena, 'leave_approvals.approve', 'leave_approvals.view')
        self.assertEqual(self.data(self.meena)['waiting']['leaves'], 3)
        self.assertEqual(self.data(self.priya)['leave']['pending'], 1)

    def test_an_owner_who_is_no_staff(self):
        from accounts.models import User
        from ninja_jwt.tokens import RefreshToken
        owner = User.objects.create_superuser('owner@example.com', 'Owner', 'Secret-pass-123')
        res = self.client.get(URL, HTTP_AUTHORIZATION=f'Bearer {RefreshToken.for_user(owner).access_token}').json()['data']
        self.assertEqual((res['day'], res['work'], res['leave'], res['people']['total']), (None, None, None, 5))
