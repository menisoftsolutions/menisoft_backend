import os
import shutil
import tempfile
from io import BytesIO, StringIO
from unittest.mock import patch

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from ninja_jwt.tokens import RefreshToken
from PIL import Image

from accounts.models import Permission, Role, User
from attendance.faces import ManyFaces, NoFace, NoModels
from branches.models import Branch
from staff.models import StaffDocument, StaffMember
from staff_setup.models import JobTitle, WorkType

PRIVATE = tempfile.mkdtemp()


def picture(size=(800, 600), kind='PNG'):
    out = BytesIO()
    Image.new('RGB', size, 'red').save(out, kind)
    return out.getvalue()


def stored_files():
    return [name for _, _, names in os.walk(PRIVATE) for name in names]


@override_settings(PRIVATE_MEDIA_ROOT=PRIVATE)
class StaffTestCase(TestCase):
    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(PRIVATE, ignore_errors=True)

    def setUp(self):
        shutil.rmtree(PRIVATE, ignore_errors=True)
        user = User.objects.create_superuser('admin@example.com', 'Admin', 'Secret-pass-123')
        token = RefreshToken.for_user(user).access_token
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {token}'}
        self.title = JobTitle.objects.create(name='Tutor')
        self.full = WorkType.objects.create(name='Regular')
        self.part = WorkType.objects.create(name='Some days', asks_days=True)
        self.erode = Branch.objects.create(name='Erode', code='ERD')

    def call(self, method, path='', **body):
        return getattr(self.client, method)(
            f'/api/v1/staff{path}', data=body, content_type='application/json', **self.auth)

    def upload(self, path, content, name='file.png', **body):
        return self.client.post(
            f'/api/v1/staff{path}', {'file': SimpleUploadedFile(name, content), **body}, **self.auth)

    def create(self, **fields):
        return self.call('post', **{
            'full_name': 'Priya', 'employee_id': 'MENI-001', 'job_title_id': self.title.pk,
            'branch_id': self.erode.pk, 'work_type_id': self.full.pk, 'phone': '9876543210',
            'joining_date': '2026-12-01', **fields})

    def new_id(self, **fields):
        res = self.create(**fields)
        self.assertEqual(res.status_code, 201, res.content)
        return res.json()['data']['id']


