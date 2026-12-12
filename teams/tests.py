import datetime
from io import StringIO

from django.core.cache import cache
from django.core.management import call_command
from django.test import TestCase
from ninja_jwt.tokens import RefreshToken

from accounts.models import Permission, Role, User
from branches.models import Branch
from clients.models import Client, ClientContact
from projects.models import Project
from staff.models import StaffMember
from staff_setup.models import JobTitle, WorkType
from teams.models import Team


class TeamTestCase(TestCase):
    def setUp(self):
        cache.clear()
        call_command('seed_permissions', stdout=StringIO())
        self.admin = User.objects.create_superuser('admin@example.com', 'Admin', 'Secret-pass-123')
        self.as_user(self.admin)
        branch = Branch.objects.create(name='Chennai', code='CHN')
        title, work = JobTitle.objects.get(name='Software Developer'), WorkType.objects.get(name='Full Time')
        self.people = {
            name: StaffMember.objects.create(
                full_name=name, employee_id=f'MENI-00{i}', job_title=title, branch=branch, work_type=work,
                phone=f'900000030{i}', joining_date=datetime.date(2026, 1, 1))
            for i, name in enumerate(['Arun', 'Priya', 'Divya', 'Vignesh'], 1)
        }
        self.client_co = Client.objects.create(name='Galazal', code='CL-001')
        self.sud = Project.objects.create(client=self.client_co, name='Sudar Academy', key='SUD', kinds=['website'])
        self.pav = Project.objects.create(client=self.client_co, name='Paavai Foundation', key='PAV', kinds=['website'])

    def as_user(self, user):
        self.auth = {'HTTP_AUTHORIZATION': f'Bearer {RefreshToken.for_user(user).access_token}'}

    def call(self, method, path, **body):
        return getattr(self.client, method)(f'/api/v1/{path}', data=body, content_type='application/json', **self.auth)

    def ids(self, *names):
        return [self.people[name].pk for name in names]


class TeamTests(TeamTestCase):
    def test_team_crud(self):
        res = self.call('post', 'teams', name='Development', lead_id=self.people['Arun'].pk, member_ids=self.ids('Priya'))
        team = res.json()['data']
        # the lead is always one of the team
        self.assertEqual(sorted(m['full_name'] for m in team['members']), ['Arun', 'Priya'])
        self.assertEqual(self.call('post', 'teams', name='development').status_code, 400)
        res = self.call('patch', f"teams/{team['id']}", member_ids=self.ids('Priya', 'Vignesh'), lead_id=None)
        self.assertEqual(sorted(m['full_name'] for m in res.json()['data']['members']), ['Priya', 'Vignesh'])
        self.assertIsNone(res.json()['data']['lead'])
        self.assertEqual(self.call('delete', f"teams/{team['id']}").status_code, 200)

    def test_someone_may_be_in_two_teams(self):
        self.call('post', 'teams', name='Development', member_ids=self.ids('Vignesh'))
        self.call('post', 'teams', name='Design', member_ids=self.ids('Vignesh'))
        self.assertEqual(self.people['Vignesh'].teams.count(), 2)



