import datetime
import os
import shutil
import tempfile
from io import BytesIO, StringIO
from unittest.mock import patch

from django.core.cache import cache
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from ninja_jwt.tokens import RefreshToken
from PIL import Image

from accounts.models import Permission, Role, User
from attendance import faces
from attendance.faces import ManyFaces, NoFace, NoModels
from attendance.models import Attendance
from attendance.rules import with_day_status
from branches.geocoding import LookupFailed
from branches.models import Branch
from holiday_calendar.models import Holiday
from leaves.models import LeaveRequest
from staff.models import StaffMember
from staff_setup.models import JobTitle, WorkType

HERE = {'latitude': 11.3410, 'longitude': 77.7172}
NEAR = {'latitude': 11.3419, 'longitude': 77.7172}  # 100 m north
FAR = {'latitude': 11.3600, 'longitude': 77.7172}  # 2.1 km north
NOWHERE = {}
PRIYA = [0.6, 0.8]
SOMEONE_ELSE = [0.8, -0.6]
PRIVATE = tempfile.mkdtemp()


def picture(kind='JPEG'):
    out = BytesIO()
    Image.new('RGB', (1280, 720), 'gray').save(out, kind)
    return out.getvalue()


def check_photos():
    return [name for _, _, names in os.walk(os.path.join(PRIVATE, 'attendance')) for name in names]


