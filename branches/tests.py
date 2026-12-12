import io
import json
from unittest.mock import patch
from urllib.error import URLError

from django.test import TestCase
from ninja_jwt.tokens import RefreshToken

from accounts.models import Permission, Role, User
from branches.models import Branch


class BranchApiTests(TestCase):
    def setUp(self):
        user = User.objects.create_superuser('admin@example.com', 'Admin', 'Secret-pass-123')
        token = RefreshToken.for_user(user).access_token
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {token}'}

    def call(self, method, path='', **body):
        return getattr(self.client, method)(
            f'/api/v1/branches{path}', data=body, content_type='application/json', **self.auth)

    def test_needs_sign_in(self):
        res = self.client.get('/api/v1/branches')
        self.assertEqual(res.status_code, 401)
        self.assertFalse(res.json()['success'])

    def test_each_action_takes_its_own_permission(self):
        branch = Branch.objects.create(name='Chennai', code='CHN', phone='9000000001')
        calls = {
            'branches.view': ('get', '', {}),
            'branches.add': ('post', '', {'name': 'Erode', 'code': 'ERD'}),
            'branches.edit': ('patch', f'/{branch.pk}', {'name': 'Chennai HQ'}),
            'branches.delete': ('delete', f'/{branch.pk}', {}),
        }
        for held in [*calls, 'staff.view', 'staff.edit', 'attendance.view', 'holidays.view']:
            role = Role.objects.create(name=held)
            role.permissions.add(Permission.objects.get_or_create(code=held, defaults={'name': held, 'module': 'M'})[0])
            user = User.objects.create_user(f'{held}@example.com', held, 'Secret-pass-123', role=role)
            self.auth = {'HTTP_AUTHORIZATION': f'Bearer {RefreshToken.for_user(user).access_token}'}
            # the names, for those whose filters and forms need them
            choices = self.call('get', '/choices')
            if held in ('branches.view', 'staff.view', 'staff.edit', 'attendance.view'):
                self.assertEqual(set(choices.json()['data'][0]), {'id', 'name', 'is_active'})
            else:
                self.assertEqual(choices.status_code, 403, held)
            for code, (method, path, body) in calls.items():
                status = self.call(method, path, **body).status_code
                (self.assertLess if code == held else self.assertEqual)(status, 300 if code == held else 403, (held, code))

    def test_create_list_update_delete(self):
        res = self.call('post', name='Erode', code='ERD', email='erode@example.com')
        self.assertEqual(res.status_code, 201)
        branch_id = res.json()['data']['id']

        res = self.call('get')
        self.assertEqual([b['code'] for b in res.json()['data']], ['ERD'])

        res = self.call('patch', f'/{branch_id}', is_active=False)
        self.assertFalse(res.json()['data']['is_active'])

        res = self.call('delete', f'/{branch_id}')
        self.assertEqual(res.status_code, 200)
        self.assertFalse(Branch.objects.exists())

    def test_code_is_unique_ignoring_case(self):
        self.call('post', name='Erode', code='ERD')
        res = self.call('post', name='Erode Two', code='erd')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()['message'], 'A branch with this code already exists.')

    def test_rejects_bad_email_and_short_name(self):
        res = self.call('post', name='E', code='X', email='nope')
        self.assertEqual(res.status_code, 422)
        self.assertFalse(res.json()['success'])

    def test_phone_must_be_ten_digits(self):
        for phone in ('12345', '98765abcde', '0000000000', '987654321012345'):
            res = self.call('post', name='Erode', code='ERD', phone=phone)
            self.assertEqual(res.status_code, 422, phone)

    def test_phone_is_saved_as_ten_digits(self):
        for i, phone in enumerate(('+91 98765 43210', '098765-43210', '9876543210')):
            res = self.call('post', name='Erode', code=f'E{i}', phone=phone)
            self.assertEqual(res.json()['data']['phone'], '9876543210')

    def test_phone_may_be_empty(self):
        self.assertEqual(self.call('post', name='Erode', code='ERD', phone='').status_code, 201)

    def test_missing_branch(self):
        self.assertEqual(self.call('patch', '/999', name='Nope').status_code, 404)
        self.assertEqual(self.call('delete', '/999').status_code, 404)

    def test_list_pages(self):
        for i in range(12):
            Branch.objects.create(name=f'Branch {i:02}', code=f'B{i:02}', is_active=i > 2)

        body = self.call('get', '?page=2').json()
        self.assertEqual([b['code'] for b in body['data']], ['B10', 'B11'])
        self.assertEqual(body['meta'], {
            'page': 2, 'page_size': 10, 'total_pages': 2, 'total': 12,
            'all_count': 12, 'active_count': 9, 'inactive_count': 3})

        # a page past the end gives the last one
        self.assertEqual(self.call('get', '?page=9').json()['meta']['page'], 2)
        self.assertEqual(len(self.call('get', '?page=1&page_size=5').json()['data']), 5)
        # no page: everything, for dropdowns
        self.assertEqual(len(self.call('get').json()['data']), 12)
        self.assertEqual(self.call('get', '?page=0').status_code, 422)
        self.assertEqual(self.call('get', '?page=1&page_size=101').status_code, 422)

    def test_list_search_and_filter(self):
        Branch.objects.create(name='Erode', code='ERD', phone='9876543210')
        Branch.objects.create(name='Salem', code='SLM', email='erode@example.com', is_active=False)
        Branch.objects.create(name='Trichy', code='TRY')

        def names(query):
            return [b['name'] for b in self.call('get', query).json()['data']]

        self.assertEqual(names('?search=%20eroDE%20&page=1'), ['Erode', 'Salem'])
        self.assertEqual(names('?search=98765'), ['Erode'])
        self.assertEqual(names('?search=erode&active=false'), ['Salem'])
        self.assertEqual(names('?active=true'), ['Erode', 'Trichy'])

        body = self.call('get', '?search=nothing&page=1').json()
        self.assertEqual(body['data'], [])
        self.assertEqual((body['meta']['total'], body['meta']['all_count']), (0, 3))

    def test_location(self):
        data = self.call('post', name='Erode', code='ERD', latitude=11.341, longitude=77.7172).json()['data']
        self.assertEqual((data['latitude'], data['longitude'], data['radius_m']), (11.341, 77.7172, 150))

        self.assertEqual(self.call('patch', f"/{data['id']}", latitude=None).status_code, 400)
        data = self.call('patch', f"/{data['id']}", latitude=None, longitude=None, is_online=True).json()['data']
        self.assertEqual((data['latitude'], data['is_online']), (None, True))

        self.assertEqual(self.call('post', name='Salem', code='S', latitude=11).status_code, 400)
        self.assertEqual(self.call('post', name='Salem', code='S', latitude=91, longitude=0).status_code, 422)
        self.assertEqual(self.call('post', name='Salem', code='S', radius_m=5).status_code, 422)