class LeadSeesOwnTeamsTests(TeamTestCase):
    """Without teams.view, a team lead sees only the teams they lead."""

    def setUp(self):
        super().setUp()
        self.call('post', 'teams', name='Web', lead_id=self.people['Arun'].pk, member_ids=self.ids('Priya'))
        self.call('post', 'teams', name='Mobile', lead_id=self.people['Divya'].pk, member_ids=self.ids('Vignesh'))
        user = User.objects.create_user(
            'arun@example.com', 'Arun', 'Secret-pass-123', phone_number='9000000301', role=Role.objects.create(name='None'))
        StaffMember.objects.filter(pk=self.people['Arun'].pk).update(user=user)
        self.as_user(user)

    def test_lead_sees_their_team_only(self):
        res = self.call('get', 'teams')
        self.assertEqual(res.status_code, 200)
        self.assertEqual([t['name'] for t in res.json()['data']], ['Web'])
        self.assertEqual(self.call('post', 'teams', name='Mine').status_code, 403)

    def test_member_who_leads_nothing_is_refused(self):
        user = User.objects.create_user('priya@example.com', 'Priya', 'Secret-pass-123', phone_number='9000000302')
        StaffMember.objects.filter(pk=self.people['Priya'].pk).update(user=user)
        self.as_user(user)
        self.assertEqual(self.call('get', 'teams').status_code, 403)

    def test_lead_with_edit_and_delete_changes_their_team_only(self):
        Role.objects.get(name='None').permissions.set(Permission.objects.filter(code__in=['teams.edit', 'teams.delete']))
        web, mobile = Team.objects.get(name='Web'), Team.objects.get(name='Mobile')
        self.assertEqual(self.call('patch', f'teams/{web.pk}', name='Website').status_code, 200)
        self.assertEqual(self.call('patch', f'teams/{mobile.pk}', name='Apps').status_code, 404)
        self.assertEqual(self.call('delete', f'teams/{mobile.pk}').status_code, 404)
        # nobody from outside, which would open their records
        self.assertEqual(self.call('patch', f'teams/{web.pk}', member_ids=self.ids('Priya', 'Divya')).status_code, 400)
        self.assertEqual(self.call('patch', f'teams/{web.pk}', lead_id=self.people['Divya'].pk).status_code, 400)
        self.assertEqual(self.call('patch', f'teams/{web.pk}', member_ids=self.ids('Arun', 'Priya')).status_code, 200)
        self.assertEqual(self.call('delete', f'teams/{web.pk}').status_code, 200)

    def test_who_staffs_projects_picks_from_all_but_lists_only_their_own(self):
        role = Role.objects.get(name='None')
        role.permissions.set(Permission.objects.filter(code='projects.team'))
        self.assertEqual([t['name'] for t in self.call('get', 'teams').json()['data']], ['Web'])
        self.assertEqual([t['name'] for t in self.call('get', 'teams/choices').json()['data']], ['Mobile', 'Web'])


