import json
from io import StringIO

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.db import IntegrityError, transaction
from django.test import TestCase
from ninja_jwt.tokens import RefreshToken

from accounts.access import Allow
from accounts.models import Permission, Role, User, normalize_phone

PASSWORD = 'Str0ng-pass-123'
INVALID_LOGIN = 'Invalid email/phone number or password.'


class AuthTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('admin@example.com', 'Admin', PASSWORD)

    def post(self, path, body, token=None):
        headers = {'HTTP_AUTHORIZATION': f'Bearer {token}'} if token else {}
        return self.client.post(
            f'/api/v1/auth/{path}',
            data=json.dumps(body),
            content_type='application/json',
            **headers,
        )

    def login(self, email_or_phone='admin@example.com', password=PASSWORD):
        return self.post('login', {'email_or_phone': email_or_phone, 'password': password})


class LoginTests(AuthTestCase):
    def test_correct_credentials_return_both_tokens(self):
        response = self.login()

        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()
        self.assertTrue(body['success'])
        self.assertTrue(body['data']['access_token'])
        self.assertTrue(body['data']['refresh_token'])

    def test_email_is_case_insensitive(self):
        self.assertEqual(self.login('  ADMIN@Example.com ').status_code, 200)

    def test_wrong_password_and_unknown_email_read_the_same(self):
        wrong = self.login(password='nope')
        unknown = self.login('nobody@example.com')

        self.assertEqual(wrong.status_code, 401)
        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(wrong.json(), unknown.json())
        self.assertEqual(wrong.json()['message'], INVALID_LOGIN)

    def test_phone_number_signs_in_however_it_is_typed(self):
        self.user.phone_number = '+91 98765 43210'
        self.user.save()

        for typed in ['9876543210', '98765 43210', '+91 98765-43210', '098765 43210']:
            with self.subTest(typed=typed):
                self.assertEqual(self.login(typed).status_code, 200)

    def test_phone_number_with_a_wrong_password(self):
        self.user.phone_number = '9876543210'
        self.user.save()

        response = self.login('9876543210', password='nope')

        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json()['message'], INVALID_LOGIN)

    def test_unknown_phone_reads_like_a_wrong_password(self):
        self.user.phone_number = '9876543210'
        self.user.save()

        wrong = self.login('9876543210', password='nope')
        unknown = self.login('9123456789')

        self.assertEqual(unknown.status_code, 401)
        self.assertEqual(wrong.json(), unknown.json())

    def test_an_account_without_a_phone_is_never_matched(self):
        # self.user has no phone number; nothing with no digits may find it
        for typed in ['', '   ', 'admin', '---']:
            with self.subTest(typed=typed):
                self.assertEqual(self.login(typed).status_code, 401)

    def test_a_deactivated_account_is_refused(self):
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])

        response = self.login()

        self.assertEqual(response.status_code, 403)
        self.assertFalse(response.json()['success'])

    def test_login_records_last_login(self):
        self.login()

        self.user.refresh_from_db()
        self.assertIsNotNone(self.user.last_login)

    def test_a_malformed_body_still_wears_the_envelope(self):
        response = self.post('login', {'email_or_phone': 'admin@example.com'})

        self.assertEqual(response.status_code, 422)
        self.assertFalse(response.json()['success'])


class MeTests(AuthTestCase):
    def test_returns_the_signed_in_user(self):
        access = self.login().json()['data']['access_token']

        response = self.client.get('/api/v1/auth/me', HTTP_AUTHORIZATION=f'Bearer {access}')

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()['data']
        self.assertEqual(data['email'], 'admin@example.com')
        self.assertEqual(data['name'], 'Admin')
        self.assertNotIn('password', data)

    def test_no_token_is_a_401_in_the_envelope(self):
        response = self.client.get('/api/v1/auth/me')

        self.assertEqual(response.status_code, 401)
        self.assertFalse(response.json()['success'])

    def test_a_bad_token_is_a_401_in_the_envelope(self):
        response = self.client.get('/api/v1/auth/me', HTTP_AUTHORIZATION='Bearer not-a-token')

        self.assertEqual(response.status_code, 401)
        self.assertFalse(response.json()['success'])

    def test_switching_an_account_off_ends_its_access_token(self):
        access = self.login().json()['data']['access_token']
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])

        response = self.client.get('/api/v1/auth/me', HTTP_AUTHORIZATION=f'Bearer {access}')

        self.assertEqual(response.status_code, 401)