class AddressLookupTests(TestCase):
    setUp = BranchApiTests.setUp
    call = BranchApiTests.call

    def address(self, query='?latitude=11.341&longitude=77.7172', reply=None, fails=False):
        with patch('branches.geocoding.urlopen') as urlopen:
            if fails:
                urlopen.side_effect = URLError('offline')
            else:
                urlopen.return_value.__enter__.return_value = io.BytesIO(json.dumps(reply).encode())
            return self.call('get', f'/address{query}'), urlopen

    def test_formats_the_address(self):
        res, urlopen = self.address(reply={
            'display_name': 'Perundurai Road, Erode, Tamil Nadu, 638011, India',
            'address': {
                'house_number': '12', 'road': 'Perundurai Road', 'suburb': 'Erode',
                'city': 'Erode', 'state': 'Tamil Nadu', 'postcode': '638011', 'country': 'India',
            },
        })
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['data']['address'], '12, Perundurai Road, Erode, Tamil Nadu 638011')

        sent = urlopen.call_args.args[0]
        self.assertIn('lat=11.341000&lon=77.717200', sent.full_url)
        self.assertTrue(sent.get_header('User-agent').startswith('MenisoftAdmin/'))

    def test_falls_back_to_the_display_name(self):
        res, _ = self.address(reply={'display_name': 'Somewhere', 'address': {}})
        self.assertEqual(res.json()['data']['address'], 'Somewhere')

    def test_nothing_at_this_point(self):
        res, _ = self.address(reply={'error': 'Unable to geocode'})
        self.assertEqual(res.status_code, 404)
        self.assertFalse(res.json()['success'])

    def test_service_down(self):
        with self.assertLogs('branches.geocoding', 'WARNING'):
            res, _ = self.address(fails=True)
        self.assertEqual(res.status_code, 502)
        self.assertEqual(res.json()['message'], 'Could not look up the address right now. Type it in.')

    def test_needs_a_valid_point(self):
        for query in ('?latitude=91&longitude=0', '?latitude=11'):
            res, urlopen = self.address(query, reply={})
            self.assertEqual(res.status_code, 422, query)
            urlopen.assert_not_called()