class ProjectMemberTests(TeamTestCase):
    def test_add_a_team_then_people(self):
        dev = self.call('post', 'teams', name='Development', member_ids=self.ids('Arun', 'Priya')).json()['data']
        res = self.call('post', f'projects/{self.sud.pk}/members', team_id=dev['id'])
        self.assertEqual(sorted(m['staff']['full_name'] for m in res.json()['data']), ['Arun', 'Priya'])
        self.assertEqual(res.json()['data'][0]['team']['name'], 'Development')

        # adding again changes nobody
        res = self.call('post', f'projects/{self.sud.pk}/members', staff_ids=self.ids('Priya', 'Divya'))
        self.assertEqual(sorted(m['staff']['full_name'] for m in res.json()['data']), ['Arun', 'Divya', 'Priya'])

        self.assertEqual(self.call('post', f'projects/{self.sud.pk}/members').status_code, 400)
        self.assertEqual(self.call('post', f'projects/{self.sud.pk}/members', staff_ids=[999]).status_code, 400)

    def test_one_person_on_two_projects(self):
        for project in (self.sud, self.pav):
            self.call('post', f'projects/{project.pk}/members', staff_ids=self.ids('Priya'))
        res = self.call('get', f"projects/of-staff/{self.people['Priya'].pk}")
        self.assertEqual(sorted(m['project']['key'] for m in res.json()['data']), ['PAV', 'SUD'])
        listed = {p['key']: p['member_count'] for p in self.call('get', 'projects').json()['data']}
        self.assertEqual(listed, {'PAV': 1, 'SUD': 1})

    def test_remove(self):
        member = self.call('post', f'projects/{self.sud.pk}/members', staff_ids=self.ids('Arun')).json()['data'][0]
        self.assertEqual(self.call('delete', f"projects/{self.sud.pk}/members/{member['id']}").status_code, 200)
        self.assertEqual(self.call('get', f'projects/{self.sud.pk}/members').json()['data'], [])

    def test_viewers_cannot_change_the_team(self):
        role = Role.objects.create(name='Viewer')
        role.permissions.set(Permission.objects.filter(code='projects.view'))
        self.as_user(User.objects.create_user('v@example.com', 'V', 'Secret-pass-123', role=role))
        self.assertEqual(self.call('get', f'projects/{self.sud.pk}/members').status_code, 200)
        self.assertEqual(self.call('post', f'projects/{self.sud.pk}/members', staff_ids=self.ids('Arun')).status_code, 403)

    def test_client_sees_names_and_designations_only(self):
        self.call('post', f'projects/{self.sud.pk}/members', staff_ids=self.ids('Arun'))
        contact = ClientContact(client=self.client_co, name='Kumar', phone='9000000201', is_owner=True, can_login=True)
        contact.set_password('Blue-kite-77')
        contact.save()
        token = self.client.post('/api/v1/portal/auth/login', {'email_or_phone': '9000000201', 'password': 'Blue-kite-77'},
                                 content_type='application/json').json()['data']['access_token']
        res = self.client.get(f'/api/v1/portal/projects/{self.sud.pk}', HTTP_AUTHORIZATION=f'Bearer {token}')
        self.assertEqual(res.json()['data']['team'], [{
            'id': self.people['Arun'].pk, 'name': 'Arun', 'designation': 'Software Developer', 'photo': None, 'teams': []}])

    def test_the_project_team_takes_its_own_permission(self):
        team = self.call('post', 'teams', name='Web', member_ids=self.ids('Priya')).json()['data']
        path = f'projects/{self.sud.pk}'
        member = self.call('post', f'{path}/members', staff_ids=self.ids('Arun')).json()['data'][0]
        self.call('post', f'{path}/members', team_id=team['id'], keep_in_sync=True)

        def as_role(*codes):
            role = Role.objects.create(name=codes[-1])
            role.permissions.set(Permission.objects.filter(code__in=codes))
            self.as_user(User.objects.create_user(f'{role.pk}@example.com', 'R', 'Secret-pass-123', role=role))

        as_role('projects.view', 'projects.edit')
        self.assertEqual(self.call('patch', path, name='Sudar').status_code, 200)
        self.assertEqual(self.call('post', f'{path}/members', staff_ids=self.ids('Divya')).status_code, 403)
        self.assertEqual(self.call('delete', f"{path}/members/{member['id']}").status_code, 403)
        self.assertEqual(self.call('delete', f"{path}/teams/{team['id']}").status_code, 403)
        for choices in ('staff/choices', 'teams/choices'):
            self.assertEqual(self.call('get', choices).status_code, 403)

        as_role('projects.view', 'projects.team')
        self.assertEqual(self.call('patch', path, name='Sudar').status_code, 403)
        people = self.call('get', 'staff/choices').json()['data']
        self.assertEqual([p['full_name'] for p in people], ['Arun', 'Divya', 'Priya', 'Vignesh'])
        self.assertEqual(set(people[0]), {'id', 'full_name', 'job_title'})
        self.assertEqual(self.call('post', f'{path}/members', staff_ids=self.ids('Divya')).status_code, 200)
        self.assertEqual(self.call('delete', f"{path}/members/{member['id']}").status_code, 200)
        self.assertEqual(self.call('delete', f"{path}/teams/{team['id']}").status_code, 200)


