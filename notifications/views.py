"""The bell: each signed-in user's own notifications."""

from ninja import Router
from ninja_jwt.authentication import JWTAuth

from core.responses import error, success
from notifications.models import Notification
from notifications.schemas import NotificationListOut, NotificationResponse

# everyone signed in has a bell
router = Router(tags=["Notifications"], auth=JWTAuth())

NOT_FOUND = "Notification not found."
# how many the bell shows
LATEST = 20


@router.get("", response={200: NotificationListOut})
def list_notifications(request):
    """The latest ones, and how many of all of them are unread."""
    mine = Notification.objects.filter(user=request.auth)
    return 200, {
        **success("Notifications fetched.", list(mine[:LATEST])),
        "meta": {"unread_count": mine.filter(is_read=False).count()},
    }


@router.post("/read", response={200: NotificationResponse})
def read_all_notifications(request):
    Notification.objects.filter(user=request.auth, is_read=False).update(is_read=True)
    return 200, success("Notifications marked as read.")


@router.post(
    "/{int:notification_id}/read", response={200: NotificationResponse, 404: NotificationResponse},
)
def read_notification(request, notification_id: int):
    note = Notification.objects.filter(pk=notification_id, user=request.auth).first()
    if note is None:
        return 404, error(NOT_FOUND)
    if not note.is_read:
        note.is_read = True
        note.save(update_fields=["is_read"])
    return 200, success("Notification marked as read.", note)
