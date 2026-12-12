from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from ninja_jwt.tokens import RefreshToken

from accounts.models import Permission, Role, User
from clients.models import Client, ClientContact
from projects.models import Project

PASSWORD = 'Blue-kite-77'


class ClientTestCase(TestCase):
    def setUp(self):
        cache.clear()
        call_command('seed_permissions', stdout=StringIO())
        self.owner = User.objects.create_superuser('admin@example.com', 'Admin', 'Secret-pass-123')
        self.as_user(self.owner)

    def as_user(self, user):
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {RefreshToken.for_user(user).access_token}'}

    def as_role(self, *codes):
        role = Role.objects.create(name=f'R{Role.objects.count()}')
        role.permissions.set(Permission.objects.filter(code__in=codes))
        self.as_user(User.objects.create_user(f'r{role.pk}@example.com', 'R', 'Secret-pass-123', role=role))

    def call(self, method, path, **body):
        return getattr(self.client, method)(f'/api/v1/{path}', data=body, content_type='application/json', **self.auth)

    def karthik(self):
        """The scenario: one client, two projects, an owner and people given one project each."""
        client = self.call('post', 'clients', name='Karthik Enterprises', code='CL-001').json()['data']
        a = self.call('post', 'projects', client_id=client['id'], name='Restaurant website', key='kav', kinds=['website', 'mobile_app', 'website']).json()['data']
        b = self.call('post', 'projects', client_id=client['id'], name='Billing app', key='BIL').json()['data']
        people = {}
        for name, email, owner, projects in [
            ('Karthik', 'karthik@example.com', True, []),
            ('Ramesh', 'ramesh@example.com', False, [a['id']]),
            ('Vinoth', 'vinoth@example.com', False, [b['id']]),
        ]:
            res = self.call('post', f"clients/{client['id']}/contacts", name=name, email=email, is_owner=owner,
                            project_ids=projects, can_login=True, password=PASSWORD)
            self.assertEqual(res.status_code, 201, res.content)
            people[name] = res.json()['data']
        return client, a, b, people


class ClientAdminTests(ClientTestCase):
    def test_client_crud_and_next_code(self):
        self.assertEqual(self.call('get', 'clients/next-code').json()['data'], 'CL-001')
        client = self.call('post', 'clients', name='Kaveri Foods', code='CL-007', gst_number='33abcde1234f1z5').json()['data']
        self.assertEqual(client['gst_number'], '33ABCDE1234F1Z5')
        self.assertEqual(self.call('get', 'clients/next-code').json()['data'], 'CL-008')
        self.assertEqual(self.call('post', 'clients', name='Other', code='cl-007').status_code, 400)
        res = self.call('patch', f"clients/{client['id']}", city='Chennai', is_active=False)
        self.assertEqual((res.json()['data']['city'], res.json()['data']['is_active']), ('Chennai', False))
        self.assertEqual(self.call('delete', f"clients/{client['id']}").status_code, 200)

    def test_client_with_projects_cannot_be_deleted(self):
        client, *_ = self.karthik()
        self.assertEqual(self.call('delete', f"clients/{client['id']}").status_code, 400)

    def test_project_rules(self):
        client, a, b, people = self.karthik()
        self.assertEqual(a['key'], 'KAV')
        # several types, each once
        self.assertEqual(a['kinds'], ['website', 'mobile_app'])
        self.assertEqual(self.call('patch', f"projects/{a['id']}", kinds=[]).status_code, 422)
        for bad in ('K', '1AB', 'TOO-LONG-KEY'):
            self.assertEqual(self.call('post', 'projects', client_id=client['id'], name='Extra', key=bad).status_code, 422)
        self.assertEqual(self.call('post', 'projects', client_id=client['id'], name='Extra', key='kav').status_code, 400)
        res = self.call('patch', f"projects/{a['id']}", start_date='2026-12-10', deadline='2026-12-01')
        self.assertEqual(res.status_code, 400)
        # the portal people who see it: the owner and those given it
        names = sorted(c['name'] for c in self.call('get', f"projects/{a['id']}").json()['data']['contacts'])
        self.assertEqual(names, ['Karthik', 'Ramesh'])
        listed = self.call('get', f"projects?client={client['id']}&search=bil").json()['data']
        self.assertEqual([p['key'] for p in listed], ['BIL'])

    def test_login_rules(self):
        client = self.call('post', 'clients', name='Acme', code='CL-002').json()['data']
        path = f"clients/{client['id']}/contacts"
        self.assertEqual(self.call('post', path, name='No way in', can_login=True, password=PASSWORD).status_code, 400)
        self.assertEqual(self.call('post', path, name='No pass', email='a@example.com', can_login=True).status_code, 400)
        self.assertEqual(self.call('post', path, name='Weak', email='a@example.com', can_login=True, password='123').status_code, 400)
        contact = self.call('post', path, name='Asha', phone='+91 90000 11111', can_login=True, password=PASSWORD).json()['data']
        self.assertEqual((contact['phone'], contact['has_password']), ('9000011111', True))
        # one email or number signs in one person, across every client
        other = self.call('post', 'clients', name='Beta', code='CL-003').json()['data']
        self.assertEqual(self.call('post', f"clients/{other['id']}/contacts", name='Xavier', phone='9000011111').status_code, 400)
        # only this client's projects can be given
        foreign = self.call('post', 'projects', client_id=other['id'], name='Theirs', key='THR').json()['data']
        self.assertEqual(self.call('patch', f"{path}/{contact['id']}", project_ids=[foreign['id']]).status_code, 400)

    def test_people_and_logins_take_their_own_permission(self):
        client = self.call('post', 'clients', name='Acme', code='CL-002').json()['data']
        path = f"clients/{client['id']}/contacts"
        login = {'name': 'With login', 'email': 'l@example.com', 'can_login': True, 'password': PASSWORD}
        person = self.call('post', path, name='Asha', email='a@example.com').json()['data']
        one = f"{path}/{person['id']}"
        self.as_role('clients.view', 'clients.edit', 'clients.delete')
        self.assertEqual(self.call('get', path).status_code, 200)
        self.assertEqual(self.call('post', path, **login).status_code, 403)
        self.assertEqual(self.call('post', path, name='Plain contact').status_code, 403)
        self.assertEqual(self.call('patch', one, is_owner=True).status_code, 403)
        self.assertEqual(self.call('delete', one).status_code, 403)
        self.as_role('clients.view', 'clients.login')
        self.assertEqual(self.call('post', path, **login).status_code, 201)
        self.assertEqual(self.call('patch', one, is_owner=True).status_code, 200)
        self.assertEqual(self.call('delete', one).status_code, 200)

    def test_needs_permission(self):
        self.as_role('staff.view')
        for path in ('clients', 'projects', 'clients/next-code'):
            self.assertEqual(self.call('get', path).status_code, 403, path)