class KeepInSyncTests(TeamTestCase):
    def setUp(self):
        super().setUp()
        self.dev = self.call('post', 'teams', name='Development', member_ids=self.ids('Arun', 'Priya')).json()['data']

    def names(self, project=None):
        project = project or self.sud
        return sorted(m['staff']['full_name'] for m in self.call('get', f'projects/{project.pk}/members').json()['data'])

    def sync(self, team, project=None):
        project = project or self.sud
        return self.call('post', f'projects/{project.pk}/members', team_id=team['id'], keep_in_sync=True)

    def test_the_project_follows_the_team(self):
        self.sync(self.dev)
        self.assertEqual(self.names(), ['Arun', 'Priya'])
        # joins the team, joins the project
        self.call('patch', f"teams/{self.dev['id']}", member_ids=self.ids('Arun', 'Priya', 'Vignesh'))
        self.assertEqual(self.names(), ['Arun', 'Priya', 'Vignesh'])
        # leaves the team, leaves the project
        self.call('patch', f"teams/{self.dev['id']}", member_ids=self.ids('Arun'))
        self.assertEqual(self.names(), ['Arun'])

    def test_people_added_by_hand_are_never_touched(self):
        self.call('post', f'projects/{self.sud.pk}/members', staff_ids=self.ids('Priya', 'Divya'))
        self.sync(self.dev)
        self.call('patch', f"teams/{self.dev['id']}", member_ids=[])
        self.assertEqual(self.names(), ['Divya', 'Priya'])

    def test_two_synced_teams_share_someone(self):
        design = self.call('post', 'teams', name='Design', member_ids=self.ids('Priya')).json()['data']
        self.sync(self.dev)
        self.sync(design)
        self.call('patch', f"teams/{self.dev['id']}", member_ids=self.ids('Arun'))
        # still in Design, which is synced too
        self.assertEqual(self.names(), ['Arun', 'Priya'])

    def test_a_synced_member_is_removed_through_the_team(self):
        members = self.sync(self.dev).json()['data']
        res = self.call('delete', f"projects/{self.sud.pk}/members/{members[0]['id']}")
        self.assertEqual(res.status_code, 400)
        self.assertIn('kept in sync', res.json()['message'])

    def test_stop_syncing_keeps_everyone(self):
        self.sync(self.dev)
        self.assertEqual([t['team']['name'] for t in self.call('get', f'projects/{self.sud.pk}/teams').json()['data']],
                         ['Development'])
        res = self.call('delete', f"projects/{self.sud.pk}/teams/{self.dev['id']}")
        self.assertTrue(all(not m['via_sync'] for m in res.json()['data']))
        # no longer follows the team
        self.call('patch', f"teams/{self.dev['id']}", member_ids=self.ids('Vignesh'))
        self.assertEqual(self.names(), ['Arun', 'Priya'])
        self.assertEqual(self.call('get', f'projects/{self.sud.pk}/teams').json()['data'], [])

    def test_one_team_synced_to_many_projects(self):
        self.sync(self.dev)
        self.sync(self.dev, self.pav)
        self.call('patch', f"teams/{self.dev['id']}", member_ids=self.ids('Arun', 'Priya', 'Divya'))
        self.assertEqual(self.names(self.sud), self.names(self.pav))
        self.assertIn('Divya', self.names(self.pav))

    def test_deleting_the_team_keeps_people_on_projects(self):
        self.sync(self.dev)
        self.call('delete', f"teams/{self.dev['id']}")
        self.assertEqual(self.names(), ['Arun', 'Priya'])

    def test_only_a_team_can_be_synced(self):
        res = self.call('post', f'projects/{self.sud.pk}/members', staff_ids=self.ids('Arun'), keep_in_sync=True)
        self.assertEqual(res.status_code, 400)

    def test_stopping_two_teams_that_share_someone(self):
        design = self.call('post', 'teams', name='Design', member_ids=self.ids('Priya')).json()['data']
        self.sync(self.dev)
        self.sync(design)
        for team in (self.dev, design):
            self.call('delete', f"projects/{self.sud.pk}/teams/{team['id']}")
        members = self.call('get', f'projects/{self.sud.pk}/members').json()['data']
        # nobody is left marked as synced with nothing synced, so everyone can be removed by hand
        self.assertTrue(all(not m['via_sync'] for m in members))
        priya = next(m for m in members if m['staff']['full_name'] == 'Priya')
        self.assertEqual(self.call('delete', f"projects/{self.sud.pk}/members/{priya['id']}").status_code, 200)

    def test_a_shared_member_moves_to_the_team_still_synced(self):
        design = self.call('post', 'teams', name='Design', member_ids=self.ids('Priya')).json()['data']
        self.sync(self.dev)
        self.sync(design)
        self.call('delete', f"projects/{self.sud.pk}/teams/{self.dev['id']}")
        priya = next(m for m in self.call('get', f'projects/{self.sud.pk}/members').json()['data']
                     if m['staff']['full_name'] == 'Priya')
        self.assertEqual((priya['via_sync'], priya['team']['name']), (True, 'Design'))


