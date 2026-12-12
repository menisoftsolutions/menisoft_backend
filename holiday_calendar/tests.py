import datetime
import json
from io import BytesIO, StringIO
from unittest.mock import patch
from urllib.error import HTTPError, URLError

from django.core.management import call_command
from django.test import TestCase
from ninja_jwt.tokens import RefreshToken

from accounts.models import Permission, Role, User
from holiday_calendar.models import Holiday
from holiday_calendar.rules import is_holiday

NOT_OUT = HTTPError('url', 404, 'Not Found', {}, None)


def state_list(*days, extra=()):
    """What the India Calendar API sends: the state's gazetted days among other kinds."""
    rows = [{'date': date, 'name': name, 'type': 'gazetted_holiday', 'level': 'state'} for date, name in days]
    rows += [{'date': date, 'name': name, 'type': kind, 'level': level} for date, name, kind, level in extra]
    return json.dumps({'country': 'IN', 'region': 'TN', 'data': rows})


def national_calendar(*events):
    lines = ['BEGIN:VCALENDAR']
    for date, name, kind in events:
        lines += ['BEGIN:VEVENT', f'DTSTART;VALUE=DATE:{date}', f'DESCRIPTION:{kind}', f'SUMMARY:{name}',
                  'END:VEVENT']
    return '\r\n'.join(lines + ['END:VCALENDAR'])