class StaffApiTests(StaffTestCase):
    def test_needs_sign_in(self):
        staff_id = self.new_id()
        for path in ('', '/next-id', f'/{staff_id}', f'/{staff_id}/photo', f'/{staff_id}/documents',
                     f'/{staff_id}/documents/1'):
            self.assertEqual(self.client.get(f'/api/v1/staff{path}').status_code, 401, path)

    def test_create_update_delete(self):
        hours = [{'day': 5, 'start': '10:00', 'end': '13:00'}, {'day': 0, 'start': '09:00', 'end': '17:00'}]
        res = self.create(hours=hours, phone='+91 98765 43210')
        data = res.json()['data']
        self.assertEqual(data['phone'], '9876543210')
        self.assertEqual([h['day'] for h in data['hours']], [0, 5])
        self.assertIsNone(data['photo'])

        data = self.call('patch', f"/{data['id']}", full_name='Priya K').json()['data']
        self.assertEqual((data['full_name'], len(data['hours'])), ('Priya K', 2))

        self.assertEqual(self.call('get', f"/{data['id']}").json()['data']['full_name'], 'Priya K')
        self.assertEqual(self.call('delete', f"/{data['id']}").status_code, 200)
        self.assertEqual(self.call('get', f"/{data['id']}").status_code, 404)

    def test_no_two_staff_share_an_id_phone_or_email(self):
        self.new_id(email='p@example.com')
        other = {'employee_id': 'MENI-002', 'phone': '9876543211', 'email': 'q@example.com'}
        for field, value in (('employee_id', 'meni-001'), ('phone', '09876543210'), ('email', 'P@example.com')):
            res = self.create(**{**other, field: value})
            self.assertEqual(res.status_code, 400, field)
        # many may have no email
        self.new_id(**{**other, 'email': ''})
        staff_id = self.new_id(employee_id='MENI-003', phone='9876543212')
        self.assertEqual(self.call('patch', f'/{staff_id}', phone='9876543210').status_code, 400)
        # its own number is fine
        self.assertEqual(self.call('patch', f'/{staff_id}', phone='9876543212').status_code, 200)

    def test_validation(self):
        bad = [
            {'full_name': 'P'}, {'phone': ''}, {'phone': '123'}, {'joining_date': 'soon'},
            {'hours': [{'day': 7, 'start': '09:00', 'end': '10:00'}]},
            {'hours': [{'day': 1, 'start': '10:00', 'end': '09:00'}]},
            {'hours': [{'day': 1, 'start': '25:00', 'end': '26:00'}]},
            {'hours': [{'day': 1, 'start': '09:00', 'end': '10:00'}] * 2},
        ]
        for fields in bad:
            with self.subTest(fields=fields):
                self.assertEqual(self.create(**fields).status_code, 422)
        for field in ('job_title_id', 'branch_id', 'work_type_id'):
            self.assertEqual(self.create(**{field: 999}).status_code, 400, field)

    def test_some_work_types_need_days(self):
        self.assertEqual(self.create(work_type_id=self.part.pk).json()['message'], 'Choose the working days.')
        hours = [{'day': 1, 'start': '09:00', 'end': '10:00'}]
        staff_id = self.new_id(work_type_id=self.part.pk, hours=hours)
        self.assertEqual(self.call('patch', f'/{staff_id}', hours=[]).status_code, 400)
        self.assertEqual(self.call('patch', f'/{staff_id}', hours=[], work_type_id=self.full.pk).status_code, 200)

    def test_next_id(self):
        self.assertEqual(self.call('get', '/next-id').json()['data'], 'MENI-001')
        self.new_id(employee_id='MENI-009')
        self.new_id(employee_id='OLD-50', phone='9876543211')
        self.assertEqual(self.call('get', '/next-id').json()['data'], 'MENI-010')

    def test_list_search_and_branch(self):
        self.new_id()
        online = Branch.objects.create(name='Online', code='ONL')
        self.new_id(full_name='Ravi', employee_id='MENI-002', phone='9876543211', branch_id=online.pk)

        def names(query):
            return [s['full_name'] for s in self.call('get', f'?{query}').json()['data']]

        self.assertEqual(names('search=meni-002'), ['Ravi'])
        self.assertEqual(names('search=tutor'), ['Priya', 'Ravi'])
        self.assertEqual(names(f'branch={self.erode.pk}&page=1'), ['Priya'])

    def test_what_staff_use_stays(self):
        self.new_id()
        for path in (f'branches/{self.erode.pk}', f'staff-setup/job-titles/{self.title.pk}',
                     f'staff-setup/work-types/{self.full.pk}'):
            self.assertEqual(self.client.delete(f'/api/v1/{path}', **self.auth).status_code, 400, path)
        self.assertTrue(StaffMember.objects.exists())

    @patch('staff.views.face_of', return_value=[0.6, 0.8])
    def test_photo(self, face_of):
        staff_id = self.new_id()
        first = self.upload(f'/{staff_id}/photo', picture()).json()['data']['photo']
        self.assertEqual(StaffMember.objects.get().face, [0.6, 0.8])
        with self.captureOnCommitCallbacks(execute=True):
            second = self.upload(f'/{staff_id}/photo', picture(kind='JPEG')).json()['data']['photo']
        self.assertNotEqual(first, second)
        self.assertEqual(stored_files(), [second])

        res = self.call('get', f'/{staff_id}/photo')
        self.assertEqual(res['Cache-Control'], 'private, no-store')
        with Image.open(BytesIO(b''.join(res.streaming_content))) as image:
            self.assertEqual((image.format, image.size), ('WEBP', (400, 400)))

        self.assertEqual(self.upload(f'/{staff_id}/photo', b'%PDF-1.4').status_code, 400)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertIsNone(self.call('delete', f'/{staff_id}/photo').json()['data']['photo'])
        self.assertEqual(stored_files(), [])
        self.assertEqual(self.call('get', f'/{staff_id}/photo').status_code, 404)
        self.assertIsNone(StaffMember.objects.get().face)

    def test_photo_needs_one_face(self):
        staff_id = self.new_id()
        for problem, message in ((NoFace(), 'No face found'), (ManyFaces(2), 'more than one face')):
            with patch('staff.views.face_of', side_effect=problem):
                res = self.upload(f'/{staff_id}/photo', picture())
            self.assertEqual(res.status_code, 400)
            self.assertIn(message, res.json()['message'])
        self.assertEqual(stored_files(), [])

        # without the models the photo is kept, and its face is found at check-in
        with patch('staff.views.face_of', side_effect=NoModels('offline')), self.assertLogs('staff.views'):
            self.assertIsNotNone(self.upload(f'/{staff_id}/photo', picture()).json()['data']['photo'])
        self.assertIsNone(StaffMember.objects.get().face)

    def test_documents(self):
        staff_id = self.new_id()
        res = self.upload(f'/{staff_id}/documents', b'%PDF-1.4 hello', name='My PAN.pdf', kind='pan')
        self.assertEqual(res.status_code, 201, res.content)
        document = res.json()['data']
        self.assertEqual((document['name'], document['content_type']), ('My PAN.pdf', 'application/pdf'))

        res = self.call('get', f"/{staff_id}/documents/{document['id']}")
        self.assertEqual(b''.join(res.streaming_content), b'%PDF-1.4 hello')
        self.assertEqual(res['Content-Type'], 'application/pdf')
        # not through another member's address
        other = self.new_id(employee_id='X', phone='9876543211')
        self.assertEqual(self.call('get', f"/{other}/documents/{document['id']}").status_code, 404)
        self.assertEqual(self.call('delete', f"/{other}/documents/{document['id']}").status_code, 404)

        # a web page named like a picture is still a web page
        self.assertEqual(self.upload(
            f'/{staff_id}/documents', b'<script>', name='a.png', kind='other').status_code, 400)
        self.assertEqual(self.upload(
            f'/{staff_id}/documents', b'%PDF-' + b'0' * 5 * 1024 * 1024, kind='other').status_code, 400)
        self.assertEqual(self.upload(f'/{staff_id}/documents', b'%PDF-1', kind='nope').status_code, 422)

        # deleting the member takes the files too
        self.upload(f'/{staff_id}/documents', picture(), kind='aadhaar')
        self.assertEqual(len(stored_files()), 2)
        with self.captureOnCommitCallbacks(execute=True):
            self.call('delete', f'/{staff_id}')
        self.assertEqual(stored_files(), [])
        self.assertFalse(StaffDocument.objects.exists())