@override_settings(PRIVATE_MEDIA_ROOT=PRIVATE)
class AttendanceTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(PRIVATE, ignore_errors=True)

    def setUp(self):
        shutil.rmtree(PRIVATE, ignore_errors=True)
        cache.clear()
        call_command('seed_permissions', stdout=StringIO())
        self.owner = User.objects.create_superuser('owner@example.com', 'Owner', 'Secret-pass-123')
        self.erode = Branch.objects.create(name='Erode', code='ERD', **HERE)
        self.full = WorkType.objects.create(name='Regular')
        self.staff = self.make_staff('Priya', 1)
        # the camera sees Priya, and the street has a name
        self.seen = patch('attendance.views.face_of', return_value=PRIYA)
        self.seen.start()
        self.addCleanup(self.seen.stop)
        street = patch('attendance.views.find_address', return_value='Brough Road, Erode')
        self.find_address = street.start()
        self.addCleanup(street.stop)

    def make_staff(self, name, n, *codes):
        role = Role.objects.create(name=f'Role {n}')
        role.permissions.set(Permission.objects.filter(code__in=codes))
        user = User.objects.create_user(f's{n}@example.com', name, 'Secret-pass-123', role=role)
        title, _ = JobTitle.objects.get_or_create(name='Tutor')
        return StaffMember.objects.create(
            user=user, full_name=name, employee_id=f'S-{n}', job_title=title, branch=self.erode,
            work_type=self.full, phone=f'987654321{n}', joining_date='2026-01-01',
            photo=ContentFile(b'photo', name='p.webp'), face=PRIYA if n == 1 else SOMEONE_ELSE)

    def call(self, method, path='', user=None, **body):
        token = RefreshToken.for_user(user or self.owner).access_token
        return getattr(self.client, method)(
            f'/api/v1/attendance{path}', data=body, content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {token}')

    def by_face(self, where=HERE, phone='9876543211', **extra):
        photo = SimpleUploadedFile('camera.jpg', picture(), 'image/jpeg')
        return self.client.post(
            '/api/v1/attendance/face', {'phone': phone, 'photo': photo, **where, **extra})

    def look_up(self, phone='9876543211', where=NOWHERE):
        return self.client.post(
            '/api/v1/attendance/lookup', {'phone': phone, **where}, content_type='application/json')

    def new_otp(self, staff=None, user=None):
        return self.call('post', f'/otp/{(staff or self.staff).pk}', user)

    def get_otp(self, staff=None, user=None):
        return self.call('get', f'/otp/{(staff or self.staff).pk}', user)

    def test_outside_their_branches_takes_the_office_otp(self):
        away = ('You are 2.1 km from Erode, outside its 150 m radius. '
                'Contact the admin and get an OTP to check in.')
        res = self.by_face(FAR)
        self.assertEqual((res.status_code, res.json()['message']), (403, away))
        self.assertEqual(self.look_up(where=FAR).json()['data']['outside'], away)
        self.assertIsNone(self.look_up(where=HERE).json()['data']['outside'])
        self.assertIsNone(self.get_otp().json()['data'])

        with patch('attendance.rules.secrets.randbelow', return_value=4211):
            made = self.new_otp()
        self.assertEqual((made.status_code, made.json()['data']), (201, {'code': '004211', 'expires_in': 300}))
        self.assertEqual(self.get_otp().json()['data']['code'], '004211')
        res = self.by_face(FAR, otp='004212')
        self.assertEqual(
            (res.status_code, res.json()['message']),
            (403, 'That OTP is wrong or has expired. Contact the admin for a new one.'))
        self.assertFalse(Attendance.objects.exists())

        data = self.by_face(FAR, otp='004211').json()['data']
        self.assertEqual((data['state'], data['branch']), ('in', None))
        record = Attendance.objects.get()
        self.assertEqual((record.branch, record.in_latitude), (None, FAR['latitude']))
        # used up: checking out takes another
        self.assertIsNone(self.get_otp().json()['data'])
        self.assertEqual(self.by_face(FAR, otp='004211').status_code, 403)
        self.assertIn('to check out', self.by_face(FAR).json()['message'])
        code = self.new_otp().json()['data']['code']
        self.assertEqual(self.by_face(FAR, otp=code).json()['data']['state'], 'out')
        # done for the day: nothing to prove
        self.assertEqual(self.by_face(FAR).json()['data']['state'], 'done')

    def test_an_otp_lasts_five_minutes_and_a_new_one_ends_it(self):
        with patch('attendance.rules.secrets.randbelow', side_effect=[111111, 222222, 333333]):
            self.new_otp()
            self.new_otp()
            arun = self.make_staff('Arun', 2)
            self.new_otp(arun)
        self.assertEqual(self.get_otp().json()['data']['code'], '222222')
        # the one before is over, and another person's is no use
        for code in ('111111', '333333'):
            self.assertEqual(self.by_face(FAR, otp=code).status_code, 403)
        with patch('django.utils.timezone.now', return_value=timezone.now() + datetime.timedelta(minutes=5)):
            self.assertIsNone(self.get_otp().json()['data'])
            self.assertEqual(self.by_face(FAR, otp='222222').status_code, 403)
        self.assertEqual(self.by_face(FAR, otp='222222').json()['data']['state'], 'in')

    def test_who_may_make_an_otp(self):
        viewer = self.make_staff('Viewer', 2, 'attendance.view')
        editor = self.make_staff('Editor', 3, 'attendance.view', 'attendance.otp')
        self.assertEqual(self.new_otp(user=viewer.user).status_code, 403)
        self.assertEqual(self.get_otp(user=viewer.user).status_code, 403)
        self.assertEqual(self.client.post(f'/api/v1/attendance/otp/{self.staff.pk}').status_code, 401)
        self.assertEqual(self.new_otp(user=editor.user).status_code, 201)
        # nobody makes their own
        self.assertEqual(self.new_otp(editor, user=editor.user).status_code, 403)
        StaffMember.objects.filter(pk=self.staff.pk).update(is_active=False)
        self.assertEqual(self.new_otp().status_code, 404)

    def test_checks_in_then_out(self):
        self.assertIn('not registered', self.by_face(phone='9000000000').json()['message'])
        self.assertIn('2.1 km from Erode', self.by_face(FAR).json()['message'])
        self.assertFalse(Attendance.objects.exists())

        data = self.by_face(phone='+91 98765 43211').json()['data']
        self.assertEqual(
            (data['state'], data['name'], data['job_title'], data['branch'], data['address']),
            ('in', 'Priya', 'Tutor', 'Erode', 'Brough Road, Erode'))
        self.assertIsNone(data['late_minutes'])
        record = Attendance.objects.get()
        self.assertEqual((record.status, record.mode), ('present', 'face'))
        self.assertEqual((record.in_latitude, record.in_address), (HERE['latitude'], 'Brough Road, Erode'))
        # closed again: Windows cannot remove an open file, which then trips later tests
        with record.in_photo.open('rb') as saved, Image.open(saved) as image:
            # kept smaller
            self.assertEqual((image.format, image.size), ('WEBP', (640, 360)))

        # a second visit checks out, however soon it comes, at the branch
        self.assertEqual(self.by_face(FAR).status_code, 403)
        self.assertEqual(self.by_face(NEAR).json()['data']['state'], 'out')
        self.assertEqual(self.by_face().json()['data']['state'], 'done')
        record = Attendance.objects.get()
        self.assertEqual((record.out_latitude, bool(record.out_photo)), (NEAR['latitude'], True))
        self.assertEqual(len(check_photos()), 2)

    def test_the_face_must_match(self):
        with patch('attendance.views.face_of', return_value=SOMEONE_ELSE):
            self.assertIn('does not match', self.by_face().json()['message'])
        for problem, message in ((NoFace(), 'no faces detected'), (ManyFaces(2), '2 faces detected')):
            with patch('attendance.views.face_of', side_effect=problem):
                res = self.by_face()
            self.assertEqual(res.status_code, 400)
            self.assertIn(message, res.json()['message'])
        with patch('attendance.views.face_of', side_effect=NoModels('offline')), self.assertLogs('attendance.views'):
            self.assertEqual(self.by_face().status_code, 503)
        self.assertFalse(Attendance.objects.exists())

    def test_needs_a_photo_on_file(self):
        StaffMember.objects.update(photo='', face=None)
        self.assertIn('no clear photo of you', self.by_face().json()['message'])

    def test_finds_the_face_of_an_older_photo(self):
        StaffMember.objects.update(face=None)
        self.assertEqual(self.by_face().json()['data']['state'], 'in')
        self.assertEqual(StaffMember.objects.get().face, PRIYA)

    def test_only_pictures(self):
        res = self.client.post('/api/v1/attendance/face', {
            'phone': '9876543211', 'photo': SimpleUploadedFile('a.pdf', b'%PDF-1.4'), **HERE})
        self.assertEqual(res.status_code, 400)

    def test_other_branches(self):
        self.assertEqual(self.by_face(NEAR).json()['data']['branch'], 'Erode')
        Attendance.objects.all().delete()
        salem = Branch.objects.create(name='Salem', code='S', **FAR)
        self.assertEqual(self.by_face(FAR).status_code, 403)
        self.staff.extra_branches.add(salem)
        self.assertEqual(self.by_face(FAR).json()['data']['branch'], 'Salem')

    def test_online_branch_is_anywhere(self):
        self.assertIn('Turn on location', self.by_face(NOWHERE).json()['message'])
        online = Branch.objects.create(name='Online', code='ON', is_online=True)
        self.staff.extra_branches.add(online)
        self.assertEqual(self.by_face(NOWHERE).json()['data']['branch'], 'Online')
        # at a branch of theirs, that one counts
        Attendance.objects.all().delete()
        self.assertEqual(self.by_face(HERE).json()['data']['branch'], 'Erode')
        Attendance.objects.all().delete()
        self.assertEqual(self.by_face(FAR).json()['data']['branch'], 'Online')
        self.assertEqual(Attendance.objects.get().in_address, 'Brough Road, Erode')

    def test_working_from_home_is_anywhere(self):
        today = timezone.localdate()
        day = datetime.timedelta(days=1)

        def ask(start, end=None, status='approved', kind='work_from_home', staff=None):
            LeaveRequest.objects.create(
                user=(staff or self.staff).user, kind=kind, start_date=start, end_date=end or start,
                reason='Working from home', status=status)

        # only an approved one of theirs, for today
        ask(today, status='pending')
        ask(today, status='rejected')
        ask(today - 3 * day, today - day)
        ask(today + day, today + 3 * day)
        ask(today, kind='casual')
        ask(today, staff=self.make_staff('Arun', 2))
        self.assertIn('2.1 km from Erode', self.by_face(FAR).json()['message'])
        self.assertIn('Turn on location', self.by_face(NOWHERE).json()['message'])

        ask(today - day, today + day)
        data = self.by_face(FAR).json()['data']
        self.assertEqual((data['state'], data['branch'], data['address']), ('in', None, 'Brough Road, Erode'))
        record = Attendance.objects.get()
        self.assertEqual((record.status, record.branch, record.in_latitude), ('present', None, FAR['latitude']))
        # and out, even with the location off
        data = self.by_face(NOWHERE).json()['data']
        self.assertEqual((data['state'], data['branch'], data['address']), ('out', None, ''))

        # at their branch, that one counts
        Attendance.objects.all().delete()
        self.assertEqual(self.by_face(HERE).json()['data']['branch'], 'Erode')
        # no login, no requests of theirs
        Attendance.objects.all().delete()
        StaffMember.objects.filter(pk=self.staff.pk).update(user=None)
        self.assertIn('2.1 km from Erode', self.by_face(FAR).json()['message'])

    def test_branch_without_a_location(self):
        Branch.objects.update(latitude=None, longitude=None)
        self.assertIn('no check-in location', self.by_face().json()['message'])

    def test_address_is_looked_up_once_and_may_be_missing(self):
        self.by_face()
        self.by_face()
        self.assertEqual(self.find_address.call_count, 1)

        Attendance.objects.all().delete()
        cache.clear()
        self.find_address.side_effect = LookupFailed
        self.assertEqual(self.by_face().json()['data']['address'], '')

    def test_the_page_shows_the_address_a_check_in_keeps(self):
        res = self.client.get('/api/v1/attendance/address', HERE)
        self.assertEqual(res.json()['data']['address'], 'Brough Road, Erode')
        self.assertEqual(self.by_face().json()['data']['address'], 'Brough Road, Erode')
        self.assertEqual(self.find_address.call_count, 1)

        cache.clear()
        self.find_address.side_effect = LookupFailed
        self.assertEqual(self.client.get('/api/v1/attendance/address', HERE).json()['data']['address'], '')
        self.assertEqual(self.client.get('/api/v1/attendance/address', {'latitude': 95}).status_code, 422)

    def test_address_lookups_leave_the_face_checks_alone(self):
        for _ in range(25):
            self.client.get('/api/v1/attendance/address', HERE)
        self.assertEqual(self.by_face().status_code, 200)

    def test_admin_opens_a_record_with_photos(self):
        self.by_face()
        self.client.force_login(self.owner)
        url = reverse('admin:attendance_attendance_change', args=[Attendance.objects.get().pk])
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_the_day_is_indian(self):
        # 2 am on the 8th in Erode is still the 7th in UTC
        moment = datetime.datetime(2026, 12, 7, 20, 30, tzinfo=datetime.timezone.utc)
        with patch('django.utils.timezone.now', return_value=moment):
            self.by_face()
        self.assertEqual(Attendance.objects.get().date, datetime.date(2026, 12, 8))

    def test_late_and_early(self):
        # Tuesday the 8th, in Indian time
        self.staff.hours = [{'day': 1, 'start': '09:00', 'end': '17:00'}]
        self.staff.save()

        def at(hour, minute):
            moment = datetime.datetime(2026, 12, 8, hour, minute, 30)
            return patch('django.utils.timezone.now', return_value=timezone.make_aware(moment))

        with at(9, 12):
            data = self.by_face().json()['data']
        self.assertEqual((data['shift_start'], data['late_minutes'], data['early_minutes']), ('09:00', 12, None))
        self.assertEqual(Attendance.objects.get().status, 'late')
        # leaving early is refused, before the picture and with it
        with at(16, 30):
            # leaving early is refused before anything about where they are
            for res in (self.look_up(), self.by_face(), self.by_face(FAR)):
                self.assertEqual(
                    (res.status_code, res.json()['message']),
                    (400, 'Early check-out is not allowed. Please contact the admin.'))
        self.assertIsNone(Attendance.objects.get().check_out)
        with at(17, 0):
            data = self.by_face().json()['data']
        self.assertEqual((data['state'], data['early_minutes']), ('out', 0))
        # checking out leaves them late
        self.assertEqual(Attendance.objects.get().status, 'late')

        Attendance.objects.all().delete()
        with at(8, 55):
            self.assertEqual(self.by_face().json()['data']['late_minutes'], 0)
        with at(17, 5):
            self.assertEqual(self.by_face().json()['data']['state'], 'out')
        self.assertEqual(Attendance.objects.get().status, 'present')

        # the minute their hours start is still on time
        Attendance.objects.all().delete()
        with at(9, 0):
            self.by_face()
        self.assertEqual(Attendance.objects.get().status, 'present')

    def test_grace_time(self):
        # Tuesday the 8th, in Indian time
        self.staff.hours = [{'day': 1, 'start': '09:00', 'end': '17:00'}]
        self.staff.save()
        self.erode.grace_minutes = 15
        self.erode.save()

        def came(hour, minute, where=HERE):
            Attendance.objects.all().delete()
            moment = timezone.make_aware(datetime.datetime(2026, 12, 8, hour, minute, 30))
            with patch('django.utils.timezone.now', return_value=moment):
                data = self.by_face(where).json()['data']
            return Attendance.objects.get().status, data['late_minutes']

        self.assertEqual(came(8, 50), ('present', 0))
        self.assertEqual(came(9, 15), ('present', 0))
        # past it, the minutes still count from the start of their hours
        self.assertEqual(came(9, 16), ('late', 16))

        # the branch they check in at decides
        salem = Branch.objects.create(name='Salem', code='S', grace_minutes=30, **FAR)
        self.staff.extra_branches.add(salem)
        self.assertEqual(came(9, 30, FAR), ('present', 0))
        self.assertEqual(came(9, 31, FAR), ('late', 31))

        # and their own branch's on a work-from-home day away from them all
        day = datetime.date(2026, 12, 8)
        LeaveRequest.objects.create(
            user=self.staff.user, kind='work_from_home', start_date=day, end_date=day, reason='Home',
            status='approved')
        self.assertEqual(came(9, 15, NOWHERE), ('present', 0))
        self.assertEqual(came(9, 16, NOWHERE), ('late', 16))

        # set in the Django admin
        self.client.force_login(self.owner)
        url = reverse('admin:branches_branch_change', args=[self.erode.pk])
        self.assertContains(self.client.get(url), 'name="grace_minutes"')

    def test_no_hours_on_a_holiday(self):
        # Tuesday the 8th, in Indian time, declared a holiday
        self.staff.hours = [{'day': 1, 'start': '09:00', 'end': '17:00'}]
        self.staff.save()
        Holiday.objects.create(date=datetime.date(2026, 12, 8), name='Local holiday')

        def at(hour):
            moment = timezone.make_aware(datetime.datetime(2026, 12, 8, hour, 30))
            return patch('django.utils.timezone.now', return_value=moment)

        # whoever comes in is not late, and leaves when they like
        with at(10):
            data = self.by_face().json()['data']
        self.assertEqual((data['shift_start'], data['late_minutes']), (None, None))
        with at(11):
            self.assertEqual(self.by_face().json()['data']['state'], 'out')
        self.assertEqual(Attendance.objects.get().status, 'present')

    def test_leaving_early_needs_approved_time_off(self):
        # Tuesday the 8th, in Indian time
        self.staff.hours = [{'day': 1, 'start': '09:00', 'end': '17:00'}]
        self.staff.save()
        today = datetime.date(2026, 12, 8)

        def at(hour, minute):
            moment = datetime.datetime(2026, 12, 8, hour, minute)
            return patch('django.utils.timezone.now', return_value=timezone.make_aware(moment))

        def ask(kind='permission', start='15:00', end='17:00', status='approved', day=today, staff=None):
            timed = kind in ('permission', 'half_day')
            LeaveRequest.objects.create(
                user=(staff or self.staff).user, kind=kind, start_date=day, end_date=day, reason='Hospital visit',
                start_time=start if timed else None, end_time=end if timed else None, status=status)

        with at(9, 0):
            self.by_face()
        # none of these covers leaving at half past three
        ask(status='pending')
        ask(status='rejected')
        ask(day=today - datetime.timedelta(days=1))
        ask(staff=self.make_staff('Arun', 2))
        ask(kind='work_from_home')
        ask(start='09:00', end='11:00')  # the morning's
        ask(start='16:00', end='17:00')  # not yet
        with at(15, 30):
            self.assertIn('Early check-out is not allowed', self.look_up().json()['message'])

        # any of these does
        for kind in ('permission', 'half_day', 'casual', 'sick', 'comp_off'):
            LeaveRequest.objects.all().delete()
            ask(kind)
            with at(15, 30):
                self.assertEqual(self.look_up().json()['data']['state'], 'out', kind)
        with at(15, 30):
            data = self.by_face().json()['data']
        self.assertEqual((data['state'], data['early_minutes']), ('out', 90))

    def test_asks_before_the_picture(self):
        res = self.look_up(phone='9000000000')
        self.assertEqual((res.status_code, res.json()['message']), (400, 'This mobile number is not registered.'))
        self.assertEqual(
            self.look_up(phone='+91 98765 43211').json()['data'],
            {'state': 'in', 'name': 'Priya', 'job_title': 'Tutor', 'branch': 'Erode', 'outside': None})
        self.assertFalse(Attendance.objects.exists())

        self.by_face()
        # straight to checking out; no hours set, so it is never early
        self.assertEqual(self.look_up().json()['data']['state'], 'out')
        self.by_face()
        self.assertEqual(self.look_up().json()['data']['state'], 'done')
        StaffMember.objects.update(is_active=False)
        self.assertEqual(self.look_up().status_code, 400)

    def test_lookups_are_limited_apart_from_the_face_checks(self):
        for _ in range(20):
            self.look_up()
        self.assertEqual(self.look_up().status_code, 429)
        self.assertEqual(self.by_face().status_code, 200)

    def test_coming_on_a_day_marked_away(self):
        Attendance.objects.create(
            staff=self.staff, date=timezone.localdate(), status='casual', mode='manual', edited_by=self.owner)
        self.by_face()
        record = Attendance.objects.get()
        self.assertEqual((record.status, record.mode), ('present', 'face'))

    def test_approved_requests_show_as_the_status(self):
        today = timezone.localdate()

        def ask(staff, kind, status='approved'):
            timed = kind in ('permission', 'half_day')
            LeaveRequest.objects.create(
                user=staff.user, kind=kind, start_date=today, end_date=today, reason='Personal', status=status,
                start_time='09:00' if timed else None, end_time='11:00' if timed else None)

        def shown(query=''):
            return {row['full_name']: row['status'] for row in self.call('get', query).json()['data']}

        arun, bala, chitra = self.make_staff('Arun', 2), self.make_staff('Bala', 3), self.make_staff('Chitra', 4)
        ask(self.staff, 'permission')
        ask(arun, 'casual')
        ask(bala, 'work_from_home')
        ask(chitra, 'sick', status='pending')
        ask(chitra, 'comp_off', status='rejected')
        # before anyone comes
        self.assertEqual(shown(), {'Arun': 'casual', 'Bala': None, 'Chitra': None, 'Priya': 'permission'})
        meta = self.call('get').json()['meta']
        self.assertEqual(
            (meta['staff_count'], meta['present_count'], meta['not_marked_count']), (4, 0, 2))
        self.assertEqual(list(shown('?state=casual')), ['Arun'])
        self.assertEqual(list(shown('?state=not_marked')), ['Bala', 'Chitra'])
        self.assertEqual(set(shown(f'?date={today - datetime.timedelta(days=1)}').values()), {None})

        # a permission stays when they come; leave for the day gives way to it; home is a normal day
        self.by_face()
        with patch('attendance.views.face_of', return_value=SOMEONE_ELSE):
            self.by_face(phone=arun.phone)
            self.by_face(phone=bala.phone)
        self.assertEqual(shown(), {'Arun': 'present', 'Bala': 'present', 'Chitra': None, 'Priya': 'permission'})
        meta = self.call('get').json()['meta']
        self.assertEqual((meta['present_count'], meta['not_marked_count']), (2, 1))

        # what the office saves by hand stands
        self.call('put', f'/{self.staff.pk}/{today}', status='present', check_in='09:30')
        self.assertEqual(shown()['Priya'], 'present')

        # and a part day it marked stays through the check-in
        self.call('put', f'/{chitra.pk}/{today}', status='half_day')
        with patch('attendance.views.face_of', return_value=SOMEONE_ELSE):
            self.by_face(phone=chitra.phone)
        self.assertEqual(shown()['Chitra'], 'half_day')
        self.assertIsNotNone(Attendance.objects.get(staff=chitra).check_in)

    def test_a_working_day_that_passes_unmarked_is_absent(self):
        today = timezone.localdate()
        monday = today - datetime.timedelta(days=today.weekday() + 7)
        sunday = monday - datetime.timedelta(days=1)
        week = [{'day': n, 'start': '09:00', 'end': '17:00'} for n in range(6)]
        arun, bala = self.make_staff('Arun', 2), self.make_staff('Bala', 3)
        # Arun has no working days set; Bala joins on the Tuesday
        StaffMember.objects.exclude(pk=arun.pk).update(hours=week)
        StaffMember.objects.update(created_at=timezone.now() - datetime.timedelta(days=30))
        StaffMember.objects.filter(pk=bala.pk).update(joining_date=monday + datetime.timedelta(days=1))

        def shown(day, query=''):
            body = self.call('get', f'?date={day}{query}').json()
            return {row['full_name']: row['status'] for row in body['data']}, body['meta']

        statuses, meta = shown(monday)
        self.assertEqual(statuses, {'Arun': 'absent', 'Bala': None, 'Priya': 'absent'})
        self.assertEqual((meta['absent_count'], meta['not_marked_count']), (2, 1))
        self.assertEqual(list(shown(monday, '&state=absent')[0]), ['Arun', 'Priya'])
        self.assertEqual(list(shown(monday, '&state=not_marked')[0]), ['Bala'])
        # a Sunday is not missed, even by those with no working days set, and today is not over
        self.assertEqual(shown(sunday)[0], {'Arun': None, 'Bala': None, 'Priya': None})
        # nor is a listed holiday
        holiday = Holiday.objects.create(date=monday, name='Local holiday')
        self.assertEqual(set(shown(monday)[0].values()), {None})
        holiday.delete()
        self.assertEqual(set(shown(today)[0].values()), {None})

        # leave approved afterwards counts, and so does what the office saves
        LeaveRequest.objects.create(
            user=self.staff.user, kind='sick', start_date=monday, end_date=monday, reason='Fever',
            status='approved')
        self.call('put', f'/{arun.pk}/{monday}', status='present', check_in='09:00')
        self.assertEqual(shown(monday)[0], {'Arun': 'present', 'Bala': None, 'Priya': 'sick'})
        self.call('delete', f'/{arun.pk}/{monday}')
        self.assertEqual(shown(monday)[0]['Arun'], 'absent')

        # not before they were added here
        StaffMember.objects.update(created_at=timezone.now())
        self.assertEqual(shown(monday)[0]['Arun'], None)

    def test_work_from_home_shows_beside_the_status(self):
        today = timezone.localdate()
        arun, bala = self.make_staff('Arun', 2), self.make_staff('Bala', 3)
        for staff, status in ((self.staff, 'approved'), (arun, 'pending'), (bala, 'approved')):
            LeaveRequest.objects.create(
                user=staff.user, kind='work_from_home', start_date=today, end_date=today, reason='Home',
                status=status)

        def shown(query=''):
            rows = self.call('get', query).json()['data']
            return {row['full_name']: (row['status'], row['work_from_home']) for row in rows}

        # the approval alone is not attendance
        self.assertEqual(shown(), {'Arun': (None, False), 'Bala': (None, False), 'Priya': (None, False)})
        self.assertEqual(shown('?state=work_from_home'), {})

        self.by_face(FAR)
        with patch('attendance.views.face_of', return_value=SOMEONE_ELSE):
            self.by_face(phone=arun.phone)
        self.assertEqual(
            shown(), {'Arun': ('present', False), 'Bala': (None, False), 'Priya': ('present', True)})
        self.assertEqual(shown('?state=work_from_home'), {'Priya': ('present', True)})
        # still one of the present
        self.assertEqual(list(shown('?state=present')), ['Arun', 'Priya'])
        self.assertEqual(self.call('get').json()['meta']['present_count'], 2)

        # the office's entry counts once it has a check-in
        self.call('put', f'/{bala.pk}/{today}', status='present')
        self.assertEqual(shown()['Bala'], ('present', False))
        self.call('put', f'/{bala.pk}/{today}', status='late', check_in='10:00')
        self.assertEqual(shown()['Bala'], ('late', True))

        # only on the days approved
        yesterday = today - datetime.timedelta(days=1)
        self.call('put', f'/{self.staff.pk}/{yesterday}', status='present', check_in='09:00')
        self.assertEqual(shown(f'?date={yesterday}')['Priya'], ('present', False))

    def month(self, year=2026, month=11, staff=None, user=None):
        return self.call('get', f'/month/{(staff or self.staff).pk}?year={year}&month={month}', user)

    def test_a_month_of_one_staff_member(self):
        StaffMember.objects.filter(pk=self.staff.pk).update(
            joining_date='2026-11-03', created_at=timezone.make_aware(datetime.datetime(2026, 11, 3, 9)),
            hours=[{'day': day, 'start': '09:00', 'end': '17:00'} for day in range(7)])
        Branch.objects.filter(pk=self.erode.pk).update(grace_minutes=10)
        self.erode.refresh_from_db()
        Holiday.objects.create(date='2026-11-08', name='Deepavali')
        Holiday.objects.create(date='2026-11-26', name='Office day off')

        def came(day, status, check_in, check_out=None, **extra):
            def at(clock):
                return clock and timezone.make_aware(
                    datetime.datetime.combine(datetime.date(2026, 11, day), datetime.time.fromisoformat(clock)))
            Attendance.objects.create(
                staff=self.staff, date=datetime.date(2026, 11, day), status=status, mode='face',
                branch=self.erode, check_in=at(check_in), check_out=at(check_out), **extra)

        def asked(kind, day, **extra):
            LeaveRequest.objects.create(
                user=self.staff.user, kind=kind, start_date=f'2026-11-{day:02d}',
                end_date=f'2026-11-{day:02d}', reason='x', status='approved', **extra)

        came(3, 'present', '08:55', '17:00')
        came(4, 'present', '09:08', '17:05')
        came(5, 'late', '09:30', '17:01')
        came(6, 'present', '09:00')                      # not checked out
        came(15, 'present', '09:05', '13:00')            # a Sunday
        came(16, 'late', '10:45', '17:00')
        asked('permission', 16, start_time='09:00', end_time='11:00')
        came(17, 'present', '08:50', '13:00')
        asked('half_day', 17, start_time='13:00', end_time='17:00')
        came(18, 'late', '11:30', '17:00')
        asked('permission', 18, start_time='09:00', end_time='11:00')
        asked('casual', 19)
        came(20, 'present', '09:00', '17:00')
        asked('work_from_home', 20)
        came(21, 'late', None, edited_by=self.owner)

        res = self.month()
        self.assertEqual(res.status_code, 200, res.content)
        data = res.json()['data']
        days = {int(d['date'][-2:]): d for d in data['days']}
        self.assertEqual(len(days), 30)
        self.assertEqual(
            [days[n]['check_in_mark'] for n in (3, 4, 5, 15, 16, 18)],
            ['on_time', 'grace', 'late', 'on_time', 'on_time', 'late'])
        self.assertEqual(
            [days[n]['holiday'] for n in (1, 8, 17, 26)], ['Sunday', 'Deepavali', None, 'Office day off'])
        # before they joined, then a working day they missed, and a holiday nobody misses
        self.assertEqual([days[n]['status'] for n in (2, 7, 8, 26)], [None, 'absent', None, None])
        self.assertEqual(
            [days[n]['status'] for n in (16, 17, 19)], ['permission', 'half_day', 'casual'])
        self.assertEqual([days[n]['work_from_home'] for n in (19, 20)], [False, True])
        # 5 Sundays (Deepavali is one) and the 26th; days 3, 4, 5, 15, 16, 18, 20 in full, half for
        # the half day of the 17th and for the 6th with no check-out; late: 5, 18, 21
        self.assertEqual(
            {k: data[k] for k in ('holiday_count', 'working_days', 'payable_days', 'late_count')},
            {'holiday_count': 6, 'working_days': 24, 'payable_days': 8, 'late_count': 3})

        # the same as the day's list says, day by day
        staff = StaffMember.objects.filter(pk=self.staff.pk)
        for number, shown in days.items():
            day = datetime.date(2026, 11, number)
            row = with_day_status(staff, day).get()
            self.assertEqual((shown['status'], shown['work_from_home']), (row.day_status, row.work_from_home), day)

    def test_a_check_in_with_no_check_out_is_not_counted_until_the_day_is_over(self):
        today = timezone.localdate()
        record = Attendance.objects.create(
            staff=self.staff, date=today, status='present', mode='face', branch=self.erode,
            check_in=timezone.now())
        self.assertEqual(self.month(today.year, today.month).json()['data']['payable_days'], 0)
        record.check_out = timezone.now()
        record.save()
        self.assertEqual(self.month(today.year, today.month).json()['data']['payable_days'], 1)

    def test_the_board_has_a_month_for_each_of_them(self):
        StaffMember.objects.filter(pk=self.staff.pk).update(
            joining_date='2026-11-03', created_at=timezone.make_aware(datetime.datetime(2026, 11, 3, 9)),
            hours=[{'day': day, 'start': '09:00', 'end': '17:00'} for day in range(5)])
        self.make_staff('Ravi', 2)
        Holiday.objects.create(date='2026-11-26', name='Office day off')
        gone = self.make_staff('Mani', 3)
        StaffMember.objects.filter(pk=gone.pk).update(is_active=False)
        for staff in (self.staff, gone):
            Attendance.objects.create(
                staff=staff, date=datetime.date(2026, 11, 4), status='present', mode='manual',
                edited_by=self.owner)

        # the month has no day or status of its own, so these are not listened to
        res = self.call('get', '?year=2026&month=11&page=1&state=late&date=2026-10-05')
        self.assertEqual(res.status_code, 200, res.content)
        rows = {row['full_name']: row for row in res.json()['data']}
        # Mani has left, but was marked in the month
        self.assertEqual(sorted(rows), ['Mani', 'Priya', 'Ravi'])
        days = {int(d['date'][-2:]): d for d in rows['Priya']['days']}
        self.assertEqual(len(days), 30)
        # before joining, marked, missed, a Saturday their hours leave out, a Sunday
        self.assertEqual([days[n]['status'] for n in (2, 4, 5, 7, 8)], [None, 'present', 'absent', None, None])
        # the week off and holidays are the Holidays page's, not the Saturday off
        self.assertEqual(
            [days[n]['holiday'] for n in (7, 8, 26)], [None, 'Sunday', 'Office day off'])

        # the cards count today, as the list does when no day is chosen
        listed = self.call('get', '?page=1').json()
        for count in ('staff_count', 'present_count', 'absent_count', 'late_count', 'not_marked_count'):
            self.assertEqual(res.json()['meta'][count], listed['meta'][count], count)
        self.assertIsNone(listed['data'][0]['days'])
        self.assertEqual(self.call('get', '?year=2026&month=13&page=1').status_code, 422)

    def test_who_may_see_a_month(self):
        viewer = self.make_staff('Ravi', 2, 'attendance.view').user
        self.assertEqual(self.month(user=viewer).status_code, 200)
        self.assertEqual(self.month(user=self.make_staff('Mani', 3, 'staff.view').user).status_code, 403)
        self.assertEqual(self.month(month=13).status_code, 422)
        self.assertEqual(self.call('get', '/month/999999?year=2026&month=11').status_code, 404)

    def test_those_who_left_cannot_check_in(self):
        StaffMember.objects.update(is_active=False)
        self.assertEqual(self.by_face().status_code, 400)

    def test_cannot_be_tried_fast(self):
        for _ in range(20):
            self.by_face(phone='9000000000')
        res = self.by_face(phone='9000000000')
        self.assertEqual((res.status_code, res.json()['success']), (429, False))

    def test_day_list(self):
        ravi = self.make_staff('Ravi', 2)
        anu = self.make_staff('Anu', 3)
        self.by_face()
        Attendance.objects.create(staff=ravi, date=timezone.localdate(), status='casual', mode='manual')
        body = self.call('get', '?page=1').json()
        self.assertEqual([(s['full_name'], bool(s['record'])) for s in body['data']],
                         [('Anu', False), ('Priya', True), ('Ravi', True)])
        self.assertEqual(body['data'][1]['record']['in_address'], 'Brough Road, Erode')
        self.assertEqual(
            {k: v for k, v in body['meta'].items() if k.endswith('_count') and 'active' not in k and k != 'all_count'},
            {'staff_count': 3, 'present_count': 1, 'late_count': 0, 'absent_count': 0, 'not_marked_count': 1})
        for state, names in (('present', ['Priya']), ('late', []), ('casual', ['Ravi']), ('not_marked', ['Anu']),
                             ('absent', [])):
            rows = self.call('get', f'?state={state}&branch={self.erode.pk}').json()['data']
            self.assertEqual([s['full_name'] for s in rows], names, state)
        # late is counted and listed apart from present
        Attendance.objects.filter(staff=ravi).update(status='late')
        meta = self.call('get').json()['meta']
        self.assertEqual((meta['present_count'], meta['late_count']), (1, 1))
        self.assertEqual([s['full_name'] for s in self.call('get', '?state=late').json()['data']], ['Ravi'])
        self.assertEqual(self.call('get', '?state=on_duty').status_code, 422)
        self.assertEqual(self.call('get', '?date=2026-01-01&state=present').json()['data'], [])
        # gone, but was there that day
        StaffMember.objects.filter(pk=anu.pk).update(is_active=False)
        self.staff.is_active = False
        self.staff.save()
        self.assertEqual(len(self.call('get', '?state=present').json()['data']), 1)
        self.assertEqual(self.call('get').json()['meta']['staff_count'], 2)

    def in_photo_name(self):
        """The check-in picture's name, as the day's list gives it."""
        return Attendance.objects.get(staff=self.staff).in_photo.name.rsplit('/', 1)[-1]

    def test_photos(self):
        self.by_face()
        today = timezone.localdate()
        name = self.in_photo_name()
        res = self.call('get', f'/{self.staff.pk}/{today}/in-photo', photo=name)
        self.assertEqual((res.status_code, res['Content-Type']), (200, 'image/webp'))
        # never kept by the browser: each look is a fresh download
        self.assertEqual(res['Cache-Control'], 'private, no-store')
        res.close()
        self.assertEqual(self.call('get', f'/{self.staff.pk}/{today}/out-photo', photo=name).status_code, 404)
        self.assertEqual(self.call('get', f'/{self.staff.pk}/2026-01-01/in-photo', photo=name).status_code, 404)
        viewer = self.make_staff('Viewer', 4)
        self.assertEqual(
            self.call('get', f'/{self.staff.pk}/{today}/in-photo', viewer.user, photo=name).status_code, 403)

        # the day cleared and marked again: the first visit's picture is not served for the second
        with self.captureOnCommitCallbacks(execute=True):
            self.call('delete', f'/{self.staff.pk}/{today}')
        self.by_face()
        self.assertEqual(self.call('get', f'/{self.staff.pk}/{today}/in-photo', photo=name).status_code, 404)
        again = self.in_photo_name()
        self.assertNotEqual(again, name)
        res = self.call('get', f'/{self.staff.pk}/{today}/in-photo', photo=again)
        self.assertEqual(res.status_code, 200)
        res.close()
        # cleared, and the pictures go with it
        with self.captureOnCommitCallbacks(execute=True):
            self.call('delete', f'/{self.staff.pk}/{today}')
        self.assertEqual(check_photos(), [])

    def test_marking_a_day(self):
        path = f'/{self.staff.pk}/2026-01-05'
        self.assertEqual(self.call('put', path, status='present', check_in='10:00', check_out='09:00').status_code, 422)
        # in and out in one minute can be saved
        self.assertEqual(self.call('put', path, status='present', check_in='10:00', check_out='10:00').status_code, 200)
        self.assertEqual(self.call('put', path, status='present', check_out='09:00').status_code, 422)
        self.assertEqual(self.call('put', path, status='casual', check_in='09:00').status_code, 422)
        self.assertEqual(self.call('put', path, status='leave').status_code, 422)
        # a late day has times
        data = self.call('put', path, status='late', check_in='10:00').json()['data']
        self.assertEqual((data['status'], bool(data['check_in'])), ('late', True))

        data = self.call('put', path, status='present', check_in='09:00', check_out='17:30').json()['data']
        self.assertEqual((data['status'], data['mode'], data['edited']), ('present', 'manual', True))
        record = Attendance.objects.get()
        self.assertEqual(timezone.localtime(record.check_out).strftime('%d %H:%M'), '05 17:30')
        self.assertIsNone(self.call('put', path, status='present', check_in='09:30').json()['data']['check_out'])
        data = self.call('put', path, status='sick').json()['data']
        self.assertEqual((data['status'], data['check_in']), ('sick', None))
        # there is no "on duty"
        self.assertEqual(self.call('put', path, status='on_duty', check_in='10:00').status_code, 422)
        self.assertEqual(self.call('put', f'/{self.staff.pk}/2099-01-01', status='absent').status_code, 400)
        self.call('delete', path)
        self.assertFalse(Attendance.objects.exists())

    def test_a_check_taken_away_takes_its_picture_and_place_with_it(self):
        self.by_face()
        self.by_face()
        self.assertEqual(len(check_photos()), 2)
        path = f'/{self.staff.pk}/{timezone.localdate()}'

        # the check-out is taken away: its picture and place go, the check-in stays
        with self.captureOnCommitCallbacks(execute=True):
            self.call('put', path, status='present', check_in='09:00')
        record = Attendance.objects.get()
        self.assertEqual((record.out_photo.name, record.out_address, record.out_latitude), ('', '', None))
        self.assertEqual((bool(record.in_photo), record.in_address, record.branch), (True, 'Brough Road, Erode', self.erode))
        self.assertEqual(len(check_photos()), 1)

        # only the time is corrected: the picture and place stay
        self.call('put', path, status='present', check_in='09:15')
        self.assertEqual((bool(Attendance.objects.get().in_photo), len(check_photos())), (True, 1))

        # a day away has no times, so no pictures or places either
        with self.captureOnCommitCallbacks(execute=True):
            self.call('put', path, status='absent')
        record = Attendance.objects.get()
        self.assertEqual((record.in_photo.name, record.in_address, record.in_latitude, record.branch), ('', '', None, None))
        self.assertEqual(check_photos(), [])

        # they came after all: nothing of the first visit is left to pile up
        self.assertEqual(self.by_face().json()['data']['state'], 'in')
        self.assertEqual(len(check_photos()), 1)

    def test_nobody_vouches_for_themselves(self):
        boss = self.make_staff('Boss', 3, 'attendance.view', 'attendance.edit')
        today = str(timezone.localdate())
        for who, status in ((boss, 403), (self.staff, 200)):
            self.assertEqual(self.call('put', f'/{who.pk}/{today}', boss.user, status='absent').status_code, status)
            self.assertEqual(self.call('delete', f'/{who.pk}/{today}', boss.user).status_code, status)

    def test_access(self):
        self.assertEqual(self.call('get', '', self.staff.user).status_code, 403)
        # only the attendance page checks in, and only with a face
        for path in ('/me', '/check-in', '/check-out', '/number'):
            self.assertIn(self.call('post', path, self.staff.user, **HERE).status_code, (404, 405))

    def test_times_and_the_otp_take_their_own_permission(self):
        day = timezone.localdate()
        for n, code, times, otp in ((2, 'attendance.edit', 200, 403), (3, 'attendance.otp', 403, 201)):
            user = self.make_staff('Clerk', n, 'attendance.view', code).user
            self.assertEqual(self.call('put', f'/{self.staff.pk}/{day}', user, status='present').status_code, times)
            self.assertEqual(self.call('delete', f'/{self.staff.pk}/{day}', user).status_code, times)
            self.assertEqual(self.new_otp(user=user).status_code, otp)
            self.assertEqual(self.get_otp(user=user).status_code, 403 if otp == 403 else 200)

    def test_correcting_without_view_all_covers_only_the_teams_they_lead(self):
        from teams.models import Team

        lead = self.make_staff('Toki', 2, 'attendance.edit', 'attendance.otp')
        outsider = self.make_staff('Meena', 3)
        day = timezone.localdate()
        # leading nothing, they can correct nobody
        self.assertEqual(self.call('put', f'/{self.staff.pk}/{day}', lead.user, status='present').status_code, 403)

        Team.objects.create(name='Web', lead=lead).members.add(lead, self.staff)
        self.assertEqual(self.call('put', f'/{self.staff.pk}/{day}', lead.user, status='present').status_code, 200)
        self.assertEqual(self.new_otp(user=lead.user).status_code, 201)
        self.assertEqual(self.call('delete', f'/{self.staff.pk}/{day}', lead.user).status_code, 200)
        for staff in (outsider, lead):
            self.assertEqual(self.call('put', f'/{staff.pk}/{day}', lead.user, status='present').status_code, 403)
            self.assertEqual(self.call('delete', f'/{staff.pk}/{day}', lead.user).status_code, 403)
            self.assertEqual(self.new_otp(staff, lead.user).status_code, 403)
            self.assertEqual(self.get_otp(staff, lead.user).status_code, 403)


class FaceModelsAheadTests(TestCase):
    """The server loads the face models as it starts, and goes on without them if it cannot."""

    def test_starts_them_loading_without_waiting(self):
        with patch('attendance.faces.threading.Thread') as thread:
            faces.warm_up_in_background()
        thread.assert_called_once_with(target=faces.warm_up, name='face-models', daemon=True)
        thread.return_value.start.assert_called_once_with()

    @override_settings(FACE_WARM_UP=False)
    def test_can_be_turned_off(self):
        with patch('attendance.faces.threading.Thread') as thread:
            faces.warm_up_in_background()
        thread.assert_not_called()

    def test_another_deepface_is_read_at_its_own_pace(self):
        # laid out differently: no reading at the picture's own size, and no failure either
        with patch.dict('sys.modules', {'deepface.models.face_detection': None}),                 self.assertLogs('attendance.faces', 'WARNING'):
            faces._no_enlarging()

    def test_missing_models_leave_the_server_running(self):
        with patch('attendance.faces._deepface', side_effect=NoModels('offline')),                 self.assertLogs('attendance.faces', 'WARNING'):
            faces.warm_up()
