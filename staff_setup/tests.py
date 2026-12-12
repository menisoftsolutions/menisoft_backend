from django.test import TestCase
from ninja_jwt.tokens import RefreshToken

from accounts.models import User
from staff_setup.models import JobTitle, WorkType


class StaffSetupApiTests(TestCase):
    def setUp(self):
        user = User.objects.create_superuser('admin@example.com', 'Admin', 'Secret-pass-123')
        token = RefreshToken.for_user(user).access_token
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {token}'}

    def call(self, method, path, **body):
        return getattr(self.client, method)(
            f'/api/v1/staff-setup{path}', data=body, content_type='application/json', **self.auth)

    def test_defaults_are_seeded(self):
        self.assertIn('Software Developer', JobTitle.objects.values_list('name', flat=True))
        self.assertEqual(sorted(WorkType.objects.values_list('name', flat=True)), ['Full Time', 'Part Time', 'Work from home'])

    def test_needs_sign_in(self):
        self.assertEqual(self.client.get('/api/v1/staff-setup/job-titles').status_code, 401)

    def test_job_title_crud(self):
        res = self.call('post', '/job-titles', name='Yoga Trainer', description='Weekend yoga')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()['message'], 'Designation created.')
        item_id = res.json()['data']['id']

        res = self.call('patch', f'/job-titles/{item_id}', is_active=False)
        self.assertFalse(res.json()['data']['is_active'])

        names = [i['name'] for i in self.call('get', '/job-titles?active=true').json()['data']]
        self.assertNotIn('Yoga Trainer', names)

        self.assertEqual(self.call('delete', f'/job-titles/{item_id}').status_code, 200)
        self.assertFalse(JobTitle.objects.filter(pk=item_id).exists())

    def test_work_type_crud(self):
        res = self.call('post', '/work-types', name='Contract', description='Fixed term')
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.json()['message'], 'Work type created.')
        item_id = res.json()['data']['id']

        res = self.call('patch', f'/work-types/{item_id}', name='Contract Basis', is_active=False)
        self.assertEqual(res.json()['data']['name'], 'Contract Basis')
        self.assertFalse(res.json()['data']['is_active'])

        names = [i['name'] for i in self.call('get', '/work-types?active=false').json()['data']]
        self.assertEqual(names, ['Contract Basis'])

        res = self.call('delete', f'/work-types/{item_id}')
        self.assertEqual(res.json()['message'], 'Work type deleted.')
        self.assertFalse(WorkType.objects.filter(pk=item_id).exists())

    def test_job_title_name_unique_ignoring_case(self):
        res = self.call('post', '/job-titles', name='software developer')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()['message'], 'A designation with this name already exists.')

        other = JobTitle.objects.get(name='Manager')
        self.assertEqual(self.call('patch', f'/job-titles/{other.pk}', name='SOFTWARE DEVELOPER').status_code, 400)

    def test_work_type_name_unique_ignoring_case(self):
        res = self.call('post', '/work-types', name='full time')
        self.assertEqual(res.status_code, 400)
        self.assertEqual(res.json()['message'], 'A work type with this name already exists.')

        other = WorkType.objects.get(name='Part Time')
        res = self.call('patch', f'/work-types/{other.pk}', name='FULL TIME')
        self.assertEqual(res.status_code, 400)

    def test_validation_and_missing(self):
        self.assertEqual(self.call('post', '/work-types', name='X').status_code, 422)
        self.assertEqual(self.call('patch', '/work-types/999', name='Contract').status_code, 404)
        self.assertEqual(self.call('delete', '/job-titles/999').status_code, 404)

    def test_lists_search_and_page(self):
        for path in ('/job-titles', '/work-types'):
            self.call('post', path, name='Zumba One', description='Salsa')
            self.call('post', path, name='Zumba Two', is_active=False)

            body = self.call('get', f'{path}?search=zumba&page=2&page_size=1').json()
            self.assertEqual([i['name'] for i in body['data']], ['Zumba Two'])
            self.assertEqual(body['meta']['total'], 2)

            body = self.call('get', f'{path}?search=salsa&active=true&page=1').json()
            self.assertEqual([i['name'] for i in body['data']], ['Zumba One'])

    def test_work_type_rules(self):
        data = self.call('post', '/work-types', name='Remote').json()['data']
        self.assertFalse(data['asks_days'])
        data = self.call('patch', f"/work-types/{data['id']}", asks_days=True).json()['data']
        self.assertTrue(data['asks_days'])
        self.assertNotIn('asks_days', self.call('post', '/job-titles', name='Cook').json()['data'])