class StaffLoginTests(StaffTestCase):
    """Logins, and what people without full access can do."""

    def setUp(self):
        super().setUp()
        call_command('seed_permissions', stdout=StringIO())
        self.tutor = self.role('Tutor', 'holidays.view')

    def role(self, name, *codes):
        role = Role.objects.create(name=name)
        role.permissions.set(Permission.objects.filter(code__in=codes))
        return role

    def act_as(self, *codes):
        role = self.role(f'R{Role.objects.count()}', *codes)
        user = User.objects.create_user(f'r{role.pk}@example.com', 'R', 'Secret-pass-123', role=role)
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {RefreshToken.for_user(user).access_token}'}
        return user

    def sign_in(self, name='9876543210', password='Blue-kite-77'):
        return self.client.post(
            '/api/v1/auth/login', {'email_or_phone': name, 'password': password},
            content_type='application/json')

    def with_login(self, **fields):
        return self.new_id(login={'role_id': self.tutor.pk, 'password': 'Blue-kite-77'}, **fields)

    def test_login_comes_and_goes(self):
        staff_id = self.with_login(email='priya@example.com')
        self.assertEqual(self.sign_in().status_code, 200)
        tokens = self.sign_in('PRIYA@example.com').json()['data']

        def refresh():
            return self.client.post('/api/v1/auth/refresh', {'refresh_token': tokens['refresh_token']},
                                    content_type='application/json').status_code

        # a new number is the new sign-in name
        self.assertEqual(self.call('patch', f'/{staff_id}', phone='9876543299').status_code, 200)
        self.assertEqual(self.sign_in().status_code, 401)
        self.assertEqual(self.sign_in('9876543299').status_code, 200)

        # a role alone keeps the password; a new password signs them out
        other = Role.objects.create(name='Other')
        data = self.call('patch', f'/{staff_id}', login={'role_id': other.pk}).json()['data']
        self.assertEqual(data['role']['name'], 'Other')
        self.assertEqual(self.sign_in('9876543299').status_code, 200)
        self.call('patch', f'/{staff_id}', login={'role_id': other.pk, 'password': 'Red-kite-88'})
        self.assertEqual(refresh(), 401)
        self.assertEqual(self.sign_in('9876543299', 'Red-kite-88').status_code, 200)

        # inactive staff cannot sign in, active again can
        for active, status in ((False, 403), (True, 200)):
            self.call('patch', f'/{staff_id}', is_active=active)
            self.assertEqual(self.sign_in('9876543299', 'Red-kite-88').status_code, status)

        # taken away, and given back with a new password
        self.assertIsNone(self.call('patch', f'/{staff_id}', login=None).json()['data']['role'])
        self.assertEqual(self.sign_in('9876543299', 'Red-kite-88').status_code, 403)
        self.call('patch', f'/{staff_id}', is_active=True)
        self.assertEqual(self.sign_in('9876543299', 'Red-kite-88').status_code, 403)
        res = self.call('patch', f'/{staff_id}', login={'role_id': other.pk})
        self.assertEqual(res.json()['message'], 'Enter a password.')
        self.call('patch', f'/{staff_id}', login={'role_id': other.pk, 'password': 'Blue-kite-77'})
        self.assertEqual(self.sign_in('9876543299').status_code, 200)

        self.call('delete', f'/{staff_id}')
        self.assertEqual(self.sign_in('9876543299').status_code, 401)
        self.assertEqual(User.objects.count(), 1)

    def test_many_logins_without_an_email(self):
        self.with_login()
        self.with_login(employee_id='MENI-002', phone='9876543211')
        self.assertEqual(self.sign_in('9876543211').status_code, 200)

    def test_bad_logins(self):
        for login in ({'role_id': 99, 'password': 'Blue-kite-77'}, {'role_id': self.tutor.pk},
                      {'role_id': self.tutor.pk, 'password': '123'},
                      {'role_id': self.tutor.pk, 'password': '12345678'}):
            self.assertEqual(self.create(login=login).status_code, 400, login)
        User.objects.create_user('x@example.com', 'X', 'Secret-pass-123', phone_number='9876543210')
        res = self.create(login={'role_id': self.tutor.pk, 'password': 'Blue-kite-77'})
        self.assertIn('mobile number', res.json()['message'])
        self.assertFalse(StaffMember.objects.exists())

    def test_documents_need_their_own_permission(self):
        staff_id = self.new_id()
        self.act_as('staff.view', 'staff.edit', 'staff.add')
        self.assertEqual(self.call('patch', f'/{staff_id}', full_name='Priya K').status_code, 200)
        self.assertEqual(self.call('get', f'/{staff_id}/documents').status_code, 403)
        self.act_as('staff.view', 'staff.documents')
        self.assertEqual(self.call('get', f'/{staff_id}/documents').status_code, 200)

    def test_logins_cannot_be_used_to_gain_access(self):
        staff_id = self.with_login()
        big = self.role('Big', 'staff.view', 'roles.view')
        new = {'role_id': self.tutor.pk, 'password': 'Green-kite-9'}

        # not theirs to give
        self.act_as('staff.view', 'staff.add', 'staff.edit', 'holidays.view')
        self.assertEqual(self.call('patch', f'/{staff_id}', login=new).status_code, 403)
        self.assertEqual(self.call('patch', f'/{staff_id}', login=None).status_code, 403)
        # sending back what is there changes nothing
        self.assertEqual(
            self.call('patch', f'/{staff_id}', login={'role_id': self.tutor.pk}).status_code, 200)

        # theirs to give, but no more than they have
        everyday = ['staff.view', 'staff.edit', 'staff.delete', 'staff.login']
        self.act_as(*everyday)
        self.assertEqual(self.call('patch', f'/{staff_id}', login=new).status_code, 403)
        for change in ({'phone': '9000000001'}, {'is_active': False}):
            self.assertEqual(self.call('patch', f'/{staff_id}', **change).status_code, 403)
        self.assertEqual(self.call('delete', f'/{staff_id}').status_code, 403)
        self.act_as(*everyday, 'holidays.view')
        self.assertEqual(self.call('patch', f'/{staff_id}', login={**new, 'role_id': big.pk}).status_code, 403)
        self.assertEqual(self.call('patch', f'/{staff_id}', login=new).status_code, 200)


