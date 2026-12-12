"""How any app tells people something: a notification under each one's bell,
and the bell in every tab they have open told at once."""

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer
from django.db import transaction

from notifications.models import Notification
from notifications.schemas import NotificationOut


def user_group(user_id):
    """The sockets of every tab signed in as this user."""
    return f'notifications.{user_id}'


def notify(users, *, kind, title, body, url=''):
    """One notification each. Their open tabs get it once the change is saved, so
    nobody hears about something that was then rolled back."""
    notes = [
        Notification.objects.create(user=user, kind=kind, title=title, body=body, url=url)
        for user in users
    ]
    if notes:
        transaction.on_commit(lambda: _push(notes))
    return notes


def _push(notes):
    layer = get_channel_layer()
    for note in notes:
        async_to_sync(layer.group_send)(user_group(note.user_id), {
            'type': 'notification.new',
            # as GET /notifications lists it
            'notification': NotificationOut.from_orm(note).model_dump(mode='json'),
        })