class RefreshRotationTests(AuthTestCase):
    """A sign-in lasts 30 days from the last use, not from the login."""

    def refresh(self, token):
        return self.post('refresh', {'refresh_token': token})

    def test_a_refresh_hands_back_a_new_pair(self):
        old = str(RefreshToken.for_user(self.user))

        response = self.refresh(old)

        self.assertEqual(response.status_code, 200, response.content)
        data = response.json()['data']
        self.assertTrue(data['access_token'])
        self.assertNotEqual(data['refresh_token'], old)

    def test_the_swapped_token_cannot_be_used_again(self):
        old = str(RefreshToken.for_user(self.user))
        self.refresh(old)

        self.assertEqual(self.refresh(old).status_code, 401)

    def test_the_new_one_keeps_working(self):
        first = str(RefreshToken.for_user(self.user))
        second = self.refresh(first).json()['data']['refresh_token']

        self.assertEqual(self.refresh(second).status_code, 200)

    def test_a_switched_off_account_gets_nothing(self):
        token = str(RefreshToken.for_user(self.user))
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])

        self.assertEqual(self.refresh(token).status_code, 401)

    def test_garbage_is_refused(self):
        self.assertEqual(self.refresh('garbage').status_code, 401)


class LogoutTests(AuthTestCase):
    def test_logout_kills_the_refresh_token(self):
        token = str(RefreshToken.for_user(self.user))

        response = self.post('logout', {'refresh_token': token})

        self.assertEqual(response.status_code, 200)
        refreshed = self.post('refresh', {'refresh_token': token})
        self.assertEqual(refreshed.status_code, 401)

    def test_logout_kills_a_rotated_token(self):
        first = str(RefreshToken.for_user(self.user))
        second = self.post('refresh', {'refresh_token': first}).json()['data']['refresh_token']

        self.post('logout', {'refresh_token': second})

        self.assertEqual(self.post('refresh', {'refresh_token': second}).status_code, 401)


class ChangePasswordTests(AuthTestCase):
    def change(self, current, new, confirm=None):
        access = self.login().json()['data']['access_token']
        return self.post(
            'change-password',
            {
                'current_password': current,
                'new_password': new,
                'confirm_password': new if confirm is None else confirm,
            },
            token=access,
        )

    def test_changes_the_password(self):
        response = self.change(PASSWORD, 'An0ther-strong-one')

        self.assertEqual(response.status_code, 200, response.content)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('An0ther-strong-one'))

    def test_wrong_current_password(self):
        self.assertEqual(self.change('wrong', 'An0ther-strong-one').status_code, 400)

    def test_mismatched_confirmation(self):
        self.assertEqual(self.change(PASSWORD, 'An0ther-strong-one', 'different').status_code, 400)

    def test_same_password(self):
        self.assertEqual(self.change(PASSWORD, PASSWORD).status_code, 400)

    def test_weak_password_is_refused_by_the_validators(self):
        response = self.change(PASSWORD, '12345678')

        self.assertEqual(response.status_code, 422)
        self.assertFalse(response.json()['success'])

    def test_needs_a_token(self):
        response = self.post(
            'change-password',
            {'current_password': PASSWORD, 'new_password': 'x', 'confirm_password': 'x'},
        )

        self.assertEqual(response.status_code, 401)