class MyProjectsTests(TeamTestCase):
    def setUp(self):
        super().setUp()
        self.call('post', f'projects/{self.sud.pk}/members', staff_ids=self.ids('Arun'))
        # Arun signs in with a role that has no project permission at all
        role = Role.objects.create(name='Employee')
        arun = self.people['Arun']
        arun.user = User.objects.create_user('arun@example.com', 'Arun', 'Secret-pass-123', role=role)
        arun.save()
        self.as_user(arun.user)

    def test_sees_and_opens_only_their_projects(self):
        self.assertEqual([p['key'] for p in self.call('get', 'projects/mine').json()['data']], ['SUD'])
        self.assertEqual(self.call('get', f'projects/{self.sud.pk}').status_code, 200)
        self.assertEqual(self.call('get', f'projects/{self.sud.pk}/members').status_code, 200)
        for path in (f'projects/{self.pav.pk}', f'projects/{self.pav.pk}/members', 'projects'):
            self.assertEqual(self.call('get', path).status_code, 403, path)

    def test_cannot_change_a_project_they_are_on(self):
        self.assertEqual(self.call('post', f'projects/{self.sud.pk}/members', staff_ids=self.ids('Priya')).status_code, 403)
        self.assertEqual(self.call('patch', f'projects/{self.sud.pk}', name='Mine now').status_code, 403)

    def test_someone_without_a_staff_record_has_none(self):
        self.as_user(User.objects.create_user('x@example.com', 'X', 'Secret-pass-123'))
        self.assertEqual(self.call('get', 'projects/mine').json()['data'], [])

    def test_managers_still_see_everything(self):
        self.as_user(self.admin)
        self.assertEqual(self.call('get', f'projects/{self.pav.pk}').status_code, 200)
        self.assertEqual(self.call('get', 'projects/mine').json()['data'], [])


class TeamLeadAttendanceTests(TeamTestCase):
    """A team lead sees their teams' attendance without any attendance permission; HR sees everyone's."""

    def setUp(self):
        super().setUp()
        lead = self.people['Arun']
        lead.user = User.objects.create_user('arun@example.com', 'Arun', 'Secret-pass-123', role=Role.objects.create(name='TL'))
        lead.save()
        design = self.call('post', 'teams', name='Design', lead_id=lead.pk, member_ids=self.ids('Priya')).json()['data']
        self.call('post', 'teams', name='Media', member_ids=self.ids('Divya')).json()
        self.design = design
        self.as_user(lead.user)

    def names(self, query=''):
        return sorted(s['full_name'] for s in self.call('get', f'attendance{query}').json()['data'])

    def test_sees_only_their_team(self):
        self.assertEqual(self.names(), ['Priya'])
        self.assertEqual([t['name'] for t in self.call('get', 'attendance/teams').json()['data']], ['Design'])
        self.assertEqual(self.call('get', f"attendance/month/{self.people['Divya'].pk}?year=2026&month=12").status_code, 404)
        self.assertEqual(self.call('get', f"attendance/month/{self.people['Priya'].pk}?year=2026&month=12").status_code, 200)

    def test_cannot_correct_attendance(self):
        res = self.call('put', f"attendance/{self.people['Priya'].pk}/2026-12-01", status='present')
        self.assertEqual(res.status_code, 403)

    def test_hr_sees_everyone_and_filters_by_team(self):
        self.as_user(self.admin)
        self.assertEqual(self.names(), ['Arun', 'Divya', 'Priya', 'Vignesh'])
        self.assertEqual(self.names(f"?team={self.design['id']}"), ['Arun', 'Priya'])

    def test_someone_who_leads_nothing_sees_nothing(self):
        self.as_user(User.objects.create_user('x@example.com', 'X', 'Secret-pass-123'))
        self.assertEqual(self.call('get', 'attendance').status_code, 403)