class HolidayTests(TestCase):
    def setUp(self):
        call_command('seed_permissions', stdout=StringIO())
        self.owner = User.objects.create_superuser('owner@example.com', 'Owner', 'Secret-pass-123')
        # what each source answers: text, or the error it fails with
        self.tamil_nadu, self.india, self.asked = NOT_OUT, NOT_OUT, []
        sources = patch('holiday_calendar.government.urlopen', self.answer)
        sources.start()
        self.addCleanup(sources.stop)

    def answer(self, request, timeout):
        self.asked.append(request.full_url)
        answer = self.tamil_nadu if 'region=TN' in request.full_url else self.india
        if isinstance(answer, Exception):
            raise answer
        return BytesIO(answer.encode())

    def call(self, method, path='', user=None, **body):
        token = RefreshToken.for_user(user or self.owner).access_token
        return getattr(self.client, method)(
            f'/api/v1/holidays{path}', data=body or None, content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {token}')

    def fetch(self, year=2026):
        return self.call('post', '/government', year=year)

    def listed(self, year=2026):
        data = self.call('get', f'?year={year}').json()['data']
        return {h['date']: (h['name'], h['source']) for h in data['holidays']}

    def test_add_rename_and_remove(self):
        made = self.call('post', date='2026-12-24', name='  Founders day ')
        self.assertEqual(made.status_code, 201)
        data = self.call('get', '?year=2026').json()['data']
        self.assertEqual(
            (data['fetched'], [(h['date'], h['name'], h['source']) for h in data['holidays']]),
            (False, [('2026-12-24', 'Founders day', 'office')]))
        self.assertEqual(self.listed(2027), {})
        again = self.call('post', date='2026-12-24', name='Another')
        self.assertEqual((again.status_code, again.json()['message']), (400, 'This day is already a holiday.'))
        holiday_id = made.json()['data']['id']
        self.assertEqual(self.call('patch', f'/{holiday_id}', name='Annual day').status_code, 200)
        self.assertEqual(self.listed(), {'2026-12-24': ('Annual day', 'office')})
        self.assertEqual(self.call('delete', f'/{holiday_id}').status_code, 200)
        self.assertEqual((self.listed(), Holiday.objects.count()), ({}, 0))
        self.assertEqual(self.call('patch', f'/{holiday_id}', name='Gone').status_code, 404)
        for body in ({'date': '2026-12-24', 'name': ' '}, {'date': 'soon', 'name': 'Day'}, {'name': 'Day'}):
            self.assertEqual(self.call('post', **body).status_code, 422, body)
        self.assertEqual(self.call('get', '?year=99').status_code, 422)

    def test_fetches_tamil_nadu_gazetted_days(self):
        self.tamil_nadu = state_list(
            ('2026-01-15', 'Pongal'), ('2026-04-14', 'Tamil New Year'), ('2026-04-14', 'Ambedkar Jayanthi'),
            ('2026-04-01', 'Annual Closing of Accounts (Banks)'),
            extra=[('2026-01-03', 'Optional day', 'restricted_holiday', 'central'),
                   ('2026-03-04', 'Holi', 'gazetted_holiday', 'central')])
        res = self.fetch()
        self.assertEqual(
            (res.status_code, res.json()['message']), (200, '2 Tamil Nadu government holidays fetched for 2026.'))
        self.assertEqual(self.listed(), {
            '2026-01-15': ('Pongal', 'tamil_nadu'),
            '2026-04-14': ('Tamil New Year / Ambedkar Jayanthi', 'tamil_nadu'),
        })
        self.assertTrue(self.call('get', '?year=2026').json()['data']['fetched'])
        self.assertEqual(len(self.asked), 1)

    def test_fetching_again_keeps_what_the_office_did(self):
        self.tamil_nadu = state_list(
            ('2026-01-15', 'Pongal'), ('2026-05-01', 'May Day'), ('2026-05-27', 'Bakrid'))
        self.fetch()
        ids = {h.name: h.pk for h in Holiday.objects.all()}
        self.call('patch', f"/{ids['Pongal']}", name='Pongal break')
        self.call('delete', f"/{ids['May Day']}")
        self.call('post', date='2026-06-01', name='Reopening')
        # saved without a change, so it is still the government's to move
        self.call('patch', f"/{ids['Bakrid']}", name='Bakrid')
        # the government moves a day, and adds one where the office has its own
        self.tamil_nadu = state_list(
            ('2026-01-15', 'Pongal'), ('2026-05-01', 'May Day'), ('2026-05-28', 'Bakrid'),
            ('2026-06-01', 'By election'))
        self.assertEqual(self.fetch().status_code, 200)
        self.assertEqual(self.listed(), {
            '2026-01-15': ('Pongal break', 'tamil_nadu'),
            '2026-05-28': ('Bakrid', 'tamil_nadu'),
            '2026-06-01': ('Reopening', 'office'),
        })
        # a removed one still counts as fetched, and can be put back
        self.assertEqual(self.call('post', date='2026-05-01', name='May Day').status_code, 201)
        self.assertEqual(self.listed()['2026-05-01'], ('May Day', 'tamil_nadu'))

    def test_national_days_stand_in_until_tamil_nadu_is_out(self):
        self.india = national_calendar(
            ('20280126', 'Republic Day', 'Public holiday'),
            ('20280227', 'Eid\\, tentative', 'Public holiday\\nDate is tentative and may change.'),
            ('20280115', 'Pongal', 'Observance\\nTo hide observances'),
            ('20280414', 'Ambedkar Jayanti', 'Public holiday'),
            ('20260815', 'Independence Day', 'Public holiday'))
        res = self.fetch(2028)
        self.assertEqual(res.json()['message'], "Tamil Nadu's 2028 list is not out yet. "
                                                '5 holidays fetched from the national list.')
        # with the days the state closes on every year, which that list leaves out
        self.assertEqual(self.listed(2028), {
            '2028-01-01': ("New Year's Day", 'india'), '2028-01-26': ('Republic Day', 'india'),
            '2028-02-27': ('Eid, tentative', 'india'), '2028-04-14': ('Ambedkar Jayanti', 'india'),
            '2028-05-01': ('May Day', 'india')})
        self.tamil_nadu = state_list(('2028-01-15', 'Pongal'), ('2028-01-26', 'Republic Day'))
        self.fetch(2028)
        self.assertEqual(self.listed(2028), {
            '2028-01-15': ('Pongal', 'tamil_nadu'), '2028-01-26': ('Republic Day', 'tamil_nadu')})

    def test_2027_is_as_the_government_order_lists_it(self):
        # taken from the national list before the order was written in
        for date, name in (('2027-03-22', 'Holi'), ('2027-10-29', 'Diwali'), ('2027-01-26', 'Republic Day')):
            Holiday.objects.create(date=date, name=name, source='india')
        res = self.fetch(2027)
        self.assertEqual(res.json()['message'], '22 Tamil Nadu government holidays fetched for 2027.')
        days = self.listed(2027)
        self.assertEqual((len(days), self.asked), (22, []))
        self.assertEqual(days['2027-01-01'], ("New Year's Day", 'tamil_nadu'))
        self.assertEqual(days['2027-10-28'], ('Deepavali', 'tamil_nadu'))
        self.assertEqual(days['2027-01-26'], ('Republic Day', 'tamil_nadu'))
        # not holidays here, and the day for banks alone
        self.assertFalse({'2027-03-22', '2027-10-29', '2027-04-01'} & set(days))

    def test_a_fetch_that_fails_changes_nothing(self):
        failed = 'Government holidays could not be fetched. Try again in a minute.'
        for answer in (URLError('timed out'), '<html>busy</html>', '{"error": true}'):
            self.tamil_nadu = answer
            res = self.fetch()
            self.assertEqual((res.status_code, res.json()['message']), (502, failed), answer)
        # a source that is only slow is not replaced by the national one
        self.assertFalse(any('google' in url for url in self.asked))
        self.assertEqual(Holiday.objects.count(), 0)

        # neither source has the year
        self.tamil_nadu, self.india = NOT_OUT, national_calendar(('20260815', 'Independence Day', 'Public holiday'))
        res = self.fetch(2040)
        self.assertEqual(
            (res.status_code, res.json()['message']), (404, 'No government holidays are published for 2040 yet.'))

        # a stored Tamil Nadu list is kept if its source goes away
        self.tamil_nadu = state_list(('2026-01-15', 'Pongal'))
        self.fetch()
        self.tamil_nadu = NOT_OUT
        self.assertEqual(self.fetch().status_code, 502)
        self.assertEqual(self.listed(), {'2026-01-15': ('Pongal', 'tamil_nadu')})

    def test_each_action_needs_its_permission(self):
        role = Role.objects.create(name='Viewer')
        role.permissions.set(Permission.objects.filter(code='holidays.view'))
        viewer = User.objects.create_user('v@example.com', 'Viewer', 'Secret-pass-123', role=role)
        holiday = Holiday.objects.create(date='2026-12-24', name='Annual day')
        self.assertEqual(self.call('get', '?year=2026', viewer).status_code, 200)
        for res in (self.call('post', '', viewer, date='2026-12-23', name='Day'),
                    self.call('patch', f'/{holiday.pk}', viewer, name='Day'),
                    self.call('delete', f'/{holiday.pk}', viewer),
                    self.call('post', '/government', viewer, year=2026)):
            self.assertEqual(res.status_code, 403)
        self.assertEqual(self.client.get('/api/v1/holidays?year=2026').status_code, 401)

    def test_sundays_and_listed_days_are_holidays(self):
        sunday, monday = datetime.date(2026, 12, 6), datetime.date(2026, 12, 7)
        self.assertEqual((is_holiday(sunday), is_holiday(monday)), (True, False))
        holiday = Holiday.objects.create(date=monday, name='Local holiday', source='tamil_nadu')
        self.assertTrue(is_holiday(monday))
        self.call('delete', f'/{holiday.pk}')
        self.assertFalse(is_holiday(monday))
