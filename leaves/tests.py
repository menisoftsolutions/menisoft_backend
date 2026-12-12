import asyncio
import json
import os
import shutil
import tempfile
from io import StringIO

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from ninja_jwt.tokens import RefreshToken

from accounts.models import Permission, Role, User
from holiday_calendar.models import Holiday
from leaves.models import LeaveRequest
from notifications.models import Notification
from notifications.send import user_group

PRIVATE = tempfile.mkdtemp()
PDF = b'%PDF-1.4 a medical certificate'


def stored_documents():
    return [name for _, _, names in os.walk(os.path.join(PRIVATE, 'leaves')) for name in names]


@override_settings(PRIVATE_MEDIA_ROOT=PRIVATE)
class LeaveTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(PRIVATE, ignore_errors=True)

    def setUp(self):
        shutil.rmtree(PRIVATE, ignore_errors=True)
        async_to_sync(get_channel_layer().flush)()
        call_command('seed_permissions', stdout=StringIO())
        self.owner = User.objects.create_superuser('owner@example.com', 'Owner', 'Secret-pass-123')
        # raises her own and nothing else
        self.priya = self.person('Priya Raman')
        self.arun = self.person('Arun Kumar', 'leave_approvals.view', 'leave_approvals.approve')
        self.meena = self.person('Meena', 'leave_approvals.view')
        self.ravi = self.person('Ravi', 'expenses.view')

    def person(self, name, *codes):
        role = Role.objects.create(name=f'Role {Role.objects.count()}')
        role.permissions.set(Permission.objects.filter(code__in=codes))
        return User.objects.create_user(f'u{User.objects.count()}@example.com', name, 'Secret-pass-123', role=role)

    def auth(self, user):
        return {'HTTP_AUTHORIZATION': f'Bearer {RefreshToken.for_user(user).access_token}'}

    def raise_leave(self, user=None, **fields):
        """A form, as the admin panel sends it: only what the kind needs."""
        body = {'kind': 'casual', 'start_date': '2026-12-14', 'end_date': '2026-12-16',
                'reason': 'Family function', **fields}
        body = {key: value for key, value in body.items() if value is not None}
        return self.client.post('/api/v1/leave-requests', body, **self.auth(user or self.priya))

    def get(self, path, user, **params):
        return self.client.get(f'/api/v1/{path}', params, **self.auth(user))

    def post(self, path, user):
        return self.client.post(f'/api/v1/{path}', **self.auth(user))

    def told(self, user):
        return [(n.title, n.body, n.url) for n in Notification.objects.filter(user=user)]


