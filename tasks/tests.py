import datetime
import shutil
import tempfile
from io import BytesIO, StringIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.utils import timezone
from ninja_jwt.tokens import RefreshToken
from PIL import Image

from accounts.models import Permission, Role, User
from branches.models import Branch
from clients.models import Client, ClientContact
from clients.portal_auth import tokens_for
from notifications.models import Notification
from projects.models import Project, ProjectMember
from staff.models import StaffMember
from staff_setup.models import JobTitle, WorkType
from tasks.models import Task, TaskComment, TaskFile
from teams.models import Team

PRIVATE = tempfile.mkdtemp()


@override_settings(PRIVATE_MEDIA_ROOT=PRIVATE)
class TaskTestCase(TestCase):
    """Sudar: Manoj runs it, Toki (leading Priya's team), Priya and Arun are on it; Meena is not."""

    @classmethod
    def tearDownClass(cls):
        super().tearDownClass()
        shutil.rmtree(PRIVATE, ignore_errors=True)

    def setUp(self):
        call_command('seed_permissions', stdout=StringIO())
        self.branch = Branch.objects.create(name='Chennai', code='CHN')
        self.manoj, self.toki, self.priya, self.arun, self.meena = (
            self.person(name) for name in ('Manoj', 'Toki', 'Priya', 'Arun', 'Meena'))
        client = Client.objects.create(name='Galazal', code='CL-001')
        self.sud = Project.objects.create(client=client, name='Sudar', key='SUD', kinds=['website'], lead=self.manoj)
        self.pav = Project.objects.create(client=client, name='Paavai', key='PAV', kinds=['website'])
        for staff in (self.toki, self.priya, self.arun):
            ProjectMember.objects.create(project=self.sud, staff=staff)
        ProjectMember.objects.create(project=self.pav, staff=self.meena)
        Team.objects.create(name='Web', lead=self.toki).members.set([self.toki, self.priya])

    def person(self, name):
        n = StaffMember.objects.count() + 1
        user = User.objects.create_user(
            f'{name}@example.com', name, 'Secret-pass-123', role=Role.objects.create(name=f'{name} role'))
        return StaffMember.objects.create(
            user=user, full_name=name, employee_id=f'M-{n}', phone=f'900000000{n}', email=f'{name}@example.com',
            job_title=JobTitle.objects.get(name='Software Developer'), branch=self.branch,
            work_type=WorkType.objects.get(name='Full Time'), joining_date=datetime.date(2026, 1, 1))

    def give(self, staff, *codes):
        staff.user.role.permissions.set(Permission.objects.filter(code__in=codes))

    def call(self, staff, method, path='', query='', **body):
        token = RefreshToken.for_user(User.objects.get(pk=staff.user_id)).access_token
        return getattr(self.client, method)(
            f'/api/v1/tasks{path}{query}', data=body or None, content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {token}')

    def add(self, staff=None, **fields):
        res = self.call(staff or self.priya, 'post', **{'project_id': self.sud.pk, 'title': 'Login page', **fields})
        self.assertEqual(res.status_code, 201, res.content)
        return res.json()['data']

    def keys(self, staff, query=''):
        return [t['key'] for t in self.call(staff, 'get', query=query).json()['data']['tasks']]

    def told(self, staff):
        return list(Notification.objects.filter(user=staff.user).values_list('kind', flat=True))


class TaskTests(TaskTestCase):
    def test_numbers_run_by_project_and_are_never_used_again(self):
        self.assertEqual(self.add()['key'], 'SUD-1')
        second = self.add()
        self.assertEqual(second['key'], 'SUD-2')
        self.assertEqual(self.add(self.meena, project_id=self.pav.pk)['key'], 'PAV-1')
        Task.objects.get(pk=second['id']).delete()
        self.assertEqual(self.add()['key'], 'SUD-3')

    def test_each_sees_their_own_a_lead_their_teams_and_the_manager_all(self):
        self.add(self.manoj, title='For Priya', assignee_id=self.priya.pk)
        self.add(self.manoj, title='For Arun', assignee_id=self.arun.pk)
        self.add(self.manoj, title='For nobody yet')
        self.add(self.priya, title='Priya asked Arun', assignee_id=self.arun.pk)
        seen = {staff: sorted(self.keys(staff)) for staff in (self.manoj, self.toki, self.priya, self.arun, self.meena)}
        self.assertEqual(seen, {
            self.manoj: ['SUD-1', 'SUD-2', 'SUD-3', 'SUD-4'],
            # Priya is in his team, Arun is not
            self.toki: ['SUD-1', 'SUD-3'],
            # what she was given, and what she added
            self.priya: ['SUD-1', 'SUD-4'],
            self.arun: ['SUD-2', 'SUD-4'],
            self.meena: []})
        reach = {staff: self.call(staff, 'get', '/projects').json()['data'][0]['reach'] for staff in (self.manoj, self.toki, self.priya)}
        self.assertEqual(reach, {self.manoj: 'all', self.toki: 'team', self.priya: 'own'})

    def test_what_they_do_not_see_is_not_there(self):
        task = self.add(assignee_id=self.priya.pk)
        self.assertEqual(self.call(self.meena, 'get', f'/projects/{self.sud.pk}/people').status_code, 404)
        self.assertEqual(self.call(self.meena, 'post', project_id=self.sud.pk, title='Sneaky').status_code, 404)
        # on the project or not
        for staff in (self.arun, self.meena):
            for method, path, body in (
                    ('get', f"/{task['id']}", {}), ('patch', f"/{task['id']}", {'title': 'No'}),
                    ('post', f"/{task['id']}/comments", {'text': 'Hi'}), ('delete', f"/{task['id']}", {})):
                self.assertEqual(self.call(staff, method, path, **body).status_code, 404, (staff, method))

    def test_view_all_sees_every_project_but_only_reads(self):
        task = self.add()
        self.give(self.meena, 'tasks.view')
        self.assertEqual(self.keys(self.meena), ['SUD-1'])
        detail = self.call(self.meena, 'get', f"/{task['id']}").json()['data']
        self.assertEqual([detail[f] for f in ('can_work', 'can_finish', 'can_edit', 'can_delete')], [False] * 4)
        self.assertEqual(self.call(self.meena, 'patch', f"/{task['id']}", status='review').status_code, 403)
        self.assertEqual(self.call(self.meena, 'post', f"/{task['id']}/comments", text='Hi').status_code, 403)
        self.assertEqual(self.call(self.meena, 'post', project_id=self.sud.pk, title='No').status_code, 403)
        # with the edit permission too, anything but delete
        self.give(self.meena, 'tasks.view', 'tasks.edit')
        self.assertEqual(self.call(self.meena, 'patch', f"/{task['id']}", status='done').status_code, 200)
        self.assertEqual(self.call(self.meena, 'delete', f"/{task['id']}").status_code, 403)
        # edit without view all stays on their own projects
        self.give(self.meena, 'tasks.edit')
        self.assertEqual(self.call(self.meena, 'patch', f"/{task['id']}", title='Mine').status_code, 404)

    def test_who_changes_moves_and_finishes(self):
        path = f"/{self.add(self.priya, assignee_id=self.arun.pk)['id']}"
        # the one it was given to moves it, but not to done
        self.assertEqual(self.call(self.arun, 'patch', path, status='in_progress').status_code, 200)
        self.assertEqual(self.call(self.arun, 'patch', path, status='done').status_code, 403)
        self.assertEqual(self.call(self.arun, 'patch', path, title='Mine now').status_code, 403)
        # the one who added it changes it, but does not finish it either
        self.assertEqual(self.call(self.priya, 'patch', path, title='Login screen').status_code, 200)
        self.assertEqual(self.call(self.priya, 'patch', path, status='done').status_code, 403)
        # into his team, so its lead may finish it as well
        Team.objects.get().members.add(self.arun)
        for staff in (self.manoj, self.toki):
            done = self.call(staff, 'patch', path, status='done')
            self.assertEqual(done.json()['data']['status'], 'done')
            self.assertIsNotNone(Task.objects.get().done_at)
            self.assertEqual(self.call(self.arun, 'patch', path, status='todo').status_code, 403)
            self.assertEqual(self.call(staff, 'patch', path, status='todo').status_code, 200)
            self.assertIsNone(Task.objects.get().done_at)

    def test_leading_a_team_not_on_the_project_gives_nothing_more(self):
        Team.objects.create(name='Media', lead=self.arun).members.set([self.arun, self.meena])
        path = f"/{self.add(assignee_id=self.arun.pk)['id']}"
        self.assertEqual(self.call(self.arun, 'patch', path, status='done').status_code, 403)

    def test_given_only_to_those_on_the_project(self):
        people = self.call(self.priya, 'get', f'/projects/{self.sud.pk}/people').json()['data']
        self.assertEqual({p['full_name'] for p in people}, {'Manoj', 'Toki', 'Priya', 'Arun'})
        res = self.call(self.priya, 'post', project_id=self.sud.pk, title='Page', assignee_id=self.meena.pk)
        self.assertEqual(res.status_code, 400)
        task = self.add(assignee_id=self.manoj.pk)
        self.assertEqual(self.call(self.priya, 'patch', f"/{task['id']}", assignee_id=self.meena.pk).status_code, 400)
        cleared = self.call(self.priya, 'patch', f"/{task['id']}", assignee_id=None)
        self.assertIsNone(cleared.json()['data']['assignee'])

    def test_the_board(self):
        self.add(title='Later')
        self.add(title='Soon', due_date='2026-12-20')
        self.add(title='Now', priority=4, assignee_id=self.arun.pk, kind='bug')
        self.assertEqual(self.keys(self.priya), ['SUD-3', 'SUD-2', 'SUD-1'])
        self.assertEqual(self.keys(self.arun, '?mine=true'), ['SUD-3'])
        self.assertEqual(self.keys(self.priya, '?kind=task'), ['SUD-2', 'SUD-1'])
        for search, found in (('sud-2', ['SUD-2']), ('1', ['SUD-1']), ('arun', ['SUD-3']), ('later', ['SUD-1']), ('PAV-1', [])):
            self.assertEqual(self.keys(self.priya, f'?search={search}'), found, search)
        # an archived project leaves the board, but still opens by itself
        Project.objects.filter(pk=self.sud.pk).update(is_active=False)
        self.assertEqual(self.keys(self.priya), [])
        self.assertEqual(len(self.keys(self.priya, f'?project={self.sud.pk}')), 3)

    def test_done_comes_by_date_and_open_always_whole(self):
        now = timezone.now()
        for i, days in enumerate((0, 5, 40), 1):
            Task.objects.create(project=self.sud, number=i, title=f'T{i}', status='done', done_at=now - datetime.timedelta(days=days))
        old = Task.objects.create(project=self.sud, number=4, title='Old and open')
        Task.objects.filter(pk=old.pk).update(created_at=now - datetime.timedelta(days=400))

        def board(query):
            data = self.call(self.manoj, 'get', query=query).json()['data']
            return [t['key'] for t in data['tasks']], data['done_found'], data['done_count']

        day = timezone.localdate()
        week, month = day - datetime.timedelta(days=6), day - datetime.timedelta(days=30)
        self.assertEqual(board(''), (['SUD-4', 'SUD-1', 'SUD-2', 'SUD-3'], 3, 3))
        self.assertEqual(board(f'?done_from={week}'), (['SUD-4', 'SUD-1', 'SUD-2'], 2, 3))
        self.assertEqual(board(f'?done_to={month}'), (['SUD-4', 'SUD-3'], 1, 3))
        self.assertEqual(board(f'?done_from={week}&done_limit=1'), (['SUD-4', 'SUD-1'], 2, 3))

    def test_who_hears(self):
        task = self.add(self.priya, assignee_id=self.arun.pk)
        self.assertEqual(self.told(self.arun), ['task_assigned'])
        self.assertEqual(Notification.objects.get(user=self.arun.user).url, f"/tasks?task={task['id']}")
        self.call(self.arun, 'patch', f"/{task['id']}", status='review')
        # the manager, and no lead but the one of whoever did it
        self.assertEqual((self.told(self.manoj), self.told(self.toki)), (['task_review'], []))
        mine = self.add(self.manoj, assignee_id=self.priya.pk)
        Notification.objects.filter(user=self.priya.user).delete()
        self.call(self.priya, 'patch', f"/{mine['id']}", status='review')
        self.assertEqual(self.told(self.toki), ['task_review'])
        self.assertEqual(self.told(self.priya), [])
        self.call(self.arun, 'post', f"/{task['id']}/comments", text='Ready')
        self.assertEqual(self.told(self.priya), ['task_comment'])
        # nobody is told what they did themselves
        self.assertEqual(self.told(self.arun), ['task_assigned'])
        self.add(self.arun, assignee_id=self.arun.pk)
        self.assertEqual(self.told(self.arun), ['task_assigned'])

    def test_comments(self):
        task = self.add(assignee_id=self.arun.pk)
        res = self.call(self.arun, 'post', f"/{task['id']}/comments", text='Looks fine')
        comment, = res.json()['data']['comments']
        # for staff only, unless said otherwise
        self.assertEqual((comment['author'], comment['is_internal'], comment['is_mine']), ('Arun', True, True))
        path = f"/{task['id']}/comments/{comment['id']}"
        self.assertEqual(self.call(self.priya, 'delete', path).status_code, 404)
        self.assertEqual(self.call(self.arun, 'delete', path).json()['data']['comments'], [])
        self.assertFalse(TaskComment.objects.exists())

    def test_files(self):
        task = self.add(assignee_id=self.arun.pk)
        out = BytesIO()
        Image.new('RGB', (20, 20), 'red').save(out, 'PNG')

        def upload(staff, content, name='a.png'):
            token = RefreshToken.for_user(staff.user).access_token
            return self.client.post(f"/api/v1/tasks/{task['id']}/files", {'file': SimpleUploadedFile(name, content)},
                                    HTTP_AUTHORIZATION=f'Bearer {token}')

        self.assertEqual(upload(self.arun, b'MZ not a picture', 'a.exe').status_code, 400)
        self.assertEqual(upload(self.meena, out.getvalue()).status_code, 404)
        added, = upload(self.arun, out.getvalue()).json()['data']['files']
        path = f"/{task['id']}/files/{added['id']}"
        res = self.call(self.priya, 'get', path)
        self.assertEqual((res.status_code, res['Content-Type']), (200, 'image/png'))
        res.close()
        self.assertEqual(self.call(self.meena, 'get', path).status_code, 404)
        self.assertEqual(self.call(self.priya, 'delete', path).status_code, 403)
        self.assertEqual(self.call(self.manoj, 'delete', path).status_code, 200)
        self.assertFalse(TaskFile.objects.exists())

    def test_deleting_takes_the_permission(self):
        path = f"/{self.add(assignee_id=self.arun.pk)['id']}"
        self.assertEqual(self.call(self.manoj, 'delete', path).status_code, 403)
        self.give(self.arun, 'tasks.delete')
        self.assertEqual(self.call(self.arun, 'delete', path).status_code, 200)

    def test_the_manager_opens_their_project(self):
        auth = {'HTTP_AUTHORIZATION': f'Bearer {RefreshToken.for_user(self.manoj.user).access_token}'}
        self.assertEqual([p['key'] for p in self.client.get('/api/v1/projects/mine', **auth).json()['data']], ['SUD'])
        self.assertEqual(self.client.get(f'/api/v1/projects/{self.sud.pk}', **auth).status_code, 200)



class PortalTaskTests(TaskTestCase):
    """Kumar owns Galazal; Sabitha is given Paavai only."""

    def setUp(self):
        super().setUp()
        client = self.sud.client
        self.kumar = ClientContact.objects.create(client=client, name='Kumar', email='k@example.com', is_owner=True)
        self.sabitha = ClientContact.objects.create(client=client, name='Sabitha', email='s@example.com')
        self.sabitha.projects.add(self.pav)
        for contact in (self.kumar, self.sabitha):
            contact.can_login = True
            contact.set_password('Blue-kite-77')
            contact.save()
        self.board = f'/projects/{self.sud.pk}/tasks'

    def portal(self, contact, method, path, **body):
        return getattr(self.client, method)(
            f'/api/v1/portal{path}', data=body or None, content_type='application/json',
            HTTP_AUTHORIZATION=f"Bearer {tokens_for(contact)['access_token']}")

    def upload(self, path, auth, **fields):
        out = BytesIO()
        Image.new('RGB', (20, 20), 'red').save(out, 'PNG')
        return self.client.post(path, {'file': SimpleUploadedFile('a.png', out.getvalue()), **fields}, HTTP_AUTHORIZATION=auth)

    def test_sees_the_work_and_who_does_it(self):
        self.add(assignee_id=self.priya.pk)
        self.add(title='Server password', is_internal=True)
        task, = self.portal(self.kumar, 'get', self.board).json()['data']['tasks']
        self.assertEqual((task['key'], task['assignee']), ('SUD-1', {
            'id': self.priya.pk, 'name': 'Priya', 'designation': 'Software Developer', 'photo': None}))
        # only the projects open to them
        self.assertEqual(self.portal(self.sabitha, 'get', self.board).status_code, 404)
        self.assertEqual(self.portal(self.sabitha, 'get', f"/tasks/{task['id']}").status_code, 404)
        self.assertEqual(self.portal(self.sabitha, 'post', self.board, title='Sneaky').status_code, 404)
        self.assertEqual(self.portal(self.sabitha, 'post', f"/tasks/{task['id']}/comments", text='Hi').status_code, 404)

    def test_what_is_for_staff_never_reaches_them(self):
        task = self.add(assignee_id=self.arun.pk)
        hidden = self.add(title='Server password', is_internal=True)
        self.call(self.priya, 'post', f"/{task['id']}/comments", text='The client is slow')
        self.call(self.priya, 'post', f"/{task['id']}/comments", text='Ready on Friday', is_internal=False)
        staff = f'Bearer {RefreshToken.for_user(self.priya.user).access_token}'
        file_id = self.upload(f"/api/v1/tasks/{task['id']}/files", staff).json()['data']['files'][0]['id']

        seen = self.portal(self.kumar, 'get', f"/tasks/{task['id']}").json()['data']
        self.assertEqual([c['text'] for c in seen['comments']], ['Ready on Friday'])
        self.assertEqual((seen['files'], seen['comment_count'], seen['file_count']), ([], 1, 0))
        path = f"/tasks/{task['id']}/files/{file_id}"
        self.assertEqual(self.portal(self.kumar, 'get', path).status_code, 404)
        self.assertEqual(self.portal(self.kumar, 'get', f"/tasks/{hidden['id']}").status_code, 404)
        self.assertEqual(self.portal(self.kumar, 'post', f"/tasks/{hidden['id']}/comments", text='Hi').status_code, 404)
        # sent to the client from the start
        self.upload(f"/api/v1/tasks/{task['id']}/files", staff, is_internal='false')
        shown, = self.portal(self.kumar, 'get', f"/tasks/{task['id']}").json()['data']['files']
        self.assertEqual((shown['author'], shown['is_client'], shown['is_mine']), ('Priya', False, False))
        # shown to them by the one who added it, and by nobody else on the project
        self.assertEqual(self.call(self.arun, 'patch', path[6:], is_internal=False).status_code, 403)
        self.assertEqual(self.call(self.priya, 'patch', path[6:], is_internal=False).status_code, 200)
        res = self.portal(self.kumar, 'get', path)
        self.assertEqual(res.status_code, 200)
        res.close()

    def test_the_weeks(self):
        now = timezone.now()
        for i, (added, finished) in enumerate(((0, None), (21, 0), (21, 7), (200, 100)), 1):
            task = Task.objects.create(
                project=self.sud, number=i, title=f'T{i}', status='todo' if finished is None else 'done',
                done_at=None if finished is None else now - datetime.timedelta(days=finished))
            Task.objects.filter(pk=task.pk).update(created_at=now - datetime.timedelta(days=added))
        Task.objects.create(project=self.sud, number=9, title='Hidden', is_internal=True)
        rows = self.portal(self.kumar, 'get', f'/projects/{self.sud.pk}/weeks').json()['data']
        self.assertEqual([r['added'] for r in rows], [0, 0, 0, 0, 2, 0, 0, 1])
        self.assertEqual([r['finished'] for r in rows], [0, 0, 0, 0, 0, 0, 1, 1])
        self.assertEqual(datetime.date.fromisoformat(rows[-1]['start']).weekday(), 0)
        self.assertEqual(self.portal(self.sabitha, 'get', f'/projects/{self.sud.pk}/weeks').status_code, 404)

    def test_the_summary(self):
        self.add()
        self.add(title='Hidden', is_internal=True)
        self.call(self.manoj, 'patch', f"/{self.add()['id']}", status='done')
        for title in ('One', 'Two'):
            raised = self.portal(self.kumar, 'post', self.board, title=title).json()['data']
        self.call(self.manoj, 'patch', f"/{raised['id']}", assignee_id=self.arun.pk, status='done')
        self.portal(self.sabitha, 'post', f'/projects/{self.pav.pk}/tasks', title='Hers')
        seen = self.portal(self.kumar, 'get', '/summary').json()['data']
        self.assertEqual((seen['tickets_raised'], seen['tickets_open']), (2, 1))
        projects = {p.pop('project_id'): p for p in seen['projects']}
        # a ticket nobody has yet is not work in hand
        self.assertEqual(projects, {
            self.sud.pk: {'tasks': 3, 'tasks_done': 2, 'open_tickets': 1},
            self.pav.pk: {'tasks': 0, 'tasks_done': 0, 'open_tickets': 1}})
        self.assertEqual([p['project_id'] for p in self.portal(self.sabitha, 'get', '/summary').json()['data']['projects']], [self.pav.pk])

    def test_raises_a_bug(self):
        res = self.portal(self.kumar, 'post', self.board, title='Receipt total is wrong', description='See July')
        raised = res.json()['data']
        self.assertEqual((res.status_code, raised['key'], raised['kind'], raised['status'], raised['raised_by']),
                         (201, 'SUD-1', 'bug', 'todo', 'Kumar'))
        # those in charge hear, and only they change it
        self.assertEqual((self.told(self.manoj), self.told(self.toki), self.told(self.priya)), (['task_client'], ['task_client'], []))
        path = f"/{raised['id']}"
        self.assertEqual(self.call(self.arun, 'patch', path, title='No').status_code, 404)
        # it cannot be hidden from the one who raised it
        self.assertEqual(self.call(self.manoj, 'patch', path, is_internal=True).status_code, 400)
        self.assertEqual(self.call(self.manoj, 'patch', path, assignee_id=self.priya.pk).status_code, 200)
        detail = self.call(self.priya, 'get', path).json()['data']
        self.assertEqual((detail['raised_by'], detail['is_ticket'], detail['is_mine']), ('Kumar', True, True))
        # the one it was given to hears, and lands on the tickets
        self.assertEqual(Notification.objects.get(user=self.priya.user).url, f"/tickets?task={raised['id']}")

    def test_a_ticket_joins_the_tasks_once_given_to_someone(self):
        self.add(title='Planned')
        self.portal(self.kumar, 'post', self.board, title='Raised')
        self.assertEqual(self.keys(self.priya, '?tickets=false'), ['SUD-1'])
        self.assertEqual(self.keys(self.manoj, '?tickets=true'), ['SUD-2'])
        self.assertEqual(len(self.keys(self.manoj)), 2)
        # nobody has it, so it waits with the leads
        self.assertEqual(self.keys(self.priya, '?tickets=true'), [])
        for tickets, key in (('true', 'SUD-2'), ('false', 'SUD-1')):
            seen = self.portal(self.kumar, 'get', f'{self.board}?tickets={tickets}').json()['data']['tasks']
            self.assertEqual([t['key'] for t in seen], [key])
        # once given to someone it is their work too
        ticket = Task.objects.get(is_ticket=True)
        self.call(self.toki, 'patch', f'/{ticket.pk}', assignee_id=self.arun.pk)
        self.assertEqual(self.keys(self.arun, '?tickets=false&mine=true'), ['SUD-2'])
        self.assertEqual(self.keys(self.manoj, '?tickets=false'), ['SUD-1', 'SUD-2'])
        self.assertEqual(self.keys(self.manoj, '?tickets=true'), ['SUD-2'])
        seen = self.portal(self.kumar, 'get', f'{self.board}?tickets=false').json()['data']['tasks']
        self.assertEqual([t['key'] for t in seen], ['SUD-1', 'SUD-2'])

    def test_only_those_in_charge_assign_a_ticket(self):
        path = f"/{self.portal(self.kumar, 'post', self.board, title='Raised').json()['data']['id']}"
        self.assertEqual(self.call(self.priya, 'patch', path, assignee_id=self.priya.pk).status_code, 404)
        self.assertEqual(self.call(self.toki, 'patch', path, assignee_id=self.arun.pk).status_code, 200)
        self.assertEqual(self.told(self.arun), ['task_assigned'])
        # the one it was given to works on it, and a lead resolves it
        self.assertEqual(self.call(self.arun, 'patch', path, status='review').status_code, 200)
        self.assertEqual(self.call(self.arun, 'patch', path, status='done').status_code, 403)
        # no longer Toki's once it is with someone of another team
        self.assertEqual(self.call(self.toki, 'patch', path, status='done').status_code, 404)
        self.assertEqual(self.call(self.manoj, 'patch', path, status='done').status_code, 200)

    def test_a_ticket_for_one_team_is_its_leads(self):
        media = Team.objects.create(name='Media', lead=self.arun)
        media.members.set([self.arun, self.toki])
        # its lead alone is on the project
        Team.objects.create(name='Content', lead=self.arun).members.set([self.arun, self.meena])
        # only teams whose lead is on the project: Meena's is not
        Team.objects.create(name='Design', lead=self.meena).members.set([self.meena, self.priya])
        web = Team.objects.get(name='Web')
        offered = self.portal(self.kumar, 'get', f'/projects/{self.sud.pk}/teams').json()['data']
        self.assertEqual([t['name'] for t in offered], ['Media', 'Web'])
        self.assertEqual(self.portal(self.kumar, 'post', self.board, title='No', team_id=9999).status_code, 400)

        raised = self.portal(self.kumar, 'post', self.board, title='Blurred', team_id=web.pk).json()['data']
        self.assertEqual(raised['team'], 'Web')
        # its lead alone is told
        self.assertEqual((self.told(self.toki), self.told(self.arun), self.told(self.manoj)), (['task_client'], [], []))
        path = f"/{raised['id']}"
        # and gives it to one of theirs; another team's lead cannot
        self.assertEqual(self.call(self.arun, 'patch', path, assignee_id=self.priya.pk).status_code, 404)
        self.assertEqual(self.call(self.toki, 'patch', path, assignee_id=self.arun.pk).status_code, 400)
        self.assertEqual(self.call(self.toki, 'patch', path, assignee_id=self.priya.pk).status_code, 200)
        # the manager still can, and sends it to the right team, whose lead chooses anew
        moved = self.call(self.manoj, 'patch', path, team_id=media.pk).json()['data']
        self.assertEqual((moved['team']['name'], moved['assignee']), ('Media', None))
        self.assertEqual(self.told(self.arun), ['task_client'])
        self.assertEqual(self.call(self.arun, 'patch', path, assignee_id=self.arun.pk).status_code, 200)
        self.assertEqual(self.call(self.arun, 'patch', path, status='done').status_code, 200)
        # with the team gone it is with the manager
        media.delete()
        self.assertTrue(self.call(self.manoj, 'get', path).json()['data']['can_finish'])

    def test_with_nobody_in_charge_the_owner_hears(self):
        owner = User.objects.create_superuser('owner@example.com', 'Owner', 'Secret-pass-123')
        self.portal(self.sabitha, 'post', f'/projects/{self.pav.pk}/tasks', title='Photos are blurred', kind='task')
        self.assertEqual((self.told(self.meena), list(Notification.objects.filter(user=owner).values_list('kind', flat=True))), ([], ['task_client']))

    def test_comments_and_files_from_them(self):
        task = self.add(assignee_id=self.arun.pk)
        self.portal(self.kumar, 'post', f"/tasks/{task['id']}/comments", text='Looks good')
        self.assertIn('task_comment', self.told(self.arun))
        self.assertEqual(self.told(self.manoj), ['task_comment'])
        auth = f"Bearer {tokens_for(self.kumar)['access_token']}"
        self.assertEqual(self.upload(f"/api/v1/portal/tasks/{task['id']}/files", auth).status_code, 201)
        # the words and the file each ring
        self.assertEqual(self.told(self.manoj), ['task_comment', 'task_comment'])
        seen = self.portal(self.kumar, 'get', f"/tasks/{task['id']}").json()['data']
        self.assertEqual((seen['comments'][0]['is_mine'], seen['files'][0]['is_mine'], seen['files'][0]['author']), (True, True, 'Kumar'))
        detail = self.call(self.arun, 'get', f"/{task['id']}").json()['data']
        comment, sent = detail['comments'][0], detail['files'][0]
        self.assertEqual((comment['author'], comment['is_client'], comment['is_internal']), ('Kumar', True, False))
        self.assertEqual((sent['uploaded_by'], sent['is_internal']), ('Kumar', False))

    def test_the_manager_and_team_they_meet(self):
        seen = self.portal(self.kumar, 'get', f'/projects/{self.sud.pk}').json()['data']
        self.assertEqual((seen['manager']['name'], seen['manager']['phone']), ('Manoj', self.manoj.phone))
        self.assertEqual([p['name'] for p in seen['team']], ['Arun', 'Priya', 'Toki'])
        for person in seen['team']:
            self.assertEqual(set(person), {'id', 'name', 'designation', 'photo', 'teams'})
        self.assertEqual(seen['team'][1]['teams'], ['Web'])
        web, = seen['teams']
        self.assertEqual((web['name'], web['lead_id'], set(web['member_ids'])), ('Web', self.toki.pk, {self.toki.pk, self.priya.pk}))
        # photos only of those on their projects
        for staff in (self.priya, self.manoj, self.meena):
            staff.photo.save('p.webp', SimpleUploadedFile('p.webp', b'photo'))
        for staff, status in ((self.priya, 200), (self.manoj, 200), (self.meena, 404)):
            contact_sees = ClientContact.objects.get(pk=self.kumar.pk)
            ProjectMember.objects.filter(staff=self.meena).delete()
            res = self.portal(contact_sees, 'get', f'/staff/{staff.pk}/photo')
            self.assertEqual(res.status_code, status, staff)
            res.close()
