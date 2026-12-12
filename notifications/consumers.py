from urllib.parse import parse_qs

from channels.db import database_sync_to_async
from channels.generic.websocket import AsyncJsonWebsocketConsumer
from ninja_jwt.exceptions import TokenError
from ninja_jwt.tokens import AccessToken

from accounts.models import User
from notifications.send import user_group

# The socket's 401: the bell gets a fresh token through the API and comes back.
SIGNED_OUT = 4401


class NotificationConsumer(AsyncJsonWebsocketConsumer):
    """The bell's live line: what notify() writes for this user arrives here as it
    happens. A browser cannot put the sign-in in a header here, so the access token
    comes in the address: /ws/notifications?token=..."""

    group = None

    async def connect(self):
        user = await signed_in(self.scope)
        # accepted first, or the browser sees a failed connection instead of the code
        await self.accept()
        if user is None:
            await self.close(code=SIGNED_OUT)
            return
        self.group = user_group(user.pk)
        await self.channel_layer.group_add(self.group, self.channel_name)

    async def disconnect(self, code):
        if self.group:
            await self.channel_layer.group_discard(self.group, self.channel_name)

    async def notification_new(self, event):
        await self.send_json({'type': 'notification', 'data': event['notification']})


@database_sync_to_async
def signed_in(scope):
    """Whose token it is, if the server still takes it."""
    token = parse_qs(scope.get('query_string', b'').decode()).get('token', [''])[0]
    try:
        user_id = AccessToken(token)['user_id']
    except (TokenError, KeyError):
        return None
    return User.objects.filter(pk=user_id, is_active=True).first()