class PortalTests(ClientTestCase):
    def portal(self, method, path, token=None, **body):
        headers = {'HTTP_AUTHORIZATION': f'Bearer {token}'} if token else {}
        return getattr(self.client, method)(f'/api/v1/portal/{path}', data=body, content_type='application/json', **headers)

    def sign_in(self, login, password=PASSWORD):
        return self.portal('post', 'auth/login', email_or_phone=login, password=password)

    def test_each_person_sees_their_projects(self):
        client, a, b, _ = self.karthik()
        seen = {}
        for name in ('karthik', 'ramesh', 'vinoth'):
            token = self.sign_in(f'{name}@example.com').json()['data']['access_token']
            me = self.portal('get', 'me', token).json()['data']
            seen[name] = sorted(p['key'] for p in me['projects'])
            self.assertEqual(me['client']['code'], 'CL-001')
        self.assertEqual(seen, {'karthik': ['BIL', 'KAV'], 'ramesh': ['KAV'], 'vinoth': ['BIL']})

        ramesh = self.sign_in('Ramesh@example.com').json()['data']['access_token']
        self.assertEqual(self.portal('get', f"projects/{a['id']}", ramesh).status_code, 200)
        self.assertEqual(self.portal('get', f"projects/{b['id']}", ramesh).status_code, 404)

        # a new project reaches the owner by itself, and nobody else
        new = self.call('post', 'projects', client_id=client['id'], name='CRM', key='CRM').json()['data']
        karthik = self.sign_in('karthik@example.com').json()['data']['access_token']
        self.assertEqual(self.portal('get', f"projects/{new['id']}", karthik).status_code, 200)
        self.assertEqual(self.portal('get', f"projects/{new['id']}", ramesh).status_code, 404)

    def test_wrong_password_and_switched_off_logins(self):
        client, _, _, people = self.karthik()
        self.assertEqual(self.sign_in('ramesh@example.com', 'nope').status_code, 401)
        self.assertEqual(self.sign_in('nobody@example.com').status_code, 401)

        token = self.sign_in('ramesh@example.com').json()['data']['access_token']
        self.call('patch', f"clients/{client['id']}/contacts/{people['Ramesh']['id']}", can_login=False)
        self.assertEqual(self.portal('get', 'me', token).status_code, 401)
        self.assertEqual(self.sign_in('ramesh@example.com').status_code, 401)

        token = self.sign_in('vinoth@example.com').json()['data']['access_token']
        self.call('patch', f"clients/{client['id']}", is_active=False)
        self.assertEqual(self.portal('get', 'me', token).status_code, 401)

    def test_refresh_rotates_and_logout_ends(self):
        self.karthik()
        tokens = self.sign_in('karthik@example.com').json()['data']
        res = self.portal('post', 'auth/refresh', refresh_token=tokens['refresh_token'])
        self.assertEqual(res.status_code, 200)
        self.assertEqual(self.portal('post', 'auth/refresh', refresh_token=tokens['refresh_token']).status_code, 401)
        fresh = res.json()['data']['refresh_token']
        self.portal('post', 'auth/logout', refresh_token=fresh)
        self.assertEqual(self.portal('post', 'auth/refresh', refresh_token=fresh).status_code, 401)

    def test_staff_and_client_tokens_do_not_cross(self):
        self.karthik()
        client_tokens = self.sign_in('karthik@example.com').json()['data']
        # a client's token opens nothing in the dashboard
        res = self.client.get('/api/v1/clients', HTTP_AUTHORIZATION=f"Bearer {client_tokens['access_token']}")
        self.assertEqual(res.status_code, 401)
        res = self.client.post('/api/v1/auth/refresh', {'refresh_token': client_tokens['refresh_token']},
                               content_type='application/json')
        self.assertEqual(res.status_code, 401)
        # and a staff token opens nothing in the portal
        staff = str(RefreshToken.for_user(self.owner).access_token)
        self.assertEqual(self.portal('get', 'me', staff).status_code, 401)

    def test_change_password(self):
        self.karthik()
        token = self.sign_in('karthik@example.com').json()['data']['access_token']
        self.assertEqual(self.portal('post', 'change-password', token, current_password='bad',
                                     new_password='Green-kite-88', confirm_password='Green-kite-88').status_code, 400)
        self.assertEqual(self.portal('post', 'change-password', token, current_password=PASSWORD,
                                     new_password='Green-kite-88', confirm_password='Green-kite-88').status_code, 200)
        self.assertEqual(self.sign_in('karthik@example.com', 'Green-kite-88').status_code, 200)
        self.assertTrue(ClientContact.objects.get(email='karthik@example.com').last_login)
