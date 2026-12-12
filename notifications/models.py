from django.conf import settings
from django.db import models


class Notification(models.Model):
    """Something one admin panel user should know, shown under their bell."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications')
    # what happened, e.g. "leave_raised": the bell's icon, and the pages that refresh when it arrives
    kind = models.CharField(max_length=40)
    title = models.CharField(max_length=150)
    body = models.CharField(max_length=300)
    # the admin panel page it is about, e.g. "/leave-approvals"
    url = models.CharField(max_length=200, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return self.title
