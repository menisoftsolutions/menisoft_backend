import datetime
from typing import List, Optional

from ninja import Schema


class NotificationOut(Schema):
    id: int
    kind: str
    title: str
    body: str
    url: str
    is_read: bool
    created_at: datetime.datetime


class NotificationMeta(Schema):
    unread_count: int


class NotificationListOut(Schema):
    success: bool
    message: str
    data: Optional[List[NotificationOut]] = None
    meta: Optional[NotificationMeta] = None


class NotificationResponse(Schema):
    success: bool
    message: str
    data: Optional[NotificationOut] = None