class UserModelTests(TestCase):
    def test_email_is_stored_lower_case(self):
        user = User.objects.create_user('  Teacher@Example.COM', 'Teacher', PASSWORD)

        self.assertEqual(user.email, 'teacher@example.com')

    def test_superuser_flags(self):
        user = User.objects.create_superuser('root@example.com', 'Root', PASSWORD)

        self.assertTrue(user.is_superuser)
        self.assertTrue(user.is_staff)
        self.assertTrue(user.has_perm('anything'))

    def test_one_spelling_per_phone_number(self):
        cases = {
            '+91 98765 43210': '9876543210',
            '098765-43210': '9876543210',
            '9876543210': '9876543210',
            '(044) 2345 6789': '4423456789',
            '+1 (415) 555-0100': '+14155550100',
            '  ': '',
        }
        for typed, stored in cases.items():
            with self.subTest(typed=typed):
                self.assertEqual(normalize_phone(typed), stored)

    def test_phone_is_saved_in_that_spelling(self):
        user = User.objects.create_user(
            'teacher@example.com', 'Teacher', PASSWORD, phone_number='+91 98765-43210')

        user.refresh_from_db()
        self.assertEqual(user.phone_number, '9876543210')

    def test_two_accounts_cannot_share_a_phone(self):
        User.objects.create_user('a@example.com', 'A', PASSWORD, phone_number='9876543210')

        with self.assertRaises(IntegrityError), transaction.atomic():
            User.objects.create_user('b@example.com', 'B', PASSWORD, phone_number='+91 98765 43210')

    def test_many_accounts_may_have_no_phone(self):
        User.objects.create_user('a@example.com', 'A', PASSWORD)
        User.objects.create_user('b@example.com', 'B', PASSWORD)

        self.assertEqual(User.objects.filter(phone_number='').count(), 2)

    def test_a_taken_phone_is_reported_on_the_admin_form(self):
        User.objects.create_user('a@example.com', 'A', PASSWORD, phone_number='9876543210')
        other = User(email='b@example.com', name='B', phone_number='+91 98765 43210')
        other.set_password(PASSWORD)

        with self.assertRaises(ValidationError) as caught:
            other.full_clean()

        self.assertIn('A user with this phone number already exists.', str(caught.exception))


