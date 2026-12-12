from asgiref.sync import async_to_sync
from channels.db import database_sync_to_async
from channels.layers import get_channel_layer
from channels.routing import URLRouter
from channels.testing import WebsocketCommunicator
from django.test import TestCase, TransactionTestCase
from ninja_jwt.tokens import RefreshToken

from accounts.models import User
from notifications.models import Notification
from notifications.routing import websocket_urlpatterns
from notifications.send import notify


def token(user):
    return str(RefreshToken.for_user(user).access_token)


class BellTests(TestCase):
    def setUp(self):
        self.priya = User.objects.create_user('priya@example.com', 'Priya', 'Secret-pass-123')
        self.arun = User.objects.create_user('arun@example.com', 'Arun', 'Secret-pass-123')

    def call(self, method, path='', user=None):
        return getattr(self.client, method)(
            f'/api/v1/notifications{path}', HTTP_AUTHORIZATION=f'Bearer {token(user or self.priya)}')

    def test_listing_and_reading(self):
        for number in range(22):
            notify([self.priya], kind='leave_raised', title=f'Note {number}', body='Body', url='/leave-approvals')
        theirs = notify([self.arun], kind='leave_raised', title='Arun only', body='Body')[0]

        listed = self.call('get').json()
        # the newest twenty, and how many of all of them are unread
        self.assertEqual(len(listed['data']), 20)
        self.assertEqual(listed['data'][0]['title'], 'Note 21')
        self.assertEqual(listed['meta']['unread_count'], 22)
        self.assertEqual(listed['data'][0]['url'], '/leave-approvals')

        newest = listed['data'][0]['id']
        res = self.call('post', f'/{newest}/read')
        self.assertEqual((res.status_code, res.json()['data']['is_read']), (200, True))
        self.assertEqual(self.call('get').json()['meta']['unread_count'], 21)
        # nobody else's
        self.assertEqual(self.call('post', f'/{theirs.pk}/read').status_code, 404)
        self.assertFalse(Notification.objects.get(pk=theirs.pk).is_read)

        self.assertEqual(self.call('post', '/read').status_code, 200)
        self.assertEqual(self.call('get').json()['meta']['unread_count'], 0)
        self.assertEqual(self.call('get', user=self.arun).json()['meta']['unread_count'], 1)

    def test_signed_in_only(self):
        self.assertEqual(self.client.get('/api/v1/notifications').status_code, 401)


class SocketTests(TransactionTestCase):
    def setUp(self):
        async_to_sync(get_channel_layer().flush)()

    def socket(self, raw_token):
        return WebsocketCommunicator(URLRouter(websocket_urlpatterns), f'/ws/notifications?token={raw_token}')

    async def closed_with(self, communicator):
        connected, _ = await communicator.connect()
        self.assertTrue(connected)
        return (await communicator.receive_output())['code']

    async def test_a_token_it_will_not_take_is_told_so(self):
        self.assertEqual(await self.closed_with(self.socket('garbage')), 4401)
        self.assertEqual(await self.closed_with(self.socket('')), 4401)

        user = await database_sync_to_async(User.objects.create_user)('gone@example.com', 'Gone', 'pw', is_active=False)
        raw = await database_sync_to_async(token)(user)
        self.assertEqual(await self.closed_with(self.socket(raw)), 4401)

    async def test_what_is_sent_to_them_arrives_at_once(self):
        priya = await database_sync_to_async(User.objects.create_user)('priya@example.com', 'Priya', 'pw')
        arun = await database_sync_to_async(User.objects.create_user)('arun@example.com', 'Arun', 'pw')
        hers = self.socket(await database_sync_to_async(token)(priya))
        his = self.socket(await database_sync_to_async(token)(arun))
        self.assertTrue((await hers.connect())[0])
        self.assertTrue((await his.connect())[0])

        await database_sync_to_async(notify)(
            [priya], kind='leave_approved', title='Leave request approved', body='Yours', url='/leave-requests')

        message = await hers.receive_json_from()
        self.assertEqual(message['type'], 'notification')
        self.assertEqual(
            {key: message['data'][key] for key in ('kind', 'title', 'body', 'url', 'is_read')},
            {'kind': 'leave_approved', 'title': 'Leave request approved', 'body': 'Yours',
             'url': '/leave-requests', 'is_read': False})
        self.assertTrue(await his.receive_nothing(timeout=0.3))

        await hers.disconnect()
        await his.disconnect()