class LeaveTests(LeaveTestCase):
    def test_each_kind_keeps_what_it_asks_for(self):
        res = self.raise_leave(reason='  Family function  ')
        self.assertEqual(res.status_code, 201)
        data = res.json()['data']
        self.assertEqual(
            (data['kind'], data['start_date'], data['end_date'], data['start_time'], data['reason'], data['status']),
            ('casual', '2026-12-14', '2026-12-16', None, 'Family function', 'pending'))
        self.assertEqual((data['user']['name'], data['decided_by'], data['document_name']), ('Priya Raman', None, ''))

        # a range may be one day
        data = self.raise_leave(kind='sick', start_date='2026-12-10', end_date='2026-12-10').json()['data']
        self.assertEqual((data['start_date'], data['end_date']), ('2026-12-10', '2026-12-10'))
        home = self.raise_leave(kind='work_from_home', start_date='2026-12-17', end_date='2026-12-18')
        self.assertEqual(home.status_code, 201)

        # a day with its hours; an end date sent anyway is not kept
        for kind, day in (('permission', '2026-12-21'), ('half_day', '2026-12-22')):
            data = self.raise_leave(
                kind=kind, start_date=day, end_date='2026-12-28', start_time='10:00', end_time='11:30').json()['data']
            self.assertEqual(
                (data['kind'], data['start_date'], data['end_date'], data['start_time'], data['end_time']),
                (kind, day, day, '10:00', '11:30'))

        # a day, and no hours
        data = self.raise_leave(
            kind='comp_off', start_date='2026-12-23', end_date=None, start_time='10:00', end_time='11:30').json()['data']
        self.assertEqual((data['start_date'], data['end_date'], data['start_time']), ('2026-12-23', '2026-12-23', None))
        self.assertEqual(LeaveRequest.objects.filter(user=self.priya).count(), 6)

    def test_what_is_refused(self):
        cases = [
            ({'end_date': None}, 'Choose the end date.'),
            ({'end_date': '2026-12-13'}, 'The end date cannot be before the start date.'),
            ({'start_date': None}, 'Choose the start date.'),
            ({'kind': 'comp_off', 'start_date': None}, 'Choose the date.'),
            ({'kind': 'permission', 'end_time': '11:00'}, 'Choose the start time.'),
            ({'kind': 'half_day', 'start_time': '09:00'}, 'Choose the end time.'),
            ({'kind': 'permission', 'start_time': '11:00', 'end_time': '11:00'},
             'The end time must be after the start time.'),
        ]
        for fields, message in cases:
            res = self.raise_leave(**fields)
            self.assertEqual((res.status_code, res.json()['message']), (400, message), fields)
        for fields in ({'reason': ' '}, {'reason': None}, {'kind': 'holiday'}, {'start_date': '14-12-2026'}):
            self.assertEqual(self.raise_leave(**fields).status_code, 422, fields)
        self.assertEqual(self.client.post('/api/v1/leave-requests', {'kind': 'casual'}).status_code, 401)
        self.assertFalse(LeaveRequest.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_no_second_request_over_days_already_asked_for(self):
        taken = 'You already have a request for casual leave from 14 Dec 2026 to 16 Dec 2026. It '
        first = self.raise_leave().json()['data']
        for fields in (
            {'kind': 'sick', 'start_date': '2026-12-16', 'end_date': '2026-12-18'},  # one day shared
            {'kind': 'work_from_home', 'start_date': '2026-12-13', 'end_date': '2026-12-20'},  # around it
            {'kind': 'comp_off', 'end_date': None},
            {'kind': 'permission', 'start_date': '2026-12-15', 'start_time': '10:00', 'end_time': '11:00'},
        ):
            res = self.raise_leave(**fields)
            self.assertEqual((res.status_code, res.json()['message']), (400, taken + 'is waiting for approval.'))
        self.assertEqual(LeaveRequest.objects.count(), 1)
        # the day after is free, and so are the same days for someone else
        self.assertEqual(self.raise_leave(start_date='2026-12-17', end_date='2026-12-17').status_code, 201)
        self.assertEqual(self.raise_leave(self.arun).status_code, 201)

        # approved still holds the days; rejected gives them back
        self.post(f"leave-approvals/{first['id']}/approve", self.owner)
        self.assertEqual(self.raise_leave().json()['message'], taken + 'has been approved.')
        day = {'kind': 'sick', 'start_date': '2026-12-28', 'end_date': '2026-12-28'}
        refused = self.raise_leave(**day).json()['data']
        self.post(f"leave-approvals/{refused['id']}/reject", self.owner)
        self.assertEqual(self.raise_leave(**day).status_code, 201)

    def test_hours_clash_only_where_they_cross(self):
        def ask(start, end, kind='permission', day='2026-12-21'):
            return self.raise_leave(kind=kind, start_date=day, end_date=None, start_time=start, end_time=end)

        self.assertEqual(ask('10:00', '11:00').status_code, 201)
        message = ('You already have a request for permission on 21 Dec 2026, 10:00 AM to 11:00 AM. '
                   'It is waiting for approval.')
        for hours in (('10:00', '11:00'), ('10:30', '12:00'), ('09:00', '10:01'), ('10:15', '10:45')):
            res = ask(*hours, kind='half_day')
            self.assertEqual((res.status_code, res.json()['message']), (400, message), hours)
        # ending as it starts, starting as it ends, or another day
        for hours in (('09:00', '10:00'), ('11:00', '12:00')):
            self.assertEqual(ask(*hours).status_code, 201, hours)
        self.assertEqual(ask('10:00', '11:00', day='2026-12-22').status_code, 201)
        # nor can the whole day be asked for over hours already asked for
        self.assertEqual(self.raise_leave(start_date='2026-12-20', end_date='2026-12-22').status_code, 400)

    def test_the_form_can_ask_before_it_sends(self):
        self.raise_leave()

        def check(user=None, **days):
            res = self.get('leave-requests/check', user or self.priya, **days)
            return res.status_code, res.json()['message']

        taken = check(kind='sick', start_date='2026-12-15', end_date='2026-12-15')
        self.assertEqual(taken[0], 400)
        self.assertIn('You already have a request for casual leave', taken[1])
        self.assertEqual(
            check(kind='sick', start_date='2026-12-18', end_date='2026-12-17'),
            (400, 'The end date cannot be before the start date.'))
        self.assertEqual(
            check(kind='sick', start_date='2026-12-18', end_date='2026-12-18'), (200, 'These days are free.'))
        self.assertEqual(check(self.arun, kind='comp_off', start_date='2026-12-15')[0], 200)
        self.assertEqual(self.client.get('/api/v1/leave-requests/check', {'kind': 'sick'}).status_code, 401)
        self.assertEqual(LeaveRequest.objects.count(), 1)

    def test_the_document(self):
        res = self.raise_leave(kind='sick', document=SimpleUploadedFile('certificate.pdf', PDF))
        self.assertEqual(res.status_code, 201)
        data = res.json()['data']
        self.assertEqual((data['document_name'], data['document_type']), ('certificate.pdf', 'application/pdf'))
        self.assertEqual(len(stored_documents()), 1)

        # theirs, and those who approve
        res = self.get(f"leave-requests/{data['id']}/document", self.priya)
        self.assertEqual((res.status_code, b''.join(res.streaming_content)), (200, PDF))
        self.assertEqual(res['Cache-Control'], 'private, no-store')
        self.assertEqual(self.get(f"leave-approvals/{data['id']}/document", self.meena).status_code, 200)
        # nobody else's
        self.assertEqual(self.get(f"leave-requests/{data['id']}/document", self.ravi).status_code, 404)
        self.assertEqual(self.get(f"leave-approvals/{data['id']}/document", self.ravi).status_code, 403)
        # none
        plain = self.raise_leave(start_date='2026-12-21', end_date='2026-12-21').json()['data']
        res = self.get(f"leave-requests/{plain['id']}/document", self.priya)
        self.assertEqual((res.status_code, res.json()['message']), (404, 'This request has no document.'))

        # not a document: nothing is kept
        res = self.raise_leave(document=SimpleUploadedFile('notes.txt', b'just text'))
        self.assertEqual((res.status_code, res.json()['message']), (400, 'Choose a PDF, JPG, PNG or WebP file.'))
        self.assertEqual((LeaveRequest.objects.count(), len(stored_documents())), (2, 1))

        # the document goes with the request
        with self.captureOnCommitCallbacks(execute=True):
            LeaveRequest.objects.get(pk=data['id']).delete()
        self.assertEqual(stored_documents(), [])

    def test_the_lists(self):
        first = self.raise_leave().json()['data']
        self.raise_leave(kind='comp_off', start_date='2026-12-18', end_date=None)
        self.raise_leave(self.arun, kind='work_from_home', reason='Plumber visiting')

        # their own only
        mine = self.get('leave-requests', self.priya, page=1).json()
        self.assertEqual([r['kind'] for r in mine['data']], ['comp_off', 'casual'])
        self.assertEqual((mine['meta']['all_count'], mine['meta']['pending_count']), (2, 2))
        self.assertEqual(self.get('leave-requests', self.ravi).json()['data'], [])

        # everyone's, for those who can see the approvals page
        for user in (self.priya, self.ravi):
            self.assertEqual(self.get('leave-approvals', user).status_code, 403)
        everyone = self.get('leave-approvals', self.meena, page=1).json()
        self.assertEqual(everyone['meta']['total'], 3)
        self.assertEqual(self.get('leave-approvals', self.meena, search='priya').json()['meta']['total'], 2)
        self.assertEqual(self.get('leave-approvals', self.meena, search='plumber').json()['meta']['total'], 1)
        self.assertEqual(self.get('leave-approvals', self.meena, kind='comp_off').json()['meta']['total'], 1)
        self.assertEqual(self.get('leave-approvals', self.meena, kind='holiday').status_code, 422)

        # the ones still waiting come first; the counts ignore the filters
        self.post(f"leave-approvals/{first['id']}/approve", self.arun)
        listed = self.get('leave-approvals', self.meena, page=1).json()
        self.assertEqual([r['status'] for r in listed['data']], ['pending', 'pending', 'approved'])
        listed = self.get('leave-approvals', self.meena, status='approved').json()
        self.assertEqual([r['id'] for r in listed['data']], [first['id']])
        self.assertEqual(
            (listed['meta']['total'], listed['meta']['all_count'], listed['meta']['pending_count'],
             listed['meta']['approved_count'], listed['meta']['rejected_count']),
            (1, 3, 2, 1, 0))

    def test_approving_and_rejecting(self):
        one = self.raise_leave().json()['data']
        two = self.raise_leave(kind='sick', start_date='2026-12-21', end_date='2026-12-21').json()['data']

        # seeing is not deciding
        self.assertEqual(self.post(f"leave-approvals/{one['id']}/approve", self.meena).status_code, 403)
        self.assertEqual(self.post(f"leave-approvals/{one['id']}/approve", self.priya).status_code, 403)

        res = self.post(f"leave-approvals/{one['id']}/approve", self.arun)
        self.assertEqual((res.status_code, res.json()['message']), (200, 'Leave request approved.'))
        data = res.json()['data']
        self.assertEqual((data['status'], data['decided_by']['name']), ('approved', 'Arun Kumar'))
        self.assertIsNotNone(data['decided_at'])

        res = self.post(f"leave-approvals/{two['id']}/reject", self.owner)
        self.assertEqual((res.status_code, res.json()['data']['status']), (200, 'rejected'))

        # decided once
        for path in (f"{one['id']}/reject", f"{one['id']}/approve"):
            res = self.post(f'leave-approvals/{path}', self.owner)
            self.assertEqual((res.status_code, res.json()['message']), (400, 'This request has already been approved.'))
        self.assertEqual(LeaveRequest.objects.get(pk=one['id']).decided_by, self.arun)
        self.assertEqual(self.post('leave-approvals/999/approve', self.arun).status_code, 404)

    def test_who_hears_about_it(self):
        gone = self.person('Left', 'leave_approvals.view')
        gone.is_active = False
        gone.save()

        leave = self.raise_leave().json()['data']
        raised = ('New leave request', 'Priya Raman requested casual leave from 14 Dec 2026 to 16 Dec 2026.',
                  '/leave-approvals')
        # those who decide it, and only them: seeing the page is not enough
        for user in (self.owner, self.arun):
            self.assertEqual(self.told(user), [raised])
        for user in (self.priya, self.ravi, self.meena, gone):
            self.assertEqual(self.told(user), [])

        self.raise_leave(
            kind='permission', start_date='2026-12-18', end_date=None, start_time='16:00', end_time='17:30')
        self.assertEqual(
            Notification.objects.filter(user=self.arun).first().body,
            'Priya Raman requested permission on 18 Dec 2026, 4:00 PM to 5:30 PM.')

        # the decision, for the one who asked
        self.post(f"leave-approvals/{leave['id']}/approve", self.arun)
        self.assertEqual(self.told(self.priya), [(
            'Leave request approved',
            'Your request for casual leave from 14 Dec 2026 to 16 Dec 2026 was approved by Arun Kumar.',
            '/leave-requests')])
        self.assertEqual(Notification.objects.filter(kind='leave_approved').count(), 1)

        # their own: an approver is not told about it, nor about deciding it
        before = self.told(self.arun)
        own = self.raise_leave(self.arun, kind='comp_off', end_date=None).json()['data']
        self.assertEqual(self.told(self.arun), before)
        self.assertEqual(self.told(self.owner)[0][1], 'Arun Kumar requested a comp-off on 14 Dec 2026.')
        self.post(f"leave-approvals/{own['id']}/reject", self.arun)
        self.assertEqual(self.told(self.arun), before)

    def test_the_bell_hears_it_at_once(self):
        layer = get_channel_layer()
        arun = async_to_sync(layer.new_channel)()
        ravi = async_to_sync(layer.new_channel)()
        async_to_sync(layer.group_add)(user_group(self.arun.pk), arun)
        async_to_sync(layer.group_add)(user_group(self.ravi.pk), ravi)

        # sent once the request is saved, not before
        with self.captureOnCommitCallbacks() as callbacks:
            self.raise_leave()
        self.assertEqual(len(callbacks), 1)
        callbacks[0]()

        message = async_to_sync(layer.receive)(arun)
        note = Notification.objects.get(user=self.arun)
        self.assertEqual(message['type'], 'notification.new')
        self.assertEqual(
            {key: message['notification'][key] for key in ('id', 'kind', 'title', 'url', 'is_read')},
            {'id': note.pk, 'kind': 'leave_raised', 'title': 'New leave request', 'url': '/leave-approvals',
             'is_read': False})
        # not for someone who cannot open Leave approvals
        with self.assertRaises(asyncio.TimeoutError):
            async_to_sync(asyncio.wait_for)(layer.receive(ravi), 0.2)

        # a refused request tells nobody
        with self.captureOnCommitCallbacks() as callbacks:
            self.raise_leave(end_date=None)
        self.assertEqual(callbacks, [])

    def policy(self, user=None, **kinds):
        """Saves these paid numbers, each as (count, period)."""
        body = [{'kind': kind, 'count': count, 'period': period} for kind, (count, period) in kinds.items()]
        return self.client.put(
            '/api/v1/leave-policy', json.dumps(body), content_type='application/json',
            **self.auth(user or self.owner))

    def unpaid(self):
        """What is unpaid of Priya's requests as her page lists them, the first raised first."""
        rows = self.get('leave-requests', self.priya).json()['data']
        return [row['unpaid'] for row in sorted(rows, key=lambda row: row['id'])]

    def test_the_policy_page(self):
        admin = self.person('Admin', 'leave_policy.view', 'leave_policy.edit')
        viewer = self.person('Viewer', 'leave_policy.view')

        def saved(res):
            return {row['kind']: (row['count'], row['period']) for row in res.json()['data']}

        self.assertEqual(saved(self.get('leave-policy', viewer)), {
            'casual': (None, 'year'), 'sick': (None, 'year'),
            'permission': (None, 'month'), 'half_day': (None, 'month')})
        self.assertEqual(self.get('leave-policy', self.priya).status_code, 403)
        self.assertEqual(self.policy(viewer, casual=(2, 'year')).status_code, 403)

        res = self.policy(admin, casual=(12, 'year'), permission=(0, 'month'))
        self.assertEqual((res.status_code, saved(res)['casual'], saved(res)['permission']),
                         (200, (12, 'year'), (0, 'month')))
        # blank takes the limit off, and leaves the others
        res = self.policy(admin, casual=(None, 'year'))
        self.assertEqual((saved(res)['casual'], saved(res)['permission']), ((None, 'year'), (0, 'month')))

        for wrong in ({'comp_off': (1, 'year')}, {'casual': (-1, 'year')}, {'casual': (1, 'week')}):
            self.assertEqual(self.policy(admin, **wrong).status_code, 422, wrong)

    def test_past_the_paid_number_is_unpaid(self):
        # Monday to Wednesday, and nothing is set
        self.raise_leave()
        self.assertEqual(self.unpaid(), [0])
        self.policy(casual=(2, 'year'))
        self.assertEqual(self.unpaid(), [1])

        # Thursday to Monday over Christmas: the holiday and the Sunday are not counted
        Holiday.objects.create(date='2026-12-25', name='Christmas')
        self.policy(casual=(5, 'year'))
        self.raise_leave(start_date='2026-12-24', end_date='2026-12-28')
        self.assertEqual(self.unpaid(), [0, 1])

        # a rejected request frees what it held
        first = LeaveRequest.objects.order_by('id').first()
        self.post(f'leave-approvals/{first.pk}/reject', self.owner)
        self.assertEqual(self.unpaid(), [0, 0])

    def test_a_monthly_number_starts_again_each_month(self):
        self.policy(permission=(1, 'month'), sick=(1, 'month'))

        def permission(day):
            return self.raise_leave(
                kind='permission', start_date=day, end_date=None, start_time='10:00',
                end_time='11:00').json()['data']

        self.assertEqual(permission('2026-12-14')['unpaid'], 0)
        second = permission('2026-12-15')
        self.assertEqual(second['unpaid'], 1)
        self.assertEqual(permission('2027-01-05')['unpaid'], 0)
        # a day of leave in each of two months
        self.raise_leave(kind='sick', start_date='2026-11-30', end_date='2026-12-01')
        self.assertEqual(self.unpaid(), [0, 1, 0, 0])

        # the approver sees it, before and after deciding
        rows = self.get('leave-approvals', self.arun).json()['data']
        self.assertEqual([row['unpaid'] for row in rows if row['id'] == second['id']], [1])
        res = self.post(f"leave-approvals/{second['id']}/approve", self.arun)
        self.assertEqual(res.json()['data']['unpaid'], 1)


class OneApprovalTests(LeaveTestCase):
    """Their team lead, or anyone who approves leave, decides; one decision settles it."""

    def setUp(self):
        super().setUp()
        import datetime
        from branches.models import Branch
        from staff.models import StaffMember
        from staff_setup.models import JobTitle, WorkType
        from teams.models import Team

        branch = Branch.objects.create(name='Chennai', code='CHN')
        title, work = JobTitle.objects.get(name='Software Developer'), WorkType.objects.get(name='Full Time')

        def staff(user, n):
            return StaffMember.objects.create(
                user=user, full_name=user.name, employee_id=f'MENI-9{n}', job_title=title, branch=branch,
                work_type=work, phone=f'900000090{n}', joining_date=datetime.date(2026, 1, 1))

        self.lead = self.person('Toki', 'leave_approvals.approve')
        # saving a staff member syncs the login's name, phone and active flag to the record
        priya, toki = staff(self.priya, 1), staff(self.lead, 2)
        self.priya.refresh_from_db()
        self.lead.refresh_from_db()
        team = Team.objects.create(name='Design', lead=toki)
        team.members.set([priya, toki])

    def test_the_team_lead_alone_can_settle_it(self):
        leave = self.raise_leave().json()['data']
        # everyone who may decide hears of it
        self.assertEqual(len(self.told(self.lead)), 1)
        self.assertEqual(len(self.told(self.arun)), 1)
        listed = self.client.get('/api/v1/leave-approvals', **self.auth(self.lead)).json()['data']
        self.assertEqual([(l['id'], l['can_decide']) for l in listed], [(leave['id'], True)])
        res = self.post(f"leave-approvals/{leave['id']}/approve", self.lead)
        self.assertEqual(res.json()['data']['status'], 'approved')
        self.assertEqual(self.post(f"leave-approvals/{leave['id']}/reject", self.arun).status_code, 400)

    def test_an_approver_can_settle_it_without_the_lead(self):
        leave = self.raise_leave().json()['data']
        self.assertEqual(self.post(f"leave-approvals/{leave['id']}/approve", self.arun).json()['data']['status'], 'approved')

    def test_the_lead_can_reject(self):
        leave = self.raise_leave().json()['data']
        res = self.post(f"leave-approvals/{leave['id']}/reject", self.lead)
        self.assertEqual(res.json()['data']['status'], 'rejected')

    def test_a_leads_own_request_goes_to_those_above(self):
        leave = self.raise_leave(self.lead).json()['data']
        # nobody decides their own; an approver does
        self.assertEqual(self.post(f"leave-approvals/{leave['id']}/approve", self.lead).status_code, 404)
        self.assertEqual(self.post(f"leave-approvals/{leave['id']}/approve", self.arun).json()['data']['status'], 'approved')

    def test_a_lead_sees_only_their_team(self):
        other = self.raise_leave(self.ravi).json()['data']
        listed = [l['id'] for l in self.client.get('/api/v1/leave-approvals', **self.auth(self.lead)).json()['data']]
        self.assertNotIn(other['id'], listed)
        self.assertEqual(self.post(f"leave-approvals/{other['id']}/approve", self.lead).status_code, 404)

    def test_approving_without_view_all_reaches_only_their_team(self):
        self.raise_leave(self.ravi)
        self.assertEqual(self.told(self.lead), [])
        leave = self.raise_leave().json()['data']
        self.assertEqual(len(self.told(self.lead)), 1)
        self.assertEqual(self.post(f"leave-approvals/{leave['id']}/approve", self.lead).status_code, 200)

    def test_leading_without_the_permission_only_shows_the_requests(self):
        for codes in ([], ['leave_approvals.view']):
            self.lead.role.permissions.set(Permission.objects.filter(code__in=codes))
            leave = self.raise_leave().json()['data']
            self.assertEqual(self.told(self.lead), [])
            listed = self.get('leave-approvals', self.lead).json()['data']
            self.assertEqual([(l['id'], l['can_decide']) for l in listed], [(leave['id'], False)])
            for verb in ('approve', 'reject'):
                self.assertEqual(self.post(f"leave-approvals/{leave['id']}/{verb}", self.lead).status_code, 403)
            LeaveRequest.objects.all().delete()

    def test_a_lead_who_is_a_member_elsewhere_asks_that_teams_lead(self):
        from teams.models import Team
        self.priya.role.permissions.set(Permission.objects.filter(code='leave_approvals.approve'))
        Team.objects.create(name='Media', lead=self.priya.staff_member).members.set([self.priya.staff_member])
        leave = self.raise_leave().json()['data']
        # not herself, though she leads a team and may approve
        self.assertEqual(self.told(self.priya), [])
        self.assertEqual(self.post(f"leave-approvals/{leave['id']}/approve", self.priya).status_code, 404)
        self.assertEqual(len(self.told(self.lead)), 1)
        self.assertEqual(self.post(f"leave-approvals/{leave['id']}/approve", self.lead).status_code, 200)

    def test_me_says_who_leads(self):
        me = self.client.get('/api/v1/auth/me', **self.auth(self.lead)).json()['data']
        self.assertTrue(me['leads_team'])
        self.assertFalse(self.client.get('/api/v1/auth/me', **self.auth(self.priya)).json()['data']['leads_team'])

    def test_someone_in_two_of_the_leads_teams_counts_once(self):
        from teams.models import Team
        second = Team.objects.create(name='Content', lead=self.lead.staff_member)
        second.members.set([self.priya.staff_member, self.lead.staff_member])
        self.raise_leave()
        res = self.client.get('/api/v1/leave-approvals', **self.auth(self.lead)).json()
        self.assertEqual((len(res['data']), res['meta']['pending_count'], res['meta']['all_count']), (1, 1, 1))