class RoleTests(TestCase):
    def setUp(self):
        call_command('seed_permissions', stdout=StringIO())
        self.owner = User.objects.create_superuser('owner@example.com', 'Owner', PASSWORD)

    def role(self, name, *codes):
        role = Role.objects.create(name=name)
        role.permissions.set(Permission.objects.filter(code__in=codes))
        return role

    def person(self, *codes):
        n = User.objects.count()
        role = self.role(f'Role {n}', *codes)
        return User.objects.create_user(f'u{n}@example.com', 'Person', PASSWORD, role=role)

    def call(self, user, method, path, **body):
        token = RefreshToken.for_user(user).access_token
        return getattr(self.client, method)(
            f'/api/v1/{path}', data=body, content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {token}')

    def test_every_endpoint_names_a_permission(self):
        from sudar_academy_backend.api import api_v1
        for prefix, router in api_v1._routers:
            # anyone signed in: their own leave requests, and their own bell
            if prefix.strip('/') in ('', 'auth', 'core', 'leave-requests', 'notifications'):
                continue
            for path, view in router.path_operations.items():
                # their own attendance, for anyone with their face, and where they stand
                if prefix.strip('/') == 'attendance' and path in ('/lookup', '/face', '/address'):
                    continue
                for operation in view.operations:
                    guard, = operation.auth_callbacks
                    self.assertIsInstance(guard, Allow, f'{prefix}{path}')
                    self.assertEqual(
                        Permission.objects.filter(code__in=guard.codes).count(), len(guard.codes))
                    self.assertTrue(guard.codes, f'{operation.methods} {prefix}{path}')

    def test_a_role_opens_only_what_it_names(self):
        viewer = self.person('branches.view')
        self.assertEqual(self.call(viewer, 'get', 'branches').status_code, 200)
        res = self.call(viewer, 'post', 'branches', name='Salem', code='S')
        self.assertEqual((res.status_code, res.json()['success']), (403, False))
        for path in ('courses', 'batches', 'staff', 'roles', 'staff-setup/job-titles', 'course-categories'):
            self.assertEqual(self.call(viewer, 'get', path).status_code, 403, path)

        no_role = User.objects.create_user('none@example.com', 'None', PASSWORD)
        self.assertEqual(self.call(no_role, 'get', 'branches').status_code, 403)
        self.assertEqual(self.call(no_role, 'get', 'auth/me').status_code, 200)

    def test_a_page_may_read_the_lists_its_form_chooses_from(self):
        # the students page filters and chooses by branch, batch and course; expenses by branch
        students = self.person('students.view')
        for path in ('branches', 'batches', 'courses'):
            self.assertEqual(self.call(students, 'get', path).status_code, 200, path)
        expenses = self.person('expenses.view')
        self.assertEqual(self.call(expenses, 'get', 'branches').status_code, 200)

        # and only those lists
        for path in ('staff', 'roles', 'staff-setup/job-titles', 'course-categories'):
            self.assertEqual(self.call(students, 'get', path).status_code, 403, path)
        for path in ('batches', 'courses', 'staff', 'students'):
            self.assertEqual(self.call(expenses, 'get', path).status_code, 403, path)

    def test_me_lists_permissions(self):
        data = self.call(self.person('branches.view'), 'get', 'auth/me').json()['data']
        self.assertEqual((data['role'], data['permissions']), ('Role 1', ['branches.view']))
        data = self.call(self.owner, 'get', 'auth/me').json()['data']
        self.assertIn('roles.delete', data['permissions'])

    def test_manage_roles(self):
        res = self.call(self.owner, 'post', 'roles', name='Tutor', permissions=['batches.edit'])
        data = res.json()['data']
        self.assertEqual(data['permissions'], ['batches.edit'])
        res = self.call(self.owner, 'put', f"roles/{data['id']}", name='Tutor', permissions=['batches.view'])
        self.assertEqual(res.json()['data']['permissions'], ['batches.view'])
        self.assertEqual(self.call(self.owner, 'post', 'roles', name='TUTOR').status_code, 400)

        User.objects.create_user('t@example.com', 'T', PASSWORD, role_id=data['id'])
        self.assertEqual(self.call(self.owner, 'get', 'roles').json()['data'][0]['user_count'], 1)
        self.assertEqual(self.call(self.owner, 'delete', f"roles/{data['id']}").status_code, 400)
        User.objects.filter(email='t@example.com').delete()
        self.assertEqual(self.call(self.owner, 'delete', f"roles/{data['id']}").status_code, 200)

    def test_custom_permission(self):
        # one added in Django admin can be given like any other
        Permission.objects.create(code='reports.export', name='Export', module='Reports')
        codes = [p['code'] for p in self.call(self.owner, 'get', 'roles/permissions').json()['data']]
        self.assertIn('reports.export', codes)
        self.assertTrue(self.person('reports.export').can('reports.export'))
        # seeding again adds nothing
        count = Permission.objects.count()
        call_command('seed_permissions', stdout=StringIO())
        self.assertEqual(Permission.objects.count(), count)

    def test_nobody_can_raise_their_own_access(self):
        manager = self.person('roles.view', 'roles.add', 'roles.edit', 'roles.delete')
        boss = self.person('staff.view', 'roles.view').role
        small = self.role('Small', 'roles.view')

        def status(method, path, **body):
            return self.call(manager, method, path, **body).status_code

        self.assertEqual(status('post', 'roles', name='Big', permissions=['staff.view']), 403)
        for role in (manager.role, small):
            self.assertEqual(status('put', f'roles/{role.pk}', name='Big', permissions=['staff.view']), 403)
        self.assertEqual(status('put', f'roles/{boss.pk}', name='Boss', permissions=[]), 403)
        self.assertEqual(status('delete', f'roles/{boss.pk}'), 403)
        self.assertEqual(status('put', f'roles/{small.pk}', name='Tiny', permissions=['roles.view']), 200)