class TeamLeadStaffTests(StaffTestCase):
    """Without staff.view, a team lead sees only their own teams' staff, and only to read."""

    def setUp(self):
        super().setUp()
        from teams.models import Team

        lead_id = self.new_id(full_name='Toki', employee_id='MENI-101', phone='9000000101')
        self.member = self.new_id(full_name='Ahamed', employee_id='MENI-102', phone='9000000102')
        self.outsider = self.new_id(full_name='Meena', employee_id='MENI-103', phone='9000000103')
        user = User.objects.create_user(
            'toki@example.com', 'Toki', 'Secret-pass-123', phone_number='9000000101', role=Role.objects.create(name='Nothing'))
        StaffMember.objects.filter(pk=lead_id).update(user=user)
        team = Team.objects.create(name='Web', lead_id=lead_id)
        team.members.add(lead_id, self.member)
        self.lead_auth = {'HTTP_AUTHORIZATION': f'Bearer {RefreshToken.for_user(user).access_token}'}

    def as_lead(self, method, path=''):
        return getattr(self.client, method)(f'/api/v1/staff{path}', content_type='application/json', **self.lead_auth)

    def test_lists_only_their_team(self):
        res = self.as_lead('get')
        self.assertEqual(res.status_code, 200)
        self.assertEqual([s['full_name'] for s in res.json()['data']], ['Ahamed'])

    def test_opens_their_team_only(self):
        self.assertEqual(self.as_lead('get', f'/{self.member}').status_code, 200)
        self.assertEqual(self.as_lead('get', f'/{self.outsider}').status_code, 404)
        self.assertEqual(self.client.get(
            f'/api/v1/projects/of-staff/{self.outsider}', **self.lead_auth).status_code, 404)

    def test_cannot_change_them(self):
        self.assertEqual(self.as_lead('delete', f'/{self.member}').status_code, 403)

    def test_with_the_permissions_changes_their_team_only(self):
        codes = ['staff.edit', 'staff.delete', 'staff.documents']
        Role.objects.get(name='Nothing').permissions.set(
            [Permission.objects.get_or_create(code=c, defaults={'name': c, 'module': 'Staff'})[0] for c in codes])
        theirs, other = f'/{self.member}', f'/{self.outsider}'

        def send(method, path, **extra):
            return getattr(self.client, method)(f'/api/v1/staff{path}', **extra, **self.lead_auth).status_code

        def edit(path):
            return send('patch', path, data={'full_name': 'New name'}, content_type='application/json')

        def file(path):
            return send('post', path, data={'file': SimpleUploadedFile('a.png', picture()), 'kind': 'other'})

        document = StaffDocument.objects.create(
            staff_id=self.outsider, kind='other', name='a.png', content_type='image/png', size=1,
            file=SimpleUploadedFile('a.png', picture()))
        self.assertEqual(edit(theirs), 200)
        self.assertEqual(edit(other), 404)
        self.assertEqual(send('get', f'{theirs}/documents'), 200)
        self.assertEqual(file(f'{theirs}/documents'), 201)
        self.assertEqual(send('get', f'{other}/documents'), 404)
        self.assertEqual(file(f'{other}/documents'), 404)
        self.assertEqual(send('get', f'{other}/documents/{document.pk}'), 404)
        self.assertEqual(send('delete', f'{other}/documents/{document.pk}'), 404)
        self.assertEqual(file(f'{other}/photo'), 404)
        self.assertEqual(send('delete', f'{other}/photo'), 404)
        self.assertEqual(send('delete', other), 404)
        self.assertEqual(send('delete', theirs), 200)
        # what the edit form chooses from
        for path in ('branches/choices', 'staff-setup/job-titles', 'staff-setup/work-types'):
            self.assertEqual(self.client.get(f'/api/v1/{path}', **self.lead_auth).status_code, 200, path)

    def test_others_without_a_team_see_nothing(self):
        from teams.models import Team

        Team.objects.update(is_active=False)
        self.assertEqual(self.as_lead('get').status_code, 403)
